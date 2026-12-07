"""La préparation des services LittleBigPlanet: chaque produit, chaque refus, et leurs jumeaux.

Sur des pièces minuscules faites ici: une archive de RPCN à cinq fichiers, un correctif qui a la
forme de celui du labo, un magasin de trois ressources. Leurs empreintes remplacent celles de la
release et du labo, que ces essais ne peuvent pas fournir; un essai lance le vrai module par
`python3 -m` pour voir l'empreinte de la release refuser une autre archive. Rien n'est lu dans
le labo ni écrit sous ~/.local/state/nel3ab, ~/.config/nel3ab ou ~/.local/share/nel3ab.

Ce que ces essais ne prouvent pas: que la vraie archive, le vrai correctif et le vrai magasin
passent (lancé à la main le 7 décembre 2026 sur le correctif du labo, voir le rapport du
chantier), ni que Refresh, RPCN et PostgreSQL lisent ce qui est écrit.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from moteurs.rpcs3.lbp import essai_docker as essai
from moteurs.rpcs3.lbp import preparer, services
from moteurs.rpcs3.lbp.essai_docker import FauxDocker
from moteurs.rpcs3.lbp.services import RefusError

DEPOT = Path(__file__).resolve().parents[3]
URL_LABO = f"http://{preparer.ADRESSE_LABO}:10061/lbp"
CORRECTIF = f"""Version: 1.2
PPU-545c1abbf1c562d60fca7435401f020beab76b53:
  Serveur labo:
    Notes: |-
      Lab Refresh server at {URL_LABO}
    Patch:
      - [cutf8, 0x00767cf8, "{URL_LABO}"]
      - [cutf8, 0x00767c40, "{URL_LABO}"]
      - [cutf8, 0x0079fbc0, "CustomServerDigest"]
  Patchwork Combined Patch:
    Patch:
      - [be32, 0x003ab70c, "0x5720063e"]
