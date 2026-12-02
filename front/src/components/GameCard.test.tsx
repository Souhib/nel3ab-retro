import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { GameCard } from "./GameCard";
it("affiche les capacités vérifiées et distingue les huit joueurs du jeu des quatre places", () => {
  render(
    <GameCard
      game={{
        index: 0,
        name: "Mario Party 7",
        console: "gc",
        guide: {
          players: 8,
          allowed: [0],
          devices: ["Manette GameCube"],
          source: "https://www.nintendo.com/",
          checked: "2026-09-07",
          multiplayer: "Huit personnes partagent quatre manettes.",
          note: "Microphone indisponible.",
          actions: {},
        },
      }}
    />,
  );
  expect(screen.getByText("1 à 4 joueurs dans la salle")).toBeInTheDocument();
  expect(screen.getByText(/Huit personnes/)).toBeInTheDocument();
  expect(screen.getByRole("link")).toHaveAttribute("href", "https://www.nintendo.com/");
});
it("ne donne pas de capacité inventée à un jeu sans guide, et ne dit pas « non vérifié »", () => {
  // B5 : la fiche ne dit que ce qu'on sait. Les appareils viennent de la
  // console (le manifeste), le nombre de joueurs et les commandes du guide.
  const { container } = render(<GameCard game={{ index: 0, name: "Mod", console: "wii" }} />);
  expect(container.textContent).not.toMatch(/non vérifi/);
  expect(container.textContent).not.toMatch(/joueurs/);
  expect(container.querySelector("details")).toBeNull();
  expect(screen.queryByRole("link")).toBeNull();
  expect(container.textContent).toMatch(/Wiimote et Nunchuk/);
});

it("nomme l'appareil par console, même sans guide", () => {
  for (const [console, nom] of [
    ["gc", "manette GameCube"],
    ["switch", "manette Pro"],
    ["x360", "manette Xbox 360"],
    ["ps2", "manette PlayStation 2"],
    ["ps3", "manette PlayStation 3"],
    ["ps4", "manette PlayStation 4"],
  ]) {
    const { unmount } = render(<GameCard game={{ index: 0, name: "Jeu", console }} />);
    expect(screen.getByText(nom), console).toBeInTheDocument();
    unmount();
  }
  // Le jumeau : un code inconnu n'a aucun appareil, et rien ne s'invente.
  const { container } = render(<GameCard game={{ index: 0, name: "Jeu", console: "?" }} />);
  expect(container.querySelector(".n3-game-facts")?.textContent).toBe("");
});

/** Une fiche de jeu Pro, telle que `game_controls.py` l'écrit pour Mario Tennis Aces. */
function proGame(console: string) {
  return {
    index: 0,
    name: "Jeu Pro",
    console,
    guide: {
      players: 4,
      allowed: [4],
      devices: ["Manette Pro"],
      source: "https://www.nintendo.com/",
      note: "Commandes standard.",
      actions: { "4": { A: "Frapper", ZR: "Instinct", PLUS: "Pause", "lx+": "Aller à droite" } },
    },
  };
}

it("la fiche d'un jeu Switch nomme la manette Pro, jamais la manette GameCube", () => {
  // Trouvé par l'audit du 22 novembre 2026: `padLabel(4)` retombait sur la
  // GameCube, faute de connaître la manette Pro.
  const { container } = render(<GameCard game={proGame("switch")} />);
  expect(container.textContent).not.toMatch(/GameCube/);
  expect(screen.getByText("manette Pro")).toBeInTheDocument();
  expect(screen.getByText("Repères · manette Pro")).toBeInTheDocument();
  // Les commandes sous les noms du configurateur Switch, pas ceux de la trame.
  expect(screen.getByText("ZR · gâchette droite")).toBeInTheDocument();
  expect(screen.getByText("+ · pause")).toBeInTheDocument();
  expect(screen.getByText("Stick gauche · droite")).toBeInTheDocument();
});

