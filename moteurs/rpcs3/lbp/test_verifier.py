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

from moteurs.rpcs3.lbp import commun, essai, importer, verifier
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
    """ADR D84: les chiffres de l'archive arrivés dans les statistiques de chaque niveau."""

    setUp = Verifier.setUp
    tearDown = Verifier.tearDown

    def chiffres(self) -> dict:
        return {
            n["racine"]: {"hearts": 10 + i, "yay": 5, "boo": 1, "uniquePlays": 7}
            for i, n in enumerate(self.plan)
            if n["meme_racine_que"] is None
        }

    def arrives(self, chiffres: dict) -> None:
        for racine, c in chiffres.items():
            self.banc.refresh.niveaux[self.idents[racine]].update(
                hearts=c["hearts"], yayRatings=c["yay"], booRatings=c["boo"], uniquePlays=9
            )

    def verifier_avec(self, chiffres: dict) -> dict:
        with self.banc.relais() as reseau:
            return verifier.verifier(
                self.plan, verifier.Verification(reseau, self.banc.horloge.dormir), chiffres
            )

    def test_les_chiffres_arrives_sont_bons(self):
        chiffres = self.chiffres()
        self.arrives(chiffres)
        rapport = self.verifier_avec(chiffres)
        self.assertTrue(rapport["bon"], rapport)
        self.assertEqual(rapport["chiffres_en_dessous"], {})

    def test_jumeaux_un_niveau_pas_encore_recalcule_ou_absent_du_fichier(self):
        chiffres = self.chiffres()
        self.arrives(chiffres)
        a, b, c = self.plan[1], self.plan[8], self.plan[15]
        self.banc.refresh.niveaux[self.idents[a["racine"]]]["hearts"] = 0
        self.banc.refresh.niveaux[self.idents[b["racine"]]].update(booRatings=0, uniquePlays=6)
        del chiffres[c["racine"]]
        rapport = self.verifier_avec(chiffres)
        self.assertFalse(rapport["bon"])
        self.assertEqual(
            rapport["chiffres_en_dessous"],
            {
                a["id_archive"]: ["hearts"],
                b["id_archive"]: ["boo", "uniquePlays"],
                c["id_archive"]: ["absent du fichier"],
            },
        )

    def test_sans_les_chiffres_le_rapport_est_celui_d_avant(self):
        rapport = self.verifier_avec(None)
        self.assertTrue(rapport["bon"], rapport)
        self.assertNotIn("chiffres_en_dessous", rapport)
        self.assertFalse(self.verifier_avec(self.chiffres())["bon"])

    def test_l_option_chiffres_passe_les_niveaux_du_fichier(self):
        dossier = Path(tempfile.mkdtemp(prefix="lbp-verifier-"))
        self.addCleanup(shutil.rmtree, dossier, True)
        chemin_plan = dossier / "plan.json"
        importer.ecrire_plan(chemin_plan, self.plan, importer.LISTE_RETENUE)
        fichier = dossier / "chiffres.json"
        fichier.write_text(json.dumps({"format": "x", "levels": self.chiffres()}))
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
        ):
            arguments = ["--plan", str(chemin_plan)]
            self.assertEqual(verifier.principal([*arguments, "--chiffres", str(fichier)]), 0)
            self.assertEqual(verifier.principal(arguments), 0)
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