""".encode()
#: La version qui planta LBP3 au labo: deux lignes de plus, dans le code de l'exécutable.
CORRECTIF_QUI_PLANTE = CORRECTIF.replace(
    b'      - [cutf8, 0x0079fbc0, "CustomServerDigest"]\n',
    b'      - [cutf8, 0x0079fbc0, "CustomServerDigest"]\n'
    + f'      - [cutf8, 0x00d8429c, "{URL_LABO}"]\n'.encode(),
)
CONFIG = b"PPU-545c1abbf1c562d60fca7435401f020beab76b53:\n  Serveur labo:\n    Enabled: true\n"
RPCN = {
    "rpcn": b"faux binaire de rpcn\n",
    "rpcn.cfg": b"CreateMissing=true\nEmailUrl=\nSignTickets=false\n",
    "servers.cfg": b"servers\n",
    "scoreboards.cfg": b"scoreboards\n",
    "server_redirs.cfg": b"redirs\n",
}
RESSOURCES = [b"niveau A, LVLb", b"plan B, PLNb", b"texture C, TEX "]
#: Le texte d'accueil que la préparation de D81 a écrit en production le 7 décembre 2026.
ANCIENNE_LICENCE = (
    "Serveur LittleBigPlanet de nel3ab, local et hors ligne. "
    "Niveaux de l'archive dry23 (fevrier 2023), sans publication."
)


def sha256(octets: bytes) -> str:
    return hashlib.sha256(octets).hexdigest()


def sha1(octets: bytes) -> str:
    return hashlib.sha1(octets, usedforsecurity=False).hexdigest()


def archive(chemin: Path, fichiers: dict[str, bytes], lien: str | None = None) -> Path:
    with tarfile.open(chemin, "w:gz") as tar:
        dossier = tarfile.TarInfo("./")
        dossier.type = tarfile.DIRTYPE
        tar.addfile(dossier)
        for nom, contenu in fichiers.items():
            info = tarfile.TarInfo(f"./{nom}")
            info.size = len(contenu)
            info.mode = 0o755 if nom == "rpcn" else 0o644
            tar.addfile(info, io.BytesIO(contenu))
        if lien is not None:
            info = tarfile.TarInfo(f"./{lien}")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            tar.addfile(info)
    return chemin


def magasin(racine: Path, ressources: list[bytes]) -> tuple[Path, Path]:
    source = racine / "ressources"
    lignes = []
    for contenu in ressources:
        nom = sha1(contenu)
        chemin = source.joinpath(*preparer.chemin_dans_le_magasin(nom))
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_bytes(contenu)
        lignes.append(json.dumps({"sha1": nom, "taille": len(contenu), "type": "LEVEL"}))
    index = racine / "ressources.jsonl"
    index.write_text("\n".join(lignes) + "\n", encoding="utf-8")
    return source, index


def contenus(racine: Path) -> dict[str, tuple[bytes, int]]:
    """Chaque fichier sous `racine`, son contenu et son mode."""
    return {
        str(chemin.relative_to(racine)): (chemin.read_bytes(), stat.S_IMODE(chemin.stat().st_mode))
        for chemin in sorted(racine.rglob("*"))
        if chemin.is_file() and not chemin.is_symlink()
    }


def modes(racine: Path) -> dict[str, int]:
    return {
        str(chemin.relative_to(racine)): stat.S_IMODE(chemin.lstat().st_mode)
        for chemin in sorted(racine.rglob("*"))
    }


class Essai(unittest.TestCase):
    def setUp(self):
        self.dossier = Path(tempfile.mkdtemp(prefix="lbp-preparer-"))
        self.addCleanup(self.nettoyer)
        self.r = services.racines(self.dossier / "maison")
        self.archive = archive(self.dossier / "rpcn-linux.tar.gz", RPCN)
        self.correctif = self.dossier / "imported_patch.yml"
        self.correctif.write_bytes(CORRECTIF)
        self.config = self.dossier / "patch_config-actif.yml"
        self.config.write_bytes(CONFIG)
        self.source, self.index = magasin(self.dossier, RESSOURCES)
        self.empreintes = {
            "archive": sha256(self.archive.read_bytes()),
            "fichiers": {nom: sha256(contenu) for nom, contenu in RPCN.items()},
            "correctif": sha256(CORRECTIF),
            "config": sha256(CONFIG),
        }
        self.docker = FauxDocker({**essai.etat_neuf(), "images": list(services.IMAGES.values())})
        sortie = mock.patch("sys.stdout", new_callable=io.StringIO)
        self.sortie = sortie.start()
        self.addCleanup(sortie.stop)

    def nettoyer(self):
        for courant, dossiers, _fichiers in os.walk(self.dossier):
            for nom in dossiers:
                os.chmod(Path(courant) / nom, 0o700, follow_symlinks=False)
        shutil.rmtree(self.dossier, ignore_errors=True)

    def entrees(self, **changes) -> preparer.Entrees:
        sources = {
            "archive_rpcn": self.archive,
            "correctif_labo": self.correctif,
            "config_correctif": self.config,
            "magasin": self.source,
            "index": self.index,
            **changes,
        }
        return preparer.Entrees(**sources, empreintes=self.empreintes)

    def preparer(self, relire: bool = False, **changes) -> None:
        preparer.preparer(self.r, self.entrees(**changes), self.docker, "1000:1000", relire)


class Preparation(Essai):
    def test_une_preparation_ecrit_ce_que_le_depart_lit_avec_les_modes_de_la_spec(self):
        self.preparer()
        with mock.patch.dict(services.RPCN_FICHIERS, {"rpcn": sha256(RPCN["rpcn"])}):
            services.verifier_preparation(self.r)
        self.assertEqual(
            services.ecarts_refresh(self.r.etat / "refresh" / "refreshGameServer.json"), []
        )
        lus = modes(self.dossier / "maison")
        dossiers = {c: m for c, m in lus.items() if (self.dossier / "maison" / c).is_dir()}
        lbp = {c: m for c, m in dossiers.items() if "/lbp" in c}
        self.assertEqual(set(lbp.values()), {0o700}, lbp)
        for relatif, mode in (
            (".config/nel3ab/lbp/postgres-mot-de-passe", 0o600),
            (".config/nel3ab/lbp/lbp.json", 0o600),
            (".config/nel3ab/lbp/outils.json", 0o600),
            (".local/state/nel3ab/lbp/refresh/db.json", 0o600),
            (".local/state/nel3ab/lbp/refresh/refreshGameServer.json", 0o600),
            (".local/state/nel3ab/lbp/rpcn/rpcn.cfg", 0o600),
            (".local/state/nel3ab/lbp/rpcn/key.pem", 0o600),
            (".local/share/nel3ab/lbp/rpcn/rpcn", 0o500),
            (".local/share/nel3ab/lbp/rpcn/empreintes.json", 0o400),
            (".local/share/nel3ab/lbp/correctif/imported_patch.yml", 0o400),
            (".local/share/nel3ab/lbp/correctif/patch_config.yml", 0o400),
        ):
            with self.subTest(fichier=relatif):
                self.assertEqual(lus[relatif], mode)
        ressources = [
            c for c in lus if c.startswith(".local/state/nel3ab/lbp/niveaux/") and c.count("/") == 8
        ]
        self.assertEqual(len(ressources), 3)
        self.assertEqual({lus[c] for c in ressources}, {0o400})

    def test_les_secrets_sont_tires_au_hasard_et_jamais_sur_une_ligne_de_commande(self):
        self.preparer()
        mot_de_passe = (self.r.config / services.MOT_DE_PASSE_POSTGRES).read_text()
        self.assertRegex(mot_de_passe, r"^[0-9a-f]{64}$")
        chaine = json.loads((self.r.etat / "refresh/db.json").read_text())["ConnectionString"]
        self.assertEqual(
            chaine,
            f"Database=refresh;Username=refresh;Password={mot_de_passe};Host=10.213.63.10;Port=5432",
        )
        self.assertEqual(len(self.docker.appels), 5)
        for argv in self.docker.appels:
            self.assertFalse(any(mot_de_passe in mot for mot in argv))
        self.assertNotIn(mot_de_passe, self.sortie.getvalue())
        # Le jumeau: une autre préparation tire d'autres secrets.
        autre = services.racines(self.dossier / "autre")
        preparer.preparer(autre, self.entrees(), self.docker, "1000:1000")
        self.assertNotEqual(
            (autre.config / services.MOT_DE_PASSE_POSTGRES).read_text(), mot_de_passe
        )

    def test_chaque_dossier_cree_l_est_en_700_quel_que_soit_le_masque(self):
        """Au labo final du 7 décembre 2026, sous un masque 002, les parents créés étaient en
        775 (`.config`, `.config/nel3ab`, `.local/share`...). Le jumeau: un dossier qui
        existait avant n'est pas touché."""
        (self.dossier / "maison").mkdir()
        (self.dossier / "maison").chmod(0o755)
        ancien = os.umask(0o002)
        try:
            self.preparer()
        finally:
            os.umask(ancien)
        crees = {
            str(c.relative_to(self.dossier / "maison")): stat.S_IMODE(c.lstat().st_mode)
            for c in (self.dossier / "maison").rglob("*")
            if c.is_dir() and not c.is_symlink()
        }
        self.assertIn(".config", crees)
        self.assertIn(".local/share/nel3ab", crees)
        self.assertEqual({c: m for c, m in crees.items() if m != 0o700}, {})
        self.assertEqual(stat.S_IMODE((self.dossier / "maison").stat().st_mode), 0o755)

    def test_lbp_json_suit_la_spec_3_2(self):
        self.preparer()
        lu = json.loads((self.r.config / "lbp.json").read_text())
        figes = self.r.figes / "correctif"
        self.assertEqual(
            lu,
            {
                "reseau": "nel3ab-lbp-jeu",
                "porteur": services.IMAGES["busybox"],
                "rpcn": "10.213.62.12",
                "correctif": {
                    "imported_patch.yml": sha256((figes / "imported_patch.yml").read_bytes()),
                    "patch_config.yml": sha256(CONFIG),
                },
                "dossier_correctif": str(figes),
                "modeles": str(self.r.figes / "modeles"),
                "comptes": str(self.r.config / "comptes"),
            },
        )
        for cle in ("dossier_correctif", "modeles", "comptes"):
            self.assertTrue(Path(lu[cle]).is_absolute() and Path(lu[cle]).is_dir(), cle)
        self.assertRegex(lu["porteur"], r"^busybox@sha256:[0-9a-f]{64}$")

    def test_outils_json_nomme_l_arbre_donne_et_ne_se_reecrit_jamais(self):
        """Ses commandes partent de l'arbre de la préparation (`depot`): le relais y monte
        `moteurs/`, l'import y lance les services. Un fichier changé par un autre est dit."""
        depot = self.dossier / "arbre"
        preparer.preparer(self.r, self.entrees(), self.docker, "1000:1000", depot=depot)
        chemin = self.r.config / preparer.OUTILS
        lu = json.loads(chemin.read_text())
        self.assertIn(f"{depot / 'moteurs'}:/depot/moteurs:ro", lu["relais"])
        self.assertEqual(lu["relais"][lu["relais"].index("--user") + 1], "1000:1000")
        for cle, action in preparer.COMMANDES_IMPORT.items():
            self.assertEqual(lu["import"][cle][:2], ["/usr/bin/env", f"--chdir={depot}"])
            self.assertEqual(lu["import"][cle][-1], action)
        self.assertEqual(
            lu["comptes"], json.loads((self.r.config / "lbp.json").read_text())["comptes"]
        )
        self.assertEqual(
            lu["personnes"], str(self.dossier / "maison/.local/state/nel3ab/people.json")
        )
        # Le jumeau: un autre arbre, le fichier présent est refusé, jamais réécrit.
        avant = chemin.read_bytes()
        with self.assertRaisesRegex(RefusError, "outils.json existe avec un autre contenu"):
            preparer.preparer(self.r, self.entrees(), self.docker, "1000:1000", depot=self.dossier)
        self.assertEqual(chemin.read_bytes(), avant)

    def test_un_fichier_d_une_autre_version_nomme_ses_cles_differentes_et_le_remede(self):
        """Labo final bis du 7 décembre 2026: un outils.json d'une version précédente
        bloquait la mise à jour sans dire quoi changeait ni que faire. Le refus nomme les
        clés de premier niveau qui diffèrent, jamais une valeur, et dit le remède: retirer
        le fichier, puis relancer preparer. Le jumeau: aucune clé égale n'est nommée."""
        depot = self.dossier / "arbre"
        preparer.preparer(self.r, self.entrees(), self.docker, "1000:1000", depot=depot)
        lu = json.loads((self.r.config / preparer.OUTILS).read_text())
        with self.assertRaises(RefusError) as refus:
            preparer.preparer(self.r, self.entrees(), self.docker, "1000:1000", depot=self.dossier)
        message = str(refus.exception)
        self.assertIn("clés qui diffèrent: import, redemarrer_refresh, relais", message)
        self.assertIn("retirer ce fichier, puis relancer preparer", message)
        apres = message.split(" existe ", 1)[1]
        for egale in ("comptes", "personnes", "refresh_cli", "tailscaled"):
            self.assertNotIn(egale, apres)
        self.assertNotIn(str(depot), message)
        self.assertNotIn(lu["relais"][-1], apres)

    def test_le_refus_nomme_les_cles_jamais_les_valeurs(self):
        """Une clé changée, une clé en moins, une clé de plus: nommées toutes trois, aucune
        de leurs valeurs; la clé égale ne l'est pas. Un nom hors forme n'est pas recopié."""
        chemin = self.dossier / "essai.json"
        chemin.write_text(
            json.dumps(
                {"egale": "pareil", "changee": "valeur-lue", "en_trop": "x", "\nnom bizarre": 1}
            )
        )
        with self.assertRaises(RefusError) as refus:
            preparer.poser_configuration(
                chemin, {"egale": "pareil", "changee": "valeur-voulue", "manquante": "y"}
            )
        message = str(refus.exception)
        self.assertIn(
            "clés qui diffèrent: changee, en_trop, manquante, (une clé hors forme)", message
        )
        for absent in ("egale", "pareil", "valeur-lue", "valeur-voulue", "bizarre"):
            self.assertNotIn(absent, message)
        chemin.write_text("[1, 2]")
        with self.assertRaisesRegex(RefusError, "pas un objet JSON"):
            preparer.poser_configuration(chemin, {"egale": "pareil"})

    def test_le_certificat_de_rpcn_naît_sans_reseau(self):
        self.preparer()
        (argv,) = self.docker.lances()
        self.assertEqual(argv[-2:], [services.IMAGES["python"], "--cert-gen"])
        for option in (
            "--network=none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pull=never",
        ):
            self.assertIn(option, argv)

    def test_aucun_acces_d_administration_n_est_ecrit(self):
        """Une seule identité privilégiée, `nel3ab-import`, le temps de l'import: aucun
        fichier de la configuration ne porte un autre accès à Refresh. Le 7 décembre 2026,
        la préparation écrivait `administration.json`, que rien ne lisait."""
        self.preparer()
        self.assertEqual(
            sorted(p.name for p in self.r.config.iterdir()),
            ["comptes", "lbp.json", "outils.json", services.MOT_DE_PASSE_POSTGRES],
        )
        for chemin in (self.dossier / "maison").rglob("*.json"):
            with self.subTest(fichier=chemin.name):
                self.assertNotRegex(chemin.read_text(), "(?i)admin")

    def test_rejouer_ne_change_rien_et_ne_refait_aucun_secret(self):
        self.preparer()
        avant = {c: p.read_bytes() for c, p in self.fichiers().items()}
        self.preparer()
        self.assertEqual({c: p.read_bytes() for c, p in self.fichiers().items()}, avant)
        self.assertEqual(len(self.docker.lances()), 1, "le certificat n'est fait qu'une fois")
        self.assertIn('"magasin": "déjà là"', self.sortie.getvalue())

    def fichiers(self) -> dict[str, Path]:
        racine = self.dossier / "maison"
        return {str(p.relative_to(racine)): p for p in racine.rglob("*") if p.is_file()}

    def test_un_secret_deja_la_est_garde(self):
        self.r.config.mkdir(parents=True, mode=0o700)
        self.r.config.chmod(0o700)
        secret = self.r.config / services.MOT_DE_PASSE_POSTGRES
        secret.write_text("f" * 64)
        secret.chmod(0o600)
        self.preparer()
        self.assertEqual(secret.read_text(), "f" * 64)
        self.assertIn("Password=" + "f" * 64 + ";", (self.r.etat / "refresh/db.json").read_text())

    def test_un_secret_lisible_par_d_autres_est_refuse(self):
        self.r.config.mkdir(parents=True, mode=0o700)
        self.r.config.chmod(0o700)
        secret = self.r.config / services.MOT_DE_PASSE_POSTGRES
        secret.write_text("f" * 64)
        secret.chmod(0o644)
        with self.assertRaisesRegex(RefusError, "n'est pas en 600"):
            self.preparer()

    def test_un_dossier_deja_la_dans_un_autre_mode_est_refuse(self):
        self.r.config.mkdir(parents=True)
        self.r.config.chmod(0o755)
        with self.assertRaisesRegex(RefusError, "est en 755, attendu 700"):
            self.preparer()
        self.assertEqual(list(self.r.config.iterdir()), [])

    def test_une_image_absente_refuse_avant_toute_ecriture(self):
        self.docker.etat["images"].remove(services.IMAGES["postgres"])
        with self.assertRaisesRegex(RefusError, f"docker pull {services.IMAGES['postgres']}"):
            self.preparer()
        self.assertFalse((self.dossier / "maison").exists())

    def test_notre_refresh_absent_dit_la_commande_qui_le_construit(self):
        """ADR D84: aucun registre ne sert notre image, `docker pull` ne la donnerait pas."""
        self.docker.etat["images"].remove(services.IMAGES["refresh"])
        with self.assertRaises(RefusError) as refus:
            self.preparer()
        self.assertIn(services.CONSTRUIRE_REFRESH, str(refus.exception))
        self.assertNotIn("docker pull", str(refus.exception))
        self.assertFalse((self.dossier / "maison").exists())

    def test_un_reglage_de_refresh_change_a_la_main_est_refuse(self):
        self.preparer()
        chemin = self.r.etat / "refresh" / "refreshGameServer.json"
        reglages = json.loads(chemin.read_text())
        chemin.write_text(json.dumps({**reglages, "EnableDiveIn": True, "Ajout": 1}))
        with self.assertRaisesRegex(RefusError, "EnableDiveIn"):
            self.preparer()
        # Le jumeau: une clé que Refresh ajoute de lui-même ne gêne pas.
        chemin.write_text(json.dumps({**reglages, "MaintenanceMode": False}))
        self.preparer()

    def test_le_texte_d_accueil_dit_la_licence_et_l_adresse_du_code(self):
        """ADR D84, décision du propriétaire du 7 décembre 2026: LBP2 montre `LicenseText` en tête
        de son EULA; sa dernière ligne dit que ce Refresh est modifié et où est son code."""
        self.preparer()
        chemin = self.r.etat / "refresh" / "refreshGameServer.json"
        texte = json.loads(chemin.read_text(encoding="utf-8"))["LicenseText"]
        self.assertEqual(
            texte.splitlines(),
            [
                ANCIENNE_LICENCE,
                "Ce serveur est une version modifiee de Refresh (licence AGPL-3.0), dont le code "
                "est sur https://github.com/Souhib/nel3ab-retro",
            ],
        )
        self.assertTrue(texte.isascii())

    def test_jumeau_le_texte_d_accueil_d_avant_est_refuse_puis_reecrit_une_fois_retire(self):
        """La production a le fichier que D81 a écrit, sans la ligne. La préparation refuse en
        nommant la clé et ne le touche pas, avant `outils.json`; retirés tous deux, elle les
        réécrit, et le reste est « déjà là », octet pour octet (étape de mise en service de D84)."""
        with mock.patch.object(preparer, "LICENCE", ANCIENNE_LICENCE):
            self.preparer()
        chemin = self.r.etat / "refresh" / "refreshGameServer.json"
        outils = self.r.config / preparer.OUTILS
        avant = contenus(self.dossier / "maison")
        with self.assertRaisesRegex(RefusError, "d'autres valeurs pour LicenseText$"):
            self.preparer()
        self.assertEqual(contenus(self.dossier / "maison"), avant)
        chemin.unlink()
        outils.unlink()
        self.preparer()
        apres = contenus(self.dossier / "maison")
        relatifs = {str(p.relative_to(self.dossier / "maison")) for p in (chemin, outils)}
        self.assertEqual(
            {c: v for c, v in apres.items() if c not in relatifs},
            {c: v for c, v in avant.items() if c not in relatifs},
        )
        reglages = json.loads(chemin.read_text(encoding="utf-8"))
        self.assertEqual(reglages["LicenseText"], preparer.LICENCE)
        self.assertIn(preparer.DEPOT_PUBLIC, reglages["LicenseText"])
        self.assertEqual(stat.S_IMODE(chemin.stat().st_mode), 0o600)


