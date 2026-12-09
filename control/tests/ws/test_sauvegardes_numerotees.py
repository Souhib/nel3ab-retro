"""Les sauvegardes numérotées par la vraie socket, jusqu'au vrai port de contrôle.

Contrats.md §3.3 à §3.6 et §6.1 (8 décembre 2026): `begin` reçoit `numero`,
`lancer` choisit le numéro d'une « nouvelle partie » sous le verrou de la
personne, `booting` dit `saveNumero` à la seule page de qui lance, et la
préparation publiée ne porte jamais le numéro. Chaque salle a son faux worker
sur un port jetable, qui note chaque ligne `launch` qu'il reçoit: c'est ce que
le worker aurait fait, et la seule preuve qu'un refus n'a rien envoyé.
"""

import asyncio
import fcntl
import json
import os
import shlex
import socket
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import anyio
import httpx
import pytest
import socketio
import uvicorn
from anyio.abc import SocketAttribute, SocketStream

from nel3ab_control.api.controllers.rooms import RoomController
from nel3ab_control.api.controllers.salons import Salons
from nel3ab_control.api.ws import handlers
from nel3ab_control.app import create_app
from nel3ab_control.personnes import dossier_personnel
from nel3ab_control.settings import Settings

ANA = {"Tailscale-User-Login": "ana@labo.invalid", "Tailscale-User-Name": "Ana"}
BO = {"Tailscale-User-Login": "bo@labo.invalid", "Tailscale-User-Name": "Bo"}
MELEE = {"name": "Super Smash Bros Melee", "console": "gc", "art": False, "key": "Melee.iso"}
KART = {"name": "Mario Kart", "console": "gc", "art": False, "key": "Kart.iso"}
TENNIS = {"name": "Mario Tennis Aces", "console": "switch", "art": False, "key": "Tennis.xci"}


def _port_libre() -> int:
    with socket.socket() as sonde:
        sonde.bind(("127.0.0.1", 0))
        return int(sonde.getsockname()[1])


@dataclass
class FauxWorker:
    """Le port de contrôle d'une salle: qui tient les places, et ce qui a été lancé."""

    places: list[str] = field(default_factory=lambda: ["-", "-", "-", "-"])
    lancements: list[str] = field(default_factory=list)
    verrou: tuple[int, int] | None = None
    #: Combien de secondes il met à accepter un lancement: assez pour que deux
    #: lancements simultanés se croisent quand rien ne les sépare.
    delai: float = 0.0

    async def __call__(self, flux: SocketStream) -> None:
        async with flux:
            ligne = b""
            while b"\n" not in ligne:
                morceau = await flux.receive(4096)
                if not morceau:
                    return
                ligne += morceau
            ordre = ligne.decode().strip()
            if ordre == "seats":
                await flux.send((" ".join(self.places) + "\n").encode())
            elif ordre.startswith("save-lock "):
                attendu = f"save-lock {self.verrou[0]} {self.verrou[1]}" if self.verrou else ""
                await flux.send(b"yes\n" if ordre == attendu else b"no\n")
            elif ordre.startswith("decides"):
                await flux.send(b"yes\n")
            elif ordre.startswith("launch"):
                await anyio.sleep(self.delai)
                self.lancements.append(ordre)
                await flux.send(b"ok\n")
            else:
                await flux.send(b"ok\n")

    def champs(self) -> list[str]:
        """Le cinquième champ de chaque ligne `launch` reçue: le choix de sauvegarde."""
        return [shlex.split(ligne)[4] for ligne in self.lancements]


@dataclass
class Salon:
    url: str
    settings: Settings
    salles: dict[int, RoomController]
    workers: dict[int, FauxWorker]
    jeux: list[dict]
    redemarrer: Callable[[], Salons]
    #: Ce que `/roms` publie en plus des jeux: le jeu qui tourne (`current`),
    #: et les jalons du worker (`depuis_ms`, `moteur`), quand un essai les pose.
    roms: dict = field(default_factory=lambda: {"current": None})


