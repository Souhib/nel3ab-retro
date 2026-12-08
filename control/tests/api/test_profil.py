"""Le carnet de jeu: quatre lectures, à son nom et au sien seul.

Les lignes du journal sont écrites avec leur heure, par le vrai `Parties`, puis
relues par les routes: c'est le chemin du salon. Les sauvegardes sont de vrais
dossiers jetables, aux noms que le worker leur donne.
"""

import json
import logging
import os
import re
import shutil
import stat
import unicodedata
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType

import anyio
import httpx
import pytest
from fastapi import FastAPI

from nel3ab_control.catalogue import NAME
from nel3ab_control.parties import JeuJoue, Parties
from nel3ab_control.personnes import dossier_personnel, empreinte
from nel3ab_control.settings import Settings
from tests.conftest import SOUHIB, VINCENT
from tests.page_requise import avec_la_page

ALICE = {"Tailscale-User-Login": "alice@example.com", "Tailscale-User-Name": "Alice"}
BENOIT = {"Tailscale-User-Login": "benoit@example.com", "Tailscale-User-Name": "Benoit"}
ROUTES = ["/api/me/profil", "/api/me/jeux", "/api/me/parties", "/api/me/sauvegardes"]
MARIO = {"cle": "Mario Kart Double Dash.rvz", "console": "gc", "titre": "Mario Kart Double Dash"}
TENNIS = {"cle": "Mario Tennis Aces.nsp", "console": "switch", "titre": "Mario Tennis Aces"}
#: Une soirée passée: les places « en cours » commencent maintenant, donc après elle.
SOIR = datetime(2026, 11, 14, 20, 0, tzinfo=UTC)


def place(
    parties: Parties,
    login: str,
    ident: str,
    debut: datetime,
    secondes: float | None,
    jeu: dict | None = MARIO,
    lance: tuple[str, str] | None = None,
    sauvegarde: str = "lanceur",
    salle: int = 1,
) -> None:
    """Une place au journal, telle que la tablée l'écrit. Sans fin si `secondes` est rien."""
    parties.ecrire(
        login,
        "place_debut",
        quand=debut,
        id=ident,
        salle=salle,
        place=1,
        jeu=jeu,
        lance={"empreinte": empreinte(lance[0]), "pseudo": lance[1]} if lance else None,
        sauvegarde=sauvegarde,
    )
    if secondes is not None:
        parties.ecrire(
            login,
            "place_fin",
            quand=debut + timedelta(seconds=secondes),
            id=ident,
            salle=salle,
            secondes=secondes,
            raison="deconnectee",
        )


@pytest.fixture
def parties(app: FastAPI) -> Parties:
    return app.state.parties


async def test_sans_identite_chaque_lecture_refuse(client: httpx.AsyncClient) -> None:
    for route in ROUTES:
        reponse = await client.get(route)
        assert reponse.status_code == 401, route


async def test_avec_identite_chaque_lecture_repond(client: httpx.AsyncClient) -> None:
    """Le jumeau: un carnet vide est un carnet, pas une erreur."""
    for route in ROUTES:
        reponse = await client.get(route, headers=ALICE)
        assert reponse.status_code == 200, (route, reponse.text)
    profil = (await client.get("/api/me/profil", headers=ALICE)).json()
    assert profil["pseudo"] == "Alice"
    assert (profil["jeux"], profil["parties"], profil["secondes"]) == (0, 0, 0)
    assert profil["depuis"] is None


def test_aucune_lecture_ne_prend_d_adresse_en_parametre(app: FastAPI) -> None:
    """Personne ne peut demander le carnet d'un autre: il n'y a rien à demander."""
    chemins = app.openapi()["paths"]
    for route in ROUTES:
        parametres = chemins[route]["get"].get("parameters", [])
        noms = {parametre["name"] for parametre in parametres}
        # `strict` (la liste des sauvegardes, ADR D83) et `numeros` (les
        # sauvegardes numérotées, contrats.md §3.1) sont des booléens: ils
        # changent ce que la liste montre, jamais à qui elle est.
        assert noms <= {"avant", "limite", "strict", "numeros"}, (route, noms)
    assert "/profil" not in chemins


async def test_un_parametre_d_adresse_glisse_dans_la_demande_est_ignore(
    client: httpx.AsyncClient, parties: Parties
) -> None:
    place(parties, "benoit@example.com", "b" * 16, SOIR, 600)
    for nom in ("login", "qui", "salle"):
        reponse = await client.get(f"/api/me/jeux?{nom}=benoit@example.com", headers=ALICE)
        assert reponse.status_code == 200
        assert reponse.json() == []
    # Le jumeau: Benoît, lui, voit son jeu.
    assert len((await client.get("/api/me/jeux", headers=BENOIT)).json()) == 1


async def test_deux_adresses_au_meme_nom_lisible_et_au_meme_pseudo_ne_se_voient_pas(
    client: httpx.AsyncClient, app: FastAPI, parties: Parties, settings: Settings
) -> None:
    plus = {"Tailscale-User-Login": "alex+test@example.com", "Tailscale-User-Name": "Alex"}
    tiret = {"Tailscale-User-Login": "alex-test@example.com", "Tailscale-User-Name": "Alex"}
    place(parties, "alex+test@example.com", "1" * 16, SOIR, 600)
    place(parties, "alex-test@example.com", "2" * 16, SOIR, 60, jeu=TENNIS)
    sauvegarde(settings, "alex+test@example.com", "mario-kart-double-dash-rvz")

    vu_plus = (await client.get("/api/me/jeux", headers=plus)).json()
    vu_tiret = (await client.get("/api/me/jeux", headers=tiret)).json()
    assert [jeu["titre"] for jeu in vu_plus] == ["Mario Kart Double Dash"]
    assert [jeu["titre"] for jeu in vu_tiret] == ["Mario Tennis Aces"]
    assert len((await client.get("/api/me/sauvegardes", headers=plus)).json()) == 1
    assert (await client.get("/api/me/sauvegardes", headers=tiret)).json() == []


async def test_joue_chez_quelqu_un_n_est_pas_une_sauvegarde_a_soi(
    client: httpx.AsyncClient, parties: Parties, settings: Settings
) -> None:
    """Décision du 21 novembre 2026: la sauvegarde est à qui a lancé."""
    benoit = ("benoit@example.com", "Benoît")
    parties.ecrire(
        "benoit@example.com",
        "lancement",
        quand=SOIR,
        salle=1,
        jeu=MARIO,
        emplacement="reprendre",
        sauvegarde="lanceur",
    )
    place(parties, "benoit@example.com", "b" * 16, SOIR, 3600, lance=benoit)
    place(parties, "alice@example.com", "a" * 16, SOIR, 3000, lance=benoit)
    sauvegarde(settings, "benoit@example.com", "mario-kart-double-dash-rvz")

    alice = (await client.get("/api/me/jeux", headers=ALICE)).json()
    assert len(alice) == 1
    assert alice[0]["chez"] == [{"pseudo": "Benoît", "parties": 1, "secondes": 3000}]
    assert alice[0]["sauvegarde"] is None
    assert alice[0]["lancements"] == 0
    partie = (await client.get("/api/me/parties", headers=ALICE)).json()["parties"][0]
    assert (partie["sauvegarde"], partie["lance_par"]) == ("du_lanceur", "Benoît")
    assert (await client.get("/api/me/sauvegardes", headers=ALICE)).json() == []

    # Le jumeau: chez Benoît, c'est sa sauvegarde, et elle est sur sa carte.
    lui = (await client.get("/api/me/jeux", headers=BENOIT)).json()
    assert lui[0]["chez"] == []
    assert lui[0]["lancements"] == 1
    assert lui[0]["sauvegarde"]["octets"] == len(b"progression")
    sienne = (await client.get("/api/me/parties", headers=BENOIT)).json()["parties"][0]
    assert (sienne["sauvegarde"], sienne["lance_par"]) == ("mienne", None)


async def test_tout_debloque_est_commun_meme_lance_par_un_autre(
    client: httpx.AsyncClient, parties: Parties
) -> None:
    place(
        parties,
        "alice@example.com",
        "a" * 16,
        SOIR,
        900,
        lance=("benoit@example.com", "Benoît"),
        sauvegarde="commune",
    )
    jeu = (await client.get("/api/me/jeux", headers=ALICE)).json()[0]
    assert jeu["chez"] == []
    assert jeu["communes"] == 1
    partie = (await client.get("/api/me/parties", headers=ALICE)).json()["parties"][0]
    assert (partie["sauvegarde"], partie["lance_par"]) == ("commune", "Benoît")


async def test_les_places_de_suite_font_une_partie_et_deux_onglets_ne_comptent_pas_double(
    client: httpx.AsyncClient, parties: Parties
) -> None:
    alice = "alice@example.com"
    # Une reconnexion de trente secondes: la même partie.
    place(parties, alice, "1" * 16, SOIR, 600)
    place(parties, alice, "2" * 16, SOIR + timedelta(seconds=630), 300)
    # Un deuxième onglet ouvert pendant la place 2: rien de plus.
    place(parties, alice, "3" * 16, SOIR + timedelta(seconds=700), 100)
    # Dix minutes plus tard: une autre partie.
    place(parties, alice, "4" * 16, SOIR + timedelta(seconds=1530), 60)

    reponse = (await client.get("/api/me/parties", headers=ALICE)).json()["parties"]
    assert [(partie["id"], partie["secondes"]) for partie in reponse] == [
        ("4" * 16, 60),
        ("1" * 16, 900),
    ]
    profil = (await client.get("/api/me/profil", headers=ALICE)).json()
    assert (profil["parties"], profil["secondes"], profil["jeux"]) == (2, 960, 1)


async def test_un_autre_jeu_entre_deux_places_coupe_la_partie(
    client: httpx.AsyncClient, parties: Parties
) -> None:
    alice = "alice@example.com"
    place(parties, alice, "1" * 16, SOIR, 600)
    place(parties, alice, "2" * 16, SOIR + timedelta(seconds=610), 10, jeu=TENNIS)
    place(parties, alice, "3" * 16, SOIR + timedelta(seconds=630), 60)
    reponse = (await client.get("/api/me/parties", headers=ALICE)).json()["parties"]
    assert [partie["titre"] for partie in reponse] == [
        "Mario Kart Double Dash",
        "Mario Tennis Aces",
        "Mario Kart Double Dash",
    ]


async def test_le_menu_n_est_pas_une_partie(client: httpx.AsyncClient, parties: Parties) -> None:
    place(parties, "alice@example.com", "1" * 16, SOIR, 600, jeu=None)
    assert (await client.get("/api/me/parties", headers=ALICE)).json()["parties"] == []
    profil = (await client.get("/api/me/profil", headers=ALICE)).json()
    assert profil["jeux"] == 0
    # La ligne compte quand même pour « depuis quand »: c'est une visite.
    assert profil["depuis"] is not None


async def test_une_fin_jamais_vue_reste_inconnue_et_une_place_ouverte_est_en_cours(
    client: httpx.AsyncClient, app: FastAPI, parties: Parties
) -> None:
    place(parties, "alice@example.com", "1" * 16, SOIR, None)
    partie = (await client.get("/api/me/parties", headers=ALICE)).json()["parties"][0]
    assert (partie["complete"], partie["secondes"], partie["fin"], partie["en_cours"]) == (
        False,
        0,
        None,
        False,
    )
    assert (await client.get("/api/me/profil", headers=ALICE)).json()["inconnues"] == 1

    # Le jumeau: une place tenue en ce moment dans une salle est en cours, avec
    # son temps déjà écoulé, et la place d'avant reste inconnue.
    rooms = app.state.salons.pour(1)
    rooms.tablee.jeu(JeuJoue(cle=MARIO["cle"], console="gc", titre=MARIO["titre"]))
    rooms.claim(2, "sid-alice", "Alice", login="alice@example.com")
    recentes = (await client.get("/api/me/parties", headers=ALICE)).json()["parties"]
    assert [(partie["en_cours"], partie["complete"]) for partie in recentes] == [
        (True, True),
        (False, False),
    ]
    assert recentes[0]["fin"] is None
    jeux = (await client.get("/api/me/jeux", headers=ALICE)).json()
    assert [jeu["en_cours"] for jeu in jeux] == [True]
    assert (await client.get("/api/me/profil", headers=ALICE)).json()["inconnues"] == 1


async def test_les_parties_se_lisent_par_pages(client: httpx.AsyncClient, parties: Parties) -> None:
    for rang in range(5):
        debut = SOIR + timedelta(hours=rang)
        place(parties, "alice@example.com", f"{rang:016x}", debut, 60)
    vues: list[str] = []
    avant = None
    pages = 0
    while True:
        adresse = "/api/me/parties?limite=2" + (f"&avant={avant}" if avant else "")
        page = (await client.get(adresse, headers=ALICE)).json()
        vues.extend(partie["id"] for partie in page["parties"])
        pages += 1
        avant = page["suivant"]
        if avant is None:
            break
    assert pages == 3
    assert vues == [f"{rang:016x}" for rang in reversed(range(5))]


@pytest.mark.parametrize(
    ("requete", "attendu"),
    [
        ("limite=0", 422),
        ("limite=101", 422),
        ("limite=1", 200),
        ("limite=100", 200),
        ("avant=pas-un-curseur", 422),
        (f"avant={'f' * 16}", 422),
    ],
)
async def test_les_bornes_de_la_pagination(
    client: httpx.AsyncClient, parties: Parties, requete: str, attendu: int
) -> None:
    place(parties, "alice@example.com", "1" * 16, SOIR, 60)
    reponse = await client.get(f"/api/me/parties?{requete}", headers=ALICE)
    assert reponse.status_code == attendu, reponse.text


def sauvegarde(settings: Settings, login: str, jeu: str) -> Path:
    """Une sauvegarde Dolphin personnelle, au nom que le worker lui donne."""
    nom = dossier_personnel(login)
    assert nom is not None
    dossier = settings.personal_save_root / jeu / nom
    dossier.mkdir(parents=True)
    (dossier / "01-GM4E-MarioKart.gci").write_bytes(b"progression")
    return dossier


def switch(settings: Settings, login: str, titre: str, famille: str = "switch") -> Path:
    racine = settings.personal_save_root.parent / f"etat-{famille}"
    config = settings.switch_config if famille == "switch" else settings.switch2_config
    config.write_text(json.dumps({"state": str(racine)}))
    nom = dossier_personnel(login)
    assert nom is not None
    return racine / titre / nom


