"""Repérer le blocage où Ryubing rend une manette à un jeu qui en exige deux."""

import json
import logging
import os
import re
import subprocess
from collections.abc import Callable
from concurrent.futures import Executor, Future
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from nel3ab_control.boite_noire.capture import prendre_ecran

_log = logging.getLogger(__name__)
_NOM = re.compile(r"nel3ab-switch-(room-switch-[A-Za-z0-9]+)")
_APPEL = re.compile(r" ServiceHid Start: Stubbed\. ControllerApplet Arg (\d+) (\d+) ")
_REPONSE = re.compile(r" ServiceHid Start: Stubbed\. ControllerApplet ReturnResult (\d+) ")
# Le 23 décembre 2026, Mario Kart répétait l'appel toutes les 50 ms, pendant quatre
# minutes. Trois secondes couvrent un tour de relevé (deux secondes) et rejettent
# un ancien refus. 32 lignes contiennent encore plusieurs appels de six lignes.
_FRAICHEUR = timedelta(seconds=3)
# Quatre tours ordinaires de la boîte noire. Si elle s'arrête, le salon retire
# le message après huit secondes même si le dernier fichier est resté sur disque.
_EXPIRATION = timedelta(seconds=8)


def manque_la_seconde(journal: str, quand: datetime) -> bool:
    """Les deux derniers appels complets et récents exigeaient exactement deux manettes."""
    demande = None
    refus = 0
    for ligne in journal.splitlines():
        appel = _APPEL.search(ligne)
        reponse = _REPONSE.search(ligne)
        if appel is None and reponse is None:
            continue
        try:
            date = datetime.fromisoformat(ligne.split(maxsplit=1)[0])
        except ValueError:
            continue
        if date.tzinfo is None or not quand - _FRAICHEUR <= date <= quand:
            continue
        if appel is not None:
            demande = appel.groups()
        elif reponse is not None:
            manque = demande == ("2", "2") and reponse[1] == "1"
            refus = refus + 1 if manque else 0
            demande = None
    return refus >= 2


@dataclass
class AttenteManette:
    image: str | None = None
    confirmee: bool = False

    def observer(self, image: str | None, *, boucle: bool) -> bool:
        if not boucle:
            self.image = None
            self.confirmee = False
        elif not self.confirmee:
            self.confirmee = image is not None and image == self.image
            self.image = image
        return self.confirmee


def _fichier(racine: Path, salle: int) -> Path:
    return racine / f"manette-en-attente-{salle}.json"


