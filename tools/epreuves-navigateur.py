#!/usr/bin/env python3
"""Les épreuves Chrome de la porte locale : lancées, ou sautées et dit (ADR D82).

La porte entière a duré 50 min 17 s le 7 décembre 2026, dont environ
44 min 45 s pour les neuf épreuves Chrome. Une branche qui ne touche que les
moteurs, la boîte noire ou la documentation les payait sans qu'elles puissent
rien y voir : elles lisent la page, le salon, le worker, leurs pilotes et leurs
recettes. La règle, décidée par le propriétaire ce jour-là :

    python3 tools/epreuves-navigateur.py [--contre main] [--depot DOSSIER]

Les épreuves sont sautées seulement si CHAQUE fichier changé depuis la base est
dans `SURS`, la liste de ce qu'aucune d'elles ne lit. La base est
`git merge-base HEAD main`. Sur `main` même, cette base serait HEAD, et les
commits ne compteraient plus : la base y est `git merge-base HEAD origin/main`,
et les commits pas encore poussés comptent. Sans `origin/main`, les épreuves
sont lancées. Comptent les commits depuis la base, les changements non
commités, indexés ou non, et les fichiers non suivis que git n'ignore pas. Un
chemin que la liste ne nomme pas les fait lancer.

Le justfile est lu recette par recette : il ne les fait lancer que si
`navigateur-porte`, la recette qui les nomme, ou une recette dont elle dépend,
jusqu'au bout, a changé (paramètres, dépendances, corps), si `local` ou
`default`, qui passent par cette règle, ont changé, ou si quoi que ce soit hors
des recettes a changé (variables, réglages, `unexport`, alias). Les deux arbres
viennent de `just --dump --dump-format json`, sur la base et sur l'arbre de
travail. Si l'un des deux ne se lit pas, les épreuves sont lancées.

`N3_EPREUVES=toutes` les fait lancer quoi qu'il arrive.

Sortie 0 : lancer ; 3 : sauter, le message dit pourquoi et comment forcer ;
2 : `N3_EPREUVES` porte une valeur inconnue. Python sort en 1 sur une
exception : la porte s'arrête alors, elle ne saute rien.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path

#: La recette de la porte qui nomme les épreuves Chrome (`justfile`).
RECETTE = "navigateur-porte"

#: Les recettes qui appellent cette règle et lancent `RECETTE` selon sa sortie.
#: Elles ne sont pas dans la fermeture de `RECETTE` : sans elles, une branche
#: qui casse l'aiguillage de `local` verrait sa propre porte sauter les
#: épreuves (relecture du 7 décembre 2026). Leurs dépendances ne comptent pas
#: au-delà d'elles-mêmes : `check` ne fait pas lancer Chrome.
AIGUILLAGE = ("default", "local")

#: Hors des recettes, ce que `just --dump` donne et qui ne change rien à ce
#: qu'une recette lance : le chemin du justfile lu (un dossier temporaire
#: différent à chaque lecture) et le commentaire de tête du fichier.
HORS_COMPARAISON = ("recipes", "source", "doc")

#: Ce qu'aucune épreuve Chrome de la porte ne lit. Chaque ligne a sa preuve
#: dans la table de l'ADR D82 : les pilotes lisent la page construite
#: (`core/`), `front/` par Vite, `consoles/consoles.json`, le salon assemblé
#: par ses modules (`control/`), leurs propres fichiers
#: (`spikes/m3-browser-drive/`) et leurs recettes. Un dossier finit par « / ».
#: `test_epreuves_navigateur.py` vérifie à chaque `check` que le salon
#: assemblé n'ouvre aucun fichier de cette liste, et qu'aucun chemin relatif
#: écrit dans la page ou dans les pilotes n'y mène.
SURS = (
    # La documentation : aucun pilote ni aucune page ne la lit.
    "docs/",
    "CLAUDE.md",
    "AGENTS.md",
    "README.md",
    "zensical.toml",
    # Les moteurs et les salles externes, leurs fichiers dorés, le
    # déploiement : le worker les lit au démarrage d'une salle, aucune
    # épreuve ne démarre de salle.
    "moteurs/",
    "docker/",
    "deploy/",
    # Les outils hors ligne, le banc, la CI, les autres prototypes.
    "tools/",
    "bench/",
    ".github/",
    ".gitleaksignore",
    ".pre-commit-config.yaml",
    "rust-toolchain.toml",
    "spikes/",
    # La boîte noire et les essais du salon : hors de ce que
    # `accueil`, `importer` et `profil` importent (vérifié par l'essai).
    "control/tests/",
    "control/nel3ab_control/boite_noire/",
    "control/boite_noire.py",
)

#: Ce qui reste lu dans un dossier de `SURS` : les pilotes eux-mêmes, et
#: cette règle, dont un changement fait relancer ce qu'elle décide.
LUS_QUAND_MEME = (
    "spikes/m3-browser-drive/",
    "tools/epreuves-navigateur.py",
)

FORCER = "N3_EPREUVES=toutes"
SAUTER = 3
VALEUR_INCONNUE = 2


def est_sur(chemin: str) -> bool:
    """Le chemin, relatif à la racine du dépôt, n'est lu par aucune épreuve."""
    if any(chemin == lu or (lu.endswith("/") and chemin.startswith(lu)) for lu in LUS_QUAND_MEME):
        return False
    return any(chemin == sur or (sur.endswith("/") and chemin.startswith(sur)) for sur in SURS)


