from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

from nel3ab_control.boite_noire.manette_en_attente import (
    AttenteManette,
    Instance,
    SuiviManettes,
    _Sonde,
    alerte_manette,
    manque_la_seconde,
)

MAINTENANT = datetime(2026, 12, 23, 19, 16, tzinfo=UTC)
INSTANCE = Instance(1, "nel3ab-switch-room-switch-Abc123", 42, 24.0)


def appel(minimum: int, maximum: int, reponse: int, millisecondes: int) -> str:
    quand = (MAINTENANT + timedelta(milliseconds=millisecondes)).isoformat()
    return (
        f"{quand} |S| {{Hid}} ServiceHid Start: Stubbed. "
        f"ControllerApplet Arg {minimum} {maximum} 1 0\n"
        f"{quand} |S| {{Hid}} ServiceHid Start: Stubbed. "
        f"ControllerApplet ReturnResult {reponse} 0\n"
    )


def test_la_boite_noire_confirme_la_meme_image_et_le_refus_reitere():
    boucle = appel(2, 2, 1, -200) + appel(2, 2, 1, -50)
    assert manque_la_seconde(boucle, MAINTENANT)
    assert not manque_la_seconde(appel(2, 2, 1, -50), MAINTENANT)
    assert not manque_la_seconde(boucle + appel(2, 2, 2, -10), MAINTENANT)
    assert not manque_la_seconde(boucle + appel(1, 2, 1, -10), MAINTENANT)
    assert not manque_la_seconde(boucle, MAINTENANT + timedelta(seconds=10))

    attente = AttenteManette()
    assert not attente.observer("image A", boucle=True)
    assert not attente.observer("image B", boucle=True)
    assert not attente.observer("image B", boucle=False)
    assert not attente.observer("image B", boucle=True)
    assert attente.observer("image B", boucle=True)
    assert attente.observer(None, boucle=True)
    assert not attente.observer(None, boucle=False)


def test_l_alerte_expire_et_s_e_teint_au_retour_de_la_place(tmp_path: Path):
    etat = tmp_path / "boite"
    salles = tmp_path / "salles"
    places = INSTANCE.places(salles)
    places.parent.mkdir(parents=True)
    assert not alerte_manette(etat, salles, 1, MAINTENANT)
    places.write_text("1\n")
    INSTANCE.publier(etat, MAINTENANT)
    assert alerte_manette(etat, salles, 1, MAINTENANT)
    assert not alerte_manette(etat, salles, 2, MAINTENANT)
    assert not alerte_manette(etat, salles, 1, MAINTENANT + timedelta(seconds=20))
    places.write_text("1\n2\n")
    assert not alerte_manette(etat, salles, 1, MAINTENANT)
    places.unlink()
    assert not alerte_manette(etat, salles, 1, MAINTENANT)


def test_la_salle_signale_un_gel_puis_retire_l_alerte(tmp_path: Path):
    etat = tmp_path / "boite"
    salles = tmp_path / "salles"
    places = INSTANCE.places(salles)
    places.parent.mkdir(parents=True)
    places.write_text("1\n2\n")
    moteurs = [
        {
            "moteur": "switch",
            "salle": 1,
            "conteneur": INSTANCE.conteneur,
            "pid": INSTANCE.pid,
            "naissance_s": INSTANCE.naissance_s,
        }
    ]
    appels = []

    def sonder(conteneur: str, avec_image: bool) -> _Sonde:
        assert conteneur == INSTANCE.conteneur
        appels.append(avec_image)
        return _Sonde(MAINTENANT, True, "course figee" if avec_image else None)

    with ThreadPoolExecutor(max_workers=1) as executeur:
        suivi = SuiviManettes(etat, salles, executeur, sonder)

        def tour() -> list[Instance]:
            alertes = suivi.tour(moteurs)
            executeur.submit(lambda: None).result()
            return alertes

        assert tour() == []
        assert appels == []
        places.write_text("1\n")
        assert tour() == []
        assert tour() == []
        assert not alerte_manette(etat, salles, 1, MAINTENANT)
        assert tour() == [INSTANCE]
        assert alerte_manette(etat, salles, 1, MAINTENANT)
        assert tour() == []
        assert appels == [True, True, False, False]
        places.write_text("1\n2\n")
        assert tour() == []
        assert not (etat / "manette-en-attente-1.json").exists()


def test_la_sonde_ne_suit_pas_un_lien_laisse_par_le_conteneur(tmp_path: Path):
    places = INSTANCE.places(tmp_path)
    places.parent.mkdir(parents=True)
    autre = tmp_path / "autre"
    autre.write_text("1\n")
    places.symlink_to(autre)
    assert not INSTANCE.seule_la_premiere(tmp_path)
