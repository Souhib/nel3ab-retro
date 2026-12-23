"""La liaison de chaque joueur: le `tcp_info` du noyau, relié à sa place, sans identité écrite."""

import json
import logging
import shutil
import socket
import struct
import subprocess
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest

from nel3ab_control.boite_noire import liaisons as module
from nel3ab_control.boite_noire.declencheur import Suiveur
from nel3ab_control.boite_noire.liaisons import (
    DECOUVERTE_S,
    INET_DIAG_INFO,
    NLMSG_DONE,
    NLMSG_ERROR,
    Connexion,
    Liaisons,
    NetlinkRefuseError,
    Places,
    analyser,
    connexions_tcp,
    relire,
)
from nel3ab_control.boite_noire.ralentissements import Ralentissements
from nel3ab_control.boite_noire.service import BoiteNoire, declencheur_depuis
from nel3ab_control.journal import Journal
from nel3ab_control.settings import Settings
from tests.boite_noire.test_service import RYUJINX, Executeur, FauxCapteur, FauxReleveur

PARIS = timezone(timedelta(hours=1))
MAINTENANT = datetime(2026, 12, 6, 20, 41, 0, tzinfo=PARIS)
TAILNET_LOCAL = "100.104.234.37"
JOUEUR_1 = "100.70.1.1"
JOUEUR_2 = "fd7a:115c:a1e0::2"


# -- le noyau, pour de vrai -----------------------------------------------------------


@contextmanager
def _connexion_envoyant(octets: int) -> Iterator[tuple[int, int]]:
    """Une connexion en boucle locale qui a envoyé `octets`, tous lus par l'autre bout.

    Rend les ports de l'ÉMETTEUR et du serveur: le port seul ne suffit pas, une
    autre connexion locale de la machine peut porter le même (vu le 6 décembre
    2026, celle de Caddy vers le worker).
    """
    serveur = socket.create_server(("127.0.0.1", 0))
    recu = bytearray()

    def lire() -> None:
        entrant, _ = serveur.accept()
        with entrant:
            while len(recu) < octets and (morceau := entrant.recv(65536)):
                recu.extend(morceau)
            fini.wait(5)

    fini = threading.Event()
    lecteur = threading.Thread(target=lire)
    lecteur.start()
    emetteur = socket.create_connection(serveur.getsockname())
    try:
        emetteur.sendall(b"x" * octets)
        for _ in range(500):
            if len(recu) >= octets:
                break
            threading.Event().wait(0.01)
        assert len(recu) == octets, "l'autre bout n'a pas tout lu"
        yield emetteur.getsockname()[1], serveur.getsockname()[1]
    finally:
        fini.set()
        emetteur.close()
        lecteur.join(5)
        serveur.close()


def _du_port(ports: tuple[int, int], acquittes: int | None = None) -> Connexion:
    """La connexion de l'émetteur; avec `acquittes`, une fois ce compte d'octets acquitté.

    Le dernier accusé de réception peut arriver après la dernière lecture de
    l'autre bout (accusé retardé): on l'attend, une seconde au plus. Le noyau
    compte l'ouverture (le SYN) comme un octet acquitté de plus: lu le 6 décembre
    2026 sur le noyau 7.0, 1 048 577 pour 1 048 576 octets envoyés.
    """
    for _ in range(100):
        trouvees = [c for c in connexions_tcp() if (c.port_local, c.port_pair) == ports]
        assert len(trouvees) == 1, (ports, trouvees)
        if acquittes is None or trouvees[0].info.get("bytes_acked") == acquittes + 1:
            break
        threading.Event().wait(0.01)
    return trouvees[0]


def test_les_decalages_du_tcp_info_disent_les_octets_vraiment_envoyes() -> None:
    """Deux connexions de tailles différentes: chacune rend SES octets.

    Un décalage faux dans `TCP_INFO` rendrait une autre valeur du `tcp_info`, ou
    la même pour les deux connexions.
    """
    with _connexion_envoyant(1_048_576) as grand, _connexion_envoyant(300_000) as petit:
        g, p = _du_port(grand, 1_048_576), _du_port(petit, 300_000)
        # Même en boucle locale, le 23 décembre 2026 la porte a vu 1 096 192
        # octets envoyés pour 1 048 576 livrés. Le compteur de la RFC 4898
        # (tcpEStatsPerfHCDataOctetsOut) inclut les retransmissions.
        for connexion, taille in ((g, 1_048_576), (p, 300_000)):
            assert connexion.info["bytes_acked"] == taille + 1
            assert connexion.info["bytes_sent"] == taille + connexion.info["bytes_retrans"]
        assert g.info["snd_cwnd"] >= 10
        assert 0 < g.info["rtt_us"] < 1_000_000
        assert g.info["delivery_rate"] > 0
        assert g.info["unacked"] == 0


