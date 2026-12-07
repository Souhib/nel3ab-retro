#!/usr/bin/env python3
"""Les manettes branchées: une place libre est une manette débranchée pour le moteur (ADR D85).

    python3 manettes_branchees.py noeuds --pid N --trace F --journal-moteur F
    python3 manettes_branchees.py liens --pid N --trace F

Lancé par le lanceur d'un moteur (rpcs3.sh, shadps4.sh, xenia.sh) DANS le conteneur du
moteur, sous son compte, avant son `exec`: il n'a aucun droit que le moteur n'ait déjà. Il
lit deux fichiers du dossier privé de la partie (`/pads`):

- `seats`, les places branchées, que le worker réécrit dès qu'elles changent (`Connected`
  et `write_seats` dans ingress.rs): une place prise se branche tout de suite, une place
  quittée se débranche 5 s plus tard (SEAT_GRACE), et la place 1 reste branchée quand
  personne n'est assis. Ryubing lit le même fichier depuis le 10 septembre 2026
  (`ryubing-seats.patch`). Aucune règle de plus ici: la place 1 n'est pas gardée quand
  la 2 joue seule (réponse du propriétaire du 7 décembre 2026, le joueur change lui-même
  de place);
- `devices.json`, les quatre nœuds de pads.py dans l'ordre des places.

POURQUOI deux façons de débrancher (labo du mécanisme, 7 décembre 2026,
nel3ab-labo/manettes-branchees/labo-mecanisme/rapport.md).

- `noeuds`, pour RPCS3. Il lie ses manettes par leur nom au départ du fil des manettes
  (`Init`), puis teste `access(R_OK)` sur chaque nœud à chaque passage: un nœud en 0000
  donne « Joystick … is not present or accessible anymore » puis « Evdev device N
  disconnected », et le jeu voit la manette partir; de retour en 0600, « Evdev device N
  connected », et le jeu la voit revenir. LittleBigPlanet 1 a alors fait entrer un seul
  Sackboy au lieu de quatre (jumeaux A1 et F0 sans suiveur: quatre). Mais un nœud
  illisible au moment d'un `Init` n'est JAMAIS lié ensuite: le suiveur laisse donc les
  quatre nœuds lisibles jusqu'à ce que RPCS3 les ait liés (les quatre lignes « Evdev
  device N connected » après « Using input configuration »), et les rouvre tous dès que
  le programme s'arrête pour en lancer un autre (exitspawn: « _sys_process_exit2( »,
  « SYS: Stopping emulator »). Black Ops II a fait son nouvel `Init`
  1,2 à 1,9 s après; un suiveur qui attendait l'`Init` pour rouvrir a perdu les places 2
  à 4 pour toute la suite (jumeau rouge E0). Le `chmod` vise le nœud du conteneur, un
  autre inode que celui de l'hôte, qui reste en 0600. Il suivrait un lien, et c'est sans
  risque: le `/dev/input` du conteneur appartient à root, le moteur n'y pose rien, et le
  suiveur n'a de toute façon que les droits du moteur.
- `liens`, pour les moteurs SDL (shadPS4, Xenia). Un `chmod` ne retire pas une manette
  SDL déjà ouverte (jumeaux Cuphead et Sonic du labo): la SDL ne la retire que si son
  chemin disparaît (IN_DELETE de son inotify sur /dev/input). La salle passe donc chaque
  nœud sous /dev/nel3ab/pN et monte un /dev/input vide au compte du moteur
  (`controller_devices` dans moteurs/socle/lancement.py); le suiveur y pose le lien
  `/dev/input/<nom du nœud de l'hôte> -> /dev/nel3ab/pN` d'une place branchée et le
  retire d'une place libre. Le nom reste celui que SDL_JOYSTICK_DEVICE donne. Un lien ne
  mène qu'à un nœud que le moteur tient déjà: aucun clavier, aucune souris, aucune
  manette réelle de la machine (pads.py:2-6).

Le processus rend la main au lanceur dès que le suiveur est en place: sortie 0, avec sur sa
sortie le numéro et l'heure de départ du fils qui suit (« PID DEPART », pour le garde du
lanceur, qui dit si ce fils finit avant le moteur), ou 1 avec la raison sur sa sortie
d'erreur, que le lanceur garde dans l'emplacement. En `liens`,
« en place » veut dire les liens de `seats` posés: le lanceur refuse le départ sinon, un
moteur SDL sans lien n'aurait aucune manette. En `noeuds`, les nœuds lus; un refus laisse
les quatre manettes branchées, comme avant D85. Son fils suit ensuite la partie toutes les
PAS secondes, jusqu'à la fin du moteur (`--pid`, le numéro du lanceur que `exec` garde).

Une panne ne laisse jamais une place prise sans manette: un `seats` illisible ou mal formé
branche les quatre places, et une exception rebranche tout avant de sortir (sa trace dans
la sortie d'erreur). Le jeu peut alors voir arriver des manettes de trop (LittleBigPlanet
fait entrer un Sackboy par manette branchée, sans appui): c'est ce qui se passait avant
D85, et c'est moins grave qu'un joueur assis sans manette.

`--trace` reçoit une ligne JSON par changement (heure UTC, horloge monotone, événement):
places lues, nœud ou lien changé, liaison de RPCS3, erreur. Une même erreur n'y est
écrite qu'une fois de suite.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import select
import sys
import time
import traceback
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

#: Le rythme du suiveur: celui du fil du worker qui réécrit `seats` (100 ms). Au labo,
#: de `seats` écrit au `chmod`, 0,010 à 0,094 s.
PAS = 0.1
#: Le temps laissé au fils pour se mettre en place avant que le lanceur ne refuse. Son
#: premier passage lit deux petits fichiers et pose au plus quatre liens: au labo, le
#: lanceur l'a vu prêt bien avant les 5 s qu'il attendait. Dix secondes, comme `serve`
#: attend les manettes de pads.py, couvrent une machine chargée.
DELAI_EN_PLACE = 10.0
#: LA FENÊTRE DU DÉPART, en mode `liens` (ADR D85). shadPS4 et Xenia donnent à une manette
#: qui arrive la première case libre de la console: shadPS4 v.0.21.0 parcourt les manettes
#: de la SDL et prend la première case vide (controller.cpp:303-323), Xenia Edge 01ca7a5
#: prend l'index de joueur de la SDL, la première case libre lui aussi
#: (sdl_input_driver.cc:760-775; SDL_joystick.c:2399 de la SDL 3.4.8, :2466 de celle de
#: shadPS4, d5af35e). Mais à son départ, la SDL ouvre d'abord les chemins de
#: SDL_JOYSTICK_DEVICE, dans l'ordre des places (SDL_sysjoystick.c:1008-1023, le même
#: fichier dans les deux SDL): une place prise avant ce passage entre dans l'ordre des
#: places quel que soit l'ordre d'arrivée. Une place 1 prise APRÈS ce passage, derrière
#: une place 2 déjà vue, serait le joueur 2. Pendant DEPART_S, une place qui arrive sous
#: une place plus haute déjà branchée fait donc retirer et reposer les liens des places
#: plus hautes après le sien (`Liens.appliquer`). Ensuite, plus rien ne bouge: en pleine
#: partie, une manette qui arrive prend la première case libre, comme sur une vraie
#: console.
#: Mesures, recomptées le 7 décembre 2026 sur la deuxième relecture:
#: - au lancement d'un jeu, le worker repart, et les pages déjà là reprennent leur place
#:   0,10 à 2,22 s après sa ligne « nel3ab worker starting »: 44 reprises de places
#:   tenues, sur les 37 relances qui suivent un « booting another game » dans le journal
#:   du worker de la salle 1, du 20 novembre au 7 décembre 2026. La plus lente, la place 2
#:   le 30 novembre: départ à 11:20:06.711, reprise à 11:20:08.929;
#: - au labo de l'ordre (nel3ab-labo/manettes-branchees/labo-ordre, runs c1, c2, x1, x2),
#:   le suiveur se met en place 1,51 à 1,68 s après cette ligne du worker (worker.log,
#:   puis le « debut » de la trace);
#: - la première ligne de manette du moteur, trace du premier passage de la SDL, vient
#:   0,27 à 0,55 s après la mise en place (Xenia 0,27 à 0,41 s, shadPS4 0,45 à 0,55 s,
#:   huit départs des labos de la branche et de l'ordre), soit 1,81 à 2,14 s après le
#:   départ du worker dans les quatre runs ci-dessus.
#: Une page peut donc revenir après ce passage: une sur 44, aux temps du labo (le journal
#: est celui d'une salle Switch, sans suiveur). C'était une place 2, sans dommage; une
#: place 1 aussi lente aurait été le joueur 2: la fenêtre est nécessaire.
#: Cinq secondes couvrent une page qui revient jusqu'à 6,5 s au moins après le départ du
#: worker, environ trois fois la plus lente vue, et finissent bien avant que Cuphead
#: n'ouvre sa première manette (scePadOpen, 10,3 à 11,3 s après la mise en place: labo de
#: la branche c1, labo de l'ordre c1 à c3). Au labo de l'ordre, une place 1 arrivée 0,8 à
#: 1,2 s après la mise en place, derrière la place 2, était le joueur 2 sans la fenêtre
#: (c1, x1), le joueur 1 avec (c2, x2). Ce que ça coûte: une place plus haute retirée puis
#: reposée dans les premières secondes, pendant les logos; quand Sonic lit ses manettes
#: pour la première fois n'est pas mesuré.
DEPART_S = 5.0
#: Les places d'une salle, et les modes d'un nœud branché ou débranché pour RPCS3.
PLACES = (1, 2, 3, 4)
BRANCHE = 0o600
DEBRANCHE = 0o000
#: Un `seats` du worker fait 8 octets au plus (« 1 2 3 4\n »). Au-delà, il est mal formé.
SEATS_MAX = 64
NOEUD = re.compile(r"/dev/input/event[0-9]+")

#: Les lignes de RPCS3 0.0.44-20683-26c0f450 que le suiveur lit (RPCS3.log du labo).
#: Un `Init` du fil des manettes (pad_thread.cpp:142).
INIT = "Input: Using input configuration"
#: Une manette liée par cet `Init`, ou rouverte ensuite (« Evdev device 1 disconnected »
#: ne l'est pas: le numéro est suivi de « disconnected »).
LIEE = re.compile(r"Input: Evdev device ([0-9]+) connected\s*$")
#: L'arrêt du programme: un exitspawn ou la fin de la partie. BO2 a écrit ces deux
#: lignes au labo (E1) et en production: « _sys_process_exit2( » puis « SYS: Stopping
#: emulator... ». Tout exitspawn écrit la première, que liblv2 tourne en LLE (le défaut,
#: PPUModule.cpp:2686: l'appel système, sys_process.cpp:397) ou en HLE (`exitspawn`
#: finit par `_sys_process_exit2`, sys_game_.cpp:143), et la seconde suit (System.cpp:3666).
#: POURQUOI pas « exitspawn( », le motif de la v2 du labo, retiré le 7 décembre 2026 sur
#: la relecture: en HLE, il trouvait aussi « _sys_process_atexitspawn(0x…) »
#: (sysPrxForUser.cpp:38), une simple inscription au début d'un jeu, et le suiveur aurait
#: rouvert les quatre nœuds pour toute la partie; il n'ajoutait rien aux deux lignes
#: ci-dessus. Les lignes d'import et d'export du départ (« sys_game_process_exitspawn2 »
#: sans parenthèse) n'en sont pas non plus: F1 et G1 n'ont réagi qu'à l'arrêt de fin.
ARRETS = ("_sys_process_exit2(", "SYS: Stopping emulator")
#: Une manette que l'`Init` n'a pas pu lier (E0, nœud illisible): notée, rien de plus.
#: « add_motion_device » échoue à chaque départ (pas de capteur de mouvement): pas elle.
NON_LIEE = "evdev add_device in bindPadToDevice failed"


def maintenant_utc() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Trace:
    """Les lignes de `--trace`. Une écriture refusée (disque plein) est dite une fois sur
    la sortie d'erreur, puis abandonnée: la trace n'arrête jamais le suiveur."""

    def __init__(self, chemin: Path) -> None:
        self.chemin = chemin
        self.derniere_erreur: str | None = None
        self.abandonnee = False

    def noter(self, evenement: str, **plus: object) -> None:
        if self.abandonnee:
            return
        ligne = {
            "utc": maintenant_utc(),
            "mono": round(time.monotonic(), 3),
            "evenement": evenement,
        }
        try:
            with self.chemin.open("a", encoding="utf-8") as fichier:
                fichier.write(json.dumps({**ligne, **plus}, ensure_ascii=False) + "\n")
        except OSError as erreur:
            self.abandonnee = True
            sys.stderr.write(f"manettes branchées: trace abandonnée ({erreur})\n")

    def erreur(self, texte: str) -> None:
        """Une erreur, écrite seulement si ce n'est pas la même que la précédente."""
        if texte != self.derniere_erreur:
            self.derniere_erreur = texte
            self.noter("erreur", texte=texte)

    def reussite(self) -> None:
        self.derniere_erreur = None


