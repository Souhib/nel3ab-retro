#!/usr/bin/env python3
"""La porte de la CI : `check` entier, lancé par des tâches toutes vertes (ADR D78).

La CI lançait `just check` dans une seule tâche, et c'était sa garantie : une
recette ajoutée à la porte locale ne pouvait pas manquer à la CI. Depuis le
6 décembre 2026, la CI coupe `check` en tâches parallèles. Cet outil garde la
même garantie, lue dans le justfile et non dans une liste recopiée.

    python3 tools/porte-ci.py recettes
        Dans la dernière tâche de la CI. Lit `BESOINS`, le `toJSON(needs)` de
        GitHub : le résultat de chaque tâche, et la sortie `recettes` que
        chacune écrit APRÈS que `just` a réussi. Refuse si une tâche n'est pas
        `success` (sautée ou annulée n'est pas un succès), ou si une recette de
        `check`, dépendances comprises jusqu'au bout, n'a été lancée par
        aucune tâche.

    python3 tools/porte-ci.py recettes --ci-yml .github/workflows/ci.yml
        La même couverture lue dans les lignes `RECETTES:` du fichier de la
        CI, et chaque tâche du fichier dans les `needs` de `porte`, pour que
        la porte locale refuse l'oubli avant l'envoi (`test_porte_ci.py`,
        dans `outils-test`).

    python3 tools/porte-ci.py tranches DOSSIER
        Dans la tâche qui clôt les tranches de Vitest. Chaque
        `manifest-<i>.json` de Bunpō doit avoir son `report-<i>.json`, et ce
        rapport doit nommer exactement les fichiers que le manifeste a
        confiés à la tranche. `bunpo verify` vérifie ce que chaque tranche a
        reçu, pas ce qu'elle a lancé : le 6 décembre 2026, un rapport privé
        d'un fichier sur 66 a passé `record`, `verify` et `merge` de la
        v0.1.4 sur un simple avertissement.

L'arbre des recettes vient de `just --dump --dump-format json`. Sortie 0 :
accepté ; 1 : refusé, chaque raison sur sa ligne ; 2 : entrée illisible.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

DEPOT = Path(__file__).resolve().parents[1]

#: Les formats de Bunpō que cet outil sait lire : ceux de la v0.1.4, épinglée
#: dans `ci.yml`. La v0.2.0 annoncée passe ses fichiers en version 2 ; un
#: format inconnu est refusé plutôt que lu de travers.
VERSIONS_BUNPO = {1}

#: Une déclaration de `ci.yml` : `RECETTES: fmt-check lint test`.
LIGNE_RECETTES = re.compile(r"^\s*RECETTES:\s*(?P<noms>[^#\n]*)", re.MULTILINE)

#: Une tâche de `ci.yml` : son nom, deux espaces sous `jobs:`.
LIGNE_TACHE = re.compile(r"^  (?P<nom>[A-Za-z0-9_-]+):\s*$", re.MULTILINE)

#: La liste d'attente de la tâche finale : `needs: [a, b]`, sous `  porte:`.
BESOINS_PORTE = re.compile(
    r"^  porte:\n(?:    .*\n)*?    needs: \[(?P<noms>[^\]]*)\]", re.MULTILINE
)


class IllisibleError(Exception):
    """Une entrée que l'outil ne peut pas juger : sortie 2."""


def dire(*lignes: str) -> None:
    sys.stdout.write("".join(f"{ligne}\n" for ligne in lignes))


def refuser(refus: list[str]) -> int:
    sys.stderr.write(f"porte-ci: refusé, {len(refus)} raison(s) :\n")
    sys.stderr.write("".join(f"  - {raison}\n" for raison in refus))
    return 1


def arbre(justfile: Path) -> dict[str, dict]:
    """Les recettes du justfile, telles que `just` les comprend."""
    # `just` du PATH, comme chaque tâche de la CI le lance; arguments fixes.
    commande = ["just", "--justfile", str(justfile), "--dump", "--dump-format", "json"]
    try:
        sortie = subprocess.run(commande, check=True, capture_output=True, text=True).stdout  # noqa: S603
    except FileNotFoundError as erreur:
        raise IllisibleError("`just` est introuvable") from erreur
    except subprocess.CalledProcessError as erreur:
        raise IllisibleError(f"`just --dump` a échoué : {erreur.stderr.strip()}") from erreur
    vidage = json.loads(sortie)
    recettes = dict(vidage["recipes"])
    for alias, cible in vidage.get("aliases", {}).items():
        recettes[alias] = recettes[cible["target"]]
    return recettes


