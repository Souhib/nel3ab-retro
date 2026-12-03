"""La chronologie en une page: des courbes sur la même horloge, les moments difficiles grisés.

Une page autonome, sans script ni police venue d'ailleurs: elle s'ouvre dans un
navigateur sans réseau, et se garde avec la plage qu'elle montre. Les courbes
sont du SVG écrit ici; chaque point porte sa valeur au survol (`<title>`).
Une série sans valeur dans la plage n'est pas dessinée: une courbe plate à zéro
dirait « mesuré, et nul ».
"""

import html
from collections.abc import Callable
from datetime import datetime
from typing import Any

from nel3ab_control.boite_noire.chronologie import Evenement, Moment
from nel3ab_control.boite_noire.resume import Fenetre

LARGEUR, HAUTEUR, MARGE_G, MARGE_D, MARGE_H, MARGE_B = 1100, 150, 56, 12, 22, 22

#: Les couleurs des séries, dans l'ordre: lisibles sur fond clair et sombre.
TEINTES = ("#2f7ed8", "#e4572e", "#29a36a", "#a05ce8", "#d6a100", "#17becf")

Point = tuple[datetime, float]
Serie = tuple[str, list[Point]]


def _nombre(valeur: object) -> float | None:
    if isinstance(valeur, bool) or not isinstance(valeur, int | float):
        return None
    return float(valeur)


def _instant(texte: object) -> datetime | None:
    try:
        quand = datetime.fromisoformat(str(texte))
    except ValueError:
        return None
    return quand if quand.tzinfo is not None else None


def series_des_releves(
    releves: list[dict[str, Any]], choisir: Callable[[dict[str, Any]], dict[str, float | None]]
) -> list[Serie]:
    """Les séries qu'une fonction tire de chaque relevé, par nom, sans les absents."""
    par_nom: dict[str, list[Point]] = {}
    for releve in releves:
        if releve.get("quoi") != "relevé" or releve.get("premier"):
            continue
        quand = _instant(releve.get("quand"))
        if quand is None:
            continue
        for nom, valeur in choisir(releve).items():
            if valeur is not None:
                par_nom.setdefault(nom, []).append((quand, valeur))
    return [(nom, points) for nom, points in par_nom.items() if points]


def _x(quand: datetime, debut: datetime, fin: datetime) -> float:
    total = max(1.0, (fin - debut).total_seconds())
    part = (quand - debut).total_seconds() / total
    return MARGE_G + part * (LARGEUR - MARGE_G - MARGE_D)


def graphique(
    titre: str,
    unite: str,
    series: list[Serie],
    debut: datetime,
    fin: datetime,
    moments: list[Moment],
    evenements: list[Evenement],
    zone: Any,
) -> str:
    """Un graphique SVG, ou rien quand aucune série n'a de valeur dans la plage."""
    series = [(nom, [(t, v) for t, v in points if debut <= t <= fin]) for nom, points in series]
    series = [(nom, points) for nom, points in series if points]
    if not series:
        return ""
    haut = max(v for _, points in series for _, v in points) or 1.0
    bas_y, haut_y = HAUTEUR - MARGE_B, MARGE_H

    def y(valeur: float) -> float:
        return bas_y - (valeur / haut) * (bas_y - haut_y)

    morceaux = [
        f'<svg viewBox="0 0 {LARGEUR} {HAUTEUR}" role="img" aria-label="{html.escape(titre)}">'
    ]
    for moment in moments:
        x0, x1 = _x(max(moment.debut, debut), debut, fin), _x(min(moment.fin, fin), debut, fin)
        morceaux.append(
            f'<rect class="moment" x="{x0:.1f}" y="{haut_y}" width="{max(1.5, x1 - x0):.1f}" '
            f'height="{bas_y - haut_y}"><title>{html.escape(_dit(moment, zone))}</title></rect>'
        )
    for evenement in evenements:
        if debut <= evenement.quand <= fin:
            x = _x(evenement.quand, debut, fin)
            heure = evenement.quand.astimezone(zone).strftime("%H:%M:%S")
            qui = "hors salle" if evenement.salle is None else f"salle {evenement.salle}"
            morceaux.append(
                f'<line class="evenement" x1="{x:.1f}" x2="{x:.1f}" y1="{haut_y}" y2="{bas_y}">'
                f"<title>{heure} {qui} : {html.escape(evenement.quoi)}</title>"
                "</line>"
            )
    morceaux.append(
        f'<line class="axe" x1="{MARGE_G}" x2="{LARGEUR - MARGE_D}" y1="{bas_y}" y2="{bas_y}"/>'
        f'<text class="graduation" x="{MARGE_G - 6}" y="{haut_y + 4}" text-anchor="end">'
        f"{haut:.4g}</text>"
        f'<text class="graduation" x="{MARGE_G - 6}" y="{bas_y}" text-anchor="end">0</text>'
    )
    for rang in range(5):
        quand = debut + (fin - debut) * rang / 4
        ancre = "start" if rang == 0 else "end" if rang == 4 else "middle"
        morceaux.append(
            f'<text class="graduation" x="{_x(quand, debut, fin):.1f}" y="{HAUTEUR - 6}" '
            f'text-anchor="{ancre}">{quand.astimezone(zone).strftime("%H:%M:%S")}</text>'
        )
    for rang, (nom, points) in enumerate(series):
        teinte = TEINTES[rang % len(TEINTES)]
        trace = " ".join(f"{_x(t, debut, fin):.1f},{y(v):.1f}" for t, v in sorted(points))
        morceaux.append(
            f'<polyline fill="none" stroke="{teinte}" stroke-width="1.6" points="{trace}">'
            f"<title>{html.escape(nom)}</title></polyline>"
        )
    morceaux.append("</svg>")
    legende = " ".join(
        f'<span class="cle"><i style="background:{TEINTES[rang % len(TEINTES)]}"></i>'
        f"{html.escape(nom)}</span>"
        for rang, (nom, _) in enumerate(series)
    )
    return (
        f'<section class="graphique"><h2>{html.escape(titre)} <small>{html.escape(unite)}</small>'
        f'</h2><p class="legende">{legende}</p>{"".join(morceaux)}</section>'
    )


