import { SwitchInput } from "./switch";
import { activiteDolphin, activitePro, type ActiviteTrame } from "./activite";
import { saveSwitchBindings } from "../lib/bindings";
import type { InputSource } from "./input-source";
/**
 * The controller socket: one seat, and the state that goes down it.
 *
 * The port is the SERVER'S to decide — it alone knows who else is in the room —
 * and it says so in one byte as soon as the socket opens. Zero means no seat.
 */
import { Window } from "./clock";
import { Pic, Serie, arrondi, rang } from "./fenetre";
import { Touch } from "./touch";
import {
  Annonces,
  Capture,
  indiceDe,
  Lesson,
  modelSnapshot,
  type EvenementDe,
  type FinDe,
  type Snapshot,
} from "./lesson";
import { MenuPad, type MenuAction } from "./menupad";
import type { SetupProfile } from "../lib/setups";
import { readProfile } from "./profile";
import {
  BUTTON,
  DEFAULT_KEYS,
  encodePad,
  readKeys,
  merge,
  readPad,
  standardProfile,
  isStick,
  type Action,
  type Control,
  type ControlKey,
  type KeyProfile,
  type PadProfile,
  type PadReading,
} from "./pad";
import { KEYS_STORED, PAD_PREFIX, push as pushBindings } from "../lib/bindings";
import { roomReference } from "../lib/bindings";
import { clavierAuJeu } from "../lib/focus-jeu";
import { typingIn } from "../lib/typing";
import {
  activated,
  added,
  edited,
  fresh,
  mine as ownKeys,
  names as keyNames,
  playing as playingKeys,
  readKeySet,
  removed,
  ROOM_MARK,
  withRoom,
  type KeySet,
} from "../lib/keys";

/** How often the pad state is sent.
 *
 * It used to go out on the display's refresh, and the emulator polls its pads
 * once per emulated frame — so the delay was the PHASE between two 60 Hz clocks,
 * which settle against each other for minutes. Measured: 8.24 ms one run, 5.76
 * the next, by luck alone. Four milliseconds is the floor a browser timer will
 * honour, and it bounds that phase instead of leaving it to chance.
 *
 * Both this AND the refresh, whichever comes first: the pipe writer coalesces
 * identical states, so a redundant send costs one decode and a compare. */
const PAD_PERIOD_MS = 4;

/** Ce qu'un pas à pas Dolphin a laissé (`FinDe`). */
export type FinDeLecon = FinDe<ControlKey>;

/** Les moments d'un réglage Dolphin (`EvenementDe`). */
export type EvenementReglage = EvenementDe<ControlKey>;

export type InputState = {
  /** Appareil confirmé par le worker pour cette place. */
  device?: 0 | 1 | 2 | 3;
  port: number | null;
  /** Vrai quand cette page regarde sans manette, par choix. */
  watching: boolean;
  refused: boolean;
  sent: number;
  padId: string | null;
  padLayout: "standard" | "unknown" | null;
  learning: string | null;
  lesson: { control: ControlKey; step: number; total: number; waiting: boolean } | null;
  /** La fin du dernier pas à pas, jusqu'au suivant ou à une réassignation. */
  lessonResult: FinDeLecon | null;
  /** Un pas à pas suspendu par un débranchement : l'étape à reprendre, sur
   * combien, et la manette qui seule peut le reprendre. Rien n'a été écrit. */
  suspendu: { etape: number; total: number; id: string } | null;
  /** Le repos pris au clic par la leçon ou la réassignation en cours, ou nul.
   * Les dessins lisent la course depuis lui (`heldOn`), comme la détection. */
  neutre: Snapshot | null;
  pressed: string[];
  /** Ce que la dernière trame envoyée presse, en commandes de sa trame :
   * Dolphin ou Pro (`media/activite`, demandé par la salle, K34). */
  activite: ActiviteTrame;
  /** True once this page HAD a pad and was told it no longer has one.
   *
   * A page that never got one and a page that was displaced look identical from
   * the port alone, and they are not the same news: the second means somebody
   * in the room took it, and saying nothing leaves a player pressing buttons at
   * a game that stopped listening. */
  displaced: boolean;
  /** How many pads this room has. */
  players: number;
  /** Which of them are held, this one included. */
  busy: boolean[];
  /** Quelles places ont un micro ouvert, dites par le worker. */
  mics: boolean[];
  /** Cette page a-t-elle le droit de changer le jeu, en ce moment ?
   *
   * C'est le WORKER qui le dit, parce que c'est lui qui accepte ou refuse. Il
   * répond oui à la place propriétaire, et aussi à tout le monde quand cette
   * place n'a rien touché depuis trois minutes: sans ça, quelqu'un qui part
   * manger en gardant son onglet ouvert bloque la soirée entière. */
  deciding: boolean;
  /** Dans combien de minutes la salle ferme faute d'activité, zéro sinon.
   *
   * Dit par le WORKER, qui est le seul à tenir le compte, et porté dans le
   * message de salle: une page qui arrive en plein compte à rebours doit le
   * voir comme les autres. */
  closingIn: number;
  /** La commande qu'on est en train de réassigner, et où on l'attend. */
  capturing: { control: ControlKey; source: "pad" | "key"; sign?: 1 | -1 } | null;
  /** Les jeux de touches de cette personne, dans l'ordre de création.
   *
   * PERSONNELS: en changer ne touche ni la salle, ni la partie, ni l'écran de
   * qui que ce soit. C'est ce qui les distingue du type de manette, qui est un
   * réglage de la salle et fait redémarrer le jeu. */
  keyProfiles: string[];
  /** Celui qui joue. */
  keyProfile: string;
  /** Ceux qui viennent de la SALLE: ni modifiables, ni effaçables.
   *
   * Ils ne sont pas rangés dans le dossier de la personne. Les modifier crée une
   * copie à soi plutôt que de refuser, donc rien ne bute et la référence reste
   * ce qu'elle est. */
  lockedProfiles: string[];
  /** Le profil de la manette, s'il y en a un. Nul veut dire « pas de manette »
   * ou « la disposition standard, pas encore personnalisée ». */
  profile: PadProfile | null;
  /** L'aller-retour de la manette jusqu'à la salle, en millisecondes.
   *
   * La médiane des trente derniers. Nul veut dire « pas encore mesuré », et pas
   * « zéro milliseconde »: une page qui vient d'ouvrir n'a rien envoyé, et
   * afficher zéro serait annoncer une liaison parfaite là où il n'y a aucune
   * mesure. */
  roundTripMs: number | null;
  /** Depuis le dernier message de la salle sur cette socket, ou `null`.
   *
   * L'écho part chaque seconde, donc une salle qui entend en renvoie un chaque
   * seconde. Nul avant le premier message et sans socket: une socket créée n'a
   * encore rien prouvé. Témoin de l'état de liaison (`liaison.ts`). */
  sinceHeardMs: number | null;
  /** Ce que fait chaque touche du clavier. */
  keys: KeyProfile;
  /** Les manettes branchées, dans l'ordre où le navigateur les donne.
   *
   * Les COMPTES en font partie: le banc d'essai montre une jauge par bouton et
   * un cadran par paire d'axes, et il les tient d'ici plutôt que de relire le
   * navigateur pour son compte. Deux lectures de la même manette finiraient par
   * ne pas dire le même nombre le jour d'un débranchement. Ils ne bougent qu'à
   * un branchement, donc l'instantané deux fois par seconde suffit. */
  pads: { index: number; id: string; buttons: number; axes: number }[];
  /** Celle qui joue et qu'on configure. Nulle quand il n'y en a aucune. */
  using: number | null;
};

/** What the worker says about the room, in one message on the pad socket.
 *
 * `[players, mine, deciding, busy1, busy2, busy3, busy4]`, where `mine` is 0
 * for "no pad" and `deciding` says whether this page may change the game.
 * One message rather than two, because a page that only knew its own port could
 * not tell a free socket from somebody else's, and seeing the room is the whole
 * point of drawing the four sockets.
 *
 * The worker is the authority here (ADR D12). The control plane knows the NAMES
 * beside these seats and nothing more, which is why it can be down while the
 * game carries on.
 */
const ROOM_MESSAGE_BYTES = 4 + 4 + 1;

export type RoomMessage = {
  players: number;
  port: number | null;
  /** Cette page peut-elle changer le jeu ? Voir `InputState.deciding`. */
  deciding: boolean;
  closingIn: number;
  busy: boolean[];
  /** Quelles places ont un micro ouvert. */
  mics: boolean[];
};

/** Une secousse: quelle manette, et à quelle force de zéro à un. */
export type Shake = { port: number; strength: number };

/** Combien de temps entre deux mesures d'aller-retour, en millisecondes.
 *
 * Une seconde. Neuf octets par seconde et par page, soit un millième du trafic
 * d'une manette, qui en envoie treize soixante fois par seconde. La mesure ne
 * coûte donc rien à ce qu'elle mesure, ce qui est la première chose à vérifier
 * quand on ajoute une sonde sur un chemin chaud.
 */
const ECHO_EVERY_MS = 1000;

/** Au bout de combien de temps on oublie un aller-retour parti.
 *
 * Cinq secondes. Au-delà, la liaison est cassée plutôt que lente, et garder le
 * départ ne sert qu'à faire grossir la table pendant toute la soirée. */
const ECHO_FORGET_MS = 5000;

/** La marque d'un aller-retour, la même que `Echo::TAG` côté worker. */
const ECHO_TAG = 0xe0;

