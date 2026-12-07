/**
 * Les deux sauvegardes d'un jeu, du côté de la page.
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
import { MA_SAUVEGARDE, NOUVELLE_PARTIE } from "./mots";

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

/** Une sauvegarde personnelle telle que le salon la décrit, réduite à ce que
 * la fiche en montre. Une liste par jeu, même si une personne n'en a qu'une
 * aujourd'hui : plusieurs sauvegardes nommées sont un autre chantier
 * (`~/nel3ab-labo/sauvegardes-multiples`), et ce chemin s'étendra à elles sans
 * qu'un booléen soit câblé partout. */
export type Personnelle = { derniereEcriture: string | null };

/** Une sauvegarde de la liste, rangée sous une clé de jeu, avec le dossier
 * où le worker la range (`familleDeSauvegarde` de sa console). */
export type Rangee = Personnelle & { famille: string };

/** La liste du salon, lue pour une identité (`GET /api/me/sauvegardes`),
 * rangée par clé de jeu. `muettes` : elle n'a pas répondu, pas une liste, ou
 * le salon dit qu'elle serait incomplète. */
export type MesSauvegardes =
  | { etat: "lues"; parCle: ReadonlyMap<string, readonly Rangee[]> }
  | { etat: "muettes" };

/** Ce que la fiche d'un jeu sait de « ma sauvegarde », pour une identité
 * connue : la liste se lit encore (la fiche attend, grisée), elle est lue
 * (vide ou non), elle ne répond pas, ou le jeu n'a pas de clé qui le relie. */
export type Personnelles =
  | { etat: "lecture" }
  | { etat: "lues"; sauvegardes: readonly Personnelle[] }
  | { etat: "muettes" }
  | { etat: "sansCle" };

/** Le temps laissé au salon pour répondre. Sans borne, une liste qui ne
 * répond jamais laissait la fiche grisée pour toujours : ne pas répondre à
 * temps, c'est ne pas répondre. La lecture parcourt les sauvegardes sur le
 * disque (`sauvegardes.mesurer`) ; cinq secondes laissent de la marge. */
export const LISTE_DELAI_MS = 5_000;

/** Une entrée de la liste du salon, vérifiée champ par champ. Une forme
 * inattendue rejette la liste entière, plutôt que d'en garder la moitié et de
 * dire « pas de sauvegarde » d'un jeu qui en a une. */
function emplacementLu(
  brut: unknown,
): (Pick<Emplacement, "cle" | "cles"> & { console: string } & Personnelle) | null {
  if (typeof brut !== "object" || brut === null) return null;
  const { cle, cles, console, sauvegarde } = brut as Record<string, unknown>;
  if (cle !== undefined && cle !== null && typeof cle !== "string") return null;
  if (cles !== undefined && !(Array.isArray(cles) && cles.every((c) => typeof c === "string")))
    return null;
  if (typeof console !== "object" || console === null) return null;
  const code = (console as Record<string, unknown>).code;
  if (typeof code !== "string") return null;
  if (typeof sauvegarde !== "object" || sauvegarde === null) return null;
  const quand = (sauvegarde as Record<string, unknown>).derniere_ecriture;
  if (quand !== null && typeof quand !== "string") return null;
  return { cle, cles: cles as string[] | undefined, console: code, derniereEcriture: quand };
}

/** La liste que lit la fiche : stricte. Le salon refuse (503) une liste
 * qu'il sait incomplète, une console de la bibliothèque dont il ne lit pas
 * la racine ou aucune bibliothèque lisible, au lieu de la taire : la fiche
 * lirait sinon « aucune sauvegarde » d'un jeu qui en a une, et pousserait
 * vers « nouvelle partie » (relecture du 7 décembre 2026, ADR D83). Un salon
 * d'avant ignore le paramètre et répond comme avant. */
export const MA_LISTE = "/api/me/sauvegardes?strict=1";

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
 * L'ordre du salon est gardé : la plus récemment écrite d'abord. */
