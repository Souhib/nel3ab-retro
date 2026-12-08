"""Le journal des parties: une ligne quand une place commence, une quand elle finit.

Le contrôleur de salle est piloté directement, avec une horloge de papier: les
durées sont alors exactes, et chaque chemin qui rend une place est essayé avec
la raison qu'il doit écrire.
"""

import json
import os
import stat
from pathlib import Path

import httpx
import pytest

from nel3ab_control.api.controllers.rooms import RoomController
from nel3ab_control.api.controllers.tablee import Tablee
from nel3ab_control.api.schemas.error import SeatTaken
from nel3ab_control.api.ws.handlers import _joueur
from nel3ab_control.consoles import CONSOLES
from nel3ab_control.parties import Fin, JeuJoue, Parties, Sauvegarde, sauvegarde_de
from nel3ab_control.personnes import empreinte
from nel3ab_control.settings import Settings

ALICE = "alice@example.com"
BENOIT = "benoit@example.com"
MARIO = JeuJoue(cle="Mario Kart Double Dash.rvz", console="gc", titre="Mario Kart Double Dash")
SMASH = JeuJoue(cle="Super Smash Bros Melee.rvz", console="gc", titre="Super Smash Bros Melee")


class Horloge:
    """Une horloge monotone qu'on avance à la main."""

    def __init__(self) -> None:
        self.maintenant = 1000.0

    def __call__(self) -> float:
        return self.maintenant


@pytest.fixture
def parties(tmp_path: Path) -> Parties:
    return Parties(tmp_path / "parties")


@pytest.fixture
def horloge() -> Horloge:
    return Horloge()


@pytest.fixture
def salle(parties: Parties, horloge: Horloge) -> RoomController:
    """La salle 1, son journal et son horloge, sans worker: rien n'y est vérifié."""
    rooms = RoomController(Settings(), httpx.AsyncClient(), 1, parties)
    rooms.tablee = Tablee(1, parties, horloge)
    return rooms


def lignes(parties: Parties, login: str) -> list[dict]:
    return parties.lire(login)


def test_personal_state_is_isolated() -> None:
    """Le garde de `conftest`: les réglages par défaut ne visent pas le vrai dossier."""
    reglages = Settings()
    vrai = Path.home() / ".local/state/nel3ab"
    for dossier in (
        reglages.parties_dir,
        reglages.personal_save_root,
        reglages.importeurs_file,
        reglages.imports_dir,
        reglages.salles_dir,
        reglages.demarrages_file,
        reglages.noms_sauvegardes_file,
    ):
        assert not dossier.is_relative_to(vrai), dossier
    # La configuration de CHAQUE adaptateur du manifeste, pas une liste écrite
    # ici: celle de la Xbox 360, ajoutée le 22 novembre 2026, aurait sinon pu
    # lire le vrai dossier d'état d'un essai qui construit ses propres réglages.
    adaptateurs = [one.config_env for one in CONSOLES.consoles if one.config_env]
    assert len(adaptateurs) == 6, adaptateurs
    for variable in adaptateurs:
        chemin = reglages.configuration_adaptateur(variable)
        assert not chemin.is_relative_to(Path.home() / ".config/nel3ab"), variable


def test_une_place_tenue_ecrit_son_debut_puis_sa_fin_et_sa_duree(
    salle: RoomController, parties: Parties, horloge: Horloge
) -> None:
    salle.tablee.jeu(MARIO)
    salle.claim(2, "sid-alice", "Alice", login=ALICE)
    horloge.maintenant += 754.25
    salle.release("sid-alice", Fin.DECONNECTEE)

    debut, fin = lignes(parties, ALICE)
    assert debut["quoi"] == "place_debut"
    assert (debut["salle"], debut["place"]) == (1, 2)
    assert debut["jeu"] == {"cle": MARIO.cle, "console": "gc", "titre": MARIO.titre}
    assert fin["quoi"] == "place_fin"
    assert fin["id"] == debut["id"]
    assert fin["secondes"] == 754.2
    assert fin["raison"] == "deconnectee"


