/**
 * The sound: raw PCM in, the audio hardware's own clock out.
 *
 * Chunks are SCHEDULED rather than played on arrival, each one after the last on
 * the hardware clock — the same reasoning as the picture's schedule, with a
 * cheaper clock.
 */
import { Window } from "./clock";
import { Serie, etendue } from "./fenetre";

const RATE = 48000;
const CHANNELS = 2;

/** Every millisecond of this is a millisecond the sound is behind the picture,
 * so it starts small and is only bought back when the sound actually breaks. It
 * was a flat 40 ms, most of the 68 ms the two streams were first measured
 * apart. */
export const LEAD_MIN = 0.01;
/** Jusqu'où l'avance peut monter, en secondes.
 *
 * Quatre cents millisecondes. C'était cent vingt, et cent vingt ne suffit pas à
 * un iPhone: relevé sur un vrai téléphone le 18 août 2026, l'avance restait
 * COLLÉE au plafond avec huit trous par fenêtre de dix secondes, pendant qu'une
 * page saine tenait à dix millisecondes sans un seul trou. Une avance au plafond
 * qui prend encore des trous est une avance trop basse, par définition.
 *
 * Le plafond ne coûte rien à qui n'en a pas besoin: l'avance ne monte que sur un
 * trou et redescend d'une milliseconde à chaque fenêtre tranquille. Un
 * ordinateur reste donc à dix. Ce qu'il achète est le cas où le matériel demande
 * plus que ce qu'on lui accordait, et où le son n'arrivait alors jamais à temps.
 */
export const LEAD_MAX = 0.4;

/** Past this the schedule has drifted so far behind that catching up chunk by
 * chunk would take longer than starting again.
 *
 * # Tiré de l'avance maximale, et non écrit à côté
 *
 * Les deux nombres sont LIÉS, et l'ignorer a rendu un téléphone complètement
 * muet pendant une heure le 18 août 2026. En montant l'avance maximale à quatre
 * cents millisecondes sans regarder ce seuil, resté à deux cent cinquante, j'ai
 * fabriqué une boucle: réancrer pose l'horaire à `maintenant + avance`, ce qui
 * dépasse aussitôt le seuil, donc le morceau suivant réancre à son tour. Le
 * journal du téléphone l'a dit sans ambiguïté: **mille un trous pour mille
 * morceaux**, c'est-à-dire pas un seul morceau joué.
 *
 * Le seuil est donc CALCULÉ à partir de l'avance, avec une marge. Deux nombres
 * qui doivent s'accorder et rien qui les accorde finissent toujours par
 * diverger, et ce dépôt le savait déjà pour les manettes et pour la file
 * d'images.
 */
export const RESYNC = LEAD_MAX + 0.1;

export type SoundStats = {
  state: string;
  /** Ce qu'est devenu le silence qui débloque iOS, et le volume RÉELLEMENT
   * appliqué. Les deux sont là parce qu'un son absent sur un téléphone a
   * plusieurs causes qui se ressemblent toutes, et qu'aucune ne se distingue
   * sans les regarder. */
  unlocked: string;
  gain: number;
  /** Ce que le matériel ajoute après qu'on lui a donné les échantillons, en
   * millisecondes. Zéro quand le navigateur ne le dit pas, ce qui est le cas de
   * WebKit. */
  output: number;
  chunks: number;
  /** Depuis le dernier morceau de son REÇU, joué ou non, ou `null` sans son.
   *
   * Reçu et pas joué: un iPhone interrompu par un appel suspend son contexte,
   * mais la salle continue d'envoyer, et c'est ce qui dit « le jeu tourne »
   * pendant une image figée (`liaison.ts`). */
  sinceChunkMs: number | null;
  gaps: number;
  playedSeconds: number;
  leadMs: number;
  /** Le son rendu depuis l'ouverture, en ms : ce que la page a coupé pour
   * revenir à son avance après une rafale ou une dérive (SON-1). Nul quand
   * la coupe est éteinte, ce qu'elle est sans `?son=rendre` : une coupe
   * éteinte n'est pas une coupe qui n'a rien trouvé à rendre. */
  renduMs: number | null;
  sampleRate: number;
  outputMs: number;
  browserMs: number;
};

/** Sous combien de secondes un morceau posé est déjà en retard.
 *
 * Deux millisecondes. Un morceau demandé dans le passé joue immédiatement, donc
 * tout ce qui passe sous ce seuil arrive déjà en désordre; ce n'est pas une
 * marge de confort, c'est la limite au-delà de laquelle poser le morceau ne veut
 * plus rien dire. */
