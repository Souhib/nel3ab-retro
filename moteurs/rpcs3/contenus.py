"""Installe la mise à jour ou les contenus additionnels d'un titre PS3 dans son partage.

    /usr/bin/python3 -m moteurs.rpcs3.contenus verifier  --config CONF --titre ETAT/TITRE PKG...
    /usr/bin/python3 -m moteurs.rpcs3.contenus installer --config CONF --titre ETAT/TITRE PKG...

CONF est la configuration des salles PS3 (~/.config/nel3ab/ps3.json).

Pour le propriétaire, à la main, quand aucune salle PS3 ne tourne: aucune
salle ne charge ce module (socle/test_regles.py), et aucun essai ne le lance
contre ~/.local/state/nel3ab ni avec le vrai Docker. ETAT/TITRE est le dossier
d'un titre sous la clé `state` de la configuration, en minuscules comme le
worker le crée (`~/.local/state/nel3ab/ps3/bles01717`). Ce qui est installé va
dans `partage-rpcs3/game` de ce titre, que les salles partagent (ADR D73), et
le reçu `partage-rpcs3/contenus.json` le dit aux salles (ADR D76).

`verifier` lit l'en-tête en clair de chaque paquet et dit où il irait, sans
rien écrire. `installer` refuse, avant toute commande Docker et pour tous les
paquets à la fois:

- un fichier qui n'est pas un paquet PKG de PS3 entier (magie, plateforme,
  taille annoncée égale à celle du fichier);
- un paquet dont le type de publication n'est pas 0x8000, celui des paquets
  que Sony a finalisés (`PKG_RELEASE_TYPE_RELEASE`, unpkg.h:23-24 de la
  26c0f450). 0x0000 est un paquet de développement ou fait à la main: le
  correctif « BO2-FIX » reçu avec les autres le 4 décembre 2026 en est un, avec
  un content ID d'éditeur EP9000 pour un jeu d'Activision (EP0002);
- un contenu qui n'appartient pas au titre: le titre de son content ID n'est ni
  celui du dossier ni un titre que le disque déclare
  (`adaptateur.CONTENUS_D_UN_AUTRE_TITRE`), ou le dossier où RPCS3
  l'installerait n'est pas un dossier de ce titre;
- un type de contenu qui ne s'installe pas dans dev_hdd0/game (thème, licence,
  avatar...), et une DRM autre que locale (2) ou libre (3): la DRM « réseau »
  demande un compte PSN activé, qu'aucune salle n'a;
- un contenu payant (DRM 2) dont la licence `<content ID>.rap` n'est pas dans
  le dossier `licences` de la configuration: installé, il ne s'ouvrirait pas.

Une mise à jour (drapeau PATCH de la métadonnée 3) passe avant les contenus de
son dossier. RPCS3 vérifie qu'une mise à jour vise la version installée
(TARGET_APP_VER contre l'APP_VER du PARAM.SFO du dossier, unpkg.cpp:723-790):
au labo du 4 décembre 2026, il a refusé la 1.19 de Black Ops II seule, qui
vise la 1.09. Mais un contenu installé écrit son propre PARAM.SFO dans le même
dossier, sans APP_VER, et RPCS3 laisse alors passer sans comparer: la même
1.19 s'est installée après un contenu. L'outil refuse donc une mise à jour
après un contenu du même appel, ou sur un dossier dont le PARAM.SFO n'a pas
d'APP_VER. `--sans-controle-de-version` passe outre, sur décision du
propriétaire, et le reçu le garde (`controle_de_version`).

Puis il refuse si une salle PS3 tourne (un conteneur étiqueté
`nel3ab.room-root` qui monte l'état PS3 ou le moteur RPCS3 de la
configuration, ce que porte aussi le conteneur où une salle privée fait sa
copie) ou si un conteneur monte le partage, s'il ne prend pas le verrou
d'écriture du partage (`ecrivain.lock`, celui des salles), et s'il ne prend
pas seul le verrou des lecteurs (`lecteurs.lock`), que chaque salle qui
n'écrit pas le partage tient en partage, de sa préparation à l'arrêt de ses
conteneurs: une salle préparée dont le conteneur n'a pas encore démarré
n'est pas encore un conteneur, et une salle qui arrive pendant l'outil
refuse au lieu de lire un dossier que RPCS3 réécrit (revue du 5 décembre
2026, la nuit). Les verrous pris, il rend d'abord à son emplacement (ou à son
archive, après une « partie neuve ») le dossier d'une personne qu'une salle
tuée a laissé prêté au partage, et ce que sa partie y a créé
(`adaptateur.rendre_les_prets`, ADR D73, troisième amendement): son conteneur
monte dev_hdd0/game en écriture. Chaque
paquet passe alors seul dans un conteneur bâti comme celui d'une salle, sans
manette ni carte: l'image et le moteur de la configuration, aucun réseau,
aucune capacité, le compte de l'hôte, le dev_hdd0/game du partage en écriture
et le paquet en lecture seule. RPCS3 y tourne en `--headless --installpkg`:
`--no-gui` refuse d'installer (rpcs3.cpp:1146-1189).

POURQUOI la ligne du journal décide, et pas le code de sortie. RPCS3
0.0.44-20683 rend 0 après une installation, réussie ou non (rpcs3.cpp:1187),
puis plante en se démontant: le conteneur est sorti sur 127, après une
installation réussie comme après un refus, au labo du 4 décembre 2026. 127 est
aussi le code de Docker pour une commande introuvable. Un paquet est donc
installé si RPCS3 a écrit « Successfully installed /paquet/paquet.pkg » dans
un journal neuf et si la sortie est 0 ou 127; un autre code refuse, même avec
la ligne.

Le reçu s'écrit après chaque paquet installé, en entier puis renommé (aucun
lecteur ne voit un reçu à moitié écrit), sans suivre de lien. Il garde une
entrée par content ID (la dernière), et, depuis le 5 décembre 2026 au soir,
l'historique de chaque paquet installé dans le dossier du titre, dans l'ordre:
chemin, SHA-256, content ID, version, rang. Une salle privée refait cette suite
dans son emplacement (ADR D76 amendé). Un reçu d'avant l'historique qui a déjà
des paquets au dossier du titre garde un historique nul: l'outil ne sait pas
lesquels ni dans quel ordre. Un paquet déjà dans le reçu ou l'historique avec la
même empreinte ne repasse pas: relancer la suite des 32 mises à jour de
LittleBigPlanet 2 ne réinstalle pas la première par-dessus la dernière. Le
journal de RPCS3 de chaque paquet est gardé sous un nom neuf, jamais écrasé. Le
premier paquet que RPCS3 refuse arrête la suite: ceux d'avant restent installés
et dans le reçu.

Codes de sortie: 0 fait; 10 refusé avant toute installation (le message dit
pourquoi); 11 un paquet refusé par RPCS3; 12 fait, mais une salle PS3 a
démarré pendant l'installation (elle a pu lire un dossier à moitié écrit: la
relancer). python3 sort sur 1 d'une exception imprévue, que 10 à 12 ne
recouvrent pas.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import struct
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from moteurs.rpcs3 import adaptateur
from moteurs.socle import fiche
from moteurs.socle.lancement import DEPOT, ROOM_LABEL

#: Les codes de sortie de l'outil, aucun n'est celui d'une exception de python3.
REFUS, RATE, SALLE_PENDANT = 10, 11, 12
#: L'en-tête en clair d'un paquet (PKGHeader, unpkg.h:103-118): magie, type de
#: publication, plateforme, métadonnées, taille, puis le content ID à 0x30.
MAGIE = b"\x7fPKG"
ENTETE = 0xC0
PUBLIE = 0x8000
PS3 = 0x0001
#: Les types de contenu que RPCS3 installe dans dev_hdd0/game/<dossier>
#: (`get_install_path`, unpkg.cpp:861-912): les 115 paquets PS3 du
#: propriétaire sont 4. Un thème, une licence ou un avatar irait ailleurs.
TYPES_DE_CONTENU = {4: "données de jeu", 5: "programme de jeu"}
DRMS = {adaptateur.DRM_LOCALE: "locale (licence .rap)", 3: "libre"}
#: Des bornes qu'aucun paquet du propriétaire n'approche (9 métadonnées, 240 octets).
METADONNEES_MAX, METADONNEES_OCTETS = 64, 4096
#: Le conteneur d'un paquet, son journal et sa ligne de succès sont ceux de l'adaptateur:
#: la salle privée installe par le même chemin dans son emplacement (ADR D76 amendé,
#: 5 décembre 2026 au soir), et une salle ne charge pas ce module.
PATCH = adaptateur.PATCH
ETIQUETTE = adaptateur.ETIQUETTE
#: Plus long que toute installation vue au labo (un paquet de 1,4 Go en moins d'une
#: minute); au-delà, le conteneur est arrêté et le paquet refusé.
DELAI_S = 30 * 60

Executer = Callable[..., subprocess.CompletedProcess]
Paquet = adaptateur.Paquet
InstallationRateeError = adaptateur.InstallationRateeError
executer = adaptateur.executer


class RefusError(RuntimeError):
    """Refusé avant toute installation: rien n'a été écrit dans le partage."""


