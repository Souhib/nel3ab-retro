"""Amorce du banc doré: lance un vrai script de salle, sans Docker ni carte graphique.

    /usr/bin/python3 amorce.py <consigne.json> <script> <rom> <titre> <emplacement> <runtime>

Le banc (`banc.py`) la lance dans un interpréteur neuf, comme le worker lance
un adaptateur (`external.rs`: `python3 <script> <rom> <titre> <emplacement>
<runtime>`). Elle remplace seulement des points d'entrée de la bibliothèque
standard: `subprocess.run`, `subprocess.Popen`, `selectors.DefaultSelector`,
`time.sleep`, `time.monotonic`, `time.gmtime`, `time.time_ns`, `os.stat` pour
le seul nœud de rendu, et `os.getuid` et `os.getgid` quand la consigne donne
un autre compte. Puis elle exécute le VRAI chemin du script. Elle ne
connaît donc aucun nom interne d'un adaptateur, et passe telle quelle avant et
après une migration.

Pourquoi un interpréteur neuf et pas `runpy` dans le processus du test: le
22 novembre 2026, sur un faux dépôt, une enveloppe qui cherchait le paquet
`moteurs` au mauvais endroit passait par `runpy` depuis la racine et échouait
comme le worker la lance (`ModuleNotFoundError`). `runpy.run_path` garde
`sys.path[0]` sur le dossier courant, un lancement direct y met le dossier du
script. Ici, `sys.path[0]` est remplacé par ce que Python aurait mis pour un
lancement direct, et `test_salles_dore.py` le compare à un vrai lancement.

Une limite de cette façon de faire, et son garde: l'amorce charge `json`,
`subprocess`, `pathlib`... AVANT de poser le dossier du script en tête du chemin.
Un `docker/json.py` casserait la vraie salle, mais pas le script lancé ici, qui
recevrait le `json` déjà chargé. L'amorce refuse donc de lancer un script dont
le dossier masque l'un des modules qu'elle a chargés en plus d'un `python3` nu
(`masquages`, `AmorceMasqueError`).

Le journal est écrit à la sortie dans le fichier que nomme la consigne, hors de
l'arbre que le banc relève.
"""

# ruff: noqa: E402 -- les imports suivent le relevé des modules du démarrage, et
# rien d'autre ne s'exécute entre eux: le coût est un ordre inhabituel, sans effet.
import sys

#: Les modules qu'un `python3 <script>` nu a déjà chargés à la première ligne de
#: son script: l'interpréteur et `site`. L'amorce est elle-même lancée ainsi.
AU_DEMARRAGE = frozenset(sys.modules)

import calendar
import importlib.machinery
import json
import os
import runpy
import selectors

# Chargé AVANT que `principal` remplace `os.stat`: `shutil` décide à son import
# s'il retire un dossier par descripteurs (`_use_fd_functions` exige le vrai
# `os.stat` dans `os.supports_dir_fd`). Chargé après, il se croit sur une
# plateforme qui ne sait pas le faire, et `rmtree(dir_fd=)` refusait dans le banc
# ce que la vraie salle fait (l'élagage des copies, ADR D80, 6 décembre 2026).
import shutil  # noqa: F401 -- seul son import compte, voir au-dessus
import subprocess
import time
from pathlib import Path

#: 22 novembre 2026, 00:00 UTC: l'heure des copies datées de chaque scénario.
HEURE = calendar.timegm((2026, 11, 22, 0, 0, 0))
NOEUD_DE_RENDU = "/dev/dri/renderD128"
#: Le groupe du nœud de rendu, fixé: la CI n'a pas de carte, et la valeur de
#: cette machine ne dit rien de l'adaptateur.
GROUPE_DU_RENDU = 44


class Horloge:
    """Une horloge monotone que seules les attentes font avancer."""

    def __init__(self) -> None:
        self.maintenant = 1000.0
        self.nanos = HEURE * 1_000_000_000

    def dormir(self, secondes: float) -> None:
        self.maintenant += secondes

    def monotone(self) -> float:
        return self.maintenant

    def ns(self) -> int:
        self.nanos += 1
        return self.nanos


