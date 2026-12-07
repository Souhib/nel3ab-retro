"""Notre Refresh: la recette des images `nel3ab/refresh:v3.7.2-archive.1-<instant>` (ADR D84).

    /usr/bin/python3 -B -m moteurs.rpcs3.lbp.refresh.construire --archive A --travail DOSSIER
    /usr/bin/python3 -B -m moteurs.rpcs3.lbp.refresh.construire --archive A --travail D --amont

ARCHIVE est l'archive GitHub de la révision 4060ec45 de Refresh (v3.7.2):

    curl -L -o refresh-4060ec45.tar.gz \\
        https://github.com/LittleBigRefresh/Refresh/archive/4060ec45340dad6b8cfd608ec437d78a9a0e52eb.tar.gz

Elle est refusée si son SHA-256 n'est pas ARCHIVE_SHA256. DOSSIER reçoit un sous-dossier neuf par
passage: la source préparée, ce que la construction rend, et le rapport.

1. L'archive est extraite (filtre `data` de tarfile), et ses 788 fichiers comparés à la liste que le
   labo du 7 décembre 2026 a relevée en comparant l'archive à la copie git de la révision
   (SOURCE_FICHIERS, SOURCE_SHA256).
2. L'identité git de la révision est posée (`.git/HEAD`, l'adresse du dépôt): la construction de
   l'image officielle avait le dépôt git dans son contexte, et SourceLink en tire la version
   informative `1.0.0+4060ec45…` des assemblages et les liens de leurs PDB. Sans elle, aucun
   assemblage ne serait égal à celui de l'image officielle.
3. Sans `--amont`, la retouche (`0001-chiffres-de-l-archive.patch`) est appliquée, sans décalage
   toléré (`patch --fuzz=0`).
4. `docker build` du Dockerfile voisin (`--provenance=false`, un seul manifeste): la compilation
   dans le SDK .NET par empreinte, où seule la restauration NuGet a le réseau, puis l'image
   officielle par empreinte avec les seuls assemblages retouchés par-dessus.

Avec `--amont`, rien n'est étiqueté: la révision non retouchée est compilée, et chacun de ses
fichiers publiés est comparé, octet pour octet, à ceux de `/refresh/app` dans l'image officielle
(lus par `docker save`). C'est la preuve que la source est celle de l'image: sortie 0 si tous sont
égaux, 1 sinon, avec les fichiers qui diffèrent.

Sans `--amont`, l'image reçoit une étiquette à elle (`etiquette_de`: la recette et l'instant UTC
de la construction) et le manifeste (`manifeste.json`, voisin de ce fichier, son seul écrivain)
reçoit: les empreintes de l'archive, de la retouche et du SDK, la liste des paquets NuGet restaurés
(version, SHA-256 du .nupkg), les empreintes des assemblages recopiés, l'étiquette et l'identifiant
de l'image. `services.py` désigne ensuite l'image par cet identifiant.

Une étiquette par construction, parce qu'une reconstruction qui reprend l'étiquette d'une image la
lui retire: le 7 décembre 2026, la seconde construction a pris `nel3ab/refresh:v3.7.2-archive.1` à
la première (`sha256:43c0c21d…`), que Docker n'a plus montrée ensuite. Une construction ne déplace
donc aucune étiquette, et celle de l'image en service lui reste.

Le manifeste est un fichier suivi par git: sans `--amont`, la recette refuse (10), avant toute
construction, de tourner depuis l'arbre principal d'un dépôt (`arbre_principal`). Celui de cette
machine, `~/nel3ab-retro`, est celui où les services prennent leur code, et il ne change que par
`git merge --ff-only` (CLAUDE.md). Depuis un worktree, ou une copie `git archive` sans git (le
labo du 7 décembre 2026), elle tourne: commiter ensuite `manifeste.json` et le nouvel identifiant
dans `IMAGES["refresh"]` de `services.py`, puis fusionner.

Codes de sortie: 0 fait; 1 la preuve de la source a trouvé une différence; 10 refusé avant toute
construction (arbre principal, archive, source ou retouche); 11 une commande a échoué.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

ICI = Path(__file__).resolve().parent
DIFFERENCE, REFUS, ECHEC = 1, 10, 11

RECETTE = "v3.7.2-archive.1"
DEPOT_IMAGE = "nel3ab/refresh"
DEPOT_AMONT = "https://github.com/LittleBigRefresh/Refresh"
REVISION = "4060ec45340dad6b8cfd608ec437d78a9a0e52eb"
#: L'archive GitHub de la révision, téléchargée le 7 décembre 2026 à 14:56 UTC.
ARCHIVE_SHA256 = "7ce940cdab7c2d25184dbdad72bee34b113f777248742df55fb81e025220697a"
#: Ses fichiers: leur nombre, et le SHA-256 des lignes « <sha256>  <chemin> » triées par chemin.
#: L'arbre de la copie git du labo est celui que GitHub donne pour la révision (9dd6f608…).
SOURCE_FICHIERS = 788
SOURCE_SHA256 = "7741d11f813aed11666f378f62ac50b0e5f40d90bad8372465bb846517afa3fa"
#: L'image officielle de Refresh v3.7.2, celle de l'atelier jusqu'ici (ADR D81).
AMONT = (
    "ghcr.io/littlebigrefresh/refresh@sha256:"
    "ffa399f3829981b314e61a9fb4f1882d502cfe495ec98ae118a3fc6a97bb66c4"
)
#: Le SDK .NET 9.0.312 (`9.0.312-bookworm-slim-amd64`), tiré par empreinte le 7 décembre 2026: son
#: runtime 9.0.14 et son compilateur sont ceux que nomment les PDB de l'image officielle.
SDK = (
    "mcr.microsoft.com/dotnet/sdk@sha256:"
    "89b44d899462de487a64670ce5df2c45aebe382ea19c0e313dbe6cc457e84865"
)
SDK_VERSION = "9.0.312"
CORRECTIF = ICI / "0001-chiffres-de-l-archive.patch"
DOCKERFILE = ICI / "Dockerfile"
MANIFESTE = ICI / "manifeste.json"
#: Les fichiers que l'image reçoit par-dessus l'officielle: ceux des trois projets que la retouche
#: change (le Dockerfile les nomme aussi).
RECOPIES = tuple(
    f"Refresh.{projet}.{ext}"
    for projet in ("Database", "GameServer", "Interfaces.Game")
    for ext in ("dll", "pdb")
)
APP = "refresh/app/"


class RefusError(Exception):
    """Une entrée qui ne permet pas de construire."""


class EchecError(Exception):
    """Une commande qui a échoué."""


Executer = Callable[..., subprocess.CompletedProcess]


def executer(argv: list[str], **options) -> subprocess.CompletedProcess:
    return subprocess.run(argv, check=False, **options)  # noqa: S603 -- tableau d'arguments, sans shell


def sha256(contenu: bytes) -> str:
    return hashlib.sha256(contenu).hexdigest()


def sha256_fichier(chemin: Path) -> str:
    somme = hashlib.sha256()
    with open(chemin, "rb") as fichier:
        while bloc := fichier.read(1 << 20):
            somme.update(bloc)
    return somme.hexdigest()


def empreintes_du_dossier(dossier: Path) -> dict[str, str]:
    """Chaque fichier sous `dossier`, par son chemin relatif, et son SHA-256. Un lien refuse."""
    vus = {}
    for chemin in sorted(dossier.rglob("*")):
        if chemin.is_symlink():
            raise RefusError(f"lien dans la source: {chemin.relative_to(dossier)}")
        if chemin.is_file():
            vus[str(chemin.relative_to(dossier))] = sha256_fichier(chemin)
    return vus


def empreinte_de_liste(empreintes: dict[str, str]) -> str:
    return sha256("".join(f"{h}  {p}\n" for p, h in sorted(empreintes.items())).encode())


class Attendu(NamedTuple):
    """Ce que l'archive et sa source doivent être; les essais en donnent un autre."""

    archive_sha256: str = ARCHIVE_SHA256
    revision: str = REVISION
    fichiers: int = SOURCE_FICHIERS
    liste_sha256: str = SOURCE_SHA256


