"""Les copies d'un emplacement: `backup` en fait une avant et une après chaque partie,
`elaguer` ne garde que les plus récentes (ADR D80).

Jusqu'au 6 décembre 2026, rien ne retirait ces copies. Ce jour-là, les salles en
gardaient 177 pour 1,87 Go, dont 73 et 1,67 Go dans le seul emplacement
`debloquee` de Smash. Un profil de LittleBigPlanet 3 avec sa lune de 61 niveaux
pèse 43,6 Mo: deux copies par partie, environ 87 Mo de plus à chaque partie.

Ce qui est une copie, et seul ce qui en est une est retiré: un dossier posé
directement sous `<emplacement>/backups`, dont le nom est celui que `backup` lui
donne, la date UTC à la seconde (`%Y%m%dT%H%M%S`), suivie ou non de
`-<nanosecondes>`. Un autre nom, une date impossible, un fichier, un lien: laissés
là, et jamais comptés. L'ordre vient du nom, pas de la date du dossier: `copytree`
recopie sur la copie la date de modification de ce qu'il copie.

L'hôte ne suit aucun lien de l'emplacement (ADR D36): `backups` s'ouvre par
`descendre`, qui refuse un lien, et chaque copie se retire depuis ce descripteur
(`shutil.rmtree(dir_fd=)`). `rmtree` refuse une copie devenue lien, et retire un
lien posé dans une copie sans le suivre.

Recopié tel quel dans `docker/switch-room.py`, que lisent aussi les salles Switch 2
et Xbox 360 d'avant le socle; `test_elagage.py` compare leur arbre.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import sys
import time
from collections.abc import Collection
from pathlib import Path

from moteurs.socle.emplacement import descendre

#: Les copies qu'un emplacement garde, celle qui vient d'être faite comprise.
#:
#: Mesuré le 6 décembre 2026 sur les 177 copies des salles (relevé en lecture
#: seule de ~/.local/state/nel3ab, ADR D80): au plus 17 copies en 24 heures
#: glissantes dans un même emplacement (Switch 0100d3601d4b4000, `neuve`, en
#: septembre), 14 pour Smash `debloquee`, et au plus 9 dans une même soirée
#: (copies à moins de 4 heures l'une de l'autre). Vingt gardent donc encore,
#: au soir du jour le plus chargé qu'on ait mesuré, l'état d'avant ce jour.
#: Plus ancien, l'état d'un emplacement reste dans les instantanés de la copie
#: NAS (`tools/abri.sh`, toutes les heures: 48 heures, 31 jours, 13 semaines,
#: 24 mois), qui copie les emplacements entiers.
#:
#: Ce que ça coûte: au plus vingt copies par emplacement, 0,87 Go pour un profil
#: LittleBigPlanet 3 avec sa lune (20 fois 43,6 Mo), 0,48 Go pour Smash `debloquee`
#: (sa copie la plus grosse fait 23,8 Mo). Ce que ça retire à la première partie
#: de chaque emplacement trop plein: 66 copies, 1,20 Go, toutes Switch, mesurées
#: le même jour.
COPIES_GARDEES = 20
#: Le nom que `backup` donne à une copie: sa date UTC à la seconde, et parfois
#: ses nanosecondes (deux copies dans la même seconde, ou toujours selon la salle).
COPIE = re.compile(r"([0-9]{8}T[0-9]{6})(?:-([0-9]+))?")


def elaguer(emplacement: Path, garder: Collection[str]) -> list[str]:
    """Retire de `emplacement/backups` les copies au-delà des COPIES_GARDEES plus récentes.

    `garder` nomme des copies jamais retirées, quel que soit leur rang: celle que
    `backup` vient de faire, même si une copie posée là porte une date plus récente,
    et celle qu'une restauration va lire (`docker/switch-saves.py`). `backup`
    l'appelle APRÈS sa copie: une copie qui échoue lève avant, et rien n'est retiré.

    Une copie qui ne se retire pas est dite sur la sortie d'erreur, que le worker
    garde dans son journal, et la suivante est essayée: l'élagage n'arrête ni une
    partie qui commence, ni ce que `stop_engine` fait après la copie de fin (le
    journal du moteur). Un lien à la place de `backups` est refusé (OSError), comme
    la copie elle-même l'a déjà refusé.

    Rend les noms retirés, du plus ancien au plus récent.
    """
    fd = descendre(emplacement, ("backups",))
    retirees: list[str] = []
    refusees: list[dict[str, str]] = []
    try:
        copies = []
        for nom in os.listdir(fd):
            trouve = COPIE.fullmatch(nom)
            if trouve is None:
                continue
            try:
                time.strptime(trouve[1], "%Y%m%dT%H%M%S")
                etat = os.stat(nom, dir_fd=fd, follow_symlinks=False)
            except (ValueError, FileNotFoundError):
                continue
            if stat.S_ISDIR(etat.st_mode):
                copies.append((trouve[1], int(trouve[2] or 0), nom))
        copies.sort()
        for _date, _ns, nom in copies[: max(0, len(copies) - COPIES_GARDEES)]:
            if nom in garder:
                continue
            try:
                shutil.rmtree(nom, dir_fd=fd)
            except (OSError, NotImplementedError) as erreur:
                # NotImplementedError: un `shutil` qui ne sait pas retirer par
                # descripteur (`rmtree(dir_fd=)`) ne retire rien, plutôt que de
                # suivre un chemin où un lien pourrait apparaître.
                raison = erreur.strerror if isinstance(erreur, OSError) else None
                refusees.append({"copie": nom, "erreur": raison or str(erreur)})
            else:
                retirees.append(nom)
    finally:
        os.close(fd)
    if retirees or refusees:
        ligne = {"copies_retirees": retirees, "copies_non_retirees": refusees}
        sys.stderr.write(json.dumps(ligne) + "\n")
        sys.stderr.flush()
    return retirees