def lire_entete(chemin: Path) -> Paquet:
    """Ce que l'en-tête en clair d'un paquet dit de lui, ou un refus qui le nomme.

    Le dossier d'installation suit RPCS3 (`read_metadata`, unpkg.cpp:249-253 et
    423-432): le titre du content ID (octets 55 à 63 de l'en-tête), sauf si la
    métadonnée 0xA en nomme un, après ses 8 premiers octets.
    """
    if not chemin.is_file():
        raise RefusError(f"{chemin}: pas un fichier")
    with chemin.open("rb") as fichier:
        entete = fichier.read(ENTETE)
        if len(entete) < ENTETE or entete[:4] != MAGIE:
            raise RefusError(f"{chemin}: pas un paquet PKG")
        publication, plateforme, debut, nombre, octets = struct.unpack(">HHIII", entete[4:0x14])
        (taille,) = struct.unpack(">Q", entete[0x18:0x20])
        cid = entete[0x30:0x54].split(b"\0")[0].decode("ascii", "replace")
        if publication != PUBLIE:
            raise RefusError(
                f"{chemin}: type de publication 0x{publication:04x}, pas 0x{PUBLIE:04x}: "
                f"un paquet que Sony n'a pas finalisé ({cid})"
            )
        if plateforme != PS3:
            raise RefusError(f"{chemin}: plateforme 0x{plateforme:04x}, pas la PS3")
        forme = adaptateur.CONTENT_ID.fullmatch(cid)
        if forme is None:
            raise RefusError(f"{chemin}: content ID {cid!r} hors de la forme de la PS3")
        if taille != chemin.stat().st_size:
            raise RefusError(
                f"{chemin}: taille annoncée {taille} octets, le fichier en a "
                f"{chemin.stat().st_size} (paquet coupé, ou en plusieurs parties)"
            )
        if nombre > METADONNEES_MAX or octets > METADONNEES_OCTETS:
            raise RefusError(f"{chemin}: {nombre} métadonnées sur {octets} octets")
        fichier.seek(debut)
        brut = fichier.read(octets)
    meta: dict[int, bytes] = {}
    position = 0
    for _ in range(nombre):
        if position + 8 > len(brut):
            raise RefusError(f"{chemin}: métadonnées coupées")
        cle, longueur = struct.unpack(">II", brut[position : position + 8])
        meta[cle] = brut[position + 8 : position + 8 + longueur]
        position += 8 + longueur
    if len(meta.get(1, b"")) < 4 or len(meta.get(2, b"")) < 4:
        raise RefusError(f"{chemin}: ni DRM ni type de contenu dans les métadonnées")
    (drm,) = struct.unpack(">I", meta[1][:4])
    (type_de_contenu,) = struct.unpack(">I", meta[2][:4])
    drapeaux = struct.unpack(">I", meta[3][:4])[0] if len(meta.get(3, b"")) >= 4 else 0
    dossier = forme.group(1)
    if len(meta.get(0xA, b"")) > 8:
        dossier = meta[0xA][8:].split(b"\0")[0].decode("ascii", "replace")
    taille_du_fichier = chemin.stat().st_size
    return Paquet(
        chemin, cid, forme.group(1), dossier, drm, type_de_contenu, taille_du_fichier, drapeaux
    )