@pytest.fixture
async def salon(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Salon]:
    """Un salon sur un vrai port, deux salles, chacune avec son faux worker."""
    monkeypatch.setattr(handlers, "ROOM_EVERY", 0)
    settings = Settings(
        worker_url="http://worker.test",
        state_file=tmp_path / "people.json",
        journal_dir=tmp_path / "sessions",
        salles_dir=tmp_path / "salles",
    )
    jeux = [MELEE, KART]
    roms: dict = {"current": None}

    def bibliotheque(demande: httpx.Request) -> httpx.Response:
        # « tout débloqué » est disponible pour chaque jeu: le choix 1 part.
        if demande.url.path == "/saves":
            return httpx.Response(200, json=[True] * len(jeux))
        return httpx.Response(200, json={**roms, "roms": jeux})

    app = create_app(settings)
    port = _port_libre()
    serveur = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on")
    )
    tache = asyncio.create_task(serveur.serve())
    for _ in range(100):
        await asyncio.sleep(0.05)
        if serveur.started:
            break
    assert serveur.started, "le salon d'essai n'a pas démarré"
    client = httpx.AsyncClient(transport=httpx.MockTransport(bibliotheque))
    app.state.client = client
    workers = {1: FauxWorker(), 2: FauxWorker()}
    salles: dict[int, RoomController] = {}
    # Des tâches et non un groupe: la fixture rend la main entre son début et sa
    # fin, et un groupe d'anyio se ferme dans la tâche qui l'a ouvert.
    ecoutes = []
    for numero, faux in workers.items():
        ecoute = await anyio.create_tcp_listener(local_host="127.0.0.1", local_port=0)
        adresse = ecoute.extra(SocketAttribute.local_address)[1]  # noqa: S610
        ecoutes.append((ecoute, asyncio.create_task(ecoute.serve(faux))))
        propres = settings.model_copy(update={"worker_control": f"127.0.0.1:{adresse}"})
        salles[numero] = RoomController(propres, client, numero, app.state.parties)
        app.state.salons.poser(numero, salles[numero])
    adresses = {numero: salle.settings.worker_control for numero, salle in salles.items()}
    monkeypatch.setattr(
        "nel3ab_control.api.controllers.salons.controle",
        lambda numero: adresses.get(numero, "127.0.0.1:1"),
    )

    def redemarrer() -> Salons:
        # Le nouveau salon n'a ni la table ni le lancement. Les workers qui
        # lui répondent, eux, n'ont pas bougé.
        app.state.salons = Salons(settings, client, app.state.parties)
        return app.state.salons

    try:
        yield Salon(f"http://127.0.0.1:{port}", settings, salles, workers, jeux, redemarrer, roms)
    finally:
        for ecoute, servie in ecoutes:
            servie.cancel()
            await ecoute.aclose()
        serveur.should_exit = True
        await tache
        await client.aclose()


@dataclass
class Page:
    client: socketio.AsyncClient
    booting: list[dict] = field(default_factory=list)
    rooms: list[dict] = field(default_factory=list)


async def page(
    salon: Salon,
    salle: int,
    qui: dict[str, str] | None,
    place: int | None = None,
    banc: bool = False,
) -> Page:
    """Une page dans cette salle, assise à `place` si elle est donnée.

    `banc`: la page porte le drapeau des pilotes d'essai (`nel3ab:banc`, posé
    par `seedName` de `open.mjs`), avec la même identité du proxy."""
    vue = Page(socketio.AsyncClient())
    vue.client.on("booting", vue.booting.append)
    vue.client.on("room", vue.rooms.append)
    nom = (qui or {}).get("Tailscale-User-Name", "Anonyme")
    auth: dict[str, object] = {"name": nom, "salle": salle}
    if banc:
        auth["banc"] = True
    await vue.client.connect(salon.url, headers=qui or {}, auth=auth)
    if place is not None:
        claim = f"{'abcd'[place - 1] * 32}-{salle}{place}"
        salon.workers[salle].places[place - 1] = claim
        await vue.client.call("seat", {"port": place, "claim": claim})
    return vue


def sauvegarde(salon: Salon, qui: dict[str, str], numero: int, jeu: str = "melee-iso") -> Path:
    """Une sauvegarde Dolphin vivante de cette personne, au nom du worker."""
    nom = dossier_personnel(qui["Tailscale-User-Login"], numero)
    assert nom is not None
    dossier = salon.settings.personal_save_root / jeu / nom
    dossier.mkdir(parents=True)
    return dossier


async def lancer(vue: Page, **demande: object) -> dict:
    """`begin` direct: seul à jouer, sur un jeu à un seul appareil, le jeu part."""
    return await vue.client.call(
        "preparation", {"action": "begin", "key": "Melee.iso", "direct": True, **demande}
    )


async def fermer(*pages: Page) -> None:
    for vue in pages:
        await vue.client.disconnect()


# ---- begin: le numéro d'une reprise (§3.3) ----


@pytest.mark.parametrize(
    "demande",
    [
        {"save": 2, "numero": 1},
        {"save": 2, "numero": 0},
        {"save": 2, "numero": 100},
        {"save": 2, "numero": True},
        {"save": 2, "numero": "3"},
        {"save": 2, "numero": None},
        {"save": 0, "numero": 3},
        {"save": 1, "numero": 3},
    ],
    ids=str,
)
async def test_un_numero_mal_forme_est_refuse_par_begin(salon: Salon, demande: dict) -> None:
    """`numero` est un entier de 2 à 99, avec `save: 2` seulement: le n°1 n'a
    qu'une écriture, sans `numero`. Le jumeau, `save: 2, numero: 3` d'une
    sauvegarde qui existe, est dans l'essai de la reprise."""
    sauvegarde(salon, ANA, 3)
    ana = await page(salon, 1, ANA, place=1)
    try:
        assert await lancer(ana, **demande) == {"error": "Le jeu ou la sauvegarde est invalide."}
        assert salon.workers[1].lancements == []
    finally:
        await fermer(ana)


async def test_reprendre_un_numero_absent_est_refuse_et_un_present_part(salon: Salon) -> None:
    """Le worker refuserait de créer un n°3 absent, et la salle resterait sur
    son menu sans rien dire: le salon le dit avant. Le jumeau, sur la même
    page: le n°3 posé, la reprise part avec `2-3`."""
    sauvegarde(salon, ANA, 1)
    ana = await page(salon, 1, ANA, place=1)
    try:
        assert await lancer(ana, save=2, numero=3) == {"error": handlers.REPRISE_INTROUVABLE}
        assert salon.workers[1].lancements == []
        sauvegarde(salon, ANA, 3)
        assert await lancer(ana, save=2, numero=3) == {"ok": True, "lance": True}
        assert salon.workers[1].champs() == ["2-3"]
        assert shlex.split(salon.workers[1].lancements[0])[-1] == ANA["Tailscale-User-Login"]
    finally:
        await fermer(ana)


