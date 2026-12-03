"""Les blocages de la carte graphique dans la boucle de la boîte noire.

Le suiveur est le vrai `SuiveurNoyau`, qui lance un faux `journalctl` aussi
strict que le vrai (`faux_journalctl.py`); les lignes du noyau sont les vraies
(`echantillons/noyau_*.jsonl`). La boucle est le vrai `BoiteNoire.tour`, avec le
vrai journal et le vrai déclencheur. Le dernier essai prend aussi le vrai
relevé, sur une fausse machine, et le vrai capteur.
"""

import json
import os
import signal
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nel3ab_control.boite_noire.capture import Capteur
from nel3ab_control.boite_noire.declencheur import Declencheur, Suiveur
from nel3ab_control.boite_noire.noyau import RELANCE_MIN_S, VIVANT_S, SuiveurNoyau, lancer
from nel3ab_control.boite_noire.releve import Releveur
from nel3ab_control.boite_noire.service import BoiteNoire, noyau_depuis
from nel3ab_control.journal import Journal, _zone
from nel3ab_control.settings import Settings
from tests.boite_noire.test_capture import FauxLanceur
from tests.boite_noire.test_releve import SOI, Machine, _ecrire, _stat
from tests.boite_noire.test_service import Executeur, FauxCapteur, FauxReleveur

ICI = Path(__file__).parent
ECHANTILLONS = ICI / "echantillons"
PARIS = _zone("Europe/Paris")

#: Le rpcs3 du 2 décembre 2026 à 12:18:20, dans la salle 1, né une heure avant
#: la réception de son blocage (1 305 364,47 s après le démarrage de lgf).
RPCS3 = {
    "pid": 1941091,
    "moteur": "ps3",
    "salle": 1,
    "conteneur": "nel3ab-switch-room-switch-Ab12Cd",
    "naissance_s": 1301000.0,
    "fils": [{"nom": "rsx::thread", "tid": 1941225, "cpu_pct": 60.0}],
}
#: Le même rpcs3 à 13:42:38 et 13:42:43, un autre processus.
RPCS3_13H = {**RPCS3, "pid": 2136863}
#: Celui de 17:31:22, entre deux anneaux de calcul de ffmpeg.
RPCS3_17H = {**RPCS3, "pid": 2473594}


def entrees(nom: str, heure: str = "") -> list[str]:
    """Les entrées brutes d'un échantillon, celles dont l'heure UTC commence ainsi."""
    gardees = []
    for brute in (ECHANTILLONS / f"noyau_{nom}.jsonl").read_text().splitlines():
        reel = int(json.loads(brute)["__REALTIME_TIMESTAMP"])
        quand = datetime.fromtimestamp(reel / 1e6, tz=_zone("UTC")).strftime("%H:%M:%S")
        if quand.startswith(heure):
            gardees.append(brute)
    assert gardees, f"l'échantillon {nom} a des lignes à {heure}"
    return gardees


class Journalctl:
    """Le faux `journalctl`, son journal, et le compte de ce qu'il a rendu."""

    def __init__(self, dossier: Path) -> None:
        dossier.mkdir(parents=True, exist_ok=True)
        self.journal = dossier / "journal.jsonl"
        self.journal.touch()
        self.relais = dossier / "relais"
        self.programme = dossier / "journalctl"
        self.programme.write_text(
            "#!/bin/sh\n"
            f"FAUX_JOURNAL='{self.journal}' FAUX_RELAIS='{self.relais}' "
            f"exec '{sys.executable}' '{ICI / 'faux_journalctl.py'}' \"$@\"\n"
        )
        self.programme.chmod(0o755)
        self.lancements: list[list[str]] = []
        self.processus: list[Any] = []

    def ajouter(self, lignes: list[str]) -> None:
        with self.journal.open("a") as fichier:
            fichier.write("".join(ligne + "\n" for ligne in lignes))

    def attendre(self, rendues: int) -> None:
        """Jusqu'à ce que le faux ait rendu `rendues` entrées, dix secondes au plus."""
        fin = time.monotonic() + 10
        while time.monotonic() < fin:
            try:
                if int(self.relais.read_text() or 0) >= rendues:
                    return
            except (OSError, ValueError):
                pass
            time.sleep(0.01)
        pytest.fail(f"le faux journalctl n'a pas rendu {rendues} entrées")

    def lanceur(self, argv: list[str], erreurs: Path) -> Any:
        """Le vrai lanceur, dont on retient les arguments et le processus: le
        script `exec` python, son pid est celui du faux."""
        self.lancements.append(argv)
        processus = lancer(argv, erreurs)
        self.processus.append(processus)
        return processus

    def tuer(self) -> None:
        os.kill(self.processus[-1].pid, signal.SIGKILL)