def titre_du_dossier(config: dict, dossier: Path) -> str:
    """Le titre en majuscules d'un dossier `<state>/<titre>` de la configuration, ou un refus."""
    etat = config.get("state")
    if not isinstance(etat, str) or not etat:
        raise RefusError("la configuration ne nomme pas `state`")
    if dossier.is_symlink():
        raise RefusError(f"{dossier} est un lien: l'outil ne le suit pas")
    if dossier.resolve().parent != Path(etat).resolve():
        raise RefusError(f"{dossier} n'est pas un titre de {etat}")
    if not adaptateur.TITRE.fullmatch(dossier.name) or dossier.name != dossier.name.lower():
        raise RefusError(f"{dossier.name} n'est pas un titre PS3 en minuscules (bles01717)")
    return dossier.name.upper()


def verifier(config: dict, dossier: Path, chemins: list[Path]) -> list[Paquet]:
    """Chaque paquet lu et vérifié pour ce titre, sans rien écrire, ou le premier refus."""
    titre = titre_du_dossier(config, dossier)
    permis = adaptateur.titres_permis(titre)
    paquets = [lire_entete(chemin.resolve()) for chemin in chemins]
    payants = [p for p in paquets if p.drm == adaptateur.DRM_LOCALE]
    if payants and not config.get("licences"):
        raise RefusError(
            f"{payants[0].chemin.name} demande sa licence, et la configuration ne nomme "
            "aucun dossier `licences`"
        )
    try:
        licences = adaptateur.lire_licences(config, permis) if payants else {}
    except ValueError as erreur:
        raise RefusError(str(erreur)) from None
    for paquet in paquets:
        nom = paquet.chemin
        if ":" in str(nom) or "," in str(nom):
            raise RefusError(f"{nom}: un « : » ou une « , » couperait son montage Docker")
        if paquet.titre not in permis:
            raise RefusError(
                f"{nom.name}: {paquet.content_id} est un contenu de {paquet.titre}, "
                f"pas de {' ni de '.join(permis)}"
            )
        if not (
            adaptateur.DOSSIER_DE_CONTENU.fullmatch(paquet.dossier)
            and paquet.dossier.startswith(paquet.titre)
        ):
            raise RefusError(
                f"{nom.name}: RPCS3 l'installerait dans {paquet.dossier!r}, "
                f"pas dans un dossier de {paquet.titre}"
            )
        if paquet.type_de_contenu not in TYPES_DE_CONTENU:
            raise RefusError(
                f"{nom.name}: type de contenu {paquet.type_de_contenu}, qui ne s'installe "
                "pas dans dev_hdd0/game"
            )
        if paquet.drm not in DRMS:
            raise RefusError(
                f"{nom.name}: DRM {paquet.drm}, ni locale (2) ni libre (3): un compte PSN "
                "activé la demanderait"
            )
        if paquet.drm == adaptateur.DRM_LOCALE and paquet.content_id not in licences:
            raise RefusError(
                f"{nom.name}: sa licence {paquet.content_id}.rap n'est pas dans "
                f"{config['licences']}"
            )
    return paquets


