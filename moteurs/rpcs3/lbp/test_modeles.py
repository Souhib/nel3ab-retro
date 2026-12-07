"""Les modèles de profil et le choix de la lune, sur des profils et des niveaux faits ici.

Les profils sont écrits par le codec à partir de son schéma (`essai.littlefart`,
`essai.bigfart`), les niveaux sont de petites ressources rangées dans un magasin
temporaire, et l'archive est un `dry.db` réduit. Aucun essai ne lit un profil de
jeu ni l'archive du labo, et aucun n'écrit sous `~/.local/share/nel3ab`.

Ce que ces essais ne prouvent pas : que LBP1, LBP2 et LBP3 acceptent les modèles
(le labo menus et le labo profil l'ont vu sur leurs profils ; le labo final le
prouve sur les modèles de production), ni que les profils sources n'ont jamais
été connectés au-delà de ce que leurs champs disent.
"""

import hashlib
import io
import json
import os
import stat
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from moteurs.rpcs3.lbp import commun, essai, importer, modeles, profil_local, profil_lune


class Banc(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(prefix="modeles-")
        self.dossier = Path(self._t.name)
        self.magasin = self.dossier / "niveaux"
        self.archive = self.dossier / "dry.db"
        self.sortie = self.dossier / "modeles"
        self.sortie.mkdir()

    def tearDown(self):
        for chemin in self.dossier.rglob("*"):
            if chemin.is_file() and not chemin.is_symlink():
                os.chmod(chemin, 0o644)
        self._t.cleanup()

    def niveau(self, ident, coeurs, jeu="lbp3", aventure=False, manque=False):
        """Un niveau complet (racine, icône, une texture), ou auquel manque sa texture."""
        texture = essai.ressource(f"texture {ident}", magie=b"TEX ")
        h_texture = hashlib.sha1(texture, usedforsecurity=False).digest()
        if not manque:
            essai.ranger(self.magasin, texture)
        racine = essai.ranger(self.magasin, essai.ressource(f"racine {ident}", [h_texture]))
        icone = essai.ranger(self.magasin, essai.ressource(f"icone {ident}", magie=b"TEX "))
        game = {"lbp1": 0, "lbp2": 1, "lbp3": 2}[jeu]
        return {
            "id": ident,
            "nom": f"Niveau {ident}",
            "racine": racine,
            "icone": icone,
            "coeurs": coeurs,
            "aventure": aventure,
            "game": game,
            "jeu": jeu,
        }

    def source(self, jeu, fichier, octets, autres=None, ici="sources"):
        titre = commun.TITRES[jeu]
        dossier = self.dossier / ici / jeu / f"{titre}_USER1"
        (dossier / "USRDIR").mkdir(parents=True)
        (dossier / "USRDIR" / fichier).write_bytes(octets)
        (dossier / "PARAM.SFO").write_bytes(b"SFO " + jeu.encode())
        (dossier / "ICON0.PNG").write_bytes(b"\x89PNG " + jeu.encode())
        for nom, contenu in (autres or {}).items():
            (dossier / nom).write_bytes(contenu)
        return dossier


class Choisir(Banc):
    def test_les_plus_aimes_sans_aventure_ni_fichier_manquant_et_egalite_par_numero(self):
        niveaux = [
            self.niveau(10, 500, "lbp1"),
            self.niveau(11, 900, "lbp2", aventure=True),
            self.niveau(12, 800, "lbp3", manque=True),
            self.niveau(13, 700, "lbp2"),
            self.niveau(9, 500, "lbp3"),
            self.niveau(14, 100, "lbp1"),
        ]
        essai.archive(
            self.archive, [{**n, "racine": n["racine"], "icone": n["icone"]} for n in niveaux]
        )
        choix = modeles.choisir(
            [{"id": n["id"], "jeu": n["jeu"]} for n in niveaux],
            self.archive,
            self.magasin,
            nombre=3,
        )
        self.assertEqual([n["id"] for n in choix["niveaux"]], [13, 9, 10])
        self.assertEqual(choix["par_jeu"], {"lbp1": 1, "lbp2": 1, "lbp3": 1})
        self.assertEqual(choix["ecartes_avant_le_dernier"]["aventures"], [11])
        self.assertEqual(
            choix["ecartes_avant_le_dernier"]["fichiers_manquants"], [{"id": 12, "manquants": 1}]
        )
        self.assertEqual(choix["niveaux"][0]["ressources"], 3)

    def test_jumeau_pas_assez_de_niveaux_complets(self):
        niveaux = [self.niveau(1, 5), self.niveau(2, 4, manque=True)]
        essai.archive(self.archive, niveaux)
        with self.assertRaisesRegex(modeles.ModeleError, "1 niveaux complets"):
            modeles.choisir(
                [{"id": n["id"], "jeu": n["jeu"]} for n in niveaux], self.archive, self.magasin, 2
            )

    def test_la_liste_pour_le_proprietaire(self):
        n = self.niveau(1, 5)
        essai.archive(self.archive, [{**n, "nom": "A | B"}])
        choix = {
            "selection_sha256": "f" * 64,
            **modeles.choisir([{"id": 1, "jeu": "lbp3"}], self.archive, self.magasin, 1),
        }
        texte = modeles.en_markdown(choix)
        self.assertIn("| 1 | 1 | A \\| B | lbp3 | 5 |", texte)
        self.assertIn("f" * 64, texte)

    def test_une_lune_de_61_niveaux_distincts_de_la_liste_decidee(self):
        chemin = self.dossier / "lune.json"
        niveaux = [{"id": i} for i in range(61)]
        chemin.write_text(
            json.dumps({"selection_sha256": importer.LISTE_RETENUE, "niveaux": niveaux})
        )
        self.assertEqual(modeles.lire_lune(chemin), list(range(61)))
        for mauvais in (
            {"selection_sha256": "0" * 64, "niveaux": niveaux},
            {"selection_sha256": importer.LISTE_RETENUE, "niveaux": niveaux[:60]},
            {"selection_sha256": importer.LISTE_RETENUE, "niveaux": [*niveaux[:60], {"id": 0}]},
        ):
            chemin.write_text(json.dumps(mauvais))
            with self.subTest(n=len(mauvais["niveaux"])), self.assertRaises(modeles.ModeleError):
                modeles.lire_lune(chemin)


class Lbp1Lbp2(Banc):
    def test_lbp1_statut_4_et_rien_d_autre(self):
        source = self.source(
            "lbp1", "littlefart7", essai.littlefart("lbp1", lbp1GameProgressionStatus=2)
        )
        fait = modeles.construire_un("lbp1", source, self.sortie)
        self.assertEqual(fait["detail"], {"lbp1GameProgressionStatus": [2, 4]})
        modele = self.sortie / "BCES00141"
        a = profil_local.analyser_octets(
            (modele / "BCES00141_USER1/USRDIR/littlefart7").read_bytes()
        )
        attendu = profil_local.analyser_octets(
            essai.littlefart("lbp1", lbp1GameProgressionStatus=4)
        )
        self.assertEqual(a["profil"], attendu["profil"])
        self.assertEqual((modele / "BCES00141_USER1/PARAM.SFO").read_bytes(), b"SFO lbp1")
        manifeste = json.loads((modele / "manifeste.json").read_text())["fichiers"]
        self.assertEqual(
            sorted(manifeste),
            [
                "BCES00141_USER1/ICON0.PNG",
                "BCES00141_USER1/PARAM.SFO",
                "BCES00141_USER1/USRDIR/littlefart7",
            ],
        )
        for relatif, empreinte in manifeste.items():
            with self.subTest(relatif=relatif):
                octets = (modele / relatif).read_bytes()
                self.assertEqual(hashlib.sha256(octets).hexdigest(), empreinte)
                self.assertEqual(stat.S_IMODE((modele / relatif).stat().st_mode), 0o444)
        self.assertEqual(sorted(p.name for p in self.sortie.iterdir()), ["BCES00141"])

    def test_lbp2_ajoute_0x1fff_par_ou_sans_perdre_un_bit(self):
        source = self.source(
            "lbp2", "littlefart3", essai.littlefart("lbp2", lbp2GameProgressionFlags=0x4083)
        )
        fait = modeles.construire_un("lbp2", source, self.sortie)
        self.assertEqual(fait["detail"], {"lbp2GameProgressionFlags": [0x4083, 0x5FFF]})

    def test_jumeau_un_profil_qui_a_accepte_l_eula_du_serveur_est_refuse_sans_rien_ecrire(self):
        octets = essai.littlefart("lbp1", eulaAgreed="49f3" + "0" * 36)
        with self.assertRaisesRegex(modeles.ModeleError, "déjà été connecté"):
            modeles.construire_un("lbp1", self.source("lbp1", "littlefart2", octets), self.sortie)
        self.assertEqual(list(self.sortie.iterdir()), [])

    def test_jumeau_un_profil_qui_porte_un_npid_est_refuse_sans_rien_ecrire(self):
        rev = profil_local.Rev(*essai.REVISIONS["lbp2"], essai.DRAPEAUX)
        joueur = essai._defaut_struct(rev, "NetworkPlayerID")
        joueur["handle"]["data"] = b"essai-b".hex().ljust(32, "0")
        octets = essai.littlefart("lbp2", playerId=joueur)
        with self.assertRaisesRegex(modeles.ModeleError, "déjà été connecté"):
            modeles.construire_un("lbp2", self.source("lbp2", "littlefart5", octets), self.sortie)
        self.assertEqual(list(self.sortie.iterdir()), [])

    def test_jumeau_une_autre_revision_est_refusee(self):
        source = self.source("lbp1", "littlefart2", essai.littlefart("lbp2"))
        with self.assertRaisesRegex(modeles.ModeleError, "révision 0x3f8"):
            modeles.construire_un("lbp1", source, self.sortie)

    def test_jumeaux_deux_profils_locaux_un_lien_un_mauvais_dossier(self):
        octets = essai.littlefart("lbp1")
        source = self.source("lbp1", "littlefart2", octets)
        (source / "USRDIR" / "littlefart3").write_bytes(octets)
        with self.assertRaisesRegex(modeles.ModeleError, "2 fichiers littlefart"):
            modeles.construire_un("lbp1", source, self.sortie)
        os.unlink(source / "USRDIR" / "littlefart3")
        (source / "lien").symlink_to("/etc/hostname")
        with self.assertRaisesRegex(modeles.ModeleError, "lien"):
            modeles.construire_un("lbp1", source, self.sortie)
        with self.assertRaisesRegex(modeles.ModeleError, "BCES00850_USER1"):
            modeles.construire_un("lbp2", source, self.sortie)

    def test_un_modele_fige_ne_se_reecrit_pas(self):
        source = self.source("lbp1", "littlefart2", essai.littlefart("lbp1"))
        modeles.construire_un("lbp1", source, self.sortie)
        avant = (self.sortie / "BCES00141/manifeste.json").read_bytes()
        with self.assertRaisesRegex(modeles.ModeleError, "figé"):
            modeles.construire_un("lbp1", source, self.sortie)
        self.assertEqual((self.sortie / "BCES00141/manifeste.json").read_bytes(), avant)

    def test_le_nom_final_n_existe_qu_une_fois_le_modele_verifie(self):
        """Une coupure franche (sans exception à rattraper) ne laisse rien sous le nom final."""
        source = self.source("lbp1", "littlefart2", essai.littlefart("lbp1"))
        vrai = modeles.verifier_modele
        vus = []

        def observer(dossier):
            vus.append(((self.sortie / "BCES00141").exists(), dossier.name))
            vrai(dossier)

        with mock.patch.object(modeles, "verifier_modele", side_effect=observer):
            modeles.construire_un("lbp1", source, self.sortie)
        self.assertEqual(len(vus), 1)
        self.assertFalse(vus[0][0])
        self.assertTrue(vus[0][1].startswith(".BCES00141."))
        self.assertTrue((self.sortie / "BCES00141").is_dir())

    def test_un_echec_avant_la_fin_ne_laisse_ni_modele_ni_temporaire(self):
        source = self.source("lbp1", "littlefart2", essai.littlefart("lbp1"))
        with (
            mock.patch.object(modeles, "verifier_modele", side_effect=modeles.ModeleError("coupé")),
            self.assertRaisesRegex(modeles.ModeleError, "coupé"),
        ):
            modeles.construire_un("lbp1", source, self.sortie)
        self.assertEqual(list(self.sortie.iterdir()), [])


class Lbp3(Banc):
    def setUp(self):
        super().setUp()
        self.niveaux = [
            self.niveau(100 + i, 1000 - i, ["lbp1", "lbp2", "lbp3"][i % 3]) for i in range(4)
        ]
        self.aventure = self.niveau(200, 5000, aventure=True)
        self.incomplet = self.niveau(201, 4000, manque=True)
        essai.archive(self.archive, [*self.niveaux, self.aventure, self.incomplet])

    def construire(self, octets, ids):
        source = self.source("lbp3", "bigfart8", octets, {"USRDIR/littlefart19": b"local LBP3"})
        return modeles.construire_un("lbp3", source, self.sortie, self.archive, self.magasin, ids)

    def test_la_lune_porte_les_niveaux_dans_l_ordre_des_crateres(self):
        ids = [n["id"] for n in self.niveaux]
        fait = self.construire(essai.bigfart(), ids)
        self.assertEqual(fait["detail"]["emplacements"], 4)
        octets = (self.sortie / "BCES01663/BCES01663_USER1/USRDIR/bigfart8").read_bytes()
        f, _, _, slots = profil_lune.lire(octets)
        self.assertEqual(
            [s["root"]["sha1"] for s in slots], [n["racine"].hex() for n in self.niveaux]
        )
        self.assertEqual([s["id"] for s in slots], [[2, i] for i in range(4)])
        for i, s in enumerate(slots):
            with self.subTest(cratere=i):
                attendu = [
                    struct.unpack(">f", struct.pack(">f", x))[0]
                    for x in profil_lune.CRATERES_LBP3[i]
                ]
                self.assertEqual(s["location"], [*attendu, 0.0])
                self.assertEqual(s["planet_decorations"], {"guid": essai.GUID_PLANETE})
        for n in self.niveaux:
            self.assertIn(n["racine"], f["entrees"])
            self.assertIn(n["icone"], f["entrees"])
        self.assertEqual(len(f["entrees"]), 1 + 3 * 4)
        self.assertEqual(
            (self.sortie / "BCES01663/BCES01663_USER1/USRDIR/littlefart19").read_bytes(),
            b"local LBP3",
        )

    def test_jumeau_une_lune_deja_garnie_est_refusee(self):
        garnie = essai.bigfart(
            [profil_lune.slot_du_niveau(profil_lune.info_niveau(self.archive, 100), 0, None)]
        )
        with self.assertRaisesRegex(profil_lune.LuneError, "déjà 1 emplacements"):
            self.construire(garnie, [101])
        self.assertEqual(list(self.sortie.iterdir()), [])

    def test_jumeaux_une_aventure_et_un_fichier_manquant_sont_refuses(self):
        with self.assertRaisesRegex(profil_lune.LuneError, "aventure"):
            self.construire(essai.bigfart(), [100, 200])
        with self.assertRaisesRegex(profil_lune.LuneError, "1 fichiers absents"):
            modeles.construire_un(
                "lbp3",
                self.dossier / "sources/lbp3/BCES01663_USER1",
                self.sortie,
                self.archive,
                self.magasin,
                [201],
            )
        self.assertEqual(list(self.sortie.iterdir()), [])

    def test_jumeau_un_bigfart_d_une_autre_revision(self):
        autre = essai.bigfart()
        f = profil_lune.lire_far4(autre)
        r = profil_lune.lire_ressource(f["entrees"][f["root"]])
        r["head"] = 0x21803F8
        bpr = profil_lune.ecrire_ressource(r, r["donnees"], r["deps"])
        h = hashlib.sha1(bpr, usedforsecurity=False).digest()
        octets = profil_lune.ecrire_far4({**f, "root": h}, {h: bpr})
        with self.assertRaisesRegex(modeles.ModeleError, "révision 0x21803f8"):
            self.construire(octets, [100])


class Codecs(unittest.TestCase):
    """Les codecs portés du labo, sur des profils synthétiques. Sur les sept profils écrits par
    les jeux au labo menus, le même code redonne les mêmes octets (hors du dépôt)."""

    def test_un_profil_local_se_reecrit_octet_pour_octet(self):
        for jeu in ("lbp1", "lbp2"):
            with self.subTest(jeu=jeu):
                octets = essai.littlefart(jeu)
                self.assertEqual(
                    profil_local.reconstruire(profil_local.analyser_octets(octets)), octets
                )

    def test_jumeau_un_hashinate_non_nul_ne_se_reecrit_pas_a_l_identique(self):
        octets = bytearray(essai.littlefart("lbp1"))
        octets[len(octets) - 28] ^= 0xFF
        self.assertNotEqual(
            profil_local.reconstruire(profil_local.analyser_octets(bytes(octets))), bytes(octets)
        )

    def test_un_profil_abime_est_refuse(self):
        octets = bytearray(essai.littlefart("lbp2"))
        octets[20] ^= 0xFF
        with self.assertRaisesRegex(profil_local.ProfilError, "SHA-1"):
            profil_local.analyser_octets(bytes(octets))

    def test_une_lune_se_relit_et_se_reecrit(self):
        octets = essai.bigfart()
        f, r, p, slots = profil_lune.lire(octets)
        self.assertEqual((p, slots), (32, []))
        self.assertEqual(profil_lune.reecrire(f, r, p, [], dict(f["entrees"])), octets)

    def test_plus_de_niveaux_que_de_crateres_est_refuse(self):
        with self.assertRaisesRegex(profil_lune.LuneError, "83 niveaux pour 82"):
            profil_lune.poser(
                essai.bigfart(), Path("/nulle/part"), Path("/nulle/part"), list(range(83))
            )


class Reprise(Banc):
    """`construire` relancé après un passage coupé reprend où il s'est arrêté (relecture du
    7 décembre 2026: il refusait tout dès le premier modèle déjà là)."""

    def setUp(self):
        super().setUp()
        self.niveaux = [self.niveau(100 + i, 1000 - i) for i in range(3)]
        essai.archive(self.archive, self.niveaux)
        self.sources = {
            "lbp1": self.source("lbp1", "littlefart7", essai.littlefart("lbp1")),
            "lbp2": self.source("lbp2", "littlefart3", essai.littlefart("lbp2")),
            "lbp3": self.source("lbp3", "bigfart8", essai.bigfart()),
        }
        self.journal = commun.Journal(io.StringIO())

    def construire(self):
        modeles.construire(
            self.sortie,
            self.sources,
            self.archive,
            self.magasin,
            [n["id"] for n in self.niveaux],
            self.journal,
        )

    def test_apres_une_source_fausse_la_meme_commande_construit_ceux_qui_manquent(self):
        lbp2 = self.sources["lbp2"]
        (lbp2 / "USRDIR/littlefart4").write_bytes(essai.littlefart("lbp2"))
        with self.assertRaisesRegex(modeles.ModeleError, "2 fichiers littlefart"):
            self.construire()
        self.assertEqual(sorted(p.name for p in self.sortie.iterdir()), ["BCES00141"])
        avant = {
            p: (p.read_bytes(), p.stat().st_mtime_ns)
            for p in (self.sortie / "BCES00141").rglob("*")
            if p.is_file()
        }
        os.unlink(lbp2 / "USRDIR/littlefart4")
        self.construire()
        self.assertEqual(
            sorted(p.name for p in self.sortie.iterdir()), ["BCES00141", "BCES00850", "BCES01663"]
        )
        apres = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in avant}
        self.assertEqual(apres, avant, "le modèle déjà là n'est pas réécrit")
        etats = [ligne["etat"] for ligne in self.journal.lignes if ligne.get("etape") == "modele"]
        self.assertEqual(etats, ["construit", "deja-la-verifie", "construit", "construit"])
        for titre in ("BCES00141", "BCES00850", "BCES01663"):
            modeles.verifier_modele(self.sortie / titre)

    def test_chaque_dossier_cree_l_est_en_700_quel_que_soit_le_masque(self):
        """Au labo final, sous un masque 002, les dossiers des modèles étaient en 775 sous un
        `modeles/` en 700."""
        self.sortie = self.dossier / "plus/loin/modeles"
        ancien = os.umask(0o002)
        try:
            self.construire()
        finally:
            os.umask(ancien)
        dossiers = [self.dossier / "plus", self.dossier / "plus/loin", self.sortie]
        dossiers += [c for c in self.sortie.rglob("*") if c.is_dir()]
        self.assertIn(self.sortie / "BCES00850/BCES00850_USER1/USRDIR", dossiers)
        self.assertEqual(
            {
                str(c): oct(stat.S_IMODE(c.stat().st_mode))
                for c in dossiers
                if c.stat().st_mode & 0o077
            },
            {},
        )

    def test_jumeaux_un_modele_deja_la_abime_ou_un_lien_arrete_tout(self):
        modeles.construire_un("lbp1", self.sources["lbp1"], self.sortie)
        sfo = self.sortie / "BCES00141/BCES00141_USER1/PARAM.SFO"
        os.chmod(sfo, 0o644)
        sfo.write_bytes(b"autre")
        with self.assertRaisesRegex(modeles.ModeleError, "empreinte"):
            self.construire()
        self.assertEqual(sorted(p.name for p in self.sortie.iterdir()), ["BCES00141"])
        sfo.write_bytes(b"SFO lbp1")
        modeles.verifier_modele(self.sortie / "BCES00141")
        # Un fichier du manifeste remplacé par un lien vers les mêmes octets ailleurs: son
        # empreinte est la bonne, seul le refus des liens le voit.
        ailleurs = self.dossier / "ailleurs.sfo"
        ailleurs.write_bytes(b"SFO lbp1")
        sfo.unlink()
        sfo.symlink_to(ailleurs)
        with self.assertRaisesRegex(modeles.ModeleError, "tient un lien"):
            self.construire()
        self.assertEqual(sorted(p.name for p in self.sortie.iterdir()), ["BCES00141"])


class Verification(Banc):
    def test_un_fichier_change_ou_ajoute_apres_coup_est_vu(self):
        source = self.source("lbp2", "littlefart2", essai.littlefart("lbp2"))
        modeles.construire_un("lbp2", source, self.sortie)
        modele = self.sortie / "BCES00850"
        modeles.verifier_modele(modele)
        sfo = modele / "BCES00850_USER1/PARAM.SFO"
        os.chmod(sfo, 0o644)
        sfo.write_bytes(b"autre")
        with self.assertRaisesRegex(modeles.ModeleError, "empreinte"):
            modeles.verifier_modele(modele)
        sfo.write_bytes(b"SFO lbp2")
        (modele / "BCES00850_USER1/USRDIR/intrus").write_bytes(b"x")
        with self.assertRaisesRegex(modeles.ModeleError, "diffèrent"):
            modeles.verifier_modele(modele)


if __name__ == "__main__":
    unittest.main()
