"""Le module RPCS3 de la salle PS3, sans émulateur ni carte: la série de conformité.

C3, C4, C6 et C7 pour RPCS3 (moteurs/socle/conformite.py), le mode de shaders
imposé, le firmware monté en lecture seule, le partage d'un titre entre ses
salles, les manettes nommées par le jeton de la salle. Ce que ces essais ne
prouvent pas: qu'une vraie salle démarre, ni que RPCS3 0.0.44 accepte ce qu'on
lui monte. Le banc doré fige les commandes Docker (docker/dore/ps3-*.json); une
partie réelle reste l'essai du propriétaire.
"""

import contextlib
import errno
import fcntl
import hashlib
import importlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from moteurs.rpcs3 import adaptateur, contenus, essai, reglages_par_jeu
from moteurs.socle import consoles, disque, emplacement, fiche, lancement, salle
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


#: Le docker que la salle qui écrit interroge quand elle trouve le registre d'une salle
#: tuée (`adaptateur.ecrivains_du_partage`): aucun conteneur, sauf dans les essais qui en
#: posent. Jamais le vrai: la CI n'en a pas, et un essai ne lit pas ceux de la machine.
SANS_CONTENEUR = essai.Dockerd()


def setUpModule():
    remplace = patch.object(adaptateur, "executer", SANS_CONTENEUR)
    remplace.start()
    TENUS.callback(remplace.stop)
    # La garde de production (`garde_de_production`): active pour tout le module.
    GARDE_ACTIVE[0] = True
    TENUS.callback(GARDE_ACTIVE.__setitem__, 0, False)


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


def vu(plan) -> EngineLaunch:
    """Le plan, lu sans rien prêter: celui de la salle qui écrit est différé
    (`adaptateur.PretPuis`), et l'appeler prête les dossiers de la personne au partage."""
    return plan.plan if isinstance(plan, adaptateur.PretPuis) else plan


def montes(plan) -> list[str]:
    """Chaque `-v` du plan, tel qu'il part vers Docker."""
    plan = vu(plan)
    return [plan.mounts[n + 1] for n, valeur in enumerate(plan.mounts) if valeur == "-v"]


def partage(contexte) -> Path:
    return contexte.emplacement.parent / PARTAGE


def lus(dossier: Path, *noms: str) -> list[str]:
    """Les montages d'une salle qui relie ces dossiers du partage: tout son dev_hdd0/game,
    en lecture seule, sous /partage-rpcs3/game, jamais un dossier seul (ADR D36 et D73,
    troisième amendement après la revue du 5 décembre 2026). Aucun sans dossier relié."""
    return [f"{dossier}/game:{LECTURE}:ro"] if noms else []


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


def avec_le_verrou_des_lecteurs(avant: dict[str, bytes | str]) -> dict[str, bytes | str]:
    """L'arbre d'un partage après la préparation d'une salle qui ne l'écrit pas: le même, plus
    le fichier vide du verrou des lecteurs (`adaptateur.LECTEURS`), qu'elle crée s'il manque
    pour le tenir jusqu'à l'arrêt de ses conteneurs (revue du 5 décembre 2026, la nuit)."""
    return {**avant, "lecteurs.lock": b""}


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
            self.assertEqual(vu(plan).controllers, PS3.players)
            self.assertEqual(vu(plan).pad_layout, FICHE.pad_layout)
            self.assertEqual(commun.chemins_hors_montages(vu(plan)), [])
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
            self.assertEqual(vu(plan).command[-1], "/game/input.iso")
            self.assertEqual(vu(plan).command[:2], ["bash", "/playstation/rpcs3.sh"])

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
        fuite = vu(plan)._replace(command=[*vu(plan).command, "/home/joueur/autre.iso"])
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
            self.assertEqual(commun.variables(vu(plan))[VARIABLE_JEU], f"/run-data/{SSX_YML}")

    def test_les_littlebigplanet_et_ssx_gardent_leur_entree(self):
        """Le jumeau de l'exclusion de Black Ops II: les autres jeux de la
        bibliothèque qui ont une entrée la reçoivent toujours, à leur nom."""
        for titre, texte in ENTREES_GARDEES.items():
            with self.subTest(titre=titre), tempfile.TemporaryDirectory() as temporaire:
                contexte = preparation(Path(temporaire), titre=titre.lower())
                plan, _journal = preparer(contexte)
                yml = RPCS3 / f"custom_configs/config_{titre}.yml"
                self.assertEqual((contexte.emplacement / yml).read_text(), texte)
                self.assertEqual(commun.variables(vu(plan))[VARIABLE_JEU], f"/run-data/{yml}")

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
            self.assertNotIn(VARIABLE_JEU, commun.variables(vu(plan)))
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
            self.assertNotIn(VARIABLE_JEU, commun.variables(vu(plan)))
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
        """Une clé ajoutée à config.yml sans l'être au filtre serait défaite par la base:
        celles de CONFIG_YML, et depuis le 7 décembre 2026 celles de la section Net
        qu'une salle LittleBigPlanet en ligne y ajoute (ADR D81)."""
        self.assertEqual(
            sorted(
                ligne.split(":")[0].strip()
                for ligne in (adaptateur.CONFIG_YML + adaptateur.NET_YML).splitlines()
                if ligne.startswith("  ")
            ),
            sorted(adaptateur.CLES_IMPOSEES),
        )
        self.assertEqual(
            sorted(adaptateur.CLES_IMPOSEES),
            [
                "Clans Enabled",
                "DNS address",
                "IP swap list",
                "Internet enabled",
                "Keep pads connected",
                "PSN status",
                "Renderer",
                "Shader Mode",
                "UPNP Enabled",
            ],
        )

    def test_une_entree_qui_nomme_une_cle_net_ne_la_garde_pas(self):
        """Mutant g (une clé retirée de CLES_IMPOSEES): une entrée de la base qui couperait
        Internet ou changerait de serveur PSN perd ces lignes au filtre, et une base
        retouchée à la main qui les porte refuse la partie (ADR D81)."""
        for ligne in (
            "Internet enabled: Disconnected",
            "PSN status: Disabled",
            "DNS address: 1.1.1.1",
            "IP swap list: 10.0.0.1=8.8.8.8",
            "UPNP Enabled: true",
            "Clans Enabled: true",
        ):
            with self.subTest(ligne=ligne):
                entree = f"Net:\n  {ligne}\nVideo:\n  Write Color Buffers: true\n"
                texte, retirees = reglages_par_jeu.filtrer(entree)
                self.assertEqual(texte, "Video:\n  Write Color Buffers: true\n")
                self.assertEqual(retirees, [f"Net/{ligne}"])
                with self.assertRaisesRegex(ValueError, "which config.yml imposes"):
                    adaptateur.reglages_du_jeu("bces01663", {"BCES01663": entree})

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
            self.assertEqual([m for m in montes(plan) if PARTAGE in m], lus(dossier, "BLES01951"))
            self.assertFalse(
                any(m.split(":")[1] in (JEU, CACHE, MESA) for m in montes(plan)), montes(plan)
            )
            titre = contexte.emplacement / RPCS3 / "dev_hdd0/game/BLES01951"
            self.assertEqual(
                {nom: os.readlink(titre / nom) for nom in os.listdir(titre)},
                {nom: f"{LECTURE}/BLES01951/{nom}" for nom in os.listdir(jeu)},
            )
            self.assertEqual(
                apres,
                avec_le_verrou_des_lecteurs(avant),
                "la salle lectrice n'écrit rien dans le partage",
            )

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


#: Les content ID des essais, à la forme de Sony (région et éditeur, titre, version, nom):
#: un contenu de Black Ops II et sa mise à jour 1.19 (en-têtes lus le 4 décembre 2026),
#: un contenu de Black Ops (BLES01031, un jeu hors de la bibliothèque), un costume de
#: LittleBigPlanet (édition standard BCES00141, que RPCS3 installe dans BCES00141DLC0 par
#: le dossier que son paquet nomme) et un de LittleBigPlanet 2.
BO2_DLC = "EP0002-BLES01717_00-CODBLACKOPS2DLC2"
BO2_MAJ = "EP0002-BLES01717_00-CODBLOPS2PATCH09"
BO1_DLC = "EP0002-BLES01031_00-CODBLACKOPSDLC02"
LBP1_DLC = "EP9000-BCES00141_00-PLITTLEBIG000001"
LBP2_DLC = "EP9000-BCES00850_00-LBPDLCDSTRCO0001"
#: Un contenu de Naruto inventé pour les essais: le seul titre qu'une salle lit dans le
#: partage pendant la partie d'une autre (sa marque d'installation est connue).
NARUTO_DLC = "EP0700-BLES01951_00-NARUTOSTORM3DLC1"
#: Là où RPCS3 cherche une licence: dev_hdd0/home/<compte>/exdata/<content id>.rap, en
#: minuscules (unself.cpp:1491-1500, system_utils.cpp:423-447 de la 26c0f450).
EXDATA = RPCS3 / "dev_hdd0/home/00000001/exdata"


def licences(racine: Path, *noms: str, octets: bytes = bytes(range(16))) -> Path:
    """Le dossier des licences du propriétaire: un `<content id>.rap` de 16 octets par nom."""
    dossier = racine / "licences"
    dossier.mkdir(exist_ok=True)
    for nom in noms:
        (dossier / f"{nom}.rap").write_bytes(octets)
    return dossier


def recu(partage: Path, titre: str, *contenus: tuple[str, str, int]) -> Path:
    """Le reçu de l'outil d'installation (`contenus.json`): ce qu'il a installé, où, et sa DRM."""
    partage.mkdir(parents=True, exist_ok=True)
    chemin = partage / "contenus.json"
    chemin.write_text(
        json.dumps(
            {
                "format": 1,
                "titre": titre,
                "contenus": [
                    {"content_id": cid, "dossier": dossier, "drm": drm}
                    for cid, dossier, drm in contenus
                ],
            }
        )
    )
    return chemin


def contenus_du_journal(journal: list[dict]) -> list[dict]:
    return [ligne for ligne in journal if "contenus_rpcs3" in ligne]


def modes(journal: list[dict]) -> list[str]:
    return [ligne["partage_rpcs3"] for ligne in journal if "partage_rpcs3" in ligne]


def exdata(contexte) -> dict[str, bytes]:
    dossier = contexte.emplacement / EXDATA
    return {p.name: p.read_bytes() for p in sorted(dossier.iterdir())} if dossier.exists() else {}


class Licences(unittest.TestCase):
    """Les licences (`.rap`) du propriétaire, copiées dans l'emplacement à chaque départ (ADR D76).

    Un contenu payant (DRM « locale ») ne s'ouvre qu'avec la licence de son
    content ID dans dev_hdd0/home/<compte>/exdata/. La salle copie celles du
    titre du disque et des titres des contenus que le reçu du partage nomme,
    aucune autre.
    """

    def test_sans_cle_aucune_licence_et_la_salle_demarre(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            licences(racine, BO2_DLC)
            contexte = preparation(racine, titre=BO2)
            self.assertNotIn("licences", contexte.config)
            plan, journal = preparer(contexte)
            self.assertEqual(vu(plan).controllers, PS3.players)
            self.assertEqual(exdata(contexte), {})
            self.assertEqual(contenus_du_journal(journal), [])

    def test_les_licences_du_titre_sont_copiees_et_pas_celles_d_un_autre_jeu(self):
        """Black Ops II reçoit les siennes, en `.rap` minuscule et à l'octet près;
        celles de Black Ops (BLES01031) et de LittleBigPlanet 2, dans le même dossier,
        restent où elles sont."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            dossier = licences(racine, BO2_DLC, BO2_MAJ, BO1_DLC, LBP2_DLC)
            (dossier / f"{BO2_DLC}.rap").write_bytes(b"licence BO2 DLC2")
            contexte = preparation(racine, titre=BO2, licences=str(dossier))
            _plan, journal = preparer(contexte)
            self.assertEqual(
                exdata(contexte),
                {f"{BO2_DLC}.rap": b"licence BO2 DLC2", f"{BO2_MAJ}.rap": bytes(range(16))},
            )
            (ligne,) = contenus_du_journal(journal)
            self.assertEqual(ligne["licences"], 2)
            self.assertEqual(ligne["contenus_rpcs3"], [])

    def test_les_licences_des_contenus_d_un_autre_titre_que_le_recu_nomme(self):
        """LittleBigPlanet GOTY (BCES00611) porte les contenus de l'édition standard
        (BCES00141): le reçu de son partage les nomme, leurs licences viennent. Celles
        de LittleBigPlanet 2 non. Sans reçu, aucune: le jumeau agit sur le même dossier."""
        for avec_recu in (True, False):
            with self.subTest(recu=avec_recu), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                dossier = licences(racine, LBP1_DLC, LBP2_DLC)
                contexte = preparation(racine, titre="bces00611", licences=str(dossier))
                if avec_recu:
                    recu(partage(contexte), "BCES00611", (LBP1_DLC, "BCES00141DLC0", 2))
                preparer(contexte)
                attendu = [f"{LBP1_DLC}.rap"] if avec_recu else []
                self.assertEqual(sorted(exdata(contexte)), attendu)

    def test_une_licence_d_hier_est_remplacee_par_celle_du_dossier(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            dossier = licences(racine, BO2_DLC, octets=b"licence du jour!")
            contexte = preparation(racine, titre=BO2, licences=str(dossier))
            ancienne = contexte.emplacement / EXDATA / f"{BO2_DLC}.rap"
            ancienne.parent.mkdir(parents=True)
            ancienne.write_bytes(b"licence d'hier!!")
            preparer(contexte)
            self.assertEqual(ancienne.read_bytes(), b"licence du jour!")

    def test_un_fichier_hors_forme_dans_le_dossier_refuse_avant_toute_commande(self):
        """Le dossier ne tient que des `<content id>.rap` de 16 octets: autre chose est
        refusé par son nom, avant toute commande ni copie, et rien n'est écrit."""
        for nom, faire in (
            ("README.md", lambda d: (d / "README.md").write_text("notes")),
            (f"{BO2_DLC}.RAP", lambda d: (d / f"{BO2_DLC}.RAP").write_bytes(bytes(16))),
            (
                "EP0002-BLES01717_00-COURT.rap",
                lambda d: (d / "EP0002-BLES01717_00-COURT.rap").write_bytes(bytes(16)),
            ),
            (f"{BO2_MAJ}.rap", lambda d: (d / f"{BO2_MAJ}.rap").write_bytes(bytes(15))),
            ("sous-dossier", lambda d: (d / "sous-dossier").mkdir()),
            (f"{BO2_MAJ}.rap", lambda d: (d / f"{BO2_MAJ}.rap").symlink_to(d.parent / "hote.rap")),
        ):
            with self.subTest(fichier=nom), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                (racine / "hote.rap").write_bytes(bytes(16))
                dossier = licences(racine, BO2_DLC)
                faire(dossier)
                config = {**essai.reglages_essai(racine, FICHE), "licences": str(dossier)}
                (racine / "bo2.iso").write_bytes(essai.disque("BLES01717"))
                with contextlib.redirect_stderr(io.StringIO()):
                    erreur, appels, servis, copies = commun.lancer_sans_commande(
                        "ps3", VARIABLE, racine, config, "bo2.iso", BO2
                    )
                self.assertTrue((erreur or "").startswith("ValueError"), erreur)
                self.assertIn(nom, erreur)
                self.assertEqual((appels, servis, copies), ([], [], []))
                self.assertEqual(list(racine.rglob("exdata")), [])

    def test_le_dossier_des_licences_absent_vide_ou_lien_est_refuse(self):
        for nom in ("absent", "texte vide", "lien", "fichier"):
            with self.subTest(dossier=nom), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                vrai = licences(racine, BO2_DLC)
                valeur = {
                    "absent": str(racine / "nulle-part"),
                    "texte vide": "",
                    "lien": str(racine / "lien-licences"),
                    "fichier": str(vrai / f"{BO2_DLC}.rap"),
                }[nom]
                (racine / "lien-licences").symlink_to(vrai)
                config = {**essai.reglages_essai(racine, FICHE), "licences": valeur}
                (racine / "bo2.iso").write_bytes(essai.disque("BLES01717"))
                with contextlib.redirect_stderr(io.StringIO()):
                    erreur, appels, servis, copies = commun.lancer_sans_commande(
                        "ps3", VARIABLE, racine, config, "bo2.iso", BO2
                    )
                self.assertTrue((erreur or "").startswith("ValueError"), erreur)
                self.assertIn("licences", erreur)
                self.assertEqual((appels, servis, copies), ([], [], []))

    def test_un_lien_dans_exdata_n_est_jamais_suivi(self):
        """D36: le conteneur écrit dev_hdd0/home de son emplacement. Un lien à la place
        d'exdata, ou d'une licence, est refusé et laissé où il est; l'hôte n'écrit rien."""
        for lieu in ("exdata", "licence"):
            with self.subTest(lien=lieu), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                dossier = licences(racine, BO2_DLC)
                contexte = preparation(racine, titre=BO2, licences=str(dossier))
                ailleurs = racine / "ailleurs"
                ailleurs.mkdir()
                hote = ailleurs / "hote"
                hote.write_bytes(b"fichier de l'hote")
                chemin = contexte.emplacement / EXDATA
                if lieu == "exdata":
                    chemin.parent.mkdir(parents=True)
                    chemin.symlink_to(ailleurs)
                else:
                    chemin.mkdir(parents=True)
                    chemin = chemin / f"{BO2_DLC}.rap"
                    chemin.symlink_to(hote)
                with self.assertRaisesRegex(OSError, "aucun lien"):
                    preparer(contexte)
                self.assertEqual(sorted(p.name for p in ailleurs.iterdir()), ["hote"])
                self.assertEqual(hote.read_bytes(), b"fichier de l'hote")
                self.assertTrue(chemin.is_symlink())


class Contenus(unittest.TestCase):
    """Le reçu des contenus installés dans le partage (`contenus.json`, ADR D76)."""

    def test_l_ecrivain_dit_au_journal_les_contenus_qu_il_voit(self):
        """Une ligne pour le journal du worker, comme `partage_rpcs3`: les content ID du
        reçu, si la salle les voit, combien de licences sont venues, et le contenu payant
        qui n'a pas la sienne (ici la mise à jour est gratuite, DLC2 a sa licence, DLC3 non)."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            dossier = licences(racine, BO2_DLC)
            contexte = preparation(racine, titre=BO2, licences=str(dossier))
            recu(
                partage(contexte),
                "BLES01717",
                (BO2_MAJ, "BLES01717", 3),
                (BO2_DLC, "BLES01717", 2),
                ("EP0002-BLES01717_00-CODBLACKOPS2DLC3", "BLES01717", 2),
            )
            _plan, journal = preparer(contexte)
            self.assertEqual(modes(journal), ["ecriture"])
            self.assertEqual(
                contenus_du_journal(journal),
                [
                    {
                        "contenus_rpcs3": [
                            BO2_MAJ,
                            BO2_DLC,
                            "EP0002-BLES01717_00-CODBLACKOPS2DLC3",
                        ],
                        "dossiers": ["BLES01717"],
                        "vus": True,
                        "relies": [],
                        "licences": 1,
                        "sans_licence": ["EP0002-BLES01717_00-CODBLACKOPS2DLC3"],
                    }
                ],
            )

    def test_une_salle_qui_lit_relie_aussi_les_dossiers_du_recu_et_eux_seuls(self):
        """Pendant la partie d'une autre salle, Naruto lit son installation achevée ET le
        dossier que le reçu nomme (un contenu s'installe dans le dossier que son paquet
        nomme, BCES00141DLC0 pour LittleBigPlanet). Un dossier du partage que le reçu ne
        nomme pas n'est pas relié: le jumeau est dans le même partage."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami")
            dossier = partage(contexte)
            installer(dossier)
            dlc = dossier / "game/BLES01951DLC0"
            (dlc / "USRDIR").mkdir(parents=True)
            (dlc / "PARAM.SFO").write_bytes(b"PSF\x00 du contenu")
            (dlc / "USRDIR/costume.edat").write_bytes(b"NPD")
            etranger = dossier / "game/NPEB00001"
            etranger.mkdir()
            (etranger / "PARAM.SFO").write_bytes(b"PSF\x00 d'un autre")
            recu(dossier, "BLES01951", (NARUTO_DLC, "BLES01951DLC0", 2))
            with autre_salle(dossier):
                avant = arbre(dossier)
                plan, journal = preparer(contexte)
                apres = arbre(dossier)
            self.assertEqual(modes(journal), ["lecture"])
            jeu = contexte.emplacement / RPCS3 / "dev_hdd0/game"
            self.assertEqual(sorted(os.listdir(jeu)), ["BLES01951", "BLES01951DLC0"])
            self.assertEqual(
                {
                    nom: os.readlink(jeu / "BLES01951DLC0" / nom)
                    for nom in os.listdir(jeu / "BLES01951DLC0")
                },
                {
                    "PARAM.SFO": f"{LECTURE}/BLES01951DLC0/PARAM.SFO",
                    "USRDIR": f"{LECTURE}/BLES01951DLC0/USRDIR",
                },
            )
            self.assertEqual(
                apres,
                avec_le_verrou_des_lecteurs(avant),
                "la salle lectrice n'écrit rien dans le partage",
            )
            self.assertEqual(
                [m for m in montes(plan) if PARTAGE in m],
                lus(dossier, "BLES01951", "BLES01951DLC0"),
            )
            (ligne,) = contenus_du_journal(journal)
            self.assertEqual(ligne["vus"], True)
            self.assertEqual(ligne["dossiers"], ["BLES01951DLC0"])
            self.assertEqual(ligne["relies"], ["BLES01951DLC0"])

    def test_une_lecture_d_hier_hors_du_recu_part(self):
        """Un dossier qu'une lecture d'hier a composé pour un contenu que le reçu ne
        nomme plus (retiré par le propriétaire) part, comme celui du titre."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami")
            dossier = partage(contexte)
            installer(dossier)
            hier = contexte.emplacement / RPCS3 / "dev_hdd0/game/BLES01951DLC0"
            hier.mkdir(parents=True)
            (hier / "PARAM.SFO").symlink_to(f"{LECTURE}/BLES01951DLC0/PARAM.SFO")
            with autre_salle(dossier):
                _plan, journal = preparer(contexte)
            self.assertEqual(modes(journal), ["lecture"])
            self.assertFalse(hier.exists() or hier.is_symlink())
            self.assertEqual(contenus_du_journal(journal), [])

    def test_en_prive_les_dossiers_lus_hier_partent_et_rien_n_est_vu(self):
        """Une installation inachevée se joue en privé: les liens d'hier vers le
        partage, titre et contenus, n'ont plus rien au bout et partent. Le partage ne
        tient pas le dossier BLES01951DLC0 que le reçu nomme: rien ne se relie, et la
        ligne dit que la salle ne voit pas les contenus du reçu (le jumeau où il le
        tient: PriveAvecContenus)."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami")
            dossier = partage(contexte)
            installer(dossier, achevee=False)
            recu(dossier, "BLES01951", (NARUTO_DLC, "BLES01951DLC0", 3))
            hier = contexte.emplacement / RPCS3 / "dev_hdd0/game/BLES01951DLC0"
            hier.mkdir(parents=True)
            (hier / "PARAM.SFO").symlink_to(f"{LECTURE}/BLES01951DLC0/PARAM.SFO")
            with autre_salle(dossier):
                _plan, journal = preparer(contexte)
            self.assertEqual(modes(journal), ["prive"])
            self.assertFalse(hier.exists() or hier.is_symlink())
            (ligne,) = contenus_du_journal(journal)
            self.assertEqual(ligne["vus"], False)
            self.assertEqual(ligne["contenus_rpcs3"], [NARUTO_DLC])

    def test_un_dossier_du_recu_qui_est_un_lien_dans_le_partage_n_est_pas_relie(self):
        """Une salle qui écrit le partage peut y poser un lien: il n'est ni suivi ni
        relié, la salle joue en privé et dit pourquoi."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami")
            dossier = partage(contexte)
            installer(dossier)
            ailleurs = racine / "ailleurs"
            ailleurs.mkdir()
            (dossier / "game/BLES01951DLC0").symlink_to(ailleurs)
            recu(dossier, "BLES01951", (NARUTO_DLC, "BLES01951DLC0", 2))
            with autre_salle(dossier):
                plan, journal = preparer(contexte)
            self.assertEqual(modes(journal), ["prive"])
            # La raison une fois: les autres dossiers du reçu ne se relient pas non plus.
            self.assertEqual(
                journal[0]["raison"],
                "le contenu BLES01951DLC0 que le reçu nomme n'est pas un dossier du partage",
            )
            self.assertEqual([m for m in montes(plan) if PARTAGE in m], [])
            self.assertFalse(
                (contexte.emplacement / RPCS3 / "dev_hdd0/game/BLES01951DLC0").exists()
            )

    def test_un_recu_hors_forme_refuse_la_salle_avant_toute_commande(self):
        """Le reçu vient de l'outil de l'hôte: un chemin en `..`, une barre, un content ID
        hors forme, un dossier qui ne commence pas par le titre du contenu, le contenu
        d'un jeu que le titre ne déclare pas, ou le reçu d'un autre titre, et la salle
        refuse, avant toute commande."""
        for nom, titre, contenu in (
            ("..", "BLES01717", (BO2_DLC, "..", 2)),
            ("../x", "BLES01717", (BO2_DLC, "../BLES01717", 2)),
            ("barre", "BLES01717", (BO2_DLC, "BLES01717/USRDIR", 2)),
            ("content id", "BLES01717", ("EP0002-BLES01717-DLC", "BLES01717", 2)),
            ("dossier d'un autre titre", "BLES01717", (BO2_DLC, "BCES00141DLC0", 2)),
            ("jeu non déclaré", "BLES01717", (BO1_DLC, "BLES01031", 2)),
            ("autre titre", "BLUS30001", (BO2_DLC, "BLES01717", 2)),
            ("drm en texte", "BLES01717", (BO2_DLC, "BLES01717", "2")),
        ):
            with self.subTest(recu=nom), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                config = essai.reglages_essai(racine, FICHE)
                (racine / "bo2.iso").write_bytes(essai.disque("BLES01717"))
                recu(racine / "state" / BO2 / PARTAGE, titre, contenu)
                with contextlib.redirect_stderr(io.StringIO()):
                    erreur, appels, servis, copies = commun.lancer_sans_commande(
                        "ps3", VARIABLE, racine, config, "bo2.iso", BO2
                    )
                self.assertTrue((erreur or "").startswith("ValueError"), erreur)
                self.assertIn("contenus.json", erreur)
                self.assertEqual((appels, servis, copies), ([], [], []))
                self.assertEqual(list(racine.rglob("ecrivain.lock")), [])

    def test_jumeau_le_meme_recu_bien_forme_va_jusqu_a_serve(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = essai.reglages_essai(racine, FICHE)
            (racine / "bo2.iso").write_bytes(essai.disque("BLES01717"))
            recu(racine / "state" / BO2 / PARTAGE, "BLES01717", (BO2_DLC, "BLES01717", 2))
            with contextlib.redirect_stderr(io.StringIO()):
                erreur, appels, servis, _copies = commun.lancer_sans_commande(
                    "ps3", VARIABLE, racine, config, "bo2.iso", BO2
                )
            self.assertIsNone(erreur)
            self.assertEqual(appels, [])
            self.assertEqual(len(servis), 1)

    def test_un_lien_a_la_place_du_recu_est_refuse(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, titre=BO2)
            ailleurs = racine / "ailleurs.json"
            ailleurs.write_text(json.dumps({"format": 1, "titre": "BLES01717", "contenus": []}))
            partage(contexte).mkdir()
            (partage(contexte) / "contenus.json").symlink_to(ailleurs)
            with self.assertRaisesRegex(OSError, "aucun lien"):
                preparer(contexte)


#: Les trois LittleBigPlanet de la bibliothèque, qui s'installent au premier lancement
#: (labo reglages-ps3, 4 décembre 2026) et n'ont pas de marque d'installation connue.
LBP1 = "bces00611"
LBP2 = "bces00850"
LBP3 = "bces01663"
#: Deux autres contenus de LittleBigPlanet 2, inventés à la forme de Sony: l'un dans le
#: dossier du titre (31 des 40 paquets du propriétaire y vont), l'autre dans un dossier de
#: joueur, ce qu'aucun paquet du propriétaire ne fait.
LBP2_DANS_LE_TITRE = "EP9000-BCES00850_00-LBP2COSTUME00031"
LBP2_JOUEUR = "EP9000-BCES00850_00-LBP2JOUEUR000001"
#: La raison qu'une salle lectrice d'un titre qui n'écrit rien donne au journal.
LECTURE_SANS_MARQUE = (
    "une autre salle écrit le partage: ce jeu n'écrit rien dans dev_hdd0/game, "
    "il se lit sans marque d'installation"
)
#: Celle d'un titre sans marque connue, joué en privé pendant la partie d'une autre salle.
SANS_MARQUE = "une autre salle écrit le partage et ce titre n'a pas de marque d'installation connue"
#: Ce que la raison d'une salle privée ajoute quand elle relie des dossiers du reçu.
RELIES_EN_PRIVE = "; les dossiers du reçu hors de celui du titre sont lus en lecture seule"
#: La raison d'une salle d'un LittleBigPlanet qui lit le partage dans la disposition C, et le
#: début de celle qui ne la prend pas (ADR D77, 5 décembre 2026, la nuit).
LU_EN_C = (
    "une autre salle écrit le partage: son installation à jour est lue dans la "
    "disposition C, USRDIR/output privé et USRDIR/EBOOT.BIN copié"
)
SANS_C = "une autre salle écrit le partage et la disposition C n'est pas prise: "
#: Pourquoi un partage où l'outil seul a installé, ou que le jeu n'a pas fini d'installer,
#: ne donne pas la disposition C.
PAS_DE_HASH = "pas de USRDIR/hash.dat: l'installation du jeu n'est pas dans le partage"


def dossier_de_jeu(dossier: Path, *fichiers: str) -> Path:
    """Un dossier de dev_hdd0/game: son PARAM.SFO, puis chaque fichier nommé."""
    for nom in ("PARAM.SFO", *fichiers):
        (dossier / nom).parent.mkdir(parents=True, exist_ok=True)
        (dossier / nom).write_bytes(f"{dossier.name}/{nom}".encode())
    return dossier


def ce_que_rpcs3_cree(partage: Path) -> None:
    """Ce que RPCS3 crée dans dev_hdd0/game à chaque démarrage, quel que soit le jeu: le
    dossier de ses verrous et TEST12345 (partages de Black Ops II et de SSX, 4 décembre).
    Le nom du premier commence par un dollar pleine chasse (U+FF04), tel quel."""
    (partage / "game/\uff04locks").mkdir(parents=True)
    dossier_de_jeu(partage / "game/TEST12345", "USRDIR/.keep")


def contenu_de_black_ops_ii(partage: Path) -> Path:
    """Le dossier BLES01717 tel que l'outil des contenus le laisse (labo contenus-ps3 du
    4 décembre 2026, contenu DLC2): le jeu lui-même n'y écrit jamais rien."""
    return dossier_de_jeu(
        partage / "game/BLES01717",
        "ICON0.PNG",
        "PS3LOGO.DAT",
        "USRDIR/dlc2.edat",
        "USRDIR/dlc2/carte.ff",
    )


def partage_de_littlebigplanet_2(partage: Path) -> None:
    """Le partage de LittleBigPlanet 2 après une partie (labo reglages-ps3) et l'outil:
    l'installation du jeu dans BCES00850, son cache par joueur BCES00850_USER1, le
    dossier NPEA00243 que RPCS3 installe depuis PS3_EXTRA du disque, et un contenu de
    l'outil dans BCES00850DLC0."""
    ce_que_rpcs3_cree(partage)
    dossier_de_jeu(partage / "game/BCES00850", "USRDIR/data.farc", "USRDIR/output/dl")
    dossier_de_jeu(partage / "game/BCES00850_USER1", "USRDIR/bigfart1")
    dossier_de_jeu(partage / "game/NPEA00243", "USRDIR/.keep")
    dossier_de_jeu(partage / "game/BCES00850DLC0", "USRDIR/costume.edat")


def jeu_de(contexte) -> Path:
    return contexte.emplacement / RPCS3 / "dev_hdd0/game"


def liens(dossier: Path) -> dict[str, str]:
    return {nom: os.readlink(dossier / nom) for nom in sorted(os.listdir(dossier))}


