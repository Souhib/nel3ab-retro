"""Un compte RPCN et un utilisateur Refresh pour chaque personne du tailnet (décisions 4 et 5).

    /usr/bin/python3 -m moteurs.rpcs3.lbp.comptes synchroniser [--config CONFIG]

CONFIG vaut par défaut `~/.config/nel3ab/lbp/outils.json` (`commun.lire_config`).

Lancé par l'unité des services à chaque démarrage, après RPCN et Refresh
(`decisions-v3.md` §3.4), et à la main par l'opérateur. Jamais par une salle :
une salle n'a ni les accès de création de RPCN ni ceux de Refresh.

# Ce que fait `synchroniser`

1. Les personnes : les membres du tailnet, demandés à tailscaled par sa
   LocalAPI (`GET /localapi/v0/status` sur sa socket Unix), lus comme le salon
   les lit (`membres`, recopié de `identity.membres`). tailscaled injoignable :
   rien n'est créé et l'outil le dit (code 10).
2. Le nom de l'emplacement de chacun, `joueur-<clé>`, calculé comme le salon le
   calcule (`dossier_personnel`, recopié de `personnes.py`) et tenu par les
   mêmes vecteurs que le calcul du worker (`saves::person_key`,
   `core/crates/emulator/person-key-vectors.json`).
3. Une personne qui a déjà son fichier `<comptes>/<emplacement>.json` n'est pas
   touchée : le NPID est fixé à la création et jamais renommé.
4. Sinon, le NPID : le pseudo du salon (`people.json`, lu seulement), nettoyé en
   3 à 16 caractères `A-Z a-z 0-9 _ -` ; sans pseudo lisible, le nom que le
   salon propose (`identity.suggested_name`) ; sans rien de lisible, « joueur ».
   Un nom déjà pris, sans tenir compte de la casse comme RPCN
   (`UNIQUE(username COLLATE NOCASE)`), reçoit un suffixe numérique.
5. Un mot de passe tiré au hasard, gardé sous sa seule forme dérivée, et une
   adresse factice propre à la personne (RPCN en exige une, unique). Le tout est
   d'abord écrit dans `<comptes>/en-cours/<emplacement>.json` (mode 600) : une
   coupure entre RPCN et Refresh se reprend avec le même nom et le même mot de
   passe au passage suivant.
6. RPCN : la commande Create, puis une connexion qui prouve le compte. Un nom
   que RPCN dit pris se reprend si notre mot de passe s'y connecte (un passage
   coupé) ; sinon il appartient à un autre, et le nom suivant est essayé.
7. Refresh : l'utilisateur du même nom, par sa ligne de commande
   (`--new-user`, comme au labo serveur), puis relu par l'API.
8. Le fichier de compte, en dernier, mode 600 :
   `{"npid": ..., "mot_de_passe": "<64 hex majuscules>"}`.
9. À la fin du passage, s'il a lancé au moins une ligne de commande de Refresh,
   réussie ou non : le Refresh de l'unité redémarré, par la commande
   `redemarrer_refresh` d'outils.json (`services.py redemarrer-refresh`). Chaque
   ligne de commande crée le travailleur de fond de Refresh et efface celui du
   Refresh qui tourne, qui cesse alors son travail de fond (labo final du
   7 décembre 2026) ; le redémarrage lui en rend un. Un passage qui n'a rien
   créé ne redémarre rien.

Les recherches d'utilisateur dans Refresh (`users/name`, deux ou trois par
personne neuve) tiennent sa limite : au plus 29 par fenêtre glissante de 180 s,
et un 429 fait attendre le blocage et une fenêtre entière avant de reprendre
(RECHERCHES_MAX). Au premier passage d'un grand tailnet, l'attente peut dépasser
les 600 s que l'unité accorde à la synchronisation (`services.SYNCHRONISATION_S`) :
le passage coupé reprend au suivant, depuis ses en-cours.

Aucun mot de passe sur une ligne de commande : il va au relais par son entrée.
Le journal ne porte ni mot de passe, ni NPID, ni adresse : une personne y est
nommée par les 12 premiers caractères de l'empreinte de son adresse, celle que
le nom de son emplacement porte déjà.
"""

