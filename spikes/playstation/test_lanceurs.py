"""Les lanceurs PlayStation, avec de faux moteurs: manettes, garde, journaux, reçus, MangoHud.

Aucun conteneur ni émulateur: chaque lanceur tourne sous bash, ses chemins de
conteneur remplacés par des dossiers jetables (NEL3AB_RUN_DATA, NEL3AB_PADS_DIR,
NEL3AB_<MOTEUR>), comme spikes/xbox360/test_xenia_sh.py le fait pour Xenia.
"""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ICI = Path(__file__).resolve().parent
#: Le code de sortie d'un moteur arrêté par le garde: 128 + SIGVTALRM (26).
ARRETE_PAR_LE_GARDE = 154


class Lanceurs(unittest.TestCase):
    def setUp(self):
        self.temporaire = tempfile.TemporaryDirectory()
        self.racine = Path(self.temporaire.name)
        (self.racine / "pads").mkdir()
        # Un ordre que les numéros d'événement ne donnent pas: P1 est event12.
        (self.racine / "pads/devices.json").write_text(
            json.dumps(
                [
                    "/dev/input/event12",
                    "/dev/input/event13",
                    "/dev/input/event9",
                    "/dev/input/event10",
                ]
            )
        )
        self.run_data = self.racine / "run-data"
        self.run_data.mkdir()
        self.bash = shutil.which("bash")
        self.assertIsNotNone(self.bash)

    def tearDown(self):
        self.temporaire.cleanup()

    def faux(self, nom: str, corps: str) -> Path:
        chemin = self.racine / "moteurs" / nom
        chemin.parent.mkdir(exist_ok=True)
        chemin.write_text("#!/bin/sh\n" + corps)
        chemin.chmod(0o755)
        return chemin

    def environ(self, **plus) -> dict:
        return {
            "PATH": os.environ["PATH"],
            "HOME": str(self.run_data / "home"),
            "XDG_RUNTIME_DIR": str(self.racine),
            "NEL3AB_PADS_DIR": str(self.racine / "pads"),
            "NEL3AB_RUN_DATA": str(self.run_data),
            "NEL3AB_BIOS_FICHIER": str(self.racine / "bios.bin"),
            "NEL3AB_CAPTURES_S": "0",
            **plus,
        }

    def lancer(self, script: str, environ: dict, *arguments: str, attente: float = 30):
        """Le lanceur comme supervise.py le lance, avec le code qu'il en rapporte: un
        moteur tué par un signal s'y lit 128 + signal (`wait_game`), pas -signal."""
        # Le script et ses arguments sont ceux du dépôt, pas une entrée extérieure.
        fini = subprocess.run(  # noqa: S603
            [self.bash, str(ICI / script), *arguments],
            env=environ,
            capture_output=True,
            text=True,
            timeout=attente,
            check=False,
        )
        if fini.returncode < 0:
            fini.returncode = 128 - fini.returncode
        return fini

    def journal(self, nom: str, lignes: int) -> list[str]:
        """Le journal horodaté, attendu jusqu'à `lignes` lignes (le garde l'écrit seul)."""
        chemin = self.run_data / nom
        for _ in range(50):
            if chemin.exists() and len(chemin.read_text().splitlines()) >= lignes:
                break
            time.sleep(0.1)
        return chemin.read_text().splitlines()

    def recus(self) -> list[dict]:
        return [
            json.loads(ligne)
            for ligne in (self.run_data / "demarrages.jsonl").read_text().splitlines()
        ]

    # --- PCSX2 ----------------------------------------------------------------------

    def test_pcsx2_recoit_les_places_dans_l_ordre_et_sa_sortie_est_horodatee(self):
        moteur = self.faux(
            "pcsx2-qt",
            'echo "pads=$SDL_JOYSTICK_DEVICE udev=$SDL_JOYSTICK_DISABLE_UDEV '
            'qt=${QT_QPA_PLATFORM:-} args=$*"\n',
        )
        sortie = self.lancer(
            "pcsx2.sh", self.environ(NEL3AB_PCSX2=str(moteur)), "-nogui", "--", "/game/input.iso"
        )
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        attendu = (
            "pads=/dev/input/event12:/dev/input/event13:/dev/input/event9:/dev/input/event10 "
            "udev=1 qt= args=-nogui -- /game/input.iso"
        )
        self.assertIn(attendu, sortie.stdout)
        (ligne,) = self.journal("pcsx2-horodate.log", 1)
        self.assertRegex(ligne, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z \d+\.\d{3} pads=")
        self.assertFalse((self.run_data / "garde.json").exists())

    def test_pcsx2_qui_ouvre_une_boite_de_demarrage_est_arrete_par_le_garde(self):
        """Au labo, la boîte restait ouverte jusqu'à l'arrêt forcé de la salle (30 s)."""
        moteur = self.faux(
            "pcsx2-qt",
            'echo "[    0.0598] ReportErrorAsync: Startup Error: '
            'PCSX2 requires a PlayStation 2 BIOS in order to run."\n'
            "exec sleep 30\n",
        )
        debut = time.monotonic()
        sortie = self.lancer(
            "pcsx2.sh", self.environ(NEL3AB_PCSX2=str(moteur)), "--", "/game/input.iso"
        )
        self.assertLess(time.monotonic() - debut, 15)
        self.assertEqual(sortie.returncode, ARRETE_PAR_LE_GARDE, sortie.stderr)
        etat = json.loads((self.run_data / "garde.json").read_text())
        self.assertIn("PCSX2 requires a PlayStation 2 BIOS", etat["ligne"])
        self.assertEqual(etat["signal"], "SIGVTALRM")
        self.assertIn("garde: moteur arrêté", sortie.stdout)

    #: Les lignes de PCSX2 v2.9.206 au départ du labo (essai x02), sauf le nom du
    #: fichier: seule la troisième est une boîte (QtHost.cpp, Host::ReportErrorAsync).
    MEC = (
        "[    0.3383] Failed to open or read NVRAM at bios.nvm: errno 2: No such file",
        "[    0.3383] Failed to open or read MEC file at bios.nvm: errno 2, creating default.",
        "[    0.3383] ReportErrorAsync: Error: Failed to write MEC file. "
        "Check your BIOS setup/permission settings.",
    )

    def test_pcsx2_note_une_autre_boite_une_fois_sans_arreter_la_partie(self):
        """La boîte MEC du labo est passée sans trace dans 5 essais sur 5, et c'est elle
        qui bloquait l'arrêt de la salle. Le garde la note dans garde.json, une fois même
        si elle revient, et la partie va jusqu'à son propre code de sortie."""
        lignes = [*self.MEC, self.MEC[2].replace("0.3383", "9.1200"), "partie"]
        moteur = self.faux(
            "pcsx2-qt",
            "".join(f"echo '{ligne}'\nsleep 0.1\n" for ligne in lignes) + "exit 0\n",
        )
        sortie = self.lancer("pcsx2.sh", self.environ(NEL3AB_PCSX2=str(moteur)))
        self.assertEqual(sortie.returncode, 0, sortie.stdout + sortie.stderr)
        self.assertIn("partie", sortie.stdout)
        etat = json.loads((self.run_data / "garde.json").read_text())
        self.assertNotIn("signal", etat, "le moteur n'a pas été arrêté")
        (avertissement,) = etat["avertissements"]
        self.assertEqual(avertissement["ligne"], self.MEC[2])
        self.assertEqual(avertissement["source"], "sortie")
        self.assertRegex(avertissement["utc"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z$")

    def test_une_boite_de_demarrage_apres_un_avertissement_arrete_et_garde_les_deux(self):
        moteur = self.faux(
            "pcsx2-qt",
            f"echo '{self.MEC[2]}'\n"
            "sleep 0.2\n"
            'echo "[    0.5000] ReportErrorAsync: Startup Error: Failed to boot."\n'
            "exec sleep 30\n",
        )
        sortie = self.lancer("pcsx2.sh", self.environ(NEL3AB_PCSX2=str(moteur)))
        self.assertEqual(sortie.returncode, ARRETE_PAR_LE_GARDE, sortie.stderr)
        etat = json.loads((self.run_data / "garde.json").read_text())
        self.assertEqual(etat["signal"], "SIGVTALRM")
        self.assertIn("Startup Error", etat["ligne"])
        self.assertEqual([a["ligne"] for a in etat["avertissements"]], [self.MEC[2]])

    def test_le_garde_borne_les_avertissements_qu_il_note(self):
        """Le garde lancé comme le lanceur le lance, sans moteur: garde.json se réécrit
        entier à chaque nouvelle boîte, il en garde seize distinctes et dit qu'il en
        a omis."""
        sleep, python3 = shutil.which("sleep"), shutil.which("python3")
        self.assertIsNotNone(sleep)
        self.assertIsNotNone(python3)
        cible = subprocess.Popen([sleep, "30"])  # noqa: S603 -- le pid que le garde surveille
        self.addCleanup(cible.wait)
        self.addCleanup(cible.kill)
        entree = "".join(f"[ {n}.0] ReportErrorAsync: Error: boîte {n}\n" for n in range(20))
        fini = subprocess.run(  # noqa: S603 -- le garde du dépôt
            [
                python3,
                str(ICI / "garde.py"),
                "--journal",
                str(self.run_data / "horodate.log"),
                "--pid",
                str(cible.pid),
                "--etat",
                str(self.run_data / "garde.json"),
                "--motif",
                "ReportErrorAsync: Startup Error",
                "--avertir",
                "ReportErrorAsync: ",
            ],
            input=entree * 2,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(fini.returncode, 0, fini.stderr)
        etat = json.loads((self.run_data / "garde.json").read_text())
        self.assertEqual(
            [a["ligne"] for a in etat["avertissements"]],
            [f"[ {n}.0] ReportErrorAsync: Error: boîte {n}" for n in range(16)],
        )
        self.assertIs(etat["avertissements_omis"], True)
        self.assertIsNone(cible.poll(), "un avertissement n'arrête rien")

    def test_le_recu_de_pcsx2_dit_quel_nvm_et_quel_mec_ont_demarre(self):
        """Le NVM de l'emplacement au départ: celui du propriétaire la première fois,
        puis celui que PCSX2 a réécrit. Un fichier absent est noté absent."""
        (self.racine / "bios.nvm").write_bytes(b"nvm du proprietaire")
        moteur = self.faux("pcsx2-qt", "true\n")
        sortie = self.lancer("pcsx2.sh", self.environ(NEL3AB_PCSX2=str(moteur)))
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        (recu,) = self.recus()
        empreintes = recu["empreintes"]
        self.assertEqual(
            empreintes["nvm"], hashlib.sha256(b"nvm du proprietaire").hexdigest(), empreintes
        )
        self.assertEqual(
            {nom: empreintes[nom] for nom in ("mec", "rom1", "rom2")},
            {"mec": None, "rom1": None, "rom2": None},
        )

    def test_le_code_de_sortie_du_moteur_passe_tel_quel(self):
        moteur = self.faux("pcsx2-qt", "echo fin\nexit 134\n")
        sortie = self.lancer("pcsx2.sh", self.environ(NEL3AB_PCSX2=str(moteur)))
        self.assertEqual(sortie.returncode, 134)

    def test_un_journal_horodate_qu_on_ne_peut_plus_ecrire_ne_tue_pas_la_partie(self):
        """Disque plein dans l'emplacement: le garde mourait sur l'écriture, et le
        moteur sortait sur 141 (SIGPIPE) à sa ligne suivante (relecture du 2
        décembre 2026). Il abandonne le journal, le dit une fois, et relaie tout.
        Les lignes s'espacent de 0,2 s: chacune arrive seule au garde."""
        self.assertTrue(Path("/dev/full").is_char_device())
        (self.run_data / "pcsx2-horodate.log").symlink_to("/dev/full")
        moteur = self.faux(
            "pcsx2-qt", 'for n in 1 2 3 4 5 6; do echo "ligne $n"; sleep 0.2; done\nexit 7\n'
        )
        sortie = self.lancer("pcsx2.sh", self.environ(NEL3AB_PCSX2=str(moteur)))
        self.assertEqual(sortie.returncode, 7, sortie.stdout + sortie.stderr)
        self.assertEqual(
            [ligne for ligne in sortie.stdout.splitlines() if ligne.startswith("ligne ")],
            [f"ligne {n}" for n in range(1, 7)],
        )
        self.assertEqual(sortie.stdout.count("garde: journal horodaté abandonné"), 1)

    def test_le_journal_horodate_d_hier_est_range_avant_chaque_depart(self):
        """Le garde l'ouvrait en ajout, et rien ne le rangeait: il grossissait à
        chaque départ, 9,4 Mo pour une partie de 335 s au labo (essai x02). Il
        est rangé comme le journal propre du moteur (`tourner`)."""
        moteur = self.faux("pcsx2-qt", 'echo "partie $NEL3AB_NUMERO"\n')
        journal = self.run_data / "pcsx2-horodate.log"
        for numero in range(3):
            environ = self.environ(NEL3AB_PCSX2=str(moteur), NEL3AB_NUMERO=str(numero))
            sortie = self.lancer("pcsx2.sh", environ)
            self.assertEqual(sortie.returncode, 0, sortie.stderr)
            lignes = self.journal("pcsx2-horodate.log", 1)
            # Ce départ seul: rien des départs d'avant.
            self.assertEqual([ligne.split(" ", 2)[2] for ligne in lignes], [f"partie {numero}"])
            os.utime(journal, (1_700_000_000 + numero, 1_700_000_000 + numero))
        gardes = sorted((self.run_data / "journaux").glob("*-pcsx2-horodate.log"))
        self.assertEqual([g.read_text().rsplit(" ", 1)[-1] for g in gardes], ["0\n", "1\n"], gardes)
        self.assertRegex(gardes[0].name, r"^\d{8}T\d{6}\.\d{9}Z-pcsx2-horodate\.log$")

    def test_pcsx2_sous_xwayland_passe_qt_en_xcb_et_refuse_sans_display(self):
        moteur = self.faux("pcsx2-qt", 'echo "qt=$QT_QPA_PLATFORM session=$XDG_SESSION_TYPE"\n')
        environ = self.environ(NEL3AB_PCSX2=str(moteur), NEL3AB_SWAY_X11="1")
        sans = self.lancer("pcsx2.sh", environ)
        self.assertNotEqual(sans.returncode, 0)
        self.assertIn("DISPLAY", sans.stderr)
        self.assertNotIn("qt=", sans.stdout)
        avec = self.lancer("pcsx2.sh", {**environ, "DISPLAY": ":0"})
        self.assertIn("qt=xcb session=x11", avec.stdout)

    # --- RPCS3 ----------------------------------------------------------------------

    def rpcs3(self, corps: str) -> dict:
        moteur = self.faux("rpcs3", corps)
        config = self.run_data / "home/.config/rpcs3"
        (config / "dev_flash/vsh/etc").mkdir(parents=True)
        (config / "dev_flash/vsh/etc/version.txt").write_text("release:04.9300:\nbuild:68500\n")
        (config / "config.yml").write_text(
            "Video:\n  Renderer: Vulkan\n  Shader Mode: Async Recompiler (multi-threaded)\n"
        )
        return self.environ(NEL3AB_RPCS3=str(moteur))

    def test_rpcs3_dont_le_journal_ecrit_une_erreur_fatale_est_arrete_par_le_garde(self):
        """Une fenêtre « Fatal Error » d'un autre processus ne s'est jamais fermée au
        labo: la salle a été tuée au bout de 30 s (essai d1). RPCS3 l'écrit dans son
        propre journal, pas sur sa sortie: le garde suit le fichier."""
        environ = self.rpcs3(
            'mkdir -p "$HOME/.cache/rpcs3"\n'
            'printf "\\357\\273\\277RPCS3 v0.0.44\\n" > "$HOME/.cache/rpcs3/RPCS3.log"\n'
            "sleep 0.3\n"
            'printf "\\302\\267F 0:00:01.068730 {TID: 60} SYS: \\nSegfault executing location\\n" '
            '>> "$HOME/.cache/rpcs3/RPCS3.log"\n'
            "exec sleep 30\n"
        )
        sortie = self.lancer("rpcs3.sh", environ, "--no-gui", "/game/input.iso")
        self.assertEqual(sortie.returncode, ARRETE_PAR_LE_GARDE, sortie.stderr)
        etat = json.loads((self.run_data / "garde.json").read_text())
        self.assertTrue(etat["ligne"].startswith("·F 0:00:01.068730"), etat)
        self.assertTrue(etat["source"].endswith("RPCS3.log"), etat)

    def test_rpcs3_sans_erreur_fatale_va_jusqu_au_bout(self):
        """Le jumeau: une erreur ordinaire (·E) ne fait rien arrêter. Le faux écrit
        aussi la configuration appliquée, comme chaque RPCS3 du labo: sans elle,
        le garde dirait qu'il n'a pas pu vérifier le mode de shaders."""
        environ = self.rpcs3(
            self.journal_rpcs3("Async Recompiler (multi-threaded)")
            + 'printf "\\302\\267E 0:00:00.090504 SYS: Failed to open something\\n" '
            '>> "$HOME/.cache/rpcs3/RPCS3.log"\n'
            "sleep 0.5\n"
        )
        sortie = self.lancer("rpcs3.sh", environ, "/game/input.iso")
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        self.assertFalse((self.run_data / "garde.json").exists())

    def test_rpcs3_qui_rate_son_demarrage_est_arrete(self):
        environ = self.rpcs3(
            'mkdir -p "$HOME/.cache/rpcs3"\n'
            "echo \"·E 0:00:00.090524 SYS: Booting '/game/absent.elf' with cli argument failed: "
            'reason: Invalid file or folder" > "$HOME/.cache/rpcs3/RPCS3.log"\n'
            "exec sleep 30\n"
        )
        sortie = self.lancer("rpcs3.sh", environ, "/game/absent.elf")
        self.assertEqual(sortie.returncode, ARRETE_PAR_LE_GARDE, sortie.stderr)

    def test_le_journal_d_hier_survit_a_la_relance_et_les_plus_anciens_partent(self):
        """Le 30 novembre 2026, chaque relance de Smash a réécrit le journal de la
        précédente. Le lanceur range l'ancien journal sous son heure, et en garde huit."""
        environ = self.rpcs3("echo partie\n")
        journal = self.run_data / "home/.cache/rpcs3/RPCS3.log"
        journal.parent.mkdir(parents=True)
        for numero in range(10):
            journal.write_text(f"partie {numero}\n")
            os.utime(journal, (1_700_000_000 + numero, 1_700_000_000 + numero))
            sortie = self.lancer("rpcs3.sh", environ)
            self.assertEqual(sortie.returncode, 0, sortie.stderr)
        gardes = sorted((self.run_data / "journaux").glob("*-RPCS3.log"))
        self.assertEqual(len(gardes), 8)
        self.assertEqual([g.read_text() for g in gardes], [f"partie {n}\n" for n in range(2, 10)])
        self.assertRegex(gardes[0].name, r"^\d{8}T\d{6}\.\d{9}Z-RPCS3\.log$")

    def test_le_recu_dit_quel_moteur_et_quels_reglages_ont_demarre(self):
        environ = self.rpcs3("true\n")
        sortie = self.lancer("rpcs3.sh", environ)
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        (recu,) = self.recus()
        self.assertEqual(recu["moteur"], "rpcs3")
        self.assertRegex(recu["executable_sha256"], r"^[0-9a-f]{64}$")
        self.assertIn("Shader Mode: Async Recompiler (multi-threaded)", recu["textes"]["config"])
        self.assertEqual(recu["lignes"]["firmware"], "release:04.9300:")
        self.assertEqual(recu["affichage"], "wayland")
        self.assertIs(recu["mangohud"], False)
        self.assertEqual(len(recu["manettes"]), 4)
        self.assertIsNone(recu["empreintes"]["manettes"], "un fichier absent est noté absent")
        # Le jumeau des réglages du jeu: sans eux, ni texte, ni ligne attendue.
        self.assertNotIn("jeu", recu["textes"])

    # --- Le mode de shaders que RPCS3 applique (D10 et D72) -------------------------

    #: Le début de RPCS3.log et sa configuration appliquée, lignes du labo du
    #: 2 au 3 décembre 2026 (essai b1, 0,108674 s après le départ), réduites à la
    #: section Video. Les trois modes viennent des essais b1, a1-cube-wayland et
    #: s2-m2-r1.
    def journal_rpcs3(self, *modes: str, attente: float = 0.0, avant: tuple[str, ...] = ()) -> str:
        """Un faux RPCS3 qui écrit les lignes `avant`, puis une configuration
        appliquée par mode, puis vit `attente` secondes: une partie relancée par
        le jeu en écrit une autre."""
        corps = [
            'mkdir -p "$HOME/.cache/rpcs3"',
            'printf "\\357\\273\\277RPCS3 v0.0.44-20683-26c0f450 Alpha | master\\n" '
            '> "$HOME/.cache/rpcs3/RPCS3.log"',
        ]
        for ligne in avant:
            corps += ["sleep 0.1", f"printf '%s\\n' '{ligne}' >> \"$HOME/.cache/rpcs3/RPCS3.log\""]
        for mode in modes:
            corps += [
                "sleep 0.2",
                "printf '%s\\n' '\u00b7! 0:00:00.108674 SYS: Used configuration:' 'Video:' "
                "'  Renderer: Vulkan' '  Resolution: 1280x720' "
                f"'  Shader Mode: {mode}' '  Shader Precision: High' "
                '>> "$HOME/.cache/rpcs3/RPCS3.log"',
            ]
        corps.append(f"sleep {attente + 0.4}")
        return "\n".join(corps) + "\n"

    def garde(self) -> dict:
        chemin = self.run_data / "garde.json"
        return json.loads(chemin.read_text()) if chemin.exists() else {}

    def test_rpcs3_qui_applique_l_interpreteur_est_signale_sans_arreter_la_partie(self):
        """Le 2 décembre 2026, ce mode a bloqué la carte partagée six fois sur six
        (D72). L'adaptateur écrit « Async Recompiler (multi-threaded) » à chaque
        départ; une configuration propre au jeu, ou un RPCS3 qui ne reconnaît plus
        la valeur, appliquerait autre chose sans que personne le lise."""
        environ = self.rpcs3("true\n")
        for mode in ("Async Recompiler with Shader Interpreter", "Shader Interpreter only"):
            with self.subTest(mode=mode):
                self.faux("rpcs3", self.journal_rpcs3(mode))
                sortie = self.lancer("rpcs3.sh", environ, "/game/input.iso")
                self.assertEqual(sortie.returncode, 0, sortie.stderr)
                (avertissement,) = self.garde()["avertissements"]
                self.assertEqual(avertissement["ligne"], f"  Shader Mode: {mode}")
                self.assertEqual(avertissement["reglage"], "Shader Mode")
                self.assertEqual(avertissement["lu"], mode)
                self.assertEqual(avertissement["attendu"], "Async Recompiler (multi-threaded)")
                self.assertTrue(avertissement["source"].endswith("RPCS3.log"))
                self.assertNotIn("signal", self.garde())
                (ligne,) = [un for un in sortie.stdout.splitlines() if "Shader Mode" in un]
                self.assertEqual(
                    ligne,
                    f"garde: RPCS3 applique « Shader Mode: {mode} » au lieu de "
                    "« Async Recompiler (multi-threaded) »: risque de blocage de la carte "
                    "graphique partagée (ADR D72)",
                )
                (self.run_data / "garde.json").unlink()

    def test_rpcs3_qui_applique_le_bon_mode_ne_dit_rien(self):
        """Le jumeau: la ligne du labo, telle quelle."""
        environ = self.rpcs3(self.journal_rpcs3("Async Recompiler (multi-threaded)"))
        sortie = self.lancer("rpcs3.sh", environ, "/game/input.iso")
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        self.assertFalse((self.run_data / "garde.json").exists())
        self.assertNotIn("Shader Mode", sortie.stdout)

    def test_le_mode_se_verifie_sur_toute_la_partie(self):
        """Une partie que le jeu relance réapplique sa configuration: la seconde
        compte autant que la première."""
        environ = self.rpcs3(
            self.journal_rpcs3(
                "Async Recompiler (multi-threaded)", "Async Recompiler with Shader Interpreter"
            )
        )
        sortie = self.lancer("rpcs3.sh", environ, "/game/input.iso")
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        (avertissement,) = self.garde()["avertissements"]
        self.assertEqual(avertissement["lu"], "Async Recompiler with Shader Interpreter")

    def test_un_depart_sans_ligne_de_mode_se_signale_pendant_la_partie(self):
        """Le labo l'a lue 0,088 à 0,137 s après chaque départ (40 journaux). Sans
        elle dans le délai, rien ne dit quel mode tourne: le garde le dit, la partie
        continue."""
        environ = self.rpcs3(self.journal_rpcs3(attente=2.0))
        environ["NEL3AB_RPCS3_MODE_S"] = "0.5"
        sortie = self.lancer("rpcs3.sh", environ, "/game/input.iso")
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        (avertissement,) = self.garde()["avertissements"]
        self.assertEqual(avertissement["reglage"], "Shader Mode")
        self.assertIsNone(avertissement["lu"])
        self.assertEqual(avertissement["ligne"], "aucune ligne « Shader Mode » en 0.5 s")
        (ligne,) = [un for un in sortie.stdout.splitlines() if "Shader Mode" in un]
        self.assertEqual(
            ligne,
            "garde: RPCS3 n'a écrit aucune ligne « Shader Mode » en 0.5 s: le mode de "
            "shaders appliqué n'est pas vérifié (ADR D72)",
        )

    def test_un_moteur_fini_avant_sa_ligne_de_mode_le_dit_aussi(self):
        """Un départ raté avant la configuration: rien n'a été vérifié, et le délai
        n'a pas eu le temps de courir."""
        environ = self.rpcs3('echo "partie courte"\n')
        sortie = self.lancer("rpcs3.sh", environ, "/game/input.iso")
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        (avertissement,) = self.garde()["avertissements"]
        self.assertEqual(
            avertissement["ligne"], "aucune ligne « Shader Mode » avant la fin du moteur"
        )

    # --- Les réglages du jeu que la salle écrit (D75) ----------------------------------

    #: Le texte que l'adaptateur écrit pour Black Ops II, sa ligne au départ et
    #: celle du passage à un autre programme (System.cpp:1794 et 1826 de la
    #: 26c0f450, au format des lignes « SYS: » du labo).
    BO2 = (
        "Core:\n  SPU Block Size: Safe\n"
        "Video:\n  Accurate ZCULL stats: false\n  Relaxed ZCULL Sync: false\n"
    )
    GLOBAL = (
        "\u00b7! 0:00:00.078103 SYS: Applying global config: "
        "/run-data/home/.config/rpcs3/config.yml"
    )

    def appliquee(self, mode: str, chemin: str) -> str:
        return f"\u00b7! 0:00:00.088403 SYS: Applying {mode} config: {chemin}"

    def salle_du_jeu(self, corps_avant: tuple[str, ...]) -> tuple[dict, str]:
        """L'environnement d'une salle qui a écrit les réglages de Black Ops II, et
        un faux RPCS3 qui écrit `corps_avant` puis le bon mode de shaders."""
        jeu = self.run_data / "home/.config/rpcs3/custom_configs/config_BLES01717.yml"
        environ = self.rpcs3("true\n")
        jeu.parent.mkdir(parents=True)
        jeu.write_text(self.BO2)
        environ["NEL3AB_RPCS3_REGLAGES_DU_JEU"] = str(jeu)
        avant = tuple(ligne.replace("@JEU@", str(jeu)) for ligne in corps_avant)
        self.faux("rpcs3", self.journal_rpcs3("Async Recompiler (multi-threaded)", avant=avant))
        return environ, str(jeu)

    def test_rpcs3_qui_applique_les_reglages_du_jeu_ne_dit_rien(self):
        """La ligne de départ, puis celle de t6mp_ps3f.self (exitspawn): le même
        fichier. La ligne du config.yml global n'est pas celle des réglages du jeu."""
        environ, _jeu = self.salle_du_jeu(
            (self.GLOBAL, self.appliquee("custom", "@JEU@"), self.appliquee("continuous", "@JEU@"))
        )
        sortie = self.lancer("rpcs3.sh", environ, "/game/input.iso")
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        self.assertEqual(self.garde(), {})
        (recu,) = self.recus()
        self.assertEqual(recu["textes"]["jeu"], self.BO2)

    def test_rpcs3_sans_la_ligne_des_reglages_du_jeu_le_dit_sans_arreter(self):
        environ, jeu = self.salle_du_jeu((self.GLOBAL,))
        sortie = self.lancer("rpcs3.sh", environ, "/game/input.iso")
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        etat = self.garde()
        self.assertNotIn("signal", etat)
        (avertissement,) = etat["avertissements"]
        self.assertEqual(avertissement["reglage"], "Applying custom config")
        self.assertIsNone(avertissement["lu"])
        self.assertEqual(avertissement["attendu"], jeu)
        (ligne,) = [un for un in sortie.stdout.splitlines() if "custom config" in un]
        self.assertEqual(
            ligne,
            "garde: RPCS3 n'a écrit aucune ligne « Applying custom config » avant la fin du "
            "moteur: les réglages du jeu que la salle a écrits ne sont pas vérifiés (ADR D75)",
        )

    def test_rpcs3_qui_applique_un_autre_fichier_le_dit(self):
        """Le fichier `<jeu>.yml` passe avant custom_configs (System.cpp:1813-1817): un
        autre chemin au départ, ou au passage à un autre programme, est noté."""
        for avant in (
            (self.appliquee("custom", "/game/input.iso.yml"),),
            (self.appliquee("custom", "@JEU@"), self.appliquee("continuous", "/autre.yml")),
        ):
            with self.subTest(avant=avant):
                # Un emplacement neuf par cas: le faux RPCS3 et son firmware s'y recréent.
                shutil.rmtree(self.run_data)
                self.run_data.mkdir()
                environ, jeu = self.salle_du_jeu(avant)
                sortie = self.lancer("rpcs3.sh", environ, "/game/input.iso")
                self.assertEqual(sortie.returncode, 0, sortie.stderr)
                (avertissement,) = self.garde()["avertissements"]
                autre = avant[-1].rsplit(": ", 1)[1]
                self.assertEqual(avertissement["lu"], autre)
                self.assertEqual(avertissement["attendu"], jeu)
                (ligne,) = [un for un in sortie.stdout.splitlines() if "custom config" in un]
                self.assertEqual(
                    ligne,
                    f"garde: RPCS3 applique « Applying custom config: {autre} » au lieu de "
                    f"« {jeu} »: les réglages du jeu ne sont pas ceux que la salle a écrits "
                    "(ADR D75)",
                )

    # --- L'atelier LittleBigPlanet en ligne (D81) ------------------------------------

    #: Les lignes de RPCS3 0.0.44-20683 aux labos lbp-niveaux du 6 décembre 2026: les deux
    #: entrées appliquées du correctif (s3c), la connexion à RPCN (s3c), le même compte
    #: déjà connecté ailleurs (d2), et une salle sans route (n4).
    COMBINE = (
        "\u00b7S 0:00:00.821240 PAT: Applied patch (hash='PPU-4ff9503c80ff356080c96f382889"
        "0906073b8e43', description='Patchwork Combined Patch', author='HugeSpaceship "
        "contributors', patch_version='1.0', file_version='1.2') (<- 37)"
    )
    SERVEUR = (
        "\u00b7S 0:00:00.821243 PAT: Applied patch (hash='PPU-4ff9503c80ff356080c96f382889"
        "0906073b8e43', description='Serveur labo', author='Bonsai Team (Autogenerated by "
        "Patchwork), URL changed for the lab', patch_version='1.0', file_version='1.2') (<- 2)"
    )
    CONNECTE = (
        "\u00b7S 0:00:18.901742 {TID: 83} rpcn: You are now logged in RPCN(essai-a | essai-a)!"
    )
    REFUSE = (
        "\u00b7E 0:00:18.303700 {PPU[0x1000001] Thread (bringup) [HLE:0x00985f44, "
        "LR:0x000f364c]} rpcn: RPCN login attempt failed!"
    )
    SANS_ROUTE = "\u00b7E 0:00:00.336929 NPHandler: Failed to discover ethernet or ip address!"
    #: Services arrêtés, réseau du jeu resté (y1 du labo final, 7 décembre 2026).
    INJOIGNABLE = (
        "\u00b7E 0:01:35.961590 {PPU[0x1000001] Thread (bringup) [HLE:0x00985f44, "
        "LR:0x000f364c]} rpcn: Connection to RPCN Failed!"
    )

    def salle_lbp(
        self,
        lignes: tuple[str, ...],
        en_ligne: bool = True,
        delai: str | None = "0.5",
        delai_rpcn: str | None = "0.5",
    ):
        """Un faux RPCS3 qui écrit son en-tête, `lignes`, puis le bon mode de shaders, et vit
        une seconde. Les lignes passent par un fichier: elles portent des apostrophes."""
        environ = self.rpcs3("true\n")
        source = self.racine / "lignes.log"
        source.write_text("".join(ligne + "\n" for ligne in lignes), encoding="utf-8")
        corps = self.journal_rpcs3("Async Recompiler (multi-threaded)", attente=0.6).splitlines()
        corps.insert(2, f'cat "{source}" >> "$HOME/.cache/rpcs3/RPCS3.log"')
        self.faux("rpcs3", "\n".join(corps) + "\n")
        if en_ligne:
            environ["NEL3AB_RPCS3_EN_LIGNE"] = "1"
        if delai is not None:
            environ["NEL3AB_RPCS3_MODE_S"] = delai
        if delai_rpcn is not None:
            environ["NEL3AB_RPCS3_RPCN_S"] = delai_rpcn
        return environ

    def test_une_salle_en_ligne_corrigee_et_connectee_ne_dit_rien(self):
        environ = self.salle_lbp((self.COMBINE, self.SERVEUR, self.CONNECTE))
        sortie = self.lancer("rpcs3.sh", environ, "/game/input.iso")
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        self.assertEqual(self.garde(), {})
        self.assertNotIn("essai-a", sortie.stdout)

    def test_sans_l_entree_du_serveur_le_correctif_est_dit_sans_arreter(self):
        """L'entrée combinée seule ne fait pas joindre le serveur local: le garde le dit,
        la partie continue."""
        environ = self.salle_lbp((self.COMBINE, self.CONNECTE))
        sortie = self.lancer("rpcs3.sh", environ, "/game/input.iso")
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        etat = self.garde()
        self.assertNotIn("signal", etat)
        self.assertIn("avertissements", etat, "le garde n'a rien dit du correctif")
        (avertissement,) = etat["avertissements"]
        self.assertEqual(avertissement["reglage"], "Correctif")
        self.assertIsNone(avertissement["lu"])
        (ligne,) = [un for un in sortie.stdout.splitlines() if "Correctif" in un]
        self.assertEqual(
            ligne,
            "garde: RPCS3 n'a écrit aucune ligne « Correctif » en 0.5 s: le correctif du "
            "serveur local n'est pas appliqué: le jeu ne joindra pas le serveur local (ADR D81)",
        )

    def test_un_echec_de_rpcn_est_dit_tout_de_suite_sans_nom_de_compte(self):
        """Le même compte dans une autre salle (d2) ou aucune route (n4): noté à la ligne
        même, sans attendre le délai d'une minute."""
        for ligne, lu in (
            (self.REFUSE, "RPCN login attempt failed"),
            (self.SANS_ROUTE, "Failed to discover ethernet or ip address"),
            (self.INJOIGNABLE, "Connection to RPCN Failed"),
        ):
            with self.subTest(lu=lu):
                # Un emplacement neuf par cas: le faux RPCS3 et son firmware s'y recréent.
                shutil.rmtree(self.run_data)
                self.run_data.mkdir()
                environ = self.salle_lbp(
                    (self.COMBINE, self.SERVEUR, ligne), delai=None, delai_rpcn=None
                )
                sortie = self.lancer("rpcs3.sh", environ, "/game/input.iso")
                self.assertEqual(sortie.returncode, 0, sortie.stderr)
                (avertissement,) = self.garde()["avertissements"]
                self.assertEqual(
                    (avertissement["reglage"], avertissement["lu"], avertissement["attendu"]),
                    ("RPCN", lu, "You are now logged in RPCN"),
                )
                self.assertIn(
                    "la connexion à RPCN a échoué: la salle joue hors ligne", sortie.stdout
                )

    def test_sans_connexion_dans_le_delai_le_garde_le_dit(self):
        environ = self.salle_lbp((self.COMBINE, self.SERVEUR))
        sortie = self.lancer("rpcs3.sh", environ, "/game/input.iso")
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        (avertissement,) = self.garde()["avertissements"]
        self.assertEqual((avertissement["reglage"], avertissement["lu"]), ("RPCN", None))
        self.assertIn(
            "garde: RPCS3 n'a écrit aucune ligne « RPCN » en 0.5 s: aucune connexion à RPCN "
            "lue: la salle joue hors ligne, ou son premier départ compile encore (ADR D81)",
            sortie.stdout,
        )

    def test_la_connexion_a_rpcn_a_son_propre_delai(self):
        """Au premier départ d'un emplacement qui compile, la connexion vient à 1:08 ou 3:08
        (labo final): elle n'est pas comptée au délai commun. Le jumeau: le correctif, lui,
        l'est toujours. Sans NEL3AB_RPCS3_RPCN_S, le lanceur donne 300 s."""
        environ = self.salle_lbp((self.COMBINE,), delai="0.5", delai_rpcn=None)
        sortie = self.lancer("rpcs3.sh", environ, "/game/input.iso")
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        self.assertIn("aucune ligne « Correctif » en 0.5 s", sortie.stdout)
        self.assertNotIn("aucune ligne « RPCN » en 0.5 s", sortie.stdout)
        self.assertIn("aucune ligne « RPCN » avant la fin du moteur", sortie.stdout)
        self.assertIn('"${NEL3AB_RPCS3_RPCN_S:-300}"', (ICI / "rpcs3.sh").read_text())

    def test_le_jumeau_une_salle_hors_ligne_ne_verifie_ni_correctif_ni_rpcn(self):
        """Sans NEL3AB_RPCS3_EN_LIGNE (toute salle PS3 sauf LittleBigPlanet en ligne), rien
        n'est attendu: aucune de ces lignes n'est un manque."""
        environ = self.salle_lbp((), en_ligne=False)
        sortie = self.lancer("rpcs3.sh", environ, "/game/input.iso")
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        self.assertEqual(self.garde(), {})

    # --- MangoHud -------------------------------------------------------------------

    def test_mangohud_seulement_sur_demande_et_par_son_lanceur(self):
        moteur = self.faux(
            "shadps4",
            'echo "mango=${MANGOHUD:-} preload=${LD_PRELOAD:-} conf=${MANGOHUD_CONFIG:-}"\n',
        )
        sans = self.lancer("shadps4.sh", self.environ(NEL3AB_SHADPS4=str(moteur)))
        self.assertIn("mango= preload= conf=", sans.stdout)
        lanceur = self.faux(
            "mangohud",
            'export MANGOHUD=1 LD_PRELOAD=/usr/lib/mangohud/libMangoHud.so\nexec "$@"\n',
        )
        avec = self.lancer(
            "shadps4.sh",
            self.environ(
                NEL3AB_SHADPS4=str(moteur),
                NEL3AB_MANGOHUD="1",
                NEL3AB_MANGOHUD_LANCEUR=str(lanceur),
            ),
        )
        self.assertEqual(avec.returncode, 0, avec.stderr)
        self.assertIn(
            "mango=1 preload=/usr/lib/mangohud/libMangoHud.so conf=no_display,", avec.stdout
        )
        self.assertIn(f"output_folder={self.run_data}/performance", avec.stdout)
        self.assertIs(self.recus()[-1]["mangohud"], True)

    # --- shadPS4 --------------------------------------------------------------------

    def test_shadps4_recoit_les_places_dans_l_ordre_et_range_son_journal(self):
        moteur = self.faux("shadps4", 'echo "pads=$SDL_JOYSTICK_DEVICE args=$*"\n')
        journal = self.run_data / "xdg/shadPS4/log/shad_log.txt"
        journal.parent.mkdir(parents=True)
        journal.write_text("partie d'hier\n")
        environ = self.environ(NEL3AB_SHADPS4=str(moteur), XDG_DATA_HOME=str(self.run_data / "xdg"))
        sortie = self.lancer("shadps4.sh", environ, "--fullscreen", "true", "/game/input")
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        self.assertIn(
            "pads=/dev/input/event12:/dev/input/event13:/dev/input/event9:/dev/input/event10 "
            "args=--fullscreen true /game/input",
            sortie.stdout,
        )
        self.assertFalse(journal.exists())
        (garde,) = (self.run_data / "journaux").glob("*-shad_log.txt")
        self.assertEqual(garde.read_text(), "partie d'hier\n")


if __name__ == "__main__":
    unittest.main()
