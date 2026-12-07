"""Le porteur du socle (ADR D81): le conteneur qui tient l'espace réseau d'un moteur.

Chaque essai fait tourner le VRAI `serve` contre un dockerd d'essai aussi strict que le
vrai sur ce qui compte ici (`essai.Dockerd`): un moteur ne rejoint que l'espace réseau
d'un conteneur EN MARCHE, `ip route add` exige NET_ADMIN, `stop` et `rm` d'un absent
échouent. Ce que ces essais ne prouvent pas: que Docker 29.3 accepte cette commande, que
le `docker exec` du porteur ait NET_ADMIN, ni que RPCS3 trouve sa route. Le labo final
le prouve, sur une copie figée de la branche.

Une fonction nouvelle n'a pas d'« ancien code » qui échoue pour la bonne raison: chaque
essai nomme le mutant du nouveau code qu'il voit rouge (proposition, section 7).
"""

import contextlib
import fcntl
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from moteurs.socle import essai, lancement, salle
from moteurs.socle.lancement import ROOM_LABEL, ROOM_LOCK, EngineLaunch, Porteur

IMAGE = "busybox@sha256:" + "dc2d74b2" * 8
RESEAU = "nel3ab-lbp-jeu"
PORTEUR = Porteur(RESEAU, IMAGE)
MOTEUR = "nel3ab-switch-room-switch-essai"
NOM_DU_PORTEUR = f"{MOTEUR}-porteur"


def plan(porteur: Porteur | None = PORTEUR) -> EngineLaunch:
    return EngineLaunch([], [], ["moteur"], 4, porteur=porteur)


class Salle:
    """Une salle d'essai: son dossier runtime (salles/<n>/room-switch-essai), son
    emplacement, et `serve` lancé contre un dockerd d'essai."""

    def __init__(self, racine: Path, numero: int = 1, jeton: str = "room-switch-essai") -> None:
        self.racine = racine
        self.pads = racine / "salles" / str(numero) / jeton
        self.pads.mkdir(parents=True)
        self.slot = racine / "state" / "slot"
        self.slot.mkdir(parents=True, exist_ok=True)

    @property
    def racine_de_salle(self) -> Path:
        return self.pads.parent

    def servir(
        self, docker: essai.Dockerd, launch: EngineLaunch
    ) -> tuple[BaseException | None, str]:
        """`serve` jusqu'à sa fin: stdin fermé, la salle s'arrête au premier tour. L'erreur
        levée, ou None, et ce que la salle a écrit sur sa sortie d'erreur."""
        vrai_stat = os.stat

        def faux_stat(chemin, *args, **options):
            if chemin == "/dev/dri/renderD128":
                return SimpleNamespace(st_gid=44)
            return vrai_stat(chemin, *args, **options)

        lecture, ecriture = os.pipe()
        os.close(ecriture)
        config = {"image": "sha256:essai", "engine": str(self.racine)}
        erreurs = io.StringIO()
        with (
            os.fdopen(lecture) as entree,
            patch.object(subprocess, "run", docker.run),
            patch.object(subprocess, "Popen", docker.popen),
            patch.object(salle.os, "stat", faux_stat),
            patch.object(sys, "stdin", entree),
            contextlib.redirect_stderr(erreurs),
        ):
            try:
                salle.serve(
                    config, self.racine / "jeu.iso", self.slot, self.pads, launch, lambda s: None
                )
            except Exception as erreur:
                return erreur, erreurs.getvalue()
        return None, erreurs.getvalue()


def docker_run(docker: essai.Dockerd, nom: str) -> list[str]:
    (argv,) = [a for a in docker.commandes("run") if a[a.index("--name") + 1] == nom]
    return argv


def bon_reseau() -> essai.Dockerd:
    return essai.Dockerd({RESEAU: essai.reseau_inspecte(RESEAU)})


