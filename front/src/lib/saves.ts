/**
 * Les sauvegardes d'un jeu, du côté de la page : les emplacements communs,
 * et les tiennes que le salon liste (ADR D83, sauvegardes multiples).
 *
 * Les codes viennent de `nel3ab_emulator::saves::Slot`, qui est l'endroit où ils
 * sont définis. Ici on ne fait que les nommer pour l'écran.
 *
 * Rien n'est retenu d'une soirée à l'autre, et c'est voulu. Le choix se fait au
 * lancement, sur le jeu qu'on lance, donc un souvenir ne ferait que décider en
 * silence à la place de quelqu'un qui a le panneau sous les yeux. Le curseur
 * part sur « nouvelle partie »: quelqu'un qui découvre un jeu doit le découvrir, et
 * tout débloquer est un choix plutôt qu'un état où on se retrouve.
 */

import type { Emplacement } from "../client";
import { moment } from "./bibliotheque";
import { familleDeSauvegarde } from "./consoles";
import type { Choix } from "./menu";
import { MA_SAUVEGARDE, MES_SAUVEGARDES, NOUVELLE_PARTIE } from "./mots";

/** Ce qu'un emplacement est, tel qu'il voyage sur le fil. */
export type Slot = 0 | 1 | 2;

export const SLOTS: readonly { id: Slot; label: string; note: string }[] = [
  { id: 0, label: "nouvelle partie", note: "rien de débloqué, comme à la sortie du jeu" },
  // Une note qui vaut pour tous les jeux: « personnages, circuits, coupes »
  // se lisait aussi sous Mario Party (audit T06).
  {
    id: 1,
    label: "tout débloqué",
    note: "tout ce que le jeu permet de débloquer, commun à la salle",
  },
  // « reprendre » ne disait pas à qui; « ma sauvegarde » le dit, et les autres
  // lisent « la sauvegarde de … » (le salon, `handlers.annonce_de`). Sa note
  // suit la liste de tes sauvegardes (`launchPicks`, ADR D83) : celle-ci est
  // ce qu'elle dit pendant qu'elle se lit, sans rien promettre.
  { id: 2, label: "ma sauvegarde", note: MA_SAUVEGARDE.lecture },
] as const;

/** L'emplacement personnel, qui n'existe que si le salon sait qui tu es.
 *
 * Le worker ne peut pas nommer un dossier d'après quelqu'un qu'il ne connaît
 * pas: l'identité vient du salon, qui la tient du proxy. Proposer cette ligne
 * sans lui ferait cliquer sur un choix qui retombe en silence sur la partie
 * neuve, ce qui est exactement le repli muet que ce projet corrige partout. */
export const PERSONAL: Slot = 2;

/** Les appareils qu'un jeu Wii peut présenter, un choix par place.
 *
 * Une seule à la fois, jamais les deux: elles lisent le même tuyau, et un jeu
 * qui voit les deux compte deux manettes pour une personne. À deux joueurs, le
 * premier occupe deux places et le second n'entre jamais.
 */
export type Pad = 0 | 1 | 2 | 3;

export const PADS: readonly { id: Pad; label: string; note: string }[] = [
  {
    id: 0,
    label: "manette GameCube",
    note: "pour les jeux Wii qui l'acceptent, comme Mario Kart",
  },
  {
    id: 1,
    label: "Wiimote et Nunchuk",
    note: "pour les jeux qui n'acceptent qu'elle. Les sticks font le mouvement.",
  },
  {
    id: 2,
    label: "guitare",
    note: "pour Guitar Hero. Cinq frettes sur les boutons, le grattage sur la croix.",
  },
  { id: 3, label: "Wiimote seule", note: "Sans accessoire, notamment pour Mario Party 8 et 9." },
] as const;

