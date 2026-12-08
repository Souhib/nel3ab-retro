"""Les racines des sauvegardes d'adaptateur, dérivées du manifeste et non recopiées.

Le carnet de jeu (`tests/api/test_profil.py`) prouve le parcours sur de vrais
dossiers. Ici, le lien entre les trois listes qui doivent s'accorder: les
consoles externes du manifeste, le sous-arbre de leur partie (`PARTIE`) et le
réglage qui nomme leur configuration. La Xbox 360 manquait aux deux dernières
jusqu'au 22 novembre 2026, et rien ne le disait.
"""

import dataclasses
import errno
import importlib
import json
import os
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from nel3ab_control.consoles import CONSOLES
from nel3ab_control.personnes import dossier_personnel
from nel3ab_control.sauvegardes import (
    PARTIE,
    PLAFOND,
    DossierIllisible,
    NouvellePartieRefusee,
    empreintes_du_gabarit,
    numero_de_nouvelle_partie,
    numeros_vus,
    presence,
    racines,
    trouver,
    vivantes,
)
from nel3ab_control.settings import Settings

EXTERNES = [one for one in CONSOLES.consoles if one.form == "external"]


def test_chaque_console_d_adaptateur_a_sa_partie_et_son_reglage(settings: Settings) -> None:
    assert [one.code for one in EXTERNES] == ["switch", "switch2", "x360", "ps2", "ps3", "ps4"]
    assert set(PARTIE) == {"dolphin"} | {one.code for one in EXTERNES}
    assert set(racines(settings)) == {one.code for one in EXTERNES}
    assert settings.configuration_adaptateur("NEL3AB_XBOX360_CONFIG") == settings.xbox360_config
    # La PS2 aussi, et déjà avant d'être jouable (3 décembre 2026): sans son
    # réglage, le carnet entier répondrait une erreur (`racines` lève `LookupError`).
    assert settings.configuration_adaptateur("NEL3AB_PS2_CONFIG") == settings.ps2_config
    assert settings.configuration_adaptateur("NEL3AB_PS3_CONFIG") == settings.ps3_config
    assert settings.configuration_adaptateur("NEL3AB_PS4_CONFIG") == settings.ps4_config


def test_la_partie_ps3_est_le_dossier_des_utilisateurs_sans_l_installation() -> None:
    """D10: dev_hdd0/home garde les parties et les trophées; dev_hdd0/game garde
    les 4,7 Go que Naruto installe dans chaque emplacement, qui ne sont pas une partie."""
    assert PARTIE["ps3"] == Path("home/.config/rpcs3/dev_hdd0/home")
    assert not Path("home/.config/rpcs3/dev_hdd0/game").is_relative_to(PARTIE["ps3"])


def test_une_console_ajoutee_au_manifeste_sans_son_reglage_se_voit(settings: Settings) -> None:
    """Le jumeau: une console de plus, dont le salon n'a pas la configuration."""
    x360 = CONSOLES.console("x360")
    assert x360 is not None
    autre = dataclasses.replace(x360, code="fake", config_env="NEL3AB_FAKE_CONFIG")
    manifeste = dataclasses.replace(CONSOLES, consoles=(*CONSOLES.consoles, autre))

    with pytest.raises(LookupError, match="NEL3AB_FAKE_CONFIG"):
        racines(settings, manifeste)


@pytest.mark.parametrize(
    "variable",
    [
        # Un réglage qui n'est pas une configuration, une variable sans le
        # préfixe du salon, et une configuration que le salon ne connaît pas.
        "NEL3AB_STATE_FILE",
        "SWITCH_CONFIG",
        "NEL3AB_ABSENT_CONFIG",
    ],
)
def test_seul_le_reglage_d_une_configuration_repond(settings: Settings, variable: str) -> None:
    with pytest.raises(LookupError):
        settings.configuration_adaptateur(variable)


def test_la_racine_vient_de_la_configuration_et_seulement_d_un_chemin_absolu(
    settings: Settings, tmp_path: Path
) -> None:
    settings.xbox360_config.write_text(json.dumps({"state": str(tmp_path / "etat")}))
    settings.switch_config.write_text(json.dumps({"state": "relatif/etat"}))

    trouvees = racines(settings)

    assert trouvees["x360"] == tmp_path / "etat"
    # Les jumeaux: un chemin relatif, et une configuration absente.
    assert trouvees["switch"] is None
    assert trouvees["switch2"] is None


