"""La fiche d'un moteur: chaque refus, et le jumeau qui passe."""

import json
import tempfile
import unittest
from pathlib import Path, PurePosixPath

from moteurs.socle import fiche

MOTEURS = Path(__file__).resolve().parents[1]
BONNE = {
    "name": "xenia",
    "executable": "usr/bin/xenia_edge",
    "display": "x11",
    "pad_layout": "xbox",
    "why": {"display": "Une raison mesurée.", "pad_layout": "Une autre raison."},
}
PAQUET = {
    "version": "0.0.44-20683-26c0f450",
    "source": "https://github.com/RPCS3/rpcs3-binaries-linux/releases/download/x/rpcs3.AppImage",
    "archive_sha256": "25fab3765de1439149494921db6bf0bc228aff56ddb45ee89bdacd776fef1ce1",
    "executable_sha256": "259d1c9ad100cf5043137fab8db2c0e61af9838b9140572f1727b1b9f180af8b",
}


class Lecture(unittest.TestCase):
    def test_les_fiches_du_depot_se_lisent(self):
        lues = {chemin.parent.name: fiche.lire(chemin) for chemin in MOTEURS.glob("*/moteur.json")}
        self.assertEqual(sorted(lues), ["eden", "pcsx2", "rpcs3", "ryubing", "shadps4", "xenia"])
        self.assertEqual(lues["xenia"].process, "xenia_edge")
        self.assertEqual(lues["ryubing"].executable, PurePosixPath("publish/Ryujinx"))
        # La boîte noire lit « shadps4 » avant que le moteur renomme son fil
        # principal « shadPS4:Main »: le nom dérivé de la fiche est le premier.
        self.assertEqual(lues["shadps4"].process, "shadps4")
        self.assertEqual(lues["pcsx2"].process, "pcsx2-qt")
        self.assertEqual(lues["rpcs3"].process, "rpcs3")
        # PCSX2 v2.9.206, la version de la preuve du 3 décembre 2026 avec le BIOS
        # du propriétaire: son paquet est épinglé comme ceux de RPCS3 et shadPS4.
        self.assertEqual(lues["pcsx2"].paquet["version"], "v2.9.206")
        self.assertEqual(
            lues["pcsx2"].paquet["executable_sha256"],
            "d85a9917bce5ffb1d290852e504ae1a57521225bae0b6e5ec4f6c8211dda6a9f",
        )
        # Le jumeau: une fiche du dépôt sans paquet le reste (Xenia s'installe à la main).
        self.assertIsNone(lues["xenia"].paquet)
        self.assertEqual(lues["rpcs3"].paquet["version"], "0.0.44-20683-26c0f450")

    def test_le_processus_est_le_nom_tronque_a_quinze_caracteres(self):
        longue = fiche.depuis({**BONNE, "executable": "bin/dolphin-emu-nogui"}, "xenia")
        self.assertEqual(longue.process, "dolphin-emu-nog")

    def test_une_fiche_bien_formee_passe(self):
        self.assertEqual(fiche.depuis(BONNE, "xenia").display, "x11")
        # Wayland est le cas commun des salles: il ne demande pas de raison.
        commune = {**BONNE, "display": "wayland", "why": {}}
        self.assertEqual(fiche.depuis(commune, "xenia").why, {})
        self.assertIsNone(fiche.depuis(BONNE, "xenia").paquet)

    def test_un_paquet_bien_forme_passe(self):
        why = {**BONNE["why"], "paquet": "Le labo."}
        lue = fiche.depuis({**BONNE, "paquet": PAQUET, "why": why}, "xenia")
        self.assertEqual(lue.paquet, PAQUET)

    def test_chaque_faute_du_paquet_est_refusee_et_nommee(self):
        sans_version = {k: v for k, v in PAQUET.items() if k != "version"}
        for nom, paquet, motif in (
            ("pas un objet", ["x"], "paquet est un objet"),
            ("clé manquante", sans_version, "paquet: clés manquantes \\['version'\\]"),
            ("clé inconnue", {**PAQUET, "md5": "x"}, "inconnues \\['md5'\\]"),
            ("empreinte courte", {**PAQUET, "archive_sha256": "25fab3"}, "archive_sha256"),
            (
                "empreinte en majuscules",
                {**PAQUET, "executable_sha256": PAQUET["executable_sha256"].upper()},
                "executable_sha256",
            ),
            ("source en clair", {**PAQUET, "source": "http://exemple/x"}, "source"),
            ("version vide", {**PAQUET, "version": " "}, "version"),
        ):
            with self.subTest(faute=nom), self.assertRaisesRegex(fiche.FicheInvalideError, motif):
                fiche.depuis({**BONNE, "paquet": paquet}, "xenia")

    def test_chaque_faute_est_refusee_et_nommee(self):
        sans_why = {cle: valeur for cle, valeur in BONNE.items() if cle != "why"}
        for nom, brut, motif in (
            ("chemin absolu", {**BONNE, "executable": "/usr/bin/xenia_edge"}, "relatif"),
            ("remontée", {**BONNE, "executable": "usr/../../bin/sh"}, r"'\.\.'"),
            ("segment vide", {**BONNE, "executable": "usr//bin/xenia_edge"}, "'//'"),
            ("exécutable vide", {**BONNE, "executable": ""}, "non vide"),
            ("clé inconnue", {**BONNE, "saves": []}, "inconnues \\['saves'\\]"),
            ("clé manquante", sans_why, "manquantes \\['why'\\]"),
            ("x11 sans raison", {**BONNE, "why": {"pad_layout": "x"}}, "why.display"),
            ("affichage inconnu", {**BONNE, "display": "cage"}, "display vaut"),
            ("disposition inconnue", {**BONNE, "pad_layout": "nes"}, "pad_layout vaut"),
            ("autre dossier", {**BONNE, "name": "eden"}, "nom de son dossier"),
            (
                "raison d'un champ absent",
                {**BONNE, "why": {**BONNE["why"], "caches": "x"}},
                "caches",
            ),
            ("raison vide", {**BONNE, "why": {"display": "  "}}, "why.display doit dire"),
            ("pas un objet", [BONNE], "objet JSON"),
        ):
            with self.subTest(faute=nom), self.assertRaisesRegex(fiche.FicheInvalideError, motif):
                fiche.depuis(brut, "xenia")

    def test_un_fichier_illisible_ou_trop_gros_est_refuse_avec_son_chemin(self):
        with tempfile.TemporaryDirectory() as temporaire:
            chemin = Path(temporaire) / "xenia/moteur.json"
            chemin.parent.mkdir()
            chemin.write_text("{ pas du json")
            with self.assertRaisesRegex(fiche.FicheInvalideError, "xenia/moteur.json"):
                fiche.lire(chemin)
            chemin.write_text(json.dumps({**BONNE, "why": {"display": "x" * fiche.TAILLE_MAX}}))
            with self.assertRaisesRegex(fiche.FicheInvalideError, "octets"):
                fiche.lire(chemin)
            chemin.write_text(json.dumps(BONNE))
            self.assertEqual(fiche.lire(chemin).name, "xenia")


if __name__ == "__main__":
    unittest.main()
