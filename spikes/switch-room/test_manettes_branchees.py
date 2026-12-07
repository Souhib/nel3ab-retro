"""Le suiveur des places (ADR D85), sans conteneur ni moteur: ses lectures et ses gestes.

Les lignes de RPCS3 sont celles du labo du mécanisme (7 décembre 2026, RPCS3.log de la
salle e1, Black Ops II, RPCS3 0.0.44-20683-26c0f450), recopiées telles quelles. Le
suiveur lancé par les vrais lanceurs, contre un faux RPCS3 qui lie ses manettes comme le
vrai, est éprouvé dans spikes/playstation/test_lanceurs.py; contre un faux Xenia, dans
spikes/xbox360/test_xenia_sh.py.
"""

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ICI = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("manettes_branchees", ICI / "manettes_branchees.py")
mb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mb)

#: Les lignes du RPCS3.log de e1, dans leur ordre (numéros de ligne du journal).
INIT = "·! 0:00:01.922233 {Pad Thread} Input: Using input configuration: '' (override='salle')"
MOUVEMENT = (
    "·W 0:00:02.024390 {Pad Thread} evdev: evdev add_motion_device in bindPadToDevice "
    "failed for device nel3ab mb-e1 P1"
)
LIEES = tuple(
    f"·S 0:00:02.09715{n} {{Pad Thread}} Input: Evdev device {n} connected" for n in range(4)
)
EXPORT = (
    "·! 0:00:02.099388 ppu_loader: **** sysPrxForUser export: (0x67f9fedb) at 0x26f0128 "
    "[at:0x26d0e94, rtoc:same-above]:  sys_game_process_exitspawn2"
)
PARTIE = (
    "·E 0:00:02.189488 {Pad Thread} evdev: Joystick /dev/input/event13 is not present or "
    "accessible anymore"
)
DEBRANCHEE = "·E 0:00:02.189500 {Pad Thread} Input: Evdev device 1 disconnected"
EXIT2 = (
    "·W 0:03:19.504031 {PPU[0x1000000] Thread (main_thread) [liblv2: 0x026d0dd4]} "
    "sys_process: _sys_process_exit2(status=0, arg=*0x10010390, arg_size=0x1080, arg4=0x10000000)"
)
ARRET = "·! 0:03:19.504157 SYS: Stopping emulator..."
#: Les lignes d'un exitspawn quand liblv2 tourne en HLE, et l'inscription d'une fonction
#: à appeler avant un exitspawn. Aucun journal ne les a: liblv2 tourne en LLE par défaut
#: (PPUModule.cpp:2686 de la 26c0f450), et la base par jeu ne demande jamais
#: « liblv2.sprx:hle ». Écrites ici depuis les chaînes de format des sources de la
#: 26c0f450 (sys_game_.cpp:148 et :155, sysPrxForUser.cpp:38), avec l'en-tête de EXIT2.
EXITSPAWN_HLE = (
    "·W 0:03:19.503900 {PPU[0x1000000] Thread (main_thread) [HLE:0x0100a3f4]} "
    "sysPrxForUser: sys_game_process_exitspawn(path=/dev_bdvd/PS3_GAME/USRDIR/mp.self, "
    "argv=**0x10010390, envp=**0x0, data=*0x0, data_size=0x0, prio=1001, flags=0x0)"
)
EXITSPAWN2_HLE = (
    "·W 0:03:19.503900 {PPU[0x1000000] Thread (main_thread) [HLE:0x0100a3f4]} "
    "sysPrxForUser: sys_game_process_exitspawn2(path=/dev_bdvd/PS3_GAME/USRDIR/mp.self, "
    "argv=**0x10010390, envp=**0x0, data=*0x0, data_size=0x0, prio=1001, flags=0x0)"
)
INSCRIPTION = (
    "·W 0:00:04.120400 {PPU[0x1000000] Thread (main_thread) [HLE:0x0100a3f4]} "
    "sysPrxForUser: _sys_process_atexitspawn(0x10012340)"
)
#: Du jumeau rouge E0: l'`Init` qui n'a pas pu lier une place illisible.
NON_LIEE = (
    "·W 0:08:41.104000 {Pad Thread} evdev: evdev add_device in bindPadToDevice failed "
    "for device nel3ab mb-e0 P2"
)