def fermeture(recettes: dict[str, dict], noms: set[str]) -> set[str]:
    """Ces recettes et toutes leurs dépendances, jusqu'au bout."""
    vues: set[str] = set()
    pile = list(noms)
    while pile:
        nom = pile.pop()
        if nom in vues:
            continue
        vues.add(nom)
        pile.extend(dep["recipe"] for dep in recettes[nom]["dependencies"])
    return vues


def couverture(recettes: dict[str, dict], racine: str, lancees: dict[str, set[str]]) -> list[str]:
    """Une recette inconnue, ou une recette de la racine que personne ne lance.

    Seules comptent les recettes qui font quelque chose (un corps) : `check`
    ou `front` ne font que rassembler, et sont couvertes quand leurs
    dépendances le sont.
    """
    if racine not in recettes:
        raise IllisibleError(f"la recette `{racine}` n'existe pas dans le justfile")
    refus = [
        f"la tâche `{tache}` déclare `{nom}`, que le justfile ne connaît pas"
        for tache, noms in sorted(lancees.items())
        for nom in sorted(noms)
        if nom not in recettes
    ]
    connues = {nom for noms in lancees.values() for nom in noms if nom in recettes}
    couvertes = fermeture(recettes, connues)
    a_couvrir = {nom for nom in fermeture(recettes, {racine}) if recettes[nom]["body"]}
    refus += [
        f"`{nom}` est dans `{racine}` et aucune tâche de la CI ne la lance"
        for nom in sorted(a_couvrir - couvertes)
    ]
    return refus


def besoins() -> dict[str, dict]:
    """Le `toJSON(needs)` de la tâche finale, refusé s'il est vide."""
    brut = os.environ.get("BESOINS")
    if not brut:
        raise IllisibleError("BESOINS est vide : la tâche finale le reçoit de `toJSON(needs)`")
    lu = json.loads(brut)
    if not isinstance(lu, dict) or not lu:
        raise IllisibleError(f"BESOINS ne nomme aucune tâche : {brut[:200]}")
    return lu


def declarees(ci_yml: Path) -> dict[str, set[str]]:
    """Les recettes que `ci.yml` déclare, ligne `RECETTES:` par ligne."""
    texte = ci_yml.read_text(encoding="utf-8")
    lignes = [m.group("noms").strip().strip("\"'") for m in LIGNE_RECETTES.finditer(texte)]
    if not lignes:
        raise IllisibleError(f"{ci_yml} ne déclare aucune ligne `RECETTES:`")
    return {
        f"{ci_yml.name}, ligne RECETTES n° {i}": set(noms.split())
        for i, noms in enumerate(lignes, 1)
    }


def attente(ci_yml: Path) -> list[str]:
    """Chaque tâche de `ci.yml` doit être dans les `needs` de `porte`.

    `porte` ne voit que ce qu'elle attend : une tâche hors de sa liste peut
    échouer, ou lancer une recette, sans que son verdict le sache.
    """
    texte = ci_yml.read_text(encoding="utf-8")
    if "\njobs:\n" not in texte:
        raise IllisibleError(f"{ci_yml} n'a pas de bloc `jobs:`")
    taches = {m.group("nom") for m in LIGNE_TACHE.finditer(texte.split("\njobs:\n", 1)[1])}
    trouve = BESOINS_PORTE.search(texte)
    if trouve is None:
        raise IllisibleError(f"{ci_yml} n'a pas de tâche `porte` avec `needs: [...]`")
    attendues = {nom.strip() for nom in trouve.group("noms").split(",")}
    return [
        f"la tâche `{nom}` n'est pas dans les `needs` de `porte` : son verdict ne compterait pas"
        for nom in sorted(taches - attendues - {"porte"})
    ]