# ---- lancer: le numéro d'une nouvelle partie (§3.4, §4) ----


async def test_une_nouvelle_partie_prend_le_numero_suivant_jamais_un_numero_range(
    salon: Salon,
) -> None:
    """Le n°1 vivant, le n°2 rangé dans `history`: la suivante est la n°3."""
    sauvegarde(salon, ANA, 1)
    nom = dossier_personnel(ANA["Tailscale-User-Login"], 2)
    (salon.settings.personal_save_root / "melee-iso" / "history" / f"{nom}-17").mkdir(parents=True)
    ana = await page(salon, 1, ANA, place=1)
    try:
        assert await lancer(ana, save=0) == {"ok": True, "lance": True}
        assert salon.workers[1].champs() == ["0-3"]
    finally:
        await fermer(ana)


async def test_la_premiere_nouvelle_partie_et_celle_sans_identite_partent_en_zero(
    salon: Salon,
) -> None:
    """Rien encore: `0`, et le worker crée le n°1. Sans identité: `0`, la
    partie neuve commune, comme aujourd'hui."""
    ana = await page(salon, 1, ANA, place=1)
    anonyme = await page(salon, 2, None, place=1)
    try:
        assert await lancer(ana, save=0) == {"ok": True, "lance": True}
        assert await lancer(anonyme, save=0) == {"ok": True, "lance": True}
        assert salon.workers[1].champs() == ["0"]
        assert salon.workers[2].champs() == ["0"]
        assert shlex.split(salon.workers[2].lancements[0])[-1] == "-"
    finally:
        await fermer(ana, anonyme)


@pytest.mark.parametrize("vivantes", [4, 5])
async def test_le_plafond_refuse_la_sixieme_des_begin(salon: Salon, vivantes: int) -> None:
    """Cinq sauvegardes vivantes: « nouvelle partie » est refusée avec sa
    raison, et rien n'atteint le worker. Le jumeau: à quatre, la cinquième part.
    Les archives ne comptent pas."""
    for numero in range(1, vivantes + 1):
        sauvegarde(salon, ANA, numero)
    nom = dossier_personnel(ANA["Tailscale-User-Login"], 9)
    (salon.settings.personal_save_root / "melee-iso" / "history" / f"{nom}-1").mkdir(parents=True)
    ana = await page(salon, 1, ANA, place=1)
    try:
        reponse = await lancer(ana, save=0)
        if vivantes == 5:
            assert reponse == {"error": handlers.PLAFOND}
            assert salon.workers[1].lancements == []
        else:
            assert reponse == {"ok": True, "lance": True}
            assert salon.workers[1].champs() == ["0-10"]
    finally:
        await fermer(ana)


async def test_le_plafond_se_recompte_au_lancement(salon: Salon) -> None:
    """Quatre au `begin`, une cinquième créée pendant que la préparation reste
    ouverte (une autre salle, à la main): « Lancer » est refusé, la préparation
    reste ouverte, rien n'est parti. Le jumeau: le cinquième dossier retiré, le
    même « Lancer » part."""
    for numero in range(1, 5):
        sauvegarde(salon, ANA, numero)
    ana = await page(salon, 1, ANA, place=1)
    try:
        assert await ana.client.call(
            "preparation", {"action": "begin", "key": "Melee.iso", "save": 0}
        ) == {"ok": True}
        preparation = salon.salles[1].preparation
        assert preparation is not None
        cinquieme = sauvegarde(salon, ANA, 5)
        lancement = {"action": "launch", "id": preparation.id, "pad": 0}
        assert await ana.client.call("preparation", lancement) == {"error": handlers.PLAFOND}
        assert salon.workers[1].lancements == []
        assert salon.salles[1].preparation is not None
        cinquieme.rmdir()
        assert await ana.client.call("preparation", lancement) == {"ok": True}
        assert salon.workers[1].champs() == ["0-5"]
    finally:
        await fermer(ana)


async def test_une_nouvelle_partie_dont_le_salon_ne_lit_pas_le_dossier_ne_part_pas(
    salon: Salon,
) -> None:
    """Un jeu Switch que le catalogue ne titre pas: le salon ne compose pas son
    dossier, et refuse au lieu d'envoyer `0`, qui rangerait le n°1 dans
    `history`. Le jumeau: le titre au catalogue, la partie part en `0`."""
    racine = salon.settings.personal_save_root.parent / "etat-switch"
    salon.settings.switch_config.write_text(json.dumps({"state": str(racine)}))
    salon.jeux[:] = [TENNIS]
    catalogue = salon.settings.salles_dir / "1" / "catalogue.json"
    catalogue.parent.mkdir(parents=True)

    def titrer(titre: str | None) -> None:
        rom = {**TENNIS, "maker": None, "about": None, "title_id": titre}
        catalogue.write_text(json.dumps({"version": 1, "scanned_ms": 1, "roms": [rom]}))

    titrer(None)
    ana = await page(salon, 1, ANA, place=1)
    try:
        refus = await lancer(ana, save=0, key="Tennis.xci")
        assert refus == {"error": handlers.DOSSIER_INCONNU}
        assert salon.workers[1].lancements == []
        salon.salles[1].preparation = None
        titrer("0100bde00862a000")
        assert await lancer(ana, save=0, key="Tennis.xci") == {"ok": True, "lance": True}
        assert salon.workers[1].champs() == ["0"]
    finally:
        await fermer(ana)