/** Le dernier appareil connu sert d'aperçu avant de recevoir la place.
 * Le worker annonce ensuite l'appareil réellement branché sur cette place.
 * Depuis la préparation collective (ADR D17), ce cache ne décide plus à lui
 * seul de la configuration d'un lancement Wii. */
const PAD_KEY = "nel3ab:pad";

export function storedPad(): Pad {
  try {
    // Relu par la table plutôt que comparé à une chaîne: la version d'avant
    // testait `=== "1"`, donc l'arrivée d'un troisième choix aurait ramené
    // silencieusement tout le monde à la manette GameCube.
    const found = Number(localStorage.getItem(PAD_KEY));
    return PADS.find((one) => one.id === found)?.id ?? 0;
  } catch {
    return 0;
  }
}

export function rememberPad(pad: Pad): void {
  try {
    localStorage.setItem(PAD_KEY, String(pad));
  } catch {
    // Navigation privée: le choix vaut le temps de l'onglet.
  }
}

/** L'appareil de la trame Pro : la manette des salles Switch, Switch 2, Xbox
 * 360 et PlayStation, le seul que leur manifeste propose (`devices: [4]` dans
 * consoles.json). Hors de `PADS`, qui liste les choix d'une place Wii. Le nom
 * de la manette d'une salle connue vient de sa face (`deviceLabel`). */
export const PRO_PAD = { id: 4, label: "manette Pro" } as const;

/** Ce qu'on affiche pour un appareil, sans savoir de quelle salle.
 *
 * Jusqu'au 22 novembre 2026, un code hors de `PADS` retombait sur « manette
 * GameCube », et la fiche d'un jeu Switch, dont l'appareil est la manette Pro
 * (code 4), annonçait une manette GameCube. La première correction disait
 * « appareil 4 inconnu », ce que la préparation d'un jeu Switch affichait alors
 * pour chaque joueur prêt. Le code 4 se nomme donc ici. Un écran qui connaît la
 * salle passe par `deviceLabel` (lib/faces), qui nomme la manette d'une Xbox 360
 * « manette Xbox 360 »: la préparation le fait depuis le 22 novembre 2026
 * (`lib/lancement`). Un code que personne ne présente reste inconnu, et le dit. */
export function padLabel(pad: number): string {
  if (pad === PRO_PAD.id) return PRO_PAD.label;
  return PADS.find((one) => one.id === pad)?.label ?? `appareil ${pad} inconnu`;
}

/** Le numéro d'une sauvegarde personnelle, de 1 à 99 (contrats du chantier
 * des sauvegardes multiples, §1.1). Le n°1 est le dossier d'aujourd'hui,
 * `joueur-<clé>` ; les suivants, `joueur-<clé>-s<n>`. Il ne se construit que
 * par `numeroLu` : 0, 100, 2.5 ou un texte ne s'écrivent pas (règle 3). */
export type Numero = number & { readonly __numero: "sauvegarde" };

/** Le dernier numéro qu'un salon donne (`NUMEROS_EPUISES` au-delà). */
export const NUMERO_MAX = 99;

/** Le n°1 : la sauvegarde de chacun d'avant les numéros, et celle que
 * « ma sauvegarde » reprend face à un salon qui ne numérote pas. */
export const NUMERO_UN = 1 as Numero;

/** Un numéro de 1 à 99, entier, ou rien. Un booléen n'en est pas un : `true`
 * vaut 1 pour `Number`, et le salon refuse ce mélange lui aussi (§2.3). */
export function numeroLu(brut: unknown): Numero | null {
  return typeof brut === "number" && Number.isInteger(brut) && brut >= 1 && brut <= NUMERO_MAX
    ? (brut as Numero)
    : null;
}

/** Au plus cinq sauvegardes vivantes par personne et par jeu (réponse 5 du
 * propriétaire, plafond dès la première étape le 8 décembre 2026). Le salon
 * tient la règle et refuse la sixième (`PLAFOND`, contrats §4.1) ; la fiche
 * le dit avant, en grisant « nouvelle partie », sur le même compte : la liste
 * stricte ne montre que les vivantes. */
