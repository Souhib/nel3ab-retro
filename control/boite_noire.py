"""Relire la boîte noire d'une soirée, par tranches de dix secondes.

La machine et les pages sur la même ligne: la cadence que les joueurs ont vue, le
fil le plus occupé de l'émulateur, le GPU, la température, l'allocateur de la
mémoire vidéo, et ce que la boîte noire elle-même a coûté. Puis les captures du
jour, avec leur raison.

    just boite-noire                          aujourd'hui
    just boite-noire 2026-09-14               ce jour-là
    just boite-noire 2026-09-14 00:15-00:40   seulement cette plage
    just boite-noire 2026-11-27 --phases 00:33-00:36,00:36-00:39
                                              ces phases côte à côte
    just chronologie 2026-11-30 16:00-16:10   les moments difficiles de la plage,
                                              et ce qui les accompagnait
    just chronologie 2026-11-30 16:00-16:10 --salle 1 --page /tmp/c.html
                                              une salle, et la page des courbes

Comparer des phases refuse celles qui n'ont pas tourné sur le même noyau
(`lire.comparer_phases`), et sort alors avec le code 2.
"""

import sys
from datetime import date, datetime, time, timedelta, tzinfo
from pathlib import Path
from typing import Any

from nel3ab_control.boite_noire.chronologie import (
    Evenement,
    Moment,
    carte_graphique,
    compilations_mesa,
    constats,
    constats_de_liaison,
    evenements_worker,
    habitude_du_moteur,
    moments,
    moments_des_pages,
    salle_du_blocage,
)
from nel3ab_control.boite_noire.lire import (
    NoyauxDifferentsError,
    captures,
    charger,
    comparer_phases,
    tranches,
)
from nel3ab_control.boite_noire.profil import captures_du_moment
from nel3ab_control.boite_noire.profil import constat as constat_du_profil
from nel3ab_control.boite_noire.resume import Fenetre, fenetres_capture, lire_commande
from nel3ab_control.boite_noire.vue import page
from nel3ab_control.journal import _zone
from nel3ab_control.settings import Settings


def _plage(texte: str) -> tuple[time, time]:
    debut, _, fin = texte.partition("-")
    return time.fromisoformat(debut), time.fromisoformat(fin)


def _ligne(entree: dict[str, Any]) -> str:
    morceaux = [entree["quand"].strftime("%H:%M:%S")]
    pages = entree.get("pages")
    morceaux.append(
        f"pages {pages['mediane']:4.0f} img/s (min {pages['min']:3.0f}, {pages['pages']})"
        if pages
        else "pages      -"
    )
    fil = entree.get("fil")
    morceaux.append(f"{fil['nom'][:16]:16} {fil['cpu_pct']:5.1f} %" if fil else " " * 24)
    for cle, forme in (
        ("arrivee_max", "reçue {:4.0f} ms"),
        ("aller_retour", "manette {:3.0f} ms"),
        ("moteur_pct", "moteur {:5.0f} %"),
        ("gpu_pct", "gpu {:3.0f} %"),
        ("horloge", "{:>8}"),
        ("tctl", "{:4.1f} °C"),
        ("mhz", "{:4.0f} MHz"),
        ("blocs", "blocs {:>7.0f}"),
        ("objets", "objets {:>6.0f}"),
        ("boite_noire_pct", "bn {:3.1f} %"),
        # Le temps volé et les voisins de la carte, depuis le 27 novembre 2026.
        ("file_ms_s", "file {:4.1f} ms/s"),
        ("compactions", "compact {:3.0f}"),
        ("voisins", "voisins {:1.0f}"),
        # Le disque, le NAS et l'attente de la salle, depuis le 30 novembre 2026.
        ("disque_pct", "ssd {:3.0f} %"),
        ("disque_ms", "{:5.1f} ms/op"),
        ("salle_disque_ms", "salle attend {:4.0f} ms"),
        ("nas_ms", "nas {:5.1f} ms"),
    ):
        if cle in entree:
            morceaux.append(forme.format(entree[cle]))
    return "  ".join(morceaux)


def _phases(releves: list[dict[str, Any]], pages: list[dict[str, Any]], texte: str) -> None:
    """Les phases côte à côte, ou le refus de les comparer."""
    try:
        phases = comparer_phases(releves, pages, [_plage(une) for une in texte.split(",")])
    except NoyauxDifferentsError as refus:
        print(f"comparaison refusée: {refus}", file=sys.stderr)
        raise SystemExit(2) from refus
    for phase in phases:
        fil = phase["fil_pct_mediane"]
        cadence = phase["pages_mediane"]
        print(
            f"{phase['phase']}  noyau {phase['noyau']}  {phase['releves']} relevés  "
            + (f"fil principal {fil:5.1f} %  " if fil is not None else "fil principal -  ")
            + (f"pages {cadence:4.0f} img/s" if cadence is not None else "pages -")
        )