class Places(unittest.TestCase):
    def setUp(self):
        self.temporaire = tempfile.TemporaryDirectory()
        self.seats = Path(self.temporaire.name) / "seats"

    def tearDown(self):
        self.temporaire.cleanup()

    def lire(self, octets: bytes):
        self.seats.write_bytes(octets)
        return mb.lire_les_places(self.seats)

    def test_le_format_du_worker_est_lu(self):
        """`write_seats`: les numéros séparés par une espace, une fin de ligne."""
        self.assertEqual(self.lire(b"1\n"), {1})
        self.assertEqual(self.lire(b"2 3\n"), {2, 3})
        self.assertEqual(self.lire(b"1 2 3 4\n"), {1, 2, 3, 4})

    def test_un_contenu_mal_forme_n_est_pas_lu_a_moitie(self):
        """Les jumeaux: rien, une place hors de 1 à 4, un doublon, un séparateur inconnu,
        des octets non ASCII, un fichier trop long; et un fichier absent."""
        for octets in (
            b"",
            b"\n",
            b"0\n",
            b"5\n",
            b"1 1\n",
            b"1,2\n",
            b"1 x\n",
            "1 ²\n".encode(),
            b"1 " * 40,
        ):
            with self.subTest(octets=octets):
                self.assertIsNone(self.lire(octets))
        self.seats.unlink()
        self.assertIsNone(mb.lire_les_places(self.seats))

    def test_illisible_branche_les_quatre_et_le_dit_une_fois(self):
        trace = mb.Trace(Path(self.temporaire.name) / "trace.jsonl")
        places = mb.Places(self.seats, trace)
        self.seats.write_text("1 5\n")
        self.assertEqual([places.lire() for _ in range(3)], [{1, 2, 3, 4}] * 3)
        self.seats.write_text("2\n")
        self.assertEqual(places.lire(), {2})
        self.assertEqual(places.lire(), {2})
        lignes = [json.loads(ligne) for ligne in trace.chemin.read_text().splitlines()]
        self.assertEqual([ligne["evenement"] for ligne in lignes], ["places-illisibles", "places"])
        self.assertEqual(lignes[1]["places"], [2])


class Noeuds(unittest.TestCase):
    def setUp(self):
        self.temporaire = tempfile.TemporaryDirectory()
        self.pads = Path(self.temporaire.name)

    def tearDown(self):
        self.temporaire.cleanup()

    def ecrire(self, valeur):
        (self.pads / "devices.json").write_text(json.dumps(valeur))

    def test_les_quatre_noeuds_de_pads_py_sont_lus_dans_l_ordre(self):
        noeuds = [
            "/dev/input/event12",
            "/dev/input/event13",
            "/dev/input/event9",
            "/dev/input/event10",
        ]
        self.ecrire(noeuds)
        self.assertEqual(mb.lire_les_noeuds(self.pads), tuple(noeuds))

    def test_autre_chose_que_quatre_noeuds_d_evenement_est_refuse(self):
        for valeur in (
            ["/dev/input/event1", "/dev/input/event2", "/dev/input/event3"],
            ["/dev/input/event1", "/dev/input/event2", "/dev/input/event3", "/dev/input/mice"],
            ["/dev/input/event1", "/dev/input/event2", "/dev/input/event3", "/dev/input/event3"],
            ["/dev/input/event1", "/dev/input/event2", "/dev/input/event3", "../event4"],
            {"p1": "/dev/input/event1"},
        ):
            with self.subTest(valeur=valeur):
                self.ecrire(valeur)
                with self.assertRaises(ValueError):
                    mb.lire_les_noeuds(self.pads)


