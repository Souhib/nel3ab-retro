"""Le module PCSX2 de la salle PS2, sans émulateur ni carte: la série de conformité.

La PS2 n'est pas jouable (manifeste): aucun jeu n'a encore tourné avec un BIOS.
Ces essais prouvent que la salle est câblée pour basculer le jour de la preuve:
le disque, le BIOS, le PCSX2.ini réécrit à chaque lancement, les places 1 et 2
aux deux ports et les places 3 et 4 au multitap du port 1, la copie des cartes
mémoire.
"""

import contextlib
import hashlib
import json
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from moteurs.pcsx2 import adaptateur, essai
from moteurs.socle import consoles, emplacement, fiche, salle
from moteurs.socle import essai as commun
from moteurs.socle.lancement import DEPOT

FICHE = fiche.lire(DEPOT / "moteurs/pcsx2/moteur.json")
PS2 = consoles.externe("ps2")
BUDOKAI = essai.BUDOKAI
VARIABLE = "NEL3AB_PS2_CONFIG"
INI = Path("pcsx2/PCSX2/inis/PCSX2.ini")


def preparation(racine: Path, lue: fiche.Fiche = FICHE, **changes):
    config = {**essai.reglages_essai(racine, lue), **changes}
    rom = racine / "Budokai.iso"
    rom.write_bytes(essai.disque())
    slot = emplacement.chemin(config["state"], BUDOKAI, "neuve")
    slot.mkdir(parents=True)
    return salle.Contexte(PS2, lue, config, rom, BUDOKAI, slot, racine / "room-switch-k3y9q2xw")


def ini(texte: str) -> dict[str, dict[str, str]]:
    sections: dict[str, dict[str, str]] = {}
    courante = None
    for ligne in texte.splitlines():
        if ligne.startswith("["):
            courante = sections.setdefault(ligne[1:-1], {})
        elif " = " in ligne:
            cle, valeur = ligne.split(" = ", 1)
            courante[cle] = valeur
        elif ligne.endswith(" ="):
            courante[ligne[:-2]] = ""
    return sections


