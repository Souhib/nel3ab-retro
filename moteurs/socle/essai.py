"""Ce que les essais des adaptateurs partagent: un lancement sans commande, les montages.

Un module d'ESSAI: aucune salle ne le charge (moteurs/socle/test_regles.py,
liste ESSAIS). Il reprend les aides de `moteurs/xenia/test_adaptateur.py` pour
les trois moteurs PlayStation, sans changer celles de Xenia.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

from moteurs.socle import salle
from moteurs.socle.lancement import DEPOT, EngineLaunch

#: Les points de montage que `serve` pose dans chaque conteneur de moteur.
MONTAGES_DU_SOCLE = ("/emulator", "/run-data", "/probe", "/pads", "/game")


def fichiers(racine: Path) -> set[Path]:
    return {chemin for chemin in racine.rglob("*") if chemin.is_file()}


def montages(plan: EngineLaunch) -> list[tuple[str, str]]:
    """Chaque `-v source:cible[:ro]` du plan, en (source, cible)."""
    trouves = []
    for position, valeur in enumerate(plan.mounts):
        if valeur == "-v":
            source, cible, *_options = plan.mounts[position + 1].split(":")
            trouves.append((source, cible))
    return trouves


def chemins_hors_montages(plan: EngineLaunch) -> list[str]:
    """Chaque chemin absolu de la commande qui ne tombe sous aucun montage du conteneur."""
    points = [*MONTAGES_DU_SOCLE, *(cible for _source, cible in montages(plan))]
    trouves = []
    for argument in plan.command:
        # `--storage_root=/run-data/xenia` porte son chemin après le signe égal;
        # `--no-gui` ou `--input-config` n'en portent aucun.
        valeur = (
            argument.split("=", 1)[1] if argument.startswith("--") and "=" in argument else argument
        )
        if valeur.startswith("/") and not any(
            valeur == point or valeur.startswith(point + "/") for point in points
        ):
            trouves.append(argument)
    return trouves


def variables(plan: EngineLaunch) -> dict[str, str]:
    """Les variables `-e NOM=valeur` du plan; une variable posée deux fois est une faute."""
    trouvees: dict[str, str] = {}
    for position, valeur in enumerate(plan.environment):
        if valeur == "-e":
            nom, _, contenu = plan.environment[position + 1].partition("=")
            if nom in trouvees:
                raise AssertionError(f"{nom} posée deux fois")
            trouvees[nom] = contenu
    return trouvees


def lancer_sans_commande(
    code: str, variable: str, racine: Path, config: dict, rom: str, titre: str
) -> tuple[str | None, list, list, list]:
    """`principal` jusqu'à `serve`, `serve` remplacé: l'erreur, les commandes lancées,
    les appels à `serve` et les copies faites. Un refus doit n'avoir aucun des trois."""
    chemin = racine / "config.json"
    chemin.write_text(json.dumps(config))
    appels, servis = [], []
    with (
        patch.object(subprocess, "run", lambda *a, **k: appels.append(a)),
        patch.object(subprocess, "Popen", lambda *a, **k: appels.append(a)),
        patch.object(salle, "serve", lambda *a: servis.append(a)),
    ):
        try:
            salle.principal(
                code,
                [str(racine / rom), titre, "neuve", str(racine / "runtime")],
                {variable: str(chemin)},
            )
            erreur = None
        except (ValueError, KeyError) as refus:
            erreur = f"{type(refus).__name__}: {refus}"
    copies = list(Path(config["state"]).rglob("backups")) if "state" in config else []
    return erreur, appels, servis, copies


def charges_avant_serve(
    code: str, variable: str, racine: Path, config: dict, rom: str, titre: str
) -> subprocess.CompletedProcess[str]:
    """Dans un `/usr/bin/python3 -I -S` neuf: les modules `moteurs.*` chargés quand
    `serve` commence. Une salle lit tout son code au démarrage (règle des imports)."""
    chemin = racine / "config.json"
    chemin.write_text(json.dumps(config))
    texte = (
        "import json, sys\n"
        "sys.path.append(sys.argv[1])\n"
        "from moteurs.socle import salle\n"
        "vus = []\n"
        "salle.serve = lambda *a: vus.append(sorted(m for m in sys.modules"
        " if m.split('.')[0] == 'moteurs'))\n"
        "salle.principal(sys.argv[2], [sys.argv[3], sys.argv[4], 'neuve', sys.argv[5]],"
        " {sys.argv[6]: sys.argv[7]})\n"
        "print(json.dumps(vus))\n"
    )
    return subprocess.run(  # noqa: S603 -- l'interpréteur système, un texte écrit ici
        [
            "/usr/bin/python3",
            "-I",
            "-S",
            "-B",
            "-c",
            texte,
            str(DEPOT),
            code,
            str(racine / rom),
            titre,
            str(racine / "runtime"),
            variable,
            str(chemin),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
