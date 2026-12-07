"""Le lanceur des essais C# de notre Refresh (ADR D84), sans Docker ni SDK: ses mutants contre les
vrais fichiers de la retouche et des essais, les commandes Docker, la lecture du rapport TRX, le
verdict de chaque mutant, les passages orphelins, et un passage entier contre un faux Docker qui
rend le fichier muté même interrompu.

Ce que ces essais ne prouvent pas: que les essais C# passent, ni que chaque mutant les rougit.
C'est `just refresh-essais` lui-même, dans le conteneur du SDK.
"""

import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from moteurs.rpcs3.lbp import preparer
from moteurs.rpcs3.lbp.refresh import construire, essais
from moteurs.rpcs3.lbp.refresh.test_construire import attendu, tarball


def apres_correctif(correctif: Path) -> dict[str, str]:
    """Pour chaque fichier, le texte que les morceaux de la retouche laissent (lignes de contexte
    et ajoutées), morceau après morceau: assez pour y chercher le texte d'un mutant."""
    textes: dict[str, list[str]] = {}
    fichier = None
    for ligne in correctif.read_text(encoding="utf-8").splitlines(keepends=True):
        if ligne.startswith("+++ b/"):
            fichier = ligne[len("+++ b/") :].strip()
            textes[fichier] = []
        elif ligne.startswith("@@") and fichier is not None:
            textes[fichier].append("\0")
        elif fichier is not None and ligne[:1] in (" ", "+"):
            textes[fichier].append(ligne[1:])
    return {nom: "".join(lignes) for nom, lignes in textes.items()}


TRX = """<?xml version="1.0" encoding="utf-8"?>
<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010">
  <Results>
    {lignes}
  </Results>
</TestRun>
"""


def trx(**issues: str) -> str:
    return TRX.format(
        lignes="\n".join(
            f'<UnitTestResult testName="{nom}" outcome="{issue}" />'
            for nom, issue in issues.items()
        )
    )


class Mutants(unittest.TestCase):
    def test_chaque_mutant_change_une_ligne_que_la_retouche_pose_une_fois(self):
        textes = apres_correctif(construire.CORRECTIF)
        self.assertEqual(len({m.ident for m in essais.MUTANTS}), len(essais.MUTANTS))
        for mutant in essais.MUTANTS:
            with self.subTest(mutant=mutant.ident):
                self.assertIn(mutant.fichier, textes)
                for avant, apres in mutant.remplacements:
                    self.assertNotEqual(avant, apres)
                    self.assertEqual(textes[mutant.fichier].count(avant), 1, avant)

    def test_les_essais_nommes_sont_ceux_du_fichier_des_essais(self):
        texte = essais.ESSAIS.read_text(encoding="utf-8")
        nel3ab = set()
        for bloc in re.split(r"^diff --git ", texte, flags=re.M):
            if "+++ b/RefreshTests.GameServer/Tests/Nel3ab/" in bloc:
                nel3ab |= set(re.findall(r"^\+    \[Test\]\n\+    public void (\w+)\(", bloc, re.M))
        self.assertEqual(nel3ab, set(essais.ESSAIS_NEL3AB))
        self.assertEqual(len(essais.ESSAIS_NEL3AB), len(set(essais.ESSAIS_NEL3AB)))
        for mutant in essais.MUTANTS:
            with self.subTest(mutant=mutant.ident):
                self.assertTrue(mutant.attendus)
                self.assertLessEqual(set(mutant.attendus), set(essais.ESSAIS_NEL3AB))

    def test_les_vecteurs_que_l_essai_c_lit_sont_montes(self):
        self.assertTrue(essais.VECTEURS.is_file())
        argv = essais.argv_essais("p", "n", Path("/s"), Path("/n"), Path("/l"), None)
        self.assertIn(f"--volume={essais.VECTEURS}:/vecteurs/vecteurs-chiffres.json:ro", argv)
        self.assertIn("--env=NEL3AB_VECTEURS_CHIFFRES=/vecteurs/vecteurs-chiffres.json", argv)
        self.assertIn('VectorsVariable = "NEL3AB_VECTEURS_CHIFFRES"', essais.ESSAIS.read_text())

    def test_le_texte_d_accueil_que_l_essai_c_lit_est_monte(self):
        """ADR D84: les essais du texte d'accueil lisent le `LicenseText` de `preparer.py` dans le
        fichier que nomme `NEL3AB_LICENCE`, monté en lecture seule."""
        argv = essais.argv_essais("p", "n", Path("/s"), Path("/n"), Path("/d/licence.txt"), None)
        self.assertIn("--volume=/d/licence.txt:/licence/licence.txt:ro", argv)
        self.assertIn("--env=NEL3AB_LICENCE=/licence/licence.txt", argv)
        self.assertIn('LicenseVariable = "NEL3AB_LICENCE"', essais.ESSAIS.read_text())