# ---- `PARTIE` contre ce que l'adaptateur copie vraiment ----
#
# `PARTIE` recopie, pour chaque console servie par le socle, le dossier que
# `backup` de son adaptateur garde (`moteurs/<moteur>/adaptateur.py`). Rien ne
# liait les deux copies: un adaptateur qui sauvegarde ailleurs laisserait le
# carnet mesurer un dossier vide. Ces essais chargent le vrai module.

DEPOT = Path(__file__).resolve().parents[2]

#: Les consoles servies par le socle (D27): un module `adaptateur.py` par moteur.
#: Les deux Switch sauvegardent dans leur propre script (`docker/switch-room.py`).
SOCLE = ["x360", "ps2", "ps3", "ps4"]


def copie_de_backup(code: str, slot: Path, monkeypatch: pytest.MonkeyPatch) -> set[Path]:
    """Les fichiers que `backup` de l'adaptateur de `code` a copiés, relatifs à sa copie."""
    console = CONSOLES.console(code)
    assert console is not None
    monkeypatch.syspath_prepend(str(DEPOT))
    module = importlib.import_module(f"moteurs.{console.engine}.adaptateur")
    copie = module.backup(slot)
    if copie is None:
        return set()
    return {chemin.relative_to(copie) for chemin in Path(copie).rglob("*") if chemin.is_file()}