def test_sans_identite_la_place_existe_mais_rien_n_est_ecrit(
    salle: RoomController, parties: Parties
) -> None:
    """Le jumeau: une page sans proxy tient sa manette, sans fichier à qui l'attribuer."""
    salle.claim(1, "sid-anonyme", "quelqu'un")
    assert salle.seats()[0].player == "quelqu'un"
    assert salle.seats()[0].premiere is None
    assert not parties.dossier.exists()


def test_une_page_de_banc_n_ecrit_pas_au_nom_de_qui_la_pilote() -> None:
    """Mes pilotes prennent de vraies places, souvent sous ma propre identité."""
    assert _joueur({"login": ALICE, "banc": True}) is None
    assert _joueur({"login": ALICE, "banc": False}) == ALICE
    assert _joueur({"login": None}) is None


def test_chaque_chemin_qui_rend_une_place_ecrit_sa_raison(
    salle: RoomController, parties: Parties
) -> None:
    salle.tablee.jeu(MARIO)
    salle.claim(1, "a", "Alice", login=ALICE)
    salle.watch("a")
    salle.claim(1, "b", "Alice", login=ALICE)
    salle.free(1)
    salle.claim(1, "c", "Alice", login=ALICE)
    salle.forget_absent(set())
    salle.claim(1, "d", "Alice", login=ALICE)
    salle.claim(3, "d", "Alice", login=ALICE)
    salle.tablee.fermee()

    raisons = [ligne["raison"] for ligne in lignes(parties, ALICE) if ligne["quoi"] == "place_fin"]
    assert raisons == ["quittee", "remplacee", "deconnectee", "quittee", "salle_fermee"]
    debuts = [ligne for ligne in lignes(parties, ALICE) if ligne["quoi"] == "place_debut"]
    assert [ligne["place"] for ligne in debuts] == [1, 1, 1, 1, 3]
    # Une réaffirmation de la même prise n'est pas une nouvelle place.
    assert len({ligne["id"] for ligne in debuts}) == 5


def test_une_prise_perdue_apres_un_lancement_a_perdu_son_jeu_pas_sa_place(
    salle: RoomController, parties: Parties
) -> None:
    """Le worker redémarre à chaque lancement et redonne toutes les prises.

    Sans lancement, une prise reprise par le worker est passée à quelqu'un
    d'autre: c'est le jumeau.
    """
    ancien, neuf, autre = "0" * 32 + "-1", "1" * 32 + "-2", "2" * 32 + "-3"
    salle.tablee.jeu(MARIO)
    salle.observe_seats([ancien, None, None, None])
    salle.claim(1, "a", "Alice", ancien, login=ALICE)
    salle.observe_seats([autre, None, None, None])
    salle.observe_seats([ancien, None, None, None])
    salle.claim(1, "a", "Alice", ancien, login=ALICE)
    salle.tablee.lance(BENOIT, "Benoît", SMASH, 2)
    salle.observe_seats([neuf, None, None, None])

    raisons = [ligne["raison"] for ligne in lignes(parties, ALICE) if ligne["quoi"] == "place_fin"]
    assert raisons == ["remplacee", "jeu_change"]


def test_un_changement_de_jeu_coupe_la_place_et_la_reprend_sur_le_nouveau(
    salle: RoomController, parties: Parties, horloge: Horloge
) -> None:
    salle.tablee.jeu(MARIO)
    salle.claim(2, "a", "Alice", login=ALICE)
    horloge.maintenant += 60
    salle.tablee.jeu(SMASH)
    horloge.maintenant += 30
    salle.tablee.jeu(None)

    vues = [
        (ligne["quoi"], (ligne.get("jeu") or {}).get("titre")) for ligne in lignes(parties, ALICE)
    ]
    assert vues == [
        ("place_debut", MARIO.titre),
        ("place_fin", None),
        ("place_debut", SMASH.titre),
        ("place_fin", None),
        ("place_debut", None),
    ]
    fins = [ligne for ligne in lignes(parties, ALICE) if ligne["quoi"] == "place_fin"]
    assert [(fin["secondes"], fin["raison"]) for fin in fins] == [
        (60.0, "jeu_change"),
        (30.0, "jeu_change"),
    ]
    # Le même jeu relu n'est pas un changement.
    salle.tablee.jeu(None)
    assert len(lignes(parties, ALICE)) == 5