class Commandes(unittest.TestCase):
    def test_chaque_conteneur_sans_droits_etiquete_et_par_empreinte(self):
        source, nuget = Path("/s"), Path("/n")
        tous = {
            "restauration": essais.argv_restauration("p", source, nuget),
            "postgres": essais.argv_postgres("p", Path("/pg")),
            "essais": essais.argv_essais(
                "p", "suite", source, nuget, Path("/l"), essais.FILTRE_NEL3AB
            ),
        }
        for nom, argv in tous.items():
            with self.subTest(conteneur=nom):
                for voulu in (
                    "--pull=never",
                    "--cap-drop=ALL",
                    "--security-opt=no-new-privileges",
                    f"--label={essais.ETIQUETTE}=p",
                ):
                    self.assertIn(voulu, argv)
                self.assertTrue(any(re.fullmatch(r"--user=\d+:\d+", a) for a in argv))
                self.assertTrue(any(a.startswith("--memory=") for a in argv))
                self.assertTrue(any(a.startswith("--pids-limit=") for a in argv))
                images = [a for a in argv if "@sha256:" in a]
                self.assertEqual(len(images), 1)
                self.assertRegex(images[0], r"@sha256:[0-9a-f]{64}$")
        # Le réseau: la restauration seule a celui par défaut.
        reseaux = {n: [a for a in argv if a.startswith("--network")] for n, argv in tous.items()}
        self.assertEqual(
            reseaux,
            {
                "restauration": [],
                "postgres": ["--network=none"],
                "essais": [f"--network=container:{essais.PREFIXE}-pg-p"],
            },
        )
        self.assertIn(f"--volume={nuget}:/nuget:ro", tous["essais"])
        self.assertIn(f"--volume={nuget}:/nuget", tous["restauration"])
        self.assertIn("-p:NuGetAudit=false", tous["restauration"])
        self.assertIn(f"--filter={essais.FILTRE_NEL3AB}", tous["essais"])
        self.assertNotIn(
            f"--filter={essais.FILTRE_NEL3AB}",
            essais.argv_essais("p", "s", source, nuget, Path("/l"), None),
        )
        self.assertEqual(essais.POSTGRES, "postgres@sha256:" + essais.POSTGRES.rpartition(":")[2])