class Liaison(unittest.TestCase):
    def lire(self, liaison, *lignes):
        return [liaison.lire(ligne) for ligne in lignes]

    def test_pret_apres_les_quatre_liaisons_d_un_init(self):
        liaison = mb.Liaison()
        evenements = self.lire(liaison, INIT, MOUVEMENT, *LIEES[:3])
        self.assertEqual(evenements, ["init", None, None, None, None])
        self.assertFalse(liaison.pret, "trois manettes liées sur quatre")
        self.assertEqual(liaison.lire(LIEES[3]), "liees")
        self.assertTrue(liaison.pret)

    def test_une_liaison_avant_tout_init_ne_compte_pas(self):
        """Une ligne « connected » que le suiveur n'a pas vue suivre un `Init` n'est pas une
        liaison qu'il connaît: il attend la suivante."""
        liaison = mb.Liaison()
        self.assertEqual(self.lire(liaison, *LIEES), [None] * 4)
        self.assertFalse(liaison.pret)

    def test_une_manette_debranchee_n_est_pas_une_liaison(self):
        liaison = mb.Liaison()
        self.lire(liaison, INIT, *LIEES[:3], PARTIE, DEBRANCHEE)
        self.assertFalse(liaison.pret)

    def test_l_arret_du_programme_rouvre_tout_et_attend_le_prochain_init(self):
        """E1: `_sys_process_exit2(` puis « Stopping emulator »; les liaisons que l'ancien
        fil écrirait avant le nouvel `Init` ne comptent pas."""
        for arret in (EXIT2, ARRET):
            with self.subTest(arret=arret):
                liaison = mb.Liaison()
                self.lire(liaison, INIT, *LIEES)
                self.assertEqual(liaison.lire(arret), "arret")
                self.assertFalse(liaison.pret)
                self.assertEqual(self.lire(liaison, *LIEES), [None] * 4)
                self.assertEqual(self.lire(liaison, INIT, *LIEES)[-1], "liees")

    def test_les_exports_du_depart_ne_sont_pas_un_arret(self):
        """Le jumeau: les noms des fonctions d'exitspawn, à chaque départ, sans parenthèse."""
        liaison = mb.Liaison()
        self.lire(liaison, INIT, *LIEES)
        self.assertIsNone(liaison.lire(EXPORT))
        self.assertTrue(liaison.pret)

    def test_l_inscription_d_un_exitspawn_n_est_pas_un_arret(self):
        """Le jumeau faux: « _sys_process_atexitspawn( » inscrit une fonction au début d'un
        jeu, en HLE; le motif « exitspawn( » de la v2 du labo l'aurait pris pour un arrêt
        et rouvert les quatre nœuds pour toute la partie (relecture du 7 décembre 2026)."""
        liaison = mb.Liaison()
        self.lire(liaison, INIT, *LIEES)
        self.assertIsNone(liaison.lire(INSCRIPTION))
        self.assertTrue(liaison.pret)

    def test_un_exitspawn_en_hle_s_arrete_a_sa_ligne_d_exit2(self):
        """Le vrai: en HLE, `exitspawn` écrit sa ligne puis finit par `_sys_process_exit2`
        (sys_game_.cpp:143), qui écrit la sienne (sys_process.cpp:397). C'est elle qui
        rouvre, comme en LLE."""
        for appel in (EXITSPAWN_HLE, EXITSPAWN2_HLE):
            with self.subTest(appel=appel[90:126]):
                liaison = mb.Liaison()
                self.lire(liaison, INIT, *LIEES)
                self.assertEqual(self.lire(liaison, appel, EXIT2), [None, "arret"])
                self.assertFalse(liaison.pret)

    def test_une_place_que_l_init_n_a_pas_liee_est_dite(self):
        liaison = mb.Liaison()
        self.assertEqual(self.lire(liaison, INIT, MOUVEMENT, NON_LIEE), ["init", None, "non-liee"])


