"""L'import des niveaux retenus dans Refresh, rejouable (`proposition.md` §3.9).

    /usr/bin/python3 -m moteurs.rpcs3.lbp.importer planifier --selection SEL --recu RECU \\
        --archive dry.db --magasin NIVEAUX --sortie PLAN
    /usr/bin/python3 -m moteurs.rpcs3.lbp.importer importer --plan PLAN --recu-import RECU \\
        [--config CONFIG] [--secrets DOSSIER]
    /usr/bin/python3 -m moteurs.rpcs3.lbp.importer chiffres --plan PLAN --recu-import RECU \\
        --archive dry.db

Pour l'opérateur, une fois, avant le premier allumage de l'unité des services.
Aucune salle ne charge ce module.

# planifier

La liste est `selection-5000/selection-retenue.json`, celle que le propriétaire
a décidée le 6 décembre 2026 (`liste-retenue.json`). Son empreinte est écrite
ici (`LISTE_RETENUE`) : une autre liste demande un changement de code, donc une
décision. Pour chaque niveau, la ligne de l'archive (`dry.db`, ouverte en
lecture seule) donne ce que la publication porte, comme le labo serveur
(`preparer_import.py`) : position, joueurs, type, icône, et une description
« Archive 2023 | créateur … | … coeurs | … parties » suivie de l'originale,
coupée pour tenir dans les 512 unités UTF-16 de Refresh ; le titre est coupé à
64 (`UgcLimits`). La racine de chaque niveau doit être dans le magasin avec son
SHA-1. Deux niveaux qui partagent une racine : le premier de la liste est
publié, les autres sont notés « même racine que … » et jamais essayés, car
Refresh refuse une racine déjà publiée.

# importer

0. Les services de l'unité doivent être arrêtés (commande `verifier`), sous le
   verrou commun des services, que l'import tient jusqu'à sa fin : sinon un refus
   (10) avant toute ligne de commande de Refresh, qui remplacerait le travailleur
   de fond du Refresh de l'unité, et avant tout conteneur. L'unité ne peut pas
   partir pendant l'import.
1. Les conteneurs propres à l'import démarrent (commandes `import` de la
   configuration, celles des services) : Refresh n'y est pas celui de l'unité.
2. `archive` (qui publie) et `nel3ab-import` (qui complète, rôle Curator) sont
   créés s'ils manquent. `archive` reçoit le rôle Trusted pour la publication,
   `nel3ab-import` le rôle Curator pour l'import ; tous deux reviennent au rôle
   ordinaire à la fin, quelle que soit l'étape qui l'arrête (`rendre_les_roles`) :
   en lecture seule, Trusted et au-dessus écrivent, et avec des tickets non
   vérifiés, un moteur compromis pourrait se présenter sous l'un de ces noms.
   Ce sont les deux seuls rôles de l'atelier, le temps de l'import : aucun
   administrateur.
3. La liste du serveur est lue d'abord (`levels/newest`, page par page) : toute
   racine déjà présente est sautée. Un second passage ne publie donc rien.
4. Publication par l'API du jeu, sous `archive`, avec un ticket NP non signé.
   Refresh permet 15 publications par 900 s et par utilisateur, dans un
   limiteur en mémoire (`PublishEndpoints.cs:27-31`) : l'outil redémarre son
   Refresh toutes les 15 publications, avant que le limiteur ne refuse.
5. L'API d'administration, sous `nel3ab-import` : `PATCH`
   (`isReUpload`, `originalPublisher`) et team pick, pour chaque niveau publié
   qui ne les a pas encore. Un 429 redémarre Refresh et reprend la demande.
6. Un reçu : l'empreinte du plan et de la liste, les nombres, la durée.

Le mot de passe de l'API de `nel3ab-import` est tiré au hasard et gardé dans
`<secrets>/import-api.json` (mode 600) avant d'être posé : un passage coupé le
retrouve. Aucun secret dans le journal ni sur une ligne de commande.

# chiffres

Le fichier des chiffres de l'archive que notre Refresh ajoute aux siens (ADR
D84), écrit dans `~/.local/share/nel3ab/lbp/chiffres-archive.json`
(`services.CHIFFRES`, dans le dossier figé de la maison) : cette commande en est
le seul écrivain. Les services n'ont pas à être arrêtés : le Refresh de l'unité
lit le fichier à son départ.

Il faut le reçu d'un import complet du même plan (`plan_sha256`), sans échec,
qui compte chaque niveau titulaire du plan comme publié ou déjà présent : les
chiffres ne couvrent que des niveaux que Refresh sert. Pour chacun, la ligne de
l'archive (ouverte en lecture seule) doit avoir sa racine et son jeu. Les
chiffres, rangés par la racine :

- `hearts` : `heartCount` ; `plays` : `playCount` (la somme des parties des
  trois jeux, vérifiée sur les 2 534 niveaux le 7 décembre 2026) ;
- `uniquePlays` : `uniquePlayCount` (celui de LBP2) plus `lbp1UniquePlayCount`
  et `lbp3UniquePlayCount` : l'archive ne garde pas qui a joué, un joueur venu
  de deux jeux compte deux fois ;
- `completions` : `completionCount` ; `yay` et `boo` : `thumbsup` et
  `thumbsdown` ;
- `lbp1StarRating` : `averageRating`, pour un niveau de LBP1 seulement, et
  seulement de 1 à 5 ; sinon null (LBP1 ne voit que ses niveaux, et LBP2 et LBP3
  n'affichent pas d'étoiles).

Pas de nombre d'avis, de commentaires ni de photos : aucun contenu derrière.
"""

import argparse
import contextlib
import hashlib
import json
import math
import re
import secrets
import sqlite3
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from moteurs.rpcs3.lbp import commun, services, signaux