export async function readMine(url: string | URL = MA_LISTE): Promise<MesSauvegardes> {
  const arret = new AbortController();
  const borne = setTimeout(() => arret.abort(), LISTE_DELAI_MS);
  try {
    const response = await fetch(url, { cache: "no-store", signal: arret.signal });
    if (!response.ok) return { etat: "muettes" };
    const value: unknown = await response.json();
    if (!Array.isArray(value)) return { etat: "muettes" };
    const parCle = new Map<string, Rangee[]>();
    for (const brut of value) {
      const lu = emplacementLu(brut);
      if (lu === null) return { etat: "muettes" };
      const cles = lu.cles !== undefined ? lu.cles : lu.cle ? [lu.cle] : [];
      const famille = familleDeSauvegarde(lu.console);
      for (const cle of new Set(cles)) {
        const deja = parCle.get(cle) ?? [];
        deja.push({ derniereEcriture: lu.derniereEcriture, famille });
        parCle.set(cle, deja);
      }
    }
    return { etat: "lues", parCle };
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
  return {
    etat: "lues",
    sauvegardes: (mes.parCle.get(cle) ?? [])
      .filter((une) => une.famille === famille)
      .map(({ derniereEcriture }) => ({ derniereEcriture })),
  };
}

/** La note de « ma sauvegarde » : quand elle a été écrite, dit comme on le
 * dit. Une date à venir (l'horloge de l'appareil en retard) se dit par son
 * jour plutôt que d'être tue ; une date illisible ne se devine pas. */
export function noteDeSauvegarde(p: Personnelle, maintenant: Date): string {
  if (p.derniereEcriture === null) return MA_SAUVEGARDE.vide;
  const date = new Date(p.derniereEcriture);
  if (Number.isNaN(date.getTime())) return MA_SAUVEGARDE.sansDate;
  // `moment` ne dit rien d'une date à venir : lue depuis plus tard, elle
  // devient « le 7 décembre ».
  const quand =
    moment(p.derniereEcriture, maintenant) ??
    moment(p.derniereEcriture, new Date(date.getTime() + 8 * 86_400_000));
  return quand === null ? MA_SAUVEGARDE.sansDate : MA_SAUVEGARDE.ecrite(quand);
}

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
 */
export function launchPicks(
  personal: Personnelles | null = null,
  unlocked = false,
  maintenant: Date = new Date(),
): (Choix & { hint: string })[] {
  return SLOTS.flatMap((choice): (Choix & { hint: string })[] => {
    if (choice.id === 1 && !unlocked) return [];
    const base = { id: String(choice.id), label: choice.label };
    if (choice.id === 0) return [{ ...base, hint: noteDeNouvellePartie(personal) }];
    if (choice.id !== PERSONAL) return [{ ...base, hint: choice.note }];
    // « ma sauvegarde » (ADR D83) : sans identité, rien ; liste muette ou jeu
    // sans clé, rien (la fiche le dit sous ses choix) ; en lecture, la ligne
    // qui ne promet rien ; lue sans sauvegarde de ce jeu, la ligne grisée qui
    // dit pourquoi ; avec, la ligne et sa date.
    if (personal === null || personal.etat === "muettes" || personal.etat === "sansCle") return [];
    if (personal.etat === "lecture") return [{ ...base, hint: MA_SAUVEGARDE.lecture }];
    const [sienne] = personal.sauvegardes;
    return sienne === undefined
      ? [{ ...base, hint: MA_SAUVEGARDE.aucune, disabled: true }]
      : [{ ...base, hint: noteDeSauvegarde(sienne, maintenant) }];
  });
}

/** La note de « nouvelle partie » : sans identité, celle de la partie neuve
 * commune ; avec, à ton nom, et « la précédente » seulement quand la liste
 * en dit une. Sans liste lue pour ce jeu, la page ne sait pas : elle le dit
 * au conditionnel. */
function noteDeNouvellePartie(personal: Personnelles | null): string {
  if (personal === null) return SLOTS[0].note;
  if (personal.etat !== "lues") return NOUVELLE_PARTIE.peutEtre;
  return personal.sauvegardes.length > 0 ? NOUVELLE_PARTIE.gardee : NOUVELLE_PARTIE.premiere;
}

/** L'emplacement qu'un identifiant de `launchPicks` désigne, ou rien. */
export function slotFromPick(id: string, unlocked = false): Slot | null {
  return (
    SLOTS.find((choice) => String(choice.id) === id && (unlocked || choice.id !== 1))?.id ?? null
  );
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
