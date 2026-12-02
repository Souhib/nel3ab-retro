"""Les réglages d'essai de RPCS3: un faux moteur, un faux firmware, un disque factice.

Un module d'ESSAI: aucune salle ne le charge (moteurs/socle/test_regles.py).
"""

import sys
from pathlib import Path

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