#: L'empreinte de `selection-retenue.json`, décidée le 6 décembre 2026 à 16:31 UTC.
LISTE_RETENUE = "fd020b65ac7fe954128de92a97a607dcb4a66bbdad92440aa8e71d9fadaebea5"
TITRE_MAX, DESCRIPTION_MAX = 64, 512
#: `PublishEndpoints.cs:27-29` de Refresh v3.7.2 : 15 publications par 900 s et par utilisateur.
PUBLICATIONS_PAR_VIE = 15
ARCHIVE, EMAIL_ARCHIVE = "archive", "archive@nel3ab.invalid"
IMPORT, EMAIL_IMPORT = "nel3ab-import", "import@nel3ab.invalid"
#: Le fichier (mode 600) qui garde le mot de passe de l'API de `nel3ab-import`.
SECRET_API = "import-api.json"  # noqa: S105 -- un nom de fichier, pas un mot de passe
#: Ce que veut dire le code de la ligne de commande de Refresh quand un passage rend, avant
#: tout, les rôles d'un passage tué (`rendre_les_roles_laisses`).
SENS_DU_CODE = {
    0: "rendu",
    1: "utilisateur absent : rien à rendre",
    125: "réseau de la base absent : rien ne tourne encore, rien à rendre",
    139: "base injoignable : rien ne tourne, ce passage rendra ce qu'il donne",
}
#: Combien de 429 de suite sur la même demande avant d'abandonner.
ESSAIS_429 = 3
#: L'attente de Refresh après un redémarrage ; le labo serveur a vu 8 à 10 s.
PRET_DELAI_S, PRET_PAS_S = 180.0, 2.0
PAGE = 100
#: Les caractères qu'XML 1.0 refuse ; Refresh ne lirait pas la publication.
HORS_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿\ud800-\udfff]")
SHA1 = re.compile(r"^[0-9a-f]{40}$")


class PlanError(ValueError):
    """La liste, l'archive ou le magasin ne permettent pas un plan sûr."""


class ImportRefuseError(RuntimeError):
    """L'import n'a rien commencé : aucun conteneur lancé par lui, aucun rôle donné, rien
    publié. Code 10 (`commun.REFUS`)."""


class ImportRateError(RuntimeError):
    """L'import s'arrête après avoir commencé : Refresh, le relais, une commande ou un signal
    l'a arrêté. Les rôles sont rendus et les conteneurs arrêtés. Code 11 (`commun.RATE`)."""


# --- le plan -------------------------------------------------------------------------------------


def unites_utf16(texte: str) -> int:
    return len(texte.encode("utf-16-le", "surrogatepass")) // 2


def couper_utf16(texte: str, limite: int) -> str:
    """Le plus long début de `texte` qui tient en `limite` unités UTF-16, sans couper une paire."""
    sortie, unites = [], 0
    for caractere in texte:
        largeur = 2 if ord(caractere) > 0xFFFF else 1
        if unites + largeur > limite:
            break
        sortie.append(caractere)
        unites += largeur
    return "".join(sortie)


def propre(texte: str | None) -> str:
    return HORS_XML.sub("", texte or "")


def description(auteur: str, coeurs: int, parties: int, originale: str | None) -> str:
    """L'en-tête du labo serveur puis l'originale, coupée avec « ... » pour tenir dans 512."""
    tete = f"Archive 2023 | créateur {auteur} | {coeurs} coeurs | {parties} parties"
    corps = propre(originale).strip()
    if not corps:
        return couper_utf16(tete, DESCRIPTION_MAX)
    place = DESCRIPTION_MAX - unites_utf16(tete) - 2
    if unites_utf16(corps) > place:
        corps = couper_utf16(corps, place - 3).rstrip() + "..."
    return tete + "\n\n" + corps


def chemin_magasin(magasin: Path, sha1: str) -> Path:
    """`DryDataStore.GetPath` avec `UseFolderNames` : `dry23r<h0>/<h0h1>/<h2h3>/<sha1>`."""
    return magasin / f"dry23r{sha1[0]}" / sha1[:2] / sha1[2:4] / sha1


def dans_le_magasin(magasin: Path, sha1: str) -> bool:
    chemin = chemin_magasin(magasin, sha1)
    if not chemin.is_file():
        return False
    return hashlib.sha1(chemin.read_bytes(), usedforsecurity=False).hexdigest() == sha1


def lire_selection(selection: Path, recu: Path, attendu: str = LISTE_RETENUE) -> list[dict]:
    """La liste retenue, refusée si son empreinte ou ses comptes ne sont pas ceux du reçu décidé."""
    octets = selection.read_bytes()
    empreinte = hashlib.sha256(octets).hexdigest()
    lu_recu = json.loads(recu.read_text())
    if empreinte != attendu or lu_recu.get("sha256") != attendu:
        raise PlanError(f"liste d'empreinte {empreinte[:16]}…, pas celle décidée ({attendu[:16]}…)")
    niveaux = json.loads(octets)
    comptes = {jeu: sum(1 for n in niveaux if n["jeu"] == jeu) for jeu in commun.TITRES}
    if comptes != lu_recu.get("comptes") or len(niveaux) != lu_recu.get("total"):
        raise PlanError(f"comptes {comptes} différents du reçu {lu_recu.get('comptes')}")
    return niveaux


