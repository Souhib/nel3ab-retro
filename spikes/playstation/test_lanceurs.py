"""Les lanceurs PlayStation, avec de faux moteurs: manettes, garde, journaux, reçus, MangoHud.

Aucun conteneur ni émulateur: chaque lanceur tourne sous bash, ses chemins de
conteneur remplacés par des dossiers jetables (NEL3AB_RUN_DATA, NEL3AB_PADS_DIR,
NEL3AB_<MOTEUR>), comme spikes/xbox360/test_xenia_sh.py le fait pour Xenia.
"""

import contextlib
import hashlib
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ICI = Path(__file__).resolve().parent
#: Les outils de la salle, montés en /probe: le suiveur des places (ADR D85) y vit.
SONDE = ICI.parent / "switch-room"
#: Le suiveur lui-même, pour dater un processus comme il date son fils (« PID DEPART »).
_spec = importlib.util.spec_from_file_location(
    "manettes_branchees", SONDE / "manettes_branchees.py"
)
suiveur_des_places = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(suiveur_des_places)
#: Le code de sortie d'un moteur arrêté par le garde: 128 + SIGVTALRM (26).
ARRETE_PAR_LE_GARDE = 154
#: Le code d'un lanceur SDL dont le suiveur des liens n'est pas en place (commun.sh).
MANETTES_REFUSEES = 150

#: Un faux RPCS3 qui lie et suit ses manettes comme RPCS3 0.0.44-20683-26c0f450 au labo
#: du mécanisme (7 décembre 2026). À son `Init`, chaque nœud lisible est lié; un nœud
#: illisible ne l'est JAMAIS ensuite (« bindPadToDevice failed », jumeau rouge E0).
#: Ensuite, une manette liée dont le nœud devient illisible se débranche, et se rebranche
#: quand il redevient lisible (`access(R_OK)` à chaque passage, ici toutes les 20 ms).
#: Ses lignes sont celles de RPCS3.log du labo. Les ordres du test arrivent par le
#: fichier FAUX_ORDRES: « exitspawn » (`_sys_process_exit2(`, « Stopping emulator »,
#: puis un nouvel `Init` 1,206 s plus tard, l'écart de Black Ops II en production), ou
#: « fin ». Sans ordre de fin en 60 s, il sort sur 1.
FAUX_RPCS3 = r"""
import json, os, time
from pathlib import Path

journal = Path(os.environ["HOME"]) / ".cache/rpcs3/RPCS3.log"
ordres = Path(os.environ["FAUX_ORDRES"])
pads = Path(os.environ["NEL3AB_PADS_DIR"])
racine = Path(os.environ["NEL3AB_DEV_RACINE"])
noeuds = [racine / n.lstrip("/") for n in json.loads((pads / "devices.json").read_text())]
debut = time.monotonic()


def heure():
    s = time.monotonic() - debut
    return f"0:{int(s // 60):02d}:{s % 60:09.6f}"


def ecrire(*lignes):
    with journal.open("a", encoding="utf-8") as f:
        for ligne in lignes:
            f.write(ligne + "\n")


def init():
    ecrire(f"\u00b7! {heure()} {{Pad Thread}} Input: Using input configuration: "
           "'' (override='salle')")
    lies = {}
    for i, n in enumerate(noeuds):
        if os.access(n, os.R_OK):
            lies[i] = True
        else:
            ecrire(f"\u00b7W {heure()} {{Pad Thread}} evdev: evdev add_device in bindPadToDevice "
                   f"failed for device nel3ab essai P{i + 1}")
    for i in lies:
        # La vraie ligne de chaque départ (pas de capteur de mouvement), que le garde ne
        # doit pas prendre pour une place non liée.
        ecrire(f"\u00b7W {heure()} {{Pad Thread}} evdev: evdev add_motion_device in "
               f"bindPadToDevice failed for device nel3ab essai P{i + 1}")
    for i in lies:
        ecrire(f"\u00b7S {heure()} {{Pad Thread}} Input: Evdev device {i} connected")
    return lies


journal.parent.mkdir(parents=True, exist_ok=True)
journal.write_text("\ufeffRPCS3 v0.0.44-20683-26c0f450 Alpha | master\n", encoding="utf-8")
ecrire(f"\u00b7! {heure()} SYS: Used configuration:", "Video:",
       "  Shader Mode: Async Recompiler (multi-threaded)", "Input/Output:",
       "  Keep pads connected: false")
time.sleep(float(os.environ.get("FAUX_INIT_S", "0.3")))
lies = init()
while time.monotonic() - debut < 60:
    ordre = ordres.read_text().strip() if ordres.exists() else ""
    if ordre == "fin":
        ecrire(f"\u00b7! {heure()} SYS: Stopping emulator...")
        raise SystemExit(0)
    if ordre == "exitspawn":
        ordres.write_text("")
        ecrire(f"\u00b7W {heure()} {{PPU[0x1000000] Thread (main_thread) [liblv2: 0x026d0dd4]}} "
               "sys_process: _sys_process_exit2(status=0, arg=*0x10010390, arg_size=0x1080, "
               "arg4=0x10000000)",
               f"\u00b7! {heure()} SYS: Stopping emulator...")
        time.sleep(1.206)
        lies = init()
    for i, branchee in list(lies.items()):
        lisible = os.access(noeuds[i], os.R_OK)
        if branchee and not lisible:
            ecrire(f"\u00b7E {heure()} {{Pad Thread}} evdev: Joystick /dev/input/{noeuds[i].name} "
                   "is not present or accessible anymore",
                   f"\u00b7E {heure()} {{Pad Thread}} Input: Evdev device {i} disconnected")
            lies[i] = False
        elif lisible and not branchee:
            ecrire(f"\u00b7S {heure()} {{Pad Thread}} evdev: Opened joystick: "
                   f"'nel3ab essai P{i + 1}'",
                   f"\u00b7S {heure()} {{Pad Thread}} Input: Evdev device {i} connected")
            lies[i] = True
    time.sleep(0.02)
raise SystemExit(1)
"""

