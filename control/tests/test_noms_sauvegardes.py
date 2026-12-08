"""Le fichier des noms de sauvegardes: où il vit, comment il se lit et s'écrit.

Les règles d'un nom et les réponses de la route sont essayées par la route
elle-même (`tests/api/test_profil.py`). Ici, ce que la route ne montre pas: le
chemin par défaut n'est jamais ouvert par un essai, un lien ou un tube à sa
place ne se lit pas, une écriture ratée le dit, et le fichier naît en 600
quel que soit le masque du processus.
"""

import json
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import anyio
import httpx
import pytest
from anyio import to_thread
from asgi_lifespan import LifespanManager

from nel3ab_control import noms_sauvegardes
from nel3ab_control.app import create_app
from nel3ab_control.noms_sauvegardes import FichierIllisible, FichierTropGros, NomsSauvegardes
from nel3ab_control.personnes import dossier_personnel, empreinte
from nel3ab_control.settings import Settings
from tests.conftest import PAGE

ALICE = {"Tailscale-User-Login": "alice@example.com", "Tailscale-User-Name": "Alice"}

#: Ce que l'écoute des ouvertures a vu, quand un essai l'a allumée.
_OUVERTS: list[str] | None = None


def _ecoute(evenement: str, arguments: tuple) -> None:
    if _OUVERTS is not None and evenement == "open" and arguments:
        _OUVERTS.append(os.fsdecode(arguments[0]) if isinstance(arguments[0], str | bytes) else "")


#: Posée une fois pour tout le processus (un crochet d'audit ne se retire pas),
#: muette tant qu'aucun essai ne l'allume.
sys.addaudithook(_ecoute)


@pytest.fixture
def ouverts() -> Iterator[list[str]]:
    global _OUVERTS
    _OUVERTS = []
    try:
        yield _OUVERTS
    finally:
        _OUVERTS = None


async def test_le_chemin_par_defaut_n_est_jamais_ouvert(tmp_path: Path, ouverts: list[str]) -> None:
    """Le réglage vient de la fixture automatique (`conftest.isolate_personal_state`),
    même pour des réglages construits sans le nommer: lister et renommer
    n'ouvrent jamais `~/.local/state/nel3ab/sauvegardes-noms.json`. Le jumeau:
    l'écoute voit bien le fichier de l'essai s'ouvrir."""
    settings = Settings(
        state_file=tmp_path / "people.json",
        journal_dir=tmp_path / "sessions",
    )
    defaut = Path.home() / ".local/state/nel3ab/sauvegardes-noms.json"
    assert settings.noms_sauvegardes_file != defaut
    nom = dossier_personnel(ALICE["Tailscale-User-Login"], 2)
    assert nom is not None
    (settings.personal_save_root / "melee-iso" / nom).mkdir(parents=True)
    app = create_app(settings)
    async with (
        LifespanManager(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://salon.test", headers=PAGE
        ) as client,
    ):
        (vue,) = (await client.get("/api/me/sauvegardes?numeros=1", headers=ALICE)).json()
        reponse = await client.put(
            "/api/me/sauvegardes/nom", json={"id": vue["id"], "nom": "Run"}, headers=ALICE
        )
        assert reponse.status_code == 200, reponse.text

    assert str(defaut) not in ouverts
    assert any(chemin.startswith(str(settings.noms_sauvegardes_file)) for chemin in ouverts)
    assert any(".sauvegardes-noms.json." in chemin for chemin in ouverts), "le provisoire"


def test_un_lien_a_la_place_du_fichier_ne_se_lit_pas(tmp_path: Path) -> None:
    """Le salon ne suit pas un lien posé au nom du fichier; le jumeau, le même
    contenu dans un fichier ordinaire, se lit."""
    ailleurs = tmp_path / "ailleurs.json"
    table = {empreinte("alice@example.com"): {"dolphin/melee-iso/2": "Run"}}
    ailleurs.write_bytes(noms_sauvegardes.contenu(table))
    fichier = tmp_path / "noms.json"
    fichier.symlink_to(ailleurs)
    with pytest.raises(FichierIllisible, match="ne s'ouvre pas"):
        noms_sauvegardes.lire(fichier)
    fichier.unlink()
    fichier.write_bytes(ailleurs.read_bytes())
    assert noms_sauvegardes.lire(fichier) == table