class Ordre(unittest.TestCase):
    """Où le porteur part, et où il s'arrête."""

    def test_sans_porteur_le_moteur_garde_network_none_et_rien_n_est_inspecte(self):
        """Mutant a (serve met le porteur à toute salle): toute salle sans porteur garde
        `--network none`, sans lire aucun réseau ni lancer aucun porteur."""
        with tempfile.TemporaryDirectory() as temporaire:
            docker = bon_reseau()
            erreur, _ = Salle(Path(temporaire)).servir(docker, plan(None))
            self.assertIsNone(erreur)
            moteur = docker_run(docker, MOTEUR)
            self.assertEqual(moteur[moteur.index("--network") + 1], "none")
            self.assertEqual([a for a in docker.appels if "network" in a[1:2]], [])
            self.assertEqual(
                [a[a.index("--name") + 1] for a in docker.commandes("run")],
                [f"{MOTEUR}-pads", MOTEUR],
            )

    def test_le_porteur_part_apres_les_manettes_juste_avant_le_moteur(self):
        with tempfile.TemporaryDirectory() as temporaire:
            ici = Salle(Path(temporaire))
            docker = bon_reseau()
            erreur, sortie = ici.servir(docker, plan())
            self.assertIsNone(erreur)
            self.assertEqual(sortie, "")
            resume = [
                (a[1], a[a.index("--name") + 1] if "--name" in a else a[-1])
                if a[1] in ("run", "stop", "rm")
                else tuple(a[1:3])
                for a in docker.appels
                if a[1] in ("run", "stop", "rm", "network", "ps")
                or a[1:3] == ["exec", NOM_DU_PORTEUR]
            ]
            self.assertEqual(
                resume,
                [
                    # Avant room_held: la seule lecture d'un départ qui serait refusé.
                    ("network", "inspect"),
                    ("ps", "--all"),
                    ("run", f"{MOTEUR}-pads"),
                    ("run", NOM_DU_PORTEUR),
                    ("exec", NOM_DU_PORTEUR),
                    ("run", MOTEUR),
                    ("stop", MOTEUR),
                    ("rm", MOTEUR),
                    ("stop", NOM_DU_PORTEUR),
                    ("rm", NOM_DU_PORTEUR),
                    ("stop", f"{MOTEUR}-pads"),
                    ("rm", f"{MOTEUR}-pads"),
                ],
            )
            self.assertEqual(
                docker_run(docker, NOM_DU_PORTEUR),
                [
                    "docker",
                    "run",
                    "-d",
                    "--init",
                    "--pull=never",
                    "--name",
                    NOM_DU_PORTEUR,
                    "--label",
                    f"{ROOM_LABEL}={ici.racine_de_salle}",
                    "--network",
                    RESEAU,
                    "--cap-drop=ALL",
                    "--cap-add=NET_ADMIN",
                    "--security-opt=no-new-privileges",
                    "--pids-limit=16",
                    "--memory=32m",
                    IMAGE,
                    "sleep",
                    "2147483647",
                ],
            )
            self.assertIn(
                [
                    "docker",
                    "exec",
                    NOM_DU_PORTEUR,
                    "ip",
                    "route",
                    "add",
                    "8.8.8.8/32",
                    "dev",
                    "eth0",
                ],
                docker.appels,
            )
            moteur = docker_run(docker, MOTEUR)
            self.assertEqual(moteur[moteur.index("--network") + 1], f"container:{NOM_DU_PORTEUR}")
            self.assertEqual(moteur.count("--network"), 1)
            # Le moteur garde ses limites: aucun droit, aucune route à lui.
            self.assertIn("--cap-drop=ALL", moteur)
            self.assertFalse(any(a.startswith("--cap-add") for a in moteur))
            self.assertEqual(docker.conteneurs, {})

    def test_le_porteur_est_retire_quand_le_moteur_ne_part_pas(self):
        """Le moteur créé puis refusé au départ: le porteur et les manettes partent quand
        même, et le verrou de la salle est rendu."""
        with tempfile.TemporaryDirectory() as temporaire:
            ici = Salle(Path(temporaire))
            docker = bon_reseau()
            docker.echecs[("run", MOTEUR)] = 125
            erreur, _ = ici.servir(docker, plan())
            self.assertIsInstance(erreur, subprocess.CalledProcessError)
            self.assertNotIn(NOM_DU_PORTEUR, docker.conteneurs)
            self.assertNotIn(f"{MOTEUR}-pads", docker.conteneurs)
            self.assertTrue(verrou_libre(ici.racine_de_salle))

    def test_une_route_refusee_arrete_le_depart_et_retire_le_porteur(self):
        with tempfile.TemporaryDirectory() as temporaire:
            docker = bon_reseau()
            docker.echecs[("exec", NOM_DU_PORTEUR)] = 2
            erreur, _ = Salle(Path(temporaire)).servir(docker, plan())
            self.assertIsInstance(erreur, subprocess.CalledProcessError)
            self.assertEqual(erreur.cmd[1:3], ["exec", NOM_DU_PORTEUR])
            self.assertEqual([a for a in docker.commandes("run") if MOTEUR in a[-3:]], [])
            self.assertNotIn(MOTEUR, docker.conteneurs)
            self.assertNotIn(NOM_DU_PORTEUR, docker.conteneurs)

    def test_un_porteur_qui_ne_s_arrete_pas_est_dit_sans_lever(self):
        """`retirer_le_porteur` ne lève jamais: la salle finit sans erreur, ses manettes
        partent, son verrou est rendu, et la sortie d'erreur nomme le porteur resté."""
        with tempfile.TemporaryDirectory() as temporaire:
            ici = Salle(Path(temporaire))
            docker = bon_reseau()
            docker.echecs[("stop", NOM_DU_PORTEUR)] = 1
            erreur, sortie = ici.servir(docker, plan())
            self.assertIsNone(erreur)
            (ligne,) = [json.loads(un) for un in sortie.splitlines()]
            self.assertEqual(ligne["porteur_non_retire"], NOM_DU_PORTEUR)
            self.assertIn("stop: 1", ligne["raison"])
            self.assertNotIn(f"{MOTEUR}-pads", docker.conteneurs)
            self.assertTrue(verrou_libre(ici.racine_de_salle))
            # Le jumeau: il reste, comme Docker le garderait, pour le départ suivant.
            self.assertIn(NOM_DU_PORTEUR, docker.conteneurs)


