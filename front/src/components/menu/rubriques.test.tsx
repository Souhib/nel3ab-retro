/**
 * Les rubriques Jeux et Réglages et la fiche d'un jeu, sorties d'`App.tsx`
 * (chantier menus, relecture du 24 novembre 2026). Les essais du câblage
 * restent dans les pilotes (parcours.mjs lancer-seul, save-options.mjs) ;
 * ceux-ci tiennent les règles que le déplacement aurait pu perdre. Chaque
 * règle a son jumeau.
 */
import { describe, expect, it, vi } from "vitest";
import type { Game } from "../../client";
import { act, renderHook } from "@testing-library/react";
import { BIBLIO, MA_SAUVEGARDE, MENU, MES_SAUVEGARDES } from "../../lib/mots";
import { numeroLu, type MesSauvegardes, type RangeeNumerotee } from "../../lib/saves";
import {
  aideDesJeux,
  consoleParDefaut,
  ficheDuJeu,
  lignesJeux,
  useConsoleOuverte,
  type EntreeJeux,
  type EntreeRubriqueJeux,
  type Etagere,
} from "./RubriqueJeux";
import { lignesReglages, type EntreeReglages } from "./RubriqueReglages";

const ZELDA: Game = { index: 0, key: "z.iso", name: "Zelda", console: "gc" };
/** Un disque dont la console n'est pas décrite (ADR D22). */
const INCONNU: Game = { index: 1, key: "x.iso", name: "Inconnu", console: "?" };
const MARIO: Game = { index: 2, key: "m.iso", name: "Mario", console: "gc", art: true };
const WIISPORTS: Game = { index: 3, key: "w.wbfs", name: "Wii Sports", console: "wii" };
const SMASH: Game = { index: 4, key: "s.nsp", name: "Smash", console: "switch" };
const ETAGERES: Etagere[] = [
  { code: "gc", label: "GameCube", games: [ZELDA, MARIO] },
  { code: "wii", label: "Wii", games: [WIISPORTS] },
  { code: "switch", label: "Switch", games: [SMASH] },
];

const entree = (plus: Partial<EntreeJeux> = {}): EntreeJeux => ({
  enCours: null,
  port: 1,
  tenues: 1,
  login: null,
  unlockedSaves: [false, false],
  checkingIdentity: false,
  miennes: null,
  maintenant: () => new Date(2026, 11, 7, 10, 0),
  mine: true,
  chef: "Bo",
  whyNotChoose: null,
  lancerJeu: vi.fn(),
  ...plus,
});