def _dit(moment: Moment, zone: Any) -> str:
    debut = moment.debut.astimezone(zone).strftime("%H:%M:%S")
    fin = moment.fin.astimezone(zone).strftime("%H:%M:%S")
    qui = moment.page or f"salle {moment.salle}"
    return f"{debut} → {fin} ({moment.duree_s:.0f} s, {qui}), pire trou {moment.pire_ms:.0f} ms"


def page(
    titre: str,
    debut: datetime,
    fin: datetime,
    zone: Any,
    releves: list[dict[str, Any]],
    fenetres: dict[int, list[Fenetre]],
    moments: list[Moment],
    evenements: list[Evenement],
) -> str:
    """La page entière: le résumé des moments, puis les graphiques."""

    def courbe(titre: str, unite: str, series: list[Serie]) -> str:
        return graphique(titre, unite, series, debut, fin, moments, evenements, zone)

    def un_moteur(releve: dict[str, Any], cle: Callable[[dict[str, Any]], Any]) -> dict:
        return {
            f"salle {moteur.get('salle')}": _nombre(cle(moteur))
            for moteur in releve.get("moteurs") or []
            if isinstance(moteur, dict)
        }

    def disques(releve: dict[str, Any], cle: str, facteur: float = 1.0) -> dict:
        valeurs: dict[str, float | None] = {}
        for nom, disque in (releve.get("disques") or {}).items():
            if isinstance(disque, dict) and not nom.startswith("dm-"):
                brut = _nombre(disque.get(cle))
                valeurs[nom] = brut * facteur if brut is not None else None
        return valeurs

    graphiques = [
        courbe(
            "Images produites par la salle",
            "images par seconde, fenêtres de 5 s",
            [
                (f"salle {salle}", [(f.fin, f.images / 5) for f in liste])
                for salle, liste in fenetres.items()
            ],
        ),
        courbe(
            "Pire trou entre deux images",
            "ms",
            [
                (f"salle {salle}", [(f.fin, f.pire_ms) for f in liste])
                for salle, liste in fenetres.items()
            ],
        ),
        courbe(
            "Moteur",
            "% d'un cœur",
            series_des_releves(releves, lambda r: un_moteur(r, lambda m: m.get("cpu_pct"))),
        ),
        courbe(
            "Attente",
            "ms par relevé de 2 s",
            series_des_releves(
                releves,
                lambda r: {
                    **{
                        f"disque, {nom}": _nombre(valeur)
                        for nom, valeur in un_moteur(
                            r, lambda m: (m.get("disque_attente_ms") or {}).get("some")
                        ).items()
                    },
                    "disque, machine": _nombre(
                        ((r.get("pression_ms") or {}).get("io") or {}).get("full")
                    ),
                    "processeur, machine": _nombre(
                        ((r.get("pression_ms") or {}).get("cpu") or {}).get("some")
                    ),
                    "mémoire, machine": _nombre(
                        ((r.get("pression_ms") or {}).get("memory") or {}).get("some")
                    ),
                },
            ),
        ),
        courbe("SSD occupé", "%", series_des_releves(releves, lambda r: disques(r, "occupe_pct"))),
        courbe(
            "SSD, durée d'une opération",
            "ms",
            series_des_releves(
                releves,
                lambda r: {
                    **{f"lecture {n}": v for n, v in disques(r, "lecture_ms").items()},
                    **{f"écriture {n}": v for n, v in disques(r, "ecriture_ms").items()},
                },
            ),
        ),
        courbe(
            "SSD, débit",
            "Mio/s",
            series_des_releves(
                releves,
                lambda r: {
                    **{f"lu {n}": v for n, v in disques(r, "lu_kio_s", 1 / 1024).items()},
                    **{f"écrit {n}": v for n, v in disques(r, "ecrit_kio_s", 1 / 1024).items()},
                },
            ),
        ),
        courbe(
            "NAS",
            "ms par opération",
            series_des_releves(
                releves,
                lambda r: {
                    f"aller-retour {nom}": _nombre(m.get("aller_retour_ms"))
                    for nom, m in (r.get("nfs") or {}).items()
                    if isinstance(m, dict)
                },
            ),
        ),
        courbe(
            "Carte graphique",
            "% occupée",
            series_des_releves(
                releves, lambda r: {"occupée": _nombre((r.get("gpu") or {}).get("occupe_pct"))}
            ),
        ),
        courbe(
            "Mémoire",
            "Gio",
            series_des_releves(
                releves,
                lambda r: {
                    "disponible": _divise(r.get("memoire_dispo_mio"), 1024),
                    "cache de fichiers": _divise((r.get("memoire") or {}).get("cache_mio"), 1024),
                },
            ),
        ),
        courbe(
            "Le jeu en mémoire",
            "% du fichier",
            series_des_releves(
                releves,
                lambda r: un_moteur(r, lambda m: (m.get("jeu") or {}).get("en_memoire_pct")),
            ),
        ),
        courbe(
            "Réseau",
            "Mio/s",
            series_des_releves(
                releves,
                lambda r: {
                    f"{sens} {nom}": _divise(valeurs[rang], 1024)
                    for nom, valeurs in (r.get("reseau_kio_s") or {}).items()
                    if isinstance(valeurs, list) and len(valeurs) == 2
                    for rang, sens in ((0, "reçu"), (1, "envoyé"))
                },
            ),
        ),
        courbe(
            "Températures",
            "°C",
            series_des_releves(
                releves,
                lambda r: {
                    nom: _nombre(valeur)
                    for nom, valeur in (r.get("capteurs") or {}).items()
                    if nom in ("k10temp/Tctl", "amdgpu/edge", "amdgpu/junction", "nvme/Composite")
                },
            ),
        ),
    ]
    lignes = "".join(
        f"<li><b>{html.escape(_dit(moment, zone))}</b><ul>"
        + "".join(f"<li>{html.escape(dit)}</li>" for dit in moment.constats)
        + "</ul></li>"
        for moment in moments
    )
    return _COQUILLE.format(
        titre=html.escape(titre),
        plage=html.escape(
            f"{debut.astimezone(zone):%Y-%m-%d %H:%M:%S} → {fin.astimezone(zone):%H:%M:%S}"
        ),
        moments=lignes or "<li>Aucun moment difficile.</li>",
        graphiques="".join(graphiques),
    )


