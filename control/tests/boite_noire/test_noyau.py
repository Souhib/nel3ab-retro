"""Les lignes du noyau sur la carte graphique, rangées en épisodes.

Les lignes sont les vraies (`echantillons/noyau_*.jsonl`, tirées de `journalctl
-k -o json` sur lgf, les champs d'identité de la machine retirés, les pid
gardés): le 2 décembre 2026 (RPCS3), le 14 novembre (Eden et deux `ffmpeg`), le
7 novembre (une réinitialisation de la carte entière), et des lignes du noyau
qui ne parlent d'aucun blocage.
"""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nel3ab_control.boite_noire.noyau import (
    CALME,
    Episode,
    Lecteur,
    LigneNoyau,
    attribuer,
    delais,
    en_clair,
    lire_entree,
)

ECHANTILLONS = Path(__file__).parent / "echantillons"


def lignes(nom: str) -> list[LigneNoyau]:
    lues = [
        lire_entree(brute)
        for brute in (ECHANTILLONS / f"noyau_{nom}.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert all(lues), "chaque ligne de l'échantillon se lit"
    return [un for un in lues if un is not None]


def lire_tout(source: list[LigneNoyau], lecteur: Lecteur | None = None) -> list[Episode]:
    """Toutes les lignes, puis le calme: ce qu'un service voit en quelques tours."""
    lecteur = lecteur or Lecteur(delais(""))
    episodes = [episode for ligne in source for episode in lecteur.lire(ligne)]
    return episodes + lecteur.fermer(source[-1].quand + CALME + timedelta(seconds=1))


def a(heure: str) -> datetime:
    return datetime.fromisoformat(heure)


def test_une_entree_du_journal_se_date_par_sa_reception() -> None:
    (premiere, *_) = lignes("2026-12-02")

    assert premiere.quand == a("2026-12-02T12:18:20.484515+00:00")
    assert premiere.message == "amdgpu 0000:06:00.0: Dumping IP State"
    # La réception par journald, sur CLOCK_MONOTONIC, et pas l'horloge du noyau,
    # qui avait 1,89 s de retard ce jour-là.
    assert premiere.recu_s == pytest.approx(1305364.471021)
    assert premiere.curseur is not None and premiere.curseur.startswith("s=")


def test_un_message_en_octets_se_lit_et_une_entree_cassee_est_sautee() -> None:
    octets = json.dumps({"MESSAGE": list(b"amdgpu \xff"), "__REALTIME_TIMESTAMP": "1"})

    lue = lire_entree(octets)
    assert lue is not None and lue.message == "amdgpu �"
    assert lire_entree("pas du json") is None
    assert lire_entree(json.dumps({"MESSAGE": "sans heure"})) is None
    assert lire_entree(json.dumps(["une", "liste"])) is None


def test_le_blocage_du_2_decembre_a_12_18_20() -> None:
    """La première des trois réinitialisations du jour, sous RPCS3."""
    (episode,) = lire_tout(lignes("2026-12-02")[:9])

    assert episode.genre == "blocage"
    assert episode.quand == a("2026-12-02T12:18:20.488096+00:00")
    assert episode.fin == a("2026-12-02T12:18:20.488745+00:00")
    assert (episode.anneau, episode.signale, episode.emis) == ("gfx_0.0.0", 86739877, 86739879)
    assert episode.processus == {
        "nom": "rpcs3",
        "pid": 1941091,
        "fil": "rsx::thread",
        "tid": 1941225,
    }
    assert episode.anneau_reinitialise == "réussie"
    assert episode.carte_reinitialisee is None
    assert episode.recuperee is True
    assert episode.vidage is True
    assert episode.delai_ms == 2000
    assert len(episode.lignes) == 9
    assert episode.lignes[0] == (
        "2026-12-02T12:18:20.484515+00:00 amdgpu 0000:06:00.0: Dumping IP State"
    )


def test_deux_blocages_a_cinq_secondes_d_ecart_sont_deux_episodes() -> None:
    """13:42:38 et 13:42:43: le même rpcs3, le même anneau, deux réinitialisations."""
    source = [un for un in lignes("2026-12-02") if "13:42:" in un.quand.isoformat()]

    premier, second = lire_tout(source)

    assert [premier.quand.isoformat()[11:19], second.quand.isoformat()[11:19]] == [
        "13:42:38",
        "13:42:43",
    ]
    assert premier.processus == second.processus
    assert (premier.signale, second.signale) == (86816487, 86816648)
    assert all(un.recuperee for un in (premier, second))


def test_trois_anneaux_dans_la_meme_milliseconde_ont_chacun_leur_processus() -> None:
    """17:31:22: deux anneaux de calcul de ffmpeg et l'anneau graphique de rpcs3."""
    source = [un for un in lignes("2026-12-02") if un.quand.hour == 17]

    episodes = lire_tout(source)

    assert [(un.anneau, (un.processus or {}).get("nom")) for un in episodes] == [
        ("comp_1.2.0", "ffmpeg"),
        ("gfx_0.0.0", "rpcs3"),
        ("comp_1.3.1", "ffmpeg"),
    ]
    assert [(un.processus or {}).get("fil") for un in episodes] == [
        "ffmpeg:cs0",
        "rsx::thread",
        "ffmpeg",
    ]


def test_le_14_novembre_les_defauts_de_page_ne_prennent_pas_le_processus_du_blocage() -> None:
    """À 14:42:08, deux défauts d'eden-cli tombent dans le vidage du blocage de
    comp_1.0.1: la ligne `Process` qui suit un défaut est celle du défaut, et le
    blocage garde le ffmpeg qui suit sa propre ligne."""
    episodes = lire_tout(lignes("2026-11-14"))

    blocages = [un for un in episodes if un.genre == "blocage"]
    assert [
        (un.quand.isoformat()[11:19], un.anneau, (un.processus or {}).get("nom")) for un in blocages
    ] == [
        ("14:42:04", "gfx_0.1.0", "eden-cli"),
        ("14:42:06", "comp_1.1.1", "ffmpeg"),
        ("14:42:06", "gfx_0.1.0", "eden-cli"),
        ("14:42:08", "gfx_0.1.0", "eden-cli"),
        ("14:42:08", "comp_1.0.1", "ffmpeg"),
        ("14:42:10", "gfx_0.1.0", "eden-cli"),
    ]
    comp = blocages[4]
    assert comp.processus == {"nom": "ffmpeg", "pid": 738261, "fil": "ffmpeg:cs0", "tid": 738274}
    assert comp.vidage is True
    assert all(un.recuperee and un.anneau_reinitialise == "réussie" for un in blocages)
    defauts = [un for un in episodes if un.genre == "défauts de page"]
    assert [(un.quand.isoformat()[11:19], un.defauts) for un in defauts] == [
        (
            "14:42:01",
            [{"nom": "eden-cli", "pid": 732011, "fil": "VulkanWorker", "tid": 732140, "fois": 4}],
        ),
        (
            "14:42:04",
            [{"nom": "eden-cli", "pid": 732011, "fil": "VulkanWorker", "tid": 732140, "fois": 6}],
        ),
        (
            "14:42:08",
            [{"nom": "eden-cli", "pid": 732011, "fil": "VulkanWorker", "tid": 732140, "fois": 2}],
        ),
    ]
    # Les lignes de détail restent avec leur défaut, jamais avec un blocage.
    assert not any("UTCL2" in ligne for un in blocages for ligne in un.lignes)


def test_la_carte_entiere_reinitialisee_le_7_novembre() -> None:
    (episode,) = lire_tout(lignes("2026-11-07"))

    assert episode.anneau == "gfx_0.0.0"
    assert episode.processus is not None and episode.processus["nom"] == "eden-cli"
    assert episode.anneau_reinitialise == "échouée"
    assert episode.carte_reinitialisee == "réussie"
    assert episode.memoire_video_perdue is True
    assert episode.recuperee is True
    # Du blocage à la fin: 1,27 s, la plus longue réinitialisation vue sur lgf.
    assert (episode.fin - episode.quand).total_seconds() == pytest.approx(1.270, abs=0.001)


def _avec_un_defaut_glisse(sans_process: bool) -> list[LigneNoyau]:
    """12:18:20, avec un défaut de page d'eden-cli (14 novembre, 14:42:01) et sa
    ligne `Process` glissés juste après la ligne du blocage, re-datés dans
    l'épisode: deux interruptions du pilote peuvent s'entrelacer."""
    vraies = lignes("2026-12-02")[:9]
    defaut, process_defaut = lignes("2026-11-14")[:2]
    assert "page fault" in defaut.message and "Process eden-cli" in process_defaut.message
    glisse = [
        replace(un, quand=vraies[4].quand + timedelta(microseconds=50 * (rang + 1)))
        for rang, un in enumerate((defaut, process_defaut))
    ]
    suite = [un for un in vraies[5:] if not (sans_process and "Process" in un.message)]
    return vraies[:5] + glisse + suite


def test_un_blocage_sans_ligne_process_n_emprunte_pas_un_autre_processus() -> None:
    """La ligne `Process` du blocage retirée: il n'a pas de processus, et celle du
    défaut de page glissé juste après lui ne devient pas la sienne."""
    episodes = lire_tout(_avec_un_defaut_glisse(sans_process=True))

    (blocage,) = [un for un in episodes if un.genre == "blocage"]
    (defauts,) = [un for un in episodes if un.genre == "défauts de page"]
    assert blocage.processus is None
    assert blocage.recuperee is True
    assert defauts.defauts[0]["nom"] == "eden-cli"
    assert "processus non nommé par le noyau" in en_clair(blocage.vers_journal())


def test_le_jumeau_avec_sa_ligne_process_la_garde() -> None:
    episodes = lire_tout(_avec_un_defaut_glisse(sans_process=False))

    (blocage,) = [un for un in episodes if un.genre == "blocage"]
    assert blocage.processus is not None and blocage.processus["nom"] == "rpcs3"
    assert "processus non nommé" not in en_clair(blocage.vers_journal())


def test_les_lignes_du_noyau_sans_blocage_ne_font_aucun_episode() -> None:
    """Le jumeau négatif: le cache NFS, des manettes virtuelles, et des lignes
    d'amdgpu qui commencent par « ring » ou portent « [drm] » sans blocage."""
    source = lignes("sans_episode")
    assert any(un.message.startswith("amdgpu 0000:06:00.0: ring ") for un in source)
    assert any("[drm]" in un.message for un in source)

    assert lire_tout(source) == []


def test_le_rappel_d_interruption_manquee_n_est_pas_un_episode() -> None:
    """17:30:22, une minute avant les blocages: « Fence fallback timer expired »."""
    rappel = [un for un in lignes("2026-12-02") if "Fence fallback" in un.message]

    assert len(rappel) == 1
    assert lire_tout(rappel) == []


def test_un_blocage_dont_la_fin_n_arrive_pas_se_ferme_au_calme_et_le_dit() -> None:
    source = [un for un in lignes("2026-12-02")[:9] if "wedged" not in un.message]
    lecteur = Lecteur(delais(""))

    assert [e for ligne in source for e in lecteur.lire(ligne)] == []
    assert lecteur.fermer(source[-1].quand + CALME) == [], "pas avant le calme"
    (episode,) = lecteur.fermer(source[-1].quand + CALME + timedelta(milliseconds=1))
    assert episode.recuperee is False
    assert en_clair(episode.vers_journal()).endswith(
        "fin de l'épisode non lue dans le journal du noyau"
    )


def test_un_vidage_sans_blocage_se_dit_au_lieu_de_disparaitre() -> None:
    vidage = lignes("2026-12-02")[:4]

    (episode,) = lire_tout(vidage)

    assert episode.genre == "vidage"
    assert episode.vidage is True
    assert len(episode.lignes) == 4


@pytest.mark.parametrize(
    ("parametre", "anneau", "attendu"),
    [
        ("", "gfx_0.0.0", 2000),
        ("\n", "comp_1.2.0", 2000),
        ("0", "gfx_0.0.0", 2000),
        ("5000", "comp_1.2.0", 5000),
        ("1000,60000,3000,4000", "gfx_0.1.0", 1000),
        ("1000,60000,3000,4000", "comp_1.3.1", 60000),
        ("1000,60000,3000,4000", "sdma0", 3000),
        ("1000,60000,3000,4000", "vcn_enc_0.0", 4000),
        ("-1", "gfx_0.0.0", None),
        ("abc", "gfx_0.0.0", None),
        (None, "gfx_0.0.0", None),
    ],
)
def test_le_delai_du_noyau_se_lit_dans_lockup_timeout(
    parametre: str | None, anneau: str, attendu: int | None
) -> None:
    assert delais(parametre)(anneau) == attendu


# -- qui -------------------------------------------------------------------------

#: Le rpcs3 du 2 décembre à 12:18:20, reçu à 1 305 364,47 s; né une heure avant.
RPCS3 = {
    "pid": 1941091,
    "moteur": "ps3",
    "salle": 1,
    "conteneur": "nel3ab-switch-room-switch-Ab12Cd",
    "naissance_s": 1301000.0,
}
PROCESSUS = {"nom": "rpcs3", "pid": 1941091, "fil": "rsx::thread", "tid": 1941225}
RECU = 1305364.471021


def test_le_moteur_vu_apres_la_ligne_et_ne_avant_elle_est_le_processus_nomme() -> None:
    assert attribuer(PROCESSUS, RECU, [RPCS3], []) == {
        "salle": 1,
        "moteur": "ps3",
        "conteneur": "nel3ab-switch-room-switch-Ab12Cd",
        "preuve": "pid et naissance",
    }


def test_un_pid_repris_par_un_moteur_ne_apres_la_ligne_n_est_pas_le_meme_processus() -> None:
    """Le jumeau: même pid, même nom, mais né après le blocage."""
    repris = {**RPCS3, "naissance_s": RECU + 1.0}

    assert attribuer(PROCESSUS, RECU, [repris], [repris]) == {"salle": None, "hors_salle": True}


def test_un_moteur_sans_naissance_ne_prouve_rien() -> None:
    sans = {key: value for key, value in RPCS3.items() if key != "naissance_s"}

    assert attribuer(PROCESSUS, RECU, [sans], [])["salle"] is None


def test_un_moteur_fini_depuis_se_nomme_avec_sa_preuve_plus_faible() -> None:
    attribue = attribuer(PROCESSUS, RECU, [], [RPCS3])

    assert attribue["salle"] == 1
    assert attribue["preuve"] == "pid et naissance au relevé d'avant, processus fini depuis"


def test_un_processus_d_aucune_salle_est_hors_salle_sous_son_nom() -> None:
    """Le ffmpeg de 17:31:22: dans la liste des transcodages de Jellyfin."""
    ffmpeg = {"nom": "ffmpeg", "pid": 2472970, "fil": "ffmpeg:cs0", "tid": 2473026}
    voisins = {"jellyfin_ffmpeg": [{"pid": 2472970}], "kfd": []}

    attribue = attribuer(ffmpeg, RECU, [RPCS3], [], voisins)

    assert attribue == {"salle": None, "hors_salle": True, "voisin": "Jellyfin"}
    texte = en_clair(
        {
            "genre": "blocage",
            "anneau": "comp_1.2.0",
            "delai_ms": 2000,
            "anneau_reinitialise": "réussie",
            "recuperee": True,
            "processus": {**ffmpeg, **attribue},
        }
    )
    assert texte == (
        "la carte graphique s'est bloquée 2 s (délai du noyau) puis réinitialisée : "
        "ffmpeg (hors salle, Jellyfin), anneau comp_1.2.0"
    )


def test_la_phrase_d_un_blocage_dans_une_salle() -> None:
    (episode,) = lire_tout(lignes("2026-12-02")[:9])
    episode.processus = {**(episode.processus or {}), **attribuer(PROCESSUS, RECU, [RPCS3], [])}

    assert en_clair(episode.vers_journal()) == (
        "la carte graphique s'est bloquée 2 s (délai du noyau) puis réinitialisée : "
        "rpcs3, salle 1, anneau gfx_0.0.0"
    )


def test_la_phrase_de_la_carte_entiere_et_des_defauts_de_page() -> None:
    episodes = lire_tout(lignes("2026-11-07"))
    carte = en_clair(episodes[0].vers_journal())
    defauts = lire_tout([un for un in lignes("2026-11-14") if un.quand.second == 1])

    assert carte == (
        "la carte graphique s'est bloquée 2 s (délai du noyau) ; l'anneau gfx_0.0.0 n'a pas "
        "pu être réinitialisé, la carte entière l'a été (mémoire vidéo perdue) : eden-cli"
    )
    assert en_clair(defauts[0].vers_journal()) == (
        "défauts de page de la carte graphique : eden-cli, 4 fois"
    )


def test_ce_que_le_journal_garde_d_un_episode() -> None:
    (episode,) = lire_tout(lignes("2026-12-02")[:9])

    gardes: dict[str, Any] = episode.vers_journal()

    assert "quand" not in gardes and "recu_s" not in gardes
    assert gardes["fin"] == "2026-12-02T12:18:20.488745+00:00"
    assert gardes["recuperee"] is True
    assert gardes["genre"] == "blocage"
    assert "defauts" not in gardes
    json.dumps(gardes, ensure_ascii=False)


def test_les_heures_sont_en_utc_comme_journalctl() -> None:
    (premiere, *_) = lignes("2026-12-02")

    assert premiere.quand.tzinfo is UTC


def test_le_lecteur_ne_garde_rien_des_episodes_fermes() -> None:
    """Le service tourne des semaines: un épisode fermé, et les lignes d'ancrage
    qui attendaient encore une ligne `Process` (le blocage sans la sienne), ne
    restent pas en mémoire. Lu dans l'état interne: rien d'autre ne le montre."""
    lecteur = Lecteur(delais(""))
    source = [
        un
        for nom in ("2026-11-07", "2026-11-14", "2026-12-02", "sans_episode")
        for un in lignes(nom)
    ]

    episodes = lire_tout(_avec_un_defaut_glisse(sans_process=True), lecteur)
    episodes += lire_tout(sorted(source, key=lambda un: un.quand), lecteur)

    # Le glissé (un blocage, une rafale), le 7 novembre (un), le 14 (six blocages,
    # trois rafales), le 2 décembre (six blocages).
    assert len(episodes) == 2 + 1 + 9 + 6
    assert (lecteur._ancres, lecteur._preambule, lecteur._fautes) == ([], [], [])
    assert lecteur._blocage is None and lecteur._defauts is None
