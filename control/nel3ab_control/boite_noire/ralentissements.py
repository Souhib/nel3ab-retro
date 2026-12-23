"""Une ligne par fenêtre difficile, sans compte, adresse, nom de manette ni nouvelle capture."""

from collections import deque
from datetime import datetime, timedelta
from typing import Any

from nel3ab_control.boite_noire.chronologie import TROU_MS

# Même proportion que SHORT_RATE dans vitals.ts. Les 23 et 25 septembre,
# 43,9 images sur 60 annonçaient un gel. Un écran à 30 Hz limite aussi le rendu.
_PART = 0.9


def _nombre(valeur: object) -> float | None:
    if isinstance(valeur, int | float) and not isinstance(valeur, bool) and 0 <= valeur <= 1e9:
        return float(valeur)
    return None


class Ralentissements:
    def __init__(self) -> None:
        # Deux fenêtres de dix secondes à un relevé toutes les deux secondes.
        self._releves: deque[tuple[datetime, list[dict[str, Any]]]] = deque(maxlen=10)
        self._attentes: deque[tuple[datetime, int, dict[str, float]]] = deque(maxlen=30)

    def relever(
        self, quand: datetime, liaisons: list[dict[str, Any]], moteurs: list[dict[str, Any]]
    ) -> None:
        self._releves.append((quand, liaisons))
        # Trois salles, dix relevés. Ne conserver ni noms ni listes de fils.
        for moteur in moteurs:
            if not isinstance(moteur, dict) or type(moteur.get("salle")) is not int:
                continue
            attentes = {}
            for cle, nom in (
                ("cgroup_pression_ms", "cpu"),
                ("memoire_attente_ms", "memoire"),
                ("disque_attente_ms", "entrees_sorties"),
            ):
                mesure = moteur.get(cle)
                if isinstance(mesure, dict) and (duree := _nombre(mesure.get("some"))) is not None:
                    attentes[nom] = duree
            if attentes:
                self._attentes.append((quand, moteur["salle"], attentes))

    def lire(self, ligne: dict[str, Any]) -> dict[str, Any] | None:
        """Après le filtre de démarrage de Declencheur.lire. Les indices peuvent coexister."""
        vu = ligne["vu"]
        page, manette = vu.get("page"), vu.get("manette")
        if not isinstance(page, dict) or not isinstance(manette, dict):
            return None
        if page.get("visible") is not True or _nombre(page.get("cachéeMs")) != 0:
            return None
        salle, place = ligne["salle"].get("numéro"), manette.get("place")
        if type(salle) is not int or salle < 1 or type(place) is not int or not 1 <= place <= 4:
            return None
        secondes = _nombre(vu.get("s"))
        if not secondes or secondes < 1:
            return None
        peintes = _nombre(vu.get("peintes"))
        ips = peintes / secondes if peintes is not None else None
        source, ecran = _nombre(vu.get("jeuHz")), _nombre(vu.get("écranHz"))
        cible = min(source, ecran) if source and ecran else source
        ecarts = vu.get("écarts")
        arrivees = _nombre(ecarts.get("pire")) if isinstance(ecarts, dict) else None
        attente = _nombre(vu.get("attente"))
        arret, blocage = _nombre(vu.get("arrêt")), _nombre(vu.get("écranMax"))
        retour = manette.get("retour")
        p95 = _nombre(retour[0]) if isinstance(retour, list) and len(retour) == 2 else None
        indices = [
            nom
            for nom, duree in (
                ("arrivées", max(arrivees or 0, attente or 0)),
                ("affichage", arret),
                ("navigateur", blocage),
                ("commandes", p95),
            )
            if duree is not None and duree >= TROU_MS
        ]
        if cible and ips is not None and ips < cible * _PART:
            indices.append("cadence")
        if not indices:
            return None
        fin = datetime.fromisoformat(ligne["quand"])
        debut = fin - timedelta(seconds=secondes)
        attentes: dict[str, float] = {}
        for quand, numero, compteurs in self._attentes:
            if numero == salle and debut < quand <= fin:
                for nom, duree in compteurs.items():
                    attentes[nom] = max(attentes.get(nom, 0), duree)
        return {
            "pics_attente_salle_ms": attentes,
            "salle": salle,
            "place": place,
            "fin": fin.isoformat(),
            "secondes": secondes,
            "indices": indices,
            "ips": round(ips, 1) if ips is not None else None,
            "source_hz": source,
            "ecran_hz": ecran,
            "decodees": _nombre(vu.get("vues")),
            "jetees": _nombre(vu.get("jetées")),
            "demi": vu.get("demi") if isinstance(vu.get("demi"), bool) else None,
            "arrivees_ms": arrivees,
            "attente_ms": attente,
            "affichage_ms": arret,
            "navigateur_ms": blocage,
            "commandes_p95_ms": p95,
            "liaison": self._liaison(salle, place, debut, fin),
        }

    def _liaison(self, salle: int, place: int, debut: datetime, fin: datetime) -> dict[str, Any]:
        cible = {"salle": salle, "place": place}
        routes = set()
        pics: dict[str, float] = {}
        compte = 0
        for quand, liaisons in self._releves:
            if not debut < quand <= fin:
                continue
            candidats = [e for e in liaisons if cible in e.get("places", [])]
            if len(candidats) != 1 or candidats[0]["places"] != [cible]:
                continue
            entree = candidats[0]
            if entree.get("trajet") in ("relay", "direct"):
                routes.add(entree["trajet"])
            if "active" not in entree:
                continue
            compte += 1
            for cle, valeur in entree["active"].items():
                pics[cle] = max(pics.get(cle, 0), valeur)
        return {"releves_actifs": compte, "pics": pics, "trajets": sorted(routes)}
