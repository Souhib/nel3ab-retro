"""La recette de notre Refresh (ADR D84), sans Docker ni SDK: la source vérifiée, son identité
git, la retouche par le vrai `patch`, les commandes de construction, la lecture d'une image
sauvegardée, le manifeste; et l'accord entre le manifeste, la retouche, le Dockerfile et ce que
`services.py` exige de l'image.

Ce que ces essais ne prouvent pas: que le SDK compile, que l'amont recompilé égale l'image
officielle, ni que l'image démarre. C'est le labo du 7 décembre 2026 (ADR D84, « Preuves »).
"""

import hashlib
import io
import json
import re
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from moteurs.rpcs3.lbp import services
from moteurs.rpcs3.lbp.refresh import construire

REVISION = "0123456789abcdef0123456789abcdef01234567"
SOURCE = {"a.txt": b"un\ndeux\ntrois\n", "b/c.cs": b"class C {}\n"}


def tarball(chemin: Path, fichiers: dict[str, bytes], racine: str = f"Refresh-{REVISION}") -> Path:
    with tarfile.open(chemin, "w:gz") as tar:
        for nom, contenu in fichiers.items():
            info = tarfile.TarInfo(f"{racine}/{nom}")
            info.size = len(contenu)
            tar.addfile(info, io.BytesIO(contenu))
    return chemin


def liste(fichiers: dict[str, bytes]) -> str:
    """La liste attendue, calculée ici sans le code de la recette."""
    lignes = sorted((nom, hashlib.sha256(c).hexdigest()) for nom, c in fichiers.items())
    return hashlib.sha256("".join(f"{h}  {n}\n" for n, h in lignes).encode()).hexdigest()


def attendu(archive: Path, fichiers: dict[str, bytes] = SOURCE) -> construire.Attendu:
    return construire.Attendu(
        hashlib.sha256(archive.read_bytes()).hexdigest(), REVISION, len(fichiers), liste(fichiers)
    )


class Essai(unittest.TestCase):
    def setUp(self):
        self.dossier = Path(tempfile.mkdtemp(prefix="refresh-recette-"))
        self.addCleanup(shutil.rmtree, self.dossier, True)

    def neuf(self, nom: str) -> Path:
        chemin = self.dossier / nom
        chemin.mkdir()
        return chemin


class Source(Essai):
    def test_la_source_verifiee_est_extraite_sans_son_dossier_racine(self):
        archive = tarball(self.dossier / "r.tar.gz", SOURCE)
        source = construire.extraire(archive, self.neuf("t"), attendu(archive))
        self.assertEqual(source, self.dossier / "t" / "source")
        self.assertEqual((source / "b/c.cs").read_bytes(), SOURCE["b/c.cs"])
        self.assertEqual(sorted(p.name for p in (self.dossier / "t").iterdir()), ["source"])

    def test_jumeaux_une_autre_archive_ou_une_autre_source_est_refusee(self):
        archive = tarball(self.dossier / "r.tar.gz", SOURCE)
        bon = attendu(archive)
        cas = {
            "empreinte de l'archive": (archive, bon._replace(archive_sha256="0" * 64)),
            "un fichier en plus": (
                tarball(self.dossier / "plus.tar.gz", {**SOURCE, "d.txt": b"x"}),
                None,
            ),
            "un fichier changé": (
                tarball(self.dossier / "change.tar.gz", {**SOURCE, "a.txt": b"autre\n"}),
                None,
            ),
            "une autre révision": (
                tarball(self.dossier / "autre.tar.gz", SOURCE, "Refresh-" + "f" * 40),
                None,
            ),
        }
        for nom, (fichier, voulu) in cas.items():
            with self.subTest(cas=nom):
                if voulu is None:
                    voulu = bon._replace(archive_sha256=attendu(fichier).archive_sha256)
                with self.assertRaises(construire.RefusError):
                    construire.extraire(fichier, self.neuf(nom.replace(" ", "-")), voulu)

    def test_un_chemin_qui_sort_du_dossier_est_refuse(self):
        archive = self.dossier / "evasion.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            info = tarfile.TarInfo("../dehors.txt")
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))
        with self.assertRaisesRegex(construire.RefusError, "extraction refusée"):
            construire.extraire(archive, self.neuf("t"), attendu(archive))
        self.assertFalse((self.dossier / "dehors.txt").exists())

    def test_l_identite_git_est_celle_que_sourcelink_lit(self):
        source = self.neuf("s")
        construire.poser_identite_git(source, REVISION)
        self.assertEqual((source / ".git/HEAD").read_text(), f"{REVISION}\n")
        self.assertIn(
            f'[remote "origin"]\n\turl = {construire.DEPOT_AMONT}\n',
            (source / ".git/config").read_text(),
        )
        for dossier in ("objects", "refs/heads", "refs/tags"):
            self.assertTrue((source / ".git" / dossier).is_dir())


