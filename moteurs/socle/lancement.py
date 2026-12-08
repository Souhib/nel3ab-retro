"""Ce qu'un moteur donne au cycle de vie: son plan, son environnement, ses manettes.

Déplacé de `docker/switch-room.py` octet pour octet (`run`, `pad_command`,
`cpu_pinning`, `engine_environment`, `EngineLaunch`, `CaptureRestarts`, `EngineWatch`,
`stop_orphans`, `room_held`), qui garde sa propre copie
jusqu'à la bascule de la Switch. `test_differentiel.py` tient les deux égales:
même arbre syntaxique pour chaque fonction, mêmes commandes pour chaque scénario
doré.

`controller_devices` et le champ `manettes_par_liens` d'`EngineLaunch` (ADR D85, 7
décembre 2026) ont leur copie dans switch-room.py, comparée de même: la salle Xbox 360
en service passe encore par le `serve` de ce script. `read_devices` aussi (8 décembre
2026): `serve` lit `devices.json` par elle dans les deux copies.

Le porteur (ADR D81, 7 décembre 2026) est né ici: `Porteur` et le champ `porteur`
d'`EngineLaunch` ont leur copie dans switch-room.py, comparée comme le reste; ses
fonctions (`verifier_le_porteur`, `lancer_le_porteur`, `dans_le_porteur`,
`retirer_le_porteur`) n'existent que dans le socle, que seul son `serve` appelle.
"""

from __future__ import annotations

import errno
import fcntl
import ipaddress
import json
import os
import re
import stat
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

from moteurs.socle.emplacement import ouvrir_sans_lien

#: Le dépôt, d'où le conteneur monte ses outils.
DEPOT = Path(__file__).resolve().parents[2]
#: Les outils qui tournent DANS le conteneur, montés en /probe (runtime.sh,
#: supervise.py, pads.py, capture.py). Le même dossier que `switch-room.py`.
TOOLS = DEPOT / "spikes/switch-room"


def run(*args: str, **kwargs):
    return subprocess.run(args, check=True, **kwargs)  # noqa: S603 -- fixed programs, argument arrays, no shell


#: The room's own lock, beside the worker's session files. Its adapter holds it
#: for its whole life; the kernel frees it even when the adapter is killed.
ROOM_LOCK = "salle-externe.lock"
#: The label each room container carries (`pad_command` and `serve`).
ROOM_LABEL = "nel3ab.room-root"


