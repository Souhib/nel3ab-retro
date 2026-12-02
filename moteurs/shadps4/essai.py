"""Les réglages d'essai de shadPS4: un faux moteur, un dossier de jeu factice.

Un module d'ESSAI: aucune salle ne le charge (moteurs/socle/test_regles.py).
"""

import sys
from pathlib import Path

from moteurs.socle.fiche import Fiche
from moteurs.socle.lancement import DEPOT

sys.path.insert(0, str(DEPOT / "docker/dore"))

import images  # docker/dore n'est pas un paquet: son chemin vient d'être posé

#: Cuphead, en minuscules comme le worker l'envoie.
CUPHEAD = "cusa20499"


def jeu(dossier: Path, titre: str = "CUSA20499", categorie: str = "gd") -> Path:
    """Un jeu PS4 extrait: eboot.bin et sce_sys/param.sfo, rien d'autre."""
    (dossier / "sce_sys").mkdir(parents=True)
    (dossier / "eboot.bin").write_bytes(b"\x7fELF faux")
    (dossier / "sce_sys/param.sfo").write_bytes(
        images.psf({"TITLE_ID": titre, "CATEGORY": categorie, "APP_VER": "01.00"})
    )
    return dossier


def reglages_essai(racine: Path, lue: Fiche) -> dict:
    """Une configuration PS4 complète, dont chaque chemin est sous `racine`."""
    executable = racine / "moteur" / lue.executable
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"faux moteur")
    (racine / "addcont").mkdir()
    return {
        "image": "sha256:essai",
        "engine": str(racine / "moteur"),
        "state": str(racine / "state"),
        "addcont": str(racine / "addcont"),
        "refresh_hz": 120,
        "captures_s": 30,
    }