class Rapport(unittest.TestCase):
    def test_le_rapport_trx_par_issue(self):
        lu = essais.lire_trx(trx(A="Passed", B="Failed", C="NotExecuted", D="Passed"))
        self.assertEqual(lu.passes, {"A", "D"})
        self.assertEqual(lu.nombres, {"Passed": 2, "Failed": 1, "NotExecuted": 1})
        # Un essai paramétré: deux résultats sous un même nom.
        double = TRX.format(lignes='<UnitTestResult testName="P" outcome="Passed" />' * 2)
        self.assertEqual(essais.lire_trx(double).nombres["Passed"], 2)
        self.assertEqual(essais.verdict_suite(1, essais.lire_trx(double))["passes"], 2)
        self.assertEqual(lu.echoues, {"B"})
        self.assertEqual(lu.sautes, {"C"})
        with self.assertRaises(essais.RefusError):
            essais.lire_trx(trx(A="Inconclusive"))

    def test_un_mutant_est_tue_par_ses_essais_pas_par_la_compilation(self):
        mutant = essais.MUTANTS[0]
        (attendu,) = mutant.attendus
        rouge = essais.lire_trx(trx(**{attendu: "Failed", "Autre": "Passed"}))
        autre = essais.lire_trx(trx(**{attendu: "Passed", "Autre": "Failed"}))
        vert = essais.lire_trx(trx(**{attendu: "Passed"}))
        cas = {
            "rouge sur son essai": (1, rouge, "", True),
            "rouge sur un autre essai": (1, autre, "", False),
            "vert": (0, vert, "", False),
            "erreur de compilation": (1, rouge, "x.cs(1,1): error CS1002: ; expected", False),
            "aucun rapport": (1, None, "", False),
        }
        for nom, (code, resultats, journal, tue) in cas.items():
            with self.subTest(cas=nom):
                self.assertEqual(
                    essais.verdict_mutant(mutant, code, resultats, journal)["tue"], tue
                )

    def test_la_suite_est_verte_avec_chaque_essai_nel3ab_passe(self):
        tous = dict.fromkeys(essais.ESSAIS_NEL3AB, "Passed")
        self.assertTrue(essais.verdict_suite(0, essais.lire_trx(trx(**tous)))["vert"])
        manque = dict(tous)
        del manque[essais.ESSAIS_NEL3AB[0]]
        verdict = essais.verdict_suite(0, essais.lire_trx(trx(**manque)))
        self.assertFalse(verdict["vert"])
        self.assertEqual(verdict["nel3ab_non_passes"], [essais.ESSAIS_NEL3AB[0]])
        rouge = {**tous, "Amont": "Failed"}
        self.assertFalse(essais.verdict_suite(1, essais.lire_trx(trx(**rouge)))["vert"])
        self.assertFalse(essais.verdict_suite(0, None)["vert"])


class Orphelins(unittest.TestCase):
    def setUp(self):
        self.proc = Path(tempfile.mkdtemp(prefix="refresh-essais-proc-"))
        self.addCleanup(shutil.rmtree, self.proc, True)

    def processus(self, pid: int, depart: int) -> None:
        (self.proc / str(pid)).mkdir()
        champs = ["S"] + ["0"] * 18 + [str(depart)] + ["0"] * 5
        (self.proc / str(pid) / "stat").write_text(f"{pid} (python3 (x)) {' '.join(champs)}\n")

    def test_un_passage_vit_tant_que_son_processus_est_le_meme(self):
        self.processus(41, 900)
        self.assertEqual(essais.depart_du_processus(41, self.proc), 900)
        self.assertTrue(essais.passage_vivant("41-900-abcdef", self.proc))
        # Le même pid repris par un autre processus, ou disparu.
        self.assertFalse(essais.passage_vivant("41-899-abcdef", self.proc))
        self.assertFalse(essais.passage_vivant("42-900-abcdef", self.proc))
        # Une étiquette qu'on ne sait pas lire n'est pas retirée.
        self.assertTrue(essais.passage_vivant("autre", self.proc))


