"""La base de réglages par jeu de RPCS3: refaite depuis son original, et filtrée comme elle le dit.

Ce que ces essais ne prouvent pas: que RPCS3 applique ces réglages dans une
salle (le garde le lit dans son journal, spikes/playstation/rpcs3.sh), ni
qu'ils rendent un jeu meilleur.
"""

import hashlib
import json
import unittest

from moteurs.rpcs3 import adaptateur, reglages_par_jeu
from moteurs.rpcs3.reglages_par_jeu import filtrer

#: L'empreinte de l'original téléchargé le 4 décembre 2026 à 02:02:22 UTC.
#: Écrite ici ET dans la base: remplacer l'original et la base ensemble ne
#: passerait pas sans toucher cet essai.
EMPREINTE = "63c824e9e659df03150540e0106bf9234c4726446ae7d91f083b32bfb477b611"
#: L'entrée de Black Ops II (BLES01717), qui ne nomme aucune clé imposée.
BO2 = (
    "Core:\n  SPU Block Size: Safe\n"
    "Video:\n  Accurate ZCULL stats: false\n  Relaxed ZCULL Sync: false"
)


def base() -> dict:
    return json.loads(adaptateur.BASE.read_text(encoding="utf-8"))


class Origine(unittest.TestCase):
    def test_l_original_est_celui_du_telechargement(self):
        rangee = base()
        original = adaptateur.BASE.with_name(rangee["original"])
        self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(), EMPREINTE)
        self.assertEqual(rangee["original_sha256"], EMPREINTE)
        self.assertEqual(rangee["source"], "https://api.rpcs3.net/config/?api=v1")
        self.assertEqual(rangee["horodatage_utc"], "2026-11-30T15:53:44Z")
        self.assertEqual(rangee["telecharge_le"], "2026-12-04T02:02:22Z")

    def test_la_base_rangee_est_celle_que_rend_son_original(self):
        """Une entrée retouchée à la main, ou une règle changée sans refaire la base,
        se voit ici: la base se refait octet pour octet depuis l'original."""
        rangee = base()
        original = adaptateur.BASE.with_name(rangee["original"])
        refaite = reglages_par_jeu.construire(
            original.read_bytes(), original.name, rangee["telecharge_le"]
        )
        self.assertEqual(reglages_par_jeu.texte(refaite), adaptateur.BASE.read_text("utf-8"))