def test_la_premiere_place_dans_une_salle_est_marquee_et_la_suivante_non(
    tmp_path: Path, parties: Parties, horloge: Horloge
) -> None:
    une = RoomController(Settings(), httpx.AsyncClient(), 1, parties)
    deux = RoomController(Settings(), httpx.AsyncClient(), 2, parties)
    une.claim(1, "a", "Alice", login=ALICE)
    assert une.seats()[0].premiere is True
    une.release("a", Fin.QUITTEE)
    assert une.seats()[0].premiere is None
    une.claim(1, "a2", "Alice", login=ALICE)
    assert une.seats()[0].premiere is False
    # Une autre salle est une autre première fois.
    deux.claim(3, "a3", "Alice", login=ALICE)
    assert deux.seats()[2].premiere is True
    # Et quelqu'un d'autre dans la même salle aussi.
    une.claim(2, "b", "Benoît", login=BENOIT)
    assert une.seats()[1].premiere is True

    # Un salon qui redémarre relit le fichier: la salle 1 n'est plus une première.
    relu = RoomController(Settings(), httpx.AsyncClient(), 1, Parties(tmp_path / "parties"))
    relu.claim(1, "a4", "Alice", login=ALICE)
    assert relu.seats()[0].premiere is False


def test_un_journal_illisible_ne_fait_pas_inventer_une_premiere_fois(
    tmp_path: Path, parties: Parties
) -> None:
    """Le fichier est un dossier: on ne sait pas, et la page garde sa mémoire."""
    parties.chemin(ALICE).mkdir(parents=True)
    rooms = RoomController(Settings(), httpx.AsyncClient(), 1, parties)
    rooms.claim(1, "a", "Alice", login=ALICE)
    assert rooms.seats()[0].premiere is None


def test_la_sauvegarde_est_celle_de_qui_a_lance_sauf_tout_debloque(
    salle: RoomController, parties: Parties
) -> None:
    """Décision de Souhib du 21 novembre 2026, lue dans les lignes de chacun."""
    salle.tablee.lance(BENOIT, "Benoît", MARIO, 2)
    salle.tablee.jeu(MARIO)
    salle.claim(1, "a", "Alice", login=ALICE)
    salle.claim(2, "b", "Benoît", login=BENOIT)
    salle.tablee.lance(ALICE, "Alice", SMASH, 1)
    salle.tablee.jeu(SMASH)

    alice = [ligne for ligne in lignes(parties, ALICE) if ligne["quoi"] == "place_debut"]
    assert alice[0]["lance"] == {"empreinte": empreinte(BENOIT), "pseudo": "Benoît"}
    assert alice[0]["sauvegarde"] == "lanceur"
    assert alice[1]["lance"] == {"empreinte": empreinte(ALICE), "pseudo": "Alice"}
    assert alice[1]["sauvegarde"] == "commune"
    lancements = [ligne for ligne in lignes(parties, ALICE) if ligne["quoi"] == "lancement"]
    assert [
        (ligne["jeu"]["titre"], ligne["emplacement"], ligne["sauvegarde"]) for ligne in lancements
    ] == [(SMASH.titre, "tout débloqué", "commune")]
    assert lignes(parties, BENOIT)[0]["quoi"] == "lancement"


def test_un_jeu_qui_tournait_avant_le_salon_n_a_pas_de_lanceur_invente(
    salle: RoomController, parties: Parties
) -> None:
    salle.tablee.lance(BENOIT, "Benoît", SMASH, 2)
    salle.tablee.jeu(MARIO)
    salle.claim(1, "a", "Alice", login=ALICE)
    debut = lignes(parties, ALICE)[0]
    assert debut["lance"] is None
    assert debut["sauvegarde"] == "inconnue"


