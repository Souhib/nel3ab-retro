"""Les services LittleBigPlanet de la machine: PostgreSQL, Refresh et RPCN, deux réseaux internes.

    /usr/bin/python3 -B -m moteurs.rpcs3.lbp.services demarrer
    /usr/bin/python3 -B -m moteurs.rpcs3.lbp.services arreter
    /usr/bin/python3 -B -m moteurs.rpcs3.lbp.services sauvegarder
    /usr/bin/python3 -B -m moteurs.rpcs3.lbp.services redemarrer-refresh
    /usr/bin/python3 -B -m moteurs.rpcs3.lbp.services import-verifier
    /usr/bin/python3 -B -m moteurs.rpcs3.lbp.services import-demarrer
    /usr/bin/python3 -B -m moteurs.rpcs3.lbp.services import-redemarrer-refresh
    /usr/bin/python3 -B -m moteurs.rpcs3.lbp.services import-arreter

Lancé par l'unité `deploy/nel3ab-lbp.service`, au démarrage de la machine (décision 2 du
propriétaire, 7 décembre 2026), jamais par une salle: des conteneurs partagés survivraient à la
salle qui les a lancés, et `stop_orphans` les arrêterait au départ suivant.

`demarrer`, dans cet ordre:

1. Vérifie la préparation, avant toute commande Docker: les dossiers et fichiers que
   `preparer.py` écrit, le binaire de RPCN à son empreinte, et les réglages de Refresh qui
   portent une décision (lecture seule, Dive In coupé, inscription fermée...). Un réglage
   changé à la main refuse le départ au lieu d'ouvrir le serveur.
2. Refuse si un des trois services tourne déjà: `arreter` d'abord.
3. Vérifie ou crée les deux réseaux, `--internal` avec la passerelle en mode `isolated`
   (spec 3.4), et refuse un réseau qui existe avec d'autres options, ou un sous-réseau que
   l'hôte route déjà (`ip route`, toutes les tables). Sans adresse côté hôte, un réseau isolé
   n'a aucune route: une route vers ces sous-réseaux est donc étrangère.
4. Retire les conteneurs arrêtés d'un départ précédent, après avoir gardé leur journal.
5. Lance PostgreSQL et attend qu'il réponde, puis Refresh (sur les deux réseaux), puis RPCN,
   puis attend que Refresh réponde en HTTP et que RPCN accepte une connexion, depuis une
   sonde posée sur le réseau du jeu: c'est le chemin qu'un moteur prendra.
6. Lance la synchronisation des comptes (`python3 -m moteurs.rpcs3.lbp.comptes
   synchroniser`, chantier Outils), en sous-processus, depuis la racine du dépôt.

Un service qui ne part pas ou ne répond pas arrête ce qui a été lancé, en gardant les journaux.

`arreter` arrête Refresh puis RPCN, écrit une copie `pg_dump` de la base dans `sauvegarde/`
(décision 9: la copie NAS prend cette copie, jamais les fichiers vivants de PostgreSQL), puis
arrête PostgreSQL. Chaque conteneur arrêté laisse son journal dans `journaux/` avant d'être
retiré: ce qu'un service a dit doit survivre au départ suivant. Il retire enfin le réseau du jeu
(`retirer_le_reseau_du_jeu`): une salle qui part pendant que les services sont arrêtés manque
alors la condition 4 de l'adaptateur et part hors ligne d'elle-même, au lieu de chercher RPCN à
une adresse muette. `demarrer` le recrée.

`redemarrer-refresh` redémarre le seul Refresh de l'unité, sous le verrou commun, puis attend
que la sonde le joigne. Chaque ligne de commande de Refresh (`--new-user` de la synchronisation
des comptes) crée son propre travailleur de fond et efface les autres: le Refresh qui tourne
cesse alors son travail de fond jusqu'à son redémarrage (labo final du 7 décembre 2026). La
synchronisation l'appelle, par `outils.json`, dès qu'elle a lancé une ligne de commande.

`sauvegarder` écrit la même copie `pg_dump` sans rien arrêter, avec les mêmes contrôles et la
même rétention qu'à l'arrêt: la copie NAS (`tools/abri.sh`) l'appelle avant chaque passage
tant que l'unité tourne, pour emporter une base de moins d'une heure et pas seulement celle du
dernier arrêt. pg_dump lit un instantané cohérent pendant que Refresh écrit.

Les trois commandes `import-*` sont celles de l'import des niveaux (`importer.py`, proposition
3.9), qu'`outils.json` nomme (`preparer.py`, son seul écrivain). L'import tourne AVANT l'unité,
avec ses propres conteneurs: PostgreSQL et Refresh, mêmes images, mêmes options, mêmes dossiers
de production et mêmes réseaux que ceux de `demarrer`, sous les noms `nel3ab-lbp-import-*` et
l'étiquette `import`. Ils prennent les mêmes adresses fixes: l'outil d'import parle à Refresh
en 10.213.62.11, et Refresh à PostgreSQL en 10.213.63.10 (`db.json`). RPCN n'y est pas: l'import
n'en a pas besoin. `import-verifier`, le premier geste de l'import, et `import-demarrer`
refusent tant qu'un service de l'unité tourne (une ligne de commande de Refresh remplacerait le
travailleur de fond du Refresh de l'unité; deux PostgreSQL sur le même dossier de données), et
`demarrer` refuse tant qu'un conteneur de l'import tourne. L'outil d'import tient le verrou
commun de ce contrôle à sa fin et le passe à ses commandes (VARIABLE_VERROU): l'unité ne peut
pas partir pendant l'import. `import-redemarrer-refresh` redémarre le Refresh de l'import,
dont le limiteur de publications vit en mémoire; `import-arreter` arrête les deux, garde leurs
journaux et retire le réseau du jeu comme `arreter`. Pendant l'import, ce réseau existe et
RPCN n'y est pas: une salle LittleBigPlanet qui part à ce moment passe la condition 4.

Notre Refresh (ADR D84): l'image de Refresh est la nôtre, construite par `refresh/construire.py`
sur l'image officielle v3.7.2, avec les chiffres de l'archive 2023 ajoutés aux statistiques des
niveaux. `demarrer` et `import-demarrer` vérifient, avant tout conteneur, qu'elle est là et
qu'elle porte nos étiquettes (ETIQUETTES_REFRESH): sinon un refus (10) qui dit le remède entier
(CONSTRUIRE_REFRESH: la reconstruire depuis un worktree, puis reporter son nouvel identifiant
dans IMAGES par un commit fusionné). Le Refresh de l'unité, et lui seul, reçoit le fichier des
chiffres (CHIFFRES, écrit par `importer.py chiffres`, son seul écrivain) en lecture seule, et la
variable qui le nomme; `demarrer` refuse avant Docker, avec la cause, s'il manque ou si Refresh
le refuserait (`lire_chiffres`, les règles de la retouche). Le Refresh de l'import et la ligne
de commande ne le reçoivent pas: l'import publie avant que le fichier existe (il se tire de son
reçu), et leur Refresh se comporte alors comme l'amont. Les statistiques qu'il
recalcule portent la version de l'amont; le Refresh de l'unité, qui attend celle du fichier,
recalcule ensuite chaque niveau une fois.

Chaque conteneur: `--cap-drop=ALL`, `no-new-privileges`, le compte de la machine, une limite
de processus et de mémoire, aucun port publié, l'image par empreinte et `--pull=never`: le
démarrage de la machine ne tire rien d'Internet. Aucun secret sur une ligne de commande: le mot
de passe de PostgreSQL passe par un fichier monté (`POSTGRES_PASSWORD_FILE`), et Refresh le lit
dans son `db.json`, écrit par la préparation.

Codes de sortie: 0 en marche; 10 refusé avant tout conteneur (le message dit pourquoi); 11 un
service n'a pas démarré ou n'a pas répondu (ce qui était lancé est arrêté), ou une étape de
l'arrêt a échoué; 12 les services tournent mais la synchronisation des comptes a échoué (l'unité
le compte comme un succès, `SuccessExitStatus=12`: les comptes déjà créés se connectent). Aucun
ne recouvre le 1 d'une exception de python3, ni le 2 d'une erreur d'arguments.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import ipaddress
import json
import os
import re
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import IO, NamedTuple

from moteurs.rpcs3.lbp import signaux

#: La racine du dépôt: la synchronisation des comptes s'y lance avec `-m`.
DEPOT = Path(__file__).resolve().parents[3]

REFUS, ECHEC, SANS_COMPTES = 10, 11, 12

#: Les images, par empreinte (labo serveur du 6 décembre 2026, `serveur/plans/images.txt`,
#: tirées par empreinte à 07:35 UTC). RPCN tourne dans l'image python: son binaire de la
#: release n'est lié qu'à la libc (`serveur/rapport.md:48`). Refresh est le nôtre (ADR D84),
#: construit sur cette machine et désigné par son identifiant, que `refresh/manifeste.json`
#: note: aucun registre ne le sert.
IMAGES = {
    "postgres": "postgres@sha256:266d3c257594e195b309ae9d1805e54c788f1d7b375f56bf6c367aac6c917e7b",
    "refresh": "sha256:6effa4f86126fb134a5f52f269f5887e803c17b2c4d964edd3dc932ff9f7980c",
    "python": "python@sha256:51dafde81dbdb6ebde285137a295cf18a47ca95234fe388a343719cb97305b3d",
    "busybox": "busybox@sha256:dc2d74b28e4cf8984fa52af1f39bc7c3d9c73760b41a74d629f5d11b1ab28616",
}

#: RPCN 1.12.1: l'archive de la release (empreinte publiée par GitHub, égale à celle du labo,
#: `serveur/sources/rpcn-linux.tar.gz.sha256`) et chacun de ses fichiers, mesurés le
#: 6 décembre 2026 en lisant l'archive. Les copies du labo serveur sont identiques.
RPCN_ARCHIVE_SHA256 = "73073d186f6a8597b7112e168712b578afcc1ed69906ffba948bb0743d4b2bb6"
RPCN_FICHIERS = {
    "rpcn": "e18fef271a44c8e92dacfa97b784c91c3e17b263786130d969bd6bcd84336b87",
    "rpcn.cfg": "60d008b9064c674583cb3a26372aae8d80c3f657261c157907854b12992614cb",
    "servers.cfg": "d11961554cd35dee374a6af2ecfbe5b0601e5da98f4beac535971b27c05d3d8a",
    "scoreboards.cfg": "f759d9b055ee6e9e668a51f4a7b472e1e28ebdf767f7598b675cc28736eae26b",
    "server_redirs.cfg": "147e747507ad8b6b37fa4d14428634a66e52c417bd0dc94c85434fcc388ea9e7",
}


#: Ce que notre image de Refresh porte (`refresh/Dockerfile`, `construire.py`): la recette, le
#: SHA-256 de la retouche et celui de l'archive de la source. Un essai exige que ces valeurs soient
#: celles du manifeste et du fichier de la retouche.
ETIQUETTES_REFRESH = {
    "nel3ab.refresh.recette": "v3.7.2-archive.1",
    "nel3ab.refresh.correctif": "5dd57ba121176d261999036171a3a7ecc261e6680ecc7ce0d6cf98db3d25e5a6",
    "nel3ab.refresh.source": "7ce940cdab7c2d25184dbdad72bee34b113f777248742df55fb81e025220697a",
}
#: Le remède entier, dit par chaque refus: une image reconstruite a un autre identifiant, que
#: seul un commit reporte ici, et `construire.py` refuse d'écrire son manifeste dans l'arbre
#: principal (celui des services, qui ne change que par une fusion). Et les trois façons de
#: perdre l'image: `docker image prune -a`, une réinstallation de Docker, et, vue le 7 décembre
#: 2026, une reconstruction qui lui prenait son étiquette (`construire.py` en donne une neuve à
#: chaque construction depuis).
CONSTRUIRE_REFRESH = (
    "la reconstruire depuis un worktree, `/usr/bin/python3 -B -m "
    "moteurs.rpcs3.lbp.refresh.construire --archive <archive de la révision 4060ec45> --travail "
    "<dossier>`, puis reporter l'identifiant de `refresh/manifeste.json` dans "
    '`IMAGES["refresh"]` de `services.py`, commiter les deux et fusionner par `git merge '
    "--ff-only` (ADR D84): une image reconstruite a un autre identifiant. Elle se perd par "
    "`docker image prune -a`, une réinstallation de Docker, ou (avant que chaque construction "
    "ait la sienne) une reconstruction qui lui prenait son étiquette"
)

#: Les chiffres de l'archive 2023 que notre Refresh ajoute aux siens (ADR D84), rangés par la
#: racine de chaque niveau: écrits dans le dossier figé par `importer.py chiffres`, leur seul
#: écrivain, et montés en lecture seule dans le seul Refresh de l'unité.
CHIFFRES = "chiffres-archive.json"
CHIFFRES_DEDANS = "/refresh/chiffres-archive.json"
#: `ArchiveLevelStatistics.EnvironmentVariable` et `.Format` de la retouche.
VARIABLE_CHIFFRES = "NEL3AB_ARCHIVE_STATISTICS"
FORMAT_CHIFFRES = "nel3ab-refresh-archive-statistics/1"
#: Les bornes et les champs de `ArchiveLevelStatistics` (`MaximumBytes`, `MaxDepth`, `Fields`):
#: `lire_chiffres` refuse ce que Refresh refuserait, avant Docker.
CHIFFRES_OCTETS_MAX = 64 * 1024 * 1024
CHIFFRES_PROFONDEUR_MAX = 8
#: Le plus grand compte que Refresh range (un `int` de C#).
COMPTE_MAX = 2**31 - 1
CHAMPS_COMPTES = ("hearts", "plays", "uniquePlays", "completions", "yay", "boo")
CHAMP_ETOILES = "lbp1StarRating"
RACINE = re.compile(r"[0-9a-f]{40}")


class Reseau(NamedTuple):
    nom: str
    sous_reseau: str
    #: Les adresses que Docker donne lui-même: la moitié haute, pour qu'aucune ne prenne
    #: l'adresse fixe d'un service (FIXES).
    plage: str | None


#: Spec 3.4. Les labos gardent 10.213.61.0/24: le correctif y écrit l'adresse du labo.
#: Les porteurs des salles, la sonde et le relais des outils y prennent une adresse.
JEU = Reseau("nel3ab-lbp-jeu", "10.213.62.0/24", "10.213.62.128/25")
#: PostgreSQL et Refresh seulement: un moteur compromis n'a pas à joindre la base. La
#: ligne de commande de Refresh des outils (`refresh_cli` d'outils.json) y part le temps d'une
#: commande, PostgreSQL arrêté ou non: sans plage, Docker lui donnerait la première adresse
#: libre, et un départ de PostgreSQL (.10) ou de Refresh (.11) qui suivrait échouerait sur
#: « Address already in use ».
BASE = Reseau("nel3ab-lbp-base", "10.213.63.0/24", "10.213.63.128/25")
RESEAUX = (JEU, BASE)
#: La seule option de pilote: la passerelle sans adresse côté hôte. Avec `--internal`, c'est
#: ce qui a prouvé au labo qu'aucun paquet ne sort (`serveur/rapport.md:72-94`).
OPTIONS_RESEAU = {"com.docker.network.bridge.gateway_mode_ipv4": "isolated"}

ADRESSE_REFRESH = "10.213.62.11"
ADRESSE_RPCN = "10.213.62.12"
ADRESSE_POSTGRES = "10.213.63.10"
ADRESSE_REFRESH_BASE = "10.213.63.11"
#: Les adresses fixes de chaque réseau: hors de sa plage automatique, dans son sous-réseau.
FIXES = {
    JEU.nom: (ADRESSE_REFRESH, ADRESSE_RPCN),
    BASE.nom: (ADRESSE_POSTGRES, ADRESSE_REFRESH_BASE),
}
PORT_REFRESH = 10061
PORT_RPCN = 31313
PORT_POSTGRES = 5432
URL_REFRESH = f"http://{ADRESSE_REFRESH}:{PORT_REFRESH}"
BASE_SQL = "refresh"

#: L'étiquette de nos conteneurs: `service` pour les trois que `arreter` arrête, `sonde` et
#: `preparation` pour les conteneurs d'un moment, qui partent avec `--rm`.
ETIQUETTE = "nel3ab.lbp"
#: Les états d'un conteneur qui ne tourne plus: retiré au départ suivant, journal gardé.
ARRETES = frozenset({"created", "exited", "dead"})


class Service(NamedTuple):
    nom: str
    #: Les limites du labo serveur (`serveur/outils/service.py:55-108`). Ce sont des plafonds:
    #: la mémoire réellement prise n'a été mesurée par aucun labo (`menus/rapport.md:28`).
    memoire: str
    processus: int
    #: Le délai de `docker stop` avant SIGKILL. Les durées d'arrêt n'ont pas été mesurées.
    arret_s: int


POSTGRES = Service("nel3ab-lbp-postgres", "1g", 256, 60)
REFRESH = Service("nel3ab-lbp-refresh", "3g", 512, 30)
RPCN = Service("nel3ab-lbp-rpcn", "512m", 256, 30)
SERVICES = (POSTGRES, REFRESH, RPCN)
#: Les conteneurs de l'import: les limites des services, leurs propres noms.
IMPORT_POSTGRES = Service("nel3ab-lbp-import-postgres", POSTGRES.memoire, POSTGRES.processus, 60)
IMPORT_REFRESH = Service("nel3ab-lbp-import-refresh", REFRESH.memoire, REFRESH.processus, 30)
#: Les étiquettes `nel3ab.lbp=<rôle>`: les services de l'unité, et ceux de l'import.
UNITE, IMPORT = "service", "import"

#: Au labo, PostgreSQL a répondu 2,2 s après son `docker run`, initdb compris sur un dossier
#: vide (`serveur/journaux/services.jsonl` 07:40:21.165, `pg-complet.log:59` 07:40:23.379).
ATTENTE_POSTGRES_S = 60
#: Refresh écoutait 2 s après son `docker run` (`refresh-complet.log:3`), et 3 s après chacun
#: de ses quatre redémarrages (`redemarrages-refresh.log`). Le départ de RPCN n'est pas daté
#: (son journal n'a pas d'heure): ses comptes ont été créés 38 s après son lancement.
ATTENTE_SONDE_S = 90
#: La taille d'une copie de la base n'est pas mesurée: un plafond, pas une mesure.
COPIE_S = 120
#: La borne de la synchronisation des comptes, redémarrage de Refresh compris. Un plafond:
#: le labo final du 7 décembre 2026 a créé deux comptes en 3 s chacun, et estime un premier
#: passage sur les 23 membres du tailnet à environ 250 s (46 recherches `users/name`, donc
#: une attente de 181 s pour la limite de Refresh, plus 3 s par compte). 300 s l'auraient
#: frôlé; une synchronisation coupée reprend au passage suivant, mais l'unité sort sur 12.
SYNCHRONISATION_S = 600
#: Le délai du retrait du réseau du jeu à l'arrêt: un plafond, pas une mesure.
RETRAIT_RESEAU_S = 60
#: Les copies gardées ici; la copie NAS garde l'historique (`tools/abri.sh`, sa rétention).
COPIES_GARDEES = 5
#: Le journal de Refresh a fait 139 312 octets en 80 minutes de labo, import de 62 niveaux et
#: 14 salles compris (`serveur/journaux/refresh-complet.log`): 3 fichiers de 10 Mo le bornent
#: sans rien perdre d'une soirée.
JOURNAL_DOCKER = ("--log-driver=json-file", "--log-opt=max-size=10m", "--log-opt=max-file=3")

MODULE_COMPTES = "moteurs.rpcs3.lbp.comptes"

#: Les réglages de Refresh qui portent une décision, vérifiés à chaque départ.
#: Les noms sont ceux de `GameServerConfig.cs` (Refresh v3.7.2): `ReadOnlyMode` (:100) et
#: `ReadonlyModeForTrustedUsers` (:102), lus par `GameUserExtensions.IsWriteBlocked` (:8-13);
#: `EnableDiveIn` (:129), lu par `FindRoomMethod.cs:21` et donné au jeu par
#: `MetadataEndpoints.cs:106`.
REGLAGES_REFRESH = {
    # Décision 3: aucune publication. Un administrateur passe toujours (IsWriteBlocked:10).
    "ReadOnlyMode": True,
    # Un utilisateur Trusted écrit encore: c'est le rôle que l'import donne à `archive`
    # pendant l'import, puis lui retire (proposition 3.9).
    "ReadonlyModeForTrustedUsers": False,
    # Décision 10.
    "EnableDiveIn": False,
    "RegistrationEnabled": False,
    "UseTicketVerification": False,
    "PermitPsnLogin": True,
    "EnforcePatchwork": True,
    "RequiredPatchworkMajorVersion": 2,
    "AllowUsersToUseIpAuthentication": False,
    # Sinon Refresh écrit les jetons et l'adresse de chaque connexion dans son journal.
    "PrintAuthenticationData": False,
    # La vérification lit tous les utilisateurs par `/api/v3/users/newest` pour exiger qu'aucun
    # ne garde un rôle (verifier.py); faux, la liste répond 404 (`GameServerConfig.cs:128`,
    # vrai par défaut). Épinglé pour qu'un changement de défaut ne coupe pas ce contrôle.
    "PermitShowingOnlineUsers": True,
}

#: Ce que la préparation écrit et que le départ exige.
FICHIERS_REFRESH = ("bunkum.json", "refreshGameServer.json", "dry.json", "db.json")
FICHIERS_RPCN_ETAT = ("rpcn.cfg", "servers.cfg", "scoreboards.cfg", "server_redirs.cfg")
CERTIFICAT_RPCN = ("cert.pem", "key.pem")
MOT_DE_PASSE_POSTGRES = "postgres-mot-de-passe"

#: La sonde, posée sur le réseau du jeu: Refresh doit répondre `{"success": true}` à
#: `/api/v3/instance` (sans authentification, `InstanceApiEndpoints.cs:44`), puis RPCN accepter
#: une connexion TCP. La bibliothèque standard seulement: elle tourne dans l'image python de RPCN.
SONDE = """
import json, socket, sys, time, urllib.request
url, hote, port, delai = sys.argv[1], sys.argv[2], int(sys.argv[3]), float(sys.argv[4])
fin = time.monotonic() + delai