class Regle(unittest.TestCase):
    def test_les_cles_imposees_partent_et_le_reste_reste(self):
        for entree, attendue, perdu in (
            (
                "Video:\n  Read Color Buffers: true\n  Renderer: OpenGL\n"
                "  Write Color Buffers: true",
                "Video:\n  Read Color Buffers: true\n  Write Color Buffers: true",
                ["Video/Renderer: OpenGL"],
            ),
            (
                "Video:\n  Disable Vertex Cache: true\n"
                "  Shader Mode: Legacy Recompiler (single-threaded)\n"
                "Core:\n  SPU XFloat Accuracy: Approximate",
                "Video:\n  Disable Vertex Cache: true\nCore:\n  SPU XFloat Accuracy: Approximate",
                ["Video/Shader Mode: Legacy Recompiler (single-threaded)"],
            ),
            # Toute section: le Renderer du son partirait aussi. La base du
            # 30 novembre n'en a aucun; la règle reste simple à relire.
            (
                "Audio:\n  Renderer: Cubeb\n  Enable Buffering: false",
                "Audio:\n  Enable Buffering: false",
                ["Audio/Renderer: Cubeb"],
            ),
        ):
            with self.subTest(entree=entree):
                self.assertEqual(filtrer(entree), (attendue, perdu))

    def test_jumeau_une_entree_sans_cle_imposee_reste_telle_quelle(self):
        for entree in (
            BO2,
            "Core:\n  Libraries Control:\n    - libvdec.sprx:lle",
            "Video:\n  Vulkan:\n    Asynchronous Texture Streaming: true\n"
            "  Write Color Buffers: true",
        ):
            with self.subTest(entree=entree):
                self.assertEqual(filtrer(entree), (entree, []))

    def test_une_section_videe_part_et_une_entree_videe_quitte_la_base(self):
        """RPCS3 écrit une erreur pour un « Video: » vide, et l'interface refuserait
        l'entrée entière (validation stricte)."""
        self.assertEqual(
            filtrer(
                "Video:\n  Shader Mode: Async Recompiler with Shader Interpreter\n"
                "Core:\n  SPU Decoder: Recompiler (ASMJIT)"
            ),
            (
                "Core:\n  SPU Decoder: Recompiler (ASMJIT)",
                ["Video/Shader Mode: Async Recompiler with Shader Interpreter"],
            ),
        )
        self.assertEqual(
            filtrer(
                "Video:\n  Vulkan:\n    Asynchronous Texture Streaming: true\n  Renderer: OpenGL"
            ),
            (
                "Video:\n  Vulkan:\n    Asynchronous Texture Streaming: true",
                ["Video/Renderer: OpenGL"],
            ),
        )
        self.assertEqual(filtrer("Video:\n  Renderer: OpenGL"), (None, ["Video/Renderer: OpenGL"]))

    def test_un_nom_impose_que_la_regle_ne_sait_pas_retirer_est_refuse(self):
        """Une forme que la base n'a pas aujourd'hui: l'outil refuse, quelqu'un lit l'entrée."""
        for entree in (
            "Video: {Renderer: OpenGL}",
            "Video:\n  Shader Mode:\n    Mode: Shader Interpreter only",
            "Video:\n\tRenderer: OpenGL",
        ):
            with self.subTest(entree=entree), self.assertRaises(ValueError):
                filtrer(entree)


class CeQueLaBaseDit(unittest.TestCase):
    def test_ce_qui_a_ete_retire(self):
        """36 Shader Mode et 6 Renderer, comme la recherche du 4 décembre les comptait
        dans l'original; chaque entrée amputée n'a perdu qu'une ligne."""
        rangee = base()
        perdues = [ligne for lignes in rangee["retires"].values() for ligne in lignes]
        self.assertEqual(sum(p.startswith("Video/Shader Mode: ") for p in perdues), 36)
        self.assertEqual(sum(p.startswith("Video/Renderer: ") for p in perdues), 6)
        self.assertEqual(len(perdues), 42)
        self.assertEqual(len(rangee["vides"]), 16)
        self.assertTrue(set(rangee["vides"]) <= set(rangee["retires"]))
        self.assertEqual(
            len(rangee["jeux"]) + len(rangee["vides"]), rangee["entrees_de_l_original"]
        )
        self.assertEqual(rangee["entrees_de_l_original"], 2299)

    def test_les_titres_de_la_bibliotheque_relus_le_4_decembre(self):
        """La relecture: les sept disques PS3 de la bibliothèque du propriétaire ce
        jour-là. Black Ops II reçoit ce que l'interface lui aurait donné; les trois
        LittleBigPlanet et SSX écrivent leurs tampons de couleur; Naruto et Guitar
        Hero III n'ont pas d'entrée."""
        jeux = base()["jeux"]
        self.assertEqual(
            {
                titre: jeux.get(titre)
                for titre in (
                    "BLES01717",
                    "BCES00611",
                    "BCES00850",
                    "BCES01663",
                    "BLES01437",
                    "BLES01951",
                    "BLES00134",
                )
            },
            {
                "BLES01717": BO2,
                "BCES00611": "Video:\n  MSAA: Auto\n  Write Color Buffers: true",
                "BCES00850": "Video:\n  Write Color Buffers: true",
                "BCES01663": "Video:\n  Read Color Buffers: true\n  Write Color Buffers: true",
                "BLES01437": "Video:\n  Write Color Buffers: true",
                "BLES01951": None,
                "BLES00134": None,
            },
        )


if __name__ == "__main__":
    unittest.main()