#: La révision de Refresh v3.7.2 et son archive.
ATTENDU = Attendu()


def extraire(archive: Path, dossier: Path, attendu: Attendu = ATTENDU) -> Path:
    """La source de l'archive dans `dossier/source`, vérifiée; rien d'autre n'est écrit."""
    if (lu := sha256_fichier(archive)) != attendu.archive_sha256:
        raise RefusError(f"{archive}: SHA-256 {lu}, pas {attendu.archive_sha256}")
    brut = dossier / "extrait"
    brut.mkdir()
    try:
        with tarfile.open(archive, "r:gz") as tar:
            tar.extractall(brut, filter="data")
    except (tarfile.TarError, OSError) as erreur:
        raise RefusError(f"{archive}: extraction refusée ({erreur})") from erreur
    racines = list(brut.iterdir())
    if len(racines) != 1 or racines[0].name != f"Refresh-{attendu.revision}":
        raise RefusError(f"l'archive ne contient pas le seul dossier Refresh-{attendu.revision}")
    source = racines[0].rename(dossier / "source")
    brut.rmdir()
    empreintes = empreintes_du_dossier(source)
    liste = empreinte_de_liste(empreintes)
    if len(empreintes) != attendu.fichiers or liste != attendu.liste_sha256:
        raise RefusError(
            f"source de {len(empreintes)} fichiers, liste {liste}: pas les {attendu.fichiers} "
            f"fichiers relevés ({attendu.liste_sha256})"
        )
    return source