class Correctif(Essai):
    def test_seule_l_adresse_de_refresh_change(self):
        production = preparer.correctif_de_production(CORRECTIF)
        self.assertEqual(production, CORRECTIF.replace(b"10.213.61.11", b"10.213.62.11"))
        self.assertEqual(production.count(b"10.213.62.11"), 3)
        self.assertNotIn(b"10.213.61.", production)
        self.assertEqual(len(production), len(CORRECTIF))

    def test_toute_autre_difference_est_nommee(self):
        production = preparer.correctif_de_production(CORRECTIF)
        cas = {
            "changée autrement": production.replace(b"CustomServerDigest", b"AutreDigest"),
            "l'adresse du labo est restée": production.replace(b"10.213.62.11", b"10.213.61.11", 1),
            "lignes au lieu de": production + b"- [be32, 0x0, 0x0]\n",
        }
        for motif, autre in cas.items():
            with self.subTest(motif=motif):
                ecarts = preparer.ecarts_correctif(CORRECTIF, autre, services.ADRESSE_REFRESH)
                self.assertEqual(len(ecarts), 1, ecarts)
                self.assertIn(motif, ecarts[0])
        self.assertEqual(
            preparer.ecarts_correctif(CORRECTIF, production, services.ADRESSE_REFRESH), []
        )
        with self.assertRaisesRegex(RefusError, "aucune adresse remplacée"):
            preparer.correctif_de_production(b"Version: 1.2\n")

    def test_le_correctif_qui_plante_lbp3_est_refuse_avant_toute_ecriture(self):
        self.correctif.write_bytes(CORRECTIF_QUI_PLANTE)
        with self.assertRaisesRegex(
            RefusError, "le correctif du labo n'a pas l'empreinte attendue"
        ):
            self.preparer()
        self.assertFalse((self.dossier / "maison").exists())

    def test_un_correctif_de_production_retouche_est_refuse(self):
        self.preparer()
        installe = self.r.figes / "correctif" / "imported_patch.yml"
        installe.chmod(0o600)
        installe.write_bytes(installe.read_bytes().replace(b"0x5720063e", b"0x60000000"))
        installe.chmod(0o400)
        with self.assertRaisesRegex(RefusError, "ne vient pas du labo: ligne 12"):
            self.preparer()


