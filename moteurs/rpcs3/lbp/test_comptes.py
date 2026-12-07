"""La synchronisation des comptes LBP, contre de faux tailscaled, RPCN et Refresh stricts.

Le relais est le vrai module, lancé par `/usr/bin/python3`. Aucun essai ne lit
la vraie socket de tailscaled, `~/.local/state/nel3ab/people.json` ni
`~/.config/nel3ab` : tout est dans un dossier temporaire.

Les calculs recopiés du salon (le nom de l'emplacement, les membres du tailnet,
le nom proposé) sont comparés à l'original, chargé par son chemin, et aux
vecteurs que le worker partage avec le salon.
"""

import contextlib
import fcntl
import importlib.util
import io
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from moteurs.rpcs3.lbp import commun, comptes, essai

DEPOT = commun.DEPOT
VECTEURS = json.loads((DEPOT / "core/crates/emulator/person-key-vectors.json").read_text())


def _charger(nom: str, relatif: str):
    spec = importlib.util.spec_from_file_location(nom, DEPOT / relatif)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SALON_PERSONNES = _charger("salon_personnes", "control/nel3ab_control/personnes.py")
SALON_IDENTITE = _charger("salon_identite", "control/nel3ab_control/identity.py")


class CommeLeSalon(unittest.TestCase):
    def test_le_nom_de_l_emplacement_suit_les_vecteurs_partages(self):
        self.assertGreaterEqual(len(VECTEURS["vecteurs"]), 5)
        for vecteur in VECTEURS["vecteurs"]:
            with self.subTest(login=vecteur["login"]):
                self.assertEqual(comptes.dossier_personnel(vecteur["login"]), vecteur["dossier"])
                self.assertEqual(
                    comptes.dossier_personnel(vecteur["login"]),
                    SALON_PERSONNES.dossier_personnel(vecteur["login"]),
                )

    def test_les_membres_sont_lus_comme_le_salon_les_lit(self):
        statuts = [
            essai.statut_tailnet(
                [("A@Exemple.com", "Ana Lys"), ("b@exemple.com", "")], etiquetes=2
            ),
            {
                "User": {
                    "1": {"LoginName": "c@x.y", "DisplayName": "C"},
                    "2": {"LoginName": "d@x.y"},
                },
                "Self": {"UserID": 1, "Online": False},
                "Peer": {"p": {"UserID": 1, "Online": True, "ShareeNode": True}},
            },
            {"User": "pas un objet"},
            {},
        ]
        for statut in statuts:
            with self.subTest(statut=statut):
                miens = [tuple(vars(m).values()) for m in comptes.membres(statut)]
                salon = [tuple(vars(m).values()) for m in SALON_IDENTITE.membres(statut)]
                self.assertEqual(miens, salon)
        self.assertEqual(len(comptes.membres(statuts[0])), 2)

    def test_le_nom_propose_est_celui_du_salon(self):
        for login, affiche in (("a@x.y", "Ana Lys"), ("bob@x.y", ""), ("@x.y", ""), ("", "")):
            with self.subTest(login=login, affiche=affiche):
                self.assertEqual(
                    comptes.nom_propose(login, affiche),
                    SALON_IDENTITE.suggested_name(login, affiche),
                )