export const PLAFOND = 5;

/** Ce que « Lancer » demande au salon (`begin`, contrats §3.3). Une seule
 * écriture par demande : `numero` vaut 1 pour « ma sauvegarde » d'un salon
 * qui ne numérote pas comme pour « Sauvegarde 1 », et le message ne le porte
 * que de 2 à 99 (`champsDuBegin`). « nouvelle partie » ne porte jamais de
 * numéro : c'est le salon qui le choisit, au lancement. */
export type Demande = { save: 0 } | { save: 1 } | { save: 2; numero: Numero };

/** « nouvelle partie », ce que la page demande quand elle ne sait rien
 * d'autre (un disque sans choix de sauvegarde). */
export const NOUVELLE: Demande = { save: 0 };

/** Les champs d'une demande dans le message `begin` : `{save: 2}` pour le
 * n°1, `{save: 2, numero}` de 2 à 99. Le n°1 n'a qu'une écriture, sans
 * numéro, comme `2` sur la ligne du worker ; le salon refuse `numero: 1`. */
export function champsDuBegin(demande: Demande): { save: Slot; numero?: number } {
  return demande.save === 2 && demande.numero !== NUMERO_UN
    ? { save: 2, numero: demande.numero }
    : { save: demande.save };
}

/** L'identifiant d'un choix de la fiche : la grammaire du champ
 * « sauvegarde » (contrats §2.1), sans `0-<n>` puisque la page ne choisit pas
 * le numéro d'une nouvelle partie. `0`, `1`, `2` (le n°1, ou la ligne grisée),
 * `2-<n>`. */
export function idDuChoix(demande: Demande): string {
  return demande.save === 2 && demande.numero !== NUMERO_UN
    ? `2-${demande.numero}`
    : String(demande.save);
}

/** Le numéro d'un identifiant `2-<n>` : de 2 à 99, en chiffres ASCII, sans
 * zéro devant ni signe. */
const ID_NUMEROTE = /^2-([2-9]|[1-9][0-9])$/;

/** La demande qu'un identifiant de choix désigne, ou rien. Une seule écriture
 * par demande : `2-1`, `2-07`, `0-3`, `2-100`, `+2` ou `2-x` ne désignent
 * rien, et un identifiant qui ne désigne rien ne lance rien (le repli
 * silencieux sur « nouvelle partie » a fait démarrer tous les jeux Wii sur
 * la mauvaise sauvegarde, voir `launchPicks`). */
export function demandeLue(id: string): Demande | null {
  if (id === "0") return { save: 0 };
  if (id === "1") return { save: 1 };
  if (id === "2") return { save: 2, numero: NUMERO_UN };
  const lu = ID_NUMEROTE.exec(id);
  const numero = lu ? numeroLu(Number(lu[1])) : null;
  return numero === null ? null : { save: 2, numero };
}

/** Une sauvegarde personnelle telle que le salon la décrit, réduite à ce que
 * la fiche en montre : quand elle a été écrite. */
export type Personnelle = { derniereEcriture: string | null };

/** Une sauvegarde de la liste d'un salon qui numérote (contrats §3.1) : son
 * numéro, et le nom qu'elle affiche, `nom` sinon `nom_par_defaut`. La page
 * ne compose jamais ce nom : « Sauvegarde 3 » est un mot du salon. */
export type Numerotee = Personnelle & { numero: Numero; nom: string };

/** Une sauvegarde de la liste, rangée sous une clé de jeu, avec le dossier
 * où le worker la range (`familleDeSauvegarde` de sa console). */
export type Rangee = Personnelle & { famille: string };
export type RangeeNumerotee = Numerotee & { famille: string };