async def test_les_sauvegardes_viennent_du_disque_sans_rien_ouvrir(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    alice = "alice@example.com"
    gc = sauvegarde(settings, alice, "mario-kart-double-dash-rvz")
    os.utime(gc / "01-GM4E-MarioKart.gci", (1_763_000_000, 1_763_000_000))
    historique = gc.parent / "history"
    historique.mkdir()
    for suffixe in ("1763000000000000001", "1763000000000000002"):
        (historique / f"{gc.name}-{suffixe}").mkdir()
    # Ni la version d'un autre, ni un nom qui n'en est pas une.
    (historique / f"{dossier_personnel('benoit@example.com')}-1").mkdir()
    (historique / f"{gc.name}-copie").mkdir()
    # Un ancien emplacement d'avant l'empreinte n'appartient à personne.
    (gc.parent / "joueur-alice-example-com").mkdir()
    (settings.salles_dir / "1").mkdir(parents=True)
    (settings.salles_dir / "1" / NAME).write_text(
        json.dumps(
            {
                "version": 1,
                "scanned_ms": 1,
                "roms": [
                    {
                        "name": "Mario Kart: Double Dash!!",
                        "maker": None,
                        "about": None,
                        "art": False,
                        "console": "gc",
                        "key": "Mario Kart Double Dash.rvz",
                    }
                ],
            }
        )
    )

    tennis = switch(settings, alice, "0100bde00862a000")
    partie = tennis / "data/bis/user/save/0000000000000001/0"
    partie.mkdir(parents=True)
    (partie / "save.dat").write_bytes(b"x" * 1000)
    # Un tube nommé DANS la partie: un lecteur qui l'ouvrirait attendrait pour toujours.
    os.mkfifo(tennis / "data/bis/user/flux.h264")
    os.mkfifo(tennis / "full.h264")
    # Un lien vers un gros fichier hors de la partie n'est pas suivi.
    gros = settings.personal_save_root.parent / "gros"
    gros.write_bytes(b"y" * 5000)
    (tennis / "data/bis/user/lien").symlink_to(gros)
    # Le système émulé, hors du sous-arbre sauvegardé, ne compte pas.
    (tennis / "data/system").mkdir(parents=True)
    (tennis / "data/system/firmware.bin").write_bytes(b"z" * 9000)
    for copie in ("20260913T191500", "20260913T201500"):
        (tennis / "backups" / copie).mkdir(parents=True)

    vues = (await client.get("/api/me/sauvegardes", headers=ALICE)).json()
    par_titre = {vue["titre"]: vue for vue in vues}
    assert set(par_titre) == {"Mario Kart: Double Dash!!", "0100BDE00862A000"}
    mario = par_titre["Mario Kart: Double Dash!!"]
    assert (mario["relie"], mario["console"]["code"]) == (True, "gc")
    # D19: la clé du jeu, pour savoir si « ma sauvegarde » existe pour lui.
    assert mario["cle"] == "Mario Kart Double Dash.rvz"
    assert mario["sauvegarde"]["versions"] == 2
    assert mario["sauvegarde"]["octets"] == len(b"progression")
    assert mario["sauvegarde"]["derniere_ecriture"].startswith("2025-11-13")
    switch_vue = par_titre["0100BDE00862A000"]
    assert (switch_vue["relie"], switch_vue["console"]["code"]) == (False, "switch")
    assert switch_vue["cle"] is None, "pas relié: pas de clé"
    assert switch_vue["sauvegarde"]["octets"] == 1000
    assert switch_vue["sauvegarde"]["copies"] == 2


async def test_rien_ne_sort_qui_dise_une_adresse_un_chemin_ou_un_dossier(
    client: httpx.AsyncClient, parties: Parties, settings: Settings
) -> None:
    place(parties, "alice@example.com", "a" * 16, SOIR, 600, lance=("benoit@example.com", "Benoît"))
    sauvegarde(settings, "alice@example.com", "mario-kart-double-dash-rvz")
    tout = ""
    for route in ROUTES:
        tout += (await client.get(route, headers=ALICE)).text
    assert "@" not in tout
    assert str(settings.personal_save_root.parent) not in tout
    assert "joueur-" not in tout
    assert empreinte("benoit@example.com") not in tout
    assert empreinte("alice@example.com") not in tout
    assert not re.search(r"[0-9a-f]{64}", tout)


async def test_le_carnet_est_servi_sans_identite_et_sans_rien_demander_ailleurs(
    client: httpx.AsyncClient,
) -> None:
    reponse = await client.get("/profil", headers={})
    assert reponse.status_code == 200
    assert reponse.headers["content-type"].startswith("text/html")
    page = reponse.text
    assert "<!--BOBINE" not in page
    assert "/*__BOBINE__*/" not in page
    assert "/*__POLICES__*/" not in page
    assert "@font-face" in page
    # Le tableau des dernières parties remplace l'étagère, les tambours et
    # Bobine (ADR D41, 24 novembre 2026).
    assert 'class="scores rt-scores"' in page
    for parti in ('id="tambours"', 'id="etagere"', 'class="bob', 'class="bulle"'):
        assert parti not in page, parti
    # Aucune requête vers une autre machine: ni police, ni image, ni script.
    assert not re.search(r"""(src|href)=["']?(https?:)?//""", page)
    assert "url(http" not in page
    # Il demande ses données au salon, et à lui seul.
    for route in ("/api/me/profil", "/api/me/sauvegardes", "/api/me/parties"):
        assert route in page


async def test_le_carnet_ne_nomme_pas_le_service_quand_il_se_tait(
    client: httpx.AsyncClient,
) -> None:
    """La charte de la page (front/src/lib/mots.ts): l'effet, puis l'action.

    « Le salon ne répond pas. » nommait un programme que le visiteur ne connaît
    pas; la page de la salle l'avait retiré, le carnet le gardait (vérification
    finale du 22 novembre 2026).
    """
    page = (await client.get("/profil", headers={})).text
    assert "salon ne répond" not in page
    # Le jumeau: le message existe toujours, en mots du visiteur.
    assert "Pas de réponse. Recharge la page dans un instant." in page


async def test_l_accueil_mene_au_carnet_les_visiteurs_identifies(client: httpx.AsyncClient) -> None:
    page = (await client.get("/")).text
    assert 'href="/profil"' in page
    assert 'fetch("/api/me"' in page


async def test_deux_personnes_deux_carnets_par_les_entetes_du_proxy(
    client: httpx.AsyncClient, parties: Parties
) -> None:
    """Avec les identités communes des essais, pour le pseudo choisi par le salon."""
    place(parties, "souhib@example.com", "1" * 16, SOIR, 120)
    assert (await client.get("/api/me/profil", headers=SOUHIB)).json()["parties"] == 1
    assert (await client.get("/api/me/profil", headers=VINCENT)).json()["parties"] == 0


@pytest.mark.parametrize(
    ("title_id", "relie"),
    [
        ("0100bde00862a000", True),
        # Les jumeaux: un identifiant mal formé ne relie rien, et ne fait pas
        # tomber le jeu du catalogue.
        ("0100BDE00862A000", False),
        ("../0100bde00862a0", False),
        (None, False),
    ],
)
async def test_une_sauvegarde_switch_porte_le_nom_du_jeu_que_le_catalogue_publie(
    client: httpx.AsyncClient, settings: Settings, title_id: str | None, relie: bool
) -> None:
    alice = "alice@example.com"
    (settings.salles_dir / "1").mkdir(parents=True)
    (settings.salles_dir / "1" / NAME).write_text(
        json.dumps(
            {
                "version": 1,
                "scanned_ms": 1,
                "roms": [
                    {
                        "name": "Mario Tennis Aces",
                        "maker": None,
                        "about": None,
                        "art": True,
                        "console": "switch",
                        "key": "Mario Tennis Aces.xci",
                        "title_id": title_id,
                    }
                ],
            }
        )
    )
    partie = switch(settings, alice, "0100bde00862a000") / "data/bis/user/save/1/0"
    partie.mkdir(parents=True)
    (partie / "save.dat").write_bytes(b"x" * 10)

    vues = (await client.get("/api/me/sauvegardes", headers=ALICE)).json()
    assert len(vues) == 1
    assert vues[0]["relie"] is relie
    assert vues[0]["titre"] == ("Mario Tennis Aces" if relie else "0100BDE00862A000")
    assert vues[0]["cle"] == ("Mario Tennis Aces.xci" if relie else None)
    assert vues[0]["console"]["code"] == "switch"
    catalogue = (await client.get("/api/catalogue")).json()
    assert [jeu["key"] for jeu in catalogue["games"]] == ["Mario Tennis Aces.xci"]


def xbox360(settings: Settings, login: str, titre: str) -> Path:
    """L'emplacement personnel Xbox 360, au chemin que `xbox360-room.py` lui donne.

    La configuration est écrite là où la fixture `settings` la place, sans lire
    le réglage: l'essai doit pouvoir échouer sur un salon qui ne le connaît pas.
    """
    racine = settings.personal_save_root.parent / "etat-xbox360"
    (settings.personal_save_root.parent / "xbox360.json").write_text(
        json.dumps({"state": str(racine)})
    )
    nom = dossier_personnel(login)
    assert nom is not None
    return racine / titre / nom


def catalogue_sonic(settings: Settings, title_id: str | None = "534507d6") -> None:
    (settings.salles_dir / "1").mkdir(parents=True)
    (settings.salles_dir / "1" / NAME).write_text(
        json.dumps(
            {
                "version": 1,
                "scanned_ms": 1,
                "roms": [
                    {
                        "name": "Sonic the Hedgehog",
                        "maker": None,
                        "about": None,
                        "art": True,
                        "console": "x360",
                        "key": "Sonic the Hedgehog.iso",
                        "title_id": title_id,
                    }
                ],
            }
        )
    )


async def test_une_sauvegarde_xbox_360_est_listee_et_porte_le_nom_de_son_jeu(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """Jusqu'au 22 novembre 2026, le carnet ne connaissait que Dolphin et les deux Switch."""
    alice = "alice@example.com"
    catalogue_sonic(settings)
    sonic = xbox360(settings, alice, "534507d6")
    # Ce que `backup` de l'adaptateur garde: les profils et leurs parties.
    partie = sonic / "xenia/content/E030000012345678/534507D6/00000001"
    partie.mkdir(parents=True)
    (partie / "SAVE").write_bytes(b"x" * 700)
    # Ce qui n'est pas la partie: le journal et les captures d'écran de Xenia.
    (sonic / "xenia-horodate.log").write_bytes(b"j" * 9000)
    (sonic / "captures").mkdir()
    (sonic / "captures/0001.png").write_bytes(b"p" * 9000)
    (sonic / "xenia/cache_host").mkdir(parents=True)
    (sonic / "xenia/cache_host/shaders.bin").write_bytes(b"c" * 9000)
    for copie in ("20261121T201500-1", "20261121T213000-2"):
        (sonic / "backups" / copie / "content").mkdir(parents=True)

    vues = (await client.get("/api/me/sauvegardes", headers=ALICE)).json()

    assert len(vues) == 1, vues
    (vue,) = vues
    assert (vue["titre"], vue["relie"], vue["console"]["code"]) == (
        "Sonic the Hedgehog",
        True,
        "x360",
    )
    assert vue["console"]["label"] == "Xbox 360"
    # Sans la mention « expérimental » depuis le 22 novembre 2026 (test_consoles.py).
    assert vue["console"]["experimental"] is False
    assert vue["sauvegarde"]["octets"] == 700
    assert vue["sauvegarde"]["copies"] == 2


async def test_sans_le_jeu_au_catalogue_la_sauvegarde_xbox_360_garde_son_titre(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """Le jumeau du nom: un jeu retiré de la bibliothèque garde son identifiant."""
    catalogue_sonic(settings, title_id=None)
    (xbox360(settings, "alice@example.com", "534507d6") / "xenia/content").mkdir(parents=True)

    (vue,) = (await client.get("/api/me/sauvegardes", headers=ALICE)).json()

    assert (vue["titre"], vue["relie"], vue["console"]["code"]) == ("534507D6", False, "x360")
    assert vue["cle"] is None


@pytest.mark.parametrize(
    "dossier",
    [
        # Le titre d'une autre console sous la racine Xbox 360, une écriture que
        # l'adaptateur ne produit pas (il met le titre en minuscules), et un
        # titre trop court.
        "0100bde00862a000",
        "534507D6",
        "534507d",
    ],
)
async def test_un_dossier_qui_n_a_pas_la_forme_d_un_titre_xbox_360_n_est_pas_liste(
    client: httpx.AsyncClient, settings: Settings, dossier: str
) -> None:
    (xbox360(settings, "alice@example.com", dossier) / "xenia/content").mkdir(parents=True)

    assert (await client.get("/api/me/sauvegardes", headers=ALICE)).json() == []


async def test_un_titre_xbox_360_sous_la_racine_switch_n_est_pas_liste(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """Le jumeau croisé: chaque racine n'accepte que la forme de sa console."""
    (switch(settings, "alice@example.com", "534507d6") / "data/bis/user").mkdir(parents=True)

    assert (await client.get("/api/me/sauvegardes", headers=ALICE)).json() == []


def test_le_reglage_xbox_360_de_la_fixture_est_jetable(settings: Settings, tmp_path: Path) -> None:
    assert settings.xbox360_config == tmp_path / "xbox360.json"


# ---- Les sauvegardes PlayStation (2 décembre 2026) ----


def playstation(settings: Settings, login: str, code: str, titre: str) -> Path:
    """L'emplacement personnel d'une console PlayStation, sous la racine de sa configuration.

    Comme `xbox360`: la configuration est écrite là où la fixture la place
    (`<code>.json`), sans lire le réglage, pour qu'un salon qui ne le connaît
    pas échoue ici.
    """
    racine = settings.personal_save_root.parent / f"etat-{code}"
    (settings.personal_save_root.parent / f"{code}.json").write_text(
        json.dumps({"state": str(racine)})
    )
    nom = dossier_personnel(login)
    assert nom is not None
    return racine / titre / nom


def catalogue_de(settings: Settings, *jeux: tuple[str, str, str, str | None]) -> None:
    """Le catalogue d'une salle: (nom, console, clé, titre) pour chaque jeu."""
    (settings.salles_dir / "1").mkdir(parents=True, exist_ok=True)
    (settings.salles_dir / "1" / NAME).write_text(
        json.dumps(
            {
                "version": 1,
                "scanned_ms": 1,
                "roms": [
                    {
                        "name": nom,
                        "maker": None,
                        "about": None,
                        "art": True,
                        "console": console,
                        "key": cle,
                        "title_id": titre,
                    }
                    for nom, console, cle, titre in jeux
                ],
            }
        )
    )


#: Pour chaque PlayStation: le dossier du titre (en minuscules, comme l'adaptateur
#: l'écrit), le nom au catalogue, la partie sous `PARTIE`, et ce qui n'en est pas.
PLAYSTATION = [
    (
        "ps2",
        "sles_549.45",
        "Dragon Ball Z Budokai Tenkaichi 3",
        "pcsx2/PCSX2/memcards/Mcd001.ps2",
        "pcsx2/PCSX2/cache/gamelist.cache",
    ),
    (
        "ps3",
        "bles01951",
        "NARUTO SHIPPUDEN: Ultimate Ninja STORM 3 Full Burst",
        # Le dossier de la partie porte le titre de la famille, pas celui du
        # disque: BLES01764 pour le disque BLES01951. Rien ne le filtre.
        "home/.config/rpcs3/dev_hdd0/home/00000001/savedata/BLES01764-NARUTO_STORM3-/DATA.BIN",
        # Les 4,7 Go que le jeu installe dans chaque emplacement.
        "home/.config/rpcs3/dev_hdd0/game/BLES01951/USRDIR/DATA.CPK",
    ),
    (
        "ps4",
        "cusa20499",
        "Cuphead",
        "xdg/shadPS4/home/1000/savedata/CUSA20499/sce_sdmemory/memory.dat",
        "xdg/shadPS4/shader/cache.bin",
    ),
]


@pytest.mark.parametrize(("code", "titre", "nom", "partie", "dehors"), PLAYSTATION)
async def test_une_sauvegarde_playstation_est_listee_et_porte_le_nom_de_son_jeu(
    client: httpx.AsyncClient,
    settings: Settings,
    code: str,
    titre: str,
    nom: str,
    partie: str,
    dehors: str,
) -> None:
    alice = "alice@example.com"
    catalogue_de(settings, (nom, code, f"{nom}.iso", titre))
    emplacement = playstation(settings, alice, code, titre)
    (emplacement / partie).parent.mkdir(parents=True)
    (emplacement / partie).write_bytes(b"x" * 700)
    (emplacement / dehors).parent.mkdir(parents=True, exist_ok=True)
    (emplacement / dehors).write_bytes(b"d" * 9000)
    (emplacement / "home/.cache/mesa_shader_cache").mkdir(parents=True)
    (emplacement / "home/.cache/mesa_shader_cache/index").write_bytes(b"c" * 9000)

    vues = (await client.get("/api/me/sauvegardes", headers=ALICE)).json()

    assert len(vues) == 1, vues
    (vue,) = vues
    assert (vue["titre"], vue["relie"], vue["console"]["code"]) == (nom, True, code)
    # Sans la mention « expérimental » depuis le 4 décembre 2026 (test_consoles.py).
    assert vue["console"]["experimental"] is False
    assert vue["sauvegarde"]["octets"] == 700


async def test_une_sauvegarde_switch_2_garde_la_mention_par_la_route(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """Le jumeau des PlayStation, par la même route: la Switch 2 garde la mention
    le 4 décembre 2026, quand les trois PlayStation la perdent. Sans lui, une
    route qui écrirait toujours faux passerait l'essai du dessus."""
    alice = "alice@example.com"
    emplacement = switch(settings, alice, "0100bde00862a000", famille="switch2")
    partie = emplacement / "home/.local/share/eden/nand/user/save/0000000000000001"
    partie.mkdir(parents=True)
    (partie / "save.dat").write_bytes(b"x" * 300)

    vues = (await client.get("/api/me/sauvegardes", headers=ALICE)).json()

    assert len(vues) == 1, vues
    (vue,) = vues
    assert vue["console"]["code"] == "switch2"
    assert vue["console"]["experimental"] is True
    assert vue["sauvegarde"]["octets"] == 300


@pytest.mark.parametrize(
    ("code", "titre", "montre"),
    [
        ("ps2", "sles_549.45", "SLES_549.45"),
        ("ps3", "bles01951", "BLES01951"),
        ("ps4", "cusa20499", "CUSA20499"),
    ],
)
async def test_sans_le_jeu_au_catalogue_la_sauvegarde_playstation_garde_son_titre(
    client: httpx.AsyncClient, settings: Settings, code: str, titre: str, montre: str
) -> None:
    catalogue_de(settings)
    (playstation(settings, "alice@example.com", code, titre) / "home").mkdir(parents=True)

    (vue,) = (await client.get("/api/me/sauvegardes", headers=ALICE)).json()

    assert (vue["titre"], vue["relie"], vue["console"]["code"]) == (montre, False, code)


@pytest.mark.parametrize(
    ("code", "dossier"),
    [
        # Les majuscules, que l'adaptateur n'écrit pas; un chiffre de moins; et
        # le titre d'une autre PlayStation sous la racine de celle-ci.
        ("ps3", "BLES01951"),
        ("ps3", "bles0195"),
        ("ps3", "sles_549.45"),
        ("ps2", "bles01951"),
        ("ps2", "sles_549.45;1"),
        ("ps4", "cusa20499-update"),
    ],
)
async def test_un_dossier_qui_n_a_pas_la_forme_d_un_titre_playstation_n_est_pas_liste(
    client: httpx.AsyncClient, settings: Settings, code: str, dossier: str
) -> None:
    (playstation(settings, "alice@example.com", code, dossier) / "home").mkdir(parents=True)

    assert (await client.get("/api/me/sauvegardes", headers=ALICE)).json() == []


async def test_une_ps3_et_une_ps4_au_meme_titre_gardent_chacune_leur_jeu(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """La PS3 et la PS4 partagent la forme de leur titre (D6): le catalogue relie
    une sauvegarde par sa console ET son titre, jamais par le titre seul."""
    alice = "alice@example.com"
    catalogue_de(
        settings,
        ("Jeu PS3", "ps3", "Jeu PS3.iso", "bles01951"),
        ("Jeu PS4", "ps4", "BLES01951", "bles01951"),
    )
    (playstation(settings, alice, "ps3", "bles01951") / "home").mkdir(parents=True)
    (playstation(settings, alice, "ps4", "bles01951") / "xdg").mkdir(parents=True)

    vues = (await client.get("/api/me/sauvegardes", headers=ALICE)).json()

    assert sorted((vue["titre"], vue["console"]["code"], vue["cle"]) for vue in vues) == [
        ("Jeu PS3", "ps3", "Jeu PS3.iso"),
        ("Jeu PS4", "ps4", "BLES01951"),
    ]


async def test_un_titre_inscrit_pour_la_ps4_ne_relie_pas_une_sauvegarde_ps3(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """Le jumeau: le même titre, au catalogue pour la PS4 seulement, laisse la
    sauvegarde PS3 sans jeu, sous son titre."""
    catalogue_de(settings, ("Cuphead", "ps4", "CUSA20499", "cusa20499"))
    (playstation(settings, "alice@example.com", "ps3", "cusa20499") / "home").mkdir(parents=True)

    (vue,) = (await client.get("/api/me/sauvegardes", headers=ALICE)).json()

    assert (vue["titre"], vue["relie"], vue["console"]["code"]) == ("CUSA20499", False, "ps3")


def test_les_reglages_playstation_de_la_fixture_sont_jetables(
    settings: Settings, tmp_path: Path
) -> None:
    assert (settings.ps2_config, settings.ps3_config, settings.ps4_config) == (
        tmp_path / "ps2.json",
        tmp_path / "ps3.json",
        tmp_path / "ps4.json",
    )


# ---- Le carnet commun (D12, 24 novembre 2026): avec qui, et qui regardait ----

CLARA = {"Tailscale-User-Login": "clara@example.com", "Tailscale-User-Name": "Clara"}
DORA = {"Tailscale-User-Login": "dora@example.com", "Tailscale-User-Name": "Dora"}


def presence(
    parties: Parties,
    login: str,
    ident: str,
    debut: datetime,
    secondes: float | None,
    *,
    regard: bool = False,
    place_tenue: int = 1,
    pseudo: str | None = None,
    salle: int = 1,
    jeu: dict | None = MARIO,
) -> None:
    """Une place ou un regard au journal, telle que la tablée l'écrit depuis D12."""
    quoi = "regard" if regard else "place"
    champs: dict = {"id": ident, "salle": salle, "jeu": jeu}
    if not regard:
        champs.update(place=place_tenue, lance=None, sauvegarde="inconnue")
    if pseudo is not None:
        champs["pseudo"] = pseudo
    parties.ecrire(login, f"{quoi}_debut", quand=debut, **champs)
    if secondes is not None:
        parties.ecrire(
            login,
            f"{quoi}_fin",
            quand=debut + timedelta(seconds=secondes),
            id=ident,
            salle=salle,
            secondes=secondes,
            raison="deconnectee",
        )


async def une_partie(client: httpx.AsyncClient, qui: dict[str, str]) -> dict:
    reponse = await client.get("/api/me/parties", headers=qui)
    assert reponse.status_code == 200, reponse.text
    (partie,) = reponse.json()["parties"]
    return partie


async def test_deux_joueurs_de_la_meme_soiree_se_voient_chacun_dans_son_carnet(
    client: httpx.AsyncClient, parties: Parties
) -> None:
    presence(parties, "alice@example.com", "a" * 16, SOIR, 3600, pseudo="Alice")
    presence(
        parties,
        "benoit@example.com",
        "b" * 16,
        SOIR + timedelta(minutes=10),
        600,
        place_tenue=3,
        pseudo="Benoît",
    )
    vue_alice = await une_partie(client, ALICE)
    vue_benoit = await une_partie(client, BENOIT)
    assert vue_alice["avec"] == [{"nom": "Benoît", "place": 3}]
    assert vue_benoit["avec"] == [{"nom": "Alice", "place": 1}]
    assert vue_alice["regardaient"] == vue_benoit["regardaient"] == []


async def test_le_carnet_commun_ne_nomme_que_la_meme_salle_le_meme_jeu_et_le_meme_moment(
    client: httpx.AsyncClient, parties: Parties
) -> None:
    """Les jumeaux: une autre salle, un autre jeu, après la fin, et avant le début."""
    presence(parties, "alice@example.com", "a" * 16, SOIR, 600, pseudo="Alice")
    presence(parties, "benoit@example.com", "b" * 16, SOIR, 600, salle=2, pseudo="Benoît")
    presence(parties, "clara@example.com", "c" * 16, SOIR, 600, jeu=TENNIS, pseudo="Clara")
    presence(
        parties, "dora@example.com", "d" * 16, SOIR + timedelta(seconds=600), 60, pseudo="Dora"
    )
    presence(parties, "eve@example.com", "e" * 16, SOIR - timedelta(seconds=60), 60, pseudo="Eve")
    assert (await une_partie(client, ALICE))["avec"] == []
    # Et chacun d'eux ne voit pas Alice non plus.
    assert (await une_partie(client, BENOIT))["avec"] == []
    assert (await une_partie(client, DORA))["avec"] == []


async def test_qui_regardait_est_dit_a_part_de_qui_jouait(
    client: httpx.AsyncClient, parties: Parties
) -> None:
    presence(parties, "alice@example.com", "a" * 16, SOIR, 600, pseudo="Alice")
    presence(
        parties,
        "clara@example.com",
        "c" * 16,
        SOIR + timedelta(seconds=30),
        120,
        regard=True,
        pseudo="Clara",
    )
    presence(
        parties,
        "dora@example.com",
        "d" * 16,
        SOIR + timedelta(seconds=10),
        60,
        regard=True,
        pseudo="Dora",
    )
    # Le jumeau: un regard après la fin de la partie.
    presence(
        parties,
        "eve@example.com",
        "e" * 16,
        SOIR + timedelta(seconds=700),
        60,
        regard=True,
        pseudo="Eve",
    )
    partie = await une_partie(client, ALICE)
    assert partie["avec"] == []
    assert partie["regardaient"] == ["Dora", "Clara"]
    # Qui regardait puis a pris une place compte comme joueur, une seule fois.
    presence(
        parties,
        "dora@example.com",
        "f" * 16,
        SOIR + timedelta(seconds=70),
        100,
        place_tenue=2,
        pseudo="Dora",
    )
    partie = await une_partie(client, ALICE)
    assert partie["avec"] == [{"nom": "Dora", "place": 2}]
    assert partie["regardaient"] == ["Clara"]


async def test_le_pseudo_actuel_l_emporte_et_sans_pseudo_personne_n_est_nomme(
    client: httpx.AsyncClient, parties: Parties
) -> None:
    presence(parties, "alice@example.com", "a" * 16, SOIR, 600, pseudo="Alice")
    presence(parties, "benoit@example.com", "b" * 16, SOIR, 600, place_tenue=2, pseudo="Ben")
    # Une ligne d'avant D12, sans pseudo, d'une personne qui n'en a jamais choisi.
    presence(parties, "clara@example.com", "c" * 16, SOIR, 600, place_tenue=3)
    assert (await une_partie(client, ALICE))["avec"] == [{"nom": "Ben", "place": 2}]
    renomme = await client.put(
        "/api/me",
        headers={**BENOIT, "Origin": "https://nel3ab.app", "Sec-Fetch-Site": "same-origin"},
        json={"name": "Benoît le grand"},
    )
    assert renomme.status_code == 200, renomme.text
    assert (await une_partie(client, ALICE))["avec"] == [{"nom": "Benoît le grand", "place": 2}]


async def test_une_place_sans_fin_ne_compte_que_si_elle_commence_pendant_la_mienne(
    client: httpx.AsyncClient, parties: Parties
) -> None:
    """Jamais prolongée: un salon redémarré au milieu ne fait pas inventer un compagnon."""
    presence(parties, "alice@example.com", "a" * 16, SOIR, 600, pseudo="Alice")
    presence(
        parties, "benoit@example.com", "b" * 16, SOIR + timedelta(seconds=300), None, pseudo="Ben"
    )
    presence(
        parties, "clara@example.com", "c" * 16, SOIR - timedelta(seconds=1), None, pseudo="Clara"
    )
    assert (await une_partie(client, ALICE))["avec"] == [{"nom": "Ben", "place": 1}]


async def test_le_carnet_commun_ne_rend_ni_adresse_ni_empreinte(
    client: httpx.AsyncClient, parties: Parties
) -> None:
    presence(parties, "alice@example.com", "a" * 16, SOIR, 600, pseudo="Alice")
    presence(parties, "benoit@example.com", "b" * 16, SOIR, 600, place_tenue=2, pseudo="Ben")
    presence(parties, "clara@example.com", "c" * 16, SOIR, 60, regard=True, pseudo="Clara")
    texte = (await client.get("/api/me/parties", headers=ALICE)).text
    assert "Ben" in texte and "Clara" in texte
    for login in ("benoit@example.com", "clara@example.com"):
        assert login not in texte
        assert empreinte(login) not in texte
    # Les autres lectures n'ouvrent pas les fichiers des autres.
    for route in ("/api/me/profil", "/api/me/jeux"):
        assert "Ben" not in (await client.get(route, headers=ALICE)).text


async def test_une_longue_presence_reste_trouvee_derriere_une_courte_finie_avant(
    client: httpx.AsyncClient, parties: Parties
) -> None:
    """Deux onglets de Benoît: l'un regarde toute la soirée, l'autre tient une
    place dix secondes avant la partie d'Alice. Le regard la touche encore."""
    presence(parties, "alice@example.com", "a" * 16, SOIR, 600, pseudo="Alice")
    presence(
        parties,
        "benoit@example.com",
        "b" * 16,
        SOIR - timedelta(seconds=60),
        3600,
        regard=True,
        pseudo="Ben",
    )
    presence(
        parties, "benoit@example.com", "c" * 16, SOIR - timedelta(seconds=30), 10, pseudo="Ben"
    )
    assert (await une_partie(client, ALICE))["regardaient"] == ["Ben"]


# ---- La page du carnet dit avec qui (D12) ----

RACINE = Path(__file__).resolve().parents[3]
NODE = shutil.which("node")
#: Sautés sans Node ou jsdom, et refusés dans la CI (`tests/page_requise.py`).
AVEC_JSDOM = avec_la_page(jsdom=True)


def partie_lue(id_: str, avec: list[dict], regardaient: list[str]) -> dict:
    return {
        "id": id_,
        "salle": 1,
        "titre": "Mario Kart Double Dash",
        "console": {"code": "gc", "label": "GameCube"},
        "debut": "2026-11-14T20:00:00+00:00",
        "fin": "2026-11-14T20:10:00+00:00",
        "secondes": 600,
        "complete": True,
        "en_cours": False,
        "sauvegarde": "mienne",
        "lance_par": None,
        "avec": avec,
        "regardaient": regardaient,
    }


@AVEC_JSDOM
async def test_la_page_du_carnet_dit_avec_qui_et_qui_regardait(
    client: httpx.AsyncClient,
) -> None:
    page = (await client.get("/profil")).text
    reponses = {
        "/api/me/profil": {
            "pseudo": "Alice",
            "depuis": None,
            "jeux": 1,
            "parties": 3,
            "secondes": 1800,
            "inconnues": 0,
            "sauvegardes": 0,
            "dernier": None,
        },
        "/api/me/jeux": [],
        "/api/me/sauvegardes": [],
        "/api/me/parties": {
            "parties": [
                partie_lue(
                    "a" * 16, [{"nom": "Ben", "place": 2}, {"nom": "Clara", "place": 3}], ["Dora"]
                ),
                partie_lue("b" * 16, [], ["Dora", "Eve"]),
                # Le jumeau: seule, personne à nommer.
                partie_lue("c" * 16, [], []),
            ],
            "suivant": None,
        },
    }
    assert NODE is not None
    with anyio.fail_after(60):
        sortie = await anyio.run_process(
            [NODE, str(Path(__file__).parents[1] / "profil_module.mjs")],
            input=json.dumps({"page": page, "reponses": reponses}).encode(),
            check=False,
        )
    assert sortie.returncode == 0, sortie.stderr.decode()
    une, deux, seule = json.loads(sortie.stdout)
    assert une["avec"] == "Tu as joué avec Ben (2P) et Clara (3P). Dora a regardé."
    assert deux["avec"] == "Dora et Eve ont regardé."
    assert seule["avec"] is None
    assert "joué avec" not in seule["texte"]


async def _carnet(client: httpx.AsyncClient, reponses: dict, **entree: object) -> dict:
    """La vraie page du carnet, ouverte dans jsdom, vue entière."""
    page = (await client.get("/profil")).text
    assert NODE is not None
    with anyio.fail_after(60):
        sortie = await anyio.run_process(
            [NODE, str(Path(__file__).parents[1] / "profil_module.mjs")],
            input=json.dumps(
                {"page": page, "reponses": reponses, "complet": True, **entree}
            ).encode(),
            check=False,
        )
    assert sortie.returncode == 0, sortie.stderr.decode()
    return json.loads(sortie.stdout)


def _profil(parties: int) -> dict:
    return {
        "pseudo": "Bilel",
        "depuis": "2026-08-14T18:00:00+00:00",
        "jeux": 4,
        "parties": parties,
        "secondes": 61320,
        "inconnues": 0,
        "sauvegardes": 1,
        "dernier": None,
    }


def _partie(id_: str, debut: str, **champs: object) -> dict:
    return {**partie_lue(id_, [], []), "debut": debut, **champs}


#: Cinq parties sur deux soirées. Celle de 1 h 30 (heure de Paris) le dimanche
#: 22 appartient à la soirée du samedi 21: on ne se couche pas à minuit.
CINQ = [
    _partie("e" * 16, "2026-11-22T00:30:00+00:00", secondes=4360),
    _partie("d" * 16, "2026-11-21T20:00:00+00:00", complete=False),
    _partie("c" * 16, "2026-11-21T19:00:00+00:00", sauvegarde="du_lanceur", lance_par="Sami"),
    _partie("b" * 16, "2026-11-14T20:30:00+00:00", sauvegarde="commune"),
    _partie("a" * 16, "2026-11-14T20:00:00+00:00", en_cours=True, complete=False),
]


@AVEC_JSDOM
async def test_le_carnet_range_ses_parties_par_soiree_au_tableau_des_scores(
    client: httpx.AsyncClient,
) -> None:
    """Le tableau DERNIÈRES PARTIES: une tête par soirée, une ligne par partie.

    La durée s'écrit en chiffres d'afficheur, une fin inconnue ne s'invente
    pas, et la sauvegarde est nommée.
    """
    vue = await _carnet(
        client,
        {
            "/api/me/profil": _profil(23),
            "/api/me/sauvegardes": [],
            "/api/me/parties": {"parties": CINQ, "suivant": None},
        },
    )

    assert vue["groupes"] == [
        {"soiree": "Samedi 21 novembre", "lignes": 3},
        {"soiree": "Samedi 14 novembre", "lignes": 2},
    ]
    assert [ligne["duree"] for ligne in vue["lignes"]] == [
        "01:12:40",
        "--:--:--",
        "00:10:00",
        "00:10:00",
        "en cours",
    ]
    assert vue["lignes"][2]["sauvegarde"] == "la sauvegarde de Sami"
    assert vue["lignes"][2]["lancePar"] == "Sami"
    assert vue["lignes"][0]["lancePar"] == "toi"
    assert vue["lignes"][3]["sauvegarde"] == "tout débloqué"
    assert (
        vue["phrase"] == "Bilel, 23 parties sur 4 jeux depuis le 14 août : 17 h 02 de jeu en tout."
    )
    assert vue["voirSalles"] is False

    # Le jumeau: un carnet vide n'a qu'un bouton plein, « Voir les salles ».
    vide = await _carnet(
        client,
        {
            "/api/me/profil": _profil(0),
            "/api/me/sauvegardes": [],
            "/api/me/parties": {"parties": [], "suivant": None},
        },
    )
    assert vide["voirSalles"] is True
    assert vide["groupes"] == []


@AVEC_JSDOM
async def test_le_carnet_nomme_les_sauvegardes_comme_le_lexique(client: httpx.AsyncClient) -> None:
    """« ma sauvegarde », comme le panneau de lancement de la salle, et « la
    sauvegarde d'Ami », élidée comme la salle élide (`de`, `elisions.json`).

    Le carnet écrivait « ta sauvegarde » et « la sauvegarde de Ami » avant que
    ses mots passent par `mots.ts` (24 novembre 2026). Le jumeau sans élision,
    « la sauvegarde de Sami », est dans l'essai du tableau.
    """
    parties = [
        _partie("b" * 16, "2026-11-21T20:00:00+00:00", sauvegarde="du_lanceur", lance_par="Ami"),
        _partie("a" * 16, "2026-11-21T19:00:00+00:00"),
    ]
    vue = await _carnet(
        client,
        {
            "/api/me/profil": _profil(2),
            "/api/me/sauvegardes": [],
            "/api/me/parties": {"parties": parties, "suivant": None},
        },
    )
    assert parties[1]["sauvegarde"] == "mienne", "précondition: la seconde est la sienne"
    assert [ligne["sauvegarde"] for ligne in vue["lignes"]] == [
        "la sauvegarde d'Ami",
        "ma sauvegarde",
    ]


@AVEC_JSDOM
async def test_sans_identite_le_carnet_le_dit_et_mene_aux_salles(
    client: httpx.AsyncClient,
) -> None:
    vue = await _carnet(
        client,
        {"/api/me/profil": 401, "/api/me/sauvegardes": 401, "/api/me/parties": 401},
    )
    assert vue["phrase"] == "nel3ab ne sait pas qui tu es sur cet appareil."
    assert vue["voirSalles"] is True


@AVEC_JSDOM
async def test_ain_range_la_soiree_que_cet_appareil_n_avait_pas_vue(
    client: httpx.AsyncClient,
) -> None:
    """La scène « range », une fois, et la ligne nouvelle s'allume.

    Le jumeau: la même partie déjà vue ne rejoue rien; un appareil qui ouvre le
    carnet pour la première fois retient la partie sans scène.
    """
    reponses = {
        "/api/me/profil": _profil(23),
        "/api/me/sauvegardes": [],
        "/api/me/parties": {"parties": CINQ, "suivant": None},
    }
    neuve = await _carnet(client, reponses, stockage={"nel3ab:carnet-vu": "a" * 16})
    assert neuve["scenes"] == ["range"]
    assert neuve["vu"] == "e" * 16
    assert [ligne["nouvelle"] for ligne in neuve["lignes"]] == [True] + [False] * 4

    vue = await _carnet(client, reponses, stockage={"nel3ab:carnet-vu": "e" * 16})
    assert vue["scenes"] == []
    assert not any(ligne["nouvelle"] for ligne in vue["lignes"])

    premiere = await _carnet(client, reponses)
    assert premiere["scenes"] == []
    assert premiere["vu"] == "e" * 16


@AVEC_JSDOM
async def test_changer_ton_nom_se_fait_dans_le_carnet(client: httpx.AsyncClient) -> None:
    """« Changer ton nom » ouvre une boîte sur la page même (PUT /api/me)."""
    reponses = {
        "/api/me/profil": _profil(23),
        "/api/me/sauvegardes": [],
        "/api/me/parties": {"parties": [], "suivant": None},
        "/api/me": {"login": "bilel@exemple", "name": "Bilel", "display": "Bilel"},
    }
    vue = await _carnet(client, reponses, nom="  Zoé ")
    assert vue["puts"] == [{"name": "Zoé"}]
    assert vue["etiquette"] == "Zoé"
    assert vue["boiteOuverte"] is False

    # Le jumeau: un nom vide n'est pas envoyé, et la boîte reste ouverte.
    vide = await _carnet(client, reponses, nom="   ")
    assert vide["puts"] == []
    assert vide["etiquette"] == "Bilel"
    assert vide["boiteOuverte"] is True


# ---- Toutes les clés d'une sauvegarde (ADR D83, 7 décembre 2026) ----


async def test_une_sauvegarde_porte_toutes_les_cles_qui_y_menent(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """La fiche d'un jeu cherche « ma sauvegarde » par la clé du jeu.

    Deux fichiers peuvent mener le worker au même dossier: le même titre Switch
    en deux formats, ou deux noms de fichier qui se nettoient pareil pour
    Dolphin. `cle` n'en garde qu'une, la dernière lue: la fiche de l'autre
    aurait dit « pas encore de sauvegarde », et « nouvelle partie » aurait
    rangé la vraie dans l'historique.
    """
    alice = "alice@example.com"
    catalogue_de(
        settings,
        ("Mario Tennis Aces", "switch", "Tennis.nsp", "0100bde00862a000"),
        ("Mario Tennis Aces", "switch", "Tennis.xci", "0100bde00862a000"),
        # Le jumeau: un autre jeu Switch n'entre pas dans la liste.
        ("Smash", "switch", "Smash.xci", "01006a800016e000"),
        ("Melee", "gc", "Melee.iso", None),
        ("Melee", "gc", "melee.iso", None),
        ("Mario Kart", "gc", "Mario Kart.iso", None),
    )
    (switch(settings, alice, "0100bde00862a000") / "data/bis/user").mkdir(parents=True)
    sauvegarde(settings, alice, "melee-iso")

    vues = {
        vue["console"]["code"]: vue
        for vue in (await client.get("/api/me/sauvegardes", headers=ALICE)).json()
    }

    assert vues["switch"]["cles"] == ["Tennis.nsp", "Tennis.xci"]
    assert vues["switch"]["cle"] == "Tennis.xci", "`cle` garde la dernière, comme avant"
    assert vues["gc"]["cles"] == ["Melee.iso", "melee.iso"]
    assert vues["gc"]["cle"] == "melee.iso"


async def test_une_sauvegarde_non_reliee_n_a_aucune_cle(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """Le jumeau: sans le jeu au catalogue, ni `cle` ni `cles`. La fiche ne la
    relie donc à aucun jeu de la salle, ce qui est vrai: le worker ne la
    reprendrait pour aucun d'eux."""
    catalogue_de(settings, ("Smash", "switch", "Smash.xci", "01006a800016e000"))
    (switch(settings, "alice@example.com", "0100bde00862a000") / "data/bis/user").mkdir(
        parents=True
    )

    (vue,) = (await client.get("/api/me/sauvegardes", headers=ALICE)).json()

    assert (vue["relie"], vue["cle"], vue["cles"]) == (False, None, [])


#: La réponse du vrai salon que la page lit dans ses essais
#: (`front/src/lib/saves.test.ts`): la fiche d'un jeu relie « ma sauvegarde »
#: par la clé, et ce fichier prouve que la forme qu'elle lit est celle que le
#: salon écrit. Réécrit par `N3_EMPLACEMENTS_ECRIRE=1`, jamais à la main, puis
#: mis en forme par `just fix` (oxfmt): la comparaison porte sur le JSON lu.
EMPLACEMENTS_PAGE = Path(__file__).parents[3] / "front/src/test/emplacements-salon.json"


async def test_la_page_lit_la_reponse_du_vrai_salon(
    client: httpx.AsyncClient, settings: Settings, parties: Parties
) -> None:
    alice = "alice@example.com"
    catalogue_de(
        settings,
        ("Mario Tennis Aces", "switch", "Tennis.nsp", "0100bde00862a000"),
        ("Mario Tennis Aces", "switch", "Tennis.xci", "0100bde00862a000"),
        # Un autre jeu, sans sauvegarde: le jumeau que la page doit voir vide.
        ("Super Smash Bros. Ultimate", "switch", "Smash.xci", "01006a800016e000"),
        ("Super Smash Bros. Melee", "gc", "Melee.iso", None),
        # Aujourd'hui un disque PS2; le journal d'Alice l'a vu GameCube.
        ("Game", "ps2", "Game.iso", "slus_200.01"),
        # Deux fichiers qui se nettoient pareil, l'un GameCube, l'autre Wii:
        # un seul dossier Dolphin, dit Wii (le dernier lu).
        ("Mario Party 4", "gc", "Mario Party.iso", None),
        ("Mario Party 4", "wii", "mario party.iso", None),
    )
    # Le lancement GameCube d'un « Game.iso » d'avant, et sa sauvegarde
    # Dolphin, écrite le 5 décembre 2026 à 20 h (UTC). La page ne doit pas la
    # proposer au disque PS2 du même nom (relecture du 7 décembre 2026).
    place(
        parties,
        alice,
        "c" * 16,
        SOIR,
        60,
        jeu={"cle": "Game.iso", "console": "gc", "titre": "Game"},
    )
    ancienne = sauvegarde(settings, alice, "game-iso")
    os.utime(ancienne / "01-GM4E-MarioKart.gci", (1_796_500_800, 1_796_500_800))
    party = sauvegarde(settings, alice, "mario-party-iso")
    os.utime(party / "01-GM4E-MarioKart.gci", (1_796_414_400, 1_796_414_400))
    # Tennis: une partie écrite le 6 décembre 2026 à 20 h (UTC).
    partie = switch(settings, alice, "0100bde00862a000") / "data/bis/user/save/1/0"
    partie.mkdir(parents=True)
    (partie / "save.dat").write_bytes(b"x" * 10)
    os.utime(partie / "save.dat", (1_796_587_200, 1_796_587_200))
    # Melee: le dossier existe, le jeu n'y a rien écrit (« ma sauvegarde »
    # choisie une fois sans partie, avant le 7 décembre 2026).
    nom = dossier_personnel(alice)
    assert nom is not None
    (settings.personal_save_root / "melee-iso" / nom).mkdir(parents=True)
    # Une sauvegarde d'un jeu retiré de la bibliothèque: reliée à rien.
    retire = switch(settings, alice, "0100abcdef012000") / "data/bis/user"
    retire.mkdir(parents=True)
    (retire / "vieux.dat").write_bytes(b"y")
    os.utime(retire / "vieux.dat", (1_763_000_000, 1_763_000_000))
    # Les sauvegardes numérotées (contrats.md §3.11, 8 décembre 2026). Tennis:
    # un n°3, écrit le 7 décembre 2026 à 20 h (UTC) et nommé « Run 100 % » par
    # la vraie route, et une archive du n°2, rangée. Melee: un n°2 sans nom,
    # écrit le 3 décembre 2026 à 20 h.
    tennis = switch(settings, alice, "0100bde00862a000").parent
    troisieme = tennis / str(dossier_personnel(alice, 3)) / "data/bis/user/save/1/0"
    troisieme.mkdir(parents=True)
    (troisieme / "save.dat").write_bytes(b"z" * 30)
    os.utime(troisieme / "save.dat", (1_796_673_600, 1_796_673_600))
    (tennis / "history" / f"{dossier_personnel(alice, 2)}-1796600000000000000").mkdir(parents=True)
    melee = settings.personal_save_root / "melee-iso" / str(dossier_personnel(alice, 2))
    melee.mkdir()
    (melee / "01-GALE-Melee.gci").write_bytes(b"m" * 20)
    os.utime(melee / "01-GALE-Melee.gci", (1_796_328_000, 1_796_328_000))
    # Le secret des identifiants, fixé: le fichier de la page garde les mêmes
    # `id` d'une écriture à l'autre. Posé avant la première lecture, qui le charge.
    (settings.state_file.parent / "reperes.secret").write_text("5a" * 32, encoding="ascii")
    nommer = [
        vue
        for vue in (await client.get("/api/me/sauvegardes?numeros=1", headers=ALICE)).json()
        if vue["console"]["code"] == "switch" and vue["numero"] == 3
    ]
    assert (await renommer(client, nommer[0]["id"], "Run 100 %")).status_code == 200

    vues = (await client.get("/api/me/sauvegardes?numeros=1", headers=ALICE)).json()

    assert [
        (vue["console"]["code"], vue["cle"], vue["cles"], vue["numero"], vue["nom"]) for vue in vues
    ] == [
        ("switch", "Tennis.xci", ["Tennis.nsp", "Tennis.xci"], 3, "Run 100 %"),
        ("switch", "Tennis.xci", ["Tennis.nsp", "Tennis.xci"], 1, None),
        ("gc", "Game.iso", ["Game.iso"], 1, None),
        ("wii", "mario party.iso", ["Mario Party.iso", "mario party.iso"], 1, None),
        ("gc", "Melee.iso", ["Melee.iso"], 2, None),
        ("switch", None, [], 1, None),
        ("gc", "Melee.iso", ["Melee.iso"], 1, None),
    ]
    assert [vue["nom_par_defaut"] for vue in vues[:2]] == ["Sauvegarde 3", "Sauvegarde 1"]
    # Sans `numeros`: les seules n°1, ce qu'une page d'avant sait lire.
    d_avant = (await client.get("/api/me/sauvegardes", headers=ALICE)).json()
    assert d_avant == [vue for vue in vues if vue["numero"] == 1]
    if os.environ.get("N3_EMPLACEMENTS_ECRIRE") == "1":
        EMPLACEMENTS_PAGE.write_text(
            json.dumps(vues, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    assert json.loads(EMPLACEMENTS_PAGE.read_text(encoding="utf-8")) == vues, (
        "la page lit une réponse que le salon n'écrit plus: "
        "N3_EMPLACEMENTS_ECRIRE=1 uv run pytest -k vrai_salon"
    )


# ---- La liste stricte de la fiche d'un jeu (ADR D83, relecture du 7 décembre 2026) ----


def _config_switch_illisible(settings: Settings, racine: Path, comment: str) -> None:
    """La configuration Switch du SALON, telle qu'il ne la lit pas, alors que le
    worker lit la sienne et a écrit la partie sous `racine`."""
    if comment == "absente":
        return
    if comment == "pas du JSON":
        settings.switch_config.write_text("{state: ")
    elif comment == "state relatif":
        settings.switch_config.write_text(json.dumps({"state": "etat-switch"}))
    elif comment == "un fichier à la place de la racine":
        # La configuration du salon nomme un autre chemin que celle du worker,
        # et un fichier s'y trouve: la racine ne s'ouvre pas.
        ailleurs = racine.parent / "etat-switch-du-salon"
        ailleurs.write_text("pas un dossier")
        settings.switch_config.write_text(json.dumps({"state": str(ailleurs)}))
    else:
        raise AssertionError(comment)


@pytest.mark.parametrize(
    "comment", ["absente", "pas du JSON", "state relatif", "un fichier à la place de la racine"]
)
async def test_la_liste_stricte_refuse_une_console_que_le_salon_ne_lit_pas(
    client: httpx.AsyncClient, settings: Settings, comment: str
) -> None:
    """Le défaut de la relecture: une partie Switch sur le disque, et un salon
    qui ne lit pas la racine Switch. `trouver` la saute en silence: la liste
    répond sans elle, la fiche lisait « pas encore de sauvegarde de ce jeu »
    et poussait vers « nouvelle partie », qui range la vraie dans l'historique.
    Demandée stricte, la liste refuse et nomme la console; la fiche dit alors
    que tes sauvegardes ne se lisent pas, sans griser ni conseiller."""
    catalogue_de(settings, ("Mario Tennis Aces", "switch", "Tennis.xci", "0100bde00862a000"))
    partie = switch(settings, "alice@example.com", "0100bde00862a000") / "data/bis/user"
    partie.mkdir(parents=True)
    racine = settings.personal_save_root.parent / "etat-switch"
    settings.switch_config.unlink()
    _config_switch_illisible(settings, racine, comment)

    stricte = await client.get("/api/me/sauvegardes", params={"strict": 1}, headers=ALICE)

    assert stricte.status_code == 503, stricte.text
    assert stricte.json()["detail"] == (
        "le salon ne lit pas le dossier des sauvegardes de: Switch. La liste dirait "
        "« aucune sauvegarde » de jeux qui en ont une"
    )
    # Le carnet ne change pas: sans `strict`, il montre ce qu'il trouve.
    carnet = await client.get("/api/me/sauvegardes", headers=ALICE)
    assert (carnet.status_code, carnet.json()) == (200, [])


async def test_la_liste_stricte_repond_quand_le_salon_lit_la_racine(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """Le jumeau: la même partie, la racine lue. La liste stricte la donne,
    reliée au jeu: la fiche propose « ma sauvegarde »."""
    catalogue_de(settings, ("Mario Tennis Aces", "switch", "Tennis.xci", "0100bde00862a000"))
    (switch(settings, "alice@example.com", "0100bde00862a000") / "data/bis/user").mkdir(
        parents=True
    )

    stricte = await client.get("/api/me/sauvegardes", params={"strict": 1}, headers=ALICE)

    assert stricte.status_code == 200, stricte.text
    assert [(vue["console"]["code"], vue["cles"]) for vue in stricte.json()] == [
        ("switch", ["Tennis.xci"])
    ]


async def test_la_liste_stricte_ne_juge_que_les_consoles_de_la_bibliotheque(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """Le jumeau du périmètre: aucune configuration d'adaptateur n'existe ici,
    mais la bibliothèque n'a qu'un jeu GameCube. Aucune fiche ne lira une
    console qu'elle n'a pas: la liste stricte répond, et une racine Dolphin
    encore absente (personne n'a joué) est une racine sans sauvegarde."""
    catalogue_de(settings, ("Melee", "gc", "Melee.iso", None))
    assert not settings.personal_save_root.exists()

    stricte = await client.get("/api/me/sauvegardes", params={"strict": 1}, headers=ALICE)

    assert (stricte.status_code, stricte.json()) == (200, [])


async def test_la_liste_stricte_refuse_une_racine_dolphin_qui_ne_s_ouvre_pas(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """Un fichier à la place de la racine Dolphin: `trouver` n'y lit rien, sans
    le dire. Les deux consoles qu'elle sert, si la bibliothèque les a, sont
    nommées."""
    catalogue_de(
        settings, ("Melee", "gc", "Melee.iso", None), ("Mario Kart", "wii", "MKW.iso", None)
    )
    settings.personal_save_root.parent.mkdir(parents=True, exist_ok=True)
    settings.personal_save_root.write_text("pas un dossier")

    stricte = await client.get("/api/me/sauvegardes", params={"strict": 1}, headers=ALICE)

    assert stricte.status_code == 503, stricte.text
    assert "de: GameCube, Wii." in stricte.json()["detail"]


async def test_la_liste_stricte_refuse_sans_bibliotheque(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """Sans catalogue lisible, le salon ne relie une sauvegarde à son jeu que
    par le journal: une partie d'un jeu qu'il n'y trouve pas serait « pas
    reliée », et la fiche de ce jeu dirait « aucune sauvegarde ». La liste
    stricte le refuse; le jumeau, avec le catalogue, est l'essai d'au-dessus."""
    sauvegarde(settings, "alice@example.com", "melee-iso")

    stricte = await client.get("/api/me/sauvegardes", params={"strict": 1}, headers=ALICE)

    assert stricte.status_code == 503, stricte.text
    assert stricte.json()["detail"] == (
        "le salon ne lit aucune bibliothèque des salles: il ne peut relier aucune sauvegarde "
        "à son jeu"
    )
    carnet = await client.get("/api/me/sauvegardes", headers=ALICE)
    assert [vue["relie"] for vue in carnet.json()] == [False]


# ---- La seconde relecture du 7 décembre 2026 ----

#: Le détail du 503 quand le salon ne lit pas la racine Switch.
SWITCH_ILLISIBLE = (
    "le salon ne lit pas le dossier des sauvegardes de: Switch. La liste dirait "
    "« aucune sauvegarde » de jeux qui en ont une"
)


def _resume(reponse: httpx.Response) -> tuple[int, object]:
    """Le code, puis le détail d'un refus ou la liste réduite à (console, clés)."""
    corps = reponse.json()
    if reponse.status_code != 200:
        return reponse.status_code, corps["detail"]
    return 200, [(vue["console"]["code"], vue["cles"]) for vue in corps]


@pytest.mark.parametrize(
    ("mode", "stricte", "carnet"),
    [
        pytest.param(0o000, (503, SWITCH_ILLISIBLE), (200, []), id="sans-droits"),
        pytest.param(
            0o755,
            (200, [("switch", ["Tennis.xci"])]),
            (200, [("switch", ["Tennis.xci"])]),
            id="lisible",
        ),
    ],
)
async def test_la_liste_stricte_refuse_une_racine_que_le_salon_n_a_pas_le_droit_d_ouvrir(
    client: httpx.AsyncClient,
    settings: Settings,
    mode: int,
    stricte: tuple[int, object],
    carnet: tuple[int, object],
) -> None:
    """La garde « droits » de `_ouvrable`: la configuration du salon nomme la
    bonne racine Switch, mais le salon n'a pas le droit de la lister (mode
    000). `trouver` la sauterait sans le dire, comme une racine absente de la
    configuration: la liste stricte refuse et nomme la console, le carnet
    montre ce qu'il trouve (rien). Le jumeau: la même racine, lisible, la
    partie listée par les deux (seconde relecture du 7 décembre 2026)."""
    catalogue_de(settings, ("Mario Tennis Aces", "switch", "Tennis.xci", "0100bde00862a000"))
    partie = switch(settings, "alice@example.com", "0100bde00862a000") / "data/bis/user"
    partie.mkdir(parents=True)
    racine = settings.personal_save_root.parent / "etat-switch"
    origine = stat.S_IMODE(racine.stat().st_mode)
    racine.chmod(mode)
    try:
        # La précondition, sans branche: sous root, le mode ne refuserait
        # rien, et le cas « sans droits » ne prouverait rien.
        try:
            os.listdir(racine)
            refusee = False
        except PermissionError:
            refusee = True
        assert refusee is (mode == 0o000), "le mode de la racine ne fait pas ce que l'essai dit"
        lue_stricte = await client.get("/api/me/sauvegardes", params={"strict": 1}, headers=ALICE)
        lue = await client.get("/api/me/sauvegardes", headers=ALICE)
    finally:
        racine.chmod(origine)

    assert _resume(lue_stricte) == stricte, lue_stricte.text
    assert _resume(lue) == carnet, lue.text


async def test_le_refus_de_la_liste_stricte_est_ecrit_au_journal_du_salon(
    client: httpx.AsyncClient, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """La page ne montre pas le détail du 503: elle dit seulement que tes
    sauvegardes ne se lisent pas. Le journal du salon garde la console en
    cause, et rien de la personne qui a demandé. Le jumeau: la racine lue,
    la liste répond et le journal ne dit rien (seconde relecture du
    7 décembre 2026)."""
    alice = "alice@example.com"
    catalogue_de(settings, ("Mario Tennis Aces", "switch", "Tennis.xci", "0100bde00862a000"))
    partie = switch(settings, alice, "0100bde00862a000") / "data/bis/user"
    partie.mkdir(parents=True)
    configuration = settings.switch_config.read_text()
    settings.switch_config.unlink()

    def du_salon() -> list[logging.LogRecord]:
        return [une for une in caplog.records if une.name == "nel3ab_control.api.routes.profil"]

    with caplog.at_level(logging.WARNING, logger="nel3ab_control"):
        refusee = await client.get("/api/me/sauvegardes", params={"strict": 1}, headers=ALICE)
    assert refusee.status_code == 503, refusee.text
    assert [(une.levelno, une.getMessage()) for une in du_salon()] == [
        (logging.WARNING, f"liste stricte des sauvegardes refusée (503): {SWITCH_ILLISIBLE}")
    ]
    nom = dossier_personnel(alice)
    assert nom is not None
    ecrit = du_salon()[0].getMessage()
    for personnel in ("alice", "Alice", "@", nom, "joueur-", empreinte(alice)):
        assert personnel not in ecrit, personnel
    assert str(settings.personal_save_root.parent) not in ecrit

    caplog.clear()
    settings.switch_config.write_text(configuration)
    with caplog.at_level(logging.WARNING, logger="nel3ab_control"):
        lue = await client.get("/api/me/sauvegardes", params={"strict": 1}, headers=ALICE)
    assert lue.status_code == 200, lue.text
    assert du_salon() == []


# ---- Les sauvegardes numérotées et leurs noms (contrats.md §3.1, §3.2, §3.9) ----


def numerotee(settings: Settings, login: str, jeu: str, numero: int, quand: int | None) -> Path:
    """Une sauvegarde Dolphin n°`numero`, écrite à `quand` (secondes), ou vide."""
    nom = dossier_personnel(login, numero)
    assert nom is not None
    dossier = settings.personal_save_root / jeu / nom
    dossier.mkdir(parents=True)
    if quand is not None:
        (dossier / "partie.gci").write_bytes(b"x" * numero)
        os.utime(dossier / "partie.gci", (quand, quand))
    return dossier


async def liste(client: httpx.AsyncClient, qui: dict[str, str] = ALICE, **params: str) -> list:
    reponse = await client.get("/api/me/sauvegardes", params=params, headers=qui)
    assert reponse.status_code == 200, reponse.text
    return reponse.json()


async def test_la_liste_numerotee_range_par_date_puis_numero_et_celle_d_avant_rend_le_un(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """La dernière écrite d'abord, une vide en dernier, puis le plus grand
    numéro d'abord. Sans `numeros`, les seules n°1: une page d'avant reprend par
    le code 2, donc le n°1, et ne doit pas voir la date d'un autre."""
    catalogue_de(settings, ("Melee", "gc", "Melee.iso", None))
    numerotee(settings, ALICE["Tailscale-User-Login"], "melee-iso", 1, 1_796_000_000)
    numerotee(settings, ALICE["Tailscale-User-Login"], "melee-iso", 3, 1_796_500_000)
    numerotee(settings, ALICE["Tailscale-User-Login"], "melee-iso", 2, 1_796_500_000)
    numerotee(settings, ALICE["Tailscale-User-Login"], "melee-iso", 4, None)
    numerotee(settings, ALICE["Tailscale-User-Login"], "melee-iso", 5, None)

    vues = await liste(client, numeros="1")

    assert [vue["numero"] for vue in vues] == [3, 2, 1, 5, 4]
    assert [vue["nom_par_defaut"] for vue in vues] == [f"Sauvegarde {n}" for n in (3, 2, 1, 5, 4)]
    assert all(vue["nom"] is None for vue in vues)
    assert all(vue["cles"] == ["Melee.iso"] for vue in vues), "le même jeu pour chaque numéro"
    assert len({vue["id"] for vue in vues}) == 5
    assert all(re.fullmatch(r"[0-9a-f]{16}", vue["id"]) for vue in vues)

    avant = await liste(client)
    assert [vue["numero"] for vue in avant] == [1]
    assert (await liste(client, strict="1")) == avant
    assert [vue["numero"] for vue in await liste(client, strict="1", numeros="1")] == [
        3,
        2,
        1,
        5,
        4,
    ]


async def test_l_identifiant_est_stable_et_propre_a_chaque_personne(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """Deux lectures, le même `id`. Deux personnes au même jeu et au même
    numéro, deux `id`. Aucun ne contient de nom de dossier."""
    catalogue_de(settings, ("Melee", "gc", "Melee.iso", None))
    for qui in (ALICE, BENOIT):
        numerotee(settings, qui["Tailscale-User-Login"], "melee-iso", 2, 1_796_000_000)
    alice = await liste(client, ALICE, numeros="1")
    assert alice == await liste(client, ALICE, numeros="1")
    benoit = await liste(client, BENOIT, numeros="1")
    assert alice[0]["id"] != benoit[0]["id"]
    tout = json.dumps(alice + benoit)
    assert "joueur-" not in tout and "melee-iso" not in tout and "@" not in tout


async def test_le_carnet_compte_chaque_sauvegarde_et_son_jeu_montre_la_plus_recente(
    client: httpx.AsyncClient, settings: Settings, parties: Parties
) -> None:
    """`Profil.sauvegardes` compte chaque sauvegarde vivante; `JeuProfil.sauvegarde`
    est la plus récemment écrite, pas une au hasard de l'ordre du disque."""
    alice = ALICE["Tailscale-User-Login"]
    place(
        parties,
        alice,
        "a" * 16,
        SOIR,
        60,
        jeu={"cle": "Melee.iso", "console": "gc", "titre": "Melee"},
    )
    numerotee(settings, alice, "melee-iso", 1, 1_796_000_000)
    numerotee(settings, alice, "melee-iso", 2, 1_796_500_000)
    numerotee(settings, alice, "melee-iso", 3, 1_795_000_000)

    profil = (await client.get("/api/me/profil", headers=ALICE)).json()
    assert profil["sauvegardes"] == 3
    (jeu,) = (await client.get("/api/me/jeux", headers=ALICE)).json()
    assert jeu["sauvegarde"]["derniere_ecriture"].startswith("2026-12-05"), jeu
    assert jeu["sauvegarde"]["octets"] == 2


async def renommer(
    client: httpx.AsyncClient, ident: str, nom: object, qui: dict[str, str] = ALICE
) -> httpx.Response:
    return await client.put("/api/me/sauvegardes/nom", json={"id": ident, "nom": nom}, headers=qui)


async def test_renommer_garde_le_nom_et_le_rend_par_la_liste(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """Le nom est mis en forme NFC et coupé de ses blancs; vide, rien ou égal
    à son propre nom par défaut le retire. Le fichier naît en mode 600, sous
    l'empreinte de la personne, sans adresse."""
    alice = ALICE["Tailscale-User-Login"]
    numerotee(settings, alice, "melee-iso", 1, 1_796_000_000)
    numerotee(settings, alice, "melee-iso", 2, 1_796_500_000)
    (deux, un) = await liste(client, numeros="1")

    reponse = await renommer(client, deux["id"], "  Run 1\u0301 %\u00a0")
    assert reponse.status_code == 200, reponse.text
    assert reponse.json()["nom"] == unicodedata.normalize("NFC", "Run 1\u0301 %")
    assert reponse.json()["id"] == deux["id"]
    assert [vue["nom"] for vue in await liste(client, numeros="1")] == [
        unicodedata.normalize("NFC", "Run 1\u0301 %"),
        None,
    ]
    fichier = settings.noms_sauvegardes_file
    assert stat.S_IMODE(fichier.stat().st_mode) == 0o600
    brut = json.loads(fichier.read_text(encoding="utf-8"))
    assert list(brut["noms"]) == [empreinte(alice)]
    assert "@" not in fichier.read_text(encoding="utf-8")

    for retrait in (None, "", "   ", "sauvegarde 2", "SAUVEGARDE 2"):
        assert (await renommer(client, deux["id"], "Run")).status_code == 200
        reponse = await renommer(client, deux["id"], retrait)
        assert reponse.status_code == 200, (retrait, reponse.text)
        assert reponse.json()["nom"] is None, retrait
    assert json.loads(fichier.read_text(encoding="utf-8"))["noms"] == {}
    # Le n°1 n'a jamais bougé.
    assert un["nom"] is None


@pytest.mark.parametrize(
    ("nom", "statut", "code"),
    [
        ("x" * 33, 422, "trop_long"),
        ("😀" * 33, 422, "trop_long"),
        ("Run\n100", 422, "caractere"),
        ("Run\u202e001", 422, "caractere"),
        ("Run\u200bx", 422, "caractere"),
        ("Run\u2028x", 422, "caractere"),
        ("Sauvegarde 4", 422, "reserve"),
        ("sauvegarde 1", 422, "reserve"),
        ("Avec Bo", 409, "pris"),
        ("AVEC BO", 409, "pris"),
    ],
)
async def test_un_nom_hors_des_regles_n_est_pas_garde(
    client: httpx.AsyncClient, settings: Settings, nom: str, statut: int, code: str
) -> None:
    alice = ALICE["Tailscale-User-Login"]
    for numero in (1, 2, 3):
        numerotee(settings, alice, "melee-iso", numero, 1_796_000_000 + numero)
    (trois, deux, _un) = await liste(client, numeros="1")
    assert (await renommer(client, trois["id"], "Avec Bo")).status_code == 200
    avant = settings.noms_sauvegardes_file.read_bytes()

    reponse = await renommer(client, deux["id"], nom)

    assert (reponse.status_code, reponse.json()) == (statut, {"detail": {"code": code}})
    assert settings.noms_sauvegardes_file.read_bytes() == avant


async def test_les_jumeaux_des_regles_sont_gardes(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """32 caractères, même de quatre octets; « Sauvegarde 100 »; le nom choisi
    d'une sauvegarde d'un AUTRE jeu, ou rangée, ou d'une autre personne."""
    alice = ALICE["Tailscale-User-Login"]
    numerotee(settings, alice, "melee-iso", 1, 1_796_000_000)
    numerotee(settings, alice, "mario-kart-iso", 1, 1_796_000_001)
    numerotee(settings, BENOIT["Tailscale-User-Login"], "melee-iso", 1, 1_796_000_002)
    (kart, melee) = await liste(client, numeros="1")
    (de_benoit,) = await liste(client, BENOIT, numeros="1")
    assert (await renommer(client, kart["id"], "Avec Bo")).status_code == 200
    assert (await renommer(client, de_benoit["id"], "Run", BENOIT)).status_code == 200

    for nom in ("x" * 32, "😀" * 32, "Sauvegarde 100", "Sauvegarde", "Avec Bo", "Run"):
        reponse = await renommer(client, melee["id"], nom)
        assert reponse.status_code == 200, (nom, reponse.text)
        assert reponse.json()["nom"] == nom


async def test_l_identifiant_d_une_autre_personne_repond_comme_un_inconnu(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """La même réponse, pour ne rien laisser deviner; et le nom de Benoît n'a
    pas bougé. Sans identité, 401."""
    numerotee(settings, BENOIT["Tailscale-User-Login"], "melee-iso", 1, 1_796_000_000)
    (de_benoit,) = await liste(client, BENOIT, numeros="1")

    for ident in (de_benoit["id"], "0" * 16):
        reponse = await renommer(client, ident, "Volé")
        assert (reponse.status_code, reponse.json()) == (404, {"detail": {"code": "inconnue"}})
    assert (await liste(client, BENOIT, numeros="1"))[0]["nom"] is None
    assert not settings.noms_sauvegardes_file.exists()
    assert (await renommer(client, de_benoit["id"], "x", {})).status_code == 401
    # Un corps mal formé garde la forme de FastAPI.
    mal = await client.put("/api/me/sauvegardes/nom", json={"id": "x", "nom": "y"}, headers=ALICE)
    assert mal.status_code == 422 and isinstance(mal.json()["detail"], list)


async def test_le_fichier_des_noms_ne_rend_que_les_noms_de_qui_demande(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """Deux personnes au même jeu et au même numéro: chacune lit son nom."""
    for qui in (ALICE, BENOIT):
        numerotee(settings, qui["Tailscale-User-Login"], "melee-iso", 1, 1_796_000_000)
    (a,) = await liste(client, ALICE, numeros="1")
    assert (await renommer(client, a["id"], "Celle d'Alice")).status_code == 200

    assert (await liste(client, BENOIT, numeros="1"))[0]["nom"] is None
    assert (await liste(client, ALICE, numeros="1"))[0]["nom"] == "Celle d'Alice"


@pytest.mark.parametrize(
    "contenu",
    [
        b"pas du json",
        b'{"version": 2, "noms": {}}',
        b'{"version": 1}',
        b'{"version": 1, "noms": {"alice": {}}}',
        b'{"version": 1, "noms": {"' + b"a" * 64 + b'": {"dolphin/melee-iso/2": "x\\ny"}}}',
        b'{"version": 1, "noms": {"' + b"a" * 64 + b'": {"dolphin/melee-iso/02": "x"}}}',
        b'{"version": 1, "noms": {"'
        + b"a" * 64
        + b'": {"dolphin/melee-iso/2": "'
        + b"x" * 33
        + b'"}}}',
    ],
)
async def test_un_fichier_illisible_n_est_jamais_reecrit(
    client: httpx.AsyncClient,
    settings: Settings,
    caplog: pytest.LogCaptureFixture,
    contenu: bytes,
) -> None:
    """Chacun voit ses noms par défaut, le journal du salon le dit sans nom ni
    chemin, et renommer répond 503 sans toucher au fichier. Le jumeau, un
    fichier lisible, est dans les essais du renommage."""
    alice = ALICE["Tailscale-User-Login"]
    numerotee(settings, alice, "melee-iso", 2, 1_796_000_000)
    settings.noms_sauvegardes_file.write_bytes(contenu)

    with caplog.at_level(logging.WARNING):
        (vue,) = await liste(client, numeros="1")
        reponse = await renommer(client, vue["id"], "Run")

    assert (vue["nom"], vue["nom_par_defaut"]) == (None, "Sauvegarde 2")
    assert (reponse.status_code, reponse.json()) == (503, {"detail": {"code": "fichier_illisible"}})
    assert settings.noms_sauvegardes_file.read_bytes() == contenu
    avertis = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("ne se lit pas" in message for message in avertis), avertis
    for message in avertis:
        assert str(settings.noms_sauvegardes_file.parent) not in message
        assert "@" not in message and "Run" not in message


async def test_un_fichier_plus_gros_que_sa_borne_n_est_pas_lu(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """La borne de lecture: un fichier légal par sa forme, mais d'un octet de
    trop, ne se lit pas à moitié. Le jumeau: le même contenu sous la borne se lit."""
    from nel3ab_control import noms_sauvegardes

    alice = ALICE["Tailscale-User-Login"]
    numerotee(settings, alice, "melee-iso", 2, 1_796_000_000)
    (vue,) = await liste(client, numeros="1")
    table = {empreinte(alice): {"dolphin/melee-iso/2": "Run"}}
    sous = noms_sauvegardes.contenu(table)
    remplissage = noms_sauvegardes.LECTURE_MAX - len(sous)
    settings.noms_sauvegardes_file.write_bytes(sous + b" " * remplissage)
    assert (await liste(client, numeros="1"))[0]["nom"] == "Run"
    settings.noms_sauvegardes_file.write_bytes(sous + b" " * (remplissage + 1))
    assert (await liste(client, numeros="1"))[0]["nom"] is None
    assert (await renommer(client, vue["id"], "Autre")).status_code == 503


def test_la_borne_de_lecture_tient_les_noms_les_plus_longs() -> None:
    """La mesure derrière `LECTURE_MAX`: une entrée au plus long dossier Dolphin
    (255 caractères), au n°99, au nom de 32 caractères de quatre octets, et une
    entrée ordinaire, telles que `ecrire` les pose."""
    from nel3ab_control import noms_sauvegardes

    def poids(cle: str, nom: str, n: int) -> int:
        table = {"a" * 64: {f"{cle}{i}": nom for i in range(1, n + 1)}}
        return len(noms_sauvegardes.contenu(table))

    longue = "dolphin/" + "x" * 255 + "/9"
    plus_longue = poids(longue, "😀" * 32, 2) - poids(longue, "😀" * 32, 1)
    ordinaire = poids("switch/0100bde00862a000/", "Run 100 %", 2) - poids(
        "switch/0100bde00862a000/", "Run 100 %", 1
    )
    # Mesuré le 8 décembre 2026: 402 et 42 octets.
    assert (plus_longue, ordinaire) == (402, 42)
    assert noms_sauvegardes.LECTURE_MAX // plus_longue >= 2_600
    assert noms_sauvegardes.LECTURE_MAX // ordinaire >= 24_000


async def test_deux_sauvegardes_du_meme_lanceur_font_deux_parties(
    client: httpx.AsyncClient, parties: Parties
) -> None:
    """`_meme_partie` compare le numéro: le n°2 puis le n°3 du même jeu, à une
    minute d'écart, sont deux parties. Le jumeau: une ligne sans numéro (d'avant
    le 8 décembre 2026) vaut le n°1, et prolonge une ligne `numero: 1`."""
    alice = ALICE["Tailscale-User-Login"]
    for ident, minute, numero in (("a", 0, 2), ("b", 2, 3), ("c", 4, 1), ("d", 6, None)):
        parties.ecrire(
            alice,
            "place_debut",
            quand=SOIR + timedelta(minutes=minute),
            id=ident * 16,
            salle=1,
            place=1,
            jeu=MARIO,
            lance={"empreinte": empreinte(alice), "pseudo": "Alice"},
            sauvegarde="lanceur",
            **({"numero": numero} if numero is not None else {}),
        )
        parties.ecrire(
            alice,
            "place_fin",
            quand=SOIR + timedelta(minutes=minute + 1),
            id=ident * 16,
            salle=1,
            secondes=60,
            raison="deconnectee",
        )

    page = (await client.get("/api/me/parties", headers=ALICE)).json()

    assert [partie["id"] for partie in page["parties"]] == ["c" * 16, "b" * 16, "a" * 16]


# ---- La page du carnet et ses sauvegardes numérotées (contrats.md §5.5) ----


def _emplacement(
    ident: str,
    titre: str,
    numero: int,
    nom: str | None,
    quand: str | None,
    code: str = "gc",
    cle: str = "Melee.iso",
) -> dict:
    return {
        "titre": titre,
        "console": {"code": code, "label": "GameCube" if code == "gc" else "Switch"},
        "relie": True,
        "cle": cle,
        "cles": [cle],
        "numero": numero,
        "nom": nom,
        "nom_par_defaut": f"Sauvegarde {numero}",
        "id": ident,
        "sauvegarde": {"derniere_ecriture": quand, "octets": 2048, "versions": 0, "copies": 0},
    }


#: La liste du salon, déjà rangée: Melee n°3 (le 7), Tennis n°1 (le 6),
#: Melee n°1 (le 5), Melee n°2 vide. Le nom de Melee n°3 est du HTML.
SAUVEGARDES_NUMEROTEES = [
    _emplacement("3" * 16, "Melee", 3, "<b>x</b>", "2026-12-07T20:00:00Z"),
    _emplacement("7" * 16, "Tennis", 1, None, "2026-12-06T20:00:00Z", "switch", "Tennis.xci"),
    _emplacement("1" * 16, "Melee", 1, "Run 100 %", "2026-12-05T20:00:00Z"),
    _emplacement("2" * 16, "Melee", 2, None, None),
]


def _reponses_du_carnet(sauvegardes: list[dict]) -> dict:
    return {
        "/api/me/profil": _profil(2),
        "/api/me/sauvegardes": sauvegardes,
        "/api/me/parties": {"parties": [], "suivant": None},
    }


@AVEC_JSDOM
async def test_le_carnet_groupe_les_sauvegardes_par_jeu_et_dit_chaque_nom_en_texte(
    client: httpx.AsyncClient,
) -> None:
    """Un jeu par plaque, rangé à sa sauvegarde la plus récente, puis chacune
    de ses sauvegardes dans l'ordre du salon; le nom choisi, sinon le nom par
    défaut que le salon écrit. `<b>x</b>` reste du texte. Chaque bouton dit
    quelle sauvegarde il renomme. La liste est lue avec `numeros=1`."""
    vue = await _carnet(client, _reponses_du_carnet(SAUVEGARDES_NUMEROTEES))

    assert "GET /api/me/sauvegardes?numeros=1" in vue["lectures"]
    assert [jeu["titre"] for jeu in vue["sauvegardes"]] == ["Melee", "Tennis"]
    melee, tennis = vue["sauvegardes"]
    assert [ligne["nom"] for ligne in melee["lignes"]] == ["<b>x</b>", "Run 100 %", "Sauvegarde 2"]
    assert [ligne["balises"] for ligne in melee["lignes"]] == [0, 0, 0]
    assert [ligne["nom"] for ligne in tennis["lignes"]] == ["Sauvegarde 1"]
    assert [ligne["aria"] for ligne in melee["lignes"]] == [
        "Renommer « <b>x</b> »",
        "Renommer « Run 100 % »",
        "Renommer « Sauvegarde 2 »",
    ]
    assert {ligne["bouton"] for ligne in melee["lignes"]} == {"Renommer"}
    assert melee["lignes"][1]["detail"].startswith(", écrite le 5 décembre à 21 h 00.")
    assert melee["lignes"][2]["detail"].startswith(", encore vide.")

    # Le jumeau: aucune sauvegarde, la phrase corrigée (« nouvelle partie » la crée).
    vide = await _carnet(client, _reponses_du_carnet([]))
    assert vide["sauvegardes"][0]["texte"] == (
        "Aucune sauvegarde à toi pour l'instant. Lance un jeu sur « nouvelle partie » "
        "et elle apparaîtra ici."
    )


@AVEC_JSDOM
async def test_renommer_envoie_l_id_et_le_nom_puis_rend_le_focus(
    client: httpx.AsyncClient,
) -> None:
    """La boîte s'ouvre sur le nom choisi (vide pour un nom par défaut), son aide
    dit le nom par défaut, « Garder » envoie `{id, nom}`, la ligne prend le nom
    rendu par le salon, et le focus revient au bouton de cette ligne. Un champ
    vide envoie rien, pour reprendre le nom par défaut."""
    entree = {**SAUVEGARDES_NUMEROTEES[3], "nom": "Avec Bo"}
    vue = await _carnet(
        client,
        _reponses_du_carnet(SAUVEGARDES_NUMEROTEES),
        renommer={"id": "2" * 16, "nom": "  Avec Bo ", "reponse": {"status": 200, "corps": entree}},
    )
    assert vue["ouverte"] == {
        "champ": "",
        "aide": "Laisse vide pour reprendre « Sauvegarde 2 ».",
        "focus": "renommer-champ",
    }
    assert vue["renommages"] == [{"id": "2" * 16, "nom": "  Avec Bo "}]
    assert vue["renommeeOuverte"] is False
    assert vue["sauvegardes"][0]["lignes"][2]["nom"] == "Avec Bo"
    assert vue["sauvegardes"][0]["lignes"][2]["aria"] == "Renommer « Avec Bo »"
    assert vue["focus"] == "2" * 16

    retrait = await _carnet(
        client,
        _reponses_du_carnet(SAUVEGARDES_NUMEROTEES),
        renommer={
            "id": "1" * 16,
            "nom": "   ",
            "reponse": {"status": 200, "corps": {**SAUVEGARDES_NUMEROTEES[2], "nom": None}},
        },
    )
    assert retrait["ouverte"]["champ"] == "Run 100 %"
    assert retrait["renommages"] == [{"id": "1" * 16, "nom": None}]
    assert retrait["sauvegardes"][0]["lignes"][1]["nom"] == "Sauvegarde 1"


@AVEC_JSDOM
async def test_annuler_le_renommage_n_envoie_rien_et_rend_le_focus(
    client: httpx.AsyncClient,
) -> None:
    vue = await _carnet(
        client,
        _reponses_du_carnet(SAUVEGARDES_NUMEROTEES),
        renommer={"id": "3" * 16, "nom": "", "echap": True},
    )
    assert vue["ouverte"]["champ"] == "<b>x</b>"
    assert vue["renommages"] == []
    assert vue["renommeeOuverte"] is False
    assert vue["focus"] == "3" * 16


@pytest.mark.parametrize(
    ("statut", "code", "phrase"),
    [
        (409, "pris", "Une autre de tes sauvegardes de ce jeu porte déjà ce nom."),
        (404, "inconnue", "Cette sauvegarde n'est plus là. Recharge la page."),
        (
            422,
            "reserve",
            "« Sauvegarde » suivi d'un numéro est le nom d'une sauvegarde sans nom. "
            "Choisis-en un autre.",
        ),
        (
            503,
            "fichier_illisible",
            "Les noms de tes sauvegardes ne se lisent pas pour l'instant. Réessaie plus tard.",
        ),
        (503, "ecriture", "Le nom n'a pas été gardé. Réessaie dans un instant."),
    ],
)
@AVEC_JSDOM
async def test_un_refus_du_salon_se_dit_avec_ses_mots_et_la_boite_reste_ouverte(
    client: httpx.AsyncClient, statut: int, code: str, phrase: str
) -> None:
    """La page traduit le code en ses mots; elle ne montre jamais un détail du
    salon tel quel. Le nom de la ligne ne change pas."""
    vue = await _carnet(
        client,
        _reponses_du_carnet(SAUVEGARDES_NUMEROTEES),
        renommer={
            "id": "2" * 16,
            "nom": "Avec Bo",
            "reponse": {"status": statut, "corps": {"detail": {"code": code}}},
        },
    )
    assert vue["erreurRenommer"] == phrase
    assert vue["renommeeOuverte"] is True
    assert vue["sauvegardes"][0]["lignes"][2]["nom"] == "Sauvegarde 2"


@pytest.mark.parametrize(
    ("nom", "phrase"),
    [
        ("x" * 33, "32 caractères au plus."),
        ("Run\\u200b", "Ce nom contient un caractère qui ne s'affiche pas. Retire-le."),
    ],
)
@AVEC_JSDOM
async def test_la_page_verifie_avant_d_envoyer_pour_le_confort(
    client: httpx.AsyncClient, nom: str, phrase: str
) -> None:
    """Rien ne part: la page dit pourquoi. Le salon décide quand même (essais
    de la route). Le jumeau: 32 caractères partent."""
    vue = await _carnet(
        client,
        _reponses_du_carnet(SAUVEGARDES_NUMEROTEES),
        renommer={"id": "2" * 16, "nom": json.loads(f'"{nom}"')},
    )
    assert (vue["renommages"], vue["erreurRenommer"]) == ([], phrase)
    trente_deux = await _carnet(
        client,
        _reponses_du_carnet(SAUVEGARDES_NUMEROTEES),
        renommer={"id": "2" * 16, "nom": "😀" * 32},
    )
    assert trente_deux["renommages"] == [{"id": "2" * 16, "nom": "😀" * 32}]


async def test_renommer_hors_d_une_page_du_salon_est_refuse(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """La garde d'origine posée sur toute l'application vaut pour le renommage:
    sans `Origin`, ou d'une autre origine, 403, et rien n'est écrit. Le jumeau,
    l'origine du salon, est dans les essais du renommage."""
    numerotee(settings, ALICE["Tailscale-User-Login"], "melee-iso", 2, 1_796_000_000)
    (vue,) = await liste(client, numeros="1")
    for origine in ({"Origin": ""}, {"Origin": "https://ailleurs.example"}):
        reponse = await client.put(
            "/api/me/sauvegardes/nom",
            json={"id": vue["id"], "nom": "Volé"},
            headers={**ALICE, **origine},
        )
        assert reponse.status_code == 403, reponse.text
    assert not settings.noms_sauvegardes_file.exists()


# ---- Un dossier de jeu qui ne se liste pas (relecture du 8 décembre 2026, défaut 1) ----


@pytest.mark.parametrize("famille", ["dolphin", "switch"])
async def test_la_liste_stricte_refuse_un_dossier_de_jeu_que_le_salon_ne_liste_pas(
    client: httpx.AsyncClient,
    settings: Settings,
    caplog: pytest.LogCaptureFixture,
    famille: str,
) -> None:
    """Le dossier du jeu traversable mais illisible (0311): `trouver` y lisait
    zéro sauvegarde, et la fiche disait « aucune sauvegarde » d'un jeu qui a
    son n°1, alors que 74ec223 le trouvait par son nom. La liste stricte
    refuse (503) et nomme la console; le carnet saute ce jeu et garde
    l'autre. Le jumeau: le même dossier lisible, les deux listes le donnent.
    Le journal du salon ne nomme ni la personne ni un chemin."""
    alice = "alice@example.com"
    if famille == "dolphin":
        catalogue_de(
            settings, ("Melee", "gc", "Melee.iso", None), ("Mario Kart", "gc", "Kart.iso", None)
        )
        jeu = sauvegarde(settings, alice, "melee-iso").parent
        sauvegarde(settings, alice, "kart-iso")
        console, autre, detail = "gc", ["Kart.iso"], "GameCube ou Wii"
    else:
        catalogue_de(
            settings,
            ("Mario Tennis Aces", "switch", "Tennis.xci", "0100bde00862a000"),
            ("Mario Kart 8 Deluxe", "switch", "MK8.nsp", "0100152000022000"),
        )
        (switch(settings, alice, "0100bde00862a000") / "data/bis/user").mkdir(parents=True)
        (switch(settings, alice, "0100152000022000") / "data/bis/user").mkdir(parents=True)
        jeu = switch(settings, alice, "0100bde00862a000").parent
        console, autre, detail = "switch", ["MK8.nsp"], "Switch"
    attendu = sorted(
        [(console, autre), (console, ["Melee.iso"] if famille == "dolphin" else ["Tennis.xci"])]
    )

    lisible = await client.get("/api/me/sauvegardes", params={"strict": 1}, headers=ALICE)
    code, vues = _resume(lisible)
    assert isinstance(vues, list), vues
    assert (code, sorted(vues)) == (200, attendu)

    jeu.chmod(0o311)
    try:
        with pytest.raises(PermissionError):
            os.listdir(jeu)
        with caplog.at_level(logging.WARNING, logger="nel3ab_control"):
            stricte = await client.get("/api/me/sauvegardes", params={"strict": 1}, headers=ALICE)
        carnet = await client.get("/api/me/sauvegardes", headers=ALICE)
    finally:
        jeu.chmod(0o755)

    assert stricte.status_code == 503, stricte.text
    assert stricte.json()["detail"] == (
        f"le salon ne lit pas le dossier d'un jeu de: {detail}. La liste dirait "
        "« aucune sauvegarde » d'un jeu qui en a une"
    )
    assert _resume(carnet) == (200, [(console, autre)])
    ecrit = " ".join(une.getMessage() for une in caplog.records)
    assert "liste stricte des sauvegardes refusée (503)" in ecrit
    nom = dossier_personnel(alice)
    assert nom is not None
    for personnel in ("alice", "@", nom, "joueur-", empreinte(alice), str(jeu)):
        assert personnel not in ecrit, personnel


# ---- Renommer (relecture du 8 décembre 2026, défauts 5 et 6) ----


async def test_renommer_sans_rien_changer_ou_en_changeant_sa_casse_est_garde(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    """La boîte du carnet s'ouvre remplie du nom actuel: Entrée renvoie le même
    nom, et la sauvegarde ne doit pas se compter parmi ses propres voisines
    (défaut 5, mutant B4 vert). Changer la casse de son propre nom aussi. Le
    jumeau: le même nom pour une AUTRE sauvegarde du jeu reste `pris`."""
    alice = ALICE["Tailscale-User-Login"]
    numerotee(settings, alice, "melee-iso", 1, 1_796_000_000)
    numerotee(settings, alice, "melee-iso", 2, 1_796_500_000)
    (deux, un) = await liste(client, numeros="1")
    assert (await renommer(client, deux["id"], "Run")).status_code == 200

    for nom in ("Run", "RUN", "run"):
        reponse = await renommer(client, deux["id"], nom)
        assert (reponse.status_code, reponse.json()["nom"]) == (200, nom), reponse.text
    pris = await renommer(client, un["id"], "Run")
    assert (pris.status_code, pris.json()) == (409, {"detail": {"code": "pris"}})


@pytest.mark.parametrize(
    "nom",
    [
        "Sauvegarde\u00a04",
        "Sauvegarde\u20074",
        "Sauvegarde  4",
        "Sauvegarde\u3000\u3000 4",
        "Sauvegarde \uff14",
        "\uff33\uff21\uff35\uff36\uff25\uff27\uff21\uff32\uff24\uff25 4",
        "Sauvegarde \u0664",
        "Sauvegarde 42",
        "Sauvegarde 99",
        "sauvegarde\u00a0\uff19\uff19",
    ],
)
async def test_un_nom_qui_imite_un_nom_par_defaut_est_reserve(
    client: httpx.AsyncClient, settings: Settings, nom: str
) -> None:
    """La règle 6 comparait après NFC et `casefold` seulement: « Sauvegarde 4 »
    écrit avec une espace insécable, U+2007, deux espaces ou un chiffre
    pleine chasse passait, et le n°4 né plus tard aurait eu le même nom affiché
    (défaut 6). Les numéros jusqu'à 99, pas seulement 1 à 9 (mutant B5)."""
    alice = ALICE["Tailscale-User-Login"]
    numerotee(settings, alice, "melee-iso", 2, 1_796_000_000)
    (deux,) = await liste(client, numeros="1")

    reponse = await renommer(client, deux["id"], nom)

    assert (reponse.status_code, reponse.json()) == (422, {"detail": {"code": "reserve"}})
    assert not settings.noms_sauvegardes_file.exists()


@pytest.mark.parametrize(
    ("nom", "garde"),
    [
        pytest.param("Sauvegarde\u00a02", None, id="son-propre-nom-insecable"),
        pytest.param("SAUVEGARDE \uff12", None, id="son-propre-nom-pleine-chasse"),
        pytest.param("Sauvegarde 100", "Sauvegarde 100", id="cent"),
        pytest.param("Sauvegarde\u00a0100", "Sauvegarde\u00a0100", id="cent-insecable"),
        pytest.param("Sauvegarde 4b", "Sauvegarde 4b", id="pas-un-numero"),
        pytest.param("Sauvegarde 04", "Sauvegarde 04", id="zero-devant"),
    ],
)
async def test_les_jumeaux_du_nom_par_defaut_normalise(
    client: httpx.AsyncClient, settings: Settings, nom: str, garde: str | None
) -> None:
    """Les jumeaux: son propre nom par défaut, même écrit autrement, retire le
    nom (règle 5); « Sauvegarde 100 », « 4b » ou « 04 » ne sont le nom par
    défaut d'aucun numéro et se gardent tels qu'écrits."""
    alice = ALICE["Tailscale-User-Login"]
    numerotee(settings, alice, "melee-iso", 2, 1_796_000_000)
    (deux,) = await liste(client, numeros="1")
    assert (await renommer(client, deux["id"], "Run")).status_code == 200

    reponse = await renommer(client, deux["id"], nom)

    assert (reponse.status_code, reponse.json()["nom"]) == (200, garde), reponse.text


# ---- Un emplacement né du gabarit (labo Switch du 8 décembre 2026, constat 4) ----

#: Le script de la salle Switch, chargé comme ses propres essais le chargent:
#: c'est sa vraie fonction `initialise` qui pose l'emplacement.
_SALLE_SWITCH = Path(__file__).resolve().parents[3] / "docker/switch-room.py"
#: La date des fichiers du gabarit de production: le 8 septembre 2026.
_GABARIT_LE = 1_788_904_049


def _salle_switch() -> ModuleType:
    import importlib.util

    spec = importlib.util.spec_from_file_location("salle_switch_essai", _SALLE_SWITCH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _gabarit(settings: Settings, tmp_path: Path) -> Path:
    """Un gabarit Switch à l'image du vrai: des métadonnées et une banque de
    partie sous `bis/user`, un fichier hors de la partie, tous datés du
    8 septembre. La configuration du salon le nomme, comme celle du worker."""
    gabarit = tmp_path / "gabarit"
    for relatif, octets in (
        ("bis/user/saveMeta/0000000000000002/00000000.meta", b"m" * 64),
        ("bis/user/save/0000000000000002/0/userdata.dat", b"partie du gabarit"),
        ("bis/user/imkvdb.arc", b"index"),
        ("Config.json", b"{}"),
    ):
        fichier = gabarit / relatif
        fichier.parent.mkdir(parents=True, exist_ok=True)
        fichier.write_bytes(octets)
        os.utime(fichier, (_GABARIT_LE, _GABARIT_LE))
    racine = settings.personal_save_root.parent / "etat-switch"
    settings.switch_config.write_text(json.dumps({"state": str(racine), "template": str(gabarit)}))
    return gabarit


@pytest.mark.parametrize(
    "cas", ["jamais-ecrite", "ecrite-par-le-jeu", "fichier-du-gabarit-reecrit", "sans-gabarit"]
)
async def test_un_emplacement_ne_du_gabarit_et_jamais_ecrit_est_encore_vide(
    client: httpx.AsyncClient, settings: Settings, tmp_path: Path, cas: str
) -> None:
    """L'emplacement de Bo, né du gabarit puis planté avant le moteur, se
    disait « écrite le 8 septembre »: `copytree` garde les dates du gabarit.
    Les fichiers encore tels que le gabarit les a posés (chemin, taille, date
    à la nanoseconde) ne datent plus la sauvegarde. Les jumeaux: un fichier
    écrit par le jeu, un fichier du gabarit que le jeu réécrit à la même
    taille, et une configuration qui ne nomme aucun gabarit (la date d'avant)."""
    catalogue_de(settings, ("Mario Kart 8 Deluxe", "switch", "MK8.nsp", "0100152000022000"))
    # `switch` écrit la configuration sans gabarit: le gabarit la récrit après.
    emplacement = switch(settings, "alice@example.com", "0100152000022000")
    gabarit = _gabarit(settings, tmp_path)
    if cas == "sans-gabarit":
        settings.switch_config.write_text(json.dumps({"state": str(emplacement.parent.parent)}))
    _salle_switch().initialise(gabarit, emplacement)
    partie = emplacement / "data/bis/user"
    assert (partie / "imkvdb.arc").stat().st_mtime == _GABARIT_LE, "précondition: copytree"
    if cas == "ecrite-par-le-jeu":
        ecrit = partie / "save/0000000000000002/0/userdata.dat"
        ecrit.write_bytes(b"le Mii")
        os.utime(ecrit, (1_796_500_000, 1_796_500_000))
    elif cas == "fichier-du-gabarit-reecrit":
        reecrit = partie / "imkvdb.arc"
        reecrit.write_bytes(b"INDEX")
        os.utime(reecrit, (1_796_600_000, 1_796_600_000))

    (vue,) = await liste(client, numeros="1")

    attendu = {
        "jamais-ecrite": None,
        "ecrite-par-le-jeu": datetime.fromtimestamp(1_796_500_000, tz=UTC),
        "fichier-du-gabarit-reecrit": datetime.fromtimestamp(1_796_600_000, tz=UTC),
        "sans-gabarit": datetime.fromtimestamp(_GABARIT_LE, tz=UTC),
    }[cas]
    lue = vue["sauvegarde"]["derniere_ecriture"]
    assert (datetime.fromisoformat(lue) if lue else None) == attendu, vue
    # La taille compte toujours les fichiers du gabarit: ils sont sur le disque.
    assert vue["sauvegarde"]["octets"] >= 64 + len(b"index")


async def test_une_partie_restauree_garde_la_date_du_jeu(
    client: httpx.AsyncClient, settings: Settings, tmp_path: Path
) -> None:
    """Le jumeau de la règle choisie: une restauration (`switch-saves.py
    restore`) copie une partie avec ses dates. Ses fichiers sont tous plus
    anciens que leur `st_ctime`, mais pas ceux du gabarit: la date reste celle
    que le jeu a écrite, et la sauvegarde ne se dit pas vide."""
    catalogue_de(settings, ("Mario Kart 8 Deluxe", "switch", "MK8.nsp", "0100152000022000"))
    emplacement = switch(settings, "alice@example.com", "0100152000022000")
    gabarit = _gabarit(settings, tmp_path)
    _salle_switch().initialise(gabarit, emplacement)
    partie = emplacement / "data/bis/user"
    ecrit = partie / "save/0000000000000002/0/userdata.dat"
    ecrit.write_bytes(b"le Mii")
    os.utime(ecrit, (1_796_500_000, 1_796_500_000))
    copie = tmp_path / "copie"
    shutil.copytree(partie, copie)
    shutil.rmtree(partie)
    shutil.copytree(copie, partie)
    assert ecrit.stat().st_ctime > ecrit.stat().st_mtime, "précondition: restaurée"

    (vue,) = await liste(client, numeros="1")

    lue = vue["sauvegarde"]["derniere_ecriture"]
    assert lue is not None and datetime.fromisoformat(lue) == datetime.fromtimestamp(
        1_796_500_000, tz=UTC
    )
