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
configuration) ou si un conteneur monte le partage, et s'il ne prend pas le
verrou d'écriture du partage (`ecrivain.lock`, celui des salles). Chaque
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
lecteur ne voit un reçu à moitié écrit), sans suivre de lien. Un paquet déjà
dans le reçu avec la même empreinte ne repasse pas. Le premier paquet que
RPCS3 refuse arrête la suite: ceux d'avant restent installés et dans le reçu.

Codes de sortie: 0 fait; 10 refusé avant toute installation (le message dit
pourquoi); 11 un paquet refusé par RPCS3; 12 fait, mais une salle PS3 a
démarré pendant l'installation (elle a pu lire un dossier à moitié écrit: la
relancer). python3 sort sur 1 d'une exception imprévue, que 10 à 12 ne
recouvrent pas.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from moteurs.rpcs3 import adaptateur
from moteurs.socle import disque, fiche
from moteurs.socle.emplacement import ouvrir_sans_lien, sans_lien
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
#: Le drapeau d'une mise à jour dans la métadonnée 3 (`PKG_FLAG_PATCH`, unpkg.h:88).
PATCH = 0x10
#: Un PARAM.SFO tient en quelques centaines d'octets; 64 Kio le bornent.
SFO_MAX = 64 << 10
#: Le dossier de travail de RPCS3, à la racine du partage, refait pour chaque paquet:
#: sa configuration, son journal. Aucune salle ne le monte.
TRAVAIL = "installation"
#: Les journaux de RPCS3 des paquets installés, gardés à côté du reçu.
JOURNAUX = "journaux-contenus"
#: Là où le conteneur voit le dossier de travail et le paquet.
RUN_DATA = "/run-data"
PAQUET = "/paquet/paquet.pkg"
#: Le journal de RPCS3 dans le dossier de travail: $XDG_CACHE_HOME/rpcs3/RPCS3.log.
JOURNAL = ("home", ".cache", "rpcs3", "RPCS3.log")
JOURNAL_MAX = 64 << 20
#: L'étiquette du conteneur d'installation: pas celle d'une salle, la boîte noire
#: ne le prend pas pour une partie.
ETIQUETTE = "nel3ab.contenus-ps3"
#: Plus long que toute installation vue au labo (un paquet de 1,4 Go en moins d'une
#: minute); au-delà, le conteneur est arrêté et le paquet refusé.
DELAI_S = 30 * 60
#: Le poids processeur du conteneur (cgroup cpu.weight d'environ 5 sur 100): une
#: installation n'est attendue par personne et cède la place à une partie, à
#: Jellyfin ou à un labo qui mesure. Son seul coût: elle dure plus sous charge.
POIDS = "128"
#: Sortie 0, ou 127: le plantage de RPCS3 0.0.44-20683 au démontage après
#: --installpkg, mesuré au labo le 4 décembre 2026 (voir le module).
FINS_CONNUES = (0, 127)
SUCCES = re.compile(
    r"^·S [0-9:.]+ GUI: Successfully installed /paquet/paquet\.pkg "
    r"\(title_id=(?P<titre>[^,]*), title=(?P<nom>.*?), version=(?P<version>[^)\n]*)\)\.$",
    re.MULTILINE | re.DOTALL,
)
ERREUR = re.compile(r"^·[EF] .*$", re.MULTILINE)
VERSION = re.compile(r"^﻿?RPCS3 v(\S+)")
HEURE = "%Y-%m-%dT%H:%M:%SZ"

Executer = Callable[..., subprocess.CompletedProcess]


class RefusError(RuntimeError):
    """Refusé avant toute installation: rien n'a été écrit dans le partage."""


class InstallationRateeError(RuntimeError):
    """RPCS3 n'a pas installé un paquet; ceux d'avant restent installés."""


class Paquet(NamedTuple):
    chemin: Path
    content_id: str
    #: Le titre que porte le content ID.
    titre: str
    #: Le dossier de dev_hdd0/game où RPCS3 l'installe.
    dossier: str
    drm: int
    type_de_contenu: int
    octets: int
    #: Les drapeaux de la métadonnée 3: PATCH pour une mise à jour.
    drapeaux: int = 0