/** La liste du salon, lue pour une identité (`GET /api/me/sauvegardes`),
 * rangée par clé de jeu.
 *
 * - `lues` : aucune entrée ne porte de numéro, un salon d'avant les
 *   sauvegardes multiples (le mode D83), ou une liste vide, qui ne dit rien
 *   du salon (contrats §3.10) ;
 * - `numerotees` : chaque entrée porte son numéro ;
 * - `muettes` : elle n'a pas répondu, pas une liste, une liste mêlée, ou le
 *   salon dit qu'elle serait incomplète. */
export type MesSauvegardes =
  | { etat: "lues"; parCle: ReadonlyMap<string, readonly Rangee[]> }
  | { etat: "numerotees"; parCle: ReadonlyMap<string, readonly RangeeNumerotee[]> }
  | { etat: "muettes" };

/** Ce que la fiche d'un jeu sait de tes sauvegardes, pour une identité
 * connue : la liste se lit encore (la fiche attend, grisée), elle est lue
 * (d'un salon d'avant, ou d'un salon qui numérote ; vide ou non), elle ne
 * répond pas, ou le jeu n'a pas de clé qui le relie. */
export type Personnelles =
  | { etat: "lecture" }
  | { etat: "lues"; sauvegardes: readonly Personnelle[] }
  | { etat: "numerotees"; sauvegardes: readonly Numerotee[] }
  | { etat: "muettes" }
  | { etat: "sansCle" };

/** Le temps laissé au salon pour répondre. Sans borne, une liste qui ne
 * répond jamais laissait la fiche grisée pour toujours : ne pas répondre à
 * temps, c'est ne pas répondre. La lecture parcourt les sauvegardes sur le
 * disque (`sauvegardes.mesurer`) ; cinq secondes laissent de la marge. */
export const LISTE_DELAI_MS = 5_000;

/** L'`id` d'une sauvegarde : 16 chiffres hexadécimaux en minuscules, opaques
 * (contrats §3.1). La salle ne le lit pas ni ne le renvoie (seul le carnet
 * renomme) ; elle vérifie sa forme comme celle des autres champs. */
const ID_SAUVEGARDE = /^[0-9a-f]{16}$/;

/** Un texte non vide, ou rien. */
const texteNonVide = (brut: unknown): brut is string => typeof brut === "string" && brut !== "";

/** Le numéro et le nom d'une entrée d'un salon qui numérote, `null` pour une
 * entrée d'un salon d'avant (aucun des quatre champs), `undefined` pour une
 * forme inattendue : un champ sans les autres, un numéro hors de 1 à 99, un
 * nom vide (le salon retire un nom vide, §3.9). */
function numeroteeLue(
  champs: Record<string, unknown>,
): { numero: Numero; nom: string } | null | undefined {
  const { numero, nom, nom_par_defaut: defaut, id } = champs;
  const presents = [numero, nom, defaut, id].filter((v) => v !== undefined).length;
  if (presents === 0) return null;
  const lu = numeroLu(numero);
  if (presents !== 4 || lu === null) return undefined;
  if (nom !== null && !texteNonVide(nom)) return undefined;
  if (!texteNonVide(defaut)) return undefined;
  if (typeof id !== "string" || !ID_SAUVEGARDE.test(id)) return undefined;
  return { numero: lu, nom: nom ?? defaut };
}

/** Une entrée de la liste du salon, vérifiée champ par champ. Une forme
 * inattendue rejette la liste entière, plutôt que d'en garder la moitié et de
 * dire « pas de sauvegarde » d'un jeu qui en a une. */
