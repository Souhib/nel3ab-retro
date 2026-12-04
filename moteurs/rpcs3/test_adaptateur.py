"""Le module RPCS3 de la salle PS3, sans émulateur ni carte: la série de conformité.

C3, C4, C6 et C7 pour RPCS3 (moteurs/socle/conformite.py), le mode de shaders
imposé, le firmware monté en lecture seule, le partage d'un titre entre ses
salles, les manettes nommées par le jeton de la salle. Ce que ces essais ne
prouvent pas: qu'une vraie salle démarre, ni que RPCS3 0.0.44 accepte ce qu'on
lui monte. Le banc doré fige les commandes Docker (docker/dore/ps3-*.json); une
partie réelle reste l'essai du propriétaire.
"""

import contextlib
import fcntl
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from moteurs.rpcs3 import adaptateur, essai
from moteurs.socle import consoles, emplacement, fiche, salle
from moteurs.socle import essai as commun
from moteurs.socle.lancement import DEPOT, EngineLaunch

FICHE = fiche.lire(DEPOT / "moteurs/rpcs3/moteur.json")
PS3 = consoles.externe("ps3")
NARUTO = essai.NARUTO
VARIABLE = "NEL3AB_PS3_CONFIG"
#: Le dossier de RPCS3 dans un emplacement: HOME=/run-data/home (runtime.sh).
RPCS3 = Path("home/.config/rpcs3")
#: Le dossier que les salles d'un titre partagent, à côté de ses emplacements.
PARTAGE = "partage-rpcs3"
#: Les chemins du conteneur où RPCS3 a écrit au labo le 2 décembre 2026: les
#: 4,7 Go de l'installation de Naruto (« VFS: Mounted path "/dev_hdd0" to
#: "/run-data/home/.config/rpcs3/dev_hdd0/" »), sa compilation (« SYS: Cache:
#: /run-data/home/.cache/rpcs3/cache/BLES01951/ppu-...-EBOOT.BIN/ ») et le cache
#: de Mesa (HOME=/run-data/home et XDG_CACHE_HOME=$HOME/.cache, runtime.sh).
JEU = "/run-data/home/.config/rpcs3/dev_hdd0/game"
CACHE = "/run-data/home/.cache/rpcs3/cache"
MESA = "/run-data/home/.cache/mesa_shader_cache"
#: Là où RPCS3 cherche le firmware (« VFS: Mounted path "/dev_flash" »).
DEV_FLASH = "/run-data/home/.config/rpcs3/dev_flash"
#: Là où une salle qui arrive pendant la partie d'une autre voit l'installation.
LECTURE = "/partage-rpcs3/game"
#: Call of Duty: Black Ops II (Europe), le disque de la partie du 4 décembre 2026.
BO2 = "bles01717"
#: Là où RPCS3 cherche les réglages de ce jeu (get_custom_config_path, 26c0f450).
BO2_YML = RPCS3 / "custom_configs/config_BLES01717.yml"
#: Son entrée dans la base de RPCS3 du 30 novembre 2026, qui n'a rien perdu, et que
#: la salle n'écrit plus depuis le 4 décembre 2026 (exclue, ADR D75 amendé).
BO2_TEXTE = (
    "Core:\n  SPU Block Size: Safe\n"
    "Video:\n  Accurate ZCULL stats: false\n  Relaxed ZCULL Sync: false\n"
)
#: SSX (Europe), qui garde l'entrée de la base: ses tampons de couleur.
SSX = "bles01437"
SSX_YML = RPCS3 / "custom_configs/config_BLES01437.yml"
SSX_TEXTE = "Video:\n  Write Color Buffers: true\n"
#: Ce que la base du 30 novembre 2026 donne aux autres jeux de la bibliothèque qui
#: ont une entrée: les trois LittleBigPlanet (la GOTY du propriétaire et l'édition
#: standard dont elle porte les contenus) et SSX.
ENTREES_GARDEES = {
    "BCES00611": "Video:\n  MSAA: Auto\n  Write Color Buffers: true\n",
    "BCES00141": "Video:\n  MSAA: Auto\n  Write Color Buffers: true\n",
    "BCES00850": "Video:\n  Write Color Buffers: true\n",
    "BCES01663": "Video:\n  Read Color Buffers: true\n  Write Color Buffers: true\n",
    "BLES01437": SSX_TEXTE,
}
#: Le chemin de ce fichier dans le conteneur, donné au lanceur.
VARIABLE_JEU = "NEL3AB_RPCS3_REGLAGES_DU_JEU"

#: Les salles que les essais ouvrent, rendues à la fin du module: un verrou
#: d'essai ne doit pas rester tenu par un fichier que le ramasse-miettes ferme.
TENUS = contextlib.ExitStack()


def tearDownModule():
    TENUS.close()


def preparation(
    racine: Path,
    lue: fiche.Fiche = FICHE,
    rom: bytes | None = None,
    choix: str = "neuve",
    titre: str = NARUTO,
    **changes,
):
    """Le contexte d'une partie de Naruto, réglages d'essai sous `racine`."""
    config = {**essai.reglages_essai(racine, lue), **changes}
    chemin = racine / f"{titre}.iso"
    chemin.write_bytes(essai.disque(titre.upper()) if rom is None else rom)
    slot = emplacement.chemin(config["state"], titre, choix)
    slot.mkdir(parents=True)
    runtime = racine / "room-switch-k3y9q2xw"
    contexte = salle.Contexte(PS3, lue, config, chemin, titre, slot, runtime)
    TENUS.callback(contexte.tenus.close)
    return contexte


