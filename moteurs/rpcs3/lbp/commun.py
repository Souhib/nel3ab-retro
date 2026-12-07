"""Ce que partagent les outils d'opérateur de l'atelier LittleBigPlanet.

Les outils (`comptes`, `importer`, `verifier`, `modeles`) tournent sur l'hôte,
sous le compte de la machine. Aucune salle ne les charge.

# Pourquoi un relais

Le réseau des services, `nel3ab-lbp-jeu`, est interne, avec une passerelle en
mode `isolated` : l'hôte n'y a aucune adresse et ne joint ni Refresh ni RPCN
(labo serveur du 6 décembre 2026, `serveur/rapport.md` §2 : « l'hôte n'a aucun
chemin vers le réseau du labo »). Le labo lançait donc ses outils entiers dans
un conteneur de ce réseau. Ici, la logique reste sur l'hôte, qui lit tailscaled
et écrit les fichiers de compte, et seuls les échanges réseau passent par un
petit processus, le relais, lancé dans un conteneur jetable du réseau :

    python3 -B -m moteurs.rpcs3.lbp.commun relais --refresh URL --rpcn HÔTE

Il lit une demande JSON par ligne sur son entrée et répond une ligne JSON sur sa
sortie. Un mot de passe voyage donc dans un tube, jamais sur une ligne de
commande : `docker run -i` le transmet sans qu'il paraisse dans `ps` ni dans le
journal de dockerd. Le relais ne parle qu'à l'adresse de Refresh et à l'hôte
RPCN reçus au lancement : une demande ne choisit qu'un chemin.

# La configuration des outils

`~/.config/nel3ab/lbp/outils.json` par défaut, lu par `lire_config`, écrit par la
préparation (`preparer.py`), son seul écrivain ; `test_contrats.py` éprouve l'un
contre l'autre :

- `relais` : la commande qui lance le relais (une liste, jamais un texte passé
  à un shell). `argv_relais_docker` donne la forme de production, et c'est elle
  qui porte l'URL de Refresh et l'hôte RPCN que le relais joint (`--refresh`,
  `--rpcn`) : aucune autre clé ne les répète. Jusqu'au 7 décembre 2026, des
  clés `refresh`, `rpcn` et `port_rpcn` étaient lues et validées sans qu'aucun
  outil ne s'en serve ; elles sont maintenant refusées comme clés inconnues ;
- `refresh_cli` : le début de la commande qui lance la ligne de commande de
  Refresh sur la base des services (`--new-user`, `--set-trusted`...). Sa forme
  est celle des services, pas d'ici ;
- `redemarrer_refresh` : la commande qui redémarre le Refresh de l'unité
  (`services.py redemarrer-refresh`) ; la synchronisation des comptes la lance
  dès qu'elle a lancé la ligne de commande de Refresh, qui arrête le travail de
  fond du Refresh qui tourne (labo final du 7 décembre 2026) ;
- `comptes`, `personnes`, `tailscaled` : le dossier des comptes, le fichier
  des pseudos du salon (lu seulement) et la socket de tailscaled ;
- `import` (facultatif) : les commandes `demarrer`, `redemarrer_refresh` et
  `arreter` des conteneurs propres à l'import, les actions `import-*` des
  services (`services.py`).
"""

import argparse
import base64
import contextlib
import fcntl
import functools
import hashlib
import json
import os
import re
import secrets
import selectors
import socket
import ssl
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import IO, Any, NamedTuple

#: Le dépôt, d'où le relais de production monte `moteurs/` en lecture seule.
DEPOT = Path(__file__).resolve().parents[3]

#: Le titre du profil de chaque jeu (`decisions-v3.md` §3.2) : LBP1 se joue sur
#: le disque BCES00611 mais garde son profil sous BCES00141.
TITRES = {"lbp1": "BCES00141", "lbp2": "BCES00850", "lbp3": "BCES01663"}
#: `TokenGame` de Refresh v3.7.2 (`TokenGame.cs:7-9`), le `gameVersion` de l'API.
VERSIONS = {"lbp1": 0, "lbp2": 1, "lbp3": 2}
#: Ce que le correctif combiné de Patchwork met en User-Agent, et ce que
#: `EnforcePatchwork` vérifie (`serveur/rapport.md`, réglages de Refresh).
USER_AGENTS = {
    "lbp1": "PatchworkLBP1 2.0",
    "lbp2": "PatchworkLBP2 2.0",
    "lbp3": "PatchworkLBP3 2.0",
}