class Retouche(Essai):
    def preparer_source(self) -> Path:
        source = self.neuf("s")
        for nom, contenu in SOURCE.items():
            (source / nom).parent.mkdir(parents=True, exist_ok=True)
            (source / nom).write_bytes(contenu)
        return source

    def correctif(self, avant: str, apres: str) -> Path:
        chemin = self.dossier / "c.patch"
        chemin.write_text(
            f"--- a/a.txt\n+++ b/a.txt\n@@ -1,3 +1,3 @@\n un\n-{avant}\n+{apres}\n trois\n"
        )
        return chemin

    def test_la_retouche_s_applique_par_le_vrai_patch(self):
        source = self.preparer_source()
        construire.appliquer_correctif(source, self.correctif("deux", "DEUX"))
        self.assertEqual((source / "a.txt").read_text(), "un\nDEUX\ntrois\n")
        self.assertEqual(sorted(p.name for p in source.iterdir()), ["a.txt", "b"])

    def test_jumeaux_une_retouche_qui_ne_tombe_pas_juste_est_refusee(self):
        decale = self.dossier / "decale.patch"
        decale.write_text("--- a/a.txt\n+++ b/a.txt\n@@ -1,3 +1,3 @@\n UN\n-deux\n+DEUX\n trois\n")
        for nom, correctif in (
            ("une autre ligne", self.correctif("quatre", "QUATRE")),
            ("un contexte qui a changé", decale),
            ("déjà appliquée", None),
        ):
            with self.subTest(cas=nom):
                source = self.preparer_source()
                if correctif is None:
                    correctif = self.correctif("deux", "DEUX")
                    construire.appliquer_correctif(source, correctif)
                with self.assertRaises(construire.RefusError):
                    construire.appliquer_correctif(source, correctif)
                shutil.rmtree(source)

    def test_la_vraie_retouche_s_applique_a_ses_fichiers(self):
        """Le fichier de la retouche ne touche que les trois projets que l'image reçoit."""
        texte = construire.CORRECTIF.read_text(encoding="utf-8")
        projets = {m.split("/")[0] for m in re.findall(r"^\+\+\+ b/(\S+)", texte, re.M)}
        self.assertEqual(
            projets, {"Refresh.Database", "Refresh.GameServer", "Refresh.Interfaces.Game"}
        )
        self.assertEqual(
            {nom.rsplit(".", 1)[0] for nom in construire.RECOPIES},
            {f"{p}" for p in projets},
        )


