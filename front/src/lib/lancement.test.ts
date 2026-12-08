/**
 * Le panneau de lancement: le bon nom de console, le bon appareil, et un geste
 * par personne (audit P6, T03, T04, 22 novembre 2026).
 */
import { describe, expect, it, vi } from "vitest";

import type { Participant, Preparation } from "../client";
import {
  ATTENTE_SANS_MS,
  attenteDesAbsents,
  choixAppareil,
  comptePrets,
  consoleDesTouches,
  enUneListe,
  etatParPlace,
  gestesDuLancement,
  lancerEnChef,
  ligneDuJeu,
  ligneJoueur,
  retenirArrivees,
  sauvegardeDuLancement,
  sauvegardePreparee,
  sauvegardeRelancee,
  scenePret,
  titreDuBloc,
  type SalleRelancee,
} from "./lancement";
import { champsDuBegin, NUMERO_UN, slotLabel, type Slot } from "./saves";

const AMI = "a".repeat(32) + "-1";
const BO = "b".repeat(32) + "-2";
const CLEO = "c".repeat(32) + "-3";

function preparation(allowed: number[], prets: Record<string, boolean> = {}): Preparation {
  return {
    id: "p",
    game: 0,
    save: 0,
    starter: AMI,
    allowed,
    players: [
      { port: 1, claim: AMI, name: "Ami", ready: prets[AMI] ?? false, pad: null },
      {
        port: 2,
        claim: BO,
        name: "Bo",
        ready: prets[BO] ?? false,
        pad: prets[BO] ? allowed[0] : null,
      },
    ],
  };
}

describe("la ligne d'un joueur prêt", () => {
  const pret = (pad: number) => ({ port: 1, claim: AMI, name: "Ami", pad, ready: true });

  it("nomme l'appareil de la console de la salle", () => {
    expect(ligneJoueur(pret(4), "x360")).toBe("manette Xbox 360 · prêt");
    // Les jumeaux: la Switch garde la manette Pro, la Wii chaque appareil.
    expect(ligneJoueur(pret(4), "switch")).toBe("manette Pro · prêt");
    expect(ligneJoueur(pret(1), "wii")).toBe("Wiimote et Nunchuk · prêt");
    expect(ligneJoueur(pret(0), "gc")).toBe("manette GameCube · prêt");
    expect(ligneJoueur(pret(4), "x360")).not.toMatch(/Pro|Switch/);
    // Les PlayStation, le 2 décembre 2026 : leur manette, jamais la manette Pro.
    expect(ligneJoueur(pret(4), "ps3")).toBe("manette PlayStation 3 · prêt");
    expect(ligneJoueur(pret(4), "ps4")).toBe("manette PlayStation 4 · prêt");
    expect(ligneJoueur(pret(4), "ps2")).not.toMatch(/Pro|Switch|Xbox/);
  });

  it("ne dit pas prêt d'un joueur qui se prépare", () => {
    expect(ligneJoueur({ port: 2, claim: BO, name: "Bo", ready: false }, "gc")).toBe("se prépare");
  });
});

