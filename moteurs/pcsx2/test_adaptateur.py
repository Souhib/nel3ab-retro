"""Le module PCSX2 de la salle PS2, sans émulateur ni carte: la série de conformité.

La PS2 est jouable au manifeste depuis le 3 décembre 2026 (une partie à deux au
labo, voir la note du module). Ces essais tiennent ce que la salle câble: le
disque, le BIOS, le PCSX2.ini réécrit à chaque lancement, les places 1 et 2 aux
deux ports et les places 3 et 4 au multitap du port 1, la copie des cartes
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
#: Les points de montage que la salle tient vides dans <emplacement>/bios.
SUPPORTS = ("bios/bios.bin", "bios/bios.rom1", "bios/bios.rom2")
#: Un NVM de PS2: 1024 octets (pcsx2/CDVD/CDVD.cpp, NVRAM_SIZE). Un MEC: 4 octets.
NVM = bytes(range(256)) * 4
MEC = b"\x03\x06\x02\x00"
#: Le ROM1 et le ROM2 du SCPH-70004 du propriétaire font 512 Kio chacun.
ROM = 512 * 1024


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
        # Le dossier du BIOS et ses trois points de montage, vides: un jeu du BIOS
        # sans compagnon ne copie rien d'autre.
        self.assertEqual(
            sorted(c.relative_to(contexte.emplacement).as_posix() for c in nouveaux),
            sorted([INI.as_posix(), *SUPPORTS]),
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
        # Le BIOS en lecture seule, sous un nom fixe, dans le dossier de l'emplacement.
        self.assertEqual(
            plan.mounts[2:],
            [
                "-v",
                f"{contexte.emplacement}/bios:/bios",
                "-v",
                f"{racine}/bios/scph-essai.bin:/bios/bios.bin:ro",
            ],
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
        # Chaque image de la console, même répétée: le gabarit les saute (true).
        self.assertEqual(lu["EmuCore/GS"]["SkipDuplicateFrames"], "false")
        self.assertEqual(
            ini(adaptateur.GABARIT.read_text())["EmuCore/GS"]["SkipDuplicateFrames"], "true"
        )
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


class C3DossierDuBios(unittest.TestCase):
    """PCSX2 v2.9.206 écrit bios.mec et bios.nvm à côté du BIOS (pcsx2/CDVD/CDVD.cpp,
    cdvdLoadNVRAM et cdvdSaveNVRAM). Dans le /bios en lecture seule d'avant, l'écriture
    du MEC ratait et ouvrait une boîte cachée sous le jeu, dans 5 essais sur 5 (labo,
    2 décembre 2026), et chaque arrêt de la salle était forcé (137)."""

    def preparer(self, racine: Path, **compagnons: tuple[bytes, int]):
        contexte = preparation(racine)
        bios = Path(contexte.config["bios"])
        for extension, (contenu, mode) in compagnons.items():
            essai.compagnon(bios, extension, contenu, mode)
        return contexte, adaptateur.preparer(contexte)

    def test_le_dossier_du_bios_est_dans_l_emplacement_avec_des_supports_vides(self):
        with tempfile.TemporaryDirectory() as temporaire:
            contexte, plan = self.preparer(Path(temporaire))
            dossier = contexte.emplacement / "bios"
            montages = commun.montages(plan)
            # Inscriptible: aucune option « ro » sur le dossier, et monté avant le BIOS
            # qu'il porte.
            self.assertIn(f"{dossier}:/bios", plan.mounts)
            self.assertLess(
                montages.index((str(dossier), "/bios")),
                montages.index((contexte.config["bios"], "/bios/bios.bin")),
            )
            self.assertEqual(
                {s: (dossier.parent / s).stat().st_size for s in SUPPORTS},
                dict.fromkeys(SUPPORTS, 0),
            )
            self.assertFalse((dossier / "bios.nvm").exists())
            self.assertFalse((dossier / "bios.mec").exists())
            # Sans ROM1 ni ROM2 chez le propriétaire, aucun montage de plus.
            self.assertEqual([c for _s, c in montages if c.startswith("/bios/bios.rom")], [])

    def test_le_nvm_et_le_mec_du_proprietaire_sont_copies_une_fois_en_0600(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            # Les extensions en capitales, comme le jeu du propriétaire (.NVM, .MEC).
            contexte, _plan = self.preparer(racine, NVM=(NVM, 0o400), MEC=(MEC, 0o600))
            dossier = contexte.emplacement / "bios"
            for nom, attendu in (("bios.nvm", NVM), ("bios.mec", MEC)):
                with self.subTest(copie=nom):
                    self.assertEqual((dossier / nom).read_bytes(), attendu)
                    self.assertEqual((dossier / nom).stat().st_mode & 0o777, 0o600)
            # PCSX2 réécrit bios.nvm à l'arrêt avec ce que le jeu a changé (la langue):
            # le départ suivant le garde, même si le propriétaire change le sien.
            (dossier / "bios.nvm").write_bytes(bytes(1024))
            bios = Path(contexte.config["bios"])
            bios.with_name(f"{bios.stem}.NVM").chmod(0o600)
            bios.with_name(f"{bios.stem}.NVM").write_bytes(bytes(reversed(NVM)))
            adaptateur.preparer(contexte)
            self.assertEqual((dossier / "bios.nvm").read_bytes(), bytes(1024))
            self.assertEqual((dossier / "bios.mec").read_bytes(), MEC)

    def test_le_rom1_et_le_rom2_sont_montes_en_lecture_seule_et_l_erom_jamais(self):
        """BiosTools.cpp (LoadExtraRom) lit `<BIOS>.rom1` et `.rom2` à côté du BIOS;
        aucune ligne de PCSX2 v2.9.206 ne lit un EROM."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte, plan = self.preparer(
                racine,
                ROM1=(bytes(ROM), 0o400),
                ROM2=(bytes(ROM), 0o400),
                EROM=(bytes(3 * 1024 * 1024), 0o400),
            )
            bios = Path(contexte.config["bios"])
            self.assertEqual(
                plan.mounts[6:],
                [
                    "-v",
                    f"{bios.with_name('scph-essai.ROM1')}:/bios/bios.rom1:ro",
                    "-v",
                    f"{bios.with_name('scph-essai.ROM2')}:/bios/bios.rom2:ro",
                ],
            )
            self.assertFalse(any("EROM" in valeur for valeur in plan.mounts), plan.mounts)
            self.assertFalse((contexte.emplacement / "bios/bios.erom").exists())

    def test_un_fichier_d_un_autre_nom_n_est_pas_un_compagnon(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine)
            bios = Path(contexte.config["bios"])
            (bios.parent / "autre.NVM").write_bytes(NVM)
            (bios.parent / "scph-essai.bin.NVM").write_bytes(NVM)
            adaptateur.preparer(contexte)
            self.assertFalse((contexte.emplacement / "bios/bios.nvm").exists())

    def test_un_lien_du_dossier_du_bios_n_est_jamais_suivi(self):
        """Le conteneur écrit dans <emplacement>/bios (D36): il peut y laisser un lien
        vers un fichier de l'hôte. L'hôte ne le suit ni pour vider un support, ni pour
        copier le NVM, ni pour descendre dans le dossier."""
        for nom in ("bios", "bios/bios.bin", "bios/bios.rom1", "bios/bios.nvm"):
            with self.subTest(lien=nom), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                contexte = preparation(racine)
                essai.compagnon(Path(contexte.config["bios"]), "NVM", NVM)
                cible = racine / "hote"
                cible.mkdir()
                (cible / "fichier").write_bytes(b"a l'hote")
                lien = contexte.emplacement / nom
                lien.parent.mkdir(parents=True, exist_ok=True)
                lien.symlink_to(cible if nom == "bios" else cible / "fichier")
                if nom == "bios/bios.nvm":
                    # Le NVM est déjà là: rien n'est copié, ni à travers le lien.
                    adaptateur.preparer(contexte)
                elif nom == "bios":
                    # O_DIRECTORY | O_NOFOLLOW sur un lien: le noyau répond ENOTDIR,
                    # pas ELOOP, donc sans le message du socle (descendre).
                    with self.assertRaises(NotADirectoryError):
                        adaptateur.preparer(contexte)
                else:
                    with self.assertRaisesRegex(OSError, emplacement.REFUS):
                        adaptateur.preparer(contexte)
                self.assertEqual(sorted(p.name for p in cible.iterdir()), ["fichier"])
                self.assertEqual((cible / "fichier").read_bytes(), b"a l'hote")
                self.assertTrue(lien.is_symlink())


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
            (
                "lisible par tous",
                {"mode": 0o644},
                None,
                "readable by its owner only (0600 ou 0400)",
            ),
            ("lisible par le groupe", {"mode": 0o440}, None, "(0600 ou 0400)"),
            ("lisible par tous, en lecture seule", {"mode": 0o444}, None, "(0600 ou 0400)"),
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

    def test_un_bios_en_lecture_seule_pour_son_seul_proprietaire_passe(self):
        """Le jumeau du refus: 0400 et 0600 passent. Le message disait « (0600) » seul
        alors que 0400 passait aussi; le labo a fait ses copies en 0444 (essai x00)."""
        for mode in (0o400, 0o600):
            with self.subTest(mode=oct(mode)), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                chemin = essai.bios(racine / "prive", mode=mode)
                erreur, appels, servis, _copies = self.lancer(racine, bios=str(chemin))
                self.assertIsNone(erreur)
                self.assertEqual((appels, len(servis)), ([], 1))

    def test_chaque_compagnon_inutilisable_est_refuse_avant_toute_ecriture(self):
        """Un NVM d'une autre taille serait remplacé en silence par celui de PCSX2
        (CDVD.cpp, cdvdLoadNVRAM lit 1024 octets d'un bloc); un ROM vide est sauté
        (BiosTools.cpp, LoadExtraRom). Le refus vient avant le PCSX2.ini: l'emplacement
        ne garde que son verrou."""
        cas = (
            ("NVM coupé", {"NVM": (NVM[:1000], 0o600)}, "1024"),
            ("NVM trop long", {"NVM": (NVM + b"x", 0o600)}, "1024"),
            ("MEC coupé", {"MEC": (MEC[:3], 0o600)}, "4 bytes"),
            ("NVM lisible par tous", {"NVM": (NVM, 0o644)}, "(0600 ou 0400)"),
            ("ROM1 vide", {"ROM1": (b"", 0o400)}, "ROM1"),
            ("ROM2 au-delà de 4 Mio", {"ROM2": (bytes(4 * 1024 * 1024 + 1), 0o400)}, "4194304"),
            ("deux NVM", {"NVM": (NVM, 0o600), "nvm": (NVM, 0o600)}, "two"),
        )
        for nom, compagnons, message in cas:
            with self.subTest(compagnon=nom), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                config = essai.reglages_essai(racine, FICHE)
                for extension, (contenu, mode) in compagnons.items():
                    essai.compagnon(Path(config["bios"]), extension, contenu, mode)
                (racine / "Budokai.iso").write_bytes(essai.disque())
                erreur, appels, servis, copies = commun.lancer_sans_commande(
                    "ps2", VARIABLE, racine, config, "Budokai.iso", BUDOKAI
                )
                self.assertIn(message, erreur or "")
                self.assertTrue(erreur.startswith("ValueError"), erreur)
                self.assertEqual((appels, servis, copies), ([], [], []))
                slot = emplacement.chemin(config["state"], BUDOKAI, "neuve")
                self.assertEqual([p.name for p in slot.rglob("*")], ["running.lock"])

    def test_un_compagnon_lie_est_refuse(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = essai.reglages_essai(racine, FICHE)
            vrai = racine / "ailleurs.nvm"
            vrai.write_bytes(NVM)
            vrai.chmod(0o600)
            Path(config["bios"]).with_name("scph-essai.NVM").symlink_to(vrai)
            (racine / "Budokai.iso").write_bytes(essai.disque())
            erreur, appels, _servis, _copies = commun.lancer_sans_commande(
                "ps2", VARIABLE, racine, config, "Budokai.iso", BUDOKAI
            )
        self.assertIn("regular file", erreur or "")
        self.assertTrue(erreur.startswith("ValueError"), erreur)
        self.assertEqual(appels, [])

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
                "moteurs.socle.elagage",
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