class Journal(unittest.TestCase):
    def setUp(self):
        self.temporaire = tempfile.TemporaryDirectory()
        self.chemin = Path(self.temporaire.name) / "RPCS3.log"
        self.journal = mb.JournalSuivi(self.chemin)

    def tearDown(self):
        self.temporaire.cleanup()

    def test_les_lignes_ajoutees_seulement_et_entieres(self):
        self.assertEqual(list(self.journal.lignes()), [], "pas encore de journal")
        self.chemin.write_bytes("﻿RPCS3 v0.0.44\nInput: Ev".encode())
        self.assertEqual(list(self.journal.lignes()), ["RPCS3 v0.0.44"])
        with self.chemin.open("ab") as fichier:
            fichier.write(b"dev device 0 connected\r\n")
        self.assertEqual(list(self.journal.lignes()), ["Input: Evdev device 0 connected"])
        self.assertEqual(list(self.journal.lignes()), [])

    def test_un_journal_remplace_ou_raccourci_se_relit_depuis_le_debut(self):
        """Remplacé: la fin de l'ancien, puis le nouveau entier, même si le système de
        fichiers redonne le même numéro d'inode à un fichier qu'il vient de libérer."""
        self.chemin.write_text("ancien 1\nancien 2\n")
        self.assertEqual(len(list(self.journal.lignes())), 2)
        with self.chemin.open("a") as fichier:
            fichier.write("ancien 3\nanc")
        self.chemin.unlink()
        self.chemin.write_text("neuf 1\nneuf 2\nneuf 3\n")
        self.assertEqual(
            list(self.journal.lignes()), ["ancien 3", "anc", "neuf 1", "neuf 2", "neuf 3"]
        )
        self.chemin.write_text("court\n")
        self.assertEqual(list(self.journal.lignes()), ["court"])


class SuiviDesNoeuds(unittest.TestCase):
    """`suivre_les_noeuds` dans ce processus: chaque `time.sleep` du suiveur est un passage."""

    def setUp(self):
        self.temporaire = tempfile.TemporaryDirectory()
        self.racine = Path(self.temporaire.name)
        self.pads = self.racine / "pads"
        self.pads.mkdir()
        noeuds = [f"/dev/input/event{n}" for n in (12, 13, 9, 10)]
        (self.pads / "devices.json").write_text(json.dumps(noeuds))
        self.noeuds = [self.racine / n.lstrip("/") for n in noeuds]
        self.noeuds[0].parent.mkdir(parents=True)
        for noeud in self.noeuds:
            noeud.touch(mode=0o600)
        (self.pads / "seats").write_text("1\n")
        self.log = self.racine / "RPCS3.log"
        self.log.write_text("\n".join((INIT, *LIEES)) + "\n")
        # Un moteur vivant pendant tout le passage.
        self.moteur = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(self.moteur.wait)
        self.addCleanup(self.moteur.kill)

    def tearDown(self):
        self.temporaire.cleanup()

    def modes(self):
        return [noeud.stat().st_mode & 0o777 for noeud in self.noeuds]

    def suivre(self, pendant_le_passage):
        """Le suiveur jusqu'à sa sortie; `pendant_le_passage(n)` agit à la fin du passage
        n, après que `self.passages` a noté les modes des nœuds."""
        options = argparse.Namespace(pid=self.moteur.pid, journal_moteur=str(self.log))
        self.trace = mb.Trace(self.racine / "trace.jsonl")
        self.passages = []
        self.en_place = []

        def passage(_secondes):
            self.passages.append(self.modes())
            pendant_le_passage(len(self.passages))

        # Le module `time` du suiveur seul, pas celui de tout le processus.
        horloge = mock.Mock(wraps=mb.time, sleep=passage)
        with mock.patch.object(mb, "time", horloge):
            mb.suivre_les_noeuds(
                options, self.trace, lambda: self.en_place.append(True), self.pads, self.racine
            )

    def test_une_exception_rebranche_tout_avant_de_sortir(self):
        """Un suiveur qui tombe ne laisse jamais une place débranchée: le moteur tourne
        encore, et ses joueurs garderaient une place sans manette."""

        class PanneError(Exception):
            pass

        def pendant(numero):
            if numero == 1:
                raise PanneError

        with self.assertRaises(PanneError):
            self.suivre(pendant)
        self.assertEqual(self.passages, [[0o600, 0, 0, 0]], "rien n'était débranché")
        self.assertEqual(self.modes(), [0o600] * 4)

    def test_les_places_suivent_seats_et_la_fin_du_moteur_rebranche(self):
        def pendant(numero):
            if numero == 1:
                (self.pads / "seats").write_text("2 4\n")
            elif numero == 2:
                self.moteur.kill()
                self.moteur.wait()

        self.suivre(pendant)
        self.assertEqual(self.en_place, [True])
        self.assertEqual(self.passages, [[0o600, 0, 0, 0], [0, 0o600, 0, 0o600]])
        trace = self.trace
        self.assertEqual(self.modes(), [0o600] * 4)
        evenements = [
            json.loads(ligne)["evenement"] for ligne in trace.chemin.read_text().splitlines()
        ]
        self.assertEqual(evenements[:4], ["debut", "init", "liees", "places"])
        self.assertIn("fin", evenements)

    def test_un_init_sans_arret_rebranche_tout_et_attend_ses_quatre_liaisons(self):
        """Un `Init` qu'aucune ligne d'arrêt n'annonçait, lu pendant que les places 2 à 4
        sont débranchées: les quatre nœuds rouverts dès sa ligne, puis `seats` réappliqué
        seulement après ses quatre liaisons. Sans ce geste, ces nœuds resteraient
        illisibles pendant un `Init` qui les cherche peut-être encore (relecture du
        7 décembre 2026: le chemin n'avait aucun essai)."""

        def ajouter(*lignes):
            with self.log.open("a", encoding="utf-8") as fichier:
                fichier.write("\n".join(lignes) + "\n")

        def pendant(numero):
            if numero == 1:
                ajouter(INIT)
            elif numero == 2:
                ajouter(*LIEES)
            elif numero == 3:
                self.moteur.kill()
                self.moteur.wait()

        self.suivre(pendant)
        self.assertEqual(self.passages, [[0o600, 0, 0, 0], [0o600] * 4, [0o600, 0, 0, 0]])
        lignes = [json.loads(ligne) for ligne in self.trace.chemin.read_text().splitlines()]
        inits = [n for n, ligne in enumerate(lignes) if ligne["evenement"] == "init"]
        self.assertEqual(len(inits), 2, "l'Init du départ, puis celui sans arrêt")
        self.assertEqual(
            [
                (ligne["evenement"], ligne.get("place"), ligne.get("raison"))
                for ligne in lignes[inits[1] : inits[1] + 6]
            ],
            [
                ("init", None, None),
                ("branchee", 2, "init"),
                ("branchee", 3, "init"),
                ("branchee", 4, "init"),
                ("liees", None, None),
                ("debranchee", 2, "places"),
            ],
        )


