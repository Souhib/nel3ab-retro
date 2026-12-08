/**
 * Ce que le panneau de lancement montre, et le geste qu'il propose.
 *
 * # Pourquoi c'est ici et pas dans `Preparation.tsx`
 *
 * Deux panneaux préparent un jeu: celui des consoles Dolphin et celui des
 * consoles à manette Pro (`SwitchBindings`). Chacun recalculait qui est prêt,
 * qui lance et ce que dit la ligne d'un joueur, et ils ont divergé: la ligne
 * d'un joueur prêt disait « Manette Pro · prêt » dans une salle Xbox 360, et
 * l'en-tête d'une préparation GameCube disait « Wii » (audit T03, T04, P6,
 * 22 novembre 2026). Les deux lisaient ensuite ce module. Depuis le
 * 24 novembre 2026, il n'en reste qu'un, le bloc `Preparation`, pour toutes
 * les consoles : l'en-tête du panneau Pro (`titrePreparation`) est parti avec
 * lui.
 *
 * # Un geste par personne
 *
 * - Le chef lance avec son propre choix: « Je suis prêt » puis « Lancer le
 *   jeu » disaient deux fois la même chose. Le salon accepte le choix du chef
 *   avec le lancement (`launch` avec `pad`).
 * - Les autres confirment: « Je suis prêt ».
 * - Un absent ne bloque plus personne: après `ATTENTE_SANS_MS`, le chef peut
 *   lancer sans lui, et il garde sa place.
 */
import type { Participant, Preparation } from "../client";
import { consoleName } from "./consoles";
import { deviceLabel } from "./faces";
import { CHARGEMENT, de, PREPARATION } from "./mots";
import { NUMERO_UN, numeroLu, padLabel, slotLabel, type Demande, type Slot } from "./saves";

/** Après combien de temps le chef peut lancer sans un joueur.
 *
 * Le même que le salon (`ATTENTE_SANS`, vingt secondes), compté comme lui
 * depuis l'ARRIVÉE du dernier absent (`attenteDesAbsents`). La page compte
 * depuis qu'ELLE voit arriver chacun, donc toujours après le salon: elle ne
 * propose jamais un geste que le salon refuserait pour cause de hâte. */
export const ATTENTE_SANS_MS = 20_000;

/** Quand cette page a vu arriver chaque joueur d'une préparation. */
export type Arrivees = {
  readonly id: string | undefined;
  readonly vus: ReadonlyMap<string, number>;
};

/** Retient l'arrivée des nouveaux joueurs, et garde celle des autres.
 *
 * Une autre préparation repart de zéro. Rend le MÊME objet quand rien n'a
 * changé: le salon renvoie la salle entière à chaque mouvement, et un état
 * React neuf à chaque message redessinerait le panneau pour rien. */
export function retenirArrivees(
  avant: Arrivees | null,
  pending: Pick<Preparation, "id" | "players">,
  maintenant: number,
): Arrivees {
  const memes = avant !== null && avant.id === pending.id;
  const nouveaux = pending.players.filter((one) => !memes || !avant.vus.has(one.claim));
  if (memes && nouveaux.length === 0) return avant;
  const vus = new Map(memes ? avant.vus : []);
  for (const one of nouveaux) vus.set(one.claim, maintenant);
  return { id: pending.id, vus };
}

/** Depuis combien de temps on attend, pour « Lancer sans attendre ».
 *
 * Depuis l'arrivée du DERNIER absent: quelqu'un qui s'assoit à 19 s se prépare
 * peut-être encore à 20 s (relecture du 22 novembre 2026). Un absent que la
 * page n'a pas encore vu arrive maintenant. */
export function attenteDesAbsents(
  pending: Pick<Preparation, "starter" | "players">,
  arrivees: Arrivees,
  maintenant: number,
): number {
  const absents = pending.players.filter((one) => one.claim !== pending.starter && !one.ready);
  if (absents.length === 0) return 0;
  const dernier = Math.max(...absents.map((one) => arrivees.vus.get(one.claim) ?? maintenant));
  return Math.max(0, maintenant - dernier);
}

