"""Inscrire un jeu PS4 extrait: la fiche à côté de son dossier, et rien d'autre.

Un jeu PS4 est un dossier (D7): la page de dépôt ne peut pas le recevoir, une
archive de plus de 64 fichiers étant refusée entière (Cuphead en a 543). Une
commande du salon lit son `sce_sys/param.sfo` et écrit la fiche que le worker
lit (D8). Chaque essai pose ses dossiers dans un dossier jetable, avec un
PARAM.SFO fait à la main.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from nel3ab_control.imports.inscrire import COUCHES, inscrire
from nel3ab_control.imports.rangement import Refus
from nel3ab_control.imports.switch_nca import SansCle
from nel3ab_control.imports.traitement import Regles
from tests.imports import fabrique as f

FICHE_PS4 = Path(__file__).resolve().parents[3] / "consoles" / "fiche-ps4.json"

#: Le `sce_sys/param.sfo` de Cuphead, lu le 2 décembre 2026 (extrait).
SFO_CUPHEAD: dict[str, str | int] = {
    "APP_VER": "01.00",
    "CATEGORY": "gd",
    "CONTENT_ID": "UP8062-CUSA20499_00-CUPHEAD000000000",
    "TITLE": "Cuphead",
    "TITLE_ID": "CUSA20499",
    "VERSION": "01.00",
}


def jeu_ps4(
    dossier: Path, champs: dict[str, str | int] | None = None, *, eboot: bool = True
) -> Path:
    """Un dossier de jeu PS4 extrait: sce_sys/param.sfo, sce_sys/icon0.png, eboot.bin."""
    (dossier / "sce_sys").mkdir(parents=True)
    (dossier / "sce_sys" / "param.sfo").write_bytes(f.param_sfo(champs or SFO_CUPHEAD))
    (dossier / "sce_sys" / "icon0.png").write_bytes(f.ICONE)
    if eboot:
        (dossier / "eboot.bin").write_bytes(b"\x7fELF jeu")
    return dossier


@pytest.fixture
def ps4(tmp_path: Path) -> Path:
    (tmp_path / "roms" / "ps4").mkdir(parents=True)
    (tmp_path / "roms" / "ps3").mkdir(parents=True)
    return tmp_path / "roms" / "ps4"


def regles(tmp_path: Path, titres_connus: dict[tuple[str, str], str] | None = None) -> Regles:
    rom_dir = f"{tmp_path / 'roms' / 'ps3'}:{tmp_path / 'roms' / 'ps4'}"
    return Regles(
        rom_dir=rom_dir,
        verrou=tmp_path / "imports" / "rangement.lock",
        budget=0,
        marge=0,
        espace_libre=lambda _chemin: 0,
        outils=None,
        cle_switch=SansCle("aucune clé dans cet essai"),
        titres_connus=titres_connus or {},
    )


def test_un_jeu_ps4_extrait_est_inscrit_avec_sa_fiche_et_son_image(
    ps4: Path, tmp_path: Path
) -> None:
    jeu = jeu_ps4(ps4 / "CUSA20499")

    fait = inscrire(jeu, regles(tmp_path))

    assert (fait.nom, fait.titre, fait.image) == ("Cuphead", "CUSA20499", True)
    assert (ps4 / "CUSA20499.nel3ab.json").read_bytes() == FICHE_PS4.read_bytes()
    assert (ps4 / "CUSA20499.nel3ab.png").read_bytes() == f.ICONE
    assert sorted(p.name for p in ps4.iterdir()) == [
        "CUSA20499",
        "CUSA20499.nel3ab.json",
        "CUSA20499.nel3ab.png",
    ]


def test_le_titre_ps4_perd_ses_marques_comme_celui_d_un_disque_ps3(
    ps4: Path, tmp_path: Path
) -> None:
    """La même règle que l'import PS3 (`titre_affiche`): le TITLE d'un PARAM.SFO
    porte les mêmes signes sur PS4, et la police de la page n'a pas de ™."""
    jeu = jeu_ps4(ps4 / "CUSA20499", {**SFO_CUPHEAD, "TITLE": "Cuphead™ (US)"})

    fait = inscrire(jeu, regles(tmp_path))

    assert fait.nom == "Cuphead"
    assert (ps4 / "CUSA20499.nel3ab.json").read_bytes() == FICHE_PS4.read_bytes()


