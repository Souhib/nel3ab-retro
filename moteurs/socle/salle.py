"""Le cycle de vie d'une salle externe: manettes, moteur, capture, arrêt.

`principal` est ce qu'une enveloppe appelle (`principal("x360")`). Elle refait
les trois `main()` d'aujourd'hui, dans leur ordre: titre et emplacement
vérifiés, configuration lue, emplacement verrouillé, préparation du moteur,
première copie, puis `serve`. Elle ne lit que trois fichiers: la table des
consoles du socle (du code), la fiche du moteur et sa configuration. Jamais
`consoles/consoles.json`: un manifeste faux arrêterait sinon toutes les salles
externes (ADR D22, règle 6).

`serve` et `stop_engine` sont déplacés de `docker/switch-room.py`, qui garde sa
propre copie jusqu'à la bascule de la Switch. Deux différences seulement, et
`test_differentiel.py` prouve qu'elles ne changent aucune commande:

- `launch` est exigé, et peut être une fonction: le plan de Ryubing se calcule
  à l'endroit même où switch-room.py appelait `ryubing_launch`;
- `snapshot` est exigé: la copie d'un emplacement appartient au moteur.

Les messages restent ceux d'aujourd'hui, « Switch emulator exited » compris:
le banc doré les fige, et les relevés existants les cherchent.

Aucune fonction de ce module n'importe dans son corps (ruff PLC0415): une
salle lit tout son code au démarrage, et un import paresseux lirait au moment
de l'arrêt une version plus récente de l'arbre principal.
"""

from __future__ import annotations

import contextlib
import importlib
import json
import os
import re
import selectors
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

from moteurs.socle import consoles, emplacement, fiche
from moteurs.socle.emplacement import ouvrir_sans_lien
from moteurs.socle.lancement import (
    DEPOT,
    PORTEUR,
    ROOM_LABEL,
    TOOLS,
    CaptureRestarts,
    EngineLaunch,
    EngineWatch,
    controller_devices,
    cpu_pinning,
    dans_le_porteur,
    lancer_le_porteur,
    pad_command,
    retirer_le_porteur,
    room_held,
    run,
    verifier_le_porteur,
)

#: Ce qu'un module de moteur fournit au socle (moteurs/<moteur>/adaptateur.py).
INTERFACE = ("TITRE", "choisir", "preparer", "backup")


@dataclass(frozen=True)
class Contexte:
    """Ce que le socle sait d'une partie quand il demande au moteur de la préparer."""

    console: consoles.Console
    fiche: fiche.Fiche
    #: La configuration de la console, après `choisir` (un moteur par titre).
    config: dict
    rom: Path
    titre: str
    emplacement: Path
    #: Le dossier runtime que le worker a créé pour cette salle.
    pads: Path
    #: Ce que le moteur tient pour toute la salle, comme le socle tient
    #: l'emplacement: le verrou d'écriture du partage PS3 (moteurs/rpcs3).
    #: `principal` le ferme après `serve`, donc après l'arrêt des conteneurs.
    tenus: contextlib.ExitStack = field(
        default_factory=contextlib.ExitStack, compare=False, repr=False
    )
    #: Le fichier de configuration de la console, tel que le worker le nomme
    #: (`NEL3AB_PS3_CONFIG`...), sans suivre de lien: un moteur y range ses
    #: fichiers voisins (le `lbp/` de RPCS3, ADR D81). None hors de `principal`.
    configuration: Path | None = None


def charger_adaptateur(moteur: str) -> ModuleType:
    """Le module du moteur, chargé AVANT toute partie avec tout ce qu'il importe."""
    module = importlib.import_module(f"moteurs.{moteur}.adaptateur")
    manquants = [nom for nom in INTERFACE if not hasattr(module, nom)]
    if manquants:
        raise TypeError(f"moteurs/{moteur}/adaptateur.py ne fournit pas {manquants}")
    return module


def verifier_origine(script: str) -> None:
    """L'enveloppe lancée et ce socle viennent du même dépôt.

    L'enveloppe ajoute son dépôt EN FIN de chemin d'import, pour que la
    bibliothèque standard passe toujours avant. Un autre paquet `moteurs`
    installé plus tôt sur le chemin serait donc pris à sa place, en silence.
    """
    depot = Path(script).resolve().parents[1]
    if depot != DEPOT:
        raise RuntimeError(f"le socle chargé vient de {DEPOT}, l'enveloppe de {depot}")