def executer(argv: list[str], delai: float | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603 -- programme fixe, tableau d'arguments, aucun shell
        argv, capture_output=True, text=True, check=False, timeout=delai
    )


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
    fd = adaptateur.ouvrir_dossier(partage, "game", dossier)
    if fd is None:
        return None
    try:
        octets = adaptateur.lire_sans_lien(
            fd, "PARAM.SFO", SFO_MAX, partage / "game" / dossier / "PARAM.SFO"
        )
    except FileNotFoundError:
        return None
    finally:
        os.close(fd)
    try:
        lu = disque.psf(octets).get("APP_VER")
    except disque.DisqueInvalideError:
        lu = None
    return lu if isinstance(lu, str) else ""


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


def lire_recu_complet(partage: Path, titre: str) -> list[dict]:
    """Les entrées du reçu telles qu'écrites, après la vérification de la salle."""
    adaptateur.lire_recu(partage, titre)
    racine = adaptateur.ouvrir_dossier(partage)
    if racine is None:
        return []
    try:
        octets = adaptateur.lire_sans_lien(
            racine, adaptateur.RECU, adaptateur.RECU_MAX, partage / adaptateur.RECU
        )
    except FileNotFoundError:
        return []
    finally:
        os.close(racine)
    return json.loads(octets)["contenus"]


def ecrire_recu(partage: Path, titre: str, entrees: list[dict]) -> None:
    """Le reçu en entier sous un nom partiel, puis renommé: jamais à moitié lu."""
    partiel = adaptateur.RECU + ".partiel"
    texte = json.dumps(
        {"format": adaptateur.RECU_FORMAT, "titre": titre, "contenus": entrees},
        indent=1,
        ensure_ascii=False,
    )
    sans_lien(partage, partiel)
    with ouvrir_sans_lien(partage, partiel) as fichier:
        fichier.write(texte + "\n")
        fichier.flush()
        os.fsync(fichier.fileno())
    racine = os.open(partage, adaptateur.DOSSIER)
    try:
        os.rename(partiel, adaptateur.RECU, src_dir_fd=racine, dst_dir_fd=racine)
        os.fsync(racine)
    finally:
        os.close(racine)


def empreinte(chemin: Path) -> str:
    somme = hashlib.sha256()
    with chemin.open("rb") as fichier:
        while bloc := fichier.read(1 << 20):
            somme.update(bloc)
    return somme.hexdigest()


def refaire_le_travail(partage: Path) -> Path:
    """Le dossier de travail de RPCS3, vidé de ce qu'une installation coupée a laissé.

    `shutil.rmtree` ne suit aucun lien sous Linux (`avoids_symlink_attacks`), et
    un lien à la place du dossier lui-même est refusé avant.
    """
    sans_lien(partage, TRAVAIL)
    if (partage / TRAVAIL).exists():
        shutil.rmtree(partage / TRAVAIL)
    point = (*adaptateur.RPCS3, "dev_hdd0", "game")
    # Le point de montage du jeu, créé par l'hôte: Docker le créerait sinon sous
    # root, et RPCS3 ne pourrait plus écrire le reste de dev_hdd0.
    adaptateur.creer_sans_lien(partage, TRAVAIL, *point)
    return partage / TRAVAIL


def commande(config: dict, partage: Path, travail: Path, paquet: Paquet, nom: str) -> list[str]:
    lue = fiche.lire(DEPOT / "moteurs/rpcs3/moteur.json")
    return [
        "docker",
        "run",
        "--rm",
        "--name",
        nom,
        "--label",
        f"{ETIQUETTE}={partage}",
        "--network",
        "none",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=512",
        f"--cpu-shares={POIDS}",
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        "-e",
        f"HOME={RUN_DATA}/home",
        "-e",
        f"XDG_CONFIG_HOME={RUN_DATA}/home/.config",
        "-e",
        f"XDG_CACHE_HOME={RUN_DATA}/home/.cache",
        "-v",
        f"{Path(config['engine']).resolve()}:/emulator:ro",
        "-v",
        f"{travail}:{RUN_DATA}",
        "-v",
        f"{partage / 'game'}:{adaptateur.dans_le_conteneur(adaptateur.PARTAGES['game'])}",
        "-v",
        f"{paquet.chemin}:{PAQUET}:ro",
        config["image"],
        f"/emulator/{lue.executable}",
        "--headless",
        "--installpkg",
        PAQUET,
    ]