import argparse
import collections
import contextlib
import hashlib
import http.client
import json
import os
import socket
import subprocess
import sys
import time
import unicodedata
import urllib.parse
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from moteurs.rpcs3.lbp import commun

#: La socket de tailscaled, celle que le salon lit (`identity.TAILSCALED`).
TAILSCALED = Path("/var/run/tailscale/tailscaled.sock")
#: Le compte sous lequel tailscaled range les appareils étiquetés (`identity.ETIQUETES`).
ETIQUETES = "tagged-devices"
#: Les noms que les outils prennent eux-mêmes dans Refresh : `archive` publie
#: l'import, `nel3ab-import` le complète par l'API d'administration.
RESERVES = frozenset({"archive", "nel3ab-import"})
NOM_DE_REPLI = "joueur"
#: Combien de noms essayer pour une personne avant d'abandonner pour ce passage.
ESSAIS_DE_NOM = 20
PERMIS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-")
#: La recherche d'un utilisateur, `users/{idType}/{id}` de Refresh v3.7.2
#: (`UserApiEndpoints.cs:29-33`, `SingleUserEndpointLimits.cs`): 30 demandes par 180 s et
#: par adresse sans connexion (`GameRateLimitService.cs:33`), puis 120 s de blocage. Le 429
#: ne dit aucun délai (« You have been rate-limited. »): ce sont ces durées-là qui comptent.
#: Une personne neuve en coûte deux ou trois; la 11e d'un même passage recevait un 429
#: (relecture du 7 décembre 2026).
RECHERCHES_MAX, FENETRE_S, BLOCAGE_S = 30, 180.0, 120.0
#: Ce que le passage s'accorde dans toute fenêtre glissante: une de moins que la limite. Une
#: fenêtre glissante tenue tient aussi toute fenêtre fixe, quelle que soit celle de Bunkum.
RECHERCHES_PERMISES = RECHERCHES_MAX - 1
#: Une seconde de plus que chaque durée: la borne exacte du limiteur de Bunkum n'est pas lue.
MARGE_S = 1.0
#: Les 429 de suite sur la même recherche avant d'abandonner la personne, pour ce passage.
ESSAIS_429 = 3


# --- recopié du salon, tenu par les essais contre l'original et les vecteurs partagés -----------


@dataclass(frozen=True)
class Membre:
    """`identity.Membre` : une personne que tailscaled connaît."""

    login: str
    nom: str
    appareils: int
    en_ligne: bool
    partage: bool


def membres(statut: Mapping[str, Any]) -> list[Membre]:
    """`identity.membres`, ligne pour ligne : chaque compte avec un appareil, sans les étiquetés."""
    comptes = statut.get("User")
    if not isinstance(comptes, Mapping):
        return []
    appareils = [statut.get("Self"), *(dict(statut.get("Peer") or {}).values())]
    par_compte: dict[str, list[Mapping[str, Any]]] = {}
    for appareil in appareils:
        if isinstance(appareil, Mapping) and "UserID" in appareil:
            par_compte.setdefault(str(appareil["UserID"]), []).append(appareil)
    trouves: dict[str, Membre] = {}
    for numero, compte in comptes.items():
        if not isinstance(compte, Mapping):
            continue
        login = str(compte.get("LoginName") or "").strip().lower()
        siens = par_compte.get(str(numero), [])
        if not login or login == ETIQUETES or not siens:
            continue
        trouves[login] = Membre(
            login=login,
            nom=str(compte.get("DisplayName") or "").strip(),
            appareils=len(siens),
            en_ligne=any(bool(un.get("Online")) for un in siens),
            partage=all(bool(un.get("ShareeNode")) for un in siens),
        )
    return sorted(trouves.values(), key=lambda membre: membre.login)