def options(arguments: dict) -> dict[str, str]:
    """Les arguments nommés d'un appel, lisibles et sans adresse mémoire."""
    lisibles = {}
    for nom, valeur in sorted(arguments.items()):
        if valeur is subprocess.DEVNULL:
            lisibles[nom] = "DEVNULL"
        elif valeur is subprocess.STDOUT:
            lisibles[nom] = "STDOUT"
        elif valeur is subprocess.PIPE:
            lisibles[nom] = "PIPE"
        elif hasattr(valeur, "name") and hasattr(valeur, "write"):
            lisibles[nom] = f"fichier:{valeur.name}"
        else:
            lisibles[nom] = repr(valeur)
    return lisibles


def monte(argv: list[str], interieur: str) -> Path:
    """Le dossier de l'hôte monté à `interieur` par une commande `docker run`."""
    for position, valeur in enumerate(argv[:-1]):
        if valeur == "-v" and argv[position + 1].endswith(f":{interieur}"):
            return Path(argv[position + 1][: -len(interieur) - 1])
    raise AssertionError(f"aucun montage {interieur} dans {argv}")


#: Ce que RPCS3 0.0.44-20683 écrit pour un paquet installé (`--headless --installpkg`),
#: en tête de son journal puis sur la ligne qui décide (moteurs/rpcs3/adaptateur.py).
INSTALLE_PAR_RPCS3 = (
    "\ufeffRPCS3 v0.0.44-20683-26c0f450 Alpha | master\n"
    "·S 0:00:00.123793 GUI: Successfully installed /paquet/paquet.pkg "
    "(title_id={titre}, title=LittleBigPlanet™ 2, version=01.00).\n"
)


def installer_le_paquet(argv: list[str]) -> int:
    """`rpcs3 --headless --installpkg`, comme au labo du 4 décembre 2026: le dossier du
    titre du content ID (en-tête du paquet, octet 0x30) dans le dev_hdd0/game monté, son
    PARAM.SFO s'il n'y en a pas, le journal dans le dossier de travail, sortie 127. Il
    n'écrit que là où RPCS3 écrit: les deux montages en écriture du conteneur."""
    sources = {
        cible: source
        for source, cible, *_ro in (
            argv[position + 1].split(":") for position, valeur in enumerate(argv) if valeur == "-v"
        )
    }
    entete = Path(sources["/paquet/paquet.pkg"]).read_bytes()[0x30:0x54]
    titre = entete.split(b"\0")[0].decode("ascii")[7:16]
    jeu = Path(sources["/run-data/home/.config/rpcs3/dev_hdd0/game"]) / titre
    jeu.mkdir(parents=True, exist_ok=True)
    if not (jeu / "PARAM.SFO").exists():
        (jeu / "PARAM.SFO").write_bytes(b"PSF\x00 du paquet")
    journal = Path(sources["/run-data"]) / "home/.cache/rpcs3/RPCS3.log"
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text(INSTALLE_PAR_RPCS3.format(titre=titre), encoding="utf-8")
    return 127


