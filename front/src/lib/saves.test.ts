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

import emplacements from "../test/emplacements-salon.json";
import { MA_SAUVEGARDE, NOUVELLE_PARTIE } from "./mots";
import {
  LISTE_DELAI_MS,
  MA_LISTE,
  PERSONAL,
  SLOTS,
  launchPicks,
  noteDeSauvegarde,
  padLabel,
  personnellesDuJeu,
  readMine,
  readUnlocked,
  slotFromPick,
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
  it("ne propose tout débloqué que si le worker trouve un import disponible", () => {
    expect(launchPicks(AVEC, false).map((pick) => pick.id)).toEqual(["0", "2"]);
    expect(launchPicks(null, false).map((pick) => pick.id)).toEqual(["0"]);
    expect(launchPicks(AVEC, true).map((pick) => pick.id)).toEqual(["0", "1", "2"]);
    expect(launchPicks(null, true).map((pick) => pick.id)).toEqual(["0", "1"]);
    expect(slotFromPick("1", false)).toBeNull();
    expect(slotFromPick("1", true)).toBe(1);
    expect(slotFromPick("0", false)).toBe(0);
    expect(slotFromPick("2", false)).toBe(PERSONAL);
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
      expect(slotFromPick(pick.id, true), pick.label).toBe(wanted?.id);
    }
    // Et les deux entrées ne désignent pas le même emplacement, sinon un lecteur
    // qui rendrait toujours zéro passerait la boucle sur un panneau à une entrée.
    const seen = new Set(launchPicks(AVEC, true).map((pick) => slotFromPick(pick.id, true)));
    expect(seen.size).toBe(SLOTS.length);
  });

  it("ne lance rien sur un identifiant qu'il ne connaît pas", () => {
    // Le jumeau négatif, et la forme exacte du défaut: l'ancien lecteur repliait
    // tout inconnu sur zéro, donc « 1-1 » lançait une partie neuve en silence.
    expect(slotFromPick("1-1")).toBeNull();
    expect(slotFromPick("")).toBeNull();
    // Deux est l'emplacement personnel depuis le 12 septembre 2026: l'inconnu
    // commence après lui, et cet essai a signalé le changement.
    expect(slotFromPick("3")).toBeNull();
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

describe("« ma sauvegarde » d'après la liste du salon (ADR D83)", () => {
  /** Le 7 décembre 2026 à 10 h, à l'heure de l'appareil. */
  const MAINTENANT = new Date(2026, 11, 7, 10, 0);
  const hierSoir = new Date(2026, 11, 6, 21, 30).toISOString();
  const lue = (quand: string | null): Personnelles => ({
    etat: "lues",
    sauvegardes: [{ derniereEcriture: quand }],
  });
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
    // (`control/tests/api/test_profil.py`, `test_la_page_lit_la_reponse_du_vrai_salon`).
    const fetcher = servir(emplacements);
    const mes = await readMine();
    // La liste stricte : le salon refuse une liste qu'il sait incomplète.
    expect(MA_LISTE).toBe("/api/me/sauvegardes?strict=1");
    expect(fetcher).toHaveBeenCalledWith(
      "/api/me/sauvegardes?strict=1",
      expect.objectContaining({ cache: "no-store" }),
    );
    const date = "2026-12-06T20:00:00Z";
    // Un titre Switch en deux formats : le worker reprend le même dossier.
    expect(personnellesDuJeu(mes, "Tennis.nsp", "switch")).toEqual(lue(date));
    expect(personnellesDuJeu(mes, "Tennis.xci", "switch")).toEqual(lue(date));
    // Le dossier existe, vide.
    expect(personnellesDuJeu(mes, "Melee.iso", "gc")).toEqual(lue(null));
    // Le jumeau : un AUTRE jeu, alors que d'autres en ont une.
    expect(personnellesDuJeu(mes, "Smash.xci", "switch")).toEqual({
      etat: "lues",
      sauvegardes: [],
    });
    // La sauvegarde non reliée ne compte pour aucun jeu.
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
    servir(emplacements);
    const mes = await readMine();
    expect(personnellesDuJeu(mes, "Game.iso", "ps2")).toEqual({ etat: "lues", sauvegardes: [] });
    // Le jumeau : la même clé sur une console Dolphin la retrouve.
    expect(personnellesDuJeu(mes, "Game.iso", "gc")).toEqual(lue("2026-12-05T20:00:00Z"));
  });

  it("la GameCube et la Wii partagent le dossier Dolphin : une sauvegarde dite Wii vaut pour le disque GameCube", async () => {
    // Deux fichiers qui se nettoient pareil mènent au même dossier ; le salon
    // dit la console du dernier lu (Wii). Comparer les codes de console
    // aurait dit « aucune » au disque GameCube, qui a cette sauvegarde.
    servir(emplacements);
    const mes = await readMine();
    const date = "2026-12-04T20:00:00Z";
    expect(personnellesDuJeu(mes, "Mario Party.iso", "gc")).toEqual(lue(date));
    expect(personnellesDuJeu(mes, "mario party.iso", "wii")).toEqual(lue(date));
    // Le jumeau : pas une console d'adaptateur, qui a sa propre racine.
    expect(personnellesDuJeu(mes, "Tennis.xci", "switch2")).toEqual({
      etat: "lues",
      sauvegardes: [],
    });
  });

  it("un salon d'avant, sans `cles`, relie par `cle` seule", async () => {
    servir(emplacements.map(({ cles: _cles, ...reste }) => reste));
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
      [emplacements, 401],
      [emplacements, 502],
      [{ detail: "inconnu" }, 200],
      [[...emplacements, { cle: 3, sauvegarde: { derniere_ecriture: null } }], 200],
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
    servir(emplacements);
    const mes = await readMine();
    expect(mes.etat).toBe("lues");
    expect(personnellesDuJeu(mes, null, "gc")).toEqual({ etat: "sansCle" });
    expect(personnellesDuJeu(mes, undefined, "switch")).toEqual({ etat: "sansCle" });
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