def lire_les_places(chemin: Path) -> frozenset[int] | None:
    """Les places de `seats`, ou None s'il est illisible ou mal formé: des numéros de 1 à 4,
    distincts, séparés par des blancs, au moins un (le worker n'en écrit jamais zéro)."""
    try:
        with chemin.open("rb") as fichier:
            brut = fichier.read(SEATS_MAX + 1)
    except OSError:
        return None
    if len(brut) > SEATS_MAX:
        return None
    try:
        jetons = brut.decode("ascii").split()
    except UnicodeDecodeError:
        return None
    if not jetons or any(jeton not in ("1", "2", "3", "4") for jeton in jetons):
        return None
    if len(set(jetons)) != len(jetons):
        return None
    return frozenset(int(jeton) for jeton in jetons)


def lire_les_noeuds(pads: Path) -> tuple[str, ...]:
    """Les quatre nœuds de pads.py, dans l'ordre des places. Refuse tout autre contenu."""
    noeuds = json.loads((pads / "devices.json").read_text(encoding="utf-8"))
    if not isinstance(noeuds, list) or len(noeuds) != len(PLACES):
        raise ValueError(f"devices.json doit nommer {len(PLACES)} nœuds: {noeuds!r}")
    if not all(isinstance(n, str) and NOEUD.fullmatch(n) for n in noeuds):
        raise ValueError(f"devices.json nomme autre chose que /dev/input/eventN: {noeuds!r}")
    if len(set(noeuds)) != len(noeuds):
        raise ValueError(f"devices.json nomme deux fois le même nœud: {noeuds!r}")
    return tuple(noeuds)


