// Le banc des parcours de la salle: la page COMMITTÉE, un salon et une salle
// SIMULÉS sur un seul port (`port.mjs`). Aucune salle ni aucun salon vivant
// n'est touché, aucun émulateur ne tourne.
//
// Écrit après la relecture du chantier « parcours et mots » (22 novembre
// 2026): cinq mutants d'`App.tsx` (l'entrée lue dans l'adresse, l'adresse
// réécrite, le lien d'invitation, la sortie, la fermeture de la salle)
// laissaient les 1 105 essais verts. Les quatorze parcours de l'auteur vivaient
// dans son dossier de captures, pas dans le dépôt. Ce banc les y met.
//
// Il reprend `etats-banc.mjs` (même flux H.264, même salon engine.io minimal)
// et y ajoute ce que les parcours demandent: des places qu'une socket d'entrée
// PREND et REND comme le worker (la première libre), un chef réglable, une
// préparation, les annonces de démarrage, `DELETE /api/salles/1`, et une
// racine qui tient lieu d'accueil des salles.
//
// Ce qu'il ne simule pas: le worker qui tranche qui peut changer de jeu (le
// banc le dit par l'octet `deciding`, réglé à la main), un vrai salon qui
// relie les préparations aux places, un vrai téléphone.
import { createHash } from "node:crypto";
import { createServer } from "node:http";
import { readFileSync } from "node:fs";
import { WebSocketServer } from "ws";
import { unitesDe } from "./etats-banc.mjs";
import { ecouter, verifierPort } from "./port.mjs";
import { ECRITE, emplacement } from "./sauvegardes-banc.mjs";

/** L'attribution que le banc donne à chaque socket d'entrée: celle de la page. */
export const MOI = "0123456789abcdef0123456789abcdef-1";
/** Celle de Bo, l'autre joueur que le banc fait asseoir quand on le lui demande. */
export const BO = "fedcba9876543210fedcba9876543210-2";

// Un jeu PS3 AJOUTÉ à la fin le 2 décembre 2026, et non inséré : les étapes
// nomment leurs jeux par index (`salle: { jeu: 1 }` est la Xbox 360 de
// `reglage.mjs`), et un jeu inséré les décalerait sans rien dire.
export const BIBLIOTHEQUE = [
  { index: 0, key: "mp4.iso", name: "Mario Party 4", console: "gc", art: false },
  { index: 1, key: "sonic.iso", name: "Sonic Generations", console: "x360", art: false },
  { index: 2, key: "mkw.rvz", name: "Mario Kart Wii", console: "wii", art: false },
  { index: 3, key: "naruto.iso", name: "Naruto Shippuden Ultimate Ninja Storm 3", console: "ps3", art: false },
];

/** Les consoles à trame Pro, lues dans le manifeste comme le worker les lit
 * (`input: "pro"`), et non recopiées : jusqu'au 2 décembre 2026, la liste
 * écrite ici s'arrêtait à la Xbox 360, et un jeu PlayStation du banc
 * n'aurait jamais reçu « format switch ». */
const PRO = new Set(
  JSON.parse(readFileSync(new URL("../../consoles/consoles.json", import.meta.url), "utf-8"))
    .consoles.filter((une) => une.input === "pro")
    .map((une) => une.code),
);