/** Combien d'octets un aller-retour occupe. La même que `Echo::LEN`. */
const ECHO_LEN = 9;

/** La marque de « je reste », la même que `Reste::TAG` côté worker (D16).
 *
 * Un octet seul: aucun autre message de ce canal n'en fait un, et le worker les
 * distingue tous par leur longueur. */
const RESTE_TAG = 0xe1;

/** Prépare un aller-retour portant ce numéro.
 *
 * Le jeton est un compteur, pas une horodate: le worker le rend tel quel sans
 * rien y lire, et la page garde de son côté l'instant qui va avec. Envoyer
 * l'instant reviendrait à publier une horloge dont personne n'a besoin.
 */
export function askEcho(ticket: number): Uint8Array<ArrayBuffer> {
  const bytes = new Uint8Array(new ArrayBuffer(ECHO_LEN));
  bytes[0] = ECHO_TAG;
  new DataView(bytes.buffer).setUint32(1, ticket >>> 0, true);
  return bytes;
}

/** Le numéro d'un aller-retour qui revient, ou rien si ce n'en est pas un. */
export function readEcho(bytes: Uint8Array): number | null {
  if (bytes.length !== ECHO_LEN || bytes[0] !== ECHO_TAG) return null;
  return new DataView(bytes.buffer, bytes.byteOffset).getUint32(1, true);
}

/**
 * La vibration que l'émulateur demande, ou rien.
 *
 * Deux octets contre sept pour la salle, et c'est la LONGUEUR qui les distingue.
 * Pas de tag, pas de version: le décodeur de salle rejette déjà tout ce qui n'a
 * pas sa taille, donc une page qui ne connaîtrait pas les secousses les ignore
 * sans rien casser, et une page qui les connaît ne peut pas confondre les deux.
 */
export function readShake(bytes: Uint8Array): Shake | null {
  if (bytes.length !== 2) return null;
  const port = bytes[0] ?? 0;
  const level = bytes[1] ?? 0;
  if (port < 1 || port > 4) return null;
  return { port, strength: level / 255 };
}

/** Combien de temps une secousse dure, en millisecondes.
 *
 * Cent vingt. Assez pour se sentir, assez court pour que la suivante la
 * remplace sans qu'on entende un trou: l'émulateur en envoie une à chaque
 * changement, et un jeu qui secoue en continu en envoie plusieurs par seconde.
 */
const SHAKE_MS = 120;

/** Reads that message, or refuses it.
 *
 * A separate function because the first port of this page read it as a single
 * byte, which is what the seat used to be. Nothing failed: the page simply never
 * showed a pad, and only a real browser against a real worker said so. The shape
 * of a message is exactly the kind of thing a unit test can pin, so it does.
 */
export function readRoomMessage(bytes: Uint8Array): RoomMessage | null {
  if (bytes.length !== ROOM_MESSAGE_BYTES) return null;
  const players = bytes[0] ?? 0;
  const seat = bytes[1] ?? 0;
  // A room says how many pads it has, and a seat outside that is not a seat.
  if (players < 1 || players > 4 || seat > players) return null;
  // Le huitième octet (index 8) est un masque: un bit par place qui a un micro
  // ouvert. `mics` reste aligné sur `busy`, place par place.
  const mics = bytes[8] ?? 0;
  return {
    players,
    port: seat === 0 ? null : seat,
    deciding: (bytes[2] ?? 0) !== 0,
    /** Dans combien de minutes la salle ferme, zéro quand il n'y a rien à dire. */
    closingIn: bytes[3] ?? 0,
    busy: [...bytes.slice(4, 8)].map((held) => held !== 0),
    mics: Array.from({ length: players }, (_, place) => (mics & (1 << place)) !== 0),
  };
}

export class InputStream {
  private socket: WebSocket | null = null;
  private generation = 0;
  private closingIn = 0;
  private retry: number | null = null;
  private timers: number[] = [];
  private heardAt: number | null = null;
  /** Le dernier message reçu, et lui seul. `heardAt` vaut aussi l'instant de
   * création de la socket, ce qui sert le ménage et pas le témoignage. */
  private messageAt: number | null = null;
  private checkedAt: number | null = null;
  private retire: (() => void) | null = null;
  private animation: number | null = null;
  private port: number | null = null;
  private refused = false;
  /** Combien de secousses cette page a reçues, pour les pilotes.
   *
   * Une vibration ne se mesure pas depuis un navigateur sans mains: ce compteur
   * est la seule preuve qu'elle est arrivée jusqu'ici. */
  private shakes = 0;
  /** Cet appareil laisse-t-il vibrer ? Dit par la page (`lib/vibration`). */
  private vibrer = true;
  /** Cette page peut-elle changer le jeu ? Dit par le worker. */
  private deciding = false;
  private configurationOpen = false;
  private configuringDolphin = false;
  private device: 0 | 1 | 2 | 3 | undefined;
  private receipt: string | null = null;
  private preferredPort: number | null = null;
  private soloOnReconnect = false;
  private everHeld = false;
  /** Les allers-retours mesurés, en millisecondes. Trente échantillons, soit
   * une demi-minute: assez pour que la médiane ne suive pas un hoquet, assez
   * court pour qu'elle suive un vrai changement de liaison. */
  private readonly trips = new Window(30);
  /** Les aller-retours de la fenêtre de relevé, pour leur queue (p95, max) :
   * la médiane de trente ne voit pas deux retours lents sur vingt. */
  private readonly retours = new Serie();
  /** Le plus long écart entre deux tours de la pompe, sur la fenêtre. La
   * pompe tourne sur le fil principal, comme la réception des images : un
   * fil bloqué se lit ici, une liaison qui hoquette non (chantier 2 de
   * l'audit du 27 novembre 2026). */
  private readonly pompeMax = new Pic();
  private pompeBase: number | null = null;
  /** Le numéro du prochain aller-retour, et l'instant de ceux qui sont partis.
   *
   * Par NUMÉRO et pas par un simple « le dernier »: sur une liaison lente, deux
   * allers-retours peuvent être en vol en même temps, et attribuer le retour de
   * l'un au départ de l'autre donnerait une latence inventée. */
  private ticket = 0;
  private readonly sentAt = new Map<number, number>();
  private displaced = false;
  /** Jusqu'à quand cette page s'abstient de reprendre une place.
   *
   * Céder sa manette et se reconnecter poliment une demi-seconde plus tard la
   * reprendrait avant que l'autre ait eu le temps de s'y brancher: la place
   * redevient libre, et la reconnexion polie est faite pour prendre ce qui est
   * libre. Il faut donc un silence volontaire. */
  private silentUntil = 0;
  /** Vrai quand cette page a choisi de REGARDER, sans manette.
   *
   * Un drapeau plutôt qu'un simple « pas de socket », parce que la reconnexion
   * polie existe: une page qui ferme sa socket la rouvre une demi-seconde plus
   * tard et reprend une place. Sans ce drapeau, « passer spectateur » durerait
   * une demi-seconde. */
  private watching: boolean;
  /** Quand un menu est ouvert, la manette le conduit LUI et pas le jeu.
   *
   * C'est ce que fait une console: on appuie sur un bouton, le jeu continue de
   * tourner, et le pouce parle au menu. Tant que ce gestionnaire est posé, la
   * page envoie un état neutre au jeu, sinon celui qui navigue ferait sauter son
   * personnage à chaque fois qu'il descend d'une ligne. */
  private menu: ((action: MenuAction) => void) | null = null;
  private readonly menuPad = new MenuPad();
  private players = 4;
  private busy: boolean[] = [false, false, false, false];
  private mics: boolean[] = [false, false, false, false];
  private sent = 0;
  private held = new Set<string>();
  private profile: PadProfile | null = null;
  /** Les profils nommés, et lequel joue. */
  private keySet: KeySet = loadKeys();
  /** Le profil qui joue, à plat: la boucle le lit à chaque image, et traverser
   * le dossier à chaque tour coûterait pour rien. */
  private keys: KeyProfile = playingKeys(this.keySet);
  /** La console du jeu en cours, pour NOMMER les commandes.
   *
   * Rien de ce qu'on envoie n'en dépend: la trame est la même. Seules les
   * questions posées pendant l'apprentissage changent, parce que personne ne
   * cherche « le bouton X » sur une Wiimote. */
  private console = "gc";
  /** Ce qu'on tient: `0` la manette GameCube, `1` la Wiimote, `2` la guitare.
   *
   * Sert à NOMMER les commandes, pas à les envoyer: la trame est la même dans
   * les trois cas, et c'est Dolphin qui la relit autrement. */
  private pad: 0 | 1 | 2 | 3 = 0;
  private extension: 0 | 1 | 2 = 0;
  private lesson: Lesson | null = null;
  private lessonResult: FinDeLecon | null = null;
  private suspension: { lesson: Lesson; id: string } | null = null;
  private readonly annonces = new Annonces<EvenementReglage>();
  /** Vrai dès que cette page a vu une manette : la première s'annonce une
   * fois par chargement, pas à chaque rebranchement. */
  private manetteVue = false;
  private capture: {
    control: ControlKey;
    source: "pad" | "key";
    sign?: 1 | -1;
    machine: Capture | null;
  } | null = null;
  private configuringId: string | null = null;
  private releasing: { id: string; atRest: (now: Snapshot) => boolean } | null = null;
  private padId: string | null = null;
  private padLayout: "standard" | "unknown" | null = null;
  private pads: { index: number; id: string; buttons: number; axes: number }[] = [];
  /** La manette choisie, par sa position chez le navigateur.
   *
   * Nulle veut dire « la première branchée », ce qui est le bon défaut: la
   * plupart des gens n'en ont qu'une, et leur demander de choisir serait un
   * écran de plus avant de jouer. */
  private chosen: number | null = null;
  /** Le profil de chaque manette, par son identifiant.
   *
   * Une carte et plus un seul profil, parce qu'on les lit toutes: un adaptateur
   * GameCube et une manette Xbox branchés ensemble n'ont pas la même
   * disposition, et lire la seconde avec le profil de la première donnerait des
   * boutons au hasard. `localStorage` est synchrone, donc on se souvient. */
  private readonly profiles = new Map<string, PadProfile | null>();
  private lastReading: PadReading | null = null;
  private readonly url: (path: string) => string;
  private readonly onSeat: (port: number | null, claim: string | null) => void;
  private readonly onSettled: () => void;
  private source: InputSource | null;
  private readonly fixedSource: boolean;
  readonly switch = new SwitchInput(saveSwitchBindings);
  switchActive(): boolean {
    return this.source === this.switch;
  }

