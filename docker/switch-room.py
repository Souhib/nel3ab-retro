#!/usr/bin/env python3
"""Switch room adapter. Owns only its two containers and its private save slot.

The worker closes stdin to request a graceful stop. Capture stops first, then
Ryubing closes its window and flushes saves, then virtual controllers disappear.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import json
import os
import re
import selectors
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Collection, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import IO, NamedTuple

TOOLS = Path(__file__).resolve().parents[1] / "spikes/switch-room"


def run(*args: str, **kwargs):
    return subprocess.run(args, check=True, **kwargs)  # noqa: S603 -- fixed programs, argument arrays, no shell


def initialise(template: Path, slot: Path) -> None:
    """One complete root per game/slot. Never overwrite an existing progression."""
    if (slot / "data").is_dir():
        return
    slot.mkdir(parents=True, exist_ok=True)
    pending = slot / "data.pending"
    if pending.exists():
        shutil.rmtree(pending)
    shutil.copytree(template, pending)
    # Ryubing indexes save containers in its system filesystem. Removing the
    # user/save directory alone leaves dangling indexes: Tennis aborted with
    # ResultFsTargetNotFound on 2026-09-09. Keep metadata, empty both data banks.
    for bank in (pending / "bis/user/save").glob("*/*"):
        if bank.is_dir() and bank.name in ("0", "1"):
            for entry in bank.iterdir():
                if entry.is_dir() and not entry.is_symlink():
                    shutil.rmtree(entry)
                else:
                    entry.unlink()
    pending.rename(slot / "data")


def backup(slot: Path, garder: Collection[str] = ()) -> Path | None:
    """Copy a quiescent filesystem, including Ryubing's journal and metadata.

    Then keep only the most recent copies (`elaguer`, ADR D80). `garder` names
    copies a caller is about to read: the restore of docker/switch-saves.py
    copies the present state first, and that copy must not prune the one chosen.
    """
    source = sans_lien(slot, "data", "bis", "user")
    if not source.exists():
        return None
    target = dossier_sans_lien(slot, "backups") / time.strftime("%Y%m%dT%H%M%S", time.gmtime())
    if target.exists():
        target = target.with_name(target.name + f"-{time.time_ns()}")
    # A link in the save is copied as a link: never read, never followed.
    shutil.copytree(source, target, symlinks=True)
    elaguer(slot, (target.name, *garder))
    return target


#: Les emplacements de sauvegarde qu'une salle peut demander.
#:
#: Les deux de la salle, ou celui d'une personne. Un SEUL segment, sans barre ni
#: point: ce texte vient du worker et sert à construire un chemin sous l'état
#: des jeux, donc un `..` ou une barre y ouvrirait n'importe quel dossier.
SLOT = r"^(neuve|debloquee|joueur-[a-z0-9][a-z0-9-]*)$"
#: Le message d'un lien refusé, suivi du chemin où il se trouve.
REFUS = "l'hôte ne suit aucun lien de l'emplacement"


# L'hôte ne suit aucun lien dans un emplacement: le conteneur le monte en
# écriture sous le compte de l'hôte, et un moteur compromis pourrait y laisser
# un lien vers un fichier de l'hôte (relecture du 22 novembre 2026). Les quatre
# fonctions suivantes sont celles de moteurs/socle/emplacement.py, à l'identique
# (moteurs/socle/test_differentiel.py compare leur arbre).


def descendre(racine: Path, parties: Sequence[str]) -> int:
    """Le descripteur de `racine/parties`, chaque niveau créé s'il manque.

    Chaque niveau s'ouvre depuis le précédent avec O_NOFOLLOW: un lien est
    refusé (ELOOP) au lieu d'être suivi, même s'il apparaissait entre deux
    niveaux. `racine` est l'emplacement, que l'hôte a créé et que le conteneur
    ne peut pas remplacer: c'est la racine de son montage.
    """
    dossier = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(racine, dossier)
    courant = racine
    try:
        for partie in parties:
            if partie in ("", ".", "..") or "/" in partie:
                raise ValueError(f"{partie!r} n'est pas un nom de dossier")
            courant = courant / partie
            with contextlib.suppress(FileExistsError):
                os.mkdir(partie, dir_fd=fd)
            try:
                suivant = os.open(partie, dossier, dir_fd=fd)
            except OSError as erreur:
                if erreur.errno != errno.ELOOP:
                    raise
                raise OSError(erreur.errno, REFUS, str(courant)) from erreur
            os.close(fd)
            fd = suivant
    except BaseException:
        os.close(fd)
        raise
    return fd


@contextmanager
def ouvrir_sans_lien(
    racine: Path, *chemin: str, mode: str = "w", neuf: bool = False
) -> Iterator[IO]:
    """`racine/chemin` ouvert en écriture, ses dossiers créés, sans suivre aucun lien.

    `neuf` refuse un fichier déjà là, lien compris (FileExistsError). Sinon le
    fichier est vidé, comme `open("w")`. O_NONBLOCK: un tube nommé posé à sa
    place est refusé tout de suite au lieu de faire attendre l'hôte, puis seul
    un fichier ordinaire est accepté.
    """
    *parties, nom = chemin
    lieu = racine.joinpath(*chemin)
    drapeaux = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
    drapeaux |= os.O_EXCL if neuf else os.O_TRUNC
    fd_dossier = descendre(racine, parties)

    def depuis_le_dossier(_chemin: str, _drapeaux: int) -> int:
        return os.open(nom, drapeaux, 0o666, dir_fd=fd_dossier)

    try:
        # `open` garde `lieu` comme nom du fichier, ce que les journaux montrent.
        fichier = open(lieu, mode, opener=depuis_le_dossier)  # noqa: SIM115 -- fermé par le `with` plus bas
    except OSError as erreur:
        if erreur.errno != errno.ELOOP:
            raise
        raise OSError(erreur.errno, REFUS, str(lieu)) from erreur
    finally:
        os.close(fd_dossier)
    with fichier:
        if not stat.S_ISREG(os.fstat(fichier.fileno()).st_mode):
            raise OSError(errno.EINVAL, "pas un fichier ordinaire", str(lieu))
        os.set_blocking(fichier.fileno(), True)
        yield fichier


def dossier_sans_lien(racine: Path, *parties: str) -> Path:
    """`racine/parties`, créé niveau par niveau, sans passer par aucun lien.

    `racine` est créée si elle manque, comme le faisait `mkdir(parents=True)`:
    son chemin appartient à l'hôte, le conteneur ne voit que son contenu.
    """
    racine.mkdir(parents=True, exist_ok=True)
    os.close(descendre(racine, parties))
    return racine.joinpath(*parties)


def sans_lien(racine: Path, *parties: str) -> Path:
    """`racine/parties`, refusé si un lien se trouve sur son chemin.

    Pour une copie, que `shutil` fait par chemins: elle ne se fait que quand le
    conteneur est arrêté (avant le lancement, ou dans `stop_engine` après
    `docker stop`), donc aucun lien ne peut apparaître entre ce contrôle et la
    copie. Un niveau absent arrête le contrôle: rien n'existe au-delà.
    """
    courant = racine
    for partie in parties:
        courant = courant / partie
        if courant.is_symlink():
            raise OSError(errno.ELOOP, REFUS, str(courant))
        if not courant.exists():
            break
    return racine.joinpath(*parties)


# Les copies de `backup` ne gardent que les plus récentes (ADR D80). Les deux
# constantes et `elaguer` sont celles de moteurs/socle/elagage.py, à l'identique
# (moteurs/socle/test_elagage.py compare leur arbre). La Switch 2 et la Xbox 360
# d'avant le socle les prennent ici (`room.elaguer`).

#: Les copies qu'un emplacement garde, celle qui vient d'être faite comprise.
#: Mesuré le 6 décembre 2026: voir moteurs/socle/elagage.py.
COPIES_GARDEES = 20
#: Le nom que `backup` donne à une copie: sa date UTC à la seconde, et parfois
#: ses nanosecondes (deux copies dans la même seconde, ou toujours selon la salle).
COPIE = re.compile(r"([0-9]{8}T[0-9]{6})(?:-([0-9]+))?")


def elaguer(emplacement: Path, garder: Collection[str]) -> list[str]:
    """Retire de `emplacement/backups` les copies au-delà des COPIES_GARDEES plus récentes.

    `garder` nomme des copies jamais retirées, quel que soit leur rang: celle que
    `backup` vient de faire, même si une copie posée là porte une date plus récente,
    et celle qu'une restauration va lire (`docker/switch-saves.py`). `backup`
    l'appelle APRÈS sa copie: une copie qui échoue lève avant, et rien n'est retiré.

    Une copie qui ne se retire pas est dite sur la sortie d'erreur, que le worker
    garde dans son journal, et la suivante est essayée: l'élagage n'arrête ni une
    partie qui commence, ni ce que `stop_engine` fait après la copie de fin (le
    journal du moteur). Un lien à la place de `backups` est refusé (OSError), comme
    la copie elle-même l'a déjà refusé.

    Rend les noms retirés, du plus ancien au plus récent.
    """
    fd = descendre(emplacement, ("backups",))
    retirees: list[str] = []
    refusees: list[dict[str, str]] = []
    try:
        copies = []
        for nom in os.listdir(fd):
            trouve = COPIE.fullmatch(nom)
            if trouve is None:
                continue
            try:
                time.strptime(trouve[1], "%Y%m%dT%H%M%S")
                etat = os.stat(nom, dir_fd=fd, follow_symlinks=False)
            except (ValueError, FileNotFoundError):
                continue
            if stat.S_ISDIR(etat.st_mode):
                copies.append((trouve[1], int(trouve[2] or 0), nom))
        copies.sort()
        for _date, _ns, nom in copies[: max(0, len(copies) - COPIES_GARDEES)]:
            if nom in garder:
                continue
            try:
                shutil.rmtree(nom, dir_fd=fd)
            except (OSError, NotImplementedError) as erreur:
                # NotImplementedError: un `shutil` qui ne sait pas retirer par
                # descripteur (`rmtree(dir_fd=)`) ne retire rien, plutôt que de
                # suivre un chemin où un lien pourrait apparaître.
                raison = erreur.strerror if isinstance(erreur, OSError) else None
                refusees.append({"copie": nom, "erreur": raison or str(erreur)})
            else:
                retirees.append(nom)
    finally:
        os.close(fd)
    if retirees or refusees:
        ligne = {"copies_retirees": retirees, "copies_non_retirees": refusees}
        sys.stderr.write(json.dumps(ligne) + "\n")
        sys.stderr.flush()
    return retirees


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


def main() -> None:
    rom, title, choice, pads = sys.argv[1:]
    if (
        len(title) != 16
        or any(c not in "0123456789abcdef" for c in title)
        or not re.fullmatch(SLOT, choice)
    ):
        raise ValueError("Invalid Switch title or save slot")
    config = json.loads(Path(os.environ["NEL3AB_SWITCH_CONFIG"]).read_text())
    root = Path(config["state"]).resolve()
    slot = root / title / choice
    slot.mkdir(parents=True, exist_ok=True)
    with ouvrir_sans_lien(slot, "running.lock") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        initialise(Path(config["template"]), slot)
        contenus_du_titre(slot)
        backup(slot)
        serve(config, Path(rom).resolve(), slot, Path(pads).resolve())


#: Les listes qu'un titre tient à côté de ses emplacements, `<state>/<titre>/<nom>`,
#: et que Ryubing lit dans `data/games/<titre>/` de chaque emplacement: la mise à
#: jour choisie, puis les contenus additionnels.
#:
#: Jusqu'au 7 décembre 2026, ces deux listes vivaient dans `neuve` et `debloquee`
#: seulement (switch-dlc.py écrivait les deux, la mise à jour s'y posait à la
#: main). Un emplacement personnel, copié du gabarit, n'en avait aucune: les trois
#: emplacements personnels de Smash de la machine démarraient la v1.0.0 sans
#: contenu additionnel, quand `debloquee` démarrait la v13.0.5 avec ses 99 (leurs
#: emulator.log, lus ce jour-là).
CONTENUS = ("updates.json", "dlc.json")
#: La plus longue liste de la machine le 7 décembre 2026: le `dlc.json` des 99
#: contenus de Smash, 25 742 octets. 1 Mio en tient environ 4 000.
CONTENUS_MAX = 1 << 20
#: Le message d'un lien refusé dans le dossier du titre, suivi de son chemin.
REFUS_TITRE = "l'hôte ne suit aucun lien du dossier du titre"


def ouvrir_liste(fd_dossier: int, nom: str, lieu: Path, refus: str) -> int | None:
    """`nom` ouvert en lecture depuis `fd_dossier`, ou None s'il n'existe pas.

    Sans suivre de lien (refusé avec `refus`) et sans attendre un tube
    (O_NONBLOCK): autre chose qu'un fichier ordinaire refuse la salle.
    """
    drapeaux = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    try:
        fd = os.open(nom, drapeaux, dir_fd=fd_dossier)
    except FileNotFoundError:
        return None
    except OSError as erreur:
        if erreur.errno != errno.ELOOP:
            raise
        raise OSError(erreur.errno, refus, str(lieu)) from erreur
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError(errno.EINVAL, "pas un fichier ordinaire", str(lieu))
    return fd


def lire_borne(fd: int, lieu: Path) -> bytes:
    """Le contenu d'une liste ouverte, CONTENUS_MAX octets au plus; au-delà, la salle refuse."""
    with os.fdopen(fd, "rb") as flux:
        contenu = flux.read(CONTENUS_MAX + 1)
    if len(contenu) > CONTENUS_MAX:
        raise ValueError(f"{lieu} dépasse {CONTENUS_MAX} octets")
    return contenu