def charger(code: str) -> tuple[consoles.Console, fiche.Fiche, ModuleType]:
    """Tout ce que la salle de `code` lit avant sa partie: la console de la table, la
    fiche de son moteur et le module du moteur, avec ce qu'il importe.

    `principal` commence par là. `deploy/salles-adaptateurs.sh` l'appelle aussi,
    avec le python3 de l'unité: importer l'enveloppe seule ne charge ni le module
    ni la fiche, et un module qui ne s'importe pas passerait deploy-check.
    """
    console = consoles.externe(code)
    lue = fiche.lire(DEPOT / "moteurs" / console.engine / "moteur.json")
    return console, lue, charger_adaptateur(console.engine)


def principal(
    code: str, argv: Sequence[str] | None = None, environ: Mapping[str, str] | None = None
) -> None:
    """La salle de la console `code`, avec les arguments du worker (external.rs)."""
    if argv is None:
        verifier_origine(sys.argv[0])
        argv = sys.argv[1:]
    environ = os.environ if environ is None else environ
    console, lue, module = charger(code)
    rom, titre, choix, pads = argv
    if not module.TITRE.fullmatch(titre) or not emplacement.valide(choix):
        raise ValueError(f"Invalid {console.label} title or save slot")
    configuration = Path(environ[console.config_env]).absolute()
    config = module.choisir(json.loads(configuration.read_text()), titre)
    slot = emplacement.chemin(config["state"], titre, choix)
    # Ce que le moteur tient se rend ici, après `serve` et l'arrêt de ses
    # conteneurs, même quand `serve` lève: l'exception qui remonte garderait
    # sinon `contexte` en vie, et avec lui un verrou ouvert.
    with emplacement.tenu(slot), contextlib.ExitStack() as tenus:
        contexte = Contexte(
            console,
            lue,
            config,
            Path(rom).resolve(),
            titre,
            slot,
            Path(pads).resolve(),
            tenus,
            configuration,
        )
        # Tout contrôle et toute écriture du moteur AVANT la première copie: le
        # banc doré l'a vu, une copie faite plus tôt ne contient pas la même chose.
        plan = module.preparer(contexte)
        module.backup(slot)
        serve(config, contexte.rom, slot, contexte.pads, plan, module.backup)


