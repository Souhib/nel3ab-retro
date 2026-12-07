"""Ce que les essais des adaptateurs partagent: un lancement sans commande, les montages.

Un module d'ESSAI: aucune salle ne le charge (moteurs/socle/test_regles.py,
liste ESSAIS). Il reprend les aides de `moteurs/xenia/test_adaptateur.py` pour
les trois moteurs PlayStation, sans changer celles de Xenia.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

from moteurs.socle import salle
from moteurs.socle.lancement import DEPOT, EngineLaunch

#: Les points de montage que `serve` pose dans chaque conteneur de moteur.
MONTAGES_DU_SOCLE = ("/emulator", "/run-data", "/probe", "/pads", "/game")


def fichiers(racine: Path) -> set[Path]:
    return {chemin for chemin in racine.rglob("*") if chemin.is_file()}


def montages(plan: EngineLaunch) -> list[tuple[str, str]]:
    """Chaque `-v source:cible[:ro]` du plan, en (source, cible)."""
    trouves = []
    for position, valeur in enumerate(plan.mounts):
        if valeur == "-v":
            source, cible, *_options = plan.mounts[position + 1].split(":")
            trouves.append((source, cible))
    return trouves


def chemins_hors_montages(plan: EngineLaunch) -> list[str]:
    """Chaque chemin absolu de la commande qui ne tombe sous aucun montage du conteneur."""
    points = [*MONTAGES_DU_SOCLE, *(cible for _source, cible in montages(plan))]
    trouves = []
    for argument in plan.command:
        # `--storage_root=/run-data/xenia` porte son chemin après le signe égal;
        # `--no-gui` ou `--input-config` n'en portent aucun.
        valeur = (
            argument.split("=", 1)[1] if argument.startswith("--") and "=" in argument else argument
        )
        if valeur.startswith("/") and not any(
            valeur == point or valeur.startswith(point + "/") for point in points
        ):
            trouves.append(argument)
    return trouves


def variables(plan: EngineLaunch) -> dict[str, str]:
    """Les variables `-e NOM=valeur` du plan; une variable posée deux fois est une faute."""
    trouvees: dict[str, str] = {}
    for position, valeur in enumerate(plan.environment):
        if valeur == "-e":
            nom, _, contenu = plan.environment[position + 1].partition("=")
            if nom in trouvees:
                raise AssertionError(f"{nom} posée deux fois")
            trouvees[nom] = contenu
    return trouvees


def lancer_sans_commande(
    code: str, variable: str, racine: Path, config: dict, rom: str, titre: str
) -> tuple[str | None, list, list, list]:
    """`principal` jusqu'à `serve`, `serve` remplacé: l'erreur, les commandes lancées,
    les appels à `serve` et les copies faites. Un refus doit n'avoir aucun des trois."""
    chemin = racine / "config.json"
    chemin.write_text(json.dumps(config))
    appels, servis = [], []
    with (
        patch.object(subprocess, "run", lambda *a, **k: appels.append(a)),
        patch.object(subprocess, "Popen", lambda *a, **k: appels.append(a)),
        patch.object(salle, "serve", lambda *a: servis.append(a)),
    ):
        try:
            salle.principal(
                code,
                [str(racine / rom), titre, "neuve", str(racine / "runtime")],
                {variable: str(chemin)},
            )
            erreur = None
        except (ValueError, KeyError) as refus:
            erreur = f"{type(refus).__name__}: {refus}"
    copies = list(Path(config["state"]).rglob("backups")) if "state" in config else []
    return erreur, appels, servis, copies


def charges_avant_serve(
    code: str, variable: str, racine: Path, config: dict, rom: str, titre: str
) -> subprocess.CompletedProcess[str]:
    """Dans un `/usr/bin/python3 -I -S` neuf: les modules `moteurs.*` chargés quand
    `serve` commence. Une salle lit tout son code au démarrage (règle des imports)."""
    chemin = racine / "config.json"
    chemin.write_text(json.dumps(config))
    texte = (
        "import json, sys\n"
        "sys.path.append(sys.argv[1])\n"
        "from moteurs.socle import salle\n"
        "vus = []\n"
        "salle.serve = lambda *a: vus.append(sorted(m for m in sys.modules"
        " if m.split('.')[0] == 'moteurs'))\n"
        "salle.principal(sys.argv[2], [sys.argv[3], sys.argv[4], 'neuve', sys.argv[5]],"
        " {sys.argv[6]: sys.argv[7]})\n"
        "print(json.dumps(vus))\n"
    )
    return subprocess.run(  # noqa: S603 -- l'interpréteur système, un texte écrit ici
        [
            "/usr/bin/python3",
            "-I",
            "-S",
            "-B",
            "-c",
            texte,
            str(DEPOT),
            code,
            str(racine / rom),
            titre,
            str(racine / "runtime"),
            variable,
            str(chemin),
        ],
        capture_output=True,
        text=True,
        check=False,
    )