def test_un_titre_ps4_qui_n_est_qu_une_marque_prend_le_titre(ps4: Path, tmp_path: Path) -> None:
    """Le jumeau: rien de lisible, le TITLE_ID nomme le jeu, jamais « ™ »."""
    jeu = jeu_ps4(ps4 / "CUSA20499", {**SFO_CUPHEAD, "TITLE": "™ ®"})

    fait = inscrire(jeu, regles(tmp_path))

    assert fait.nom == "CUSA20499"
    assert json.loads((ps4 / "CUSA20499.nel3ab.json").read_text())["name"] == "CUSA20499"


def test_la_mise_a_jour_voisine_est_dite_sans_etre_inscrite(ps4: Path, tmp_path: Path) -> None:
    jeu = jeu_ps4(ps4 / "CUSA20499")
    jeu_ps4(
        ps4 / "CUSA20499-UPDATE",
        {**SFO_CUPHEAD, "CATEGORY": "gp", "APP_VER": "01.04"},
    )

    fait = inscrire(jeu, regles(tmp_path))

    assert fait.mise_a_jour == "01.04"
    assert not (ps4 / "CUSA20499-UPDATE.nel3ab.json").exists()


@pytest.mark.parametrize(
    ("nom", "champs", "raison"),
    [
        # La mise à jour, le contenu additionnel: jamais des jeux (D7).
        ("CUSA20499-UPDATE", {**SFO_CUPHEAD, "CATEGORY": "gp"}, "mise à jour"),
        ("CUSA20499-UPDATE", SFO_CUPHEAD, "mise à jour"),
        ("CUPHEADDLC000000", {**SFO_CUPHEAD, "CATEGORY": "ac"}, "catégorie ac"),
        # Un identifiant qui n'a pas la forme d'un titre PS4.
        ("CUSA20499", {**SFO_CUPHEAD, "TITLE_ID": "CUSA2049"}, "TITLE_ID"),
        ("CUSA20499", {**SFO_CUPHEAD, "TITLE_ID": "SLES_549.45"}, "TITLE_ID"),
        ("CUSA20499", {k: v for k, v in SFO_CUPHEAD.items() if k != "TITLE_ID"}, "TITLE_ID"),
    ],
)
def test_ce_qui_n_est_pas_un_jeu_ps4_est_refuse(
    ps4: Path, tmp_path: Path, nom: str, champs: dict[str, str | int], raison: str
) -> None:
    jeu = jeu_ps4(ps4 / nom, champs)

    with pytest.raises(Refus, match=raison):
        inscrire(jeu, regles(tmp_path))
    assert not list(ps4.glob("*.nel3ab.*"))


@pytest.mark.parametrize(
    "nom",
    [
        # Les couches que shadPS4 pose sur un jeu (fs.cpp, v.0.21.0), même quand
        # leur param.sfo dit gd: la règle du worker (switch.rs, `overlay`).
        "CUSA20499-UPDATE",
        "CUSA20499-update",
        "CUSA20499-patch",
        "CUSA20499-PATCH",
        "CUSA20499-mods",
    ],
)
def test_une_couche_de_shadps4_n_est_jamais_inscrite(ps4: Path, tmp_path: Path, nom: str) -> None:
    jeu = jeu_ps4(ps4 / nom)

    with pytest.raises(Refus, match="couche que shadPS4 pose sur un jeu"):
        inscrire(jeu, regles(tmp_path))
    assert not list(ps4.glob("*.nel3ab.*"))


@pytest.mark.parametrize(
    "nom",
    [
        # La règle lit la fin du nom...
        "CUSA20499-UPDATE-copie",
        # ...et seulement sa casse ASCII: U+017F, le s long, devient « S » par str.upper(), pas
        # par to_ascii_lowercase, et le worker liste ce dossier.
        "CUSA20499-mod\u017f",
    ],
)
def test_un_nom_qui_ne_finit_pas_par_une_couche_est_inscrit(
    ps4: Path, tmp_path: Path, nom: str
) -> None:
    jeu = jeu_ps4(ps4 / nom)

    assert inscrire(jeu, regles(tmp_path)).titre == "CUSA20499"
    assert (ps4 / f"{nom}.nel3ab.json").is_file()


def test_les_suffixes_des_couches_sont_ceux_du_worker() -> None:
    """Trois copies de la même règle: celle-ci, celle du worker, celle de la salle
    (moteurs/shadps4/adaptateur.py, tenue au worker par son propre essai)."""
    source = (FICHE_PS4.parents[1] / "core/crates/emulator/src/switch.rs").read_text("utf-8")
    corps = re.search(r"fn overlay\(path: &Path\) -> bool \{(.*?)\n\}", source, re.S)
    assert corps is not None
    (liste,) = re.findall(r"\[([^\]]*)\]", corps.group(1))
    assert tuple(re.findall(r'"([^"]*)"', liste)) == COUCHES


