"""Les briques partagées des outils LBP : fichiers privés, mot de passe RPCN, ticket, RPCN, relais.

Sans Docker : le relais est le vrai module lancé par `/usr/bin/python3`, comme
le conteneur le lancerait, vers un faux RPCN en TLS et un faux Refresh sur la
boucle locale. Ce que ces essais ne prouvent pas : qu'un vrai RPCN 1.12.1 ou un
vrai Refresh répondent ainsi (le labo serveur du 6 décembre 2026 l'a vu), ni que
le conteneur de production joigne le réseau des jeux.
"""

import hashlib
import hmac
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from moteurs.rpcs3.lbp import commun, essai


def pbkdf2_a_la_main(mot: bytes, sel: bytes, tours: int) -> str:
    """PBKDF2 (RFC 8018, un bloc) écrit sans `hashlib.pbkdf2_hmac` : on ne se croit pas soi-même."""
    base = hmac.new(mot, digestmod=hashlib.sha3_256)

    def prf(message: bytes) -> bytes:
        h = base.copy()
        h.update(message)
        return h.digest()

    u = prf(sel + b"\x00\x00\x00\x01")
    t = int.from_bytes(u, "big")
    for _ in range(tours - 1):
        u = prf(u)
        t ^= int.from_bytes(u, "big")
    return t.to_bytes(32, "big").hex().upper()


class MotDePasse(unittest.TestCase):
    def test_la_forme_derivee_est_celle_de_rpcs3(self):
        attendu = pbkdf2_a_la_main(b"un mot tape", commun.SEL_RPCN, 200_000)
        self.assertEqual(commun.deriver("un mot tape"), attendu)
        self.assertRegex(attendu, r"^[0-9A-F]{64}$")

    def test_jumeau_un_autre_nombre_de_tours_donne_autre_chose(self):
        self.assertNotEqual(
            commun.deriver("un mot tape"),
            pbkdf2_a_la_main(b"un mot tape", commun.SEL_RPCN, 100_000),
        )

    def test_deux_mots_neufs_different(self):
        self.assertNotEqual(commun.mot_de_passe_neuf(), commun.mot_de_passe_neuf())