#: Le `docker network inspect` de Docker 29.3 pour le réseau du labo lbp-niveaux/serveur
#: (journaux/reseau-inspect.json, 6 décembre 2026), réduit aux champs que le socle lit et
#: à ceux qui les entourent: une liste d'un objet.
def reseau_inspecte(nom: str, interne: bool = True, passerelle: str | None = "isolated") -> dict:
    options = {"com.docker.network.bridge.name": "br-essai"}
    if passerelle is not None:
        options["com.docker.network.bridge.gateway_mode_ipv4"] = passerelle
    return {
        "Name": nom,
        "Id": "0123456789ab" * 5 + "0123",
        "Driver": "bridge",
        "EnableIPv4": True,
        "EnableIPv6": False,
        "Internal": interne,
        "Attachable": False,
        "Ingress": False,
        "Options": options,
        "Labels": {},
    }


class Conteneur:
    """Ce que Docker sait d'un conteneur: étiquettes, réseau, droits, montages, état."""

    def __init__(self, argv: list[str]) -> None:
        self.argv = argv
        self.nom = argv[argv.index("--name") + 1]
        self.etiquettes = dict(
            argv[n + 1].split("=", 1) for n, valeur in enumerate(argv) if valeur == "--label"
        )
        self.reseau = argv[argv.index("--network") + 1] if "--network" in argv else "default"
        self.droits = {v.split("=", 1)[1] for v in argv if v.startswith("--cap-add=")}
        self.montages = {
            argv[n + 1].split(":")[1]: argv[n + 1].split(":")[0]
            for n, valeur in enumerate(argv)
            if valeur == "-v"
        }
        self.en_marche = True
        self.routes: list[str] = []