def poser_identite_git(source: Path, revision: str = REVISION) -> None:
    """Ce que SourceLink lit du dépôt (`.git/HEAD`, l'adresse `origin`), sans aucun objet git."""
    git = source / ".git"
    for sous in ("objects", "refs/heads", "refs/tags"):
        (git / sous).mkdir(parents=True)
    (git / "HEAD").write_text(f"{revision}\n")
    (git / "config").write_text(
        "[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n\tbare = false\n"
        f'[remote "origin"]\n\turl = {DEPOT_AMONT}\n'
    )


def appliquer_correctif(source: Path, correctif: Path, lancer: Executer = executer) -> None:
    fini = lancer(
        [
            "patch",
            "--strip=1",
            "--forward",
            "--batch",
            "--fuzz=0",
            "--no-backup-if-mismatch",
            f"--directory={source}",
            f"--input={correctif}",
        ],
        capture_output=True,
        text=True,
    )
    if fini.returncode != 0:
        raise RefusError(
            f"la retouche ne s'applique pas ({fini.returncode}): {fini.stdout.strip()}"
        )
    if restes := sorted(str(p.relative_to(source)) for p in source.rglob("*.rej")):
        raise RefusError(f"la retouche laisse des rejets: {', '.join(restes)}")


def etiquette_de(instant: float) -> str:
    """L'étiquette d'une construction: la recette et son instant UTC, à la seconde."""
    return f"{DEPOT_IMAGE}:{RECETTE}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(instant))}"


def argv_construction(
    source: Path,
    cible: str,
    correctif_sha256: str,
    sortie: Path | None = None,
    etiquette: str | None = None,
) -> list[str]:
    """`--output` vers `sortie` (les assemblages), ou `--tag` à `etiquette` (l'image)."""
    argv = [
        "docker",
        "build",
        f"--file={DOCKERFILE}",
        f"--target={cible}",
        "--provenance=false",
        "--sbom=false",
        f"--build-arg=SDK={SDK}",
        f"--build-arg=AMONT={AMONT}",
        f"--build-arg=RECETTE={RECETTE}",
        f"--build-arg=CORRECTIF={correctif_sha256}",
        f"--build-arg=SOURCE={ARCHIVE_SHA256}",
    ]
    if (sortie is None) == (etiquette is None):
        raise ValueError("une sortie ou une étiquette, l'une des deux")
    if sortie is not None:
        argv.append(f"--output=type=local,dest={sortie}")
    else:
        argv.append(f"--tag={etiquette}")
    return [*argv, str(source)]


def construire(argv: list[str], journal: Path, lancer: Executer = executer) -> None:
    """`docker build`, sa sortie dans `journal`. BUILDX_GIT_INFO=false: buildx ne lit pas le dépôt
    git du contexte, dont l'identité posée n'a aucun objet (« bad object HEAD »)."""
    with open(journal, "ab") as sortie:
        fini = lancer(
            argv,
            stdout=sortie,
            stderr=subprocess.STDOUT,
            env={**os.environ, "BUILDX_GIT_INFO": "false"},
        )
    if fini.returncode != 0:
        raise EchecError(f"{' '.join(argv[:3])} a échoué ({fini.returncode}), voir {journal}")