class FauxDocker:
    """Docker et `dotnet test` joués: chaque `dotnet test` écrit son rapport TRX dans la source,
    rouge sur l'essai nommé quand le texte d'un mutant est dans le fichier surveillé.

    Il tient ses conteneurs comme Docker: un `docker run` en crée un, nommé et étiqueté par ses
    arguments, que `--rm` retire quand la commande se termine (pas quand elle est interrompue);
    `docker ps` les rend, filtrés par l'étiquette comme le vrai; `docker rm --force` les retire
    par nom ou par identifiant. `autres` sont ceux d'autres passages, déjà là. Il garde le texte
    que chaque `dotnet test` trouve dans le fichier monté pour `NEL3AB_LICENCE`."""

    def __init__(self, interrompre_sur: str | None = None, autres: dict[str, str] | None = None):
        self.appels: list[list[str]] = []
        self.interrompre_sur = interrompre_sur
        self.retires: list[list[str]] = []
        #: Nom: (identifiant, valeur de l'étiquette du passage), ceux qui existent encore.
        self.conteneurs: dict[str, tuple[str, str]] = {}
        #: Nom: identifiant, chaque conteneur créé.
        self.crees: dict[str, str] = {}
        #: Le texte d'accueil lu par chaque `dotnet test`, dans l'ordre.
        self.licences: list[str] = []
        for nom, valeur in (autres or {}).items():
            self.creer(nom, valeur)

    def creer(self, nom: str, valeur: str) -> None:
        self.crees[nom] = f"{len(self.crees):012x}"
        self.conteneurs[nom] = (self.crees[nom], valeur)

    def ps(self, argv: list[str]) -> subprocess.CompletedProcess:
        filtre = next(a for a in argv if a.startswith("--filter=label="))
        cle, egal, voulu = filtre.removeprefix("--filter=label=").partition("=")
        if cle != essais.ETIQUETTE:
            raise AssertionError(f"filtre inattendu: {filtre}")
        choisis = {
            nom: (ident, valeur)
            for nom, (ident, valeur) in self.conteneurs.items()
            if not egal or valeur == voulu
        }
        if "--quiet" in argv:
            sortie = "".join(f"{ident}\n" for ident, _ in choisis.values())
        else:
            format_ = argv[argv.index("--format") + 1]
            if format_ != f'{{{{.Names}}}} {{{{.Label "{essais.ETIQUETTE}"}}}}':
                raise AssertionError(f"format inattendu: {format_}")
            sortie = "".join(f"{nom} {valeur}\n" for nom, (_, valeur) in choisis.items())
        return subprocess.CompletedProcess(argv, 0, sortie, "")

    def __call__(self, argv, **options):
        self.appels.append(argv)
        if argv[0] == "patch":
            return subprocess.run(argv, check=False, **options)  # noqa: S603 -- le vrai patch
        if argv[:2] == ["docker", "ps"]:
            return self.ps(argv)
        if argv[:3] == ["docker", "rm", "--force"]:
            self.retires.append(argv[3:])
            for cible in argv[3:]:
                nom = next(n for n, (ident, _) in self.conteneurs.items() if cible in (n, ident))
                del self.conteneurs[nom]
            return subprocess.CompletedProcess(argv, 0)
        if argv[:2] == ["docker", "exec"]:
            return subprocess.CompletedProcess(argv, 0)
        if argv[:2] != ["docker", "run"]:
            raise AssertionError(f"appel inattendu: {argv}")
        nom = next(a for a in argv if a.startswith("--name=")).removeprefix("--name=")
        etiquette = next(a for a in argv if a.startswith(f"--label={essais.ETIQUETTE}="))
        self.creer(nom, etiquette.partition(f"{essais.ETIQUETTE}=")[2])
        fini = subprocess.CompletedProcess(argv, 0)
        if "test" in argv:
            source = Path(next(a for a in argv if a.endswith(":/build"))[len("--volume=") : -7])
            montage = next(a for a in argv if a.endswith(":/licence/licence.txt:ro"))
            licence = Path(montage[len("--volume=") : -len(":/licence/licence.txt:ro")])
            self.licences.append(licence.read_text(encoding="utf-8"))
            rapport = next(a for a in argv if a.startswith("--logger=trx"))
            rapport = rapport.rpartition("/build/")[2]
            mute = "MUTE" in (source / "a.txt").read_text()
            if self.interrompre_sur and self.interrompre_sur in rapport:
                raise KeyboardInterrupt
            issues = dict.fromkeys(essais.ESSAIS_NEL3AB, "Passed")
            if mute:
                issues[essais.ESSAIS_NEL3AB[0]] = "Failed"
            (source / rapport).write_text(trx(**issues))
            fini = subprocess.CompletedProcess(argv, 1 if mute else 0)
        if "--rm" in argv:
            del self.conteneurs[nom]
        return fini