class Horloge:
    def __init__(self, debut: datetime) -> None:
        self.debut = debut
        self.secondes = 0.0

    def monotone(self) -> float:
        return self.secondes

    def murale(self) -> datetime:
        return self.debut + timedelta(seconds=self.secondes)


@pytest.fixture
def suiveurs() -> Any:
    """Chaque suiveur lancé par un essai est arrêté à la fin, même s'il échoue."""
    lances: list[SuiveurNoyau] = []
    yield lances
    for suiveur in lances:
        suiveur.arreter()


def _suiveur(
    tmp_path: Path, horloge: Horloge, faux: Journalctl, lances: list[SuiveurNoyau]
) -> SuiveurNoyau:
    suiveur = SuiveurNoyau(
        tmp_path / "bn" / "noyau-suivi.log",
        programme=str(faux.programme),
        lanceur=faux.lanceur,
        horloge=horloge.monotone,
    )
    lances.append(suiveur)
    return suiveur


def _jusqu_a(suiveur: SuiveurNoyau, horloge: Horloge, quoi: str) -> list[dict[str, Any]]:
    """Appelle `nouvelles` jusqu'à l'état `quoi`: un processus tué met un instant
    à le devenir pour `poll`."""
    fin = time.monotonic() + 10
    vus: list[dict[str, Any]] = []
    while time.monotonic() < fin:
        _, etats = suiveur.nouvelles(horloge.murale())
        vus += etats
        if any(etat["quoi"] == quoi for etat in etats):
            return vus
        time.sleep(0.01)
    pytest.fail(f"pas d'état « {quoi} »: {vus}")


# -- le suiveur ----------------------------------------------------------------


def test_le_premier_depart_ne_rejoue_pas_le_journal_et_suit_ce_qui_arrive(
    tmp_path: Path, suiveurs: list[SuiveurNoyau]
) -> None:
    """Sans `-n 0`, `journalctl -f` rendrait les dix dernières lignes: une boîte
    noire qui redémarre rejouerait le blocage de 12:18:20 comme s'il arrivait."""
    faux = Journalctl(tmp_path / "faux")
    faux.ajouter(entrees("2026-12-02", "12:18:20"))
    horloge = Horloge(datetime.fromisoformat("2026-12-02T13:42:30+00:00"))
    suiveur = _suiveur(tmp_path, horloge, faux, suiveurs)

    lignes, etats = suiveur.nouvelles(horloge.murale())
    faux.attendre(0)
    assert (lignes, etats) == ([], []), "rien d'annoncé avant une seconde de vie"
    assert faux.lancements == [
        [str(faux.programme), "-k", "-f", "-o", "json", "--no-pager", "-n", "0"]
    ]
    horloge.secondes = VIVANT_S
    lignes, etats = suiveur.nouvelles(horloge.murale())
    assert lignes == []
    assert [etat["quoi"] for etat in etats] == ["noyau suivi"]
    assert suiveur.suivi

    faux.ajouter(entrees("2026-12-02", "13:42:38"))
    faux.attendre(9)
    lignes, etats = suiveur.nouvelles(horloge.murale())
    assert len(lignes) == 9 and etats == []
    assert lignes[4].message.endswith(
        "ring gfx_0.0.0 timeout, signaled seq=86816487, emitted seq=86816489"
    )


