"""Une plage de temps sur une seule horloge: nel3ab, la machine, et chaque moment difficile.

Le 30 novembre 2026, un gel de Smash de 56 s a demandé une heure de recoupements
à la main: le journal de la salle pour les images, la boîte noire pour la
machine, le journal du moteur pour le début du match, les journaux des voisins
pour les écarter un par un. Ce module fait ce recoupement.

# Ce qu'il lit, et rien d'autre

- les relevés de la boîte noire (`releves/<jour>.jsonl`, toutes les 2 s en partie);
- les mesures des pages, dans le journal du salon (toutes les 10 s);
- les fenêtres de la capture et les événements de chaque salle, dans le journal
  de son worker (`journalctl`, gardé plusieurs semaines);
- les entrées nouvelles du cache Mesa de chaque jeu Switch, par leur heure;
- les captures de la boîte noire;
- les blocages de la carte graphique que la boîte noire a lus dans le noyau
  depuis le 3 décembre 2026 (« carte graphique » dans ses relevés), et les
  moments où elle ne suivait pas le noyau.

Il n'écrit rien, sauf la page que la commande demande.

# Des constats, pas des causes

Un « moment difficile » est une suite de fenêtres de 5 s où la salle a produit
moins de 95 % de ses images habituelles, ou laissé un trou de 250 ms ou plus.
Pour chacun, `constats` dit ce que les relevés qui le CHEVAUCHENT ont mesuré
d'inhabituel, chiffres à l'appui. Deux choses arrivées ensemble ne se causent pas
forcément: le texte dit « pendant », jamais « parce que ». Un moment qu'aucun
relevé ne chevauche le dit, plutôt que d'emprunter un relevé voisin. Rien ici
ne porte un identifiant ou un pseudo: une page est « page 1 », « page 2 », dans
l'ordre où elle paraît.
"""

import json
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any

from nel3ab_control.boite_noire.resume import Fenetre

#: La durée d'une fenêtre de la capture (`spikes/switch-room/capture.py`).
FENETRE = timedelta(seconds=5)

#: Sous cette part des images habituelles, une fenêtre est difficile.
PART_MIN = 0.95

#: Un trou d'au moins cette durée rend une fenêtre difficile, quelles que soient
#: ses images: au-delà de 250 ms, le joueur voit l'image s'arrêter.
TROU_MS = 250.0

#: Deux fenêtres difficiles séparées de moins que ceci font un seul moment.
JOINDRE = timedelta(seconds=6)

#: Un moment qui commence moins de ceci après un lancement est un démarrage.
DEMARRAGE = timedelta(seconds=90)

#: Les seuils des constats. Chacun vient d'une mesure de cette machine.
#: - l'attente du disque: au repos, 2 à 4 ms par relevé de 2 s pour la machine;
#:   pendant le gel du 30 novembre 2026, 100 à 280 ms par relevé, 3,9 s en 56 s;
ATTENTE_DISQUE_MS = 100.0
#: - un fil qui attend un cœur: le 27 novembre 2026, `GUI.RenderLoop` attendait
#:   jusqu'à 30 ms par seconde pendant les accrocs, sous 2 ms ailleurs;
FILE_MS_S = 20.0
#: - le fil de décompression de Smash (`<ResInflateThre`), à 15 % d'un cœur et
#:   plus pendant un chargement (constat DON-9 du 26 novembre 2026);
CHARGEMENT_PCT = 15.0
FIL_CHARGEMENT = "<ResInflateThre"
#: - le ramasse-miettes .NET de Ryubing: 1,5 % d'un cœur en jeu ce 30 novembre.
GC_PCT = 50.0
#: - un moteur qui calcule moins que d'habitude attend quelque chose: pendant le
#:   gel du 30 novembre, 56 à 137 % au lieu de 180 à 250 %.
MOTEUR_PART = 0.7
#: - la mémoire: une compaction isolée tombe dans un relevé sur cent en jeu;
#:   une rafale en compte des dizaines (constat MACH-6, 27 novembre 2026).
MEMOIRE_DIRECTES = 10
#: - les pages que le noyau déplace (compactage) ou libère (kswapd) en
#:   arrière-plan: un compactage forcé de 342 000 pages a fait attendre 26 ms un
#:   programme qui touchait sa mémoire (2 décembre 2026). Rien n'est encore
#:   mesuré en partie; sous 1 000 pages (4 Mio), le compte ne se compare à rien
#:   de ce qui a été vu coûter.
PAGES_NOYAU = 1000
#: - un processus hors de la salle: le 1er décembre 2026, pendant le second gel,
#:   un cœur est monté de 25 à 80 % sans que le moteur le prenne.
AUTRES_PCT = 30.0