def fichiers_de_l_image(tar_de_l_image: bytes) -> dict[str, str]:
    """Les fichiers de `/refresh/app` d'une image (`docker save`, disposition OCI), couche après
    couche: le SHA-256 de chacun tel que la dernière couche qui l'écrit le laisse."""
    fichiers: dict[str, str] = {}
    with tarfile.open(fileobj=io.BytesIO(tar_de_l_image)) as image:
        manifeste = json.load(image.extractfile("manifest.json"))
        if len(manifeste) != 1:
            raise RefusError(f"docker save rend {len(manifeste)} images")
        for couche in manifeste[0]["Layers"]:
            with tarfile.open(fileobj=image.extractfile(couche)) as contenu:
                for membre in contenu:
                    nom = membre.name.removeprefix("./")
                    if not nom.startswith(APP):
                        continue
                    relatif = nom[len(APP) :]
                    base = relatif.rpartition("/")[2]
                    if base.startswith(".wh."):
                        raise RefusError(f"effacement dans /refresh/app: {nom}")
                    if membre.isfile() and relatif:
                        fichiers[relatif] = sha256(contenu.extractfile(membre).read())
    return fichiers


def comparer(recompiles: dict[str, str], officiels: dict[str, str]) -> dict:
    return {
        "egaux": sorted(n for n in recompiles if officiels.get(n) == recompiles[n]),
        "differents": sorted(
            n for n in recompiles if n in officiels and officiels[n] != recompiles[n]
        ),
        "seulement_recompiles": sorted(set(recompiles) - set(officiels)),
        "seulement_officiels": sorted(set(officiels) - set(recompiles)),
    }


def paquets_nuget(texte: str) -> list[dict]:
    """`<sha256>  <id>/<version>/<fichier>.nupkg`, une ligne par paquet (Dockerfile)."""
    paquets = []
    for ligne in texte.splitlines():
        empreinte, _, chemin = ligne.partition("  ")
        identifiant, version, _fichier = chemin.split("/")
        paquets.append({"paquet": identifiant, "version": version, "sha256": empreinte})
    return paquets


def manifeste(
    correctif_sha256: str, rendu: Path, etiquette: str, image_id: str, instant: float
) -> dict:
    publies = rendu / "publish"
    version_sdk = (rendu / "sdk-version.txt").read_text().strip()
    if version_sdk != SDK_VERSION:
        raise RefusError(f"le SDK dit {version_sdk}, pas {SDK_VERSION}")
    return {
        "recette": RECETTE,
        "amont": {
            "depot": DEPOT_AMONT,
            "revision": REVISION,
            "version": "v3.7.2",
            "image": AMONT,
            "licence": "AGPL-3.0",
        },
        "source": {
            "archive": f"{DEPOT_AMONT}/archive/{REVISION}.tar.gz",
            "archive_sha256": ARCHIVE_SHA256,
            "fichiers": SOURCE_FICHIERS,
            "fichiers_sha256": SOURCE_SHA256,
        },
        "sdk": {"image": SDK, "version": version_sdk},
        "correctif": {"fichier": CORRECTIF.name, "sha256": correctif_sha256},
        "assemblages": {nom: sha256_fichier(publies / nom) for nom in RECOPIES},
        "nuget": paquets_nuget((rendu / "paquets-nuget.sha256").read_text()),
        "image": {
            "etiquette": etiquette,
            "id": image_id,
            "construite_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(instant)),
        },
        "reseau": (
            "le SDK et l'image officielle tirés par empreinte avant la construction; pendant "
            "elle, la seule restauration NuGet a le réseau"
        ),
    }


