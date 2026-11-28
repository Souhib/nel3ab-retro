/**
 * « ciel » : un ciel de pixels derrière les rangées de l'écran de choix
 * (choisi par le propriétaire le 28 novembre 2026, ADR D58).
 *
 * Des étoiles d'un pixel défilent lentement de droite à gauche sur trois
 * plans, comme l'écran titre d'un jeu 16 bits : les lointaines, sombres et
 * lentes ; les proches, claires et plus vives ; quelques-unes des proches
 * scintillent en jaune, une seconde toutes les sept, jamais plus d'une fois
 * par seconde (K14). Un pixel du ciel fait 2 px de l'écran, sans lissage.
 *
 * Le ciel vit sur son propre canevas, posé dans l'écran éteint, derrière les
 * rangées : il n'y a pas de jeu, donc pas d'image. Un canevas qui touche la
 * zone de jeu est refusé (`toucheLImage`), comme tout calque du socle. Il ne
 * peint que lorsque l'effet « ciel » est allumé (conseillé et Tout) ; sans
 * lui, le canevas reste vide et la boucle s'arrête jusqu'à ce que l'effet
 * revienne. En mouvement réduit, une seule image, immobile. La boucle bat à
 * 12 images par seconde et s'arrête quand le canevas quitte la page.
 */
import { mouvementReduit } from "../lib/effets";
import { toucheLImage } from "./image";

/** Pixels de l'écran par pixel du ciel. */
export const PIXEL = 2;
/** Le rythme de la boucle : des paliers, pas un glissé. */
export const IMAGES_PAR_SECONDE = 12;
/** Les trois plans : vitesse en pixels du ciel par seconde, couleur, part
 * des étoiles. Les couleurs sont celles de l'écran noir des deux régies. */
export const PLANS = [
  { vitesse: 2, couleur: "#2a3058", part: 0.5 },
  { vitesse: 5, couleur: "#59639a", part: 0.32 },
  { vitesse: 11, couleur: "#dfe3f0", part: 0.18 },
] as const;
export const SCINTILLE = "#f2e14b";
/** Une étoile pour tant de pixels du ciel. */
export const DENSITE = 1 / 420;

export type Etoile = { x: number; y: number; plan: 0 | 1 | 2; phase: number };

/** Le ciel d'une boîte de `w` × `h` pixels du ciel. */
export function semer(w: number, h: number, hasard: () => number = Math.random): Etoile[] {
  const n = Math.max(12, Math.round(w * h * DENSITE));
  return Array.from({ length: n }, () => {
    const r = hasard();
    const plan: 0 | 1 | 2 = r < PLANS[0].part ? 0 : r < PLANS[0].part + PLANS[1].part ? 1 : 2;
    return { x: hasard() * w, y: Math.floor(hasard() * h), plan, phase: Math.floor(hasard() * 7) };
  });
}

/** Ce qu'il faut d'un contexte 2D : peindre des pixels et effacer. */
export type Peintre = Pick<CanvasRenderingContext2D, "fillRect" | "clearRect"> & {
  fillStyle: string | CanvasGradient | CanvasPattern;
};

/** Le ciel à l'instant `t` (en secondes) : chaque étoile recule de sa
 * vitesse et revient par la droite ; une étoile du plan proche scintille
 * pendant la seconde où `t + phase` tombe sur un multiple de 7. */
export function dessiner(p: Peintre, etoiles: readonly Etoile[], w: number, h: number, t: number) {
  p.clearRect(0, 0, w, h);
  for (const e of etoiles) {
    const x = Math.floor((((e.x - t * PLANS[e.plan].vitesse) % w) + w) % w);
    const brille = e.plan === 2 && Math.floor(t + e.phase) % 7 === 0;
    p.fillStyle = brille ? SCINTILLE : PLANS[e.plan].couleur;
    p.fillRect(x, e.y, 1, 1);
  }
}

type Horloge = {
  maintenant: () => number;
  image: (fn: (t: number) => void) => number;
  annuler: (id: number) => void;
};
const HORLOGE: Horloge = {
  maintenant: () => performance.now(),
  image: (fn) => requestAnimationFrame(fn),
  annuler: (id) => cancelAnimationFrame(id),
};

/**
 * Pose le ciel sur ce canevas. Rend la fonction qui l'arrête. Refusé (et sans
 * effet) sur la zone de jeu, ou sans contexte 2D (un navigateur sans écran,
 * jsdom).
 */
export function poserCiel(
  canevas: HTMLCanvasElement,
  {
    hasard = Math.random,
    horloge = HORLOGE,
    peintre = null,
  }: { hasard?: () => number; horloge?: Horloge; peintre?: Peintre | null } = {},
): () => void {
  if (toucheLImage(canevas)) return () => {};
  const p = peintre ?? canevas.getContext("2d");
  if (!p) return () => {};
  let etoiles: Etoile[] = [];
  let w = 0;
  let h = 0;
  let boucle: number | null = null;
  let derniere = Number.NEGATIVE_INFINITY;
  const debut = horloge.maintenant();
  let fini = false;

  const mesurer = () => {
    const nw = Math.max(1, Math.ceil(canevas.clientWidth / PIXEL));
    const nh = Math.max(1, Math.ceil(canevas.clientHeight / PIXEL));
    if (nw === w && nh === h) return;
    w = nw;
    h = nh;
    canevas.width = w;
    canevas.height = h;
    etoiles = semer(w, h, hasard);
  };
  const peindre = () => {
    mesurer();
    dessiner(p, etoiles, w, h, (horloge.maintenant() - debut) / 1000);
  };
  const tour = () => {
    boucle = null;
    if (fini || !canevas.isConnected) return arreter();
    // La classe de l'effet, que la feuille lit aussi : le canevas ne se
    // montre que sous elle (`effets.css`, « ciel »).
    if (!document.documentElement.classList.contains("fx-ciel")) {
      p.clearRect(0, 0, w, h);
      return;
    }
    const ici = horloge.maintenant();
    // Un quart d'image d'un écran à 60 Hz de marge : sans elle, une image
    // sur six passait (10 par seconde au lieu de 12).
    if (ici - derniere >= 1000 / IMAGES_PAR_SECONDE - 1000 / 240) {
      derniere = ici;
      peindre();
    }
    if (!mouvementReduit()) boucle = horloge.image(tour);
  };
  /** (Re)part quand l'effet s'allume ou que le mouvement réduit change. */
  const relancer = () => {
    if (fini || boucle !== null) return;
    derniere = Number.NEGATIVE_INFINITY;
    tour();
  };
  const observateur =
    typeof MutationObserver === "function" ? new MutationObserver(relancer) : null;
  observateur?.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
  const media = globalThis.matchMedia?.("(prefers-reduced-motion: reduce)") ?? null;
  media?.addEventListener?.("change", relancer);
  const arreter = () => {
    fini = true;
    if (boucle !== null) horloge.annuler(boucle);
    boucle = null;
    observateur?.disconnect();
    media?.removeEventListener?.("change", relancer);
  };
  tour();
  return arreter;
}