@dataclass(frozen=True)
class Evenement:
    """Ce qu'une salle a fait, à un instant: lancer un jeu, prendre une place.

    Sans salle, ce qui est arrivé à la machine: un blocage de la carte hors salle.
    """

    quand: datetime
    salle: int | None
    quoi: str


@dataclass
class Moment:
    """Une suite de fenêtres difficiles d'une salle, et ce qui l'a accompagnée."""

    salle: int
    debut: datetime
    fin: datetime
    pire_ms: float
    perdues: int
    attendues: int
    constats: list[str] = field(default_factory=list)
    #: Le moment vient de la page (sa liaison), pas de la salle.
    page: str | None = None
    #: La place que tenait cette page, quand ses mesures le disent: c'est par
    #: elle qu'un moment de page retrouve sa liaison dans les relevés.
    place: int | None = None

    @property
    def duree_s(self) -> float:
        return (self.fin - self.debut).total_seconds()


def _instant(texte: str) -> datetime | None:
    try:
        quand = datetime.fromisoformat(texte)
    except (TypeError, ValueError):
        return None
    return quand if quand.tzinfo is not None else None


def _nombre(valeur: object) -> float | None:
    if isinstance(valeur, bool) or not isinstance(valeur, int | float):
        return None
    return float(valeur)


# -- les événements d'une salle ------------------------------------------------

_JOURNAL = re.compile(r"^(\S+)\s+\S+\s+nel3ab-worker\[\d+\]:\s+(\{.*\})\s*$")


def _sauvegarde(dossier: object) -> str:
    """Le nom de l'emplacement, jamais celui d'un dossier personnel."""
    if dossier == "debloquee":
        return "tout débloqué"
    if dossier == "neuve":
        return "nouvelle partie"
    if isinstance(dossier, str) and dossier.startswith("joueur"):
        return "sauvegarde personnelle"
    return "sauvegarde inconnue"


def evenements_worker(texte: str, salle: int) -> list[Evenement]:
    """Les événements d'une salle dans un journal `short-iso-precise` de son worker."""
    evenements: list[Evenement] = []
    for ligne in texte.splitlines():
        trouve = _JOURNAL.match(ligne)
        if not trouve or (quand := _instant(trouve.group(1))) is None:
            continue
        try:
            donnees = json.loads(trouve.group(2))
        except ValueError:
            continue
        champs = donnees.get("fields") if isinstance(donnees, dict) else None
        if not isinstance(champs, dict):
            continue
        message = champs.get("message")
        quoi: str | None = None
        if message == "the room's library" and isinstance(champs.get("booting"), str):
            jeu = Path(champs["booting"]).stem
            quoi = f"jeu lancé : {jeu}, {_sauvegarde(champs.get('save'))}"
        elif message == "booting another game; stopping for it":
            quoi = f"changement de jeu : {champs.get('game', '?')}"
        elif message == "a browser is holding a controller":
            quoi = f"place {champs.get('port', '?')} prise"
        elif message == "the controller disconnected":
            quoi = f"place {champs.get('port', '?')} rendue"
        elif message == "personne n'a joué: la salle fermera bientôt":
            quoi = "fermeture annoncée faute d'activité"
        elif message == "personne n'a joué: la salle se ferme":
            quoi = "salle fermée faute d'activité"
        elif message == "room adapter stopped":
            quoi = f"moteur arrêté ({champs.get('status', '?')})"
        elif isinstance(message, str) and message.startswith("une autre salle joue déjà"):
            quoi = "lancement refusé : la Switch est prise par une autre salle"
        if quoi is not None:
            evenements.append(Evenement(quand, salle, quoi))
    return evenements


# -- la carte graphique --------------------------------------------------------------


def _blocages(lignes: Iterable[dict[str, Any]]) -> list[tuple[datetime, dict[str, Any]]]:
    """Les épisodes « carte graphique » des relevés, avec leur heure."""
    return [
        (quand, ligne)
        for ligne in lignes
        if ligne.get("quoi") == "carte graphique"
        and (quand := _instant(ligne.get("quand", ""))) is not None
    ]


def salle_du_blocage(ligne: dict[str, Any]) -> int | None:
    """La salle du processus que le noyau a nommé, ou rien hors salle."""
    processus = ligne.get("processus")
    salle = processus.get("salle") if isinstance(processus, dict) else None
    return salle if isinstance(salle, int) and not isinstance(salle, bool) else None