class Liens(unittest.TestCase):
    def setUp(self):
        self.temporaire = tempfile.TemporaryDirectory()
        self.racine = Path(self.temporaire.name)
        (self.racine / "dev/input").mkdir(parents=True)
        (self.racine / "dev/nel3ab").mkdir()
        for place in range(1, 5):
            (self.racine / f"dev/nel3ab/p{place}").touch()
        self.noeuds = (
            "/dev/input/event12",
            "/dev/input/event13",
            "/dev/input/event9",
            "/dev/input/event10",
        )
        self.trace = mb.Trace(self.racine / "trace.jsonl")

    def tearDown(self):
        (self.racine / "dev/input").chmod(0o755)
        self.temporaire.cleanup()

    def presents(self):
        dossier = self.racine / "dev/input"
        return {nom.name: os.readlink(nom) for nom in sorted(dossier.iterdir())}

    def test_un_lien_par_place_branchee_dans_les_deux_sens(self):
        liens = mb.Liens(self.noeuds, self.racine, self.trace)
        cible = str(self.racine / "dev/nel3ab")
        self.assertTrue(liens.appliquer(frozenset({1, 3})))
        self.assertEqual(self.presents(), {"event12": f"{cible}/p1", "event9": f"{cible}/p3"})
        self.assertTrue(liens.appliquer(frozenset({3, 4})))
        self.assertEqual(self.presents(), {"event9": f"{cible}/p3", "event10": f"{cible}/p4"})

    def test_autre_chose_sous_le_nom_d_une_place_est_remplace(self):
        """Le moteur a les droits de son /dev/input: un fichier ou un autre lien posé à la
        place d'un lien du suiveur ne fait pas passer la place pour branchée."""
        (self.racine / "dev/input/event12").write_text("pas un lien")
        (self.racine / "dev/input/event13").symlink_to("/dev/null")
        liens = mb.Liens(self.noeuds, self.racine, self.trace)
        self.assertTrue(liens.appliquer(frozenset({1, 2})))
        cible = str(self.racine / "dev/nel3ab")
        self.assertEqual(self.presents(), {"event12": f"{cible}/p1", "event13": f"{cible}/p2"})

    def test_un_noeud_absent_de_dev_nel3ab_est_refuse(self):
        (self.racine / "dev/nel3ab/p3").unlink()
        with self.assertRaises(FileNotFoundError):
            mb.Liens(self.noeuds, self.racine, self.trace)

    def gestes(self) -> list[tuple[str, int]]:
        return [
            (ligne["evenement"], ligne["place"])
            for ligne in map(json.loads, self.trace.chemin.read_text().splitlines())
            if "place" in ligne
        ]

    def inodes(self) -> dict[str, int]:
        dossier = self.racine / "dev/input"
        return {nom.name: nom.lstat().st_ino for nom in dossier.iterdir()}

    def test_les_liens_partent_d_abord_puis_arrivent_par_place_croissante(self):
        """La SDL lit son inotify dans l'ordre des gestes, et une manette ajoutée prend la
        première case libre: une case libérée par un départ du même passage doit l'être
        avant qu'une autre manette n'arrive."""
        liens = mb.Liens(self.noeuds, self.racine, self.trace)
        self.assertTrue(liens.appliquer(frozenset({3})))
        self.assertTrue(liens.appliquer(frozenset({1, 2})))
        self.assertEqual(
            self.gestes(),
            [("branchee", 3), ("debranchee", 3), ("branchee", 1), ("branchee", 2)],
        )

    def test_au_depart_une_place_basse_fait_reposer_les_places_plus_hautes(self):
        """La fenêtre du départ (DEPART_S): la place 1 arrive derrière les places 2 et 4,
        que la console a peut-être déjà vues. Les liens 2 et 4 partent, puis 1, 2 et 4
        arrivent dans l'ordre: la console rend le joueur 1 à la place 1."""
        liens = mb.Liens(self.noeuds, self.racine, self.trace)
        self.assertTrue(liens.appliquer(frozenset({2, 4})))
        avant = self.inodes()
        self.assertTrue(liens.appliquer(frozenset({1, 2, 4}), dans_l_ordre=True))
        self.assertEqual(
            self.gestes()[2:],
            [
                ("retiree-pour-l-ordre", 2),
                ("retiree-pour-l-ordre", 4),
                ("branchee", 1),
                ("branchee", 2),
                ("branchee", 4),
            ],
        )
        cible = str(self.racine / "dev/nel3ab")
        self.assertEqual(
            self.presents(),
            {"event12": f"{cible}/p1", "event13": f"{cible}/p2", "event10": f"{cible}/p4"},
        )
        apres = self.inodes()
        self.assertNotEqual(apres["event13"], avant["event13"], "le lien 2 a été reposé")
        self.assertNotEqual(apres["event10"], avant["event10"], "le lien 4 a été reposé")

    def test_au_depart_seules_les_places_plus_hautes_que_l_arrivee_bougent(self):
        """La place 3 arrive derrière 2 et 4: seule la 4 se repose après elle; la 2 garde
        sa case. Une place plus haute qui arrive ne fait rien bouger."""
        liens = mb.Liens(self.noeuds, self.racine, self.trace)
        liens.appliquer(frozenset({2, 4}))
        avant = self.inodes()
        liens.appliquer(frozenset({2, 3, 4}), dans_l_ordre=True)
        self.assertEqual(
            self.gestes()[2:],
            [("retiree-pour-l-ordre", 4), ("branchee", 3), ("branchee", 4)],
        )
        self.assertEqual(self.inodes()["event13"], avant["event13"], "le lien 2 n'a pas bougé")
        liens.appliquer(frozenset({1}))
        liens.appliquer(frozenset({1, 3}), dans_l_ordre=True)
        self.assertEqual(self.gestes()[-1], ("branchee", 3))
        self.assertNotIn("retiree-pour-l-ordre", [g for g, _p in self.gestes()[5:]])

    def test_au_depart_deux_arrivees_d_un_coup_se_rangent_sous_la_plus_basse(self):
        """La place 2 est posée; « 1 2 3 » arrive dans un même passage. Les places plus
        hautes à reposer sont celles au-dessus de la PLUS BASSE qui arrive (la 1), pas de
        la plus haute (la 3): la 2 part, puis 1, 2 et 3 arrivent dans l'ordre. Sans quoi
        la 2 garderait la case 0 devant la 1 (relecture du 7 décembre 2026, mutant M4)."""
        liens = mb.Liens(self.noeuds, self.racine, self.trace)
        liens.appliquer(frozenset({2}))
        avant = self.inodes()
        complet = liens.appliquer(frozenset({1, 2, 3}), dans_l_ordre=True)
        self.assertEqual(
            self.gestes()[1:],
            [
                ("retiree-pour-l-ordre", 2),
                ("branchee", 1),
                ("branchee", 2),
                ("branchee", 3),
            ],
        )
        self.assertNotEqual(self.inodes()["event13"], avant["event13"], "le lien 2 reposé")
        self.assertTrue(complet)

    def test_au_depart_la_place_qui_part_n_est_pas_reposee_pour_l_ordre(self):
        """Les places 2 et 3 sont posées; dans un même passage, la 3 part et la 1 arrive.
        Seule une place qui RESTE branchée se repose après la 1: la 3 part, la 2 part
        pour l'ordre, puis 1 et 2 arrivent. La 3 ne revient pas, pas même le temps d'un
        passage (relecture du 7 décembre 2026, mutant M5)."""
        liens = mb.Liens(self.noeuds, self.racine, self.trace)
        liens.appliquer(frozenset({2, 3}))
        complet = liens.appliquer(frozenset({1, 2}), dans_l_ordre=True)
        self.assertEqual(
            self.gestes()[2:],
            [
                ("debranchee", 3),
                ("retiree-pour-l-ordre", 2),
                ("branchee", 1),
                ("branchee", 2),
            ],
        )
        cible = str(self.racine / "dev/nel3ab")
        self.assertEqual(self.presents(), {"event12": f"{cible}/p1", "event13": f"{cible}/p2"})
        self.assertTrue(complet)

    def test_en_pleine_partie_la_place_qui_arrive_ne_fait_rien_bouger(self):
        """Le jumeau, hors de la fenêtre: une manette qui arrive prend la première case
        libre, comme sur une vraie console; les autres gardent la leur."""
        liens = mb.Liens(self.noeuds, self.racine, self.trace)
        liens.appliquer(frozenset({2, 4}))
        avant = self.inodes()
        liens.appliquer(frozenset({1, 2, 4}))
        self.assertEqual(self.gestes()[2:], [("branchee", 1)])
        apres = self.inodes()
        self.assertEqual((apres["event13"], apres["event10"]), (avant["event13"], avant["event10"]))

    def test_un_dossier_ou_rien_ne_se_pose_rend_faux_et_le_dit(self):
        dossier = self.racine / "dev/input"
        dossier.chmod(0o555)
        self.assertFalse(os.access(dossier, os.W_OK), "ce compte écrit malgré le mode 0555")
        liens = mb.Liens(self.noeuds, self.racine, self.trace)
        self.assertFalse(liens.appliquer(frozenset({1})))
        lignes = [json.loads(ligne) for ligne in self.trace.chemin.read_text().splitlines()]
        self.assertEqual([ligne["evenement"] for ligne in lignes], ["erreur"])
        self.assertIn("Permission denied", lignes[0]["texte"])