def planifier(niveaux: list[dict], archive: Path, magasin: Path) -> list[dict]:
    """Une entrée de plan par niveau de la liste, dans l'ordre de la liste."""
    connexion = sqlite3.connect(f"file:{archive}?mode=ro&immutable=1", uri=True)
    connexion.row_factory = sqlite3.Row
    plan, refus, premiers = [], [], {}
    try:
        for niveau in niveaux:
            ligne = connexion.execute("SELECT * FROM slot WHERE id = ?", (niveau["id"],)).fetchone()
            if ligne is None or ligne["rootLevel"] is None:
                refus.append(f"{niveau['id']}: absent de l'archive")
                continue
            racine = bytes(ligne["rootLevel"]).hex()
            if racine != niveau["racine"] or not SHA1.match(racine):
                refus.append(f"{niveau['id']}: racine différente de la liste")
                continue
            if not dans_le_magasin(magasin, racine):
                refus.append(f"{niveau['id']}: racine absente du magasin ou SHA-1 faux")
                continue
            icone_brute = ligne["icon"]
            icone = (
                bytes(icone_brute).hex()
                if icone_brute and len(icone_brute) == 20
                else niveau["icone"]
            )
            entree = {
                "id_archive": niveau["id"],
                "jeu": niveau["jeu"],
                "titre": couper_utf16(propre(ligne["name"]), TITRE_MAX),
                "description": description(
                    ligne["npHandle"], ligne["heartCount"], ligne["playCount"], ligne["description"]
                ),
                "auteur": ligne["npHandle"],
                "coeurs": ligne["heartCount"],
                "parties": ligne["playCount"],
                "racine": racine,
                "icone": icone,
                "icone_absente": bool(SHA1.match(icone)) and not dans_le_magasin(magasin, icone),
                "x": ligne["locationX"],
                "y": ligne["locationY"],
                "min": ligne["minPlayers"] or 1,
                "max": ligne["maxPlayers"] or 4,
                "verrouille": bool(ligne["initiallyLocked"]),
                "sous_niveau": bool(ligne["isSubLevel"]),
                "copiable": int(bool(ligne["shareable"])),
                "type": ligne["leveltype"] or "",
                "aventure": bool(ligne["isAdventurePlanet"]),
                "fond": ligne["background"],
                "meme_racine_que": premiers.get(racine),
            }
            premiers.setdefault(racine, niveau["id"])
            plan.append(entree)
    finally:
        connexion.close()
    if refus:
        raise PlanError(f"{len(refus)} niveaux refusés: " + "; ".join(refus[:10]))
    return plan


def ecrire_plan(sortie: Path, plan: list[dict], selection_sha256: str) -> str:
    """Le plan en JSON, et son empreinte, que le reçu d'import reprend."""
    contenu = json.dumps(
        {"selection_sha256": selection_sha256, "niveaux": plan}, ensure_ascii=False, indent=1
    ).encode()
    commun.ecrire_prive(sortie.parent, sortie.name, contenu)
    return hashlib.sha256(contenu).hexdigest()


def lire_plan(chemin: Path, attendu: str = LISTE_RETENUE) -> tuple[list[dict], str]:
    octets = commun.lire_sans_lien(chemin)
    contenu = json.loads(octets)
    if contenu.get("selection_sha256") != attendu:
        raise PlanError("plan tiré d'une autre liste que celle décidée")
    return contenu["niveaux"], hashlib.sha256(octets).hexdigest()


def slot_xml(n: dict) -> bytes:
    """Le corps de `/lbp/publish`, champ pour champ celui de l'importeur du labo serveur."""
    fond = f"<backgroundGUID>{n['fond']}</backgroundGUID>" if n["fond"] else ""
    return (
        '<slot type="user">'
        f"<name>{escape(n['titre'])}</name><description>{escape(n['description'])}</description>"
        f"<icon>{escape(n['icone'])}</icon><rootLevel>{n['racine']}</rootLevel>"
        f"<location><x>{n['x']}</x><y>{n['y']}</y></location>"
        f"<initiallyLocked>{str(n['verrouille']).lower()}</initiallyLocked>"
        f"<isSubLevel>{str(n['sous_niveau']).lower()}</isSubLevel>"
        f"<isAdventurePlanet>{str(n['aventure']).lower()}</isAdventurePlanet>"
        f"<shareable>{n['copiable']}</shareable><leveltype>{escape(n['type'])}</leveltype>"
        f"<minPlayers>{n['min']}</minPlayers><maxPlayers>{n['max']}</maxPlayers>{fond}"
        "</slot>"
    ).encode()


# --- Refresh par le relais -----------------------------------------------------------------------


class Lanceur:
    """Ce que l'import demande au côté conteneur. La production : `LanceurCommandes`."""

    def sans_l_unite(self) -> contextlib.AbstractContextManager[None]:
        """Les services de l'unité arrêtés, et gardés arrêtés jusqu'à la sortie du bloc;
        sinon ImportRefuseError."""
        raise NotImplementedError

    def demarrer(self) -> None:
        raise NotImplementedError

    def redemarrer_refresh(self) -> None:
        raise NotImplementedError

    def arreter(self) -> None:
        raise NotImplementedError

    def cli(self, arguments: list[str]) -> tuple[int, str]:
        raise NotImplementedError

    def relais(self) -> commun.Transport:
        raise NotImplementedError


class LanceurCommandes(Lanceur):
    """Les commandes `import` de la configuration, la ligne de commande de Refresh et le relais."""

    def __init__(self, config: commun.Config, erreurs: Path) -> None:
        if config.import_ is None or config.verrou_services is None:
            raise commun.ConfigError("la configuration n'a pas de commandes `import`")
        self._commandes = config.import_
        self._verrou = config.verrou_services
        self._cli = commun.CliRefresh(config.refresh_cli)
        self._relais = config.relais
        self._erreurs = erreurs
        #: Le descripteur du verrou commun, tenu dans `sans_l_unite`.
        self._tenu: int | None = None

    @contextlib.contextmanager
    def sans_l_unite(self) -> Iterator[None]:
        """Le verrou commun des services, pris sans attendre et tenu jusqu'à la sortie, puis la
        commande `verifier` (`services.import_verifier`). Les commandes `import` le reçoivent
        et le reprennent; un départ de l'unité, lui, l'attend puis refuse."""
        with contextlib.ExitStack() as pile:
            try:
                self._tenu = pile.enter_context(
                    commun.verrou(self._verrou.parent, self._verrou.name)
                )
            except commun.OccupeError as occupe:
                raise ImportRefuseError(
                    f"un départ, un arrêt ou une copie de l'unité est en cours ({occupe})"
                ) from occupe
            pile.callback(setattr, self, "_tenu", None)
            try:
                commun.executer_commande(self._commandes["verifier"], garder=self._tenu)
            except (commun.RelaisError, OSError, subprocess.SubprocessError) as erreur:
                raise ImportRefuseError(f"contrôle de l'unité : {erreur}") from erreur
            yield

    def demarrer(self) -> None:
        commun.executer_commande(self._commandes["demarrer"], garder=self._tenu)

    def redemarrer_refresh(self) -> None:
        commun.executer_commande(self._commandes["redemarrer_refresh"], garder=self._tenu)

    def arreter(self) -> None:
        commun.executer_commande(self._commandes["arreter"], garder=self._tenu)

    def cli(self, arguments: list[str]) -> tuple[int, str]:
        return self._cli(arguments)

    def relais(self) -> commun.Transport:
        return commun.Relais(self._relais, self._erreurs)


