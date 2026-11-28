/**
 * The picture: socket, decoder, schedule, and the two watchdogs that keep them
 * honest.
 *
 * Every rule here was paid for. The comments say what by, because the code alone
 * cannot: each one looks removable until you know which failure it answers.
 */
import {
  SLACK_CEILING,
  SLACK_START,
  Window,
  isStarved,
  trouDeLaLiaison,
  margeDeLAdresse,
  periodeDesInstants,
  pasDeMarge,
  pacingGaveUp,
  roomFor,
  steer,
} from "./clock";
import { codecOf, hasIdr } from "./annexb";
import { boiteJuste, decouvrir, lever } from "./couverture";
import { Pic, Serie, arrondi, rang } from "./fenetre";
import { under } from "../lib/base";
import type { Marge } from "./clock";

export type { Marge };

/** How long without a byte before the connection is presumed dead.
 *
 * A reconnection that waits for `onclose` is not enough: the server dropped a
 * viewer on a broken pipe and the TLS proxy in front kept the browser's socket
 * open, so the page was never told and sat on its last painted frame for good. A
 * live socket that has gone quiet looks exactly like a working one. */
const SILENCE_LIMIT = 2000;

/** How long a socket has to finish closing before the page stops waiting.
 *
 * `close()` starts a handshake and `onclose` fires when the other end answers.
 * When nobody answers — a server that never reads, a proxy that swallows it —
 * every recovery that ends in "close and reconnect" is dead. Measured exactly
 * that: the escalation fired, the socket never closed, the page sat there. */
const CLOSING_LIMIT = 1000;

/** How long a rebuilt decoder waits for a key frame before rejoining. */
const KEY_FRAME_PATIENCE = 3000;

/** No refresh for this long means nobody is painting.
 *
 * MEASURED on a real tab that had been switched away from: no refresh at all,
 * four frames painted in three minutes, while sixty access units a second still
 * went into a decoder that drained twenty-four. Its backlog reached 1564 chunks
 * and the stream was 23 SECONDS behind. Coming back could never recover.
 *
 * The rule is not about tabs. The decoder exists to feed the screen; when the
 * screen stops asking, feeding it is what makes coming back impossible. */
const PAINTING_STOPPED = 250;

/** How far behind the decoder may fall before it is given no more work. */
export const MAX_BACKLOG = 10;

/* Il n'y a PLUS de taille de file constante ici, et c'est le sujet de
   `roomFor`: la file doit contenir ce que l'horaire fait attendre, donc sa taille
   se calcule au lieu de s'écrire. La constante précédente valait huit images, et
   le plafond de marge est passé de 60 à 180 ms sans qu'elle bouge: les images
   arrivaient à l'heure et étaient jetées avant leur tour. */

const SOURCE_FRAME = 16.667;
const KEY_FRAME_PLEASE = 1;

type Held = { frame: VideoFrame; capturedMs: number; decodedAt: number };

/** Combien d'images entre deux sondes de luminosité.
 *
 * Trente, soit deux mesures par seconde à soixante images. La relecture force
 * une synchronisation avec la carte graphique; la faire à chaque image serait
 * payer soixante fois pour une réponse qui change en secondes.
 */
const PROBE_EVERY = 30;

/** La taille de la toile de sonde. Huit sur huit: soixante-quatre pixels
 * suffisent à distinguer du noir d'une image, et une relecture de 256 octets est
 * ce qu'on peut demander de plus petit sans que le coût soit la synchronisation
 * elle-même. */
const PROBE_SIDE = 8;

/** À partir de quelle luminosité moyenne on considère qu'il y a une image.
 *
 * Vingt-quatre sur 255, mesuré le 31 août 2026 sur la vraie salle: un jeu qui
 * tourne donne 109, et le démarrage de Dolphin donne moins de 12. Le seuil est
 * au dixième de l'échelle, loin des deux.
 */
const DARK_LEVEL = 24;

/** Combien d'images du nouveau flux on sonde avant d'abandonner.
 *
 * Neuf cents, soit quinze secondes. Un jeu a le droit de commencer sur du noir —
 * une introduction, un fondu — et un écran de chargement qui ne partirait jamais
 * serait pire que celui qui part trop tôt. Le plafond de soixante secondes du
 * côté de la page reste, celui-ci ne fait qu'arrêter de PAYER la sonde.
 */
const PROBE_WINDOW = 900;
/** La fenêtre d'allure, en millisecondes: deux secondes quel que soit le rythme de rendu. */
const PACE_WINDOW_MS = 2000;

/** Combien d'écarts entre instants de capture il faut pour dire la cadence de la source. */
const SOURCE_GAPS_NEEDED = 30;

/** La cadence de la source, ou zéro quand trop peu d'écarts la mesurent.
 *
 * Jamais la cadence de l'écran à la place: un chiffre de repli publié comme
 * une mesure a fait lire 250 images par seconde pendant un gel. */
export function sourceRate(gaps: number, medianGapMs: number): number {
  return gaps < SOURCE_GAPS_NEEDED || medianGapMs <= 0 ? 0 : 1000 / medianGapMs;
}

/** Depuis combien de millisecondes, ou `null` pour « jamais ». */
function ecoule(at: number | null): number | null {
  return at === null ? null : performance.now() - at;
}

