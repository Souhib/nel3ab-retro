"""La boucle: faux relevé et faux capteur, mais vrais journal et déclencheur."""

import json
from collections.abc import Callable
from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from nel3ab_control.boite_noire.declencheur import Chute, Declencheur, Suiveur
from nel3ab_control.boite_noire.service import BoiteNoire, attendre, declencheur_depuis
from nel3ab_control.journal import Journal
from nel3ab_control.settings import Settings

PARIS = timezone(timedelta(hours=2))
DEBUT = datetime(2026, 9, 14, 0, 30, 0, tzinfo=PARIS)

RYUJINX = {
    "pid": 4242,
    "moteur": "switch",
    "salle": 1,
    "fils": [{"nom": "GUI.RenderLoop", "tid": 4250, "cpu_pct": 93.0}],
}


class FauxReleveur:
    def __init__(self, moteurs: list[dict[str, Any]]) -> None:
        self.moteurs = moteurs
        self.allocateur: list[bool] = []

    def moteur_en_cours(self) -> bool:
        return bool(self.moteurs)

    def prendre(self, avec_allocateur: bool = True) -> dict[str, Any]:
        self.allocateur.append(avec_allocateur)
        return {"moteurs": self.moteurs, "gpu": {"horloge": "700Mhz"}}


class FauxCapteur:
    def __init__(self) -> None:
        self.captures: list[tuple[str, int | None, dict[str, Any]]] = []
        #: Ce que la capture a reçu comme vidage du tampon roulant, capture par
        #: capture: `None` quand il n'y en a pas.
        self.avants: list[Any] = []

    def capturer(
        self,
        raison: str,
        moteur: dict[str, Any],
        quand: datetime,
        details: dict[str, Any],
        avant: Any = None,
    ) -> None:
        self.captures.append((raison, moteur.get("salle"), details))
        self.avants.append(avant)


class Executeur:
    """Exécute tout de suite, ou garde la capture « en cours » quand on le demande."""

    def __init__(self, bloque: bool = False) -> None:
        self.bloque = bloque
        self.futurs: list[Future[Any]] = []

    def submit(self, fonction: Callable[..., Any], *args: Any) -> Future[Any]:
        futur: Future[Any] = Future()
        if not self.bloque:
            futur.set_result(fonction(*args))
        self.futurs.append(futur)
        return futur

    def liberer(self) -> None:
        self.bloque = False
        for futur in self.futurs:
            if not futur.done():
                futur.set_result(None)


class Temps:
    def __init__(self) -> None:
        self.secondes = 0.0

    def monotone(self) -> float:
        return self.secondes

    def murale(self) -> datetime:
        return DEBUT + timedelta(seconds=self.secondes)


def _boite(
    tmp_path: Path,
    releveur: FauxReleveur,
    capteur: FauxCapteur,
    executeur: Executeur | None = None,
    roulant: Any = None,
) -> tuple[BoiteNoire, Temps, Settings]:
    reglages = Settings(
        journal_dir=tmp_path / "sessions",
        boite_noire_dir=tmp_path / "boite-noire",
        boite_noire_periode_profil_s=600,
        boite_noire_allocateur_s=60,
    )
    reglages.journal_dir.mkdir(parents=True)
    temps = Temps()
    boite = BoiteNoire(
        reglages,
        releveur,
        capteur,
        Journal(reglages.boite_noire_dir / "releves", 7, "Europe/Paris"),
        Suiveur(reglages.journal_dir, PARIS),
        Declencheur(),
        executeur or Executeur(),
        horloge=temps.monotone,
        murale=temps.murale,
        roulant=roulant,
    )
    return boite, temps, reglages


def _lignes(reglages: Settings) -> list[dict[str, Any]]:
    return [
        json.loads(ligne)
        for fichier in sorted((reglages.boite_noire_dir / "releves").glob("*.jsonl"))
        for ligne in fichier.read_text(encoding="utf-8").splitlines()
    ]