def test_un_suiveur_tue_se_dit_perdu_puis_reprend_apres_son_curseur_sans_perte(
    tmp_path: Path, suiveurs: list[SuiveurNoyau]
) -> None:
    """Le blocage de 13:42:43 arrive pendant que le suiveur est mort: la reprise
    après le dernier curseur lu le rend quand même."""
    faux = Journalctl(tmp_path / "faux")
    horloge = Horloge(datetime.fromisoformat("2026-12-02T13:42:30+00:00"))
    suiveur = _suiveur(tmp_path, horloge, faux, suiveurs)
    suiveur.nouvelles(horloge.murale())
    faux.attendre(0)  # parti: ce qui s'ajoute maintenant n'est plus de l'historique
    faux.ajouter(entrees("2026-12-02", "13:42:38"))
    faux.attendre(9)
    lues, _ = suiveur.nouvelles(horloge.murale())
    assert len(lues) == 9

    faux.tuer()
    faux.ajouter(entrees("2026-12-02", "13:42:43"))
    (perdu,) = [e for e in _jusqu_a(suiveur, horloge, "noyau perdu") if e["quoi"] == "noyau perdu"]
    assert perdu["code"] == -signal.SIGKILL
    assert perdu["relance_s"] == RELANCE_MIN_S
    assert not suiveur.suivi
    assert suiveur.nouvelles(horloge.murale()) == ([], []), "pas de relance avant cinq secondes"

    horloge.secondes += RELANCE_MIN_S
    faux.relais.unlink()  # le relancé compte ce qu'IL rend
    lignes, etats = suiveur.nouvelles(horloge.murale())
    assert etats == []
    dernier = json.loads(entrees("2026-12-02", "13:42:38")[-1])["__CURSOR"]
    assert faux.lancements[-1][-1] == f"--after-cursor={dernier}"
    faux.attendre(9)
    horloge.secondes += VIVANT_S
    lignes, etats = suiveur.nouvelles(horloge.murale())
    assert [etat["quoi"] for etat in etats] == ["noyau repris"]
    assert etats[0]["sans_perte"] is True
    assert len(lignes) == 9
    assert "seq=86816648" in lignes[4].message


def test_un_curseur_refuse_repart_de_la_fin_et_ne_promet_pas_l_absence_de_perte(
    tmp_path: Path, suiveurs: list[SuiveurNoyau]
) -> None:
    """Un journal tourné ou vidé ne connaît plus le curseur: `journalctl` sort
    aussitôt sur 1. La reprise annoncée trop tôt aurait dit « sans perte »."""
    faux = Journalctl(tmp_path / "faux")
    horloge = Horloge(datetime.fromisoformat("2026-12-02T13:42:30+00:00"))
    suiveur = _suiveur(tmp_path, horloge, faux, suiveurs)
    suiveur.nouvelles(horloge.murale())
    faux.attendre(0)  # parti: ce qui s'ajoute maintenant n'est plus de l'historique
    faux.ajouter(entrees("2026-12-02", "13:42:38"))
    faux.attendre(9)
    suiveur.nouvelles(horloge.murale())
    faux.tuer()
    _jusqu_a(suiveur, horloge, "noyau perdu")
    faux.journal.write_text("")  # le journal vidé: le curseur n'y est plus

    horloge.secondes += RELANCE_MIN_S
    etats = _jusqu_a_lancement_fini(suiveur, horloge)
    assert etats == [], "ni reprise, ni seconde perte: la perte est déjà dite"
    assert "Failed to seek to cursor" in (tmp_path / "bn" / "noyau-suivi.log").read_text()
    horloge.secondes += 2 * RELANCE_MIN_S
    suiveur.nouvelles(horloge.murale())
    assert faux.lancements[-1][-2:] == ["-n", "0"]
    horloge.secondes += VIVANT_S
    _, etats = suiveur.nouvelles(horloge.murale())
    assert [(e["quoi"], e["sans_perte"]) for e in etats] == [("noyau repris", False)]


def _jusqu_a_lancement_fini(suiveur: SuiveurNoyau, horloge: Horloge) -> list[dict[str, Any]]:
    """Relance, puis attend que le processus relancé soit mort."""
    vus: list[dict[str, Any]] = []
    _, etats = suiveur.nouvelles(horloge.murale())
    vus += etats
    fin = time.monotonic() + 10
    while suiveur.suivi and time.monotonic() < fin:
        time.sleep(0.01)
    _, etats = suiveur.nouvelles(horloge.murale())
    return vus + etats


def test_un_journalctl_introuvable_se_dit_une_fois_et_se_retente(tmp_path: Path) -> None:
    horloge = Horloge(datetime.fromisoformat("2026-12-02T13:42:30+00:00"))
    suiveur = SuiveurNoyau(
        tmp_path / "noyau-suivi.log", programme=str(tmp_path / "absent"), horloge=horloge.monotone
    )

    _, etats = suiveur.nouvelles(horloge.murale())
    (perdu,) = etats
    assert perdu["quoi"] == "noyau perdu"
    assert perdu["code"] is None
    assert perdu["erreur"].startswith("FileNotFoundError")
    horloge.secondes += RELANCE_MIN_S
    assert suiveur.nouvelles(horloge.murale()) == ([], []), "dit une fois, retenté en silence"
    assert not suiveur.suivi