# ---- booting et la préparation publiée (§3.5, §3.6) ----


@pytest.mark.parametrize(("demande", "attendu"), [({"save": 2, "numero": 3}, 3), ({"save": 0}, 4)])
async def test_le_numero_ne_va_qu_a_la_page_de_qui_lance(
    salon: Salon, demande: dict, attendu: int
) -> None:
    """La page d'Ana reçoit `saveNumero`; celle de Bo, dans la même salle, le
    message d'avant: ni numéro ni nom (réponse 6 du propriétaire). Une nouvelle
    partie dit le numéro que le salon vient de choisir."""
    for numero in (1, 3):
        sauvegarde(salon, ANA, numero)
    ana = await page(salon, 1, ANA, place=1)
    bo = await page(salon, 1, BO)
    try:
        assert await lancer(ana, **demande) == {"ok": True, "lance": True}
        for _ in range(50):
            if ana.booting and bo.booting:
                break
            await asyncio.sleep(0.05)
        (pour_ana,) = ana.booting
        (pour_bo,) = bo.booting
        assert pour_ana["saveNumero"] == attendu
        assert "saveNumero" not in pour_bo
        assert {k: v for k, v in pour_ana.items() if k != "saveNumero"} == pour_bo
        assert pour_bo["save"] == (
            "la sauvegarde d'Ana" if demande["save"] == 2 else "nouvelle partie"
        )
    finally:
        await fermer(ana, bo)


async def test_sans_sauvegarde_personnelle_aucun_numero_ne_part(salon: Salon) -> None:
    """Le jumeau: une page sans identité lance la partie neuve commune, et sa
    propre annonce ne porte pas de numéro."""
    anonyme = await page(salon, 1, None, place=1)
    try:
        assert await lancer(anonyme, save=0) == {"ok": True, "lance": True}
        for _ in range(50):
            if anonyme.booting:
                break
            await asyncio.sleep(0.05)
        (annonce,) = anonyme.booting
        assert "saveNumero" not in annonce
    finally:
        await fermer(anonyme)


async def test_la_preparation_publiee_ne_dit_pas_le_numero(salon: Salon) -> None:
    """Ana prépare la reprise de son n°3, puis de son n°1: la page de Bo reçoit
    la même préparation, à son identifiant près. Le numéro reste dans le salon,
    et c'est bien lui qui part au lancement."""
    for numero in (1, 3):
        sauvegarde(salon, ANA, numero)
    ana = await page(salon, 1, ANA, place=1)
    bo = await page(salon, 1, BO)
    vues: list[dict] = []
    try:
        for demande in ({"numero": 3}, {}):
            bo.rooms.clear()
            assert await ana.client.call(
                "preparation", {"action": "begin", "key": "Melee.iso", "save": 2, **demande}
            ) == {"ok": True}
            for _ in range(50):
                if any(room.get("preparation") for room in bo.rooms):
                    break
                await asyncio.sleep(0.05)
            vue = next(room["preparation"] for room in reversed(bo.rooms) if room["preparation"])
            assert "numero" not in json.dumps(vue)
            vues.append({k: v for k, v in vue.items() if k != "id"})
            preparation = salon.salles[1].preparation
            assert preparation is not None
            if demande:
                assert preparation.numero == 3, "précondition: le salon garde le numéro"
                lancement = {"action": "launch", "id": preparation.id, "pad": 0}
                assert await ana.client.call("preparation", lancement) == {"ok": True}
                assert salon.workers[1].champs() == ["2-3"]
            else:
                await ana.client.call("preparation", {"action": "cancel", "id": preparation.id})
        assert vues[0] == vues[1]
    finally:
        await fermer(ana, bo)


# ---- Une sauvegarde d'un jeu à la fois, par personne (§6.1, question 2) ----


async def test_la_meme_personne_ne_lance_pas_le_meme_jeu_dans_une_autre_salle(
    salon: Salon,
) -> None:
    """Ana lance Melee dans la salle 1: dans la salle 2, Melee lui est refusé
    avec la salle où elle joue. Les jumeaux: Bo y lance Melee en même temps,
    et Ana y lance un autre jeu."""
    sauvegarde(salon, ANA, 1)
    ana1 = await page(salon, 1, ANA, place=1)
    ana2 = await page(salon, 2, ANA, place=1)
    try:
        assert await lancer(ana1, save=2) == {"ok": True, "lance": True}
        refus = await lancer(ana2, save=0)
        assert refus == {"error": handlers.DEJA_EN_JEU.format(n=1)}
        refus = await lancer(ana2, save=2)
        assert refus == {"error": handlers.DEJA_EN_JEU.format(n=1)}
        assert salon.workers[2].lancements == []
        assert await lancer(ana2, save=0, key="Kart.iso") == {"ok": True, "lance": True}
        assert salon.workers[2].champs() == ["0"]
    finally:
        await fermer(ana1, ana2)
    salon.workers[2].places = ["-", "-", "-", "-"]
    bo = await page(salon, 2, BO, place=2)
    try:
        assert await lancer(bo, save=0) == {"ok": True, "lance": True}
        assert salon.workers[2].champs() == ["0", "0"]
    finally:
        await fermer(bo)


