/**
 * Le son suit la cadence de la salle (SON-5, audit du 28 novembre 2026).
 *
 * Sur la partie de Smash du 28 novembre 2026, la file de son de la page est
 * passée de 268 à 499 ms en quinze minutes, a sauté (un réancrage, donc un
 * trou), puis a recommencé : la salle produisait 254 parties par million de
 * trop pour la carte son de la page (le worker comptait 100,025 morceaux de
 * 10 ms par seconde sur sa propre horloge). La page posait chaque morceau
 * après le précédent, et rien ne rendait cet excédent : la coupe de SON-1,
 * qui le faisait, ne part plus que sous `?son=rendre` depuis qu'elle faisait
 * des trous sur une liaison à hoquets.
 *
 * Le suivi lit la plus GRANDE file de chaque fenêtre de deux secondes, celle
 * qui suit une rafale, que les hoquets ne font pas varier, et non la plus
 * petite que la coupe lisait. Il tient ce niveau en raccourcissant ou en
 * allongeant d'un échantillon un morceau de temps en temps, rééchantillonné
 * pour que l'onde reste continue. Ces essais rejouent la vraie classe en
 * temps simulé (`banc-son.ts`).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MORCEAU_S, doubluresSon, regulier, rejouerSon } from "../test/banc-son";
// Par l'espace de noms : sur une page d'avant le suivi, le fichier tourne
// quand même, et chaque essai dit ce qui manque.
import * as son from "./sound";

let etat: ReturnType<typeof doubluresSon>;

beforeEach(() => {
  vi.useFakeTimers();
  etat = doubluresSon();
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

/** Un hasard reproductible : la même gigue à chaque passage. */
function hasard(graine: number) {
  let x = graine;
  return () => {
    x = (x * 1103515245 + 12345) % 2 ** 31;
    return x / 2 ** 31;
  };
}

const MINUTE = 60_000;
/** Trente minutes simulées prennent 4 s sur un cœur libre, et bien plus sur
 * une machine chargée : le délai de vitest (5 s) n'est pas fait pour elles. */
const LONG = { timeout: 120_000 };
const ECHANTILLONS = 48_000 * MORCEAU_S;

const resume = (r: Awaited<ReturnType<typeof rejouerSon>>) =>
  JSON.stringify({
    trous: r.stats.gaps,
    avance: Math.round(r.stats.leadMs),
    medianes: r.releves.map((un) => (un.fileMs ? Math.round(un.fileMs[1]) : null)),
  });

/** Les morceaux posés plus courts ou plus longs qu'un morceau entier. */
function retouches() {
  // Le premier tampon posé est l'échantillon vide du déblocage d'iOS.
  const morceaux = etat.poses.filter((p) => p.duree > 0.001);
  return {
    courts: morceaux.filter((p) => Math.round(p.duree * 48_000) < ECHANTILLONS).length,
    longs: morceaux.filter((p) => Math.round(p.duree * 48_000) > ECHANTILLONS).length,
  };
}

/** Une liaison qui tremble de ±8 ms autour de 20 ms. */
function gigue(graine: number) {
  const tirage = hasard(graine);
  return () => 20 + (tirage() * 2 - 1) * 8;
}

describe("une salle qui ne produit pas à la cadence de la carte son", () => {
  // `derive` est l'écart de l'horloge de la carte : −300 ppm, c'est une
  // salle qui produit 300 ppm de trop, la forme mesurée le 28 novembre.
  for (const ppm of [-300, 300]) {
    it(`tient la file trente minutes à ${ppm} ppm, sans un trou`, LONG, async () => {
      const arrivees = regulier(0, 30 * MINUTE + 5_000, gigue(11));
      const r = await rejouerSon(etat, arrivees, { derive: ppm, releveMs: MINUTE });
      const dit = resume(r);
      // La précondition : la gigue a fixé la file à la première minute.
      const cible = r.releves[0]?.fileMs?.[1];
      expect(cible, `précondition: pas de file à la première minute: ${dit}`).toBeDefined();
      // Le réancrage du début de la gigue, une fois au plus : l'avance monte et
      // tient. Pas un de plus en trente minutes.
      expect(r.stats.gaps, `la dérive fait des trous: ${dit}`).toBeLessThanOrEqual(1);
      for (const releve of r.releves.slice(1))
        expect(
          Math.abs((releve.fileMs?.[1] ?? Infinity) - (cible ?? 0)),
          `la file s'éloigne de sa cible: ${dit}`,
        ).toBeLessThanOrEqual(15);
    });
  }

  it("rend l'excédent en raccourcissant des morceaux, pas en en coupant", LONG, async () => {
    const arrivees = regulier(0, 10 * MINUTE, gigue(5));
    const r = await rejouerSon(etat, arrivees, { derive: -300, releveMs: MINUTE });
    const { courts, longs } = retouches();
    // 300 ppm de 48 000 échantillons par seconde : 14 échantillons par
    // seconde, soit 8 400 en dix minutes, d'un échantillon chacun.
    expect(courts, resume(r)).toBeGreaterThan(5_000);
    expect(courts, resume(r)).toBeLessThan(12_000);
    expect(longs, resume(r)).toBeLessThan(courts / 10);
    // Un échantillon de moins, jamais plus : la page ne coupe rien.
    const raccourcis = etat.poses.filter(
      (p) => p.duree > 0.001 && Math.round(p.duree * 48_000) < ECHANTILLONS - 1,
    );
    expect(raccourcis, "un morceau a perdu plus d'un échantillon").toHaveLength(0);
  });
});

