import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { CONSOLES_DESSINEES, classesDe, formesDe } from "../lib/dessin-consoles";
import { ConsoleLancement } from "./ConsoleLancement";

const svgDe = (code: string | undefined, places: readonly number[] = []) =>
  render(<ConsoleLancement console={code} places={places} />).container.querySelector("svg");

describe("le jeu entre dans sa console (ADR D58)", () => {
  it("dessine chacune des cinq consoles, décorative", () => {
    for (const code of CONSOLES_DESSINEES) {
      const svg = svgDe(code, [1]);
      expect(svg, code).not.toBeNull();
      expect(svg?.dataset.console).toBe(code);
      expect(svg?.getAttribute("aria-hidden")).toBe("true");
      expect(svg?.classList.contains("rt-lancement")).toBe(true);
      expect(svg?.querySelectorAll("rect, polygon, ellipse, path").length, code).toBeGreaterThan(
        20,
      );
    }
  });

  it("ne dessine rien pour une console sans dessin ou inconnue", () => {
    for (const code of [undefined, "?", "ps2", ""]) expect(svgDe(code), String(code)).toBeNull();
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
        (c) => !/^lancement-(libre|sw-fente|x-fente|gc-prise|x-quart|sw2-barre)$/.test(c),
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

  it("au repos, les pièces mobiles sont cachées : la pose finale", () => {
    for (const piece of [
      "lancement-gc-ouvert",
      "lancement-gc-disque",
      "lancement-wii-disque",
      "lancement-sw-eclair",
      "lancement-sw-carte",
      "lancement-x-disque",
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