export const FLOOR = 0.002;

/** De combien la plus petite file de deux secondes doit dépasser l'avance
 * avant que la page en rende, en secondes. Dix millisecondes : sous ce seuil,
 * l'écart tient aux blocs de l'horloge de la carte, pas à un retard pris. */
export const RENDU_SEUIL = 0.01;

/** Combien d'un morceau coupé on garde pour l'éteindre, et combien du
 * suivant pour l'allumer, en secondes. Deux millisecondes : une coupe sans
 * fondu met une marche dans l'onde, qui s'entend comme un clic. */
export const FONDU = 0.002;

/** Un morceau coupé au plus tous les combien. Cinq : la page rend 8 ms sur
 * 50, soit 300 ms en deux secondes environ, et chaque coupe reste isolée. */
export const RENDU_ESPACE = 5;

/**
 * La coupe de SON-1 est-elle demandée par l'adresse (`?son=rendre`) ?
 *
 * Éteinte par défaut depuis la relecture du 27 novembre 2026. La coupe rend
 * ce que la plus petite file de deux secondes a de trop. Sur une liaison dont
 * les hoquets reviennent avec des tailles différentes, elle rend aussi la
 * marge que le hoquet suivant, plus long, aurait prise, et ce hoquet devient
 * un trou. En temps simulé, dix minutes de hoquets de 100 à 160 ms toutes les
 * 0,7 à 1,3 s donnaient 31 trous avec la coupe et 2 sans. C'est la forme vue
 * chez le joueur distant le 26 novembre 2026, dont le son n'avait eu aucun
 * trou. Sans la coupe, la file garde la taille du plus long hoquet : plus de
 * retard de son, et pas de trou. Le choix revient au propriétaire, après une
 * soirée en phases alternées qui lit `son.file` et `son.trous`.
 */
export function rendreDeLAdresse(search: string): boolean {
  try {
    return new URLSearchParams(search).get("son") === "rendre";
  } catch {
    return false;
  }
}

/**
 * Le suivi de la cadence de la salle est-il éteint par l'adresse
 * (`?derive=non`) ? Allumé partout ailleurs : la même page sert les deux bras
 * d'une comparaison, comme `?marge=ancienne` et `?son=rendre`.
 */
export function suivreDeLAdresse(search: string): boolean {
  try {
    return new URLSearchParams(search).get("derive") !== "non";
  } catch {
    return true;
  }
}

/**
 * La retouche de cadence la plus forte, en parties par million : un
 * échantillon sur mille, soit 1,7 centième de demi-ton. La salle du
 * 28 novembre 2026 en demandait 254 (SON-5).
 */
export const DERIVE_MAX = 1000;
/** Ce que vaut une milliseconde d'écart à la file de référence, en ppm. */
export const DERIVE_GAIN = 20;
/** Ce que l'écart ajoute à la retouche durable, en ppm par ms et par
 * seconde. Avec `DERIVE_GAIN`, la boucle est amortie juste ce qu'il faut et
 * répond en une centaine de secondes : une dérive se lit sur des minutes,
 * un hoquet sur des dixièmes. */
export const DERIVE_CUMUL = 0.1;

/** Ce que le suivi porte d'une fenêtre à la suivante. */
export type Derive = {
  /** La plus grande file de la première fenêtre entière depuis le départ ou
   * le dernier réancrage, en ms : le niveau à tenir. Nulle avant. */
  reference: number | null;
  /** La part durable de la retouche, en ppm : la dérive elle-même. */
  cumul: number;
  /** La retouche en service, en ppm. Positive, la page joue un peu plus vite
   * que la salle ne produit : la file baisse. */
  ppm: number;
};

export const DERIVE_DEPART: Derive = { reference: null, cumul: 0, ppm: 0 };

const borne = (v: number) => Math.max(-DERIVE_MAX, Math.min(DERIVE_MAX, v));

/**
 * La retouche suivante, d'après la plus GRANDE file de la fenêtre qui vient
 * de s'écouler, en ms (nulle sans morceau), et sa durée en secondes.
 *
 * La plus grande, et c'est tout le choix. Après un hoquet de la liaison, la
 * rafale ramène la file au niveau d'avant le hoquet, quelle que soit sa
 * taille : le haut de la file ne bouge pas avec les hoquets, seulement avec
 * la dérive. La plus petite, que lit la coupe de SON-1, descend de toute la
 * taille du hoquet ; la rendre faisait du hoquet suivant, plus long, un trou.
 *
 * Proportionnelle et cumulée : la part cumulée retient la dérive, et la file
 * revient à sa référence sans écart durable.
 */