describe("le geste du chef", () => {
  it("lance en un geste quand les autres sont prêts, sans « Je suis prêt »", () => {
    const g = gestesDuLancement(preparation([0], { [BO]: true }), AMI, 0, "gc");
    expect(g.principal).toEqual({ quoi: "lancer", label: "Lancer le jeu", actif: true });
    expect(g.attente).toBeNull();
    expect(g.sansAttendre).toBeNull();
  });

  it("lance seul en un geste", () => {
    const seul = { ...preparation([1, 0]), players: [preparation([1, 0]).players[0]] };
    expect(gestesDuLancement(seul, AMI, 0, "wii").principal).toEqual({
      quoi: "lancer",
      label: "Lancer le jeu",
      actif: true,
    });
  });

  it("attend un absent, puis propose de lancer sans lui après le délai", () => {
    const tot = gestesDuLancement(preparation([0]), AMI, ATTENTE_SANS_MS - 1, "gc");
    expect(tot.principal).toEqual({ quoi: "lancer", label: "Lancer le jeu", actif: false });
    expect(tot.attente).toBe("En attente de Bo.");
    // Le jumeau: avant le délai, pas de raccourci.
    expect(tot.sansAttendre).toBeNull();
    const tard = gestesDuLancement(preparation([0]), AMI, ATTENTE_SANS_MS, "gc");
    expect(tard.sansAttendre).toEqual({
      label: "Lancer sans attendre Bo",
      note: "Bo garde sa place, avec la manette GameCube.",
    });
  });

  it("nomme tous les absents, et leur choix quand il y en a plusieurs", () => {
    const p = preparation([1, 0]);
    p.players.push({ port: 3, claim: CLEO, name: "Cleo", ready: false, pad: null });
    const g = gestesDuLancement(p, AMI, ATTENTE_SANS_MS, "wii");
    expect(g.sansAttendre?.label).toBe("Lancer sans attendre Bo et Cleo");
    expect(g.sansAttendre?.note).toBe(
      "Bo et Cleo gardent leur place, avec leur choix ou la Wiimote et Nunchuk.",
    );
  });
});

describe("le geste des autres", () => {
  it("confirme, puis peut modifier", () => {
    expect(gestesDuLancement(preparation([0]), BO, 0, "gc").principal).toEqual({
      quoi: "pret",
      label: "Je suis prêt",
      actif: true,
    });
    const pret = gestesDuLancement(preparation([0], { [BO]: true }), BO, 0, "gc");
    expect(pret.principal?.label).toBe("Modifier ma configuration");
    expect(pret.attente).toBe("Ami lance le jeu.");
  });

  it("ne lance jamais, même après le délai", () => {
    const g = gestesDuLancement(preparation([0]), BO, ATTENTE_SANS_MS * 10, "gc");
    expect(g.principal?.quoi).toBe("pret");
    expect(g.sansAttendre).toBeNull();
  });

  it("n'a aucun geste sans place", () => {
    expect(gestesDuLancement(preparation([0]), CLEO, 0, "gc")).toEqual({
      principal: null,
      sansAttendre: null,
      attente: null,
    });
  });
});

describe("la liste d'appareils", () => {
  it("n'existe qu'avec plus d'un choix", () => {
    expect(choixAppareil([0])).toBe(false);
    expect(choixAppareil([4])).toBe(false);
    expect(choixAppareil([1, 0])).toBe(true);
  });
});

it("met des noms en une phrase", () => {
  expect(enUneListe(["Bo"])).toBe("Bo");
  expect(enUneListe(["Bo", "Cleo"])).toBe("Bo et Cleo");
  expect(enUneListe(["Bo", "Cleo", "Dami"])).toBe("Bo, Cleo et Dami");
  expect(enUneListe([])).toBe("");
});

describe("l'écran des touches pendant une préparation", () => {
  it("dessine la console du jeu préparé, pas la Wii (audit T04)", () => {
    expect(consoleDesTouches(true, "gc", "wii")).toBe("gc");
    expect(consoleDesTouches(true, "x360", undefined)).toBe("x360");
    // Le jumeau: sans préparation, la console du jeu en cours.
    expect(consoleDesTouches(false, "gc", "wii")).toBe("wii");
    // Les replis: un jeu préparé inconnu, une salle sans jeu.
    expect(consoleDesTouches(true, undefined, "gc")).toBe("wii");
    expect(consoleDesTouches(false, undefined, undefined)).toBe("gc");
  });
});