def _mesure(temps: Temps, cadence: float, visite: str = "a", gel_ms: float | None = None) -> str:
    ligne = {
        "quand": temps.murale().isoformat(),
        "quoi": "mesures",
        "visite": visite,
        "banc": False,
        "vu": {"jeuHz": cadence, **({"arrivées": [16, 20, gel_ms]} if gel_ms is not None else {})},
        "salle": {"jeu": "Mario Tennis Aces", "numéro": 1},
    }
    return json.dumps(ligne, ensure_ascii=False) + "\n"


def test_chaque_tour_ecrit_un_releve_a_l_heure_des_joueurs(tmp_path: Path) -> None:
    boite, _, reglages = _boite(tmp_path, FauxReleveur([]), FauxCapteur())

    boite.tour()

    (ligne,) = _lignes(reglages)
    assert ligne["quoi"] == "relevé"
    assert ligne["quand"].startswith("2026-09-14T00:30:00")
    assert ligne["gpu"] == {"horloge": "700Mhz"}


def test_le_pas_suit_la_partie(tmp_path: Path) -> None:
    au_repos, _, reglages = _boite(tmp_path / "a", FauxReleveur([]), FauxCapteur())
    en_partie, _, _ = _boite(tmp_path / "b", FauxReleveur([RYUJINX]), FauxCapteur())

    assert au_repos.tour() == reglages.boite_noire_pas_repos_s
    assert en_partie.tour() == reglages.boite_noire_pas_partie_s


def test_l_allocateur_n_est_lu_qu_une_fois_par_minute(tmp_path: Path) -> None:
    releveur = FauxReleveur([])
    boite, temps, _ = _boite(tmp_path, releveur, FauxCapteur())

    for seconde in (0, 2, 58, 60, 62):
        temps.secondes = seconde
        boite.tour()

    assert releveur.allocateur == [True, False, False, True, False]


def test_une_chute_des_pages_declenche_une_capture_de_sa_salle(tmp_path: Path) -> None:
    capteur = FauxCapteur()
    autre_salle = {**RYUJINX, "pid": 1, "salle": 2}
    boite, temps, reglages = _boite(tmp_path, FauxReleveur([autre_salle, RYUJINX]), capteur)
    boite.tour()  # le suiveur part de la fin du journal, et la capture périodique part
    capteur.captures.clear()

    journal = reglages.journal_dir / "2026-09-14.jsonl"
    for seconde in (10, 20, 30):
        temps.secondes = seconde
        with journal.open("a", encoding="utf-8") as ouvert:
            ouvert.write(_mesure(temps, 40))
    temps.secondes = 32
    boite.tour()

    assert capteur.captures == [
        (
            "chute",
            1,
            {
                "salle": 1,
                "mediane": 40.0,
                "mesures": 3,
                "pages": 1,
                "jeu": "Mario Tennis Aces",
                "cause": "cadence",
                "gel_ms": None,
                "portee": "salle",
                "page": None,
            },
        )
    ]
    assert "capture" in [ligne["quoi"] for ligne in _lignes(reglages)]


def test_une_capture_periodique_toutes_les_dix_minutes_de_partie(tmp_path: Path) -> None:
    capteur = FauxCapteur()
    boite, temps, _ = _boite(tmp_path, FauxReleveur([RYUJINX]), capteur)

    for seconde in (0, 300, 599, 600, 900, 1199, 1200):
        temps.secondes = seconde
        boite.tour()

    assert [raison for raison, _, _ in capteur.captures] == ["periodique", "periodique"]


def test_pas_de_capture_periodique_sans_partie(tmp_path: Path) -> None:
    capteur = FauxCapteur()
    boite, temps, _ = _boite(tmp_path, FauxReleveur([]), capteur)

    for seconde in (0, 700, 1400):
        temps.secondes = seconde
        boite.tour()

    assert capteur.captures == []


