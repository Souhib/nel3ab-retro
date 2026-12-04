"""Le manifeste des consoles, et chaque liste du plan de contrôle qui en dépend.

Le salon et la boîte noire LISENT le manifeste: ajouter une console au fichier
l'ajoute à leurs listes, et ces essais le vérifient en lisant un faux manifeste.
Ce qui reste écrit à la main ici, les guides par console, le réglage du perf
roulant et l'unité systemd, est comparé au fichier, pour qu'une divergence se
voie dans la porte et non pendant une soirée.
"""

import json
import re
from pathlib import Path, PurePosixPath

import pytest

from nel3ab_control.api.controllers.profil import console_vue
from nel3ab_control.api.schemas.room import GameGuide
from nel3ab_control.api.ws.handlers import allowed_devices
from nel3ab_control.boite_noire import capture, releve
from nel3ab_control.consoles import CONSOLES, MANIFESTE, ManifesteInvalideError, lire
from nel3ab_control.game_controls import GUIDES_BY_CONSOLE
from nel3ab_control.settings import Settings

DEPOT = MANIFESTE.parents[1]


def faux(tmp_path: Path, change) -> Path:
    """Le vrai manifeste, modifié par `change`, écrit dans un dossier jetable."""
    brut = json.loads(MANIFESTE.read_text(encoding="utf-8"))
    change(brut)
    chemin = tmp_path / "consoles.json"
    chemin.write_text(json.dumps(brut), encoding="utf-8")
    return chemin


def une_console(brut: dict, **champs: object) -> None:
    """Ajoute une fausse console, copiée sur la Switch, avec ces champs changés."""
    copie = json.loads(json.dumps(brut["consoles"][2]))
    copie.update({"code": "fake", "folder": "fake", "lock": None})
    copie.update(champs)
    brut["consoles"].append(copie)


def test_the_manifest_describes_the_four_consoles_the_xbox_360_and_the_playstations() -> None:
    """Les PlayStation sont AJOUTÉES après la Xbox 360 (D1 du 2 décembre 2026): les
    jumeaux qui copient une console par sa place (`une_console`, les refus sur
    `engines[2]`) gardent leur sens."""
    assert [one.code for one in CONSOLES.consoles] == [
        "gc",
        "wii",
        "switch",
        "switch2",
        "x360",
        "ps2",
        "ps3",
        "ps4",
    ]
    assert [one.name for one in CONSOLES.engines][4:] == ["pcsx2", "rpcs3", "shadps4"]
    for code, moteur in (("ps2", "pcsx2"), ("ps3", "rpcs3"), ("ps4", "shadps4")):
        console = CONSOLES.console(code)
        assert console is not None
        assert (console.engine, console.form, console.input, console.players) == (
            moteur,
            "external",
            "pro",
            4,
        )
        assert (console.lock, console.registration, console.folder) == (None, "sidecar", code)
    x360 = CONSOLES.console("x360")
    assert x360 is not None
    assert (x360.engine, x360.form, x360.input, x360.players) == ("xenia", "external", "pro", 4)
    assert (x360.media, x360.folder, x360.extensions) == ("disc", "xbox360", ("iso",))
    assert x360.playable and not x360.experimental
    assert CONSOLES.console("?") is None, "« ? » est un disque muet, pas une console"


def test_the_experimental_mark_follows_the_manifest() -> None:
    """La Xbox 360 perd la mention « expérimental » le 22 novembre 2026, à la
    demande du propriétaire, après une partie de Sonic de douze minutes et demie
    sans gel sous X11. Les trois PlayStation la reçoivent le 2 décembre 2026 (D3)
    et la perdent le 4, à la demande du propriétaire, après la preuve du labo et
    celle d'une vraie salle du 3 décembre. La Switch 2 la garde: le jumeau qui
    prouve que le salon lit encore le drapeau, au lieu de le laisser à faux pour
    tout le monde."""
    assert [one.code for one in CONSOLES.consoles if one.experimental] == ["switch2"]
    # Le carnet de jeu la reçoit du salon, telle que le manifeste la dit.
    assert [console_vue(code).experimental for code in ("x360", "ps2", "ps3", "ps4")] == [
        False,
        False,
        False,
        False,
    ]
    assert console_vue("switch2").experimental
    assert not console_vue("?").experimental