class IndecisError(Exception):
    """La règle ne sait pas dire : les épreuves sont lancées."""


def commande(*args: str) -> subprocess.CompletedProcess[str]:
    """`args` lancé ; un programme absent rend la règle indécise."""
    try:
        return subprocess.run(  # noqa: S603 - git ou just, arguments écrits ici
            args, capture_output=True, text=True, check=False
        )
    except OSError as erreur:
        raise IndecisError(f"{args[0]} : {erreur}") from erreur


def git(depot: Path, *args: str) -> str:
    sortie = commande("git", "-C", str(depot), *args)
    if sortie.returncode != 0:
        raise IndecisError(f"git {' '.join(args)} : {sortie.stderr.strip() or sortie.returncode}")
    return sortie.stdout


def changes(depot: Path, base: str) -> list[str]:
    """Les chemins changés de la base à l'arbre de travail, non suivis compris."""
    suivis = git(depot, "diff", "--name-only", "--no-renames", "-z", base, "--")
    non_suivis = git(depot, "ls-files", "--others", "--exclude-standard", "-z")
    return sorted({c for c in (suivis + non_suivis).split("\0") if c})


def arbre(justfile: str) -> dict:
    """`just --dump` d'un justfile donné en texte."""
    with tempfile.TemporaryDirectory() as dossier:
        chemin = Path(dossier) / "justfile"
        chemin.write_text(justfile, encoding="utf-8")
        sortie = commande("just", "--justfile", str(chemin), "--dump", "--dump-format", "json")
    if sortie.returncode != 0:
        raise IndecisError(f"just --dump : {sortie.stderr.strip() or sortie.returncode}")
    return json.loads(sortie.stdout)


def fermeture(recettes: dict, depart: str) -> set[str]:
    """`depart` et chaque recette dont elle dépend, jusqu'au bout."""
    vues: set[str] = set()
    a_lire = [depart]
    while a_lire:
        nom = a_lire.pop()
        if nom in vues:
            continue
        vues.add(nom)
        recette = recettes.get(nom)
        if recette is not None:
            a_lire.extend(dep["recipe"] for dep in recette["dependencies"])
    return vues


def sans_commentaire(recette: dict | None) -> dict | None:
    """La recette sans `doc`, la ligne de commentaire au-dessus d'elle."""
    if recette is None:
        return None
    return {cle: valeur for cle, valeur in recette.items() if cle != "doc"}