def test_un_moteur_sans_fils_mesures_ne_consomme_pas_la_capture_periodique(tmp_path: Path) -> None:
    """Le premier relevé d'une partie n'a pas encore d'écarts: la capture attend le suivant."""
    capteur = FauxCapteur()
    releveur = FauxReleveur([{**RYUJINX, "fils": []}])
    boite, temps, _ = _boite(tmp_path, releveur, capteur)

    temps.secondes = 600
    boite.tour()
    releveur.moteurs = [RYUJINX]
    temps.secondes = 602
    boite.tour()

    assert [raison for raison, _, _ in capteur.captures] == ["periodique"]


def test_une_capture_demandee_pendant_une_autre_est_sautee_et_notee(tmp_path: Path) -> None:
    capteur = FauxCapteur()
    boite, temps, reglages = _boite(
        tmp_path, FauxReleveur([RYUJINX]), capteur, Executeur(bloque=True)
    )

    temps.secondes = 600
    boite.tour()  # périodique, qui reste « en cours »
    temps.secondes = 1300
    boite.tour()  # la suivante arrive pendant la première

    quoi = [ligne["quoi"] for ligne in _lignes(reglages)]
    assert quoi.count("capture") == 1
    assert "capture sautée" in quoi


def test_une_chute_sans_moteur_de_la_salle_est_notee_sans_capture(tmp_path: Path) -> None:
    capteur = FauxCapteur()
    boite, temps, reglages = _boite(tmp_path, FauxReleveur([]), capteur)
    boite.tour()

    journal = reglages.journal_dir / "2026-09-14.jsonl"
    for seconde in (10, 20, 30):
        temps.secondes = seconde
        with journal.open("a", encoding="utf-8") as ouvert:
            ouvert.write(_mesure(temps, 40))
    boite.tour()

    assert capteur.captures == []
    assert "capture impossible" in [ligne["quoi"] for ligne in _lignes(reglages)]


def test_pas_de_capture_periodique_au_demarrage_du_service(tmp_path: Path) -> None:
    """Le défaut du premier banc: chaque redémarrage prenait une capture tout de suite."""
    capteur = FauxCapteur()
    boite, temps, _ = _boite(tmp_path, FauxReleveur([RYUJINX]), capteur)

    for seconde in (0, 2, 599):
        temps.secondes = seconde
        boite.tour()

    assert capteur.captures == []


def test_l_allocateur_n_est_jamais_lu_pendant_une_partie(tmp_path: Path) -> None:
    """Chaque lecture coupait l'image cent millisecondes sur Mario Tennis."""
    releveur = FauxReleveur([RYUJINX])
    boite, temps, _ = _boite(tmp_path, releveur, FauxCapteur())

    for seconde in (0, 60, 120):
        temps.secondes = seconde
        boite.tour()
    releveur.moteurs = []
    temps.secondes = 180
    boite.tour()

    assert releveur.allocateur == [False, False, False, True]


def test_le_reglage_permet_de_lire_l_allocateur_pendant_une_partie(tmp_path: Path) -> None:
    """Le jumeau: le défaut se lève sur demande, pour une enquête qui accepte les trous."""
    releveur = FauxReleveur([RYUJINX])
    boite, temps, reglages = _boite(tmp_path, releveur, FauxCapteur())
    reglages.boite_noire_debugfs_en_partie = True

    for seconde in (0, 60):
        temps.secondes = seconde
        boite.tour()

    assert releveur.allocateur == [True, True]


def _ecrire_chute(reglages: Settings, temps: Temps, debut: int) -> None:
    journal = reglages.journal_dir / "2026-09-14.jsonl"
    for decalage in (0, 10, 20):
        temps.secondes = debut + decalage
        with journal.open("a", encoding="utf-8") as ouvert:
            ouvert.write(_mesure(temps, 40))