def refresh():
    with urllib.request.urlopen(url, timeout=2) as reponse:
        return reponse.status == 200 and json.load(reponse).get("success") is True


def rpcn():
    socket.create_connection((hote, port), timeout=2).close()
    return True


for nom, essai, code in (("refresh", refresh, 3), ("rpcn", rpcn, 4)):
    while True:
        try:
            if essai():
                break
        except (OSError, ValueError):
            pass
        if time.monotonic() >= fin:
            print(nom, "ne répond pas", flush=True)
            sys.exit(code)
        time.sleep(1)
    print(nom, "répond", flush=True)
"""


class Racines(NamedTuple):
    #: `~/.local/state/nel3ab/lbp`: postgres, refresh, rpcn, niveaux, sauvegarde, journaux.
    etat: Path
    #: `~/.config/nel3ab/lbp`: les secrets (700, fichiers 600), `lbp.json`, les comptes.
    config: Path
    #: `~/.local/share/nel3ab/lbp`: le binaire de RPCN, le correctif et les modèles, figés.
    figes: Path


def racines(maison: Path) -> Racines:
    return Racines(
        maison / ".local/state/nel3ab/lbp",
        maison / ".config/nel3ab/lbp",
        maison / ".local/share/nel3ab/lbp",
    )


class RefusError(Exception):
    """Un départ refusé avant tout conteneur."""


class EchecError(Exception):
    """Un service qui n'a pas démarré ou n'a pas répondu."""


Executer = Callable[..., subprocess.CompletedProcess]


def executer(
    argv: list[str],
    delai: float | None = None,
    *,
    vers: IO | None = None,
    melange: bool = False,
    herite: bool = False,
    dossier: Path | None = None,
) -> subprocess.CompletedProcess:
    """Un programme, sans shell. `vers`: la sortie dans ce fichier (`melange`: les erreurs
    aussi); `herite`: les sorties de ce processus, pour que le journal de l'unité les garde.
    Un programme introuvable rend 127, comme un shell, au lieu d'une exception."""
    if herite:
        sorties: dict = {}
    elif vers is not None:
        sorties = {"stdout": vers, "stderr": subprocess.STDOUT if melange else subprocess.PIPE}
    else:
        sorties = {"capture_output": True}
    try:
        return subprocess.run(  # noqa: S603 -- programme fixe, tableau d'arguments, aucun shell
            argv, text=True, check=False, timeout=delai, cwd=dossier, **sorties
        )
    except OSError as erreur:
        return subprocess.CompletedProcess(argv, 127, "", str(erreur))
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(argv, 124, "", f"délai de {delai} s dépassé")


