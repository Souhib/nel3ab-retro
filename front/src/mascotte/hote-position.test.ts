/**
 * La classe d'hôte d'Aïn ne déplace jamais sa maison (29 novembre 2026).
 *
 * `poserMascotte` ajoute `rt-mascotte-hote` à l'hôte d'une scène. Jusqu'au
 * 29 novembre 2026, `effets.css` lui donnait `position: relative` avec la
 * force d'une classe, et la feuille venait après `cadre.css` dans la page.
 * Le bord du panneau sous l'image (`.n3-panneau-bord`, `position: absolute`)
 * devenait donc un bloc de 64 × 75 px dans le flux, au-dessus des places, à
 * la première arrivée d'un joueur : la rangée descendait de 75 px, hors du
 * panneau de 88 px qui coupe ce qui dépasse, et ne revenait plus. Le
 * propriétaire l'a vu le soir même : « en bas ça disparaît (...) là où ça
 * indique les players ça revient pas ».
 *
 * L'essai lit la cascade de la page CONSTRUITE (`index.html` du worker),
 * dans l'ordre où le navigateur la reçoit : une feuille rangée autrement ici
 * qu'à la construction ne prouverait rien. jsdom en applique la spécificité,
 * `:where()` compris. `cadre.mjs` (`places-apres-arrivee`) le vérifie dans
 * Chrome, avec une vraie arrivée.
 */
import { afterEach, describe, expect, it } from "vitest";
import { HOTE } from "./index";

/* Les modules de Node sont importés à l'exécution, comme dans `regie.test.ts`:
   la page n'a pas les types de Node, et ne doit pas les avoir. */
type Fs = {
  readFileSync: (chemin: string, codage: "utf-8") => string;
  readdirSync: (chemin: string) => string[];
};
const fs = (await import(/* @vite-ignore */ `node:${"fs"}`)) as Fs;
const ici = (relatif: string) => new URL(relatif, import.meta.url).pathname;

const BUILT = fs.readFileSync(ici("../../../core/crates/worker/src/page/index.html"), "utf-8");
const FEUILLES = [...BUILT.matchAll(/<style[^>]*>([\s\S]*?)<\/style>/g)].map((m) => m[1] ?? "");

/** Les maisons qu'une page de la salle monte, par la classe qui les place.
 * `dans` : le parent dont la règle a besoin. */
const MAISONS: { hote: string; classe: string; dans?: string }[] = [
  { hote: "bord-panneau", classe: "n3-panneau-bord", dans: "n3-panneau" },
  { hote: "coin", classe: "n3-coin-scene" },
  { hote: "ouverture", classe: "n3-coin-scene" },
  { hote: "plateau", classe: "n3-plateau" },
  { hote: "plateau", classe: "n3-plein-plateau" },
  { hote: "barre", classe: "n3-barre-tete" },
  { hote: "barre", classe: "n3-salle-tete" },
  { hote: "logo", classe: "n3-avant-maison" },
];

function poser(m: (typeof MAISONS)[number]) {
  const parent = document.createElement("section");
  if (m.dans) {
    parent.className = m.dans;
    parent.dataset.forme = "sous";
  }
  const el = document.createElement("div");
  el.className = m.classe;
  el.dataset.hote = m.hote;
  parent.append(el);
  document.body.append(parent);
  return el;
}
const position = (el: Element) => getComputedStyle(el).position;

describe("la classe d'hôte d'Aïn", () => {
  afterEach(() => {
    document.head.innerHTML = "";
    document.body.innerHTML = "";
  });
  const chargerLaPage = () => {
    expect(FEUILLES.length, "la page construite n'a pas de feuille").toBeGreaterThan(0);
    for (const css of FEUILLES) {
      const style = document.createElement("style");
      style.textContent = css;
      document.head.append(style);
    }
  };

  it("garde le bord du panneau en dehors du flux, sous Aïn comme sans lui", () => {
    chargerLaPage();
    const bord = poser(MAISONS[0]);
    // La précondition : la règle du bord est lue. Sans elle, l'essai
    // passerait sur une page sans feuille.
    expect(position(bord)).toBe("absolute");
    bord.classList.add(HOTE);
    expect(position(bord)).toBe("absolute");
  });

  it("ne change la position d'aucune maison qui en a une, et place les autres", () => {
    chargerLaPage();
    for (const m of MAISONS) {
      const el = poser(m);
      const avant = position(el);
      el.classList.add(HOTE);
      // Une maison sans position à elle devient le repère de ses sols ;
      // une maison placée par sa feuille le reste.
      expect(position(el), `${m.classe} (${m.hote})`).toBe(avant === "static" ? "relative" : avant);
    }
  });

  it("place une maison qui n'a pas de position à elle (le jumeau)", () => {
    chargerLaPage();
    const nue = poser({ hote: "logo", classe: "sans-regle" });
    expect(position(nue)).toBe("static");
    nue.classList.add(HOTE);
    expect(position(nue)).toBe("relative");
  });

  it("connaît chaque maison que les composants posent", () => {
    // Une maison nouvelle doit entrer dans la liste, sinon sa position sous
    // Aïn n'est jamais lue.
    const dossier = ici("../components/");
    const connues = new Set(MAISONS.map((m) => m.classe));
    const vues: string[] = [];
    for (const nom of fs.readdirSync(dossier)) {
      if (!nom.endsWith(".tsx") || nom.includes(".test.")) continue;
      const source = fs.readFileSync(`${dossier}${nom}`, "utf-8");
      for (const balise of source.match(
        /<(?:[a-z]+|Mascotte)\b[^<>]*\b(?:data-hote|hote)="[^"]+"[^<>]*>/g,
      ) ?? []) {
        const classe = /className="([^"\s]+)/.exec(balise)?.[1];
        vues.push(`${nom}: ${classe ?? "sans classe"}`);
        expect(classe && connues.has(classe), `${nom} pose une maison inconnue : ${balise}`).toBe(
          true,
        );
      }
    }
    // Le jumeau : la recherche trouve bien les maisons de la salle.
    expect(vues.length, vues.join("\n")).toBeGreaterThanOrEqual(7);
  });
});