def installer_un(config: dict, partage: Path, paquet: Paquet, lancer: Executer) -> tuple[dict, str]:
    """Un paquet dans son conteneur, puis l'entrée du reçu, ou InstallationRateeError."""
    travail = refaire_le_travail(partage)
    nom = f"nel3ab-contenus-ps3-{paquet.titre.lower()}-{os.getpid()}"
    debut = time.monotonic()
    try:
        fini = lancer(commande(config, partage, travail, paquet, nom), DELAI_S)
    except subprocess.TimeoutExpired:
        raise InstallationRateeError(
            f"{paquet.chemin.name}: RPCS3 n'a pas fini en {DELAI_S} s, conteneur arrêté"
        ) from None
    finally:
        # Un client docker coupé laisse son conteneur sous dockerd (ADR D55).
        lancer(["docker", "rm", "--force", nom])
    secondes = round(time.monotonic() - debut, 1)
    fd = adaptateur.ouvrir_dossier(travail, *JOURNAL[:-1])
    texte = ""
    if fd is not None:
        try:
            texte = adaptateur.lire_sans_lien(
                fd, JOURNAL[-1], JOURNAL_MAX, travail.joinpath(*JOURNAL)
            ).decode("utf-8", "replace")
        except FileNotFoundError:
            pass
        finally:
            os.close(fd)
    succes = SUCCES.search(texte)
    if succes is None or fini.returncode not in FINS_CONNUES:
        erreurs = [ligne.strip() for ligne in ERREUR.findall(texte)][:4]
        raise InstallationRateeError(
            f"{paquet.chemin.name} ({paquet.content_id}): RPCS3 ne l'a pas installé, "
            f"sortie {fini.returncode}, "
            + ("; ".join(erreurs) if erreurs else "aucune erreur dans son journal")
        )
    if adaptateur.ouvrir_dossier(partage, "game", paquet.dossier) is None:
        raise InstallationRateeError(
            f"{paquet.chemin.name}: RPCS3 dit l'avoir installé, mais game/{paquet.dossier} "
            "n'est pas un dossier du partage"
        )
    version = VERSION.match(texte)
    maintenant = time.strftime(HEURE, time.gmtime())
    garde = f"{JOURNAUX}/{maintenant.replace(':', '-')}-{paquet.content_id}.log"
    sans_lien(partage, JOURNAUX)
    with ouvrir_sans_lien(partage, *garde.split("/")) as copie:
        copie.write(texte)
    shutil.rmtree(travail)
    entree = {
        "content_id": paquet.content_id,
        "dossier": paquet.dossier,
        "drm": paquet.drm,
        "type_de_contenu": paquet.type_de_contenu,
        "paquet": paquet.chemin.name,
        "octets": paquet.octets,
        "sha256": "",
        "title_id": succes.group("titre"),
        "version": succes.group("version"),
        "rpcs3": version.group(1) if version else None,
        "sortie": fini.returncode,
        "secondes": secondes,
        "ligne": succes.group(0).removeprefix("·S ").split(" ", 1)[1],
        "installe_le": maintenant,
        "journal": garde,
    }
    return entree, texte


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
        adaptateur.creer_sans_lien(partage, "game")
        entrees = lire_recu_complet(partage, titre)
        for paquet in paquets:
            somme = empreinte(paquet.chemin)
            if (
                any(
                    e["content_id"] == paquet.content_id and e.get("sha256") == somme
                    for e in entrees
                )
                and adaptateur.ouvrir_dossier(partage, "game", paquet.dossier) is not None
            ):
                dire({"deja_installe": paquet.content_id, "dossier": paquet.dossier})
                continue
            entree, _texte = installer_un(config, partage, paquet, executer)
            entree["sha256"] = somme
            entree["controle_de_version"] = not (
                sans_controle_de_version and bool(paquet.drapeaux & PATCH)
            )
            entrees = [e for e in entrees if e["content_id"] != paquet.content_id] + [entree]
            ecrire_recu(partage, titre, entrees)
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