def jeton_jeu(reseau: commun.Transport, jeu: str, npid: str = ARCHIVE) -> str:
    """Le cookie `MM_AUTH=…` d'une connexion par l'API du jeu, ticket NP non signé."""
    titre = commun.TITRES[jeu]
    reponse = reseau.http(
        "POST",
        "/lbp/login",
        commun.ticket_np(npid, titre),
        {"User-Agent": commun.USER_AGENTS[jeu], "Content-Type": "application/octet-stream"},
    )
    if reponse.status != 200:
        raise ImportRateError(f"connexion de {npid} en {jeu}: {reponse.status}")
    ticket = ET.fromstring(reponse.corps).findtext("authTicket")  # noqa: S314 -- réponse de notre Refresh
    if not ticket:
        raise ImportRateError(f"connexion de {npid} en {jeu}: pas de ticket")
    return ticket


def json_de(reponse: commun.Reponse) -> Any:
    try:
        return json.loads(reponse.corps)
    except ValueError:
        return None


def pret(reseau: commun.Transport, dormir: Callable[[float], None], horloge: Callable[[], float]):
    """Attend que Refresh réponde. Un 429 est une réponse : le serveur écoute."""
    fin = horloge() + PRET_DELAI_S
    while True:
        statut = reseau.http("GET", "/api/v3/instance").status
        if statut in (200, 429):
            return
        if horloge() >= fin:
            raise ImportRateError(
                f"Refresh ne répond pas après {PRET_DELAI_S:.0f} s (dernier statut {statut})"
            )
        dormir(PRET_PAS_S)


def lister(route: str, demander: Callable[..., commun.Reponse]) -> list[dict]:
    """Tous les niveaux d'une catégorie de l'API v3, page par page (`skip` compte depuis 1)."""
    trouves: dict[int, dict] = {}
    debut = 0
    while True:
        reponse = demander("GET", f"/api/v3/levels/{route}&skip={debut + 1}&count={PAGE}")
        corps = json_de(reponse)
        if reponse.status != 200 or not isinstance(corps, dict):
            raise ImportRateError(f"liste {route}: {reponse.status}")
        page = corps.get("data") or []
        for niveau in page:
            trouves[int(niveau["levelId"])] = niveau
        total = (corps.get("listInfo") or {}).get("totalItems")
        debut += PAGE
        if len(page) < PAGE or (isinstance(total, int) and debut >= total):
            break
    return sorted(trouves.values(), key=lambda n: n["levelId"])


def sous_niveaux(plan: list[dict], demander: Callable[..., commun.Reponse]) -> list[dict]:
    """Les sous-niveaux du plan déjà publiés, cherchés un à un par leur racine (`levels/hash`).

    Refresh ne montre un sous-niveau dans une liste qu'à celui qui l'a publié
    (`FilterByLevelFilterSettings`, Refresh v3.7.2) : ni `levels/newest` ni
    `levels/byUser` lus sans être `archive` ne les donnent. Le plan en a 14.
    """
    trouves = []
    for n in plan:
        if not n["sous_niveau"] or n["meme_racine_que"] is not None:
            continue
        reponse = demander("GET", f"/api/v3/levels/hash/{n['racine']}")
        if reponse.status == 200:
            trouves.append((json_de(reponse) or {})["data"])
        elif reponse.status != 404:
            raise ImportRateError(f"recherche du sous-niveau {n['id_archive']}: {reponse.status}")
    return trouves