describe("le lancement du chef devant un salon d'avant", () => {
  // Pendant une mise en service, la page peut être neuve et le salon ancien.
  // Ce salon ignore le `pad` du lancement et refuse un chef qui n'a pas
  // confirmé: le chef, qui n'a plus de bouton « Je suis prêt », ne pouvait
  // lancer aucun jeu (vérification finale du 22 novembre 2026).
  const ANCIEN_REFUS = "Chaque joueur doit confirmer sa configuration.";

  it("confirme le choix du chef puis relance, comme une page d'avant", async () => {
    let pret = false;
    const send = vi.fn(async (action: Record<string, unknown>) => {
      if (action.action === "choose") pret = action.ready === true;
      if (action.action === "launch" && !pret) throw new Error(ANCIEN_REFUS);
    });
    await lancerEnChef(send, { id: "p", pad: 2 });
    expect(send.mock.calls.map(([a]) => a)).toEqual([
      { action: "launch", id: "p", pad: 2 },
      { action: "choose", id: "p", pad: 2, ready: true },
      { action: "launch", id: "p", pad: 2 },
    ]);
  });

  it("jumeau: un salon d'aujourd'hui lance du premier coup", async () => {
    const send = vi.fn(async () => {});
    await lancerEnChef(send, { id: "p", pad: 1 });
    expect(send).toHaveBeenCalledTimes(1);
  });

  it("jumeau: un autre refus, ou « sans attendre », se dit tel quel", async () => {
    const autre = vi.fn(async () => {
      throw new Error("Attends encore 3 s : un joueur se prépare peut-être.");
    });
    await expect(lancerEnChef(autre, { id: "p", pad: 1 })).rejects.toThrow("Attends encore");
    expect(autre).toHaveBeenCalledTimes(1);
    const sans = vi.fn(async () => {
      throw new Error(ANCIEN_REFUS);
    });
    await expect(lancerEnChef(sans, { id: "p", pad: 1, sans_attendre: true })).rejects.toThrow(
      ANCIEN_REFUS,
    );
    expect(sans).toHaveBeenCalledTimes(1);
  });
});

