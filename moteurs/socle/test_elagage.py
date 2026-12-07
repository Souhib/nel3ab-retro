"""L'élagage des copies `backups/` d'un emplacement (ADR D80).

Ce qui rend ces essais capables d'échouer pour la bonne raison:

- la règle seule (`Regle`): la borne des vingt avec ses deux voisins, l'ordre lu
  dans le nom et non dans la date du dossier, la copie qui vient d'être faite
  gardée même quand des copies posées là se disent plus récentes (et son jumeau
  qui la retire sans `garder`, preuve que la disposition la met bien en cause),
  ce qui n'est pas une copie ni compté ni retiré, les liens jamais suivis, même
  quand `backups` devient un lien pendant l'élagage, une copie qui résiste dite
  sans arrêter la partie;
- le même texte (`MemeTexte`): la copie de `docker/switch-room.py` a l'arbre de
  celle du socle, et un écart d'un seul côté est nommé;
- les branchements (`Branchements`): chacune des sept fonctions `backup` élague
  après sa copie, et pas quand sa copie échoue; la restauration de la Switch
  garde la copie qu'elle va lire;
- la salle lancée comme le worker la lance (`CommeLeWorker`): le vrai script de
  chaque console, dans un `/usr/bin/python3` neuf sur le banc doré, avec un
  emplacement qui porte déjà 25 copies, garde les vingt plus récentes, ses deux
  nouvelles comprises, et rend les mêmes commandes Docker que son doré.
"""

import ast
import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

DEPOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
sys.path.insert(0, str(DEPOT / "docker/dore"))

import banc  # noqa: E402 -- docker/dore n'est pas un paquet: son chemin vient d'être posé
import scenarios  # noqa: E402 -- même raison que banc, juste au-dessus

from moteurs.pcsx2 import adaptateur as pcsx2  # noqa: E402 -- après le chemin du banc
from moteurs.rpcs3 import adaptateur as rpcs3  # noqa: E402 -- après le chemin du banc
from moteurs.shadps4 import adaptateur as shadps4  # noqa: E402 -- après le chemin du banc
from moteurs.socle import elagage  # noqa: E402 -- après le chemin du banc
from moteurs.xenia import adaptateur as xenia  # noqa: E402 -- après le chemin du banc

SWITCH = DEPOT / "docker/switch-room.py"
GARDE = "contenu de l'hote, a garder\n"


def charger(nom: str, fichier: str):
    """Un script de docker/ chargé comme le fait son voisin (`importlib`, par chemin)."""
    spec = importlib.util.spec_from_file_location(nom, DEPOT / "docker" / fichier)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


switch = charger("switch_room_elagage", "switch-room.py")
switch2 = charger("switch2_room_elagage", "switch2-room.py")
xbox = charger("xbox360_room_elagage", "xbox360-room.py")
outil = charger("switch_saves_elagage", "switch-saves.py")


def copie(jour: int, ns: int | None = 1) -> str:
    """Le nom d'une copie de `backup` faite le `jour` novembre 2026 à midi UTC."""
    return f"202611{jour:02d}T120000" + ("" if ns is None else f"-{ns}")


def poser(emplacement: Path, *noms: str) -> None:
    """Des copies comme `backup` les laisse: un dossier daté, une partie dedans."""
    for nom in noms:
        (emplacement / "backups" / nom / "partie").mkdir(parents=True)
        (emplacement / "backups" / nom / "partie/SAVE").write_bytes(nom.encode())


def arabe_indien(nom: str) -> str:
    """Le même nom écrit en chiffres arabes-indiens, que `\\d` reconnaît et `[0-9]` non."""
    return "".join(chr(0x0660 + int(c)) if c.isdigit() else c for c in nom)


def restantes(emplacement: Path) -> list[str]:
    return sorted(entree.name for entree in (emplacement / "backups").iterdir())


class Hote:
    """Un dossier de l'hôte hors de l'emplacement, et ses témoins."""

    def __init__(self, racine: Path) -> None:
        self.dossier = racine / "hote"
        self.dossier.mkdir()

    def arbre(self) -> list[tuple[str, str]]:
        return sorted(
            (str(p.relative_to(self.dossier)), p.read_text() if p.is_file() else "/")
            for p in self.dossier.rglob("*")
        )


