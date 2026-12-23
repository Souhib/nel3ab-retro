"""La liaison de chaque joueur, vue du serveur: ce que le noyau sait de ses connexions.

# Le trou que ça bouche

Le 6 décembre 2026, le joueur de la place 2 a eu des images figées jusqu'à
1,5 s et ses appuis revenaient jusqu'à 3,9 s plus tard, pendant que le joueur
de la place 1 n'avait rien. La boîte noire ne gardait qu'un compteur pour toute
la machine (218 segments TCP retransmis par seconde à 20:14:22): rien ne disait
si les paquets de CE joueur se perdaient en route, si son navigateur ne lisait
pas assez vite, ou si sa liaison plafonnait.

# Ce qu'on lit

Caddy tient les connexions des joueurs sur l'adresse Tailscale de la machine,
port 443 (`deploy/Caddyfile`, `bind`). Le noyau garde pour chacune un
`tcp_info`: l'aller-retour lissé et son écart, les octets envoyés et
retransmis, les paquets perdus, le débit livré, et le temps où l'envoi a été
freiné par la fenêtre du destinataire (`rwnd_limited`: son navigateur ou sa
machine ne vide pas assez vite) ou par le tampon d'envoi. On le demande par
netlink (`sock_diag`), comme `ss -ti`, sans lancer de programme, à chaque
relevé (toutes les deux secondes en partie), de deux façons: voir plus bas.

Seules comptent les connexions dont l'adresse locale est dans le tailnet et le
port local celui de Caddy: Traefik sert d'autres sites sur 443 ailleurs, et
leurs visiteurs ne sont pas des joueurs.

# Ce que ça coûte, et pourquoi deux sortes de demandes

Demander TOUTES les connexions fait parcourir au noyau toute sa table de
connexions, quel que soit leur nombre: 21,1 ms de processeur pour 85 connexions
sur lgf (médiane de trente, le 6 décembre 2026, partie de Smash en cours, en
priorité 19), dont 1,1 ms de décodage, autant que tout le reste d'un relevé. On
ne fait donc cet inventaire que toutes les `DECOUVERTE_S` secondes, ou quand
une connexion connue a disparu (un joueur qui se reconnecte). Entre deux, on
demande chaque connexion connue par son identité exacte (adresses, ports,
cookie): le noyau la trouve sans parcourir sa table, 0,28 ms pour les 14
connexions de trois pages (médiane de cinquante). Sur soixante relevés de deux
secondes, `Liaisons.prendre` a coûté 0,52 ms en médiane hors inventaire, 21,6 ms
avec, 1,98 ms en moyenne. Une connexion nouvelle attend l'inventaire suivant
pour être relevée.

# Relier une connexion à une place, sans rien en écrire

L'adresse du pair est une adresse du tailnet. tailscaled dit à qui elle est
(`identity.whois`, la question que le salon pose déjà), et les mesures des pages,
dans le journal du salon, disent quelle place ce compte tient dans quelle salle.
Le relevé n'écrit que la salle et la place: ni l'adresse, ni le compte. Une
connexion qu'on ne relie à aucune place s'écrit sans place.

Ce que ça ne sait pas faire: une même personne sur deux appareils a deux
adresses, chacune reliée aux places de son compte. Le relevé les écrit toutes
les deux avec les mêmes places.
"""

import ipaddress
import os
import socket
import struct
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import httpx

from nel3ab_control.connection import route_of
from nel3ab_control.identity import TAILSCALED, _with_port

#: netlink, la famille qui parle des sockets (`linux/sock_diag.h`).
NETLINK_SOCK_DIAG = 4
SOCK_DIAG_BY_FAMILY = 20
NLM_F_REQUEST = 0x01
NLM_F_DUMP = 0x300
NLMSG_ERROR = 2
NLMSG_DONE = 3
#: L'attribut qui porte le `tcp_info` (`linux/inet_diag.h`).
INET_DIAG_INFO = 2
TCP_ESTABLISHED = 1