class LectureSansMarque(unittest.TestCase):
    """Black Ops II et SSX n'écrivent rien dans dev_hdd0/game: une salle qui arrive pendant
    la partie d'une autre lit leur partage sans marque d'installation (ADR D73 amendé)."""

    def test_black_ops_ii_pendant_une_autre_partie_lit_le_dossier_que_le_recu_nomme(self):
        """La demande du propriétaire, 5 décembre 2026: la deuxième salle de Black Ops II
        voit les contenus que l'outil a installés dans BLES01717. Liens entrée par
        entrée, partage en lecture seule, caches de l'emplacement."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            dossier = licences(racine, BO2_DLC)
            contexte = preparation(racine, choix="joueur-ami", titre=BO2, licences=str(dossier))
            partage_bo2 = partage(contexte)
            ce_que_rpcs3_cree(partage_bo2)
            jeu = contenu_de_black_ops_ii(partage_bo2)
            recu(partage_bo2, "BLES01717", (BO2_MAJ, "BLES01717", 3), (BO2_DLC, "BLES01717", 2))
            with autre_salle(partage_bo2):
                avant = arbre(partage_bo2)
                plan, journal = preparer(contexte)
                apres = arbre(partage_bo2)
            self.assertEqual(modes(journal), ["lecture"])
            self.assertEqual(journal[0]["raison"], LECTURE_SANS_MARQUE)
            self.assertEqual(
                [m for m in montes(plan) if PARTAGE in m], lus(partage_bo2, "BLES01717")
            )
            self.assertFalse(
                any(m.split(":")[1] in (JEU, CACHE, MESA) for m in montes(plan)), montes(plan)
            )
            self.assertEqual(sorted(os.listdir(jeu_de(contexte))), ["BLES01717"])
            self.assertEqual(
                liens(jeu_de(contexte) / "BLES01717"),
                {nom: f"{LECTURE}/BLES01717/{nom}" for nom in sorted(os.listdir(jeu))},
            )
            self.assertEqual(
                apres,
                avec_le_verrou_des_lecteurs(avant),
                "la salle lectrice n'écrit rien dans le partage",
            )
            (ligne,) = contenus_du_journal(journal)
            self.assertEqual((ligne["relies"], ligne["vus"]), (["BLES01717"], True))
            self.assertEqual(exdata(contexte), {f"{BO2_DLC}.rap": bytes(range(16))})

    def test_jumeau_un_dossier_du_titre_que_le_recu_ne_nomme_pas_se_joue_en_prive(self):
        """Le même dossier BLES01717 dans le partage: nommé par le reçu, il se lit; sans
        entrée du reçu, quelque chose d'autre que l'outil l'a écrit, et la salle joue en
        privé comme avant, sans rien monter ni relier, et le dit."""
        for nomme in (True, False):
            with self.subTest(nomme=nomme), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                contexte = preparation(racine, choix="joueur-ami", titre=BO2)
                partage_bo2 = partage(contexte)
                ce_que_rpcs3_cree(partage_bo2)
                contenu_de_black_ops_ii(partage_bo2)
                if nomme:
                    recu(partage_bo2, "BLES01717", (BO2_DLC, "BLES01717", 2))
                else:
                    recu(partage_bo2, "BLES01717")
                with autre_salle(partage_bo2):
                    plan, journal = preparer(contexte)
                titre = jeu_de(contexte) / "BLES01717"
                if nomme:
                    self.assertEqual(modes(journal), ["lecture"])
                    self.assertTrue(titre.is_dir() and liens(titre))
                    self.assertEqual(len([m for m in montes(plan) if PARTAGE in m]), 1)
                    continue
                self.assertEqual(modes(journal), ["prive"])
                self.assertIn("BLES01717", journal[0]["raison"])
                self.assertIn("reçu", journal[0]["raison"])
                self.assertEqual([m for m in montes(plan) if PARTAGE in m], [])
                self.assertFalse(titre.exists() or titre.is_symlink())

    def test_sans_dossier_du_titre_black_ops_ii_et_ssx_se_lisent_un_titre_inconnu_non(self):
        """Le partage tel qu'une partie le laisse, sans reçu: Black Ops II et SSX se lisent
        (rien à relier), un titre absent de la table et sans marque se joue en privé."""
        for titre, mode in ((BO2, "lecture"), (SSX, "lecture"), ("blus30001", "prive")):
            with self.subTest(titre=titre), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                contexte = preparation(racine, choix="joueur-ami", titre=titre)
                partage_du_titre = partage(contexte)
                ce_que_rpcs3_cree(partage_du_titre)
                with autre_salle(partage_du_titre):
                    plan, journal = preparer(contexte)
                self.assertEqual(modes(journal), [mode])
                self.assertEqual(
                    journal[0]["raison"], LECTURE_SANS_MARQUE if mode == "lecture" else SANS_MARQUE
                )
                # Rien à relier, donc rien de monté, même en lecture (ADR D73, troisième
                # amendement): une salle ne voit du partage que les dossiers qu'elle relie.
                self.assertEqual([m for m in montes(plan) if PARTAGE in m], [])
                jeu = jeu_de(contexte)
                self.assertEqual(sorted(os.listdir(jeu)) if jeu.exists() else [], [])

    def test_sans_vrai_dossier_game_dans_le_partage_rien_n_est_monte(self):
        """L'autre salle vient de prendre le verrou et n'a pas encore créé game, ou game
        est un lien: Docker créerait le premier sous root et suivrait le second sur
        l'hôte. La salle joue en privé, sans montage. Le jumeau, un vrai dossier game,
        est l'essai précédent."""
        for cas in ("absent", "lien"):
            with self.subTest(game=cas), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                contexte = preparation(racine, choix="joueur-ami", titre=BO2)
                partage_bo2 = partage(contexte)
                partage_bo2.mkdir(parents=True)
                if cas == "lien":
                    ailleurs = racine / "ailleurs"
                    ailleurs.mkdir()
                    (partage_bo2 / "game").symlink_to(ailleurs)
                with autre_salle(partage_bo2):
                    plan, journal = preparer(contexte)
                self.assertEqual(modes(journal), ["prive"])
                self.assertEqual(
                    journal[0]["raison"],
                    "une autre salle écrit le partage, et son dossier game n'est pas un dossier",
                )
                self.assertEqual([m for m in montes(plan) if PARTAGE in m], [])


class PriveAvecContenus(unittest.TestCase):
    """Un titre qui s'installe en jeu sans marque connue se joue en privé pendant la
    partie d'une autre salle, mais les dossiers du reçu hors de celui du titre (et hors
    des dossiers par joueur) se lisent: un contenu y arrive aussi (ADR D76 amendé)."""

    def preparer_lbp2(self, racine: Path, *contenus: tuple[str, str, int]):
        contexte = preparation(racine, choix="joueur-ami", titre=LBP2)
        partage_lbp2 = partage(contexte)
        partage_de_littlebigplanet_2(partage_lbp2)
        recu(partage_lbp2, "BCES00850", *contenus)
        with autre_salle(partage_lbp2):
            avant = arbre(partage_lbp2)
            plan, journal = preparer(contexte)
            self.assertEqual(
                arbre(partage_lbp2),
                avec_le_verrou_des_lecteurs(avant),
                "rien n'est écrit dans le partage",
            )
        return contexte, plan, journal

    def test_littlebigplanet_2_en_prive_relie_ses_contenus_hors_du_dossier_du_titre(self):
        """BCES00850DLC0 se relie; BCES00850, le dossier du titre, reste à l'emplacement
        (le jeu y installe et y écrit USRDIR/output/dl à chaque départ); BCES00850_USER1 et
        NPEA00243, que le reçu ne nomme pas, ne se relient pas. Les 9 contenus de
        LittleBigPlanet 2 en production vont tous dans BCES00850DLC0; un reçu qui a aussi
        des paquets au dossier du titre passe par la copie privée (CopiePrivee)."""
        with tempfile.TemporaryDirectory() as temporaire:
            contexte, plan, journal = self.preparer_lbp2(
                Path(temporaire), (LBP2_DLC, "BCES00850DLC0", 2)
            )
            self.assertEqual(modes(journal), ["prive"])
            self.assertEqual(journal[0]["raison"], SANS_C + PAS_DE_HASH + RELIES_EN_PRIVE)
            dossier = partage(contexte)
            self.assertEqual(
                [m for m in montes(plan) if PARTAGE in m], lus(dossier, "BCES00850DLC0")
            )
            self.assertFalse(
                any(m.split(":")[1] in (JEU, CACHE, MESA) for m in montes(plan)), montes(plan)
            )
            self.assertEqual(sorted(os.listdir(jeu_de(contexte))), ["BCES00850DLC0"])
            self.assertEqual(
                liens(jeu_de(contexte) / "BCES00850DLC0"),
                {
                    "PARAM.SFO": f"{LECTURE}/BCES00850DLC0/PARAM.SFO",
                    "USRDIR": f"{LECTURE}/BCES00850DLC0/USRDIR",
                },
            )
            (ligne,) = contenus_du_journal(journal)
            self.assertEqual(ligne["dossiers"], ["BCES00850DLC0"])
            self.assertEqual((ligne["relies"], ligne["vus"]), (["BCES00850DLC0"], True))

    def test_jumeau_sans_dossier_hors_du_titre_rien_n_est_monte_ni_relie(self):
        """Le même partage, un reçu qui ne nomme que le dossier du titre (un costume, avec
        son historique): rien à relier, aucun montage du partage; le costume vient par la
        copie privée."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = contexte_lbp2(racine)
            partage_de_littlebigplanet_2(partage(contexte))
            outil(contexte, essai.paquet(racine / "costume.pkg", LBP2_DANS_LE_TITRE))
            plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
            self.assertIsNone(erreur)
            self.assertEqual(modes(journal), ["prive"])
            self.assertEqual(journal[0]["raison"], SANS_C + PAS_DE_HASH)
            self.assertEqual([m for m in montes(plan) if PARTAGE in m], [])
            self.assertEqual(sorted(os.listdir(jeu_de(contexte))), ["BCES00850"])
            self.assertFalse(any(p.is_symlink() for p in jeu_de(contexte).rglob("*")))
            (ligne,) = contenus_du_journal(journal)
            self.assertEqual((ligne["relies"], ligne["vus"]), ([], True))

    def test_un_dossier_par_joueur_que_le_recu_nommerait_ne_se_relie_pas(self):
        """BCES00850_USER1 est le cache que le jeu écrit pour chaque joueur à chaque partie
        (bigfart, littlefart): nommé par un reçu, il ne se relie pas. Le jumeau: le même
        contenu dans un dossier qui n'est pas celui d'un joueur se relie."""
        for dossier, relie in (("BCES00850_USER1", False), ("BCES00850DLC0", True)):
            with self.subTest(dossier=dossier), tempfile.TemporaryDirectory() as temporaire:
                contexte, _plan, journal = self.preparer_lbp2(
                    Path(temporaire), (LBP2_JOUEUR, dossier, 2)
                )
                self.assertEqual(modes(journal), ["prive"])
                self.assertEqual((jeu_de(contexte) / dossier).is_dir(), relie)
                (ligne,) = contenus_du_journal(journal)
                self.assertEqual(ligne["relies"], [dossier] if relie else [])

    def test_littlebigplanet_goty_voit_en_prive_tous_les_contenus_de_l_edition_standard(self):
        """Les 49 contenus de LittleBigPlanet vont dans BCES00141DLC0, hors du dossier du
        disque (BCES00611): la salle privée les voit tous. BCES00141_USER1, le cache par
        joueur que la GOTY écrit au titre de l'édition standard, ne se relie pas."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami", titre=LBP1)
            partage_lbp1 = partage(contexte)
            ce_que_rpcs3_cree(partage_lbp1)
            dossier_de_jeu(partage_lbp1 / "game/BCES00611", "USRDIR/data.farc")
            dossier_de_jeu(partage_lbp1 / "game/BCES00141_USER1", "USRDIR/bigfart1")
            dossier_de_jeu(partage_lbp1 / "game/BCES00141DLC0", "USRDIR/kratos.edat")
            recu(partage_lbp1, "BCES00611", (LBP1_DLC, "BCES00141DLC0", 2))
            with autre_salle(partage_lbp1):
                _plan, journal = preparer(contexte)
            self.assertEqual(modes(journal), ["prive"])
            jeu = jeu_de(contexte)
            self.assertEqual(sorted(os.listdir(jeu)) if jeu.exists() else [], ["BCES00141DLC0"])
            (ligne,) = contenus_du_journal(journal)
            self.assertEqual((ligne["relies"], ligne["vus"]), (["BCES00141DLC0"], True))

    def test_l_installation_propre_de_l_emplacement_reste_et_les_contenus_se_relient(self):
        """L'emplacement a joué en privé hier: son installation de BCES00850 reste telle
        quelle, et le contenu du reçu s'ajoute à côté."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami", titre=LBP2)
            propre = dossier_de_jeu(jeu_de(contexte) / "BCES00850", "USRDIR/data.farc")
            avant = arbre(propre)
            partage_lbp2 = partage(contexte)
            partage_de_littlebigplanet_2(partage_lbp2)
            recu(partage_lbp2, "BCES00850", (LBP2_DLC, "BCES00850DLC0", 2))
            with autre_salle(partage_lbp2):
                _plan, journal = preparer(contexte)
            self.assertEqual(modes(journal), ["prive"])
            self.assertEqual(arbre(propre), avant)
            self.assertEqual(sorted(os.listdir(jeu_de(contexte))), ["BCES00850", "BCES00850DLC0"])

    def test_naruto_avec_sa_propre_installation_garde_le_titre_et_relie_le_contenu(self):
        """L'installation de Naruto est achevée dans le partage, mais l'emplacement a la
        sienne: la lecture est refusée pour le titre seul, et le contenu du reçu se
        relie quand même à côté de l'installation propre, qui ne change pas."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami")
            dossier = partage(contexte)
            installer(dossier)
            dossier_de_jeu(dossier / "game/BLES01951DLC0", "USRDIR/costume.edat")
            recu(dossier, "BLES01951", (NARUTO_DLC, "BLES01951DLC0", 3))
            propre = installer(contexte.emplacement / RPCS3 / "dev_hdd0")
            avant = arbre(propre)
            with autre_salle(dossier):
                plan, journal = preparer(contexte)
            self.assertEqual(modes(journal), ["prive"])
            self.assertEqual(
                journal[0]["raison"],
                "l'emplacement a sa propre installation de ce titre" + RELIES_EN_PRIVE,
            )
            self.assertEqual(arbre(propre), avant)
            self.assertEqual(sorted(os.listdir(jeu_de(contexte))), ["BLES01951", "BLES01951DLC0"])
            self.assertTrue((jeu_de(contexte) / "BLES01951DLC0/USRDIR").is_symlink())
            self.assertEqual(
                [m for m in montes(plan) if PARTAGE in m], lus(dossier, "BLES01951DLC0")
            )

    def test_une_installation_inachevee_se_joue_en_prive_avec_les_contenus_du_recu(self):
        """Naruto pendant une installation dans l'autre salle: son dossier lu hier part
        (ses liens n'auraient plus rien au bout), le dossier du contenu se relie."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami")
            dossier = partage(contexte)
            installer(dossier, achevee=False)
            dossier_de_jeu(dossier / "game/BLES01951DLC0", "USRDIR/costume.edat")
            recu(dossier, "BLES01951", (NARUTO_DLC, "BLES01951DLC0", 3))
            hier = jeu_de(contexte) / "BLES01951"
            hier.mkdir(parents=True)
            (hier / "PARAM.SFO").symlink_to(f"{LECTURE}/BLES01951/PARAM.SFO")
            with autre_salle(dossier):
                plan, journal = preparer(contexte)
            self.assertEqual(modes(journal), ["prive"])
            self.assertTrue(journal[0]["raison"].endswith(RELIES_EN_PRIVE), journal[0])
            self.assertFalse(hier.exists() or hier.is_symlink())
            self.assertEqual(sorted(os.listdir(jeu_de(contexte))), ["BLES01951DLC0"])
            self.assertEqual(
                [m for m in montes(plan) if PARTAGE in m], lus(dossier, "BLES01951DLC0")
            )

    def test_un_contenu_qui_ne_se_relie_pas_laisse_la_salle_en_prive_sans_montage(self):
        """BCES00850DLC0 est un lien dans le partage: rien n'est relié ni monté, et la
        raison dit lequel."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami", titre=LBP2)
            partage_lbp2 = partage(contexte)
            partage_de_littlebigplanet_2(partage_lbp2)
            shutil.rmtree(partage_lbp2 / "game/BCES00850DLC0")
            ailleurs = racine / "ailleurs"
            dossier_de_jeu(ailleurs, "USRDIR/costume.edat")
            (partage_lbp2 / "game/BCES00850DLC0").symlink_to(ailleurs)
            recu(partage_lbp2, "BCES00850", (LBP2_DLC, "BCES00850DLC0", 2))
            with autre_salle(partage_lbp2):
                plan, journal = preparer(contexte)
            self.assertEqual(modes(journal), ["prive"])
            self.assertTrue(journal[0]["raison"].startswith(SANS_C + PAS_DE_HASH), journal[0])
            self.assertIn("BCES00850DLC0", journal[0]["raison"])
            self.assertEqual([m for m in montes(plan) if PARTAGE in m], [])
            jeu = jeu_de(contexte)
            self.assertEqual(sorted(os.listdir(jeu)) if jeu.exists() else [], [])


def personnels_du_journal(journal: list[dict]) -> list[dict]:
    return [ligne for ligne in journal if "personnels_rpcs3" in ligne]


def prets_du_journal(journal: list[dict]) -> list[dict]:
    return [ligne for ligne in journal if "prets_rendus_rpcs3" in ligne]


#: Le registre des dossiers prêtés au partage, à sa racine (ADR D73, troisième amendement).
PRETS = "prets.json"


def demarrer(plan):
    """Ce que `serve` fait du plan juste avant ses conteneurs: un plan différé se calcule
    là (moteurs/socle/salle.py). La salle qui écrit y prête les dossiers de la personne."""
    return plan() if callable(plan) else plan


def sauvegarder(slot: Path) -> tuple[Path | None, list[dict]]:
    """`backup` comme le socle l'appelle, et les lignes qu'il écrit pour le journal du worker."""
    sortie = io.StringIO()
    with contextlib.redirect_stderr(sortie):
        copie = adaptateur.backup(slot)
    return copie, [json.loads(ligne) for ligne in sortie.getvalue().splitlines()]


def a_soi(contexte, nom: str = "BCES00850_USER1") -> Path:
    """Le dossier qu'une personne a déjà dans son emplacement, comme LittleBigPlanet 2
    l'écrit (labo reglages-ps3): PARAM.SFO, ICON0.PNG et ses caches dans USRDIR."""
    return dossier_de_jeu(jeu_de(contexte) / nom, "ICON0.PNG", "USRDIR/littlefart3")


class DossiersDUnePersonne(unittest.TestCase):
    """Ce que LittleBigPlanet écrit pour une personne, <titre>_USER1 dans dev_hdd0/game, vit
    dans son emplacement, jamais dans le partage du titre (5 décembre 2026).

    Au labo reglages-ps3 (4 et 5 décembre), l'écrivain a créé BCES00141_USER1 (la GOTY),
    BCES00850_USER1 et BCES01663_USER1 dans le partage; avec un emplacement neuf, le
    deuxième démarrage de LittleBigPlanet 3 a sauté l'introduction."""

    def test_l_ecrivain_prete_le_dossier_de_la_personne_au_partage_dans_un_seul_montage(self):
        """LittleBigPlanet 3 à jour renomme, à 2:02, un fichier de son dossier du titre vers
        le dossier de la personne (labo maj-lbp, r11 et r12): les deux doivent être dans le
        même montage, sinon Linux refuse (EXDEV) et RPCS3 arrête le jeu. Le dossier de
        l'emplacement est prêté au partage le temps de la partie, par un seul renommage, et
        rien n'est monté dans dev_hdd0/game par-dessus le partage. La copie d'avant la
        partie le prend dans l'emplacement; après l'arrêt, `backup` le rend, puis copie."""
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = preparation(Path(temporaire), choix="joueur-ami", titre=LBP3)
            sien = a_soi(contexte, "BCES01663_USER1")
            dossier_de_jeu(jeu_de(contexte) / "NPEA00243", "USRDIR/.keep")
            avant = arbre(sien)
            dossier = partage(contexte)
            sortie = "game/BCES01663/USRDIR/output/playfartbuild_12_349_6B144575"
            dossier_de_jeu(
                dossier / "game/BCES01663", "USRDIR/output/playfartbuild_12_349_6B144575"
            )
            plan, journal = preparer(contexte)
            copie_d_avant, _rendus = sauvegarder(contexte.emplacement)
            self.assertEqual(arbre(copie_d_avant / "game/BCES01663_USER1"), avant)
            plan = demarrer(plan)
            self.assertEqual(
                [m for m in montes(plan) if m.split(":")[1].startswith(JEU)],
                [f"{dossier}/game:{JEU}"],
            )
            prete = dossier / "game/BCES01663_USER1"
            self.assertEqual(arbre(prete), avant)
            self.assertFalse(sien.exists(), "le dossier est dans le partage, pas en double")
            self.assertTrue((jeu_de(contexte) / "NPEA00243").is_dir(), "le reste ne bouge pas")
            # Ce que le jeu fait à 2:02, dans le seul montage qu'il voit.
            os.rename(dossier / sortie, prete / "USRDIR/playfart_12_349_1")
            copie, rendus = sauvegarder(contexte.emplacement)
            attendu = {
                **avant,
                "USRDIR/playfart_12_349_1": (
                    b"BCES01663/USRDIR/output/playfartbuild_12_349_6B144575"
                ),
            }
            self.assertEqual(arbre(sien), attendu)
            self.assertFalse(prete.exists() or prete.is_symlink())
            self.assertFalse((dossier / PRETS).exists(), "le registre part avec le dernier rendu")
            self.assertFalse((contexte.emplacement / "pret-au-partage").exists(), "son jeton aussi")
            self.assertEqual(arbre(copie / "game/BCES01663_USER1"), attendu)
            self.assertEqual(modes(journal), ["ecriture"])
            self.assertEqual(
                personnels_du_journal(journal),
                [
                    {
                        "personnels_rpcs3": ["BCES01663_USER1"],
                        "mis_de_cote": [],
                        "vers": None,
                        "points_retires": [],
                    }
                ],
            )
            self.assertEqual(
                prets_du_journal(rendus),
                [
                    {
                        "prets_rendus_rpcs3": ["BCES01663_USER1"],
                        "crees": [],
                        "a_cet_emplacement": True,
                        "a_son_archive": False,
                        "mis_de_cote": [],
                        "vers": None,
                        "raisons": {},
                    }
                ],
            )

    def test_la_goty_prete_le_dossier_qu_elle_ecrit_sous_le_titre_de_l_edition_standard(self):
        """LittleBigPlanet GOTY (BCES00611) écrit BCES00141_USER1 (journal x1 du labo)."""
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = preparation(Path(temporaire), choix="joueur-ami", titre=LBP1)
            sien = a_soi(contexte, "BCES00141_USER1")
            avant = arbre(sien)
            plan, _journal = preparer(contexte)
            plan = demarrer(plan)
            self.assertEqual(arbre(partage(contexte) / "game/BCES00141_USER1"), avant)
            self.assertNotIn(f"{sien}:{JEU}/BCES00141_USER1", montes(plan))

    def test_un_dossier_de_personne_trouve_dans_le_partage_est_mis_de_cote(self):
        """Une copie du labo laisse BCES00850_USER1 dans le partage, sans registre qui le
        nomme: le profil de quelqu'un d'autre. L'écrivain le sort de dev_hdd0/game, ne le
        donne à personne et le dit au journal. Avec ou sans dossier à soi dans
        l'emplacement, qui est prêté à sa place."""
        for a_le_sien in (False, True):
            with self.subTest(a_le_sien=a_le_sien), tempfile.TemporaryDirectory() as temporaire:
                contexte = preparation(Path(temporaire), choix="joueur-ami", titre=LBP2)
                dossier = partage(contexte)
                partage_de_littlebigplanet_2(dossier)
                laisse = arbre(dossier / "game/BCES00850_USER1")
                sien = a_soi(contexte) if a_le_sien else None
                avant = arbre(sien) if sien else {}
                plan, journal = preparer(contexte)
                plan = demarrer(plan)
                point = dossier / "game/BCES00850_USER1"
                self.assertFalse(
                    (point / "USRDIR/bigfart1").exists(),
                    "le cache d'une autre personne reste dans dev_hdd0/game",
                )
                (cote,) = (dossier / "mis-de-cote").iterdir()
                self.assertEqual(arbre(cote / "BCES00850_USER1"), laisse)
                (ligne,) = personnels_du_journal(journal)
                self.assertEqual(ligne["mis_de_cote"], ["BCES00850_USER1"])
                self.assertEqual(ligne["vers"], f"{PARTAGE}/mis-de-cote/{cote.name}")
                if sien:
                    self.assertEqual(arbre(point), avant)
                    self.assertEqual(ligne["personnels_rpcs3"], ["BCES00850_USER1"])
                else:
                    self.assertFalse(point.exists())
                    self.assertFalse((jeu_de(contexte) / "BCES00850_USER1").exists())
                    self.assertEqual(ligne["personnels_rpcs3"], [])
                self.assertFalse(
                    any(m.split(":")[1].startswith(f"{JEU}/") for m in montes(plan)), montes(plan)
                )
                # Le reste du partage ne bouge pas.
                for nom in ("BCES00850", "NPEA00243", "BCES00850DLC0", "TEST12345"):
                    self.assertTrue((dossier / "game" / nom / "PARAM.SFO").is_file(), nom)

    def test_un_point_de_montage_vide_d_une_partie_d_avant_est_retire(self):
        """L'ancienne façon (montage par-dessus le partage, jusqu'au 5 décembre 2026) laissait
        dans le partage un point de montage vide. Gardé, il ferait échouer la création du
        dossier d'une personne qui n'en a pas (RPCS3 renomme _GDATA_<n> vers ce nom sans
        remplacer, cellGame.cpp:1042, renameat2 avec RENAME_NOREPLACE, File.cpp:1668 de la
        26c0f450), et le prêt d'un dossier de l'emplacement. Il est retiré et dit au
        journal, que l'emplacement ait ce dossier ou non; s'il l'a, il est prêté ensuite."""
        for a_le_sien in (False, True):
            with self.subTest(a_le_sien=a_le_sien), tempfile.TemporaryDirectory() as temporaire:
                contexte = preparation(Path(temporaire), choix="joueur-ami", titre=LBP2)
                point = partage(contexte) / "game/BCES00850_USER1"
                point.mkdir(parents=True)
                sien = a_soi(contexte) if a_le_sien else None
                avant = arbre(sien) if sien else {}
                plan, journal = preparer(contexte)
                (ligne,) = personnels_du_journal(journal)
                self.assertEqual(ligne["points_retires"], ["BCES00850_USER1"])
                self.assertEqual(ligne["mis_de_cote"], [])
                self.assertFalse((partage(contexte) / "mis-de-cote").exists())
                demarrer(plan)
                self.assertEqual(point.is_dir(), a_le_sien)
                if sien:
                    self.assertEqual(arbre(point), avant)

    def test_apres_la_partie_le_dossier_cree_dans_le_partage_rejoint_l_emplacement(self):
        """La première partie d'une personne: RPCS3 crée BCES00850_USER1 dans dev_hdd0/game,
        donc dans le partage (_GDATA_<n> renommé, cellGame.cpp:1310 et 1042). Après l'arrêt
        du conteneur, `backup` le range dans l'emplacement avant de copier, et la copie le
        tient. La partie suivante le prête au partage."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami", titre=LBP2)
            plan, _journal = preparer(contexte)
            demarrer(plan)
            dossier = partage(contexte)
            self.assertEqual(
                json.loads((dossier / PRETS).read_text())["dossiers"],
                [],
                "rien à prêter, mais un registre pour la partie",
            )
            cree = dossier_de_jeu(dossier / "game/BCES00850_USER1", "ICON0.PNG", "USRDIR/bigfart1")
            ecrit = arbre(cree)
            copie, journal = sauvegarder(contexte.emplacement)
            sien = jeu_de(contexte) / "BCES00850_USER1"
            self.assertEqual(arbre(sien) if sien.exists() else {}, ecrit)
            self.assertFalse((dossier / "game/BCES00850_USER1").exists())
            self.assertFalse((dossier / PRETS).exists())
            self.assertEqual(arbre(copie / "game/BCES00850_USER1"), ecrit)
            self.assertEqual(
                journal,
                [
                    {
                        "prets_rendus_rpcs3": [],
                        "crees": ["BCES00850_USER1"],
                        "a_cet_emplacement": True,
                        "a_son_archive": False,
                        "mis_de_cote": [],
                        "vers": None,
                        "raisons": {},
                    }
                ],
            )
            contexte.tenus.close()
            suivante = replace(contexte, tenus=contextlib.ExitStack())
            TENUS.callback(suivante.tenus.close)
            plan, _journal = preparer(suivante)
            demarrer(plan)
            self.assertEqual(arbre(dossier / "game/BCES00850_USER1"), ecrit)
            self.assertFalse(sien.exists())

    def test_jumeau_une_salle_privee_ne_prend_rien_au_partage(self):
        """Pendant la première partie d'une autre personne, son dossier neuf est dans le
        partage. Une salle privée du même titre ne le relie pas, et ni sa préparation ni sa
        copie n'y touchent."""
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = preparation(Path(temporaire), choix="joueur-ami", titre=LBP2)
            dossier = partage(contexte)
            partage_de_littlebigplanet_2(dossier)
            with autre_salle(dossier):
                avant = arbre(dossier)
                _plan, journal = preparer(contexte)
                _copie, rendus = sauvegarder(contexte.emplacement)
                self.assertEqual(arbre(dossier), avec_le_verrou_des_lecteurs(avant))
            self.assertEqual(modes(journal), ["prive"])
            self.assertEqual(personnels_du_journal(journal), [])
            self.assertEqual(rendus, [])
            self.assertFalse((jeu_de(contexte) / "BCES00850_USER1").exists())

    def test_jumeau_la_salle_fermee_sa_copie_ne_prend_plus_rien_au_partage(self):
        """La salle qui écrivait a rendu le partage: le dossier qu'une autre personne y crée
        ensuite n'est pas à elle."""
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = preparation(Path(temporaire), choix="joueur-ami", titre=LBP2)
            preparer(contexte)
            contexte.tenus.close()
            dossier = partage(contexte)
            dossier_de_jeu(dossier / "game/BCES00850_USER1", "USRDIR/bigfart1")
            avant = arbre(dossier)
            _copie, rendus = sauvegarder(contexte.emplacement)
            self.assertEqual(arbre(dossier), avant)
            self.assertEqual(rendus, [])
            self.assertFalse((jeu_de(contexte) / "BCES00850_USER1").exists())

    def test_jumeau_un_titre_sans_dossier_de_personne_ne_change_pas(self):
        """Naruto: les trois montages du partage, rien de plus, et aucune ligne."""
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = preparation(Path(temporaire))
            dossier_de_jeu(jeu_de(contexte) / "BLES01951", "USRDIR/data.cpk")
            plan, journal = preparer(contexte)
            dossier = partage(contexte)
            self.assertEqual(
                [m for m in montes(plan) if PARTAGE in m or m.split(":")[1].startswith(JEU)],
                [
                    f"{dossier}/game:{JEU}",
                    f"{dossier}/cache:{CACHE}",
                    f"{dossier}/mesa_shader_cache:{MESA}",
                ],
            )
            self.assertEqual(personnels_du_journal(journal), [])
            self.assertEqual(os.listdir(dossier / "game"), [])

    def test_un_lien_a_la_place_d_un_dossier_de_la_personne_est_refuse(self):
        """Docker suivrait sur l'hôte un lien donné comme source d'un montage (ADR D36)."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami", titre=LBP2)
            ailleurs = racine / "ailleurs"
            ailleurs.mkdir()
            jeu_de(contexte).mkdir(parents=True)
            (jeu_de(contexte) / "BCES00850_USER1").symlink_to(ailleurs)
            with self.assertRaisesRegex(OSError, "aucun lien"):
                preparer(contexte)
            self.assertEqual(list(ailleurs.iterdir()), [])

    def test_au_dela_de_huit_dossiers_de_personne_la_salle_refuse(self):
        """Un conteneur ne fait pas déplacer à l'hôte un nombre de dossiers sans borne, ni
        grossir le registre des prêts. Le jumeau: huit se prêtent."""
        for nombre, refuse in ((8, False), (9, True)):
            with self.subTest(nombre=nombre), tempfile.TemporaryDirectory() as temporaire:
                contexte = preparation(Path(temporaire), choix="joueur-ami", titre=LBP2)
                for n in range(1, nombre + 1):
                    a_soi(contexte, f"BCES00850_USER{n}")
                if refuse:
                    with self.assertRaisesRegex(ValueError, "more than the 8"):
                        preparer(contexte)
                else:
                    plan, _journal = preparer(contexte)
                    demarrer(plan)
                    jeu = partage(contexte) / "game"
                    self.assertEqual(
                        sorted(n for n in os.listdir(jeu) if "_USER" in n),
                        [f"BCES00850_USER{n}" for n in range(1, 9)],
                    )
                    self.assertEqual(
                        len(json.loads((partage(contexte) / PRETS).read_text())["dossiers"]), 8
                    )


#: Le jeton d'un prêt d'essai, de la forme de `horodatage` (ADR D73, troisième amendement).
JETON = "20261205T180000-1796493600000000001"


def registre(dossier: Path, emplacement: str, *dossiers: str, avec_emplacement=True) -> Path:
    """Le registre qu'une salle tuée pendant sa partie laisse à la racine du partage, et le
    jeton du prêt dans l'emplacement qu'il nomme, créé s'il manque (`avec_emplacement`)."""
    dossier.mkdir(parents=True, exist_ok=True)
    if avec_emplacement:
        slot = dossier.parent / emplacement
        slot.mkdir(parents=True, exist_ok=True)
        (slot / "pret-au-partage").write_text(JETON + "\n")
    chemin = dossier / PRETS
    chemin.write_text(
        json.dumps(
            {
                "format": 1,
                "emplacement": emplacement,
                "jeton": JETON,
                "dossiers": list(dossiers),
            }
        )
    )
    return chemin