async def test_apres_redemarrage_le_salon_retrouve_le_verrou_dans_une_salle_sans_page(
    salon: Salon,
) -> None:
    premiere = sauvegarde(salon, ANA, 1)
    sauvegarde(salon, ANA, 2)
    verrou = premiere.parent / ".personal-locks" / premiere.name
    verrou.parent.mkdir()
    registre = salon.redemarrer()
    assert registre.eveilles() == []
    ana = await page(salon, 2, ANA, place=1)
    try:
        with verrou.open("wb") as fd:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            info = os.fstat(fd.fileno())
            salon.workers[1].verrou = info.st_dev, info.st_ino
            assert await lancer(ana, save=2, numero=2) == {
                "error": handlers.DEJA_EN_JEU.format(n=1)
            }
            assert salon.workers[2].lancements == []
            assert [n for n, _ in registre.eveilles()] == [2]
        # Le fichier est encore là, mais aucune salle ne tient plus ce verrou.
        assert verrou.is_file()
        salon.workers[1].verrou = None
        assert await lancer(ana, save=2, numero=2) == {"ok": True, "lance": True}
        assert salon.workers[2].champs() == ["2-2"]
    finally:
        await fermer(ana)


async def test_deux_lancements_simultanes_ne_prennent_pas_le_meme_numero(salon: Salon) -> None:
    """Ana lance « nouvelle partie » sur Melee dans deux salles au même instant.
    Chaque worker met un quart de seconde à répondre: sans le verrou de la
    personne, les deux lisent le disque avant que l'autre ait parlé, et les
    deux envoient `0-2`. Avec, l'un part et l'autre est refusé."""
    sauvegarde(salon, ANA, 1)
    for faux in salon.workers.values():
        faux.delai = 0.25
    ana1 = await page(salon, 1, ANA, place=1)
    ana2 = await page(salon, 2, ANA, place=1)
    try:
        reponses = await asyncio.gather(lancer(ana1, save=0), lancer(ana2, save=0))
        champs = salon.workers[1].champs() + salon.workers[2].champs()
        assert len(champs) == len(set(champs)), champs
        assert champs == ["0-2"]
        gagnante = 1 if salon.workers[1].lancements else 2
        refusee = 3 - gagnante
        assert reponses[gagnante - 1] == {"ok": True, "lance": True}
        assert reponses[refusee - 1] == {"error": handlers.DEJA_EN_JEU.format(n=gagnante)}
    finally:
        await fermer(ana1, ana2)


async def test_un_lancement_en_route_compte_jusqu_a_son_delai(salon: Salon) -> None:
    """Le lancement d'Ana en salle 1 est en route tant que la bibliothèque ne
    montre pas son jeu, et au plus `EN_ROUTE` secondes: une salle 1 dont le
    worker ne revient pas ne lui bloque pas Melee pour toujours."""
    from nel3ab_control.api.controllers import tablee

    sauvegarde(salon, ANA, 1)
    ana1 = await page(salon, 1, ANA, place=1)
    ana2 = await page(salon, 2, ANA, place=1)
    try:
        assert await lancer(ana1, save=2) == {"ok": True, "lance": True}
        assert salon.salles[1].tablee.lancement_actif() is not None
        horloge = salon.salles[1].tablee._horloge
        salon.salles[1].tablee._horloge = lambda: horloge() + tablee.EN_ROUTE + 1
        assert salon.salles[1].tablee.lancement_actif() is None
        assert await lancer(ana2, save=2) == {"ok": True, "lance": True}
        assert salon.workers[2].champs() == ["2"]
    finally:
        await fermer(ana1, ana2)


# ---- Un dossier de jeu qui ne se liste pas (relecture du 8 décembre 2026, défaut 1) ----


@pytest.fixture
def lisible_a_la_fin(salon: Salon) -> Iterator[None]:
    """Rend lisible chaque dossier de jeu à la fin, pour que pytest l'efface."""
    yield
    racine = salon.settings.personal_save_root
    for dossier in [racine, *racine.rglob("*")] if racine.exists() else []:
        if dossier.is_dir() and not dossier.is_symlink():
            dossier.chmod(0o755)