export type VideoStats = {
  painted: number;
  shown: number;
  undecoded: number;
  stalls: number;
  restarts: number;
  keyFramesAsked: number;
  slackMs: number;
  starved: number;
  /** L'allure a renoncé: le lien ne porte pas ce flux. */
  overloaded: boolean;
  /** Images décodées jamais peintes, des deux sortes ci-dessous. */
  skipped: number;
  /** Jetées par RATTRAPAGE : arrivées après leur heure, quand la suivante
   * était déjà due. L'horaire était trop tôt pour elles. */
  caughtUp: number;
  /** Jetées par DÉBORDEMENT : la file était pleine avant leur tour.
   * L'horaire était trop tard pour la file (le 17 août 2026). */
  overflowed: number;
  /** La règle de marge en service : la nouvelle, ou `?marge=ancienne`. */
  marge: Marge;
  connected: boolean;
  reconnects: number;
  /** Images peintes DEPUIS la dernière reconnexion.
   *
   * `painted` compte depuis l'ouverture de la page et ne repart jamais à zéro.
   * Il ne sert donc à rien pour répondre à « le nouveau flux est-il arrivé ? »:
   * l'ancien en peint encore soixante avant que sa socket ne tombe. */
  paintedSince: number;
  /** Vrai quand un redémarrage a été DEMANDÉ et n'est pas encore arrivé.
   *
   * Dit par la page, pas deviné: changer de jeu arrête le worker, mais pas dans
   * la seconde, et l'ancien flux continue de peindre pendant ce temps. Aucun
   * compteur ne distingue « il peint encore l'ancien jeu » de « le nouveau est
   * arrivé », et les deux heuristiques essayées — trente images, une
   * reconnexion — se trompaient toutes les deux. Celui qui SAIT qu'un
   * redémarrage arrive est celui qui l'a demandé. */
  awaitingRestart: boolean;
  /** L'image est-elle encore noire, dans la fenêtre où la question se pose ?
   *
   * Faux pendant une partie: la sonde ne tourne pas, donc il n'y a pas de
   * réponse, et une absence de réponse ne doit pas retenir un écran. */
  dark: boolean;
  /** Ce que la sonde coûte, en millisecondes. Publié pour que ce soit vérifiable
   * plutôt que promis. */
  probeMs: { p50: number; p95: number; max: number };
  heldRefreshes: { p05: number; p50: number; p95: number };
  waitMs: { p50: number; p95: number };
  gapMs: { p50: number; p95: number; max: number };
  /** De combien la liaison est irrégulière, en millisecondes. Zéro sur une bonne
   * liaison, et c'est ce que la page ajoute à son tampon. */
  jitterMs: number;
  /** Combien d'images la file peut retenir en ce moment, calculé d'après la
   * marge. À comparer avec `backlog`, qui dit combien elle en tient. */
  room: number;
  /** La taille de la dernière image décodée, en pixels. Zéro avant la première.
   *
   * Ce que le DÉCODEUR a produit, et non ce qu'on a demandé: c'est la seule
   * mesure qui ne peut pas mentir sur ce qui arrive vraiment. */
  picture: { width: number; height: number };
  /** Vrai quand cette page prend le flux réduit. */
  half: boolean;
  /** La salle a refusé le demi-format pour l'image de ce jeu. */
  halfDenied: boolean;
  /** À quelle cadence la SOURCE produit, lue sur les instants de capture. Un jeu
   * PAL donne 50; une liaison lente ne la fait pas baisser.
   *
   * Zéro tant qu'il n'y a pas trente écarts pour la mesurer. L'horaire, lui,
   * se rabat sur la cadence de l'écran; ce chiffre-ci ne le fait plus: le
   * 21 novembre 2026, pendant le gel de Sonic, il annonçait 250 images par
   * seconde (l'écran) à une page qui en recevait 0,1. */
  sourceHz: number;
  /** Depuis combien de millisecondes la dernière image est arrivée, ou `null`
   * avant la première. Un gel se lit ici pendant qu'il dure: les écarts de
   * `gapMs` ne comptent qu'entre deux images reçues, donc rien tant que la
   * suivante n'est pas là. */
  sinceArrivalMs: number | null;
  /** Depuis le dernier message de la salle, message vide compris, ou `null`.
   *
   * Un message vide part toutes les 500 ms quand la salle n'a rien d'autre à
   * dire: il prouve qu'elle est là, et rien de plus. C'est la moitié de ce qui
   * distingue un gel de la salle d'une liaison morte (`liaison.ts`). */
  sinceHeardMs: number | null;
  /** Depuis le dernier message qui portait une IMAGE, décodée ou non, ou `null`.
   *
   * Pas `sinceArrivalMs`, qui ne compte que ce qui entre au décodeur: un
   * onglet caché ou un décodeur qui attend son image-clé jettent les images
   * avant lui, et la salle n'y est pour rien. L'autre moitié de la distinction. */
  sinceUnitMs: number | null;
  /** Messages portant une image, reçus depuis que ce flux existe. */
  units: number;
  /** Depuis la dernière image peinte, ou `null` avant la première. */
  sincePaintedMs: number | null;
  /** Depuis l'ouverture de la socket actuelle, `null` quand elle est fermée. */
  sinceOpenedMs: number | null;
  /** Depuis quand la vidéo est coupée, `null` quand elle est ouverte.
   *
   * Compté dès le départ du flux, avant la première ouverture: une salle qui
   * refuse dès l'arrivée est coupée depuis qu'on la demande, pas « depuis
   * toujours ». */
  downForMs: number | null;
  /** Depuis quand ce flux attend des images, `null` quand il est arrêté. */
  sinceStartedMs: number | null;
  refreshHz: number;
  backlog: number;
  fastestLag: number | null;
  /** Le retard que l'horaire ajoute à chaque image, en millisecondes.
   *
   * Ce chiffre-ci et pas l'ancre interne. L'ancre est un instant, exprimé par
   * rapport à l'horloge du WORKER, dont celle du navigateur est décalée de ce
   * qu'elle est: affichée telle quelle elle a donné « -15268 ms » dans le
   * journal d'une séance parfaitement saine, le 17 août 2026. Un nombre affiché
   * sans qu'on ait vérifié ce qu'il mesure est un nombre qui ment.
   *
   * Celui-ci est la gigue plus la marge, borné à `SLACK_CEILING`. Zéro sur une
   * bonne liaison: la page n'attend alors rien du tout. */
  addedMs: number;
};

/** Ce qu'une fenêtre de relevé a vu de pire, PRIS par le relevé de dix
 * secondes et lu sans être pris par un signalement (`fenetre.ts`). Nul veut
 * dire « pas mesuré dans cette fenêtre », jamais zéro. */
export type FenetreVideo = {
  /** Le plus long temps sans nouvelle image peinte, onglet visible, en
   * millisecondes (VID-4). C'est ce que l'œil voit d'un arrêt : une famine
   * compte un épisode, qu'il dure 30 ou 130 ms. Un gel de la salle y entre
   * aussi, une fois fini ; `attente` le dit pendant qu'il dure. */
  arretMs: number | null;
  /** Le plus long intervalle entre deux images d'écran (`requestAnimationFrame`),
   * onglet visible, en millisecondes. Un fil principal bloqué se lit ici ; la
   * liaison, elle, se lit dans `ecarts`. Le 26 novembre 2026, rien ne séparait
   * les deux (chantier 2 de l'audit du 27 novembre, VID-5). */
  ecranMaxMs: number | null;
  /** Les écarts entre deux messages portant une image, datés à leur arrivée
   * sur le fil principal : combien dépassent 100 ms, le plus grand, et il y a
   * combien de millisecondes il s'est fini. Nul sans deux arrivées. */
  ecarts: { plus100: number; pireMs: number; ilYaMs: number } | null;
  /** Combien une image décodée attend dans la file avant d'être peinte, p50 et
   * p95, en millisecondes. Nul sans image peinte. */
  sejourMs: [number, number] | null;
};

/** À partir de quel écart d'arrivée une fenêtre le compte, en millisecondes.
 * Cent : six images à 60 par seconde. Le 26 novembre 2026, chaque fenêtre de
 * dix secondes d'un joueur distant avait un trou de 117 à 166 ms, absent de la
 * capture ; une page du réseau local restait sous 40 ms. */
const ECART_LONG = 100;

/** À partir de combien de tics d'écran par image de la source un retard d'une
 * période se montre au lieu d'être jeté (VID-6). Un et huit dixièmes plutôt
 * que deux : un écran 120 Hz lu à 115 Hz, ou une source à 59 images par
 * seconde, gardent le tic qui reste. Un écran 100 Hz pour 60 images (1,67)
 * n'en a pas assez : y montrer une image en retard décalerait la suivante. */
const TICK_TO_SPARE = 1.8;

/** Combien d'instants d'écran la page garde pour lire sa période : cent
 * vingt intervalles, comme la fenêtre d'avant (VID-7). */
const TICS_LUS = 121;

/** À partir de quel écart l'horaire d'affichage est REPOSÉ plutôt que corrigé,
 * en millisecondes. Voir la raison dans `adjust`. */
const SNAP = 120;

/** Où le choix de format est retenu.
 *
 * Dans le navigateur et pas sur le serveur, parce que c'est une propriété de la
 * LIAISON de cette personne et pas de son compte: la même personne sur le
 * portable du salon et sur le fixe n'a pas le même besoin. */
const HALF_KEY = "nel3ab:half";

function loadHalf(): boolean {
  try {
    return localStorage.getItem(HALF_KEY) === "1";
  } catch {
    return false;
  }
}

function rememberHalf(half: boolean): void {
  try {
    localStorage.setItem(HALF_KEY, half ? "1" : "0");
  } catch {
    // Un navigateur qui refuse le stockage joue quand même; il redemandera.
  }
}

export class VideoStream {
  private socket: WebSocket | null = null;
  private decoder: VideoDecoder | null = null;
  private readonly queue: Held[] = [];
  private readonly lags = new Window(240);
  private readonly gaps = new Window(600);
  /** L'écart entre deux INSTANTS DE CAPTURE, qui mesure la source.
   *
   * Séparé des écarts d'arrivée juste au-dessus, et c'est tout le sujet. Les
   * deux se ressemblent sur une bonne liaison et n'ont rien à voir sur une
   * mauvaise: une source à 60 Hz dont les images arrivent toutes les 26 ms n'est
   * pas une source à 39 Hz. Mesurer la cadence sur les arrivées revenait à
   * croire la seconde, donc à trouver normal un trou qui n'a rien de normal, et
   * à ne pas grandir la marge de quelqu'un qui en avait besoin. */
  private readonly sourceGaps = new Window(600);
  private lastCaptured: number | null = null;
  private readonly holds = new Window(240);
  /** Ce que la sonde de luminosité coûte, en millisecondes. Voir `sampleDark`. */
  private readonly probeMs = new Window(240);
  /** La toile minuscule où l'image est réduite pour être lue. */
  private readonly probe = document.createElement("canvas");
  /** Luminosité moyenne de la dernière image sondée, de 0 à 255. */
  private darkness = 255;
  /** Combien d'images depuis la dernière sonde. */
  private sinceProbe = 0;
  /** Sonde-t-on en ce moment ? Faux pendant une partie, et c'est TOUT le sujet. */
  private probing = false;
  private readonly waits = new Window(240);
  /** Les instants des dernières images d'écran, pour lire sa période
   * (`periodeDesInstants`), et cette période, relue une fois par tic. */
  private readonly ticsEcran: number[] = [];
  private periodeEcran: number | null = null;