@pytest.mark.parametrize(
    ("emplacement", "login", "attendue"),
    [
        (0, ALICE, Sauvegarde.LANCEUR),
        (2, ALICE, Sauvegarde.LANCEUR),
        (1, ALICE, Sauvegarde.COMMUNE),
        (1, None, Sauvegarde.COMMUNE),
        (0, None, Sauvegarde.NEUVE),
        (2, None, Sauvegarde.NEUVE),
        # Une adresse sans rien de lisible n'a pas de dossier personnel.
        (2, "...", Sauvegarde.NEUVE),
        (None, ALICE, Sauvegarde.INCONNUE),
    ],
)
def test_la_sauvegarde_suit_la_regle_du_worker(
    emplacement: int | None, login: str | None, attendue: Sauvegarde
) -> None:
    assert sauvegarde_de(emplacement, login) == attendue


def test_deux_adresses_au_meme_nom_lisible_ont_deux_journaux(
    salle: RoomController, parties: Parties
) -> None:
    salle.claim(1, "a", "Alex", login="alex+test@example.com")
    salle.claim(2, "b", "Alex", login="alex-test@example.com")
    assert parties.chemin("alex+test@example.com") != parties.chemin("alex-test@example.com")
    assert len(parties.lire("alex+test@example.com")) == 1
    assert len(parties.lire("alex-test@example.com")) == 1


def test_le_fichier_ne_dit_rien_de_l_adresse_et_n_est_lisible_que_par_son_proprietaire(
    salle: RoomController, parties: Parties
) -> None:
    salle.tablee.lance(ALICE, "Alice", MARIO, 2)
    salle.tablee.jeu(MARIO)
    salle.claim(1, "a", "Alice", login=ALICE)
    salle.claim(2, "b", "Benoît", login=BENOIT)
    for chemin in parties.dossier.iterdir():
        assert "alice" not in chemin.name
        assert "example" not in chemin.read_text(encoding="utf-8")
        assert stat.S_IMODE(os.stat(chemin).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(parties.dossier).st_mode) == 0o700


def test_un_disque_qui_refuse_ne_fait_pas_tomber_la_salle(tmp_path: Path) -> None:
    bloque = tmp_path / "pas-un-dossier"
    bloque.write_text("occupé")
    parties = Parties(bloque)
    rooms = RoomController(Settings(), httpx.AsyncClient(), 1, parties)
    rooms.claim(1, "a", "Alice", login=ALICE)
    rooms.release("a", Fin.DECONNECTEE)
    assert rooms.seats()[0].player is None
    assert parties.dropped == 2


def test_une_ligne_coupee_par_un_arret_est_sautee_et_n_emporte_pas_la_suivante(
    parties: Parties,
) -> None:
    parties.ecrire(ALICE, "lancement", salle=1)
    with parties.chemin(ALICE).open("a", encoding="utf-8") as fichier:
        fichier.write('{"v": 1, "quand": "2026-11-21T21:00:00+01:00", "quoi": "place_d')
    parties.ecrire(ALICE, "lancement", salle=2)
    assert [ligne["salle"] for ligne in parties.lire(ALICE)] == [1, 2]


def test_un_tube_a_la_place_du_fichier_ne_bloque_pas_la_lecture(parties: Parties) -> None:
    """Un lecteur qui OUVRE un tube nommé attend un écrivain pour toujours."""
    parties.dossier.mkdir(parents=True)
    os.mkfifo(parties.chemin(ALICE))
    assert parties.lire(ALICE) == []
    assert parties.deja_assis(ALICE, 1) is None


def test_une_ligne_d_un_autre_format_est_ignoree(parties: Parties) -> None:
    parties.dossier.mkdir(parents=True)
    parties.chemin(ALICE).write_text(
        json.dumps(
            {"v": 2, "quand": "2026-11-21T21:00:00+01:00", "quoi": "place_debut", "salle": 1}
        )
        + "\n",
        encoding="utf-8",
    )
    assert parties.lire(ALICE) == []
    assert parties.deja_assis(ALICE, 1) is False


# ---- Le carnet commun (D12, 24 novembre 2026): qui regardait ----


