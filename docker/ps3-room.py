#!/usr/bin/env python3
"""La salle PlayStation 3, servie par moteurs/socle.

Le worker la lance comme les autres salles externes (`form.script` du
manifeste): `python3 docker/ps3-room.py <rom> <titre> <emplacement> <runtime>`.
Tout est dans le socle et dans le module du moteur; ce fichier ne fait que
trouver le dépôt et appeler `principal("ps3")`.
"""

import sys
from pathlib import Path

DEPOT = Path(__file__).resolve().parents[1]
# À la fin du chemin: la bibliothèque standard passe toujours avant le dépôt.
sys.path.append(str(DEPOT))

from moteurs.socle.salle import principal  # noqa: E402 -- le dépôt vient d'être ajouté

if __name__ == "__main__":
    principal("ps3")
