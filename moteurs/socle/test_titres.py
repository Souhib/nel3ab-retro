"""La forme du titre que chaque adaptateur accepte, tenue aux vecteurs partagés.

Le worker (`Console::valid_title`, disc.rs) et le salon (`titre_valide`) écrivent
chacun la forme d'un titre une fois, et leurs essais lisent
consoles/titres-vecteurs.json. L'adaptateur d'une salle externe en garde une
troisième copie, `TITRE`, qui refuse un titre avant toute commande: rien ne la
tenait aux mêmes exemples (moteurs/xenia/adaptateur.py:35, relu le 2 décembre
2026). Ce module est un essai: il lit le fichier partagé, ce qu'aucune salle ne
fait (règle 6 de l'ADR D22).
"""

import importlib
import json
import re
import unittest
from pathlib import Path

from moteurs.socle import consoles

VECTEURS = Path(__file__).resolve().parents[2] / "consoles/titres-vecteurs.json"


def vecteurs() -> list[dict]:
    return json.loads(VECTEURS.read_text(encoding="utf-8"))["vecteurs"]


def ecarts(code: str, motif: re.Pattern[str], exemples: list[dict]) -> list[str]:
    """Chaque exemple de cette console que `motif` juge autrement que le fichier."""
    trouves = []
    for exemple in exemples:
        if exemple["console"] != code:
            continue
        accepte = motif.fullmatch(exemple["titre"]) is not None
        if accepte != exemple["valide"]:
            trouves.append(f"{code}: {exemple['titre']!r} {'accepté' if accepte else 'refusé'}")
    return trouves


def adaptateurs() -> dict[str, re.Pattern[str]]:
    """Le `TITRE` de chaque console externe dont le moteur a son module."""
    trouves = {}
    for code, console in consoles.CONSOLES.items():
        try:
            module = importlib.import_module(f"moteurs.{console.engine}.adaptateur")
        except ModuleNotFoundError:
            continue
        trouves[code] = module.TITRE
    return trouves


class Titres(unittest.TestCase):
    def test_chaque_adaptateur_juge_chaque_exemple_comme_le_fichier_partage(self):
        exemples = vecteurs()
        motifs = adaptateurs()
        # Ryubing et Eden n'ont pas encore de module: leurs salles gardent leur script.
        self.assertEqual(sorted(motifs), ["ps2", "ps3", "ps4", "x360"])
        for code, motif in motifs.items():
            with self.subTest(console=code):
                self.assertGreaterEqual(sum(e["console"] == code for e in exemples), 9)
                self.assertEqual(ecarts(code, motif, exemples), [])

    def test_les_minuscules_que_le_worker_envoie_passent_chaque_adaptateur(self):
        """switch.rs et unlocked.rs écrivent le titre en minuscules: un exemple valide
        doit l'être aussi ainsi, sinon la salle refuserait un jeu que le worker liste."""
        motifs = adaptateurs()
        for exemple in vecteurs():
            if exemple["valide"] and exemple["console"] in motifs:
                with self.subTest(exemple=exemple["titre"]):
                    self.assertIsNotNone(
                        motifs[exemple["console"]].fullmatch(exemple["titre"].lower())
                    )

    def test_un_titre_elargi_dans_un_adaptateur_est_nomme(self):
        """Le jumeau: la forme de PCSX2 (« SLES-54945 ») acceptée en plus, et la PS4
        qui accepterait le dossier de sa mise à jour."""
        exemples = vecteurs()
        large_ps2 = re.compile(r"[A-Za-z]{4}[_-][0-9]{3}\.?[0-9]{2}")
        self.assertEqual(
            ecarts("ps2", large_ps2, exemples),
            ["ps2: 'SLES-54945' accepté", "ps2: 'SLES_54945' accepté"],
        )
        large_ps4 = re.compile(r"[A-Za-z]{4}[0-9]{5}(-UPDATE)?")
        self.assertEqual(ecarts("ps4", large_ps4, exemples), ["ps4: 'CUSA20499-UPDATE' accepté"])

    def test_un_titre_retreci_est_nomme(self):
        """L'autre jumeau: des majuscules seules refuseraient les exemples en minuscules."""
        exemples = vecteurs()
        etroit = re.compile(r"[A-Z]{4}[0-9]{5}")
        self.assertEqual(ecarts("ps3", etroit, exemples), ["ps3: 'bles01951' refusé"])


if __name__ == "__main__":
    unittest.main()