def carte_graphique(
    lignes: Iterable[dict[str, Any]], debut: datetime, fin: datetime
) -> list[tuple[datetime, str]]:
    """Ce que la boîte noire a lu du noyau sur la carte dans la plage, en clair.

    Les épisodes, avec la phrase écrite quand ils ont été lus, et les trous du
    suivi: une plage où le noyau n'était pas suivi ne dit pas « aucun blocage ».
    """
    dits: list[tuple[datetime, str]] = []
    for ligne in lignes:
        quand = _instant(ligne.get("quand", ""))
        if quand is None or not debut <= quand <= fin:
            continue
        quoi = ligne.get("quoi")
        if quoi == "carte graphique":
            dits.append((quand, str(ligne.get("texte") or ligne.get("genre") or "?")))
        elif quoi == "noyau perdu":
            erreur = ligne.get("erreur")
            dits.append(
                (
                    quand,
                    "suivi du noyau perdu"
                    + (f" (code {ligne['code']})" if ligne.get("code") is not None else "")
                    + (f" : {erreur}" if erreur else "")
                    + " ; un blocage de la carte ne se lit plus jusqu'à la reprise",
                )
            )
        elif quoi == "noyau repris":
            perte = (
                "sans perte (repris après la dernière ligne lue)"
                if ligne.get("sans_perte")
                else "les lignes du noyau écrites entre-temps ne sont pas lues"
            )
            dits.append((quand, f"suivi du noyau repris, {perte}"))
    return sorted(dits, key=lambda paire: paire[0])


def _constats_de_la_carte(moment: Moment, releves: list[dict[str, Any]]) -> list[str]:
    """Les blocages de la carte qui chevauchent le moment, de sa salle ou hors salle.

    Un blocage tient l'anneau pendant le délai du noyau AVANT sa ligne: il
    chevauche le moment si cet intervalle le touche. Hors salle compte pour
    toutes les salles: la carte est partagée, et au labo le 2 décembre 2026 les
    voisins d'un blocage ont perdu jusqu'à 2 s.
    """
    dits: list[str] = []
    for quand, ligne in _blocages(releves):
        if ligne.get("genre") != "blocage":
            continue
        salle = salle_du_blocage(ligne)
        if salle is not None and salle != moment.salle:
            continue
        delai = timedelta(milliseconds=_nombre(ligne.get("delai_ms")) or 0.0)
        if quand - delai <= moment.fin and quand >= moment.debut:
            dits.append(str(ligne.get("texte") or "la carte graphique s'est bloquée"))
    sans_suivi = [
        ligne
        for ligne in _releves_dans(releves, moment.debut, moment.fin)
        if ligne.get("noyau_suivi") is False
    ]
    if sans_suivi:
        dits.append("le noyau n'était pas suivi : un blocage de la carte n'aurait pas été lu")
    return dits


# -- les moments difficiles ------------------------------------------------------


def moments(
    fenetres: list[Fenetre], salle: int, lancements: Iterable[datetime] = ()
) -> list[Moment]:
    """Les moments difficiles d'une salle, d'après ses fenêtres de capture.

    Les images habituelles sont la médiane des fenêtres de la plage: 300 en 5 s
    pour un jeu à 60 images par seconde. Un moment qui commence peu après un
    lancement est marqué comme un démarrage: un jeu qui charge n'a pas d'images.
    """
    if not fenetres:
        return []
    habituelles = median(fenetre.images for fenetre in fenetres)
    if habituelles <= 0:
        return []
    trouves: list[Moment] = []
    for fenetre in fenetres:
        difficile = fenetre.images < PART_MIN * habituelles or fenetre.pire_ms >= TROU_MS
        if not difficile:
            continue
        perdues = max(0, round(habituelles - fenetre.images))
        dernier = trouves[-1] if trouves else None
        if dernier is not None and fenetre.fin - dernier.fin <= JOINDRE:
            dernier.fin = fenetre.fin
            dernier.pire_ms = max(dernier.pire_ms, fenetre.pire_ms)
            dernier.perdues += perdues
            dernier.attendues += round(habituelles)
            continue
        trouves.append(
            Moment(
                salle=salle,
                debut=fenetre.fin - FENETRE,
                fin=fenetre.fin,
                pire_ms=fenetre.pire_ms,
                perdues=perdues,
                attendues=round(habituelles),
            )
        )
    lances = sorted(lancements)
    for moment in trouves:
        if any(timedelta(0) <= moment.debut - lance <= DEMARRAGE for lance in lances):
            moment.constats.append("démarrage du jeu : il charge, sans images")
    return trouves