def quois(parties: Parties, login: str) -> list[str]:
    return [ligne["quoi"] for ligne in lignes(parties, login)]


def test_un_spectateur_identifie_ouvre_un_regard_puis_le_ferme_avec_sa_duree(
    salle: RoomController, parties: Parties, horloge: Horloge
) -> None:
    salle.tablee.jeu(MARIO)
    salle.watch("v", login=BENOIT, pseudo="Benoît")
    horloge.maintenant += 90.04
    salle.release("v", Fin.DECONNECTEE)

    debut, fin = lignes(parties, BENOIT)
    assert debut["quoi"] == "regard_debut"
    assert (debut["salle"], debut["pseudo"]) == (1, "Benoît")
    assert debut["jeu"] == MARIO.ligne()
    assert "place" not in debut
    assert fin["quoi"] == "regard_fin"
    assert (fin["id"], fin["secondes"], fin["raison"]) == (debut["id"], 90.0, "deconnectee")


def test_un_spectateur_sans_identite_ou_de_banc_n_ecrit_rien(
    salle: RoomController, parties: Parties
) -> None:
    """Le jumeau: pas de fichier à qui attribuer le regard."""
    salle.tablee.jeu(MARIO)
    salle.watch("anonyme")
    salle.watch("banc", login=_joueur({"login": ALICE, "banc": True}), pseudo="Alice")
    salle.release("anonyme", Fin.DECONNECTEE)
    assert not parties.dossier.exists()


def test_une_annonce_repetee_garde_le_meme_regard(salle: RoomController, parties: Parties) -> None:
    """Une page redit « aucune manette » à chaque reconnexion de sa socket."""
    salle.tablee.jeu(MARIO)
    salle.watch("v", login=BENOIT, pseudo="Benoît")
    salle.watch("v", login=BENOIT, pseudo="Benoît")
    salle.forget_absent({"v"})
    assert quois(parties, BENOIT) == ["regard_debut"]


def test_prendre_une_place_ferme_le_regard_et_ouvre_la_place_avec_le_pseudo(
    salle: RoomController, parties: Parties
) -> None:
    salle.tablee.jeu(MARIO)
    salle.watch("v", login=BENOIT, pseudo="Benoît")
    salle.claim(2, "v", "Benoît", login=BENOIT)
    assert quois(parties, BENOIT) == ["regard_debut", "regard_fin", "place_debut"]
    fin, place = lignes(parties, BENOIT)[1:]
    assert fin["raison"] == "quittee"
    assert (place["place"], place["pseudo"]) == (2, "Benoît")
    # Rendre la place pour regarder rouvre un regard.
    salle.watch("v", login=BENOIT, pseudo="Benoît")
    assert quois(parties, BENOIT)[-2:] == ["place_fin", "regard_debut"]


def test_une_place_refusee_laisse_le_regard_ouvert(salle: RoomController, parties: Parties) -> None:
    """Le jumeau: la page qui demandait reste devant l'image."""
    salle.tablee.jeu(MARIO)
    salle.claim(1, "a", "Alice", login=ALICE)
    salle.watch("v", login=BENOIT, pseudo="Benoît")
    with pytest.raises(SeatTaken):
        salle.claim(1, "v", "Benoît", login=BENOIT)
    assert quois(parties, BENOIT) == ["regard_debut"]


def test_chaque_chemin_qui_finit_un_regard_ecrit_sa_raison(
    salle: RoomController, parties: Parties
) -> None:
    salle.tablee.jeu(MARIO)
    salle.watch("a", login=BENOIT, pseudo="Benoît")
    salle.tablee.jeu(SMASH)
    salle.forget_absent(set())
    salle.watch("b", login=BENOIT, pseudo="Benoît")
    salle.forget_absent({"b"})
    salle.tablee.fermee()

    vues = [
        (ligne["quoi"], ligne.get("raison"), (ligne.get("jeu") or {}).get("titre"))
        for ligne in lignes(parties, BENOIT)
    ]
    assert vues == [
        ("regard_debut", None, MARIO.titre),
        ("regard_fin", "jeu_change", None),
        ("regard_debut", None, SMASH.titre),
        ("regard_fin", "deconnectee", None),
        ("regard_debut", None, SMASH.titre),
        ("regard_fin", "salle_fermee", None),
    ]


