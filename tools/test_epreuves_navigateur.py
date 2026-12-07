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

default: local

local: aide
    echo local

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
        self.avant_la_base()
        self.commit("base")
        self.git("checkout", "--quiet", "-b", "chantier")

    def avant_la_base(self) -> None:
        """Ce qu'un essai veut dans le commit de `main`."""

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

    def test_le_corps_de_local_lance(self) -> None:
        self.remplacer("    echo local\n", "    echo local autrement\n")
        self.assertIn("la recette local", self.lance())

    def test_la_recette_par_defaut_lance(self) -> None:
        self.remplacer("default: local\n", "default: aide\n")
        self.assertIn("la recette default", self.lance())

    def test_le_jumeau_une_dependance_de_local_hors_epreuve_saute(self) -> None:
        self.remplacer("    echo aide\n", "    echo aide autrement\n")
        self.saute()

    def test_un_unexport_lance(self) -> None:
        self.remplacer('export N3_BANC := "1"\n', 'export N3_BANC := "1"\nunexport HOME\n')
        self.assertIn("unexports", self.lance())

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


class SurMain(Depot):
    """Sur `main` même : la base est prise contre `origin/main`."""

    def setUp(self) -> None:
        super().setUp()
        self.git("checkout", "--quiet", "main")
        self.git("update-ref", "refs/remotes/origin/main", "main")

    def test_un_commit_de_la_page_sur_main_lance(self) -> None:
        self.changer("front/src/App.tsx")
        self.commit()
        self.assertIn("front/src/App.tsx", self.lance())

    def test_le_jumeau_un_commit_de_docs_sur_main_saute(self) -> None:
        self.changer("docs/carnet-de-bord.md")
        self.commit()
        message = self.saute()
        self.assertIn("1 fichier(s) changé(s)", message)
        self.assertIn("git merge-base HEAD origin/main", message)

    def test_sur_main_sans_origin_lance(self) -> None:
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        self.changer("docs/carnet-de-bord.md")
        self.commit()
        self.assertIn("ne sait pas dire", self.lance())


def corps_de_local() -> str:
    """Le corps de `local`, tel qu'il est écrit dans le vrai justfile."""
    lignes = (DEPOT / "justfile").read_text(encoding="utf-8").splitlines()
    debut = next(i for i, ligne in enumerate(lignes) if ligne.startswith("local:"))
    corps: list[str] = []
    for ligne in lignes[debut + 1 :]:
        if ligne and not ligne.startswith((" ", "\t")):
            break
        corps.append(ligne)
    while corps and not corps[-1].strip():
        corps.pop()
    return "\n".join(corps)


class Aiguillage(Depot):
    """Le corps de `local` du vrai justfile, lancé par le vrai `just` dans un
    dépôt jetable avec la vraie règle. `navigateur-porte` y laisse une trace :
    l'aiguillage doit la lancer sur une page changée, la sauter sur des docs,
    et arrêter la porte quand la règle échoue. Un essai qui lirait seulement
    le texte de `local` resterait vert sur un `case` qui saute toujours
    (relecture du 7 décembre 2026)."""

    TRACE = "epreuves-lancees.journal"

    def avant_la_base(self) -> None:
        corps = corps_de_local()
        self.assertIn("tools/epreuves-navigateur.py", corps)
        self.ecrire("justfile", f"local:\n{corps}\n\n{REGLE.RECETTE}:\n    touch {self.TRACE}\n")
        self.ecrire("tools/epreuves-navigateur.py", OUTIL.read_text(encoding="utf-8"))

    def local(self, **env: str) -> subprocess.CompletedProcess[str]:
        environnement = {k: v for k, v in os.environ.items() if k != "N3_EPREUVES"}
        environnement.update(env)
        return subprocess.run(  # noqa: S603 - just, arguments écrits ici
            ["just", "--justfile", str(self.depot / "justfile"), "local"],  # noqa: S607
            capture_output=True,
            text=True,
            env=environnement,
            check=False,
        )

    def test_une_page_changee_lance_les_epreuves(self) -> None:
        self.changer("front/src/App.tsx")
        self.commit()
        r = self.local()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((self.depot / self.TRACE).exists(), r.stdout + r.stderr)

    def test_le_jumeau_des_docs_les_saute_et_le_dit(self) -> None:
        self.changer("docs/carnet-de-bord.md")
        self.commit()
        r = self.local()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("ÉPREUVES CHROME SAUTÉES", r.stdout)
        self.assertFalse((self.depot / self.TRACE).exists())

    def test_une_regle_qui_echoue_arrete_la_porte(self) -> None:
        self.changer("front/src/App.tsx")
        self.commit()
        r = self.local(N3_EPREUVES="tout")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("la porte s'arrête", r.stderr)
        self.assertFalse((self.depot / self.TRACE).exists())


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
        self.assertEqual({c: d for c, d in vus.items() if sur_ou_dossier_sur(c)}, {})

    def test_le_jumeau_un_chemin_sur_ecrit_dans_un_pilote_est_vu(self) -> None:
        with tempfile.TemporaryDirectory() as dossier:
            pilote = Path(dossier) / "spikes" / "m3-browser-drive" / "nouveau.mjs"
            pilote.parent.mkdir(parents=True)
            pilote.write_text(
                'readFileSync(new URL("../../docs/carnet-de-bord.md", import.meta.url));\n'
            )
            vus = chemins_ecrits([pilote], racine=Path(dossier))
        self.assertEqual({c for c in vus if sur_ou_dossier_sur(c)}, {"docs/carnet-de-bord.md"})

    def test_le_jumeau_un_dossier_sur_ecrit_sans_sa_barre_est_vu(self) -> None:
        with tempfile.TemporaryDirectory() as dossier:
            pilote = Path(dossier) / "spikes" / "m3-browser-drive" / "nouveau.mjs"
            pilote.parent.mkdir(parents=True)
            pilote.write_text('readdirSync(new URL("../../docs", import.meta.url));\n')
            vus = chemins_ecrits([pilote], racine=Path(dossier))
        self.assertEqual({c for c in vus if sur_ou_dossier_sur(c)}, {"docs"})


