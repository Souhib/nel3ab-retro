"""La chronologie: les moments difficiles d'une salle, et ce qui les accompagnait.

Le rejeu du gel de Smash du 30 novembre 2026 (16:05:55 → 16:06:51, heure de
Paris) part de ses relevés et du journal de sa salle, réduits aux champs lus.
Les autres essais construisent les relevés à la main, avec leurs jumeaux: un
seuil non atteint, un relevé qui ne chevauche pas le moment, une page cachée.
"""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from nel3ab_control.boite_noire import chronologie as c
from nel3ab_control.boite_noire.lire import charger, tranches
from nel3ab_control.boite_noire.resume import Fenetre, fenetres_capture
from nel3ab_control.boite_noire.vue import page

ECHANTILLONS = Path(__file__).parent / "echantillons"
PARIS = ZoneInfo("Europe/Paris")
T0 = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)


def _t(secondes: float) -> datetime:
    return T0 + timedelta(seconds=secondes)


def _releve(secondes: float, **champs: object) -> dict:
    return {"quand": _t(secondes).isoformat(), "quoi": "relevé", "intervalle_s": 2.0, **champs}


def _moment(debut: float = 10, fin: float = 20) -> c.Moment:
    return c.Moment(salle=1, debut=_t(debut), fin=_t(fin), pire_ms=400, perdues=50, attendues=600)


# -- le rejeu du 30 novembre 2026 ----------------------------------------------------


def test_le_gel_du_30_novembre_se_retrouve_avec_l_attente_du_disque() -> None:
    texte = (ECHANTILLONS / "worker_2026-11-30_gel.log").read_text(encoding="utf-8")
    releves = charger(ECHANTILLONS / "releves_2026-11-30_gel.jsonl")
    fenetres = fenetres_capture(texte)
    trouves = c.moments(fenetres, 1)

    gel = max(trouves, key=lambda moment: moment.duree_s)
    assert gel.debut.astimezone(PARIS).strftime("%H:%M:%S") == "16:05:55"
    assert gel.fin.astimezone(PARIS).strftime("%H:%M:%S") == "16:06:51"
    assert gel.pire_ms == 1298.9
    dits = c.constats(gel, releves, 177.0, [], c.evenements_worker(texte, 1))
    assert any(dit.startswith("la machine a attendu le disque") for dit in dits)
    assert any(dit.startswith("le moteur a moins calculé") for dit in dits)
    # Les jumeaux: ni le processeur, ni la mémoire, ni la carte n'y sont pour rien.
    assert not any("cœur" in dit or "mémoire" in dit or "carte" in dit for dit in dits)


def test_les_accrocs_d_avant_le_gel_sont_des_chargements() -> None:
    texte = (ECHANTILLONS / "worker_2026-11-30_gel.log").read_text(encoding="utf-8")
    releves = charger(ECHANTILLONS / "releves_2026-11-30_gel.jsonl")
    trouves = c.moments(fenetres_capture(texte), 1)

    avant = [m for m in trouves if m.debut.astimezone(PARIS).strftime("%H:%M") == "16:05"]
    avant = [m for m in avant if m.duree_s < 30]
    assert avant
    for moment in avant:
        dits = c.constats(moment, releves, 177.0, [], [])
        assert any(dit.startswith("le jeu chargeait") for dit in dits)
        assert not any("disque" in dit for dit in dits)


# -- les moments ---------------------------------------------------------------------


def _fenetres(images: list[int], trous: list[float] | None = None) -> list[Fenetre]:
    trous = trous or [17.0] * len(images)
    return [Fenetre(_t(5 * (rang + 1)), nombre, trous[rang]) for rang, nombre in enumerate(images)]


def test_les_fenetres_difficiles_voisines_font_un_seul_moment() -> None:
    trouves = c.moments(_fenetres([300, 300, 200, 150, 300, 300, 300, 300, 100, 300]), 1)

    assert [(m.debut, m.fin) for m in trouves] == [(_t(10), _t(20)), (_t(40), _t(45))]
    assert trouves[0].perdues == 100 + 150
    assert trouves[0].attendues == 600