class Commandes(Essai):
    def test_la_construction_par_empreintes_sans_provenance_ni_tirage(self):
        source = self.neuf("s")
        argv = construire.argv_construction(source, "image", "c" * 64, etiquette="nel3ab/refresh:x")
        self.assertEqual(argv[:2], ["docker", "build"])
        self.assertIn(f"--build-arg=SDK={construire.SDK}", argv)
        self.assertIn(f"--build-arg=AMONT={construire.AMONT}", argv)
        self.assertIn(f"--build-arg=CORRECTIF={'c' * 64}", argv)
        self.assertIn(f"--build-arg=SOURCE={construire.ARCHIVE_SHA256}", argv)
        self.assertIn("--provenance=false", argv)
        self.assertIn("--tag=nel3ab/refresh:x", argv)
        self.assertFalse(any(a.startswith("--pull") for a in argv))
        self.assertEqual(argv[-1], str(source))
        sortie = construire.argv_construction(source, "assemblages", "c" * 64, self.dossier / "r")
        self.assertIn(f"--output=type=local,dest={self.dossier / 'r'}", sortie)
        self.assertFalse(any(a.startswith("--tag") for a in sortie))
        for nom in (construire.SDK, construire.AMONT):
            self.assertRegex(nom, r"@sha256:[0-9a-f]{64}$")
        # Ni les deux, ni aucune: une image sans étiquette, ou des assemblages étiquetés.
        for options in ({}, {"sortie": self.dossier / "r", "etiquette": "nel3ab/refresh:x"}):
            with self.subTest(options=sorted(options)), self.assertRaises(ValueError):
                construire.argv_construction(source, "image", "c" * 64, **options)

    def test_chaque_construction_a_son_etiquette(self):
        """Une reconstruction qui reprend l'étiquette d'une image la lui retire (vu le 7 décembre
        2026): deux instants, deux étiquettes, et aucune n'est celle de l'image en service."""
        premiere = construire.etiquette_de(1_796_668_794.0)
        self.assertEqual(premiere, "nel3ab/refresh:v3.7.2-archive.1-20261207T183954Z")
        self.assertNotEqual(construire.etiquette_de(1_796_668_795.0), premiere)
        manifeste = json.loads(construire.MANIFESTE.read_text(encoding="utf-8"))
        self.assertNotEqual(manifeste["image"]["etiquette"], premiere)

    def test_le_dockerfile_recopie_les_assemblages_que_la_recette_nomme(self):
        texte = construire.DOCKERFILE.read_text(encoding="utf-8")
        recopies = re.findall(r"/build/publish/publish/(Refresh\.[\w.]+\.(?:dll|pdb))", texte)
        self.assertEqual(sorted(recopies), sorted(construire.RECOPIES))
        for cle in services.ETIQUETTES_REFRESH:
            self.assertIn(f"{cle}=", texte)
        self.assertIn("RUN --network=none dotnet publish", texte)
        self.assertEqual(texte.count("--network=none"), 2)
        # Le propriétaire et le mode de ces six fichiers dans l'image officielle (`docker save`
        # du 7 décembre 2026): 0644, pas le 0744 des DLL de NuGet.
        (copie,) = re.findall(r"^COPY --from=compilation (.*) \\$", texte, re.M)
        self.assertEqual(copie, "--chown=1001:1001 --chmod=0644")


def couche(fichiers: dict[str, bytes]) -> bytes:
    tampon = io.BytesIO()
    with tarfile.open(fileobj=tampon, mode="w:gz") as tar:
        for nom, contenu in fichiers.items():
            info = tarfile.TarInfo(nom)
            info.size = len(contenu)
            tar.addfile(info, io.BytesIO(contenu))
    return tampon.getvalue()


def image_sauvegardee(couches: list[dict[str, bytes]]) -> bytes:
    """Comme `docker save` de Docker 29 (disposition OCI, `manifest.json` à la racine)."""
    tampon = io.BytesIO()
    noms = []
    with tarfile.open(fileobj=tampon, mode="w") as tar:
        for i, fichiers in enumerate(couches):
            contenu = couche(fichiers)
            nom = f"blobs/sha256/{hashlib.sha256(contenu).hexdigest()}"
            noms.append(nom)
            info = tarfile.TarInfo(nom)
            info.size = len(contenu)
            tar.addfile(info, io.BytesIO(contenu))
            del i
        manifeste = json.dumps([{"Config": "blobs/sha256/x", "Layers": noms}]).encode()
        info = tarfile.TarInfo("manifest.json")
        info.size = len(manifeste)
        tar.addfile(info, io.BytesIO(manifeste))
    return tampon.getvalue()


def h(contenu: bytes) -> str:
    return hashlib.sha256(contenu).hexdigest()


class Image(Essai):
    def test_les_fichiers_de_l_app_tels_que_la_derniere_couche_les_laisse(self):
        sauvegarde = image_sauvegardee(
            [
                {
                    "usr/bin/x": b"x",
                    "refresh/app/A.dll": b"v1",
                    "refresh/docker-entrypoint.sh": b"e",
                },
                {"refresh/app/A.dll": b"v2", "refresh/app/runtimes/linux/B.so": b"b"},
            ]
        )
        self.assertEqual(
            construire.fichiers_de_l_image(sauvegarde),
            {"A.dll": h(b"v2"), "runtimes/linux/B.so": h(b"b")},
        )

    def test_un_effacement_dans_l_app_est_refuse(self):
        sauvegarde = image_sauvegardee(
            [{"refresh/app/A.dll": b"v1"}, {"refresh/app/.wh.A.dll": b""}]
        )
        with self.assertRaisesRegex(construire.RefusError, "effacement"):
            construire.fichiers_de_l_image(sauvegarde)

    def test_la_comparaison_range_chaque_fichier(self):
        rapport = construire.comparer(
            {"A": "1", "B": "2", "C": "3"}, {"A": "1", "B": "x", "D": "4"}
        )
        self.assertEqual(
            rapport,
            {
                "egaux": ["A"],
                "differents": ["B"],
                "seulement_recompiles": ["C"],
                "seulement_officiels": ["D"],
            },
        )


