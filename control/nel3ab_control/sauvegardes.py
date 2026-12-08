"""Les sauvegardes personnelles d'une personne, retrouvées sur le disque sans les ouvrir.

# Où elles sont

Une racine pour Dolphin, une par console servie par un adaptateur, et
seulement elles. Un parcours du dossier d'état entier tomberait sur les
centaines de dossiers d'essai Switch 2 qu'il contient (408 le 20 novembre
2026), et sur d'anciens emplacements migrés qui ne sont plus à personne.

- GameCube et Wii: `NEL3AB_PERSONAL_SAVE_ROOT/<clé du fichier>/joueur-…`
  (`core/crates/worker/src/main.rs`, chemin Dolphin);
- Switch, Switch 2, Xbox 360 et les trois PlayStation: `<state>/<titre>/joueur-…`,
  où `state` est lu
  dans la configuration de l'adaptateur, comme le fait le worker
  (`unlocked::state_root`). Les consoles viennent du manifeste (`racines`), et
  le titre a la forme de sa console (`consoles.FORMES_TITRE`), en minuscules
  comme l'adaptateur l'écrit.

Le nom `joueur-…` est recalculé par `personnes.dossier_personnel`, tenu par les
vecteurs communs avec le Rust. Un ancien nom sans empreinte ne correspond jamais.

Depuis le 8 décembre 2026 (contrats.md §1, §3.1), une personne peut avoir
plusieurs sauvegardes d'un jeu: `joueur-<clé>` (le n°1) et `joueur-<clé>-s<n>`
(n de 2 à 99), côte à côte dans le dossier du jeu. `trouver` liste donc chaque
dossier de jeu au lieu d'y chercher un seul nom, et ne garde que les vrais
dossiers de la personne qui demande (`personnes.numero_du_dossier`).

# Ce qui est lu

Des métadonnées par `lstat`, jamais un contenu: des tubes nommés vivent dans les
emplacements Switch (`full.h264`), et un lecteur qui en OUVRE un attend pour
toujours. Aucun lien n'est suivi. Le parcours compte au plus `ENTREES_MAX`
entrées par emplacement.

# Ce qui est mesuré

La partie elle-même, pas l'emplacement entier. Un emplacement Switch porte une
copie complète du système émulé (452 Mo mesurés le 20 novembre 2026, pour
0,26 Mo de partie). On mesure donc le sous-arbre que l'adaptateur sauvegarde
lui-même: `data/bis/user` pour Ryubing (`switch-room.py`, `backup`), la NAND
`home/.local/share/eden/nand` pour Eden (`switch2-room.py`), `xenia/content`
pour Xenia (`xbox360-room.py`), sans son journal, ses captures d'écran ni son
cache de shaders. Pour Dolphin, l'emplacement entier, qui ne contient que la
partie.

Pour les PlayStation (2 décembre 2026), les dossiers que les essais du labo ont
écrits, et que l'adaptateur de chacune doit copier dans `backup`:

- PS2: `pcsx2/PCSX2/memcards`, les cartes mémoire que le `PCSX2.ini` de la salle
  nomme (`MemoryCards = /run-data/pcsx2/PCSX2/memcards`). Aucun jeu n'y a encore
  écrit dans une salle;
- PS3: `home/.config/rpcs3/dev_hdd0/home`, les parties et les trophées des
  utilisateurs de RPCS3. Pas `dev_hdd0` entier: `dev_hdd0/game` porte les 4,7 Go
  que Naruto installe dans chaque emplacement, et `dev_flash` le système. Le
  dossier d'une partie porte le titre de sa FAMILLE (`BLES01764-NARUTO_STORM3-`
  pour le disque `BLES01951`): rien sous la partie n'est filtré par le titre;
- PS4: `xdg/shadPS4/home`, les quatre utilisateurs de shadPS4 (1000 à 1003), chacun
  avec ses parties, ses trophées et ses manettes.
"""

import json
import os
import re
import stat
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from nel3ab_control.consoles import CONSOLES, Manifeste, titre_valide
from nel3ab_control.personnes import (
    NUMERO_MAX,
    cle,
    dossier_personnel,
    numero_d_archive,
    numero_du_dossier,
)
from nel3ab_control.settings import Settings

