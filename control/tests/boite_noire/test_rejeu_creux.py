"""La partie de Smash du 6 décembre 2026, rejouée pour la règle du creux.

Les lignes sont les vraies (`echantillons/sessions_2026-12-06_smash.jsonl`, de
20:27 à 20:43:30 à l'heure des joueurs), sans identité: comptes, pseudos,
visites, sockets, appareils et noms de manettes sont remplacés.

Ce soir-là, à 20:40:57, les deux pages ont perdu des images pendant trente
secondes, avec un trou de 384 et de 389 ms à la même seconde. Sous les 500 ms
d'un gel, la boîte noire n'a rien pris, et le profil qui aurait dit ce que
faisait l'émulateur s'est perdu. À 20:42:48, la page 2 seule a figé 560 ms
pendant que la page 1 recevait tout: sa liaison, pas la salle.
"""

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from nel3ab_control.boite_noire.declencheur import Suiveur
from nel3ab_control.boite_noire.service import BoiteNoire, declencheur_depuis
from nel3ab_control.journal import Journal, _zone
from nel3ab_control.settings import Settings
from tests.boite_noire.test_rejeu_smash import CapteurDate
from tests.boite_noire.test_service import RYUJINX, Executeur, FauxReleveur

ECHANTILLON = Path(__file__).parent / "echantillons" / "sessions_2026-12-06_smash.jsonl"
PARIS = _zone("Europe/Paris")
DEBUT = datetime(2026, 12, 6, 20, 27, 0, tzinfo=PARIS)
FIN = datetime(2026, 12, 6, 20, 43, 40, tzinfo=PARIS)


def _rejouer(tmp_path: Path, **autres: Any) -> list[tuple[str, Any, Any, Any]]:
    reglages = Settings(
        journal_dir=tmp_path / "sessions", boite_noire_dir=tmp_path / "bn", **autres
    )
    reglages.journal_dir.mkdir(parents=True)
    lignes = [json.loads(brute) for brute in ECHANTILLON.read_text(encoding="utf-8").splitlines()]
    # La précondition: les deux pages ont bien écrit le trou de 20:41 à la même
    # seconde, et la page 2 seule celui de 20:42:48.
    trous = {
        (ligne["quand"][11:19], ligne["vu"]["manette"]["place"]): ligne["vu"]["écarts"]["pire"]
        for ligne in lignes
        if ligne["quoi"] == "mesures" and ligne["vu"].get("écarts")
    }
    assert (trous[("20:41:00", 1)], trous[("20:41:08", 2)]) == (384, 389)
    assert (trous[("20:42:48", 2)], trous[("20:42:50", 1)]) == (136, 54)

    horloge = {"t": DEBUT}
    capteur = CapteurDate()
    boite = BoiteNoire(
        reglages,
        FauxReleveur([RYUJINX]),
        capteur,
        Journal(reglages.boite_noire_dir / "releves", 7, "Europe/Paris"),
        Suiveur(reglages.journal_dir, PARIS),
        declencheur_depuis(reglages),
        Executeur(),
        horloge=lambda: (horloge["t"] - DEBUT).total_seconds(),
        murale=lambda: horloge["t"],
    )
    journal = reglages.journal_dir / "2026-12-06.jsonl"
    journal.write_text("", encoding="utf-8")
    restantes = list(lignes)
    while horloge["t"] <= FIN:
        with journal.open("a", encoding="utf-8") as ouvert:
            while restantes and datetime.fromisoformat(restantes[0]["quand"]) <= horloge["t"]:
                ouvert.write(json.dumps(restantes.pop(0), ensure_ascii=False) + "\n")
        boite.tour()
        horloge["t"] += timedelta(seconds=reglages.boite_noire_pas_partie_s)
    assert not restantes, "le rejeu s'est arrêté avant la fin de l'échantillon"
    return [
        (
            quand.astimezone(PARIS).strftime("%H:%M:%S"),
            details.get("cause"),
            details.get("portee"),
            details.get("gel_ms"),
        )
        for quand, raison, details in capteur.captures
        if raison == "chute"
    ]


def test_le_creux_de_20_41_vu_par_les_deux_pages_est_pris(tmp_path: Path) -> None:
    prises = _rejouer(tmp_path)

    # Rouge sur le déclencheur de `main` (6ca377d), qui ne prend de toute la
    # plage que le gel de page de 20:28:32 (819 ms, la page 1 dont l'onglet
    # passait en arrière-plan).
    assert prises == [
        ("20:28:20", "creux", "salle", 385.0),
        ("20:28:32", "gel", "page", 819.0),
        ("20:41:10", "creux", "salle", 389.0),
    ]
    # La page 2 seule à 20:42:48 (136 ms de pire écart, 560 ms sans image peinte)
    # n'est pas un creux de la salle: rien après 20:42.


def test_sans_la_regle_du_creux_la_soiree_est_celle_de_main(tmp_path: Path) -> None:
    """Le jumeau: le même soir avec un seuil de creux hors d'atteinte. Le creux de
    20:28:20 ne fait pas taire le gel de page qui suit: les deux listes le portent."""
    prises = _rejouer(tmp_path, boite_noire_seuil_creux_ms=10_000.0)

    assert prises == [("20:28:32", "gel", "page", 819.0)]