def ecart(code: str, partie: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str | None:
    """Ce qui sépare `partie` de ce que copie l'adaptateur, ou rien.

    Un fichier sous `partie` doit se retrouver dans la copie, au même chemin
    relatif sous un dossier de la copie; un fichier voisin, hors de `partie`,
    ne doit pas y être.
    """
    slot = tmp_path / code
    dedans = slot / partie / "joueur" / "PARTIE.DAT"
    dehors = slot / partie.parent / "pas-la-partie" / "DEHORS.DAT"
    for fichier in (dedans, dehors):
        fichier.parent.mkdir(parents=True, exist_ok=True)
        fichier.write_bytes(b"x")
    copies = copie_de_backup(code, slot, monkeypatch)
    attendu = Path("joueur/PARTIE.DAT")
    if not any(chemin.parts[-2:] == attendu.parts for chemin in copies):
        return f"{code}: {partie} n'est pas copié ({sorted(map(str, copies))})"
    if any(chemin.name == "DEHORS.DAT" for chemin in copies):
        return f"{code}: la copie prend plus que {partie}"
    return None


@pytest.mark.parametrize("code", SOCLE)
def test_la_partie_mesuree_est_celle_que_l_adaptateur_copie(
    code: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert ecart(code, PARTIE[code], tmp_path, monkeypatch) is None


def test_une_partie_qui_vise_un_autre_dossier_est_nommee(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le jumeau: la partie Xbox 360 déplacée sous le cache de Xenia."""
    vu = ecart("x360", Path("xenia/cache_host"), tmp_path, monkeypatch)
    assert vu is not None
    assert vu.startswith("x360: xenia/cache_host n'est pas copié")


def test_les_consoles_du_socle_sont_les_externes_sans_script_switch() -> None:
    """La liste écrite ici suit le manifeste: chaque console externe hors des deux Switch."""
    assert [one.code for one in EXTERNES if one.code not in ("switch", "switch2")] == SOCLE


# ---- La reprise que le salon juge avant de lancer (ADR D83) ----


@pytest.mark.parametrize(
    ("login", "console", "cle", "titre", "attendu"),
    [
        # Le chemin du worker, composé: la sauvegarde est là.
        ("alice@example.com", "gc", "Melee.iso", None, "presente"),
        ("alice@example.com", "switch", "Tennis.xci", "0100bde00862a000", "presente"),
        # Les jumeaux: une autre personne, une adresse sans dossier personnel.
        ("benoit@example.com", "gc", "Melee.iso", None, "absente"),
        ("@@@", "gc", "Melee.iso", None, "absente"),
        (None, "gc", "Melee.iso", None, "absente"),
        # Ce que le salon ne sait pas juger: une console inconnue, un jeu sans
        # clé, un titre absent ou d'une autre forme que celle de sa console. Un
        # titre qui remonte l'arborescence n'est jamais joint à un chemin.
        ("alice@example.com", "?", "Melee.iso", None, "inconnue"),
        ("alice@example.com", "gc", None, None, "inconnue"),
        ("alice@example.com", "switch", "Tennis.xci", None, "inconnue"),
        ("alice@example.com", "switch", "Tennis.xci", "../0100bde00862a0", "inconnue"),
        ("alice@example.com", "x360", "Sonic.iso", "534507d6", "inconnue"),
    ],
)
def test_la_reprise_suit_le_chemin_du_worker(
    tmp_path: Path,
    login: str | None,
    console: str,
    cle: str | None,
    titre: str | None,
    attendu: str,
) -> None:
    nom = dossier_personnel("alice@example.com")
    assert nom is not None
    dolphin, etat = tmp_path / "personal", tmp_path / "switch"
    (dolphin / "melee-iso" / nom).mkdir(parents=True)
    (etat / "0100bde00862a000" / nom).mkdir(parents=True)
    # Un titre qui sort de la racine mène à un vrai dossier: seule la forme
    # du titre l'écarte, pas l'absence de dossier.
    (tmp_path / "0100bde00862a0" / nom).mkdir(parents=True)
    # La Xbox 360 n'a pas de racine ici.
    adaptateurs = {"switch": etat, "x360": None}

    assert presence(login, console, cle, titre, dolphin, adaptateurs) == attendu


def test_un_lien_a_la_place_de_la_sauvegarde_n_en_est_pas_une(tmp_path: Path) -> None:
    """Comme `trouver`: un lien posé par un conteneur n'est jamais suivi."""
    nom = dossier_personnel("alice@example.com")
    assert nom is not None
    vrai = tmp_path / "ailleurs"
    vrai.mkdir()
    (tmp_path / "personal" / "melee-iso").mkdir(parents=True)
    (tmp_path / "personal" / "melee-iso" / nom).symlink_to(vrai)

    assert presence("alice@example.com", "gc", "Melee.iso", None, tmp_path / "personal", {}) == (
        "absente"
    )


@pytest.mark.parametrize("famille", ["gc", "switch"])
def test_un_lien_a_la_place_du_dossier_du_jeu_n_en_est_pas_un(tmp_path: Path, famille: str) -> None:
    """Le lien posé sur le dossier du JEU (`<racine>/<clé>`), pas sur celui de
    la personne: un `lstat` du dossier personnel traverserait le lien sans le
    voir, et la partie d'ailleurs passerait pour la sienne. Le jumeau
    ordinaire, le même dossier sans lien, est présent."""
    nom = dossier_personnel("alice@example.com")
    assert nom is not None
    dolphin, etat = tmp_path / "personal", tmp_path / "switch"
    jeu = dolphin / "melee-iso" if famille == "gc" else etat / "0100bde00862a000"
    ailleurs = tmp_path / "ailleurs"
    (ailleurs / nom).mkdir(parents=True)
    jeu.parent.mkdir(parents=True)
    jeu.symlink_to(ailleurs, target_is_directory=True)

    def lire() -> str:
        return presence(
            "alice@example.com", famille, "Melee.iso", "0100bde00862a000", dolphin, {"switch": etat}
        )

    assert lire() == "absente"

    jeu.unlink()
    (jeu / nom).mkdir(parents=True)
    assert lire() == "presente"


@pytest.mark.parametrize("famille", ["dolphin", "switch"])
def test_trouver_ne_suit_pas_un_lien_a_la_place_du_dossier_du_jeu(
    tmp_path: Path, famille: str
) -> None:
    """Le carnet comme la reprise: un lien posé sur le dossier du JEU
    (`<racine Dolphin>/<clé>` ou `<state>/<titre>`), pas sur celui de la
    personne. `_dossier(<jeu>/joueur-…)` fait un `lstat` qui traverse le lien
    sans le voir: sans la garde du dossier du jeu, la partie d'ailleurs
    serait listée et mesurée comme la sienne (seconde relecture du
    7 décembre 2026). Le jumeau ordinaire, le même dossier sans lien, est
    trouvé."""
    nom = dossier_personnel("alice@example.com")
    assert nom is not None
    dolphin, etat = tmp_path / "personal", tmp_path / "switch"
    jeu = dolphin / "melee-iso" if famille == "dolphin" else etat / "0100bde00862a000"
    ailleurs = tmp_path / "ailleurs"
    (ailleurs / nom).mkdir(parents=True)
    dolphin.mkdir()
    etat.mkdir()
    jeu.symlink_to(ailleurs, target_is_directory=True)

    def lire() -> list[tuple[str, str]]:
        return [
            (une.famille, une.jeu)
            for une in trouver("alice@example.com", dolphin, {"switch": etat})
        ]

    assert lire() == []

    jeu.unlink()
    (jeu / nom).mkdir(parents=True)
    assert lire() == [(famille, jeu.name)]


# ---- Les sauvegardes numérotées (contrats.md §1, §3.1, §3.4) ----

ALICE = "alice@example.com"
PAS_UN_NUMERO = json.loads(
    (
        Path(__file__).resolve().parents[2] / "core/crates/emulator/person-key-vectors.json"
    ).read_text(encoding="utf-8")
)["numerotes"]["pas_un_numero"]


def _sienne(jeu: Path, numero: int, login: str = ALICE) -> Path:
    nom = dossier_personnel(login, numero)
    assert nom is not None
    (jeu / nom).mkdir(parents=True)
    return jeu / nom


@pytest.mark.parametrize("famille", ["dolphin", "switch"])
def test_trouver_liste_chaque_numero_de_la_personne_et_rien_d_autre(
    tmp_path: Path, famille: str
) -> None:
    """Le n°1, le n°3 et le n°42 de la personne, dans le dossier de leur jeu.

    Les jumeaux agissent sur le MÊME dossier de jeu: chaque suffixe que le
    worker n'écrit jamais (`-s1`, `-s100`, `-s01`, `-S2`...), un lien et un
    fichier ordinaire aux noms d'un n°4 et d'un n°5, le n°2 d'une autre
    personne, `history`, `.personal-locks`, et une archive du n°2. Aucun
    n'est une sauvegarde vivante d'Alice.
    """
    dolphin, etat = tmp_path / "personal", tmp_path / "switch"
    jeu = dolphin / "melee-iso" if famille == "dolphin" else etat / "0100bde00862a000"
    for numero in (1, 3, 42):
        _sienne(jeu, numero)
    un = dossier_personnel(ALICE)
    assert un is not None
    for suffixe in PAS_UN_NUMERO:
        (jeu / f"{un}{suffixe}").mkdir()
    ailleurs = tmp_path / "ailleurs"
    ailleurs.mkdir()
    (jeu / f"{un}-s4").symlink_to(ailleurs, target_is_directory=True)
    (jeu / f"{un}-s5").write_bytes(b"pas un dossier")
    _sienne(jeu, 2, "benoit@example.com")
    (jeu / "history" / f"{un}-s2-1796500800000000001").mkdir(parents=True)
    (jeu / ".personal-locks").mkdir()
    (jeu / ".personal-locks" / un).write_bytes(b"")
    etat.mkdir(exist_ok=True)
    dolphin.mkdir(exist_ok=True)

    trouvees = trouver(ALICE, dolphin, {"switch": etat})

    assert sorted((une.famille, une.numero, une.dossier.name) for une in trouvees) == [
        (famille, numero, dossier_personnel(ALICE, numero)) for numero in (1, 3, 42)
    ]
    # Le n°2 de Benoît est le sien, et seulement le sien.
    assert [une.numero for une in trouver("benoit@example.com", dolphin, {"switch": etat})] == [2]


def test_les_numeros_vus_comptent_l_historique_et_les_noms_qui_ne_sont_pas_des_dossiers(
    tmp_path: Path,
) -> None:
    """Un numéro ne sert qu'une fois: le n°4 rangé dans `history` reste vu, et
    le n°6 posé comme un fichier aussi. Un nom d'une autre personne, ou qui
    n'est pas une archive, ne compte pas."""
    jeu = tmp_path / "melee-iso"
    _sienne(jeu, 1)
    _sienne(jeu, 2)
    un = dossier_personnel(ALICE)
    autre = dossier_personnel("benoit@example.com")
    (jeu / "history").mkdir()
    for nom in (f"{un}-s4-1796500800000000001", f"{un}-1763000000000000001"):
        (jeu / "history" / nom).mkdir()
    for nom in (f"{autre}-s9-1", f"{un}-s7-copie", f"{un}-s100-1"):
        (jeu / "history" / nom).mkdir()
    (jeu / f"{un}-s6").write_bytes(b"")

    assert numeros_vus(ALICE, jeu) == {1, 2, 4, 6}
    assert vivantes(ALICE, jeu) == [1, 2]
    assert numero_de_nouvelle_partie(ALICE, jeu) == 7


def test_une_premiere_nouvelle_partie_prend_le_numero_un(tmp_path: Path) -> None:
    """Rien encore: le n°1, que le salon envoie `0`, comme aujourd'hui. Un n°1
    seulement rangé (une « partie neuve » d'avant le 8 décembre 2026) compte:
    la suivante est le n°2."""
    jeu = tmp_path / "melee-iso"
    assert numero_de_nouvelle_partie(ALICE, jeu) == 1
    un = dossier_personnel(ALICE)
    (jeu / "history" / f"{un}-1763000000000000001").mkdir(parents=True)
    assert numero_de_nouvelle_partie(ALICE, jeu) == 2


def test_l_historique_n_est_lu_que_s_il_est_un_vrai_dossier(tmp_path: Path) -> None:
    """Un lien posé à la place de `history` n'est pas suivi; le jumeau, le même
    contenu dans un vrai dossier, compte."""
    jeu = tmp_path / "melee-iso"
    _sienne(jeu, 1)
    un = dossier_personnel(ALICE)
    ailleurs = tmp_path / "ailleurs"
    (ailleurs / f"{un}-s8-1").mkdir(parents=True)
    (jeu / "history").symlink_to(ailleurs, target_is_directory=True)
    assert numeros_vus(ALICE, jeu) == {1}
    (jeu / "history").unlink()
    (jeu / "history" / f"{un}-s8-1").mkdir(parents=True)
    assert numeros_vus(ALICE, jeu) == {1, 8}


@pytest.mark.parametrize("vivantes_avant", [4, 5])
def test_le_plafond_refuse_la_sixieme_et_laisse_passer_la_cinquieme(
    tmp_path: Path, vivantes_avant: int
) -> None:
    jeu = tmp_path / "melee-iso"
    for numero in range(1, vivantes_avant + 1):
        _sienne(jeu, numero)
    if vivantes_avant < PLAFOND:
        assert numero_de_nouvelle_partie(ALICE, jeu) == vivantes_avant + 1
    else:
        with pytest.raises(NouvellePartieRefusee) as refus:
            numero_de_nouvelle_partie(ALICE, jeu)
        assert refus.value.raison == "plafond"


def test_les_archives_ne_comptent_pas_dans_le_plafond(tmp_path: Path) -> None:
    jeu = tmp_path / "melee-iso"
    for numero in range(1, 5):
        _sienne(jeu, numero)
    un = dossier_personnel(ALICE)
    for numero in range(5, 9):
        (jeu / "history" / f"{un}-s{numero}-1").mkdir(parents=True)
    assert numero_de_nouvelle_partie(ALICE, jeu) == 9


def test_apres_le_numero_99_aucune_nouvelle_partie(tmp_path: Path) -> None:
    """Le n°99 vu, même rangé: aucun numéro ne reste. Le jumeau: le n°98 vu
    laisse le n°99."""
    jeu = tmp_path / "melee-iso"
    _sienne(jeu, 1)
    un = dossier_personnel(ALICE)
    (jeu / "history" / f"{un}-s98-1").mkdir(parents=True)
    assert numero_de_nouvelle_partie(ALICE, jeu) == 99
    (jeu / "history" / f"{un}-s99-1").mkdir()
    with pytest.raises(NouvellePartieRefusee) as refus:
        numero_de_nouvelle_partie(ALICE, jeu)
    assert refus.value.raison == "numeros_epuises"


def test_un_dossier_de_jeu_inconnu_refuse_au_lieu_du_numero_un(tmp_path: Path) -> None:
    """Le salon ne compose pas le dossier: il refuse, il ne devine pas `0`, qui
    rangerait le n°1 dans `history`. Une adresse sans clé, elle, joue la partie
    neuve commune: le n°1 part, comme aujourd'hui."""
    with pytest.raises(NouvellePartieRefusee) as refus:
        numero_de_nouvelle_partie(ALICE, None)
    assert refus.value.raison == "dossier_inconnu"
    assert numero_de_nouvelle_partie("...", None) == 1


def test_la_reprise_d_un_numero_suit_son_dossier(tmp_path: Path) -> None:
    dolphin = tmp_path / "personal"
    _sienne(dolphin / "melee-iso", 3)
    assert presence(ALICE, "gc", "Melee.iso", None, dolphin, {}, numero=3) == "presente"
    # Les jumeaux: le n°1 et le n°2 ne sont pas là.
    assert presence(ALICE, "gc", "Melee.iso", None, dolphin, {}) == "absente"
    assert presence(ALICE, "gc", "Melee.iso", None, dolphin, {}, numero=2) == "absente"


# ---- Un dossier qui ne se liste pas (relecture du 8 décembre 2026, défaut 1) ----


def _illisible(dossier: Path) -> Path:
    """Le dossier en mode 0311: on le traverse, on ne le liste pas. La
    précondition est affirmée, sans branche: sous root, le mode ne refuserait
    rien, et l'essai ne prouverait rien."""
    dossier.chmod(0o311)
    with pytest.raises(PermissionError):
        os.listdir(dossier)
    return dossier


@pytest.fixture
def remettre(tmp_path: Path) -> Iterator[None]:
    """Rend chaque dossier lisible à la fin, pour que pytest puisse l'effacer."""
    yield
    for racine, dossiers, _fichiers in os.walk(tmp_path):
        for nom in dossiers:
            (Path(racine) / nom).chmod(0o755)
    tmp_path.chmod(0o755)


@pytest.mark.parametrize("lisible", [True, False], ids=["lisible", "illisible"])
@pytest.mark.usefixtures("remettre")
def test_un_dossier_de_jeu_qui_ne_se_liste_pas_refuse_la_nouvelle_partie(
    tmp_path: Path, lisible: bool
) -> None:
    """La reproduction de la relecture: le n°1 vivant, le dossier du jeu
    traversable mais illisible. Le salon voyait zéro sauvegarde et zéro
    numéro, et envoyait `0`: le worker rangeait le n°1 dans `history`, ce que
    la réponse 1 exclut. Il refuse (`dossier_inconnu`). Le jumeau: le même
    dossier lisible donne le n°2."""
    jeu = tmp_path / "melee-iso"
    _sienne(jeu, 1)
    if lisible:
        assert numero_de_nouvelle_partie(ALICE, jeu) == 2
        return
    _illisible(jeu)
    with pytest.raises(NouvellePartieRefusee) as refus:
        numero_de_nouvelle_partie(ALICE, jeu)
    assert refus.value.raison == "dossier_inconnu"


@pytest.mark.parametrize("lisible", [True, False], ids=["lisible", "illisible"])
@pytest.mark.usefixtures("remettre")
def test_un_dossier_de_jeu_illisible_ne_fait_pas_sauter_le_plafond(
    tmp_path: Path, lisible: bool
) -> None:
    """Cinq vivantes et une archive du n°6: lisible, le plafond refuse;
    illisible, le salon partait sur `0-7`, une sixième vivante."""
    jeu = tmp_path / "melee-iso"
    for numero in range(1, 6):
        _sienne(jeu, numero)
    un = dossier_personnel(ALICE)
    (jeu / "history" / f"{un}-s6-1").mkdir(parents=True)
    if not lisible:
        _illisible(jeu)
    with pytest.raises(NouvellePartieRefusee) as refus:
        numero_de_nouvelle_partie(ALICE, jeu)
    assert refus.value.raison == ("plafond" if lisible else "dossier_inconnu")


@pytest.mark.parametrize("lisible", [True, False], ids=["lisible", "illisible"])
@pytest.mark.usefixtures("remettre")
def test_un_historique_illisible_ne_fait_pas_reprendre_un_numero(
    tmp_path: Path, lisible: bool
) -> None:
    """Le n°1 vivant, le n°4 rangé dans un `history` illisible: le salon
    aurait repris le n°2 alors que le n°4 a déjà servi... et le prochain
    « 5 » aussi. Il refuse. Le jumeau: lisible, le n°5."""
    jeu = tmp_path / "melee-iso"
    _sienne(jeu, 1)
    un = dossier_personnel(ALICE)
    (jeu / "history" / f"{un}-s4-1").mkdir(parents=True)
    if lisible:
        assert numero_de_nouvelle_partie(ALICE, jeu) == 5
        return
    _illisible(jeu / "history")
    with pytest.raises(NouvellePartieRefusee) as refus:
        numero_de_nouvelle_partie(ALICE, jeu)
    assert refus.value.raison == "dossier_inconnu"


@pytest.mark.parametrize(
    ("erreur", "attendu"),
    [
        pytest.param(errno.EIO, "dossier_inconnu", id="EIO"),
        pytest.param(errno.EMFILE, "dossier_inconnu", id="EMFILE"),
        pytest.param(errno.ENOENT, 1, id="ENOENT"),
    ],
)
def test_seule_l_absence_d_un_dossier_compte_comme_vide(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, erreur: int, attendu: object
) -> None:
    """Toute autre erreur que l'absence refuse: une panne de disque (EIO), trop
    de fichiers ouverts (EMFILE). Le jumeau: le dossier disparu entre son
    `lstat` et sa lecture (ENOENT) est un jeu sans sauvegarde, le n°1."""
    jeu = tmp_path / "melee-iso"
    _sienne(jeu, 1)
    vrai = os.listdir

    def listdir(chemin: Path) -> list[str]:
        if Path(chemin) == jeu:
            raise OSError(erreur, os.strerror(erreur), str(chemin))
        return vrai(chemin)

    monkeypatch.setattr(os, "listdir", listdir)
    if attendu == "dossier_inconnu":
        with pytest.raises(NouvellePartieRefusee) as refus:
            numero_de_nouvelle_partie(ALICE, jeu)
        assert refus.value.raison == attendu
    else:
        assert numero_de_nouvelle_partie(ALICE, jeu) == attendu


@pytest.mark.parametrize("famille", ["dolphin", "switch"])
@pytest.mark.usefixtures("remettre")
def test_trouver_strict_refuse_un_dossier_de_jeu_illisible_et_le_carnet_le_saute(
    tmp_path: Path, famille: str
) -> None:
    """`trouver` listait chaque dossier de jeu et prenait un refus pour un
    dossier vide: le n°1 d'un jeu illisible disparaissait de la fiche, qui
    lisait « aucune sauvegarde ». Strict, il lève et nomme la famille; le
    carnet saute ce jeu et garde les autres. Le jumeau: le même jeu lisible
    est listé par les deux."""
    dolphin, etat = tmp_path / "personal", tmp_path / "switch"
    jeu = dolphin / "melee-iso" if famille == "dolphin" else etat / "0100bde00862a000"
    autre = dolphin / "kart-iso" if famille == "dolphin" else etat / "0100152000022000"
    _sienne(jeu, 1)
    _sienne(autre, 2)
    etat.mkdir(exist_ok=True)
    dolphin.mkdir(exist_ok=True)
    tous = sorted(
        (une.jeu, une.numero) for une in trouver(ALICE, dolphin, {"switch": etat}, strict=True)
    )
    assert tous == sorted([(jeu.name, 1), (autre.name, 2)])

    _illisible(jeu)
    with pytest.raises(DossierIllisible) as illisible:
        trouver(ALICE, dolphin, {"switch": etat}, strict=True)
    assert illisible.value.famille == famille
    assert [(une.jeu, une.numero) for une in trouver(ALICE, dolphin, {"switch": etat})] == [
        (autre.name, 2)
    ]


def test_les_empreintes_du_gabarit_ne_suivent_pas_un_lien(tmp_path: Path) -> None:
    """Un lien posé à la place de `bis` dans le gabarit n'est pas suivi: aucune
    empreinte, et chaque fichier de l'emplacement date la sauvegarde, comme
    avant. Le jumeau: le même contenu dans un vrai dossier donne ses
    empreintes. Une console sans gabarit n'en a aucune."""
    ailleurs = tmp_path / "ailleurs"
    (ailleurs / "user").mkdir(parents=True)
    (ailleurs / "user" / "imkvdb.arc").write_bytes(b"index")
    gabarit = tmp_path / "gabarit"
    gabarit.mkdir()
    (gabarit / "bis").symlink_to(ailleurs, target_is_directory=True)
    assert empreintes_du_gabarit("switch", gabarit) == {}
    (gabarit / "bis").unlink()
    shutil.copytree(ailleurs, gabarit / "bis")
    info = (gabarit / "bis/user/imkvdb.arc").stat()
    assert empreintes_du_gabarit("switch", gabarit) == {
        Path("imkvdb.arc"): (info.st_size, info.st_mtime_ns)
    }
    assert empreintes_du_gabarit("x360", gabarit) == {}
    assert empreintes_du_gabarit("switch", None) == {}