def version_installee(partage: Path, dossier: str) -> str | None:
    """L'APP_VER du PARAM.SFO de game/<dossier> du partage: None sans PARAM.SFO, ""
    quand il n'en porte pas (celui d'un contenu). Lu sans suivre de lien."""
    return adaptateur.version_du_dossier(partage, "game", dossier)


def verifier_l_ordre(partage: Path, paquets: list[Paquet]) -> None:
    """Chaque mise à jour avant les contenus de son dossier, ou un refus (voir le module)."""
    for rang, paquet in enumerate(paquets):
        if not paquet.drapeaux & PATCH:
            continue
        avant = [
            p for p in paquets[:rang] if p.dossier == paquet.dossier and not p.drapeaux & PATCH
        ]
        if avant:
            raise RefusError(
                f"{paquet.chemin.name}: une mise à jour passe avant les contenus de son dossier, "
                f"et {avant[0].chemin.name} est avant elle: changer l'ordre des paquets"
            )
        if version_installee(partage, paquet.dossier) == "":
            raise RefusError(
                f"{paquet.chemin.name}: game/{paquet.dossier}/PARAM.SFO n'a pas d'APP_VER (celui "
                "d'un contenu): RPCS3 ne vérifierait pas la version que la mise à jour vise. "
                "Retirer ce dossier et le reçu de ses contenus, installer les mises à jour dans "
                "l'ordre, puis les contenus; ou --sans-controle-de-version"
            )