class Import:
    """Un passage d'import ; `dormir` et `horloge` sont ceux de l'essai, ou les vrais."""

    def __init__(
        self,
        plan: list[dict],
        lanceur: Lanceur,
        secrets_: Path,
        journal: commun.Journal,
        dormir: Callable[[float], None] = time.sleep,
        horloge: Callable[[], float] = time.monotonic,
    ) -> None:
        self.plan = plan
        self.lanceur = lanceur
        self.secrets = commun.dossier_prive(secrets_)
        self.journal = journal
        self.dormir = dormir
        self.horloge = horloge
        self.reseau: commun.Transport | None = None
        self.jeton_api: str | None = None
        self.jetons: dict[str, str] = {}
        self.redemarrages = 0
        self.publiees_dans_cette_vie = 0
        #: Les utilisateurs à qui ce passage a donné un rôle: `rendre_les_roles` ne tourne que
        #: s'il y en a.
        self.accordes: set[str] = set()
        #: Vrai dès que les conteneurs de l'import sont partis : ce qui l'arrête ensuite est un
        #: import arrêté (11), plus un refus (10).
        self.commence = False

    # -- outils -------------------------------------------------------------------------------

    def _reseau(self) -> commun.Transport:
        if self.reseau is None:
            raise ImportRateError("relais non ouvert")
        return self.reseau

    def redemarrer(self, raison: str) -> None:
        self.lanceur.redemarrer_refresh()
        self.redemarrages += 1
        self.jetons.clear()
        self.publiees_dans_cette_vie = 0
        self.journal(etape="redemarrage", raison=raison, numero=self.redemarrages)
        pret(self._reseau(), self.dormir, self.horloge)

    def demander(
        self, methode: str, chemin: str, corps: Any = None, api: bool = False
    ) -> commun.Reponse:
        """Une demande ; un 429 redémarre Refresh et la reprend, `ESSAIS_429` fois au plus."""
        for _ in range(ESSAIS_429 + 1):
            entetes = {"Content-Type": "application/json"} if corps is not None else {}
            if api and self.jeton_api:
                entetes["Authorization"] = self.jeton_api
            octets = None if corps is None else json.dumps(corps).encode()
            reponse = self._reseau().http(methode, chemin, octets, entetes)
            if reponse.status != 429:
                return reponse
            self.redemarrer("429")
        raise ImportRateError(f"{methode} {chemin}: 429 après {ESSAIS_429} redémarrages")

    def cli(self, arguments: list[str]) -> None:
        code, _ = self.lanceur.cli(arguments)
        self.journal(
            etape="refresh-cli", options=[a for a in arguments if a.startswith("--")], code=code
        )
        if code != 0:
            raise ImportRateError(f"ligne de commande de Refresh {arguments[0]}: code {code}")

    def utilisateur(self, nom: str, email: str) -> None:
        chemin = f"/api/v3/users/name/{nom}"
        if self.demander("GET", chemin).status == 200:
            return
        self.cli(["--new-user", "-u", nom, "-e", email])
        if self.demander("GET", chemin).status != 200:
            raise ImportRateError(f"l'utilisateur {nom} n'existe pas après sa création")

    def rendre_les_roles_laisses(self) -> None:
        """Juste après le contrôle de l'unité, les rôles qu'un passage tué (SIGKILL, une
        machine qui s'éteint) n'a pas rendus. Ses conteneurs tournent peut-être encore, et
        `demarrer` refusera plus bas :
        c'est sur leur base que la ligne de commande de Refresh les rend. Aucun code n'est
        une faute ici (SENS_DU_CODE) : un utilisateur qui n'existe pas encore (1), une base
        qu'aucun PostgreSQL ne sert (139), un réseau de la base qui n'existe pas encore (125,
        vu au labo final avant le tout premier départ) ; rien ne tourne alors, et ce passage
        rend lui-même à sa fin ce qu'il aura donné. La ligne du journal dit lequel."""
        for nom in (IMPORT, ARCHIVE):
            try:
                code, _ = self.lanceur.cli(["--set-default", "-u", nom])
                sens = SENS_DU_CODE.get(code, "code inattendu : lire la sortie de Refresh")
            except (OSError, subprocess.SubprocessError) as erreur:
                code, sens = f"{type(erreur).__name__}", "la commande n'a pas tourné"
            self.journal(etape="role-d-un-passage-d-avant", utilisateur=nom, code=code, sens=sens)

    def rendre_les_roles(self) -> None:
        """`nel3ab-import` et `archive` au rôle ordinaire, chacun tenté même si l'autre
        échoue, quelle que soit l'étape qui a arrêté l'import. Avec les tickets non
        vérifiés, n'importe quel moteur peut se présenter sous l'un de ces noms, et un rôle
        Trusted ou au-dessus écrit en lecture seule. Un rôle qui n'a pas pu être rendu
        arrête l'outil en le nommant; la vérification d'après (`verifier.py`) le voit aussi."""
        restes = []
        for nom in (IMPORT, ARCHIVE):
            try:
                self.cli(["--set-default", "-u", nom])
            except (ImportRateError, OSError, subprocess.SubprocessError) as erreur:
                restes.append(f"{nom} ({erreur})")
        if restes:
            raise ImportRateError(f"rôle non rendu, à retirer à la main: {'; '.join(restes)}")

    def connexion_api(self) -> None:
        """Le jeton de `nel3ab-import`, mot de passe gardé avant d'être posé."""
        try:
            secret = json.loads(commun.lire_sans_lien(self.secrets / SECRET_API))
        except FileNotFoundError:
            secret = {"sha512": hashlib.sha512(secrets.token_bytes(32)).hexdigest()}
            commun.ecrire_prive(self.secrets, SECRET_API, json.dumps(secret).encode())
        self.journal.interdire(secret["sha512"])
        identifiants = {"emailAddress": EMAIL_IMPORT, "passwordSha512": secret["sha512"]}
        donnees = (json_de(self.demander("POST", "/api/v3/login", identifiants)) or {}).get(
            "data"
        ) or {}
        if "resetToken" in donnees:
            pose = {"resetToken": donnees["resetToken"], "passwordSha512": secret["sha512"]}
            if self.demander("PUT", "/api/v3/resetPassword", pose).status != 200:
                raise ImportRateError("le mot de passe de l'API d'import n'a pas été posé")
            donnees = (json_de(self.demander("POST", "/api/v3/login", identifiants)) or {}).get(
                "data"
            ) or {}
        if "tokenData" not in donnees:
            raise ImportRateError(
                f"connexion à l'API refusée : {IMPORT} a un autre mot de passe que {SECRET_API}"
            )
        self.jeton_api = str(donnees["tokenData"])
        self.journal.interdire(self.jeton_api)

    # -- les étapes ---------------------------------------------------------------------------

    def racines_du_serveur(self) -> dict[str, int]:
        niveaux = lister("newest?", self.demander) + sous_niveaux(self.plan, self.demander)
        return {n["rootLevelHash"]: int(n["levelId"]) for n in niveaux}

    def publier(self, a_publier: list[dict], bilan: dict) -> dict[str, int]:
        publies: dict[str, int] = {}
        for n in a_publier:
            if self.publiees_dans_cette_vie >= PUBLICATIONS_PAR_VIE:
                self.redemarrer("lot")
            for _ in range(ESSAIS_429 + 1):
                if n["jeu"] not in self.jetons:
                    self.jetons[n["jeu"]] = jeton_jeu(self._reseau(), n["jeu"])
                self.publiees_dans_cette_vie += 1
                reponse = self._reseau().http(
                    "POST",
                    "/lbp/publish",
                    slot_xml(n),
                    {
                        "Cookie": self.jetons[n["jeu"]],
                        "User-Agent": commun.USER_AGENTS[n["jeu"]],
                        "Content-Type": "text/xml",
                    },
                )
                if reponse.status != 429:
                    break
                self.redemarrer("429")
            else:
                raise ImportRateError(
                    f"publication de {n['id_archive']}: 429 après {ESSAIS_429} redémarrages"
                )
            ident = None
            if reponse.status == 200:
                ident = int(ET.fromstring(reponse.corps).findtext("id") or 0) or None  # noqa: S314
            self.journal(
                etape="publier",
                id_archive=n["id_archive"],
                jeu=n["jeu"],
                status=reponse.status,
                refresh_id=ident,
            )
            if ident is None:
                bilan["echecs"].append({"id_archive": n["id_archive"], "status": reponse.status})
            else:
                publies[n["racine"]] = ident
        return publies

    def donner(self, arguments: list[str]) -> None:
        """Un rôle, noté AVANT la commande: une commande qui l'a posé puis a échoué est rendue
        comme les autres."""
        self.accordes.add(arguments[-1])
        self.cli(arguments)

    def a_completer(self) -> list[tuple[dict, dict, bool, bool]]:
        """Chaque niveau du plan déjà publié, lu sans rôle: (niveau de Refresh, entrée du plan,
        PATCH à faire, team pick à faire)."""
        par_racine = {n["racine"]: n for n in self.plan if n["meme_racine_que"] is None}
        publies = lister(f"byUser?u={ARCHIVE}", self.demander)
        vus = {n["rootLevelHash"] for n in publies}
        publies += [
            n for n in sous_niveaux(self.plan, self.demander) if n["rootLevelHash"] not in vus
        ]
        trouves = []
        for niveau in publies:
            n = par_racine.get(niveau["rootLevelHash"])
            if n is None:
                continue
            patch = not niveau.get("isReUpload") or niveau.get("originalPublisher") != n["auteur"]
            trouves.append((niveau, n, patch, not niveau.get("teamPicked")))
        return trouves

    def completer(self, a_completer: list[tuple[dict, dict, bool, bool]], bilan: dict) -> None:
        for niveau, n, patch, pick in a_completer:
            ident = int(niveau["levelId"])
            chemin = f"/api/v3/admin/levels/id/{ident}"
            if patch:
                corps = {"isReUpload": True, "originalPublisher": n["auteur"]}
                statut = self.demander("PATCH", chemin, corps, api=True).status
                self.journal(
                    etape="completer", id_archive=n["id_archive"], refresh_id=ident, patch=statut
                )
                if statut != 200:
                    bilan["echecs_completer"].append(
                        {"id_archive": n["id_archive"], "patch": statut}
                    )
            if pick:
                statut = self.demander("POST", chemin + "/teamPick", api=True).status
                self.journal(
                    etape="team-pick", id_archive=n["id_archive"], refresh_id=ident, status=statut
                )
                if statut != 200:
                    bilan["echecs_completer"].append(
                        {"id_archive": n["id_archive"], "pick": statut}
                    )

    def lancer(self) -> dict:
        """Un passage à la fois : deux imports lanceraient deux Refresh sur la même base.

        Un SIGTERM, SIGHUP ou SIGINT (une session SSH coupée, un `kill`) rend les rôles et
        arrête les conteneurs comme une exception : le premier devient `signaux.Interrompu`,
        les suivants sont tus jusqu'à la fin du nettoyage. Tout ce qui arrête l'import sort en
        ImportRefuseError s'il n'avait rien commencé, en ImportRateError sinon, avec le type
        et le message de la cause : jamais une trace de python ni son code 1."""
        try:
            with signaux.interruptible(), commun.verrou(self.secrets, ".verrou-import"):
                return self._lancer()
        except commun.OccupeError as occupe:
            raise ImportRefuseError(str(occupe)) from occupe
        except (ImportRefuseError, ImportRateError):
            raise
        except signaux.Interrompu as interruption:
            if self.commence:
                raise ImportRateError(
                    f"import {interruption} : rôles rendus et conteneurs arrêtés"
                ) from interruption
            raise ImportRefuseError(f"import {interruption} avant tout travail") from interruption
        # Large exprès : après le début, n'importe quelle erreur (un KeyError d'un secret
        # abîmé, un ParseError d'une réponse qui n'est pas du XML) est un import arrêté, que
        # l'opérateur doit lire avec son type, et pas le 1 d'une trace de python.
        except Exception as erreur:
            cause = f"{type(erreur).__name__}: {erreur}"
            if self.commence:
                raise ImportRateError(cause) from erreur
            raise ImportRefuseError(cause) from erreur

    def _lancer(self) -> dict:
        """D'abord les services de l'unité arrêtés, sous le verrou commun, tenu jusqu'à la fin:
        une ligne de commande de Refresh pendant que l'unité tourne remplacerait le travailleur
        de fond de son Refresh (`WorkerManager.cs:97`, labo final du 7 décembre 2026), et
        l'unité ne doit pas partir pendant l'import. Ensuite seulement la première ligne de
        commande de Refresh (`rendre_les_roles_laisses`) et les conteneurs."""
        with self.lanceur.sans_l_unite():
            self.journal(etape="unite", sens="services arrêtés, verrou commun tenu jusqu'à la fin")
            self.rendre_les_roles_laisses()
            return self._travailler()

    def _travailler(self) -> dict:
        debut = self.horloge()
        bilan: dict[str, Any] = {
            "niveaux_du_plan": len(self.plan),
            "meme_racine": [n["id_archive"] for n in self.plan if n["meme_racine_que"] is not None],
            "echecs": [],
            "echecs_completer": [],
            "completes": 0,
        }
        for n in self.plan:
            if n["meme_racine_que"] is not None:
                self.journal(
                    etape="meme-racine", id_archive=n["id_archive"], racine_de=n["meme_racine_que"]
                )
        try:
            self.lanceur.demarrer()
        except signaux.Interrompu:
            # La commande coupée a pu lancer un conteneur avant d'être tuée: `import-arreter`
            # n'arrête que ce qui existe.
            with contextlib.suppress(Exception):
                self.lanceur.arreter()
            raise
        except (commun.RelaisError, OSError, subprocess.SubprocessError) as erreur:
            raise ImportRefuseError(
                f"les conteneurs de l'import ne sont pas partis : {erreur}"
            ) from erreur
        self.commence = True
        try:
            with self.lanceur.relais() as reseau:
                self.reseau = reseau
                pret(reseau, self.dormir, self.horloge)
                self.utilisateur(ARCHIVE, EMAIL_ARCHIVE)
                self.utilisateur(IMPORT, EMAIL_IMPORT)
                try:
                    # Un rôle n'est donné que pour ce qui reste à faire: un passage où tout
                    # est déjà publié et complété n'en donne aucun (labo final du
                    # 7 décembre 2026, troisième passage: Trusted et Curator donnés pour rien).
                    presents = self.racines_du_serveur()
                    a_publier = [
                        n
                        for n in self.plan
                        if n["meme_racine_que"] is None and n["racine"] not in presents
                    ]
                    bilan["deja_presents"] = sum(
                        1
                        for n in self.plan
                        if n["meme_racine_que"] is None and n["racine"] in presents
                    )
                    bilan["publies"] = 0
                    if a_publier:
                        self.donner(["--set-trusted", "-u", ARCHIVE])
                        try:
                            bilan["publies"] = len(self.publier(a_publier, bilan))
                        finally:
                            # `archive` ne publie plus: Trusted lui est retiré dès maintenant.
                            self.cli(["--set-default", "-u", ARCHIVE])
                    a_completer = self.a_completer()
                    bilan["completes"] = len(a_completer)
                    if any(patch or pick for _niveau, _n, patch, pick in a_completer):
                        self.donner(["--set-curator", "-u", IMPORT])
                        self.connexion_api()
                        self.completer(a_completer, bilan)
                finally:
                    if self.accordes:
                        self.rendre_les_roles()
        finally:
            self.reseau = None
            self.lanceur.arreter()
        bilan["redemarrages"] = self.redemarrages
        bilan["duree_s"] = round(self.horloge() - debut, 1)
        return bilan