/** La console dont l'écran des touches dessine les commandes.
 *
 * Celle du jeu PRÉPARÉ pendant une préparation, sinon celle du jeu en cours.
 * L'écran recevait « wii » en dur dès qu'une préparation existait: une
 * préparation GameCube montrait les commandes d'un jeu Wii (audit T04). La Wii
 * ne reste que le repli d'un jeu préparé que la salle ne connaît pas. */
export function consoleDesTouches(
  enPreparation: boolean,
  consolePreparee: string | undefined,
  consoleEnCours: string | undefined,
): string {
  return enPreparation ? (consolePreparee ?? "wii") : (consoleEnCours ?? "gc");
}

/** Sur quelle sauvegarde un jeu démarre, et qui l'a lancé (C6). */
export type SauvegardeDuLancement =
  | { qui: "moi"; texte: string }
  | { qui: "autre"; nom: string; place: number; texte: string }
  | { qui: "salon"; texte: string };

/** Ce que l'écran de chargement dit de la sauvegarde (C6).
 *
 * « Ma sauvegarde » (2) est celle de qui lance. Qui l'a lancé lit « Sur ta
 * sauvegarde. » ; les autres lisent son étiquette, retrouvée par son
 * attribution dans les places. Quand la page ne sait pas qui (un salon
 * d'avant, ou qui a lancé n'a plus de place), le mot du salon tel quel, sans
 * étiquette : une étiquette devinée serait pire que pas d'étiquette.
 *
 * Depuis les sauvegardes multiples (8 décembre 2026, contrats §5.1), qui a
 * lancé une de ses sauvegardes numérotées lit son nom, « Sur « Run 100 % ». »,
 * quand sa page le connaît (`nomDuMien`, lu dans sa liste par le numéro que
 * le salon lui a dit, `saveNumero`). Les autres ne reçoivent ni le nom ni le
 * numéro (réponse 6 du propriétaire), et lisent toujours « l'a lancé sur sa
 * sauvegarde. ». */
export function sauvegardeDuLancement(
  annonce: { save: string; saveSlot?: number; starter?: string },
  moi: string | null | undefined,
  places: readonly { port: number; player?: string | null; claim?: string | null }[],
  nomDuMien: string | null = null,
): SauvegardeDuLancement | null {
  if (annonce.save === "") return null;
  const salon = { qui: "salon", texte: CHARGEMENT.sur(annonce.save) } as const;
  if (annonce.saveSlot !== 2 || annonce.starter === undefined) return salon;
  if (moi != null && annonce.starter === moi)
    return {
      qui: "moi",
      texte: nomDuMien === null ? CHARGEMENT.taSauvegarde : CHARGEMENT.sur(nomDuMien),
    };
  const place = places.find((p) => p.claim === annonce.starter && p.player);
  if (!place?.player) return salon;
  return { qui: "autre", nom: place.player, place: place.port, texte: CHARGEMENT.saSauvegarde };
}

/** Ce que le salon dit du jeu qui tourne et de cette page (`Room`, vu par
 * cette page) : la sauvegarde où le jeu écrit et si cette personne l'a lancé
 * (`lancement`), son numéro à la seule page de qui l'a lancé (`numero`), et
 * si cette page a une identité (une personne `moi`). */
export type SalleRelancee = {
  lancement?: { sauvegarde: string; par: { moi?: boolean }; numero?: unknown } | null;
  people?: readonly { moi?: boolean }[];
};