  /** `onSettled` prévient quand quelque chose que l'écran montre a changé sans
   * qu'une action de la personne l'ait provoqué: une capture qui se termine, une
   * leçon qui finit. Sans lui, l'écran met jusqu'à une demi-seconde à cesser de
   * dire « appuie sur une touche » alors que la touche est déjà enregistrée. */
  constructor(
    url: (path: string) => string,
    onSeat: (port: number | null, claim: string | null) => void,
    onSettled: () => void = () => {},
    watching = false,
    source: InputSource | null = null,
  ) {
    this.url = url;
    this.onSeat = onSeat;
    this.onSettled = onSettled;
    this.watching = watching;
    this.source = source;
    this.fixedSource = source !== null;
  }

  start(): void {
    if (this.animation !== null) return;
    // Une page qui entre pour regarder ne prend jamais de place, même une
    // fraction de seconde. Se brancher puis se débrancher volerait une manette
    // à quelqu'un le temps d'un aller-retour, et l'aurait affiché.
    if (!this.watching) this.connect();
    addEventListener("keydown", this.onKeyDown);
    addEventListener("keyup", this.onKeyUp);
    addEventListener("blur", this.onBlur);
    addEventListener("focusin", this.onFocusIn);
    // Un doigt sur la manette à l'écran fait partir sa trame tout de suite,
    // comme une touche du clavier (ENT-9).
    this.touch.quandChange = this.pump;
    this.switch.quandChange = this.pump;
    this.timers.push(window.setInterval(this.pump, PAD_PERIOD_MS));
    this.timers.push(window.setInterval(this.ping, ECHO_EVERY_MS));
    this.animation = requestAnimationFrame(this.pumpOnRefresh);
  }

  /** Envoie un aller-retour, et oublie ceux qui ne sont jamais revenus.
   *
   * Le ménage compte: sans lui, une liaison qui perd des messages ferait grossir
   * la table des départs pendant toute la soirée, ce qui est une fuite mémoire
   * dans le chemin le plus long de la page.
   */
  private readonly ping = (): void => {
    const socket = this.socket;
    if (socket === null) return;
    const now = performance.now();
    // A suspended tab has not polled the peer. Give queued replies a fresh
    // grace period on return instead of treating suspension as a lost socket.
    if (this.checkedAt !== null && now - this.checkedAt > ECHO_FORGET_MS) {
      this.heardAt = now;
      this.sentAt.clear();
    }
    this.checkedAt = now;
    // A lost close handshake never calls onclose. Retire this generation before
    // asking politely again, so an old callback cannot clear its successor.
    // Reuse the five-second echo allowance: a silent input channel must not
    // advertise an old local seat forever. No forced take is sent on recovery.
    if (socket.readyState >= 2 || (this.heardAt !== null && now - this.heardAt >= ECHO_FORGET_MS)) {
      this.retire?.();
      socket.close();
      return;
    }
    if (socket.readyState !== WebSocket.OPEN) return;
    for (const [ticket, at] of this.sentAt) {
      if (now - at > ECHO_FORGET_MS) this.sentAt.delete(ticket);
    }
    this.ticket = (this.ticket + 1) >>> 0;
    this.sentAt.set(this.ticket, now);
    try {
      socket.send(askEcho(this.ticket));
    } catch {
      this.sentAt.delete(this.ticket);
    }
  };

  stop(): void {
    this.soloOnReconnect = false;
    if (this.animation !== null) cancelAnimationFrame(this.animation);
    this.animation = null;
    if (this.retry !== null) window.clearTimeout(this.retry);
    this.retry = null;
    this.cancelCapture();
    this.held.clear();
    this.pompeBase = null;
    this.touch.quandChange = null;
    this.switch.quandChange = null;
    for (const timer of this.timers) window.clearInterval(timer);
    this.timers = [];
    removeEventListener("keydown", this.onKeyDown);
    removeEventListener("keyup", this.onKeyUp);
    removeEventListener("blur", this.onBlur);
    removeEventListener("focusin", this.onFocusIn);
    this.generation += 1;
    this.socket?.close();
    this.socket = null;
    this.releaseLocalSeat();
  }

  private releaseLocalSeat(): void {
    if (this.port !== null) this.busy[this.port - 1] = false;
    this.port = null;
    this.receipt = null;
    this.deciding = false;
    this.onSeat(null, null);
  }

  attribution(): string | null {
    return this.receipt;
  }

  blockGameplay(blocked: boolean, device?: "dolphin" | "switch"): void {
    if (this.configurationOpen && !blocked) this.source?.releaseBeforePlay();
    this.configurationOpen = blocked;
    this.configuringDolphin = blocked && device === "dolphin";
    this.held.clear();
    if (blocked) this.sendNeutral();
  }

  state(): InputState {
    return {
      port: this.port,
      device: this.device,
      watching: this.watching,
      refused: this.refused,
      sent: this.sent,
      padId: this.padId,
      padLayout: this.padLayout,
      learning: this.lesson?.done === false ? this.lesson.asking : null,
      lesson: this.lesson?.progress ?? null,
      lessonResult: this.lessonResult,
      suspendu: this.suspension && {
        etape: this.suspension.lesson.step + 1,
        total: this.suspension.lesson.total,
        id: this.suspension.id,
      },
      neutre: this.lesson?.repos ?? this.capture?.machine?.repos ?? null,
      pressed: this.pressedNames(),
      activite:
        this.source instanceof SwitchInput && !this.configuringDolphin
          ? activitePro(this.source.envoye)
          : activiteDolphin(this.lastReading),
      players: this.players,
      busy: this.busy,
      mics: this.mics,
      deciding: this.deciding,
      closingIn: this.closingIn,
      pads: this.pads,
      using: (this.source ? this.source.pad : this.current())?.index ?? null,
      displaced: this.displaced,
      capturing:
        this.capture === null
          ? null
          : { control: this.capture.control, source: this.capture.source, sign: this.capture.sign },
      profile: this.profile,
      keys: this.keys,
      keyProfiles: keyNames(this.keySet),
      keyProfile: this.keySet.active,
      lockedProfiles: this.keySet.locked,
      roundTripMs: this.trips.length === 0 ? null : Math.round(this.trips.at(0.5)),
      sinceHeardMs: this.messageAt === null ? null : performance.now() - this.messageAt,
    };
  }

  /** Takes THAT pad, displacing whoever holds it.
   *
   * The port is chosen rather than assumed. The first port of this page always
   * asked for port 1, which in a full room means the same player is thrown out
   * every time whatever the clicker meant.
   *
   * Only a person may ask. Doing it automatically would have two open pages
   * trade the pad between them for ever.
   */
  take(port: number, expected?: string): void {
    // Reprendre une place est une décision, donc elle efface l'avis. Et le mode
    // spectateur avec, sinon la place prise serait rendue à la première coupure.
    this.displaced = false;
    this.watching = false;
    this.silentUntil = 0;
    this.soloOnReconnect = false;
    this.connect(port, expected);
  }

  /** Le lancement solo garde l'ancienne place jusqu'au redémarrage du worker.
   * La prochaine connexion demande la place 1 sans la prendre à quelqu'un. */
  prepareSoloPlayer(): void {
    this.soloOnReconnect = true;
    this.watching = false;
    this.displaced = false;
    if (this.socket === null && this.retry === null) this.connect();
  }

  /** Rend la manette et n'en redemande plus: regarder, sans jouer.
   *
   * Différent de [`yieldSeat`], qui rend la place pour la durée d'un échange et
   * revient tout seul. Ici personne ne revient tant que la personne n'a pas
   * redemandé, parce que c'est elle qui a décidé de regarder.
   */
  watchOnly(): void {
    this.soloOnReconnect = false;
    if (this.watching) return;
    this.watching = true;
    this.preferredPort = null;
    this.releaseLocalSeat();
    this.generation += 1;
    if (this.retry !== null) {
      window.clearTimeout(this.retry);
      this.retry = null;
    }
    this.socket?.close();
    this.socket = null;
  }

  /** Redemande une manette: la première libre.
   *
   * Poliment, donc sans déloger personne. Prendre une place occupée reste un
   * geste distinct, [`take`], parce que seule la personne sait quelle place elle
   * visait.
   */
  play(): void {
    this.soloOnReconnect = false;
    this.watching = false;
    this.preferredPort = null;
    this.displaced = false;
    this.silentUntil = 0;
    this.connect();
  }

