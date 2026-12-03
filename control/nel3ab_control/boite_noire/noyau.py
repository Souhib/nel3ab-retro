"""Ce que le noyau dit de la carte graphique: blocages, réinitialisations, défauts de page.

# Le trou que ça bouche

Le 2 décembre 2026, le mode de shaders par défaut de RPCS3 a bloqué la carte
graphique partagée trois fois (12:18:20, 13:42:38 et 13:42:43 UTC). À chaque
fois, le noyau a écrit qu'un travail de `rpcs3` ne finissait pas sur l'anneau
`gfx_0.0.0`, puis qu'il réinitialisait cet anneau; au labo, les voisins de la
carte ont perdu jusqu'à 2 s, et un client Vulkan son périphérique (ADR D72). La
boîte noire n'en voyait qu'une chute sans nom. Le 14 novembre 2026, un défaut de
page d'`eden-cli` (Switch 2) a fait réinitialiser quatre fois son anneau en six
secondes, et deux anneaux de calcul d'un `ffmpeg` de Jellyfin en même temps.

# Comment on lit le noyau

Par un `journalctl -k -f -o json` qui tourne avec le service, et pas par
`/dev/kmsg`. Mesuré sur lgf le 3 décembre 2026, une salle Switch en cours:

- `journalctl -k -f` coûte 12,4 ms de processeur à son départ, puis 11,8 ms en
  120 s (0,01 % d'un cœur, 46 réveils), et 34 Mio de mémoire; une ligne arrive
  130 à 420 ms après que journald l'a reçue;
- `/dev/kmsg` ne coûterait rien au repos, mais il demande CAP_SYSLOG
  (`kernel.dmesg_restrict = 1`): un shell du même compte se le voit refuser, et
  son coût sous les droits du service n'a donc pas pu se mesurer. Le journal se
  lit par le groupe `adm`, que le compte du service a.

Le journal a deux autres avantages. Un suiveur mort reprend APRÈS le dernier
curseur lu (`--after-cursor`), sans perdre les lignes écrites entre-temps. Et
chaque ligne porte l'heure murale de sa réception (`__REALTIME_TIMESTAMP`), celle
des relevés. L'horloge propre du noyau (`_SOURCE_MONOTONIC_TIMESTAMP`) dérive:
elle avait 2,13 s de retard sur `CLOCK_MONOTONIC` après 16,4 jours (0,13 s par
jour, mesuré le 3 décembre 2026 sur toutes les lignes du démarrage). On date
donc par la réception, jamais par elle.

# Ce qu'est un épisode

Les lignes viennent du noyau 7.0.0-43 de lgf, telles quelles dans
`tests/boite_noire/echantillons/noyau_*.jsonl`:

    amdgpu 0000:06:00.0: Dumping IP State
    amdgpu 0000:06:00.0: Dumping IP State Completed
    amdgpu 0000:06:00.0: [drm] AMDGPU device coredump file has been created
    amdgpu 0000:06:00.0: [drm] Check your /sys/class/drm/card0/device/devcoredump/data
    amdgpu 0000:06:00.0: ring gfx_0.0.0 timeout, signaled seq=86739877, emitted seq=86739879
    amdgpu 0000:06:00.0:  Process rpcs3 pid 1941091 thread rsx::thread pid 1941225
    amdgpu 0000:06:00.0: Starting gfx_0.0.0 ring reset
    amdgpu 0000:06:00.0: Ring gfx_0.0.0 reset succeeded
    amdgpu 0000:06:00.0: [drm] device wedged, but recovered through reset

Un BLOCAGE commence à la ligne `ring … timeout` et finit à `device wedged, but
recovered`. Les lignes de vidage qui la précèdent sont les siennes. La ligne
`Process` qui suit immédiatement une ligne d'ancrage (le blocage, ou un défaut de
page) nomme le processus de cette ligne-là, et d'aucune autre: le 14 novembre à
14:42:08, les défauts de page d'`eden-cli` tombent entre le vidage et le blocage
d'un anneau de `ffmpeg`. Quand l'anneau ne se réinitialise pas, le noyau
réinitialise la carte entière (le 7 novembre 2026: `reset failed`, `GPU reset
begin!`, `MODE1 reset`, `VRAM is lost`, 1,27 s jusqu'à la fin).

Le processus que le noyau nomme est celui dont le travail n'a pas fini, pas
forcément celui qui a bloqué la carte: le 14 novembre, les `ffmpeg` de Jellyfin
ont été nommés sur deux anneaux de calcul pendant le blocage d'`eden-cli`.
Le texte dit donc « bloquée … : ffmpeg », jamais « ffmpeg a bloqué ».

# Qui, et dans quelle salle

Le pid du noyau est le pid global, celui des relevés. L'identité d'un processus
est son pid ET son instant de naissance: un pid se réutilise, et un nom change
(shadPS4 renomme son fil principal). Un moteur relevé APRÈS la réception de la
ligne et né AVANT elle est le processus qui portait ce pid à cet instant: deux
processus ne portent jamais le même pid en même temps. Sinon, un moteur du relevé
d'avant, né avant la ligne, et disparu depuis, est nommé avec cette preuve plus
faible écrite à côté. Tout autre processus est « hors salle », sous son nom.
"""