def recettes_cmd(args: argparse.Namespace) -> int:
    recettes = arbre(args.justfile)
    refus: list[str] = []
    if args.ci_yml:
        lancees = declarees(args.ci_yml)
        refus += attente(args.ci_yml)
    else:
        lancees = {}
        for tache, etat in sorted(besoins().items()):
            resultat = etat.get("result")
            if resultat != "success":
                refus.append(f"la tâche `{tache}` a fini `{resultat}`, pas `success`")
            lancees[tache] = set((etat.get("outputs") or {}).get("recettes", "").split())
    refus += couverture(recettes, args.racine, lancees)
    dire(
        *(f"  {t}: {' '.join(sorted(n)) or '(aucune recette)'}" for t, n in sorted(lancees.items()))
    )
    if refus:
        return refuser(refus)
    if args.ci_yml:
        dire(f"porte-ci: `{args.racine}` entier est déclaré dans {args.ci_yml.name}.")
    else:
        dire(f"porte-ci: `{args.racine}` entier est lancé, par des tâches toutes vertes.")
    return 0


def lire(chemin: Path) -> dict:
    lu = json.loads(chemin.read_text(encoding="utf-8"))
    version = lu.get("version")
    if version not in VERSIONS_BUNPO:
        lisibles = sorted(VERSIONS_BUNPO)
        raise IllisibleError(
            f"{chemin.name} : format de Bunpō {version!r}, cet outil lit {lisibles}"
        )
    return lu


def tranches_cmd(args: argparse.Namespace) -> int:
    manifestes = sorted(args.dossier.glob("manifest-*.json"))
    if not manifestes:
        raise IllisibleError(f"aucun manifeste de Bunpō dans {args.dossier}")
    refus: list[str] = []
    attendues: set[int] = set()
    vues: set[int] = set()
    for chemin in manifestes:
        manifeste = lire(chemin)
        index = manifeste["index"]
        attendues = set(range(manifeste["machines"]))
        vues.add(index)
        rapport_chemin = args.dossier / f"report-{index}.json"
        if not rapport_chemin.exists():
            refus.append(f"la tranche {index} n'a pas de rapport : rien ne dit ce qu'elle a lancé")
            continue
        confies = set(manifeste["tests"])
        rapportes = set(lire(rapport_chemin)["tests"])
        if manquants := sorted(confies - rapportes):
            refus.append(
                f"la tranche {index} n'a pas lancé {len(manquants)} fichier(s) confié(s) : "
                + ", ".join(manquants)
            )
        if en_trop := sorted(rapportes - confies):
            refus.append(
                f"la tranche {index} a lancé {len(en_trop)} fichier(s) qui ne lui étaient pas "
                "confiés : " + ", ".join(en_trop)
            )
        lances = len(confies & rapportes)
        dire(f"  tranche {index} : {len(confies)} fichiers confiés, {lances} lancés")
    refus += [f"la tranche {i} n'a pas de manifeste" for i in sorted(attendues - vues)]
    if refus:
        return refuser(refus)
    dire(
        f"porte-ci: les {len(vues)} tranches ont lancé chacune exactement ce qui leur était confié."
    )
    return 0


def main() -> int:
    parseur = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sous = parseur.add_subparsers(dest="commande", required=True)
    r = sous.add_parser("recettes", help="chaque recette de la racine lancée par une tâche verte")
    r.add_argument("--justfile", type=Path, default=DEPOT / "justfile")
    r.add_argument("--racine", default="check")
    r.add_argument(
        "--ci-yml", type=Path, help="lire les lignes RECETTES: de ce fichier, pas BESOINS"
    )
    r.set_defaults(faire=recettes_cmd)
    t = sous.add_parser(
        "tranches", help="chaque tranche a lancé exactement ce qui lui était confié"
    )
    t.add_argument("dossier", type=Path)
    t.set_defaults(faire=tranches_cmd)
    args = parseur.parse_args()
    try:
        return args.faire(args)
    except (IllisibleError, json.JSONDecodeError, KeyError, OSError) as erreur:
        sys.stderr.write(f"porte-ci: illisible : {erreur}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