  /** Boots the game at that position in the worker's library.
   *
   * Two bytes on the pad's own socket: the opcode, then the position. Never a
   * name and never a path, so the only games a page can ask for are the ones the
   * worker itself found. Holding a pad is therefore what makes the command
   * possible to send, which is also the rule the page states out loud.
   *
   * Returns whether the command left, so the caller can say "il faut une
   * manette" rather than appear to have worked.
   */
  chooseGame(index: number): boolean {
    if (this.port === null || this.socket?.readyState !== WebSocket.OPEN) return false;
    if (!Number.isInteger(index) || index < 0 || index > 255) return false;
    this.socket.send(new Uint8Array([1, index]));
    return true;
  }

  /** Boots the game this key names: its file name in the worker's library.
   *
   * A text frame, `{"jeu":"<key>"}`, on the same socket and under the same
   * owner rule as `chooseGame` (ADR D23). The worker compares the key with the
   * names its own scan found and never joins it to a path, so it still cannot
   * ask for anything outside the library. Unlike a position, it keeps naming
   * the same game when a file that sorts before it is added.
   *
   * A refusal comes back as a text the page does not act on yet.
   */
  chooseGameByKey(key: string): boolean {
    if (this.port === null || this.socket?.readyState !== WebSocket.OPEN) return false;
    if (key === "" || key.includes("/")) return false;
    this.socket.send(JSON.stringify({ jeu: key }));
    return true;
  }

  /**
   * Dit sur quelle sauvegarde le prochain jeu doit démarrer.
   *
   * Un message à part de `chooseGame`, envoyé JUSTE AVANT lui: le worker retient
   * le choix sans rien déclencher, et c'est le changement de jeu qui agit. Les
   * séparer laisse changer d'avis sur la sauvegarde sans redémarrer la salle.
   *
   * Zéro est la partie neuve, un est celle où tout est débloqué. Voir
   * `nel3ab_emulator::saves::Slot`, qui est l'endroit où ces deux nombres sont
   * définis; ici on ne fait que les transporter.
   */
  chooseSave(slot: number): boolean {
    if (this.port === null || this.socket?.readyState !== WebSocket.OPEN) return false;
    if (slot !== 0 && slot !== 1) return false;
    this.socket.send(new Uint8Array([2, slot]));
    return true;
  }

  /**
   * Dit quelle manette le prochain jeu Wii doit présenter.
   *
   * Zéro la manette GameCube, un la Wiimote. Une SEULE des deux, et c'est tout
   * l'intérêt du message: elles peuvent lire le même tuyau, mais un jeu qui voit
   * les deux compte deux manettes pour une personne. À deux joueurs, le premier
   * occupe deux places et le second n'entre jamais.
   *
   * Sans effet sur un jeu GameCube, qui n'a pas de Wiimote: le worker le sait et
   * garde la sienne quoi qu'on demande.
   */
  choosePad(kind: number): boolean {
    if (kind !== 0 && kind !== 1 && kind !== 2 && kind !== 3) return false;
    // Retenu AVANT de regarder la socket, et même si l'envoi échoue: ce qu'on
    // tient décide aussi des mots de l'écran des touches, et cette moitié-là ne
    // dépend d'aucun réseau. Les lier ferait qu'une socket fermée une seconde
    // laisserait la leçon demander « le bouton X » à quelqu'un qui tient une
    // guitare.
    this.pad = kind;
    this.extension = kind === 2 ? 1 : kind === 3 ? 2 : 0;
    if (this.port === null || this.socket?.readyState !== WebSocket.OPEN) return false;
    this.socket.send(new Uint8Array([3, kind]));
    return true;
  }

  /**
   * Dit ce qu'on veut au bout de SA Wiimote, tout de suite.
   *
   * Zéro le Nunchuk, un la guitare, deux sans extension.
   *
   * # Ce qui la distingue de `choosePad`
   *
   * `choosePad` est RETENU: il ne décide de rien jusqu'au prochain démarrage,
   * parce qu'une manette GameCube et une Wiimote sont deux APPAREILS et qu'un
   * appareil ne se remplace pas à chaud. Une extension, si: Dolphin l'échange en
   * cours de partie, comme on débranche un Nunchuk pour brancher une guitare
   * sans éteindre la console. Rien ne redémarre, et la partie des autres ne
   * bouge pas.
   *
   * La place n'est pas dans le message: c'est celle de la socket, décidée par le
   * worker. Personne ne peut donc viser la Wiimote de son voisin.
   */
  chooseExtension(kind: number): boolean {
    if (kind !== 0 && kind !== 1 && kind !== 2) return false;
    this.extension = kind;
    if (this.port === null || this.socket?.readyState !== WebSocket.OPEN) return false;
    this.socket.send(new Uint8Array([4, kind]));
    return true;
  }

  /**
   * « Je reste »: la salle compte cette place comme active, sans que le jeu
   * reçoive rien (D16, ADR D43).
   *
   * Un octet, `Reste::TAG`, sur la socket de la place. Le worker remet à zéro
   * le compte d'inactivité de CETTE place, comme une trame non neutre, et
   * n'envoie aucune trame à l'émulateur: répondre à l'avis de fermeture ne
   * presse aucune touche dans la partie des autres. Un spectateur n'a pas de
   * place, donc pas de « je reste ».
   *
   * Rend si le message est parti, pour que l'écran ne dise pas « gardée »
   * quand la socket était fermée.
   */
  reste(): boolean {
    if (this.port === null || this.socket?.readyState !== WebSocket.OPEN) return false;
    this.socket.send(new Uint8Array([RESTE_TAG]));
    return true;
  }

  /**
   * Commence à réassigner une commande. La prochaine chose qui bouge la prend.
   *
   * Pendant ce temps la manette n'atteint plus le jeu: on continue d'envoyer un
   * état neutre. Sans ça, réassigner « A » consisterait à appuyer sur A dans la
   * partie de tout le monde.
   */
  beginCapture(control: ControlKey, source: "pad" | "key", sign: 1 | -1 = 1): void {
    this.cancelCapture();
    this.lessonResult = null;
    this.held.clear();
    if (source === "key") {
      this.capture = { control, source, sign, machine: null };
      return;
    }
    const pad = this.current();
    if (!pad) return;
    // Le repos est pris MAINTENANT, au clic de souris, donc les mains ne sont
    // pas encore sur la manette. C'est ce qui permet de se passer de l'attente
    // de relâchement que la leçon complète doit faire entre deux questions.
    this.configuringId = pad.id;
    this.capture = { control, source, machine: new Capture(this.lessonSnapshot(pad)) };
  }

  /** Cède sa place, et se tait le temps que l'autre s'y branche.
   *
   * Le silence est la moitié qui compte: sans lui, la reconnexion polie
   * reprendrait la place à peine libérée, et celui à qui on vient de dire oui
   * la trouverait occupée.
   */
  yieldSeat(silenceMs = 6000): void {
    this.soloOnReconnect = false;
    this.silentUntil = Date.now() + silenceMs;
    this.preferredPort = null;
    this.releaseLocalSeat();
    this.generation += 1;
    this.socket?.close();
    this.socket = null;
    this.retry = window.setTimeout(() => this.connect(), silenceMs);
  }

  /** La dernière lecture envoyée au jeu.
   *
   * Exposée pour les pilotes: « la page a envoyé quelque chose » et « la
   * poussée de CETTE manette y est » sont deux affirmations différentes, et
   * seule la seconde attrape une manette qu'on aurait cessé de lire.
   */
  lastSent(): PadReading | null {
    return this.lastReading;
  }

  /** Donne, ou reprend, la manette au menu. */
  setMenu(handler: ((action: MenuAction) => void) | null): void {
    this.menu = handler;
  }

  cancelCapture(): void {
    this.capture = null;
    this.lesson = null;
    this.configuringId = null;
  }

  /** Remet la manette à la disposition d'origine: celle du constructeur si elle
   * est standard, une leçon à refaire sinon. */
  resetPad(console = this.console, kind = this.pad): void {
    this.cancelCapture();
    const pad = this.current();
    if (!pad) return;
    if (pad.mapping === "standard") {
      this.forgetProfile(pad.id);
      this.profile = null;
    } else {
      // L'ancien profil reste jouable si la personne annule la leçon.
      this.beginLesson(console, kind);
    }
  }

  /**
   * Joue ce jeu de touches-là.
   *
   * Personnel et immédiat: rien ne part sur le réseau, rien ne redémarre. C'est
   * la différence avec le type de manette, qui est un réglage de la salle et
   * fait repartir la partie de tout le monde. Les avoir confondus une demi-heure
   * a suffi pour qu'un réglage de touches coupe la partie de quatre personnes.
   */
  pickKeys(name: string): void {
    this.capture = null;
    this.keySet = activated(this.keySet, name);
    this.keys = playingKeys(this.keySet);
    keepKeys(this.keySet);
  }

  /** Un jeu de touches de plus, actif, copie de celui qui jouait.
   *
   * Un nom vide ou déjà pris ne fait rien, et le dit en ne changeant rien: voir
   * `added`, qui porte la règle. */
  newKeys(name: string): void {
    this.capture = null;
    this.keySet = added(this.keySet, name);
    this.keys = playingKeys(this.keySet);
    keepKeys(this.keySet);
  }