import json
import os
import re
import subprocess  # suivre `journalctl` est le travail de ce module
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

#: Le programme suivi, et ses arguments. `-n 0` au premier départ: sans lui,
#: `journalctl -f` rend d'abord les dix dernières lignes, et une boîte noire qui
#: redémarre rejouerait un vieux blocage (vérifié le 3 décembre 2026: dix lignes
#: rendues sans `-n`, aucune avec `-n 0`). Une reprise passe `--after-cursor`, qui
#: l'emporte sur `-n`.
ARGUMENTS = ("-k", "-f", "-o", "json", "--no-pager")

#: Le délai d'un travail sur la carte avant que le noyau le déclare bloqué, quand
#: `lockup_timeout` est vide: « default: 2000 » dans `modinfo amdgpu` du noyau
#: 7.0.0-43, et la valeur de lgf le 3 décembre 2026 est vide. Le 14 novembre, les
#: blocages successifs du même anneau sont tombés à 2,04 à 2,18 s d'écart.
DELAI_PAR_DEFAUT_MS = 2000

#: Où le module amdgpu dit son délai.
PARAMETRE_DELAI = Path("/sys/module/amdgpu/parameters/lockup_timeout")

#: Une ligne d'épisode qui arrive plus tard que ceci après la précédente commence
#: un autre épisode. Le plus long écart mesuré DANS un épisode est de 0,50 s (la
#: réinitialisation de la carte entière du 7 novembre 2026, entre `GPU smu mode1
#: reset` et `GPU reset succeeded`); deux blocages du même anneau sont séparés
#: d'au moins le délai du noyau, 2 s (2,04 à 2,18 s le 14 novembre). 1,5 s
#: sépare les deux.
CALME = timedelta(seconds=1.5)

#: Les lignes du noyau qui parlent de la carte graphique: celles du pilote, et
#: celles de DRM qu'il préfixe. Ce que les captures gardent du journal du noyau.
LIGNE_GPU = re.compile(r"\bamdgpu\b|\[drm\]")

_PREFIXE = re.compile(r"^amdgpu [0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-9a-f]: ")
_BLOCAGE = re.compile(
    r"^ring (?P<anneau>\S+) timeout, signaled seq=(?P<signale>\d+), emitted seq=(?P<emis>\d+)$"
)
_PROCESSUS = re.compile(
    r"^\s*Process (?P<nom>.*?) pid (?P<pid>\d+) thread (?P<fil>.*?) pid (?P<tid>\d+)\s*$"
)
_DEFAUT = re.compile(r"^\[\w+\] page fault \(src_id:\d+ ring:\d+ vmid:\d+ pasid:\d+\)$")
#: Les lignes qui détaillent un défaut de page, sous lui.
_DETAIL_DEFAUT = re.compile(
    r"^\s*(in page starting at address|GCVM_L2_PROTECTION_FAULT_STATUS|Faulty UTCL2 client ID"
    r"|MORE_FAULTS|WALKER_ERROR|PERMISSION_FAULTS|MAPPING_ERROR|RW:)"
)
#: Le vidage qui précède un blocage.
_VIDAGE = re.compile(r"^Dumping IP State( Completed)?$|^\[drm\] Check your .*devcoredump")
_COREDUMP = re.compile(r"^\[drm\] AMDGPU device coredump file has been created$")
_ANNEAU_COMMENCE = re.compile(r"^Starting (?P<anneau>\S+) ring reset$")
_ANNEAU_REUSSI = re.compile(r"^Ring (?P<anneau>\S+) reset succeeded$")
_ANNEAU_ECHOUE = re.compile(r"^Ring (?P<anneau>\S+) reset failed$")
_CARTE_COMMENCE = re.compile(r"^GPU reset begin!")
_CARTE_REUSSIE = re.compile(r"^GPU reset\(\d+\) succeeded!$")
_MEMOIRE_PERDUE = re.compile(r"^VRAM is lost due to GPU reset!$")
_RECUPEREE = re.compile(r"^\[drm\] device wedged, but recovered through reset$")


