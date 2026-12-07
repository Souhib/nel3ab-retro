"""La préparation des services LittleBigPlanet: une fois, par le propriétaire, avant l'unité.

    /usr/bin/python3 -B -m moteurs.rpcs3.lbp.preparer \\
        --rpcn                 <rpcn-linux.tar.gz de la release 1.12.1> \\
        --correctif-labo       <serveur/patch/imported_patch.yml du labo> \\
        --config-correctif     <serveur/patch/patch_config-actif.yml du labo> \\
        --magasin              <selection-5000/ressources> \\
        --index                <selection-5000/index/ressources.jsonl> \\
        [--relire-magasin]

Lancé depuis la racine du dépôt, sous le compte de la machine. Aucune salle ne charge ce
module, et aucun essai ne le lance contre le vrai dossier personnel ni avec le vrai Docker.

D'abord, sans rien écrire: l'empreinte de chaque entrée (l'archive de RPCN, le correctif et sa
configuration du labo), l'index du magasin, et la présence des quatre images (`docker image
inspect`): l'unité part avec `--pull=never`, l'outil dit la commande `docker pull` qui manque
(pour notre Refresh, ADR D84, la commande qui le construit).

Puis, chaque étape seulement si son produit manque, et un produit présent mais différent est
refusé, jamais écrasé (un mot de passe refait couperait Refresh de sa base):

- les dossiers et leurs modes (spec 3.4): tout en 700, sous le compte de la machine, que les
  conteneurs prennent aussi; les secrets en 600;
- le secret, tiré au hasard, jamais sur une ligne de commande: le mot de passe de
  PostgreSQL. Aucun administrateur de Refresh, ni accès d'administration écrit: un
  administrateur passerait la lecture seule. Deux utilisateurs ont un rôle, le temps de
  l'import seulement (`importer.py`): `nel3ab-import` Curator, qui complète par l'API
  d'administration, et `archive` Trusted, qui publie: Trusted écrit malgré `ReadOnlyMode`,
  puisque `ReadonlyModeForTrustedUsers` reste faux (`services.REGLAGES_REFRESH`). Avec les
  tickets non vérifiés, un moteur peut se présenter sous l'un de ces noms pendant ce temps;
  l'import les rend tous deux au rôle ordinaire, et `verifier.py` exige qu'aucun
  utilisateur ne garde un rôle;
- RPCN: le binaire et ses fichiers de configuration tirés de l'archive vérifiée, chacun à son
  empreinte; le binaire dans le dossier figé, les `.cfg` dans son dossier d'état; puis sa clé
  TLS par `rpcn --cert-gen`, dans un conteneur sans réseau, comme au labo;
- le correctif de production, tiré de celui du labo: seule l'adresse de Refresh change,
  10.213.61.11 en 10.213.62.11, et toute autre différence est refusée;
- les fichiers de Refresh: `bunkum.json`, `refreshGameServer.json` (lecture seule, Dive In
  coupé, inscription fermée), `dry.json`, `integrations.json`, et `db.json` (mode 600: il
  porte le mot de passe de la base);
- `lbp.json` (spec 3.2), que l'adaptateur lit quand `ps3.json` le nomme. L'outil n'ajoute pas
  la clé `lbp` à `ps3.json`: c'est le geste qui met les salles en ligne, il reste au
  propriétaire;
- `outils.json`, dont il est le seul écrivain, que `commun.lire_config` lit pour `comptes`,
  `importer` et `verifier`: la commande du relais (qui porte les adresses de Refresh et de
  RPCN), celle de la ligne de commande de Refresh (`services.argv_refresh_cli`), le dossier
  des comptes (le même que celui de `lbp.json`), les pseudos du salon, la socket de
  tailscaled, la commande qui redémarre le Refresh de l'unité après une synchronisation, et
  les
  trois commandes `import-*` des services. Les commandes nomment l'arbre d'où la préparation
  est lancée: la racine de l'arbre principal, comme l'unité;
- le magasin des niveaux, copié avec le SHA-1 de chaque fichier vérifié contre son nom et
  l'index, dans un dossier provisoire renommé à la fin.

Codes de sortie: 0 fait; 10 refusé (le message dit pourquoi). python3 sort sur 1 d'une
exception imprévue, et argparse sur 2.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import sys
import tarfile
from pathlib import Path

from moteurs.rpcs3.lbp import commun, comptes, services
from moteurs.rpcs3.lbp.services import Executer, Racines, RefusError, dire, executer

REFUS = services.REFUS

#: Le correctif du labo serveur et sa configuration active, tels que le labo les a essayés
#: (`serveur/rapport.md:139-181`): LBP3 joue avec cette version, qui retire les deux lignes en
#: 0x00d8429c et 0x00d842ec. Toute autre version est refusée, celle qui plante LBP3 comprise
#: (`imported_patch-v1-4-adresses-lbp3.yml`, 8f8fe2cf...).
CORRECTIF_LABO_SHA256 = "aacb3f7650db9aefe06caad9fe6ee7d2a5eef3465ab23faa58073deb2014f3bc"
CONFIG_CORRECTIF_SHA256 = "16abcddd14fd5705d68ae56573a8efda4e1894c46b6c250438669e629562ee8a"
ADRESSE_LABO = "10.213.61.11"
#: Le correctif écrit l'URL en place (`cutf8`): la nouvelle adresse doit avoir la même longueur,
#: sinon l'URL déborderait ou garderait la fin de l'ancienne.
if len(ADRESSE_LABO) != len(services.ADRESSE_REFRESH):
    raise ImportError("l'adresse de production n'a pas la longueur de celle du labo")

NOMS_CORRECTIF = ("imported_patch.yml", "patch_config.yml")
OUTILS = "outils.json"
#: Le nom d'une clé de configuration qu'un refus peut recopier.
NOM_DE_CLE = re.compile(r"[A-Za-z0-9_.-]{1,64}")
#: Les pseudos du salon, sous l'état (`control/nel3ab_control/settings.py`, `state_file`):
#: la synchronisation des comptes les lit, sans jamais les écrire.
PERSONNES = "people.json"
#: Les commandes de l'import, par leur nom dans `outils.json` (`commun.COMMANDES_IMPORT`).
COMMANDES_IMPORT = {
    "verifier": "import-verifier",
    "demarrer": "import-demarrer",
    "redemarrer_refresh": "import-redemarrer-refresh",
    "arreter": "import-arreter",
}
#: Le dépôt public où est le code de la version de Refresh qui tourne (ADR D84): `main` y est
#: poussé avant le redémarrage qui met une version en service. En https et sans identifiant.
DEPOT_PUBLIC = "https://github.com/Souhib/nel3ab-retro"
#: Le texte que Refresh montre au jeu: LBP2 l'affiche en tête de son EULA à la connexion, suivi du
#: copyright et de l'avis AGPL de Refresh (`WelcomeEndpoints.cs:36`). Notre Refresh n'y met plus
#: la ligne « … is operated by Administrator, who you can email at refresh@example.com », retirée
#: par sa retouche sur décision du propriétaire du 7 décembre 2026 (ADR D84; le C#
#: `WelcomeTextTests` compose l'EULA entier à partir de ce texte-ci). En ASCII, comme au labo, qui
#: n'a pas essayé d'accent. La seconde ligne, décidée par le propriétaire le 7 décembre 2026 (ADR
#: D84), dit que ce Refresh est modifié et où est son code. Le saut de ligne est un de plus dans un
#: texte que Refresh coupe déjà lui-même par des sauts de ligne, et que le labo a vu s'afficher.
LICENCE = (
    "Serveur LittleBigPlanet de nel3ab, local et hors ligne. "
    "Niveaux de l'archive dry23 (fevrier 2023), sans publication.\n"
    "Ce serveur est une version modifiee de Refresh (licence AGPL-3.0), "
    f"dont le code est sur {DEPOT_PUBLIC}"
)
#: Les fichiers de l'archive de RPCN et leur place: le binaire figé, les .cfg dans l'état.
FICHIERS_RPCN_ETAT = services.FICHIERS_RPCN_ETAT

#: Le magasin des niveaux sous l'état, monté en lecture seule sur `/var/dry` de Refresh.
MAGASIN = "niveaux"


# --- Les fichiers ---------------------------------------------------------------------------


def dossier(chemin: Path, mode: int = 0o700) -> Path:
    """`chemin`, créé en `mode` s'il manque. Présent, il doit être un dossier à nous, pas un
    lien, et déjà en `mode`: l'outil ne resserre ni n'ouvre en silence un dossier qu'il n'a
    pas fait."""
    commun.creer_en_700(chemin.parent)
    try:
        os.mkdir(chemin, mode)
        os.chmod(chemin, mode)
    except FileExistsError:
        lu = os.lstat(chemin)
        if not stat.S_ISDIR(lu.st_mode):
            raise RefusError(f"{chemin} n'est pas un dossier") from None
        if lu.st_uid != os.getuid():
            raise RefusError(f"{chemin} n'appartient pas au compte de la machine") from None
        if stat.S_IMODE(lu.st_mode) != mode:
            raise RefusError(
                f"{chemin} est en {stat.S_IMODE(lu.st_mode):o}, attendu {mode:o}"
            ) from None
    return chemin


def lire_fichier(chemin: Path) -> bytes | None:
    """Le contenu d'un fichier ordinaire, None s'il manque; un lien ou autre chose est refusé."""
    try:
        fd = os.open(chemin, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as erreur:
        raise RefusError(f"{chemin} illisible ou lien ({erreur.strerror})") from erreur
    with open(fd, "rb") as fichier:
        if not stat.S_ISREG(os.fstat(fichier.fileno()).st_mode):
            raise RefusError(f"{chemin} n'est pas un fichier ordinaire")
        return fichier.read()


def ecrire(chemin: Path, contenu: bytes, mode: int = 0o600) -> None:
    with services.ouvrir_neuf(chemin.parent, chemin.name, mode) as fichier:
        fichier.write(contenu)
        fichier.flush()
        os.fsync(fichier.fileno())


def poser(chemin: Path, contenu: bytes, mode: int = 0o600) -> str:
    """Écrit `contenu` s'il manque; présent, il doit être identique et dans ce mode."""
    lu = lire_fichier(chemin)
    if lu is None:
        ecrire(chemin, contenu, mode)
        return "écrit"
    if lu != contenu:
        raise RefusError(f"{chemin} existe avec un autre contenu")
    if stat.S_IMODE(os.lstat(chemin).st_mode) != mode:
        raise RefusError(f"{chemin} n'est pas en {mode:o}")
    return "déjà là"


