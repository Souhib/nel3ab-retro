"""Les contrats entre les trois chantiers de l'atelier LittleBigPlanet: ce qu'un côté écrit,
l'autre le lit.

Chaque essai fait écrire le VRAI écrivain dans un dossier temporaire (la préparation, la
synchronisation des comptes, la construction des modèles, le départ des services), puis lire le
VRAI lecteur (l'adaptateur de la salle, `commun.lire_config`, les commandes de l'import). Chacun
a son jumeau: une variante plausible du fichier, que le lecteur doit refuser, pour qu'« accepté »
ne soit pas vrai de tout.

Doubles: le faux docker des services (`essai_docker`), le faux RPCN et le faux Refresh des
outils (`essai`). Rien n'est lu dans le labo ni écrit sous ~/.config/nel3ab,
~/.local/state/nel3ab ou ~/.local/share/nel3ab: un crochet d'audit refuse toute ouverture
dessous pendant ce module.

Ce que ces essais ne prouvent pas: que RPCS3, Refresh, RPCN et PostgreSQL lisent ce que
l'adaptateur et les services écrivent, ni que le vrai Docker accepte ces commandes. C'est le
labo final.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from moteurs.rpcs3 import adaptateur
from moteurs.rpcs3.lbp import (
    commun,
    comptes,
    essai,
    essai_docker,
    importer,
    modeles,
    preparer,
    services,
    test_modeles,
    test_preparer,
)
from moteurs.rpcs3.lbp.essai_docker import FauxDocker
from moteurs.socle import lancement

DEPOT = Path(__file__).resolve().parents[3]
VECTEURS = DEPOT / "core/crates/emulator/person-key-vectors.json"
#: Le faux binaire de RPCN que la préparation installe ici, et son empreinte.
EMPREINTE_RPCN = hashlib.sha256(test_preparer.RPCN["rpcn"]).hexdigest()
UTILISATEUR = "1000:1000"

PRODUCTION = tuple(
    str(Path.home() / dossier)
    for dossier in (".config/nel3ab", ".local/state/nel3ab", ".local/share/nel3ab")
)
TOUCHES = ("open", "os.mkdir", "os.rename", "os.remove", "os.rmdir", "os.listdir", "os.scandir")
GARDE = [False]


def garde_de_production(evenement: str, arguments: tuple) -> None:
    if not GARDE[0] or evenement not in TOUCHES or not arguments:
        return
    chemin = arguments[0]
    if isinstance(chemin, str | bytes | os.PathLike):
        texte = os.path.abspath(os.fsdecode(chemin))
        if any(texte == dossier or texte.startswith(dossier + os.sep) for dossier in PRODUCTION):
            raise PermissionError(f"un essai des contrats a touché {texte}")


sys.addaudithook(garde_de_production)


def setUpModule():
    GARDE[0] = True


def tearDownModule():
    GARDE[0] = False


def vecteurs() -> list[tuple[str, str]]:
    """(adresse, dossier) des vecteurs que le worker et le salon partagent (`saves::folder_for`):
    le nom d'emplacement que la salle reçoit pour cette personne."""
    lus = json.loads(VECTEURS.read_text(encoding="utf-8"))["vecteurs"]
    return [(v["login"], v["dossier"]) for v in lus if v["dossier"] is not None]


class _Tampon:
    def __init__(self) -> None:
        self.texte = ""

    def write(self, texte: str) -> None:
        self.texte += texte

    def flush(self) -> None:
        return None


