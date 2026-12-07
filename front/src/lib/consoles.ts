/**
 * Les consoles, telles que la salle les range.
 *
 * Lues dans `consoles/consoles.json`, à la racine du dépôt (ADR D22), et non plus
 * recopiées ici. Le worker, le salon et la boîte noire lisent le même fichier ou
 * sont vérifiés contre lui. Le fichier entre dans l'empreinte de la page
 * (`stamp.mjs`): le changer sans reconstruire la page rougit la porte.
 *
 * Le code vient du disque, lu par `dolphin-tool`, ou de la fiche d'un jeu: voir
 * `emulator::disc`. Ici on ne fait que le nommer et l'ordonner pour l'écran.
 *
 * L'ordre est celui du manifeste: c'est celui qu'une étagère a. Une console
 * qui arrive se range APRÈS les autres, même si elle est sortie avant: la Xbox
 * 360 après la Switch 2, puis la PS2, la PS3 et la PS4 le 2 décembre 2026. Les
 * essais du worker et du salon comptent les consoles par leur rang, et une
 * rangée qui changerait de place déplacerait l'œil de qui connaît l'étagère.
 * Un tri alphabétique ferait bouger les dossiers le jour où une console
 * arrive.
 */
import manifest from "../../../consoles/consoles.json";

/** Une console du manifeste, avec ce que la page en lit. */
type Described = (typeof manifest.consoles)[number];

const DESCRIBED: readonly Described[] = manifest.consoles;

function described(code: string | undefined): Described | undefined {
  return DESCRIBED.find((one) => one.code === code);
}

/** Ce qu'un code de console vaut à l'écran, dans l'ordre d'affichage. */
export const CONSOLES: readonly { code: string; label: string; note: string }[] = [
  ...DESCRIBED.map((one) => ({
    code: one.code,
    // « à l'essai » vient du drapeau, pas du nom: le salon et le worker lisent
    // le même nom, et un nom qui porte un statut finit par mentir sur lui.
    // « (expérimental) » jusqu'au 24 novembre 2026 : le mot d'un laboratoire,
    // pas celui d'une borne (chantier menus, B3).
    label: one.experimental ? `${one.label} à l'essai` : one.label,
    note: one.note,
  })),
  // Un disque dont l'outil n'a pas su dire la console. Il a quand même son
  // dossier: le cacher ferait disparaître un jeu de la salle sans rien dire, et
  // un jeu qu'on ne voit plus est pire qu'un jeu mal rangé. Il n'est pas dans le
  // manifeste: c'est une réponse du disque, pas une console.
  { code: "?", label: "à classer", note: "le disque n'a pas dit de quelle console il est" },
];

/** Les codes du manifeste, sans « ? ». */
export const CONSOLE_CODES: readonly string[] = DESCRIBED.map((one) => one.code);

/** Le nom d'une console, ou son code faute de mieux. */
export function consoleLabel(code: string): string {
  return CONSOLES.find((one) => one.code === code)?.label ?? code;
}

/** Le nom court, sans la mention « expérimental »: celui des plans et des marques. */
export function consoleName(code: string | undefined): string | null {
  return described(code)?.label ?? null;
}

/** Le dossier où le worker range la sauvegarde personnelle d'un jeu de cette
 * console : celui de son moteur pour une console interne (la GameCube et la
 * Wii partagent la racine de Dolphin, et deux fichiers qui se nettoient
 * pareil y mènent au même dossier, `main.rs`), la console elle-même pour une
 * console d'adaptateur, qui a sa racine. Le salon range ses sauvegardes de la
 * même façon (`sauvegardes.Trouvee.famille`, `presence`). Un code inconnu
 * reste lui-même. Une valeur qui se compare, jamais un texte de l'écran. */
export function familleDeSauvegarde(code: string): string {
  const une = described(code);
  return une?.form.kind === "internal" ? une.engine : code;
}