class Passage(unittest.TestCase):
    def setUp(self):
        self.dossier = Path(tempfile.mkdtemp(prefix="refresh-essais-"))
        self.addCleanup(shutil.rmtree, self.dossier, True)
        self.archive = tarball(self.dossier / "r.tar.gz", {"a.txt": b"un\ndeux\n"})
        self.correctif = self.dossier / "0001.patch"
        self.correctif.write_text("--- a/a.txt\n+++ b/a.txt\n@@ -1,2 +1,2 @@\n un\n-deux\n+DEUX\n")
        self.essais = self.dossier / "0002.patch"
        self.essais.write_text("--- a/a.txt\n+++ b/a.txt\n@@ -1,2 +1,2 @@\n un\n-DEUX\n+DEUX\n")
        self.mutant = essais.Mutant(
            "M1", "essai", "a.txt", (("DEUX", "MUTE"),), (essais.ESSAIS_NEL3AB[0],)
        )

    def lancer(self, faux: FauxDocker) -> tuple[int, str]:
        sortie = io.StringIO()
        voulu = attendu(self.archive, {"a.txt": b"un\ndeux\n"})
        with (
            mock.patch.object(construire, "ATTENDU", voulu),
            mock.patch.object(construire, "ARCHIVE_SHA256", voulu.archive_sha256),
            mock.patch.object(construire, "CORRECTIF", self.correctif),
            mock.patch.object(essais, "ESSAIS", self.essais),
            mock.patch.object(essais, "MUTANTS", (self.mutant,)),
            redirect_stdout(sortie),
            redirect_stderr(io.StringIO()),
        ):
            code = essais.principal(
                ["--archive", str(self.archive), "--cache", str(self.dossier / "cache")], faux
            )
        return code, sortie.getvalue()

    def rapport(self) -> dict:
        (chemin,) = (self.dossier / "cache" / "passages").glob("*/rapport.json")
        return json.loads(chemin.read_text())

    def test_un_passage_vert_tue_son_mutant_et_retire_ses_conteneurs(self):
        faux = FauxDocker()
        code, _ = self.lancer(faux)
        self.assertEqual(code, 0)
        rapport = self.rapport()
        self.assertTrue(rapport["suite"]["vert"])
        self.assertTrue(rapport["nel3ab"]["vert"])
        self.assertEqual([m["tue"] for m in rapport["mutants"]], [True])
        noms = [
            next(a for a in argv if a.startswith("--name="))
            for argv in faux.appels
            if argv[:2] == ["docker", "run"]
        ]
        self.assertEqual(
            [n.split("=")[1].split("-")[3] for n in noms],
            ["restauration", "pg", "essais", "essais", "essais"],
        )
        self.assertEqual(faux.conteneurs, {})
        # Chaque `dotnet test` (la suite, les essais nel3ab, le mutant) lit le texte de la
        # préparation.
        self.assertEqual(faux.licences, [preparer.LICENCE] * 3)
        # La source est retirée à la fin; les journaux et le rapport restent.
        (dossier,) = (self.dossier / "cache" / "passages").iterdir()
        self.assertFalse((dossier / "source").exists())
        self.assertTrue((dossier / "essais-mutant-M1.log").exists())

    def autres_passages(self) -> tuple[str, str]:
        """Le PostgreSQL de deux autres passages, laissés par un SIGKILL ou encore en cours: l'un
        vivant (ce processus même, comme un passage d'un second worktree), l'autre mort (le même
        pid avec un autre départ: un pid repris)."""
        pid = os.getpid()
        depart = essais.depart_du_processus(pid)
        self.assertIsNotNone(depart)
        vivant = essais.nom_du_passage(pid, depart, "aaaaaa")
        mort = essais.nom_du_passage(pid, depart + 1, "bbbbbb")
        self.assertTrue(essais.passage_vivant(vivant))
        self.assertFalse(essais.passage_vivant(mort))
        return f"{essais.PREFIXE}-pg-{vivant}", f"{essais.PREFIXE}-pg-{mort}"

    def test_le_menage_retire_un_passage_mort_garde_un_vivant_et_retire_le_sien(self):
        vivant, mort = self.autres_passages()
        faux = FauxDocker(
            autres={vivant: vivant.rpartition("-pg-")[2], mort: mort.rpartition("-pg-")[2]}
        )
        code, _ = self.lancer(faux)
        self.assertEqual(code, 0)
        (passage,) = [
            n
            for n in faux.crees
            if n.startswith(f"{essais.PREFIXE}-pg-") and n not in (vivant, mort)
        ]
        # Le mort au départ, par son nom; le PostgreSQL du passage (`--detach`) à la fin, par son
        # identifiant; les autres conteneurs du passage (`--rm`) sont partis d'eux-mêmes.
        self.assertEqual(faux.retires, [[mort], [faux.crees[passage]]])
        self.assertEqual(self.rapport()["orphelins_retires"], [mort])
        self.assertEqual(set(faux.conteneurs), {vivant})

    def test_un_mutant_vivant_rend_le_passage_rouge(self):
        self.mutant = self.mutant._replace(attendus=(essais.ESSAIS_NEL3AB[1],))
        code, _ = self.lancer(FauxDocker())
        self.assertEqual(code, essais.ROUGE)
        self.assertEqual(
            self.rapport()["mutants"][0]["attendus_non_vus"], [essais.ESSAIS_NEL3AB[1]]
        )

    def test_interrompu_pendant_un_mutant_le_fichier_est_rendu_et_les_conteneurs_retires(self):
        vus = []
        vivant, _ = self.autres_passages()
        faux = FauxDocker("mutant-M1", {vivant: vivant.rpartition("-pg-")[2]})
        original = essais.Passage.retirer

        def retirer(passage):
            vus.append((passage.source / "a.txt").read_text() if passage.source.exists() else None)
            original(passage)

        with mock.patch.object(essais.Passage, "retirer", retirer):
            code, _ = self.lancer(faux)
        self.assertEqual(code, essais.ECHEC)
        # Le fichier rendu avant le retrait des conteneurs, puis la source retirée.
        self.assertEqual(vus, ["un\nDEUX\n"])
        # Le PostgreSQL et le conteneur d'essai interrompu (son `--rm` n'a pas joué), seuls, et
        # tous deux; celui d'un autre passage vivant reste.
        self.assertEqual(set(faux.conteneurs), {vivant})
        interrompu = next(n for n in faux.crees if "-essais-mutant-M1-" in n)
        pg = next(n for n in faux.crees if n.startswith(f"{essais.PREFIXE}-pg-") and n != vivant)
        self.assertEqual(sorted(faux.retires[-1]), sorted([faux.crees[pg], faux.crees[interrompu]]))

    def test_une_archive_d_une_autre_revision_refuse_avant_tout_conteneur(self):
        self.archive.write_bytes(b"autre")
        faux = FauxDocker()
        sortie = io.StringIO()
        with redirect_stdout(sortie), redirect_stderr(io.StringIO()):
            code = essais.principal(
                ["--archive", str(self.archive), "--cache", str(self.dossier / "cache")], faux
            )
        self.assertEqual(code, essais.REFUS)
        self.assertFalse([a for a in faux.appels if a[:2] == ["docker", "run"]])


if __name__ == "__main__":
    unittest.main()