  private offset: number | null = null;
  private slackMs = SLACK_START;
  private lipsync = 0;
  private awaitingKey = false;
  private priming = true;
  /** Vrai quand cette page prend le flux réduit.
   *
   * Le worker encode la même image deux fois, en pleine taille et en moitié de
   * chaque côté, et chacun choisit. Ici il n'y a donc qu'une adresse à changer:
   * tout le reste — décodeur, horaire, tampon — travaille pareil sur les deux,
   * parce que la seule chose qui diffère est le nombre de pixels. */
  private half = loadHalf();
  /** De combien la toile est dessinée plus grande que l'image reçue.
   *
   * Posé par la page, qui seule connaît la place disponible. Un nombre lu par la
   * boucle, pas React sur le chemin des images: la règle 8 interdit le second,
   * pas le premier. */
  private prescale = 1;
  /** La taille de la dernière image DÉCODÉE.
   *
   * Retenue à part et surtout pas relue sur la toile: depuis que la toile est
   * dessinée au pas entier, sa taille est un RÉSULTAT du calcul de placement.
   * La publier ferait décider le calcul d'après son propre résultat, et les deux
   * se poursuivraient — mesuré: la toile oscillait entre 608 et 1216 d'une image
   * à l'autre. */
  private decoded = { width: 0, height: 0 };
  /** Appelé quand l'image décodée change de taille : la session relit
   * l'instantané tout de suite, pour que React retaille la toile sans
   * attendre le relevé de 500 ms (`couverture.decouvrir`). */
  onFormat: (() => void) | null = null;
  /** Une levée de la couverture attend que la toile ait la boîte de l'image
   * peinte. Réessayée à chaque tic, et une fois juste après la relecture. */
  private retenue = false;
  private readonly juste = (): boolean => boiteJuste(this.canvas, this.decoded);
  private readonly reessayer = (): void => {
    if (this.retenue) this.retenue = !decouvrir(this.juste);
  };
  private connected = false;

  private lastHeard: number | null = null;
  private lastOutput: number | null = null;
  private lastFed: number | null = null;
  private lastPaintTick: number | null = null;
  private decoderGoneSince: number | null = null;
  private shownAt: number | null = null;
  private lastArrival: number | null = null;
  /** Le dernier message, vide compris. Séparé de `lastHeard`, que le chien de
   * garde remet à zéro quand il abandonne une socket. */
  private lastMessage: number | null = null;
  /** Le dernier message qui portait une image, et combien il y en a eu. */
  private lastUnit: number | null = null;
  private units = 0;
  private lastPainted: number | null = null;
  /** Le plus long temps entre deux images peintes de la fenêtre (VID-4). */
  private readonly arret = new Pic();
  /** La dernière image peinte, pour `arret` : remis à nul quand l'onglet se
   * cache, parce que personne n'a vu le temps passé caché. */
  private peintBase: number | null = null;
  /** Le plus long intervalle entre deux images d'écran de la fenêtre. */
  private readonly ecranMax = new Pic();
  private ticBase: number | null = null;
  /** Les écarts d'arrivée de la fenêtre : vus, au-dessus de `ECART_LONG`,
   * le plus grand. Datés au message, avant toute décision de décoder. */
  private ecartBase: number | null = null;
  private ecartsVus = 0;
  private ecartsLongs = 0;
  private readonly pireEcart = new Pic();
  /** L'attente de chaque image peinte dans la file, sur la fenêtre. */
  private readonly sejours = new Serie();
  private openedAt: number | null = null;
  private downSince: number | null = null;
  private startedAt: number | null = null;
  private lastAsk = 0;

  private painted = 0;
  private shown = 0;
  private repeated = 0;
  private ticks = 0;
  /** Quand la dernière fenêtre d'allure s'est fermée. */
  private lastWindow: number | null = null;
  private starved = 0;
  private starvedRecent = 0;
  /** Une famine attend que l'image qui la ferme dise qui l'a faite : la
   * liaison, ou la source (`trouDeLaLiaison`, VID-8). */
  private trouOuvert = false;
  /** Depuis combien de fenêtres la marge est collée au plafond. */
  private atCeiling = 0;
  /** La marge que la règle d'AVANT le 27 novembre 2026 aurait posée, d'après
   * les mêmes famines et les mêmes jets. C'est elle qui décide le demi-format
   * automatique (`overloaded`) : le propriétaire a demandé que ce basculement
   * garde son comportement sur une liaison lente. La marge en service peut
   * dépasser celle-ci jusqu'à `CATCHUP_SLACK_MAX` au plus (`slackLisse`) ;
   * juger le plafond sur elle avançait le basculement de 16 s à 6 Mbit/s,
   * en simulation (`marge.test.ts`). */
  private slackAvant = SLACK_START;
  private skipped = 0;
  /** Les deux sortes de jets, comptées à part depuis le 27 novembre 2026 :
   * elles disent le contraire l'une de l'autre (`nextSlackLisse`). */
  private caughtUp = 0;
  private overflowed = 0;
  /** Ce qui avait été jeté, de chaque sorte, à la fin de la fenêtre précédente. */
  private caughtUpSeen = 0;
  private overflowedSeen = 0;
  /** La règle de marge : voir `nextSlackLisse`. */
  private readonly marge: Marge;
  private undecoded = 0;
  private stalls = 0;
  private restarts = 0;
  private reconnects = 0;
  /** Où en était `painted` à la dernière reconnexion. Voir `paintedSince`. */
  private paintedAtConnect = 0;
  private awaiting = false;
  private keyFramesAsked = 0;

  private timers: number[] = [];
  /** La reconnexion programmée, s'il y en a une. Voir `connect`. */
  private reconnectIn: number | null = null;

  private readonly canvas: HTMLCanvasElement;
  private readonly url: (path: string) => string;

  constructor(
    canvas: HTMLCanvasElement,
    url: (path: string) => string,
    /** `marge` vient de l'adresse par défaut (`?marge=ancienne`) : la même
     * construction de la page sert les deux bras d'une comparaison. */
    options: { marge?: Marge } = {},
  ) {
    this.canvas = canvas;
    this.url = url;
    this.marge = options.marge ?? margeDeLAdresse(globalThis.location?.search ?? "");
  }

  private active = false;
  /** Vrai après `fermer` : la session qui tenait ce flux est finie. */
  private ferme = false;
  private frame = 0;

  start(): void {
    if (this.active || this.ferme) return;
    this.active = true;
    this.awaiting = false;
    this.startedAt = performance.now();
    this.downSince = this.startedAt;
    // Demander d'abord ce que la salle sait produire, et ne le demander que si
    // ça peut changer quelque chose. Le plein format existe toujours.
    if (this.half) void this.checkFormat();
    this.connect();
    this.frame = requestAnimationFrame(this.paint);
    document.addEventListener("visibilitychange", this.cachee);
    this.timers.push(
      window.setInterval(this.watchSilence, 500),
      window.setInterval(this.watchDecoder, 500),
    );
  }

  /**
   * Le demi-format existe-t-il pour l'image de ce jeu ?
   *
   * Il n'existe pas pour toutes les tailles: l'encodeur veut un nombre entier de
   * macroblocs de seize, et la moitié de 912 n'en est pas un. Une salle sans
   * petit flux démarre quand même, et c'est le bon choix — mais une page restée
   * sur ce réglage recevait alors ZÉRO image en gardant le son, donc un écran
   * noir que rien n'expliquait. Ni le rechargement ni le vidage du cache n'y
   * changeaient quoi que ce soit, puisque le réglage vit dans le navigateur.
   *
   * Trois réponses, pas deux. `503` veut dire « pas encore su »: la taille de
   * l'image n'est connue qu'une seconde après le démarrage de la salle, et
   * basculer sur un « non » prématuré changerait le réglage de quelqu'un sans
   * qu'il l'ait demandé. On redemande une fois, puis on laisse tomber: le pire
   * cas est alors celui d'avant, et il se corrige d'un clic.
   */
  private async checkFormat(tries = 3): Promise<void> {
    const generation = ++this.formatGeneration;
    for (let attempt = 0; attempt < tries && this.active; attempt++) {
      try {
        const answer = await fetch(under("/formats"), { cache: "no-store" });
        if (!this.active || generation !== this.formatGeneration) return;
        if (answer.ok) {
          const said = (await answer.json()) as { half?: boolean };
          if (typeof said.half === "boolean") {
            this.deniedHalf = !said.half;
            if (this.deniedHalf && this.half) this.setHalf(false);
          }
          return;
        }
        if (answer.status !== 503) return;
      } catch {
        return; // Salle injoignable: la vidéo dira elle-même qu'elle ne vient pas.
      }
      await new Promise((wake) => setTimeout(wake, 700));
    }
  }