class Dockerd:
    """Un dockerd réduit à ce que `serve` et `room_held` lui demandent, aussi strict que le
    vrai sur ce qui compte ici (Docker 29.3):

    - `docker run` refuse un nom pris (125); `--network container:<nom>` exige ce
      conteneur EN MARCHE (125: « cannot join network of a non running container »);
      un réseau nommé doit exister (125); l'assistant des manettes écrit devices.json;
    - `docker exec` exige un conteneur en marche (1); `ip route add` exige NET_ADMIN et
      un réseau, et refuse une route déjà là (2); `python3` n'existe pas dans le porteur
      (126), comme dans busybox;
    - `docker ps --all --filter label=K=V` ne liste que cette étiquette; `docker stop` et
      `docker rm` d'un conteneur absent sortent sur 1, `rm` d'un conteneur en marche aussi;
    - `docker network inspect` d'un réseau absent sort sur 1.

    `check=True` lève, comme `subprocess.run`. `echecs` force la sortie d'une commande:
    (« run », nom) ou (« exec », nom) ou (« stop », nom) → code.
    """

    def __init__(self, reseaux: dict[str, dict] | None = None) -> None:
        self.reseaux = dict(reseaux or {})
        self.conteneurs: dict[str, Conteneur] = {}
        self.appels: list[list[str]] = []
        self.echecs: dict[tuple[str, str], int] = {}

    def ajouter(self, argv: list[str], en_marche: bool = True) -> Conteneur:
        """Un conteneur que Docker connaît déjà: celui d'un adaptateur tué, par exemple."""
        conteneur = Conteneur(argv)
        conteneur.en_marche = en_marche
        self.conteneurs[conteneur.nom] = conteneur
        return conteneur

    def commandes(self, verbe: str) -> list[list[str]]:
        return [argv for argv in self.appels if argv[1:2] == [verbe]]

    def run(self, args, check=False, capture_output=False, text=False, **options):
        argv = [str(valeur) for valeur in args]
        self.appels.append(argv)
        code, sortie, erreur = self.repondre(argv, options.get("stdout"))
        if check and code != 0:
            raise subprocess.CalledProcessError(code, argv, sortie, erreur)
        if not text:
            sortie, erreur = sortie.encode(), erreur.encode()
        return subprocess.CompletedProcess(argv, code, sortie, erreur)

    def repondre(self, argv: list[str], flux) -> tuple[int, str, str]:
        if argv[0] not in ("docker", "/usr/bin/docker"):
            raise AssertionError(f"commande inattendue: {argv}")
        verbe, *reste = argv[1:]
        if verbe == "network" and reste[0] == "inspect":
            nom = reste[1]
            if nom not in self.reseaux:
                return 1, "[]\n", f"Error response from daemon: network {nom} not found\n"
            return 0, json.dumps([self.reseaux[nom]]) + "\n", ""
        if verbe == "run":
            return self.lancer(argv)
        nom = reste[-1] if verbe in ("stop", "rm", "logs", "inspect") else None
        if verbe == "exec":
            return self.executer(reste[0], reste[1:])
        if verbe == "ps":
            filtre = reste[reste.index("--filter") + 1] if "--filter" in reste else None
            noms = []
            for conteneur in self.conteneurs.values():
                if not (conteneur.en_marche or "--all" in reste):
                    continue
                if filtre is not None:
                    cle, valeur = filtre.removeprefix("label=").split("=", 1)
                    if conteneur.etiquettes.get(cle) != valeur:
                        continue
                noms.append(conteneur.nom)
            return 0, "".join(f"{n}\n" for n in noms), ""
        if nom not in self.conteneurs:
            return 1, "", f"Error response from daemon: No such container: {nom}\n"
        conteneur = self.conteneurs[nom]
        if (forcee := self.echecs.get((verbe, nom))) is not None:
            return forcee, "", f"Error response from daemon: {verbe} {nom} refusé\n"
        if verbe == "stop":
            conteneur.en_marche = False
            return 0, f"{nom}\n", ""
        if verbe == "rm":
            if conteneur.en_marche:
                return 1, "", f"Error response from daemon: {nom} is running\n"
            del self.conteneurs[nom]
            return 0, f"{nom}\n", ""
        if verbe == "logs":
            if hasattr(flux, "write"):
                flux.write(f"journal de {nom}\n")
            return 0, "", ""
        if reste[:2] == ["-f", "{{json .State}}"]:
            return 0, '{"Status":"exited","ExitCode":0}', ""
        if reste[:2] == ["-f", "{{.State.Running}}"]:
            return 0, "true\n" if conteneur.en_marche else "false\n", ""
        raise AssertionError(f"commande inattendue: {argv}")

    def lancer(self, argv: list[str]) -> tuple[int, str, str]:
        conteneur = Conteneur(argv)
        if conteneur.nom in self.conteneurs:
            return 125, "", f"docker: Error response from daemon: Conflict. {conteneur.nom}\n"
        if conteneur.reseau.startswith("container:"):
            hote = self.conteneurs.get(conteneur.reseau.removeprefix("container:"))
            if hote is None or not hote.en_marche:
                return (
                    125,
                    "",
                    "docker: Error response from daemon: cannot join network of a non running "
                    "container\n",
                )
        elif conteneur.reseau not in ("none", "default") and conteneur.reseau not in self.reseaux:
            return (
                125,
                "",
                f"docker: Error response from daemon: network {conteneur.reseau} not found\n",
            )
        if (forcee := self.echecs.get(("run", conteneur.nom))) is not None:
            # Créé, puis le départ échoue: Docker garde le conteneur, arrêté.
            conteneur.en_marche = False
            self.conteneurs[conteneur.nom] = conteneur
            return forcee, "", "docker: Error response from daemon: failed to start\n"
        self.conteneurs[conteneur.nom] = conteneur
        if "/probe/pads.py" in argv:
            dossier = Path(conteneur.montages["/run-data"])
            (dossier / "devices.json").write_text(
                json.dumps([f"/dev/input/event{n}" for n in range(4)])
            )
        return 0, "0123456789abcdef\n", ""

    def executer(self, nom: str, commande: list[str]) -> tuple[int, str, str]:
        conteneur = self.conteneurs.get(nom)
        if conteneur is None:
            return 1, "", f"Error response from daemon: No such container: {nom}\n"
        if not conteneur.en_marche:
            return 1, "", f"Error response from daemon: container {nom} is not running\n"
        if (forcee := self.echecs.get(("exec", nom))) is not None:
            return forcee, "", "RTNETLINK answers: Operation not permitted\n"
        if commande[:3] == ["ip", "route", "add"]:
            if "NET_ADMIN" not in conteneur.droits or conteneur.reseau in ("none", "default"):
                return 2, "", "RTNETLINK answers: Operation not permitted\n"
            if commande[3] in conteneur.routes:
                return 2, "", "RTNETLINK answers: File exists\n"
            conteneur.routes.append(commande[3])
            return 0, "", ""
        if commande[0] == "python3" and nom.endswith("-porteur"):
            return 126, "", 'OCI runtime exec failed: exec: "python3": executable file not found\n'
        return 0, "", ""

    def popen(self, args, **_options):
        argv = [str(valeur) for valeur in args]
        self.appels.append(argv)
        return Attente()


class Attente:
    """Le `docker wait` de la salle, ou une capture: il tourne jusqu'à ce qu'on l'arrête."""

    def poll(self):
        return None

    def kill(self):
        return None

    def wait(self, timeout=None):
        return 0
