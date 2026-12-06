"""Ce que l'émulateur faisait pendant un arrêt de l'image, lu dans le profil d'avant.

# Le trou que ça bouche

Le 6 décembre 2026, quatre captures de Smash gardaient le profil des secondes
qui précédaient leur gel (`avant.perf.data`, le `perf` roulant), et aucune ne
le disait: il a fallu le relire à la main. Les quatre montraient la même chose:
pendant 0,6 à 0,7 s, le fil principal du jeu tournait à 96 à 99 % d'un cœur
dans le code du jeu traduit, et les deux fils d'affichage de Ryubing n'avaient plus un
seul échantillon. Ni compilation de shaders, ni ramasse-miettes, ni pilote, ni
noyau. Ce module fait cette lecture.

# Ce qu'il lit

Chaque échantillon dit son fil, son heure et le morceau de code où il tombe:

- « code du jeu »: la mémoire exécutable anonyme où l'émulateur range le code
  du jeu qu'il a traduit (`perf` la nomme `/tmp/perf-<pid>.map`);
- « .NET »: le code C# de Ryubing, compilé par .NET dans sa double projection
  (`memfd:doublemapper`);
- « runtime »: l'exécutable lui-même, où vivent le runtime .NET et son
  ramasse-miettes;
- « pilote »: le pilote Vulkan; « noyau »: le noyau et son pilote amdgpu.

Un ARRÊT est une suite de tranches de 100 ms où les fils d'affichage du moteur
n'ont aucun échantillon pendant que le processus en a: 300 ms au moins, la
borne où un joueur voit l'image s'arrêter (`chronologie.TROU_MS` dit 250 pour
une fenêtre entière). On ne le cherche que pour un moteur dont on connaît les
fils d'affichage, et seulement si ces fils ont des échantillons dans les deux
secondes qui précèdent: sinon le tampon ne remonte pas jusque-là, et un fil
absent ne prouverait rien.

# L'heure

Le profil est daté en CLOCK_MONOTONIC depuis le 6 décembre 2026 (`roulant.py`,
`-k`), et la capture note l'écart entre l'heure murale et cette horloge. Un
profil sans cette horloge n'est pas interprété: l'horloge interne de `perf`
dérivait de 0,22 à 0,30 s sur les gels de ce soir-là, de 44 à 60 % d'un arrêt
de 500 ms.
"""

import json
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

#: Les fils qui présentent l'image, par moteur. Ryubing: le fil qui rend et
#: présente (`GUI.RenderLoop`) et celui qui exécute les commandes GPU du jeu.
FILS_AFFICHAGE: dict[str, tuple[str, ...]] = {"switch": ("GUI.RenderLoop", "GPU.MainThread")}

TRANCHE_S = 0.1
ARRET_MIN_S = 0.3
#: Combien de secondes avant l'arrêt les fils d'affichage doivent avoir été
#: vus: la preuve que le tampon couvre ce moment.
COUVERTURE_S = 2.0
#: Combien de fils nommer dans le constat.
FILS_DITS = 3
#: Une capture prise jusqu'à ceci après la fin d'un moment le couvre encore: le
#: déclencheur lit les mesures des pages, écrites toutes les dix secondes, et un
#: gel peut attendre la fin d'une autre capture (`service.ATTENTE_MAX`, 60 s).
APRES = timedelta(seconds=90)

_LIGNE = re.compile(r"^\s*(\d+)\s+([\d.]+):\s+[0-9a-f]+\s+\((.*)\)\s*$")


@dataclass(frozen=True)
class Echantillon:
    t: float
    tid: int
    categorie: str


@dataclass(frozen=True)
class Lecture:
    """Ce qu'un profil dit d'une fenêtre: l'arrêt trouvé, et s'il la couvre.

    Non couverte, la fenêtre ne permet aucune conclusion: ni arrêt, ni absence
    d'arrêt. Un tampon qui commence après le début de la fenêtre, ou au milieu
    d'un arrêt, ne dit pas ce qui s'est passé avant lui.
    """

    arret: "Arret | None"
    couverte: bool


@dataclass(frozen=True)
class Arret:
    """Un arrêt de l'image dans le profil, et les fils qui tournaient pendant."""

    debut: float
    fin: float
    #: Par fil: son nom, sa part d'un cœur et la part de chaque catégorie, en %.
    fils: list[tuple[str, int, dict[str, int]]]


def categorie(dso: str) -> str:
    if dso.startswith("/tmp/perf-") and dso.endswith(".map"):  # noqa: S108 - un nom, pas un fichier
        return "code du jeu"
    if "doublemapper" in dso:
        return ".NET"
    if "kernel" in dso or "amdgpu" in dso:
        return "noyau"
    if "vulkan" in dso:
        return "pilote"
    if dso.endswith(("/Ryujinx", "/Ryubing")) or dso in ("Ryujinx", "Ryubing"):
        return "runtime"
    return "autre"