def _quand(ligne: dict[str, Any]) -> datetime | None:
    try:
        quand = datetime.fromisoformat(ligne["quand"])
    except (KeyError, TypeError, ValueError):
        return None
    return quand if quand.tzinfo is not None else None


def _profil_du_moment(
    moment: Moment, reglages: Settings, releves: list[dict[str, Any]], zone: tzinfo
) -> list[str]:
    """Ce que le profil d'avant d'une capture dit du moment, s'il y en a un.

    La seconde d'avant le moment en fait partie: ses fenêtres de 5 s se closent
    sur la fin du trou, et l'émulateur s'arrête avant que la page le voie.
    """
    for dossier in captures_du_moment(
        reglages.boite_noire_dir / "captures", moment.salle, moment.debut, moment.fin, zone
    ):
        dit = constat_du_profil(
            dossier,
            moment.debut - timedelta(seconds=1),
            moment.fin,
            releves,
            zone,
            lire_commande,
        )
        if dit is not None:
            return [dit]
    return []


def _chronologie(restants: list[str], reglages: Settings) -> None:
    """Les moments difficiles d'une plage, et la page de ses courbes sur demande."""
    zone = _zone(reglages.journal_zone)
    jour = datetime.now(tz=zone).date()
    plage: tuple[time, time] | None = None
    salles: list[int] | None = None
    chemin: Path | None = None
    while restants:
        argument = restants.pop(0)
        if argument == "--salle" and restants:
            salles = [int(restants.pop(0))]
        elif argument == "--page" and restants:
            chemin = Path(restants.pop(0))
        elif "-" in argument and ":" in argument:
            plage = _plage(argument)
        else:
            jour = date.fromisoformat(argument)
    debut = datetime.combine(jour, plage[0] if plage else time(0), tzinfo=zone)
    fin = datetime.combine(jour, plage[1] if plage else time(23, 59, 59), tzinfo=zone)
    # Toute la journée pour l'habitude du moteur: une plage courte qui contient
    # le gel en ferait sa propre référence.
    du_jour = charger(reglages.boite_noire_dir / "releves" / f"{jour.isoformat()}.jsonl")
    releves = [
        ligne
        for ligne in du_jour
        if (quand := _quand(ligne)) is not None and debut <= quand <= fin + timedelta(seconds=2)
    ]
    pages = [
        ligne
        for ligne in charger(reglages.journal_dir / f"{jour.isoformat()}.jsonl")
        if (quand := _quand(ligne)) is not None and debut <= quand <= fin
    ]
    if salles is None:
        vues = {
            moteur.get("salle")
            for ligne in releves
            for moteur in ligne.get("moteurs") or []
            if isinstance(moteur, dict)
        }
        salles = sorted(salle for salle in vues if isinstance(salle, int)) or [1, 2, 3]
    etat = Path.home() / ".local/state/nel3ab"
    racines = [*etat.glob("switch/*/mesa"), *etat.glob("switch2/*/mesa")]
    compilations = compilations_mesa(racines, debut, fin)
    print(
        f"Chronologie du {jour.isoformat()}, {debut:%H:%M:%S} → {fin:%H:%M:%S}, "
        f"heure de {reglages.journal_zone}"
    )
    tous: list[Moment] = []
    evenements: list[Evenement] = []
    fenetres: dict[int, list[Fenetre]] = {}
    for salle in salles:
        code, sortie, erreur = lire_commande(
            [
                *("journalctl", "-u", f"nel3ab-worker@{salle}"),
                *("--since", f"@{debut.timestamp():.3f}", "--until", f"@{fin.timestamp():.3f}"),
                *("--no-pager", "-o", "short-iso-precise"),
            ],
            60,
        )
        if code != 0:
            print(f"salle {salle} : journal illisible ({erreur.strip()[:120]})")
            continue
        les_siens = evenements_worker(sortie, salle)
        evenements.extend(les_siens)
        fenetres[salle] = [f for f in fenetres_capture(sortie) if debut <= f.fin <= fin]
        lances = [e.quand for e in les_siens if e.quoi.startswith("jeu lancé")]
        de_la_salle = moments(fenetres[salle], salle, lances)
        habitude = habitude_du_moteur(du_jour, salle)
        for moment in de_la_salle + moments_des_pages(pages, salle, de_la_salle):
            moment.constats.extend(constats(moment, releves, habitude, compilations, les_siens))
            moment.constats.extend(constats_de_liaison(moment, releves))
            if moment.page is None:
                moment.constats.extend(_profil_du_moment(moment, reglages, releves, zone))
            tous.append(moment)
        perdues = sum(m.perdues for m in de_la_salle)
        print(
            f"salle {salle} : {len(fenetres[salle])} fenêtres de capture, "
            f"{len(de_la_salle)} moment(s) difficile(s), {perdues} image(s) perdue(s)"
        )
        for evenement in les_siens:
            if evenement.quoi.startswith(("jeu lancé", "changement", "moteur arrêté", "salle fer")):
                print(f"  {evenement.quand.astimezone(zone):%H:%M:%S}  {evenement.quoi}")
    # La carte graphique, toutes salles: un blocage hors salle touche aussi les salles.
    carte = carte_graphique(releves, debut, fin)
    if carte:
        print("\nla carte graphique (lu dans le noyau) :")
    for quand, texte in carte:
        print(f"  {quand.astimezone(zone):%H:%M:%S}  {texte}")
    evenements.extend(
        Evenement(quand, salle_du_blocage(ligne), str(ligne.get("texte") or "carte graphique"))
        for ligne in releves
        if ligne.get("quoi") == "carte graphique" and (quand := _quand(ligne)) is not None
    )
    for moment in sorted(tous, key=lambda m: m.debut):
        qui = moment.page or f"salle {moment.salle}"
        perte = (
            f", {moment.perdues} images perdues sur {moment.attendues}" if moment.attendues else ""
        )
        print(
            f"\n{moment.debut.astimezone(zone):%H:%M:%S} → {moment.fin.astimezone(zone):%H:%M:%S}"
            f"  {moment.duree_s:3.0f} s  {qui}  pire trou {moment.pire_ms:.0f} ms{perte}"
        )
        for dit in moment.constats:
            print(f"   · {dit}")
    if chemin is not None:
        chemin.write_text(
            page(
                f"Chronologie du {jour.isoformat()}",
                debut,
                fin,
                zone,
                releves,
                fenetres,
                sorted(tous, key=lambda m: m.debut),
                evenements,
            ),
            encoding="utf-8",
        )
        print(f"\npage écrite : {chemin}")


