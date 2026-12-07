"""Les racines des sauvegardes d'adaptateur, dérivées du manifeste et non recopiées.

Le carnet de jeu (`tests/api/test_profil.py`) prouve le parcours sur de vrais
dossiers. Ici, le lien entre les trois listes qui doivent s'accorder: les
consoles externes du manifeste, le sous-arbre de leur partie (`PARTIE`) et le
réglage qui nomme leur configuration. La Xbox 360 manquait aux deux dernières
jusqu'au 22 novembre 2026, et rien ne le disait.
"""

import dataclasses
import importlib
import json
from pathlib import Path

import pytest

from nel3ab_control.consoles import CONSOLES
from nel3ab_control.personnes import dossier_personnel
from nel3ab_control.sauvegardes import PARTIE, presence, racines, trouver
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
