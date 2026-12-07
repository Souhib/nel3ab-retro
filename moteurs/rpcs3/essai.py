"""Les réglages d'essai de RPCS3: un faux moteur, un faux firmware, un disque factice,
des paquets dont seul l'en-tête en clair est vrai, et un faux `docker` qui les installe.

Un module d'ESSAI: aucune salle ne le charge (moteurs/socle/test_regles.py).
"""

import json
import re
import struct
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from moteurs.rpcs3 import contenus
from moteurs.socle.fiche import Fiche
from moteurs.socle.lancement import DEPOT

sys.path.insert(0, str(DEPOT / "docker/dore"))

import images  # docker/dore n'est pas un paquet: son chemin vient d'être posé

#: Le disque de Naruto Storm 3 Full Burst (Europe), en minuscules comme le worker l'envoie.
NARUTO = "bles01951"


def disque(titre: str = "BLES01951", eboot: bytes = b"SCE\x00\x00\x00\x00\x02") -> bytes:
    """Un disque PS3 déchiffré: PARAM.SFO avec son TITLE_ID, EBOOT.BIN en SELF."""
    return images.iso(
        {
            "PS3_DISC.SFB": b".SFB",
            "PS3_GAME/PARAM.SFO": images.psf({"TITLE_ID": titre, "CATEGORY": "DG"}),
            "PS3_GAME/USRDIR/EBOOT.BIN": eboot + b"\x00" * 64,
        }
    )


def firmware(racine: Path, version: str = "release:04.9300:") -> Path:
    """Un dev_flash installé, réduit à son fichier de version et à un module."""
    dossier = racine / "firmware" / "dev_flash"
    (dossier / "vsh/etc").mkdir(parents=True)
    (dossier / "vsh/etc/version.txt").write_text(f"{version}\nbuild:68500,20260108:\n")
    (dossier / "sys/external").mkdir(parents=True)
    (dossier / "sys/external/libsysutil.sprx").write_bytes(b"module")
    return dossier


def reglages_essai(racine: Path, lue: Fiche) -> dict:
    """Une configuration PS3 complète, dont chaque chemin est sous `racine`."""
    executable = racine / "moteur" / lue.executable
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"faux moteur")
    return {
        "image": "sha256:essai",
        "engine": str(racine / "moteur"),
        "state": str(racine / "state"),
        "firmware": str(firmware(racine)),
        "refresh_hz": 120,
        "captures_s": 30,
    }


#: Le contenu par défaut d'un paquet d'essai: un contenu payant de Black Ops II.
BO2_DLC = "EP0002-BLES01717_00-CODBLACKOPS2DLC2"
#: Ce que RPCS3 0.0.44-20683 écrit, au labo du 4 décembre 2026, en tête de journal
#: et pour un paquet installé (le titre du paquet de LittleBigPlanet tient sur deux lignes).
ENTETE_DU_JOURNAL = "\ufeffRPCS3 v0.0.44-20683-26c0f450 Alpha | master\nArchitecture: x64\n"
GABARIT_DU_SUCCES = (
    "·S 0:00:00.123793 GUI: Successfully installed /paquet/paquet.pkg "
    "(title_id={titre}, title=LittleBigPlanet™\nDownloadable Content, version={version}).\n"
)
SUCCES = GABARIT_DU_SUCCES.replace("{version}", "01.00")
#: Le refus de la mise à jour 1.19 de Black Ops II sans la 1.09, au labo.
REFUS_DE_VERSION = (
    "·E 0:00:00.086572 {PKG Installer} PKG: A target app version is required (01.09), "
    "but no PARAM.SFO was found for BLES01717. (path='/run-data/home/.config/rpcs3/dev_hdd0/"
    "game/BLES01717/PARAM.SFO', error=Not found)\n"
    "·E 0:00:00.091540 GUI: Cannot install /paquet/paquet.pkg.\n"
)