class ArchiveRpcn(Essai):
    def refuse(self, motif: str) -> None:
        with self.assertRaisesRegex(RefusError, motif):
            self.preparer()
        self.assertFalse((self.dossier / "maison").exists())

    def test_une_autre_archive_est_refusee(self):
        archive(self.archive, {**RPCN, "rpcn": b"autre\n"})
        self.refuse("l'archive de RPCN n'a pas l'empreinte attendue")

    def test_un_fichier_de_trop_est_refuse(self):
        archive(self.archive, {**RPCN, "en-trop": b"x"})
        self.empreintes["archive"] = sha256(self.archive.read_bytes())
        self.refuse("'./en-trop', inattendu")

    def test_un_lien_dans_l_archive_est_refuse(self):
        archive(self.archive, RPCN, lien="lien")
        self.empreintes["archive"] = sha256(self.archive.read_bytes())
        self.refuse("'./lien', inattendu")

    def test_un_fichier_a_une_autre_empreinte_est_refuse(self):
        self.empreintes["fichiers"] = {
            **self.empreintes["fichiers"],
            "servers.cfg": sha256(b"autre"),
        }
        self.refuse("servers.cfg de l'archive de RPCN n'a pas l'empreinte attendue")


class Magasin(Essai):
    def niveaux(self) -> Path:
        return self.r.etat / preparer.MAGASIN

    def refuse_sans_magasin(self, motif: str) -> None:
        with self.assertRaisesRegex(RefusError, motif):
            self.preparer()
        self.assertFalse(os.path.lexists(self.niveaux()))
        self.assertFalse(os.path.lexists(self.r.etat / "niveaux.partiel"))

    def source_de(self, contenu: bytes) -> Path:
        return self.source.joinpath(*preparer.chemin_dans_le_magasin(sha1(contenu)))

    def test_chaque_ressource_est_a_la_place_que_refresh_lit(self):
        self.preparer()
        for contenu in RESSOURCES:
            nom = sha1(contenu)
            self.assertEqual(
                (self.niveaux() / f"dry23r{nom[0]}" / nom[:2] / nom[2:4] / nom).read_bytes(),
                contenu,
            )

    def test_un_fichier_abime_a_la_meme_taille_est_refuse_et_rien_ne_reste(self):
        chemin = self.source_de(RESSOURCES[1])
        chemin.write_bytes(b"X" * len(RESSOURCES[1]))
        self.refuse_sans_magasin("SHA-1")

    def test_un_fichier_en_trop_dans_la_source_est_refuse(self):
        en_trop = self.source / "dry23r0" / "00" / "00" / ("0" * 40)
        en_trop.parent.mkdir(parents=True)
        en_trop.write_bytes(b"pas dans l'index")
        self.refuse_sans_magasin("en trop: dry23r0/00/00/0000")

    def test_un_fichier_de_l_index_absent_de_la_source_est_refuse(self):
        self.source_de(RESSOURCES[0]).unlink()
        self.refuse_sans_magasin("absent: dry23r")

    def test_un_lien_dans_la_source_est_refuse(self):
        chemin = self.source_de(RESSOURCES[2])
        chemin.unlink()
        chemin.symlink_to(self.correctif)
        self.refuse_sans_magasin("lien dans le magasin")

    def test_le_magasin_installe_est_relu_au_passage_suivant(self):
        self.preparer()
        installe = self.niveaux().joinpath(*preparer.chemin_dans_le_magasin(sha1(RESSOURCES[0])))
        installe.chmod(0o600)
        installe.write_bytes(b"Y" * len(RESSOURCES[0]))
        # Sans relecture, la taille et le nom suffisent: le passage suivant ne voit rien.
        self.preparer()
        with self.assertRaisesRegex(RefusError, "a le SHA-1"):
            self.preparer(relire=True)
        installe.unlink()
        with self.assertRaisesRegex(RefusError, "le magasin installé ne suit pas l'index: absent"):
            self.preparer()

    def test_la_place_se_compte_en_blocs(self):
        self.assertEqual(
            preparer.place_necessaire({"a" * 40: 1, "b" * 40: 4097, "c" * 40: 0}, 4096), 12288
        )

    def test_un_index_avec_un_doublon_est_refuse(self):
        lignes = self.index.read_text().splitlines()
        self.index.write_text("\n".join([*lignes, lignes[0]]) + "\n")
        with self.assertRaisesRegex(RefusError, "en double"):
            self.preparer()