export function suivreDerive(d: Derive, fileMaxMs: number | null, dureeS: number): Derive {
  if (fileMaxMs === null) return d;
  if (d.reference === null) return { reference: fileMaxMs, cumul: d.cumul, ppm: d.cumul };
  const ecart = fileMaxMs - d.reference;
  const cumul = borne(d.cumul + DERIVE_CUMUL * ecart * Math.min(10, Math.max(0, dureeS)));
  return { reference: d.reference, cumul, ppm: borne(DERIVE_GAIN * ecart + cumul) };
}

/**
 * Combien d'échantillons poser pour un morceau de `frames`, sous une retouche
 * de `ppm`, avec la fraction d'échantillon reportée du morceau d'avant
 * (`report`). Un échantillon de plus ou de moins, jamais davantage : à mille
 * ppm, un morceau de 480 en doit 0,48.
 */
export function echantillonsPoses(
  frames: number,
  ppm: number,
  report: number,
): { poses: number; report: number } {
  const du = report + (frames * ppm) / 1e6;
  if (du >= 1) return { poses: frames - 1, report: du - 1 };
  if (du <= -1) return { poses: frames + 1, report: du + 1 };
  return { poses: frames, report: du };
}

/** Ce que devient l'ordonnancement quand un morceau arrive. */
export type Schedule = {
  /** Quand poser le prochain morceau, sur l'horloge du contexte. */
  playAt: number;
  /** L'avance à tenir, éventuellement augmentée. */
  lead: number;
  /** Vrai quand il a fallu se réancrer, donc quand le son a sauté. */
  gap: boolean;
};

/**
 * Où poser le morceau qui arrive, et ce que ça coûte.
 *
 * Sorti de la classe pour une raison précise. Le 18 août 2026, cette décision a
 * produit **1 001 trous pour 1 000 morceaux** et un silence complet, parce que
 * le plafond d'avance était passé au-dessus du seuil de réancrage: chaque
 * morceau se trouvait trop en avance, se réancrait, augmentait l'avance, et
 * rendait le suivant plus en avance encore. Les quatre tests écrits après la
 * panne vérifiaient des relations entre constantes; aucun ne faisait tourner la
 * boucle, et le banc de mutations du 19 août l'a montré en cassant les deux
 * branches ci-dessous sans qu'un seul test tombe.
 *
 * Deux cas de réancrage, et ils ne disent pas la même chose. **En retard**: on
 * a décroché de l'horloge matérielle et le morceau arriverait après son tour.
 * **Trop en avance**: le son arriverait si tard après l'image que le décalage
 * s'entendrait. Les deux se réparent pareil, en repartant de maintenant.
 *
 * Le tout premier morceau n'est pas un trou. `playAt` vaut zéro avant qu'on ait
 * rien posé, et compter ce départ comme une cassure ferait démarrer chaque
 * séance avec une faute qui n'a pas eu lieu.
 */
export function scheduleAt(now: number, playAt: number, lead: number): Schedule {
  if (playAt >= now + FLOOR && playAt <= now + RESYNC) {
    return { playAt, lead, gap: false };
  }
  const started = playAt !== 0;
  // L'avance grandit d'un cran à chaque cassure, et JAMAIS au-delà du plafond.
  // Sans ce plafond, l'avance monte sans fin et le son finit par arriver une
  // seconde après l'image.
  const grown = started ? Math.min(LEAD_MAX, lead + 0.01) : lead;
  return { playAt: now + grown, lead: grown, gap: started };
}

/**
 * L'avance redescend quand rien n'a cassé depuis le dernier regard.
 *
 * Grandir est ce qu'une cassure coûte; rester est ce que le son coûte contre
 * l'image, pour toujours. La descente est dix fois plus lente que la montée,
 * pour qu'une salle qui va mal ne passe pas son temps à faire l'aller-retour.
 */
export function trimmed(lead: number, gaps: number, seen: number): number {
  if (gaps !== seen || lead <= LEAD_MIN) return lead;
  return Math.max(LEAD_MIN, lead - 0.001);
}