def test_une_chute_pendant_une_capture_attend_et_part_ensuite(tmp_path: Path) -> None:
    """Le second défaut du premier banc: la chute simulée avait été sautée."""
    capteur = FauxCapteur()
    executeur = Executeur(bloque=True)
    boite, temps, reglages = _boite(tmp_path, FauxReleveur([RYUJINX]), capteur, executeur)
    temps.secondes = 600
    boite.tour()  # capture périodique, qui reste en cours

    _ecrire_chute(reglages, temps, 610)
    temps.secondes = 632
    boite.tour()
    assert capteur.captures == []
    assert "capture différée" in [ligne["quoi"] for ligne in _lignes(reglages)]

    executeur.liberer()
    temps.secondes = 640
    boite.tour()
    assert [(raison, salle) for raison, salle, _ in capteur.captures] == [("chute", 1)]


def test_une_chute_qui_attend_trop_longtemps_est_abandonnee(tmp_path: Path) -> None:
    capteur = FauxCapteur()
    executeur = Executeur(bloque=True)
    boite, temps, reglages = _boite(tmp_path, FauxReleveur([RYUJINX]), capteur, executeur)
    temps.secondes = 600
    boite.tour()
    _ecrire_chute(reglages, temps, 610)
    temps.secondes = 632
    boite.tour()

    executeur.liberer()
    temps.secondes = 700
    boite.tour()

    assert capteur.captures == []
    assert "capture abandonnée" in [ligne["quoi"] for ligne in _lignes(reglages)]


def test_une_chute_au_premier_releve_d_une_partie_attend_ses_fils(tmp_path: Path) -> None:
    """Le 21 novembre 2026: la chute tombée sur ce relevé était perdue, et taisait le
    déclencheur cinq minutes pendant que l'image de Sonic restait figée."""
    capteur = FauxCapteur()
    releveur = FauxReleveur([{**RYUJINX, "fils": []}])
    boite, temps, reglages = _boite(tmp_path, releveur, capteur)
    boite.tour()
    _ecrire_chute(reglages, temps, 10)
    temps.secondes = 32
    boite.tour()
    assert capteur.captures == []
    differees = [ligne for ligne in _lignes(reglages) if ligne["quoi"] == "capture différée"]
    assert [ligne["pourquoi"] for ligne in differees] == ["moteur pas encore mesuré"]
    assert "capture impossible" not in [ligne["quoi"] for ligne in _lignes(reglages)]

    releveur.moteurs = [RYUJINX]
    temps.secondes = 34
    boite.tour()
    assert [(raison, salle) for raison, salle, _ in capteur.captures] == [("chute", 1)]


def test_un_moteur_jamais_mesure_fait_abandonner_la_chute(tmp_path: Path) -> None:
    capteur = FauxCapteur()
    boite, temps, reglages = _boite(tmp_path, FauxReleveur([{**RYUJINX, "fils": []}]), capteur)
    boite.tour()
    _ecrire_chute(reglages, temps, 10)
    temps.secondes = 32
    boite.tour()
    temps.secondes = 100
    boite.tour()

    assert capteur.captures == []
    assert "capture abandonnée" in [ligne["quoi"] for ligne in _lignes(reglages)]


def test_un_moteur_d_une_autre_salle_ne_fait_pas_attendre_la_chute(tmp_path: Path) -> None:
    capteur = FauxCapteur()
    autre_salle = {**RYUJINX, "pid": 1, "salle": 2, "fils": []}
    boite, temps, reglages = _boite(tmp_path, FauxReleveur([autre_salle]), capteur)
    boite.tour()
    _ecrire_chute(reglages, temps, 10)
    temps.secondes = 32
    boite.tour()

    quoi = [ligne["quoi"] for ligne in _lignes(reglages)]
    assert "capture impossible" in quoi
    assert "capture différée" not in quoi