#: Le fichier des chiffres de l'archive au plus court que Refresh accepte (ADR D84).
CHIFFRES = {
    "format": services.FORMAT_CHIFFRES,
    "source": {},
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


def etat_docker() -> dict:
    """Le faux Docker d'une machine prête: les images, notre Refresh avec ses étiquettes."""
    etat = essai_docker.etat_neuf()
    etat["images"] = list(services.IMAGES.values())
    etat["etiquettes"] = {services.IMAGES["refresh"]: dict(services.ETIQUETTES_REFRESH)}
    return etat


class Maison:
    """Une maison d'essai préparée par le vrai `preparer.preparer`, avec le faux docker."""

    def __init__(self, dossier: Path, depot: Path = DEPOT) -> None:
        self.dossier = dossier
        self.r = services.racines(dossier / "maison")
        pieces = dossier / "pieces"
        pieces.mkdir(parents=True)
        archive = test_preparer.archive(pieces / "rpcn-linux.tar.gz", test_preparer.RPCN)
        correctif = pieces / "imported_patch.yml"
        correctif.write_bytes(test_preparer.CORRECTIF)
        configuration = pieces / "patch_config-actif.yml"
        configuration.write_bytes(test_preparer.CONFIG)
        source, index = test_preparer.magasin(pieces, test_preparer.RESSOURCES)
        empreintes = {
            "archive": test_preparer.sha256(archive.read_bytes()),
            "fichiers": {n: test_preparer.sha256(c) for n, c in test_preparer.RPCN.items()},
            "correctif": test_preparer.sha256(test_preparer.CORRECTIF),
            "config": test_preparer.sha256(test_preparer.CONFIG),
        }
        entrees = preparer.Entrees(archive, correctif, configuration, source, index, empreintes)
        self.docker = FauxDocker(etat_docker())
        with contextlib.redirect_stdout(io.StringIO()):
            preparer.preparer(self.r, entrees, self.docker, UTILISATEUR, depot=depot)
        # Les chiffres de l'archive (ADR D84), par leur seul écrivain.
        importer.ecrire_chiffres(CHIFFRES, dossier / "maison")
        self.lbp_json = self.r.config / "lbp.json"
        self.outils_json = self.r.config / preparer.OUTILS

    def contexte(
        self,
        titre: str = "bces01663",
        emplacement: Path | None = None,
        tenus: contextlib.ExitStack | None = None,
    ):
        """Ce que l'adaptateur lit d'une partie: ps3.json à côté du dossier `lbp/`, comme
        `~/.config/nel3ab/ps3.json` à côté de `~/.config/nel3ab/lbp/`, et ce que la salle
        tient jusqu'à sa fin (`tenus`)."""
        return SimpleNamespace(
            config={"lbp": "lbp.json"},
            configuration=self.r.config.parent / "ps3.json",
            titre=titre,
            emplacement=emplacement,
            tenus=contextlib.ExitStack() if tenus is None else tenus,
            # Le dossier runtime de la salle; sa racine nomme la salle (`nel3ab.room-root`).
            pads=self.dossier / "salles/1/room-switch-essai",
        )

    def atelier(self) -> adaptateur.Atelier:
        atelier = adaptateur.lire_l_atelier(self.contexte())
        if atelier is None:
            raise AssertionError("la clé lbp est posée: lbp.json doit se lire")
        return atelier

    def servir(self, action, *arguments) -> int:
        """Une commande des services contre le faux docker, son journal tu."""
        with (
            contextlib.redirect_stdout(io.StringIO()),
            mock.patch.dict(services.RPCN_FICHIERS, {"rpcn": EMPREINTE_RPCN}),
        ):
            return action(self.r, self.docker, *arguments)

    def demarrer(self) -> int:
        horloge = Horloge()
        return self.servir(services.demarrer, UTILISATEUR, horloge.attendre, horloge)

    def import_demarrer(self) -> int:
        horloge = Horloge()
        return self.servir(services.import_demarrer, UTILISATEUR, horloge.attendre, horloge)


class Horloge:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def attendre(self, secondes: float) -> None:
        self.t += secondes


class Essai(unittest.TestCase):
    def setUp(self):
        self.dossier = Path(tempfile.mkdtemp(prefix="lbp-contrats-"))
        self.addCleanup(shutil.rmtree, self.dossier, True)
        self.maison = Maison(self.dossier)


# --- lbp.json: la préparation l'écrit, la salle le lit ----------------------------------------


class LbpJson(Essai):
    def test_le_lbp_json_de_la_preparation_se_lit_par_la_salle(self):
        atelier = self.maison.atelier()
        lu = json.loads(self.maison.lbp_json.read_text())
        self.assertEqual(
            atelier,
            adaptateur.Atelier(
                reseau=services.JEU.nom,
                porteur=services.IMAGES["busybox"],
                rpcn=services.ADRESSE_RPCN,
                correctif=lu["correctif"],
                dossier_correctif=self.maison.r.figes / "correctif",
                modeles=self.maison.r.figes / "modeles",
                comptes=self.maison.r.config / "comptes",
            ),
        )
        # Le correctif que la préparation pose est celui que lbp.json nomme, octet pour octet.
        lus = adaptateur.lire_le_correctif(atelier)
        self.assertEqual(sorted(lus), sorted(adaptateur.CORRECTIF))
        for nom, octets in lus.items():
            self.assertEqual(octets, (atelier.dossier_correctif / nom).read_bytes())
        self.assertIn(b"10.213.62.11", lus["imported_patch.yml"])
        self.assertNotIn(b"10.213.61.11", lus["imported_patch.yml"])

    def test_jumeaux_un_lbp_json_hors_du_contrat_est_refuse_par_la_salle(self):
        bon = json.loads(self.maison.lbp_json.read_text())
        cas = {
            "chemin relatif": {**bon, "comptes": "comptes"},
            "chemin non normalisé": {**bon, "modeles": bon["modeles"] + "/"},
            "empreinte en majuscules": {
                **bon,
                "correctif": {k: v.upper() for k, v in bon["correctif"].items()},
            },
            "un fichier du correctif oublié": {
                **bon,
                "correctif": {"imported_patch.yml": bon["correctif"]["imported_patch.yml"]},
            },
            "porteur par étiquette": {**bon, "porteur": "busybox:1.37"},
            "rpcn par nom": {**bon, "rpcn": "rpcn.lbp"},
        }
        for nom, mauvais in cas.items():
            with self.subTest(cas=nom):
                self.maison.lbp_json.write_text(json.dumps(mauvais))
                with self.assertRaises(ValueError):
                    self.maison.atelier()
        self.maison.lbp_json.write_text(json.dumps(bon))
        self.maison.atelier()

    def test_jumeau_un_correctif_installe_change_est_refuse_par_la_salle(self):
        atelier = self.maison.atelier()
        installe = atelier.dossier_correctif / "patch_config.yml"
        installe.chmod(0o600)
        installe.write_bytes(installe.read_bytes() + b"# ajout\n")
        with self.assertRaisesRegex(ValueError, "is not the patch lbp.json names"):
            adaptateur.lire_le_correctif(atelier)


# --- un compte: la synchronisation l'écrit, la salle le lit ------------------------------------


class Compte(Essai):
    def setUp(self):
        super().setUp()
        self.banc = essai.Banc()
        self.addCleanup(self.banc.fermer)
        self.config = commun.lire_config(self.maison.outils_json)
        (self.login, self.dossier_personnel), (_, self.autre) = vecteurs()[:2]
        membre = comptes.Membre(self.login, "", 1, True, False)
        code = comptes.synchroniser(
            [membre],
            {self.login: "Aïn"},
            self.config.comptes,
            self.banc.relais,
            self.banc.refresh.cli,
            commun.Journal(_Tampon()),
            redemarrer=self.banc.refresh.redemarrer,
        )
        self.assertEqual(code, 0)
        self.atelier = self.maison.atelier()
        self.etat = self.dossier / "etat/ps3/bces01663"

    def test_le_dossier_des_comptes_est_le_meme_pour_les_outils_et_la_salle(self):
        self.assertEqual(self.config.comptes, self.atelier.comptes)

    def test_un_compte_ecrit_par_la_synchronisation_se_lit_par_la_salle(self):
        """L'emplacement que la salle reçoit est celui des vecteurs du worker; le compte de sa
        personne se lit, et celui d'une sauvegarde numérotée de la même personne aussi."""
        fichier = self.config.comptes / f"{self.dossier_personnel}.json"
        self.assertEqual(stat.S_IMODE(fichier.stat().st_mode), 0o600)
        for nom in (self.dossier_personnel, f"{self.dossier_personnel}-s2"):
            with self.subTest(emplacement=nom[-12:]):
                compte = adaptateur.lire_le_compte(self.atelier, self.etat / nom)
                self.assertIsNotNone(compte)
                self.assertEqual(compte.npid, "Ain")
                self.assertRegex(compte.mot_de_passe, r"^[0-9A-F]{64}$")
                self.assertEqual(
                    compte.mot_de_passe, json.loads(fichier.read_text())["mot_de_passe"]
                )
        # RPCN connaît ce compte sous ce mot de passe: la salle se connectera avec.
        self.assertEqual(self.banc.rpcn.comptes["ain"]["npid"], compte.npid)
        self.assertEqual(self.banc.rpcn.comptes["ain"]["mot_de_passe"], compte.mot_de_passe)

    def test_jumeaux_un_compte_lisible_par_d_autres_ou_celui_d_un_autre(self):
        fichier = self.config.comptes / f"{self.dossier_personnel}.json"
        slot = self.etat / self.dossier_personnel
        for mode in (0o640, 0o604):
            with self.subTest(mode=oct(mode)):
                fichier.chmod(mode)
                with self.assertRaisesRegex(ValueError, "readable by others"):
                    adaptateur.lire_le_compte(self.atelier, slot)
        fichier.chmod(0o600)
        self.assertIsNotNone(adaptateur.lire_le_compte(self.atelier, slot))
        # Une autre personne, un numéro qui n'en est pas un: aucun compte, hors ligne.
        self.assertIsNone(adaptateur.lire_le_compte(self.atelier, self.etat / self.autre))
        self.assertIsNone(
            adaptateur.lire_le_compte(self.atelier, self.etat / f"{self.dossier_personnel}-s1")
        )


# --- les modèles: l'outil les construit, la salle les vérifie et les copie -------------------


class Modeles(test_modeles.Banc):
    def setUp(self):
        super().setUp()
        self.maison = Maison(self.dossier / "m")
        self.atelier = self.maison.atelier()
        self.sortie = self.atelier.modeles
        niveaux = [self.niveau(100 + i, 1000 - i) for i in range(3)]
        essai.archive(self.archive, niveaux)
        modeles.construire_un(
            "lbp1",
            self.source("lbp1", "littlefart7", essai.littlefart("lbp1")),
            self.sortie,
        )
        modeles.construire_un(
            "lbp2",
            self.source("lbp2", "littlefart3", essai.littlefart("lbp2")),
            self.sortie,
        )
        modeles.construire_un(
            "lbp3",
            self.source("lbp3", "bigfart8", essai.bigfart(), {"USRDIR/littlefart19": b"local"}),
            self.sortie,
            self.archive,
            self.magasin,
            [n["id"] for n in niveaux],
        )

    def test_chaque_modele_construit_se_verifie_et_se_copie_dans_un_emplacement(self):
        """Pour chacun des trois disques: le modèle de son profil (BCES00611 se joue avec le
        profil BCES00141), vérifié contre son manifeste, copié tel quel."""
        self.assertEqual(sorted(adaptateur.PROFILS_LBP.values()), sorted(commun.TITRES.values()))
        for disque, profil in adaptateur.PROFILS_LBP.items():
            with self.subTest(disque=disque):
                modele = adaptateur.verifier_le_modele(self.sortie, profil)
                slot = self.dossier / "etat" / disque.lower() / "joueur-a"
                slot.mkdir(parents=True)
                self.assertEqual(adaptateur.copier_le_modele(slot, modele), "copie")
                copie = slot.joinpath(*adaptateur.PARTAGES["game"], f"{profil}_USER1")
                source = self.sortie / profil / f"{profil}_USER1"
                lus = {
                    p.relative_to(copie).as_posix(): p.read_bytes()
                    for p in copie.rglob("*")
                    if p.is_file()
                }
                attendus = {
                    p.relative_to(source).as_posix(): p.read_bytes()
                    for p in source.rglob("*")
                    if p.is_file()
                }
                self.assertEqual(lus, attendus)
                self.assertGreaterEqual(len(lus), 3)
                # Une seconde copie ne passe jamais par-dessus.
                self.assertEqual(adaptateur.copier_le_modele(slot, modele), "deja_la")

    def test_jumeaux_un_modele_change_apres_sa_construction_est_refuse(self):
        profil = "BCES00850"
        dossier = self.sortie / profil
        sfo = dossier / f"{profil}_USER1/PARAM.SFO"
        intrus = dossier / f"{profil}_USER1/USRDIR/intrus"
        sfo.chmod(0o644)
        sfo.write_bytes(b"autre")
        with self.assertRaisesRegex(ValueError, "is not the one manifeste.json names"):
            adaptateur.verifier_le_modele(self.sortie, profil)
        sfo.write_bytes(b"SFO lbp2")
        adaptateur.verifier_le_modele(self.sortie, profil)
        intrus.write_bytes(b"x")
        with self.assertRaisesRegex(ValueError, "does not hold exactly the files"):
            adaptateur.verifier_le_modele(self.sortie, profil)


# --- outils.json: la préparation l'écrit, les outils le lisent --------------------------------


class Outils(Essai):
    def test_outils_json_passe_le_lecteur_strict_des_outils(self):
        config = commun.lire_config(self.maison.outils_json)
        r = self.maison.r
        # Les adresses que le relais joint sont dans sa commande, et nulle part ailleurs.
        relais = config.relais
        self.assertEqual(relais[relais.index("--refresh") + 1], services.URL_REFRESH)
        self.assertEqual(relais[relais.index("--rpcn") + 1], services.ADRESSE_RPCN)
        self.assertEqual(relais[relais.index("--network") + 1], services.JEU.nom)
        self.assertNotIn("--port-rpcn", relais)
        # Les constantes des deux chantiers disent la même chose: le port par défaut du relais
        # est celui de RPCN.
        self.assertEqual(commun.REFRESH, services.URL_REFRESH)
        self.assertEqual(commun.RPCN, services.ADRESSE_RPCN)
        self.assertEqual(commun.PORT_RPCN, services.PORT_RPCN)
        self.assertEqual(commun.RESEAU_JEU, services.JEU.nom)
        self.assertTrue(commun.AVATAR.startswith(commun.REFRESH + "/"))
        self.assertEqual(
            config.relais,
            commun.argv_relais_docker(
                services.IMAGES["python"], depot=DEPOT, utilisateur=UTILISATEUR
            ),
        )
        self.assertEqual(config.refresh_cli, services.argv_refresh_cli(r, UTILISATEUR))
        self.assertEqual(
            (config.comptes, config.personnes, config.tailscaled),
            (
                r.config / "comptes",
                r.etat.parent / "people.json",
                comptes.TAILSCALED,
            ),
        )
        self.assertEqual(
            config.redemarrer_refresh, preparer.commande_des_services(DEPOT, "redemarrer-refresh")
        )
        self.assertIn(config.redemarrer_refresh[-1], services.ACTIONS)
        self.assertEqual(sorted(config.import_), sorted(commun.COMMANDES_IMPORT))
        self.assertEqual(config.verrou_services, r.etat / services.VERROU)
        for cle, argv in config.import_.items():
            self.assertEqual(argv[-1], preparer.COMMANDES_IMPORT[cle])
            self.assertIn(argv[-1], services.ACTIONS)
        # L'import peut partir de cette configuration.
        importer.LanceurCommandes(config, self.dossier / "relais.err")

    def test_jumeaux_un_outils_json_hors_du_contrat_est_refuse(self):
        bon = json.loads(self.maison.outils_json.read_text())
        sans_import = {k: v for k, v in bon.items() if k != "import"}
        cas = {
            "clé de trop": {**bon, "administration": {"nom": "nel3ab-admin"}},
            "adresse que personne ne lit": {**bon, "rpcn": "10.213.62.99"},
            "port que personne ne lit": {**bon, "port_rpcn": 31314},
            "commande d'import de trop": {**bon, "import": {**bon["import"], "vider": ["x"]}},
            "commande d'import manquante": {
                **bon,
                "import": {k: v for k, v in bon["import"].items() if k != "arreter"},
            },
            "contrôle de l'unité manquant": {
                **bon,
                "import": {k: v for k, v in bon["import"].items() if k != "verifier"},
            },
            "verrou commun manquant": {
                **bon,
                "import": {k: v for k, v in bon["import"].items() if k != "verrou"},
            },
            "verrou commun en chemin relatif": {
                **bon,
                "import": {**bon["import"], "verrou": "services.verrou"},
            },
            "pseudos en chemin relatif": {**bon, "personnes": "people.json"},
            "relais en texte": {**bon, "relais": " ".join(bon["relais"])},
        }
        for nom, mauvais in cas.items():
            with self.subTest(cas=nom):
                self.maison.outils_json.write_text(json.dumps(mauvais))
                with self.assertRaises(commun.ConfigError):
                    commun.lire_config(self.maison.outils_json)
        # Sans commandes d'import, la configuration se lit, mais l'import refuse de partir.
        self.maison.outils_json.write_text(json.dumps(sans_import))
        config = commun.lire_config(self.maison.outils_json)
        with self.assertRaisesRegex(commun.ConfigError, "pas de commandes `import`"):
            importer.LanceurCommandes(config, self.dossier / "relais.err")

    def test_la_ligne_de_commande_de_refresh_joint_la_base_de_l_unite_et_de_l_import(self):
        """`refresh_cli` part sur le réseau de la base et y trouve PostgreSQL à l'adresse de
        `db.json`, celui de l'unité comme celui de l'import. Les jumeaux: services arrêtés,
        elle échoue comme le vrai Refresh (139)."""
        config = commun.lire_config(self.maison.outils_json)
        docker = self.maison.docker

        def executer(argv, **_options):
            return docker(argv)

        cli = commun.CliRefresh(config.refresh_cli, executer)
        arguments = ["--new-user", "-u", "Ain", "-e", "a@nel3ab.invalid"]
        self.assertEqual(cli(arguments)[0], 125, "le réseau de la base n'existe pas encore")
        self.assertEqual(self.maison.demarrer(), 0)
        self.assertEqual(cli(arguments), (0, "The operation completed successfully.\n"))
        self.assertEqual(self.maison.servir(services.arreter), 0)
        self.assertEqual(cli(arguments)[0], 139, "l'unité arrêtée")
        self.assertEqual(self.maison.import_demarrer(), 0)
        self.assertEqual(cli(arguments)[0], 0)
        self.assertEqual(self.maison.servir(services.import_arreter), 0)
        self.assertEqual(cli(arguments)[0], 139, "l'import arrêté")
        self.assertEqual(docker.etat["cli"], [arguments, arguments])
        # Sa propre adresse vient de la plage automatique de la base, jamais .10 ni .11.
        lances = [a for a in docker.appels if "--label=nel3ab.lbp=cli" in a]
        self.assertEqual(len(lances), 5)
        self.assertTrue(all(f"--network={services.BASE.nom}" in a for a in lances))


# --- la chaîne entière: préparation, services, comptes, modèle, puis une salle ---------------


class Chaine(test_modeles.Banc):
    """Ce que la salle décide quand chaque chantier a fait sa part: en ligne quand les services
    tournent, hors ligne par la condition 4 quand ils sont arrêtés (le réseau du jeu retiré)."""

    def setUp(self):
        super().setUp()
        self.maison = Maison(self.dossier / "m")
        self.assertEqual(self.maison.demarrer(), 0)
        banc = essai.Banc()
        self.addCleanup(banc.fermer)
        config = commun.lire_config(self.maison.outils_json)
        login, self.personne = vecteurs()[0]
        code = comptes.synchroniser(
            [comptes.Membre(login, "Souhib", 1, True, False)],
            {},
            config.comptes,
            banc.relais,
            banc.refresh.cli,
            commun.Journal(_Tampon()),
            redemarrer=banc.refresh.redemarrer,
        )
        self.assertEqual(code, 0)
        modeles.construire_un(
            "lbp1",
            self.source("lbp1", "littlefart2", essai.littlefart("lbp1")),
            self.maison.atelier().modeles,
        )

    def decider(self, emplacement: str):
        slot = self.dossier / "etat/bces00611" / emplacement
        slot.mkdir(parents=True, exist_ok=True)
        # Une salle qui décide puis se ferme: ce qu'elle tient (le compte) est rendu.
        with (
            contextlib.ExitStack() as tenus,
            mock.patch.object(adaptateur, "executer", self.maison.docker),
        ):
            return adaptateur.decider_l_atelier(self.maison.contexte("bces00611", slot, tenus))

    def test_en_ligne_puis_hors_ligne_par_la_condition_4_quand_les_services_s_arretent(self):
        decision = self.decider(self.personne)
        self.assertTrue(decision.en_ligne, decision.raison)
        self.assertEqual(decision.compte.npid, "Souhib")
        self.assertEqual(decision.modele.nom, "BCES00141_USER1")
        self.assertEqual(decision.profil, "copie")
        self.assertEqual(decision.atelier.reseau, services.JEU.nom)
        with contextlib.redirect_stderr(io.StringIO()) as erreurs:
            self.assertEqual(self.maison.servir(services.arreter), 0)
        self.assertEqual(erreurs.getvalue(), "")
        decision = self.decider(self.personne)
        self.assertEqual((decision.condition, decision.raison), (4, lancement.RESEAU_ABSENT))
        # Le jumeau: les services repartis, la salle repart en ligne.
        self.assertEqual(self.maison.demarrer(), 0)
        self.assertTrue(self.decider(self.personne).en_ligne)

    def porteur_laisse(self, decision, salle: str) -> None:
        """Le porteur que `serve` a lancé pour cette décision, par la vraie commande du
        socle, laissé en marche dans le faux docker: le script de sa salle a été tué (B4)."""
        argv = lancement.commande_du_porteur(
            adaptateur.porteur_de(decision),
            f"{salle.replace('/', '-')}-porteur",
            self.maison.dossier / salle,
        )
        self.maison.docker.etat["conteneurs"][argv[argv.index("--name") + 1]] = {
            "etat": "running",
            "etiquettes": dict(
                argv[n + 1].split("=", 1) for n, v in enumerate(argv) if v == "--label"
            ),
            "argv": argv,
            "adresses": {},
            "volumes": {},
            "journal": "",
        }

    def test_le_porteur_d_une_autre_salle_sous_ce_compte_fait_partir_hors_ligne(self):
        """B4 (labo final bis du 7 décembre 2026), le compte écrit par la synchronisation:
        le porteur qu'une autre salle de la personne a laissé fait partir hors ligne. Le
        jumeau: celui de la même salle (`salles/1`, que `room_held` arrêtera) non."""
        decision = self.decider(self.personne)
        self.assertTrue(decision.en_ligne, decision.raison)
        self.porteur_laisse(decision, "salles/1")
        self.assertTrue(self.decider(self.personne).en_ligne)
        self.porteur_laisse(decision, "salles/2")
        decision = self.decider(self.personne)
        self.assertEqual((decision.condition, decision.raison), (5, adaptateur.COMPTE_EN_PARTIE))


class ImportCommeLOutil(unittest.TestCase):
    """Les commandes `import` d'outils.json, exécutées comme l'outil d'import les exécute
    (`importer.LanceurCommandes`): des sous-processus, depuis une copie du dépôt, le faux docker
    en tête du PATH. La copie ne change qu'une ligne: l'empreinte du binaire de RPCN."""

    def setUp(self):
        self.dossier = Path(tempfile.mkdtemp(prefix="lbp-import-"))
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
        copie.write_text(texte.replace(services.RPCN_FICHIERS["rpcn"], EMPREINTE_RPCN))
        self.maison = Maison(self.dossier / "m", depot=self.depot)
        self.config = commun.lire_config(self.maison.outils_json)
        etat = etat_docker()
        self.env = essai_docker.ecrire_programmes(self.dossier / "faux", etat)
        environnement = mock.patch.dict(
            os.environ, {**self.env, "HOME": str(self.maison.r.etat.parents[3])}
        )
        environnement.start()
        self.addCleanup(environnement.stop)
        self.lanceur = importer.LanceurCommandes(self.config, self.dossier / "relais.err")

    def etat(self) -> dict:
        return essai_docker.lire_etat(self.env)

    def verrou_commun_libre(self) -> bool:
        """Le verrou commun pris et rendu aussitôt, sans attendre, comme un départ de l'unité
        qui le trouverait libre."""
        try:
            with services.verrou(self.maison.r, attente=0):
                return True
        except services.RefusError:
            return False

    def test_demarrer_redemarrer_arreter_comme_l_outil(self):
        """Sous le verrou commun que l'import tient depuis son contrôle de l'unité: chaque
        commande le reprend sans l'attendre, et l'unité ne peut pas partir entre deux."""
        self.assertTrue(self.verrou_commun_libre())
        with self.lanceur.sans_l_unite():
            self.assertFalse(self.verrou_commun_libre())
            self.lanceur.demarrer()
            self.assertEqual(
                {n: c["etat"] for n, c in self.etat()["conteneurs"].items()},
                {"nel3ab-lbp-import-postgres": "running", "nel3ab-lbp-import-refresh": "running"},
            )
            self.assertFalse(self.verrou_commun_libre())
            self.lanceur.redemarrer_refresh()
            self.assertEqual(self.etat()["redemarrages"], ["nel3ab-lbp-import-refresh"])
            self.lanceur.arreter()
            self.assertEqual(self.etat()["conteneurs"], {})
            self.assertFalse(self.verrou_commun_libre())
        self.assertTrue(self.verrou_commun_libre())
        journaux = sorted(
            p.name.rsplit("-", 1)[0] for p in (self.maison.r.etat / "journaux").iterdir()
        )
        self.assertEqual(journaux, ["nel3ab-lbp-import-postgres", "nel3ab-lbp-import-refresh"])

    def test_la_commande_de_redemarrage_d_outils_json_redemarre_le_refresh_de_l_unite(self):
        """Celle que la synchronisation des comptes lance après une ligne de commande de
        Refresh: un sous-processus, depuis l'arbre qu'outils.json nomme, le faux docker en tête
        du PATH. Le jumeau: l'unité arrêtée, elle refuse et l'outil le voit."""
        with self.assertRaisesRegex(commun.RelaisError, "ne tourne pas"):
            commun.executer_commande(self.config.redemarrer_refresh)
        docker = FauxDocker(self.etat())
        horloge_ = Horloge()
        with (
            contextlib.redirect_stdout(io.StringIO()),
            mock.patch.dict(services.RPCN_FICHIERS, {"rpcn": EMPREINTE_RPCN}),
        ):
            self.assertEqual(
                services.demarrer(self.maison.r, docker, UTILISATEUR, horloge_.attendre, horloge_),
                0,
            )
        Path(self.env["NEL3AB_LBP_FAUX_ETAT"]).write_text(json.dumps(docker.etat))
        # Ce que la commande dit, rendu pour le journal de la synchronisation.
        self.assertEqual(
            commun.executer_commande(self.config.redemarrer_refresh),
            [
                {"redemarre": "nel3ab-lbp-refresh"},
                {"repondent": ["nel3ab-lbp-refresh", "nel3ab-lbp-rpcn"]},
            ],
        )
        self.assertEqual(self.etat()["redemarrages"], ["nel3ab-lbp-refresh"])

    def test_jumeau_l_import_refuse_pendant_que_l_unite_tourne(self):
        """Le contrôle de l'unité, par la commande `verifier` d'outils.json: les services de
        l'unité tournent, il refuse (10) sans rien lancer, et rend le verrou commun."""
        etat = self.etat()
        etat["conteneurs"]["nel3ab-lbp-postgres"] = {
            "etat": "running",
            "etiquettes": {"nel3ab.lbp": "service"},
            "argv": [],
            "adresses": {},
            "volumes": {},
            "journal": "",
        }
        Path(self.env["NEL3AB_LBP_FAUX_ETAT"]).write_text(json.dumps(etat))
        entree = False
        with (
            self.assertRaisesRegex(
                importer.ImportRefuseError, r"a rendu 10: .*les services de l'unité tournent"
            ),
            self.lanceur.sans_l_unite(),
        ):
            entree = True
        self.assertFalse(entree)
        self.assertEqual(sorted(self.etat()["conteneurs"]), ["nel3ab-lbp-postgres"])
        self.assertEqual([a[:2] for a in self.etat()["appels"] if a[1:2] == ["run"]], [])
        self.assertTrue(self.verrou_commun_libre())
        # Hors du contrôle, `import-demarrer` refuse lui aussi, sous son propre verrou.
        with self.assertRaisesRegex(commun.RelaisError, "les services de l'unité tournent"):
            self.lanceur.demarrer()
        self.assertEqual(sorted(self.etat()["conteneurs"]), ["nel3ab-lbp-postgres"])

    def test_un_depart_de_l_unite_en_cours_refuse_l_import_sans_attendre(self):
        """Le verrou commun tenu par un départ, un arrêt ou une copie de l'unité: l'import
        refuse aussitôt, avant même la commande `verifier`."""
        with (
            services.verrou(self.maison.r, attente=0),
            self.assertRaisesRegex(importer.ImportRefuseError, "un départ, un arrêt"),
            self.lanceur.sans_l_unite(),
        ):
            pass
        self.assertEqual(self.etat()["appels"], [])


if __name__ == "__main__":
    unittest.main()