class C3Preparation(unittest.TestCase):
    def test_le_plan_suit_la_table_et_la_fiche_et_n_ecrit_que_dans_l_emplacement(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine)
            avant = commun.fichiers(racine)
            plan = adaptateur.preparer(contexte)
            nouveaux = commun.fichiers(racine) - avant
        self.assertEqual(plan.controllers, PS2.players)
        self.assertEqual(plan.pad_layout, FICHE.pad_layout)
        self.assertEqual(commun.chemins_hors_montages(plan), [])
        self.assertEqual(
            sorted(c.relative_to(contexte.emplacement).as_posix() for c in nouveaux),
            [INI.as_posix()],
        )
        self.assertEqual(
            plan.command,
            [
                "bash",
                "/playstation/pcsx2.sh",
                "-nogui",
                "-fullscreen",
                "-datapath",
                "/run-data/pcsx2",
                "-logfile",
                "/run-data/pcsx2-run.log",
                "--",
                "/game/input.iso",
            ],
        )
        # Le BIOS seul, en lecture seule, sous un nom fixe.
        self.assertIn(
            (str(racine / "bios/scph-essai.bin"), "/bios/bios.bin"), commun.montages(plan)
        )

    def test_le_pcsx2_ini_est_reecrit_a_chaque_lancement_avec_les_cles_de_la_salle(self):
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = preparation(Path(temporaire))
            chemin = contexte.emplacement / INI
            chemin.parent.mkdir(parents=True)
            # PCSX2 réécrit son ini pendant une partie (labo, essai a2); une version 0
            # ouvre une boîte Oui/Non qui bloque la salle (essai f2).
            chemin.write_text("[UI]\nSettingsVersion = 0\nSetupWizardIncomplete = true\n")
            adaptateur.preparer(contexte)
            lu = ini(chemin.read_text())
        self.assertEqual(lu["UI"]["SettingsVersion"], "1")
        self.assertEqual(lu["UI"]["SetupWizardIncomplete"], "false")
        self.assertEqual(lu["Folders"]["Bios"], "/bios")
        self.assertEqual(lu["Filenames"]["BIOS"], "bios.bin")
        self.assertEqual(lu["Folders"]["MemoryCards"], "/run-data/pcsx2/PCSX2/memcards")
        self.assertEqual(lu["EmuCore/GS"]["Renderer"], "14")
        self.assertEqual(lu["Hotkeys"], {})
        self.assertEqual(lu["Logging"]["EnableSystemConsole"], "true")
        # Le reste vient du gabarit de PCSX2 lui-même, dans son ordre.
        self.assertEqual(lu["UI"]["Theme"], "darkfusionblue")
        self.assertEqual(list(lu)[:3], ["UI", "Folders", "EmuCore"])

    def test_un_gabarit_d_une_autre_version_recoit_aussi_les_cles_de_la_salle(self):
        """Le gabarit de la v2.9.206 porte déjà SettingsVersion = 1: il ne prouve pas que
        la salle l'impose. Un -testconfig d'une autre version pourrait porter 0 et
        l'assistant à faire, et manquer de sections: la salle les écrit quand même."""
        gabarit = "[UI]\nSettingsVersion = 0\nSetupWizardIncomplete = true\n\n[Pad1]\nType = None\n"
        lu = ini(adaptateur.pcsx2_ini(gabarit, 4))
        self.assertEqual(
            (lu["UI"]["SettingsVersion"], lu["UI"]["SetupWizardIncomplete"]), ("1", "false")
        )
        self.assertEqual(lu["Filenames"]["BIOS"], "bios.bin")
        self.assertEqual(lu["Pad"]["MultitapPort1"], "true")
        self.assertEqual(lu["Pad4"]["Cross"], "SDL-3/FaceSouth")

    def test_places_un_et_deux_aux_ports_trois_et_quatre_au_multitap_du_port_un(self):
        """PCSX2 v2.9.206 numérote Pad1 = 1A, Pad2 = 2A, Pad3 à Pad5 = 1B à 1D
        (pcsx2/SIO/Sio.cpp, sioConvertPadToPortAndSlot). Un jeu à deux sans
        multitap lit 1A et 2A: la place 2 doit être sur le port 2, jamais en 1B."""
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = preparation(Path(temporaire))
            adaptateur.preparer(contexte)
            lu = ini((contexte.emplacement / INI).read_text())
        self.assertEqual(
            (lu["Pad"]["MultitapPort1"], lu["Pad"]["MultitapPort2"]), ("true", "false")
        )
        places = {n: lu[f"Pad{n}"]["Type"] for n in range(1, 9)}
        self.assertEqual(
            places,
            {
                1: "DualShock2",
                2: "DualShock2",
                3: "DualShock2",
                4: "DualShock2",
                5: "None",
                6: "None",
                7: "None",
                8: "None",
            },
        )
        # Chaque place lit sa manette SDL, dans l'ordre des places de la salle.
        self.assertEqual(
            [lu[f"Pad{n}"]["Cross"] for n in (1, 2, 3, 4)],
            [f"SDL-{s}/FaceSouth" for s in range(4)],
        )
        self.assertEqual(lu["Pad1"]["Start"], "SDL-0/Start")
        self.assertEqual(lu["Pad1"]["Select"], "SDL-0/Back")

    def test_une_place_sans_multitap_pour_une_table_a_un_joueur(self):
        """Le jumeau: le nombre de places vient de la table du socle, pas d'une
        constante. Un, parce que `serve` ne lance qu'une ou quatre manettes."""
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = preparation(Path(temporaire))
            seul = replace(contexte, console=replace(PS2, players=1))
            plan = adaptateur.preparer(seul)
            lu = ini((contexte.emplacement / INI).read_text())
        self.assertEqual(plan.controllers, 1)
        self.assertEqual(lu["Pad"]["MultitapPort1"], "false")
        self.assertEqual(
            [lu[f"Pad{n}"]["Type"] for n in range(1, 9)], ["DualShock2"] + ["None"] * 7
        )

    def test_le_multitap_n_est_branche_que_pour_une_place_qu_il_porte(self):
        """Sans MultitapPort1, PCSX2 débranche Pad3 à Pad5 (pcsx2/SIO/Pad/Pad.cpp,
        LoadConfig): les places 3 et 4 l'exigent, les places 1 et 2 s'en passent."""
        for joueurs, attendu in ((1, "false"), (2, "false"), (3, "true"), (4, "true")):
            with self.subTest(joueurs=joueurs):
                lu = ini(adaptateur.pcsx2_ini(adaptateur.GABARIT.read_text(), joueurs))
                self.assertEqual(lu["Pad"]["MultitapPort1"], attendu)
                self.assertEqual(
                    [n for n in range(1, 9) if lu[f"Pad{n}"]["Type"] == "DualShock2"],
                    list(range(1, joueurs + 1)),
                )
        # Les jumeaux négatifs: ni zéro place, ni une cinquième.
        for joueurs in (0, 5):
            with self.subTest(joueurs=joueurs), self.assertRaises(ValueError):
                adaptateur.places(joueurs)

    def test_les_journaux_bavards_sont_eteints_sauf_sur_demande(self):
        """Le 2 décembre 2026 (labo, essai x02), les journaux de manette de PCSX2
        ont écrit 99 894 des 100 707 lignes de la sortie en 335 s. Le garde ne lit
        que la console système, où « ReportErrorAsync » est une erreur."""
        bavards = (
            "EnableVerbose",
            "EnableEEConsole",
            "EnableIOPConsole",
            "EnableControllerLogs",
            "EnableInputRecordingLogs",
        )
        for demande, attendu in (({}, "false"), ({"verbose_logs": True}, "true")):
            with self.subTest(demande=demande), tempfile.TemporaryDirectory() as temporaire:
                contexte = preparation(Path(temporaire), **demande)
                adaptateur.preparer(contexte)
                lu = ini((contexte.emplacement / INI).read_text())["Logging"]
                self.assertEqual({cle: lu[cle] for cle in bavards}, dict.fromkeys(bavards, attendu))
                # Ce que le garde et le journal de la salle lisent reste allumé.
                self.assertEqual(
                    (lu["EnableSystemConsole"], lu["EnableFileLogging"]), ("true", "true")
                )


