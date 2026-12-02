"""La lecture d'un disque ou d'un dossier de jeu PlayStation, sans émulateur.

Les images viennent de `docker/dore/images.py`, qui les écrit au format réel. Le
lecteur a aussi été essayé une fois sur les deux images du labo (Budokai
Tenkaichi 3 et Naruto Storm 3, le 2 décembre 2026): voir le carnet de la couche.
"""

import struct
import sys
import tempfile
import unittest
from pathlib import Path

from moteurs.socle import disque
from moteurs.socle.lancement import DEPOT

sys.dont_write_bytecode = True
sys.path.insert(0, str(DEPOT / "docker/dore"))

import images  # noqa: E402 -- docker/dore n'est pas un paquet: son chemin vient d'être posé


def ecrire(dossier: Path, contenu: bytes, nom: str = "jeu.iso") -> Path:
    chemin = dossier / nom
    chemin.write_bytes(contenu)
    return chemin


class Iso9660(unittest.TestCase):
    def test_un_fichier_de_la_racine_et_un_fichier_d_un_dossier_se_lisent(self):
        sfo = images.psf({"TITLE_ID": "BLES01951", "TITLE": "Naruto"})
        cnf = images.system_cnf("SLES_549.45")
        with tempfile.TemporaryDirectory() as temporaire:
            image = ecrire(
                Path(temporaire), images.iso({"SYSTEM.CNF": cnf, "PS3_GAME/PARAM.SFO": sfo})
            )
            self.assertEqual(disque.fichier_iso(image, "SYSTEM.CNF"), cnf)
            self.assertEqual(disque.fichier_iso(image, "PS3_GAME/PARAM.SFO"), sfo)
            # La casse ne compte pas: ISO 9660 écrit les noms en majuscules.
            self.assertEqual(disque.fichier_iso(image, "ps3_game/param.sfo"), sfo)
            # Les jumeaux: un nom absent, un dossier absent, un dossier pris pour un fichier.
            self.assertIsNone(disque.fichier_iso(image, "SYSTEM.INI"))
            self.assertIsNone(disque.fichier_iso(image, "PS4_GAME/PARAM.SFO"))
            self.assertIsNone(disque.fichier_iso(image, "PS3_GAME"))

    def test_une_image_qui_n_est_pas_iso_9660_est_refusee(self):
        bonne = images.iso({"SYSTEM.CNF": images.system_cnf("SLES_549.45")})
        for nom, contenu in (
            ("vide", b""),
            ("texte du banc", b"image du jeu"),
            ("signature effacée", bonne[: 16 * 2048 + 1] + b"XXXXX" + bonne[16 * 2048 + 6 :]),
            ("coupée avant son répertoire", bonne[: 18 * 2048]),
        ):
            with (
                self.subTest(image=nom),
                tempfile.TemporaryDirectory() as temporaire,
                self.assertRaises(disque.DisqueInvalideError),
            ):
                disque.fichier_iso(ecrire(Path(temporaire), contenu), "SYSTEM.CNF")

    def test_l_entete_d_un_gros_fichier_se_lit_sans_lire_le_reste(self):
        """L'EBOOT.BIN d'un disque PS3 fait des mégaoctets: seuls ses premiers octets
        disent s'il est en clair (« SCE\\0 »). Le jumeau: un fichier absent."""
        with tempfile.TemporaryDirectory() as temporaire:
            image = ecrire(
                Path(temporaire),
                images.iso({"PS3_GAME/USRDIR/EBOOT.BIN": b"SCE\x00" + b"x" * 70_000}),
            )
            self.assertEqual(disque.entete_iso(image, "PS3_GAME/USRDIR/EBOOT.BIN", 4), b"SCE\x00")
            self.assertIsNone(disque.entete_iso(image, "PS3_GAME/USRDIR/AUTRE.BIN", 4))
            with self.assertRaises(disque.DisqueInvalideError):
                disque.fichier_iso(image, "PS3_GAME/USRDIR/EBOOT.BIN")

    def test_un_enregistrement_de_repertoire_mal_forme_est_refuse(self):
        """Une longueur plus courte que l'en-tête d'un enregistrement (34 octets), ou qui
        déborde de son répertoire: un refus nommé, jamais une IndexError."""
        bonne = bytearray(images.iso({"SYSTEM.CNF": images.system_cnf("SLES_549.45")}))
        # La racine est au secteur 18: « . » et « .. » font 34 octets chacun, puis
        # l'enregistrement de SYSTEM.CNF.
        premier = 18 * 2048 + 68
        self.assertEqual(bytes(bonne[premier + 33 : premier + 43]), b"SYSTEM.CNF")
        for longueur in (20, 255):
            abimee = bytearray(bonne)
            abimee[premier] = longueur
            if longueur == 255:
                # Déborde: la racine annonce une taille qui s'arrête au milieu.
                taille = premier - 18 * 2048 + 40
                abimee[16 * 2048 + 156 + 10 : 16 * 2048 + 156 + 14] = taille.to_bytes(4, "little")
            with (
                self.subTest(longueur=longueur),
                tempfile.TemporaryDirectory() as temporaire,
                self.assertRaisesRegex(disque.DisqueInvalideError, "mal formé"),
            ):
                disque.fichier_iso(ecrire(Path(temporaire), bytes(abimee)), "SYSTEM.CNF")

    def test_un_fichier_plus_gros_que_la_borne_est_refuse(self):
        with tempfile.TemporaryDirectory() as temporaire:
            image = ecrire(Path(temporaire), images.iso({"GROS.BIN": b"x" * 5000}))
            self.assertEqual(len(disque.fichier_iso(image, "GROS.BIN", taille_max=5000)), 5000)
            with self.assertRaisesRegex(disque.DisqueInvalideError, "plus de 4999"):
                disque.fichier_iso(image, "GROS.BIN", taille_max=4999)


class Psf(unittest.TestCase):
    def test_les_textes_et_les_nombres_se_lisent(self):
        lu = disque.psf(images.psf({"TITLE_ID": "CUSA20499", "APP_VER": "01.04", "ATTRIBUTE": 7}))
        self.assertEqual(lu, {"TITLE_ID": "CUSA20499", "APP_VER": "01.04", "ATTRIBUTE": 7})

    def test_un_psf_mal_forme_est_refuse(self):
        bon = images.psf({"TITLE_ID": "CUSA20499"})
        index_hors = bon[:8] + struct.pack("<I", 4000) + bon[12:]
        for nom, donnees in (
            ("vide", b""),
            ("autre signature", b"\x00PSX" + bon[4:]),
            ("tronqué", bon[:24]),
            ("table des clés hors du fichier", index_hors),
        ):
            with self.subTest(psf=nom), self.assertRaises(disque.DisqueInvalideError):
                disque.psf(donnees)


class Boot2(unittest.TestCase):
    def test_le_programme_de_demarrage_d_un_disque_ps2(self):
        self.assertEqual(disque.boot2(images.system_cnf("SLES_549.45")), "SLES_549.45")
        self.assertEqual(disque.boot2(b"BOOT2=cdrom0:\\SLUS_200.62;1\n"), "SLUS_200.62")

    def test_un_disque_ps1_ou_un_texte_sans_boot2_n_en_a_pas(self):
        # Un disque PS1 nomme son programme par BOOT, sans le 2.
        self.assertIsNone(disque.boot2(b"BOOT = cdrom:\\SLES_123.45;1\r\n"))
        self.assertIsNone(disque.boot2(b"VER = 1.00\r\n"))
        self.assertIsNone(disque.boot2(b"\xff\xfe"))


if __name__ == "__main__":
    unittest.main()