#: `struct nlmsghdr`, puis `struct inet_diag_msg`: tailles fixées par l'ABI du noyau.
ENTETE = struct.Struct("=IHHII")
MESSAGE = struct.Struct("=BBBB HH 16s16s I II IIIII")
assert ENTETE.size == 16 and MESSAGE.size == 72  # noqa: S101 - l'ABI, pas une donnée

#: Les champs de `struct tcp_info` qu'on garde, par leur décalage dans la
#: structure (`linux/tcp.h`, noyau 7.0). Un `tcp_info` plus court qu'un champ
#: (un noyau plus ancien) laisse ce champ absent. Un essai de `test_liaisons.py`
#: (`test_les_decalages_du_tcp_info_disent_les_octets_vraiment_envoyes`) compare
#: ces décalages à de vraies connexions dont il connaît les octets envoyés.
TCP_INFO: dict[str, tuple[int, str]] = {
    "unacked": (24, "I"),
    "lost": (32, "I"),
    "rtt_us": (68, "I"),
    "rttvar_us": (72, "I"),
    "snd_cwnd": (80, "I"),
    "total_retrans": (100, "I"),
    "bytes_acked": (120, "Q"),
    "notsent_bytes": (144, "I"),
    "min_rtt_us": (148, "I"),
    "delivery_rate": (160, "Q"),
    "busy_us": (168, "Q"),
    "rwnd_limited_us": (176, "Q"),
    "sndbuf_limited_us": (184, "Q"),
    "bytes_sent": (200, "Q"),
    "bytes_retrans": (208, "Q"),
}

#: Les adresses du tailnet: Tailscale donne ses adresses dans ces deux plages.
TAILNET = (
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("fd7a:115c:a1e0::/48"),
)

#: Combien de temps une place vue dans le journal du salon reste liée à son
#: compte: les pages écrivent leurs mesures toutes les dix secondes.
PLACE_GARDEE = timedelta(seconds=60)

#: Combien de temps garder la réponse de tailscaled pour une adresse: une
#: adresse du tailnet ne change pas de propriétaire pendant une partie. Une
#: question sans réponse se repose plus tôt.
QUI_GARDE_S = 600.0
QUI_ECHEC_S = 60.0

#: Tous les combien de secondes refaire l'inventaire complet des connexions.
DECOUVERTE_S = 30.0


@dataclass(frozen=True)
class Connexion:
    """Une connexion établie, telle que le noyau la décrit."""

    cookie: int
    local: str
    port_local: int
    pair: str
    port_pair: int
    info: dict[str, int]


def demande(famille: int, sequence: int = 1) -> bytes:
    """Le message netlink qui demande toutes les connexions TCP établies d'une famille."""
    corps = struct.pack(
        "=BBBBI", famille, socket.IPPROTO_TCP, 1 << (INET_DIAG_INFO - 1), 0, 1 << TCP_ESTABLISHED
    )
    # `inet_diag_sockid` vide: ports, adresses, interface; le cookie « aucun ».
    identite = bytes(4 + 16 + 16 + 4) + struct.pack("=II", 0xFFFFFFFF, 0xFFFFFFFF)
    charge = corps + identite
    return (
        ENTETE.pack(
            ENTETE.size + len(charge), SOCK_DIAG_BY_FAMILY, NLM_F_REQUEST | NLM_F_DUMP, sequence, 0
        )
        + charge
    )