export class SoundStream {
  private socket: WebSocket | null = null;
  private context: AudioContext | null = null;
  /** Le silence qui déplace la session audio hors du canal de la sonnerie.
   *
   * Gardé, et en boucle: iOS remet la session sur la sonnerie dès que plus rien
   * ne joue, et le son de la partie repartirait dans le vide au premier blanc. */
  private silence: HTMLAudioElement | null = null;
  /** Ce qu'est devenu le silence de déblocage. Rapporté au journal. */
  private unlocked = "pas essayé";
  private gain: GainNode | null = null;
  private playAt = 0;
  private lead = LEAD_MIN;
  private gapsSeen = 0;
  private chunks = 0;
  private lastChunk: number | null = null;
  private gaps = 0;
  private played = 0;
  private readonly lags = new Window(240);
  /** La file réelle à chaque morceau arrivé, sur la fenêtre de relevé : ce
   * que le son a d'avance sur la carte, `playAt − currentTime`, en ms. La
   * cible `lead` n'en dit rien : le 26 novembre 2026 elle disait 10 ms
   * pendant que la file restait au moins à 33 (SON-4). */
  private readonly file = new Serie();
  /** La plus petite file vue depuis le dernier regard de `trim`, en secondes,
   * ou nul. C'est elle qui dit ce que la page peut rendre (SON-1). */
  private fileMin: number | null = null;
  /** Ce qu'il reste à rendre, en secondes, et les morceaux posés depuis la
   * dernière coupe. */
  private aRendre = 0;
  private depuisCoupe = RENDU_ESPACE;
  /** Le morceau d'après une coupe s'allume en `FONDU`. */
  private allumer = false;
  /** Le son rendu depuis l'ouverture, en secondes. */
  private rendu = 0;
  /** La coupe de SON-1 tourne-t-elle ? Voir `rendreDeLAdresse`. */
  private readonly rendre: boolean;
  /** Le suivi de la cadence de la salle (SON-5) tourne-t-il ? Voir
   * `suivreDeLAdresse`. */
  private readonly suivre: boolean;
  private derive: Derive = DERIVE_DEPART;
  /** La plus grande file vue depuis le dernier regard de `trim`, en
   * secondes, ou nulle. C'est elle que le suivi tient. */
  private fileMax: number | null = null;
  /** Vrai entre un réancrage et le regard suivant : la fenêtre en cours a
   * commencé avant, elle ne dit pas le nouveau niveau. */
  private fenetreEntamee = false;
  /** L'horloge de la carte au dernier regard de `trim`. */
  private dernierRegard: number | null = null;
  /** La fraction d'échantillon que le morceau suivant doit encore. */
  private report = 0;
  private volume: number;
  private deviceRate: boolean;
  private readonly url: (path: string) => string;
  private trimmer: number | null = null;

  constructor(
    url: (path: string) => string,
    volume: number,
    deviceRate: boolean,
    /** `rendre` vient de l'adresse par défaut (`?son=rendre`) : la même page
     * sert les deux bras d'une comparaison. */
    options: { rendre?: boolean; suivre?: boolean } = {},
  ) {
    this.url = url;
    this.volume = volume;
    this.muted = volume <= 0;
    this.deviceRate = deviceRate;
    this.rendre = options.rendre ?? rendreDeLAdresse(globalThis.location?.search ?? "");
    // Sous `?son=rendre`, le bras de SON-1 reste celui du 27 novembre 2026 :
    // la coupe vise l'avance, le suivi tiendrait la file au-dessus, et les
    // deux rendraient la même dérive deux fois.
    this.suivre =
      !this.rendre && (options.suivre ?? suivreDeLAdresse(globalThis.location?.search ?? ""));
  }

  /** Builds the context, in whichever of the two shapes is asked for.
   *
   * Forcing 48 kHz puts one resampler across everything the context plays, and
   * the browser runs it continuously. Taking the device's own rate removes that
   * stage but resamples every buffer on its own — a hundred resampler boundaries
   * a second, which no machine here can judge by ear. So the page offers both.
   *
   * Neither touches the output path: 32 ms on the build machine, 48 on the
   * player's, which is the audio device's own buffers and no page's business. */
  private build(): void {
    const previous = this.context;
    this.context = this.deviceRate
      ? new AudioContext({ latencyHint: 0.01 })
      : new AudioContext({ sampleRate: RATE, latencyHint: 0.01 });
    this.gain = this.context.createGain();
    this.gain.gain.value = this.volume;
    this.gain.connect(this.context.destination);
    this.playAt = 0;
    this.scheduledOffset = null;
    this.gaps = 0;
    this.gapsSeen = 0;
    this.lead = LEAD_MIN;
    this.lags.clear();
    this.rendreRien();
    // Une horloge neuve : sa dérive contre la salle reste à mesurer.
    this.derive = DERIVE_DEPART;
    this.report = 0;
    this.dernierRegard = null;
    void previous?.close();
  }