def test_un_tube_a_la_place_du_fichier_ne_bloque_pas_le_salon(tmp_path: Path) -> None:
    """Un lecteur qui ouvre un tube nommé attend un écrivain pour toujours."""
    fichier = tmp_path / "noms.json"
    os.mkfifo(fichier)
    vu: list[BaseException] = []

    def lire() -> None:
        try:
            noms_sauvegardes.lire(fichier)
        except FichierIllisible as erreur:
            vu.append(erreur)

    fil = threading.Thread(target=lire, daemon=True)
    fil.start()
    fil.join(5)
    if fil.is_alive():
        os.close(os.open(fichier, os.O_WRONLY | os.O_NONBLOCK))
    assert not fil.is_alive(), "la lecture est restée bloquée sur le tube"
    assert [str(erreur) for erreur in vu] == ["pas un fichier ordinaire"]


def test_le_fichier_nait_en_600_quel_que_soit_le_masque(tmp_path: Path) -> None:
    fichier = tmp_path / "etat" / "noms.json"
    avant = os.umask(0)
    try:
        noms_sauvegardes.ecrire(fichier, {"a" * 64: {"dolphin/melee-iso/2": "Run"}})
    finally:
        os.umask(avant)
    assert fichier.stat().st_mode & 0o777 == 0o600
    assert json.loads(fichier.read_text(encoding="utf-8"))["version"] == 1
    assert [nom.name for nom in fichier.parent.iterdir()] == ["noms.json"], "aucun provisoire"


def test_un_contenu_plus_gros_que_la_borne_ne_s_ecrit_pas(tmp_path: Path) -> None:
    """Écrire ce que la lecture refuserait ferait perdre tous les noms d'un coup."""
    fichier = tmp_path / "noms.json"
    nom = "😀" * 32
    table = {"a" * 64: {f"dolphin/{'x' * 250}{i}/2": nom for i in range(3_000)}}
    with pytest.raises(FichierTropGros):
        noms_sauvegardes.ecrire(fichier, table)
    assert not fichier.exists()


async def test_une_ecriture_ratee_le_dit(tmp_path: Path) -> None:
    """Un dossier en lecture seule: `changer` lève, rien n'est écrit, et le
    fichier d'avant reste. `bindings._write` avale `OSError`; ici, non."""
    dossier = tmp_path / "etat"
    dossier.mkdir()
    fichier = dossier / "noms.json"
    noms_sauvegardes.ecrire(fichier, {})
    avant = fichier.read_bytes()
    dossier.chmod(0o500)
    try:
        with pytest.raises(OSError):
            await NomsSauvegardes(fichier).changer(
                "a" * 64, "dolphin/melee-iso/2", "Run", 2, lambda n: f"Sauvegarde {n}", []
            )
    finally:
        dossier.chmod(0o700)
    assert fichier.read_bytes() == avant


async def test_deux_renommages_simultanes_gardent_les_deux_noms(tmp_path: Path) -> None:
    """Lire, changer, écrire sous un verrou: deux noms donnés au même instant à
    deux sauvegardes ne s'effacent pas l'un l'autre."""
    noms = NomsSauvegardes(tmp_path / "noms.json")
    qui = "a" * 64

    async def nommer(numero: int) -> None:
        await noms.changer(
            qui, f"dolphin/melee-iso/{numero}", f"Nom {numero}", numero, lambda n: f"S {n}", []
        )

    async with anyio.create_task_group() as groupe:
        for numero in range(1, 11):
            groupe.start_soon(nommer, numero)

    assert noms.de(qui) == {f"dolphin/melee-iso/{n}": f"Nom {n}" for n in range(1, 11)}


# ---- Une écriture interrompue (relecture du 8 décembre 2026, défaut 7) ----


def _provisoires(dossier: Path) -> list[str]:
    return sorted(nom.name for nom in dossier.iterdir() if nom.name.startswith(".noms.json."))


