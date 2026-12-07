"""Les doubles des essais LittleBigPlanet: un faux `docker` et un faux `ip`, stricts comme eux.

En processus, `FauxDocker` se passe là où `services` et `preparer` prennent `executer`. Comme
programme, `python3 -I -B essai_docker.py docker ...` (ou `ip ...`) lit et réécrit son état dans le
fichier que nomme `NEL3AB_LBP_FAUX_ETAT`: ce sont les commandes `docker` et `ip` que les essais
posent en tête du PATH quand ils lancent les vrais modules par `python3 -m`, comme l'unité.

Ce que le faux joue, d'après Docker 29.3.0 au labo du 6 décembre 2026 (`serveur/journaux/
reseau-inspect.json`) et ses messages: `version`, `ps`, `network ls|inspect|create|rm`, `run`,
`exec` (pg_isready, pg_dump), `logs`, `stop`, `restart`, `rm`, `image inspect` (identifiant,
étiquettes); `ip -json -4
route show table all` au format lu sur cette machine. La ligne de commande de Refresh (un
`run --rm` étiqueté `cli`) ne réussit que si un PostgreSQL qui tourne a l'adresse de `db.json`
sur un réseau qu'elle rejoint, comme le vrai, qui sinon finit sur une exception (139).

Plus strict que le vrai sur trois points, chacun un défaut qu'il doit faire voir: un `run`
sans `--pull=never` (le vrai tirerait l'image d'Internet), un volume dont le dossier de l'hôte
manque (le vrai le créerait, au nom de root), et toute option ou commande qu'il ne connaît pas
(64, « appel inattendu »).

Ce que ces doubles ne prouvent pas: que le vrai Docker accepte ces commandes, que les images
démarrent avec ces options, ni que les services se parlent. C'est le labo final.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import subprocess
import sys
from pathlib import Path

INATTENDU = 64
MODULE_COMPTES = "moteurs.rpcs3.lbp.comptes"
#: Les valeurs d'option que le faux connaît; une autre est un appel inattendu.
OPTIONS_RUN = {
    "--name",
    "--label",
    "--pull",
    "--restart",
    "--cap-drop",
    "--security-opt",
    "--user",
    "--pids-limit",
    "--memory",
    "--log-driver",
    "--log-opt",
    "--network",
    "--ip",
    "--env",
    "--volume",
    "--workdir",
    "--entrypoint",
}
DRAPEAUX_RUN = {"--detach", "--rm", "--init"}


def etat_neuf() -> dict:
    return {
        "dockerd": True,
        "images": [],
        #: Les étiquettes de chaque image présente, par sa référence (`image inspect`).
        "etiquettes": {},
        "reseaux": {},
        "conteneurs": {},
        "routes": [
            {"dst": "default", "gateway": "192.168.1.1", "dev": "eno1", "protocol": "dhcp"},
            {"dst": "192.168.1.0/24", "dev": "eno1", "protocol": "kernel", "scope": "link"},
            {"type": "local", "dst": "127.0.0.1", "table": "local", "dev": "lo"},
        ],
        "pret_postgres_apres": 2,
        "pg_isready": 0,
        "sonde_code": 0,
        "certificat_code": 0,
        "copie": "ok",
        "meurt": [],
        "echec_run": [],
        #: Un `docker run --detach` dont le client dépasse son délai (124, comme `executer`)
        #: pendant que dockerd finit de créer et de lancer le conteneur.
        "delai_run": [],
        "journal_illisible": [],
        "comptes_code": 0,
        "appels": [],
    }


def inspecte(nom: str, sous_reseau: str, plage: str | None, internal: bool, options: dict) -> dict:
    """Comme `docker network inspect` de Docker 29.3.0 (labo serveur, `reseau-inspect.json`)."""
    config = {"Subnet": sous_reseau}
    if plage is not None:
        config["IPRange"] = plage
    return {
        "Name": nom,
        "Id": hashlib.sha256(nom.encode()).hexdigest(),
        "Created": "2026-12-06T07:39:32.366341683Z",
        "Scope": "local",
        "Driver": "bridge",
        "EnableIPv4": True,
        "EnableIPv6": False,
        "IPAM": {"Driver": "default", "Options": {}, "Config": [config]},
        "Internal": internal,
        "Attachable": False,
        "Ingress": False,
        "ConfigFrom": {"Network": ""},
        "ConfigOnly": False,
        "Options": dict(options),
        "Labels": {},
        "Containers": {},
        "Status": {"IPAM": {"Subnets": {sous_reseau: {"IPsInUse": 2, "DynamicIPsAvailable": 254}}}},
    }


def valeurs(argv: list[str]) -> tuple[dict[str, list[str]], set[str], list[str]]:
    """Les options `--x=y` et les drapeaux d'un `run`, jusqu'à l'image; puis le reste."""
    options: dict[str, list[str]] = {}
    drapeaux: set[str] = set()
    for position, mot in enumerate(argv):
        if not mot.startswith("-"):
            return options, drapeaux, argv[position:]
        cle, egal, valeur = mot.partition("=")
        if egal and cle in OPTIONS_RUN:
            options.setdefault(cle, []).append(valeur)
        elif not egal and mot in DRAPEAUX_RUN:
            drapeaux.add(mot)
        else:
            raise ValueError(f"option inattendue: {mot}")
    return options, drapeaux, []


