"""L'outil qui installe les contenus d'un titre PS3 dans son partage: chaque refus, et le jumeau.

Sans Docker ni RPCS3: un faux `docker` joue ce que le vrai a fait au labo le
4 décembre 2026 (essais/contenus-ps3), un RPCS3.log et le dossier installé,
sortie 127. Des paquets fabriqués ici, avec l'en-tête en clair des vrais: aucun
essai ne lit ~/roms ni n'écrit sous ~/.local/state/nel3ab.

Ce que ces essais ne prouvent pas: que RPCS3 installe vraiment un paquet (la
preuve du labo), ni qu'un jeu lise ce qui est installé (une partie).
"""

import calendar
import contextlib
import fcntl
import hashlib
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from moteurs.rpcs3 import adaptateur, contenus, essai
from moteurs.rpcs3.essai import (
    ENTETE_DU_JOURNAL,
    REFUS_DE_VERSION,
    SANS_JOURNAL,
    SUCCES,
    FauxDocker,
    paquet,
)
from moteurs.socle.lancement import DEPOT

images = essai.images

#: Les content ID des essais (en-têtes des paquets du propriétaire, lus le 4 décembre 2026).
BO2_DLC = "EP0002-BLES01717_00-CODBLACKOPS2DLC2"
BO2_MAJ = "EP0002-BLES01717_00-CODBLOPS2PATCH09"
BO1_DLC = "EP0002-BLES01031_00-CODBLACKOPSDLC02"
LBP1_DLC = "EP9000-BCES00141_00-PLITTLEBIG000001"
#: Le paquet que le propriétaire a reçu avec les autres et qu'aucune salle n'installe:
#: type de publication 0x0000, content ID d'éditeur EP9000 pour un jeu d'Activision.
FAUX_CORRECTIF = "EP9000-BLES01717_00-GAMEDATA00000000"


def ecrit(chemin: Path, octets: bytes) -> Path:
    chemin.write_bytes(octets)
    return chemin


def licences(racine: Path, *cids: str) -> Path:
    dossier = racine / "licences"
    dossier.mkdir(exist_ok=True)
    for cid in cids:
        (dossier / f"{cid}.rap").write_bytes(bytes(16))
    return dossier


def configuration(racine: Path, **changes) -> dict:
    moteur = racine / "moteur"
    (moteur / "usr/bin").mkdir(parents=True, exist_ok=True)
    (moteur / "usr/bin/rpcs3").write_bytes(b"faux moteur")
    (racine / "state").mkdir(exist_ok=True)
    return {
        "image": "sha256:essai",
        "engine": str(moteur),
        "state": str(racine / "state"),
        "licences": str(licences(racine, BO2_DLC, LBP1_DLC)),
        **changes,
    }


def titre(racine: Path, nom: str = "bles01717") -> Path:
    return racine / "state" / nom


def installer(config: dict, dossier: Path, *paquets: Path, docker: FauxDocker | None = None):
    """`installer` avec un faux docker: (le faux, la sortie JSON lue, l'erreur levée)."""
    docker = FauxDocker() if docker is None else docker
    sortie = io.StringIO()
    erreur = None
    try:
        with contextlib.redirect_stdout(sortie):
            contenus.installer(config, dossier, list(paquets), executer=docker)
    except (contenus.RefusError, contenus.InstallationRateeError, ValueError, OSError) as leve:
        erreur = leve
    lignes = [json.loads(ligne) for ligne in sortie.getvalue().splitlines()]
    return docker, lignes, erreur


def recu(dossier: Path) -> dict:
    return json.loads((dossier / "partage-rpcs3/contenus.json").read_text())


class EnTete(unittest.TestCase):
    def test_un_contenu_de_black_ops_ii_va_dans_le_dossier_de_son_titre(self):
        with tempfile.TemporaryDirectory() as temporaire:
            lu = contenus.lire_entete(paquet(Path(temporaire) / "dlc.pkg"))
        self.assertEqual(
            (lu.content_id, lu.titre, lu.dossier, lu.drm, lu.type_de_contenu),
            (BO2_DLC, "BLES01717", "BLES01717", 2, 4),
        )

    def test_un_contenu_de_littlebigplanet_va_dans_le_dossier_que_son_paquet_nomme(self):
        """Les 49 contenus de LittleBigPlanet du propriétaire nomment BCES00141DLC0
        (métadonnée 0xA); RPCS3 l'a créé au labo, pas BCES00141."""
        with tempfile.TemporaryDirectory() as temporaire:
            lu = contenus.lire_entete(
                paquet(Path(temporaire) / "lbp.pkg", LBP1_DLC, dossier="BCES00141DLC0")
            )
        self.assertEqual((lu.titre, lu.dossier), ("BCES00141", "BCES00141DLC0"))