const DEPART = {
  /** Le jeu en cours, par son index dans la bibliothèque, ou `null`. */
  jeu: 0,
  /** Qui est chef: « moi », « bo », ou `null` pour une salle sans chef. */
  chef: "moi",
  /** Bo est-il assis à la place 2 ? */
  bo: false,
  /** L'octet `deciding` que le worker enverrait: cette place peut-elle
   * changer de jeu ? Vrai pour le chef, et pour tous quand le chef ne joue plus. */
  decide: true,
  /** La préparation que le salon annonce, ou `null`. */
  preparation: null,
  /** D'autres personnes de la salle, telles que le salon les dit
   * (`{ name, id, moi: false, seat, seat_pending }`). */
  autres: [],
  /** Ce que Bo répond à une reprise de sa place : « garde », « donne », ou
   * `null` pour ne pas répondre. */
  boRepond: null,
  /** L'image s'arrête : la salle n'envoie plus d'image, la socket reste. */
  fige: false,
  /** D'autres places tenues, `{ numéro: nom }` : avec Bo à la 2, les places
   * 1, 3 et 4 font une salle pleine (24 novembre 2026, salle-pleine-avant-salle). */
  occupes: {},
  /** Les jalons du worker tels que le salon les publie (`Room.partie`, ADR
   * D43), ou `null` pour un salon qui ne les publie pas. `depuis_s` part tel
   * quel à chaque envoi : le banc ne le fait pas vieillir. */
  partie: null,
  /** Les sauvegardes d'Ami que le salon liste (`GET /api/me/sauvegardes`,
   * ADR D83) : les index des jeux qui en ont une, écrite le 6 décembre au
   * soir. Mario Party 4 seulement, comme un joueur qui n'a repris qu'un jeu.
   * « muettes » : la liste répond 503. « sans-racine » : le salon ne lit pas
   * la racine des sauvegardes Dolphin, où est celle de Mario Party 4 (relecture
   * du 7 décembre 2026) ; il répond comme le vrai, la liste sans elle, ou 503
   * qui nomme les consoles quand la page la demande stricte.
   *
   * Une entrée peut aussi être une sauvegarde numérotée (sauvegardes
   * multiples, 8 décembre 2026) : `{ jeu, numero, nom?, ecrite? }`, servie
   * comme un salon qui numérote (contrats §3.1), dans l'ordre donné ici. Lue
   * sans `numeros=1`, ce salon ne rend que les n°1. Un index nu reste
   * l'entrée d'un salon d'avant, sans numéro. */
  sauvegardes: [0],
  /** Le proxy donne-t-il l'adresse d'Ami (`GET /api/me`) ? Sans, le salon
   * répond `login: null`, comme sans proxy, et la page prend le prénom gardé
   * dans le navigateur (7 décembre 2026, relance Wii). */
  identite: true,
  /** Et à la socket du salon ? Le vrai salon demande l'identité à part pour
   * la route et pour la socket (`caller_of`), et une réponse peut manquer.
   * Sans, Ami n'est `moi` nulle part dans la salle (`Room.vue_par`), et le
   * salon n'envoie aucune adresse au worker pour ses lancements (8 décembre
   * 2026, relance Wii). */
  identiteSocket: true,
  /** Le lancement du jeu en cours tel que le salon le dit à cette page
   * (`Room.lancement`, `{ par, sauvegarde }`, et `numero` d'un salon qui le
   * dit à la page de qui a lancé), ou `null`. */
  lancement: null,
  /** Le numéro que la préparation reprend, que le salon ne dit qu'à la page
   * de qui la prépare (`Room.numero_prepare`, 8 décembre 2026), ou `null`
   * pour ne pas l'écrire (un salon d'avant). */
  numeroPrepare: null,
  /** L'identifiant du lancement que le worker n'a pas démarré
   * (`Room.demarrage_rate`, 8 décembre 2026), ou `null` pour ne pas l'écrire. */
  demarrageRate: null,
  /** Combien de millisecondes la liste des sauvegardes met à répondre : une
   * page peut agir avant (relecture du 8 décembre 2026, défaut 2). */
  sauvegardesDelaiMs: 0,
};