function emplacementLu(brut: unknown):
  | (Pick<Emplacement, "cle" | "cles"> & {
      console: string;
      numerotee: { numero: Numero; nom: string } | null;
    } & Personnelle)
  | null {
  if (typeof brut !== "object" || brut === null) return null;
  const champs = brut as Record<string, unknown>;
  const { cle, cles, console, sauvegarde } = champs;
  if (cle !== undefined && cle !== null && typeof cle !== "string") return null;
  if (cles !== undefined && !(Array.isArray(cles) && cles.every((c) => typeof c === "string")))
    return null;
  if (typeof console !== "object" || console === null) return null;
  const code = (console as Record<string, unknown>).code;
  if (typeof code !== "string") return null;
  if (typeof sauvegarde !== "object" || sauvegarde === null) return null;
  const quand = (sauvegarde as Record<string, unknown>).derniere_ecriture;
  if (quand !== null && typeof quand !== "string") return null;
  const numerotee = numeroteeLue(champs);
  if (numerotee === undefined) return null;
  return {
    cle,
    cles: cles as string[] | undefined,
    console: code,
    derniereEcriture: quand,
    numerotee,
  };
}

/** La liste que lit la fiche : stricte, et numérotée.
 *
 * `strict=1` : le salon refuse (503) une liste qu'il sait incomplète, une
 * console de la bibliothèque dont il ne lit pas la racine ou aucune
 * bibliothèque lisible, au lieu de la taire : la fiche lirait sinon « aucune
 * sauvegarde » d'un jeu qui en a une, et pousserait vers « nouvelle partie »
 * (relecture du 7 décembre 2026, ADR D83).
 *
 * `numeros=1` : chaque sauvegarde, avec son numéro et son nom (contrats
 * §3.1). Sans lui, le salon ne rend que les n°1, ce qu'une page d'avant sait
 * lire : elle reprend par `save: 2`, donc le n°1, et montrerait sinon la date
 * d'un n°3 sur une ligne qui reprend le n°1. Un salon d'avant ignore les deux
 * paramètres et répond comme avant. */
export const MA_LISTE = "/api/me/sauvegardes?strict=1&numeros=1";

/** Range chaque sauvegarde sous chacune de ses `cles`, avec le dossier de
 * sa console. Rend `null` quand deux entrées d'un même jeu et d'un même
 * dossier portent le même numéro : la fiche aurait deux lignes pour une
 * seule sauvegarde, sans pouvoir dire laquelle est la bonne. */
function ranger<T extends Personnelle>(
  lus: readonly { cles: readonly string[]; famille: string; sauvegarde: T }[],
  numero: (une: T) => number | null,
): Map<string, (T & { famille: string })[]> | null {
  const parCle = new Map<string, (T & { famille: string })[]>();
  for (const { cles, famille, sauvegarde } of lus) {
    for (const cle of new Set(cles)) {
      const deja = parCle.get(cle) ?? [];
      const n = numero(sauvegarde);
      if (n !== null && deja.some((une) => une.famille === famille && numero(une) === n))
        return null;
      deja.push({ ...sauvegarde, famille });
      parCle.set(cle, deja);
    }
  }
  return parCle;
}

/** Lit la liste du salon et la range par clé de jeu.
 *
 * Une sauvegarde va sous chacune de ses `cles` : deux fichiers peuvent mener
 * le worker au même dossier. Un salon d'avant le 7 décembre 2026 n'envoie que
 * `cle`, qui compte seule alors. Une sauvegarde sans clé n'est reliée à
 * aucun jeu du catalogue (un jeu retiré de la bibliothèque) : le worker ne la
 * reprendrait pour aucun jeu de la salle, et elle ne compte pour aucun.
 * Chacune garde le dossier de sa console (`familleDeSauvegarde`) : une clé
 * seule relierait la sauvegarde GameCube d'un ancien « Game.iso » au disque
 * PS2 du même nom.
 *
 * Le mode se décide sur la liste lue (contrats §3.10) : une entrée au moins
 * porte `numero`, elles le portent toutes ; aucune, c'est un salon d'avant.
 * Une liste mêlée est rejetée entière, comme une entrée mal formée : la
 * fiche ne saurait pas si « ma sauvegarde » reprend le n°1 ou une autre.
 *
 * L'ordre du salon est gardé : la plus récemment écrite d'abord, une vide en
 * dernier, puis le plus grand numéro (§3.1). La page ne le refait pas. */
