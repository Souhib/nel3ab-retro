// Les parcours de la salle, prouvés dans un vrai navigateur contre le banc
// simulé (`parcours-banc.mjs`). Lancé par `just parcours-navigateur`.
//
// Pourquoi ce pilote existe. Le chantier « parcours et mots » du 22 novembre
// 2026 a mis l'entrée dans l'adresse, une sortie unique, l'invitation, la
// fermeture de la salle et les bons noms de console dans `App.tsx`. Sa
// relecture a appliqué cinq mutants à `App.tsx` ensemble: les 1 105 essais et
// `tsc` sont restés verts. Rien de commité ne tenait ce câblage. Chaque étape
// ci-dessous en tient un morceau, avec son jumeau.
//
// Chaque échec dit s'il porte sur le DÉFAUT nommé ou sur une PRÉCONDITION.
// Un contrôle négatif doit échouer sur le défaut: une page d'avant qui tombe
// sur une précondition ne prouve pas que l'étape sait rougir.
//
//   node parcours.mjs --page <index.html> --flux <flux.h264> [--port 5477]
//        [--etapes a,b | --porte | --hors-porte | --lister] [--captures dossier]
//        [--rouge-attendu a,b]
//
// Sans `--port`, le banc prend un port libre (`port.mjs`).
//
// Sans `--rouge-attendu`, sort en échec dès qu'une étape échoue. Avec, sort en
// succès seulement si CHACUNE des étapes nommées échoue sur son défaut.
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync } from "node:fs";
import puppeteer from "puppeteer";
import { BIBLIOTHEQUE, BO, MOI, demarrerParcours } from "./parcours-banc.mjs";
import { portDemande } from "./port.mjs";
import { etapesChoisies } from "./porte.mjs";

const args = process.argv.slice(2);
const option = (nom, defaut = null) => {
  const i = args.indexOf(`--${nom}`);
  return i >= 0 ? args[i + 1] : defaut;
};
const PAGE = option("page");
const FLUX = option("flux");
if (!PAGE || !FLUX) throw new Error("usage: parcours.mjs --page <index.html> --flux <flux.h264>");
const PORT = portDemande(args);
const CAPTURES = option("captures");
const ROUGE = option("rouge-attendu")?.split(",").filter(Boolean) ?? null;
const TOUT = ROUGE !== null;
if (CAPTURES) mkdirSync(CAPTURES, { recursive: true });

class Defaut extends Error {}
class Precondition extends Error {}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const PC = { width: 1440, height: 900 };
const TELEPHONE = { width: 390, height: 844, isMobile: true, hasTouch: true, deviceScaleFactor: 2 };

const banc = await demarrerParcours({ port: PORT, page: PAGE, flux: FLUX });
const empreinte = createHash("sha256").update(readFileSync(PAGE)).digest("hex");
const servie = createHash("sha256")
  .update(Buffer.from(await (await fetch(banc.url)).arrayBuffer()))
  .digest("hex");
if (servie !== empreinte) throw new Error(`la page servie (${servie}) n'est pas ${PAGE} (${empreinte})`);
console.log(JSON.stringify({ page: PAGE, sha256: empreinte, port: banc.port }));

const browser = await puppeteer.launch({
  headless: true,
  args: ["--no-sandbox", "--autoplay-policy=no-user-gesture-required"],
});

async function capture(page, nom) {
  if (!CAPTURES) return;
  const vue = page.viewport();
  await page.screenshot({ path: `${CAPTURES}/${vue.width}x${vue.height}-${nom}.png` });
}

/** Une page neuve, sur une salle remise à zéro puis réglée. */
async function nouvelle(vue, { salle = {}, stockage = {}, avant = null } = {}) {
  banc.reinitialiser();
  banc.regler(salle);
  const page = await browser.newPage();
  await page.setViewport(vue);
  await page.evaluateOnNewDocument((s) => {
    try {
      for (const [k, v] of Object.entries(s)) localStorage.setItem(k, v);
    } catch {
      // Un stockage refusé laisse la page sur ses réglages par défaut.
    }
    // La vue des touches de la première visite prend la place des rangs de
    // la colonne (chantier salle, étape 6); les parcours partent d'une vue lue.
    // Les mesures aussi (`nel3ab:mode`) : le navigateur garde le stockage
    // d'une page à l'autre, et `mesures-figee`, qui les déplie, privait
    // l'étape suivante de « Signaler » (24 novembre 2026).
  }, { "nel3ab:aide-clavier": "vue", "nel3ab:mode": "normal", ...stockage });
  if (avant) await page.evaluateOnNewDocument(avant);
  await page.setRequestInterception(true);
  page.on("request", (req) => {
    const u = new URL(req.url());
    if (u.protocol === "data:" || u.protocol === "blob:" || u.origin === banc.base) return req.continue();
    return req.abort();
  });
  return page;
}

const siege = (page) => page.evaluate(() => document.querySelector("#seat")?.textContent ?? "");
const adresse = (page) => page.evaluate(() => location.pathname + location.search);
/** Le texte d'un élément tel qu'il est écrit, et non tel que la feuille de
 * style le montre: `innerText` rend « AVANT DE JOUER » pour une étiquette en
 * capitales, et l'étape comparait alors la casse d'un style. */
const texte = (page, sel = "body") =>
  page.evaluate(
    (s) => (document.querySelector(s)?.textContent ?? "").replace(/\s+/g, " ").trim(),
    sel,
  );

/** L'identifiant de l'élément qui a le focus. */
const idActif = (page) => page.evaluate(() => document.activeElement?.id ?? "");
/** Le focus est-il dans la zone de jeu, où vont les touches du jeu ? */
const dansLeJeu = (page) =>
  page.evaluate(() => document.activeElement?.closest("[data-zone-jeu]") != null);
/** La place qui est à moi, ou `null`. */
const maPlace = (page) =>
  page.evaluate(
    () => [1, 2, 3, 4].find((n) => document.querySelector(`#port${n}`)?.dataset.state === "mine") ?? null,
  );