def partie_neuve(slot: Path) -> Path:
    """Ce que le worker fait d'un emplacement pour une « partie neuve », avant l'adaptateur
    (core/crates/emulator/src/personal.rs, `begin`): renommé en entier dans
    history/<nom>-<ns>, à côté des emplacements, puis recréé vide. L'archive."""
    historique = slot.parent / "history"
    historique.mkdir(exist_ok=True)
    archive = historique / f"{slot.name}-{time.time_ns()}"
    slot.rename(archive)
    slot.mkdir()
    return archive


def voisin(contexte, choix: str):
    """La salle d'une autre personne pour le même titre: son emplacement est à côté."""
    autre = replace(
        contexte,
        emplacement=contexte.emplacement.with_name(choix),
        tenus=contextlib.ExitStack(),
    )
    TENUS.callback(autre.tenus.close)
    autre.emplacement.mkdir(parents=True, exist_ok=True)
    return autre


class PretsAuPartage(unittest.TestCase):
    """Le registre des dossiers prêtés au partage pendant la partie de la salle qui écrit,
    et ce qu'en fait le preneur suivant du verrou quand cette salle est morte avant de les
    rendre (ADR D73, troisième amendement, 5 décembre 2026)."""

    def test_le_registre_est_ecrit_avant_le_premier_deplacement(self):
        """Une salle tuée entre deux renommages laisse un registre qui nomme tout ce qui a pu
        partir. Il est à la racine du partage, qu'aucun conteneur ne voit, jamais sous game/,
        et son fichier partiel ne reste pas."""
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = preparation(Path(temporaire), choix="joueur-ami", titre=LBP3)
            a_soi(contexte, "BCES01663_USER1")
            a_soi(contexte, "BCES01663_USER2")
            dossier = partage(contexte)
            plan, _journal = preparer(contexte)
            self.assertFalse((dossier / PRETS).exists(), "rien n'est prêté avant le départ")
            vus = []
            vrai = os.rename

            jetons = []

            def espion(source, cible, *arguments, **options):
                if "_USER" in str(source):
                    lu = dossier / PRETS
                    vus.append(json.loads(lu.read_text()) if lu.is_file() else None)
                    marque = contexte.emplacement / "pret-au-partage"
                    jetons.append(marque.read_text().strip() if marque.is_file() else None)
                return vrai(source, cible, *arguments, **options)

            with patch("os.rename", espion):
                demarrer(plan)
            jeton = (contexte.emplacement / "pret-au-partage").read_text().strip()
            attendu = {
                "format": 1,
                "emplacement": "joueur-ami",
                "jeton": jeton,
                "dossiers": ["BCES01663_USER1", "BCES01663_USER2"],
            }
            self.assertEqual(vus, [attendu, attendu])
            self.assertEqual(jetons, [jeton, jeton], "le jeton de l'emplacement avant tout")
            self.assertEqual(json.loads((dossier / PRETS).read_text()), attendu)
            self.assertEqual(sorted(p.name for p in (dossier / "game").rglob(PRETS)), [])
            self.assertFalse((dossier / f"{PRETS}.partiel").exists())

    def test_une_salle_tuee_pendant_la_partie_rend_son_dossier_au_preneur_suivant(self):
        """La salle de la personne meurt après le prêt: le noyau rend le verrou, `backup` ne
        passe pas. Le dossier reste au partage, nommé par le registre. La salle suivante qui
        prend le verrou, celle d'une autre personne, le rend d'abord à l'emplacement que le
        registre nomme: ni au sien, ni de côté. Puis elle prête le sien."""
        with tempfile.TemporaryDirectory() as temporaire:
            ami = preparation(Path(temporaire), choix="joueur-ami", titre=LBP2)
            sien = a_soi(ami)
            avant = arbre(sien)
            plan, _journal = preparer(ami)
            demarrer(plan)
            ami.tenus.close()
            dossier = partage(ami)
            self.assertEqual(arbre(dossier / "game/BCES00850_USER1"), avant)
            autre = voisin(ami, "joueur-autre")
            le_sien = a_soi(autre)
            le_sien.joinpath("USRDIR/littlefart3").write_bytes(b"profil de l'autre personne")
            avant_autre = arbre(le_sien)
            plan, journal = preparer(autre)
            self.assertEqual(arbre(sien), avant)
            self.assertEqual(arbre(le_sien), avant_autre)
            self.assertFalse((dossier / "mis-de-cote").exists())
            self.assertFalse((dossier / PRETS).exists())
            self.assertEqual(
                prets_du_journal(journal),
                [
                    {
                        "prets_rendus_rpcs3": ["BCES00850_USER1"],
                        "crees": [],
                        "a_cet_emplacement": False,
                        "a_son_archive": False,
                        "mis_de_cote": [],
                        "vers": None,
                        "raisons": {},
                    }
                ],
            )
            demarrer(plan)
            self.assertEqual(arbre(dossier / "game/BCES00850_USER1"), avant_autre)
            self.assertEqual(
                json.loads((dossier / PRETS).read_text())["emplacement"], "joueur-autre"
            )

    def test_un_registre_rend_chaque_dossier_a_l_emplacement_qu_il_nomme(self):
        """Le registre nomme joueur-autre; la salle qui prend le verrou est celle de
        joueur-ami. Le dossier va à joueur-autre, pas à la salle qui lit le registre. Un
        dossier de personne que le registre ne nomme pas, la partie de joueur-autre l'a
        créé (le partage n'en tenait aucun au prêt): il la suit, rendu comme créé."""
        with tempfile.TemporaryDirectory() as temporaire:
            ami = preparation(Path(temporaire), choix="joueur-ami", titre=LBP2)
            dossier = partage(ami)
            prete = dossier_de_jeu(dossier / "game/BCES00850_USER1", "USRDIR/littlefart9")
            avant = arbre(prete)
            cree = dossier_de_jeu(dossier / "game/BCES00850_USER2", "USRDIR/bigfart1")
            ecrit = arbre(cree)
            registre(dossier, "joueur-autre", "BCES00850_USER1")
            _plan, journal = preparer(ami)
            rendu = ami.emplacement.parent / "joueur-autre" / RPCS3 / "dev_hdd0/game"
            self.assertEqual(arbre(rendu / "BCES00850_USER1"), avant)
            self.assertEqual(arbre(rendu / "BCES00850_USER2"), ecrit)
            self.assertFalse((jeu_de(ami) / "BCES00850_USER1").exists())
            self.assertFalse((dossier / PRETS).exists())
            self.assertFalse((dossier / "mis-de-cote").exists())
            (ligne,) = prets_du_journal(journal)
            self.assertEqual(ligne["prets_rendus_rpcs3"], ["BCES00850_USER1"])
            self.assertEqual(ligne["crees"], ["BCES00850_USER2"])
            self.assertIs(ligne["a_cet_emplacement"], False)

    def test_un_dossier_que_l_emplacement_a_deja_est_mis_de_cote_et_les_deux_restent(self):
        """L'emplacement nommé a déjà un dossier de ce nom, rempli ou vide: rien n'est
        remplacé (un renommage remplacerait un dossier vide sans rien dire). Le dossier du
        partage va de côté, gardé, et le journal dit pourquoi."""
        for rempli in (True, False):
            with self.subTest(rempli=rempli), tempfile.TemporaryDirectory() as temporaire:
                ami = preparation(Path(temporaire), choix="joueur-ami", titre=LBP2)
                dossier = partage(ami)
                prete = dossier_de_jeu(dossier / "game/BCES00850_USER1", "USRDIR/littlefart9")
                du_partage = arbre(prete)
                registre(dossier, "joueur-autre", "BCES00850_USER1")
                autre = voisin(ami, "joueur-autre")
                if rempli:
                    deja = a_soi(autre)
                else:
                    deja = jeu_de(autre) / "BCES00850_USER1"
                    deja.mkdir(parents=True)
                avant = arbre(deja)
                _plan, journal = preparer(ami)
                self.assertTrue(deja.is_dir())
                self.assertEqual(arbre(deja), avant)
                (cote,) = (dossier / "mis-de-cote").iterdir()
                self.assertEqual(arbre(cote / "BCES00850_USER1"), du_partage)
                self.assertFalse((dossier / PRETS).exists())
                self.assertEqual(
                    prets_du_journal(journal),
                    [
                        {
                            "prets_rendus_rpcs3": [],
                            "crees": [],
                            "a_cet_emplacement": False,
                            "a_son_archive": False,
                            "mis_de_cote": ["BCES00850_USER1"],
                            "vers": f"{PARTAGE}/mis-de-cote/{cote.name}",
                            "raisons": {"BCES00850_USER1": "l'emplacement a déjà ce dossier"},
                        }
                    ],
                )

    def test_au_pret_un_nom_pris_ou_un_registre_deja_la_refuse_sans_rien_deplacer(self):
        """Sous le verrou, la préparation a vidé le partage des dossiers de personne et
        retiré le registre d'une salle tuée: un nom repris ou un registre revenu avant le
        départ du moteur veut dire que quelque chose d'autre écrit le partage. Le prêt
        refuse, sans remplacer un dossier vide ni écrire par-dessus un registre."""
        for cas in ("nom pris", "registre"):
            with self.subTest(cas=cas), tempfile.TemporaryDirectory() as temporaire:
                contexte = preparation(Path(temporaire), choix="joueur-ami", titre=LBP2)
                sien = a_soi(contexte)
                avant = arbre(sien)
                plan, _journal = preparer(contexte)
                dossier = partage(contexte)
                if cas == "nom pris":
                    (dossier / "game/BCES00850_USER1").mkdir()
                else:
                    registre(dossier, "joueur-autre", "BCES00850_USER2")
                pris = arbre(dossier)
                with self.assertRaises(RuntimeError):
                    demarrer(plan)
                self.assertEqual(arbre(sien), avant)
                self.assertEqual(arbre(dossier), pris)

    def test_un_emplacement_qui_n_existe_plus_ne_renait_pas(self):
        """Une « partie neuve » a archivé l'emplacement, renommé en entier: le registre le
        nomme encore. Le recréer rendrait l'ancien profil à une partie neuve: le dossier va
        de côté, et l'emplacement n'est pas créé."""
        with tempfile.TemporaryDirectory() as temporaire:
            ami = preparation(Path(temporaire), choix="joueur-ami", titre=LBP2)
            dossier = partage(ami)
            dossier_de_jeu(dossier / "game/BCES00850_USER1", "USRDIR/littlefart9")
            registre(dossier, "joueur-parti", "BCES00850_USER1", avec_emplacement=False)
            _plan, journal = preparer(ami)
            self.assertFalse((ami.emplacement.parent / "joueur-parti").exists())
            (cote,) = (dossier / "mis-de-cote").iterdir()
            self.assertEqual(os.listdir(cote), ["BCES00850_USER1"])
            (ligne,) = prets_du_journal(journal)
            self.assertEqual(ligne["raisons"], {"BCES00850_USER1": "l'emplacement n'existe plus"})

    def test_une_partie_neuve_apres_une_salle_tuee_ne_recoit_pas_l_ancien_profil(self):
        """La salle de joueur-ami meurt après le prêt. La personne choisit « partie neuve »:
        le worker renomme l'emplacement dans history/<nom>-<ns> et le recrée vide AVANT
        l'adaptateur (core/crates/emulator/src/personal.rs, `begin`). Le registre nomme
        encore joueur-ami: l'ancien profil retourne à l'archive, avec la partie qu'il
        accompagne, jamais dans la partie neuve."""
        with tempfile.TemporaryDirectory() as temporaire:
            ami = preparation(Path(temporaire), choix="joueur-ami", titre=LBP2)
            sien = a_soi(ami)
            avant = arbre(sien)
            plan, _journal = preparer(ami)
            demarrer(plan)
            ami.tenus.close()
            archive = partie_neuve(ami.emplacement)
            neuve = voisin(ami, "joueur-ami")
            _plan, journal = preparer(neuve)
            self.assertFalse((jeu_de(neuve) / "BCES00850_USER1").exists())
            rendu = archive / RPCS3 / "dev_hdd0/game/BCES00850_USER1"
            self.assertEqual(arbre(rendu), avant)
            self.assertFalse((partage(ami) / PRETS).exists())
            self.assertFalse((partage(ami) / "mis-de-cote").exists())
            (ligne,) = prets_du_journal(journal)
            self.assertEqual(ligne["prets_rendus_rpcs3"], ["BCES00850_USER1"])
            self.assertIs(ligne["a_cet_emplacement"], False)
            self.assertIs(ligne["a_son_archive"], True)

    def test_jumeau_une_partie_neuve_sans_archive_met_le_profil_de_cote(self):
        """La même partie neuve, mais l'archive n'est plus là (retirée à la main): le dossier
        va de côté, gardé, jamais dans la partie neuve, et la raison le dit."""
        with tempfile.TemporaryDirectory() as temporaire:
            ami = preparation(Path(temporaire), choix="joueur-ami", titre=LBP2)
            a_soi(ami)
            plan, _journal = preparer(ami)
            demarrer(plan)
            ami.tenus.close()
            shutil.rmtree(partie_neuve(ami.emplacement))
            neuve = voisin(ami, "joueur-ami")
            _plan, journal = preparer(neuve)
            self.assertFalse((jeu_de(neuve) / "BCES00850_USER1").exists())
            (cote,) = (partage(ami) / "mis-de-cote").iterdir()
            self.assertTrue((cote / "BCES00850_USER1/USRDIR/littlefart3").is_file())
            (ligne,) = prets_du_journal(journal)
            self.assertIn("partie neuve", ligne["raisons"]["BCES00850_USER1"])

    def test_le_dossier_qu_une_partie_cree_revient_a_la_personne_apres_une_salle_tuee(self):
        """Une personne joue LittleBigPlanet 2 pour la première fois dans la salle qui écrit:
        rien à prêter, et le jeu crée BCES00850_USER1 dans le partage. Ou elle avait déjà le
        sien, prêté, et le jeu crée BCES00850_USER2. La salle est tuée avant son `backup`.
        La salle suivante, d'une autre personne, rend ce dossier à la première: le partage
        n'en tenait aucun au prêt, il est à la partie de cette salle, et une salle tuée ne
        doit pas perdre le dossier d'une personne (revue du 5 décembre 2026)."""
        for deja in (False, True):
            with self.subTest(deja=deja), tempfile.TemporaryDirectory() as temporaire:
                ami = preparation(Path(temporaire), choix="joueur-ami", titre=LBP2)
                if deja:
                    a_soi(ami)
                plan, _journal = preparer(ami)
                demarrer(plan)
                cree = "BCES00850_USER2" if deja else "BCES00850_USER1"
                dossier_de_jeu(partage(ami) / "game" / cree, "USRDIR/bigfart1")
                ami.tenus.close()
                autre = voisin(ami, "joueur-autre")
                _plan, journal = preparer(autre)
                self.assertTrue((jeu_de(ami) / cree / "USRDIR/bigfart1").is_file())
                self.assertFalse((jeu_de(autre) / cree).exists())
                self.assertFalse((partage(ami) / "mis-de-cote").exists())
                (ligne,) = prets_du_journal(journal)
                self.assertEqual(ligne["crees"], [cree])
                self.assertEqual(ligne["prets_rendus_rpcs3"], ["BCES00850_USER1"] if deja else [])

    def test_un_dossier_deja_rendu_n_est_pas_cherche(self):
        """La salle est morte entre deux renommages, au prêt ou au rendu: le registre nomme
        un dossier qui est encore dans l'emplacement. Il y reste, et le registre part."""
        with tempfile.TemporaryDirectory() as temporaire:
            ami = preparation(Path(temporaire), choix="joueur-ami", titre=LBP2)
            dossier = partage(ami)
            dossier.mkdir(parents=True)
            registre(dossier, "joueur-autre", "BCES00850_USER1", "BCES00850_USER2")
            autre = voisin(ami, "joueur-autre")
            reste = a_soi(autre, "BCES00850_USER1")
            avant = arbre(reste)
            dossier_de_jeu(dossier / "game/BCES00850_USER2", "USRDIR/littlefart2")
            _plan, journal = preparer(ami)
            self.assertEqual(arbre(reste), avant)
            self.assertTrue((jeu_de(autre) / "BCES00850_USER2/USRDIR/littlefart2").is_file())
            self.assertFalse((dossier / PRETS).exists())
            self.assertEqual(
                prets_du_journal(journal)[0]["prets_rendus_rpcs3"], ["BCES00850_USER2"]
            )

    def test_un_lien_a_la_place_du_registre_de_l_emplacement_ou_de_game_est_refuse(self):
        """Le registre, l'emplacement qu'il nomme et le dossier game du partage: un lien à
        leur place est refusé sans être suivi, et rien n'entre dans le dossier visé."""
        for cas in ("registre", "emplacement", "game"):
            with self.subTest(lien=cas), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                ami = preparation(racine, choix="joueur-ami", titre=LBP2)
                dossier = partage(ami)
                hote = racine / "hote"
                hote.mkdir()
                (hote / "fichier").write_text("à l'hôte")
                if cas == "game":
                    dossier.mkdir(parents=True)
                    registre(dossier, "joueur-autre", "BCES00850_USER1")
                    (dossier / "game").symlink_to(hote)
                else:
                    dossier_de_jeu(dossier / "game/BCES00850_USER1", "USRDIR/littlefart9")
                    if cas == "registre":
                        vrai = registre(
                            hote, "joueur-autre", "BCES00850_USER1", avec_emplacement=False
                        )
                        (dossier / PRETS).symlink_to(vrai)
                    else:
                        registre(dossier, "joueur-autre", "BCES00850_USER1", avec_emplacement=False)
                        (ami.emplacement.parent / "joueur-autre").symlink_to(hote)
                avant = arbre(hote)
                with self.assertRaisesRegex(OSError, "aucun lien"):
                    preparer(ami)
                self.assertEqual(arbre(hote), avant)

    def test_un_registre_hors_forme_refuse_la_salle_sans_rien_deplacer(self):
        """Seule une salle écrit le registre, à la racine du partage: hors forme, c'est une
        erreur à lire, pas un dossier à donner à quelqu'un."""
        for nom, texte in (
            ("pas du JSON", "{"),
            ("un autre format", {"format": 2, "emplacement": "joueur-autre", "dossiers": []}),
            ("un emplacement qui remonte", {"format": 1, "emplacement": "../x", "dossiers": []}),
            (
                "le partage pour emplacement",
                {"format": 1, "emplacement": PARTAGE, "dossiers": ["BCES00850_USER1"]},
            ),
            (
                "sans jeton",
                {"format": 1, "emplacement": "joueur-autre", "dossiers": ["BCES00850_USER1"]},
            ),
            (
                "un jeton hors forme",
                {
                    "format": 1,
                    "emplacement": "joueur-autre",
                    "jeton": "../joueur-ami",
                    "dossiers": ["BCES00850_USER1"],
                },
            ),
            (
                "un dossier qui n'est pas d'une personne",
                {
                    "format": 1,
                    "emplacement": "joueur-autre",
                    "jeton": JETON,
                    "dossiers": ["BCES00850"],
                },
            ),
            (
                "neuf dossiers",
                {
                    "format": 1,
                    "emplacement": "joueur-autre",
                    "jeton": JETON,
                    "dossiers": [f"BCES00850_USER{n}" for n in range(1, 10)],
                },
            ),
        ):
            with self.subTest(registre=nom), tempfile.TemporaryDirectory() as temporaire:
                ami = preparation(Path(temporaire), choix="joueur-ami", titre=LBP2)
                dossier = partage(ami)
                dossier_de_jeu(dossier / "game/BCES00850_USER1", "USRDIR/littlefart9")
                (dossier / PRETS).write_text(texte if isinstance(texte, str) else json.dumps(texte))
                (dossier / "ecrivain.lock").touch()
                avant = arbre(dossier)
                with self.assertRaisesRegex(ValueError, "record"):
                    preparer(ami)
                self.assertEqual(arbre(dossier), avant)

    def test_un_emplacement_sur_un_autre_systeme_de_fichiers_refuse_la_salle(self):
        """Un renommage ne passe pas d'un système de fichiers à l'autre: prêter le dossier
        échouerait, ou le rendre après la partie. La salle refuse avant tout déplacement, et
        ne retombe jamais sur une copie ni sur un montage. Le jumeau, même système: prêté."""
        for autre_systeme in (True, False):
            with self.subTest(autre_systeme=autre_systeme), tempfile.TemporaryDirectory() as t:
                contexte = preparation(Path(t), choix="joueur-ami", titre=LBP3)
                sien = a_soi(contexte, "BCES01663_USER1")
                jeu = os.path.realpath(jeu_de(contexte))
                vrai = os.fstat

                def faux(fd, jeu=jeu, autre_systeme=autre_systeme, vrai=vrai):
                    lu = vrai(fd)
                    if autre_systeme and os.readlink(f"/proc/self/fd/{fd}") == jeu:
                        champs = list(lu[:10])
                        champs[2] += 1
                        return os.stat_result(champs)
                    return lu

                with patch("os.fstat", faux):
                    if autre_systeme:
                        with self.assertRaisesRegex(ValueError, "same file system"):
                            demarrer(preparer(contexte)[0])
                    else:
                        demarrer(preparer(contexte)[0])
                prete = partage(contexte) / "game/BCES01663_USER1"
                self.assertEqual(sien.is_dir(), autre_systeme)
                self.assertEqual(prete.is_dir(), not autre_systeme)
                self.assertEqual((partage(contexte) / PRETS).exists(), not autre_systeme)


#: Le nom que `serve` donne au moteur d'une salle et à ses manettes (moteurs/socle/salle.py).
ORPHELIN = "nel3ab-switch-room-switch-orphelin"
ETIQUETTE_DE_SALLE = "nel3ab.room-root"


class EcrivainOrphelin(unittest.TestCase):
    """Le script d'une salle qui écrit est tué (un arrêt du worker qui passe ses 90 s, ADR
    D55): le verrou du partage est rendu, mais son moteur tourne encore sous dockerd, avec
    dev_hdd0/game du partage monté en écriture. La salle suivante qui prend le verrou ne
    doit ni lui reprendre le dossier qu'il écrit, ni lui prêter celui d'une autre personne
    (revue du 5 décembre 2026)."""

    def salle_tuee(self, racine: Path, salle: str = "salles/2"):
        """joueur-ami a joué LittleBigPlanet 3 dans `salle`, tuée: son dossier est prêté, le
        registre le nomme, son moteur et ses manettes tournent encore. joueur-autre arrive."""
        ami = preparation(racine, choix="joueur-ami", titre=LBP3)
        a_soi(ami, "BCES01663_USER1")
        plan, _journal = preparer(ami)
        demarrer(plan)
        ami.tenus.close()
        racine_de_salle = racine / salle
        racine_de_salle.mkdir(parents=True, exist_ok=True)
        dockerd = essai.Dockerd()
        dockerd.ajouter(
            ORPHELIN,
            {ETIQUETTE_DE_SALLE: str(racine_de_salle)},
            [(str(ami.emplacement), "/run-data", True), (str(partage(ami) / "game"), JEU, True)],
        )
        dockerd.ajouter(f"{ORPHELIN}-pads", {ETIQUETTE_DE_SALLE: str(racine_de_salle)}, [])
        autre = voisin(ami, "joueur-autre")
        sien = a_soi(autre, "BCES01663_USER1")
        sien.joinpath("USRDIR/littlefart3").write_bytes(b"profil de l'autre personne")
        return ami, autre, dockerd, racine_de_salle

    def test_le_moteur_d_une_salle_tuee_s_arrete_avant_tout_rendu_et_tout_pret(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            ami, autre, dockerd, _salle = self.salle_tuee(racine)
            dossier = partage(ami)
            avant_autre = arbre(jeu_de(autre) / "BCES01663_USER1")
            vus = []
            dockerd.a_l_arret = lambda nom: vus.append(
                (nom, (dossier / "game/BCES01663_USER1").is_dir(), (dossier / PRETS).is_file())
            )
            with patch.object(adaptateur, "executer", dockerd), patch("subprocess.run", dockerd):
                plan, journal = preparer(autre)
                demarrer(plan)
            self.assertEqual(dockerd.conteneurs, {}, "le moteur et ses manettes, arrêtés")
            self.assertEqual(
                vus[0], (ORPHELIN, True, True), "rien n'a bougé sous un moteur qui écrit"
            )
            self.assertTrue((jeu_de(ami) / "BCES01663_USER1/USRDIR/littlefart3").is_file())
            self.assertEqual(arbre(dossier / "game/BCES01663_USER1"), avant_autre)
            self.assertIn({"orphelins_arretes": [ORPHELIN, f"{ORPHELIN}-pads"]}, journal)

    def test_un_orphelin_dont_la_salle_a_un_adaptateur_vivant_refuse_sans_rien_deplacer(self):
        """La salle de l'orphelin a un adaptateur vivant, qui l'arrêtera lui-même à son départ
        (`room_held`): son verrou est pris. Rien ne bouge, et la salle refuse ce départ."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            ami, autre, dockerd, salle_2 = self.salle_tuee(racine)
            avant = arbre(partage(ami))
            avant_autre = arbre(jeu_de(autre))
            with (
                open(salle_2 / "salle-externe.lock", "a") as verrou,
                patch.object(adaptateur, "executer", dockerd),
                patch("subprocess.run", dockerd),
            ):
                fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaisesRegex(RuntimeError, ORPHELIN):
                    preparer(autre)
            self.assertIn(ORPHELIN, dockerd.conteneurs)
            self.assertEqual(arbre(partage(ami)), avant)
            self.assertEqual(arbre(jeu_de(autre)), avant_autre)

    def test_un_conteneur_qui_ecrit_le_partage_sans_etre_d_une_salle_refuse(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            ami, autre, dockerd, _salle = self.salle_tuee(racine)
            dockerd.conteneurs.clear()
            dockerd.ajouter("a-la-main", {}, [(str(partage(ami) / "game"), "/game", True)])
            avant = arbre(partage(ami))
            with (
                patch.object(adaptateur, "executer", dockerd),
                patch("subprocess.run", dockerd),
                self.assertRaisesRegex(RuntimeError, "a-la-main"),
            ):
                preparer(autre)
            self.assertIn("a-la-main", dockerd.conteneurs)
            self.assertEqual(arbre(partage(ami)), avant)

    def test_jumeau_une_salle_qui_lit_et_un_autre_conteneur_ne_sont_pas_arretes(self):
        """Une salle qui lit monte le même dossier en lecture seule; un autre conteneur de la
        machine ne le monte pas: aucun n'écrit le partage, aucun n'est arrêté."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            ami, autre, dockerd, salle_2 = self.salle_tuee(racine)
            dockerd.conteneurs.clear()
            dockerd.ajouter(
                "lectrice",
                {ETIQUETTE_DE_SALLE: str(salle_2)},
                [(str(partage(ami) / "game"), LECTURE, False)],
            )
            dockerd.ajouter("jellyfin", {}, [("/srv/medias", "/media", False)])
            with patch.object(adaptateur, "executer", dockerd), patch("subprocess.run", dockerd):
                plan, _journal = preparer(autre)
                demarrer(plan)
            self.assertEqual(sorted(dockerd.conteneurs), ["jellyfin", "lectrice"])
            self.assertTrue((jeu_de(ami) / "BCES01663_USER1/USRDIR/littlefart3").is_file())

    def test_sans_reponse_de_docker_aucun_moteur_n_est_prouve_arrete(self):
        """dockerd ne répond pas: une liste vide ne prouve pas qu'aucun moteur n'écrit. La
        salle refuse, sans rien déplacer."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            ami, autre, _dockerd, _salle = self.salle_tuee(racine)
            avant = arbre(partage(ami))
            with (
                patch.object(adaptateur, "executer", essai.FauxDocker(ps=1)),
                self.assertRaisesRegex(RuntimeError, "docker ps"),
            ):
                preparer(autre)
            self.assertEqual(arbre(partage(ami)), avant)

    def test_jumeau_sans_registre_aucune_commande_docker(self):
        """Une partie qui a fini proprement ne laisse aucun registre: la salle suivante ne
        demande rien à Docker avant ses conteneurs."""
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = preparation(Path(temporaire), choix="joueur-ami", titre=LBP3)
            a_soi(contexte, "BCES01663_USER1")
            dockerd = essai.Dockerd()
            with patch.object(adaptateur, "executer", dockerd), patch("subprocess.run", dockerd):
                demarrer(preparer(contexte)[0])
            self.assertEqual(dockerd.appels, [])


class LectureParDossier(unittest.TestCase):
    """Une salle qui lit, ou qui joue en privé, ne relie du partage que les dossiers du reçu,
    jamais celui qu'une personne y prête le temps de sa partie, et monte tout son
    dev_hdd0/game en lecture seule, jamais un dossier seul que Docker suivrait (ADR D73,
    troisième amendement, revu le 5 décembre 2026)."""

    def test_un_dossier_prete_reste_invisible_aux_salles_qui_lisent_ou_jouent_en_prive(self):
        for titre, prete, lus_attendus in (
            (LBP2, "BCES00850_USER1", ["BCES00850DLC0"]),
            (NARUTO, "BLES01951_USER1", ["BLES01951", "BLES01951DLC0"]),
        ):
            with self.subTest(titre=titre), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                contexte = preparation(racine, choix="joueur-autre", titre=titre)
                dossier = partage(contexte)
                if titre == LBP2:
                    partage_de_littlebigplanet_2(dossier)
                    shutil.rmtree(dossier / "game/BCES00850_USER1")
                    recu(dossier, "BCES00850", (LBP2_DLC, "BCES00850DLC0", 2))
                else:
                    installer(dossier)
                    dossier_de_jeu(dossier / "game/BLES01951DLC0", "USRDIR/costume.edat")
                    recu(dossier, "BLES01951", (NARUTO_DLC, "BLES01951DLC0", 3))
                dossier_de_jeu(dossier / "game" / prete, "USRDIR/littlefart3")
                registre(dossier, "joueur-ami", prete)
                with autre_salle(dossier):
                    avant = arbre(dossier)
                    plan, _journal = preparer(contexte)
                    apres = arbre(dossier)
                self.assertEqual(
                    [m for m in montes(plan) if PARTAGE in m], lus(dossier, *lus_attendus)
                )
                jeu = jeu_de(contexte)
                self.assertEqual(sorted(os.listdir(jeu)), lus_attendus)
                self.assertFalse((jeu / prete).exists(), "le dossier prêté n'est pas relié")
                cibles = [os.readlink(chemin) for chemin in jeu.rglob("*") if chemin.is_symlink()]
                self.assertTrue(cibles)
                self.assertFalse(any(f"/{prete}" in cible for cible in cibles), cibles)
                self.assertEqual(
                    apres,
                    avec_le_verrou_des_lecteurs(avant),
                    "ni le dossier prêté ni le registre ne bougent",
                )

    def test_un_lien_pose_par_l_ecrivain_apres_l_examen_ne_mene_docker_nulle_part(self):
        """Docker suit un lien à la source d'un montage (Docker 29.3, revue du 5 décembre
        2026), et le conteneur de la salle qui écrit peut remplacer un dossier de son
        dev_hdd0/game par un lien entre l'examen de la salle qui lit et son `docker run`.
        Aucune source de montage n'est donc un nom que ce conteneur écrit: après l'échange,
        chaque source mène encore au partage, jamais au dossier de l'hôte visé (ADR D36)."""
        for titre, lu in ((BO2, "BLES01717"), (LBP2, "BCES00850DLC0")):
            with self.subTest(titre=titre), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                contexte = preparation(racine, choix="joueur-autre", titre=titre)
                dossier = partage(contexte)
                if titre == BO2:
                    ce_que_rpcs3_cree(dossier)
                    contenu_de_black_ops_ii(dossier)
                    recu(dossier, "BLES01717", (BO2_DLC, "BLES01717", 2))
                else:
                    partage_de_littlebigplanet_2(dossier)
                    recu(dossier, "BCES00850", (LBP2_DLC, "BCES00850DLC0", 2))
                hote = racine / "hote"
                hote.mkdir()
                (hote / "secret").write_text("à l'hôte")
                with autre_salle(dossier):
                    plan, _journal = preparer(contexte)
                    # Le conteneur qui écrit le partage échange le dossier lu contre un lien.
                    (dossier / "game" / lu).rename(dossier / "game" / f"{lu}-parti")
                    (dossier / "game" / lu).symlink_to(hote)
                sources = [m.split(":")[0] for m in montes(plan) if PARTAGE in m]
                self.assertTrue(sources)
                for source in sources:
                    vise = Path(os.path.realpath(source))
                    self.assertFalse(vise.is_relative_to(hote), f"{source} mène à {vise}")

    def test_au_dela_de_16_dossiers_lus_rien_n_est_relie_ni_monte(self):
        """Chaque dossier lu est un montage: un reçu n'en fait pas faire sans borne. Naruto
        et 15 contenus (16 dossiers) se lisent; et 16 contenus se jouent en privé, sans
        rien relier ni monter, et la raison le dit."""
        for contenus_lus, mode in ((15, "lecture"), (16, "prive")):
            with self.subTest(contenus=contenus_lus), tempfile.TemporaryDirectory() as t:
                contexte = preparation(Path(t), choix="joueur-ami")
                dossier = partage(contexte)
                installer(dossier)
                noms = [f"BLES01951DLC{n:02d}" for n in range(contenus_lus)]
                for nom in noms:
                    dossier_de_jeu(dossier / "game" / nom, "USRDIR/costume.edat")
                recu(
                    dossier,
                    "BLES01951",
                    *(
                        (f"EP0700-BLES01951_00-NARUTOSTORM3D{n:03d}", nom, 3)
                        for n, nom in enumerate(noms)
                    ),
                )
                with autre_salle(dossier):
                    plan, journal = preparer(contexte)
                self.assertEqual(modes(journal), [mode])
                montes_du_partage = [m for m in montes(plan) if PARTAGE in m]
                if mode == "lecture":
                    self.assertEqual(montes_du_partage, lus(dossier, "BLES01951", *noms))
                    continue
                self.assertIn("17", journal[0]["raison"])
                self.assertEqual(montes_du_partage, [])
                jeu = jeu_de(contexte)
                self.assertEqual(sorted(os.listdir(jeu)) if jeu.exists() else [], [])