def test_un_voisin_patch_sans_update_est_nomme_avec_le_nom_attendu(
    ps4: Path, tmp_path: Path
) -> None:
    """shadPS4 prend `<jeu>-patch` faute de `<jeu>-UPDATE`; la salle ne monte que
    `-UPDATE` (D8). La commande le dit au lieu de laisser le jeu partir en 1.00."""
    jeu = jeu_ps4(ps4 / "CUSA20499")
    jeu_ps4(ps4 / "CUSA20499-patch", {**SFO_CUPHEAD, "CATEGORY": "gp", "APP_VER": "01.04"})

    fait = inscrire(jeu, regles(tmp_path))

    assert (fait.mise_a_jour, fait.patch) == (None, "CUSA20499-patch")


@pytest.mark.parametrize("voisins", [(), ("CUSA20499-patch", "CUSA20499-UPDATE")])
def test_sans_voisin_patch_ou_avec_une_vraie_mise_a_jour_rien_n_est_dit(
    ps4: Path, tmp_path: Path, voisins: tuple[str, ...]
) -> None:
    jeu = jeu_ps4(ps4 / "CUSA20499")
    for voisin in voisins:
        jeu_ps4(ps4 / voisin, {**SFO_CUPHEAD, "CATEGORY": "gp", "APP_VER": "01.04"})

    fait = inscrire(jeu, regles(tmp_path))

    assert fait.patch is None
    assert fait.mise_a_jour == ("01.04" if voisins else None)


def test_un_dossier_sans_param_sfo_est_refuse(ps4: Path, tmp_path: Path) -> None:
    jeu = jeu_ps4(ps4 / "CUSA20499")
    (jeu / "sce_sys" / "param.sfo").unlink()

    with pytest.raises(Refus, match=r"param\.sfo"):
        inscrire(jeu, regles(tmp_path))
    assert not list(ps4.glob("*.nel3ab.*"))


def test_un_dossier_sans_eboot_est_refuse(ps4: Path, tmp_path: Path) -> None:
    jeu = jeu_ps4(ps4 / "CUSA20499", eboot=False)

    with pytest.raises(Refus, match=r"eboot\.bin"):
        inscrire(jeu, regles(tmp_path))


def test_un_dossier_qui_est_un_lien_est_refuse(ps4: Path, tmp_path: Path) -> None:
    vrai = jeu_ps4(tmp_path / "ailleurs" / "CUSA20499")
    (ps4 / "CUSA20499").symlink_to(vrai)

    with pytest.raises(Refus, match="lien"):
        inscrire(ps4 / "CUSA20499", regles(tmp_path))
    assert not list(ps4.glob("*.nel3ab.*"))


@pytest.mark.parametrize("ou", ["sce_sys/param.sfo", "Media/lien", "sce_sys"])
def test_un_lien_dans_le_dossier_est_refuse(ps4: Path, tmp_path: Path, ou: str) -> None:
    """Le dossier est monté tel quel dans la salle: un lien y mènerait ailleurs."""
    jeu = jeu_ps4(ps4 / "CUSA20499")
    cible = tmp_path / "cible"
    jeu_ps4(cible)
    lien = jeu / ou
    if lien.exists():
        if lien.is_dir():
            os.rename(lien, tmp_path / "mis-de-cote")
        else:
            lien.unlink()
    lien.parent.mkdir(parents=True, exist_ok=True)
    lien.symlink_to(cible / ou if (cible / ou).exists() else cible)

    with pytest.raises(Refus, match="lien"):
        inscrire(jeu, regles(tmp_path))
    assert not list(ps4.glob("*.nel3ab.*"))


def test_un_dossier_hors_du_dossier_ps4_des_jeux_est_refuse(ps4: Path, tmp_path: Path) -> None:
    """Le worker ne liste un jeu en dossier que dans le dossier d'une console qui en a."""
    jeu = jeu_ps4(tmp_path / "roms" / "ps3" / "CUSA20499")

    with pytest.raises(Refus, match="ps4"):
        inscrire(jeu, regles(tmp_path))
    assert not list((tmp_path / "roms" / "ps3").glob("*.nel3ab.*"))


def test_une_fiche_deja_la_n_est_jamais_remplacee(ps4: Path, tmp_path: Path) -> None:
    jeu = jeu_ps4(ps4 / "CUSA20499")
    (ps4 / "CUSA20499.nel3ab.json").write_text("{}")

    with pytest.raises(Refus) as refus:
        inscrire(jeu, regles(tmp_path))
    assert refus.value.etat == "doublon"
    assert (ps4 / "CUSA20499.nel3ab.json").read_text() == "{}"