  /** Vrai quand la salle a refusé le demi-format pour ce jeu.
   *
   * Gardé pour que la page puisse le DIRE. Un réglage qui se remet tout seul
   * sans un mot se lit comme un réglage qui n'a pas pris, et la personne le
   * remet — sur un flux qui n'existe toujours pas. */
  deniedHalf = false;
  private formatGeneration = 0;

  /** Prévient que la salle va redémarrer, donc que ce flux va s'arrêter.
   *
   * Appelé par la page au moment où elle demande un autre jeu. Sans ça, rien ne
   * permet de savoir si les images qui arrivent sont encore celles d'avant. */
  expectRestart(): void {
    this.awaiting = true;
    this.formatGeneration += 1;
    this.deniedHalf = false;
  }

  /** L'arrêt définitif, celui de la fin d'une session.
   *
   * `stop` reste une pause : la page l'appelle quand la salle passe au repos,
   * et `start` la défait. Le 26 novembre 2026, une session reconstruite en
   * quittant « manette seule » recevait encore `start` dans le même instant,
   * et sa socket rouvrait à côté de celle de la nouvelle. Après `fermer`, plus
   * rien ne rouvre ce flux. */
  fermer(): void {
    this.ferme = true;
    this.stop();
  }

  stop(): void {
    this.formatGeneration += 1;
    this.active = false;
    document.removeEventListener("visibilitychange", this.cachee);
    this.peintBase = null;
    this.ticBase = null;
    this.ecartBase = null;
    this.lags.clear();
    this.gaps.clear();
    this.sourceGaps.clear();
    this.lastArrival = null;
    this.lastCaptured = null;
    this.trouOuvert = false;
    this.ticsEcran.length = 0;
    this.periodeEcran = null;
    this.deniedHalf = false;
    cancelAnimationFrame(this.frame);
    if (this.reconnectIn !== null) window.clearTimeout(this.reconnectIn);
    this.reconnectIn = null;
    this.connected = false;
    this.openedAt = null;
    this.downSince = null;
    this.startedAt = null;
    this.canvas.getContext("2d")?.clearRect(0, 0, this.canvas.width, this.canvas.height);
    this.awaiting = false;
    this.offset = null;
    this.lastOutput = null;
    this.decoderGoneSince = null;
    this.priming = true;
    this.paintedAtConnect = this.painted;
    while (this.queue.length) this.queue.shift()?.frame.close();
    for (const timer of this.timers) window.clearInterval(timer);
    this.timers = [];
    this.socket?.close();
    this.socket = null;
    this.decoder?.close();
    this.decoder = null;
  }

  /** How long the picture is held back to meet the sound, in milliseconds.
   *
   * Zero by default and that is a decision: the sound is late by its own output
   * path, and lining the picture up with it means delaying the picture, which is
   * felt at the controller. Applied AT ONCE rather than steered — the steering
   * moves 5 ms per two seconds, so fifty milliseconds of alignment took twenty
   * seconds to arrive and the person who asked saw nothing happen. */
  setLipsync(milliseconds: number): void {
    const before = this.lipsync;
    this.lipsync = Math.max(0, milliseconds);
    if (this.offset !== null) this.offset += this.lipsync - before;
  }

  askForKeyFrame(): void {
    if (this.socket === null || this.socket.readyState !== WebSocket.OPEN) return;
    // Once every half second at most: a key frame takes one frame to arrive and
    // asking again meanwhile only costs bytes.
    if (performance.now() - this.lastAsk < 500) return;
    this.lastAsk = performance.now();
    try {
      this.socket.send(new Uint8Array([KEY_FRAME_PLEASE]));
      this.keyFramesAsked += 1;
    } catch {
      // The socket died between the check and the send; the reconnection asks
      // again on its own.
    }
  }

  stats(): VideoStats {
    return {
      painted: this.painted,
      shown: this.shown,
      undecoded: this.undecoded,
      stalls: this.stalls,
      restarts: this.restarts,
      keyFramesAsked: this.keyFramesAsked,
      slackMs: this.slackMs,
      starved: this.starved,
      overloaded: pacingGaveUp(this.atCeiling),
      skipped: this.skipped,
      caughtUp: this.caughtUp,
      overflowed: this.overflowed,
      marge: this.marge,
      connected: this.connected,
      reconnects: this.reconnects,
      awaitingRestart: this.awaiting,
      paintedSince: this.painted - this.paintedAtConnect,
      // Le SEUIL vit ici, avec la mesure qui l'a fixé. La page demande « est-ce
      // encore noir », pas « quelle luminosité »: sinon le nombre et sa
      // signification finiraient dans deux fichiers.
      //
      // Faux dès qu'on ne sonde plus, quelle que soit la dernière valeur: hors
      // de la fenêtre de chargement la question n'a pas de réponse, et « pas de
      // réponse » ne doit jamais retenir un écran de chargement.
      dark: this.probing && this.darkness <= DARK_LEVEL,
      probeMs: { p50: this.probeMs.at(0.5), p95: this.probeMs.at(0.95), max: this.probeMs.at(1) },
      heldRefreshes: {
        p05: this.holds.at(0.05),
        p50: this.holds.at(0.5),
        p95: this.holds.at(0.95),
      },
      waitMs: { p50: this.waits.at(0.5), p95: this.waits.at(0.95) },
      gapMs: { p50: this.gaps.at(0.5), p95: this.gaps.at(0.95), max: this.gaps.at(1) },
      jitterMs: this.jitterMs(),
      room: this.queueRoom(),
      picture: this.decoded,
      half: this.half,
      halfDenied: this.deniedHalf,
      sourceHz: sourceRate(this.sourceGaps.length, this.sourceGaps.at(0.5)),
      sinceArrivalMs: this.lastArrival === null ? null : performance.now() - this.lastArrival,
      sinceHeardMs: ecoule(this.lastMessage),
      sinceUnitMs: ecoule(this.lastUnit),
      units: this.units,
      sincePaintedMs: ecoule(this.lastPainted),
      sinceOpenedMs: this.connected ? ecoule(this.openedAt) : null,
      downForMs: this.connected ? null : ecoule(this.downSince),
      sinceStartedMs: ecoule(this.startedAt),
      refreshHz: 1000 / this.refreshPeriod(),
      backlog: this.decoder?.decodeQueueSize ?? 0,
      fastestLag: this.lags.fastest(),
      addedMs: Math.round(this.boughtMs()),
    };
  }

  /** Ce que la fenêtre a vu de pire. `prendre` la remet à zéro : le relevé de
   * dix secondes prend, un signalement lit sans prendre (`fenetre.ts`). */
  fenetre(prendre: boolean): FenetreVideo {
    const pire = this.pireEcart.lire(prendre);
    const ecarts =
      this.ecartsVus === 0 || pire.max === null || pire.at === null
        ? null
        : {
            plus100: this.ecartsLongs,
            pireMs: Math.round(pire.max),
            ilYaMs: Math.round(performance.now() - pire.at),
          };
    if (prendre) {
      this.ecartsVus = 0;
      this.ecartsLongs = 0;
    }
    const sejours = this.sejours.lire(prendre);
    return {
      arretMs: arrondi(this.arret.lire(prendre).max),
      ecranMaxMs: arrondi(this.ecranMax.lire(prendre).max),
      ecarts,
      sejourMs:
        sejours === null ? null : [Math.round(rang(sejours, 0.5)), Math.round(rang(sejours, 0.95))],
    };
  }

  /** L'onglet se cache : le temps qui vient ne se voit pas, donc ne compte
   * pas comme un arrêt au verre. Sans ça, une page revenue après une minute
   * cachée publiait un arrêt d'une minute. */
  private readonly cachee = (): void => {
    if (document.visibilityState !== "hidden") return;
    this.peintBase = null;
    this.ticBase = null;
  };

