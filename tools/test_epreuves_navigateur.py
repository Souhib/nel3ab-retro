"""`epreuves-navigateur.py`, lancé comme la porte le lance : `python3`, git, `just`.

Chaque essai construit un vrai dépôt git jetable, avec une branche `main` et
une branche de travail, puis lit la sortie et le message de la règle. Chaque
saut a son jumeau qui lance, et chaque jumeau change l'objet que l'essai
vérifie ensuite (règle 4 de CLAUDE.md) : le même dépôt, un seul fichier de
plus ou de moins.

Deux essais prouvent la liste sûre sur le vrai dépôt, à chaque `check` :

- le salon assemblé comme `salon-navigateur` l'assemble (`uv run`, dans
  `control/`), sous une écoute de `open` : aucun fichier qu'il ouvre ou
  importe n'est dans la liste sûre ;
- chaque chemin relatif écrit dans la page (`front/`) ou dans les pilotes
  (`spikes/m3-browser-drive/`) mène hors de la liste sûre.

Lancer : `python3 tools/test_epreuves_navigateur.py` ; demande git, `just` et
`uv` dans le PATH.
"""

import importlib.util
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
OUTIL = DEPOT / "tools" / "epreuves-navigateur.py"

#: La règle elle-même, pour `est_sur` et `fermeture` : son nom porte un tiret.
_spec = importlib.util.spec_from_file_location("epreuves_navigateur", OUTIL)
if _spec is None or _spec.loader is None:
    raise ImportError(OUTIL)
REGLE = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(REGLE)

#: Un justfile de banc : deux épreuves, dont une qui dépend d'une autre
#: recette, et une recette que la porte ne lance pas.
JUSTFILE = """\
export N3_BANC := "1"

aide:
    echo aide

navigateur-porte: (etats-navigateur "--porte") (cadre-navigateur "--porte")

etats-navigateur *args: flux
    echo etats {{args}}

cadre-navigateur *args:
    #!/usr/bin/env bash
    echo cadre {{args}}

flux:
    echo flux

docs:
    echo docs
"""

#: Un fichier dans chaque coin que la règle distingue.
FICHIERS = (
    "front/src/App.tsx",
    "core/crates/worker/src/page/index.html",
    "consoles/consoles.json",
    "control/nel3ab_control/settings.py",
    "control/nel3ab_control/boite_noire/lecture.py",
    "control/tests/test_accueil.py",
    "spikes/m3-browser-drive/cadre.mjs",
    "spikes/switch-room/adapter.py",
    "docs/carnet-de-bord.md",
    "moteurs/rpcs3/lbp/services.py",
    "tools/abri.sh",
    "tools/epreuves-navigateur.py",
)


