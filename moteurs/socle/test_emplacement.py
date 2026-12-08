"""L'emplacement: les noms que le worker envoie passent, les chemins détournés non."""

import json
import tempfile
import unittest
from pathlib import Path

from moteurs.socle import emplacement

VECTEURS = Path(__file__).resolve().parents[2] / "core/crates/emulator/person-key-vectors.json"


class Nom(unittest.TestCase):
    def test_chaque_dossier_personnel_du_worker_passe(self):
        """Les vecteurs que saves.rs et le salon partagent (saves::folder_for)."""
        dossiers = [
            vecteur["dossier"]
            for vecteur in json.loads(VECTEURS.read_text(encoding="utf-8"))["vecteurs"]
            if vecteur["dossier"] is not None
        ]
        self.assertGreaterEqual(len(dossiers), 5)
        for dossier in [*dossiers, "neuve", "debloquee"]:
            with self.subTest(dossier=dossier):
                self.assertTrue(emplacement.valide(dossier))

    def test_un_chemin_detourne_ou_inconnu_est_refuse(self):
        for mauvais in (
            "joueur-../x",
            # Un premier caractère valide ne doit rien ouvrir derrière lui.
            "joueur-a/../../x",
            "joueur-a/b",
            "joueur-a.b",
            "neuve/x",
            "..",
            "",
            "joueur-",
            "joueur-Ami",
            "neuve\n",
            "/neuve",
            "partagee",
        ):
            with self.subTest(mauvais=mauvais):
                self.assertFalse(emplacement.valide(mauvais))

    def test_la_personne_d_une_sauvegarde_numerotee_est_son_emplacement_n1(self):
        """Sauvegardes multiples, 3.1: n°2 à 99 sans zéro devant. Chaque dossier personnel
        des vecteurs du worker se rend lui-même, et numéroté, rend le sien."""
        dossiers = [
            vecteur["dossier"]
            for vecteur in json.loads(VECTEURS.read_text(encoding="utf-8"))["vecteurs"]
            if vecteur["dossier"] is not None
        ]
        self.assertGreaterEqual(len(dossiers), 5)
        for dossier in [*dossiers, "joueur-ami"]:
            for numero in (2, 9, 10, 42, 99):
                with self.subTest(dossier=dossier, numero=numero):
                    self.assertEqual(emplacement.personne(f"{dossier}-s{numero}"), dossier)
            with self.subTest(dossier=dossier):
                self.assertEqual(emplacement.personne(dossier), dossier)

    def test_jumeaux_ce_qui_n_est_pas_un_numero_n_est_pas_retire(self):
        """-s1, -s0, -s01 et -s100 n'ont pas d'autre écriture: ces noms restent eux-mêmes,
        une personne à part entière. Et `joueur-s2` est la personne de clé « s2 »."""
        for nom in (
            "joueur-ami-s1",
            "joueur-ami-s0",
            "joueur-ami-s01",
            "joueur-ami-s100",
            "joueur-ami-s",
            "joueur-ami-2",
            "joueur-s2",
        ):
            with self.subTest(nom=nom):
                self.assertEqual(emplacement.personne(nom), nom)

    def test_une_partie_qui_n_est_a_personne_n_a_pas_de_personne(self):
        for nom in (
            "neuve",
            "debloquee",
            "neuve-s2",
            "joueur-",
            "joueur--s2",
            "joueur-Ami-s2",
            "joueur-a/../b-s2",
            "x-joueur-ami-s2",
            "",
        ):
            with self.subTest(nom=nom):
                self.assertIsNone(emplacement.personne(nom))

    def test_les_dossiers_numerotes_du_worker_passent_et_rendent_leur_n1(self):
        """Les vecteurs `numerotes` que saves.rs et le salon lisent aussi (contrats.md §1.2):
        chaque dossier, du n°1 au n°99, passe `valide`, et `personne` rend le dossier n°1 du
        même login, celui de `vecteurs`. Un dossier nul n'a pas de personne: le n°1 retombe
        sur `neuve`, et `neuve` numéroté n'est pas un emplacement."""
        vecteurs = json.loads(VECTEURS.read_text(encoding="utf-8"))
        anciens = {vecteur["login"]: vecteur["dossier"] for vecteur in vecteurs["vecteurs"]}
        dossiers = vecteurs["numerotes"]["dossiers"]
        self.assertGreaterEqual(len([d for d in dossiers if d["dossier"] is not None]), 10)
        self.assertTrue(any(d["dossier"] is None for d in dossiers))
        premiers = {d["login"]: d["dossier"] for d in dossiers if d["numero"] == 1}
        self.assertGreaterEqual(len(premiers), 3)
        for login, premier in premiers.items():
            with self.subTest(login=login):
                # Le n°1 garde le nom d'aujourd'hui: c'est la personne que les comptes lisent.
                self.assertIsNotNone(premier)
                self.assertEqual(premier, anciens[login])
        for vecteur in dossiers:
            dossier, numero = vecteur["dossier"], vecteur["numero"]
            with self.subTest(login=vecteur["login"], numero=numero):
                if dossier is None:
                    self.assertIsNone(anciens[vecteur["login"]])
                    self.assertFalse(emplacement.valide(f"neuve-s{numero}"))
                    self.assertIsNone(emplacement.personne(f"neuve-s{numero}"))
                    continue
                self.assertTrue(emplacement.valide(dossier))
                self.assertEqual(emplacement.personne(dossier), premiers[vecteur["login"]])

    def test_jumeaux_un_suffixe_qui_n_est_pas_un_numero_ne_rend_jamais_le_n1(self):
        """`pas_un_numero` des vecteurs, collé à chaque dossier n°1: le nom n'est pas une
        sauvegarde de cette personne. `-s2-s3` rend `<n°1>-s2`, qui n'est pas le n°1; le
        worker ne produit jamais ce nom (contrats.md §1.2)."""
        numerotes = json.loads(VECTEURS.read_text(encoding="utf-8"))["numerotes"]
        premiers = [d["dossier"] for d in numerotes["dossiers"] if d["numero"] == 1]
        suffixes = numerotes["pas_un_numero"]
        self.assertGreaterEqual(len(premiers), 3)
        self.assertIn("-s1", suffixes)
        self.assertIn("-s100", suffixes)
        self.assertGreaterEqual(len(suffixes), 10)
        for premier in premiers:
            for suffixe in suffixes:
                with self.subTest(dossier=premier, suffixe=suffixe):
                    self.assertNotEqual(emplacement.personne(premier + suffixe), premier)

    def test_le_chemin_met_le_titre_en_minuscules_sous_l_etat_resolu(self):
        with tempfile.TemporaryDirectory() as temporaire:
            lien = Path(temporaire) / "lien"
            (Path(temporaire) / "vrai").mkdir()
            lien.symlink_to(Path(temporaire) / "vrai")
            self.assertEqual(
                emplacement.chemin(str(lien), "534507D6", "neuve"),
                (Path(temporaire) / "vrai").resolve() / "534507d6/neuve",
            )


class Verrou(unittest.TestCase):
    def test_un_emplacement_tenu_refuse_une_seconde_partie(self):
        with tempfile.TemporaryDirectory() as temporaire:
            slot = Path(temporaire) / "state/534507d6/neuve"
            with emplacement.tenu(slot):
                self.assertTrue((slot / "running.lock").is_file())
                with self.assertRaises(BlockingIOError), emplacement.tenu(slot):
                    pass
                # Le jumeau: un autre emplacement du même jeu reste libre.
                with emplacement.tenu(slot.with_name("joueur-ami")):
                    pass
            # Relâché à la sortie: la partie suivante le prend.
            with emplacement.tenu(slot):
                pass


if __name__ == "__main__":
    unittest.main()