  /** The display's own interval, measured rather than assumed: 60, 120 and 240 Hz
   * screens are all in use here and a page that assumes one is wrong on two. */
  /** La cadence de la source, mesurée sur ses arrivées.
   *
   * Mesurée et non déduite de la région du disque: le worker ne dit pas à quelle
   * fréquence le jeu tourne, et un jeu peut en changer en cours de route. Les
   * écarts d'arrivée le disent déjà, et ils le disent pour n'importe quelle
   * source. Avant la trentième arrivée, on prend la période de l'écran, qui est
   * l'ancienne hypothèse et reste la bonne au démarrage.
   */
  private sourcePeriodMs(): number {
    return this.sourceGaps.length < SOURCE_GAPS_NEEDED
      ? this.refreshPeriod()
      : this.sourceGaps.at(0.5);
  }

  /** La gigue de la liaison: de combien la plus lente des images ordinaires est
   * plus lente que la plus rapide.
   *
   * C'est exactement ce qu'un tampon doit absorber, et c'est ce qui vaut zéro
   * sur une bonne liaison. D'où la propriété qui compte: tout ce qui suit
   * s'appuie dessus, donc rien ne change pour qui n'a pas de gigue. */
  private jitterMs(): number {
    if (this.lags.length < 30) return 0;
    return Math.max(0, this.lags.at(0.95) - (this.lags.fastest() ?? 0));
  }

  /** Où poser l'horaire: assez tard pour que la quasi-totalité des images soient
   * là quand leur tour vient.
   *
   * Sur le p95 des transits et non sur le plus rapide. Le plus rapide est
   * l'image la plus chanceuse de la fenêtre: caler dessus revient à parier que
   * la liaison est toujours à son meilleur, et à jeter tout ce qui ne l'est pas.
   * C'est ce que faisait la page, et c'est pour ça qu'une liaison irrégulière
   * perdait une image sur cinq. */
  /** L'ancre de l'horaire, telle quelle: un instant exprimé sur l'horloge du
   * WORKER, décalée de celle du navigateur de ce qu'elle est.
   *
   * Pour les pilotes, et pour eux seuls. Deux d'entre eux vérifient que le
   * décalage audio la déplace exactement d'autant, ce qui est un contrôle juste.
   * Elle n'est PAS publiée dans les mesures: affichée telle quelle elle a écrit
   * « horaire -15268 ms » dans le journal d'une séance saine, parce qu'elle
   * mesure l'écart entre deux horloges autant que le retard qu'on ajoute. */
  anchorMs(): number {
    return this.offset ?? 0;
  }

  /** Horaire courant, avec la marge et la compensation. Usage interne : les
   * deux flux partagent l'horloge serveur, mais ce nombre n'est pas une latence.
   * L'instant physique d'affichage reste précis à un rafraîchissement près. */
  presentationOffsetMs(): number | null {
    return this.connected && !this.priming ? this.offset : null;
  }

  compensationMs(): number {
    return this.lipsync;
  }

  /** La période de l'écran, en millisecondes (`periodeDesInstants`). */
  periodeEcranMs(): number {
    return this.refreshPeriod();
  }

  private wantedOffset(): number {
    return (this.lags.fastest() ?? 0) + this.boughtMs() + this.lipsync;
  }

  /** Le retard que l'horaire ajoute, en millisecondes.
   *
   * Nommé parce que DEUX choses en dépendent, et qu'elles doivent être d'accord:
   * l'horaire d'affichage, et la place dans la file qui doit tenir ce retard.
   * Les avoir laissées se contredire est exactement le défaut du 2026-08-17.
   */
  private boughtMs(): number {
    // Le total est BORNÉ, et c'est la moitié qui manquait.
    //
    // Mesuré le 2026-08-16 avec `slowlink.mjs`: sur un lien trop étroit, les
    // images ne sont pas irrégulières, elles s'entassent. Le p95 des transits
    // suit alors la file d'attente et non la gigue — 1,6 s mesurée — et un
    // tampon qui suivrait ce nombre ajouterait une seconde et demie de retard
    // sans rattraper une seule image. Attendre répare l'irrégulier, jamais
    // l'étroit.
    return Math.min(this.jitterMs() + this.slackMs, SLACK_CEILING);
  }

  /** Combien d'images la file garde: assez pour tenir ce que l'horaire fait
   * attendre. */
  private queueRoom(): number {
    // La compensation demandée garde elle aussi des images. Calcul du 7 septembre
    // 2026 : 400 ms à 60 Hz ajoutent 24 images, environ 40 Mo en NV12 1216×912.
    // Ce coût n'existe que lorsque la personne active l'alignement avec le son.
    const period = this.sourcePeriodMs();
    return roomFor(this.boughtMs(), period) + Math.ceil(this.lipsync / Math.max(1, period));
  }

  /** De combien dessiner la toile plus grande que l'image reçue.
   *
   * Ne redessine pas: la valeur est lue à la prochaine image, qui arrive dans
   * moins de vingt millisecondes.
   */
  setPrescale(times: number): void {
    this.prescale = Math.max(1, Math.round(times));
  }

  /** Est-on sur le flux réduit ? */
  isHalf(): boolean {
    return this.half;
  }

  /**
   * Change de flux, et se rebranche.
   *
   * On FERME avant d'ouvrir, et le décodeur avec. Les deux flux portent des
   * images de tailles différentes qui se réfèrent les unes aux autres: en
   * glisser une du petit dans un décodeur qui a démarré sur le grand ne donne
   * pas une erreur, ça donne une bouillie, et seulement chez celui qui vient de
   * basculer. `onclose` reconstruit tout à partir de la première image-clé du
   * nouveau flux, que le worker fabrique parce qu'il voit arriver quelqu'un.
   */
  setHalf(half: boolean, remember = true): void {
    if (half === this.half) return;
    this.half = half;
    // Retenu seulement quand c'est la PERSONNE qui choisit. La bascule
    // automatique passe `remember = false`: elle répond à ce lien-là, ce
    // soir-là, et le retenir faisait démarrer la visite suivante en format
    // réduit même sur un bon lien, sans un mot. Trouvé par l'audit du
    // 5 septembre 2026, sur le correctif de la veille.
    if (remember) rememberHalf(half);
    this.lastArrival = null;
    this.trouOuvert = false;
    this.rebranche();
  }

  /**
   * « Relancer l'image »: une socket vidéo neuve et un décodeur neuf, et rien
   * d'autre.
   *
   * La place tient par la socket de la MANETTE, que ceci ne touche pas: c'est
   * ce qui rend le geste sûr pendant une partie, là où recharger la page rend
   * sa place. Le worker fabrique une image-clé pour toute page qui arrive, donc
   * un décodeur coincé ou une socket qui n'apporte plus d'image repartent de là.
   *
   * L'heure de la dernière image est GARDÉE: si la salle est toujours figée,
   * la page doit continuer de dire depuis quand, pas repartir de zéro.
   */
  relancer(): void {
    if (!this.active) return;
    // Une arrivée qu'on relance repart pour une attente entière: sinon
    // « Réessayer », au bout de quinze secondes, retombait aussitôt sur
    // « l'image n'arrive pas » (`ARRIVEE_LIMITE_MS`, `liaison.ts`).
    if (this.painted === 0) this.startedAt = performance.now();
    this.reconnects += 1;
    this.paintedAtConnect = this.painted;
    this.rebranche();
  }

  /** Ferme la socket et le décodeur, puis rouvre. Commun au changement de
   * format et à la relance. */
  private rebranche(): void {
    // L'horaire aussi: garder le calage de l'ancien flux ferait passer les
    // premières images du nouveau pour des retards.
    this.offset = null;
    this.lags.clear();
    this.gaps.clear();
    this.sourceGaps.clear();
    this.lastCaptured = null;
    const old = this.socket;
    this.socket = null;
    if (old !== null) {
      old.onclose = null;
      old.close();
    }
    this.connected = false;
    this.openedAt = null;
    this.downSince = performance.now();
    this.decoder?.close();
    this.decoder = null;
    this.decoderGoneSince = null;
    this.lastOutput = null;
    this.priming = true;
    this.connect();
  }

  private refreshPeriod(): number {
    return this.periodeEcran ?? SOURCE_FRAME;
  }