def poser_json(chemin: Path, voulu: dict, mode: int = 0o600) -> str:
    """Un fichier de réglages qu'un service peut compléter: écrit s'il manque; présent, chaque
    clé écrite ici doit garder sa valeur. L'écart nomme la clé, jamais la valeur (`db.json`
    porte le mot de passe de la base)."""
    lu = lire_fichier(chemin)
    if lu is None:
        ecrire(chemin, (json.dumps(voulu, indent=2, ensure_ascii=False) + "\n").encode(), mode)
        return "écrit"
    try:
        present = json.loads(lu)
    except ValueError as erreur:
        raise RefusError(f"{chemin} n'est pas du JSON") from erreur
    if not isinstance(present, dict):
        raise RefusError(f"{chemin} n'est pas un objet JSON")
    if ecarts := [cle for cle, valeur in voulu.items() if present.get(cle) != valeur]:
        raise RefusError(f"{chemin} existe avec d'autres valeurs pour {', '.join(ecarts)}")
    if stat.S_IMODE(os.lstat(chemin).st_mode) != mode:
        raise RefusError(f"{chemin} n'est pas en {mode:o}")
    return "déjà là"


# --- Les entrées ----------------------------------------------------------------------------


def sha256(octets: bytes) -> str:
    return hashlib.sha256(octets).hexdigest()