def verrou_libre(racine: Path) -> bool:
    with (racine / ROOM_LOCK).open("a") as verrou:
        try:
            fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        fcntl.flock(verrou, fcntl.LOCK_UN)
        return True


class Reseau(unittest.TestCase):
    """Mutant j (vérification retirée de `serve`): un réseau qui n'est pas interne et
    isolé refuse le départ avant tout `docker run`."""

    def test_un_reseau_ouvert_absent_ou_non_isole_refuse_avant_tout_docker_run(self):
        for nom, reseaux, raison in (
            ("absent", {}, lancement.RESEAU_ABSENT),
            (
                "ouvert",
                {RESEAU: essai.reseau_inspecte(RESEAU, interne=False)},
                lancement.RESEAU_OUVERT,
            ),
            (
                "passerelle ordinaire",
                {RESEAU: essai.reseau_inspecte(RESEAU, passerelle=None)},
                lancement.RESEAU_NON_ISOLE,
            ),
            (
                "passerelle routée",
                {RESEAU: essai.reseau_inspecte(RESEAU, passerelle="routed")},
                lancement.RESEAU_NON_ISOLE,
            ),
        ):
            with self.subTest(reseau=nom), tempfile.TemporaryDirectory() as temporaire:
                docker = essai.Dockerd(reseaux)
                erreur, _ = Salle(Path(temporaire)).servir(docker, plan())
                self.assertIsInstance(erreur, RuntimeError)
                self.assertIn(raison, str(erreur))
                self.assertEqual(docker.appels, [["docker", "network", "inspect", RESEAU]])

    def test_le_jumeau_un_reseau_interne_et_isole_laisse_partir(self):
        with tempfile.TemporaryDirectory() as temporaire:
            erreur, _ = Salle(Path(temporaire)).servir(bon_reseau(), plan())
            self.assertIsNone(erreur)

    def test_un_porteur_mal_forme_est_refuse_avant_toute_commande(self):
        for nom, porteur in (
            ("image par étiquette", Porteur(RESEAU, "busybox:latest")),
            ("espace d'un autre conteneur", Porteur("container:autre", IMAGE)),
            ("route sans masque", Porteur(RESEAU, IMAGE, "8.8.8.8")),
            ("route IPv6", Porteur(RESEAU, IMAGE, "2001:4860:4860::8888/128")),
            ("route avec une option", Porteur(RESEAU, IMAGE, "8.8.8.8/32 via 10.0.0.1")),
            ("compte en clair", Porteur(RESEAU, IMAGE, compte="Essai-A")),
            ("compte trop court", Porteur(RESEAU, IMAGE, compte="0123abcd")),
            ("compte en majuscules", Porteur(RESEAU, IMAGE, compte="0123ABCD0123ABCD")),
            ("compte avec une option", Porteur(RESEAU, IMAGE, compte="0123abcd0123abcd x=y")),
        ):
            with self.subTest(porteur=nom), tempfile.TemporaryDirectory() as temporaire:
                docker = bon_reseau()
                erreur, _ = Salle(Path(temporaire)).servir(docker, plan(porteur))
                self.assertIsInstance(erreur, ValueError)
                self.assertEqual(docker.appels, [])

    def test_la_reponse_de_docker_est_relue(self):
        """Le nom est relu (inspect accepte un début d'identifiant), et une réponse hors
        de la forme de Docker 29.3 n'est jamais un réseau convenable."""
        bon = json.dumps([essai.reseau_inspecte(RESEAU)])
        for nom, sortie, attendu in (
            ("convenable", bon, None),
            ("autre nom", json.dumps([essai.reseau_inspecte("autre")]), lancement.RESEAU_ILLISIBLE),
            ("objet seul", json.dumps(essai.reseau_inspecte(RESEAU)), lancement.RESEAU_ILLISIBLE),
            (
                "deux réseaux",
                json.dumps([essai.reseau_inspecte(RESEAU)] * 2),
                lancement.RESEAU_ILLISIBLE,
            ),
            ("texte", "Error", lancement.RESEAU_ILLISIBLE),
            (
                "interne en texte",
                bon.replace('"Internal": true', '"Internal": "true"'),
                lancement.RESEAU_OUVERT,
            ),
        ):
            with self.subTest(reponse=nom):
                reponse = subprocess.CompletedProcess([], 0, sortie, "")
                self.assertEqual(lancement.etat_du_reseau(RESEAU, reponse), attendu)
        echec = subprocess.CompletedProcess([], 1, "[]\n", "Error response from daemon\n")
        self.assertEqual(lancement.etat_du_reseau(RESEAU, echec), lancement.RESEAU_ABSENT)