class FauxDocker:
    def __init__(self, etat: dict | None = None):
        self.etat = etat if etat is not None else etat_neuf()
        #: Les appels en processus: argv et options (herite, dossier).
        self.appels: list[list[str]] = []
        self.options: list[dict] = []

    # --- en processus ---

    def __call__(
        self,
        argv: list[str],
        delai: float | None = None,
        *,
        vers=None,
        melange: bool = False,
        herite: bool = False,
        dossier: Path | None = None,
    ) -> subprocess.CompletedProcess:
        argv = [str(mot) for mot in argv]
        self.appels.append(argv)
        self.options.append({"delai": delai, "herite": herite, "dossier": dossier})
        if argv[1:4] == ["-B", "-m", MODULE_COMPTES]:
            code = (
                self.etat["comptes_code"] if herite and argv[4:] == ["synchroniser"] else INATTENDU
            )
            return subprocess.CompletedProcess(argv, code, "", "")
        if herite:
            return subprocess.CompletedProcess(argv, INATTENDU, "", "faux: hérite inattendu")
        code, sortie, erreur = self.traiter(argv)
        if vers is not None:
            vers.write(sortie)
            if melange:
                vers.write(erreur.encode())
            vers.flush()
            return subprocess.CompletedProcess(argv, code, None, None if melange else erreur)
        return subprocess.CompletedProcess(argv, code, sortie.decode(), erreur)

    def lances(self) -> list[list[str]]:
        """Les `docker run` reçus, dans l'ordre."""
        return [a for a in self.appels if a[:2] == ["docker", "run"]]

    # --- le comportement ---

    def traiter(self, argv: list[str]) -> tuple[int, bytes, str]:
        self.etat["appels"].append(argv)
        try:
            if argv[:1] == ["ip"]:
                return self.ip(argv[1:])
            if argv[:1] != ["docker"]:
                raise ValueError("programme inattendu")
            if not self.etat["dockerd"]:
                return (
                    1,
                    b"",
                    (
                        "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. "
                        "Is the docker daemon running?\n"
                    ),
                )
            return self.docker(argv[1:])
        except ValueError as erreur:
            return INATTENDU, b"", f"faux docker: appel inattendu ({erreur}): {argv}\n"

    def ip(self, argv: list[str]) -> tuple[int, bytes, str]:
        if argv != ["-json", "-4", "route", "show", "table", "all"]:
            raise ValueError("ip")
        return 0, json.dumps(self.etat["routes"]).encode(), ""

    def docker(self, argv: list[str]) -> tuple[int, bytes, str]:
        if argv == ["version", "--format", "{{.Server.Version}}"]:
            return 0, b"29.3.0\n", ""
        if (
            len(argv) == 6
            and argv[:3] == ["ps", "--all", "--filter"]
            and argv[3].startswith("label=nel3ab.lbp=")
            and argv[4:] == ["--format", "{{.Names}}\t{{.State}}"]
        ):
            role = argv[3].removeprefix("label=nel3ab.lbp=")
            lignes = [
                f"{nom}\t{c['etat']}\n"
                for nom, c in self.etat["conteneurs"].items()
                if c["etiquettes"].get("nel3ab.lbp") == role
            ]
            return 0, "".join(lignes).encode(), ""
        if (
            len(argv) == 5
            and argv[:2] == ["ps", "--filter"]
            and argv[2].startswith("label=")
            and argv[3] == "--format"
            and argv[4].startswith('{{.Label "')
            and argv[4].endswith('"}}')
        ):
            # Sans `--all`: les conteneurs en marche (en pause compris), une étiquette par
            # ligne, vide pour un conteneur qui ne la porte pas, comme le vrai.
            cle, valeur = argv[2].removeprefix("label=").split("=", 1)
            etiquette = argv[4].removeprefix('{{.Label "').removesuffix('"}}')
            lignes = [
                f"{c['etiquettes'].get(etiquette, '')}\n"
                for c in self.etat["conteneurs"].values()
                if c["etat"] in ("running", "paused") and c["etiquettes"].get(cle) == valeur
            ]
            return 0, "".join(lignes).encode(), ""
        if argv[:1] == ["network"]:
            return self.reseau(argv[1:])
        if argv[:1] == ["run"]:
            return self.run(argv[1:])
        if argv[:1] == ["exec"] and len(argv) >= 3:
            return self.exec(argv[1], argv[2:])
        if argv[:1] == ["logs"] and len(argv) == 2:
            conteneur = self.etat["conteneurs"].get(argv[1])
            if conteneur is None:
                return 1, b"", f"Error response from daemon: No such container: {argv[1]}\n"
            if argv[1] in self.etat["journal_illisible"]:
                return 1, b"", "Error response from daemon: faux journal illisible\n"
            return 0, conteneur["journal"].encode(), ""
        if argv[:1] == ["stop"] and len(argv) == 3 and argv[1].startswith("--timeout="):
            conteneur = self.etat["conteneurs"].get(argv[2])
            if conteneur is None:
                return 1, b"", f"Error response from daemon: No such container: {argv[2]}\n"
            conteneur["etat"] = "exited"
            conteneur["journal"] += "arrêté\n"
            return 0, f"{argv[2]}\n".encode(), ""
        if argv[:1] == ["restart"] and len(argv) == 3 and argv[1].startswith("--timeout="):
            conteneur = self.etat["conteneurs"].get(argv[2])
            if conteneur is None:
                return 1, b"", f"Error response from daemon: No such container: {argv[2]}\n"
            conteneur["etat"] = "running"
            conteneur["journal"] += "redémarré\n"
            self.etat.setdefault("redemarrages", []).append(argv[2])
            return 0, f"{argv[2]}\n".encode(), ""
        if argv[:1] == ["rm"] and len(argv) == 2:
            conteneur = self.etat["conteneurs"].get(argv[1])
            if conteneur is None:
                return 1, b"", f"Error response from daemon: No such container: {argv[1]}\n"
            if conteneur["etat"] == "running":
                return (
                    1,
                    b"",
                    (
                        "Error response from daemon: cannot remove container "
                        f'"/{argv[1]}": container is running: stop the container before removing '
                        "or force remove\n"
                    ),
                )
            del self.etat["conteneurs"][argv[1]]
            return 0, f"{argv[1]}\n".encode(), ""
        if argv[:3] == ["image", "inspect", "--format"] and len(argv) == 5 and argv[3] == "{{.Id}}":
            if argv[4] in self.etat["images"]:
                return 0, f"sha256:{argv[4].rpartition(':')[2]}\n".encode(), ""
            return 1, b"[]\n", f"Error response from daemon: No such image: {argv[4]}\n"
        # Les étiquettes d'une image (notre Refresh, ADR D84): `null` si elle n'en a aucune,
        # comme le vrai.
        if (
            argv[:3] == ["image", "inspect", "--format"]
            and len(argv) == 5
            and argv[3] == "{{json .Config.Labels}}"
        ):
            if argv[4] in self.etat["images"]:
                etiquettes = self.etat.get("etiquettes", {}).get(argv[4])
                return 0, f"{json.dumps(etiquettes)}\n".encode(), ""
            return 1, b"[]\n", f"Error response from daemon: No such image: {argv[4]}\n"
        raise ValueError("docker")

    def reseau(self, argv: list[str]) -> tuple[int, bytes, str]:
        reseaux = self.etat["reseaux"]
        if argv == ["ls", "--format", "{{.Name}}"]:
            return 0, "".join(f"{n}\n" for n in ("bridge", "host", "none", *reseaux)).encode(), ""
        if argv[:1] == ["inspect"] and len(argv) == 2:
            if argv[1] not in reseaux:
                return 1, b"[]\n", f"Error response from daemon: network {argv[1]} not found\n"
            # Comme le vrai: chaque conteneur en marche attaché, par son identifiant, avec
            # son nom et son adresse.
            attaches = {
                hashlib.sha256(nom.encode()).hexdigest(): {
                    "Name": nom,
                    "EndpointID": hashlib.sha256(f"{nom}/{argv[1]}".encode()).hexdigest(),
                    "IPv4Address": f"{c['adresses'][argv[1]]}/24",
                    "IPv6Address": "",
                }
                for nom, c in self.etat["conteneurs"].items()
                if c["etat"] == "running" and argv[1] in c["adresses"]
            }
            lu = {**reseaux[argv[1]], "Containers": attaches}
            return 0, json.dumps([lu], indent=4).encode(), ""
        if argv[:1] == ["create"]:
            *options, nom = argv[1:]
            internal, sous_reseau, plage, opts = False, None, None, {}
            for mot in options:
                cle, _, valeur = mot.partition("=")
                if mot == "--internal":
                    internal = True
                elif cle == "--driver" and valeur == "bridge":
                    pass
                elif cle == "--subnet":
                    sous_reseau = valeur
                elif cle == "--ip-range":
                    plage = valeur
                elif cle == "--opt":
                    k, _, v = valeur.partition("=")
                    opts[k] = v
                else:
                    raise ValueError(f"network create {mot}")
            if nom in reseaux:
                return (
                    1,
                    b"",
                    f"Error response from daemon: network with name {nom} already exists\n",
                )
            for autre in reseaux.values():
                if ipaddress.ip_network(autre["IPAM"]["Config"][0]["Subnet"]).overlaps(
                    ipaddress.ip_network(sous_reseau)
                ):
                    return (
                        1,
                        b"",
                        (
                            "Error response from daemon: invalid pool request: "
                            "Pool overlaps with other one on this address space\n"
                        ),
                    )
            reseaux[nom] = inspecte(nom, sous_reseau, plage, internal, opts)
            # Sans le mode isolé, la passerelle prend une adresse sur le pont de l'hôte, et
            # l'hôte gagne la route du sous-réseau.
            if opts.get("com.docker.network.bridge.gateway_mode_ipv4") != "isolated":
                self.etat["routes"].append(
                    {
                        "dst": sous_reseau,
                        "dev": f"br-{reseaux[nom]['Id'][:12]}",
                        "protocol": "kernel",
                    }
                )
            return 0, f"{reseaux[nom]['Id']}\n".encode(), ""
        if argv[:1] == ["rm"] and len(argv) == 2:
            if argv[1] not in reseaux:
                return 1, b"", f"Error response from daemon: network {argv[1]} not found\n"
            attaches = [
                nom
                for nom, c in self.etat["conteneurs"].items()
                if c["etat"] == "running" and argv[1] in c["adresses"]
            ]
            if attaches:
                # Le texte de Docker 29.3, relevé au labo final ter du 7 décembre 2026: tous
                # les points attachés, puis « exit status 1 » sur une ligne à lui.
                points = ", ".join(
                    f'name:"{nom}" id:"{hashlib.sha256(nom.encode()).hexdigest()[:12]}"'
                    for nom in attaches
                )
                return (
                    1,
                    b"",
                    (
                        "Error response from daemon: error while removing network: network "
                        f"{argv[1]} has active endpoints ({points})\nexit status 1\n"
                    ),
                )
            del reseaux[argv[1]]
            return 0, f"{argv[1]}\n".encode(), ""
        raise ValueError("network")

    def adresses_prises(self, reseau: str) -> set[str]:
        return {
            adresse
            for c in self.etat["conteneurs"].values()
            for nom, adresse in c["adresses"].items()
            if nom == reseau
        }

    def run(self, argv: list[str]) -> tuple[int, bytes, str]:
        options, drapeaux, reste = valeurs(argv)
        if not reste:
            raise ValueError("run sans image")
        image, commande = reste[0], reste[1:]
        if options.get("--pull") != ["never"]:
            raise ValueError("run sans --pull=never: le vrai tirerait l'image d'Internet")
        if image not in self.etat["images"]:
            return 125, b"", f"docker: Error response from daemon: No such image: {image}\n"
        volumes = {}
        for volume in options.get("--volume", []):
            hote, _, dedans = volume.partition(":")
            dedans = dedans.removesuffix(":ro")
            if not os.path.lexists(hote):
                raise ValueError(f"volume {hote} absent: le vrai le créerait au nom de root")
            volumes[dedans] = hote
        etiquettes = dict(e.partition("=")[::2] for e in options.get("--label", []))
        nom = (options.get("--name") or [None])[0]
        if nom is None:
            if "--detach" in drapeaux:
                raise ValueError("run détaché sans nom")
            # Le vrai en tire un au hasard; un conteneur d'un moment n'en a pas besoin.
            nom = f"anonyme-{len(self.etat['appels'])}"
        if nom in self.etat["conteneurs"]:
            return (
                125,
                b"",
                (
                    f'docker: Error response from daemon: Conflict. The container name "/{nom}" '
                    "is already in use by container\n"
                ),
            )
        if nom in self.etat["echec_run"]:
            return 125, b"", f"docker: Error response from daemon: faux échec de {nom}\n"
        adresses = {}
        demandes = options.get("--network", [])
        ips = options.get("--ip", [])
        if len(ips) > 1 or (ips and len(demandes) != 1):
            raise ValueError("--ip sans un seul --network")
        for demande in demandes:
            if demande.startswith("name="):
                champs = dict(c.partition("=")[::2] for c in demande.split(","))
                reseau, adresse = champs["name"], champs.get("ip")
            else:
                reseau, adresse = demande, (ips or [None])[0]
            if reseau == "none":
                continue
            if reseau not in self.etat["reseaux"]:
                return 125, b"", f"docker: Error response from daemon: network {reseau} not found\n"
            config = self.etat["reseaux"][reseau]["IPAM"]["Config"][0]
            prises = self.adresses_prises(reseau)
            if adresse is None:
                plage = ipaddress.ip_network(config.get("IPRange") or config["Subnet"])
                adresse = next(str(a) for a in plage.hosts() if str(a) not in prises)
            elif ipaddress.ip_address(adresse) not in ipaddress.ip_network(config["Subnet"]):
                return 125, b"", "docker: Error response from daemon: invalid IPv4 address\n"
            elif adresse in prises:
                return 125, b"", "docker: Error response from daemon: Address already in use\n"
            adresses[reseau] = adresse
        conteneur = {
            "etat": "running",
            "etiquettes": etiquettes,
            "argv": ["docker", "run", *argv],
            "adresses": adresses,
            "volumes": volumes,
            "journal": f"journal de {nom}\n",
        }
        if "--detach" in drapeaux:
            if nom in self.etat["meurt"]:
                conteneur["etat"] = "exited"
            self.etat["conteneurs"][nom] = conteneur
            if nom in self.etat.get("delai_run", []):
                return 124, b"", "délai de 120 s dépassé"
            return 0, hashlib.sha256(nom.encode()).hexdigest().encode() + b"\n", ""
        if "--rm" not in drapeaux:
            raise ValueError("run au premier plan sans --rm")
        role = etiquettes.get("nel3ab.lbp")
        if role == "sonde":
            code = self.etat["sonde_code"]
            sortie = (
                b"refresh r\xc3\xa9pond\nrpcn r\xc3\xa9pond\n"
                if code == 0
                else b"refresh ne r\xc3\xa9pond pas\n"
            )
            return code, sortie, ""
        if role == "preparation" and commande == ["--cert-gen"]:
            if self.etat["certificat_code"] != 0:
                return self.etat["certificat_code"], b"", "faux: cert-gen raté\n"
            for fichier in ("cert.pem", "key.pem"):
                with open(Path(volumes["/rpcn"]) / fichier, "w", encoding="utf-8") as sortie_pem:
                    sortie_pem.write("-----BEGIN FAUX-----\n")
            return (
                0,
                b"Generated cert.pem and key.pem (self-signed, RSA 4096, valid for 3650 days)\n",
                "",
            )
        if role == "cli" and options.get("--entrypoint") == ["/refresh/app/Refresh.GameServer"]:
            return self.cli(volumes, adresses, commande)
        raise ValueError(f"run au premier plan inconnu: {role} {commande}")

    def cli(self, volumes: dict, adresses: dict, commande: list[str]) -> tuple[int, bytes, str]:
        """La ligne de commande de Refresh: elle lit `db.json` dans son dossier de données et
        joint PostgreSQL à son adresse, par un réseau qu'elle partage avec lui."""
        if "/refresh/data" not in volumes:
            raise ValueError("ligne de commande de Refresh sans son dossier de données")
        db = Path(volumes["/refresh/data"]) / "db.json"
        try:
            chaine = json.loads(db.read_text(encoding="utf-8"))["ConnectionString"]
            hote = dict(c.partition("=")[::2] for c in chaine.split(";"))["Host"]
        except (OSError, ValueError, KeyError):
            return 139, b"An internal error occurred: db.json illisible\n", ""
        joint = any(
            c["etat"] == "running" and c["adresses"].get(reseau) == hote
            for c in self.etat["conteneurs"].values()
            for reseau in adresses
        )
        if not joint:
            return (
                139,
                b"An internal error occurred: Npgsql.NpgsqlException: Failed to connect\n",
                "",
            )
        self.etat.setdefault("cli", []).append(commande)
        return 0, b"The operation completed successfully.\n", ""

    def exec(self, nom: str, commande: list[str]) -> tuple[int, bytes, str]:
        conteneur = self.etat["conteneurs"].get(nom)
        if conteneur is None:
            return 1, b"", f"Error response from daemon: No such container: {nom}\n"
        if conteneur["etat"] != "running":
            return 1, b"", f"Error response from daemon: container {nom} is not running\n"
        if commande == [
            "pg_isready",
            "--host=127.0.0.1",
            "--port=5432",
            "--username=refresh",
            "--dbname=refresh",
        ]:
            self.etat["pg_isready"] += 1
            if self.etat["pg_isready"] > self.etat["pret_postgres_apres"]:
                return 0, b"127.0.0.1:5432 - accepting connections\n", ""
            return 2, b"127.0.0.1:5432 - no response\n", ""
        if commande == ["pg_dump", "--username=refresh", "--dbname=refresh", "--format=custom"]:
            if self.etat["copie"] == "echec":
                return 1, b"PGDMP\x01", "pg_dump: error: connection to server failed\n"
            if self.etat["copie"] == "vide":
                return 0, b"", ""
            return 0, b"PGDMP\x01\x10\x00" + b"copie de la base " * 20, ""
        raise ValueError(f"exec {commande}")