class Docker:
    """Ce que Docker répondrait, réglé par la consigne du scénario."""

    def __init__(self, consigne: dict, journal: list) -> None:
        self.consigne = consigne
        self.journal = journal
        self.inspections = 0
        #: Tours de la salle vus par son `docker wait`, et s'il a rendu la main.
        self.attentes = 0
        self.arrete = False

    def run(self, args, **arguments):
        argv = [str(valeur) for valeur in args]
        self.journal.append({"appel": "run", "options": options(arguments), "argv": argv})
        sortie = ""
        code = 0
        if argv[:2] == ["docker", "run"] and "--installpkg" in argv:
            code = installer_le_paquet(argv)
        elif argv[:3] == ["docker", "network", "inspect"]:
            # Comme Docker 29.3 (labo lbp-niveaux, journaux/reseau-inspect.json): une liste
            # d'un objet, ou un échec pour un réseau qu'il ne connaît pas.
            reseau = self.consigne.get("reseaux", {}).get(argv[3])
            if reseau is None:
                code, sortie = 1, "[]\n"
            else:
                sortie = json.dumps([{"Name": argv[3], "Driver": "bridge", **reseau}]) + "\n"
        elif argv[:2] == ["docker", "run"] and argv[argv.index("--name") + 1].endswith("-porteur"):
            # Le porteur du socle (ADR D81): rien à monter, rien à écrire.
            pass
        elif argv[:2] == ["docker", "run"] and "/probe/pads.py" in argv:
            manettes = self.consigne["manettes"]
            if manettes is not None:
                appareils = [f"/dev/input/event{n}" for n in range(manettes)]
                (monte(argv, "/run-data") / "devices.json").write_text(json.dumps(appareils))
        elif argv[:2] == ["docker", "run"]:
            if self.consigne["echec_moteur"]:
                raise subprocess.CalledProcessError(125, argv)
            # Le compositeur du conteneur dit qu'il est prêt (supervise.py).
            (monte(argv, "/run-data") / "display.json").write_text(
                '{"WAYLAND_DISPLAY": "wayland-1"}'
            )
        elif argv[:2] == ["docker", "ps"] and "--filter" in argv:
            # Comme le vrai: seuls les conteneurs dont l'étiquette vaut le filtre, écrits
            # par leur nom ou par une étiquette (vide s'ils ne la portent pas).
            cle, valeur = argv[argv.index("--filter") + 1].removeprefix("label=").split("=", 1)
            forme = argv[argv.index("--format") + 1]
            if forme == "{{.Names}}":
                ecrire = None
            elif forme.startswith('{{.Label "') and forme.endswith('"}}'):
                ecrire = forme.removeprefix('{{.Label "').removesuffix('"}}')
            else:
                raise AssertionError(f"forme de docker ps inconnue: {forme}")
            sortie = "".join(
                f"{nom if ecrire is None else etiquettes.get(ecrire, '')}\n"
                for nom, etiquettes in self.etiquettes()
                if etiquettes.get(cle) == valeur
            )
        elif argv[:2] == ["docker", "ps"]:
            # Sans filtre: chaque conteneur qui tourne, ceux des autres salles compris.
            sortie = "".join(f"{nom}\n" for nom, _salle in self.conteneurs())
        elif argv[:3] == ["docker", "inspect", "--format"]:
            # Le nom, les étiquettes et les montages de chaque conteneur demandé: un
            # écrivain monte le dev_hdd0/game d'un partage en écriture.
            montages = {nom: source for nom, _salle, source in self.consigne["ecrivains"]}
            sortie = "".join(
                f"/{nom}\t{json.dumps({'nel3ab.room-root': salle})}\t"
                + json.dumps(
                    [{"Source": montages[nom], "Destination": "/x", "RW": True}]
                    if nom in montages
                    else []
                )
                + "\n"
                for nom, salle in self.conteneurs()
                if nom in argv[4:]
            )
        elif argv[:4] == ["docker", "inspect", "-f", "{{.State.Running}}"]:
            self.inspections += 1
            sortie = "false\n" if self.arrete else "true\n"
        elif argv[:4] == ["docker", "inspect", "-f", "{{json .State}}"]:
            code = self.consigne["code_moteur"]
            sortie = (
                '{"Status":"exited","ExitCode":0}\n'
                if code == 0
                else json.dumps(
                    {
                        "Status": "exited",
                        "ExitCode": code,
                        "StartedAt": "2026-11-30T00:45:06.105126512Z",
                    }
                )
                + "\n"
            )
        elif argv[:2] == ["docker", "logs"]:
            flux = arguments.get("stdout")
            if hasattr(flux, "write"):
                flux.write(f"journal de {argv[-1]}\n")
        texte = arguments.get("text") or arguments.get("universal_newlines")
        return subprocess.CompletedProcess(argv, code, sortie if texte else sortie.encode(), "")

    def conteneurs(self) -> list[tuple[str, str]]:
        """(nom, salle de son étiquette) de chaque conteneur que Docker connaît au départ:
        les orphelins d'une salle, puis les moteurs qui écrivent un partage, puis les
        porteurs laissés par une salle LittleBigPlanet en ligne."""
        return [(nom, etiquettes["nel3ab.room-root"]) for nom, etiquettes in self.etiquettes()]

    def etiquettes(self) -> list[tuple[str, dict[str, str]]]:
        """(nom, étiquettes) des mêmes conteneurs: celle de la salle, et celle du compte
        (`nel3ab.lbp.compte`) d'un porteur."""
        return [
            *((nom, {"nel3ab.room-root": salle}) for nom, salle in self.consigne["orphelins"]),
            *(
                (nom, {"nel3ab.room-root": salle})
                for nom, salle, _source in self.consigne["ecrivains"]
            ),
            *(
                (nom, {"nel3ab.room-root": salle, "nel3ab.lbp.compte": compte})
                for nom, salle, compte in self.consigne["porteurs"]
            ),
        ]

    def popen(self, args, **arguments):
        argv = [str(valeur) for valeur in args]
        self.journal.append({"appel": "Popen", "options": options(arguments), "argv": argv})
        if argv[:2] == ["/usr/bin/docker", "wait"]:
            return Attente(self)
        return Capture(self.consigne["capture_meurt"])


