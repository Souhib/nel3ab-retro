"""L'import rejouable, contre un faux Refresh aussi strict que le vrai, derrière le vrai relais.

Le faux Refresh refuse la 16e publication en 900 s par utilisateur (429), une
racine déjà publiée (400), une racine absente du magasin (404), et une
publication sous le rôle Trusted en lecture seule (401). Son limiteur vit en
mémoire et un redémarrage le vide. Le plan vient d'une petite archive SQLite et
d'un petit magasin faits ici : aucun essai ne lit l'archive du labo.

Ce que ces essais ne prouvent pas : la durée d'un vrai import de 2 541
niveaux, ni qu'un vrai Refresh redémarré par les commandes des services
réponde ensuite (le labo final le mesure).
"""

import contextlib
import fcntl
import hashlib
import io
import json
import os
import signal
import sqlite3
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from moteurs.rpcs3.lbp import commun, essai, importer, preparer, services


def sha1(texte: str) -> str:
    return hashlib.sha1(texte.encode(), usedforsecurity=False).hexdigest()


def entree(ident: int, jeu: str, racine: str | None = None, **autres) -> dict:
    return {
        "id_archive": ident,
        "jeu": jeu,
        "titre": f"Niveau {ident}",
        "description": f"Archive 2023 | créateur auteur{ident} | 5000 coeurs | 9 parties",
        "auteur": f"auteur{ident}",
        "coeurs": 5000,
        "parties": 9,
        "racine": racine or sha1(f"racine {ident}"),
        "icone": sha1(f"icone {ident}"),
        "icone_absente": False,
        "x": 1,
        "y": 2,
        "min": 1,
        "max": 4,
        "verrouille": False,
        "sous_niveau": False,
        "copiable": 0,
        "type": "",
        "aventure": False,
        "fond": None,
        "meme_racine_que": None,
        **autres,
    }


def plan_de(par_jeu: dict[str, int]) -> list[dict]:
    plan, ident = [], 1000
    for jeu, nombre in par_jeu.items():
        for _ in range(nombre):
            ident += 1
            plan.append(entree(ident, jeu))
    return plan


class LanceurFaux(importer.Lanceur):
    """`unite_tourne`: les services de l'unité tournent, et le contrôle refuse comme la
    commande `verifier` (code 10). Le Refresh du banc est alors celui de l'unité."""

    def __init__(self, banc: essai.Banc, unite_tourne: bool = False) -> None:
        self.banc = banc
        self.etapes: list[str] = []
        self.unite_tourne = unite_tourne
        self.tenu = False
        #: Les gestes faits sans le verrou commun: aucun, si l'import le prend d'abord.
        self.hors_verrou: list[str] = []

    @contextlib.contextmanager
    def sans_l_unite(self):
        self.etapes.append("unite")
        if self.unite_tourne:
            raise importer.ImportRefuseError(
                'contrôle de l\'unité : /usr/bin/env a rendu 10: {"refus": "les services de '
                "l'unité tournent, `systemctl stop nel3ab-lbp` d'abord: nel3ab-lbp-refresh\"}"
            )
        self.tenu = True
        try:
            yield
        finally:
            self.tenu = False

    def _geste(self, nom: str) -> None:
        if not self.tenu:
            self.hors_verrou.append(nom)

    def demarrer(self) -> None:
        self._geste("demarrer")
        self.etapes.append("demarrer")

    def redemarrer_refresh(self) -> None:
        self._geste("redemarrer")
        self.etapes.append("redemarrer")
        self.banc.refresh.redemarrer(pas_pret=1)

    def arreter(self) -> None:
        self._geste("arreter")
        self.etapes.append("arreter")

    def cli(self, arguments: list[str]) -> tuple[int, str]:
        self._geste("cli")
        return self.banc.refresh.cli(arguments)

    def relais(self) -> commun.Transport:
        return self.banc.relais()


class LanceurSignale(LanceurFaux):
    """Envoie une fois un signal au processus de l'essai au premier redémarrage de Refresh,
    au milieu de la publication, rôles donnés."""

    def __init__(self, banc: essai.Banc, numero: int) -> None:
        super().__init__(banc)
        self.numero = numero
        self.envoyes: list[int] = []

    def redemarrer_refresh(self) -> None:
        super().redemarrer_refresh()
        if not self.envoyes:
            self.envoyes.append(self.numero)
            os.kill(os.getpid(), self.numero)


class LanceurQuiRefuse(LanceurFaux):
    """Les conteneurs d'un passage tué tournent encore: `import-demarrer` refuse."""

    def cli(self, arguments: list[str]) -> tuple[int, str]:
        self.etapes.append("cli")
        return super().cli(arguments)

    def demarrer(self) -> None:
        self.etapes.append("demarrer")
        raise commun.RelaisError("/usr/bin/env a rendu 10: l'import tourne déjà")


class LanceurSansReseau(LanceurFaux):
    """Avant le tout premier départ: les deux premières commandes de Refresh sortent sur 125,
    le réseau de la base n'existant pas encore."""

    def __init__(self, banc: essai.Banc) -> None:
        super().__init__(banc)
        self.refus = 2

    def cli(self, arguments: list[str]) -> tuple[int, str]:
        if self.refus:
            self.refus -= 1
            return 125, "docker: Error response from daemon: network nel3ab-lbp-base not found."
        return super().cli(arguments)


class _Tampon:
    def __init__(self) -> None:
        self.texte = ""

    def write(self, texte: str) -> None:
        self.texte += texte

    def flush(self) -> None:
        return None