def conteneurs_genants(config: dict, partage: Path, lancer: Executer) -> list[str]:
    """Les conteneurs qui tournent et touchent à ce partage: chaque salle PS3 (étiquette
    des salles, et l'état PS3 ou le moteur RPCS3 monté), et tout conteneur qui monte le
    partage. Une salle d'une autre console, ou Jellyfin, n'en est pas."""
    liste = lancer(["docker", "ps", "--format", "{{.Names}}"])
    if liste.returncode != 0:
        # Sans réponse de dockerd, la liste est vide: ce n'est pas « aucune salle ».
        raise RefusError(f"docker ps a échoué ({liste.returncode}): {liste.stderr.strip()}")
    noms = liste.stdout.split()
    if not noms:
        return []
    inspectes = lancer(
        [
            "docker",
            "inspect",
            "--format",
            "{{.Name}}\t{{json .Config.Labels}}\t{{json .Mounts}}",
            *noms,
        ]
    ).stdout
    etat = Path(config["state"]).resolve()
    moteur = Path(config["engine"]).resolve()
    genants = []
    for ligne in inspectes.splitlines():
        if not ligne.strip():
            continue
        nom, etiquettes, montes = ligne.split("\t")
        sources = [Path(m.get("Source") or "/") for m in json.loads(montes) or []]
        salle = ROOM_LABEL in (json.loads(etiquettes) or {}) and any(
            s.is_relative_to(etat) or s.is_relative_to(moteur) for s in sources
        )
        if salle or any(s.is_relative_to(partage) for s in sources):
            genants.append(nom.lstrip("/"))
    return genants


def lire_recu_complet(partage: Path, titre: str) -> tuple[list[dict], list[dict] | None]:
    """Les entrées du reçu et son historique tels qu'écrits, après la vérification de la
    salle.

    Un reçu d'avant l'historique (sans la clé) commence un historique vide s'il n'a rien
    au dossier du titre. Sinon l'historique est nul, et le reste: l'outil ne sait ni
    quels paquets y sont allés ni dans quel ordre (ses entrées ne gardent que le dernier
    paquet de chaque content ID), et une salle privée garde la salle d'avant
    (`adaptateur.SANS_HISTORIQUE`). Black Ops II est dans ce cas en production.
    """
    adaptateur.lire_le_recu(partage, titre)
    racine = adaptateur.ouvrir_dossier(partage)
    if racine is None:
        return [], []
    try:
        octets = adaptateur.lire_sans_lien(
            racine, adaptateur.RECU, adaptateur.RECU_MAX, partage / adaptateur.RECU
        )
    except FileNotFoundError:
        return [], []
    finally:
        os.close(racine)
    brut = json.loads(octets)
    if "historique" in brut:
        return brut["contenus"], brut["historique"]
    au_titre = [e for e in brut["contenus"] if e["dossier"] == titre]
    return brut["contenus"], None if au_titre else []