def nom_propose(login: str, affiche: str) -> str:
    """`identity.suggested_name` : le prénom affiché, sinon ce qui précède l'arobase."""
    premier = affiche.split()[0] if affiche.split() else ""
    return premier or login.split("@")[0] or "quelqu'un"


#: `personnes.BLANCS_RUST` : la propriété Unicode White_Space, par points de code.
BLANCS_RUST = frozenset(
    chr(point)
    for point in (
        *range(0x09, 0x0E),
        0x20,
        0x85,
        0xA0,
        0x1680,
        *range(0x2000, 0x200B),
        0x2028,
        0x2029,
        0x202F,
        0x205F,
        0x3000,
    )
)
SANS_NOM = "sans-nom"
PREFIXE = 24


def cle(texte: str) -> str:
    """`personnes.cle` : lettres et chiffres ASCII en minuscules, le reste en tirets."""
    sortie: list[str] = []
    for caractere in texte:
        if caractere.isascii() and caractere.isalnum():
            sortie.append(caractere.lower())
        elif not sortie or sortie[-1] != "-":
            sortie.append("-")
    return "".join(sortie).strip("-") or SANS_NOM


def coupe_comme_rust(texte: str) -> str:
    debut, fin = 0, len(texte)
    while debut < fin and texte[debut] in BLANCS_RUST:
        debut += 1
    while fin > debut and texte[fin - 1] in BLANCS_RUST:
        fin -= 1
    return texte[debut:fin]


def empreinte(login: str) -> str:
    return hashlib.sha256(coupe_comme_rust(login).encode("utf-8")).hexdigest()


def dossier_personnel(login: str) -> str | None:
    """`personnes.dossier_personnel` : `joueur-<lisible>-<empreinte>`, rien sans lisible."""
    lisible = cle(login)
    if lisible == SANS_NOM:
        return None
    return f"joueur-{lisible[:PREFIXE]}-{empreinte(login)}"


# --- tailscaled et les pseudos -------------------------------------------------------------------


class _ConnexionUnix(http.client.HTTPConnection):
    def __init__(self, chemin: Path, delai: float) -> None:
        super().__init__("local-tailscaled.sock", timeout=delai)
        self._chemin = chemin

    def connect(self) -> None:
        flux = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            flux.settimeout(self.timeout)
            flux.connect(str(self._chemin))
        except OSError:
            flux.close()
            raise
        self.sock = flux


def tailnet(chemin: Path = TAILSCALED, delai: float = 2.0) -> list[Membre] | None:
    """Les membres du tailnet, ou rien si tailscaled ne répond pas comme prévu.

    Rien plutôt qu'une liste vide : « personne » et « je ne sais pas » ne
    mènent pas au même geste.
    """
    connexion = _ConnexionUnix(chemin, delai)
    try:
        connexion.request("GET", "/localapi/v0/status")
        reponse = connexion.getresponse()
        corps = reponse.read()
        if reponse.status != 200:
            return None
        statut = json.loads(corps)
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        connexion.close()
    return membres(statut) if isinstance(statut, Mapping) else None


def lire_pseudos(chemin: Path) -> dict[str, str]:
    """Les pseudos du salon, `{adresse: pseudo}`. Illisible : aucun pseudo, comme au salon."""
    try:
        trouve = json.loads(commun.lire_sans_lien(chemin))
    except (OSError, ValueError):
        return {}
    if not isinstance(trouve, dict):
        return {}
    return {str(k): str(v) for k, v in trouve.items() if isinstance(k, str) and isinstance(v, str)}


# --- le NPID -------------------------------------------------------------------------------------


def nettoyer(texte: str) -> str:
    """Un texte en NPID : accents retirés, le reste hors `A-Z a-z 0-9 _ -` en tiret, 16 au plus.

    Les tirets ne s'accumulent pas ; tirets et soulignés ne restent pas aux bords.
    Le résultat peut faire moins de 3 caractères : c'est à l'appelant d'en juger.
    """
    decompose = unicodedata.normalize("NFKD", texte)
    sortie: list[str] = []
    for caractere in decompose:
        if unicodedata.combining(caractere):
            continue
        if caractere in PERMIS:
            sortie.append(caractere)
        elif sortie and sortie[-1] != "-":
            sortie.append("-")
    return "".join(sortie).strip("-_")[:16].rstrip("-_")