describe("la sauvegarde d'une relance", () => {
  /** Le lancement en cours tel que le salon le dit à cette page. */
  const lance = (sauvegarde: string, parMoi: boolean) => ({ sauvegarde, par: { moi: parMoi } });
  /** Cette page avec une identité : le salon la marque `moi` dans la salle. */
  const IDENTIFIEE = [{ moi: false }, { moi: true }];
  /** Sans identité : personne n'est `moi`, même avec d'autres identifiés. */
  const ANONYME = [{ moi: false }, { moi: false }];

  // Défaut 1.8 b, lu le 6 décembre 2026 : avec une identité, « nouvelle
  // partie » (0) crée la sauvegarde de qui lance, et le salon la dit
  // « lanceur ». Relancer 0 rangeait dans l'historique la partie qu'on venait
  // de commencer. Le salon calcule `par.moi` depuis la session de la socket,
  // celle qui enverra la relance : une route `/api/me` sans identité n'y
  // change rien (relecture du 8 décembre 2026).
  it("reprend la sauvegarde de qui a lancé, depuis sa page", () => {
    expect(sauvegardeRelancee({ lancement: lance("lanceur", true), people: IDENTIFIEE })).toEqual({
      save: 2,
      numero: NUMERO_UN,
    });
  });

  // Depuis une autre personne, 2 ouvrirait sa propre sauvegarde, et 0 une
  // autre partie. Une page sans identité relançait 0 et passait la partie
  // sur `neuve` sans le dire (relecture du 8 décembre 2026).
  it("refuse la sauvegarde d'une autre personne, avec ou sans identité", () => {
    expect(
      sauvegardeRelancee({ lancement: lance("lanceur", false), people: IDENTIFIEE }),
    ).toBeNull();
    expect(sauvegardeRelancee({ lancement: lance("lanceur", false), people: ANONYME })).toBeNull();
  });

  // `neuve` : la partie commune, que rien ne remet à zéro ; 0 sans personne
  // la reprend. Depuis une page identifiée, 0 commencerait une partie au nom
  // de cette personne et rangerait la sienne dans l'historique.
  it("relance la partie neuve commune seulement depuis une page sans identité", () => {
    expect(sauvegardeRelancee({ lancement: lance("neuve", false), people: ANONYME })).toEqual({
      save: 0,
    });
    expect(sauvegardeRelancee({ lancement: lance("neuve", false), people: IDENTIFIEE })).toBeNull();
  });

  // « Sans identité » se lit dans ce que le salon dit, pas dans un silence :
  // une liste vide, ou une personne sans `moi`, ne dit pas que cette page
  // n'a pas d'identité.
  it("ne prend pas un silence du salon pour une page sans identité", () => {
    expect(sauvegardeRelancee({ lancement: lance("neuve", false), people: [] })).toBeNull();
    expect(sauvegardeRelancee({ lancement: lance("neuve", false) })).toBeNull();
    expect(
      sauvegardeRelancee({ lancement: lance("neuve", false), people: [{ moi: false }, {}] }),
    ).toBeNull();
  });

  it("garde « tout débloqué », commun à tous", () => {
    expect(sauvegardeRelancee({ lancement: lance("commune", false), people: ANONYME })).toEqual({
      save: 1,
    });
    expect(sauvegardeRelancee({ lancement: lance("commune", true), people: IDENTIFIEE })).toEqual({
      save: 1,
    });
  });

  // Le salon a redémarré, ou le jeu est revenu par un autre chemin : la page
  // ne devine pas.
  it("refuse quand le salon ne sait pas où le jeu écrit", () => {
    expect(
      sauvegardeRelancee({ lancement: lance("inconnue", true), people: IDENTIFIEE }),
    ).toBeNull();
    expect(sauvegardeRelancee({ lancement: null, people: ANONYME })).toBeNull();
    expect(sauvegardeRelancee({ people: ANONYME })).toBeNull();
    expect(sauvegardeRelancee(undefined)).toBeNull();
  });

  // Sauvegardes multiples (8 décembre 2026) : le salon dit à la page de qui a
  // lancé, et à elle seule, le numéro de la sauvegarde où le jeu écrit
  // (`lancement.numero` de la salle qu'il lui publie). Après une « nouvelle
  // partie » n°3, relancer 2 seul reprendrait le n°1. Jusqu'à la relecture du
  // 8 décembre, la page le tenait de l'annonce `saveNumero`, qu'une page
  // rechargée n'a plus : elle relançait le n°1 quand la liste n'avait pas
  // encore répondu, était muette, ou que la route n'avait pas d'identité.
  describe("le numéro que la salle dit à la page de qui a lancé", () => {
    const sienne = (numero: unknown) => ({
      lancement: { ...lance("lanceur", true), numero } as SalleRelancee["lancement"],
      people: IDENTIFIEE,
    });

    it("reprend la sauvegarde numérotée en cours, liste lue ou non", () => {
      // Les trois cas de la relecture : la liste pas encore lue, muette, ou
      // jamais lue faute d'identité sur la route ; tous lisent `false`.
      for (const numerotees of [false, true]) {
        expect(sauvegardeRelancee(sienne(3), numerotees)).toEqual({ save: 2, numero: 3 });
        expect(champsDuBegin(sauvegardeRelancee(sienne(3), numerotees)!)).toEqual({
          save: 2,
          numero: 3,
        });
        expect(sauvegardeRelancee(sienne(42), numerotees)).toEqual({ save: 2, numero: 42 });
      }
    });

    it("le n°1 se relance sans numéro, comme avant", () => {
      const relance = sauvegardeRelancee(sienne(1), true);
      expect(relance).toEqual({ save: 2, numero: NUMERO_UN });
      expect(champsDuBegin(relance!)).toEqual({ save: 2 });
    });

    it("sans numéro lisible d'un salon qui numérote, la page refuse plutôt que de reprendre le n°1", () => {
      for (const numerotees of [false, true]) {
        for (const numero of [null, 0, 100, 2.5, true, "3"]) {
          expect(sauvegardeRelancee(sienne(numero), numerotees), String(numero)).toBeNull();
        }
      }
    });

    it("face à un salon d'avant, sans le champ, il n'y a que le n°1 ; une liste qui numérote dit le contraire", () => {
      const avant = { lancement: lance("lanceur", true), people: IDENTIFIEE };
      expect(sauvegardeRelancee(avant, false)).toEqual({ save: 2, numero: NUMERO_UN });
      expect(sauvegardeRelancee(avant, true)).toBeNull();
    });

    it("un numéro ne change rien à la sauvegarde d'un autre, ni aux sauvegardes communes", () => {
      const autre = {
        lancement: { ...lance("lanceur", false), numero: 3 },
        people: IDENTIFIEE,
      };
      expect(sauvegardeRelancee(autre, true)).toBeNull();
      expect(
        sauvegardeRelancee(
          { lancement: { ...lance("commune", true), numero: null }, people: IDENTIFIEE },
          true,
        ),
      ).toEqual({ save: 1 });
      expect(
        sauvegardeRelancee(
          { lancement: { ...lance("neuve", false), numero: null }, people: ANONYME },
          true,
        ),
      ).toEqual({ save: 0 });
      expect(
        sauvegardeRelancee(
          { lancement: { ...lance("inconnue", true), numero: 3 }, people: IDENTIFIEE },
          true,
        ),
      ).toBeNull();
    });
  });
});