def horloge_monotone(evlist: str) -> bool:
    """Vrai si chaque événement du profil est daté en CLOCK_MONOTONIC (`clockid` 1).

    Les deux attributs, pas un seul: `clockid` sans `use_clockid` n'est pas lu.
    """
    blocs = [bloc for bloc in evlist.splitlines() if bloc.strip()]
    return bool(blocs) and all(
        re.search(r"\buse_clockid: 1\b", bloc) and re.search(r"\bclockid: 1\b", bloc)
        for bloc in blocs
    )


def frequence(evlist: str) -> int | None:
    # « { sample_period, sample_freq }: 199 » dans la sortie de `perf evlist -v`.
    trouvee = re.search(r"sample_freq\s*\}?:\s*(\d+)", evlist)
    return int(trouvee.group(1)) if trouvee else None


def echantillons(script: str) -> list[Echantillon]:
    """Les lignes de `perf script -F tid,time,ip,dso --hide-call-graph`."""
    lus: list[Echantillon] = []
    for ligne in script.splitlines():
        if trouvee := _LIGNE.match(ligne):
            lus.append(
                Echantillon(
                    float(trouvee.group(2)), int(trouvee.group(1)), categorie(trouvee.group(3))
                )
            )
    return lus


def arret(
    lus: Sequence[Echantillon],
    noms: dict[int, str],
    affichage: Iterable[str],
    debut: float,
    fin: float,
    hz: float,
) -> Lecture:
    """Le plus long arrêt des fils d'affichage dans [debut, fin], en secondes monotones.

    La fenêtre est couverte quand les fils d'affichage ont un échantillon avant
    son début et le processus un après sa fin; un arrêt trouvé l'est quand les
    fils d'affichage ont été vus dans les `COUVERTURE_S` qui le précèdent.
    """
    affichage = set(affichage)
    vus = [un.t for un in lus if noms.get(un.tid) in affichage]
    couverte = bool(vus) and min(vus) <= debut and max(un.t for un in lus) >= fin - TRANCHE_S
    tranches: dict[int, list[Echantillon]] = {}
    for un in lus:
        if debut <= un.t < fin:
            tranches.setdefault(int((un.t - debut) // TRANCHE_S), []).append(un)
    meilleur: tuple[int, int] | None = None
    depart: int | None = None
    total = int((fin - debut) // TRANCHE_S) + 1
    for rang in range(total + 1):
        dedans = tranches.get(rang, [])
        arrete = bool(dedans) and not any(noms.get(un.tid) in affichage for un in dedans)
        if arrete and depart is None:
            depart = rang
        if not arrete and depart is not None:
            if meilleur is None or rang - depart > meilleur[1] - meilleur[0]:
                meilleur = (depart, rang)
            depart = None
    if meilleur is None or (meilleur[1] - meilleur[0]) * TRANCHE_S < ARRET_MIN_S - 1e-9:
        return Lecture(None, couverte)
    a = debut + meilleur[0] * TRANCHE_S
    b = debut + meilleur[1] * TRANCHE_S
    if not any(a - COUVERTURE_S <= t < a for t in vus):
        return Lecture(None, False)
    par_fil: dict[int, dict[str, int]] = {}
    for un in lus:
        if a <= un.t < b:
            compte = par_fil.setdefault(un.tid, {})
            compte[un.categorie] = compte.get(un.categorie, 0) + 1
    duree = b - a
    fils = sorted(
        (
            (
                noms.get(tid, f"fil {tid}"),
                round(sum(compte.values()) / duree / hz * 100),
                {
                    cat: round(n / duree / hz * 100)
                    for cat, n in sorted(compte.items(), key=lambda p: -p[1])
                },
            )
            for tid, compte in par_fil.items()
        ),
        key=lambda fil: -fil[1],
    )
    return Lecture(Arret(a, b, fils[:FILS_DITS]), True)


def texte(trouve: Arret, murale_moins_monotone: float, zone: tzinfo) -> str:
    def heure(t: float) -> str:
        return datetime.fromtimestamp(t + murale_moins_monotone, tz=zone).strftime("%H:%M:%S.%f")[
            :10
        ]

    fils = "; ".join(
        f"{nom} {pct:.0f} % d'un cœur ("
        + ", ".join(f"{cat} {part:.0f}" for cat, part in parts.items())
        + ")"
        for nom, pct, parts in trouve.fils
    )
    duree = f"{trouve.fin - trouve.debut:.1f}".replace(".", ",")
    return (
        f"profil d'avant : l'affichage ne tournait plus de {heure(trouve.debut)} à "
        f"{heure(trouve.fin)} ({duree} s) ; pendant ce temps, {fils}"
    )


def noms_des_fils(
    capture: dict[str, Any], releves: Iterable[dict[str, Any]], salle: int
) -> dict[int, str]:
    """Le nom de chaque fil, par son numéro: la capture, puis les relevés de la salle."""
    noms: dict[int, str] = {}
    moteurs = [capture.get("moteur") or {}] + [
        moteur
        for releve in releves
        for moteur in releve.get("moteurs") or []
        if isinstance(moteur, dict) and moteur.get("salle") == salle
    ]
    for moteur in moteurs:
        for fil in moteur.get("fils") or []:
            if isinstance(fil, dict) and isinstance(fil.get("tid"), int) and fil.get("nom"):
                noms.setdefault(fil["tid"], str(fil["nom"]))
    return noms


Lanceur = Callable[[Sequence[str], float], tuple[int, str, str]]


def constat(
    dossier: Path,
    debut: datetime,
    fin: datetime,
    releves: list[dict[str, Any]],
    zone: tzinfo,
    lanceur: Lanceur,
) -> tuple[str | None, bool]:
    """Ce que le profil d'avant d'une capture dit de [debut, fin], et si c'est concluant.

    Rien quand la capture n'a pas de profil d'avant. Une phrase qui dit pourquoi
    quand il y en a un mais qu'il ne conclut pas: sans horloge monotone, illisible,
    ou qui ne remonte pas jusqu'au moment. Une autre capture peut alors conclure.
    """
    profil = dossier / "avant.perf.data"
    if not profil.is_file():
        return None, False
    try:
        capture = json.loads((dossier / "capture.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, False
    moteur = capture.get("moteur") or {}
    affichage = FILS_AFFICHAGE.get(str(moteur.get("moteur")))
    if affichage is None:
        return None, False
    ecart = capture.get("murale_moins_monotone_s")
    code, evlist, _ = lanceur(["perf", "evlist", "-v", "-i", str(profil)], 60)
    if code != 0 or not isinstance(ecart, int | float) or not horloge_monotone(evlist):
        return (
            f"profil d'avant dans {dossier.name}, sans horloge monotone : à lire à la main",
            False,
        )
    code, script, _ = lanceur(
        ["perf", "script", "-i", str(profil), "--hide-call-graph", "-F", "tid,time,ip,dso"], 120
    )
    if code != 0:
        return f"profil d'avant dans {dossier.name} illisible (perf script : {code})", False
    salle = moteur.get("salle")
    noms = noms_des_fils(capture, releves, salle if isinstance(salle, int) else -1)
    lu = arret(
        echantillons(script),
        noms,
        affichage,
        debut.timestamp() - ecart,
        fin.timestamp() - ecart,
        frequence(evlist) or 199,
    )
    if lu.arret is not None:
        return texte(lu.arret, ecart, zone), True
    if not lu.couverte:
        return f"profil d'avant dans {dossier.name} : il ne remonte pas jusqu'à ce moment", False
    return f"profil d'avant ({dossier.name}) : aucun arrêt de l'affichage de 300 ms ou plus", True


def constat_du_moment(
    captures: Path,
    salle: int,
    debut: datetime,
    fin: datetime,
    releves: list[dict[str, Any]],
    zone: tzinfo,
    lanceur: Lanceur,
) -> list[str]:
    """Ce que le profil d'avant dit d'un moment de la salle, pris dans ses captures.

    La seconde d'avant le moment en fait partie: ses fenêtres de 5 s se closent sur
    la fin du trou, et l'émulateur s'arrête avant que la page le voie. La première
    capture qui conclut parle; sinon, la première qui a dit pourquoi elle ne
    conclut pas.
    """
    reserve: str | None = None
    for dossier in captures_du_moment(captures, salle, debut, fin, zone):
        dit, concluant = constat(dossier, debut - timedelta(seconds=1), fin, releves, zone, lanceur)
        if dit is not None and concluant:
            return [dit]
        reserve = reserve or dit
    return [reserve] if reserve else []


def captures_du_moment(
    dossier: Path, salle: int, debut: datetime, fin: datetime, zone: tzinfo
) -> list[Path]:
    """Les captures de la salle prises entre le début du moment et 90 s après sa fin.

    Le nom d'un dossier commence par l'heure de la capture, à l'heure des joueurs
    (`zone`), quel que soit le fuseau des bornes: celles d'un moment viennent du
    journal du worker, en UTC.
    """
    trouvees: list[Path] = []
    try:
        noms = sorted(p.name for p in dossier.iterdir())
    except OSError:
        return []
    for nom in noms:
        if f"-salle{salle}-" not in nom:
            continue
        try:
            quand = datetime.strptime(nom[:19], "%Y-%m-%dT%H-%M-%S").replace(tzinfo=zone)
        except ValueError:
            continue
        if debut <= quand <= fin + APRES:
            trouvees.append(dossier / nom)
    return trouvees