  /** Relit ce que la salle propose, sans toucher à ce qui est à soi.
   *
   * # Pourquoi ça ne pouvait pas marcher avant
   *
   * La référence était lue UNE FOIS, à la construction de cette boucle. Publier
   * un profil arrivait donc chez les gens qui ouvraient la page ensuite, et chez
   * personne d'autre: un ami déjà connecté ne voyait jamais rien changer, et le
   * bouton avait l'air cassé alors que le service répondait 200.
   *
   * Reconstruit depuis `mine`, jamais depuis le mélange: `withRoom` ajoute les
   * profils de la salle à ceux de la personne, et repartir du mélange les
   * empilerait à chaque relecture. Les profils de la salle qui ont disparu s'en
   * vont donc aussi, ce qui est le comportement voulu — une référence retirée
   * doit se retirer.
   *
   * Ce qui JOUE ne change pas si la personne avait choisi un profil à elle. Si
   * elle jouait un profil de la salle qui vient d'être republié, elle joue la
   * nouvelle version: c'est la définition d'une référence.
   */
  refreshRoomKeys(): void {
    const proposed = readKeySet(roomReference().keys);
    // `mine` rend le dossier sans les profils de la salle, mais sans la liste
    // des verrous: c'est `withRoom` qui la reconstruit, et c'est justement ce
    // qu'on veut — les verrous sont ceux de la NOUVELLE référence.
    this.keySet = withRoom({ ...ownKeys(this.keySet), locked: [] }, proposed.byName);
    // Rien n'est rangé: `keepKeys` n'écrit que `mine`, et `mine` n'a pas bougé.
    // Écrire ici enverrait une requête de plus à chaque relecture, pour rien.
    this.keys = playingKeys(this.keySet);
  }

  /** Le contenu d'un profil, pour le publier. Rien si le nom ne dit rien. */
  keyProfileNamed(name: string): KeyProfile | null {
    return this.keySet.byName[name] ?? null;
  }

  /** Oublie celui-là. Le dernier ne s'oublie pas: voir `removed`. */
  forgetKeys(name: string): void {
    this.capture = null;
    this.keySet = removed(this.keySet, name);
    this.keys = playingKeys(this.keySet);
    keepKeys(this.keySet);
  }

  /** « Annuler » après « Supprimer » : rend le profil tel qu'il était, et en
   * service s'il l'était. Un nom repris entre-temps ne s'écrase pas, et le
   * préfixe de la salle reste refusé (voir `added`). */
  rendreKeys(name: string, profile: KeyProfile, actif: boolean): void {
    if (this.keySet.byName[name] || name.startsWith(ROOM_MARK)) return;
    this.capture = null;
    this.keySet = {
      ...this.keySet,
      byName: { ...this.keySet.byName, [name]: structuredClone(profile) },
      active: actif ? name : this.keySet.active,
    };
    this.keys = playingKeys(this.keySet);
    keepKeys(this.keySet);
  }

  /** Charge les commandes du profil sur cette page, jamais sur une autre place. */
  applySetup(name: string, setup: SetupProfile): void {
    const pad = this.current();
    if (
      setup.device &&
      (!pad || (!(setup.standard && pad.mapping === "standard") && pad.id !== setup.device))
    )
      throw new Error(
        "Branche la manette de ce profil, ou choisis un profil pour ta manette actuelle.",
      );
    this.cancelCapture();
    if (setup.pad && pad) this.keepProfile(pad.id, { ...structuredClone(setup.pad), id: pad.id });
    // Un profil chargé reçoit son propre jeu de touches. Les références de la
    // salle ne sont jamais écrasées par un profil personnel.
    const keyName = `Profil · ${name}`.slice(0, 24);
    this.keySet = added(this.keySet, keyName);
    this.keySet = activated(this.keySet, keyName);
    this.keys = structuredClone(setup.keys);
    this.keySet = edited(this.keySet, this.keys);
    keepKeys(this.keySet);
  }

  resetKeys(): void {
    this.capture = null;
    this.forkIfLocked();
    this.keys = { ...DEFAULT_KEYS };
    this.keySet = edited(this.keySet, this.keys);
    keepKeys(this.keySet);
  }

  /** Joue et configure CETTE manette-là.
   *
   * Par position et non par identifiant: deux manettes identiques rendent le
   * même identifiant, et c'est exactement le cas où il faut pouvoir choisir.
   * Le profil, lui, reste rangé par identifiant, parce que c'est le matériel
   * qu'on a configuré et pas la prise USB dans laquelle il était.
   */
  useP(index: number | null): void {
    this.chosen = index;
    this.cancelCapture();
    // Le profil appartient à la manette: en changer veut dire relire celui de la
    // nouvelle, sinon la seconde hérite des touches de la première.
    const pad = this.current();
    this.profile = pad ? this.profileFor(pad.id) : null;
    this.padId = pad?.id ?? null;
    this.padLayout = pad ? (pad.mapping === "standard" ? "standard" : "unknown") : null;
  }

  /** La manette qui joue: celle qu'on a choisie si elle est encore là, sinon la
   * première branchée. Débrancher la sienne ne doit pas laisser la page sans
   * manette alors qu'il en reste une. */
  /** Toutes les manettes branchées. */
  private connected(): Gamepad[] {
    const found = navigator.getGamepads?.() ?? [];
    return [...found].filter((pad): pad is Gamepad => pad !== null);
  }

  /** Le profil d'une manette, lu une fois puis retenu. */
  private profileFor(id: string): PadProfile | null {
    if (!this.profiles.has(id)) this.profiles.set(id, this.loadProfile(id));
    return this.profiles.get(id) ?? null;
  }

  /** Ce que disent TOUTES les manettes, fondu en une lecture, ou rien s'il n'y
   * en a aucune.
   *
   * Toutes et pas une seule, et c'est le coeur du sujet: un adaptateur GameCube
   * expose quatre manettes au navigateur, une par port, même avec un seul pad
   * branché dessus. Lire `connected[0]` rendait la manette morte trois fois sur
   * quatre. Et comme cette page tient UNE place, peu importe laquelle bouge:
   * c'est le même joueur.
   *
   * Conséquence voulue: il n'y a plus rien à choisir pour jouer. Le choix qui
   * reste, dans l'écran des touches, ne sert qu'à dire laquelle on CONFIGURE.
   */
  private padsReading(): PadReading | null {
    let reading: PadReading | null = null;
    for (const pad of this.connected()) {
      const one = readPad(pad, this.profileFor(pad.id));
      reading = reading === null ? one : merge(reading, one);
    }
    return reading;
  }

  /** Ce que disent toutes les manettes du MÊME modèle que celle qu'on
   * configure, en valeurs brutes.
   *
   * Pour l'apprentissage et la réassignation. Même raison: le pad est peut-être
   * dans le troisième port de l'adaptateur, et demander « appuie sur A » à un
   * port vide est une leçon qu'on ne peut pas finir. Du même modèle seulement,
   * parce que fondre les boutons d'une manette Xbox et d'une GameCube
   * apprendrait n'importe quoi.
   */
  private lessonSnapshot(like: Gamepad): Snapshot {
    return modelSnapshot(this.connected(), like);
  }

  private current(): Gamepad | null {
    const found = navigator.getGamepads?.() ?? [];
    const connected = [...found].filter((pad): pad is Gamepad => pad !== null);
    if (this.chosen !== null) {
      const wanted = connected.find((pad) => pad.index === this.chosen);
      if (wanted) return wanted;
    }
    return connected[0] ?? null;
  }

  /** Dit quelle console tourne, pour que les questions parlent d'elle. */
  playing(console: string): void {
    this.console = console;
  }

  beginLesson(console = this.console, kind = this.pad): void {
    this.cancelCapture();
    const pad = this.current();
    if (!pad) return;
    this.configuringId = pad.id;
    this.held.clear();
    this.sendNeutral();
    this.lessonResult = null;
    this.suspension = null;
    this.lesson = new Lesson(pad.id, this.lessonSnapshot(pad), console, kind);
    this.annoncerEtape();
  }

  /** Reprend le pas à pas suspendu, sur la MÊME manette seulement : une
   * autre apprendrait la suite sur un autre modèle. Rend faux sinon. */
  reprendreLecon(): boolean {
    const suspendue = this.suspension;
    const pad = this.current();
    if (!suspendue || !pad || pad.id !== suspendue.id) return false;
    this.cancelCapture();
    this.suspension = null;
    this.configuringId = pad.id;
    this.held.clear();
    this.sendNeutral();
    suspendue.lesson.reprendre(this.lessonSnapshot(pad));
    this.lesson = suspendue.lesson;
    this.annoncerEtape();
    return true;
  }

  /** « D'accord » : la suspension s'oublie, le profil d'avant reste. */
  oublierSuspension(): void {
    this.suspension = null;
  }

  /** S'abonne aux moments d'un réglage ; rend la fonction qui désabonne. */
  surReglage(ecoute: (evenement: EvenementReglage) => void): () => void {
    return this.annonces.ecouter(ecoute);
  }

  private emettre(evenement: EvenementReglage): void {
    this.annonces.emettre(evenement);
  }

  /** L'étape demandée maintenant, si la leçon en a une. */
  private annoncerEtape(): void {
    const progress = this.lesson?.progress;
    if (progress)
      this.emettre({
        type: "etape",
        control: progress.control,
        etape: progress.step,
        total: progress.total,
      });
  }

  skipLessonStep(): void {
    this.lesson?.skip();
    const pad = this.current();
    if (this.lesson?.done && pad?.id === this.configuringId) {
      this.finirLecon(pad, this.lesson);
      this.cancelCapture();
    } else this.annoncerEtape();
    this.onSettled();
  }