#: Un faux moteur SDL (shadPS4 ou Xenia): il écrit les liens qu'il trouve dans son
#: /dev/input au départ, comme la SDL les verrait en s'ouvrant, puis attend « fin ».
FAUX_SDL = """\
printf 'liens='
for lien in "$NEL3AB_DEV_RACINE"/dev/input/*; do
    [ -L "$lien" ] && printf '%s>%s ' "${lien##*/}" "$(readlink "$lien")"
done
echo
n=0
while [ "$n" -lt 1200 ]; do
    [ "$(cat "$FAUX_ORDRES" 2>/dev/null)" = fin ] && exit 0
    sleep 0.05
    n=$((n + 1))
done
exit 1
"""


def attendre(condition, quoi: str, delai: float = 15.0):
    """`condition()` vraie dans le délai, ou l'échec qui dit ce qui manquait."""
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        valeur = condition()
        if valeur:
            return valeur
        time.sleep(0.05)
    raise AssertionError(f"pas vu en {delai:g} s: {quoi}")


def suiveurs_vivants(racine: Path) -> list[int]:
    """Les suiveurs lancés pour CET essai: leur ligne de commande nomme son dossier jetable."""
    marque = str(racine).encode()
    trouves = []
    for entree in Path("/proc").iterdir():
        if not entree.name.isdigit():
            continue
        try:
            ligne = (entree / "cmdline").read_bytes()
        except OSError:
            continue
        if b"manettes_branchees.py" in ligne and marque in ligne:
            trouves.append(int(entree.name))
    return trouves


def attendre_les_suiveurs(racine: Path, delai: float = 10.0) -> None:
    """Le fils du suiveur vit jusqu'à la fin du moteur, puis rebranche tout et sort: le
    dossier jetable ne s'efface qu'après lui."""
    attendre(lambda: not suiveurs_vivants(racine), "la fin des suiveurs", delai)


def arreter_la_partie(lanceur: subprocess.Popen, racine: Path) -> None:
    """Le nettoyage d'une partie lancée sans attendre sa fin: 30 s pour finir sur « fin »,
    puis ses suiveurs et le lanceur tués. Un essai rouge ne doit jamais bloquer la suite:
    un fils du suiveur qui garderait la sortie de son père bloquerait le lanceur dans
    `suiveur=$(...)` avant le moteur, et lui-même attendrait la fin de ce lanceur."""
    try:
        lanceur.wait(timeout=30)
    except subprocess.TimeoutExpired:
        for pid in suiveurs_vivants(racine):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        lanceur.kill()
        lanceur.wait()


