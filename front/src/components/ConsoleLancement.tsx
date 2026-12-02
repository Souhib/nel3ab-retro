/**
 * Le jeu entre dans sa console : sur l'écran de chargement, la console du
 * jeu lancé, en pixels (ADR D58, choix du propriétaire du 28 novembre 2026).
 *
 * Le disque, la carte ou le mini-disque entre, la console s'allume, puis les
 * places des joueurs assis s'éclairent. Chaque console du manifeste a son
 * dessin (`ConsoleLancement.test` le vérifie) : la console « à classer » et un
 * code inconnu n'en ont pas. L'écran de chargement couvre la zone
 * de jeu tant qu'aucune image n'est peinte, et disparaît à la première : la
 * console ne passe jamais sur l'image. Sans l'effet « lancement » (niveau
 * sobre) ou en mouvement réduit, la pose finale seule, immobile : le jeu est
 * dans la console, elle est allumée. Une console sans dessin (« à classer »)
 * ne montre rien.
 *
 * Le dessin vient de `lib/dessin-consoles` ; les animations de `effets.css`.
 * Décoratif : le titre de l'écran dit déjà quel jeu se charge.
 */
import { createElement, type ReactNode } from "react";
import {
  BOITE,
  BOITE_ICONE,
  DECOUPES,
  estDessinee,
  formesDe,
  iconeDe,
  type Forme,
} from "../lib/dessin-consoles";

/** Une forme du dessin, en SVG. */
export function rendre(f: Forme, cle: number): ReactNode {
  switch (f.t) {
    case "r":
      return <rect key={cle} className={f.c} x={f.x} y={f.y} width={f.w} height={f.h} fill={f.f} />;
    case "p":
      return (
        <polygon
          key={cle}
          className={f.c}
          points={f.pts.map((p) => p.join(",")).join(" ")}
          fill={f.f}
        />
      );
    case "e":
      return (
        <ellipse key={cle} className={f.c} cx={f.cx} cy={f.cy} rx={f.rx} ry={f.ry} fill={f.f} />
      );
    case "a":
      return <path key={cle} className={f.c} d={f.d} fill={f.f} />;
    case "g":
      return createElement(
        "g",
        { key: cle, className: f.c, clipPath: f.clip ? `url(#${f.clip})` : undefined },
        f.kids.map(rendre),
      );
  }
}

export function ConsoleLancement({
  console: code,
  places,
}: {
  /** Le code de la console du jeu lancé (`gc`, `wii`, `switch`, `switch2`,
   * `x360`, `ps2`, `ps3`, `ps4`), ou rien quand la page ne le sait pas. */
  console: string | undefined;
  /** Les places tenues de la salle, 1 à 4. */
  places: readonly number[];
}) {
  if (!estDessinee(code)) return null;
  return (
    <svg
      className="rt-lancement n3-console-lancement"
      data-console={code}
      viewBox={`0 0 ${BOITE.w} ${BOITE.h}`}
      shapeRendering="crispEdges"
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        {Object.entries(DECOUPES).map(([id, b]) => (
          <clipPath key={id} id={id}>
            <rect x={b.x} y={b.y} width={b.w} height={b.h} />
          </clipPath>
        ))}
      </defs>
      {formesDe(code, places).map(rendre)}
    </svg>
  );
}

/** La petite console du titre d'une rangée (« Une rangée, une console »,
 * ADR D58) : rien pour une console sans dessin. Décorative, le titre dit
 * son nom. */
export function IconeConsole({ console: code }: { console: string | undefined }) {
  if (!estDessinee(code)) return null;
  return (
    <svg
      className="n3-icone-console"
      data-console={code}
      viewBox={`0 0 ${BOITE_ICONE.w} ${BOITE_ICONE.h}`}
      shapeRendering="crispEdges"
      aria-hidden="true"
      focusable="false"
    >
      {iconeDe(code).map(rendre)}
    </svg>
  );
}