class Refus(unittest.TestCase):
    """Chaque refus arrive avant toute commande Docker, sans rien créer sous l'état."""

    def refuse(self, construire, message: str, **changes):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = configuration(racine, **changes)
            chemin = construire(racine)
            docker, _lignes, erreur = installer(config, titre(racine), chemin)
            self.assertIsInstance(erreur, contenus.RefusError, erreur)
            self.assertIn(message, str(erreur))
            self.assertEqual(docker.appels, [])
            self.assertEqual(list((racine / "state").iterdir()), [])

    def test_chaque_paquet_refuse_par_son_en_tete(self):
        for nom, construire, message in (
            ("pas un paquet", lambda r: ecrit(r / "x.pkg", b"PK\x03\x04 une archive"), "PKG"),
            (
                "le faux correctif: publication 0x0000",
                lambda r: paquet(r / "fix.pkg", FAUX_CORRECTIF, publication=0, drm=3),
                "0x0000",
            ),
            ("paquet PSP", lambda r: paquet(r / "psp.pkg", plateforme=2), "plateforme"),
            (
                "content ID hors forme",
                lambda r: paquet(r / "x.pkg", "EP0002-BLES01717_00-COURT"),
                "content ID",
            ),
            (
                "taille annoncée fausse",
                lambda r: paquet(r / "x.pkg", taille=1 << 30),
                "taille",
            ),
            ("thème", lambda r: paquet(r / "x.pkg", type_de_contenu=9), "type de contenu 9"),
            ("licence", lambda r: paquet(r / "x.pkg", type_de_contenu=0xB), "type de contenu 11"),
            ("DRM réseau", lambda r: paquet(r / "x.pkg", drm=1), "DRM 1"),
            # Libre (DRM 3), pour que seule l'appartenance au titre le refuse: un contenu
            # payant tomberait aussi sur sa licence, que le dossier ne donne qu'au titre.
            (
                "Black Ops (BLES01031) pour Black Ops II",
                lambda r: paquet(r / "x.pkg", BO1_DLC, drm=3),
                "est un contenu de BLES01031, pas de BLES01717",
            ),
            (
                "dossier d'un autre titre",
                lambda r: paquet(r / "x.pkg", dossier="NPEB00001"),
                "NPEB00001",
            ),
            (
                "dossier qui remonte",
                lambda r: paquet(r / "x.pkg", dossier="../BLES01717"),
                "../BLES01717",
            ),
            (
                "contenu payant sans sa licence",
                lambda r: paquet(r / "x.pkg", "EP0002-BLES01717_00-CODBLACKOPS2DLC3"),
                "CODBLACKOPS2DLC3.rap",
            ),
            (
                "deux-points dans le chemin",
                lambda r: paquet(r / "a:b.pkg"),
                "a:b.pkg",
            ),
        ):
            with self.subTest(refus=nom):
                self.refuse(construire, message)

    def test_un_contenu_payant_sans_dossier_de_licences_est_refuse(self):
        self.refuse(lambda r: paquet(r / "dlc.pkg"), "licences", licences=None)

    def test_un_titre_hors_de_l_etat_ou_en_majuscules_est_refuse(self):
        for nom, dossier in (
            ("hors de l'état", lambda r: r / "ailleurs/bles01717"),
            ("majuscules", lambda r: r / "state/BLES01717"),
            ("pas un titre", lambda r: r / "state/neuve"),
        ):
            with self.subTest(titre=nom), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                docker, _lignes, erreur = installer(
                    configuration(racine), dossier(racine), paquet(racine / "dlc.pkg")
                )
                self.assertIsInstance(erreur, contenus.RefusError, erreur)
                self.assertEqual(docker.appels, [])

    def test_le_jumeau_les_memes_paquets_bien_formes_passent_la_verification(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = configuration(racine)
            lus = contenus.verifier(
                config,
                titre(racine),
                [
                    paquet(racine / "dlc.pkg"),
                    paquet(racine / "maj.pkg", BO2_MAJ, drm=3),
                ],
            )
            self.assertEqual([p.content_id for p in lus], [BO2_DLC, BO2_MAJ])
            lbp = contenus.verifier(
                config,
                titre(racine, "bces00611"),
                [paquet(racine / "lbp.pkg", LBP1_DLC, dossier="BCES00141DLC0")],
            )
            self.assertEqual([p.dossier for p in lbp], ["BCES00141DLC0"])
            self.assertEqual(list((racine / "state").iterdir()), [])


class Installation(unittest.TestCase):
    def test_un_paquet_installe_ecrit_le_recu_que_la_salle_lit(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = configuration(racine)
            chemin = paquet(racine / "dlc.pkg")
            docker, lignes, erreur = installer(config, titre(racine), chemin)
            self.assertIsNone(erreur)
            partage = titre(racine) / "partage-rpcs3"
            lu = recu(titre(racine))
            self.assertEqual(lu["format"], 1)
            self.assertEqual(lu["titre"], "BLES01717")
            (entree,) = lu["contenus"]
            self.assertEqual(entree["content_id"], BO2_DLC)
            self.assertEqual(entree["dossier"], "BLES01717")
            self.assertEqual(entree["drm"], 2)
            self.assertEqual(entree["sha256"], hashlib.sha256(chemin.read_bytes()).hexdigest())
            self.assertEqual(entree["octets"], chemin.stat().st_size)
            self.assertEqual(entree["paquet"], "dlc.pkg")
            self.assertEqual(entree["rpcs3"], "0.0.44-20683-26c0f450")
            self.assertEqual(entree["sortie"], 127)
            self.assertIn("Successfully installed /paquet/paquet.pkg", entree["ligne"])
            self.assertRegex(entree["installe_le"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
            journal = partage / entree["journal"]
            self.assertTrue(journal.is_file() and not journal.is_symlink())
            self.assertIn("Successfully installed", journal.read_text())
            # La salle lit ce reçu tel quel: le format est celui de l'adaptateur.
            self.assertEqual(
                adaptateur.lire_recu(partage, "BLES01717"),
                [adaptateur.Contenu(BO2_DLC, "BLES01717", "BLES01717", 2)],
            )
            self.assertEqual(lignes[-1]["installe"], BO2_DLC)
            # Le dossier de travail de RPCS3 part; les verrous du partage sont rendus.
            self.assertFalse((partage / "installation").exists())
            for nom in ("ecrivain.lock", "lecteurs.lock"):
                with open(partage / nom, "a") as verrou:
                    fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
            (run,) = docker.runs()
            self.verifier_le_conteneur(run, racine, chemin)

    def verifier_le_conteneur(self, argv: list[str], racine: Path, chemin: Path):
        """Le conteneur d'une salle, sans manette ni carte: aucun réseau, aucun privilège,
        le compte de l'hôte, le paquet en lecture seule, le seul dev_hdd0/game du partage."""
        for attendu in (
            "--network",
            "none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pids-limit=512",
        ):
            self.assertIn(attendu, argv)
        # L'outil le retire lui-même (`docker rm --force`), jamais par --rm: un conteneur
        # laissé par une salle tuée doit pouvoir s'arrêter puis se retirer (ADR D55).
        self.assertNotIn("--rm", argv)
        self.assertEqual(argv[argv.index("--user") + 1], f"{os.getuid()}:{os.getgid()}")
        self.assertNotIn("--device", argv)
        self.assertFalse(any(a.startswith("--device") for a in argv))
        volumes = [argv[n + 1] for n, a in enumerate(argv) if a == "-v"]
        partage = racine / "state/bles01717/partage-rpcs3"
        self.assertEqual(
            volumes,
            [
                f"{racine / 'moteur'}:/emulator:ro",
                f"{partage / 'installation'}:/run-data",
                f"{partage / 'game'}:/run-data/home/.config/rpcs3/dev_hdd0/game",
                f"{chemin}:/paquet/paquet.pkg:ro",
            ],
        )
        image = argv.index("sha256:essai")
        self.assertEqual(
            argv[image + 1 :],
            ["/emulator/usr/bin/rpcs3", "--headless", "--installpkg", "/paquet/paquet.pkg"],
        )

    def test_rpcs3_refuse_la_mise_a_jour_sans_la_precedente(self):
        """La 1.19 de Black Ops II demande la 1.09 (labo du 4 décembre 2026): RPCS3
        n'écrit rien et le dit dans son journal. Pas de reçu, la raison est nommée."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            docker = FauxDocker(journal=ENTETE_DU_JOURNAL + REFUS_DE_VERSION)
            _docker, lignes, erreur = installer(
                configuration(racine),
                titre(racine),
                paquet(racine / "maj.pkg", BO2_MAJ, drm=3),
                docker=docker,
            )
            self.assertIsInstance(erreur, contenus.InstallationRateeError, erreur)
            self.assertIn("01.09", str(erreur))
            self.assertFalse((titre(racine) / "partage-rpcs3/contenus.json").exists())
            self.assertEqual(lignes, [])

    def test_seule_la_ligne_de_rpcs3_dit_qu_un_paquet_est_installe(self):
        """Sortie 0 ou 127 (le plantage de RPCS3 au démontage, mesuré au labo, aussi le
        code de Docker pour une commande introuvable): la ligne « Successfully installed »
        décide. Un autre code refuse même avec la ligne; aucune ligne refuse avec 127."""
        succes = ENTETE_DU_JOURNAL + SUCCES.format(titre="BLES01717")
        for cas, (sortie, journal, installe) in enumerate(
            (
                (127, None, True),
                (0, None, True),
                (125, None, False),
                (137, None, False),
                (127, ENTETE_DU_JOURNAL, False),
                (127, "", False),
                (127, SANS_JOURNAL, False),
                (127, succes.replace("/paquet/paquet.pkg", "/paquet/autre.pkg"), False),
            )
        ):
            with (
                self.subTest(cas=cas, sortie=sortie),
                tempfile.TemporaryDirectory() as temporaire,
            ):
                racine = Path(temporaire)
                docker = FauxDocker(journal=journal, sortie=sortie)
                _docker, _lignes, erreur = installer(
                    configuration(racine), titre(racine), paquet(racine / "dlc.pkg"), docker=docker
                )
                fait = (titre(racine) / "partage-rpcs3/contenus.json").exists()
                self.assertEqual(fait, installe, erreur)
                if not installe:
                    self.assertIsInstance(erreur, contenus.InstallationRateeError)

    def test_une_salle_ps3_qui_tourne_refuse_l_installation(self):
        """Une salle qui monte l'état PS3 ou le moteur RPCS3 de la configuration, ou un
        conteneur qui monte le partage: refus avant le verrou et avant `docker run`. Le
        jumeau, Jellyfin, ne monte rien de tout cela."""
        for nom, etiquettes, sources, refuse in (
            ("salle PS3", {"nel3ab.room-root": "/s/salles/1"}, ["@state/bles01951/neuve"], True),
            ("salle sur le moteur", {"nel3ab.room-root": "/s/salles/2"}, ["@moteur"], True),
            ("labo sur le partage", {}, ["@state/bles01717/partage-rpcs3/game"], True),
            ("salle Switch", {"nel3ab.room-root": "/s/salles/3"}, ["/state/switch/x"], False),
            ("jellyfin", {"com.docker.compose.service": "jellyfin"}, ["/media"], False),
        ):
            with self.subTest(conteneur=nom), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                sources = [s.replace("@", f"{racine}/") for s in sources]
                docker = FauxDocker(conteneurs=[(nom.replace(" ", "-"), etiquettes, sources)])
                _docker, _lignes, erreur = installer(
                    configuration(racine), titre(racine), paquet(racine / "dlc.pkg"), docker=docker
                )
                self.assertEqual(docker.runs() == [], refuse, erreur)
                if refuse:
                    self.assertIsInstance(erreur, contenus.RefusError)
                    self.assertIn(nom.replace(" ", "-"), str(erreur))

    def test_sans_reponse_de_docker_aucune_salle_n_est_prouvee_absente(self):
        """`docker ps` en échec ne liste rien: ce silence n'est pas « aucune salle »."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            docker = FauxDocker(ps=1)
            _docker, _lignes, erreur = installer(
                configuration(racine), titre(racine), paquet(racine / "dlc.pkg"), docker=docker
            )
            self.assertIsInstance(erreur, contenus.RefusError, erreur)
            self.assertIn("docker ps", str(erreur))
            self.assertEqual(docker.runs(), [])

    def test_un_partage_tenu_par_une_salle_refuse_l_installation(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            partage = titre(racine) / "partage-rpcs3"
            partage.mkdir(parents=True)
            with open(partage / "ecrivain.lock", "a") as verrou:
                fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
                docker, _lignes, erreur = installer(
                    configuration(racine), titre(racine), paquet(racine / "dlc.pkg")
                )
            self.assertIsInstance(erreur, contenus.RefusError)
            self.assertIn("ecrivain.lock", str(erreur))
            self.assertEqual(docker.runs(), [])

    def test_un_partage_lu_par_une_salle_refuse_l_installation(self):
        """Une salle qui n'écrit pas le partage tient le verrou des lecteurs en partage, de sa
        préparation à l'arrêt de ses conteneurs, même avant que `docker ps` la montre: l'outil
        refuse avant tout conteneur et le nomme. Le jumeau: le verrou rendu, il installe."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            partage = titre(racine) / "partage-rpcs3"
            partage.mkdir(parents=True)
            with open(partage / "lecteurs.lock", "a") as verrou:
                fcntl.flock(verrou, fcntl.LOCK_SH | fcntl.LOCK_NB)
                docker, _lignes, erreur = installer(
                    configuration(racine), titre(racine), paquet(racine / "dlc.pkg")
                )
            self.assertIsInstance(erreur, contenus.RefusError)
            self.assertIn("lecteurs.lock", str(erreur))
            self.assertEqual(docker.runs(), [])
            docker, _lignes, erreur = installer(
                configuration(racine), titre(racine), paquet(racine / "dlc.pkg")
            )
            self.assertIsNone(erreur)
            self.assertEqual(len(docker.runs()), 1)

    def test_un_contenu_deja_installe_a_l_identique_ne_repart_pas(self):
        """Relancer la commande après un refus ne réinstalle pas ce qui l'est déjà; un
        autre paquet du même content ID remplace son entrée, les autres restent."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = configuration(racine)
            dlc = paquet(racine / "dlc.pkg")
            maj = paquet(racine / "maj.pkg", BO2_MAJ, drm=3)
            installer(config, titre(racine), maj, dlc)
            docker, lignes, erreur = installer(config, titre(racine), dlc)
            self.assertIsNone(erreur)
            self.assertEqual(docker.runs(), [])
            self.assertEqual(lignes, [{"deja_installe": BO2_DLC, "dossier": "BLES01717"}])
            autre = paquet(racine / "dlc-bis.pkg")
            with autre.open("r+b") as fichier:
                fichier.seek(-1, os.SEEK_END)
                fichier.write(b"!")
            docker, _lignes, erreur = installer(config, titre(racine), autre)
            self.assertIsNone(erreur)
            self.assertEqual(len(docker.runs()), 1)
            entrees = recu(titre(racine))["contenus"]
            self.assertEqual([e["content_id"] for e in entrees], [BO2_MAJ, BO2_DLC])
            self.assertEqual(entrees[1]["paquet"], "dlc-bis.pkg")

    def test_un_paquet_rate_arrete_la_suite_et_garde_ce_qui_est_fait(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = configuration(racine)
            dlc3 = "EP0002-BLES01717_00-CODBLACKOPS2DLC3"
            licences(racine, dlc3)
            journaux = iter([None, ENTETE_DU_JOURNAL + REFUS_DE_VERSION])
            docker = FauxDocker()
            original = docker.installer

            def installer_tour_a_tour(argv):
                docker.journal = next(journaux)
                return original(argv)

            docker.installer = installer_tour_a_tour
            _docker, _lignes, erreur = installer(
                config,
                titre(racine),
                paquet(racine / "dlc.pkg"),
                paquet(racine / "maj.pkg", BO2_MAJ, drm=3),
                paquet(racine / "dlc3.pkg", dlc3),
                docker=docker,
            )
            self.assertIsInstance(erreur, contenus.InstallationRateeError)
            self.assertEqual(len(docker.runs()), 2)
            self.assertEqual([e["content_id"] for e in recu(titre(racine))["contenus"]], [BO2_DLC])

    def test_l_hote_ne_suit_aucun_lien_du_partage(self):
        """Le partage est écrit par des conteneurs: un lien à la place du reçu, de son
        fichier partiel, du dossier de travail ou du partage lui-même est refusé, et le
        fichier de l'hôte ne change pas."""
        for lieu in ("contenus.json", "contenus.json.partiel", "installation", "partage-rpcs3"):
            with self.subTest(lien=lieu), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                config = configuration(racine)
                hote = racine / "hote"
                hote.mkdir()
                (hote / "fichier").write_text("à l'hôte")
                partage = titre(racine) / "partage-rpcs3"
                if lieu == "partage-rpcs3":
                    titre(racine).mkdir(parents=True)
                    partage.symlink_to(hote)
                else:
                    partage.mkdir(parents=True)
                    (partage / lieu).symlink_to(
                        hote if lieu == "installation" else hote / "fichier"
                    )
                _docker, _lignes, erreur = installer(
                    config, titre(racine), paquet(racine / "x.pkg")
                )
                self.assertIsInstance(erreur, OSError, erreur)
                self.assertIn("aucun lien", str(erreur))
                self.assertEqual(sorted(p.name for p in hote.iterdir()), ["fichier"])
                self.assertEqual((hote / "fichier").read_text(), "à l'hôte")

    def test_le_dossier_de_travail_d_une_installation_coupee_est_refait(self):
        """Une installation coupée a laissé son journal, et le dossier qu'elle avait
        commencé: seul un journal neuf peut dire que CE paquet est installé."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            (titre(racine) / "partage-rpcs3/game/BLES01717").mkdir(parents=True)
            travail = titre(racine) / "partage-rpcs3/installation/home/.cache/rpcs3"
            travail.mkdir(parents=True)
            (travail / "RPCS3.log").write_text(ENTETE_DU_JOURNAL + SUCCES.format(titre="BLES01717"))
            docker = FauxDocker(journal=SANS_JOURNAL)
            _docker, _lignes, erreur = installer(
                configuration(racine), titre(racine), paquet(racine / "dlc.pkg"), docker=docker
            )
            # Le journal d'hier ne fait pas passer un paquet que RPCS3 n'a pas installé.
            self.assertIsInstance(erreur, contenus.InstallationRateeError)
            self.assertFalse((titre(racine) / "partage-rpcs3/contenus.json").exists())


#: Les drapeaux de la mise à jour 1.19 de Black Ops II (métadonnée 3, journal de RPCS3
#: au labo: « EBOOT, HDD_MC, PATCH, RENAME_DIRECTORY, DISC_BOUND »), et d'un contenu (HDD_MC).
MISE_A_JOUR = 0x85A


def maj(racine: Path, nom: str = "maj.pkg") -> Path:
    return paquet(racine / nom, BO2_MAJ, drm=3, drapeaux=MISE_A_JOUR)


class OrdreDesMisesAJour(unittest.TestCase):
    """Au labo le 4 décembre 2026, RPCS3 a refusé la 1.19 de Black Ops II seule (elle vise
    la 1.09), puis l'a acceptée une fois un contenu installé: le PARAM.SFO du contenu n'a
    pas d'APP_VER, et RPCS3 laisse passer sans comparer (unpkg.cpp:723-790). L'outil
    refuse cet ordre, sauf si le propriétaire le demande."""

    def test_une_mise_a_jour_sur_un_contenu_deja_installe_est_refusee(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = configuration(racine)
            installer(config, titre(racine), paquet(racine / "dlc.pkg"))
            docker, _lignes, erreur = installer(config, titre(racine), maj(racine))
            self.assertIsInstance(erreur, contenus.RefusError, erreur)
            self.assertIn("APP_VER", str(erreur))
            self.assertEqual(docker.runs(), [])

    def test_une_mise_a_jour_apres_un_contenu_du_meme_appel_est_refusee_avant_tout(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            docker, _lignes, erreur = installer(
                configuration(racine), titre(racine), paquet(racine / "dlc.pkg"), maj(racine)
            )
            self.assertIsInstance(erreur, contenus.RefusError, erreur)
            self.assertIn("avant les contenus", str(erreur))
            self.assertEqual(docker.appels, [])

    def test_jumeau_la_mise_a_jour_d_abord_puis_le_contenu_passe(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            docker, _lignes, erreur = installer(
                configuration(racine), titre(racine), maj(racine), paquet(racine / "dlc.pkg")
            )
            self.assertIsNone(erreur)
            self.assertEqual(len(docker.runs()), 2)

    def test_jumeau_sur_une_mise_a_jour_deja_installee_la_suivante_passe(self):
        """Un PARAM.SFO qui porte un APP_VER: RPCS3 compare lui-même les versions."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            jeu = titre(racine) / "partage-rpcs3/game/BLES01717"
            jeu.mkdir(parents=True)
            (jeu / "PARAM.SFO").write_bytes(
                images.psf({"TITLE_ID": "BLES01717", "CATEGORY": "GD", "APP_VER": "01.09"})
            )
            docker, _lignes, erreur = installer(configuration(racine), titre(racine), maj(racine))
            self.assertIsNone(erreur)
            self.assertEqual(len(docker.runs()), 1)

    def test_le_proprietaire_peut_passer_outre_et_le_recu_le_garde(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = configuration(racine)
            installer(config, titre(racine), paquet(racine / "dlc.pkg"))
            with contextlib.redirect_stdout(io.StringIO()):
                contenus.installer(
                    config,
                    titre(racine),
                    [maj(racine)],
                    executer=FauxDocker(),
                    sans_controle_de_version=True,
                )
            entrees = recu(titre(racine))["contenus"]
            self.assertEqual(entrees[-1]["content_id"], BO2_MAJ)
            self.assertIs(entrees[-1]["controle_de_version"], False)
            self.assertIs(entrees[0]["controle_de_version"], True)


#: La mise à jour de LittleBigPlanet 2 (32 versions sous ce content ID), un costume qui va
#: dans le dossier du titre, et un contenu de BCES00850DLC0 (labo maj-lbp, 5 décembre 2026).
LBP2_MAJ = "EP9000-BCES00850_00-LBP2PATCH0000000"
LBP2_DANS_LE_TITRE = "EP9000-BCES00850_00-LBP2COSTUME00031"
LBP2_DLC = "EP9000-BCES00850_00-LBPDLCDSTRCO0001"
VERSIONS = {"maj-0101.pkg": "01.01", "maj-0133.pkg": "01.33"}


def chaine_de_littlebigplanet_2(racine: Path) -> list[Path]:
    licences(racine, LBP2_DANS_LE_TITRE, LBP2_DLC)
    maj1 = paquet(racine / "maj-0101.pkg", LBP2_MAJ, drm=3, drapeaux=MISE_A_JOUR)
    maj2 = paquet(racine / "maj-0133.pkg", LBP2_MAJ, drm=3, drapeaux=MISE_A_JOUR)
    with maj2.open("r+b") as fichier:
        fichier.seek(-1, os.SEEK_END)
        fichier.write(b"!")
    costume = paquet(racine / "costume.pkg", LBP2_DANS_LE_TITRE)
    dlc0 = paquet(racine / "dlc0.pkg", LBP2_DLC, dossier="BCES00850DLC0")
    return [maj1, maj2, costume, dlc0]


def empreinte(chemin: Path) -> str:
    return hashlib.sha256(chemin.read_bytes()).hexdigest()


class Historique(unittest.TestCase):
    """Le reçu garde, dans l'ordre, chaque paquet installé dans le dossier du titre: une
    salle privée les refait dans son emplacement (ADR D76 amendé, 5 décembre 2026 au soir).
    Jusque-là il ne gardait qu'une entrée par content ID, la dernière: les 32 mises à jour
    de LittleBigPlanet 2 n'en laissaient qu'une."""

    def test_le_recu_garde_dans_l_ordre_chaque_paquet_du_dossier_du_titre(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            maj1, maj2, costume, dlc0 = chaine_de_littlebigplanet_2(racine)
            docker = FauxDocker(versions=VERSIONS)
            _docker, _lignes, erreur = installer(
                configuration(racine),
                titre(racine, "bces00850"),
                maj1,
                maj2,
                costume,
                dlc0,
                docker=docker,
            )
            self.assertIsNone(erreur)
            lu = json.loads(
                (titre(racine, "bces00850") / "partage-rpcs3/contenus.json").read_text()
            )
            self.assertEqual(lu["format"], 1)
            self.assertEqual(
                [e["content_id"] for e in lu["contenus"]], [LBP2_MAJ, LBP2_DANS_LE_TITRE, LBP2_DLC]
            )
            self.assertEqual(
                [
                    (
                        e["ordre"],
                        e["content_id"],
                        e["dossier"],
                        e["paquet"],
                        e["sha256"],
                        e["version"],
                    )
                    for e in lu["historique"]
                ],
                [
                    (1, LBP2_MAJ, "BCES00850", str(maj1.resolve()), empreinte(maj1), "01.01"),
                    (2, LBP2_MAJ, "BCES00850", str(maj2.resolve()), empreinte(maj2), "01.33"),
                    (
                        3,
                        LBP2_DANS_LE_TITRE,
                        "BCES00850",
                        str(costume.resolve()),
                        empreinte(costume),
                        "01.00",
                    ),
                ],
            )
            premiere = lu["historique"][0]
            self.assertEqual(
                (
                    premiere["drm"],
                    premiere["type_de_contenu"],
                    premiere["octets"],
                    premiere["drapeaux"],
                    premiere["controle_de_version"],
                ),
                (3, 4, maj1.stat().st_size, MISE_A_JOUR, True),
            )
            # Chaque entrée nomme son propre journal de RPCS3.
            partage = titre(racine, "bces00850") / "partage-rpcs3"
            journaux = [partage / e["journal"] for e in lu["historique"]]
            self.assertEqual(len(set(journaux)), 3)
            self.assertTrue(all(j.is_file() for j in journaux))
            # La salle lit ce reçu tel quel.
            self.assertEqual(
                [c.content_id for c in adaptateur.lire_recu(partage, "BCES00850")],
                [LBP2_MAJ, LBP2_DANS_LE_TITRE, LBP2_DLC],
            )

    def test_un_recu_d_avant_l_historique_ne_commence_pas_un_historique_qui_en_oublie(self):
        """Un reçu écrit avant l'historique, avec des paquets au dossier du titre (Black Ops
        II en production): l'outil ne peut pas savoir lesquels, ni dans quel ordre. Son
        historique reste nul, et une salle privée garde la salle d'avant. Le jumeau: un reçu
        d'avant sans rien au dossier du titre (les partages de LittleBigPlanet en production,
        leurs contenus dans BCES00141DLC0 et BCES00850DLC0) commence un historique complet."""
        for au_titre in (True, False):
            with self.subTest(au_titre=au_titre), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                *_maj, costume, _dlc0 = chaine_de_littlebigplanet_2(racine)
                partage = titre(racine, "bces00850") / "partage-rpcs3"
                partage.mkdir(parents=True)
                ancien = {"content_id": LBP2_DLC, "dossier": "BCES00850DLC0", "drm": 2}
                if au_titre:
                    ancien = {
                        "content_id": "EP9000-BCES00850_00-LBP2COSTUME00032",
                        "dossier": "BCES00850",
                        "drm": 2,
                    }
                (partage / "contenus.json").write_text(
                    json.dumps({"format": 1, "titre": "BCES00850", "contenus": [ancien]})
                )
                (partage / "game" / ancien["dossier"]).mkdir(parents=True)
                _docker, _lignes, erreur = installer(
                    configuration(racine), titre(racine, "bces00850"), costume
                )
                self.assertIsNone(erreur)
                lu = json.loads((partage / "contenus.json").read_text())
                if au_titre:
                    self.assertIsNone(lu["historique"])
                    self.assertIsNone(adaptateur.lire_le_recu(partage, "BCES00850").historique)
                else:
                    self.assertEqual(
                        [e["content_id"] for e in lu["historique"]], [LBP2_DANS_LE_TITRE]
                    )
                    self.assertEqual(
                        len(adaptateur.lire_le_recu(partage, "BCES00850").historique), 1
                    )

    def test_une_version_hors_forme_n_entre_pas_dans_l_historique(self):
        """La salle refuse un historique dont une version sort de la forme de RPCS3
        (« 01.33 »): l'outil n'y écrit donc qu'une version de cette forme, sinon rien.
        Sans cela, une ligne inattendue de RPCS3 refuserait chaque salle du titre."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            maj1, *_reste = chaine_de_littlebigplanet_2(racine)
            docker = FauxDocker(versions={"maj-0101.pkg": "01.01 beta"})
            _docker, _lignes, erreur = installer(
                configuration(racine), titre(racine, "bces00850"), maj1, docker=docker
            )
            self.assertIsNone(erreur)
            partage = titre(racine, "bces00850") / "partage-rpcs3"
            lu = json.loads((partage / "contenus.json").read_text())
            self.assertEqual([e["version"] for e in lu["historique"]], [""])
            self.assertEqual(lu["contenus"][0]["version"], "01.01 beta")
            self.assertEqual(len(adaptateur.lire_le_recu(partage, "BCES00850").historique), 1)

    def test_relancer_la_meme_suite_ne_reinstalle_rien(self):
        """Le reçu n'avait que la dernière mise à jour d'un content ID: relancée, la suite
        réinstallait la première par-dessus la dernière. L'historique dit qu'elle l'est."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            chaine = chaine_de_littlebigplanet_2(racine)
            config = configuration(racine)
            installer(
                config, titre(racine, "bces00850"), *chaine, docker=FauxDocker(versions=VERSIONS)
            )
            docker, lignes, erreur = installer(
                config, titre(racine, "bces00850"), *chaine, docker=FauxDocker(versions=VERSIONS)
            )
            self.assertIsNone(erreur)
            self.assertEqual(docker.runs(), [])
            self.assertEqual(
                [ligne.get("deja_installe") for ligne in lignes],
                [LBP2_MAJ, LBP2_MAJ, LBP2_DANS_LE_TITRE, LBP2_DLC],
            )

    def test_deux_paquets_du_meme_content_id_dans_la_meme_seconde_gardent_leur_journal(self):
        """Labo maj-lbp: `<seconde>-<content ID>.log`, ouvert en écrasement, n'a gardé que
        27 journaux sur 32 pour LittleBigPlanet 2. L'heure figée ici: deux installations
        dans la même seconde, deux journaux, chacun celui de sa version."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            maj1, maj2, *_reste = chaine_de_littlebigplanet_2(racine)
            figee = time.gmtime(calendar.timegm((2026, 12, 5, 18, 0, 0)))
            with patch("time.gmtime", lambda *_secondes: figee):
                _docker, _lignes, erreur = installer(
                    configuration(racine),
                    titre(racine, "bces00850"),
                    maj1,
                    maj2,
                    docker=FauxDocker(versions=VERSIONS),
                )
            self.assertIsNone(erreur)
            dossier = titre(racine, "bces00850") / "partage-rpcs3/journaux-contenus"
            textes = sorted(j.read_text() for j in dossier.iterdir())
            self.assertEqual(len(textes), 2)
            self.assertIn("version=01.01", textes[0])
            self.assertIn("version=01.33", textes[1])


class PretsDUneSalleTuee(unittest.TestCase):
    """Une salle qui écrivait le partage est morte pendant sa partie: le dossier d'une
    personne est encore prêté au dev_hdd0/game du partage, que le conteneur de l'outil monte
    en écriture. L'outil prend le verrou, et rend d'abord ce dossier à l'emplacement que le
    registre nomme (ADR D73, troisième amendement)."""

    def test_l_outil_rend_d_abord_les_dossiers_pretes_a_leur_emplacement(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            *_maj, costume, _dlc0 = chaine_de_littlebigplanet_2(racine)
            dossier = titre(racine, "bces00850")
            partage = dossier / "partage-rpcs3"
            prete = partage / "game/BCES00850_USER1"
            (prete / "USRDIR").mkdir(parents=True)
            (prete / "USRDIR/littlefart3").write_bytes(b"profil de la personne")
            anonyme = partage / "game/BCES00850_USER2"
            (anonyme / "USRDIR").mkdir(parents=True)
            jeton = "20261205T180000-1796493600000000001"
            (partage / "prets.json").write_text(
                json.dumps(
                    {
                        "format": 1,
                        "emplacement": "joueur-ami",
                        "jeton": jeton,
                        "dossiers": ["BCES00850_USER1"],
                    }
                )
            )
            (dossier / "joueur-ami").mkdir()
            (dossier / "joueur-ami/pret-au-partage").write_text(jeton + "\n")
            docker = FauxDocker()
            original = docker.installer
            pendant = []

            def espion(argv):
                pendant.append(prete.exists())
                return original(argv)

            docker.installer = espion
            _docker, lignes, erreur = installer(
                configuration(racine), dossier, costume, docker=docker
            )
            self.assertIsNone(erreur)
            self.assertEqual(pendant, [False])
            rendu = dossier / "joueur-ami/home/.config/rpcs3/dev_hdd0/game/BCES00850_USER1"
            self.assertEqual((rendu / "USRDIR/littlefart3").read_bytes(), b"profil de la personne")
            self.assertFalse((partage / "prets.json").exists())
            self.assertEqual(lignes[0]["prets_rendus_rpcs3"], ["BCES00850_USER1"])
            # Le partage ne tenait aucun dossier de personne au prêt: celui que le registre ne
            # nomme pas, la partie de la salle tuée l'a créé, et il la suit.
            self.assertEqual(lignes[0]["crees"], ["BCES00850_USER2"])
            self.assertTrue((rendu.parent / "BCES00850_USER2/USRDIR").is_dir())
            self.assertFalse(anonyme.exists())


class Principal(unittest.TestCase):
    def test_lance_comme_le_proprietaire_un_refus_sort_sur_10(self):
        """Un vrai sous-processus `python3 -m`, comme la recette de docs/playstation.md."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = racine / "ps3.json"
            config.write_text(json.dumps(configuration(racine)))
            faux = paquet(racine / "fix.pkg", FAUX_CORRECTIF, publication=0, drm=3)
            fini = subprocess.run(  # noqa: S603 -- l'interpréteur système, un module du dépôt
                [
                    "/usr/bin/python3",
                    "-B",
                    "-m",
                    "moteurs.rpcs3.contenus",
                    "verifier",
                    "--config",
                    str(config),
                    "--titre",
                    str(titre(racine)),
                    str(faux),
                ],
                cwd=DEPOT,
                env={"PATH": "/usr/bin:/bin", "HOME": temporaire},
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(fini.returncode, 10, fini.stderr)
        self.assertIn("0x0000", fini.stderr)
        self.assertEqual(fini.stdout, "")

    def test_une_configuration_absente_est_un_refus(self):
        with (
            tempfile.TemporaryDirectory() as temporaire,
            contextlib.redirect_stderr(io.StringIO()) as erreur,
        ):
            code = contenus.principal(
                [
                    "verifier",
                    "--config",
                    str(Path(temporaire) / "absente.json"),
                    "--titre",
                    str(Path(temporaire) / "state/bles01717"),
                    str(Path(temporaire) / "dlc.pkg"),
                ]
            )
        self.assertEqual(code, 10)
        self.assertIn("absente.json", erreur.getvalue())

    def test_le_jumeau_verifie_et_sort_sur_0(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = racine / "ps3.json"
            config.write_text(json.dumps(configuration(racine)))
            with contextlib.redirect_stdout(io.StringIO()) as sortie:
                code = contenus.principal(
                    [
                        "verifier",
                        "--config",
                        str(config),
                        "--titre",
                        str(titre(racine)),
                        str(paquet(racine / "dlc.pkg")),
                    ]
                )
        self.assertEqual(code, 0)
        (ligne,) = [json.loads(x) for x in sortie.getvalue().splitlines()]
        self.assertEqual(ligne["content_id"], BO2_DLC)
        self.assertEqual(ligne["dossier"], "BLES01717")


if __name__ == "__main__":
    unittest.main()