class FauxRoulant:
    """Le `perf` roulant, réduit à ce que le service lui demande."""

    def __init__(self) -> None:
        self.suivis: list[int | None] = []
        self.arrets = 0
        self.vidages: list[Path] = []

    def suivre(self, moteur: dict[str, Any]) -> None:
        self.suivis.append(moteur.get("pid"))

    def arreter(self) -> None:
        self.arrets += 1

    def vider(self, vers: Path) -> Path | None:
        self.vidages.append(vers)
        return vers / "avant.perf.data"


def test_le_roulant_suit_la_partie_et_s_arrete_au_repos(tmp_path: Path) -> None:
    """Une machine au repos n'a rien à profiler, et un `perf` oublié écrit un jour."""
    roulant = FauxRoulant()
    boite, _, _ = _boite(tmp_path, FauxReleveur([RYUJINX]), FauxCapteur(), roulant=roulant)
    boite.tour()
    assert roulant.suivis == [RYUJINX["pid"]]

    vide, _, _ = _boite(tmp_path / "vide", FauxReleveur([]), FauxCapteur(), roulant=roulant)
    vide.tour()

    assert roulant.arrets >= 1


def test_une_chute_emporte_le_tampon_et_pas_une_capture_periodique(tmp_path: Path) -> None:
    """Le profil d'AVANT n'a de sens que pour un gel: les secondes qui précèdent une
    capture périodique décrivent une machine qui va bien."""
    roulant = FauxRoulant()
    capteur = FauxCapteur()
    boite, temps, reglages = _boite(tmp_path, FauxReleveur([RYUJINX]), capteur, roulant=roulant)
    boite.tour()  # aucune capture: la périodique ne part pas au démarrage
    journal = reglages.journal_dir / "2026-09-14.jsonl"
    for seconde in (10, 20, 30):
        temps.secondes = seconde
        with journal.open("a", encoding="utf-8") as ouvert:
            ouvert.write(_mesure(temps, 40))
    temps.secondes = 32
    boite.tour()
    # Puis une périodique, une fois la période écoulée et la chute passée.
    temps.secondes = 700
    boite.tour()

    assert [capture[0] for capture in capteur.captures] == ["chute", "periodique"]
    assert capteur.avants[0] == roulant.vider
    assert capteur.avants[1] is None


def test_le_gel_d_une_seule_page_part_sans_le_tampon_de_l_emulateur(tmp_path: Path) -> None:
    """Le 22 septembre 2026 à 23:25, le profil de l'émulateur a été pris pour la
    liaison de Hyde. Les secondes qui précèdent un gel de page décrivent une salle
    qui allait bien."""
    roulant = FauxRoulant()
    capteur = FauxCapteur()
    boite, temps, reglages = _boite(tmp_path, FauxReleveur([RYUJINX]), capteur, roulant=roulant)
    boite.tour()
    journal = reglages.journal_dir / "2026-09-14.jsonl"
    temps.secondes = 10
    with journal.open("a", encoding="utf-8") as ouvert:
        ouvert.write(_mesure(temps, 60, visite="hyde", gel_ms=8954))
        ouvert.write(_mesure(temps, 60, visite="tomy", gel_ms=29))
    temps.secondes = 12
    boite.tour()

    ((raison, _, details),) = capteur.captures
    assert (raison, details["portee"], details["page"]) == ("chute", "page", "hyde")
    assert capteur.avants == [None]


def test_le_gel_de_deux_pages_emporte_le_tampon(tmp_path: Path) -> None:
    """Le jumeau: deux pages gelées ensemble, c'est la salle, et le tampon part."""
    roulant = FauxRoulant()
    capteur = FauxCapteur()
    boite, temps, reglages = _boite(tmp_path, FauxReleveur([RYUJINX]), capteur, roulant=roulant)
    boite.tour()
    journal = reglages.journal_dir / "2026-09-14.jsonl"
    temps.secondes = 10
    with journal.open("a", encoding="utf-8") as ouvert:
        ouvert.write(_mesure(temps, 60, visite="hyde", gel_ms=8954))
        ouvert.write(_mesure(temps, 60, visite="tomy", gel_ms=1210))
    temps.secondes = 12
    boite.tour()

    ((_, _, details),) = capteur.captures
    assert details["portee"] == "salle"
    assert capteur.avants == [roulant.vider]


