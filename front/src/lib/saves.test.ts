/**
 * Le panneau de lancement, et le défaut qu'il a caché deux jours.
 *
 * Le panneau croisait les emplacements avec les manettes et numérotait ses
 * entrées « 0-0 » à « 1-1 ». Quand la manette a déménagé dans les réglages, le
 * lecteur de choix est passé à `id === "1"`, vrai pour aucune des quatre. Tout
 * jeu Wii démarrait donc sur « partie neuve » quoi qu'on demande, sans rien
 * échouer: le jeu se lançait, simplement pas celui qu'on avait demandé.
 *
 * Ce fichier existe pour que les deux moitiés du choix ne puissent plus
 * diverger sans que quelque chose devienne rouge.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { AVANT, MELEE, NUMEROTEES, TENNIS, numerotee } from "../test/salon-numerote";
import { premierChoix } from "./menu";
import { MA_SAUVEGARDE, MES_SAUVEGARDES, NOUVELLE_PARTIE } from "./mots";
import {
  LISTE_DELAI_MS,
  MA_LISTE,
  NUMERO_UN,
  PERSONAL,
  PLAFOND,
  SLOTS,
  champsDuBegin,
  demandeLue,
  idDuChoix,
  launchPicks,
  nomDeLaSauvegarde,
  noteDeSauvegarde,
  numeroLu,
  padLabel,
  personnellesDuJeu,
  readMine,
  readUnlocked,
  type Demande,
  type Numerotee,
  type Personnelles,
} from "./saves";

/** Une identité connue, dont la liste dit une sauvegarde de ce jeu. */
const AVEC: Personnelles = { etat: "lues", sauvegardes: [{ derniereEcriture: null }] };

afterEach(() => vi.unstubAllGlobals());

it("lit un catalogue booléen frais et refuse une ancienne page HTML ou des codes de sauvegarde", async () => {
  const fetcher = vi.fn().mockResolvedValue(new Response("[false,true]"));
  vi.stubGlobal("fetch", fetcher);
  expect(await readUnlocked("/saves")).toEqual([false, true]);
  expect(fetcher).toHaveBeenCalledWith("/saves", { cache: "no-store" });
  for (const body of ["<html>old worker</html>", "[0,1]", '{"available":true}', "[true,null]"]) {
    fetcher.mockResolvedValue(new Response(body));
    await expect(readUnlocked("/saves")).rejects.toThrow();
  }
  fetcher.mockResolvedValue(new Response("[]", { status: 503 }));
  await expect(readUnlocked("/saves")).rejects.toThrow();
});

describe("le panneau de lancement", () => {
  it("ne propose tout débloqué que si le worker trouve un import disponible, et en dernier", () => {
    expect(launchPicks(AVEC, false).map((pick) => pick.id)).toEqual(["0", "2"]);
    expect(launchPicks(null, false).map((pick) => pick.id)).toEqual(["0"]);
    // « tout débloqué » en dernier depuis le 8 décembre 2026 (question 3
    // des sauvegardes multiples) : D83 le mettait avant « ma sauvegarde ».
    expect(launchPicks(AVEC, true).map((pick) => pick.id)).toEqual(["0", "2", "1"]);
    expect(launchPicks(null, true).map((pick) => pick.id)).toEqual(["0", "1"]);
    expect(demandeLue("1")).toEqual({ save: 1 });
    expect(demandeLue("0")).toEqual({ save: 0 });
    expect(demandeLue("2")).toEqual({ save: PERSONAL, numero: 1 });
  });

  it("propose une entrée par emplacement, et rien de plus", () => {
    // Comparé à SLOTS plutôt qu'à une liste écrite ici: une liste recopiée à la
    // main serait la même erreur, écrite deux fois.
    expect(launchPicks(AVEC, true)).toHaveLength(SLOTS.length);
  });

  it("ne propose la sauvegarde personnelle que si le salon sait qui tu es", () => {
    // Le worker ne peut pas nommer un dossier d'après quelqu'un qu'il ne
    // connaît pas: la proposer sans identité ferait cliquer sur un choix qui
    // retombe en silence sur la partie neuve.
    expect(launchPicks(AVEC).map((pick) => pick.id)).toContain(String(PERSONAL));
    expect(launchPicks().map((pick) => pick.id)).not.toContain(String(PERSONAL));
  });

  it("ne propose plus de manette, qui est un réglage et pas une décision de partie", () => {
    const said = launchPicks(AVEC)
      .map((pick) => `${pick.label} ${pick.hint}`)
      .join(" ");

    expect(said).not.toMatch(/manette|Wiimote|Nunchuk/i);
  });

  it("relit chacun de ses identifiants comme l'emplacement qu'il désigne", () => {
    // LE défaut, épinglé: « tout débloqué » doit rendre 1, pas 0. Un lecteur qui
    // se tromperait rendrait ici l'emplacement d'à côté.
    for (const pick of launchPicks(AVEC, true)) {
      const wanted = SLOTS.find((choice) => choice.label === pick.label);
      expect(demandeLue(pick.id)?.save, pick.label).toBe(wanted?.id);
    }
    // Et les deux entrées ne désignent pas le même emplacement, sinon un lecteur
    // qui rendrait toujours zéro passerait la boucle sur un panneau à une entrée.
    const seen = new Set(launchPicks(AVEC, true).map((pick) => demandeLue(pick.id)?.save));
    expect(seen.size).toBe(SLOTS.length);
  });

  it("ne lance rien sur un identifiant qu'il ne connaît pas", () => {
    // Le jumeau négatif, et la forme exacte du défaut: l'ancien lecteur repliait
    // tout inconnu sur zéro, donc « 1-1 » lançait une partie neuve en silence.
    expect(demandeLue("1-1")).toBeNull();
    expect(demandeLue("")).toBeNull();
    // Deux est l'emplacement personnel depuis le 12 septembre 2026: l'inconnu
    // commence après lui, et cet essai a signalé le changement.
    expect(demandeLue("3")).toBeNull();
  });
});