def base_du_npid(pseudo: str | None, membre: Membre) -> tuple[str, str]:
    """Le nom de départ et d'où il vient : le pseudo, le nom proposé, ou le repli."""
    if pseudo:
        nettoye = nettoyer(pseudo)
        if len(nettoye) >= 3:
            return nettoye, "pseudo"
    propose = nettoyer(nom_propose(membre.login, membre.nom))
    if len(propose) >= 3:
        return propose, "nom-propose"
    return NOM_DE_REPLI, "repli"


def candidats(base: str) -> Iterable[str]:
    """`base`, puis `base2`, `base3`... coupés pour tenir dans 16 caractères."""
    yield base
    numero = 2
    while True:
        suffixe = str(numero)
        yield base[: 16 - len(suffixe)].rstrip("-_") + suffixe
        numero += 1


def choisir(base: str, pris: set[str]) -> str:
    """Le premier candidat libre ; `pris` est en minuscules."""
    for candidat in candidats(base):
        if candidat.lower() not in pris and candidat.lower() not in RESERVES:
            return candidat
    raise AssertionError("candidats() ne finit pas")  # pragma: no cover


def email_factice(login: str) -> str:
    """L'adresse que RPCN exige : unique par personne, d'un domaine inexistant. Tirée de
    l'empreinte de l'adresse de la personne, elle ne voyage que par l'entrée du relais,
    jamais sur une ligne de commande."""
    return f"lbp-{empreinte(login)[:24]}@nel3ab.invalid"


def email_refresh(npid: str) -> str:
    """L'adresse que `--new-user` de Refresh exige, sur la ligne de commande de son conteneur
    (visible dans `ps` et `docker inspect`) : tirée du seul NPID, le nom public que les autres
    joueurs voient (décision 5), elle n'en dit pas plus que lui. Unique comme lui, sans tenir
    compte de la casse ; le préfixe `lbp-` la tient loin de celles d'`archive` et de
    `nel3ab-import`."""
    return f"lbp-{npid.lower()}@nel3ab.invalid"


def compte_valide(contenu: Any) -> bool:
    if not isinstance(contenu, dict) or set(contenu) != {"npid", "mot_de_passe"}:
        return False
    npid, mot = contenu["npid"], contenu["mot_de_passe"]
    return (
        isinstance(npid, str)
        and 3 <= len(npid) <= 16
        and set(npid) <= PERMIS
        and isinstance(mot, str)
        and len(mot) == 64
        and all(c in "0123456789ABCDEF" for c in mot)
    )


# --- la synchronisation --------------------------------------------------------------------------


class RefusError(Exception):
    """Une personne n'a pas eu son compte à ce passage ; la raison ne porte aucun nom."""


def _lire_json(chemin: Path) -> Any:
    try:
        return json.loads(commun.lire_sans_lien(chemin))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return False


