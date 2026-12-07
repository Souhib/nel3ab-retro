"""Les services LittleBigPlanet: chaque refus, chaque ordre et leurs jumeaux, contre un faux docker.

Sans Docker ni réseau: `essai.FauxDocker` joue Docker 29.3.0 tel que le labo serveur l'a vu le
6 décembre 2026, plus strict que lui (un `run` sans `--pull=never`, un volume sans dossier, une
option inconnue sortent en 64). Les dossiers vivent dans un dossier temporaire: aucun essai ne
lit ni n'écrit sous ~/.local/state/nel3ab, ~/.config/nel3ab ou ~/.local/share/nel3ab.

La sonde, elle, tourne pour de vrai: le même texte que le conteneur exécute, sous
/usr/bin/python3, contre un serveur HTTP et une prise TCP locaux, avec ses deux jumeaux.

Les deux derniers essais lancent le vrai module par `python3 -m`, depuis une copie du dépôt, avec
le faux `docker` en tête du PATH, comme l'unité le lance. La copie change une seule ligne:
l'empreinte attendue du binaire de RPCN, que l'essai ne peut pas fournir.

Ce que ces essais ne prouvent pas: que le vrai Docker accepte ces commandes, que les images
démarrent ainsi, que Refresh lise ces réglages, ni que les services se joignent sur ces
réseaux. C'est le labo final (proposition, section 7).
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import http.server
import io
import ipaddress
import json
import math
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from moteurs.rpcs3.lbp import commun, comptes, preparer, services
from moteurs.rpcs3.lbp import essai_docker as essai
from moteurs.rpcs3.lbp.essai_docker import FauxDocker

DEPOT = Path(__file__).resolve().parents[3]
FAUX_BINAIRE = b"faux binaire de rpcn\n"
EMPREINTE_FAUX_BINAIRE = hashlib.sha256(FAUX_BINAIRE).hexdigest()
MOT_DE_PASSE = "0123456789abcdef" * 4


#: Le fichier des chiffres de l'archive au plus court que Refresh accepte (ADR D84; le vecteur
#: « sans-source » de `refresh/vecteurs-chiffres.json`, que l'essai C# juge aussi).
CHIFFRES = {
    "format": services.FORMAT_CHIFFRES,
    "levels": {
        "1" * 40: {
            "hearts": 1,
            "plays": 1,
            "uniquePlays": 1,
            "completions": 0,
            "yay": 0,
            "boo": 0,
            "lbp1StarRating": None,
        }
    },
}
#: Les cas que Refresh accepte ou refuse, partagés avec l'essai C# de la retouche.
VECTEURS = json.loads(
    (DEPOT / "moteurs/rpcs3/lbp/refresh/vecteurs-chiffres.json").read_text(encoding="utf-8")
)["vecteurs"]


def preparer_racines(racine: Path) -> services.Racines:
    """Ce que `preparer.py` laisse, au plus court: le départ n'en lit pas davantage."""
    r = services.racines(racine / "maison")
    for chemin in (
        *(r.etat / d for d in ("postgres", "refresh", "rpcn", "niveaux", "sauvegarde", "journaux")),
        r.config,
        r.figes / "rpcn",
    ):
        chemin.mkdir(parents=True, exist_ok=True)
    for nom in services.FICHIERS_REFRESH:
        (r.etat / "refresh" / nom).write_text("{}", encoding="utf-8")
    (r.etat / "refresh" / "refreshGameServer.json").write_text(
        json.dumps(services.REGLAGES_REFRESH), encoding="utf-8"
    )
    for nom in (*services.FICHIERS_RPCN_ETAT, *services.CERTIFICAT_RPCN):
        (r.etat / "rpcn" / nom).write_text("x", encoding="utf-8")
    (r.figes / "rpcn" / "rpcn").write_bytes(FAUX_BINAIRE)
    secret = r.config / services.MOT_DE_PASSE_POSTGRES
    secret.write_text(MOT_DE_PASSE, encoding="utf-8")
    secret.chmod(0o600)
    (r.figes / services.CHIFFRES).write_text(json.dumps(CHIFFRES), encoding="utf-8")
    return r


def etat_docker(**changes) -> dict:
    """Le faux Docker d'une machine prête: les images présentes, la nôtre de Refresh avec ses
    étiquettes (ADR D84)."""
    etat = essai.etat_neuf()
    etat["images"] = list(services.IMAGES.values())
    etat["etiquettes"] = {services.IMAGES["refresh"]: dict(services.ETIQUETTES_REFRESH)}
    etat.update(changes)
    return etat


def faux_docker(**changes) -> FauxDocker:
    return FauxDocker(etat_docker(**changes))


def sans_attente(_secondes: float) -> None:
    return None


class Horloge:
    """Une horloge qui avance d'une seconde à chaque attente: les délais se comptent en appels."""

    def __init__(self):
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def attendre(self, secondes: float) -> None:
        self.t += secondes


class Essai(unittest.TestCase):
    def setUp(self):
        self.dossier = Path(tempfile.mkdtemp(prefix="lbp-services-"))
        self.addCleanup(shutil.rmtree, self.dossier, True)
        self.r = preparer_racines(self.dossier)
        empreinte = mock.patch.dict(services.RPCN_FICHIERS, {"rpcn": EMPREINTE_FAUX_BINAIRE})
        empreinte.start()
        self.addCleanup(empreinte.stop)
        sortie = mock.patch("sys.stdout", new_callable=_Sortie)
        self.sortie = sortie.start()
        self.addCleanup(sortie.stop)
        self.assertTrue(str(self.r.etat).startswith(str(self.dossier)))

    def demarrer(self, docker: FauxDocker, horloge: Horloge | None = None) -> int:
        horloge = horloge or Horloge()
        return services.demarrer(
            self.r,
            docker,
            utilisateur="1000:1000",
            attendre=horloge.attendre,
            horloge=horloge,
            maintenant=lambda: 1_796_600_000.0 + horloge.t,
        )

    def lignes(self) -> list[dict]:
        return [json.loads(ligne) for ligne in self.sortie.getvalue().splitlines()]


class _Sortie:
    """Une sortie standard qui garde ce qu'on y écrit."""

    def __init__(self):
        self.morceaux: list[str] = []

    def write(self, texte: str) -> int:
        self.morceaux.append(texte)
        return len(texte)

    def flush(self) -> None:
        return None

    def getvalue(self) -> str:
        return "".join(self.morceaux)


def indice(appels: list[list[str]], predicat) -> int:
    return next(i for i, a in enumerate(appels) if predicat(a))


def nom_lance(argv: list[str]) -> str:
    return next(m.removeprefix("--name=") for m in argv if m.startswith("--name="))


class LireChiffres(unittest.TestCase):
    """`lire_chiffres` juge chaque vecteur partagé comme la retouche (ADR D84). L'essai C#
    `TheSharedVectorsGetTheAnswerNel3abExpects` lit le même fichier dans le conteneur du SDK
    (`just refresh-essais`): un vecteur dont les deux réponses diffèrent rougit l'un des deux."""

    def test_chaque_vecteur_partage_recoit_la_reponse_de_refresh(self):
        self.assertGreater(sum(v["accepte"] for v in VECTEURS), 10)
        self.assertGreater(sum(not v["accepte"] for v in VECTEURS), 30)
        self.assertEqual(len({v["nom"] for v in VECTEURS}), len(VECTEURS))
        for v in VECTEURS:
            with self.subTest(vecteur=v["nom"]):
                octets = v["texte"].encode("utf-8")
                if v["accepte"]:
                    self.assertGreater(len(services.lire_chiffres(octets)), 0)
                else:
                    with self.assertRaises(services.ChiffresError):
                        services.lire_chiffres(octets)

    def test_les_niveaux_lus_portent_les_sept_champs(self):
        complet = next(v for v in VECTEURS if v["nom"] == "complet")
        self.assertEqual(
            services.lire_chiffres(complet["texte"].encode()),
            {
                "1" * 40: {
                    "hearts": 7769,
                    "plays": 129862,
                    "uniquePlays": 6194,
                    "completions": 45270,
                    "yay": 744,
                    "boo": 46,
                    "lbp1StarRating": 4.25,
                }
            },
        )

    def test_la_borne_de_taille_de_refresh(self):
        trop = b" " * services.CHIFFRES_OCTETS_MAX + b"{}"
        with self.assertRaisesRegex(services.ChiffresError, "dépasse"):
            services.lire_chiffres(trop)

    def test_le_fichier_d_essai_est_un_fichier_que_refresh_accepte(self):
        self.assertEqual(len(services.lire_chiffres(json.dumps(CHIFFRES).encode())), 1)