class FauxDocker:
    """`docker build --output` écrit le rendu; `docker save` rend l'image officielle; `docker image
    inspect` l'identifiant de l'image construite. Le vrai `patch` reste le vrai."""

    def __init__(self, rendu: dict[str, bytes], officiels: dict[str, bytes]):
        self.rendu = rendu
        self.officiels = officiels
        self.appels: list[list[str]] = []
        #: Les étiquettes posées par `docker build --tag`, comme Docker les garde.
        self.etiquettes: list[str] = []

    def __call__(self, argv, **options):
        self.appels.append(argv)
        if argv[0] == "patch":
            return subprocess.run(argv, check=False, **options)  # noqa: S603 -- le vrai patch
        if argv[:2] == ["docker", "build"]:
            sortie = next((a for a in argv if a.startswith("--output=")), None)
            if sortie is not None:
                dossier = Path(sortie.split("dest=", 1)[1])
                for nom, contenu in self.rendu.items():
                    (dossier / nom).parent.mkdir(parents=True, exist_ok=True)
                    (dossier / nom).write_bytes(contenu)
            self.etiquettes += [a.removeprefix("--tag=") for a in argv if a.startswith("--tag=")]
            return subprocess.CompletedProcess(argv, 0)
        if argv[:2] == ["docker", "save"]:
            image = image_sauvegardee([{f"refresh/app/{n}": c for n, c in self.officiels.items()}])
            return subprocess.CompletedProcess(argv, 0, image, b"")
        if argv[:3] == ["docker", "image", "inspect"]:
            if argv[-1] not in self.etiquettes:
                return subprocess.CompletedProcess(argv, 1, "", f"No such image: {argv[-1]}")
            return subprocess.CompletedProcess(argv, 0, "sha256:" + "a" * 64 + "\n", "")
        raise AssertionError(f"appel inattendu: {argv}")