class Synchronisation:
    """Un passage : les comptes existants, ceux en cours, et la création des autres."""

    def __init__(
        self,
        comptes: Path,
        ouvrir: Callable[[], commun.Transport],
        cli: Callable[[list[str]], tuple[int, str]],
        journal: commun.Journal,
        dormir: Callable[[float], None] = time.sleep,
        horloge: Callable[[], float] = time.monotonic,
    ) -> None:
        self.dormir = dormir
        self.horloge = horloge
        #: L'heure de chaque recherche d'utilisateur de ce passage, la plus ancienne d'abord.
        self._recherches: collections.deque[float] = collections.deque()
        #: Les noms que ce passage vient de voir libres dans Refresh: pas de seconde recherche
        #: avant de les créer.
        self._libres: set[str] = set()
        self.comptes = commun.dossier_prive(comptes)
        self.en_cours = commun.dossier_prive(comptes / "en-cours")
        self._ouvrir = ouvrir
        self._transport: commun.Transport | None = None
        self.cli = cli
        self.journal = journal
        self.pris: set[str] = set()
        for dossier in (self.comptes, self.en_cours):
            for fichier in sorted(dossier.glob("joueur-*.json")):
                contenu = _lire_json(fichier)
                if isinstance(contenu, dict) and isinstance(contenu.get("npid"), str):
                    self.pris.add(contenu["npid"].lower())

    @property
    def reseau(self) -> commun.Transport:
        """Le relais, lancé au premier besoin : un passage où tout existe ne lance rien."""
        if self._transport is None:
            self._transport = self._ouvrir()
        return self._transport

    def fermer(self) -> None:
        if self._transport is not None:
            self._transport.fermer()

    def _attendre_une_place(self) -> None:
        """Attend, s'il le faut, qu'une recherche de plus tienne dans RECHERCHES_PERMISES
        par fenêtre glissante de FENETRE_S."""
        while True:
            maintenant = self.horloge()
            while self._recherches and maintenant - self._recherches[0] >= FENETRE_S + MARGE_S:
                self._recherches.popleft()
            if len(self._recherches) < RECHERCHES_PERMISES:
                return
            attente = self._recherches[0] + FENETRE_S + MARGE_S - maintenant
            self.journal(etape="attente", raison="limite de Refresh", secondes=round(attente, 1))
            self.dormir(attente)

    def _refresh_connait(self, npid: str) -> bool:
        chemin = "/api/v3/users/name/" + urllib.parse.quote(npid, safe="")
        for essai in range(ESSAIS_429 + 1):
            self._attendre_une_place()
            self._recherches.append(self.horloge())
            reponse = self.reseau.http("GET", chemin)
            if reponse.status == 200:
                return True
            if reponse.status == 404:
                return False
            if reponse.status != 429:
                raise RefusError(
                    f"Refresh a répondu {reponse.status} à la recherche d'un utilisateur"
                )
            if essai < ESSAIS_429:
                # Malgré le pas: une autre demande à la même adresse (un passage d'avant, un
                # autre outil). Le blocage, puis une fenêtre entière: plus aucune demande
                # d'avant ne compte, que Bunkum compte par fenêtre fixe ou glissante.
                attente = BLOCAGE_S + FENETRE_S + MARGE_S
                self.journal(etape="attente", raison="429 de Refresh", secondes=attente)
                self.dormir(attente)
                self._recherches.clear()
        raise RefusError(
            f"Refresh a répondu 429 à la recherche d'un utilisateur, {ESSAIS_429 + 1} fois de suite"
        )

    def _nouveau_nom(self, base: str) -> str:
        """Un nom libre chez nous et dans Refresh ; RPCN dira le reste à la création."""
        for _ in range(ESSAIS_DE_NOM):
            npid = choisir(base, self.pris)
            self.pris.add(npid.lower())
            if not self._refresh_connait(npid):
                self._libres.add(npid)
                return npid
        raise RefusError("aucun nom libre après plusieurs essais")

    def _rpcn(self, demande: dict, base: str, emplacement: str) -> tuple[dict, str]:
        """Crée le compte RPCN, ou reprend le nôtre ; rend la demande retenue et l'état."""
        for _ in range(ESSAIS_DE_NOM):
            cree = self.reseau.rpcn("creer", **demande)
            if cree["nom"] == "NoError":
                etat = "cree"
            elif cree["nom"] == "CreationExistingUsername":
                etat = "repris"
            elif cree["nom"] == "CreationExistingEmail":
                raise RefusError(
                    "RPCN a déjà un compte à l'adresse de cette personne, sous un autre nom"
                )
            else:
                raise RefusError(f"RPCN a refusé la création ({cree['nom']})")
            connexion = self.reseau.rpcn(
                "connexion", npid=demande["npid"], mot_de_passe=demande["mot_de_passe"]
            )
            if connexion["nom"] == "NoError":
                return demande, etat
            if etat == "cree":
                raise RefusError(
                    f"RPCN refuse la connexion du compte qu'il vient de créer ({connexion['nom']})"
                )
            # Le nom est à quelqu'un d'autre : le suivant, et l'en-cours le dit.
            demande = {**demande, "npid": self._nouveau_nom(base)}
            commun.ecrire_prive(self.en_cours, f"{emplacement}.json", json.dumps(demande).encode())
        raise RefusError("aucun nom libre dans RPCN après plusieurs essais")

    def _refresh(self, demande: dict) -> None:
        # Un nom que ce passage vient de voir libre n'est pas recherché une seconde fois; un
        # en-cours d'un passage d'avant l'est, il a pu être créé depuis.
        if demande["npid"] not in self._libres and self._refresh_connait(demande["npid"]):
            return
        # Seul le NPID, public, va sur cette ligne de commande: ni l'adresse de la personne,
        # ni le courriel que RPCN garde, ni le mot de passe.
        npid = demande["npid"]
        code, _ = self.cli(["--new-user", "-u", npid, "-e", email_refresh(npid)])
        # Ce qui a été fait, relu par l'API, et pas ce qui a été demandé.
        if not self._refresh_connait(demande["npid"]):
            raise RefusError(
                f"la ligne de commande de Refresh a rendu {code} sans créer l'utilisateur"
            )

    def une(self, membre: Membre, pseudos: Mapping[str, str]) -> dict:
        personne = empreinte(membre.login)[:12]
        emplacement = dossier_personnel(membre.login)
        if emplacement is None:
            return {"personne": personne, "etat": "sans-emplacement"}
        existant = _lire_json(self.comptes / f"{emplacement}.json")
        if existant is not None:
            if compte_valide(existant):
                # Un passage coupé après le fichier de compte laisse son en-cours : il ne sert plus.
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(self.en_cours / f"{emplacement}.json")
                return {"personne": personne, "etat": "deja"}
            return {
                "personne": personne,
                "etat": "refus",
                "raison": "fichier de compte illisible, laissé tel quel",
            }
        base, origine = base_du_npid(pseudos.get(membre.login), membre)
        en_cours = _lire_json(self.en_cours / f"{emplacement}.json")
        try:
            if isinstance(en_cours, dict) and set(en_cours) == {"npid", "mot_de_passe", "email"}:
                demande = en_cours
            else:
                demande = {
                    "npid": self._nouveau_nom(base),
                    "mot_de_passe": commun.mot_de_passe_neuf(),
                    "email": email_factice(membre.login),
                }
                commun.ecrire_prive(
                    self.en_cours, f"{emplacement}.json", json.dumps(demande).encode()
                )
            self.journal.interdire(demande["mot_de_passe"])
            demande, etat = self._rpcn(demande, base, emplacement)
            self._refresh(demande)
        except (RefusError, commun.RelaisError) as refus:
            return {"personne": personne, "etat": "refus", "raison": str(refus)}
        compte = {"npid": demande["npid"], "mot_de_passe": demande["mot_de_passe"]}
        commun.ecrire_prive(self.comptes, f"{emplacement}.json", json.dumps(compte).encode())
        os.unlink(self.en_cours / f"{emplacement}.json")
        return {"personne": personne, "etat": etat, "nom_venu_de": origine}