def serve(
    config: dict,
    rom: Path,
    slot: Path,
    pads: Path,
    launch: EngineLaunch | Callable[[], EngineLaunch],
    snapshot: Callable[[Path], Path | None],
) -> None:
    # Instance names follow the private runtime, so integration rooms cannot
    # stop the production room. Docker refuses duplicates instead of stealing.
    #
    # Pourquoi « nel3ab-switch- » pour TOUTES les salles externes, PlayStation et
    # Xbox 360 comprises: le socle est né le 22 novembre 2026 d'une copie de
    # `docker/switch-room.py`, qui nommait ainsi ses conteneurs, et le nom est resté
    # pour que les fichiers dorés et la salle Switch en service ne changent pas. Le
    # dossier privé vient du worker (`room-switch-` dans main.rs), d'où
    # « nel3ab-switch-room-switch-XXXX » même pour une salle PS3. Rien de vivant ne
    # lit ce préfixe (relu le 3 décembre 2026): la boîte noire trouve la salle d'un
    # conteneur par l'étiquette `nel3ab.room-root` (`lecture.conteneur`), le nom
    # n'y sert qu'à Dolphin (`nel3ab-dolphin-N`); le ménage des orphelins (D55)
    # filtre sur la même étiquette et ne lit du nom que le suffixe `-pads`. Seul un
    # outil de banc, `spikes/switch-room/banc-stabilite/phase.sh`, cherche le
    # moteur par `^nel3ab-switch-`, puis par son propre dossier d'état monté:
    # une salle PlayStation n'y entre pas. Renommer changerait chaque fichier doré.
    token = pads.name
    engine = f"nel3ab-switch-{token}"
    helper = f"{engine}-pads"
    image = config["image"]
    # Un plan différé se calcule ICI, après la lecture de l'image: c'est la place
    # de `ryubing_launch` dans switch-room.py, et une configuration sans image
    # doit échouer avant le profil de manette et les caches partagés.
    launch = launch() if callable(launch) else launch
    if launch.controllers not in (1, 4):
        raise ValueError("A room must launch one or four controllers")
    # The seat follower links four seats from `seats` and devices.json (ADR D85): with
    # one controller it would refuse in the engine's launcher, the game would not start
    # (exit 150), and the reason would sit in the slot. No plan asks for it; refused here,
    # before any container, with its reason.
    if launch.manettes_par_liens and launch.controllers != 4:
        raise ValueError("Unplugging empty seats by link needs the four controllers")
    # Le porteur de l'espace réseau du moteur (ADR D81), vérifié avant room_held et avant
    # tout `docker run`: son réseau doit être interne, à la passerelle isolée. Sans
    # porteur, rien de ceci ne s'exécute et le moteur garde `--network none`. Chaque
    # instruction qui le nomme est l'écart documenté de test_differentiel.py.
    porteur = launch.porteur
    porteur_nom = f"{engine}{PORTEUR}"
    porteur_parti = False
    if porteur is not None:
        verifier_le_porteur(porteur)
    uid, gid = str(os.getuid()), str(os.getgid())
    # Helper has no DAC override: share this one directory with the host group.
    pads.chmod(0o770)
    capture = None
    watch = None
    started_engine = started_helper = False
    selector = selectors.DefaultSelector()
    selector.register(sys.stdin, selectors.EVENT_READ)
    held = contextlib.ExitStack()
    try:
        # The room's lock, its orphans stopped (room_held): after every check of
        # the plan, which may refuse the start without any Docker command, and
        # before the room's first container.
        held.enter_context(room_held(pads))
        run(
            *pad_command(image, pads, helper, f"nel3ab {token}", launch.pad_layout),
            stdout=subprocess.DEVNULL,
        )
        started_helper = True
        deadline = time.monotonic() + 10
        while not (pads / "devices.json").exists():
            if time.monotonic() >= deadline:
                raise RuntimeError("Virtual controllers did not start")
            time.sleep(0.05)
        devices = json.loads((pads / "devices.json").read_text())
        if len(devices) != 4:
            raise RuntimeError("Virtual controller helper did not create four devices")
        args = [
            "docker",
            "run",
            "-d",
            "--name",
            engine,
            "--label",
            f"{ROOM_LABEL}={pads.parent}",
            "--network",
            "none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pids-limit=512",
            "--user",
            f"{uid}:{gid}",
            "--group-add",
            str(os.stat("/dev/dri/renderD128").st_gid),
            "--device=/dev/dri/renderD128",
            "--shm-size=8g",
            *launch.environment,
            "-v",
            f"{Path(config['engine']).resolve()}:/emulator:ro",
            "-v",
            f"{slot}:/run-data",
            "-v",
            f"{TOOLS}:/probe:ro",
            "-v",
            f"{pads}:/pads",
            "-v",
            f"{rom}:/game/input{rom.suffix}:ro",
        ]
        args.extend(launch.mounts)
        args.extend(cpu_pinning(config))
        args.extend(controller_devices(devices, launch, uid, gid))
        args.extend(
            [
                image,
                "bash",
                "/probe/runtime.sh",
                *launch.command,
            ]
        )
        # Avoid accepting yesterday's display as the new compositor's readiness.
        (slot / "display.json").unlink(missing_ok=True)
        if porteur is not None:
            # Après room_held et les manettes, juste avant le moteur: un départ refusé
            # plus haut n'a lancé aucun porteur. Noté avant son `docker run`: un
            # conteneur créé dont le départ échoue reste à retirer.
            porteur_parti = True
            lancer_le_porteur(porteur, porteur_nom, pads.parent)
            args = dans_le_porteur(args, porteur_nom)
        run(*args, stdout=subprocess.DEVNULL)
        started_engine = True
        restarts = CaptureRestarts()
        watch = EngineWatch(engine)
        while not selector.select(0.1):
            if not watch.running():
                raise RuntimeError("Switch emulator exited; see lifecycle.json")
            if (slot / "display.json").exists() and (capture is None or capture.poll() is not None):
                # Killing docker exec alone leaves capture inside the container.
                run(
                    "docker",
                    "exec",
                    engine,
                    "python3",
                    "/probe/capture_control.py",
                    "stop",
                )
                ended = None if capture is None else capture.poll()
                refused = restarts.refused(time.monotonic(), ended)
                if refused is not None:
                    raise RuntimeError(refused)
                capture = subprocess.Popen(  # noqa: S603 -- private generated container name, fixed command
                    ["/usr/bin/docker", "exec", engine, "python3", "/probe/capture.py"]
                )
            time.sleep(0.4)
    finally:
        selector.close()
        if watch is not None:
            watch.close()
        try:
            if started_engine:
                stop_engine(engine, slot, capture, snapshot)
        finally:
            # Le porteur après le moteur, qui vit dans son espace réseau. Ne lève jamais:
            # les manettes et le verrou ci-dessous se rendent quand même.
            if porteur_parti:
                retirer_le_porteur(porteur_nom)
            # A failed capture wait or a save-copy error must not retain inputs.
            if started_helper:
                run(
                    "docker",
                    "stop",
                    "--timeout",
                    "5",
                    helper,
                    stdout=subprocess.DEVNULL,
                )
                try:
                    with ouvrir_sans_lien(slot, "pads.log") as log:
                        run(
                            "docker",
                            "logs",
                            helper,
                            stdout=log,
                            stderr=subprocess.STDOUT,
                        )
                finally:
                    run("docker", "rm", helper, stdout=subprocess.DEVNULL)
            # The room's lock goes last, once its containers are stopped. If a stop
            # above fails, the kernel frees it when the adapter exits.
            held.close()


