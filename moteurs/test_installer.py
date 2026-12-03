"""L'installation d'un moteur: chaque refus, et le jumeau qui installe.

Sur des dossiers jetables seulement: aucun essai n'écrit sous ~/.local/share/nel3ab.
"""

import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path, PurePosixPath

from moteurs import installer
from moteurs.socle import fiche
from moteurs.socle.lancement import DEPOT

EXECUTABLE = b"\x7fELF faux moteur"


def paquet(racine: Path, executable: bytes = EXECUTABLE) -> tuple[Path, fiche.Fiche]:
    """Une racine de paquet extraite, et la fiche qui épingle ses empreintes."""
    source = racine / "paquet/root"
    (source / "usr/bin").mkdir(parents=True)
    (source / "usr/bin/moteur").write_bytes(executable)
    (source / "usr/bin/moteur").chmod(0o755)
    (source / "usr/lib").mkdir()
    (source / "usr/lib/libmoteur.so").write_bytes(b"bibliotheque")
    (source / "AppRun").symlink_to("usr/bin/moteur")
    archive = racine / "paquet/moteur.AppImage"
    archive.write_bytes(b"archive publiee")
    lue = fiche.Fiche(
        "essai",
        PurePosixPath("usr/bin/moteur"),
        "wayland",
        "xbox",
        {},
        {
            "version": "1.0",
            "source": "https://exemple.invalid/moteur.AppImage",
            "archive_sha256": hashlib.sha256(b"archive publiee").hexdigest(),
            "executable_sha256": hashlib.sha256(EXECUTABLE).hexdigest(),
        },
    )
    return source, lue