// Le jumeau : une salle à la cadence exacte n'est pas retouchée. Le suivi ne
// prend pas la gigue pour une dérive.
it("ne retouche presque rien quand la salle va à la cadence de la carte", LONG, async () => {
  const arrivees = regulier(0, 10 * MINUTE, gigue(7));
  const r = await rejouerSon(etat, arrivees, { releveMs: MINUTE });
  const { courts, longs } = retouches();
  // Moins de 30 ppm de retouche dans chaque sens : 8 600 échantillons sur
  // dix minutes en feraient 300.
  expect(courts + longs, resume(r)).toBeLessThan(900);
  expect(r.stats.gaps, resume(r)).toBeLessThanOrEqual(1);
});

describe("des hoquets qui reviennent (le jumeau de SON-1)", () => {
  /** Du son, et un hoquet de 100 à 160 ms toutes les 0,7 à 1,3 s : la forme
   * vue chez le joueur distant le 26 novembre 2026, celle qui faisait 31
   * trous à la coupe de SON-1 et 2 sans. */
  function hoquets(fin = 10 * MINUTE) {
    const tirage = hasard(3);
    const arrivees = regulier(0, fin);
    const debuts: number[] = [];
    for (let debut = 2000; debut < fin - 500; debut += 700 + Math.round(tirage() * 600))
      debuts.push(debut);
    const durees = debuts.map(() => 100 + Math.round(tirage() * 60));
    let k = 0;
    return arrivees.map((une) => {
      while (k < debuts.length && une.arrivee >= debuts[k] + durees[k]) k += 1;
      if (k < debuts.length && une.arrivee >= debuts[k])
        return { ...une, arrivee: debuts[k] + durees[k] };
      return une;
    });
  }

  for (const ppm of [0, -300, 300]) {
    it(`ne fait pas plus de trous que sans le suivi, à ${ppm} ppm`, LONG, async () => {
      const arrivees = hoquets();
      const sans = await rejouerSon(etat, arrivees, { derive: ppm, suivre: false });
      etat = doubluresSon();
      const avec = await rejouerSon(etat, arrivees, { derive: ppm });
      const dit = `sans suivi ${resume(sans)}, avec ${resume(avec)}`;
      // La précondition : les hoquets ont bien retenu le son.
      expect(
        Math.max(...avec.releves.map((un) => un.fileMs?.[2] ?? 0)),
        `précondition: les hoquets doivent empiler une rafale: ${dit}`,
      ).toBeGreaterThan(90);
      // Deux au plus, ceux d'une salle sans dérive : le premier hoquet, puis le
      // plus long. Sans le suivi, une salle trop rapide en fait parfois un de
      // moins en dix minutes, parce que la dérive grossit la file par hasard ;
      // elle paie ce hasard d'un trou au réancrage, à 500 ms (l'essai suivant).
      expect(avec.stats.gaps, dit).toBeLessThanOrEqual(Math.max(2, sans.stats.gaps));
    });
  }

  // Le hoquet qui revient : trois minutes de hoquets, cinq de calme, trois de
  // hoquets. Pendant le calme, la plus petite file remonte de toute la taille
  // d'un hoquet ; un suivi qui la lirait rendrait cette marge, et le retour
  // des hoquets ferait des trous. La plus grande ne bouge pas.
  it("garde la marge des hoquets pendant un calme, pour leur retour", LONG, async () => {
    const hache = hoquets(11 * MINUTE);
    const arrivees = hache.map((une, i) => {
      const calme = une.capture >= 3 * MINUTE && une.capture < 8 * MINUTE;
      return calme ? { ...une, arrivee: une.capture + 20 + (i % 3) } : une;
    });
    const sans = await rejouerSon(etat, arrivees, { suivre: false, releveMs: MINUTE });
    etat = doubluresSon();
    const avec = await rejouerSon(etat, arrivees, { releveMs: MINUTE });
    const dit = `sans suivi ${resume(sans)}, avec ${resume(avec)}`;
    // La précondition : les hoquets avaient empilé leur marge avant le calme.
    expect(sans.releves[2]?.fileMs?.[1], `précondition: ${dit}`).toBeGreaterThan(100);
    expect(avec.stats.gaps, dit).toBeLessThanOrEqual(sans.stats.gaps);
    // À la fin du calme, la file a gardé ce que les hoquets avaient pris.
    expect(
      Math.abs((avec.releves[7]?.fileMs?.[1] ?? 0) - (sans.releves[7]?.fileMs?.[1] ?? 0)),
      dit,
    ).toBeLessThanOrEqual(15);
  });

  for (const ppm of [-254, 254]) {
    it(`font moins de trous en trente minutes avec le suivi, à ${ppm} ppm`, LONG, async () => {
      const arrivees = hoquets(30 * MINUTE);
      const sans = await rejouerSon(etat, arrivees, { derive: ppm, suivre: false });
      etat = doubluresSon();
      const avec = await rejouerSon(etat, arrivees, { derive: ppm });
      const dit = `sans suivi ${resume(sans)}, avec ${resume(avec)}`;
      expect(avec.stats.gaps, dit).toBeLessThanOrEqual(2);
      expect(avec.stats.gaps, dit).toBeLessThanOrEqual(sans.stats.gaps);
    });
  }
});