  private connect(): void {
    if (!this.active) return;
    // Une seule reconnexion en vol. La deuxième ne remplaçait pas la première,
    // elle s'ajoutait.
    if (this.reconnectIn !== null) {
      window.clearTimeout(this.reconnectIn);
      this.reconnectIn = null;
    }
    const socket = new WebSocket(this.url(this.half ? "/video?half=1" : "/video"));
    socket.binaryType = "arraybuffer";
    this.socket = socket;
    socket.onopen = () => {
      this.connected = true;
      this.lastHeard = performance.now();
      this.openedAt = this.lastHeard;
      this.downSince = null;
      // A game can change while the lobby is unavailable. Read capability
      // from the new worker connection, including for a full-format viewer.
      void this.checkFormat();
    };
    socket.onclose = () => {
      if (this.socket !== socket) return;
      // Une socket qui n'a jamais ouvert garde l'instant où l'on a commencé à
      // l'attendre: une salle qui refuse est coupée depuis qu'on la demande.
      this.downSince = this.coupeeDepuis();
      this.connected = false;
      this.openedAt = null;
      // Le format a pu changer SOUS la page: changer de jeu change la taille de
      // l'image, et le demi-format n'existe pas pour toutes les tailles.
      //
      // Sans cette ligne, une page en format réduit qui traverse un changement
      // de jeu redemande à l'infini un flux que la salle ne produit plus. Elle
      // garde le son, qui passe par une autre socket, et reste sur son écran de
      // chargement. Seul un rechargement la réparait, parce que la question
      // n'était posée qu'au démarrage. Mesuré le 30 août 2026: 699 images
      // peintes avant le changement, 702 après, et plus rien.
      if (this.half) void this.checkFormat();
      // The decoder is bound to a stream that has ended; the next one starts
      // from its own key frame with its own configuration.
      this.decoder?.close();
      this.decoder = null;
      this.decoderGoneSince = null;
      this.lastOutput = null;
      this.reconnects += 1;
      this.paintedAtConnect = this.painted;
      // Le redémarrage demandé est arrivé: c'est cette socket-ci qui tombe.
      this.awaiting = false;
      // On rouvre la sonde pour le flux qui vient: c'est la seule fenêtre où
      // « l'image est-elle encore noire » a une réponse utile. Zéro par défaut,
      // parce qu'on ne sait pas encore, et « on ne sait pas » doit se comporter
      // comme « c'est noir »: sinon l'écran de chargement partirait avant la
      // première mesure.
      this.darkness = 0;
      this.probing = true;
      this.sinceProbe = 0;
      // Gardée, pour pouvoir l'annuler: sans ça, une reconnexion demandée
      // ailleurs pendant cette demi-seconde en ouvre une DEUXIÈME.
      this.reconnectIn = window.setTimeout(() => this.connect(), 500);
    };
    socket.onerror = () => {
      if (this.socket === socket) socket.close();
    };
    socket.onmessage = (event) => {
      // La socket qui parle doit être CELLE qu'on écoute.
      //
      // `onclose` le vérifiait déjà, `onmessage` non, et pendant longtemps ça ne
      // s'est pas vu: il n'y avait jamais qu'une socket à la fois. Le jour où
      // deux ont coexisté une seconde — une reconnexion programmée qui croise un
      // changement de format — les deux ont nourri le MÊME décodeur, avec deux
      // suites d'images indépendantes. Le décodeur avale l'image-clé, meurt sur
      // la suivante, redémarre, recommence: trente morts en une minute, une
      // dizaine d'images peintes, et l'écran de chargement qui ne part jamais.
      //
      // Une image de la mauvaise suite ne donne pas une erreur qu'on peut lire:
      // elle donne « Decoding error » et rien d'autre.
      if (this.socket !== socket) return;
      this.onMessage(event);
    };
  }

  /**
   * Depuis quand la vidéo est coupée, au moment où une socket tombe.
   *
   * Une socket OUVERTE est coupée depuis sa dernière preuve de vie: son
   * dernier message, ou son ouverture si elle n'a rien dit. Pas depuis
   * l'instant où elle se ferme. Le chien de garde ferme une socket muette au
   * bout de deux secondes: compter de là faisait repartir la coupure de zéro,
   * la page passait une seconde par « en marche » et disait « L'image est
   * revenue. » sans une image (relecture adverse du 22 novembre 2026).
   *
   * Une socket qui n'a jamais ouvert garde l'instant où l'on a commencé à
   * l'attendre.
   */
  private coupeeDepuis(): number {
    if (!this.connected) return this.downSince ?? performance.now();
    const vie = Math.max(this.lastMessage ?? -Infinity, this.openedAt ?? -Infinity);
    return Number.isFinite(vie) ? vie : performance.now();
  }

  /** Closes a socket, and does not trust it to close. */
  private giveUp(socket: WebSocket | null): void {
    if (socket === null) return;
    socket.close();
    window.setTimeout(() => {
      if (this.socket !== socket) return; // it closed and was replaced, as it should
      socket.onclose = null;
      socket.onmessage = null;
      socket.onerror = null;
      this.downSince = this.coupeeDepuis();
      this.connected = false;
      this.openedAt = null;
      this.connect();
    }, CLOSING_LIMIT);
  }

  private onMessage(event: MessageEvent<ArrayBuffer>): void {
    // Liveness is BYTES arriving, not frames decoding. Putting this after the
    // key-frame gate made the socket look silent for the second before the first
    // IDR, so the watchdog closed it and the reconnection did the same again.
    this.lastHeard = performance.now();
    this.lastMessage = this.lastHeard;
    const message = new Uint8Array(event.data);
    // A keep-alive: the server is there, the emulator has nothing new. It exists
    // so a game blanking the screen for two seconds does not look like a dead
    // link and cost a reconnection.
    if (message.length === 0) return;
    // Une image est ARRIVÉE, avant toute décision de la jeter: un onglet caché
    // ou un décodeur qui attend son image-clé n'en font pas un gel de la salle.
    this.lastUnit = this.lastHeard;
    this.units += 1;
    if (this.ecartBase !== null) {
      const ecart = this.lastHeard - this.ecartBase;
      this.ecartsVus += 1;
      if (ecart > ECART_LONG) this.ecartsLongs += 1;
      this.pireEcart.note(ecart, this.lastHeard);
    }
    this.ecartBase = this.lastHeard;

    const capturedMicros = Number(new DataView(event.data).getBigUint64(0, true));
    const unit = message.subarray(8);
    const arrived = performance.now();

    // Nobody is painting, or the decoder cannot keep up. Either way the work
    // would never reach a screen, and doing it anyway is what makes the backlog
    // unbounded.
    if (
      this.lastPaintTick === null ||
      performance.now() - this.lastPaintTick > PAINTING_STOPPED ||
      (this.decoder !== null && this.decoder.decodeQueueSize > MAX_BACKLOG)
    ) {
      this.awaitingKey = true;
      this.undecoded += 1;
      return;
    }

    const isKey = hasIdr(unit);
    if (this.awaitingKey) {
      if (!isKey) {
        // Asked HERE, not when the gap opened: a key frame requested at the
        // start of a hidden minute arrives while the page is still throwing
        // everything away.
        this.askForKeyFrame();
        this.undecoded += 1;
        return;
      }
      this.awaitingKey = false;
    }

    if (this.decoder === null) {
      if (!isKey) return; // a decoder cannot start mid-GOP
      const codec = codecOf(unit);
      if (codec === null) return;
      this.decoder = new VideoDecoder({
        output: (frame) => this.onDecoded(frame),
        error: () => this.restartDecoder(),
      });
      this.decoder.configure({ codec, optimizeForLatency: true });
      // Start the output deadline on the first submitted frame too. Otherwise
      // a new decoder that never produces anything cannot trigger recovery.
      this.lastOutput = performance.now();
    }

    // Bornée, parce qu'un flux qui redémarre fait sauter l'instant de capture en
    // avant ou en arrière, et qu'une seule valeur absurde dans la fenêtre
    // déplacerait la médiane.
    const capturedMs = capturedMicros / 1000;
    // La famine que cette image ferme ne compte pour la marge que si la
    // liaison l'a faite (VID-8) : capturée à l'heure, arrivée en retard.
    if (this.trouOuvert) {
      this.trouOuvert = false;
      if (
        this.lastArrival !== null &&
        this.lastCaptured !== null &&
        trouDeLaLiaison(
          arrived - this.lastArrival,
          capturedMs - this.lastCaptured,
          this.sourcePeriodMs(),
        )
      )
        this.starvedRecent += 1;
    }
    if (this.lastArrival !== null) this.gaps.push(arrived - this.lastArrival);
    this.lastArrival = arrived;
    if (this.lastCaptured !== null) {
      const step = capturedMs - this.lastCaptured;
      if (step > 0 && step < 500) this.sourceGaps.push(step);
    }
    this.lastCaptured = capturedMs;

    this.lastFed = performance.now();
    try {
      this.decoder.decode(
        new EncodedVideoChunk({
          type: isKey ? "key" : "delta",
          // The server's capture instant, not a count of what came OUT. That is
          // what it was, and it made the timestamps going IN stop advancing
          // exactly when output stalled — feeding a stalling decoder duplicate
          // timestamps, the one input guaranteed to make it worse.
          timestamp: capturedMicros,
          data: unit,
        }),
      );
    } catch {
      // A decoder that refuses one chunk refuses every later one for the same
      // reason: a decoder to replace, not a frame to skip.
      this.restartDecoder();
    }
  }

