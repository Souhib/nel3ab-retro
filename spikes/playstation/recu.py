#!/usr/bin/env python3
"""Le reçu d'un démarrage: quel moteur, quels réglages, quel affichage, quelles manettes.

    python3 recu.py <reçus.jsonl> <moteur> <exécutable> [--empreinte nom=chemin]...
        [--texte nom=chemin]... [--ligne nom=chemin]...

Ajoute une ligne JSON à `<reçus.jsonl>` (demarrages.jsonl dans l'emplacement).
POURQUOI: une série d'essais ne s'attribue qu'à ce qui a vraiment démarré. Le
8 novembre 2026, un exécutable reconstruit portait encore son ancien code, et
une empreinte prise ailleurs que dans la salle ne l'aurait pas dit (CLAUDE.md,
« Prove that the tested executable contains the changed code »). Ce reçu est
écrit dans le conteneur, au moment du lancement, sur les fichiers que le moteur
va lire.

- `--empreinte`: le sha256 d'un fichier (le BIOS, PCSX2.ini, salle.yml...);
- `--texte`: le contenu d'un petit fichier (config.yml de RPCS3, 4 Kio au plus);
- `--ligne`: sa première ligne (le version.txt du firmware).

Un fichier absent est noté `null`: le reçu décrit, il ne refuse rien. Et il
n'arrête jamais une partie: le lanceur garde son erreur dans demarrages.err.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

#: Ce qu'un reçu garde d'un fichier texte: config.yml en fait moins de 100.
TEXTE_MAX = 4096


def empreinte(chemin: Path) -> str | None:
    """Par blocs de 1 Mio: l'exécutable de RPCS3 en fait 105."""
    somme = hashlib.sha256()
    try:
        with chemin.open("rb") as fichier:
            while bloc := fichier.read(1 << 20):
                somme.update(bloc)
    except OSError:
        return None
    return somme.hexdigest()


def texte(chemin: Path) -> str | None:
    try:
        with chemin.open("rb") as fichier:
            return fichier.read(TEXTE_MAX).decode("utf-8", "replace")
    except OSError:
        return None


def ligne(chemin: Path) -> str | None:
    contenu = texte(chemin)
    return None if contenu is None else contenu.split("\n")[0].strip()


def paires(valeurs: list[str]) -> list[tuple[str, Path]]:
    return [(nom, Path(chemin)) for nom, _, chemin in (v.partition("=") for v in valeurs)]


def principal() -> int:
    analyse = argparse.ArgumentParser()
    analyse.add_argument("recus", type=Path)
    analyse.add_argument("moteur")
    analyse.add_argument("executable", type=Path)
    analyse.add_argument("--empreinte", action="append", default=[])
    analyse.add_argument("--texte", action="append", default=[])
    analyse.add_argument("--ligne", action="append", default=[])
    options = analyse.parse_args()
    pads = Path(os.environ.get("NEL3AB_PADS_DIR", "/pads")) / "devices.json"
    try:
        manettes = json.loads(pads.read_text())
    except (OSError, ValueError):
        manettes = None
    recu = {
        "utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "moteur": options.moteur,
        "executable": str(options.executable),
        "executable_sha256": empreinte(options.executable),
        # Le reçu d'installation (moteurs/installer.py), s'il est là.
        "provenance": texte(options.executable.parents[2] / "PROVENANCE.json"),
        "empreintes": {nom: empreinte(c) for nom, c in paires(options.empreinte)},
        "textes": {nom: texte(c) for nom, c in paires(options.texte)},
        "lignes": {nom: ligne(c) for nom, c in paires(options.ligne)},
        "affichage": "x11" if os.environ.get("NEL3AB_SWAY_X11") == "1" else "wayland",
        "manettes": manettes,
        "sdl": os.environ.get("SDL_JOYSTICK_DEVICE"),
        "mangohud": os.environ.get("NEL3AB_MANGOHUD") == "1",
    }
    with options.recus.open("a", encoding="utf-8") as sortie:
        sortie.write(json.dumps(recu, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(principal())
