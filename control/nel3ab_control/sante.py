"""Contrôles réguliers du salon, de la porte HTTPS et des preuves locales."""

import http.client
import json
import logging
import os
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

_LOG = logging.getLogger(__name__)

# Le plus gros jeu installé le 10 décembre 2026 fait 25,6 Go. Le seuil laisse
# encore environ 8 Gio pour une installation, ses écritures et les journaux.
LIBRE_MIN = 32 * 1024**3
# Deux relevés manqués et une minute de marge au repos (un relevé par minute).
RELEVE_MAX_S = 180
# Deux échéances horaires, le tirage de cinq minutes du timer et une marge de
# cinq minutes pour la copie (14 s au passage du 10 décembre à 00h02).
ABRI_MAX_S = 2 * 3600 + 10 * 60
# Une panne est confirmée à la seconde lecture, avant de noyer le journal de
# 502 pendant un redémarrage ordinaire (2 s entre deux workers).
CONFIRMATIONS = 2
# Le catalogue de lgf comptait 37 jeux et pesait moins de 16 Kio le 10 décembre.
# Cette limite couvre aussi les listes de salles et borne une réponse anormale.
CORPS_MAX = 256 * 1024


@dataclass(frozen=True)
class Etat:
    erreur: str | None = None
    mesures: dict[str, int | float] = field(default_factory=dict)


def requete(url: str) -> tuple[Etat, Any]:
    adresse = urlsplit(url)
    connexion = (
        http.client.HTTPSConnection if adresse.scheme == "https" else http.client.HTTPConnection
    )
    debut = time.monotonic()
    client = connexion(adresse.netloc, timeout=3)
    try:
        client.request("GET", adresse.path, headers={"Accept": "application/json"})
        reponse = client.getresponse()
        mesures = {"http": reponse.status, "ms": round((time.monotonic() - debut) * 1000, 1)}
        if reponse.status != 200:
            return Etat(f"http_{reponse.status}", mesures), None
        corps = reponse.read(CORPS_MAX + 1)
        if len(corps) > CORPS_MAX:
            return Etat("reponse_trop_grande", mesures), None
        try:
            return Etat(mesures=mesures), json.loads(corps)
        except (ValueError, RecursionError):
            return Etat("json_invalide", mesures), None
    except (OSError, http.client.HTTPException) as cause:
        return Etat(type(cause).__name__), None
    finally:
        client.close()


def catalogue(url: str) -> Etat:
    etat, donnees = requete(url)
    if etat.erreur:
        return etat
    jeux = donnees.get("games") if isinstance(donnees, dict) else None
    if not isinstance(jeux, list) or not jeux:
        return Etat("catalogue_vide_ou_invalide", etat.mesures)
    return Etat(mesures={**etat.mesures, "jeux": len(jeux)})


def salles(url: str) -> dict[str, Etat]:
    etat, donnees = requete(url)
    sortie = {"api_salles": etat}
    if etat.erreur:
        return sortie
    if (
        not isinstance(donnees, list)
        or not donnees
        or any(
            not isinstance(salle, dict)
            or type(salle.get("numero")) is not int
            or type(salle.get("ouverte")) is not bool
            for salle in donnees
        )
    ):
        return {"api_salles": Etat("liste_invalide", etat.mesures)}
    sortie["api_salles"] = Etat(
        mesures={**etat.mesures, "ouvertes": sum(salle["ouverte"] for salle in donnees)}
    )
    for salle in donnees:
        if salle.get("redemarre") is True:
            erreur = "redemarrage"
        elif salle["ouverte"] and salle.get("repond") is False:
            erreur = "worker_muet"
        else:
            erreur = None
        sortie[f"salle_{salle['numero']}"] = Etat(erreur)
    return sortie


def disque(chemin: Path) -> Etat:
    try:
        info = os.statvfs(chemin)
    except OSError as cause:
        return Etat(type(cause).__name__)
    libre = info.f_bavail * info.f_frsize
    erreur = "inodes_epuises" if info.f_files and not info.f_favail else None
    if erreur is None and libre < LIBRE_MIN:
        erreur = "espace_faible"
    return Etat(
        erreur,
        {
            "libre_octets": libre,
            "total_octets": info.f_blocks * info.f_frsize,
            "inodes_libres": info.f_favail,
        },
    )