def moments_des_pages(
    pages: list[dict[str, Any]], salle: int, de_la_salle: list[Moment]
) -> list[Moment]:
    """Les trous à la réception ou à l'écran sans chute connue de la salle.

    La capture peut répéter une image, le navigateur peut tarder à la peindre.
    Les compteurs de la liaison se lisent séparément. Une page est
    nommée par son ordre d'apparition, jamais par son pseudo ou son compte. Une
    page cachée, même une partie de sa fenêtre, ne compte pas: un onglet en
    arrière-plan ne peint rien, et le 30 novembre 2026 l'une d'elles écrivait
    un trou de 145 s pendant que la salle produisait ses 60 images par seconde.
    Les trous successifs d'une même page font un seul moment.
    """
    ordre: dict[str, int] = {}
    trouves: list[Moment] = []
    for ligne in pages:
        if ligne.get("quoi") != "mesures" or ligne.get("banc"):
            continue
        if (ligne.get("salle") or {}).get("numéro") != salle:
            continue
        quand = _instant(ligne.get("quand", ""))
        vu = ligne.get("vu") or {}
        if quand is None or not isinstance(vu, dict):
            continue
        visite = str(ligne.get("visite") or "?")
        numero = ordre.setdefault(visite, len(ordre) + 1)
        page = vu.get("page")
        if (
            not isinstance(page, dict)
            or page.get("visible") is False
            or _nombre(page.get("cachéeMs")) != 0
        ):
            continue
        # Les 600 dernières arrivées peuvent encore contenir le trou précédent.
        # Les anciennes pages ne connaissaient que ce maximum glissant.
        ecarts = vu.get("écarts")
        pire = _nombre(ecarts.get("pire")) if isinstance(ecarts, dict) else None
        arrivees = vu.get("arrivées")
        if "écarts" not in vu and isinstance(arrivees, list) and len(arrivees) == 3:
            pire = _nombre(arrivees[2])
        pire = max(pire or 0.0, _nombre(vu.get("attente")) or 0.0, _nombre(vu.get("arrêt")) or 0.0)
        if pire < TROU_MS:
            continue
        duree = timedelta(seconds=_nombre(vu.get("s")) or 10.0)
        debut = quand - duree
        if any(moment.debut - JOINDRE <= quand and debut <= moment.fin for moment in de_la_salle):
            continue
        nom = f"page {numero}"
        place = (
            (vu.get("manette") or {}).get("place") if isinstance(vu.get("manette"), dict) else None
        )
        place = place if isinstance(place, int) and not isinstance(place, bool) else None
        precedent = next((un for un in reversed(trouves) if un.page == nom), None)
        if precedent is not None and debut - precedent.fin <= JOINDRE:
            precedent.fin = quand
            precedent.pire_ms = max(precedent.pire_ms, pire)
            continue
        trouves.append(
            Moment(
                salle=salle,
                debut=debut,
                fin=quand,
                pire_ms=pire,
                perdues=0,
                attendues=0,
                constats=[f"la page {numero} signale un trou sans chute de capture relevée"],
                page=nom,
                place=place,
            )
        )
    return trouves


def constats_de_liaison(
    moment: Moment, releves: list[dict[str, Any]], journee: list[dict[str, Any]] | None = None
) -> list[str]:
    """Ce que le serveur a vu de la liaison d'une page pendant son moment.

    Les relevés portent la liaison de chaque place depuis le 6 décembre 2026
    (`liaisons.py`). L'habitude est la médiane de l'aller-retour de la même place
    sur toute la `journee` (toute la journée, comme l'habitude du moteur: une
    plage courte qui contient l'épisode en ferait sa propre référence).

    Une entrée liée à plusieurs places ne compte pas: après un échange de places,
    un compte garde son ancienne place une minute (`liaisons.PLACE_GARDEE`), et
    sa liaison se mêlerait à celle du joueur qui l'a prise. Un compteur absent
    d'un relevé (la première lecture d'une connexion n'a pas d'écart) n'est pas
    un zéro: le texte dit sur combien de relevés il a été lu.
    """
    if moment.page is None or moment.place is None:
        return []

    def de_la_place(releve: dict[str, Any]) -> list[dict[str, Any]]:
        trouvees = []
        for entree in releve.get("liaisons") or []:
            places = entree.get("places") if isinstance(entree, dict) else None
            if (
                isinstance(places, list)
                and len(places) == 1
                and isinstance(places[0], dict)
                and places[0].get("salle") == moment.salle
                and places[0].get("place") == moment.place
            ):
                trouvees.append(entree)
        return trouvees if len(trouvees) == 1 else []

    dedans = _releves_dans(releves, moment.debut, moment.fin)
    pendant = [(releve, entree) for releve in dedans for entree in de_la_place(releve)]
    if not pendant:
        return []
    habitude = [
        rtt
        for releve in (journee if journee is not None else releves)
        if releve.get("quoi") == "relevé"
        for entree in de_la_place(releve)
        if (rtt := _nombre(entree.get("rtt_ms"))) is not None
    ]
    faits: list[str] = []
    rtt = _pire(_nombre(entree.get("rtt_ms")) for _, entree in pendant)
    if rtt is not None:
        faits.append(f"aller-retour TCP jusqu'à {rtt:.0f} ms (d'habitude {median(habitude):.0f})")

    def lus(cle: str) -> list[tuple[dict[str, Any], float]]:
        return [
            (releve, valeur)
            for releve, entree in pendant
            if (valeur := _nombre(entree.get(cle))) is not None
        ]

    def sur(compte: int) -> str:
        return "" if compte == len(pendant) else f" (lu sur {compte} relevés sur {len(pendant)})"

    if retransmis := lus("retransmis_kio_s"):
        total = sum(v * (_nombre(r.get("intervalle_s")) or 2.0) for r, v in retransmis)
        faits.append(f"{total:.0f} Kio retransmis{sur(len(retransmis))}")
    if lecteur := lus("lecteur_ms"):
        faits.append(
            f"envoi freiné par la page {sum(v for _, v in lecteur):.0f} ms{sur(len(lecteur))}"
        )
    if livre := lus("livre_mbit_s"):
        faits.append(
            f"débit livré au plus bas {min(v for _, v in livre):.1f} Mbit/s".replace(".", ",")
        )
    if not faits:
        return []
    return [f"liaison de la place {moment.place} vue du serveur : " + ", ".join(faits)]


