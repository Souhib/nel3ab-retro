"""Une fermeture doit atteindre les spectateurs même sans changement de place."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from anyio import Lock

from nel3ab_control.api.ws import server


@pytest.mark.parametrize("after, expected", [(None, 2), (0, 1)])
async def test_game_changes_are_pushed_without_input_connections(
    monkeypatch: pytest.MonkeyPatch, after: int | None, expected: int
) -> None:
    game = SimpleNamespace(index=0)
    rooms = SimpleNamespace(
        recovery=None,
        recovering=Lock(),
        synchronise=AsyncMock(return_value=False),
        library=AsyncMock(side_effect=[([], game), ([], None if after is None else game)]),
        demarrage_rate=None,
    )
    # La boucle parcourt les salles ÉVEILLÉES, celles dont quelqu'un s'est déjà
    # occupé: une salle que personne n'a ouverte n'a pas de worker à interroger.
    state = SimpleNamespace(
        people=SimpleNamespace(live=lambda _salle=None: {"spectator"}),
        rooms=rooms,
        salons=SimpleNamespace(eveilles=lambda: [(1, rooms)]),
        journal=object(),
    )
    broadcast = AsyncMock()
    monkeypatch.setattr(server, "broadcast", broadcast)
    monkeypatch.setattr(
        server.anyio, "sleep", AsyncMock(side_effect=[None, None, asyncio.CancelledError()])
    )
    with pytest.raises(asyncio.CancelledError):
        await server.follow_seats(state)
    assert broadcast.await_count == expected
    assert state.rooms.synchronise.await_count == 2


@pytest.mark.parametrize(("rate", "expected"), [("a1b2c3d4e5f6", 2), (None, 1)])
async def test_a_launch_the_worker_did_not_start_is_pushed_without_a_game_change(
    monkeypatch: pytest.MonkeyPatch, rate: str | None, expected: int
) -> None:
    """La salle reste sur son menu avant et après un lancement que le worker
    n'a pas démarré: le jeu ne change pas, mais `demarrage_rate` oui, et les
    pages qui attendent doivent l'apprendre (labos du 8 décembre 2026). Le
    jumeau: rien ne change, une seule diffusion, la première."""
    rooms = SimpleNamespace(
        recovery=None,
        recovering=Lock(),
        synchronise=AsyncMock(return_value=False),
        library=AsyncMock(return_value=([], None)),
        demarrage_rate=None,
    )

    async def apres_le_premier_tour(*_args: object) -> None:
        rooms.demarrage_rate = rate

    state = SimpleNamespace(
        people=SimpleNamespace(live=lambda _salle=None: {"spectator"}),
        rooms=rooms,
        salons=SimpleNamespace(eveilles=lambda: [(1, rooms)]),
        journal=object(),
    )
    broadcast = AsyncMock(side_effect=apres_le_premier_tour)
    monkeypatch.setattr(server, "broadcast", broadcast)
    monkeypatch.setattr(
        server.anyio, "sleep", AsyncMock(side_effect=[None, None, asyncio.CancelledError()])
    )
    with pytest.raises(asyncio.CancelledError):
        await server.follow_seats(state)
    assert broadcast.await_count == expected