class SuiviDesLiens(unittest.TestCase):
    """`suivre_les_liens` dans ce processus, sur une horloge du test: chaque `time.sleep`
    du suiveur est un passage, et l'heure n'avance que de ce que le test dit."""

    def setUp(self):
        self.temporaire = tempfile.TemporaryDirectory()
        self.racine = Path(self.temporaire.name)
        self.pads = self.racine / "pads"
        self.pads.mkdir()
        noeuds = [f"/dev/input/event{n}" for n in (12, 13, 9, 10)]
        (self.pads / "devices.json").write_text(json.dumps(noeuds))
        (self.racine / "dev/input").mkdir(parents=True)
        (self.racine / "dev/nel3ab").mkdir()
        for place in range(1, 5):
            (self.racine / f"dev/nel3ab/p{place}").touch()
        (self.pads / "seats").write_text("2\n")
        self.moteur = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(self.moteur.wait)
        self.addCleanup(self.moteur.kill)

    def tearDown(self):
        self.temporaire.cleanup()

    def liens(self):
        return sorted(nom.name for nom in (self.racine / "dev/input").iterdir())

    def suivre(self, pendant_le_passage):
        options = argparse.Namespace(pid=self.moteur.pid)
        self.trace = mb.Trace(self.racine / "trace.jsonl")
        self.passages = []
        self.maintenant = 1000.0

        def passage(_secondes):
            self.passages.append(self.liens())
            pendant_le_passage(len(self.passages))

        horloge = mock.Mock(wraps=mb.time, sleep=passage, monotonic=lambda: self.maintenant)
        with mock.patch.object(mb, "time", horloge):
            mb.suivre_les_liens(options, self.trace, lambda: None, self.pads, self.racine)

    def gestes(self):
        return [
            (ligne["evenement"], ligne.get("place"))
            for ligne in map(json.loads, self.trace.chemin.read_text().splitlines())
            if ligne["evenement"] in ("branchee", "debranchee", "retiree-pour-l-ordre")
        ]

    def finir(self):
        self.moteur.kill()
        self.moteur.wait()

    def test_une_exception_rebranche_tout_avant_de_sortir(self):
        """Le mode des liens comme celui des nœuds: un suiveur qui tombe pose les quatre
        liens, jamais une place prise sans manette (mutant E de la relecture,
        `finally: pass`, resté vert sur tous les essais d'avant)."""

        class PanneError(Exception):
            pass

        def pendant(numero):
            if numero == 1:
                raise PanneError

        with self.assertRaises(PanneError):
            self.suivre(pendant)
        self.assertEqual(self.passages, [["event13"]], "seule la place 2 était branchée")
        self.assertEqual(self.liens(), ["event10", "event12", "event13", "event9"])

    def test_dans_la_fenetre_du_depart_la_place_1_reprend_la_premiere_case(self):
        """La place 2 assise au départ, la place 1 qui arrive 1 s plus tard: le lien 2 part
        et revient après le lien 1."""

        def pendant(numero):
            if numero == 1:
                self.maintenant += 1.0
                (self.pads / "seats").write_text("1 2\n")
            elif numero == 2:
                self.finir()

        self.suivre(pendant)
        self.assertEqual(
            self.gestes()[:4],
            [
                ("branchee", 2),
                ("retiree-pour-l-ordre", 2),
                ("branchee", 1),
                ("branchee", 2),
            ],
        )

    def test_apres_la_fenetre_du_depart_rien_ne_bouge(self):
        """Le jumeau: la même arrivée DEPART_S après la mise en place est une arrivée en
        pleine partie; le lien 2 reste, la place 1 prend la première case libre."""

        def pendant(numero):
            if numero == 1:
                self.maintenant += mb.DEPART_S
                (self.pads / "seats").write_text("1 2\n")
            elif numero == 2:
                self.finir()

        self.suivre(pendant)
        self.assertEqual(self.gestes()[:2], [("branchee", 2), ("branchee", 1)])
        self.assertNotIn("retiree-pour-l-ordre", [g for g, _p in self.gestes()])


if __name__ == "__main__":
    unittest.main()
