"""Une préparation appartient aux attributions présentes, pas à quatre noms."""

import pytest

from nel3ab_control.api.controllers.preparation import ATTENTE_SANS, Participant, Preparation


def waiting() -> Preparation:
    return Preparation(
        game=2,
        save=0,
        starter="one",
        allowed=[1, 0],
        players=[
            Participant(port=1, claim="one", name="Souhib"),
            Participant(port=2, claim="two", name="Yassine"),
        ],
    )


def horloge_posee(p: Preparation) -> float:
    """Pose l'horloge d'une préparation sur une valeur qui piège les flottants.

    À 1 011,32 s, (1 011,32 + 20) - 1 011,32 vaut 19,99999999998 : un essai qui
    lance à 20 s pile sur l'horloge de la machine lit « Attends encore 1 s »
    quand la CI tombe sur une telle valeur (3 décembre 2026). Posée, l'horloge
    rend ce piège certain au lieu de rare ; les essais lancent donc 1 ms après
    le délai. Les arrivées des joueurs précèdent l'ouverture, comme dans une
    vraie préparation. Rend l'instant d'ouverture.
    """
    p._ouverte = 1011.3221473269097
    for joueur in p.players:
        joueur._arrivee = p._ouverte - 1
    return p.ouverte_a


def test_each_player_can_choose_a_different_device() -> None:
    p = waiting()
    p.choose("one", 0, True)
    with pytest.raises(ValueError, match="Chaque joueur"):
        p.launch("one")
    p.choose("two", 1, True)
    assert p.launch("one") == [0, 1, 1, 1]
    with pytest.raises(ValueError, match="qui prépare"):
        p.launch("two")


def test_a_spectator_cannot_confirm_somebody_else() -> None:
    p = waiting()
    with pytest.raises(ValueError, match="Prends une place"):
        p.choose("spectator", 0, True)
    assert not any(player.ready for player in p.players)


def test_an_incompatible_device_is_refused() -> None:
    p = waiting()
    with pytest.raises(ValueError, match="pas proposée"):
        p.choose("one", 2, True)
    assert p.players[0].pad is None
    p.choose("one", 1, True)
    assert p.players[0].ready


def test_returning_to_the_same_port_requires_a_new_confirmation() -> None:
    p = waiting()
    p.choose("one", 0, True)
    p.choose("two", 1, True)
    assert p.synchronise([(1, "one", "Souhib"), (2, "three", "Vincent")])
    assert p.players[0].ready
    assert not p.players[1].ready
    with pytest.raises(ValueError, match="Chaque joueur"):
        p.launch("one")
    assert not p.synchronise([(2, "three", "Vincent")])


def test_a_departed_player_no_longer_blocks_everybody() -> None:
    p = waiting()
    p.choose("one", 0, True)
    assert p.synchronise([(1, "one", "Ami")])
    assert p.launch("one") == [0, 1, 1, 1]
    p.choose("one", 1, False)
    with pytest.raises(ValueError, match="Chaque joueur"):
        p.launch("one")


def test_switch_players_confirm_pro_controls_and_new_arrivals_must_test_again() -> None:
    pending = waiting()
    pending.allowed = [4]
    with pytest.raises(ValueError, match="pas proposée"):
        pending.choose("one", 0, True)
    pending.choose("one", 4, True)
    with pytest.raises(ValueError, match="Chaque joueur"):
        pending.launch("one")
    pending.choose("two", 4, True)
    assert pending.launch("one") == [4, 4, 4, 4]
    assert pending.synchronise([(1, "one", "Alice"), (2, "new", "Benoît")])
    assert not pending.players[1].ready
    with pytest.raises(ValueError, match="Chaque joueur"):
        pending.launch("one")


# ── Lancer en un geste, et sans attendre un absent (audit P6, 22 novembre 2026) ──


def test_le_chef_lance_avec_son_choix_en_un_seul_geste() -> None:
    """« Je suis prêt » puis « Lancer le jeu » confirmaient la même décision.

    Le chef envoie son appareil AVEC le lancement: un geste au lieu de deux.
    """
    p = waiting()
    p.choose("two", 1, True)
    assert p.launch("one", pad=0) == [0, 1, 1, 1]
    assert p.players[0].ready
    assert p.players[0].pad == 0


def test_le_choix_du_chef_n_efface_pas_l_attente_des_autres() -> None:
    """Le jumeau: son choix ne fait pas d'un autre joueur un joueur prêt."""
    p = waiting()
    with pytest.raises(ValueError, match="Chaque joueur"):
        p.launch("one", pad=0)
    assert not p.players[1].ready


def test_un_appareil_refuse_ne_lance_rien() -> None:
    p = waiting()
    p.choose("two", 1, True)
    with pytest.raises(ValueError, match="pas proposée"):
        p.launch("one", pad=2)
    assert not p.players[0].ready