def paquet(
    chemin: Path,
    cid: str = BO2_DLC,
    publication: int = 0x8000,
    plateforme: int = 1,
    drm: int = 2,
    type_de_contenu: int = 4,
    dossier: str | None = None,
    taille: int | None = None,
    drapeaux: int = 0x8,
) -> Path:
    """Un paquet PS3 dont seul l'en-tête en clair est vrai (PKGHeader, unpkg.h:103-118).

    Les métadonnées suivent à 0xC0: DRM (1), type de contenu (2), et le dossier
    d'installation (0xA) quand `dossier` est donné, précédé de 8 octets comme
    dans les paquets de LittleBigPlanet.
    """
    meta = (
        struct.pack(">III", 1, 4, drm)
        + struct.pack(">III", 2, 4, type_de_contenu)
        + struct.pack(">III", 3, 4, drapeaux)
    )
    nombre = 3
    if dossier is not None:
        valeur = bytes(8) + dossier.encode() + bytes(0x20 - len(dossier))
        meta += struct.pack(">II", 0xA, len(valeur)) + valeur
        nombre += 1
    donnees = b"donnees chiffrees du paquet" * 4
    total = 0xC0 + len(meta) + len(donnees)
    entete = (
        b"\x7fPKG"
        + struct.pack(">HHIII", publication, plateforme, 0xC0, nombre, len(meta))
        + struct.pack(">I", 3)
        + struct.pack(">QQQ", total if taille is None else taille, 0xC0 + len(meta), len(donnees))
        + cid.encode().ljust(0x30, b"\0")
    )
    entete = entete.ljust(0xC0, b"\0")
    chemin.write_bytes(entete + meta + donnees)
    return chemin


def montages(argv: list[str]) -> dict[str, str]:
    """Chaque `-v source:cible[:ro]` d'une commande, par cible."""
    trouves = {}
    for n, valeur in enumerate(argv):
        if valeur == "-v":
            source, cible, *_ro = argv[n + 1].split(":")
            trouves[cible] = source
    return trouves


#: Un RPCS3 qui n'écrit aucun journal (tué avant, ou exécutable introuvable).
SANS_JOURNAL = object()


class FauxDocker:
    """`docker` tel que le labo l'a vu: `ps` et `inspect` des conteneurs qui tournent,
    `run` qui écrit le journal de RPCS3 et le dossier installé dans les montages,
    puis sort sur 127 (le plantage de RPCS3 au démontage, après --installpkg).

    Appelé comme l'outil l'appelle (`executer(argv, delai)`) ou comme `subprocess.run`
    (`timeout=`), pour la salle privée. `versions` donne, par nom de fichier du
    paquet, la version que RPCS3 annonce; une mise à jour (drapeau PATCH) écrit
    alors un PARAM.SFO qui porte cet APP_VER, comme RPCS3 au labo. `trop_long`:
    chaque `run` dépasse son délai."""

    def __init__(
        self,
        journal: str | None = None,
        sortie: int = 127,
        conteneurs=(),
        ps: int = 0,
        versions: dict[str, str] | None = None,
        trop_long: bool = False,
    ):
        self.journal = journal
        self.sortie = sortie
        self.conteneurs = list(conteneurs)
        #: La sortie de `docker ps`: 1 quand dockerd ne répond pas.
        self.ps = ps
        self.versions = versions or {}
        self.trop_long = trop_long
        self.appels: list[list[str]] = []
        #: Le délai donné à chaque `docker run`, dans l'ordre.
        self.delais: list[float | None] = []

    def __call__(self, argv: list[str], delai: float | None = None, **options):
        argv = [str(valeur) for valeur in argv]
        self.appels.append(list(argv))
        delai = options.get("timeout", delai)
        sortie, texte = 0, ""
        if argv[:2] == ["docker", "ps"]:
            texte = "".join(f"{nom}\n" for nom, _etiquettes, _montages in self.conteneurs)
            sortie = self.ps
        elif argv[:2] == ["docker", "inspect"]:
            texte = "".join(
                f"{nom}\t{json.dumps(etiquettes)}\t"
                f"{json.dumps([{'Source': s, 'Destination': '/x'} for s in sources])}\n"
                for nom, etiquettes, sources in self.conteneurs
                if nom in argv
            )
        elif argv[:2] == ["docker", "run"]:
            self.delais.append(delai)
            if self.trop_long:
                raise subprocess.TimeoutExpired(argv, delai or 0)
            sortie = self.installer(argv)
        return subprocess.CompletedProcess(argv, sortie, texte, "")

    def installer(self, argv: list[str]) -> int:
        vus = montages(argv)
        travail = Path(vus["/run-data"])
        jeu = Path(vus["/run-data/home/.config/rpcs3/dev_hdd0/game"])
        source = Path(vus["/paquet/paquet.pkg"])
        paquet_lu = contenus.lire_entete(source)
        if self.journal is None:
            version = self.versions.get(source.name, "01.00")
            texte = ENTETE_DU_JOURNAL + GABARIT_DU_SUCCES.format(
                titre=paquet_lu.titre, version=version
            )
            (jeu / paquet_lu.dossier / "USRDIR").mkdir(parents=True, exist_ok=True)
            # RPCS3 remplace le PARAM.SFO pour une mise à jour, et laisse celui qui est là pour
            # un contenu (« PKG: Didn't overwrite …/BCES00850/PARAM.SFO », labo maj-lbp).
            sfo = jeu / paquet_lu.dossier / "PARAM.SFO"
            if paquet_lu.drapeaux & contenus.PATCH:
                sfo.write_bytes(
                    images.psf({"TITLE_ID": paquet_lu.titre, "CATEGORY": "GD", "APP_VER": version})
                )
            elif not sfo.exists():
                sfo.write_bytes(images.psf({"TITLE_ID": paquet_lu.titre, "CATEGORY": "GD"}))
            (jeu / paquet_lu.dossier / "USRDIR" / f"{source.name}.edat").write_bytes(b"NPD")
        elif self.journal is SANS_JOURNAL:
            return self.sortie
        else:
            texte = self.journal
        (travail / "home/.cache/rpcs3").mkdir(parents=True, exist_ok=True)
        (travail / "home/.cache/rpcs3/RPCS3.log").write_text(texte)
        return self.sortie

    def runs(self) -> list[list[str]]:
        return [argv for argv in self.appels if argv[:2] == ["docker", "run"]]


