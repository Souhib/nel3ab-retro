/**
 * Une source qui s'arrête n'est pas une liaison qui cale (VID-8, audit du
 * 28 novembre 2026).
 *
 * Le 28 novembre 2026, de 11:12 à 11:14, entre deux combats de Smash, la
 * capture de la salle elle-même avait des trous de plus de 100 ms dans
 * presque chaque fenêtre de cinq secondes (boîte noire, `au_dessus_ms`) : le
 * jeu chargeait et ne produisait pas d'image. La page comptait chacun comme
 * une famine, et sa marge montait de 8 ms par fenêtre de deux secondes :
 * l'horaire est passé de 6 à 86 ms, et il a fallu une minute pour qu'il
 * redescende. Les manettes étaient molles au début du combat suivant.
 *
 * Ce qui les distingue est déjà dans chaque image : l'instant de capture de
 * la salle. Après un arrêt de la SOURCE, l'image suivante a été capturée
 * aussi tard qu'elle arrive. Après un arrêt de la LIAISON, elle a été
 * capturée à l'heure et arrive en retard. Seul ce retard-là fait grandir la
 * marge. Sous `?marge=ancienne`, la règle d'avant reste entière.
 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { SLACK_START, trouDeLaLiaison } from "./clock";
import { SOURCE_MS, doublures, reguliere, rejouer, type Arrivee } from "../test/banc-video";

let etat: ReturnType<typeof doublures>;

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
  etat = doublures();
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

/** Un hasard reproductible : les mêmes trous à chaque passage. */
function hasard(graine: number) {
  let x = graine;
  return () => {
    x = (x * 1103515245 + 12345) % 2 ** 31;
    return x / 2 ** 31;
  };
}

/** Les instants des images d'un chargement de `debut` à `fin` (ms) : des
 * trous de `court` à `long` ms, et parfois quelques images à la cadence. La
 * capture du 28 novembre 2026 en avait de 100 à 800. */
function instantsDeChargement(debut: number, fin: number, court: number, long: number): number[] {
  const tirage = hasard(5);
  const instants: number[] = [];
  for (let t = debut; t < fin;) {
    instants.push(t);
    t += tirage() < 0.5 ? SOURCE_MS : court + tirage() * (long - court);
  }
  return instants;
}

/** Dix secondes à 60 images par seconde, vingt secondes de trous, puis vingt
 * secondes à 60. */
function avecChargement(retard: "source" | "liaison", court = 100, long = 800): Arrivee[] {
  const images: Arrivee[] = [];
  for (let t = 0; t < 10_000; t += SOURCE_MS) images.push({ capture: t, arrivee: t + 20 });
  const trous = instantsDeChargement(10_000, 30_000, court, long);
  if (retard === "source")
    // La salle ne capture rien pendant ses trous : chaque image arrive 20 ms
    // après sa capture, comme d'habitude.
    for (const t of trous) images.push({ capture: t, arrivee: t + 20 });
  else
    // Le jumeau : la salle capture à la cadence, et la liaison retient les
    // images, aux MÊMES instants d'arrivée.
    for (let t = 10_000; t < 30_000; t += SOURCE_MS) {
      const livre = trous.find((x) => x >= t) ?? t;
      images.push({ capture: t, arrivee: Math.max(t, livre) + 20 });
    }
  for (let t = 30_000; t <= 50_000; t += SOURCE_MS) images.push({ capture: t, arrivee: t + 20 });
  return images.sort((a, b) => a.arrivee - b.arrivee);
}

function resume(r: ReturnType<typeof rejouer>): string {
  return JSON.stringify({
    margeMax: r.margeMax,
    marges: r.releves.map((un) => un.stats.slackMs),
    horaires: r.releves.map((un) => Math.round(un.stats.addedMs)),
    affamees: r.fin.starved,
  });
}

const ecranMs = 1000 / 120;

it("ne fait pas grandir la marge quand c'est la source qui s'arrête", () => {
  const r = rejouer(etat, { ecranMs, secondes: 50, arrivees: avecChargement("source") });
  const dit = resume(r);
  // La précondition : le chargement a bien laissé la page sans image.
  expect(r.fin.starved, `précondition: le chargement doit affamer la page: ${dit}`).toBeGreaterThan(
    20,
  );
  expect(r.margeMax, `la marge a pris le chargement pour une liaison: ${dit}`).toBeLessThanOrEqual(
    SLACK_START,
  );
});