# -- ce qui accompagnait un moment ---------------------------------------------------


def _releves_dans(releves: list[dict[str, Any]], debut: datetime, fin: datetime) -> list[dict]:
    """Les relevés dont l'intervalle chevauche [debut, fin]: chacun couvre ses
    `intervalle_s` secondes jusqu'à son heure."""
    dedans: list[dict[str, Any]] = []
    for ligne in releves:
        if ligne.get("quoi") != "relevé" or ligne.get("premier"):
            continue
        quand = _instant(ligne.get("quand", ""))
        intervalle = _nombre(ligne.get("intervalle_s")) or 2.0
        if quand is None:
            continue
        if quand >= debut and quand - timedelta(seconds=intervalle) <= fin:
            dedans.append(ligne)
    return dedans


def _moteurs_de(releve: dict[str, Any], salle: int) -> list[dict[str, Any]]:
    return [
        moteur
        for moteur in releve.get("moteurs") or []
        if isinstance(moteur, dict) and moteur.get("salle") == salle
    ]


def _somme(valeurs: Iterable[float | None]) -> float | None:
    vues = [valeur for valeur in valeurs if valeur is not None]
    return sum(vues) if vues else None


def _pire(valeurs: Iterable[float | None]) -> float | None:
    vues = [valeur for valeur in valeurs if valeur is not None]
    return max(vues) if vues else None


def _qui_attend(releves: list[dict[str, Any]]) -> str | None:
    """Les processus vus endormis sur le disque, par leur conteneur ou leur unité."""
    compte: dict[str, int] = {}
    for releve in releves:
        attente = releve.get("en_attente_disque") or {}
        for un in attente.get("processus") or []:
            if not isinstance(un, dict):
                continue
            nom = un.get("conteneur") or un.get("processus") or un.get("unite") or "?"
            compte[str(nom)] = compte.get(str(nom), 0) + int(_nombre(un.get("nombre")) or 0)
    if not compte:
        return None
    rangs = sorted(compte.items(), key=lambda paire: -paire[1])[:5]
    return ", ".join(f"{nom} ({nombre} fil{'s' if nombre > 1 else ''})" for nom, nombre in rangs)


def _pluriel(nombre: float, mot: str) -> str:
    return f"{nombre:.0f} {mot}{'s' if round(nombre) >= 2 else ''}"


def _echanges_de_la_salle(dedans: list[dict[str, Any]], salle: int) -> dict[str, float] | None:
    """Ce que la salle a lu et écrit pendant le moment, en Kio et en opérations.

    Par relevé, le plus grand des périphériques et pas leur somme: un conteneur
    sur LVM compte chaque lecture deux fois, sur le volume et sur le disque.
    Rien quand aucun relevé ne portait le disque de la salle.
    """
    total = {"lu": 0.0, "ecrit": 0.0, "lectures": 0.0, "ecritures": 0.0}
    vu = False
    for releve in dedans:
        duree = _nombre(releve.get("intervalle_s"))
        if duree is None:
            continue
        for moteur in _moteurs_de(releve, salle):
            par = [x for x in (moteur.get("disque") or {}).values() if isinstance(x, dict)]
            if not par:
                continue
            vu = True
            for cle, nom in (
                ("lu", "lu_kio_s"),
                ("ecrit", "ecrit_kio_s"),
                ("lectures", "lectures_s"),
                ("ecritures", "ecritures_s"),
            ):
                total[cle] += duree * max(_nombre(x.get(nom)) or 0.0 for x in par)
    return total if vu else None