#: Le plus d'entrées qu'un emplacement peut faire parcourir. Mesuré le 20 et le
#: 21 novembre 2026: 355 fichiers dans l'emplacement Switch personnel le plus
#: gros, 48 pour la Switch 2, un seul pour Dolphin. Vingt mille laissent une
#: grosse marge et bornent le temps d'une requête si un dossier grossit par
#: erreur. Au-delà, la mesure s'arrête et dit qu'elle est partielle.
ENTREES_MAX = 20_000

#: Ce qu'on accepte de lire d'une configuration d'adaptateur, comme le worker.
CONFIG_MAX = 65_536

#: Le sous-arbre qui porte la partie: celui de Dolphin, puis celui de chaque
#: console servie par un adaptateur, par son code. Voir le docstring du module.
#: Un essai exige une entrée pour chaque console externe du manifeste.
PARTIE = {
    "dolphin": Path(),
    "switch": Path("data/bis/user"),
    "switch2": Path("home/.local/share/eden/nand"),
    "x360": Path("xenia/content"),
    "ps2": Path("pcsx2/PCSX2/memcards"),
    "ps3": Path("home/.config/rpcs3/dev_hdd0/home"),
    "ps4": Path("xdg/shadPS4/home"),
}


@dataclass(frozen=True)
class Trouvee:
    """Une sauvegarde personnelle sur le disque."""

    #: « dolphin » (GameCube ou Wii, que le dossier seul ne distingue pas), ou
    #: le code de la console de l'adaptateur: « switch », « x360 », « ps3 »...
    famille: str
    #: Le nom du dossier du jeu: la clé du fichier pour Dolphin, le titre pour
    #: une console d'adaptateur.
    jeu: str
    dossier: Path
    #: Le numéro de la sauvegarde, de 1 à 99: 1 pour `joueur-<clé>`, n pour
    #: `joueur-<clé>-s<n>`.
    numero: int = 1


@dataclass(frozen=True)
class Mesure:
    octets: int
    derniere_ecriture: datetime | None
    fichiers: int
    versions: int
    copies: int
    partielle: bool


def racine_adaptateur(config: Path) -> Path | None:
    """Le dossier `state` d'une configuration d'adaptateur, ou rien.

    La même règle que `unlocked::state_root`: un fichier ordinaire, borné, et
    un chemin absolu. Rien plutôt qu'une erreur: une Switch non configurée est
    une machine sans sauvegarde Switch.
    """
    return _chemin_de_configuration(config, "state")


def gabarit_adaptateur(config: Path) -> Path | None:
    """Le dossier `template` d'une configuration d'adaptateur, ou rien.

    Lu comme `state`. Seule la Switch en a un aujourd'hui: `initialise` de
    `docker/switch-room.py` le copie dans chaque emplacement neuf.
    """
    return _chemin_de_configuration(config, "template")


def _chemin_de_configuration(config: Path, cle: str) -> Path | None:
    """Un chemin absolu que nomme une configuration d'adaptateur, ou rien."""
    try:
        if not stat.S_ISREG(os.lstat(config).st_mode):
            return None
        with config.open("rb") as fichier:
            brut = fichier.read(CONFIG_MAX + 1)
    except OSError:
        return None
    if len(brut) > CONFIG_MAX:
        return None
    try:
        lu = json.loads(brut)
    except ValueError:
        return None
    valeur = lu.get(cle) if isinstance(lu, dict) else None
    if not isinstance(valeur, str):
        return None
    chemin = Path(valeur)
    return chemin if chemin.is_absolute() else None


def _dossier(chemin: Path) -> bool:
    """Un vrai dossier, pas un lien vers un dossier."""
    try:
        return stat.S_ISDIR(os.lstat(chemin).st_mode)
    except OSError:
        return False


def _enfants(racine: Path) -> list[str]:
    try:
        return sorted(os.listdir(racine))
    except OSError:
        return []


class DossierIllisible(Exception):  # noqa: N818 - un dossier qui ne se lit pas, pas une panne du salon
    """Un dossier de jeu, ou son `history`, qui existe et ne se liste pas.

    `famille` est celle de `Trouvee` quand l'appelant la connaît: « dolphin »
    ou le code d'une console d'adaptateur. Jamais un chemin: le journal du
    salon et la réponse d'un 503 ne nomment que des consoles.
    """

    def __init__(self, famille: str = "") -> None:
        super().__init__(famille)
        self.famille = famille