def lire_liste(fd_titre: int, nom: str, lieu: Path) -> bytes | None:
    """`nom` du dossier du titre, ou None s'il n'existe pas.

    Sans suivre de lien et sans attendre un tube (O_NONBLOCK): seul un fichier
    ordinaire de CONTENUS_MAX octets au plus est lu, le reste refuse la salle.
    """
    fd = ouvrir_liste(fd_titre, nom, lieu, REFUS_TITRE)
    return None if fd is None else lire_borne(fd, lieu)


def copie_de_liste(slot: Path, nom: str) -> int | None:
    """La copie `nom` d'une liste dans l'emplacement, ouverte en lecture, ou None.

    Le chemin `data/games/<titre>` est descendu niveau par niveau avec
    O_NOFOLLOW, sans rien créer: un niveau absent veut dire aucune copie, un
    lien sur le chemin ou à la place de la copie refuse la salle (ADR D36), et
    autre chose qu'un fichier ordinaire aussi. Le conteneur écrit ce dossier:
    jusqu'au 8 décembre 2026, `update_mount` y lisait les listes par leur
    chemin, et suivait un lien laissé à leur place.
    """
    drapeaux = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(slot, drapeaux)
    except FileNotFoundError:
        return None
    courant = slot
    for partie in ("data", "games", slot.parent.name):
        courant = courant / partie
        try:
            suivant = os.open(partie, drapeaux, dir_fd=fd)
        except FileNotFoundError:
            os.close(fd)
            return None
        except OSError as erreur:
            # Un lien vers un dossier donne ENOTDIR sous O_DIRECTORY, et non
            # ELOOP (Linux 7.0, mesuré le 8 décembre 2026): le refus le nomme
            # quand même, un fichier ordinaire à cette place garde son erreur.
            try:
                lien = stat.S_ISLNK(os.stat(partie, dir_fd=fd, follow_symlinks=False).st_mode)
            finally:
                os.close(fd)
            if not lien:
                raise
            raise OSError(errno.ELOOP, REFUS, str(courant)) from erreur
        os.close(fd)
        fd = suivant
    try:
        return ouvrir_liste(fd, nom, courant / nom, REFUS)
    finally:
        os.close(fd)


