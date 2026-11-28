/**
 * « ciel » (ADR D58) : le ciel de pixels de l'écran de choix. Les étoiles
 * reculent de la vitesse de leur plan, scintillent une seconde sur sept, et
 * la boucle ne bat que sous l'effet, hors mouvement réduit, tant que le
 * canevas est dans la page.
 */
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { ZONE_JEU } from "../lib/focus-jeu";
import {
  dessiner,
  IMAGES_PAR_SECONDE,
  PLANS,
  poserCiel,
  SCINTILLE,
  semer,
  type Etoile,
  type Peintre,
} from "./ciel";

/** Un hasard reproductible. */
const graine =
  (s = 7) =>
  () => {
    s = (s * 16807) % 2147483647;
    return s / 2147483647;
  };

function peintre() {
  const points: { x: number; y: number; c: string }[] = [];
  let effaces = 0;
  const p: Peintre & { points: typeof points; effaces: () => number } = {
    fillStyle: "",
    fillRect(x: number, y: number) {
      points.push({ x, y, c: String(p.fillStyle) });
    },
    clearRect() {
      effaces += 1;
      points.length = 0;
    },
    points,
    effaces: () => effaces,
  };
  return p;
}

describe("le ciel, dessiné", () => {
  it("sème des étoiles sur les trois plans, dans la boîte", () => {
    const etoiles = semer(400, 200, graine());
    expect(etoiles.length).toBeGreaterThan(100);
    expect(new Set(etoiles.map((e) => e.plan))).toEqual(new Set([0, 1, 2]));
    expect(etoiles.every((e) => e.x >= 0 && e.x < 400 && e.y >= 0 && e.y < 200)).toBe(true);
    // Les lointaines sont les plus nombreuses.
    const n = (plan: number) => etoiles.filter((e) => e.plan === plan).length;
    expect(n(0)).toBeGreaterThan(n(2));
  });

  it("chaque étoile recule de la vitesse de son plan, et revient par la droite", () => {
    const etoiles: Etoile[] = [
      { x: 10, y: 1, plan: 0, phase: 3 },
      { x: 10, y: 2, plan: 2, phase: 3 },
    ];
    const p = peintre();
    dessiner(p, etoiles, 100, 10, 1);
    // Le plan proche recule de 11 : sous zéro, il revient par la droite.
    expect(p.points.map((q) => q.x)).toEqual([10 - PLANS[0].vitesse, 100 + 10 - PLANS[2].vitesse]);
    dessiner(p, etoiles, 100, 10, 2);
    expect(p.points.map((q) => q.x)).toEqual([
      10 - 2 * PLANS[0].vitesse,
      100 + 10 - 2 * PLANS[2].vitesse,
    ]);
  });

  it("une étoile proche scintille une seconde sur sept, jamais une lointaine", () => {
    const proche: Etoile = { x: 50, y: 1, plan: 2, phase: 0 };
    const loin: Etoile = { x: 50, y: 2, plan: 0, phase: 0 };
    const p = peintre();
    const couleurs = (t: number) => {
      dessiner(p, [proche, loin], 100, 10, t);
      return p.points.map((q) => q.c);
    };
    expect(couleurs(0.5)).toEqual([SCINTILLE, PLANS[0].couleur]);
    for (const t of [1.5, 3.2, 6.9]) expect(couleurs(t)[0], String(t)).toBe(PLANS[2].couleur);
    expect(couleurs(7.1)[0]).toBe(SCINTILLE);
  });
});

describe("la boucle du ciel", () => {
  let images: ((t: number) => void)[];
  let ici: number;
  const horloge = {
    maintenant: () => ici,
    image: (fn: (t: number) => void) => images.push(fn),
    annuler: vi.fn(),
  };
  /** Avance l'horloge et joue l'image demandée. */
  const tour = (ms: number) => {
    ici += ms;
    const fn = images.shift();
    fn?.(ici);
    return fn !== undefined;
  };

  beforeEach(() => {
    images = [];
    ici = 0;
    document.documentElement.classList.add("fx-ciel");
  });
  afterEach(() => {
    document.documentElement.classList.remove("fx-ciel");
    document.body.innerHTML = "";
    vi.restoreAllMocks();
  });

  const canevas = () => {
    const c = document.createElement("canvas");
    Object.defineProperty(c, "clientWidth", { value: 200 });
    Object.defineProperty(c, "clientHeight", { value: 100 });
    document.body.append(c);
    return c;
  };

  it("peint à 12 images par seconde sous l'effet, à 2 px par pixel du ciel", () => {
    const c = canevas();
    const p = peintre();
    poserCiel(c, { hasard: graine(), horloge, peintre: p });
    expect([c.width, c.height]).toEqual([100, 50]);
    const peints = () => p.effaces();
    const avant = peints();
    // 60 tours d'une image à 60 Hz : une seconde, douze peintures.
    for (let i = 0; i < 60; i++) tour(1000 / 60);
    expect(peints() - avant).toBeGreaterThanOrEqual(IMAGES_PAR_SECONDE - 1);
    expect(peints() - avant).toBeLessThanOrEqual(IMAGES_PAR_SECONDE + 1);
    expect(p.points.length).toBeGreaterThan(5);
  });

  it("s'arrête quand le canevas quitte la page", () => {
    const c = canevas();
    poserCiel(c, { hasard: graine(), horloge, peintre: peintre() });
    expect(tour(100)).toBe(true);
    c.remove();
    tour(100);
    expect(images).toHaveLength(0);
  });

  it("sans l'effet, rien ne se peint et la boucle s'arrête ; elle repart quand l'effet revient", async () => {
    document.documentElement.classList.remove("fx-ciel");
    const c = canevas();
    const p = peintre();
    poserCiel(c, { hasard: graine(), horloge, peintre: p });
    expect(p.points).toHaveLength(0);
    expect(images).toHaveLength(0);
    document.documentElement.classList.add("fx-ciel");
    // L'observateur de la classe répond après la tâche en cours.
    await Promise.resolve();
    expect(images.length).toBeGreaterThan(0);
    expect(p.points.length).toBeGreaterThan(5);
  });

  it("en mouvement réduit, une image immobile, et aucune boucle", () => {
    // jsdom n'a pas `matchMedia` : la page en a un, que l'essai remplace.
    const avant = window.matchMedia;
    window.matchMedia = ((q: string) =>
      ({
        matches: q.includes("reduce"),
        addEventListener: () => {},
        removeEventListener: () => {},
      }) as unknown as MediaQueryList) as typeof window.matchMedia;
    onTestFinished(() => {
      window.matchMedia = avant;
    });
    const c = canevas();
    const p = peintre();
    poserCiel(c, { hasard: graine(), horloge, peintre: p });
    expect(p.points.length).toBeGreaterThan(5);
    expect(images).toHaveLength(0);
  });

  it("refuse un canevas dans la zone de jeu", () => {
    const zone = document.createElement("div");
    zone.setAttribute(ZONE_JEU, "");
    const c = document.createElement("canvas");
    zone.append(c);
    document.body.append(zone);
    const p = peintre();
    poserCiel(c, { hasard: graine(), horloge, peintre: p });
    expect(p.points).toHaveLength(0);
    expect(images).toHaveLength(0);
  });
});
