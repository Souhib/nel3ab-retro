import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import manifest from "../../../consoles/consoles.json";
import { IconeConsole } from "../components/ConsoleLancement";
import {
  aLEssai,
  appareilsDe,
  CONSOLE_CODES,
  CONSOLES,
  consoleLabel,
  consoleLue,
  formatAttendu,
  seulDe,
  launchable,
  preparable,
  smoothArt,
  usesProInput,
} from "./consoles";

/** Le garde entre couches côté page (ADR D22).
 *
 * La liste et les capacités se LISENT dans le manifeste. Ce que la page dessine
 * encore à la main, la petite console de chaque rangée et le nom du plan du
 * salon, est comparé au fichier: une console ajoutée au seul manifeste rougit
 * ces essais au lieu de s'afficher sans rien dire. */
it("range les consoles du manifeste dans son ordre, puis le rayon « à classer »", () => {
  expect(CONSOLE_CODES).toEqual(manifest.consoles.map((one) => one.code));
  expect(CONSOLES.map((one) => one.code)).toEqual([...CONSOLE_CODES, "?"]);
});

it("garde les noms d'étagère d'avant, la Xbox 360 et les PlayStation sans mention", () => {
  // La Xbox 360 perd la mention « expérimental » le 22 novembre 2026, à la
  // demande du propriétaire, après une partie de Sonic de douze minutes et demie
  // sans gel sous X11. Les trois PlayStation entrent le 2 décembre 2026 après
  // la Xbox 360, à l'essai (décisions D1 et D3 du chantier PlayStation) : les
  // rangées d'avant gardent leur place. Elles perdent « à l'essai » le
  // 4 décembre 2026, à la demande du propriétaire, après la preuve d'une vraie
  // salle du 3. La Switch 2 la garde : le jumeau qui prouve que la page lit
  // encore le drapeau.
  expect(CONSOLES.map((one) => one.label)).toEqual([
    "GameCube",
    "Wii",
    "Switch",
    "Switch 2 à l'essai",
    "Xbox 360",
    "PlayStation 2",
    "PlayStation 3",
    "PlayStation 4",
    "à classer",
  ]);
  expect(consoleLabel("ps3")).toBe("PlayStation 3");
  expect(consoleLabel("x360")).toBe("Xbox 360");
  expect(consoleLabel("?")).toBe("à classer");
  expect(consoleLabel("nes")).toBe("nes");
});