class Verrou(unittest.TestCase):
    """Mutant e (porteur lancé avant `room_held`): un départ refusé par le verrou de la
    salle ne lance aucun conteneur, et le porteur de l'adaptateur vivant reste."""

    def test_un_depart_refuse_par_le_verrou_ne_lance_aucun_porteur(self):
        with tempfile.TemporaryDirectory() as temporaire:
            ici = Salle(Path(temporaire))
            docker = bon_reseau()
            vivant = docker.ajouter(
                lancement.commande_du_porteur(
                    PORTEUR, "nel3ab-switch-room-switch-vivant-porteur", ici.racine_de_salle
                )
            )
            with (ici.racine_de_salle / ROOM_LOCK).open("a") as tenu:
                fcntl.flock(tenu, fcntl.LOCK_EX | fcntl.LOCK_NB)
                erreur, _ = ici.servir(docker, plan())
            self.assertIsInstance(erreur, RuntimeError)
            self.assertIn("Another adapter still runs room", str(erreur))
            self.assertEqual(docker.commandes("run"), [])
            self.assertTrue(vivant.en_marche)
            self.assertIn(vivant.nom, docker.conteneurs)


class Orphelins(unittest.TestCase):
    """Mutant f (`stop_orphans` sans filtre de salle): le porteur laissé par un adaptateur
    tué part au départ suivant de SA salle; celui d'une autre salle reste."""

    def test_le_porteur_d_un_adaptateur_tue_part_et_celui_d_une_autre_salle_reste(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            ici = Salle(racine)
            autre = racine / "salles" / "2"
            autre.mkdir(parents=True)
            docker = bon_reseau()
            tue = docker.ajouter(
                lancement.commande_du_porteur(
                    PORTEUR, "nel3ab-switch-room-switch-tue-porteur", ici.racine_de_salle
                )
            )
            voisin = docker.ajouter(
                lancement.commande_du_porteur(
                    PORTEUR, "nel3ab-switch-room-switch-voisin-porteur", autre
                )
            )
            erreur, sortie = ici.servir(docker, plan())
            self.assertIsNone(erreur)
            self.assertNotIn(tue.nom, docker.conteneurs)
            self.assertIn(["docker", "rm", tue.nom], docker.appels)
            self.assertIn(
                {"orphelins_arretes": [tue.nom]}, [json.loads(un) for un in sortie.splitlines()]
            )
            # Le jumeau: le porteur de la salle 2 n'a reçu aucune commande.
            self.assertTrue(voisin.en_marche)
            self.assertEqual([a for a in docker.appels if voisin.nom in a], [])


class Compte(unittest.TestCase):
    """B4 (labo final bis du 7 décembre 2026): le porteur d'un moteur en ligne porte
    l'étiquette de son compte, que l'adaptateur d'une autre salle lit avant de partir en
    ligne. Le jumeau: un porteur sans compte n'en porte aucune."""

    def test_le_porteur_d_un_compte_porte_son_etiquette_et_les_autres_non(self):
        valeur = "0123abcd4567ef89"
        for compte, attendues in (
            (valeur, {lancement.ROOM_LABEL, lancement.ETIQUETTE_COMPTE}),
            (None, {lancement.ROOM_LABEL}),
        ):
            with self.subTest(compte=compte), tempfile.TemporaryDirectory() as temporaire:
                ici = Salle(Path(temporaire))
                docker = bon_reseau()
                erreur, _ = ici.servir(docker, plan(PORTEUR._replace(compte=compte)))
                self.assertIsNone(erreur)
                (lance,) = [a for a in docker.commandes("run") if NOM_DU_PORTEUR in a]
                etiquettes = dict(
                    lance[n + 1].split("=", 1) for n, v in enumerate(lance) if v == "--label"
                )
                self.assertEqual(set(etiquettes), attendues)
                if compte is not None:
                    self.assertEqual(etiquettes[lancement.ETIQUETTE_COMPTE], valeur)


class Commande(unittest.TestCase):
    def test_le_moteur_rejoint_le_porteur_a_la_place_de_network_none(self):
        args = ["docker", "run", "--network", "none", "--cap-drop=ALL", "image"]
        self.assertEqual(
            lancement.dans_le_porteur(args, "p"),
            ["docker", "run", "--network", "container:p", "--cap-drop=ALL", "image"],
        )
        self.assertEqual(args[3], "none", "la commande d'origine reste telle quelle")

    def test_autre_chose_qu_un_seul_network_none_est_une_faute(self):
        for args in (
            ["docker", "run", "image"],
            ["docker", "run", "--network", "host", "image"],
            ["docker", "run", "--network", "none", "--network", "none", "image"],
            ["docker", "run", "image", "--network"],
        ):
            with self.subTest(args=args), self.assertRaises(RuntimeError):
                lancement.dans_le_porteur(args, "p")


if __name__ == "__main__":
    unittest.main()
