#!/usr/bin/env python3
"""Lit une campagne de jitmon : par phase, ce que la compilation .NET a coûté
aux fils de Ryubing, les trous d'image, et ce qui compilait pendant chacun.

    analyse-jit.py CAMPAGNE [--apres S] [--trou MS]

`--apres` (120 s par défaut) écarte le démarrage : la fenêtre comptée commence
S secondes après le début de la phase (`garde.txt`, horloge CLOCK_MONOTONIC).
Un trou est un écart entre deux images capturées de plus de `--trou` ms (50).
L'heure d'une compilation (`qpc_ns`) et celle d'une image (`full-trace.txt`,
µs) sont toutes deux CLOCK_MONOTONIC : jitmon le vérifie ligne par ligne
(`recu_ns` doit suivre `qpc_ns` de peu), et ce script refuse une phase où ce
n'est pas le cas.
"""

import argparse
import collections
import json
import re
import sys
from pathlib import Path


def fenetres_chargees(phase: Path, seuil: float) -> list[tuple[float, float]]:
    """Les fenêtres où la machine était chargée, en secondes CLOCK_MONOTONIC.

    `calme.txt` donne toutes les 10 s environ la part inactive du processeur sur
    2 s (`calme.sh`), datée en UTC à la seconde. `garde.txt` donne au début de
    la phase l'heure UTC et l'heure monotone ensemble : de quoi passer de l'une
    à l'autre. Un relevé sous `seuil` % d'inactivité charge les 10 s qui le
    suivent ; une phase sans relevé est entièrement chargée (rien ne la dit
    calme).
    """
    import datetime

    ligne = next(x for x in (phase / "garde.txt").read_text().splitlines() if x.startswith("debut "))
    utc = datetime.datetime.fromisoformat(ligne.split()[3].replace("Z", "+00:00")).timestamp()
    decalage = float(re.search(r"mono=([\d.]+)", ligne).group(1)) - utc
    chargees = []
    vus = 0
    chemin = phase / "calme.txt"
    for x in chemin.read_text().splitlines() if chemin.exists() else []:
        m = re.search(r"date (\S+) .*inactif (\d+)%", x)
        if not m:
            continue
        vus += 1
        t = datetime.datetime.fromisoformat(m.group(1) + "+00:00").timestamp() + decalage
        if int(m.group(2)) < seuil:
            chargees.append((t - 1, t + 11))
    if vus == 0:
        chargees.append((0.0, float("inf")))
    return chargees


def debut(phase: Path) -> float:
    for ligne in (phase / "garde.txt").read_text().splitlines():
        if ligne.startswith("debut "):
            return float(re.search(r"mono=([\d.]+)", ligne).group(1))
    raise ValueError(f"{phase}: pas de début dans garde.txt")


def lignes(chemin: Path) -> list[dict]:
    if not chemin.exists():
        return []
    sortie = []
    for ligne in chemin.read_text().splitlines():
        try:
            sortie.append(json.loads(ligne))
        except json.JSONDecodeError:
            continue
    return sortie


def cpu_emulateur(dossier: Path) -> dict | None:
    """Le temps processeur de l'émulateur après la première minute, en % d'un
    cœur, et celui du fil de fond du runtime (`echantillons.jsonl` du banc)."""
    chemin = dossier / "echantillons.jsonl"
    if not chemin.exists():
        return None
    noms, ech = {}, []
    for ligne in chemin.read_text().splitlines():
        j = json.loads(ligne)
        if "nom" in j:
            noms[j["nom"][0]] = j["nom"][1]
        elif "fils" in j:
            ech.append(j)
    if len(ech) < 2:
        return None
    deb = next((e for e in ech if e["t"] - ech[0]["t"] >= 60), None)
    fin = ech[-1]
    if deb is None or fin["t"] <= deb["t"]:
        return None

    # Par fil : sa dernière valeur dans la fenêtre moins celle du début (zéro
    # s'il est né après). Le fil de fond du runtime meurt après 4 s sans
    # travail et renaît sous un autre numéro : une simple différence de sommes
    # entre deux échantillons le comptait en négatif.
    dernier: dict[str, int] = {}
    for e in ech:
        if e["t"] < deb["t"]:
            continue
        for k, v in e["fils"].items():
            dernier[k] = v[0]

    def somme(filtre=lambda n: True):
        return sum(
            v - deb["fils"].get(k, [0])[0] for k, v in dernier.items() if filtre(noms.get(k, ""))
        )

    duree = fin["t"] - deb["t"]
    return {
        "emulateur_pct": round(somme() / 1e9 / duree * 100, 1),
        "tiers_pct": round(somme(lambda n: n.startswith(".NET Tiered")) / 1e9 / duree * 100, 1),
    }