  /** A browser plays nothing before somebody has asked it to.
   *
   * # Sur un iPhone, il ne suffit pas de demander
   *
   * Safari sur iOS ajoute deux règles que personne d'autre n'applique, et les
   * deux donnent exactement le même symptôme: aucun son, aucune erreur.
   *
   * **La première**: un contexte audio doit être créé ET repris pendant le geste
   * lui-même. C'est déjà le cas ici, puisque cette fonction est appelée depuis
   * un gestionnaire d'événement.
   *
   * **La seconde**: le son de Web Audio passe par le canal de la SONNERIE, celui
   * que coupe le petit interrupteur sur le côté du téléphone. Un iPhone en mode
   * silencieux ne joue donc rien, même quand tout le reste est correct. Jouer un
   * élément média fait basculer la session audio vers le canal « lecture », que
   * l'interrupteur ne coupe pas. D'où le silence de cinquante millisecondes
   * joué ci-dessous: il ne s'entend pas, et il déplace tout le reste.
   *
   * On joue aussi un tampon vide À TRAVERS le contexte, ce qui est la façon
   * reconnue de le débloquer sur iOS: un contexte repris sans qu'on lui ait rien
   * fait jouer y reste parfois suspendu.
   */
  async start(): Promise<void> {
    // Une session finie ne refait pas de son : l'écoute du geste qui réveille
    // le son lui appartenait encore le 26 novembre 2026, et un clic rouvrait
    // sa socket à côté de celle de la nouvelle session, hors du volume.
    if (this.fini) return;
    if (this.context === null) {
      this.build();
      this.connect();
      this.trimmer = window.setInterval(() => this.trim(), 2000);
    }
    this.unlock();
    await this.context?.resume();
  }

  /** Vrai quand le contexte joue vraiment.
   *
   * Ce que `start` a demandé n'est pas ce que le navigateur a accordé, et sur
   * iOS la différence est fréquente. C'est ce que la page regarde pour savoir
   * s'il faut réessayer au geste suivant.
   */
  running(): boolean {
    return this.context?.state === "running";
  }

  /** Reprendre sans geste, au retour sur la page (`reveil-son`).
   *
   * Sans le déblocage de `start`: hors d'un geste, iOS refuse le média muet,
   * et `unlocked` noterait un refus qui n'en est pas un. Un contexte qui n'a
   * jamais été créé reste à créer par un geste. */
  reprendre(): void {
    const context = this.context;
    if (context === null || context.state === "running" || context.state === "closed") return;
    void context.resume().catch(() => {
      // Refusé hors d'un geste: le prochain geste s'en charge.
    });
  }

  /** Les deux gestes qui débloquent le son sur iOS. Sans effet ailleurs.
   *
   * # Pourquoi le fichier a été abandonné
   *
   * Le premier essai jouait cinquante millisecondes de silence en WAV, sous
   * forme d'adresse de données. Le téléphone l'a refusé, et l'a dit dans le
   * journal: `NotSupportedError`. WebKit ne veut pas d'un média servi ainsi.
   *
   * Ce qui suit n'utilise aucun fichier. On demande au contexte lui-même un
   * FLUX, on le branche derrière un gain à zéro pour qu'il ne porte rien
   * d'audible, et on donne ce flux à un élément média. C'est le chemin des
   * appels vidéo, donc celui que Safari sait le mieux faire, et il suffit à
   * faire basculer la session audio du téléphone hors du canal de la sonnerie.
   *
   * Le gain à zéro compte: sans lui l'élément rejouerait le jeu par-dessus
   * lui-même, avec le retard du média en prime.
   */
  private unlock(): void {
    const context = this.context;
    if (context === null || this.gain === null) return;

    // Un tampon d'un seul échantillon, joué et oublié: la façon reconnue de
    // réveiller un contexte qu'iOS a laissé suspendu malgré une reprise.
    try {
      const empty = context.createBuffer(1, 1, context.sampleRate);
      const source = context.createBufferSource();
      source.buffer = empty;
      source.connect(context.destination);
      source.start(0);
    } catch {
      // Un navigateur qui refuse laisse jouer le reste.
    }

    if (this.silence === null) {
      try {
        const sink = context.createMediaStreamDestination();
        const mute = context.createGain();
        mute.gain.value = 0;
        this.gain.connect(mute);
        mute.connect(sink);
        this.silence = new Audio();
        this.silence.srcObject = sink.stream;
        this.silence.setAttribute("playsinline", "");
      } catch (refusal: unknown) {
        this.unlocked = `flux refusé: ${String(refusal).slice(0, 50)}`;
        return;
      }
    }
    void this.silence
      .play()
      .then(() => {
        this.unlocked = "joue";
      })
      .catch((refusal: unknown) => {
        // Noté au lieu d'être avalé: sur un iPhone, c'est ce déblocage qui
        // déplace le son hors du canal de la sonnerie, donc son échec explique
        // tout le reste. L'avaler laissait chercher ailleurs pendant une soirée.
        this.unlocked = `refusé: ${String(refusal).slice(0, 50)}`;
      });
  }