def lire_entree(chemin: Path, attendu: str, nom: str) -> bytes:
    contenu = lire_fichier(chemin)
    if contenu is None:
        raise RefusError(f"{nom} absent: {chemin}")
    if sha256(contenu) != attendu:
        raise RefusError(f"{nom} n'a pas l'empreinte attendue: {chemin}")
    return contenu


def lire_archive_rpcn(chemin: Path, archive_sha256: str, fichiers: dict[str, str]) -> dict:
    """Chaque fichier attendu de l'archive, à son empreinte; rien d'autre que ces fichiers et
    le dossier `./`: un lien, un chemin qui sort, un fichier de plus sont refusés."""
    lire_entree(chemin, archive_sha256, "l'archive de RPCN")
    lus = {}
    with tarfile.open(chemin, "r:gz") as archive:
        for membre in archive.getmembers():
            nom = membre.name.removeprefix("./")
            if membre.isdir() and nom in ("", "."):
                continue
            if not membre.isfile() or nom not in fichiers or "/" in nom:
                raise RefusError(f"l'archive de RPCN porte {membre.name!r}, inattendu")
            lecteur = archive.extractfile(membre)
            if lecteur is None:
                raise RefusError(f"{membre.name} illisible dans l'archive de RPCN")
            lus[nom] = lecteur.read()
    for nom, attendu in fichiers.items():
        if nom not in lus:
            raise RefusError(f"l'archive de RPCN n'a pas {nom}")
        if sha256(lus[nom]) != attendu:
            raise RefusError(f"{nom} de l'archive de RPCN n'a pas l'empreinte attendue")
    return lus