  /** Range ce que la leçon a appris. Une commande passée garde son réglage
   * d'avant (`Lesson.learned`) ; une leçon où tout a été passé ne réécrit
   * rien, pas même une copie de la disposition standard. */
  private finirLecon(pad: Gamepad, lesson: Lesson): void {
    const range = this.profileFor(pad.id);
    const precedent = range ?? (pad.mapping === "standard" ? standardProfile(pad.id) : null);
    this.lessonResult = {
      retenues: lesson.retenues,
      passees: [...lesson.passees],
      garde: range ? "avant" : precedent ? "standard" : "rien",
    };
    if (lesson.retenues > 0) this.keepProfile(pad.id, lesson.learned(precedent));
    this.emettre({ type: "fin", resultat: this.lessonResult });
  }

  private connect(take: number | null = null, expected?: string): void {
    this.generation += 1;
    const mine = this.generation;
    if (this.retry !== null) {
      window.clearTimeout(this.retry);
      this.retry = null;
    }
    // ONE socket at a time. A refused page has a retry already scheduled, so
    // pressing the button opened a second connection beside it: the insisting
    // one took the port and the polite one was refused half a second later,
    // overwriting the display with "no controller" while the page HELD it.
    if (this.socket !== null) {
      this.socket.onclose = null;
      this.socket.close();
    }
    this.refused = false;
    this.receipt = null;
    if (!this.fixedSource) this.source = null;
    if (this.soloOnReconnect) {
      this.preferredPort = 1;
    }
    const socket = new WebSocket(
      this.url(
        `/input?identity=1${take === null ? (this.preferredPort === null ? "" : `&prefer=${this.preferredPort}`) : `&take=${take}`}${expected === undefined ? "" : `&expected=${encodeURIComponent(expected)}`}`,
      ),
    );
    socket.binaryType = "arraybuffer";
    this.socket = socket;
    this.heardAt = performance.now();
    this.checkedAt = this.heardAt;
    this.sentAt.clear();
    let greeted = false;
    socket.onmessage = (event: MessageEvent<ArrayBuffer | string>) => {
      if (mine !== this.generation) return;
      this.heardAt = performance.now();
      this.messageAt = this.heardAt;
      if (typeof event.data === "string") {
        if (event.data === "format switch") {
          if (!this.fixedSource) this.source = this.switch;
          return;
        }
        if (/^pad [0-3]$/.test(event.data)) {
          this.device = Number(event.data.slice(4)) as 0 | 1 | 2 | 3;
          this.pad = this.device;
          this.chooseExtension(this.device === 2 ? 1 : this.device === 3 ? 2 : 0);
          this.onSettled();
          return;
        }
        const found = /^seat ([0-9a-f]{32}-[1-9][0-9]{0,19})$/.exec(event.data);
        if (found && this.port !== null && found[1] !== this.receipt) {
          this.receipt = found[1];
          this.onSeat(this.port, this.receipt);
        }
        return;
      }
      const bytes = new Uint8Array(event.data);
      // L'aller-retour d'abord: c'est le seul message dont l'exactitude dépend
      // du moment où on le lit.
      const ticket = readEcho(bytes);
      if (ticket !== null) {
        const at = this.sentAt.get(ticket);
        if (at !== undefined) {
          this.sentAt.delete(ticket);
          this.trips.push(performance.now() - at);
          this.retours.note(performance.now() - at);
        }
        return;
      }
      // La vibration ensuite: elle est plus courte, plus fréquente, et elle ne
      // touche à rien de l'état de la salle.
      const shake = readShake(bytes);
      if (shake !== null) {
        this.shake(shake);
        return;
      }
      const told = readRoomMessage(bytes);
      if (told === null) return;
      this.players = told.players;
      const previousPort = this.port;
      this.port = told.port;
      if (told.players === 1 && this.port === 1) this.soloOnReconnect = false;
      if (this.port !== null) this.preferredPort = this.port;
      // Le worker remet ses extensions au démarrage. Chaque nouvelle prise
      // réaffirme celle de cette page, sans réécrire le choix global de salle.
      if (!this.source && this.port !== null && (!greeted || previousPort !== this.port))
        this.chooseExtension(this.extension);
      const changed = !greeted || previousPort !== this.port;
      greeted = true;
      this.refused = this.port === null;
      // Displaced, rather than merely without: this page held a pad and the
      // worker has just told it that it does not.
      if (this.port === null) this.displaced = this.everHeld && !this.soloOnReconnect;
      else {
        this.everHeld = true;
        this.displaced = false;
      }
      this.busy = told.busy;
      this.mics = told.mics;
      this.deciding = told.deciding;
      this.closingIn = told.closingIn;
      if (changed) this.onSeat(this.port, this.receipt);
    };
    const disconnected = () => {
      if (mine !== this.generation) return;
      this.generation += 1;
      this.socket = null;
      this.heardAt = null;
      this.messageAt = null;
      this.retire = null;
      socket.onclose = null;
      this.releaseLocalSeat();
      // A DISPLACED page stops asking. Found by the player: his page was taken,
      // picked up the next free socket three seconds later, and he carried on
      // driving a different character with nothing on screen to say so. Coming
      // back has to be a click, because only a person knows which character they
      // meant to be.
      if (this.displaced) return;
      // Et une page qui regarde ne redemande rien du tout. Deuxième verrou sur
      // la même porte: `watchOnly` ferme la socket en changeant de génération,
      // donc ce gestionnaire est déjà obsolète quand il s'exécute. Celui-ci
      // couvre le jour où une socket se ferme d'elle-même pendant qu'on regarde.
      if (this.watching) return;

      // Une place qu'on vient de céder ne se reprend pas par réflexe.
      if (Date.now() < this.silentUntil) return;
      // Half a second after a drop, three after a refusal. Asking POLITELY takes
      // nothing from anybody, so a page whose room was full picks the controller
      // up by itself the moment it is free.
      this.retry = window.setTimeout(() => this.connect(), this.refused ? 3000 : 500);
    };
    socket.onclose = disconnected;
    this.retire = disconnected;
    socket.onerror = () => {
      if (mine === this.generation) socket.close();
    };
  }

  private onKeyDown = (event: KeyboardEvent): void => {
    if (event.code === "Escape" && (this.capture !== null || this.lesson !== null)) {
      event.preventDefault();
      this.cancelCapture();
      this.onSettled();
      return;
    }
    // Un champ de texte gagne toujours, et AVANT la réassignation: on y écrit un
    // pseudo ou un nom de profil, et les lettres qu'on tape sont justement
    // celles qui pilotent la manette. Sans cette ligne, `preventDefault` plus
    // bas empêchait d'écrire un `a` ou un `s` dans n'importe quel champ de la
    // page — le pseudo du salon compris, depuis le début.
    if (typingIn(event.target)) return;
    if ((this.switch.capturing ? this.switch : this.source)?.captureKey(event)) {
      event.preventDefault();
      this.held.clear();
      return;
    }
    // En cours de réassignation: cette touche EST la réponse, elle ne descend
    // pas au jeu et elle ne s'ajoute pas aux touches tenues.
    if (this.capture?.source === "key") {
      event.preventDefault();
      // Ctrl, Alt et Méta ne deviennent pas des touches de jeu, comme pour la
      // Switch: Ctrl tenue avec W fermerait l'onglet en pleine partie, et Ctrl
      // seule replie la colonne. La capture attend la touche suivante.
      if (event.ctrlKey || event.altKey || event.metaKey) return;
      // Échap annule, sinon aucune touche ne pourrait sortir d'une capture.
      if (event.code !== "Escape")
        this.bindKey(event.code, this.capture.control, this.capture.sign);
      this.capture = null;
      this.onSettled();
      return;
    }
    // Un dialogue natif possède ses flèches, sa barre d'espace et sa tabulation.
    // La capture ci-dessus est la seule raison de lui prendre une touche.
    if (event.target instanceof Element && event.target.closest("dialog[open]")) return;
    // Le clavier du jeu vit dans la zone de jeu (`lib/focus-jeu`). Ailleurs, la
    // touche reste à la page: Entrée active le bouton qui a le focus au lieu de
    // partir comme START, et une flèche fait défiler au lieu de pousser le stick
    // (audit A11Y-01, 22 novembre 2026). Sans `preventDefault`, et sans
    // l'ajouter aux touches tenues.
    if (!clavierAuJeu(event.target)) return;
    if (
      (this.source ? this.source.handlesKey(event.code) : event.code in this.keys) ||
      event.code.startsWith("Arrow")
    )
      event.preventDefault();
    // La trame part tout de suite, sans attendre le tour suivant de la pompe
    // (ENT-9) : 1,5 ms gagnée en moyenne, 5 ms quand le navigateur espace ses
    // minuteurs. Une touche déjà tenue (la répétition du clavier) ne change
    // rien et n'envoie rien de plus.
    if (this.held.has(event.code)) return;
    this.held.add(event.code);
    this.pump();
  };

  // PAS de garde ici, et l'asymétrie est voulue: relâcher ne fait jamais que
  // libérer. Une touche enfoncée dans le jeu puis relâchée après un clic dans un
  // champ doit sortir de la liste, sinon elle y reste appuyée pour toujours.
  private onKeyUp = (event: KeyboardEvent): void => {
    if (this.held.delete(event.code)) this.pump();
  };

  private onBlur = (): void => {
    this.held.clear();
  };

  /** Le focus part vers un bouton ou un champ: ce qui était tenu se relâche,
   * comme quand la fenêtre perd le focus. Une flèche tenue au moment d'un Tab
   * ferait sinon marcher le personnage tant qu'on ne la lâche pas, alors que
   * plus rien de ce qu'on tape n'arrive au jeu. Le focus qui ARRIVE dans la
   * zone, lui, ne relâche rien. */
  private onFocusIn = (event: FocusEvent): void => {
    if (!clavierAuJeu(event.target)) this.held.clear();
  };