def test_the_black_box_knows_the_same_processes_as_before() -> None:
    """Le comportement d'avant, épinglé: retirer `eden-cli` du manifeste refait
    exactement l'oubli du 7 novembre 2026, et doit faire échouer ceci."""
    assert releve.MOTEURS == {
        "Ryujinx": "switch",
        "dolphin-emu-nog": "dolphin",
        "eden-cli": "switch2",
        "xenia_edge": "x360",
        "pcsx2-qt": "ps2",
        "rpcs3": "ps3",
        # Les deux noms de shadPS4: avant le renommage de son fil principal,
        # puis pendant la partie (relevés de l'essai Cuphead du 2 décembre 2026).
        "shadps4": "ps4",
        "shadPS4:Main": "ps4",
    }
    assert CONSOLES.processes() == releve.MOTEURS


def test_every_playable_console_is_seen_by_the_black_box() -> None:
    """Le garde entre couches: une console qu'on lance doit avoir un processus
    que la boîte noire reconnaît, sinon ses parties sont relevées au repos."""
    roles = set(releve.MOTEURS.values())
    for console in CONSOLES.consoles:
        if console.playable:
            assert CONSOLES.engine(console.engine).role in roles, console.code


def test_only_adapter_consoles_have_a_screen_to_grab() -> None:
    assert {"switch", "switch2"} <= CONSOLES.roles_with_a_screen()
    assert "dolphin" not in CONSOLES.roles_with_a_screen()
    # La capture lit bien cette liste, et pas une copie.
    assert "CONSOLES.roles_with_a_screen()" in Path(capture.__file__).read_text(encoding="utf-8")


def test_a_preparation_accepts_exactly_the_playable_consoles(tmp_path: Path) -> None:
    # La PS2 depuis le 3 décembre 2026: Budokai Tenkaichi 3 joué à deux au labo.
    assert CONSOLES.preparable() == {
        "gc",
        "wii",
        "switch",
        "switch2",
        "x360",
        "ps2",
        "ps3",
        "ps4",
    }
    assert "?" not in CONSOLES.preparable()

    # Le jumeau: toutes les consoles du manifeste sont jouables, mais la liste suit
    # la valeur et pas la présence. La PS2 remise à faux sort de la préparation.
    def fermer_la_ps2(brut: dict) -> None:
        next(one for one in brut["consoles"] if one["code"] == "ps2")["playable"] = False

    sans = lire(faux(tmp_path, fermer_la_ps2))
    assert sans.preparable() == CONSOLES.preparable() - {"ps2"}


@pytest.mark.parametrize(
    "console, guide, expected",
    [
        ("gc", None, [0]),
        ("wii", None, [1, 0, 2, 3]),
        ("switch", None, [4]),
        ("switch2", None, [4]),
        ("ps3", None, [4]),
        ("ps4", None, [4]),
        # Un guide restreint la Wii, et ne change rien à une console à un seul appareil.
        ("wii", [3], [3]),
        ("gc", [1], [0]),
        ("switch", [0], [4]),
        # Un code inconnu ne reçoit plus les appareils de la Wii.
        ("nes", None, []),
    ],
)
def test_the_devices_offered_come_from_the_manifest(
    console: str, guide: list[int] | None, expected: list[int]
) -> None:
    described = (
        GameGuide(allowed=guide, source="", note="", actions={}) if guide is not None else None
    )
    assert allowed_devices(console, described) == expected


def test_only_a_one_player_console_prepares_alone() -> None:
    assert [one.code for one in CONSOLES.consoles if CONSOLES.solo(one.code)] == ["switch2"]
    assert not CONSOLES.solo("?")


def test_only_the_switch_family_takes_the_switch_place() -> None:
    assert {one.code for one in CONSOLES.consoles if CONSOLES.lock(one.code) == "switch"} == {
        "switch",
        "switch2",
    }


def test_every_guide_table_names_a_console_of_the_manifest() -> None:
    assert set(GUIDES_BY_CONSOLE) <= {one.code for one in CONSOLES.consoles}