def test_un_titre_deja_inscrit_est_un_doublon(ps4: Path, tmp_path: Path) -> None:
    """shadPS4 range les parties par titre: deux dossiers du même jeu les partageraient."""
    jeu_ps4(ps4 / "Cuphead")
    (ps4 / "Cuphead.nel3ab.json").write_text(
        json.dumps({"console": "ps4", "name": "Cuphead", "title": "CUSA20499"})
    )
    jeu = jeu_ps4(ps4 / "CUSA20499")

    with pytest.raises(Refus, match="titre CUSA20499"):
        inscrire(jeu, regles(tmp_path))
    assert not (ps4 / "CUSA20499.nel3ab.json").exists()


def test_le_meme_titre_inscrit_pour_la_ps3_ne_bloque_pas(ps4: Path, tmp_path: Path) -> None:
    """Le jumeau: la PS3 partage la forme du titre (D6), pas le jeu."""
    ps3 = tmp_path / "roms" / "ps3"
    (ps3 / "Jeu.iso").write_bytes(b"disque")
    (ps3 / "Jeu.iso.nel3ab.json").write_text(
        json.dumps({"console": "ps3", "name": "Jeu", "title": "CUSA20499"})
    )
    jeu = jeu_ps4(ps4 / "CUSA20499")

    assert inscrire(jeu, regles(tmp_path)).titre == "CUSA20499"


def test_un_titre_au_catalogue_des_salles_est_un_doublon(ps4: Path, tmp_path: Path) -> None:
    jeu = jeu_ps4(ps4 / "CUSA20499")

    with pytest.raises(Refus, match="catalogue des salles"):
        inscrire(jeu, regles(tmp_path, {("ps4", "cusa20499"): "Ailleurs"}))
    assert not (ps4 / "CUSA20499.nel3ab.json").exists()


def test_le_meme_titre_au_catalogue_pour_la_ps3_ne_bloque_pas(ps4: Path, tmp_path: Path) -> None:
    jeu = jeu_ps4(ps4 / "CUSA20499")

    assert inscrire(jeu, regles(tmp_path, {("ps3", "cusa20499"): "Jeu.iso"})).titre == "CUSA20499"


def test_la_commande_inscrit_comme_le_proprietaire_la_lance(
    ps4: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Par `python -m`, dans un processus neuf, avec les réglages de l'environnement."""
    jeu = jeu_ps4(ps4 / "CUSA20499")
    monkeypatch.setenv("NEL3AB_ROM_DIR", f"{tmp_path / 'roms' / 'ps3'}:{ps4}")

    fini = subprocess.run(  # noqa: S603 - le python des essais et un module du dépôt
        [sys.executable, "-m", "nel3ab_control.imports.inscrire", str(jeu)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert fini.returncode == 0, fini.stderr
    assert "CUSA20499" in fini.stdout and "Cuphead" in fini.stdout
    assert (ps4 / "CUSA20499.nel3ab.json").read_bytes() == FICHE_PS4.read_bytes()


def test_la_commande_dit_le_nom_qu_une_mise_a_jour_patch_doit_porter(
    ps4: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jeu = jeu_ps4(ps4 / "CUSA20499")
    jeu_ps4(ps4 / "CUSA20499-patch", {**SFO_CUPHEAD, "CATEGORY": "gp", "APP_VER": "01.04"})
    monkeypatch.setenv("NEL3AB_ROM_DIR", str(ps4))

    fini = subprocess.run(  # noqa: S603 - le python des essais et un module du dépôt
        [sys.executable, "-m", "nel3ab_control.imports.inscrire", str(jeu)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert fini.returncode == 0, fini.stderr
    (ligne,) = [ligne for ligne in fini.stdout.splitlines() if "CUSA20499-patch" in ligne]
    assert "CUSA20499-UPDATE" in ligne and "renomme" in ligne


def test_la_commande_dit_son_refus_et_sort_en_erreur(
    ps4: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jeu = jeu_ps4(ps4 / "CUSA20499-UPDATE", {**SFO_CUPHEAD, "CATEGORY": "gp"})
    monkeypatch.setenv("NEL3AB_ROM_DIR", str(ps4))

    fini = subprocess.run(  # noqa: S603 - le python des essais et un module du dépôt
        [sys.executable, "-m", "nel3ab_control.imports.inscrire", str(jeu)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert fini.returncode == 1
    assert "refusé" in fini.stderr and "mise à jour" in fini.stderr
    assert not list(ps4.glob("*.nel3ab.*"))