export async function readMine(url: string | URL = MA_LISTE): Promise<MesSauvegardes> {
  const arret = new AbortController();
  const borne = setTimeout(() => arret.abort(), LISTE_DELAI_MS);
  try {
    const response = await fetch(url, { cache: "no-store", signal: arret.signal });
    if (!response.ok) return { etat: "muettes" };
    const value: unknown = await response.json();
    if (!Array.isArray(value)) return { etat: "muettes" };
    const lus = value.map(emplacementLu);
    const entrees = lus.filter((lu) => lu !== null);
    if (entrees.length !== lus.length) return { etat: "muettes" };
    const placees = entrees.map((lu) => ({
      lu,
      cles: lu.cles !== undefined ? lu.cles : lu.cle ? [lu.cle] : [],
      famille: familleDeSauvegarde(lu.console),
    }));
    const numerotees = placees.filter(({ lu }) => lu.numerotee !== null).length;
    if (numerotees === 0) {
      const parCle = ranger(
        placees.map(({ lu, cles, famille }) => ({
          cles,
          famille,
          sauvegarde: { derniereEcriture: lu.derniereEcriture },
        })),
        () => null,
      );
      return parCle === null ? { etat: "muettes" } : { etat: "lues", parCle };
    }
    if (numerotees !== placees.length) return { etat: "muettes" };
    const parCle = ranger(
      placees.flatMap(({ lu, cles, famille }) =>
        lu.numerotee === null
          ? []
          : [
              {
                cles,
                famille,
                sauvegarde: { derniereEcriture: lu.derniereEcriture, ...lu.numerotee },
              },
            ],
      ),
      (une) => une.numero,
    );
    return parCle === null ? { etat: "muettes" } : { etat: "numerotees", parCle };
  } catch {
    // Pas de réponse, une page HTML (une salle servie sans salon), ou la
    // borne : la fiche le dit (`MA_SAUVEGARDE.muettes`).
    return { etat: "muettes" };
  } finally {
    clearTimeout(borne);
  }
}

/** Ce que la liste dit d'un jeu, par sa clé ET le dossier de sa console :
 * la sauvegarde que le worker reprendrait pour ce jeu est rangée là, et nulle
 * part ailleurs. Un jeu sans clé (un worker d'avant le 21 novembre 2026) ne
 * se relie à rien, et la fiche le dit pour cette raison-là. */
export function personnellesDuJeu(
  mes: MesSauvegardes,
  cle: string | null | undefined,
  console: string | null | undefined,
): Personnelles {
  if (!cle) return { etat: "sansCle" };
  if (mes.etat === "muettes") return { etat: "muettes" };
  const famille = familleDeSauvegarde(console ?? "?");
  if (mes.etat === "numerotees")
    return {
      etat: "numerotees",
      sauvegardes: (mes.parCle.get(cle) ?? [])
        .filter((une) => une.famille === famille)
        .map(({ derniereEcriture, numero, nom }) => ({ derniereEcriture, numero, nom })),
    };
  return {
    etat: "lues",
    sauvegardes: (mes.parCle.get(cle) ?? [])
      .filter((une) => une.famille === famille)
      .map(({ derniereEcriture }) => ({ derniereEcriture })),
  };
}

/** Le nom qu'une sauvegarde numérotée de ce jeu affiche dans la liste, ou
 * rien : la liste n'est pas lue, ne numérote pas, ou n'a pas ce numéro.
 * L'écran de chargement de qui lance le redit (contrats §5.1). */
export function nomDeLaSauvegarde(
  mes: MesSauvegardes | null,
  cle: string | null | undefined,
  console: string | null | undefined,
  numero: Numero,
): string | null {
  if (mes === null) return null;
  const miennes = personnellesDuJeu(mes, cle, console);
  if (miennes.etat !== "numerotees") return null;
  return miennes.sauvegardes.find((une) => une.numero === numero)?.nom ?? null;
}

