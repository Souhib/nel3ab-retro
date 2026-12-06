"""Le module shadPS4 de la salle PS4, sans émulateur ni carte: la série de conformité.

C3, C4, C6 et C7 pour shadPS4, le dossier de jeu, sa mise à jour voisine, le
contenu additionnel de son seul titre, et l'environnement propre à ce moteur.
"""

import contextlib
import io
import json
import re
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from moteurs.shadps4 import adaptateur, essai
from moteurs.socle import consoles, emplacement, fiche, salle
from moteurs.socle import essai as commun
from moteurs.socle.lancement import DEPOT

FICHE = fiche.lire(DEPOT / "moteurs/shadps4/moteur.json")
PS4 = consoles.externe("ps4")
CUPHEAD = essai.CUPHEAD
VARIABLE = "NEL3AB_PS4_CONFIG"
UTILISATEURS = Path("xdg/shadPS4")


def preparation(racine: Path, lue: fiche.Fiche = FICHE, nom: str = "CUSA20499", **changes):
    """Le contexte d'une partie neuve de Cuphead, réglages d'essai sous `racine`."""
    config = {**essai.reglages_essai(racine, lue), **changes}
    rom = essai.jeu(racine / "roms" / nom)
    slot = emplacement.chemin(config["state"], CUPHEAD, "neuve")
    slot.mkdir(parents=True)
    return salle.Contexte(PS4, lue, config, rom, CUPHEAD, slot, racine / "room-switch-k3y9q2xw")


class C3Preparation(unittest.TestCase):
    def test_le_plan_suit_la_table_et_la_fiche_et_n_ecrit_que_dans_l_emplacement(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine)
            avant = commun.fichiers(racine)
            plan = adaptateur.preparer(contexte)
            nouveaux = commun.fichiers(racine) - avant
            slot = contexte.emplacement
            self.assertEqual(plan.controllers, PS4.players)
            self.assertEqual(plan.pad_layout, FICHE.pad_layout)
            self.assertEqual(commun.chemins_hors_montages(plan), [])
            self.assertEqual(
                sorted(c.relative_to(slot / UTILISATEURS).as_posix() for c in nouveaux),
                ["config.json", "users.json"],
            )
            dossiers = sorted(
                c.relative_to(slot / UTILISATEURS / "home").as_posix()
                for c in (slot / UTILISATEURS / "home").glob("*/*")
            )
            # Sans ces dossiers, une boîte « Save Migration » bloque le démarrage
            # sous X11 (labo, essai a6): un par joueur, chacun avec ses trois.
            self.assertEqual(
                dossiers,
                [f"{u}/{d}" for u in range(1000, 1004) for d in ("inputs", "savedata", "trophy")],
            )
            self.assertEqual(
                plan.command,
                ["bash", "/playstation/shadps4.sh", "--fullscreen", "true", "/game/input"],
            )

    def test_la_configuration_est_celle_du_labo_et_les_joueurs_sont_quatre(self):
        with tempfile.TemporaryDirectory() as temporaire:
            contexte = preparation(Path(temporaire))
            (Path(temporaire) / "addcont/CUSA20499/CUPHEADDLC000000").mkdir(parents=True)
            adaptateur.preparer(contexte)
            dossier = contexte.emplacement / UTILISATEURS
            config = json.loads((dossier / "config.json").read_text())
            users = json.loads((dossier / "users.json").read_text())
        # Le plein écran dans le fichier aussi: une relance demandée par le jeu
        # perd l'option --fullscreen de la ligne de commande (essai h7).
        self.assertIs(config["GPU"]["full_screen"], True)
        self.assertEqual(config["Audio"]["audio_backend"], 0)
        self.assertIs(config["Network"]["connected_to_network"], False)
        self.assertEqual(config["General"]["addon_install_dir"], "/game/addcont")
        self.assertEqual(
            [(u["user_id"], u["user_name"], u["player_index"]) for u in users["Users"]["user"]],
            [(1000 + n, f"Joueur {n + 1}", n + 1) for n in range(4)],
        )


