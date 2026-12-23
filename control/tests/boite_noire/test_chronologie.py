"""La chronologie: les moments difficiles d'une salle, et ce qui les accompagnait.

Le rejeu du gel de Smash du 30 novembre 2026 (16:05:55 → 16:06:51, heure de
Paris) part de ses relevés et du journal de sa salle, réduits aux champs lus.
Celui du second gel du 1er décembre 2026 (22:36:58 → 22:37:13) aussi: la salle
y a attendu 502 ms « de disque » sans lire ni écrire un octet.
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
    assert any(
        dit.startswith("la machine a attendu") and "comptés comme disque" in dit for dit in dits
    )
    assert any(dit.startswith("le moteur a moins calculé") for dit in dits)
    # Les jumeaux: ni le processeur, ni la mémoire, ni la carte n'y sont pour rien.
    assert not any(
        dit.startswith(
            ("un fil du jeu", "le conteneur", "la mémoire", "la salle a relu", "la carte")
        )
        for dit in dits
    )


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


def _gels_du_1er_decembre() -> tuple[list[c.Moment], list[dict]]:
    texte = (ECHANTILLONS / "worker_2026-12-01_gel.log").read_text(encoding="utf-8")
    releves = charger(ECHANTILLONS / "releves_2026-12-01_gel.jsonl")
    return c.moments(fenetres_capture(texte), 1), releves


def _a_paris(moment: c.Moment) -> tuple[str, str]:
    return (
        moment.debut.astimezone(PARIS).strftime("%H:%M:%S"),
        moment.fin.astimezone(PARIS).strftime("%H:%M:%S"),
    )


def test_le_premier_gel_du_1er_decembre_est_une_attente_sans_lecture() -> None:
    """La salle a attendu 135 ms comptés comme disque sans lire ni écrire un octet:
    le texte ne dit pas « le disque »."""
    trouves, releves = _gels_du_1er_decembre()

    gel = next(m for m in trouves if _a_paris(m) == ("22:35:52", "22:35:57"))
    dits = c.constats(gel, releves, 160.0, [], [])
    assert (
        "la salle a attendu 135 ms comptés comme disque sans rien lire ni écrire "
        "(une page de mémoire verrouillée ou déplacée se compte ainsi), "
        "fils bloqués : <render dispatc"
    ) in dits


def test_le_second_gel_du_1er_decembre_dit_sa_seule_lecture() -> None:
    """502 ms pour une lecture de 128 Kio et trois écritures, sur un SSD qui
    répondait en une à deux millisecondes. Ces relevés ne portaient ni les pages
    que le noyau déplace ni les autres processus: rien n'en est dit, pas même
    zéro."""
    trouves, releves = _gels_du_1er_decembre()

    gel = next(m for m in trouves if _a_paris(m) == ("22:36:58", "22:37:13"))
    dits = c.constats(gel, releves, 160.0, [], [])
    assert (
        "la salle a attendu 502 ms comptés comme disque, pour 1 lecture (128 Kio), "
        "3 écritures (372 Kio)"
    ) in dits
    assert "la machine a attendu 407 ms comptés comme disque (SSD, NAS ou pages de mémoire)" in dits
    assert not any("le disque" in dit for dit in dits)
    assert not any(dit.startswith(("le noyau", "hors de la salle")) for dit in dits)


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


def _salle(attente: float, lu: float | None, majeurs: int | None = 0) -> dict:
    """Une salle qui a attendu `attente` ms et lu `lu` Kio/s en une lecture par
    seconde, sur le volume LVM et sur le disque (rien: pas relevé)."""
    moteur: dict = {"salle": 1, "disque_attente_ms": {"some": attente}}
    moteur["fils_bloques"] = ["<MainThread>"]
    if lu is not None:
        par = {"lu_kio_s": lu, "ecrit_kio_s": 0.0, "lectures_s": 1.0 if lu else 0.0}
        moteur["disque"] = {"nvme0n1": par, "dm-0": dict(par)}
    if majeurs is not None:
        moteur["memoire"] = {"defauts_majeurs": majeurs}
    return moteur


def test_l_attente_de_la_salle_dit_ce_qu_elle_a_lu_une_seule_fois() -> None:
    """Deux relevés de 2 s à 150 Kio/s: 600 Kio en 4 lectures, pas 1 200 en 8,
    quoique le volume LVM et le disque comptent chacun la même lecture."""
    releves = [_releve(t, moteurs=[_salle(60.0, lu=150.0)]) for t in (12, 14)]
    dits = c.constats(_moment(), releves, None, [], [])

    assert (
        "la salle a attendu 120 ms comptés comme disque, pour 4 lectures (600 Kio), "
        "0 écriture (0 Kio), fils bloqués : <MainThread>"
    ) in dits


def test_l_attente_de_la_salle_dit_ses_defauts_de_page_majeurs() -> None:
    """Un défaut de page majeur lit le disque, même quand `io.stat` n'a encore
    rien compté."""
    releves = [_releve(t, moteurs=[_salle(60.0, lu=0.0, majeurs=t - 11)]) for t in (12, 14)]
    dits = c.constats(_moment(), releves, None, [], [])

    assert (
        "la salle a attendu 120 ms comptés comme disque, pour 0 lecture (0 Kio), "
        "0 écriture (0 Kio), 4 défauts de page lu sur le disque, fils bloqués : <MainThread>"
    ) in dits


def test_l_attente_de_la_salle_sans_rien_lire_le_dit_en_clair() -> None:
    releves = [_releve(t, moteurs=[_salle(60.0, lu=0.0)]) for t in (12, 14)]
    dits = c.constats(_moment(), releves, None, [], [])

    assert (
        "la salle a attendu 120 ms comptés comme disque sans rien lire ni écrire "
        "(une page de mémoire verrouillée ou déplacée se compte ainsi), "
        "fils bloqués : <MainThread>"
    ) in dits


def test_l_attente_de_la_salle_sans_ses_lectures_le_dit() -> None:
    releves = [_releve(t, moteurs=[_salle(60.0, lu=None, majeurs=None)]) for t in (12, 14)]
    dits = c.constats(_moment(), releves, None, [], [])

    assert (
        "la salle a attendu 120 ms comptés comme disque (ses lectures n'étaient pas "
        "relevées), fils bloqués : <MainThread>"
    ) in dits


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

    assert "bloqués dans le noyau : jellyfin (3 fils), qbittorrent (1 fil)" in dits
    assert any(dit.startswith("la machine a attendu 150 ms comptés comme disque") for dit in dits)


def _noyau(t: float, deplacees: int, reveils: int = 1, liberees: int = 0) -> dict:
    vmstat = {"pgmigrate_success": deplacees, "compact_daemon_wake": reveils}
    vmstat["pgsteal_kswapd"] = liberees
    return _releve(t, vmstat=vmstat)


def test_les_pages_deplacees_par_le_noyau_se_disent_au_dela_de_mille() -> None:
    dits = c.constats(_moment(), [_noyau(12, 600), _noyau(14, 600)], None, [], [])

    assert (
        "le noyau a déplacé 1200 pages de mémoire (5 Mio), son compacteur réveillé 2 fois" in dits
    )


def test_sous_mille_pages_deplacees_rien_ne_se_dit() -> None:
    dits = c.constats(_moment(), [_noyau(12, 400), _noyau(14, 500)], None, [], [])
    sans = c.constats(_moment(), [_releve(12, vmstat={"compact_stall": 0})], None, [], [])

    assert not any(dit.startswith("le noyau") for dit in dits + sans)


def test_les_pages_liberees_par_kswapd_se_disent_au_dela_de_mille() -> None:
    assez = [_noyau(12, 0, 0, liberees=700), _noyau(14, 0, 0, liberees=700)]
    peu = [_noyau(12, 0, 0, liberees=400), _noyau(14, 0, 0, liberees=500)]

    assert "le noyau a libéré 1400 pages de mémoire en arrière-plan (kswapd)" in c.constats(
        _moment(), assez, None, [], []
    )
    assert not any("kswapd" in dit for dit in c.constats(_moment(), peu, None, [], []))


def test_un_processus_hors_de_la_salle_se_nomme_par_sa_moyenne() -> None:
    """80 puis 60 % font 70 %; `cron`, 2 %, ne se dit pas; le conteneur suit le nom."""
    releves = [
        _releve(
            12,
            autres=[
                {"nom": "kcompactd0", "cpu_pct": 80.0},
                {"nom": "ffmpeg", "cpu_pct": 45.0, "conteneur": "jellyfin"},
                {"nom": "cron", "cpu_pct": 2.0},
            ],
        ),
        _releve(14, autres=[{"nom": "kcompactd0", "cpu_pct": 60.0}]),
    ]
    dits = c.constats(_moment(), releves, None, [], [])

    assert "hors de la salle : kcompactd0 70 % d'un cœur" in dits


def test_un_releve_sans_le_champ_autres_ne_compte_pas_pour_zero() -> None:
    """Le jumeau: un relevé d'avant le champ ne divise pas la moyenne, mais un
    relevé qui a mesuré « personne » (liste vide) la divise."""
    ancien = [
        _releve(12),
        _releve(14, autres=[{"nom": "ffmpeg", "cpu_pct": 50.0, "conteneur": "jellyfin"}]),
    ]
    vide = [_releve(12, autres=[]), _releve(14, autres=[{"nom": "ffmpeg", "cpu_pct": 50.0}])]

    assert "hors de la salle : ffmpeg (jellyfin) 50 % d'un cœur" in c.constats(
        _moment(), ancien, None, [], []
    )
    assert not any(dit.startswith("hors") for dit in c.constats(_moment(), vide, None, [], []))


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


# -- la carte graphique ----------------------------------------------------------------

#: La phrase que la boîte noire écrit pour le blocage du 2 décembre à 12:18:20.
BLOQUEE = (
    "la carte graphique s'est bloquée 2 s (délai du noyau) puis réinitialisée : "
    "rpcs3, salle 1, anneau gfx_0.0.0"
)


def _blocage(secondes: float, salle: int | None = 1, **champs: object) -> dict:
    processus: dict[str, object] = {"nom": "rpcs3", "pid": 1941091}
    processus.update({"salle": salle} if salle is not None else {"salle": None, "hors_salle": True})
    return {
        "quand": _t(secondes).isoformat(),
        "quoi": "carte graphique",
        "genre": "blocage",
        "delai_ms": 2000,
        "processus": processus,
        "texte": BLOQUEE,
        **champs,
    }


def test_un_blocage_de_la_carte_de_la_salle_accompagne_son_moment() -> None:
    """Le blocage tient l'anneau 2 s AVANT sa ligne: une ligne 1 s après la fin du
    moment le chevauche encore; une ligne 3 s après, non."""
    for secondes, attendu in ((15, True), (21, True), (23, False), (9, False)):
        dits = c.constats(_moment(), [_releve(16), _blocage(secondes)], None, [], [])
        assert (BLOQUEE in dits) is attendu, secondes
        assert ("rien de mesuré n'accompagne ce moment" in dits) is not attendu, secondes


def test_un_blocage_d_une_autre_salle_ne_lui_prete_rien_et_hors_salle_si() -> None:
    autre = c.constats(_moment(), [_releve(16), _blocage(15, salle=2)], None, [], [])
    hors = c.constats(_moment(), [_releve(16), _blocage(15, salle=None)], None, [], [])

    assert BLOQUEE not in autre
    assert BLOQUEE in hors


def test_un_blocage_se_dit_meme_sans_releve_qui_chevauche() -> None:
    dits = c.constats(_moment(), [_blocage(15)], None, [], [])

    assert dits[:2] == [BLOQUEE, "aucun relevé de la boîte noire ne chevauche ce moment"]


def test_un_moment_sans_suivi_du_noyau_le_dit_et_reste_sans_explication() -> None:
    perdu = c.constats(_moment(), [_releve(16, noyau_suivi=False)], None, [], [])
    suivi = c.constats(_moment(), [_releve(16, noyau_suivi=True)], None, [], [])

    assert "le noyau n'était pas suivi : un blocage de la carte n'aurait pas été lu" in perdu
    assert "rien de mesuré n'accompagne ce moment" in perdu
    assert not any(dit.startswith("le noyau") for dit in suivi)


def test_la_carte_graphique_d_une_plage_en_clair() -> None:
    lignes = [
        _blocage(15),
        {"quand": _t(20).isoformat(), "quoi": "noyau perdu", "code": -9, "erreur": None},
        {"quand": _t(40).isoformat(), "quoi": "noyau repris", "sans_perte": True},
        {"quand": _t(50).isoformat(), "quoi": "noyau repris", "sans_perte": False},
        _blocage(500),
        _releve(16),
    ]

    dits = c.carte_graphique(lignes, _t(0), _t(100))

    assert [texte for _, texte in dits] == [
        BLOQUEE,
        "suivi du noyau perdu (code -9) ; un blocage de la carte ne se lit plus jusqu'à la reprise",
        "suivi du noyau repris, sans perte (repris après la dernière ligne lue)",
        "suivi du noyau repris, les lignes du noyau écrites entre-temps ne sont pas lues",
    ]
    assert [quand for quand, _ in dits] == [_t(15), _t(20), _t(40), _t(50)]


def test_la_page_nomme_un_evenement_hors_salle() -> None:
    evenement = c.Evenement(_t(12), None, "la carte graphique s'est bloquée : ffmpeg")
    html = page(
        "Chronologie",
        _t(0),
        _t(60),
        PARIS,
        [_releve(10, gpu={"occupe_pct": 50}), _releve(20, gpu={"occupe_pct": 60})],
        {},
        [],
        [evenement],
    )

    assert "hors salle : la carte graphique s&#x27;est bloquée : ffmpeg" in html


# -- la liaison d'une page, vue du serveur (6 décembre 2026) ----------------------------


def _liaison(place: int, rtt: float, retransmis: float = 0.0, lecteur: float = 0.0) -> dict:
    return {
        "places": [{"salle": 1, "place": place}],
        "rtt_ms": rtt,
        "retransmis_kio_s": retransmis,
        "lecteur_ms": lecteur,
        "livre_mbit_s": 40.0 if rtt < 100 else 6.0,
    }


def test_un_moment_de_page_dit_la_liaison_de_sa_place_et_pas_celle_de_l_autre() -> None:
    page_2 = {
        **_mesure(110, "bbb", 600),
        "vu": {**_mesure(110, "bbb", 600)["vu"], "manette": {"place": 2}},
    }
    (moment,) = c.moments_des_pages([_mesure(110, "aaa", 20), page_2], 1, [])
    assert moment.place == 2
    releves = [
        _releve(t, liaisons=[_liaison(1, 9.0), _liaison(2, 25.0)]) for t in range(0, 100, 2)
    ] + [
        _releve(102, liaisons=[_liaison(1, 9.0), _liaison(2, 180.0, retransmis=50.0, lecteur=340)]),
        _releve(104, liaisons=[_liaison(1, 9.0), _liaison(2, 120.0, retransmis=25.0)]),
    ]

    (dit,) = c.constats_de_liaison(moment, releves)
    assert dit == (
        "liaison de la place 2 vue du serveur : aller-retour TCP jusqu'à 180 ms "
        "(d'habitude 25), 150 Kio retransmis, envoi freiné par la page 340 ms, "
        "débit livré au plus bas 6,0 Mbit/s"
    )
    # Le jumeau: la même page à la place 1 lit la liaison de la place 1.
    moment.place = 1
    (dit,) = c.constats_de_liaison(moment, releves)
    assert "jusqu'à 9 ms" in dit and "0 Kio retransmis" in dit


def test_un_moment_de_la_salle_ou_une_place_inconnue_ne_dit_aucune_liaison() -> None:
    releves = [_releve(12, liaisons=[_liaison(1, 180.0)])]
    assert c.constats_de_liaison(_moment(10, 20), releves) == []
    sans_place = c.Moment(1, _t(10), _t(20), 400, 0, 0, page="page 1")
    assert c.constats_de_liaison(sans_place, releves) == []


def test_une_liaison_non_relevee_n_est_pas_un_zero() -> None:
    """Des relevés sans compteurs (la première lecture d'une connexion) ne disent pas 0."""
    page = {
        **_mesure(110, "bbb", 600),
        "vu": {**_mesure(110, "bbb", 600)["vu"], "manette": {"place": 2}},
    }
    (moment,) = c.moments_des_pages([page], 1, [])
    seul_rtt = {"places": [{"salle": 1, "place": 2}], "rtt_ms": 150.0}
    (dit,) = c.constats_de_liaison(moment, [_releve(104, liaisons=[seul_rtt])])
    assert "Kio retransmis" not in dit and "freiné" not in dit
    # La moitié des relevés seulement: le texte le dit.
    complet = {**seul_rtt, "retransmis_kio_s": 10.0, "lecteur_ms": 100.0}
    (dit,) = c.constats_de_liaison(
        moment, [_releve(102, liaisons=[seul_rtt]), _releve(104, liaisons=[complet])]
    )
    assert "20 Kio retransmis (lu sur 1 relevés sur 2)" in dit


def test_une_liaison_liee_a_deux_places_ne_compte_pour_aucune() -> None:
    """Après un échange de places, l'ancien joueur garde la place 2 une minute."""
    page = {
        **_mesure(110, "bbb", 600),
        "vu": {**_mesure(110, "bbb", 600)["vu"], "manette": {"place": 2}},
    }
    (moment,) = c.moments_des_pages([page], 1, [])
    parti = {
        **_liaison(1, 400.0, retransmis=500.0),
        "places": [{"salle": 1, "place": 1}, {"salle": 1, "place": 2}],
    }
    arrive = _liaison(2, 30.0)
    (dit,) = c.constats_de_liaison(moment, [_releve(104, liaisons=[parti, arrive])])
    assert "jusqu'à 30 ms" in dit and "0 Kio retransmis" in dit


def test_l_habitude_de_la_liaison_vient_de_toute_la_journee() -> None:
    page = {
        **_mesure(110, "bbb", 600),
        "vu": {**_mesure(110, "bbb", 600)["vu"], "manette": {"place": 2}},
    }
    (moment,) = c.moments_des_pages([page], 1, [])
    plage = [_releve(t, liaisons=[_liaison(2, 150.0)]) for t in (102, 104)]
    journee = [_releve(t, liaisons=[_liaison(2, 25.0)]) for t in range(0, 100, 2)] + plage
    (dit,) = c.constats_de_liaison(moment, plage, journee)
    assert "(d'habitude 25)" in dit


def test_un_ancien_trou_ne_se_repete_pas_et_un_ecran_bloque_ne_condamne_pas_la_liaison() -> None:
    ancienne = _mesure(110, "aaa", 1500)
    ancienne["vu"]["écarts"] = {"pire": 25}
    assert c.moments_des_pages([ancienne], 1, []) == []
    locale = _mesure(115, "bbb", 25)
    locale["vu"].update(arrêt=610, écranMax=630, écarts={"pire": 25})
    moments = c.moments_des_pages([locale], 1, [])
    assert len(moments) == 1
    assert moments[0].pire_ms == 610
    assert "liaison" not in str(moments[0].constats)