#: Les adresses de production (`decisions-v3.md` §3.4).
REFRESH = "http://10.213.62.11:10061"
RPCN = "10.213.62.12"
PORT_RPCN = 31313
RESEAU_JEU = "nel3ab-lbp-jeu"
#: RPCN refuse une URL d'avatar vide (« Malformed », premier essai du labo
#: serveur). Celle-ci est sur le réseau interne ; personne ne la télécharge.
AVATAR = "http://10.213.62.11:10061/lbp/avatar.png"

#: Le mot de passe que RPCS3 envoie et garde dans `rpcn.yml` : PBKDF2-SHA3-256
#: du mot tapé, 200 000 tours, ce sel, 64 caractères hexadécimaux majuscules
#: (`rpcn_settings_dialog.cpp:62-78` de RPCS3 26c0f450, lu par le labo serveur).
SEL_RPCN = b"No matter where you go, everybody's connected."
TOURS_RPCN = 200_000
#: Les erreurs de RPCN 1.12.1, dans l'ordre de leur numéro (`rpcn_comptes.py` du labo).
ERREURS_RPCN = (
    "NoError",
    "Malformed",
    "Invalid",
    "InvalidInput",
    "TooSoon",
    "LoginError",
    "LoginAlreadyLoggedIn",
    "LoginInvalidUsername",
    "LoginInvalidPassword",
    "LoginInvalidToken",
    "CreationError",
    "CreationExistingUsername",
    "CreationBannedEmailProvider",
    "CreationExistingEmail",
)
#: `CommandType` de RPCS3 : Login, Terminate, Create (`rpcn_client.cpp:101-103`).
CONNEXION, CREATION = 0, 2
#: L'en-tête d'un paquet RPCN : type, commande, taille totale, identifiant.
ENTETE_RPCN = struct.Struct("<BHIQ")
#: Plus que toute réponse de connexion d'un compte neuf (sans amis ni messages).
REPONSE_RPCN_MAX = 1 << 20

#: Les codes de sortie des outils. Aucun n'est celui d'une exception de python3 (1)
#: ni d'argparse (2) : un 1 ne peut pas passer pour un refus.
REFUS, RATE = 10, 11

#: Le délai d'une demande au relais, plus long que toute réponse de Refresh vue au labo.
DELAI_RELAIS_S = 120.0

#: Une image par empreinte, comme le porteur (`decisions-v3.md` §3.1).
IMAGE_PAR_EMPREINTE = re.compile(r"^[a-z0-9][a-z0-9._/:-]*@sha256:[0-9a-f]{64}$")


class RelaisError(RuntimeError):
    """Le relais s'est tu, est mort, ou a répondu quelque chose qui n'est pas une réponse."""


class ConfigError(ValueError):
    """La configuration des outils est absente, illisible ou d'une forme inattendue."""


class Reponse(NamedTuple):
    """Une réponse HTTP. Un statut 0 veut dire : aucune réponse (connexion refusée, délai)."""

    status: int
    corps: bytes


# --- fichiers privés -----------------------------------------------------------------------------


def creer_en_700(chemin: Path) -> Path:
    """`chemin` et chacun de ses parents qui manque, créés en 700, quel que soit le masque du
    processus: `mkdir(parents=True)` leur donnait ce masque, et le labo final du 7 décembre
    2026 a trouvé des dossiers en 775 sous la maison et sous `modeles/`. Un dossier qui
    existe n'est pas touché."""
    for dossier in reversed([chemin, *chemin.parents]):
        try:
            os.mkdir(dossier, 0o700)
        except FileExistsError:
            continue
        os.chmod(dossier, 0o700)
    return chemin


def dossier_prive(chemin: Path) -> Path:
    """Crée le dossier en mode 700 s'il manque ; refuse un lien ou un dossier ouvert aux autres.

    Le dossier des comptes tient des mots de passe. Un dossier trouvé lisible par
    le groupe n'est pas resserré en silence : quelqu'un l'a ouvert, et le dire
    vaut mieux que de cacher la question.
    """
    if chemin.is_symlink():
        raise ConfigError(f"{chemin} est un lien")
    creer_en_700(chemin)
    etat = chemin.lstat()
    if not chemin.is_dir():
        raise ConfigError(f"{chemin} n'est pas un dossier")
    if etat.st_mode & 0o077:
        raise ConfigError(f"{chemin} est ouvert à d'autres comptes ({oct(etat.st_mode & 0o777)})")
    return chemin


