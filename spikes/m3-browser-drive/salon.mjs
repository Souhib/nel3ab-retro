// La preuve du salon dans un vrai Chrome (`just salon-navigateur`).
//
// jsdom ne pose rien: les essais Python de l'accueil (`test_accueil.py`)
// exécutent sa vraie page, mais ne voient ni une cible trop petite, ni un
// bouton caché sous un autre, ni une page qui déborde au téléphone, ni Aïn
// peint dans son logo. Ce pilote les mesure sur les pages que les modules du
// salon assemblent, servies par un banc aux API simulées (`salon-banc.mjs`):
// aucun salon ne démarre, aucune salle ne s'ouvre (K40).
//
//   node salon.mjs [--port 5462] [--etape nom] [--pages pages.json]
//   (sans --port, un port libre : `port.mjs`)
//                  [--rouge-attendu etape,etape]
//                  [--porte | --hors-porte | --lister] (`porte.mjs`, ADR D82)
//
// `--rouge-attendu` est le contrôle négatif: chaque étape nommée doit échouer
// sur son DÉFAUT, et non sur une précondition; les autres sont sautées.
import { existsSync } from "node:fs";
import puppeteer from "puppeteer";
import { demarrerSalon } from "./salon-banc.mjs";
import { portDemande } from "./port.mjs";
import { etapesChoisies } from "./porte.mjs";

const args = process.argv.slice(2);
const option = (nom, defaut = null) => {
  const i = args.indexOf(`--${nom}`);
  return i >= 0 ? args[i + 1] : defaut;
};
const PORT = portDemande(args);
const SEULE = option("etape");
const ROUGE = option("rouge-attendu")?.split(",").filter(Boolean) ?? null;

class Defaut extends Error {}
class Precondition extends Error {}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const defaut = (ok, message) => { if (!ok) throw new Defaut(message); };
const exiger = (ok, message) => { if (!ok) throw new Precondition(message); };

const PC = { width: 1440, height: 900 };
const TELEPHONE = { width: 390, height: 844, isMobile: true, hasTouch: true, deviceScaleFactor: 2 };
const ETROIT = { width: 320, height: 640, isMobile: true, hasTouch: true, deviceScaleFactor: 2 };

const banc = await demarrerSalon({ port: PORT, pages: option("pages") });
const browser = await puppeteer.launch({ headless: true, args: ["--no-sandbox"] });

// ── Les salles du banc ───────────────────────────────────────────────────
const siege = (port, nom) => ({ port, nom, tenu: nom !== null });
const salle = (numero, champs = {}) => ({
  numero, ouverte: false, redemarre: false, chemin: `/r/${numero}/`, jeu: null, cle: null,
  console: null, switch: false, gens: [], chef: null, sieges: [], regardent: [],
  ouverte_depuis: null, repond: null, fermee_pour: null, places: null, ...champs,
});
const ouverte = (numero, noms, champs = {}) => salle(numero, {
  ouverte: true, repond: true, ouverte_depuis: 3960,
  sieges: noms.map((nom, i) => siege(i + 1, nom)),
  places: noms.filter((n) => n === null).length,
  gens: noms.filter(Boolean), ...champs,
});
const VIDE = [salle(1), salle(2), salle(3)];
const RANGEE = [
  ouverte(1, ["Nour", "Bilel", "Jo", "Inès"], { jeu: "Mario Kart: Double Dash!!", console: "GameCube", chef: "Nour", regardent: ["Mémé"] }),
  ouverte(2, ["Sami", "Lou", null, null], { jeu: "Wii Sports", console: "Wii", chef: "Sami" }),
  salle(3),
];

/** Une page neuve sur le banc remis à zéro puis réglé. Toute requête hors du
 * banc est coupée: une page du salon ne dépend d'aucun service tiers. */
async function nouvelle(vue, { reglage = {}, schema = "dark", avant = null, chemin = "/" } = {}) {
  banc.reinitialiser();
  banc.regler(reglage);
  const page = await browser.newPage();
  await page.setViewport(vue);
  await page.emulateMediaFeatures([{ name: "prefers-color-scheme", value: schema }]);
  if (avant) await page.evaluateOnNewDocument(avant);
  await page.setRequestInterception(true);
  const hors = [];
  page.on("request", (req) => {
    const u = new URL(req.url());
    if (u.protocol === "data:" || u.protocol === "blob:" || u.origin === banc.base) return req.continue();
    hors.push(req.url());
    return req.abort();
  });
  page.hors = hors;
  await page.goto(new URL(chemin, banc.url).href, { waitUntil: "domcontentloaded" });
  return page;
}

/** Attend que la rangée ou la mire soit dessinée. */
const dessinee = (page) =>
  page.waitForFunction(() => document.querySelector("#salles > *") !== null, { timeout: 8000 })
    .catch(() => { throw new Precondition("la rangée n'est jamais dessinée"); });

/** Les éléments visibles dont le fond est celui du bouton plein. Le jeton est
 * lu par une sonde: la régie le définit par des `var()` en chaîne. */
const pleinsVisibles = (page) => page.evaluate(() => {
  const sonde = document.createElement("i");
  sonde.style.background = "var(--bouton-plein-fond)";
  document.body.append(sonde);
  const plein = getComputedStyle(sonde).backgroundColor;
  sonde.remove();
  return [...document.querySelectorAll("main *")].filter((el) => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && getComputedStyle(el).backgroundColor === plein
      && getComputedStyle(el).visibility !== "hidden";
  }).map((el) => el.id ? `#${el.id}` : el.getAttribute("href") ?? el.className);
});

/** Ce qui reçoit le point au centre d'un élément est-il cet élément ? Chaque
 * élément est amené à l'écran d'abord: `elementFromPoint` ne voit rien hors
 * de la fenêtre. */
const atteint = (page, selecteur) => page.$$eval(selecteur, (els) => els.filter((el) => {
  el.scrollIntoView({ block: "center", inline: "center" });
  const r = el.getBoundingClientRect();
  if (r.width === 0) return false;
  const vu = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return !(vu && (vu === el || el.contains(vu)));
}).map((el) => el.outerHTML.slice(0, 120)));

