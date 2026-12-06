"""Le profil d'avant, lu pour un moment: ce que l'émulateur faisait quand l'image s'est arrêtée.

L'échantillon `profil_2026-12-06_201941.txt` est le vrai profil d'avant de la
capture du 6 décembre 2026 à 20:20:01, réduit à 20:19:38.8 → 20:19:43.3 et à
ses fils, heures et morceaux de code (`perf script -F tid,time,ip,dso`). Ce
soir-là, les deux pages ont reçu un trou de 718 et 728 ms de 20:19:41.79 à
20:19:42.51. Le profil n'était pas encore daté en CLOCK_MONOTONIC: l'écart
murale-monotone ci-dessous a été lu à 21:07, et l'horloge de `perf` dérivait
de 0,22 à 0,30 s, ce qui déplace l'arrêt sans changer ce qu'il contient.
"""

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from nel3ab_control.boite_noire import profil
from nel3ab_control.boite_noire.profil import Echantillon

ECHANTILLON = Path(__file__).parent / "echantillons" / "profil_2026-12-06_201941.txt"
PARIS = ZoneInfo("Europe/Paris")
ECART = 1796565043.1759243
FILS = {
    477127: "<MainThread>",
    477128: "GUI.RenderLoop",
    477134: "GPU.MainThread",
    477358: "<TaskWorker1>",
    477359: "<TaskWorker2>",
    477365: "<ResInflateThre",
    477469: "<nus3::audio up",
}
AFFICHAGE = profil.FILS_AFFICHAGE["switch"]
EVLIST_MONOTONE = (
    "cpu/cycles/P: type: 0, { sample_period, sample_freq }: 199, sample_type: "
    "IP|TID|TIME|CALLCHAIN|PERIOD, use_clockid: 1, clockid: 1\n"
)


def _t(heure: str) -> float:
    return datetime.fromisoformat(f"2026-12-06T{heure}").replace(tzinfo=PARIS).timestamp() - ECART


def test_le_vrai_gel_de_20_19_41_est_le_fil_principal_dans_le_code_du_jeu() -> None:
    lus = profil.echantillons(ECHANTILLON.read_text(encoding="utf-8"))
    trouve = profil.arret(lus, FILS, AFFICHAGE, _t("20:19:40"), _t("20:19:43.3"), 199)

    assert trouve is not None
    assert 0.6 <= trouve.fin - trouve.debut <= 0.8
    nom, part, parts = trouve.fils[0]
    assert (nom, part >= 95, parts["code du jeu"] >= 95) == ("<MainThread>", True, True)
    assert trouve.fils[1][0] == "<ResInflateThre"
    assert "l'affichage ne tournait plus de 20:19:42.1 à 20:19:42.8 (0,7 s)" in profil.texte(
        trouve, ECART, PARIS
    )


def test_sans_arret_de_l_affichage_le_profil_ne_dit_rien() -> None:
    """Le jumeau: la seconde d'avant le gel, où l'image avançait."""
    lus = profil.echantillons(ECHANTILLON.read_text(encoding="utf-8"))
    assert profil.arret(lus, FILS, AFFICHAGE, _t("20:19:40"), _t("20:19:41.6"), 199) is None