class Demarrer(Essai):
    def test_un_depart_cree_les_reseaux_lance_dans_l_ordre_puis_synchronise(self):
        docker = faux_docker()
        self.assertEqual(self.demarrer(docker), 0)
        creations = [a for a in docker.appels if a[1:3] == ["network", "create"]]
        self.assertEqual(
            creations,
            [
                [
                    "docker",
                    "network",
                    "create",
                    "--driver=bridge",
                    "--internal",
                    "--subnet=10.213.62.0/24",
                    "--ip-range=10.213.62.128/25",
                    "--opt=com.docker.network.bridge.gateway_mode_ipv4=isolated",
                    "nel3ab-lbp-jeu",
                ],
                [
                    "docker",
                    "network",
                    "create",
                    "--driver=bridge",
                    "--internal",
                    "--subnet=10.213.63.0/24",
                    "--ip-range=10.213.63.128/25",
                    "--opt=com.docker.network.bridge.gateway_mode_ipv4=isolated",
                    "nel3ab-lbp-base",
                ],
            ],
        )
        lances = [nom_lance(a) for a in docker.lances()]
        self.assertEqual(
            lances[:3], ["nel3ab-lbp-postgres", "nel3ab-lbp-refresh", "nel3ab-lbp-rpcn"]
        )
        self.assertTrue(lances[3].startswith("nel3ab-lbp-sonde-"), lances)
        # PostgreSQL répond avant que Refresh parte: deux refus, puis la réponse.
        appels = docker.appels
        refresh = indice(appels, lambda a: "--name=nel3ab-lbp-refresh" in a)
        prets = [i for i, a in enumerate(appels) if "pg_isready" in a]
        self.assertEqual(len(prets), 3)
        self.assertLess(max(prets), refresh)
        # La synchronisation après la sonde, depuis la racine du dépôt, sorties héritées.
        sonde = indice(appels, lambda a: any(m.startswith("--name=nel3ab-lbp-sonde-") for m in a))
        synchro = indice(
            appels, lambda a: a[1:] == ["-B", "-m", services.MODULE_COMPTES, "synchroniser"]
        )
        self.assertLess(sonde, synchro)
        self.assertEqual(appels[synchro][0], sys.executable)
        self.assertEqual(docker.options[synchro]["dossier"], DEPOT)
        self.assertTrue(docker.options[synchro]["herite"])
        self.assertEqual(
            {n: c["etat"] for n, c in docker.etat["conteneurs"].items()},
            dict.fromkeys(
                ("nel3ab-lbp-postgres", "nel3ab-lbp-refresh", "nel3ab-lbp-rpcn"), "running"
            ),
        )
        self.assertEqual(
            docker.etat["conteneurs"]["nel3ab-lbp-refresh"]["adresses"],
            {"nel3ab-lbp-jeu": "10.213.62.11", "nel3ab-lbp-base": "10.213.63.11"},
        )
        self.assertEqual(
            docker.etat["conteneurs"]["nel3ab-lbp-rpcn"]["adresses"],
            {"nel3ab-lbp-jeu": "10.213.62.12"},
        )
        self.assertEqual(
            docker.etat["conteneurs"]["nel3ab-lbp-postgres"]["adresses"],
            {"nel3ab-lbp-base": "10.213.63.10"},
        )

    def test_chaque_conteneur_est_confine_sans_port_et_par_empreinte(self):
        docker = faux_docker()
        self.assertEqual(self.demarrer(docker), 0)
        self.assertEqual(len(docker.lances()), 4)
        for argv in docker.lances():
            with self.subTest(conteneur=nom_lance(argv)):
                for option in (
                    "--cap-drop=ALL",
                    "--security-opt=no-new-privileges",
                    "--user=1000:1000",
                    "--pull=never",
                ):
                    self.assertIn(option, argv)
                self.assertTrue(any(m.startswith("--pids-limit=") for m in argv))
                self.assertTrue(any(m.startswith("--memory=") for m in argv))
                self.assertFalse(
                    any(m in ("-p", "-P") or m.startswith(("--publish", "-p=")) for m in argv)
                )
                self.assertFalse(
                    any(m.startswith("--cap-add") or m == "--privileged" for m in argv)
                )
                image = next(m for m in argv[2:] if not m.startswith("-"))
                self.assertIn(image, services.IMAGES.values())
                # Par empreinte, ou, pour notre Refresh (ADR D84), par son identifiant.
                self.assertRegex(image, r"(@|^)sha256:[0-9a-f]{64}$")
        # Les niveaux et le secret en lecture seule.
        refresh = next(a for a in docker.lances() if "--name=nel3ab-lbp-refresh" in a)
        self.assertIn(f"--volume={self.r.etat / 'niveaux'}:/var/dry:ro", refresh)
        postgres = next(a for a in docker.lances() if "--name=nel3ab-lbp-postgres" in a)
        secret = self.r.config / services.MOT_DE_PASSE_POSTGRES
        self.assertIn(f"--volume={secret}:/run/secrets/postgres-mot-de-passe:ro", postgres)

    def test_aucun_secret_sur_une_ligne_de_commande(self):
        docker = faux_docker()
        self.assertEqual(self.demarrer(docker), 0)
        self.assertEqual(services.arreter(self.r, docker, maintenant=lambda: 1_796_700_000.0), 0)
        self.assertGreater(len(docker.appels), 20)
        for argv in docker.appels:
            self.assertFalse(any(MOT_DE_PASSE in mot for mot in argv), argv)
        postgres = next(a for a in docker.lances() if "--name=nel3ab-lbp-postgres" in a)
        self.assertIn("--env=POSTGRES_PASSWORD_FILE=/run/secrets/postgres-mot-de-passe", postgres)
        self.assertNotIn(MOT_DE_PASSE, self.sortie.getvalue())

    def test_postgres_qui_ne_repond_pas_arrete_tout_sans_lancer_refresh(self):
        docker = faux_docker(pret_postgres_apres=10_000)
        horloge = Horloge()
        self.assertEqual(self.demarrer(docker, horloge), services.ECHEC)
        self.assertEqual([nom_lance(a) for a in docker.lances()], ["nel3ab-lbp-postgres"])
        self.assertGreaterEqual(horloge.t, services.ATTENTE_POSTGRES_S)
        self.assertEqual(docker.etat["conteneurs"], {})
        journaux = sorted(p.name for p in (self.r.etat / "journaux").iterdir())
        self.assertEqual(len(journaux), 1)
        self.assertTrue(journaux[0].startswith("nel3ab-lbp-postgres-"))
        self.assertIn(
            "journal de nel3ab-lbp-postgres", (self.r.etat / "journaux" / journaux[0]).read_text()
        )
        self.assertFalse(any(a[1:2] == ["-B"] for a in docker.appels))

    def test_un_service_qui_ne_repond_pas_a_la_sonde_arrete_les_trois(self):
        docker = faux_docker(meurt=["nel3ab-lbp-refresh"], sonde_code=3)
        self.assertEqual(self.demarrer(docker), services.ECHEC)
        arrets = [a[-1] for a in docker.appels if a[1:2] == ["stop"]]
        self.assertEqual(arrets, ["nel3ab-lbp-rpcn", "nel3ab-lbp-refresh", "nel3ab-lbp-postgres"])
        self.assertEqual(docker.etat["conteneurs"], {})
        self.assertEqual(len(list((self.r.etat / "journaux").iterdir())), 3)
        self.assertFalse(any(a[1:2] == ["-B"] for a in docker.appels), "aucune synchronisation")

    def test_un_service_qui_ne_part_pas_arrete_ceux_d_avant(self):
        docker = faux_docker(echec_run=["nel3ab-lbp-rpcn"])
        self.assertEqual(self.demarrer(docker), services.ECHEC)
        self.assertEqual(
            [a[-1] for a in docker.appels if a[1:2] == ["stop"]],
            ["nel3ab-lbp-refresh", "nel3ab-lbp-postgres"],
        )
        self.assertFalse(any("--label=nel3ab.lbp=sonde" in a for a in docker.lances()))

    def test_une_synchronisation_ratee_laisse_les_services_et_rend_12(self):
        docker = faux_docker(comptes_code=1)
        self.assertEqual(self.demarrer(docker), services.SANS_COMPTES)
        self.assertEqual(len(docker.etat["conteneurs"]), 3)
        self.assertFalse(any(a[1:2] == ["stop"] for a in docker.appels))
        self.assertIn("synchronisation échouée (1)", self.sortie.getvalue())
        # Le jumeau: réussie, le départ rend 0 (premier essai de cette classe).

    def test_un_service_deja_en_marche_refuse_tout(self):
        docker = faux_docker()
        self.assertEqual(self.demarrer(docker), 0)
        avant = len(docker.appels)
        self.assertEqual(self.demarrer(docker), services.REFUS)
        apres = docker.appels[avant:]
        self.assertEqual([a[1] for a in apres], ["version", "image", "ps"])
        self.assertIn("déjà en marche", self.sortie.getvalue())

    def test_un_conteneur_arrete_est_retire_apres_son_journal(self):
        docker = faux_docker()
        self.assertEqual(self.demarrer(docker), 0)
        docker.etat["conteneurs"]["nel3ab-lbp-refresh"]["etat"] = "exited"
        docker.etat["conteneurs"]["nel3ab-lbp-refresh"]["journal"] = "Unhandled exception\n"
        docker.etat["conteneurs"]["nel3ab-lbp-rpcn"]["etat"] = "exited"
        docker.etat["conteneurs"]["nel3ab-lbp-postgres"]["etat"] = "exited"
        avant = len(docker.appels)
        self.assertEqual(self.demarrer(docker), 0)
        apres = docker.appels[avant:]
        for nom in ("nel3ab-lbp-postgres", "nel3ab-lbp-refresh", "nel3ab-lbp-rpcn"):
            self.assertLess(
                apres.index(["docker", "logs", nom]), apres.index(["docker", "rm", nom])
            )
        gardes = [
            p
            for p in (self.r.etat / "journaux").iterdir()
            if p.name.startswith("nel3ab-lbp-refresh-")
        ]
        self.assertEqual([p.read_text() for p in gardes], ["Unhandled exception\n"])
        self.assertEqual(stat.S_IMODE(gardes[0].stat().st_mode), 0o600)

    def test_deux_retraits_dans_la_meme_seconde_gardent_deux_journaux(self):
        docker = faux_docker()
        for journal in ("premier départ\n", "second départ\n"):
            self.assertEqual(self.demarrer(docker), 0)
            for conteneur in docker.etat["conteneurs"].values():
                conteneur["etat"] = "exited"
            docker.etat["conteneurs"]["nel3ab-lbp-rpcn"]["journal"] = journal
            self.assertEqual(
                services.arreter(self.r, docker, maintenant=lambda: 1_796_700_000.0), services.ECHEC
            )
        gardes = sorted((self.r.etat / "journaux").glob("nel3ab-lbp-rpcn-*"))
        self.assertEqual(
            [p.name for p in gardes],
            ["nel3ab-lbp-rpcn-20261208T032000Z-1.log", "nel3ab-lbp-rpcn-20261208T032000Z.log"],
        )
        self.assertEqual(
            [p.read_text() for p in gardes], ["second départ\narrêté\n", "premier départ\narrêté\n"]
        )

    def test_un_journal_illisible_garde_le_conteneur(self):
        docker = faux_docker()
        self.assertEqual(self.demarrer(docker), 0)
        for conteneur in docker.etat["conteneurs"].values():
            conteneur["etat"] = "exited"
        docker.etat["journal_illisible"] = ["nel3ab-lbp-postgres"]
        avant = len(docker.appels)
        self.assertEqual(self.demarrer(docker), services.REFUS)
        self.assertNotIn(["docker", "rm", "nel3ab-lbp-postgres"], docker.appels[avant:])
        self.assertIn("nel3ab-lbp-postgres", docker.etat["conteneurs"])