def test_le_chef_lance_sans_attendre_un_absent_apres_le_delai() -> None:
    """Un joueur assis qui ne répond pas bloquait tout le monde.

    Après `ATTENTE_SANS`, le chef lance sans lui. L'absent garde sa place, avec
    l'appareil qu'il avait choisi ou, à défaut, le premier proposé.

    L'horloge est posée, celle de l'ouverture comme celle des arrivées : à
    1 011,32 s, (1 011,32 + 20) - 1 011,32 vaut 19,99999999998 en flottants.
    L'essai lançait à 20 s pile sur l'horloge de la machine et la CI, qui
    tombe parfois sur une telle valeur, lisait « Attends encore 1 s » le
    3 décembre 2026, le même piège que l'essai voisin du 29 novembre. Il
    lance 1 ms après le délai, ce qui est la règle qu'il vérifie.
    """
    p = waiting()
    debut = horloge_posee(p)
    p.choose("one", 0, True)
    apres = debut + ATTENTE_SANS + 0.001
    assert p.launch("one", sans_attendre=True, maintenant=apres) == [0, 1, 1, 1]


def test_sans_attendre_avant_le_delai_est_refuse() -> None:
    """Le jumeau: le délai est une règle du salon, pas une politesse de la page."""
    p = waiting()
    p.choose("one", 0, True)
    with pytest.raises(ValueError, match="Attends encore"):
        p.launch("one", sans_attendre=True, maintenant=p.ouverte_a + ATTENTE_SANS - 1)


def test_sans_attendre_garde_le_choix_non_confirme_de_l_absent() -> None:
    p = waiting()
    debut = horloge_posee(p)
    p.choose("one", 1, True)
    p.choose("two", 0, False)
    assert p.launch("one", sans_attendre=True, maintenant=debut + ATTENTE_SANS + 0.001) == [
        1,
        0,
        1,
        1,
    ]


def test_seul_le_chef_lance_sans_attendre_et_pas_sans_lui_meme() -> None:
    p = waiting()
    p.choose("two", 1, True)
    with pytest.raises(ValueError, match="qui prépare"):
        p.launch("two", sans_attendre=True, maintenant=p.ouverte_a + ATTENTE_SANS)
    # Le chef ne peut pas se lancer lui-même sans choix.
    with pytest.raises(ValueError, match="Choisis"):
        p.launch("one", sans_attendre=True, maintenant=p.ouverte_a + ATTENTE_SANS)


def test_un_joueur_seul_avec_un_seul_appareil_peut_partir_tout_de_suite() -> None:
    """La règle du lancement direct: seul à jouer, et un seul appareil."""
    p = waiting()
    p.allowed = [0]
    assert not p.directe()
    assert p.synchronise([(1, "one", "Ami")])
    assert p.directe()
    # Le jumeau: deux appareils demandent un choix, même seul.
    p.allowed = [1, 0]
    assert not p.directe()


def test_sans_attendre_compte_depuis_l_arrivee_du_dernier_absent() -> None:
    """Le délai part de l'arrivée de l'absent, pas de l'ouverture.

    Il partait de l'ouverture: quelqu'un qui s'assoit à 19 s pouvait être lancé
    sans lui à 20 s, alors que la raison du délai est « un joueur se prépare
    peut-être » (relecture du 22 novembre 2026).

    L'horloge est celle d'une machine qui vient de démarrer, comme celles de
    la CI : à 236,47 s, (236,47 + 19 + 20) - (236,47 + 19) vaut
    19,99999999999997 en flottants. L'essai lançait à 20 s pile et tombait
    sur « Attends encore 1 s » une fois sur trente-cinq sur une machine
    neuve (29 novembre 2026). Il lance 1 ms après les 20 s. L'ouverture est
    posée à cet instant : l'horloge par défaut est prise à la définition de
    la classe (`default_factory`), qu'un remplacement du module n'atteint pas.
    """
    p = waiting()
    p._ouverte = 236.47023921376856
    debut = p.ouverte_a
    p.choose("one", 0, True)
    p.choose("two", 1, True)
    assert p.synchronise(
        [(1, "one", "Ami"), (2, "two", "Bo"), (3, "three", "Cleo")], maintenant=debut + 19
    )
    with pytest.raises(ValueError, match="Attends encore 19 s"):
        p.launch("one", sans_attendre=True, maintenant=debut + ATTENTE_SANS + 0.5)
    # Le jumeau: vingt secondes après SON arrivée, le chef lance sans elle.
    apres = debut + 19 + ATTENTE_SANS + 0.001
    assert p.launch("one", sans_attendre=True, maintenant=apres) == [0, 1, 1, 1]


def test_une_place_deja_assise_garde_son_heure_d_arrivee() -> None:
    """Une nouvelle synchronisation ne remet pas à zéro l'attente de quelqu'un
    qui était déjà là: sinon chaque arrivée rallongerait l'attente des autres."""
    p = waiting()
    debut = horloge_posee(p)
    p.choose("one", 0, True)
    p.synchronise([(1, "one", "Ami"), (2, "two", "Bo")], maintenant=debut + 15)
    apres = debut + ATTENTE_SANS + 0.001
    assert p.launch("one", sans_attendre=True, maintenant=apres) == [0, 1, 1, 1]