export async function demarrerParcours({ port: demande, page, flux }) {
  // 0 : le système choisit ; `base` est écrit après l'écoute, avant toute
  // requête.
  verifierPort(demande);
  const PAGE = readFileSync(page);
  const empreinte = createHash("sha256").update(PAGE).digest("hex");
  const AUS = unitesDe(readFileSync(flux));
  const state = { ...DEPART };
  /** Les places, comme le worker les tient: 1 à 4, la socket qui la tient. */
  const places = new Map();
  const inputs = new Set();
  const lobbies = new Set();
  const videos = new Set();
  /** `droite` compte les trames de manette (13 octets, `encodePad`) dont le
   * stick x pousse à droite : une flèche arrivée au jeu. `adressesListes` :
   * les paramètres de chaque lecture de la liste des sauvegardes
   * (`?strict=1&numeros=1`). */
  const journal = { entrees: 0, suppressions: [], evenements: [], droite: 0, listes: 0, adressesListes: [] };

  let base = null;
  const tenues = () => {
    const prises = new Set([...places.keys()]);
    if (state.bo) prises.add(2);
    for (const n of Object.keys(state.occupes)) prises.add(Number(n));
    return prises;
  };
  const room = () => {
    const prises = tenues();
    const moi = [...places.keys()][0] ?? null;
    const siege = (n) => {
      if (state.bo && n === 2) return { port: 2, player: "Bo", held: true, claim: BO };
      if (state.occupes[n]) return { port: n, player: state.occupes[n], held: true, claim: null };
      if (places.has(n)) return { port: n, player: "Ami", held: true, claim: MOI };
      return { port: n, player: null, held: prises.has(n), claim: null };
    };
    const owner =
      state.chef === "moi"
        ? { name: "Ami", id: "a", moi: true, seat: moi }
        : state.chef === "bo"
          ? { name: "Bo", id: "b", moi: false, seat: state.bo ? 2 : null }
          : null;
    return {
      name: "salle 1",
      game: state.jeu === null ? null : BIBLIOTHEQUE[state.jeu],
      library: BIBLIOTHEQUE,
      seats: [1, 2, 3, 4].map(siege),
      owner,
      // `seat_pending` faux : le salon a fini de placer ces personnes. Le
      // banc l'omettait, et le schéma du salon lit un champ absent comme
      // « place à confirmer » (24 novembre 2026).
      people: [
        state.identiteSocket
          ? { name: "Ami", id: "a", moi: true, seat: moi, seat_pending: false }
          : { name: "Ami", id: null, moi: false, seat: moi, seat_pending: false },
        ...(state.bo ? [{ name: "Bo", id: "b", moi: false, seat: 2, seat_pending: false }] : []),
        ...state.autres,
      ],
      ask_lasts: 10,
      media_url: "",
      preparation: state.preparation,
      ...(state.partie ? { partie: state.partie } : {}),
      ...(state.lancement ? { lancement: state.lancement } : {}),
      ...(state.numeroPrepare === null ? {} : { numero_prepare: state.numeroPrepare }),
      ...(state.demarrageRate === null ? {} : { demarrage_rate: state.demarrageRate }),
    };
  };

  const json = (res, body, status = 200) => {
    const data = Buffer.from(JSON.stringify(body));
    res.writeHead(status, {
      "content-type": "application/json",
      "content-length": data.length,
      "cache-control": "no-store",
    });
    res.end(data);
  };
  const html = (res, corps) => {
    res.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-cache" });
    res.end(corps);
  };

  const server = createServer((req, res) => {
    const url = new URL(req.url, base);
    const path = url.pathname;
    if (path === "/api/salles/1" && req.method === "DELETE") {
      journal.suppressions.push(Date.now());
      res.writeHead(204);
      return res.end();
    }
    if (path === "/api/salles")
      return json(res, [
        { numero: 1, ouverte: true, redemarre: false, chemin: "/r/1/", jeu: room().game?.name ?? null },
      ]);
    if (path === "/api/me")
      return json(
        res,
        state.identite
          ? { name: "Ami", login: "ami@exemple.invalid", publishes: false }
          : { name: "", display: "", login: null, publishes: false },
      );
    if (path === "/api/room") return json(res, room());
    if (path === "/api/room/bindings") return json(res, { pads: {}, keys: {} });
    if (path === "/api/me/bindings") return json(res, { pads: {}, keys: {}, setups: {} });
    if (path === "/api/me/connection") return json(res, { kind: "direct" });
    if (path === "/api/me/sauvegardes") {
      journal.listes += 1;
      journal.adressesListes.push(url.search);
      if (state.sauvegardes === "muettes") return json(res, { detail: "le salon se tait" }, 503);
      if (state.sauvegardes === "sans-racine")
        return url.searchParams.get("strict") === "1"
          ? json(
              res,
              {
                detail:
                  "le salon ne lit pas le dossier des sauvegardes de: GameCube, Wii. La liste dirait « aucune sauvegarde » de jeux qui en ont une",
              },
              503,
            )
          : json(res, []);
      const numeros = url.searchParams.get("numeros") === "1";
      const repondre = (corps) =>
        state.sauvegardesDelaiMs > 0
          ? setTimeout(() => json(res, corps), state.sauvegardesDelaiMs)
          : json(res, corps);
      return repondre(
        state.sauvegardes
          .filter((une) => typeof une === "number" || numeros || une.numero === 1)
          .map((une) =>
            typeof une === "number"
              ? emplacement(BIBLIOTHEQUE[une], ECRITE)
              : emplacement(BIBLIOTHEQUE[une.jeu], une.ecrite === undefined ? ECRITE : une.ecrite, {
                  numero: une.numero,
                  nom: une.nom ?? null,
                }),
          ),
      );
    }
    if (path.startsWith("/api/")) return json(res, { detail: "inconnu" }, 404);
    if (path === "/r/1/formats") return json(res, { half: true });
    if (path === "/r/1/saves") return json(res, [true, true, true, true]);
    if (path === "/r/1") {
      res.writeHead(301, { location: "/r/1/" });
      return res.end();
    }
    if (path === "/r/1/") return html(res, PAGE);
    // L'accueil des salles, réduit à ce qu'un pilote lit: on y est arrivé.
    if (path === "/") return html(res, '<!doctype html><meta charset="utf-8"><title>accueil du banc</title><p id="accueil-du-banc">les salles</p>');
    res.writeHead(404, { "content-type": "text/plain" });
    res.end("absent");
  });

  const wss = new WebSocketServer({ noServer: true });
  server.on("upgrade", (req, socket, head) => {
    const url = new URL(req.url, base);
    wss.handleUpgrade(req, socket, head, (ws) => {
      ws.on("error", () => {});
      if (url.pathname === "/r/1/video") return video(ws);
      if (url.pathname === "/r/1/sound") return ws.close();
      if (url.pathname === "/r/1/input") return input(ws, url);
      if (url.pathname === "/socket.io/") return lobby(ws);
      ws.close();
    });
  });

  function video(ws) {
    videos.add(ws);
    let at = 0;
    const t0 = Date.now();
    let dernierTic = -1;
    const timer = setInterval(() => {
      if (ws.readyState !== 1 || state.fige) return;
      const tic = Math.floor((Date.now() - t0) / (1000 / 60));
      if (tic === dernierTic) return;
      dernierTic = tic;
      const header = Buffer.alloc(8);
      header.writeBigUInt64LE(BigInt(Math.round(tic * 16666.667) + 1_000_000));
      ws.send(Buffer.concat([header, AUS[at]]));
      at = (at + 1) % AUS.length;
    }, 4);
    ws.on("close", () => {
      clearInterval(timer);
      videos.delete(ws);
    });
  }

  /** Une socket d'entrée prend la première place libre, comme le worker, et la
   * rend en se fermant. Le message de salle dit la place et les places tenues.
   * `take=N` (une place précise, 24 novembre 2026) donne N quand ni Bo ni une
   * autre socket ne la tient ; le journal retient chaque `take` demandé. */
  function input(ws, url) {
    journal.entrees += 1;
    inputs.add(ws);
    const prises = tenues();
    const voulue = Number(url?.searchParams.get("take") ?? NaN);
    if (Number.isInteger(voulue) && voulue >= 1) journal.prises = [...(journal.prises ?? []), voulue];
    const libre =
      (voulue >= 1 && voulue <= 4 && !prises.has(voulue) ? voulue : null) ??
      [1, 2, 3, 4].find((n) => !prises.has(n)) ??
      0;
    if (libre) places.set(libre, ws);
    const jeu = state.jeu === null ? null : BIBLIOTHEQUE[state.jeu];
    if (jeu && PRO.has(jeu.console)) ws.send("format switch");
    const occupe = tenues();
    ws.send(
      Buffer.from([4, libre, libre && state.decide ? 1 : 0, 0, ...[1, 2, 3, 4].map((n) => (occupe.has(n) ? 1 : 0)), 0]),
    );
    ws.send(`seat ${MOI}`);
    ws.on("message", (m) => {
      const b = Buffer.from(m);
      if (b.length === 9 && b[0] === 0xe0) ws.send(b);
      if (b.length === 13 && b.readInt16LE(3) > 0) journal.droite += 1;
    });
    ws.on("close", () => {
      inputs.delete(ws);
      for (const [n, tenue] of places) if (tenue === ws) places.delete(n);
      pousser();
    });
    pousser();
  }

  function lobby(ws) {
    lobbies.add(ws);
    ws.send(
      "0" + JSON.stringify({ sid: `s${Math.random()}`, upgrades: [], pingInterval: 25000, pingTimeout: 20000, maxPayload: 1e6 }),
    );
    const ping = setInterval(() => ws.readyState === 1 && ws.send("2"), 25000);
    ws.on("message", (m) => {
      const text = String(m);
      if (text.startsWith("40")) {
        ws.send(`40{"sid":"n${Math.random()}"}`);
        ws.send(`42["room",${JSON.stringify(room())}]`);
      }
      const ack = /^42(\d+)(\[[\s\S]*\])$/.exec(text);
      if (ack) {
        let quoi = null;
        try {
          quoi = JSON.parse(ack[2]);
          journal.evenements.push({ a: Date.now(), quoi });
        } catch {
          // Une trame illisible n'est pas un geste de la page.
        }
        ws.send(`43${ack[1]}[{"ok":true,"port":null,"claim":null}]`);
        if (Array.isArray(quoi) && quoi[0] === "recover") reprise(ws, quoi[1]);
      }
    });
    ws.on("close", () => {
      clearInterval(ping);
      lobbies.delete(ws);
    });
  }

  /** La reprise d'une place, comme `api/ws/recovery.py` la dit à qui
   * demande : la place, les deux noms, 20 s pour répondre (`ANSWER_WITHIN`),
   * puis « Demande annulée. » à l'annulation. Bo répond quand `boRepond` le
   * dit, 300 ms après : « garde » envoie la raison du refus, « donne » un
   * reste à 0 sans raison avec `accepted`, comme le salon depuis le
   * 24 novembre 2026. */
  function reprise(ws, demande) {
    if (demande === null || typeof demande !== "object") return;
    const avis = (champs) =>
      ws.send(
        `42["recovery",${JSON.stringify({ id: "banc-reprise", from: "Ami", to: "Bo", asking: true, accepted: false, ...champs })}]`,
      );
    if (demande.action === "begin" && demande.port === 2 && state.bo) {
      avis({ port: 2, remaining: 20, reason: null });
      if (state.boRepond === "garde")
        setTimeout(() => avis({ port: 2, remaining: 0, reason: "Bo garde sa place 2." }), 300);
      else if (state.boRepond === "donne")
        setTimeout(() => avis({ port: 2, remaining: 0, reason: null, accepted: true }), 300);
    } else if (demande.action === "cancel" && demande.id === "banc-reprise")
      avis({ port: 2, remaining: 0, reason: "Demande annulée." });
  }

  function pousser() {
    for (const ws of lobbies) if (ws.readyState === 1) ws.send(`42["room",${JSON.stringify(room())}]`);
  }

  const port = await ecouter(server, demande);
  base = `http://127.0.0.1:${port}`;
  return {
    port,
    base,
    url: `${base}/r/1/`,
    empreinte,
    journal,
    /** Change la salle simulée, puis l'annonce aux pages ouvertes. */
    regler(changes) {
      Object.assign(state, changes);
      pousser();
    },
    reinitialiser() {
      Object.assign(state, DEPART);
      for (const ws of [...inputs, ...lobbies, ...videos]) ws.terminate();
      places.clear();
      journal.entrees = 0;
      journal.droite = 0;
      journal.suppressions.length = 0;
      journal.evenements.length = 0;
      journal.listes = 0;
      journal.adressesListes.length = 0;
    },
    /** Un avis de reprise tel que le salon l'envoie à la page, pour la voir
     * du côté de qui tient la place (`asking` faux). */
    avisDeReprise(avis) {
      for (const ws of lobbies) ws.send(`42["recovery",${JSON.stringify(avis)}]`);
    },
    /** Un démarrage annoncé par le salon, comme après un lancement. */
    annoncer(booting) {
      for (const ws of lobbies) ws.send(`42["booting",${JSON.stringify(booting)}]`);
    },
    /** Le worker redémarre sur le jeu annoncé : sa socket d'image tombe, la
     * page la rouvre et repeint, et l'écran de chargement s'en va. */
    redemarrer() {
      for (const ws of videos) ws.terminate();
    },
    fermer: () =>
      new Promise((fini) => {
        for (const ws of [...inputs, ...lobbies, ...videos]) ws.terminate();
        server.close(() => fini());
      }),
  };
}