def test_le_cout_du_suiveur_se_lit_en_millisecondes(
    tmp_path: Path, suiveurs: list[SuiveurNoyau]
) -> None:
    faux = Journalctl(tmp_path / "faux")
    horloge = Horloge(datetime.fromisoformat("2026-12-02T13:42:30+00:00"))
    suiveur = _suiveur(tmp_path, horloge, faux, suiveurs)
    assert suiveur.cout_ms() is None, "aucun suiveur, aucun coût"
    suiveur.nouvelles(horloge.murale())
    faux.attendre(0)

    assert suiveur.cout_ms() is None, "le premier relevé n'a pas d'écart"
    cout = suiveur.cout_ms()
    assert isinstance(cout, float) and cout >= 0


# -- dans la boucle ------------------------------------------------------------


class AvecVoisins(FauxReleveur):
    """Le faux relevé, qui liste aussi les voisins de la carte (`voisins_gpu`)."""

    def __init__(self, moteurs: list[dict[str, Any]], voisins: dict[str, Any]) -> None:
        super().__init__(moteurs)
        self.voisins = voisins

    def prendre(self, avec_allocateur: bool = True) -> dict[str, Any]:
        return {**super().prendre(avec_allocateur), "voisins_gpu": self.voisins}


def _boite(
    tmp_path: Path,
    moteurs: list[dict[str, Any]],
    debut: str,
    lances: list[SuiveurNoyau],
    executeur: Executeur | None = None,
    voisins: dict[str, Any] | None = None,
) -> tuple[BoiteNoire, Horloge, Journalctl, FauxCapteur, Settings]:
    reglages = Settings(journal_dir=tmp_path / "sessions", boite_noire_dir=tmp_path / "bn")
    reglages.journal_dir.mkdir(parents=True)
    horloge = Horloge(datetime.fromisoformat(debut).astimezone(PARIS))
    faux = Journalctl(tmp_path / "faux")
    releveur = FauxReleveur(moteurs) if voisins is None else AvecVoisins(moteurs, voisins)
    capteur = FauxCapteur()
    boite = BoiteNoire(
        reglages,
        releveur,
        capteur,
        Journal(reglages.boite_noire_dir / "releves", 7, "Europe/Paris"),
        Suiveur(reglages.journal_dir, PARIS),
        Declencheur(),
        executeur or Executeur(),
        horloge=horloge.monotone,
        murale=horloge.murale,
        noyau=_suiveur(tmp_path, horloge, faux, lances),
    )
    return boite, horloge, faux, capteur, reglages


def _lignes(reglages: Settings) -> list[dict[str, Any]]:
    return [
        json.loads(ligne)
        for fichier in sorted((reglages.boite_noire_dir / "releves").glob("*.jsonl"))
        for ligne in fichier.read_text(encoding="utf-8").splitlines()
    ]


def _demarrer(boite: BoiteNoire, horloge: Horloge, faux: Journalctl) -> None:
    """Deux tours: le suiveur part, puis s'annonce une fois vivant."""
    boite.tour()
    faux.attendre(0)
    horloge.secondes += 2
    boite.tour()


def test_le_blocage_de_12_18_20_s_ecrit_avec_sa_salle_et_se_capture(
    tmp_path: Path, suiveurs: list[SuiveurNoyau]
) -> None:
    boite, horloge, faux, capteur, reglages = _boite(
        tmp_path, [RPCS3], "2026-12-02T12:18:17+00:00", suiveurs
    )
    _demarrer(boite, horloge, faux)

    faux.ajouter(entrees("2026-12-02", "12:18:20"))
    faux.attendre(9)
    horloge.secondes += 2  # 12:18:21
    boite.tour()

    lignes = _lignes(reglages)
    assert [ligne["quoi"] for ligne in lignes if ligne["quoi"].startswith("noyau")] == [
        "noyau suivi"
    ]
    (episode,) = [ligne for ligne in lignes if ligne["quoi"] == "carte graphique"]
    assert episode["quand"] == "2026-12-02T13:18:20.488+01:00"
    assert episode["texte"] == (
        "la carte graphique s'est bloquée 2 s (délai du noyau) puis réinitialisée : "
        "rpcs3, salle 1, anneau gfx_0.0.0"
    )
    assert episode["processus"]["preuve"] == "pid et naissance"
    assert len(episode["lignes"]) == 9
    ((raison, salle, details),) = capteur.captures
    assert (raison, salle) == ("reset-gpu", 1)
    assert details["texte"] == episode["texte"]
    releves = [ligne for ligne in lignes if ligne["quoi"] == "relevé"]
    assert all(ligne["noyau_suivi"] for ligne in releves)