class Lanceurs(unittest.TestCase):
    def setUp(self):
        self.temporaire = tempfile.TemporaryDirectory()
        # Les nettoyages passent dans l'ordre inverse: le dossier jetable en dernier,
        # après la fin des parties qu'un essai lance (« fin ») et de leurs suiveurs.
        self.addCleanup(self.temporaire.cleanup)
        self.addCleanup(self.fin_des_suiveurs)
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
        # Les nœuds des manettes, sous une racine jetable (NEL3AB_DEV_RACINE): le suiveur
        # des places ne touche jamais au /dev de la machine. Leur nom est celui de
        # devices.json; /dev/nel3ab porte ceux d'une salle par liens.
        self.dev = self.racine / "dev"
        (self.dev / "input").mkdir(parents=True)
        (self.dev / "nel3ab").mkdir()
        self.noeuds = [self.dev / "input" / f"event{n}" for n in (12, 13, 9, 10)]
        for place, noeud in enumerate(self.noeuds, start=1):
            noeud.touch(mode=0o600)
            (self.dev / "nel3ab" / f"p{place}").touch(mode=0o600)
        self.ordres = self.racine / "ordres"
        self.places("1")

    def fin_des_suiveurs(self):
        if (self.racine / "dev/input").exists():
            (self.racine / "dev/input").chmod(0o755)
        attendre_les_suiveurs(self.racine)

    def places(self, texte: str) -> None:
        """`seats` réécrit comme le worker l'écrit (`write_seats`): un fichier préparé, puis
        renommé."""
        prepare = self.racine / "pads/seats.tmp"
        prepare.write_text(texte + "\n")
        prepare.rename(self.racine / "pads/seats")

    def modes(self) -> list[int]:
        return [noeud.stat().st_mode & 0o777 for noeud in self.noeuds]

    def trace(self) -> list[dict]:
        chemin = self.run_data / "manettes-branchees.jsonl"
        if not chemin.exists():
            return []
        return [json.loads(ligne) for ligne in chemin.read_text().splitlines()]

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
            "NEL3AB_PROBE_DIR": str(SONDE),
            "NEL3AB_DEV_RACINE": str(self.racine),
            "FAUX_ORDRES": str(self.ordres),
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
    def journal_rpcs3(
        self,
        *modes: str,
        attente: float = 0.0,
        avant: tuple[str, ...] = (),
        garder: str = "false",
    ) -> str:
        """Un faux RPCS3 qui écrit les lignes `avant`, puis une configuration
        appliquée par mode, puis vit `attente` secondes: une partie relancée par
        le jeu en écrit une autre. Chaque configuration porte « Keep pads connected »
        dans sa section Input/Output, comme celle du vrai (ligne 323 de e1), à la
        valeur `garder`."""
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
                f"'Input/Output:' '  Pad handler mode: Single-threaded' "
                f"'  Keep pads connected: {garder}' "
                '>> "$HOME/.cache/rpcs3/RPCS3.log"',
            ]
        corps.append(f"sleep {attente + 0.4}")
        return "\n".join(corps) + "\n"

    def garde(self) -> dict:
        chemin = self.run_data / "garde.json"
        return json.loads(chemin.read_text()) if chemin.exists() else {}

    def avertissements(self, reglage: str) -> list[dict]:
        return [a for a in self.garde()["avertissements"] if a.get("reglage") == reglage]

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
        # Sans configuration, « Keep pads connected » manque aussi (ADR D85).
        (avertissement,) = self.avertissements("Shader Mode")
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
        (avertissement,) = self.avertissements("Shader Mode")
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

    # --- Les manettes branchées de RPCS3 (D85) ---------------------------------------

    def partie_rpcs3(self, **plus):
        """rpcs3.sh avec le faux RPCS3 qui lie ses manettes, lancé sans attendre sa fin."""
        script = self.racine / "faux_rpcs3.py"
        script.write_text(FAUX_RPCS3)
        moteur = self.faux("rpcs3", f'exec python3 "{script}"\n')
        config = self.run_data / "home/.config/rpcs3"
        (config / "dev_flash/vsh/etc").mkdir(parents=True)
        (config / "dev_flash/vsh/etc/version.txt").write_text("release:04.9300:\n")
        sortie = (self.racine / "sortie.log").open("w")
        self.addCleanup(sortie.close)
        # Le script et ses arguments sont ceux du dépôt, pas une entrée extérieure.
        lanceur = subprocess.Popen(  # noqa: S603
            [self.bash, str(ICI / "rpcs3.sh"), "--no-gui", "/game/input.iso"],
            env=self.environ(NEL3AB_RPCS3=str(moteur), **plus),
            stdout=sortie,
            stderr=subprocess.STDOUT,
        )
        self.addCleanup(arreter_la_partie, lanceur, self.racine)
        self.addCleanup(self.ordres.write_text, "fin")
        return lanceur

    def lignes_rpcs3(self) -> list[str]:
        chemin = self.run_data / "home/.cache/rpcs3/RPCS3.log"
        return chemin.read_text(encoding="utf-8").splitlines() if chemin.exists() else []

    def compte(self, texte: str) -> int:
        return sum(texte in ligne for ligne in self.lignes_rpcs3())

    def finir(self, lanceur) -> None:
        self.ordres.write_text("fin")
        self.assertEqual(lanceur.wait(timeout=30), 0, (self.racine / "sortie.log").read_text())
        attendre_les_suiveurs(self.racine)

    def test_rpcs3_ne_garde_branchees_que_les_places_prises(self):
        """Le cas de LittleBigPlanet du 7 décembre 2026: un joueur seul, et le jeu voit
        une manette. Puis un 2P arrive, puis 1P part: aucune règle pour la place 1
        (réponse du propriétaire), la manette 1 se débranche comme les autres."""
        lanceur = self.partie_rpcs3()
        attendre(lambda: self.compte("Evdev device 3 disconnected"), "la place 4 débranchée")
        self.assertEqual(self.compte("evdev add_device in bindPadToDevice failed"), 0)
        self.assertEqual(self.compte("Evdev device 0 disconnected"), 0)
        self.assertEqual(self.modes(), [0o600, 0, 0, 0])
        self.places("1 2")
        attendre(lambda: self.compte("Evdev device 1 connected") == 2, "la place 2 rebranchée")
        self.places("2")
        attendre(lambda: self.compte("Evdev device 0 disconnected"), "la place 1 débranchée")
        self.assertEqual(self.modes(), [0, 0o600, 0, 0])
        self.finir(lanceur)
        # La fin du moteur rebranche tout; la trace dit chaque geste, dans l'ordre.
        self.assertEqual(self.modes(), [0o600] * 4)
        gestes = [
            (ligne["evenement"], ligne.get("place"), ligne.get("places"))
            for ligne in self.trace()
            if ligne["evenement"] in ("places", "branchee", "debranchee")
        ]
        self.assertEqual(
            gestes[:9],
            [
                ("places", None, [1]),
                ("debranchee", 2, None),
                ("debranchee", 3, None),
                ("debranchee", 4, None),
                ("places", None, [1, 2]),
                ("branchee", 2, None),
                ("places", None, [2]),
                ("debranchee", 1, None),
                ("branchee", 1, None),
            ],
        )
        self.assertEqual((self.run_data / "manettes-branchees.err").read_text(), "")
        # Le jumeau des alertes: une partie ordinaire n'en laisse aucune, ni place non liée
        # (les lignes « add_motion_device » de chaque départ n'en sont pas), ni suiveur
        # parti avant le moteur (il finit après lui).
        self.assertEqual(self.garde(), {})

    def test_le_jumeau_quatre_places_prises_quatre_manettes(self):
        """Le jumeau des quatre Sackboy (A1 et F0 sans suiveur): quatre joueurs assis,
        aucune manette débranchée."""
        self.places("1 2 3 4")
        lanceur = self.partie_rpcs3()
        attendre(lambda: [e for e in self.trace() if e["evenement"] == "places"], "les places lues")
        self.assertEqual(self.compte("disconnected"), 0)
        self.assertEqual(self.compte("Evdev device"), 4)
        self.assertEqual(self.modes(), [0o600] * 4)
        self.finir(lanceur)

    def test_rpcs3_lie_ses_quatre_manettes_avant_tout_debranchement(self):
        """Un nœud illisible au moment de l'`Init` n'est jamais lié: le suiveur attend les
        quatre « connected ». L'`Init` vient ici une seconde après le départ (LBP1: le
        fil des manettes 0,7 s après le départ de RPCS3, le 7 décembre 2026)."""
        lanceur = self.partie_rpcs3(FAUX_INIT_S="1.0")
        attendre(lambda: self.compte("Evdev device 3 disconnected"), "la place 4 débranchée")
        self.assertEqual(
            self.compte("evdev add_device in bindPadToDevice failed"), 0, self.lignes_rpcs3()
        )
        self.assertEqual(self.compte("Input: Evdev device 1 connected"), 1)
        self.finir(lanceur)

    def test_un_exitspawn_rouvre_tout_avant_le_nouvel_init(self):
        """Le jumeau rouge E0 et le vert E1: Black Ops II change de programme, RPCS3
        recommence son `Init` 1,2 s plus tard. Un nœud encore à 0000 à ce moment
        perdrait sa place pour toute la suite; le suiveur rouvre tout dès l'arrêt, puis
        réapplique `seats` une fois les quatre liées, et la place 2 se rebranche."""
        lanceur = self.partie_rpcs3()
        attendre(lambda: self.compte("Evdev device 3 disconnected"), "la place 4 débranchée")
        self.ordres.write_text("exitspawn")
        attendre(
            lambda: self.compte("Evdev device 3 disconnected") == 2,
            "la place 4 débranchée après le nouvel Init",
        )
        self.assertEqual(self.compte("Using input configuration"), 2)
        self.assertEqual(
            self.compte("evdev add_device in bindPadToDevice failed"), 0, self.lignes_rpcs3()
        )
        apres = self.lignes_rpcs3()[
            [
                i
                for i, ligne in enumerate(self.lignes_rpcs3())
                if "Using input configuration" in ligne
            ][-1] :
        ]
        self.assertEqual(sum("connected" in ligne and "dis" not in ligne for ligne in apres), 4)
        self.places("1 2")
        attendre(lambda: self.compte("Evdev device 1 connected") == 3, "la place 2 rebranchée")
        self.finir(lanceur)
        self.assertIn("arret", [e["evenement"] for e in self.trace()])

    def test_rpcs3_qui_garde_les_manettes_branchees_le_dit(self):
        """« Keep pads connected: true » ferait garder aux places libres leur manette
        pour le jeu: le garde le dit, la partie continue. Le jumeau « false » est la
        ligne de chaque faux de ce fichier, que `test_rpcs3_qui_applique_le_bon_mode_ne_dit_rien`
        laisse sans rien dire."""
        environ = self.rpcs3(self.journal_rpcs3("Async Recompiler (multi-threaded)", garder="true"))
        sortie = self.lancer("rpcs3.sh", environ, "/game/input.iso")
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        (avertissement,) = self.garde()["avertissements"]
        self.assertEqual(
            (avertissement["reglage"], avertissement["lu"], avertissement["attendu"]),
            ("Keep pads connected", "true", "false"),
        )
        self.assertIn(
            "garde: RPCS3 applique « Keep pads connected: true » au lieu de « false »: les "
            "manettes des places libres restent branchées pour le jeu (ADR D85)",
            sortie.stdout,
        )

    def test_un_suiveur_qui_refuse_laisse_la_partie_et_les_quatre_manettes(self):
        """Un devices.json de trois nœuds: le suiveur refuse, sa raison reste dans
        l'emplacement, et RPCS3 part avec ses quatre manettes branchées, comme avant D85.
        Une ligne sur la sortie de la salle le dit, comme pour shadPS4 et Xenia: sans elle,
        un joueur seul retrouvait ses quatre Sackboy sans que rien ne dise pourquoi
        (relecture du 7 décembre 2026)."""
        (self.racine / "pads/devices.json").write_text(
            json.dumps(["/dev/input/event12", "/dev/input/event13", "/dev/input/event9"])
        )
        environ = self.rpcs3(self.journal_rpcs3("Async Recompiler (multi-threaded)"))
        sortie = self.lancer("rpcs3.sh", environ, "/game/input.iso")
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        erreur = (self.run_data / "manettes-branchees.err").read_text()
        self.assertIn("devices.json doit nommer 4 nœuds", erreur)
        self.assertIn("suiveur sorti avant d'être en place", erreur)
        self.assertEqual(self.modes(), [0o600] * 4)
        self.assertIn(
            "manettes branchées: le suiveur des places a refusé, les quatre manettes restent "
            "branchées pour le jeu (voir manettes-branchees.err)",
            sortie.stderr,
        )

    def test_le_jumeau_un_suiveur_en_place_ne_dit_rien_sur_la_sortie(self):
        """Le même départ, devices.json entier: aucune ligne du suiveur sur la sortie."""
        environ = self.rpcs3(self.journal_rpcs3("Async Recompiler (multi-threaded)"))
        sortie = self.lancer("rpcs3.sh", environ, "/game/input.iso")
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        self.assertNotIn("manettes branchées", sortie.stderr + sortie.stdout)

    def test_le_journal_d_hier_sans_arret_est_range_avant_le_suiveur(self):
        """Un départ d'hier tué (garde 154, arrêt forcé) laisse un RPCS3.log sans « Stopping
        emulator »: son `Init` et ses quatre « connected ». Lu par le suiveur, il lui
        ferait débrancher les places libres avant le nouvel `Init`, et RPCS3 ne les lierait
        plus de la partie (« bindPadToDevice failed »). rpcs3.sh le range avant de lancer
        le suiveur (mutant D de la relecture: le suiveur avant `tourner`)."""
        hier = self.run_data / "home/.cache/rpcs3/RPCS3.log"
        hier.parent.mkdir(parents=True)
        hier.write_text(
            "\ufeffRPCS3 v0.0.44-20683-26c0f450 Alpha | master\n"
            "\u00b7! 0:00:00.480000 {Pad Thread} Input: Using input configuration: '' "
            "(override='salle')\n"
            + "".join(
                f"\u00b7S 0:00:00.62000{n} {{Pad Thread}} Input: Evdev device {n} connected\n"
                for n in range(4)
            ),
            encoding="utf-8",
        )
        lanceur = self.partie_rpcs3()
        # L'`Init` de CE départ (son journal écrit « Used configuration », celui d'hier non)
        # a lié ou refusé ses quatre manettes: le verdict d'abord.
        attendre(
            lambda: (
                self.compte("SYS: Used configuration") == 1
                and self.compte("Input: Evdev device ")
                - self.compte("disconnected")
                + self.compte("evdev add_device in bindPadToDevice failed")
                >= 4
            ),
            "les quatre liaisons de l'Init de ce départ",
        )
        self.assertEqual(
            self.compte("evdev add_device in bindPadToDevice failed"), 0, self.lignes_rpcs3()
        )
        attendre(lambda: self.compte("Evdev device 3 disconnected"), "la place 4 débranchée")
        self.assertEqual(self.compte("Input: Evdev device 1 connected"), 1)
        (range_,) = (self.run_data / "journaux").glob("*-RPCS3.log")
        self.assertIn("Evdev device 3 connected", range_.read_text(encoding="utf-8"))
        self.finir(lanceur)

    def test_une_place_que_rpcs3_n_a_pas_liee_est_notee(self):
        """Un nœud illisible à l'`Init` (jumeau rouge E0 du labo du mécanisme): RPCS3 ne le
        liera jamais, et la place n'aura pas de manette de la partie. Le garde le note dans
        garde.json; la partie continue. Avant la relecture du 7 décembre 2026, seule la
        trace du suiveur le disait."""
        self.noeuds[2].chmod(0)
        lanceur = self.partie_rpcs3()
        attendre(
            lambda: self.compte(
                "evdev add_device in bindPadToDevice failed for device nel3ab essai P3"
            ),
            "la place 3 non liée",
        )
        avertissements = attendre(
            lambda: self.garde().get("avertissements"), "l'avertissement du garde"
        )
        self.assertEqual(
            [a["ligne"].split("} ", 1)[1] for a in avertissements],
            ["evdev: evdev add_device in bindPadToDevice failed for device nel3ab essai P3"],
        )
        self.finir(lanceur)

    def test_un_suiveur_tue_est_dit_par_le_garde(self):
        """Un suiveur tué par un signal laisse les nœuds comme ils étaient: une place prise
        ensuite n'aurait pas de manette pour le jeu, et rien ne le disait (relecture du
        7 décembre 2026). Le garde, qui connaît son numéro et son heure de départ, le note
        dans garde.json et le dit sur la sortie; la partie continue."""
        lanceur = self.partie_rpcs3()
        attendre(lambda: self.compte("Evdev device 3 disconnected"), "la place 4 débranchée")
        (debut,) = [e for e in self.trace() if e["evenement"] == "debut"]
        os.kill(debut["pid"], signal.SIGKILL)
        avertissements = attendre(
            lambda: self.garde().get("avertissements"), "l'avertissement du garde"
        )
        self.assertEqual(
            [(a["ligne"], a["source"], a["suiveur"]) for a in avertissements],
            [("le suiveur des places s'est arrêté avant le moteur", "garde", debut["pid"])],
        )
        attendre(
            lambda: (
                "garde: le suiveur des places s'est arrêté avant le moteur"
                in (self.racine / "sortie.log").read_text()
            ),
            "la ligne du garde sur la sortie",
        )
        # Tué, il n'a rien rebranché: c'est ce que l'alerte dit.
        self.assertEqual(self.modes(), [0o600, 0, 0, 0])
        self.ordres.write_text("fin")
        self.assertEqual(lanceur.wait(timeout=30), 0, (self.racine / "sortie.log").read_text())

    def test_un_numero_resservi_n_est_pas_le_suiveur(self):
        """Le garde reconnaît le fils du suiveur à son numéro ET à son heure de départ
        (« PID DEPART », `--suiveur-des-places`). Le suiveur mort, son numéro peut servir à
        un autre processus, parti plus tard: vivant, ce n'est pas le suiveur, et le garde
        le dit parti. Le jumeau, le même processus à sa vraie heure: rien tant qu'il vit,
        l'alerte dès sa mort. Le garde est lancé comme `commun.sh` le lance, l'heure prise
        comme le suiveur la prend (relecture du 7 décembre 2026, mutant M7)."""
        sleep, python3 = shutil.which("sleep"), shutil.which("python3")
        self.assertIsNotNone(sleep)
        self.assertIsNotNone(python3)
        moteur = subprocess.Popen([sleep, "60"])  # noqa: S603 -- le pid que le garde surveille
        self.addCleanup(moteur.wait)
        self.addCleanup(moteur.kill)
        autre = subprocess.Popen([sleep, "60"])  # noqa: S603 -- le numéro que l'essai donne
        self.addCleanup(autre.wait)
        self.addCleanup(autre.kill)
        depart = int(suiveur_des_places.depart_du_processus(autre.pid))

        def garder(nom: str, son_depart: int) -> tuple[subprocess.Popen, Path]:
            etat = self.run_data / f"{nom}.json"
            sortie = (self.racine / f"{nom}.out").open("w")
            self.addCleanup(sortie.close)
            garde = subprocess.Popen(  # noqa: S603 -- le garde du dépôt
                [
                    python3,
                    str(ICI / "garde.py"),
                    "--journal",
                    str(self.run_data / f"{nom}.log"),
                    "--pid",
                    str(moteur.pid),
                    "--etat",
                    str(etat),
                    "--suiveur-des-places",
                    str(autre.pid),
                    str(son_depart),
                ],
                stdin=subprocess.PIPE,
                stdout=sortie,
                stderr=subprocess.STDOUT,
            )
            self.addCleanup(garde.wait, timeout=30)
            self.addCleanup(garde.stdin.close)
            return garde, etat

        def alerte(etat: Path) -> list:
            if not etat.exists():
                return []
            return [
                (a["ligne"], a["suiveur"])
                for a in json.loads(etat.read_text()).get("avertissements", [])
            ]

        parti = [("le suiveur des places s'est arrêté avant le moteur", autre.pid)]
        # Le numéro resservi: le processus vit, mais il est parti une seconde après le
        # suiveur annoncé (l'heure de départ se compte en tops d'horloge).
        resservi, etat_resservi = garder("resservi", depart - os.sysconf("SC_CLK_TCK"))
        self.assertEqual(
            attendre(lambda: alerte(etat_resservi), "l'alerte d'un numéro resservi", 5), parti
        )
        self.assertIsNone(autre.poll(), "l'alerte vient de l'heure, pas d'une mort")
        # Le jumeau: la vraie heure de départ. Le garde en marche (il a écrit une ligne du
        # moteur, et son fil de veille part avant sa lecture), puis rien pendant vingt pas.
        vrai, etat_vrai = garder("vrai", depart)
        vrai.stdin.write(b"le moteur parle\n")
        vrai.stdin.flush()
        journal = self.run_data / "vrai.log"
        attendre(
            lambda: journal.exists() and "le moteur parle" in journal.read_text(),
            "le garde en marche",
            5,
        )
        time.sleep(20 * 0.1)
        self.assertEqual(alerte(etat_vrai), [], "le vrai suiveur vit: aucune alerte")
        self.assertIsNone(vrai.poll(), "le garde tourne encore")
        autre.kill()
        self.assertEqual(attendre(lambda: alerte(etat_vrai), "l'alerte du vrai, mort", 5), parti)
        for garde in (resservi, vrai):
            garde.stdin.close()
            self.assertEqual(garde.wait(timeout=30), 0)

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

    # --- Les manettes branchées de shadPS4, par lien (D85) ---------------------------

    def partie_sdl(self, **plus):
        moteur = self.faux("shadps4", FAUX_SDL)
        sortie = (self.racine / "sortie.log").open("w")
        self.addCleanup(sortie.close)
        # Le script et ses arguments sont ceux du dépôt, pas une entrée extérieure.
        lanceur = subprocess.Popen(  # noqa: S603
            [self.bash, str(ICI / "shadps4.sh"), "/game/input"],
            env=self.environ(
                NEL3AB_SHADPS4=str(moteur), XDG_DATA_HOME=str(self.run_data / "xdg"), **plus
            ),
            stdout=sortie,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(lambda: lanceur.stderr.close())
        self.addCleanup(arreter_la_partie, lanceur, self.racine)
        self.addCleanup(self.ordres.write_text, "fin")
        return lanceur

    def liens(self) -> dict[str, str]:
        return {
            lien.name: os.readlink(lien)
            for lien in sorted((self.dev / "input").iterdir())
            if lien.is_symlink()
        }

    def vu_au_depart(self) -> str:
        return attendre(
            lambda: next(
                (
                    ligne
                    for ligne in (self.racine / "sortie.log").read_text().splitlines()
                    if ligne.startswith("liens=")
                ),
                None,
            ),
            "le départ du faux moteur",
        )

    def test_shadps4_ne_voit_que_les_places_prises_dans_les_deux_sens(self):
        """Cuphead au labo: une place prise apparaît, une place quittée disparaît, et
        revient. Le moteur ne voit au départ que les liens des places prises: une
        manette ouverte au départ ne se retire plus par son mode (jumeaux du labo)."""
        self.places("1 3")
        lanceur = self.partie_sdl(NEL3AB_MANETTES_PAR_LIENS="1")
        p = self.dev / "nel3ab"
        self.assertEqual(self.vu_au_depart(), f"liens=event12>{p}/p1 event9>{p}/p3 ")
        self.places("1")
        attendre(lambda: self.liens() == {"event12": f"{p}/p1"}, "la place 3 débranchée")
        self.places("1 3 4")
        attendre(
            lambda: (
                self.liens() == {"event12": f"{p}/p1", "event9": f"{p}/p3", "event10": f"{p}/p4"}
            ),
            "les places 3 et 4 branchées",
        )
        self.ordres.write_text("fin")
        self.assertEqual(lanceur.wait(timeout=30), 0, lanceur.stderr.read())
        self.assertEqual((self.run_data / "manettes-branchees.err").read_text(), "")

    def test_le_jumeau_sans_la_variable_de_la_salle_rien_ne_change(self):
        """Une salle qui passe ses nœuds sous leur chemin d'hôte (`--device` simple): le
        lanceur ne lance aucun suiveur."""
        self.places("1 3")
        lanceur = self.partie_sdl()
        self.assertEqual(self.vu_au_depart(), "liens=")
        self.ordres.write_text("fin")
        self.assertEqual(lanceur.wait(timeout=30), 0, lanceur.stderr.read())
        self.assertFalse((self.run_data / "manettes-branchees.jsonl").exists())
        self.assertFalse((self.run_data / "manettes-branchees.err").exists())

    def test_shadps4_sans_liens_posables_ne_part_pas(self):
        """Un /dev/input où le suiveur ne pose rien (la salle ne l'a pas monté), ou un
        nœud absent de /dev/nel3ab: le moteur n'aurait aucune manette, la partie ne part
        pas, et la raison reste dans l'emplacement."""
        for cas, preparer, raison in (
            ("dossier", lambda: (self.dev / "input").chmod(0o555), "Permission denied"),
            ("noeud", lambda: (self.dev / "nel3ab/p2").unlink(), "nœuds absents du conteneur"),
        ):
            with self.subTest(cas=cas):
                preparer()
                if cas == "dossier":
                    self.assertFalse(os.access(self.dev / "input", os.W_OK))
                lanceur = self.partie_sdl(NEL3AB_MANETTES_PAR_LIENS="1")
                sortie = self.racine / "sortie.log"
                attendre(
                    lambda lanceur=lanceur, sortie=sortie: (
                        lanceur.poll() is not None or "liens=" in sortie.read_text()
                    ),
                    "la fin du lanceur ou le départ du moteur",
                )
                self.assertNotIn("liens=", sortie.read_text(), "le moteur est parti sans liens")
                self.assertEqual(lanceur.wait(timeout=30), MANETTES_REFUSEES)
                self.assertIn("la partie ne part pas", lanceur.stderr.read())
                self.assertIn(raison, (self.run_data / "manettes-branchees.err").read_text())
                (self.dev / "input").chmod(0o755)
                (self.dev / "nel3ab/p2").touch()
                (self.run_data / "manettes-branchees.err").unlink()


if __name__ == "__main__":
    unittest.main()