it("garde l'onde continue là où un morceau est raccourci", LONG, async () => {
  // Un la à 440 Hz : d'un échantillon au suivant, il bouge de 0,029 au plus.
  // Un échantillon jeté sans rééchantillonner ferait une marche du double.
  const signal = (n: number) => 0.5 * Math.sin((2 * Math.PI * 440 * n) / 48_000);
  const pas = 0.5 * 2 * Math.sin((Math.PI * 440) / 48_000);
  const arrivees = regulier(0, 3 * MINUTE);
  await rejouerSon(etat, arrivees, { derive: -1000, signal });
  const morceaux = etat.poses.filter((p) => p.duree > 0.001);
  const courts = morceaux.flatMap((p, i) =>
    Math.round(p.duree * 48_000) < ECHANTILLONS && i + 1 < morceaux.length ? [i] : [],
  );
  expect(courts.length, "précondition: aucun morceau raccourci").toBeGreaterThan(100);
  let pire = 0;
  for (const i of courts) {
    const ici = morceaux[i];
    const suivant = morceaux[i + 1];
    // Collés : le suivant commence où le raccourci finit.
    expect(suivant.at).toBeCloseTo(ici.at + ici.duree, 6);
    const marches = [
      ...ici.fin.slice(1).map((v, k) => Math.abs(v - ici.fin[k])),
      Math.abs(suivant.debut[0] - (ici.fin.at(-1) ?? 0)),
    ];
    pire = Math.max(pire, ...marches);
  }
  expect(pire, `une marche de ${pire} pour un pas naturel de ${pas}`).toBeLessThan(pas * 1.1);
});

it("lit ?derive=non dans l'adresse, et rien d'autre", () => {
  const suivreDeLAdresse = (search: string) => son.suivreDeLAdresse(search);
  expect(suivreDeLAdresse("")).toBe(true);
  expect(suivreDeLAdresse("?son=rendre")).toBe(true);
  expect(suivreDeLAdresse("?derive=non")).toBe(false);
  expect(suivreDeLAdresse("?marge=ancienne&derive=non")).toBe(false);
  // Les jumeaux : une autre valeur, une faute de frappe, laissent le suivi.
  expect(suivreDeLAdresse("?derive=Non")).toBe(true);
  expect(suivreDeLAdresse("?derive=")).toBe(true);
  expect(suivreDeLAdresse("?derive")).toBe(true);
});
