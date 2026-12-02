"""La série de conformité sur le dépôt, puis sur un faux moteur cassé exprès par contrôle."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from moteurs.socle import conformite

DEPOT = conformite.DEPOT
ENVELOPPE = 'from moteurs.socle.salle import principal\n\nprincipal("{code}")\n'


class FauxDepot:
    """Le manifeste, les fiches et les scripts du dépôt, recopiés pour être cassés.

    Chaque enveloppe externe qui existe et chaque module de moteur: une console
    née sur le socle (la PS3 du 2 décembre 2026) n'est pas en migration, et C2
    exige son module et son enveloppe. Sans eux, le faux dépôt intact rougirait.
    """

    def __enter__(self) -> Path:
        self.temporaire = tempfile.TemporaryDirectory()
        racine = Path(self.temporaire.name)
        (racine / "consoles").mkdir()
        shutil.copy(DEPOT / "consoles/consoles.json", racine / "consoles")
        for chemin in DEPOT.glob("moteurs/*/moteur.json"):
            cible = racine / chemin.relative_to(DEPOT)
            cible.parent.mkdir(parents=True)
            shutil.copy(chemin, cible)
        (racine / "docker").mkdir()
        scripts = {c["form"]["script"] for c in conformite.externes(conformite.manifeste())}
        for script in sorted(scripts | set(conformite.EN_MIGRATION.values())):
            if (DEPOT / script).is_file():
                shutil.copy(DEPOT / script, racine / script)
        for module in DEPOT.glob("moteurs/*/adaptateur.py"):
            shutil.copy(module, racine / module.relative_to(DEPOT))
        for script, _motif in conformite.LANCEURS.values():
            (racine / script).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(DEPOT / script, racine / script)
        return racine

    def __exit__(self, *_exception) -> None:
        self.temporaire.cleanup()


def changer_fiche(racine: Path, moteur: str, **champs) -> None:
    chemin = racine / "moteurs" / moteur / "moteur.json"
    brut = json.loads(chemin.read_text(encoding="utf-8"))
    brut.update(champs)
    chemin.write_text(json.dumps(brut), encoding="utf-8")


class Depot(unittest.TestCase):
    def test_le_depot_est_conforme(self):
        self.assertEqual(conformite.ecarts(), [])

    def test_un_faux_depot_intact_est_conforme(self):
        """Le jumeau des cas cassés: la copie seule ne fait rien échouer."""
        with FauxDepot() as racine:
            self.assertEqual(conformite.ecarts(racine), [])


class C1(unittest.TestCase):
    def test_un_executable_renomme_est_nomme(self):
        with FauxDepot() as racine:
            changer_fiche(racine, "eden", executable="usr/bin/eden")
            self.assertEqual(
                conformite.c1_fiches(racine),
                ["C1 eden: le processus eden n'est pas dans le manifeste ['eden-cli']"],
            )

    def test_une_fiche_d_un_moteur_inconnu_est_nommee(self):
        with FauxDepot() as racine:
            inconnu = racine / "moteurs/citron/moteur.json"
            inconnu.parent.mkdir()
            shutil.copy(racine / "moteurs/eden/moteur.json", inconnu)
            changer_fiche(racine, "citron", name="citron")
            self.assertEqual(
                conformite.c1_fiches(racine),
                ["C1 citron: aucun moteur de ce nom dans le manifeste"],
            )

    def test_une_fiche_mal_formee_est_nommee(self):
        with FauxDepot() as racine:
            changer_fiche(racine, "xenia", executable="/usr/bin/xenia_edge")
            (ecart,) = conformite.c1_fiches(racine)
            self.assertTrue(ecart.startswith("C1 xenia:") and "relatif" in ecart, ecart)


class C2(unittest.TestCase):
    def test_une_console_sans_fiche_est_nommee(self):
        with FauxDepot() as racine:
            (racine / "moteurs/eden/moteur.json").unlink()
            self.assertEqual(
                conformite.c2_consoles(racine),
                ["C2 switch2: aucune fiche moteurs/eden/moteur.json"],
            )

    def test_un_moteur_sorti_de_migration_sans_module_ni_enveloppe_est_nomme(self):
        with FauxDepot() as racine:
            # Le faux dépôt copie chaque module de moteur: celui-ci le retire.
            (racine / "moteurs/xenia/adaptateur.py").unlink()
            hors = {k: v for k, v in conformite.EN_MIGRATION.items() if k != "xenia"}
            self.assertEqual(
                conformite.c2_consoles(racine, hors),
                [
                    "C2 x360: aucun module moteurs/xenia/adaptateur.py",
                    'C2 x360: docker/xbox360-room.py doit appeler principal("x360"), il appelle []',
                ],
            )

    def test_une_enveloppe_qui_lance_une_autre_console_est_nommee(self):
        with FauxDepot() as racine:
            hors = {k: v for k, v in conformite.EN_MIGRATION.items() if k != "xenia"}
            (racine / "moteurs/xenia/adaptateur.py").write_text("")
            (racine / "docker/xbox360-room.py").write_text(ENVELOPPE.format(code="switch"))
            self.assertEqual(
                conformite.c2_consoles(racine, hors),
                [
                    'C2 x360: docker/xbox360-room.py doit appeler principal("x360"), '
                    "il appelle ['switch']"
                ],
            )
            # Le jumeau: la bonne enveloppe passe.
            (racine / "docker/xbox360-room.py").write_text(ENVELOPPE.format(code="x360"))
            self.assertEqual(conformite.c2_consoles(racine, hors), [])

    def test_une_enveloppe_ps3_qui_lance_la_ps4_est_nommee(self):
        """Même forme de titre pour la PS3 et la PS4: une enveloppe qui se tromperait de
        console ne serait vue par aucun refus de titre."""
        with FauxDepot() as racine:
            (racine / "docker/ps3-room.py").write_text(ENVELOPPE.format(code="ps4"))
            self.assertEqual(
                conformite.c2_consoles(racine),
                ["C2 ps3: docker/ps3-room.py doit appeler principal(\"ps3\"), il appelle ['ps4']"],
            )

    def test_une_console_nee_sur_le_socle_sans_module_est_nommee(self):
        with FauxDepot() as racine:
            (racine / "moteurs/shadps4/adaptateur.py").unlink()
            self.assertEqual(
                conformite.c2_consoles(racine),
                ["C2 ps4: aucun module moteurs/shadps4/adaptateur.py"],
            )


class C8(unittest.TestCase):
    def test_le_lanceur_de_xenia_nomme_l_executable_de_sa_fiche(self):
        self.assertEqual(conformite.c8_lanceurs(), [])
        self.assertEqual(sorted(conformite.LANCEURS), ["pcsx2", "rpcs3", "shadps4", "xenia"])

    def test_une_fiche_ou_un_lanceur_playstation_change_seul_est_nomme(self):
        for moteur, lanceur, avant, apres in (
            ("rpcs3", "rpcs3.sh", "usr/bin/rpcs3}", "AppRun}"),
            ("pcsx2", "pcsx2.sh", "usr/bin/pcsx2-qt}", "usr/bin/pcsx2}"),
            ("shadps4", "shadps4.sh", "usr/bin/shadps4}", "usr/bin/shadPS4}"),
        ):
            with self.subTest(moteur=moteur, change="fiche"), FauxDepot() as racine:
                changer_fiche(racine, moteur, executable="usr/bin/autre")
                (ecart,) = conformite.c8_lanceurs(racine)
                self.assertTrue(ecart.startswith(f"C8 {moteur}:"), ecart)
            with self.subTest(moteur=moteur, change="lanceur"), FauxDepot() as racine:
                chemin = racine / "spikes/playstation" / lanceur
                texte = chemin.read_text(encoding="utf-8")
                self.assertEqual(texte.count(avant), 1)
                chemin.write_text(texte.replace(avant, apres), encoding="utf-8")
                (ecart,) = conformite.c8_lanceurs(racine)
                self.assertIn(f"lance ['{apres[:-1]}']", ecart)

    def test_une_fiche_modifiee_seule_est_nommee(self):
        with FauxDepot() as racine:
            changer_fiche(racine, "xenia", executable="usr/bin/xenia_canary")
            self.assertEqual(
                conformite.c8_lanceurs(racine),
                [
                    "C8 xenia: spikes/xbox360/xenia.sh lance ['usr/bin/xenia_edge'], "
                    "la fiche usr/bin/xenia_canary"
                ],
            )

    def test_un_lanceur_modifie_seul_est_nomme(self):
        with FauxDepot() as racine:
            lanceur = racine / "spikes/xbox360/xenia.sh"
            texte = lanceur.read_text(encoding="utf-8")
            lanceur.write_text(texte.replace("usr/bin/xenia_edge}", "usr/bin/xenia}"))
            (ecart,) = conformite.c8_lanceurs(racine)
            self.assertIn("lance ['usr/bin/xenia']", ecart)


class C12(unittest.TestCase):
    def test_une_entree_perimee_est_nommee(self):
        with FauxDepot() as racine:
            (racine / "docker/xbox360-room.py").write_text(ENVELOPPE.format(code="x360"))
            self.assertEqual(
                conformite.c12_migration(racine),
                [
                    "C12 xenia: docker/xbox360-room.py est déjà une enveloppe du socle, "
                    "entrée périmée"
                ],
            )

    def test_une_entree_qui_ne_nomme_pas_le_script_du_manifeste_est_nommee(self):
        with FauxDepot() as racine:
            faux = {**conformite.EN_MIGRATION, "xenia": "docker/xbox360-room-socle.py"}
            self.assertEqual(
                conformite.c12_migration(racine, faux),
                [
                    "C12 xenia: en migration depuis docker/xbox360-room-socle.py, "
                    "le manifeste lance docker/xbox360-room.py"
                ],
            )

    def test_un_ancien_script_disparu_est_nomme(self):
        with FauxDepot() as racine:
            (racine / "docker/switch2-room.py").unlink()
            self.assertEqual(
                conformite.c12_migration(racine),
                ["C12 eden: docker/switch2-room.py n'existe plus"],
            )


if __name__ == "__main__":
    unittest.main()