describe("la fiche d'un jeu", () => {
  it("lance sur la sauvegarde choisie, et rien sur un identifiant inconnu", () => {
    const lancerJeu = vi.fn();
    const fiche = ficheDuJeu(ZELDA, entree({ lancerJeu }));
    expect(fiche.refus).toBeUndefined();
    expect(fiche.occupe).toBe(false);
    fiche.onAgir("0");
    expect(lancerJeu).toHaveBeenCalledWith(ZELDA, { save: 0 });
    fiche.onAgir("inconnu");
    expect(lancerJeu).toHaveBeenCalledTimes(1);
  });

  it("le jumeau : grisée tant que /saves n'a pas répondu, sans rien lancer", () => {
    const lancerJeu = vi.fn();
    const fiche = ficheDuJeu(ZELDA, entree({ unlockedSaves: null, lancerJeu }));
    expect(fiche.occupe).toBe(true);
    fiche.onAgir("0");
    expect(lancerJeu).not.toHaveBeenCalled();
  });

  /** La liste du salon : une sauvegarde de Mario (m.iso), écrite hier soir. */
  const MARIO_SEUL: MesSauvegardes = {
    etat: "lues",
    parCle: new Map([
      [
        "m.iso",
        [{ derniereEcriture: new Date(2026, 11, 6, 21).toISOString(), famille: "dolphin" }],
      ],
    ]),
  };
  const ALICE = { login: "alice@example.com" };
  const perso = (fiche: ReturnType<typeof ficheDuJeu>) => fiche.choix?.find((c) => c.id === "2");

  it("« ma sauvegarde » d'un jeu qui en a une : choisissable, datée, et elle part (D83)", () => {
    const lancerJeu = vi.fn();
    const fiche = ficheDuJeu(MARIO, entree({ ...ALICE, miennes: MARIO_SEUL, lancerJeu }));
    expect(perso(fiche)).toEqual({
      id: "2",
      label: "ma sauvegarde",
      hint: MA_SAUVEGARDE.ecrite("hier soir"),
    });
    expect(fiche.note).toBeUndefined();
    fiche.onAgir("2");
    expect(lancerJeu).toHaveBeenCalledWith(MARIO, { save: 2, numero: 1 });
  });

  it("le jumeau d'un AUTRE jeu qui en a une : grisée, elle dit pourquoi, et rien ne part", () => {
    const lancerJeu = vi.fn();
    const fiche = ficheDuJeu(ZELDA, entree({ ...ALICE, miennes: MARIO_SEUL, lancerJeu }));
    expect(perso(fiche)).toMatchObject({ disabled: true, hint: MA_SAUVEGARDE.aucune });
    fiche.onAgir("2");
    expect(lancerJeu).not.toHaveBeenCalled();
    // « nouvelle partie » part, elle.
    fiche.onAgir("0");
    expect(lancerJeu).toHaveBeenCalledWith(ZELDA, { save: 0 });
  });

  it("la liste ne répond pas : pas de « ma sauvegarde », la fiche le dit, le reste part", () => {
    const lancerJeu = vi.fn();
    const fiche = ficheDuJeu(ZELDA, entree({ ...ALICE, miennes: { etat: "muettes" }, lancerJeu }));
    expect(fiche.choix?.map((c) => c.id)).toEqual(["0"]);
    expect(fiche.note).toBe(MA_SAUVEGARDE.muettes);
    expect(fiche.occupe).toBe(false);
    fiche.onAgir("2");
    expect(lancerJeu).not.toHaveBeenCalled();
    fiche.onAgir("0");
    expect(lancerJeu).toHaveBeenCalledWith(ZELDA, { save: 0 });
  });

  it("un jeu sans clé : la fiche dit sa vraie raison, pas une liste muette", () => {
    // Un worker d'avant le 21 novembre 2026 publie ses jeux sans clé : la
    // liste a répondu, mais rien ne relie une sauvegarde à ce jeu.
    const SANS_CLE: Game = { index: 5, name: "Vieux", console: "gc" };
    const fiche = ficheDuJeu(SANS_CLE, entree({ ...ALICE, miennes: MARIO_SEUL }));
    expect(fiche.choix?.map((c) => c.id)).toEqual(["0"]);
    expect(fiche.note).toBe(MA_SAUVEGARDE.sansCle);
    expect(fiche.note).not.toBe(MA_SAUVEGARDE.muettes);
    // Le jumeau : le même jeu avec sa clé se relie, sans note.
    expect(
      ficheDuJeu({ ...SANS_CLE, key: "m.iso" }, entree({ ...ALICE, miennes: MARIO_SEUL })).note,
    ).toBeUndefined();
  });

  it("la liste se lit : la fiche et la ligne du jeu attendent, rien ne part", () => {
    const lancerJeu = vi.fn();
    const e = entree({ ...ALICE, miennes: null, lancerJeu });
    const fiche = ficheDuJeu(ZELDA, e);
    expect(fiche.occupe).toBe(true);
    fiche.onAgir("0");
    expect(lancerJeu).not.toHaveBeenCalled();
    const lignes = lignesJeux({
      ...e,
      shelves: [{ code: "gc", label: "GameCube", games: [ZELDA] }],
      appareil: "clavier",
      armed: null,
      setArmed: vi.fn(),
      ouverte: null,
      basculer: vi.fn(),
    });
    expect(lignes[0]!.disabled).toBe(true);
  });

  it("sans identité, rien ne change : ni ligne, ni note, ni attente de la liste", () => {
    const lancerJeu = vi.fn();
    const fiche = ficheDuJeu(MARIO, entree({ login: null, miennes: null, lancerJeu }));
    expect(fiche.choix?.map((c) => c.id)).toEqual(["0"]);
    expect(fiche.note).toBeUndefined();
    expect(fiche.occupe).toBe(false);
    // Même si une liste traîne d'une identité d'avant.
    expect(ficheDuJeu(MARIO, entree({ login: null, miennes: MARIO_SEUL })).choix).toHaveLength(1);
  });

  /** Un salon qui numérote : Mario a « Run 100 % » (n°3) et son n°1. */
  const numerotees = (combien: number): MesSauvegardes => ({
    etat: "numerotees",
    parCle: new Map([
      [
        "m.iso",
        Array.from({ length: combien }, (_, i): RangeeNumerotee => ({
          derniereEcriture: null,
          numero: numeroLu(combien - i)!,
          nom: combien - i === 3 ? "Run 100 %" : `Sauvegarde ${combien - i}`,
          famille: "dolphin",
        })),
      ],
    ]),
  });

  it("une sauvegarde numérotée part avec son numéro, le n°1 sans (sauvegardes multiples)", () => {
    const lancerJeu = vi.fn();
    const fiche = ficheDuJeu(MARIO, entree({ ...ALICE, miennes: numerotees(3), lancerJeu }));
    expect(fiche.choix?.map((c) => c.id)).toEqual(["0", "2-3", "2-2", "2"]);
    expect(fiche.choix?.[1]?.label).toBe("Run 100 %");
    fiche.onAgir("2-3");
    expect(lancerJeu).toHaveBeenLastCalledWith(MARIO, { save: 2, numero: 3 });
    fiche.onAgir("2");
    expect(lancerJeu).toHaveBeenLastCalledWith(MARIO, { save: 2, numero: 1 });
    // Le jumeau : un numéro que la fiche n'offre pas ne part pas, même bien
    // écrit, et un identifiant hors de la grammaire non plus.
    lancerJeu.mockClear();
    for (const id of ["2-4", "2-1", "2-03", "0-3"]) fiche.onAgir(id);
    expect(lancerJeu).not.toHaveBeenCalled();
  });

  it("au plafond, « nouvelle partie » grisée ne part pas ; à 4, elle part", () => {
    const lancerJeu = vi.fn();
    const cinq = ficheDuJeu(MARIO, entree({ ...ALICE, miennes: numerotees(5), lancerJeu }));
    expect(cinq.choix?.[0]).toMatchObject({
      id: "0",
      disabled: true,
      hint: MES_SAUVEGARDES.plafond(5),
    });
    cinq.onAgir("0");
    expect(lancerJeu).not.toHaveBeenCalled();
    const quatre = ficheDuJeu(MARIO, entree({ ...ALICE, miennes: numerotees(4), lancerJeu }));
    expect(quatre.choix?.[0]?.disabled).toBeUndefined();
    quatre.onAgir("0");
    expect(lancerJeu).toHaveBeenCalledWith(MARIO, { save: 0 });
  });

  it("pour qui ne choisit pas, dit qui choisit à la place du bouton (B8)", () => {
    const fiche = ficheDuJeu(ZELDA, entree({ mine: false }));
    expect(fiche.refus).toBe(BIBLIO.choisit("Bo"));
  });
});