def _attente_de_la_salle(
    attente: float, dedans: list[dict[str, Any]], salle: int, bloques: list[str]
) -> str:
    """L'attente « disque » de la salle, et ce qu'elle a lu et écrit pendant ce temps.

    Le texte dit les deux et ne choisit pas: 502 ms pour une lecture se lisent
    d'elles-mêmes. Sans lecture, sans écriture et sans défaut de page majeur, il
    le dit en clair, sans nommer de cause.
    """
    echanges = _echanges_de_la_salle(dedans, salle)
    majeurs = _somme(
        _nombre((moteur.get("memoire") or {}).get("defauts_majeurs"))
        for releve in dedans
        for moteur in _moteurs_de(releve, salle)
    )
    texte = f"la salle a attendu {attente:.0f} ms comptés comme disque"
    if echanges is None:
        texte += " (ses lectures n'étaient pas relevées)"
    elif not any(echanges.values()) and not majeurs:
        texte += (
            " sans rien lire ni écrire (une page de mémoire verrouillée ou déplacée"
            " se compte ainsi)"
        )
    else:
        faits = [
            f"{_pluriel(echanges['lectures'], 'lecture')} ({echanges['lu']:.0f} Kio)",
            f"{_pluriel(echanges['ecritures'], 'écriture')} ({echanges['ecrit']:.0f} Kio)",
        ]
        if majeurs:
            faits.append(f"{_pluriel(majeurs, 'défaut')} de page lu sur le disque")
        texte += ", pour " + ", ".join(faits)
    if bloques:
        texte += f", fils bloqués : {', '.join(bloques[:4])}"
    return texte


def _autres(releves: list[dict[str, Any]]) -> str | None:
    """Les processus hors de la salle qui ont pris au moins `AUTRES_PCT` d'un cœur.

    La moyenne porte sur les relevés qui les mesuraient: un relevé sans le champ
    `autres` (d'avant le 2 décembre 2026) ne compte ni pour zéro ni pour rien.
    """
    mesures = [releve for releve in releves if isinstance(releve.get("autres"), list)]
    if not mesures:
        return None
    totaux: dict[str, float] = {}
    lieux: dict[str, str] = {}
    for releve in mesures:
        for un in releve["autres"]:
            if not isinstance(un, dict) or not isinstance(un.get("nom"), str):
                continue
            pct = _nombre(un.get("cpu_pct"))
            if pct is None:
                continue
            totaux[un["nom"]] = totaux.get(un["nom"], 0.0) + pct
            if lieu := un.get("conteneur") or un.get("unite"):
                lieux[un["nom"]] = str(lieu)
    forts = sorted(
        ((total / len(mesures), nom) for nom, total in totaux.items()),
        reverse=True,
    )
    forts = [(pct, nom) for pct, nom in forts if pct >= AUTRES_PCT][:3]
    if not forts:
        return None
    return ", ".join(
        f"{nom}{f' ({lieux[nom]})' if nom in lieux else ''} {pct:.0f} % d'un cœur"
        for pct, nom in forts
    )


