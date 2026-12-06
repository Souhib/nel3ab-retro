"""`porte-ci.py`, lancé comme la CI le lance : `python3`, le vrai `just`, des fichiers.

Chaque refus a son jumeau qui passe, et chaque jumeau change l'objet que
l'essai vérifie ensuite (règle 4 de CLAUDE.md).

- `recettes` lit le vrai justfile, ou une copie jetable où une recette est
  ajoutée à `check`, à `front` ou à `front-test`, et un `BESOINS` écrit comme
  GitHub l'écrit : `{"tache": {"result": "success", "outputs": {"recettes":
  "a b"}}}`. Les tranches publient `recettes_en_tranches`.
- `recettes --ci-yml` lit le vrai `.github/workflows/ci.yml`, ou une copie
  altérée : c'est l'essai qui fait refuser à la porte locale une recette que
  la CI ne lancerait pas.
- `tranches` lit les fichiers que Bunpō v0.1.4 a écrits le 6 décembre 2026
  pour quatre fichiers en deux tranches (`echantillons/bunpo-v0.1.4/`, la
  tranche 1 avec un fichier en échec, noté « - »), copiés puis altérés.

Lancer : `python3 tools/test_porte_ci.py` ; demande `just` dans le PATH.
"""

import fnmatch
import json
import os
import re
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
}
#: Ce que chaque tranche de la matrice `vitest` lance sur sa part.
EN_TRANCHES = {"vitest": "front-test"}

ATTENTE = "needs: [secrets, rust, python, page, vitest, vitest-bilan, supply-chain, docs]"


def besoins(**surcharges: dict) -> str:
    taches: dict[str, dict] = {
        nom: {"result": "success", "outputs": {"recettes": noms}} for nom, noms in LANCEES.items()
    }
    taches.update(
        {
            nom: {"result": "success", "outputs": {"recettes_en_tranches": noms}}
            for nom, noms in EN_TRANCHES.items()
        }
    )
    for nom in ("secrets", "vitest-bilan", "supply-chain", "docs"):
        taches[nom] = {"result": "success", "outputs": {}}
    taches.update(surcharges)
    return json.dumps(taches)


def lancer(*args: str, env_besoins: str | None = None) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "BESOINS"}
    if env_besoins is not None:
        env["BESOINS"] = env_besoins
    return subprocess.run(  # noqa: S603 - l'outil du dépôt, arguments fixes
        [sys.executable, str(OUTIL), *args], capture_output=True, text=True, env=env, check=False
    )


class Copies(unittest.TestCase):
    """Un dossier jetable avec une copie du vrai justfile et du vrai `ci.yml`."""

    def setUp(self) -> None:
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.dossier = Path(dossier.name)
        self.justfile = self.dossier / "justfile"
        shutil.copy(DEPOT / "justfile", self.justfile)
        self.ci_yml = self.dossier / "ci.yml"
        shutil.copy(CI_YML, self.ci_yml)

    def remplacer(self, chemin: Path, avant: str, apres: str) -> None:
        """Remplace `avant`, qui doit être dans le fichier, une fois."""
        texte = chemin.read_text(encoding="utf-8")
        self.assertIn(avant, texte, f"{avant!r} est introuvable dans {chemin.name}")
        chemin.write_text(texte.replace(avant, apres, 1), encoding="utf-8")

    def ajouter(self, recette: str, a: str) -> None:
        """Ajoute `recette` (un corps qui travaille) aux dépendances de `a`."""
        texte = self.justfile.read_text(encoding="utf-8")
        ligne = re.compile(rf"^{re.escape(a)}:", re.MULTILINE)
        self.assertEqual(len(ligne.findall(texte)), 1, f"la ligne `{a}:` est introuvable")
        texte = ligne.sub(f"{a}: {recette}", texte, count=1)
        self.justfile.write_text(texte + f"\n{recette}:\n    echo {recette}\n", encoding="utf-8")

    def ci(self) -> subprocess.CompletedProcess[str]:
        return lancer("recettes", "--justfile", str(self.justfile), "--ci-yml", str(self.ci_yml))

    def gh(self, lancees: str | None = None) -> subprocess.CompletedProcess[str]:
        return lancer(
            "recettes", "--justfile", str(self.justfile), env_besoins=lancees or besoins()
        )