def _enfants_stricts(dossier: Path) -> list[str]:
    """Les noms d'un dossier, ou rien s'il n'existe pas; lève pour toute autre erreur.

    `_enfants` prend une erreur pour un dossier vide. Pour compter les
    sauvegardes d'une personne, c'est faux: un dossier de jeu qui existe et
    ne se liste pas (droit de lecture absent, EIO, EMFILE) donnait zéro
    sauvegarde et zéro numéro, et « nouvelle partie » envoyait `0`, qui range
    le n°1 dans `history` (relecture du 8 décembre 2026, défaut 1). Seule
    l'absence (ENOENT, un dossier retiré entre son `lstat` et sa lecture) est
    un dossier sans rien.
    """
    try:
        return sorted(os.listdir(dossier))
    except FileNotFoundError:
        return []
    except OSError as erreur:
        raise DossierIllisible from erreur


def racines(settings: Settings, manifeste: Manifeste = CONSOLES) -> dict[str, Path | None]:
    """Le dossier `state` de chaque console servie par un adaptateur, par son code.

    Les consoles viennent du manifeste, et la configuration de chacune du
    réglage qui porte le nom de sa variable (`Settings.configuration_adaptateur`).
    Rien pour une console dont la configuration manque ou ne nomme aucun dossier.
    """
    return {
        console.code: racine_adaptateur(settings.configuration_adaptateur(console.config_env))
        for console in manifeste.consoles
        if console.config_env is not None
    }


#: Où le gabarit d'une console se pose dans un emplacement neuf, quand elle en
#: a un. Switch: `initialise` (`docker/switch-room.py`) copie le gabarit en
#: `data/` par `copytree`, qui garde les dates des fichiers du gabarit.
GABARIT = {"switch": Path("data")}

#: Ce qui reconnaît un fichier venu du gabarit: son chemin sous la partie, sa
#: taille, et sa date d'écriture à la nanoseconde.
Empreintes = Mapping[Path, tuple[int, int]]


def gabarits(settings: Settings, manifeste: Manifeste = CONSOLES) -> dict[str, Path | None]:
    """Le gabarit de chaque console qui en pose un (`GABARIT`), par son code."""
    return {
        console.code: gabarit_adaptateur(settings.configuration_adaptateur(console.config_env))
        for console in manifeste.consoles
        if console.config_env is not None and console.code in GABARIT
    }


def empreintes_du_gabarit(famille: str, gabarit: Path | None) -> dict[Path, tuple[int, int]]:
    """Les fichiers de la partie tels que le gabarit les pose: chemin, taille, date.

    Le constat 4 du labo Switch (8 décembre 2026): un emplacement né du gabarit
    et jamais écrit par le jeu se disait « écrite le 8 septembre », la date des
    fichiers du gabarit, et se rangeait parmi les sauvegardes écrites. Un
    fichier de l'emplacement qui a le même chemin, la même taille et la même
    date à la nanoseconde que celui du gabarit vient du gabarit: le jeu ne l'a
    pas réécrit. Par `lstat`, sans suivre de lien, au plus `ENTREES_MAX`
    entrées. Rien quand la console n'a pas de gabarit ou qu'il ne se lit pas:
    chaque fichier compte alors, comme avant.

    Pourquoi pas « plus ancien que la naissance de l'emplacement »: Python ne
    lit pas la date de naissance d'un fichier sous Linux, et `st_ctime` bouge à
    chaque changement d'un dossier. Une restauration (`switch-saves.py
    restore`) copie aussi les dates: tous les fichiers d'une partie restaurée
    seraient plus anciens que leur `st_ctime`, et elle se dirait vide.
    """
    if gabarit is None or famille not in GABARIT:
        return {}
    try:
        sous = PARTIE[famille].relative_to(GABARIT[famille])
    except ValueError:
        return {}
    racine = gabarit
    for etage in sous.parts:
        racine = racine / etage
        if not _dossier(racine):
            return {}
    vues = 0
    empreintes: dict[Path, tuple[int, int]] = {}
    pile = [racine]
    while pile:
        courant = pile.pop()
        try:
            with os.scandir(courant) as entrees:
                for entree in entrees:
                    vues += 1
                    if vues > ENTREES_MAX:
                        return empreintes
                    info = entree.stat(follow_symlinks=False)
                    if stat.S_ISDIR(info.st_mode):
                        pile.append(Path(entree.path))
                    elif stat.S_ISREG(info.st_mode):
                        relatif = Path(entree.path).relative_to(racine)
                        empreintes[relatif] = (info.st_size, info.st_mtime_ns)
        except OSError:
            continue
    return empreintes