// ── Les étapes ───────────────────────────────────────────────────────────
const ETAPES = {
  async entete() {
    const page = await nouvelle(TELEPHONE, {
      reglage: { salles: RANGEE, moi: { login: "nour@exemple", name: "Nour", display: "Nour" }, droits: { peut_importer: true } },
    });
    await page.waitForFunction(() => !document.getElementById("lien-depot").hidden, { timeout: 5000 })
      .catch(() => { throw new Defaut("« Déposer un jeu » reste caché à qui peut déposer"); });
    const liens = await page.$$eval(".pages a", (as) => as.filter((a) => a.getBoundingClientRect().width > 0)
      .map((a) => ({ mot: a.textContent.trim(), haut: a.getBoundingClientRect().height, courant: a.getAttribute("aria-current") })));
    defaut(liens.map((l) => l.mot).join("|") === "Les salles|Ton carnet|Déposer un jeu", `liens de l'en-tête: ${JSON.stringify(liens)}`);
    defaut(liens.every((l) => l.haut >= 44), `un lien de l'en-tête fait moins de 44 px: ${JSON.stringify(liens)}`);
    defaut(liens[0].courant === "page", "« Les salles » ne porte pas aria-current");
    const caches = await atteint(page, ".pages a");
    defaut(caches.length === 0, `un lien de l'en-tête ne reçoit pas le point: ${caches}`);
    const moi = await page.$eval("#moi", (e) => e.textContent);
    defaut(moi === "Nour" && !moi.includes("@"), `« Tu es » dit ${moi}`);
    await page.close();
    // Le jumeau: sans identité ni droit, ni carnet, ni dépôt, ni « Changer ton nom ».
    const anonyme = await nouvelle(TELEPHONE, { reglage: { salles: RANGEE } });
    await dessinee(anonyme);
    await sleep(300);
    const vus = await anonyme.$$eval(".entete a", (as) => as.filter((a) => a.getBoundingClientRect().width > 0).map((a) => a.textContent.trim()));
    defaut(JSON.stringify(vus.filter((m) => m)) === JSON.stringify(["Les salles"]), `sans identité, l'en-tête montre ${vus}`);
    await anonyme.close();
    // Le même en-tête au dépôt et au carnet: recopié, il avait dérivé (le
    // dépôt n'avait ni « Tu es » ni de quoi montrer « Ton carnet »).
    for (const [chemin, courant] of [["/importer", "Déposer un jeu"], ["/profil", "Ton carnet"]]) {
      const autre = await nouvelle(TELEPHONE, {
        chemin,
        reglage: { salles: RANGEE, moi: { login: "nour@exemple", name: "Nour", display: "Nour" }, droits: { peut_importer: true } },
      });
      await autre.waitForFunction(() => document.getElementById("moi")?.textContent === "Nour", { timeout: 5000 })
        .catch(() => { throw new Defaut(`${chemin} ne dit pas « Tu es Nour »`); });
      await autre.waitForFunction(() => !document.getElementById("lien-carnet").hidden && !document.getElementById("lien-depot").hidden, { timeout: 5000 })
        .catch(() => { throw new Defaut(`${chemin} ne montre pas les trois pages à Nour`); });
      const ici = await autre.$$eval(".pages a", (as) => as.filter((a) => a.getBoundingClientRect().height >= 44)
        .map((a) => ({ mot: a.textContent.trim(), courant: a.getAttribute("aria-current") })));
      defaut(ici.length === 3 && ici.filter((l) => l.courant === "page").map((l) => l.mot).join() === courant,
        `${chemin}: liens de l'en-tête ${JSON.stringify(ici)}`);
      const perdus = await atteint(autre, ".pages a, #changer-ton-nom");
      defaut(perdus.length === 0, `${chemin}: un lien de l'en-tête ne reçoit pas le point: ${perdus}`);
      await autre.close();
    }
    // Le jumeau: sans droit, le dépôt garde SON lien (la page dit elle-même
    // qu'on ne peut pas déposer), et le carnet reste caché sans identité.
    const sansDroit = await nouvelle(TELEPHONE, { chemin: "/importer", reglage: { salles: RANGEE } });
    await sansDroit.waitForFunction(() => document.querySelector(".entete") !== null, { timeout: 5000 });
    await sleep(500);
    const restent = await sansDroit.$$eval(".pages a", (as) => as.filter((a) => a.getBoundingClientRect().width > 0).map((a) => a.textContent.trim()));
    defaut(restent.join("|") === "Les salles|Déposer un jeu", `sans droit, le dépôt montre ${restent}`);
    await sansDroit.close();
  },

  async "ain-logo"() {
    const page = await nouvelle(PC, { reglage: { salles: VIDE } });
    await dessinee(page);
    const maison = await page.evaluate(() => {
      const hote = document.querySelector('[data-hote="logo"]');
      const toile = hote?.querySelector("canvas.rt-mascotte");
      const logo = hote?.querySelector("svg.rt-logo");
      return {
        toile: toile ? toile.getBoundingClientRect().width : 0,
        logo: logo ? getComputedStyle(logo).display : "absent",
        a: typeof window.nel3abAin?.scene, s: typeof window.nel3abSalon?.surStart,
      };
    });
    defaut(maison.a === "function" && maison.s === "function", `le paquet du salon n'est pas chargé: ${JSON.stringify(maison)}`);
    defaut(maison.toile >= 114, `Aïn n'est pas peint dans le logo: ${JSON.stringify(maison)}`);
    defaut(maison.logo === "none", `le logo statique reste visible sous Aïn: ${maison.logo}`);
    defaut(page.hors.length === 0, `requêtes hors du banc: ${page.hors}`);
    await page.close();
    // Le logo est un lien vers « / ». Aïn peint, le logo statique (role=img,
    // « nel3ab ») passe en display:none et la toile est aria-hidden: le lien
    // ne tirait plus son nom de rien, et un lecteur d'écran disait « lien »
    // tout court (relecture du 24 novembre 2026). Le nom est lu dans l'arbre
    // d'accessibilité de Chrome, sur les trois pages qui portent l'en-tête.
    for (const chemin of ["/", "/profil", "/importer"]) {
      const ici = await nouvelle(PC, { chemin, reglage: { salles: VIDE } });
      await ici.waitForFunction(() => document.querySelector("a.marque.rt-mascotte-hote canvas.rt-mascotte") !== null, { timeout: 8000 })
        .catch(() => { throw new Precondition(`${chemin}: Aïn n'est jamais peint dans le logo`); });
      const cache = await ici.$eval("a.marque svg.rt-logo", (svg) => getComputedStyle(svg).display);
      exiger(cache === "none", `${chemin}: le logo statique reste visible, son nom ne dit rien du défaut: ${cache}`);
      const lien = await ici.$("a.marque");
      const ax = await ici.accessibility.snapshot({ root: lien, interestingOnly: false });
      exiger(ax?.role === "link", `${chemin}: le logo n'est pas un lien: ${ax?.role}`);
      defaut(ax.name === "nel3ab, les salles", `${chemin}: le lien du logo s'appelle « ${ax.name} », Aïn peint`);
      await ici.close();
    }
  },

  async "mire-vide"() {
    const page = await nouvelle(PC, { reglage: { salles: VIDE } });
    await dessinee(page);
    const mire = await page.evaluate(() => {
      const vide = document.querySelector(".vide");
      return vide && {
        fond: getComputedStyle(vide).backgroundImage,
        titre: document.querySelector(".vide-titre").innerText,
        haut: vide.getBoundingClientRect().height,
      };
    });
    defaut(mire !== null, "pas de mire à zéro salle");
    defaut(mire.fond.includes("linear-gradient"), `la mire n'a pas ses barres: ${mire.fond}`);
    defaut(mire.titre === "HORS ANTENNE", `titre de la mire: ${mire.titre}`);
    const pleins = await pleinsVisibles(page);
    defaut(JSON.stringify(pleins) === '["#ouvrir"]', `à zéro salle, les pleins sont ${pleins}`);
    defaut((await atteint(page, "#ouvrir")).length === 0, "« Ouvrir une salle » ne reçoit pas le point");
    const start = await page.$eval("#start", (e) => e.getBoundingClientRect().height > 0 && e.innerText);
    defaut(start === "APPUIE SUR START", `Appuie sur Start: ${start}`);
    await page.close();
  },

  async "un-seul-plein"() {
    for (const schema of ["dark", "light"]) {
      const page = await nouvelle(PC, { reglage: { salles: RANGEE }, schema });
      await dessinee(page);
      const pleins = await pleinsVisibles(page);
      defaut(JSON.stringify(pleins) === '["/r/2/?entrer=jouer&place=3"]', `pleins (${schema}): ${pleins}`);
      const accroche = await page.$eval("#accroche", (e) => e.textContent);
      defaut(accroche === "Joue en salle 2 : deux places t'attendent.", `accroche: ${accroche}`);
      await page.close();
    }
  },

  async places() {
    const page = await nouvelle(TELEPHONE, { reglage: { salles: RANGEE } });
    await dessinee(page);
    const liens = await page.$$eval("a.start", (as) => as.map((a) => a.getAttribute("href")));
    defaut(JSON.stringify(liens) === JSON.stringify(["/r/2/?entrer=jouer&place=3", "/r/2/?entrer=jouer&place=4"]), `places libres: ${liens}`);
    const caches = await atteint(page, ".start, .regarder, [data-ouvrir]");
    defaut(caches.length === 0, `une place ou un bouton ne reçoit pas le point: ${caches}`);
    await page.close();
  },

  async "cibles-44"() {
    for (const vue of [TELEPHONE, PC]) {
      const page = await nouvelle(vue, { reglage: { salles: RANGEE, moi: { login: "x", name: "Nour", display: "Nour" }, droits: { peut_importer: true } } });
      await dessinee(page);
      await sleep(300);
      const petits = await page.$$eval("main a, main button, .rt-reglage label", (els) => els.filter((el) => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && r.height < 44;
      }).map((el) => `${el.textContent.trim().slice(0, 30)} ${el.getBoundingClientRect().height.toFixed(0)} px`));
      defaut(petits.length === 0, `cibles de moins de 44 px à ${vue.width} px: ${petits}`);
      await page.close();
    }
  },

  async "sans-defilement-320"() {
    for (const salles of [RANGEE, VIDE]) {
      const page = await nouvelle(ETROIT, { reglage: { salles } });
      await dessinee(page);
      await sleep(300);
      const large = await page.evaluate(() => document.scrollingElement.scrollWidth);
      defaut(large <= 320, `la page déborde à 320 px: ${large} px (${salles === VIDE ? "mire" : "rangée"})`);
      await page.close();
    }
  },

  async "reveil-coupe"() {
    const page = await nouvelle(PC, {
      reglage: {
        salles: VIDE,
        post: { statut: 201, corps: { ...salle(1), ouverte: true }, delai: 800 },
        apres: [ouverte(1, [null, null, null, null]), salle(2), salle(3)],
      },
    });
    await dessinee(page);
    const debut = Date.now();
    await page.click("#ouvrir");
    const scene = await page.evaluate(() => document.querySelector('[data-hote="logo"] .rt-mascotte')?.dataset.scene ?? null);
    await page.waitForFunction(() => document.querySelector('article.salle[data-salle="1"]') !== null, { timeout: 4000 })
      .catch(() => { throw new Defaut("la salle ouverte n'arrive pas dans la rangée"); });
    const delai = Date.now() - debut;
    defaut(delai < 1800, `la rangée arrive ${delai} ms après le clic, pour un POST de 800 ms`);
    defaut(JSON.stringify(banc.envois) === "[null]", `POST envoyés: ${JSON.stringify(banc.envois)}`);
    const etat = await page.evaluate(() => ({
      adresse: location.pathname, accroche: document.getElementById("accroche").textContent,
      plein: document.querySelector("a.start[data-plein]")?.getAttribute("href") ?? null,
    }));
    defaut(etat.adresse === "/", `la page est partie vers ${etat.adresse}`);
    defaut(etat.accroche === "La salle 1 est ouverte : prends la place 1.", `accroche: ${etat.accroche}`);
    defaut(etat.plein === "/r/1/?entrer=jouer&place=1", `plein: ${etat.plein}`);
    exiger(scene !== undefined, "lecture de la scène");
    await page.close();
  },

  /** Le pseudo en entier sur chaque place de l'accueil (ADR D58) : les
   * pires que le salon accepte (24 signes, des « W » et des « M »), à six
   * tailles. Chaque ligne du nom (un `Range` sur son texte) tient dans sa
   * place et dans toute boîte qui coupe, le nom compris (des points de
   * suspension coupent le texte dans sa propre boîte), et reçoit le point. */
  async "noms-entiers"() {
    const NOMS = ["WWWWWWWWWWWWWWWWWWWWWWWW", "Lou", "MMMMMMMMMMMMMMMMMMMMMMMM", "Maximilien_Duchateau"];
    const fautes = [];
    let vus = 0;
    for (const vue of [{ width: 1920, height: 1080 }, PC, { width: 1024, height: 768 }, { ...TELEPHONE, width: 768, height: 1024 }, TELEPHONE, ETROIT]) {
      const page = await nouvelle(vue, { reglage: { salles: [ouverte(1, NOMS, { jeu: "Mario Party 4", console: "GameCube", chef: "Lou" }), salle(2), salle(3)] } });
      await page.waitForFunction((n) => document.querySelectorAll(".start .etiquette").length >= n, { timeout: 8000 }, NOMS.length)
        .catch(() => { throw new Precondition(`${vue.width}×${vue.height}: les places ne sont pas dessinées`); });
      await sleep(300);
      const lu = await page.evaluate((noms) => {
        const fautes = [];
        let vus = 0;
        for (const e of document.querySelectorAll(".start .etiquette")) {
          const nom = noms.find((n) => n === e.textContent);
          if (!nom) { fautes.push(`on lit « ${e.textContent} », qui n'est aucun pseudo de la salle`); continue; }
          vus += 1;
          e.scrollIntoView({ block: "nearest", inline: "nearest" });
          const plage = document.createRange();
          plage.selectNodeContents(e);
          const lignes = [...plage.getClientRects()].filter((r) => r.width > 0.5 && r.height > 0.5);
          const place = e.closest(".start");
          const boites = [place];
          for (let a = e; a; a = a.parentElement) {
            const cs = getComputedStyle(a);
            if (cs.overflowX !== "visible" || cs.overflowY !== "visible") boites.push(a);
          }
          for (const b of boites) {
            const br = b.getBoundingClientRect();
            const dehors = lignes.find((r) => r.left < br.left - 0.5 || r.right > br.right + 0.5 || r.top < br.top - 0.5 || r.bottom > br.bottom + 0.5);
            if (dehors) {
              fautes.push(`« ${nom} » coupé par ${b === place ? "sa place" : b === e ? "sa propre boîte" : String(b.className).split(" ")[0]} (ligne ${Math.round(dehors.left)}→${Math.round(dehors.right)}, boîte ${Math.round(br.left)}→${Math.round(br.right)})`);
              break;
            }
          }
          for (const r of lignes) {
            const x = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
            if (!x || !(e.contains(x) || x.contains(e))) { fautes.push(`une ligne de « ${nom} » est sous ${x ? x.tagName.toLowerCase() : "rien"}`); break; }
          }
        }
        return { fautes, vus };
      }, NOMS);
      vus += lu.vus;
      for (const f of lu.fautes) fautes.push(`${vue.width}×${vue.height}: ${f}`);
      await page.close();
    }
    defaut(fautes.length === 0, fautes.join(" ; "));
    if (vus < 6 * NOMS.length) throw new Precondition(`seulement ${vus} noms vus`);
  },

  /** La couronne de qui choisit le jeu se pose sur sa place, au-dessus de
   * sa prise GameCube (30 novembre 2026, le propriétaire : « qu'on voie qui
   * est chef de la room directement là où y'a les icônes des plugs
   * gamecube »). Son dessin affiché, mesuré à l'encre, ne mord ni le
   * boîtier ni le nom, et reste dans la borne, aux niveaux « tout » et
   * « sobre », dans les deux thèmes, du téléphone étroit au grand écran.
   * Le nom de la place le dit. Les jumeaux : les autres places n'en ont pas,
   * et une salle dont le chef regarde sans manette n'en a aucune. */
  async "accueil-couronne"() {
    const salles = [
      ouverte(1, ["Souhib", "Clerfayt", null, "Unpseudotreslong"], { jeu: "Super Mario Strikers", console: "GameCube", chef: "Clerfayt", chef_place: 2 }),
      ouverte(2, ["Bo", null, null, null], { jeu: "Wii Sports", console: "Wii", chef: "Nour", chef_place: null, regardent: ["Nour"] }),
      salle(3),
    ];
    let lues = 0;
    // Le niveau vit dans le stockage que toutes les pages du banc partagent :
    // laissé à « sobre », il faisait taire Aïn dans « attention », plus loin
    // (30 novembre 2026). L'étape le rend comme elle l'a trouvé.
    try {
      for (const vue of [PC, { width: 2544, height: 1394 }, TELEPHONE, ETROIT])
        for (const schema of ["light", "dark"])
          for (const n of ["tout", "sobre"]) {
            const ici = `${vue.width}×${vue.height} ${schema} ${n}`;
            const page = await nouvelle(vue, { reglage: { salles }, schema, avant: niveau(n) });
            await dessinee(page);
            await sleep(300);
            const lu = await page.evaluate(() => {
              const boite = (el) => {
                if (!el) return null;
                const r = el.getBoundingClientRect();
                return { x: r.left, y: r.top, w: r.width, h: r.height };
              };
              const coupe = (a, b) => a && b && a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
              return [...document.querySelectorAll("article.salle")].map((art) => ({
                salle: art.dataset.salle,
                borne: boite(art),
                places: [...art.querySelectorAll(".starts .start")].map((start) => {
                  const couronne = start.querySelector(".couronne");
                  const dessin = couronne ? [...couronne.querySelectorAll("svg")].find((x) => getComputedStyle(x).display !== "none") : null;
                  const encre = boite(dessin?.querySelector("path") ?? null);
                  const rond = boite(start.querySelector(".rt-bouton-start"));
                  const nom = boite(start.querySelector(".start-nom"));
                  return {
                    couronnes: start.querySelectorAll(".couronne").length,
                    encre,
                    surRond: Boolean(encre && coupe(encre, rond)),
                    surNom: Boolean(encre && coupe(encre, nom)),
                    rondHaut: rond?.y ?? null,
                    dit: start.getAttribute("aria-label") ?? "",
                  };
                }),
              }));
            });
            await page.close();
            const [une, deux] = lu;
            exiger(une?.places.length === 4 && deux?.places.length === 4, `${ici}: les bornes 1 et 2 n'ont pas leurs quatre places`);
            lues += 1;
            const chef = une.places[1];
            defaut(chef.couronnes === 1, `${ici}: ${chef.couronnes} couronne(s) sur la place de Clerfayt`);
            defaut(chef.encre !== null && chef.encre.w >= 20 && chef.encre.h >= 12,
              `${ici}: la couronne mesure ${chef.encre ? `${Math.round(chef.encre.w)} × ${Math.round(chef.encre.h)}` : "rien"}`);
            defaut(!chef.surRond, `${ici}: la couronne mord le boîtier de la prise`);
            defaut(!chef.surNom, `${ici}: la couronne mord le nom`);
            const b = une.borne;
            defaut(chef.encre.y >= b.y && chef.encre.x >= b.x && chef.encre.x + chef.encre.w <= b.x + b.w,
              `${ici}: la couronne sort de la borne`);
            defaut(/qui choisit le jeu/.test(chef.dit), `${ici}: la place du chef ne le dit pas: « ${chef.dit} »`);
            for (const [i, p] of une.places.entries())
              if (i !== 1) {
                defaut(p.couronnes === 0, `${ici}: la place ${i + 1} a une couronne`);
                defaut(!/qui choisit le jeu/.test(p.dit), `${ici}: la place ${i + 1} se dit du chef`);
              }
            defaut(new Set(une.places.map((p) => Math.round(p.rondHaut))).size === 1, `${ici}: les prises ne sont plus alignées`);
            defaut(deux.places.every((p) => p.couronnes === 0), `${ici}: une couronne dans une salle dont le chef regarde`);
          }
    } finally {
      const rendre = await nouvelle(PC, { avant: 'localStorage.removeItem("nel3ab:effets")' });
      await rendre.close();
    }
    console.log(JSON.stringify({ note: `accueil-couronne: ${lues} cas lus` }));
  },

  /** Les prises GameCube de l'accueil gardent leur numéro sous le boîtier
   * (29 novembre 2026, le propriétaire : « le 1P / 2P / 3P / 4P overlapent
   * sur le port de la gamecube »). À la taille du texte de la page, 18 px,
   * « 1P » montait sur le boîtier d'une prise de 44 px. Lu sur le texte de
   * chaque prise (une plage) contre le bas de son boîtier (`::before`), au
   * bureau, sur l'écran du propriétaire et au téléphone, dans les deux
   * thèmes. Le jumeau : « Regarder » se montre sur une salle où quelqu'un
   * joue, et pas sur une salle vide (voir `places-apres-ouverture`). */
  async "accueil-prises"() {
    const salles = [ouverte(1, [null, null, null, null]), ouverte(2, [null, "Bo", null, null]), salle(3)];
    let lues = 0;
    for (const vue of [PC, { width: 2544, height: 1394 }, TELEPHONE]) {
      for (const schema of ["light", "dark"]) {
        const page = await nouvelle(vue, { reglage: { salles }, schema });
        await dessinee(page);
        await sleep(300);
        const prises = await page.evaluate(() =>
          [...document.querySelectorAll("article.salle .starts .rt-bouton-start")].map((rond) => {
            const boitier = rond.getBoundingClientRect().top
              + Number.parseFloat(getComputedStyle(rond, "::before").top)
              + Number.parseFloat(getComputedStyle(rond, "::before").height);
            const plage = document.createRange();
            plage.selectNodeContents(rond);
            const texte = [...plage.getClientRects()].find((r) => r.height > 0);
            return { mot: rond.textContent, boitier, haut: texte ? texte.top : null };
          }));
        const regarder = await page.$$eval("article.salle", (arts) =>
          arts.map((a) => [a.dataset.salle, !(a.querySelector(".regarder")?.hidden ?? true)]));
        await page.close();
        const ici = `${vue.width}×${vue.height} ${schema}`;
        exiger(prises.length === 8, `${ici}: ${prises.length} prises au lieu de 8`);
        for (const p of prises) {
          lues += 1;
          exiger(p.haut !== null, `${ici}: « ${p.mot} » ne se dessine pas`);
          defaut(p.haut >= p.boitier - 0.5,
            `${ici}: « ${p.mot} » commence à ${p.haut.toFixed(1)} px, sur le boîtier qui finit à ${p.boitier.toFixed(1)}`);
        }
        defaut(JSON.stringify(regarder) === JSON.stringify([["1", false], ["2", true]]),
          `${ici}: « Regarder » montré ${JSON.stringify(regarder)} (vide : non ; avec Bo : oui)`);
      }
    }
    console.log(JSON.stringify({ note: `accueil-prises: ${lues} prises lues` }));
  },

  /** Juste après une ouverture, la salle ne dit pas encore ses places : la
   * borne n'offrait que « Regarder », et le propriétaire est entré
   * spectateur d'une salle vide (29 novembre 2026, journal des sessions :
   * arrivé 3 s après l'ouverture, sans place). Pendant ce temps, aucun
   * « Regarder » ; la liste se relit chaque seconde jusqu'aux places (au
   * rythme de cinq secondes, rien d'autre n'était à prendre) ; et dès
   * qu'elles sont connues, « Prendre la place 1 » est le bouton plein. */
  async "places-apres-ouverture"() {
    const inconnue = salle(1, { ouverte: true, repond: true, ouverte_depuis: 2, places: null, sieges: null });
    const page = await nouvelle(PC, {
      reglage: {
        salles: VIDE,
        post: { statut: 201, corps: { ...salle(1), ouverte: true }, delai: 200 },
        apres: [inconnue, salle(2), salle(3)],
      },
    });
    await dessinee(page);
    const releves = [];
    page.on("request", (req) => {
      if (new URL(req.url()).pathname === "/api/salles" && req.method() === "GET") releves.push(Date.now());
    });
    await page.click("#ouvrir");
    await page.waitForFunction(() => document.querySelector('article.salle[data-salle="1"]') !== null, { timeout: 4000 })
      .catch(() => { throw new Precondition("la salle ouverte n'arrive pas dans la rangée"); });
    const debut = Date.now();
    const vu = await page.evaluate(() => {
      const art = document.querySelector('article.salle[data-salle="1"]');
      return {
        regarder: !(art.querySelector(".regarder")?.hidden ?? true),
        liens: [...art.querySelectorAll("a")].filter((a) => !a.hidden && a.getBoundingClientRect().width > 0).length,
      };
    });
    defaut(!vu.regarder, "juste après l'ouverture, places inconnues, la borne offre « Regarder »");
    await sleep(3200);
    const vite = releves.filter((t) => t >= debut).length;
    defaut(vite >= 2, `la liste s'est relue ${vite} fois dans les 3,2 s après l'ouverture (2 au moins)`);
    // Les places arrivent : le bouton plein suit, à moins d'un tour près.
    banc.regler({ salles: [ouverte(1, [null, null, null, null]), salle(2), salle(3)] });
    const arrivees = Date.now();
    await page.waitForFunction(() => document.querySelector("a.start[data-plein]")?.getAttribute("href") === "/r/1/?entrer=jouer&place=1", { timeout: 2500 })
      .catch(() => { throw new Defaut(`« Prendre la place 1 » n'est pas là ${Date.now() - arrivees} ms après les places`); });
    await page.close();
  },

  async "liste-figee"() {
    // Le sondage à 400 ms au lieu de 5 s: le même code, deux tours plus tôt.
    const accelere = () => {
      const vrai = window.setInterval.bind(window);
      window.setInterval = (f, ms, ...r) => vrai(f, ms === 5000 ? 400 : ms, ...r);
    };
    const page = await nouvelle(PC, { reglage: { salles: RANGEE }, avant: accelere });
    await dessinee(page);
    banc.regler({ statut: 502 });
    await page.waitForFunction(() => document.getElementById("accroche").textContent.startsWith("La liste date de"), { timeout: 5000 })
      .catch(() => { throw new Defaut("deux relevés manqués et l'accroche ne le dit pas"); });
    const pleins = await pleinsVisibles(page);
    defaut(JSON.stringify(pleins) === '["#recharger"]', `liste figée, pleins: ${pleins}`);
    banc.regler({ statut: 200 });
    await page.waitForFunction(() => !document.getElementById("accroche").textContent.startsWith("La liste date de"), { timeout: 5000 })
      .catch(() => { throw new Defaut("la liste revenue reste figée"); });
    await page.close();
  },
};