class C4RefusAvantConteneur(unittest.TestCase):
    def lancer(self, racine: Path, titre=BUDOKAI, rom="Budokai.iso", contenu=None, **changes):
        config = {**essai.reglages_essai(racine, FICHE), **changes}
        (racine / rom).write_bytes(essai.disque() if contenu is None else contenu)
        return commun.lancer_sans_commande("ps2", VARIABLE, racine, config, rom, titre)

    def test_chaque_refus_precede_toute_commande_et_toute_copie(self):
        images = essai.images
        for nom, titre, rom, contenu, changes, message in (
            ("deux fichiers bin et cue", BUDOKAI, "Budokai.bin", None, {}, "registered ISO"),
            ("image vide", BUDOKAI, "Budokai.iso", b"", {}, "registered ISO"),
            ("pas un ISO 9660", BUDOKAI, "Budokai.iso", b"image du jeu", {}, "ISO 9660"),
            (
                "sans SYSTEM.CNF",
                BUDOKAI,
                "Budokai.iso",
                images.iso({"A.BIN": b"x"}),
                {},
                "SYSTEM.CNF",
            ),
            (
                "disque PS1",
                BUDOKAI,
                "Budokai.iso",
                images.iso({"SYSTEM.CNF": b"BOOT = cdrom:\\SLES_123.45;1\r\n"}),
                {},
                "BOOT2",
            ),
            ("titre PS3", "bles01951", "Budokai.iso", None, {}, "Invalid PlayStation 2"),
            ("forme de PCSX2", "sles-54945", "Budokai.iso", None, {}, "Invalid PlayStation 2"),
            ("moteur absent", BUDOKAI, "Budokai.iso", None, {"engine": "/nulle/part"}, "PCSX2"),
            ("BIOS non nommé", BUDOKAI, "Budokai.iso", None, {"bios": None}, "bios"),
            (
                "BIOS absent",
                BUDOKAI,
                "Budokai.iso",
                None,
                {"bios": "/nulle/part/bios.bin"},
                "does not exist",
            ),
            ("captures hors bornes", BUDOKAI, "Budokai.iso", None, {"captures_s": 5}, "captures_s"),
            ("rafraîchissement nul", BUDOKAI, "Budokai.iso", None, {"refresh_hz": 0}, "refresh_hz"),
            ("MangoHud en texte", BUDOKAI, "Budokai.iso", None, {"mangohud": "oui"}, "mangohud"),
            (
                "journaux en texte",
                BUDOKAI,
                "Budokai.iso",
                None,
                {"verbose_logs": "oui"},
                "verbose_logs",
            ),
        ):
            with self.subTest(refus=nom), tempfile.TemporaryDirectory() as temporaire:
                erreur, appels, servis, copies = self.lancer(
                    Path(temporaire), titre, rom, contenu, **changes
                )
                self.assertIn(message, erreur or "")
                self.assertTrue(erreur.startswith("ValueError"), erreur)
                self.assertEqual((appels, servis, copies), ([], [], []))

    def test_chaque_bios_inutilisable_est_refuse_avant_tout(self):
        """PCSX2 ouvre sinon « PCSX2 requires a PlayStation 2 BIOS », une boîte qui
        bloque la salle (labo, essais a6 et b6). Jamais un FileNotFoundError."""
        cas = (
            ("lisible par tous", {"mode": 0o644}, None, "0600"),
            ("trop petit", {"taille": 1024}, None, "4194304"),
            ("autre empreinte", {}, "0" * 64, "sha256"),
            ("empreinte mal écrite", {}, "ABC", "bios_sha256"),
        )
        for nom, fabrique, empreinte, message in cas:
            with self.subTest(bios=nom), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                chemin = essai.bios(racine / "autre", **fabrique)
                changes = {"bios": str(chemin)}
                if empreinte is not None:
                    changes["bios_sha256"] = empreinte
                erreur, appels, servis, copies = self.lancer(racine, **changes)
                self.assertIn(message, erreur or "")
                self.assertTrue(erreur.startswith("ValueError"), erreur)
                self.assertEqual((appels, servis, copies), ([], [], []))

    def test_un_lien_ou_un_dossier_a_la_place_du_bios_est_refuse(self):
        for nom in ("lien", "dossier"):
            with self.subTest(bios=nom), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                vrai = essai.bios(racine / "vrai")
                chemin = racine / "lien.bin" if nom == "lien" else vrai.parent
                if nom == "lien":
                    chemin.symlink_to(vrai)
                erreur, appels, _servis, _copies = self.lancer(racine, bios=str(chemin))
                self.assertIn("regular file", erreur or "")
                self.assertTrue(erreur.startswith("ValueError"), erreur)
                self.assertEqual(appels, [])

    def test_un_bios_relatif_est_refuse_meme_quand_le_dossier_courant_le_trouve(self):
        """Un chemin relatif s'ouvre depuis le dossier du worker (core/), puis
        `docker -v` le lit comme un nom de volume: un dossier vide, et la boîte
        « PCSX2 requires a PlayStation 2 BIOS ». Le fichier existe ici, valable,
        depuis le dossier courant: seul le chemin relatif peut faire refuser."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            essai.bios(racine)
            with contextlib.chdir(racine):
                self.assertTrue(Path("bios/scph-essai.bin").is_file())
                erreur, appels, servis, copies = self.lancer(racine, bios="bios/scph-essai.bin")
        self.assertIn("absolute", erreur or "")
        self.assertTrue(erreur.startswith("ValueError"), erreur)
        self.assertEqual((appels, servis, copies), ([], [], []))

    def test_le_jumeau_valide_va_jusqu_a_serve_et_accepte_sa_propre_empreinte(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            chemin = essai.bios(racine / "propre")
            empreinte = hashlib.sha256(chemin.read_bytes()).hexdigest()
            erreur, appels, servis, _copies = self.lancer(
                racine, bios=str(chemin), bios_sha256=empreinte
            )
        self.assertIsNone(erreur)
        self.assertEqual(appels, [])
        (arguments,) = servis
        self.assertEqual(arguments[4].controllers, 4)
        self.assertIs(arguments[5], adaptateur.backup)


class C6Copie(unittest.TestCase):
    def test_la_copie_prend_les_cartes_memoire_et_pas_le_cache(self):
        with tempfile.TemporaryDirectory() as temporaire:
            slot = Path(temporaire) / "neuve"
            self.assertIsNone(adaptateur.backup(slot), "un emplacement jamais lancé")
            donnees = slot / "pcsx2/PCSX2"
            (donnees / "memcards").mkdir(parents=True)
            (donnees / "memcards/Mcd001.ps2").write_bytes(b"carte")
            for autre in (
                donnees / "cache/gs.bin",
                donnees / "inis/PCSX2.ini",
                donnees / "logs/emulog.txt",
            ):
                autre.parent.mkdir(parents=True)
                autre.write_bytes(b"pas une sauvegarde")
            copie = adaptateur.backup(slot)
            self.assertEqual(
                sorted(p.relative_to(copie).as_posix() for p in copie.rglob("*") if p.is_file()),
                ["memcards/Mcd001.ps2"],
            )


class Environnement(unittest.TestCase):
    def test_aucune_variable_propre_a_un_autre_moteur_ni_mangohud(self):
        with tempfile.TemporaryDirectory() as temporaire:
            plan = adaptateur.preparer(preparation(Path(temporaire)))
        self.assertEqual(
            set(commun.variables(plan)),
            {
                "DISPLAY_BACKEND",
                "SWITCH_COMPOSITOR",
                "SWITCH_REFRESH_HZ",
                "NEL3AB_SEATS_FILE",
                "NEL3AB_CAPTURES_S",
            },
        )

    def test_x11_demande_xwayland_une_seule_fois(self):
        with tempfile.TemporaryDirectory() as temporaire:
            plan = adaptateur.preparer(preparation(Path(temporaire), replace(FICHE, display="x11")))
        self.assertEqual(commun.variables(plan)["NEL3AB_SWAY_X11"], "1")


class Principal(unittest.TestCase):
    def test_principal_charge_tout_son_code_avant_serve(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            (racine / "Budokai.iso").write_bytes(essai.disque())
            fini = commun.charges_avant_serve(
                "ps2", VARIABLE, racine, essai.reglages_essai(racine, FICHE), "Budokai.iso", BUDOKAI
            )
        self.assertEqual(fini.returncode, 0, fini.stderr)
        (charges,) = json.loads(fini.stdout)
        self.assertEqual(
            charges,
            [
                "moteurs",
                "moteurs.pcsx2",
                "moteurs.pcsx2.adaptateur",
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
        with tempfile.TemporaryDirectory() as temporaire:
            fini = subprocess.run(  # noqa: S603 -- l'interpréteur système, un script du dépôt
                [
                    "/usr/bin/python3",
                    str(DEPOT / "core/crates/worker/../../../docker/ps2-room.py"),
                    str(Path(temporaire) / "Budokai.iso"),
                    "bles01951",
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
        self.assertIn("ValueError: Invalid PlayStation 2 title or save slot", fini.stderr)


if __name__ == "__main__":
    unittest.main()