def constats(
    moment: Moment,
    releves: list[dict[str, Any]],
    habitude_moteur: float | None,
    compilations: list[datetime],
    evenements: list[Evenement],
) -> list[str]:
    """Ce que les relevés qui chevauchent le moment ont mesuré d'inhabituel."""
    dits: list[str] = []
    dedans = _releves_dans(releves, moment.debut, moment.fin)
    pendant = [
        evenement.quoi
        for evenement in evenements
        if evenement.salle == moment.salle and moment.debut <= evenement.quand <= moment.fin
    ]
    # La carte graphique d'abord: un blocage explique tout un moment à lui seul,
    # et il s'écrit à part des relevés, qu'il y en ait ou non.
    dits.extend(_constats_de_la_carte(moment, releves))
    if not dedans:
        dits.append("aucun relevé de la boîte noire ne chevauche ce moment")
        if pendant:
            dits.append("pendant : " + ", ".join(pendant))
        return dits
    moteurs = [moteur for releve in dedans for moteur in _moteurs_de(releve, moment.salle)]

    # Le disque: la salle elle-même, puis la machine (SSD ou NAS), puis qui. Le
    # noyau compte comme « disque » toute attente d'une page: lue sur le disque,
    # mais aussi verrouillée ou en cours de déplacement. Le 1er décembre 2026, la
    # salle a attendu 502 ms ainsi sans lire ni écrire un octet: ce qu'elle a lu
    # pendant le moment dit lequel des deux on regarde.
    salle_disque = _somme(
        _nombre((moteur.get("disque_attente_ms") or {}).get("some")) for moteur in moteurs
    )
    machine_disque = _somme(
        _nombre(((releve.get("pression_ms") or {}).get("io") or {}).get("full"))
        for releve in dedans
    )
    bloques = sorted({nom for moteur in moteurs for nom in moteur.get("fils_bloques") or []})
    if salle_disque is not None and salle_disque >= ATTENTE_DISQUE_MS:
        dits.append(_attente_de_la_salle(salle_disque, dedans, moment.salle, bloques))
    if machine_disque is not None and machine_disque >= ATTENTE_DISQUE_MS:
        texte = (
            f"la machine a attendu {machine_disque:.0f} ms comptés comme disque "
            "(SSD, NAS ou pages de mémoire)"
        )
        if salle_disque is None:
            texte += " (l'attente de la salle seule n'était pas encore relevée)"
        dits.append(texte)
    disques = [
        disque
        for releve in dedans
        for disque in (releve.get("disques") or {}).values()
        if isinstance(disque, dict)
    ]
    occupe = _pire(_nombre(disque.get("occupe_pct")) for disque in disques)
    latence = _pire(
        _nombre(disque.get(cle)) for disque in disques for cle in ("lecture_ms", "ecriture_ms")
    )
    if (occupe is not None and occupe >= 50) or (latence is not None and latence >= 5):
        dits.append(
            f"SSD occupé jusqu'à {occupe or 0:.0f} %, une opération jusqu'à {latence or 0:.1f} ms"
        )
    nas = [
        montage
        for releve in dedans
        for montage in (releve.get("nfs") or {}).values()
        if isinstance(montage, dict)
    ]
    aller = _pire(_nombre(montage.get("aller_retour_ms")) for montage in nas)
    delais = _somme(_nombre(montage.get("delais")) for montage in nas) or 0
    if (aller is not None and aller >= 50) or delais > 0:
        dits.append(
            f"NAS : un aller-retour jusqu'à {aller or 0:.0f} ms, {delais:.0f} délai(s) dépassé(s)"
        )
    if qui := _qui_attend(dedans):
        dits.append(f"bloqués dans le noyau : {qui}")

    # Le processeur.
    file = _pire(
        _nombre(fil.get("file_ms_s"))
        for moteur in moteurs
        for fil in moteur.get("fils") or []
        if isinstance(fil, dict)
    )
    if file is not None and file >= FILE_MS_S:
        dits.append(f"un fil du jeu a attendu un cœur jusqu'à {file:.0f} ms par seconde")
    brides = _somme(_nombre((moteur.get("cgroup") or {}).get("brides")) for moteur in moteurs)
    if brides:
        dits.append(f"le conteneur de la salle a été bridé {brides:.0f} fois")

    # La mémoire.
    directes = _somme(
        _nombre((releve.get("vmstat") or {}).get(cle))
        for releve in dedans
        for cle in ("compact_stall", "allocstall_normal", "allocstall_movable", "pswpin")
    )
    if directes is not None and directes >= MEMOIRE_DIRECTES:
        dits.append(f"la mémoire a été réclamée ou compactée {directes:.0f} fois, ou relue du swap")
    relues = _somme(_nombre((moteur.get("memoire") or {}).get("relues")) for moteur in moteurs)
    if relues is not None and relues >= 1000:
        dits.append(f"la salle a relu {relues:.0f} pages de fichier évincées de la mémoire")
    deplacees = _somme(
        _nombre((releve.get("vmstat") or {}).get("pgmigrate_success")) for releve in dedans
    )
    if deplacees is not None and deplacees >= PAGES_NOYAU:
        texte = (
            f"le noyau a déplacé {deplacees:.0f} pages de mémoire ({deplacees * 4 / 1024:.0f} Mio)"
        )
        reveils = _somme(
            _nombre((releve.get("vmstat") or {}).get("compact_daemon_wake")) for releve in dedans
        )
        if reveils:
            texte += f", son compacteur réveillé {reveils:.0f} fois"
        dits.append(texte)
    liberees = _somme(
        _nombre((releve.get("vmstat") or {}).get("pgsteal_kswapd")) for releve in dedans
    )
    if liberees is not None and liberees >= PAGES_NOYAU:
        dits.append(f"le noyau a libéré {liberees:.0f} pages de mémoire en arrière-plan (kswapd)")
    if autres := _autres(dedans):
        dits.append(f"hors de la salle : {autres}")

    # La carte graphique.
    voisins: set[str] = set()
    for releve in dedans:
        tenants = releve.get("voisins_gpu") or {}
        if tenants.get("jellyfin_ffmpeg"):
            voisins.add("un transcodage de Jellyfin")
        for un in tenants.get("kfd") or []:
            voisins.add(f"{un.get('nom') or 'un processus'} (ROCm)")
    if voisins:
        dits.append("la carte graphique était partagée : " + ", ".join(sorted(voisins)))
    occupe_gpu = _pire(_nombre((releve.get("gpu") or {}).get("occupe_pct")) for releve in dedans)
    if occupe_gpu is not None and occupe_gpu >= 95:
        dits.append(f"la carte graphique était occupée à {occupe_gpu:.0f} %")

    # Le jeu lui-même.
    fils = [fil for moteur in moteurs for fil in moteur.get("fils") or [] if isinstance(fil, dict)]
    chargement = _pire(
        _nombre(fil.get("cpu_pct")) for fil in fils if fil.get("nom") == FIL_CHARGEMENT
    )
    if chargement is not None and chargement >= CHARGEMENT_PCT:
        dits.append(f"le jeu chargeait (fil de décompression à {chargement:.0f} %)")
    gc = _pire(
        _somme(
            _nombre(fil.get("cpu_pct"))
            for fil in moteur.get("fils") or []
            if isinstance(fil, dict) and "GC" in str(fil.get("nom"))
        )
        for moteur in moteurs
    )
    if gc is not None and gc >= GC_PCT:
        dits.append(f"le ramasse-miettes .NET tournait à {gc:.0f} % d'un cœur")
    compiles = sum(1 for quand in compilations if moment.debut <= quand <= moment.fin)
    if compiles:
        dits.append(f"{compiles} shader(s) compilé(s) pendant le moment (cache Mesa)")
    calcul = median(
        [pct for moteur in moteurs if (pct := _nombre(moteur.get("cpu_pct"))) is not None] or [0]
    )
    if habitude_moteur and calcul and calcul < MOTEUR_PART * habitude_moteur:
        dits.append(
            f"le moteur a moins calculé que d'habitude ({calcul:.0f} % contre "
            f"{habitude_moteur:.0f} %) : il attendait quelque chose"
        )

    # Le réseau de la machine.
    retransmis = _pire(_nombre((releve.get("tcp") or {}).get("retransmis_s")) for releve in dedans)
    if retransmis is not None and retransmis >= 100:
        dits.append(f"{retransmis:.0f} segments TCP retransmis par seconde")

    expliques = [
        dit
        for dit in dits
        if not dit.startswith(("démarrage", "le moteur a moins", "le noyau n'était pas suivi"))
    ]
    if not expliques and not moment.constats:
        dits.append("rien de mesuré n'accompagne ce moment")
    if pendant:
        dits.append("pendant : " + ", ".join(pendant))
    return dits