@dataclass(frozen=True)
class LigneNoyau:
    """Une ligne du journal du noyau, datée par sa réception."""

    #: L'heure murale de réception par journald, en UTC.
    quand: datetime
    message: str
    #: `CLOCK_MONOTONIC` à la réception, en secondes: ce qui se compare à la
    #: naissance d'un processus. Rien si journald ne l'a pas écrit.
    recu_s: float | None = None
    curseur: str | None = None

    def brute(self) -> str:
        """La ligne comme `journalctl -o short-iso-precise` la montre, sans l'hôte."""
        return f"{self.quand.isoformat(timespec='microseconds')} {self.message}"


def lire_entree(brute: bytes | str) -> LigneNoyau | None:
    """Une entrée de `journalctl -o json`, ou rien si elle ne se lit pas.

    journald écrit un message qui n'est pas de l'UTF-8 comme une liste d'octets.
    """
    try:
        entree = json.loads(brute)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(entree, dict):
        return None
    message = entree.get("MESSAGE")
    if isinstance(message, list):
        message = bytes(o for o in message if isinstance(o, int) and 0 <= o < 256).decode(
            "utf-8", "replace"
        )
    if not isinstance(message, str):
        return None
    try:
        reel = int(entree["__REALTIME_TIMESTAMP"])
    except (KeyError, TypeError, ValueError):
        return None
    quand = datetime.fromtimestamp(reel // 1_000_000, tz=UTC).replace(microsecond=reel % 1_000_000)
    try:
        recu_s: float | None = int(entree["__MONOTONIC_TIMESTAMP"]) / 1e6
    except (KeyError, TypeError, ValueError):
        recu_s = None
    curseur = entree.get("__CURSOR")
    return LigneNoyau(quand, message, recu_s, curseur if isinstance(curseur, str) else None)


def texte_gpu(message: str) -> str | None:
    """Le texte d'une ligne du pilote amdgpu, sans son préfixe, ou rien."""
    trouve = _PREFIXE.match(message)
    return message[trouve.end() :] if trouve else None


def delais(parametre: str | None) -> Callable[[str], int | None]:
    """Le délai de blocage de chaque anneau, d'après `lockup_timeout`.

    Vide ou 0: le défaut du module. Une valeur: tous les anneaux. Quatre
    valeurs: graphique, calcul, SDMA, vidéo (`modinfo amdgpu`). Négatif: jamais
    (rien). Un paramètre illisible ne donne aucun délai: on ne l'invente pas.
    """
    if parametre is None:
        return lambda _anneau: None
    valeurs: list[int | None] = []
    for morceau in parametre.strip().split(",") if parametre.strip() else ["0"]:
        try:
            valeur = int(morceau)
        except ValueError:
            return lambda _anneau: None
        valeurs.append(DELAI_PAR_DEFAUT_MS if valeur == 0 else None if valeur < 0 else valeur)

    def delai(anneau: str) -> int | None:
        if len(valeurs) == 1:
            return valeurs[0]
        rang = (
            0
            if anneau.startswith("gfx")
            else 1
            if anneau.startswith(("comp", "kiq"))
            else 2
            if anneau.startswith("sdma")
            else 3
        )
        return valeurs[rang] if rang < len(valeurs) else DELAI_PAR_DEFAUT_MS

    return delai


def delais_du_module(chemin: Path = PARAMETRE_DELAI) -> Callable[[str], int | None]:
    """Les délais que le module amdgpu chargé applique."""
    try:
        return delais(chemin.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return delais(None)


@dataclass
class Episode:
    """Un blocage de la carte, ou une rafale de défauts de page."""

    #: « blocage », « défauts de page », ou « vidage » (un vidage sans blocage lu).
    genre: str
    #: La ligne qui l'a ouvert, à sa réception.
    quand: datetime
    #: Sa dernière ligne lue.
    fin: datetime
    anneau: str | None = None
    signale: int | None = None
    emis: int | None = None
    #: Le processus que le noyau nomme: nom, pid, fil, tid. Rien quand la ligne
    #: `Process` manque.
    processus: dict[str, Any] | None = None
    #: La réinitialisation de l'anneau: « commencée », « réussie », « échouée ».
    anneau_reinitialise: str | None = None
    #: Celle de la carte entière, quand l'anneau n'a pas suffi.
    carte_reinitialisee: str | None = None
    memoire_video_perdue: bool = False
    #: `device wedged, but recovered through reset`: l'épisode est fini.
    recuperee: bool = False
    #: Le noyau a écrit un vidage de la carte (devcoredump).
    vidage: bool = False
    #: Le délai du noyau pour cet anneau, en ms: combien de temps au moins le
    #: travail a tenu l'anneau avant d'être déclaré bloqué.
    delai_ms: int | None = None
    #: Les défauts de page, par processus: nom, pid, fil, tid, fois.
    defauts: list[dict[str, Any]] = field(default_factory=list)
    #: La réception de la ligne d'ancrage, en secondes de `CLOCK_MONOTONIC`.
    recu_s: float | None = None
    #: Les lignes telles quelles, en UTC.
    lignes: list[str] = field(default_factory=list)

    def vers_journal(self) -> dict[str, Any]:
        """Les champs à écrire, sans ceux qui ne servent qu'à la lecture."""
        champs = {
            cle: valeur
            for cle, valeur in self.__dict__.items()
            if cle not in ("quand", "fin", "recu_s") and valeur is not None and valeur != []
        }
        champs["fin"] = self.fin.isoformat(timespec="microseconds")
        return champs


class Lecteur:
    """Range les lignes du noyau en épisodes, dans l'ordre où elles arrivent."""

    def __init__(self, delai: Callable[[str], int | None] | None = None) -> None:
        self._delai = delai or delais("")
        #: Le vidage qui attend son blocage.
        self._preambule: list[LigneNoyau] = []
        self._blocage: Episode | None = None
        self._defauts: Episode | None = None
        #: Les défauts de page bruts de la rafale ouverte, avec leur processus.
        self._fautes: list[dict[str, Any]] = []
        #: Les lignes d'ancrage (un blocage, ou un défaut de page) qui attendent
        #: encore leur ligne `Process`. Une ligne `Process` va à la PLUS RÉCENTE:
        #: le noyau l'écrit juste après la sienne, mais un défaut de page traité
        #: sur un autre cœur peut s'intercaler, avec sa propre ligne `Process`.
        self._ancres: list[Episode | dict[str, Any]] = []

    def lire(self, ligne: LigneNoyau) -> list[Episode]:
        """Les épisodes que cette ligne ferme."""
        texte = texte_gpu(ligne.message)
        if texte is None:
            return []
        fermes = self._expires(ligne.quand)
        if (trouve := _PROCESSUS.match(texte)) is not None:
            processus = {
                "nom": trouve["nom"],
                "pid": int(trouve["pid"]),
                "fil": trouve["fil"],
                "tid": int(trouve["tid"]),
            }
            if self._ancres:
                ancre = self._ancres.pop()
                if isinstance(ancre, Episode):
                    ancre.processus = processus
                else:
                    ancre["processus"] = processus
                self._ajouter(ligne, au_defaut=not isinstance(ancre, Episode))
            return fermes
        if (trouve := _BLOCAGE.match(texte)) is not None:
            if self._blocage is not None:
                fermes.append(self._blocage)
                self._oublier(self._blocage)
            self._blocage = Episode(
                "blocage",
                ligne.quand,
                ligne.quand,
                anneau=trouve["anneau"],
                signale=int(trouve["signale"]),
                emis=int(trouve["emis"]),
                delai_ms=self._delai(trouve["anneau"]),
                recu_s=ligne.recu_s,
                vidage=any(_COREDUMP.match(texte_gpu(un.message) or "") for un in self._preambule),
                lignes=[un.brute() for un in self._preambule] + [ligne.brute()],
            )
            self._preambule = []
            self._ancres.append(self._blocage)
            return fermes
        if _DEFAUT.match(texte):
            if self._defauts is None:
                self._defauts = Episode("défauts de page", ligne.quand, ligne.quand)
                self._defauts.recu_s = ligne.recu_s
            faute: dict[str, Any] = {"processus": None}
            self._fautes.append(faute)
            self._ancres.append(faute)
            self._ajouter(ligne, au_defaut=True)
            return fermes
        if _DETAIL_DEFAUT.match(texte) and self._defauts is not None:
            self._ajouter(ligne, au_defaut=True)
            return fermes
        if _VIDAGE.match(texte) or _COREDUMP.match(texte):
            self._preambule.append(ligne)
            return fermes
        episode = self._blocage
        if episode is None:
            # Hors d'un épisode: une ligne de démarrage du pilote, un rappel
            # d'interruption manquée. Les captures les gardent; pas un épisode.
            return fermes
        episode.lignes.append(ligne.brute())
        episode.fin = ligne.quand
        if _ANNEAU_COMMENCE.match(texte):
            episode.anneau_reinitialise = "commencée"
        elif _ANNEAU_REUSSI.match(texte):
            episode.anneau_reinitialise = "réussie"
        elif _ANNEAU_ECHOUE.match(texte):
            episode.anneau_reinitialise = "échouée"
        elif _CARTE_COMMENCE.match(texte):
            episode.carte_reinitialisee = "commencée"
        elif _CARTE_REUSSIE.match(texte):
            episode.carte_reinitialisee = "réussie"
        elif _MEMOIRE_PERDUE.match(texte):
            episode.memoire_video_perdue = True
        elif _RECUPEREE.match(texte):
            episode.recuperee = True
            fermes.append(episode)
            self._blocage = None
            self._oublier(episode)
        return fermes

    def fermer(self, maintenant: datetime) -> list[Episode]:
        """Les épisodes restés ouverts plus de `CALME` sans nouvelle ligne."""
        return self._expires(maintenant)

    def _ajouter(self, ligne: LigneNoyau, *, au_defaut: bool) -> None:
        """Une ligne `Process` ou de détail, au défaut ou au blocage qu'elle suit."""
        cible = self._defauts if au_defaut else self._blocage
        if cible is not None:
            cible.lignes.append(ligne.brute())
            cible.fin = ligne.quand

    def _expires(self, maintenant: datetime) -> list[Episode]:
        fermes: list[Episode] = []
        if self._blocage is not None and maintenant - self._blocage.fin > CALME:
            fermes.append(self._blocage)
            self._oublier(self._blocage)
            self._blocage = None
        if self._defauts is not None and maintenant - self._defauts.fin > CALME:
            fermes.append(self._fermer_defauts(self._defauts))
        if self._preambule and maintenant - self._preambule[-1].quand > CALME:
            premier, dernier = self._preambule[0], self._preambule[-1]
            fermes.append(
                Episode(
                    "vidage",
                    premier.quand,
                    dernier.quand,
                    recu_s=premier.recu_s,
                    vidage=any(
                        _COREDUMP.match(texte_gpu(un.message) or "") for un in self._preambule
                    ),
                    lignes=[un.brute() for un in self._preambule],
                )
            )
            self._preambule = []
        return fermes

    def _oublier(self, *ancres: Episode | dict[str, Any]) -> None:
        """Ces lignes d'ancrage ne prennent plus de ligne `Process`: leur épisode est fermé."""
        self._ancres = [un for un in self._ancres if all(un is not autre for autre in ancres)]

    def _fermer_defauts(self, episode: Episode) -> Episode:
        self._oublier(*self._fautes)
        comptes: dict[tuple[Any, ...], dict[str, Any]] = {}
        for faute in self._fautes:
            processus = faute.get("processus") or {}
            cle = tuple(processus.get(nom) for nom in ("nom", "pid", "fil", "tid"))
            compte = comptes.setdefault(cle, {**processus, "fois": 0})
            compte["fois"] += 1
        episode.defauts = list(comptes.values())
        self._defauts, self._fautes = None, []
        return episode


# -- qui, et dans quelle salle --------------------------------------------------


def attribuer(
    processus: dict[str, Any] | None,
    recu_s: float | None,
    apres: Iterable[dict[str, Any]],
    avant: Iterable[dict[str, Any]],
    voisins: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """La salle du processus que le noyau nomme, et la preuve de son identité.

    `apres` sont les moteurs du relevé pris après la réception de la ligne,
    `avant` ceux du relevé d'avant. Chaque moteur porte `naissance_s`, en
    secondes depuis le démarrage, sur l'horloge de `recu_s`.
    """
    if processus is None:
        return {"salle": None, "preuve": "processus non nommé par le noyau"}
    pid = processus.get("pid")
    for moteurs, preuve in (
        (apres, "pid et naissance"),
        (avant, "pid et naissance au relevé d'avant, processus fini depuis"),
    ):
        for moteur in moteurs:
            naissance = moteur.get("naissance_s")
            if (
                moteur.get("pid") == pid
                and isinstance(naissance, int | float)
                and recu_s is not None
                and naissance <= recu_s
            ):
                trouve = {"salle": moteur.get("salle"), "moteur": moteur.get("moteur")}
                if moteur.get("conteneur"):
                    trouve["conteneur"] = moteur["conteneur"]
                return {**trouve, "preuve": preuve}
    hors: dict[str, Any] = {"salle": None, "hors_salle": True}
    voisins = voisins or {}
    if any(un.get("pid") == pid for un in voisins.get("jellyfin_ffmpeg") or []):
        hors["voisin"] = "Jellyfin"
    elif any(un.get("pid") == pid for un in voisins.get("kfd") or []):
        hors["voisin"] = "ROCm"
    return hors


# -- en clair ------------------------------------------------------------------------


def _qui(processus: dict[str, Any] | None) -> str:
    """« rpcs3, salle 1 », « ffmpeg (hors salle, Jellyfin) », « processus non nommé »."""
    if not processus:
        return "processus non nommé par le noyau"
    nom = str(processus.get("nom") or "?")
    if isinstance(processus.get("salle"), int):
        return f"{nom}, salle {processus['salle']}"
    if processus.get("hors_salle"):
        voisin = processus.get("voisin")
        return f"{nom} (hors salle{f', {voisin}' if voisin else ''})"
    return nom


def en_clair(episode: dict[str, Any]) -> str:
    """Une phrase pour un épisode tel que le journal de la boîte noire le garde."""
    genre = episode.get("genre")
    if genre == "défauts de page":
        morceaux = [
            f"{_qui(un)}, {un.get('fois', 1)} fois"
            for un in episode.get("defauts") or []
            if isinstance(un, dict)
        ]
        return "défauts de page de la carte graphique : " + ("; ".join(morceaux) or "?")
    if genre == "vidage":
        return "la carte graphique a écrit un vidage sans blocage lu dans le journal du noyau"
    delai = episode.get("delai_ms")
    duree = f" {delai / 1000:g} s (délai du noyau)" if isinstance(delai, int | float) else ""
    anneau = episode.get("anneau") or "?"
    if episode.get("carte_reinitialisee"):
        suite = f" ; l'anneau {anneau} n'a pas pu être réinitialisé, la carte entière " + (
            "l'a été" if episode["carte_reinitialisee"] == "réussie" else "a commencé à l'être"
        )
        if episode.get("memoire_video_perdue"):
            suite += " (mémoire vidéo perdue)"
        texte = f"la carte graphique s'est bloquée{duree}{suite} : {_qui(episode.get('processus'))}"
    else:
        etat = episode.get("anneau_reinitialise")
        apres = (
            "puis réinitialisée"
            if etat == "réussie"
            else "et sa réinitialisation a échoué"
            if etat == "échouée"
            else "sans réinitialisation lue"
        )
        texte = (
            f"la carte graphique s'est bloquée{duree} {apres} : "
            f"{_qui(episode.get('processus'))}, anneau {anneau}"
        )
    if not episode.get("recuperee"):
        texte += " ; fin de l'épisode non lue dans le journal du noyau"
    return texte


# -- le suiveur ------------------------------------------------------------------


class _Processus(Protocol):
    pid: int
    stdout: Any

    def poll(self) -> int | None: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...

    def wait(self, timeout: float | None = None) -> int: ...


#: Lance le suiveur: ses arguments, et le fichier où va sa sortie d'erreur.
Lanceur = Callable[[list[str], Path], _Processus]


def lancer(argv: list[str], erreurs: Path) -> "subprocess.Popen[bytes]":
    """Le vrai lanceur. L'erreur va dans un fichier, en ajout, jamais au néant."""
    erreurs.parent.mkdir(parents=True, exist_ok=True)
    with erreurs.open("ab") as sortie:
        return subprocess.Popen(  # noqa: S603 - programme fixe, arguments en tableau, pas de shell
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=sortie
        )


#: L'attente avant de relancer un suiveur mort, puis son double à chaque échec,
#: jusqu'au plafond. Cinq secondes: le `RestartSec` du service lui-même.
RELANCE_MIN_S = 5.0
RELANCE_MAX_S = 300.0

#: Combien de temps un départ doit tenir avant d'être annoncé. Un curseur refusé
#: fait sortir `journalctl` sur 1 aussitôt (vérifié le 3 décembre 2026); une
#: seconde, c'est le tour suivant de la boucle en partie (deux secondes).
VIVANT_S = 1.0


class SuiveurNoyau:
    """Le `journalctl -k -f` du service: ses lignes, sa mort, sa reprise, son coût.

    Rien ne bloque: `nouvelles` lit ce que le tube contient déjà. Seuls les
    changements d'état s'écrivent: « noyau suivi » au premier départ, « noyau
    perdu » quand le suiveur meurt ou ne démarre pas, « noyau repris » quand un
    autre tient. Un départ ne s'annonce qu'une fois le processus vivant depuis
    `VIVANT_S`: un `journalctl` qui refuse son curseur sort en quelques
    millisecondes, et une reprise annoncée avant aurait menti. Entre les deux,
    chaque relevé porte `noyau_suivi`.
    """

    def __init__(
        self,
        erreurs: Path,
        programme: str = "journalctl",
        lanceur: Lanceur = lancer,
        horloge: Callable[[], float] = time.monotonic,
        proc: Path = Path("/proc"),
    ) -> None:
        self._erreurs = erreurs
        self._programme = programme
        self._lanceur = lanceur
        self._horloge = horloge
        self._proc = proc
        self._processus: _Processus | None = None
        self._reste = b""
        self._curseur: str | None = None
        #: Le curseur avec lequel le processus actuel a démarré, et combien de
        #: lignes il a rendues: un curseur refusé se laisse tomber.
        self._depart_curseur: str | None = None
        self._lignes_rendues = 0
        self._depart = float("-inf")
        self._prochain = float("-inf")
        self._attente = RELANCE_MIN_S
        #: Depuis quand le noyau n'est plus suivi, et si la perte est déjà dite.
        self._perdu: datetime | None = None
        self._perte_dite = False
        #: Ce que le départ en cours annoncera quand il aura tenu `VIVANT_S`.
        self._a_annoncer: dict[str, Any] | None = None
        self._jamais_suivi = True
        self._cpu_ns: int | None = None

    @property
    def suivi(self) -> bool:
        return self._processus is not None and self._processus.poll() is None

    def nouvelles(self, maintenant: datetime) -> tuple[list[LigneNoyau], list[dict[str, Any]]]:
        """Les lignes arrivées depuis l'appel précédent, et les changements d'état."""
        etats: list[dict[str, Any]] = []
        if self._processus is None and self._horloge() >= self._prochain:
            self._demarrer(maintenant, etats)
        processus = self._processus
        if processus is None:
            return [], etats
        lignes = self._lire(processus)
        code = processus.poll()
        if code is None:
            if self._a_annoncer is not None and self._horloge() - self._depart >= VIVANT_S:
                etats.append(self._a_annoncer)
                self._a_annoncer = None
                self._perdu, self._perte_dite = None, False
                self._jamais_suivi = False
                self._attente = RELANCE_MIN_S
            return lignes, etats
        # Ce qu'il a écrit avant de mourir est encore dans le tube.
        lignes += self._lire(processus)
        self._processus = None
        self._cpu_ns = None
        self._a_annoncer = None
        if self._depart_curseur is not None and self._lignes_rendues == 0:
            self._curseur = None
        self._perdre(maintenant, code, self._derniere_erreur(), etats)
        return lignes, etats

    def cout_ms(self) -> float | None:
        """Le processeur pris par le suiveur depuis l'appel précédent, en ms.

        Lu dans `schedstat` (nanosecondes), et pas dans `stat` (tics de 10 ms):
        à 0,01 % d'un cœur, un relevé de deux secondes vaudrait toujours zéro tic.
        """
        processus = self._processus
        if processus is None:
            return None
        try:
            texte = (self._proc / str(processus.pid) / "schedstat").read_text()
            ns = int(texte.split()[0])
        except (OSError, ValueError, IndexError):
            return None
        avant, self._cpu_ns = self._cpu_ns, ns
        return None if avant is None else round((ns - avant) / 1e6, 2)

    def arreter(self) -> None:
        processus, self._processus = self._processus, None
        if processus is None:
            return
        processus.terminate()
        try:
            processus.wait(timeout=2)
        except subprocess.TimeoutExpired:
            processus.kill()

    def _perdre(
        self,
        maintenant: datetime,
        code: int | None,
        erreur: str | None,
        etats: list[dict[str, Any]],
    ) -> None:
        """Le suiveur est mort, ou n'a pas démarré: dit une fois, et relancé plus tard."""
        if self._perdu is None:
            self._perdu = maintenant
        if not self._perte_dite:
            etats.append(
                {"quoi": "noyau perdu", "code": code, "erreur": erreur, "relance_s": self._attente}
            )
            self._perte_dite = True
        self._prochain = self._horloge() + self._attente
        self._attente = min(RELANCE_MAX_S, self._attente * 2)

    def _demarrer(self, maintenant: datetime, etats: list[dict[str, Any]]) -> None:
        argv = [self._programme, *ARGUMENTS]
        argv += [f"--after-cursor={self._curseur}"] if self._curseur else ["-n", "0"]
        try:
            processus = self._lanceur(argv, self._erreurs)
        except OSError as erreur:
            self._perdre(maintenant, None, f"{type(erreur).__name__}: {erreur}", etats)
            return
        os.set_blocking(processus.stdout.fileno(), False)
        self._processus = processus
        self._reste = b""
        self._depart = self._horloge()
        self._depart_curseur = self._curseur
        self._lignes_rendues = 0
        if self._jamais_suivi and self._perdu is None:
            self._a_annoncer = {"quoi": "noyau suivi", "argv": argv}
        else:
            self._a_annoncer = {
                "quoi": "noyau repris",
                "perdu_depuis": (self._perdu or maintenant).isoformat(timespec="milliseconds"),
                # Après le dernier curseur lu, journald rend les lignes écrites
                # entre-temps; sans curseur, elles ne sont pas lues.
                "sans_perte": self._curseur is not None,
            }

    def _lire(self, processus: _Processus) -> list[LigneNoyau]:
        morceaux: list[bytes] = []
        while True:
            try:
                morceau = os.read(processus.stdout.fileno(), 65536)
            except OSError:
                # BlockingIOError compris: le tube est vide pour l'instant.
                break
            if not morceau:
                break
            morceaux.append(morceau)
        if not morceaux:
            return []
        *completes, self._reste = (self._reste + b"".join(morceaux)).split(b"\n")
        lignes = [ligne for brute in completes if brute and (ligne := lire_entree(brute))]
        if lignes:
            self._lignes_rendues += len(lignes)
            dernier = next((un.curseur for un in reversed(lignes) if un.curseur), None)
            self._curseur = dernier or self._curseur
        return lignes

    def _derniere_erreur(self) -> str | None:
        """La dernière ligne de sa sortie d'erreur, pour la dire avec sa mort."""
        try:
            with self._erreurs.open("rb") as fichier:
                fichier.seek(max(0, fichier.seek(0, os.SEEK_END) - 4096))
                lignes = [un for un in fichier.read().decode("utf-8", "replace").splitlines() if un]
        except OSError:
            return None
        return lignes[-1][:300] if lignes else None