@pytest.mark.parametrize(
    ("appel", "erreur"),
    [
        pytest.param("write", KeyboardInterrupt, id="write-interrompu"),
        pytest.param("fsync", OSError, id="fsync-en-erreur"),
        pytest.param("replace", OSError, id="replace-en-erreur"),
    ],
)
def test_une_ecriture_interrompue_ne_laisse_ni_provisoire_ni_fichier_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, appel: str, erreur: type[BaseException]
) -> None:
    """Après la création du provisoire: une interruption (Ctrl+C, l'arrêt du
    salon) ou une erreur du disque retire le provisoire, et le fichier d'avant
    reste. Seul l'échec à la création était essayé (mutant B6 vert)."""
    fichier = tmp_path / "noms.json"
    noms_sauvegardes.ecrire(fichier, {"a" * 64: {"dolphin/melee-iso/2": "Avant"}})
    avant = fichier.read_bytes()
    vrai = getattr(os, appel)
    vus: list[str] = []

    def casse(*args: object, **kwargs: object) -> object:
        vus.append(appel)
        # La précondition: le provisoire existe au moment de l'interruption.
        assert _provisoires(tmp_path) != []
        raise erreur("interrompu")

    monkeypatch.setattr(os, appel, casse)
    with pytest.raises(erreur):
        noms_sauvegardes.ecrire(fichier, {"a" * 64: {"dolphin/melee-iso/2": "Après"}})
    monkeypatch.setattr(os, appel, vrai)
    assert vus == [appel]
    assert _provisoires(tmp_path) == []
    assert fichier.read_bytes() == avant


#: L'enfant qui écrit le fichier des noms et que l'essai tue entre la
#: création du provisoire et `os.replace`, comme un SIGKILL du salon.
ENFANT = """
import os, sys, time
from pathlib import Path
from nel3ab_control import noms_sauvegardes

def attendre(*_args):
    print("pret", flush=True)
    time.sleep(60)

os.replace = attendre
noms_sauvegardes.ecrire(Path(sys.argv[1]), {"a" * 64: {"dolphin/melee-iso/2": "Tué"}})
"""


def _tuer_pendant_l_ecriture(script: Path, fichier: Path) -> None:
    """Lance l'enfant, attend qu'il tienne son provisoire, et le tue (SIGKILL)."""
    enfant = subprocess.Popen(  # noqa: S603 - l'interpréteur de l'essai, un script de l'essai
        [sys.executable, str(script), str(fichier)],
        stdout=subprocess.PIPE,
        cwd=Path(__file__).resolve().parents[1],
    )
    try:
        assert enfant.stdout is not None
        assert enfant.stdout.readline() == b"pret\n"
    finally:
        enfant.send_signal(signal.SIGKILL)
        enfant.wait(10)


async def test_un_provisoire_laisse_par_un_salon_tue_est_retire_au_depart(
    tmp_path: Path,
) -> None:
    """Un SIGKILL entre la création du provisoire et `os.replace` le laissait
    pour toujours: rien ne le retirait. Le salon le retire à son départ.
    Les jumeaux restent: un fichier qui n'a pas la forme du provisoire, un
    dossier et un lien qui l'ont."""
    etat = tmp_path / "etat"
    etat.mkdir()
    fichier = etat / "sauvegardes-noms.json"
    script = tmp_path / "enfant.py"
    script.write_text(ENFANT, encoding="utf-8")
    await to_thread.run_sync(_tuer_pendant_l_ecriture, script, fichier)
    laisses = [nom.name for nom in etat.iterdir() if nom.name.startswith(".sauvegardes-noms.json.")]
    assert len(laisses) == 1, laisses
    (etat / ".sauvegardes-noms.json.bak").write_text("garde")
    (etat / ".sauvegardes-noms.json.0123456789ab").mkdir()
    ailleurs = tmp_path / "ailleurs"
    ailleurs.write_text("cible")
    (etat / ".sauvegardes-noms.json.ba9876543210").symlink_to(ailleurs)

    settings = Settings(
        state_file=tmp_path / "people.json",
        journal_dir=tmp_path / "sessions",
        noms_sauvegardes_file=fichier,
    )
    async with LifespanManager(create_app(settings)):
        pass

    assert sorted(nom.name for nom in etat.iterdir()) == [
        ".sauvegardes-noms.json.0123456789ab",
        ".sauvegardes-noms.json.ba9876543210",
        ".sauvegardes-noms.json.bak",
    ]
    assert ailleurs.read_text() == "cible"
