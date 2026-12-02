import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { CONSOLE_CODES } from "../lib/consoles";
import {
  BOITE,
  BOITE_ICONE,
  CONSOLES_DESSINEES,
  classesDe,
  formesDe,
  iconeDe,
  type Forme,
} from "../lib/dessin-consoles";
import { ConsoleLancement, IconeConsole } from "./ConsoleLancement";

const svgDe = (code: string | undefined, places: readonly number[] = []) =>
  render(<ConsoleLancement console={code} places={places} />).container.querySelector("svg");
const iconeSvg = (code: string | undefined) =>
  render(<IconeConsole console={code} />).container.querySelector("svg");

/** Les coins d'une forme, pour savoir si elle tient dans sa boîte. Un chemin
 * donne ses couples « x,y », rayons d'arc compris : ils sont petits et
 * positifs, ils tiennent toujours. */
function coins(f: Forme): [number, number][] {
  switch (f.t) {
    case "r":
      return [
        [f.x, f.y],
        [f.x + f.w, f.y + f.h],
      ];
    case "p":
      return f.pts.map(([x, y]) => [x, y]);
    case "e":
      return [
        [f.cx - f.rx, f.cy - f.ry],
        [f.cx + f.rx, f.cy + f.ry],
      ];
    case "a":
      return [...f.d.matchAll(/(-?[\d.]+),(-?[\d.]+)/g)].map((m) => [Number(m[1]), Number(m[2])]);
    case "g":
      return f.kids.flatMap(coins);
  }
}