def _siennes(login: str, base: str, jeu: Path) -> list[tuple[int, Path]]:
    """Les sauvegardes vivantes de cette personne dans ce dossier de jeu, par numéro.

    Un vrai dossier, lu par `lstat`, au nom que le worker écrit pour CE numéro:
    un lien, un fichier, `history`, `.personal-locks`, un nom que le worker
    n'écrit jamais (`-s1`, `-s100`...) et le dossier d'une autre personne sont
    ignorés. `base` est le dossier n°1 de la personne, calculé une fois par
    l'appelant: chaque nom qui ne commence pas par lui est écarté sans calcul.
    Lève `DossierIllisible` quand le dossier du jeu ne se liste pas.
    """
    trouvees: list[tuple[int, Path]] = []
    for nom in _enfants_stricts(jeu):
        if not nom.startswith(base):
            continue
        numero = numero_du_dossier(login, nom)
        if numero is not None and _dossier(jeu / nom):
            trouvees.append((numero, jeu / nom))
    return trouvees


def trouver(
    login: str, dolphin: Path, adaptateurs: Mapping[str, Path | None], strict: bool = False
) -> list[Trouvee]:
    """Les sauvegardes personnelles de cette adresse, sous Dolphin et chaque racine d'adaptateur.

    `adaptateurs` est ce que rend `racines`. Sous chacune, seul compte un dossier
    qui a la forme du titre de SA console: un titre Switch posé sous la racine
    Xbox 360 n'est pas une partie Xbox 360. Dans chaque dossier de jeu, chaque
    sauvegarde de la personne, du n°1 au n°99 (`_siennes`).

    Un dossier de jeu qui existe et ne se liste pas cache toutes les
    sauvegardes de ce jeu. `strict` (la fiche d'un jeu, ADR D83) lève alors
    `DossierIllisible` avec sa famille: la fiche lirait « aucune sauvegarde »
    d'un jeu qui en a. Sans lui (le carnet), ce jeu est sauté et les autres
    restent: le carnet montre ce qu'il trouve, comme pour une racine. Les
    racines elles-mêmes sont jugées avant, par `liste_incomplete`.
    """
    base = dossier_personnel(login)
    if base is None:
        return []
    jeux = [
        ("dolphin", jeu, dolphin / jeu)
        for jeu in _enfants(dolphin)
        if not jeu.startswith(".") and _dossier(dolphin / jeu)
    ]
    for famille, racine in adaptateurs.items():
        if racine is None:
            continue
        jeux.extend(
            (famille, titre, racine / titre)
            for titre in _enfants(racine)
            if titre_valide(famille, titre, minuscules=True) and _dossier(racine / titre)
        )
    trouvees: list[Trouvee] = []
    for famille, nom, jeu in jeux:
        try:
            siennes = _siennes(login, base, jeu)
        except DossierIllisible as illisible:
            if strict:
                raise DossierIllisible(famille) from illisible
            continue
        trouvees.extend(Trouvee(famille, nom, dossier, numero) for numero, dossier in siennes)
    return trouvees


def _ouvrable(racine: Path) -> bool:
    """Le salon peut lister ce dossier, ou il n'existe pas encore.

    Un dossier absent est une console où personne n'a encore de sauvegarde:
    l'adaptateur le crée au premier lancement. Un dossier qui existe et ne
    s'ouvre pas (droits, un fichier à sa place) est une lecture que `trouver`
    sauterait sans le dire.
    """
    try:
        with os.scandir(racine):
            return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