def test_toutes_rend_les_places_et_les_regards_de_tout_le_monde_sans_adresse(
    salle: RoomController, parties: Parties, horloge: Horloge
) -> None:
    salle.tablee.jeu(MARIO)
    salle.claim(1, "a", "Alice", login=ALICE)
    salle.watch("v", login=BENOIT, pseudo="Benoît")
    horloge.maintenant += 12
    ouvertes = salle.tablee.toutes()
    ids = {ligne["id"] for login in (ALICE, BENOIT) for ligne in lignes(parties, login)}
    assert set(ouvertes) == ids
    assert set(ouvertes.values()) == {12.0}
    assert all("@" not in ident for ident in ouvertes)
    # Le jumeau: ce qui est fini n'y est plus.
    salle.release("v", Fin.DECONNECTEE)
    assert len(salle.tablee.toutes()) == 1


# ---- Le numéro de la sauvegarde du lanceur (contrats.md §3.7, 8 décembre 2026) ----


def test_le_numero_de_la_sauvegarde_du_lanceur_va_au_journal(
    salle: RoomController, parties: Parties
) -> None:
    """Benoît lance sa sauvegarde n°3: sa ligne `lancement` et le début de place
    d'Alice portent `numero`. Le jumeau: « tout débloqué » n'en porte aucun,
    même si un numéro est passé. Aucun nom de sauvegarde dans aucune ligne."""
    salle.tablee.lance(BENOIT, "Benoît", MARIO, 2, 3)
    salle.tablee.jeu(MARIO)
    salle.claim(1, "a", "Alice", login=ALICE)
    salle.tablee.lance(ALICE, "Alice", SMASH, 1, 4)
    salle.tablee.jeu(SMASH)

    (lancement,) = [ligne for ligne in lignes(parties, BENOIT) if ligne["quoi"] == "lancement"]
    assert (lancement["sauvegarde"], lancement["numero"]) == ("lanceur", 3)
    debuts = [ligne for ligne in lignes(parties, ALICE) if ligne["quoi"] == "place_debut"]
    assert (debuts[0]["sauvegarde"], debuts[0]["numero"]) == ("lanceur", 3)
    assert debuts[1]["sauvegarde"] == "commune"
    assert "numero" not in debuts[1]
    (commune,) = [ligne for ligne in lignes(parties, ALICE) if ligne["quoi"] == "lancement"]
    assert "numero" not in commune
    assert "nom" not in json.dumps(lignes(parties, ALICE) + lignes(parties, BENOIT))


def test_un_lancement_en_route_compte_jusqu_au_changement_de_jeu_ou_a_son_delai(
    salle: RoomController, horloge: Horloge
) -> None:
    """`lancement_actif`: le lancement que le worker a pris compte avant que la
    bibliothèque montre son jeu, puis devient `lancement_courant`. Les jumeaux:
    la salle revenue sur son menu sans lui, et `EN_ROUTE` écoulé."""
    from nel3ab_control.api.controllers.tablee import EN_ROUTE

    salle.tablee.jeu(SMASH)
    salle.tablee.lance(ALICE, "Alice", MARIO, 0, 2)
    assert salle.tablee.lancement_courant() is None
    en_route = salle.tablee.lancement_actif()
    assert en_route is not None and (en_route.jeu, en_route.numero) == (MARIO, 2)
    salle.tablee.jeu(MARIO)
    assert salle.tablee.lancement_actif() == salle.tablee.lancement_courant() == en_route

    salle.tablee.lance(ALICE, "Alice", SMASH, 0, 3)
    salle.tablee.jeu(None)
    assert salle.tablee.lancement_actif() is None, "revenue sur son menu sans le jeu"

    salle.tablee.lance(ALICE, "Alice", SMASH, 0, 4)
    horloge.maintenant += EN_ROUTE + 1
    assert salle.tablee.lancement_actif() is None