// ── Le carnet ────────────────────────────────────────────────────────────
const partie = (id, debut, champs = {}) => ({
  id, salle: 1, titre: "Mario Kart: Double Dash!!", console: { code: "gc", label: "GameCube" },
  debut, fin: null, secondes: 4360, complete: true, en_cours: false, sauvegarde: "mienne",
  lance_par: null, avec: [{ nom: "Ben", place: 2 }], regardaient: ["Dora"], ...champs,
});
const CARNET = {
  moi: { login: "bilel@exemple", name: "Bilel", display: "Bilel" },
  carnet: {
    profil: { pseudo: "Bilel", depuis: "2026-08-14T18:00:00+00:00", jeux: 4, parties: 23, secondes: 61320, inconnues: 0, sauvegardes: 1, dernier: null },
    sauvegardes: [],
    // Lu par l'ancien carnet (l'étagère), pour que le contrôle rouge l'ouvre.
    jeux: [],
    parties: { parties: [
      partie("b".repeat(16), "2026-11-21T20:00:00+00:00", { titre: "The Legend of Zelda: The Wind Waker, édition très longue" }),
      partie("a".repeat(16), "2026-11-14T20:00:00+00:00", { sauvegarde: "du_lanceur", lance_par: "Sami" }),
    ], suivant: null },
  },
};