def _divise(valeur: object, par: float) -> float | None:
    nombre = _nombre(valeur)
    return nombre / par if nombre is not None else None


_COQUILLE = """<!doctype html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{titre}</title>
<style>
:root {{ --fond:#fbfbf8; --encre:#1d1d1b; --doux:#6b6b66; --trait:#d9d9d2; --moment:#e4572e2e; }}
@media (prefers-color-scheme: dark) {{
  :root {{ --fond:#141413; --encre:#ececE6; --doux:#9a9a93; --trait:#3a3a36; --moment:#e4572e40; }}
}}
body {{ margin:0; padding:16px; background:var(--fond); color:var(--encre);
       font:14px/1.45 system-ui, sans-serif; }}
main {{ max-width:1140px; margin:0 auto; }}
h1 {{ font-size:20px; margin:0 0 4px; }} h2 {{ font-size:15px; margin:18px 0 2px; }}
h2 small, .plage, .legende {{ color:var(--doux); font-weight:400; }}
svg {{ width:100%; height:auto; display:block; }}
.moment {{ fill:var(--moment); }} .evenement {{ stroke:var(--doux); stroke-dasharray:3 3; }}
.axe {{ stroke:var(--trait); }} .graduation {{ fill:var(--doux); font-size:11px; }}
.cle {{ margin-right:12px; white-space:nowrap; }}
.cle i {{ display:inline-block; width:10px; height:10px; margin-right:4px; border-radius:2px; }}
ul {{ margin:4px 0 10px; padding-left:20px; }}
</style></head>
<body><main>
<h1>{titre}</h1><p class="plage">{plage}, heure de Paris. Les moments difficiles sont grisés,
les événements des salles en pointillés (survoler pour lire).</p>
<h2>Moments difficiles</h2><ul>{moments}</ul>
{graphiques}
</main></body></html>
"""
