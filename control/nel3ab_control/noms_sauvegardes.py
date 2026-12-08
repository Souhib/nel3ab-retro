"""Les noms que chacun donne à ses sauvegardes, dans son carnet (contrats.md §3.9).

# Ce que le fichier porte, et ce qu'il ne porte pas

Le disque dit quelles sauvegardes existent; ce fichier ne porte que des noms.
Un nom sans dossier est gardé et ignoré: un numéro ne revient jamais, et la
deuxième étape (« Ranger ») le retrouvera sur l'archive. Un dossier sans nom
s'appelle « Sauvegarde n », un mot du salon. Perdre le fichier ne fait perdre
que des noms.

```json
{"version": 1,
 "noms": {"<empreinte, 64 chiffres hexadécimaux>": {"dolphin/melee-iso/2": "Run 100 %"}}}
```

L'empreinte est celle du journal des parties (`personnes.empreinte`). La clé
d'un nom est `<famille>/<dossier du jeu>/<n>`, d'après `sauvegardes.Trouvee`.

# Qui le lit

Le salon seul, pour la personne qui demande. Jamais le worker, une salle, un
adaptateur ni une autre personne: `de` ne rend que les noms d'UNE empreinte.

# Lire

Absent: aucun nom. Présent mais illisible (pas un fichier ordinaire, plus de
`LECTURE_MAX` octets, pas du JSON, une autre `version`, une forme inattendue,
un nom hors des règles 1 à 4): chaque sauvegarde montre son nom par défaut, le
salon écrit un WARNING à son journal, sans nom, sans adresse et sans chemin, et
l'écriture refuse (`FichierIllisible`) au lieu de réécrire le fichier par-dessus
ce qu'elle n'a pas su lire.

# Écrire

En entier, dans un fichier provisoire créé en mode 600 (puis `fchmod`, comme
`reperes.py`), `fsync`, puis `os.replace`. Les écritures passent l'une après
l'autre sous un verrou (lire, changer, écrire). Un échec lève: `bindings._write`
avale `OSError`, et un renommage raté y paraîtrait réussi.
"""

import contextlib
import json
import logging
import os
import re
import secrets
import stat
import unicodedata
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Literal

from anyio import Lock, to_thread

from nel3ab_control.personnes import NUMERO_MAX, coupe_comme_rust

LOG = logging.getLogger(__name__)

#: La version du format. Une autre version rend le fichier illisible.
VERSION = 1

#: Le plus long nom, en points de code Unicode (la page compte `[...texte].length`).
#: Proposé par la proposition du 6 décembre 2026, retenu par le contrat; sa
#: largeur dans la fiche se mesure côté page (chantier C).
NOM_MAX = 32

#: Ce que le salon accepte de lire du fichier, en octets: 1 Mio.
#:
#: Aucune règle ne borne le nombre de noms (des personnes, des jeux, 99 numéros
#: chacun): la borne est une capacité. Mesuré le 8 décembre 2026 sur le format
#: que `ecrire` produit (`test_la_borne_de_lecture_tient_les_noms_les_plus_longs`):
#: le plus long nom légal pèse 402 octets avec sa clé (un dossier Dolphin de
#: 255 caractères, 32 caractères de quatre octets), un nom ordinaire 42 (« Run
#: 100 % » d'un titre Switch). 1 Mio en tient 2 608 du premier et 24 966 du
#: second, pour une salle de famille. `ecrire` refuse un contenu qui
#: dépasserait la borne, plutôt que d'écrire un fichier que la lecture
#: refuserait ensuite.
LECTURE_MAX = 1 << 20

#: Les catégories Unicode qu'un nom ne porte jamais: les commandes (retour à la
#: ligne), les formats (inversion du sens d'écriture, caractères invisibles),
#: les moitiés de paire, l'usage privé, les non attribués, et les séparateurs
#: de ligne et de paragraphe.
CATEGORIES_REFUSEES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})

#: Une empreinte du journal des parties.
_EMPREINTE = re.compile(r"[0-9a-f]{64}")

#: La clé d'un nom: une famille (`dolphin` ou un code de console), le dossier
#: du jeu tel que sur le disque (un seul segment), un numéro sans zéro devant.
_CLE = re.compile(r"([a-z0-9]+)/([^/]{1,255})/([1-9][0-9]?)")

#: Pourquoi un nom est refusé, en codes que la page traduit (§3.2).
Regle = Literal["trop_long", "caractere", "reserve", "pris"]