# --- Le perf roulant ne suit pas le moteur Switch 2 ---------------------------
#
# Mesuré les 12 et 14 novembre 2026 sur Zelda (Lichii 65defb74): le perf roulant
# ajoute 2,5 à 3,0 % au coût du fil GPUBack, qui borne la cadence, et retire 1,0 à
# 1,3 image par seconde quand ce fil n'a plus de marge. Ce moteur change les droits
# d'accès de ses pages 408 à 437 fois par image, et le noyau prépare un événement
# pour `perf` à chaque fois.

LICHII = {
    "pid": 5151,
    "moteur": "switch2",
    "salle": 1,
    "fils": [{"nom": "GPUBack", "tid": 5160, "cpu_pct": 87.0}],
}


def test_le_roulant_ne_suit_pas_un_moteur_switch2(tmp_path: Path) -> None:
    roulant = FauxRoulant()
    boite, _, reglages = _boite(tmp_path, FauxReleveur([LICHII]), FauxCapteur(), roulant=roulant)
    assert "switch2" in reglages.boite_noire_roulant_sauf

    boite.tour()

    assert roulant.suivis == []
    # Arrêté, pas seulement ignoré: un perf lancé pour le jeu d'avant ne doit pas
    # rester accroché à un processus qui n'existe plus.
    assert roulant.arrets == 1


def test_le_roulant_suit_toujours_les_autres_moteurs(tmp_path: Path) -> None:
    """Le jumeau: l'exception porte sur un moteur, pas sur le perf roulant."""
    roulant = FauxRoulant()
    dolphin = {**LICHII, "pid": 6161, "moteur": "dolphin"}
    boite, _, _ = _boite(tmp_path, FauxReleveur([dolphin]), FauxCapteur(), roulant=roulant)

    boite.tour()

    assert roulant.suivis == [6161]
    assert roulant.arrets == 0


def test_a_deux_salles_le_roulant_suit_le_moteur_qui_n_est_pas_exclu(tmp_path: Path) -> None:
    """Zelda dans une salle ne doit pas priver de tampon le Dolphin de l'autre."""
    roulant = FauxRoulant()
    dolphin = {**LICHII, "pid": 6161, "moteur": "dolphin", "salle": 2}
    boite, _, _ = _boite(tmp_path, FauxReleveur([LICHII, dolphin]), FauxCapteur(), roulant=roulant)

    boite.tour()

    assert roulant.suivis == [6161]


def test_une_chute_sur_switch2_part_sans_tampon_d_avant(tmp_path: Path) -> None:
    """Sans perf roulant il n'y a pas de tampon: la capture ne doit pas en demander
    un, sinon elle attendrait deux secondes un vidage qui ne viendra pas."""
    roulant = FauxRoulant()
    capteur = FauxCapteur()
    boite, temps, reglages = _boite(tmp_path, FauxReleveur([LICHII]), capteur, roulant=roulant)
    boite.tour()
    journal = reglages.journal_dir / "2026-09-14.jsonl"
    for seconde in (10, 20, 30):
        temps.secondes = seconde
        with journal.open("a", encoding="utf-8") as ouvert:
            ouvert.write(_mesure(temps, 40))
    temps.secondes = 32
    boite.tour()

    assert [capture[0] for capture in capteur.captures] == ["chute"]
    assert capteur.avants == [None]