@pytest.mark.parametrize(
    ("vivantes", "lisible", "attendu"),
    [
        pytest.param(1, True, ["0-2"], id="un-lisible"),
        pytest.param(1, False, handlers.DOSSIER_INCONNU, id="un-illisible"),
        pytest.param(5, True, handlers.PLAFOND, id="cinq-lisible"),
        pytest.param(5, False, handlers.DOSSIER_INCONNU, id="cinq-illisible"),
    ],
)
@pytest.mark.usefixtures("lisible_a_la_fin")
async def test_un_dossier_de_jeu_illisible_n_envoie_ni_zero_ni_une_sixieme(
    salon: Salon, vivantes: int, lisible: bool, attendu: object
) -> None:
    """Les deux reproductions de la relecture, par la vraie socket: le dossier
    du jeu en mode 0311 (traversable, pas listable). Le salon envoyait `0`
    pour le n°1 vivant (le worker l'aurait rangé), et `0-7` pour cinq
    vivantes et une archive du n°6 (une sixième). Il refuse avec
    `DOSSIER_INCONNU`, et rien n'atteint le worker. Les jumeaux: lisible,
    `0-2`, et le plafond."""
    for numero in range(1, vivantes + 1):
        sauvegarde(salon, ANA, numero)
    jeu = salon.settings.personal_save_root / "melee-iso"
    if vivantes == 5:
        nom = dossier_personnel(ANA["Tailscale-User-Login"], 6)
        (jeu / "history" / f"{nom}-1").mkdir(parents=True)
    if not lisible:
        jeu.chmod(0o311)
        with pytest.raises(PermissionError):
            os.listdir(jeu)
    ana = await page(salon, 1, ANA, place=1)
    try:
        reponse = await lancer(ana, save=0)
        if isinstance(attendu, list):
            assert reponse == {"ok": True, "lance": True}
            assert salon.workers[1].champs() == attendu
        else:
            assert reponse == {"error": attendu}
            assert salon.workers[1].lancements == []
            # Le refus de `begin` n'ouvre rien; celui de `lancer` est essayé
            # par une préparation qui passe `begin` (essai suivant).
            assert salon.salles[1].preparation is None
    finally:
        await fermer(ana)


@pytest.mark.usefixtures("lisible_a_la_fin")
async def test_un_dossier_devenu_illisible_apres_begin_est_refuse_au_lancement(
    salon: Salon,
) -> None:
    """`begin` lit un dossier lisible et ouvre la préparation; le dossier ne
    se lit plus au moment de « Lancer »: `lancer` refuse à son tour, sous le
    verrou, et la préparation reste ouverte. Le jumeau: le dossier relu, le
    même « Lancer » part en `0-2`."""
    sauvegarde(salon, ANA, 1)
    jeu = salon.settings.personal_save_root / "melee-iso"
    ana = await page(salon, 1, ANA, place=1)
    try:
        assert await ana.client.call(
            "preparation", {"action": "begin", "key": "Melee.iso", "save": 0}
        ) == {"ok": True}
        preparation = salon.salles[1].preparation
        assert preparation is not None
        jeu.chmod(0o311)
        lancement = {"action": "launch", "id": preparation.id, "pad": 0}
        assert await ana.client.call("preparation", lancement) == {
            "error": handlers.DOSSIER_INCONNU
        }
        assert salon.workers[1].lancements == []
        assert salon.salles[1].preparation is not None
        jeu.chmod(0o755)
        assert await ana.client.call("preparation", lancement) == {"ok": True}
        assert salon.workers[1].champs() == ["0-2"]
    finally:
        await fermer(ana)


# ---- Les refus tôt et leurs filtres (relecture du 8 décembre 2026, défauts 3 et 4) ----


@pytest.mark.parametrize("vivantes", [4, 5])
async def test_begin_sans_lancement_direct_refuse_le_plafond_lui_meme(
    salon: Salon, vivantes: int
) -> None:
    """Le refus tôt du plafond, seul: `begin` sans `direct` n'appelle pas
    `lancer`, dont le second refus cachait le premier (défaut 3, mutant B3
    vert). À cinq, `begin` refuse et n'ouvre aucune préparation; le jumeau, à
    quatre, l'ouvre."""
    for numero in range(1, vivantes + 1):
        sauvegarde(salon, ANA, numero)
    ana = await page(salon, 1, ANA, place=1)
    try:
        reponse = await ana.client.call(
            "preparation", {"action": "begin", "key": "Melee.iso", "save": 0}
        )
        if vivantes == 5:
            assert reponse == {"error": handlers.PLAFOND}
            assert salon.salles[1].preparation is None
        else:
            assert reponse == {"ok": True}
            assert salon.salles[1].preparation is not None
        assert salon.workers[1].lancements == []
    finally:
        await fermer(ana)


async def test_tout_debloque_dans_une_salle_ne_bloque_pas_sa_sauvegarde_dans_l_autre(
    salon: Salon,
) -> None:
    """Le filtre « sauvegarde du lanceur » de `deja_en_jeu` (défaut 4): Ana
    joue Melee sur « tout débloqué » en salle 1, qui ne prend pas son verrou
    de personne. En salle 2, sa propre sauvegarde part. Le jumeau est
    `test_la_meme_personne_ne_lance_pas_le_meme_jeu_dans_une_autre_salle`:
    sur sa sauvegarde en salle 1, la salle 2 lui est refusée."""
    sauvegarde(salon, ANA, 1)
    ana1 = await page(salon, 1, ANA, place=1)
    ana2 = await page(salon, 2, ANA, place=1)
    try:
        assert await lancer(ana1, save=1) == {"ok": True, "lance": True}
        assert salon.workers[1].champs() == ["1"]
        assert await lancer(ana2, save=2) == {"ok": True, "lance": True}
        assert salon.workers[2].champs() == ["2"]
    finally:
        await fermer(ana1, ana2)


# ---- Une page de banc (labo Switch du 8 décembre 2026, constat 1) ----