def demande_une(connexion: "Connexion", sequence: int = 1) -> bytes:
    """Le message netlink qui demande UNE connexion par son identité exacte.

    Sans `NLM_F_DUMP`: le noyau la cherche dans sa table par ses adresses et ses
    ports, et vérifie le cookie, qui distingue une connexion de celle qui
    reprendrait les mêmes adresses et ports après elle.
    """
    famille = socket.AF_INET6 if ":" in connexion.local else socket.AF_INET
    corps = struct.pack(
        "=BBBBI", famille, socket.IPPROTO_TCP, 1 << (INET_DIAG_INFO - 1), 0, 1 << TCP_ESTABLISHED
    )
    identite = (
        struct.pack("!HH", connexion.port_local, connexion.port_pair)
        + socket.inet_pton(famille, connexion.local).ljust(16, b"\0")
        + socket.inet_pton(famille, connexion.pair).ljust(16, b"\0")
        + struct.pack("=III", 0, connexion.cookie & 0xFFFFFFFF, connexion.cookie >> 32)
    )
    charge = corps + identite
    return (
        ENTETE.pack(ENTETE.size + len(charge), SOCK_DIAG_BY_FAMILY, NLM_F_REQUEST, sequence, 0)
        + charge
    )


def _adresse(famille: int, brute: bytes) -> str:
    if famille == socket.AF_INET:
        return str(ipaddress.IPv4Address(brute[:4]))
    return str(ipaddress.IPv6Address(brute))


def _tcp_info(donnees: bytes) -> dict[str, int]:
    champs: dict[str, int] = {}
    for nom, (decalage, forme) in TCP_INFO.items():
        taille = struct.calcsize("=" + forme)
        if len(donnees) >= decalage + taille:
            champs[nom] = struct.unpack_from("=" + forme, donnees, decalage)[0]
    return champs


class NetlinkRefuseError(OSError):
    """Le noyau a refusé la demande; son code est celui d'`errno`."""


def analyser(reponse: bytes) -> tuple[list[Connexion], bool]:
    """Les connexions d'une réponse netlink, et vrai si la réponse est finie.

    Une réponse arrive en plusieurs datagrammes; `NLMSG_DONE` dit le dernier.
    """
    connexions: list[Connexion] = []
    position = 0
    while position + ENTETE.size <= len(reponse):
        longueur, genre, _, _, _ = ENTETE.unpack_from(reponse, position)
        if longueur < ENTETE.size or position + longueur > len(reponse):
            break
        if genre == NLMSG_DONE:
            return connexions, True
        if genre == NLMSG_ERROR:
            (code,) = struct.unpack_from("=i", reponse, position + ENTETE.size)
            raise NetlinkRefuseError(-code, os.strerror(-code) if code else "erreur netlink")
        debut = position + ENTETE.size
        if longueur >= ENTETE.size + MESSAGE.size:
            (
                famille,
                etat,
                _,
                _,
                port_local,
                port_pair,
                local,
                pair,
                _,
                cookie_bas,
                cookie_haut,
                *_reste,
            ) = MESSAGE.unpack_from(reponse, debut)
            info: dict[str, int] = {}
            attribut = debut + MESSAGE.size
            fin = position + longueur
            while attribut + 4 <= fin:
                taille, type_ = struct.unpack_from("=HH", reponse, attribut)
                if taille < 4:
                    break
                if type_ == INET_DIAG_INFO:
                    info = _tcp_info(reponse[attribut + 4 : attribut + taille])
                attribut += (taille + 3) & ~3
            # Une demande exacte rend aussi une connexion qui se ferme (FIN_WAIT,
            # TIME_WAIT): elle n'est plus celle d'un joueur.
            if etat != TCP_ESTABLISHED:
                position += (longueur + 3) & ~3
                continue
            # Les ports sont en ordre réseau; le reste dans l'ordre de la machine.
            connexions.append(
                Connexion(
                    cookie=cookie_bas | (cookie_haut << 32),
                    local=_adresse(famille, local),
                    port_local=socket.ntohs(port_local),
                    pair=_adresse(famille, pair),
                    port_pair=socket.ntohs(port_pair),
                    info=info,
                )
            )
        position += (longueur + 3) & ~3
    return connexions, False