def synchroniser(
    personnes: list[Membre],
    pseudos: Mapping[str, str],
    comptes: Path,
    ouvrir: Callable[[], commun.Transport],
    cli: Callable[[list[str]], tuple[int, str]],
    journal: commun.Journal,
    dormir: Callable[[float], None] = time.sleep,
    horloge: Callable[[], float] = time.monotonic,
    *,
    redemarrer: Callable[[], object],
) -> int:
    """Un passage. `redemarrer` redémarre le Refresh de l'unité: appelé à la fin dès qu'une
    ligne de commande de Refresh a tourné, réussie ou non (`rendre_le_travailleur`)."""
    cli_comptee = _Comptee(cli)
    passage = Synchronisation(comptes, ouvrir, cli_comptee, journal, dormir, horloge)
    bilan: dict[str, int] = {}
    refus = None
    try:
        with commun.verrou(passage.comptes):
            for membre in personnes:
                ligne = passage.une(membre, pseudos)
                journal(etape="compte", **ligne)
                bilan[ligne["etat"]] = bilan.get(ligne["etat"], 0) + 1
    except commun.OccupeError as occupe:
        journal(etape="refus", raison=str(occupe))
        refus = commun.REFUS
    finally:
        passage.fermer()
        travailleur_rendu = rendre_le_travailleur(cli_comptee.lancees, redemarrer, journal)
    if refus is not None:
        return refus
    journal(etape="bilan", membres=len(personnes), **bilan)
    return commun.RATE if bilan.get("refus") or not travailleur_rendu else 0