async def test_une_page_de_banc_ne_relance_pas_le_meme_jeu_dans_une_autre_salle(
    salon: Salon,
) -> None:
    """Le salon n'écrit pas au journal des parties le lancement d'une page de
    banc (`_joueur`), et `deja_en_jeu` lisait ce même champ: Ana, depuis une
    page de banc, lançait Melee en salle 2 pendant qu'elle le jouait en
    salle 1, et seul le verrou du worker la gardait au menu, sans un mot. Le
    worker a pourtant reçu son identité: le refus la voit. Le journal des
    parties reste vide. Les jumeaux: Bo lance Melee en salle 2, et la même
    page de banc d'Ana y lance Kart."""
    sauvegarde(salon, ANA, 1)
    ana1 = await page(salon, 1, ANA, place=1, banc=True)
    ana2 = await page(salon, 2, ANA, place=1, banc=True)
    try:
        assert await lancer(ana1, save=2) == {"ok": True, "lance": True}
        assert shlex.split(salon.workers[1].lancements[0])[-1] == ANA["Tailscale-User-Login"]
        assert await lancer(ana2, save=2) == {"error": handlers.DEJA_EN_JEU.format(n=1)}
        assert await lancer(ana2, save=0) == {"error": handlers.DEJA_EN_JEU.format(n=1)}
        assert salon.workers[2].lancements == []
        assert await lancer(ana2, save=0, key="Kart.iso") == {"ok": True, "lance": True}
        parties = salon.salles[1].tablee.parties.lire(ANA["Tailscale-User-Login"])
        assert [ligne for ligne in parties if ligne.get("quoi") == "lancement"] == []
    finally:
        await fermer(ana1, ana2)
    salon.workers[2].places = ["-", "-", "-", "-"]
    bo = await page(salon, 2, BO, place=2)
    try:
        assert await lancer(bo, save=0) == {"ok": True, "lance": True}
        # Le jumeau du journal: une page ordinaire y écrit son lancement, lu
        # par la même clé.
        lignes = salon.salles[2].tablee.parties.lire(BO["Tailscale-User-Login"])
        assert [ligne["quoi"] for ligne in lignes if ligne.get("quoi") == "lancement"] == [
            "lancement"
        ]
    finally:
        await fermer(bo)


async def test_une_page_de_banc_sur_tout_debloque_ne_bloque_rien(salon: Salon) -> None:
    """Le jumeau du filtre pour une page de banc: « tout débloqué » ne prend
    pas le verrou de la personne, en banc comme ailleurs."""
    sauvegarde(salon, ANA, 1)
    ana1 = await page(salon, 1, ANA, place=1, banc=True)
    ana2 = await page(salon, 2, ANA, place=1, banc=True)
    try:
        assert await lancer(ana1, save=1) == {"ok": True, "lance": True}
        assert await lancer(ana2, save=2) == {"ok": True, "lance": True}
    finally:
        await fermer(ana1, ana2)


# ---- Le numéro du jeu en cours, à la seule page de qui l'a lancé (relecture, défaut 2) ----


async def _derniere_salle(vue: Page, condition: Callable[[dict], object], essais: int = 80) -> dict:
    """La dernière salle reçue par cette page qui remplit `condition`."""
    for _ in range(essais):
        trouvees = [room for room in vue.rooms if condition(room)]
        if trouvees:
            return trouvees[-1]
        await asyncio.sleep(0.05)
    raise AssertionError("la page n'a pas reçu la salle attendue")


@pytest.mark.parametrize(
    ("demande", "attendu"),
    [
        pytest.param({"save": 2, "numero": 3}, 3, id="reprise-n3"),
        pytest.param({"save": 0}, 4, id="nouvelle-n4"),
        pytest.param({"save": 2}, 1, id="reprise-n1"),
        pytest.param({"save": 1}, None, id="tout-debloque"),
    ],
)
async def test_la_salle_dit_le_numero_du_jeu_en_cours_a_la_seule_page_de_qui_l_a_lance(
    salon: Salon, demande: dict, attendu: int | None
) -> None:
    """Une page rechargée pendant que la salle joue le n°3 n'a plus l'annonce
    `saveNumero`: sa relance Wii reprenait le n°1. Le salon dit le numéro dans
    la salle qu'il publie, `lancement.numero`, à la page de qui a lancé et à
    elle seule (réponse 6 du propriétaire), sur la socket comme sur
    `GET /api/room`. Les jumeaux: Bo, dans la même salle, lit `null`; « tout
    débloqué » n'est la sauvegarde de personne."""
    for numero in (1, 3):
        sauvegarde(salon, ANA, numero)
    ana = await page(salon, 1, ANA, place=1)
    bo = await page(salon, 1, BO)
    try:
        assert await lancer(ana, **demande) == {"ok": True, "lance": True}
        salon.roms["current"] = 0
        pour_ana = await _derniere_salle(ana, lambda room: room.get("lancement"))
        pour_bo = await _derniere_salle(bo, lambda room: room.get("lancement"))
        assert pour_ana["lancement"]["par"]["moi"] is True
        assert pour_ana["lancement"]["numero"] == attendu
        assert pour_bo["lancement"]["par"]["moi"] is False
        assert pour_bo["lancement"]["numero"] is None
        async with httpx.AsyncClient(base_url=salon.url) as http:
            for qui, numero in ((ANA, attendu), (BO, None)):
                lue = (await http.get("/api/room", headers=qui)).json()
                assert lue["lancement"]["numero"] == numero, qui
    finally:
        await fermer(ana, bo)