ETAPES["changer-nom"] = async () => {
  const page = await nouvelle(PC, { reglage: CARNET, chemin: "/profil" });
  await page.waitForFunction(() => document.querySelector("#parties tr, #parties li") !== null, { timeout: 5000 })
    .catch(() => { throw new Precondition("le carnet ne s'ouvre pas sur le banc"); });
  defaut(await page.$("#changer-nom") !== null, "le carnet n'a pas de « Changer ton nom »");
  await page.click("#changer-nom");
  const ouverte = await page.evaluate(() => ({
    modale: document.getElementById("nom").matches(":modal"),
    focus: document.activeElement?.id,
    valeur: document.getElementById("nom-champ").value,
  }));
  defaut(ouverte.modale, "« Changer ton nom » n'ouvre pas une boîte modale");
  defaut(ouverte.focus === "nom-champ" && ouverte.valeur === "Bilel", `focus ${ouverte.focus}, champ « ${ouverte.valeur} »`);
  await page.evaluate(() => { document.getElementById("nom-champ").value = ""; });
  await page.type("#nom-champ", "Zoé");
  await page.keyboard.press("Enter");
  await page.waitForFunction(() => !document.getElementById("nom").open, { timeout: 3000 })
    .catch(() => { throw new Defaut("la boîte reste ouverte après « Garder ce nom »"); });
  const apres = await page.evaluate(() => ({
    etiquette: document.getElementById("etiquette").textContent, focus: document.activeElement?.id,
  }));
  defaut(JSON.stringify(banc.envois) === JSON.stringify([{ me: { name: "Zoé" } }]), `PUT /api/me: ${JSON.stringify(banc.envois)}`);
  defaut(apres.etiquette === "Zoé", `étiquette après: ${apres.etiquette}`);
  defaut(apres.focus === "changer-nom", `le focus ne revient pas au bouton: ${apres.focus}`);
  // L'en-tête commun dit le nouveau nom, et son lien ouvre la même boîte sur
  // place: aucune navigation, le focus revient au lien.
  await page.waitForFunction(() => document.getElementById("moi").textContent === "Zoé", { timeout: 2000 })
    .catch(() => { throw new Defaut("l'en-tête dit encore l'ancien nom"); });
  const adresse = page.url();
  await page.click("#changer-ton-nom");
  const parLeHaut = await page.evaluate(() => ({ modale: document.getElementById("nom").matches(":modal"), focus: document.activeElement?.id }));
  defaut(parLeHaut.modale && parLeHaut.focus === "nom-champ", `le lien de l'en-tête n'ouvre pas la boîte: ${JSON.stringify(parLeHaut)}`);
  await page.click("#nom-annuler");
  const retour = await page.evaluate(() => document.activeElement?.id);
  defaut(page.url() === adresse && retour === "changer-ton-nom", `après Annuler: ${page.url()}, focus ${retour}`);
  await page.close();
};

ETAPES["carnet-320"] = async () => {
  const page = await nouvelle(ETROIT, { reglage: CARNET, chemin: "/profil" });
  await page.waitForFunction(() => document.querySelector("#parties tr.partie") !== null, { timeout: 5000 })
    .catch(() => { throw new Precondition("le carnet ne s'ouvre pas sur le banc"); });
  await sleep(300);
  const large = await page.evaluate(() => document.scrollingElement.scrollWidth);
  defaut(large <= 320, `le carnet déborde à 320 px: ${large} px`);
  const petits = await page.$$eval("main a, main button", (els) => els.filter((el) => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && r.height < 44;
  }).map((el) => `${el.textContent.trim().slice(0, 30)} ${el.getBoundingClientRect().height.toFixed(0)} px`));
  defaut(petits.length === 0, `cibles de moins de 44 px dans le carnet: ${petits}`);
  await page.close();
};

/** « renommer » (contrats.md §5.5) : le carnet groupe tes sauvegardes par jeu,
 * la plus récente d'abord, et chacune se renomme dans une boîte comme celle de
 * ton nom. Un nom de 32 caractères tient au bureau sans déborder, `<b>x</b>`
 * reste du texte, chaque « Renommer » reçoit le point à son centre et dit
 * laquelle il renomme. Le vrai clic ouvre la boîte sur le nom choisi, Entrée
 * envoie `{id, nom}` et rend le focus au bouton; Échap n'envoie rien; un refus
 * du salon se dit par ses mots, et la boîte reste ouverte. */
const sauvegardeVue = (id, titre, numero, nom, quand, code = "gc", cle = "Melee.iso") => ({
  titre, console: { code, label: code === "gc" ? "GameCube" : "Switch", media: "disc", experimental: false, rang: 0 },
  relie: true, cle, cles: [cle], numero, nom, nom_par_defaut: `Sauvegarde ${numero}`, id,
  sauvegarde: { derniere_ecriture: quand, octets: 8192, versions: numero === 1 ? 2 : 0, copies: 0 },
});
/** Trente-deux caractères, la limite du salon (`noms_sauvegardes.NOM_MAX`). */
const NOM_LONG = "Run complète sans dégâts nº 0032";
const NUMEROTEES = () => [
  sauvegardeVue("3".repeat(16), "Super Smash Bros. Melee", 3, NOM_LONG, "2026-12-07T20:00:00Z"),
  sauvegardeVue("7".repeat(16), "Mario Tennis Aces", 1, null, "2026-12-06T20:00:00Z", "switch", "Tennis.xci"),
  sauvegardeVue("1".repeat(16), "Super Smash Bros. Melee", 1, "<b>x</b>", "2026-12-05T20:00:00Z"),
  sauvegardeVue("2".repeat(16), "Super Smash Bros. Melee", 2, null, null),
];

ETAPES.renommer = async () => {
  exiger([...NOM_LONG].length === 32, `le nom long fait ${[...NOM_LONG].length} caractères`);
  const reglage = { ...CARNET, carnet: { ...CARNET.carnet, sauvegardes: NUMEROTEES() } };
  const page = await nouvelle(PC, { reglage, chemin: "/profil" });
  await page.waitForFunction(() => document.querySelector("#sauvegardes li") !== null
    && document.querySelector("#parties tr, #parties li, #aucune:not([hidden])") !== null, { timeout: 5000 })
    .catch(() => { throw new Precondition("le carnet ne s'ouvre pas sur le banc"); });
  defaut(await page.$("#sauvegardes button.renommer") !== null, "le carnet n'a pas de « Renommer »");
  const vue = await page.evaluate(() => ({
    jeux: [...document.querySelectorAll("#sauvegardes > li")].map((li) => ({
      titre: li.querySelector(".titre-jeu")?.textContent,
      noms: [...li.querySelectorAll(".nom-sauvegarde")].map((n) => n.textContent),
    })),
    balises: document.querySelectorAll(".nom-sauvegarde *").length,
    large: document.scrollingElement.scrollWidth, fenetre: document.documentElement.clientWidth,
    coupes: [...document.querySelectorAll(".nom-sauvegarde")].filter((n) => n.scrollWidth > n.clientWidth + 1).length,
    noms: [...document.querySelectorAll("button.renommer")].map((b) => b.getAttribute("aria-label")),
    petits: [...document.querySelectorAll("button.renommer")].filter((b) => b.getBoundingClientRect().height < 44).length,
  }));
  defaut(JSON.stringify(vue.jeux) === JSON.stringify([
    { titre: "Super Smash Bros. Melee", noms: [NOM_LONG, "<b>x</b>", "Sauvegarde 2"] },
    { titre: "Mario Tennis Aces", noms: ["Sauvegarde 1"] },
  ]), `sauvegardes par jeu: ${JSON.stringify(vue.jeux)}`);
  defaut(vue.balises === 0, "un nom choisi est devenu du HTML");
  defaut(vue.large <= vue.fenetre && vue.coupes === 0, `un nom de 32 caractères déborde: ${vue.large} px pour ${vue.fenetre}, ${vue.coupes} coupé(s)`);
  defaut(new Set(vue.noms).size === 4 && vue.noms.includes(`Renommer « ${NOM_LONG} »`), `noms des boutons: ${JSON.stringify(vue.noms)}`);
  defaut(vue.petits === 0, "un « Renommer » fait moins de 44 px");
  const caches = await atteint(page, "button.renommer");
  defaut(caches.length === 0, `un « Renommer » ne reçoit pas le point: ${caches}`);

  const bouton = (id) => `li.sauvegarde[data-id="${id}"] button.renommer`;
  const focusSur = () => page.evaluate(() => document.activeElement?.closest("li.sauvegarde")?.dataset.id ?? document.activeElement?.id ?? null);
  await page.click(bouton("2".repeat(16)));
  const ouverte = await page.evaluate(() => ({
    modale: document.getElementById("renommer").matches(":modal"),
    focus: document.activeElement?.id, champ: document.getElementById("renommer-champ").value,
    aide: document.getElementById("renommer-aide").textContent,
  }));
  defaut(ouverte.modale && ouverte.focus === "renommer-champ" && ouverte.champ === "", `boîte: ${JSON.stringify(ouverte)}`);
  defaut(ouverte.aide === "Laisse vide pour reprendre « Sauvegarde 2 ».", `aide: ${ouverte.aide}`);
  await page.type("#renommer-champ", "Avec Bo");
  await page.keyboard.press("Enter");
  await page.waitForFunction(() => !document.getElementById("renommer").open, { timeout: 3000 })
    .catch(() => { throw new Defaut("la boîte reste ouverte après Entrée"); });
  defaut(JSON.stringify(banc.envois) === JSON.stringify([{ renommer: { id: "2".repeat(16), nom: "Avec Bo" } }]), `PUT: ${JSON.stringify(banc.envois)}`);
  const apres = await page.$eval(`li.sauvegarde[data-id="${"2".repeat(16)}"] .nom-sauvegarde`, (n) => n.textContent);
  defaut(apres === "Avec Bo", `la ligne dit encore ${apres}`);
  defaut(await focusSur() === "2".repeat(16), `le focus ne revient pas au bouton: ${await focusSur()}`);

  // Échap: rien ne part, le focus revient.
  await page.click(bouton("3".repeat(16)));
  defaut(await page.$eval("#renommer-champ", (c) => c.value) === NOM_LONG, "la boîte ne s'ouvre pas sur le nom choisi");
  await page.keyboard.press("Escape");
  await page.waitForFunction(() => !document.getElementById("renommer").open, { timeout: 3000 })
    .catch(() => { throw new Defaut("Échap ne ferme pas la boîte"); });
  defaut(banc.envois.length === 1, `Échap a envoyé: ${JSON.stringify(banc.envois)}`);
  defaut(await focusSur() === "3".repeat(16), `après Échap, focus ${await focusSur()}`);

  // Un refus du salon: ses mots, la boîte ouverte, la ligne inchangée.
  banc.regler({ renommage: { statut: 409, corps: { detail: { code: "pris" } } } });
  await page.click(bouton("1".repeat(16)));
  await page.evaluate(() => { document.getElementById("renommer-champ").value = ""; });
  await page.type("#renommer-champ", "Avec Bo");
  await page.keyboard.press("Enter");
  await page.waitForFunction(() => !document.getElementById("renommer-erreur").hidden, { timeout: 3000 })
    .catch(() => { throw new Defaut("un refus du salon ne se dit pas"); });
  const refus = await page.evaluate(() => ({
    texte: document.getElementById("renommer-erreur").textContent,
    ouverte: document.getElementById("renommer").open,
  }));
  defaut(refus.texte === "Une autre de tes sauvegardes de ce jeu porte déjà ce nom." && refus.ouverte, `refus: ${JSON.stringify(refus)}`);
  await page.close();
};