/** Le moteur qui fait tourner la console, d'après le manifeste (`engine`):
 * « dolphin », « ryubing », « eden », « xenia », « pcsx2 », « rpcs3 »,
 * « shadps4 ». Nul pour un code inconnu. Lu
 * pour ne donner un chiffre mesuré que là où il a été mesuré
 * (`mots.prixImageLegere`). */
export function moteurDe(code: string | undefined): string | null {
  return described(code)?.engine ?? null;
}

/** La console parle la trame de manette Pro: pavé tactile, écran de liaison,
 * blocage des entrées pendant la configuration. Le premier sens de l'ancien
 * `isSwitchConsole`. */
export function usesProInput(code: string | undefined): boolean {
  return described(code)?.input === "pro";
}

/** L'image du jeu est une vraie illustration, à lisser, et non une bannière en
 * pixels. Le second sens de l'ancien `isSwitchConsole`. */
export function smoothArt(code: string | undefined): boolean {
  return described(code)?.art === "sidecar";
}

/** Le format d'image que la console annonce (`format` du manifeste, « 4:3 »
 * ou « 16:9 »), en largeur et hauteur de ses proportions : `{ width: 16,
 * height: 9 }`. Nul pour un code inconnu, « ? » compris. La salle du bureau
 * y décide la place du panneau de commande AVANT la première image
 * (`lib/cadre`, `baseDuPanneau`), pour que l'image qui arrive ne déplace
 * rien (24 novembre 2026). */
export function formatAttendu(code: string | undefined): { width: number; height: number } | null {
  const lu = /^(\d+):(\d+)$/.exec(described(code)?.format ?? "");
  if (!lu) return null;
  const width = Number(lu[1]);
  const height = Number(lu[2]);
  return width > 0 && height > 0 ? { width, height } : null;
}

/** Le salon sait préparer ce jeu: une console du manifeste qu'on peut lancer. */
export function preparable(code: string | undefined): boolean {
  return described(code)?.playable === true;
}

/** Faux pour une console décrite mais pas encore jouable, comme la Xbox 360
 * avant le 21 novembre 2026, et la PS2 du 2 au 3 décembre 2026. Aucune ne
 * l'est depuis.
 *
 * Un code que le manifeste ne connaît pas, « ? » compris, reste lançable par le
 * chemin en deux pressions: c'est le worker qui décide, comme avant. */
export function launchable(code: string | undefined): boolean {
  return described(code)?.playable !== false;
}

/** Ce que le disque a répondu, en clair, pour l'étiquette d'une cartouche.
 *
 * « ? » n'est pas « gc »: le type le dit lui-même, et ce dépôt a déjà vu un
 * glyphe seul se lire comme une panne. On écrit donc la phrase entière. Venue
 * de l'ancien dessin « plan » de l'avant-salle, retiré le 24 novembre 2026.
 */
export function consoleLue(code: string | undefined): string | null {
  if (!code) return null;
  // Le nom vient du manifeste des consoles. Cette fonction en tenait une copie
  // de deux noms, et affichait « CONSOLE NON LUE » pour une Switch, que le
  // disque avait pourtant bien dite (audit du 20 novembre 2026).
  return consoleName(code)?.toUpperCase() ?? "CONSOLE NON LUE";
}

/** Vrai pour une console que la salle garde à l'essai (le drapeau
 * `experimental` du manifeste) : la Switch 2 seule depuis le 4 décembre 2026.
 * Les trois PlayStation l'ont été du 2 au 4 décembre 2026. Aucune liste ici :
 * la page suit le drapeau. */
export function aLEssai(code: string | undefined): boolean {
  return described(code)?.experimental === true;
}

/** Les appareils qu'une préparation propose pour cette console, lus dans le
 * manifeste comme le salon le fait (`CONSOLES.devices`). Vide pour un code
 * inconnu, « ? » compris. */
export function appareilsDe(code: string | undefined): readonly number[] {
  return described(code)?.devices ?? [];
}

/** Vrai quand la salle ne valide qu'un joueur pour cette console, comme
 * `CONSOLES.solo` du salon : la préparation ne compte alors que le chef. */
export function seulDe(code: string | undefined): boolean {
  return described(code)?.players === 1;
}