  private onDecoded(frame: VideoFrame): void {
    if (!this.active) {
      frame.close();
      return;
    }
    const now = performance.now();
    this.lastOutput = now;
    // Straight off the frame rather than out of a queue: pairing an output to
    // its input BY POSITION is off by one for ever the day one is dropped.
    const capturedMs = frame.timestamp / 1000;
    this.queue.push({ frame, capturedMs, decodedAt: now });
    this.lags.push(now - capturedMs);
    while (this.queue.length > this.queueRoom()) {
      this.queue.shift()?.frame.close();
      this.skipped += 1;
      this.overflowed += 1;
    }
    this.shown += 1;
  }

  /** Throws away the decoder and everything that came out of it. */
  private restartDecoder(): void {
    this.restarts += 1;
    try {
      this.decoder?.close();
    } catch {
      // Already closed by its own error handler.
    }
    this.decoder = null;
    this.decoderGoneSince = performance.now();
    this.lastOutput = null;
    while (this.queue.length) this.queue.shift()?.frame.close();
    this.offset = null;
    this.priming = true;
    this.askForKeyFrame();
  }

  private paint = (): void => {
    if (!this.active) return;
    this.frame = requestAnimationFrame(this.paint);
    this.ticks += 1;
    const tickAt = performance.now();
    this.ticsEcran.push(tickAt);
    if (this.ticsEcran.length > TICS_LUS) this.ticsEcran.shift();
    this.periodeEcran = periodeDesInstants(this.ticsEcran);
    this.lastPaintTick = tickAt;
    if (this.ticBase !== null) this.ecranMax.note(tickAt - this.ticBase, tickAt);
    this.ticBase = document.visibilityState === "hidden" ? null : tickAt;
    this.adjust();
    this.reessayer();

    if (this.priming) {
      // One picture is enough to start: the slack lives in the SCHEDULE, in
      // milliseconds, not in a count of frames waiting in a queue.
      if (this.queue.length > 0) this.priming = false;
      else {
        this.repeated += 1;
        return;
      }
    }
    if (this.queue.length === 0) {
      // Rien à montrer, et deux raisons très différentes de n'avoir rien.
      //
      // Un jeu PAL tourne à 50 Hz: sur un écran à 60 Hz, une dizaine de tics par
      // seconde tombent forcément entre deux images, et ce n'est pas une panne.
      // Compter une famine là faisait grossir la marge de 8 ms par fenêtre, vers
      // le plafond de 60. Mesuré sur Mario Party 4: 38 ms de marge contre 3 sur
      // un jeu 60 Hz, et ça montait encore.
      const since = this.lastArrival === null ? Infinity : tickAt - this.lastArrival;
      if (!isStarved(since, this.sourcePeriodMs())) {
        this.repeated += 1;
        return;
      }
      this.starved += 1;
      // Sous la règle d'avant, la famine compte aussitôt, quelle qu'en soit
      // la cause. Sinon, l'image qui la ferme dira si c'est la liaison
      // (`trouDeLaLiaison`) : un chargement ne fait pas grandir la marge.
      if (this.marge === "ancienne") this.starvedRecent += 1;
      else this.trouOuvert = true;
      this.repeated += 1;
      this.priming = true;
      // L'horaire est GARDÉ. Il était remis à zéro ici, donc recalculé au
      // prochain dessin sur l'image la plus rapide de la fenêtre: sur une
      // liaison irrégulière, chaque famine reposait l'horaire au plus optimiste,
      // l'image suivante était en retard, et ça recommençait. La capture du
      // 2026-08-16 en compte 513 en 214 secondes. Une file vide ne dit rien sur
      // le lien entre l'heure du serveur et l'heure d'ici, qui est tout ce que
      // ce nombre veut dire.
      return;
    }

    const now = performance.now();
    const slack = this.refreshPeriod() / 2;
    const head = this.queue[0];
    // Anchored WITH the buffer in it. Anchoring on "due the instant the first one
    // was shown" gave the pipeline zero slack: every frame that then arrived a
    // millisecond late was already overdue and thrown away — 491 dropped in
    // fourteen seconds, 27 painted per second out of 60.
    this.offset ??= this.wantedOffset();
    if (now < head.capturedMs + this.offset - slack) {
      this.repeated += 1;
      return;
    }

    // Après un blocage, dérouler une seule ancienne image par tic ne rattrape
    // jamais une source qui arrive au même rythme que l'écran. L'essai du
    // 8 septembre 2026 bloque 64 ms : l'ancien code montre encore l'image de
    // 16 ms alors que celle de 48 ms est prête. On montre la dernière dont
    // l'heure est venue, et on garde celles qui sont encore en avance. Cela
    // abandonne des images déjà périmées sans retirer la marge contre la gigue.
    //
    // Sur un écran au moins 1,8 fois plus rapide que la source, la dernière
    // image en retard garde sa voisine (VID-6, 27 novembre 2026) : une image
    // en retard d'une période devient disponible quand la suivante est due, et
    // il reste un tic pour la montrer avant elle. Le joueur voit alors chaque
    // image, l'une huit millisecondes en retard, au lieu d'un saut. Sur un
    // écran au rythme de la source, il ne reste pas de tic, et le rattrapage
    // du 8 septembre reste entier.
    const garde = this.sourcePeriodMs() >= TICK_TO_SPARE * this.refreshPeriod() ? 2 : 1;
    while (this.queue.length > garde && this.queue[garde].capturedMs + this.offset - slack <= now) {
      this.queue.shift()?.frame.close();
      this.skipped += 1;
      this.caughtUp += 1;
    }

    const next = this.queue.shift();
    if (next === undefined) return;
    // La toile est dessinée au pas entier, au plus proche voisin. Le reste de
    // l'agrandissement est fait par le compositeur, en lissé. Deux temps plutôt
    // qu'un seul lissage de 2,41 fois: mesuré plus fidèle, et bien plus net.
    const times = Math.max(1, Math.round(this.prescale));
    const neuf =
      this.decoded.width !== next.frame.displayWidth ||
      this.decoded.height !== next.frame.displayHeight;
    this.decoded = { width: next.frame.displayWidth, height: next.frame.displayHeight };
    const width = next.frame.displayWidth * times;
    const height = next.frame.displayHeight * times;
    if (this.canvas.width !== width) this.canvas.width = width;
    if (this.canvas.height !== height) this.canvas.height = height;
    const ink = this.canvas.getContext("2d");
    if (ink) {
      // Le premier temps ne doit RIEN interpoler, sinon on lisse deux fois et
      // on perd ce qu'on était venu chercher.
      ink.imageSmoothingEnabled = times === 1;
      ink.drawImage(next.frame, 0, 0, this.canvas.width, this.canvas.height);
    }
    this.sampleDark(next.frame);
    next.frame.close();
    this.painted += 1;
    // Un format neuf : l'instantané est relu tout de suite, et React
    // retaille la toile (`Screen`, `data-boite`). Rare : une fois par jeu.
    if (neuf) this.onFormat?.();
    // La couverture (plein cadre, neige, image assombrie) part dans CETTE
    // image d'écran, pas au relevé suivant de React (`couverture.ts`, D40),
    // pourvu que la toile ait la boîte de cette image. Sinon elle attend la
    // relecture : une microtâche après celle que React s'est donnée pour
    // rendre, puis chaque tic. Une addition et une comparaison quand rien
    // n'est posé.
    this.retenue = !lever(this.juste);
    if (this.retenue) queueMicrotask(this.reessayer);
    this.lastPainted = now;
    if (this.peintBase !== null) this.arret.note(now - this.peintBase, now);
    this.peintBase = document.visibilityState === "hidden" ? null : now;
    if (this.shownAt !== null) this.holds.push(this.ticks - this.shownAt);
    this.shownAt = this.ticks;
    this.waits.push(now - next.decodedAt);
    this.sejours.note(now - next.decodedAt);
  };