class Interruption(Essai):
    """Un départ qui n'aboutit pas ne laisse aucun conteneur en marche: systemd ne lance pas
    ExecStop après lui (relecture du 7 décembre 2026)."""

    def test_un_run_qui_depasse_son_delai_mais_cree_son_conteneur_est_arrete_aussi(self):
        """Le client tué à 120 s (124), dockerd finit quand même de créer et de lancer."""
        for nom, demarrer, attendus in (
            ("unité", self.demarrer, ["nel3ab-lbp-refresh", "nel3ab-lbp-postgres"]),
            (
                "import",
                self.import_demarrer,
                ["nel3ab-lbp-import-refresh", "nel3ab-lbp-import-postgres"],
            ),
        ):
            with self.subTest(depart=nom):
                docker = faux_docker(delai_run=[attendus[0]])
                self.assertEqual(demarrer(docker), services.ECHEC)
                self.assertEqual(docker.etat["conteneurs"], {})
                self.assertEqual([a[-1] for a in docker.appels if a[1] == "stop"], attendus)

    def import_demarrer(self, docker: FauxDocker) -> int:
        horloge = Horloge()
        return services.import_demarrer(
            self.r, docker, "1000:1000", horloge.attendre, horloge, lambda: 1_796_600_000.0
        )

    def test_un_signal_pendant_les_lancements_arrete_ce_qui_a_ete_lance(self):
        for numero in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            with self.subTest(signal=numero.name):
                avant = signal.getsignal(numero)
                docker = DockerSignale(lambda a: "--name=nel3ab-lbp-rpcn" in a, numero)
                self.assertEqual(self.demarrer(docker), services.ECHEC)
                self.assertEqual(docker.envoyes, [numero])
                self.assertEqual(docker.etat["conteneurs"], {})
                self.assertEqual(
                    [a[-1] for a in docker.appels if a[1] == "stop"],
                    ["nel3ab-lbp-rpcn", "nel3ab-lbp-refresh", "nel3ab-lbp-postgres"],
                )
                self.assertIn(f"interrompu par {numero.name}", self.sortie.getvalue())
                self.assertEqual(signal.getsignal(numero), avant)

    def test_un_signal_pendant_la_synchronisation_arrete_les_services_avec_leur_copie(self):
        docker = DockerSignale(lambda a: a[1:3] == ["-B", "-m"], signal.SIGTERM)
        self.assertEqual(self.demarrer(docker), services.ECHEC)
        self.assertEqual(docker.etat["conteneurs"], {})
        self.assertEqual(len(list((self.r.etat / "sauvegarde").iterdir())), 1)
        self.assertNotIn("nel3ab-lbp-jeu", docker.etat["reseaux"])
        self.assertIn("pendant la synchronisation des comptes", self.sortie.getvalue())

    def test_un_signal_pendant_le_depart_de_l_import_arrete_ce_qui_a_ete_lance(self):
        docker = DockerSignale(lambda a: "--name=nel3ab-lbp-import-refresh" in a, signal.SIGTERM)
        self.assertEqual(self.import_demarrer(docker), services.ECHEC)
        self.assertEqual(docker.etat["conteneurs"], {})

    def test_nettoyer_apres_un_arret_normal_ne_fait_rien(self):
        """L'ExecStopPost tourne aussi après chaque arrêt normal: sans effet, sans ligne."""
        docker = faux_docker()
        self.assertEqual(self.demarrer(docker), 0)
        self.assertEqual(services.arreter(self.r, docker, lambda: 1_796_700_000.0), 0)
        avant, sortie = len(docker.appels), len(self.sortie.getvalue())
        self.assertEqual(services.nettoyer(self.r, docker, lambda: 1_796_700_100.0), 0)
        self.assertEqual(
            [a[1:3] for a in docker.appels[avant:]],
            [["version", "--format"], ["ps", "--all"], ["network", "ls"]],
        )
        self.assertEqual(self.sortie.getvalue()[sortie:], "")

    def test_nettoyer_apres_un_depart_tue_arrete_et_retire_les_conteneurs_de_l_unite(self):
        """Un départ tué sans nettoyage (SIGKILL au bout de TimeoutStopSec): ses conteneurs
        tournent, l'unité est inactive. Ceux de l'import ne sont pas les siens."""
        docker = faux_docker()
        self.assertEqual(self.import_demarrer(docker), 0)
        self.assertEqual(services.import_arreter(self.r, docker), 0)
        self.assertEqual(self.demarrer(docker), 0)
        docker.etat["conteneurs"]["nel3ab-lbp-rpcn"]["etat"] = "exited"
        docker.etat["conteneurs"]["nel3ab-lbp-import-refresh"] = {
            "etat": "running",
            "etiquettes": {"nel3ab.lbp": "import"},
            "argv": [],
            "adresses": {},
            "volumes": {},
            "journal": "",
        }
        self.assertEqual(services.nettoyer(self.r, docker, lambda: 1_796_700_000.0), 0)
        self.assertEqual(sorted(docker.etat["conteneurs"]), ["nel3ab-lbp-import-refresh"])
        self.assertEqual(
            [a[-1] for a in docker.appels if a[1] == "stop"][-2:],
            ["nel3ab-lbp-refresh", "nel3ab-lbp-postgres"],
        )
        self.assertNotIn("nel3ab-lbp-jeu", docker.etat["reseaux"])
        noms = {p.name.rsplit("-", 1)[0] for p in (self.r.etat / "journaux").iterdir()}
        self.assertLessEqual({"nel3ab-lbp-refresh", "nel3ab-lbp-rpcn", "nel3ab-lbp-postgres"}, noms)


class RedemarrerRefresh(Essai):
    """`redemarrer-refresh`: le seul Refresh de l'unité, sous le verrou commun, puis la sonde.
    La synchronisation des comptes l'appelle par outils.json après une ligne de commande de
    Refresh, qui a arrêté le travail de fond du Refresh qui tourne (labo final)."""

    def test_le_refresh_de_l_unite_redemarre_seul_puis_la_sonde_le_joint(self):
        docker = faux_docker()
        self.assertEqual(self.demarrer(docker), 0)
        avant = len(docker.appels)
        self.assertEqual(services.redemarrer_refresh(self.r, docker, "1000:1000"), 0)
        apres = docker.appels[avant:]
        self.assertEqual(docker.etat["redemarrages"], ["nel3ab-lbp-refresh"])
        self.assertFalse(any(a[1] in ("stop", "rm", "exec") for a in apres), apres)
        redemarrage = indice(apres, lambda a: a[1] == "restart")
        sonde = indice(apres, lambda a: any(m.startswith("--name=nel3ab-lbp-sonde-") for m in a))
        self.assertLess(redemarrage, sonde)
        self.assertEqual(
            {n: c["etat"] for n, c in docker.etat["conteneurs"].items()},
            dict.fromkeys(
                ("nel3ab-lbp-postgres", "nel3ab-lbp-refresh", "nel3ab-lbp-rpcn"), "running"
            ),
        )

    def test_jumeaux_refresh_absent_sonde_muette_ou_verrou_tenu(self):
        docker = faux_docker()
        self.assertEqual(services.redemarrer_refresh(self.r, docker, "1000:1000"), services.REFUS)
        self.assertNotIn("redemarrages", docker.etat)
        self.assertIn("ne tourne pas: rien à redémarrer", self.sortie.getvalue())
        self.assertEqual(self.demarrer(docker), 0)
        docker.etat["sonde_code"] = 3
        self.assertEqual(services.redemarrer_refresh(self.r, docker, "1000:1000"), services.ECHEC)
        self.assertIn("la sonde après le redémarrage a échoué", self.sortie.getvalue())
        observe = VerrouObserve(self.r)
        self.assertEqual(self.demarrer(observe), 0)
        avant = len(observe.vus)
        self.assertEqual(services.redemarrer_refresh(self.r, observe, "1000:1000"), 0)
        self.assertEqual([a for a, tenu in observe.vus[avant:] if not tenu], [], "hors du verrou")


class DockerSignale(FauxDocker):
    """Le faux docker qui envoie une fois un signal au processus de l'essai juste après un
    appel donné: le signal arrive comme celui de systemd, pendant que le module attend."""

    def __init__(self, declencheur, numero: int):
        etat = etat_docker()
        super().__init__(etat)
        self.declencheur = declencheur
        self.numero = numero
        self.envoyes: list[int] = []

    def __call__(self, argv, *arguments, **options):
        fini = super().__call__(argv, *arguments, **options)
        if not self.envoyes and self.declencheur([str(m) for m in argv]):
            self.envoyes.append(self.numero)
            os.kill(os.getpid(), self.numero)
        return fini