it("ne nomme jamais la GameCube pour un appareil qu'elle ne connaît pas", () => {
  // Le code 4 est la manette Pro, le seul appareil des salles Switch, Switch 2
  // et Xbox 360 (consoles.json). L'ancien repli l'appelait « manette GameCube »
  // (audit du 22 novembre 2026). La première correction disait « appareil 4
  // inconnu », un message de panne sur le chemin normal : la préparation d'un
  // jeu Switch l'affichait pour chaque joueur prêt (revue du même jour).
  expect(padLabel(4)).toBe("manette Pro");
  expect(padLabel(4)).not.toMatch(/GameCube|inconnu/);
  // Le jumeau: un code que personne ne présente reste inconnu, et le dit.
  expect(padLabel(7)).toBe("appareil 7 inconnu");
  // Et les quatre codes Wii gardent leur nom.
  expect(padLabel(0)).toBe("manette GameCube");
  expect(padLabel(3)).toBe("Wiimote seule");
});

/** Un numéro lu, et les lignes numérotées attendues d'un jeu. */
const n = (x: number) => numeroLu(x)!;
const miennes = (
  sauvegardes: readonly Numerotee[],
): Extract<Personnelles, { etat: "numerotees" }> => ({ etat: "numerotees", sauvegardes });
const une = (numero: number, nom: string, quand: string | null = null): Numerotee => ({
  numero: n(numero),
  nom,
  derniereEcriture: quand,
});