def test_le_seuil_des_images_et_celui_du_trou() -> None:
    # 286 images sur 300 habituelles passent; 284 non. Un trou de 249 ms passe; 250 non.
    images = [300, 286, 300, 284, 300, 300, 300, 300]
    trous = [17.0, 17.0, 249.0, 17.0, 17.0, 17.0, 250.0, 17.0]
    trouves = c.moments(_fenetres(images, trous), 1)

    assert [m.fin for m in trouves] == [_t(20), _t(35)]


def test_un_moment_juste_apres_un_lancement_est_un_demarrage() -> None:
    fenetres = _fenetres([300, 300, 0, 300])
    avec = c.moments(fenetres, 1, [_t(0)])
    sans = c.moments(fenetres, 1, [_t(-200)])

    assert avec[0].constats == ["démarrage du jeu : il charge, sans images"]
    assert sans[0].constats == []


# -- les pages -----------------------------------------------------------------------


def _mesure(secondes: float, visite: str, pire: int, cachee: int = 0) -> dict:
    return {
        "quand": _t(secondes).isoformat(),
        "quoi": "mesures",
        "visite": visite,
        "login": "quelqu.un@example.com",
        "pseudo": "Clerfayt",
        "salle": {"numéro": 1},
        "vu": {
            "s": 10,
            "page": {"visible": cachee == 0, "cachéeMs": cachee},
            "arrivées": [16, 20, pire],
        },
    }


def test_un_trou_d_une_seule_page_est_sur_sa_liaison_et_ne_la_nomme_pas() -> None:
    pages = [
        _mesure(100, "aaa", 20),
        _mesure(110, "bbb", 600),
        _mesure(120, "bbb", 700),
        _mesure(200, "bbb", 20),
    ]
    trouves = c.moments_des_pages(pages, 1, [])

    assert len(trouves) == 1
    assert trouves[0].page == "page 2"
    assert trouves[0].pire_ms == 700
    texte = json.dumps([trouves[0].constats, trouves[0].page])
    assert "Clerfayt" not in texte and "example.com" not in texte and "bbb" not in texte


def test_une_page_cachee_ou_un_trou_de_la_salle_ne_sont_pas_la_liaison() -> None:
    cachee = c.moments_des_pages([_mesure(110, "aaa", 145656, cachee=9999)], 1, [])
    pendant = c.moments_des_pages([_mesure(18, "aaa", 900)], 1, [_moment(10, 20)])

    assert cachee == []
    assert pendant == []


# -- les constats --------------------------------------------------------------------


def test_l_attente_du_disque_de_la_salle_et_ses_fils_endormis() -> None:
    releves = [
        _releve(
            t,
            moteurs=[
                {"salle": 1, "disque_attente_ms": {"some": 60.0}, "fils_bloques": ["<MainThread>"]}
            ],
        )
        for t in (12, 14)
    ]
    dits = c.constats(_moment(), releves, None, [], [])

    assert "la salle a attendu le disque 120 ms (fils endormis dessus : <MainThread>)" in dits


def test_sous_cent_millisecondes_l_attente_du_disque_ne_se_dit_pas() -> None:
    releves = [
        _releve(t, moteurs=[{"salle": 1, "disque_attente_ms": {"some": 40.0}}]) for t in (12, 14)
    ]

    assert not any("disque" in dit for dit in c.constats(_moment(), releves, None, [], []))


def test_un_releve_qui_ne_chevauche_pas_le_moment_ne_lui_prete_rien() -> None:
    """Le relevé de 23 s couvre 21 à 23 s: le moment finit à 20 s."""
    releves = [
        _releve(12, moteurs=[{"salle": 1}]),
        _releve(23, pression_ms={"io": {"full": 900.0}}, moteurs=[{"salle": 1}]),
    ]
    dits = c.constats(_moment(), releves, None, [], [])

    assert not any("disque" in dit for dit in dits)
    assert "rien de mesuré n'accompagne ce moment" in dits


def test_sans_releve_le_moment_le_dit() -> None:
    assert c.constats(_moment(), [], None, [], []) == [
        "aucun relevé de la boîte noire ne chevauche ce moment"
    ]