class Recettes(Copies):
    def test_le_vrai_justfile_est_couvert(self) -> None:
        r = self.gh()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("`check` entier est lancé", r.stdout)

    def test_une_recette_ajoutee_a_check_que_personne_ne_lance_est_refusee(self) -> None:
        self.ajouter("nouvelle-porte", "check")
        r = self.gh()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(
            "`nouvelle-porte` est dans `check` et aucune tâche de la CI ne la lance", r.stderr
        )

    def test_une_dependance_profonde_que_personne_ne_lance_est_refusee(self) -> None:
        self.ajouter("front-autre", "front")
        r = self.gh()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("`front-autre` est dans `check`", r.stderr)

    def test_la_meme_recette_lancee_par_une_tache_passe(self) -> None:
        self.ajouter("nouvelle-porte", "check")
        lancees = besoins(
            page={"result": "success", "outputs": {"recettes": "front-static nouvelle-porte"}}
        )
        r = self.gh(lancees)
        self.assertNotIn("nouvelle-porte` est dans", r.stderr)
        # `page` ne lance plus readouts-check, contract-check ni front-check :
        # ce sont les seuls refus.
        self.assertEqual(r.returncode, 1)
        for nom in ("readouts-check", "contract-check", "front-check"):
            self.assertIn(f"`{nom}` est dans `check`", r.stderr)
        self.assertEqual(r.stderr.count("aucune tâche de la CI ne la lance"), 3, r.stderr)

    def test_une_recette_qui_rassemble_couvre_ses_dependances(self) -> None:
        lancees = besoins(
            page={
                "result": "success",
                "outputs": {"recettes": "front readouts-check contract-check front-check"},
            },
            vitest={"result": "success", "outputs": {}},
        )
        r = self.gh(lancees)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_sans_front_test_la_page_n_est_pas_couverte(self) -> None:
        r = self.gh(besoins(vitest={"result": "success", "outputs": {}}))
        self.assertEqual(r.returncode, 1)
        self.assertIn("`front-test` est dans `check`", r.stderr)

    def test_une_recette_en_tranches_avec_une_dependance_est_refusee(self) -> None:
        """Le 6 décembre 2026, revue : ce que `front-test` gagnerait.

        Chaque tranche lance `just front-test` ; une dépendance tournerait une
        fois par tranche, sur la part de personne.
        """
        self.ajouter("front-couverture", "front-test")
        for r in (self.gh(), self.ci()):
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn(
                "`front-test` est lancée en tranches et dépend de `front-couverture`", r.stderr
            )
            # Couverte par la fermeture : le seul refus est celui de la dépendance.
            self.assertEqual(r.stderr.count("\n  - "), 1, r.stderr)

    def test_la_meme_dependance_sous_une_recette_sans_tranches_passe(self) -> None:
        self.ajouter("front-couverture", "front-static")
        for r in (self.gh(), self.ci()):
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_une_recette_declaree_qui_prend_des_parametres_est_refusee(self) -> None:
        """`just control salles-dore` donnerait `salles-dore` à `control`."""
        self.remplacer(
            self.justfile,
            "control:\n    cd control && uv run poe check\n",
            "control *args:\n    cd control && uv run poe check {{args}}\n",
        )
        for r in (self.gh(), self.ci()):
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("déclare `control`, qui prend des paramètres", r.stderr)

    def test_un_alias_couvre_sa_cible(self) -> None:
        texte = self.justfile.read_text(encoding="utf-8")
        self.justfile.write_text(texte + "\nalias fc := fmt-check\n", encoding="utf-8")
        lancees = besoins(rust={"result": "success", "outputs": {"recettes": "fc lint test"}})
        r = self.gh(lancees)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_une_tache_qui_publie_les_deux_sorties_est_lue_entiere(self) -> None:
        """Une tâche qui publie `recettes` et `recettes_en_tranches` : les deux comptent."""
        lancees = besoins(
            vitest={
                "result": "success",
                "outputs": {"recettes": "lint-x", "recettes_en_tranches": "front-test"},
            }
        )
        r = self.gh(lancees)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(
            "la tâche `vitest` déclare `lint-x`, que le justfile ne connaît pas", r.stderr
        )

    def test_une_tache_qui_n_a_pas_reussi_est_refusee(self) -> None:
        for resultat in ("failure", "cancelled", "skipped"):
            with self.subTest(resultat=resultat):
                r = self.gh(besoins(vitest={"result": resultat, "outputs": {}}))
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn(f"la tâche `vitest` a fini `{resultat}`, pas `success`", r.stderr)

    def test_une_recette_inconnue_est_refusee(self) -> None:
        lancees = besoins(
            rust={"result": "success", "outputs": {"recettes": "fmt-check lint test lint-x"}}
        )
        r = self.gh(lancees)
        self.assertEqual(r.returncode, 1)
        self.assertIn("déclare `lint-x`, que le justfile ne connaît pas", r.stderr)

    def test_sans_besoins_l_outil_ne_juge_pas(self) -> None:
        for brut in (None, "", "{}", "null"):
            with self.subTest(brut=brut):
                r = lancer("recettes", "--justfile", str(self.justfile), env_besoins=brut)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)