  /** Vrai après `stop`, qui est définitif : voir `start`. */
  private fini = false;

  stop(): void {
    this.fini = true;
    this.silence?.pause();
    this.silence = null;
    if (this.trimmer !== null) window.clearInterval(this.trimmer);
    this.socket?.close();
    this.socket = null;
    void this.context?.close();
    this.context = null;
  }

  setVolume(volume: number): void {
    this.volume = volume;
    this.setMuted(volume <= 0);
    // A ramp rather than a jump: changing a gain instantly puts a step in the
    // waveform, which is heard as a click.
    if (this.gain !== null && this.context !== null) {
      this.gain.gain.setTargetAtTime(volume, this.context.currentTime, 0.01);
    }
  }

  setDeviceRate(deviceRate: boolean): void {
    this.deviceRate = deviceRate;
    if (this.context === null) return;
    this.build();
    void this.context.resume();
  }

  private scheduledOffset: number | null = null;

  /** Compare les horaires réellement programmés. L'avance cible peut avoir
   * baissé alors que des morceaux attendent encore : elle ne décrit pas ce
   * qui sera entendu. Le retard matériel reste l'estimation du navigateur. */
  gapAgainst(pictureOffset: number | null): number | null {
    if (
      this.context?.state !== "running" ||
      this.scheduledOffset === null ||
      pictureOffset === null
    )
      return null;
    return this.scheduledOffset + (this.context.outputLatency ?? 0) * 1000 - pictureOffset;
  }

  stats(): SoundStats {
    return {
      state: this.context?.state ?? "coupé",
      unlocked: this.unlocked,
      gain: this.volumeNow(),
      output: (this.context?.outputLatency ?? 0) * 1000,
      chunks: this.chunks,
      sinceChunkMs: this.lastChunk === null ? null : performance.now() - this.lastChunk,
      gaps: this.gaps,
      playedSeconds: this.played,
      leadMs: this.lead * 1000,
      renduMs: this.rendre ? this.rendu * 1000 : null,
      sampleRate: this.context?.sampleRate ?? 0,
      outputMs: (this.context?.outputLatency ?? 0) * 1000,
      browserMs: (this.context?.baseLatency ?? 0) * 1000,
    };
  }

  private idle = false;
  /** Volume à zéro: la sourdine. Lu à la construction, puis suivi par `setVolume`. */
  private muted = false;

  /** Garde l’autorisation audio, mais ne demande aucun son dans une salle au repos. */
  setIdle(idle: boolean): void {
    if (idle === this.idle) return;
    this.idle = idle;
    this.reopen();
  }

  /** La sourdine FERME le flux au lieu de le jouer à volume nul.
   *
   * Le 23 septembre 2026, un volume à zéro laissait arriver 1,5 Mbit/s de son que
   * personne n'entendait, sur les liaisons qui en ont le moins les moyens. Le
   * son a sa propre socket: la fermer ne touche pas à l'image. Le contexte audio,
   * lui, reste ouvert, pour que remonter le volume ne redemande pas le geste qui
   * l'a autorisé. */
  private setMuted(muted: boolean): void {
    if (muted === this.muted) return;
    this.muted = muted;
    this.reopen();
  }

  /** Ferme la socket, et la rouvre si le son est voulu: ni repos, ni sourdine. */
  private reopen(): void {
    this.socket?.close();
    this.socket = null;
    this.playAt = 0;
    this.scheduledOffset = null;
    this.lags.clear();
    this.scheduledOffset = null;
    this.rendreRien();
    // Une socket neuve repart d'une file vide : le niveau se relit, la dérive
    // reste celle de la même salle et de la même carte.
    this.derive = { reference: null, cumul: this.derive.cumul, ppm: this.derive.cumul };
    this.fileMax = null;
    this.fenetreEntamee = true;
    if (this.wanted() && this.context !== null) this.connect();
  }

  private wanted(): boolean {
    return !this.idle && !this.muted;
  }

  private connect(): void {
    if (this.fini || !this.wanted() || this.context === null) return;
    const socket = new WebSocket(this.url("/sound"));
    socket.binaryType = "arraybuffer";
    this.socket = socket;
    socket.onmessage = (event) => this.onChunk(event);
    socket.onclose = () => {
      if (this.socket === socket) this.scheduledOffset = null;
      if (this.socket === socket)
        window.setTimeout(() => {
          if (this.socket === socket) this.connect();
        }, 500);
    };
    socket.onerror = () => socket.close();
  }