def racines_illisibles(
    consoles: Iterable[str],
    dolphin: Path,
    adaptateurs: Mapping[str, Path | None],
    manifeste: Manifeste = CONSOLES,
) -> list[str]:
    """Les consoles de `consoles` dont le salon ne lit pas la racine des sauvegardes.

    `trouver` saute en silence une racine d'adaptateur qu'il n'a pas (sa
    configuration manque, ne se lit pas ou nomme un `state` relatif) et une
    racine qui ne s'ouvre pas. Le carnet le supporte: il montre ce qu'il
    trouve. La fiche d'un jeu, elle, lirait « aucune sauvegarde » d'un jeu qui
    en a une, et pousserait vers « nouvelle partie », qui range la vraie dans
    `history` (ADR D83). Les codes sont rendus dans l'ordre du manifeste; une
    console inconnue (« ? ») n'a pas de choix de sauvegarde et ne compte pas.
    """
    voulues = set(consoles)
    illisibles: list[str] = []
    for console in manifeste.consoles:
        if console.code not in voulues:
            continue
        racine = dolphin if console.config_env is None else adaptateurs.get(console.code)
        if racine is None or not _ouvrable(racine):
            illisibles.append(console.code)
    return illisibles


def liste_incomplete(
    bibliotheque: Iterable[str] | None,
    dolphin: Path,
    adaptateurs: Mapping[str, Path | None],
    manifeste: Manifeste = CONSOLES,
) -> str | None:
    """Pourquoi la liste des sauvegardes ne peut pas répondre pour une fiche, ou rien.

    `bibliotheque`: les consoles des jeux du catalogue le plus frais, ou rien
    quand aucune salle n'a écrit de catalogue lisible. Sans catalogue, le
    salon ne relie au mieux que les jeux de son journal: les autres
    sauvegardes ne seraient reliées à aucun jeu, et chaque fiche dirait
    « aucune sauvegarde » d'un jeu qui en a une (le point 5 de l'ADR D83).
    """
    if bibliotheque is None:
        return (
            "le salon ne lit aucune bibliothèque des salles: il ne peut relier "
            "aucune sauvegarde à son jeu"
        )
    illisibles = racines_illisibles(bibliotheque, dolphin, adaptateurs, manifeste)
    if not illisibles:
        return None
    noms = ", ".join(
        decrite.label if (decrite := manifeste.console(code)) else code for code in illisibles
    )
    return (
        f"le salon ne lit pas le dossier des sauvegardes de: {noms}. La liste dirait "
        "« aucune sauvegarde » de jeux qui en ont une"
    )


def dossier_illisible(famille: str, manifeste: Manifeste = CONSOLES) -> str:
    """Pourquoi la liste stricte refuse quand le dossier d'un jeu ne se liste pas.

    La famille « dolphin » sert la GameCube et la Wii, que le dossier seul ne
    distingue pas. Aucun chemin, aucun titre: le détail va au journal du salon.
    """
    if famille == "dolphin":
        nom = "GameCube ou Wii"
    else:
        nom = decrite.label if (decrite := manifeste.console(famille)) else famille
    return (
        f"le salon ne lit pas le dossier d'un jeu de: {nom}. La liste dirait "
        "« aucune sauvegarde » d'un jeu qui en a une"
    )


#: Ce que le salon sait d'une sauvegarde personnelle avant de la reprendre.
Presence = Literal["presente", "absente", "inconnue"]


def dossier_du_jeu(
    console: str,
    cle_du_jeu: str | None,
    titre: str | None,
    dolphin: Path,
    adaptateurs: Mapping[str, Path | None],
    manifeste: Manifeste = CONSOLES,
) -> Path | None:
    """Le dossier du jeu où le worker range les sauvegardes de chacun, ou rien.

    Celui que le worker compose au lancement (`main.rs`):

    - GameCube et Wii: `<racine Dolphin>/<clé nettoyée du fichier>`;
    - une console d'adaptateur: `<state de sa configuration>/<titre>`.

    Rien quand le salon ne peut pas le composer: clé ou titre absent, console
    sans racine, console inconnue (la lecture « inconnue » d'ADR D83). Deux
    disques GameCube et Wii qui se nettoient pareil donnent le même dossier:
    c'est le même jeu pour le worker.
    """
    decrite = manifeste.console(console)
    if decrite is None:
        return None
    if decrite.config_env is None:
        return dolphin / cle(cle_du_jeu) if cle_du_jeu else None
    racine = adaptateurs.get(console)
    if racine is None or titre is None or not titre_valide(console, titre, minuscules=True):
        return None
    return racine / titre


