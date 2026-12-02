"""Le module RPCS3 de la salle PS3, sans émulateur ni carte: la série de conformité.

C3, C4, C6 et C7 pour RPCS3 (moteurs/socle/conformite.py), le mode de shaders
imposé, le firmware copié dans l'emplacement, les manettes nommées par le jeton
de la salle. Ce que ces essais ne prouvent pas: qu'une vraie salle démarre. Le
banc doré fige les commandes Docker (docker/dore/ps3-*.json); une partie réelle
reste l'essai du propriétaire.
"""

import json
import os
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from moteurs.rpcs3 import adaptateur, essai
from moteurs.socle import consoles, emplacement, fiche, salle
from moteurs.socle import essai as commun
from moteurs.socle.lancement import DEPOT

FICHE = fiche.lire(DEPOT / "moteurs/rpcs3/moteur.json")
PS3 = consoles.externe("ps3")
NARUTO = essai.NARUTO
VARIABLE = "NEL3AB_PS3_CONFIG"
#: Le dossier de RPCS3 dans un emplacement: HOME=/run-data/home (runtime.sh).
RPCS3 = Path("home/.config/rpcs3")


def preparation(racine: Path, lue: fiche.Fiche = FICHE, rom: bytes | None = None, **changes):
    """Le contexte d'une partie neuve de Naruto, réglages d'essai sous `racine`."""
    config = {**essai.reglages_essai(racine, lue), **changes}
    chemin = racine / "Naruto.iso"
    chemin.write_bytes(essai.disque() if rom is None else rom)
    slot = emplacement.chemin(config["state"], NARUTO, "neuve")
    slot.mkdir(parents=True)
    runtime = racine / "room-switch-k3y9q2xw"
    return salle.Contexte(PS3, lue, config, chemin, NARUTO, slot, runtime)


class C3Preparation(unittest.TestCase):
    def test_le_plan_suit_la_table_et_la_fiche_et_n_ecrit_que_dans_l_emplacement(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine)
            avant = commun.fichiers(racine)
            plan = adaptateur.preparer(contexte)
            nouveaux = commun.fichiers(racine) - avant
            slot = contexte.emplacement
            self.assertEqual(plan.controllers, PS3.players)
            self.assertEqual(plan.pad_layout, FICHE.pad_layout)
            self.assertEqual(commun.chemins_hors_montages(plan), [])
            self.assertTrue(all(c.is_relative_to(slot) for c in nouveaux), nouveaux)
            self.assertEqual(
                sorted(c.relative_to(slot / RPCS3).as_posix() for c in nouveaux),
                [
                    "GuiConfigs/CurrentSettings.ini",
                    "config.yml",
                    "dev_flash/sys/external/libsysutil.sprx",
                    "dev_flash/vsh/etc/version.txt",
                    "input_configs/global/salle.yml",
                ],
            )
            self.assertEqual(plan.command[-1], "/game/input.iso")
            self.assertEqual(plan.command[:2], ["bash", "/playstation/rpcs3.sh"])

    def test_le_mode_de_shaders_est_toujours_l_async_recompiler(self):
        """Le mode par défaut a bloqué la carte dans 6 essais sur 6 le 2 décembre 2026.
        Un config.yml laissé sans ce mode, ou avec le mode par défaut, est réécrit."""
        for laisse in (
            "Video:\n  Renderer: Vulkan\n",
            "Video:\n  Shader Mode: Shader Interpreter only\n",
        ):
            with self.subTest(laisse=laisse), tempfile.TemporaryDirectory() as temporaire:
                contexte = preparation(Path(temporaire))
                ancien = contexte.emplacement / RPCS3 / "config.yml"
                ancien.parent.mkdir(parents=True)
                ancien.write_text(laisse)
                adaptateur.preparer(contexte)
                texte = ancien.read_text()
                self.assertIn("  Shader Mode: Async Recompiler (multi-threaded)\n", texte)
                self.assertEqual(texte.count("Shader Mode"), 1)
                self.assertIn("  Renderer: Vulkan\n", texte)

    def test_les_manettes_sont_nommees_par_le_jeton_de_la_salle(self):
        """RPCS3 lie chaque joueur au nom exact de sa manette (pads.py: « <label> P<n> »,
        le label étant « nel3ab <jeton> »). Le jumeau: un autre jeton, d'autres noms."""
        noms = {}
        for jeton in ("room-switch-k3y9q2xw", "room-switch-autre"):
            with tempfile.TemporaryDirectory() as temporaire:
                contexte = replace(preparation(Path(temporaire)), pads=Path(temporaire) / jeton)
                adaptateur.preparer(contexte)
                texte = (
                    contexte.emplacement / RPCS3 / "input_configs/global/salle.yml"
                ).read_text()
            noms[jeton] = [
                ligne.split(": ", 1)[1]
                for ligne in texte.splitlines()
                if "Device:" in ligne and "Buddy" not in ligne
            ]
        self.assertEqual(
            noms["room-switch-k3y9q2xw"],
            [f'"nel3ab room-switch-k3y9q2xw P{n}"' for n in range(1, 5)],
        )
        self.assertEqual(
            noms["room-switch-autre"], [f'"nel3ab room-switch-autre P{n}"' for n in range(1, 5)]
        )

    def test_un_chemin_de_l_hote_dans_la_commande_est_nomme(self):
        with tempfile.TemporaryDirectory() as temporaire:
            plan = adaptateur.preparer(preparation(Path(temporaire)))
        fuite = plan._replace(command=[*plan.command, "/home/joueur/autre.iso"])
        self.assertEqual(commun.chemins_hors_montages(fuite), ["/home/joueur/autre.iso"])