def habitude_du_moteur(releves: list[dict[str, Any]], salle: int) -> float | None:
    """Ce que le moteur d'une salle calcule d'habitude, en % d'un cœur: la médiane."""
    valeurs = [
        pct
        for releve in releves
        if releve.get("quoi") == "relevé"
        for moteur in _moteurs_de(releve, salle)
        if (pct := _nombre(moteur.get("cpu_pct"))) is not None
    ]
    return median(valeurs) if valeurs else None


def compilations_mesa(racines: Iterable[Path], debut: datetime, fin: datetime) -> list[datetime]:
    """L'heure de chaque entrée du cache Mesa écrite dans la plage, hors `index` et `marker`.

    Le pilote écrit une entrée par programme compilé (constat RYU-1 du 26 novembre
    2026). Le cache d'un jeu est sous `<titre>/mesa`; un dossier illisible ne
    compte rien, il ne dit pas « aucune compilation ».
    """
    heures: list[datetime] = []
    bornes = (debut.timestamp(), fin.timestamp())
    for racine in racines:
        for dossier, _, fichiers in os.walk(racine):
            for nom in fichiers:
                if nom in ("index", "marker"):
                    continue
                try:
                    quand = os.stat(Path(dossier) / nom).st_mtime
                except OSError:
                    continue
                if bornes[0] <= quand <= bornes[1]:
                    heures.append(datetime.fromtimestamp(quand, tz=debut.tzinfo))
    return sorted(heures)