def connexions_tcp() -> list[Connexion]:
    """Toutes les connexions TCP établies de la machine, IPv4 et IPv6."""
    toutes: list[Connexion] = []
    with socket.socket(socket.AF_NETLINK, socket.SOCK_DGRAM, NETLINK_SOCK_DIAG) as lien:
        lien.settimeout(1.0)
        for sequence, famille in enumerate((socket.AF_INET, socket.AF_INET6), start=1):
            lien.send(demande(famille, sequence))
            fini = False
            while not fini:
                lues, fini = analyser(lien.recv(1 << 16))
                toutes.extend(lues)
    return toutes


def relire(connexions: Iterable["Connexion"]) -> list["Connexion"]:
    """Les mêmes connexions relues une par une; une connexion fermée manque."""
    relues: list[Connexion] = []
    with socket.socket(socket.AF_NETLINK, socket.SOCK_DGRAM, NETLINK_SOCK_DIAG) as lien:
        lien.settimeout(1.0)
        for sequence, connexion in enumerate(connexions, start=1):
            lien.send(demande_une(connexion, sequence))
            try:
                lues, _ = analyser(lien.recv(1 << 16))
            except NetlinkRefuseError:
                # ENOENT pour une connexion fermée depuis l'inventaire, et aussi
                # pour une remplacée (autre cookie): mesuré le 6 décembre 2026
                # sur le noyau 7.0, les deux rendent le même code.
                continue
            relues.extend(lues)
    return relues


def du_tailnet(adresse: str) -> bool:
    try:
        ip = ipaddress.ip_address(adresse)
    except ValueError:
        return False
    return any(ip in reseau for reseau in TAILNET)


def qui_tailscaled(adresse: str) -> str | None:
    """Le compte derrière une adresse du tailnet, par tailscaled, ou rien.

    La version synchrone de `identity.whois`: la boucle de la boîte noire n'est
    pas asynchrone. Une demi-seconde au plus, et une seule fois par adresse tant
    que la réponse est gardée.
    """
    try:
        transport = httpx.HTTPTransport(uds=TAILSCALED)
        with httpx.Client(transport=transport, timeout=0.5) as client:
            reponse = client.get(
                "http://local-tailscaled.sock/localapi/v0/whois",
                params={"addr": _with_port(adresse)},
            )
        if reponse.status_code != 200:
            return None
        profil = reponse.json().get("UserProfile") or {}
    except (OSError, ValueError, httpx.HTTPError):
        return None
    login = str(profil.get("LoginName") or "").strip().lower()
    return login or None


def trajets(client: httpx.Client) -> dict[str, Any]:
    """Un état local par tour pour toutes les places. Ne jamais journaliser son contenu."""
    try:
        reponse = client.get("http://local-tailscaled.sock/localapi/v0/status")
        reponse.raise_for_status()
        etat = reponse.json()
    except (OSError, ValueError, httpx.HTTPError):
        return {}
    return etat if isinstance(etat, dict) else {}


class Places:
    """Quelle place chaque compte tient, d'après les mesures des pages.

    Le compte ne reste qu'en mémoire: il sert à relier une connexion à sa place,
    et le relevé n'écrit que la place.
    """

    def __init__(self) -> None:
        self._vues: dict[str, dict[tuple[int, int], datetime]] = {}

    def lire(self, ligne: dict[str, Any]) -> None:
        if ligne.get("quoi") != "mesures" or ligne.get("banc"):
            return
        login = ligne.get("login")
        salle = (
            (ligne.get("salle") or {}).get("numéro")
            if isinstance(ligne.get("salle"), dict)
            else None
        )
        vu = ligne.get("vu")
        # Le salon n'écrit que ce que la page envoie: un champ d'une autre forme
        # ne doit pas arrêter le tour de la boîte noire qui lit cette ligne.
        manette = vu.get("manette") if isinstance(vu, dict) else None
        place = manette.get("place") if isinstance(manette, dict) else None
        try:
            quand = datetime.fromisoformat(str(ligne.get("quand")))
        except ValueError:
            return
        if not isinstance(login, str) or not login or quand.tzinfo is None:
            return
        if not isinstance(salle, int) or isinstance(salle, bool):
            return
        if not isinstance(place, int) or isinstance(place, bool):
            return
        self._vues.setdefault(login.strip().lower(), {})[(salle, place)] = quand

    def de(self, login: str | None, maintenant: datetime) -> list[tuple[int, int]]:
        """Les places (salle, place) de ce compte vues récemment, dans l'ordre."""
        if login is None:
            return []
        vues = self._vues.get(login, {})
        for cle in [cle for cle, quand in vues.items() if maintenant - quand > PLACE_GARDEE]:
            del vues[cle]
        return sorted(vues)


