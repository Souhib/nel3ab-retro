"""Un signal d'arrêt devient une exception, pour que le nettoyage qui suit tourne.

Sans gestionnaire, python meurt sur SIGTERM et SIGHUP sans passer par aucun `finally`: un
départ des services interrompu par `systemctl stop` laissait ses conteneurs en marche sous
dockerd, et un import coupé avec sa session SSH laissait `archive` Trusted et `nel3ab-import`
Curator (relecture du 7 décembre 2026). Dans `interruptible`, le premier SIGTERM, SIGHUP ou
SIGINT lève `Interrompu` dans le fil principal; les suivants sont notés et tus jusqu'à la
sortie du bloc, pour que le nettoyage qu'ils déclenchent finisse. Un gestionnaire python
n'est pas hérité par un programme lancé ensuite: un client docker garde le comportement
ordinaire de ces signaux.

Rien d'autre que la bibliothèque standard: `services.py` tourne sans le reste du paquet.
"""

from __future__ import annotations

import contextlib
import signal
import threading
from collections.abc import Iterator

SIGNAUX = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)


class Interrompu(BaseException):
    """Le processus a reçu un signal d'arrêt. Une `BaseException`, comme KeyboardInterrupt:
    un `except Exception` ne l'avale pas, et chaque `finally` tourne."""

    def __init__(self, numero: int) -> None:
        self.numero = numero
        super().__init__(f"interrompu par {signal.Signals(numero).name}")


@contextlib.contextmanager
def interruptible(signaux: tuple[int, ...] = SIGNAUX) -> Iterator[list[int]]:
    """Le bloc lève `Interrompu` au premier de ces signaux; rend la liste des signaux reçus.

    Hors du fil principal, où python ne pose aucun gestionnaire, le bloc tourne sans eux."""
    recus: list[int] = []
    if threading.current_thread() is not threading.main_thread():
        yield recus
        return

    def gerer(numero: int, _cadre: object) -> None:
        recus.append(numero)
        if len(recus) == 1:
            raise Interrompu(numero)

    anciens = {numero: signal.signal(numero, gerer) for numero in signaux}
    try:
        yield recus
    finally:
        for numero, ancien in anciens.items():
            signal.signal(numero, ancien)