class MiseAJourEtContenu(unittest.TestCase):
    def test_la_mise_a_jour_voisine_est_montee_au_chemin_que_shadps4_cherche(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine)
            essai.jeu(racine / "roms/CUSA20499-UPDATE", categorie="gp")
            plan = adaptateur.preparer(contexte)
        self.assertIn(
            (str(racine / "roms/CUSA20499-UPDATE"), "/game/input-UPDATE"), commun.montages(plan)
        )

    def test_sans_dossier_voisin_aucune_mise_a_jour_n_est_montee(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            plan = adaptateur.preparer(preparation(racine))
            # Un fichier du même nom n'est pas une mise à jour. Il est posé à côté
            # de la ROM du contexte préparé ensuite, sinon `exists()` à la place de
            # `is_dir()` passerait (relecture du 2 décembre 2026).
            avec_fichier = preparation(racine / "b")
            voisin = avec_fichier.rom.parent / f"{avec_fichier.rom.name}-UPDATE"
            voisin.write_bytes(b"pas un dossier")
            self.assertTrue(voisin.is_file())
            avec_fichier = adaptateur.preparer(avec_fichier)
        for p in (plan, avec_fichier):
            self.assertEqual([c for _s, c in commun.montages(p) if c.endswith("-UPDATE")], [])

    def test_un_voisin_patch_sans_update_n_est_pas_monte_et_la_salle_le_dit(self):
        """shadPS4 v.0.21.0 prend `<jeu>-patch` quand `<jeu>-UPDATE` manque (fs.cpp).
        La salle ne monte que `-UPDATE` (D8): sans un mot, le jeu partirait en 1.00."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine)
            essai.jeu(racine / "roms/CUSA20499-patch", categorie="gp")
            with contextlib.redirect_stderr(io.StringIO()) as dit:
                plan = adaptateur.preparer(contexte)
        self.assertEqual(
            [c for _s, c in commun.montages(plan) if c.endswith(("-UPDATE", "-patch"))], []
        )
        (ligne,) = dit.getvalue().splitlines()
        recu = json.loads(ligne)
        self.assertEqual(recu["mise_a_jour_non_montee"], "CUSA20499-patch")
        self.assertIn("CUSA20499-UPDATE", recu["raison"])

    def test_sans_voisin_patch_ou_avec_une_vraie_mise_a_jour_la_salle_ne_dit_rien(self):
        """Les jumeaux: aucun voisin, ou `-UPDATE` à côté de `-patch` (montée, elle)."""
        for voisins in ((), ("CUSA20499-patch", "CUSA20499-UPDATE")):
            with self.subTest(voisins=voisins), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                contexte = preparation(racine)
                for voisin in voisins:
                    essai.jeu(racine / "roms" / voisin, categorie="gp")
                with contextlib.redirect_stderr(io.StringIO()) as dit:
                    plan = adaptateur.preparer(contexte)
                self.assertEqual(dit.getvalue(), "")
                montees = [c for _s, c in commun.montages(plan) if "-" in c.rsplit("/", 1)[-1]]
                self.assertEqual(montees, ["/game/input-UPDATE"] if voisins else [])

    def test_un_dossier_au_nom_pointe_garde_le_meme_suffixe_pour_sa_mise_a_jour(self):
        """serve monte la ROM à /game/input suivi de son suffixe: la mise à jour doit
        suivre, sinon shadPS4 la chercherait à côté d'un autre chemin."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine, nom="Cuphead.v1.04")
            essai.jeu(racine / "roms/Cuphead.v1.04-UPDATE", categorie="gp")
            plan = adaptateur.preparer(contexte)
        self.assertEqual(plan.command[-1], "/game/input.04")
        self.assertIn(
            (str(racine / "roms/Cuphead.v1.04-UPDATE"), "/game/input.04-UPDATE"),
            commun.montages(plan),
        )

    def test_le_contenu_additionnel_de_son_seul_titre_est_monte(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            contexte = preparation(racine)
            (racine / "addcont/CUSA20499/CUPHEADDLC000000").mkdir(parents=True)
            (racine / "addcont/CUSA00001").mkdir()
            plan = adaptateur.preparer(contexte)
        contenus = [(s, c) for s, c in commun.montages(plan) if c.startswith("/game/addcont")]
        self.assertEqual(contenus, [(str(racine / "addcont/CUSA20499"), "/game/addcont/CUSA20499")])

    def test_sans_contenu_pour_ce_titre_rien_n_est_monte_et_le_dossier_reste_vide(self):
        """Le jumeau r4 du labo: sans contenu additionnel, aucun « Entitlement »."""
        for changes in ({}, {"addcont": None}):
            with self.subTest(changes=changes), tempfile.TemporaryDirectory() as temporaire:
                contexte = preparation(Path(temporaire), **changes)
                if changes:
                    contexte = replace(
                        contexte,
                        config={k: v for k, v in contexte.config.items() if k != "addcont"},
                    )
                plan = adaptateur.preparer(contexte)
                config = json.loads(
                    (contexte.emplacement / UTILISATEURS / "config.json").read_text()
                )
                self.assertEqual([c for _s, c in commun.montages(plan) if "addcont" in c], [])
                self.assertEqual(config["General"]["addon_install_dir"], "")


class C4RefusAvantConteneur(unittest.TestCase):
    def lancer(self, racine: Path, titre=CUPHEAD, rom="CUSA20499", fabrique=None, **changes):
        config = {**essai.reglages_essai(racine, FICHE), **changes}
        (fabrique or (lambda chemin: essai.jeu(chemin)))(racine / rom)
        return commun.lancer_sans_commande("ps4", VARIABLE, racine, config, rom, titre)

    def test_chaque_refus_precede_toute_commande_et_toute_copie(self):
        def fichier(chemin: Path) -> None:
            chemin.write_bytes(b"un fichier, pas un dossier")

        def sans_eboot(chemin: Path) -> None:
            essai.jeu(chemin)
            (chemin / "eboot.bin").unlink()

        def sans_sfo(chemin: Path) -> None:
            essai.jeu(chemin)
            (chemin / "sce_sys/param.sfo").unlink()

        def autre_titre(chemin: Path) -> None:
            essai.jeu(chemin, titre="CUSA00001")

        def mise_a_jour(chemin: Path) -> None:
            essai.jeu(chemin, categorie="gp")

        for nom, titre, fabrique, changes, message in (
            ("un fichier", CUPHEAD, fichier, {}, "folder"),
            ("sans eboot.bin", CUPHEAD, sans_eboot, {}, "eboot.bin"),
            ("sans param.sfo", CUPHEAD, sans_sfo, {}, "param.sfo"),
            ("autre titre", CUPHEAD, autre_titre, {}, "CUSA00001"),
            ("une mise à jour", CUPHEAD, mise_a_jour, {}, "update"),
            ("titre PS2", "sles_549.45", None, {}, "Invalid PlayStation 4"),
            ("titre Switch", "0100abcdef012000", None, {}, "Invalid PlayStation 4"),
            ("dossier de mise à jour", "cusa20499-update", None, {}, "Invalid PlayStation 4"),
            ("moteur absent", CUPHEAD, None, {"engine": "/nulle/part"}, "shadPS4"),
            ("contenu absent", CUPHEAD, None, {"addcont": "/nulle/part"}, "addcont"),
            ("captures hors bornes", CUPHEAD, None, {"captures_s": 5}, "captures_s"),
            ("rafraîchissement nul", CUPHEAD, None, {"refresh_hz": 0}, "refresh_hz"),
            ("MangoHud en texte", CUPHEAD, None, {"mangohud": "oui"}, "mangohud"),
        ):
            with self.subTest(refus=nom), tempfile.TemporaryDirectory() as temporaire:
                erreur, appels, servis, copies = self.lancer(
                    Path(temporaire), titre, "CUSA20499", fabrique, **changes
                )
                self.assertIn(message, erreur or "")
                self.assertTrue(erreur.startswith("ValueError"), erreur)
                self.assertEqual((appels, servis, copies), ([], [], []))

    def test_une_couche_que_shadps4_pose_sur_un_jeu_n_est_jamais_un_jeu(self):
        """La règle du worker (switch.rs, `overlay`) et de `inscrire`: un dossier qui
        finit par -UPDATE, -patch ou -mods, casse ASCII ignorée, n'est pas lancé."""
        for nom in (
            "CUSA20499-UPDATE",
            "CUSA20499-update",
            "CUSA20499-patch",
            "CUSA20499-PATCH",
            "CUSA20499-mods",
        ):
            with self.subTest(nom=nom), tempfile.TemporaryDirectory() as temporaire:
                erreur, appels, servis, copies = self.lancer(Path(temporaire), rom=nom)
                self.assertIn("overlay", erreur or "")
                self.assertTrue(erreur.startswith("ValueError"), erreur)
                self.assertEqual((appels, servis, copies), ([], [], []))
        # Les jumeaux: la règle lit la fin du nom, et seulement sa casse ASCII
        # (U+017F, le s long, devient « S » par str.upper(), pas par to_ascii_lowercase).
        for nom in ("CUSA20499-UPDATE-copie", "CUSA20499-mod\u017f"):
            with self.subTest(nom=nom), tempfile.TemporaryDirectory() as temporaire:
                erreur, appels, servis, _copies = self.lancer(Path(temporaire), rom=nom)
                self.assertIsNone(erreur)
                self.assertEqual((appels, len(servis)), ([], 1))

    def test_les_suffixes_des_couches_sont_ceux_du_worker(self):
        """Trois copies de la même règle (worker, salle, salon): celle-ci et celle du
        worker se lisent ici, celle du salon dans control/tests/imports."""
        source = (DEPOT / "core/crates/emulator/src/switch.rs").read_text(encoding="utf-8")
        corps = re.search(r"fn overlay\(path: &Path\) -> bool \{(.*?)\n\}", source, re.S)
        self.assertIsNotNone(corps)
        (liste,) = re.findall(r"\[([^\]]*)\]", corps.group(1))
        self.assertEqual(tuple(re.findall(r'"([^"]*)"', liste)), adaptateur.COUCHES)

    def test_le_jumeau_valide_va_jusqu_a_serve_sans_aucune_commande_avant(self):
        with tempfile.TemporaryDirectory() as temporaire:
            erreur, appels, servis, _copies = self.lancer(Path(temporaire))
        self.assertIsNone(erreur)
        self.assertEqual(appels, [])
        (arguments,) = servis
        self.assertEqual(arguments[4].controllers, 4)
        self.assertIs(arguments[5], adaptateur.backup)


class C6Copie(unittest.TestCase):
    def test_la_copie_prend_les_sauvegardes_et_pas_le_journal_ni_les_caches(self):
        with tempfile.TemporaryDirectory() as temporaire:
            slot = Path(temporaire) / "neuve"
            self.assertIsNone(adaptateur.backup(slot), "un emplacement jamais lancé")
            dossier = slot / UTILISATEURS
            partie = dossier / "home/1000/savedata/CUSA20499/sce_sdmemory/memory.dat"
            partie.parent.mkdir(parents=True)
            partie.write_bytes(b"partie")
            for autre in (dossier / "log/shad_log.txt", slot / "home/.cache/mesa_shader_cache/x"):
                autre.parent.mkdir(parents=True)
                autre.write_bytes(b"pas une sauvegarde")
            copie = adaptateur.backup(slot)
            self.assertEqual(
                sorted(p.relative_to(copie).as_posix() for p in copie.rglob("*") if p.is_file()),
                ["home/1000/savedata/CUSA20499/sce_sdmemory/memory.dat"],
            )


class Environnement(unittest.TestCase):
    def test_les_variables_propres_a_shadps4_et_rien_d_autre(self):
        with tempfile.TemporaryDirectory() as temporaire:
            plan = adaptateur.preparer(preparation(Path(temporaire)))
        trouvees = commun.variables(plan)
        self.assertEqual(trouvees["XDG_DATA_HOME"], "/run-data/xdg")
        self.assertEqual(trouvees["SDL_VIDEO_DRIVER"], "wayland")
        self.assertEqual(trouvees["SDL_AUDIO_DRIVER"], "pulseaudio")
        # IPC sans personne pour lui écrire: le moteur s'est figé sans fenêtre (essai h8).
        self.assertFalse([n for n in trouvees if "IPC" in n or "MANGOHUD" in n])
        self.assertNotIn("NEL3AB_SWAY_X11", trouvees)

    def test_x11_choisit_aussi_le_pilote_video_de_la_sdl(self):
        with tempfile.TemporaryDirectory() as temporaire:
            plan = adaptateur.preparer(preparation(Path(temporaire), replace(FICHE, display="x11")))
        trouvees = commun.variables(plan)
        self.assertEqual((trouvees["NEL3AB_SWAY_X11"], trouvees["SDL_VIDEO_DRIVER"]), ("1", "x11"))


class Principal(unittest.TestCase):
    def test_principal_charge_tout_son_code_avant_serve(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            essai.jeu(racine / "CUSA20499")
            fini = commun.charges_avant_serve(
                "ps4", VARIABLE, racine, essai.reglages_essai(racine, FICHE), "CUSA20499", CUPHEAD
            )
        self.assertEqual(fini.returncode, 0, fini.stderr)
        (charges,) = json.loads(fini.stdout)
        self.assertEqual(
            charges,
            [
                "moteurs",
                "moteurs.shadps4",
                "moteurs.shadps4.adaptateur",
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
        with tempfile.TemporaryDirectory() as temporaire:
            fini = subprocess.run(  # noqa: S603 -- l'interpréteur système, un script du dépôt
                [
                    "/usr/bin/python3",
                    str(DEPOT / "core/crates/worker/../../../docker/ps4-room.py"),
                    str(Path(temporaire) / "CUSA20499"),
                    "sles_549.45",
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
        self.assertIn("ValueError: Invalid PlayStation 4 title or save slot", fini.stderr)


if __name__ == "__main__":
    unittest.main()