def justfile_touche(depot: Path, base: str) -> list[str]:
    """Ce qui, dans le justfile, change pour les épreuves. Vide : rien."""
    try:
        avant = git(depot, "show", f"{base}:justfile")
    except IndecisError as erreur:
        raise IndecisError(f"le justfile de la base ne se lit pas ({erreur})") from erreur
    try:
        apres = (depot / "justfile").read_text(encoding="utf-8")
    except OSError as erreur:
        raise IndecisError(f"le justfile ne se lit pas ({erreur})") from erreur
    vieux, neuf = arbre(avant), arbre(apres)
    if RECETTE not in neuf["recipes"]:
        raise IndecisError(f"le justfile n'a pas de recette {RECETTE}")
    raisons = [
        f"le justfile change ses {partie}"
        for partie in sorted(set(vieux) | set(neuf))
        if partie not in HORS_COMPARAISON and vieux.get(partie) != neuf.get(partie)
    ]
    noms = fermeture(vieux["recipes"], RECETTE) | fermeture(neuf["recipes"], RECETTE)
    noms |= set(AIGUILLAGE)
    raisons += [
        f"le justfile change la recette {nom}"
        for nom in sorted(noms)
        if sans_commentaire(vieux["recipes"].get(nom)) != sans_commentaire(neuf["recipes"].get(nom))
    ]
    return raisons


def la_base(depot: Path, contre: str) -> tuple[str, str]:
    """(base, la branche contre laquelle elle est prise).

    Sur la branche `contre` elle-même, `git merge-base HEAD contre` est HEAD :
    les commits de `main` pas encore poussés ne compteraient pas, et une porte
    relancée sur `main` dirait « 0 fichier(s) changé(s) » quoi qu'il y ait
    (relecture du 7 décembre 2026). La base y est prise contre
    `origin/<contre>`, et son absence rend la règle indécise."""
    branche = commande("git", "-C", str(depot), "symbolic-ref", "--quiet", "--short", "HEAD")
    if branche.returncode == 0 and branche.stdout.strip() == contre:
        contre = f"origin/{contre}"
    return git(depot, "merge-base", "HEAD", contre).strip(), contre


def decider(depot: Path, contre: str) -> tuple[bool, str]:
    """(lancer, raison)."""
    forcer = os.environ.get("N3_EPREUVES", "")
    if forcer == "toutes":
        return True, f"épreuves Chrome lancées : forcées par {FORCER}"
    if forcer:
        raise ValueError(f"N3_EPREUVES={forcer} : seule la valeur « toutes » est connue")
    try:
        depot = Path(git(depot, "rev-parse", "--show-toplevel").strip())
        base, contre = la_base(depot, contre)
        fichiers = changes(depot, base)
        lus = [f for f in fichiers if not est_sur(f) and f != "justfile"]
        if lus:
            return True, lancees(lus, f"{len(lus)} fichier(s) lu(s) par les épreuves")
        if "justfile" in fichiers:
            raisons = justfile_touche(depot, base)
            if raisons:
                return True, lancees(raisons, "le justfile touche leurs recettes")
    except IndecisError as erreur:
        return True, f"épreuves Chrome lancées : la règle ne sait pas dire ({erreur})"
    court = base[:12]
    return False, (
        f"ÉPREUVES CHROME SAUTÉES : {len(fichiers)} fichier(s) changé(s) depuis la base "
        f"{court} (git merge-base HEAD {contre}), aucun lu par elles "
        f"(tools/epreuves-navigateur.py, ADR D82). "
        f"Pour les lancer quand même : {FORCER} just"
    )


def lancees(raisons: Iterable[str], titre: str) -> str:
    raisons = list(raisons)
    montrees = ", ".join(raisons[:5]) + (
        f", et {len(raisons) - 5} de plus" if len(raisons) > 5 else ""
    )
    return f"épreuves Chrome lancées : {titre} ({montrees})"


def main() -> int:
    lecteur = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    lecteur.add_argument("--contre", default="main", help="la branche de la base (main)")
    lecteur.add_argument("--depot", type=Path, default=Path.cwd(), help="la racine du dépôt")
    args = lecteur.parse_args()
    try:
        lancer, raison = decider(args.depot, args.contre)
    except ValueError as erreur:
        sys.stderr.write(f"épreuves Chrome : {erreur}\n")
        return VALEUR_INCONNUE
    sys.stdout.write(f"{raison}\n")
    return 0 if lancer else SAUTER


if __name__ == "__main__":
    sys.exit(main())