class Installer(unittest.TestCase):
    def test_le_jumeau_installe_la_racine_et_ecrit_sa_provenance(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            source, lue = paquet(racine)
            cible = racine / "installe/essai-1.0"
            installer.installer(lue, source, cible, racine / "paquet/moteur.AppImage")
            self.assertEqual((cible / "usr/bin/moteur").read_bytes(), EXECUTABLE)
            self.assertEqual(os.readlink(cible / "AppRun"), "usr/bin/moteur")
            self.assertEqual((cible / "usr/bin/moteur").stat().st_mode & 0o777, 0o755)
            provenance = json.loads((cible / installer.PROVENANCE).read_text())
            self.assertFalse((racine / "installe/essai-1.0.partiel").exists())
        self.assertEqual(provenance["moteur"], "essai")
        self.assertEqual(provenance["version"], "1.0")
        self.assertIs(provenance["archive_verifiee"], True)
        self.assertEqual(provenance["executable_sha256"], hashlib.sha256(EXECUTABLE).hexdigest())
        self.assertEqual((provenance["fichiers"], provenance["liens"]), (2, 1))

    def test_sans_archive_la_provenance_dit_qu_elle_n_a_pas_ete_verifiee(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            source, lue = paquet(racine)
            installer.installer(lue, source, racine / "installe")
            provenance = json.loads((racine / "installe" / installer.PROVENANCE).read_text())
        self.assertIs(provenance["archive_verifiee"], False)

    def test_chaque_refus_laisse_la_destination_absente(self):
        cas = (
            ("exécutable d'une autre version", {"executable": b"autre"}, None, "executable_sha256"),
            ("archive d'une autre version", {}, b"autre archive", "archive_sha256"),
        )
        for nom, fabrique, archive, message in cas:
            with self.subTest(refus=nom), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                source, lue = paquet(racine, **fabrique)
                chemin = racine / "paquet/moteur.AppImage"
                if archive is not None:
                    chemin.write_bytes(archive)
                cible = racine / "installe"
                with self.assertRaisesRegex(installer.InstallationRefuseeError, message):
                    installer.installer(lue, source, cible, chemin)
                self.assertFalse(cible.exists())
                self.assertFalse((racine / "installe.partiel").exists())

    def test_une_destination_qui_existe_n_est_jamais_ecrasee(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            source, lue = paquet(racine)
            cible = racine / "installe"
            cible.mkdir()
            (cible / "garde").write_text("à moi")
            with self.assertRaisesRegex(installer.InstallationRefuseeError, "existe déjà"):
                installer.installer(lue, source, cible)
            self.assertEqual(sorted(p.name for p in cible.iterdir()), ["garde"])

    def test_un_lien_qui_sort_de_la_racine_est_refuse(self):
        """Depuis usr/lib, « ../../dehors » reste dans la racine; « ../../../dehors » en
        sort. Le jumeau qui reste dedans est AppRun -> usr/bin/moteur, accepté plus haut."""
        for cible_du_lien in ("/etc/passwd", "../../../dehors"):
            with self.subTest(lien=cible_du_lien), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                source, lue = paquet(racine)
                (source / "usr/lib/fuite").symlink_to(cible_du_lien)
                with self.assertRaisesRegex(
                    installer.InstallationRefuseeError, "sortent de la racine"
                ):
                    installer.installer(lue, source, racine / "installe")
                self.assertFalse((racine / "installe").exists())

    def test_un_moteur_sans_paquet_epingle_est_refuse(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            source, lue = paquet(racine)
            with self.assertRaisesRegex(installer.InstallationRefuseeError, "aucun paquet"):
                installer.installer(replace(lue, paquet=None), source, racine / "installe")

    def test_une_copie_interrompue_est_refaite(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            source, lue = paquet(racine)
            (racine / "installe.partiel/usr").mkdir(parents=True)
            installer.installer(lue, source, racine / "installe")
            self.assertTrue((racine / "installe/usr/bin/moteur").is_file())


class LigneDeCommande(unittest.TestCase):
    def lancer(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 -- l'interpréteur système, un script du dépôt
            ["/usr/bin/python3", "-B", str(DEPOT / "moteurs/installer.py"), *arguments],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_la_fiche_du_depot_refuse_un_faux_rpcs3_par_son_code(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            source, _lue = paquet(racine)
            (source / "usr/bin/rpcs3").write_bytes(b"pas le vrai")
            fini = self.lancer("rpcs3", str(source), str(racine / "installe"))
        self.assertEqual(fini.returncode, installer.REFUS, fini.stderr)
        self.assertIn("executable_sha256", fini.stderr)
        self.assertIn("259d1c9a", fini.stderr)

    def test_la_fiche_du_depot_refuse_un_faux_pcsx2_par_son_code(self):
        """PCSX2 a son paquet épinglé depuis le 3 décembre 2026: un exécutable qui
        n'est pas celui de la v2.9.206 est refusé par son empreinte."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            source, _lue = paquet(racine)
            (source / "usr/bin/pcsx2-qt").write_bytes(b"pas le vrai")
            fini = self.lancer("pcsx2", str(source), str(racine / "installe"))
        self.assertEqual(fini.returncode, installer.REFUS, fini.stderr)
        self.assertIn("executable_sha256", fini.stderr)
        self.assertIn("d85a9917", fini.stderr)

    def test_une_fiche_du_depot_sans_paquet_est_refusee(self):
        """Xenia s'installe à la main (docs/xbox360.md): sa fiche n'épingle aucun paquet."""
        with tempfile.TemporaryDirectory() as temporaire:
            fini = self.lancer("xenia", temporaire, str(Path(temporaire) / "installe"))
        self.assertEqual(fini.returncode, installer.REFUS)
        self.assertIn("aucun paquet", fini.stderr)

    def test_un_moteur_inconnu_est_refuse(self):
        with tempfile.TemporaryDirectory() as temporaire:
            fini = self.lancer("citron", temporaire, str(Path(temporaire) / "installe"))
        self.assertEqual(fini.returncode, installer.REFUS)
        self.assertIn("citron", fini.stderr)


if __name__ == "__main__":
    unittest.main()
