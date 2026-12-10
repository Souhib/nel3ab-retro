import json
import os
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from nel3ab_control import sante


class Serveur(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        charge = {
            "/catalogue": (200, {"games": [{"name": "Mario"}]}),
            "/vide": (200, {"games": []}),
            "/panne": (502, {}),
            "/salles": (
                200,
                [
                    {"numero": 1, "ouverte": False, "repond": None},
                    {"numero": 2, "ouverte": True, "repond": False},
                    {"numero": 3, "ouverte": False, "redemarre": True},
                ],
            ),
        }
        code, document = charge[self.path]
        self.send_response(code)
        self.end_headers()
        self.wfile.write(json.dumps(document).encode())


def test_les_sondes_http_distingueraient_une_salle_fermee_d_une_salle_muette() -> None:
    with ThreadingHTTPServer(("127.0.0.1", 0), Serveur) as serveur:
        fil = Thread(target=serveur.serve_forever)
        fil.start()
        try:
            url = f"http://127.0.0.1:{serveur.server_port}"
            assert sante.catalogue(f"{url}/catalogue").mesures["jeux"] == 1
            assert sante.catalogue(f"{url}/vide").erreur == "catalogue_vide_ou_invalide"
            assert sante.catalogue(f"{url}/panne").erreur == "http_502"
            etats = sante.salles(f"{url}/salles")
            assert etats["api_salles"].mesures["ouvertes"] == 1
            assert etats["salle_1"].erreur is None
            assert etats["salle_2"].erreur == "worker_muet"
            assert etats["salle_3"].erreur == "redemarrage"
        finally:
            serveur.shutdown()
            fil.join()


def test_un_releve_ancien_et_une_copie_partielle_sont_visibles(tmp_path: Path) -> None:
    heure = datetime(2026, 12, 10, 4, tzinfo=UTC).timestamp()
    releve = tmp_path / "2026-12-10.jsonl"
    releve.touch()
    os.utime(releve, (heure, heure))
    assert sante.boite_noire(tmp_path, heure).erreur is None
    assert sante.boite_noire(tmp_path, heure + sante.RELEVE_MAX_S + 1).erreur == "trop_ancien"
    assert sante.boite_noire(tmp_path, heure - 5).erreur == "heure_future"

    copie = tmp_path / "copie.json"
    assert sante.abri(copie, heure).erreur == "aucune_copie"
    copie.write_text('{"fin":"2026-12-10T03:59:00Z","code":0}')
    assert sante.abri(copie, heure).erreur is None
    assert sante.abri(copie, heure + sante.ABRI_MAX_S).erreur == "trop_ancien"
    copie.write_text('{"fin":"2026-12-10T03:59:00Z","code":23}')
    assert sante.abri(copie, heure).erreur == "copie_code_23"
    copie.write_text('{"fin":"2026-12-10T03:59:00","code":0}')
    assert sante.abri(copie, heure).erreur == "etat_invalide"


def test_reprise_et_confirmation_des_alertes() -> None:
    lecture = {"api_salles": sante.Etat(), "salle_2": sante.Etat("worker_muet")}
    premiere = sante.confirmer(lecture, {})
    assert premiere["salle_2"]["consecutifs"] == 1
    assert not premiere["salle_2"]["alerte"]
    confirmation = sante.confirmer(lecture, premiere)
    assert confirmation["salle_2"]["alerte"]
    aveugle = sante.confirmer({"api_salles": sante.Etat("http_502")}, confirmation)
    assert aveugle["salle_2"]["alerte"]
    reprise = sante.confirmer({**lecture, "salle_2": sante.Etat()}, aveugle)
    assert not reprise["salle_2"]["alerte"]
    assert reprise["salle_2"]["consecutifs"] == 0