class Principal(Essai):
    def preparer_archive(self):
        archive = tarball(self.dossier / "r.tar.gz", SOURCE)
        self.attendu = attendu(archive)
        self.archive = archive

    def lancer(
        self,
        faux: FauxDocker,
        *options: str,
        tronc: Path | None = None,
        instant: float = 1_796_668_794.0,
    ) -> int:
        travail = self.dossier / "travail"
        travail.mkdir(exist_ok=True)
        correctif = self.dossier / "c.patch"
        correctif.write_text(
            "--- a/a.txt\n+++ b/a.txt\n@@ -1,3 +1,3 @@\n un\n-deux\n+DEUX\n trois\n"
        )
        manifeste = self.dossier / "manifeste.json"
        with (
            mock.patch.object(construire, "ATTENDU", self.attendu),
            mock.patch.object(construire, "CORRECTIF", correctif),
            mock.patch.object(construire, "MANIFESTE", manifeste),
            mock.patch("sys.stdout", new_callable=io.StringIO),
            mock.patch("sys.stderr", new_callable=io.StringIO),
        ):
            return construire.principal(
                ["--archive", str(self.archive), "--travail", str(travail), *options],
                faux,
                arbre=lambda _dossier: tronc,
                maintenant=lambda: instant,
            )

    def test_la_preuve_de_la_source_compare_chaque_fichier_a_l_image_officielle(self):
        self.preparer_archive()
        publies = {"publish/A.dll": b"a", "publish/B.pdb": b"b"}
        rendu = {**publies, "sdk-version.txt": b"9.0.312\n", "paquets-nuget.sha256": b""}
        egal = FauxDocker(rendu, {"A.dll": b"a", "B.pdb": b"b"})
        self.assertEqual(self.lancer(egal, "--amont"), 0)
        self.assertFalse(any(a[0] == "patch" for a in egal.appels))
        self.assertFalse(any(a.startswith("--tag") for argv in egal.appels for a in argv))
        (comparaison,) = (self.dossier / "travail").glob("amont-*/comparaison.json")
        self.assertEqual(json.loads(comparaison.read_text())["egaux"], ["A.dll", "B.pdb"])
        # Un fichier différent, un fichier que l'image officielle n'a pas, un fichier officiel
        # que la recompilation n'a pas produit: chacun est un écart.
        for officiels in (
            {"A.dll": b"a", "B.pdb": b"autre"},
            {"A.dll": b"a"},
            {"A.dll": b"a", "B.pdb": b"b", "C.dll": b"c"},
        ):
            with self.subTest(officiels=sorted(officiels)):
                self.assertEqual(
                    self.lancer(FauxDocker(rendu, officiels), "--amont"), construire.DIFFERENCE
                )

    def test_la_construction_retouche_etiquette_et_ecrit_le_manifeste(self):
        self.preparer_archive()
        rendu = {f"publish/{nom}": nom.encode() for nom in construire.RECOPIES}
        rendu["sdk-version.txt"] = b"9.0.312\n"
        rendu["paquets-nuget.sha256"] = (
            f"{'1' * 64}  npgsql/9.0.4/npgsql.9.0.4.nupkg\n"
            f"{'2' * 64}  nunit/4.4.0/nunit.4.4.0.nupkg\n"
        ).encode()
        faux = FauxDocker(rendu, {})
        self.assertEqual(self.lancer(faux), 0)
        cibles = [a for argv in faux.appels for a in argv if a.startswith("--target=")]
        self.assertEqual(cibles, ["--target=assemblages", "--target=image"])
        manifeste = json.loads((self.dossier / "manifeste.json").read_text())
        self.assertEqual(manifeste["image"]["id"], "sha256:" + "a" * 64)
        self.assertEqual(faux.etiquettes, [construire.etiquette_de(1_796_668_794.0)])
        self.assertEqual(
            manifeste["image"]["etiquette"], "nel3ab/refresh:v3.7.2-archive.1-20261207T183954Z"
        )
        self.assertEqual(manifeste["image"]["construite_utc"], "2026-12-07T18:39:54Z")
        self.assertEqual(
            manifeste["correctif"]["sha256"],
            hashlib.sha256((self.dossier / "c.patch").read_bytes()).hexdigest(),
        )
        self.assertEqual(
            manifeste["assemblages"], {nom: h(nom.encode()) for nom in construire.RECOPIES}
        )
        self.assertEqual(
            manifeste["nuget"],
            [
                {"paquet": "npgsql", "version": "9.0.4", "sha256": "1" * 64},
                {"paquet": "nunit", "version": "4.4.0", "sha256": "2" * 64},
            ],
        )
        self.assertEqual(manifeste["sdk"], {"image": construire.SDK, "version": "9.0.312"})
        # La source retouchée, puis retirée; le rendu et le journal restent.
        (dossier,) = (self.dossier / "travail").glob("retouche-*")
        self.assertFalse((dossier / "source").exists())
        # Une seconde construction, plus tard, sur le même Docker: une étiquette de plus, et la
        # première reste à son image.
        self.assertEqual(self.lancer(faux, instant=1_796_720_400.0), 0)
        self.assertEqual(
            faux.etiquettes,
            [
                "nel3ab/refresh:v3.7.2-archive.1-20261207T183954Z",
                "nel3ab/refresh:v3.7.2-archive.1-20261208T090000Z",
            ],
        )

    def test_depuis_l_arbre_principal_rien_n_est_construit(self):
        """Le manifeste est suivi par git: l'arbre principal (celui des services) ne change que
        par une fusion. La preuve de la source, qui n'écrit pas le manifeste, y reste permise."""
        self.preparer_archive()
        rendu = {f"publish/{nom}": nom.encode() for nom in construire.RECOPIES}
        rendu.update({"sdk-version.txt": b"9.0.312\n", "paquets-nuget.sha256": b""})
        faux = FauxDocker(rendu, {})
        self.assertEqual(self.lancer(faux, tronc=Path("/depot")), construire.REFUS)
        self.assertEqual(faux.appels, [])
        self.assertFalse((self.dossier / "manifeste.json").exists())
        self.assertFalse(any((self.dossier / "travail").iterdir()))
        amont = FauxDocker(rendu, {f"{n}": n.encode() for n in construire.RECOPIES})
        self.assertEqual(self.lancer(amont, "--amont", tronc=Path("/depot")), 0)

    def test_un_autre_sdk_refuse_le_manifeste(self):
        self.preparer_archive()
        rendu = {f"publish/{nom}": b"x" for nom in construire.RECOPIES}
        rendu.update({"sdk-version.txt": b"9.0.313\n", "paquets-nuget.sha256": b""})
        self.assertEqual(self.lancer(FauxDocker(rendu, {})), construire.REFUS)
        self.assertFalse((self.dossier / "manifeste.json").exists())