def ecarts_correctif(labo: bytes, production: bytes, adresse: str) -> list[str]:
    """Tout ce qui sépare le correctif de production de celui du labo, hors l'adresse."""
    avant = labo.decode("utf-8").split("\n")
    apres = production.decode("utf-8").split("\n")
    if len(avant) != len(apres):
        return [f"{len(apres)} lignes au lieu de {len(avant)}"]
    ecarts = []
    remplacees = 0
    for numero, (ligne_labo, ligne) in enumerate(zip(avant, apres, strict=True), start=1):
        if ADRESSE_LABO in ligne:
            ecarts.append(f"ligne {numero}: l'adresse du labo est restée")
        elif ligne != ligne_labo.replace(ADRESSE_LABO, adresse):
            ecarts.append(f"ligne {numero}: changée autrement que par l'adresse")
        else:
            remplacees += ligne_labo.count(ADRESSE_LABO)
    if remplacees == 0:
        ecarts.append("aucune adresse remplacée")
    return ecarts


def correctif_de_production(labo: bytes, adresse: str = services.ADRESSE_REFRESH) -> bytes:
    production = labo.decode("utf-8").replace(ADRESSE_LABO, adresse).encode("utf-8")
    if ecarts := ecarts_correctif(labo, production, adresse):
        raise RefusError(f"correctif de production: {'; '.join(ecarts)}")
    return production


def chemin_dans_le_magasin(sha1: str) -> tuple[str, str, str, str]:
    """La place d'une ressource, celle que Refresh lit (`DryDataStore.cs:40-55`):
    `dry23r<h0>/<h0h1>/<h2h3>/<sha1>`."""
    return (f"dry23r{sha1[0]}", sha1[0:2], sha1[2:4], sha1)


def lire_index(chemin: Path) -> dict[str, int]:
    """SHA-1 (40 hex en minuscules) vers taille, une ligne JSON par ressource."""
    index: dict[str, int] = {}
    try:
        lignes = chemin.read_text(encoding="utf-8").splitlines()
    except OSError as erreur:
        raise RefusError(f"index du magasin illisible: {chemin}") from erreur
    for numero, ligne in enumerate(lignes, start=1):
        try:
            entree = json.loads(ligne)
            sha1, taille = entree["sha1"], entree["taille"]
        except (ValueError, KeyError, TypeError) as erreur:
            raise RefusError(f"index du magasin, ligne {numero} illisible") from erreur
        if (
            not isinstance(sha1, str)
            or len(sha1) != 40
            or sha1.strip("0123456789abcdef")
            or not isinstance(taille, int)
            or taille < 0
        ):
            raise RefusError(f"index du magasin, ligne {numero}: {sha1!r} {taille!r}")
        if sha1 in index:
            raise RefusError(f"index du magasin, ligne {numero}: {sha1} en double")
        index[sha1] = taille
    if not index:
        raise RefusError("index du magasin vide")
    return index


def fichiers_du_magasin(racine: Path) -> dict[tuple[str, ...], int]:
    """Chaque fichier sous `racine`, par chemin relatif, avec sa taille. Un lien est refusé."""
    trouves = {}
    for courant, dossiers, noms in os.walk(racine):
        for nom in (*dossiers, *noms):
            chemin = Path(courant) / nom
            lu = os.lstat(chemin)
            if stat.S_ISLNK(lu.st_mode):
                raise RefusError(f"lien dans le magasin: {chemin}")
            if not stat.S_ISDIR(lu.st_mode):
                if not stat.S_ISREG(lu.st_mode):
                    raise RefusError(f"{chemin} n'est pas un fichier ordinaire")
                trouves[chemin.relative_to(racine).parts] = lu.st_size
    return trouves


def ecarts_magasin(trouves: dict[tuple[str, ...], int], index: dict[str, int]) -> list[str]:
    attendus = {chemin_dans_le_magasin(sha1): taille for sha1, taille in index.items()}
    ecarts = [f"en trop: {'/'.join(c)}" for c in sorted(trouves.keys() - attendus.keys())]
    ecarts += [f"absent: {'/'.join(c)}" for c in sorted(attendus.keys() - trouves.keys())]
    ecarts += [
        f"taille de {'/'.join(c)}: {trouves[c]} au lieu de {attendus[c]}"
        for c in sorted(trouves.keys() & attendus.keys())
        if trouves[c] != attendus[c]
    ]
    return ecarts