def dire(ligne: dict) -> None:
    """Une ligne JSON sur la sortie, que le journal de l'unité garde."""
    sys.stdout.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def empreinte(chemin: Path) -> str:
    somme = hashlib.sha256()
    with open(chemin, "rb") as fichier:
        while bloc := fichier.read(1 << 20):
            somme.update(bloc)
    return somme.hexdigest()


def compte() -> str:
    return f"{os.getuid()}:{os.getgid()}"


# --- La préparation ------------------------------------------------------------------------


def verifier_preparation(r: Racines) -> None:
    """Tout ce que `preparer.py` écrit et que ce départ lit, avant toute commande Docker."""
    manque = [
        str(chemin)
        for chemin in (
            *(r.etat / dossier for dossier in ("postgres", "niveaux", "sauvegarde", "journaux")),
            *(r.etat / "refresh" / nom for nom in FICHIERS_REFRESH),
            *(r.etat / "rpcn" / nom for nom in (*FICHIERS_RPCN_ETAT, *CERTIFICAT_RPCN)),
            r.figes / "rpcn" / "rpcn",
            r.config / MOT_DE_PASSE_POSTGRES,
        )
        if not chemin.exists() or chemin.is_symlink()
    ]
    if manque:
        raise RefusError(f"préparation incomplète, lancer preparer.py: {', '.join(manque)}")
    secret = r.config / MOT_DE_PASSE_POSTGRES
    if stat.S_IMODE(secret.stat().st_mode) != 0o600:
        raise RefusError(f"{secret} doit être en 600")
    binaire = r.figes / "rpcn" / "rpcn"
    if empreinte(binaire) != RPCN_FICHIERS["rpcn"]:
        raise RefusError(f"{binaire} n'est pas le binaire de RPCN 1.12.1")
    if ecarts := ecarts_refresh(r.etat / "refresh" / "refreshGameServer.json"):
        raise RefusError(f"réglages de Refresh changés: {', '.join(ecarts)}")


class ChiffresError(ValueError):
    """Un fichier des chiffres que Refresh refuserait."""


class _Objet(list):
    """Un objet JSON gardé comme la liste de ses paires, doublons compris: Refresh refuse une clé
    en double à la racine et dans un niveau, et l'accepte ailleurs (dans « source »)."""


def _sans_constante(nom: str) -> None:
    raise ChiffresError(f"{nom} n'est pas du JSON")


def _profondeur(valeur: object) -> int:
    if isinstance(valeur, _Objet):
        return 1 + max((_profondeur(v) for _, v in valeur), default=0)
    if isinstance(valeur, list):
        return 1 + max((_profondeur(v) for v in valeur), default=0)
    return 0


def _cles_uniques(objet: _Objet, ou: str) -> dict:
    vus: dict = {}
    for cle, valeur in objet:
        if cle in vus:
            raise ChiffresError(f"{ou}clé « {cle} » en double")
        vus[cle] = valeur
    return vus


def _compte(racine: str, champ: str, valeur: object) -> int:
    # `bool` est un `int` en Python, pas en JSON; un nombre écrit 1.0 ou 1e2 est un `float` ici
    # et Refresh le refuse aussi (`TryGetInt32`).
    if type(valeur) is not int or not 0 <= valeur <= COMPTE_MAX:
        raise ChiffresError(f"{racine}: « {champ} » n'est pas un entier de 0 à {COMPTE_MAX}")
    return valeur


def _etoiles(racine: str, valeur: object) -> float | None:
    if valeur is None:
        return None
    if type(valeur) not in (int, float) or not 1 <= valeur <= 5:
        raise ChiffresError(f"{racine}: « {CHAMP_ETOILES} » n'est ni null ni un nombre de 1 à 5")
    return float(valeur)