def test_deux_blocages_a_cinq_secondes_s_ecrivent_et_le_second_tombe_dans_la_capture(
    tmp_path: Path, suiveurs: list[SuiveurNoyau]
) -> None:
    """13:42:38 puis 13:42:43: deux épisodes écrits, une capture, et le second
    dit pourquoi il n'a pas la sienne."""
    boite, horloge, faux, capteur, reglages = _boite(
        tmp_path, [RPCS3_13H], "2026-12-02T13:42:34+00:00", suiveurs
    )
    _demarrer(boite, horloge, faux)
    for heure in ("13:42:38", "13:42:43"):
        faux.ajouter(entrees("2026-12-02", heure))
    faux.attendre(18)
    horloge.secondes = 10.0  # 13:42:44
    boite.tour()

    lignes = _lignes(reglages)
    episodes = [ligne for ligne in lignes if ligne["quoi"] == "carte graphique"]
    assert [ligne["quand"][11:19] for ligne in episodes] == ["14:42:38", "14:42:43"]
    assert [salle for _, salle, _ in capteur.captures] == [1]
    (sautee,) = [ligne for ligne in lignes if ligne["quoi"] == "capture sautée"]
    assert sautee["raison"] == "reset-gpu"
    assert sautee["pourquoi"] == "pause après la capture de 14:42:44"
    assert sautee["details"]["noyau_quand"].startswith("2026-12-02T13:42:43")


def _chute(reglages: Settings, horloge: Horloge) -> None:
    """Trois mesures à 40 images par seconde de la salle 1: une chute de cadence."""
    journal = reglages.journal_dir / f"{horloge.murale().date().isoformat()}.jsonl"
    with journal.open("a", encoding="utf-8") as fichier:
        for recul in (20, 10, 0):
            ligne = {
                "quand": (horloge.murale() - timedelta(seconds=recul)).isoformat(),
                "quoi": "mesures",
                "visite": "a",
                "vu": {"jeuHz": 40},
                "salle": {"jeu": "Naruto", "numéro": 1, "console": "ps3"},
            }
            fichier.write(json.dumps(ligne, ensure_ascii=False) + "\n")


def test_un_blocage_pendant_la_pause_d_une_chute_a_sa_capture(
    tmp_path: Path, suiveurs: list[SuiveurNoyau]
) -> None:
    """La chute de 12:17:40 fait taire les chutes de la salle cinq minutes; le
    blocage de 12:18:20 est capturé quand même."""
    boite, horloge, faux, capteur, reglages = _boite(
        tmp_path, [RPCS3], "2026-12-02T12:17:36+00:00", suiveurs
    )
    _demarrer(boite, horloge, faux)  # 12:17:38
    horloge.secondes = 4.0  # 12:17:40
    _chute(reglages, horloge)
    boite.tour()
    assert [raison for raison, _, _ in capteur.captures] == ["chute"]

    faux.ajouter(entrees("2026-12-02", "12:18:20"))
    faux.attendre(9)
    horloge.secondes = 46.0  # 12:18:22, sous la pause de la chute
    boite.tour()
    assert [raison for raison, _, _ in capteur.captures] == ["chute", "reset-gpu"]


def test_une_chute_pendant_la_pause_d_un_blocage_a_sa_capture(
    tmp_path: Path, suiveurs: list[SuiveurNoyau]
) -> None:
    """L'inverse: le blocage de 12:18:20 est capturé à 12:18:21, la chute de la
    même salle vingt secondes plus tard l'est aussi."""
    boite, horloge, faux, capteur, reglages = _boite(
        tmp_path, [RPCS3], "2026-12-02T12:18:17+00:00", suiveurs
    )
    _demarrer(boite, horloge, faux)
    faux.ajouter(entrees("2026-12-02", "12:18:20"))
    faux.attendre(9)
    horloge.secondes = 4.0  # 12:18:21
    boite.tour()
    assert [raison for raison, _, _ in capteur.captures] == ["reset-gpu"]

    horloge.secondes = 24.0  # 12:18:41
    _chute(reglages, horloge)
    boite.tour()
    assert [raison for raison, _, _ in capteur.captures] == ["reset-gpu", "chute"]