/** Les mots qui disent quand une sauvegarde a été écrite. */
type MotsDeDate = {
  ecrite: (quand: string) => string;
  vide: string;
  sansDate: string;
};

/** Quand une sauvegarde a été écrite, dit comme on le dit. Une date à venir
 * (l'horloge de l'appareil en retard) se dit par son jour plutôt que d'être
 * tue ; une date illisible ne se devine pas. */
function dateDite(p: Personnelle, maintenant: Date, mots: MotsDeDate): string {
  if (p.derniereEcriture === null) return mots.vide;
  const date = new Date(p.derniereEcriture);
  if (Number.isNaN(date.getTime())) return mots.sansDate;
  // `moment` ne dit rien d'une date à venir : lue depuis plus tard, elle
  // devient « le 7 décembre ».
  const quand =
    moment(p.derniereEcriture, maintenant) ??
    moment(p.derniereEcriture, new Date(date.getTime() + 8 * 86_400_000));
  return quand === null ? mots.sansDate : mots.ecrite(quand);
}

/** La note de « ma sauvegarde » (salon d'avant les numéros, ADR D83). */
export function noteDeSauvegarde(p: Personnelle, maintenant: Date): string {
  return dateDite(p, maintenant, MA_SAUVEGARDE);
}

/** La note d'une de tes sauvegardes numérotées : « écrite hier soir ». Son
 * nom dit déjà qu'elle est à toi. */
export function noteDeLaMienne(p: Personnelle, maintenant: Date): string {
  return dateDite(p, maintenant, MES_SAUVEGARDES);
}

/** Un emplacement par son code, dans `SLOTS`. */
const emplacementDe = (id: Slot) => SLOTS.find((une) => une.id === id) ?? SLOTS[0];

/** Ce que le panneau de lancement propose, et ce qu'un choix veut dire.
 *
 * # Pourquoi ce n'est pas écrit dans `App.tsx`
 *
 * Ça l'a été, et ça a caché un défaut pendant deux jours. Le panneau croisait
 * les deux emplacements avec les deux manettes, ce qui donnait quatre entrées
 * numérotées « 0-0 » à « 1-1 ». Quand la manette a déménagé dans les réglages,
 * le lecteur de choix est passé à `id === "1"`, qui ne peut être vrai pour
 * AUCUNE de ces quatre entrées. Tout jeu Wii démarrait donc sur « partie
 * neuve », y compris quand on demandait « tout débloqué ». Rien n'échouait: le
 * jeu se lançait, simplement pas celui qu'on avait demandé.
 *
 * Les deux moitiés vivent ici ensemble pour qu'elles ne puissent plus diverger,
 * et un essai les compare l'une à l'autre plutôt qu'à une liste écrite à la
 * main, qui serait la même erreur recopiée.
 *
 * # L'ordre (8 décembre 2026)
 *
 * « nouvelle partie », puis tes sauvegardes, puis « tout débloqué » en
 * dernier : le croquis de la proposition des sauvegardes multiples, que le
 * propriétaire a retenu (question 3). D83 mettait « ma sauvegarde » après
 * « tout débloqué ». L'ordre est le même face à un salon d'avant : une liste
 * vide ne dit rien du salon, et les deux modes y montrent la même fiche
 * (contrats §3.10). `SLOTS` garde son ordre, que le salon lit.
 *
 * # Face à un salon qui numérote
 *
 * Une ligne par sauvegarde, dans l'ordre du salon, sous son nom. Au plafond,
 * « nouvelle partie » reste à sa place, grisée, et dit pourquoi ; le curseur
 * part sur la première ligne qui se coche (`premierChoix`). */
