"""Les doubles des essais de l'atelier LBP : tailscaled, RPCN, Refresh, stricts comme les vrais.

Aucune salle ni aucun outil de production ne charge ce module.

- `FauxTailscaled` sert la LocalAPI sur une socket Unix et refuse un en-tête
  Host autre que `local-tailscaled.sock`.
- `FauxRpcn` parle TLS avec un certificat auto-signé fait par `openssl` dans un
  dossier temporaire, comme RPCN avec `--cert-gen`. Il envoie ServerInfo, refuse
  un nom ou une adresse déjà pris (le nom sans tenir compte de la casse,
  l'adresse en minuscules et sans « +alias », `rpcn.txt` du labo), et ferme
  la connexion après une création, réussie ou non.
- `FauxRefresh` sert l'API du jeu et l'API v3 de Refresh v3.7.2 telles que le
  labo et le code les ont montrées : 429 à la 16e publication en 900 s par
  utilisateur (chaque demande compte, refusée ou non), 429 à la 31e recherche
  d'utilisateur (`users/name`) en 180 s par adresse, une racine unique sur
  tout le serveur (400), une racine absente du magasin (404), le mode lecture
  seule (401 sous le rôle Trusted), les rôles de l'API d'administration, la
  ligne de commande et ses codes (0, 1, 139). Son limiteur vit en mémoire et
  `redemarrer` le vide, comme un vrai redémarrage ; les utilisateurs, les
  niveaux et les jetons restent, comme dans PostgreSQL. Son travailleur de fond
  aussi suit le vrai : chaque passage de la ligne de commande en crée un et
  efface les autres (`WorkerManager.cs:32`, `GameDatabaseContext.Workers.cs:12`),
  et le Refresh qui tourne s'arrête alors de travailler (« Worker is shutting
  down as we've been replaced », `WorkerManager.cs:97`) jusqu'à son
  redémarrage, qui lui en crée un neuf (labo final du 7 décembre 2026).
"""

import base64
import contextlib
import hashlib
import http.server
import json
import re
import secrets
import socket
import socketserver
import sqlite3
import ssl
import struct
import subprocess
import tempfile
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape

from moteurs.rpcs3.lbp import commun, profil_local, profil_lune

#: `GameUserRole` de Refresh v3.7.2.
ADMIN, MODERATEUR, CURATEUR, TRUSTED, UTILISATEUR = 127, 96, 64, 1, 0
NOM_VALIDE = re.compile(r"^[A-Za-z0-9_-]{3,16}$")
SHA1 = re.compile(r"^[a-f0-9]{40}$")
TITRES_JEUX = {titre: commun.VERSIONS[jeu] for jeu, titre in commun.TITRES.items()}
PATCHWORK = re.compile(r"^PatchworkLBP[123] 2\.\d+$")
#: Ce qu'un niveau porte dans les listes du jeu et que `ApiGameLevelResponse` ne donne pas.
JEU_SEULEMENT = frozenset({"playCount"})


class Horloge:
    """Le temps des doubles et des outils dans un essai : rien ne dort pour de vrai."""

    def __init__(self, debut: float = 10_000.0) -> None:
        self.t = debut
        self.sommes: list[float] = []

    def __call__(self) -> float:
        return self.t

    def dormir(self, secondes: float) -> None:
        self.sommes.append(secondes)
        self.t += secondes


# --- tailscaled ----------------------------------------------------------------------------------