class CiYml(Copies):
    """La porte locale : les lignes `RECETTES` de `ci.yml` contre le justfile."""

    def test_ci_yml_couvre_check(self) -> None:
        r = lancer("recettes", "--justfile", str(DEPOT / "justfile"), "--ci-yml", str(CI_YML))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("RECETTES_EN_TRANCHES", r.stdout)

    def test_ci_yml_sans_une_ligne_ne_couvre_plus_check(self) -> None:
        self.remplacer(self.ci_yml, "RECETTES: fmt-check lint test\n", "RECETTES: fmt-check\n")
        r = self.ci()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("`lint` est dans `check`", r.stderr)
        self.assertIn("`test` est dans `check`", r.stderr)

    def test_une_declaration_que_son_etape_ne_lance_pas_est_refusee(self) -> None:
        """Le 6 décembre 2026, revue : `front-test` comptait par son nom.

        Le bilan publiait `front-test` par un simple `echo`, et les tranches
        lançaient `npx vitest run` : une ligne ajoutée à la recette, une
        dépendance ou un `pretest` tournaient en local et jamais en CI.
        """
        self.remplacer(
            self.ci_yml,
            'BUNPO_TESTS_FILE="$part" just $RECETTES_EN_TRANCHES',
            'BUNPO_TESTS_FILE="$part" npx vitest run',
        )
        r = self.ci()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertRegex(
            r.stderr,
            r"l'étape qui déclare RECETTES_EN_TRANCHES n° \d ne lance pas "
            r"`just \$RECETTES_EN_TRANCHES`",
        )
        self.assertEqual(r.stderr.count("\n  - "), 1, r.stderr)

    def test_une_declaration_sans_tranches_que_son_etape_ne_lance_pas_est_refusee(self) -> None:
        self.remplacer(self.ci_yml, "          just $RECETTES\n", "          true\n")
        r = self.ci()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("l'étape qui déclare RECETTES n° 1 ne lance pas `just $RECETTES`", r.stderr)

    def test_une_tache_que_porte_n_attend_pas_est_refusee(self) -> None:
        self.remplacer(self.ci_yml, ATTENTE, ATTENTE.replace(", docs]", "]"))
        r = self.ci()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("la tâche `docs` n'est pas dans les `needs` de `porte`", r.stderr)
        self.assertEqual(r.stderr.count("n'est pas dans les `needs`"), 1, r.stderr)

    def test_une_tache_a_tiret_que_porte_n_attend_pas_est_refusee(self) -> None:
        self.remplacer(self.ci_yml, ATTENTE, ATTENTE.replace(" supply-chain,", ""))
        r = self.ci()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("la tâche `supply-chain` n'est pas dans les `needs` de `porte`", r.stderr)

    def test_une_tache_suivie_d_un_commentaire_que_porte_n_attend_pas_est_refusee(self) -> None:
        """Le 6 décembre 2026, revue : `  lent:   # …` échappait à la lecture."""
        self.remplacer(
            self.ci_yml,
            "\n  supply-chain:\n",
            "\n  lent:   # une tâche ajoutée\n    runs-on: ubuntu-latest\n"
            "    steps:\n      - run: exit 1\n\n  supply-chain:\n",
        )
        r = self.ci()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("la tâche `lent` n'est pas dans les `needs` de `porte`", r.stderr)

    def test_une_ligne_de_tache_illisible_n_est_pas_jugee(self) -> None:
        self.remplacer(self.ci_yml, "\n  supply-chain:\n", '\n  "supply-chain":\n')
        r = self.ci()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("ligne de tâche illisible", r.stderr)

    def test_le_bilan_ne_telecharge_que_les_tranches(self) -> None:
        """Le 6 décembre 2026, revue : le motif prenait aussi les durées du bilan.

        Relancé seul (run 47591281403, essai 2), le bilan a téléchargé
        `bunpo-vitest-durees`, ses propres durées de l'essai 1, et Bunpō a
        fusionné le même passage deux fois (« run 2 »).
        """
        texte = CI_YML.read_text(encoding="utf-8")
        motifs = re.findall(r"^\s+pattern: (\S+)$", texte, re.MULTILINE)
        noms = re.findall(
            r"uses: actions/upload-artifact@\S+\n(?:[ ]+[^ \n-].*\n)*?[ ]+name: (.+)\n", texte
        )
        tranches = [nom for nom in noms if "strategy.job-index" in nom]
        self.assertEqual(len(motifs), 1, motifs)
        self.assertEqual(len(tranches), 1, noms)
        self.assertGreater(len(noms), 1, noms)
        self.assertEqual([nom for nom in noms if fnmatch.fnmatchcase(nom, motifs[0])], tranches)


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

    def reussir(self) -> None:
        """Le fichier en échec de l'échantillon, réussi en 900 ms."""
        rapport = self.lire("report-1.json")
        self.assertEqual(rapport["tests"]["src/b.test.ts"], {"timed": False, "ms": 0})
        rapport["tests"]["src/b.test.ts"] = {"timed": True, "ms": 900}
        self.ecrire("report-1.json", rapport)

    def test_les_fichiers_de_bunpo_passent(self) -> None:
        self.reussir()
        r = lancer("tranches", str(self.dossier))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(
            "les 2 tranches ont lancé chacune exactement ce qui leur était confié", r.stdout
        )

    def test_un_fichier_en_echec_est_refuse(self) -> None:
        """Le 6 décembre 2026, revue : « - » comptait comme lancé.

        Le statut de la tranche était le seul signal d'un échec ; le bilan du
        passage rouge exprès 47590154484 était vert.
        """
        r = lancer("tranches", str(self.dossier))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("la tranche 1 a 1 fichier(s) en échec : src/b.test.ts", r.stderr)
        self.assertEqual(r.stderr.count("\n  - "), 1, r.stderr)

    def test_un_fichier_confie_et_jamais_lance_est_refuse(self) -> None:
        self.reussir()
        rapport = self.lire("report-0.json")
        del rapport["tests"]["src/c.test.tsx"]
        self.ecrire("report-0.json", rapport)
        r = lancer("tranches", str(self.dossier))
        self.assertEqual(r.returncode, 1)
        self.assertIn(
            "la tranche 0 n'a pas lancé 1 fichier(s) confié(s) : src/c.test.tsx", r.stderr
        )

    def test_un_fichier_lance_sans_etre_confie_est_refuse(self) -> None:
        self.reussir()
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
        self.reussir()
        for nom in ("report-0.json", "manifest-0.json"):
            with self.subTest(nom=nom):
                original = self.lire(nom)
                self.ecrire(nom, {**original, "version": 2})
                r = lancer("tranches", str(self.dossier))
                self.ecrire(nom, original)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn(f"{nom} : format de Bunpō 2", r.stderr)

    def test_un_dossier_vide_n_est_pas_un_succes(self) -> None:
        for chemin in self.dossier.glob("*.json"):
            chemin.unlink()
        r = lancer("tranches", str(self.dossier))
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