/** La sauvegarde qu'un changement d'appareil Wii relance, ou `null` quand
 * cette page ne peut pas la reprendre : elle refuse alors, et demande de
 * passer par la bibliothèque.
 *
 * Le salon la résout par la session de la socket qui envoie `begin` : « ma
 * sauvegarde » (2) et « nouvelle partie » (0) vont dans le dossier de cette
 * personne quand la socket a une identité, et 0 va dans la partie neuve
 * commune, `neuve`, quand elle n'en a pas. La page lit donc ce que le salon
 * sait, calculé depuis cette même session : la sauvegarde du lancement en
 * cours (`lancement.sauvegarde`, que le salon compose comme le worker), si
 * cette personne l'a lancé (`par.moi`), et si cette page a une identité.
 *
 * - « commune » (tout débloqué) : 1, la même pour tous.
 * - « lanceur » (le dossier de qui a lancé, après « nouvelle partie » comme
 *   après « ma sauvegarde ») : 2 depuis la page de cette personne, la partie
 *   qu'elle joue. Relancer 0 rangeait dans l'historique la partie qu'elle
 *   venait de commencer (défaut 1.8 b, 7 décembre 2026). Depuis une autre
 *   personne, 2 ouvrirait sa propre sauvegarde, et 0 passerait la partie sur
 *   une autre : refusé.
 * - « neuve » : 0 depuis une page sans identité, la même partie, que rien ne
 *   remet à zéro. Depuis une page identifiée, 0 commencerait une partie au nom
 *   de cette personne et rangerait la sienne dans l'historique : refusé. Sans
 *   identité veut dire que le salon le dit : il marque `moi` sur chaque
 *   personne de la salle, cette page comprise, et aucune ne l'est. Une liste
 *   vide ou une personne sans ce mot ne disent rien : refusé.
 * - « inconnue », ou rien (le salon a redémarré, ou le jeu est revenu par un
 *   autre chemin) : refusé.
 *
 * Jusqu'au 8 décembre 2026, la page décidait d'après l'annonce du lancement
 * et l'identité de `/api/me`. Le salon demande l'identité séparément pour la
 * route et pour la socket, et une réponse peut manquer : une page dont la
 * route n'avait pas d'identité relançait 0 au nom de sa socket identifiée, et
 * une page sans identité relançait 0 après la nouvelle partie d'une personne
 * identifiée, ce qui passait la partie sur `neuve` sans le dire.
 *
 * # Laquelle de tes sauvegardes (sauvegardes multiples, 8 décembre 2026)
 *
 * « lanceur » ne dit pas laquelle. Le salon dit son numéro dans la salle
 * qu'il publie à la page de qui a lancé, et à elle seule
 * (`lancement.numero`) : après une « nouvelle partie » n°3 comme après la
 * reprise du n°3, la relance reprend le n°3, et pour le n°1 elle s'écrit `2`
 * sans numéro, comme avant. Une page rechargée le relit avec la salle.
 *
 * La page le tenait d'abord de l'annonce `saveNumero`, qu'une page rechargée
 * n'a plus : elle relançait alors le n°1 quand sa liste n'avait pas encore
 * répondu, était muette, ou que sa route n'avait pas d'identité (relecture
 * du 8 décembre 2026, défaut 2). Un salon qui numérote écrit toujours le
 * champ : sans numéro lisible, la page refuse au lieu de reprendre le n°1.
 * Un salon d'avant ne l'écrit jamais et n'a que le n°1 : la relance reste 2,
 * sauf si la dernière liste lue (`numerotees`) dit le contraire. */
export function sauvegardeRelancee(
  salle: SalleRelancee | null | undefined,
  numerotees = false,
): Demande | null {
  const lancement = salle?.lancement;
  if (!lancement) return null;
  if (lancement.sauvegarde === "commune") return { save: 1 };
  if (lancement.sauvegarde === "lanceur") {
    if (lancement.par.moi !== true) return null;
    if ("numero" in lancement) {
      const numero = numeroLu(lancement.numero);
      return numero === null ? null : { save: 2, numero };
    }
    return numerotees ? null : { save: 2, numero: NUMERO_UN };
  }
  if (lancement.sauvegarde === "neuve") {
    const people = salle?.people ?? [];
    const sansIdentite = people.length > 0 && people.every((personne) => personne.moi === false);
    return sansIdentite ? { save: 0 } : null;
  }
  return null;
}

/** Ce qu'un salon d'avant le 22 novembre 2026 répond à un chef qui lance sans
 * avoir confirmé: il ignore le `pad` du lancement. */
const REFUS_SANS_CONFIRMATION = "Chaque joueur doit confirmer sa configuration.";

/** Le lancement du chef, compris aussi par un salon d'avant.
 *
 * Pendant une mise en service, la page (servie par le worker reconstruit) peut
 * être neuve et le salon encore ancien. Ce salon refuse un chef qui n'a pas
 * confirmé, et le chef n'a plus de bouton « Je suis prêt »: aucun jeu préparé
 * ne se lançait (vérification finale du 22 novembre 2026). Face à ce refus,
 * la page confirme le choix du chef puis relance, comme une page d'avant. Un
 * salon d'aujourd'hui a déjà confirmé ce choix au premier lancement: le second
 * passage ne change rien chez lui, et son refus se redit tel quel.
 *
 * « Sans attendre » n'existe pas chez un salon d'avant: son refus se dit. */