def preparer(contexte) -> tuple[EngineLaunch, list[dict]]:
    """Le plan, et les lignes JSON que la préparation a écrites pour le journal du worker."""
    sortie = io.StringIO()
    with contextlib.redirect_stderr(sortie):
        plan = adaptateur.preparer(contexte)
    return plan, [json.loads(ligne) for ligne in sortie.getvalue().splitlines()]


def montes(plan: EngineLaunch) -> list[str]:
    """Chaque `-v` du plan, tel qu'il part vers Docker."""
    return [plan.mounts[n + 1] for n, valeur in enumerate(plan.mounts) if valeur == "-v"]


def partage(contexte) -> Path:
    return contexte.emplacement.parent / PARTAGE


def tenu_ailleurs(verrou: Path) -> bool:
    """Vrai si une autre description de fichier tient ce verrou exclusif."""
    with open(verrou, "a") as autre:
        try:
            fcntl.flock(autre, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False


@contextlib.contextmanager
def autre_salle(dossier: Path):
    """Une autre salle du même titre, qui écrit le partage pendant le bloc."""
    dossier.mkdir(parents=True, exist_ok=True)
    with open(dossier / "ecrivain.lock", "a") as verrou:
        fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def installer(dossier: Path, titre: str = "BLES01951", achevee: bool = True) -> Path:
    """Le partage tel que Naruto le laisse (labo j2): son dossier et son PARAM.SFO
    dès le début, ses .cpk, puis USRDIR/installlog.log vide, écrit en dernier."""
    jeu = dossier / "game" / titre
    (jeu / "USRDIR/data/sim").mkdir(parents=True)
    (jeu / "PARAM.SFO").write_bytes(b"PSF\x00")
    (jeu / "ICON0.PNG").write_bytes(b"icone")
    (jeu / "USRDIR/data/sim/data.cpk").write_bytes(b"donnees du jeu")
    if achevee:
        (jeu / "USRDIR/installlog.log").write_bytes(b"")
    return jeu


def arbre(racine: Path) -> dict[str, bytes | str]:
    """Chaque fichier (son contenu), lien (sa cible) et dossier (« / ») sous `racine`."""
    vus: dict[str, bytes | str] = {}
    for chemin in sorted(racine.rglob("*")):
        relatif = chemin.relative_to(racine).as_posix()
        if chemin.is_symlink():
            vus[relatif] = os.readlink(chemin)
        elif chemin.is_dir():
            vus[relatif] = "/"
        else:
            vus[relatif] = chemin.read_bytes()
    return vus


class C3Preparation(unittest.TestCase):
    def test_le_plan_suit_la_table_et_la_fiche_et_n_ecrit_que_dans_l_emplacement_et_le_partage(
        self,
    ):
        """L'emplacement ne reçoit que ses réglages; hors de lui, seul le verrou du partage."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine)
            avant = commun.fichiers(racine)
            plan, _journal = preparer(contexte)
            nouveaux = commun.fichiers(racine) - avant
            slot = contexte.emplacement
            self.assertEqual(plan.controllers, PS3.players)
            self.assertEqual(plan.pad_layout, FICHE.pad_layout)
            self.assertEqual(commun.chemins_hors_montages(plan), [])
            self.assertEqual(
                sorted(
                    c.relative_to(slot / RPCS3).as_posix()
                    for c in nouveaux
                    if c.is_relative_to(slot)
                ),
                [
                    "GuiConfigs/CurrentSettings.ini",
                    "config.yml",
                    "input_configs/global/salle.yml",
                ],
            )
            self.assertEqual(
                [
                    c.relative_to(slot.parent).as_posix()
                    for c in nouveaux
                    if not c.is_relative_to(slot)
                ],
                [f"{PARTAGE}/ecrivain.lock"],
            )
            self.assertEqual(plan.command[-1], "/game/input.iso")
            self.assertEqual(plan.command[:2], ["bash", "/playstation/rpcs3.sh"])

    def test_le_mode_de_shaders_est_toujours_l_async_recompiler(self):
        """Le mode par défaut a bloqué la carte dans 6 essais sur 6 le 2 décembre 2026.
        Un config.yml laissé sans ce mode, ou avec le mode par défaut, est réécrit."""
        for laisse in (
            "Video:\n  Renderer: Vulkan\n",
            "Video:\n  Shader Mode: Shader Interpreter only\n",
        ):
            with self.subTest(laisse=laisse), tempfile.TemporaryDirectory() as temporaire:
                contexte = preparation(Path(temporaire))
                ancien = contexte.emplacement / RPCS3 / "config.yml"
                ancien.parent.mkdir(parents=True)
                ancien.write_text(laisse)
                preparer(contexte)
                texte = ancien.read_text()
                self.assertIn("  Shader Mode: Async Recompiler (multi-threaded)\n", texte)
                self.assertEqual(texte.count("Shader Mode"), 1)
                self.assertIn("  Renderer: Vulkan\n", texte)

    def test_les_manettes_sont_nommees_par_le_jeton_de_la_salle(self):
        """RPCS3 lie chaque joueur au nom exact de sa manette (pads.py: « <label> P<n> »,
        le label étant « nel3ab <jeton> »). Le jumeau: un autre jeton, d'autres noms."""
        noms = {}
        for jeton in ("room-switch-k3y9q2xw", "room-switch-autre"):
            with tempfile.TemporaryDirectory() as temporaire:
                contexte = replace(preparation(Path(temporaire)), pads=Path(temporaire) / jeton)
                preparer(contexte)
                texte = (
                    contexte.emplacement / RPCS3 / "input_configs/global/salle.yml"
                ).read_text()
            noms[jeton] = [
                ligne.split(": ", 1)[1]
                for ligne in texte.splitlines()
                if "Device:" in ligne and "Buddy" not in ligne
            ]
        self.assertEqual(
            noms["room-switch-k3y9q2xw"],
            [f'"nel3ab room-switch-k3y9q2xw P{n}"' for n in range(1, 5)],
        )
        self.assertEqual(
            noms["room-switch-autre"], [f'"nel3ab room-switch-autre P{n}"' for n in range(1, 5)]
        )

    def test_un_chemin_de_l_hote_dans_la_commande_est_nomme(self):
        with tempfile.TemporaryDirectory() as temporaire:
            plan, _journal = preparer(preparation(Path(temporaire)))
        fuite = plan._replace(command=[*plan.command, "/home/joueur/autre.iso"])
        self.assertEqual(commun.chemins_hors_montages(fuite), ["/home/joueur/autre.iso"])


class Firmware(unittest.TestCase):
    def test_monte_en_lecture_seule_et_jamais_copie(self):
        """RPCS3 n'a rien écrit dans dev_flash au labo: aucune des 1 145 entrées de
        l'emplacement ps3-jeu n'est plus récente que le 8 janvier 2026, date du
        firmware, après les essais j1 à j7. Un seul dev_flash pour toutes les salles."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine)
            plan, _journal = preparer(contexte)
            source = Path(contexte.config["firmware"]).resolve()
            self.assertEqual(
                [m for m in montes(plan) if m.split(":")[1] == DEV_FLASH],
                [f"{source}:{DEV_FLASH}:ro"],
            )
            # Le point de montage, créé par l'hôte et vide: Docker le créerait
            # sinon sous root dans l'emplacement.
            point = contexte.emplacement / RPCS3 / "dev_flash"
            self.assertTrue(point.is_dir() and not point.is_symlink())
            self.assertEqual(list(point.iterdir()), [])
            self.assertFalse((contexte.emplacement / RPCS3 / "dev_flash.copie").exists())

    def test_un_emplacement_du_labo_garde_sa_copie_sans_qu_elle_serve(self):
        """Un emplacement d'avant le partage démarre: sa copie, même d'une autre
        version, reste où elle est, cachée par le montage. Ni lue, ni effacée."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine)
            ancien = contexte.emplacement / RPCS3 / "dev_flash"
            (ancien / "vsh/etc").mkdir(parents=True)
            (ancien / "vsh/etc/version.txt").write_text("release:04.9100:\n")
            (ancien / "module.sprx").write_bytes(b"copie de l'emplacement")
            avant = arbre(ancien)
            plan, _journal = preparer(contexte)
            self.assertEqual(arbre(ancien), avant)
            self.assertIn(
                f"{Path(contexte.config['firmware']).resolve()}:{DEV_FLASH}:ro", montes(plan)
            )

    def test_un_lien_a_la_place_du_firmware_de_l_emplacement_est_refuse(self):
        """D36: l'hôte ne suit aucun lien qu'un conteneur a pu poser dans l'emplacement."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine)
            dossier = contexte.emplacement / RPCS3
            dossier.mkdir(parents=True)
            (dossier / "dev_flash").symlink_to(racine / "firmware/dev_flash")
            with self.assertRaisesRegex(OSError, "aucun lien"):
                preparer(contexte)


class ReglagesDuJeu(unittest.TestCase):
    """La base de réglages par jeu de RPCS3, sans Renderer ni Shader Mode (ADR D75).

    `--no-gui` ne la lit jamais d'elle-même (« Cannot find database config for:
    'BLES01717' », partie du propriétaire du 4 décembre 2026): la salle écrit
    l'entrée du titre là où RPCS3 cherche les réglages d'un jeu, à chaque départ.
    """

    def test_ssx_recoit_son_entree_et_config_yml_ne_change_pas(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, titre=SSX)
            avant = commun.fichiers(racine)
            plan, _journal = preparer(contexte)
            slot = contexte.emplacement
            self.assertEqual((slot / SSX_YML).read_text(), SSX_TEXTE)
            self.assertEqual(
                (slot / SSX_YML).read_text(),
                adaptateur.reglages_du_jeu(SSX, adaptateur.lire_base()),
            )
            self.assertEqual((slot / RPCS3 / "config.yml").read_text(), adaptateur.CONFIG_YML)
            self.assertEqual(
                sorted(
                    c.relative_to(slot / RPCS3).as_posix()
                    for c in commun.fichiers(racine) - avant
                    if c.is_relative_to(slot)
                ),
                [
                    "GuiConfigs/CurrentSettings.ini",
                    "config.yml",
                    "custom_configs/config_BLES01437.yml",
                    "input_configs/global/salle.yml",
                ],
            )
            # Le lanceur le reçoit pour garder son texte et lire la ligne de RPCS3.
            self.assertEqual(commun.variables(plan)[VARIABLE_JEU], f"/run-data/{SSX_YML}")

    def test_les_littlebigplanet_et_ssx_gardent_leur_entree(self):
        """Le jumeau de l'exclusion de Black Ops II: les autres jeux de la
        bibliothèque qui ont une entrée la reçoivent toujours, à leur nom."""
        for titre, texte in ENTREES_GARDEES.items():
            with self.subTest(titre=titre), tempfile.TemporaryDirectory() as temporaire:
                contexte = preparation(Path(temporaire), titre=titre.lower())
                plan, _journal = preparer(contexte)
                yml = RPCS3 / f"custom_configs/config_{titre}.yml"
                self.assertEqual((contexte.emplacement / yml).read_text(), texte)
                self.assertEqual(commun.variables(plan)[VARIABLE_JEU], f"/run-data/{yml}")

    def test_black_ops_ii_n_a_aucun_fichier_et_celui_d_hier_part(self):
        """Exclu le 4 décembre 2026 (ADR D75 amendé): au labo, son entrée n'a rien
        gagné et les deux seuls blocages du jeu sont tombés dans le bras qui
        l'appliquait. Le fichier qu'une salle de la branche du matin a écrit à
        son nom part, et le lanceur ne reçoit aucune variable."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, titre=BO2)
            ancien = contexte.emplacement / BO2_YML
            ancien.parent.mkdir(parents=True)
            ancien.write_text(BO2_TEXTE)
            plan, _journal = preparer(contexte)
            self.assertFalse(ancien.exists())
            self.assertTrue(ancien.parent.is_dir())
            self.assertNotIn(VARIABLE_JEU, commun.variables(plan))
            self.assertIsNone(adaptateur.reglages_du_jeu(BO2, adaptateur.lire_base()))
            self.assertEqual(
                (contexte.emplacement / RPCS3 / "config.yml").read_text(), adaptateur.CONFIG_YML
            )

    def test_un_titre_sans_entree_n_a_aucun_fichier_et_un_ancien_part(self):
        """Naruto n'a pas d'entrée: un fichier laissé à son nom, ou une base de
        l'interface dans GuiConfigs, appliquerait un Shader Mode après config.yml.
        Le fichier d'un autre titre reste: RPCS3 ne lit que celui du disque."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine)
            dossier = contexte.emplacement / RPCS3
            (dossier / "custom_configs").mkdir(parents=True)
            (dossier / "GuiConfigs").mkdir()
            ancien = dossier / "custom_configs/config_BLES01951.yml"
            ancien.write_text("Video:\n  Shader Mode: Shader Interpreter only\n")
            interface = dossier / "GuiConfigs/config_database.dat"
            interface.write_text(json.dumps({"return_code": 0, "games": {}}))
            autre = dossier / "custom_configs/config_BLES01717.yml"
            autre.write_text(BO2_TEXTE)
            plan, _journal = preparer(contexte)
            self.assertFalse(ancien.exists())
            self.assertFalse(interface.exists())
            self.assertEqual(autre.read_text(), BO2_TEXTE)
            self.assertNotIn(VARIABLE_JEU, commun.variables(plan))
            self.assertEqual((dossier / "config.yml").read_text(), adaptateur.CONFIG_YML)

    def test_un_ancien_fichier_du_jeu_est_reecrit_depuis_la_base(self):
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = preparation(Path(temporaire), titre=SSX)
            ancien = contexte.emplacement / SSX_YML
            ancien.parent.mkdir(parents=True)
            ancien.write_text("Video:\n  Shader Mode: Shader Interpreter only\n")
            preparer(contexte)
            self.assertEqual(ancien.read_text(), SSX_TEXTE)

    def test_aucune_entree_de_la_base_ne_porte_une_cle_imposee(self):
        """La propriété, sur toute la base rangée: ce que la salle écrirait pour
        chaque titre ne nomme ni Renderer ni Shader Mode. Le plancher dit que la
        base entière a été lue, pas un fichier vide."""
        jeux = json.loads(adaptateur.BASE.read_text(encoding="utf-8"))["jeux"]
        self.assertGreater(len(jeux), 2000)
        lue = adaptateur.lire_base()
        for titre in jeux:
            texte = adaptateur.reglages_du_jeu(titre.lower(), lue)
            for cle in ("Renderer", "Shader Mode"):
                self.assertNotIn(cle, texte, titre)

    def test_jumeau_une_base_qui_porte_une_cle_imposee_refuse_avant_toute_ecriture(self):
        """Une base retouchée à la main: la salle refuse avant d'écrire quoi que ce soit."""
        for texte in (
            "Video:\n  Shader Mode: Shader Interpreter only",
            "Video:\n  Renderer: OpenGL",
        ):
            with self.subTest(texte=texte), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                fausse = racine / "reglages-par-jeu.json"
                fausse.write_text(json.dumps({"jeux": {"BLES01717": texte}}))
                contexte = preparation(racine, titre=BO2)
                with (
                    patch.object(adaptateur, "BASE", fausse),
                    self.assertRaisesRegex(ValueError, "BLES01717"),
                ):
                    preparer(contexte)
                self.assertFalse((contexte.emplacement / RPCS3).exists())

    def test_les_cles_imposees_sont_celles_de_config_yml(self):
        """Une clé ajoutée à config.yml sans l'être au filtre serait défaite par la base."""
        self.assertEqual(
            sorted(
                ligne.split(":")[0].strip()
                for ligne in adaptateur.CONFIG_YML.splitlines()
                if ligne.startswith("  ")
            ),
            sorted(adaptateur.CLES_IMPOSEES),
        )
        self.assertEqual(sorted(adaptateur.CLES_IMPOSEES), ["Renderer", "Shader Mode"])

    def test_un_lien_sur_le_chemin_des_reglages_du_jeu_est_refuse(self):
        """D36: un conteneur écrit le dossier de RPCS3 de son emplacement. Un lien n'y
        est suivi ni pour écrire (SSX) ni pour retirer (Naruto, Black Ops II)."""
        for titre, lieu in (
            (SSX, "custom_configs"),
            (SSX, "custom_configs/config_BLES01437.yml"),
            (BO2, "custom_configs/config_BLES01717.yml"),
            (NARUTO, "custom_configs"),
            (NARUTO, "custom_configs/config_BLES01951.yml"),
            (NARUTO, "GuiConfigs/config_database.dat"),
        ):
            with (
                self.subTest(titre=titre, lien=lieu),
                tempfile.TemporaryDirectory() as temporaire,
            ):
                racine = Path(temporaire)
                contexte = preparation(racine, titre=titre)
                ailleurs = racine / "ailleurs"
                ailleurs.mkdir()
                hote = ailleurs / "hote.yml"
                hote.write_text("fichier de l'hôte\n")
                chemin = contexte.emplacement / RPCS3 / lieu
                chemin.parent.mkdir(parents=True, exist_ok=True)
                chemin.symlink_to(ailleurs if lieu == "custom_configs" else hote)
                with self.assertRaisesRegex(OSError, "aucun lien"):
                    preparer(contexte)
                self.assertEqual(sorted(p.name for p in ailleurs.iterdir()), ["hote.yml"])
                self.assertEqual(hote.read_text(), "fichier de l'hôte\n")
                self.assertTrue(chemin.is_symlink())