class NomRefuse(Exception):  # noqa: N818 - un verdict sur un nom, pas une panne
    """Un nom qui ne se garde pas, et la règle qui le refuse."""

    def __init__(self, code: Regle) -> None:
        super().__init__(code)
        self.code: Regle = code


class FichierIllisible(Exception):  # noqa: N818 - un constat sur le disque, pas une panne
    """Le fichier des noms existe et ne se lit pas. `raison` ne dit ni nom, ni
    adresse, ni chemin: elle va au journal du salon."""

    def __init__(self, raison: str) -> None:
        super().__init__(raison)
        self.raison = raison


class FichierTropGros(OSError):  # noqa: N818 - un refus avant d'écrire, pas une panne
    """Écrire ce nom ferait un fichier que la lecture refuserait (`LECTURE_MAX`)."""


def cle_du_nom(famille: str, jeu: str, numero: int) -> str:
    """`<famille>/<dossier du jeu>/<n>`: la clé d'un nom dans le fichier."""
    return f"{famille}/{jeu}/{numero}"


def _caractere_refuse(texte: str) -> bool:
    return any(unicodedata.category(lettre) in CATEGORIES_REFUSEES for lettre in texte)


def _meme(un: str, autre: str) -> bool:
    """Deux noms égaux sans compter la casse (`casefold`, puis NFC)."""
    return unicodedata.normalize("NFC", un.casefold()) == unicodedata.normalize(
        "NFC", autre.casefold()
    )


def _comme_un_defaut(nom: str) -> str:
    """La forme sous laquelle un nom se compare aux noms par défaut (règles 5 et 6).

    `_meme` ne voyait que la casse: « Sauvegarde 4 » écrit avec une espace
    insécable, U+2007, deux espaces ou un chiffre pleine chasse passait la règle 6,
    et le n°4 né plus tard se serait affiché comme le n°2 (relecture du
    8 décembre 2026, défaut 6). Ici: NFKC (les formes pleine chasse et les
    espaces de compatibilité), sans la casse, chaque chiffre décimal de
    n'importe quelle écriture ramené à son chiffre ASCII, et chaque suite de
    blancs Unicode réduite à une espace. Le nom gardé reste celui que la
    personne a écrit: seule la comparaison change.
    """
    plie = unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", nom).casefold())
    chiffres = "".join(
        str(unicodedata.decimal(lettre)) if unicodedata.category(lettre) == "Nd" else lettre
        for lettre in plie
    )
    return " ".join(chiffres.split())


def _comme(nom: str, defaut: str) -> bool:
    """Ce nom se lit-il comme ce nom par défaut ?"""
    return _comme_un_defaut(nom) == _comme_un_defaut(defaut)


def nom_net(
    brut: str | None,
    numero: int,
    defaut: Callable[[int], str],
    voisins: Iterable[str] = (),
) -> str | None:
    """Le nom à garder, ou rien pour retirer le nom choisi; lève `NomRefuse`.

    Les règles de contrats.md §3.9, dans leur ordre:

    1. mis en forme NFC, puis coupé des blancs de ses bords au sens de Rust;
    2. vide après cela, ou rien: le nom est retiré;
    3. de 1 à `NOM_MAX` points de code, sinon `trop_long`;
    4. aucun caractère des `CATEGORIES_REFUSEES`, sinon `caractere`;
    5. égal à son propre nom par défaut, sans compter la casse, les formes de
       compatibilité, l'écriture des chiffres ni les blancs (`_comme_un_defaut`):
       retiré;
    6. égal, de la même façon, au nom par défaut d'un AUTRE numéro, de 1 à 99:
       `reserve`. Sinon le n°4, créé plus tard, s'appellerait comme le n°2;
    7. égal au nom choisi d'une autre sauvegarde vivante de ce jeu (`voisins`):
       `pris`.

    `defaut(n)` est le nom par défaut du n°n, « Sauvegarde n », un mot du salon.
    """
    if brut is None:
        return None
    nom = coupe_comme_rust(unicodedata.normalize("NFC", brut))
    if nom == "":
        return None
    if len(nom) > NOM_MAX:
        raise NomRefuse("trop_long")
    if _caractere_refuse(nom):
        raise NomRefuse("caractere")
    if _comme(nom, defaut(numero)):
        return None
    if any(_comme(nom, defaut(autre)) for autre in range(1, NUMERO_MAX + 1) if autre != numero):
        raise NomRefuse("reserve")
    if any(_meme(nom, voisin) for voisin in voisins):
        raise NomRefuse("pris")
    return nom