def lire_chiffres(octets: bytes) -> dict[str, dict]:
    """Les niveaux d'un fichier des chiffres, par leur racine, avec les règles de
    `ArchiveLevelStatistics.Parse` de la retouche: au plus 64 Mio, du JSON en UTF-8 sans marque
    d'ordre ni commentaire ni virgule finale, au plus 8 niveaux d'imbrication; un objet de clés
    « format » (exactement FORMAT_CHIFFRES), « source » (un objet, facultatif) et « levels »
    (un objet non vide), sans autre clé ni clé en double; chaque racine de 40 chiffres
    hexadécimaux minuscules, une seule fois; chaque niveau un objet des sept champs, sans autre
    ni en double: six entiers de 0 à COMPTE_MAX et `lbp1StarRating`, null ou un nombre de 1 à 5.
    `refresh/vecteurs-chiffres.json` tient les cas que l'essai C# et `test_services.py` jugent
    tous deux. Lève ChiffresError avec la cause."""
    if len(octets) > CHIFFRES_OCTETS_MAX:
        raise ChiffresError(f"dépasse {CHIFFRES_OCTETS_MAX} octets")
    try:
        lu = json.loads(
            octets.decode("utf-8"), object_pairs_hook=_Objet, parse_constant=_sans_constante
        )
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as erreur:
        raise ChiffresError(f"JSON illisible ({erreur})") from erreur
    if _profondeur(lu) > CHIFFRES_PROFONDEUR_MAX:
        raise ChiffresError(f"plus de {CHIFFRES_PROFONDEUR_MAX} niveaux d'imbrication")
    if not isinstance(lu, _Objet):
        raise ChiffresError("le fichier n'est pas un objet JSON")
    haut = _cles_uniques(lu, "")
    if inconnues := sorted(set(haut) - {"format", "source", "levels"}):
        raise ChiffresError(f"clé inconnue « {inconnues[0]} »")
    if "format" in haut and not isinstance(haut["format"], str):
        raise ChiffresError("« format » n'est pas un texte")
    if "source" in haut and not isinstance(haut["source"], _Objet):
        raise ChiffresError("« source » n'est pas un objet")
    if "levels" in haut and not isinstance(haut["levels"], _Objet):
        raise ChiffresError("« levels » n'est pas un objet")
    if haut.get("format") != FORMAT_CHIFFRES:
        raise ChiffresError(
            f"format « {haut.get('format', 'absent')} » au lieu de « {FORMAT_CHIFFRES} »"
        )
    if "levels" not in haut:
        raise ChiffresError("« levels » manque")
    niveaux: dict[str, dict] = {}
    for racine, entree in haut["levels"]:
        if not RACINE.fullmatch(racine):
            raise ChiffresError(
                f"la racine « {racine} » n'est pas un SHA-1 en hexadécimal minuscule"
            )
        if racine in niveaux:
            raise ChiffresError(f"la racine {racine} est en double")
        if not isinstance(entree, _Objet):
            raise ChiffresError(f"{racine} n'est pas un objet")
        champs = _cles_uniques(entree, f"{racine}: ")
        champs_voulus = {*CHAMPS_COMPTES, CHAMP_ETOILES}
        if inconnus := sorted(set(champs) - champs_voulus):
            raise ChiffresError(f"{racine}: clé inconnue « {inconnus[0]} »")
        if manquants := sorted(champs_voulus - set(champs)):
            raise ChiffresError(f"{racine}: « {manquants[0]} » manque")
        niveaux[racine] = {c: _compte(racine, c, champs[c]) for c in CHAMPS_COMPTES}
        niveaux[racine][CHAMP_ETOILES] = _etoiles(racine, champs[CHAMP_ETOILES])
    if not niveaux:
        raise ChiffresError("aucun niveau")
    return niveaux


def verifier_chiffres(r: Racines) -> int:
    """Le fichier des chiffres que le Refresh de l'unité lira, avant toute commande Docker: un
    fichier ordinaire que Refresh accepterait (`lire_chiffres`, les règles de la retouche). Refresh
    refuserait de démarrer sans lui, mais la sonde ne le dirait qu'après 90 s, sous « refresh ne
    répond pas », et la cause ne serait que dans son journal. Rend le nombre de niveaux."""
    chemin = r.figes / CHIFFRES
    remede = "lancer `/usr/bin/python3 -B -m moteurs.rpcs3.lbp.importer chiffres` (ADR D84)"
    if chemin.is_symlink() or not chemin.is_file():
        raise RefusError(f"{chemin} manque: {remede}")
    try:
        niveaux = lire_chiffres(chemin.read_bytes())
    except OSError as erreur:
        raise RefusError(f"{chemin} illisible ({erreur.__class__.__name__}): {remede}") from erreur
    except ChiffresError as erreur:
        raise RefusError(f"{chemin}, que Refresh refuserait: {erreur}; {remede}") from erreur
    return len(niveaux)


def ecarts_refresh(chemin: Path) -> list[str]:
    """Les réglages décidés que ce fichier ne porte pas: un nom par écart, jamais la valeur."""
    try:
        lus = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError) as erreur:
        return [f"{chemin.name} illisible ({erreur.__class__.__name__})"]
    if not isinstance(lus, dict):
        return [f"{chemin.name} n'est pas un objet JSON"]
    return [cle for cle, voulu in REGLAGES_REFRESH.items() if lus.get(cle, None) != voulu]


# --- Docker et les réseaux ------------------------------------------------------------------


def docker_repond(lancer: Executer) -> None:
    fini = lancer(["docker", "version", "--format", "{{.Server.Version}}"], 30)
    if fini.returncode != 0:
        raise RefusError(f"dockerd ne répond pas ({fini.returncode}): {fini.stderr.strip()}")


def verifier_image_refresh(lancer: Executer) -> None:
    """Notre image de Refresh présente, avec nos étiquettes: sinon un refus qui dit comment la
    construire. Le démarrage de la machine ne construit rien (`--pull=never`, aucun registre)."""
    image = IMAGES["refresh"]
    fini = lancer(["docker", "image", "inspect", "--format", "{{json .Config.Labels}}", image], 60)
    if fini.returncode != 0:
        raise RefusError(f"notre image de Refresh {image} est absente: {CONSTRUIRE_REFRESH}")
    try:
        lues = json.loads(fini.stdout) or {}
    except ValueError as erreur:
        raise RefusError(f"étiquettes de {image} illisibles") from erreur
    if ecarts := [cle for cle, voulu in ETIQUETTES_REFRESH.items() if lues.get(cle) != voulu]:
        raise RefusError(
            f"{image} n'est pas notre Refresh: étiquettes {', '.join(ecarts)} différentes; "
            f"{CONSTRUIRE_REFRESH}"
        )


def conteneurs(lancer: Executer, role: str = UNITE) -> dict[str, str]:
    """Nos conteneurs d'un rôle (ceux de l'unité, ou ceux de l'import), présents ou non, et
    leur état (`running`, `exited`...)."""
    fini = lancer(
        [
            "docker",
            "ps",
            "--all",
            "--filter",
            f"label={ETIQUETTE}={role}",
            "--format",
            "{{.Names}}\t{{.State}}",
        ],
        30,
    )
    if fini.returncode != 0:
        raise RefusError(f"docker ps a échoué ({fini.returncode}): {fini.stderr.strip()}")
    vus = {}
    for ligne in fini.stdout.splitlines():
        nom, _, etat = ligne.partition("\t")
        if nom:
            vus[nom] = etat
    return vus


def tournent(presents: dict[str, str]) -> list[str]:
    """Les noms de ceux qui ne sont pas arrêtés."""
    return sorted(nom for nom, etat in presents.items() if etat not in ARRETES)


def premiere_adresse(sous_reseau: str) -> str:
    return str(next(ipaddress.ip_network(sous_reseau).hosts()))


def ecarts_reseau(inspecte: dict, reseau: Reseau) -> list[str]:
    """Ce qui sépare un réseau existant de celui que la spec 3.4 décrit, rien si c'est lui.

    Docker peut noter seul la passerelle qu'il a choisie: elle est admise si c'est la première
    adresse du sous-réseau, son choix par défaut. Toute autre clé de l'IPAM est un écart."""
    ecarts = []
    attendu = {
        "Driver": "bridge",
        "Scope": "local",
        "Internal": True,
        "EnableIPv6": False,
        "Ingress": False,
        "ConfigOnly": False,
        "Options": OPTIONS_RESEAU,
    }
    for cle, voulu in attendu.items():
        lu = inspecte.get(cle, False if voulu is False else None)
        if lu != voulu:
            ecarts.append(f"{cle} vaut {lu!r} au lieu de {voulu!r}")
    ipam = inspecte.get("IPAM") or {}
    if ipam.get("Driver", "default") != "default" or (ipam.get("Options") or {}):
        ecarts.append(f"IPAM {ipam.get('Driver')!r} avec options {ipam.get('Options')!r}")
    voulu_ipam = {"Subnet": reseau.sous_reseau}
    if reseau.plage is not None:
        voulu_ipam["IPRange"] = reseau.plage
    lus = []
    for entree in ipam.get("Config") or []:
        entree = dict(entree)
        if entree.get("Gateway") == premiere_adresse(reseau.sous_reseau):
            del entree["Gateway"]
        lus.append(entree)
    if lus != [voulu_ipam]:
        ecarts.append(f"IPAM.Config vaut {lus!r} au lieu de {[voulu_ipam]!r}")
    return ecarts


def creer_reseau(reseau: Reseau) -> list[str]:
    argv = ["docker", "network", "create", "--driver=bridge", "--internal"]
    argv.append(f"--subnet={reseau.sous_reseau}")
    if reseau.plage is not None:
        argv.append(f"--ip-range={reseau.plage}")
    argv += [f"--opt={cle}={valeur}" for cle, valeur in OPTIONS_RESEAU.items()]
    return [*argv, reseau.nom]


def inspecter_reseau(lancer: Executer, reseau: Reseau) -> dict:
    fini = lancer(["docker", "network", "inspect", reseau.nom], 30)
    if fini.returncode != 0:
        raise RefusError(f"{reseau.nom} illisible ({fini.returncode}): {fini.stderr.strip()}")
    try:
        lu = json.loads(fini.stdout)
    except ValueError as erreur:
        raise RefusError(f"{reseau.nom}: réponse de docker illisible") from erreur
    if not isinstance(lu, list) or len(lu) != 1 or not isinstance(lu[0], dict):
        raise RefusError(f"{reseau.nom}: docker décrit {len(lu)} réseaux")
    return lu[0]