def test_qui_dormait_sur_le_disque_par_conteneur() -> None:
    attente = {
        "fils": 4,
        "processus": [
            {"processus": "jellyfin", "conteneur": "jellyfin", "nombre": 3, "fils": []},
            {"processus": "qbittorrent-nox", "conteneur": "qbittorrent", "nombre": 1, "fils": []},
        ],
    }
    releves = [_releve(14, en_attente_disque=attente, pression_ms={"io": {"full": 150.0}})]
    dits = c.constats(_moment(), releves, None, [], [])

    assert "endormis sur le disque : jellyfin (3 fils), qbittorrent (1 fil)" in dits
    assert any(dit.startswith("la machine a attendu le disque, SSD ou NAS, 150 ms") for dit in dits)


def test_le_ssd_et_le_nas_se_disent_au_dela_de_leurs_seuils() -> None:
    lent = _releve(
        14,
        disques={"nvme0n1": {"occupe_pct": 97.0, "lecture_ms": 12.5}},
        nfs={"/mnt/nas": {"aller_retour_ms": 820.0, "delais": 2}},
    )
    calme = _releve(
        14,
        disques={"nvme0n1": {"occupe_pct": 12.0, "lecture_ms": 0.2}},
        nfs={"/mnt/nas": {"aller_retour_ms": 3.0, "delais": 0}},
    )

    dits = c.constats(_moment(), [lent], None, [], [])
    assert "SSD occupé jusqu'à 97 %, une opération jusqu'à 12.5 ms" in dits
    assert "NAS : un aller-retour jusqu'à 820 ms, 2 délai(s) dépassé(s)" in dits
    assert not any(
        "SSD" in dit or "NAS" in dit for dit in c.constats(_moment(), [calme], None, [], [])
    )


def test_le_processeur_la_memoire_la_carte_et_le_jeu() -> None:
    releves = [
        _releve(
            14,
            vmstat={"compact_stall": 12},
            voisins_gpu={"jellyfin_ffmpeg": [{"pid": 3}], "kfd": [{"pid": 9, "nom": "ollama"}]},
            moteurs=[
                {
                    "salle": 1,
                    "cpu_pct": 100.0,
                    "cgroup": {"brides": 2},
                    "fils": [
                        {"nom": "GUI.RenderLoop", "cpu_pct": 90.0, "file_ms_s": 31.0},
                        {"nom": "<ResInflateThre", "cpu_pct": 40.0},
                        {"nom": ".NET Server GC", "cpu_pct": 45.0},
                        {"nom": ".NET Server GC", "cpu_pct": 30.0},
                    ],
                }
            ],
        )
    ]
    dits = c.constats(_moment(), releves, 180.0, [_t(15), _t(99)], [])

    assert "un fil du jeu a attendu un cœur jusqu'à 31 ms par seconde" in dits
    assert "le conteneur de la salle a été bridé 2 fois" in dits
    assert "la mémoire a été réclamée ou compactée 12 fois, ou relue du swap" in dits
    assert "la carte graphique était partagée : ollama (ROCm), un transcodage de Jellyfin" in dits
    assert "le jeu chargeait (fil de décompression à 40 %)" in dits
    assert "le ramasse-miettes .NET tournait à 75 % d'un cœur" in dits
    assert "1 shader(s) compilé(s) pendant le moment (cache Mesa)" in dits
    assert any(dit.startswith("le moteur a moins calculé que d'habitude (100 %") for dit in dits)


def test_un_moteur_a_son_habitude_ne_se_dit_pas_en_attente() -> None:
    releves = [_releve(14, moteurs=[{"salle": 1, "cpu_pct": 150.0}])]

    dits = c.constats(_moment(), releves, 180.0, [], [])
    assert not any("moins calculé" in dit for dit in dits)
    assert "rien de mesuré n'accompagne ce moment" in dits


def test_une_autre_salle_ne_prete_rien_a_celle_du_moment() -> None:
    releves = [_releve(14, moteurs=[{"salle": 2, "disque_attente_ms": {"some": 900.0}}])]

    assert not any("disque" in dit for dit in c.constats(_moment(), releves, None, [], []))


# -- les événements ------------------------------------------------------------------