describe("l'attente d'un absent", () => {
  it("part de l'arrivée du dernier absent", () => {
    const p = preparation([0]);
    const ouverture = retenirArrivees(null, p, 0);
    expect(attenteDesAbsents(p, ouverture, ATTENTE_SANS_MS)).toBe(ATTENTE_SANS_MS);
    p.players.push({ port: 3, claim: CLEO, name: "Cleo", ready: false, pad: null });
    const tard = retenirArrivees(ouverture, p, 19_000);
    expect(tard.vus.get(BO)).toBe(0);
    expect(tard.vus.get(CLEO)).toBe(19_000);
    expect(attenteDesAbsents(p, tard, ATTENTE_SANS_MS)).toBe(1_000);
    expect(attenteDesAbsents(p, tard, 19_000 + ATTENTE_SANS_MS)).toBe(ATTENTE_SANS_MS);
  });

  it("ne compte pas un joueur prêt, ni le chef", () => {
    const p = preparation([0], { [BO]: true });
    p.players.push({ port: 3, claim: CLEO, name: "Cleo", ready: true, pad: 0 });
    expect(attenteDesAbsents(p, retenirArrivees(null, p, 5_000), 30_000)).toBe(0);
  });

  it("rend le même objet quand personne n'arrive, et repart de zéro pour une autre préparation", () => {
    const p = preparation([0]);
    const a = retenirArrivees(null, p, 0);
    expect(retenirArrivees(a, { ...p, players: [...p.players] }, 9_000)).toBe(a);
    const autre = retenirArrivees(a, { ...p, id: "q" }, 9_000);
    expect(autre.vus.get(BO)).toBe(9_000);
  });

  it("élide l'attente devant une voyelle", () => {
    const p = preparation([0]);
    p.players[1].name = "Éloi";
    expect(gestesDuLancement(p, AMI, 0, "gc").attente).toBe("En attente d'Éloi.");
  });
});

describe("scenePret", () => {
  const joueur = (claim: string, ready: boolean): Participant => ({
    port: 1,
    claim,
    name: claim,
    ready,
    pad: null,
  });

  it("joue « un » quand un joueur devient prêt, « tous » pour le dernier", () => {
    const avant = [joueur("a", false), joueur("b", false)];
    expect(scenePret(avant, [joueur("a", true), joueur("b", false)])).toBe("un");
    expect(
      scenePret([joueur("a", true), joueur("b", false)], [joueur("a", true), joueur("b", true)]),
    ).toBe("tous");
  });

  it("ne joue rien à l'arrivée, sur le même message, ni pour un joueur qui arrive déjà prêt", () => {
    const tous = [joueur("a", true), joueur("b", true)];
    expect(scenePret(null, tous)).toBeNull();
    expect(scenePret(tous, tous)).toBeNull();
    expect(scenePret([joueur("a", true)], tous)).toBeNull();
    // Un joueur qui redevient non prêt ne joue rien non plus.
    expect(scenePret(tous, [joueur("a", true), joueur("b", false)])).toBeNull();
  });
});