class ArbrePrincipal(Essai):
    """`arbre_principal` contre le vrai git: un dépôt, son worktree lié, un dossier sans git."""

    def git(self, *argv: str, cwd: Path) -> None:
        subprocess.run(  # noqa: S603 -- le git du système, sur le dépôt jetable de l'essai
            ["git", "-c", "user.name=essai", "-c", "user.email=essai@essai", *argv],  # noqa: S607
            cwd=cwd,
            check=True,
            capture_output=True,
        )

    def test_l_arbre_principal_son_worktree_et_un_dossier_sans_git(self):
        depot = self.neuf("depot")
        self.git("init", "--quiet", "--initial-branch=main", cwd=depot)
        (depot / "moteurs").mkdir()
        (depot / "moteurs" / "a.txt").write_text("a\n")
        self.git("add", "-A", cwd=depot)
        self.git("commit", "--quiet", "-m", "a", cwd=depot)
        self.git("worktree", "add", "--quiet", str(self.dossier / "chantier"), cwd=depot)
        self.assertEqual(construire.arbre_principal(depot / "moteurs"), depot.resolve())
        self.assertIsNone(construire.arbre_principal(self.dossier / "chantier" / "moteurs"))
        self.assertIsNone(construire.arbre_principal(self.neuf("copie")))

    def test_jumeau_git_en_echec_pour_une_autre_raison_refuse(self):
        """Seul « not a git repository » dit une copie sans git: tout autre échec de git (ici un
        dossier qui n'existe pas) refuse, plutôt que de laisser construire dans un arbre inconnu."""
        absent = self.dossier / "absent" / "moteurs"
        with self.assertRaisesRegex(construire.RefusError, "cannot change to"):
            construire.arbre_principal(absent)
        # Par la recette: refusée en 10, avant tout Docker.
        appels = []

        def lancer(argv, **options):
            appels.append(argv)
            if argv[0] == "git":
                return construire.executer(argv, **options)
            raise AssertionError(f"appel inattendu: {argv}")

        with (
            mock.patch.object(construire, "MANIFESTE", absent / "manifeste.json"),
            mock.patch("sys.stderr", new_callable=io.StringIO) as erreur,
        ):
            code = construire.principal(
                ["--archive", str(self.dossier / "r.tar.gz"), "--travail", str(self.dossier)],
                lancer,
                arbre=lambda dossier: construire.arbre_principal(dossier, lancer),
            )
        self.assertEqual(code, construire.REFUS)
        self.assertIn("git rev-parse a échoué (128)", erreur.getvalue())
        self.assertEqual([a[0] for a in appels], ["git"])


class Accord(unittest.TestCase):
    """Le manifeste, la retouche et ce que `services.py` exige désignent la même image."""

    def setUp(self):
        self.manifeste = json.loads(construire.MANIFESTE.read_text(encoding="utf-8"))

    def test_services_designe_l_image_du_manifeste_et_ses_etiquettes(self):
        correctif = hashlib.sha256(construire.CORRECTIF.read_bytes()).hexdigest()
        self.assertEqual(services.IMAGES["refresh"], self.manifeste["image"]["id"])
        self.assertRegex(services.IMAGES["refresh"], r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(
            services.ETIQUETTES_REFRESH,
            {
                "nel3ab.refresh.recette": construire.RECETTE,
                "nel3ab.refresh.correctif": correctif,
                "nel3ab.refresh.source": construire.ARCHIVE_SHA256,
            },
        )
        self.assertEqual(self.manifeste["correctif"]["sha256"], correctif)
        self.assertEqual(self.manifeste["recette"], construire.RECETTE)
        self.assertEqual(self.manifeste["source"]["archive_sha256"], construire.ARCHIVE_SHA256)
        self.assertEqual(self.manifeste["sdk"]["image"], construire.SDK)
        self.assertEqual(self.manifeste["amont"]["image"], construire.AMONT)
        self.assertEqual(sorted(self.manifeste["assemblages"]), sorted(construire.RECOPIES))

    def test_le_format_et_la_variable_sont_ceux_de_la_retouche(self):
        texte = construire.CORRECTIF.read_text(encoding="utf-8")
        self.assertIn(f'EnvironmentVariable = "{services.VARIABLE_CHIFFRES}"', texte)
        self.assertIn(f'Format = "{services.FORMAT_CHIFFRES}"', texte)


if __name__ == "__main__":
    unittest.main()