it("ne dit la mention que par le drapeau, jamais dans un nom ou une note", () => {
  // Un nom ou une note qui porte le statut ment le jour où le drapeau change:
  // le 22 novembre 2026, la note de la Xbox 360 disait encore « expérimentale ».
  expect(manifest.consoles.length).toBeGreaterThan(0);
  for (const one of manifest.consoles) {
    expect(`${one.label} · ${one.note}`, one.code).not.toMatch(/exp[ée]riment/i);
  }
  // Le jumeau: la mention de la Switch 2 vient bien du drapeau, ajoutée ici.
  expect(manifest.consoles.find((one) => one.code === "switch2")?.experimental).toBe(true);
  expect(consoleLabel("switch2")).toMatch(/à l'essai/);
  // La page suit le drapeau du manifeste pour chaque console, sans liste à
  // elle : les trois PlayStation y sont entrées à l'essai le 2 décembre 2026,
  // et en sont sorties le 4.
  for (const one of manifest.consoles) expect(aLEssai(one.code), one.code).toBe(one.experimental);
  expect(CONSOLE_CODES.filter(aLEssai)).toEqual(["switch2"]);
  // Le jumeau négatif : aucune autre console, ni un code inconnu, n'est à l'essai.
  expect(
    ["gc", "wii", "switch", "x360", "ps2", "ps3", "ps4", "?", "zzz", undefined].map(aLEssai),
  ).toEqual([false, false, false, false, false, false, false, false, false, false]);
});

it("lit les appareils et le joueur seul comme le salon", () => {
  // `allowed_devices` et `CONSOLES.solo` du salon lisent les mêmes champs.
  expect(appareilsDe("wii")).toEqual([1, 0, 2, 3]);
  expect(appareilsDe("gc")).toEqual([0]);
  expect(appareilsDe("?")).toEqual([]);
  expect(seulDe("switch2")).toBe(true);
  expect(["gc", "wii", "switch", "x360", "ps2", "ps3", "ps4", "?"].map(seulDe)).toEqual([
    false,
    false,
    false,
    false,
    false,
    false,
    false,
    false,
  ]);
  // La trame Pro n'a qu'un appareil, la manette de la salle (D11).
  expect(["ps2", "ps3", "ps4"].map(appareilsDe)).toEqual([[4], [4], [4]]);
});

it("sépare les sens de l'ancien isSwitchConsole", () => {
  // La trame Pro: les deux Switch comme avant, la Xbox 360, et les trois
  // PlayStation (D11 : Croix, Rond, Carré et Triangle aux places A, B, X, Y).
  expect(
    ["gc", "wii", "switch", "switch2", "x360", "ps2", "ps3", "ps4", "?"].map(usesProInput),
  ).toEqual([false, false, true, true, true, true, true, true, false]);
  // L'image lissée: les jaquettes à fiche, pas les bannières.
  expect(
    ["gc", "wii", "switch", "switch2", "x360", "ps2", "ps3", "ps4", "?"].map(smoothArt),
  ).toEqual([false, false, true, true, true, true, true, true, false]);
  // La préparation: les consoles jouables du manifeste, pas « ? ». La PS2
  // depuis le 3 décembre 2026, jouée à deux au labo (D3).
  expect(CONSOLE_CODES.filter(preparable)).toEqual([
    "gc",
    "wii",
    "switch",
    "switch2",
    "x360",
    "ps2",
    "ps3",
    "ps4",
  ]);
  expect(preparable("?")).toBe(false);
});

it("lit le format attendu de chaque console dans le manifeste", () => {
  // Décidé le 24 novembre 2026 : la place du panneau du bureau s'y décide
  // avant la première image (`baseDuPanneau` de lib/cadre).
  expect(formatAttendu("gc")).toEqual({ width: 4, height: 3 });
  expect(formatAttendu("wii")).toEqual({ width: 4, height: 3 });
  expect(formatAttendu("switch")).toEqual({ width: 16, height: 9 });
  expect(formatAttendu("switch2")).toEqual({ width: 16, height: 9 });
  expect(formatAttendu("x360")).toEqual({ width: 16, height: 9 });
  // Ce que le flux porte, pas ce que le jeu montre (D5) : un jeu PS2 en 4:3
  // arrive entre deux bandes noires dans la sortie 1280x720 de Sway.
  expect(formatAttendu("ps2")).toEqual({ width: 16, height: 9 });
  expect(formatAttendu("ps3")).toEqual({ width: 16, height: 9 });
  expect(formatAttendu("ps4")).toEqual({ width: 16, height: 9 });
  // Chaque console du manifeste en a un qui se lit : une console ajoutée
  // sans format rougit ici.
  for (const one of manifest.consoles) expect(formatAttendu(one.code), one.code).not.toBeNull();
  // Le jumeau négatif : un disque muet et un code inconnu n'en ont pas.
  expect([formatAttendu("?"), formatAttendu("nes"), formatAttendu(undefined)]).toEqual([
    null,
    null,
    null,
  ]);
});

it("grise une console décrite mais pas jouable, et pas un disque muet", () => {
  // Plus aucune console du manifeste n'est grisée depuis le 3 décembre 2026,
  // quand la PS2 est devenue jouable (D3). La Xbox 360 l'était jusqu'au
  // 21 novembre 2026, la PS2 du 2 au 3 décembre.
  expect(CONSOLE_CODES.filter((code) => !launchable(code))).toEqual([]);
  // Le jumeau: la page lit la valeur du manifeste, pas la présence d'une
  // entrée. La PS2 remise à faux le temps d'un essai est grisée, et elle seule.
  const ps2 = manifest.consoles.find((one) => one.code === "ps2");
  if (ps2 === undefined) throw new Error("ps2 absente du manifeste");
  const avant = ps2.playable;
  ps2.playable = false;
  try {
    expect(CONSOLE_CODES.filter((code) => !launchable(code))).toEqual(["ps2"]);
    expect(preparable("ps2")).toBe(false);
  } finally {
    ps2.playable = avant;
  }
  // « ? » garde son chemin en deux pressions, le worker décide.
  expect(launchable("?")).toBe(true);
  expect(launchable("gc")).toBe(true);
});

it("pose la petite console de chaque console du manifeste, et chacune la sienne", () => {
  // La petite console que la page MONTRE, devant le titre de chaque rangée,
  // dans le menu et sur la fiche (`IconeConsole`, ADR D58). Jusqu'au
  // 2 décembre 2026, cet essai exigeait une icône XMB par console
  // (`ConsoleIcon`), qu'aucune page ne montait plus depuis le 24 novembre :
  // il passait pendant qu'une console sans dessin n'avait pas de petite
  // console, sans que rien ne le dise (`estDessinee` rend `null`).
  const drawn = (console: string) => renderToStaticMarkup(<IconeConsole console={console} />);
  for (const code of CONSOLE_CODES) {
    expect(drawn(code), `${code} n'a pas de petite console`).toMatch(/^<svg[^>]* data-console=/);
  }
  expect(new Set(CONSOLE_CODES.map(drawn)).size).toBe(CONSOLE_CODES.length);
  // Le jumeau: un disque muet et un code inconnu n'en ont pas.
  expect([drawn("?"), drawn("zzz")]).toEqual(["", ""]);
});

it("nomme chaque console du manifeste sur le plan du salon", () => {
  for (const code of CONSOLE_CODES) {
    expect(consoleLue(code), code).not.toBe("CONSOLE NON LUE");
  }
  expect(consoleLue("switch")).toBe("SWITCH");
  expect(consoleLue("gc")).toBe("GAMECUBE");
  // Le jumeau: un disque muet reste dit comme tel.
  expect(consoleLue("?")).toBe("CONSOLE NON LUE");
  expect(consoleLue(undefined)).toBeNull();
});