ETAPES.depot = async () => {
  const reglage = {
    droits: { peut_importer: true, administrateur: true },
    catalogue: { scanned_ms: 0, room: 1, games: [
      { key: "Zelda: Wind Waker.iso", name: "The Legend of Zelda: The Wind Waker", console: "gc", art: false },
      { key: "mk.iso", name: "Mario Kart Wii", console: "wii", art: false },
    ] },
  };
  for (const vue of [ETROIT, PC]) {
    const page = await nouvelle(vue, { reglage, chemin: "/importer" });
    await page.waitForFunction(() => !document.getElementById("jaquettes").hidden, { timeout: 5000 })
      .catch(() => { throw new Defaut("la rangée des jaquettes ne s'ouvre pas à l'administrateur"); });
    const mesure = await page.evaluate(() => ({
      large: document.scrollingElement.scrollWidth,
      petits: [...document.querySelectorAll("#jaquettes label, #jaquettes button, .entete a")]
        .filter((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height < 44; })
        .map((el) => el.textContent.trim().slice(0, 30)),
      courant: document.querySelector('.pages a[aria-current="page"]')?.textContent,
    }));
    defaut(mesure.large <= vue.width, `le dépôt déborde à ${vue.width} px: ${mesure.large} px`);
    defaut(mesure.petits.length === 0, `cibles de moins de 44 px au dépôt: ${mesure.petits}`);
    defaut(mesure.courant === "Déposer un jeu", `page courante: ${mesure.courant}`);
    if (vue === PC) {
      const entree = await page.$("#jeux .jeu input[type=file]");
      const fichier = new URL("../../front/public/favicon.png", import.meta.url).pathname;
      await entree.uploadFile(existsSync(fichier) ? fichier : process.argv[1]);
      await page.waitForFunction(() => document.querySelector("#jeux .jeu-dit")?.textContent !== "", { timeout: 3000 })
        .catch(() => { throw new Defaut("déposer une image ne dit rien"); });
      const dit = await page.$eval("#jeux .jeu-dit", (e) => e.textContent);
      defaut(dit === "Image gardée.", `après le dépôt: ${dit}`);
      defaut(banc.envois.length === 1 && banc.envois[0].art === "Zelda: Wind Waker.iso" && banc.envois[0].methode === "PUT"
        && banc.envois[0].octets > 0, `PUT de l'image: ${JSON.stringify(banc.envois)}`);
    }
    await page.close();
  }
};

/** La zone de dépôt (plan salon, salon-importer#4) : « Choisir des fichiers »
 * est le seul plein au repos, sans les quatre carrés de couleur de joueur, et
 * un glisser au-dessus dit ce qui arrivera au lâcher. Le jumeau : il sort, et
 * la zone reprend sa phrase. */
ETAPES["depot-zone"] = async () => {
  const page = await nouvelle(PC, { reglage: { droits: { peut_importer: true } }, chemin: "/importer" });
  await page.waitForFunction(() => document.getElementById("depot") !== null && document.getElementById("refus").hidden, { timeout: 5000 })
    .catch(() => { throw new Precondition("la page de dépôt ne s'ouvre pas sur le banc"); });
  await sleep(300);
  const pleins = await pleinsVisibles(page);
  defaut(pleins.length === 1 && pleins[0] === "depot-choisir", `pleins au repos du dépôt: ${pleins}`);
  const couleurs = await page.evaluate(() => [...document.querySelectorAll("#depot *")]
    .filter((el) => /--joueur-/.test(el.getAttribute("style") ?? "")).length);
  defaut(couleurs === 0, `${couleurs} carrés de couleur de joueur dans la zone`);
  const mot = () => page.$eval("#depot [data-ancre=depot-mot]", (e) => e.textContent.trim());
  await page.evaluate(() => {
    const zone = document.getElementById("depot");
    zone.dispatchEvent(new DragEvent("dragenter", { bubbles: true, cancelable: true, dataTransfer: new DataTransfer() }));
  });
  const survole = await mot();
  defaut(survole === "Lâche-les : ils se rangent dès qu'ils sont lus.", `au survol, la zone dit « ${survole} »`);
  await page.evaluate(() => {
    const zone = document.getElementById("depot");
    zone.dispatchEvent(new DragEvent("dragleave", { bubbles: true, cancelable: true, relatedTarget: document.body }));
  });
  const repos = await mot();
  defaut(repos === "Pose tes fichiers ici, ou", `après le glisser, la zone dit « ${repos} »`);
  await page.close();
};

/** Qui peut déposer (plan salon, salon-importer#7) : une étiquette tapée par
 * personne, sans couleur de joueur, une phrase, et « Retirer le droit » qui
 * passe la personne dans « Ne peuvent pas » avec « Donner le droit ». */
ETAPES.trousseau = async () => {
  const personne = (login, champs) => ({ login, nom: "", pseudo: null, sources: ["tailnet"], appareils: 1,
    en_ligne: false, partage: false, droit: "aucun", ...champs });
  const page = await nouvelle(PC, {
    chemin: "/importer",
    reglage: {
      droits: { peut_importer: true, administrateur: true },
      importeurs: { tailnet: true, registre_lisible: true, personnes: [
        personne("souhib@exemple", { pseudo: "Souhib", droit: "administrateur" }),
        personne("vince@exemple", { pseudo: "Vince", sources: ["tailnet", "salon"], droit: "nomme" }),
        personne("alice@exemple", { nom: "Alice A", en_ligne: true }),
      ] },
    },
  });
  await page.waitForFunction(() => !document.getElementById("cles").hidden, { timeout: 5000 })
    .catch(() => { throw new Precondition("le trousseau ne s'ouvre pas à l'administrateur"); });
  const lignes = () => page.evaluate(() => Object.fromEntries(["avec-cle", "sans-cle"].map((id) => [id,
    [...document.querySelectorAll(`#${id} .personne`)].map((li) => ({
      nom: li.querySelector(".etiquette")?.textContent ?? null,
      phrase: li.querySelector("[data-ici=phrase]")?.textContent ?? "",
      bouton: li.querySelector("button:not([hidden])")?.textContent ?? null,
      liseré: li.querySelector(".etiquette") ? getComputedStyle(li.querySelector(".etiquette")).borderLeftColor : null,
      style: li.getAttribute("style") ?? "",
    }))])));
  const avant = await lignes();
  const trait = await page.evaluate(() => {
    const sonde = document.createElement("i");
    sonde.style.color = "var(--trait)";
    document.body.append(sonde);
    const c = getComputedStyle(sonde).color;
    sonde.remove();
    return c;
  });
  const toutes = [...avant["avec-cle"], ...avant["sans-cle"]];
  defaut(toutes.map((l) => l.nom).join("|") === "Souhib|Vince|Alice A", `étiquettes du trousseau: ${JSON.stringify(toutes)}`);
  defaut(toutes.every((l) => l.liseré === trait && !l.style.includes("joueur")), `une couleur de joueur au trousseau: ${JSON.stringify(toutes)}`);
  defaut(toutes.every((l) => !/TAILNET|DÉJÀ VENU|EN LIGNE/.test(l.phrase) && l.phrase.endsWith(".")), `phrases: ${JSON.stringify(toutes)}`);
  const vince = avant["avec-cle"].find((l) => l.nom === "Vince");
  defaut(vince?.bouton === "Retirer le droit", `le bouton de Vince: ${vince?.bouton}`);
  await page.click('#avec-cle button[aria-label^="Retirer le droit à Vince"]');
  await page.waitForFunction(() => [...document.querySelectorAll("#sans-cle .etiquette")].some((e) => e.textContent === "Vince"), { timeout: 3000 })
    .catch(() => { throw new Defaut("Vince ne passe pas dans « Ne peuvent pas »"); });
  const apres = await lignes();
  const vinceApres = apres["sans-cle"].find((l) => l.nom === "Vince");
  defaut(vinceApres?.bouton === "Donner le droit", `après le retrait, le bouton de Vince: ${vinceApres?.bouton}`);
  const titres = await page.$$eval("#cles h3", (hs) => hs.map((h) => h.textContent));
  defaut(titres.join("|") === "Peuvent déposer|Ne peuvent pas", `colonnes: ${titres}`);
  defaut(JSON.stringify(banc.envois) === JSON.stringify([{ importeur: "vince@exemple", methode: "DELETE" }]), `envois: ${JSON.stringify(banc.envois)}`);
  await page.close();
};

/** Le niveau d'effets de l'appareil, posé avant le script de la page. */
const niveau = (n) => `localStorage.setItem("nel3ab:effets", ${JSON.stringify(JSON.stringify({ niveau: n, sons: false }))})`;
const scene = (page) => page.evaluate(() =>
  document.querySelector('header [data-hote="logo"] .rt-mascotte')?.dataset.scene ?? null);

/** La boucle d'attention à zéro salle (24 novembre 2026) : Aïn joue
 * « attente » à 2,5 s. Le jumeau : une salle ouverte, ou un clic avant
 * 2,5 s, et rien ne joue. */
ETAPES.attention = async () => {
  const page = await nouvelle(PC, { reglage: { salles: VIDE } });
  await dessinee(page);
  const vues = new Set();
  for (let t = 0; t < 40 && !vues.has("attente"); t += 1) { vues.add(await scene(page)); await sleep(100); }
  defaut(vues.has("attente"), `à zéro salle, aucune « attente » en 4 s: ${[...vues]}`);
  await page.close();
  for (const [nom, reglage, geste] of [["salle ouverte", { salles: RANGEE }, false], ["clic", { salles: VIDE }, true]]) {
    const jumeau = await nouvelle(PC, { reglage });
    await dessinee(jumeau);
    if (geste) await jumeau.mouse.click(5, 5);
    const vus = new Set();
    for (let t = 0; t < 40; t += 1) { vus.add(await scene(jumeau)); await sleep(100); }
    exiger(!vus.has("attente"), `${nom} : « attente » a joué quand même: ${[...vus]}`);
    await jumeau.close();
  }
};

/** « cycle » au niveau « tout » : les barres de la mire glissent, au plus un
 * pas par seconde (K14). Le jumeau : en « conseillé », la mire ne bouge pas. */
ETAPES.cycle = async () => {
  // La mire est le bloc `.vide` de la rangée ; c'est la classe `rt-mire` du
  // socle qui lui donne ses barres et leur glissement.
  const lire = (page) => page.evaluate(() => {
    const mire = document.querySelector("#salles .vide");
    return mire ? { position: getComputedStyle(mire).backgroundPosition, animations: mire.getAnimations().length } : null;
  });
  const page = await nouvelle(PC, { reglage: { salles: VIDE }, avant: niveau("tout") });
  await dessinee(page);
  const releves = [];
  const debut = Date.now();
  while (Date.now() - debut < 5000) { releves.push({ t: Date.now() - debut, ...(await lire(page)) }); await sleep(50); }
  exiger(releves[0].position !== undefined, "pas de bloc vide à zéro salle");
  const pas = releves.filter((r, i) => i > 0 && r.position !== releves[i - 1].position).map((r) => r.t);
  defaut(pas.length >= 3, `la mire ne glisse pas en « tout » : ${pas.length} pas en 5 s`);
  const serres = pas.filter((t, i) => i > 0 && t - pas[i - 1] < 900);
  defaut(serres.length === 0, `plus d'un pas par seconde : ${pas.join(", ")} ms`);
  await page.close();
  const jumeau = await nouvelle(PC, { reglage: { salles: VIDE }, avant: niveau("conseille") });
  await dessinee(jumeau);
  const calme = await lire(jumeau);
  defaut(calme.animations === 0, `en « conseillé », la mire a ${calme.animations} animation(s)`);
  await jumeau.close();
};