describe("la rubrique Jeux", () => {
  const rubrique = (plus: Partial<EntreeRubriqueJeux> = {}) =>
    lignesJeux({
      ...entree({ unlockedSaves: [true, true, true, true, true] }),
      shelves: ETAGERES,
      appareil: "clavier",
      armed: null,
      setArmed: vi.fn(),
      ouverte: "gc",
      basculer: vi.fn(),
      ...plus,
    });

  it("pose un en-tête par console, et les jeux de la seule console ouverte (29 novembre 2026)", () => {
    const lignes = rubrique();
    expect(lignes.map((l) => [l.id, l.console])).toEqual([
      ["console-gc", "gc"],
      ["game0", "gc"],
      ["game2", "gc"],
      ["console-wii", "wii"],
      ["console-switch", "switch"],
    ]);
    // L'en-tête dit le nombre de jeux, s'ouvre et se replie, et porte la
    // petite console ; aucun titre de groupe ne double son nom.
    const gc = lignes[0]!;
    expect([gc.label, gc.value, gc.deplie]).toEqual(["GameCube", MENU.jeux.compte(2), true]);
    expect(gc.vignette).toBeDefined();
    expect(lignes[3]!.deplie).toBe(false);
    expect(lignes.every((l) => l.group === undefined)).toBe(true);
  });

  it("le jumeau : une autre console ouverte montre ses jeux, aucune n'en montre aucun", () => {
    expect(rubrique({ ouverte: "wii" }).map((l) => l.id)).toEqual([
      "console-gc",
      "console-wii",
      "game3",
      "console-switch",
    ]);
    expect(rubrique({ ouverte: null }).map((l) => l.id)).toEqual([
      "console-gc",
      "console-wii",
      "console-switch",
    ]);
  });

  it("un en-tête bascule sa console", () => {
    const basculer = vi.fn();
    rubrique({ basculer }).find((l) => l.id === "console-wii")!.onEnter!();
    expect(basculer).toHaveBeenCalledWith("wii");
  });

  it("chaque jeu porte sa jaquette, et n'écrit que l'aide qui lui est propre", () => {
    const lignes = rubrique({ enCours: MARIO });
    const zelda = lignes.find((l) => l.id === "game0")!;
    const mario = lignes.find((l) => l.id === "game2")!;
    expect(zelda.vignette).toBeDefined();
    // Un jeu à sauvegardes : l'aide commune de la rubrique le dit.
    expect(zelda.hint).toBeUndefined();
    expect(zelda.fiche).toBeDefined();
    // Le jumeau : le jeu qui tourne garde la sienne.
    expect(mario.value).toBe(MENU.jeux.enCours);
    expect(mario.hint).toContain(MENU.jeux.relancer);
  });

  it("un disque de console inconnue garde son aide et s'arme d'une première pression", () => {
    const lignes = lignesJeux({
      ...entree(),
      shelves: [
        { code: "gc", label: "GameCube", games: [ZELDA] },
        { code: "?", label: "À classer", games: [INCONNU] },
      ],
      appareil: "clavier",
      armed: null,
      setArmed: vi.fn(),
      ouverte: "?",
      basculer: vi.fn(),
    });
    expect(lignes.map((l) => l.id)).toEqual(["console-gc", "console-inconnue", "game1"]);
    const inconnu = lignes[2]!;
    expect(inconnu.fiche).toBeUndefined();
    expect(inconnu.hint).toContain(MENU.jeux.inconnue);
    // Sans petite console dessinée, l'en-tête n'a pas de vignette.
    expect(lignes[1]!.vignette).toBeUndefined();
  });

  it("une seule console : ses jeux, sans en-tête, et rien ne se choisit sans décider", () => {
    const lignes = lignesJeux({
      ...entree({ mine: false }),
      shelves: [{ code: "gc", label: "GameCube", games: [ZELDA] }],
      appareil: "clavier",
      armed: null,
      setArmed: vi.fn(),
      ouverte: null,
      basculer: vi.fn(),
    });
    expect(lignes.map((l) => l.id)).toEqual(["game0"]);
    expect(lignes[0]!.group).toBeUndefined();
    expect(lignes[0]!.console).toBe("gc");
    expect(lignes[0]!.disabled).toBe(true);
  });
});