def contenus_du_titre(slot: Path) -> list[str]:
    """Pose dans l'emplacement les listes que son titre tient, à chaque départ.

    Un seul écrivain par fichier. La liste du titre est écrite par switch-dlc.py
    (les contenus) ou par le propriétaire (la mise à jour), dans un dossier
    qu'aucun conteneur ne monte: un conteneur ne voit que son emplacement et les
    caches partagés `cache` et `mesa`. La copie de l'emplacement n'est écrite
    que par la salle, ici, emplacement verrouillé et avant tout conteneur. Elle
    est récrite à chaque départ: une liste changée au titre atteint chaque
    emplacement, présent ou futur, à son départ suivant, et une copie que le
    moteur aurait changée ne survit pas à la partie.

    Une liste absente du titre laisse la copie de l'emplacement telle quelle:
    un titre dont les listes ne sont pas encore remontées garde celles de
    `neuve` et `debloquee`. Ce n'est pas muet: la salle nomme au journal chaque
    copie gardée sans liste du titre (`listes_gardees_sans_titre`). Pour retirer
    les contenus de chaque emplacement, le titre tient une liste vide (`[]`),
    et pour la mise à jour, aucune choisie (docs/switch-room.md).

    Aucun lien n'est suivi (ADR D36): ni dans le dossier du titre, ni sur le
    chemin de la copie. Les listes du titre ET le chemin de chaque copie sont
    lus avant la première écriture: un refus, d'un côté comme de l'autre, ne
    pose aucune liste (relecture du 8 décembre 2026; avant, un lien à la place
    de la copie de `dlc.json` laissait celle de `updates.json` déjà posée).
    Chaque écriture refuse encore un lien elle-même. `update_mount` vérifie
    ensuite que chaque fichier listé existe. Rend les noms posés.
    """
    titre = slot.parent
    fd = descendre(titre, ())
    try:
        lues = {nom: lire_liste(fd, nom, titre / nom) for nom in CONTENUS}
    finally:
        os.close(fd)
    copies = {}
    for nom in CONTENUS:
        ouverte = copie_de_liste(slot, nom)
        copies[nom] = ouverte is not None
        if ouverte is not None:
            os.close(ouverte)
    posees = []
    for nom, contenu in lues.items():
        if contenu is None:
            continue
        with ouvrir_sans_lien(slot, "data", "games", titre.name, nom, mode="wb") as flux:
            flux.write(contenu)
        posees.append(nom)
    gardees = [nom for nom in CONTENUS if lues[nom] is None and copies[nom]]
    if gardees:
        sys.stderr.write(json.dumps({"listes_gardees_sans_titre": gardees}) + "\n")
        sys.stderr.flush()
    return posees