class Attente:
    """Le `docker wait` de la salle: il rend la main quand le moteur s'arrête.

    `arret_apres` compte les tours de la salle où le moteur tourne encore; au
    suivant, le moteur s'arrête et `docker inspect` le dit.
    """

    def __init__(self, docker: Docker) -> None:
        self.docker = docker

    def poll(self):
        arret = self.docker.consigne["arret_apres"]
        self.docker.attentes += 1
        if arret is not None and self.docker.attentes > arret:
            self.docker.arrete = True
            return 0
        return None

    def kill(self):
        return None

    def wait(self, timeout=None):
        return 0


class Capture:
    """La capture lancée par `docker exec`: vivante, ou morte dès son départ."""

    def __init__(self, meurt: bool) -> None:
        self.meurt = meurt

    def poll(self):
        return 1 if self.meurt else None

    def wait(self, timeout=None):
        return 0


#: Les passages tolérés après la fermeture de stdin. Une salle qui l'écoute
#: revient au premier; la fausse horloge rend cette borne instantanée.
APRES_LA_FERMETURE = 1000


class SalleSourdeError(BaseException):
    """La salle n'a pas lu la fermeture de stdin. Le worker l'arrête ainsi, puis
    l'attend sans délai (external.rs): elle ne s'arrêterait jamais, et la copie
    de fin de partie n'aurait pas lieu. `BaseException`: aucun `except Exception`
    d'un script ne doit pouvoir l'avaler."""


class AmorceMasqueError(RuntimeError):
    """Le dossier du script masque un module que l'amorce a déjà chargé."""


def descripteur(objet) -> int:
    return objet if isinstance(objet, int) else objet.fileno()


def selecteur(consigne: dict, horloge: Horloge):
    """`selectors.DefaultSelector`: stdin reste muet `tours` fois, puis le worker le ferme.

    La fermeture ne se voit que si la salle a inscrit stdin en lecture, comme
    avec un vrai sélecteur. Le 22 novembre 2026, un faux qui la rendait toujours
    laissait passer une salle qui n'écoutait plus stdin.
    """

    class Selecteur:
        def __init__(self) -> None:
            self.vus = 0
            self.inscrits: list[tuple[int, int]] = []

        def register(self, fileobj, events, data=None) -> None:
            self.inscrits.append((descripteur(fileobj), events))

        def select(self, timeout=None):
            self.vus += 1
            if self.vus > consigne["tours"]:
                ecoute = any(
                    fd == sys.stdin.fileno() and events & selectors.EVENT_READ
                    for fd, events in self.inscrits
                )
                if ecoute:
                    return [("stdin", selectors.EVENT_READ)]
                if self.vus > consigne["tours"] + APRES_LA_FERMETURE:
                    raise SalleSourdeError("le worker a fermé stdin, la salle ne l'a pas lu")
            horloge.dormir(timeout or 0)
            return []

        def close(self) -> None:
            return None

    return Selecteur