class _ServeurUnix(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


class FauxTailscaled:
    """La LocalAPI : `GET /localapi/v0/status` rend le statut donné."""

    def __init__(self, dossier: Path, statut: dict | None, code: int = 200) -> None:
        self.chemin = dossier / "tailscaled.sock"
        self.statut = statut
        self.code = code
        self.demandes: list[tuple[str, str]] = []
        double = self

        class Gestion(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                return None

            def address_string(self) -> str:
                return "unix"

            def do_GET(self) -> None:
                double.demandes.append((self.headers.get("Host", ""), self.path))
                if self.headers.get("Host") != "local-tailscaled.sock":
                    self._repondre(403, b"invalid localapi request host\n")
                elif self.path != "/localapi/v0/status":
                    self._repondre(404, b"not found\n")
                else:
                    self._repondre(double.code, json.dumps(double.statut).encode())

            def _repondre(self, code: int, corps: bytes) -> None:
                self.send_response(code)
                self.send_header("Content-Length", str(len(corps)))
                self.end_headers()
                self.wfile.write(corps)

        self._serveur = _ServeurUnix(str(self.chemin), Gestion)
        self._fil = threading.Thread(target=self._serveur.serve_forever, args=(0.05,), daemon=True)
        self._fil.start()

    def fermer(self) -> None:
        self._serveur.shutdown()
        self._serveur.server_close()


def statut_tailnet(personnes: list[tuple[str, str]], etiquetes: int = 0) -> dict:
    """Un statut de tailscaled : chaque personne (adresse, nom affiché), un appareil en ligne."""
    utilisateurs: dict[str, dict] = {}
    pairs: dict[str, dict] = {}
    for numero, (login, nom) in enumerate(personnes, start=1):
        utilisateurs[str(numero)] = {"ID": numero, "LoginName": login, "DisplayName": nom}
        pairs[f"cle{numero}"] = {"UserID": numero, "Online": True}
    if etiquetes:
        utilisateurs["999"] = {"ID": 999, "LoginName": "tagged-devices", "DisplayName": "étiquetés"}
        for i in range(etiquetes):
            pairs[f"etiq{i}"] = {"UserID": 999, "Online": True}
    soi = pairs.pop("cle1", None) if pairs else None
    return {"User": utilisateurs, "Self": soi or {}, "Peer": pairs}


# --- RPCN ----------------------------------------------------------------------------------------


_CERTIFICATS: list[tempfile.TemporaryDirectory] = []


def certificat() -> tuple[Path, Path]:
    """Un certificat auto-signé, comme `rpcn --cert-gen`, fait par openssl une fois par processus.

    Aucune clé n'est rangée dans le dépôt : un analyseur de secrets la prendrait
    pour une vraie, et elle n'aurait aucune raison d'être gardée.
    """
    if not _CERTIFICATS:
        _CERTIFICATS.append(tempfile.TemporaryDirectory(prefix="rpcn-cert-"))
    dossier = Path(_CERTIFICATS[0].name)
    cert, cle = dossier / "cert.pem", dossier / "key.pem"
    if cert.exists() and cle.exists():
        return cert, cle
    subprocess.run(  # noqa: S603 -- une commande écrite ici
        [  # noqa: S607 -- openssl du système, celui que la CI a aussi
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=rpcn-faux",
            "-keyout",
            str(cle),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    return cert, cle


def _cle_email(email: str) -> str:
    local, _, domaine = email.lower().partition("@")
    return f"{local.split('+')[0]}@{domaine}"


class FauxRpcn:
    """RPCN 1.12.1 vu de son protocole : ServerInfo, Create, Login."""

    PROTOCOLE = 34

    def __init__(self, dossier: Path) -> None:
        del dossier
        cert, cle = certificat()
        self._contexte = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._contexte.load_cert_chain(cert, cle)
        self.comptes: dict[str, dict] = {}
        self.connectes: set[str] = set()
        self.demandes: list[tuple[int, list[str]]] = []
        #: Ajouté à l'identifiant de la réponse : un serveur qui répond à une autre demande.
        self.decalage_id = 0
        self._verrou = threading.Lock()
        self._ecoute = socket.create_server(("127.0.0.1", 0))
        self.port = self._ecoute.getsockname()[1]
        self._fini = threading.Event()
        threading.Thread(target=self._accepter, daemon=True).start()

    def _accepter(self) -> None:
        while not self._fini.is_set():
            try:
                brut, _ = self._ecoute.accept()
            except OSError:
                return
            threading.Thread(target=self._servir, args=(brut,), daemon=True).start()

    def _servir(self, brut: socket.socket) -> None:
        with contextlib.suppress(OSError, ssl.SSLError, ConnectionError), brut:
            brut.settimeout(10)
            with self._contexte.wrap_socket(brut, server_side=True) as flux:
                flux.sendall(
                    commun.ENTETE_RPCN.pack(3, 0, 19, 0) + struct.pack("<I", self.PROTOCOLE)
                )
                _, commande, taille, identifiant = commun.ENTETE_RPCN.unpack(
                    commun._lire_exactement(flux, 15)
                )
                donnees = commun._lire_exactement(flux, taille - 15)
                chaines = [c.decode() for c in donnees.split(b"\0")[:-1]]
                with self._verrou:
                    self.demandes.append((commande, chaines))
                    erreur = self._traiter(commande, chaines)
                reponse = bytes([erreur]) + (b"faux\0" if commande == commun.CONNEXION else b"")
                flux.sendall(
                    commun.ENTETE_RPCN.pack(
                        1, commande, 15 + len(reponse), identifiant + self.decalage_id
                    )
                    + reponse
                )
                if commande == commun.CONNEXION and erreur == 0:
                    # Une session connectée reste ouverte jusqu'à ce que le client parte.
                    with contextlib.suppress(OSError):
                        flux.recv(1)
                    with self._verrou:
                        self.connectes.discard(chaines[0].lower())

    def _traiter(self, commande: int, chaines: list[str]) -> int:
        erreurs = {nom: i for i, nom in enumerate(commun.ERREURS_RPCN)}
        if commande == commun.CREATION:
            if len(chaines) != 5:
                return erreurs["Malformed"]
            npid, mot_de_passe, _, avatar, email = chaines
            if not avatar:
                return erreurs["Malformed"]
            if not NOM_VALIDE.match(npid):
                return erreurs["InvalidInput"]
            local, arobase, domaine = email.partition("@")
            if not (arobase and local and "." in domaine):
                return erreurs["InvalidInput"]
            if npid.lower() in self.comptes:
                return erreurs["CreationExistingUsername"]
            if any(c["email"] == _cle_email(email) for c in self.comptes.values()):
                return erreurs["CreationExistingEmail"]
            self.comptes[npid.lower()] = {
                "npid": npid,
                "mot_de_passe": mot_de_passe,
                "email": _cle_email(email),
            }
            return 0
        if commande == commun.CONNEXION:
            if len(chaines) != 3:
                return erreurs["Malformed"]
            compte = self.comptes.get(chaines[0].lower())
            if compte is None:
                return erreurs["LoginInvalidUsername"]
            if compte["mot_de_passe"] != chaines[1]:
                return erreurs["LoginInvalidPassword"]
            if chaines[0].lower() in self.connectes:
                return erreurs["LoginAlreadyLoggedIn"]
            self.connectes.add(chaines[0].lower())
            return 0
        return erreurs["Invalid"]

    def fermer(self) -> None:
        self._fini.set()
        self._ecoute.close()


# --- Refresh -------------------------------------------------------------------------------------


class Limiteur:
    """Le limiteur de Bunkum comme Refresh le règle : par seau et par utilisateur (ou adresse).

    Chaque demande compte dans sa fenêtre ; au-delà du nombre permis, la demande
    est refusée et le seau bloqué pour sa durée. Au labo, la 16e publication en
    900 s a reçu 429.
    """

    def __init__(self, horloge: Horloge) -> None:
        self._horloge = horloge
        self.seaux: dict[tuple[str, str], dict] = {}

    def viole(self, seau: str, qui: str, fenetre: float, nombre: int, blocage: float) -> bool:
        t = self._horloge()
        etat = self.seaux.get((seau, qui))
        if etat is not None and etat["bloque"] > t:
            return True
        if etat is None or t - etat["debut"] >= fenetre:
            etat = {"debut": t, "compte": 0, "bloque": 0.0}
            self.seaux[(seau, qui)] = etat
        etat["compte"] += 1
        if etat["compte"] > nombre:
            etat["bloque"] = t + blocage
            return True
        return False


def _utf16(texte: str) -> int:
    return len(texte.encode("utf-16-le")) // 2


def _couper_utf16(texte: str, limite: int) -> str:
    """`texte[..limite]` de C# : en unités UTF-16."""
    return texte.encode("utf-16-le")[: 2 * limite].decode("utf-16-le", "replace")


class FauxRefresh:
    """Refresh v3.7.2, avec PostgreSQL derrière : ce qui doit survivre à un redémarrage y survit."""

    def __init__(self, horloge: Horloge, magasin: set[str], lecture_seule: bool = True) -> None:
        self.horloge = horloge
        self.magasin = set(magasin)
        self.lecture_seule = lecture_seule
        self.utilisateurs: dict[str, dict] = {}
        self.niveaux: dict[int, dict] = {}
        self.jetons_jeu: dict[str, tuple[str, int]] = {}
        self.jetons_api: dict[str, str] = {}
        self.reinitialisations: dict[str, str] = {}
        self.limiteur = Limiteur(horloge)
        self.redemarrages = 0
        self.pas_pret = 0
        #: 380 demandes par 90 s (`RefreshGameServer.cs:144`) ; un essai peut le baisser.
        self.global_max = 380
        #: Appelé quand un mot de passe est posé par `resetPassword`, avant qu'il le soit.
        self.observateur_reset = None
        #: `PermitShowingOnlineUsers` (vrai par défaut, `GameServerConfig.cs:128`): faux, la
        #: liste des utilisateurs répond 404 (`CategoryApiEndpoints.cs:132`).
        self.montrer_les_utilisateurs = True
        self.demandes: list[tuple[str, str, int]] = []
        self.cli_appels: list[list[str]] = []
        #: Les travailleurs de fond: celui de la base (une seule ligne de la classe Refresh)
        #: et celui du Refresh qui tourne; les lignes de son journal qui en parlent.
        self._travailleurs = 1
        self.travailleur_en_base = 1
        self.mon_travailleur = 1
        self.journal_refresh: list[str] = []
        self._verrou = threading.RLock()
        self._prochain = 1
        double = self

        class Gestion(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self) -> None:
                # Les en-têtes puis le corps partent en deux écritures : sans TCP_NODELAY, la
                # seconde attend l'accusé de réception retardé du client (40 ms), à chaque demande.
                self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                super().setup()

            def log_message(self, *args: object) -> None:
                return None

            def _traiter(self, methode: str) -> None:
                taille = int(self.headers.get("Content-Length") or 0)
                corps = self.rfile.read(taille) if taille else b""
                with double._verrou:
                    code, type_, sortie = double._router(
                        methode,
                        self.path,
                        dict(self.headers.items()),
                        corps,
                        self.client_address[0],
                    )
                    double.demandes.append((methode, self.path, code))
                self.send_response(code)
                self.send_header("Content-Type", type_)
                self.send_header("Content-Length", str(len(sortie)))
                self.end_headers()
                self.wfile.write(sortie)

            def do_GET(self) -> None:
                self._traiter("GET")

            def do_POST(self) -> None:
                self._traiter("POST")

            def do_PUT(self) -> None:
                self._traiter("PUT")

            def do_PATCH(self) -> None:
                self._traiter("PATCH")

        self._serveur = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Gestion)
        self._serveur.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._serveur.server_address[1]}"
        # Un arrêt attend un tour de la boucle : 0,05 s au lieu de 0,5 s par défaut, à chaque essai.
        threading.Thread(target=self._serveur.serve_forever, args=(0.05,), daemon=True).start()

    def fermer(self) -> None:
        self._serveur.shutdown()
        self._serveur.server_close()

    # -- l'état ---------------------------------------------------------------------------------

    def redemarrer(self, pas_pret: int = 0) -> None:
        """Un redémarrage : le limiteur en mémoire repart de zéro, la base reste, et le
        serveur neuf se crée un travailleur, qui remplace tout autre."""
        with self._verrou:
            self.limiteur = Limiteur(self.horloge)
            self.redemarrages += 1
            self.pas_pret = pas_pret
            self.mon_travailleur = self._nouveau_travailleur()

    def _nouveau_travailleur(self) -> int:
        """`CreateWorker`: efface les travailleurs de la classe Refresh, en ajoute un."""
        self._travailleurs += 1
        self.travailleur_en_base = self._travailleurs
        return self._travailleurs

    @property
    def travailleur_vivant(self) -> bool:
        """Le Refresh qui tourne travaille encore: son travailleur est celui de la base. Au
        premier contact manqué, il s'arrête pour de bon, jusqu'à son redémarrage."""
        with self._verrou:
            vivant = self.mon_travailleur == self.travailleur_en_base
            if not vivant and self.mon_travailleur is not None:
                self.journal_refresh.append("Worker is shutting down as we've been replaced.")
                self.mon_travailleur = None
            return self.mon_travailleur is not None

    def ajouter_niveau(
        self, racine: str, titre: str, editeur: str, jeu: int = 0, sous_niveau: bool = False
    ) -> int:
        with self._verrou:
            ident = self._prochain
            self._prochain += 1
            self.niveaux[ident] = {
                "levelId": ident,
                "title": titre,
                "description": "",
                "rootLevelHash": racine,
                "iconHash": "0",
                "gameVersion": jeu,
                "publisher": editeur,
                "isReUpload": False,
                "originalPublisher": None,
                "teamPicked": False,
                "isAdventure": False,
                "isSubLevel": sous_niveau,
                # Les statistiques que `ApiGameLevelResponse` donne; zéro sans les chiffres de
                # l'archive (ADR D84), comme l'amont pour un niveau que personne n'a joué.
                "hearts": 0,
                "yayRatings": 0,
                "booRatings": 0,
                "uniquePlays": 0,
                # Le total des parties: les listes du jeu le donnent (`playCount`), pas l'API v3.
                "playCount": 0,
            }
            return ident

    def utilisateur(self, nom: str) -> dict | None:
        """Le nom exact, comme `GetUserByUsername` par défaut."""
        return next((u for u in self.utilisateurs.values() if u["nom"] == nom), None)

    @staticmethod
    def visibles(niveaux: list[dict], lecteur: str | None) -> list[dict]:
        """`FilterByLevelFilterSettings` : un sous-niveau ne paraît en liste qu'à son éditeur."""
        return [n for n in niveaux if not n["isSubLevel"] or n["publisher"] == lecteur]

    def publications(self) -> list[int]:
        return [code for methode, chemin, code in self.demandes if chemin == "/lbp/publish"]

    # -- la ligne de commande -------------------------------------------------------------------

    def cli(self, arguments: list[str]) -> tuple[int, str]:
        with self._verrou:
            self.cli_appels.append(list(arguments))
            # Le serveur se construit avant de lire ses options: son travailleur remplace
            # celui du Refresh qui tourne, quelle que soit la commande et son issue.
            self._nouveau_travailleur()
            options: dict[str, str | bool] = {}
            i = 0
            while i < len(arguments):
                a = arguments[i]
                if a in ("-u", "--username", "-e", "--email"):
                    options[a.lstrip("-")[0]] = arguments[i + 1]
                    i += 2
                    continue
                options[a] = True
                i += 1
            ok = "The operation completed successfully.\n"
            nom, email = options.get("u"), options.get("e")
            if options.get("--new-user") or options.get("-n"):
                if not isinstance(nom, str) or not isinstance(email, str):
                    return 1, "Both the email and username are required to create a user\n"
                if not NOM_VALIDE.match(nom):
                    return (
                        139,
                        "An internal error occurred: System.FormatException: "
                        "Username must be valid\n",
                    )
                if self.utilisateur(nom) is not None:
                    return 139, (
                        "An internal error occurred: System.InvalidOperationException: "
                        "Cannot create a user with an existing username\n"
                    )
                if any(u["email"] == email.lower() for u in self.utilisateurs.values()):
                    return 139, (
                        "An internal error occurred: System.InvalidOperationException: "
                        "Cannot create a user with an existing email address\n"
                    )
                self.utilisateurs[secrets.token_hex(8)] = {
                    "nom": nom,
                    "email": email.lower(),
                    "role": UTILISATEUR,
                    "sha512": None,
                }
                return 0, ok
            roles = {
                "--set-admin": ADMIN,
                "--set-trusted": TRUSTED,
                "--set-curator": CURATEUR,
                "--set-default": UTILISATEUR,
            }
            for option, role in roles.items():
                if options.get(option):
                    cible = self.utilisateur(nom) if isinstance(nom, str) else None
                    if cible is None:
                        return 1, f"Cannot find the user by username '{nom}' or by email ''\n"
                    cible["role"] = role
                    return 0, ok
            return 0, ok

    # -- HTTP -----------------------------------------------------------------------------------

    def _router(self, methode: str, cible: str, entetes: dict, corps: bytes, adresse: str):
        url = urllib.parse.urlsplit(cible)
        chemin, requete = url.path, urllib.parse.parse_qs(url.query)
        entetes = {k.lower(): v for k, v in entetes.items()}
        jeton_api = entetes.get("authorization")
        qui_api = self.jetons_api.get(jeton_api or "")
        cookie = entetes.get("cookie", "")
        jeton_jeu = self.jetons_jeu.get(cookie.removeprefix("MM_AUTH=")) if cookie else None
        qui = qui_api or (jeton_jeu[0] if jeton_jeu else None) or adresse
        if self.limiteur.viole("global", qui, 90, self.global_max, 45):
            return 429, "text/plain", b"You have been rate-limited."
        if chemin.startswith("/api/v3/"):
            return self._api(methode, chemin[len("/api/v3/") :], requete, corps, qui_api, adresse)
        if chemin.startswith("/lbp/"):
            return self._jeu(methode, chemin[len("/lbp/") :], requete, entetes, corps, jeton_jeu)
        return 404, "text/plain", b"Not Found"

    @staticmethod
    def _json(code: int, objet: dict):
        return code, "application/json", json.dumps(objet).encode()

    def _erreur(self, code: int, message: str):
        return self._json(
            code, {"success": False, "error": {"message": message, "statusCode": code}}
        )

    def _niveau_api(self, n: dict) -> dict:
        api = {k: v for k, v in n.items() if k not in JEU_SEULEMENT}
        return {**api, "publisher": {"username": n["publisher"]}}

    def _api(self, methode, route, requete, corps, qui_api, adresse):
        u = self.utilisateurs.get(qui_api) if qui_api else None
        if methode == "GET" and route == "instance":
            if self.limiteur.viole("instance-info-api", adresse, 300, 12, 240):
                return 429, "text/plain", b"You have been rate-limited."
            if self.pas_pret:
                self.pas_pret -= 1
                return 503, "text/plain", b"starting"
            return self._json(200, {"success": True, "data": {"instanceName": "faux"}})
        if methode == "POST" and route == "login":
            if self.limiteur.viole("auth", adresse, 300, 10, 300):
                return 429, "text/plain", b"You have been rate-limited."
            demande = json.loads(corps)
            cle, cible = next(
                (
                    (k, v)
                    for k, v in self.utilisateurs.items()
                    if v["email"] == str(demande.get("emailAddress", "")).lower()
                ),
                (None, None),
            )
            if cible is None:
                return self._erreur(403, "The username or password was incorrect.")
            if cible["sha512"] is None:
                jeton = secrets.token_hex(16)
                self.reinitialisations[jeton] = cle
                return self._json(
                    200, {"success": True, "data": {"reason": "no password", "resetToken": jeton}}
                )
            if cible["sha512"] != demande.get("passwordSha512"):
                return self._erreur(403, "The username or password was incorrect.")
            jeton = secrets.token_hex(16)
            self.jetons_api[jeton] = cle
            return self._json(200, {"success": True, "data": {"tokenData": jeton, "userId": cle}})
        if methode == "PUT" and route == "resetPassword":
            demande = json.loads(corps)
            cle = self.reinitialisations.pop(str(demande.get("resetToken")), None)
            if cle is None:
                return self._erreur(401, "invalid reset token")
            if self.observateur_reset is not None:
                self.observateur_reset()
            self.utilisateurs[cle]["sha512"] = demande.get("passwordSha512")
            return self._json(200, {"success": True})
        if methode == "GET" and route.startswith("users/name/"):
            # `users/{idType}/{id}` (`UserApiEndpoints.cs:29-33`): `SingleUserEndpointLimits`,
            # 30 demandes par 180 s, puis 120 s de blocage, par adresse sans connexion.
            if self.limiteur.viole("single-user-api", qui_api or adresse, 180, 30, 120):
                return 429, "text/plain", b"You have been rate-limited."
            nom = urllib.parse.unquote(route[len("users/name/") :]).lower()
            cible = next((v for v in self.utilisateurs.values() if v["nom"].lower() == nom), None)
            if cible is None:
                return self._erreur(404, "The user could not be found.")
            return self._json(
                200, {"success": True, "data": {"username": cible["nom"], "role": cible["role"]}}
            )
        if methode == "GET" and route == "users/newest":
            # `NewestUsersCategory`: tous les utilisateurs, du plus récent au plus ancien
            # (`GetUsers`, `OrderByDescending(JoinDate)`), sans connexion; `UserListEndpointLimits`:
            # 30 demandes par 240 s, puis 180 s de blocage.
            if self.limiteur.viole("user-list", qui_api or adresse, 240, 30, 180):
                return 429, "text/plain", b"You have been rate-limited."
            if not self.montrer_les_utilisateurs:
                return self._erreur(404, "The requested resource was not found.")
            tous = list(self.utilisateurs.values())[::-1]
            debut = max(0, int(requete["skip"][0]) - 1) if "skip" in requete else 0
            nombre = max(0, min(100, int(requete["count"][0]))) if "count" in requete else 20
            page = tous[debut : debut + nombre]
            return self._json(
                200,
                {
                    "success": True,
                    "data": [{"username": u["nom"], "role": u["role"]} for u in page],
                    "listInfo": {"nextPageIndex": debut + nombre + 1, "totalItems": len(tous)},
                },
            )
        if methode == "GET" and route in ("levels/byUser", "levels/newest"):
            if self.limiteur.viole("level-list", qui_api or adresse, 240, 50, 180):
                return 429, "text/plain", b"You have been rate-limited."
            lecteur = self.utilisateurs[qui_api]["nom"] if qui_api else None
            tous = self.visibles(
                sorted(self.niveaux.values(), key=lambda n: -n["levelId"]), lecteur
            )
            if route == "levels/byUser":
                nom = (requete.get("u") or requete.get("username") or [None])[0]
                cible = self.utilisateur(nom) if nom else None
                if cible is None:
                    return self._erreur(404, "not found")
                tous = [n for n in tous if n["publisher"] == cible["nom"]]
            debut = max(0, int(requete["skip"][0]) - 1) if "skip" in requete else 0
            nombre = max(0, min(100, int(requete["count"][0]))) if "count" in requete else 20
            page = tous[debut : debut + nombre]
            return self._json(
                200,
                {
                    "success": True,
                    "data": [self._niveau_api(n) for n in page],
                    "listInfo": {"nextPageIndex": debut + nombre + 1, "totalItems": len(tous)},
                },
            )
        if methode == "GET" and route.startswith("levels/hash/"):
            if self.limiteur.viole("single-level-api", adresse, 300, 50, 240):
                return 429, "text/plain", b"You have been rate-limited."
            racine = route[len("levels/hash/") :]
            n = next((n for n in self.niveaux.values() if n["rootLevelHash"] == racine), None)
            if n is None:
                return self._erreur(404, "The level could not be found.")
            return self._json(200, {"success": True, "data": self._niveau_api(n)})
        if methode == "GET" and route.startswith("levels/id/"):
            if self.limiteur.viole("single-level-api", adresse, 300, 50, 240):
                return 429, "text/plain", b"You have been rate-limited."
            n = self.niveaux.get(int(route.rsplit("/", 1)[1]))
            if n is None:
                return self._erreur(404, "The level could not be found.")
            return self._json(200, {"success": True, "data": self._niveau_api(n)})
        if route.startswith("admin/levels/id/"):
            if u is None:
                return self._erreur(401, "not authenticated")
            if u["role"] < CURATEUR:
                return self._erreur(403, "You lack the permissions to access this endpoint.")
            reste = route[len("admin/levels/id/") :].split("/")
            n = self.niveaux.get(int(reste[0]))
            if n is None:
                return self._erreur(404, "The level could not be found.")
            if methode == "PATCH" and len(reste) == 1:
                demande = json.loads(corps)
                if "isReUpload" in demande:
                    n["isReUpload"] = bool(demande["isReUpload"])
                if "originalPublisher" in demande:
                    n["originalPublisher"] = demande["originalPublisher"]
                return self._json(200, {"success": True, "data": self._niveau_api(n)})
            if methode == "POST" and reste[1:] == ["teamPick"]:
                n["teamPicked"] = True
                return self._json(200, {"success": True})
        return self._erreur(404, "not found")

    def _jeu(self, methode, route, requete, entetes, corps, jeton_jeu):
        if methode == "POST" and route == "login":
            if not PATCHWORK.match(entetes.get("user-agent", "")):
                return 403, "text/plain", b"Forbidden"
            lu = lire_ticket(corps)
            if lu is None or lu["titre"] not in TITRES_JEUX:
                return 400, "text/plain", b"Bad Request"
            cle = next((k for k, v in self.utilisateurs.items() if v["nom"] == lu["npid"]), None)
            if cle is None:
                return 403, "text/plain", b"Forbidden"
            jeton = secrets.token_hex(24)
            self.jetons_jeu[jeton] = (cle, TITRES_JEUX[lu["titre"]])
            xml = (
                f"<loginResult><authTicket>MM_AUTH={jeton}</authTicket>"
                "<lbpEnvVer>faux</lbpEnvVer></loginResult>"
            )
            return 200, "text/xml", xml.encode()
        if jeton_jeu is None:
            return 403, "text/plain", b"Forbidden"
        cle, jeu = jeton_jeu
        u = self.utilisateurs[cle]
        if methode == "POST" and route == "publish":
            if self.limiteur.viole("level-publish", cle, 900, 15, 900):
                return 429, "text/plain", b"You have been rate-limited."
            if self.lecture_seule and u["role"] < TRUSTED:
                return 401, "text/plain", b"Unauthorized"
            return self._publier(corps, u, jeu)
        if methode == "GET" and route == "slots/mmpicks":
            if self.limiteur.viole("level-list", cle, 240, 50, 180):
                return 429, "text/plain", b"You have been rate-limited."
            choisis = [
                n for n in self.niveaux.values() if n["teamPicked"] and n["gameVersion"] <= jeu
            ]
            vus = self.visibles(choisis, u["nom"])
            if jeu == 0:
                vus = [n for n in vus if n["gameVersion"] == 0]
            return 200, "text/xml", self._slots(vus, requete, champs=False)
        if methode == "GET" and route == "slots/newest":
            # `NewestLevelsCategory`: les plus récents d'abord, filtrés par jeu comme mmpicks; un
            # sous-niveau ne paraît qu'à son éditeur.
            if self.limiteur.viole("level-list", cle, 240, 50, 180):
                return 429, "text/plain", b"You have been rate-limited."
            tous = sorted(self.niveaux.values(), key=lambda n: -n["levelId"])
            vus = self.visibles([n for n in tous if n["gameVersion"] <= jeu], u["nom"])
            if jeu == 0:
                vus = [n for n in vus if n["gameVersion"] == 0]
            return 200, "text/xml", self._slots(vus, requete, champs=True)
        return 404, "text/plain", b"Not Found"

    def _slots(self, vus: list[dict], requete: dict, champs: bool) -> bytes:
        """Une page d'une liste du jeu (`pageStart` compte depuis 1, comme Refresh)."""
        debut = max(0, int(requete.get("pageStart", ["1"])[0]) - 1)
        taille = max(0, min(100, int(requete.get("pageSize", ["20"])[0])))
        page = vus[debut : debut + taille]
        slots = "".join(
            f'<slot type="user"><id>{n["levelId"]}</id><name>{escape(n["title"])}</name>'
            + (
                f"<rootLevel>{n['rootLevelHash']}</rootLevel><playCount>{n['playCount']}</playCount>"
                if champs
                else ""
            )
            + "</slot>"
            for n in page
        )
        return (
            f'<slots total="{len(vus)}" hint_start="{debut + taille + 1}">{slots}</slots>'.encode()
        )

    def _publier(self, corps: bytes, u: dict, jeu: int):
        try:
            slot = ET.fromstring(corps)  # noqa: S314 -- un double d'essai, nourri par nos outils
        except ET.ParseError:
            return 400, "text/plain", b"Bad Request"
        racine = slot.findtext("rootLevel") or ""
        titre = _couper_utf16(slot.findtext("name") or "", 64)
        description = _couper_utf16(slot.findtext("description") or "", 512)
        mini, maxi = int(slot.findtext("minPlayers") or 1), int(slot.findtext("maxPlayers") or 4)
        aventure = (slot.findtext("isAdventurePlanet") or "false") == "true"
        if not (0 <= mini <= 4 and 0 <= maxi <= 4) or (aventure and jeu != 2):
            return 400, "text/plain", b"Bad Request"
        if any(n["rootLevelHash"] == racine for n in self.niveaux.values()):
            return 400, "text/plain", b"Bad Request"
        if not SHA1.match(racine):
            return 400, "text/plain", b"Bad Request"
        if racine not in self.magasin:
            return 404, "text/plain", b"Not Found"
        ident = self.ajouter_niveau(racine, titre, u["nom"], jeu)
        self.niveaux[ident]["description"] = description
        self.niveaux[ident]["iconHash"] = slot.findtext("icon") or "0"
        self.niveaux[ident]["isAdventure"] = aventure
        self.niveaux[ident]["isSubLevel"] = (slot.findtext("isSubLevel") or "false") == "true"
        return (
            200,
            "text/xml",
            f'<slot type="user"><id>{ident}</id><name>{escape(titre)}</name></slot>'.encode(),
        )


def lire_ticket(octets: bytes) -> dict | None:
    """Ce que Refresh lit d'un ticket non signé : version, NPID, service. Rien d'autre ne passe."""
    try:
        version, taille = struct.unpack_from(">II", octets, 0)
        if version != 0x21010000 or taille != len(octets) - 8:
            return None
        type_corps, taille_corps = struct.unpack_from(">HH", octets, 8)
        if type_corps != 0x3000:
            return None
        p, fin = 12, 12 + taille_corps
        champs = []
        while p < fin:
            t, n = struct.unpack_from(">HH", octets, p)
            champs.append((t, octets[p + 4 : p + 4 + n]))
            p += 4 + n
        if p != fin or len(champs) != 12:
            return None
        debut, expire = (struct.unpack(">Q", champs[i][1])[0] for i in (2, 3))
        maintenant = int(time.time() * 1000)
        if not debut <= maintenant <= expire:
            return None
        npid = champs[5][1].rstrip(b"\0").decode()
        service = champs[8][1].rstrip(b"\0").decode()
        if not (service.startswith("EP9000-") and service.endswith("_00")):
            return None
        return {"npid": npid, "titre": service[len("EP9000-") : -len("_00")]}
    except (struct.error, UnicodeDecodeError, IndexError):
        return None


# --- l'environnement d'un essai ------------------------------------------------------------------


class Banc:
    """Un dossier temporaire, un faux RPCN, un faux Refresh, et le vrai relais vers eux."""

    def __init__(self, magasin: set[str] | None = None, lecture_seule: bool = True) -> None:
        self._temporaire = tempfile.TemporaryDirectory(prefix="lbp-")
        self.dossier = Path(self._temporaire.name)
        self.horloge = Horloge()
        self.rpcn = FauxRpcn(self.dossier)
        self.refresh = FauxRefresh(self.horloge, magasin or set(), lecture_seule)

    def argv_relais(self) -> list[str]:
        return [
            "/usr/bin/python3",
            "-B",
            "-m",
            "moteurs.rpcs3.lbp.commun",
            "relais",
            "--refresh",
            self.refresh.url,
            "--rpcn",
            "127.0.0.1",
            "--port-rpcn",
            str(self.rpcn.port),
        ]

    def relais(self) -> commun.Relais:
        return commun.Relais(self.argv_relais(), self.dossier / "relais.err", cwd=commun.DEPOT)

    def fermer(self) -> None:
        self.refresh.fermer()
        self.rpcn.fermer()
        self._temporaire.cleanup()


def sha1(octets: bytes) -> str:
    return hashlib.sha1(octets, usedforsecurity=False).hexdigest()


def b64(octets: bytes) -> str:
    return base64.b64encode(octets).decode()


# --- profils et niveaux synthétiques -------------------------------------------------------------
#
# Aucun profil d'un jeu n'entre dans le dépôt : ceux-ci sont faits par le codec lui-même, à
# partir de son schéma, avec la révision des profils que le labo a lus. Ils prouvent la logique
# de l'outil des modèles ; que le jeu accepte le résultat, seul le labo final le prouve.

#: Tête, branche, révision de branche : LBP1 GOTY 1.30 (Leerdammer) et LBP2 1.33.
REVISIONS = {"lbp1": (0x272, 0x4C44, 0x17), "lbp2": (0x3F8, 0, 0)}
#: Les drapeaux de compression des deux jeux (entiers, vecteurs, matrices).
DRAPEAUX = 7


def _defaut(rev, kind):
    if isinstance(kind, str):
        if kind in ("u32", "s32", "u64", "s64", "bool", "u8", "i8", "i16", "i32f", "s64f"):
            return 0
        valeurs = {
            "f32": 0.0,
            "v4": [0.0] * 4,
            "sha1": "00" * 20,
            "wstr": "",
            "str": "",
            "bytearray": "",
            "desc": None,
        }
        if kind in valeurs:
            return valeurs[kind]
        if kind in ("intarray", "intarray_s", "longarray", "floatarray"):
            return []
        if kind in ("intvector", "intvector_s"):
            return {"w": None, "v": []}
        if kind == "res":
            return {"rf": 0 if rev.v > 0x22E else None, "d": None}
        if kind == "m44":
            return {"m": 0, "f": []}
        raise ValueError(kind)
    if kind[0] == "bytes":
        return "00" * kind[1]
    if kind[0] == "struct":
        return _defaut_struct(rev, kind[1])
    if kind[0] in ("array", "arrayref", "list"):
        return []
    if kind[0] == "ref":
        return None
    if kind[0] == "pair":
        return [_defaut(rev, kind[1]), _defaut(rev, kind[2])]
    raise ValueError(kind)


def _defaut_struct(rev, nom):
    return {champ: _defaut(rev, kind) for champ, kind in profil_local.SCHEMAS[nom](rev)}


def littlefart(jeu: str, **champs) -> bytes:
    """Un profil local tout à zéro de la révision de `jeu`, sauf `champs`."""
    tete, bid, brev = REVISIONS[jeu]
    rev = profil_local.Rev(tete, bid, brev, DRAPEAUX)
    profil = _defaut_struct(rev, "RLocalProfile")
    for nom, valeur in champs.items():
        if nom not in profil:
            raise KeyError(nom)
        profil[nom] = valeur
    ecrivain = profil_local.Ecrivain(rev)
    profil_local.ecrire_struct(ecrivain, "RLocalProfile", profil)
    ressource = {"magie": b"IPRe", "tete": tete, "bid": bid, "brev": brev, "drapeaux": DRAPEAUX}
    racine = profil_local.ecrire_ressource(
        {**ressource, "deps": []}, profil_local.compresser(bytes(ecrivain.b))
    )
    h = hashlib.sha1(racine, usedforsecurity=False).digest()
    cle = bytearray(0x84)
    struct.pack_into(">III", cle, 0, tete, (bid << 16) | brev, 1)
    struct.pack_into(">II", cle, 52, 0, 32)
    return profil_local.ecrire_far4(
        {"cle_brute": bytes(cle), "hashinate": b"\0" * 20}, {h: racine}, h
    )


#: La tête du `bigfart` de LBP3 1.26 lu au labo profil, et le GUID de décoration de sa planète.
TETE_LBP3, GUID_PLANETE = 0x21803F9, 250423


def bigfart(emplacements: list[dict] | None = None) -> bytes:
    """Un `bigfart` LBP3 : des zéros dans les données BPRb, puis la lune donnée (vide sinon)."""
    ressource = {"magie": b"BPRb", "head": TETE_LBP3, "bid": 0, "brev": 0, "flags": DRAPEAUX}
    ecrivain = profil_lune.Ecr(True)
    ecrivain.u32(len(emplacements or []))
    for s in emplacements or []:
        ecrivain.u32(s["id"][0])
        ecrivain.u32(s["id"][1])
        profil_lune.slot_ecrire(ecrivain, TETE_LBP3, s)
    donnees = b"\0" * 32 + bytes(ecrivain.b)
    bpr = profil_lune.ecrire_ressource(ressource, donnees, [(2, GUID_PLANETE, None, 9)])
    h = hashlib.sha1(bpr, usedforsecurity=False).digest()
    cle = {"head": TETE_LBP3, "branche": 0, "uid": 1, "copie_brut": 0, "root_type": 0, "root": h}
    return profil_lune.ecrire_far4(cle, {h: bpr})


def ressource(nom: str, dependances: list[bytes] = (), magie: bytes = b"LVLb") -> bytes:
    """Une ressource dont `entete` lit la table de dépendances SHA-1 ; `nom` la rend unique."""
    table = struct.pack(">I", len(dependances)) + b"".join(
        b"\x01" + d + struct.pack(">I", 9) for d in dependances
    )
    return magie + struct.pack(">II", 0x3F8, 16) + b"\0\0\0\0" + table + nom.encode()


def ranger(magasin: Path, octets: bytes) -> bytes:
    """Range `octets` dans le magasin, à la place que Refresh lit ; rend son SHA-1."""
    h = hashlib.sha1(octets, usedforsecurity=False).digest()
    chemin = profil_lune.chemin_magasin(magasin, h)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(octets)
    return h


def archive(chemin: Path, niveaux: list[dict]) -> None:
    """Un `dry.db` réduit aux colonnes que les outils lisent."""
    base = sqlite3.connect(chemin)
    base.execute(
        "CREATE TABLE slot (id INTEGER PRIMARY KEY, name TEXT, description TEXT, npHandle TEXT,"
        " rootLevel BLOB, icon BLOB, game INT, initiallyLocked INT, isSubLevel INT, background INT,"
        " shareable INT, authorLabels BLOB, leveltype TEXT, minPlayers INT, maxPlayers INT,"
        " isAdventurePlanet INT, heartCount INT, playCount INT, locationX INT, locationY INT)"
    )
    for n in niveaux:
        base.execute(
            "INSERT INTO slot VALUES (?,?,?,?,?,?,?,0,0,NULL,1,NULL,NULL,1,4,?,?,1,0,0)",
            (
                n["id"],
                n["nom"],
                "",
                n.get("np", "createur"),
                n["racine"],
                n.get("icone"),
                n.get("game", 2),
                int(n.get("aventure", False)),
                n["coeurs"],
            ),
        )
    base.commit()
    base.close()