@contextlib.contextmanager
def emplacement_jetable():
    with tempfile.TemporaryDirectory() as temporaire:
        racine = Path(temporaire)
        slot = racine / "state/0100abcdef012000/neuve"
        slot.mkdir(parents=True)
        yield racine, slot


def elaguer(slot: Path, garder=()) -> tuple[list[str], str]:
    """`elaguer` et ce qu'il écrit sur la sortie d'erreur."""
    flux = io.StringIO()
    with contextlib.redirect_stderr(flux):
        retirees = elagage.elaguer(slot, garder)
    return retirees, flux.getvalue()


class Regle(unittest.TestCase):
    def test_garde_les_vingt_plus_recentes_et_retire_les_autres(self):
        with emplacement_jetable() as (_racine, slot):
            poser(slot, *(copie(jour) for jour in range(1, 26)))
            retirees, flux = elaguer(slot, (copie(25),))
            self.assertEqual(retirees, [copie(jour) for jour in range(1, 6)])
            self.assertEqual(restantes(slot), [copie(jour) for jour in range(6, 26)])
            self.assertEqual(
                json.loads(flux),
                {"copies_retirees": retirees, "copies_non_retirees": []},
            )

    def test_la_borne_vingt_rien_vingt_et_une_la_plus_ancienne(self):
        for nombre, attendu in ((20, []), (21, [copie(1)])):
            with self.subTest(copies=nombre), emplacement_jetable() as (_racine, slot):
                poser(slot, *(copie(jour) for jour in range(1, nombre + 1)))
                retirees, flux = elaguer(slot, (copie(nombre),))
                self.assertEqual(retirees, attendu)
                self.assertEqual(len(restantes(slot)), 20)
                # Rien de retiré, rien d'écrit: les fichiers dorés n'en voient rien.
                self.assertEqual(flux == "", attendu == [])

    def test_l_ordre_vient_du_nom_pas_de_la_date_du_dossier(self):
        """Trois copies du 1er novembre dans la même seconde: sans nanosecondes (la
        Switch, la première de sa seconde), puis 9 et 10. L'ordre des chiffres n'est
        pas celui des caractères (« -10 » avant « -9 »), et la date de modification
        des dossiers dit l'inverse du nom."""
        with emplacement_jetable() as (_racine, slot):
            vieilles = [copie(1, None), copie(1, 9), copie(1, 10)]
            recentes = [copie(jour) for jour in range(2, 21)]
            poser(slot, *vieilles, *recentes)
            for rang, nom in enumerate(vieilles + recentes):
                quand = 2_000_000_000 - rang * 1000
                os.utime(slot / "backups" / nom, (quand, quand))
            retirees, _flux = elaguer(slot, (copie(20),))
            self.assertEqual(retirees, [copie(1, None), copie(1, 9)])
            self.assertIn(copie(1, 10), restantes(slot))

    def test_la_copie_qui_vient_d_etre_faite_est_gardee(self):
        """Vingt copies posées là se disent de 2099: la copie faite maintenant est la
        plus ancienne au rang des noms, et elle reste."""
        futures = [f"2099010{jour}T000000-1" for jour in range(1, 10)]
        futures += [f"209901{jour}T000000-1" for jour in range(10, 21)]
        for garder, gardee in (((copie(22),), True), ((), False)):
            with self.subTest(garder=garder), emplacement_jetable() as (_racine, slot):
                poser(slot, copie(22), *futures)
                retirees, _flux = elaguer(slot, garder)
                self.assertEqual((slot / "backups" / copie(22)).is_dir(), gardee)
                self.assertEqual(retirees, [] if gardee else [copie(22)])
                self.assertEqual(sorted(futures), sorted(set(restantes(slot)) - {copie(22)}))

    def test_une_copie_ancienne_nommee_par_garder_reste(self):
        with emplacement_jetable() as (_racine, slot):
            poser(slot, *(copie(jour) for jour in range(1, 26)))
            retirees, _flux = elaguer(slot, (copie(25), copie(1)))
            self.assertEqual(retirees, [copie(jour) for jour in range(2, 6)])
            self.assertEqual(restantes(slot), [copie(1), *(copie(j) for j in range(6, 26))])

    def test_ce_qui_n_est_pas_une_copie_n_est_ni_compte_ni_retire(self):
        """Des noms presque datés, une date impossible, des chiffres arabes-indiens, un
        fichier et un lien au nom d'une copie: tous plus anciens que les vraies copies.
        Vingt vraies copies et eux: rien ne part. Le jumeau: une vingt et unième vraie
        copie, plus ancienne qu'eux tous, part seule."""
        etrangers_dossiers = [
            "posee-par-le-conteneur",
            "20261101T120000-1.old",
            "x20261101T120000",
            "20261101T120000-",
            "20261101t120000",
            "20261301T120000-1",
            "20261101T250000-1",
            arabe_indien(copie(1, None)),
            # La date est lue par `strptime`, qui refuse ces chiffres; les nanosecondes
            # ne le sont que par `[0-9]`.
            f"{copie(1, None)}-{arabe_indien('7')}",
        ]
        for vingt_et_une in (False, True):
            with (
                self.subTest(vingt_et_une=vingt_et_une),
                emplacement_jetable() as (racine, slot),
            ):
                hote = Hote(racine)
                (hote.dossier / "SAVE").write_text(GARDE)
                poser(slot, *(copie(jour) for jour in range(6, 26)), *etrangers_dossiers)
                if vingt_et_une:
                    poser(slot, "20201231T000000-1")
                (slot / "backups" / copie(2)).write_text(GARDE)
                (slot / "backups" / copie(3)).symlink_to(hote.dossier)
                avant = hote.arbre()
                retirees, flux = elaguer(slot, (copie(25),))
                self.assertEqual(retirees, ["20201231T000000-1"] if vingt_et_une else [])
                self.assertEqual(
                    restantes(slot),
                    sorted(
                        [copie(jour) for jour in range(6, 26)]
                        + etrangers_dossiers
                        + [copie(2), copie(3)]
                    ),
                )
                self.assertEqual((slot / "backups" / copie(2)).read_text(), GARDE)
                self.assertTrue((slot / "backups" / copie(3)).is_symlink())
                self.assertEqual(hote.arbre(), avant)
                # Ni un fichier ni un lien n'ont été essayés: aucune copie n'a résisté.
                attendu = {"copies_retirees": retirees, "copies_non_retirees": []}
                self.assertEqual(json.loads(flux) if flux else None, attendu if retirees else None)

    def test_un_lien_a_la_place_de_backups_est_refuse(self):
        with emplacement_jetable() as (racine, slot):
            hote = Hote(racine)
            for jour in range(1, 26):
                (hote.dossier / copie(jour)).mkdir()
                (hote.dossier / copie(jour) / "SAVE").write_text(GARDE)
            (slot / "backups").symlink_to(hote.dossier)
            avant = hote.arbre()
            with self.assertRaises(OSError):
                elaguer(slot, (copie(25),))
            self.assertEqual(hote.arbre(), avant)

    def test_un_lien_dans_une_copie_est_retire_sans_etre_suivi(self):
        with emplacement_jetable() as (racine, slot):
            hote = Hote(racine)
            (hote.dossier / "dossier").mkdir()
            (hote.dossier / "dossier/SAVE").write_text(GARDE)
            (hote.dossier / "fichier").write_text(GARDE)
            poser(slot, *(copie(jour) for jour in range(1, 22)))
            vieille = slot / "backups" / copie(1)
            (vieille / "vers-un-dossier").symlink_to(hote.dossier / "dossier")
            (vieille / "partie/vers-un-fichier").symlink_to(hote.dossier / "fichier")
            avant = hote.arbre()
            retirees, _flux = elaguer(slot, (copie(21),))
            self.assertEqual(retirees, [copie(1)])
            # Le jumeau: la copie, sa partie et ses liens sont partis.
            self.assertFalse(os.path.lexists(vieille))
            self.assertEqual(hote.arbre(), avant)

    def test_backups_devenu_lien_pendant_l_elagage_ne_mene_pas_ailleurs(self):
        """`backups` est remplacé par un lien vers l'hôte après son ouverture, et l'hôte
        y porte les mêmes noms: le retrait passe par le descripteur ouvert, jamais par
        le chemin, et le vrai dossier est élagué."""
        with emplacement_jetable() as (racine, slot):
            hote = Hote(racine)
            noms = [copie(jour) for jour in range(1, 26)]
            poser(slot, *noms)
            for nom in noms:
                (hote.dossier / nom).mkdir()
                (hote.dossier / nom / "SAVE").write_text(GARDE)
            avant = hote.arbre()
            vrai_listdir = os.listdir

            def remplacer_puis_lister(fd):
                (slot / "backups").rename(slot / "backups.vrai")
                (slot / "backups").symlink_to(hote.dossier)
                return vrai_listdir(fd)

            with patch.object(elagage.os, "listdir", remplacer_puis_lister):
                retirees, _flux = elaguer(slot, (copie(25),))
            self.assertEqual(retirees, noms[:5])
            self.assertEqual(hote.arbre(), avant)
            self.assertEqual(sorted(p.name for p in (slot / "backups.vrai").iterdir()), noms[5:])

    def test_une_copie_qui_resiste_est_dite_et_la_suivante_essayee(self):
        with emplacement_jetable() as (_racine, slot):
            poser(slot, *(copie(jour) for jour in range(1, 23)))
            vrai_rmtree = shutil.rmtree

            def refuser_la_premiere(nom, **options):
                if nom == copie(1):
                    raise PermissionError(13, "Permission denied")
                return vrai_rmtree(nom, **options)

            with patch.object(elagage.shutil, "rmtree", refuser_la_premiere):
                retirees, flux = elaguer(slot, (copie(22),))
            self.assertEqual(retirees, [copie(2)])
            self.assertEqual(
                json.loads(flux),
                {
                    "copies_retirees": [copie(2)],
                    "copies_non_retirees": [{"copie": copie(1), "erreur": "Permission denied"}],
                },
            )
            self.assertIn(copie(1), restantes(slot))

    def test_un_shutil_qui_ne_retire_pas_par_descripteur_ne_retire_rien(self):
        """Un `shutil` chargé sans le vrai `os.stat` (le banc doré jusqu'au 6 décembre
        2026) refuse `rmtree(dir_fd=)`: rien n'est retiré par un chemin, rien ne lève,
        et chaque copie qui aurait dû partir est dite."""
        with emplacement_jetable() as (_racine, slot):
            poser(slot, *(copie(jour) for jour in range(1, 23)))
            # Le refus que rend un `shutil` sans retrait par descripteur, simulé sur
            # `rmtree` lui-même: changer `shutil._use_fd_functions` ne suffit qu'avant
            # Python 3.13; à partir de 3.14, `shutil` choisit sa façon de retirer à son
            # import (vu le 7 décembre 2026: la CI rouge, 3.14.7 rouge ici, 3.12 et 3.13 verts).
            refuse = NotImplementedError("dir_fd unavailable on this platform")
            with patch.object(shutil, "rmtree", side_effect=refuse):
                retirees, flux = elaguer(slot, (copie(22),))
            self.assertEqual(retirees, [])
            self.assertEqual(len(restantes(slot)), 22)
            refus = "dir_fd unavailable on this platform"
            self.assertEqual(
                json.loads(flux)["copies_non_retirees"],
                [{"copie": copie(1), "erreur": refus}, {"copie": copie(2), "erreur": refus}],
            )