def test_le_declencheur_du_service_connait_le_plafond_de_zelda(tmp_path: Path) -> None:
    """Le câblage, pas la règle: les réglages par défaut portent la table, et
    c'est bien elle que le service donne au déclencheur."""
    reglages = Settings(journal_dir=tmp_path / "sessions", boite_noire_dir=tmp_path / "bn")
    zelda = "The Legend of Zelda: Ocarina of Time"
    assert reglages.boite_noire_plafonds[zelda] == 30.0

    def trois_mesures(jeu: str, cadence: float) -> list[Chute]:
        declencheur = declencheur_depuis(reglages)
        for seconde in (0, 10, 20):
            declencheur.lire(
                {
                    "quand": (DEBUT + timedelta(seconds=seconde)).isoformat(),
                    "quoi": "mesures",
                    "visite": "a",
                    "banc": False,
                    "vu": {"jeuHz": cadence},
                    "salle": {"jeu": jeu, "numéro": 1},
                }
            )
        return declencheur.evaluer(DEBUT + timedelta(seconds=21))

    assert trois_mesures(zelda, 30) == []
    assert [chute.mediane for chute in trois_mesures(zelda, 16)] == [16.0]
    assert [chute.mediane for chute in trois_mesures("Mario Tennis Aces", 30)] == [30.0]


def test_le_declencheur_du_service_connait_le_plafond_de_la_ps3(tmp_path: Path) -> None:
    """Le câblage du plafond par console: le réglage par défaut porte la PS3 à 30,
    et c'est lui que le service donne au déclencheur."""
    reglages = Settings(journal_dir=tmp_path / "sessions", boite_noire_dir=tmp_path / "bn")
    assert reglages.boite_noire_plafonds_console["ps3"] == 30.0

    def trois_mesures(console: str, cadence: float) -> list[Chute]:
        declencheur = declencheur_depuis(reglages)
        for seconde in (0, 10, 20):
            declencheur.lire(
                {
                    "quand": (DEBUT + timedelta(seconds=seconde)).isoformat(),
                    "quoi": "mesures",
                    "visite": "a",
                    "banc": False,
                    "vu": {"jeuHz": cadence},
                    "salle": {"jeu": "Un jeu", "console": console, "numéro": 1},
                }
            )
        return declencheur.evaluer(DEBUT + timedelta(seconds=21))

    assert trois_mesures("ps3", 30) == []
    assert [chute.mediane for chute in trois_mesures("ps3", 16)] == [16.0]
    assert [chute.mediane for chute in trois_mesures("x360", 30)] == [30.0]


