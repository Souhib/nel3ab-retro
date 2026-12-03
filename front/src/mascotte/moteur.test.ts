/**
 * Le moteur d'Aïn : le décor lu dans le DOM, et le planificateur qui refuse
 * un trajet qui toucherait l'image. L'essai rouge fait grandir l'image sur
 * le chemin d'un bond.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  boiteAin,
  imageDe,
  interp,
  lireDecor,
  MARGE_PX,
  Plan,
  SansAncre,
  touche,
  verifier,
  type Ancre,
  type Boite,
  type Decor,
  type Point,
  type Zone,
} from "./moteur";

const ancre = (x: number, y: number, w: number, h: number): Ancre => ({
  x,
  y,
  w,
  h,
  cx: x + w / 2,
  cy: y + h / 2,
  droite: x + w,
  bas: y + h,
});
const boite = (a: Ancre, m = 0): Boite => [a.x - m, a.y - m, a.droite + m, a.bas + m];

/** Un décor écrit : l'image en haut à gauche, le logo en bas à droite, un
 * sol commun sous les deux. Unité : 2 px par pixel d'Aïn. */
function decor(o: { image?: Ancre | null; ancres?: Record<string, Ancre> } = {}): Decor {
  const image = o.image === undefined ? ancre(0, 0, 400, 300) : o.image;
  const zones = (): Zone[] => (image ? [{ nom: "image", b: boite(image, MARGE_PX + 0.6) }] : []);
  return {
    c: 2,
    tete: false,
    maison: [600, 500],
    logo: [490, 450],
    largeur: 800,
    ancre: (nom) => o.ancres?.[nom] ?? null,
    zones,
    sols: () => [{ nom: "bas", x0: 0, x1: 800, y: 500 }],
    passages: () => [],
    image: () => image,
  };
}