def definitions(texte: str) -> dict[str, str]:
    """Les fonctions et les affectations de premier niveau d'un module, par nom."""
    trouvees = {}
    for noeud in ast.parse(texte).body:
        if isinstance(noeud, ast.FunctionDef):
            trouvees[noeud.name] = ast.dump(noeud)
        elif isinstance(noeud, ast.Assign) and len(noeud.targets) == 1:
            cible = noeud.targets[0]
            if isinstance(cible, ast.Name):
                trouvees[cible.id] = ast.dump(noeud)
    return trouvees


RECOPIES = ("COPIES_GARDEES", "COPIE", "elaguer")


def ecarts(socle: str, origine: str) -> list[str]:
    a, b = definitions(socle), definitions(origine)
    return [nom for nom in RECOPIES if a.get(nom) is None or a.get(nom) != b.get(nom)]


class MemeTexte(unittest.TestCase):
    def test_la_copie_de_switch_room_est_celle_du_socle(self):
        socle = (DEPOT / "moteurs/socle/elagage.py").read_text(encoding="utf-8")
        self.assertEqual(ecarts(socle, SWITCH.read_text(encoding="utf-8")), [])

    def test_un_ecart_d_un_seul_cote_est_nomme(self):
        socle = (DEPOT / "moteurs/socle/elagage.py").read_text(encoding="utf-8")
        origine = SWITCH.read_text(encoding="utf-8")
        for nom, avant, apres in (
            ("COPIES_GARDEES", "COPIES_GARDEES = 20\n", "COPIES_GARDEES = 21\n"),
            ("COPIE", '(?:-([0-9]+))?")', '(?:-([0-9]*))?")'),
            ("elaguer", "            if nom in garder:\n", "            if not garder:\n"),
        ):
            with self.subTest(nom=nom):
                self.assertEqual(origine.count(avant), 1)
                self.assertEqual(ecarts(socle, origine.replace(avant, apres)), [nom])