it("la fiche d'un jeu Xbox 360 parle Xbox", () => {
  const { container } = render(<GameCard game={proGame("x360")} />);
  expect(container.textContent).not.toMatch(/GameCube|manette Pro/);
  expect(screen.getByText("Repères · manette Xbox 360")).toBeInTheDocument();
  expect(screen.getByText("RT · gâchette droite")).toBeInTheDocument();
  expect(screen.getByText("Start")).toBeInTheDocument();
});

it("la fiche d'un jeu PS3 parle PlayStation, et sa source n'est pas Nintendo", () => {
  // Le lien disait « Source Nintendo » pour tout guide : un guide pris sur
  // le site de PlayStation l'aurait attribué à Nintendo (2 décembre 2026).
  const jeu = proGame("ps3");
  jeu.guide.source = "https://www.playstation.com/fr-fr/games/naruto-shippuden/";
  const { container } = render(<GameCard game={jeu} />);
  expect(container.textContent).not.toMatch(/GameCube|manette Pro|Xbox|Nintendo/);
  expect(screen.getByText("Repères · manette PlayStation 3")).toBeInTheDocument();
  expect(screen.getByText("R2 · gâchette droite")).toBeInTheDocument();
  expect(screen.getByText("Croix")).toBeInTheDocument();
  expect(screen.getByRole("link").textContent).toBe("Source PlayStation");
});

it("le jumeau : une source Nintendo reste dite Nintendo, une autre par son adresse", () => {
  for (const [source, dit] of [
    ["https://www.nintendo.com/fr-fr/Assistance/", "Source Nintendo"],
    [
      "https://csassets.nintendo.com/noaext/image/private/t_KA_PDF/Wii_Mario_Kart",
      "Source Nintendo",
    ],
    ["https://www.example.org/guide", "Source example.org"],
  ]) {
    const jeu = proGame("switch");
    jeu.guide.source = source;
    const { unmount } = render(<GameCard game={jeu} />);
    expect(screen.getByRole("link").textContent, source).toBe(dit);
    unmount();
  }
});

it("la fiche d'un jeu GameCube garde la manette GameCube, et un code inconnu le dit", () => {
  // Le jumeau: la GameCube reste nommée là où elle est vraie.
  render(
    <GameCard
      game={{
        index: 0,
        name: "Melee",
        console: "gc",
        guide: { allowed: [0], source: "", note: "", actions: {} },
      }}
    />,
  );
  expect(screen.getByText("manette GameCube")).toBeInTheDocument();
  const { container } = render(
    <GameCard
      game={{
        index: 1,
        name: "Mod",
        console: "wii",
        guide: { allowed: [7], source: "", note: "", actions: {} },
      }}
    />,
  );
  expect(container.textContent).toMatch(/appareil 7 inconnu/);
  expect(container.textContent).not.toMatch(/GameCube/);
});

it("en salle Pro, le réglage Wii passé en `kind` ne change pas l'appareil de la fiche", () => {
  // `App` passe `kind={pad}`, le réglage Wii de 0 à 3, à la fiche de toute
  // salle. Une salle Switch n'a qu'un appareil, la manette Pro: sans cette
  // règle, la fiche dirait « appareil 1 inconnu » et perdrait ses repères.
  const { container } = render(<GameCard game={proGame("switch")} kind={1} />);
  expect(screen.getByText("Repères · manette Pro")).toBeInTheDocument();
  expect(screen.getByText("ZR · gâchette droite")).toBeInTheDocument();
  expect(container.textContent).not.toMatch(/inconnu|Wiimote/);
});

it("le jumeau Wii: là, `kind` choisit bien l'appareil de la fiche", () => {
  render(
    <GameCard
      game={{
        index: 2,
        name: "Jeu Wii",
        console: "wii",
        guide: {
          allowed: [1, 0],
          source: "",
          note: "",
          actions: { "1": { A: "Sauter" }, "0": { A: "Courir" } },
        },
      }}
      kind={1}
    />,
  );
  expect(screen.getByText("Repères · Wiimote et Nunchuk")).toBeInTheDocument();
  expect(screen.getByText("Sauter")).toBeInTheDocument();
  expect(screen.queryByText("Courir")).toBeNull();
});