/** « start » : Appuie sur Start clignote une fois par seconde sans jamais
 * s'éteindre (35 %). Le jumeau : en mouvement réduit, le texte reste, sans
 * clignoter. */
ETAPES.clignotement = async () => {
  const lire = (page) => page.evaluate(() => {
    const s = document.getElementById("start");
    const a = s?.getAnimations()[0];
    return s && {
      visible: s.getBoundingClientRect().height > 0,
      duree: a?.effect?.getComputedTiming().duration ?? null,
      opacites: null,
    };
  });
  const page = await nouvelle(PC, { reglage: { salles: VIDE } });
  await dessinee(page);
  const vu = await lire(page);
  defaut(vu?.visible, "« Appuie sur Start » ne se voit pas à zéro salle");
  defaut(vu.duree === 1000, `le clignotement dure ${vu.duree} ms, 1000 attendues`);
  const opacites = [];
  for (let i = 0; i < 30; i += 1) {
    opacites.push(await page.$eval("#start", (e) => Number(getComputedStyle(e).opacity)));
    await sleep(70);
  }
  defaut(Math.min(...opacites) >= 0.3, `le texte s'éteint : opacité ${Math.min(...opacites)}`);
  defaut(Math.max(...opacites) === 1 && Math.min(...opacites) < 1, `il ne clignote pas : ${[...new Set(opacites)]}`);
  await page.close();
  const jumeau = await nouvelle(PC, { reglage: { salles: VIDE } });
  await jumeau.emulateMediaFeatures([{ name: "prefers-reduced-motion", value: "reduce" }]);
  await dessinee(jumeau);
  const calme = await lire(jumeau);
  defaut(calme.visible && calme.duree === null, `en mouvement réduit : ${JSON.stringify(calme)}`);
  await jumeau.close();
};

/** « pointeur » au niveau « tout » : la flèche en pixels sur la page et ses
 * boutons. Le jumeau : en « conseillé », la flèche du système. */
ETAPES.pointeur = async () => {
  const lire = (page) => page.evaluate(() => ({
    corps: getComputedStyle(document.body).cursor,
    bouton: getComputedStyle(document.getElementById("ouvrir")).cursor,
  }));
  const page = await nouvelle(PC, { reglage: { salles: VIDE }, avant: niveau("tout") });
  await dessinee(page);
  const vu = await lire(page);
  defaut(vu.corps.startsWith('url("data:'), `en « tout », le pointeur est ${vu.corps.slice(0, 40)}`);
  defaut(vu.bouton.startsWith('url("data:'), `sur « Ouvrir une salle », ${vu.bouton.slice(0, 40)}`);
  await page.close();
  const jumeau = await nouvelle(PC, { reglage: { salles: VIDE }, avant: niveau("conseille") });
  await dessinee(jumeau);
  const calme = await lire(jumeau);
  defaut(!calme.corps.startsWith("url("), `en « conseillé », le pointeur est ${calme.corps.slice(0, 40)}`);
  await jumeau.close();
};

const catalogue = (n) => ({ scanned_ms: 0, room: 1, games: Array.from({ length: n }, (_, i) => ({
  key: `jeu-${i}.iso`, name: `Jeu numéro ${i} au titre assez long`, console: i % 3 === 0 ? "switch" : "gc", art: false,
})) });

/** La rangée de jeux du dépôt (plan salon, salon-importer#0) : à 375 et
 * 390 px, avec 8 puis 30 jeux, chaque jeu a son élément et reçoit le point
 * une fois amené dans la rangée, et la page ne défile pas en largeur. La
 * pile des envois pas encore rangés finit la rangée. */
ETAPES.rayon = async () => {
  for (const vue of [{ ...TELEPHONE, width: 375 }, TELEPHONE]) {
    for (const n of [8, 30]) {
      const page = await nouvelle(vue, {
        reglage: { droits: { peut_importer: true }, catalogue: catalogue(n), imports: [{ id: "a", etat: "envoi", nom: "x.iso", taille: 100, decalage: 27, elements: [] }] },
        chemin: "/importer",
      });
      await page.waitForFunction(() => document.querySelectorAll("#rayon-jeux .rayon-jeu").length > 0, { timeout: 5000 })
        .catch(() => { throw new Defaut(`${vue.width} px, ${n} jeux : la rangée ne se montre pas`); });
      // Chaque jeu amené au milieu de la rangée, une image plus tard (la
      // rangée s'aimante à ses jeux), puis touché en son centre.
      const manques = [];
      for (let i = 0; i < n; i += 1) {
        await page.$eval(`#rayon-jeux .rayon-jeu:nth-of-type(${i + 1})`, (li) => li.scrollIntoView({ block: "center", inline: "center" }))
          .catch(() => {});
        await sleep(60);
        const touche = await page.evaluate((i) => {
          const li = document.querySelectorAll("#rayon-jeux .rayon-jeu")[i];
          if (!li) return false;
          const r = li.getBoundingClientRect();
          const ici = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
          return Boolean(ici && li.contains(ici));
        }, i);
        if (!touche) manques.push(`jeu-${i}.iso`);
      }
      const vu = await page.evaluate(() => {
        const rangee = document.getElementById("rayon-jeux");
        const jeux = [...rangee.querySelectorAll(".rayon-jeu")];
        return {
          cles: jeux.map((li) => li.dataset.cle),
          large: document.scrollingElement.scrollWidth,
          defile: rangee.scrollWidth > rangee.clientWidth,
          pile: document.querySelector("#pile .pile-dit")?.textContent ?? null,
        };
      });
      const attendues = Array.from({ length: n }, (_, i) => `jeu-${i}.iso`);
      defaut(JSON.stringify(vu.cles) === JSON.stringify(attendues), `${vue.width} px, ${n} jeux : ${vu.cles.length} éléments`);
      defaut(manques.length === 0, `${vue.width} px : jeux hors d'atteinte ${manques}`);
      defaut(vu.large <= vue.width, `${vue.width} px, ${n} jeux : la page défile en largeur (${vu.large} px)`);
      exiger(vu.defile, `${vue.width} px, ${n} jeux : la rangée ne défile pas, l'étape ne prouve rien`);
      defaut(vu.pile === "Sur la pile : 1 envoi pas encore rangé.", `la pile dit « ${vu.pile} »`);
      await page.close();
    }
  }
};

/** La scène « depot » trouve son décor au dépôt : demandée complète, elle
 * joue complète, sans repli. Le jumeau : sans catalogue, pas de place libre,
 * et la scène le dit dans `data-refus`. */
ETAPES["depot-scene"] = async () => {
  const jouer = (page) => page.evaluate(() => {
    globalThis.nel3abAin.scene("depot", { version: "complete" });
    const toile = document.querySelector('header [data-hote="logo"] .rt-mascotte');
    return { version: toile?.dataset.version ?? null, refus: toile?.dataset.refus ?? null };
  });
  const page = await nouvelle(PC, { reglage: { droits: { peut_importer: true }, catalogue: catalogue(8) }, chemin: "/importer" });
  await page.waitForFunction(() => document.querySelector('[data-ancre="place-libre"]') !== null, { timeout: 5000 })
    .catch(() => { throw new Defaut("pas de place libre dans la rangée du dépôt"); });
  await sleep(300);
  const vu = await jouer(page);
  defaut(vu.version === "complete" && vu.refus === "", `« depot » replié : ${JSON.stringify(vu)}`);
  await page.close();
  const jumeau = await nouvelle(PC, { reglage: { droits: { peut_importer: true } }, chemin: "/importer" });
  await jumeau.waitForFunction(() => !document.getElementById("rayon").hidden, { timeout: 5000 })
    .catch(() => { throw new Precondition("la rangée ne dit rien sans catalogue"); });
  const sans = await jouer(jumeau);
  exiger(sans.version !== "complete" && /place-libre/.test(sans.refus ?? ""), `sans catalogue : ${JSON.stringify(sans)}`);
  await jumeau.close();
};

/** Avance l'horloge de la page de `ms` sans attendre (temps virtuel de
 * Chrome) : les minuteries tombent dans l'ordre, les relevés de la liste
 * partent vraiment vers le banc. Le budget épuisé, l'horloge reste en
 * pause jusqu'au prochain appel : « advance » sans budget la ferait courir
 * sans fin, et la démo tomberait entre deux gestes du pilote. */
async function avancer(page, ms) {
  page.horloge ??= await page.createCDPSession();
  const fini = new Promise((ok) => page.horloge.once("Emulation.virtualTimeBudgetExpired", ok));
  await page.horloge.send("Emulation.setVirtualTimePolicy", { policy: "advance", budget: ms });
  await fini;
  await page.horloge.send("Emulation.setVirtualTimePolicy", { policy: "pause" });
}

/** La démo (effet « demo », niveau « tout ») : à zéro salle, après 30 s sans
 * geste, la page passe en démo et Aïn joue « demo ». L'horloge est avancée
 * de 31 s en temps virtuel. Les jumeaux : un geste à 20 s repousse la démo
 * (rien à 31 s), et au niveau conseillé rien ne joue. */
ETAPES.demo = async () => {
  const essai = async (n, geste) => {
    const page = await nouvelle(PC, { reglage: { salles: VIDE }, avant: niveau(n) });
    await dessinee(page);
    // Une scène jouée est notée au moment où elle part : l'attente d'Aïn
    // (2,5 s, 8,5 s…) en joue d'autres, et la toile ne garde que la dernière.
    await page.evaluate(() => {
      window.__scenes = [];
      const jouer = window.nel3abAin.scene;
      window.nel3abAin.scene = (quoi, options) => { window.__scenes.push(quoi); return jouer(quoi, options); };
    });
    if (geste) {
      await avancer(page, 20000);
      await page.keyboard.press("Shift");
      await avancer(page, 11000);
    } else {
      await avancer(page, 31000);
    }
    const vu = await page.evaluate(() => ({ demo: document.body.hasAttribute("data-demo"), scenes: window.__scenes }));
    await page.close();
    return vu;
  };
  const tout = await essai("tout", false);
  defaut(tout.demo && tout.scenes.includes("demo"), `après 30 s sans geste au niveau « tout » : ${JSON.stringify(tout)}`);
  const repousse = await essai("tout", true);
  defaut(!repousse.demo && !repousse.scenes.includes("demo"), `un geste à 20 s n'a pas repoussé la démo : ${JSON.stringify(repousse)}`);
  const conseille = await essai("conseille", false);
  defaut(!conseille.demo && !conseille.scenes.includes("demo"), `la démo joue au niveau conseillé : ${JSON.stringify(conseille)}`);
};

/** La rangée entre une seule fois (plan salon, salon-accueil#15) : au premier
 * rendu elle est là d'un coup, sans animation ; quand elle remplace la mire
 * après une réponse, elle entre en un fondu de 250 ms. Le jumeau : en
 * mouvement réduit, elle remplace la mire sans fondu. */