def ecrire_recu(
    partage: Path, titre: str, entrees: list[dict], historique: list[dict] | None
) -> None:
    """Le reçu en entier sous un nom partiel, puis renommé: jamais à moitié lu.

    `historique`: chaque paquet installé dans le dossier du titre, dans l'ordre, une
    entrée par paquet (les 32 mises à jour de LittleBigPlanet 2 portent un seul content ID,
    et `contenus` n'en garde que la dernière). Une clé de plus au format 1: une salle
    d'avant l'ignore, et lit le reste comme avant.
    """
    texte = json.dumps(
        {
            "format": adaptateur.RECU_FORMAT,
            "titre": titre,
            "contenus": entrees,
            "historique": historique,
        },
        indent=1,
        ensure_ascii=False,
    )
    adaptateur.ecrire_en_entier(partage, adaptateur.RECU, texte + "\n")


def installer_un(config: dict, partage: Path, paquet: Paquet, lancer: Executer) -> tuple[dict, str]:
    """Un paquet dans son conteneur, dans le dev_hdd0/game du partage, puis l'entrée du
    reçu, ou InstallationRateeError."""
    lue = fiche.lire(DEPOT / "moteurs/rpcs3/moteur.json")
    return adaptateur.installer_un_paquet(
        config,
        lue.executable,
        partage,
        (partage, ("game",)),
        paquet,
        lancer,
        f"nel3ab-contenus-ps3-{paquet.titre.lower()}-{os.getpid()}",
        [f"{ETIQUETTE}={partage}"],
        DELAI_S,
    )