def update_mount(config: dict, slot: Path) -> list[str]:
    """Never silently run a game without its selected update or its add-ons.

    Ryubing skips a missing add-on with a warning: Smash would start without
    the fighters bought for it. Add-ons live in the same private folder.

    The slot's two lists are read through `copie_de_liste`, never through a
    link: the container writes this folder (ADR D36).
    """
    lues = {}
    for nom in CONTENUS:
        fd = copie_de_liste(slot, nom)
        lieu = slot / "data/games" / slot.parent.name / nom
        lues[nom] = None if fd is None else json.loads(lire_borne(fd, lieu))
    wanted = []
    if lues["updates.json"] is not None and (selected := lues["updates.json"].get("selected")):
        wanted.append(selected)
    if lues["dlc.json"] is not None:
        wanted += [container["path"] for container in lues["dlc.json"]]
    if not wanted:
        return []
    prefix = Path("/run-data/updates")
    if "updates" not in config:
        raise ValueError("Selected Switch content requires its private updates directory")
    root = Path(config["updates"]).resolve()
    for selected in wanted:
        guest = Path(selected)
        if not guest.is_relative_to(prefix) or ".." in guest.parts:
            raise ValueError("Selected Switch content must stay in the updates directory")
        if not (root / guest.relative_to(prefix)).is_file():
            raise ValueError("Selected Switch content is missing; refusing to start without it")
    return ["-v", f"{root}:/run-data/updates:ro"]