def presence(
    login: str | None,
    console: str,
    cle_du_jeu: str | None,
    titre: str | None,
    dolphin: Path,
    adaptateurs: Mapping[str, Path | None],
    manifeste: Manifeste = CONSOLES,
    numero: int = 1,
) -> Presence:
    """Le dossier où le worker reprendrait la sauvegarde n°`numero` de cette personne existe-t-il ?

    Le chemin est celui que le worker compose au lancement (`dossier_du_jeu`),
    et non celui que le carnet relie par le catalogue: deux lectures de
    répertoire au plus, sans parcourir les autres jeux ni rien mesurer.

    « absente » quand l'adresse n'a pas de dossier personnel du tout: le worker
    jouerait alors la partie neuve commune. « inconnue » quand le salon ne peut
    pas composer le chemin: il ne sait pas, et ne doit pas faire comme s'il
    savait (ADR D83).
    """
    nom = dossier_personnel(login, numero) if login else None
    if nom is None:
        return "absente"
    jeu = dossier_du_jeu(console, cle_du_jeu, titre, dolphin, adaptateurs, manifeste)
    if jeu is None:
        return "inconnue"
    return "presente" if _dossier(jeu) and _dossier(jeu / nom) else "absente"


#: Au plus cinq sauvegardes vivantes par personne et par jeu (réponse 5 du
#: propriétaire, 7 décembre 2026; plafond dès la première étape, réponse du
#: 8 décembre à la question 1 de contrats.md). Une sauvegarde Switch coûte
#: environ 452 Mo même vide (mesuré le 20 novembre 2026), et chaque « nouvelle
#: partie » en crée une. Les archives de `history` ne comptent pas.
PLAFOND = 5


def vivantes(login: str, jeu: Path) -> list[int]:
    """Les numéros des sauvegardes vivantes de cette personne dans ce dossier de jeu.

    Celles que `trouver` listerait: de vrais dossiers, au nom du worker. Lève
    `DossierIllisible` quand le dossier du jeu existe et ne se liste pas.
    """
    base = dossier_personnel(login)
    if base is None or not _dossier(jeu):
        return []
    return sorted(numero for numero, _ in _siennes(login, base, jeu))


def numeros_vus(login: str, jeu: Path) -> set[int]:
    """Chaque numéro que cette personne a déjà eu dans ce jeu, vivant ou rangé.

    Un numéro ne sert qu'une fois (contrats.md §3.4): le journal relie chaque
    partie à un numéro, et un nom choisi resterait collé au numéro réutilisé.
    Compte donc un nom à la forme d'une sauvegarde même s'il n'est pas un vrai
    dossier (un fichier, un lien): il ne fait que sauter un numéro, jamais en
    reprendre un. `history` est lue seulement si c'est un vrai dossier. Lève
    `DossierIllisible` quand le dossier du jeu ou son `history` existe et ne
    se liste pas: un numéro rangé qu'on ne voit pas resservirait.
    """
    base = dossier_personnel(login)
    if base is None or not _dossier(jeu):
        return set()
    vus = {
        numero
        for nom in _enfants_stricts(jeu)
        if nom.startswith(base) and (numero := numero_du_dossier(login, nom)) is not None
    }
    historique = jeu / "history"
    if _dossier(historique):
        vus.update(
            numero
            for nom in _enfants_stricts(historique)
            if nom.startswith(base) and (numero := numero_d_archive(login, nom)) is not None
        )
    return vus


#: Pourquoi le salon refuse une « nouvelle partie »: il ne lit pas le dossier
#: du jeu, la personne a déjà `PLAFOND` sauvegardes vivantes de ce jeu, ou le
#: jeu a déjà reçu ses 99 numéros. Les phrases sont dans `handlers.py`.
Refus = Literal["dossier_inconnu", "plafond", "numeros_epuises"]


class NouvellePartieRefusee(Exception):  # noqa: N818 - un refus avec sa raison, pas une panne
    """Une « nouvelle partie » que le salon n'envoie pas, et pourquoi."""

    def __init__(self, raison: Refus) -> None:
        super().__init__(raison)
        self.raison: Refus = raison