#: La mise à jour de LittleBigPlanet 2: ses 32 versions portent le même content ID (labo
#: maj-lbp, 5 décembre 2026).
LBP2_MAJ = "EP9000-BCES00850_00-LBP2PATCH0000000"
#: Les drapeaux d'une mise à jour (métadonnée 3), ceux de la 1.19 de Black Ops II au labo:
#: EBOOT, HDD_MC, PATCH (0x10), RENAME_DIRECTORY, DISC_BOUND.
MISE_A_JOUR = 0x85A
#: La version que RPCS3 annonce pour chaque paquet d'essai, par nom de fichier.
VERSIONS = {"maj-0101.pkg": "01.01", "maj-0133.pkg": "01.33", "maj-0134.pkg": "01.34"}
#: Là où la salle privée garde ce qu'elle a installé dans son emplacement, sous
#: home/.cache, que la copie chiffrée exclut (tools/abri.sh: `**/.cache`).
COPIE = Path("home/.cache/contenus-prives")


def chaine_de_littlebigplanet_2(racine: Path) -> list[Path]:
    """Ce que le propriétaire installe pour LittleBigPlanet 2, en réduit: deux mises à jour
    du même content ID, un costume dans le dossier du titre, un contenu de BCES00850DLC0."""
    maj1 = essai.paquet(racine / "maj-0101.pkg", LBP2_MAJ, drm=3, drapeaux=MISE_A_JOUR)
    maj2 = essai.paquet(racine / "maj-0133.pkg", LBP2_MAJ, drm=3, drapeaux=MISE_A_JOUR)
    with maj2.open("r+b") as fichier:
        fichier.seek(-1, os.SEEK_END)
        fichier.write(b"!")
    costume = essai.paquet(racine / "costume.pkg", LBP2_DANS_LE_TITRE)
    dlc0 = essai.paquet(racine / "dlc0.pkg", LBP2_DLC, dossier="BCES00850DLC0")
    return [maj1, maj2, costume, dlc0]


def outil(contexte, *paquets: Path) -> None:
    """`contenus.py installer`, comme le propriétaire, quand aucune salle ne tourne."""
    docker = essai.FauxDocker(versions=VERSIONS)
    with contextlib.redirect_stdout(io.StringIO()):
        fini = contenus.installer(
            contexte.config, contexte.emplacement.parent, list(paquets), executer=docker
        )
    if fini != 0:
        raise AssertionError(f"l'outil a rendu {fini}")


def contexte_lbp2(racine: Path, choix: str = "joueur-ami"):
    dossier = licences(racine, LBP2_DLC, LBP2_DANS_LE_TITRE)
    return preparation(racine, choix=choix, titre=LBP2, licences=str(dossier))


def en_prive(contexte, docker, ecrivain: bool = False):
    """La préparation pendant la partie d'une autre salle, `subprocess.run` remplacé par
    le faux docker: (plan ou None, lignes du journal, exception levée ou None)."""
    sortie = io.StringIO()
    plan, erreur = None, None
    with contextlib.ExitStack() as pile:
        if not ecrivain:
            pile.enter_context(autre_salle(partage(contexte)))
        pile.enter_context(patch("subprocess.run", docker))
        pile.enter_context(contextlib.redirect_stderr(sortie))
        try:
            plan = adaptateur.preparer(contexte)
        except (OSError, RuntimeError, ValueError) as leve:
            erreur = leve
    return plan, [json.loads(ligne) for ligne in sortie.getvalue().splitlines()], erreur


def copie_du_journal(journal: list[dict]) -> list[dict]:
    return [ligne for ligne in journal if "copie_privee_rpcs3" in ligne]


def empreinte(chemin: Path) -> str:
    return hashlib.sha256(chemin.read_bytes()).hexdigest()


def recu_prive(contexte) -> dict:
    return json.loads((contexte.emplacement / COPIE / "recu.json").read_text())