class Principal(Essai):
    def test_en_processus_deux_fois(self):
        arguments = [
            "--rpcn",
            str(self.archive),
            "--correctif-labo",
            str(self.correctif),
            "--config-correctif",
            str(self.config),
            "--magasin",
            str(self.source),
            "--index",
            str(self.index),
        ]
        with (
            mock.patch.object(services, "RPCN_ARCHIVE_SHA256", self.empreintes["archive"]),
            mock.patch.dict(services.RPCN_FICHIERS, self.empreintes["fichiers"]),
            mock.patch.object(preparer, "CORRECTIF_LABO_SHA256", self.empreintes["correctif"]),
            mock.patch.object(preparer, "CONFIG_CORRECTIF_SHA256", self.empreintes["config"]),
        ):
            for _fois in range(2):
                self.assertEqual(
                    preparer.principal(arguments, self.dossier / "maison", self.docker), 0
                )
            self.assertEqual(
                preparer.principal(
                    [*arguments, "--relire-magasin"], self.dossier / "maison", self.docker
                ),
                0,
            )

    def test_le_vrai_module_refuse_une_archive_qui_n_est_pas_la_release(self):
        environnement = essai.ecrire_programmes(self.dossier / "faux", self.docker.etat)
        fini = subprocess.run(  # noqa: S603 -- l'interpréteur système et le module du dépôt
            [
                "/usr/bin/python3",
                "-B",
                "-m",
                "moteurs.rpcs3.lbp.preparer",
                "--rpcn",
                str(self.archive),
                "--correctif-labo",
                str(self.correctif),
                "--config-correctif",
                str(self.config),
                "--magasin",
                str(self.source),
                "--index",
                str(self.index),
            ],
            cwd=DEPOT,
            env={**environnement, "HOME": str(self.dossier / "maison")},
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(fini.returncode, preparer.REFUS, fini.stdout + fini.stderr)
        self.assertIn("l'archive de RPCN n'a pas l'empreinte attendue", fini.stderr)
        self.assertFalse((self.dossier / "maison").exists())
        self.assertEqual(essai.lire_etat(environnement)["appels"], [])


if __name__ == "__main__":
    unittest.main()
