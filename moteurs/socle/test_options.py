"""Les réglages que les adaptateurs PlayStation partagent: chemin du jeu, captures, MangoHud."""

import ast
import unittest
from pathlib import Path

from moteurs.socle import lancement
from moteurs.socle.lancement import DEPOT


class CheminDuJeu(unittest.TestCase):
    def test_le_chemin_suit_le_suffixe_que_serve_monte(self):
        for rom, attendu in (
            ("/roms/ps3/Naruto.iso", "/game/input.iso"),
            ("/roms/ps3/NARUTO.ISO", "/game/input.ISO"),
            ("/roms/ps4/CUSA20499", "/game/input"),
            # Un dossier dont le nom porte un point: Path y voit un suffixe, et serve
            # le monte avec lui. Le chemin et la mise à jour doivent le suivre.
            ("/roms/ps4/Cuphead.v1.04", "/game/input.04"),
        ):
            with self.subTest(rom=rom):
                self.assertEqual(lancement.jeu_dans_le_conteneur(Path(rom)), attendu)

    def test_serve_monte_le_jeu_par_la_meme_expression(self):
        """Le jumeau du lien: l'expression de montage de serve est celle du helper.

        serve doit rester égal à celui de switch-room.py (test_differentiel), il ne
        peut donc pas appeler le helper: on vérifie qu'il calcule la même chose.
        """
        arbre = ast.parse((DEPOT / "moteurs/socle/salle.py").read_text(encoding="utf-8"))
        montages = [
            ast.unparse(noeud)
            for noeud in ast.walk(arbre)
            if isinstance(noeud, ast.JoinedStr) and "/game/input" in ast.unparse(noeud)
        ]
        self.assertEqual(montages, ["f'{rom}:/game/input{rom.suffix}:ro'"])
        helper = ast.parse((DEPOT / "moteurs/socle/lancement.py").read_text(encoding="utf-8")).body
        (fonction,) = [
            n
            for n in helper
            if isinstance(n, ast.FunctionDef) and n.name == "jeu_dans_le_conteneur"
        ]
        (retour,) = [n for n in ast.walk(fonction) if isinstance(n, ast.Return)]
        self.assertEqual(ast.unparse(retour.value), "f'/game/input{rom.suffix}'")


class Captures(unittest.TestCase):
    def test_absentes_zero_ou_dans_les_bornes(self):
        self.assertEqual(lancement.captures_s({}), 0)
        for valeur in (0, 10, 30, 600):
            with self.subTest(valeur=valeur):
                self.assertEqual(lancement.captures_s({"captures_s": valeur}), valeur)

    def test_hors_bornes_ou_pas_un_entier_refusees(self):
        for valeur in (5, 9, 601, -1, 30.0, "30", True, None):
            with (
                self.subTest(valeur=valeur),
                self.assertRaisesRegex(ValueError, "captures_s"),
            ):
                lancement.captures_s({"captures_s": valeur})


class MangoHud(unittest.TestCase):
    def test_absent_ou_faux_ne_donne_rien_vrai_donne_le_seul_drapeau_du_lanceur(self):
        self.assertEqual(lancement.mangohud({}), [])
        self.assertEqual(lancement.mangohud({"mangohud": False}), [])
        self.assertEqual(lancement.mangohud({"mangohud": True}), ["-e", "NEL3AB_MANGOHUD=1"])

    def test_jamais_la_variable_de_mangohud_elle_meme(self):
        """MANGOHUD=1 seul a fait planter RPCS3 à environ 1 s (labo, essais j1 et j4):
        le lanceur passe par /usr/bin/mangohud, et l'environnement du conteneur ne
        porte que le drapeau de la salle."""
        for config in ({}, {"mangohud": True}):
            with self.subTest(config=config):
                plat = " ".join(lancement.mangohud(config))
                self.assertNotIn("MANGOHUD=", plat.replace("NEL3AB_MANGOHUD=", ""))
                self.assertNotIn("LD_PRELOAD", plat)

    def test_autre_chose_qu_un_booleen_est_refuse(self):
        for valeur in (1, "true", "oui", None):
            with self.subTest(valeur=valeur), self.assertRaisesRegex(ValueError, "mangohud"):
                lancement.mangohud({"mangohud": valeur})


if __name__ == "__main__":
    unittest.main()