describe("le bloc de préparation (P3, P4, P9)", () => {
  it("dit qui lance : moi, ou le nom de qui a lancé", () => {
    expect(titreDuBloc(preparation([0]), AMI)).toBe("Tu prépares le prochain jeu");
    // Le jumeau : vue par Bo, la même préparation nomme Ami.
    expect(titreDuBloc(preparation([0]), BO)).toBe("Ami lance le prochain jeu");
    // Un lanceur absent de la liste ne laisse pas un trou dans la phrase.
    expect(titreDuBloc({ ...preparation([0]), starter: "x".repeat(34) }, BO)).toBe(
      "Quelqu'un lance le prochain jeu",
    );
  });

  it("nomme la console du jeu préparé dans la ligne du jeu, sans sur-titre", () => {
    expect(ligneDuJeu("gc", 0)).toMatch(/^GameCube · Sauvegarde : /);
    expect(ligneDuJeu("x360", 0)).toMatch(/^Xbox 360 · /);
    expect(ligneDuJeu("ps3", 0)).toMatch(/^PlayStation 3 · /);
    // Le jumeau : une console inconnue de la page ne s'invente pas un nom.
    expect(ligneDuJeu("inconnue", 0)).toMatch(/^Sauvegarde : /);
    expect(ligneDuJeu("gc", 0)).not.toContain("Avant de jouer");
  });

  // D86, trou connu : la ligne disait « Sauvegarde : ma sauvegarde » sur
  // chaque page, celle de qui lance comme celles des autres, et ne nommait
  // pas une sauvegarde numérotée (la préparation publiée ne porte que le code).
  describe("la sauvegarde de la ligne du jeu", () => {
    const reprise = (): Preparation => ({ ...preparation([0]), save: 2 });

    it("nomme la sauvegarde numérotée sur la page de qui lance", () => {
      expect(ligneDuJeu("gc", 2, sauvegardePreparee(reprise(), AMI, "Run 100 %"))).toBe(
        "GameCube · Sauvegarde : Run 100 %",
      );
      expect(ligneDuJeu("gc", 2, sauvegardePreparee(reprise(), AMI, "Sauvegarde 3"))).toBe(
        "GameCube · Sauvegarde : Sauvegarde 3",
      );
      // Sans nom connu (une liste pas lue, un salon d'avant) : son mot d'avant.
      expect(sauvegardePreparee(reprise(), AMI, null)).toBe("ma sauvegarde");
    });

    it("dit « la sauvegarde de … » aux autres, sans nom ni numéro", () => {
      expect(sauvegardePreparee(reprise(), BO, "Run 100 %")).toBe("la sauvegarde d'Ami");
      expect(sauvegardePreparee(reprise(), null, null)).toBe("la sauvegarde d'Ami");
      const sansNom = reprise();
      sansNom.players = sansNom.players.map((p) => ({ ...p, name: null }));
      expect(sauvegardePreparee(sansNom, BO, null)).toBe("la sauvegarde de qui lance");
    });

    it("une nouvelle partie et tout débloqué gardent leur mot, sur toutes les pages", () => {
      for (const save of [0, 1]) {
        const p = { ...preparation([0]), save };
        expect(sauvegardePreparee(p, AMI, "Run 100 %")).toBe(slotLabel(save as Slot));
        expect(sauvegardePreparee(p, BO, "Run 100 %")).toBe(slotLabel(save as Slot));
      }
    });
  });

  it("donne à chaque place de la préparation « pret » ou « choisit », et rien aux autres", () => {
    const etats = etatParPlace(preparation([0], { [BO]: true }));
    expect(etats.get(1)).toBe("choisit");
    expect(etats.get(2)).toBe("pret");
    expect(etats.has(3)).toBe(false);
    expect(etats.has(4)).toBe(false);
  });

  it("compte qui est prêt pour qui regarde, au singulier comme au pluriel", () => {
    expect(comptePrets(preparation([0]))).toBe("Aucun joueur sur 2 n'est prêt.");
    expect(comptePrets(preparation([0], { [BO]: true }))).toBe("1 joueur sur 2 est prêt.");
    expect(comptePrets(preparation([0], { [AMI]: true, [BO]: true }))).toBe(
      "2 joueurs sur 2 sont prêts.",
    );
  });
});