describe("l'aide commune des jeux", () => {
  it("dit le geste d'un jeu à sauvegardes, une fois, à qui choisit", () => {
    expect(
      aideDesJeux({ shelves: ETAGERES, appareil: "clavier", mine: true, whyNotChoose: null }),
    ).toBe(`Entrée pour ${MENU.jeux.sauvegardeEtLancer}`);
  });

  it("le jumeau : à qui ne choisit pas, pourquoi ; sans jeu à sauvegardes, rien", () => {
    expect(
      aideDesJeux({
        shelves: ETAGERES,
        appareil: "clavier",
        mine: false,
        whyNotChoose: "Bo choisit.",
      }),
    ).toBe("Bo choisit.");
    expect(
      aideDesJeux({
        shelves: [{ code: "?", label: "À classer", games: [INCONNU] }],
        appareil: "clavier",
        mine: true,
        whyNotChoose: null,
      }),
    ).toBeUndefined();
  });
});

describe("la console ouverte d'abord", () => {
  it("est celle du jeu qui tourne", () => {
    expect(consoleParDefaut(ETAGERES, SMASH, null)).toBe("switch");
  });

  it("puis celle du dernier jeu lancé, puis la première", () => {
    const dernier = { cle: "w.wbfs", titre: "Wii Sports", quand: "2026-11-28T20:00:00Z" };
    expect(consoleParDefaut(ETAGERES, null, dernier)).toBe("wii");
    expect(consoleParDefaut(ETAGERES, null, null)).toBe("gc");
    // Le jumeau : un jeu en cours d'une console sans jeu ici ne compte pas.
    const ailleurs: Game = { index: 9, name: "Ailleurs", console: "x360" };
    expect(consoleParDefaut(ETAGERES, ailleurs, dernier)).toBe("wii");
    expect(consoleParDefaut([], null, null)).toBeNull();
  });

  it("suit le défaut tant qu'on n'a rien choisi, puis garde le choix, et se replie", () => {
    const { result, rerender } = renderHook(
      ({ enCours }: { enCours: Game | null }) => useConsoleOuverte(ETAGERES, enCours, null),
      { initialProps: { enCours: null as Game | null } },
    );
    expect(result.current[0]).toBe("gc");
    rerender({ enCours: SMASH });
    expect(result.current[0]).toBe("switch");
    act(() => result.current[1]("wii"));
    expect(result.current[0]).toBe("wii");
    // Le jeu change : le choix fait reste.
    rerender({ enCours: MARIO });
    expect(result.current[0]).toBe("wii");
    // La même console se replie : aucune n'est ouverte.
    act(() => result.current[1]("wii"));
    expect(result.current[0]).toBeNull();
  });
});