def main(arguments: list[str]) -> None:
    reglages = Settings()
    if arguments[:1] == ["chronologie"]:
        _chronologie(list(arguments[1:]), reglages)
        return
    jour = datetime.now(tz=_zone(reglages.journal_zone)).date()
    debut = fin = None
    phases: str | None = None
    restants = list(arguments)
    while restants:
        argument = restants.pop(0)
        if argument == "--phases":
            if not restants:
                raise SystemExit("--phases attend une liste: 00:33-00:36,00:36-00:39")
            phases = restants.pop(0)
        elif "-" in argument and ":" in argument:
            debut, fin = _plage(argument)
        else:
            jour = date.fromisoformat(argument)
    releves = charger(reglages.boite_noire_dir / "releves" / f"{jour.isoformat()}.jsonl")
    pages = charger(reglages.journal_dir / f"{jour.isoformat()}.jsonl")
    if phases is not None:
        _phases(releves, pages, phases)
        return
    lignes = tranches(releves, pages, debut=debut, fin=fin)
    # L'heure est celle des joueurs, pas l'UTC des journaux des salles: le
    # 21 novembre 2026, l'écart d'une heure a fait chercher une partie au mauvais
    # endroit. « pages » compte les images arrivées, médiane et minimum des pages.
    print(f"{jour.isoformat()}, heure de {reglages.journal_zone}; pages: images reçues par seconde")
    if not lignes:
        garde = reglages.boite_noire_jours
        print(f"rien d'écrit le {jour.isoformat()}: la boîte noire garde {garde} jours")
    for entree in lignes:
        print(_ligne(entree))
    trouvees = captures(reglages.boite_noire_dir / "captures", jour)
    if trouvees:
        print(f"\ncaptures du {jour.isoformat()}:")
    for capture in trouvees:
        chute = capture.get("details") or {}
        mediane = f", médiane {chute['mediane']} img/s" if chute.get("mediane") is not None else ""
        raison = capture.get("raison", "?")
        if raison == "reset-gpu":
            raison = f"reset GPU : {chute.get('texte') or '?'}"
        echecs = [cle for cle, code in (capture.get("codes") or {}).items() if code != 0]
        print(
            f"  {capture['dossier']}  {raison}{mediane}"
            + (f"  (échecs: {', '.join(echecs)})" if echecs else "")
        )
    # Ce que la boîte noire a lu du noyau sur la carte graphique, et ses trous.
    zone = _zone(reglages.journal_zone)
    debut_jour = datetime.combine(jour, debut or time(0), tzinfo=zone)
    fin_jour = datetime.combine(jour, fin or time(23, 59, 59, 999999), tzinfo=zone)
    carte = carte_graphique(releves, debut_jour, fin_jour)
    if carte:
        print(f"\nla carte graphique le {jour.isoformat()} (lu dans le noyau):")
    for quand, texte in carte:
        print(f"  {quand.astimezone(zone):%H:%M:%S}  {texte}")


if __name__ == "__main__":
    main(sys.argv[1:])