class Import(unittest.TestCase):
    def setUp(self):
        self.plan = plan_de({"lbp1": 12, "lbp2": 14, "lbp3": 14})
        self.banc = essai.Banc(magasin={n["racine"] for n in self.plan})
        self.lanceur = LanceurFaux(self.banc)
        self.sortie = _Tampon()
        self.secrets = self.banc.dossier / "secrets"
        self.recu = self.banc.dossier / "recu.json"

    def tearDown(self):
        self.banc.fermer()

    def lancer(self, plan=None):
        return importer.importer(
            plan if plan is not None else self.plan,
            "e" * 64,
            self.lanceur,
            self.secrets,
            self.recu,
            commun.Journal(self.sortie),
            self.banc.horloge.dormir,
            self.banc.horloge,
        )

    def niveaux(self):
        return {n["rootLevelHash"]: n for n in self.banc.refresh.niveaux.values()}

    def test_tout_est_publie_complete_sans_jamais_un_429(self):
        self.assertEqual(self.lancer(), 0)
        publications = self.banc.refresh.publications()
        self.assertEqual(publications, [200] * 40)
        self.assertEqual(self.lanceur.etapes.count("redemarrer"), importer.lots(40))
        self.assertEqual(self.lanceur.etapes[:2], ["unite", "demarrer"])
        self.assertEqual(self.lanceur.etapes[-1], "arreter")
        # Le verrou commun, pris au contrôle de l'unité, tenu jusqu'au dernier geste.
        self.assertEqual(self.lanceur.hors_verrou, [])
        self.assertFalse(self.lanceur.tenu)
        niveaux = self.niveaux()
        for n in self.plan:
            with self.subTest(n=n["id_archive"]):
                publie = niveaux[n["racine"]]
                self.assertEqual(publie["title"], n["titre"])
                self.assertEqual(publie["publisher"], "archive")
                self.assertEqual(publie["gameVersion"], commun.VERSIONS[n["jeu"]])
                self.assertTrue(publie["teamPicked"])
                self.assertTrue(publie["isReUpload"])
                self.assertEqual(publie["originalPublisher"], n["auteur"])
        recu = json.loads(self.recu.read_text())
        self.assertEqual((recu["publies"], recu["deja_presents"], recu["echecs"]), (40, 0, []))
        self.assertEqual(recu["completes"], 40)

    def test_archive_et_l_import_perdent_leur_role_a_la_fin(self):
        self.lancer()
        self.assertEqual(self.banc.refresh.utilisateur("archive")["role"], essai.UTILISATEUR)
        self.assertEqual(self.banc.refresh.utilisateur("nel3ab-import")["role"], essai.UTILISATEUR)
        appels = [(a[0], a[-1]) for a in self.banc.refresh.cli_appels]
        trusted = appels.index(("--set-trusted", "archive"))
        rendus = [i for i, a in enumerate(appels) if a[0] == "--set-default"]
        # Deux avant tout (les rôles d'un passage d'avant), puis ceux de ce passage, après.
        self.assertEqual(
            [appels[i][1] for i in rendus if i < trusted], ["nel3ab-import", "archive"]
        )
        self.assertIn(("--set-default", "nel3ab-import"), appels[trusted:])
        self.assertIn(("--set-default", "archive"), appels[trusted:])

    def test_les_roles_de_l_import_sont_ceux_que_disent_la_preparation_et_l_import(self):
        """Les rôles vraiment donnés pendant l'import, lus dans la ligne de commande du faux
        Refresh, sont ceux que les docstrings de preparer.py et d'importer.py nomment: le
        7 décembre 2026, preparer.py disait `nel3ab-import` seule identité privilégiée,
        alors qu'`archive` est Trusted et publie malgré la lecture seule."""
        self.lancer()
        donnes = {
            (a[0], a[a.index("-u") + 1])
            for a in self.banc.refresh.cli_appels
            if a[0].startswith("--set-") and a[0] != "--set-default"
        }
        self.assertEqual(donnes, {("--set-curator", "nel3ab-import"), ("--set-trusted", "archive")})
        for module in (preparer, importer):
            texte = " ".join(module.__doc__.split())
            with self.subTest(module=module.__name__):
                self.assertIn(
                    "`nel3ab-import` Curator", texte.replace("le rôle Curator", "Curator")
                )
                self.assertRegex(texte, r"`archive`[^.;]* Trusted")

    def test_relance_ne_publie_rien_et_ne_complete_rien(self):
        self.lancer()
        avant = len(self.banc.refresh.demandes)
        self.assertEqual(self.lancer(), 0)
        nouvelles = self.banc.refresh.demandes[avant:]
        self.assertEqual([d for d in nouvelles if d[1] == "/lbp/publish"], [])
        self.assertEqual(
            [d for d in nouvelles if d[0] in ("PATCH",) or d[1].endswith("teamPick")], []
        )
        recu = json.loads(self.recu.read_text())
        self.assertEqual((recu["publies"], recu["deja_presents"], recu["completes"]), (0, 40, 40))

    def test_des_sous_niveaux_caches_des_listes_sont_completes_et_jamais_republies(self):
        """Refresh ne montre un sous-niveau qu'à son éditeur (`FilterByLevelFilterSettings`)."""
        for n in self.plan[:2]:
            n["sous_niveau"] = True
        self.assertEqual(self.lancer(), 0)
        caches = [self.niveaux()[n["racine"]] for n in self.plan[:2]]
        self.assertTrue(
            all(c["isSubLevel"] and c["teamPicked"] and c["isReUpload"] for c in caches)
        )
        avant = len(self.banc.refresh.demandes)
        self.assertEqual(self.lancer(), 0)
        self.assertEqual(
            [d for d in self.banc.refresh.demandes[avant:] if d[1] == "/lbp/publish"], []
        )
        recu = json.loads(self.recu.read_text())
        self.assertEqual((recu["publies"], recu["deja_presents"], recu["echecs"]), (0, 40, []))

    def test_un_niveau_deja_present_mais_incomplet_est_complete(self):
        premier = self.plan[0]
        ident = self.banc.refresh.ajouter_niveau(premier["racine"], premier["titre"], "archive", 0)
        self.banc.refresh.cli(["--new-user", "-u", "archive", "-e", "archive@nel3ab.invalid"])
        self.assertEqual(self.lancer(), 0)
        self.assertEqual(len(self.banc.refresh.publications()), 39)
        self.assertTrue(self.banc.refresh.niveaux[ident]["teamPicked"])
        self.assertEqual(self.banc.refresh.niveaux[ident]["originalPublisher"], premier["auteur"])

    def test_meme_racine_notee_jamais_essayee(self):
        double = entree(
            9999, "lbp2", self.plan[3]["racine"], meme_racine_que=self.plan[3]["id_archive"]
        )
        self.assertEqual(self.lancer([*self.plan, double]), 0)
        self.assertEqual(self.banc.refresh.publications(), [200] * 40)
        recu = json.loads(self.recu.read_text())
        self.assertEqual(recu["meme_racine"], [9999])
        self.assertIn('"etape": "meme-racine"', self.sortie.texte)

    def test_une_racine_absente_de_refresh_est_un_echec_note_et_le_reste_passe(self):
        self.banc.refresh.magasin.discard(self.plan[5]["racine"])
        self.assertEqual(self.lancer(), commun.RATE)
        recu = json.loads(self.recu.read_text())
        self.assertEqual(
            recu["echecs"], [{"id_archive": self.plan[5]["id_archive"], "status": 404}]
        )
        self.assertEqual(recu["publies"], 39)

    def test_un_429_de_l_administration_redemarre_et_reprend(self):
        self.banc.refresh.global_max = 30
        self.assertEqual(self.lancer(), 0)
        self.assertTrue(all(n["teamPicked"] and n["isReUpload"] for n in self.niveaux().values()))
        redemarrages = self.lanceur.etapes.count("redemarrer")
        self.assertGreater(redemarrages, importer.lots(40))
        self.assertIn('"raison": "429"', self.sortie.texte)

    def test_une_erreur_en_publiant_rend_quand_meme_le_role_et_arrete_les_conteneurs(self):
        self.banc.refresh.cli(["--new-user", "-u", "archive", "-e", "archive@nel3ab.invalid"])
        refuse = commun.ticket_np  # un ticket que le faux ne lit pas : connexion refusée

        def ticket_casse(npid, titre, **options):
            return refuse(npid, titre, **options)[:-4]

        commun.ticket_np = ticket_casse
        try:
            with self.assertRaises(importer.ImportRateError):
                self.lancer()
        finally:
            commun.ticket_np = refuse
        self.assertEqual(self.roles(), {"archive": 0, "nel3ab-import": 0})
        self.assertEqual(self.lanceur.etapes[-1], "arreter")
        self.assertFalse(self.recu.exists())

    def roles(self) -> dict[str, int]:
        return {u["nom"]: u["role"] for u in self.banc.refresh.utilisateurs.values()}

    def test_chaque_echec_apres_les_roles_les_rend_tous_les_deux(self):
        """Une seule identité privilégiée, le temps de l'import: Curator pour `nel3ab-import`,
        Trusted pour `archive`. Le 7 décembre 2026, un échec après la publication (le mot de
        passe de l'API refusé) laissait `nel3ab-import` Curator, donc capable d'écrire en
        lecture seule, sous un nom qu'un moteur peut prendre avec un ticket non vérifié."""
        vrai = self.banc.refresh.cli
        for nom, panne in (
            ("rôle Trusted refusé", lambda a: (1, "non") if "--set-trusted" in a else vrai(a)),
            # Posé, puis la commande rend une erreur (un délai dépassé après l'écriture): le
            # rôle est rendu quand même.
            (
                "rôle Trusted posé puis 139",
                lambda a: (vrai(a), (139, "délai"))[1] if "--set-trusted" in a else vrai(a),
            ),
            ("connexion à l'API refusée", None),
        ):
            with self.subTest(panne=nom):
                self.banc.refresh.utilisateurs.clear()
                if panne is None:
                    self.banc.refresh.cli = vrai
                    commun.dossier_prive(self.secrets)
                    garde = json.dumps({"sha512": "0" * 128}).encode()
                    commun.ecrire_prive(self.secrets, importer.SECRET_API, garde)
                    self.banc.refresh.cli(
                        ["--new-user", "-u", "nel3ab-import", "-e", "import@nel3ab.invalid"]
                    )
                    self.banc.refresh.utilisateur("nel3ab-import")["sha512"] = "1" * 128
                else:
                    self.banc.refresh.cli = panne
                with self.assertRaises(importer.ImportRateError):
                    self.lancer()
                self.assertEqual(self.roles(), {"archive": 0, "nel3ab-import": 0})
                self.assertEqual(self.lanceur.etapes[-1], "arreter")
        self.banc.refresh.cli = vrai

    def test_un_signal_rend_les_roles_et_arrete_les_conteneurs_comme_une_exception(self):
        """Une session SSH coupée (SIGHUP), un `kill` (SIGTERM), un Ctrl-C: pendant la
        publication, `archive` est Trusted et `nel3ab-import` Curator. Sans gestionnaire,
        python mourait sans passer par les `finally` (relecture du 7 décembre 2026)."""
        for numero in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
            with self.subTest(signal=numero.name):
                self.banc.refresh.utilisateurs.clear()
                self.banc.refresh.niveaux.clear()
                avant = signal.getsignal(numero)
                lanceur = LanceurSignale(self.banc, numero)
                with self.assertRaisesRegex(
                    importer.ImportRateError, f"interrompu par {numero.name}"
                ):
                    importer.importer(
                        self.plan,
                        "e" * 64,
                        lanceur,
                        self.secrets,
                        self.recu,
                        commun.Journal(self.sortie),
                        self.banc.horloge.dormir,
                        self.banc.horloge,
                    )
                self.assertEqual(lanceur.envoyes, [numero])
                self.assertEqual(self.roles(), {"archive": 0, "nel3ab-import": 0})
                self.assertEqual(lanceur.etapes[-1], "arreter")
                self.assertFalse(self.recu.exists())
                self.assertEqual(signal.getsignal(numero), avant)

    def test_un_passage_rend_d_abord_les_roles_qu_un_passage_tue_a_laisses(self):
        """Un passage tué (SIGKILL) a laissé les rôles et ses conteneurs: le suivant rend les
        rôles avant tout, même quand `import-demarrer` refuse ensuite (« l'import tourne
        déjà »). Le jumeau: sans rôle laissé, le même refus ne change rien."""
        for laisses in (True, False):
            with self.subTest(roles_laisses=laisses):
                self.banc.refresh.utilisateurs.clear()
                self.banc.refresh.cli(
                    ["--new-user", "-u", "archive", "-e", "archive@nel3ab.invalid"]
                )
                self.banc.refresh.cli(
                    ["--new-user", "-u", "nel3ab-import", "-e", "import@nel3ab.invalid"]
                )
                if laisses:
                    self.banc.refresh.cli(["--set-trusted", "-u", "archive"])
                    self.banc.refresh.cli(["--set-curator", "-u", "nel3ab-import"])
                lanceur = LanceurQuiRefuse(self.banc)
                with self.assertRaisesRegex(importer.ImportRefuseError, "l'import tourne déjà"):
                    self.lancer_avec(lanceur)
                self.assertEqual(self.roles(), {"archive": 0, "nel3ab-import": 0})
                self.assertEqual(lanceur.etapes, ["unite", "cli", "cli", "demarrer"])
                self.assertEqual(self.banc.refresh.publications(), [])

    def test_l_unite_qui_tourne_refuse_l_import_avant_toute_ligne_de_commande_de_refresh(self):
        """Les services de l'unité tournent: le contrôle refuse (10) avant la première ligne
        de commande de Refresh, qui remplacerait le travailleur de fond du Refresh de l'unité
        (labo final du 7 décembre 2026), et avant tout conteneur. Les rôles qu'un passage tué
        a laissés restent pour le prochain passage, l'unité arrêtée. Le jumeau: l'unité
        arrêtée, le même passage rend ces rôles, sous le verrou commun."""
        for tourne in (True, False):
            with self.subTest(unite_tourne=tourne):
                self.banc.refresh.utilisateurs.clear()
                self.banc.refresh.cli(
                    ["--new-user", "-u", "archive", "-e", "archive@nel3ab.invalid"]
                )
                self.banc.refresh.cli(
                    ["--new-user", "-u", "nel3ab-import", "-e", "import@nel3ab.invalid"]
                )
                self.banc.refresh.cli(["--set-trusted", "-u", "archive"])
                self.banc.refresh.cli(["--set-curator", "-u", "nel3ab-import"])
                self.banc.refresh.redemarrer()
                lanceur = LanceurQuiRefuse(self.banc, unite_tourne=tourne)
                cause = "les services de l'unité tournent" if tourne else "l'import tourne déjà"
                with self.assertRaisesRegex(importer.ImportRefuseError, cause):
                    self.lancer_avec(lanceur)
                if tourne:
                    self.assertEqual(lanceur.etapes, ["unite"])
                    self.assertTrue(self.banc.refresh.travailleur_vivant)
                    self.assertEqual(self.roles(), {"archive": 1, "nel3ab-import": 64})
                else:
                    self.assertEqual(lanceur.etapes, ["unite", "cli", "cli", "demarrer"])
                    self.assertEqual(lanceur.hors_verrou, [])
                    self.assertEqual(self.roles(), {"archive": 0, "nel3ab-import": 0})
                self.assertEqual(self.banc.refresh.publications(), [])

    def lancer_avec(self, lanceur):
        return importer.importer(
            self.plan,
            "e" * 64,
            lanceur,
            self.secrets,
            self.recu,
            commun.Journal(self.sortie),
            self.banc.horloge.dormir,
            self.banc.horloge,
        )

    def test_un_second_import_pendant_le_premier_est_refuse_avant_tout_conteneur(self):
        commun.dossier_prive(self.secrets)
        fd = os.open(self.secrets / ".verrou-import", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with self.assertRaisesRegex(importer.ImportRefuseError, "un autre passage"):
                self.lancer()
        finally:
            os.close(fd)
        self.assertEqual((self.lanceur.etapes, self.banc.refresh.demandes), ([], []))

    def test_le_mot_de_passe_de_l_api_est_garde_avant_d_etre_pose_et_jamais_ecrit_ailleurs(self):
        self.lancer()
        secret = json.loads((self.secrets / importer.SECRET_API).read_text())["sha512"]
        self.assertEqual(stat.S_IMODE((self.secrets / importer.SECRET_API).stat().st_mode), 0o600)
        self.assertEqual(self.banc.refresh.utilisateur("nel3ab-import")["sha512"], secret)
        self.assertNotIn(secret, self.sortie.texte)
        self.assertNotIn(secret, self.recu.read_text())
        jetons = list(self.banc.refresh.jetons_api)
        self.assertTrue(jetons)
        for jeton in jetons + list(self.banc.refresh.jetons_jeu):
            self.assertNotIn(jeton, self.sortie.texte)

    def test_le_secret_existe_deja_quand_refresh_pose_le_mot_de_passe(self):
        vus = []
        self.banc.refresh.observateur_reset = lambda: vus.append(
            (self.secrets / importer.SECRET_API).exists()
        )
        self.lancer()
        self.assertEqual(vus, [True])

    def test_une_ligne_de_commande_qui_dit_oui_sans_creer_arrete_l_import(self):
        vrai = self.banc.refresh.cli
        self.banc.refresh.cli = lambda a: (0, "ok") if "--new-user" in a else vrai(a)
        with self.assertRaisesRegex(importer.ImportRateError, "n'existe pas"):
            self.lancer()
        self.assertEqual(self.banc.refresh.publications(), [])

    def test_jumeau_un_mot_de_passe_garde_qui_n_est_plus_le_bon_arrete_l_import(self):
        """Il reste un team pick à faire, donc une connexion à l'API: le mot de passe gardé,
        qui n'est plus le bon, arrête l'import."""
        self.lancer()
        commun.ecrire_prive(
            self.secrets, importer.SECRET_API, json.dumps({"sha512": "0" * 128}).encode()
        )
        self.niveaux()[self.plan[0]["racine"]]["teamPicked"] = False
        with self.assertRaisesRegex(importer.ImportRateError, "autre mot de passe"):
            self.lancer()

    def cli_du_passage(self, avant: int) -> list[tuple[str, str]]:
        return [(a[0], a[-1]) for a in self.banc.refresh.cli_appels[avant:]]

    def test_un_passage_sans_rien_a_faire_ne_donne_aucun_role(self):
        """Le troisième passage du labo final, le 7 décembre 2026: tout était publié et
        complété, et `archive` a quand même été Trusted 7 s, `nel3ab-import` Curator 28 s. Le
        jumeau: il ne reste qu'un team pick, et seul Curator est donné, puis rendu."""
        self.lancer()
        avant = len(self.banc.refresh.cli_appels)
        self.assertEqual(self.lancer(), 0)
        self.assertEqual(
            self.cli_du_passage(avant),
            [("--set-default", "nel3ab-import"), ("--set-default", "archive")],
            "seuls les rôles d'un passage d'avant, rendus avant tout",
        )
        self.niveaux()[self.plan[0]["racine"]]["teamPicked"] = False
        avant = len(self.banc.refresh.cli_appels)
        self.assertEqual(self.lancer(), 0)
        donnes = [a for a in self.cli_du_passage(avant) if a[0] != "--set-default"]
        self.assertEqual(donnes, [("--set-curator", "nel3ab-import")])
        self.assertTrue(self.niveaux()[self.plan[0]["racine"]]["teamPicked"])
        self.assertEqual(self.roles(), {"archive": 0, "nel3ab-import": 0})

    def test_le_journal_dit_le_sens_du_code_de_chaque_role_rendu_avant_tout(self):
        """Avant le tout premier départ, le réseau de la base n'existe pas, et la ligne de
        commande de Refresh sort sur 125 (labo final): ce n'est pas une faute, et le journal
        le dit au lieu d'attendre 1 ou 139."""
        lanceur = LanceurSansReseau(self.banc)
        self.assertEqual(self.lancer_avec(lanceur), 0)
        lignes = [json.loads(un) for un in self.sortie.texte.splitlines()]
        rendus = [un for un in lignes if un.get("etape") == "role-d-un-passage-d-avant"]
        self.assertEqual([un["code"] for un in rendus], [125, 125])
        for un in rendus:
            self.assertIn("réseau de la base absent", un["sens"])


class Principal(unittest.TestCase):
    """Le code de sortie de l'outil: 10 refusé avant tout travail, 11 arrêté après le début
    du travail, et le message dit lequel. Jamais le 1 d'une trace de python. Le 7 décembre
    2026, un import-api.json abîmé lu après toute la publication sortait « import refusé »
    (10), ou sur une trace (1) s'il valait {}."""

    def setUp(self):
        self.plan = plan_de({"lbp1": 2, "lbp2": 2, "lbp3": 1})
        self.banc = essai.Banc(magasin={n["racine"] for n in self.plan})
        self.addCleanup(self.banc.fermer)
        self.dossier = self.banc.dossier
        self.secrets = self.dossier / "secrets"
        importer.ecrire_plan(self.dossier / "plan.json", self.plan, importer.LISTE_RETENUE)
        config = {
            "relais": ["inutilise"],
            "refresh_cli": ["inutilise"],
            "redemarrer_refresh": ["inutilise"],
            "comptes": "/nulle/part/comptes",
            "personnes": "/nulle/part/people.json",
            "tailscaled": "/nulle/part/tailscaled.sock",
            "import": {
                **{nom: ["inutilise"] for nom in commun.COMMANDES_IMPORT},
                commun.VERROU_IMPORT: "/nulle/part/services.verrou",
            },
        }
        (self.dossier / "outils.json").write_text(json.dumps(config))
        self.lanceur = LanceurFaux(self.banc)

    def principal(self) -> tuple[int, str]:
        erreurs = io.StringIO()
        with (
            mock.patch.object(importer, "LanceurCommandes", lambda _config, _err: self.lanceur),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(erreurs),
        ):
            code = importer.principal(
                [
                    "importer",
                    "--plan",
                    str(self.dossier / "plan.json"),
                    "--recu-import",
                    str(self.dossier / "recu.json"),
                    "--config",
                    str(self.dossier / "outils.json"),
                    "--secrets",
                    str(self.secrets),
                ]
            )
        return code, erreurs.getvalue()

    def roles(self) -> dict[str, int]:
        return {u["nom"]: u["role"] for u in self.banc.refresh.utilisateurs.values()}

    def test_un_import_complet_sort_sur_0(self):
        self.assertEqual(self.principal(), (0, ""))

    def test_un_secret_abime_lu_apres_la_publication_est_un_import_arrete(self):
        for nom, contenu, cause in (
            ("objet vide", b"{}", "KeyError"),
            ("pas du JSON", b"{pas du json", "JSONDecodeError"),
        ):
            with self.subTest(secret=nom):
                commun.dossier_prive(self.secrets)
                commun.ecrire_prive(self.secrets, importer.SECRET_API, contenu)
                code, erreurs = self.principal()
                self.assertEqual(code, commun.RATE, erreurs)
                self.assertIn(f"import arrêté après le début du travail: {cause}", erreurs)
                self.assertNotIn("Traceback", erreurs)
                self.assertEqual(self.roles(), {"archive": 0, "nel3ab-import": 0})
                self.assertGreater(len(self.banc.refresh.publications()), 0)
                os.unlink(self.secrets / importer.SECRET_API)
                self.banc.refresh.niveaux.clear()

    def test_jumeaux_ce_qui_arrete_avant_tout_travail_est_un_refus(self):
        commun.dossier_prive(self.secrets)
        fd = os.open(self.secrets / ".verrou-import", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            code, erreurs = self.principal()
        finally:
            os.close(fd)
        self.assertEqual(code, commun.REFUS, erreurs)
        self.assertIn("import refusé avant tout travail: un autre passage", erreurs)
        self.lanceur = LanceurQuiRefuse(self.banc)
        code, erreurs = self.principal()
        self.assertEqual(code, commun.REFUS, erreurs)
        self.assertIn("refusé avant tout travail: les conteneurs de l'import", erreurs)
        self.assertEqual(self.banc.refresh.publications(), [])


class Plan(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.dossier = Path(self._t.name)
        self.magasin = self.dossier / "niveaux"
        self.archive = self.dossier / "dry.db"
        base = sqlite3.connect(self.archive)
        base.execute(
            "CREATE TABLE slot (id INTEGER PRIMARY KEY, npHandle TEXT, locationX INT,"
            " locationY INT,"
            " name TEXT, description TEXT, rootLevel BLOB, icon BLOB, initiallyLocked INT,"
            " isSubLevel INT, background INT, shareable INT, leveltype TEXT, minPlayers INT,"
            " maxPlayers INT, isAdventurePlanet INT, heartCount INT, playCount INT)"
        )
        self.base = base

    def tearDown(self):
        self.base.close()
        self._t.cleanup()

    def ranger(self, contenu: bytes) -> str:
        h = hashlib.sha1(contenu, usedforsecurity=False).hexdigest()
        chemin = importer.chemin_magasin(self.magasin, h)
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_bytes(contenu)
        return h

    def niveau(self, ident, nom, racine, icone=None, description="", coeurs=6000, jeu="lbp1"):
        self.base.execute(
            "INSERT INTO slot VALUES (?,?,?,?,?,?,?,?,0,0,NULL,1,NULL,NULL,NULL,0,?,?)",
            (
                ident,
                f"np{ident}",
                10,
                20,
                nom,
                description,
                bytes.fromhex(racine),
                bytes.fromhex(icone) if icone else None,
                coeurs,
                77,
            ),
        )
        self.base.commit()
        return {"id": ident, "jeu": jeu, "nom": nom, "racine": racine, "icone": icone or "g123"}

    def test_les_champs_du_plan(self):
        r = self.ranger(b"racine A")
        i = self.ranger(b"icone A")
        longue = "x" * 600
        n = self.niveau(1, "Titre\x07 " + "é" * 80, r, i, longue)
        (p,) = importer.planifier([n], self.archive, self.magasin)
        self.assertEqual(p["racine"], r)
        self.assertEqual(p["icone"], i)
        self.assertFalse(p["icone_absente"])
        self.assertEqual(importer.unites_utf16(p["titre"]), 64)
        self.assertNotIn("\x07", p["titre"])
        self.assertTrue(
            p["description"].startswith(
                "Archive 2023 | créateur np1 | 6000 coeurs | 77 parties\n\n"
            )
        )
        self.assertLessEqual(importer.unites_utf16(p["description"]), 512)
        self.assertTrue(p["description"].endswith("..."))
        self.assertEqual((p["x"], p["y"], p["min"], p["max"], p["copiable"]), (10, 20, 1, 4, 1))
        self.assertIsNone(p["meme_racine_que"])

    def test_une_paire_utf16_n_est_jamais_coupee(self):
        texte = "a" * 63 + "😀"
        self.assertEqual(importer.couper_utf16(texte, 64), "a" * 63)
        self.assertEqual(importer.unites_utf16("😀"), 2)

    def test_deux_niveaux_a_la_meme_racine_le_second_est_note(self):
        r = self.ranger(b"racine commune")
        a = self.niveau(1, "A", r)
        b = self.niveau(2, "B", r)
        c = self.niveau(3, "C", r)
        premier, second, troisieme = importer.planifier([a, b, c], self.archive, self.magasin)
        self.assertIsNone(premier["meme_racine_que"])
        self.assertEqual((second["meme_racine_que"], troisieme["meme_racine_que"]), (1, 1))

    def test_jumeaux_racine_absente_ou_fausse_dans_le_magasin_et_racine_differente(self):
        r = self.ranger(b"racine B")
        absent = self.niveau(1, "A", sha1("jamais rangee"))
        with self.assertRaisesRegex(importer.PlanError, "1: racine absente"):
            importer.planifier([absent], self.archive, self.magasin)
        importer.chemin_magasin(self.magasin, r).write_bytes(b"autre chose")
        faux = self.niveau(2, "B", r)
        with self.assertRaisesRegex(importer.PlanError, "2: racine absente"):
            importer.planifier([faux], self.archive, self.magasin)
        bonne = self.ranger(b"racine C")
        autre = self.niveau(3, "C", bonne)
        with self.assertRaisesRegex(importer.PlanError, "3: racine différente"):
            importer.planifier([{**autre, "racine": sha1("autre")}], self.archive, self.magasin)

    def test_une_icone_absente_est_notee(self):
        r = self.ranger(b"racine D")
        n = self.niveau(1, "D", r, sha1("icone jamais rangee"))
        (p,) = importer.planifier([n], self.archive, self.magasin)
        self.assertTrue(p["icone_absente"])

    def test_la_liste_doit_etre_celle_decidee(self):
        selection = self.dossier / "selection.json"
        niveaux = [{"id": 1, "jeu": "lbp1", "nom": "A", "racine": "0" * 40, "icone": "g1"}]
        selection.write_text(json.dumps(niveaux))
        empreinte = hashlib.sha256(selection.read_bytes()).hexdigest()
        recu = self.dossier / "recu.json"
        recu.write_text(
            json.dumps(
                {"sha256": empreinte, "total": 1, "comptes": {"lbp1": 1, "lbp2": 0, "lbp3": 0}}
            )
        )
        self.assertEqual(importer.lire_selection(selection, recu, empreinte), niveaux)
        with self.assertRaisesRegex(importer.PlanError, "pas celle décidée"):
            importer.lire_selection(selection, recu)
        recu.write_text(
            json.dumps(
                {"sha256": empreinte, "total": 2, "comptes": {"lbp1": 1, "lbp2": 0, "lbp3": 0}}
            )
        )
        with self.assertRaisesRegex(importer.PlanError, "comptes"):
            importer.lire_selection(selection, recu, empreinte)

    def test_un_plan_d_une_autre_liste_est_refuse(self):
        sortie = self.dossier / "plan.json"
        importer.ecrire_plan(sortie, [], "f" * 64)
        with self.assertRaisesRegex(importer.PlanError, "autre liste"):
            importer.lire_plan(sortie)
        empreinte = importer.ecrire_plan(sortie, [], importer.LISTE_RETENUE)
        self.assertEqual(importer.lire_plan(sortie), ([], empreinte))

    def test_le_corps_de_publication_est_du_xml_que_refresh_lit(self):
        n = entree(1, "lbp3", titre="A & <B>", description='d\n"e"', fond=42)
        corps = importer.slot_xml(n)
        import_xml = essai.ET.fromstring(corps)
        self.assertEqual(import_xml.findtext("name"), "A & <B>")
        self.assertEqual(import_xml.findtext("backgroundGUID"), "42")
        self.assertEqual(import_xml.findtext("rootLevel"), n["racine"])


class Chiffres(unittest.TestCase):
    """`importer.py chiffres` (ADR D84): le fichier des chiffres que notre Refresh ajoute."""

    COLONNES = (
        "heartCount",
        "playCount",
        "uniquePlayCount",
        "lbp1UniquePlayCount",
        "lbp3UniquePlayCount",
        "completionCount",
        "thumbsup",
        "thumbsdown",
    )

    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.dossier = Path(self._t.name)
        self.maison = self.dossier / "maison"
        self.figes = services.racines(self.maison).figes
        self.figes.mkdir(parents=True, mode=0o700)
        self.archive = self.dossier / "dry.db"
        base = sqlite3.connect(self.archive)
        base.execute(
            "CREATE TABLE slot (id INTEGER PRIMARY KEY, rootLevel BLOB, game INT, "
            + ", ".join(f"{c} INT" for c in self.COLONNES)
            + ", averageRating REAL)"
        )
        # Un niveau par jeu, et le doublon de racine du premier (jamais publié).
        self.plan = [
            entree(1, "lbp1"),
            entree(2, "lbp2"),
            entree(3, "lbp3"),
            entree(4, "lbp1", racine=sha1("racine 1"), meme_racine_que=1),
        ]
        for n, jeu, valeurs, note in (
            (self.plan[0], 0, (7769, 129862, 3462, 2152, 580, 45270, 744, 46), 4.061),
            (self.plan[1], 1, (9005, 102668, 45689, 0, 7844, 1605, 10673, 1), 4.8),
            (self.plan[2], 2, (5425, 143175, 0, 0, 66331, 12113, 856, 0), 3.0),
        ):
            base.execute(
                "INSERT INTO slot VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (n["id_archive"], bytes.fromhex(n["racine"]), jeu, *valeurs, note),
            )
        base.commit()
        base.close()
        self.chemin_plan = self.dossier / "plan.json"
        self.plan_sha256 = importer.ecrire_plan(self.chemin_plan, self.plan, importer.LISTE_RETENUE)
        self.recu = self.dossier / "recu.json"
        self.ecrire_recu()

    def tearDown(self):
        self._t.cleanup()

    def ecrire_recu(self, **changes) -> None:
        recu = {
            "plan_sha256": self.plan_sha256,
            "selection_sha256": importer.LISTE_RETENUE,
            "echecs": [],
            "publies": 3,
            "deja_presents": 0,
            **changes,
        }
        self.recu.write_text(json.dumps(recu), encoding="utf-8")

    def lancer(self) -> tuple[int, list[dict], str]:
        sortie, erreur = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(sortie), contextlib.redirect_stderr(erreur):
            code = importer.principal(
                [
                    "chiffres",
                    "--plan",
                    str(self.chemin_plan),
                    "--recu-import",
                    str(self.recu),
                    "--archive",
                    str(self.archive),
                ],
                maison=self.maison,
            )
        lignes = [json.loads(ligne) for ligne in sortie.getvalue().splitlines()]
        return code, lignes, erreur.getvalue()

    def test_les_chiffres_d_un_import_complet_par_leur_racine(self):
        code, lignes, _ = self.lancer()
        self.assertEqual(code, 0)
        chemin = self.figes / services.CHIFFRES
        self.assertEqual(stat.S_IMODE(chemin.stat().st_mode), 0o600)
        octets = chemin.read_bytes()
        lu = json.loads(octets)
        self.assertEqual(lu["format"], services.FORMAT_CHIFFRES)
        self.assertEqual(lu["source"]["plan_sha256"], self.plan_sha256)
        self.assertEqual(
            lu["source"]["recu_sha256"], hashlib.sha256(self.recu.read_bytes()).hexdigest()
        )
        self.assertEqual(
            lu["source"]["archive_sha256"], hashlib.sha256(self.archive.read_bytes()).hexdigest()
        )
        self.assertEqual(
            lu["levels"],
            {
                self.plan[0]["racine"]: {
                    "hearts": 7769,
                    "plays": 129862,
                    "uniquePlays": 3462 + 2152 + 580,
                    "completions": 45270,
                    "yay": 744,
                    "boo": 46,
                    "lbp1StarRating": 4.061,
                },
                # LBP2 et LBP3 n'affichent pas d'étoiles: la note de l'archive n'est pas portée.
                self.plan[1]["racine"]: {
                    "hearts": 9005,
                    "plays": 102668,
                    "uniquePlays": 45689 + 0 + 7844,
                    "completions": 1605,
                    "yay": 10673,
                    "boo": 1,
                    "lbp1StarRating": None,
                },
                self.plan[2]["racine"]: {
                    "hearts": 5425,
                    "plays": 143175,
                    "uniquePlays": 66331,
                    "completions": 12113,
                    "yay": 856,
                    "boo": 0,
                    "lbp1StarRating": None,
                },
            },
        )
        (ligne,) = lignes
        self.assertEqual(ligne["etape"], "chiffres")
        self.assertEqual(ligne["niveaux"], 3)
        self.assertEqual(ligne["etoiles_lbp1"], 1)
        self.assertEqual(ligne["sha256"], hashlib.sha256(octets).hexdigest())
        # La version de la retouche: les quatre premiers octets, le bit de signe posé.
        premiers = bytearray(hashlib.sha256(octets).digest()[:4])
        premiers[0] |= 0x80
        self.assertEqual(ligne["version_des_statistiques"], int.from_bytes(premiers, signed=True))
        self.assertLess(ligne["version_des_statistiques"], 0)
        # Un second passage écrit les mêmes octets: la même version, aucun recalcul de trop.
        self.assertEqual(self.lancer()[0], 0)
        self.assertEqual(chemin.read_bytes(), octets)

    def test_la_version_des_statistiques_est_celle_de_la_retouche(self):
        """Le signe posé sur un premier octet qui l'a déjà (b"a": 0xca) ou non (b"b": 0x3e)."""
        for contenu in (b"a", b"b", b"c", b"d"):
            with self.subTest(contenu=contenu):
                octets = bytearray(hashlib.sha256(contenu).digest()[:4])
                octets[0] |= 0x80
                attendue = int.from_bytes(octets, "big", signed=True)
                self.assertEqual(importer.version_des_statistiques(contenu), attendue)
                self.assertTrue(-(2**31) <= attendue < 0)

    def refuse(self, motif: str) -> None:
        code, lignes, erreur = self.lancer()
        self.assertEqual(code, commun.REFUS)
        self.assertEqual(lignes, [])
        self.assertIn(motif, erreur)
        self.assertFalse((self.figes / services.CHIFFRES).exists())

    def test_un_recu_d_un_autre_plan_ou_incomplet_refuse_sans_rien_ecrire(self):
        for changes, motif in (
            ({"plan_sha256": "0" * 64}, "autre plan"),
            ({"selection_sha256": "0" * 64}, "autre liste"),
            ({"echecs": [{"id_archive": 2, "status": 500}]}, "échecs"),
            ({"publies": 2}, "servis"),
            ({"publies": 0, "deja_presents": 3}, None),
            ({"publies": "3"}, "servis"),
        ):
            with self.subTest(changes=changes):
                self.ecrire_recu(**changes)
                if motif is None:
                    # Jumeau: un second import, tout déjà présent, sert les mêmes niveaux.
                    self.assertEqual(self.lancer()[0], 0)
                    (self.figes / services.CHIFFRES).unlink()
                else:
                    self.refuse(motif)

    def test_une_ligne_de_l_archive_qui_ne_suit_pas_le_plan_refuse(self):
        for requete, motif in (
            ("UPDATE slot SET rootLevel = ? WHERE id = 2", "racine"),
            ("UPDATE slot SET game = 2 WHERE id = 2", "jeu"),
            ("UPDATE slot SET heartCount = -1 WHERE id = 2", "heartCount"),
            ("UPDATE slot SET playCount = 2147483648 WHERE id = 2", "playCount"),
            ("DELETE FROM slot WHERE id = 3", "absent"),
        ):
            with self.subTest(requete=requete):
                sauve = self.archive.read_bytes()
                base = sqlite3.connect(self.archive)
                base.execute(requete, (bytes(20),) if "?" in requete else ())
                base.commit()
                base.close()
                self.refuse(motif)
                self.archive.write_bytes(sauve)
        self.assertEqual(self.lancer()[0], 0)

    def test_sans_dossier_fige_rien_n_est_ecrit(self):
        self.figes.rmdir()
        self.refuse("preparer.py")

    def etoiles_lues(self, note: object) -> object:
        base = sqlite3.connect(self.archive)
        base.execute("UPDATE slot SET averageRating = ? WHERE id = 1", (note,))
        base.commit()
        base.close()
        code, _, erreur = self.lancer()
        self.assertEqual(code, 0, erreur)
        lu = json.loads((self.figes / services.CHIFFRES).read_bytes())
        return lu["levels"][self.plan[0]["racine"]]["lbp1StarRating"]

    def test_les_etoiles_de_lbp1_seulement_de_1_a_5(self):
        """Refresh refuse une étoile hors de 1 à 5 et ne démarrerait pas: une note de l'archive
        hors de ces bornes, ou absente, n'est pas portée (null), et ses bornes le sont."""
        for note in (0.0, 0.99, 5.01, None):
            with self.subTest(note=note):
                self.assertIsNone(self.etoiles_lues(note))
        for note in (1.0, 5.0, 3.6):
            with self.subTest(note=note):
                self.assertEqual(self.etoiles_lues(note), note)

    def test_un_recu_sans_la_liste_des_echecs_refuse(self):
        """Un reçu qui ne dit pas ses échecs ne prouve pas qu'il n'y en a pas."""
        for changes in ({"echecs": None}, {"echecs": {}}):
            with self.subTest(changes=changes):
                self.ecrire_recu(**changes)
                self.refuse("échecs")
        recu = json.loads(self.recu.read_text(encoding="utf-8"))
        del recu["echecs"]
        self.recu.write_text(json.dumps(recu), encoding="utf-8")
        self.refuse("échecs")

    def test_l_ecrivain_n_ecrit_qu_un_fichier_que_refresh_accepte(self):
        """Le seul écrivain relit ses octets avec les règles de la retouche avant d'écrire: une
        garde oubliée en amont ne fait pas un fichier qui arrêterait Refresh au départ."""
        niveau = {
            "hearts": 1,
            "plays": 1,
            "uniquePlays": 1,
            "completions": 0,
            "yay": 0,
            "boo": 0,
            "lbp1StarRating": None,
        }
        bon = {"format": services.FORMAT_CHIFFRES, "source": {}, "levels": {"a" * 40: niveau}}
        for nom, contenu in {
            "étoile à 0": {**bon, "levels": {"a" * 40: {**niveau, "lbp1StarRating": 0.0}}},
            "racine en majuscules": {**bon, "levels": {"A" * 40: niveau}},
            "aucun niveau": {**bon, "levels": {}},
        }.items():
            with self.subTest(cas=nom):
                with self.assertRaisesRegex(importer.PlanError, "Refresh refuserait"):
                    importer.ecrire_chiffres(contenu, self.maison)
                self.assertFalse((self.figes / services.CHIFFRES).exists())
        chemin, _ = importer.ecrire_chiffres(bon, self.maison)
        self.assertEqual(services.lire_chiffres(chemin.read_bytes()), {"a" * 40: niveau})

    def test_deux_titulaires_de_meme_racine_refusent(self):
        """`lire_plan` ne vérifie pas l'unicité: deux titulaires d'une même racine donneraient au
        second les chiffres du premier, en silence."""
        racine = self.plan[0]["racine"]
        self.plan[1] = {**self.plan[1], "racine": racine}
        base = sqlite3.connect(self.archive)
        base.execute(
            "UPDATE slot SET rootLevel = ?, game = 0 WHERE id = 2", (bytes.fromhex(racine),)
        )
        base.commit()
        base.close()
        self.plan[1]["jeu"] = "lbp1"
        self.plan_sha256 = importer.ecrire_plan(self.chemin_plan, self.plan, importer.LISTE_RETENUE)
        self.ecrire_recu()
        self.refuse("en double")


if __name__ == "__main__":
    unittest.main()