def dire(ligne: dict) -> None:
    """Une ligne JSON par paquet sur la sortie, écrite tout de suite."""
    sys.stdout.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def installer(
    config: dict,
    dossier: Path,
    chemins: list[Path],
    executer: Executer = executer,
    sans_controle_de_version: bool = False,
) -> int:
    """Chaque paquet dans le partage du titre, dans l'ordre; le code de sortie de l'outil."""
    titre = titre_du_dossier(config, dossier)
    dossier = dossier.resolve()
    paquets = verifier(config, dossier, chemins)
    for cle in ("image", "engine"):
        if not isinstance(config.get(cle), str) or not config[cle]:
            raise RefusError(f"la configuration ne nomme pas `{cle}`")
    partage = dossier / adaptateur.PARTAGE
    if not sans_controle_de_version:
        verifier_l_ordre(partage, paquets)
    if genants := conteneurs_genants(config, partage, executer):
        raise RefusError(f"des conteneurs tournent sur la PS3 ou ce partage: {', '.join(genants)}")
    dossier.mkdir(exist_ok=True)
    adaptateur.creer_sans_lien(dossier, adaptateur.PARTAGE)
    with contextlib.ExitStack() as tenus:
        if not adaptateur.tenir(partage, tenus):
            raise RefusError(f"une salle tient {partage / adaptateur.VERROU}")
        # Une salle préparée qui lit le partage, même si son conteneur n'a pas encore démarré
        # (`conteneurs_genants` ne le voit pas encore): l'outil réécrirait en place ce qu'elle
        # relie ou copie (revue du 5 décembre 2026, la nuit).
        if not adaptateur.ecarter_les_lecteurs(partage, tenus):
            raise RefusError(
                f"une salle lit le partage, de sa préparation à l'arrêt de ses conteneurs: elle "
                f"tient {partage / adaptateur.LECTEURS}"
            )
        # Une salle tuée pendant sa partie a pu laisser le dossier d'une personne prêté au
        # dev_hdd0/game du partage, que le conteneur de l'outil monte en écriture, ou un
        # dossier que sa partie y a créé: ils retournent d'abord là où son registre le dit,
        # comme le ferait la prochaine salle qui écrit (ADR D73, troisième amendement).
        if (retour := adaptateur.rendre_les_prets(partage)) is not None:
            dire(
                {
                    "prets_rendus_rpcs3": list(retour.rendus),
                    "crees": list(retour.crees),
                    "a_son_archive": retour.a_l_archive,
                    "mis_de_cote": list(retour.mis_de_cote),
                    "vers": retour.vers,
                    "raisons": retour.raisons,
                }
            )
        adaptateur.creer_sans_lien(partage, "game")
        entrees, historique = lire_recu_complet(partage, titre)
        for paquet in paquets:
            somme = adaptateur.empreinte(paquet.chemin)
            deja = [
                e
                for e in (*entrees, *(historique or ()))
                if e["content_id"] == paquet.content_id and e.get("sha256") == somme
            ]
            dossier_la = adaptateur.ouvrir_dossier(partage, "game", paquet.dossier)
            if dossier_la is not None:
                os.close(dossier_la)
            if deja and dossier_la is not None:
                dire({"deja_installe": paquet.content_id, "dossier": paquet.dossier})
                continue
            entree, _texte = installer_un(config, partage, paquet, executer)
            entree["sha256"] = somme
            entree["controle_de_version"] = not (
                sans_controle_de_version and bool(paquet.drapeaux & PATCH)
            )
            entrees = [e for e in entrees if e["content_id"] != paquet.content_id] + [entree]
            if paquet.dossier == titre and historique is not None:
                historique.append(
                    {
                        "ordre": len(historique) + 1,
                        "content_id": paquet.content_id,
                        "dossier": paquet.dossier,
                        "paquet": str(paquet.chemin),
                        "sha256": somme,
                        # La forme que la salle accepte (« 01.33 »), sinon rien: une ligne
                        # inattendue de RPCS3 refuserait sinon chaque salle du titre. Une
                        # version vide ne fait que priver la salle de son repère d'APP_VER.
                        "version": entree["version"]
                        if adaptateur.VERSION_ANNONCEE.fullmatch(entree["version"])
                        else "",
                        "drm": paquet.drm,
                        "type_de_contenu": paquet.type_de_contenu,
                        "octets": paquet.octets,
                        "drapeaux": paquet.drapeaux,
                        "controle_de_version": entree["controle_de_version"],
                        "installe_le": entree["installe_le"],
                        "journal": entree["journal"],
                    }
                )
            ecrire_recu(partage, titre, entrees, historique)
            dire(
                {
                    "installe": paquet.content_id,
                    "dossier": paquet.dossier,
                    "secondes": entree["secondes"],
                }
            )
    if genants := conteneurs_genants(config, partage, executer):
        sys.stderr.write(
            f"installé, mais ces conteneurs ont démarré pendant: {', '.join(genants)}; "
            "relancer leur salle\n"
        )
        return SALLE_PENDANT
    return 0


def principal(arguments: list[str]) -> int:
    analyse = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    analyse.add_argument("action", choices=("verifier", "installer"))
    analyse.add_argument("--config", type=Path, required=True)
    analyse.add_argument("--titre", type=Path, required=True)
    analyse.add_argument("paquets", type=Path, nargs="+")
    analyse.add_argument(
        "--sans-controle-de-version",
        action="store_true",
        help="installer une mise à jour sur un dossier dont le PARAM.SFO n'a pas d'APP_VER",
    )
    options = analyse.parse_args(arguments)
    try:
        try:
            config = json.loads(options.config.read_text())
        except OSError as erreur:
            raise RefusError(f"configuration illisible: {erreur}") from None
        if options.action == "verifier":
            for paquet in verifier(config, options.titre, options.paquets):
                ligne = {**paquet._asdict(), "chemin": str(paquet.chemin)}
                sys.stdout.write(json.dumps(ligne, ensure_ascii=False) + "\n")
            return 0
        return installer(
            config,
            options.titre,
            options.paquets,
            sans_controle_de_version=options.sans_controle_de_version,
        )
    except (RefusError, fiche.FicheInvalideError, ValueError) as refus:
        sys.stderr.write(f"installation refusée: {refus}\n")
        return REFUS
    except InstallationRateeError as rate:
        sys.stderr.write(f"installation ratée: {rate}\n")
        return RATE


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:]))