def _nom_lisible(nom: object) -> bool:
    """Un nom tel que `nom_net` l'a gardé: les règles 1 à 4. Les règles 5 à 7
    dépendent des autres sauvegardes vivantes, que le fichier ne connaît pas."""
    return (
        isinstance(nom, str)
        and nom == coupe_comme_rust(unicodedata.normalize("NFC", nom))
        and 1 <= len(nom) <= NOM_MAX
        and not _caractere_refuse(nom)
    )


def _cle_lisible(cle: object) -> bool:
    if not isinstance(cle, str):
        return False
    trouvee = _CLE.fullmatch(cle)
    return (
        trouvee is not None
        and trouvee.group(2) not in (".", "..")
        and not _caractere_refuse(trouvee.group(2))
        and int(trouvee.group(3)) <= NUMERO_MAX
    )


def _table(brut: object) -> dict[str, dict[str, str]]:
    """La table lue, ou `FichierIllisible` avec ce qui ne va pas."""
    if not isinstance(brut, dict) or set(brut) != {"version", "noms"}:
        raise FichierIllisible("forme inattendue")
    if brut["version"] != VERSION or type(brut["version"]) is not int:
        raise FichierIllisible("une autre version")
    noms = brut["noms"]
    if not isinstance(noms, dict):
        raise FichierIllisible("forme inattendue")
    table: dict[str, dict[str, str]] = {}
    for qui, siens in noms.items():
        if not _EMPREINTE.fullmatch(qui) or not isinstance(siens, dict):
            raise FichierIllisible("forme inattendue")
        if not all(_cle_lisible(cle) for cle in siens):
            raise FichierIllisible("une clé hors des règles")
        if not all(_nom_lisible(nom) for nom in siens.values()):
            raise FichierIllisible("un nom hors des règles")
        table[qui] = dict(siens)
    return table