def _serie(arrets: dict[int, int], secondes: float = 4.0) -> list[Echantillon]:
    """Un fil principal toujours là, et l'affichage sauf pendant `arrets` (tranche: durée)."""
    lus: list[Echantillon] = []
    pas = 1 / 199
    t = 0.0
    while t < secondes:
        tranche = int(t // profil.TRANCHE_S)
        lus.append(Echantillon(t, 477127, "code du jeu"))
        arrete = any(debut <= tranche < debut + duree for debut, duree in arrets.items())
        if not arrete and int(t / pas) % 5 == 0:
            lus.append(Echantillon(t, 477128, ".NET"))
        t += pas
    return lus


def test_un_arret_de_200_ms_n_est_pas_dit_et_un_de_300_l_est() -> None:
    assert profil.arret(_serie({25: 2}), FILS, AFFICHAGE, 0.0, 4.0, 199) is None
    trouve = profil.arret(_serie({25: 3}), FILS, AFFICHAGE, 0.0, 4.0, 199)
    assert trouve is not None
    assert round(trouve.debut, 1) == 2.5


def test_un_tampon_qui_ne_remonte_pas_avant_l_arret_ne_prouve_rien() -> None:
    """Sans l'affichage vu dans les deux secondes d'avant, un fil absent ne dit rien."""
    sans_avant = [un for un in _serie({25: 5}) if un.t >= 2.5 or un.tid != 477128]
    assert profil.arret(sans_avant, FILS, AFFICHAGE, 0.0, 4.0, 199) is None


def test_un_profil_sans_horloge_monotone_n_est_pas_interprete(tmp_path: Path) -> None:
    dossier = _capture(tmp_path, ecart=ECART)
    sans = EVLIST_MONOTONE.replace("use_clockid: 1, clockid: 1", "build_id: 1")
    lanceur = _lanceur(sans, ECHANTILLON.read_text(encoding="utf-8"))
    dit = profil.constat(dossier, *_moment(), [], PARIS, lanceur)
    assert dit is not None and "sans horloge monotone" in dit
    assert lanceur.commandes == [["perf", "evlist", "-v", "-i", str(dossier / "avant.perf.data")]]


def test_un_profil_monotone_est_lu_par_la_capture(tmp_path: Path) -> None:
    dossier = _capture(tmp_path, ecart=ECART)
    lanceur = _lanceur(EVLIST_MONOTONE, ECHANTILLON.read_text(encoding="utf-8"))
    dit = profil.constat(dossier, *_moment(), [], PARIS, lanceur)
    assert dit is not None and dit.startswith("profil d'avant : l'affichage ne tournait plus")
    assert "<MainThread>" in dit


def test_les_captures_d_un_moment_sont_celles_de_sa_salle_jusqu_a_90_s_apres(
    tmp_path: Path,
) -> None:
    for nom in (
        "2026-12-06T20-19-30-salle1-chute",
        "2026-12-06T20-20-01-salle1-chute",
        "2026-12-06T20-20-01-salle2-chute",
        "2026-12-06T20-21-20-salle1-chute",
    ):
        (tmp_path / nom).mkdir()
    # Les bornes d'un moment arrivent en UTC (le journal du worker); les dossiers
    # sont nommés à l'heure des joueurs.
    debut, fin = (quand.astimezone(UTC) for quand in _moment())
    assert [p.name for p in profil.captures_du_moment(tmp_path, 1, debut, fin, PARIS)] == [
        "2026-12-06T20-20-01-salle1-chute"
    ]


def _moment() -> tuple[datetime, datetime]:
    return (
        datetime(2026, 12, 6, 20, 19, 40, tzinfo=PARIS),
        datetime(2026, 12, 6, 20, 19, 45, tzinfo=PARIS),
    )


def _capture(tmp_path: Path, ecart: float) -> Path:
    dossier = tmp_path / "2026-12-06T20-20-01-salle1-chute"
    dossier.mkdir()
    (dossier / "avant.perf.data").write_bytes(b"profil")
    fils = [{"nom": nom, "tid": tid} for tid, nom in FILS.items()]
    capture = {"moteur": {"moteur": "switch", "salle": 1, "fils": fils}}
    capture["murale_moins_monotone_s"] = ecart
    (dossier / "capture.json").write_text(json.dumps(capture), encoding="utf-8")
    return dossier


class _Lanceur:
    def __init__(self, evlist: str, script: str) -> None:
        self.evlist, self.script = evlist, script
        self.commandes: list[list[str]] = []

    def __call__(self, argv: Sequence[str], delai: float) -> tuple[int, str, str]:
        self.commandes.append(list(argv))
        return 0, self.evlist if argv[1] == "evlist" else self.script, ""


def _lanceur(evlist: str, script: str) -> _Lanceur:
    return _Lanceur(evlist, script)


def test_l_horloge_monotone_demande_les_deux_attributs() -> None:
    """`clockid` sans `use_clockid` n'est pas lu par le noyau: l'heure resterait l'interne."""
    assert profil.horloge_monotone(EVLIST_MONOTONE)
    assert not profil.horloge_monotone(EVLIST_MONOTONE.replace("use_clockid: 1, ", ""))
    assert not profil.horloge_monotone(EVLIST_MONOTONE.replace("clockid: 1\n", "clockid: 7\n"))
    assert profil.frequence(EVLIST_MONOTONE) == 199