def importer(
    plan: list[dict],
    plan_sha256: str,
    lanceur: Lanceur,
    secrets_: Path,
    recu: Path,
    journal: commun.Journal,
    dormir: Callable[[float], None] = time.sleep,
    horloge: Callable[[], float] = time.monotonic,
) -> int:
    passage = Import(plan, lanceur, secrets_, journal, dormir, horloge)
    debut = commun.maintenant_utc()
    bilan = passage.lancer()
    contenu = {
        "debut_utc": debut,
        "fin_utc": commun.maintenant_utc(),
        "plan_sha256": plan_sha256,
        "selection_sha256": LISTE_RETENUE,
        **bilan,
    }
    try:
        commun.ecrire_prive(recu.parent, recu.name, json.dumps(contenu, indent=1).encode())
    except OSError as erreur:
        raise ImportRateError(f"import fait, reçu non écrit : {erreur}") from erreur
    journal(etape="recu", **{k: v for k, v in contenu.items() if not isinstance(v, list)})
    return commun.RATE if bilan["echecs"] or bilan["echecs_completer"] else 0


#: Le plus grand compte que Refresh range (un `int` de C#).
COMPTE_MAX = services.COMPTE_MAX


def version_des_statistiques(contenu: bytes) -> int:
    """`ArchiveLevelStatistics.StatisticsVersion` de la retouche : les quatre premiers octets du
    SHA-256 du fichier, le bit de signe posé. Refresh l'écrit dans son journal au départ."""
    brut = int.from_bytes(hashlib.sha256(contenu).digest()[:4], "big") | 0x8000_0000
    return brut - 2**32