def source_switch(slot: Path) -> None:
    (slot / "data/bis/user/save/1/0").mkdir(parents=True, exist_ok=True)
    (slot / "data/bis/user/save/1/0/save7.dat").write_bytes(b"partie")


def source_switch2(slot: Path) -> None:
    (slot / switch2.NAND / "user/save").mkdir(parents=True, exist_ok=True)
    (slot / switch2.NAND / "user/save/progress.dat").write_bytes(b"partie")


def source_xenia(slot: Path) -> None:
    (slot / "xenia/content/E03/partie").mkdir(parents=True, exist_ok=True)
    (slot / "xenia/content/E03/partie/SAVE").write_bytes(b"partie")


def source_pcsx2(slot: Path) -> None:
    (slot / "pcsx2/PCSX2/memcards").mkdir(parents=True, exist_ok=True)
    (slot / "pcsx2/PCSX2/memcards/Mcd001.ps2").write_bytes(b"partie")


def source_rpcs3(slot: Path) -> None:
    dossier = slot.joinpath(*rpcs3.SAUVEGARDES, "00000001/savedata/BLES01764-NARUTO_STORM3-")
    dossier.mkdir(parents=True, exist_ok=True)
    (dossier / "STORM3.S").write_bytes(b"partie")


def source_shadps4(slot: Path) -> None:
    (slot / "xdg/shadPS4/home/1000/savedata").mkdir(parents=True, exist_ok=True)
    (slot / "xdg/shadPS4/home/1000/savedata/SAVE").write_bytes(b"partie")