class Partage(unittest.TestCase):
    """Un titre, plusieurs salles: une seule écrit l'installation et les caches."""

    def test_la_premiere_salle_d_un_titre_ecrit_le_partage_et_le_tient(self):
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = preparation(Path(temporaire))
            plan, journal = preparer(contexte)
            dossier = partage(contexte)
            self.assertEqual(
                [m for m in montes(plan) if PARTAGE in m],
                [
                    f"{dossier}/game:{JEU}",
                    f"{dossier}/cache:{CACHE}",
                    f"{dossier}/mesa_shader_cache:{MESA}",
                ],
            )
            self.assertEqual([ligne["partage_rpcs3"] for ligne in journal], ["ecriture"])
            self.assertTrue(tenu_ailleurs(dossier / "ecrivain.lock"))
            # Chaque point de montage est un vrai dossier, créé par l'hôte.
            for cible in (JEU, CACHE, MESA):
                point = contexte.emplacement / cible.removeprefix("/run-data/")
                self.assertTrue(point.is_dir() and not point.is_symlink(), cible)

    def test_le_partage_se_rend_avec_la_salle_et_la_suivante_l_ecrit(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            premiere = preparation(racine)
            preparer(premiere)
            premiere.tenus.close()
            self.assertFalse(tenu_ailleurs(partage(premiere) / "ecrivain.lock"))
            suivante = replace(premiere, emplacement=premiere.emplacement.with_name("joueur-ami"))
            suivante = replace(suivante, tenus=contextlib.ExitStack())
            TENUS.callback(suivante.tenus.close)
            suivante.emplacement.mkdir()
            plan, journal = preparer(suivante)
            self.assertEqual([ligne["partage_rpcs3"] for ligne in journal], ["ecriture"])
            self.assertIn(f"{partage(premiere)}/game:{JEU}", montes(plan))

    def test_une_salle_qui_arrive_pendant_la_partie_lit_l_installation_achevee(self):
        """Lecture seule pour l'installation, et un dossier du titre propre à
        l'emplacement: RPCS3 réécrit dev_hdd0/game/BLES01951/PARAM.SFO à chaque
        démarrage (heure du fichier et de son dossier égales au départ de j7, à
        la seconde de cellGameContentPermit), et sa source fait de cet échec une
        erreur fatale (`ensure(temp.commit())`). Les caches restent ceux de
        l'emplacement: RPCS3 ouvre son cache SPU en écriture et s'en passe s'il
        ne peut pas (« Failed to initialize SPU cache »)."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami")
            dossier = partage(contexte)
            jeu = installer(dossier)
            with autre_salle(dossier):
                avant = arbre(dossier)
                plan, journal = preparer(contexte)
                apres = arbre(dossier)
            self.assertEqual([ligne["partage_rpcs3"] for ligne in journal], ["lecture"])
            self.assertEqual(
                [m for m in montes(plan) if PARTAGE in m], [f"{dossier}/game:{LECTURE}:ro"]
            )
            self.assertFalse(
                any(m.split(":")[1] in (JEU, CACHE, MESA) for m in montes(plan)), montes(plan)
            )
            titre = contexte.emplacement / RPCS3 / "dev_hdd0/game/BLES01951"
            self.assertEqual(
                {nom: os.readlink(titre / nom) for nom in os.listdir(titre)},
                {nom: f"{LECTURE}/BLES01951/{nom}" for nom in os.listdir(jeu)},
            )
            self.assertEqual(apres, avant, "la salle lectrice n'écrit rien dans le partage")

    def test_jumeau_une_installation_inachevee_se_joue_en_prive(self):
        """Le dossier et son PARAM.SFO existent dès le début de l'installation:
        sans le fichier que Naruto écrit en dernier, rien n'est partagé."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami")
            dossier = partage(contexte)
            installer(dossier, achevee=False)
            with autre_salle(dossier):
                plan, journal = preparer(contexte)
            self.assertEqual([ligne["partage_rpcs3"] for ligne in journal], ["prive"])
            self.assertEqual([m for m in montes(plan) if PARTAGE in m], [])
            self.assertFalse((contexte.emplacement / RPCS3 / "dev_hdd0/game/BLES01951").exists())

    def test_un_titre_sans_marque_connue_se_joue_en_prive_pendant_une_autre_partie(self):
        """Seul un titre dont on sait ce qu'il écrit en dernier se lit dans le partage."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami", titre="blus30001")
            dossier = partage(contexte)
            installer(dossier, titre="BLUS30001")
            with autre_salle(dossier):
                plan, journal = preparer(contexte)
            self.assertEqual([ligne["partage_rpcs3"] for ligne in journal], ["prive"])
            self.assertEqual([m for m in montes(plan) if PARTAGE in m], [])

    def test_apres_la_partie_la_salle_suivante_ecrit_le_partage_sans_rien_y_changer(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami")
            dossier = partage(contexte)
            installer(dossier)
            avant = arbre(dossier / "game")
            plan, journal = preparer(contexte)
            self.assertEqual([ligne["partage_rpcs3"] for ligne in journal], ["ecriture"])
            self.assertIn(f"{dossier}/game:{JEU}", montes(plan))
            self.assertEqual(arbre(dossier / "game"), avant)

    def test_un_emplacement_qui_a_sa_propre_installation_la_garde(self):
        """Un emplacement du labo, ou joué en privé: son installation n'est ni
        remplacée par des liens ni effacée, et la salle la joue telle quelle."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami")
            dossier = partage(contexte)
            installer(dossier)
            propre = installer(contexte.emplacement / RPCS3 / "dev_hdd0")
            avant = arbre(propre)
            with autre_salle(dossier):
                plan, journal = preparer(contexte)
            self.assertEqual([ligne["partage_rpcs3"] for ligne in journal], ["prive"])
            self.assertEqual(
                journal[0]["raison"], "l'emplacement a sa propre installation de ce titre"
            )
            self.assertEqual([m for m in montes(plan) if PARTAGE in m], [])
            self.assertEqual(arbre(propre), avant)

    def test_une_lecture_d_hier_est_defaite_quand_le_partage_n_est_plus_acheve(self):
        """Des liens vers /partage-rpcs3 n'ont rien au bout sans ce montage: le
        dossier qu'ils composent est retiré, et le jeu s'installe comme au premier
        jour. Le jumeau précédent garde une vraie installation."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami")
            dossier = partage(contexte)
            installer(dossier)
            with autre_salle(dossier):
                preparer(contexte)
            contexte.tenus.close()
            (dossier / "game/BLES01951/USRDIR/installlog.log").unlink()
            # RPCS3 a réécrit PARAM.SFO dans l'emplacement pendant la partie.
            titre = contexte.emplacement / RPCS3 / "dev_hdd0/game/BLES01951"
            (titre / "PARAM.SFO").unlink()
            (titre / "PARAM.SFO").write_bytes(b"PSF\x00 reecrit")
            with autre_salle(dossier):
                _plan, journal = preparer(contexte)
            self.assertEqual([ligne["partage_rpcs3"] for ligne in journal], ["prive"])
            self.assertFalse(titre.exists())
            self.assertTrue(titre.parent.is_dir())

    def test_la_lecture_ne_suit_aucun_lien_du_partage(self):
        """Une salle qui écrit le partage peut y poser un lien vers un fichier de
        l'hôte: la marque d'installation se cherche sans le suivre."""
        for remplace in ("PARAM.SFO", "USRDIR"):
            with self.subTest(lien=remplace), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                contexte = preparation(racine, choix="joueur-ami")
                dossier = partage(contexte)
                jeu = installer(dossier)
                hote = installer(racine / "hote")
                if remplace == "USRDIR":
                    shutil.rmtree(jeu / remplace)
                else:
                    (jeu / remplace).unlink()
                (jeu / remplace).symlink_to(hote / remplace)
                with autre_salle(dossier):
                    plan, journal = preparer(contexte)
                self.assertEqual([ligne["partage_rpcs3"] for ligne in journal], ["prive"])
                self.assertEqual([m for m in montes(plan) if PARTAGE in m], [])

    def test_au_dela_de_64_entrees_le_dossier_du_titre_ne_se_relie_pas(self):
        """64 entrées se relient, 65 se jouent en privé sans qu'aucun lien soit posé."""
        for entrees, mode in ((64, "lecture"), (65, "prive")):
            with self.subTest(entrees=entrees), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                contexte = preparation(racine, choix="joueur-ami")
                dossier = partage(contexte)
                jeu = installer(dossier)
                for numero in range(entrees - len(os.listdir(jeu))):
                    (jeu / f"SND{numero}.AT3").write_bytes(b"son")
                with autre_salle(dossier):
                    _plan, journal = preparer(contexte)
                self.assertEqual([ligne["partage_rpcs3"] for ligne in journal], [mode])
                titre = contexte.emplacement / RPCS3 / "dev_hdd0/game/BLES01951"
                self.assertEqual(
                    len(os.listdir(titre)) if titre.exists() else 0, 64 if mode == "lecture" else 0
                )
                if mode == "prive":
                    self.assertIn("65", journal[0]["raison"])

    def test_un_lien_a_la_place_du_dossier_du_titre_de_l_emplacement_est_refuse(self):
        """Un conteneur écrit dev_hdd0/game de son emplacement: un lien posé à la
        place du dossier du titre n'est ni suivi ni rempli de liens."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami")
            dossier = partage(contexte)
            installer(dossier)
            ailleurs = racine / "ailleurs"
            ailleurs.mkdir()
            lieu = contexte.emplacement / RPCS3 / "dev_hdd0/game/BLES01951"
            lieu.parent.mkdir(parents=True)
            lieu.symlink_to(ailleurs)
            with autre_salle(dossier), self.assertRaisesRegex(OSError, "aucun lien"):
                preparer(contexte)
            self.assertEqual(list(ailleurs.iterdir()), [])

    def test_un_lien_a_la_place_du_partage_est_refuse(self):
        """Personne d'autre que l'hôte ne voit ces chemins, mais un lien n'y est
        jamais suivi: ni pour un montage, ni pour le verrou."""
        for chemin in (
            (PARTAGE,),
            (PARTAGE, "game"),
            (PARTAGE, "cache"),
            (PARTAGE, "mesa_shader_cache"),
            (PARTAGE, "ecrivain.lock"),
        ):
            with self.subTest(lien="/".join(chemin)), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                contexte = preparation(racine)
                ailleurs = racine / "ailleurs"
                ailleurs.mkdir()
                lieu = contexte.emplacement.parent.joinpath(*chemin)
                lieu.parent.mkdir(parents=True, exist_ok=True)
                lieu.symlink_to(ailleurs / "verrou" if chemin[-1].endswith(".lock") else ailleurs)
                with self.assertRaisesRegex(OSError, "aucun lien"):
                    preparer(contexte)
                self.assertEqual(list(ailleurs.iterdir()), [])


class C4RefusAvantConteneur(unittest.TestCase):
    """Chaque refus arrive avant toute commande et avant toute copie."""

    def lancer(self, racine: Path, titre=NARUTO, rom="Naruto.iso", contenu=None, **changes):
        config = {**essai.reglages_essai(racine, FICHE), **changes}
        (racine / rom).write_bytes(essai.disque() if contenu is None else contenu)
        with contextlib.redirect_stderr(io.StringIO()):
            return commun.lancer_sans_commande("ps3", VARIABLE, racine, config, rom, titre)

    def test_chaque_refus_precede_toute_commande_et_toute_copie(self):
        for nom, titre, rom, contenu, changes, message in (
            ("paquet PKG", NARUTO, "jeu.pkg", None, {}, "registered ISO"),
            ("image vide", NARUTO, "Naruto.iso", b"", {}, "registered ISO"),
            ("pas un ISO 9660", NARUTO, "Naruto.iso", b"image du jeu", {}, "ISO 9660"),
            (
                "disque PS2",
                NARUTO,
                "Naruto.iso",
                essai.images.iso({"SYSTEM.CNF": b"BOOT2"}),
                {},
                "PARAM.SFO",
            ),
            ("autre titre", NARUTO, "Naruto.iso", essai.disque("BLUS30001"), {}, "BLUS30001"),
            (
                "disque chiffré",
                NARUTO,
                "Naruto.iso",
                essai.disque(eboot=b"\x8e\x11\x02\xf0"),
                {},
                "encrypted",
            ),
            ("titre PS2", "sles_549.45", "Naruto.iso", None, {}, "Invalid PlayStation 3"),
            ("titre Switch", "0100abcdef012000", "Naruto.iso", None, {}, "Invalid PlayStation 3"),
            ("titre Xbox 360", "534507d6", "Naruto.iso", None, {}, "Invalid PlayStation 3"),
            ("moteur absent", NARUTO, "Naruto.iso", None, {"engine": "/nulle/part"}, "RPCS3"),
            (
                "firmware absent",
                NARUTO,
                "Naruto.iso",
                None,
                {"firmware": "/nulle/part"},
                "firmware",
            ),
            ("firmware non nommé", NARUTO, "Naruto.iso", None, {"firmware": None}, "firmware"),
            ("captures hors bornes", NARUTO, "Naruto.iso", None, {"captures_s": 5}, "captures_s"),
            ("rafraîchissement nul", NARUTO, "Naruto.iso", None, {"refresh_hz": 0}, "refresh_hz"),
            ("MangoHud en texte", NARUTO, "Naruto.iso", None, {"mangohud": "oui"}, "mangohud"),
        ):
            with self.subTest(refus=nom), tempfile.TemporaryDirectory() as temporaire:
                erreur, appels, servis, copies = self.lancer(
                    Path(temporaire), titre, rom, contenu, **changes
                )
                self.assertIn(message, erreur or "")
                self.assertTrue(erreur.startswith("ValueError"), erreur)
                self.assertEqual((appels, servis, copies), ([], [], []))
                # Un refus ne crée pas le partage du titre non plus.
                self.assertEqual(list(Path(temporaire).rglob(PARTAGE)), [])

    def test_un_firmware_d_une_autre_version_est_refuse_avant_tout(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            autre = essai.firmware(racine / "autre", "release:04.9100:")
            erreur, appels, servis, copies = self.lancer(racine, firmware=str(autre))
            self.assertIn("04.9100", erreur or "")
            self.assertEqual((appels, servis, copies), ([], [], []))

    def test_le_jumeau_valide_va_jusqu_a_serve_sans_aucune_commande_avant(self):
        with tempfile.TemporaryDirectory() as temporaire:
            erreur, appels, servis, _copies = self.lancer(Path(temporaire))
        self.assertIsNone(erreur)
        self.assertEqual(appels, [])
        (arguments,) = servis
        self.assertEqual(arguments[4].controllers, 4)
        self.assertIs(arguments[5], adaptateur.backup)


class C6Copie(unittest.TestCase):
    def test_la_copie_prend_les_sauvegardes_et_pas_l_installation_ni_les_caches(self):
        with tempfile.TemporaryDirectory() as temporaire:
            slot = Path(temporaire) / "neuve"
            self.assertIsNone(adaptateur.backup(slot), "un emplacement jamais lancé")
            hdd = slot / RPCS3 / "dev_hdd0"
            # La sauvegarde de Naruto porte le titre de la famille, pas celui du disque.
            partie = hdd / "home/00000001/savedata/BLES01764-NARUTO_STORM3-/STORM3.S"
            partie.parent.mkdir(parents=True)
            partie.write_bytes(b"partie")
            for autre in (
                hdd / "game/BLES01951/USRDIR/data.cpk",
                slot / RPCS3 / "dev_flash/vsh/etc/version.txt",
                slot / "home/.cache/rpcs3/cache/BLES01951/ppu.obj",
            ):
                autre.parent.mkdir(parents=True)
                autre.write_bytes(b"pas une sauvegarde")
            copie = adaptateur.backup(slot)
            self.assertEqual(
                sorted(p.relative_to(copie).as_posix() for p in copie.rglob("*") if p.is_file()),
                ["home/00000001/savedata/BLES01764-NARUTO_STORM3-/STORM3.S"],
            )


class C7Affichage(unittest.TestCase):
    def test_wayland_ne_demande_pas_xwayland_et_x11_une_seule_fois(self):
        with tempfile.TemporaryDirectory() as temporaire:
            wayland, _journal = preparer(preparation(Path(temporaire)))
        self.assertNotIn("NEL3AB_SWAY_X11", commun.variables(wayland))
        with tempfile.TemporaryDirectory() as temporaire:
            x11, _journal = preparer(preparation(Path(temporaire), replace(FICHE, display="x11")))
        self.assertEqual(commun.variables(x11)["NEL3AB_SWAY_X11"], "1")


class Environnement(unittest.TestCase):
    def test_ni_mangohud_ni_les_variables_d_un_autre_moteur(self):
        with tempfile.TemporaryDirectory() as temporaire:
            plan, _journal = preparer(preparation(Path(temporaire)))
        noms = set(commun.variables(plan))
        self.assertEqual(
            noms,
            {
                "DISPLAY_BACKEND",
                "SWITCH_COMPOSITOR",
                "SWITCH_REFRESH_HZ",
                "NEL3AB_SEATS_FILE",
                "NEL3AB_CAPTURES_S",
            },
        )

    def test_mangohud_demande_passe_par_le_seul_drapeau_du_lanceur(self):
        with tempfile.TemporaryDirectory() as temporaire:
            plan, _journal = preparer(preparation(Path(temporaire), mangohud=True))
        trouvees = commun.variables(plan)
        self.assertEqual(trouvees["NEL3AB_MANGOHUD"], "1")
        self.assertEqual([n for n in trouvees if "MANGOHUD" in n], ["NEL3AB_MANGOHUD"])


class Principal(unittest.TestCase):
    def principal(self, racine: Path, serve) -> None:
        """`principal` de la salle PS3 jusqu'à `serve`, remplacé par `serve`."""
        config = essai.reglages_essai(racine, FICHE)
        (racine / "Naruto.iso").write_bytes(essai.disque())
        (racine / "config.json").write_text(json.dumps(config))
        with patch.object(salle, "serve", serve), contextlib.redirect_stderr(io.StringIO()):
            salle.principal(
                "ps3",
                [str(racine / "Naruto.iso"), NARUTO, "neuve", str(racine / "runtime")],
                {VARIABLE: str(racine / "config.json")},
            )

    def test_le_partage_est_tenu_pendant_serve_et_rendu_apres(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            verrou = racine / "state" / NARUTO / PARTAGE / "ecrivain.lock"
            pendant = []
            self.principal(racine, lambda *a: pendant.append(tenu_ailleurs(verrou)))
            self.assertEqual(pendant, [True])
            self.assertFalse(tenu_ailleurs(verrou))

    def test_le_partage_est_rendu_meme_quand_serve_echoue(self):
        """L'exception qui remonte garde les variables de `principal` en vie: seul
        un `with` du socle rend le verrou, pas le ramasse-miettes."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            verrou = racine / "state" / NARUTO / PARTAGE / "ecrivain.lock"

            def serve(*_arguments):
                raise RuntimeError("Switch emulator exited; see lifecycle.json")

            # `assertRaises` efface la pile de l'exception: elle est gardée ici,
            # avec les variables de `principal` qu'elle tient.
            leve = None
            try:
                self.principal(racine, serve)
            except RuntimeError as erreur:
                leve = erreur
            self.assertIsNotNone(leve)
            self.assertIsNotNone(leve.__traceback__)
            self.assertFalse(tenu_ailleurs(verrou))

    def test_principal_charge_tout_son_code_avant_serve_et_aucun_module_d_essai(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            (racine / "Naruto.iso").write_bytes(essai.disque())
            fini = commun.charges_avant_serve(
                "ps3", VARIABLE, racine, essai.reglages_essai(racine, FICHE), "Naruto.iso", NARUTO
            )
        self.assertEqual(fini.returncode, 0, fini.stderr)
        (charges,) = json.loads(fini.stdout)
        self.assertEqual(
            charges,
            [
                "moteurs",
                "moteurs.rpcs3",
                "moteurs.rpcs3.adaptateur",
                "moteurs.socle",
                "moteurs.socle.consoles",
                "moteurs.socle.disque",
                "moteurs.socle.emplacement",
                "moteurs.socle.fiche",
                "moteurs.socle.lancement",
                "moteurs.socle.salle",
            ],
        )

    def test_l_enveloppe_lancee_comme_par_le_worker_refuse_avec_le_message_du_socle(self):
        """Un vrai sous-processus, dossier courant core/, chemin du worker, titre faux."""
        with tempfile.TemporaryDirectory() as temporaire:
            fini = subprocess.run(  # noqa: S603 -- l'interpréteur système, un script du dépôt
                [
                    "/usr/bin/python3",
                    str(DEPOT / "core/crates/worker/../../../docker/ps3-room.py"),
                    str(Path(temporaire) / "Naruto.iso"),
                    "cusa2049",
                    "neuve",
                    temporaire,
                ],
                cwd=DEPOT / "core",
                env={"PATH": "/usr/bin:/bin", "HOME": temporaire, "PYTHONDONTWRITEBYTECODE": "1"},
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(fini.returncode, 1)
        self.assertIn("ValueError: Invalid PlayStation 3 title or save slot", fini.stderr)
        self.assertIn("in principal", fini.stderr)


if __name__ == "__main__":
    os.umask(0o022)
    unittest.main()