  private onChunk(event: MessageEvent<ArrayBuffer>): void {
    const message = new Uint8Array(event.data);
    if (message.length <= 8) return; // a keep-alive, carrying no sound
    // Daté AVANT de savoir si on le joue: voir `sinceChunkMs`.
    this.lastChunk = performance.now();
    const context = this.context;
    if (context === null || context.state !== "running" || this.gain === null) return;

    const capturedMs = Number(new DataView(event.data).getBigUint64(0, true)) / 1000;
    this.lags.push(performance.now() - capturedMs);

    const pcm = new Int16Array(event.data, 8);
    const frames = pcm.length / CHANNELS;

    const placed = scheduleAt(context.currentTime, this.playAt, this.lead);
    this.playAt = placed.playAt;
    this.lead = placed.lead;
    if (placed.gap) {
      this.gaps += 1;
      // Le réancrage pose un nouveau niveau : le suivi le relit sur la
      // première fenêtre entière qui suit, et garde la dérive mesurée.
      this.derive = { reference: null, cumul: this.derive.cumul, ppm: this.derive.cumul };
      this.fileMax = null;
      this.fenetreEntamee = true;
    }
    const enFile = this.playAt - context.currentTime;
    this.file.note(enFile * 1000);
    this.fileMin = this.fileMin === null ? enFile : Math.min(this.fileMin, enFile);
    this.fileMax = this.fileMax === null ? enFile : Math.max(this.fileMax, enFile);

    // Rendre le retard pris (SON-1) : garder `FONDU` de ce morceau, qui
    // s'éteint, et allumer le suivant. Seulement quand la file qui RESTE
    // après la coupe garde l'avance : la coupe ne crée jamais de trou.
    const fondu = Math.round(FONDU * RATE);
    this.depuisCoupe += 1;
    const coupe =
      this.rendre &&
      this.aRendre > 0 &&
      !placed.gap &&
      this.depuisCoupe >= RENDU_ESPACE &&
      frames > 2 * fondu &&
      enFile - (frames - fondu) / RATE >= this.lead + FLOOR;
    // Le suivi de la cadence (SON-5) : un échantillon de plus ou de moins,
    // rééchantillonné sur tout le morceau pour que l'onde reste continue. Un
    // échantillon jeté tel quel ferait une marche du double d'un pas.
    // Le suivi et la coupe ne tournent jamais ensemble (voir le constructeur).
    let poses = frames;
    if (this.suivre) {
      const suite = echantillonsPoses(frames, this.derive.ppm, this.report);
      poses = suite.poses;
      this.report = suite.report;
    }
    const gardees = coupe ? fondu : poses;
    const buffer = context.createBuffer(CHANNELS, gardees, RATE);
    for (let channel = 0; channel < CHANNELS; channel++) {
      const target = buffer.getChannelData(channel);
      if (poses === frames)
        for (let frame = 0; frame < gardees; frame++) {
          target[frame] = pcm[frame * CHANNELS + channel] / 32768;
        }
      else {
        // L'échantillon posé `j` lit l'onde à `j × frames / gardees` : le
        // morceau couvre toujours ses `frames` échantillons, et le suivant
        // commence là où celui-ci aurait fini.
        const pas = frames / gardees;
        for (let frame = 0; frame < gardees; frame++) {
          const ou = frame * pas;
          const avant = Math.floor(ou);
          const apres = Math.min(frames - 1, avant + 1);
          const part = ou - avant;
          target[frame] =
            (pcm[avant * CHANNELS + channel] * (1 - part) +
              pcm[apres * CHANNELS + channel] * part) /
            32768;
        }
      }
      if (coupe)
        for (let frame = 0; frame < gardees; frame++) target[frame] *= 1 - (frame + 1) / gardees;
      else if (this.allumer)
        for (let frame = 0; frame < Math.min(fondu, gardees); frame++)
          target[frame] *= frame / fondu;
    }
    this.allumer = coupe;
    if (coupe) {
      const rendu = (frames - gardees) / RATE;
      this.aRendre = Math.max(0, this.aRendre - rendu);
      this.rendu += rendu;
      this.depuisCoupe = 0;
    }
    const source = context.createBufferSource();
    source.buffer = buffer;
    source.connect(this.gain);
    source.start(this.playAt);
    this.scheduledOffset =
      performance.now() + (this.playAt - context.currentTime) * 1000 - capturedMs;
    this.playAt += gardees / RATE;
    // Counted in SECONDS rather than chunks: the length of a chunk is an
    // implementation detail, and a test that counted them broke the day they
    // were halved while the behaviour it checked never changed.
    this.played += gardees / RATE;
    this.chunks += 1;
  }