#: Chaque fonction `backup` qui fait une copie datée, et ce qu'elle copie.
SALLES = (
    ("switch", switch.backup, source_switch),
    ("switch2", switch2.backup, source_switch2),
    ("xbox360", xbox.backup, source_xenia),
    ("xenia", xenia.backup, source_xenia),
    ("pcsx2", pcsx2.backup, source_pcsx2),
    ("rpcs3", rpcs3.backup, source_rpcs3),
    ("shadps4", shadps4.backup, source_shadps4),
)


class Branchements(unittest.TestCase):
    def test_chaque_backup_elague_apres_sa_copie(self):
        for nom, backup, source in SALLES:
            with self.subTest(salle=nom), emplacement_jetable() as (_racine, slot):
                source(slot)
                anciennes = [copie(jour) for jour in range(1, 26)]
                poser(slot, *anciennes, "posee-par-le-conteneur")
                with contextlib.redirect_stderr(io.StringIO()):
                    faite = backup(slot)
                self.assertTrue(faite.is_dir())
                self.assertEqual(
                    restantes(slot),
                    sorted([*anciennes[6:], faite.name, "posee-par-le-conteneur"]),
                )

    def test_une_copie_qui_echoue_ne_retire_rien(self):
        for nom, backup, source in SALLES:
            with self.subTest(salle=nom), emplacement_jetable() as (_racine, slot):
                source(slot)
                anciennes = [copie(jour) for jour in range(1, 26)]
                poser(slot, *anciennes)

                def copie_ratee(*_arguments, **_options):
                    raise OSError(28, "No space left on device")

                with patch.object(shutil, "copytree", copie_ratee), self.assertRaises(OSError):
                    backup(slot)
                self.assertTrue(set(anciennes) <= set(restantes(slot)))

    def test_la_restauration_garde_la_copie_qu_elle_va_lire(self):
        """La plus ancienne de vingt et une copies est restaurée: `restore` fait d'abord
        une copie de l'état présent, qui élague, puis lit la copie choisie."""
        with emplacement_jetable() as (_racine, slot):
            source_switch(slot)
            (slot / "data/bis/user/save/1/0/save7.dat").write_bytes(b"partie d'aujourd'hui")
            anciennes = [copie(jour) for jour in range(1, 22)]
            poser(slot, *anciennes)
            ancienne = slot / "backups" / copie(1) / "save/1/0"
            ancienne.mkdir(parents=True)
            (ancienne / "save7.dat").write_bytes(b"partie d'avant")
            with contextlib.redirect_stderr(io.StringIO()):
                outil.restore(slot, copie(1))
            self.assertEqual(
                (slot / "data/bis/user/save/1/0/save7.dat").read_bytes(), b"partie d'avant"
            )
            # Le jumeau: la copie de l'état présent a bien élagué, la suivante est partie.
            self.assertNotIn(copie(2), restantes(slot))