def test_un_blocage_pendant_une_capture_de_chute_attend_puis_part(
    tmp_path: Path, suiveurs: list[SuiveurNoyau]
) -> None:
    executeur = Executeur(bloque=True)
    boite, horloge, faux, capteur, reglages = _boite(
        tmp_path, [RPCS3], "2026-12-02T12:18:14+00:00", suiveurs, executeur=executeur
    )
    _demarrer(boite, horloge, faux)
    horloge.secondes = 4.0
    _chute(reglages, horloge)
    boite.tour()  # la chute part, et sa capture reste en cours
    faux.ajouter(entrees("2026-12-02", "12:18:20"))
    faux.attendre(9)
    horloge.secondes = 8.0  # 12:18:22
    boite.tour()

    differees = [ligne for ligne in _lignes(reglages) if ligne["quoi"] == "capture différée"]
    assert [ligne["raison"] for ligne in differees] == ["reset-gpu"]
    assert capteur.captures == []
    executeur.liberer()
    horloge.secondes = 10.0
    boite.tour()
    # La chute n'a jamais tourné (l'exécuteur la tenait); le blocage, si.
    assert [raison for raison, _, _ in capteur.captures] == ["reset-gpu"]
    demandees = [ligne["raison"] for ligne in _lignes(reglages) if ligne["quoi"] == "capture"]
    assert demandees == ["chute", "reset-gpu"]


def test_un_ffmpeg_hors_salle_est_nomme_et_capture_avec_toutes_les_salles(
    tmp_path: Path, suiveurs: list[SuiveurNoyau]
) -> None:
    """17:31:22: comp_1.2.0 (ffmpeg de Jellyfin), gfx_0.0.0 (rpcs3), comp_1.3.1
    (ffmpeg). Une capture hors salle, une de la salle 1; le troisième, hors salle
    encore, se tait sous la pause du premier."""
    voisins = {"jellyfin_ffmpeg": [{"pid": 2472970}, {"pid": 2473086}], "kfd": []}
    boite, horloge, faux, capteur, reglages = _boite(
        tmp_path, [RPCS3_17H], "2026-12-02T17:31:18+00:00", suiveurs, voisins=voisins
    )
    _demarrer(boite, horloge, faux)
    faux.ajouter(entrees("2026-12-02", "17:31:22"))
    faux.attendre(27)
    horloge.secondes = 6.0
    boite.tour()

    textes = [ligne["texte"] for ligne in _lignes(reglages) if ligne["quoi"] == "carte graphique"]
    assert textes == [
        "la carte graphique s'est bloquée 2 s (délai du noyau) puis réinitialisée : "
        "ffmpeg (hors salle, Jellyfin), anneau comp_1.2.0",
        "la carte graphique s'est bloquée 2 s (délai du noyau) puis réinitialisée : "
        "rpcs3, salle 1, anneau gfx_0.0.0",
        "la carte graphique s'est bloquée 2 s (délai du noyau) puis réinitialisée : "
        "ffmpeg (hors salle, Jellyfin), anneau comp_1.3.1",
    ]
    assert [salle for _, salle, _ in capteur.captures] == [None, 1]


def test_sans_partie_un_blocage_s_ecrit_sans_capture_et_le_dit(
    tmp_path: Path, suiveurs: list[SuiveurNoyau]
) -> None:
    boite, horloge, faux, capteur, reglages = _boite(
        tmp_path, [], "2026-12-02T17:31:18+00:00", suiveurs
    )
    _demarrer(boite, horloge, faux)
    faux.ajouter(entrees("2026-12-02", "17:31:22")[:9])
    faux.attendre(9)
    horloge.secondes = 6.0
    boite.tour()

    lignes = _lignes(reglages)
    assert [ligne["quoi"] for ligne in lignes if ligne["quoi"] != "relevé"] == [
        "noyau suivi",
        "carte graphique",
        "capture impossible",
    ]
    assert lignes[-1]["pourquoi"] == "aucune partie mesurée"
    assert capteur.captures == []