def phase(dossier: Path, apres: float, seuil_trou: float, calme: float | None = None) -> dict:
    t0 = debut(dossier) + apres
    tout = lignes(dossier / "jit.jsonl")
    chargees = fenetres_chargees(dossier, calme) if calme is not None else []

    def calmes(t: float) -> bool:
        return not any(a <= t < b for a, b in chargees)

    jits = [d for d in tout if d.get("evt") == "jit" and calmes(d["qpc_ns"] / 1e9)]
    # Le runtime envoie ses événements par paquets : un événement arrive après
    # son heure, jamais avant, et jamais après la fin de la session. Une autre
    # horloge donnerait un écart négatif ou énorme.
    connexion = next((d for d in tout if d.get("evt") == "connexion"), {})
    arret = next((d for d in tout if d.get("evt") == "arret"), {})
    session = (arret.get("mono_ns", 0) - connexion.get("mono_ns", 0)) / 1e9
    ecarts = [(d["recu_ns"] - d["qpc_ns"]) / 1e9 for d in tout if "recu_ns" in d]
    if ecarts and (min(ecarts) < 0 or max(ecarts) > session + 30):
        raise ValueError(f"{dossier}: horloges de jitmon incohérentes ({min(ecarts)}, {max(ecarts)} s)")
    dans = [d for d in jits if d["qpc_ns"] / 1e9 >= t0]
    par_fil = collections.defaultdict(lambda: [0, 0.0, 0.0])
    for d in dans:
        cle = (d["fil"], d["niveau"])
        par_fil[cle][0] += 1
        par_fil[cle][1] += d["ms"]
        par_fil[cle][2] = max(par_fil[cle][2], d["ms"])
    images = []
    trace = dossier / "full-trace.txt"
    if trace.exists():
        images = [int(x) for x in trace.read_text().split() if x.strip().isdigit()]
    # La première image d'un enregistreur est la sortie vide de Sway : écartée.
    images = images[1:]
    trous = []
    for a, b in zip(images, images[1:]):
        if a / 1e6 < t0 or not calmes(a / 1e6):
            continue
        if (b - a) / 1e3 > seuil_trou:
            pendant = [d for d in jits if a * 1000 <= d["qpc_ns"] <= b * 1000]
            trous.append(
                {
                    "a_s": round(a / 1e6 - t0 + apres, 2),
                    "ms": round((b - a) / 1e3, 1),
                    "jit_ms": round(sum(d["ms"] for d in pendant), 1),
                    "jit_max": max(pendant, key=lambda d: d["ms"], default=None),
                }
            )
    # Le fil de fond du runtime recompile les méthodes chaudes au niveau
    # supérieur (Tier1) pendant que le code déjà compilé tourne : il n'arrête
    # aucun fil de l'émulateur. Tout autre fil attend sa compilation.
    bloquant = [d for d in dans if not d["fil"].startswith(".NET Tiered")]
    traducteur = [d for d in bloquant if d["methode"].startswith("Ryujinx.Graphics.Shader.")]
    cpu = cpu_emulateur(dossier)
    images_dans = [x for x in images if x / 1e6 >= t0]
    # Les secondes de la fenêtre comptée où la machine était calme.
    if images_dans:
        fin = images_dans[-1] / 1e6
        pas = [t0 + k for k in range(int(fin - t0))]
        secondes_calmes = sum(1 for t in pas if calmes(t))
    else:
        secondes_calmes = 0
    duree = (images_dans[-1] - images_dans[0]) / 1e6 if len(images_dans) > 1 else 0
    arrets = [d for d in tout if d.get("evt") == "arret_runtime"]
    arrets_dans = [d for d in arrets if d["qpc_ns"] / 1e9 >= t0 and calmes(d["qpc_ns"] / 1e9)]
    raisons = collections.Counter(d["raison"] for d in arrets_dans)
    avec_jit = [t for t in trous if t["jit_ms"] >= 5]
    return {
        "env": connexion.get("env"),
        "bloquant_n": len(bloquant),
        "bloquant_ms": round(sum(d["ms"] for d in bloquant), 1),
        "bloquant_max": max((d["ms"] for d in bloquant), default=None),
        "traducteur_n": len(traducteur),
        "traducteur_ms": round(sum(d["ms"] for d in traducteur), 1),
        "cpu": cpu,
        "jit_n": len(dans),
        "jit_ms": round(sum(d["ms"] for d in dans), 1),
        "par_fil": {f"{f} {n}": [c, round(ms, 1), round(mx, 1)] for (f, n), (c, ms, mx) in sorted(par_fil.items(), key=lambda kv: -kv[1][1])},
        "plus_longs": sorted(dans, key=lambda d: -d["ms"])[:5],
        "images": len(images_dans),
        "secondes_calmes": secondes_calmes,
        "secondes": round(duree, 1),
        "trous": trous,
        "arrets_n": len(arrets_dans),
        "arrets_max_ms": max((d["ms"] for d in arrets_dans), default=None),
        "arrets_raisons": dict(raisons),
        "trous_ms": round(sum(t["ms"] for t in trous), 1),
        "trous_avec_jit": len(avec_jit),
        "trous_jit_ms": round(sum(t["jit_ms"] for t in trous), 1),
        "trou_max": max(trous, key=lambda t: t["ms"], default=None),
        "ecart_horloge_s": [round(min(ecarts), 3), round(max(ecarts), 3)] if ecarts else None,
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("campagne", type=Path)
    p.add_argument("--apres", type=float, default=120)
    p.add_argument("--trou", type=float, default=50)
    p.add_argument("--calme", type=float, default=None,
                   help="écarter les fenêtres où le processeur était inactif à moins de CALME %%")
    p.add_argument("--json", action="store_true")
    a = p.parse_args()
    resultats = {}
    for dossier in sorted(x for x in a.campagne.iterdir() if (x / "garde.txt").exists()):
        resultats[dossier.name] = phase(dossier, a.apres, a.trou, a.calme)
    if a.json:
        json.dump(resultats, sys.stdout, indent=1, ensure_ascii=False)
        return
    for nom, r in resultats.items():
        print(f"== {nom} env={r['env']} horloge={r['ecart_horloge_s']}")
        print(f"   après {a.apres:.0f} s : {r['jit_n']} compilations de 1 ms ou plus, {r['jit_ms']} ms ;"
              f" {r['images']} images sur {r['secondes']} s, dont {r['secondes_calmes']} s calmes comptées")
        print(f"   compilations qui font attendre un fil : {r['bloquant_n']}, {r['bloquant_ms']} ms, la plus longue"
              f" {r['bloquant_max']} ms ; dont le traducteur de shaders : {r['traducteur_n']}, {r['traducteur_ms']} ms ;"
              f" processeur {r['cpu']}")
        print(f"   {len(r['trous'])} trous > {a.trou:.0f} ms ({r['trous_ms']} ms en tout), dont {r['trous_avec_jit']}"
              f" avec 5 ms de compilation ou plus pendant ; compilation pendant les trous : {r['trous_jit_ms']} ms ;"
              f" le plus long : {r['trou_max']['ms'] if r['trou_max'] else None} ms")
        print(f"   arrêts du runtime : {r['arrets_n']}, le plus long {r['arrets_max_ms']} ms, {r['arrets_raisons']}")
        for cle, (c, ms, mx) in list(r["par_fil"].items())[:8]:
            print(f"   {cle}: {c} compilations, {ms} ms, la plus longue {mx} ms")
        for d in r["plus_longs"]:
            print(f"   long : {d['ms']} ms {d['fil']} {d['niveau']} il={d['il']} {d['methode'][:90]}")
        for t in sorted(r["trous"], key=lambda t: -t["jit_ms"])[:6]:
            m = t["jit_max"]
            print(f"   trou à {t['a_s']} s : {t['ms']} ms, compilation pendant {t['jit_ms']} ms"
                  + (f" (dont {m['ms']} ms {m['fil']} {m['niveau']} {m['methode'][:60]})" if m else ""))


if __name__ == "__main__":
    main()