export async function lancerEnChef(
  send: (action: Record<string, unknown>) => Promise<void>,
  lancement: { id: string | undefined; pad: number; sans_attendre?: true },
): Promise<void> {
  try {
    await send({ action: "launch", ...lancement });
  } catch (error) {
    const ancien = error instanceof Error && error.message === REFUS_SANS_CONFIRMATION;
    if (!ancien || lancement.sans_attendre) throw error;
    await send({ action: "choose", id: lancement.id, pad: lancement.pad, ready: true });
    await send({ action: "launch", ...lancement });
  }
}

/** Le nom de l'appareil d'une place, dans la salle de ce jeu.
 *
 * `deviceLabel` connaît la salle: « manette Xbox 360 » pour une Xbox 360.
 * `padLabel` est le repli d'une console inconnue de la page. */
export function nomAppareil(pad: number | null | undefined, console: string | undefined): string {
  if (pad === null || pad === undefined) return "appareil à choisir";
  return deviceLabel(pad, console) ?? padLabel(pad);
}

/** Ce que la ligne d'un joueur dit de lui. */
export function ligneJoueur(joueur: Participant, console: string | undefined): string {
  return joueur.ready ? `${nomAppareil(joueur.pad, console)} · prêt` : "se prépare";
}

/** Des noms en une phrase: « Bo », « Bo et Cleo », « Bo, Cleo et Dami ». */
export function enUneListe(noms: readonly string[]): string {
  if (noms.length <= 1) return noms[0] ?? "";
  return `${noms.slice(0, -1).join(", ")} et ${noms[noms.length - 1]}`;
}

/** Le geste principal du panneau, pour cette personne. */
export type Geste =
  | { quoi: "lancer"; label: string; actif: boolean }
  | { quoi: "pret"; label: string; actif: true };

export type Gestes = {
  /** Rien pour qui regarde sans place. */
  principal: Geste | null;
  /** Lancer sans les absents, quand le délai est passé. */
  sansAttendre: { label: string; note: string } | null;
  /** Une phrase sur ce qu'on attend, ou rien. */
  attente: string | null;
};

/**
 * Le geste de chacun, d'après la préparation et le temps écoulé.
 *
 * `moi` est l'attribution de cette page; `attenduMs` le temps depuis que la page
 * voit cette préparation. `console` nomme l'appareil donné à un absent.
 */
export function gestesDuLancement(
  pending: Preparation,
  moi: string | null,
  attenduMs: number,
  console?: string,
): Gestes {
  const joueur = pending.players.find((one) => one.claim === moi);
  if (!joueur) return { principal: null, sansAttendre: null, attente: null };
  const chef = pending.players.find((one) => one.claim === pending.starter);
  const absents = pending.players.filter((one) => one.claim !== pending.starter && !one.ready);
  const nomsAbsents = enUneListe(absents.map((one) => one.name ?? `place ${one.port}`));
  if (pending.starter === moi) {
    const pret = absents.length === 0;
    return {
      principal: { quoi: "lancer", label: "Lancer le jeu", actif: pret },
      sansAttendre:
        !pret && attenduMs >= ATTENTE_SANS_MS
          ? {
              label: `Lancer sans attendre ${nomsAbsents}`,
              note: `${nomsAbsents} ${absents.length > 1 ? "gardent leur" : "garde sa"} place, avec ${
                pending.allowed.length > 1
                  ? `${absents.length > 1 ? "leur" : "son"} choix ou la `
                  : "la "
              }${nomAppareil(pending.allowed[0], console)}.`,
            }
          : null,
      attente: pret ? null : `En attente ${de(nomsAbsents)}.`,
    };
  }
  return {
    principal: {
      quoi: "pret",
      label: joueur.ready ? "Modifier ma configuration" : "Je suis prêt",
      actif: true,
    },
    sansAttendre: null,
    attente: joueur.ready ? `${chef?.name ?? "Le chef"} lance le jeu.` : null,
  };
}