  private pumpOnRefresh = (): void => {
    this.animation = requestAnimationFrame(this.pumpOnRefresh);
    this.pump();
  };

  /** Ce que la fenêtre a vu de pire : la queue des aller-retours, et le plus
   * long tour de la pompe. `prendre` la remet à zéro (`fenetre.ts`). */
  fenetre(prendre: boolean): {
    /** p95 et max des aller-retours de la fenêtre, en ms, ou nul sans retour. */
    retourMs: [number, number] | null;
    /** Le plus long écart entre deux tours de la pompe, onglet visible, en ms. */
    pompeMaxMs: number | null;
  } {
    const retours = this.retours.lire(prendre);
    return {
      retourMs:
        retours === null
          ? null
          : [Math.round(rang(retours, 0.95)), Math.round(retours[retours.length - 1])],
      pompeMaxMs: arrondi(this.pompeMax.lire(prendre).max),
    };
  }

  private pump = (): void => {
    // Le tour d'avant, et celui-ci. Un onglet caché ne tourne qu'une fois par
    // seconde, ce que le navigateur décide : ce temps-là ne compte pas.
    const tour = performance.now();
    if (document.visibilityState === "hidden") this.pompeBase = null;
    else {
      if (this.pompeBase !== null) this.pompeMax.note(tour - this.pompeBase, tour);
      this.pompeBase = tour;
    }
    const found = navigator.getGamepads?.() ?? [];
    // Une entrée par MODÈLE et non par branchement. Un adaptateur GameCube en
    // expose quatre, toutes du même nom, et elles partagent forcément une seule
    // configuration puisque le profil est rangé par identifiant. En afficher
    // quatre laissait croire qu'il y avait quatre choses à régler.
    const seen = new Set<string>();
    this.pads = [...found]
      .filter((candidate): candidate is Gamepad => candidate !== null)
      .filter((candidate) => !seen.has(candidate.id) && seen.add(candidate.id) !== undefined)
      .map((candidate) => ({
        index: candidate.index,
        id: candidate.id,
        buttons: candidate.buttons.length,
        axes: candidate.axes.length,
      }));
    const premiere = this.pads[0];
    if (!this.manetteVue && premiere) {
      this.manetteVue = true;
      this.emettre({ type: "premiere-manette", id: premiere.id });
    }
    this.source?.poll(this.held, found);
    // Preparing a Wii game can happen while Switch is still running. Read the
    // Dolphin capture below, but sendNeutral keeps the active Switch wire.
    if (this.source && !this.configuringDolphin) {
      const active = this.source.pad;
      if (this.menu && !this.configurationOpen && active?.mapping === "standard") {
        const reading = readPad(active, standardProfile(active.id));
        const action = this.menuPad.feed(reading, performance.now());
        if (action !== null) this.menu(action);
      }
      this.padId = active?.id ?? null;
      this.padLayout = active ? (active.mapping === "standard" ? "standard" : "unknown") : null;
      if (this.socket?.readyState === WebSocket.OPEN && this.port !== null) {
        this.socket.send(
          this.source.frame(this.port, this.configurationOpen || this.menu !== null),
        );
        this.sent += 1;
      }
      return;
    }
    const pad = this.current();
    if (this.configuringId !== null && pad?.id !== this.configuringId) {
      // Une leçon débranchée se suspend au lieu de s'annuler (constat C5) ;
      // une réassignation en cours s'annule sans rien écrire.
      const suspendue = this.lesson !== null && !this.lesson.done ? this.lesson : null;
      if (suspendue) this.suspension = { lesson: suspendue, id: this.configuringId };
      this.cancelCapture();
      if (suspendue) this.emettre({ type: "suspendu", etape: suspendue.step + 1 });
      this.onSettled();
    }
    if (!pad) {
      this.padId = null;
      this.padLayout = null;
      this.profile = null;
    }
    if (pad) {
      this.padId = pad.id;
      this.padLayout = pad.mapping === "standard" ? "standard" : "unknown";
      // Learning happens whether or not this page holds a controller, and the
      // presses that answer the questions never reach the game.
      if (this.lesson !== null && !this.lesson.done) {
        this.sendNeutral();
        const lesson = this.lesson;
        const attendait = lesson.waiting;
        if (lesson.feed(this.lessonSnapshot(pad)) && lesson.dernier) {
          const { key, control, value } = lesson.dernier;
          this.emettre({ type: "recu", control: key, indice: indiceDe(control, value) });
          if (!lesson.done) this.annoncerEtape();
        } else if (attendait && !lesson.waiting) this.emettre({ type: "relache" });
        if (this.lesson.done) {
          this.finirLecon(pad, this.lesson);
          this.releasing = { id: pad.id, atRest: this.lesson.atRest.bind(this.lesson) };
          this.lesson = null;
          this.configuringId = null;
          this.onSettled();
        }
        return;
      }
      this.profile = this.profileFor(pad.id);
      // Une réassignation de manette en cours: on regarde ce qui bouge, et rien
      // ne part au jeu tant qu'on n'a pas fini.
      if (this.capture?.machine) {
        const moved = this.capture.machine.feed(this.lessonSnapshot(pad));
        if (moved && (!isStick(this.capture.control) || "axis" in moved.control)) {
          this.bindPad(pad, this.capture.control, moved.control, moved.value);
          this.emettre({
            type: "recu",
            control: this.capture.control,
            indice: indiceDe(moved.control, moved.value),
          });
          const machine = this.capture.machine;
          this.releasing = { id: pad.id, atRest: (now) => machine.feed(now) === null };
          this.capture = null;
          this.configuringId = null;
          this.onSettled();
          // L'appui qui vient de répondre ne doit pas aussi atteindre le jeu
          // ou valider une entrée du menu pendant ce même tour.
          this.sendNeutral();
          return;
        }
      }
    }
    // Rien ne descend au jeu pendant une capture: réassigner « A » ne doit pas
    // appuyer sur A dans la partie de tout le monde. On envoie quand même un
    // état neutre, sinon le dernier appui resterait tenu dans l émulateur.
    if (this.capture !== null) {
      this.sendNeutral();
      return;
    }

    // La dernière réponse ne devient pas aussitôt un appui dans le jeu ou le
    // menu. Attendre le même repos que celui mesuré au début de la capture.
    if (this.releasing) {
      if (!pad || pad.id !== this.releasing.id || this.releasing.atRest(this.lessonSnapshot(pad))) {
        this.releasing = null;
      } else {
        this.sendNeutral();
        return;
      }
    }

    if (this.configurationOpen) {
      this.sendNeutral();
      return;
    }

    // Un menu ouvert prend la main. Le clavier ET la manette, parce que les deux
    // conduisent la même croix.
    if (this.menu !== null) {
      // La MANETTE seulement, jamais le clavier.
      //
      // Le menu écoute déjà `keydown` lui-même, et le navigateur lui donne la
      // répétition du système. Lire aussi le clavier ici faisait deux chemins
      // pour une touche: une flèche droite avançait de deux crans, ce qui
      // ressemblait à un menu nerveux et était une addition.
      const fromPads = this.padsReading();
      if (fromPads !== null) {
        const action = this.menuPad.feed(fromPads, performance.now());
        if (action !== null) this.menu(action);
      }
      this.sendNeutral();
      return;
    }

    if (this.socket === null || this.socket.readyState !== WebSocket.OPEN || this.port === null) {
      return;
    }

    // The keyboard first, then the pad on top of it: a stick at rest must not
    // cancel a key being held.
    let reading: PadReading = readKeys(this.held, this.keys);
    const fromPads = this.padsReading();
    if (fromPads !== null) reading = merge(reading, fromPads);
    // Et les doigts par-dessus, par la même fusion que les deux autres sources.
    // La décision D3 normalise les manettes ici, donc le worker ne saura jamais
    // qu'un joueur tient un téléphone.
    const fromTouch = this.touch.reading();
    if (fromTouch !== null) reading = merge(reading, fromTouch);
    this.lastReading = reading;
    this.socket.send(encodePad(this.port, reading));
    this.sent += 1;
  };

  /** La manette à l'écran, écrite par les doigts et lue par la boucle.
   *
   * Publique parce que c'est la page qui dessine les boutons et reçoit les
   * événements de pointeur. Un objet mutable plutôt qu'un état React: cette
   * boucle tourne cent fois par seconde, et la faire dépendre d'un rendu
   * remettrait React sur le chemin des commandes.
   */
  readonly touch = new Touch();

  /**
   * Fait vibrer ce qu'on tient: une manette, ou le téléphone.
   *
   * Deux chemins parce qu'il n'y a pas d'API commune. Une manette branchée a un
   * `vibrationActuator`; un téléphone n'en a pas et répond à `navigator.vibrate`.
   * On essaie les deux et on ignore les refus: un navigateur qui ne sait pas
   * vibrer doit laisser jouer, pas se plaindre.
   *
   * La durée est courte et REDEMANDÉE à chaque changement, plutôt qu'une longue
   * secousse qu'on arrêterait. Une vibration qu'on oublie d'arrêter est une
   * manette qui tremble jusqu'à ce qu'on la débranche, et le tube ne promet pas
   * qu'un zéro arrivera toujours.
   */
  private shake({ port, strength }: Shake): void {
    if (port !== this.port) return;
    this.shakes += 1;
    // Comptée comme arrivée, jamais jouée : `setVibration` a déjà arrêté
    // celle qui tournait.
    if (!this.vibrer) return;
    if (strength <= 0) {
      this.stopShaking();
      return;
    }
    const pad = this.source
      ? this.source.pad
      : this.connected().find((one) => one.vibrationActuator);
    const actuator = pad?.vibrationActuator;
    if (actuator) {
      void actuator
        .playEffect("dual-rumble", {
          duration: SHAKE_MS,
          strongMagnitude: strength,
          weakMagnitude: strength * 0.6,
        })
        .catch(() => {
          // Un navigateur qui refuse laisse jouer.
        });
      return;
    }
    try {
      navigator.vibrate?.(Math.round(SHAKE_MS * strength));
    } catch {
      // Idem: la vibration est un supplément, jamais une condition.
    }
  }