def compte(ligne: sqlite3.Row, *colonnes: str) -> int:
    valeurs = [ligne[c] for c in colonnes]
    if not all(isinstance(v, int) and v >= 0 for v in valeurs) or sum(valeurs) > COMPTE_MAX:
        raise PlanError(f"{ligne['id']}: {'+'.join(colonnes)} vaut {valeurs}")
    return sum(valeurs)


def chiffres(
    plan: list[dict], plan_sha256: str, recu_brut: bytes, archive: Path
) -> tuple[dict, dict]:
    """Le contenu du fichier des chiffres, et son bilan pour le journal."""
    recu = json.loads(recu_brut)
    titulaires = [n for n in plan if n["meme_racine_que"] is None]
    if not isinstance(recu, dict) or recu.get("plan_sha256") != plan_sha256:
        raise PlanError("reçu d'import d'un autre plan")
    if recu.get("selection_sha256") != LISTE_RETENUE:
        raise PlanError("reçu d'import d'une autre liste que celle décidée")
    if recu.get("echecs") != []:
        raise PlanError(f"l'import a des échecs ({len(recu.get('echecs') or [])}) : le relancer")
    servis = [recu.get("publies"), recu.get("deja_presents")]
    if not all(isinstance(v, int) for v in servis) or sum(servis) != len(titulaires):
        raise PlanError(f"le reçu compte {servis} niveaux servis, le plan {len(titulaires)}")
    niveaux: dict[str, dict] = {}
    etoiles = 0
    connexion = sqlite3.connect(f"file:{archive}?mode=ro&immutable=1", uri=True)
    connexion.row_factory = sqlite3.Row
    try:
        for n in titulaires:
            ligne = connexion.execute(
                "SELECT * FROM slot WHERE id = ?", (n["id_archive"],)
            ).fetchone()
            if ligne is None or ligne["rootLevel"] is None:
                raise PlanError(f"{n['id_archive']} : absent de l'archive")
            if bytes(ligne["rootLevel"]).hex() != n["racine"] or n["racine"] in niveaux:
                raise PlanError(f"{n['id_archive']} : racine différente du plan, ou en double")
            if ligne["game"] != commun.VERSIONS[n["jeu"]]:
                raise PlanError(f"{n['id_archive']} : jeu {ligne['game']}, pas {n['jeu']}")
            note = ligne["averageRating"]
            lbp1 = n["jeu"] == "lbp1" and isinstance(note, float) and 1 <= note <= 5
            etoiles += lbp1
            niveaux[n["racine"]] = {
                "hearts": compte(ligne, "heartCount"),
                "plays": compte(ligne, "playCount"),
                "uniquePlays": compte(
                    ligne, "uniquePlayCount", "lbp1UniquePlayCount", "lbp3UniquePlayCount"
                ),
                "completions": compte(ligne, "completionCount"),
                "yay": compte(ligne, "thumbsup"),
                "boo": compte(ligne, "thumbsdown"),
                "lbp1StarRating": note if lbp1 else None,
            }
    finally:
        connexion.close()
    contenu = {
        "format": services.FORMAT_CHIFFRES,
        "source": {
            "plan_sha256": plan_sha256,
            "recu_sha256": hashlib.sha256(recu_brut).hexdigest(),
            "selection_sha256": LISTE_RETENUE,
            "archive_sha256": commun.sha256_fichier(archive),
        },
        "levels": niveaux,
    }
    bilan = {"niveaux": len(niveaux), "par_jeu": compter(titulaires), "etoiles_lbp1": etoiles}
    return contenu, bilan