def programme(arguments: list[str]) -> int:
    """`essai_docker.py docker ...` ou `essai_docker.py ip ...`.

    L'état est dans le fichier que nomme `NEL3AB_LBP_FAUX_ETAT`."""
    chemin = Path(os.environ["NEL3AB_LBP_FAUX_ETAT"])
    faux = FauxDocker(json.loads(chemin.read_text(encoding="utf-8")))
    code, sortie, erreur = faux.traiter(arguments)
    chemin.write_text(json.dumps(faux.etat), encoding="utf-8")
    sys.stdout.buffer.write(sortie)
    sys.stdout.flush()
    sys.stderr.write(erreur)
    return code


def ecrire_programmes(dossier: Path, etat: dict) -> dict[str, str]:
    """Pose `docker` et `ip` dans `dossier` et l'état à côté; rend l'environnement à passer."""
    dossier.mkdir(parents=True, exist_ok=True)
    fichier_etat = dossier / "etat.json"
    fichier_etat.write_text(json.dumps(etat), encoding="utf-8")
    for nom in ("docker", "ip"):
        programme_ = dossier / nom
        programme_.write_text(
            f'#!/bin/sh\nexec /usr/bin/python3 -I -B {Path(__file__).resolve()} {nom} "$@"\n',
            encoding="utf-8",
        )
        programme_.chmod(0o755)
    return {
        "PATH": f"{dossier}:/usr/bin:/bin",
        "NEL3AB_LBP_FAUX_ETAT": str(fichier_etat),
    }


def lire_etat(environnement: dict[str, str]) -> dict:
    return json.loads(Path(environnement["NEL3AB_LBP_FAUX_ETAT"]).read_text(encoding="utf-8"))


if __name__ == "__main__":
    sys.exit(programme(sys.argv[1:]))