  /** Permet ou coupe la vibration sur cet appareil. Coupée, celle qui tourne
   * s'arrête tout de suite plutôt qu'au bout de sa durée. */
  setVibration(oui: boolean): void {
    this.vibrer = oui;
    if (!oui) this.stopShaking();
  }

  /** Arrête tout de suite, quand la force retombe à zéro. */
  private stopShaking(): void {
    for (const pad of this.source ? (this.source.pad ? [this.source.pad] : []) : this.connected()) {
      void pad.vibrationActuator?.reset?.().catch(() => {});
    }
    try {
      navigator.vibrate?.(0);
    } catch {
      /* voir au-dessus */
    }
  }

  /** Combien de secousses sont arrivées. Pour les pilotes. */
  shakesFelt(): number {
    return this.shakes;
  }

  /** Which buttons are down, for a page that shows them. */
  private pressedNames(): string[] {
    const buttons = this.lastReading?.buttons ?? 0;
    return Object.entries(BUTTON)
      .filter(([, bit]) => (buttons & bit) !== 0)
      .map(([name]) => name);
  }

  /** Écrit une commande dans le profil de la manette.
   *
   * Si la manette est standard et n'a pas encore de profil, on matérialise la
   * table du constructeur d'abord: sans ça il n'y aurait rien à modifier, et le
   * premier changement effacerait les quinze autres commandes.
   */
  private bindPad(pad: Gamepad, key: ControlKey, control: Control, value: number): void {
    const profile = structuredClone(
      this.profile ??
        (pad.mapping === "standard"
          ? standardProfile(pad.id)
          : { id: pad.id, buttons: {}, triggers: {}, sticks: {} }),
    );
    if (key === "L" || key === "R") {
      profile.triggers[key] = control;
    } else if (key === "x" || key === "y" || key === "cx" || key === "cy") {
      // Un stick est signé, et le signe est le sens qu'on vient de pousser:
      // demander la DROITE ou le HAUT veut dire que ce sens-là est positif.
      if ("axis" in control) {
        profile.sticks[key] = {
          axis: control.axis,
          sign: value >= control.rest ? 1 : -1,
          rest: control.rest,
        };
      }
    } else {
      profile.buttons[key] = control;
    }
    this.keepProfile(pad.id, profile);
  }

  /** Écrit une touche dans le profil du clavier.
   *
   * Une touche ne fait qu'une chose: si elle servait déjà ailleurs, elle quitte
   * son ancien poste. Deux commandes sur la même touche donneraient une manette
   * où appuyer sur X fait A et saute, sans rien pour l'expliquer.
   */
  /** Un profil de la salle ne se modifie pas: on part d'une copie à soi.
   *
   * Bifurquer plutôt que refuser. Refuser voudrait dire une touche pressée qui
   * ne fait rien, et rien à l'écran pour dire pourquoi; bifurquer garde le
   * geste, garde la référence intacte, et se VOIT — le profil actif change de
   * nom sous les yeux de la personne.
   *
   * Le nom dérive de celui de la salle, avec un compteur si besoin: deux
   * bifurcations depuis la même référence ne doivent pas s'écraser.
   */
  private forkIfLocked(): void {
    if (!this.keySet.locked.includes(this.keySet.active)) return;
    const from = this.keySet.active.startsWith(ROOM_MARK)
      ? this.keySet.active.slice(ROOM_MARK.length)
      : this.keySet.active;
    for (let n = 0; n < 50; n += 1) {
      const wanted = n === 0 ? `${from} (à moi)` : `${from} (à moi ${n + 1})`;
      const after = added(this.keySet, wanted);
      if (after !== this.keySet) {
        this.keySet = after;
        this.keys = playingKeys(this.keySet);
        return;
      }
    }
  }

  private bindKey(code: string, key: ControlKey, sign: 1 | -1 = 1): void {
    this.forkIfLocked();
    const action = actionFor(key, sign);
    const keys: KeyProfile = {};
    for (const [existing, what] of Object.entries(this.keys)) {
      if (existing !== code && !sameAction(what, action)) keys[existing] = what;
    }
    keys[code] = action;
    this.keys = keys;
    this.keySet = edited(this.keySet, keys);
    keepKeys(this.keySet);
  }

  private forgetProfile(id: string): void {
    // Le cache d'abord, et ce n'est pas un détail: sans cette ligne, « remettre
    // la manette d'origine » effaçait le profil du disque et la boucle le
    // relisait de la mémoire au tic suivant. Le bouton n'aurait rien fait.
    this.profiles.delete(id);
    try {
      localStorage.removeItem(`${PAD_PREFIX}${id}`);
      pushBindings();
    } catch {
      // Navigation privée: le profil disparaît de toute façon avec l'onglet.
    }
  }

  /** Un état où rien n'est appuyé, pour que l'émulateur ne garde pas le dernier.
   *
   * Compté comme les autres: `sent` veut dire « trames posées sur le fil », et
   * une trame neutre en est une. La distinguer donnerait un compteur qui tombe à
   * zéro dès qu'un menu est ouvert, et un banc d'essai qui vérifie « cette page
   * pilote-t-elle vraiment » y verrait une page muette. */
  private sendNeutral(): void {
    if (this.socket?.readyState !== WebSocket.OPEN || this.port === null) return;
    const neutral: PadReading = { buttons: 0, x: 0, y: 0, cx: 0, cy: 0, l: 0, r: 0 };
    this.lastReading = neutral;
    this.socket.send(
      this.source ? this.source.frame(this.port, true) : encodePad(this.port, neutral),
    );
    this.sent += 1;
  }

  private keepProfile(id: string, profile: PadProfile): void {
    this.profile = profile;
    this.profiles.set(id, profile);
    try {
      localStorage.setItem(`${PAD_PREFIX}${id}`, JSON.stringify(profile));
      pushBindings();
    } catch {
      // Private browsing. The profile still works for this session.
    }
  }

  private loadProfile(id: string): PadProfile | null {
    try {
      const saved = localStorage.getItem(`${PAD_PREFIX}${id}`);
      return saved ? readProfile(JSON.parse(saved), id) : null;
    } catch {
      return null;
    }
  }

  readPadNow(pad: Gamepad): PadReading {
    return readPad(pad, this.profile);
  }

  encode(port: number, reading: PadReading): Uint8Array {
    return encodePad(port, reading);
  }
}

/** Ce qu'une commande de GameCube veut dire pour une touche de clavier. */
function actionFor(key: ControlKey, sign: 1 | -1 = 1): Action {
  if (key === "L" || key === "R") return { kind: "trigger", side: key };
  if (key === "x" || key === "y" || key === "cx" || key === "cy") {
    // Le tableau demande « stick → » et « stick ↑ », donc le sens positif. Les
    // sens négatifs se réassignent en cliquant la ligne opposée, qui existe.
    return { kind: "stick", stick: key, sign };
  }
  return { kind: "button", name: key };
}

function sameAction(left: Action, right: Action): boolean {
  if (left.kind !== right.kind) return false;
  if (left.kind === "button") return left.name === (right as typeof left).name;
  if (left.kind === "trigger") return left.side === (right as typeof left).side;
  const other = right as typeof left;
  return left.stick === other.stick && left.sign === other.sign;
}

/** Tout ce qui est rangé, toutes manettes confondues.
 *
 * Relu à chaque fois plutôt que gardé en mémoire: écrire ne touche qu'UN profil,
 * et garder une copie du dossier ferait qu'un réglage semé par le service ou par
 * un autre onglet serait écrasé au prochain bouton réassigné.
 */
/** Les profils nommés et celui qui joue: ceux de la personne, plus ceux de la
 * salle par-dessus, verrouillés.
 *
 * La référence vient du CACHE et pas du réseau: cette fonction est appelée quand
 * la boucle d'entrée se construit, et elle ne peut pas attendre une requête. La
 * copie est rafraîchie ailleurs, quand la requête aboutit.
 */
function loadKeys(): KeySet {
  let own = fresh();
  try {
    const found = localStorage.getItem(KEYS_STORED);
    if (found) own = readKeySet(JSON.parse(found));
  } catch {
    // Un dossier illisible est un dossier qu'on remplace, pas une page qui
    // refuse de démarrer.
  }
  const proposed = readKeySet(roomReference().keys);
  return withRoom(own, proposed.byName);
}

function keepKeys(set: KeySet): void {
  try {
    // `mine` et pas `set`: ce qui est rangé ne contient JAMAIS un profil de la
    // salle. Sinon il deviendrait une copie personnelle, donc modifiable, donc
    // perdable, et figée au jour de la copie.
    localStorage.setItem(KEYS_STORED, JSON.stringify(ownKeys(set)));
    pushBindings();
  } catch {
    /* navigation privée */
  }
}