class _Comptee:
    """La ligne de commande de Refresh, et combien de fois elle a été lancée."""

    def __init__(self, cli: Callable[[list[str]], tuple[int, str]]) -> None:
        self._cli = cli
        self.lancees = 0

    def __call__(self, arguments: list[str]) -> tuple[int, str]:
        # Comptée avant de tourner: une commande qui échoue a déjà construit son serveur.
        self.lancees += 1
        return self._cli(arguments)


def rendre_le_travailleur(
    lancees: int, redemarrer: Callable[[], object], journal: commun.Journal
) -> bool:
    """Le Refresh de l'unité redémarré si ce passage a lancé sa ligne de commande.

    Refresh v3.7.2 crée un travailleur de fond dès qu'il construit son serveur, ligne de
    commande comprise, et efface les autres: chaque `--new-user` arrêtait le travail de fond
    du Refresh de l'unité (nettoyage, statistiques, Cool Levels, fin des sanctions) jusqu'à
    son redémarrage (labo final du 7 décembre 2026, « Worker is shutting down as we've been
    replaced »). Un passage qui n'a rien créé ne redémarre rien. Rend faux si le redémarrage
    a échoué: le journal le dit, et l'outil sort sur 11. Réussi, le journal garde ce que la
    commande a dit (`commun.executer_commande`), quand elle le rend."""
    if not lancees:
        return True
    try:
        dit = redemarrer()
    except (commun.RelaisError, OSError, subprocess.SubprocessError) as erreur:
        journal(etape="refresh", lignes_de_commande=lancees, redemarre=False, raison=str(erreur))
        return False
    sortie = {"sortie": dit} if isinstance(dit, list) else {}
    journal(etape="refresh", lignes_de_commande=lancees, redemarre=True, **sortie)
    return True


def principal(arguments: list[str]) -> int:
    analyse = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    analyse.add_argument("action", choices=("synchroniser",))
    analyse.add_argument("--config", type=Path, default=commun.CONFIG)
    options = analyse.parse_args(arguments)
    journal = commun.Journal()
    try:
        config = commun.lire_config(options.config)
    except commun.ConfigError as erreur:
        sys.stderr.write(f"comptes: configuration refusée: {erreur}\n")
        return commun.REFUS
    personnes = tailnet(config.tailscaled)
    if personnes is None:
        sys.stderr.write("comptes: tailscaled ne répond pas ; aucun compte créé\n")
        return commun.REFUS
    erreurs = config.comptes.parent / "relais-comptes.err"
    try:
        return synchroniser(
            personnes,
            lire_pseudos(config.personnes),
            config.comptes,
            lambda: commun.Relais(config.relais, erreurs),
            commun.CliRefresh(config.refresh_cli),
            journal,
            redemarrer=lambda: commun.executer_commande(config.redemarrer_refresh),
        )
    except commun.ConfigError as erreur:
        sys.stderr.write(f"comptes: {erreur}\n")
        return commun.REFUS


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:]))