def test_une_capture_impossible_ne_fait_pas_taire_le_blocage_suivant(
    tmp_path: Path, suiveurs: list[SuiveurNoyau]
) -> None:
    """17:31:22, hors salle: le premier blocage de ffmpeg tombe sans partie, sa
    capture est impossible; une partie démarre, et le blocage suivant, hors salle
    lui aussi, a la sienne. Une pause partie d'un échec l'aurait fait taire."""
    releveur_vide: list[dict[str, Any]] = []
    boite, horloge, faux, capteur, reglages = _boite(
        tmp_path, releveur_vide, "2026-12-02T17:31:18+00:00", suiveurs
    )
    _demarrer(boite, horloge, faux)
    rafale = entrees("2026-12-02", "17:31:22")
    premier, troisieme = rafale[:9], rafale[18:]
    faux.ajouter(premier)
    faux.attendre(9)
    horloge.secondes = 6.0
    boite.tour()
    releveur_vide.append(RPCS3_17H)  # la partie démarre: le même objet que le relevé rend
    faux.ajouter(troisieme)
    faux.attendre(18)
    horloge.secondes = 8.0
    boite.tour()

    lignes = _lignes(reglages)
    assert [ligne["quoi"] for ligne in lignes if ligne["quoi"].startswith("capture")] == [
        "capture impossible",
        "capture",
    ]
    assert [salle for _, salle, _ in capteur.captures] == [None]


def test_un_pid_repris_n_est_pas_la_salle(tmp_path: Path, suiveurs: list[SuiveurNoyau]) -> None:
    """Le jumeau de l'identité: le moteur de la salle porte le pid du blocage, mais
    il est né après lui. Le blocage est hors salle, sous le nom du noyau."""
    ne_apres = {**RPCS3, "naissance_s": 1305400.0}
    boite, horloge, faux, capteur, reglages = _boite(
        tmp_path, [ne_apres], "2026-12-02T12:18:17+00:00", suiveurs
    )
    _demarrer(boite, horloge, faux)
    faux.ajouter(entrees("2026-12-02", "12:18:20"))
    faux.attendre(9)
    horloge.secondes += 2
    boite.tour()

    (episode,) = [ligne for ligne in _lignes(reglages) if ligne["quoi"] == "carte graphique"]
    assert episode["processus"]["hors_salle"] is True
    assert "rpcs3 (hors salle), anneau gfx_0.0.0" in episode["texte"]
    assert [salle for _, salle, _ in capteur.captures] == [None]


def test_un_suiveur_mort_se_lit_dans_les_releves(
    tmp_path: Path, suiveurs: list[SuiveurNoyau]
) -> None:
    boite, horloge, faux, _, reglages = _boite(
        tmp_path, [RPCS3], "2026-12-02T12:18:16+00:00", suiveurs
    )
    _demarrer(boite, horloge, faux)

    faux.tuer()
    fin = time.monotonic() + 10
    while time.monotonic() < fin and not any(
        ligne["quoi"] == "noyau perdu" for ligne in _lignes(reglages)
    ):
        time.sleep(0.01)
        horloge.secondes += 0.01
        boite.tour()

    lignes = _lignes(reglages)
    (perdu,) = [ligne for ligne in lignes if ligne["quoi"] == "noyau perdu"]
    assert perdu["code"] == -signal.SIGKILL
    dernier = [ligne for ligne in lignes if ligne["quoi"] == "relevé"][-1]
    assert dernier["noyau_suivi"] is False
    assert "noyau_ms" not in dernier.get("boite_noire", {})


# -- la vraie boucle sur une fausse machine ------------------------------------------


def _en_journal_court(brute: str) -> str:
    """Une entrée comme `journalctl -k -o short-iso-precise` l'écrit."""
    entree = json.loads(brute)
    reel = int(entree["__REALTIME_TIMESTAMP"])
    quand = datetime.fromtimestamp(reel // 1_000_000, tz=_zone("UTC")).replace(
        microsecond=reel % 1_000_000
    )
    return f"{quand.isoformat(timespec='microseconds')} lgf kernel: {entree['MESSAGE']}\n"