describe("qui a lancé, sur quoi (C6)", () => {
  const sieges = [
    { port: 1, player: "Ami", claim: AMI },
    { port: 3, player: "Bo", claim: BO },
  ];
  const annonce = { save: "la sauvegarde de Bo", saveSlot: 2 as const, starter: BO };

  it("à qui a lancé : « Sur ta sauvegarde. »", () => {
    expect(sauvegardeDuLancement(annonce, BO, sieges)).toEqual({
      qui: "moi",
      texte: "Sur ta sauvegarde.",
    });
  });

  it("aux autres : l'étiquette de qui a lancé, avec sa place", () => {
    expect(sauvegardeDuLancement(annonce, AMI, sieges)).toEqual({
      qui: "autre",
      nom: "Bo",
      place: 3,
      texte: "l'a lancé sur sa sauvegarde.",
    });
    expect(sauvegardeDuLancement(annonce, null, sieges)).toMatchObject({ qui: "autre", nom: "Bo" });
  });

  it("à qui a lancé une sauvegarde numérotée : son nom, que sa page connaît", () => {
    // Contrats §5.1 : « Sur « Run 100 % ». ». Les autres ne reçoivent ni le
    // nom ni le numéro, et lisent toujours l'étiquette de qui a lancé.
    expect(sauvegardeDuLancement(annonce, BO, sieges, "Run 100 %")).toEqual({
      qui: "moi",
      texte: "Sur « Run 100 % ».",
    });
    expect(sauvegardeDuLancement(annonce, AMI, sieges, "Run 100 %")).toEqual({
      qui: "autre",
      nom: "Bo",
      place: 3,
      texte: "l'a lancé sur sa sauvegarde.",
    });
    // Le jumeau : sans nom connu, « Sur ta sauvegarde. », comme avant.
    expect(sauvegardeDuLancement(annonce, BO, sieges, null)?.texte).toBe("Sur ta sauvegarde.");
    // Et une nouvelle partie se dit toujours par le mot du salon.
    expect(
      sauvegardeDuLancement(
        { save: "nouvelle partie", saveSlot: 0, starter: BO },
        BO,
        sieges,
        "Run 100 %",
      ),
    ).toEqual({ qui: "salon", texte: "Sur « nouvelle partie »." });
  });

  it("le mot du salon tel quel, sans étiquette, quand la page ne sait pas qui", () => {
    // Un salon d'avant n'envoie pas `starter`.
    expect(sauvegardeDuLancement({ save: "reprendre", saveSlot: 2 }, AMI, sieges)).toEqual({
      qui: "salon",
      texte: "Sur « reprendre ».",
    });
    // Qui a lancé n'a plus de place.
    expect(sauvegardeDuLancement({ ...annonce, starter: CLEO }, AMI, sieges)).toEqual({
      qui: "salon",
      texte: "Sur « la sauvegarde de Bo ».",
    });
    // Un autre emplacement n'est la sauvegarde de personne.
    expect(
      sauvegardeDuLancement({ save: "nouvelle partie", saveSlot: 0, starter: BO }, AMI, sieges),
    ).toEqual({ qui: "salon", texte: "Sur « nouvelle partie »." });
    expect(sauvegardeDuLancement({ save: "" }, AMI, sieges)).toBeNull();
  });
});
