"""La vérification d'après l'import, contre le faux Refresh, par le vrai relais.

Chaque écart qu'elle doit voir a son jumeau : un team pick absent, un titre
changé, un niveau absent ou hors du plan, un rôle resté Trusted, un 429.
"""

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from moteurs.rpcs3.lbp import commun, essai, importer, services, verifier
from moteurs.rpcs3.lbp.test_importer import LanceurFaux, _Tampon, entree, plan_de


def remplir(faux: essai.FauxRefresh, plan: list[dict]) -> dict[str, int]:
    """Refresh tel qu'un import réussi le laisse : un niveau complet par racine du plan."""
    faux.cli(["--new-user", "-u", "archive", "-e", "archive@nel3ab.invalid"])
    faux.cli(["--new-user", "-u", "nel3ab-import", "-e", "import@nel3ab.invalid"])
    idents = {}
    for n in plan:
        if n["meme_racine_que"] is not None:
            continue
        ident = faux.ajouter_niveau(
            n["racine"], n["titre"], "archive", commun.VERSIONS[n["jeu"]], n["sous_niveau"]
        )
        faux.niveaux[ident].update(teamPicked=True, isReUpload=True, originalPublisher=n["auteur"])
        idents[n["racine"]] = ident
    return idents


class Verifier(unittest.TestCase):
    def setUp(self):
        self.plan = plan_de({"lbp1": 5, "lbp2": 7, "lbp3": 9})
        self.plan.append(
            entree(9999, "lbp2", self.plan[0]["racine"], meme_racine_que=self.plan[0]["id_archive"])
        )
        self.banc = essai.Banc(magasin={n["racine"] for n in self.plan})
        self.idents = remplir(self.banc.refresh, self.plan)

    def tearDown(self):
        self.banc.fermer()

    def verifier(self):
        with self.banc.relais() as reseau:
            return verifier.verifier(
                self.plan, verifier.Verification(reseau, self.banc.horloge.dormir)
            )

    def test_un_import_complet_est_bon(self):
        rapport = self.verifier()
        self.assertTrue(rapport["bon"], rapport)
        self.assertEqual(
            (rapport["attendus"], rapport["presents"], rapport["meme_racine"]), (21, 21, 1)
        )
        self.assertEqual(
            {jeu: v["vus"] for jeu, v in rapport["jetons"].items()},
            {"lbp1": 5, "lbp2": 12, "lbp3": 21},
        )
        self.assertEqual(rapport["roles"], {"archive": 0, "nel3ab-import": 0})

    def test_un_sous_niveau_est_verifie_par_sa_racine_et_un_joueur_ne_le_voit_pas_dans_les_listes(
        self,
    ):
        self.plan[5]["sous_niveau"] = True
        self.banc.refresh.niveaux[self.idents[self.plan[5]["racine"]]]["isSubLevel"] = True
        rapport = self.verifier()
        self.assertTrue(rapport["bon"], rapport)
        self.assertEqual(rapport["presents"], 21)
        self.assertEqual(rapport["jetons"]["lbp2"], {"vus": 11, "attendus": 11})

    def test_jumeau_un_team_pick_absent(self):
        n = self.plan[6]
        self.banc.refresh.niveaux[self.idents[n["racine"]]]["teamPicked"] = False
        rapport = self.verifier()
        self.assertFalse(rapport["bon"])
        self.assertEqual(rapport["team_pick_faux"], [n["id_archive"]])
        self.assertEqual(rapport["jetons"]["lbp2"], {"vus": 11, "attendus": 11})

    def test_jumeaux_titre_jeu_createur_reupload(self):
        a, b, c, d = self.plan[1], self.plan[2], self.plan[3], self.plan[4]
        niveaux = self.banc.refresh.niveaux
        niveaux[self.idents[a["racine"]]]["title"] = "autre"
        niveaux[self.idents[b["racine"]]]["gameVersion"] = 2
        niveaux[self.idents[c["racine"]]]["originalPublisher"] = "quelqu'un"
        niveaux[self.idents[d["racine"]]]["isReUpload"] = False
        rapport = self.verifier()
        self.assertEqual(
            (
                rapport["titre_faux"],
                rapport["jeu_faux"],
                rapport["createur_faux"],
                rapport["reupload_faux"],
            ),
            ([a["id_archive"]], [b["id_archive"]], [c["id_archive"]], [d["id_archive"]]),
        )
        self.assertFalse(rapport["bon"])

    def test_jumeau_un_niveau_absent(self):
        n = self.plan[10]
        del self.banc.refresh.niveaux[self.idents[n["racine"]]]
        rapport = self.verifier()
        self.assertEqual((rapport["absents"], rapport["hors_plan"]), ([n["id_archive"]], []))
        self.assertFalse(rapport["bon"])

    def test_jumeau_un_niveau_d_archive_hors_du_plan(self):
        etranger = self.banc.refresh.ajouter_niveau(essai.sha1(b"etranger"), "X", "archive", 0)
        rapport = self.verifier()
        self.assertEqual((rapport["absents"], rapport["hors_plan"]), ([], [etranger]))
        self.assertEqual(rapport["jetons"]["lbp1"], {"vus": 5, "attendus": 5})
        self.assertFalse(rapport["bon"])

    def test_jumeau_un_team_pick_d_un_autre_editeur_change_ce_que_voit_un_jeton(self):
        self.banc.refresh.cli(["--new-user", "-u", "Joueur", "-e", "j@nel3ab.invalid"])
        autre = self.banc.refresh.ajouter_niveau(essai.sha1(b"joueur"), "Y", "Joueur", 1)
        self.banc.refresh.niveaux[autre]["teamPicked"] = True
        rapport = self.verifier()
        self.assertEqual(
            (rapport["absents"], rapport["hors_plan"], rapport["team_pick_faux"]), ([], [], [])
        )
        self.assertEqual(rapport["jetons"]["lbp2"], {"vus": 13, "attendus": 12})
        self.assertFalse(rapport["bon"])

    def test_jumeau_archive_restee_trusted(self):
        self.banc.refresh.cli(["--set-trusted", "-u", "archive"])
        rapport = self.verifier()
        self.assertEqual(rapport["roles"]["archive"], essai.TRUSTED)
        self.assertFalse(rapport["bon"])

    def test_tout_utilisateur_au_role_non_nul_rend_la_verification_fausse(self):
        """Pas seulement `archive` et `nel3ab-import`: avec les tickets non vérifiés, un
        moteur peut se présenter sous n'importe quel nom, et un administrateur passe la
        lecture seule. Un joueur Trusted, un administrateur posé à la main: chacun est nommé."""
        for nom, option, role in (
            ("Joueur", "--set-trusted", essai.TRUSTED),
            ("nel3ab-admin", "--set-admin", essai.ADMIN),
            ("Curieux", "--set-curator", essai.CURATEUR),
        ):
            with self.subTest(utilisateur=nom):
                self.banc.refresh.cli(["--new-user", "-u", nom, "-e", f"{nom}@nel3ab.invalid"])
                self.banc.refresh.cli([option, "-u", nom])
                rapport = self.verifier()
                self.assertEqual(rapport["roles_non_nuls"], {nom: role})
                self.assertEqual(rapport["roles"], {"archive": 0, "nel3ab-import": 0})
                self.assertFalse(rapport["bon"])
                self.banc.refresh.cli(["--set-default", "-u", nom])
        # Le jumeau: les mêmes utilisateurs revenus au rôle ordinaire.
        rapport = self.verifier()
        self.assertEqual(rapport["roles_non_nuls"], {})
        self.assertTrue(rapport["bon"], rapport)

    def test_un_role_non_nul_sur_la_seconde_page_est_vu(self):
        """La liste se lit page par page: 120 joueurs, le privilégié est le plus ancien."""
        self.banc.refresh.utilisateurs.clear()
        self.banc.refresh.cli(["--new-user", "-u", "Ancien", "-e", "ancien@nel3ab.invalid"])
        self.banc.refresh.cli(["--set-trusted", "-u", "Ancien"])
        for i in range(118):
            self.banc.refresh.cli(["--new-user", "-u", f"joueur{i}", "-e", f"j{i}@nel3ab.invalid"])
        remplir(self.banc.refresh, [])
        rapport = self.verifier()
        self.assertEqual(rapport["utilisateurs"], {"lus": 121, "annonces": 121})
        self.assertEqual(rapport["roles_non_nuls"], {"Ancien": essai.TRUSTED})
        self.assertFalse(rapport["bon"])
        # Le jumeau: le même nombre de joueurs, aucun privilégié.
        self.banc.refresh.cli(["--set-default", "-u", "Ancien"])
        self.assertEqual(self.verifier()["roles_non_nuls"], {})

    def test_une_liste_des_utilisateurs_fermee_arrete_la_verification(self):
        """`PermitShowingOnlineUsers` à faux: 404. Une liste vide ne prouve aucun rôle."""
        self.banc.refresh.montrer_les_utilisateurs = False
        with self.assertRaisesRegex(importer.ImportRateError, "liste des utilisateurs: 404"):
            self.verifier()

    def test_un_429_fait_attendre_puis_reprendre(self):
        t = self.banc.horloge()
        self.banc.refresh.limiteur.seaux[("level-list", "127.0.0.1")] = {
            "debut": t,
            "compte": 50,
            "bloque": 0.0,
        }
        rapport = self.verifier()
        self.assertTrue(rapport["bon"], rapport)
        self.assertGreaterEqual(rapport["attentes_429"], 1)
        self.assertIn(verifier.ATTENTE_429_S, self.banc.horloge.sommes)