def lancer(depot: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    environnement = {k: v for k, v in os.environ.items() if k != "N3_EPREUVES"}
    environnement.update(env)
    return subprocess.run(  # noqa: S603 - l'outil du dépôt, arguments fixes
        [sys.executable, str(OUTIL), "--depot", str(depot), *args],
        capture_output=True,
        text=True,
        env=environnement,
        check=False,
    )


class Depot(unittest.TestCase):
    """Un dépôt git jetable : `main`, puis la branche `chantier` qui en part."""

    justfile = JUSTFILE

    def setUp(self) -> None:
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.depot = Path(dossier.name)
        self.git("init", "--quiet", "--initial-branch=main")
        self.git("config", "user.email", "banc@exemple")
        self.git("config", "user.name", "banc")
        self.git("config", "commit.gpgsign", "false")
        for chemin in FICHIERS:
            self.ecrire(chemin, f"{chemin}\n")
        self.ecrire("justfile", self.justfile)
        self.ecrire(".gitignore", "*.journal\n")
        self.commit("base")
        self.git("checkout", "--quiet", "-b", "chantier")

    def git(self, *args: str) -> str:
        return subprocess.run(  # noqa: S603 - git, arguments de l'essai
            ["git", "-C", str(self.depot), *args],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    def ecrire(self, chemin: str, texte: str) -> None:
        fichier = self.depot / chemin
        fichier.parent.mkdir(parents=True, exist_ok=True)
        fichier.write_text(texte, encoding="utf-8")

    def changer(self, chemin: str) -> None:
        self.ecrire(chemin, (self.depot / chemin).read_text(encoding="utf-8") + "changé\n")

    def commit(self, message: str = "travail") -> None:
        self.git("add", "--all")
        self.git("commit", "--quiet", "--allow-empty", "-m", message)

    def base(self) -> str:
        return self.git("merge-base", "HEAD", "main").strip()

    def saute(self, **env: str) -> str:
        r = lancer(self.depot, **env)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("SAUTÉES", r.stdout)
        return r.stdout

    def lance(self, **env: str) -> str:
        r = lancer(self.depot, **env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("lancées", r.stdout)
        return r.stdout


class Chemins(Depot):
    def test_un_commit_de_docs_saute_et_dit_comment_forcer(self) -> None:
        self.changer("docs/carnet-de-bord.md")
        self.commit()
        message = self.saute()
        self.assertIn(self.base()[:12], message)
        self.assertIn("1 fichier(s) changé(s)", message)
        self.assertIn("N3_EPREUVES=toutes just", message)

    def test_le_jumeau_un_commit_de_la_page_lance(self) -> None:
        self.changer("docs/carnet-de-bord.md")
        self.changer("front/src/App.tsx")
        self.commit()
        self.assertIn("front/src/App.tsx", self.lance())

    def test_les_coins_surs_sautent(self) -> None:
        surs = (
            "docs/carnet-de-bord.md",
            "moteurs/rpcs3/lbp/services.py",
            "control/nel3ab_control/boite_noire/lecture.py",
            "control/tests/test_accueil.py",
            "spikes/switch-room/adapter.py",
            "tools/abri.sh",
        )
        for chemin in surs:
            self.changer(chemin)
        self.commit()
        self.assertIn(f"{len(surs)} fichier(s) changé(s)", self.saute())

    def test_chaque_coin_lu_lance(self) -> None:
        for chemin in (
            "front/src/App.tsx",
            "core/crates/worker/src/page/index.html",
            "consoles/consoles.json",
            "control/nel3ab_control/settings.py",
            "spikes/m3-browser-drive/cadre.mjs",
            "tools/epreuves-navigateur.py",
        ):
            with self.subTest(chemin=chemin):
                self.git("reset", "--quiet", "--hard", "main")
                self.changer("docs/carnet-de-bord.md")
                self.changer(chemin)
                self.commit()
                self.assertIn(chemin, self.lance())

    def test_un_chemin_inconnu_lance(self) -> None:
        self.ecrire("nouveau-dossier/outil.py", "x\n")
        self.commit()
        self.assertIn("nouveau-dossier/outil.py", self.lance())

    def test_un_prefixe_sans_sa_barre_n_est_pas_sur(self) -> None:
        self.ecrire("docsx/note.md", "x\n")
        self.commit()
        self.assertIn("docsx/note.md", self.lance())

    def test_un_fichier_supprime_compte(self) -> None:
        self.git("rm", "--quiet", "front/src/App.tsx")
        self.commit()
        self.assertIn("front/src/App.tsx", self.lance())

    def test_le_jumeau_un_fichier_de_docs_supprime_saute(self) -> None:
        self.git("rm", "--quiet", "docs/carnet-de-bord.md")
        self.commit()
        self.saute()

    def test_un_renommage_compte_ses_deux_chemins(self) -> None:
        self.git("mv", "front/src/App.tsx", "docs/App.tsx")
        self.commit()
        self.assertIn("front/src/App.tsx", self.lance())

    def test_sans_changement_saute(self) -> None:
        self.assertIn("0 fichier(s) changé(s)", self.saute())


class ArbreDeTravail(Depot):
    def test_un_changement_non_commite_compte(self) -> None:
        self.changer("docs/carnet-de-bord.md")
        self.commit()
        self.changer("front/src/App.tsx")
        self.assertIn("front/src/App.tsx", self.lance())

    def test_un_changement_indexe_compte(self) -> None:
        self.changer("front/src/App.tsx")
        self.git("add", "front/src/App.tsx")
        self.assertIn("front/src/App.tsx", self.lance())

    def test_le_jumeau_un_changement_non_commite_de_docs_saute(self) -> None:
        self.changer("docs/carnet-de-bord.md")
        self.assertIn("1 fichier(s) changé(s)", self.saute())

    def test_un_fichier_non_suivi_compte(self) -> None:
        self.ecrire("front/src/nouveau.ts", "x\n")
        self.assertIn("front/src/nouveau.ts", self.lance())

    def test_le_jumeau_un_fichier_non_suivi_de_docs_saute(self) -> None:
        self.ecrire("docs/nouveau.md", "x\n")
        self.assertIn("1 fichier(s) changé(s)", self.saute())

    def test_un_fichier_ignore_ne_compte_pas(self) -> None:
        self.ecrire("front/src/sortie.journal", "x\n")
        self.saute()


class Justfile(Depot):
    def remplacer(self, avant: str, apres: str) -> None:
        texte = (self.depot / "justfile").read_text(encoding="utf-8")
        self.assertEqual(texte.count(avant), 1, avant)
        self.ecrire("justfile", texte.replace(avant, apres))
        self.commit()

    def test_une_recette_hors_epreuve_saute(self) -> None:
        self.remplacer("    echo docs\n", "    echo docs autrement\n")
        self.saute()

    def test_le_corps_d_une_epreuve_lance(self) -> None:
        self.remplacer("    echo cadre {{args}}\n", "    echo cadre autrement {{args}}\n")
        self.assertIn("la recette cadre-navigateur", self.lance())

    def test_une_dependance_d_epreuve_lance(self) -> None:
        self.remplacer("    echo flux\n", "    echo flux autrement\n")
        self.assertIn("la recette flux", self.lance())

    def test_la_liste_des_epreuves_lance(self) -> None:
        self.remplacer(' (cadre-navigateur "--porte")', "")
        self.assertIn("la recette navigateur-porte", self.lance())

    def test_l_argument_d_une_epreuve_lance(self) -> None:
        self.remplacer('(etats-navigateur "--porte")', '(etats-navigateur "--hors-porte")')
        self.assertIn("la recette navigateur-porte", self.lance())

    def test_un_commentaire_au_dessus_d_une_epreuve_saute(self) -> None:
        self.remplacer("cadre-navigateur *args:\n", "# Le cadre.\ncadre-navigateur *args:\n")
        self.saute()

    def test_une_variable_lance(self) -> None:
        self.remplacer('export N3_BANC := "1"', 'export N3_BANC := "2"')
        self.assertIn("assignments", self.lance())

    def test_un_justfile_illisible_lance(self) -> None:
        self.remplacer("    echo docs\n", "    echo docs\n\nrecette cassée (:\n")
        self.assertIn("ne sait pas dire", self.lance())

    def test_sans_recette_de_porte_lance(self) -> None:
        self.remplacer("navigateur-porte:", "autre-porte:")
        self.assertIn("pas de recette navigateur-porte", self.lance())

    def test_un_justfile_supprime_lance(self) -> None:
        self.git("rm", "--quiet", "justfile")
        self.commit()
        self.assertIn("le justfile ne se lit pas", self.lance())

    def test_le_justfile_et_un_fichier_lu_lancent_sans_lire_le_justfile(self) -> None:
        self.changer("front/src/App.tsx")
        self.remplacer("    echo docs\n", "    echo docs autrement\n")
        self.assertIn("front/src/App.tsx", self.lance())


class Forcer(Depot):
    def test_la_variable_force_un_saut(self) -> None:
        self.changer("docs/carnet-de-bord.md")
        self.commit()
        self.saute()
        self.assertIn("forcées par N3_EPREUVES=toutes", self.lance(N3_EPREUVES="toutes"))

    def test_une_valeur_inconnue_est_refusee(self) -> None:
        self.changer("docs/carnet-de-bord.md")
        self.commit()
        r = lancer(self.depot, N3_EPREUVES="tout")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("seule la valeur « toutes »", r.stderr)


class Indecis(Depot):
    def test_sans_main_lance(self) -> None:
        self.changer("docs/carnet-de-bord.md")
        self.commit()
        self.git("branch", "--quiet", "-m", "main", "ancienne")
        self.assertIn("ne sait pas dire", self.lance())


#: L'écoute du salon : les fichiers que l'assemblage ouvre et les modules qu'il
#: importe, dans le dépôt, hors du venv. `--aussi` ouvre un fichier de plus,
#: pour le jumeau.
ECOUTE = """
import json, os, sys
lus = set()
def ecoute(evenement, args):
    if evenement == "open" and isinstance(args[0], (str, bytes, os.PathLike)):
        lus.add(os.path.realpath(os.fsdecode(args[0])))
sys.addaudithook(ecoute)
from nel3ab_control.api.routes import accueil, importer, profil
json.dumps({"/": accueil.PAGE, "/importer": importer.PAGE, "/profil": profil.PAGE})
for chemin in sys.argv[1:]:
    open(chemin, encoding="utf-8").close()
modules = {
    os.path.realpath(m.__file__) for m in list(sys.modules.values()) if getattr(m, "__file__", None)
}
racine = os.path.realpath("..")
print(json.dumps(sorted(
    os.path.relpath(f, racine) for f in lus | modules
    if f.startswith(racine + os.sep) and os.sep + ".venv" + os.sep not in f
)))
"""


def lus_par_le_salon(*aussi: str) -> list[str]:
    sortie = subprocess.run(  # noqa: S603 - uv, arguments écrits ici
        ["uv", "run", "--quiet", "python", "-c", ECOUTE, *aussi],  # noqa: S607
        cwd=DEPOT / "control",
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(sortie.stdout)


class ListeSure(unittest.TestCase):
    """La liste sûre contre ce que les épreuves lisent vraiment."""

    def test_le_salon_assemble_ne_lit_rien_de_sur(self) -> None:
        lus = lus_par_le_salon()
        # Préconditions : l'écoute voit les pages, et un fichier hors de
        # `control/`, sans quoi elle ne prouverait rien.
        self.assertIn("control/nel3ab_control/api/routes/accueil.html", lus)
        self.assertIn("consoles/consoles.json", lus)
        self.assertEqual([f for f in lus if REGLE.est_sur(f)], [])

    def test_le_jumeau_un_fichier_sur_ouvert_par_le_salon_est_vu(self) -> None:
        lus = lus_par_le_salon("../docs/carnet-de-bord.md")
        self.assertEqual([f for f in lus if REGLE.est_sur(f)], ["docs/carnet-de-bord.md"])

    def test_aucun_chemin_ecrit_dans_la_page_ni_les_pilotes_n_est_sur(self) -> None:
        vus = chemins_ecrits(sources_lues())
        # Précondition : le balayage voit les chemins connus.
        self.assertIn("consoles/consoles.json", vus)
        self.assertIn("control/nel3ab_control/api/routes/polices", vus)
        self.assertEqual({c: d for c, d in vus.items() if REGLE.est_sur(c)}, {})

    def test_le_jumeau_un_chemin_sur_ecrit_dans_un_pilote_est_vu(self) -> None:
        with tempfile.TemporaryDirectory() as dossier:
            pilote = Path(dossier) / "spikes" / "m3-browser-drive" / "nouveau.mjs"
            pilote.parent.mkdir(parents=True)
            pilote.write_text(
                'readFileSync(new URL("../../docs/carnet-de-bord.md", import.meta.url));\n'
            )
            vus = chemins_ecrits([pilote], racine=Path(dossier))
        self.assertEqual({c for c in vus if REGLE.est_sur(c)}, {"docs/carnet-de-bord.md"})


#: Une chaîne qui commence par `../` : un chemin relatif écrit dans le code.
RELATIF = re.compile(r"""["'`(]((?:\.\./)+[\w.@-]+(?:/[\w.@-]+)*)""")


def sources_lues() -> list[Path]:
    """Ce que Vite sert de `front/` et ce que les pilotes de la porte exécutent."""
    front = [
        f
        for f in (DEPOT / "front").rglob("*")
        if f.suffix in {".ts", ".tsx", ".css", ".html", ".mjs"}
        and "node_modules" not in f.parts
        and ".test." not in f.name
    ]
    pilotes = [
        f
        for f in (DEPOT / "spikes" / "m3-browser-drive").glob("*")
        if f.suffix in {".mjs", ".ts", ".tsx"}
    ]
    return front + pilotes


def chemins_ecrits(fichiers: list[Path], racine: Path = DEPOT) -> dict[str, str]:
    """Chaque chemin relatif qui mène dans le dépôt, hors du dossier de haut
    niveau de son fichier, avec le fichier qui l'écrit. `resolve` ne suit que
    la syntaxe : un chemin vers un fichier absent compte quand même."""
    vus: dict[str, str] = {}
    for fichier in fichiers:
        haut = fichier.relative_to(racine).parts[0]
        for chaine in RELATIF.findall(fichier.read_text(encoding="utf-8", errors="replace")):
            cible = Path(os.path.normpath(fichier.parent / chaine))
            try:
                relatif = cible.relative_to(racine)
            except ValueError:
                continue
            if relatif.parts and relatif.parts[0] != haut:
                vus.setdefault(relatif.as_posix(), fichier.relative_to(racine).as_posix())
    return vus


class VraiJustfile(unittest.TestCase):
    """La recette que la règle lit existe, et la porte passe par la règle."""

    def setUp(self) -> None:
        sortie = subprocess.run(  # noqa: S603 - just, arguments écrits ici
            ["just", "--justfile", str(DEPOT / "justfile"), "--dump", "--dump-format", "json"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
        )
        self.recettes = json.loads(sortie.stdout)["recipes"]

    def test_chaque_epreuve_de_la_porte_recoit_porte(self) -> None:
        deps = self.recettes[REGLE.RECETTE]["dependencies"]
        self.assertGreater(len(deps), 0)
        self.assertEqual([d["arguments"] for d in deps if d["arguments"] != ["--porte"]], [])

    def test_local_passe_par_la_regle_avant_les_epreuves(self) -> None:
        local = self.recettes["local"]
        corps = json.dumps(local["body"])
        self.assertIn("tools/epreuves-navigateur.py", corps)
        self.assertIn(REGLE.RECETTE, corps)
        epreuves = REGLE.fermeture(self.recettes, REGLE.RECETTE)
        lancees = REGLE.fermeture(self.recettes, "local")
        self.assertEqual(
            epreuves & lancees, set(), "une épreuve Chrome est une dépendance de local"
        )


if __name__ == "__main__":
    if shutil.which("just") is None or shutil.which("uv") is None:
        sys.exit("test_epreuves_navigateur.py demande just et uv dans le PATH")
    unittest.main()
