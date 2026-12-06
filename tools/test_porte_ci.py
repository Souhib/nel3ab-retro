"""`porte-ci.py`, lancé comme la CI le lance : `python3`, le vrai `just`, des fichiers.

Chaque refus a son jumeau qui passe, et chaque jumeau change l'objet que
l'essai vérifie ensuite (règle 4 de CLAUDE.md).

- `recettes` lit le vrai justfile, ou une copie jetable où une recette est
  ajoutée à `check` ou à `front`, et un `BESOINS` écrit comme GitHub l'écrit :
  `{"tache": {"result": "success", "outputs": {"recettes": "a b"}}}`.
- `recettes --ci-yml` lit le vrai `.github/workflows/ci.yml` : c'est l'essai
  qui fait refuser à la porte locale une recette que la CI ne lancerait pas.
- `tranches` lit les fichiers que Bunpō v0.1.4 a écrits le 6 décembre 2026
  pour quatre fichiers en deux tranches (`echantillons/bunpo-v0.1.4/`, la
  tranche 1 avec un fichier en échec, noté « - »), copiés puis altérés.

Lancer : `python3 tools/test_porte_ci.py` ; demande `just` dans le PATH.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

DEPOT = Path(__file__).resolve().parents[1]
OUTIL = DEPOT / "tools" / "porte-ci.py"
CI_YML = DEPOT / ".github" / "workflows" / "ci.yml"
ECHANTILLONS = DEPOT / "tools" / "echantillons" / "bunpo-v0.1.4"

#: Ce que les tâches de `ci.yml` lancent. Un double de la déclaration, pour
#: éprouver la lecture de `BESOINS` ; `test_ci_yml_couvre_check` lit la vraie.
LANCEES = {
    "rust": "fmt-check lint test",
    "python": "control salles-dore moteurs-test outils-test",
    "page": "front-static readouts-check contract-check front-check",
    "vitest-bilan": "front-test",
}


def besoins(**surcharges: dict) -> str:
    taches: dict[str, dict] = {
        nom: {"result": "success", "outputs": {"recettes": noms}} for nom, noms in LANCEES.items()
    }
    taches["secrets"] = {"result": "success", "outputs": {}}
    taches["vitest"] = {"result": "success", "outputs": {}}
    taches.update(surcharges)
    return json.dumps(taches)


def lancer(*args: str, env_besoins: str | None = None) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "BESOINS"}
    if env_besoins is not None:
        env["BESOINS"] = env_besoins
    return subprocess.run(  # noqa: S603 - l'outil du dépôt, arguments fixes
        [sys.executable, str(OUTIL), *args], capture_output=True, text=True, env=env, check=False
    )


class Recettes(unittest.TestCase):
    def setUp(self) -> None:
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.dossier = Path(dossier.name)
        self.justfile = self.dossier / "justfile"
        shutil.copy(DEPOT / "justfile", self.justfile)

    def ajouter(self, recette: str, a: str) -> None:
        """Ajoute `recette` (un corps qui travaille) aux dépendances de `a`."""
        texte = self.justfile.read_text(encoding="utf-8")
        avant = len(texte)
        texte = texte.replace(f"\n{a}: ", f"\n{a}: {recette} ", 1)
        self.assertNotEqual(len(texte), avant, f"la ligne `{a}:` est introuvable")
        texte += f"\n{recette}:\n    echo {recette}\n"
        self.justfile.write_text(texte, encoding="utf-8")

    def test_le_vrai_justfile_est_couvert(self) -> None:
        r = lancer("recettes", "--justfile", str(self.justfile), env_besoins=besoins())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("`check` entier est lancé", r.stdout)

    def test_une_recette_ajoutee_a_check_que_personne_ne_lance_est_refusee(self) -> None:
        self.ajouter("nouvelle-porte", "check")
        r = lancer("recettes", "--justfile", str(self.justfile), env_besoins=besoins())
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(
            "`nouvelle-porte` est dans `check` et aucune tâche de la CI ne la lance", r.stderr
        )

    def test_une_dependance_profonde_que_personne_ne_lance_est_refusee(self) -> None:
        self.ajouter("front-autre", "front")
        r = lancer("recettes", "--justfile", str(self.justfile), env_besoins=besoins())
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("`front-autre` est dans `check`", r.stderr)

    def test_la_meme_recette_lancee_par_une_tache_passe(self) -> None:
        self.ajouter("nouvelle-porte", "check")
        lancees = besoins(
            page={"result": "success", "outputs": {"recettes": "front-static nouvelle-porte"}}
        )
        r = lancer("recettes", "--justfile", str(self.justfile), env_besoins=lancees)
        self.assertNotIn("nouvelle-porte` est dans", r.stderr)
        # `page` ne lance plus readouts-check, contract-check ni front-check :
        # ce sont les seuls refus.
        self.assertEqual(r.returncode, 1)
        for nom in ("readouts-check", "contract-check", "front-check"):
            self.assertIn(f"`{nom}` est dans `check`", r.stderr)
        self.assertEqual(r.stderr.count("aucune tâche de la CI ne la lance"), 3, r.stderr)

    def test_une_recette_qui_rassemble_couvre_ses_dependances(self) -> None:
        lancees = besoins(
            **{"vitest-bilan": {"result": "success", "outputs": {"recettes": "front"}}}
        )
        r = lancer("recettes", "--justfile", str(self.justfile), env_besoins=lancees)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_sans_front_test_la_page_n_est_pas_couverte(self) -> None:
        lancees = besoins(**{"vitest-bilan": {"result": "success", "outputs": {}}})
        r = lancer("recettes", "--justfile", str(self.justfile), env_besoins=lancees)
        self.assertEqual(r.returncode, 1)
        self.assertIn("`front-test` est dans `check`", r.stderr)

    def test_une_tache_qui_n_a_pas_reussi_est_refusee(self) -> None:
        for resultat in ("failure", "cancelled", "skipped"):
            with self.subTest(resultat=resultat):
                lancees = besoins(vitest={"result": resultat, "outputs": {}})
                r = lancer("recettes", "--justfile", str(self.justfile), env_besoins=lancees)
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn(f"la tâche `vitest` a fini `{resultat}`, pas `success`", r.stderr)

    def test_une_recette_inconnue_est_refusee(self) -> None:
        lancees = besoins(
            rust={"result": "success", "outputs": {"recettes": "fmt-check lint test lint-x"}}
        )
        r = lancer("recettes", "--justfile", str(self.justfile), env_besoins=lancees)
        self.assertEqual(r.returncode, 1)
        self.assertIn("déclare `lint-x`, que le justfile ne connaît pas", r.stderr)

    def test_sans_besoins_l_outil_ne_juge_pas(self) -> None:
        for brut in (None, "", "{}", "null"):
            with self.subTest(brut=brut):
                r = lancer("recettes", "--justfile", str(self.justfile), env_besoins=brut)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_ci_yml_couvre_check(self) -> None:
        r = lancer("recettes", "--justfile", str(DEPOT / "justfile"), "--ci-yml", str(CI_YML))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_ci_yml_sans_une_ligne_ne_couvre_plus_check(self) -> None:
        copie = self.dossier / "ci.yml"
        texte = CI_YML.read_text(encoding="utf-8")
        self.assertIn("RECETTES: fmt-check lint test\n", texte)
        copie.write_text(
            texte.replace("RECETTES: fmt-check lint test\n", "RECETTES: fmt-check\n"),
            encoding="utf-8",
        )
        r = lancer("recettes", "--justfile", str(self.justfile), "--ci-yml", str(copie))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("`lint` est dans `check`", r.stderr)
        self.assertIn("`test` est dans `check`", r.stderr)

    def test_une_tache_que_porte_n_attend_pas_est_refusee(self) -> None:
        copie = self.dossier / "ci.yml"
        texte = CI_YML.read_text(encoding="utf-8")
        attente = "needs: [secrets, rust, python, page, vitest, vitest-bilan, supply-chain, docs]"
        self.assertIn(attente, texte)
        copie.write_text(texte.replace(attente, attente.replace(" docs]", "]")), encoding="utf-8")
        r = lancer("recettes", "--justfile", str(self.justfile), "--ci-yml", str(copie))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("la tâche `docs` n'est pas dans les `needs` de `porte`", r.stderr)
        self.assertEqual(r.stderr.count("n'est pas dans les `needs`"), 1, r.stderr)


class Tranches(unittest.TestCase):
    def setUp(self) -> None:
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.dossier = Path(dossier.name)
        for chemin in ECHANTILLONS.glob("*.json"):
            shutil.copy(chemin, self.dossier)

    def lire(self, nom: str) -> dict:
        return json.loads((self.dossier / nom).read_text(encoding="utf-8"))

    def ecrire(self, nom: str, contenu: dict) -> None:
        (self.dossier / nom).write_text(json.dumps(contenu), encoding="utf-8")

    def test_les_fichiers_de_bunpo_passent(self) -> None:
        r = lancer("tranches", str(self.dossier))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(
            "les 2 tranches ont lancé chacune exactement ce qui leur était confié", r.stdout
        )

    def test_un_fichier_confie_et_jamais_lance_est_refuse(self) -> None:
        rapport = self.lire("report-0.json")
        del rapport["tests"]["src/c.test.tsx"]
        self.ecrire("report-0.json", rapport)
        r = lancer("tranches", str(self.dossier))
        self.assertEqual(r.returncode, 1)
        self.assertIn(
            "la tranche 0 n'a pas lancé 1 fichier(s) confié(s) : src/c.test.tsx", r.stderr
        )

    def test_un_fichier_lance_sans_etre_confie_est_refuse(self) -> None:
        rapport = self.lire("report-1.json")
        rapport["tests"]["src/a.test.ts"] = {"timed": True, "ms": 5}
        self.ecrire("report-1.json", rapport)
        r = lancer("tranches", str(self.dossier))
        self.assertEqual(r.returncode, 1)
        self.assertIn(
            "la tranche 1 a lancé 1 fichier(s) qui ne lui étaient pas confiés : src/a.test.ts",
            r.stderr,
        )

    def test_un_rapport_absent_est_refuse(self) -> None:
        (self.dossier / "report-1.json").unlink()
        r = lancer("tranches", str(self.dossier))
        self.assertEqual(r.returncode, 1)
        self.assertIn("la tranche 1 n'a pas de rapport", r.stderr)

    def test_un_manifeste_absent_est_refuse(self) -> None:
        (self.dossier / "manifest-1.json").unlink()
        (self.dossier / "report-1.json").unlink()
        r = lancer("tranches", str(self.dossier))
        self.assertEqual(r.returncode, 1)
        self.assertIn("la tranche 1 n'a pas de manifeste", r.stderr)

    def test_un_format_inconnu_n_est_pas_lu(self) -> None:
        rapport = self.lire("report-0.json")
        rapport["version"] = 2
        self.ecrire("report-0.json", rapport)
        r = lancer("tranches", str(self.dossier))
        self.assertEqual(r.returncode, 2)
        self.assertIn("format de Bunpō 2", r.stderr)

    def test_un_dossier_vide_n_est_pas_un_succes(self) -> None:
        for chemin in self.dossier.glob("*.json"):
            chemin.unlink()
        r = lancer("tranches", str(self.dossier))
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