ETAPES["rangee-entre"] = async () => {
  const fondu = () => {
    const liste = document.getElementById("salles");
    return liste.getAnimations().map((a) => ({ duree: a.effect.getTiming().duration,
      bouge: [...new Set(a.effect.getKeyframes().flatMap((k) => Object.keys(k).filter((c) => !["offset", "computedOffset", "easing", "composite"].includes(c))))].join() }));
  };
  const premier = await nouvelle(PC, { reglage: { salles: RANGEE } });
  await dessinee(premier);
  const vus = await premier.evaluate(fondu);
  defaut(vus.length === 0, `la rangée s'anime au premier rendu : ${JSON.stringify(vus)}`);
  await premier.close();
  const essai = async (mouvement) => {
    const page = await nouvelle(PC, { reglage: { salles: VIDE } });
    await page.emulateMediaFeatures([{ name: "prefers-color-scheme", value: "dark" }, { name: "prefers-reduced-motion", value: mouvement }]);
    await dessinee(page);
    exiger(await page.$(".vide") !== null, "pas de mire à zéro salle");
    banc.regler({ salles: RANGEE });
    // Le prochain relevé (toutes les 5 s) remplace la mire : on le guette à
    // chaque image, pour ne pas manquer un fondu de 250 ms.
    const vu = await page.waitForFunction(() => {
      const liste = document.getElementById("salles");
      if (liste.querySelector(".vide") || !liste.querySelector("article")) return null;
      return liste.getAnimations().map((a) => ({ duree: a.effect.getTiming().duration,
        bouge: [...new Set(a.effect.getKeyframes().flatMap((k) => Object.keys(k).filter((c) => !["offset", "computedOffset", "easing", "composite"].includes(c))))].join() }));
    }, { timeout: 8000, polling: "raf" }).then((h) => h.jsonValue()).catch(() => null);
    await page.close();
    return vu;
  };
  const anime = await essai("no-preference");
  defaut(anime !== null && anime.length === 1 && anime[0].duree === 250 && anime[0].bouge === "opacity",
    `la rangée qui remplace la mire : ${JSON.stringify(anime)}`);
  const reduit = await essai("reduce");
  defaut(reduit !== null && reduit.length === 0, `en mouvement réduit, la rangée s'anime : ${JSON.stringify(reduit)}`);
};

/** L'écran bombé (effet « courbure », niveau « tout ») : la mire porte le
 * filtre `#rt-bombe` du socle, une vraie carte de déplacement. Le jumeau :
 * au niveau conseillé, la mire reste plate. */
