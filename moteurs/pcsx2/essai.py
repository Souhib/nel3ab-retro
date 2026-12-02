"""Les réglages d'essai de PCSX2: un faux moteur, un faux BIOS, un disque factice.

Un module d'ESSAI: aucune salle ne le charge (moteurs/socle/test_regles.py).
Le faux BIOS n'est que des zéros de la taille d'une ROM de PS2: aucun BIOS réel
n'entre dans le dépôt ni dans les essais.
"""

import sys
from pathlib import Path

from moteurs.socle.fiche import Fiche
from moteurs.socle.lancement import DEPOT

sys.path.insert(0, str(DEPOT / "docker/dore"))

import images  # docker/dore n'est pas un paquet: son chemin vient d'être posé

#: Dragon Ball Z Budokai Tenkaichi 3 (Europe), en minuscules comme le worker l'envoie.
BUDOKAI = "sles_549.45"
#: 4 Mio: la taille d'une ROM de BIOS de PS2.
TAILLE_BIOS = 4 * 1024 * 1024


def disque(boot2: str = "SLES_549.45") -> bytes:
    """Un disque PS2: un SYSTEM.CNF qui nomme son programme de démarrage."""
    return images.iso({"SYSTEM.CNF": images.system_cnf(boot2), "SLES_549.45": b"\x7fELF"})


def bios(racine: Path, mode: int = 0o600, taille: int = TAILLE_BIOS) -> Path:
    chemin = racine / "bios" / "scph-essai.bin"
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(bytes(taille))
    chemin.chmod(mode)
    return chemin


def compagnon(bios: Path, extension: str, contenu: bytes, mode: int = 0o600) -> Path:
    """Un fichier du jeu du BIOS, à côté de lui, sous son nom et `extension`
    (« NVM », « ROM1 »...), comme les écrit l'outil d'extraction."""
    chemin = bios.with_name(f"{bios.stem}.{extension}")
    chemin.write_bytes(contenu)
    chemin.chmod(mode)
    return chemin


def reglages_essai(racine: Path, lue: Fiche) -> dict:
    """Une configuration PS2 complète, dont chaque chemin est sous `racine`."""
    executable = racine / "moteur" / lue.executable
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"faux moteur")
    return {
        "image": "sha256:essai",
        "engine": str(racine / "moteur"),
        "state": str(racine / "state"),
        "bios": str(bios(racine)),
        "refresh_hz": 120,
        "captures_s": 30,
    }