/** Le contraste WCAG de deux couleurs [r, g, b]. */
function contraste(a, b) {
  const l = ([r, g, bl]) => {
    const c = [r, g, bl].map((v) => {
      const x = v / 255;
      return x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
  };
  const [hi, lo] = [l(a), l(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}
/** Un identifiant de choix (« 2-3 ») tel qu'il s'écrit dans un sélecteur
 * `#ficheJeu-…` : chiffres et tirets n'y demandent rien d'autre. */
const CSS_ID = (id) => {
  if (!/^[0-9-]+$/.test(id)) throw new Error(`identifiant de choix inattendu : ${id}`);
  return id;
};
/** Le centre d'un élément, en nombres (un DOMRect arrive vide de `evaluate`). */
const centreDe = (page, sel) =>
  page.$eval(sel, (el) => {
    const r = el.getBoundingClientRect();
    return [r.left + r.width / 2, r.top + r.height / 2];
  });

/** Attend que `test` soit vrai, au plus `ms`. Rend vrai s'il l'est devenu. */
async function jusqua(test, ms, pas = 100) {
  const fin = Date.now() + ms;
  for (;;) {
    if (await test()) return true;
    if (Date.now() > fin) return false;
    await sleep(pas);
  }
}

/** La salle montre son image, et sa colonne l'a lue : le cadre dit « vit »
 * (`data-etat`, `lib/cadre`). Les rangs du son, du clip et d'Agrandir, et
 * au bureau le panneau de commande, entrent dans la colonne au même rendu,
 * jusqu'à 450 ms après qu'une place se lit dans `#seat` (mesuré le
 * 24 novembre 2026). Un clic posé avant ce rendu vise une colonne qui va
 * changer sous lui. */
async function imageEnPlace(page) {
  const vu = await jusqua(
    () => page.evaluate(() => document.querySelector('[data-cadre][data-etat="vit"][data-sans-image="non"]') !== null),
    10000,
  );
  if (!vu) {
    const etat = await page.evaluate(() => document.querySelector("[data-cadre]")?.dataset.etat ?? "pas de cadre");
    throw new Precondition(`la salle ne montre pas son image (cadre : ${etat})`);
  }
}

/** Un vrai clic au centre de `sel`, comme une personne qui fait défiler la
 * colonne jusqu'à lui : amené au milieu de son conteneur, immobile trois
 * images de suite, et son centre rend bien `sel` (`elementFromPoint`). Le
 * pied collé de la colonne (« Plus bas » et le coin d'Aïn) couvre son bas :
 * une boîte dans la fenêtre ne dit pas qui reçoit le point, et un clic à son
 * centre tombait sur le pied (`place-suit-adresse`, 24 novembre 2026). */
async function cliquer(page, sel) {
  const lu = await page.evaluate(async (s) => {
    const el = document.querySelector(s);
    if (!el) return { absent: true };
    let avant = "";
    let stables = 0;
    for (let i = 0; i < 120 && stables < 3; i += 1) {
      // Défilé à chaque image, pas une fois : la colonne s'allonge encore
      // après l'arrivée (la place prise, la première image), et un élément
      // amené au milieu avant restait immobile sous le pied collé
      // (« Autres réglages » 28 px sous lui, 3 passages sur 6 sur la page
      // de 45bc020, 28 novembre 2026).
      el.scrollIntoView({ block: "center" });
      await new Promise((r) => requestAnimationFrame(r));
      const r = el.getBoundingClientRect();
      const ici = `${r.left},${r.top},${r.width},${r.height}`;
      stables = ici === avant ? stables + 1 : 0;
      avant = ici;
    }
    const r = el.getBoundingClientRect();
    const x = r.left + r.width / 2;
    const y = r.top + r.height / 2;
    const recoit = document.elementFromPoint(x, y);
    return {
      x,
      y,
      stable: stables >= 3,
      touche: recoit !== null && el.contains(recoit),
      sous: recoit ? `${recoit.tagName.toLowerCase()}${recoit.id ? `#${recoit.id}` : ""}` : "rien",
    };
  }, sel);
  if (lu.absent) throw new Precondition(`${sel} n'est pas dans la page`);
  if (!lu.stable) throw new Precondition(`${sel} bouge encore après deux secondes d'images`);
  if (!lu.touche) throw new Precondition(`le centre de ${sel} tombe sur ${lu.sous}`);
  await page.mouse.click(lu.x, lu.y);
}

/** Entre dans la salle par la porte de l'avant-salle, comme sur toutes les
 * pages, d'avant comme d'après: les étapes qui ne portent pas sur l'adresse ne
 * doivent pas tomber sur elle. */
async function entrer(page) {
  await page.goto(banc.url, { waitUntil: "domcontentloaded" });
  try {
    await page.waitForSelector("#enter, #screen", { timeout: 15000 });
    if (await page.$("#enter")) {
      await page.click("#enter");
      await page.waitForSelector("#screen", { timeout: 15000 });
    }
  } catch (e) {
    throw new Precondition(`la salle ne s'ouvre pas: ${e.message}`);
  }
  // Au téléphone, la colonne est repliée: on la déplie pour lire la place.
  // Jusqu'à ce qu'elle le soit: un clic posé pendant le premier rendu de la
  // salle peut se perdre, et l'étape tombait alors sur une précondition.
  // Du 22 au 23 novembre 2026, elle était un tiroir, ouvert par « ••• » puis
  // « La salle » ; depuis, la feuille « La salle » de la barre, agrandie par
  // « Toute la salle ». Les pages d'avant gardent leur chemin.
  await jusqua(async () => {
    if (await page.$("#seat")) return true;
    await page.evaluate(() => {
      const avant = document.querySelector("#unbare");
      if (avant) return avant.click();
      const salle = document.querySelector('[data-entree="toute-la-salle"], [data-entree="salle"]');
      if (salle) return salle.click();
      document.querySelector('#laSalle, [data-geste="feuille"], #ouvrirFeuille')?.click();
    });
    return false;
  }, 5000, 300);
  if (!(await jusqua(async () => /place \d|manette \d|\dP|P\d/.test(await siege(page)), 8000)))
    throw new Precondition(`aucune place prise en entrant: « ${await siege(page)} »`);
}

/** Ouvre le menu sur un rayon. */
async function menu(page, rayon) {
  await page.evaluate(() => document.querySelector("#openMenu")?.click());
  if (!(await jusqua(() => page.$(`#ray-${rayon}`).then(Boolean), 3000)))
    throw new Precondition(`le menu ne montre pas le rayon ${rayon}`);
  await page.evaluate((r) => document.getElementById(`ray-${r}`)?.click(), rayon);
  await sleep(500);
}

/** Une préparation du jeu `jeu`, lancée par moi, avec Bo assis et prêt ou non. */
function preparation(jeu, allowed, boPret, boPad = null) {
  return {
    id: `banc-${jeu}`,
    game: jeu,
    key: ["mp4.iso", "sonic.iso", "mkw.rvz"][jeu],
    save: 0,
    starter: MOI,
    allowed,
    players: [
      { port: 1, claim: MOI, name: "Ami", ready: false, pad: null },
      { port: 2, claim: BO, name: "Bo", ready: boPret, pad: boPret ? (boPad ?? allowed[0]) : null },
    ],
  };
}

const ETAPES = {
  /** P9: `?entrer=jouer` entre directement; le jumeau, sans paramètre, reste à
   * l'avant-salle sans ouvrir de socket d'entrée. */
  async "entree-adresse"() {
    const page = await nouvelle(PC);
    await page.goto(`${banc.url}?entrer=jouer`, { waitUntil: "domcontentloaded" });
    await page.waitForSelector("#enter, #screen", { timeout: 15000 });
    if (await page.$("#enter")) throw new Defaut("`?entrer=jouer` mène à l'avant-salle");
    if (!(await jusqua(async () => /place 1/.test(await siege(page)), 8000)))
      throw new Defaut(`entré par l'adresse sans place: « ${await siege(page)} »`);
    await capture(page, "entree-adresse");
    await page.close();
    const jumeau = await nouvelle(PC);
    await jumeau.goto(banc.url, { waitUntil: "domcontentloaded" });
    await jumeau.waitForSelector("#enter, #screen", { timeout: 15000 });
    if (!(await jumeau.$("#enter"))) throw new Defaut("sans entrée dans l'adresse, la page est entrée seule");
    await sleep(1500);
    if (banc.journal.entrees !== 0) throw new Defaut("l'avant-salle a ouvert une socket d'entrée");
    await jumeau.close();
  },

  /** P9: entrer par la porte écrit l'entrée dans l'adresse, et un rechargement
   * revient dans la salle avec une place. */
  async rechargement() {
    const page = await nouvelle(PC);
    await entrer(page);
    if (!(await jusqua(async () => (await adresse(page)) === "/r/1/?entrer=jouer", 3000)))
      throw new Defaut(`entrer n'écrit pas l'adresse: ${await adresse(page)}`);
    const avant = banc.journal.entrees;
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForSelector("#enter, #screen", { timeout: 15000 });
    if (await page.$("#enter")) throw new Defaut("un rechargement ramène à l'avant-salle");
    if (!(await jusqua(async () => banc.journal.entrees > avant && /place \d/.test(await siege(page)), 8000)))
      throw new Defaut(`rechargé sans reprendre de place: « ${await siege(page)} »`);
    await page.close();
  },

  /** spectateur.1: le spectateur lit QUELLE place il prendra, « Prendre la
   * place N », et c'est bien celle-là qu'il tient après l'appui. Le jumeau
   * d'une salle pleine (aucun bouton) est dans `Colonne.test.tsx`: le banc ne
   * sait pas tenir les quatre places. */
  async "spectateur-prendre"() {
    const page = await nouvelle(PC);
    await page.goto(`${banc.url}?entrer=regarder`, { waitUntil: "domcontentloaded" });
    await page.waitForSelector("#screen", { timeout: 15000 }).catch(() => {
      throw new Precondition("`?entrer=regarder` n'entre pas dans la salle");
    });
    if (!(await jusqua(async () => /tu regardes/.test(await siege(page)), 5000)))
      throw new Precondition(`entré pour regarder: « ${await siege(page)} »`);
    const texte = await page
      .waitForSelector("#takePad", { timeout: 5000 })
      .then((el) => el.evaluate((b) => b.textContent.trim()))
      .catch(() => "");
    const lu = /Prendre la place (\d)/.exec(texte);
    if (!lu) throw new Defaut(`le bouton du spectateur ne dit pas quelle place: « ${texte} »`);
    await page.click("#takePad");
    if (!(await jusqua(async () => /place \d/.test(await siege(page)), 8000)))
      throw new Precondition(`« ${texte} » sans place: « ${await siege(page)} »`);
    const tenue = /place (\d)/.exec(await siege(page))[1];
    if (tenue !== lu[1]) throw new Defaut(`« ${texte} » a donné la place ${tenue}`);
    await page.close();
  },

  /** La relecture: l'adresse suit la place, pas la porte d'entrée. Entré pour
   * regarder puis assis, on rentre assis; entré pour jouer puis levé, on rentre
   * pour regarder, sans socket d'entrée. */
  async "place-suit-adresse"() {
    const page = await nouvelle(PC);
    await page.goto(`${banc.url}?entrer=regarder`, { waitUntil: "domcontentloaded" });
    await page.waitForSelector("#screen", { timeout: 15000 }).catch(() => {
      throw new Precondition("`?entrer=regarder` n'entre pas dans la salle");
    });
    if (!(await jusqua(async () => /tu regardes/.test(await siege(page)), 5000)))
      throw new Precondition(`entré pour regarder: « ${await siege(page)} »`);
    await cliquer(page, "#takePad");
    if (!(await jusqua(async () => /place \d/.test(await siege(page)), 8000)))
      throw new Precondition(`« Prendre une place » sans place: « ${await siege(page)} »`);
    if (!(await jusqua(async () => (await adresse(page)) === "/r/1/?entrer=jouer", 3000)))
      throw new Defaut(`assis, l'adresse dit encore ${await adresse(page)}`);
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForSelector("#screen", { timeout: 15000 });
    if (!(await jusqua(async () => /place \d/.test(await siege(page)), 8000)))
      throw new Defaut(`le rechargement a rendu la place prise: « ${await siege(page)} »`);
    // Le jumeau: entré pour jouer, puis levé.
    // « Rendre ma place » vit dans « Autres réglages » depuis le
    // 23 novembre 2026 (colonne de la salle) : on le déplie d'abord.
    // Une fois sur cinq, l'étape tombait ici sur « Node is either not
    // clickable or not an Element » (vague B1, 24 novembre 2026). Le clic
    // partait dès que la place se lisait, et la colonne changeait ensuite à
    // la première image : avant elle, « Autres réglages » était en haut et
    // le clic passait ; après elle, il était au pied de la colonne, sous
    // « Plus bas », et « Rendre ma place » restait hors d'atteinte. Depuis la
    // fin de la salle, le panneau de commande d'une GameCube est au pied de
    // la colonne dès l'arrivée (format attendu), et « Autres réglages » passe
    // sous le coin collé d'Aïn : un clic à son centre tombait sur le coin à
    // chaque passage. L'étape attend donc la colonne de l'image, et clique
    // comme une personne qui fait défiler, au point vérifié.
    await imageEnPlace(page);
    await cliquer(page, "#autresReglages > summary");
    if (!(await jusqua(() => page.evaluate(() => document.querySelector("#autresReglages")?.open === true), 2000)))
      throw new Precondition("le clic n'ouvre pas « Autres réglages »");
    await cliquer(page, "#watchOnly");
    if (!(await jusqua(async () => /tu regardes/.test(await siege(page)), 5000)))
      throw new Precondition(`« Rendre ma place » sans effet: « ${await siege(page)} »`);
    if (!(await jusqua(async () => (await adresse(page)) === "/r/1/?entrer=regarder", 3000)))
      throw new Defaut(`levé, l'adresse dit encore ${await adresse(page)}`);
    const avant = banc.journal.entrees;
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForSelector("#screen", { timeout: 15000 });
    await sleep(3000);
    if (banc.journal.entrees !== avant || !/tu regardes/.test(await siege(page)))
      throw new Defaut(`le rechargement a repris la place rendue: « ${await siege(page)} »`);
    await capture(page, "place-suit-adresse");
    await page.close();
  },

  /** « Inviter quelqu'un » est retiré, à la demande du propriétaire (29
   * novembre 2026) : ni bouton ni panneau ni code dans la salle, pour qui
   * joue comme pour qui regarde. Le jumeau : « Ils regardent », son voisin
   * dans la colonne, est toujours là, donc la colonne est bien lue. */
  async "sans-invitation"() {
    for (const entree of ["jouer", "regarder"]) {
      const page = await nouvelle(PC);
      await page.goto(`${banc.url}?entrer=${entree}`, { waitUntil: "domcontentloaded" });
      await page.waitForSelector("#screen", { timeout: 15000 }).catch(() => null);
      if (await page.$("#enter")) await page.click("#enter");
      await imageEnPlace(page);
      const lu = await page.evaluate(() => ({
        regardent: document.getElementById("ilsRegardent") !== null,
        bouton: document.getElementById("inviter") !== null,
        mots: [...document.querySelectorAll("button, a, summary, h2, h3")]
          .map((e) => (e.textContent ?? "").trim())
          .filter((t) => /invit/i.test(t)),
        code: document.querySelector(".n3-qr, #copierLien") !== null,
      }));
      if (!lu.regardent) throw new Precondition(`pour ${entree}, la colonne n'a pas « Ils regardent »`);
      if (lu.bouton || lu.code || lu.mots.length > 0)
        throw new Defaut(
          `pour ${entree}, la salle propose encore d'inviter : ${JSON.stringify({ bouton: lu.bouton, code: lu.code, mots: lu.mots })}`,
        );
      await capture(page, `sans-invitation-${entree}`);
      await page.close();
    }
  },

  /** Le pseudo en entier hors des places (29 novembre 2026, « j'aimerais
   * qu'on puisse voir le nom en entier de la personne ») : un spectateur au
   * pseudo de 24 signes larges, dans « Ils regardent », dans une colonne à
   * sa largeur la plus petite (256 px). Son nom s'écrit en entier, à la ligne
   * s'il le faut : ni points de suspension (largeur de défilement contre
   * largeur visible), ni ligne hors de la colonne, ni initiales au niveau
   * « tout ». Le jumeau : un nom court tient sur une ligne. */
  async "noms-entiers-ailleurs"() {
    const long = "W".repeat(24);
    for (const niveau of ["conseille", "tout"]) {
      const page = await nouvelle({ width: 1280, height: 720 }, {
        stockage: { "nel3ab:colonne": "256", "nel3ab:effets": JSON.stringify({ niveau }) },
      });
      await entrer(page);
      await imageEnPlace(page);
      banc.regler({
        autres: [
          { name: long, id: "w", moi: false, seat: null, seat_pending: false },
          { name: "Bo", id: "b", moi: false, seat: null, seat_pending: false },
        ],
      });
      const lire = () =>
        page.evaluate((long) => {
          const liste = document.querySelector("[aria-labelledby=ilsRegardent]");
          const noms = [...(liste?.querySelectorAll(".n3-etiquette") ?? [])];
          const lu = (e) => {
            const nom = e.querySelector(".n3-etiquette-nom");
            const side = document.getElementById("side").getBoundingClientRect();
            const lignes = [...nom.getClientRects()];
            const boite = nom.getBoundingClientRect();
            return {
              texte: nom.textContent,
              coupe: nom.scrollWidth > nom.clientWidth + 1,
              initiales: [...e.querySelectorAll(".rt-initiales")].some((i) => i.getClientRects().length > 0),
              montre: nom.getClientRects().length > 0 && getComputedStyle(nom).display !== "none",
              hors: boite.left < side.left - 0.5 || boite.right > side.right + 0.5,
              hauteur: boite.height,
              lignes: lignes.length,
            };
          };
          const w = noms.find((e) => e.querySelector(".n3-etiquette-nom")?.textContent === long);
          const bo = noms.find((e) => e.querySelector(".n3-etiquette-nom")?.textContent === "Bo");
          return { w: w ? lu(w) : null, bo: bo ? lu(bo) : null, colonne: Math.round(document.getElementById("side").getBoundingClientRect().width) };
        }, long);
      const ok = await jusqua(async () => {
        const v = await lire();
        return v.w !== null && v.bo !== null;
      }, 4000);
      if (!ok) throw new Precondition(`niveau ${niveau}, « Ils regardent » ne montre pas les deux spectateurs`);
      const vu = await lire();
      if (vu.colonne > 260) throw new Precondition(`la colonne fait ${vu.colonne} px, pas 256`);
      const ici = `niveau ${niveau}, colonne ${vu.colonne} px`;
      if (!vu.w.montre || vu.w.initiales) throw new Defaut(`${ici}, le pseudo long est remplacé par ses initiales`);
      if (vu.w.coupe) throw new Defaut(`${ici}, le pseudo long est coupé (points de suspension)`);
      if (vu.w.hors) throw new Defaut(`${ici}, le pseudo long sort de la colonne`);
      if (!vu.bo.montre || vu.bo.coupe) throw new Precondition(`${ici}, « Bo » ne se lit pas`);
      // Le jumeau : un nom court tient sur une ligne, moins haut que le long.
      if (!(vu.bo.hauteur < vu.w.hauteur))
        throw new Precondition(`${ici}, le pseudo long n'est pas passé à la ligne (${vu.w.hauteur} px contre ${vu.bo.hauteur})`);
      await capture(page, `noms-entiers-ailleurs-${niveau}`);
      await page.close();
    }
  },

  /** A11Y-09 (plan personnes, places-demande 1) : les places au vrai
   * clavier. Tab mène à la place de Bo, Entrée ouvre sa carte et y pose le
   * focus, Échap la ferme et rend le focus à la place sans ouvrir le menu du
   * jeu ; la place garde le focus quand Bo part puis revient (aucun
   * démontage). Le jumeau : Échap depuis la zone de jeu laisse la carte et
   * ouvre le menu, comme avant. Écrite le 23 novembre 2026 ; la page de
   * 54d1f6f (`rouges/personnes-54d1f6f.html`), où Échap ouvrait le menu par
   * la carte, doit y tomber sur son défaut. */
  async "places-clavier"() {
    const page = await nouvelle(PC, { salle: { bo: true } });
    await entrer(page);
    if (!(await page.$("#port2"))) throw new Precondition("aucune place #port2");
    await page.mouse.click(...(await centreDe(page, "#screen")));
    let appuis = 0;
    while ((await idActif(page)) !== "port2") {
      if (++appuis > 80) throw new Precondition("80 Tab n'ont jamais atteint #port2");
      await page.keyboard.press("Tab");
    }
    await page.keyboard.press("Enter");
    if (!(await jusqua(() => page.$("#cartePlace").then(Boolean), 2000)))
      throw new Precondition("Entrée sur la place de Bo n'ouvre aucune carte");
    if ((await idActif(page)) !== "cartePlaceTitre")
      throw new Defaut(`la carte ouverte au clavier n'a pas le focus (${await idActif(page)})`);
    await page.keyboard.press("Escape");
    await sleep(300);
    if (await page.$("#menu")) throw new Defaut("Échap dans la carte ouvre le menu du jeu");
    if (await page.$("#cartePlace")) throw new Defaut("Échap dans la carte ne la ferme pas");
    if ((await idActif(page)) !== "port2")
      throw new Defaut(`Échap ne rend pas le focus à la place (${await idActif(page)})`);
    // La rangée se met à jour en place : Bo part, puis revient.
    banc.regler({ bo: false });
    if (!(await jusqua(() => page.$eval("#port2", (b) => b.dataset.state === "free"), 3000)))
      throw new Precondition("la place 2 ne se libère pas quand Bo part");
    banc.regler({ bo: true });
    if (!(await jusqua(() => page.$eval("#port2", (b) => b.dataset.state === "busy"), 3000)))
      throw new Precondition("la place 2 ne se reprend pas quand Bo revient");
    if ((await idActif(page)) !== "port2")
      throw new Defaut(`la place a perdu le focus quand Bo est parti et revenu (${await idActif(page)})`);
    // Le jumeau : la carte ouverte, Échap depuis la zone de jeu ouvre le menu.
    await page.keyboard.press("Enter");
    if (!(await jusqua(() => page.$("#cartePlace").then(Boolean), 2000)))
      throw new Precondition("Entrée ne rouvre pas la carte");
    await page.focus("[data-zone-jeu]");
    await page.keyboard.press("Escape");
    if (!(await jusqua(() => page.$("#menu").then(Boolean), 2000)))
      throw new Defaut("Échap depuis la zone de jeu n'ouvre plus le menu");
    await capture(page, "places-clavier");
    await page.close();
  },

  /** Plan personnes, places-demande 4 : demander la place de Bo. La demande
   * s'écrit hors de l'image, dit la vraie règle du salon (sans réponse, tu
   * pourras prendre la place) et attend le délai avant « Prendre ». Le banc
   * répond comme `api/ws/recovery.py`. Sur 03b21c0, le panneau fixe de
   * `Recovery` se posait en haut de la page, sur l'image. */
  async "demande-place"() {
    const page = await nouvelle(PC, { salle: { bo: true } });
    await entrer(page);
    const depuis = Date.now();
    await page.click("#port2");
    // La page d'après ouvre d'abord la carte de la place ; celle d'avant
    // demandait au premier clic.
    if (await jusqua(() => page.$("#demanderPlace").then(Boolean), 1500)) await page.click("#demanderPlace");
    const demandee = () =>
      banc.journal.evenements.some(
        (e) => e.a >= depuis && e.quoi[0] === "recover" && e.quoi[1]?.action === "begin" && e.quoi[1]?.port === 2,
      );
    if (!(await jusqua(async () => demandee(), 3000))) throw new Precondition("la page n'a pas demandé la place 2");
    const boite = "#cartePlace, #recovery";
    if (!(await jusqua(() => page.evaluate((s) => document.querySelector(s)?.textContent.includes("Bo") ?? false, boite), 3000)))
      throw new Precondition("la demande en cours ne s'écrit nulle part");
    const pose = await page.evaluate((s) => {
      const r = document.querySelector(s).getBoundingClientRect();
      const t = document.querySelector("#screen").getBoundingClientRect();
      const coupe = r.left < t.right && t.left < r.right && r.top < t.bottom && t.top < r.bottom;
      const points = [
        [t.left + t.width / 2, t.top + t.height / 2],
        [t.left + 3, t.top + 3],
        [t.right - 3, t.top + 3],
        [t.left + 3, t.bottom - 3],
        [t.right - 3, t.bottom - 3],
      ];
      const caches = points.filter(([x, y]) => document.elementFromPoint(x, y)?.id !== "screen").length;
      return { coupe, caches, boite: [r.left, r.top, r.width, r.height].map(Math.round) };
    }, boite);
    if (pose.coupe) throw new Defaut(`la demande se pose sur l'image (boîte ${pose.boite.join(" ")})`);
    if (pose.caches > 0) throw new Defaut(`${pose.caches} point(s) de l'image ne rendent plus l'image`);
    const dit = await texte(page, boite);
    if (!dit.includes("Sans réponse, tu pourras prendre la place 2"))
      throw new Defaut(`la demande ne dit pas la règle du salon : « ${dit} »`);
    const attend = await page.$eval("#confirmRecovery", (b) => b.getAttribute("aria-disabled") === "true" || b.disabled);
    if (!attend) throw new Defaut("« Prendre la place 2 » est permis avant le délai");
    // Le jumeau : annuler part au salon.
    await page.click("#annulerDemande");
    if (
      !(await jusqua(
        async () => banc.journal.evenements.some((e) => e.a >= depuis && e.quoi[0] === "recover" && e.quoi[1]?.action === "cancel"),
        2000,
      ))
    )
      throw new Defaut("« Annuler » n'a rien envoyé au salon");
    await capture(page, "demande-place");
    await page.close();
  },

  /** A11Y-18 (plan personnes, places-demande 14) : Bo arrive, sa phrase est
   * écrite dans la ligne parlée, et 90 ms plus tard le salon annonce un
   * démarrage. La ligne dit « Sonic Generations démarre. » sans avoir
   * effacé l'arrivée. Sur la page de 54d1f6f, la phrase d'état la
   * remplaçait. Depuis le chargement réécrit (chantier menus, C9), la ligne
   * nomme le jeu ; les pages d'avant disaient « Le jeu démarre. ». */
  async "annonce-arrivee"() {
    const page = await nouvelle(PC);
    await entrer(page);
    await sleep(800);
    banc.regler({ bo: true });
    if (!(await jusqua(async () => /Bo/.test(await texte(page, "#ligneParlee")), 4000)))
      throw new Precondition(`l'arrivée de Bo n'est pas dite : « ${await texte(page, "#ligneParlee")} »`);
    const arrivee = await texte(page, "#ligneParlee");
    await sleep(90);
    banc.annoncer({ game: "Sonic Generations", save: "nouvelle partie" });
    // « Sonic Generations démarre. » depuis que la ligne nomme le jeu
    // (chantier états, phrases demandées par menus) ; « Le jeu démarre. »
    // sur les pages d'avant, que la recette rouge relit.
    if (!(await jusqua(async () => /(Le jeu|Sonic Generations) démarre/.test(await texte(page, "#ligneParlee")), 3000)))
      throw new Precondition(`le démarrage n'est pas dit : « ${await texte(page, "#ligneParlee")} »`);
    const ensuite = await texte(page, "#ligneParlee");
    if (!ensuite.includes(arrivee))
      throw new Defaut(`l'arrivée (« ${arrivee} ») est effacée par l'état : « ${ensuite} »`);
    // Le jumeau : la ligne parlée est la seule région de la salle, hors de
    // `#controller-status` (ControllerStatus, chantier manettes, qui dit les
    // manettes branchées ; le réunir à la ligne est à ce chantier-là).
    // Inviter, Signaler et la reprise avaient chacun la leur.
    const regions = await page.evaluate(() =>
      [...document.querySelectorAll("[role=status], [role=alert], [aria-live]:not([aria-live=off])")]
        .filter((e) => e.id !== "controller-status")
        .map((e) => `${e.tagName.toLowerCase()}#${e.id}.${e.className}`),
    );
    if (regions.length !== 1 || !regions[0].startsWith("p#ligneParlee"))
      throw new Defaut(`${regions.length} régions parlées dans la salle : ${regions.join(", ")}`);
    await page.close();
  },

  /** Effet « lettres » (plan personnes) : l'arrivée de Bo s'écrit sur
   * l'ancre de l'annonce du socle, hors de l'image, puis s'efface. Sur la
   * page de 54d1f6f, l'ancre restait vide. */
  async "annonce-lettres"() {
    const page = await nouvelle(PC);
    await entrer(page);
    await sleep(800);
    if (!(await page.$('[data-ancre="annonce"]'))) throw new Precondition("aucune ancre d'annonce dans la salle");
    banc.regler({ bo: true });
    if (!(await jusqua(async () => /Bo/.test(await texte(page, "#ligneParlee")), 4000)))
      throw new Precondition("l'arrivée de Bo n'est pas dite");
    const phrase = await texte(page, "#ligneParlee");
    if (!(await jusqua(async () => (await texte(page, '[data-ancre="annonce"]')) === phrase, 3000)))
      throw new Defaut(`l'ancre ne dit pas l'arrivée : « ${await texte(page, '[data-ancre="annonce"]')} »`);
    const pose = await page.evaluate(() => {
      const r = document.querySelector('[data-ancre="annonce"]').getBoundingClientRect();
      const t = document.querySelector("#screen").getBoundingClientRect();
      return { coupe: r.left < t.right && t.left < r.right && r.top < t.bottom && t.top < r.bottom, haut: r.height };
    });
    if (pose.coupe) throw new Defaut("l'annonce s'écrit sur l'image");
    if (pose.haut === 0) throw new Defaut("l'ancre écrite n'a aucune hauteur : personne ne la voit");
    await capture(page, "annonce-lettres");
    // Le jumeau : elle s'efface (ANNONCE_RESTE_MS, 6 s après la fin).
    if (!(await jusqua(async () => (await texte(page, '[data-ancre="annonce"]')) === "", 9000)))
      throw new Defaut("l'annonce reste écrite sur l'ancre");
    await page.close();
  },

  /* Les huit étapes qui suivent viennent de la relecture du chantier
     personnes du 24 novembre 2026. Chacune doit rougir sur son défaut sur
     la page de cc8c8a6 (`rouges/personnes-cc8c8a6.html`). */

  /** Celui qui TIENT la place reçoit, après sa réponse, la raison du salon :
   * `notify` l'envoie à qui demande ET aux cibles. Sur cc8c8a6, elle ouvrait
   * la carte de la place, prenait le focus à la zone de jeu et proposait
   * « Prendre la place 3 ». La raison se dit par la ligne parlée, sans
   * carte et sans focus. Le jumeau : la demande reçue s'affiche, elle aussi
   * sans prendre le focus. */
  async "carte-cible"() {
    const page = await nouvelle(PC, { salle: { bo: true } });
    await entrer(page);
    const mienne = await maPlace(page);
    if (mienne === null) throw new Precondition("aucune place n'est à moi");
    for (const [id, raison] of [
      ["banc-cible-1", `Ami garde sa place ${mienne}.`],
      ["banc-cible-2", "Demande annulée."],
    ]) {
      const avis = { id, port: mienne, from: "Bo", to: "Ami", asking: false, accepted: false };
      await page.focus("[data-zone-jeu]");
      banc.avisDeReprise({ ...avis, remaining: 20, reason: null });
      if (!(await jusqua(() => page.$("#demandeRecue").then(Boolean), 2000)))
        throw new Precondition("la demande de Bo ne s'affiche pas");
      if (!(await dansLeJeu(page)))
        throw new Defaut(`la demande reçue prend le focus à la zone de jeu (${await idActif(page)})`);
      banc.avisDeReprise({ ...avis, remaining: 0, reason: raison });
      if (!(await jusqua(async () => !(await page.$("#demandeRecue")), 2000)))
        throw new Precondition("la demande reçue reste après la raison du salon");
      await sleep(300);
      if (await page.$("#cartePlace"))
        throw new Defaut(`« ${raison} » ouvre une carte chez qui tient la place : « ${await texte(page, "#cartePlace")} »`);
      if (!(await dansLeJeu(page)))
        throw new Defaut(`« ${raison} » prend le focus à la zone de jeu (${await idActif(page)})`);
      if (!(await jusqua(async () => (await texte(page, "#ligneParlee")).includes(raison), 2000)))
        throw new Defaut(`la ligne parlée ne dit pas « ${raison} » : « ${await texte(page, "#ligneParlee")} »`);
    }
    await page.close();
  },

  /** La carte ouverte sur la place de Bo disparaît quand Bo part. Sur
   * cc8c8a6, la page gardait son numéro : au retour de Bo, la carte se
   * rouvrait seule et prenait le focus à la zone de jeu. Le jumeau : un clic
   * sur la place la rouvre. */
  async "carte-revient"() {
    const page = await nouvelle(PC, { salle: { bo: true } });
    await entrer(page);
    await page.click("#port2");
    if (!(await jusqua(() => page.$("#cartePlace").then(Boolean), 2000)))
      throw new Precondition("un clic sur 2P n'ouvre aucune carte");
    banc.regler({ bo: false });
    if (!(await jusqua(async () => !(await page.$("#cartePlace")), 3000)))
      throw new Precondition("la carte reste quand Bo part");
    await page.focus("[data-zone-jeu]");
    banc.regler({ bo: true });
    if (!(await jusqua(() => page.$eval("#port2", (b) => b.dataset.state === "busy"), 3000)))
      throw new Precondition("Bo ne revient pas à la place 2");
    await sleep(400);
    if (await page.$("#cartePlace"))
      throw new Defaut(`la carte se rouvre seule au retour de Bo : « ${await texte(page, "#cartePlace")} »`);
    if (!(await dansLeJeu(page)))
      throw new Defaut(`le retour de Bo prend le focus à la zone de jeu (${await idActif(page)})`);
    await page.click("#port2");
    if (!(await jusqua(() => page.$("#cartePlace").then(Boolean), 2000)))
      throw new Defaut("un clic sur 2P ne rouvre plus la carte");
    await page.close();
  },

  /** Bo refuse : la carte le montre, et la ligne parlée, seule région de la
   * salle, le dit. Sur cc8c8a6, aucune issue d'une reprise n'était dite :
   * le panneau `Recovery` retiré la disait par `role=alert`. */
  async "refus-dit"() {
    const page = await nouvelle(PC, { salle: { bo: true, boRepond: "garde" } });
    await entrer(page);
    await page.click("#port2");
    if (!(await jusqua(() => page.$("#demanderPlace").then(Boolean), 2000)))
      throw new Precondition("la carte de Bo n'a pas « Lui demander sa place »");
    await page.click("#demanderPlace");
    if (!(await jusqua(async () => (await texte(page, "#cartePlace")).includes("Bo garde sa place 2."), 3000)))
      throw new Precondition(`le refus ne s'écrit pas dans la carte : « ${await texte(page, "#cartePlace")} »`);
    if (!(await jusqua(async () => (await texte(page, "#ligneParlee")).includes("Bo garde sa place 2."), 2000)))
      throw new Defaut(`la ligne parlée ne dit pas le refus : « ${await texte(page, "#ligneParlee")} »`);
    await page.close();
  },

  /** Bo donne sa place : le salon renvoie un reste à 0 sans raison, avec
   * `accepted`. Sur cc8c8a6, la carte n'avait qu'une lecture d'un reste à 0
   * et affirmait « Bo n'a pas répondu ». La place se prend tout de suite, et
   * la ligne parlée le dit. */
  async "don-dit"() {
    const page = await nouvelle(PC, { salle: { bo: true, boRepond: "donne" } });
    await entrer(page);
    await page.click("#port2");
    if (!(await jusqua(() => page.$("#demanderPlace").then(Boolean), 2000)))
      throw new Precondition("la carte de Bo n'a pas « Lui demander sa place »");
    await page.click("#demanderPlace");
    if (!(await jusqua(() => page.$("#confirmRecovery").then(Boolean), 3000)))
      throw new Precondition("la demande en cours ne s'affiche pas");
    if (
      !(await jusqua(async () => !(await texte(page, "#cartePlaceTitre")).startsWith("Ta demande est chez"), 3000))
    )
      throw new Precondition("le don de Bo ne change rien à la carte");
    const titre = await texte(page, "#cartePlaceTitre");
    if (/n'a pas répondu/.test(titre)) throw new Defaut(`une place donnée se dit un silence : « ${titre} »`);
    if (titre !== "Bo te laisse sa place 2.") throw new Defaut(`la carte dit « ${titre} »`);
    const attend = await page.$eval("#confirmRecovery", (b) => b.getAttribute("aria-disabled") === "true");
    if (attend) throw new Defaut("« Prendre la place 2 » attend encore après le don");
    if (!(await jusqua(async () => (await texte(page, "#ligneParlee")).includes(titre), 2000)))
      throw new Defaut(`la ligne parlée ne dit pas le don : « ${await texte(page, "#ligneParlee")} »`);
    await page.close();
  },

  /** Sami entre : le salon le dit sans place, sa place à confirmer
   * (`seat_pending`). Il arrive, il ne regarde pas. Sur cc8c8a6, la ligne
   * parlée disait « Sami regarde la partie. » pendant que la colonne disait
   * qu'il arrivait. Le jumeau : placé par le salon sans place, il regarde,
   * et la ligne le dit. */
  async "arrivee-a-confirmer"() {
    const page = await nouvelle(PC);
    await entrer(page);
    await sleep(800);
    const sami = { name: "Sami", id: "s", moi: false, seat: null };
    banc.regler({ autres: [{ ...sami, seat_pending: true }] });
    if (!(await jusqua(async () => (await texte(page, "[aria-labelledby=ilsRegardent]")).includes("Sami arrive"), 3000)))
      throw new Precondition("la colonne ne dit pas que Sami arrive");
    await sleep(700);
    const dit = await texte(page, "#ligneParlee");
    if (/Sami regarde/.test(dit)) throw new Defaut(`qui arrive est annoncé spectateur : « ${dit} »`);
    banc.regler({ autres: [{ ...sami, seat_pending: false }] });
    if (!(await jusqua(async () => /Sami regarde la partie/.test(await texte(page, "#ligneParlee")), 3000)))
      throw new Defaut(`un vrai spectateur n'est pas annoncé : « ${await texte(page, "#ligneParlee")} »`);
    await page.close();
  },

  /** L'annonce écrite sur l'ancre du socle se lit sur le fond de son hôte,
   * de jour comme de nuit. Sur cc8c8a6, le fronton (fond de l'écran, noir)
   * l'écrivait au signal du jour : 3,28:1 en 17 px. L'encre et le fond sont
   * lus dans le rendu, le fond sur le premier ancêtre opaque. */
  async "annonce-fronton"() {
    // Le jumeau du calcul : le signal du jour sur le noir, mesuré à 3,28:1.
    if (contraste([59, 79, 214], [0, 0, 0]) >= 4.5) throw new Error("le calcul du contraste est faux");
    for (const [schema, niveau, fronton] of [
      ["light", "conseille", true],
      ["dark", "conseille", true],
      ["light", "sobre", false],
    ]) {
      const page = await nouvelle(
        { width: 1280, height: 1024 },
        { stockage: { "nel3ab:effets": JSON.stringify({ niveau, sons: false }) } },
      );
      await page.emulateMediaFeatures([{ name: "prefers-color-scheme", value: schema }]);
      await entrer(page);
      await sleep(800);
      banc.regler({ bo: true });
      const ancre = '[data-ancre="annonce"]';
      if (!(await jusqua(async () => (await texte(page, ancre)).length > 3, 4000)))
        throw new Precondition(`${schema} ${niveau} : l'ancre n'écrit pas l'arrivée de Bo`);
      const lu = await page.evaluate((sel) => {
        const nombres = (t) => (t.match(/[\d.]+/g) ?? []).map(Number);
        const a = document.querySelector(sel);
        let fond = null;
        let hote = "";
        for (let e = a; e && fond === null; e = e.parentElement) {
          const v = nombres(getComputedStyle(e).backgroundColor);
          if (v.length === 3 || (v.length === 4 && v[3] === 1)) {
            fond = v.slice(0, 3);
            hote = e.id || String(e.className);
          }
        }
        return {
          encre: nombres(getComputedStyle(a).color).slice(0, 3),
          fond,
          hote,
          fronton: a.closest("#fronton") !== null,
        };
      }, ancre);
      if (lu.fond === null) throw new Precondition(`${schema} ${niveau} : aucun fond opaque sous l'ancre`);
      if (fronton && !lu.fronton)
        throw new Precondition(`${schema} ${niveau} : l'ancre n'est pas sur le fronton (${lu.hote})`);
      const c = contraste(lu.encre, lu.fond);
      if (c < 4.5)
        throw new Defaut(
          `${schema} ${niveau} : l'annonce sur ${lu.hote} tient ${c.toFixed(2)}:1 (encre ${lu.encre}, fond ${lu.fond})`,
        );
      await page.close();
    }
  },

  /** Le contrat d'Aïn : `start-1` à `start-4` sur le rond START de chaque
   * place, une fois, visibles et hors de l'image. Sur cc8c8a6, aucune ancre
   * n'existait, et l'arrivée et le départ ne pouvaient atteindre la place du
   * joueur. Depuis le 24 novembre 2026 (fin-ain), l'ancre est le rond et non
   * le bouton entier : posée sur le bouton, elle mettait Aïn et l'étiquette
   * de « depart » sur le nom écrit au ras du haut de la place. */
  async "ancres-start"() {
    const page = await nouvelle(PC, { salle: { bo: true } });
    await entrer(page);
    const lu = await page.evaluate(() => {
      const t = document.querySelector("#screen").getBoundingClientRect();
      return {
        toutes: document.querySelectorAll('[data-ancre^="start-"]').length,
        places: [1, 2, 3, 4].map((n) => {
          const a = document.querySelectorAll(`[data-ancre="start-${n}"]`);
          const r = a[0]?.getBoundingClientRect();
          return {
            n,
            combien: a.length,
            surLaPlace: a[0] !== undefined && a[0] === document.querySelector(`#port${n} .rt-bouton-start`),
            visible: r !== undefined && r.width > 0 && r.height > 0,
            surLImage: r !== undefined && r.left < t.right && t.left < r.right && r.top < t.bottom && t.top < r.bottom,
          };
        }),
      };
    });
    for (const p of lu.places) {
      if (p.combien !== 1) throw new Defaut(`${p.combien} ancre(s) start-${p.n}`);
      if (!p.surLaPlace) throw new Defaut(`start-${p.n} n'est pas sur le rond START de #port${p.n}`);
      if (!p.visible) throw new Defaut(`start-${p.n} n'a aucune boîte`);
      if (p.surLImage) throw new Defaut(`start-${p.n} est sur l'image`);
    }
    if (lu.toutes !== 4) throw new Defaut(`${lu.toutes} ancres start- dans la salle`);
    await page.close();
  },

  /** Le jumeau d'`ancres-start` (relecture finale du 25 novembre 2026) :
   * tenu en main à 667x375, la manette à l'écran laisse 114 px au panneau,
   * et `#placesToutes` remplace la rangée. Les places cachées ne portent
   * aucune ancre `start-N`, ni les lampes : une seule ancre par place
   * VISIBLE. Seul le faux ResizeObserver de Places.test.tsx tenait cette
   * règle, et il rappelait même un observateur qui n'observait rien. */
  async "ancres-start-cachees"() {
    const page = await nouvelle({ width: 667, height: 375, isMobile: true, hasTouch: true, deviceScaleFactor: 2 }, { salle: { bo: true } });
    await page.goto(banc.url, { waitUntil: "domcontentloaded" });
    await page.waitForSelector("#enter, #screen", { timeout: 15000 });
    if (await page.$("#enter")) await page.click("#enter");
    await page.waitForSelector("#screen", { timeout: 15000 });
    // La rangée cachée, le bouton de toutes les places montré.
    const bascule = await jusqua(
      () =>
        page.evaluate(() => {
          const toutes = document.querySelector("#placesToutes");
          const rangee = document.querySelector("#ports");
          return toutes !== null && toutes.getClientRects().length > 0 && rangee !== null && rangee.getClientRects().length === 0;
        }),
      8000,
    );
    if (!bascule) throw new Precondition("à 667x375, #placesToutes ne remplace pas la rangée des places");
    await sleep(300);
    const lu = await page.evaluate(() =>
      [...document.querySelectorAll('[data-ancre^="start-"]')].map((a) => ({
        ancre: a.dataset.ancre,
        boite: a.getClientRects().length > 0,
        dans: a.closest("[id]")?.id ?? null,
      })),
    );
    console.log(JSON.stringify({ ancres: lu }));
    if (lu.length) throw new Defaut(`${lu.length} ancre(s) start- sur une rangée cachée : ${lu.map((a) => `${a.ancre} dans #${a.dans}${a.boite ? "" : " sans boîte"}`).join(", ")}`);
    await page.close();
  },

  /** L'image s'arrête : les mesures comptent zéro image peinte, puis la
   * cadence revient avec les images. Sur cc8c8a6, la cadence ne se
   * recalculait qu'au changement du compteur, et le panneau gardait la
   * dernière, « 60 images peintes par seconde », sur une image figée. */
  async "mesures-figee"() {
    const page = await nouvelle(PC);
    await entrer(page);
    await page.click("#mesures");
    if (!(await jusqua(() => page.$("#panneauMesures").then(Boolean), 2000)))
      throw new Precondition("la ligne du coin ne déplie pas les mesures");
    const lire = () => texte(page, "#panneauMesures .n3-mesures dd");
    if (!(await jusqua(async () => /^[1-9]\d* images? peintes? par seconde/.test(await lire()), 5000)))
      throw new Precondition(`aucune cadence lue avant le gel : « ${await lire()} »`);
    banc.regler({ fige: true });
    if (!(await jusqua(async () => /^0 images? peintes? par seconde/.test(await lire()), 5000)))
      throw new Defaut(`une image figée garde une cadence : « ${await lire()} »`);
    banc.regler({ fige: false });
    if (!(await jusqua(async () => /^[1-9]\d* images? peintes? par seconde/.test(await lire()), 8000)))
      throw new Defaut(`la cadence ne revient pas avec les images : « ${await lire()} »`);
    await page.close();
  },

  /** L'ordre de la colonne choisi par le propriétaire le 29 novembre 2026 :
   * le clip des 45 secondes juste sous le volume, « Signaler un problème »
   * à la fin. Signaler était premier depuis K25 (P7, visible sans défiler à
   * 1280 × 720) ; à la fin, il passe sous le pied collé quand la colonne
   * déborde. Il reste atteignable : « Plus bas » le dit tant qu'il est
   * caché, et défilé jusqu'à lui, son centre le reçoit (`elementFromPoint`),
   * hors du coin d'Aïn. À trois tailles de bureau. */
  async "colonne-ordre"() {
    for (const vue of [
      { width: 1440, height: 900 },
      { width: 1366, height: 768 },
      { width: 1280, height: 720 },
    ]) {
      const page = await nouvelle(vue);
      await entrer(page);
      await imageEnPlace(page);
      const ici = `à ${vue.width} × ${vue.height}`;
      const ordre = await page.evaluate(() =>
        [...document.querySelectorAll("#side nav [data-rang]")].map((un) => un.dataset.rang),
      );
      for (const rang of ["son", "garder", "autres", "signaler"])
        if (!ordre.includes(rang)) throw new Precondition(`${ici}, la colonne n'a pas « ${rang} » (${ordre.join(", ")})`);
      if (ordre.indexOf("garder") !== ordre.indexOf("son") + 1)
        throw new Defaut(`${ici}, le clip n'est pas juste sous le volume : ${ordre.join(", ")}`);
      if (ordre.at(-1) !== "signaler") throw new Defaut(`${ici}, Signaler n'est pas à la fin : ${ordre.join(", ")}`);
      const lire = () =>
        page.evaluate(() => {
          const b = document.querySelector("#complain");
          const r = b.getBoundingClientRect();
          const recoit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
          const plusBas = document.getElementById("plusBas");
          return {
            touche: recoit !== null && b.contains(recoit),
            sous: recoit ? `${recoit.tagName.toLowerCase()}${recoit.id ? `#${recoit.id}` : ""}` : "rien",
            plusBas: plusBas !== null && plusBas.getClientRects().length > 0,
          };
        });
      const haut = await lire();
      // Caché, il est annoncé : « Plus bas » se voit.
      if (!haut.touche && !haut.plusBas)
        throw new Defaut(`${ici}, Signaler est caché sous ${haut.sous} et « Plus bas » ne le dit pas`);
      // Défilé jusqu'au bas de la colonne, comme à la molette.
      await page.evaluate(() => {
        const side = document.getElementById("side");
        side.scrollTop = side.scrollHeight;
      });
      await sleep(200);
      const bas = await lire();
      if (!bas.touche) throw new Defaut(`${ici}, au bas de la colonne, le centre de Signaler tombe sur ${bas.sous}`);
      await capture(page, "colonne-ordre");
      await page.close();
    }
  },

  /** « Signaler un problème » s'annule (29 novembre 2026, « on sait jamais
   * en cas de miss clic ») : un vrai clic demande, le même bouton dit
   * « Annuler le signalement », un second clic l'annule, et le salon ne
   * reçoit rien. Le jumeau : un clic seul, et le salon reçoit le repère
   * après l'attente, et la page dit « C'est noté ». Les repères sont ceux
   * que le banc du salon a reçus. */
  async "signaler-annulable"() {
    // La salle de la capture du 29 novembre 2026 : un spectateur et un
    // joueur au long pseudo allongent la colonne, qui déborde.
    const page = await nouvelle(PC, {
      salle: {
        occupes: { 3: "MaximilienDuChateau24" },
        autres: [{ name: "Spectateur_au_long_nom", id: "x", moi: false, seat: null, seat_pending: false }],
      },
    });
    await page.goto(`${banc.url}?entrer=jouer`, { waitUntil: "domcontentloaded" });
    await imageEnPlace(page);
    // Le premier geste de la page, qui rend le son ; le clavier joue.
    await page.evaluate(() => window.dispatchEvent(new Event("pointerup")));
    await sleep(1500);
    if (!(await page.evaluate(() => document.activeElement?.id === "zone-jeu")))
      throw new Precondition("le clavier ne joue pas avant le clic sur Signaler");
    const plaintes = (depuis) =>
      banc.journal.evenements.filter((e) => e.a >= depuis && Array.isArray(e.quoi) && e.quoi[0] === "plainte").length;
    const mot = () => page.$eval("#complain", (b) => (b.textContent ?? "").trim());
    // Comme une personne : la colonne défilée jusqu'en bas à la molette, et
    // un vrai clic au centre du bouton, là où il est.
    const enBas = async () => {
      await page.evaluate(() => {
        const side = document.getElementById("side");
        side.scrollTop = side.scrollHeight;
      });
      await sleep(250);
      const r = await page.evaluate(() => {
        const b = document.querySelector("#complain");
        const boite = b.getBoundingClientRect();
        const x = boite.left + boite.width / 2;
        const y = boite.top + boite.height / 2;
        const recoit = document.elementFromPoint(x, y);
        return { x, y, touche: recoit !== null && b.contains(recoit) };
      });
      if (!r.touche) throw new Precondition("au bas de la colonne, le centre de Signaler ne le reçoit pas");
      return r;
    };
    const t0 = Date.now();
    const ici = await enBas();
    await page.mouse.click(ici.x, ici.y);
    await sleep(1200);
    if (plaintes(t0) > 0) throw new Defaut(`le premier clic envoie le repère aussitôt (le bouton dit « ${await mot()} »)`);
    if (!/^Annuler le signalement/.test(await mot()))
      throw new Defaut(`pendant l'attente, le bouton dit « ${await mot()} »`);
    // « Annuler » se voit là où l'on vient de cliquer : un avis apparu en
    // tête de la colonne (« Le jeu ne reçoit plus tes touches ») le poussait
    // sous le pied collé (capture du 29 novembre 2026).
    const vu = await page.evaluate(() => {
      const b = document.querySelector("#complain");
      const r = b.getBoundingClientRect();
      const recoit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return { touche: recoit !== null && b.contains(recoit), sous: recoit ? `${recoit.tagName.toLowerCase()}${recoit.id ? `#${recoit.id}` : ""}.${String(recoit.className).split(" ")[0]}` : "rien" };
    });
    if (!vu.touche) throw new Defaut(`pendant l'attente, « Annuler » est caché sous ${vu.sous}`);
    // Le second clic, là où le bouton se voit.
    const la = await page.evaluate(() => {
      const r = document.querySelector("#complain").getBoundingClientRect();
      return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
    });
    await page.mouse.click(la.x, la.y);
    await sleep(6000);
    if (plaintes(t0) > 0) throw new Defaut("le repère part malgré l'annulation");
    if ((await mot()) !== "Signaler un problème") throw new Defaut(`annulé, le bouton dit « ${await mot()} »`);
    // Le jumeau : un clic seul part après l'attente.
    const t1 = Date.now();
    await cliquer(page, "#complain");
    const parti = await jusqua(async () => plaintes(t1) === 1, 8000);
    if (!parti) throw new Defaut("un clic seul n'envoie aucun repère en 8 s");
    if (!(await jusqua(async () => /C'est noté/.test(await texte(page, "#side")), 3000)))
      throw new Defaut("le repère parti, la page ne dit pas « C'est noté »");
    await page.close();
  },

  /** P8: une seule sortie, « Quitter la salle », vers les autres salles. */
  async quitter() {
    const page = await nouvelle(PC);
    await entrer(page);
    const bouton = await page.$("#leaveRoom");
    if (!bouton) throw new Precondition("pas de bouton de sortie dans la colonne");
    const libelle = await page.evaluate(() => document.querySelector("#leaveRoom").textContent.trim());
    if (libelle !== "Quitter la salle") throw new Defaut(`la sortie s'appelle « ${libelle} »`);
    await Promise.all([page.waitForNavigation({ timeout: 5000 }).catch(() => null), page.click("#leaveRoom")]);
    if (!(await jusqua(async () => (await adresse(page)) === "/", 3000)))
      throw new Defaut(`« Quitter la salle » mène à ${await adresse(page)}`);
    if (!(await page.$("#accueil-du-banc"))) throw new Defaut("la sortie n'arrive pas sur la liste des salles");
    await page.close();
  },

  /** P14: le chef ferme la salle depuis le menu; le jumeau: un autre n'a pas
   * l'entrée. */
  async "fermer-salle"() {
    const page = await nouvelle(PC);
    await entrer(page);
    await menu(page, "salle");
    if (!(await page.$("#item-close-room"))) throw new Defaut("le chef n'a pas « fermer la salle »");
    await page.click("#item-close-room");
    // Depuis le menu unique (24 novembre 2026), la confirmation est la fiche
    // de la ligne, dans le menu : sa conséquence et « Fermer la salle ».
    if (!(await jusqua(() => page.$("#fiche #ficheAgir").then(Boolean), 2000)))
      throw new Defaut("« fermer la salle » ne demande pas de confirmer");
    if (banc.journal.suppressions.length !== 0) throw new Defaut("un clic sur la ligne seule a fermé la salle");
    await capture(page, "fermer-salle");
    await Promise.all([page.waitForNavigation({ timeout: 5000 }).catch(() => null), page.click("#ficheAgir")]);
    if (!(await jusqua(async () => banc.journal.suppressions.length === 1, 3000)))
      throw new Defaut("aucune demande de fermeture n'est partie");
    if (!(await jusqua(async () => (await adresse(page)) === "/", 3000)))
      throw new Defaut(`après la fermeture, la page est sur ${await adresse(page)}`);
    await page.close();
    const autre = await nouvelle(PC, { salle: { chef: "bo", bo: true, decide: false } });
    await entrer(autre);
    await menu(autre, "salle");
    if (await autre.$("#item-close-room")) throw new Defaut("« fermer la salle » proposé à qui n'est pas chef");
    await autre.close();
  },

  /** B1 et B12 (chantier menus) : une salle sans jeu montre ses jeux sur
   * l'écran éteint, une cartouche par jeu, sans ouvrir le menu, et le focus
   * d'entrée est sur la première cartouche. Le jumeau : un jeu en cours n'a
   * pas de rayonnage, et la rubrique Jeux du menu liste les mêmes jeux. */
  async rayonnage() {
    const page = await nouvelle(PC, { salle: { jeu: null } });
    await entrer(page);
    // Les pages d'avant le rayonnage n'ont pas toutes l'écran éteint : son
    // absence est le défaut cherché, pas une précondition.
    await jusqua(() => page.$("#rayonnage [data-jeu]").then(Boolean), 5000);
    await sleep(800);
    const vu = await page.evaluate(() => {
      const premiere = document.querySelector("#rayonnage [data-jeu]");
      const r = premiere?.getBoundingClientRect();
      const ici = r ? document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2) : null;
      return {
        rayonnage: document.querySelector("#rayonnage") !== null,
        menu: document.querySelector("#menu") !== null,
        jeux: document.querySelectorAll("#rayonnage [data-jeu]").length,
        focus: document.activeElement === premiere && premiere !== null,
        touche: premiere !== null && ici !== null && premiere.contains(ici),
      };
    });
    if (!vu.rayonnage) throw new Defaut("la salle sans jeu ne montre pas ses jeux (#rayonnage absent)");
    if (vu.menu) throw new Defaut("la salle sans jeu ouvre le menu d'office");
    if (vu.jeux !== BIBLIOTHEQUE.length)
      throw new Defaut(`${vu.jeux} cartouches pour ${BIBLIOTHEQUE.length} jeux`);
    if (!vu.focus) throw new Defaut(`le focus d'entrée est sur « ${await idActif(page)} », pas sur la première cartouche`);
    if (!vu.touche) throw new Defaut("le centre de la première cartouche ne la touche pas (elementFromPoint)");
    await capture(page, "rayonnage");
    await page.close();
    const partie = await nouvelle(PC);
    await entrer(partie);
    await sleep(800);
    if (await partie.$("#rayonnage")) throw new Defaut("un jeu en cours garde le rayonnage");
    await menu(partie, "jeux");
    // Depuis le 29 novembre 2026, les jeux se rangent sous l'en-tête de leur
    // console, une seule ouverte à la fois : chaque console s'ouvre tour à
    // tour, et la rubrique doit avoir montré chaque jeu une fois. Une page
    // sans en-têtes les montre tous d'un coup.
    const vus = new Set(await partie.$$eval('[id^="item-game"]', (l) => l.map((e) => e.id)));
    const entetes = await partie.$$eval('[id^="item-console-"]', (l) => l.map((e) => e.id));
    for (const id of entetes) {
      if ((await partie.$eval(`#${id}`, (e) => e.getAttribute("aria-expanded"))) !== "true") {
        await partie.click(`#${id}`);
        await jusqua(() => partie.$eval(`#${id}`, (e) => e.getAttribute("aria-expanded") === "true"), 2000);
      }
      for (const jeu of await partie.$$eval('[id^="item-game"]', (l) => l.map((e) => e.id))) vus.add(jeu);
    }
    if (vus.size !== BIBLIOTHEQUE.length)
      throw new Defaut(`la rubrique Jeux montre ${vus.size} jeux pour ${BIBLIOTHEQUE.length}`);
    await partie.close();
  },

  /** B1 (chantier menus) : au bureau, la fiche d'un jeu s'ouvre À CÔTÉ des
   * rangées, qui restent visibles et se parcourent ; une autre cartouche
   * remplace la fiche. Le jumeau : au téléphone, la fiche prend la place
   * des rangées. Rouge sur la page d'avant, où la fiche les cachait partout. */
  async "fiche-a-cote"() {
    const page = await nouvelle(PC, { salle: { jeu: null } });
    await entrer(page);
    if (!(await jusqua(() => page.$("#rayonnage [data-jeu]").then(Boolean), 5000)))
      throw new Precondition("la salle sans jeu ne montre pas ses jeux (#rayonnage absent)");
    await page.click('#rayonnage [data-jeu="0"]');
    if (!(await jusqua(() => page.$("#ficheJeu").then(Boolean), 3000)))
      throw new Precondition("la cartouche n'ouvre pas la fiche du jeu");
    await sleep(300);
    const mesure = () =>
      page.evaluate(() => {
        const boite = (n) => {
          const r = n?.getBoundingClientRect();
          return r && r.width > 0 && r.height > 0
            ? { gauche: r.left, droite: r.right, haut: r.top, bas: r.bottom }
            : null;
        };
        const visible = (n) => {
          const r = n?.getBoundingClientRect();
          if (!r || r.width === 0) return false;
          const ici = document.elementFromPoint(r.left + r.width / 2, r.top + Math.min(r.height / 2, 20));
          return ici !== null && n.contains(ici);
        };
        const autre = document.querySelector('#rayonnage [data-jeu]:not([data-jeu="0"])');
        return {
          rangees: boite(document.querySelector(".n3-rayonnage-rangees")),
          fiche: boite(document.querySelector("#ficheJeu")),
          cartoucheVue: visible(document.querySelector('#rayonnage [data-jeu="0"]')),
          ficheVue: visible(document.querySelector("#ficheJeuTitre")),
          autre: autre?.getAttribute("data-jeu") ?? null,
          titre: document.querySelector("#ficheJeuTitre")?.textContent ?? "",
        };
      });
    const vu = await mesure();
    if (!vu.rangees || !vu.cartoucheVue)
      throw new Defaut("au bureau, la fiche ouverte cache les rangées");
    if (!vu.fiche || !vu.ficheVue) throw new Defaut("la fiche ouverte n'est pas visible");
    if (vu.fiche.gauche < vu.rangees.droite - 1)
      throw new Defaut(
        `la fiche (${Math.round(vu.fiche.gauche)} px) n'est pas à côté des rangées (bord droit ${Math.round(vu.rangees.droite)} px)`,
      );
    // La cartouche dont la fiche est ouverte sort de 4 px de sa rangée, et
    // les autres restent (« boîte tirée », relecture du 24 novembre 2026 :
    // l'effet n'était pas branché). Lu contre sa place dans la rangée (son
    // <li>), que la translation ne déplace pas.
    const tirees = await page.evaluate(() =>
      [...document.querySelectorAll("#rayonnage [data-jeu]")].map((b) => ({
        jeu: b.getAttribute("data-jeu"),
        sortie: Math.round(b.parentElement.getBoundingClientRect().top - b.getBoundingClientRect().top),
      })),
    );
    const ouverte = tirees.find((t) => t.jeu === "0");
    if (ouverte?.sortie !== 4)
      throw new Defaut(`la cartouche ouverte ne sort pas de 4 px de sa rangée (${ouverte?.sortie} px)`);
    const bougees = tirees.filter((t) => t.jeu !== "0" && t.sortie !== 0);
    if (bougees.length) throw new Defaut(`des cartouches fermées sortent de leur rangée : ${JSON.stringify(bougees)}`);
    // Et elle est en surbrillance (28 novembre 2026 : « que le jeu sur lequel
    // on clique soit en surbrillance ») : son cadre et son titre prennent la
    // couleur du signal de l'écran, lue sur la page et non recopiée ; les
    // autres gardent leur filet. Rouge sur la page de 45bc020, où seuls les
    // 4 px la distinguaient.
    const teintes = await page.evaluate(() => {
      const ecran = document.querySelector("#idle-room");
      const sonde = document.createElement("i");
      sonde.style.color = "var(--signal)";
      ecran.append(sonde);
      const signal = getComputedStyle(sonde).color;
      sonde.remove();
      return {
        signal,
        cartouches: [...document.querySelectorAll("#rayonnage [data-jeu]")].map((b) => ({
          jeu: b.getAttribute("data-jeu"),
          cadre: getComputedStyle(b).borderTopColor,
          titre: getComputedStyle(b.querySelector(".n3-cartouche-titre")).color,
        })),
      };
    });
    const choisie = teintes.cartouches.find((t) => t.jeu === "0");
    if (choisie?.cadre !== teintes.signal || choisie?.titre !== teintes.signal)
      throw new Defaut(
        `la cartouche ouverte n'est pas en surbrillance (cadre ${choisie?.cadre}, titre ${choisie?.titre}, signal ${teintes.signal})`,
      );
    const allumees = teintes.cartouches.filter((t) => t.jeu !== "0" && (t.cadre === teintes.signal || t.titre === teintes.signal));
    if (allumees.length) throw new Defaut(`des cartouches fermées sont en surbrillance : ${JSON.stringify(allumees)}`);
    // Les rangées se parcourent fiche ouverte, et une autre cartouche la remplace.
    await page.focus('#rayonnage [data-jeu="0"]');
    await page.keyboard.press("ArrowRight");
    const apres = await page.evaluate(() => document.activeElement?.getAttribute("data-jeu") ?? null);
    if (apres === null || apres === "0")
      throw new Defaut("fiche ouverte, → ne passe pas à la cartouche suivante");
    if (!vu.autre) throw new Precondition("le banc n'a qu'un jeu");
    await page.click(`#rayonnage [data-jeu="${vu.autre}"]`);
    await sleep(300);
    const remplace = await mesure();
    if (remplace.titre === vu.titre)
      throw new Defaut("une autre cartouche ne remplace pas la fiche ouverte");
    await capture(page, "fiche-a-cote");
    await page.close();
    // Le jumeau : au téléphone, la fiche prend la place des rangées.
    const tel = await nouvelle(TELEPHONE, { salle: { jeu: null } });
    await entrer(tel);
    if (await tel.$("#fermerFeuille")) await tel.click("#fermerFeuille");
    if (!(await jusqua(() => tel.$("#rayonnage [data-jeu]").then(Boolean), 5000)))
      throw new Precondition("au téléphone, la salle sans jeu ne montre pas ses jeux");
    await tel.$eval('#rayonnage [data-jeu="0"]', (b) => b.click());
    if (!(await jusqua(() => tel.$("#ficheJeu").then(Boolean), 3000)))
      throw new Precondition("au téléphone, la cartouche n'ouvre pas la fiche");
    const cachees = await tel.$eval(".n3-rayonnage-rangees", (n) => n.getBoundingClientRect().height === 0);
    if (!cachees) throw new Defaut("au téléphone, les rangées restent sous la fiche");
    await tel.close();
  },

  // Sur un grand écran, la fiche d'un jeu prend la place qu'il a (29 novembre
  // 2026, le propriétaire : « le récap s'affiche mais dans une petite
  // colonne »). À 2544 × 1394, la page de 76e17a9 gardait le rayonnage dans
  // 60 rem au milieu de l'écran noir et la fiche dans 22 rem, sans jaquette.
  // Elle reste à côté des rangées, fait au moins 30 rem, montre la jaquette
  // en grand et la console du jeu, et ses boutons se visent de loin. Le
  // jumeau : à 1280 × 720, elle reste la colonne de 22 à 26 rem, et les
  // rangées gardent plus de place qu'elle.
  async "fiche-grand-ecran"() {
    const ouvrir = async (vue) => {
      const page = await nouvelle(vue, { salle: { jeu: null } });
      await entrer(page);
      if (!(await jusqua(() => page.$("#rayonnage [data-jeu]").then(Boolean), 5000)))
        throw new Precondition(`${vue.width} px : la salle sans jeu ne montre pas ses jeux`);
      await page.click('#rayonnage [data-jeu="2"]');
      if (!(await jusqua(() => page.$("#ficheJeu").then(Boolean), 3000)))
        throw new Precondition(`${vue.width} px : la cartouche n'ouvre pas la fiche du jeu`);
      await sleep(400);
      const vu = await page.evaluate(() => {
        const boite = (s) => {
          const b = document.querySelector(s)?.getBoundingClientRect();
          return b && b.width > 0 ? { gauche: b.left, droite: b.right, largeur: b.width, hauteur: b.height } : null;
        };
        return {
          ecran: boite("#idle-room"),
          rangees: boite(".n3-rayonnage-rangees"),
          fiche: boite("#ficheJeu"),
          jaquette: boite("#ficheJeu .n3-art"),
          console: document.querySelector("#ficheJeu .n3-fiche-jeu-console")?.textContent?.trim() ?? null,
          lancer: boite("#ficheJeuAgir"),
        };
      });
      await capture(page, `fiche-grand-ecran-${vue.width}`);
      await page.close();
      return vu;
    };
    const grand = await ouvrir({ width: 2544, height: 1394 });
    if (!grand.ecran || !grand.rangees || !grand.fiche)
      throw new Precondition("à 2544 px, la fiche ou les rangées ne se mesurent pas");
    const fautes = [];
    if (grand.fiche.gauche < grand.rangees.droite - 1) fautes.push("à 2544 px, la fiche n'est pas à côté des rangées");
    if (grand.fiche.largeur < 480)
      fautes.push(`à 2544 px, la fiche ne fait que ${Math.round(grand.fiche.largeur)} px de large (30 rem au moins)`);
    const occupe = grand.fiche.droite - grand.rangees.gauche;
    if (occupe < 0.7 * grand.ecran.largeur)
      fautes.push(`à 2544 px, les rangées et la fiche n'occupent que ${Math.round(occupe)} px des ${Math.round(grand.ecran.largeur)} de l'écran`);
    if (!grand.jaquette || grand.jaquette.largeur < 384)
      fautes.push(`à 2544 px, la fiche ne montre pas la jaquette en grand (${grand.jaquette ? Math.round(grand.jaquette.largeur) : "absente"})`);
    if (grand.console !== "Wii") fautes.push(`à 2544 px, la fiche ne dit pas la console du jeu (« ${grand.console} »)`);
    if (!grand.lancer || grand.lancer.hauteur < 52)
      fautes.push(`à 2544 px, « Lancer » fait ${grand.lancer ? Math.round(grand.lancer.hauteur) : "?"} px de haut (52 au moins)`);
    if (fautes.length > 0) throw new Defaut(fautes.join(" ; "));
    const petit = await ouvrir({ width: 1280, height: 720 });
    if (!petit.rangees || !petit.fiche) throw new Precondition("à 1280 px, la fiche ou les rangées ne se mesurent pas");
    if (petit.fiche.gauche < petit.rangees.droite - 1) throw new Defaut("à 1280 px, la fiche n'est plus à côté des rangées");
    if (petit.fiche.largeur > 26 * 16 + 1 || petit.rangees.largeur < petit.fiche.largeur)
      throw new Defaut(
        `à 1280 px, la fiche (${Math.round(petit.fiche.largeur)} px) prend la place des rangées (${Math.round(petit.rangees.largeur)} px)`,
      );
  },

  /** P2 et M4 (chantier menus) : à 1280x720, chaque arrêt de Tab du bloc de
   * préparation et chaque ligne du menu (↓) reste visible, hors des barres
   * collées (la rangée de gestes, « Plus bas », le coin d'Aïn), et la rangée
   * ne descend jamais sous le coin. Trois gardes, chacune avec son jumeau
   * qui doit cacher un arrêt : la rangée collée au-dessus du coin, la marge
   * de défilement d'un choix du bloc, la radio du menu posée dans sa
   * pastille. Écrite ici plutôt que dans focus.mjs : seul ce banc tient une
   * préparation. Rouge sur 1ee8b49. */
  async "garde-focus"() {
    const VUE = { width: 1280, height: 720 };
    /** Les arrêts dans `bloc`, chacun mesuré contre les barres collées. Un
     * arrêt est caché s'il sort de la colonne ou croise une barre collée qui
     * ne le contient pas. Un calque de scène d'Aïn ne compte pas : il passe,
     * une barre reste. */
    const course = async (page, bloc, premier, touche = "Tab") => {
      await page.$eval(premier, (n) => n.focus());
      const arrets = [];
      for (let i = 0; i < 40; i++) {
        await sleep(80);
        const vu = await page.evaluate((b) => {
          const ici = document.activeElement;
          if (!ici || !ici.closest(b)) return null;
          const cible = ici.closest("label") ?? ici;
          const r = cible.getBoundingClientRect();
          const cadre = document.querySelector("#side").getBoundingClientRect();
          const barres = [...document.querySelectorAll(".n3-colonne-pied, .n3-plus-bas, .n3-prep-actions, .n3-menu-fiche-barre")]
            .filter((barre) => !barre.contains(cible))
            .map((barre) => ({ nom: barre.className.split(" ").find((c) => c.startsWith("n3-")), r: barre.getBoundingClientRect() }))
            .filter(({ r: br }) => br.height > 0);
          const croise = barres.find(({ r: br }) => r.bottom > br.top + 1 && r.top < br.bottom - 1 && r.right > br.left && r.left < br.right);
          const dedans = r.top >= cadre.top - 1 && r.bottom <= cadre.bottom + 1;
          return {
            id: ici.id || ici.textContent.trim().slice(0, 24),
            vu: dedans && !croise,
            dessus: croise ? croise.nom : dedans ? null : "hors de la colonne",
            haut: Math.round(r.top),
            bas: Math.round(r.bottom),
          };
        }, bloc);
        if (vu === null) break;
        if (arrets.length > 0 && arrets.at(-1).id === vu.id) break;
        arrets.push(vu);
        await page.keyboard.press(touche);
      }
      return arrets;
    };
    /** Les trois gardes, chacune rendue seule par son jumeau. */
    const JUMEAUX = {
      rangee: { partie: "prep", css: ".n3-prep-actions { bottom: 0 !important; }" },
      marge: { partie: "prep", css: "#preparation * { scroll-margin: 0 !important; }" },
      radios: { partie: "menu", css: ".n3-menu-pastille { position: static !important; }" },
    };
    const mesurer = async (jumeau) => {
      const page = await nouvelle(VUE, { salle: { bo: true, preparation: preparation(0, [0, 1], false) } });
      await entrer(page);
      if (!(await jusqua(() => page.$("#preparation").then(Boolean), 8000)))
        throw new Precondition("la préparation ne se montre pas");
      if (jumeau) await page.addStyleTag({ content: JUMEAUX[jumeau].css });
      // La rangée de gestes elle-même, colonne au plus haut puis au plus bas :
      // elle colle au bas de ce qui se voit, jamais sous le coin d'Aïn.
      const gestes = [];
      for (const ou of [0, 1e6]) {
        gestes.push(
          await page.evaluate((y) => {
            document.querySelector("#side").scrollTop = y;
            const g = document.querySelector(".n3-prep-actions")?.getBoundingClientRect();
            const coin = document.querySelector(".n3-colonne-pied")?.getBoundingClientRect();
            return { croise: Boolean(g && coin && g.bottom > coin.top + 1), bas: g?.bottom ?? null, coin: coin?.top ?? null };
          }, ou),
        );
      }
      await page.evaluate(() => (document.querySelector("#side").scrollTop = 0));
      const deborde = await page.$eval("#side", (c) => c.scrollHeight > c.clientHeight + 40);
      const prep = await course(page, "#preparation", "#preparation input:not(:disabled), #preparation button:not(:disabled)");
      // Dans le menu, Tab passe d'un groupe à l'autre et ↓ de ligne en ligne
      // (le focus itinérant, M4) : la course suit ↓ dans la plus longue rubrique.
      await menu(page, "reglages");
      const menuArrets = await course(page, "#menu", '#menu [id^="item-"]', "ArrowDown");
      if (!jumeau) await capture(page, "garde-focus");
      await page.close();
      return { deborde, gestes, prep, menu: menuArrets };
    };
    const vu = await mesurer(null);
    if (process.env.GARDE_MESURE) console.error(JSON.stringify({ vu }, null, 1));
    if (!vu.deborde) throw new Precondition(`à ${VUE.width}x${VUE.height}, la colonne ne déborde pas`);
    if (vu.prep.length < 3) throw new Precondition(`le bloc n'a que ${vu.prep.length} arrêt(s)`);
    const caches = (m) => [...m.prep, ...m.menu].filter((a) => !a.vu);
    // Chaque garde a son jumeau, qui doit cacher un arrêt : deux gardes dont
    // l'une suffirait se cacheraient l'une l'autre.
    for (const [nom, { partie }] of Object.entries(JUMEAUX)) {
      const casse = await mesurer(nom);
      if (process.env.GARDE_MESURE) console.error(JSON.stringify({ [nom]: casse }, null, 1));
      if (casse[partie].every((a) => a.vu) && !(partie === "prep" && casse.gestes.some((g) => g.croise)))
        throw new Precondition(
          `à ${VUE.width}x${VUE.height}, sans la garde « ${nom} », aucun arrêt de ${partie} n'est caché : elle n'est pas prouvée ici`,
        );
    }
    const sous = vu.gestes.find((g) => g.croise);
    if (sous) throw new Defaut(`la rangée de gestes descend sous le coin d'Aïn (bas ${Math.round(sous.bas)} px, coin ${Math.round(sous.coin)} px)`);
    const perdus = caches(vu);
    if (perdus.length > 0)
      throw new Defaut(
        `${perdus.length} arrêt(s) caché(s) : ${perdus.map((a) => `${a.id} sous ${a.dessus}`).join(", ")}`,
      );
  },

  /** B4 : seul dans la salle, la cartouche puis « Lancer », sauvegarde déjà
   * cochée : un seul « begin » part au salon, avec direct. Le jumeau : la
   * cartouche seule n'envoie rien. */
  async "lancer-seul"() {
    const page = await nouvelle(PC, { salle: { jeu: null } });
    await entrer(page);
    if (!(await jusqua(() => page.$("#rayonnage [data-jeu]").then(Boolean), 5000)))
      throw new Defaut("la salle sans jeu ne montre pas ses jeux (#rayonnage absent)");
    const avant = banc.journal.evenements.length;
    await page.click('#rayonnage [data-jeu="0"]');
    if (!(await jusqua(() => page.$("#ficheJeu").then(Boolean), 3000)))
      throw new Defaut("la cartouche n'ouvre pas la fiche du jeu");
    await sleep(500);
    const partis = () =>
      banc.journal.evenements.slice(avant).filter((e) => Array.isArray(e.quoi) && e.quoi[0] === "preparation");
    if (partis().length !== 0) throw new Defaut("ouvrir la fiche a déjà envoyé une préparation");
    const fiche = await texte(page, "#ficheJeu");
    if (!fiche.includes("Le jeu part tout de suite."))
      throw new Defaut(`seul, la fiche ne dit pas que le jeu part tout de suite: « ${fiche.slice(0, 120)} »`);
    if (!(await jusqua(() => page.$eval("#ficheJeuAgir", (b) => !b.disabled).catch(() => false), 5000)))
      throw new Defaut("« Lancer » reste grisé : les sauvegardes ne sont pas lues au repos");
    await page.click("#rayonnage [data-lancer] #ficheJeuAgir");
    if (!(await jusqua(() => partis().length > 0, 3000))) throw new Defaut("« Lancer » n'envoie rien au salon");
    await sleep(300);
    const envois = partis().map((e) => e.quoi[1]);
    if (envois.length !== 1) throw new Defaut(`${envois.length} préparations envoyées pour un « Lancer »`);
    const [begin] = envois;
    if (begin?.action !== "begin" || begin.direct !== true || begin.game !== 0)
      throw new Defaut(`la préparation envoyée: ${JSON.stringify(begin)}`);
    await capture(page, "lancer-seul");
    await page.close();
  },

  /** D83 (7 décembre 2026, demande du propriétaire) : « ma sauvegarde » dit
   * si tu as une sauvegarde de CE jeu. Le banc fait dire au salon qu'Ami en
   * a une de Mario Party 4, écrite le 6 décembre au soir, et aucune de Mario
   * Kart Wii. Mario Kart Wii : la ligne reste, grisée, dit pourquoi, un vrai
   * clic ne la coche pas, les flèches ne s'y posent pas, et « Lancer » part
   * sur « nouvelle partie ». Mario Party 4 : la ligne datée se coche et part
   * sur le code 2. Le jumeau de la liste : muette, la ligne n'est pas
   * proposée et la fiche le dit. Rouge sur la page de 60f43c3, où la ligne
   * se proposait à toute identité. */
  async "fiche-ma-sauvegarde"() {
    const page = await nouvelle(PC, { salle: { jeu: null } });
    await entrer(page);
    if (!(await jusqua(() => page.$("#rayonnage [data-jeu]").then(Boolean), 5000)))
      throw new Precondition("la salle sans jeu ne montre pas ses jeux (#rayonnage absent)");
    const ouvrir = async (jeu) => {
      await page.click(`#rayonnage [data-jeu="${jeu}"]`);
      if (!(await jusqua(() => page.$("#ficheJeu").then(Boolean), 3000)))
        throw new Precondition(`la cartouche ${jeu} n'ouvre pas la fiche du jeu`);
      // Le banc sert /saves, l'identité et la liste : une fiche qui reste
      // grisée est un défaut de la page, pas du banc.
      if (!(await jusqua(() => page.$eval("#ficheJeuAgir", (b) => !b.disabled).catch(() => false), 5000)))
        throw new Defaut(`la fiche du jeu ${jeu} reste grisée : ses sauvegardes ne se lisent pas`);
      await sleep(200);
    };
    const ligne = () =>
      page.evaluate(() => {
        const radio = document.querySelector("#ficheJeu-2");
        if (!radio) return null;
        const label = radio.closest("label");
        const r = label.getBoundingClientRect();
        const x = r.left + r.width / 2;
        const y = r.top + r.height / 2;
        const ici = document.elementFromPoint(x, y);
        return {
          grise: radio.disabled,
          coche: radio.checked,
          texte: label.textContent.replace(/\s+/g, " ").trim(),
          touche: ici !== null && label.contains(ici),
          x,
          y,
        };
      });
    const lances = () =>
      banc.journal.evenements
        .filter((e) => Array.isArray(e.quoi) && e.quoi[0] === "preparation" && e.quoi[1]?.action === "begin")
        .map((e) => e.quoi[1]);
    /** Un vrai clic au centre d'un libellé, après l'avoir amené en vue. */
    const cliquer = async (sel) => {
      await page.$eval(sel, (n) => n.closest("label").scrollIntoView({ block: "center" }));
      const c = await page.$eval(sel, (n) => {
        const r = n.closest("label").getBoundingClientRect();
        return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
      });
      await page.mouse.click(c.x, c.y);
    };

    // Mario Kart Wii : aucune sauvegarde.
    await ouvrir(2);
    const sans = await ligne();
    if (sans === null) throw new Defaut("sans sauvegarde, « ma sauvegarde » disparaît de la fiche au lieu de dire pourquoi");
    if (!sans.grise) throw new Defaut(`« ma sauvegarde » se propose sans sauvegarde de ce jeu (« ${sans.texte} »)`);
    if (!sans.texte.includes("pas encore de sauvegarde de ce jeu : « nouvelle partie » la crée"))
      throw new Defaut(`la ligne grisée ne dit pas pourquoi : « ${sans.texte} »`);
    await page.$eval("#ficheJeu-2", (n) => n.closest("label").scrollIntoView({ block: "center" }));
    const vue = await ligne();
    if (!vue.touche) throw new Precondition("le centre de la ligne grisée ne la touche pas (elementFromPoint)");
    await page.mouse.click(vue.x, vue.y);
    await sleep(150);
    if ((await ligne()).coche) throw new Defaut("un vrai clic coche « ma sauvegarde » sans sauvegarde");
    // Les flèches parcourent les choix et sautent la ligne grisée.
    await page.focus("#ficheJeu input[type=radio]:checked");
    const poses = [];
    for (const touche of ["ArrowDown", "ArrowDown", "ArrowDown", "ArrowUp", "ArrowUp"]) {
      await page.keyboard.press(touche);
      poses.push(await page.evaluate(() => document.activeElement?.id ?? ""));
    }
    if (poses.includes("ficheJeu-2")) throw new Defaut(`les flèches se posent sur la ligne grisée (${poses.join(", ")})`);
    if (!poses.every((id) => id.startsWith("ficheJeu-")))
      throw new Precondition(`les flèches sortent des choix (${poses.join(", ")})`);
    await cliquer("#ficheJeu-0");
    await page.click("#rayonnage [data-lancer] #ficheJeuAgir");
    if (!(await jusqua(() => lances().length === 1, 3000))) throw new Precondition("« Lancer » n'envoie rien au salon");
    if (lances()[0].save !== 0 || lances()[0].game !== 2)
      throw new Defaut(`Mario Kart Wii part sur ${JSON.stringify(lances()[0])}, pas sur « nouvelle partie »`);
    await capture(page, "fiche-ma-sauvegarde-sans");

    // Mario Party 4 : la sauvegarde existe, sa date se lit, et elle part.
    await ouvrir(0);
    const avec = await ligne();
    if (avec === null || avec.grise)
      throw new Defaut(`la sauvegarde de Mario Party 4 ne se propose pas (${JSON.stringify(avec)})`);
    // « hier soir », « dimanche soir » ou « le 6 décembre » selon le jour où
    // l'étape tourne : la page le dit à l'heure de l'appareil (`moment`).
    if (!/ta progression, écrite (hier|dimanche|le 6 décembre)/.test(avec.texte))
      throw new Defaut(`la ligne ne dit pas quand la sauvegarde a été écrite : « ${avec.texte} »`);
    await cliquer("#ficheJeu-2");
    if (!(await ligne()).coche) throw new Defaut("un vrai clic ne coche pas « ma sauvegarde »");
    await page.click("#rayonnage [data-lancer] #ficheJeuAgir");
    if (!(await jusqua(() => lances().length === 2, 3000))) throw new Precondition("« Lancer » n'envoie rien au salon");
    if (lances()[1].save !== 2 || lances()[1].game !== 0)
      throw new Defaut(`Mario Party 4 part sur ${JSON.stringify(lances()[1])}, pas sur « ma sauvegarde »`);
    await capture(page, "fiche-ma-sauvegarde-avec");

    // Le jumeau de la liste : muette, la ligne n'est pas proposée, la fiche
    // le dit, et les autres choix restent.
    const listes = banc.journal.listes;
    banc.regler({ sauvegardes: "muettes" });
    await page.keyboard.press("Escape");
    await sleep(200);
    await ouvrir(0);
    if (banc.journal.listes <= listes) throw new Precondition("rouvrir la fiche n'a pas relu la liste du salon");
    if ((await ligne()) !== null) throw new Defaut("liste muette, « ma sauvegarde » se propose encore");
    const note = await page.$eval("#ficheJeuNote", (n) => n.textContent).catch(() => null);
    if (note !== "Tes sauvegardes ne se lisent pas pour l'instant : « ma sauvegarde » n'est pas proposée.")
      throw new Defaut(`liste muette, la fiche ne le dit pas (« ${note} »)`);
    if (!(await page.$("#ficheJeu-0"))) throw new Defaut("liste muette, « nouvelle partie » a disparu aussi");
    await capture(page, "fiche-ma-sauvegarde-muette");

    // Le salon ne lit pas la racine des sauvegardes Dolphin (relecture du
    // 7 décembre 2026) : sans `strict`, sa liste répond sans la sauvegarde
    // de Mario Party 4, et la fiche grisait la ligne en conseillant
    // « nouvelle partie », qui range la vraie dans l'historique. La page
    // demande la liste stricte : le salon refuse, la fiche le dit.
    const avant = banc.journal.listes;
    banc.regler({ sauvegardes: "sans-racine" });
    await page.keyboard.press("Escape");
    await sleep(200);
    await ouvrir(0);
    if (banc.journal.listes <= avant) throw new Precondition("rouvrir la fiche n'a pas relu la liste du salon");
    const sansRacine = await ligne();
    if (sansRacine !== null)
      throw new Defaut(
        `le salon ne lit pas la racine GameCube, et la fiche de Mario Party 4 ${sansRacine.grise ? "grise" : "propose"} « ma sauvegarde » (« ${sansRacine.texte} »)`,
      );
    const dit = await page.$eval("#ficheJeuNote", (n) => n.textContent).catch(() => null);
    if (dit !== "Tes sauvegardes ne se lisent pas pour l'instant : « ma sauvegarde » n'est pas proposée.")
      throw new Defaut(`le salon ne lit pas la racine GameCube, et la fiche ne le dit pas (« ${dit} »)`);
    await capture(page, "fiche-ma-sauvegarde-sans-racine");
    await page.close();
  },

  /** B11 : Entrée ouvre la fiche, le focus sur la sauvegarde cochée ; Échap
   * la ferme, rend le focus à la même cartouche et n'ouvre pas le menu. Le
   * jumeau : Échap sans fiche ouverte ouvre le menu. */
  async "bibliotheque-clavier"() {
    const page = await nouvelle(PC, { salle: { jeu: null } });
    await entrer(page);
    if (!(await jusqua(() => page.$("#rayonnage [data-jeu]").then(Boolean), 5000)))
      throw new Defaut("la salle sans jeu ne montre pas ses jeux (#rayonnage absent)");
    await page.focus('#rayonnage [data-jeu="0"]');
    await page.keyboard.press("ArrowDown");
    const apresFleche = await page.evaluate(() => document.activeElement?.getAttribute("data-jeu"));
    if (apresFleche !== "2") throw new Defaut(`↓ depuis la GameCube mène à « ${apresFleche} », pas au jeu Wii`);
    await page.keyboard.press("Enter");
    if (!(await jusqua(() => page.$("#ficheJeu").then(Boolean), 3000)))
      throw new Defaut("Entrée sur une cartouche n'ouvre pas la fiche");
    // Depuis le 24 novembre 2026 au soir, chaque fiche relit les sauvegardes :
    // le focus attend sur son titre, puis passe au choix coché à la réponse.
    await jusqua(
      () => page.evaluate(() => document.activeElement instanceof HTMLInputElement && document.activeElement.checked),
      2000,
    );
    const ouvert = await page.evaluate(() => ({
      etendu: document.querySelector('[data-jeu="2"]')?.getAttribute("aria-expanded"),
      coche: document.activeElement instanceof HTMLInputElement && document.activeElement.checked,
      agir: document.activeElement?.id,
    }));
    if (ouvert.etendu !== "true") throw new Defaut("la cartouche ouverte ne dit pas aria-expanded=true");
    // Un jeu Wii a ses sauvegardes : le focus va sur celle qui est cochée.
    if (!ouvert.coche) throw new Defaut(`le focus de la fiche est sur « ${ouvert.agir} », pas sur la sauvegarde cochée`);
    await page.keyboard.press("Escape");
    await sleep(400);
    const ferme = await page.evaluate(() => ({
      fiche: document.querySelector("#ficheJeu") !== null,
      menu: document.querySelector("#menu") !== null,
      focus: document.activeElement?.getAttribute("data-jeu"),
    }));
    if (ferme.fiche) throw new Defaut("Échap ne ferme pas la fiche");
    if (ferme.menu) throw new Defaut("Échap sur la fiche ouvre aussi le menu");
    if (ferme.focus !== "2") throw new Defaut(`après Échap, le focus est sur « ${ferme.focus} », pas sur la cartouche`);
    await page.keyboard.press("Escape");
    if (!(await jusqua(() => page.$("#menu").then(Boolean), 3000)))
      throw new Defaut("Échap sans fiche ouverte n'ouvre plus le menu");
    await page.close();
  },

  /** T12: un seul verbe pour le chef, et la reprise du rôle seulement quand le
   * chef ne joue plus. */
  async "menu-chef"() {
    const page = await nouvelle(PC, { salle: { chef: "bo", bo: true, decide: false } });
    await entrer(page);
    if (await page.$("#recoverOwner"))
      throw new Defaut("« Prendre le rôle de chef » proposé alors que le chef joue");
    await menu(page, "jeux");
    // Un AUTRE jeu que celui qui tourne: celui-là se relance, il n'est pas
    // grisé. Plus de dossier par console depuis le menu unique : les jeux sont
    // rangés sous le nom de leur console. Les pages d'avant des contrôles
    // rouges ont encore le dossier Wii : on l'ouvre s'il existe. Depuis le
    // 29 novembre 2026, la Wii est un en-tête qui s'ouvre, comme lui.
    await page.evaluate(() => {
      const wii = document.querySelector("#item-shelf-wii, #item-console-wii");
      if (wii && wii.getAttribute("aria-expanded") !== "true") wii.click();
    });
    if (!(await jusqua(() => page.$("#item-game2").then(Boolean), 3000)))
      throw new Precondition("la rubrique Jeux ne montre pas le jeu Wii");
    await page.evaluate(() => document.querySelector("#item-game2")?.click());
    await sleep(500);
    // Ce que la ligne dit, et ce qui la décrit : depuis le 29 novembre 2026,
    // la raison commune à tous les jeux s'écrit une fois sous la tête de la
    // rubrique, et chaque ligne grisée y renvoie (`aria-describedby`).
    const aide = await page.evaluate(() => {
      const ligne = document.querySelector("#item-game2");
      if (!ligne) return "";
      const decrite = (ligne.getAttribute("aria-describedby") ?? "")
        .split(" ")
        .filter(Boolean)
        .map((id) => document.getElementById(id)?.innerText ?? "");
      return [ligne.innerText, ...decrite].join(" ");
    });
    if (/décide/.test(aide) || !/Bo choisit le jeu\./.test(aide))
      throw new Defaut(`l'aide d'un jeu grisé dit « ${aide.replace(/\s+/g, " ")} »`);
    await capture(page, "menu-chef");
    await page.close();
    // Le jumeau: le chef est là mais ne joue plus, le worker laisse choisir.
    const parti = await nouvelle(PC, { salle: { chef: "bo", bo: true, decide: true } });
    await entrer(parti);
    if (!(await jusqua(() => parti.$("#recoverOwner").then(Boolean), 3000)))
      throw new Defaut("le chef ne joue plus et personne ne peut reprendre son rôle");
    await parti.close();
  },

  /** M10 et K25 (chantier menus, 24 novembre 2026) : au bureau, le menu prend
   * la place des rangs de la colonne. Sa rubrique Salle dit « [Bo] choisit le
   * jeu. » avec l'étiquette de Bo à sa place, et porte Signaler en ligne : un
   * seul Signaler à l'écran. Le jumeau : menu fermé, Signaler est dans la
   * colonne et plus dans le menu. */
  async "menu-salle"() {
    const page = await nouvelle(PC, { salle: { chef: "bo", bo: true, decide: false } });
    await entrer(page);
    const signaler = () =>
      page.evaluate(() =>
        [...document.querySelectorAll("button")]
          .filter((b) => /Signaler/.test(b.textContent ?? "") && b.getClientRects().length > 0)
          .map((b) => b.id),
      );
    const avant = await signaler();
    if (avant.length !== 1 || avant[0] !== "complain")
      throw new Precondition(`menu fermé, les Signaler visibles sont ${JSON.stringify(avant)}`);
    await menu(page, "salle");
    const tete = await page.evaluate(() => {
      const p = document.querySelector("#menuPanneau #menuQuiChoisit");
      return {
        texte: p?.textContent ?? null,
        place: p?.querySelector(".n3-etiquette")?.getAttribute("data-place") ?? null,
      };
    });
    if (tete.texte === null || !/Bo.*choisit le jeu\./.test(tete.texte))
      throw new Defaut(`la rubrique Salle ne dit pas qui choisit le jeu : « ${tete.texte} »`);
    if (tete.place !== "2") throw new Defaut(`l'étiquette de Bo n'est pas à sa place 2 : ${tete.place}`);
    const ouverts = await signaler();
    await capture(page, "menu-salle");
    if (ouverts.length !== 1 || ouverts[0] !== "signalerMenu")
      throw new Defaut(`menu ouvert, les Signaler visibles sont ${JSON.stringify(ouverts)}`);
    await page.close();
  },

  /** T04 et P1: la préparation est un bloc de la colonne, pas un dialogue ;
   * elle dit GameCube, n'ouvre pas l'écran des touches, et le jeu reçoit
   * encore les touches. Le jumeau : « Essayer mes touches » ouvre le réglage,
   * qui, lui, retient les gestes, et la flèche n'arrive plus. */
  async "preparation-gamecube"() {
    const page = await nouvelle(PC, { salle: { bo: true, preparation: preparation(0, [0], false) } });
    await entrer(page);
    if (!(await jusqua(() => page.$("#preparation, .n3-preparation").then(Boolean), 8000)))
      throw new Precondition("la préparation ne se montre pas");
    const bloc = await page.evaluate(() => {
      const b = document.querySelector("#preparation");
      return {
        colonne: b?.closest("#side") != null,
        dialogue: document.querySelector("dialog[open]") !== null,
        texte: (b?.textContent ?? "").replace(/\s+/g, " "),
      };
    });
    if (!bloc.colonne) throw new Defaut("la préparation n'est pas un bloc de la colonne (#side #preparation)");
    if (bloc.dialogue) throw new Defaut("un dialogue reste ouvert pendant la préparation");
    if (!bloc.texte.includes("GameCube")) throw new Defaut(`le bloc ne dit pas GameCube: « ${bloc.texte.slice(0, 80)} »`);
    if (bloc.texte.includes("Avant de jouer")) throw new Defaut("le bloc garde le sur-titre « Avant de jouer »");
    if ((await page.$("#reading")) || /Lecture des commandes/.test(await texte(page)))
      throw new Defaut("l'écran des touches lit les commandes pendant une préparation");
    const fleche = async () => {
      const avant = banc.journal.droite;
      await page.focus("[data-zone-jeu]");
      await page.keyboard.down("ArrowRight");
      await sleep(400);
      await page.keyboard.up("ArrowRight");
      await sleep(300);
      return banc.journal.droite > avant;
    };
    if (!(await fleche())) throw new Defaut("pendant la préparation, une flèche dans la zone de jeu n'arrive pas au jeu");
    await capture(page, "preparation-gamecube");
    await page.click("#essayerTouches");
    if (!(await jusqua(() => page.$("#side #preparation").then(Boolean), 2000)))
      throw new Defaut("« Essayer mes touches » fait disparaître la préparation");
    await sleep(500);
    if (await fleche()) throw new Defaut("le réglage ouvert par « Essayer mes touches » laisse passer la flèche au jeu");
    await page.close();
  },

  /** P7 et P9 : une préparation Wii se choisit en radios ; qui regarde lit
   * le compte, sans bouton. */
  async "preparation-wii"() {
    const wii = await nouvelle(PC, {
      salle: { jeu: 2, bo: true, chef: "bo", preparation: { ...preparation(2, [1, 0], false), starter: BO } },
    });
    await entrer(wii);
    if (!(await jusqua(() => wii.$("#preparation, .n3-preparation").then(Boolean), 8000)))
      throw new Precondition("la préparation Wii ne se montre pas");
    const choix = await wii.evaluate(() => ({
      radios: document.querySelectorAll("#preparation input[type=radio]").length,
      listes: document.querySelectorAll("#preparation select, .n3-preparation select").length,
      titre: document.querySelector("#preparationTitre")?.textContent ?? "",
    }));
    if (choix.radios !== 2 || choix.listes !== 0)
      throw new Defaut(`les appareils Wii: ${choix.radios} radios et ${choix.listes} listes`);
    if (choix.titre !== "Bo lance le prochain jeu") throw new Defaut(`le titre dit « ${choix.titre} »`);
    if (!(await wii.$("#pretPrepared"))) throw new Defaut("un joueur de la préparation n'a pas « Je suis prêt »");
    await wii.close();
  },

  /** T03 et P6: une préparation Xbox 360 est le même bloc, nomme sa manette,
   * ne regrette pas des boutons Switch, et le chef lance en un geste. */
  async "preparation-x360"() {
    const page = await nouvelle(PC, {
      salle: { jeu: 1, bo: true, preparation: preparation(1, [4], true, 4) },
    });
    await entrer(page);
    if (!(await jusqua(() => page.$("#preparation, .n3-switch-setup[open]").then(Boolean), 8000)))
      throw new Precondition("la préparation Xbox 360 ne se montre pas");
    if (!(await page.$("#side #preparation")))
      throw new Defaut("la préparation Xbox 360 garde son dialogue au lieu du bloc de la colonne");
    const panneau = await texte(page, "#preparation");
    if (!panneau.includes("manette Xbox 360 · prêt") || /manette Pro · prêt/i.test(panneau))
      throw new Defaut("la ligne de Bo ne nomme pas la manette Xbox 360");
    if (panneau.includes("Home, Capture")) throw new Defaut("une salle Xbox 360 regrette Home et Capture");
    if (await page.$("#pretPrepared")) throw new Defaut("le chef doit encore dire « Je suis prêt »");
    if (!(await page.evaluate(() => document.querySelector("#cancelPrepared")?.textContent.trim() === "Garder Sonic Generations")))
      throw new Defaut("l'annulation ne dit pas qu'elle garde le jeu en cours");
    const avant = banc.journal.evenements.length;
    await page.click("#launchPrepared");
    const lance = () =>
      banc.journal.evenements
        .slice(avant)
        .some((e) => Array.isArray(e.quoi) && e.quoi[0] === "preparation" && e.quoi[1]?.action === "launch" && e.quoi[1]?.pad === 4);
    if (!(await jusqua(lance, 3000))) throw new Defaut("« Lancer le jeu » n'envoie pas le lancement avec la manette Pro");
    await capture(page, "preparation-x360");
    await page.close();
  },

  /** P8 : au téléphone, la bande dit la préparation en une ligne et ouvre
   * le bloc dans la feuille de la salle ; la manette à l'écran reste montée
   * et rien ne se pose sur l'image. Le jumeau : sans préparation, la bande
   * n'en dit rien. */
  async "preparation-telephone"() {
    const page = await nouvelle(TELEPHONE, {
      salle: { bo: true, chef: "bo", preparation: { ...preparation(0, [0], false), starter: BO } },
      stockage: { "nel3ab:touchpad": "on" },
    });
    await entrer(page);
    // `entrer` ouvre la feuille de la salle pour lire la place : la refermer.
    await page.evaluate(() => document.querySelector("#fermerFeuille")?.click());
    if (!(await jusqua(() => page.$("#bande").then(Boolean), 8000)))
      throw new Precondition("la feuille refermée, la bande ne revient pas");
    if (!(await jusqua(() => page.$("#bande #ouvrirPreparation").then(Boolean), 4000))) {
      const vu = await page.evaluate(() => ({
        bande: document.querySelector("#bande") !== null,
        bref: document.querySelector("#preparationEnBref")?.parentElement?.id ?? null,
        bloc: document.querySelector("#preparation")?.parentElement?.closest("[id]")?.id ?? null,
      }));
      throw new Defaut(`la bande ne dit pas la préparation (${JSON.stringify(vu)})`);
    }
    const bref = await page.evaluate(() => ({
      ligne: document.querySelector("#preparationEnBref p")?.textContent ?? "",
      bouton: document.querySelector("#ouvrirPreparation")?.textContent.trim() ?? "",
      pave: document.querySelector(".n3-pave") !== null,
      dialogue: document.querySelector("dialog[open]:not(#feuilleSalle)") !== null,
    }));
    if (bref.ligne !== "Bo lance le prochain jeu, Mario Party 4") throw new Defaut(`la bande dit « ${bref.ligne} »`);
    if (bref.bouton !== "Choisir ma manette") throw new Defaut(`le bouton de la bande dit « ${bref.bouton} »`);
    if (!bref.pave) throw new Defaut("la manette à l'écran disparaît pendant la préparation");
    if (bref.dialogue) throw new Defaut("un dialogue s'ouvre de lui-même pendant la préparation");
    await page.click("#ouvrirPreparation");
    if (!(await jusqua(() => page.$("#preparation #pretPrepared").then(Boolean), 3000)))
      throw new Defaut("« Choisir ma manette » n'ouvre pas le bloc de la préparation");
    await capture(page, "preparation-telephone");
    await page.close();
    const sans = await nouvelle(TELEPHONE, { stockage: { "nel3ab:touchpad": "on" } });
    await entrer(sans);
    await sans.evaluate(() => document.querySelector("#fermerFeuille")?.click());
    if (!(await jusqua(() => sans.$("#bande").then(Boolean), 8000)))
      throw new Precondition("sans préparation, la bande ne revient pas");
    await sleep(500);
    if (await sans.$("#preparationEnBref")) throw new Defaut("la bande dit une préparation qui n'existe pas");
    await sans.close();
  },

  /** T06 et C6 (chantier menus, 24 novembre 2026) : qui a lancé lit « Sur ta
   * sauvegarde. » ; les autres lisent l'étiquette de qui a lancé, à la place
   * que la salle lui donne, et « l'a lancé sur sa sauvegarde. ». */
  async "lanceur-ma-sauvegarde"() {
    const page = await nouvelle(PC, { salle: { bo: true } });
    await entrer(page);
    banc.annoncer({ game: "Mario Party 4", save: "la sauvegarde d'Ami", saveSlot: 2, starter: MOI });
    if (!(await jusqua(() => page.$("#booting").then(Boolean), 3000)))
      throw new Precondition("l'annonce de démarrage n'affiche pas d'écran de chargement");
    const vu = await texte(page, "#booting");
    if (!vu.includes("Sur ta sauvegarde.")) throw new Defaut(`le lanceur lit « ${vu.replace(/\s+/g, " ")} »`);
    if (await page.$("#booting .n3-etiquette"))
      throw new Defaut("le lanceur lit sa propre étiquette au lieu de « ta sauvegarde »");
    await capture(page, "lanceur-ma-sauvegarde");
    // Le jumeau : lancé par Bo, assis à la place 2, la même page lit
    // l'étiquette de Bo à la couleur de sa place.
    banc.annoncer({ game: "Mario Party 4", save: "la sauvegarde de Bo", saveSlot: 2, starter: BO });
    const lu = () =>
      page.evaluate(() => {
        const ligne = document.querySelector("#booting .n3-charge-sauvegarde");
        const etiquette = ligne?.querySelector(".n3-etiquette");
        return {
          texte: ligne?.textContent ?? "",
          place: etiquette?.getAttribute("data-place") ?? null,
        };
      });
    if (!(await jusqua(async () => (await lu()).place !== null, 3000))) {
      const l = await lu();
      throw new Defaut(`lancé par Bo, la page lit « ${l.texte} » sans étiquette`);
    }
    const l = await lu();
    if (l.place !== "2" || !l.texte.includes("Bo") || !l.texte.includes("l'a lancé sur sa sauvegarde."))
      throw new Defaut(`lancé par Bo, la page lit « ${l.texte} » (place ${l.place})`);
    await page.close();
  },

  /** Défaut 1.8 b (lu le 6 décembre 2026, corrigé le 7) : après une
   * « nouvelle partie » lancée par cette personne avec une identité, changer
   * d'appareil Wii relance « ma sauvegarde » (2), la partie qu'elle vient de
   * créer. La page d'avant relançait 0 : le worker rangeait cette partie dans
   * l'historique et repartait à vide.
   *
   * Relecture du 8 décembre 2026 : la page décide d'après ce que le salon
   * dit du lancement en cours (`Room.lancement`) et de sa socket (une personne
   * `moi`), et non d'après `/api/me`. Le salon demande l'identité à part pour
   * la route et pour la socket ; la socket est celle qui enverra la relance.
   * Six cas, chacun avec l'annonce qu'un vrai salon aurait faite : la page de
   * 74ec223 relançait 0 partout, celle de 567d602 relançait 0 quand `/api/me`
   * n'avait pas d'identité (cas 2 et 4). Chaque cas est jugé, puis tous les
   * défauts vus sont dits ensemble. Le câblage est celui d'`App.tsx` : l'état
   * de la salle, le choix d'appareil du menu et le `begin` envoyé. */
  async "relance-nouvelle-partie"() {
    const AMI = { name: "Ami", id: "a", moi: true, seat: null, seat_pending: false };
    const BO_ID = { name: "Bo", id: "b", moi: false, seat: null, seat_pending: false };
    const BO_ANONYME = { name: "Bo", id: null, moi: false, seat: null, seat_pending: false };
    const CAS = [
      { nom: "1, sa nouvelle partie", identite: true, socket: true, starter: MOI,
        lancement: { par: AMI, sauvegarde: "lanceur" }, attendu: 2 },
      { nom: "2, sa nouvelle partie, /api/me sans identité", identite: false, socket: true, starter: MOI,
        lancement: { par: AMI, sauvegarde: "lanceur" }, attendu: 2 },
      { nom: "3, la partie neuve commune, sans identité", identite: false, socket: false, starter: MOI,
        lancement: { par: { ...AMI, id: null, moi: false }, sauvegarde: "neuve" }, attendu: 0 },
      { nom: "4, la nouvelle partie de Bo, sans identité", identite: false, socket: false, starter: BO,
        lancement: { par: BO_ID, sauvegarde: "lanceur" }, attendu: null },
      { nom: "5, la nouvelle partie de Bo, identifiée", identite: true, socket: true, starter: BO,
        lancement: { par: BO_ID, sauvegarde: "lanceur" }, attendu: null },
      { nom: "6, la partie neuve commune de Bo, identifiée", identite: true, socket: true, starter: BO,
        lancement: { par: BO_ANONYME, sauvegarde: "neuve" }, attendu: null },
    ];
    const defauts = [];
    for (const cas of CAS) {
      const page = await nouvelle(PC, {
        salle: {
          jeu: 2,
          identite: cas.identite,
          identiteSocket: cas.socket,
          // Sans identité sur la socket, personne n'est chef (`people.owner`).
          chef: cas.socket ? "moi" : null,
          bo: cas.starter === BO,
          lancement: cas.lancement,
        },
        stockage: { "nel3ab:name": "Ami" },
      });
      await entrer(page);
      await imageEnPlace(page);
      // Le salon annonce la nouvelle partie, cette page sur la Wiimote.
      banc.annoncer({
        game: "Mario Kart Wii",
        save: "nouvelle partie",
        saveSlot: 0,
        starter: cas.starter,
        pads: { [MOI]: 1 },
      });
      if (!(await jusqua(() => page.$("#booting").then(Boolean), 3000)))
        throw new Precondition(`${cas.nom} : l'annonce ne montre pas l'écran de chargement`);
      banc.redemarrer();
      if (!(await jusqua(() => page.$("#booting").then((b) => !b), 15000)))
        throw new Precondition(`${cas.nom} : l'écran de chargement ne s'en va pas après le redémarrage`);
      await imageEnPlace(page);
      await menu(page, "manettes");
      const coche = await page.evaluate(() => document.querySelector("#pick-pad-1")?.checked ?? null);
      if (coche !== true) throw new Precondition(`${cas.nom} : la Wiimote annoncée n'est pas l'appareil coché (${coche})`);
      const avant = banc.journal.evenements.length;
      await cliquer(page, "label:has(#pick-pad-0)");
      const begin = () =>
        banc.journal.evenements
          .slice(avant)
          .map((e) => e.quoi)
          .find((q) => Array.isArray(q) && q[0] === "preparation" && q[1]?.action === "begin");
      const refus = () =>
        page.evaluate(() => document.querySelector(".n3-preparation-error")?.textContent ?? "");
      await jusqua(async () => begin() !== undefined || (await refus()) !== "", 4000);
      const envoye = begin();
      if (cas.attendu === null) {
        if (envoye) defauts.push(`${cas.nom} : la page relance ${JSON.stringify(envoye[1])}`);
        else if (!/bibliothèque/.test(await refus()))
          defauts.push(`${cas.nom} : la page ne dit pas de passer par la bibliothèque (« ${await refus()} »)`);
      } else if (!envoye) {
        // Un refus est un défaut quand une relance était attendue ; seul
        // « rien du tout » est une précondition.
        const dit = await refus();
        if (dit === "") throw new Precondition(`${cas.nom} : ni begin envoyé, ni refus`);
        defauts.push(`${cas.nom} : la page refuse (« ${dit} ») au lieu de relancer ${cas.attendu}`);
      } else if (envoye[1].save !== cas.attendu || envoye[1].key !== "mkw.rvz")
        defauts.push(`${cas.nom} : la relance demande ${JSON.stringify(envoye[1])}, pas la sauvegarde ${cas.attendu}`);
      await page.close();
    }
    if (defauts.length > 0) throw new Defaut(defauts.join(" ; "));
  },

  /** Sauvegardes multiples (8 décembre 2026, contrats §5.1, §3.3, §3.10) : la
   * fiche d'un jeu face à un salon qui numérote. Mario Party 4 a trois
   * sauvegardes d'Ami (le n°3 « Run 100 % » écrit le 7 décembre, le n°2
   * nommé « <b>x</b> », le n°1), Mario Kart Wii en a quatre, puis cinq.
   *
   * Mario Party 4 : « nouvelle partie », les trois de la plus récente à la
   * plus ancienne sous leur nom, « tout débloqué » en dernier ; le nom
   * `<b>x</b>` se lit en texte ; un vrai clic au centre de « Run 100 % »
   * (vérifié par `elementFromPoint`) la coche, et « Lancer » envoie
   * `{save: 2, numero: 3}` ; le n°1 part en `{save: 2}`, sans numéro ; qui
   * lance lit « Sur « Run 100 % ». » quand le salon lui annonce le n°3.
   * Mario Kart Wii à 4 sauvegardes : « nouvelle partie » se coche d'office et
   * part en `{save: 0}`. Une autre salle crée la cinquième, la fiche se
   * rouvre : « nouvelle partie », cochée à l'ouverture d'après la liste
   * d'avant, devient grisée à la relecture et dit pourquoi ; la plus récente
   * est cochée à sa place, et « Lancer » la reprend ; un vrai clic sur la
   * ligne grisée ne la coche pas, et les flèches la sautent. Le salon d'avant
   * (la liste sans numéro) : la fiche de D83, et rien ne part avec `numero`.
   * La page lit la liste avec `numeros=1`. Rouge sur la page de 11c44e2, qui
   * lit la liste sans `numeros` et ne connaît qu'une sauvegarde par jeu. */
  async "fiche-numerotee"() {
    const HIER = "2026-12-07T20:00:00Z";
    const MP4 = [
      { jeu: 0, numero: 3, nom: "Run 100 %", ecrite: HIER },
      { jeu: 0, numero: 2, nom: "<b>x</b>", ecrite: "2026-12-07T08:00:00Z" },
      { jeu: 0, numero: 1 },
    ];
    const MKW = (combien) => Array.from({ length: combien }, (_, i) => ({ jeu: 2, numero: combien - i }));
    const page = await nouvelle(PC, { salle: { jeu: null, sauvegardes: [...MP4, ...MKW(4)] } });
    await entrer(page);
    if (!(await jusqua(() => page.$("#rayonnage [data-jeu]").then(Boolean), 5000)))
      throw new Precondition("la salle sans jeu ne montre pas ses jeux (#rayonnage absent)");
    const defauts = [];
    const ouvrir = async (jeu) => {
      if (await page.$("#ficheJeu")) {
        await page.keyboard.press("Escape");
        await jusqua(() => page.$("#ficheJeu").then((f) => !f), 2000);
      }
      await page.click(`#rayonnage [data-jeu="${jeu}"]`);
      if (!(await jusqua(() => page.$("#ficheJeu").then(Boolean), 3000)))
        throw new Precondition(`la cartouche ${jeu} n'ouvre pas la fiche du jeu`);
      if (!(await jusqua(() => page.$eval("#ficheJeuAgir", (b) => !b.disabled).catch(() => false), 5000)))
        throw new Precondition(`la fiche du jeu ${jeu} reste grisée : ses sauvegardes ne se lisent pas`);
      await sleep(200);
    };
    /** Les choix de la fiche, dans l'ordre du rendu. */
    const choix = () =>
      page.$$eval("#ficheJeuChoix input[type=radio]", (radios) =>
        radios.map((r) => {
          const label = r.closest("label");
          const spans = label.querySelectorAll("span.flex > span");
          return {
            id: r.id.replace(/^ficheJeu-/, ""),
            nom: spans[0]?.textContent ?? "",
            aide: spans[1]?.textContent ?? "",
            grise: r.disabled,
            coche: r.checked,
            balises: label.querySelectorAll("b, i, img, script").length,
          };
        }),
      );
    const lances = () =>
      banc.journal.evenements
        .filter((e) => Array.isArray(e.quoi) && e.quoi[0] === "preparation" && e.quoi[1]?.action === "begin")
        .map((e) => e.quoi[1]);
    /** Un vrai clic au centre du libellé d'un choix : amené en vue, et son
     * centre rend bien ce libellé (`elementFromPoint`). */
    const cliquerChoix = async (id) => {
      const sel = `#ficheJeu-${CSS_ID(id)}`;
      if (!(await page.$(sel))) throw new Precondition(`le choix ${id} n'est pas dans la fiche`);
      await page.$eval(sel, (n) => n.closest("label").scrollIntoView({ block: "center" }));
      await sleep(100);
      const c = await page.$eval(sel, (n) => {
        const label = n.closest("label");
        const r = label.getBoundingClientRect();
        const x = r.left + r.width / 2;
        const y = r.top + r.height / 2;
        const ici = document.elementFromPoint(x, y);
        return { x, y, touche: ici !== null && label.contains(ici) };
      });
      if (!c.touche) throw new Precondition(`le centre du choix ${id} ne le touche pas (elementFromPoint)`);
      await page.mouse.click(c.x, c.y);
      await sleep(150);
    };
    /** « Lancer », et le `begin` qu'il envoie, ou `null` s'il n'envoie rien. */
    const lancer = async () => {
      const avant = lances().length;
      await page.click("#rayonnage [data-lancer] #ficheJeuAgir");
      return (await jusqua(() => lances().length > avant, 3000)) ? lances()[avant] : null;
    };

    // Mario Party 4 : trois sauvegardes numérotées.
    await ouvrir(0);
    const mp4 = await choix();
    const ids = mp4.map((c) => c.id).join(",");
    if (ids !== "0,2-3,2-2,2,1")
      defauts.push(`Mario Party 4 montre les choix ${ids || "(aucun)"}, pas « nouvelle partie », les n°3, 2, 1, puis « tout débloqué »`);
    const noms = mp4.map((c) => c.nom);
    if (noms.join("|") !== "nouvelle partie|Run 100 %|<b>x</b>|Sauvegarde 1|tout débloqué")
      defauts.push(`les noms lus : ${JSON.stringify(noms)}`);
    if (mp4.some((c) => c.balises > 0)) defauts.push("un nom de sauvegarde est rendu en HTML");
    if (mp4[0] && mp4[0].aide !== "nouvelle partie pour ton compte : une sauvegarde de plus, les autres restent")
      defauts.push(`« nouvelle partie » dit « ${mp4[0].aide} »`);
    if (!banc.journal.adressesListes.length) throw new Precondition("la fiche n'a pas lu la liste du salon");
    const adresses = banc.journal.adressesListes.map((a) => new URLSearchParams(a));
    if (!adresses.every((a) => a.get("numeros") === "1" && a.get("strict") === "1"))
      defauts.push(`la liste est lue sans numeros=1 ou strict=1 (${banc.journal.adressesListes.join(" ")})`);
    if (defauts.length === 0) {
      await cliquerChoix("2-3");
      if (!(await choix()).find((c) => c.id === "2-3")?.coche) defauts.push("un vrai clic ne coche pas « Run 100 % »");
      const n3 = await lancer();
      if (n3 === null) throw new Precondition("« Lancer » n'envoie rien au salon");
      if (n3.save !== 2 || n3.numero !== 3 || n3.game !== 0 || n3.key !== "mp4.iso")
        defauts.push(`« Run 100 % » part sur ${JSON.stringify(n3)}, pas {save: 2, numero: 3}`);
      await cliquerChoix("2");
      const n1 = await lancer();
      if (n1 === null) throw new Precondition("« Lancer » n'envoie rien au salon");
      if (n1.save !== 2 || "numero" in n1) defauts.push(`« Sauvegarde 1 » part sur ${JSON.stringify(n1)}, pas {save: 2} sans numéro`);
      await capture(page, "fiche-numerotee-mp4");
    }

    // Mario Kart Wii à 4 sauvegardes : « nouvelle partie » se coche
    // d'office et part.
    await ouvrir(2);
    const quatre = (await choix()).find((c) => c.id === "0");
    if (!quatre || quatre.grise) defauts.push("à 4 sauvegardes, « nouvelle partie » ne se choisit plus");
    else if (!quatre.coche) defauts.push("à 4 sauvegardes, « nouvelle partie » n'est pas cochée d'office");
    else {
      const neuve4 = await lancer();
      if (neuve4 === null) throw new Precondition("« Lancer » n'envoie rien au salon");
      if (neuve4.save !== 0 || "numero" in neuve4 || neuve4.game !== 2)
        defauts.push(`à 4 sauvegardes, « nouvelle partie » part sur ${JSON.stringify(neuve4)}`);
    }

    // Une autre salle crée la cinquième ; la fiche se rouvre et relit la
    // liste. Elle s'ouvre d'après la liste d'avant, « nouvelle partie »
    // cochée, et la relecture la grise.
    await page.keyboard.press("Escape");
    await jusqua(() => page.$("#ficheJeu").then((f) => !f), 2000);
    banc.regler({ sauvegardes: [...MP4, ...MKW(5)] });
    const listes = banc.journal.listes;
    await ouvrir(2);
    if (banc.journal.listes <= listes) throw new Precondition("rouvrir la fiche n'a pas relu la liste du salon");
    const mkw = await choix();
    const neuve = mkw.find((c) => c.id === "0");
    if (!neuve) defauts.push("au plafond, « nouvelle partie » disparaît de la fiche au lieu de dire pourquoi");
    else {
      if (!neuve.grise) defauts.push(`à 5 sauvegardes, « nouvelle partie » se coche encore (« ${neuve.aide} »)`);
      if (neuve.aide !== "tu as déjà 5 sauvegardes de ce jeu : reprends-en une")
        defauts.push(`à 5 sauvegardes, « nouvelle partie » dit « ${neuve.aide} »`);
    }
    if (mkw.map((c) => c.id).join(",") !== "0,2-5,2-4,2-3,2-2,2,1")
      defauts.push(`Mario Kart Wii montre ${mkw.map((c) => c.id).join(",")}`);
    if (neuve?.grise) {
      const coche = mkw.find((c) => c.coche)?.id ?? null;
      if (coche !== "2-5") defauts.push(`au plafond, la fiche coche ${coche === null ? "rien" : `« ${coche} »`} au lieu de la plus récente`);
      const plafond = await lancer();
      if (plafond === null) defauts.push("au plafond, « Lancer » n'envoie rien");
      else if (plafond.save !== 2 || plafond.numero !== 5 || plafond.game !== 2)
        defauts.push(`au plafond, « Lancer » envoie ${JSON.stringify(plafond)}, pas {save: 2, numero: 5}`);
      await cliquerChoix("0");
      if ((await choix()).find((c) => c.id === "0")?.coche) defauts.push("un vrai clic coche « nouvelle partie » grisée");
      // Les flèches parcourent les choix et sautent la ligne grisée.
      await cliquerChoix("2-4");
      await page.focus("#ficheJeu-2-4");
      const poses = [];
      for (const touche of ["ArrowUp", "ArrowUp", "ArrowDown", "ArrowDown", "ArrowDown", "ArrowDown", "ArrowDown", "ArrowDown"]) {
        await page.keyboard.press(touche);
        poses.push(await page.evaluate(() => document.activeElement?.id ?? ""));
      }
      if (!poses.every((id) => id.startsWith("ficheJeu-")))
        throw new Precondition(`les flèches sortent des choix (${poses.join(", ")})`);
      if (poses.includes("ficheJeu-0")) defauts.push(`les flèches se posent sur « nouvelle partie » grisée (${poses.join(", ")})`);
      if (new Set(poses).size < 4) throw new Precondition(`les flèches ne parcourent pas les choix (${poses.join(", ")})`);
      await capture(page, "fiche-numerotee-plafond");
    }

    // Qui lance « Run 100 % » lit son nom sur l'écran de chargement, quand
    // le salon lui annonce le n°3 (`saveNumero`, à sa page seule).
    await page.keyboard.press("Escape");
    banc.annoncer({ game: "Mario Party 4", save: "la sauvegarde d'Ami", saveSlot: 2, saveNumero: 3, starter: MOI });
    if (!(await jusqua(() => page.$("#booting").then(Boolean), 3000)))
      throw new Precondition("l'annonce ne montre pas l'écran de chargement");
    const ecran = await texte(page, "#booting");
    if (!ecran.includes("Sur « Run 100 % ».")) defauts.push(`qui lance « Run 100 % » lit « ${ecran} »`);
    await capture(page, "fiche-numerotee-chargement");
    await page.close();

    // Le salon d'avant : sa liste ne porte pas de numéro. La fiche de D83,
    // et la reprise part sans `numero`.
    const avant = await nouvelle(PC, { salle: { jeu: null, sauvegardes: [0] } });
    await entrer(avant);
    if (!(await jusqua(() => avant.$("#rayonnage [data-jeu]").then(Boolean), 5000)))
      throw new Precondition("la salle sans jeu ne montre pas ses jeux (#rayonnage absent)");
    await avant.click('#rayonnage [data-jeu="0"]');
    if (!(await jusqua(() => avant.$eval("#ficheJeuAgir", (b) => !b.disabled).catch(() => false), 5000)))
      throw new Precondition("la fiche de Mario Party 4 reste grisée face au salon d'avant");
    await sleep(200);
    const d83 = await avant.$$eval("#ficheJeuChoix input[type=radio]", (rs) =>
      rs.map((r) => `${r.id.replace(/^ficheJeu-/, "")}:${r.closest("label").querySelector("span.flex > span")?.textContent}`),
    );
    if (d83.join(",") !== "0:nouvelle partie,2:ma sauvegarde,1:tout débloqué")
      defauts.push(`face au salon d'avant, la fiche montre ${d83.join(", ")}`);
    const avantLances = banc.journal.evenements.length;
    await avant.$eval("#ficheJeu-2", (n) => n.closest("label").scrollIntoView({ block: "center" }));
    const c2 = await avant.$eval("#ficheJeu-2", (n) => {
      const r = n.closest("label").getBoundingClientRect();
      return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
    });
    await avant.mouse.click(c2.x, c2.y);
    await sleep(150);
    await avant.click("#rayonnage [data-lancer] #ficheJeuAgir");
    const begin = () =>
      banc.journal.evenements
        .slice(avantLances)
        .map((e) => e.quoi)
        .find((q) => Array.isArray(q) && q[0] === "preparation" && q[1]?.action === "begin")?.[1];
    if (!(await jusqua(() => begin() !== undefined, 3000))) throw new Precondition("« Lancer » n'envoie rien au salon d'avant");
    if (begin().save !== 2 || "numero" in begin())
      defauts.push(`face au salon d'avant, « ma sauvegarde » part sur ${JSON.stringify(begin())}`);
    await avant.close();
    if (defauts.length > 0) throw new Defaut(defauts.join(" ; "));
  },

  /** Sauvegardes multiples (contrats §5.1, §3.5) : un nom de 32 caractères,
   * la limite du salon, tient dans la fiche d'un jeu aux sept tailles de
   * bureau, dans le rayonnage de l'écran éteint comme dans le menu. Aucun
   * débordement : le libellé reste dans sa ligne, la ligne dans la fiche,
   * et rien ne défile de côté. Les tailles de téléphone sont sorties de la
   * porte (ADR D82). Mesuré avec 32 « W », le plus large sans coupure
   * possible, et un nom de 32 caractères avec ses espaces. Chaque mesure est
   * écrite au journal de l'étape. */
  async "fiche-nom-32"() {
    const NOMS = ["W".repeat(32), "Run 100 % sans dégâts, tout seul"];
    for (const nom of NOMS)
      if ([...nom].length !== 32) throw new Error(`le nom « ${nom} » ne fait pas 32 caractères`);
    const BUREAUX = [
      { width: 1024, height: 640 },
      { width: 1280, height: 720 },
      { width: 1280, height: 800 },
      { width: 1366, height: 768 },
      { width: 1440, height: 900 },
      { width: 1680, height: 1050 },
      { width: 1920, height: 1080 },
    ];
    const sauvegardes = [
      { jeu: 2, numero: 3, nom: NOMS[0], ecrite: "2026-12-07T20:00:00Z" },
      { jeu: 2, numero: 2, nom: NOMS[1], ecrite: "2026-12-07T08:00:00Z" },
      { jeu: 2, numero: 1 },
    ];
    /** La fiche ouverte : chaque libellé, sa ligne, la fiche, et ce qui
     * défilerait de côté. Des nombres, pas un DOMRect (il arrive vide). */
    const mesurer = (page, base) =>
      page.evaluate((b) => {
        const fiche = document.getElementById(b);
        const f = fiche.getBoundingClientRect();
        const lignes = [...fiche.querySelectorAll(`#${b}Choix label`)].map((label) => {
          const nom = label.querySelector("span.flex > span");
          const l = label.getBoundingClientRect();
          const n = nom.getBoundingClientRect();
          return {
            nom: nom.textContent,
            nomDeborde: nom.scrollWidth - nom.clientWidth,
            ligneDeborde: label.scrollWidth - label.clientWidth,
            horsDeLaFiche: Math.max(l.right - f.right, f.left - l.left, n.right - f.right),
            hauteur: Math.round(l.height),
            largeurNom: Math.round(n.width),
          };
        });
        const deborde = [];
        for (let el = fiche; el; el = el.parentElement)
          if (el.scrollWidth - el.clientWidth > 1 && getComputedStyle(el).overflowX !== "hidden")
            deborde.push(`${el.tagName.toLowerCase()}${el.id ? `#${el.id}` : ""}:${el.scrollWidth - el.clientWidth}`);
        return { largeurFiche: Math.round(f.width), lignes, deborde, pageDeborde: document.documentElement.scrollWidth - document.documentElement.clientWidth };
      }, base);
    const defauts = [];
    const mesures = [];
    const juger = (vue, ou, m) => {
      for (const l of m.lignes.filter((x) => NOMS.includes(x.nom))) {
        const quoi = `${vue.width}×${vue.height}, ${ou}, « ${l.nom.slice(0, 8)}… »`;
        if (l.nomDeborde > 1) defauts.push(`${quoi} : le nom déborde de ${l.nomDeborde} px`);
        if (l.ligneDeborde > 1) defauts.push(`${quoi} : la ligne déborde de ${l.ligneDeborde} px`);
        if (l.horsDeLaFiche > 1) defauts.push(`${quoi} : la ligne sort de la fiche de ${Math.round(l.horsDeLaFiche)} px`);
      }
      if (m.deborde.length) defauts.push(`${vue.width}×${vue.height}, ${ou} : défile de côté (${m.deborde.join(", ")})`);
      if (m.pageDeborde > 1) defauts.push(`${vue.width}×${vue.height}, ${ou} : la page défile de côté de ${m.pageDeborde} px`);
      const vus = m.lignes.filter((x) => NOMS.includes(x.nom)).length;
      if (vus !== NOMS.length) throw new Precondition(`${vue.width}×${vue.height}, ${ou} : ${vus} nom(s) long(s) dans la fiche sur ${NOMS.length}`);
      mesures.push({
        vue: `${vue.width}x${vue.height}`,
        ou,
        largeurFiche: m.largeurFiche,
        hauteurs: m.lignes.filter((x) => NOMS.includes(x.nom)).map((x) => x.hauteur),
        largeursNom: m.lignes.filter((x) => NOMS.includes(x.nom)).map((x) => x.largeurNom),
      });
    };
    for (const vue of BUREAUX) {
      // Le rayonnage de l'écran éteint.
      const page = await nouvelle(vue, { salle: { jeu: null, sauvegardes } });
      await entrer(page);
      if (!(await jusqua(() => page.$("#rayonnage [data-jeu]").then(Boolean), 5000)))
        throw new Precondition(`${vue.width} px : la salle sans jeu ne montre pas ses jeux`);
      await page.click('#rayonnage [data-jeu="2"]');
      if (!(await jusqua(() => page.$eval("#ficheJeuAgir", (b) => !b.disabled).catch(() => false), 5000)))
        throw new Precondition(`${vue.width} px : la fiche reste grisée`);
      await sleep(300);
      juger(vue, "rayonnage", await mesurer(page, "ficheJeu"));
      await capture(page, `fiche-nom-32-rayonnage-${vue.width}`);
      await page.close();
      // Le menu, un jeu en cours : la fiche dans la colonne.
      const menuPage = await nouvelle(vue, { salle: { jeu: 0, sauvegardes } });
      await entrer(menuPage);
      await imageEnPlace(menuPage);
      await menu(menuPage, "jeux");
      const ligne = await menuPage.$("#item-game2");
      if (!ligne) {
        // Plusieurs consoles : la Wii s'ouvre sous son en-tête.
        await menuPage.evaluate(() => document.getElementById("item-console-wii")?.click());
        await sleep(300);
      }
      if (!(await jusqua(() => menuPage.$eval("#item-game2", (n) => n.getAttribute("aria-disabled") !== "true").catch(() => false), 5000)))
        throw new Precondition(`${vue.width} px : Mario Kart Wii ne se choisit pas dans le menu`);
      await menuPage.evaluate(() => document.getElementById("item-game2")?.click());
      if (!(await jusqua(() => menuPage.$eval("#ficheAgir", (b) => !b.disabled).catch(() => false), 5000)))
        throw new Precondition(`${vue.width} px : la fiche du menu reste grisée`);
      await sleep(300);
      juger(vue, "menu", await mesurer(menuPage, "fiche"));
      await capture(menuPage, `fiche-nom-32-menu-${vue.width}`);
      await menuPage.close();
    }
    console.log(JSON.stringify({ "fiche-nom-32": mesures }));
    if (defauts.length > 0) throw new Defaut(defauts.join(" ; "));
  },

  /** Sauvegardes multiples (contrats §5.1, §3.5) : après le lancement d'une
   * sauvegarde numérotée, changer d'appareil Wii reprend CETTE sauvegarde.
   * Le salon dit son numéro dans la salle qu'il publie à la page de qui a
   * lancé, et à elle seule (`lancement.numero`, relecture du 8 décembre
   * 2026, défaut 2) : la page le relit après un rechargement. Après une
   * « nouvelle partie » n°3 ou la reprise du n°2, la relance envoie
   * `{save: 2, numero}` ; après le n°1, `{save: 2}` sans numéro ; et cela
   * aussi quand la liste n'a pas encore répondu, qu'elle est muette, ou que
   * la route n'a pas d'identité (les trois cas de la relecture : la page
   * d'intégration 305c24c y relançait le n°1). Les jumeaux : sans numéro
   * lisible d'un salon qui numérote, ou face à un salon d'avant dont la
   * liste numérote, la page refuse et renvoie à la bibliothèque. Le cas du
   * salon d'avant sans liste numérotée (relance 2) est
   * `relance-nouvelle-partie`. Rouge sur la page de 11c44e2, qui relance
   * `{save: 2}` quoi que dise le salon. */
  async "relance-numerotee"() {
    const AMI = { name: "Ami", id: "a", moi: true, seat: null, seat_pending: false };
    const SAUVEGARDES = [
      { jeu: 2, numero: 3, ecrite: "2026-12-07T20:00:00Z" },
      { jeu: 2, numero: 2, nom: "Avec Bo", ecrite: "2026-12-07T08:00:00Z" },
      { jeu: 2, numero: 1 },
    ];
    const lancement = (numero) => ({
      par: AMI,
      sauvegarde: "lanceur",
      ...(numero === undefined ? {} : { numero }),
    });
    const CAS = [
      { nom: "1, sa nouvelle partie n°3, page rechargée", numero: 3, attendu: { save: 2, numero: 3 } },
      { nom: "2, sa première sauvegarde (n°1)", numero: 1, attendu: { save: 2 } },
      { nom: "3, la reprise de son n°2", numero: 2, attendu: { save: 2, numero: 2 } },
      {
        nom: "4, la liste pas encore lue",
        numero: 3,
        salle: { sauvegardesDelaiMs: 4000 },
        avantLaListe: true,
        attendu: { save: 2, numero: 3 },
      },
      { nom: "5, la liste muette", numero: 3, salle: { sauvegardes: "muettes" }, attendu: { save: 2, numero: 3 } },
      {
        nom: "6, la route sans identité",
        numero: 3,
        salle: { identite: false },
        sansListe: true,
        attendu: { save: 2, numero: 3 },
      },
      { nom: "7, un salon qui numérote sans numéro lisible", numero: null, attendu: null },
      { nom: "8, un salon d'avant face à une liste qui numérote", numero: undefined, attendu: null },
    ];
    const defauts = [];
    for (const cas of CAS) {
      const page = await nouvelle(PC, {
        salle: {
          jeu: 2,
          chef: "moi",
          sauvegardes: SAUVEGARDES,
          lancement: lancement(cas.numero),
          ...(cas.salle ?? {}),
        },
        stockage: { "nel3ab:name": "Ami", "nel3ab:pad": "1" },
      });
      await entrer(page);
      await imageEnPlace(page);
      const listes = banc.journal.listes;
      await menu(page, "manettes");
      if (cas.sansListe) {
        // Sans identité sur la route, la page ne lit pas la liste : rien ne
        // dit si le salon numérote.
        await sleep(500);
        if (banc.journal.listes > listes) throw new Precondition(`${cas.nom} : la page lit la liste sans identité`);
      } else {
        // La liste se relit à l'ouverture du menu.
        if (!(await jusqua(() => banc.journal.listes > listes, 3000)))
          throw new Precondition(`${cas.nom} : l'ouverture du menu ne relit pas la liste`);
        if (!cas.avantLaListe) await sleep(300);
      }
      const coche = await page.evaluate(() => document.querySelector("#pick-pad-1")?.checked ?? null);
      if (coche !== true) throw new Precondition(`${cas.nom} : la Wiimote n'est pas l'appareil coché (${coche})`);
      const lues = banc.journal.listes;
      const avant = banc.journal.evenements.length;
      await cliquer(page, "label:has(#pick-pad-0)");
      const begin = () =>
        banc.journal.evenements
          .slice(avant)
          .map((e) => e.quoi)
          .find((q) => Array.isArray(q) && q[0] === "preparation" && q[1]?.action === "begin");
      const refus = () => page.evaluate(() => document.querySelector(".n3-preparation-error")?.textContent ?? "");
      await jusqua(async () => begin() !== undefined || (await refus()) !== "", 4000);
      if (cas.avantLaListe && banc.journal.listes !== lues)
        throw new Precondition(`${cas.nom} : une autre lecture de la liste est partie pendant le geste`);
      const envoye = begin()?.[1];
      if (cas.attendu === null) {
        if (envoye) defauts.push(`${cas.nom} : la page relance ${JSON.stringify(envoye)} sans savoir laquelle`);
        else if (!/bibliothèque/.test(await refus()))
          defauts.push(`${cas.nom} : la page ne dit pas de passer par la bibliothèque (« ${await refus()} »)`);
      } else if (!envoye) {
        const dit = await refus();
        if (dit === "") throw new Precondition(`${cas.nom} : ni begin envoyé, ni refus`);
        defauts.push(`${cas.nom} : la page refuse (« ${dit} ») au lieu de relancer ${JSON.stringify(cas.attendu)}`);
      } else {
        const recu = { save: envoye.save, ...("numero" in envoye ? { numero: envoye.numero } : {}) };
        if (JSON.stringify(recu) !== JSON.stringify(cas.attendu) || envoye.key !== "mkw.rvz")
          defauts.push(`${cas.nom} : la relance demande ${JSON.stringify(envoye)}, pas ${JSON.stringify(cas.attendu)}`);
      }
      await page.close();
    }
    if (defauts.length > 0) throw new Defaut(defauts.join(" ; "));
  },

  /** D86, trou connu : la ligne de la préparation disait « Sauvegarde : ma
   * sauvegarde » sur toutes les pages, et ne nommait pas une sauvegarde
   * numérotée. La page de qui prépare lit le nom de la sauvegarde que le
   * salon ne lui dit qu'à elle (`numero_prepare`), les autres « la
   * sauvegarde de … ». Les jumeaux : la même préparation sans numéro (un
   * salon d'avant) garde « ma sauvegarde » ; une nouvelle partie garde son
   * mot. Rouge sur la page d'intégration 305c24c. */
  async "preparation-numerotee"() {
    const SAUVEGARDES = [
      { jeu: 2, numero: 3, nom: "Run 100 %", ecrite: "2026-12-07T20:00:00Z" },
      { jeu: 2, numero: 1 },
    ];
    const reprise = (starter) => ({ ...preparation(2, [1, 0], false), save: 2, starter });
    const CAS = [
      { nom: "qui prépare, son n°3", salle: { preparation: reprise(MOI), numeroPrepare: 3 }, attendu: "Wii · Sauvegarde : Run 100 %" },
      { nom: "qui prépare, son n°1", salle: { preparation: reprise(MOI), numeroPrepare: 1 }, attendu: "Wii · Sauvegarde : Sauvegarde 1" },
      { nom: "un autre", salle: { preparation: reprise(BO), chef: "bo" }, attendu: "Wii · Sauvegarde : la sauvegarde de Bo" },
      { nom: "qui prépare, salon d'avant", salle: { preparation: reprise(MOI) }, attendu: "Wii · Sauvegarde : ma sauvegarde" },
      { nom: "une nouvelle partie", salle: { preparation: preparation(2, [1, 0], false) }, attendu: "Wii · Sauvegarde : nouvelle partie" },
    ];
    const defauts = [];
    for (const cas of CAS) {
      const page = await nouvelle(PC, {
        salle: { jeu: 2, bo: true, chef: "moi", sauvegardes: SAUVEGARDES, ...cas.salle },
      });
      await entrer(page);
      if (!(await jusqua(() => page.$("#preparation").then(Boolean), 8000)))
        throw new Precondition(`${cas.nom} : la préparation ne se montre pas`);
      // La ligne se nomme quand la liste a répondu : la page la lit à
      // l'arrivée et à chaque ouverture.
      const ligne = () => page.evaluate(() => document.querySelector("#preparation .n3-prep-jeu span")?.textContent ?? "");
      if (!(await jusqua(async () => (await ligne()) === cas.attendu, 4000)))
        defauts.push(`${cas.nom} : la ligne dit « ${await ligne()} », pas « ${cas.attendu} »`);
      if (cas.nom === "un autre" && /Run|Sauvegarde 3/.test(await texte(page, "#preparation")))
        defauts.push("la page d'un autre nomme la sauvegarde de qui prépare");
      await page.close();
    }
    if (defauts.length > 0) throw new Defaut(defauts.join(" ; "));
  },

  /** Labos du 8 décembre 2026 : après un refus du worker (verrou de la
   * personne, Switch prise) ou un plantage avant le moteur, l'écran de
   * chargement restait sur « … démarre », puis « Aucune image en 6 min ».
   * Le salon publie le lancement que le worker n'a pas démarré
   * (`demarrage_rate`, l'identifiant que l'annonce a porté) : l'écran le dit
   * tout de suite, et « Choisir un jeu » ouvre les jeux. Le jumeau : un
   * autre identifiant (un lancement d'avant) ne change rien. Rouge sur la
   * page d'intégration 305c24c. */
  async "chargement-revenu"() {
    const page = await nouvelle(PC, { salle: { jeu: null, chef: "moi" } });
    await entrer(page);
    banc.annoncer({ game: "Mario Kart Wii", save: "nouvelle partie", saveSlot: 0, starter: MOI, lancement: "a1b2c3d4e5f6" });
    if (!(await jusqua(() => page.$("#booting").then(Boolean), 3000)))
      throw new Precondition("l'annonce ne montre pas l'écran de chargement");
    const ecran = () => texte(page, "#booting");
    banc.regler({ demarrageRate: "ffffffffffff" });
    await sleep(1500);
    if ((await ecran()).includes("revenue sur son menu"))
      throw new Defaut("l'échec d'un autre lancement s'affiche sur celui-ci");
    if (!(await page.$("#booting"))) throw new Precondition("l'écran de chargement est parti sans image");
    banc.regler({ demarrageRate: "a1b2c3d4e5f6" });
    const defauts = [];
    if (!(await jusqua(async () => (await ecran()).includes("Le jeu n'a pas démarré : la salle est revenue sur son menu."), 4000)))
      defauts.push(`l'écran ne dit pas la salle revenue sur son menu (« ${await ecran()} »)`);
    const bouton = await page.$("#bootingAutre");
    if (!bouton) defauts.push("aucun geste pour choisir un jeu");
    else {
      const nom = await page.evaluate((b) => b.textContent.trim(), bouton);
      if (nom !== "Choisir un jeu") defauts.push(`le geste dit « ${nom} »`);
      await cliquer(page, "#bootingAutre");
      if (!(await jusqua(() => page.$("#booting").then((b) => !b), 3000)))
        defauts.push("« Choisir un jeu » laisse l'écran de chargement");
      else {
        // Le menu, ouvert sur sa rubrique Jeux, comme « Choisir un autre jeu »
        // (`etats.mjs`, `chargement-cale`).
        const ouvert = await page
          .waitForSelector("#menu [role=tab][aria-selected=true]", { timeout: 3000 })
          .then(() => page.$eval("#menu [role=tab][aria-selected=true]", (el) => el.id))
          .catch(() => null);
        if (ouvert !== "ray-jeux") defauts.push(`« Choisir un jeu » ouvre ${ouvert ?? "rien"}, pas les jeux`);
      }
    }
    await capture(page, "chargement-revenu");
    await page.close();
    if (defauts.length > 0) throw new Defaut(defauts.join(" ; "));
  },

  /** C10 (chantier menus) : entrer dans une salle où un jeu tourne ne montre
   * jamais l'écran de chargement ; une annonce de démarrage le montre. */
  async "arrivee-sans-chargement"() {
    const page = await nouvelle(PC);
    let vu = false;
    await page.exposeFunction("__vuChargement", () => {
      vu = true;
    });
    await page.evaluateOnNewDocument(() => {
      new MutationObserver(() => {
        if (document.getElementById("booting")) window.__vuChargement?.();
      }).observe(document, { childList: true, subtree: true });
    });
    await entrer(page);
    if (!(await jusqua(() => page.$("#screen").then(Boolean), 5000)))
      throw new Precondition("la salle n'a pas d'image");
    await sleep(5000);
    if (vu) throw new Defaut("l'écran de chargement s'est montré à l'arrivée dans une salle où un jeu tourne");
    // Le jumeau : une annonce de démarrage le montre en moins de 3 s.
    banc.annoncer({ game: "Mario Party 4", save: "nouvelle partie", saveSlot: 0, starter: BO });
    if (!(await jusqua(() => page.$("#booting").then(Boolean), 3000)))
      throw new Precondition("une annonce de démarrage ne montre pas l'écran de chargement");
    if (!vu) throw new Precondition("l'observateur n'a pas vu l'écran de chargement qui est là");
    await page.close();
  },

  /** La relecture: au doigt, « Rendre ma place » et « Quitter la salle » font
   * 44 px de haut, et le clip ne laisse pas son « s » seul à la ligne. */
  async "cibles-tactiles"() {
    const page = await nouvelle(TELEPHONE, { stockage: { "nel3ab:touchpad": "off" } });
    await entrer(page);
    if (!(await page.evaluate(() => matchMedia("(pointer: coarse)").matches)))
      throw new Precondition("le navigateur ne se dit pas tactile");
    await sleep(500);
    const tailles = await page.evaluate(() =>
      Object.fromEntries(
        ["#watchOnly", "#leaveRoom"].map((s) => [s, document.querySelector(s)?.getBoundingClientRect().height ?? 0]),
      ),
    );
    for (const [sel, h] of Object.entries(tailles)) if (h < 44) throw new Defaut(`${sel} fait ${Math.round(h)} px de haut`);
    const clip = await page.evaluate(
      () => [...document.querySelectorAll("button")].map((b) => b.textContent).find((t) => /clip des 45/.test(t)) ?? "",
    );
    if (/45 s/.test(clip)) throw new Defaut("« 45 s » peut se couper entre le nombre et l'unité");
    await page.evaluate(() => document.querySelector("#watchOnly")?.scrollIntoView({ block: "center" }));
    await capture(page, "cibles-tactiles");
    await page.close();
  },

  /** T05: l'avant-salle compte des places, et sa porte dit « Rejoindre »,
   * comme l'accueil des salles. Sous les trois dessins de l'avant-salle. */
  /** L'avant-salle n'a plus qu'un dessin (24 novembre 2026, chantier salon) :
   * la borne et son panneau START. La première place libre est le seul bouton
   * plein, « Prendre la place N », et « manettes libres » ne revient pas. Le
   * jumeau : Bo assis en 2, la place 1 reste conseillée et la 2 n'est pas à
   * prendre. */
  async "avant-salle-places"() {
    for (const bo of [false, true]) {
      const page = await nouvelle(PC, { salle: { bo } });
      await page.goto(banc.url, { waitUntil: "domcontentloaded" });
      await page.waitForSelector("#enter", { timeout: 15000 });
      await sleep(800);
      const vu = await texte(page);
      if (/manettes? libres?/i.test(vu)) throw new Defaut("« manettes libres » dans l'avant-salle");
      const lu = await page.evaluate(() => ({
        porte: document.querySelector("#enter").textContent.trim(),
        pleins: [...document.querySelectorAll(".rt-bouton-plein")].map((b) => b.id),
        etats: [...document.querySelectorAll("#lobbySeats [data-port]")].map((p) => p.dataset.state),
        bascule: document.querySelector("#lookSwitch") !== null,
        // Le centre de chaque place rend la place : un nom de classe partagé
        // avec la borne du cadre a caché toute la borne le 24 novembre 2026,
        // et le DOM seul le laissait passer.
        touchees: [...document.querySelectorAll("#lobbySeats [data-port]")].map((p) => {
          const r = p.getBoundingClientRect();
          return r.width > 0 && p.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2));
        }),
      }));
      if (lu.bascule) throw new Defaut("l'avant-salle propose encore un autre dessin");
      if (lu.etats.length !== 4) throw new Precondition(`${lu.etats.length} places dans le panneau`);
      if (!lu.touchees.every(Boolean)) throw new Defaut(`places qui ne reçoivent pas leur centre : ${lu.touchees}`);
      if (lu.porte !== "Prendre la place 1") throw new Defaut(`la porte dit « ${lu.porte} »`);
      if (lu.pleins.join() !== "enter") throw new Defaut(`boutons pleins : ${lu.pleins.join(", ")}`);
      const deux = bo ? "busy" : "free";
      if (lu.etats[1] !== deux) throw new Defaut(`place 2 « ${lu.etats[1]} », attendu « ${deux} »`);
      await capture(page, `avant-salle-${bo ? "bo" : "vide"}`);
      await page.close();
    }
  },

  /** Une salle pleine (Bo à la 2, Cy, Di et Ed aux autres) : l'avant-salle
   * n'offre aucune place, et « Regarder la partie » est son seul plein.
   * Le jumeau : une place se libère, et « Prendre la place N » redevient le
   * seul plein. */
  async "salle-pleine-avant-salle"() {
    const page = await nouvelle(PC, { salle: { bo: true, occupes: { 1: "Cy", 3: "Di", 4: "Ed" } } });
    await page.goto(banc.url, { waitUntil: "domcontentloaded" });
    await page.waitForSelector("#lobbySeats [data-port]", { timeout: 15000 }).catch(() => {
      throw new Precondition("l'avant-salle ne montre pas ses places");
    });
    await sleep(800);
    const lu = () => page.evaluate(() => ({
      pleins: [...document.querySelectorAll(".rt-bouton-plein")]
        .filter((b) => b.getBoundingClientRect().width > 0).map((b) => b.id),
      regarder: document.querySelector("#watch")?.textContent.trim() ?? null,
      boutons: document.querySelectorAll("#lobbySeats button[data-port]").length,
      noms: [...document.querySelectorAll("#lobbySeats [data-port]")].map((p) => p.textContent.trim()),
      // Le plein reçoit le point en son centre (un nom de classe partagé a
      // déjà caché toute la borne, 24 novembre 2026).
      touche: (() => {
        const b = document.querySelector("#watch");
        const r = b?.getBoundingClientRect();
        return !!r && r.width > 0 && b.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2));
      })(),
    }));
    const plein = await lu();
    if (!plein.noms.every((n) => /Cy|Bo|Di|Ed/.test(n))) throw new Precondition(`places du banc : ${plein.noms}`);
    if (plein.boutons !== 0) throw new Defaut(`${plein.boutons} places à prendre dans une salle pleine`);
    if (plein.pleins.join() !== "watch") throw new Defaut(`boutons pleins d'une salle pleine : ${plein.pleins.join(", ")}`);
    if (plein.regarder !== "Regarder la partie") throw new Defaut(`le plein dit « ${plein.regarder} »`);
    if (!plein.touche) throw new Defaut("« Regarder la partie » ne reçoit pas le point en son centre");
    banc.regler({ occupes: { 1: "Cy", 4: "Ed" } });
    if (!(await jusqua(async () => (await lu()).pleins.join() === "enter", 8000)))
      throw new Defaut(`la place 3 libérée, les pleins restent ${(await lu()).pleins.join(", ")}`);
    await page.close();
  },

  /** `?entrer=jouer&place=3` (lien de l'accueil du salon) entre à la place 3,
   * pas à la première libre, et l'adresse oublie la place une fois prise.
   * Puis le bouton de la place 3 de l'avant-salle fait de même. Le jumeau :
   * Bo tient la 2, un lien vers la 2 ne la lui prend pas. */
  async "place-precise"() {
    const page = await nouvelle(PC);
    await page.goto(`${banc.url}?entrer=jouer&place=3`, { waitUntil: "domcontentloaded" });
    await page.waitForSelector("#screen", { timeout: 15000 }).catch(() => {
      throw new Precondition("`?entrer=jouer&place=3` n'entre pas dans la salle");
    });
    if (!(await jusqua(async () => /place \d/.test(await siege(page)), 8000)))
      throw new Precondition(`entré pour jouer sans place : « ${await siege(page)} »`);
    if (!(await jusqua(async () => /place 3/.test(await siege(page)), 4000)))
      throw new Defaut(`le lien de la place 3 a donné « ${await siege(page)} »`);
    if (!(await jusqua(async () => (await adresse(page)) === "/r/1/?entrer=jouer", 3000)))
      throw new Defaut(`l'adresse garde la place : ${await adresse(page)}`);
    await page.close();

    const avant = await nouvelle(PC);
    await avant.goto(banc.url, { waitUntil: "domcontentloaded" });
    await avant.waitForSelector('#lobbySeats button[data-port="3"]', { timeout: 15000 });
    await sleep(500);
    // Un vrai clic au centre, après avoir vérifié que ce point rend le bouton.
    const centre = await avant.evaluate(() => {
      const b = document.querySelector('#lobbySeats button[data-port="3"]');
      b?.scrollIntoView({ block: "center" });
      const r = b?.getBoundingClientRect();
      if (!b || !r || r.width === 0) return null;
      const x = r.left + r.width / 2;
      const y = r.top + r.height / 2;
      return { x, y, touche: b.contains(document.elementFromPoint(x, y)) };
    });
    if (!centre?.touche) throw new Precondition(`le bouton de la place 3 ne reçoit pas son centre : ${JSON.stringify(centre)}`);
    await avant.mouse.click(centre.x, centre.y);
    await avant.waitForSelector("#screen", { timeout: 15000 });
    if (!(await jusqua(async () => /place 3/.test(await siege(avant)), 8000)))
      throw new Defaut(`« Prendre » de la place 3 a donné « ${await siege(avant)} »`);
    await capture(avant, "place-precise");
    await avant.close();

    const jumeau = await nouvelle(PC, { salle: { bo: true } });
    const prises = (banc.journal.prises ?? []).length;
    await jumeau.goto(`${banc.url}?entrer=jouer&place=2`, { waitUntil: "domcontentloaded" });
    await jumeau.waitForSelector("#screen", { timeout: 15000 });
    if (!(await jusqua(async () => /place \d/.test(await siege(jumeau)), 8000)))
      throw new Precondition(`entré pour jouer sans place : « ${await siege(jumeau)} »`);
    await sleep(1500);
    if ((banc.journal.prises ?? []).length !== prises)
      throw new Defaut("la page a demandé la place 2, tenue par Bo");
    if (!/place 1/.test(await siege(jumeau))) throw new Defaut(`le jumeau tient « ${await siege(jumeau)} »`);
    if ((await adresse(jumeau)) !== "/r/1/?entrer=jouer")
      throw new Defaut(`l'adresse du jumeau garde la place : ${await adresse(jumeau)}`);
    await jumeau.close();
  },

  /** Aïn dans l'avant-salle (24 novembre 2026, chantier salon) : il vit dans
   * le logo de l'en-tête. Bo quitte la place 2 : « depart » se joue, le plein
   * passe à « Prendre la place 2 » sans attendre la scène, et la version
   * jouée n'est pas la pose clé (les ancres `start-2` et le sol `panneau`
   * sont trouvés). Bo revient : « arrivee ». Le jumeau : la page ouverte
   * avec Bo déjà assis ne joue rien. */
  async "avant-salle-ain"() {
    // Le niveau d'effets nommé : le stockage passe d'une étape à l'autre, et
    // une étape d'avant qui laissait « sobre » réduisait Aïn à sa pose clé
    // (porte complète du 24 novembre 2026).
    const page = await nouvelle(PC, {
      salle: { bo: true },
      stockage: { "nel3ab:effets": JSON.stringify({ niveau: "conseille", sons: false }) },
    });
    await page.goto(banc.url, { waitUntil: "domcontentloaded" });
    await page.waitForSelector("#enter", { timeout: 15000 });
    const ain = () =>
      page.evaluate(() => {
        const toile = document.querySelector('header [data-hote="logo"] > .rt-mascotte');
        return toile
          ? {
              scene: toile.dataset.scene ?? null,
              version: toile.dataset.version ?? null,
              refus: toile.dataset.refus ?? "",
            }
          : null;
      });
    if (!(await jusqua(async () => (await ain()) !== null, 4000)))
      throw new Defaut("Aïn n'est pas peint dans le logo de l'avant-salle");
    // Le jumeau : rien ne joue au premier état, Bo déjà assis.
    for (let i = 0; i < 8; i++) {
      const vu = await ain();
      if (vu.scene) throw new Defaut(`une scène au premier état : ${JSON.stringify(vu)}`);
      await sleep(100);
    }
    banc.regler({ bo: false });
    let depart = null;
    if (!(await jusqua(async () => (depart = await ain())?.scene === "depart", 3000)))
      throw new Defaut(`Bo part de la place 2 sans scène « depart » : ${JSON.stringify(await ain())}`);
    const porte = await page.$eval("#enter", (b) => b.textContent.trim());
    if (porte !== "Prendre la place 1")
      throw new Precondition(`le plein dit « ${porte} » : la place 1 reste la première libre`);
    const deux = await page.$eval('#lobbySeats [data-port="2"]', (p) => p.dataset.state);
    if (deux !== "free") throw new Defaut(`la place 2 est « ${deux} » pendant la scène`);
    // Le repli se lit dans `data-refus` : une version demandée puis refusée
    // (une ancre absente, un contrôle ou les mots du jeu sur le chemin).
    // « courte » sans refus est le choix d'un navigateur qui l'a déjà vue.
    if (depart.version === "cle" || depart.version === "pose" || depart.version === null || depart.refus)
      throw new Defaut(`« depart » replié en ${depart.version} : ${depart.refus || "sans raison dite"}`);
    console.log(JSON.stringify({ depart }));
    await capture(page, "avant-salle-depart");
    await sleep(2500);
    banc.regler({ bo: true });
    let arrivee = null;
    if (!(await jusqua(async () => (arrivee = await ain())?.scene === "arrivee", 3000)))
      throw new Defaut(`Bo revient à la place 2 sans scène « arrivee » : ${JSON.stringify(await ain())}`);
    console.log(JSON.stringify({ arrivee }));
    if (arrivee.version === "cle" || arrivee.version === "pose" || arrivee.refus)
      throw new Defaut(`« arrivee » replié en ${arrivee.version} : ${arrivee.refus || "sans raison dite"}`);
    await page.close();
  },
};

/** La sorte de chaque étape (`porte.mjs`, ADR D82). « bureau » : la porte la
 * lance, y compris quand elle mesure aussi un téléphone à côté du bureau.
 * « tenu » : son sujet est le téléphone ou la tablette ; « ain » : une scène
 * d'Aïn ; les deux hors de la porte. « partout » : tenue en main, mais ce
 * qu'elle garde vaut pour tous les joueurs, dans la porte. */
const SORTES = {
  "entree-adresse": "bureau",
  rechargement: "bureau",
  "spectateur-prendre": "bureau",
  "place-suit-adresse": "bureau",
  "sans-invitation": "bureau",
  "noms-entiers-ailleurs": "bureau",
  "places-clavier": "bureau",
  "demande-place": "bureau",
  "annonce-arrivee": "bureau",
  "annonce-lettres": "bureau",
  "carte-cible": "bureau",
  "carte-revient": "bureau",
  "refus-dit": "bureau",
  "don-dit": "bureau",
  "arrivee-a-confirmer": "bureau",
  "annonce-fronton": "bureau",
  // Le contrat des ancres START des scènes d'Aïn.
  "ancres-start": "ain",
  // Tenu en main à 667×375.
  "ancres-start-cachees": "tenu",
  "mesures-figee": "bureau",
  "colonne-ordre": "bureau",
  "signaler-annulable": "bureau",
  quitter: "bureau",
  "fermer-salle": "bureau",
  rayonnage: "bureau",
  // Le téléphone n'y est qu'un jumeau.
  "fiche-a-cote": "bureau",
  "fiche-grand-ecran": "bureau",
  "garde-focus": "bureau",
  "lancer-seul": "bureau",
  "fiche-ma-sauvegarde": "bureau",
  "bibliotheque-clavier": "bureau",
  "menu-chef": "bureau",
  "menu-salle": "bureau",
  "preparation-gamecube": "bureau",
  "preparation-wii": "bureau",
  "preparation-x360": "bureau",
  // La bande d'un téléphone.
  "preparation-telephone": "tenu",
  "lanceur-ma-sauvegarde": "bureau",
  "relance-nouvelle-partie": "bureau",
  "fiche-numerotee": "bureau",
  "fiche-nom-32": "bureau",
  "relance-numerotee": "bureau",
  "preparation-numerotee": "bureau",
  "chargement-revenu": "bureau",
  "arrivee-sans-chargement": "bureau",
  // Au doigt, 44 px.
  "cibles-tactiles": "tenu",
  "avant-salle-places": "bureau",
  "salle-pleine-avant-salle": "bureau",
  "place-precise": "bureau",
  // Les scènes « depart » et « arrivee » d'Aïn.
  "avant-salle-ain": "ain",
};

const choisies = etapesChoisies(Object.keys(ETAPES), SORTES, args);
const resultats = [];
try {
  for (const nom of choisies) {
    const etape = ETAPES[nom];
    if (!etape) throw new Error(`étape inconnue: ${nom}`);
    const debut = Date.now();
    let verdict = { etape: nom, resultat: "ok" };
    try {
      await etape();
    } catch (erreur) {
      for (const p of await browser.pages()) if (p.url() !== "about:blank") await capture(p, `${nom}-echec`).catch(() => {});
      const genre = erreur instanceof Defaut ? "défaut" : erreur instanceof Precondition ? "précondition" : "erreur";
      verdict = { etape: nom, resultat: genre, raison: erreur.message };
    }
    verdict.duree_s = Math.round((Date.now() - debut) / 100) / 10;
    resultats.push(verdict);
    console.log(JSON.stringify(verdict));
    for (const p of await browser.pages()) if (p.url() !== "about:blank") await p.close();
    if (verdict.resultat !== "ok" && !TOUT) break;
  }
} finally {
  await browser.close();
  await banc.fermer();
}

if (ROUGE) {
  const manque = ROUGE.filter((nom) => resultats.find((r) => r.etape === nom)?.resultat !== "défaut");
  console.log(JSON.stringify({ controle_negatif: manque.length === 0 ? "rouge comme attendu" : "PAS rouge", manque }));
  process.exit(manque.length === 0 ? 0 : 1);
}
process.exit(resultats.every((r) => r.resultat === "ok") && resultats.length === choisies.length ? 0 : 1);