ETAPES.courbure = async () => {
  const lire = async (n) => {
    const page = await nouvelle(PC, { reglage: { salles: VIDE }, avant: niveau(n) });
    await dessinee(page);
    const vu = await page.evaluate(() => {
      const mire = document.querySelector(".vide");
      const filtre = document.getElementById("rt-bombe");
      return {
        filtre: mire ? getComputedStyle(mire).filter : null,
        carte: filtre?.querySelector("feImage")?.getAttribute("href")?.slice(0, 22) ?? null,
        deplace: filtre?.querySelector("feDisplacementMap") !== null && filtre !== null,
        large: mire?.getBoundingClientRect().width ?? 0,
      };
    });
    await page.close();
    return vu;
  };
  const tout = await lire("tout");
  defaut(tout.large > 0 && /url\("?#rt-bombe"?\)/.test(tout.filtre ?? ""), `la mire n'est pas bombée au niveau « tout » : ${JSON.stringify(tout)}`);
  defaut(tout.deplace && /^data:image\//.test(tout.carte ?? ""), `le filtre #rt-bombe n'a pas sa carte : ${JSON.stringify(tout)}`);
  const conseille = await lire("conseille");
  defaut(conseille.filtre === "none", `la mire est bombée au niveau conseillé : ${JSON.stringify(conseille)}`);
};

/** Un jeu rangé pendant la visite (plan salon, salon-importer#8) : un envoi
 * en vérification au chargement passe à rangé ; Aïn joue « depot », et la
 * boîte du jeu quitte le haut de la pile pour sa place dans la rangée, en
 * 900 ms et par `transform` seul. Les jumeaux : en mouvement réduit elle
 * apparaît en 150 ms par `opacity` ; un envoi déjà rangé au chargement ne
 * joue rien et rien ne glisse. */
ETAPES["depot-glisse"] = async () => {
  const envoi = (etat, champs = {}) => ({ id: "e1", etat, nom: "zelda.iso", taille: 100, decalage: 100, elements: [], ...champs });
  const range = envoi("termine", { elements: [{ etat: "range", console: "gc", console_libelle: "GameCube", libelle: "Rangé",
    titre: "Zelda", destination: "GameCube", message: "", nom: "zelda.iso", preuve: "", format: "iso" }] });
  const avant = catalogue(3);
  const apres = { ...avant, games: [...avant.games, { key: "zelda.iso", name: "Zelda", console: "gc", art: false }] };
  const glissement = (page, delai) => page.waitForFunction(() => {
    const a = document.querySelector('.rayon-jeu[data-cle="zelda.iso"]')?.getAnimations()[0];
    if (!a) return null;
    const images = a.effect.getKeyframes();
    const bouge = new Set(images.flatMap((k) => Object.keys(k).filter((c) => !["offset", "computedOffset", "easing", "composite"].includes(c))));
    return { duree: a.effect.getTiming().duration, bouge: [...bouge].join(), depart: images[0].transform ?? null };
  }, { timeout: delai, polling: 50 }).then((h) => h.jsonValue()).catch(() => null);
  const joue = (page, delai) => page.waitForFunction(() =>
    document.querySelector('header [data-hote="logo"] .rt-mascotte')?.dataset.scene === "depot", { timeout: delai, polling: 50 })
    .then(() => true).catch(() => false);
  const ouvrir = (imports, suivis, mouvement = "no-preference") => nouvelle(PC, {
    chemin: "/importer",
    avant: niveau("conseille"),
    // Déjà rangé, le jeu est dans la bibliothèque dès le chargement : sa
    // boîte est là, et rien ne doit la faire glisser.
    reglage: { droits: { peut_importer: true }, catalogue: suivis ? avant : apres, catalogueApres: suivis ? apres : null, imports, suivis: suivis ?? {} },
  }).then(async (page) => {
    await page.emulateMediaFeatures([{ name: "prefers-color-scheme", value: "dark" }, { name: "prefers-reduced-motion", value: mouvement }]);
    return page;
  });

  const page = await ouvrir([envoi("verification")], { e1: [envoi("verification"), range] });
  const [scene, vu] = await Promise.all([joue(page, 6000), glissement(page, 8000)]);
  defaut(scene, "Aïn ne joue pas « depot » quand le jeu se range sous les yeux");
  defaut(vu !== null, "la boîte du jeu rangé n'arrive pas dans la rangée en glissant");
  defaut(vu.duree === 900 && vu.bouge === "transform" && vu.depart !== "none", `glissement : ${JSON.stringify(vu)}`);
  await page.close();

  const reduite = await ouvrir([envoi("verification")], { e1: [envoi("verification"), range] }, "reduce");
  const doux = await glissement(reduite, 8000);
  defaut(doux !== null && doux.duree === 150 && doux.bouge === "opacity", `en mouvement réduit : ${JSON.stringify(doux)}`);
  await reduite.close();

  const deja = await ouvrir([range], null);
  await deja.waitForFunction(() => document.querySelector('.rayon-jeu[data-cle="zelda.iso"]') !== null, { timeout: 5000 })
    .catch(() => { throw new Precondition("le jeu déjà rangé n'est pas dans la rangée"); });
  const [sceneDeja, vuDeja] = await Promise.all([joue(deja, 3000), glissement(deja, 3000)]);
  defaut(!sceneDeja && vuDeja === null, `un envoi déjà rangé joue encore : scène ${sceneDeja}, ${JSON.stringify(vuDeja)}`);
  await deja.close();
};

/** « start » : Entrée ou le Start d'une manette ouvrent une salle à zéro
 * salle, une demande par pression, même tenue (plan salon, risque « Entrée et
 * Start »). Les jumeaux : une salle ouverte, ou le niveau « sobre », et la
 * même pression ne demande rien. La manette est simulée par
 * `navigator.getGamepads`, que la page lit à chaque image. */
ETAPES.start = async () => {
  const manette = () => {
    const boutons = Array.from({ length: 17 }, () => ({ pressed: false, value: 0 }));
    window.__manette = { id: "banc", index: 0, connected: true, buttons: boutons, axes: [0, 0, 0, 0] };
    navigator.getGamepads = () => [window.__manette];
  };
  const tenir = async (page, ms) => {
    await page.keyboard.down("Enter");
    // Une touche tenue se répète: la page ne doit compter que la première.
    for (let t = 0; t < ms; t += 100) { await page.keyboard.down("Enter"); await sleep(100); }
    await page.keyboard.up("Enter");
  };
  // Le niveau est posé ici: le stockage du navigateur est commun aux étapes,
  // et une étape d'avant peut avoir laissé « sobre ».
  const page = await nouvelle(PC, { reglage: { salles: VIDE, apres: VIDE }, avant: `(${manette})(); ${niveau("conseille")}` });
  await dessinee(page);
  await tenir(page, 600);
  await sleep(500);
  defaut(banc.envois.length === 1, `Entrée tenue: ${banc.envois.length} demande(s), une attendue`);
  await page.evaluate(() => { window.__manette.buttons[9].pressed = true; });
  await sleep(600);
  await page.evaluate(() => { window.__manette.buttons[9].pressed = false; });
  await sleep(500);
  defaut(banc.envois.length === 2, `Start tenu: ${banc.envois.length - 1} demande(s), une attendue`);
  await page.close();
  for (const [nom, reglage, avant] of [
    ["une salle ouverte", { salles: RANGEE }, niveau("conseille")],
    ["niveau sobre", { salles: VIDE }, niveau("sobre")],
  ]) {
    const jumeau = await nouvelle(PC, { reglage, avant });
    await dessinee(jumeau);
    await sleep(300);
    await tenir(jumeau, 300);
    await sleep(500);
    defaut(banc.envois.length === 0, `${nom} : Entrée a demandé ${banc.envois.length} ouverture(s)`);
    await jumeau.close();
  }
};

/** « retour » (K39) : revenu d'une salle fermée par /?salle=fermee&n=2, la
 * bannière dit ce qui est arrivé à CETTE salle, l'adresse est nettoyée, et
 * « Compris » la ferme d'un vrai clic. Le jumeau : sans l'adresse, rien. */
ETAPES.retour = async () => {
  const fermee = [salle(1), salle(2, { fermee_pour: "inactivite" }), salle(3)];
  const page = await nouvelle(PC, { reglage: { salles: fermee }, chemin: "/?salle=fermee&n=2" });
  await dessinee(page);
  await page.waitForFunction(() => document.getElementById("retour")?.hidden === false, { timeout: 4000 })
    .catch(() => { throw new Defaut("revenu d'une salle fermée, aucune bannière"); });
  const vu = await page.evaluate(() => ({ mot: document.getElementById("retour-mot")?.textContent, adresse: location.pathname + location.search }));
  defaut(vu.mot === "La salle 2 s'est fermée faute d'activité. Tu peux la rouvrir : les sauvegardes sont intactes.", `bannière: ${vu.mot}`);
  defaut(vu.adresse === "/", `l'adresse n'est pas nettoyée: ${vu.adresse}`);
  defaut((await atteint(page, "#retour-fermer")).length === 0, "« Compris » ne reçoit pas le point");
  await page.click("#retour-fermer");
  defaut(await page.$eval("#retour", (e) => e.hidden), "« Compris » ne ferme pas la bannière");
  await page.close();
  const jumeau = await nouvelle(PC, { reglage: { salles: fermee } });
  await dessinee(jumeau);
  await sleep(500);
  defaut(await jumeau.$eval("#retour", (e) => e.hidden), "sans retour, une bannière s'affiche quand même");
  await jumeau.close();
};

/** « annonce » : la ligne lue par un lecteur d'écran dit ce qui a changé
 * entre deux relevés, en une phrase, et rien quand rien ne change. */
ETAPES.annonce = async () => {
  const accelere = () => {
    const vrai = window.setInterval.bind(window);
    window.setInterval = (f, ms, ...r) => vrai(f, ms === 5000 ? 400 : ms, ...r);
  };
  const page = await nouvelle(PC, { reglage: { salles: RANGEE }, avant: accelere });
  await dessinee(page);
  await sleep(1200);
  const calme = await page.$eval("#annonce", (e) => ({ mot: e.textContent, role: e.getAttribute("role") }));
  exiger(calme.role === "status", `la ligne d'annonce n'est pas un statut: ${calme.role}`);
  defaut(calme.mot === "", `rien n'a changé, et l'annonce dit: ${calme.mot}`);
  banc.regler({ salles: [RANGEE[0], RANGEE[1], ouverte(3, [null, null, null, null])] });
  await page.waitForFunction(() => document.getElementById("annonce").textContent !== "", { timeout: 4000 })
    .catch(() => { throw new Defaut("la salle 3 s'ouvre, et l'annonce ne dit rien"); });
  const mot = await page.$eval("#annonce", (e) => e.textContent);
  defaut(mot === "la salle 3 vient de s'ouvrir", `annonce: ${mot}`);
  await page.close();
};

/** « credit » : le crédit de la borne compte les salles ouvertes et leurs
 * places libres, en capitales d'arcade. Le jumeau : une salle dont les
 * places ne sont pas connues, et le crédit ne dit plus de places. */
ETAPES.credit = async () => {
  const lire = (page) => page.$eval("#credit", (e) => e.innerText.trim()).catch(() => null);
  const page = await nouvelle(PC, { reglage: { salles: RANGEE } });
  await dessinee(page);
  const vu = await lire(page);
  defaut(vu === "SALLES OUVERTES 2 · PLACES LIBRES 2", `crédit: ${vu}`);
  await page.close();
  const inconnue = ouverte(3, [], { sieges: null, places: null });
  const jumeau = await nouvelle(PC, { reglage: { salles: [RANGEE[0], RANGEE[1], inconnue] } });
  await dessinee(jumeau);
  const sans = await lire(jumeau);
  defaut(sans === "SALLES OUVERTES 3", `places inconnues, crédit: ${sans}`);
  await jumeau.close();
};

/** « carnet-range » : une partie que cet appareil n'a pas encore vue fait
 * jouer à Aïn la scène « range », et sa ligne s'allume. Les jumeaux : la même
 * partie déjà vue, et la toute première visite, ne jouent rien. */
ETAPES["carnet-range"] = async () => {
  const vue = (id) => (id === null ? "localStorage.removeItem('nel3ab:carnet-vu')"
    : `localStorage.setItem('nel3ab:carnet-vu', ${JSON.stringify(id)})`);
  const ouvrir = async (id) => {
    // Le niveau aussi: une étape d'avant peut avoir laissé « sobre », où Aïn
    // ne joue pas.
    const page = await nouvelle(PC, { reglage: CARNET, chemin: "/profil", avant: `${vue(id)}; ${niveau("conseille")}` });
    await page.waitForFunction(() => document.querySelector("#parties tr.partie, #parties li") !== null, { timeout: 5000 })
      .catch(() => { throw new Precondition("le carnet ne s'ouvre pas sur le banc"); });
    const vus = new Set();
    for (let t = 0; t < 15; t += 1) {
      vus.add(await page.evaluate(() => document.querySelector('[data-hote="logo"] .rt-mascotte')?.dataset.scene ?? null));
      await sleep(100);
    }
    const allumee = await page.evaluate(() => document.querySelector("tr.partie[data-nouvelle]")?.dataset.id ?? null);
    await page.close();
    return { range: vus.has("range"), allumee };
  };
  const nouvellePartie = await ouvrir("a".repeat(16));
  defaut(nouvellePartie.range, "une partie pas encore vue, et Aïn ne range rien");
  defaut(nouvellePartie.allumee === "b".repeat(16), `ligne allumée: ${nouvellePartie.allumee}`);
  for (const [nom, id] of [["déjà vue", "b".repeat(16)], ["première visite", null]]) {
    const jumeau = await ouvrir(id);
    defaut(!jumeau.range && jumeau.allumee === null, `${nom} : ${JSON.stringify(jumeau)}`);
  }
};

/** « start-focus » : une personne au clavier arrêtée sur « Prendre la place
 * 4 » y reste quand une AUTRE place de la même salle se remplit, et que la
 * place conseillée passe de 2 à 3. `remplirStarts` refaisait les quatre START
 * à chaque changement, et le focus tombait sur le corps de la page
 * (relecture du 24 novembre 2026). Le témoin est le NŒUD focalisé, pas son
 * nom: un lien refait au même nom ne garde pas le focus. Le jumeau : rien ne
 * change, et le focus reste aussi; sans lui, un sondage qui volerait le focus
 * de lui-même passerait pour le défaut. */
ETAPES["start-focus"] = async () => {
  const accelere = () => {
    const vrai = window.setInterval.bind(window);
    window.setInterval = (f, ms, ...r) => vrai(f, ms === 5000 ? 400 : ms, ...r);
  };
  const avant = [ouverte(1, ["Sami", null, null, null], { jeu: "Wii Sports", chef: "Sami" }), salle(2), salle(3)];
  const apres = [ouverte(1, ["Sami", "Lou", null, null], { jeu: "Wii Sports", chef: "Sami" }), salle(2), salle(3)];
  for (const change of [false, true]) {
    const page = await nouvelle(PC, { reglage: { salles: avant }, avant: accelere });
    await dessinee(page);
    await page.waitForSelector('a.start[data-place="4"]', { timeout: 5000 })
      .catch(() => { throw new Precondition("la place 4 de la salle 1 n'est pas un lien"); });
    const plein = await page.$eval("a.start[data-plein]", (a) => a.dataset.place);
    exiger(plein === "2", `place conseillée avant: ${plein}`);
    await page.focus('a.start[data-place="4"]');
    const pose = await page.evaluate(() => {
      document.activeElement.dataset.temoin = "oui";
      return document.activeElement.getAttribute("aria-label");
    });
    exiger(pose === "Prendre la place 4 de la salle 1", `focus posé sur: ${pose}`);
    if (change) {
      banc.regler({ salles: apres });
      await page.waitForFunction(() => document.querySelector('a.start[data-plein]')?.dataset.place === "3"
        && [...document.querySelectorAll(".start .etiquette")].some((e) => e.textContent === "Lou"), { timeout: 5000 })
        .catch(() => { throw new Precondition("Lou ne prend jamais la place 2 sur la page"); });
    }
    // Deux relevés de plus: un focus perdu au tour suivant se verrait aussi.
    await sleep(1000);
    const vu = await page.evaluate(() => ({
      balise: document.activeElement?.tagName,
      temoin: document.activeElement?.dataset?.temoin ?? null,
      nom: document.activeElement?.getAttribute("aria-label") ?? null,
      lien: document.activeElement?.getAttribute("href") ?? null,
    }));
    const quand = change ? "Lou prend la place 2" : "rien ne change";
    defaut(vu.temoin === "oui", `${quand}, et le focus du clavier tombe sur ${vu.balise} « ${vu.nom} »`);
    defaut(vu.nom === "Prendre la place 4 de la salle 1" && vu.lien === "/r/1/?entrer=jouer&place=4",
      `${quand}, et le START focalisé dit ${JSON.stringify(vu)}`);
    await page.close();
  }
};

// ── Le déroulé ───────────────────────────────────────────────────────────
/** La sorte de chaque étape (`porte.mjs`, ADR D82). « bureau » : la porte la
 * lance, y compris quand elle mesure aussi un téléphone à côté du bureau.
 * « tenu » : son sujet est le téléphone ou la tablette ; « ain » : une scène
 * d'Aïn ; les deux hors de la porte. « partout » : tenue en main, mais ce
 * qu'elle garde vaut pour tous les joueurs, dans la porte. */
const SORTES = {
  // L'en-tête des trois pages, « Tu es Nour » sans adresse et ses jumeaux
  // sans identité ni droit, que le bureau voit aussi (le défaut de 5fae6b0) :
  // lus au téléphone, mais dans la porte.
  entete: "partout",
  // Aïn dans le logo.
  "ain-logo": "ain",
  "mire-vide": "bureau",
  "un-seul-plein": "bureau",
  // Les liens des places libres de l'accueil, les mêmes au bureau : lus au
  // téléphone, mais dans la porte.
  places: "partout",
  // Au téléphone et au bureau.
  "cibles-44": "bureau",
  // Un téléphone de 320 px.
  "sans-defilement-320": "tenu",
  "reveil-coupe": "bureau",
  // Aussi au téléphone et sur une tablette.
  "noms-entiers": "bureau",
  // Aussi au téléphone.
  "accueil-couronne": "bureau",
  // Aussi au téléphone.
  "accueil-prises": "bureau",
  "places-apres-ouverture": "bureau",
  "liste-figee": "bureau",
  "changer-nom": "bureau",
  // Le carnet à 320 px.
  "carnet-320": "tenu",
  // Renommer une sauvegarde dans le carnet, au bureau.
  renommer: "bureau",
  // Aussi à 320 px.
  depot: "bureau",
  "depot-zone": "bureau",
  trousseau: "bureau",
  // La scène « attente » d'Aïn à zéro salle.
  attention: "ain",
  cycle: "bureau",
  clignotement: "bureau",
  pointeur: "bureau",
  // La rangée du dépôt à 375 et 390 px.
  rayon: "tenu",
  // La scène « depot » d'Aïn.
  "depot-scene": "ain",
  // La démo : Aïn joue « demo ».
  demo: "ain",
  "rangee-entre": "bureau",
  courbure: "bureau",
  // La scène « depot » d'Aïn et la boîte du jeu qui glisse.
  "depot-glisse": "ain",
  start: "bureau",
  retour: "bureau",
  annonce: "bureau",
  credit: "bureau",
  // La scène « range » d'Aïn.
  "carnet-range": "ain",
  "start-focus": "bureau",
};

// La table est vérifiée à chaque lancement, même pour une seule étape.
const choisies = etapesChoisies(Object.keys(ETAPES), SORTES, args);
const noms = SEULE ? [SEULE] : (ROUGE ?? choisies);
let echecs = 0;
for (const nom of noms) {
  const etape = ETAPES[nom];
  if (!etape) throw new Error(`étape inconnue: ${nom}`);
  const debut = Date.now();
  const duree = () => `${((Date.now() - debut) / 1000).toFixed(1)} s`;
  try {
    await etape();
    if (ROUGE) { echecs += 1; console.log(`  VERT INATTENDU ${nom}: l'étape passe sur la page qui devait la faire échouer`); }
    else console.log(`  ok ${nom} (${duree()})`);
  } catch (erreur) {
    if (ROUGE && erreur instanceof Defaut) console.log(`  rouge attendu ${nom} (${duree()}): ${erreur.message}`);
    else { echecs += 1; console.log(`  ${erreur instanceof Precondition ? "PRÉCONDITION" : "RATÉ"} ${nom} (${duree()}): ${erreur.message}`); }
  }
}
await browser.close();
await banc.fermer();
console.log(echecs === 0 ? "\n  PASS" : `\n  FAIL: ${echecs} étape(s)`);
process.exit(echecs === 0 ? 0 : 1);