def linked(root: Path, path: Path) -> bool:
    """Whether a link lies between `root` and `path`, `path` included."""
    current = root
    for part in path.relative_to(root).parts:
        current = current / part
        if current.is_symlink():
            return True
    return False


def cache_mounts(slot: Path) -> list[str]:
    """One shader and driver cache per game, shared by all its save slots.

    A cache holds no progression: it only saves the work of preparing a shader
    or translating a function, which is the same in both slots. Kept apart,
    each slot paid that work again (Smash, 2026-09-11).
    """
    title = slot.parent.name
    for name, pattern in (
        ("cache", f"*/data/games/{title}/cache"),
        ("mesa", "*/home/.cache/mesa_shader_cache"),
    ):
        shared = slot.parent / name
        if shared.exists():
            continue
        # The fullest slot seeds the shared cache, once, rather than the emptiest.
        # A slot is written by its container: a candidate reached through a
        # link could be any folder of the host, so it is never a candidate.
        found = sorted(
            (
                path
                for path in slot.parent.glob(pattern)
                if path.is_dir() and not linked(slot.parent, path)
            ),
            key=lambda path: sum(f.stat().st_size for f in path.rglob("*") if f.is_file()),
        )
        pending = slot.parent / f"{name}.pending"
        if pending.exists():
            shutil.rmtree(pending)
        if found:
            shutil.copytree(found[-1], pending, symlinks=True)
        else:
            pending.mkdir(parents=True)
        pending.rename(shared)
    # Docker would create a missing mount point as root inside the slot.
    for inside in (
        ("data", "games", title, "cache"),
        ("home", ".cache", "mesa_shader_cache"),
    ):
        dossier_sans_lien(slot, *inside)
    return [
        "-v",
        f"{slot.parent / 'cache'}:/run-data/data/games/{title}/cache",
        "-v",
        f"{slot.parent / 'mesa'}:/run-data/home/.cache/mesa_shader_cache",
    ]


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