def vivant(pid: int) -> bool:
    """Le moteur tourne encore. Un zombie n'en est plus un (comme garde.py)."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return stat.rpartition(")")[2].split()[:1] != ["Z"]


class Places:
    """`seats` relu à chaque passage. Illisible ou mal formé: les quatre places, dit une fois."""

    def __init__(self, chemin: Path, trace: Trace) -> None:
        self.chemin = chemin
        self.trace = trace
        self.lues: frozenset[int] | None = None
        self.illisible = False

    def lire(self) -> frozenset[int]:
        places = lire_les_places(self.chemin)
        if places is None:
            if not self.illisible:
                self.illisible = True
                self.trace.noter(
                    "places-illisibles", chemin=str(self.chemin), branchees=list(PLACES)
                )
            return frozenset(PLACES)
        if self.illisible or places != self.lues:
            self.trace.noter("places", places=sorted(places))
        self.illisible = False
        self.lues = places
        return places


# --- RPCS3: le mode des nœuds --------------------------------------------------------------


class Liaison:
    """Ce que le journal de RPCS3 dit du fil des manettes, ligne à ligne.

    `pret` seulement entre les quatre « connected » qui suivent un `Init` et l'arrêt
    suivant. `lire` rend l'événement d'une ligne qui compte: « init » et « arret »
    demandent de rouvrir tous les nœuds tout de suite (la raison de chacun est dans
    `suivre_les_noeuds`), « liees » que les quatre sont liées, « non-liee » qu'une ne
    l'est pas.
    """

    def __init__(self, nombre: int = len(PLACES)) -> None:
        self.attendues = frozenset(range(nombre))
        #: Avant tout `Init`, une ligne « connected » ne compte pas: ce n'est pas une
        #: liaison que le suiveur a vue commencer.
        self.depuis_init = False
        self.liees: set[int] = set()
        self.pret = False

    def lire(self, ligne: str) -> str | None:
        if INIT in ligne:
            self.depuis_init, self.liees, self.pret = True, set(), False
            return "init"
        if any(arret in ligne for arret in ARRETS):
            self.depuis_init, self.liees, self.pret = False, set(), False
            return "arret"
        if NON_LIEE in ligne:
            return "non-liee"
        trouve = LIEE.search(ligne)
        if trouve and self.depuis_init and not self.pret:
            self.liees.add(int(trouve.group(1)))
            if self.liees >= self.attendues:
                self.pret = True
                return "liees"
        return None


class JournalSuivi:
    """Les lignes ajoutées à un fichier depuis la dernière lecture.

    Absent: rien encore. Le fichier reste ouvert d'une lecture à l'autre: un autre fichier
    posé sous le même nom a donc forcément un autre inode, et il est lu depuis le début
    après la fin de l'ancien. Raccourci sur place: relu depuis le début. RPCS3 n'écrit
    qu'un journal par départ, et rpcs3.sh range celui d'hier avant de lancer le suiveur:
    ces deux cas ne sont que des replis.
    """

    def __init__(self, chemin: Path) -> None:
        self.chemin = chemin
        self.fichier = None
        self.reste = b""

    def remplace(self) -> bool:
        try:
            actuel = os.stat(self.chemin)
        except FileNotFoundError:
            return False
        ouvert = os.fstat(self.fichier.fileno())
        return (actuel.st_dev, actuel.st_ino) != (ouvert.st_dev, ouvert.st_ino)

    def decouper(self, bloc: bytes, fin: bool = False) -> Iterator[str]:
        *completes, self.reste = (self.reste + bloc).split(b"\n")
        if fin and self.reste:
            completes.append(self.reste)
        if fin:
            self.reste = b""
        for brute in completes:
            # RPCS3 ouvre son journal par une marque d'ordre des octets.
            yield brute.decode("utf-8", "replace").lstrip("\ufeff").rstrip("\r")

    def lignes(self) -> Iterator[str]:
        if self.fichier is not None and self.remplace():
            yield from self.decouper(self.fichier.read(), fin=True)
            self.fichier.close()
            self.fichier = None
        if self.fichier is None:
            try:
                self.fichier = self.chemin.open("rb")
            except FileNotFoundError:
                return
        if os.fstat(self.fichier.fileno()).st_size < self.fichier.tell():
            self.fichier.seek(0)
            self.reste = b""
        yield from self.decouper(self.fichier.read())


class Noeuds:
    """Les nœuds du conteneur, branchés (0600) ou débranchés (0000) par `chmod`."""

    def __init__(self, noeuds: tuple[str, ...], racine: Path, trace: Trace) -> None:
        self.trace = trace
        self.chemins = {
            place: racine / noeud.lstrip("/") for place, noeud in zip(PLACES, noeuds, strict=True)
        }
        #: Le mode que le suiveur sait au nœud: lu au départ, puis celui qu'il a posé.
        self.modes = {
            place: chemin.stat().st_mode & 0o777 for place, chemin in self.chemins.items()
        }

    def appliquer(self, branchees: frozenset[int], raison: str) -> None:
        for place, chemin in self.chemins.items():
            voulu = BRANCHE if place in branchees else DEBRANCHE
            if self.modes[place] == voulu:
                continue
            try:
                os.chmod(chemin, voulu)
            except OSError as erreur:
                self.trace.erreur(f"chmod {oct(voulu)} de la place {place}: {erreur}")
                continue
            self.modes[place] = voulu
            self.trace.reussite()
            self.trace.noter(
                "branchee" if voulu == BRANCHE else "debranchee",
                place=place,
                noeud=str(chemin),
                raison=raison,
            )

    def tout_brancher(self, raison: str) -> None:
        self.appliquer(frozenset(PLACES), raison)


def suivre_les_noeuds(
    options: argparse.Namespace,
    trace: Trace,
    en_place: Callable[[], None],
    pads: Path,
    racine: Path,
) -> None:
    noeuds = Noeuds(lire_les_noeuds(pads), racine, trace)
    places = Places(pads / "seats", trace)
    liaison = Liaison()
    journal = JournalSuivi(Path(options.journal_moteur))
    trace.noter(
        "debut",
        mode="noeuds",
        noeuds=[str(c) for c in noeuds.chemins.values()],
        uid=os.getuid(),
        pid=os.getpid(),
    )
    en_place()
    try:
        while vivant(options.pid):
            for ligne in journal.lignes():
                evenement = liaison.lire(ligne)
                # « arret »: les quatre rouverts avant le prochain `Init`, 1,2 à 1,9 s plus
                # tard pour Black Ops II (production, E0 et E1 du labo du mécanisme).
                # « init »: un `Init` qu'aucune ligne d'arrêt lue n'annonçait. Les rouvrir
                # alors ne sauve qu'une place que RPCS3 n'a pas encore cherchée: dans E0, un
                # `Init` a cherché P1 à P4 de 62 à 117 ms après sa ligne au départ, de 4 à
                # 35 ms après l'exitspawn, et le suiveur relit le journal toutes les 100 ms.
                # Une chance, pas un remède. Le geste tient surtout la règle du suiveur: tant
                # que les quatre ne sont pas liées depuis le dernier `Init`, les quatre nœuds
                # restent lisibles, comme au départ et après un arrêt (l'essai de l'`Init`
                # sans arrêt, dans `SuiviDesNoeuds`).
                if evenement in ("init", "arret"):
                    trace.noter(evenement, ligne=ligne[-160:])
                    noeuds.tout_brancher(evenement)
                elif evenement is not None:
                    trace.noter(evenement, ligne=ligne[-160:])
            if liaison.pret:
                noeuds.appliquer(places.lire(), "places")
            time.sleep(PAS)
        trace.noter("fin", raison="moteur arrêté")
    finally:
        # Jamais un nœud laissé débranché par un suiveur qui sort, sur une exception
        # comprise: le moteur peut encore tourner.
        noeuds.tout_brancher("fin du suiveur")


# --- SDL: le mode des liens ----------------------------------------------------------------


class Liens:
    """Un lien par place branchée dans le /dev/input du moteur, vers /dev/nel3ab/pN."""

    def __init__(self, noeuds: tuple[str, ...], racine: Path, trace: Trace) -> None:
        self.trace = trace
        self.liens = {
            place: (racine / "dev/input" / Path(noeud).name, str(racine / f"dev/nel3ab/p{place}"))
            for place, noeud in zip(PLACES, noeuds, strict=True)
        }
        absents = [cible for _lien, cible in self.liens.values() if not os.path.exists(cible)]
        if absents:
            raise FileNotFoundError(
                f"nœuds absents du conteneur: {absents} "
                "(la salle ne les a pas passés sous /dev/nel3ab)"
            )

    @staticmethod
    def pose(lien: Path, cible: str) -> bool:
        try:
            return os.readlink(lien) == cible
        except OSError:
            return False

    def appliquer(self, branchees: frozenset[int], dans_l_ordre: bool = False) -> bool:
        """Rend vrai si chaque lien est comme `branchees` le veut.

        Les liens retirés d'abord, puis les liens posés par place croissante: la SDL lit
        les événements de son inotify dans cet ordre, et une manette ajoutée prend la
        première case libre. `dans_l_ordre` (la fenêtre du départ, DEPART_S): une place
        qui arrive sous une place plus haute déjà branchée fait aussi retirer puis
        reposer les liens des places plus hautes, pour qu'elles reprennent leur case
        après elle."""
        posees = {place for place, (lien, cible) in self.liens.items() if self.pose(lien, cible)}
        a_poser = sorted(branchees - posees)
        a_retirer = [
            (place, "debranchee")
            for place, (lien, _cible) in self.liens.items()
            if place not in branchees and os.path.lexists(lien)
        ]
        if dans_l_ordre and a_poser:
            plus_hautes = sorted(place for place in posees & branchees if place > a_poser[0])
            a_retirer += [(place, "retiree-pour-l-ordre") for place in plus_hautes]
            a_poser = sorted({*a_poser, *plus_hautes})
        complet = True
        for place, evenement in a_retirer:
            lien, _cible = self.liens[place]
            complet &= self.geste(place, evenement, lambda lien=lien: os.unlink(lien))
        for place in a_poser:
            lien, cible = self.liens[place]

            def poser(lien: Path = lien, cible: str = cible) -> None:
                # Autre chose sous ce nom (le moteur en a les droits): remplacé.
                if os.path.lexists(lien):
                    os.unlink(lien)
                os.symlink(cible, lien)

            complet &= self.geste(place, "branchee", poser)
        return complet

    def geste(self, place: int, evenement: str, faire: Callable[[], None]) -> bool:
        """Un lien retiré ou posé, noté dans la trace; une erreur y est dite une fois."""
        lien, _cible = self.liens[place]
        try:
            faire()
        except OSError as erreur:
            self.trace.erreur(f"lien de la place {place}: {erreur}")
            return False
        self.trace.reussite()
        self.trace.noter(evenement, place=place, lien=str(lien))
        return True


def suivre_les_liens(
    options: argparse.Namespace,
    trace: Trace,
    en_place: Callable[[], None],
    pads: Path,
    racine: Path,
) -> None:
    liens = Liens(lire_les_noeuds(pads), racine, trace)
    places = Places(pads / "seats", trace)
    trace.noter(
        "debut",
        mode="liens",
        liens={place: str(lien) for place, (lien, _cible) in liens.liens.items()},
        uid=os.getuid(),
        pid=os.getpid(),
    )
    try:
        # Le premier passage doit réussir en entier: un /dev/input où le suiveur ne peut
        # rien poser (la salle ne l'a pas monté) ne se répare pas en attendant, et le
        # lanceur refuse le départ tout de suite au lieu d'attendre DELAI_EN_PLACE.
        if not liens.appliquer(places.lire()):
            raise RuntimeError(f"liens pas posés au départ: {trace.derniere_erreur}")
        en_place()
        depart = time.monotonic()
        while vivant(options.pid):
            liens.appliquer(places.lire(), dans_l_ordre=time.monotonic() - depart < DEPART_S)
            time.sleep(PAS)
        trace.noter("fin", raison="moteur arrêté")
    finally:
        # Une exception branche tout: jamais une place prise sans manette.
        liens.appliquer(frozenset(PLACES))


# --- Le processus: rendre la main au lanceur, puis suivre ------------------------------------


def analyser(arguments: list[str] | None) -> argparse.Namespace:
    analyse = argparse.ArgumentParser()
    analyse.add_argument("mode", choices=("noeuds", "liens"))
    analyse.add_argument("--pid", type=int, required=True)
    analyse.add_argument("--trace", type=Path, required=True)
    analyse.add_argument("--journal-moteur", type=Path)
    options = analyse.parse_args(arguments)
    if (options.mode == "noeuds") != (options.journal_moteur is not None):
        analyse.error(
            "--journal-moteur est le journal de RPCS3: exigé en mode noeuds, et seulement là"
        )
    return options


def suivre(options: argparse.Namespace, en_place: Callable[[], None]) -> None:
    pads = Path(os.environ.get("NEL3AB_PADS_DIR", "/pads"))
    # Les essais posent leurs faux nœuds sous un dossier jetable; le conteneur, sous /.
    racine = Path(os.environ.get("NEL3AB_DEV_RACINE", "/"))
    trace = Trace(options.trace)
    if options.mode == "noeuds":
        suivre_les_noeuds(options, trace, en_place, pads, racine)
    else:
        suivre_les_liens(options, trace, en_place, pads, racine)


def depart_du_processus(pid: int) -> str:
    """L'heure de départ de `pid`, le champ 22 de /proc/PID/stat (en tops d'horloge): avec
    le numéro, elle désigne CE processus, même si le numéro resservait."""
    return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[19]


def attendre_le_fils(lecture: int, delai: float, fils: int) -> int:
    """Le père: 0 quand le fils dit qu'il est en place, après avoir écrit « PID DEPART »
    du fils sur sa sortie; 1 s'il meurt avant ou tarde."""
    prets, _, _ = select.select([lecture], [], [], delai)
    if not prets:
        sys.stderr.write(f"manettes branchées: suiveur pas en place en {delai:g} s\n")
        return 1
    if os.read(lecture, 1) != b"1":
        sys.stderr.write("manettes branchées: suiveur sorti avant d'être en place\n")
        return 1
    try:
        depart = depart_du_processus(fils)
    except OSError:
        sys.stderr.write("manettes branchées: suiveur sorti juste après sa mise en place\n")
        return 1
    sys.stdout.write(f"{fils} {depart}\n")
    return 0


def principal(arguments: list[str] | None = None) -> int:
    options = analyser(arguments)
    lecture, ecriture = os.pipe()
    fils = os.fork()
    if fils:
        os.close(ecriture)
        return attendre_le_fils(lecture, DELAI_EN_PLACE, fils)
    os.close(lecture)
    # Le fils écrit sur la sortie d'erreur, jamais sur la sortie du père: le lanceur la lit
    # jusqu'à sa fin (`suiveur=$(...)`, commun.sh), et un fils qui la garderait ouverte le
    # bloquerait jusqu'à la fin de la partie, avant même le départ du moteur.
    os.dup2(2, 1)

    def en_place() -> None:
        nonlocal ecriture
        if ecriture >= 0:
            os.write(ecriture, b"1")
            os.close(ecriture)
            ecriture = -1

    code = 0
    try:
        suivre(options, en_place)
    # Toute exception: la raison va dans l'emplacement, jamais perdue.
    except Exception:
        sys.stderr.write(f"{maintenant_utc()} manettes branchées:\n{traceback.format_exc()}")
        code = 1
    sys.stderr.flush()
    # Le fils ne rend pas la main: il finit ici, sans repasser par l'appelant.
    os._exit(code)


if __name__ == "__main__":
    sys.exit(principal())
