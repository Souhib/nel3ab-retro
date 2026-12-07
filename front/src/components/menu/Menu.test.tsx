/**
 * Le menu unique (chantier menus) : quatre onglets, des lignes dont le
 * curseur est le focus, des choix en pastilles, des décisions en fiche, et
 * un menu qui se ferme sans couvrir l'image. Chaque assertion a son jumeau.
 */
import { act, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import type { MenuAction } from "../../media/menupad";
import type { Rubrique } from "../../lib/menu";
import { MENU, SORTIES_MENU } from "../../lib/mots";
import { cacherLImage, IMAGE_CACHEE } from "../../retro";
import { IMAGE_SOUS_MENU, Menu } from "./Menu";

const rubriques = (plus: Partial<Record<Rubrique["id"], Rubrique["lignes"]>> = {}): Rubrique[] => [
  {
    id: "jeux",
    label: MENU.rubriques.jeux,
    lignes: plus.jeux ?? [
      { id: "game0", label: "Zelda", onEnter: () => {} },
      { id: "game1", label: "Mario", onEnter: () => {} },
    ],
  },
  { id: "manettes", label: MENU.rubriques.manettes, lignes: plus.manettes ?? [] },
  { id: "salle", label: MENU.rubriques.salle, lignes: plus.salle ?? [] },
  {
    id: "reglages",
    label: MENU.rubriques.reglages,
    lignes: plus.reglages ?? [{ id: "sound", label: "son", onEnter: () => {} }],
  },
];

/** Le menu ouvert sur Jeux, comme le fait « Choisir un jeu » : la plupart
 * des essais lisent ses lignes. Le menu nu (Réglages) a ses propres essais. */
const menu = (props: Partial<React.ComponentProps<typeof Menu>> = {}) =>
  render(
    <Menu
      rubriques={rubriques()}
      initiale="jeux"
      partie
      joue
      appareil="clavier"
      onClose={() => {}}
      {...props}
    />,
  );

describe("le menu unique", () => {
  it("rend quatre onglets nommés, Réglages d'abord, un seul choisi (M1, M5)", () => {
    // Les rubriques données dans l'ordre d'avant : le menu les range.
    render(<Menu rubriques={rubriques()} partie joue appareil="clavier" onClose={() => {}} />);
    const onglets = screen.getAllByRole("tab");
    expect(onglets.map((o) => o.textContent)).toEqual(["Réglages", "Manettes", "Jeux", "Salle"]);
    // Le menu nu s'ouvre sur Réglages (29 novembre 2026), sa première ligne
    // a le focus.
    expect(onglets.map((o) => o.getAttribute("aria-selected"))).toEqual([
      "true",
      "false",
      "false",
      "false",
    ]);
    expect(document.activeElement?.id).toBe("item-sound");
    // Le jumeau : un onglet non choisi est hors de la tabulation.
    expect(onglets.map((o) => o.tabIndex)).toEqual([0, -1, -1, -1]);
    expect(document.querySelectorAll("#menu [class*=uppercase]")).toHaveLength(0);
  });

  it("le jumeau : un geste qui veut un jeu l'ouvre sur Jeux", () => {
    menu();
    expect(document.getElementById("ray-jeux")?.getAttribute("aria-selected")).toBe("true");
    expect(document.getElementById("ray-reglages")?.getAttribute("aria-selected")).toBe("false");
    expect(document.activeElement?.id).toBe("item-game0");
  });

  it("pose l'icône de chaque rubrique dans son onglet, et garde le mot (M14)", () => {
    menu();
    for (const id of ["jeux", "manettes", "salle", "reglages"]) {
      const onglet = document.getElementById(`ray-${id}`)!;
      expect(onglet.querySelector("svg.rt-icone-pixel")).not.toBeNull();
      expect(onglet.querySelector("[data-nom]")?.textContent).not.toBe("");
    }
  });

  it("n'est pas un dialogue modal, et n'anime rien en SMIL (M2, M13)", () => {
    menu();
    const boite = document.getElementById("menu")!;
    expect(boite.tagName).toBe("SECTION");
    expect(document.querySelector("dialog")).toBeNull();
    expect(boite.querySelectorAll("animate")).toHaveLength(0);
  });

  it("met #closeMenu en premier bouton, qui dit reprendre pendant une partie (W3, S3)", () => {
    menu();
    const premier = document.querySelector("#menu button");
    expect(premier?.id).toBe("closeMenu");
    expect(premier?.textContent).toBe(SORTIES_MENU.reprendre);
    expect((premier as HTMLButtonElement).tabIndex).toBe(0);
  });

  it("le jumeau : sans partie, la sortie dit fermer le menu", () => {
    menu({ partie: false });
    expect(document.getElementById("closeMenu")?.textContent).toBe(SORTIES_MENU.fermer);
  });

  it("dit ce que deviennent tes touches, selon ta place (M3a)", () => {
    const { unmount } = menu();
    expect(screen.queryByText(MENU.tesTouches)).not.toBeNull();
    expect(screen.queryByText(MENU.regarde)).toBeNull();
    unmount();
    // Le jumeau : qui regarde n'a rien à piloter ; sans jeu, aucune phrase.
    const spectateur = menu({ joue: false });
    expect(screen.queryByText(MENU.tesTouches)).toBeNull();
    expect(screen.queryByText(MENU.regarde)).not.toBeNull();
    spectateur.unmount();
    menu({ partie: false });
    expect(screen.queryByText(MENU.tesTouches)).toBeNull();
    expect(screen.queryByText(MENU.regarde)).toBeNull();
  });

  it("pose le focus sur la première ligne, seule dans la tabulation (M4)", () => {
    menu();
    expect(document.activeElement?.id).toBe("item-game0");
    const tabulables = [
      ...document.querySelectorAll<HTMLElement>("#menuPanneau [id^=item-]"),
    ].filter((el) => el.tabIndex === 0);
    expect(tabulables.map((el) => el.id)).toEqual(["item-game0"]);
    expect(document.getElementById("item-game0")?.getAttribute("aria-current")).toBe("true");
  });

  it("descend de ligne en ligne sans faire le tour (M4)", () => {
    menu();
    const ici = () => document.activeElement as HTMLElement;
    fireEvent.keyDown(ici(), { key: "ArrowDown" });
    expect(ici().id).toBe("item-game1");
    fireEvent.keyDown(ici(), { key: "ArrowDown" });
    expect(ici().id).toBe("item-game1");
    fireEvent.keyDown(ici(), { key: "ArrowUp" });
    expect(ici().id).toBe("item-game0");
    expect(document.getElementById("item-game0")?.getAttribute("aria-current")).toBe("true");
    expect(document.getElementById("item-game1")?.getAttribute("aria-current")).toBeNull();
  });

  it("change de rubrique par ← →, depuis une ligne", () => {
    // Le menu nu, sur Réglages : → mène à Manettes, la suivante.
    menu({ initiale: undefined });
    expect(document.activeElement?.id).toBe("item-sound");
    fireEvent.keyDown(document.activeElement!, { key: "ArrowRight" });
    expect(document.getElementById("ray-manettes")?.getAttribute("aria-selected")).toBe("true");
    // Une rubrique vide garde le focus sur son onglet.
    expect(document.activeElement?.id).toBe("ray-manettes");
    fireEvent.keyDown(document.activeElement!, { key: "ArrowLeft" });
    expect(document.getElementById("ray-reglages")?.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement?.id).toBe("ray-reglages");
    fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
    expect(document.activeElement?.id).toBe("item-sound");
    // ← sur la première rubrique ne fait pas le tour jusqu'à Salle.
    fireEvent.keyDown(document.activeElement!, { key: "ArrowLeft" });
    expect(document.getElementById("ray-reglages")?.getAttribute("aria-selected")).toBe("true");
  });

  it("garde ← → sur une pastille : elles changent le choix, pas la rubrique", () => {
    const onPick = vi.fn();
    menu({
      initiale: "reglages",
      rubriques: rubriques({
        reglages: [
          {
            id: "half",
            label: "image",
            picks: [
              { id: "full", label: "complète" },
              { id: "half", label: "légère" },
            ],
            picked: "full",
            onPick,
          },
        ],
      }),
    });
    expect(document.activeElement?.id).toBe("pick-half-full");
    fireEvent.keyDown(document.activeElement!, { key: "ArrowLeft" });
    expect(document.getElementById("ray-reglages")?.getAttribute("aria-selected")).toBe("true");
  });

  it("applique un choix au clic, et coche un seul point (M7a)", () => {
    const onPick = vi.fn();
    const lignes = (picked: string) => [
      {
        id: "half",
        label: "image",
        picks: [
          { id: "full", label: "complète" },
          { id: "half", label: "légère" },
        ],
        picked,
        onPick,
      },
    ];
    const { rerender } = menu({
      initiale: "reglages",
      rubriques: rubriques({ reglages: lignes("full") }),
    });
    fireEvent.click(screen.getByLabelText("légère"));
    expect(onPick).toHaveBeenCalledWith("half");
    rerender(
      <Menu
        rubriques={rubriques({ reglages: lignes("half") })}
        initiale="reglages"
        partie
        joue
        appareil="clavier"
        onClose={() => {}}
      />,
    );
    const coches = [...document.querySelectorAll<HTMLInputElement>("#item-half input")].filter(
      (r) => r.checked,
    );
    expect(coches.map((r) => r.value)).toEqual(["half"]);
  });

  it("rend une glissière nommée pour le volume", () => {
    const onSet = vi.fn();
    menu({
      initiale: "reglages",
      rubriques: rubriques({
        reglages: [
          {
            id: "volume",
            label: "volume",
            slide: { value: 70, min: 0, max: 100, step: 5, say: (v) => `${v} %`, onSet },
          },
        ],
      }),
    });
    const range = screen.getByRole("slider", { name: /volume/ });
    expect((range as HTMLInputElement).type).toBe("range");
    fireEvent.change(range, { target: { value: "45" } });
    expect(onSet).toHaveBeenCalledWith(45);
  });

  it("garde une aide visible sous chaque ligne (M8)", () => {
    menu({
      rubriques: rubriques({
        jeux: [
          { id: "a", label: "A", hint: "première aide", onEnter: () => {} },
          { id: "b", label: "B", hint: "seconde aide", onEnter: () => {} },
        ],
      }),
    });
    // Les deux aides se lisent, celle de la ligne choisie comme l'autre.
    expect(screen.getByText("première aide")).not.toBeNull();
    expect(screen.getByText("seconde aide")).not.toBeNull();
  });
});

describe("une décision ouvre une fiche (M10, M15)", () => {
  const fermer = (onAgir = vi.fn()) =>
    rubriques({
      salle: [
        {
          id: "close-game",
          label: "fermer le jeu",
          fiche: {
            consequence: "La partie s'arrête pour les 4 joueurs. La salle reste ouverte.",
            agir: "Fermer le jeu",
            annuler: "Continuer à jouer",
            onAgir,
          },
        },
      ],
    });

  it("le clic sur la ligne ouvre la fiche sans rien fermer", () => {
    const onAgir = vi.fn();
    menu({ initiale: "salle", rubriques: fermer(onAgir) });
    fireEvent.click(document.getElementById("item-close-game")!);
    expect(onAgir).not.toHaveBeenCalled();
    expect(document.getElementById("fiche")).not.toBeNull();
    expect(screen.getByText(/La partie s'arrête pour les 4 joueurs/)).not.toBeNull();
    expect(document.activeElement?.id).toBe("ficheAgir");
    fireEvent.click(document.getElementById("ficheAgir")!);
    expect(onAgir).toHaveBeenCalledTimes(1);
    expect(onAgir).toHaveBeenCalledWith(null);
  });

  it("le jumeau : « Continuer à jouer » revient à la liste sans appel", () => {
    const onAgir = vi.fn();
    menu({ initiale: "salle", rubriques: fermer(onAgir) });
    fireEvent.click(document.getElementById("item-close-game")!);
    fireEvent.click(document.getElementById("ficheRevenir")!);
    expect(onAgir).not.toHaveBeenCalled();
    expect(document.getElementById("fiche")).toBeNull();
    expect(document.activeElement?.id).toBe("item-close-game");
  });

  it("met le focus sur la sauvegarde cochée et lance sur elle", () => {
    const onAgir = vi.fn();
    menu({
      rubriques: rubriques({
        jeux: [
          {
            id: "game3",
            label: "Zelda",
            fiche: {
              consequence: "Ça arrête la partie de tout le monde.",
              agir: "Lancer",
              annuler: "Revenir à la liste",
              choix: [
                { id: "a", label: "partie neuve" },
                { id: "b", label: "ta sauvegarde" },
              ],
              coche: "b",
              onAgir,
            },
          },
        ],
      }),
    });
    fireEvent.keyDown(document.activeElement!, { key: "Enter" });
    fireEvent.click(document.getElementById("item-game3")!);
    expect(document.activeElement?.id).toBe("fiche-b");
    fireEvent.click(document.getElementById("ficheAgir")!);
    expect(onAgir).toHaveBeenCalledWith("b");
  });

  it("Échap dans une fiche revient à la liste, et ne ferme pas le menu", () => {
    const onClose = vi.fn();
    menu({ initiale: "salle", rubriques: fermer(), onClose });
    fireEvent.click(document.getElementById("item-close-game")!);
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
    expect(document.getElementById("fiche")).toBeNull();
    // Le jumeau : Échap sur la liste ferme le menu.
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

// Relecture du 24 novembre 2026 : le focus visait le choix coché ou le bouton
// qui agit sans vérifier qu'ils le prenaient. Une fiche grisée, en refus ou
// qui passe à « Fermeture du jeu en cours… » le laissait tomber sur <body>,
// où Échap ne faisait plus rien : menu et fiche restaient ouverts.
describe("le focus d'une fiche grisée (M4, B6a, B8)", () => {
  const jeu = (fiche: Partial<NonNullable<Rubrique["lignes"][number]["fiche"]>> = {}) =>
    rubriques({
      jeux: [
        {
          id: "game3",
          label: "Zelda",
          fiche: {
            consequence: "Ça arrête la partie de tout le monde.",
            agir: "Lancer",
            annuler: "Revenir à la liste",
            choix: [
              { id: "a", label: "partie neuve" },
              { id: "b", label: "ta sauvegarde" },
            ],
            coche: "b",
            onAgir: () => {},
            ...fiche,
          },
        },
      ],
    });
  const ouvrir = () => fireEvent.click(document.getElementById("item-game3")!);

  it("en refus, va à « Revenir », et Échap revient à la liste", () => {
    const onClose = vi.fn();
    menu({ rubriques: jeu({ refus: "Sami choisit le jeu." }), onClose });
    ouvrir();
    expect(document.activeElement?.id).toBe("ficheRevenir");
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(document.getElementById("fiche")).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
  });

  it("pendant la lecture des sauvegardes, attend sur le titre, puis passe au choix coché", () => {
    const vue = menu({ rubriques: jeu({ occupe: true }) });
    ouvrir();
    expect(document.activeElement?.id).toBe("ficheTitre");
    vue.rerender(<Menu rubriques={jeu()} partie joue appareil="clavier" onClose={() => {}} />);
    expect(document.activeElement?.id).toBe("fiche-b");
  });

  it("le jumeau : un focus parti du titre pendant la lecture n'est pas repris", () => {
    const vue = menu({ rubriques: jeu({ occupe: true }) });
    ouvrir();
    act(() => document.getElementById("ficheRevenir")!.focus());
    vue.rerender(<Menu rubriques={jeu()} partie joue appareil="clavier" onClose={() => {}} />);
    expect(document.activeElement?.id).toBe("ficheRevenir");
  });

  it("quand « Fermer le jeu » passe à occupé sous le focus, le garde dans la fiche", () => {
    const onClose = vi.fn();
    const vue = menu({ rubriques: jeu(), onClose });
    ouvrir();
    act(() => document.getElementById("ficheAgir")!.focus());
    vue.rerender(
      <Menu rubriques={jeu({ occupe: true })} partie joue appareil="clavier" onClose={onClose} />,
    );
    const ici = document.activeElement as HTMLElement;
    expect(document.getElementById("fiche")!.contains(ici)).toBe(true);
    expect(ici.matches(":disabled")).toBe(false);
    fireEvent.keyDown(ici, { key: "Escape" });
    expect(document.getElementById("fiche")).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe("une fiche dont la ligne disparaît", () => {
  // Le jeu fermé, la ligne « Fermer le jeu » quitte la rubrique Salle : la
  // fiche se démonte sous le focus, qui tombait sur <body>.
  it("rend le focus à la liste, où Échap ferme le menu", () => {
    const onClose = vi.fn();
    const avec = rubriques({
      salle: [
        { id: "leave", label: "quitter", onEnter: () => {} },
        {
          id: "close-game",
          label: "fermer le jeu",
          fiche: {
            consequence: "c",
            agir: "Fermer le jeu",
            annuler: "Continuer",
            onAgir: () => {},
          },
        },
      ],
    });
    const sans = rubriques({ salle: [{ id: "leave", label: "quitter", onEnter: () => {} }] });
    const vue = menu({ initiale: "salle", rubriques: avec, onClose });
    fireEvent.click(document.getElementById("item-close-game")!);
    expect(document.activeElement?.id).toBe("ficheAgir");
    vue.rerender(
      <Menu
        rubriques={sans}
        initiale="salle"
        partie={false}
        joue
        appareil="clavier"
        onClose={onClose}
      />,
    );
    expect(document.getElementById("fiche")).toBeNull();
    expect(document.getElementById("menu")!.contains(document.activeElement)).toBe(true);
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

// Relecture du 24 novembre 2026 : #menu défile dans sa propre boîte, et le
// repère « Plus bas » de la colonne ne le voyait pas (M11).
describe("« Plus bas » dans le menu (M11)", () => {
  /** jsdom n'a pas de mise en page : les mesures du défilement, posées. */
  const mesures = (el: HTMLElement, m: { haut: number; vue: number; tout: number }) => {
    Object.defineProperty(el, "scrollTop", { value: m.haut, configurable: true });
    Object.defineProperty(el, "clientHeight", { value: m.vue, configurable: true });
    Object.defineProperty(el, "scrollHeight", { value: m.tout, configurable: true });
  };
  const image = () => new Promise((fin) => requestAnimationFrame(() => fin(null)));

  it("se montre tant que des lignes sont sous le bord, puis s'efface en bas", async () => {
    menu();
    const boite = document.getElementById("menu")!;
    mesures(boite, { haut: 0, vue: 498, tout: 1424 });
    await act(async () => {
      fireEvent.scroll(boite);
      await image();
    });
    const repere = document.getElementById("menuPlusBas");
    expect(repere).not.toBeNull();
    expect(repere!.getAttribute("aria-hidden")).toBe("true");
    expect(repere!.tabIndex).toBe(-1);
    mesures(boite, { haut: 926, vue: 498, tout: 1424 });
    await act(async () => {
      fireEvent.scroll(boite);
      await image();
    });
    expect(document.getElementById("menuPlusBas")).toBeNull();
  });

  it("le jumeau : une rubrique qui tient n'a pas de repère", async () => {
    menu();
    const boite = document.getElementById("menu")!;
    mesures(boite, { haut: 0, vue: 498, tout: 498 });
    await act(async () => {
      fireEvent.scroll(boite);
      await image();
    });
    expect(document.getElementById("menuPlusBas")).toBeNull();
  });
});

describe("la flèche en pixels (effet « pointeur »)", () => {
  it("se pose sur le menu d'une salle sans jeu, jamais pendant une partie", () => {
    const vue = menu({ partie: false });
    expect(document.getElementById("menu")!.classList.contains("rt-pointeur")).toBe(true);
    vue.unmount();
    menu({ partie: true });
    expect(document.getElementById("menu")!.classList.contains("rt-pointeur")).toBe(false);
  });
});

describe("le pied (M6)", () => {
  it("n'existe pas avant un premier usage du clavier, puis dit les rubriques", () => {
    menu();
    expect(document.querySelector("#menu footer")).toBeNull();
    fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
    const pied = document.querySelector("#menu footer")?.textContent ?? "";
    expect(pied).toContain("rubriques");
    expect(pied).toContain("Échap");
  });

  it("le jumeau : une manette branchée dit A, B et Start, jamais Échap", () => {
    menu({ appareil: "manette" });
    const pied = document.querySelector("#menu footer")?.textContent ?? "";
    expect(pied).toMatch(/A.*valider/);
    expect(pied).toMatch(/Start/);
    expect(pied).not.toMatch(/Échap/);
  });

  it("au doigt, n'a pas de pied", () => {
    menu({ appareil: "tactile" });
    fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
    // La touche est venue d'un clavier branché : le pied le dit alors.
    expect(document.querySelector("#menu footer")?.textContent ?? "").toContain("Échap");
  });
});

describe("la manette conduit le même focus", () => {
  const avecManette = (props: Partial<React.ComponentProps<typeof Menu>> = {}) => {
    let manette: ((a: MenuAction) => void) | null = null;
    menu({ onPad: (h) => (manette = h), ...props });
    return (a: MenuAction) => act(() => manette?.(a));
  };

  it("descend, valide et revient", () => {
    const onEnter = vi.fn();
    const onClose = vi.fn();
    const presser = avecManette({
      onClose,
      rubriques: rubriques({
        jeux: [
          { id: "a", label: "A", onEnter: () => {} },
          { id: "b", label: "B", onEnter },
        ],
      }),
    });
    presser("down");
    expect(document.activeElement?.id).toBe("item-b");
    presser("confirm");
    expect(onEnter).toHaveBeenCalledTimes(1);
    presser("back");
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  /** Une fiche de jeu à trois choix, dont `grise` ne se coche pas. */
  const troisChoix = (grise: string | null, coche?: string) =>
    rubriques({
      jeux: [
        {
          id: "game0",
          label: "Zelda",
          fiche: {
            consequence: "c",
            agir: "Lancer",
            annuler: "Revenir à la liste",
            choix: ["a", "b", "c"].map((id) => ({ id, label: id, disabled: id === grise })),
            coche,
            onAgir: () => {},
          },
        },
      ],
    });

  it("← → dans une fiche sautent un choix grisé (« ma sauvegarde » sans sauvegarde, D83)", () => {
    const presser = avecManette({ rubriques: troisChoix("b") });
    presser("confirm");
    expect(document.activeElement?.id).toBe("fiche-a");
    presser("right");
    expect(document.activeElement?.id).toBe("fiche-c");
    expect((document.getElementById("fiche-c") as HTMLInputElement).checked).toBe(true);
    presser("left");
    expect(document.activeElement?.id).toBe("fiche-a");
    expect((document.getElementById("fiche-b") as HTMLInputElement).checked).toBe(false);
  });

  it("le jumeau : sans choix grisé, → s'arrête sur le voisin", () => {
    const presser = avecManette({ rubriques: troisChoix(null) });
    presser("confirm");
    presser("right");
    expect(document.activeElement?.id).toBe("fiche-b");
  });

  it("à l'ouverture, le choix coché n'est jamais un choix grisé", () => {
    const presser = avecManette({ rubriques: troisChoix("b", "b") });
    presser("confirm");
    expect(document.activeElement?.id).toBe("fiche-a");
    expect((document.getElementById("fiche-a") as HTMLInputElement).checked).toBe(true);
  });

  it("Start rend la main au jeu, même dans une fiche", () => {
    const onClose = vi.fn();
    const presser = avecManette({
      onClose,
      initiale: "salle",
      rubriques: rubriques({
        salle: [
          {
            id: "close-game",
            label: "fermer le jeu",
            fiche: {
              consequence: "c",
              agir: "Fermer le jeu",
              annuler: "Continuer à jouer",
              onAgir: () => {},
            },
          },
        ],
      }),
    });
    presser("confirm");
    expect(document.getElementById("fiche")).not.toBeNull();
    presser("jeu");
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

describe("la fermeture", () => {
  it("un focus qui arrive dans la zone de jeu ferme le menu (D30 amendé)", () => {
    const onClose = vi.fn();
    render(
      <>
        <div data-zone-jeu tabIndex={0} id="zone" />
        <Menu rubriques={rubriques()} partie joue appareil="clavier" onClose={onClose} />
      </>,
    );
    expect(onClose).not.toHaveBeenCalled();
    act(() => document.getElementById("zone")!.focus());
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("le jumeau : un focus ailleurs dans la page ne le ferme pas", () => {
    const onClose = vi.fn();
    render(
      <>
        <button type="button" id="ailleurs" />
        <Menu rubriques={rubriques()} partie joue appareil="clavier" onClose={onClose} />
      </>,
    );
    act(() => document.getElementById("ailleurs")!.focus());
    expect(onClose).not.toHaveBeenCalled();
  });

  it("rend le focus à l'ouvreur sans partie", () => {
    const Page = ({ ouvert }: { ouvert: boolean }) => (
      <>
        <button type="button" id="openMenu" />
        {ouvert ? (
          <Menu rubriques={rubriques()} partie={false} joue appareil="clavier" onClose={() => {}} />
        ) : null}
      </>
    );
    const { rerender } = render(<Page ouvert={false} />);
    act(() => document.getElementById("openMenu")!.focus());
    rerender(<Page ouvert />);
    // Le menu nu s'ouvre sur Réglages.
    expect(document.activeElement?.id).toBe("item-sound");
    rerender(<Page ouvert={false} />);
    expect(document.activeElement?.id).toBe("openMenu");
  });

  it("rend le focus à l'ouvreur sans partie, quel qu'il soit, même sans #openMenu", () => {
    // Tenu en main, « La salle » ouvre le menu et #openMenu n'existe pas.
    // L'ouvreur était lu après que le menu eut posé le focus sur sa première
    // ligne : retenu, c'était cette ligne, détachée à la fermeture (relecture
    // finale du 25 novembre 2026).
    const Page = ({ ouvert }: { ouvert: boolean }) => (
      <>
        <button type="button" id="laSalle" />
        {ouvert ? (
          <Menu rubriques={rubriques()} partie={false} joue appareil="clavier" onClose={() => {}} />
        ) : null}
      </>
    );
    const { rerender } = render(<Page ouvert={false} />);
    act(() => document.getElementById("laSalle")!.focus());
    rerender(<Page ouvert />);
    expect(document.activeElement?.id).toBe("item-sound");
    rerender(<Page ouvert={false} />);
    expect(document.activeElement?.id).toBe("laSalle");
  });

  it("tenu en main, se pose hors de l'image et le dit", () => {
    const zone = document.body.appendChild(document.createElement("div"));
    zone.setAttribute("data-zone-jeu", "");
    menu({ place: { lieu: "sous", rect: { x: 0, y: 339, w: 390, h: 505 }, cacheImage: false } });
    const boite = document.getElementById("menu")!;
    expect(boite.dataset.lieu).toBe("sous");
    expect(boite.dataset.imageCachee).toBe("non");
    expect(boite.style.top).toBe("339px");
    expect(getComputedStyle(boite).touchAction).not.toBe("none");
    // Le jumeau du cas suivant : à côté de l'image, elle reste visible.
    expect(zone.hasAttribute(IMAGE_SOUS_MENU)).toBe(false);
    zone.remove();
  });

  // Relecture du 24 novembre 2026 : couché, une image 16:9 ne laisse pas de
  // bande, et le menu couvrait 42 % de l'image vivante. Sur l'écran, il
  // cache l'image le temps du menu, et la rend à sa fermeture.
  it("sur l'écran, cache l'image tant qu'il est ouvert, et la rend", () => {
    const zone = document.body.appendChild(document.createElement("div"));
    zone.setAttribute("data-zone-jeu", "");
    const place = {
      lieu: "ecran",
      rect: { x: 148, y: 0, w: 548, h: 308 },
      cacheImage: true,
    } as const;
    const { unmount } = menu({ place });
    expect(document.getElementById("menu")!.dataset.imageCachee).toBe("oui");
    expect(zone.hasAttribute(IMAGE_SOUS_MENU)).toBe(true);
    // La neige d'une coupure pose et retire sa propre marque : sa fin ne
    // rend pas l'image que le menu cache encore.
    cacherLImage(document)();
    expect(zone.hasAttribute(IMAGE_SOUS_MENU)).toBe(true);
    unmount();
    expect(zone.hasAttribute(IMAGE_SOUS_MENU)).toBe(false);
    zone.remove();
  });

  it("refermé, ne rend pas une image que la neige cache encore", () => {
    const zone = document.body.appendChild(document.createElement("div"));
    zone.setAttribute("data-zone-jeu", "");
    const remontrer = cacherLImage(document);
    const place = {
      lieu: "ecran",
      rect: { x: 148, y: 0, w: 548, h: 308 },
      cacheImage: true,
    } as const;
    menu({ place }).unmount();
    expect(zone.hasAttribute(IMAGE_CACHEE)).toBe(true);
    remontrer();
    zone.remove();
  });

  it("dit à qui regarde que l'image cachée revient, et rien de tel à côté d'elle", () => {
    const place = {
      lieu: "ecran",
      rect: { x: 148, y: 0, w: 548, h: 308 },
      cacheImage: true,
    } as const;
    const { unmount } = menu({ joue: false, place });
    expect(screen.getByText(MENU.regardeCachee)).toBeTruthy();
    expect(screen.queryByText(MENU.regarde)).toBeNull();
    unmount();
    menu({ joue: false, place: { ...place, lieu: "cote", cacheImage: false } });
    expect(screen.getByText(MENU.regarde)).toBeTruthy();
    expect(screen.queryByText(MENU.regardeCachee)).toBeNull();
  });
});

describe("le ▶ après une animation", () => {
  it("se repose sur la ligne qui a le focus quand le fondu finit", () => {
    menu();
    const vus: string[] = [];
    document.addEventListener("focusin", (e) => vus.push((e.target as HTMLElement).id));
    document
      .getElementById("menuPanneau")!
      .dispatchEvent(new Event("animationend", { bubbles: true }));
    expect(vus).toEqual(["item-game0"]);
  });

  it("le jumeau : rien quand le focus est hors du menu", () => {
    render(<button type="button" id="dehors" />);
    menu();
    act(() => document.getElementById("dehors")!.focus());
    const vus: string[] = [];
    document.addEventListener("focusin", (e) => vus.push((e.target as HTMLElement).id));
    document
      .getElementById("menuPanneau")!
      .dispatchEvent(new Event("animationend", { bubbles: true }));
    expect(vus).toEqual([]);
  });
});

describe("la rubrique Salle tient la colonne (M10, K25)", () => {
  const salle = (): Rubrique[] =>
    rubriques({
      salle: [
        {
          id: "signaler",
          label: "Signaler un problème",
          element: (
            <button type="button" id="signalerMenu">
              Signaler un problème
            </button>
          ),
        },
        { id: "leave", label: "quitter la salle", onEnter: () => {} },
      ],
    }).map((r) =>
      r.id === "salle" ? { ...r, tete: <p id="menuQuiChoisit">Nour choisit le jeu.</p> } : r,
    );

  it("dit qui choisit le jeu en tête, et seulement dans sa rubrique", () => {
    menu({ rubriques: salle(), initiale: "salle" });
    expect(document.querySelector("#menuPanneau #menuQuiChoisit")?.textContent).toBe(
      "Nour choisit le jeu.",
    );
    // Le jumeau : une autre rubrique n'a pas cette tête.
    act(() => screen.getByRole("tab", { name: /Jeux/ }).click());
    expect(document.getElementById("menuQuiChoisit")).toBeNull();
  });

  it("pose Signaler comme une ligne, que les flèches atteignent", () => {
    menu({ rubriques: salle(), initiale: "salle" });
    const ligne = document.getElementById("item-signaler");
    expect(ligne?.getAttribute("data-forme")).toBe("composant");
    expect(ligne?.querySelector("#signalerMenu")).not.toBeNull();
    const quitter = document.getElementById("item-leave")!;
    act(() => quitter.focus());
    fireEvent.keyDown(quitter, { key: "ArrowUp" });
    expect(document.activeElement?.id).toBe("signalerMenu");
  });
});

describe("la rubrique Jeux, une console par en-tête (29 novembre 2026)", () => {
  /** Une page qui tient la console ouverte, comme `useConsoleOuverte`. */
  function Jeux({ aide }: { aide?: string }) {
    const [ouverte, setOuverte] = useState<string | null>("gc");
    const basculer = (code: string) => setOuverte((avant) => (avant === code ? null : code));
    const entete = (code: string, label: string, n: number) => ({
      id: `console-${code}`,
      label,
      console: code,
      value: MENU.jeux.compte(n),
      deplie: ouverte === code,
      vignette: <svg className="n3-icone-console" />,
      onEnter: () => basculer(code),
    });
    const jeu = (index: number, console: string, label: string) => ({
      id: `game${index}`,
      label,
      console,
      vignette: <span className="n3-art" />,
      onEnter: () => {},
    });
    const lignes = [
      entete("gc", "GameCube", 2),
      ...(ouverte === "gc" ? [jeu(0, "gc", "Zelda"), jeu(1, "gc", "Mario")] : []),
      entete("wii", "Wii", 1),
      ...(ouverte === "wii" ? [jeu(2, "wii", "Wii Sports")] : []),
    ];
    return (
      <Menu
        rubriques={rubriques().map((r) => (r.id === "jeux" ? { ...r, lignes, aide } : r))}
        initiale="jeux"
        partie
        joue
        appareil="clavier"
        onClose={() => {}}
      />
    );
  }

  it("pose chaque console dans un bloc à sa teinte, et la vignette hors du nom", () => {
    render(<Jeux />);
    const blocs = [...document.querySelectorAll<HTMLElement>("#menuPanneau .n3-menu-groupe")];
    expect(blocs.map((b) => b.dataset.console)).toEqual(["gc", "wii"]);
    expect(blocs[0]!.querySelectorAll("[data-ligne]")).toHaveLength(3);
    const zelda = document.getElementById("item-game0")!;
    const vignette = zelda.querySelector(".n3-menu-vignette");
    expect(vignette?.getAttribute("aria-hidden")).toBe("true");
    expect(vignette?.querySelector(".n3-art")).not.toBeNull();
    // Le nom reste ce qui nomme la ligne.
    expect(document.getElementById(zelda.getAttribute("aria-labelledby")!)?.textContent).toBe(
      "Zelda",
    );
    // L'en-tête se lit avec son nombre de jeux, et dit s'il est ouvert.
    const gc = document.getElementById("item-console-gc")!;
    expect(gc.getAttribute("aria-expanded")).toBe("true");
    expect(gc.getAttribute("aria-labelledby")).toBe("libelle-console-gc valeur-console-gc");
  });

  it("écrit l'aide commune une fois, et en décrit chaque jeu sans aide à lui", () => {
    render(<Jeux aide="Entrée pour choisir la sauvegarde, puis lancer" />);
    const aide = document.getElementById("aide-rubrique-jeux");
    expect(aide?.textContent).toBe("Entrée pour choisir la sauvegarde, puis lancer");
    expect(document.querySelectorAll("#menuPanneau .n3-menu-ligne-aide")).toHaveLength(1);
    expect(document.getElementById("item-game0")?.getAttribute("aria-describedby")).toBe(
      "aide-rubrique-jeux",
    );
    // Le jumeau : un en-tête ne se décrit pas par l'aide d'un jeu.
    expect(document.getElementById("item-console-gc")?.getAttribute("aria-describedby")).toBeNull();
  });

  it("le jumeau : sans aide commune, rien n'est écrit et aucune ligne n'est décrite", () => {
    render(<Jeux />);
    expect(document.getElementById("aide-rubrique-jeux")).toBeNull();
    expect(document.getElementById("item-game0")?.getAttribute("aria-describedby")).toBeNull();
  });

  it("une console qui s'ouvre sous le focus : ↓ part de son en-tête", () => {
    render(<Jeux />);
    const wii = document.getElementById("item-console-wii")!;
    act(() => wii.focus());
    // Entrée active le bouton : les jeux de la GameCube se replient au-dessus.
    act(() => wii.click());
    expect(document.getElementById("item-game0")).toBeNull();
    expect(document.activeElement?.id).toBe("item-console-wii");
    expect(wii.getAttribute("aria-expanded")).toBe("true");
    // Seul l'en-tête qui a le focus est dans la tabulation.
    const tabulables = [
      ...document.querySelectorAll<HTMLElement>("#menuPanneau [id^=item-]"),
    ].filter((el) => el.tabIndex === 0);
    expect(tabulables.map((el) => el.id)).toEqual(["item-console-wii"]);
    fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
    expect(document.activeElement?.id).toBe("item-game2");
  });
});