def age(dernier: float, heure: float, plafond: int) -> Etat:
    secondes = int(heure - dernier)
    erreur = "heure_future" if secondes < 0 else "trop_ancien" if secondes > plafond else None
    return Etat(erreur, {"age_s": secondes})


def boite_noire(releves: Path, heure: float) -> Etat:
    try:
        dernier = max(
            (fichier.stat().st_mtime for fichier in releves.glob("*.jsonl")), default=None
        )
    except OSError as cause:
        return Etat(type(cause).__name__)
    if dernier is None:
        return Etat("aucun_releve")
    return age(dernier, heure, RELEVE_MAX_S)


def abri(fichier: Path, heure: float) -> Etat:
    try:
        copie = json.loads(fichier.read_text())
        fin = datetime.fromisoformat(copie["fin"])
        code = copie["code"]
        if fin.tzinfo is None or type(code) is not int:
            return Etat("etat_invalide")
    except FileNotFoundError:
        return Etat("aucune_copie")
    except (OSError, ValueError, TypeError, KeyError):
        return Etat("etat_invalide")
    recence = age(fin.timestamp(), heure, ABRI_MAX_S)
    erreur = f"copie_code_{code}" if code else recence.erreur
    return Etat(erreur, {**recence.mesures, "code": code})


def confirmer(lecture: dict[str, Etat], precedente: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Confirme au deuxième relevé, et garde une alerte si un diagnostic manque."""
    sortie: dict[str, dict[str, Any]] = {}
    for nom, courant in lecture.items():
        avant = precedente.get(nom, {})
        n = avant.get("consecutifs", 0) + 1 if courant.erreur else 0
        sortie[nom] = {**asdict(courant), "consecutifs": n, "alerte": n >= CONFIRMATIONS}
    # Si /api/salles ne répond plus, on ne sait rien de l'état des salles.
    # Leur remettre un vert créerait une fausse notification de reprise.
    if lecture["api_salles"].erreur:
        for nom, avant in precedente.items():
            if nom.startswith("salle_") and avant.get("alerte"):
                sortie[nom] = avant
    return sortie


def relever(home: Path, etat: Path) -> None:
    base = home / ".local/state"
    maintenant = datetime.now(UTC)
    lecture = {
        "catalogue_local": catalogue("http://127.0.0.1:8200/api/catalogue"),
        "catalogue_https": catalogue("https://nel3ab.app/api/catalogue"),
        **salles("http://127.0.0.1:8200/api/salles"),
        "disque_sauvegardes": disque(base / "nel3ab"),
        "disque_roms": disque(home / "roms"),
        "boite_noire": boite_noire(base / "nel3ab/boite-noire/releves", maintenant.timestamp()),
        "copie_nas": abri(base / "nel3ab-abri/etat.json", maintenant.timestamp()),
    }
    try:
        precedente = json.loads(etat.read_text())["sondes"]
    except FileNotFoundError:
        precedente = {}
    except (ValueError, KeyError, TypeError):
        _LOG.warning("Le rapport précédent est illisible")
        precedente = {}
    sondes = confirmer(lecture, precedente)

    contenu = {"quand": maintenant.isoformat(), "sondes": sondes}
    with tempfile.NamedTemporaryFile(mode="w", dir=etat.parent, delete_on_close=False) as sortie:
        json.dump(contenu, sortie, ensure_ascii=False, indent=2)
        sortie.write("\n")
        sortie.flush()
        os.replace(sortie.name, etat)

    for nom, lu in sondes.items():
        avant = precedente.get(nom, {})
        if lu["alerte"] and (not avant.get("alerte") or avant["erreur"] != lu["erreur"]):
            _LOG.warning("%s : %s", nom, lu["erreur"])
        elif not lu["alerte"] and avant.get("alerte"):
            _LOG.info("%s : rétabli", nom)


if __name__ == "__main__":
    # Le préfixe est lu par systemd ; les alertes ressortent dans journalctl -p warning.
    logging.addLevelName(logging.WARNING, "<4>")
    logging.addLevelName(logging.INFO, "<6>")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s%(message)s")
    relever(Path.home(), Path("/var/lib/nel3ab-sante/etat.json"))