describe("la rubrique Réglages", () => {
  const reglages = (plus: Partial<EntreeReglages> = {}): EntreeReglages => ({
    shot: null,
    session: null,
    half: false,
    setHalf: vi.fn(),
    sizes: { full: "", half: "" },
    prixImage: "c'est autant de wifi rendu",
    fit: "remplir",
    setFit: vi.fn(),
    picture: { width: 0, height: 0 },
    space: { width: 0, height: 0 },
    volume: 1,
    setVolume: vi.fn(),
    theme: "nuit",
    setTheme: vi.fn(),
    effets: { niveau: "conseille", sons: false },
    deviceRate: false,
    setDeviceRate: vi.fn(),
    lipsync: false,
    setLipsync: vi.fn(),
    bare: false,
    setBare: vi.fn(),
    column: 304,
    setColumn: vi.fn(),
    rememberColumn: vi.fn(),
    fullscreen: false,
    toggleFullscreen: vi.fn(),
    avances: false,
    setAvances: vi.fn(),
    liaison: { etat: "ok" },
    port: 1,
    appareil: "clavier",
    tenu: false,
    voirDetail: vi.fn(),
    pleinEcranApi: true,
    ...plus,
  });

  it("garde les réglages avancés repliés, et le réglage des effets rétro sous Cet appareil", () => {
    const lignes = lignesReglages(reglages());
    const ids = lignes.map((l) => l.id);
    expect(ids).toContain("effets");
    expect(ids).toContain("advanced");
    expect(ids).not.toContain("lipsync");
    expect(ids).not.toContain("connexion");
    // Le jumeau : dépliés, ils paraissent.
    const ouverts = lignesReglages(reglages({ avances: true })).map((l) => l.id);
    expect(ouverts).toContain("lipsync");
    expect(ouverts).toContain("connexion");
  });

  it("« légère » règle l'image de la salle et le choix de la page", () => {
    const setHalf = vi.fn();
    const ligne = lignesReglages(reglages({ setHalf })).find((l) => l.id === "half")!;
    expect(ligne.picked).toBe("full");
    ligne.onPick!("half");
    expect(setHalf).toHaveBeenCalledWith(true);
  });

  it("tenue en main, ni colonne ni largeur de colonne", () => {
    const ids = lignesReglages(reglages({ tenu: true })).map((l) => l.id);
    expect(ids).not.toContain("bare");
    expect(ids).not.toContain("columnWidth");
    // Le jumeau : au bureau, les deux.
    const bureau = lignesReglages(reglages()).map((l) => l.id);
    expect(bureau).toEqual(expect.arrayContaining(["bare", "columnWidth"]));
  });
});