def sha1_de(chemin: Path) -> tuple[str, int]:
    somme = hashlib.sha1(usedforsecurity=False)
    taille = 0
    fd = os.open(chemin, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with open(fd, "rb") as fichier:
        while bloc := fichier.read(1 << 20):
            somme.update(bloc)
            taille += len(bloc)
    return somme.hexdigest(), taille


def relire_magasin(racine: Path, index: dict[str, int]) -> None:
    for sha1 in index:
        lu, _taille = sha1_de(racine.joinpath(*chemin_dans_le_magasin(sha1)))
        if lu != sha1:
            raise RefusError(f"{sha1} du magasin a le SHA-1 {lu}")


def place_necessaire(index: dict[str, int], bloc: int) -> int:
    """Les blocs que les fichiers occuperont, pas leurs octets: 145 742 fichiers, un bloc
    entamé chacun en moyenne, pèsent jusqu'à 600 Mo de plus que leur somme sur des blocs de
    4 Kio."""
    return sum(-(-taille // bloc) * bloc for taille in index.values())


def copier_magasin(source: Path, destination: Path, index: dict[str, int]) -> int:
    """Le magasin entier dans `destination`, ou rien: chaque fichier passe par un SHA-1 calculé
    pendant la copie et comparé à son nom et à l'index, dans un dossier provisoire que le
    renommage final rend visible d'un coup. Rend le nombre de fichiers copiés."""
    if ecarts := ecarts_magasin(fichiers_du_magasin(source), index):
        raise RefusError(f"le magasin source ne suit pas son index: {'; '.join(ecarts[:5])}")
    provisoire = destination.with_name(destination.name + ".partiel")
    if os.path.lexists(provisoire):
        shutil.rmtree(provisoire)
    disque = os.statvfs(destination.parent)
    if place_necessaire(index, disque.f_frsize) > disque.f_bavail * disque.f_frsize:
        raise RefusError(f"pas assez de place pour le magasin sous {destination.parent}")
    dossier(provisoire)
    faits: set[tuple[str, ...]] = set()
    try:
        for sha1, taille in index.items():
            parties = chemin_dans_le_magasin(sha1)
            for profondeur in range(1, 4):
                if parties[:profondeur] not in faits:
                    dossier(provisoire.joinpath(*parties[:profondeur]))
                    faits.add(parties[:profondeur])
            somme = hashlib.sha1(usedforsecurity=False)
            lus = 0
            fd = os.open(source.joinpath(*parties), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
            cible = provisoire.joinpath(*parties)
            with (
                open(fd, "rb") as entree,
                services.ouvrir_neuf(cible.parent, sha1, 0o400) as sortie,
            ):
                while bloc := entree.read(1 << 20):
                    somme.update(bloc)
                    lus += len(bloc)
                    sortie.write(bloc)
            if somme.hexdigest() != sha1 or lus != taille:
                raise RefusError(f"{'/'.join(parties)}: SHA-1 {somme.hexdigest()}, {lus} octets")
        os.rename(provisoire, destination)
    except BaseException:
        shutil.rmtree(provisoire, ignore_errors=True)
        raise
    return len(index)


# --- Les étapes -----------------------------------------------------------------------------


def images_absentes(lancer: Executer) -> list[str]:
    absentes = []
    for image in services.IMAGES.values():
        fini = lancer(["docker", "image", "inspect", "--format", "{{.Id}}", image], 60)
        if fini.returncode != 0:
            absentes.append(image)
    return absentes


def dossiers(r: Racines) -> None:
    """Spec 3.4. Tout tourne sous le compte de la machine, conteneurs compris (`--user`): 700
    suffit à chacun et ferme le reste."""
    for chemin in (
        r.etat,
        *(r.etat / nom for nom in ("postgres", "refresh", "rpcn", "sauvegarde", "journaux")),
        r.config,
        r.config / "comptes",
        r.figes,
        *(r.figes / nom for nom in ("rpcn", "correctif", "modeles")),
    ):
        dossier(chemin)


def ecrire_secrets(r: Racines) -> str:
    """Le mot de passe de PostgreSQL, tiré une fois."""
    chemin = r.config / services.MOT_DE_PASSE_POSTGRES
    if lire_fichier(chemin) is None:
        ecrire(chemin, secrets.token_hex(32).encode())
        return "écrit"
    if stat.S_IMODE(os.lstat(chemin).st_mode) != 0o600:
        raise RefusError(f"{chemin} n'est pas en 600")
    return "déjà là"


def rpcn(r: Racines, lus: dict[str, bytes], empreintes: dict[str, str]) -> None:
    poser(r.figes / "rpcn" / "rpcn", lus["rpcn"], 0o500)
    for nom in FICHIERS_RPCN_ETAT:
        # RPCN travaille dans ce dossier: un .cfg déjà là reste le sien, sauf les deux réglages
        # que la proposition fixe (`rpcn.cfg` de la release: courriels et tickets non signés).
        chemin = r.etat / "rpcn" / nom
        present = lire_fichier(chemin)
        if present is None:
            ecrire(chemin, lus[nom])
        elif nom == "rpcn.cfg":
            lignes = present.decode("utf-8", "replace").splitlines()
            if "EmailUrl=" not in lignes or "SignTickets=false" not in lignes:
                raise RefusError(f"{chemin}: EmailUrl doit rester vide et SignTickets à false")
    poser(
        r.figes / "rpcn" / "empreintes.json",
        (
            json.dumps({"archive": services.RPCN_ARCHIVE_SHA256, **empreintes}, indent=2) + "\n"
        ).encode(),
        0o400,
    )


def certificat(r: Racines, lancer: Executer, utilisateur: str) -> str:
    """`rpcn --cert-gen`, une fois, sans réseau: RPCS3 ne vérifie pas ce certificat
    (`rpcn.txt:7`), il chiffre seulement."""
    presents = [nom for nom in services.CERTIFICAT_RPCN if os.path.lexists(r.etat / "rpcn" / nom)]
    if len(presents) == 2:
        return "déjà là"
    if presents:
        raise RefusError(f"{r.etat / 'rpcn'}: {presents[0]} sans l'autre moitié du certificat")
    fini = lancer(
        [
            "docker",
            "run",
            "--rm",
            f"--name=nel3ab-lbp-certificat-{os.getpid()}",
            f"--label={services.ETIQUETTE}=preparation",
            "--pull=never",
            "--network=none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            f"--user={utilisateur}",
            "--pids-limit=64",
            "--memory=256m",
            "--workdir=/rpcn",
            f"--volume={r.etat / 'rpcn'}:/rpcn",
            f"--volume={r.figes / 'rpcn' / 'rpcn'}:/opt/rpcn/rpcn:ro",
            "--entrypoint=/opt/rpcn/rpcn",
            services.IMAGES["python"],
            "--cert-gen",
        ],
        300,
    )
    if fini.returncode != 0:
        raise RefusError(f"rpcn --cert-gen a échoué ({fini.returncode}): {fini.stderr.strip()}")
    for nom in services.CERTIFICAT_RPCN:
        if lire_fichier(r.etat / "rpcn" / nom) is None:
            raise RefusError(f"rpcn --cert-gen n'a pas écrit {nom}")
    os.chmod(r.etat / "rpcn" / "key.pem", 0o600, follow_symlinks=False)
    return "écrit"


def refresh(r: Racines) -> None:
    """Les réglages du labo serveur (`serveur/refresh/data`), l'adresse de production, et les
    décisions 3 et 10 (`services.REGLAGES_REFRESH`)."""
    mot_de_passe = lire_fichier(r.config / services.MOT_DE_PASSE_POSTGRES)
    if mot_de_passe is None:
        raise RefusError("le mot de passe de PostgreSQL manque")
    donnees = r.etat / "refresh"
    poser_json(
        donnees / "bunkum.json",
        {
            "Version": 4,
            "ExternalUrl": services.URL_REFRESH,
            "ListenHost": "0.0.0.0",  # dans son conteneur, joignable par ses deux réseaux internes
            "ListenPort": services.PORT_REFRESH,
            "ThreadCount": 4,
            "UseForwardedIp": False,
        },
    )
    poser_json(
        donnees / "refreshGameServer.json",
        {
            "Version": 26,
            "LicenseText": LICENCE,
            "PermitRpcnLogin": True,
            "PermitWebLogin": True,
            "PermitAllLogins": True,
            "RequiredPatchworkMinorVersion": 0,
            "RequireGameLoginToRegister": False,
            "InstanceName": "nel3ab",
            "InstanceDescription": "Serveur LittleBigPlanet local de nel3ab, sans Internet",
            "WebExternalUrl": services.URL_REFRESH,
            "GameConfigStorageUrl": f"{services.URL_REFRESH}/lbp",
            **services.REGLAGES_REFRESH,
        },
    )
    poser_json(
        donnees / "dry.json",
        {"Version": 1, "Enabled": True, "Location": "/var/dry/", "UseFolderNames": True},
    )
    # Coupées par défaut dans le code (IntegrationConfig.cs:20-63): écrites pour que le fichier
    # le dise, sans les valeurs d'exemple du labo.
    poser_json(
        donnees / "integrations.json",
        {
            "Version": 8,
            "SmtpEnabled": False,
            "DiscordWebhookEnabled": False,
            "DiscordStaffWebhookEnabled": False,
            "AipiEnabled": False,
            "PresenceEnabled": False,
        },
    )
    poser_json(
        donnees / "db.json",
        {
            "Version": 1,
            "ConnectionString": (
                f"Database={services.BASE_SQL};Username={services.BASE_SQL};"
                f"Password={mot_de_passe.decode()};Host={services.ADRESSE_POSTGRES};"
                f"Port={services.PORT_POSTGRES}"
            ),
            "PreferConnectionStringEnvironmentVariable": False,
        },
    )


def correctif(r: Racines, labo: bytes, configuration: bytes) -> dict[str, str]:
    production = correctif_de_production(labo)
    figes = r.figes / "correctif"
    present = lire_fichier(figes / NOMS_CORRECTIF[0])
    if present is not None and (
        ecarts := ecarts_correctif(labo, present, services.ADRESSE_REFRESH)
    ):
        raise RefusError(f"{figes / NOMS_CORRECTIF[0]} ne vient pas du labo: {'; '.join(ecarts)}")
    poser(figes / NOMS_CORRECTIF[0], production, 0o400)
    poser(figes / NOMS_CORRECTIF[1], configuration, 0o400)
    return {NOMS_CORRECTIF[0]: sha256(production), NOMS_CORRECTIF[1]: sha256(configuration)}


def configuration_lbp(r: Racines, empreintes_correctif: dict[str, str]) -> dict:
    """`lbp.json` tel que la spec 3.2 le décrit: chemins absolus."""
    return {
        "reseau": services.JEU.nom,
        "porteur": services.IMAGES["busybox"],
        "rpcn": services.ADRESSE_RPCN,
        "correctif": empreintes_correctif,
        "dossier_correctif": str(r.figes / "correctif"),
        "modeles": str(r.figes / "modeles"),
        "comptes": str(r.config / "comptes"),
    }


def commande_des_services(depot: Path, action: str) -> list[str]:
    """`python3 -m moteurs.rpcs3.lbp.services <action>` depuis la racine de `depot`, comme
    l'unité le lance: l'outil qui l'exécute peut tourner d'un autre dossier."""
    return [
        "/usr/bin/env",
        f"--chdir={depot}",
        "/usr/bin/python3",
        "-B",
        "-m",
        "moteurs.rpcs3.lbp.services",
        action,
    ]


def configuration_outils(r: Racines, utilisateur: str, depot: Path = services.DEPOT) -> dict:
    """`outils.json`, ce que `commun.lire_config` exige, et rien d'autre."""
    return {
        "relais": commun.argv_relais_docker(
            services.IMAGES["python"],
            services.JEU.nom,
            services.URL_REFRESH,
            services.ADRESSE_RPCN,
            depot,
            utilisateur=utilisateur,
        ),
        "refresh_cli": services.argv_refresh_cli(r, utilisateur),
        "redemarrer_refresh": commande_des_services(depot, "redemarrer-refresh"),
        "comptes": str(r.config / "comptes"),
        "personnes": str(r.etat.parent / PERSONNES),
        "tailscaled": str(comptes.TAILSCALED),
        "import": {
            **{
                cle: commande_des_services(depot, action)
                for cle, action in COMMANDES_IMPORT.items()
            },
            commun.VERROU_IMPORT: str(r.etat / services.VERROU),
        },
    }


def lbp_json(r: Racines, voulu: dict) -> str:
    return poser_configuration(r.config / "lbp.json", voulu)


def cles_differentes(present: object, voulu: dict) -> str:
    """Les clés de premier niveau de `present` et `voulu` qui diffèrent, par leur nom
    seul: jamais une valeur (outils.json porte des chemins, lbp.json peut porter ce qu'on
    n'affiche pas). Un nom hors de NOM_DE_CLE, lu dans un fichier qu'un autre a écrit, n'est
    pas recopié."""
    if not isinstance(present, dict):
        return "pas un objet JSON"
    absente = object()
    differentes = [
        cle
        for cle in present.keys() | voulu.keys()
        if present.get(cle, absente) != voulu.get(cle, absente)
    ]
    noms = sorted(cle for cle in differentes if NOM_DE_CLE.fullmatch(cle))
    if len(noms) < len(differentes):
        noms.append("(une clé hors forme)")
    return "clés qui diffèrent: " + ", ".join(noms)


def poser_configuration(chemin: Path, voulu: dict) -> str:
    """Écrit `voulu` s'il manque; présent, il doit être le même: un fichier qu'un autre a
    changé, ou qu'une version précédente a écrit, est dit, jamais réécrit (labo final bis
    du 7 décembre 2026: un outils.json d'avant bloquait la mise à jour sans dire quoi). Le
    refus nomme les clés qui diffèrent et le remède; preparer reste le seul écrivain."""
    lu = lire_fichier(chemin)
    if lu is None:
        ecrire(chemin, (json.dumps(voulu, indent=2) + "\n").encode())
        return "écrit"
    try:
        present = json.loads(lu)
    except ValueError as erreur:
        raise RefusError(f"{chemin} n'est pas du JSON") from erreur
    if present != voulu:
        raise RefusError(
            f"{chemin} existe avec un autre contenu ({cles_differentes(present, voulu)}): "
            "retirer ce fichier, puis relancer preparer, qui l'écrit"
        )
    return "déjà là"


class Entrees:
    """Les sources de la préparation, vérifiées avant toute écriture."""

    def __init__(
        self,
        archive_rpcn: Path,
        correctif_labo: Path,
        config_correctif: Path,
        magasin: Path,
        index: Path,
        empreintes: dict | None = None,
    ):
        attendu = {
            "archive": services.RPCN_ARCHIVE_SHA256,
            "fichiers": services.RPCN_FICHIERS,
            "correctif": CORRECTIF_LABO_SHA256,
            "config": CONFIG_CORRECTIF_SHA256,
            **(empreintes or {}),
        }
        self.empreintes_rpcn = dict(attendu["fichiers"])
        self.rpcn = lire_archive_rpcn(archive_rpcn, attendu["archive"], attendu["fichiers"])
        self.correctif = lire_entree(correctif_labo, attendu["correctif"], "le correctif du labo")
        self.config = lire_entree(
            config_correctif, attendu["config"], "la configuration du correctif"
        )
        if not magasin.is_dir() or magasin.is_symlink():
            raise RefusError(f"magasin absent: {magasin}")
        self.magasin = magasin
        self.index = lire_index(index)


def preparer(
    r: Racines,
    entrees: Entrees,
    lancer: Executer = executer,
    utilisateur: str | None = None,
    relire: bool = False,
    depot: Path = services.DEPOT,
) -> None:
    if absentes := images_absentes(lancer):
        raise RefusError(
            "images absentes, à tirer par empreinte ou, pour notre Refresh, à reconstruire: "
            + "; ".join(
                f"{image}: {services.CONSTRUIRE_REFRESH}"
                if image == services.IMAGES["refresh"]
                else f"docker pull {image}"
                for image in absentes
            )
        )
    dossiers(r)
    dire({"secrets": {"postgres": ecrire_secrets(r)}})
    rpcn(r, entrees.rpcn, entrees.empreintes_rpcn)
    dire({"rpcn": "vérifié", "certificat": certificat(r, lancer, utilisateur or services.compte())})
    empreintes = correctif(r, entrees.correctif, entrees.config)
    dire({"correctif": empreintes})
    refresh(r)
    dire({"lbp.json": lbp_json(r, configuration_lbp(r, empreintes))})
    outils = configuration_outils(r, utilisateur or services.compte(), depot)
    dire({OUTILS: poser_configuration(r.config / OUTILS, outils)})
    destination = r.etat / MAGASIN
    if os.path.lexists(destination):
        if destination.is_symlink() or not destination.is_dir():
            raise RefusError(f"{destination} n'est pas un dossier")
        if ecarts := ecarts_magasin(fichiers_du_magasin(destination), entrees.index):
            raise RefusError(f"le magasin installé ne suit pas l'index: {'; '.join(ecarts[:5])}")
        if relire:
            relire_magasin(destination, entrees.index)
        dire({"magasin": "déjà là, relu" if relire else "déjà là", "fichiers": len(entrees.index)})
    else:
        dire(
            {
                "magasin": "copié",
                "fichiers": copier_magasin(entrees.magasin, destination, entrees.index),
            }
        )


def principal(arguments: list[str], maison: Path | None = None, lancer: Executer = executer) -> int:
    lecteur = argparse.ArgumentParser(prog="python3 -m moteurs.rpcs3.lbp.preparer")
    lecteur.add_argument("--rpcn", type=Path, required=True)
    lecteur.add_argument("--correctif-labo", type=Path, required=True)
    lecteur.add_argument("--config-correctif", type=Path, required=True)
    lecteur.add_argument("--magasin", type=Path, required=True)
    lecteur.add_argument("--index", type=Path, required=True)
    lecteur.add_argument("--relire-magasin", action="store_true")
    lu = lecteur.parse_args(arguments)
    try:
        entrees = Entrees(lu.rpcn, lu.correctif_labo, lu.config_correctif, lu.magasin, lu.index)
        preparer(services.racines(maison or Path.home()), entrees, lancer, relire=lu.relire_magasin)
    except RefusError as refus:
        sys.stderr.write(f"préparation refusée: {refus}\n")
        return REFUS
    return 0


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:]))