async def test_le_numero_de_la_preparation_va_a_la_seule_page_de_qui_la_prepare(
    salon: Salon,
) -> None:
    """La ligne « Sauvegarde : ma sauvegarde » de la préparation ne nommait pas
    la sauvegarde numérotée: la préparation publiée ne porte que le code. Le
    salon dit le numéro à la page de qui prépare (`numero_prepare`), et à elle
    seule; Bo lit `null`, et la préparation elle-même ne change pas. Le
    jumeau: une nouvelle partie ne porte aucun numéro tant qu'elle n'est pas
    lancée."""
    for numero in (1, 3):
        sauvegarde(salon, ANA, numero)
    ana = await page(salon, 1, ANA, place=1)
    bo = await page(salon, 1, BO)
    try:
        for demande, attendu in (({"save": 2, "numero": 3}, 3), ({"save": 0}, None)):
            ana.rooms.clear()
            bo.rooms.clear()
            assert await ana.client.call(
                "preparation", {"action": "begin", "key": "Melee.iso", **demande}
            ) == {"ok": True}
            pour_ana = await _derniere_salle(ana, lambda room: room.get("preparation"))
            pour_bo = await _derniere_salle(bo, lambda room: room.get("preparation"))
            assert pour_ana["numero_prepare"] == attendu
            assert pour_bo["numero_prepare"] is None
            assert "numero" not in json.dumps(pour_bo["preparation"])
            preparation = salon.salles[1].preparation
            assert preparation is not None
            await ana.client.call("preparation", {"action": "cancel", "id": preparation.id})
    finally:
        await fermer(ana, bo)


# ---- La salle revenue sur son menu sans démarrer le jeu (labos du 8 décembre 2026) ----


@pytest.mark.parametrize(
    ("apres", "rate"),
    [
        pytest.param({"current": None, "depuis": 2_000}, True, id="menu-du-nouveau-worker"),
        pytest.param({"current": 0, "depuis": 2_000}, False, id="jeu-du-nouveau-worker"),
        pytest.param({"current": None, "depuis": -60_000}, False, id="menu-de-l-ancien-worker"),
    ],
)
async def test_la_salle_dit_le_lancement_que_le_worker_n_a_pas_demarre(
    salon: Salon, apres: dict, rate: bool
) -> None:
    """Après un refus du worker (verrou de la personne, plantage avant le
    moteur), la page de qui lance restait sur « … démarre », puis « Aucune
    image en 6 min ». Le salon le sait: le nouveau worker, parti après
    l'accord du lancement, sert son menu. Chaque annonce `booting` porte
    l'identifiant du lancement, et la salle publie `demarrage_rate` à toutes
    les pages. Les jumeaux: le nouveau worker sur le jeu; l'ancien worker
    encore sur son menu."""
    import time

    sauvegarde(salon, ANA, 1)
    ana = await page(salon, 1, ANA, place=1)
    bo = await page(salon, 1, BO)
    try:
        assert await lancer(ana, save=2) == {"ok": True, "lance": True}
        for _ in range(50):
            if ana.booting and bo.booting:
                break
            await asyncio.sleep(0.05)
        (pour_ana,) = ana.booting
        (pour_bo,) = bo.booting
        ident = pour_ana["lancement"]
        assert isinstance(ident, str) and ident, pour_ana
        assert pour_bo["lancement"] == ident
        # Deux tours de la lecture des places (une par seconde): la première
        # diffusion de la salle est passée, et seul le changement que l'essai
        # fait ensuite peut en provoquer une autre.
        await asyncio.sleep(2.5)
        assert all(room.get("demarrage_rate") is None for room in ana.rooms + bo.rooms)
        salon.roms.update(
            current=apres["current"], depuis_ms=int(time.time() * 1000) + apres["depuis"]
        )
        if rate:
            for vue in (ana, bo):
                vu = await _derniere_salle(vue, lambda room: room.get("demarrage_rate"))
                assert vu["demarrage_rate"] == ident
        else:
            # Deux tours encore, puis la salle telle que la route la rend.
            await asyncio.sleep(2.5)
            assert all(room.get("demarrage_rate") is None for room in ana.rooms + bo.rooms)
            async with httpx.AsyncClient(base_url=salon.url) as http:
                assert (await http.get("/api/room", headers=ANA)).json()["demarrage_rate"] is None
    finally:
        await fermer(ana, bo)


async def test_un_nouveau_lancement_efface_le_lancement_rate(salon: Salon) -> None:
    """Le lancement suivant porte un autre identifiant, et la salle cesse de
    publier l'ancien: une page qui relance ne lit pas l'échec du précédent."""
    import time

    sauvegarde(salon, ANA, 1)
    ana = await page(salon, 1, ANA, place=1)
    try:
        assert await lancer(ana, save=2) == {"ok": True, "lance": True}
        salon.roms.update(current=None, depuis_ms=int(time.time() * 1000) + 2_000)
        vu = await _derniere_salle(ana, lambda room: room.get("demarrage_rate"))
        premier = vu["demarrage_rate"]
        salon.roms.update(depuis_ms=int(time.time() * 1000) - 60_000)
        ana.booting.clear()
        ana.rooms.clear()
        assert await lancer(ana, save=2) == {"ok": True, "lance": True}
        for _ in range(50):
            if ana.booting:
                break
            await asyncio.sleep(0.05)
        assert ana.booting[0]["lancement"] != premier
        apres = await _derniere_salle(ana, lambda room: "demarrage_rate" in room)
        assert apres["demarrage_rate"] is None
    finally:
        await fermer(ana)