class Tailnet(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(prefix="ts-")
        self.dossier = Path(self._t.name)

    def tearDown(self):
        self._t.cleanup()

    def test_les_membres_par_la_localapi(self):
        faux = essai.FauxTailscaled(self.dossier, essai.statut_tailnet([("a@x.y", "Ana")]))
        try:
            trouves = comptes.tailnet(faux.chemin)
        finally:
            faux.fermer()
        self.assertEqual([(m.login, m.nom) for m in trouves], [("a@x.y", "Ana")])
        self.assertEqual(faux.demandes, [("local-tailscaled.sock", "/localapi/v0/status")])

    def test_jumeaux_erreur_socket_absente_et_reponse_illisible(self):
        faux = essai.FauxTailscaled(self.dossier, {"User": {}}, code=500)
        try:
            self.assertIsNone(comptes.tailnet(faux.chemin))
        finally:
            faux.fermer()
        self.assertIsNone(comptes.tailnet(self.dossier / "absente.sock"))


class Npid(unittest.TestCase):
    def membre(self, login="a@x.y", nom=""):
        return comptes.Membre(login, nom, 1, True, False)

    def test_nettoyer(self):
        for texte, attendu in (
            ("Aïn", "Ain"),
            ("Jean Pierre !", "Jean-Pierre"),
            ("__x__", "x"),
            ("Ça-va_bien", "Ca-va_bien"),
            ("une-tres-longue-phrase-de-pseudo", "une-tres-longue"),
            ("李小龍", ""),
        ):
            with self.subTest(texte=texte):
                self.assertEqual(comptes.nettoyer(texte), attendu)
                self.assertLessEqual(len(comptes.nettoyer(texte)), 16)

    def test_le_pseudo_puis_le_nom_propose_puis_le_repli(self):
        self.assertEqual(comptes.base_du_npid("Aïn", self.membre()), ("Ain", "pseudo"))
        self.assertEqual(
            comptes.base_du_npid("李", self.membre("bob@x.y", "Robert Dupont")),
            ("Robert", "nom-propose"),
        )
        self.assertEqual(
            comptes.base_du_npid(None, self.membre("bo@x.y", "李")), ("joueur", "repli")
        )

    def test_un_nom_pris_recoit_un_suffixe_sans_tenir_compte_de_la_casse(self):
        self.assertEqual(comptes.choisir("Souhib", set()), "Souhib")
        self.assertEqual(comptes.choisir("Souhib", {"souhib"}), "Souhib2")
        self.assertEqual(comptes.choisir("Archive", set()), "Archive2")
        long = "abcdefghijklmnop"
        self.assertEqual(comptes.choisir(long, {long}), "abcdefghijklmno2")


class Synchronisation(unittest.TestCase):
    def setUp(self):
        self.banc = essai.Banc()
        self.comptes = self.banc.dossier / "config" / "comptes"
        self.ouvertures = 0
        self.sortie = _Tampon()
        self.journal = commun.Journal(self.sortie)

    def tearDown(self):
        self.banc.fermer()

    def ouvrir(self):
        self.ouvertures += 1
        return self.banc.relais()

    def lancer(self, personnes, pseudos):
        return comptes.synchroniser(
            personnes,
            pseudos,
            self.comptes,
            self.ouvrir,
            self.banc.refresh.cli,
            self.journal,
            self.banc.horloge.dormir,
            self.banc.horloge,
            redemarrer=self.banc.refresh.redemarrer,
        )

    def compte(self, login):
        return json.loads((self.comptes / f"{comptes.dossier_personnel(login)}.json").read_text())

    def test_deux_personnes_deux_comptes_complets_en_600(self):
        personnes = [
            comptes.Membre("ain@x.y", "", 1, True, False),
            comptes.Membre("s@x.y", "S", 1, True, False),
        ]
        code = self.lancer(personnes, {"ain@x.y": "Aïn", "s@x.y": "Souhibou"})
        self.assertEqual(code, 0)
        for login, npid in (("ain@x.y", "Ain"), ("s@x.y", "Souhibou")):
            with self.subTest(login=login):
                compte = self.compte(login)
                self.assertEqual(compte["npid"], npid)
                self.assertTrue(comptes.compte_valide(compte))
                fichier = self.comptes / f"{comptes.dossier_personnel(login)}.json"
                self.assertEqual(stat.S_IMODE(fichier.stat().st_mode), 0o600)
                rpcn = self.banc.rpcn.comptes[npid.lower()]
                self.assertEqual(rpcn["mot_de_passe"], compte["mot_de_passe"])
                self.assertEqual(rpcn["email"], comptes.email_factice(login))
                self.assertIsNotNone(self.banc.refresh.utilisateur(npid))
        self.assertEqual(stat.S_IMODE(self.comptes.stat().st_mode), 0o700)
        self.assertEqual(list((self.comptes / "en-cours").iterdir()), [])
        self.assertEqual(self.ouvertures, 1)

    def test_seul_le_npid_va_sur_une_ligne_de_commande_et_rien_de_personnel_au_journal(self):
        """Le NPID est le nom en ligne public (décision 5: les autres joueurs le voient): il
        peut être sur la ligne de commande de `--new-user`, dans le conteneur de la ligne de
        commande de Refresh, que `ps` et `docker inspect` montrent. L'adresse de la personne,
        le courriel que RPCN garde (tiré de l'empreinte de cette adresse) et le mot de passe
        n'y sont jamais. Le journal n'a rien de tout cela, NPID compris. Chaque ligne de
        commande que les outils construisent est lue: celle du relais et chaque appel de la
        ligne de commande de Refresh."""
        login = "zoe@exemple.org"
        self.lancer([comptes.Membre(login, "Zoé", 1, True, False)], {login: "Zebulon"})
        compte = self.compte(login)
        lignes = json.dumps([self.banc.argv_relais(), *self.banc.refresh.cli_appels])
        # Le jumeau qui prouve que la lecture voit les appels: le NPID y est.
        self.assertIn(
            ["--new-user", "-u", compte["npid"]], [a[:3] for a in self.banc.refresh.cli_appels]
        )
        jamais = {
            "adresse": login,
            "partie locale de l'adresse": login.split("@")[0],
            "nom affiché": "Zoé",
            "courriel de RPCN": comptes.email_factice(login),
            "empreinte de l'adresse": comptes.empreinte(login)[:24],
            "mot de passe": compte["mot_de_passe"],
        }
        for nom, valeur in jamais.items():
            with self.subTest(jamais=nom):
                self.assertNotIn(valeur, lignes)
                self.assertNotIn(valeur, self.sortie.texte)
        self.assertNotIn(compte["npid"], self.sortie.texte)
        self.assertIn('"etat": "cree"', self.sortie.texte)

    def recherches(self) -> list[int]:
        return [c for m, chemin, c in self.banc.refresh.demandes if "/users/name/" in chemin]

    def test_vingt_cinq_personnes_neuves_restent_sous_la_limite_de_refresh(self):
        """`users/name` de Refresh v3.7.2: 30 demandes par 180 s et par adresse, puis 120 s
        de blocage (`SingleUserEndpointLimits`). Le passage s'y tient de lui-même: aucun 429,
        et il attend la fenêtre suivante au lieu de refuser la 11e personne."""
        personnes = [comptes.Membre(f"p{i}@x.y", "", 1, True, False) for i in range(25)]
        code = self.lancer(personnes, {p.login: f"Joueur{i}" for i, p in enumerate(personnes)})
        self.assertEqual(code, 0, self.sortie.texte)
        self.assertEqual(self.sortie.texte.count('"etat": "cree"'), 25)
        self.assertGreater(len(self.recherches()), 30)
        self.assertNotIn(429, self.recherches())
        self.assertTrue(any(s >= 1 for s in self.banc.horloge.sommes), "aucune attente")

    def test_un_429_fait_attendre_le_blocage_et_une_fenetre_puis_reprendre(self):
        """Un autre client a pris la limite à la même adresse (un passage d'avant, un autre
        outil): le 429 ne dit aucun délai, le passage attend le blocage et une fenêtre
        entière, une seule fois, puis reprend."""
        t = self.banc.horloge()
        self.banc.refresh.limiteur.seaux[("single-user-api", "127.0.0.1")] = {
            "debut": t,
            "compte": 30,
            "bloque": 0.0,
        }
        code = self.lancer([comptes.Membre("a@x.y", "", 1, True, False)], {"a@x.y": "Alpha"})
        self.assertEqual(code, 0, self.sortie.texte)
        self.assertEqual(self.compte("a@x.y")["npid"], "Alpha")
        self.assertEqual(self.recherches().count(429), 1)
        self.assertIn('"raison": "429 de Refresh"', self.sortie.texte)

    def test_jumeau_un_refresh_qui_refuse_toujours_arrete_la_personne_sans_boucler(self):
        t = self.banc.horloge()
        self.banc.refresh.limiteur.seaux[("single-user-api", "127.0.0.1")] = {
            "debut": t,
            "compte": 31,
            "bloque": t + 10**9,
        }
        code = self.lancer([comptes.Membre("a@x.y", "", 1, True, False)], {"a@x.y": "Alpha"})
        self.assertEqual(code, commun.RATE)
        self.assertEqual(self.recherches(), [429] * (comptes.ESSAIS_429 + 1))
        self.assertIn("429", self.sortie.texte)

    def test_le_faux_refresh_perd_son_travailleur_a_chaque_ligne_de_commande(self):
        """Le double joue ce que le labo final a prouvé: une ligne de commande, même sans
        effet, remplace le travailleur du Refresh qui tourne; un redémarrage le lui rend."""
        refresh = self.banc.refresh
        self.assertTrue(refresh.travailleur_vivant)
        refresh.cli(["--set-default", "-u", "personne"])
        self.assertFalse(refresh.travailleur_vivant)
        self.assertEqual(
            refresh.journal_refresh, ["Worker is shutting down as we've been replaced."]
        )
        refresh.redemarrer()
        self.assertTrue(refresh.travailleur_vivant)

    def lignes_refresh(self) -> list[dict]:
        lignes = [json.loads(un) for un in self.sortie.texte.splitlines()]
        return [un for un in lignes if un.get("etape") == "refresh"]

    def test_une_synchronisation_qui_cree_rend_son_travailleur_au_refresh_de_l_unite(self):
        """Labo final du 7 décembre 2026: chaque `--new-user` arrêtait le travail de fond du
        Refresh de l'unité (« Worker is shutting down as we've been replaced »). Le passage
        le redémarre une fois à sa fin. Le jumeau: un passage qui n'a rien créé ne redémarre
        rien."""
        personnes = [comptes.Membre(f"{x}@x.y", "", 1, True, False) for x in "ab"]
        self.assertEqual(self.lancer(personnes, {"a@x.y": "Alpha", "b@x.y": "Beta"}), 0)
        self.assertTrue(self.banc.refresh.travailleur_vivant)
        self.assertEqual(self.banc.refresh.redemarrages, 1)
        self.assertEqual(
            [(un["lignes_de_commande"], un["redemarre"]) for un in self.lignes_refresh()],
            [(2, True)],
        )
        appels = len(self.banc.refresh.cli_appels)
        self.assertEqual(self.lancer(personnes, {}), 0)
        self.assertEqual(len(self.banc.refresh.cli_appels), appels)
        self.assertEqual(self.banc.refresh.redemarrages, 1)
        self.assertEqual(len(self.lignes_refresh()), 1)

    def test_une_ligne_de_commande_qui_echoue_a_deja_remplace_le_travailleur(self):
        """Le serveur se construit avant de lire ses options: une commande qui sort sur 139
        a remplacé le travailleur aussi, et le passage redémarre Refresh."""
        vrai = self.banc.refresh.cli
        self.banc.refresh.cli = lambda a: (vrai(["--set-default", "-u", "x"]), (139, "boum"))[1]
        code = self.lancer([comptes.Membre("a@x.y", "", 1, True, False)], {"a@x.y": "Alpha"})
        self.banc.refresh.cli = vrai
        self.assertEqual(code, commun.RATE)
        self.assertEqual(self.banc.refresh.redemarrages, 1)
        self.assertTrue(self.banc.refresh.travailleur_vivant)

    def test_un_redemarrage_rate_fait_sortir_sur_11_et_le_dit(self):
        def rate():
            raise commun.RelaisError("/usr/bin/env a rendu 10: nel3ab-lbp-refresh ne tourne pas")

        code = comptes.synchroniser(
            [comptes.Membre("a@x.y", "", 1, True, False)],
            {"a@x.y": "Alpha"},
            self.comptes,
            self.ouvrir,
            self.banc.refresh.cli,
            self.journal,
            self.banc.horloge.dormir,
            self.banc.horloge,
            redemarrer=rate,
        )
        self.assertEqual(code, commun.RATE)
        (ligne,) = self.lignes_refresh()
        self.assertFalse(ligne["redemarre"])
        self.assertIn("ne tourne pas", ligne["raison"])
        self.assertTrue(
            comptes.compte_valide(self.compte("a@x.y")), "le compte est fait quand même"
        )

    def test_un_second_passage_ne_touche_a_rien_et_ne_lance_aucun_relais(self):
        personnes = [comptes.Membre("a@x.y", "", 1, True, False)]
        self.lancer(personnes, {"a@x.y": "Alpha"})
        avant = (
            self.compte("a@x.y"),
            len(self.banc.rpcn.demandes),
            len(self.banc.refresh.cli_appels),
        )
        self.assertEqual(self.lancer(personnes, {"a@x.y": "Autre pseudo"}), 0)
        apres = (
            self.compte("a@x.y"),
            len(self.banc.rpcn.demandes),
            len(self.banc.refresh.cli_appels),
        )
        self.assertEqual(avant, apres)
        self.assertEqual(self.ouvertures, 1)
        self.assertIn('"etat": "deja"', self.sortie.texte)

    def test_deux_personnes_au_meme_pseudo_ont_deux_npid(self):
        personnes = [
            comptes.Membre("a@x.y", "", 1, True, False),
            comptes.Membre("b@x.y", "", 1, True, False),
        ]
        self.assertEqual(self.lancer(personnes, {"a@x.y": "Jumeau", "b@x.y": "jumeau"}), 0)
        self.assertEqual(
            {self.compte("a@x.y")["npid"], self.compte("b@x.y")["npid"]}, {"Jumeau", "jumeau2"}
        )

    def test_un_nom_deja_a_quelqu_un_dans_rpcn_passe_au_suivant_sans_y_toucher(self):
        autre = commun.mot_de_passe_neuf()
        commun.rpcn_creer("127.0.0.1", self.banc.rpcn.port, "Squat", autre, "squat@nel3ab.invalid")
        self.assertEqual(
            self.lancer([comptes.Membre("a@x.y", "", 1, True, False)], {"a@x.y": "Squat"}), 0
        )
        self.assertEqual(self.compte("a@x.y")["npid"], "Squat2")
        self.assertEqual(self.banc.rpcn.comptes["squat"]["mot_de_passe"], autre)
        self.assertIsNone(self.banc.refresh.utilisateur("Squat"))

    def test_un_nom_deja_dans_refresh_passe_au_suivant(self):
        self.banc.refresh.cli(["--new-user", "-u", "nel3ab-admin", "-e", "admin@nel3ab.invalid"])
        self.lancer([comptes.Membre("a@x.y", "", 1, True, False)], {"a@x.y": "nel3ab-admin"})
        self.assertEqual(self.compte("a@x.y")["npid"], "nel3ab-admin2")
        self.assertNotIn("nel3ab-admin", self.banc.rpcn.comptes)

    def test_un_passage_coupe_entre_rpcn_et_refresh_se_reprend_avec_le_meme_mot_de_passe(self):
        membre = comptes.Membre("a@x.y", "", 1, True, False)
        emplacement = comptes.dossier_personnel("a@x.y")
        mot = commun.mot_de_passe_neuf()
        demande = {"npid": "Repris", "mot_de_passe": mot, "email": comptes.email_factice("a@x.y")}
        commun.dossier_prive(self.comptes / "en-cours")
        commun.ecrire_prive(
            self.comptes / "en-cours", f"{emplacement}.json", json.dumps(demande).encode()
        )
        commun.rpcn_creer("127.0.0.1", self.banc.rpcn.port, "Repris", mot, demande["email"])
        self.assertEqual(self.lancer([membre], {"a@x.y": "Tout autre"}), 0)
        self.assertEqual(self.compte("a@x.y"), {"npid": "Repris", "mot_de_passe": mot})
        self.assertIsNotNone(self.banc.refresh.utilisateur("Repris"))
        self.assertIn('"etat": "repris"', self.sortie.texte)
        self.assertFalse((self.comptes / "en-cours" / f"{emplacement}.json").exists())

    def test_refresh_qui_refuse_ne_laisse_aucun_fichier_de_compte(self):
        self.banc.refresh.cli = lambda arguments: (139, "An internal error occurred\n")
        membre = comptes.Membre("a@x.y", "", 1, True, False)
        code = self.lancer([membre], {"a@x.y": "Refuse"})
        self.assertEqual(code, commun.RATE)
        emplacement = comptes.dossier_personnel("a@x.y")
        self.assertFalse((self.comptes / f"{emplacement}.json").exists())
        self.assertTrue((self.comptes / "en-cours" / f"{emplacement}.json").exists())
        self.assertIn('"etat": "refus"', self.sortie.texte)

    def test_une_seconde_synchronisation_pendant_la_premiere_est_refusee_sans_rien_faire(self):
        commun.dossier_prive(self.comptes)
        fd = os.open(self.comptes / ".verrou", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            code = self.lancer([comptes.Membre("a@x.y", "", 1, True, False)], {"a@x.y": "Alpha"})
        finally:
            os.close(fd)
        self.assertEqual(code, commun.REFUS)
        self.assertEqual((self.banc.rpcn.demandes, self.ouvertures), ([], 0))
        self.assertEqual(
            self.lancer([comptes.Membre("a@x.y", "", 1, True, False)], {"a@x.y": "Alpha"}), 0
        )

    def test_un_fichier_de_compte_illisible_est_laisse_tel_quel(self):
        emplacement = comptes.dossier_personnel("a@x.y")
        commun.dossier_prive(self.comptes)
        commun.ecrire_prive(self.comptes, f"{emplacement}.json", b"{pas du json")
        code = self.lancer([comptes.Membre("a@x.y", "", 1, True, False)], {})
        self.assertEqual(code, commun.RATE)
        self.assertEqual((self.comptes / f"{emplacement}.json").read_bytes(), b"{pas du json")
        self.assertEqual(self.banc.rpcn.demandes, [])


class Principal(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(prefix="pr-")
        self.dossier = Path(self._t.name)

    def tearDown(self):
        self._t.cleanup()

    def config(self, **autres):
        contenu = {
            "relais": ["/bin/false"],
            "refresh_cli": ["/bin/false"],
            "redemarrer_refresh": ["/bin/false"],
            "comptes": str(self.dossier / "comptes"),
            "personnes": str(self.dossier / "people.json"),
            "tailscaled": str(self.dossier / "absente.sock"),
            **autres,
        }
        chemin = self.dossier / "outils.json"
        chemin.write_text(json.dumps(contenu))
        return chemin

    def test_par_la_ligne_de_commande_la_commande_d_outils_json_redemarre_refresh(self):
        """La synchronisation à la main, comme celle de l'unité, passe par `principal`: elle
        lit la commande de redémarrage dans outils.json et la lance une fois, après avoir créé
        un compte; un second passage, qui ne crée rien, ne la lance pas."""
        banc = essai.Banc()
        self.addCleanup(banc.fermer)
        tailscaled = essai.FauxTailscaled(
            self.dossier, essai.statut_tailnet([("a@x.y", "Alpha"), ("b@x.y", "Beta")])
        )
        self.addCleanup(tailscaled.fermer)
        lances = self.dossier / "redemarrages"
        # Comme `services redemarrer-refresh`: des lignes JSON sur la sortie, ici après six
        # lignes de texte; le journal garde les cinq dernières (labo final bis du
        # 7 décembre 2026: il ne gardait que « redemarre »).
        dit = (
            f'echo redemarrage >> "{lances}"; for n in 1 2 3 4 5 6; do echo "ligne $n"; done; '
            """echo '{"redemarre": "nel3ab-lbp-refresh"}'; """
            """echo '{"repondent": ["nel3ab-lbp-refresh", "nel3ab-lbp-rpcn"]}'"""
        )
        chemin = self.config(
            relais=banc.argv_relais(),
            tailscaled=str(tailscaled.chemin),
            redemarrer_refresh=["/bin/sh", "-c", dit],
        )
        sortie = io.StringIO()
        with (
            mock.patch.object(comptes.commun, "CliRefresh", lambda _prefixe: banc.refresh.cli),
            contextlib.redirect_stdout(sortie),
        ):
            self.assertEqual(comptes.principal(["synchroniser", "--config", str(chemin)]), 0)
            self.assertEqual(lances.read_text().splitlines(), ["redemarrage"])
            self.assertEqual(comptes.principal(["synchroniser", "--config", str(chemin)]), 0)
        self.assertEqual(lances.read_text().splitlines(), ["redemarrage"])
        (ligne,) = [
            un
            for un in map(json.loads, sortie.getvalue().splitlines())
            if un.get("etape") == "refresh"
        ]
        self.assertEqual(
            ligne.get("sortie"),
            [
                "ligne 4",
                "ligne 5",
                "ligne 6",
                {"redemarre": "nel3ab-lbp-refresh"},
                {"repondent": ["nel3ab-lbp-refresh", "nel3ab-lbp-rpcn"]},
            ],
        )

    def test_tailscaled_muet_refuse_sans_rien_creer(self):
        code = comptes.principal(["synchroniser", "--config", str(self.config())])
        self.assertEqual(code, commun.REFUS)
        self.assertFalse((self.dossier / "comptes").exists())

    def test_une_configuration_fausse_est_refusee(self):
        code = comptes.principal(["synchroniser", "--config", str(self.config(inconnue=1))])
        self.assertEqual(code, commun.REFUS)
        os.unlink(self.dossier / "outils.json")
        self.assertEqual(
            comptes.principal(["synchroniser", "--config", str(self.dossier / "outils.json")]),
            commun.REFUS,
        )


class _Tampon:
    def __init__(self) -> None:
        self.texte = ""

    def write(self, texte: str) -> None:
        self.texte += texte

    def flush(self) -> None:
        return None


if __name__ == "__main__":
    unittest.main()