def stop_engine(engine: str, slot: Path, capture, snapshot) -> None:
    try:
        subprocess.run(  # noqa: S603 -- generated private container name, fixed command
            [
                "/usr/bin/docker",
                "exec",
                engine,
                "python3",
                "/probe/capture_control.py",
                "stop",
            ],
            check=False,
        )
        if capture:
            capture.wait(timeout=15)
    finally:
        # Always stop the actual container, even if its docker-exec client hung.
        # Only after Docker confirms the stop may its filesystem be copied.
        run("docker", "stop", "--timeout", "40", engine, stdout=subprocess.DEVNULL)
        try:
            status = run(
                "docker",
                "inspect",
                "-f",
                "{{json .State}}",
                engine,
                capture_output=True,
                text=True,
            ).stdout
            with ouvrir_sans_lien(slot, "exit.json") as sortie:
                sortie.write(status)
            try:
                snapshot(slot)
                # Docker's hour on each line: the engine dates its own from a
                # stopwatch reset at launch (Logger.cs), and the file name gave
                # the absolute hour only to the second (RYU-4, 2026-11-27).
                with ouvrir_sans_lien(slot, "emulator.log") as log:
                    run(
                        "docker",
                        "logs",
                        "--timestamps",
                        engine,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                    )
            finally:
                # Even when the save copy or the log above failed: the
                # container is still there to give its output.
                keep_crash(engine, slot, status)
        finally:
            run("docker", "rm", engine, stdout=subprocess.DEVNULL)


#: Where a slot keeps the output of each game whose engine did not exit 0.
#: `emulator.log` is rewritten at every game. On 2026-11-30, Smash stopped
#: on code 134 twice in 22 minutes; the relaunch after each one rewrote it,
#: and what the engine had written on its error output was lost. Ryubing's
#: own log said nothing about the first stop.
CRASHES = "plantages"

#: Docker's StartedAt, to the second: "2026-11-30T01:09:12.408899179Z".
STARTED = re.compile(r"(\d{4}-\d\d-\d\d)T(\d\d):(\d\d):(\d\d)")


def keep_crash(engine: str, slot: Path, status: str) -> None:
    """The engine's output and exit state, kept under its start hour, unless it exited 0.

    A status Docker did not give, or that does not read, is kept too: only a
    known 0 is a clean end. Never raises: it runs while the room stops,
    sometimes on another error, which it must not replace. Its own failure
    goes to the room's error output, which the worker's journal keeps.
    """
    try:
        state = json.loads(status)
    except ValueError:
        state = None
    if not isinstance(state, dict):
        state = {}
    # Only an integer 0: JSON's false would compare equal to it.
    if type(state.get("ExitCode")) is int and state["ExitCode"] == 0:
        return
    started = state.get("StartedAt")
    started = STARTED.match(started) if isinstance(started, str) else None
    if started is None:
        hour = time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime())
    else:
        hour = "{}T{}-{}-{}Z".format(*started.groups())
    try:
        with ouvrir_sans_lien(slot, CRASHES, f"{hour}-exit.json", neuf=True) as sortie:
            sortie.write(status)
        with ouvrir_sans_lien(slot, CRASHES, f"{hour}-emulator.log", neuf=True) as log:
            run(
                "docker",
                "logs",
                "--timestamps",
                engine,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
    except (OSError, subprocess.CalledProcessError) as error:
        # As the stopped orphans are told: one JSON line the worker's journal keeps.
        sys.stderr.write(json.dumps({"sortie_non_gardee": engine, "raison": str(error)}) + "\n")
        sys.stderr.flush()