@dataclass(frozen=True)
class Instance:
    salle: int
    conteneur: str
    pid: int
    naissance_s: float

    @classmethod
    def lire(cls, moteur: dict[str, Any]) -> "Instance | None":
        salle = moteur.get("salle")
        nom = moteur.get("conteneur")
        pid = moteur.get("pid")
        naissance = moteur.get("naissance_s")
        if (
            moteur.get("moteur") == "switch"
            and isinstance(salle, int)
            and salle > 0
            and isinstance(nom, str)
            and _NOM.fullmatch(nom)
            and isinstance(pid, int)
            and isinstance(naissance, (float, int))
        ):
            return cls(salle, nom, pid, naissance)
        return None

    def places(self, salles: Path) -> Path:
        return salles / str(self.salle) / self.conteneur.removeprefix("nel3ab-switch-") / "seats"

    def seule_la_premiere(self, salles: Path) -> bool:
        try:
            # Le conteneur peut écrire ici. Le worker publie au plus « 1 2 3 4 »
            # et un saut de ligne. Refuser les liens et ne jamais attendre un tube.
            fd = os.open(self.places(salles), os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            try:
                return os.read(fd, 9) == b"1\n"
            finally:
                os.close(fd)
        except OSError:
            return False

    def publier(self, racine: Path, quand: datetime) -> None:
        racine.mkdir(parents=True, exist_ok=True)
        fichier = _fichier(racine, self.salle)
        temporaire = fichier.with_suffix(".tmp")
        temporaire.write_text(
            json.dumps({"conteneur": self.conteneur, "quand": quand.isoformat()}),
            encoding="utf-8",
        )
        temporaire.replace(fichier)


def alerte_manette(racine: Path, salles: Path, salle: int, quand: datetime) -> bool:
    """Le dernier constat expire et la reprise de la place l'annule aussitôt."""
    try:
        etat = json.loads(_fichier(racine, salle).read_text(encoding="utf-8"))
        nom = etat["conteneur"]
        date = datetime.fromisoformat(etat["quand"])
        return (
            isinstance(nom, str)
            and bool(_NOM.fullmatch(nom))
            and date.tzinfo is not None
            and quand - _EXPIRATION <= date <= quand
            and Instance(salle, nom, 0, 0).seule_la_premiere(salles)
        )
    except (OSError, ValueError, TypeError, KeyError):
        return False


@dataclass(frozen=True)
class _Sonde:
    date: datetime
    boucle: bool
    image: str | None = None


def _sonder(conteneur: str, avec_image: bool) -> _Sonde:
    # Docker borne le journal aux dernières lignes. Une manette qui revient
    # pendant la sonde invalide le résultat au retour dans la boucle.
    try:
        journal = subprocess.run(  # noqa: S603 - nom vérifié, aucune donnée de la page
            ["/usr/bin/docker", "logs", "--since", "3s", "--tail", "32", "--timestamps", conteneur],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return _Sonde(datetime.now(UTC), False)
    quand = datetime.now(UTC)
    boucle = journal.returncode == 0 and manque_la_seconde(
        journal.stdout.decode(errors="replace"), quand
    )
    if not boucle or not avec_image:
        return _Sonde(quand, boucle)
    with TemporaryDirectory(prefix="nel3ab-manette-") as dossier:
        codes: dict[str, int] = {}
        racine = Path(dossier)
        prendre_ecran(conteneur, racine, codes, delai=2, delai_ecran=2)
        if codes.get("ecran") != 0:
            return _Sonde(quand, True)
        image = (racine / "ecran.png").read_bytes()
    return _Sonde(quand, True, sha256(image).hexdigest() if image else None)


@dataclass
class _Suivi:
    attente: AttenteManette = field(default_factory=AttenteManette)
    resultat: Future[_Sonde] | None = None
    essais: int = 0


class SuiviManettes:
    """Une sonde après la disparition d'une place, sur un fil hors des relevés."""

    def __init__(
        self,
        racine: Path,
        salles: Path,
        executeur: Executor,
        sonde: Callable[[str, bool], _Sonde] = _sonder,
    ) -> None:
        self._racine = racine
        self._salles = salles
        self._executeur = executeur
        self._sonde = sonde
        self._suivis: dict[Instance, _Suivi] = {}

    def tour(self, moteurs: list[dict[str, Any]]) -> list[Instance]:
        vues = {
            instance
            for moteur in moteurs
            if (instance := Instance.lire(moteur)) is not None
            and instance.seule_la_premiere(self._salles)
        }
        for sortie in self._suivis.keys() - vues:
            suivi = self._suivis.pop(sortie)
            if suivi.resultat is not None:
                suivi.resultat.cancel()
            _fichier(self._racine, sortie.salle).unlink(missing_ok=True)

        alertes = []
        for instance in vues:
            suivi = self._suivis.setdefault(instance, _Suivi())
            if suivi.resultat is not None:
                if not suivi.resultat.done():
                    continue
                try:
                    lu = suivi.resultat.result()
                except OSError:
                    _log.warning("Sonde de manette indisponible en salle %s", instance.salle)
                    lu = _Sonde(datetime.now(UTC), False)
                suivi.resultat = None
                if not instance.seule_la_premiere(self._salles):
                    _fichier(self._racine, instance.salle).unlink(missing_ok=True)
                    continue
                avant = suivi.attente.confirmee
                if suivi.attente.observer(lu.image, boucle=lu.boucle):
                    instance.publier(self._racine, lu.date)
                    if not avant:
                        alertes.append(instance)
                else:
                    _fichier(self._racine, instance.salle).unlink(missing_ok=True)
                suivi.essais = 0 if suivi.attente.confirmee else suivi.essais + 1
            # Après le retrait, Ryubing a lancé le dialogue en moins de 50 ms
            # le 23 décembre 2026. Trois tours à deux secondes laissent deux
            # images à comparer même si le premier relevé devance le dialogue.
            # La limite borne aussi les captures répétées si l'image bouge.
            if suivi.essais < 3:
                suivi.resultat = self._executeur.submit(
                    self._sonde, instance.conteneur, not suivi.attente.confirmee
                )
        return alertes