def sur_ou_dossier_sur(chemin: str) -> bool:
    """`est_sur`, ou un dossier sûr écrit sans sa barre (`"../../docs"`)."""
    return REGLE.est_sur(chemin) or REGLE.est_sur(chemin.rstrip("/") + "/")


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


PILOTES = DEPOT / "spikes" / "m3-browser-drive"

#: Les sept recettes que la porte lance, chacune avec `--porte`, et le pilote
#: que chacune lance.
EPREUVES_DE_LA_PORTE = {
    "focus-navigateur": "focus.mjs",
    "etats-navigateur": "etats.mjs",
    "parcours-navigateur": "parcours.mjs",
    "salle-telephone": "salle-telephone.mjs",
    "reglage-navigateur": "reglage.mjs",
    "salon-navigateur": "salon.mjs",
    "cadre-navigateur": "cadre.mjs",
}

#: Ce que le propriétaire a demandé de garder dans la porte le 7 décembre
#: 2026 : la page construite sous la politique du worker (étape 19), et « Aïn
#: ne passe jamais sur l'image ».
GARDEES = {"salle-telephone.mjs": ("theme",), "cadre.mjs": ("mascotte-hors-image",)}

ENTREE = re.compile(r"""^\s*(?:"([^"]+)"|([\w-]+)):\s*"?(\w+)"?,?\s*(?://.*)?$""")


def table(texte: str, ouverture: str) -> dict[str, str]:
    """Les entrées `nom: "sorte"` (ou `nom: true`) du bloc qui suit `ouverture`."""
    lignes = texte.splitlines()
    debut = next(i for i, ligne in enumerate(lignes) if ligne.strip().startswith(ouverture))
    entrees: dict[str, str] = {}
    for ligne in lignes[debut + 1 :]:
        if ligne.strip().startswith("}"):
            break
        if (m := ENTREE.match(ligne)) is not None:
            entrees[m.group(1) or m.group(2)] = m.group(3)
    return entrees


def sortes_lancees() -> set[str]:
    texte = (PILOTES / "porte.mjs").read_text(encoding="utf-8")
    return {s for s, lance in table(texte, "export const SORTES").items() if lance == "true"}


class CeQueLaPorteGarde(unittest.TestCase):
    """Les étapes que le propriétaire a gardées sont dans la porte."""

    def test_les_sortes_lancees_se_lisent(self) -> None:
        # Préconditions : la lecture voit les deux valeurs.
        self.assertEqual(sortes_lancees(), {"bureau", "partout"})

    def test_les_etapes_gardees_sont_dans_la_porte(self) -> None:
        lancees = sortes_lancees()
        for pilote, etapes in GARDEES.items():
            sortes = table((PILOTES / pilote).read_text(encoding="utf-8"), "const SORTES")
            # Précondition : la table entière se lit, et elle a des étapes
            # hors de la porte, sans quoi l'essai ne distinguerait rien.
            self.assertGreater(len(sortes), 10, pilote)
            self.assertTrue(any(s not in lancees for s in sortes.values()), pilote)
            for etape in etapes:
                with self.subTest(pilote=pilote, etape=etape):
                    self.assertIn(sortes.get(etape), lancees)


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
        self.assertEqual(sorted(d["recipe"] for d in deps), sorted(EPREUVES_DE_LA_PORTE))
        self.assertEqual([d["arguments"] for d in deps if d["arguments"] != ["--porte"]], [])
        for recette, pilote in EPREUVES_DE_LA_PORTE.items():
            with self.subTest(recette=recette):
                self.assertIn(f"node {pilote} ", json.dumps(self.recettes[recette]["body"]))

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