def test_les_evenements_d_une_salle_sans_dossier_personnel() -> None:
    texte = (
        '2026-11-30T15:00:01.000000+00:00 lgf nel3ab-worker[1]: {"fields": {"message": '
        '"the room\'s library", "games": 21, '
        '"booting": "/home/x/roms/switch/Mario Kart 8 Deluxe.nsp", '
        '"save": "joueur-quelqu-un-example-com"}}\n'
        '2026-11-30T15:00:02.000000+00:00 lgf nel3ab-worker[1]: {"fields": {"message": '
        '"a browser is holding a controller", "port": 2}}\n'
        '2026-11-30T15:00:03.000000+00:00 lgf nel3ab-worker[1]: {"fields": {"message": '
        '"une autre salle joue déjà à la Switch: cette salle reste sur son menu"}}\n'
        "2026-11-30T15:00:04.000000+00:00 lgf systemd[1]: une ligne qui n'est pas du worker\n"
    )
    evenements = c.evenements_worker(texte, 2)

    assert [e.quoi for e in evenements] == [
        "jeu lancé : Mario Kart 8 Deluxe, sauvegarde personnelle",
        "place 2 prise",
        "lancement refusé : la Switch est prise par une autre salle",
    ]
    assert "joueur" not in json.dumps([e.quoi for e in evenements])


def test_le_journal_reel_de_la_salle_donne_ses_places() -> None:
    texte = (ECHANTILLONS / "worker_2026-11-26_salle1.log").read_text(encoding="utf-8")

    quoi = [e.quoi for e in c.evenements_worker(texte, 1)]
    assert "place 1 rendue" in quoi
    assert "place 1 prise" in quoi


# -- les compilations ------------------------------------------------------------------


def test_les_compilations_mesa_se_datent_hors_index_et_marker(tmp_path: Path) -> None:
    cache = tmp_path / "0100" / "mesa" / "mesa_shader_cache_db" / "part0"
    cache.mkdir(parents=True)
    for nom, decalage in (("ab", 15), ("cd", 99), ("index", 15), ("marker", 15)):
        fichier = cache / nom
        fichier.write_bytes(b"x")
        quand = _t(decalage).timestamp()
        os.utime(fichier, (quand, quand))

    assert c.compilations_mesa([tmp_path / "0100" / "mesa"], _t(10), _t(20)) == [_t(15)]


# -- la page et la lecture du jour -------------------------------------------------------


def test_la_page_grise_les_moments_et_echappe_ce_qu_elle_ecrit() -> None:
    releves = [
        _releve(
            t, moteurs=[{"salle": 1, "cpu_pct": 150.0}], disques={"nvme0n1": {"occupe_pct": 9.0}}
        )
        for t in (4, 6, 8, 12, 14)
    ]
    moment = _moment(10, 15)
    moment.constats.append("<script>alert(1)</script>")
    evenement = c.Evenement(_t(12), 1, "jeu lancé : <b>Jeu</b>")
    texte = page(
        "Chronologie",
        _t(0),
        _t(20),
        PARIS,
        releves,
        {1: _fenetres([300, 200])},
        [moment],
        [evenement],
    )

    assert "<script>alert" not in texte and "&lt;script&gt;" in texte
    assert "&lt;b&gt;Jeu&lt;/b&gt;" in texte
    graphiques = texte.count('<section class="graphique">')
    assert texte.count('class="moment"') == graphiques
    # Le jumeau: une série sans valeur (le NAS, la carte) n'a pas de graphique.
    assert "NAS" not in texte and "Carte graphique" not in texte
    assert "SSD occupé" in texte


def test_la_lecture_du_jour_porte_le_disque_et_l_attente_de_la_salle() -> None:
    releves = [
        _releve(
            12,
            disques={"nvme0n1": {"occupe_pct": 40.0, "lecture_ms": 0.5, "ecriture_ms": 3.0}},
            nfs={"/mnt/nas": {"aller_retour_ms": 5.0}},
            moteurs=[{"salle": 1, "disque_attente_ms": {"some": 30.0}}],
        ),
        _releve(14, moteurs=[{"salle": 1, "disque_attente_ms": {"some": 20.0}}]),
    ]
    (entree,) = tranches(releves, [])

    assert entree["disque_pct"] == 40.0
    assert entree["disque_ms"] == 3.0
    assert entree["nas_ms"] == 5.0
    assert entree["salle_disque_ms"] == 50.0
    # Le jumeau: un relevé d'avant le 30 novembre 2026 n'invente aucune de ces clés.
    (ancienne,) = tranches([_releve(12, moteurs=[{"salle": 1, "cpu_pct": 100.0}])], [])
    assert not {"disque_pct", "disque_ms", "nas_ms", "salle_disque_ms"} & set(ancienne)