def arbre_principal(dossier: Path, lancer: Executer = executer) -> Path | None:
    """L'arbre de travail principal du dépôt git qui contient `dossier`, ou None si `dossier` est
    dans un worktree lié (son dossier git n'est pas le dossier commun) ou hors de tout dépôt."""
    fini = lancer(
        [
            "git",
            "-C",
            str(dossier),
            "rev-parse",
            "--path-format=absolute",
            "--git-dir",
            "--git-common-dir",
            "--show-toplevel",
        ],
        capture_output=True,
        text=True,
    )
    if fini.returncode != 0:
        if "not a git repository" in fini.stderr:
            return None
        raise RefusError(f"git rev-parse a échoué ({fini.returncode}): {fini.stderr.strip()}")
    git, commun, haut = fini.stdout.splitlines()
    return Path(haut) if Path(git).resolve() == Path(commun).resolve() else None


def preparer(
    archive: Path,
    travail: Path,
    amont: bool,
    lancer: Executer = executer,
) -> Path:
    """Un dossier neuf de `travail`, la source vérifiée (ATTENDU), son identité git, la retouche
    (CORRECTIF)."""
    dossier = Path(tempfile.mkdtemp(prefix="amont-" if amont else "retouche-", dir=travail))
    source = extraire(archive, dossier, ATTENDU)
    poser_identite_git(source, ATTENDU.revision)
    if not amont:
        appliquer_correctif(source, CORRECTIF, lancer)
    return dossier


def principal(
    arguments: list[str],
    lancer: Executer = executer,
    arbre: Callable[[Path], Path | None] = arbre_principal,
    maintenant: Callable[[], float] = time.time,
) -> int:
    lecteur = argparse.ArgumentParser(prog="python3 -m moteurs.rpcs3.lbp.refresh.construire")
    lecteur.add_argument("--archive", type=Path, required=True)
    lecteur.add_argument("--travail", type=Path, required=True)
    lecteur.add_argument("--amont", action="store_true")
    lu = lecteur.parse_args(arguments)
    correctif_sha256 = sha256_fichier(CORRECTIF)
    try:
        if not lu.amont and (tronc := arbre(MANIFESTE.parent)) is not None:
            raise RefusError(
                f"{tronc} est l'arbre principal de son dépôt, où les services prennent leur "
                f"code: {MANIFESTE.name} y serait réécrit hors d'une fusion. Lancer depuis un "
                'worktree (`git worktree add`), puis y commiter le manifeste et IMAGES["refresh"] '
                "de services.py, et fusionner par `git merge --ff-only`"
            )
        dossier = preparer(lu.archive, lu.travail, lu.amont, lancer)
        source, journal, rendu = dossier / "source", dossier / "docker-build.log", dossier / "rendu"
        construire(
            argv_construction(source, "assemblages", correctif_sha256, rendu), journal, lancer
        )
        recompiles = empreintes_du_dossier(rendu / "publish")
        if lu.amont:
            image = lancer(["docker", "save", AMONT], capture_output=True)
            if image.returncode != 0:
                raise EchecError(f"docker save {AMONT} a échoué ({image.returncode})")
            rapport = comparer(recompiles, fichiers_de_l_image(image.stdout))
            (dossier / "comparaison.json").write_text(json.dumps(rapport, indent=1) + "\n")
            sys.stdout.write(json.dumps({k: len(v) for k, v in rapport.items()}) + "\n")
            ecarts = rapport["differents"] + rapport["seulement_recompiles"]
            ecarts += rapport["seulement_officiels"]
            return DIFFERENCE if ecarts else 0
        instant = maintenant()
        etiquette = etiquette_de(instant)
        construire(
            argv_construction(source, "image", correctif_sha256, etiquette=etiquette),
            journal,
            lancer,
        )
        fini = lancer(
            ["docker", "image", "inspect", "--format", "{{.Id}}", etiquette],
            capture_output=True,
            text=True,
        )
        if fini.returncode != 0:
            raise EchecError(f"{etiquette} introuvable après sa construction")
        contenu = manifeste(correctif_sha256, rendu, etiquette, fini.stdout.strip(), instant)
        MANIFESTE.write_text(json.dumps(contenu, ensure_ascii=False, indent=1) + "\n")
        sys.stdout.write(json.dumps({"image": contenu["image"], "dossier": str(dossier)}) + "\n")
        shutil.rmtree(source)
    except RefusError as refus:
        sys.stderr.write(f"construction refusée: {refus}\n")
        return REFUS
    except EchecError as echec:
        sys.stderr.write(f"construction échouée: {echec}\n")
        return ECHEC
    return 0


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:]))