class Dockerd:
    """Un dockerd réduit à ce que la salle et `stop_orphans` lui demandent: des conteneurs
    nommés, leurs étiquettes, leurs montages, en marche ou arrêtés.

    Comme le vrai (Docker 29.3, vu le 5 décembre 2026): un conteneur lancé avec `--rm`
    disparaît dès qu'il s'arrête, et `docker rm` d'un conteneur qui n'est plus là sort
    sur 1; `docker ps` sans `--all` ne liste que ceux qui tournent, et `--filter
    label=K=V` ne garde que ceux dont l'étiquette vaut V. `check=True` lève, comme
    `subprocess.run`. Appelé comme `subprocess.run` (`lancement.run`) ou comme l'outil.
    """

    def __init__(self, reseaux: dict[str, dict] | None = None) -> None:
        #: nom -> (étiquettes, montages [(source, cible, en écriture)], en marche, --rm)
        self.conteneurs: dict[str, tuple[dict, list[tuple[str, str, bool]], bool, bool]] = {}
        #: Ce que `docker network inspect <nom>` rend, par nom (`socle.essai.reseau_inspecte`).
        self.reseaux = dict(reseaux or {})
        self.appels: list[list[str]] = []
        #: Ce que chaque `docker stop` a vu, par nom: un essai y lit l'état du disque.
        self.a_l_arret: Callable[[str], None] | None = None

    def ajouter(
        self,
        nom: str,
        etiquettes: dict[str, str],
        montages: list[tuple[str, str, bool]],
        en_marche: bool = True,
        auto_retrait: bool = False,
    ) -> None:
        self.conteneurs[nom] = (dict(etiquettes), list(montages), en_marche, auto_retrait)

    def lancer_sans_attendre(self, argv: list[str]) -> str:
        """Le conteneur qu'une commande `docker run` crée, laissé en marche: ce que dockerd
        garde quand le processus qui l'a lancé meurt pendant qu'il tourne (ADR D55)."""
        etiquettes = dict(
            argv[n + 1].split("=", 1) for n, valeur in enumerate(argv) if valeur == "--label"
        )
        montages = []
        for n, valeur in enumerate(argv):
            if valeur == "-v":
                source, cible, *mode = argv[n + 1].split(":")
                montages.append((source, cible, mode != ["ro"]))
        nom = argv[argv.index("--name") + 1]
        self.ajouter(nom, etiquettes, montages, auto_retrait="--rm" in argv)
        return nom

    def __call__(self, argv, delai=None, **options):
        argv = [str(valeur) for valeur in argv]
        self.appels.append(list(argv))
        commande = argv[1:] if argv[0] in ("docker", "/usr/bin/docker") else argv
        code, sortie, erreur = 0, "", ""
        if commande[:2] == ["network", "inspect"]:
            # Comme Docker 29.3: une liste d'un objet, ou un échec pour un réseau inconnu.
            if commande[2] in self.reseaux:
                sortie = json.dumps([self.reseaux[commande[2]]]) + "\n"
            else:
                code, sortie = 1, "[]\n"
                erreur = f"Error response from daemon: network {commande[2]} not found\n"
        elif commande[0] == "ps":
            tous = "--all" in commande
            filtre = commande[commande.index("--filter") + 1] if "--filter" in commande else None
            # `--format`: le nom, ou une étiquette (vide si le conteneur ne la porte pas,
            # comme le vrai); toute autre forme est une commande que ce dockerd ne connaît pas.
            forme = commande[commande.index("--format") + 1] if "--format" in commande else None
            etiquette = re.fullmatch(r'\{\{\.Label "([^"]+)"\}\}', forme or "")
            if forme not in (None, "{{.Names}}") and etiquette is None:
                raise AssertionError(f"forme de docker ps inconnue: {forme}")
            lignes = []
            for nom, (etiquettes, _montages, en_marche, _rm) in self.conteneurs.items():
                if not (en_marche or tous):
                    continue
                if filtre is not None:
                    cle, valeur = filtre.removeprefix("label=").split("=", 1)
                    if etiquettes.get(cle) != valeur:
                        continue
                lignes.append(nom if etiquette is None else etiquettes.get(etiquette[1], ""))
            sortie = "".join(f"{ligne}\n" for ligne in lignes)
        elif commande[0] == "inspect":
            for nom in commande[3:]:
                if nom not in self.conteneurs:
                    code, erreur = 1, f"Error: No such object: {nom}\n"
                    continue
                etiquettes, montages, _en_marche, _rm = self.conteneurs[nom]
                vus = [{"Source": s, "Destination": c, "RW": rw} for s, c, rw in montages]
                sortie += f"/{nom}\t{json.dumps(etiquettes)}\t{json.dumps(vus)}\n"
        elif commande[0] == "exec":
            nom = commande[1]
            if nom not in self.conteneurs or not self.conteneurs[nom][2]:
                code = 1
        elif commande[0] == "stop":
            nom = commande[-1]
            if nom not in self.conteneurs:
                code, erreur = 1, f"Error response from daemon: No such container: {nom}\n"
            else:
                if self.a_l_arret is not None:
                    self.a_l_arret(nom)
                etiquettes, montages, _en_marche, auto_retrait = self.conteneurs[nom]
                if auto_retrait:
                    del self.conteneurs[nom]
                else:
                    self.conteneurs[nom] = (etiquettes, montages, False, auto_retrait)
        elif commande[0] == "rm":
            nom = commande[-1]
            if nom not in self.conteneurs:
                code, erreur = 1, f"Error response from daemon: No such container: {nom}\n"
            elif self.conteneurs[nom][2] and "--force" not in commande:
                code, erreur = 1, f"Error response from daemon: {nom} is running\n"
            else:
                del self.conteneurs[nom]
        if options.get("check") and code != 0:
            raise subprocess.CalledProcessError(code, argv, sortie, erreur)
        if options.get("capture_output") and not options.get("text"):
            return subprocess.CompletedProcess(argv, code, sortie.encode(), erreur.encode())
        return subprocess.CompletedProcess(argv, code, sortie, erreur)