def test_the_rolling_profiler_exceptions_name_known_roles() -> None:
    sauf = Settings.model_fields["boite_noire_roulant_sauf"].default
    assert set(sauf) <= CONSOLES.roles()


def unit_environment() -> dict[str, str]:
    """Les variables de l'unité des salles, telles que le dépôt la porte."""
    unite = (DEPOT / "deploy" / "nel3ab-worker@.service").read_text(encoding="utf-8")
    found = {}
    for ligne in unite.splitlines():
        prise = re.fullmatch(r'Environment="?([A-Z0-9_]+)=(.*?)"?', ligne.strip())
        if prise:
            found[prise.group(1)] = prise.group(2)
    return found


def test_the_room_unit_scans_the_folder_of_every_playable_console() -> None:
    """L'unité énumère ses dossiers à la main. Ce garde la tient au manifeste:
    une console rendue jouable sans son dossier dans l'unité n'aurait aucun jeu."""
    dossiers = [Path(it).name for it in unit_environment()["NEL3AB_ROM_DIR"].split(":")]
    assert dossiers == [one.folder for one in CONSOLES.consoles if one.playable]


def test_the_room_unit_configures_every_playable_adapter() -> None:
    environment = unit_environment()
    for console in CONSOLES.consoles:
        if console.playable and console.form == "external":
            assert console.config_env in environment, console.code
    # Rendue jouable le 21 novembre 2026: son adaptateur a sa configuration.
    assert "NEL3AB_XBOX360_CONFIG" in environment
    # Les trois PlayStation: le salon lit aussi la configuration de chaque
    # adaptateur du manifeste pour trouver ses sauvegardes (`test_unite_salon.py`).
    # La PS2 avait la sienne avant d'être jouable, le 3 décembre 2026.
    for variable in ("NEL3AB_PS2_CONFIG", "NEL3AB_PS3_CONFIG", "NEL3AB_PS4_CONFIG"):
        assert variable in environment, variable


def processus_des_fiches(moteurs: Path) -> dict[str, str]:
    """Le processus que chaque fiche moteur lance: le nom de son exécutable, quinze
    caractères au plus, comme /proc/<pid>/comm (moteurs/socle/fiche.py)."""
    return {
        chemin.parent.name: PurePosixPath(
            json.loads(chemin.read_text(encoding="utf-8"))["executable"]
        ).name[:15]
        for chemin in moteurs.glob("*/moteur.json")
    }


def ecarts_fiches(moteurs: Path) -> list[str]:
    lances = processus_des_fiches(moteurs)
    ecarts = []
    for console in CONSOLES.consoles:
        if console.form != "external" or not console.playable:
            continue
        connus = CONSOLES.engine(console.engine).processes
        if lances.get(console.engine) not in connus:
            ecarts.append(f"{console.engine}: lance {lances.get(console.engine)}, connus {connus}")
    return ecarts


def test_every_engine_card_launches_a_process_the_black_box_knows() -> None:
    """La troisième copie du nom de l'exécutable, après le manifeste et le lanceur:
    la fiche du moteur. Le garde du 7 novembre 2026 (eden-cli oublié) la couvre aussi."""
    assert ecarts_fiches(DEPOT / "moteurs") == []
    # Les fiches des moteurs PlayStation sont écrites par la couche des moteurs
    # (moteurs/pcsx2, moteurs/rpcs3, moteurs/shadps4): la fiche de shadPS4 lance
    # usr/bin/shadps4, l'un de ses deux noms de processus.
    assert set(processus_des_fiches(DEPOT / "moteurs")) == {
        "ryubing",
        "eden",
        "xenia",
        "pcsx2",
        "rpcs3",
        "shadps4",
    }


def test_a_card_whose_executable_was_renamed_is_named(tmp_path: Path) -> None:
    for chemin in (DEPOT / "moteurs").glob("*/moteur.json"):
        cible = tmp_path / chemin.parent.name / "moteur.json"
        cible.parent.mkdir()
        brut = json.loads(chemin.read_text(encoding="utf-8"))
        if chemin.parent.name == "eden":
            brut["executable"] = "usr/bin/eden"
        cible.write_text(json.dumps(brut), encoding="utf-8")
    assert ecarts_fiches(tmp_path) == ["eden: lance eden, connus ('eden-cli',)"]