def ecrire_chiffres(contenu: dict, maison: Path) -> tuple[Path, bytes]:
    """Le fichier dans le dossier figé de la maison, préparé par `preparer.py` (700). Il n'écrit
    qu'un fichier que Refresh accepterait (`services.lire_chiffres`, les règles de la retouche)."""
    figes = services.racines(maison).figes
    if figes.is_symlink() or not figes.is_dir():
        raise PlanError(f"{figes} manque : lancer preparer.py d'abord")
    octets = (json.dumps(contenu, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode()
    try:
        services.lire_chiffres(octets)
    except services.ChiffresError as refus:
        raise PlanError(f"Refresh refuserait ce fichier : {refus}") from refus
    return commun.ecrire_prive(figes, services.CHIFFRES, octets), octets


def lots(nombre: int) -> int:
    """Le nombre de redémarrages de publication pour `nombre` niveaux."""
    return max(0, math.ceil(nombre / PUBLICATIONS_PAR_VIE) - 1)


def compter(plan: Iterable[dict]) -> dict[str, int]:
    return {jeu: sum(1 for n in plan if n["jeu"] == jeu) for jeu in commun.TITRES}


def principal_chiffres(options: argparse.Namespace, maison: Path, journal: commun.Journal) -> int:
    """`chiffres` : 0 écrit, 10 refusé (rien n'est écrit)."""
    try:
        plan, empreinte = lire_plan(options.plan)
        recu = commun.lire_sans_lien(options.recu_import)
        contenu, bilan = chiffres(plan, empreinte, recu, options.archive)
        chemin, octets = ecrire_chiffres(contenu, maison)
    except (PlanError, OSError, ValueError, sqlite3.Error) as refus:
        sys.stderr.write(f"chiffres refusés, rien n'est écrit: {refus}\n")
        return commun.REFUS
    journal(
        etape="chiffres",
        fichier=str(chemin),
        sha256=hashlib.sha256(octets).hexdigest(),
        version_des_statistiques=version_des_statistiques(octets),
        **bilan,
    )
    return 0


def principal(arguments: list[str], maison: Path | None = None) -> int:
    analyse = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sous = analyse.add_subparsers(dest="action", required=True)
    p = sous.add_parser("planifier")
    p.add_argument("--selection", type=Path, required=True)
    p.add_argument("--recu", type=Path, required=True)
    p.add_argument("--archive", type=Path, required=True)
    p.add_argument("--magasin", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    i = sous.add_parser("importer")
    i.add_argument("--plan", type=Path, required=True)
    i.add_argument("--recu-import", type=Path, required=True)
    i.add_argument("--config", type=Path, default=commun.CONFIG)
    i.add_argument("--secrets", type=Path, default=commun.CONFIG.parent)
    c = sous.add_parser("chiffres")
    c.add_argument("--plan", type=Path, required=True)
    c.add_argument("--recu-import", type=Path, required=True)
    c.add_argument("--archive", type=Path, required=True)
    options = analyse.parse_args(arguments)
    journal = commun.Journal()
    try:
        if options.action == "planifier":
            niveaux = lire_selection(options.selection, options.recu)
            plan = planifier(niveaux, options.archive, options.magasin)
            empreinte = ecrire_plan(options.sortie, plan, LISTE_RETENUE)
            journal(
                etape="plan",
                niveaux=len(plan),
                par_jeu=compter(plan),
                meme_racine=sum(1 for n in plan if n["meme_racine_que"] is not None),
                racines_partagees=len(
                    {n["racine"] for n in plan if n["meme_racine_que"] is not None}
                ),
                icones_absentes=sum(1 for n in plan if n["icone_absente"]),
                sha256=empreinte,
            )
            return 0
        if options.action == "chiffres":
            return principal_chiffres(options, maison or Path.home(), journal)
        plan, empreinte = lire_plan(options.plan)
        config = commun.lire_config(options.config)
        lanceur = LanceurCommandes(config, options.recu_import.parent / "relais-import.err")
        return importer(plan, empreinte, lanceur, options.secrets, options.recu_import, journal)
    except (PlanError, commun.ConfigError, ImportRefuseError, OSError, ValueError) as refus:
        # Avant `importer`, ou dans lui avant le départ des conteneurs: rien n'a commencé.
        sys.stderr.write(f"import refusé avant tout travail: {refus}\n")
        return commun.REFUS
    except ImportRateError as rate:
        sys.stderr.write(f"import arrêté après le début du travail: {rate}\n")
        return commun.RATE


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:]))