def routes_vers(lancer: Executer, reseau: Reseau) -> list[str]:
    """Les routes de l'hôte, toutes tables, qui couvrent une partie du sous-réseau.

    La route par défaut ne compte pas: elle couvre tout, et ne dit pas qu'un réseau de la
    maison ou un tunnel utilise déjà ces adresses. Une destination illisible refuse le départ
    au lieu d'être sautée: une route qu'on ne sait pas lire peut être celle qui gêne."""
    fini = lancer(["ip", "-json", "-4", "route", "show", "table", "all"], 30)
    if fini.returncode != 0:
        raise RefusError(f"routes de l'hôte illisibles ({fini.returncode}): {fini.stderr.strip()}")
    try:
        routes = json.loads(fini.stdout)
    except ValueError as erreur:
        raise RefusError("routes de l'hôte illisibles: réponse de ip illisible") from erreur
    cible = ipaddress.ip_network(reseau.sous_reseau)
    trouvees = []
    for route in routes:
        destination = route.get("dst", "")
        if destination == "default":
            continue
        try:
            couverte = ipaddress.ip_network(destination, strict=False)
        except ValueError as erreur:
            raise RefusError(f"route de l'hôte illisible: {destination!r}") from erreur
        if couverte.overlaps(cible):
            trouvees.append(
                f"{destination} ({route.get('dev', '?')}, table {route.get('table', 'main')})"
            )
    return trouvees


def assurer_reseau(lancer: Executer, reseau: Reseau, existants: set[str]) -> str:
    """Le réseau tel que la spec 3.4 le décrit: vérifié s'il existe, créé sinon."""
    if reseau.nom in existants:
        if ecarts := ecarts_reseau(inspecter_reseau(lancer, reseau), reseau):
            raise RefusError(f"{reseau.nom} existe avec d'autres options: {'; '.join(ecarts)}")
        return "vérifié"
    if routes := routes_vers(lancer, reseau):
        raise RefusError(f"{reseau.sous_reseau} est déjà routé par l'hôte: {', '.join(routes)}")
    fini = lancer(creer_reseau(reseau), 60)
    if fini.returncode != 0:
        raise RefusError(f"{reseau.nom} non créé ({fini.returncode}): {fini.stderr.strip()}")
    if ecarts := ecarts_reseau(inspecter_reseau(lancer, reseau), reseau):
        raise RefusError(f"{reseau.nom} créé avec d'autres options: {'; '.join(ecarts)}")
    return "créé"


def reseaux_existants(lancer: Executer) -> set[str]:
    fini = lancer(["docker", "network", "ls", "--format", "{{.Name}}"], 30)
    if fini.returncode != 0:
        raise RefusError(f"docker network ls a échoué ({fini.returncode}): {fini.stderr.strip()}")
    return {nom for nom in fini.stdout.split() if nom}


# --- Les conteneurs -------------------------------------------------------------------------


def commun(service: Service, utilisateur: str, role: str = UNITE) -> list[str]:
    """Les options de chacun des services, de l'unité ou de l'import."""
    return [
        "docker",
        "run",
        "--detach",
        f"--name={service.nom}",
        f"--label={ETIQUETTE}={role}",
        "--init",
        "--pull=never",
        "--restart=no",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        f"--user={utilisateur}",
        f"--pids-limit={service.processus}",
        f"--memory={service.memoire}",
        *JOURNAL_DOCKER,
    ]


def argv_postgres(
    r: Racines, utilisateur: str, service: Service = POSTGRES, role: str = UNITE
) -> list[str]:
    return [
        *commun(service, utilisateur, role),
        f"--network={BASE.nom}",
        f"--ip={ADRESSE_POSTGRES}",
        f"--env=POSTGRES_USER={BASE_SQL}",
        f"--env=POSTGRES_DB={BASE_SQL}",
        "--env=POSTGRES_PASSWORD_FILE=/run/secrets/postgres-mot-de-passe",
        "--env=PGDATA=/var/lib/postgresql/data/pgdata",
        f"--volume={r.etat / 'postgres'}:/var/lib/postgresql/data",
        f"--volume={r.config / MOT_DE_PASSE_POSTGRES}:/run/secrets/postgres-mot-de-passe:ro",
        IMAGES["postgres"],
    ]


def refresh_dedans(r: Racines) -> list[str]:
    """Ce que Refresh voit dans son conteneur, serveur ou ligne de commande: ses réglages et
    `db.json` dans son dossier de données, les niveaux en lecture seule, et le serveur
    lui-même pour point d'entrée (celui de l'image fait `chown` puis `gosu`, impossibles sans
    droits, `serveur/rapport.md:44`)."""
    return [
        "--env=BUNKUM_DATA_FOLDER=/refresh/data",
        "--env=HOME=/refresh/data",
        "--env=DOTNET_CLI_TELEMETRY_OPTOUT=1",
        "--workdir=/refresh/data",
        f"--volume={r.etat / 'refresh'}:/refresh/data",
        f"--volume={r.etat / 'niveaux'}:/var/dry:ro",
        "--entrypoint=/refresh/app/Refresh.GameServer",
    ]


def argv_refresh(
    r: Racines, utilisateur: str, service: Service = REFRESH, role: str = UNITE
) -> list[str]:
    """Refresh rejoint les deux réseaux dès sa création (forme longue de `--network`). Celui de
    l'unité, et lui seul, reçoit les chiffres de l'archive (CHIFFRES), en lecture seule."""
    chiffres = []
    if role == UNITE:
        chiffres = [
            f"--volume={r.figes / CHIFFRES}:{CHIFFRES_DEDANS}:ro",
            f"--env={VARIABLE_CHIFFRES}={CHIFFRES_DEDANS}",
        ]
    return [
        *commun(service, utilisateur, role),
        f"--network=name={JEU.nom},ip={ADRESSE_REFRESH}",
        f"--network=name={BASE.nom},ip={ADRESSE_REFRESH_BASE}",
        *refresh_dedans(r),
        *chiffres,
        IMAGES["refresh"],
    ]


def argv_refresh_cli(r: Racines, utilisateur: str) -> list[str]:
    """Le début de la ligne de commande de Refresh des outils (`--new-user`, `--set-trusted`,
    `--set-curator`, `--set-default`), qu'`outils.json` porte sous `refresh_cli`: un conteneur
    d'un moment, comme au labo serveur (`serveur/journaux/services.jsonl`, `refresh-cli`), sur
    le seul réseau de la base, où il joint PostgreSQL à l'adresse de `db.json`. Avec des
    arguments, Refresh fait la commande et sort sans écouter (`Startup.cs:14-20`).

    Sans nom: deux outils peuvent en lancer un chacun, et Docker en donne un. Son adresse
    vient de la plage automatique de la base (BASE), jamais .10 ni .11."""
    return [
        "docker",
        "run",
        "--rm",
        f"--label={ETIQUETTE}=cli",
        "--pull=never",
        f"--network={BASE.nom}",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        f"--user={utilisateur}",
        f"--pids-limit={REFRESH.processus}",
        f"--memory={REFRESH.memoire}",
        *refresh_dedans(r),
        IMAGES["refresh"],
    ]


def argv_rpcn(r: Racines, utilisateur: str) -> list[str]:
    """RPCN travaille dans son dossier d'état (sa base, sa clé TLS, ses .cfg); son binaire
    vient du dossier figé, en lecture seule."""
    return [
        *commun(RPCN, utilisateur),
        f"--network={JEU.nom}",
        f"--ip={ADRESSE_RPCN}",
        "--workdir=/rpcn",
        f"--volume={r.etat / 'rpcn'}:/rpcn",
        f"--volume={r.figes / 'rpcn' / 'rpcn'}:/opt/rpcn/rpcn:ro",
        "--entrypoint=/opt/rpcn/rpcn",
        IMAGES["python"],
    ]


def argv_sonde(utilisateur: str) -> list[str]:
    return [
        "docker",
        "run",
        "--rm",
        f"--name=nel3ab-lbp-sonde-{os.getpid()}",
        f"--label={ETIQUETTE}=sonde",
        "--pull=never",
        f"--network={JEU.nom}",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        f"--user={utilisateur}",
        "--pids-limit=16",
        "--memory=64m",
        IMAGES["python"],
        "python3",
        "-I",
        "-c",
        SONDE,
        f"{URL_REFRESH}/api/v3/instance",
        ADRESSE_RPCN,
        str(PORT_RPCN),
        str(ATTENTE_SONDE_S),
    ]


def argv_pret_postgres(nom: str = POSTGRES.nom) -> list[str]:
    return [
        "docker",
        "exec",
        nom,
        "pg_isready",
        "--host=127.0.0.1",
        f"--port={PORT_POSTGRES}",
        f"--username={BASE_SQL}",
        f"--dbname={BASE_SQL}",
    ]


def argv_copie() -> list[str]:
    """Par la prise locale du conteneur, où l'image laisse `trust` (`pg-complet.log:22`): aucun
    mot de passe. `--username`: le compte du conteneur n'a pas de nom dans son /etc/passwd."""
    return [
        "docker",
        "exec",
        POSTGRES.nom,
        "pg_dump",
        f"--username={BASE_SQL}",
        f"--dbname={BASE_SQL}",
        "--format=custom",
    ]


def argv_synchroniser() -> list[str]:
    return [sys.executable, "-B", "-m", MODULE_COMPTES, "synchroniser"]


# --- Les fichiers que ce module écrit -------------------------------------------------------


@contextlib.contextmanager
def ouvrir_neuf(dossier: Path, nom: str, mode: int = 0o600) -> Iterator[IO[bytes]]:
    """`dossier/nom`, créé neuf (un fichier ou un lien déjà là est refusé), sans suivre de lien."""
    fd_dossier = os.open(dossier, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        drapeaux = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
        fd = os.open(nom, drapeaux, mode, dir_fd=fd_dossier)
    finally:
        os.close(fd_dossier)
    try:
        os.fchmod(fd, mode)
    except OSError:
        os.close(fd)
        raise
    with open(fd, "wb") as fichier:
        yield fichier


def horodatage(quand: float) -> str:
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(quand))