def numero_de_nouvelle_partie(login: str, jeu: Path | None) -> int:
    """Le numéro qu'une « nouvelle partie » de cette personne prend dans ce jeu.

    Dans l'ordre de contrats.md §3.4: le dossier du jeu doit se composer et se
    lire (sinon `dossier_inconnu`: envoyer `0` rangerait le n°1 dans `history`,
    ce que la réponse 1 du propriétaire exclut), le plafond (`plafond`), puis
    1 + le plus grand numéro déjà vu, vivant ou rangé (1 quand rien n'existe),
    au plus 99 (`numeros_epuises`). L'appelant tient le verrou de la personne
    (`Salons.verrou`): deux salles ne choisissent pas le même numéro.

    Une personne sans clé n'a pas de dossier: le worker jouera la partie neuve
    commune, et c'est le n°1 qui part, comme aujourd'hui.
    """
    if dossier_personnel(login) is None:
        return 1
    if jeu is None:
        raise NouvellePartieRefusee("dossier_inconnu")
    try:
        if len(vivantes(login, jeu)) >= PLAFOND:
            raise NouvellePartieRefusee("plafond")
        vus = numeros_vus(login, jeu)
    except DossierIllisible as illisible:
        raise NouvellePartieRefusee("dossier_inconnu") from illisible
    numero = max(vus, default=0) + 1
    if numero > NUMERO_MAX:
        raise NouvellePartieRefusee("numeros_epuises")
    return numero


def mesurer(trouvee: Trouvee, gabarit: Empreintes | None = None) -> Mesure:
    """Taille, dernière écriture, versions et copies, par `lstat` seulement.

    `gabarit`: les fichiers que le gabarit de sa console pose
    (`empreintes_du_gabarit`). Un fichier encore tel que le gabarit l'a posé
    compte dans la taille, pas dans la dernière écriture: un emplacement que
    le jeu n'a jamais écrit est « encore vide ».
    """
    octets = fichiers = vues = 0
    derniere: float | None = None
    partielle = False
    # Chaque étage du sous-arbre doit être un vrai dossier: un lien posé à la
    # place de `data` ferait mesurer autre chose que la partie.
    debut = trouvee.dossier
    pile: list[Path] = [debut]
    for etage in PARTIE[trouvee.famille].parts:
        debut = debut / etage
        if not _dossier(debut):
            pile = []
            break
    else:
        pile = [debut]
    while pile:
        courant = pile.pop()
        try:
            with os.scandir(courant) as entrees:
                for entree in entrees:
                    vues += 1
                    if vues > ENTREES_MAX:
                        partielle = True
                        pile.clear()
                        break
                    info = entree.stat(follow_symlinks=False)
                    if stat.S_ISDIR(info.st_mode):
                        pile.append(Path(entree.path))
                    elif stat.S_ISREG(info.st_mode):
                        fichiers += 1
                        octets += info.st_size
                        if gabarit and gabarit.get(Path(entree.path).relative_to(debut)) == (
                            info.st_size,
                            info.st_mtime_ns,
                        ):
                            continue
                        derniere = (
                            info.st_mtime if derniere is None else max(derniere, info.st_mtime)
                        )
        except OSError:
            continue
    return Mesure(
        octets=octets,
        derniere_ecriture=datetime.fromtimestamp(derniere, tz=UTC)
        if derniere is not None
        else None,
        fichiers=fichiers,
        versions=_versions(trouvee.dossier),
        copies=_copies(trouvee),
        partielle=partielle,
    )


def _versions(dossier: Path) -> int:
    """Les anciennes parties qu'une « partie neuve » a rangées dans `history`.

    Le worker les nomme `<dossier>-<nanosecondes>` (`personal::begin`).
    """
    motif = re.compile(rf"^{re.escape(dossier.name)}-[0-9]+$")
    historique = dossier.parent / "history"
    return sum(1 for nom in _enfants(historique) if motif.match(nom) and _dossier(historique / nom))


def _copies(trouvee: Trouvee) -> int:
    """Les copies qu'un adaptateur fait au début et à la fin d'une partie, dans `backups`."""
    if trouvee.famille == "dolphin":
        return 0
    copies = trouvee.dossier / "backups"
    return sum(1 for nom in _enfants(copies) if _dossier(copies / nom))