def stop_orphans(root: Path) -> list[str]:
    """Stop and remove the containers a dead adapter of this room left running.

    Docker filters on the room's own label, so another room's containers are
    never listed. Engines stop first, capture first, as `stop_engine` does,
    then the virtual controllers. Each name stopped is returned.
    """
    listed = run(
        "docker",
        "ps",
        "--all",
        "--filter",
        f"label={ROOM_LABEL}={root}",
        "--format",
        "{{.Names}}",
        capture_output=True,
        text=True,
    ).stdout.split()
    engines = [name for name in listed if not name.endswith("-pads")]
    helpers = [name for name in listed if name.endswith("-pads")]
    for engine in engines:
        # The capture may be gone already: its stop is asked, never required.
        subprocess.run(  # noqa: S603 -- names listed by Docker under this room's label, fixed command
            ["/usr/bin/docker", "exec", engine, "python3", "/probe/capture_control.py", "stop"],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        run("docker", "stop", "--timeout", "40", engine, stdout=subprocess.DEVNULL)
    for helper in helpers:
        run("docker", "stop", "--timeout", "5", helper, stdout=subprocess.DEVNULL)
    for name in [*engines, *helpers]:
        run("docker", "rm", name, stdout=subprocess.DEVNULL)
    if listed:
        sys.stderr.write(json.dumps({"orphelins_arretes": [*engines, *helpers]}) + "\n")
        sys.stderr.flush()
    return [*engines, *helpers]


@contextmanager
def room_held(pads: Path) -> Iterator[None]:
    """The whole room for this adapter's life, its orphans stopped first.

    The worker runs one adapter per room at a time (external.rs waits for the
    previous one). The slot lock dies with its adapter, but the containers live
    under dockerd: on 2026-11-27 a bench room whose adapter was killed kept its
    emulator running six hours, and a new game on the same slot would have
    started beside an emulator still writing its saves. Under this lock, any
    container with the room's label is such an orphan, stopped before the
    room's first container. `serve` takes it after every check of the plan, so
    a refused start still runs no Docker command. The first copy of the slot
    comes before, in `main`: if the orphan played this very slot, that copy may
    miss its last seconds, which its own stop then writes into the slot. A live
    adapter holding the lock refuses the start instead: stopping its game
    would be the worse error.
    """
    root = pads.parent
    with ouvrir_sans_lien(root, ROOM_LOCK) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(f"Another adapter still runs room {root}") from None
        stop_orphans(root)
        yield


def pad_command(
    image: str, pads: Path, helper: str, label: str, layout: str = "switch"
) -> list[str]:
    """Use the same confinement for the live helper and its real rumble test.

    `layout` chooses where the page's X and Y land: a Switch adapter swaps
    them for Ryubing's profile, an Xbox 360 adapter keeps them in place.
    """
    if layout not in ("switch", "xbox"):
        raise ValueError(f"unknown pad layout {layout!r}")
    uid, gid = str(os.getuid()), str(os.getgid())
    return [
        "docker",
        "run",
        "-d",
        "--name",
        helper,
        "--label",
        f"{ROOM_LABEL}={pads.parent}",
        "--network",
        "none",
        "--cap-drop=ALL",
        "--cap-add=CHOWN",
        "--cap-add=FOWNER",
        "--group-add",
        gid,
        "--security-opt=no-new-privileges",
        "--pids-limit=32",
        "--device=/dev/uinput",
        "-v",
        "/dev/input:/dev/input",
        "-v",
        f"{pads}:/run-data",
        "-v",
        f"{TOOLS}:/probe:ro",
        "-e",
        f"HOST_UID={uid}",
        "-e",
        f"NEL3AB_PAD_LABEL={label}",
        "-e",
        f"NEL3AB_PAD_LAYOUT={layout}",
        image,
        "python3",
        "/probe/pads.py",
    ]


def cpu_pinning(config: dict) -> list[str]:
    """Les cœurs réservés à l'émulateur, ou rien du tout.

    POURQUOI ce n'est pas allumé par défaut. Le 16 septembre 2026, le fil de rendu
    de Ryujinx tenait 90 % d'un cœur pendant que l'encodeur et la capture se
    partageaient la même machine, et les gels d'une seconde n'ont toujours pas
    d'explication. Épingler sépare les deux, mais rien ne prouve encore que ça
    aide, et une salle bridée sur trop peu de cœurs irait plus mal. Le réglage
    existe donc pour être MESURÉ, en phases alternées, avant d'être un défaut.

    `cpuset` est la liste que Docker attend, par exemple "0-2,6-8" sur le Ryzen 5
    3600 de lgf: ses trois premiers cœurs et leurs jumeaux, qui partagent un même
    cache L3 (lu dans /sys le 27 novembre 2026: 0-2,6-8 et 3-5,9-11). L'ancien
    exemple, 0-3,6-9, prenait quatre cœurs à cheval sur les deux caches. Absent,
    l'émulateur voit toute la machine.
    """
    cpuset = config.get("cpuset")
    if cpuset is None:
        return []
    if not isinstance(cpuset, str) or not cpuset.strip():
        raise ValueError(f'cpuset doit être une liste de cœurs comme "0-2,6-8", pas {cpuset!r}')
    return ["--cpuset-cpus", cpuset.strip()]


def engine_environment(config: dict) -> list[str]:
    """Engine container environment, checked before any container starts.

    refresh_hz is Sway's composing rate on the server, not the players' screens:
    see refresh_hz in spikes/switch-room/supervise.py, which checks it again.
    """
    refresh = config.get("refresh_hz", 60)
    if type(refresh) is not int or not 30 <= refresh <= 240:
        raise ValueError(f"refresh_hz must be a whole number from 30 to 240, not {refresh!r}")
    # Keep the image on screen until the next one is presented, as a console
    # does (amont/ryubing-hold-front-buffer.patch). Off unless the room says so.
    hold = config.get("hold_front_buffer", False)
    if type(hold) is not bool:
        raise ValueError(f"hold_front_buffer must be true or false, not {hold!r}")
    return [
        "-e",
        "DISPLAY_BACKEND=wayland",
        "-e",
        "SWITCH_COMPOSITOR=sway",
        "-e",
        f"SWITCH_REFRESH_HZ={refresh}",
        # Only the seats taken in the room get a controller (ryubing-seats.patch).
        "-e",
        "NEL3AB_SEATS_FILE=/pads/seats",
        *(["-e", "NEL3AB_HOLD_FRONT_BUFFER=1"] if hold else []),
    ]


def jeu_dans_le_conteneur(rom: Path) -> str:
    """Le chemin du jeu dans le conteneur, celui que `serve` monte.

    `serve` monte la ROM à `/game/input` suivi de son suffixe, tel quel: un
    dossier PS4 nommé `CUSA20499` arrive à `/game/input`, un dossier nommé
    `Cuphead.v1.04` à `/game/input.04`. La commande du moteur et la mise à jour
    que shadPS4 cherche à côté (`<chemin>-UPDATE`, fs.cpp de la v.0.21.0) se
    calculent ici, par la même expression: `test_options.py` vérifie que celle
    de `serve` n'a pas changé, puisque `serve` ne peut pas appeler ce helper
    (il reste égal à celui de switch-room.py).
    """
    return f"/game/input{rom.suffix}"


def captures_s(config: dict) -> int:
    """L'intervalle des captures d'écran du lanceur, 0 pour aucune.

    La règle de la Xbox 360 (moteurs/xenia): 10 s au moins, pour qu'une capture
    ne pèse pas sur la partie, et 10 minutes au plus, au-delà desquelles une
    partie courte n'en aurait aucune.
    """
    captures = config.get("captures_s", 0)
    if type(captures) is not int or not (captures == 0 or 10 <= captures <= 600):
        raise ValueError(f"captures_s must be 0 or 10 to 600 seconds, not {captures!r}")
    return captures


def mangohud(config: dict) -> list[str]:
    """Le seul drapeau qui fait passer le moteur par `/usr/bin/mangohud`, dans son lanceur.

    Jamais `MANGOHUD=1` dans l'environnement du conteneur: le 2 décembre 2026,
    RPCS3 a planté à environ 1 s dans deux essais sur deux ainsi (j1, j4), la
    bibliothèque chargée une première fois, retirée, puis exécutée à son ancienne
    adresse. Par le lanceur officiel de l'image, qui la précharge pour tout le
    processus, aucun plantage en trois essais (j5 à j7). Et jamais LD_PRELOAD
    dans le conteneur: supervise.py ne retire que MANGOHUD* de l'environnement de
    Sway, qui chargerait la bibliothèque aussi. Éteint par défaut: c'est un coût
    de mesure, à garder hors d'une partie ordinaire.
    """
    voulu = config.get("mangohud", False)
    if type(voulu) is not bool:
        raise ValueError(f"mangohud must be true or false, not {voulu!r}")
    return ["-e", "NEL3AB_MANGOHUD=1"] if voulu else []


class Porteur(NamedTuple):
    """The container that holds an engine's network namespace (ADR D81)."""

    #: An internal Docker network whose gateway is isolated (`etat_du_reseau`).
    reseau: str
    #: The image by digest, "name@sha256:<64 hex>".
    image: str
    #: The route the engine looks for at start (a UDP connect(), no packet sent).
    route: str = "8.8.8.8/32"
    #: The opaque value of ETIQUETTE_COMPTE: the online account this engine uses, or None.
    compte: str | None = None


class EngineLaunch(NamedTuple):
    """Only the engine-specific arguments; the room owns the shared lifecycle."""

    environment: list[str]
    mounts: list[str]
    command: list[str]
    controllers: int
    #: Where the page's X and Y land on the virtual pads (see `pad_command`).
    pad_layout: str = "switch"
    #: The network porter, or None: the engine keeps `--network none` (ADR D81).
    porteur: Porteur | None = None
    #: True: an empty seat's controller is unplugged for the engine by a link that the
    #: launcher's seat follower removes (`controller_devices`, ADR D85). Only the SDL
    #: engines ask for it (shadPS4, Xenia): RPCS3 is unplugged by its node's mode
    #: instead, and Ryubing reads `seats` itself.
    manettes_par_liens: bool = False


def controller_devices(devices: list[str], launch: EngineLaunch, uid: str, gid: str) -> list[str]:
    """The engine's controllers as Docker arguments, in seat order.

    By default each node keeps its host path. With `manettes_par_liens` (ADR D85) each
    node enters as /dev/nel3ab/pN: the same node and the same device rule, under
    another path. /dev/input becomes an empty tmpfs owned by the engine's account,
    where the launcher's seat follower places a link to /dev/nel3ab/pN for each taken
    seat and removes it when the seat empties: SDL drops a controller only when its
    path disappears, and a mode change leaves an open one in place (Cuphead and Sonic
    twins, lab of 2026-12-07). No capability and no device rule is added: a link can
    only lead to a node the engine already holds. NEL3AB_MANETTES_PAR_LIENS tells the
    launcher, from this same decision, so the two never disagree.
    """
    chosen = devices[: launch.controllers]
    if not launch.manettes_par_liens:
        return [argument for device in chosen for argument in ("--device", device)]
    args = []
    for seat, device in enumerate(chosen, start=1):
        args.extend(["--device", f"{device}:/dev/nel3ab/p{seat}"])
    args.extend(["--tmpfs", f"/dev/input:uid={uid},gid={gid},mode=0755"])
    args.extend(["-e", "NEL3AB_MANETTES_PAR_LIENS=1"])
    return args


def read_devices(pads: Path, deadline: float) -> list[str]:
    """The helper's devices.json, read once it is whole; waited for until `deadline`.

    The helper renames it into place whole (`publish_devices` in pads.py). Before
    8 December 2026 it used `write_text`, which creates the file empty and fills it
    afterwards, and the room read it as soon as it existed: on a loaded machine it
    stopped on JSONDecodeError before its engine (labo Switch, §10). Absent, empty or
    not yet valid JSON, the file is read again after 50 ms, never taken as final;
    past the deadline the controllers did not start. Read from the folder's
    descriptor, without following a link nor waiting on a pipe (ADR D36): a link, or
    anything but a regular file, refuses the room. Four device paths take about a
    hundred bytes; more than 64 KiB refuses the room too.
    """
    lieu = pads / "devices.json"
    drapeaux = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    dossier = os.open(pads, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        while True:
            try:
                fd = os.open(lieu.name, drapeaux, dir_fd=dossier)
            except FileNotFoundError:
                fd = None
            except OSError as erreur:
                if erreur.errno != errno.ELOOP:
                    raise
                raise OSError(
                    erreur.errno, "the host follows no link to devices.json", str(lieu)
                ) from erreur
            if fd is not None:
                with os.fdopen(fd, "rb") as flux:
                    if not stat.S_ISREG(os.fstat(flux.fileno()).st_mode):
                        raise OSError(errno.EINVAL, "not a regular file", str(lieu))
                    contenu = flux.read((1 << 16) + 1)
                if len(contenu) > 1 << 16:
                    raise RuntimeError(f"{lieu} is larger than 64 KiB")
                try:
                    return json.loads(contenu)
                except ValueError:
                    # JSONDecodeError, and UnicodeDecodeError on a cut character:
                    # the helper has not finished it yet.
                    pass
            if time.monotonic() >= deadline:
                raise RuntimeError("Virtual controllers did not start")
            time.sleep(0.05)
    finally:
        os.close(dossier)


#: LE PORTEUR (ADR D81, décision du propriétaire du 7 décembre 2026). Un moteur ne quitte
#: `--network none` que par lui: un petit conteneur par partie, sur un réseau Docker
#: interne dont la passerelle n'a aucune adresse côté hôte, qui ajoute UNE route à son
#: espace réseau puis dort. Le moteur part avec `--network container:<porteur>`: il voit
#: ce réseau et rien d'autre, sans aucun droit (`--cap-drop=ALL` reste le sien), et le
#: droit d'ajouter la route (NET_ADMIN) reste au porteur.
#:
#: POURQUOI une route. Au départ, RPCS3 fait un connect() UDP vers 8.8.8.8 pour connaître
#: sa propre adresse; ce connect() n'envoie aucun paquet. Sans route, il écrit « NPHandler:
#: connect to discover local ip failed: 101 » et se déclare hors ligne pour toute la
#: partie (labo lbp-niveaux/serveur, jumeau n4, 6 décembre 2026). Un réseau interne n'a pas
#: de route par défaut.
#:
#: POURQUOI `serve` le lance, et pas l'adaptateur. `room_held` prend le verrou de la salle
#: et arrête ses orphelins; un départ refusé ne lance aucun conteneur. Un porteur lancé
#: dans `preparer` partait avant ce verrou (contre-lecture du 6 décembre 2026). Il porte
#: l'étiquette de la salle et le nom du moteur suivi de PORTEUR: celui qu'un adaptateur
#: tué laisse est un orphelin comme un autre, que `stop_orphans` arrête au départ suivant
#: de la MÊME salle (son filtre est l'étiquette), jamais celui d'une autre salle.
#:
#: Ce que le labo a prouvé (6 décembre 2026, Docker 29.3.0): la forme de la commande, sauf
#: trois écarts. La route y était ajoutée par la commande du conteneur (`sh -c "ip route
#: add ... && exec sleep 86400"`); ici par un `docker exec` qui rend la main quand la route
#: est là, sans course avec le départ du moteur et sans borne d'un jour. `--init` fait
#: finir le sommeil sur SIGTERM (un `sleep` en processus 1 l'ignore, et `stop_orphans`
#: attendrait 40 s). `--pull=never`: une image absente refuse le départ au lieu d'aller la
#: chercher sur Internet. Aucun des trois n'a tourné: le labo final les essaie.
#:
#: L'ÉTIQUETTE DU COMPTE. Le porteur d'un moteur en ligne porte aussi ETIQUETTE_COMPTE,
#: une valeur opaque que l'adaptateur dérive du compte (`adaptateur.etiquette_du_compte`):
#: ni pseudo, ni NPID, ni clé de personne en clair. Le porteur vit autant que le moteur,
#: qui n'a d'espace réseau que le sien: tant qu'un porteur porte l'étiquette d'un compte,
#: un moteur est peut-être connecté à RPCN sous ce compte, même si le script de sa salle
#: est mort (labo final bis du 7 décembre 2026, B4). L'adaptateur le lit avant de partir
#: en ligne (`adaptateur.tenir_le_compte`).
PORTEUR = "-porteur"
ETIQUETTE_COMPTE = "nel3ab.lbp.compte"
VALEUR_DE_COMPTE = re.compile(r"[0-9a-f]{16}")
#: L'option d'un réseau bridge dont la passerelle n'a aucune adresse côté hôte, et la
#: valeur qui le dit: `docker network inspect` du labo (journaux/reseau-inspect.json).
PASSERELLE = "com.docker.network.bridge.gateway_mode_ipv4"
ISOLEE = "isolated"
#: Un nom de réseau Docker (`[a-zA-Z0-9][a-zA-Z0-9_.-]`), sans deux-points: jamais
#: « container:… », jamais un chemin.
NOM_DE_RESEAU = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
#: Une image tirée par empreinte, jamais par étiquette: « busybox@sha256:<64 hex> ».
IMAGE_PAR_EMPREINTE = re.compile(r"[a-z0-9]+(?:[._/-][a-z0-9]+)*@sha256:[0-9a-f]{64}")
#: Ce que `etat_du_reseau` répond quand le réseau ne convient pas.
RESEAU_ABSENT = "docker ne connaît pas ce réseau, ou ne répond pas"
RESEAU_ILLISIBLE = "la réponse de docker network inspect ne se lit pas"
RESEAU_OUVERT = "le réseau n'est pas interne"
RESEAU_NON_ISOLE = "la passerelle du réseau n'est pas isolée"


def forme_du_porteur(porteur: Porteur) -> None:
    """Un porteur bien formé, ou un refus avant toute commande Docker."""
    if not isinstance(porteur.reseau, str) or not NOM_DE_RESEAU.fullmatch(porteur.reseau):
        raise ValueError(f"porter network must be a Docker network name, not {porteur.reseau!r}")
    if not isinstance(porteur.image, str) or not IMAGE_PAR_EMPREINTE.fullmatch(porteur.image):
        raise ValueError(f"porter image must be name@sha256:<64 hex>, not {porteur.image!r}")
    try:
        route = ipaddress.IPv4Network(porteur.route)
    except (TypeError, ValueError):
        route = None
    if route is None or str(route) != porteur.route:
        raise ValueError(
            f"porter route must be an IPv4 network like 8.8.8.8/32, not {porteur.route!r}"
        )
    if porteur.compte is not None and not (
        isinstance(porteur.compte, str) and VALEUR_DE_COMPTE.fullmatch(porteur.compte)
    ):
        raise ValueError("porter account label must be 16 lower case hex digits")


def demander(*args: str) -> subprocess.CompletedProcess:
    """Comme `run`, sans lever: la réponse de docker se lit, son échec compris."""
    return subprocess.run(args, capture_output=True, text=True, check=False)  # noqa: S603 -- programme fixe, tableau d'arguments


def etat_du_reseau(nom: str, reponse: subprocess.CompletedProcess) -> str | None:
    """None si `docker network inspect <nom>` dit un réseau interne à la passerelle isolée;
    sinon ce qui manque (RESEAU_*). Lit la réponse, ne lance rien.

    Docker 29.3 répond une liste d'un objet (`Name`, `Internal`, `Options`). Le nom est
    relu: `inspect` accepte aussi le début d'un identifiant de réseau."""
    if reponse.returncode != 0:
        return RESEAU_ABSENT
    try:
        lus = json.loads(reponse.stdout)
    except ValueError:
        return RESEAU_ILLISIBLE
    if not (isinstance(lus, list) and len(lus) == 1 and isinstance(lus[0], dict)):
        return RESEAU_ILLISIBLE
    (lu,) = lus
    if lu.get("Name") != nom:
        return RESEAU_ILLISIBLE
    if lu.get("Internal") is not True:
        return RESEAU_OUVERT
    options = lu.get("Options")
    if not isinstance(options, dict) or options.get(PASSERELLE) != ISOLEE:
        return RESEAU_NON_ISOLE
    return None


def verifier_le_porteur(porteur: Porteur) -> None:
    """Le porteur bien formé et son réseau interne et isolé, ou un refus.

    `serve` l'appelle avant `room_held` et avant tout `docker run`: un départ refusé ici
    n'a lancé que cette lecture. L'adaptateur l'a déjà lu dans `preparer` pour choisir
    d'être en ligne; ceci est la garde du socle, qui ne fait confiance à aucun plan."""
    forme_du_porteur(porteur)
    raison = etat_du_reseau(
        porteur.reseau, demander("docker", "network", "inspect", porteur.reseau)
    )
    if raison is not None:
        raise RuntimeError(f"Engine network {porteur.reseau} refused: {raison}")


def commande_du_porteur(porteur: Porteur, nom: str, salle: Path) -> list[str]:
    """Le `docker run` du porteur: root dans son conteneur avec NET_ADMIN seul, sans
    montage, sur son réseau, avec l'étiquette de la salle (labo: `service.py hote`), et
    celle du compte quand le moteur part en ligne."""
    compte = [] if porteur.compte is None else ["--label", f"{ETIQUETTE_COMPTE}={porteur.compte}"]
    return [
        "docker",
        "run",
        "-d",
        "--init",
        "--pull=never",
        "--name",
        nom,
        "--label",
        f"{ROOM_LABEL}={salle}",
        *compte,
        "--network",
        porteur.reseau,
        "--cap-drop=ALL",
        "--cap-add=NET_ADMIN",
        "--security-opt=no-new-privileges",
        "--pids-limit=16",
        "--memory=32m",
        porteur.image,
        "sleep",
        "2147483647",
    ]


def lancer_le_porteur(porteur: Porteur, nom: str, salle: Path) -> None:
    """Le porteur parti, puis sa route ajoutée; rend la main quand la route est là.

    Le `docker exec` prend les droits du conteneur (NET_ADMIN, root dans le conteneur).
    Un échec lève: le moteur ne part pas, et `serve` retire le porteur."""
    run(*commande_du_porteur(porteur, nom, salle), stdout=subprocess.DEVNULL)
    run("docker", "exec", nom, "ip", "route", "add", porteur.route, "dev", "eth0")


def dans_le_porteur(args: list[str], nom: str) -> list[str]:
    """La commande du moteur, son unique `--network none` remplacé par l'espace réseau du
    porteur. Autre chose qu'un seul `--network none` est une faute du socle: un refus."""
    places = [n for n, valeur in enumerate(args[:-1]) if valeur == "--network"]
    if len(places) != 1 or args[places[0] + 1] != "none":
        raise RuntimeError("the engine command must hold exactly one --network none")
    (place,) = places
    return [*args[: place + 1], f"container:{nom}", *args[place + 2 :]]


def retirer_le_porteur(nom: str) -> None:
    """Le porteur arrêté puis retiré, après le moteur. Ne lève jamais: il tourne pendant
    l'arrêt de la salle, parfois sur une autre erreur, qu'il ne doit pas remplacer. Son
    échec va sur la sortie d'erreur de la salle, que le journal du worker garde; le
    porteur reste alors un orphelin, que le départ suivant de la salle arrête."""
    for argv in (("docker", "stop", "--timeout", "5", nom), ("docker", "rm", nom)):
        try:
            fini = demander(*argv)
        except OSError as erreur:
            raison = str(erreur)
        else:
            if fini.returncode == 0:
                continue
            raison = f"{argv[1]}: {fini.returncode} {fini.stderr.strip()}"
        sys.stderr.write(json.dumps({"porteur_non_retire": nom, "raison": raison}) + "\n")
        sys.stderr.flush()
        return


class EngineWatch:
    """Whether the engine container still runs, asked of one `docker wait`.

    Until 2026-11-27 the room asked `docker inspect` at each turn of its loop,
    about twice a second for a whole game: two docker clients a second, about
    7 % of one core (MACH-2). `docker wait` blocks until the container stops,
    so the room only looks at its own child between turns. When it returns,
    one `docker inspect` tells a stopped engine from a client that failed while
    the engine runs; the room then starts a new client and goes on.
    """

    def __init__(self, engine: str) -> None:
        self.engine = engine
        self.client = self.start()

    def start(self):
        return subprocess.Popen(  # noqa: S603 -- private generated container name, fixed command
            ["/usr/bin/docker", "wait", self.engine],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def running(self) -> bool:
        if self.client.poll() is None:
            return True
        status = run(
            "docker",
            "inspect",
            "-f",
            "{{.State.Running}}",
            self.engine,
            capture_output=True,
            text=True,
        ).stdout.strip()
        if status != "true":
            return False
        self.client = self.start()
        return True

    def close(self) -> None:
        # The client only waits: stopping it never touches the container.
        if self.client.poll() is None:
            self.client.kill()
        self.client.wait()


class CaptureRestarts:
    """Whether a room may start its capture once more.

    Two rules. Three failures within a minute stop a capture that dies at once
    (the laboratory service's StartLimitBurst=3, 2026-09-08). And once a
    capture has sent a game picture, three failures in a row with no game
    picture between them stop a slow loop: on 2026-11-21 the Xbox 360 room
    restarted its capture 36 times, about 35.5 s apart, for 21 minutes after
    Xenia stopped presenting, and no restart brought the picture back.
    Before the first game picture only the first rule counts: a first launch
    that rebuilds its translation cache shows nothing for 4 minutes (Mario
    Tennis, carnet), and each capture then ends at its 90 s start limit.
    Only SHOWN_THEN_FAILED proves a game picture. Any other status is a doubt
    (docker exec's own failure, a signal, python3's own crash): it breaks a
    series without arming the second rule, so a doubt never stops a room.
    """

    #: The exit statuses of a capture that failed before sending any game
    #: picture, and after sending one (spikes/switch-room/capture.py, which
    #: holds the same numbers). python3 itself exits 1 on an uncaught exception,
    #: before any picture too, then 2 or 120; docker exec exits 125 to 127, or
    #: 128 and a signal number: 3 and 4 are none of them.
    NOTHING_SHOWN = 3
    SHOWN_THEN_FAILED = 4

    def __init__(self) -> None:
        self.starts: list[float] = []
        self.shown = False
        self.blank = 0

    def refused(self, now: float, ended: int | None) -> str | None:
        """Why the next capture must not start, or None if it may.

        `ended` is how the previous capture ended, None before the first.
        """
        if ended == self.SHOWN_THEN_FAILED:
            self.shown, self.blank = True, 0
        elif ended == self.NOTHING_SHOWN:
            if self.shown:
                self.blank += 1
        elif ended is not None:
            self.blank = 0
        self.starts = [at for at in self.starts if now - at < 60]
        if len(self.starts) >= 3:
            return "Capture failed three times in one minute"
        if self.blank >= 2:
            return "Capture failed three times in a row without a game picture between them"
        self.starts.append(now)
        return None