class Chiffres(unittest.TestCase):
    """ADR D84: les chiffres de l'archive arrivés dans les statistiques de chaque niveau: cœurs
    et pouces égaux à ceux du fichier (lecture seule), joueurs uniques et parties au moins."""

    def setUp(self):
        Verifier.setUp(self)
        # Un sous-niveau d'archive: la liste du jeu ne le montre qu'à son éditeur.
        self.plan[3]["sous_niveau"] = True
        self.banc.refresh.niveaux[self.idents[self.plan[3]["racine"]]]["isSubLevel"] = True

    tearDown = Verifier.tearDown

    def chiffres(self) -> dict:
        return {
            n["racine"]: {
                "hearts": 10 + i,
                "plays": 100 + i,
                "uniquePlays": 7,
                "completions": 3,
                "yay": 5,
                "boo": 1,
                "lbp1StarRating": None,
            }
            for i, n in enumerate(self.plan)
            if n["meme_racine_que"] is None
        }

    def arrives(self, chiffres: dict) -> None:
        """Ce qu'un recalcul de notre Refresh écrit, sans aucune relation réelle."""
        for racine, c in chiffres.items():
            self.banc.refresh.niveaux[self.idents[racine]].update(
                hearts=c["hearts"],
                yayRatings=c["yay"],
                booRatings=c["boo"],
                uniquePlays=c["uniquePlays"],
                playCount=c["plays"],
            )

    def niveau(self, n: dict) -> dict:
        return self.banc.refresh.niveaux[self.idents[n["racine"]]]

    def verifier_avec(self, chiffres: dict | None) -> dict:
        with self.banc.relais() as reseau:
            return verifier.verifier(
                self.plan, verifier.Verification(reseau, self.banc.horloge.dormir), chiffres
            )

    def test_les_chiffres_arrives_sont_bons(self):
        chiffres = self.chiffres()
        self.arrives(chiffres)
        rapport = self.verifier_avec(chiffres)
        self.assertTrue(rapport["bon"], rapport)
        self.assertEqual(rapport["chiffres_ecarts"], {})
        self.assertEqual(
            rapport["chiffres_regles"],
            {
                "egaux": ["boo", "hearts", "yay"],
                "au_moins": ["plays", "uniquePlays"],
                "non_lus": ["completions"],
            },
        )

    def test_une_partie_apres_l_archive_reste_bonne(self):
        """Une partie LBP1 compte deux parties (`enterLevel` puis `play`) et un joueur unique."""
        chiffres = self.chiffres()
        self.arrives(chiffres)
        for n in (self.plan[0], self.plan[3]):
            self.niveau(n)["playCount"] += 2
            self.niveau(n)["uniquePlays"] += 1
        rapport = self.verifier_avec(chiffres)
        self.assertTrue(rapport["bon"], rapport)

    def test_jumeaux_chaque_chiffre_faux_est_nomme(self):
        chiffres = self.chiffres()
        self.arrives(chiffres)
        cas = {
            self.plan[1]["id_archive"]: ({"hearts": 0}, ["hearts"]),
            self.plan[2]["id_archive"]: (
                {"hearts": 2 * chiffres[self.plan[2]["racine"]]["hearts"]},
                ["hearts"],
            ),
            self.plan[3]["id_archive"]: ({"yayRatings": 6}, ["yay"]),
            self.plan[4]["id_archive"]: ({"booRatings": 0}, ["boo"]),
            self.plan[5]["id_archive"]: ({"booRatings": 2}, ["boo"]),
            self.plan[6]["id_archive"]: ({"uniquePlays": 6}, ["uniquePlays"]),
            self.plan[7]["id_archive"]: ({"playCount": 99}, ["plays"]),
            self.plan[8]["id_archive"]: ({"hearts": "12"}, ["hearts"]),
        }
        par_id = {n["id_archive"]: n for n in self.plan}
        for ident, (changes, _) in cas.items():
            self.niveau(par_id[ident]).update(changes)
        absent = self.plan[15]
        del chiffres[absent["racine"]]
        rapport = self.verifier_avec(chiffres)
        self.assertFalse(rapport["bon"])
        self.assertEqual(
            rapport["chiffres_ecarts"],
            {
                **{ident: noms for ident, (_, noms) in cas.items()},
                absent["id_archive"]: ["absent du fichier"],
            },
        )

    def test_les_parties_se_lisent_page_apres_page(self):
        """Plus de niveaux qu'une page de la liste du jeu (`importer.PAGE`, 100): la production en
        a 2 534. Le plus ancien est au bout de la seconde page, et ses parties y sont lues."""
        self.banc.fermer()
        self.plan = plan_de({"lbp1": 40, "lbp2": 45, "lbp3": 50})
        self.banc = essai.Banc(magasin={n["racine"] for n in self.plan})
        self.idents = remplir(self.banc.refresh, self.plan)
        chiffres = self.chiffres()
        self.arrives(chiffres)
        self.assertGreater(len(chiffres), importer.PAGE)
        rapport = self.verifier_avec(chiffres)
        self.assertTrue(rapport["bon"], rapport)
        self.assertEqual((rapport["attendus"], rapport["chiffres_ecarts"]), (135, {}))
        # Le jumeau: le plus ancien a une partie de moins que le fichier, et c'est dit.
        ancien = self.plan[0]
        self.niveau(ancien)["playCount"] -= 1
        rapport = self.verifier_avec(chiffres)
        self.assertFalse(rapport["bon"])
        self.assertEqual(rapport["chiffres_ecarts"], {ancien["id_archive"]: ["plays"]})

    def test_des_parties_que_la_liste_ne_montre_pas_sont_nommees(self):
        """Un chiffre non mesuré est dit absent, jamais compté juste."""
        chiffres = self.chiffres()
        racine = self.plan[0]["racine"]
        publie = {"hearts": 10, "yayRatings": 5, "booRatings": 1, "uniquePlays": 7}
        self.assertEqual(verifier.ecarts_de_chiffres(publie, racine, chiffres, {racine: 100}), [])
        self.assertEqual(
            verifier.ecarts_de_chiffres(publie, racine, chiffres, {}), ["plays non lues"]
        )

    def test_sans_les_chiffres_le_rapport_est_celui_d_avant(self):
        rapport = self.verifier_avec(None)
        self.assertTrue(rapport["bon"], rapport)
        self.assertNotIn("chiffres_ecarts", rapport)
        self.assertNotIn("chiffres_regles", rapport)
        self.assertFalse(self.verifier_avec(self.chiffres())["bon"])

    def test_l_option_chiffres_lit_le_fichier_avec_les_regles_de_refresh(self):
        dossier = Path(tempfile.mkdtemp(prefix="lbp-verifier-"))
        self.addCleanup(shutil.rmtree, dossier, True)
        chemin_plan = dossier / "plan.json"
        importer.ecrire_plan(chemin_plan, self.plan, importer.LISTE_RETENUE)
        fichier = dossier / "chiffres.json"
        fichier.write_text(
            json.dumps({"format": services.FORMAT_CHIFFRES, "levels": self.chiffres()})
        )
        vus = []

        def verifier_espion(plan, verification, chiffres=None):
            vus.append(chiffres)
            return {"bon": True}

        config = SimpleNamespace(relais=["true"], comptes=dossier / "comptes")
        with (
            mock.patch.object(commun, "lire_config", return_value=config),
            mock.patch.object(commun, "Relais", return_value=contextlib.nullcontext(None)),
            mock.patch.object(verifier, "verifier", verifier_espion),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            arguments = ["--plan", str(chemin_plan)]
            self.assertEqual(verifier.principal([*arguments, "--chiffres", str(fichier)]), 0)
            self.assertEqual(verifier.principal(arguments), 0)
            # Un fichier que Refresh refuserait: la vérification aussi.
            fichier.write_text(json.dumps({"format": "x", "levels": self.chiffres()}))
            self.assertEqual(
                verifier.principal([*arguments, "--chiffres", str(fichier)]), commun.REFUS
            )
        self.assertEqual(vus, [self.chiffres(), None])


class ImportPuisVerification(unittest.TestCase):
    def test_un_import_du_faux_refresh_se_verifie_bon(self):
        plan = plan_de({"lbp1": 4, "lbp2": 9, "lbp3": 5})
        banc = essai.Banc(magasin={n["racine"] for n in plan})
        try:
            code = importer.importer(
                plan,
                "e" * 64,
                LanceurFaux(banc),
                banc.dossier / "secrets",
                banc.dossier / "recu.json",
                commun.Journal(_Tampon()),
                banc.horloge.dormir,
                banc.horloge,
            )
            self.assertEqual(code, 0)
            with banc.relais() as reseau:
                rapport = verifier.verifier(
                    plan, verifier.Verification(reseau, banc.horloge.dormir)
                )
        finally:
            banc.fermer()
        self.assertTrue(rapport["bon"], rapport)
        self.assertEqual(rapport["jetons"]["lbp2"], {"vus": 13, "attendus": 13})


if __name__ == "__main__":
    unittest.main()