def lire(fichier: Path) -> dict[str, dict[str, str]]:
    """Toute la table, ou rien si le fichier manque; lève `FichierIllisible`.

    Sans suivre de lien et sans attendre: un tube nommé à sa place bloquerait le
    salon (`parties._ouvrir_regulier`). Borné à `LECTURE_MAX` octets: un fichier
    qui l'atteint n'est pas lu à moitié.
    """
    try:
        descripteur = os.open(fichier, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        return {}
    except OSError as erreur:
        raise FichierIllisible(f"ne s'ouvre pas ({erreur.strerror})") from erreur
    try:
        if not stat.S_ISREG(os.fstat(descripteur).st_mode):
            raise FichierIllisible("pas un fichier ordinaire")
        morceaux: list[bytes] = []
        lus = 0
        while lus <= LECTURE_MAX:
            morceau = os.read(descripteur, LECTURE_MAX + 1 - lus)
            if not morceau:
                break
            morceaux.append(morceau)
            lus += len(morceau)
    except OSError as erreur:
        raise FichierIllisible(f"ne se lit pas ({erreur.strerror})") from erreur
    finally:
        os.close(descripteur)
    if lus > LECTURE_MAX:
        raise FichierIllisible(f"plus de {LECTURE_MAX} octets")
    try:
        brut = json.loads(b"".join(morceaux).decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as erreur:
        raise FichierIllisible("pas du JSON") from erreur
    return _table(brut)


def contenu(table: dict[str, dict[str, str]]) -> bytes:
    """Les octets que `ecrire` pose: une forme stable, triée, en UTF-8."""
    propre = {qui: siens for qui, siens in sorted(table.items()) if siens}
    return (
        json.dumps({"version": VERSION, "noms": propre}, ensure_ascii=False, sort_keys=True) + "\n"
    ).encode("utf-8")


def ecrire(fichier: Path, table: dict[str, dict[str, str]]) -> None:
    """Remplace le fichier en une fois; lève `OSError` (dont `FichierTropGros`)."""
    octets = contenu(table)
    if len(octets) > LECTURE_MAX:
        raise FichierTropGros(f"le fichier des noms dépasserait {LECTURE_MAX} octets")
    fichier.parent.mkdir(parents=True, exist_ok=True)
    provisoire = fichier.with_name(f".{fichier.name}.{secrets.token_hex(6)}")
    descripteur = os.open(
        provisoire, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600
    )
    try:
        try:
            # Le mode d'`open` passe par l'umask; `fchmod` le pose tel quel.
            os.fchmod(descripteur, 0o600)
            reste = memoryview(octets)
            while reste:
                reste = reste[os.write(descripteur, reste) :]
            os.fsync(descripteur)
        finally:
            os.close(descripteur)
        os.replace(provisoire, fichier)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(provisoire)
        raise
    # Le renommage lui-même, sur le disque: sans lui, une coupure de courant
    # pourrait rendre l'ancien fichier après un renommage annoncé réussi.
    dossier = os.open(fichier.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(dossier)
    finally:
        os.close(dossier)


def _provisoire(fichier: Path) -> re.Pattern[str]:
    """Le nom qu'`ecrire` donne à son fichier provisoire, et lui seul."""
    return re.compile(rf"\.{re.escape(fichier.name)}\.[0-9a-f]{{12}}")


def retirer_provisoires(fichier: Path) -> int:
    """Retire les fichiers provisoires qu'une écriture tuée a laissés; rend leur nombre.

    `ecrire` retire son provisoire sur toute exception, mais un SIGKILL entre
    sa création et `os.replace` le laissait pour toujours (relecture du
    8 décembre 2026, défaut 7). Au départ du salon, aucune écriture ne tourne:
    chaque fichier ORDINAIRE au nom exact d'un provisoire est retiré. Un lien
    ou un dossier à ce nom ne vient pas d'`ecrire`, et reste. Un dossier qui
    manque ou ne se lit pas ne retire rien: le départ du salon n'en dépend pas.
    """
    forme = _provisoire(fichier)
    retires = 0
    try:
        with os.scandir(fichier.parent) as entrees:
            laisses = [
                entree.path
                for entree in entrees
                if forme.fullmatch(entree.name) and entree.is_file(follow_symlinks=False)
            ]
    except OSError:
        return 0
    for chemin in laisses:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(chemin)
            retires += 1
    return retires


class NomsSauvegardes:
    """Le fichier des noms, lu à chaque demande et écrit sous un verrou."""

    def __init__(self, fichier: Path) -> None:
        self._fichier = fichier
        self._ecriture = Lock()

    @property
    def fichier(self) -> Path:
        return self._fichier

    def nettoyer(self) -> None:
        """Au départ du salon: les provisoires d'une écriture tuée (`retirer_provisoires`)."""
        if retires := retirer_provisoires(self._fichier):
            LOG.warning("fichiers provisoires des noms de sauvegardes retirés: %d", retires)

    def de(self, empreinte: str) -> dict[str, str]:
        """Les noms de CETTE personne, pour les montrer; aucun si le fichier ne se lit pas.

        Sur un fil: il lit le disque. Un fichier illisible fait montrer à chacun
        ses noms par défaut, et le dit au journal du salon.
        """
        try:
            return dict(lire(self._fichier).get(empreinte, {}))
        except FichierIllisible as erreur:
            # En WARNING, comme le refus de la liste stricte (`routes/profil.py`):
            # le salon ne configure pas `logging`, et c'est le niveau que le
            # dernier recours de Python écrit sur stderr, donc au journal.
            LOG.warning("le fichier des noms de sauvegardes ne se lit pas: %s", erreur.raison)
            return {}

    async def changer(
        self,
        empreinte: str,
        cle: str,
        voulu: str | None,
        numero: int,
        defaut: Callable[[int], str],
        voisines: Iterable[str],
    ) -> str | None:
        """Garde ce nom pour cette sauvegarde, ou le retire; rend le nom gardé.

        `voisines`: les clés des AUTRES sauvegardes vivantes de ce jeu, à cette
        personne. Lit, vérifie et écrit sous le verrou: deux renommages ne se
        croisent pas. Lève `NomRefuse`, `FichierIllisible` (sans rien écrire)
        ou `OSError`.
        """
        voisines = list(voisines)
        # Les règles qui ne dépendent pas du fichier passent d'abord: un nom
        # trop long se dit tel quel, même quand le fichier ne se lit pas.
        nom = nom_net(voulu, numero, defaut)
        async with self._ecriture:

            def lire_changer_ecrire() -> str | None:
                table = lire(self._fichier)
                siens = table.setdefault(empreinte, {})
                if nom is not None:
                    nom_net(nom, numero, defaut, [siens[v] for v in voisines if v in siens])
                    if siens.get(cle) == nom:
                        return nom
                    siens[cle] = nom
                elif cle in siens:
                    del siens[cle]
                else:
                    return None
                ecrire(self._fichier, table)
                return nom

            return await to_thread.run_sync(lire_changer_ecrire)