class FichiersPrives(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.dossier = Path(self._t.name)

    def tearDown(self):
        self._t.cleanup()

    def test_un_fichier_prive_est_en_600(self):
        os.umask(0o022)
        chemin = commun.ecrire_prive(self.dossier, "a.json", b"{}")
        self.assertEqual(stat.S_IMODE(chemin.stat().st_mode), 0o600)
        self.assertEqual(chemin.read_bytes(), b"{}")
        self.assertEqual(sorted(p.name for p in self.dossier.iterdir()), ["a.json"])

    def test_un_lien_a_la_place_du_nom_est_remplace_sans_etre_suivi(self):
        cible = self.dossier / "ailleurs"
        cible.write_text("intact")
        (self.dossier / "a.json").symlink_to(cible)
        commun.ecrire_prive(self.dossier, "a.json", b"nouveau")
        self.assertEqual(cible.read_text(), "intact")
        self.assertFalse((self.dossier / "a.json").is_symlink())
        self.assertEqual((self.dossier / "a.json").read_bytes(), b"nouveau")

    def test_jumeau_un_dossier_lien_est_refuse(self):
        vrai = self.dossier / "vrai"
        vrai.mkdir(mode=0o700)
        (self.dossier / "lien").symlink_to(vrai)
        with self.assertRaises(OSError):
            commun.ecrire_prive(self.dossier / "lien", "a.json", b"x")
        with self.assertRaises(commun.ConfigError):
            commun.dossier_prive(self.dossier / "lien")

    def test_creer_en_700_ne_depend_pas_du_masque_et_ne_touche_pas_l_existant(self):
        """Un masque qui retire des droits au propriétaire (0o277) donnerait 500 à un
        `mkdir(mode=0o700)` seul: le `chmod` qui suit rend 700. Un dossier qui existait en 755
        reste en 755."""
        existant = self.dossier / "existant"
        existant.mkdir()
        existant.chmod(0o755)
        ancien = os.umask(0o277)
        try:
            commun.creer_en_700(existant / "a" / "b")
        finally:
            os.umask(ancien)
        for chemin, mode in (
            (existant, 0o755),
            (existant / "a", 0o700),
            (existant / "a" / "b", 0o700),
        ):
            with self.subTest(chemin=chemin.name):
                self.assertEqual(stat.S_IMODE(chemin.stat().st_mode), mode)

    def test_un_dossier_prive_est_cree_en_700_et_un_dossier_ouvert_refuse(self):
        cree = commun.dossier_prive(self.dossier / "comptes")
        self.assertEqual(stat.S_IMODE(cree.stat().st_mode), 0o700)
        ouvert = self.dossier / "ouvert"
        ouvert.mkdir()
        os.chmod(ouvert, 0o750)  # noqa: S103 -- le dossier ouvert est ce qu'on veut voir refusé
        with self.assertRaisesRegex(commun.ConfigError, "ouvert"):
            commun.dossier_prive(ouvert)

    def test_le_journal_refuse_une_ligne_qui_porte_un_secret(self):
        sortie = _Tampon()
        journal = commun.Journal(sortie)
        journal.interdire("SECRET42")
        journal(etape="a", valeur="rien")
        with self.assertRaises(RuntimeError):
            journal(etape="b", valeur="xSECRET42x")
        self.assertNotIn("SECRET42", sortie.texte)
        self.assertEqual(len(sortie.texte.splitlines()), 1)


class _Tampon:
    def __init__(self) -> None:
        self.texte = ""

    def write(self, texte: str) -> None:
        self.texte += texte

    def flush(self) -> None:
        return None


class Ticket(unittest.TestCase):
    def test_le_ticket_se_lit_comme_refresh_le_lit(self):
        lu = essai.lire_ticket(commun.ticket_np("archive", "BCES00850"))
        self.assertEqual(lu, {"npid": "archive", "titre": "BCES00850"})

    def test_jumeau_un_ticket_perime_ou_tronque_ne_se_lit_pas(self):
        perime = commun.ticket_np("archive", "BCES00850", maintenant_ms=1_000_000)
        self.assertIsNone(essai.lire_ticket(perime))
        self.assertIsNone(essai.lire_ticket(commun.ticket_np("archive", "BCES00850")[:-3]))


class Rpcn(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._t = tempfile.TemporaryDirectory()
        cls.faux = essai.FauxRpcn(Path(cls._t.name))

    @classmethod
    def tearDownClass(cls):
        cls.faux.fermer()
        cls._t.cleanup()

    def test_creer_puis_se_connecter_en_tls(self):
        mot = commun.mot_de_passe_neuf()
        cree = commun.rpcn_creer("127.0.0.1", self.faux.port, "Aina", mot, "a@nel3ab.invalid")
        self.assertEqual((cree["nom"], cree["protocole"]), ("NoError", 34))
        self.assertEqual(
            commun.rpcn_connexion("127.0.0.1", self.faux.port, "Aina", mot)["nom"], "NoError"
        )
        commande, chaines = self.faux.demandes[0]
        self.assertEqual(commande, commun.CREATION)
        self.assertEqual(chaines, ["Aina", mot, "Aina", commun.AVATAR, "a@nel3ab.invalid"])

    def test_jumeaux_nom_pris_sans_tenir_compte_de_la_casse_et_mauvais_mot(self):
        mot = commun.mot_de_passe_neuf()
        commun.rpcn_creer("127.0.0.1", self.faux.port, "Bobo", mot, "b@nel3ab.invalid")
        pris = commun.rpcn_creer("127.0.0.1", self.faux.port, "bobo", mot, "c@nel3ab.invalid")
        self.assertEqual(pris["nom"], "CreationExistingUsername")
        mauvais = commun.rpcn_connexion("127.0.0.1", self.faux.port, "Bobo", "0" * 64)
        self.assertEqual(mauvais["nom"], "LoginInvalidPassword")

    def test_jumeau_une_reponse_a_une_autre_demande_est_refusee(self):
        self.faux.decalage_id = 1
        try:
            with self.assertRaisesRegex(ConnectionError, "autre demande"):
                commun.rpcn_creer(
                    "127.0.0.1", self.faux.port, "Decale", "A" * 64, "d@nel3ab.invalid"
                )
        finally:
            self.faux.decalage_id = 0

    def test_une_chaine_avec_nul_est_refusee_avant_tout_envoi(self):
        avant = len(self.faux.demandes)
        with self.assertRaises(ValueError):
            commun.rpcn_creer("127.0.0.1", self.faux.port, "Nul\0x", "A" * 64, "n@nel3ab.invalid")
        self.assertEqual(len(self.faux.demandes), avant)


class Relais(unittest.TestCase):
    def setUp(self):
        self.banc = essai.Banc(magasin=set())

    def tearDown(self):
        self.banc.fermer()

    def test_le_relais_porte_http_et_rpcn_et_s_arrete_a_la_fin_de_son_entree(self):
        with self.banc.relais() as relais:
            reponse = relais.http("GET", "/api/v3/instance")
            self.assertEqual(reponse.status, 200)
            self.assertEqual(json.loads(reponse.corps)["data"]["instanceName"], "faux")
            mot = commun.mot_de_passe_neuf()
            cree = relais.rpcn("creer", npid="Relai", mot_de_passe=mot, email="r@nel3ab.invalid")
            self.assertEqual(cree["nom"], "NoError")
            processus = relais._processus
        self.assertEqual(processus.returncode, 0)
        self.assertNotIn(mot, " ".join(self.banc.argv_relais()))

    def test_jumeau_une_url_complete_est_refusee_par_le_relais(self):
        with (
            self.banc.relais() as relais,
            self.assertRaisesRegex(commun.RelaisError, "chemin refusé"),
        ):
            relais.http("GET", "http://exemple.invalid/x")

    def test_un_relais_mort_se_dit(self):
        relais = commun.Relais(["/usr/bin/python3", "-c", "import sys; sys.exit(7)"])
        with self.assertRaisesRegex(commun.RelaisError, "arrêté"):
            relais.http("GET", "/api/v3/instance")
        relais.fermer()

    def test_le_journal_du_relais_est_ecrit_en_600_sans_suivre_de_lien(self):
        """Il vit à côté des secrets: un lien posé à sa place n'est pas suivi, et le masque du
        processus ne l'ouvre pas aux autres."""
        with tempfile.TemporaryDirectory() as dossier:
            journal = Path(dossier) / "relais.err"
            ancien = os.umask(0)
            try:
                relais = commun.Relais(
                    ["/usr/bin/python3", "-c", "import sys; sys.stderr.write('dit')"], journal
                )
                relais._processus.wait(5)
                relais.fermer()
            finally:
                os.umask(ancien)
            self.assertEqual(stat.S_IMODE(journal.stat().st_mode), 0o600)
            self.assertEqual(journal.read_text(), "dit")
            # Déjà là en 644 (un ancien passage): ramené à 600, sans perdre ce qu'il dit.
            journal.chmod(0o644)
            commun.Relais(["/usr/bin/python3", "-c", "pass"], journal).fermer()
            self.assertEqual(stat.S_IMODE(journal.stat().st_mode), 0o600)
            # Le jumeau: le même nom devenu un lien vers un autre fichier.
            cible = Path(dossier) / "ailleurs"
            cible.write_text("")
            journal.unlink()
            journal.symlink_to(cible)
            with self.assertRaises(OSError):
                commun.Relais(["/usr/bin/python3", "-c", "pass"], journal)
            self.assertEqual(cible.read_text(), "")

    def test_un_relais_muet_se_dit_au_bout_du_delai(self):
        relais = commun.Relais(["/usr/bin/python3", "-c", "import time; time.sleep(30)"], delai=0.5)
        with self.assertRaisesRegex(commun.RelaisError, "pas répondu"):
            relais.http("GET", "/api/v3/instance")
        relais._processus.kill()
        relais.fermer()

    def test_la_commande_de_production(self):
        image = "python@sha256:" + "a" * 64
        argv = commun.argv_relais_docker(image, nom="essai")
        self.assertEqual(argv[:4], ["docker", "run", "-i", "--rm"])
        for attendu in (
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--read-only",
            "--pull=never",
        ):
            self.assertIn(attendu, argv)
        self.assertEqual(argv[argv.index("--name") + 1], "essai")
        self.assertEqual(argv[argv.index("--label") + 1], "nel3ab.lbp=relais")
        # Écrite une fois dans outils.json: sans nom donné, aucun nom figé, et le compte voulu.
        sans_nom = commun.argv_relais_docker(image, utilisateur="1000:1000")
        self.assertNotIn("--name", sans_nom)
        self.assertEqual(sans_nom[sans_nom.index("--user") + 1], "1000:1000")
        self.assertFalse(any(str(os.getpid()) in mot for mot in sans_nom))
        self.assertEqual(argv[argv.index("--network") + 1], "nel3ab-lbp-jeu")
        self.assertIn(f"{commun.DEPOT / 'moteurs'}:/depot/moteurs:ro", argv)
        attendu = ["-m", "moteurs.rpcs3.lbp.commun", "relais", "--refresh", commun.REFRESH]
        self.assertEqual(argv[-7:], [*attendu, "--rpcn", commun.RPCN])
        self.assertEqual(argv[argv.index("-w") + 1], "/depot")
        with self.assertRaises(commun.ConfigError):
            commun.argv_relais_docker("python:3.14.7-slim")


class Config(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.chemin = Path(self._t.name) / "outils.json"
        self.base = {
            "relais": ["docker", "run"],
            "refresh_cli": ["docker", "run"],
            "redemarrer_refresh": ["python3", "-m", "services", "redemarrer-refresh"],
            "comptes": "/x/comptes",
            "personnes": "/x/people.json",
            "tailscaled": "/var/run/tailscale/tailscaled.sock",
        }

    def tearDown(self):
        self._t.cleanup()

    def _lire(self, contenu):
        self.chemin.write_text(json.dumps(contenu))
        return commun.lire_config(self.chemin)

    def test_une_config_complete_se_lit(self):
        config = self._lire(self.base)
        self.assertIsNone(config.import_)
        self.assertIsNone(config.verrou_services)
        self.assertEqual(config.comptes, Path("/x/comptes"))
        commandes = {nom: ["x", nom] for nom in commun.COMMANDES_IMPORT}
        config = self._lire({**self.base, "import": {**commandes, "verrou": "/x/services.verrou"}})
        self.assertEqual(config.import_, commandes)
        self.assertEqual(config.verrou_services, Path("/x/services.verrou"))

    def test_jumeaux_cle_de_trop_cle_manquante_chemin_relatif_commande_vide(self):
        for mauvais in (
            {**self.base, "inconnue": 1},
            {k: v for k, v in self.base.items() if k != "relais"},
            {**self.base, "comptes": "comptes"},
            {**self.base, "relais": []},
            {**self.base, "import": {"demarrer": ["x"]}},
            {**self.base, "import": {nom: ["x"] for nom in commun.COMMANDES_IMPORT}},
            {
                **self.base,
                "import": {
                    **{nom: ["x"] for nom in commun.COMMANDES_IMPORT},
                    "verrou": "services.verrou",
                },
            },
            # Les clés qu'aucun outil ne lisait: refusées, pour qu'on ne croie pas les régler.
            {**self.base, "refresh": "http://10.213.62.11:10061"},
            {**self.base, "rpcn": "10.213.62.12"},
            {**self.base, "port_rpcn": 31313},
        ):
            with self.subTest(mauvais=sorted(mauvais)), self.assertRaises(commun.ConfigError):
                self._lire(mauvais)


class ExecuterCommande(unittest.TestCase):
    def test_une_commande_reussie_rend_ses_dernieres_lignes_bornees(self):
        """Cinq lignes au plus, chacune bornée, un objet JSON lu comme tel; une ligne
        coupée, qui n'est plus du JSON, reste du texte. Le jumeau: une commande qui échoue
        lève, avec ses dernières lignes."""
        longue = "x" * (commun.LIGNE_GARDEE_MAX + 50)
        script = (
            "import json\n"
            "for n in range(4): print(f'ligne {n}')\n"
            f"print('{longue}')\n"
            "print(json.dumps({'redemarre': 'nel3ab-lbp-refresh'}))\n"
            f"print(json.dumps({{'long': '{longue}'}}))\n"
            "print('[1, 2]')\n"
        )
        rendu = commun.executer_commande([sys.executable, "-c", script])
        self.assertEqual(
            rendu,
            [
                "ligne 3",
                "x" * commun.LIGNE_GARDEE_MAX,
                {"redemarre": "nel3ab-lbp-refresh"},
                ('{"long": "' + longue)[: commun.LIGNE_GARDEE_MAX],
                "[1, 2]",
            ],
        )
        self.assertEqual(commun.executer_commande(["/bin/true"]), [])
        with self.assertRaisesRegex(commun.RelaisError, "a rendu 3: dit"):
            commun.executer_commande(["/bin/sh", "-c", "echo dit; exit 3"])


class CliRefresh(unittest.TestCase):
    def test_la_commande_est_le_prefixe_puis_les_options(self):
        vus = []

        def executer(argv, **options):
            vus.append(argv)
            return subprocess.CompletedProcess(argv, 139, "An internal error occurred\n", "")

        code, sortie = commun.CliRefresh(["refresh"], executer)(
            ["--new-user", "-u", "x", "-e", "y"]
        )
        self.assertEqual((code, vus), (139, [["refresh", "--new-user", "-u", "x", "-e", "y"]]))
        self.assertIn("internal error", sortie)


if __name__ == "__main__":
    unittest.main()