def masquages(dossier: Path) -> list[str]:
    """Chaque fichier de `dossier` qui masquerait un module que l'amorce a chargé en
    plus d'un `python3` nu. Un module de l'interpréteur ou figé ne se masque pas, ni
    par un dossier sans `__init__.py` (le module ordinaire passe avant lui)."""
    noms = {nom.partition(".")[0] for nom in set(sys.modules) - AU_DEMARRAGE}
    trouves = []
    for nom in sorted(noms):
        if importlib.machinery.BuiltinImporter.find_spec(nom) is not None:
            continue
        if importlib.machinery.FrozenImporter.find_spec(nom) is not None:
            continue
        spec = importlib.machinery.PathFinder.find_spec(nom, [str(dossier)])
        if spec is not None and spec.origin is not None:
            trouves.append(f"{spec.origin} masquerait {nom}")
    return trouves


def principal() -> int:
    chemin_consigne, script, *arguments = sys.argv[1:]
    consigne = json.loads(Path(chemin_consigne).read_text())
    journal: list = []
    horloge = Horloge()
    docker = Docker(consigne, journal)
    vrai_stat = os.stat
    vrai_gmtime = time.gmtime

    def faux_stat(chemin, *args, **kwargs):
        if os.fspath(chemin) == NOEUD_DE_RENDU:
            return os.stat_result((0o20660, 0, 0, 1, 0, GROUPE_DU_RENDU, 0, 0, 0, 0))
        return vrai_stat(chemin, *args, **kwargs)

    os.umask(0o022)
    if consigne["identite"] is not None:
        # Un autre compte que celui de la machine, comme le runner de la CI: le
        # banc vérifie que le doré n'en dépend pas.
        uid, gid = consigne["identite"]
        os.getuid = lambda: uid
        os.getgid = lambda: gid
    subprocess.run = docker.run
    subprocess.Popen = docker.popen
    selectors.DefaultSelector = selecteur(consigne, horloge)
    time.sleep = horloge.dormir
    time.monotonic = horloge.monotone
    time.time_ns = horloge.ns
    time.gmtime = lambda secondes=None: vrai_gmtime(HEURE if secondes is None else secondes)
    os.stat = faux_stat
    # Ce que Python aurait posé pour `python3 <script>`: le dossier réel du script
    # en tête, et le script en argv[0].
    sys.path[0] = os.path.dirname(os.path.realpath(script))
    sys.argv = [script, *arguments]
    erreur = None
    refusee = None
    code = 0
    masques = masquages(Path(sys.path[0]))
    try:
        if masques:
            raise AmorceMasqueError(
                f"{', '.join(masques)}, que l'amorce a déjà chargé: le banc ne verrait pas "
                "ce que le worker verrait"
            )
        runpy.run_path(script, run_name="__main__")
    except SystemExit as sortie:
        code = sortie.code if isinstance(sortie.code, int) else 1
    except BaseException as exception:
        # Toute fin, import manqué compris: le worker la verrait aussi.
        erreur = f"{type(exception).__name__}: {exception}"
        code = 1
        if isinstance(exception, subprocess.CalledProcessError) and isinstance(
            exception.cmd, list | tuple
        ):
            # Son message cite la commande entière: le banc la normalise argument
            # par argument, comme les autres (compte et chemins). Une commande
            # en texte reste telle quelle, et le contrôle de fuites la verrait.
            refusee = [str(valeur) for valeur in exception.cmd]
    Path(consigne["journal"]).write_text(
        json.dumps({"commandes": journal, "erreur": erreur, "commande_refusee": refusee})
    )
    return code


if __name__ == "__main__":
    sys.exit(principal())