// La paire : des trous de 100 à 160 ms aux MÊMES instants d'arrivée. Capturées
// pendant les trous, les images disent une liaison qui cale, et la marge
// grandit, comme sur les rafales de `marge.test.ts`. Sans image capturée
// pendant les trous, c'est la source, et la marge reste au départ.
it("fait grandir la marge quand la liaison retient des images capturées à l'heure", () => {
  const r = rejouer(etat, {
    ecranMs,
    secondes: 50,
    arrivees: avecChargement("liaison", 100, 160),
  });
  const dit = resume(r);
  expect(r.fin.starved, `précondition: ${dit}`).toBeGreaterThan(20);
  expect(r.margeMax, `la marge ne voit plus une liaison qui cale: ${dit}`).toBeGreaterThan(
    SLACK_START + 8,
  );
});

it("et reste au départ pour des trous de la source aux mêmes instants", () => {
  const r = rejouer(etat, {
    ecranMs,
    secondes: 50,
    arrivees: avecChargement("source", 100, 160),
  });
  const dit = resume(r);
  expect(r.fin.starved, `précondition: ${dit}`).toBeGreaterThan(20);
  expect(r.margeMax, dit).toBeLessThanOrEqual(SLACK_START);
});

it("garde la règle d'avant sous `?marge=ancienne`, chargement compris", () => {
  const r = rejouer(etat, {
    ecranMs,
    secondes: 50,
    arrivees: avecChargement("source"),
    marge: "ancienne",
  });
  expect(r.margeMax, resume(r)).toBeGreaterThan(SLACK_START + 8);
});

// Le même défaut au départ de chaque flux, sur un écran rapide : avant trente
// écarts mesurés, la page prend la période de l'écran pour celle de la
// source, et chaque tic entre deux images comptait une famine. Sur un flux
// parfaitement régulier, la marge montait de 3 à 12 ms à la deuxième fenêtre.
for (const hz of [120, 144, 240])
  it(`ne fait pas grandir la marge au départ d'un flux régulier, écran à ${hz} Hz`, () => {
    const r = rejouer(etat, { ecranMs: 1000 / hz, secondes: 12, arrivees: reguliere(12) });
    const dit = resume(r);
    expect(r.fin.starved, `précondition: la première demi-seconde affame: ${dit}`).toBeGreaterThan(
      10,
    );
    expect(r.margeMax, dit).toBeLessThanOrEqual(SLACK_START);
  });

it("dit la liaison quand l'image capturée à l'heure arrive en retard, et la source sinon", () => {
  // Une image capturée 16,7 ms après la précédente, arrivée 130 ms après.
  expect(trouDeLaLiaison(130, SOURCE_MS, SOURCE_MS)).toBe(true);
  // Les jumeaux : capturée 130 ms après, arrivée 130 ms après (la source),
  // ou avec la gigue d'une bonne liaison.
  expect(trouDeLaLiaison(130, 130, SOURCE_MS)).toBe(false);
  expect(trouDeLaLiaison(134, 130, SOURCE_MS)).toBe(false);
  // Le seuil : une demi-période au-delà de la cadence, comme `isStarved`.
  expect(trouDeLaLiaison(130 + SOURCE_MS / 2 + 0.1, 130, SOURCE_MS)).toBe(true);
  expect(trouDeLaLiaison(130 + SOURCE_MS / 2 - 0.1, 130, SOURCE_MS)).toBe(false);
});

// Le demi-format automatique se juge sur l'ombre de l'ancienne règle. Un long
// chargement la faisait monter de 8 ms par fenêtre jusqu'au plafond, et le
// basculement venait cinq fenêtres plus tard : l'image réduite pour un écran
// de chargement. Les trous de la source n'y comptent plus.
it("ne passe pas en demi-format pendant un long chargement", () => {
  const images: Arrivee[] = [];
  for (let t = 0; t < 5_000; t += SOURCE_MS) images.push({ capture: t, arrivee: t + 20 });
  for (const t of instantsDeChargement(5_000, 85_000, 100, 800))
    images.push({ capture: t, arrivee: t + 20 });
  const r = rejouer(etat, { ecranMs, secondes: 85, arrivees: images });
  const dit = resume(r);
  expect(r.fin.starved, `précondition: ${dit}`).toBeGreaterThan(100);
  expect(r.renonce, `l'image passe en demi-format pour un chargement: ${dit}`).toBeNull();
});