def ryubing_collector(config: dict) -> list[str]:
    """Ryubing's .NET garbage collector, checked before any container starts.

    Only Ryubing runs on .NET: Eden and Xenia share `engine_environment`, not
    this. The default one, workstation, does a blocking collection on one
    thread: on 2026-11-28 a compacting one stopped Smash for 837 ms during
    play (ADR D56). Server GC shares that work between heaps.
    """
    # Four heaps, measured on Smash A B B A: the first compacting collection
    # took 386 and 401 ms against 597 to 627, and after the first minute no
    # pause passed 28 ms (68 ms in workstation). Eight heaps compacted faster
    # (238 and 317 ms) but made gen0 collections last 134 and 135 ms. A fixed
    # count also turns off .NET 10's adaptive mode, which starts with one heap
    # and sets ConserveMemory=5 (gc.cpp). Not pinned to cores, which the room
    # shares with its capture. Cost: 1.2 to 1.6 GB more for the container.
    # The values are hexadecimal for the runtime: 4 is 4.
    collectors = {
        "workstation": [],
        "server": [
            "-e",
            "DOTNET_gcServer=1",
            "-e",
            "DOTNET_GCHeapCount=4",
            "-e",
            "DOTNET_GCNoAffinitize=1",
        ],
    }
    collector = config.get("garbage_collector", "server")
    if type(collector) is not str or collector not in collectors:
        raise ValueError(f"garbage_collector must be workstation or server, not {collector!r}")
    return collectors[collector]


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
    #: This copy never reads it: only the socle's `serve` starts a porter, and a
    #: Switch room never asks for one. test_differentiel.py keeps both copies equal.
    porteur: Porteur | None = None
    #: True: an empty seat's controller is unplugged for the engine by a link that the
    #: launcher's seat follower removes (`controller_devices`, ADR D85). The Xbox 360
    #: room asks for it through this copy; a Switch room never does, Ryubing reads
    #: `seats` itself.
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