describe("le jeu entre dans sa console (ADR D58)", () => {
  it("dessine chaque console du manifeste, décorative", () => {
    // Une console du manifeste sans dessin n'aurait ni console au
    // chargement ni petite console devant sa rangée, sans un mot : le
    // dessin et l'icône rendent `null` (PlayStation, 2 décembre 2026).
    expect([...CONSOLES_DESSINEES].sort()).toEqual([...CONSOLE_CODES].sort());
    for (const code of CONSOLE_CODES) {
      const svg = svgDe(code, [1]);
      expect(svg, code).not.toBeNull();
      expect(svg?.dataset.console).toBe(code);
      expect(svg?.getAttribute("aria-hidden")).toBe("true");
      expect(svg?.classList.contains("rt-lancement")).toBe(true);
      expect(svg?.querySelectorAll("rect, polygon, ellipse, path").length, code).toBeGreaterThan(
        20,
      );
      expect(iconeSvg(code)?.querySelectorAll("rect, polygon").length, code).toBeGreaterThan(2);
    }
  });

  it("ne dessine rien pour une console sans dessin ou inconnue", () => {
    for (const code of [undefined, "?", "zzz", ""]) {
      expect(svgDe(code), String(code)).toBeNull();
      expect(iconeSvg(code), String(code)).toBeNull();
    }
  });

  it("chaque petite console a sa propre silhouette", () => {
    // La petite console nomme la rangée avant son titre : deux consoles qui
    // partagent la sienne se confondraient (la PS3 et la PS4 sont toutes deux
    // noires et couchées). Les dessinées sont celles du manifeste (plus haut).
    const silhouettes = CONSOLES_DESSINEES.map((code) => JSON.stringify(iconeDe(code)));
    expect(new Set(silhouettes).size).toBe(CONSOLE_CODES.length);
  });

  it("chaque dessin tient dans sa boîte, sa petite console dans la sienne", () => {
    // Une forme hors de la boîte serait coupée par le cadre du SVG.
    const dedans = (b: { w: number; h: number }) => (p: [number, number]) =>
      p[0] >= 0 && p[1] >= 0 && p[0] <= b.w && p[1] <= b.h;
    for (const code of CONSOLES_DESSINEES) {
      const hors = formesDe(code, [1, 2, 3, 4])
        .flatMap(coins)
        .filter((p) => !dedans(BOITE)(p));
      expect(hors, code).toEqual([]);
      expect(
        iconeDe(code)
          .flatMap(coins)
          .filter((p) => !dedans(BOITE_ICONE)(p)),
        code,
      ).toEqual([]);
    }
    // Le jumeau : un rectangle qui déborde est vu.
    expect(
      coins({ t: "r", x: 120, y: 0, w: 9, h: 4, f: "#000" }).filter((p) => !dedans(BOITE)(p)),
    ).toHaveLength(1);
  });

  it("la GameCube éclaire la prise de chaque joueur assis, et elle seule", () => {
    const svg = svgDe("gc", [1, 3])!;
    const prises = [...svg.querySelectorAll(".lancement-gc-prise")].map((g) =>
      [...g.classList].find((c) => /prise-\d/.test(c)),
    );
    expect(prises).toEqual(["lancement-gc-prise-1", "lancement-gc-prise-3"]);
    expect(svg.querySelector(".lancement-gc-prise-1 rect")?.getAttribute("fill")).toBe("var(--p1)");
    // Le jumeau : personne d'assis, aucune prise allumée.
    expect(svgDe("gc", [])!.querySelectorAll(".lancement-gc-prise")).toHaveLength(0);
  });

  it("l'anneau de la Xbox 360 s'allume d'un quart par joueur assis", () => {
    const svg = svgDe("x360", [2, 4])!;
    const vert = (n: number) =>
      svg.querySelector(`.lancement-x-quart-${n} path`)?.getAttribute("fill") === "#7cff4f";
    expect([1, 2, 3, 4].map(vert)).toEqual([false, true, false, true]);
    expect(svg.querySelectorAll(".lancement-x-quart.lancement-libre")).toHaveLength(2);
  });

  it("la Switch 2 dessine les quatre places, à la couleur des joueurs assis", () => {
    const svg = svgDe("switch2", [2])!;
    const couleur = (n: number) =>
      svg.querySelector(`.lancement-sw2-barre-${n} rect`)?.getAttribute("fill");
    expect(couleur(2)).toBe("var(--p2)");
    for (const n of [1, 3, 4]) {
      expect(couleur(n), String(n)).not.toMatch(/--p/);
      expect(
        svg.querySelector(`.lancement-sw2-barre-${n}`)?.classList.contains("lancement-libre"),
      ).toBe(true);
    }
  });

  // Les PlayStation n'ont pas de voyant par manette : la console éclaire
  // une prise par joueur assis, à sa couleur, comme la GameCube, et laisse
  // les autres éteintes. La PS2 a deux prises ; ses quatre places passent
  // par l'adaptateur quatre joueurs (multitap, D4), dessiné à côté d'elle.
  // La PS3 éclaire ses quatre ports USB de face, la PS4 les quatre segments
  // de sa barre de lumière.
  for (const [code, piece] of [
    ["ps2", "lancement-ps2-prise"],
    ["ps3", "lancement-ps3-port"],
    ["ps4", "lancement-ps4-barre"],
  ] as const) {
    it(`la ${code} éclaire la place de chaque joueur assis, à sa couleur`, () => {
      const svg = svgDe(code, [1, 4])!;
      const couleur = (n: number) =>
        svg.querySelector(`.${piece}-${n} :is(rect, polygon)`)?.getAttribute("fill");
      expect(couleur(1)).toBe("var(--p1)");
      expect(couleur(4)).toBe("var(--p4)");
      for (const n of [2, 3]) {
        expect(couleur(n), String(n)).toBeTruthy();
        expect(couleur(n), String(n)).not.toMatch(/--p/);
        expect(svg.querySelector(`.${piece}-${n}`)?.classList.contains("lancement-libre")).toBe(
          true,
        );
      }
      // Le jumeau : personne d'assis, quatre places libres, aucune couleur.
      const vide = svgDe(code, [])!;
      expect(vide.querySelectorAll(`.${piece}.lancement-libre`)).toHaveLength(4);
      expect(vide.querySelector(`.${piece} [fill^="var(--p"]`)).toBeNull();
    });
  }

  it("chaque découpe nommée par un groupe est déclarée", () => {
    for (const code of CONSOLES_DESSINEES) {
      const svg = svgDe(code, [1, 2, 3, 4])!;
      for (const g of svg.querySelectorAll("g[clip-path]")) {
        const id = /url\(#(.+)\)/.exec(g.getAttribute("clip-path") ?? "")?.[1];
        expect(id && svg.querySelector(`clipPath[id="${id}"]`), `${code} ${id}`).toBeTruthy();
      }
    }
  });
});

// Par une fonction et non `new URL("…", import.meta.url)` écrit en entier :
// Vite réécrit cette forme littérale en adresse de ressource (`Lobby.test`).
const ici = (relatif: string) => new URL(relatif, import.meta.url).pathname;
/* Les modules de Node sont importés à l'exécution, comme dans `Lobby.test`:
   la page n'a pas les types de Node. */
type Fs = { readFileSync: (chemin: string, codage: "utf-8") => string };
const fs = (await import(/* @vite-ignore */ `node:${"fs"}`)) as Fs;

describe("la feuille de l'effet « lancement »", () => {
  const css = fs.readFileSync(ici("../effets.css"), "utf-8");

  it("anime chaque pièce mobile dessinée, et seulement sous l'effet", () => {
    // Chaque classe animée d'un dessin a sa règle sous `.fx-lancement` : une
    // pièce sans règle resterait figée dans sa pose de repos.
    const animees = new Set(
      CONSOLES_DESSINEES.flatMap((code) => classesDe(formesDe(code, [1, 2, 3, 4]))).filter(
        (c) =>
          !/^lancement-(libre|sw-fente|x-fente|gc-prise|x-quart|sw2-barre|ps2-fente|ps2-prise|ps3-fente|ps3-port|ps4-fente|ps4-barre)$/.test(
            c,
          ),
      ),
    );
    for (const classe of animees)
      expect(css, classe).toMatch(
        new RegExp(`\\.fx-lancement \\.rt-lancement[^{]*\\.${classe}\\b`),
      );
    // Le jumeau : aucune animation de la console sans l'effet.
    const horsEffet = css
      .split("}")
      .filter(
        (r) => /\.rt-lancement/.test(r) && /animation/.test(r) && !/\.fx-lancement|reduced/.test(r),
      );
    expect(horsEffet).toEqual([]);
  });

  it("chaque pièce que la feuille nomme est dessinée", () => {
    // L'autre sens : une règle dont la classe est mal écrite, ou dont la
    // pièce a quitté le dessin, ne fait rien et ne se voit pas à l'écran.
    const dessinees = new Set(
      CONSOLES_DESSINEES.flatMap((code) => [
        ...classesDe(formesDe(code, [1, 2, 3, 4])),
        ...classesDe(formesDe(code, [])),
      ]),
    );
    const orphelines = (feuille: string) =>
      [...new Set(feuille.match(/\.lancement-[a-z0-9-]+/g) ?? [])]
        .map((c) => c.slice(1))
        .filter((c) => !dessinees.has(c));
    expect(orphelines(css)).toEqual([]);
    // Le jumeau : une pièce qu'aucun dessin ne porte est nommée.
    expect(orphelines(".rt-lancement .lancement-ps5-disque { opacity: 0; }")).toEqual([
      "lancement-ps5-disque",
    ]);
  });

  it("au repos, les pièces mobiles sont cachées : la pose finale", () => {
    for (const piece of [
      "lancement-gc-ouvert",
      "lancement-gc-disque",
      "lancement-wii-disque",
      "lancement-sw-eclair",
      "lancement-sw-carte",
      "lancement-x-disque",
      "lancement-ps2-disque",
      "lancement-ps2-dedans",
      "lancement-ps3-disque",
      "lancement-ps4-disque",
    ])
      expect(css, piece).toMatch(
        new RegExp(`\\.rt-lancement[^{]*\\.${piece}[^{]*\\{[^}]*opacity: 0`),
      );
  });

  it("le mouvement réduit coupe toute animation de la console", () => {
    const reduit = css.slice(css.indexOf("@media (prefers-reduced-motion: reduce)"));
    expect(reduit).toMatch(/\.rt-lancement \*/);
  });
});