class Verrou(Essai):
    """Un verrou commun entre le départ, l'arrêt, l'import et la copie de la base: aucun
    contrôle puis action sans lui."""

    def tenir(self) -> int:
        fd = os.open(self.r.etat / services.VERROU, os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        return fd

    def test_chaque_commande_refuse_sans_rien_lancer_tant_qu_un_autre_tient_le_verrou(self):
        self.tenir()
        horloge = Horloge()
        commandes = (
            ("demarrer", lambda d: self.demarrer(d, horloge), services.REFUS),
            ("import-verifier", lambda d: services.import_verifier(self.r, d), services.REFUS),
            (
                "import-demarrer",
                lambda d: services.import_demarrer(
                    self.r, d, "1000:1000", horloge.attendre, horloge
                ),
                services.REFUS,
            ),
            (
                "import-redemarrer-refresh",
                lambda d: services.import_redemarrer_refresh(self.r, d),
                services.REFUS,
            ),
            ("import-arreter", lambda d: services.import_arreter(self.r, d), services.ECHEC),
            ("arreter", lambda d: services.arreter(self.r, d), services.ECHEC),
            ("nettoyer", lambda d: services.nettoyer(self.r, d), services.ECHEC),
            ("sauvegarder", lambda d: services.sauvegarder(self.r, d), services.ECHEC),
            (
                "redemarrer-refresh",
                lambda d: services.redemarrer_refresh(self.r, d),
                services.REFUS,
            ),
        )
        with mock.patch.object(services, "ATTENTE_VERROU_S", 0):
            for nom, appel, code in commandes:
                with self.subTest(commande=nom):
                    docker = faux_docker()
                    self.assertEqual(appel(docker), code)
                    self.assertEqual(docker.appels, [], "aucune commande Docker")
        self.assertIn("tient", self.sortie.getvalue())
        # Le départ de l'unité attend le verrou, au plus ATTENTE_VERROU_S.
        self.assertEqual(horloge.t, 0)

    def test_le_verrou_passe_par_le_parent_se_reprend_sans_attendre(self):
        """L'import tient le verrou commun et passe son descripteur (VARIABLE_VERROU) à ses
        commandes: elles le reprennent sans l'attendre, et ne le rendent pas en sortant.
        Les jumeaux: une variable qui nomme un autre fichier, ou un descripteur du même
        fichier que personne ne passe (un autre ouvert, tenu par un autre), ne donnent rien."""
        self.assertEqual(services.VARIABLE_VERROU, commun.VARIABLE_VERROU)
        fd = self.tenir()
        with mock.patch.dict(os.environ, {services.VARIABLE_VERROU: str(fd)}):
            with services.verrou(self.r, attente=0):
                pass
            self.assertEqual(services.import_verifier(self.r, faux_docker()), 0)
        autre = os.open(self.r.etat / services.VERROU, os.O_RDWR)
        self.addCleanup(os.close, autre)
        with self.assertRaises(BlockingIOError):
            fcntl.flock(autre, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ailleurs = os.open(self.r.etat / "ailleurs", os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, ailleurs)
        for valeur in (str(ailleurs), str(autre), "", "-1", "9999"):
            with (
                self.subTest(variable=valeur),
                mock.patch.dict(os.environ, {services.VARIABLE_VERROU: valeur}),
                self.assertRaisesRegex(services.RefusError, "tient"),
                services.verrou(self.r, attente=0),
            ):
                pass

    def test_l_attente_du_verrou_est_bornee(self):
        self.tenir()
        horloge = Horloge()
        self.assertEqual(self.demarrer(faux_docker(), horloge), services.REFUS)
        self.assertGreaterEqual(horloge.t, services.ATTENTE_VERROU_S)

    def test_les_controles_et_les_lancements_se_font_sous_le_verrou(self):
        docker = VerrouObserve(self.r)
        self.assertEqual(self.demarrer(docker), 0)
        self.assertEqual(services.arreter(self.r, docker), 0)
        horloge = Horloge()
        self.assertEqual(
            services.import_demarrer(self.r, docker, "1000:1000", horloge.attendre, horloge), 0
        )
        self.assertGreater(len(docker.vus), 10)
        self.assertEqual(
            [a for a, tenu in docker.vus if not tenu and a[1] != "-B"], [], "hors du verrou"
        )
        # La synchronisation des comptes ne lance ni n'arrête aucun service: hors du verrou,
        # la copie de la base de chaque heure ne l'attend pas.
        self.assertEqual([tenu for a, tenu in docker.vus if a[1] == "-B"], [False])
        # Le jumeau: entre deux commandes, le verrou est libre.
        fd = os.open(self.r.etat / services.VERROU, os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)


class VerrouObserve(FauxDocker):
    """Le faux docker qui note, à chaque commande, si le verrou commun est tenu par un autre."""

    def __init__(self, r: services.Racines):
        etat = etat_docker()
        super().__init__(etat)
        self.chemin = r.etat / services.VERROU
        self.vus: list[tuple[list[str], bool]] = []

    def __call__(self, argv, *arguments, **options):
        fd = os.open(self.chemin, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            tenu = False
        except BlockingIOError:
            tenu = True
        finally:
            os.close(fd)
        self.vus.append(([str(m) for m in argv], tenu))
        return super().__call__(argv, *arguments, **options)


class Reseaux(Essai):
    def depart_refuse(self, docker: FauxDocker, motif: str) -> None:
        self.assertEqual(self.demarrer(docker), services.REFUS)
        self.assertEqual(docker.lances(), [])
        self.assertIn(motif, self.sortie.getvalue())

    def reseau(self, **changes) -> dict:
        voulu = essai.inspecte(
            "nel3ab-lbp-jeu", "10.213.62.0/24", "10.213.62.128/25", True, services.OPTIONS_RESEAU
        )
        voulu.update(changes)
        return voulu

    def test_un_reseau_conforme_est_garde_sans_etre_recree(self):
        docker = faux_docker(reseaux={"nel3ab-lbp-jeu": self.reseau()})
        self.assertEqual(self.demarrer(docker), 0)
        crees = [a[-1] for a in docker.appels if a[1:3] == ["network", "create"]]
        self.assertEqual(crees, ["nel3ab-lbp-base"])
        self.assertIn('"etat": "vérifié"', self.sortie.getvalue())

    def test_aucune_adresse_automatique_ne_prend_celle_d_un_service(self):
        """Chaque adresse fixe est dans le sous-réseau de son réseau et hors de sa plage
        automatique, sur les deux réseaux: un conteneur d'un moment (la ligne de commande
        de Refresh sur la base, un porteur sur le jeu) ne prend jamais .10, .11 ni .12."""
        for reseau in services.RESEAUX:
            with self.subTest(reseau=reseau.nom):
                self.assertIsNotNone(reseau.plage)
                sous_reseau = ipaddress.ip_network(reseau.sous_reseau)
                plage = ipaddress.ip_network(reseau.plage)
                self.assertTrue(plage.subnet_of(sous_reseau))
                fixes = services.FIXES[reseau.nom]
                self.assertGreaterEqual(len(fixes), 2)
                for adresse in fixes:
                    self.assertIn(ipaddress.ip_address(adresse), sous_reseau, adresse)
                    self.assertNotIn(ipaddress.ip_address(adresse), plage, adresse)
        # Les adresses que les conteneurs des services demandent sont toutes des fixes.
        docker = faux_docker()
        self.assertEqual(self.demarrer(docker), 0)
        demandees = {
            (reseau, adresse)
            for nom, c in docker.etat["conteneurs"].items()
            for reseau, adresse in c["adresses"].items()
        }
        self.assertEqual(
            demandees,
            {(nom, adresse) for nom, adresses in services.FIXES.items() for adresse in adresses},
        )

    def test_un_reseau_de_la_base_sans_plage_refuse_le_depart(self):
        sans_plage = essai.inspecte(
            "nel3ab-lbp-base", "10.213.63.0/24", None, True, services.OPTIONS_RESEAU
        )
        self.depart_refuse(faux_docker(reseaux={"nel3ab-lbp-base": sans_plage}), "IPAM.Config")

    def test_une_passerelle_notee_par_docker_est_admise(self):
        voulu = self.reseau()
        voulu["IPAM"]["Config"][0]["Gateway"] = "10.213.62.1"
        self.assertEqual(services.ecarts_reseau(voulu, services.JEU), [])
        voulu["IPAM"]["Config"][0]["Gateway"] = "10.213.62.11"
        self.assertNotEqual(services.ecarts_reseau(voulu, services.JEU), [])

    def test_un_reseau_qui_n_est_pas_interne_refuse_le_depart(self):
        self.depart_refuse(
            faux_docker(reseaux={"nel3ab-lbp-jeu": self.reseau(Internal=False)}), "Internal"
        )

    def test_un_reseau_sans_passerelle_isolee_refuse_le_depart(self):
        self.depart_refuse(
            faux_docker(reseaux={"nel3ab-lbp-jeu": self.reseau(Options={})}), "Options"
        )

    def test_un_reseau_avec_une_option_de_plus_refuse_le_depart(self):
        options = {**services.OPTIONS_RESEAU, "com.docker.network.bridge.name": "br-lbp"}
        self.depart_refuse(
            faux_docker(reseaux={"nel3ab-lbp-jeu": self.reseau(Options=options)}), "Options"
        )

    def test_un_reseau_avec_un_autre_sous_reseau_refuse_le_depart(self):
        autre = essai.inspecte(
            "nel3ab-lbp-jeu", "10.213.62.0/24", None, True, services.OPTIONS_RESEAU
        )
        self.depart_refuse(faux_docker(reseaux={"nel3ab-lbp-jeu": autre}), "IPAM.Config")

    def test_un_sous_reseau_deja_route_refuse_avant_toute_creation(self):
        for route, crees in (
            # Un tunnel qui couvre les deux sous-réseaux: aucun réseau créé.
            ({"dst": "10.213.0.0/16", "dev": "tun0", "table": "52"}, []),
            # Une adresse de l'hôte dans celui de la base: le réseau du jeu seul est créé.
            (
                {"type": "local", "dst": "10.213.63.5", "dev": "eno1", "table": "local"},
                ["nel3ab-lbp-jeu"],
            ),
        ):
            with self.subTest(route=route["dst"]):
                docker = faux_docker()
                docker.etat["routes"].append(route)
                self.depart_refuse(docker, "déjà routé")
                self.assertEqual(
                    [a[-1] for a in docker.appels if a[1:3] == ["network", "create"]], crees
                )

    def test_la_route_par_defaut_et_le_reseau_de_la_maison_ne_refusent_rien(self):
        """Le jumeau: les routes de `etat_neuf`, celles d'une machine ordinaire."""
        docker = faux_docker()
        self.assertIn("default", [route["dst"] for route in docker.etat["routes"]])
        self.assertEqual(self.demarrer(docker), 0)

    def test_une_route_illisible_refuse_au_lieu_d_etre_sautee(self):
        docker = faux_docker()
        docker.etat["routes"].append({"dst": "10.213.62.0/33", "dev": "x"})
        self.depart_refuse(docker, "route de l'hôte illisible")

    def test_un_reseau_existant_avec_un_sous_reseau_route_refuse_aussi(self):
        """Un réseau conforme ne dispense pas de lire les routes: un tunnel arrivé depuis."""
        docker = faux_docker(reseaux={"nel3ab-lbp-jeu": self.reseau()})
        docker.etat["routes"].append({"dst": "10.213.62.0/24", "dev": "wg0"})
        self.depart_refuse(docker, "routé par l'hôte")


class Preparation(Essai):
    def refuse_sans_docker(self, motif: str) -> None:
        docker = faux_docker()
        self.assertEqual(self.demarrer(docker), services.REFUS)
        self.assertEqual(docker.appels, [])
        self.assertIn(motif, self.sortie.getvalue())

    def test_un_fichier_manquant_refuse_avant_docker(self):
        (self.r.etat / "refresh" / "db.json").unlink()
        self.refuse_sans_docker("db.json")

    def test_un_lien_a_la_place_du_secret_refuse(self):
        secret = self.r.config / services.MOT_DE_PASSE_POSTGRES
        cible = self.dossier / "ailleurs"
        secret.rename(cible)
        secret.symlink_to(cible)
        self.refuse_sans_docker(services.MOT_DE_PASSE_POSTGRES)

    def test_un_secret_lisible_par_d_autres_refuse(self):
        (self.r.config / services.MOT_DE_PASSE_POSTGRES).chmod(0o644)
        self.refuse_sans_docker("doit être en 600")

    def test_un_autre_binaire_de_rpcn_refuse(self):
        (self.r.figes / "rpcn" / "rpcn").write_bytes(b"autre binaire\n")
        self.refuse_sans_docker("n'est pas le binaire de RPCN")

    def test_les_decisions_3_et_10_sont_dans_les_reglages_verifies(self):
        """Nommées ici, pas lues dans le module: une clé retirée de la liste partirait sinon
        avec son essai."""
        decisions = {
            "ReadOnlyMode": True,
            "EnableDiveIn": False,
            "RegistrationEnabled": False,
            "UseTicketVerification": False,
            "PermitPsnLogin": True,
            "EnforcePatchwork": True,
            "RequiredPatchworkMajorVersion": 2,
            "PrintAuthenticationData": False,
        }
        self.assertEqual({k: services.REGLAGES_REFRESH.get(k) for k in decisions}, decisions)

    def test_chaque_reglage_decide_de_refresh_est_verifie_a_chaque_depart(self):
        chemin = self.r.etat / "refresh" / "refreshGameServer.json"
        for cle, voulu in services.REGLAGES_REFRESH.items():
            with self.subTest(reglage=cle):
                change = {
                    **services.REGLAGES_REFRESH,
                    cle: (not voulu) if isinstance(voulu, bool) else 1,
                }
                chemin.write_text(json.dumps(change), encoding="utf-8")
                self.refuse_sans_docker(cle)
                sans = {k: v for k, v in services.REGLAGES_REFRESH.items() if k != cle}
                chemin.write_text(json.dumps(sans), encoding="utf-8")
                self.refuse_sans_docker(cle)
        # Le jumeau: les réglages décidés, plus ceux que Refresh ajoute de lui-même, passent.
        chemin.write_text(
            json.dumps({**services.REGLAGES_REFRESH, "Version": 26, "MaintenanceMode": False})
        )
        self.assertEqual(self.demarrer(faux_docker()), 0)

    def test_dockerd_absent_refuse_sans_rien_lancer(self):
        docker = faux_docker(dockerd=False)
        self.assertEqual(self.demarrer(docker), services.REFUS)
        self.assertEqual([a[1] for a in docker.appels], ["version"])
        self.assertIn("dockerd ne répond pas", self.sortie.getvalue())

    def test_une_image_absente_fait_echouer_sans_rien_tirer(self):
        docker = faux_docker()
        docker.etat["images"].remove(services.IMAGES["postgres"])
        self.assertEqual(self.demarrer(docker), services.ECHEC)
        self.assertIn("No such image", self.sortie.getvalue())
        self.assertEqual(docker.etat["conteneurs"], {})

    def test_notre_refresh_absent_refuse_avant_tout_conteneur_et_dit_comment_le_construire(self):
        """ADR D84: l'image se construit sur cette machine, aucun registre ne la sert."""
        for depart in (self.demarrer, self.import_demarrer):
            with self.subTest(depart=depart.__name__):
                self.sortie.morceaux.clear()
                docker = faux_docker()
                docker.etat["images"].remove(services.IMAGES["refresh"])
                self.assertEqual(depart(docker), services.REFUS)
                self.assertEqual(docker.lances(), [])
                self.assertEqual(docker.etat["reseaux"], {})
                self.assertIn("notre image de Refresh", self.sortie.getvalue())
                self.assertIn("moteurs.rpcs3.lbp.refresh.construire", self.sortie.getvalue())

    def test_une_image_reconstruite_sous_un_autre_identifiant_dit_le_remede_entier(self):
        """La relecture du 7 décembre 2026: une image reconstruite porte nos étiquettes mais un
        autre identifiant; « la construire » ne suffit pas, il faut reporter l'identifiant."""
        docker = faux_docker()
        docker.etat["images"].remove(services.IMAGES["refresh"])
        autre = "sha256:" + "e" * 64
        docker.etat["images"].append(autre)
        docker.etat["etiquettes"][autre] = dict(services.ETIQUETTES_REFRESH)
        self.assertEqual(self.demarrer(docker), services.REFUS)
        (refus,) = [json.loads(ligne)["refus"] for ligne in self.sortie.getvalue().splitlines()]
        for mot in ("worktree", "manifeste.json", 'IMAGES["refresh"]', "git merge --ff-only"):
            self.assertIn(mot, refus)

    def test_une_autre_image_sous_notre_identifiant_refuse_par_ses_etiquettes(self):
        """Jumeaux: chaque étiquette changée, puis absente, puis aucune; nos étiquettes passent."""
        cas = {
            **{
                f"{cle} changée": {**services.ETIQUETTES_REFRESH, cle: "autre"}
                for cle in services.ETIQUETTES_REFRESH
            },
            "correctif absent": {
                k: v
                for k, v in services.ETIQUETTES_REFRESH.items()
                if k != "nel3ab.refresh.correctif"
            },
            "aucune étiquette": None,
        }
        for nom, etiquettes in cas.items():
            with self.subTest(cas=nom):
                self.sortie.morceaux.clear()
                docker = faux_docker(etiquettes={services.IMAGES["refresh"]: etiquettes})
                self.assertEqual(self.demarrer(docker), services.REFUS)
                self.assertEqual(docker.lances(), [])
                self.assertIn("n'est pas notre Refresh", self.sortie.getvalue())
        self.assertEqual(self.demarrer(faux_docker()), 0)

    def test_les_chiffres_de_l_archive_manquants_ou_mal_formes_refusent_avant_docker(self):
        """Refresh refuserait de démarrer sans eux, mais la sonde ne le dirait qu'après 90 s, et la
        cause ne serait que dans son journal (labo du 7 décembre 2026: 103,5 s, code 11)."""
        chemin = self.r.figes / services.CHIFFRES
        bon = chemin.read_text(encoding="utf-8")
        refuses = {v["nom"]: v["texte"] for v in VECTEURS if not v["accepte"]}
        self.assertGreater(len(refuses), 30)
        cas = {"absent": None, "pas de l'UTF-8": b"\xff\xfe", **refuses}
        for nom, contenu in cas.items():
            with self.subTest(cas=nom):
                self.sortie.morceaux.clear()
                chemin.unlink(missing_ok=True)
                if isinstance(contenu, bytes):
                    chemin.write_bytes(contenu)
                elif contenu is not None:
                    chemin.write_text(contenu, encoding="utf-8")
                docker = faux_docker()
                self.assertEqual(self.demarrer(docker), services.REFUS)
                self.assertEqual(docker.appels, [])
                self.assertIn("importer chiffres", self.sortie.getvalue())
        # La cause est dite, comme Refresh l'aurait écrite dans son journal.
        chemin.write_text(refuses["racine-majuscule"], encoding="utf-8")
        self.sortie.morceaux.clear()
        self.assertEqual(self.demarrer(faux_docker()), services.REFUS)
        self.assertIn("n'est pas un SHA-1 en hexadécimal minuscule", self.sortie.getvalue())
        chemin.unlink(missing_ok=True)
        chemin.symlink_to(self.dossier / "ailleurs.json")
        (self.dossier / "ailleurs.json").write_text(bon, encoding="utf-8")
        self.assertEqual(self.demarrer(faux_docker()), services.REFUS)
        chemin.unlink()
        chemin.write_text(bon, encoding="utf-8")
        docker = faux_docker()
        self.assertEqual(self.demarrer(docker), 0)
        refresh = next(a for a in docker.lances() if "--name=nel3ab-lbp-refresh" in a)
        self.assertIn(f"--volume={chemin}:{services.CHIFFRES_DEDANS}:ro", refresh)
        self.assertIn(f"--env={services.VARIABLE_CHIFFRES}={services.CHIFFRES_DEDANS}", refresh)

    def import_demarrer(self, docker: FauxDocker) -> int:
        horloge = Horloge()
        return services.import_demarrer(
            self.r,
            docker,
            utilisateur="1000:1000",
            attendre=horloge.attendre,
            horloge=horloge,
            maintenant=lambda: 1_796_600_000.0,
        )


class Arreter(Essai):
    def demarre(self) -> FauxDocker:
        docker = faux_docker()
        self.assertEqual(self.demarrer(docker), 0)
        return docker

    def test_l_arret_copie_la_base_entre_rpcn_et_postgres(self):
        docker = self.demarre()
        avant = len(docker.appels)
        self.assertEqual(services.arreter(self.r, docker, maintenant=lambda: 1_796_700_000.0), 0)
        etapes = [
            a[1] if a[1] != "exec" else a[3]
            for a in docker.appels[avant:]
            if a[1] in ("stop", "exec")
        ]
        self.assertEqual(etapes, ["stop", "stop", "pg_dump", "stop"])
        arrets = [a[-1] for a in docker.appels[avant:] if a[1] == "stop"]
        self.assertEqual(arrets, ["nel3ab-lbp-refresh", "nel3ab-lbp-rpcn", "nel3ab-lbp-postgres"])
        copies = list((self.r.etat / "sauvegarde").iterdir())
        self.assertEqual([p.name for p in copies], ["refresh-20261208T032000Z.dump"])
        self.assertEqual(copies[0].read_bytes()[:5], b"PGDMP")
        self.assertEqual(stat.S_IMODE(copies[0].stat().st_mode), 0o600)
        self.assertEqual(docker.etat["conteneurs"], {})
        self.assertEqual(len(list((self.r.etat / "journaux").iterdir())), 3)

    def test_une_copie_ratee_ne_laisse_aucun_fichier_et_arrete_quand_meme(self):
        for copie in ("echec", "vide"):
            with self.subTest(copie=copie):
                docker = self.demarre()
                docker.etat["copie"] = copie
                self.assertEqual(
                    services.arreter(self.r, docker, maintenant=lambda: 1_796_700_000.0),
                    services.ECHEC,
                )
                self.assertEqual(list((self.r.etat / "sauvegarde").iterdir()), [])
                self.assertEqual(docker.etat["conteneurs"], {})

    def test_postgres_deja_arrete_dit_qu_il_n_y_a_pas_de_copie(self):
        docker = self.demarre()
        docker.etat["conteneurs"]["nel3ab-lbp-postgres"]["etat"] = "exited"
        self.assertEqual(
            services.arreter(self.r, docker, maintenant=lambda: 1_796_700_000.0), services.ECHEC
        )
        self.assertIn("aucune copie de la base", self.sortie.getvalue())
        self.assertEqual(docker.etat["conteneurs"], {})

    def test_les_cinq_dernieres_copies_restent(self):
        sauvegarde = self.r.etat / "sauvegarde"
        anciennes = [f"refresh-2026120{j}T000000Z.dump" for j in range(1, 8)]
        for nom in (*anciennes, "a-garder.txt"):
            (sauvegarde / nom).write_bytes(b"PGDMP ancienne")
        docker = self.demarre()
        self.assertEqual(services.arreter(self.r, docker, maintenant=lambda: 1_796_700_000.0), 0)
        self.assertEqual(
            sorted(p.name for p in sauvegarde.iterdir()),
            ["a-garder.txt", *anciennes[3:], "refresh-20261208T032000Z.dump"],
        )

    def arreter_avec_erreurs(self, docker: FauxDocker) -> tuple[int, str]:
        erreurs = io.StringIO()
        with contextlib.redirect_stderr(erreurs):
            code = services.arreter(self.r, docker, maintenant=lambda: 1_796_700_000.0)
        return code, erreurs.getvalue()

    def test_l_arret_retire_le_reseau_du_jeu_apres_postgres_et_garde_celui_de_la_base(self):
        """Services arrêtés, une salle qui part ne trouve plus le réseau (condition 4) et part
        hors ligne d'elle-même. Le départ suivant le recrée."""
        docker = self.demarre()
        avant = len(docker.appels)
        self.assertEqual(self.arreter_avec_erreurs(docker), (0, ""))
        apres = docker.appels[avant:]
        retrait = apres.index(["docker", "network", "rm", "nel3ab-lbp-jeu"])
        self.assertLess(
            apres.index(["docker", "stop", "--timeout=60", "nel3ab-lbp-postgres"]), retrait
        )
        self.assertEqual(sorted(docker.etat["reseaux"]), ["nel3ab-lbp-base"])
        self.assertIn('"reseau_retire": "nel3ab-lbp-jeu"', self.sortie.getvalue())
        self.assertEqual(self.demarrer(docker), 0)
        self.assertEqual(sorted(docker.etat["reseaux"]), ["nel3ab-lbp-base", "nel3ab-lbp-jeu"])

    def test_jumeau_un_porteur_encore_attache_garde_le_reseau_et_l_arret_reussit(self):
        docker = self.demarre()
        docker.etat["conteneurs"]["salle-3-moteur-porteur"] = {
            "etat": "running",
            "etiquettes": {"nel3ab.room": "3"},
            "argv": [],
            "adresses": {"nel3ab-lbp-jeu": "10.213.62.129"},
            "volumes": {},
            "journal": "",
        }
        code, erreurs = self.arreter_avec_erreurs(docker)
        self.assertEqual(code, 0)
        self.assertIn("nel3ab-lbp-jeu reste", erreurs)
        self.assertIn("has active endpoints", erreurs)
        self.assertIn("attachés selon docker network inspect: salle-3-moteur-porteur.", erreurs)
        # Docker 29.3 écrit « exit status 1 » sur une ligne à lui (labo final ter): le message
        # reste une seule ligne du journal de l'unité.
        self.assertIn("id:", erreurs)
        self.assertIn("exit status 1); attachés", erreurs)
        self.assertEqual(erreurs.count("\n"), 1)
        self.assertIn("nel3ab-lbp-jeu", docker.etat["reseaux"])
        # Les services, eux, sont arrêtés et la base copiée.
        self.assertEqual(sorted(docker.etat["conteneurs"]), ["salle-3-moteur-porteur"])
        self.assertEqual(len(list((self.r.etat / "sauvegarde").iterdir())), 1)

    def test_une_reponse_illisible_de_docker_network_inspect_est_dite_telle(self):
        """Ce qui ne se lit pas n'invente aucun nom; un réseau sans conteneur dit « aucun »."""
        for sortie, code, attendu in (
            ("[]", 0, "ne les dit pas (0)"),
            ("pas du json", 0, "ne les dit pas (0)"),
            ('[{"Name": "nel3ab-lbp-jeu"}]', 0, "ne les dit pas (0)"),
            ('[{"Containers": null}]', 0, "ne les dit pas (0)"),
            ("[]", 1, "ne les dit pas (1)"),
            ('[{"Containers": {}}]', 0, "inspect: aucun"),
        ):
            with self.subTest(sortie=sortie, code=code):
                reponse = subprocess.CompletedProcess([], code, sortie, "")
                dit = services.attaches_au_reseau(lambda *_, r=reponse: r, "nel3ab-lbp-jeu")
                self.assertTrue(dit.endswith(attendu), dit)

    def test_import_arreter_pendant_l_unite_garde_le_reseau_sans_le_demander_a_docker(self):
        """Labos finaux bis et ter du 7 décembre 2026: `import-arreter`, lancé pendant que
        l'unité tournait, tentait de retirer le réseau du jeu. Docker refusait (Refresh et
        RPCN y sont attachés), et le message disait qu'une salle « passe la condition 4 »,
        l'état normal d'une unité en marche, comme un état à réparer. Le réseau de l'unité
        reste, sans `docker network rm` ni message d'erreur. Le jumeau: l'unité arrêtée, il
        part (`test_arreter_l_import_garde_les_journaux_et_ne_touche_pas_l_unite`)."""
        docker = self.demarre()
        erreurs = io.StringIO()
        with contextlib.redirect_stderr(erreurs):
            self.assertEqual(services.import_arreter(self.r, docker), 0)
        self.assertNotIn(["docker", "network", "rm", "nel3ab-lbp-jeu"], docker.appels)
        self.assertEqual(erreurs.getvalue(), "")
        self.assertIn("nel3ab-lbp-jeu", docker.etat["reseaux"])
        self.assertIn('"reseau_garde": "nel3ab-lbp-jeu"', self.sortie.getvalue())
        self.assertIn("nel3ab-lbp-refresh", self.sortie.getvalue())

    def test_un_reseau_deja_absent_n_est_ni_retire_ni_dit(self):
        docker = self.demarre()
        del docker.etat["reseaux"]["nel3ab-lbp-jeu"]
        self.assertEqual(self.arreter_avec_erreurs(docker), (0, ""))
        self.assertNotIn(["docker", "network", "rm", "nel3ab-lbp-jeu"], docker.appels)

    def test_dockerd_absent_a_l_arret_echoue(self):
        docker = faux_docker(dockerd=False)
        self.assertEqual(services.arreter(self.r, docker), services.ECHEC)


def sans_nom_ni_etiquette(argv: list[str]) -> list[str]:
    """Un `docker run` sans ce qui distingue l'import de l'unité: son nom et son étiquette."""
    return [m for m in argv if not m.startswith(("--name=", "--label="))]


class Import(Essai):
    """Les commandes `import-*` qu'outils.json nomme: les conteneurs propres à l'import."""

    def import_demarrer(self, docker: FauxDocker) -> int:
        horloge = Horloge()
        return services.import_demarrer(
            self.r,
            docker,
            utilisateur="1000:1000",
            attendre=horloge.attendre,
            horloge=horloge,
            maintenant=lambda: 1_796_600_000.0 + horloge.t,
        )

    def test_les_conteneurs_de_l_import_sont_ceux_de_l_unite_sous_d_autres_noms(self):
        """Mêmes images, mêmes options, mêmes dossiers de production, mêmes réseaux et mêmes
        adresses que `demarrer`; ni RPCN, ni sonde, ni synchronisation des comptes."""
        unite = faux_docker()
        self.assertEqual(self.demarrer(unite), 0)
        docker = faux_docker()
        self.assertEqual(self.import_demarrer(docker), 0)
        lances = docker.lances()
        self.assertEqual(
            [nom_lance(a) for a in lances],
            ["nel3ab-lbp-import-postgres", "nel3ab-lbp-import-refresh"],
        )
        par_nom = {nom_lance(a): a for a in unite.lances()}
        # Le seul écart voulu: les chiffres de l'archive (ADR D84), au seul Refresh de l'unité.
        chiffres = [
            f"--volume={self.r.figes / services.CHIFFRES}:{services.CHIFFRES_DEDANS}:ro",
            f"--env={services.VARIABLE_CHIFFRES}={services.CHIFFRES_DEDANS}",
        ]
        for option in chiffres:
            self.assertIn(option, par_nom["nel3ab-lbp-refresh"])
        for argv, service in zip(
            lances, ("nel3ab-lbp-postgres", "nel3ab-lbp-refresh"), strict=True
        ):
            with self.subTest(service=service):
                self.assertEqual(
                    sans_nom_ni_etiquette(argv),
                    [m for m in sans_nom_ni_etiquette(par_nom[service]) if m not in chiffres],
                )
                self.assertIn("--label=nel3ab.lbp=import", argv)
                self.assertFalse(any(services.VARIABLE_CHIFFRES in m for m in argv))
        self.assertEqual(
            {n: c["adresses"] for n, c in docker.etat["conteneurs"].items()},
            {
                "nel3ab-lbp-import-postgres": {"nel3ab-lbp-base": "10.213.63.10"},
                "nel3ab-lbp-import-refresh": {
                    "nel3ab-lbp-jeu": "10.213.62.11",
                    "nel3ab-lbp-base": "10.213.63.11",
                },
            },
        )
        # PostgreSQL répond avant que Refresh parte, sur le conteneur de l'import.
        appels = docker.appels
        refresh = indice(appels, lambda a: "--name=nel3ab-lbp-import-refresh" in a)
        prets = [i for i, a in enumerate(appels) if "pg_isready" in a]
        self.assertTrue(prets and max(prets) < refresh)
        self.assertTrue(all(appels[i][2] == "nel3ab-lbp-import-postgres" for i in prets))
        self.assertFalse(any(a[1:2] == ["-B"] for a in appels), "aucune synchronisation")
        self.assertFalse(any("--label=nel3ab.lbp=sonde" in a for a in appels))

    def test_l_import_refuse_tant_qu_un_service_de_l_unite_tourne(self):
        """Deux PostgreSQL sur le même dossier de données: refusé avant tout conteneur."""
        docker = faux_docker()
        self.assertEqual(self.demarrer(docker), 0)
        avant = len(docker.lances())
        for nom, appel in (
            ("import-demarrer", lambda: self.import_demarrer(docker)),
            (
                "import-redemarrer-refresh",
                lambda: services.import_redemarrer_refresh(self.r, docker),
            ),
        ):
            with self.subTest(commande=nom):
                self.assertEqual(appel(), services.REFUS)
                self.assertIn("les services de l'unité tournent", self.sortie.getvalue())
        self.assertEqual(len(docker.lances()), avant)
        self.assertFalse(any(a[1] == "restart" for a in docker.appels))
        # Le jumeau: l'unité arrêtée, l'import part.
        self.assertEqual(services.arreter(self.r, docker, maintenant=lambda: 1_796_700_000.0), 0)
        self.assertEqual(self.import_demarrer(docker), 0)

    def test_l_unite_refuse_tant_que_l_import_tourne(self):
        docker = faux_docker()
        self.assertEqual(self.import_demarrer(docker), 0)
        self.assertEqual(self.demarrer(docker), services.REFUS)
        self.assertIn("l'import des niveaux tourne", self.sortie.getvalue())
        self.assertEqual(
            sorted(docker.etat["conteneurs"]),
            ["nel3ab-lbp-import-postgres", "nel3ab-lbp-import-refresh"],
        )
        # Le jumeau: l'import arrêté, l'unité part.
        self.assertEqual(services.import_arreter(self.r, docker), 0)
        self.assertEqual(self.demarrer(docker), 0)

    def test_redemarrer_le_refresh_de_l_import_garde_le_conteneur_et_sa_base(self):
        docker = faux_docker()
        self.assertEqual(services.import_redemarrer_refresh(self.r, docker), services.REFUS)
        self.assertIn("l'import ne tourne pas", self.sortie.getvalue())
        self.assertEqual(self.import_demarrer(docker), 0)
        self.assertEqual(services.import_redemarrer_refresh(self.r, docker), 0)
        self.assertEqual(docker.etat["redemarrages"], ["nel3ab-lbp-import-refresh"])
        self.assertEqual(docker.etat["conteneurs"]["nel3ab-lbp-import-postgres"]["etat"], "running")

    def test_arreter_l_import_garde_les_journaux_et_ne_touche_pas_l_unite(self):
        docker = faux_docker()
        self.assertEqual(self.import_demarrer(docker), 0)
        self.assertEqual(services.import_arreter(self.r, docker, lambda: 1_796_700_000.0), 0)
        arrets = [a[-1] for a in docker.appels if a[1] == "stop"]
        self.assertEqual(arrets, ["nel3ab-lbp-import-refresh", "nel3ab-lbp-import-postgres"])
        self.assertEqual(docker.etat["conteneurs"], {})
        journaux = sorted(p.name for p in (self.r.etat / "journaux").iterdir())
        self.assertEqual(
            journaux,
            [
                "nel3ab-lbp-import-postgres-20261208T032000Z.log",
                "nel3ab-lbp-import-refresh-20261208T032000Z.log",
            ],
        )
        # Le réseau du jeu part avec l'import, celui de la base reste.
        self.assertEqual(sorted(docker.etat["reseaux"]), ["nel3ab-lbp-base"])
        # Le jumeau: rien à arrêter, rien d'échoué.
        self.assertEqual(services.import_arreter(self.r, docker), 0)

    def test_chaque_commande_d_outils_json_est_une_action_des_services(self):
        """`preparer.COMMANDES_IMPORT` nomme quatre actions que ce module accepte."""
        self.assertEqual(len(preparer.COMMANDES_IMPORT), 4)
        self.assertLessEqual(set(preparer.COMMANDES_IMPORT.values()), set(services.ACTIONS))

    def test_le_controle_de_l_import_refuse_tant_que_l_unite_tourne(self):
        """`import-verifier`, le premier geste de l'import: l'unité qui tourne, un refus (10)
        qui la nomme, sans rien lancer. Le jumeau: l'unité arrêtée, 0, toujours sans rien
        lancer; la commande ne fait que regarder."""
        docker = faux_docker()
        self.assertEqual(self.demarrer(docker), 0)
        avant = len(docker.lances())
        self.assertEqual(services.import_verifier(self.r, docker), services.REFUS)
        self.assertIn("les services de l'unité tournent", self.sortie.getvalue())
        self.assertEqual(len(docker.lances()), avant)
        self.assertEqual(services.arreter(self.r, docker), 0)
        avant = len(docker.appels)
        self.assertEqual(services.import_verifier(self.r, docker), 0)
        self.assertEqual(
            {tuple(a[:2]) for a in docker.appels[avant:]}, {("docker", "version"), ("docker", "ps")}
        )


class Sauvegarder(Essai):
    """La copie de la base sans rien arrêter, pour la copie NAS tant que l'unité tourne."""

    def test_une_copie_sans_rien_arreter_avec_la_retention_de_l_arret(self):
        sauvegarde = self.r.etat / "sauvegarde"
        anciennes = [f"refresh-2026120{j}T000000Z.dump" for j in range(1, 8)]
        for nom in anciennes:
            (sauvegarde / nom).write_bytes(b"PGDMP ancienne")
        docker = faux_docker()
        self.assertEqual(self.demarrer(docker), 0)
        avant = len(docker.appels)
        self.assertEqual(services.sauvegarder(self.r, docker, lambda: 1_796_700_000.0), 0)
        apres = docker.appels[avant:]
        self.assertFalse(any(a[1] in ("stop", "rm", "restart", "run") for a in apres), apres)
        self.assertEqual(
            {n: c["etat"] for n, c in docker.etat["conteneurs"].items()},
            dict.fromkeys(
                ("nel3ab-lbp-postgres", "nel3ab-lbp-refresh", "nel3ab-lbp-rpcn"), "running"
            ),
        )
        self.assertEqual(
            sorted(p.name for p in sauvegarde.iterdir()),
            [*anciennes[3:], "refresh-20261208T032000Z.dump"],
        )
        copie = sauvegarde / "refresh-20261208T032000Z.dump"
        self.assertEqual(copie.read_bytes()[:5], b"PGDMP")
        self.assertEqual(stat.S_IMODE(copie.stat().st_mode), 0o600)

    def test_la_copie_neuve_reste_meme_quand_d_autres_portent_un_nom_plus_recent(self):
        """Une horloge reculée par NTP, ou des copies posées à la main: cinq copies au nom
        plus récent que la neuve. La neuve reste, avec les quatre plus récentes des autres."""
        sauvegarde = self.r.etat / "sauvegarde"
        futures = [f"refresh-20261207T1{h}0000Z.dump" for h in range(5)]
        for nom in futures:
            (sauvegarde / nom).write_bytes(b"PGDMP future")
        docker = faux_docker()
        self.assertEqual(self.demarrer(docker), 0)
        avant_l_heure = 1_796_635_800.0  # 2026-12-07T09:30:00Z
        self.assertEqual(services.sauvegarder(self.r, docker, lambda: avant_l_heure), 0)
        neuve = "refresh-20261207T093000Z.dump"
        self.assertEqual(sorted(p.name for p in sauvegarde.iterdir()), [neuve, *futures[1:]])
        self.assertEqual((sauvegarde / neuve).read_bytes()[:5], b"PGDMP")
        self.assertIn(f'"copie": "{sauvegarde / neuve}"', self.sortie.getvalue())

    def test_jumeaux_une_copie_ratee_ou_sans_postgres_ne_laisse_rien_et_echoue(self):
        sauvegarde = self.r.etat / "sauvegarde"
        for nom, docker in (
            ("pg_dump en échec", faux_docker(copie="echec")),
            ("pg_dump vide", faux_docker(copie="vide")),
            ("unité arrêtée", faux_docker()),
        ):
            with self.subTest(cas=nom):
                if nom != "unité arrêtée":
                    self.assertEqual(self.demarrer(docker), 0)
                self.assertEqual(
                    services.sauvegarder(self.r, docker, lambda: 1_796_700_000.0), services.ECHEC
                )
                self.assertEqual(list(sauvegarde.iterdir()), [])
        self.assertIn("ne tourne pas: aucune copie de la base", self.sortie.getvalue())


class Sonde(unittest.TestCase):
    """Le texte de la sonde, exécuté pour de vrai, contre un HTTP et une prise TCP locaux."""

    def serveur(self, corps: bytes) -> str:
        class Gestion(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200 if self.path == "/api/v3/instance" else 404)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(corps)

            def log_message(self, *_args):
                return None

        serveur = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Gestion)
        threading.Thread(target=serveur.serve_forever, daemon=True).start()
        self.addCleanup(serveur.server_close)
        self.addCleanup(serveur.shutdown)
        return f"http://127.0.0.1:{serveur.server_address[1]}/api/v3/instance"

    def prise(self, ecoute: bool) -> int:
        prise = socket.socket()
        prise.bind(("127.0.0.1", 0))
        if ecoute:
            prise.listen()
        self.addCleanup(prise.close)
        return prise.getsockname()[1]

    def sonder(self, url: str, port: int) -> subprocess.CompletedProcess:
        return subprocess.run(  # noqa: S603 -- l'interpréteur système et le texte de la sonde
            ["/usr/bin/python3", "-I", "-c", services.SONDE, url, "127.0.0.1", str(port), "2"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def test_refresh_et_rpcn_qui_repondent(self):
        fini = self.sonder(self.serveur(b'{"success":true,"data":{}}'), self.prise(True))
        self.assertEqual(fini.returncode, 0, fini.stdout + fini.stderr)
        self.assertEqual(fini.stdout, "refresh répond\nrpcn répond\n")

    def test_un_refresh_qui_repond_sans_succes_n_est_pas_pret(self):
        fini = self.sonder(self.serveur(b'{"success":false}'), self.prise(True))
        self.assertEqual(fini.returncode, 3, fini.stdout + fini.stderr)
        self.assertIn("refresh ne répond pas", fini.stdout)

    def test_un_refresh_qui_repond_autre_chose_que_du_json_n_est_pas_pret(self):
        fini = self.sonder(self.serveur(b"<html>502</html>"), self.prise(True))
        self.assertEqual(fini.returncode, 3, fini.stdout + fini.stderr)

    def test_un_rpcn_qui_n_ecoute_pas(self):
        fini = self.sonder(self.serveur(b'{"success":true}'), self.prise(False))
        self.assertEqual(fini.returncode, 4, fini.stdout + fini.stderr)
        self.assertIn("rpcn ne répond pas", fini.stdout)


class Unite(unittest.TestCase):
    """`deploy/nel3ab-lbp.service`, lue comme systemd la lirait, comparée à ce module."""

    def setUp(self):
        self.lignes = {}
        section = None
        for ligne in (DEPOT / "deploy/nel3ab-lbp.service").read_text(encoding="utf-8").splitlines():
            if ligne.startswith("["):
                section = ligne.strip("[]")
            elif "=" in ligne and not ligne.startswith("#"):
                cle, _, valeur = ligne.partition("=")
                self.lignes.setdefault((section, cle), []).append(valeur)
        self.salle = {}
        for ligne in (
            (DEPOT / "deploy/nel3ab-worker@.service").read_text(encoding="utf-8").splitlines()
        ):
            cle, egal, valeur = ligne.partition("=")
            if egal and not ligne.startswith("#"):
                self.salle.setdefault(cle, valeur)

    def valeur(self, section: str, cle: str) -> str:
        valeurs = self.lignes[(section, cle)]
        self.assertEqual(len(valeurs), 1, cle)
        return valeurs[0]

    def test_l_unite_lance_ce_module_depuis_l_arbre_principal_sous_le_compte_des_salles(self):
        self.assertEqual(self.valeur("Service", "User"), self.salle["User"])
        self.assertEqual(
            self.valeur("Service", "WorkingDirectory"),
            str(Path(self.salle["WorkingDirectory"]).parent),
        )
        for cle, action in (
            ("ExecStart", "demarrer"),
            ("ExecStop", "arreter"),
            ("ExecStopPost", "nettoyer"),
        ):
            self.assertEqual(
                self.valeur("Service", cle).split(),
                ["/usr/bin/python3", "-B", "-m", "moteurs.rpcs3.lbp.services", action],
            )
        self.assertEqual(self.valeur("Service", "Type"), "oneshot")
        self.assertEqual(self.valeur("Service", "RemainAfterExit"), "yes")

    def test_le_code_des_comptes_rates_est_un_succes_pour_systemd_et_lui_seul(self):
        self.assertEqual(self.valeur("Service", "SuccessExitStatus"), str(services.SANS_COMPTES))
        self.assertNotIn(services.SANS_COMPTES, (services.REFUS, services.ECHEC, 1, 2))

    def test_docker_avant_et_apres_et_au_demarrage_de_la_machine(self):
        self.assertEqual(self.valeur("Unit", "Requires"), "docker.service")
        self.assertIn("docker.service", self.valeur("Unit", "After").split())
        self.assertEqual(self.valeur("Install", "WantedBy"), "multi-user.target")

    def test_la_synchronisation_couvre_deux_fois_un_premier_passage_du_tailnet(self):
        """Le labo final du 7 décembre 2026: 23 membres au tailnet, 3 s par compte créé, et la
        synchronisation fait deux recherches `users/name` par personne neuve, 29 au plus par
        fenêtre de 181 s. Une estimation, pas une mesure: la borne en garde le double, pour le
        redémarrage de Refresh qui suit et ce que l'estimation ignore."""
        membres, par_compte = 23, 3.0
        attentes = math.ceil(2 * membres / comptes.RECHERCHES_PERMISES) - 1
        estime = attentes * (comptes.FENETRE_S + comptes.MARGE_S) + membres * par_compte
        self.assertGreater(services.SYNCHRONISATION_S, 2 * estime)

    def test_les_delais_de_l_unite_couvrent_ceux_du_module(self):
        depart = (
            services.ATTENTE_VERROU_S
            + services.ATTENTE_POSTGRES_S
            + services.ATTENTE_SONDE_S
            + 60
            + 3 * 120
            + services.SYNCHRONISATION_S
        )
        self.assertGreater(int(self.valeur("Service", "TimeoutStartSec")), depart)
        arret = (
            services.ATTENTE_VERROU_S
            + sum(s.arret_s for s in services.SERVICES)
            + services.COPIE_S
            + services.RETRAIT_RESEAU_S
        )
        self.assertGreater(int(self.valeur("Service", "TimeoutStopSec")), arret)


class CommeLUnite(unittest.TestCase):
    """Le vrai module par `python3 -m`, depuis une copie, le faux docker en tête du PATH."""

    def setUp(self):
        self.dossier = Path(tempfile.mkdtemp(prefix="lbp-unite-"))
        self.addCleanup(shutil.rmtree, self.dossier, True)
        self.depot = self.dossier / "depot"
        for relatif in (
            "moteurs/__init__.py",
            "moteurs/rpcs3/__init__.py",
            "moteurs/rpcs3/lbp/__init__.py",
            "moteurs/rpcs3/lbp/services.py",
            "moteurs/rpcs3/lbp/signaux.py",
        ):
            (self.depot / relatif).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(DEPOT / relatif, self.depot / relatif)
        copie = self.depot / "moteurs/rpcs3/lbp/services.py"
        texte = copie.read_text(encoding="utf-8")
        self.assertEqual(texte.count(services.RPCN_FICHIERS["rpcn"]), 1)
        copie.write_text(texte.replace(services.RPCN_FICHIERS["rpcn"], EMPREINTE_FAUX_BINAIRE))
        self.maison = self.dossier / "maison"
        preparer_racines(self.dossier)
        etat = etat_docker()
        self.env = {
            **essai.ecrire_programmes(self.dossier / "faux", etat),
            "HOME": str(self.maison),
        }
        self.recu = self.dossier / "recu.json"

    def lancer(self, action: str) -> subprocess.CompletedProcess:
        return subprocess.run(  # noqa: S603 -- l'interpréteur système et le module copié
            ["/usr/bin/python3", "-B", "-m", "moteurs.rpcs3.lbp.services", action],
            cwd=self.depot,
            env={**self.env, "NEL3AB_LBP_RECU": str(self.recu)},
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    def test_demarrer_puis_arreter_comme_l_unite(self):
        comptes = self.depot / "moteurs/rpcs3/lbp/comptes.py"
        comptes.write_text(
            "import json, os, sys\n"
            "recu = {'argv': sys.argv[1:], 'cwd': os.getcwd(), 'python': sys.executable}\n"
            "with open(os.environ['NEL3AB_LBP_RECU'], 'w') as f:\n"
            "    json.dump(recu, f)\n",
            encoding="utf-8",
        )
        fini = self.lancer("demarrer")
        self.assertEqual(fini.returncode, 0, fini.stdout + fini.stderr)
        recu = json.loads(self.recu.read_text(encoding="utf-8"))
        self.assertEqual(
            recu, {"argv": ["synchroniser"], "cwd": str(self.depot), "python": "/usr/bin/python3"}
        )
        etat = essai.lire_etat(self.env)
        self.assertEqual({c["etat"] for c in etat["conteneurs"].values()}, {"running"})
        fini = self.lancer("arreter")
        self.assertEqual(fini.returncode, 0, fini.stdout + fini.stderr)
        copies = list((self.maison / ".local/state/nel3ab/lbp/sauvegarde").iterdir())
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].read_bytes()[:5], b"PGDMP")
        self.assertEqual(essai.lire_etat(self.env)["conteneurs"], {})

    def test_sans_le_module_des_comptes_les_services_tournent_et_le_depart_rend_12(self):
        self.assertFalse((self.depot / "moteurs/rpcs3/lbp/comptes.py").exists())
        fini = self.lancer("demarrer")
        self.assertEqual(fini.returncode, services.SANS_COMPTES, fini.stdout + fini.stderr)
        self.assertIn("No module named moteurs.rpcs3.lbp.comptes", fini.stderr)
        self.assertIn("synchronisation échouée (1)", fini.stdout)
        self.assertEqual(len(essai.lire_etat(self.env)["conteneurs"]), 3)


if __name__ == "__main__":
    unittest.main()