def test_la_vraie_boucle_nomme_la_salle_par_le_vrai_releve_et_capture_les_lignes(
    tmp_path: Path, suiveurs: list[SuiveurNoyau]
) -> None:
    """Le vrai relevé lit un rpcs3 au pid du 2 décembre dans un faux `/proc`, né
    à 1 301 000 s (130 100 000 tics), dans le conteneur de la salle 1; le vrai
    capteur garde les lignes du noyau de la carte, et aucune autre."""
    machine = Machine(tmp_path / "machine")
    p = machine.r.proc
    # Le Ryujinx de la fausse machine n'est plus un moteur: un seul jeu, celui du blocage.
    _ecrire(p / "4242" / "comm", "bash\n")
    _ecrire(p / "1941091" / "comm", "rpcs3\n")
    _ecrire(p / "1941091" / "cgroup", f"0::/system.slice/docker-{'c0' * 32}.scope\n")
    _ecrire(p / "1941091" / "task" / "1941225" / "status", "")

    def avancer(pas: int) -> None:
        machine.avancer(pas)
        _ecrire(p / "1941091" / "stat", _stat(1941091, "rpcs3", 150 * pas, naissance=130_100_000))
        _ecrire(
            p / "1941091" / "task" / "1941225" / "stat",
            _stat(1941225, "rsx::thread", 60 * pas, 3),
        )

    avancer(0)
    reglages = Settings(journal_dir=tmp_path / "sessions", boite_noire_dir=tmp_path / "bn")
    reglages.journal_dir.mkdir(parents=True)
    horloge = Horloge(datetime.fromisoformat("2026-12-02T12:18:17+00:00").astimezone(PARIS))
    faux = Journalctl(tmp_path / "faux")
    noyau = "".join(
        _en_journal_court(brute)
        for brute in entrees("2026-12-02", "12:18:20") + entrees("sans_episode")
    )

    class LanceurDuNoyau(FauxLanceur):
        def __call__(self, argv: Any, sortie: Path, delai: float) -> int:
            if list(argv[:2]) == ["journalctl", "-k"]:
                sortie.write_text(noyau)
                return 0
            return super().__call__(argv, sortie, delai)

    boite = BoiteNoire(
        reglages,
        Releveur(machine.r, horloge=horloge.monotone, soi=SOI, tics_par_seconde=100),
        Capteur(reglages.boite_noire_dir / "captures", machine.r, lanceur=LanceurDuNoyau()),
        Journal(reglages.boite_noire_dir / "releves", 7, "Europe/Paris"),
        Suiveur(reglages.journal_dir, PARIS),
        Declencheur(),
        Executeur(),
        horloge=horloge.monotone,
        murale=horloge.murale,
        noyau=_suiveur(tmp_path, horloge, faux, suiveurs),
    )
    boite.tour()
    faux.attendre(0)
    horloge.secondes += 2
    avancer(1)
    boite.tour()
    faux.ajouter(entrees("2026-12-02", "12:18:20"))
    faux.attendre(9)
    horloge.secondes += 2  # 12:18:21
    avancer(2)
    boite.tour()

    lignes = _lignes(reglages)
    (moteur,) = [ligne for ligne in lignes if ligne["quoi"] == "relevé"][-1]["moteurs"]
    assert (moteur["pid"], moteur["moteur"], moteur["salle"]) == (1941091, "ps3", 1)
    assert moteur["naissance_s"] == 1301000.0
    (episode,) = [ligne for ligne in lignes if ligne["quoi"] == "carte graphique"]
    assert episode["processus"]["salle"] == 1
    assert episode["processus"]["preuve"] == "pid et naissance"
    (dossier,) = (reglages.boite_noire_dir / "captures").iterdir()
    assert dossier.name == "2026-12-02T13-18-21-salle1-reset-gpu"
    meta = json.loads((dossier / "capture.json").read_text())
    assert meta["raison"] == "reset-gpu"
    assert meta["moteur"]["pid"] == 1941091
    assert meta["details"]["texte"] == episode["texte"]
    gardees = (dossier / "noyau.log").read_text().splitlines()
    assert len(gardees) == 9 + 4
    assert not any("CacheFiles" in ligne or "nx2probe" in ligne for ligne in gardees)


def test_le_service_suit_le_noyau_par_defaut_et_le_reglage_l_eteint(tmp_path: Path) -> None:
    """Le câblage de `main`: le suiveur écrit son erreur chez la boîte noire, seul
    dossier où le service peut écrire (`ReadWritePaths`)."""
    allume = noyau_depuis(Settings(boite_noire_dir=tmp_path / "bn"))
    eteint = noyau_depuis(Settings(boite_noire_dir=tmp_path / "bn", boite_noire_noyau=False))

    assert isinstance(allume, SuiveurNoyau)
    assert allume._erreurs == tmp_path / "bn" / "noyau-suivi.log"
    assert allume._programme == "journalctl"
    assert eteint is None