class Firmware(unittest.TestCase):
    def test_copie_au_premier_lancement_gardee_ensuite(self):
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = preparation(Path(temporaire))
            adaptateur.preparer(contexte)
            module = contexte.emplacement / RPCS3 / "dev_flash/sys/external/libsysutil.sprx"
            self.assertEqual(module.read_bytes(), b"module")
            # Le second lancement ne recopie rien: un fichier changé dans
            # l'emplacement le reste, et aucune copie en cours ne traîne.
            module.write_bytes(b"change")
            adaptateur.preparer(contexte)
            self.assertEqual(module.read_bytes(), b"change")
            self.assertFalse((contexte.emplacement / RPCS3 / "dev_flash.copie").exists())

    def test_une_copie_interrompue_est_refaite(self):
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = preparation(Path(temporaire))
            reste = contexte.emplacement / RPCS3 / "dev_flash.copie/vsh"
            reste.mkdir(parents=True)
            adaptateur.preparer(contexte)
            self.assertTrue(
                (contexte.emplacement / RPCS3 / "dev_flash/vsh/etc/version.txt").is_file()
            )
            self.assertFalse((contexte.emplacement / RPCS3 / "dev_flash.copie").exists())

    def test_un_firmware_d_une_autre_version_dans_l_emplacement_est_refuse(self):
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = preparation(Path(temporaire))
            ancien = contexte.emplacement / RPCS3 / "dev_flash/vsh/etc/version.txt"
            ancien.parent.mkdir(parents=True)
            ancien.write_text("release:04.9100:\n")
            with self.assertRaisesRegex(ValueError, "04.9100"):
                adaptateur.preparer(contexte)

    def test_un_lien_a_la_place_du_firmware_de_l_emplacement_est_refuse(self):
        """D36: l'hôte ne suit aucun lien qu'un conteneur a pu poser dans l'emplacement."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine)
            dossier = contexte.emplacement / RPCS3
            dossier.mkdir(parents=True)
            (dossier / "dev_flash").symlink_to(racine / "firmware/dev_flash")
            with self.assertRaisesRegex(OSError, "aucun lien"):
                adaptateur.preparer(contexte)


class C4RefusAvantConteneur(unittest.TestCase):
    """Chaque refus arrive avant toute commande et avant toute copie."""

    def lancer(self, racine: Path, titre=NARUTO, rom="Naruto.iso", contenu=None, **changes):
        config = {**essai.reglages_essai(racine, FICHE), **changes}
        (racine / rom).write_bytes(essai.disque() if contenu is None else contenu)
        return commun.lancer_sans_commande("ps3", VARIABLE, racine, config, rom, titre)

    def test_chaque_refus_precede_toute_commande_et_toute_copie(self):
        for nom, titre, rom, contenu, changes, message in (
            ("paquet PKG", NARUTO, "jeu.pkg", None, {}, "registered ISO"),
            ("image vide", NARUTO, "Naruto.iso", b"", {}, "registered ISO"),
            ("pas un ISO 9660", NARUTO, "Naruto.iso", b"image du jeu", {}, "ISO 9660"),
            (
                "disque PS2",
                NARUTO,
                "Naruto.iso",
                essai.images.iso({"SYSTEM.CNF": b"BOOT2"}),
                {},
                "PARAM.SFO",
            ),
            ("autre titre", NARUTO, "Naruto.iso", essai.disque("BLUS30001"), {}, "BLUS30001"),
            (
                "disque chiffré",
                NARUTO,
                "Naruto.iso",
                essai.disque(eboot=b"\x8e\x11\x02\xf0"),
                {},
                "encrypted",
            ),
            ("titre PS2", "sles_549.45", "Naruto.iso", None, {}, "Invalid PlayStation 3"),
            ("titre Switch", "0100abcdef012000", "Naruto.iso", None, {}, "Invalid PlayStation 3"),
            ("titre Xbox 360", "534507d6", "Naruto.iso", None, {}, "Invalid PlayStation 3"),
            ("moteur absent", NARUTO, "Naruto.iso", None, {"engine": "/nulle/part"}, "RPCS3"),
            (
                "firmware absent",
                NARUTO,
                "Naruto.iso",
                None,
                {"firmware": "/nulle/part"},
                "firmware",
            ),
            ("firmware non nommé", NARUTO, "Naruto.iso", None, {"firmware": None}, "firmware"),
            ("captures hors bornes", NARUTO, "Naruto.iso", None, {"captures_s": 5}, "captures_s"),
            ("rafraîchissement nul", NARUTO, "Naruto.iso", None, {"refresh_hz": 0}, "refresh_hz"),
            ("MangoHud en texte", NARUTO, "Naruto.iso", None, {"mangohud": "oui"}, "mangohud"),
        ):
            with self.subTest(refus=nom), tempfile.TemporaryDirectory() as temporaire:
                erreur, appels, servis, copies = self.lancer(
                    Path(temporaire), titre, rom, contenu, **changes
                )
                self.assertIn(message, erreur or "")
                self.assertTrue(erreur.startswith("ValueError"), erreur)
                self.assertEqual((appels, servis, copies), ([], [], []))

    def test_un_firmware_d_une_autre_version_est_refuse_avant_tout(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            autre = essai.firmware(racine / "autre", "release:04.9100:")
            erreur, appels, servis, copies = self.lancer(racine, firmware=str(autre))
            self.assertIn("04.9100", erreur or "")
            self.assertEqual((appels, servis, copies), ([], [], []))

    def test_le_jumeau_valide_va_jusqu_a_serve_sans_aucune_commande_avant(self):
        with tempfile.TemporaryDirectory() as temporaire:
            erreur, appels, servis, _copies = self.lancer(Path(temporaire))
        self.assertIsNone(erreur)
        self.assertEqual(appels, [])
        (arguments,) = servis
        self.assertEqual(arguments[4].controllers, 4)
        self.assertIs(arguments[5], adaptateur.backup)


class C6Copie(unittest.TestCase):
    def test_la_copie_prend_les_sauvegardes_et_pas_l_installation_ni_les_caches(self):
        with tempfile.TemporaryDirectory() as temporaire:
            slot = Path(temporaire) / "neuve"
            self.assertIsNone(adaptateur.backup(slot), "un emplacement jamais lancé")
            hdd = slot / RPCS3 / "dev_hdd0"
            # La sauvegarde de Naruto porte le titre de la famille, pas celui du disque.
            partie = hdd / "home/00000001/savedata/BLES01764-NARUTO_STORM3-/STORM3.S"
            partie.parent.mkdir(parents=True)
            partie.write_bytes(b"partie")
            for autre in (
                hdd / "game/BLES01951/USRDIR/data.cpk",
                slot / RPCS3 / "dev_flash/vsh/etc/version.txt",
                slot / "home/.cache/rpcs3/cache/BLES01951/ppu.obj",
            ):
                autre.parent.mkdir(parents=True)
                autre.write_bytes(b"pas une sauvegarde")
            copie = adaptateur.backup(slot)
            self.assertEqual(
                sorted(p.relative_to(copie).as_posix() for p in copie.rglob("*") if p.is_file()),
                ["home/00000001/savedata/BLES01764-NARUTO_STORM3-/STORM3.S"],
            )


class C7Affichage(unittest.TestCase):
    def test_wayland_ne_demande_pas_xwayland_et_x11_une_seule_fois(self):
        with tempfile.TemporaryDirectory() as temporaire:
            wayland = adaptateur.preparer(preparation(Path(temporaire)))
        self.assertNotIn("NEL3AB_SWAY_X11", commun.variables(wayland))
        with tempfile.TemporaryDirectory() as temporaire:
            x11 = adaptateur.preparer(preparation(Path(temporaire), replace(FICHE, display="x11")))
        self.assertEqual(commun.variables(x11)["NEL3AB_SWAY_X11"], "1")


class Environnement(unittest.TestCase):
    def test_ni_mangohud_ni_les_variables_d_un_autre_moteur(self):
        with tempfile.TemporaryDirectory() as temporaire:
            plan = adaptateur.preparer(preparation(Path(temporaire)))
        noms = set(commun.variables(plan))
        self.assertEqual(
            noms,
            {
                "DISPLAY_BACKEND",
                "SWITCH_COMPOSITOR",
                "SWITCH_REFRESH_HZ",
                "NEL3AB_SEATS_FILE",
                "NEL3AB_CAPTURES_S",
            },
        )

    def test_mangohud_demande_passe_par_le_seul_drapeau_du_lanceur(self):
        with tempfile.TemporaryDirectory() as temporaire:
            plan = adaptateur.preparer(preparation(Path(temporaire), mangohud=True))
        trouvees = commun.variables(plan)
        self.assertEqual(trouvees["NEL3AB_MANGOHUD"], "1")
        self.assertEqual([n for n in trouvees if "MANGOHUD" in n], ["NEL3AB_MANGOHUD"])


class Principal(unittest.TestCase):
    def test_principal_charge_tout_son_code_avant_serve_et_aucun_module_d_essai(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            (racine / "Naruto.iso").write_bytes(essai.disque())
            fini = commun.charges_avant_serve(
                "ps3", VARIABLE, racine, essai.reglages_essai(racine, FICHE), "Naruto.iso", NARUTO
            )
        self.assertEqual(fini.returncode, 0, fini.stderr)
        (charges,) = json.loads(fini.stdout)
        self.assertEqual(
            charges,
            [
                "moteurs",
                "moteurs.rpcs3",
                "moteurs.rpcs3.adaptateur",
                "moteurs.socle",
                "moteurs.socle.consoles",
                "moteurs.socle.disque",
                "moteurs.socle.emplacement",
                "moteurs.socle.fiche",
                "moteurs.socle.lancement",
                "moteurs.socle.salle",
            ],
        )

    def test_l_enveloppe_lancee_comme_par_le_worker_refuse_avec_le_message_du_socle(self):
        """Un vrai sous-processus, dossier courant core/, chemin du worker, titre faux."""
        with tempfile.TemporaryDirectory() as temporaire:
            fini = subprocess.run(  # noqa: S603 -- l'interpréteur système, un script du dépôt
                [
                    "/usr/bin/python3",
                    str(DEPOT / "core/crates/worker/../../../docker/ps3-room.py"),
                    str(Path(temporaire) / "Naruto.iso"),
                    "cusa2049",
                    "neuve",
                    temporaire,
                ],
                cwd=DEPOT / "core",
                env={"PATH": "/usr/bin:/bin", "HOME": temporaire, "PYTHONDONTWRITEBYTECODE": "1"},
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(fini.returncode, 1)
        self.assertIn("ValueError: Invalid PlayStation 3 title or save slot", fini.stderr)
        self.assertIn("in principal", fini.stderr)


if __name__ == "__main__":
    os.umask(0o022)
    unittest.main()