#: The engine settings the room owns, with the values Ryubing 475615f accepts.
#:
#: Ryubing without a window never reads Config.json: HeadlessRyujinx.cs:148-151
#: calls InheritMainConfig only with --use-main-config, and the configuration is
#: built from the command line (HeadlessRyujinx.Init.cs:216-252). On 2026-11-26
#: the log said « BackendThreading set to: On » (Config.json read) then
#: « Backend Threading (Auto): True » (value used): the 16 September change to
#: Config.json never took effect. Each default is the value in effect that night:
#: Switch (Options.cs:309), Auto, which Vulkan turns into threaded
#: (VulkanRenderer.cs:111), and HostMapped, which the room already passed.
#: --use-main-config stays off: thirteen saved Config.json files have drifted
#: (versions 70 and 73), and the room would then depend on each of them.
#: The names are case sensitive, as the engine's parser is (Parser.Default).
ENGINE_SETTINGS = (
    # Custom is left out: it needs --custom-refresh-rate, which the room does not
    # own yet, and the engine would then run at its own default of 90 Hz.
    ("vsync_mode", "--vsync-mode", "Switch", ("Switch", "Unbounded")),
    ("backend_threading", "--backend-threading", "Auto", ("Auto", "Off", "On")),
    (
        "memory_manager_mode",
        "--memory-manager-mode",
        "HostMapped",
        ("SoftwarePageTable", "HostMapped", "HostMappedUnsafe"),
    ),
)


def engine_settings(config: dict) -> list[str]:
    """Each engine setting on the command line, refused before Docker when unknown."""
    arguments = []
    for key, flag, default, accepted in ENGINE_SETTINGS:
        value = config.get(key, default)
        if type(value) is not str or value not in accepted:
            raise ValueError(f"{key} must be one of {', '.join(accepted)}, not {value!r}")
        arguments += [flag, value]
    return arguments


def ryubing_launch(config: dict, rom: Path, slot: Path) -> EngineLaunch:
    # Checked before the profile is written and before any container starts.
    settings = engine_settings(config)
    collector = ryubing_collector(config)
    profile = ("data", "profiles", "controller", "nel3ab.json")
    with ouvrir_sans_lien(slot, *profile, mode="wb") as stream:
        stream.write((TOOLS / "ryubing-pro-controller.json").read_bytes())
    # The room starts the executable itself, not the Ryujinx.sh shipped beside it.
    # That launcher adds LANG=C.UTF-8 (runtime.sh sets LC_ALL=C.UTF-8, which wins
    # over LANG) and DOTNET_EnableAlternateStackCheck=1, which the room omits.
    # Why upstream sets the second one is not established here: on 2026-11-27 the
    # commit that added it could not be read without the network, and no failure
    # is linked to its absence (twenty starts and stops, all exit code 0, on
    # 2026-09-10; exit code 0 on 2026-11-26). Adding it is a change to measure,
    # with a case that fails without it, not a fix (RYU-13).
    command = [
        "/emulator/publish/Ryujinx",
        "--no-gui",
        "--root-data-dir",
        "/run-data/data",
        "--fullscreen",
        *settings,
        "--graphics-backend",
        "Vulkan",
        "--ignore-controller-applet",
    ]
    for seat in range(1, 5):
        command.extend(
            [
                f"--input-id-{seat}",
                f"{seat - 1}-00000003-045e-0000-8e02-000014010000",
                f"--input-profile-{seat}",
                "nel3ab",
            ]
        )
    command.append(f"/game/input{rom.suffix}")
    return EngineLaunch(
        [*engine_environment(config), *collector],
        [*update_mount(config, slot), *cache_mounts(slot)],
        command,
        4,
    )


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


def serve(
    config: dict,
    rom: Path,
    slot: Path,
    pads: Path,
    launch: EngineLaunch | None = None,
    snapshot=backup,
) -> None:
    # Instance names follow the private runtime, so integration rooms cannot
    # stop the production room. Docker refuses duplicates instead of stealing.
    token = pads.name
    engine = f"nel3ab-switch-{token}"
    helper = f"{engine}-pads"
    image = config["image"]
    launch = launch if launch is not None else ryubing_launch(config, rom, slot)
    if launch.controllers not in (1, 4):
        raise ValueError("A room must launch one or four controllers")
    # The seat follower links four seats from `seats` and devices.json (ADR D85): with
    # one controller it would refuse in the engine's launcher, the game would not start
    # (exit 150), and the reason would sit in the slot. No plan asks for it; refused here,
    # before any container, with its reason.
    if launch.manettes_par_liens and launch.controllers != 4:
        raise ValueError("Unplugging empty seats by link needs the four controllers")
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
        devices = read_devices(pads, deadline)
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


def stop_engine(engine: str, slot: Path, capture, snapshot=backup) -> None:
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


if __name__ == "__main__":
    main()