/** Une liste d'appareils n'a de sens qu'avec plus d'un choix.
 *
 * Une préparation GameCube proposait une liste à une seule option, « manette
 * GameCube », puis une seconde liste qui semblait choisir la même chose
 * (audit P6). Avec un seul appareil, on le nomme. */
export const choixAppareil = (allowed: readonly number[]): boolean => allowed.length > 1;

/** La scène « pret » d'Aïn à jouer entre deux annonces de la préparation :
 * « un » quand un joueur vient de dire qu'il est prêt, « tous » quand le
 * dernier le dit, `null` sinon.
 *
 * Seul un passage de non prêt à prêt compte, entre deux messages lus par
 * CETTE page : une page qui arrive quand tous sont prêts n'a rien vu passer,
 * et le même message deux fois ne joue rien. */
export function scenePret(
  avant: readonly Participant[] | null,
  apres: readonly Participant[],
): "un" | "tous" | null {
  if (avant === null) return null;
  const etait = new Map(avant.map((p) => [p.claim, p.ready]));
  if (!apres.some((p) => p.ready && etait.get(p.claim) === false)) return null;
  return apres.every((p) => p.ready) ? "tous" : "un";
}

/** Le titre du bloc de préparation : qui lance le prochain jeu (P4, P8).
 *
 * Il remplace « Avant de jouer · Console » en capitales : la console va dans
 * la ligne du jeu (`ligneDuJeu`), et le titre dit ce qui se passe. */
export function titreDuBloc(pending: Preparation, moi: string | null): string {
  if (pending.starter === moi) return PREPARATION.moi;
  const chef = pending.players.find((p) => p.claim === pending.starter);
  return PREPARATION.lance(chef?.name ?? PREPARATION.quelquun);
}

/** La ligne sous le titre : la console du jeu préparé et sa sauvegarde
 * (P4, P5). Une console inconnue de la page ne se nomme pas. `sauvegarde`
 * remplace le mot du code quand la page en sait plus (`sauvegardePreparee`). */
export function ligneDuJeu(
  console: string | undefined,
  save: number,
  sauvegarde: string = slotLabel(save as Slot),
): string {
  const ligne = PREPARATION.sauvegarde(sauvegarde);
  const nom = consoleName(console);
  return nom ? `${nom} · ${ligne}` : ligne;
}

/** La sauvegarde que la ligne du jeu nomme, pour CETTE page (D86, trou connu).
 *
 * « ma sauvegarde » (2) est celle de qui lance. Sa page lit son nom,
 * `nomDuMien`, tiré de sa liste par le numéro que le salon ne dit qu'à elle
 * (`Room.numero_prepare`) : le nom choisi, sinon « Sauvegarde n ». Sans lui,
 * son mot d'avant. Les autres pages lisent « la sauvegarde de … », jamais un
 * nom ni un numéro (réponse 6 du propriétaire) : elles lisaient « ma
 * sauvegarde » jusqu'au 8 décembre 2026. Les autres codes gardent leur mot. */
export function sauvegardePreparee(
  pending: Pick<Preparation, "save" | "starter" | "players">,
  moi: string | null,
  nomDuMien: string | null,
): string {
  const mot = slotLabel(pending.save as Slot);
  if (pending.save !== 2) return mot;
  if (moi !== null && pending.starter === moi) return nomDuMien ?? mot;
  const chef = pending.players.find((p) => p.claim === pending.starter);
  return PREPARATION.saSauvegarde(chef?.name ?? null);
}

/** Ce que dit le bouton START d'une place pendant une préparation (P3) :
 * « pret » ou « choisit », par numéro de place. Une place hors de la
 * préparation n'y figure pas. */
export function etatParPlace(pending: Preparation): ReadonlyMap<number, "pret" | "choisit"> {
  return new Map(pending.players.map((p) => [p.port, p.ready ? "pret" : "choisit"]));
}

/** Le compte de qui regarde (P9) : « 1 joueur sur 2 est prêt. » */
export function comptePrets(pending: Preparation): string {
  return PREPARATION.prets(pending.players.filter((p) => p.ready).length, pending.players.length);
}