describe("le planificateur", () => {
  it("accepte un bond libre, loin de l'image", () => {
    const P = new Plan(decor(), "essai");
    P.sortir(60).aller([450, 500]).rentre();
    expect(verifier(P)).toBe(true);
    expect(P.refus).toBeNull();
  });

  it("ROUGE : l'image grandit jusque sur le chemin, le plan est refusé", () => {
    // Le même trajet ; l'image descend jusqu'à 470 px, au-dessus du sol.
    const P = new Plan(decor({ image: ancre(0, 0, 520, 470) }), "essai");
    P.sortir(60).aller([450, 500]).rentre();
    expect(verifier(P)).toBe(false);
    expect(P.refus).toMatch(/l'image du jeu/);
  });

  it("abaisse un arc qui touche l'image plutôt que de refuser", () => {
    // L'image finit à 420 px : un grand arc y monte, un arc plat passe.
    const P = new Plan(decor({ image: ancre(300, 0, 200, 380) }), "essai");
    P.sortir(60).saute([350, 500], 400, 60);
    expect(verifier(P)).toBe(true);
    expect(P.abaisses).toBeGreaterThan(0);
    // Jumeau : sans image, l'arc reste entier.
    const libre = new Plan(decor({ image: null }), "essai");
    libre.sortir(60).saute([350, 500], 400, 60);
    expect(verifier(libre)).toBe(true);
    expect(libre.abaisses).toBe(0);
  });

  it("ne vérifie pas Aïn tant qu'il est dans le logo", () => {
    // L'image recouvre la maison : tant qu'il ne sort pas, rien ne touche.
    const d = decor({ image: ancre(560, 440, 80, 80) });
    const dedans = new Plan(d, "essai").tient(300, { oeil: "heureux" });
    expect(verifier(dedans)).toBe(true);
    const dehors = new Plan(d, "essai").sortir(60).tient(300);
    expect(verifier(dehors)).toBe(false);
  });

  it("vérifie aussi sa bulle", () => {
    // Une zone juste au-dessus de sa tête : Aïn passe, sa bulle non.
    const d = decor({ image: null });
    const tete = boiteAin(d, {}, "1", [300, 500]).b;
    const Z: Zone[] = [{ nom: "texte", b: [tete[0], tete[1] - 30, tete[2], tete[1] - 2] }];
    const sans = new Plan(
      d,
      "essai",
      {},
      { pose: {}, pied: [300, 500], scene: "x", enLair: false },
    );
    sans.tient(200, { oeil: "ouvert" });
    expect(verifier(sans, Z)).toBe(true);
    const avec = new Plan(
      d,
      "essai",
      {},
      { pose: {}, pied: [300, 500], scene: "x", enLair: false },
    );
    avec.tient(200, { oeil: "ouvert", fx: [{ t: "excl", c: "R" }] });
    expect(verifier(avec, Z)).toBe(false);
    expect(avec.refus).toMatch(/sa bulle/);
  });

  it("vérifie un objet que porte Aïn, sur sa trajectoire réelle", () => {
    // La cartouche sur sa tête monte au-dessus de lui : une zone haute
    // la touche, pas Aïn.
    const d = decor({ image: null });
    const A = boiteAin(d, {}, "1", [300, 500]).b;
    const Z: Zone[] = [{ nom: "controle", b: [0, A[1] - 14, 800, A[1] - 1] }];
    const P = new Plan(d, "essai", {}, { pose: {}, pied: [300, 500], scene: "x", enLair: false });
    P.tient(200);
    expect(verifier(P, Z)).toBe(true);
    P.objet("cartouche", 0, 200, null, null, { sur: "tete" });
    expect(verifier(P, Z)).toBe(false);
    expect(P.refus).toMatch(/cartouche/);
  });
});

describe("le plan", () => {
  it("une ancre absente lève SansAncre, pour passer à la version suivante", () => {
    const P = new Plan(decor(), "essai");
    expect(() => P.pt("start-3")).toThrow(SansAncre);
    const Q = new Plan(decor({ ancres: { "start-3": ancre(100, 400, 30, 26) } }), "essai");
    expect(Q.pt("start-3")).toEqual([115, 400]);
  });

  it("un bond monte en arc et finit où il vise", () => {
    const p = {
      t0: 0,
      t1: 100,
      de: [0, 100] as Point,
      vers: [100, 100] as Point,
      arc: 20,
      ease: "lin" as const,
    };
    expect(interp(p, 0)).toEqual([0, 100]);
    expect(interp(p, 50)).toEqual([50, 80]);
    expect(interp(p, 100)).toEqual([100, 100]);
  });

  it("part de là où il attendait quand il était dehors", () => {
    const P = new Plan(
      decor(),
      "essai",
      {},
      { pose: { forme: "e" }, pied: [200, 500], scene: "arret", enLair: false },
    );
    expect(P.depuisDehors).toBe(true);
    expect(P.pos).toEqual([200, 500]);
    expect(P.dehorsA(0)).toBe(true);
    P.rentre();
    expect(P.pos).toEqual([600, 500]);
  });

  it("retombe sur le sol quand une scène l'a coupé en l'air", () => {
    const P = new Plan(
      decor(),
      "essai",
      {},
      { pose: {}, pied: [200, 440], scene: "x", enLair: true },
    );
    expect(P.pos).toEqual([200, 500]);
    expect(P.t).toBeGreaterThan(0);
  });
});

describe("le décor lu dans la page", () => {
  const rects = new Map<Element, Ancre>();
  afterEach(() => {
    rects.clear();
    vi.restoreAllMocks();
    document.body.innerHTML = "";
  });
  function page(sansImage: "oui" | "non") {
    document.body.innerHTML = `
      <div data-cadre data-sans-image="${sansImage}">
        <div data-zone-jeu id="zone"><canvas id="screen"></canvas></div>
        <button id="quitter">Quitter</button>
        <button id="cache" hidden>Caché</button>
        <button data-ancre="start-1" id="start">1P</button>
        <span data-texte id="pret">1P PRÊT</span>
        <p data-interdit="ligne" id="ligne">2 joueurs</p>
        <i data-sol="coin" id="sol"></i>
        <div data-hote="coin"><canvas data-ancre="logo" id="logo"></canvas></div>
      </div>`;
    const poser = (id: string, a: Ancre) => rects.set(document.getElementById(id) as Element, a);
    poser("zone", ancre(0, 0, 500, 400));
    poser("screen", ancre(50, 20, 400, 300));
    poser("quitter", ancre(600, 10, 80, 30));
    poser("start", ancre(100, 420, 30, 26));
    poser("pret", ancre(90, 450, 60, 12));
    poser("ligne", ancre(560, 300, 200, 20));
    poser("sol", ancre(540, 380, 240, 2));
    poser("logo", ancre(560, 330, 228, 62));
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(
      function (this: Element) {
        const a = rects.get(this) ?? ancre(0, 0, 0, 0);
        return {
          left: a.x,
          top: a.y,
          width: a.w,
          height: a.h,
          right: a.droite,
          bottom: a.bas,
          x: a.x,
          y: a.y,
          toJSON: () => a,
        } as DOMRect;
      },
    );
    const racine = document.querySelector("[data-cadre]") as HTMLElement;
    return lireDecor(racine, document.getElementById("logo") as Element);
  }

  it("l'image est la toile, plus 4 px, dès qu'une image est peinte", () => {
    const d = page("non");
    const img = d.zones().find((z) => z.nom === "image");
    expect(img?.b[0]).toBeCloseTo(50 - MARGE_PX - 0.6);
    expect(img?.b[3]).toBeCloseTo(320 + MARGE_PX + 0.6);
  });

  it("sans image peinte, l'écran noir n'est pas interdit (le plateau)", () => {
    const d = page("oui");
    expect(d.zones().some((z) => z.nom === "image")).toBe(false);
    expect(imageDe(document)).toBeNull();
  });

  it("les contrôles, la ligne et les mots sont interdits ; les ancres, les sols et le caché non", () => {
    const d = page("non");
    const noms = d
      .zones()
      .map((z) => z.nom)
      .sort();
    expect(noms).toEqual(["controle", "image", "ligne", "texte"]);
    const quitter = d.zones().find((z) => z.nom === "controle");
    expect(quitter && touche(quitter.b, [600, 10, 601, 11])).toBe(true);
  });

  it("l'échelle vient de la taille du logo, la maison de sa fente", () => {
    const d = page("non");
    expect(d.c).toBe(2);
    expect(d.maison).toEqual([560 + 59 * 2, 330 + 25 * 2]);
    expect(d.sols()).toEqual([{ nom: "coin", x0: 540, x1: 780, y: 380 }]);
    expect(d.ancre("start-1")?.cx).toBe(115);
    expect(d.ancre("absente")).toBeNull();
  });

  it("le bouton qui porte sa maison reste un obstacle : Aïn n'en sort pas par-dessus ses mots", () => {
    document.body.innerHTML = `
      <div data-cadre data-sans-image="oui">
        <button id="salle"><span data-hote="barre"><canvas data-ancre="logo" id="tete"></canvas></span>La salle</button>
        <button id="autre">Son</button>
      </div>`;
    rects.set(document.getElementById("salle") as Element, ancre(0, 0, 120, 44));
    rects.set(document.getElementById("tete") as Element, ancre(4, 10, 30, 20));
    rects.set(document.getElementById("autre") as Element, ancre(130, 0, 60, 44));
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(
      function (this: Element) {
        const a = rects.get(this) ?? ancre(0, 0, 0, 0);
        return {
          left: a.x,
          top: a.y,
          width: a.w,
          height: a.h,
          right: a.droite,
          bottom: a.bas,
          x: a.x,
          y: a.y,
          toJSON: () => a,
        } as DOMRect;
      },
    );
    const d = lireDecor(
      document.querySelector("[data-cadre]") as Element,
      document.getElementById("tete") as Element,
      { tete: true },
    );
    // « La salle » porte sa tête, mais ses mots ne doivent pas être
    // couverts : la scène s'y joue en pose, sans sprite (cadre-navigateur,
    // 844×390, 23 novembre 2026).
    expect(
      d
        .zones()
        .map((z) => z.qui)
        .sort(),
    ).toEqual(["#autre", "#salle"]);
  });

  /* Les places START (chantier personnes) : l'ancre `start-N` est le rond
     START, dans le bouton de la place, à côté du nom. Aïn se pose sur le
     haut du rond ; le bouton qui le porte n'est pas un mur, mais ses mots
     (`data-texte`) en sont un. Ancre posée sur le bouton entier, le nom
     n'était protégé par rien, et l'étiquette de « depart » se posait sur
     « 2P libre » (cadre-navigateur, intégration B1, 24 novembre 2026). */
  it("le bouton d'une place qui porte l'ancre de son START n'est pas un mur ; ses mots en sont un", () => {
    document.body.innerHTML = `
      <div data-cadre data-sans-image="oui">
        <button id="port2"><span data-ancre="start-2" id="rond"><span data-texte id="pastille">2P</span></span><span data-texte id="nom">libre</span></button>
        <div data-hote="coin"><canvas data-ancre="logo" id="logo"></canvas></div>
      </div>`;
    rects.set(document.getElementById("port2") as Element, ancre(100, 273, 122, 44));
    rects.set(document.getElementById("rond") as Element, ancre(100, 273, 44, 44));
    rects.set(document.getElementById("pastille") as Element, ancre(112, 287, 20, 16));
    rects.set(document.getElementById("nom") as Element, ancre(150, 273, 27, 20));
    rects.set(document.getElementById("logo") as Element, ancre(0, 600, 228, 62));
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(
      function (this: Element) {
        const a = rects.get(this) ?? ancre(0, 0, 0, 0);
        return {
          left: a.x,
          top: a.y,
          width: a.w,
          height: a.h,
          right: a.droite,
          bottom: a.bas,
          x: a.x,
          y: a.y,
          toJSON: () => a,
        } as DOMRect;
      },
    );
    const d = lireDecor(
      document.querySelector("[data-cadre]") as Element,
      document.getElementById("logo") as Element,
    );
    // Aïn se pose au milieu du haut du rond, pas du bouton entier.
    expect(d.ancre("start-2")?.cx).toBe(122);
    expect(d.ancre("start-2")?.y).toBe(273);
    const zones = d.zones();
    expect(zones.filter((z) => z.nom === "controle")).toEqual([]);
    const mots = zones.filter((z) => z.nom === "texte").map((z) => z.b);
    expect(mots).toHaveLength(2);
    // Le nom, au ras du haut du bouton, est un mur.
    expect(mots.some((b) => touche(b, [150, 270, 160, 273]))).toBe(true);
  });

  it("le contenu d'un <details> fermé ne gêne pas ; ouvert, il gêne", () => {
    document.body.innerHTML = `
      <div data-cadre data-sans-image="oui">
        <details id="autres"><summary id="titre">Autres</summary><button id="mic">Micro</button></details>
        <div data-hote="coin"><canvas id="logo"></canvas></div>
      </div>`;
    rects.set(document.getElementById("titre") as Element, ancre(0, 0, 100, 30));
    rects.set(document.getElementById("mic") as Element, ancre(0, 40, 100, 30));
    rects.set(document.getElementById("logo") as Element, ancre(0, 100, 228, 62));
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(
      function (this: Element) {
        const a = rects.get(this) ?? ancre(0, 0, 0, 0);
        return {
          left: a.x,
          top: a.y,
          width: a.w,
          height: a.h,
          right: a.droite,
          bottom: a.bas,
          x: a.x,
          y: a.y,
          toJSON: () => a,
        } as DOMRect;
      },
    );
    const racine = document.querySelector("[data-cadre]") as Element;
    const logo = document.getElementById("logo") as Element;
    expect(
      lireDecor(racine, logo)
        .zones()
        .map((z) => z.qui),
    ).toEqual(["#titre"]);
    (document.getElementById("autres") as HTMLDetailsElement).open = true;
    expect(
      lireDecor(racine, logo)
        .zones()
        .map((z) => z.qui)
        .sort(),
    ).toEqual(["#mic", "#titre"]);
  });
  it("le plateau n'a pas de logo : ce qui se mesure du logo se mesure d'Aïn, à sa place", () => {
    document.body.innerHTML = `
      <div data-cadre data-sans-image="oui">
        <div data-zone-jeu><p data-texte id="phrase">Bo choisit le jeu.</p>
          <div data-hote="plateau"><span id="plateau"></span></div></div>
      </div>`;
    rects.set(document.getElementById("phrase") as Element, ancre(416, 362, 304, 22));
    rects.set(document.getElementById("plateau") as Element, ancre(500, 400, 256, 96));
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(
      function (this: Element) {
        const a = rects.get(this) ?? ancre(0, 0, 0, 0);
        return {
          left: a.x,
          top: a.y,
          width: a.w,
          height: a.h,
          right: a.droite,
          bottom: a.bas,
          x: a.x,
          y: a.y,
          toJSON: () => a,
        } as DOMRect;
      },
    );
    const racine = document.querySelector("[data-cadre]") as Element;
    const d = lireDecor(racine, document.getElementById("plateau") as Element, {
      plateau: true,
      c: 2.5,
    });
    // Ses pieds au milieu du bas du plateau ; le logo est celui dont il
    // serait le 3 (fente à 48, pieds à 25 lignes du haut).
    expect(d.maison).toEqual([628, 496]);
    expect(d.logo).toEqual([628 - 59 * 2.5, 496 - 25 * 2.5]);
    // Le haut de sa tête est sous la phrase, pas le coin du plateau.
    expect(d.logo[1]).toBeGreaterThan(384);
    expect(d.zones().map((z) => z.nom)).toEqual(["texte"]);
  });

  it("ce qui défile sous le pied collé de la colonne ne gêne pas ; sa part visible, si", () => {
    document.body.innerHTML = `
      <div data-cadre data-sans-image="oui">
        <aside id="side">
          <button id="dessous">Tes touches</button>
          <button id="moitie">Autres réglages</button>
          <button id="dessus">Menu</button>
          <div id="pied" style="position: sticky">
            <div data-hote="coin"><canvas id="logo"></canvas></div></div>
        </aside>
      </div>`;
    rects.set(document.getElementById("pied") as Element, ancre(1000, 740, 304, 161));
    rects.set(document.getElementById("logo") as Element, ancre(1040, 830, 228, 62));
    rects.set(document.getElementById("dessous") as Element, ancre(1012, 800, 280, 40));
    rects.set(document.getElementById("moitie") as Element, ancre(1012, 720, 280, 40));
    rects.set(document.getElementById("dessus") as Element, ancre(1012, 600, 280, 40));
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(
      function (this: Element) {
        const a = rects.get(this) ?? ancre(0, 0, 0, 0);
        return {
          left: a.x,
          top: a.y,
          width: a.w,
          height: a.h,
          right: a.droite,
          bottom: a.bas,
          x: a.x,
          y: a.y,
          toJSON: () => a,
        } as DOMRect;
      },
    );
    const racine = document.querySelector("[data-cadre]") as Element;
    const zones = lireDecor(racine, document.getElementById("logo") as Element).zones();
    expect(zones.map((z) => z.qui)).toEqual(["#moitie", "#dessus"]);
    // De « Autres réglages », seule la part au-dessus du pied gêne.
    expect(zones[0].b[3]).toBeCloseTo(740 + MARGE_PX / 2 + 0.3);
    // Le jumeau : sans pied collé, les trois gênent.
    (document.getElementById("pied") as HTMLElement).style.position = "static";
    expect(
      lireDecor(racine, document.getElementById("logo") as Element)
        .zones()
        .map((z) => z.qui),
    ).toEqual(["#dessous", "#moitie", "#dessus"]);
  });

  /* Le rayonnage de l'écran éteint défile : la cartouche de sa dernière
     rangée, à moitié sous son bas, garde sa boîte entière, et le
     planificateur prenait la part cachée pour un mur. Avec quatre rangées à
     1440 × 900, la bulle de « rayons » la touchait 12 px sous le bas du
     rayonnage, là où rien ne se voit, et la scène jouait sa version courte
     (cadre-navigateur, ecran-choix, 2 décembre 2026). */
  function rayonnage(ecran: string) {
    document.body.innerHTML = `
      <div data-cadre data-sans-image="oui" id="cadre" style="position: relative">
        <section id="rayonnage" style="${ecran}">
          <button id="haut">Mario Party 4</button>
          <button id="moitie">Naruto</button>
          <button id="dessous">Sonic</button>
          <p data-texte id="mot">Lancé hier</p>
          <button id="fixe" style="position: fixed">Fixe</button>
          <button id="absolu" style="position: absolute">Absolu</button>
          <button id="droite">Wii Party</button>
        </section>
        <div data-hote="plateau"><span id="plateau"></span></div>
      </div>`;
    const poser = (id: string, a: Ancre) => rects.set(document.getElementById(id) as Element, a);
    poser("rayonnage", ancre(16, 62, 1104, 626));
    poser("haut", ancre(35, 99, 152, 88));
    poser("moitie", ancre(35, 576, 152, 124));
    poser("dessous", ancre(199, 700, 152, 88));
    poser("mot", ancre(363, 680, 200, 20));
    poser("fixe", ancre(600, 680, 100, 40));
    poser("absolu", ancre(800, 680, 100, 40));
    poser("droite", ancre(1100, 300, 80, 40));
    poser("plateau", ancre(440, 704, 256, 92));
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(
      function (this: Element) {
        const a = rects.get(this) ?? ancre(0, 0, 0, 0);
        return {
          left: a.x,
          top: a.y,
          width: a.w,
          height: a.h,
          right: a.droite,
          bottom: a.bas,
          x: a.x,
          y: a.y,
          toJSON: () => a,
        } as DOMRect;
      },
    );
    const racine = document.querySelector("[data-cadre]") as Element;
    return lireDecor(racine, document.getElementById("plateau") as Element, {
      plateau: true,
      c: 2.5,
    }).zones();
  }
  const bas = (zones: Zone[], qui: string) => zones.find((z) => z.qui === qui)?.b[3];

  it("ce qui défile hors d'un rayonnage qui déborde ne gêne pas ; sa part visible, si", () => {
    const zones = rayonnage("overflow-y: auto");
    expect(zones.filter((z) => z.nom === "controle").map((z) => z.qui)).toEqual([
      "#haut",
      "#moitie",
      "#fixe",
      "#absolu",
      "#droite",
    ]);
    // De la cartouche à moitié dessous, seule la part au-dessus du bas du
    // rayonnage gêne ; ses côtés ne changent pas.
    expect(bas(zones, "#moitie")).toBeCloseTo(688 + MARGE_PX / 2 + 0.3);
    expect(zones.find((z) => z.qui === "#moitie")?.b[0]).toBeCloseTo(35 - MARGE_PX / 2 - 0.3);
    // Les mots aussi : seule leur part visible gêne.
    const mot = zones.find((z) => z.nom === "texte");
    expect(mot?.b[3]).toBeCloseTo(688 + MARGE_PX / 2 + 0.3);
    // Ce qui s'échappe du rayonnage n'est pas coupé par lui : un élément
    // fixe (une boîte modale aussi : la feuille du navigateur la pose en
    // `position: fixed`), et un absolu dont le bloc conteneur est au-dessus.
    expect(bas(zones, "#fixe")).toBeCloseTo(720 + MARGE_PX / 2 + 0.3);
    expect(bas(zones, "#absolu")).toBeCloseTo(720 + MARGE_PX / 2 + 0.3);
  });

  it("jumeaux : un rayonnage qui ne coupe rien gêne en entier ; positionné, il coupe son absolu", () => {
    const entier = rayonnage("");
    expect(entier.filter((z) => z.nom === "controle").map((z) => z.qui)).toEqual([
      "#haut",
      "#moitie",
      "#dessous",
      "#fixe",
      "#absolu",
      "#droite",
    ]);
    expect(bas(entier, "#moitie")).toBeCloseTo(700 + MARGE_PX / 2 + 0.3);
    // Le rayonnage positionné est le bloc conteneur de l'absolu : il le coupe.
    const conteneur = rayonnage("overflow-y: auto; position: relative");
    expect(bas(conteneur, "#absolu")).toBeCloseTo(688 + MARGE_PX / 2 + 0.3);
    expect(bas(conteneur, "#fixe")).toBeCloseTo(720 + MARGE_PX / 2 + 0.3);
  });

  it("un ancêtre ne coupe que dans le sens où il coupe", () => {
    const droite = (zones: Zone[]) => zones.find((z) => z.qui === "#droite")?.b[2];
    // Qui défile en hauteur coupe en hauteur, et laisse la largeur.
    expect(droite(rayonnage("overflow-y: auto"))).toBeCloseTo(1180 + MARGE_PX / 2 + 0.3);
    // Qui coupe en largeur seulement : le bord droit, pas le bas.
    const large = rayonnage("overflow-x: clip");
    expect(droite(large)).toBeCloseTo(1120 + MARGE_PX / 2 + 0.3);
    expect(bas(large, "#moitie")).toBeCloseTo(700 + MARGE_PX / 2 + 0.3);
  });

  it("sans image, un bouton posé dans la zone de jeu (l'écran éteint) est un obstacle", () => {
    document.body.innerHTML = `
      <div data-cadre data-sans-image="oui">
        <div data-zone-jeu id="zone" role="button" tabindex="0">
          <button id="choisir">Choisir un jeu</button>
          <div data-hote="plateau"><span id="plateau"></span></div></div>
      </div>`;
    rects.set(document.getElementById("zone") as Element, ancre(0, 0, 1200, 900));
    rects.set(document.getElementById("choisir") as Element, ancre(560, 360, 160, 40));
    rects.set(document.getElementById("plateau") as Element, ancre(500, 420, 256, 96));
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(
      function (this: Element) {
        const a = rects.get(this) ?? ancre(0, 0, 0, 0);
        return {
          left: a.x,
          top: a.y,
          width: a.w,
          height: a.h,
          right: a.droite,
          bottom: a.bas,
          x: a.x,
          y: a.y,
          toJSON: () => a,
        } as DOMRect;
      },
    );
    const racine = document.querySelector("[data-cadre]") as Element;
    const d = lireDecor(racine, document.getElementById("plateau") as Element, { plateau: true });
    // Le bouton, oui ; la zone elle-même, même visable, non.
    expect(d.zones().map((z) => z.qui)).toEqual(["#choisir"]);
  });
});