class CopiePrivee(unittest.TestCase):
    """La deuxième salle d'un LittleBigPlanet joue en privé, et a sa propre copie à jour:
    la décision du propriétaire, 5 décembre 2026, après le labo maj-lbp (r4, r14: le disque
    réécrit un profil de la 1.30 et RPCS3 tombe en entrant au pod)."""

    def test_en_prive_la_salle_installe_dans_son_emplacement_ce_que_l_outil_a_mis_au_titre(self):
        """Les paquets installés dans le dossier du titre (mises à jour, costume), dans
        l'ordre du partage, par le conteneur de l'outil, dans dev_hdd0/game de
        l'emplacement; pas celui de BCES00850DLC0, que la salle relie."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = contexte_lbp2(racine)
            maj1, maj2, costume, dlc0 = chaine_de_littlebigplanet_2(racine)
            outil(contexte, maj1, maj2, costume, dlc0)
            avant = arbre(partage(contexte))
            docker = essai.FauxDocker(versions=VERSIONS)
            plan, journal, erreur = en_prive(contexte, docker)
            self.assertIsNone(erreur)
            self.assertEqual(arbre(partage(contexte)), avant, "rien n'est écrit au partage")
            self.assertEqual(modes(journal), ["prive"])
            runs = docker.runs()
            self.assertEqual(
                [essai.montages(run)["/paquet/paquet.pkg"] for run in runs],
                [str(maj1.resolve()), str(maj2.resolve()), str(costume.resolve())],
            )
            slot = contexte.emplacement
            for run in runs:
                vus = essai.montages(run)
                self.assertEqual(vus[JEU], str(jeu_de(contexte)))
                self.assertEqual(vus["/run-data"], str(slot / COPIE / "installation"))
                self.assertFalse(any(PARTAGE in valeur for valeur in run), run)
                for attendu in (
                    "--network",
                    "none",
                    "--cap-drop=ALL",
                    "--security-opt=no-new-privileges",
                    "--pids-limit=512",
                ):
                    self.assertIn(attendu, run)
                # Retiré par la salle, jamais par --rm (voir l'essai de l'orphelin plus bas).
                self.assertNotIn("--rm", run)
                self.assertIn(f"nel3ab.room-root={contexte.pads.parent}", run)
                nom = run[run.index("--name") + 1]
                apres = docker.appels[docker.appels.index(run) + 1]
                self.assertEqual(apres, ["docker", "rm", "--force", nom])
            self.assertTrue(all(isinstance(d, int | float) and 0 < d <= 600 for d in docker.delais))
            titre = jeu_de(contexte) / "BCES00850"
            self.assertEqual(disque.psf((titre / "PARAM.SFO").read_bytes())["APP_VER"], "01.33")
            self.assertTrue((titre / "USRDIR/costume.pkg.edat").is_file())
            self.assertTrue((jeu_de(contexte) / "BCES00850DLC0/USRDIR").is_symlink())
            self.assertEqual(
                [
                    (e["ordre"], e["content_id"], e["sha256"])
                    for e in recu_prive(contexte)["installes"]
                ],
                [
                    (1, LBP2_MAJ, empreinte(maj1)),
                    (2, LBP2_MAJ, empreinte(maj2)),
                    (3, LBP2_DANS_LE_TITRE, empreinte(costume)),
                ],
            )
            (ligne,) = copie_du_journal(journal)
            self.assertEqual(
                (ligne["copie_privee_rpcs3"], ligne["deja_la"], ligne["paquets"], ligne["raison"]),
                ([LBP2_MAJ, LBP2_MAJ, LBP2_DANS_LE_TITRE], 0, 3, None),
            )
            (contenu,) = contenus_du_journal(journal)
            self.assertIs(contenu["vus"], True)
            self.assertEqual(
                sorted(exdata(contexte)), sorted([f"{LBP2_DLC}.rap", f"{LBP2_DANS_LE_TITRE}.rap"])
            )
            self.assertIsNotNone(plan)

    def test_jumeau_la_salle_suivante_n_installe_que_ce_qui_manque(self):
        """La même personne revient en privé: rien à installer. Le propriétaire ajoute une
        mise à jour au partage: la salle suivante n'installe qu'elle."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = contexte_lbp2(racine)
            outil(contexte, *chaine_de_littlebigplanet_2(racine))
            en_prive(contexte, essai.FauxDocker(versions=VERSIONS))
            docker = essai.FauxDocker(versions=VERSIONS)
            _plan, journal, erreur = en_prive(contexte, docker)
            self.assertIsNone(erreur)
            self.assertEqual(docker.appels, [])
            (ligne,) = copie_du_journal(journal)
            self.assertEqual((ligne["copie_privee_rpcs3"], ligne["deja_la"]), ([], 3))
            maj3 = essai.paquet(racine / "maj-0134.pkg", LBP2_MAJ, drm=3, drapeaux=MISE_A_JOUR)
            with maj3.open("r+b") as fichier:
                fichier.seek(-2, os.SEEK_END)
                fichier.write(b"!!")
            # Les deux salles sont finies: `principal` a fermé leur `tenus`, et le verrou des
            # lecteurs avec, après l'arrêt de leurs conteneurs.
            contexte.tenus.close()
            outil(contexte, maj3)
            docker = essai.FauxDocker(versions=VERSIONS)
            _plan, journal, erreur = en_prive(contexte, docker)
            self.assertIsNone(erreur)
            self.assertEqual(
                [essai.montages(run)["/paquet/paquet.pkg"] for run in docker.runs()],
                [str(maj3.resolve())],
            )
            self.assertEqual(len(recu_prive(contexte)["installes"]), 4)

    def test_jumeau_sans_paquet_au_dossier_du_titre_rien_n_est_installe(self):
        """Les 49 contenus de LittleBigPlanet vont dans BCES00141DLC0, les 9 de LittleBigPlanet 2
        dans BCES00850DLC0 (les partages de production): rien au dossier du titre, rien à
        installer, aucune ligne. La salle relie ce dossier comme avant."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = contexte_lbp2(racine)
            *_maj, dlc0 = chaine_de_littlebigplanet_2(racine)
            outil(contexte, dlc0)
            docker = essai.FauxDocker()
            _plan, journal, erreur = en_prive(contexte, docker)
            self.assertIsNone(erreur)
            self.assertEqual(docker.appels, [])
            self.assertEqual(copie_du_journal(journal), [])
            self.assertTrue((jeu_de(contexte) / "BCES00850DLC0/USRDIR").is_symlink())

    def test_un_recu_sans_historique_complet_refuse_la_salle_privee_de_littlebigplanet(self):
        """Un reçu de format 1 écrit avant l'historique, un tel reçu que l'outil a complété
        depuis (son historique reste nul: il ne peut pas savoir ce qui manque), ou un
        historique qui oublie une entrée du dossier du titre: la salle privée de
        LittleBigPlanet 2 jouerait sans ces paquets, la version d'avant, que le labo a vue
        tomber (r4, r14). Elle refuse, avant toute commande, et le journal le dit. Aucun
        reçu de LittleBigPlanet en production n'a de paquet au dossier du titre (lu le
        5 décembre 2026): le premier passage de l'outil y commence un historique vide."""
        for cas in ("sans historique", "complété par l'outil", "historique qui oublie"):
            with self.subTest(recu=cas), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                contexte = contexte_lbp2(racine)
                dossier = partage(contexte)
                if cas == "historique qui oublie":
                    outil(contexte, *chaine_de_littlebigplanet_2(racine))
                    lu = json.loads((dossier / "contenus.json").read_text())
                    lu["historique"] = lu["historique"][:-1]
                    (dossier / "contenus.json").write_text(json.dumps(lu))
                else:
                    partage_de_littlebigplanet_2(dossier)
                    recu(
                        dossier,
                        "BCES00850",
                        (LBP2_DLC, "BCES00850DLC0", 2),
                        (LBP2_DANS_LE_TITRE, "BCES00850", 2),
                    )
                    if cas == "complété par l'outil":
                        autre = "EP9000-BCES00850_00-LBP2COSTUME00032"
                        licences(racine, autre)
                        outil(contexte, essai.paquet(racine / "costume-32.pkg", autre))
                        lu = json.loads((dossier / "contenus.json").read_text())
                        self.assertIsNone(lu["historique"])
                docker = essai.FauxDocker()
                plan, journal, erreur = en_prive(contexte, docker)
                self.assertIsInstance(erreur, ValueError)
                self.assertIn("history", str(erreur))
                self.assertIsNone(plan)
                self.assertEqual(docker.appels, [])
                (ligne,) = copie_du_journal(journal)
                self.assertIn("history", ligne["refus"])

    def test_jumeau_black_ops_ii_sans_historique_garde_la_salle_d_avant_et_le_dit(self):
        """Black Ops II en production: ses deux mises à jour et ses quatre contenus au dossier
        du titre, dans un reçu d'avant l'historique. Ce titre n'écrit rien dans dev_hdd0/game
        et se lit d'ordinaire dans le partage; sa salle privée (ici, un emplacement qui a sa
        propre installation) joue comme avant le 5 décembre 2026 au soir, et le dit."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami", titre=BO2)
            dossier = partage(contexte)
            ce_que_rpcs3_cree(dossier)
            contenu_de_black_ops_ii(dossier)
            recu(dossier, "BLES01717", (BO2_MAJ, "BLES01717", 3), (BO2_DLC, "BLES01717", 2))
            dossier_de_jeu(jeu_de(contexte) / "BLES01717", "USRDIR/dlc2/carte.ff")
            docker = essai.FauxDocker()
            plan, journal, erreur = en_prive(contexte, docker)
            self.assertIsNone(erreur)
            self.assertIsNotNone(plan)
            self.assertEqual(modes(journal), ["prive"])
            self.assertEqual(docker.appels, [])
            (ligne,) = copie_du_journal(journal)
            self.assertIsNone(ligne["copie_privee_rpcs3"])
            self.assertIn("historique", ligne["raison"])

    def test_un_historique_hors_forme_refuse_la_salle_avant_toute_commande(self):
        """L'historique vient de l'outil de l'hôte, comme le reste du reçu: une entrée hors
        de son rang, d'un autre dossier que celui du titre, d'un autre jeu, un chemin que
        Docker ne monterait pas tel quel, une empreinte qui n'en est pas une: la salle
        refuse, avant toute commande. Le jumeau, l'historique tel que l'outil l'écrit, est
        l'essai d'avant."""
        for nom, cle, valeur in (
            ("hors de son rang", "ordre", 2),
            ("un autre dossier", "dossier", "BCES00850DLC0"),
            ("un autre jeu", "content_id", "EP0002-BLES01717_00-CODBLACKOPS2DLC2"),
            ("un chemin relatif", "paquet", "maj-0101.pkg"),
            ("un deux-points dans le chemin", "paquet", "/roms/a:b.pkg"),
            ("une empreinte qui n'en est pas une", "sha256", "0" * 63),
            ("une version hors forme", "version", "01.33 ; rm"),
            ("un drapeau qui n'est pas un nombre", "drapeaux", "16"),
        ):
            with self.subTest(historique=nom), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                contexte = contexte_lbp2(racine)
                outil(contexte, *chaine_de_littlebigplanet_2(racine))
                chemin = partage(contexte) / "contenus.json"
                lu = json.loads(chemin.read_text())
                lu["historique"][0][cle] = valeur
                chemin.write_text(json.dumps(lu))
                docker = essai.FauxDocker(versions=VERSIONS)
                _plan, _journal, erreur = en_prive(contexte, docker)
                self.assertIsInstance(erreur, ValueError)
                self.assertIn("history entry 1", str(erreur))
                self.assertEqual(docker.appels, [])

    def test_une_installation_ratee_refuse_la_salle_sans_jouer_le_disque(self):
        """RPCS3 refuse un paquet: la salle refuse, le dit au journal, et ne retombe jamais
        sur le disque (c'est le plantage de r4 et r14). Le conteneur est retiré."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = contexte_lbp2(racine)
            outil(contexte, *chaine_de_littlebigplanet_2(racine))
            docker = essai.FauxDocker(journal=essai.ENTETE_DU_JOURNAL + essai.REFUS_DE_VERSION)
            plan, journal, erreur = en_prive(contexte, docker)
            self.assertIsInstance(erreur, RuntimeError)
            self.assertIn("BCES00850", str(erreur))
            self.assertIn("maj-0101.pkg", str(erreur))
            self.assertIsNone(plan)
            (ligne,) = copie_du_journal(journal)
            self.assertIsNone(ligne["copie_privee_rpcs3"])
            self.assertIn("maj-0101.pkg", ligne["refus"])
            (run,) = docker.runs()
            self.assertEqual(
                docker.appels[-1], ["docker", "rm", "--force", run[run.index("--name") + 1]]
            )
            # Rien n'est inscrit; la marque du paquet en cours reste pour le départ suivant.
            lu = recu_prive(contexte)
            self.assertEqual((lu["installes"], lu["en_cours"]), ([], 1))

    def test_un_conteneur_trop_long_est_arrete_et_la_salle_refuse(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = contexte_lbp2(racine)
            outil(contexte, *chaine_de_littlebigplanet_2(racine))
            docker = essai.FauxDocker(trop_long=True)
            _plan, _journal, erreur = en_prive(contexte, docker)
            self.assertIsInstance(erreur, RuntimeError)
            (run,) = docker.runs()
            self.assertEqual(
                docker.appels[-1], ["docker", "rm", "--force", run[run.index("--name") + 1]]
            )
            (delai,) = docker.delais
            self.assertTrue(0 < delai <= 600, delai)

    def test_un_paquet_change_ou_absent_refuse_avant_toute_commande(self):
        """Le paquet que l'historique nomme n'a plus son empreinte, ou n'est plus là: la
        salle refuse avant le premier conteneur, sans rien installer."""
        for cas in ("changé", "absent"):
            with self.subTest(paquet=cas), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                contexte = contexte_lbp2(racine)
                chaine = chaine_de_littlebigplanet_2(racine)
                outil(contexte, *chaine)
                if cas == "absent":
                    chaine[1].unlink()
                else:
                    with chaine[1].open("r+b") as fichier:
                        fichier.seek(-1, os.SEEK_END)
                        fichier.write(b"?")
                docker = essai.FauxDocker(versions=VERSIONS)
                _plan, journal, erreur = en_prive(contexte, docker)
                self.assertIsInstance(erreur, ValueError)
                self.assertIn("maj-0133.pkg", str(erreur))
                self.assertEqual(docker.appels, [])
                (ligne,) = copie_du_journal(journal)
                self.assertIn("maj-0133.pkg", ligne["refus"])

    def test_une_copie_qui_ne_suit_pas_l_historique_refuse_la_salle(self):
        """L'emplacement tient une autre suite que celle du partage (le propriétaire a refait
        le partage avec d'autres fichiers): rien ne se désinstalle, la salle refuse et dit
        quoi retirer."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = contexte_lbp2(racine)
            outil(contexte, *chaine_de_littlebigplanet_2(racine))
            en_prive(contexte, essai.FauxDocker(versions=VERSIONS))
            chemin = contexte.emplacement / COPIE / "recu.json"
            lu = json.loads(chemin.read_text())
            lu["installes"][0]["sha256"] = "0" * 64
            chemin.write_text(json.dumps(lu))
            docker = essai.FauxDocker(versions=VERSIONS)
            _plan, _journal, erreur = en_prive(contexte, docker)
            self.assertIsInstance(erreur, ValueError)
            self.assertIn("BCES00850", str(erreur))
            self.assertEqual(docker.appels, [])

    def test_une_salle_tuee_entre_une_installation_et_son_inscription_refait_la_copie(self):
        """La salle est tuée après que RPCS3 a installé la mise à jour de rang 2, avant que
        le reçu privé l'inscrive: il garde la marque `en_cours` de ce rang. Rien ne dit si le
        paquet est entier: la copie part, et le départ suivant la refait depuis le premier
        paquet. Le journal le dit."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = contexte_lbp2(racine)
            maj1, maj2, costume, dlc0 = chaine_de_littlebigplanet_2(racine)
            outil(contexte, maj1, maj2, costume, dlc0)
            en_prive(contexte, essai.FauxDocker(versions=VERSIONS))
            chemin = contexte.emplacement / COPIE / "recu.json"
            lu = json.loads(chemin.read_text())
            lu["installes"], lu["en_cours"] = lu["installes"][:1], 2
            chemin.write_text(json.dumps(lu))
            laisse = jeu_de(contexte) / "BCES00850/USRDIR/a-moitie.edat"
            laisse.write_bytes(b"NPD coupe")
            docker = essai.FauxDocker(versions=VERSIONS)
            _plan, journal, erreur = en_prive(contexte, docker)
            self.assertIsNone(erreur)
            self.assertEqual(
                [essai.montages(run)["/paquet/paquet.pkg"] for run in docker.runs()],
                [str(maj1.resolve()), str(maj2.resolve()), str(costume.resolve())],
            )
            self.assertFalse(laisse.exists(), "la copie d'avant est partie")
            lu = recu_prive(contexte)
            self.assertEqual((len(lu["installes"]), lu["en_cours"]), (3, None))
            (ligne,) = copie_du_journal(journal)
            self.assertEqual(ligne["deja_la"], 0)
            self.assertIn("rang 2", ligne["reprise"])

    def test_jumeau_une_copie_sans_marque_ne_se_refait_pas(self):
        """Le même reçu sans marque: la copie est à jour, rien ne part, rien ne s'installe."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = contexte_lbp2(racine)
            outil(contexte, *chaine_de_littlebigplanet_2(racine))
            en_prive(contexte, essai.FauxDocker(versions=VERSIONS))
            reste = jeu_de(contexte) / "BCES00850/USRDIR/du-jeu.dat"
            reste.write_bytes(b"ce que le jeu installe")
            docker = essai.FauxDocker(versions=VERSIONS)
            _plan, journal, erreur = en_prive(contexte, docker)
            self.assertIsNone(erreur)
            self.assertEqual(docker.appels, [])
            self.assertTrue(reste.is_file())
            (ligne,) = copie_du_journal(journal)
            self.assertIsNone(ligne["reprise"])

    def test_un_dossier_du_titre_retire_remet_le_recu_prive_a_zero_avant_d_installer(self):
        """Le dossier du titre de l'emplacement est retiré à la main, et sa réinstallation
        échoue après que RPCS3 l'a recréé (disque plein). Le départ suivant ne doit pas
        croire la copie complète sur la foi du reçu privé d'avant: il réinstalle tout."""

        class RateApresAvoirCree(essai.FauxDocker):
            def installer(self, argv):
                vus = essai.montages(argv)
                (Path(vus[JEU]) / "BCES00850/USRDIR").mkdir(parents=True, exist_ok=True)
                journal = Path(vus["/run-data"]) / "home/.cache/rpcs3/RPCS3.log"
                journal.parent.mkdir(parents=True, exist_ok=True)
                journal.write_text(essai.ENTETE_DU_JOURNAL + "·E 0:00:01 SYS: disque plein\n")
                return 127

        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = contexte_lbp2(racine)
            maj1, maj2, costume, dlc0 = chaine_de_littlebigplanet_2(racine)
            outil(contexte, maj1, maj2, costume, dlc0)
            en_prive(contexte, essai.FauxDocker(versions=VERSIONS))
            shutil.rmtree(jeu_de(contexte) / "BCES00850")
            _plan, _journal, erreur = en_prive(contexte, RateApresAvoirCree())
            self.assertIsInstance(erreur, RuntimeError)
            self.assertTrue((jeu_de(contexte) / "BCES00850").is_dir())
            docker = essai.FauxDocker(versions=VERSIONS)
            _plan, journal, erreur = en_prive(contexte, docker)
            self.assertIsNone(erreur)
            self.assertEqual(
                [essai.montages(run)["/paquet/paquet.pkg"] for run in docker.runs()],
                [str(maj1.resolve()), str(maj2.resolve()), str(costume.resolve())],
            )
            (ligne,) = copie_du_journal(journal)
            self.assertEqual(ligne["deja_la"], 0)
            titre = jeu_de(contexte) / "BCES00850"
            self.assertEqual(disque.psf((titre / "PARAM.SFO").read_bytes())["APP_VER"], "01.33")

    def test_une_mise_a_jour_de_version_vide_s_installe_quand_meme(self):
        """L'outil écrit une version vide quand RPCS3 en annonce une que la salle refuserait
        (« 01.01 beta »). Après un contenu du dossier du titre (installé avant, sur décision
        du propriétaire: --sans-controle-de-version), le PARAM.SFO de la copie n'a pas
        d'APP_VER non plus: "" égale "", et la mise à jour ne doit pas passer pour faite."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = contexte_lbp2(racine)
            costume = essai.paquet(racine / "costume.pkg", LBP2_DANS_LE_TITRE)
            maj = essai.paquet(racine / "maj-0101.pkg", LBP2_MAJ, drm=3, drapeaux=MISE_A_JOUR)
            versions = {"maj-0101.pkg": "01.01 beta"}
            with contextlib.redirect_stdout(io.StringIO()):
                fini = contenus.installer(
                    contexte.config,
                    contexte.emplacement.parent,
                    [costume, maj],
                    executer=essai.FauxDocker(versions=versions),
                    sans_controle_de_version=True,
                )
            self.assertEqual(fini, 0)
            lu = json.loads((partage(contexte) / "contenus.json").read_text())
            self.assertEqual([e["version"] for e in lu["historique"]], ["01.00", ""])
            docker = essai.FauxDocker(versions=versions)
            _plan, _journal, erreur = en_prive(contexte, docker)
            self.assertIsNone(erreur)
            self.assertEqual(
                [essai.montages(run)["/paquet/paquet.pkg"] for run in docker.runs()],
                [str(costume.resolve()), str(maj.resolve())],
            )

    def test_une_installation_coupee_ne_passe_pas_pour_faite(self):
        """Le conteneur d'une mise à jour est arrêté au milieu (sa borne de 300 s, ou le
        `docker rm --force` de l'orphelin au départ suivant), après que RPCS3 a écrit son
        PARAM.SFO et avant le reste. L'APP_VER de la copie égale alors celle de la mise à
        jour: ce n'est pas la preuve qu'elle est complète. Le départ suivant refait la
        copie, et elle tient tout ce que la mise à jour apporte."""

        class CoupeeApresLeParamSfo(essai.FauxDocker):
            def installer(self, argv):
                vus = essai.montages(argv)
                if Path(vus["/paquet/paquet.pkg"]).name != "maj-0133.pkg":
                    return super().installer(argv)
                titre = Path(vus[JEU]) / "BCES00850"
                (titre / "PARAM.SFO").write_bytes(
                    essai.images.psf(
                        {"TITLE_ID": "BCES00850", "CATEGORY": "GD", "APP_VER": "01.33"}
                    )
                )
                raise subprocess.TimeoutExpired(argv, 300)

        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = contexte_lbp2(racine)
            maj1, maj2, costume, dlc0 = chaine_de_littlebigplanet_2(racine)
            outil(contexte, maj1, maj2, costume, dlc0)
            _plan, _journal, erreur = en_prive(contexte, CoupeeApresLeParamSfo(versions=VERSIONS))
            self.assertIsInstance(erreur, RuntimeError)
            docker = essai.FauxDocker(versions=VERSIONS)
            _plan, journal, erreur = en_prive(contexte, docker)
            self.assertIsNone(erreur)
            titre = jeu_de(contexte) / "BCES00850"
            self.assertTrue((titre / "USRDIR/maj-0133.pkg.edat").is_file(), "la copie est complète")
            # Depuis le premier paquet: RPCS3 refuserait de refaire la 1.33 sur une copie
            # que son PARAM.SFO dit déjà en 1.33 (elle vise la 1.01).
            self.assertEqual(
                [essai.montages(run)["/paquet/paquet.pkg"] for run in docker.runs()],
                [str(maj1.resolve()), str(maj2.resolve()), str(costume.resolve())],
            )
            self.assertEqual(len(recu_prive(contexte)["installes"]), 3)
            (ligne,) = copie_du_journal(journal)
            self.assertIn("rang 2", ligne["reprise"])

    def test_un_partage_en_avance_sur_son_historique_refuse_la_copie_privee(self):
        """L'outil est coupé (Ctrl-C) après que RPCS3 a installé la 1.34 dans le partage,
        avant que le reçu l'inscrive. Les salles qui écrivent jouent la 1.34; l'historique
        s'arrête à la 1.33. Une copie privée en 1.33 jouerait la version d'avant, le mélange
        qui a fait tomber RPCS3 au labo (r4, r14), et son journal la dirait à jour. La salle
        privée refuse, avant tout conteneur, et dit les deux versions."""

        class CoupeApresLInstallation(essai.FauxDocker):
            def installer(self, argv):
                super().installer(argv)
                raise KeyboardInterrupt

        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = contexte_lbp2(racine)
            outil(contexte, *chaine_de_littlebigplanet_2(racine))
            maj3 = essai.paquet(racine / "maj-0134.pkg", LBP2_MAJ, drm=3, drapeaux=MISE_A_JOUR)
            with maj3.open("r+b") as fichier:
                fichier.seek(-2, os.SEEK_END)
                fichier.write(b"!!")
            with (
                contextlib.redirect_stdout(io.StringIO()),
                self.assertRaises(KeyboardInterrupt),
            ):
                contenus.installer(
                    contexte.config,
                    contexte.emplacement.parent,
                    [maj3],
                    executer=CoupeApresLInstallation(versions=VERSIONS),
                )
            titre = partage(contexte) / "game/BCES00850"
            self.assertEqual(disque.psf((titre / "PARAM.SFO").read_bytes())["APP_VER"], "01.34")
            docker = essai.FauxDocker(versions=VERSIONS)
            _plan, journal, erreur = en_prive(contexte, docker)
            self.assertIsInstance(erreur, ValueError)
            self.assertIn("01.34", str(erreur))
            self.assertIn("01.33", str(erreur))
            self.assertEqual(docker.appels, [])
            (ligne,) = copie_du_journal(journal)
            self.assertIn("01.34", ligne["refus"])

    def test_jumeau_la_salle_qui_ecrit_n_installe_rien_dans_son_emplacement(self):
        """La salle qui écrit le partage voit son dev_hdd0/game, mises à jour comprises."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = contexte_lbp2(racine)
            outil(contexte, *chaine_de_littlebigplanet_2(racine))
            docker = essai.FauxDocker()
            _plan, journal, erreur = en_prive(contexte, docker, ecrivain=True)
            self.assertIsNone(erreur)
            self.assertEqual(modes(journal), ["ecriture"])
            self.assertEqual(docker.appels, [])
            self.assertEqual(copie_du_journal(journal), [])

    def test_l_outil_des_contenus_voit_le_conteneur_de_la_copie_privee(self):
        """`conteneurs_genants` refuse l'outil pendant qu'un tel conteneur tourne: il porte
        l'étiquette des salles et monte le moteur. Lu sur la commande même de la salle."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = contexte_lbp2(racine)
            outil(contexte, *chaine_de_littlebigplanet_2(racine))
            docker = essai.FauxDocker(versions=VERSIONS)
            en_prive(contexte, docker)
            runs = docker.runs()
            self.assertTrue(runs)
            run = runs[0]
            nom = run[run.index("--name") + 1]
            etiquettes = dict(
                run[n + 1].split("=", 1) for n, valeur in enumerate(run) if valeur == "--label"
            )
            sources = list(essai.montages(run).values())
            faux = essai.FauxDocker(conteneurs=[(nom, etiquettes, sources)])
            self.assertEqual(
                contenus.conteneurs_genants(contexte.config, partage(contexte), faux), [nom]
            )

    def test_un_conteneur_d_installation_laisse_par_une_salle_tuee_s_arrete_au_depart_suivant(
        self,
    ):
        """L'adaptateur meurt pendant une installation (un arrêt du worker qui passe ses 90 s,
        ADR D76 amendé): le conteneur tourne encore sous dockerd. Le départ suivant de la
        salle l'arrête comme un orphelin (`room_held`, ADR D55) et démarre. Lancé avec
        `--rm`, il disparaîtrait à son `docker stop`, et le `docker rm` qui suit sortirait
        sur 1: la salle refuserait ce départ (Docker 29.3, revue du 5 décembre 2026)."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = contexte_lbp2(racine)
            outil(contexte, *chaine_de_littlebigplanet_2(racine))
            docker = essai.FauxDocker(versions=VERSIONS)
            en_prive(contexte, docker)
            dockerd = essai.Dockerd()
            nom = dockerd.lancer_sans_attendre(docker.runs()[0])
            with patch("subprocess.run", dockerd), contextlib.redirect_stderr(io.StringIO()):
                arretes = lancement.stop_orphans(contexte.pads.parent)
            self.assertEqual(arretes, [nom])
            self.assertEqual(dockerd.conteneurs, {})


# --- La disposition C (ADR D77, 5 décembre 2026, la nuit) -----------------------------------

#: Le dossier d'une personne que chaque LittleBigPlanet écrit (la GOTY au titre de l'édition
#: standard), le contenu que son reçu nomme hors du dossier du titre, et ce dossier.
PERSONNEL = {LBP1: "BCES00141_USER1", LBP2: "BCES00850_USER1", LBP3: "BCES01663_USER1"}
HORS_DU_TITRE = {LBP1: (LBP1_DLC, "BCES00141DLC0"), LBP2: (LBP2_DLC, "BCES00850DLC0")}
#: Le dossier du titre des trois partages du labo lbp-lecteur après leurs salles (etats/c, lus
#: le 5 décembre 2026), réduit: les mêmes niveaux et les mêmes sortes d'entrées, moins de
#: contenus. Par titre: l'APP_VER; les fichiers et les dossiers du premier niveau; les
#: fichiers de USRDIR hors EBOOT.BIN et hash.dat; USRDIR/output hors dl (« / » pour un
#: dossier); USRDIR/patches hors cumulative.txt, None quand le titre n'en a pas.
A_JOUR = {
    LBP1: (
        "01.30",
        ("ICON0.PNG", "ICON0_00.PNG", "PS3LOGO.DAT"),
        (),
        ("data.farc", "data.sdat", "patch7.farc", "patch8.farc", "patch.sdat"),
        ("brg_patch.map",),
        None,
    ),
    LBP2: (
        "01.33",
        ("ICON0.PNG", "ICON0_00.PNG", "PS3LOGO.DAT"),
        ("CROSSDIR", "TROPDIR"),
        ("data.farc", "data.sdat", "finalfantasy.edat", "muppetspack1.edat"),
        ("brg_patch.map", "dad_cache/"),
        ("cumulative_0133.farc", "patch.edat"),
    ),
    LBP3: (
        "01.26",
        ("ICON0.PNG", "ICON0_00.PNG", "PIC1.PNG", "PS3LOGO.DAT"),
        ("TROPDIR",),
        ("data_001.farc", "data.sdat", "hub_sumo.edat", "mythical_pack.edat"),
        ("brg_patch.map", "brg_patch.map.csv", "dad_cache/", "playfartbuild_12_349_6B144575"),
        ("cumulative_0126.farc", "patch_0101.farc.csv", "patch.sdat", "patch.sdat.csv"),
    ),
}
#: USRDIR/output/dl: 100 Mio creux dans les partages du labo, dont 80 Kio de données pour
#: LittleBigPlanet 3. Ici 4 Mio, et des données à 1 Mio.
DL_OCTETS = 4 << 20
DL_DONNEES = b"telechargement" * 128


def partage_a_jour(partage: Path, titre: str, modele: str | None = None) -> Path:
    """Le dossier du titre du partage après la première partie d'un écrivain, à jour: le jeu y
    a installé ses données, écrit USRDIR/hash.dat, et LittleBigPlanet 2 et 3 ont fusionné
    leurs mises à jour (cumulative.txt). `modele`: le titre dont il prend la forme."""
    version, premier, dossiers, fichiers, output, patches = A_JOUR[modele or titre]
    titre = titre.upper()
    jeu = partage / "game" / titre
    usr = jeu / "USRDIR"
    (usr / "gamedata/audio").mkdir(parents=True)
    (jeu / "PARAM.SFO").write_bytes(
        essai.images.psf({"TITLE_ID": titre, "CATEGORY": "HG", "APP_VER": version})
    )
    for nom in premier:
        (jeu / nom).write_bytes(f"{titre}/{nom}".encode())
    for nom in dossiers:
        dossier_de_jeu(jeu / nom)
    (usr / "EBOOT.BIN").write_bytes(b"SCE\x00" + f"EBOOT de {titre} {version}".encode() * 32)
    (usr / "hash.dat").write_bytes(bytes(range(20)))
    (usr / "gamedata/audio/musique.fsb").write_bytes(b"son")
    for nom in fichiers:
        (usr / nom).write_bytes(f"{titre}/USRDIR/{nom}".encode())
    (usr / "output").mkdir()
    for nom in output:
        if nom.endswith("/"):
            (usr / "output" / nom).mkdir()
        else:
            (usr / "output" / nom).write_bytes(f"{titre}/output/{nom}".encode())
    with (usr / "output/dl").open("wb") as dl:
        dl.truncate(DL_OCTETS)
        dl.seek(1 << 20)
        dl.write(DL_DONNEES)
    if patches is not None:
        (usr / "patches").mkdir()
        for nom in patches:
            (usr / "patches" / nom).write_bytes(f"{titre}/patches/{nom}".encode())
        (usr / "patches/cumulative.txt").write_bytes(version.replace(".", "").encode())
    return jeu


def lbp_c(racine: Path, titre: str = LBP3, choix: str = "joueur-ami"):
    """Une deuxième salle d'un LittleBigPlanet à jour: le partage tel que l'écrivain l'a
    laissé, ce que RPCS3 y crée pour tout jeu, le contenu hors du dossier du titre que le reçu
    nomme et sa licence (LittleBigPlanet 3 n'en a pas), et le dossier de la personne."""
    contenu = HORS_DU_TITRE.get(titre)
    dossier = licences(racine, *([contenu[0]] if contenu else []))
    contexte = preparation(racine, choix=choix, titre=titre, licences=str(dossier))
    ce_que_rpcs3_cree(partage(contexte))
    partage_a_jour(partage(contexte), titre)
    # Le verrou de l'écrivain qui a joué, que `autre_salle` tient ensuite.
    (partage(contexte) / "ecrivain.lock").touch()
    if contenu:
        dossier_de_jeu(partage(contexte) / "game" / contenu[1], "USRDIR/costume.edat")
        recu(partage(contexte), titre.upper(), (*contenu, 2))
    a_soi(contexte, PERSONNEL[titre])
    return contexte


def titre_de(contexte) -> Path:
    return jeu_de(contexte) / contexte.titre.upper()


def les_liens(dossier: Path) -> dict[str, str]:
    """Les liens de `dossier`, et leur cible."""
    return {
        nom: os.readlink(dossier / nom)
        for nom in sorted(os.listdir(dossier))
        if (dossier / nom).is_symlink()
    }


def disposition_du_journal(journal: list[dict]) -> list[dict]:
    return [ligne for ligne in journal if "disposition_c_rpcs3" in ligne]


def creux(chemin: Path) -> bool:
    """Le fichier tient moins de blocs sur le disque que sa taille: il a des trous."""
    etat = chemin.stat()
    return etat.st_blocks * 512 < etat.st_size


def disposition_d_hier(contexte, eboot_lie: bool = False, output_lie: bool = False) -> Path:
    """Le dossier du titre qu'une salle C a laissé dans l'emplacement, fait à la main comme
    le labo lbp-lecteur l'a lu (emplacement n2 de LittleBigPlanet 2 après c17): un lien par
    entrée du partage hors USRDIR; dans USRDIR, un lien par entrée hors output et EBOOT.BIN,
    copié; le PARAM.SFO que RPCS3 a réécrit par-dessus son lien; dans output, le lien de
    chaque brg_patch.*, et dl et dad_cache, écrits par le jeu. `eboot_lie`: EBOOT.BIN relié,
    comme le premier prototype (salles c2, c4); `output_lie`: output relié (salle c12)."""
    titre = contexte.titre.upper()
    source = partage(contexte) / "game" / titre
    dossier = jeu_de(contexte) / titre
    (dossier / "USRDIR").mkdir(parents=True)
    for nom in sorted(os.listdir(source)):
        if nom == "PARAM.SFO":
            (dossier / nom).write_bytes(b"\x00PSF que RPCS3 a reecrit")
        elif nom != "USRDIR":
            (dossier / nom).symlink_to(f"{LECTURE}/{titre}/{nom}")
    for nom in sorted(os.listdir(source / "USRDIR")):
        if (nom == "EBOOT.BIN" and not eboot_lie) or (nom == "output" and not output_lie):
            continue
        (dossier / "USRDIR" / nom).symlink_to(f"{LECTURE}/{titre}/USRDIR/{nom}")
    if not eboot_lie:
        shutil.copyfile(source / "USRDIR/EBOOT.BIN", dossier / "USRDIR/EBOOT.BIN")
    if not output_lie:
        output = dossier / "USRDIR/output"
        (output / "dad_cache").mkdir(parents=True)
        for nom in sorted(os.listdir(source / "USRDIR/output")):
            if nom.startswith("brg_patch."):
                (output / nom).symlink_to(f"{LECTURE}/{titre}/USRDIR/output/{nom}")
        (output / "dl").write_bytes(b"ecrit par le jeu")
        (output / "dad_cache/cache").write_bytes(b"cache du jeu")
    return dossier


class DispositionC(unittest.TestCase):
    """La deuxième salle d'un LittleBigPlanet à jour lit le partage dans la disposition C (ADR
    D77, décision du propriétaire du 5 décembre 2026, la nuit): le dossier du titre de
    l'emplacement est un vrai dossier de liens vers le partage en lecture seule, sauf USRDIR,
    un vrai dossier de liens, où output est privé et EBOOT.BIN copié. Prouvé au labo
    lbp-lecteur sur un prototype (dix salles sans ligne fatale); un emplacement qui a sa
    propre installation la garde, et un partage sans la marque donne la copie privée."""

    def test_la_deuxieme_salle_d_un_littlebigplanet_a_jour_lit_le_partage_dans_la_disposition_c(
        self,
    ):
        """Chaque entrée du dossier du titre du partage a son lien, sauf USRDIR, un vrai
        dossier; dans USRDIR, chaque entrée a son lien, sauf output, privé, et EBOOT.BIN,
        copié. output relie les brg_patch.* du partage et reçoit dl, creux. Tout dev_hdd0/game
        du partage est monté en lecture seule, rien n'y est écrit, rien n'est installé, et le
        dossier de la personne ne change pas. Les contenus hors du dossier du titre se
        relient comme avant, et chaque contenu est vu."""
        for titre in (LBP1, LBP2, LBP3):
            with self.subTest(titre=titre), tempfile.TemporaryDirectory() as temporaire:
                contexte = lbp_c(Path(temporaire), titre)
                dossier, nom_du_titre = partage(contexte), titre.upper()
                source = dossier / "game" / nom_du_titre
                avant = arbre(dossier)
                sien = arbre(jeu_de(contexte) / PERSONNEL[titre])
                docker = essai.FauxDocker()
                plan, journal, erreur = en_prive(contexte, docker)
                self.assertIsNone(erreur)
                self.assertEqual(modes(journal), ["lecture-c"])
                self.assertEqual(journal[0]["raison"], LU_EN_C)
                self.assertEqual(docker.appels, [])
                self.assertEqual(
                    arbre(dossier),
                    avec_le_verrou_des_lecteurs(avant),
                    "rien n'est écrit au partage",
                )
                self.assertEqual([m for m in montes(plan) if PARTAGE in m], lus(dossier, titre))
                self.assertFalse(
                    any(m.split(":")[1] in (JEU, CACHE, MESA) for m in montes(plan)), montes(plan)
                )
                ici = titre_de(contexte)
                self.assertEqual(sorted(os.listdir(ici)), sorted(os.listdir(source)))
                self.assertEqual(
                    les_liens(ici),
                    {
                        n: f"{LECTURE}/{nom_du_titre}/{n}"
                        for n in os.listdir(source)
                        if n != "USRDIR"
                    },
                )
                usr = ici / "USRDIR"
                self.assertTrue(usr.is_dir() and not usr.is_symlink())
                self.assertEqual(sorted(os.listdir(usr)), sorted(os.listdir(source / "USRDIR")))
                self.assertEqual(
                    les_liens(usr),
                    {
                        n: f"{LECTURE}/{nom_du_titre}/USRDIR/{n}"
                        for n in os.listdir(source / "USRDIR")
                        if n not in ("output", "EBOOT.BIN")
                    },
                )
                self.assertFalse((usr / "EBOOT.BIN").is_symlink())
                self.assertEqual(
                    (usr / "EBOOT.BIN").read_bytes(), (source / "USRDIR/EBOOT.BIN").read_bytes()
                )
                output = usr / "output"
                self.assertTrue(output.is_dir() and not output.is_symlink())
                brg = sorted(n for n in os.listdir(source / "USRDIR/output") if "brg_patch." in n)
                self.assertTrue(brg)
                self.assertEqual(
                    les_liens(output),
                    {n: f"{LECTURE}/{nom_du_titre}/USRDIR/output/{n}" for n in brg},
                )
                self.assertEqual(sorted(os.listdir(output)), sorted([*brg, "dl"]))
                self.assertEqual(
                    (output / "dl").read_bytes(), (source / "USRDIR/output/dl").read_bytes()
                )
                self.assertTrue(creux(output / "dl"))
                self.assertEqual(arbre(jeu_de(contexte) / PERSONNEL[titre]), sien)
                (ligne,) = disposition_du_journal(journal)
                self.assertEqual(
                    (ligne["disposition_c_rpcs3"], ligne["eboot"], ligne["semes"]),
                    ("faite", "copie", ["dl"]),
                )
                if titre in HORS_DU_TITRE:
                    cid, hors = HORS_DU_TITRE[titre]
                    self.assertTrue((jeu_de(contexte) / hors / "USRDIR").is_symlink())
                    (contenu,) = contenus_du_journal(journal)
                    self.assertEqual(
                        (contenu["relies"], contenu["vus"], contenu["licences"]),
                        ([nom_du_titre, hors], True, 1),
                    )
                    self.assertEqual(sorted(exdata(contexte)), [f"{cid}.rap"])

    def test_la_disposition_c_se_refait_a_chaque_depart_et_garde_le_output_prive(self):
        """Pendant la partie, RPCS3 réécrit le PARAM.SFO par-dessus son lien (et laisse son
        fichier provisoire s'il meurt pendant), le jeu écrit dl, dad_cache et un
        playfartbuild_*. Puis le partage change: un contenu part, un autre arrive, une mise à
        jour change EBOOT.BIN. Au départ suivant, le lien du contenu parti n'est plus là,
        celui du nouveau oui, le PARAM.SFO redevient un lien, EBOOT.BIN est recopié, et le
        output privé garde ce que le jeu y a écrit. Un départ de plus sans changement ne
        réécrit pas EBOOT.BIN."""
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = lbp_c(Path(temporaire), LBP3)
            _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
            self.assertIsNone(erreur)
            self.assertEqual(modes(journal), ["lecture-c"])
            ici, source = titre_de(contexte), partage(contexte) / "game/BCES01663"
            usr, output = ici / "USRDIR", ici / "USRDIR/output"
            (ici / "PARAM.SFO").unlink()
            (ici / "PARAM.SFO").write_bytes(b"\x00PSF que RPCS3 a reecrit")
            provisoire = ici / "\uff04PARAM.SFO.4Fq2Zx.tmp"
            provisoire.write_bytes(b"\x00PSF coupe")
            (output / "dl").write_bytes(b"ecrit par le jeu")
            (output / "dad_cache").mkdir()
            (output / "dad_cache/cache").write_bytes(b"cache du jeu")
            (output / "playfartbuild_12_349_6B145831").write_bytes(b"profil en cours")
            (source / "USRDIR/hub_sumo.edat").unlink()
            (source / "USRDIR/journeyhome_pack.edat").write_bytes(b"NPD")
            (source / "USRDIR/EBOOT.BIN").write_bytes(b"SCE\x00 de la mise a jour suivante")
            _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
            self.assertIsNone(erreur)
            self.assertEqual(modes(journal), ["lecture-c"])
            self.assertNotIn("hub_sumo.edat", os.listdir(usr))
            self.assertEqual(
                les_liens(usr).get("journeyhome_pack.edat"),
                f"{LECTURE}/BCES01663/USRDIR/journeyhome_pack.edat",
            )
            self.assertEqual(les_liens(ici).get("PARAM.SFO"), f"{LECTURE}/BCES01663/PARAM.SFO")
            self.assertFalse(provisoire.exists())
            self.assertEqual(
                (usr / "EBOOT.BIN").read_bytes(), b"SCE\x00 de la mise a jour suivante"
            )
            self.assertEqual((output / "dl").read_bytes(), b"ecrit par le jeu")
            self.assertEqual((output / "dad_cache/cache").read_bytes(), b"cache du jeu")
            self.assertEqual(
                (output / "playfartbuild_12_349_6B145831").read_bytes(), b"profil en cours"
            )
            (ligne,) = disposition_du_journal(journal)
            self.assertEqual((ligne["eboot"], ligne["semes"]), ("copie", []))
            noeud = (usr / "EBOOT.BIN").stat().st_ino
            _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
            self.assertIsNone(erreur)
            (ligne,) = disposition_du_journal(journal)
            self.assertEqual(ligne["eboot"], "identique")
            self.assertEqual((usr / "EBOOT.BIN").stat().st_ino, noeud)

    def test_sans_la_marque_du_partage_la_disposition_c_n_est_pas_prise(self):
        """La marque: USRDIR/hash.dat, un fichier ordinaire que seul le jeu écrit à la fin de
        son installation; et, avec USRDIR/patches, aucun patch_*.farc et cumulative.txt égal
        à l'APP_VER sans le point. Chaque jumeau défait une part de la marque dans le partage
        de LittleBigPlanet 3, que la salle lit ensuite: elle joue sa copie privée, sans aucun
        lien, et la raison dit ce qui manque. « intacte » est le témoin: le même partage sans
        changement donne la disposition C."""

        def lien_vers_ailleurs(usr: Path) -> None:
            ailleurs = usr.parents[4] / "ailleurs.dat"
            ailleurs.write_bytes(bytes(20))
            (usr / "hash.dat").unlink()
            (usr / "hash.dat").symlink_to(ailleurs)

        def outil_seul(usr: Path) -> None:
            # Ce que l'outil des contenus laisse sans le jeu (labo maj-lbp, état p): ni
            # données du jeu, ni hash.dat, ni fusion; un patch_*.farc par mise à jour.
            for nom in ("hash.dat", "data_001.farc", "data.sdat", "patches/cumulative.txt"):
                (usr / nom).unlink()
            shutil.rmtree(usr / "gamedata")
            (usr / "patches/patch_0126.farc").write_bytes(b"maj")

        cas = {
            "intacte": (lambda _usr: None, None),
            "sans hash.dat": (lambda usr: (usr / "hash.dat").unlink(), PAS_DE_HASH),
            "hash.dat un lien": (
                lien_vers_ailleurs,
                "USRDIR/hash.dat est un lien, pas un fichier ordinaire",
            ),
            "patch_0127.farc": (
                lambda usr: (usr / "patches/patch_0127.farc").write_bytes(b"maj"),
                "mises à jour pas encore fusionnées par le jeu: patch_0127.farc",
            ),
            "cumulative.txt 0100": (
                lambda usr: (usr / "patches/cumulative.txt").write_bytes(b"0100"),
                "USRDIR/patches/cumulative.txt dit '0100' et le PARAM.SFO 01.26: la fusion "
                "n'est pas celle de cette version",
            ),
            "sans cumulative.txt": (
                lambda usr: (usr / "patches/cumulative.txt").unlink(),
                "pas de USRDIR/patches/cumulative.txt: les mises à jour ne sont pas fusionnées",
            ),
            "outil seul": (outil_seul, PAS_DE_HASH),
        }
        for nom, (changer, raison) in cas.items():
            with self.subTest(nom), tempfile.TemporaryDirectory() as temporaire:
                contexte = lbp_c(Path(temporaire), LBP3)
                changer(partage(contexte) / "game/BCES01663/USRDIR")
                docker = essai.FauxDocker()
                _plan, journal, erreur = en_prive(contexte, docker)
                self.assertIsNone(erreur)
                self.assertEqual(docker.appels, [])
                if raison is None:
                    self.assertEqual(modes(journal), ["lecture-c"])
                    self.assertTrue((titre_de(contexte) / "ICON0.PNG").is_symlink())
                    continue
                self.assertEqual(modes(journal), ["prive"])
                self.assertEqual(journal[0]["raison"], SANS_C + raison)
                self.assertFalse(titre_de(contexte).exists())
                self.assertEqual(disposition_du_journal(journal), [])

    def test_un_emplacement_qui_a_sa_propre_installation_ne_prend_jamais_la_disposition_c(self):
        """La règle du propriétaire: l'installation d'une personne n'est ni retirée ni
        déplacée. Celle que la copie privée ou le disque ont faite dans l'emplacement reste
        telle quelle, même faite de fichiers que la disposition C a aussi (un PARAM.SFO, un
        EBOOT.BIN), et la salle joue sa copie privée. Le témoin: un emplacement neuf, avec le
        même partage, prend la disposition C."""
        cas = {
            "installée par le jeu": (
                "USRDIR/EBOOT.BIN",
                "USRDIR/data.farc",
                "USRDIR/gamedata/audio/musique.fsb",
                "USRDIR/output/dl",
            ),
            "des fichiers seuls": ("USRDIR/EBOOT.BIN",),
            "aucune": None,
        }
        for nom, fichiers in cas.items():
            with self.subTest(nom), tempfile.TemporaryDirectory() as temporaire:
                contexte = lbp_c(Path(temporaire), LBP2)
                propre = (
                    dossier_de_jeu(titre_de(contexte), *fichiers) if fichiers is not None else None
                )
                avant = arbre(propre) if propre is not None else None
                _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
                self.assertIsNone(erreur)
                if propre is None:
                    self.assertEqual(modes(journal), ["lecture-c"])
                    continue
                self.assertEqual(modes(journal), ["prive"])
                self.assertEqual(
                    journal[0]["raison"],
                    SANS_C + "l'emplacement a sa propre installation de ce titre, gardée et mise à "
                    "jour par la copie privée" + RELIES_EN_PRIVE,
                )
                self.assertEqual(arbre(propre), avant)
                self.assertEqual(disposition_du_journal(journal), [])

    def test_quand_la_marque_tombe_la_disposition_c_d_hier_est_defaite_avant_la_copie_privee(self):
        """Le propriétaire installe une mise à jour, que personne n'a encore fusionnée: le
        partage perd sa marque. La salle C d'hier laisse son dossier: la salle défait ce
        qu'elle y avait fait (liens, copie d'EBOOT.BIN, le PARAM.SFO de RPCS3, le output
        privé), dit au journal ce qui part, puis installe sa copie privée dans un dossier sans
        aucun lien mort (le trou nommé par le labo lbp-lecteur). Au départ suivant, la marque
        revenue, l'emplacement a sa propre installation: il la garde."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = contexte_lbp2(racine)
            maj1, maj2, costume, dlc0 = chaine_de_littlebigplanet_2(racine)
            outil(contexte, maj1, maj2, costume, dlc0)
            source = partage(contexte) / "game/BCES00850"
            # L'écrivain a joué: l'installation du jeu, la fusion de la 01.33.
            completer = partage_a_jour(racine / "modele", "bces00850")
            for chemin in sorted(completer.rglob("*")):
                cible = source / chemin.relative_to(completer)
                if chemin.is_dir():
                    cible.mkdir(exist_ok=True)
                elif chemin.name != "PARAM.SFO" and not cible.exists():
                    shutil.copyfile(chemin, cible)
            hier = disposition_d_hier(contexte)
            sien = arbre(a_soi(contexte))
            maj3 = essai.paquet(racine / "maj-0134.pkg", LBP2_MAJ, drm=3, drapeaux=MISE_A_JOUR)
            with maj3.open("r+b") as fichier:
                fichier.seek(-2, os.SEEK_END)
                fichier.write(b"!!")
            outil(contexte, maj3)
            (source / "USRDIR/patches/patch_0134.farc").write_bytes(b"maj")
            docker = essai.FauxDocker(versions=VERSIONS)
            _plan, journal, erreur = en_prive(contexte, docker)
            self.assertIsNone(erreur)
            self.assertEqual(modes(journal), ["prive"])
            self.assertEqual(
                journal[0]["raison"],
                SANS_C
                + "mises à jour pas encore fusionnées par le jeu: patch_0134.farc"
                + RELIES_EN_PRIVE,
            )
            (ligne,) = disposition_du_journal(journal)
            self.assertEqual(
                (ligne["disposition_c_rpcs3"], ligne["titre"], ligne["output"]),
                ("defaite", "BCES00850", ["brg_patch.map", "dad_cache", "dl"]),
            )
            self.assertEqual(len(docker.runs()), 4)
            self.assertFalse(any(p.is_symlink() for p in hier.rglob("*")), list(hier.rglob("*")))
            self.assertFalse((hier / "USRDIR/output").exists())
            self.assertFalse((hier / "USRDIR/EBOOT.BIN").exists())
            self.assertEqual(disque.psf((hier / "PARAM.SFO").read_bytes())["APP_VER"], "01.34")
            self.assertEqual(arbre(jeu_de(contexte) / "BCES00850_USER1"), sien)
            # L'écrivain fusionne la 01.34: la marque revient, l'installation de
            # l'emplacement reste.
            (source / "USRDIR/patches/patch_0134.farc").unlink()
            (source / "USRDIR/patches/cumulative.txt").write_bytes(b"0134")
            avant = arbre(hier)
            docker = essai.FauxDocker(versions=VERSIONS)
            _plan, journal, erreur = en_prive(contexte, docker)
            self.assertIsNone(erreur)
            self.assertEqual(modes(journal), ["prive"])
            self.assertIn("sa propre installation", journal[0]["raison"])
            self.assertEqual(docker.appels, [])
            self.assertEqual(arbre(hier), avant)

    def test_defaire_le_output_prive_ne_suit_aucun_lien_et_borne_sa_profondeur(self):
        """Le output privé est écrit par le conteneur de l'emplacement: un lien vers un dossier
        de l'hôte s'y retire comme un lien, et ce dossier reste entier (D36). Des dossiers du
        jeu sur huit niveaux partent; un de plus, et la salle refuse au lieu de descendre sans
        fin. Le partage perd sa marque à chaque fois, pour que la salle défasse."""
        for niveaux, refus in ((8, False), (9, True)):
            with self.subTest(niveaux=niveaux), tempfile.TemporaryDirectory() as temporaire:
                contexte = lbp_c(Path(temporaire), LBP3)
                _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
                self.assertEqual(modes(journal), ["lecture-c"])
                hote = Path(temporaire) / "hote"
                (hote / "dedans").mkdir(parents=True)
                (hote / "dedans/precieux").write_bytes(b"a l'hote")
                output = titre_de(contexte) / "USRDIR/output"
                (output / "ailleurs").symlink_to(hote)
                profond = output.joinpath(*[f"n{rang}" for rang in range(niveaux)])
                profond.mkdir(parents=True)
                (profond / "cache").write_bytes(b"cache du jeu")
                (partage(contexte) / "game/BCES01663/USRDIR/hash.dat").unlink()
                _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
                self.assertTrue((hote / "dedans/precieux").is_file(), "l'hôte garde son dossier")
                if refus:
                    self.assertIsInstance(erreur, ValueError)
                    self.assertIn("deeper than 8 levels", str(erreur))
                    continue
                self.assertIsNone(erreur)
                self.assertEqual(modes(journal), ["prive"])
                self.assertFalse(titre_de(contexte).exists())
                (ligne,) = disposition_du_journal(journal)
                self.assertEqual(
                    ligne["output"], ["ailleurs", "brg_patch.map", "brg_patch.map.csv", "dl", "n0"]
                )

    def test_un_dossier_qui_mele_la_disposition_c_et_autre_chose_refuse_la_salle(self):
        """Des liens de la disposition C et ce qu'elle ne fait jamais: un vrai dossier dans
        USRDIR (une installation par-dessus), un fichier au premier niveau, un lien vers
        ailleurs. Ni la disposition C ni la copie privée ne le remplacent: la salle refuse,
        avant toute commande, le dit au journal et ne change rien, avec ou sans la marque.
        Les témoins: le fichier provisoire que RPCS3 laisse s'il meurt en réécrivant le
        PARAM.SFO, et rien de plus, donnent la disposition C."""
        cas = {
            "un vrai dossier dans USRDIR": ("USRDIR/installation/musique.fsb", True),
            "un fichier au premier niveau": ("notes.bin", True),
            "un lien vers ailleurs": ("lien", True),
            "le fichier provisoire de RPCS3": ("\uff04PARAM.SFO.4Fq2Zx.tmp", False),
            "rien de plus": (None, False),
        }
        for nom, (ajout, refus) in cas.items():
            for marque in (True, False):
                with (
                    self.subTest(nom, marque=marque),
                    tempfile.TemporaryDirectory() as temporaire,
                ):
                    contexte = lbp_c(Path(temporaire), LBP2)
                    hier = disposition_d_hier(contexte)
                    if ajout == "lien":
                        (hier / "PIC1.PNG").symlink_to("/run-data/ailleurs/PIC1.PNG")
                    elif ajout is not None:
                        (hier / ajout).parent.mkdir(parents=True, exist_ok=True)
                        (hier / ajout).write_bytes(b"autre chose")
                    if not marque:
                        (partage(contexte) / "game/BCES00850/USRDIR/hash.dat").unlink()
                    avant = arbre(hier)
                    docker = essai.FauxDocker()
                    _plan, journal, erreur = en_prive(contexte, docker)
                    self.assertEqual(docker.appels, [])
                    if not refus:
                        self.assertIsNone(erreur)
                        self.assertEqual(modes(journal), ["lecture-c" if marque else "prive"])
                        continue
                    self.assertIsInstance(erreur, ValueError)
                    self.assertIn("mixes the C layout", str(erreur))
                    self.assertEqual(modes(journal), [])
                    (ligne,) = disposition_du_journal(journal)
                    self.assertEqual(
                        (ligne["disposition_c_rpcs3"], ligne["refus"]), (None, str(erreur))
                    )
                    self.assertEqual(arbre(hier), avant)

    def test_un_titre_hors_de_la_table_c_ne_change_pas(self):
        """LittleBigPlanet en édition standard (BCES00141) n'est pas dans la bibliothèque et
        aucun labo ne l'a joué dans la disposition C: avec le même partage à jour et marqué,
        sa salle joue en privé comme avant, et un dossier de la forme C dans son emplacement
        n'est ni refait ni défait."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, choix="joueur-ami", titre="bces00141")
            partage_a_jour(partage(contexte), "bces00141", modele=LBP1)
            hier = disposition_d_hier(contexte)
            avant = arbre(hier)
            docker = essai.FauxDocker()
            _plan, journal, erreur = en_prive(contexte, docker)
            self.assertIsNone(erreur)
            self.assertEqual(modes(journal), ["prive"])
            self.assertEqual(journal[0]["raison"], SANS_MARQUE)
            self.assertEqual(disposition_du_journal(journal), [])
            self.assertEqual(arbre(hier), avant)

    def test_la_salle_qui_ecrit_laisse_la_disposition_c_de_l_emplacement_telle_quelle(self):
        """La salle qui écrit monte le dev_hdd0/game du partage par-dessus celui de
        l'emplacement: la disposition C d'hier y reste, cachée, pour la prochaine lecture."""
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = lbp_c(Path(temporaire), LBP2)
            hier = disposition_d_hier(contexte)
            avant = arbre(hier)
            plan, journal = preparer(contexte)
            self.assertEqual(modes(journal), ["ecriture"])
            self.assertEqual(disposition_du_journal(journal), [])
            self.assertEqual(arbre(hier), avant)
            self.assertIn(f"{partage(contexte)}/game:{JEU}", montes(plan))

    def test_au_dela_de_leurs_bornes_les_niveaux_du_partage_ne_donnent_pas_la_disposition_c(
        self,
    ):
        """Chaque niveau que la disposition C lit dans le partage a sa borne, mesurée sur les
        partages du labo: 64 entrées pour le dossier du titre (7 au labo), 128 pour USRDIR
        (38), 64 pour USRDIR/output (6), 128 pour USRDIR/patches (30). À la borne, la
        disposition C; une de plus, la copie privée, et la raison le dit."""
        cas = {
            "": (64, "", "le dossier BCES01663 du partage tient 65 entrées, plus que les 64 lues"),
            "USRDIR": (
                128,
                ".edat",
                "USRDIR du partage tient 129 entrées, plus que les 128 lues",
            ),
            "USRDIR/output": (
                64,
                "",
                "USRDIR/output du partage tient 65 entrées, plus que les 64 lues",
            ),
            "USRDIR/patches": (
                128,
                ".farc.csv",
                "USRDIR/patches tient 129 entrées, plus que les 128 lues",
            ),
        }
        for niveau, (borne, suffixe, raison) in cas.items():
            for de_plus in (0, 1):
                with (
                    self.subTest(niveau or "titre", de_plus=de_plus),
                    tempfile.TemporaryDirectory() as temporaire,
                ):
                    contexte = lbp_c(Path(temporaire), LBP3)
                    dossier = partage(contexte) / "game/BCES01663" / niveau
                    for rang in range(borne + de_plus - len(os.listdir(dossier))):
                        (dossier / f"extra_{rang:04}{suffixe or '.bin'}").write_bytes(b"")
                    self.assertEqual(len(os.listdir(dossier)), borne + de_plus)
                    _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
                    self.assertIsNone(erreur)
                    if not de_plus:
                        self.assertEqual(modes(journal), ["lecture-c"])
                        continue
                    self.assertEqual(modes(journal), ["prive"])
                    self.assertEqual(journal[0]["raison"], SANS_C + raison)
                    self.assertFalse(titre_de(contexte).exists())

    def test_eboot_est_toujours_une_copie_et_output_toujours_un_vrai_dossier(self):
        """RPCS3 résout le chemin de l'exécutable: relié, EBOOT.BIN fait jouer le disque
        (salles c4, c5); output relié en lecture seule tue la partie (c12). Un emplacement
        que le premier prototype a laissé ainsi est refait: une copie, un vrai dossier. Les
        jumeaux du partage: sans EBOOT.BIN, EBOOT.BIN relié ailleurs, ou output relié,
        la disposition C n'est pas prise."""
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = lbp_c(Path(temporaire), LBP3)
            hier = disposition_d_hier(contexte, eboot_lie=True, output_lie=True)
            self.assertTrue((hier / "USRDIR/EBOOT.BIN").is_symlink())
            _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
            self.assertIsNone(erreur)
            self.assertEqual(modes(journal), ["lecture-c"])
            eboot, output = hier / "USRDIR/EBOOT.BIN", hier / "USRDIR/output"
            self.assertFalse(eboot.is_symlink())
            self.assertEqual(
                eboot.read_bytes(),
                (partage(contexte) / "game/BCES01663/USRDIR/EBOOT.BIN").read_bytes(),
            )
            self.assertTrue(output.is_dir() and not output.is_symlink())
            self.assertTrue((output / "dl").is_file())

        def lier(chemin: Path) -> None:
            ailleurs = chemin.parents[5] / f"ailleurs-{chemin.name}"
            chemin.rename(ailleurs)
            chemin.symlink_to(ailleurs)

        cas = {
            "sans EBOOT.BIN": (
                lambda usr: (usr / "EBOOT.BIN").unlink(),
                "USRDIR/EBOOT.BIN du partage est absent",
            ),
            "EBOOT.BIN relié": (
                lambda usr: lier(usr / "EBOOT.BIN"),
                "USRDIR/EBOOT.BIN du partage est un lien",
            ),
            "output relié": (
                lambda usr: lier(usr / "output"),
                "USRDIR/output du partage est un lien, pas un dossier",
            ),
        }
        for nom, (changer, raison) in cas.items():
            with self.subTest(nom), tempfile.TemporaryDirectory() as temporaire:
                contexte = lbp_c(Path(temporaire), LBP3)
                changer(partage(contexte) / "game/BCES01663/USRDIR")
                _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
                self.assertIsNone(erreur)
                self.assertEqual(modes(journal), ["prive"])
                self.assertEqual(journal[0]["raison"], SANS_C + raison)
                self.assertFalse(titre_de(contexte).exists())

    def test_dl_se_seme_seulement_depuis_un_fichier_ordinaire_du_partage(self):
        """Le output privé reçoit dl du partage s'il ne l'a pas, creux; un dl du partage relié
        ailleurs, ou absent, ne se sème pas: le jeu crée le sien (salle c2)."""
        for cas in ("relié", "absent"):
            with self.subTest(cas), tempfile.TemporaryDirectory() as temporaire:
                contexte = lbp_c(Path(temporaire), LBP3)
                dl = partage(contexte) / "game/BCES01663/USRDIR/output/dl"
                if cas == "relié":
                    ailleurs = Path(temporaire) / "ailleurs-dl"
                    dl.rename(ailleurs)
                    dl.symlink_to(ailleurs)
                else:
                    dl.unlink()
                _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
                self.assertIsNone(erreur)
                self.assertEqual(modes(journal), ["lecture-c"])
                (ligne,) = disposition_du_journal(journal)
                self.assertEqual(ligne["semes"], [])
                self.assertFalse((titre_de(contexte) / "USRDIR/output/dl").exists())

    def test_dl_seme_reste_creux_meme_quand_le_partage_l_a_ecrit_plein(self):
        """Un dl de zéros écrits pour de vrai dans le partage (sans trou) se sème creux: seuls
        ses blocs non nuls arrivent sur le disque de l'emplacement. Le jumeau de
        `test_la_deuxieme_salle_…`, dont le dl du partage a déjà ses trous."""
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = lbp_c(Path(temporaire), LBP3)
            dl = partage(contexte) / "game/BCES01663/USRDIR/output/dl"
            dl.write_bytes(bytes(1 << 20) + DL_DONNEES + bytes(DL_OCTETS - (1 << 20)))
            self.assertFalse(creux(dl))
            _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
            self.assertIsNone(erreur)
            self.assertEqual(modes(journal), ["lecture-c"])
            seme = titre_de(contexte) / "USRDIR/output/dl"
            self.assertEqual(seme.read_bytes(), dl.read_bytes())
            self.assertTrue(creux(seme))

    def test_la_copie_et_la_partie_neuve_d_un_emplacement_dans_la_disposition_c(self):
        """`backup` copie dev_hdd0/home et le dossier de la personne, rien du dossier du
        titre: ni liens, ni la copie d'EBOOT.BIN, ni dl. Une « partie neuve » (le worker
        renomme l'emplacement en entier dans history/) garde la disposition telle quelle dans
        l'archive; la salle suivante refait la sienne dans l'emplacement neuf."""
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = lbp_c(Path(temporaire), LBP3)
            _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
            self.assertIsNone(erreur)
            self.assertEqual(modes(journal), ["lecture-c"])
            copie, _lignes = sauvegarder(contexte.emplacement)
            self.assertIsNotNone(copie)
            self.assertEqual(sorted(os.listdir(copie / "game")), ["BCES01663_USER1"])
            self.assertFalse(any(p.is_symlink() for p in copie.rglob("*")))
            self.assertFalse(any(p.name in ("EBOOT.BIN", "dl") for p in copie.rglob("*")))
            dans_l_archive = arbre(titre_de(contexte))
            archive = partie_neuve(contexte.emplacement)
            self.assertEqual(
                arbre(archive.joinpath(*RPCS3.parts, "dev_hdd0/game/BCES01663")), dans_l_archive
            )
            _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
            self.assertIsNone(erreur)
            self.assertEqual(modes(journal), ["lecture-c"])
            self.assertFalse((jeu_de(contexte) / "BCES01663_USER1").exists())
            self.assertFalse((titre_de(contexte) / "USRDIR/EBOOT.BIN").is_symlink())


class RevueDeLaDispositionC(unittest.TestCase):
    """Ce que la revue de la disposition C a trouvé (5 décembre 2026, la nuit), un essai par
    défaut, rouge avant sa correction."""

    def test_un_ecrit_court_du_dl_seme_est_complete(self):
        """`os.pwrite` peut écrire moins que demandé (un disque presque plein): le dl semé tient
        quand même chaque octet du partage, jamais des zéros à la place de ses données. Une
        écriture qui n'avance plus refuse la salle au lieu de tourner sans fin."""
        vrai = os.pwrite

        def un_octet(fd, octets, position):
            # Les données du dl d'essai sont au début de leur bloc: un écrit de la moitié
            # les prendrait toutes.
            return vrai(fd, bytes(octets)[:1], position)

        with tempfile.TemporaryDirectory() as temporaire:
            contexte = lbp_c(Path(temporaire), LBP3)
            with patch("os.pwrite", un_octet):
                _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
            self.assertIsNone(erreur)
            self.assertEqual(modes(journal), ["lecture-c"])
            seme = titre_de(contexte) / "USRDIR/output/dl"
            source = partage(contexte) / "game/BCES01663/USRDIR/output/dl"
            self.assertEqual(seme.read_bytes(), source.read_bytes())
            self.assertTrue(creux(seme))
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = lbp_c(Path(temporaire), LBP3)
            with patch("os.pwrite", lambda _fd, _octets, _position: 0):
                _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
            self.assertIsInstance(erreur, OSError)
            self.assertEqual(erreur.errno, errno.ENOSPC)
            self.assertFalse((titre_de(contexte) / "USRDIR/output/dl").exists())

    def test_la_ligne_defaite_ne_nomme_que_les_fichiers_retires(self):
        """La disposition d'une salle morte avant RPCS3 et avant la copie d'EBOOT.BIN: son
        PARAM.SFO est encore un lien (compté parmi les liens), et EBOOT.BIN manque. Défaite
        quand le partage perd sa marque, sa ligne ne nomme aucun fichier. Le témoin, la
        disposition d'hier entière: le PARAM.SFO de RPCS3 et la copie d'EBOOT.BIN."""
        for cas, fichiers in (
            ("morte avant RPCS3", []),
            ("entière", ["PARAM.SFO", "USRDIR/EBOOT.BIN"]),
        ):
            with self.subTest(cas), tempfile.TemporaryDirectory() as temporaire:
                contexte = lbp_c(Path(temporaire), LBP3)
                hier = disposition_d_hier(contexte)
                if not fichiers:
                    (hier / "PARAM.SFO").unlink()
                    (hier / "PARAM.SFO").symlink_to(f"{LECTURE}/BCES01663/PARAM.SFO")
                    (hier / "USRDIR/EBOOT.BIN").unlink()
                liens_d_hier = len(les_liens(hier)) + len(les_liens(hier / "USRDIR"))
                (partage(contexte) / "game/BCES01663/USRDIR/hash.dat").unlink()
                _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
                self.assertIsNone(erreur)
                self.assertEqual(modes(journal), ["prive"])
                (ligne,) = disposition_du_journal(journal)
                self.assertEqual(
                    (ligne["disposition_c_rpcs3"], ligne["liens"], ligne["fichiers"]),
                    ("defaite", liens_d_hier, fichiers),
                )
                self.assertFalse(hier.exists())

    def test_un_refus_pendant_la_defaite_le_dit_au_journal_avant_de_rien_retirer(self):
        """La défaite mesure le output privé avant de retirer quoi que ce soit. Neuf niveaux de
        dossiers: la salle refuse, le dit au journal (`disposition_c_rpcs3` à None et son
        `refus`), et le dossier du titre reste entier, copie d'EBOOT.BIN comprise, si bien que
        le départ suivant le reconnaît encore."""
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = lbp_c(Path(temporaire), LBP3)
            _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
            self.assertEqual(modes(journal), ["lecture-c"])
            output = titre_de(contexte) / "USRDIR/output"
            profond = output.joinpath(*[f"n{rang}" for rang in range(9)])
            profond.mkdir(parents=True)
            (profond / "cache").write_bytes(b"cache du jeu")
            (partage(contexte) / "game/BCES01663/USRDIR/hash.dat").unlink()
            avant = arbre(titre_de(contexte))
            _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
            self.assertIsInstance(erreur, ValueError)
            self.assertIn("deeper than 8 levels", str(erreur))
            self.assertEqual(
                disposition_du_journal(journal),
                [{"disposition_c_rpcs3": None, "refus": str(erreur)}],
            )
            self.assertEqual(arbre(titre_de(contexte)), avant)
            self.assertEqual(adaptateur.forme_c(contexte.emplacement, "BCES01663").etat, "c")

    def test_une_erreur_du_systeme_pendant_la_defaite_se_dit_au_journal(self):
        """Un dossier du output privé que son conteneur a fermé en écriture: la défaite échoue
        sur une erreur du système, et le journal le dit comme un refus."""
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = lbp_c(Path(temporaire), LBP3)
            _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
            self.assertEqual(modes(journal), ["lecture-c"])
            ferme = titre_de(contexte) / "USRDIR/output/dad_cache"
            ferme.mkdir()
            (ferme / "cache").write_bytes(b"cache du jeu")
            (partage(contexte) / "game/BCES01663/USRDIR/hash.dat").unlink()
            ferme.chmod(0o500)
            try:
                _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
            finally:
                ferme.chmod(0o700)
            self.assertIsInstance(erreur, PermissionError)
            self.assertEqual(
                disposition_du_journal(journal),
                [{"disposition_c_rpcs3": None, "refus": str(erreur)}],
            )

    def test_le_output_prive_a_sa_borne_au_premier_niveau(self):
        """Le output privé est écrit par le conteneur de l'emplacement, et chaque départ en
        relit le premier niveau. Comme les autres niveaux de l'emplacement, au plus le double
        de OUTPUT_MAX, 128 entrées: à la borne, la disposition C se refait et garde ce que le
        jeu y a mis; une de plus, le dossier est mêlé, et la salle refuse avant toute
        commande, le dit au journal et ne change rien."""
        for de_plus in (0, 1):
            with self.subTest(de_plus=de_plus), tempfile.TemporaryDirectory() as temporaire:
                contexte = lbp_c(Path(temporaire), LBP3)
                _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
                self.assertEqual(modes(journal), ["lecture-c"])
                output = titre_de(contexte) / "USRDIR/output"
                for rang in range(128 + de_plus - len(os.listdir(output))):
                    (output / f"ecrit_{rang:04}").write_bytes(b"")
                self.assertEqual(len(os.listdir(output)), 128 + de_plus)
                avant = arbre(titre_de(contexte))
                docker = essai.FauxDocker()
                _plan, journal, erreur = en_prive(contexte, docker)
                self.assertEqual(docker.appels, [])
                if not de_plus:
                    self.assertIsNone(erreur)
                    self.assertEqual(modes(journal), ["lecture-c"])
                    self.assertEqual(arbre(titre_de(contexte)), avant)
                    continue
                self.assertIsInstance(erreur, ValueError)
                self.assertIn("USRDIR/output: 129", str(erreur))
                self.assertEqual(
                    disposition_du_journal(journal),
                    [{"disposition_c_rpcs3": None, "refus": str(erreur)}],
                )
                self.assertEqual(arbre(titre_de(contexte)), avant)

    def test_defaire_un_output_prive_trop_plein_refuse_avant_de_rien_retirer(self):
        """Sous le premier niveau, le output privé n'a pas de borne par dossier: la défaite
        compte ses entrées, à tous les niveaux, avant d'en retirer une. À sa borne, 16 384
        (VIDER_MAX), elle les retire toutes; une de plus, la salle refuse, le dit au journal, et
        le dossier du titre reste entier."""
        borne = 16384
        for de_plus in (0, 1):
            with self.subTest(de_plus=de_plus), tempfile.TemporaryDirectory() as temporaire:
                contexte = lbp_c(Path(temporaire), LBP3)
                _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
                self.assertEqual(modes(journal), ["lecture-c"])
                output = titre_de(contexte) / "USRDIR/output"
                cache = output / "dad_cache"
                cache.mkdir()
                deja = len(list(output.rglob("*")))
                fd = os.open(cache, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    for rang in range(borne + de_plus - deja):
                        os.close(os.open(f"c{rang}", os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=fd))
                finally:
                    os.close(fd)
                self.assertEqual(len(list(output.rglob("*"))), borne + de_plus)
                (partage(contexte) / "game/BCES01663/USRDIR/hash.dat").unlink()
                eboot = (titre_de(contexte) / "USRDIR/EBOOT.BIN").read_bytes()
                _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
                if not de_plus:
                    self.assertIsNone(erreur)
                    self.assertEqual(modes(journal), ["prive"])
                    self.assertFalse(titre_de(contexte).exists())
                    (ligne,) = disposition_du_journal(journal)
                    self.assertEqual(ligne["output_entrees"], 4)
                    continue
                self.assertIsInstance(erreur, ValueError)
                self.assertIn(f"more than {borne} entries", str(erreur))
                self.assertEqual(
                    disposition_du_journal(journal),
                    [{"disposition_c_rpcs3": None, "refus": str(erreur)}],
                )
                self.assertEqual(len(list(output.rglob("*"))), borne + 1)
                self.assertEqual((titre_de(contexte) / "USRDIR/EBOOT.BIN").read_bytes(), eboot)

    def test_l_eboot_du_partage_n_est_copie_que_s_il_est_un_executable_entier(self):
        """La disposition C copie USRDIR/EBOOT.BIN du partage tel quel. Vide, sans « SCE\\0 »,
        l'en-tête des exécutables signés de la PS3 (ceux des trois partages du labo l'ont, lus
        le 5 décembre 2026), ou changé pendant sa lecture: la disposition C n'est pas prise, la
        salle joue sa copie privée, faite des paquets du propriétaire, et la raison le dit. Le
        témoin, le même partage sans changement, donne la disposition C. Le changement se fait
        entre les deux lectures de sa taille et de sa date, par la fonction qui lit les octets
        (`lire_jusqu_a`), à la place de l'outil des contenus qui l'écrirait en même temps."""

        def grandit_pendant(eboot: Path, reelle):
            def lire(fd: int, limite: int) -> bytes:
                octets = reelle(fd, limite)
                with eboot.open("ab") as ecrit:
                    ecrit.write(b"suite ecrite pendant la lecture")
                return octets

            return lire

        cas = {
            "entier": (None, None),
            "vide": (b"", "est vide"),
            "sans en-tête": (
                b"\x7fELF un executable dechiffre",
                "ne commence pas par « SCE\\0 », l'en-tête des exécutables de la PS3",
            ),
            "changé pendant sa lecture": ("pendant", "a changé pendant sa lecture"),
        }
        for nom, (octets, raison) in cas.items():
            with self.subTest(nom), tempfile.TemporaryDirectory() as temporaire:
                contexte = lbp_c(Path(temporaire), LBP3)
                lu = partage(contexte) / "game/BCES01663/USRDIR/EBOOT.BIN"
                avec = contextlib.ExitStack()
                if octets == "pendant":
                    # create=True: avant la correction, rien ne s'appelle ainsi, et l'essai
                    # tombe sur son assertion, pas sur le remplacement.
                    reelle = getattr(adaptateur, "lire_jusqu_a", None)
                    lire = grandit_pendant(lu, reelle)
                    avec.enter_context(patch.object(adaptateur, "lire_jusqu_a", lire, create=True))
                elif octets is not None:
                    lu.write_bytes(octets)
                with avec:
                    docker = essai.FauxDocker()
                    _plan, journal, erreur = en_prive(contexte, docker)
                self.assertIsNone(erreur)
                self.assertEqual(docker.appels, [])
                if raison is None:
                    self.assertEqual(modes(journal), ["lecture-c"])
                    continue
                self.assertEqual(modes(journal), ["prive"])
                self.assertEqual(
                    journal[0]["raison"], f"{SANS_C}USRDIR/EBOOT.BIN du partage {raison}"
                )
                self.assertFalse(titre_de(contexte).exists())


def lbp2_ecrit_et_fusionne(racine: Path):
    """LittleBigPlanet 2 tel que le propriétaire et un écrivain l'ont laissé: l'outil a installé
    deux mises à jour, un costume et un contenu de BCES00850DLC0, puis le jeu a installé ses
    données et fusionné la 01.33 (la marque de la disposition C). La personne de joueur-ami a
    son dossier dans son emplacement. Rend le contexte, et la mise à jour 01.34 que le
    propriétaire installera ensuite."""
    contexte = contexte_lbp2(racine)
    maj1, maj2, costume, dlc0 = chaine_de_littlebigplanet_2(racine)
    outil(contexte, maj1, maj2, costume, dlc0)
    source = partage(contexte) / "game/BCES00850"
    completer = partage_a_jour(racine / "modele", "bces00850")
    for chemin in sorted(completer.rglob("*")):
        cible = source / chemin.relative_to(completer)
        if chemin.is_dir():
            cible.mkdir(exist_ok=True)
        elif chemin.name != "PARAM.SFO" and not cible.exists():
            shutil.copyfile(chemin, cible)
    a_soi(contexte)
    maj3 = essai.paquet(racine / "maj-0134.pkg", LBP2_MAJ, drm=3, drapeaux=MISE_A_JOUR)
    with maj3.open("r+b") as fichier:
        fichier.seek(-2, os.SEEK_END)
        fichier.write(b"!!")
    return contexte, maj3


class VerrouDesLecteurs(unittest.TestCase):
    """L'outil des contenus réécrit en place le dossier du titre du partage, et tient le même
    verrou qu'une salle qui écrit: une salle qui arrivait pendant son passage lisait un partage
    à moitié écrit, et l'outil ne voyait pas une salle préparée dont le conteneur n'avait pas
    encore démarré (revue du 5 décembre 2026, la nuit, point 1). Chaque salle qui n'écrit pas le
    partage tient le verrou des lecteurs en partage, de sa préparation à l'arrêt de ses
    conteneurs; l'outil le prend seul pour tout son passage."""

    def test_une_salle_qui_arrive_pendant_l_outil_ne_lit_rien_du_partage(self):
        """Le propriétaire installe la 01.34 de LittleBigPlanet 2. RPCS3 extrait le paquet en
        place, entrée par entrée et sur plusieurs fils: EBOOT.BIN peut être à moitié écrit
        avant le PARAM.SFO et le patch_0134.farc, et la marque tient encore. Une deuxième salle
        qui arrive à ce moment-là refuse, sans rien relier ni copier dans son emplacement. Le
        témoin: la même salle, l'outil fini, joue sa copie privée (la 01.34 attend la fusion
        d'un écrivain)."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte, maj3 = lbp2_ecrit_et_fusionne(racine)
            eboot = partage(contexte) / "game/BCES00850/USRDIR/EBOOT.BIN"
            pendant = {}

            class SalleEnCours(essai.FauxDocker):
                def installer(self, argv):
                    entier = eboot.read_bytes()
                    eboot.write_bytes(entier[: len(entier) // 2])
                    pendant["salle"] = en_prive(contexte, essai.FauxDocker(), ecrivain=True)
                    return super().installer(argv)

            with contextlib.redirect_stdout(io.StringIO()):
                fini = contenus.installer(
                    contexte.config,
                    contexte.emplacement.parent,
                    [maj3],
                    executer=SalleEnCours(versions=VERSIONS),
                )
            self.assertEqual(fini, 0)
            _plan, journal, erreur = pendant["salle"]
            self.assertIsInstance(erreur, RuntimeError)
            self.assertIn("contenus.py is installing", str(erreur))
            self.assertIn("lecteurs.lock", str(erreur))
            self.assertEqual(modes(journal), [])
            self.assertFalse(titre_de(contexte).exists())
            self.assertFalse(any(p.is_symlink() for p in contexte.emplacement.rglob("*")))
            docker = essai.FauxDocker(versions=VERSIONS)
            _plan, journal, erreur = en_prive(contexte, docker)
            self.assertIsNone(erreur)
            self.assertEqual(modes(journal), ["prive"])
            self.assertIn("la fusion n'est pas celle de cette version", journal[0]["raison"])
            self.assertEqual(len(docker.runs()), 4)

    def test_l_outil_refuse_tant_qu_une_salle_lit_le_partage(self):
        """Une deuxième salle est préparée et l'écrivain a fini; son conteneur n'a pas encore
        démarré, et `docker ps` ne la montre pas. L'outil refuse quand même, avant tout
        conteneur, et nomme le verrou des lecteurs. La salle finie (`principal` ferme son
        `tenus` après l'arrêt de ses conteneurs), l'outil installe."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte, maj3 = lbp2_ecrit_et_fusionne(racine)
            _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
            self.assertIsNone(erreur)
            self.assertEqual(modes(journal), ["lecture-c"])
            docker = essai.FauxDocker(versions=VERSIONS)
            with (
                contextlib.redirect_stdout(io.StringIO()),
                self.assertRaises(contenus.RefusError) as refus,
            ):
                contenus.installer(
                    contexte.config, contexte.emplacement.parent, [maj3], executer=docker
                )
            self.assertIn("lecteurs.lock", str(refus.exception))
            self.assertEqual(docker.runs(), [])
            contexte.tenus.close()
            outil(contexte, maj3)
            self.assertEqual(
                disque.psf((partage(contexte) / "game/BCES00850/PARAM.SFO").read_bytes())[
                    "APP_VER"
                ],
                "01.34",
            )

    def test_deux_salles_lisent_le_meme_partage_en_meme_temps(self):
        """Le verrou des lecteurs se tient en partage: pendant la partie de l'écrivain, une
        deuxième et une troisième salle lisent le même partage, chacune dans la disposition
        C. Le jumeau: l'outil, lui, le prend seul, et refuse tant que l'une d'elles le tient."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte, maj3 = lbp2_ecrit_et_fusionne(racine)
            troisieme = voisin(contexte, "joueur-tiers")
            with autre_salle(partage(contexte)):
                for salle in (contexte, troisieme):
                    _plan, journal, erreur = en_prive(salle, essai.FauxDocker(), ecrivain=True)
                    self.assertIsNone(erreur)
                    self.assertEqual(modes(journal), ["lecture-c"])
            contexte.tenus.close()
            docker = essai.FauxDocker(versions=VERSIONS)
            with (
                contextlib.redirect_stdout(io.StringIO()),
                self.assertRaises(contenus.RefusError) as refus,
            ):
                contenus.installer(
                    contexte.config, contexte.emplacement.parent, [maj3], executer=docker
                )
            self.assertIn("lecteurs.lock", str(refus.exception))
            troisieme.tenus.close()
            outil(contexte, maj3)


class BornesDeLaDispositionC(unittest.TestCase):
    """Chaque borne et chaque branche de la disposition C que rien ne faisait échouer (revue du
    5 décembre 2026, la nuit, point 4): un mutant de chacune passait tous les essais. Chaque
    essai a son témoin à la borne, ou sans le changement, qui donne la disposition C."""

    def test_dl_ne_se_seme_que_jusqu_a_sa_borne(self):
        """Un dl du partage de SEME_MAX octets (256 Mio, creux ici comme au labo) se sème, creux
        lui aussi; un octet de plus, il ne se sème pas, et le jeu crée le sien."""
        borne = 256 << 20
        for de_plus in (0, 1):
            with self.subTest(de_plus=de_plus), tempfile.TemporaryDirectory() as temporaire:
                contexte = lbp_c(Path(temporaire), LBP3)
                dl = partage(contexte) / "game/BCES01663/USRDIR/output/dl"
                dl.unlink()
                with dl.open("wb") as fichier:
                    fichier.truncate(borne + de_plus)
                _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
                self.assertIsNone(erreur)
                self.assertEqual(modes(journal), ["lecture-c"])
                (ligne,) = disposition_du_journal(journal)
                seme = titre_de(contexte) / "USRDIR/output/dl"
                if de_plus:
                    self.assertEqual(ligne["semes"], [])
                    self.assertFalse(seme.exists())
                    continue
                self.assertEqual(ligne["semes"], ["dl"])
                self.assertEqual(seme.stat().st_size, borne)
                self.assertTrue(creux(seme))

    def test_un_eboot_du_partage_au_dela_de_sa_borne_donne_la_copie_privee(self):
        """Un EBOOT.BIN de EBOOT_MAX octets (64 Mio) se copie; un octet de plus, la disposition C
        n'est pas prise, et la raison le dit."""
        borne = 64 << 20
        for de_plus in (0, 1):
            with self.subTest(de_plus=de_plus), tempfile.TemporaryDirectory() as temporaire:
                contexte = lbp_c(Path(temporaire), LBP3)
                eboot = partage(contexte) / "game/BCES01663/USRDIR/EBOOT.BIN"
                with eboot.open("r+b") as fichier:
                    fichier.truncate(borne + de_plus)
                _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
                self.assertIsNone(erreur)
                copie = titre_de(contexte) / "USRDIR/EBOOT.BIN"
                if not de_plus:
                    self.assertEqual(modes(journal), ["lecture-c"])
                    self.assertEqual(empreinte(copie), empreinte(eboot))
                    continue
                self.assertEqual(modes(journal), ["prive"])
                self.assertEqual(
                    journal[0]["raison"],
                    f"{SANS_C}USRDIR/EBOOT.BIN du partage est plus grand que {borne} octets",
                )
                self.assertFalse(copie.exists())

    def test_les_niveaux_de_l_emplacement_ont_leur_borne(self):
        """Dans l'emplacement, un niveau de la disposition C tient au plus le double de celui du
        partage: 128 entrées au premier niveau, 256 dans USRDIR, chacune un lien de la forme C
        (ici vers une entrée que le partage n'a plus). À la borne, la disposition se refait et
        ces liens partent; une de plus, le dossier est mêlé et la salle refuse sans rien
        changer."""
        cas = {"": (128, "129 entrées"), "USRDIR": (256, "USRDIR: 257 entrées")}
        for niveau, (borne, dit) in cas.items():
            for de_plus in (0, 1):
                with (
                    self.subTest(niveau or "titre", de_plus=de_plus),
                    tempfile.TemporaryDirectory() as temporaire,
                ):
                    contexte = lbp_c(Path(temporaire), LBP3)
                    dossier = disposition_d_hier(contexte) / niveau
                    vise = f"{LECTURE}/BCES01663/{niveau}".rstrip("/")
                    for rang in range(borne + de_plus - len(os.listdir(dossier))):
                        (dossier / f"extra_{rang:04}").symlink_to(f"{vise}/extra_{rang:04}")
                    self.assertEqual(len(os.listdir(dossier)), borne + de_plus)
                    avant = arbre(titre_de(contexte))
                    docker = essai.FauxDocker()
                    _plan, journal, erreur = en_prive(contexte, docker)
                    self.assertEqual(docker.appels, [])
                    if not de_plus:
                        self.assertIsNone(erreur)
                        self.assertEqual(modes(journal), ["lecture-c"])
                        self.assertFalse(any(n.startswith("extra_") for n in os.listdir(dossier)))
                        continue
                    self.assertIsInstance(erreur, ValueError)
                    self.assertIn(
                        f"mixes the C layout with what it never makes ({dit}", str(erreur)
                    )
                    self.assertEqual(arbre(titre_de(contexte)), avant)

    def test_ce_que_le_jeu_ecrit_a_la_place_d_un_lien_du_output_reste_a_lui(self):
        """Le jeu réécrit brg_patch.map dans son output privé, par-dessus le lien de la
        disposition: au départ suivant, son fichier reste tel quel et la ligne du journal le
        nomme (`output_gardes`); brg_patch.map.csv, toujours un lien, est relié de nouveau."""
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = lbp_c(Path(temporaire), LBP3)
            _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
            self.assertEqual(modes(journal), ["lecture-c"])
            output = titre_de(contexte) / "USRDIR/output"
            (output / "brg_patch.map").unlink()
            (output / "brg_patch.map").write_bytes(b"carte que le jeu a reecrite")
            _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
            self.assertIsNone(erreur)
            self.assertEqual(modes(journal), ["lecture-c"])
            (ligne,) = disposition_du_journal(journal)
            self.assertEqual(
                (ligne["output_gardes"], ligne["output_relies"]),
                (["brg_patch.map"], ["brg_patch.map.csv"]),
            )
            self.assertFalse((output / "brg_patch.map").is_symlink())
            self.assertEqual(
                (output / "brg_patch.map").read_bytes(), b"carte que le jeu a reecrite"
            )

    def test_une_copie_d_eboot_coupee_par_une_salle_tuee_est_retiree(self):
        """Une salle tuée pendant la copie d'EBOOT.BIN laisse son nom provisoire
        (.EBOOT.BIN.c-partiel) à côté d'une copie entière: le dossier reste dans la disposition
        C, le départ suivant retire le fichier provisoire et garde la copie, identique."""
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = lbp_c(Path(temporaire), LBP3)
            _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
            self.assertEqual(modes(journal), ["lecture-c"])
            usr = titre_de(contexte) / "USRDIR"
            (usr / ".EBOOT.BIN.c-partiel").write_bytes(b"SCE\x00 coupe")
            _plan, journal, erreur = en_prive(contexte, essai.FauxDocker())
            self.assertIsNone(erreur)
            self.assertEqual(modes(journal), ["lecture-c"])
            (ligne,) = disposition_du_journal(journal)
            self.assertEqual(ligne["eboot"], "identique")
            self.assertFalse((usr / ".EBOOT.BIN.c-partiel").exists())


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
        self.assertEqual(vu(arguments[4]).controllers, 4)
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

    def test_la_copie_prend_aussi_les_dossiers_de_la_personne_et_rien_d_autre_de_game(self):
        """BCES00850_USER1 est à la personne; l'installation BCES00850, NPEA00243 (installé
        depuis le disque) et un contenu relié ne le sont pas. Un lien au nom d'un dossier de
        personne n'est ni suivi ni copié."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            slot = racine / "joueur-ami"
            hdd = slot / RPCS3 / "dev_hdd0"
            dossier_de_jeu(hdd / "game/BCES00850_USER1", "USRDIR/littlefart3")
            dossier_de_jeu(hdd / "game/BCES00850", "USRDIR/data.farc")
            dossier_de_jeu(hdd / "game/NPEA00243", "USRDIR/.keep")
            (hdd / "game/BCES00850DLC0").mkdir()
            (hdd / "game/BCES00850DLC0/USRDIR").symlink_to("/partage-rpcs3/game/BCES00850DLC0")
            ailleurs = racine / "ailleurs"
            dossier_de_jeu(ailleurs, "secret")
            (hdd / "game/BCES00141_USER1").symlink_to(ailleurs)
            sans_partie = adaptateur.backup(slot)
            self.assertIsNotNone(sans_partie, "sans dev_hdd0/home, le dossier est copié quand même")
            partie = hdd / "home/00000001/savedata/BCES00850-AUTOSAVE/GAME.DAT"
            partie.parent.mkdir(parents=True)
            partie.write_bytes(b"partie")
            copie = adaptateur.backup(slot)
            self.assertEqual(
                sorted(p.relative_to(copie).as_posix() for p in copie.rglob("*") if p.is_file()),
                [
                    "game/BCES00850_USER1/PARAM.SFO",
                    "game/BCES00850_USER1/USRDIR/littlefart3",
                    "home/00000001/savedata/BCES00850-AUTOSAVE/GAME.DAT",
                ],
            )


class C7Affichage(unittest.TestCase):
    def test_wayland_ne_demande_pas_xwayland_et_x11_une_seule_fois(self):
        with tempfile.TemporaryDirectory() as temporaire:
            wayland, _journal = preparer(preparation(Path(temporaire)))
        self.assertNotIn("NEL3AB_SWAY_X11", commun.variables(vu(wayland)))
        with tempfile.TemporaryDirectory() as temporaire:
            x11, _journal = preparer(preparation(Path(temporaire), replace(FICHE, display="x11")))
        self.assertEqual(commun.variables(vu(x11))["NEL3AB_SWAY_X11"], "1")


class Environnement(unittest.TestCase):
    def test_ni_mangohud_ni_les_variables_d_un_autre_moteur(self):
        with tempfile.TemporaryDirectory() as temporaire:
            plan, _journal = preparer(preparation(Path(temporaire)))
        noms = set(commun.variables(vu(plan)))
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
        trouvees = commun.variables(vu(plan))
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

    def test_le_dossier_cree_pendant_la_partie_rejoint_l_emplacement_avant_la_copie_d_apres(self):
        """La salle entière, `serve` remplacé par une partie qui fait ce que RPCS3 fait la
        première fois (BCES00850_USER1 dans le dev_hdd0/game monté, donc le partage), puis
        ce que `stop_engine` fait après `docker stop`: la copie de l'emplacement."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = essai.reglages_essai(racine, FICHE)
            (racine / "lbp2.iso").write_bytes(essai.disque("BCES00850"))
            (racine / "config.json").write_text(json.dumps(config))
            dossier = racine / "state" / LBP2 / PARTAGE
            copies = []

            def serve(_config, _rom, slot, _pads, plan, snapshot):
                demarrer(plan)
                dossier_de_jeu(dossier / "game/BCES00850_USER1", "USRDIR/bigfart1")
                copies.append(snapshot(slot))

            with patch.object(salle, "serve", serve), contextlib.redirect_stderr(io.StringIO()):
                salle.principal(
                    "ps3",
                    [str(racine / "lbp2.iso"), LBP2, "joueur-ami", str(racine / "runtime")],
                    {VARIABLE: str(racine / "config.json")},
                )
            slot = racine / "state" / LBP2 / "joueur-ami"
            sien = slot / RPCS3 / "dev_hdd0/game/BCES00850_USER1"
            self.assertTrue((sien / "USRDIR/bigfart1").is_file(), "le dossier reste au partage")
            self.assertFalse((dossier / "game/BCES00850_USER1").exists())
            (copie,) = copies
            self.assertTrue((copie / "game/BCES00850_USER1/USRDIR/bigfart1").is_file())
            self.assertNotIn(slot, adaptateur.ECRIVAINS, "la salle fermée n'écrit plus")

    def lbp(self, racine: Path, serve, choix: str = "joueur-ami") -> None:
        """`principal` de LittleBigPlanet 3 pour `choix`, `serve` remplacé par `serve`."""
        if not (racine / "config.json").exists():
            (racine / "lbp3.iso").write_bytes(essai.disque("BCES01663"))
            (racine / "config.json").write_text(json.dumps(essai.reglages_essai(racine, FICHE)))
        with patch.object(salle, "serve", serve), contextlib.redirect_stderr(io.StringIO()):
            salle.principal(
                "ps3",
                [str(racine / "lbp3.iso"), LBP3, choix, str(racine / "runtime")],
                {VARIABLE: str(racine / "config.json")},
            )

    def test_le_dossier_prete_revient_a_l_emplacement_avant_la_copie_d_apres(self):
        """La salle entière: la copie d'avant la partie prend le dossier dans l'emplacement;
        `serve` calcule le plan (le prêt), le jeu écrit dans le dossier prêté au partage;
        après `docker stop`, la copie le rend d'abord, puis le copie."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            slot = racine / "state" / LBP3 / "joueur-ami"
            sien = dossier_de_jeu(
                slot / RPCS3 / "dev_hdd0/game/BCES01663_USER1", "USRDIR/littlefart3"
            )
            avant = arbre(sien)
            dossier = racine / "state" / LBP3 / PARTAGE
            pendant, copies = [], []

            def serve(_config, _rom, slot, _pads, plan, snapshot):
                demarrer(plan)
                prete = dossier / "game/BCES01663_USER1"
                pendant.append((arbre(prete), sien.exists()))
                (prete / "USRDIR/playfart_12_349_1").write_bytes(b"niveau")
                copies.append(snapshot(slot))

            self.lbp(racine, serve)
            self.assertEqual(pendant, [(avant, False)])
            attendu = {**avant, "USRDIR/playfart_12_349_1": b"niveau"}
            self.assertEqual(arbre(sien), attendu)
            (copie,) = copies
            self.assertEqual(arbre(copie / "game/BCES01663_USER1"), attendu)
            (premiere,) = [c for c in (slot / "backups").iterdir() if c != copie]
            self.assertEqual(arbre(premiere / "game/BCES01663_USER1"), avant)
            self.assertFalse((dossier / "game/BCES01663_USER1").exists())
            self.assertFalse((dossier / PRETS).exists())

    def test_une_salle_qui_echoue_avant_l_arret_confirme_laisse_le_pret_au_preneur_suivant(self):
        """`serve` échoue après le prêt, sans `docker stop` confirmé: le moteur peut encore
        écrire, rien ne rend le dossier (ADR D73, deuxième amendement: un rendu depuis la
        fermeture de la salle a été écarté pour cette raison). Le registre le nomme; la
        prochaine salle qui prend le verrou, ici celle de la même personne, le rend d'abord."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            slot = racine / "state" / LBP3 / "joueur-ami"
            sien = dossier_de_jeu(
                slot / RPCS3 / "dev_hdd0/game/BCES01663_USER1", "USRDIR/littlefart3"
            )
            avant = arbre(sien)
            dossier = racine / "state" / LBP3 / PARTAGE

            def echoue(_config, _rom, _slot, _pads, plan, _snapshot):
                demarrer(plan)
                raise RuntimeError("Virtual controllers did not start")

            with self.assertRaises(RuntimeError):
                self.lbp(racine, echoue)
            self.assertFalse(sien.exists())
            self.assertEqual(arbre(dossier / "game/BCES01663_USER1"), avant)
            self.assertEqual(
                json.loads((dossier / PRETS).read_text())["dossiers"], ["BCES01663_USER1"]
            )
            vus = []

            def serve(_config, _rom, slot, _pads, plan, snapshot):
                vus.append(arbre(sien))
                demarrer(plan)
                snapshot(slot)

            self.lbp(racine, serve)
            self.assertEqual(vus, [avant])
            self.assertEqual(arbre(sien), avant)
            self.assertFalse((dossier / PRETS).exists())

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
                "moteurs.socle.elagage",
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


# --- L'atelier LittleBigPlanet (ADR D81) -----------------------------------------------

#: LittleBigPlanet 3, le disque, en minuscules comme le worker l'envoie.
LBP3 = "bces01663"
RESEAU_LBP = "nel3ab-lbp-jeu"
PORTEUR_LBP = "busybox@sha256:" + "dc2d74b2" * 8
#: Deux comptes d'essai: un NPID de chaque forme permise, un mot de passe dérivé chacun.
NPID_A, MDP_A = "Essai-A", "A1B2" * 16
NPID_B, MDP_B = "Essai_B", "C3D4" * 16
#: Un correctif d'essai, pas le fichier de Patchwork (sa licence n'est pas établie): ses
#: octets non ASCII doivent arriver tels quels.
CORRECTIF_ESSAI = {
    "imported_patch.yml": "Version: 1.2\n# Serveur local ™\n".encode(),
    "patch_config.yml": b"PPU-essai:\n  Serveur local:\n    Enabled: true\n",
}
#: Le correctif publié de LBP3 écrit aussi en 0x00d8429c et 0x00d842ec, au milieu de notre
#: exécutable: LBP3 s'est arrêté à 4:03 au labo (serveur/rapport.md, section 4).
CORRECTIF_QUI_PLANTE = b"Version: 1.2\n# Serveur local\n# 0x00d8429c 0x00d842ec\n"
#: Un modèle d'essai, relatif à `<profil>_USER1`.
MODELE_ESSAI = {
    "PARAM.SFO": b"PSF\x00 du modele",
    "USRDIR/bigfart8": b"la lune du modele",
    "USRDIR/littlefart14": b"la progression du modele",
}
#: Les dossiers de production qu'aucun essai de ce module n'ouvre (proposition de
#: l'atelier, section 3.11): ni la configuration de l'opérateur, ni l'état des salles.
PRODUCTION = tuple(
    str(Path.home() / dossier)
    for dossier in (".config/nel3ab", ".local/state/nel3ab", ".local/share/nel3ab")
)
#: Les événements d'audit d'une ouverture ou d'une écriture par chemin.
TOUCHES = ("open", "os.mkdir", "os.rename", "os.remove", "os.rmdir", "os.listdir", "os.scandir")
GARDE_ACTIVE = [False]
#: Le banc doré, pour relire ses scénarios LittleBigPlanet (docker/dore, posé par essai).
SCENARIOS = importlib.import_module("scenarios")


def garde_de_production(evenement: str, arguments: tuple) -> None:
    """Le crochet d'audit de ce module: tant qu'il est actif, toute ouverture sous un
    dossier de production lève avant que le système ne la fasse."""
    if not GARDE_ACTIVE[0] or evenement not in TOUCHES or not arguments:
        return
    chemin = arguments[0]
    if isinstance(chemin, str | bytes | os.PathLike):
        texte = os.path.abspath(os.fsdecode(chemin))
        if any(texte == dossier or texte.startswith(dossier + os.sep) for dossier in PRODUCTION):
            raise PermissionError(f"un essai de l'adaptateur a touché {texte}")


sys.addaudithook(garde_de_production)


class Atelier:
    """L'atelier d'essai sous `racine`: lbp.json dans `lbp/` à côté d'un ps3.json, le
    correctif, les trois modèles, le dossier des comptes, et le dockerd qui connaît (ou
    pas) le réseau."""

    def __init__(self, racine: Path, reseau: dict | None = None) -> None:
        self.racine = racine
        self.dossier = racine / "lbp"
        self.comptes = self.dossier / "comptes"
        self.correctif = racine / "share" / "correctif"
        self.modeles = racine / "share" / "modeles"
        self.comptes.mkdir(parents=True)
        self.dossier.chmod(0o700)
        self.correctif.mkdir(parents=True)
        for nom, octets in CORRECTIF_ESSAI.items():
            (self.correctif / nom).write_bytes(octets)
        for profil in sorted(set(adaptateur.PROFILS_LBP.values())):
            self.modele(profil)
        self.ecrire_lbp_json()
        bon = commun.reseau_inspecte(RESEAU_LBP)
        self.docker = essai.Dockerd({RESEAU_LBP: bon if reseau is None else reseau})

    def modele(self, profil: str, fichiers: dict[str, bytes] = MODELE_ESSAI) -> Path:
        dossier = self.modeles / profil
        for relatif, octets in fichiers.items():
            chemin = dossier / f"{profil}_USER1" / relatif
            chemin.parent.mkdir(parents=True, exist_ok=True)
            chemin.write_bytes(octets)
        manifeste = {
            f"{profil}_USER1/{relatif}": hashlib.sha256(octets).hexdigest()
            for relatif, octets in fichiers.items()
        }
        (dossier / "manifeste.json").write_text(json.dumps({"fichiers": manifeste}))
        return dossier / f"{profil}_USER1"

    def valeurs(self) -> dict:
        return {
            "reseau": RESEAU_LBP,
            "porteur": PORTEUR_LBP,
            "rpcn": "10.213.62.12",
            "correctif": {
                nom: hashlib.sha256(octets).hexdigest() for nom, octets in CORRECTIF_ESSAI.items()
            },
            "dossier_correctif": str(self.correctif),
            "modeles": str(self.modeles),
            "comptes": str(self.comptes),
        }

    def ecrire_lbp_json(self, **changes) -> None:
        (self.dossier / "lbp.json").write_text(json.dumps({**self.valeurs(), **changes}))

    def compte(self, emplacement: str, npid: str, mot_de_passe: str, mode: int = 0o600) -> Path:
        chemin = self.comptes / f"{emplacement}.json"
        chemin.write_text(json.dumps({"npid": npid, "mot_de_passe": mot_de_passe}))
        chemin.chmod(mode)
        return chemin

    def contexte(self, titre: str = LBP3, choix: str = "joueur-a", lbp: str | None = "lbp.json"):
        changes = {} if lbp is None else {"lbp": lbp}
        contexte = preparation(self.racine, titre=titre, choix=choix, **changes)
        return replace(contexte, configuration=self.racine / "ps3.json")

    def preparer(self, contexte) -> tuple[EngineLaunch, list[dict]]:
        with patch.object(adaptateur, "executer", self.docker):
            plan, journal = preparer(contexte)
        return vu(plan), journal

    def inspections(self) -> list[list[str]]:
        return [a for a in self.docker.appels if a[1:3] == ["network", "inspect"]]

    def porteurs_lus(self) -> list[list[str]]:
        return [a for a in self.docker.appels if a[1:2] == ["ps"]]

    def porteur_laisse(self, plan, nom: str, contexte) -> None:
        """Le porteur que `serve` a lancé pour ce plan, par la vraie commande du socle,
        laissé en marche sous dockerd: le script de la salle a été tué (B4)."""
        self.docker.lancer_sans_attendre(
            lancement.commande_du_porteur(plan.porteur, nom, contexte.pads.parent)
        )

    def compte_libre(self, emplacement: str) -> bool:
        """Le verrou du compte se prend, sans attendre, par une autre description."""
        fd = os.open(self.comptes / f"{emplacement}.json", os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        finally:
            os.close(fd)
        return True


def salle_d_un_autre_jeu(contexte, titre: str, choix: str = "joueur-a"):
    """Une autre salle de la même racine: son disque, son emplacement, ses `tenus`."""
    rom = contexte.rom.with_name(f"{titre}.iso")
    rom.write_bytes(essai.disque(titre.upper()))
    slot = emplacement.chemin(contexte.config["state"], titre, choix)
    slot.mkdir(parents=True)
    autre = replace(contexte, titre=titre, rom=rom, emplacement=slot, tenus=contextlib.ExitStack())
    TENUS.callback(autre.tenus.close)
    return autre


def salle_voisine(contexte, titre: str, choix: str = "joueur-a"):
    """Une autre salle numérotée, à côté: sa racine à elle (`pads.parent`), son disque,
    son emplacement, ses `tenus`."""
    autre = salle_d_un_autre_jeu(contexte, titre, choix)
    pads = contexte.pads.parent / "salles" / "2" / contexte.pads.name
    pads.mkdir(parents=True, exist_ok=True)
    return replace(autre, pads=pads)


class DockerdMuet:
    """Le dockerd de l'atelier, qui ne répond plus à `docker ps`."""

    def __init__(self, docker) -> None:
        self.docker = docker
        self.appels = docker.appels

    def __call__(self, argv, delai=None, **options):
        if argv[1:2] == ["ps"]:
            self.appels.append(list(argv))
            return subprocess.CompletedProcess(
                argv, 1, "", "Cannot connect to the Docker daemon at unix:///run/docker.sock\n"
            )
        return self.docker(argv, delai, **options)


def ligne_lbp(journal: list[dict]) -> dict:
    (ligne,) = [un for un in journal if "lbp_rpcs3" in un]
    return ligne


def config_rpcs3(contexte) -> Path:
    return contexte.emplacement / RPCS3


def poser_hier(contexte) -> None:
    """Ce qu'un départ en ligne d'hier laisse: rpcn.yml (une salle tuée ne le retire
    pas) et le correctif."""
    dossier = config_rpcs3(contexte)
    (dossier / "patches").mkdir(parents=True)
    (dossier / "rpcn.yml").write_text("Version: 2\nNPID: d'hier\n")
    (dossier / "patches/imported_patch.yml").write_bytes(CORRECTIF_ESSAI["imported_patch.yml"])
    (dossier / "patch_config.yml").write_bytes(CORRECTIF_ESSAI["patch_config.yml"])


class AtelierEnLigne(unittest.TestCase):
    """Les cinq conditions (contrat du 7 décembre 2026, section 3.3)."""

    def test_une_salle_en_ligne_ecrit_net_rpcn_et_le_correctif(self):
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            atelier.compte("joueur-a", NPID_A, MDP_A)
            contexte = atelier.contexte()
            plan, journal = atelier.preparer(contexte)
            dossier = config_rpcs3(contexte)
            self.assertEqual(
                (dossier / "config.yml").read_text(), adaptateur.CONFIG_YML + adaptateur.NET_YML
            )
            rpcn = dossier / "rpcn.yml"
            self.assertEqual(
                rpcn.read_text(),
                "Version: 2\nHost: 10.213.62.12\n"
                f'NPID: "{NPID_A}"\nPassword: "{MDP_A}"\nToken: ""\n'
                'Hosts: "nel3ab|10.213.62.12"\nExperimental IPv6 support: false\n',
            )
            self.assertEqual(stat.S_IMODE(rpcn.stat().st_mode), 0o600)
            self.assertEqual(
                (dossier / "patches/imported_patch.yml").read_bytes(),
                CORRECTIF_ESSAI["imported_patch.yml"],
            )
            self.assertEqual(
                (dossier / "patch_config.yml").read_bytes(), CORRECTIF_ESSAI["patch_config.yml"]
            )
            etiquette = adaptateur.etiquette_du_compte(adaptateur.Compte(NPID_A, MDP_A))
            self.assertEqual(
                plan.porteur, lancement.Porteur(RESEAU_LBP, PORTEUR_LBP, compte=etiquette)
            )
            self.assertEqual(commun.variables(plan)["NEL3AB_RPCS3_EN_LIGNE"], "1")
            self.assertEqual(ligne_lbp(journal), {"lbp_rpcs3": "en_ligne", "profil": "copie"})
            self.assertEqual(len(atelier.inspections()), 1)
            self.assertEqual(
                atelier.porteurs_lus(),
                [
                    [
                        "docker",
                        "ps",
                        "--filter",
                        f"label=nel3ab.lbp.compte={etiquette}",
                        "--format",
                        '{{.Label "nel3ab.room-root"}}',
                    ]
                ],
            )

    def test_rpcn_yml_part_quand_la_salle_se_ferme_et_le_correctif_reste(self):
        """Le mot de passe dérivé ne reste dans l'emplacement que le temps de la partie:
        `principal` ferme `tenus` après l'arrêt des conteneurs."""
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            atelier.compte("joueur-a", NPID_A, MDP_A)
            contexte = atelier.contexte()
            atelier.preparer(contexte)
            self.assertTrue((config_rpcs3(contexte) / "rpcn.yml").exists())
            contexte.tenus.close()
            self.assertFalse((config_rpcs3(contexte) / "rpcn.yml").exists())
            self.assertTrue((config_rpcs3(contexte) / "patch_config.yml").exists())

    def test_une_condition_qui_manque_n_ecrit_rien_et_retire_hier(self):
        """Mutant b (la condition 3 oubliée): sans clé, sans compte ou sans réseau, ni Net,
        ni rpcn.yml, ni correctif, et ceux d'un départ en ligne d'hier partent. Sans clé ou
        sans compte, aucune commande Docker."""
        for nom, condition, raison in (
            ("sans clé", 2, adaptateur.SANS_CLE_LBP),
            ("sans compte", 3, adaptateur.SANS_COMPTE),
            ("sans réseau", 4, lancement.RESEAU_ABSENT),
        ):
            with self.subTest(cas=nom), tempfile.TemporaryDirectory() as temporaire:
                atelier = Atelier(Path(temporaire))
                if condition != 3:
                    atelier.compte("joueur-a", NPID_A, MDP_A)
                if condition == 4:
                    atelier.docker.reseaux.clear()
                contexte = atelier.contexte(lbp=None if condition == 2 else "lbp.json")
                poser_hier(contexte)
                plan, journal = atelier.preparer(contexte)
                dossier = config_rpcs3(contexte)
                self.assertEqual((dossier / "config.yml").read_text(), adaptateur.CONFIG_YML)
                for chemin in ("rpcn.yml", "patches/imported_patch.yml", "patch_config.yml"):
                    self.assertFalse((dossier / chemin).exists(), chemin)
                self.assertIsNone(plan.porteur)
                self.assertNotIn("NEL3AB_RPCS3_EN_LIGNE", commun.variables(plan))
                ligne = ligne_lbp(journal)
                self.assertEqual(
                    (ligne["lbp_rpcs3"], ligne["condition"], ligne["raison"]),
                    ("hors_ligne", condition, raison),
                )
                self.assertEqual(len(atelier.inspections()), 1 if condition == 4 else 0)

    def test_un_reseau_qui_existe_sans_etre_interne_et_isole_part_hors_ligne(self):
        """Mutant c (seule l'existence du réseau est lue): un réseau ouvert, ou à la
        passerelle ordinaire, laisse la salle hors ligne."""
        for nom, reseau, raison in (
            (
                "ouvert",
                commun.reseau_inspecte(RESEAU_LBP, interne=False),
                lancement.RESEAU_OUVERT,
            ),
            (
                "passerelle ordinaire",
                commun.reseau_inspecte(RESEAU_LBP, passerelle=None),
                lancement.RESEAU_NON_ISOLE,
            ),
            (
                "passerelle nat",
                commun.reseau_inspecte(RESEAU_LBP, passerelle="nat"),
                lancement.RESEAU_NON_ISOLE,
            ),
        ):
            with self.subTest(reseau=nom), tempfile.TemporaryDirectory() as temporaire:
                atelier = Atelier(Path(temporaire), reseau=reseau)
                atelier.compte("joueur-a", NPID_A, MDP_A)
                contexte = atelier.contexte()
                plan, journal = atelier.preparer(contexte)
                self.assertIsNone(plan.porteur)
                self.assertEqual(ligne_lbp(journal)["condition"], 4)
                self.assertEqual(ligne_lbp(journal)["raison"], raison)
                self.assertFalse((config_rpcs3(contexte) / "rpcn.yml").exists())

    def test_un_autre_titre_n_est_pas_touche(self):
        """Naruto avec la clé `lbp` et un correctif que le propriétaire aurait posé: aucune
        ligne, aucun retrait, aucune commande, aucun porteur."""
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            atelier.compte("joueur-a", NPID_A, MDP_A)
            contexte = atelier.contexte(titre=NARUTO)
            dossier = config_rpcs3(contexte)
            (dossier / "patches").mkdir(parents=True)
            (dossier / "patches/imported_patch.yml").write_text("le correctif du propriétaire\n")
            plan, journal = atelier.preparer(contexte)
            self.assertEqual((dossier / "config.yml").read_text(), adaptateur.CONFIG_YML)
            self.assertTrue((dossier / "patches/imported_patch.yml").exists())
            self.assertEqual([un for un in journal if "lbp_rpcs3" in un], [])
            self.assertIsNone(plan.porteur)
            self.assertEqual(atelier.docker.appels, [])

    def test_deux_personnes_ont_deux_comptes(self):
        """Mutant h (le compte tiré du numéro de salle): deux personnes dans la même salle,
        l'une après l'autre, reçoivent chacune le sien."""
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            atelier.compte("joueur-a", NPID_A, MDP_A)
            atelier.compte("joueur-b", NPID_B, MDP_B)
            premiere = atelier.contexte()
            atelier.preparer(premiere)
            lu_a = (config_rpcs3(premiere) / "rpcn.yml").read_text()
            premiere.tenus.close()
            seconde = replace(
                premiere,
                emplacement=premiere.emplacement.with_name("joueur-b"),
                tenus=contextlib.ExitStack(),
            )
            TENUS.callback(seconde.tenus.close)
            seconde.emplacement.mkdir()
            atelier.preparer(seconde)
            lu_b = (config_rpcs3(seconde) / "rpcn.yml").read_text()
            self.assertIn(f'NPID: "{NPID_A}"', lu_a)
            self.assertIn(f'Password: "{MDP_A}"', lu_a)
            self.assertIn(f'NPID: "{NPID_B}"', lu_b)
            self.assertIn(f'Password: "{MDP_B}"', lu_b)

    def test_une_sauvegarde_numerotee_se_connecte_avec_le_compte_de_sa_personne(self):
        """Sauvegardes multiples, 3.10: `joueur-a-s2` joue sous le compte `joueur-a.json`, le
        seul que `comptes` écrit pour cette personne. Les jumeaux: `-s1` et `-s01` ne sont
        pas un numéro et restent sans compte; un fichier nommé comme la sauvegarde numérotée,
        sans celui de sa personne, n'en est pas un."""
        for choix, comptes, attendu in (
            ("joueur-a-s2", ("joueur-a",), "en_ligne"),
            ("joueur-a-s99", ("joueur-a",), "en_ligne"),
            ("joueur-a-s1", ("joueur-a",), "hors_ligne"),
            ("joueur-a-s01", ("joueur-a",), "hors_ligne"),
            ("joueur-a-s2", ("joueur-a-s2",), "hors_ligne"),
        ):
            with (
                self.subTest(emplacement=choix, comptes=comptes),
                tempfile.TemporaryDirectory() as temporaire,
            ):
                atelier = Atelier(Path(temporaire))
                for nom in comptes:
                    atelier.compte(nom, NPID_A, MDP_A)
                contexte = atelier.contexte(choix=choix)
                plan, journal = atelier.preparer(contexte)
                ligne = ligne_lbp(journal)
                self.assertEqual(ligne["lbp_rpcs3"], attendu, ligne)
                rpcn = config_rpcs3(contexte) / "rpcn.yml"
                if attendu == "en_ligne":
                    self.assertIn(f'NPID: "{NPID_A}"', rpcn.read_text())
                    self.assertIsNotNone(plan.porteur)
                else:
                    self.assertEqual(
                        (ligne["condition"], ligne["raison"]), (3, adaptateur.SANS_COMPTE)
                    )
                    self.assertFalse(rpcn.exists())
                # Chaque sauvegarde d'une personne reçoit le modèle (décision 6).
                self.assertEqual(ligne["profil"], "copie")

    def test_un_rpcn_yml_laisse_dans_une_archive_de_cet_emplacement_est_retire(self):
        """Une salle tuée laisse rpcn.yml; une « partie neuve » range ensuite tout
        l'emplacement dans history/ avant l'adaptateur (personal.rs). Chaque départ de la
        personne, en ligne ou non, retire celui de ses archives. Les jumeaux: l'archive d'une
        autre personne et celle d'une autre sauvegarde de la même personne ne sont pas
        touchées; un lien n'est jamais suivi, ni à la place d'un dossier ni à la place du
        fichier."""
        for avec_compte in (True, False):
            with (
                self.subTest(en_ligne=avec_compte),
                tempfile.TemporaryDirectory() as temporaire,
            ):
                atelier = Atelier(Path(temporaire))
                if avec_compte:
                    atelier.compte("joueur-a", NPID_A, MDP_A)
                contexte = atelier.contexte()
                historique = contexte.emplacement.parent / "history"
                dehors = atelier.racine / "dehors"
                (dehors / ".config/rpcs3").mkdir(parents=True)
                (dehors / ".config/rpcs3/rpcn.yml").write_text("hors de l'archive\n")
                (dehors / "fichier.yml").write_text("hors de l'archive\n")

                def archive(nom: str, historique: Path = historique) -> Path:
                    dossier = historique / nom / "home/.config/rpcs3"
                    dossier.mkdir(parents=True)
                    (dossier / "rpcn.yml").write_text('Password: "secret"\n')
                    (dossier / "config.yml").write_text("Video:\n")
                    return dossier

                a1, a2 = archive("joueur-a-1796428800000000000"), archive("joueur-a-17")
                b = archive("joueur-b-1796428800000000000")
                s2 = archive("joueur-a-s2-1796428800000000000")
                lien = archive("joueur-a-18")
                (lien / "rpcn.yml").unlink()
                (lien / "rpcn.yml").symlink_to(dehors / "fichier.yml")
                (historique / "joueur-a-19").mkdir()
                (historique / "joueur-a-19/home").symlink_to(dehors)
                _plan, journal = atelier.preparer(contexte)
                for dossier in (a1, a2):
                    self.assertFalse((dossier / "rpcn.yml").exists(), dossier)
                    self.assertTrue((dossier / "config.yml").exists(), dossier)
                for dossier in (b, s2):
                    self.assertTrue((dossier / "rpcn.yml").exists(), dossier)
                self.assertTrue((lien / "rpcn.yml").is_symlink())
                self.assertTrue((dehors / "fichier.yml").exists())
                self.assertTrue((dehors / ".config/rpcs3/rpcn.yml").exists())
                self.assertIn(
                    {"rpcn_yml_des_archives": {"retires": 2, "liens_laisses": ["joueur-a-18"]}},
                    journal,
                )
                self.assertNotIn(NPID_A, json.dumps(journal))

    def test_sans_archive_aucune_ligne(self):
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            atelier.compte("joueur-a", NPID_A, MDP_A)
            _plan, journal = atelier.preparer(atelier.contexte())
            self.assertEqual([un for un in journal if "rpcn_yml_des_archives" in un], [])

    def test_la_meme_personne_dans_une_seconde_salle_part_hors_ligne(self):
        """Condition 5 (labo final du 7 décembre 2026, a2 et a3): RPCN refuse le second login,
        et un « Yes » à « Do you want to go online? » fait mourir RPCS3. La seconde salle de
        la même personne (un autre LittleBigPlanet) part hors ligne: ni Net, ni rpcn.yml, ni
        porteur, sa ligne de journal, sans nom de compte. La première rendue, la personne
        repart en ligne."""
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            atelier.compte("joueur-a", NPID_A, MDP_A)
            premiere = atelier.contexte(titre=LBP3)
            plan, journal = atelier.preparer(premiere)
            self.assertEqual(ligne_lbp(journal)["lbp_rpcs3"], "en_ligne")
            seconde = salle_d_un_autre_jeu(premiere, "bces00611")
            plan, journal = atelier.preparer(seconde)
            ligne = ligne_lbp(journal)
            self.assertEqual(
                (ligne["lbp_rpcs3"], ligne.get("condition"), ligne.get("raison")),
                ("hors_ligne", 5, adaptateur.COMPTE_EN_PARTIE),
            )
            self.assertNotIn(NPID_A, json.dumps(journal))
            self.assertIsNone(plan.porteur)
            self.assertNotIn("NEL3AB_RPCS3_EN_LIGNE", commun.variables(plan))
            dossier = config_rpcs3(seconde)
            self.assertEqual((dossier / "config.yml").read_text(), adaptateur.CONFIG_YML)
            self.assertFalse((dossier / "rpcn.yml").exists())
            # La première salle, elle, garde son rpcn.yml tant qu'elle joue.
            self.assertTrue((config_rpcs3(premiere) / "rpcn.yml").exists())
            premiere.tenus.close()
            troisieme = salle_d_un_autre_jeu(premiere, "bces00850")
            _plan, journal = atelier.preparer(troisieme)
            self.assertEqual(ligne_lbp(journal)["lbp_rpcs3"], "en_ligne")

    def test_le_porteur_d_une_autre_salle_sous_ce_compte_fait_partir_hors_ligne(self):
        """B4 (labo final bis du 7 décembre 2026): le script de f1, tué par SIGKILL, a rendu
        le verrou du compte, et son moteur est resté connecté à RPCN dans l'espace de son
        porteur. g1, une autre salle de la même personne, part hors ligne (condition 5, même
        raison), verrou rendu. Jumeaux: h1, la MÊME salle que f1, part en ligne alors que le
        porteur de f1 tourne encore (la décision passe avant `room_held`, qui l'arrêtera:
        c'est le filtre sur la racine qui l'écarte); une autre personne, dans une autre
        salle, aussi."""
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            atelier.compte("joueur-a", NPID_A, MDP_A)
            atelier.compte("joueur-b", NPID_B, MDP_B)
            f1 = atelier.contexte(titre=LBP3)
            plan, journal = atelier.preparer(f1)
            self.assertEqual(ligne_lbp(journal)["lbp_rpcs3"], "en_ligne")
            atelier.porteur_laisse(plan, "nel3ab-switch-room-switch-f1-porteur", f1)
            f1.tenus.close()
            self.assertTrue(atelier.compte_libre("joueur-a"))
            g1 = salle_voisine(f1, "bces00611")
            plan, journal = atelier.preparer(g1)
            ligne = ligne_lbp(journal)
            self.assertEqual(
                (ligne["lbp_rpcs3"], ligne.get("condition"), ligne.get("raison")),
                ("hors_ligne", 5, adaptateur.COMPTE_EN_PARTIE),
            )
            self.assertIsNone(plan.porteur)
            self.assertFalse((config_rpcs3(g1) / "rpcn.yml").exists())
            # g1 joue encore: le verrou qu'elle a pris pour lire Docker est déjà rendu.
            self.assertTrue(atelier.compte_libre("joueur-a"))
            self.assertNotIn(NPID_A, json.dumps(journal))
            g1.tenus.close()
            h1 = salle_d_un_autre_jeu(f1, "bces00850")
            plan, journal = atelier.preparer(h1)
            self.assertEqual(ligne_lbp(journal)["lbp_rpcs3"], "en_ligne")
            self.assertIsNotNone(plan.porteur)
            self.assertFalse(atelier.compte_libre("joueur-a"))
            b = salle_voisine(f1, "bces00611", "joueur-b")
            _plan, journal = atelier.preparer(b)
            self.assertEqual(ligne_lbp(journal)["lbp_rpcs3"], "en_ligne")

    def test_un_docker_muet_fait_partir_hors_ligne_verrou_rendu(self):
        """`docker ps` en échec après le verrou: hors ligne, condition 5, sa propre raison,
        et le verrou rendu. Le jumeau: le même départ avec un docker qui répond part en
        ligne."""
        for muet in (True, False):
            with self.subTest(muet=muet), tempfile.TemporaryDirectory() as temporaire:
                atelier = Atelier(Path(temporaire))
                atelier.compte("joueur-a", NPID_A, MDP_A)
                if muet:
                    atelier.docker = DockerdMuet(atelier.docker)
                contexte = atelier.contexte(titre=LBP3)
                plan, journal = atelier.preparer(contexte)
                ligne = ligne_lbp(journal)
                if muet:
                    self.assertEqual(
                        (ligne["lbp_rpcs3"], ligne.get("condition"), ligne.get("raison")),
                        ("hors_ligne", 5, adaptateur.COMPTE_INCONNU),
                    )
                    self.assertIsNone(plan.porteur)
                    self.assertTrue(atelier.compte_libre("joueur-a"))
                else:
                    self.assertEqual(ligne["lbp_rpcs3"], "en_ligne")
                    self.assertFalse(atelier.compte_libre("joueur-a"))
                self.assertEqual(len(atelier.porteurs_lus()), 1)

    def test_l_etiquette_du_compte_ne_dit_ni_le_npid_ni_la_personne(self):
        """Seize chiffres hexadécimaux, les mêmes pour le même compte, autres pour un autre
        compte; ni le NPID ni la clé de l'emplacement en clair. Le banc doré la connaît."""
        a = adaptateur.etiquette_du_compte(adaptateur.Compte(NPID_A, MDP_A))
        self.assertRegex(a, r"\A[0-9a-f]{16}\Z")
        self.assertEqual(a, adaptateur.etiquette_du_compte(adaptateur.Compte(NPID_A, MDP_B)))
        self.assertNotEqual(a, adaptateur.etiquette_du_compte(adaptateur.Compte(NPID_B, MDP_B)))
        self.assertNotIn(NPID_A.lower(), a)
        self.assertEqual(
            adaptateur.etiquette_du_compte(
                adaptateur.Compte(SCENARIOS.NPID_LBP, SCENARIOS.MOT_DE_PASSE_LBP)
            ),
            SCENARIOS.ETIQUETTE_LBP,
        )

    def test_deux_personnes_dans_deux_salles_partent_toutes_deux_en_ligne(self):
        """Le jumeau: le verrou est celui du compte de la personne, pas un verrou de l'atelier."""
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            atelier.compte("joueur-a", NPID_A, MDP_A)
            atelier.compte("joueur-b", NPID_B, MDP_B)
            premiere = atelier.contexte(titre=LBP3, choix="joueur-a")
            for contexte in (premiere, salle_d_un_autre_jeu(premiere, "bces00611", "joueur-b")):
                with self.subTest(emplacement=contexte.emplacement.name):
                    _plan, journal = atelier.preparer(contexte)
                    self.assertEqual(ligne_lbp(journal)["lbp_rpcs3"], "en_ligne")

    def test_un_programme_lance_par_la_salle_ne_garde_pas_le_compte(self):
        """Le client docker du moteur vit toute la partie: s'il héritait du descripteur, le
        compte resterait tenu après la salle, et la personne ne repartirait plus en ligne. Le
        programme est lancé sans fermer les descripteurs (close_fds=False): seul le
        « fermé à l'exec » du descripteur le protège."""
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            atelier.compte("joueur-a", NPID_A, MDP_A)
            premiere = atelier.contexte(titre=LBP3)
            _plan, journal = atelier.preparer(premiere)
            self.assertEqual(ligne_lbp(journal)["lbp_rpcs3"], "en_ligne")
            enfant = subprocess.Popen(["/usr/bin/sleep", "30"], close_fds=False)
            try:
                premiere.tenus.close()
                seconde = salle_d_un_autre_jeu(premiere, "bces00611")
                _plan, journal = atelier.preparer(seconde)
                self.assertEqual(ligne_lbp(journal)["lbp_rpcs3"], "en_ligne")
            finally:
                enfant.kill()
                enfant.wait()

    def test_neuve_et_debloquee_restent_hors_ligne_meme_avec_un_compte_a_leur_nom(self):
        """La décision 12: le script d'une salle ne sait pas qui a lancé ces parties. Un
        fichier de compte nommé comme elles n'y change rien, et aucune ne reçoit le modèle."""
        for choix in ("neuve", "debloquee"):
            with self.subTest(emplacement=choix), tempfile.TemporaryDirectory() as temporaire:
                atelier = Atelier(Path(temporaire))
                atelier.compte(choix, NPID_A, MDP_A)
                contexte = atelier.contexte(choix=choix)
                plan, journal = atelier.preparer(contexte)
                self.assertIsNone(plan.porteur)
                self.assertEqual(
                    ligne_lbp(journal),
                    {
                        "lbp_rpcs3": "hors_ligne",
                        "condition": 3,
                        "raison": adaptateur.SANS_PERSONNE,
                        "profil": None,
                    },
                )
                self.assertEqual(atelier.inspections(), [])
                self.assertFalse(
                    (config_rpcs3(contexte) / "dev_hdd0/game/BCES01663_USER1").exists()
                )

    def test_aucun_nom_de_compte_ni_mot_de_passe_dans_le_journal_ni_le_dore(self):
        """Mutant l (la ligne porte le NPID et le mot de passe): la sortie d'erreur de la
        salle, que le journal du worker garde, n'a ni l'un ni l'autre; les dorés des
        scénarios LittleBigPlanet non plus."""
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            atelier.compte("joueur-a", NPID_A, MDP_A)
            sortie = io.StringIO()
            with (
                patch.object(adaptateur, "executer", atelier.docker),
                contextlib.redirect_stderr(sortie),
            ):
                adaptateur.preparer(atelier.contexte())
            self.assertIn('"lbp_rpcs3": "en_ligne"', sortie.getvalue())
            self.assertNotIn(NPID_A, sortie.getvalue())
            self.assertNotIn(MDP_A, sortie.getvalue())
        dores = sorted((DEPOT / "docker/dore").glob("ps3-lbp-*.json"))
        self.assertGreaterEqual(len(dores), 5)
        for dore in dores:
            texte = dore.read_text(encoding="utf-8")
            self.assertNotIn(SCENARIOS.NPID_LBP, texte, dore.name)
            self.assertNotIn(SCENARIOS.MOT_DE_PASSE_LBP, texte, dore.name)
        # Le jumeau: le NPID du banc est bien celui que ses scénarios écrivent au compte.
        self.assertIn(SCENARIOS.NPID_LBP, Path(SCENARIOS.__file__).read_text(encoding="utf-8"))


class AtelierRefus(unittest.TestCase):
    """Un fichier de l'opérateur hors de sa forme refuse le départ, avant toute écriture."""

    def refuse(self, atelier: Atelier, contexte, motif: str, erreur=ValueError) -> None:
        with self.assertRaisesRegex(erreur, motif):
            atelier.preparer(contexte)
        self.assertFalse(config_rpcs3(contexte).exists(), "rien n'est écrit")
        self.assertEqual(atelier.docker.appels, [], "aucune commande Docker")

    def test_le_correctif_qui_plante_lbp3_est_refuse_et_le_bon_passe(self):
        """Mutant i (aucune vérification d'empreinte): un correctif d'une autre empreinte
        que lbp.json est refusé avant le départ, comme celui qui a planté LBP3 au labo."""
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            atelier.compte("joueur-a", NPID_A, MDP_A)
            (atelier.correctif / "imported_patch.yml").write_bytes(CORRECTIF_QUI_PLANTE)
            self.refuse(atelier, atelier.contexte(), "is not the patch lbp.json names")
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            atelier.compte("joueur-a", NPID_A, MDP_A)
            plan, _ = atelier.preparer(atelier.contexte())
            self.assertIsNotNone(plan.porteur)

    def test_un_lbp_json_hors_de_sa_forme_est_refuse(self):
        for nom, changes, motif in (
            ("réseau d'un conteneur", {"reseau": "container:autre"}, "Docker network name"),
            ("image par étiquette", {"porteur": "busybox:latest"}, "sha256"),
            ("RPCN qui ajoute une ligne", {"rpcn": "10.213.62.12\nNPID: x"}, "IPv4 address"),
            ("RPCN en nom", {"rpcn": "rpcn.local"}, "IPv4 address"),
            (
                "un seul fichier du correctif",
                {"correctif": {"patch_config.yml": "0" * 64}},
                "sha256",
            ),
            (
                "empreinte en majuscules",
                {"correctif": dict.fromkeys(adaptateur.CORRECTIF, "A" * 64)},
                "sha256",
            ),
            ("chemin relatif", {"comptes": "lbp/comptes"}, "absolute normalized path"),
            ("chemin qui remonte", {"modeles": "/srv/../etc"}, "absolute normalized path"),
            ("deux barres en tête", {"comptes": "//srv/comptes"}, "absolute normalized path"),
            ("deux barres au milieu", {"modeles": "/srv//modeles"}, "absolute normalized path"),
            ("clé absente", {"dossier_correctif": None}, "absolute normalized path"),
        ):
            with self.subTest(cas=nom), tempfile.TemporaryDirectory() as temporaire:
                atelier = Atelier(Path(temporaire))
                atelier.compte("joueur-a", NPID_A, MDP_A)
                atelier.ecrire_lbp_json(**changes)
                self.refuse(atelier, atelier.contexte(), motif)
        for nom, valeur in (("un chemin", "../lbp.json"), ("pas du json", "lbp.yml")):
            with self.subTest(cle=nom), tempfile.TemporaryDirectory() as temporaire:
                atelier = Atelier(Path(temporaire))
                self.refuse(atelier, atelier.contexte(lbp=valeur), "file name like lbp.json")

    def test_le_jumeau_une_cle_de_plus_est_ignoree(self):
        """Un outil d'opérateur peut ajouter une clé à lbp.json sans arrêter les salles."""
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            atelier.compte("joueur-a", NPID_A, MDP_A)
            atelier.ecrire_lbp_json(refresh="10.213.62.11")
            _plan, journal = atelier.preparer(atelier.contexte())
            self.assertEqual(ligne_lbp(journal)["lbp_rpcs3"], "en_ligne")

    def test_un_compte_hors_de_sa_forme_ou_lisible_par_d_autres_est_refuse(self):
        """Un NPID ou un mot de passe d'une autre forme irait tel quel dans rpcn.yml. Le
        message ne cite jamais la valeur lue. Il commence par le chemin du compte, que le
        dossier temporaire rend aléatoire: la valeur est cherchée dans le reste du message.
        Le 7 décembre 2026, un NPID « ab » se trouvait une fois sur deux cents dans le nom
        du dossier temporaire (« tmpqab3k1z9 »), et l'essai rougissait sans défaut; « Q9 »
        ne peut être ni dans ce nom (minuscules, chiffres et « _ ») ni dans le texte fixe du
        refus (« A-Z a-z 0-9 _ - »)."""
        for nom, npid, mot_de_passe, mode, motif in (
            ("lisible par le groupe", NPID_A, MDP_A, 0o640, "mode 600"),
            ("NPID qui ajoute une clé", 'a": 1\nPassword: "x', MDP_A, 0o600, "npid"),
            ("NPID trop court", "Q9", MDP_A, 0o600, "npid"),
            ("mot de passe en minuscules", NPID_A, MDP_A.lower(), 0o600, "mot_de_passe"),
            ("mot de passe en clair", NPID_A, "motdepasse", 0o600, "mot_de_passe"),
        ):
            with self.subTest(cas=nom), tempfile.TemporaryDirectory() as temporaire:
                atelier = Atelier(Path(temporaire))
                lieu = atelier.compte("joueur-a", npid, mot_de_passe, mode)
                contexte = atelier.contexte()
                with self.assertRaisesRegex(ValueError, motif) as refus:
                    atelier.preparer(contexte)
                reste = str(refus.exception).replace(str(lieu), "<compte>")
                self.assertNotIn(mot_de_passe, reste)
                if npid != NPID_A:
                    self.assertNotIn(npid, reste)

    def test_un_lien_a_la_place_du_compte_est_refuse_sans_etre_suivi(self):
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            ailleurs = atelier.racine / "ailleurs.json"
            ailleurs.write_text(json.dumps({"npid": NPID_A, "mot_de_passe": MDP_A}))
            ailleurs.chmod(0o600)
            (atelier.comptes / "joueur-a.json").symlink_to(ailleurs)
            contexte = atelier.contexte()
            with self.assertRaisesRegex(OSError, "aucun lien"):
                atelier.preparer(contexte)
            self.assertFalse((config_rpcs3(contexte) / "rpcn.yml").exists())


class AtelierLiens(unittest.TestCase):
    """Mutant d (écriture par write_text): D36, un lien à la place de chaque fichier
    nouveau est refusé et laissé où il est, en ligne (écriture) comme hors ligne (retrait).
    Le jumeau ordinaire: `AtelierEnLigne`, qui écrit et retire les mêmes fichiers."""

    LIEUX = ("rpcn.yml", "patches", "patches/imported_patch.yml", "patch_config.yml")

    def test_un_lien_a_la_place_d_un_fichier_de_l_atelier_est_refuse(self):
        for en_ligne in (True, False):
            for lieu in self.LIEUX:
                with (
                    self.subTest(en_ligne=en_ligne, lien=lieu),
                    tempfile.TemporaryDirectory() as temporaire,
                ):
                    atelier = Atelier(Path(temporaire))
                    if en_ligne:
                        atelier.compte("joueur-a", NPID_A, MDP_A)
                    contexte = atelier.contexte()
                    ailleurs = atelier.racine / "ailleurs"
                    ailleurs.mkdir()
                    hote = ailleurs / "hote.yml"
                    hote.write_text("fichier de l'hôte\n")
                    chemin = config_rpcs3(contexte) / lieu
                    chemin.parent.mkdir(parents=True, exist_ok=True)
                    chemin.symlink_to(ailleurs if lieu == "patches" else hote)
                    with self.assertRaisesRegex(OSError, "aucun lien"):
                        atelier.preparer(contexte)
                    self.assertEqual(hote.read_text(), "fichier de l'hôte\n")
                    self.assertEqual(sorted(p.name for p in ailleurs.iterdir()), ["hote.yml"])
                    self.assertTrue(chemin.is_symlink())


class ProfilModele(unittest.TestCase):
    """Mutant k (la copie ignore le prêt): le modèle va dans un emplacement sans dossier
    `<profil>_USER1`, jamais par-dessus un dossier qui existe, jamais pendant qu'une salle
    tuée le tient prêté au partage."""

    def profil(self, contexte, nom: str = "BCES01663_USER1") -> Path:
        return config_rpcs3(contexte) / "dev_hdd0/game" / nom

    def contenu(self, dossier: Path) -> dict[str, bytes]:
        return {
            chemin.relative_to(dossier).as_posix(): chemin.read_bytes()
            for chemin in sorted(dossier.rglob("*"))
            if chemin.is_file()
        }

    def test_une_personne_sans_profil_recoit_le_modele_et_la_salle_le_prete(self):
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            contexte = atelier.contexte()
            _plan, journal = atelier.preparer(contexte)
            self.assertEqual(self.contenu(self.profil(contexte)), MODELE_ESSAI)
            self.assertEqual(ligne_lbp(journal)["profil"], "copie")
            # La salle écrit le partage: elle prête ce dossier comme celui de toute personne.
            (personnels,) = [un for un in journal if "personnels_rpcs3" in un]
            self.assertEqual(personnels["personnels_rpcs3"], ["BCES01663_USER1"])
            self.assertEqual(
                sorted(p.name for p in self.profil(contexte).parent.iterdir()),
                ["BCES01663_USER1"],
                "aucun dossier provisoire ne reste",
            )

    def test_le_disque_de_lbp1_recoit_le_profil_bces00141(self):
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            contexte = atelier.contexte(titre="bces00611")
            atelier.preparer(contexte)
            self.assertEqual(self.contenu(self.profil(contexte, "BCES00141_USER1")), MODELE_ESSAI)

    def test_un_profil_qui_existe_reste_octet_pour_octet(self):
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            contexte = atelier.contexte()
            sien = {"USRDIR/bigfart8": b"la lune de la personne", "USRDIR/littlefart3": b"x"}
            for relatif, octets in sien.items():
                chemin = self.profil(contexte) / relatif
                chemin.parent.mkdir(parents=True, exist_ok=True)
                chemin.write_bytes(octets)
            _, journal = atelier.preparer(contexte)
            self.assertEqual(self.contenu(self.profil(contexte)), sien)
            self.assertEqual(ligne_lbp(journal)["profil"], "deja_la")

    def test_un_profil_qui_existe_ne_lit_meme_pas_le_modele(self):
        """La première garde, seule: une personne qui a son profil part même si le modèle de
        l'opérateur est cassé, car il n'est pas lu."""
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            (atelier.modeles / "BCES01663/BCES01663_USER1/USRDIR/bigfart8").write_bytes(b"x")
            contexte = atelier.contexte()
            chemin = self.profil(contexte) / "USRDIR/bigfart8"
            chemin.parent.mkdir(parents=True)
            chemin.write_bytes(b"la lune de la personne")
            _, journal = atelier.preparer(contexte)
            self.assertEqual(ligne_lbp(journal)["profil"], "deja_la")

    def test_la_copie_ne_remplace_pas_un_profil_apparu_entre_temps(self):
        """La seconde garde, seule: un dossier apparu après la décision (la salle qui écrit
        rend un prêt) reste tel quel, et la copie provisoire part."""
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            contexte = atelier.contexte()
            modele = adaptateur.verifier_le_modele(atelier.modeles, "BCES01663")
            chemin = self.profil(contexte) / "USRDIR/bigfart8"
            chemin.parent.mkdir(parents=True)
            chemin.write_bytes(b"rendu entre-temps")
            self.assertEqual(adaptateur.copier_le_modele(contexte.emplacement, modele), "deja_la")
            self.assertEqual(
                self.contenu(self.profil(contexte)), {"USRDIR/bigfart8": b"rendu entre-temps"}
            )
            self.assertEqual(
                sorted(p.name for p in self.profil(contexte).parent.iterdir()), ["BCES01663_USER1"]
            )

    def test_un_profil_apparu_au_renommage_meme_reste_tel_quel(self):
        """Le dossier apparaît plein entre le dernier contrôle et le renommage (une salle qui
        écrit rend un prêt): le renommage échoue, rien n'est remplacé, la copie part."""
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            contexte = atelier.contexte()
            modele = adaptateur.verifier_le_modele(atelier.modeles, "BCES01663")
            vrai = adaptateur.existe

            def rendu_juste_apres(dossier, nom):
                vu = vrai(dossier, nom)
                if nom == "BCES01663_USER1":
                    chemin = self.profil(contexte) / "USRDIR/bigfart8"
                    chemin.parent.mkdir(parents=True)
                    chemin.write_bytes(b"rendu au renommage")
                return vu

            with patch.object(adaptateur, "existe", rendu_juste_apres):
                self.assertEqual(
                    adaptateur.copier_le_modele(contexte.emplacement, modele), "deja_la"
                )
            self.assertEqual(
                self.contenu(self.profil(contexte)), {"USRDIR/bigfart8": b"rendu au renommage"}
            )
            self.assertEqual(
                sorted(p.name for p in self.profil(contexte).parent.iterdir()), ["BCES01663_USER1"]
            )

    def pret_d_une_salle_tuee(self, contexte, jeton_de_l_emplacement: str) -> Path:
        """Le registre d'une salle tuée de cette personne: son dossier est au partage, et
        l'emplacement tient (ou non) le jeton du prêt."""
        jeton = "20261206T230000-1796598000000000000"
        racine = partage(contexte)
        prete = racine / "game/BCES01663_USER1/USRDIR"
        prete.mkdir(parents=True)
        (prete / "bigfart8").write_bytes(b"la lune de la personne, pretee")
        (racine / "prets.json").write_text(
            json.dumps(
                {
                    "format": 1,
                    "emplacement": contexte.emplacement.name,
                    "jeton": jeton,
                    "dossiers": ["BCES01663_USER1"],
                }
            )
        )
        (contexte.emplacement / "pret-au-partage").write_text(jeton_de_l_emplacement + "\n")
        return jeton

    def test_rien_n_est_copie_pendant_qu_une_salle_tuee_tient_le_profil(self):
        """La salle qui écrit le partage rend d'abord le dossier prêté: la personne joue
        son profil, et le modèle n'est pas copié."""
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            contexte = atelier.contexte()
            jeton = self.pret_d_une_salle_tuee(contexte, "")
            (contexte.emplacement / "pret-au-partage").write_text(jeton + "\n")
            _, journal = atelier.preparer(contexte)
            self.assertEqual(ligne_lbp(journal)["profil"], "pret_en_attente")
            (rendus,) = [un for un in journal if "prets_rendus_rpcs3" in un]
            self.assertEqual(rendus["prets_rendus_rpcs3"], ["BCES01663_USER1"])
            self.assertEqual(
                self.contenu(self.profil(contexte)),
                {"USRDIR/bigfart8": b"la lune de la personne, pretee"},
            )

    def test_le_jumeau_le_registre_d_une_partie_neuve_n_empeche_pas_la_copie(self):
        """Le registre nomme cet emplacement, mais l'emplacement ne tient plus son jeton:
        une partie neuve l'a archivé, et ses dossiers iront à l'archive."""
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            contexte = atelier.contexte()
            self.pret_d_une_salle_tuee(contexte, "20261207T000000-1")
            _, journal = atelier.preparer(contexte)
            self.assertEqual(ligne_lbp(journal)["profil"], "copie")

    def test_un_modele_qui_ne_tient_pas_son_manifeste_est_refuse_avant_toute_ecriture(self):
        for nom, alterer in (
            ("un fichier changé", lambda d: (d / "USRDIR/bigfart8").write_bytes(b"autre lune")),
            ("un fichier en plus", lambda d: (d / "USRDIR/intrus").write_bytes(b"x")),
            ("un fichier en moins", lambda d: (d / "USRDIR/littlefart14").unlink()),
            ("un lien", lambda d: (d / "USRDIR/lien").symlink_to("/etc/hostname")),
            ("un dossier vide en plus", lambda d: (d / "vide").mkdir()),
        ):
            with self.subTest(cas=nom), tempfile.TemporaryDirectory() as temporaire:
                atelier = Atelier(Path(temporaire))
                alterer(atelier.modeles / "BCES01663/BCES01663_USER1")
                contexte = atelier.contexte()
                with self.assertRaisesRegex(ValueError, "profile template"):
                    atelier.preparer(contexte)
                self.assertFalse(config_rpcs3(contexte).exists())

    def test_une_copie_coupee_est_refaite_entiere(self):
        """Une salle tuée au milieu de la copie laisse son dossier provisoire, jamais un
        profil coupé: le départ suivant le retire et copie le modèle entier."""
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            contexte = atelier.contexte()
            jeu = config_rpcs3(contexte) / "dev_hdd0/game"
            coupee = jeu / ".BCES01663_USER1.modele-partiel/USRDIR"
            coupee.mkdir(parents=True)
            (coupee / "bigfart8").write_bytes(b"la moiti")
            (coupee.parent / "lien").symlink_to(atelier.racine)
            atelier.preparer(contexte)
            self.assertEqual(self.contenu(self.profil(contexte)), MODELE_ESSAI)
            self.assertEqual(sorted(p.name for p in jeu.iterdir()), ["BCES01663_USER1"])

    def test_une_copie_qui_echoue_ne_laisse_rien(self):
        with tempfile.TemporaryDirectory() as temporaire:
            atelier = Atelier(Path(temporaire))
            contexte = atelier.contexte()
            vrai = adaptateur.creer_le_fichier
            appels = []

            def disque_plein(dossier, nom, octets):
                appels.append(nom)
                if len(appels) == 2:
                    raise OSError(errno.ENOSPC, "disque plein")
                return vrai(dossier, nom, octets)

            with (
                patch.object(adaptateur, "creer_le_fichier", disque_plein),
                self.assertRaises(OSError),
            ):
                atelier.preparer(contexte)
            jeu = config_rpcs3(contexte) / "dev_hdd0/game"
            self.assertEqual(sorted(p.name for p in jeu.iterdir()), [])


class GardeDeProduction(unittest.TestCase):
    """La garde du module: aucun essai n'ouvre la configuration ni l'état de production.
    Elle lève avant que le système n'ouvre quoi que ce soit."""

    def test_une_ouverture_sous_un_dossier_de_production_leve(self):
        self.assertTrue(GARDE_ACTIVE[0], "setUpModule l'allume pour tout le module")
        for nom, toucher in (
            ("lire lbp.json", lambda: (Path.home() / ".config/nel3ab/lbp/lbp.json").read_bytes()),
            ("lister l'état", lambda: os.listdir(Path.home() / ".local/state/nel3ab/lbp")),
            ("créer un dossier", lambda: os.mkdir(Path.home() / ".local/share/nel3ab/essai")),
        ):
            with self.subTest(cas=nom), self.assertRaisesRegex(PermissionError, "un essai"):
                toucher()

    def test_le_jumeau_un_dossier_d_essai_passe_et_la_garde_eteinte_ne_leve_plus(self):
        with tempfile.TemporaryDirectory() as temporaire:
            (Path(temporaire) / "lbp.json").write_text("{}")
            self.assertEqual((Path(temporaire) / "lbp.json").read_text(), "{}")
        GARDE_ACTIVE[0] = False
        try:
            # Un nom qui n'existe pas: éteinte, la garde laisse le système répondre.
            with self.assertRaises(FileNotFoundError):
                os.listdir(Path.home() / ".config/nel3ab/lbp-garde-essai-absent")
        finally:
            GARDE_ACTIVE[0] = True


if __name__ == "__main__":
    os.umask(0o022)
    unittest.main()