def ecrire_prive(dossier: Path, nom: str, contenu: bytes) -> Path:
    """Écrit `dossier/nom` en mode 600, entier ou pas du tout.

    Un fichier temporaire du même dossier, créé exclusif et sans suivre de lien,
    puis un renommage : un fichier de compte à moitié écrit n'existe jamais, et
    un lien laissé à la place du nom n'est pas suivi.
    """
    if "/" in nom or nom in ("", ".", ".."):
        raise ValueError(f"nom de fichier invalide: {nom!r}")
    fd_dossier = os.open(dossier, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    temporaire = f".{nom}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
    try:
        drapeaux = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
        fd = os.open(temporaire, drapeaux, 0o600, dir_fd=fd_dossier)
        try:
            os.fchmod(fd, 0o600)
            vue = memoryview(contenu)
            while vue:
                vue = vue[os.write(fd, vue) :]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(temporaire, nom, src_dir_fd=fd_dossier, dst_dir_fd=fd_dossier)
        os.fsync(fd_dossier)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporaire, dir_fd=fd_dossier)
        raise
    finally:
        os.close(fd_dossier)
    return dossier / nom


class OccupeError(RuntimeError):
    """Un autre passage du même outil tient le verrou."""


@contextlib.contextmanager
def verrou(dossier: Path, nom: str = ".verrou"):
    """Un passage à la fois : `flock` exclusif, sans attendre, sur `dossier/nom`.

    Le descripteur est ouvert avec O_CLOEXEC : un enfant (le relais) ne garde pas
    le verrou après son `exec`, ce que CLAUDE.md a appris le 29 novembre 2026. Il est
    rendu au bloc, pour la commande à qui on le passe exprès (`executer_commande`).
    """
    fd = os.open(dossier / nom, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise OccupeError(f"un autre passage tient {dossier / nom}") from None
        yield fd
    finally:
        os.close(fd)


def lire_sans_lien(chemin: Path) -> bytes:
    """Le contenu d'un fichier ordinaire, sans suivre de lien au dernier composant."""
    fd = os.open(chemin, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as fichier:
        return fichier.read()


def sha256_fichier(chemin: Path) -> str:
    empreinte = hashlib.sha256()
    with chemin.open("rb") as fichier:
        for bloc in iter(lambda: fichier.read(1 << 20), b""):
            empreinte.update(bloc)
    return empreinte.hexdigest()


def maintenant_utc() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class Journal:
    """Une ligne JSON par événement, sur la sortie et, si on le demande, dans un fichier.

    Ce que les outils y mettent est choisi champ par champ par l'appelant ;
    `interdits` est le dernier filet : une ligne qui contiendrait l'un de ces
    textes (un mot de passe, un jeton) est refusée plutôt qu'écrite.
    """

    def __init__(self, sortie: IO[str] | None = None, fichier: Path | None = None) -> None:
        self._sortie = sys.stdout if sortie is None else sortie
        self._fichier = fichier
        self._interdits: set[str] = set()
        self.lignes: list[dict[str, Any]] = []

    def interdire(self, texte: str) -> None:
        if texte:
            self._interdits.add(texte)

    def __call__(self, **champs: Any) -> None:
        ligne = {"utc": maintenant_utc(), **champs}
        texte = json.dumps(ligne, ensure_ascii=False)
        if any(interdit in texte for interdit in self._interdits):
            raise RuntimeError("une ligne de journal portait un secret ; elle n'est pas écrite")
        self.lignes.append(ligne)
        self._sortie.write(texte + "\n")
        self._sortie.flush()
        if self._fichier is not None:
            fd = os.open(
                self._fichier,
                os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600,
            )
            with os.fdopen(fd, "a", encoding="utf-8") as fichier:
                fichier.write(texte + "\n")


# --- mots de passe RPCN --------------------------------------------------------------------------


def deriver(tape: str) -> str:
    """La forme que RPCS3 envoie à RPCN et garde dans `rpcn.yml`."""
    brut = hashlib.pbkdf2_hmac("sha3_256", tape.encode(), SEL_RPCN, TOURS_RPCN, 32)
    return brut.hex().upper()


def mot_de_passe_neuf() -> str:
    """Un mot tiré au hasard, dérivé aussitôt : seule la forme dérivée est gardée."""
    return deriver(secrets.token_hex(32))


# --- le ticket NP non signé ----------------------------------------------------------------------


def _champ_ticket(type_: int, valeur: bytes) -> bytes:
    return struct.pack(">HH", type_, len(valeur)) + valeur


def ticket_np(
    npid: str, titre: str, identifiant: int = 900001, maintenant_ms: int | None = None
) -> bytes:
    """Un ticket NP construit comme RPCN 1.12.1 construit un ticket non signé.

    `ticket.rs:117-176` : version 2.1, émetteur 0x100, 15 minutes de validité,
    identifiant de signature `00000000`. Refresh l'accepte avec
    `UseTicketVerification` à false et le classe PS3 (labo serveur, « archive
    (User) successfully logged in on LittleBigPlanet1 via PS3 »). Le titre vient
    du service : `EP9000-<titre>_00`.
    """
    if not 3 <= len(npid) <= 16:
        raise ValueError("un NPID a 3 à 16 caractères")
    debut = (int(time.time() * 1000) if maintenant_ms is None else maintenant_ms) - 60_000
    service = f"EP9000-{titre}_00".encode()
    corps = b"".join(
        [
            _champ_ticket(8, b"1".ljust(0x14, b"\0")),
            _champ_ticket(1, struct.pack(">I", 0x100)),
            _champ_ticket(7, struct.pack(">Q", debut)),
            _champ_ticket(7, struct.pack(">Q", debut + 15 * 60_000)),
            _champ_ticket(2, struct.pack(">Q", identifiant)),
            _champ_ticket(4, npid.encode().ljust(0x20, b"\0")),
            _champ_ticket(8, b"br\0\0"),
            _champ_ticket(4, b"un\0\0"),
            _champ_ticket(8, service.ljust(0x18, b"\0")),
            _champ_ticket(1, struct.pack(">I", 0)),
            _champ_ticket(0, b""),
            _champ_ticket(0, b""),
        ]
    )
    signature = _champ_ticket(0x3002, _champ_ticket(8, b"\0" * 4) + _champ_ticket(8, b"\0" * 56))
    donnees = _champ_ticket(0x3000, corps) + signature
    return struct.pack(">II", 0x21010000, len(donnees)) + donnees


# --- RPCN ----------------------------------------------------------------------------------------


def _lire_exactement(flux: socket.socket, n: int) -> bytes:
    lu = bytearray()
    while len(lu) < n:
        morceau = flux.recv(n - len(lu))
        if not morceau:
            raise ConnectionError(f"RPCN a fermé après {len(lu)} octets sur {n}")
        lu += morceau
    return bytes(lu)


def rpcn(hote: str, port: int, commande: int, chaines: list[str], delai: float = 15.0) -> dict:
    """Une commande RPCN sur TLS, comme le client de RPCS3 : une connexion, une réponse.

    Protocole lu dans RPCN 1.12.1 et RPCS3 26c0f450 par le labo serveur
    (`rpcn_comptes.py`) : à la connexion, le serveur envoie ServerInfo (type 3,
    taille 19, le numéro de protocole) ; une demande est l'en-tête puis des
    chaînes terminées par NUL ; la réponse a le même en-tête puis un octet
    d'erreur. Le certificat de RPCN est auto-signé (`--cert-gen`) et RPCS3 ne le
    vérifie pas (`SSL_VERIFY_NONE`) : ce client non plus.
    """
    if any("\0" in chaine for chaine in chaines):
        raise ValueError("une chaîne RPCN ne peut pas contenir NUL")
    contexte = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    contexte.check_hostname = False
    contexte.verify_mode = ssl.CERT_NONE
    identifiant = 1
    with (
        socket.create_connection((hote, port), timeout=delai) as brut,
        contexte.wrap_socket(brut) as flux,
    ):
        type_info, _, taille_info, _ = ENTETE_RPCN.unpack(_lire_exactement(flux, ENTETE_RPCN.size))
        if type_info != 3 or taille_info != ENTETE_RPCN.size + 4:
            raise ConnectionError(f"ServerInfo inattendu (type {type_info}, taille {taille_info})")
        (protocole,) = struct.unpack("<I", _lire_exactement(flux, 4))
        donnees = b"".join(chaine.encode() + b"\0" for chaine in chaines)
        taille = ENTETE_RPCN.size + len(donnees)
        flux.sendall(ENTETE_RPCN.pack(0, commande, taille, identifiant) + donnees)
        _, commande_lue, taille_lue, id_lu = ENTETE_RPCN.unpack(
            _lire_exactement(flux, ENTETE_RPCN.size)
        )
        if commande_lue != commande or id_lu != identifiant:
            raise ConnectionError(f"réponse à une autre demande (commande {commande_lue})")
        if not ENTETE_RPCN.size < taille_lue <= REPONSE_RPCN_MAX:
            raise ConnectionError(f"taille de réponse impossible: {taille_lue}")
        erreur = _lire_exactement(flux, taille_lue - ENTETE_RPCN.size)[0]
    nom = ERREURS_RPCN[erreur] if erreur < len(ERREURS_RPCN) else "?"
    return {"protocole": protocole, "erreur": erreur, "nom": nom}


def rpcn_creer(hote: str, port: int, npid: str, mot_de_passe: str, email: str) -> dict:
    """Create : npid, mot de passe dérivé, nom en ligne (le NPID), avatar, adresse."""
    return rpcn(hote, port, CREATION, [npid, mot_de_passe, npid, AVATAR, email])


def rpcn_connexion(hote: str, port: int, npid: str, mot_de_passe: str) -> dict:
    """Login : npid, mot de passe dérivé, jeton vide (RPCN sans adresse de courriel)."""
    return rpcn(hote, port, CONNEXION, [npid, mot_de_passe, ""])


# --- HTTP ----------------------------------------------------------------------------------------


@functools.cache
def _ouvreur() -> urllib.request.OpenerDirector:
    """Sans mandataire : un `http_proxy` de l'environnement enverrait ailleurs ce qui va à Refresh.

    Fait une fois : `build_opener` prépare aussi un contexte TLS, 16 ms à chaque appel
    (mesuré le 7 décembre 2026), soit l'essentiel du temps d'une demande au relais.
    """
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_direct(
    base: str,
    methode: str,
    chemin: str,
    corps: bytes | None = None,
    entetes: dict[str, str] | None = None,
    delai: float = 60.0,
) -> Reponse:
    """Une demande à `base` + `chemin`. Pas de réponse : statut 0 et la raison."""
    if not chemin.startswith("/") or "://" in chemin:
        raise ValueError(f"chemin refusé: {chemin!r}")
    if not base.startswith(("http://", "https://")):
        raise ValueError(f"adresse refusée: {base!r}")
    demande = urllib.request.Request(  # noqa: S310 -- schéma vérifié juste au-dessus
        base.rstrip("/") + chemin, data=corps, method=methode, headers=entetes or {}
    )
    try:
        with _ouvreur().open(demande, timeout=delai) as reponse:
            return Reponse(reponse.status, reponse.read())
    except urllib.error.HTTPError as erreur:
        return Reponse(erreur.code, erreur.read())
    except (urllib.error.URLError, OSError) as erreur:
        return Reponse(0, f"{type(erreur).__name__}: {erreur}".encode())


class Transport:
    """Ce dont les outils ont besoin du réseau des jeux : HTTP vers Refresh, et RPCN."""

    def http(
        self,
        methode: str,
        chemin: str,
        corps: bytes | None = None,
        entetes: dict[str, str] | None = None,
    ) -> Reponse:
        raise NotImplementedError

    def rpcn(self, commande: str, **champs: str) -> dict:
        raise NotImplementedError

    def fermer(self) -> None:
        return None

    def __enter__(self) -> "Transport":
        return self

    def __exit__(self, *exc: object) -> None:
        self.fermer()


def _servir(demande: dict, refresh: str, hote_rpcn: str, port_rpcn: int) -> dict:
    op = demande.get("op")
    if op == "http":
        corps = demande.get("corps")
        reponse = http_direct(
            refresh,
            str(demande["methode"]),
            str(demande["chemin"]),
            None if corps is None else base64.b64decode(corps),
            {str(k): str(v) for k, v in (demande.get("entetes") or {}).items()},
        )
        return {"status": reponse.status, "corps": base64.b64encode(reponse.corps).decode()}
    if op == "rpcn":
        commande = demande.get("commande")
        if commande == "creer":
            return rpcn_creer(
                hote_rpcn,
                port_rpcn,
                str(demande["npid"]),
                str(demande["mot_de_passe"]),
                str(demande["email"]),
            )
        if commande == "connexion":
            return rpcn_connexion(
                hote_rpcn, port_rpcn, str(demande["npid"]), str(demande["mot_de_passe"])
            )
    return {"exception": f"demande inconnue: op={op!r}"}


def relais(
    entree: IO[bytes], sortie: IO[bytes], refresh: str, hote_rpcn: str, port_rpcn: int
) -> int:
    """Le côté réseau : une demande par ligne, une réponse par ligne, jusqu'à la fin de l'entrée.

    Une exception devient une réponse `exception` avec son type et son message ;
    aucun message produit ici ne recopie un champ de la demande.
    """
    for ligne in entree:
        try:
            demande = json.loads(ligne)
            if not isinstance(demande, dict):
                raise ValueError("une demande est un objet JSON")
            reponse = _servir(demande, refresh, hote_rpcn, port_rpcn)
        except (OSError, ValueError, KeyError, ssl.SSLError) as erreur:
            reponse = {"exception": f"{type(erreur).__name__}: {erreur}"}
        sortie.write(json.dumps(reponse).encode() + b"\n")
        sortie.flush()
    return 0


class Relais(Transport):
    """Le côté hôte : lance le relais, lui passe une demande à la fois, lit sa réponse.

    Sa sortie d'erreur va dans `erreurs` quand on le donne (un `docker run` qui
    échoue y dit pourquoi), jamais dans le néant.
    """

    def __init__(
        self,
        argv: list[str],
        erreurs: Path | None = None,
        delai: float = DELAI_RELAIS_S,
        cwd: Path | None = None,
    ) -> None:
        self._delai = delai
        self._tampon = bytearray()
        # Ouvert sans suivre de lien et en 600, quel que soit le masque du processus: le
        # fichier vit à côté des secrets de l'atelier (ADR D36).
        self._erreurs = None
        if erreurs is not None:
            fd = os.open(
                erreurs,
                os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600,
            )
            os.fchmod(fd, 0o600)
            self._erreurs = os.fdopen(fd, "ab")
        self._processus = subprocess.Popen(  # noqa: S603 -- une liste de la configuration, sans shell
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL if self._erreurs is None else self._erreurs,
            cwd=cwd,
        )

    def _ligne(self) -> bytes:
        sortie = self._processus.stdout
        if sortie is None:
            raise RelaisError("le relais n'a pas de sortie")
        fin = time.monotonic() + self._delai
        with selectors.DefaultSelector() as selecteur:
            selecteur.register(sortie, selectors.EVENT_READ)
            while b"\n" not in self._tampon:
                reste = fin - time.monotonic()
                if reste <= 0 or not selecteur.select(reste):
                    raise RelaisError(f"le relais n'a pas répondu en {self._delai:.0f} s")
                morceau = os.read(sortie.fileno(), 1 << 16)
                if not morceau:
                    code = self._processus.poll()
                    raise RelaisError(f"le relais s'est arrêté (code {code})")
                self._tampon += morceau
        ligne, _, reste_tampon = bytes(self._tampon).partition(b"\n")
        self._tampon = bytearray(reste_tampon)
        return ligne

    def _echanger(self, demande: dict) -> dict:
        entree = self._processus.stdin
        if entree is None:
            raise RelaisError("le relais n'a pas d'entrée")
        try:
            entree.write(json.dumps(demande).encode() + b"\n")
            entree.flush()
        except BrokenPipeError:
            raise RelaisError(f"le relais s'est arrêté (code {self._processus.poll()})") from None
        try:
            reponse = json.loads(self._ligne())
        except ValueError:
            raise RelaisError("le relais a répondu autre chose que du JSON") from None
        if not isinstance(reponse, dict):
            raise RelaisError("le relais a répondu autre chose qu'un objet")
        return reponse

    def http(
        self,
        methode: str,
        chemin: str,
        corps: bytes | None = None,
        entetes: dict[str, str] | None = None,
    ) -> Reponse:
        reponse = self._echanger(
            {
                "op": "http",
                "methode": methode,
                "chemin": chemin,
                "corps": None if corps is None else base64.b64encode(corps).decode(),
                "entetes": entetes or {},
            }
        )
        if "exception" in reponse:
            raise RelaisError(str(reponse["exception"]))
        return Reponse(int(reponse["status"]), base64.b64decode(reponse["corps"]))

    def rpcn(self, commande: str, **champs: str) -> dict:
        reponse = self._echanger({"op": "rpcn", "commande": commande, **champs})
        if "exception" in reponse:
            raise RelaisError(str(reponse["exception"]))
        return reponse

    def fermer(self) -> None:
        if self._processus.stdin is not None:
            with contextlib.suppress(BrokenPipeError):
                self._processus.stdin.close()
        try:
            self._processus.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self._processus.kill()
            self._processus.wait()
        if self._processus.stdout is not None:
            self._processus.stdout.close()
        if self._erreurs is not None:
            self._erreurs.close()


def argv_relais_docker(
    image: str,
    reseau: str = RESEAU_JEU,
    refresh: str = REFRESH,
    hote_rpcn: str = RPCN,
    depot: Path = DEPOT,
    nom: str | None = None,
    utilisateur: str | None = None,
) -> list[str]:
    """La commande de production du relais : un conteneur jetable du réseau des jeux.

    Mêmes droits que les services du labo : aucune capacité, pas de nouveaux
    privilèges, le compte de la machine, une limite de processus et de mémoire.
    Il monte `moteurs/` en lecture seule et rien d'autre ; `-i` lui donne son
    entrée, par où passent les mots de passe.

    Cette commande est écrite une fois dans `outils.json` par la préparation, son
    seul écrivain, puis servie à chaque outil : sans `nom`, elle n'en porte aucun
    et Docker en tire un, pour que deux outils lancés ensemble aient chacun le
    leur (le numéro du processus qui l'écrit, figé dans le fichier, les aurait
    fait se refuser l'un l'autre). L'étiquette `nel3ab.lbp=relais` le nomme dans
    `docker ps`, et `--pull=never` comme les services : rien n'est tiré d'Internet.
    """
    if not IMAGE_PAR_EMPREINTE.match(image):
        raise ConfigError(f"image sans empreinte: {image!r}")
    return [
        "docker",
        "run",
        "-i",
        "--rm",
        *(["--name", nom] if nom else []),
        "--label",
        "nel3ab.lbp=relais",
        "--pull=never",
        "--network",
        reseau,
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user",
        utilisateur or f"{os.getuid()}:{os.getgid()}",
        "--pids-limit",
        "64",
        "--memory",
        "256m",
        "--read-only",
        "-v",
        f"{depot / 'moteurs'}:/depot/moteurs:ro",
        "-w",
        "/depot",
        image,
        "python3",
        "-B",
        "-m",
        "moteurs.rpcs3.lbp.commun",
        "relais",
        "--refresh",
        refresh,
        "--rpcn",
        hote_rpcn,
    ]


# --- la ligne de commande de Refresh -------------------------------------------------------------

Executer = Callable[..., subprocess.CompletedProcess]


class CliRefresh:
    """`Refresh.GameServer` avec des options : créer un utilisateur, lui donner un rôle.

    Codes lus dans Refresh v3.7.2 (`CommandLineManager.cs`) : 0 et « The
    operation completed successfully. » ; une exception (un nom déjà pris)
    devient le code 139 ; un utilisateur introuvable, le code 1.
    """

    def __init__(
        self, prefixe: list[str], executer: Executer = subprocess.run, delai: float = 300.0
    ):
        if not prefixe:
            raise ConfigError("la commande de la ligne de commande de Refresh est vide")
        self._prefixe = list(prefixe)
        self._executer = executer
        self._delai = delai

    def __call__(self, arguments: list[str]) -> tuple[int, str]:
        fini = self._executer(
            [*self._prefixe, *arguments],
            capture_output=True,
            text=True,
            timeout=self._delai,
            check=False,
        )
        return fini.returncode, (fini.stdout or "") + (fini.stderr or "")


# --- la configuration ----------------------------------------------------------------------------


class Config(NamedTuple):
    relais: list[str]
    refresh_cli: list[str]
    redemarrer_refresh: list[str]
    comptes: Path
    personnes: Path
    tailscaled: Path
    import_: dict[str, list[str]] | None
    #: Le verrou commun des services (`services.VERROU`), que l'import tient de son
    #: contrôle de l'unité jusqu'à sa fin; None sans commandes `import`.
    verrou_services: Path | None


CONFIG = Path.home() / ".config/nel3ab/lbp/outils.json"
CLES_CONFIG = {
    "relais",
    "refresh_cli",
    "redemarrer_refresh",
    "comptes",
    "personnes",
    "tailscaled",
    "import",
}
COMMANDES_IMPORT = ("verifier", "demarrer", "redemarrer_refresh", "arreter")
#: À côté des commandes, sous `import`: le chemin du verrou commun des services.
VERROU_IMPORT = "verrou"
#: Le nom de la variable qui passe à une commande le verrou que son parent tient; le même
#: que `services.VARIABLE_VERROU`, que ce module n'importe pas (un essai les compare).
VARIABLE_VERROU = "NEL3AB_LBP_VERROU_FD"


def _argv(valeur: Any, nom: str) -> list[str]:
    if not isinstance(valeur, list) or not valeur or not all(isinstance(x, str) for x in valeur):
        raise ConfigError(f"{nom}: une liste de textes non vide est attendue")
    return list(valeur)


def _absolu(valeur: Any, nom: str) -> Path:
    if not isinstance(valeur, str) or not valeur.startswith("/"):
        raise ConfigError(f"{nom}: un chemin absolu est attendu")
    return Path(valeur)


def lire_config(chemin: Path) -> Config:
    """La configuration des outils, refusée entière si une clé manque, est de trop ou mal formée."""
    try:
        brut = json.loads(lire_sans_lien(chemin))
    except (OSError, ValueError) as erreur:
        raise ConfigError(f"{chemin}: {erreur}") from None
    if not isinstance(brut, dict):
        raise ConfigError(f"{chemin}: un objet JSON est attendu")
    inconnues = set(brut) - CLES_CONFIG
    manquantes = (CLES_CONFIG - {"import"}) - set(brut)
    if inconnues or manquantes:
        raise ConfigError(
            f"{chemin}: clés inconnues {sorted(inconnues)}, manquantes {sorted(manquantes)}"
        )
    commandes, verrou_services = None, None
    if "import" in brut:
        attendues = {*COMMANDES_IMPORT, VERROU_IMPORT}
        if not isinstance(brut["import"], dict) or set(brut["import"]) != attendues:
            raise ConfigError(f"import: exactement {sorted(attendues)}")
        commandes = {nom: _argv(brut["import"][nom], f"import.{nom}") for nom in COMMANDES_IMPORT}
        verrou_services = _absolu(brut["import"][VERROU_IMPORT], f"import.{VERROU_IMPORT}")
    return Config(
        relais=_argv(brut["relais"], "relais"),
        refresh_cli=_argv(brut["refresh_cli"], "refresh_cli"),
        redemarrer_refresh=_argv(brut["redemarrer_refresh"], "redemarrer_refresh"),
        comptes=_absolu(brut["comptes"], "comptes"),
        personnes=_absolu(brut["personnes"], "personnes"),
        tailscaled=_absolu(brut["tailscaled"], "tailscaled"),
        import_=commandes,
        verrou_services=verrou_services,
    )


#: Ce qu'une commande réussie rend pour le journal: ses dernières lignes, chacune bornée.
#: `services redemarrer-refresh` en écrit deux (« redemarre », « repondent »); au labo final
#: bis du 7 décembre 2026, le journal de l'unité n'en gardait rien.
LIGNES_GARDEES = 5
LIGNE_GARDEE_MAX = 500


def lignes_gardees(texte: str) -> list[Any]:
    """Les LIGNES_GARDEES dernières lignes de `texte`, coupées à LIGNE_GARDEE_MAX
    caractères; un objet JSON entier est rendu comme objet, le reste comme texte."""
    gardees: list[Any] = []
    for ligne in texte.strip().splitlines()[-LIGNES_GARDEES:]:
        coupee = ligne[:LIGNE_GARDEE_MAX]
        try:
            lu = json.loads(coupee)
        except ValueError:
            lu = None
        gardees.append(lu if isinstance(lu, dict) else coupee)
    return gardees


def executer_commande(
    argv: list[str], delai: float = 600.0, garder: int | None = None
) -> list[Any]:
    """Une commande de la configuration ; un code non nul arrête l'outil avec sa sortie, un
    code nul rend ses dernières lignes (`lignes_gardees`), que l'appelant garde au journal.
    `garder`: le descripteur d'un verrou que ce processus tient, que la commande reçoit
    (VARIABLE_VERROU) et reprend au lieu de l'attendre."""
    fini = subprocess.run(  # noqa: S603 -- une liste de la configuration, sans shell
        argv,
        capture_output=True,
        text=True,
        timeout=delai,
        check=False,
        pass_fds=() if garder is None else (garder,),
        env=None if garder is None else {**os.environ, VARIABLE_VERROU: str(garder)},
    )
    if fini.returncode != 0:
        dernieres = (fini.stdout + fini.stderr).strip().splitlines()[-5:]
        raise RelaisError(f"{argv[0]} a rendu {fini.returncode}: {' | '.join(dernieres)}")
    return lignes_gardees(fini.stdout)


def en_lignes(objets: Iterable[dict]) -> str:
    return "".join(json.dumps(objet, ensure_ascii=False) + "\n" for objet in objets)


def principal(arguments: list[str]) -> int:
    analyse = argparse.ArgumentParser(description="le relais réseau des outils LBP")
    sous = analyse.add_subparsers(dest="action", required=True)
    relai = sous.add_parser("relais", help="sert les demandes lues sur l'entrée standard")
    relai.add_argument("--refresh", default=REFRESH)
    relai.add_argument("--rpcn", default=RPCN)
    relai.add_argument("--port-rpcn", type=int, default=PORT_RPCN)
    options = analyse.parse_args(arguments)
    return relais(
        sys.stdin.buffer, sys.stdout.buffer, options.refresh, options.rpcn, options.port_rpcn
    )


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:]))