@pytest.mark.skipif(shutil.which("ss") is None, reason="ss absent: le recoupement demande iproute2")
def test_le_lecteur_et_ss_lisent_la_meme_fenetre_et_les_memes_octets() -> None:
    """`ss -ti` lit le même `tcp_info` avec ses propres en-têtes: un second lecteur."""
    with _connexion_envoyant(700_000) as ports:
        nous = _du_port(ports, 700_000)
        filtre = f"( sport = :{ports[0]} and dport = :{ports[1]} )"
        sortie = subprocess.run(  # noqa: S603 - programme fixe, arguments en tableau
            ["ss", "-Htin", "state", "established", filtre],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    assert f"bytes_sent:{nous.info['bytes_sent']}" in sortie
    assert f"cwnd:{nous.info['snd_cwnd']}" in sortie


# -- le décodage ----------------------------------------------------------------------


def _message(genre: int, charge: bytes) -> bytes:
    longueur = 16 + len(charge)
    return struct.pack("=IHHII", longueur, genre, 0, 1, 0) + charge + bytes(-longueur % 4)


def _connexion_brute(local: str, port: int, pair: str, info: bytes, cookie: int = 7) -> bytes:
    famille = socket.AF_INET6 if ":" in local else socket.AF_INET

    def brute(adresse: str) -> bytes:
        return socket.inet_pton(famille, adresse).ljust(16, b"\0")

    entete = struct.pack(
        "=BBBBHH16s16sIIIIIIII",
        famille, 1, 0, 0, socket.htons(port), socket.htons(50000),
        brute(local), brute(pair), 0, cookie & 0xFFFFFFFF, cookie >> 32, 0, 0, 0, 0, 0,
    )  # fmt: skip
    attribut = struct.pack("=HH", 4 + len(info), INET_DIAG_INFO) + info
    return entete + attribut + bytes(-len(attribut) % 4)


def _tcp_info(**champs: int) -> bytes:
    donnees = bytearray(232)
    for nom, valeur in champs.items():
        decalage, forme = module.TCP_INFO[nom]
        struct.pack_into("=" + forme, donnees, decalage, valeur)
    return bytes(donnees)


def test_les_retransmissions_ont_leur_propre_compteur_sur_64_bits() -> None:
    # Décalages de linux/tcp.h, indépendants de la table du lecteur.
    donnees = bytearray(232)
    struct.pack_into("=QQ", donnees, 200, 2**34 + 1_096_192, 2**32 + 47_616)
    brut = _connexion_brute(TAILNET_LOCAL, 443, JOUEUR_1, bytes(donnees))
    (connexion,), _ = analyser(_message(20, brut))
    assert connexion.info["bytes_sent"] == 2**34 + 1_096_192
    assert connexion.info["bytes_retrans"] == 2**32 + 47_616


def test_une_reponse_en_deux_datagrammes_finit_sur_done() -> None:
    premier = _message(20, _connexion_brute(TAILNET_LOCAL, 443, JOUEUR_1, _tcp_info(rtt_us=9000)))
    lues, fini = analyser(premier)
    assert not fini
    assert [(c.local, c.port_local, c.pair, c.port_pair, c.info["rtt_us"]) for c in lues] == [
        (TAILNET_LOCAL, 443, JOUEUR_1, 50000, 9000)
    ]
    lues, fini = analyser(_message(NLMSG_DONE, struct.pack("=i", 0)))
    assert (lues, fini) == ([], True)


def test_un_tcp_info_court_laisse_les_champs_absents() -> None:
    """Un noyau plus ancien écrit un `tcp_info` plus court: les champs du bout manquent."""
    court = _tcp_info(rtt_us=9000)[:160]
    (connexion,), _ = analyser(_message(20, _connexion_brute(TAILNET_LOCAL, 443, JOUEUR_1, court)))
    assert connexion.info["rtt_us"] == 9000
    assert "bytes_sent" not in connexion.info
    assert "delivery_rate" not in connexion.info


def test_un_refus_du_noyau_est_une_erreur_et_pas_une_liste_vide() -> None:
    with pytest.raises(NetlinkRefuseError):
        analyser(_message(NLMSG_ERROR, struct.pack("=i", -1)))


# -- la place de chaque connexion ------------------------------------------------------


def _mesures(login: str, salle: int, place: int, quand: datetime = MAINTENANT) -> dict[str, Any]:
    return {
        "quoi": "mesures",
        "quand": quand.isoformat(),
        "login": login,
        "banc": False,
        "salle": {"numéro": salle, "jeu": "Smash"},
        "vu": {"manette": {"place": place}},
    }


def _c(
    cookie: int, pair: str, local: str = TAILNET_LOCAL, port: int = 443, **info: int
) -> Connexion:
    return Connexion(cookie, local, port, pair, 50000, info)


def _cb(cookie: int, pair: str, info: dict[str, int]) -> Connexion:
    return Connexion(cookie, TAILNET_LOCAL, 443, pair, 50000, info)


class Machine:
    """Ce que le noyau rendrait, relevé après relevé, et une horloge à soi."""

    def __init__(self) -> None:
        self.connexions: list[Connexion] = []
        self.t = 0.0
        self.questions: list[str] = []
        self.comptes = {JOUEUR_1: "un@exemple.invalid", JOUEUR_2: "deux@exemple.invalid"}

        self.inventaires = 0

    def qui(self, adresse: str) -> str | None:
        self.questions.append(adresse)
        return self.comptes.get(adresse)

    def lire(self) -> list[Connexion]:
        self.inventaires += 1
        return self.connexions

    def relire(self, connues: Iterable[Connexion]) -> list[Connexion]:
        """Comme le noyau: une connexion connue relue par son cookie, ou absente."""
        cookies = {c.cookie for c in connues}
        return [c for c in self.connexions if c.cookie in cookies]


def _liaisons(machine: Machine) -> tuple[Liaisons, Places]:
    places = Places()
    return (
        Liaisons(
            places,
            lecteur=machine.lire,
            qui=machine.qui,
            horloge=lambda: machine.t,
            relecteur=machine.relire,
        ),
        places,
    )


def test_chaque_joueur_a_sa_place_ses_ecarts_et_ni_adresse_ni_compte() -> None:
    machine = Machine()
    liaisons, _ = _liaisons(machine)
    liaisons.lire(_mesures("un@exemple.invalid", 1, 1))
    liaisons.lire(_mesures("deux@exemple.invalid", 1, 2))
    base = {"rtt_us": 9000, "rttvar_us": 1000, "min_rtt_us": 8000, "delivery_rate": 2_500_000}
    machine.connexions = [
        _cb(
            1, JOUEUR_1, {**base, "bytes_sent": 1_000_000, "bytes_retrans": 0, "rwnd_limited_us": 0}
        ),
        _cb(2, JOUEUR_1, {**base, "bytes_sent": 10_000, "bytes_retrans": 0, "rwnd_limited_us": 0}),
        _cb(3, JOUEUR_2, {**base, "bytes_sent": 500_000, "bytes_retrans": 0, "rwnd_limited_us": 0}),
    ]
    premier = liaisons.prendre(MAINTENANT)
    # Le premier relevé n'a pas d'écart: rien à diviser.
    assert all("envoye_kio_s" not in e for e in premier)

    machine.t = 2.0
    calme = {**base, "bytes_retrans": 0, "rwnd_limited_us": 0}
    secoue = {
        **base,
        "bytes_sent": 4_596_000,
        "bytes_retrans": 204_800,
        "rwnd_limited_us": 340_000,
        "rtt_us": 180_000,
        "delivery_rate": 750_000,
    }
    machine.connexions = [
        _cb(1, JOUEUR_1, {**calme, "bytes_sent": 7_144_000}),
        _cb(2, JOUEUR_1, {**calme, "bytes_sent": 14_096}),
        _cb(3, JOUEUR_2, secoue),
    ]
    second = liaisons.prendre(MAINTENANT + timedelta(seconds=2))
    assert [e["places"] for e in second] == [[{"salle": 1, "place": 1}], [{"salle": 1, "place": 2}]]
    un, deux = second
    assert (un["connexions"], un["envoye_kio_s"], un["retransmis_kio_s"]) == (2, 3002.0, 0.0)
    assert (deux["rtt_ms"], deux["retransmis_kio_s"], deux["lecteur_ms"]) == (180.0, 100.0, 340.0)
    assert deux["livre_mbit_s"] == 6.0
    ecrit = json.dumps(second)
    for secret in (JOUEUR_1, JOUEUR_2, "un@exemple.invalid", "deux@exemple.invalid"):
        assert secret not in ecrit
    # tailscaled n'est interrogé qu'une fois par adresse.
    assert sorted(machine.questions) == sorted([JOUEUR_1, JOUEUR_2])


def test_seules_les_connexions_de_caddy_sur_le_tailnet_comptent() -> None:
    """Le jumeau: le même port hors du tailnet (Traefik), ou un autre port du tailnet."""
    machine = Machine()
    liaisons, _ = _liaisons(machine)
    machine.connexions = [
        _c(1, JOUEUR_1, rtt_us=9000),
        _c(2, "203.0.113.9", local="192.168.1.20", rtt_us=9000),
        _c(3, JOUEUR_2, port=8443, rtt_us=9000),
    ]
    assert [e["connexions"] for e in liaisons.prendre(MAINTENANT)] == [1]
    assert machine.questions == [JOUEUR_1]


def test_une_place_trop_ancienne_ou_d_un_essai_ne_relie_plus() -> None:
    machine = Machine()
    liaisons, _ = _liaisons(machine)
    liaisons.lire(_mesures("un@exemple.invalid", 1, 1, MAINTENANT - timedelta(seconds=61)))
    liaisons.lire({**_mesures("deux@exemple.invalid", 1, 2), "banc": True})
    machine.connexions = [_c(1, JOUEUR_1, rtt_us=9000), _c(2, JOUEUR_2, rtt_us=9000)]
    assert [e["places"] for e in liaisons.prendre(MAINTENANT)] == [[], []]


def test_une_adresse_sans_reponse_se_redemande_apres_une_minute() -> None:
    machine = Machine()
    machine.comptes = {}
    liaisons, _ = _liaisons(machine)
    machine.connexions = [_c(1, JOUEUR_1, rtt_us=9000)]
    for t in (0.0, 2.0, 59.0, 61.0):
        machine.t = t
        liaisons.prendre(MAINTENANT)
    assert machine.questions == [JOUEUR_1, JOUEUR_1]


# -- dans la boucle -------------------------------------------------------------------


class LiaisonsFausses:
    def __init__(self, erreur: Exception | None = None) -> None:
        self.erreur = erreur
        self.lues: list[dict[str, Any]] = []

    def lire(self, ligne: dict[str, Any]) -> None:
        self.lues.append(ligne)

    def prendre(self, maintenant: datetime) -> list[dict[str, Any]]:
        if self.erreur is not None:
            raise self.erreur
        return [{"places": [{"salle": 1, "place": 2}], "rtt_ms": 24.6}]


def _boite(tmp_path: Path, liaisons: Any) -> tuple[BoiteNoire, Settings]:
    reglages = Settings(journal_dir=tmp_path / "sessions", boite_noire_dir=tmp_path / "bn")
    reglages.journal_dir.mkdir(parents=True)
    (reglages.journal_dir / f"{MAINTENANT.date().isoformat()}.jsonl").write_text("")
    boite = BoiteNoire(
        reglages,
        FauxReleveur([RYUJINX]),
        FauxCapteur(),
        Journal(reglages.boite_noire_dir / "releves", 7, "Europe/Paris"),
        Suiveur(reglages.journal_dir, PARIS),
        declencheur_depuis(reglages),
        Executeur(),
        horloge=lambda: 0.0,
        murale=lambda: MAINTENANT,
        liaisons=liaisons,
    )
    return boite, reglages


def _releves(reglages: Settings) -> list[dict[str, Any]]:
    return [
        json.loads(brute)
        for fichier in sorted((reglages.boite_noire_dir / "releves").glob("*.jsonl"))
        for brute in fichier.read_text(encoding="utf-8").splitlines()
    ]


def test_le_releve_porte_les_liaisons_et_leur_cout(tmp_path: Path) -> None:
    fausses = LiaisonsFausses()
    boite, reglages = _boite(tmp_path, fausses)
    boite.tour()
    (journal,) = reglages.journal_dir.glob("*.jsonl")
    journal.write_text(json.dumps(_mesures("un@exemple.invalid", 1, 2)) + "\n")
    boite.tour()
    releves = [r for r in _releves(reglages) if r["quoi"] == "relevé"]
    assert releves[-1]["liaisons"] == [{"places": [{"salle": 1, "place": 2}], "rtt_ms": 24.6}]
    assert "liaisons_ms" in releves[-1]["boite_noire"]
    # Les lignes du salon vont aussi aux liaisons: c'est par elles qu'une place se relie.
    assert [ligne["quoi"] for ligne in fausses.lues] == ["mesures"]


def test_une_liaison_illisible_n_empeche_pas_le_releve(tmp_path: Path) -> None:
    boite, reglages = _boite(tmp_path, LiaisonsFausses(PermissionError("netlink refusé")))
    boite.tour()
    (releve,) = [r for r in _releves(reglages) if r["quoi"] == "relevé"]
    assert releve["liaisons_erreur"] == "PermissionError"
    assert releve["moteurs"] == [RYUJINX]


def test_une_connexion_se_relit_par_son_identite_et_une_fermee_manque() -> None:
    """La demande exacte rend les compteurs À JOUR de la connexion, sans inventaire."""
    with _connexion_envoyant(100_000) as ports:
        connue = _du_port(ports, 100_000)
        (relue,) = relire([connue])
        assert (relue.cookie, relue.info["bytes_sent"]) == (connue.cookie, 100_000)
        # Le jumeau: le même cookie avec un autre port n'est pas la même connexion.
        autre = replace(connue, port_pair=connue.port_pair ^ 1)
        assert relire([autre]) == []
        # Les mêmes adresses et ports sous un autre cookie: une connexion qui aurait
        # repris la place de celle-ci n'est pas elle (le noyau 7.0 rend ENOENT).
        assert relire([replace(connue, cookie=connue.cookie ^ 1)]) == []
    # Fermée: le noyau la rend encore un instant, mais plus établie.
    assert relire([connue]) == []


def test_l_inventaire_toutes_les_trente_secondes_et_apres_une_disparition() -> None:
    machine = Machine()
    liaisons, _ = _liaisons(machine)
    machine.connexions = [_c(1, JOUEUR_1, rtt_us=9000), _c(2, JOUEUR_2, rtt_us=9000)]
    liaisons.prendre(MAINTENANT)
    assert machine.inventaires == 1
    # Entre deux inventaires, une connexion NOUVELLE n'est pas vue: seules les
    # connues se relisent.
    machine.connexions.append(_c(3, JOUEUR_2, rtt_us=9000))
    machine.t = 2.0
    assert [e["connexions"] for e in liaisons.prendre(MAINTENANT)] == [1, 1]
    assert machine.inventaires == 1
    machine.t = DECOUVERTE_S
    assert sorted(e["connexions"] for e in liaisons.prendre(MAINTENANT)) == [1, 2]
    assert machine.inventaires == 2
    # Une connue disparaît (le joueur se reconnecte): inventaire tout de suite.
    machine.connexions = [_c(1, JOUEUR_1, rtt_us=9000), _c(4, JOUEUR_2, rtt_us=9000)]
    machine.t = DECOUVERTE_S + 2
    assert sorted(e["connexions"] for e in liaisons.prendre(MAINTENANT)) == [1, 1]
    assert machine.inventaires == 3


def test_une_manette_d_une_autre_forme_ne_casse_pas_la_lecture() -> None:
    """Le salon écrit ce que la page envoie: une page fausse ou future peut tout y mettre."""
    places = Places()
    for manette in ("?", 1, [1], True, None):
        places.lire({**_mesures("un@exemple.invalid", 1, 1), "vu": {"manette": manette}})
    places.lire(_mesures("deux@exemple.invalid", 1, 2))
    assert places.de("un@exemple.invalid", MAINTENANT) == []
    assert places.de("deux@exemple.invalid", MAINTENANT) == [(1, 2)]


def test_le_temps_freine_est_celui_de_la_connexion_la_plus_freinee() -> None:
    """L'image et le son freinés ensemble 1,5 s sur 2 s font 1,5 s, pas 3."""
    machine = Machine()
    liaisons, _ = _liaisons(machine)
    machine.connexions = [_c(1, JOUEUR_1, rwnd_limited_us=0), _c(2, JOUEUR_1, rwnd_limited_us=0)]
    liaisons.prendre(MAINTENANT)
    machine.t = 2.0
    machine.connexions = [
        _c(1, JOUEUR_1, rwnd_limited_us=1_500_000),
        _c(2, JOUEUR_1, rwnd_limited_us=1_400_000),
    ]
    (entree,) = liaisons.prendre(MAINTENANT)
    assert entree["lecteur_ms"] == 1500.0


def test_le_journal_du_service_n_ecrit_pas_les_requetes_a_tailscaled(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """`httpx` écrit chaque requête, adresse comprise, au niveau INFO."""
    from nel3ab_control.boite_noire.service import journaliser

    journaliser()
    with caplog.at_level(logging.INFO):
        logging.getLogger("httpx").info(
            "GET http://local-tailscaled.sock/localapi/v0/whois?addr=%s", JOUEUR_1
        )
        logging.getLogger("nel3ab_control.boite_noire.service").info("un tour a eu lieu")
    assert JOUEUR_1 not in caplog.text
    assert "un tour a eu lieu" in caplog.text


def test_la_file_d_une_ancienne_connexion_ne_devient_pas_celle_du_flux_actif() -> None:
    machine = Machine()
    liaisons, _ = _liaisons(machine)
    machine.connexions = [
        _c(1, JOUEUR_1, bytes_sent=9000000, notsent_bytes=838000, lost=109, bytes_retrans=0),
        _c(2, JOUEUR_1, bytes_sent=0, notsent_bytes=1024, lost=0, bytes_retrans=0),
    ]
    (premier,) = liaisons.prendre(MAINTENANT)
    assert "active" not in premier
    machine.t = 2
    machine.connexions[1] = _c(
        2, JOUEUR_1, bytes_sent=200000, notsent_bytes=1024, lost=0, rtt_us=24000, bytes_retrans=2048
    )
    (second,) = liaisons.prendre(MAINTENANT + timedelta(seconds=2))
    assert second["perdus"] == 109
    assert second.get("active") == {
        "en_file_kio": 1.0,
        "perdus": 0,
        "rtt_ms": 24.0,
        "retransmis_kio_s": 1.0,
        "envoye_kio_s": 97.7,
    }
    machine.t = 4
    (calme,) = liaisons.prendre(MAINTENANT + timedelta(seconds=4))
    assert "active" not in calme


def test_la_boite_ecrit_le_ressenti_de_la_place_sans_son_compte(tmp_path: Path) -> None:
    boite, reglages = _boite(tmp_path, LiaisonsFausses())
    boite.tour()
    (journal,) = reglages.journal_dir.glob("*.jsonl")
    ligne = _mesures("un@exemple.invalid", 1, 2)
    ligne["vu"].update(
        s=10,
        page={"visible": True, "cachéeMs": 0},
        jeuHz=60,
        écranHz=60,
        peintes=320,
        vues=364,
        arrêt=805,
        écranMax=65,
        écarts={"pire": 314},
        demi=True,
        jetées=44,
    )
    journal.write_text(json.dumps(ligne) + "\n")
    boite.tour()
    incidents = [r for r in _releves(reglages) if r["quoi"] == "ralentissement"]
    assert len(incidents) == 1
    incident = incidents[0]
    assert (incident["salle"], incident["place"], incident["ips"], incident["demi"]) == (
        1,
        2,
        32,
        True,
    )
    assert incident["indices"] == ["arrivées", "affichage", "cadence"]
    assert "exemple.invalid" not in json.dumps(incident)


def test_un_etat_tailscale_par_tour_sans_adresse_et_une_panne_ne_masque_pas_tcp() -> None:
    machine = Machine()
    machine.connexions = [_c(1, JOUEUR_1, rtt_us=7000), _c(2, JOUEUR_2, rtt_us=18000)]
    requetes = []

    def etat(requete: httpx.Request) -> httpx.Response:
        requetes.append(requete.url.path)
        if len(requetes) > 1:
            raise httpx.ReadTimeout("lent")
        return httpx.Response(
            200,
            json={
                "Peer": {
                    "premier": {
                        "TailscaleIPs": [JOUEUR_1],
                        "Active": True,
                        "CurAddr": "privé",
                        "Relay": "par",
                    },
                    "second": {"TailscaleIPs": [JOUEUR_2], "Active": True, "Relay": "par"},
                }
            },
        )

    with httpx.Client(transport=httpx.MockTransport(etat)) as client:
        liaisons = Liaisons(
            Places(),
            lecteur=machine.lire,
            qui=machine.qui,
            horloge=lambda: machine.t,
            relecteur=machine.relire,
            routes=client,
        )
        liaisons.prendre(MAINTENANT)
        assert not requetes
        liaisons.lire(_mesures("un@exemple.invalid", 1, 1))
        liaisons.lire(_mesures("deux@exemple.invalid", 1, 2))
        releve = liaisons.prendre(MAINTENANT)
        assert [e["trajet"] for e in releve] == ["direct", "relay"]
        assert requetes == ["/localapi/v0/status"]
        assert JOUEUR_1 not in json.dumps(releve) and JOUEUR_2 not in json.dumps(releve)
        suivant = liaisons.prendre(MAINTENANT)
        assert [(e["trajet"], e["rtt_ms"]) for e in suivant] == [("unknown", 7), ("unknown", 18)]


def test_une_place_unique_et_les_pics_de_sa_fenetre_seulement() -> None:
    suivi = Ralentissements()
    ligne = _mesures("un@exemple.invalid", 1, 2)
    vu = ligne["vu"]
    vu.update(
        s=10,
        page={"visible": True, "cachéeMs": 0},
        jeuHz=60,
        écranHz=30,
        peintes=300,
        arrivées=[16, 22, 1500],
        écarts={"pire": 25},
    )
    assert suivi.lire(ligne) is None
    vu.update(écranMax=270, arrêt=305)
    vu["manette"]["retour"] = [4500, 5100]
    cible = {"salle": 1, "place": 2}
    autre = {"salle": 2, "place": 2}
    element = {"places": [cible], "active": {"rtt_ms": 4032}, "trajet": "relay"}
    calme = {"places": [cible], "active": {"rtt_ms": 40}, "trajet": "direct"}
    parasite = {"places": [cible], "active": {"rtt_ms": 9000}}
    suivi.relever(MAINTENANT - timedelta(seconds=11), [parasite], [])
    suivi.relever(MAINTENANT - timedelta(seconds=9), [calme, parasite], [])
    suivi.relever(MAINTENANT - timedelta(seconds=7), [{**parasite, "places": [cible, autre]}], [])
    suivi.relever(MAINTENANT - timedelta(seconds=5), [element, {**parasite, "places": [autre]}], [])
    suivi.relever(
        MAINTENANT,
        [calme],
        [
            {"salle": 2, "cgroup_pression_ms": {"some": 1800}},
            {"salle": 1, "cgroup_pression_ms": {"some": 24}, "memoire_attente_ms": {"some": 0}},
        ],
    )
    suivi.relever(MAINTENANT + timedelta(seconds=1), [parasite], [])
    lu = suivi.lire(ligne)
    assert lu is not None
    assert lu["pics_attente_salle_ms"] == {"cpu": 24, "memoire": 0}
    assert lu["indices"] == ["affichage", "navigateur", "commandes"]
    assert lu["liaison"] == {
        "releves_actifs": 2,
        "pics": {"rtt_ms": 4032},
        "trajets": ["direct", "relay"],
    }
    vu["page"]["cachéeMs"] = 1
    assert suivi.lire(ligne) is None
    vu["page"] = {"visible": False, "cachéeMs": 0}
    assert suivi.lire(ligne) is None
    vu["page"]["visible"] = True
    vu["manette"]["place"] = None
    assert suivi.lire(ligne) is None