class Liaisons:
    """Un relevé des liaisons des joueurs à la fois, avec ses écarts depuis le précédent."""

    def __init__(
        self,
        places: Places,
        port: int = 443,
        lecteur: Callable[[], Iterable[Connexion]] = connexions_tcp,
        qui: Callable[[str], str | None] = qui_tailscaled,
        horloge: Callable[[], float] = time.monotonic,
        relecteur: Callable[[Iterable[Connexion]], Iterable[Connexion]] = relire,
        routes: httpx.Client | None = None,
    ) -> None:
        self._places = places
        self._routes = routes
        self._port = port
        self._lecteur = lecteur
        self._relecteur = relecteur
        #: Les connexions de joueurs du dernier relevé, et l'heure du dernier inventaire.
        self._connues: list[Connexion] = []
        self._inventaire: float | None = None
        self._qui = qui
        self._horloge = horloge
        #: Les compteurs de chaque connexion au relevé précédent, par cookie.
        self._avant: dict[int, dict[str, int]] = {}
        self._t_avant: float | None = None
        #: Le compte de chaque adresse, et jusqu'à quand le croire.
        self._comptes: dict[str, tuple[str | None, float]] = {}

    def lire(self, ligne: dict[str, Any]) -> None:
        """Une ligne du journal du salon: ce qui relie un compte à une place."""
        self._places.lire(ligne)

    def _compte(self, adresse: str, t: float) -> str | None:
        connu = self._comptes.get(adresse)
        if connu is not None and t < connu[1]:
            return connu[0]
        compte = self._qui(adresse)
        self._comptes[adresse] = (compte, t + (QUI_GARDE_S if compte else QUI_ECHEC_S))
        return compte

    def prendre(self, maintenant: datetime) -> list[dict[str, Any]]:
        """Une entrée par adresse de joueur: ses connexions réunies, sans l'adresse."""
        t = self._horloge()
        duree = t - self._t_avant if self._t_avant is not None else None
        nos: list[Connexion] = []
        if self._inventaire is not None and t - self._inventaire < DECOUVERTE_S:
            nos = [c for c in self._relecteur(self._connues) if c.info]
            if len(nos) < len(self._connues):
                # Une connexion connue a disparu: un joueur se reconnecte peut-être,
                # et sa nouvelle connexion n'est connue que d'un inventaire.
                self._inventaire = None
        if self._inventaire is None or t - self._inventaire >= DECOUVERTE_S:
            nos = [
                c
                for c in self._lecteur()
                if c.port_local == self._port and du_tailnet(c.local) and c.info
            ]
            self._inventaire = t
        self._connues = nos
        par_pair: dict[str, list[Connexion]] = {}
        for connexion in nos:
            par_pair.setdefault(connexion.pair, []).append(connexion)
        for adresse in [a for a in self._comptes if a not in par_pair]:
            del self._comptes[adresse]
        entrees: list[dict[str, Any]] = []
        etat = None
        for pair, connexions in par_pair.items():
            entree = self._entree(connexions, duree)
            places = self._places.de(self._compte(pair, t), maintenant)
            entree["places"] = [{"salle": salle, "place": place} for salle, place in places]
            if places and self._routes is not None:
                if etat is None:
                    etat = trajets(self._routes)
                entree["trajet"] = route_of(etat, pair).kind
            entrees.append(entree)
        self._avant = {c.cookie: c.info for c in nos}
        self._t_avant = t
        entrees.sort(key=lambda e: [(p["salle"], p["place"]) for p in e["places"]] or [(99, 99)])
        return entrees

    def _entree(self, connexions: list[Connexion], duree: float | None) -> dict[str, Any]:
        """Les connexions d'un pair réunies. L'aller-retour est celui de la plus chargée."""

        def ecart(c: Connexion, cle: str) -> int | None:
            avant = self._avant.get(c.cookie)
            if avant is None or cle not in avant or cle not in c.info:
                return None
            return max(0, c.info[cle] - avant[cle])

        envoyes = {c.cookie: ecart(c, "bytes_sent") for c in connexions}
        chargee = max(
            connexions,
            key=lambda c: (envoyes[c.cookie] or 0, c.info.get("bytes_sent", 0)),
        )
        info = chargee.info
        entree: dict[str, Any] = {"connexions": len(connexions)}
        if "rtt_us" in info:
            entree["rtt_ms"] = round(info["rtt_us"] / 1000, 1)
        if "rttvar_us" in info:
            entree["rtt_ecart_ms"] = round(info["rttvar_us"] / 1000, 1)
        if "min_rtt_us" in info:
            entree["rtt_min_ms"] = round(info["min_rtt_us"] / 1000, 1)
        if "delivery_rate" in info:
            entree["livre_mbit_s"] = round(info["delivery_rate"] * 8 / 1e6, 1)
        entree["en_file_kio"] = round(
            sum(c.info.get("notsent_bytes", 0) for c in connexions) / 1024, 1
        )
        entree["non_acquittes"] = sum(c.info.get("unacked", 0) for c in connexions)
        entree["perdus"] = sum(c.info.get("lost", 0) for c in connexions)
        if duree is not None and duree > 0:

            def valeurs(cle: str) -> list[int]:
                return [v for c in connexions if (v := ecart(c, cle)) is not None]

            def somme(cle: str) -> int | None:
                return sum(valeurs(cle)) if valeurs(cle) else None

            for cle, nom, echelle in (
                ("bytes_sent", "envoye_kio_s", 1024 * duree),
                ("bytes_retrans", "retransmis_kio_s", 1024 * duree),
            ):
                valeur = somme(cle)
                if valeur is not None:
                    entree[nom] = round(valeur / echelle, 1)
            # Le 23 décembre 2026 une ancienne connexion gardait 819 Kio
            # en attente. Isoler celle qui a le plus envoyé sur ce tour.
            # Une identité nouvelle ou silencieuse ne prouve aucune activité.
            octets = envoyes[chargee.cookie]
            if octets:
                active = {"envoye_kio_s": round(octets / (1024 * duree), 1)}
                if "rtt_ms" in entree:
                    active["rtt_ms"] = entree["rtt_ms"]
                if "lost" in info:
                    active["perdus"] = info["lost"]
                if "notsent_bytes" in info:
                    active["en_file_kio"] = round(info["notsent_bytes"] / 1024, 1)
                retransmis = ecart(chargee, "bytes_retrans")
                if retransmis is not None:
                    active["retransmis_kio_s"] = round(retransmis / (1024 * duree), 1)
                entree["active"] = active
            # Le temps freiné de la connexion la plus freinée, pas la somme: les
            # connexions de l'image et du son d'une page freinées ensemble
            # pendant une seconde font une seconde, pas deux. Borné à l'intervalle.
            for cle, nom in (("rwnd_limited_us", "lecteur_ms"), ("sndbuf_limited_us", "tampon_ms")):
                if freins := valeurs(cle):
                    entree[nom] = round(min(max(freins) / 1000, duree * 1000), 1)
        return entree