def garder_journal(r: Racines, lancer: Executer, nom: str, quand: float) -> Path:
    """`docker logs` du conteneur dans `journaux/<nom>-<heure>.log`, avant de le retirer.

    Deux retraits du même conteneur dans la même seconde (un départ raté puis relancé)
    prennent `-1`, `-2`...: un journal déjà gardé n'est jamais réécrit, et un nom pris ne doit
    pas empêcher de garder le suivant."""
    dossier = r.etat / "journaux"
    base = f"{nom}-{horodatage(quand)}"
    for rang in range(100):
        fichier_nom = f"{base}.log" if rang == 0 else f"{base}-{rang}.log"
        try:
            with ouvrir_neuf(dossier, fichier_nom) as fichier:
                fini = lancer(["docker", "logs", nom], 60, vers=fichier, melange=True)
            break
        except FileExistsError:
            continue
    else:
        raise EchecError(f"journal de {nom} non gardé: cent noms déjà pris pour {base}")
    if fini.returncode != 0:
        raise EchecError(f"journal de {nom} non gardé ({fini.returncode})")
    return dossier / fichier_nom


def retirer(r: Racines, lancer: Executer, nom: str, quand: float) -> None:
    """Le conteneur arrêté, retiré après que son journal est gardé, jamais avant."""
    garder_journal(r, lancer, nom, quand)
    fini = lancer(["docker", "rm", nom], 60)
    if fini.returncode != 0:
        raise EchecError(f"{nom} non retiré ({fini.returncode}): {fini.stderr.strip()}")


def arreter_un(lancer: Executer, service: Service) -> None:
    fini = lancer(
        ["docker", "stop", f"--timeout={service.arret_s}", service.nom], service.arret_s + 30
    )
    if fini.returncode != 0:
        raise EchecError(f"{service.nom} non arrêté ({fini.returncode}): {fini.stderr.strip()}")


COPIE = re.compile(r"refresh-\d{8}T\d{6}Z\.dump")


def copier_la_base(r: Racines, lancer: Executer, quand: float) -> Path:
    """Une copie `pg_dump` complète, ou rien: écrite sous un nom provisoire, gardée seulement si
    pg_dump a fini sur 0 et que le fichier commence par la signature du format custom."""
    dossier = r.etat / "sauvegarde"
    final = f"refresh-{horodatage(quand)}.dump"
    provisoire = final + ".partiel"
    try:
        with ouvrir_neuf(dossier, provisoire) as fichier:
            fini = lancer(argv_copie(), COPIE_S, vers=fichier)
        with open(dossier / provisoire, "rb") as lu:
            signature = lu.read(5)
        if fini.returncode != 0:
            raise EchecError(f"pg_dump a échoué ({fini.returncode}): {(fini.stderr or '').strip()}")
        if signature != b"PGDMP":
            raise EchecError("pg_dump n'a pas écrit une copie au format custom")
        os.rename(dossier / provisoire, dossier / final)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(dossier / provisoire)
    # La rétention: la copie qui vient d'être écrite, et les COPIES_GARDEES - 1 autres au nom
    # le plus récent. Trier toutes les copies par leur nom pouvait effacer la neuve, si des
    # noms plus récents qu'elle existaient (une horloge reculée par NTP, une copie posée à
    # la main): la fonction rendait alors le chemin d'un fichier effacé (relecture du
    # 7 décembre 2026).
    autres = sorted(
        p.name
        for p in dossier.iterdir()
        if COPIE.fullmatch(p.name) and not p.is_symlink() and p.name != final
    )
    for ancienne in autres[: max(0, len(autres) - (COPIES_GARDEES - 1))]:
        os.unlink(dossier / ancienne)
    return dossier / final


# --- Démarrer et arrêter --------------------------------------------------------------------

#: Le verrou commun de chaque commande qui lance, arrête ou retire un conteneur ou un réseau
#: des services ou de l'import, et de la copie de la base: tenu du premier contrôle à la
#: dernière commande Docker. Sans lui, `demarrer` et `import-demarrer` partis ensemble lisaient
#: chacun `docker ps` avant que l'autre ait lancé son PostgreSQL, et deux PostgreSQL
#: démarraient sur le même dossier de données (relecture du 7 décembre 2026). Ouvert avec
#: O_CLOEXEC: un programme lancé pendant qu'il est tenu ne le garde pas après son exec.
VERROU = "services.verrou"
#: Ce qu'une commande attend qu'une autre rende le verrou, avant de refuser: plus qu'un
#: redémarrage du Refresh de l'import ou qu'un arrêt, moins qu'un départ entier. Un plafond.
ATTENTE_VERROU_S = 30
#: Le descripteur du verrou commun qu'un processus parent tient et passe à ses commandes:
#: l'import des niveaux le tient de son contrôle de l'unité jusqu'à sa fin, pour que l'unité
#: ne parte pas entre-temps, et ses commandes `import-*` le reprennent au lieu de l'attendre.
#: Le même fichier ouvert: un `flock` sur ce descripteur réussit sans attendre.
VARIABLE_VERROU = "NEL3AB_LBP_VERROU_FD"


def verrou_herite(chemin: Path) -> int | None:
    """Le descripteur que VARIABLE_VERROU nomme, s'il désigne bien `chemin`; sinon None."""
    valeur = os.environ.get(VARIABLE_VERROU, "")
    if not valeur.isdigit():
        return None
    try:
        lu, voulu = os.fstat(int(valeur)), os.stat(chemin, follow_symlinks=False)
    except OSError:
        return None
    return int(valeur) if (lu.st_dev, lu.st_ino) == (voulu.st_dev, voulu.st_ino) else None


