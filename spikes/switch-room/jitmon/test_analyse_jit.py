"""Les essais de `analyse-jit.py`, sur des phases fabriquées ici.

    python3 -B -m unittest test_analyse_jit      (dans ce dossier)

Chaque règle qui décide d'un chiffre de la campagne a son jumeau : un trou
avec une compilation pendant, et le même sans ; une fenêtre chargée écartée,
et une calme gardée ; une horloge cohérente acceptée, une autre refusée.
"""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("analyse_jit", Path(__file__).with_name("analyse-jit.py"))
analyse = importlib.util.module_from_spec(spec)
spec.loader.exec_module(analyse)

DEBUT = 1000.0  # secondes CLOCK_MONOTONIC du début de la phase
UTC = "2026-11-28T21:52:12.000Z"


def phase(dossier: Path, images_s, jits, calmes=(), arrets=(), ecart_s=0.5):
    """Une phase : `images_s` en secondes depuis le début, `jits` en
    (secondes, ms, fil, niveau, méthode), `calmes` en (secondes, inactif %)."""
    dossier.mkdir()
    (dossier / "garde.txt").write_text(f"debut X /tmp/r {UTC} mono={DEBUT:.3f} ffmpeg=0\n")
    # La première image est la sortie vide de Sway : l'analyse l'écarte.
    trace = [int((DEBUT - 50) * 1e6)] + [int((DEBUT + t) * 1e6) for t in images_s]
    (dossier / "full-trace.txt").write_text("\n".join(map(str, trace)) + "\n")
    lignes = [{"evt": "connexion", "env": {}, "mono_ns": int(DEBUT * 1e9)}]
    for t, ms, fil, niveau, methode in jits:
        q = int((DEBUT + t) * 1e9)
        lignes.append({"evt": "jit", "qpc_ns": q, "recu_ns": q + int(ecart_s * 1e9), "fil": fil,
                       "ms": ms, "niveau": niveau, "il": 10, "methode": methode})
    for t, ms in arrets:
        q = int((DEBUT + t) * 1e9)
        lignes.append({"evt": "arret_runtime", "qpc_ns": q, "recu_ns": q + 1, "ms": ms, "raison": "SuspendForGC"})
    lignes.append({"evt": "arret", "mono_ns": int((DEBUT + 400) * 1e9)})
    (dossier / "jit.jsonl").write_text("\n".join(json.dumps(x) for x in lignes) + "\n")
    texte = []
    import datetime

    zero = datetime.datetime.fromisoformat(UTC.replace("Z", "+00:00"))
    for t, inactif in calmes:
        h = (zero + datetime.timedelta(seconds=t)).strftime("%Y-%m-%dT%H:%M:%S")
        texte.append(f"date {h} salles inactif {inactif}% pression x")
    (dossier / "calme.txt").write_text("\n".join(texte) + "\n")


def images(debut, fin, trou=None):
    """Une image toutes les 1/60 s, avec un trou optionnel (début, durée) en s."""
    t, sortie = debut, []
    while t < fin:
        sortie.append(round(t, 6))
        t += 1 / 60
        if trou and abs(t - trou[0]) < 1 / 120:
            t += trou[1]
    return sortie


class Trous(unittest.TestCase):
    def test_une_compilation_pendant_un_trou_lui_est_comptee(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "A1"
            phase(p, images(130, 200, trou=(150, 0.3)), [(150.1, 120.0, "GPU.MainThread", "Optimized",
                                                         "Ryujinx.Graphics.Shader.X.Y")])
            r = analyse.phase(p, 120, 50)
            self.assertEqual(len(r["trous"]), 1)
            self.assertEqual(r["trous_avec_jit"], 1)
            self.assertEqual(r["traducteur_ms"], 120.0)
            self.assertEqual(r["bloquant_ms"], 120.0)

    def test_le_jumeau_la_meme_compilation_hors_du_trou_ne_lui_est_pas_comptee(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "A1"
            phase(p, images(130, 200, trou=(150, 0.3)), [(170.0, 120.0, "GPU.MainThread", "Optimized", "M")])
            r = analyse.phase(p, 120, 50)
            self.assertEqual(len(r["trous"]), 1)
            self.assertEqual(r["trous_avec_jit"], 0)

    def test_le_fil_de_fond_ne_fait_attendre_personne(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "A1"
            phase(p, images(130, 200), [(140.0, 80.0, ".NET Tiered Com", "OptimizedTier1", "M"),
                                       (141.0, 5.0, "GPU.MainThread", "Optimized", "M")])
            r = analyse.phase(p, 120, 50)
            self.assertEqual(r["bloquant_ms"], 5.0)
            self.assertEqual(r["jit_ms"], 85.0)

    def test_le_demarrage_est_ecarte(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "A1"
            phase(p, images(10, 200, trou=(60, 0.5)), [(60.1, 300.0, "GPU.MainThread", "Optimized", "M")])
            r = analyse.phase(p, 120, 50)
            self.assertEqual(r["trous"], [])
            self.assertEqual(r["jit_n"], 0)


class Calme(unittest.TestCase):
    def test_une_fenetre_chargee_est_ecartee_et_son_jumeau_calme_garde(self):
        with tempfile.TemporaryDirectory() as d:
            jits = [(150.1, 50.0, "GPU.MainThread", "Optimized", "M"), (180.1, 30.0, "GPU.MainThread", "Optimized", "M")]
            p = Path(d) / "A1"
            phase(p, images(130, 200), jits, calmes=[(145, 10), (175, 90)])
            r = analyse.phase(p, 120, 50, calme=50)
            self.assertEqual(r["bloquant_ms"], 30.0)
            sans = analyse.phase(p, 120, 50)
            self.assertEqual(sans["bloquant_ms"], 80.0)

    def test_une_phase_sans_releve_n_est_pas_dite_calme(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "A1"
            phase(p, images(130, 200), [(150.1, 50.0, "GPU.MainThread", "Optimized", "M")])
            r = analyse.phase(p, 120, 50, calme=50)
            self.assertEqual(r["secondes_calmes"], 0)
            self.assertEqual(r["bloquant_ms"], 0)


class Horloge(unittest.TestCase):
    def test_un_evenement_recu_apres_son_heure_est_accepte(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "A1"
            phase(p, images(130, 140), [(135, 2.0, "F", "Optimized", "M")], ecart_s=60)
            analyse.phase(p, 120, 50)

    def test_un_evenement_recu_avant_son_heure_est_refuse(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "A1"
            phase(p, images(130, 140), [(135, 2.0, "F", "Optimized", "M")], ecart_s=-0.5)
            with self.assertRaises(ValueError):
                analyse.phase(p, 120, 50)

    def test_un_evenement_recu_bien_apres_la_session_est_refuse(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "A1"
            phase(p, images(130, 140), [(135, 2.0, "F", "Optimized", "M")], ecart_s=10_000)
            with self.assertRaises(ValueError):
                analyse.phase(p, 120, 50)


if __name__ == "__main__":
    unittest.main()