def test_a_console_added_to_the_manifest_reaches_every_derived_list(tmp_path: Path) -> None:
    """Le salon LIT le manifeste: une console ajoutée au fichier seul y apparaît."""
    chemin = faux(
        tmp_path,
        lambda brut: (
            brut["engines"].append({"name": "fakeemu", "role": "fake", "processes": ["fakeemu"]}),
            une_console(brut, engine="fakeemu", players=1),
        ),
    )
    lu = lire(chemin)
    assert "fake" in lu.preparable()
    assert lu.processes()["fakeemu"] == "fake"
    assert "fake" in lu.roles_with_a_screen()
    assert lu.solo("fake")
    assert lu.devices("fake") == (4,)


@pytest.mark.parametrize(
    "change, reason",
    [
        (lambda brut: brut.update(version=2), "seule la version 1"),
        (lambda brut: brut["consoles"].append(brut["consoles"][0]), "console en double"),
        (lambda brut: une_console(brut, engine="absent"), "moteur inconnu"),
        (lambda brut: une_console(brut, code="?"), "disque muet"),
        (lambda brut: une_console(brut, players=5), "players"),
        (lambda brut: une_console(brut, devices=[0]), "appareil 4"),
        (lambda brut: une_console(brut, input="snes"), "input"),
        (lambda brut: une_console(brut, extensions=["NES"]), "minuscules"),
        # Un jeu en dossier (D7): seule une console qui liste « folder » en a,
        # et seulement par fiche. Sans extension ni dossier, rien ne serait un jeu.
        (lambda brut: une_console(brut, extensions=[]), "ni extension ni dossier"),
        (lambda brut: une_console(brut, extensions=[], containers=["god"]), "ni extension"),
        (
            lambda brut: une_console(
                brut, containers=["folder"], registration="dolphin-header", input="dolphin"
            ),
            "fiche",
        ),
        (lambda brut: une_console(brut, containers=["zip"]), "containers"),
        (lambda brut: une_console(brut, containers="folder"), "containers"),
        (lambda brut: une_console(brut, containers=["folder", "folder"]), "containers"),
        (lambda brut: brut["engines"][2].update(processes=["eden-cli-trop-long"]), "15"),
        # La leçon du 7 novembre: une console jouable sans processus connu.
        (lambda brut: brut["engines"][2].update(processes=[]), "aucun processus"),
        (lambda brut: brut["engines"][3].update(processes=[]), "aucun processus"),
    ],
)
def test_a_manifest_that_no_layer_could_serve_is_refused(
    tmp_path: Path, change, reason: str
) -> None:
    with pytest.raises(ManifesteInvalideError, match=reason):
        lire(faux(tmp_path, change))


def test_only_the_playstation_4_keeps_its_games_in_folders() -> None:
    """Le jumeau qui accepte: le vrai manifeste se lit, et seule la PS4 liste « folder »."""
    assert [one.code for one in CONSOLES.consoles if "folder" in one.containers] == ["ps4"]
    ps4 = CONSOLES.console("ps4")
    assert ps4 is not None
    assert (ps4.extensions, ps4.containers, ps4.registration) == ((), ("folder",), "sidecar")
    assert ps4.jeux_en_dossier
    # La Xbox 360 décrit ses GOD sans que rien ne les lise, et garde son extension.
    x360 = CONSOLES.console("x360")
    assert x360 is not None
    assert (x360.containers, x360.jeux_en_dossier) == (("god",), False)
    gc = CONSOLES.console("gc")
    assert gc is not None
    assert (gc.containers, gc.jeux_en_dossier) == ((), False)


def test_a_folder_console_without_extensions_reads(tmp_path: Path) -> None:
    """Une console de plus, faite comme la PS4: lue, et ses jeux sont des dossiers."""
    lu = lire(
        faux(
            tmp_path,
            lambda brut: une_console(brut, extensions=[], containers=["folder"]),
        )
    )
    fausse = lu.console("fake")
    assert fausse is not None
    assert fausse.jeux_en_dossier and fausse.extensions == ()