def test_un_jeu_ps2_pal_a_cinquante_ne_chute_pas_et_sa_vraie_chute_est_prise(
    tmp_path: Path,
) -> None:
    """PCSX2 présente 50,00 images par seconde pour un jeu PAL: 9 297 images de Sway
    en 185,9 s pendant le combat de Budokai Tenkaichi 3 du 3 décembre 2026 (labo,
    essai a4). La règle de 50 est stricte, et une salle PS2 PAL vivrait sur le
    seuil: la page arrondit 1000 / l'écart médian entre images, et 20,3 ms y
    donnent déjà 49. Une fenêtre comme celle-là ouvrirait une capture et cinq
    minutes de silence, l'erreur du 11 novembre avec Zelda. Le plafond de la
    console, 50, met le seuil à 45 (la part de 0,9)."""
    reglages = Settings(journal_dir=tmp_path / "sessions", boite_noire_dir=tmp_path / "bn")

    def trois_mesures(console: str, cadences: tuple[float, float, float]) -> list[Chute]:
        declencheur = declencheur_depuis(reglages)
        for seconde, cadence in zip((0, 10, 20), cadences, strict=True):
            declencheur.lire(
                {
                    "quand": (DEBUT + timedelta(seconds=seconde)).isoformat(),
                    "quoi": "mesures",
                    "visite": "a",
                    "banc": False,
                    "vu": {"jeuHz": cadence},
                    "salle": {"jeu": "Budokai Tenkaichi 3", "console": console, "numéro": 1},
                }
            )
        return declencheur.evaluer(DEBUT + timedelta(seconds=21))

    # Un jeu PAL tenu, avec les 49 d'un arrondi: rien.
    assert trois_mesures("ps2", (50, 49, 49)) == []
    # Une vraie chute, à la façon des 41 à 47 images par seconde de la fenêtre
    # gâchée de a1 (images de Sway, pas d'une page): elle est prise.
    assert [chute.mediane for chute in trois_mesures("ps2", (47, 44, 41))] == [44.0]
    # Le seuil exact: 45 ne chute pas, 44 chute.
    assert trois_mesures("ps2", (45, 45, 45)) == []
    assert [chute.mediane for chute in trois_mesures("ps2", (44, 44, 44))] == [44.0]
    # Le jumeau: les mêmes 49 chutent pour une console sans plafond. Le plafond
    # est celui de la PS2, pas un seuil abaissé pour tous.
    assert [chute.mediane for chute in trois_mesures("x360", (50, 49, 49))] == [49.0]
    # Ce que coûte le plafond, écrit pour qu'il se voie: un jeu PS2 NTSC, à 59,94,
    # qui tombe à 47 n'est plus capturé, alors que la règle de 50 l'aurait pris.
    assert trois_mesures("ps2", (47, 47, 47)) == []
    # Le réglage lu après le comportement: sans lui, l'essai rougit sur la capture.
    assert reglages.boite_noire_plafonds_console.get("ps2") == 50.0


def test_le_plafond_par_console_ne_nomme_que_des_consoles_du_manifeste() -> None:
    from nel3ab_control.consoles import CONSOLES

    sauf = Settings.model_fields["boite_noire_plafonds_console"].default
    assert set(sauf) <= {one.code for one in CONSOLES.consoles}


class FauxArret:
    """Un `threading.Event` sur une horloge factice: attendre fait avancer le temps."""

    def __init__(self, temps: Temps, arret_a: float | None = None) -> None:
        self.temps = temps
        self.arret_a = arret_a
        self.attentes: list[float] = []

    def wait(self, timeout: float | None = None) -> bool:
        secondes = timeout or 0.0
        self.attentes.append(secondes)
        if self.arret_a is not None and self.temps.secondes + secondes >= self.arret_a:
            self.temps.secondes = self.arret_a
            return True
        self.temps.secondes += secondes
        return False


def test_au_repos_un_emulateur_qui_demarre_reveille_la_boite_avant_la_minute() -> None:
    """Le 21 novembre 2026, Sonic a été vu 36 puis 42 secondes après son lancement."""
    temps = Temps()
    arret = FauxArret(temps)
    demarre = iter([False, False, True])
    assert attendre(arret, 60, 2, lambda: next(demarre), temps.monotone) is False
    assert temps.secondes == 6


def test_au_repos_sans_emulateur_le_pas_entier_passe() -> None:
    temps = Temps()
    arret = FauxArret(temps)
    regards: list[float] = []

    def reveil() -> bool:
        regards.append(temps.secondes)
        return False

    assert attendre(arret, 60, 2, reveil, temps.monotone) is False
    assert temps.secondes == 60
    # Pas de regard à la fin du pas: le tour qui suit relève de toute façon.
    assert len(regards) == 29


def test_pendant_une_partie_la_veille_ne_regarde_jamais() -> None:
    temps = Temps()
    arret = FauxArret(temps)
    regards: list[float] = []
    assert attendre(arret, 2, 2, lambda: regards.append(1) or False, temps.monotone) is False
    assert regards == []
    assert arret.attentes == [2]


def test_l_arret_du_service_interrompt_la_veille() -> None:
    temps = Temps()
    arret = FauxArret(temps, arret_a=5)
    assert attendre(arret, 60, 2, lambda: False, temps.monotone) is True
