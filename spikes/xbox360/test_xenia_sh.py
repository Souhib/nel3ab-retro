"""Le lanceur du conteneur, avec un faux Xenia: ordre des manettes, journal horodaté."""

import json
import os
import re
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


def attendre(condition, quoi: str, delai: float = 15.0):
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        valeur = condition()
        if valeur:
            return valeur
        time.sleep(0.05)
    raise AssertionError(f"pas vu en {delai:g} s: {quoi}")


def suiveurs(racine: Path) -> list[str]:
    """Les suiveurs des places encore vivants pour ce dossier jetable."""
    trouves = []
    for entree in Path("/proc").iterdir():
        if not entree.name.isdigit():
            continue
        try:
            ligne = (entree / "cmdline").read_bytes()
        except OSError:
            continue
        if b"manettes_branchees.py" in ligne and str(racine).encode() in ligne:
            trouves.append(entree.name)
    return trouves


class Lanceur(unittest.TestCase):
    def setUp(self):
        self.temporaire = tempfile.TemporaryDirectory()
        self.racine = Path(self.temporaire.name)
        (self.racine / "pads").mkdir()
        (self.racine / "pads/devices.json").write_text(
            json.dumps(["/dev/input/event12", "/dev/input/event13", "/dev/input/event9"])
        )
        self.faux = self.racine / "xenia_edge"
        self.faux.write_text(
            "#!/bin/sh\n"
            'echo "i> f:0000120 GuestScheduler: repolls 3/s"\n'
            'echo "pads=$SDL_JOYSTICK_DEVICE audio=$SDL_AUDIO_DRIVER '
            'gdk=$GDK_BACKEND display=$DISPLAY args=$*"\n'
            'sleep "${FAUX_DUREE:-0}"\n'
        )
        self.faux.chmod(0o755)
        self.environ = dict(
            os.environ,
            NEL3AB_PADS_DIR=str(self.racine / "pads"),
            NEL3AB_RUN_DATA=str(self.racine / "run-data"),
            NEL3AB_XENIA=str(self.faux),
            NEL3AB_CAPTURES_S="0",
            XDG_RUNTIME_DIR=str(self.racine),
            DISPLAY=":0",
        )
        self.bash = shutil.which("bash")
        self.assertIsNotNone(self.bash)

    def tearDown(self):
        attendre(lambda: not suiveurs(self.racine), "la fin des suiveurs")
        self.temporaire.cleanup()

    def lancer(self, environ):
        # Le script et ses arguments sont ceux du dépôt, pas une entrée extérieure.
        return subprocess.run(  # noqa: S603
            [self.bash, str(ICI / "xenia.sh"), "/game/input.iso", "--fullscreen=true"],
            env=environ,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def test_xenia_gets_the_seats_in_order_x11_and_its_output_is_timestamped(self):
        sortie = self.lancer(self.environ)
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        # La sortie brute continue vers le journal du conteneur.
        self.assertIn("GuestScheduler: repolls 3/s", sortie.stdout)
        self.assertIn(
            "pads=/dev/input/event12:/dev/input/event13:/dev/input/event9 "
            "audio=pulseaudio gdk=x11 display=:0 args=/game/input.iso --fullscreen=true",
            sortie.stdout,
        )
        # Le jumeau horodaté: chaque ligne porte l'heure UTC et l'horloge monotone.
        for _ in range(50):
            lignes = (self.racine / "run-data/xenia-horodate.log").read_text().splitlines()
            if len(lignes) == 2:
                break
            time.sleep(0.1)
        self.assertEqual(len(lignes), 2)
        forme = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z \d+\.\d{3} ")
        self.assertTrue(all(forme.match(ligne) for ligne in lignes), lignes)
        self.assertTrue(lignes[0].endswith("i> f:0000120 GuestScheduler: repolls 3/s"))

    def test_without_an_x_display_xenia_never_starts(self):
        # Le jumeau négatif: sans DISPLAY, GTK retomberait sur Wayland, le
        # chemin qui a figé l'image. Le lanceur s'arrête avant Xenia.
        environ = {k: v for k, v in self.environ.items() if k != "DISPLAY"}
        sortie = self.lancer(environ)
        self.assertNotEqual(sortie.returncode, 0)
        self.assertIn("DISPLAY", sortie.stderr)
        self.assertNotIn("GuestScheduler", sortie.stdout)
        self.assertFalse((self.racine / "run-data/xenia-horodate.log").exists())

    def captures(self, grim):
        """Lance avec une capture par seconde et un faux grim; rend le dossier."""
        outils = self.racine / "outils"
        outils.mkdir()
        (outils / "grim").write_text(grim)
        (outils / "grim").chmod(0o755)
        environ = dict(
            self.environ,
            PATH=f"{outils}:{os.environ['PATH']}",
            NEL3AB_CAPTURES_S="1",
            FAUX_DUREE="2.5",
        )
        dossier = self.racine / "run-data/captures"
        with (self.racine / "sortie.log").open("w") as sortie:
            # La boucle de capture survit au faux Xenia, comme dans un conteneur
            # qui s'arrête ensuite: son groupe de processus est tué à la fin.
            lanceur = subprocess.Popen(  # noqa: S603
                [self.bash, str(ICI / "xenia.sh"), "/game/input.iso"],
                env=environ,
                stdout=sortie,
                stderr=sortie,
                start_new_session=True,
            )
            try:
                self.assertEqual(lanceur.wait(timeout=30), 0)
            finally:
                os.killpg(lanceur.pid, signal.SIGKILL)
        return dossier

    def test_captures_are_png_files_named_by_time(self):
        dossier = self.captures('#!/bin/sh\nfor a; do last=$a; done\necho "$*" > "$last"\n')
        images = sorted(dossier.glob("*.png"))
        self.assertGreaterEqual(len(images), 1)
        self.assertRegex(images[0].name, r"^\d{8}T\d{6}Z\.png$")
        self.assertTrue(images[0].read_text().startswith("-t png -l 3 "))
        self.assertEqual(list(dossier.glob("*.jpg")), [])

    def test_a_failing_capture_leaves_its_reason(self):
        # Le 21 novembre 2026, grim refusait le JPEG et sa réponse partait dans
        # /dev/null: trois minutes de partie, zéro capture, aucune trace.
        dossier = self.captures("#!/bin/sh\necho 'jpeg support disabled' >&2\nexit 1\n")
        self.assertEqual(list(dossier.glob("*.png")), [])
        self.assertIn("jpeg support disabled", (dossier / "grim.log").read_text())

    # --- Les manettes branchées, par lien (ADR D85) ----------------------------------

    def par_liens(self, places: str, *, variable: bool = True):
        """Une salle Xbox 360 de quatre places dont les nœuds sont sous /dev/nel3ab, avec
        un faux Xenia qui écrit les liens de son /dev/input au départ puis vit 0,3 s."""
        (self.racine / "pads/devices.json").write_text(
            json.dumps([f"/dev/input/event{n}" for n in (12, 13, 9, 10)])
        )
        (self.racine / "pads/seats").write_text(places + "\n")
        self.dev = self.racine / "dev"
        (self.dev / "input").mkdir(parents=True)
        (self.dev / "nel3ab").mkdir()
        for place in range(1, 5):
            (self.dev / f"nel3ab/p{place}").touch()
        self.faux.write_text(
            "#!/bin/sh\n"
            "printf 'liens='\n"
            'for lien in "$NEL3AB_DEV_RACINE"/dev/input/*; do\n'
            '    [ -L "$lien" ] && printf \'%s>%s \' "${lien##*/}" "$(readlink "$lien")"\n'
            "done\n"
            "echo\n"
            "sleep 0.3\n"
        )
        environ = dict(
            self.environ, NEL3AB_PROBE_DIR=str(SONDE), NEL3AB_DEV_RACINE=str(self.racine)
        )
        if variable:
            environ["NEL3AB_MANETTES_PAR_LIENS"] = "1"
        return environ

    def test_xenia_ne_voit_au_depart_que_les_places_prises(self):
        """Sonic au labo: 2P entre par sa manette, puis une manette débranchée n'agit plus,
        et de nouveau une fois rebranchée. Le moteur ne voit que les places de `seats`;
        le suivi pendant la partie est celui des essais du suiveur."""
        sortie = self.lancer(self.par_liens("2 4"))
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        p = self.dev / "nel3ab"
        self.assertIn(f"liens=event10>{p}/p4 event13>{p}/p2 \n", sortie.stdout)
        self.assertEqual((self.racine / "run-data/manettes-branchees.err").read_text(), "")

    def test_le_jumeau_sans_la_variable_de_la_salle_aucun_suiveur(self):
        sortie = self.lancer(self.par_liens("2 4", variable=False))
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        self.assertIn("liens=\n", sortie.stdout)
        self.assertFalse((self.racine / "run-data/manettes-branchees.jsonl").exists())

    def test_sans_liens_posables_xenia_ne_part_pas(self):
        environ = self.par_liens("1")
        (self.dev / "nel3ab/p3").unlink()
        sortie = self.lancer(environ)
        self.assertNotIn("liens=", sortie.stdout, "Xenia est parti sans liens")
        self.assertEqual(sortie.returncode, 150)
        self.assertIn("la partie ne part pas", sortie.stderr)
        self.assertIn(
            "nœuds absents du conteneur",
            (self.racine / "run-data/manettes-branchees.err").read_text(),
        )


if __name__ == "__main__":
    unittest.main()