  /**
   * Un bip franc, pour savoir de quel côté chercher.
   *
   * # Pourquoi un bouton qui fait du bruit vaut mieux qu'une analyse
   *
   * Sur un iPhone, un son absent a deux causes qu'aucun chiffre ne distingue: le
   * flux qui n'arrive pas à l'heure, ou la session audio du téléphone qui coupe
   * tout — l'interrupteur sur le côté, une autre application qui a pris la
   * parole, un appel. Dans les deux cas la page dit `running`, compte ses
   * morceaux, et n'a rien d'autre à raconter.
   *
   * Ce bip passe par le MÊME contexte et le MÊME gain que le jeu. S'il s'entend,
   * la sortie fonctionne et le problème est dans notre flux. S'il ne s'entend
   * pas alors que l'état est `running`, c'est le téléphone, et aucune ligne de
   * code n'y changera rien.
   *
   * Une question fermée à la place d'une conversation.
   */
  beep(): void {
    const context = this.context;
    if (context === null || this.gain === null) return;
    const tone = context.createOscillator();
    const shape = context.createGain();
    tone.frequency.value = 660;
    // Une montée et une descente douces: un créneau qui démarre à plein donne un
    // claquement, et on ne saurait pas si on a entendu le bip ou le claquement.
    const now = context.currentTime;
    shape.gain.setValueAtTime(0, now);
    shape.gain.linearRampToValueAtTime(0.4, now + 0.02);
    shape.gain.setValueAtTime(0.4, now + 0.18);
    shape.gain.linearRampToValueAtTime(0, now + 0.22);
    tone.connect(shape);
    shape.connect(this.gain);
    tone.start(now);
    tone.stop(now + 0.24);
  }

  /** Ce que la fenêtre de relevé a vu : la file réelle, plus petite, médiane
   * et plus grande, en ms, ou nul sans morceau joué. `prendre` la remet à
   * zéro (`fenetre.ts`). */
  fenetre(prendre: boolean): { fileMs: [number, number, number] | null } {
    const file = this.file.lire(prendre);
    return { fileMs: file === null ? null : etendue(file) };
  }

  /** Le volume appliqué en ce moment.
   *
   * Lu sur le noeud de gain et non sur ce qu'on lui a demandé: c'est ce que
   * l'oreille entend, et c'est ce qu'un pilote doit vérifier quand il teste une
   * glissière qui s'applique en bougeant.
   */
  volumeNow(): number {
    return this.gain?.gain.value ?? this.volume;
  }

  /** The lead comes back down when nothing has broken. Growing it is what a
   * break costs; keeping it is what the sound costs against the picture, for
   * ever. */
  private trim(): void {
    this.lead = trimmed(this.lead, this.gaps, this.gapsSeen);
    this.gapsSeen = this.gaps;
    // Le suivi de la cadence (SON-5), sur la durée que la carte a jouée
    // depuis le dernier regard : un onglet caché espace les minuteurs.
    const maintenant = this.context?.currentTime ?? null;
    const duree =
      maintenant === null || this.dernierRegard === null ? 0 : maintenant - this.dernierRegard;
    this.dernierRegard = maintenant;
    if (this.fenetreEntamee) this.fenetreEntamee = false;
    else
      this.derive = suivreDerive(
        this.derive,
        this.fileMax === null ? null : this.fileMax * 1000,
        duree,
      );
    this.fileMax = null;
    // Ce que la page peut rendre : ce que la plus petite file des deux
    // dernières secondes avait de trop sur l'avance (SON-1). La plus petite
    // et pas la moyenne : la gigue a besoin de tout ce qu'elle a pris, et
    // seule la marge qu'elle n'a jamais touchée est du retard. Une fenêtre
    // qui a eu un trou n'a rien à rendre : le morceau du réancrage y est
    // posé à l'avance tout juste, et c'est son minimum.
    const surplus = this.fileMin === null ? 0 : this.fileMin - this.lead;
    this.aRendre = surplus > RENDU_SEUIL ? surplus : 0;
    this.fileMin = null;
  }

  /** Une file neuve n'a rien à rendre. */
  private rendreRien(): void {
    this.fileMin = null;
    this.aRendre = 0;
    this.depuisCoupe = RENDU_ESPACE;
    this.allumer = false;
  }
}