  /**
   * « L'image est-elle encore noire ? », mesuré plutôt que supposé.
   *
   * # Pourquoi il a fallu lire des pixels
   *
   * La taille de l'image encodée était le candidat gratuit: une image noire se
   * compresse en presque rien. Mesuré le 31 août 2026 sur un vrai changement de
   * jeu, et l'idée est morte: un menu FIXE et clair pèse 48 octets comme un
   * écran noir, parce que le codec mesure le MOUVEMENT et pas la lumière. Les
   * images claires vont de 48 à 28 000 octets selon ce qui bouge, donc aucun
   * seuil ne sépare quoi que ce soit.
   *
   * # Ce que ça coûte
   *
   * Une réduction à 8x8 puis une relecture de 256 octets, une image sur trente,
   * soit deux fois par seconde. `probeMs` publie ce que ça prend vraiment, pour
   * que le coût soit une mesure et pas une promesse.
   *
   * Une image sur trente et pas chaque image: la relecture force une
   * synchronisation avec la carte graphique, et c'est le genre de chose qui ne
   * se voit pas sur une machine rapide et fait tomber une image sur deux
   * ailleurs. Deux mesures par seconde suffisent largement pour un écran de
   * chargement.
   */
  private sampleDark(frame: VideoFrame): void {
    if (!this.probing) return;
    // Assez vu: l'image n'est plus noire, ou le nouveau flux peint depuis quinze
    // secondes. Dans les deux cas la question ne se pose plus, et continuer de
    // payer une synchronisation deux fois par seconde pour rien serait le défaut
    // qu'on vient justement de mesurer.
    if (this.darkness > DARK_LEVEL || this.painted - this.paintedAtConnect > PROBE_WINDOW) {
      this.probing = false;
      return;
    }
    this.sinceProbe += 1;
    if (this.sinceProbe < PROBE_EVERY) return;
    this.sinceProbe = 0;
    const started = performance.now();
    this.probe.width = PROBE_SIDE;
    this.probe.height = PROBE_SIDE;
    const ink = this.probe.getContext("2d", { willReadFrequently: true });
    if (!ink) return;
    ink.drawImage(frame, 0, 0, PROBE_SIDE, PROBE_SIDE);
    const pixels = ink.getImageData(0, 0, PROBE_SIDE, PROBE_SIDE).data;
    let sum = 0;
    for (let at = 0; at < pixels.length; at += 4) {
      sum += (pixels[at] ?? 0) + (pixels[at + 1] ?? 0) + (pixels[at + 2] ?? 0);
    }
    this.darkness = sum / (PROBE_SIDE * PROBE_SIDE * 3);
    this.probeMs.push(performance.now() - started);
  }

  /** Grows the slack when the picture starves, and earns it back when it does
   * not. It was a whole frame, set once and never given back — felt at the
   * controller, and rightly. */
  private adjust(): void {
    // En TEMPS et non en rendus. La version d'avant comptait 120 rendus, ce
    // qui fait deux secondes à 60 Hz, quatre à 30, et jamais si la page cesse
    // de peindre. Toutes les durées écrites autour (« deux secondes », « dix
    // secondes au plafond ») étaient donc fausses sur un client qui peine —
    // exactement celui qu'elles servent. Trouvé par l'audit du 5 septembre
    // 2026, sur le correctif de la veille.
    const now = performance.now();
    if (this.lastWindow !== null && now - this.lastWindow < PACE_WINDOW_MS) return;
    this.lastWindow = now;

    // Steer towards "as fast as this pipe has been, plus the slack", five
    // milliseconds at a time: a fifth of a refresh, invisible, and an unlucky
    // first frame is erased in half a minute instead of lasting the session.
    if (this.offset !== null && this.lags.length > 30) {
      const want = this.wantedOffset();
      // Un petit écart se rattrape doucement, un gros se rattrape d'un coup.
      //
      // Mesuré le 2026-08-16 avec `slowlink.mjs`: en gardant l'horaire d'une
      // famine à l'autre, un horaire posé sur les toutes premières images — les
      // plus lentes, puisque la page se télécharge encore — restait faux pour
      // toujours. Cinq millisecondes toutes les deux secondes mettent sept
      // minutes à rattraper une seconde. Le pilote affichait alors 2398 images
      // arrivées et ZÉRO peinte: elles étaient toutes en avance sur un horaire
      // absurde, et jetées quand la file débordait.
      //
      // Le seuil est plus grand que toute dérive légitime d'une fenêtre et plus
      // petit que ces erreurs-là. Un saut visible une fois vaut mieux qu'une
      // image cassée pendant des minutes.
      this.offset = Math.abs(this.offset - want) > SNAP ? want : steer(this.offset, want, 5);
    }

    // Ce qui a été jeté depuis la dernière fenêtre, de chaque sorte. Un
    // débordement interdit d'agrandir la marge (`nextSlack`) ; un rattrapage
    // non, sous un plafond (`nextSlackLisse`). `?marge=ancienne` rend la règle
    // d'avant le 27 novembre 2026, qui comptait les deux ensemble.
    const overflowed = this.overflowed - this.overflowedSeen;
    const caughtUp = this.caughtUp - this.caughtUpSeen;
    this.overflowedSeen = this.overflowed;
    this.caughtUpSeen = this.caughtUp;
    // La règle d'avant, d'après les mêmes famines et les mêmes jets. Elle
    // décide le demi-format (`slackAvant`), et la nouvelle ne la dépasse que
    // jusqu'à `CATCHUP_SLACK_MAX` (`slackLisse`). Sous `?marge=ancienne`, les
    // deux marges restent égales : elles partent du même départ et suivent la
    // même règle.
    const pas = pasDeMarge(
      { slackMs: this.slackMs, slackAvant: this.slackAvant, atCeiling: this.atCeiling },
      this.marge,
      this.starvedRecent,
      overflowed,
      caughtUp,
    );
    if (pas.slackMs > this.slackMs) {
      // Appliquée d'un coup à l'horaire: la faire gagner cinq millisecondes
      // toutes les deux secondes laisserait la page affamée pendant la montée.
      if (this.offset !== null) this.offset += pas.slackMs - this.slackMs;
    }
    // La marge collée au plafond dit que l'allure a fait tout ce qu'elle
    // pouvait : `atCeiling`, compté sur la règle d'avant (`pasDeMarge`).
    this.slackAvant = pas.slackAvant;
    this.atCeiling = pas.atCeiling;
    this.slackMs = pas.slackMs;
    this.starvedRecent = 0;
  }

  private watchSilence = (): void => {
    if (!this.connected || this.lastHeard === null) return;
    if (performance.now() - this.lastHeard < SILENCE_LIMIT) return;
    this.stalls += 1;
    this.lastHeard = null;
    this.giveUp(this.socket);
  };

  private watchDecoder = (): void => {
    if (!this.connected) return;
    const now = performance.now();
    // Only while bytes are arriving: if they are not, this is the other
    // watchdog's failure and reconnecting is the right answer.
    if (this.lastHeard === null || now - this.lastHeard >= SILENCE_LIMIT) return;
    // And only while somebody is painting. Without this the watchdogs fired in a
    // loop behind a switched-away tab, tearing the connection down every few
    // seconds — code written to recover a failure, preventing the recovery.
    if (this.lastPaintTick === null || now - this.lastPaintTick > PAINTING_STOPPED) return;

    // Bytes still arrive and the screen still paints, but submitted work has
    // not produced output. Measure elapsed time even when a full decode queue
    // stops further submissions. With no outstanding input, a paused feed is
    // healthy and must not restart the decoder.
    if (
      this.lastOutput !== null &&
      this.lastFed !== null &&
      (this.lastFed > this.lastOutput || (this.decoder?.decodeQueueSize ?? 0) > 0) &&
      now - this.lastOutput > SILENCE_LIMIT
    ) {
      this.restartDecoder();
      return;
    }
    if (
      this.decoder === null &&
      this.decoderGoneSince !== null &&
      now - this.decoderGoneSince > KEY_FRAME_PATIENCE
    ) {
      this.decoderGoneSince = null;
      this.giveUp(this.socket);
    }
  };

  /** The only door in from outside, for the tests that break it on purpose. */
  wedgeDecoder(): void {
    this.decoder?.close();
  }

  stallDecoder(): void {
    if (this.decoder !== null) this.decoder.decode = () => {};
  }
}