export function launchPicks(
  personal: Personnelles | null = null,
  unlocked = false,
  maintenant: Date = new Date(),
): (Choix & { hint: string })[] {
  const neuve = emplacementDe(0);
  const debloque = emplacementDe(1);
  return [
    { id: idDuChoix({ save: 0 }), label: neuve.label, ...noteDeNouvellePartie(personal) },
    ...lignesPersonnelles(personal, maintenant),
    ...(unlocked
      ? [{ id: idDuChoix({ save: 1 }), label: debloque.label, hint: debloque.note }]
      : []),
  ];
}

/** Tes lignes : « ma sauvegarde » (ADR D83) face à un salon d'avant, une
 * ligne par sauvegarde face à un salon qui numérote. Sans identité, rien ;
 * liste muette ou jeu sans clé, rien (la fiche le dit sous ses choix) ; en
 * lecture, la ligne qui ne promet rien ; lue sans sauvegarde de ce jeu, la
 * ligne grisée qui dit pourquoi, dans les deux modes. */
function lignesPersonnelles(
  personal: Personnelles | null,
  maintenant: Date,
): (Choix & { hint: string })[] {
  const perso = emplacementDe(PERSONAL);
  const sienne = { id: idDuChoix({ save: 2, numero: NUMERO_UN }), label: perso.label };
  if (personal === null || personal.etat === "muettes" || personal.etat === "sansCle") return [];
  if (personal.etat === "lecture") return [{ ...sienne, hint: MA_SAUVEGARDE.lecture }];
  if (personal.sauvegardes.length === 0)
    return [{ ...sienne, hint: MA_SAUVEGARDE.aucune, disabled: true }];
  if (personal.etat === "lues") {
    const [la] = personal.sauvegardes;
    return la === undefined ? [] : [{ ...sienne, hint: noteDeSauvegarde(la, maintenant) }];
  }
  return personal.sauvegardes.map((une) => ({
    id: idDuChoix({ save: 2, numero: une.numero }),
    label: une.nom,
    hint: noteDeLaMienne(une, maintenant),
  }));
}

/** La note de « nouvelle partie », et si elle se choisit. Sans identité,
 * celle de la partie neuve commune ; avec, à ton nom. Face à un salon
 * d'avant, « la précédente » seulement quand la liste en dit une ; face à un
 * salon qui numérote, « une sauvegarde de plus », grisée au plafond. Sans
 * liste lue pour ce jeu, la page ne sait pas : elle le dit au conditionnel. */
function noteDeNouvellePartie(personal: Personnelles | null): {
  hint: string;
  disabled?: true;
} {
  if (personal === null) return { hint: emplacementDe(0).note };
  if (personal.etat !== "lues" && personal.etat !== "numerotees")
    return { hint: NOUVELLE_PARTIE.peutEtre };
  const combien = personal.sauvegardes.length;
  if (combien === 0) return { hint: NOUVELLE_PARTIE.premiere };
  if (personal.etat === "lues") return { hint: NOUVELLE_PARTIE.gardee };
  return combien >= PLAFOND
    ? { hint: MES_SAUVEGARDES.plafond(combien), disabled: true }
    : { hint: MES_SAUVEGARDES.enPlus };
}

/** No receipt or an old worker means no promise of an unlocked save. */
export async function readUnlocked(url: string | URL): Promise<readonly boolean[]> {
  const response = await fetch(url, { cache: "no-store" });
  if (!response.ok) throw new Error("Les sauvegardes disponibles ne répondent pas.");
  const value: unknown = await response.json();
  if (!Array.isArray(value) || !value.every((item) => typeof item === "boolean")) {
    throw new Error("Ce n'est pas un catalogue de sauvegardes.");
  }
  return value as boolean[];
}

/** Ce qu'on affiche pour un emplacement. */
export function slotLabel(slot: Slot): string {
  return SLOTS.find((s) => s.id === slot)?.label ?? SLOTS[0].label;
}