@contextlib.contextmanager
def verrou(
    r: Racines,
    attente: float | None = None,
    attendre: Callable[[float], None] = time.sleep,
    horloge: Callable[[], float] = time.monotonic,
) -> Iterator[None]:
    """Le verrou commun (VERROU), pris sans attendre plus que `attente`, ou un refus."""
    attente = ATTENTE_VERROU_S if attente is None else attente
    chemin = r.etat / VERROU
    herite = verrou_herite(chemin)
    if herite is not None:
        try:
            fcntl.flock(herite, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            pass  # le parent ne le tient pas: la voie ordinaire, qui attend puis refuse
        else:
            yield
            return
    try:
        fd = os.open(chemin, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except OSError as erreur:
        raise RefusError(f"verrou {chemin} impossible ({erreur.strerror})") from erreur
    try:
        fin = horloge() + attente
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if horloge() >= fin:
                    raise RefusError(
                        f"un autre départ, arrêt ou import tient {chemin} depuis {attente:.0f} s"
                    ) from None
                attendre(1)
        yield
    finally:
        os.close(fd)


def attendre_postgres(
    lancer: Executer,
    attendre: Callable[[float], None],
    horloge: Callable[[], float],
    nom: str = POSTGRES.nom,
) -> None:
    fin = horloge() + ATTENTE_POSTGRES_S
    while True:
        if lancer(argv_pret_postgres(nom), 10).returncode == 0:
            return
        if horloge() >= fin:
            raise EchecError(f"PostgreSQL ne répond pas après {ATTENTE_POSTGRES_S} s")
        attendre(1)


def demarrer(
    r: Racines,
    lancer: Executer = executer,
    utilisateur: str | None = None,
    attendre: Callable[[float], None] = time.sleep,
    horloge: Callable[[], float] = time.monotonic,
    maintenant: Callable[[], float] = time.time,
) -> int:
    """Le départ de l'unité: contrôles et lancements sous le verrou commun, puis la
    synchronisation des comptes, qui ne lance ni n'arrête aucun service, hors du verrou (la
    copie de la base de chaque heure n'attend pas ses minutes). Un SIGTERM (`systemctl stop`
    pendant le départ), SIGHUP ou SIGINT arrête ce qui a été lancé au lieu de le laisser
    tourner sous dockerd: systemd ne lance pas ExecStop après un départ qui n'a pas abouti."""
    utilisateur = utilisateur or compte()
    code: int | None = None
    with signaux.interruptible():
        try:
            with verrou(r, attendre=attendre, horloge=horloge):
                code = _demarrer(r, lancer, utilisateur, attendre, horloge, maintenant)
            if code != 0:
                return code
            fini = lancer(argv_synchroniser(), SYNCHRONISATION_S, herite=True, dossier=DEPOT)
        except RefusError as refus:
            dire({"refus": str(refus)})
            return REFUS
        except signaux.Interrompu as interruption:
            if code != 0:
                dire({"refus": str(interruption)})
                return REFUS
            # Les services tournent déjà: ils s'arrêtent comme à l'arrêt de l'unité, copie de
            # la base et retrait du réseau du jeu compris.
            dire({"echec": f"départ {interruption} pendant la synchronisation des comptes"})
            arreter(r, lancer, maintenant)
            return ECHEC
    if fini.returncode != 0:
        dire(
            {
                "comptes": f"synchronisation échouée ({fini.returncode}): les comptes déjà créés "
                f"se connectent; la relancer avec `python3 -m {MODULE_COMPTES} synchroniser`"
            }
        )
        return SANS_COMPTES
    dire({"services": "en marche"})
    return 0


def _demarrer(
    r: Racines,
    lancer: Executer,
    utilisateur: str,
    attendre: Callable[[float], None],
    horloge: Callable[[], float],
    maintenant: Callable[[], float],
) -> int:
    """Les contrôles puis les trois lancements et la sonde; 0 quand les services répondent."""
    try:
        verifier_preparation(r)
        verifier_chiffres(r)
        docker_repond(lancer)
        verifier_image_refresh(lancer)
        presents = conteneurs(lancer)
        if en_marche := tournent(presents):
            raise RefusError(f"déjà en marche, lancer `arreter` d'abord: {', '.join(en_marche)}")
        if import_en_marche := tournent(conteneurs(lancer, IMPORT)):
            raise RefusError(
                "l'import des niveaux tourne, attendre sa fin ou lancer `import-arreter`: "
                + ", ".join(import_en_marche)
            )
        preparer_les_reseaux(lancer)
        for nom in sorted(presents):
            retirer(r, lancer, nom, maintenant())
            dire({"retire": nom, "etat": presents[nom]})
    except (RefusError, EchecError, OSError, signaux.Interrompu) as refus:
        dire({"refus": str(refus)})
        return REFUS
    lances: list[Service] = []
    try:
        for service, argv in (
            (POSTGRES, argv_postgres(r, utilisateur)),
            (REFRESH, argv_refresh(r, utilisateur)),
            (RPCN, argv_rpcn(r, utilisateur)),
        ):
            # Avant son `docker run`: un client tué au bout de son délai (124) ou par un
            # signal n'empêche pas dockerd de finir de créer le conteneur.
            lances.append(service)
            lancer_un(lancer, service, argv)
            if service is POSTGRES:
                attendre_postgres(lancer, attendre, horloge)
                dire({"repond": POSTGRES.nom})
        fini = lancer(argv_sonde(utilisateur), ATTENTE_SONDE_S + 60)
        if fini.returncode != 0:
            raise EchecError(
                f"la sonde du réseau du jeu a échoué ({fini.returncode}): "
                f"{(fini.stdout + fini.stderr).strip()}"
            )
        dire({"repondent": [REFRESH.nom, RPCN.nom]})
    except (EchecError, signaux.Interrompu) as echec:
        defaire(r, lancer, lances, echec, maintenant)
        return ECHEC
    return 0


def preparer_les_reseaux(lancer: Executer) -> None:
    """Les deux réseaux vérifiés ou créés, puis les routes de l'hôte relues."""
    existants = reseaux_existants(lancer)
    for reseau in RESEAUX:
        dire({"reseau": reseau.nom, "etat": assurer_reseau(lancer, reseau, existants)})
    for reseau in RESEAUX:
        if routes := routes_vers(lancer, reseau):
            raise RefusError(f"{reseau.sous_reseau} est routé par l'hôte: {', '.join(routes)}")


def lancer_un(lancer: Executer, service: Service, argv: list[str]) -> None:
    fini = lancer(argv, 120)
    if fini.returncode != 0:
        raise EchecError(
            f"{service.nom} n'a pas démarré ({fini.returncode}): {fini.stderr.strip()}"
        )
    dire({"lance": service.nom})


def defaire(
    r: Racines,
    lancer: Executer,
    lances: list[Service],
    echec: BaseException,
    maintenant: Callable[[], float],
    role: str = UNITE,
) -> None:
    """Un départ raté ou interrompu: chaque service dont le `docker run` a été tenté est
    arrêté puis retiré, journal gardé, s'il existe. Celui dont le run a échoué sans rien
    créer n'est pas cherché plus loin."""
    dire({"echec": str(echec)})
    try:
        presents: dict[str, str] | None = conteneurs(lancer, role)
    except RefusError:
        presents = None
    for service in reversed(lances):
        if presents is not None and service.nom not in presents:
            continue
        with contextlib.suppress(EchecError):
            arreter_un(lancer, service)
        try:
            retirer(r, lancer, service.nom, maintenant())
        except (EchecError, OSError) as autre:
            dire({"echec": str(autre)})


def arreter(
    r: Racines, lancer: Executer = executer, maintenant: Callable[[], float] = time.time
) -> int:
    """Refresh, RPCN, la copie de la base, puis PostgreSQL, sous le verrou commun. Chaque
    étape est tentée même si une autre a échoué: la copie compte plus que l'arrêt propre de
    RPCN."""
    try:
        with verrou(r):
            return _arreter(r, lancer, maintenant)
    except RefusError as refus:
        dire({"echec": str(refus)})
        return ECHEC


def _arreter(r: Racines, lancer: Executer, maintenant: Callable[[], float]) -> int:
    try:
        docker_repond(lancer)
        presents = conteneurs(lancer)
    except RefusError as refus:
        dire({"echec": str(refus)})
        return ECHEC
    fautes = []
    for service in (REFRESH, RPCN):
        if service.nom not in presents:
            continue
        try:
            arreter_un(lancer, service)
            retirer(r, lancer, service.nom, maintenant())
            dire({"arrete": service.nom})
        except (EchecError, OSError) as faute:
            fautes.append(str(faute))
    if presents.get(POSTGRES.nom) == "running":
        try:
            dire({"copie": str(copier_la_base(r, lancer, maintenant()))})
        except (EchecError, OSError) as faute:
            fautes.append(str(faute))
    else:
        fautes.append(f"{POSTGRES.nom} ne tournait pas: aucune copie de la base")
    if POSTGRES.nom in presents:
        try:
            arreter_un(lancer, POSTGRES)
            retirer(r, lancer, POSTGRES.nom, maintenant())
            dire({"arrete": POSTGRES.nom})
        except (EchecError, OSError) as faute:
            fautes.append(str(faute))
    retirer_le_reseau_du_jeu(lancer)
    for faute in fautes:
        dire({"echec": faute})
    return ECHEC if fautes else 0


def nettoyer(
    r: Racines, lancer: Executer = executer, maintenant: Callable[[], float] = time.time
) -> int:
    """L'ExecStopPost de l'unité: ce qu'un départ raté, interrompu ou tué a pu laisser.

    systemd le lance après chaque arrêt de l'unité, et aussi après un départ qui n'a pas
    abouti, où ExecStop ne tourne pas. Chaque conteneur de l'unité encore là est arrêté et
    retiré, journal gardé, puis le réseau du jeu est retiré. Après un arrêt normal, rien ne
    reste: aucune commande qui change quelque chose, aucune ligne, et 0. Les conteneurs de
    l'import ne sont pas les siens. Aucune copie de la base: celle d'un départ raté n'a rien
    de neuf, et l'arrêt normal l'a déjà faite."""
    try:
        with verrou(r):
            docker_repond(lancer)
            presents = conteneurs(lancer)
            fautes = []
            for service in (REFRESH, RPCN, POSTGRES):
                if service.nom not in presents:
                    continue
                try:
                    if presents[service.nom] not in ARRETES:
                        arreter_un(lancer, service)
                    retirer(r, lancer, service.nom, maintenant())
                    dire({"nettoye": service.nom, "etat": presents[service.nom]})
                except (EchecError, OSError) as faute:
                    fautes.append(str(faute))
            retirer_le_reseau_du_jeu(lancer)
    except RefusError as refus:
        dire({"echec": str(refus)})
        return ECHEC
    for faute in fautes:
        dire({"echec": faute})
    return ECHEC if fautes else 0


def sauvegarder(
    r: Racines, lancer: Executer = executer, maintenant: Callable[[], float] = time.time
) -> int:
    """Une copie `pg_dump` de la base de l'unité qui tourne, sans rien arrêter: les contrôles
    et la rétention de l'arrêt (`copier_la_base`), sous le verrou commun. PostgreSQL de
    l'unité arrêté (unité arrêtée, ou l'import qui a les siens): aucune copie, et un échec."""
    try:
        with verrou(r):
            docker_repond(lancer)
            presents = conteneurs(lancer)
            if presents.get(POSTGRES.nom) != "running":
                raise EchecError(f"{POSTGRES.nom} ne tourne pas: aucune copie de la base")
            dire({"copie": str(copier_la_base(r, lancer, maintenant()))})
    except (RefusError, EchecError, OSError) as faute:
        dire({"echec": str(faute)})
        return ECHEC
    return 0


def redemarrer_refresh(
    r: Racines, lancer: Executer = executer, utilisateur: str | None = None
) -> int:
    """Le Refresh de l'unité redémarré, sous le verrou commun, puis la sonde.

    Refresh v3.7.2 crée un travailleur de fond dès qu'il construit son serveur, ligne de
    commande comprise (`WorkerManager.cs:32`), et efface les autres
    (`GameDatabaseContext.Workers.cs:12`). Le Refresh qui tourne voit au contact suivant
    qu'il a été remplacé, écrit « Worker is shutting down as we've been replaced »
    (`WorkerManager.cs:97`), et ne fait plus son travail de fond (le nettoyage des objets
    expirés, les statistiques, les Cool Levels, la fin des sanctions) jusqu'à son
    redémarrage, qui lui en crée un neuf. Prouvé au labo final du 7 décembre 2026
    (`serveur/preuves/travailleur-remplace.txt`). Le même conteneur, donc les mêmes
    options; PostgreSQL et RPCN ne bougent pas. Une salle en partie perd Refresh le temps
    du redémarrage, quelques secondes (non mesuré)."""
    utilisateur = utilisateur or compte()
    try:
        with verrou(r):
            docker_repond(lancer)
            if conteneurs(lancer).get(REFRESH.nom) != "running":
                raise RefusError(f"{REFRESH.nom} ne tourne pas: rien à redémarrer")
            fini = lancer(
                ["docker", "restart", f"--timeout={REFRESH.arret_s}", REFRESH.nom],
                REFRESH.arret_s + 60,
            )
            if fini.returncode != 0:
                raise EchecError(
                    f"{REFRESH.nom} non redémarré ({fini.returncode}): {fini.stderr.strip()}"
                )
            dire({"redemarre": REFRESH.nom})
            fini = lancer(argv_sonde(utilisateur), ATTENTE_SONDE_S + 60)
            if fini.returncode != 0:
                raise EchecError(
                    f"la sonde après le redémarrage a échoué ({fini.returncode}): "
                    f"{(fini.stdout + fini.stderr).strip()}"
                )
            dire({"repondent": [REFRESH.nom, RPCN.nom]})
    except RefusError as refus:
        dire({"refus": str(refus)})
        return REFUS
    except (EchecError, OSError) as echec:
        dire({"echec": str(echec)})
        return ECHEC
    return 0


def attaches_au_reseau(lancer: Executer, nom: str) -> str:
    """Les conteneurs que `docker network inspect` dit attachés au réseau `nom`, par leur
    nom, ou ce qui a empêché de les lire."""
    fini = lancer(["docker", "network", "inspect", nom], 30)
    try:
        (lu,) = json.loads(fini.stdout) if fini.returncode == 0 else [None]
        noms = sorted(str(c["Name"]) for c in lu["Containers"].values())
    except (ValueError, TypeError, KeyError, AttributeError):
        return f"docker network inspect {nom} ne les dit pas ({fini.returncode})"
    return "attachés selon docker network inspect: " + (", ".join(noms) or "aucun")


def retirer_le_reseau_du_jeu(lancer: Executer) -> None:
    """`nel3ab-lbp-jeu` retiré une fois les services arrêtés, s'il existe.

    Docker refuse de retirer un réseau où un conteneur qui tourne est attaché: le porteur
    d'une salle qui joue encore en ligne. Ce refus est toléré, pas une faute de l'arrêt: la
    copie de la base et l'arrêt des services comptent plus. Il est dit sur la sortie
    d'erreur, en une ligne (Docker 29.3 met « exit status 1 » sur une ligne à lui), que le
    journal de l'unité garde, avec les conteneurs que Docker dit attachés (labo final bis du
    7 décembre 2026, où le message accusait un porteur): tant que le réseau reste, une salle
    LittleBigPlanet qui part passe la condition 4. Le départ suivant le recrée ou le vérifie
    (`assurer_reseau`). `import-arreter` ne l'appelle pas pendant que l'unité tourne: le
    réseau est alors celui de l'unité."""
    try:
        if JEU.nom not in reseaux_existants(lancer):
            return
    except RefusError as refus:
        sys.stderr.write(f"{JEU.nom} non retiré: {refus}\n")
        sys.stderr.flush()
        return
    fini = lancer(["docker", "network", "rm", JEU.nom], RETRAIT_RESEAU_S)
    if fini.returncode == 0:
        dire({"reseau_retire": JEU.nom})
        return
    sys.stderr.write(
        f"{JEU.nom} reste: Docker refuse de le retirer ({fini.returncode}: "
        f"{' '.join((fini.stderr or '').split())}); {attaches_au_reseau(lancer, JEU.nom)}. "
        "Jusqu'à son "
        "retrait, une salle LittleBigPlanet qui part le trouve et passe la condition 4.\n"
    )
    sys.stderr.flush()


# --- L'import des niveaux -------------------------------------------------------------------


def sans_l_unite(lancer: Executer) -> dict[str, str]:
    """Les conteneurs de l'import, après avoir vérifié qu'aucun service de l'unité ne tourne:
    deux PostgreSQL sur le même dossier de données abîmeraient la base. Appelée sous le
    verrou commun: l'unité ne peut pas partir entre ce contrôle et le `docker run`."""
    docker_repond(lancer)
    if en_marche := tournent(conteneurs(lancer)):
        raise RefusError(
            "les services de l'unité tournent, `systemctl stop nel3ab-lbp` d'abord: "
            + ", ".join(en_marche)
        )
    return conteneurs(lancer, IMPORT)


def import_verifier(r: Racines, lancer: Executer = executer) -> int:
    """Le premier geste de l'import, sous le verrou commun qu'il tient et passe: refuser tant
    que les services de l'unité tournent, avant toute ligne de commande de Refresh (elle
    arrêterait le travail de fond du Refresh de l'unité) et tout conteneur."""
    try:
        with verrou(r):
            sans_l_unite(lancer)
    except RefusError as refus:
        dire({"refus": str(refus)})
        return REFUS
    dire({"import": "les services de l'unité sont arrêtés"})
    return 0


def import_demarrer(
    r: Racines,
    lancer: Executer = executer,
    utilisateur: str | None = None,
    attendre: Callable[[float], None] = time.sleep,
    horloge: Callable[[], float] = time.monotonic,
    maintenant: Callable[[], float] = time.time,
) -> int:
    """PostgreSQL puis Refresh de l'import, comme `demarrer` les lance, sous leurs noms, sous
    le verrou commun; un signal d'arrêt arrête ce qui a été lancé."""
    utilisateur = utilisateur or compte()
    with signaux.interruptible():
        try:
            with verrou(r, attendre=attendre, horloge=horloge):
                return _import_demarrer(r, lancer, utilisateur, attendre, horloge, maintenant)
        except (RefusError, signaux.Interrompu) as refus:
            dire({"refus": str(refus)})
            return REFUS


def _import_demarrer(
    r: Racines,
    lancer: Executer,
    utilisateur: str,
    attendre: Callable[[float], None],
    horloge: Callable[[], float],
    maintenant: Callable[[], float],
) -> int:
    try:
        verifier_preparation(r)
        presents = sans_l_unite(lancer)
        verifier_image_refresh(lancer)
        if en_marche := tournent(presents):
            raise RefusError(
                f"l'import tourne déjà, `import-arreter` d'abord: {', '.join(en_marche)}"
            )
        preparer_les_reseaux(lancer)
        for nom in sorted(presents):
            retirer(r, lancer, nom, maintenant())
            dire({"retire": nom, "etat": presents[nom]})
    except (RefusError, EchecError, OSError, signaux.Interrompu) as refus:
        dire({"refus": str(refus)})
        return REFUS
    lances: list[Service] = []
    try:
        lances.append(IMPORT_POSTGRES)
        lancer_un(lancer, IMPORT_POSTGRES, argv_postgres(r, utilisateur, IMPORT_POSTGRES, IMPORT))
        attendre_postgres(lancer, attendre, horloge, IMPORT_POSTGRES.nom)
        dire({"repond": IMPORT_POSTGRES.nom})
        lances.append(IMPORT_REFRESH)
        lancer_un(lancer, IMPORT_REFRESH, argv_refresh(r, utilisateur, IMPORT_REFRESH, IMPORT))
    except (EchecError, signaux.Interrompu) as echec:
        defaire(r, lancer, lances, echec, maintenant, IMPORT)
        return ECHEC
    dire({"import": "en marche"})
    return 0


def import_redemarrer_refresh(r: Racines, lancer: Executer = executer) -> int:
    """Le Refresh de l'import redémarré: son limiteur de publications vit en mémoire
    (`PublishEndpoints.cs:27-31`), la base reste. Le même conteneur, donc les mêmes options."""
    try:
        with verrou(r):
            presents = sans_l_unite(lancer)
            if presents.get(IMPORT_POSTGRES.nom) != "running" or IMPORT_REFRESH.nom not in presents:
                raise RefusError("l'import ne tourne pas, `import-demarrer` d'abord")
            fini = lancer(
                ["docker", "restart", f"--timeout={IMPORT_REFRESH.arret_s}", IMPORT_REFRESH.nom],
                IMPORT_REFRESH.arret_s + 60,
            )
    except RefusError as refus:
        dire({"refus": str(refus)})
        return REFUS
    if fini.returncode != 0:
        raison = f"({fini.returncode}): {fini.stderr.strip()}"
        dire({"echec": f"{IMPORT_REFRESH.nom} non redémarré {raison}"})
        return ECHEC
    dire({"redemarre": IMPORT_REFRESH.nom})
    return 0


def import_arreter(
    r: Racines, lancer: Executer = executer, maintenant: Callable[[], float] = time.time
) -> int:
    """Refresh puis PostgreSQL de l'import, arrêtés et retirés, journaux gardés, sous le verrou
    commun. Chaque étape est tentée même si l'autre a échoué."""
    try:
        with verrou(r):
            docker_repond(lancer)
            presents = conteneurs(lancer, IMPORT)
            fautes = []
            for service in (IMPORT_REFRESH, IMPORT_POSTGRES):
                if service.nom not in presents:
                    continue
                try:
                    arreter_un(lancer, service)
                    retirer(r, lancer, service.nom, maintenant())
                    dire({"arrete": service.nom})
                except (EchecError, OSError) as faute:
                    fautes.append(str(faute))
            # Comme après `arreter`: une salle qui part avant l'unité manque la condition 4.
            # Sauf quand l'unité tourne: le réseau est alors le sien, Refresh et RPCN y sont
            # attachés, Docker refuserait son retrait, et le message dirait un état à réparer
            # qui est l'état normal (labo final ter du 7 décembre 2026, 5.2).
            if unite := tournent(conteneurs(lancer)):
                dire({"reseau_garde": JEU.nom, "unite": unite})
            else:
                retirer_le_reseau_du_jeu(lancer)
    except RefusError as refus:
        dire({"echec": str(refus)})
        return ECHEC
    for faute in fautes:
        dire({"echec": faute})
    return ECHEC if fautes else 0


ACTIONS = (
    "demarrer",
    "arreter",
    "nettoyer",
    "sauvegarder",
    "redemarrer-refresh",
    "import-verifier",
    "import-demarrer",
    "import-redemarrer-refresh",
    "import-arreter",
)


def principal(arguments: list[str], maison: Path | None = None) -> int:
    lecteur = argparse.ArgumentParser(prog="python3 -m moteurs.rpcs3.lbp.services")
    lecteur.add_argument("action", choices=ACTIONS)
    action = lecteur.parse_args(arguments).action
    r = racines(maison or Path.home())
    if action == "demarrer":
        return demarrer(r)
    if action == "arreter":
        return arreter(r)
    if action == "nettoyer":
        return nettoyer(r)
    if action == "sauvegarder":
        return sauvegarder(r)
    if action == "redemarrer-refresh":
        return redemarrer_refresh(r)
    if action == "import-verifier":
        return import_verifier(r)
    if action == "import-demarrer":
        return import_demarrer(r)
    if action == "import-redemarrer-refresh":
        return import_redemarrer_refresh(r)
    return import_arreter(r)


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:]))