#: Un scénario doré de chaque console, et chaque script qui le sert.
CONSOLES = (
    ("switch-neuve", "docker/switch-room.py", source_switch),
    ("switch2-defaut", "docker/switch2-room.py", source_switch2),
    ("x360-captures", "docker/xbox360-room.py", source_xenia),
    ("x360-captures", "docker/xbox360-room-socle.py", source_xenia),
    ("ps2-defaut", "docker/ps2-room.py", source_pcsx2),
    ("ps3-deja-joue", "docker/ps3-room.py", source_rpcs3),
    ("ps4-defaut", "docker/ps4-room.py", source_shadps4),
)

#: L'heure du banc (amorce.py): les deux copies de la partie portent cette date, la
#: première de la Switch sans nanosecondes.
HEURE_DU_BANC = "20261122T000000"


def avec_vingt_cinq_copies(scenario: banc.Scenario, source) -> banc.Scenario:
    """Le scénario, avec un emplacement qui porte déjà 25 copies et une entrée étrangère."""

    def preparer(racine: Path) -> dict | None:
        config = scenario.preparer(racine)
        slot = Path(config["state"]) / scenario.titre.lower() / scenario.emplacement
        source(slot)
        poser(slot, *(copie(jour) for jour in range(1, 26)), "posee-par-le-conteneur")
        return config

    return replace(scenario, preparer=preparer)


def copies_du_releve(releve: dict) -> list[str]:
    return sorted(
        chemin.rstrip("/").rsplit("/", 1)[-1]
        for genre, _mode, chemin in (ligne.split(" ", 2) for ligne in releve["arbre"])
        if genre == "d" and chemin.rstrip("/").split("/")[-2:-1] == ["backups"]
    )


class CommeLeWorker(unittest.TestCase):
    maxDiff = None

    def test_chaque_salle_garde_ses_vingt_copies_les_plus_recentes(self):
        with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as executeur:
            futurs = {
                (nom, script): executeur.submit(
                    banc.lancer, avec_vingt_cinq_copies(scenarios.TOUS[nom], source), script
                )
                for nom, script, source in CONSOLES
            }
            releves = {cle: futur.result() for cle, futur in futurs.items()}
        for (nom, script), releve in releves.items():
            with self.subTest(scenario=nom, script=script):
                self.assertEqual(releve["erreur"], banc.lire_dore(nom)["erreur"])
                # Les commandes Docker sont celles du doré: l'élagage n'en ajoute aucune.
                self.assertEqual(releve["commandes"], banc.lire_dore(nom)["commandes"])
                trouvees = copies_du_releve(releve)
                nouvelles = [c for c in trouvees if c.startswith(HEURE_DU_BANC)]
                self.assertEqual(len(nouvelles), 2)
                self.assertEqual(
                    trouvees,
                    sorted(
                        [
                            *(copie(jour) for jour in range(8, 26)),
                            *nouvelles,
                            "posee-par-le-conteneur",
                        ]
                    ),
                )
                lignes = [
                    json.loads(ligne)
                    for ligne in releve["flux"]["stderr"].splitlines()
                    if ligne.startswith('{"copies_retirees"')
                ]
                self.assertEqual(
                    [ligne["copies_retirees"] for ligne in lignes],
                    [[copie(jour) for jour in range(1, 7)], [copie(7)]],
                )


if __name__ == "__main__":
    unittest.main()