describe("« ma sauvegarde » d'après la liste du salon (ADR D83)", () => {
  /** Le 7 décembre 2026 à 10 h, à l'heure de l'appareil. */
  const MAINTENANT = new Date(2026, 11, 7, 10, 0);
  const hierSoir = new Date(2026, 11, 6, 21, 30).toISOString();
  const lue = (quand: string | null): Personnelles => ({
    etat: "lues",
    sauvegardes: [{ derniereEcriture: quand }],
  });
  /** La réponse du salon sous ses deux formes : celle d'un salon d'avant les
   * numéros (ADR D83), puis la VRAIE réponse d'aujourd'hui, numérotée. La
   * page relie les deux par la même règle (`ranger`). */
  const DEUX_FORMES = [
    ["un salon d'avant", AVANT, "lues"],
    ["le salon qui numérote", NUMEROTEES, "numerotees"],
  ] as const;
  const ligne = (perso: Personnelles | null) =>
    launchPicks(perso, false, MAINTENANT).find((pick) => pick.id === String(PERSONAL));

  it("avec une sauvegarde de ce jeu : choisissable, et sa note dit quand elle a été écrite", () => {
    expect(ligne(lue(hierSoir))).toEqual({
      id: "2",
      label: "ma sauvegarde",
      hint: "ta progression, écrite hier soir",
    });
    expect(noteDeSauvegarde({ derniereEcriture: hierSoir }, MAINTENANT)).toBe(
      MA_SAUVEGARDE.ecrite("hier soir"),
    );
  });

  it("le jumeau de la date : un dossier vide, une date à venir ou illisible se disent sans mentir", () => {
    expect(ligne(lue(null))?.hint).toBe(MA_SAUVEGARDE.vide);
    expect(ligne(lue(null))?.disabled).toBeUndefined();
    // L'horloge de l'appareil en retard : la date se dit par son jour.
    const demain = new Date(2026, 11, 9, 12, 0).toISOString();
    expect(ligne(lue(demain))?.hint).toBe(MA_SAUVEGARDE.ecrite("le 9 décembre"));
    expect(ligne(lue("pas une date"))?.hint).toBe(MA_SAUVEGARDE.sansDate);
  });

  it("sans sauvegarde de ce jeu : la ligne reste, grisée, et dit pourquoi", () => {
    const vide: Personnelles = { etat: "lues", sauvegardes: [] };
    expect(ligne(vide)).toEqual({
      id: "2",
      label: "ma sauvegarde",
      hint: MA_SAUVEGARDE.aucune,
      disabled: true,
    });
    expect(MA_SAUVEGARDE.aucune).toBe(
      "pas encore de sauvegarde de ce jeu : « nouvelle partie » la crée",
    );
    // Le jumeau : « nouvelle partie » reste choisissable à côté.
    expect(launchPicks(vide, false, MAINTENANT)[0]).toMatchObject({ id: "0" });
    expect(launchPicks(vide, false, MAINTENANT)[0]?.disabled).toBeUndefined();
  });

  it("liste muette ou jeu sans clé : la ligne n'est pas proposée ; en lecture, elle attend sans rien promettre", () => {
    expect(launchPicks({ etat: "muettes" }, true, MAINTENANT).map((p) => p.id)).toEqual(["0", "1"]);
    expect(launchPicks({ etat: "sansCle" }, true, MAINTENANT).map((p) => p.id)).toEqual(["0", "1"]);
    // Le jumeau : pendant la lecture, la ligne est là, sans date ni refus,
    // et sans la promesse d'une progression qu'on ne sait pas encore
    // (relecture du 7 décembre 2026).
    expect(ligne({ etat: "lecture" })).toEqual({
      id: "2",
      label: "ma sauvegarde",
      hint: MA_SAUVEGARDE.lecture,
    });
    expect(MA_SAUVEGARDE.lecture).toBe("on regarde si tu as une sauvegarde de ce jeu");
  });

  it("« nouvelle partie » ne dit « la précédente » que si la liste en dit une", () => {
    const neuve = (perso: Personnelles | null) => launchPicks(perso, false, MAINTENANT)[0]?.hint;
    expect(neuve(lue(hierSoir))).toBe(NOUVELLE_PARTIE.gardee);
    expect(NOUVELLE_PARTIE.gardee).toBe(
      "nouvelle partie pour ton compte ; la précédente reste conservée",
    );
    // Les jumeaux : aucune sauvegarde de ce jeu, rien à garder ; une liste
    // qui ne dit rien de ce jeu, le conditionnel.
    expect(neuve({ etat: "lues", sauvegardes: [] })).toBe(NOUVELLE_PARTIE.premiere);
    for (const etat of ["lecture", "muettes", "sansCle"] as const)
      expect(neuve({ etat }), etat).toBe(NOUVELLE_PARTIE.peutEtre);
    expect(NOUVELLE_PARTIE.peutEtre).not.toMatch(/la précédente/);
    expect(NOUVELLE_PARTIE.premiere).not.toMatch(/précédente|conservée/);
  });

  it("sans identité, rien ne change", () => {
    expect(launchPicks(null, false, MAINTENANT)).toEqual([
      { id: "0", label: "nouvelle partie", hint: SLOTS[0].note },
    ]);
  });

  /** Une réponse du salon, servie à `readMine`. */
  const servir = (corps: unknown, status = 200) => {
    const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify(corps), { status }));
    vi.stubGlobal("fetch", fetcher);
    return fetcher;
  };

  it("relie chaque sauvegarde de la VRAIE réponse du salon à ses jeux, par leur clé", async () => {
    // `emplacements-salon.json` est écrit par le salon lui-même
    // (`control/tests/api/test_profil.py`, `test_la_page_lit_la_reponse_du_vrai_salon`),
    // numéroté depuis le 8 décembre 2026 (sauvegardes multiples).
    const fetcher = servir(NUMEROTEES);
    const mes = await readMine();
    // La liste stricte : le salon refuse une liste qu'il sait incomplète.
    expect(new URL(MA_LISTE, "http://salle.invalid").searchParams.get("strict")).toBe("1");
    expect(fetcher).toHaveBeenCalledWith(MA_LISTE, expect.objectContaining({ cache: "no-store" }));
    // Un titre Switch en deux formats : le worker reprend le même dossier,
    // donc les mêmes sauvegardes.
    const tennis = miennes([
      une(3, "Run 100 %", "2026-12-07T20:00:00Z"),
      une(1, "Sauvegarde 1", "2026-12-06T20:00:00Z"),
    ]);
    expect(personnellesDuJeu(mes, "Tennis.nsp", "switch")).toEqual(tennis);
    expect(personnellesDuJeu(mes, "Tennis.xci", "switch")).toEqual(tennis);
    // Le n°1 de Melee existe, vide.
    expect(personnellesDuJeu(mes, "Melee.iso", "gc")).toEqual(
      miennes([une(2, "Sauvegarde 2", "2026-12-03T20:00:00Z"), une(1, "Sauvegarde 1")]),
    );
    // Le jumeau : un AUTRE jeu, alors que d'autres en ont une.
    expect(personnellesDuJeu(mes, "Smash.xci", "switch")).toEqual(miennes([]));
    // La sauvegarde non reliée ne compte pour aucun jeu.
    expect(mes.etat === "numerotees" && [...mes.parCle.keys()].sort()).toEqual([
      "Game.iso",
      "Mario Party.iso",
      "Melee.iso",
      "Tennis.nsp",
      "Tennis.xci",
      "mario party.iso",
    ]);
  });

  it("le jumeau : la même réponse, d'un salon d'avant, se relie en une sauvegarde par jeu", async () => {
    servir(AVANT);
    const mes = await readMine();
    const date = "2026-12-06T20:00:00Z";
    expect(personnellesDuJeu(mes, "Tennis.nsp", "switch")).toEqual(lue(date));
    expect(personnellesDuJeu(mes, "Tennis.xci", "switch")).toEqual(lue(date));
    expect(personnellesDuJeu(mes, "Melee.iso", "gc")).toEqual(lue(null));
    expect(personnellesDuJeu(mes, "Smash.xci", "switch")).toEqual({
      etat: "lues",
      sauvegardes: [],
    });
    expect(mes.etat === "lues" && [...mes.parCle.keys()].sort()).toEqual([
      "Game.iso",
      "Mario Party.iso",
      "Melee.iso",
      "Tennis.nsp",
      "Tennis.xci",
      "mario party.iso",
    ]);
  });

  it("relie par la clé ET la console : un « Game.iso » GameCube d'avant n'est pas le disque PS2", async () => {
    // Le cas de la relecture du 7 décembre 2026 : le journal a vu « Game.iso »
    // GameCube, le catalogue l'inscrit aujourd'hui PS2. La sauvegarde Dolphin
    // porte « Game.iso » dans ses `cles` ; le worker la reprendrait pour un
    // disque GameCube ou Wii de ce nom, jamais pour le disque PS2, et le salon
    // refuserait la reprise PS2 (`presence` : absente).
    const date = "2026-12-05T20:00:00Z";
    servir(AVANT);
    let mes = await readMine();
    expect(personnellesDuJeu(mes, "Game.iso", "ps2")).toEqual({ etat: "lues", sauvegardes: [] });
    // Le jumeau : la même clé sur une console Dolphin la retrouve.
    expect(personnellesDuJeu(mes, "Game.iso", "gc")).toEqual(lue(date));
    // La même règle sur la réponse numérotée.
    servir(NUMEROTEES);
    mes = await readMine();
    expect(personnellesDuJeu(mes, "Game.iso", "ps2")).toEqual(miennes([]));
    expect(personnellesDuJeu(mes, "Game.iso", "gc")).toEqual(
      miennes([une(1, "Sauvegarde 1", date)]),
    );
  });

  it("la GameCube et la Wii partagent le dossier Dolphin : une sauvegarde dite Wii vaut pour le disque GameCube", async () => {
    // Deux fichiers qui se nettoient pareil mènent au même dossier ; le salon
    // dit la console du dernier lu (Wii). Comparer les codes de console
    // aurait dit « aucune » au disque GameCube, qui a cette sauvegarde.
    const date = "2026-12-04T20:00:00Z";
    servir(AVANT);
    let mes = await readMine();
    expect(personnellesDuJeu(mes, "Mario Party.iso", "gc")).toEqual(lue(date));
    expect(personnellesDuJeu(mes, "mario party.iso", "wii")).toEqual(lue(date));
    // Le jumeau : pas une console d'adaptateur, qui a sa propre racine.
    expect(personnellesDuJeu(mes, "Tennis.xci", "switch2")).toEqual({
      etat: "lues",
      sauvegardes: [],
    });
    // La même règle sur la réponse numérotée.
    servir(NUMEROTEES);
    mes = await readMine();
    const mario = miennes([une(1, "Sauvegarde 1", date)]);
    expect(personnellesDuJeu(mes, "Mario Party.iso", "gc")).toEqual(mario);
    expect(personnellesDuJeu(mes, "mario party.iso", "wii")).toEqual(mario);
    expect(personnellesDuJeu(mes, "Tennis.xci", "switch2")).toEqual(miennes([]));
  });

  it("un salon d'avant, sans `cles`, relie par `cle` seule", async () => {
    servir(AVANT.map(({ cles: _cles, ...reste }) => reste));
    const mes = await readMine();
    expect(personnellesDuJeu(mes, "Tennis.xci", "switch")).toEqual(lue("2026-12-06T20:00:00Z"));
    expect(personnellesDuJeu(mes, "Tennis.nsp", "switch")).toEqual({
      etat: "lues",
      sauvegardes: [],
    });
  });

  it("le salon dit qu'il ne lit pas une console : la liste est muette, pas vide", async () => {
    // La réponse de la liste stricte quand le salon ne lit pas la racine
    // Switch (`control/tests/api/test_profil.py`). Lue vide, elle aurait
    // grisé « ma sauvegarde » d'un jeu Switch qui en a une.
    servir(
      {
        detail:
          "le salon ne lit pas le dossier des sauvegardes de: Switch. La liste dirait « aucune sauvegarde » de jeux qui en ont une",
      },
      503,
    );
    const mes = await readMine();
    expect(mes).toEqual({ etat: "muettes" });
    expect(personnellesDuJeu(mes, "Tennis.xci", "switch")).toEqual({ etat: "muettes" });
  });

  it("une liste qui ne répond pas, ou pas comme une liste, est muette en entier", async () => {
    for (const [corps, status] of [
      [NUMEROTEES, 401],
      [NUMEROTEES, 502],
      [{ detail: "inconnu" }, 200],
      [[...AVANT, { cle: 3, sauvegarde: { derniere_ecriture: null } }], 200],
      [[...NUMEROTEES, { cle: 3, sauvegarde: { derniere_ecriture: null } }], 200],
      [[{ cle: "a.iso" }], 200],
      [[{ cle: "a.iso", cles: [1], sauvegarde: { derniere_ecriture: null } }], 200],
      // Sans la console, la page ne sait pas à quel dossier la relier.
      [[{ cle: "a.iso", cles: ["a.iso"], sauvegarde: { derniere_ecriture: null } }], 200],
      [
        [{ cle: "a.iso", console: { label: "GameCube" }, sauvegarde: { derniere_ecriture: null } }],
        200,
      ],
    ] as const) {
      servir(corps, status);
      expect(await readMine(), JSON.stringify(corps).slice(0, 60)).toEqual({ etat: "muettes" });
    }
    // Une salle servie sans salon : sa page HTML, à la place de la liste.
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("<!doctype html>")));
    expect(await readMine()).toEqual({ etat: "muettes" });
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("réseau")));
    expect(await readMine()).toEqual({ etat: "muettes" });
  });

  it("un jeu sans clé ne se relie à rien, et c'est sa raison, pas une liste muette", async () => {
    for (const [forme, corps, etat] of DEUX_FORMES) {
      servir(corps);
      const mes = await readMine();
      expect(mes.etat, forme).toBe(etat);
      expect(personnellesDuJeu(mes, null, "gc"), forme).toEqual({ etat: "sansCle" });
      expect(personnellesDuJeu(mes, undefined, "switch"), forme).toEqual({ etat: "sansCle" });
    }
  });

  it("une liste qui ne répond pas à temps devient muette, pas avant", async () => {
    vi.useFakeTimers();
    try {
      vi.stubGlobal(
        "fetch",
        vi.fn(
          (_url: string, init: RequestInit) =>
            new Promise((_ok, non) =>
              init.signal?.addEventListener("abort", () => non(new DOMException("borne"))),
            ),
        ),
      );
      let lu: unknown = null;
      void readMine().then((mes) => (lu = mes));
      await vi.advanceTimersByTimeAsync(LISTE_DELAI_MS - 1);
      expect(lu).toBeNull();
      await vi.advanceTimersByTimeAsync(1);
      expect(lu).toEqual({ etat: "muettes" });
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("les sauvegardes numérotées (sauvegardes multiples, 8 décembre 2026)", () => {
  /** Le 8 décembre 2026 à 10 h, à l'heure de l'appareil. */
  const MAINTENANT = new Date(2026, 11, 8, 10, 0);
  const servir = (corps: unknown, status = 200) => {
    const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify(corps), { status }));
    vi.stubGlobal("fetch", fetcher);
    return fetcher;
  };

  it("lit l'adresse avec `numeros=1` : sans lui, le salon ne rend que les n°1", async () => {
    // Le salon nouveau, lu sans `numeros`, rend une liste de n°1 seulement
    // (§3.1) : la fiche lirait « Sauvegarde 1 » seule d'un jeu qui en a trois.
    expect(MA_LISTE).toBe("/api/me/sauvegardes?strict=1&numeros=1");
    const adresse = new URL(MA_LISTE, "http://salle.invalid");
    expect(adresse.searchParams.get("numeros")).toBe("1");
    expect(adresse.searchParams.get("strict")).toBe("1");
    const fetcher = servir(NUMEROTEES);
    await readMine();
    expect(fetcher).toHaveBeenCalledWith(MA_LISTE, expect.objectContaining({ cache: "no-store" }));
  });

  it("une liste qui porte des numéros se lit numérotée, dans l'ordre du salon", async () => {
    servir(NUMEROTEES);
    const mes = await readMine();
    expect(mes.etat).toBe("numerotees");
    // Les deux clés de Tennis, un seul dossier : les mêmes lignes.
    for (const cle of ["Tennis.xci", "Tennis.nsp"])
      expect(personnellesDuJeu(mes, cle, "switch")).toEqual(
        miennes([
          une(3, "Run 100 %", "2026-12-07T20:00:00Z"),
          une(1, "Sauvegarde 1", "2026-12-06T20:00:00Z"),
        ]),
      );
    // Melee : le n°2 écrit, puis le n°1 encore vide, rangé en dernier.
    expect(personnellesDuJeu(mes, "Melee.iso", "gc")).toEqual(
      miennes([une(2, "Sauvegarde 2", "2026-12-03T20:00:00Z"), une(1, "Sauvegarde 1")]),
    );
    // Le jumeau : un jeu sans sauvegarde, la liste numérotée vide pour lui.
    expect(personnellesDuJeu(mes, "Smash.xci", "switch")).toEqual(miennes([]));
    expect(nomDeLaSauvegarde(mes, "Tennis.nsp", "switch", n(3))).toBe("Run 100 %");
    expect(nomDeLaSauvegarde(mes, "Tennis.nsp", "switch", n(2))).toBeNull();
  });

  it("le jumeau : une liste sans numéro reste une liste d'avant (ADR D83)", async () => {
    servir(AVANT);
    const mes = await readMine();
    expect(mes.etat).toBe("lues");
    expect(personnellesDuJeu(mes, "Tennis.xci", "switch")).toEqual({
      etat: "lues",
      sauvegardes: [{ derniereEcriture: "2026-12-06T20:00:00Z" }],
    });
    // Rien ne se nomme d'après une liste qui ne numérote pas.
    expect(nomDeLaSauvegarde(mes, "Tennis.xci", "switch", NUMERO_UN)).toBeNull();
  });

  it("une liste mêlée, avec et sans numéros, est muette en entier", async () => {
    // Elle ne dit pas si « ma sauvegarde » reprend le n°1 ou une autre
    // (contrats §3.10).
    for (const melee of [
      [...NUMEROTEES, MELEE],
      [TENNIS, ...NUMEROTEES],
    ]) {
      servir(melee);
      expect(await readMine()).toEqual({ etat: "muettes" });
    }
  });

  it("une entrée numérotée mal formée rend la liste muette", async () => {
    const bonne = numerotee(TENNIS, 3, "Run 100 %");
    const { nom_par_defaut: _defaut, ...sansDefaut } = bonne;
    const { id: _id, ...sansId } = bonne;
    const { nom: _nom, ...sansNom } = bonne;
    const fautes: [string, unknown][] = [
      ["numéro 0", { ...bonne, numero: 0 }],
      ["numéro 100", { ...bonne, numero: 100 }],
      ["numéro 2,5", { ...bonne, numero: 2.5 }],
      ["numéro en texte", { ...bonne, numero: "3" }],
      ["numéro booléen", { ...bonne, numero: true }],
      ["numéro nul", { ...bonne, numero: null }],
      ["sans nom par défaut", sansDefaut],
      ["sans id", sansId],
      ["sans nom", sansNom],
      ["nom vide", { ...bonne, nom: "" }],
      ["nom par défaut vide", { ...bonne, nom_par_defaut: "" }],
      ["id en capitales", { ...bonne, id: "00000000000000AB" }],
      ["id de 15 chiffres", { ...bonne, id: "000000000000003" }],
      ["nom qui n'est pas un texte", { ...bonne, nom: 3 }],
    ];
    for (const [quoi, entree] of fautes) {
      servir([entree]);
      expect(await readMine(), quoi).toEqual({ etat: "muettes" });
    }
    // Le jumeau : la même entrée bien formée se lit.
    servir([bonne]);
    expect((await readMine()).etat).toBe("numerotees");
    // Et un nom nul se lit, sous son nom par défaut.
    servir([numerotee(TENNIS, 3, null)]);
    expect(personnellesDuJeu(await readMine(), "Tennis.xci", "switch")).toEqual(
      miennes([une(3, "Sauvegarde 3", "2026-12-06T20:00:00Z")]),
    );
  });

  it("deux entrées d'un même dossier au même numéro rendent la liste muette", async () => {
    servir([numerotee(TENNIS, 3, "A"), numerotee(TENNIS, 3, "B")]);
    expect(await readMine()).toEqual({ etat: "muettes" });
    // Le jumeau : le même numéro pour deux jeux, ou pour deux dossiers
    // d'une même clé (une Switch et une PS4 nommées pareil), se lit.
    servir([
      numerotee(TENNIS, 3, "A"),
      numerotee(MELEE, 3, "B"),
      { ...numerotee(TENNIS, 3, "C"), console: { ...TENNIS.console, code: "ps4" } },
    ]);
    expect((await readMine()).etat).toBe("numerotees");
  });

  it("la fiche : « nouvelle partie », tes sauvegardes de la plus récente à la plus ancienne, puis « tout débloqué »", () => {
    const tennis = miennes([
      une(3, "Run 100 %", new Date(2026, 11, 7, 21, 30).toISOString()),
      une(1, "Sauvegarde 1", new Date(2026, 10, 28, 15, 0).toISOString()),
    ]);
    expect(launchPicks(tennis, true, MAINTENANT)).toEqual([
      { id: "0", label: "nouvelle partie", hint: MES_SAUVEGARDES.enPlus },
      { id: "2-3", label: "Run 100 %", hint: MES_SAUVEGARDES.ecrite("hier soir") },
      { id: "2", label: "Sauvegarde 1", hint: MES_SAUVEGARDES.ecrite("le 28 novembre") },
      { id: "1", label: "tout débloqué", hint: SLOTS[1].note },
    ]);
    expect(MES_SAUVEGARDES.enPlus).toBe(
      "nouvelle partie pour ton compte : une sauvegarde de plus, les autres restent",
    );
    // Chaque identifiant désigne la sauvegarde de sa ligne.
    expect(launchPicks(tennis, true, MAINTENANT).map((pick) => demandeLue(pick.id))).toEqual([
      { save: 0 },
      { save: 2, numero: 3 },
      { save: 2, numero: 1 },
      { save: 1 },
    ]);
    // L'ordre est celui du salon : la page ne le refait pas.
    const inverse = miennes([...tennis.sauvegardes].reverse());
    expect(launchPicks(inverse, false, MAINTENANT).map((pick) => pick.id)).toEqual([
      "0",
      "2",
      "2-3",
    ]);
  });

  it("une sauvegarde vide ou sans date lisible le dit, sans « ta progression »", () => {
    const lignes = launchPicks(
      miennes([une(2, "Sauvegarde 2"), une(1, "Sauvegarde 1", "pas une date")]),
      false,
      MAINTENANT,
    );
    expect(lignes.map((l) => l.hint)).toEqual([
      MES_SAUVEGARDES.enPlus,
      MES_SAUVEGARDES.vide,
      MES_SAUVEGARDES.sansDate,
    ]);
  });

  it("au plafond de 5, « nouvelle partie » reste à sa place, grisée, et dit pourquoi", () => {
    expect(PLAFOND).toBe(5);
    const cinq = miennes([5, 4, 3, 2, 1].map((k) => une(k, `Sauvegarde ${k}`)));
    const lignes = launchPicks(cinq, true, MAINTENANT);
    expect(lignes[0]).toEqual({
      id: "0",
      label: "nouvelle partie",
      hint: "tu as déjà 5 sauvegardes de ce jeu : reprends-en une",
      disabled: true,
    });
    expect(lignes.map((l) => l.id)).toEqual(["0", "2-5", "2-4", "2-3", "2-2", "2", "1"]);
    // Le curseur part sur la première ligne qui se coche : la plus récente.
    const fiche = { consequence: "", agir: "", annuler: "", onAgir: () => {}, choix: lignes };
    expect(premierChoix(fiche)).toBe("2-5");
    // Au-delà (une sauvegarde rangée à la main revenue), le compte se dit.
    const six = miennes([6, 5, 4, 3, 2, 1].map((k) => une(k, `Sauvegarde ${k}`)));
    expect(launchPicks(six, false, MAINTENANT)[0]).toMatchObject({
      disabled: true,
      hint: MES_SAUVEGARDES.plafond(6),
    });
  });

  it("le jumeau : à 4, « nouvelle partie » reste choisissable", () => {
    const quatre = miennes([4, 3, 2, 1].map((k) => une(k, `Sauvegarde ${k}`)));
    const [neuve] = launchPicks(quatre, false, MAINTENANT);
    expect(neuve).toEqual({ id: "0", label: "nouvelle partie", hint: MES_SAUVEGARDES.enPlus });
    const fiche = { consequence: "", agir: "", annuler: "", onAgir: () => {}, choix: [neuve!] };
    expect(premierChoix(fiche)).toBe("0");
  });

  it("aucune sauvegarde de ce jeu : la même fiche qu'un salon d'avant", () => {
    // Une liste vide ne dit rien du salon (contrats §3.10, §5.1 cas 2).
    for (const unlocked of [false, true])
      expect(launchPicks(miennes([]), unlocked, MAINTENANT)).toEqual(
        launchPicks({ etat: "lues", sauvegardes: [] }, unlocked, MAINTENANT),
      );
    expect(launchPicks(miennes([]), true, MAINTENANT)).toEqual([
      { id: "0", label: "nouvelle partie", hint: NOUVELLE_PARTIE.premiere },
      { id: "2", label: "ma sauvegarde", hint: MA_SAUVEGARDE.aucune, disabled: true },
      { id: "1", label: "tout débloqué", hint: SLOTS[1].note },
    ]);
  });

  it("face à un salon d'avant, la fiche de D83, et « tout débloqué » en dernier", () => {
    const avant: Personnelles = {
      etat: "lues",
      sauvegardes: [{ derniereEcriture: new Date(2026, 11, 7, 21, 30).toISOString() }],
    };
    expect(launchPicks(avant, true, MAINTENANT)).toEqual([
      { id: "0", label: "nouvelle partie", hint: NOUVELLE_PARTIE.gardee },
      { id: "2", label: "ma sauvegarde", hint: MA_SAUVEGARDE.ecrite("hier soir") },
      { id: "1", label: "tout débloqué", hint: SLOTS[1].note },
    ]);
  });

  it("une demande n'a qu'une écriture, et le n°1 part sans numéro", () => {
    const demandes: [Demande, string][] = [
      [{ save: 0 }, "0"],
      [{ save: 1 }, "1"],
      [{ save: 2, numero: NUMERO_UN }, "2"],
      [{ save: 2, numero: n(2) }, "2-2"],
      [{ save: 2, numero: n(10) }, "2-10"],
      [{ save: 2, numero: n(99) }, "2-99"],
    ];
    for (const [demande, id] of demandes) {
      expect(idDuChoix(demande)).toBe(id);
      expect(demandeLue(id)).toEqual(demande);
    }
    expect(champsDuBegin({ save: 2, numero: NUMERO_UN })).toEqual({ save: 2 });
    expect(champsDuBegin({ save: 2, numero: NUMERO_UN })).not.toHaveProperty("numero");
    expect(champsDuBegin({ save: 0 })).toEqual({ save: 0 });
    expect(champsDuBegin({ save: 1 })).toEqual({ save: 1 });
    // Le jumeau : de 2 à 99, le numéro part.
    expect(champsDuBegin({ save: 2, numero: n(3) })).toEqual({ save: 2, numero: 3 });
    expect(champsDuBegin({ save: 2, numero: n(99) })).toEqual({ save: 2, numero: 99 });
  });

  it("refuse tout identifiant hors de la grammaire, sans repli", () => {
    // La liste du §2.1, et `0-<n>`, que la page n'écrit jamais : le salon
    // choisit le numéro d'une nouvelle partie.
    for (const id of [
      "",
      "3",
      "9",
      "00",
      "01",
      "02",
      "+2",
      "-2",
      " 2",
      "2 ",
      "2\n",
      "2-",
      "-3",
      "2-0",
      "2-1",
      "0-1",
      "0-2",
      "0-99",
      "1-1",
      "1-2",
      "1-3",
      "2-07",
      "2-100",
      "2-+3",
      "2--3",
      "2-3-4",
      "2-x",
      "2-3 ",
      "٢",
      "2-٣",
      "2−3",
      "2_3",
      "2.0",
      "1-1",
    ])
      expect(demandeLue(id), JSON.stringify(id)).toBeNull();
  });

  it("un numéro va de 1 à 99, entier, et un booléen n'en est pas un", () => {
    for (const bon of [1, 2, 9, 10, 42, 99]) expect(numeroLu(bon)).toBe(bon);
    for (const mauvais of [0, 100, -1, 2.5, Number.NaN, true, "3", null, undefined, [3]])
      expect(numeroLu(mauvais), String(mauvais)).toBeNull();
  });
});
