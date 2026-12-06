#!/usr/bin/env python3
"""La porte de la CI : `check` entier, lancé par des tâches toutes vertes (ADR D78).

La CI lançait `just check` dans une seule tâche, et c'était sa garantie : une
recette ajoutée à la porte locale ne pouvait pas manquer à la CI. Depuis le
6 décembre 2026, la CI coupe `check` en tâches parallèles. Cet outil garde la
même garantie, lue dans le justfile et non dans une liste recopiée.

    python3 tools/porte-ci.py recettes
        Dans la dernière tâche de la CI. Lit `BESOINS`, le `toJSON(needs)` de
        GitHub : le résultat de chaque tâche, et la sortie que chacune écrit
        APRÈS que `just` a réussi, `recettes` ou, pour les tranches de la
        matrice `vitest`, `recettes_en_tranches`. Refuse si une tâche n'est
        pas `success` (sautée ou annulée n'est pas un succès), si une recette
        de `check`, dépendances comprises jusqu'au bout, n'a été lancée par
        aucune tâche, si une recette déclarée prend des paramètres (`just a
        b` donnerait `b` à `a`), ou si une recette lancée en tranches a une
        dépendance (chaque tranche la relancerait entière).

    python3 tools/porte-ci.py recettes --ci-yml .github/workflows/ci.yml
        La même couverture lue dans les lignes `RECETTES:` et
        `RECETTES_EN_TRANCHES:` du fichier de la CI ; l'étape qui porte une
        ligne doit lancer `just $RECETTES` (ou `just $RECETTES_EN_TRANCHES`),
        et chaque tâche du fichier doit être dans les `needs` de `porte`. La
        porte locale refuse ainsi l'oubli avant l'envoi (`test_porte_ci.py`,
        dans `outils-test`).

    python3 tools/porte-ci.py tranches DOSSIER
        Dans la tâche qui clôt les tranches de Vitest. Chaque
        `manifest-<i>.json` de Bunpō doit avoir son `report-<i>.json`, et ce
        rapport doit nommer exactement les fichiers que le manifeste a
        confiés à la tranche, aucun en échec. `bunpo verify` vérifie ce que
        chaque tranche a reçu, pas ce qu'elle a lancé : le 6 décembre 2026, un
        rapport privé d'un fichier sur 66 a passé `record`, `verify` et
        `merge` de la v0.1.4 sur un simple avertissement.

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

#: Une déclaration de `ci.yml` : `RECETTES: fmt-check lint test`, ou
#: `RECETTES_EN_TRANCHES: front-test` dans la matrice des tranches.
LIGNE_RECETTES = re.compile(
    r"^[ \t]*(?P<cle>RECETTES(?:_EN_TRANCHES)?):[ \t]*(?P<noms>[^#\n]*)", re.MULTILINE
)

#: Une tâche de `ci.yml` : son nom, deux espaces sous `jobs:`, et peut-être
#: un commentaire. Une autre ligne à ce niveau est illisible, pas ignorée : le
#: 6 décembre 2026, `  lent:   # …` échappait à la lecture de `needs`.
LIGNE_TACHE = re.compile(r"^  (?P<nom>[A-Za-z0-9_-]+):\s*(?:#.*)?$")

#: Le début d'une étape d'une tâche : `      - uses: ...` ou `      - id: ...`.
DEBUT_ETAPE = re.compile(r"^      - |^  [^ #]", re.MULTILINE)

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
    """Les recettes du justfile, telles que `just` les comprend.

    Un alias y pointe sur la recette qu'il nomme, dont le champ `name` porte
    le vrai nom : c'est lui que la couverture compte.
    """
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
        nom = recettes[pile.pop()]["name"]  # un alias compte pour sa cible
        if nom in vues:
            continue
        vues.add(nom)
        pile.extend(dep["recipe"] for dep in recettes[nom]["dependencies"])
    return vues


def couverture(
    recettes: dict[str, dict],
    racine: str,
    lancees: dict[str, set[str]],
    en_tranches: dict[str, set[str]],
) -> list[str]:
    """Une recette inconnue, mal déclarée, ou de la racine sans personne pour la lancer.

    Seules comptent les recettes qui font quelque chose (un corps) : `check`
    ou `front` ne font que rassembler, et sont couvertes quand leurs
    dépendances le sont.

    Une recette lancée en tranches tourne une fois par tranche, sur sa part :
    une dépendance y tournerait aussi une fois par tranche, et entière. Elle
    va dans une tâche sans tranches.
    """
    if racine not in recettes:
        raise IllisibleError(f"la recette `{racine}` n'existe pas dans le justfile")
    # Les deux listes l'une après l'autre, et non fusionnées : une tâche qui
    # publierait les deux sorties garderait sinon la seconde seulement.
    toutes = [*sorted(lancees.items()), *sorted(en_tranches.items())]
    refus = [
        f"la tâche `{tache}` déclare `{nom}`, que le justfile ne connaît pas"
        for tache, noms in toutes
        for nom in sorted(noms)
        if nom not in recettes
    ]
    refus += [
        f"la tâche `{tache}` déclare `{nom}`, qui prend des paramètres : `just {nom} …` "
        "lui donnerait en arguments les recettes qui la suivent"
        for tache, noms in toutes
        for nom in sorted(noms)
        if nom in recettes and recettes[nom]["parameters"]
    ]
    refus += [
        f"`{nom}` est lancée en tranches et dépend de `{dep['recipe']}` : chaque tranche la "
        "relancerait ; la mettre dans une tâche sans tranches"
        for _, noms in sorted(en_tranches.items())
        for nom in sorted(noms)
        if nom in recettes
        for dep in recettes[nom]["dependencies"]
    ]
    listes = (*lancees.values(), *en_tranches.values())
    connues = {nom for noms in listes for nom in noms if nom in recettes}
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


def declarees(ci_yml: Path) -> tuple[dict[str, set[str]], dict[str, set[str]], list[str]]:
    """Les recettes que `ci.yml` déclare, ligne par ligne, et les étapes qui ne les lancent pas.

    Une ligne ne compte que si son étape lance `just` sur elle : le 6 décembre
    2026, le bilan des tranches déclarait `front-test` par un `echo`, et les
    tranches lançaient Vitest sans la recette. Une ligne ajoutée à
    `front-test`, une dépendance ou un `pretest` tournaient en local et
    jamais en CI, sous une porte verte.
    """
    texte = ci_yml.read_text(encoding="utf-8")
    debuts = [m.start() for m in DEBUT_ETAPE.finditer(texte)]
    lancees: dict[str, set[str]] = {}
    en_tranches: dict[str, set[str]] = {}
    refus: list[str] = []
    for i, m in enumerate(LIGNE_RECETTES.finditer(texte), 1):
        cle = m.group("cle")
        avant = [d for d in debuts if d < m.start()]
        apres = [d for d in debuts if d > m.start()]
        if not avant:
            raise IllisibleError(f"{ci_yml.name} : la ligne {cle} n° {i} n'est dans aucune étape")
        etape = texte[avant[-1] : apres[0] if apres else len(texte)]
        if not re.search(rf"\bjust \${cle}\b", etape):
            refus.append(
                f"{ci_yml.name} : l'étape qui déclare {cle} n° {i} ne lance pas `just ${cle}` : "
                "ses recettes compteraient sans tourner"
            )
        cible = en_tranches if cle == "RECETTES_EN_TRANCHES" else lancees
        cible[f"{ci_yml.name}, ligne {cle} n° {i}"] = set(m.group("noms").strip("\"' ").split())
    if not lancees and not en_tranches:
        raise IllisibleError(f"{ci_yml} ne déclare aucune ligne `RECETTES:`")
    return lancees, en_tranches, refus


def taches(ci_yml: Path, texte: str) -> set[str]:
    """Les tâches de `ci.yml` : chaque ligne à deux espaces sous `jobs:`."""
    if "\njobs:\n" not in texte:
        raise IllisibleError(f"{ci_yml} n'a pas de bloc `jobs:`")
    noms: set[str] = set()
    for ligne in texte.split("\njobs:\n", 1)[1].splitlines():
        if not ligne.strip() or ligne.lstrip().startswith("#") or ligne.startswith("   "):
            continue
        if not ligne.startswith("  "):
            break  # la clé suivante du premier niveau : la fin de `jobs:`
        trouve = LIGNE_TACHE.match(ligne)
        if trouve is None:
            raise IllisibleError(f"{ci_yml.name} : ligne de tâche illisible : {ligne!r}")
        noms.add(trouve.group("nom"))
    return noms


def attente(ci_yml: Path) -> list[str]:
    """Chaque tâche de `ci.yml` doit être dans les `needs` de `porte`.

    `porte` ne voit que ce qu'elle attend : une tâche hors de sa liste peut
    échouer, ou lancer une recette, sans que son verdict le sache.
    """
    texte = ci_yml.read_text(encoding="utf-8")
    noms = taches(ci_yml, texte)
    trouve = BESOINS_PORTE.search(texte)
    if trouve is None:
        raise IllisibleError(f"{ci_yml} n'a pas de tâche `porte` avec `needs: [...]`")
    attendues = {nom.strip() for nom in trouve.group("noms").split(",")}
    return [
        f"la tâche `{nom}` n'est pas dans les `needs` de `porte` : son verdict ne compterait pas"
        for nom in sorted(noms - attendues - {"porte"})
    ]


def recettes_cmd(args: argparse.Namespace) -> int:
    recettes = arbre(args.justfile)
    refus: list[str] = []
    if args.ci_yml:
        lancees, en_tranches, refus = declarees(args.ci_yml)
        refus += attente(args.ci_yml)
    else:
        lancees, en_tranches = {}, {}
        for tache, etat in sorted(besoins().items()):
            resultat = etat.get("result")
            if resultat != "success":
                refus.append(f"la tâche `{tache}` a fini `{resultat}`, pas `success`")
            sorties = etat.get("outputs") or {}
            lancees[tache] = set(sorties.get("recettes", "").split())
            if tranchees := set(sorties.get("recettes_en_tranches", "").split()):
                en_tranches[tache] = tranchees
    refus += couverture(recettes, args.racine, lancees, en_tranches)
    dire(
        *(
            f"  {t}: {' '.join(sorted(n)) or '(aucune recette)'}"
            for t, n in sorted(lancees.items())
        ),
        *(f"  {t}, en tranches: {' '.join(sorted(n))}" for t, n in sorted(en_tranches.items())),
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
        lus = lire(rapport_chemin)["tests"]
        rapportes = set(lus)
        # « - » dans les durées de la tranche, que le rapporteur de
        # `front/vitest.config.ts` écrit pour un fichier en échec : Bunpō le
        # garde, `timed: false`, sans durée. Le statut de la tranche dit déjà
        # l'échec ; ceci le redit, pour qu'un statut perdu (`|| true`,
        # `continue-on-error`) ne rende pas verte une tranche rouge.
        if echecs := sorted(nom for nom, essai in lus.items() if essai["timed"] is not True):
            refus.append(
                f"la tranche {index} a {len(echecs)} fichier(s) en échec : " + ", ".join(echecs)
            )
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
