/**
 * Le menu de la salle, sans React : ses rubriques, ses lignes, comment on s'y
 * déplace et où il se pose (chantier menus, 24 novembre 2026).
 *
 * Un seul menu remplace les trois formes d'avant (XMB, chaînes Wii, accueil
 * Switch) : quatre rubriques en onglets, des lignes pleine largeur, et rien
 * sur l'image du jeu. Il n'est plus un dialogue modal qui couvre tout (ADR D30
 * amendé) : au bureau il prend la place des rangs de la colonne, tenu en main
 * celle du panneau et de la manette sous l'image, ou une bande à côté d'elle.
 *
 * Ce que le menu MONTRE dépend de qui est là et de ce que la salle joue : la
 * page construit les lignes, ce module dit seulement leur forme et leur
 * ordre, et le composant les dessine.
 */
import type { ReactNode } from "react";
import type { IconePixel } from "../retro/icones";
import type { Geometrie, Rect, ZonesSures } from "./cadre";

/** Les quatre rubriques, dans l'ordre des onglets.
 *
 * Réglages d'abord depuis le 29 novembre 2026, à la demande du propriétaire :
 * « souvent quand on appuie sur Échap c'est pour arriver dans les réglages,
 * pas pour changer de jeu ». Jeux venait en tête depuis le menu unique du
 * 24 novembre 2026. Le composant range les rubriques qu'on lui donne dans
 * cet ordre (`ordonnerRubriques`) : la page ne le répète pas. */
export const RUBRIQUES = ["reglages", "manettes", "jeux", "salle"] as const;
export type IdRubrique = (typeof RUBRIQUES)[number];

/** La rubrique où s'ouvre le menu « nu » : Échap, le rang « Menu du jeu » de
 * la colonne, l'entrée « Menu du jeu » de la feuille d'un téléphone. Un
 * geste qui veut un jeu (« Choisir un jeu » de l'écran éteint, « Choisir un
 * autre jeu » d'un chargement) ouvre Jeux. */
export const RUBRIQUE_DU_MENU: IdRubrique = "reglages";

/** Les rubriques dans l'ordre des onglets (`RUBRIQUES`), quel que soit
 * l'ordre où la page les construit. */
export function ordonnerRubriques<R extends { id: IdRubrique }>(liste: readonly R[]): R[] {
  return [...liste].sort((a, b) => RUBRIQUES.indexOf(a.id) - RUBRIQUES.indexOf(b.id));
}

/** L'icône en pixels de chaque rubrique (M14), une par sens, du jeu
 * d'icônes du socle. Elle ne se montre qu'avec l'effet « icones », et
 * l'onglet garde son mot. */
export const ICONE_DE_RUBRIQUE = {
  jeux: "cartouche",
  manettes: "manette",
  salle: "porte",
  reglages: "curseurs",
} as const satisfies Record<IdRubrique, IconePixel>;

/** Une aide se lit d'un coup d'œil : moins de 70 caractères (M8). */
export const AIDE_MAX = 70;

/** Un choix d'une liste courte : une pastille radio. `disabled` : le choix
 * se voit, ne se coche pas, et son aide dit pourquoi (« ma sauvegarde » sans
 * sauvegarde, ADR D83). Ni le clavier ni la manette ne s'y posent. */
export type Choix = { id: string; label: string; hint?: string; disabled?: boolean };

/** Une décision qui s'ouvre dans une fiche, dans le menu : lancer un jeu sur
 * une sauvegarde, fermer le jeu, fermer la salle. La fiche dit ce que le
 * geste fait avant qu'on le fasse, et « Continuer » revient sans rien faire. */
export type FicheDeLigne = {
  /** La conséquence, en gras au-dessus du bouton qui agit. */
  consequence: string;
  /** Le libellé du bouton qui agit : « Lancer », « Fermer le jeu ». */
  agir: string;
  /** Le libellé du bouton qui revient sans rien faire. */
  annuler: string;
  /** Les choix de la fiche (les sauvegardes), cochés par `coche`. */
  choix?: Choix[];
  coche?: string;
  /** Ce que la fiche dit sous ses choix : un choix qu'elle ne propose pas, et
   * pourquoi (la liste des sauvegardes qui ne répond pas, ADR D83). */
  note?: string;
  /** Ce que la fiche montre en plus : le résumé de la connexion. */
  contenu?: ReactNode;
  /** Ce qui suit le geste, sous les boutons : « Le jeu part tout de suite. » */
  suite?: string;
  /** Pourquoi cette page ne peut pas agir (B8) : la fiche se lit, ses choix
   * sont grisés et le bouton qui agit n'est pas rendu. */
  refus?: string;
  /** Les choix ne sont pas encore sûrs (les sauvegardes se lisent) : ils
   * sont grisés, et le bouton qui agit aussi. */
  occupe?: boolean;
  /** Le geste, avec le choix coché quand il y en a. */
  onAgir: (choix: string | null) => void;
};

/** Le choix coché à l'ouverture d'une fiche : le sien, sinon le premier
 * qui se coche. Jamais un choix grisé, qu'on ne pourrait pas lancer. */
export function premierChoix(fiche: FicheDeLigne): string | null {
  const choix = fiche.choix ?? [];
  const sien = choix.find((c) => c.id === fiche.coche && c.disabled !== true);
  return sien?.id ?? choix.find((c) => c.disabled !== true)?.id ?? null;
}

/** Le choix coché d'une fiche ouverte : celui qu'on a coché, tant qu'il se
 * coche encore, sinon `premierChoix`.
 *
 * Les choix changent sous une fiche ouverte : sa liste de sauvegardes se lit
 * après l'ouverture. Au plafond des sauvegardes multiples (8 décembre 2026),
 * « nouvelle partie », cochée d'office pendant la lecture, devient grisée à
 * sa réponse : rien ne restait coché, et « Lancer » ne lançait rien, sans le
 * dire (`ma-sauvegarde.test.tsx`). */
export function choixCoche(fiche: FicheDeLigne, coche: string | null): string | null {
  const choix = fiche.choix ?? [];
  return choix.some((c) => c.id === coche && c.disabled !== true) ? coche : premierChoix(fiche);
}

/** Une ligne d'une rubrique. */
export type Ligne = {
  id: string;
  label: string;
  /** L'aide, toujours visible sous le libellé. */
  hint?: string;
  /** Le groupe : un titre posé avant la première ligne qui le porte. */
  group?: string;
  /** Ce que ça vaut en ce moment, à droite : « 70 », « légère ». */
  value?: string;
  /** Une ligne qui existe mais ne se choisit pas, avec sa raison en aide. */
  disabled?: boolean;
  onEnter?: () => void;
  /** Un choix d'une liste courte, appliqué tout de suite. */
  picks?: Choix[];
  picked?: string;
  onPick?: (id: string) => void;
  /** Une valeur continue : un curseur natif nommé. */
  slide?: {
    value: number;
    min: number;
    max: number;
    step: number;
    say: (value: number) => string;
    onSet: (value: number) => void;
  };
  /** Un interrupteur (role=switch) : `onEnter` le bascule. */
  bascule?: boolean;
  /** « Réglages avancés » : il déplie ou replie les lignes suivantes. */
  deplie?: boolean;
  /** Une décision : elle s'ouvre dans une fiche au lieu d'agir. */
  fiche?: FicheDeLigne;
  /** Un composant d'un autre chantier, posé tel quel comme une ligne :
   * Signaler, quand le menu prend la place de la colonne (K25). */
  element?: ReactNode;
  /** La console de la ligne (son code, `gc`, `wii`…) : les lignes voisines
   * d'une même console forment un bloc à sa teinte, comme une rangée de
   * l'écran de choix (« Une rangée, une console », ADR D58). */
  console?: string;
  /** Une image posée devant le libellé : la jaquette d'un jeu, la petite
   * console de son en-tête. Décorative : le libellé dit tout. */
  vignette?: ReactNode;
};

/** `tete` : ce que la rubrique dit avant ses lignes (« [Nour] choisit le
 * jeu. », M10). `aide` : l'aide commune à ses lignes, écrite une fois sous
 * la tête au lieu de se répéter sous chaque ligne ; elle décrit chaque ligne
 * qui n'a pas d'aide à elle (M8 : toujours visible). */
export type Rubrique = {
  id: IdRubrique;
  label: string;
  lignes: Ligne[];
  tete?: ReactNode;
  aide?: string;
};

/** Ce qu'une ligne dessine. Une décision l'emporte sur tout le reste : une
 * ligne qui ouvre une fiche n'agit jamais d'un seul geste. */
export type Forme = "fiche" | "composant" | "choix" | "glissiere" | "bascule" | "depli" | "action";

export function formeDe(ligne: Ligne): Forme {
  if (ligne.fiche) return "fiche";
  if (ligne.element !== undefined) return "composant";
  if (ligne.deplie !== undefined) return "depli";
  if (ligne.picks) return "choix";
  if (ligne.slide) return "glissiere";
  if (ligne.bascule !== undefined) return "bascule";
  return "action";
}

/** Un bloc de lignes voisines : un même groupe et une même console. */
export type Bloc = { group: string | null; console: string | null; lignes: Ligne[] };

/** Les lignes par groupe et par console, dans leur ordre. Un groupe qui
 * revient après un autre forme un second bloc plutôt que de déplacer ses
 * lignes ; une console qui change aussi, même sans titre de groupe. */
export function enGroupes(lignes: readonly Ligne[]): Bloc[] {
  const blocs: Bloc[] = [];
  for (const ligne of lignes) {
    const group = ligne.group ?? null;
    const console = ligne.console ?? null;
    const dernier = blocs.at(-1);
    if (dernier && dernier.group === group && dernier.console === console)
      dernier.lignes.push(ligne);
    else blocs.push({ group, console, lignes: [ligne] });
  }
  return blocs;
}

/** Les aides trop longues pour se lire d'un coup d'œil (M8), celle d'une
 * rubrique comprise. */
export function aidesTropLongues(rubriques: readonly Rubrique[], max = AIDE_MAX): string[] {
  return rubriques.flatMap((r) => [
    ...((r.aide ?? "").length >= max ? [`${r.id}/aide`] : []),
    ...r.lignes.filter((l) => (l.hint ?? "").length >= max).map((l) => `${r.id}/${l.id}`),
  ]);
}

/** Une action du clavier ou de la manette dans le menu. */
export type Geste = "haut" | "bas" | "gauche" | "droite";

/** Ce qui a le focus quand la flèche arrive. */
export type Sous = "onglet" | "ligne" | "choix" | "glissiere" | "ailleurs";

/** Ce que fait une flèche : passer à la ligne voisine, à la rubrique voisine,
 * ou rien (le navigateur garde la touche). */
export type Pas = { vers: "ligne" | "rubrique"; sens: 1 | -1 } | null;

/** Les pastilles d'un choix sont posées sur leur ligne, côte à côte : ← → y
 * changent le choix, comme le navigateur le fait dans un groupe de radios, et
 * ↑ ↓ passent à la ligne voisine. Un curseur garde ← → pour sa valeur. Sans
 * cette règle, ← sur « légère » changeait de rubrique au lieu de choix, et ↓
 * dans un groupe de radios cochait le choix suivant au lieu de descendre. */
export function pas(geste: Geste, sous: Sous): Pas {
  if (sous === "ailleurs") return null;
  const lateral = geste === "gauche" || geste === "droite";
  if (lateral) {
    if (sous === "choix" || sous === "glissiere") return null;
    return { vers: "rubrique", sens: geste === "droite" ? 1 : -1 };
  }
  if (sous === "onglet") return geste === "bas" ? { vers: "ligne", sens: 1 } : null;
  return { vers: "ligne", sens: geste === "bas" ? 1 : -1 };
}

/** L'index voisin, sans faire le tour : après la dernière ligne, ↓ reste sur
 * la dernière (M4). Un tour silencieux renvoyait en tête une personne qui
 * descendait la liste, et elle croyait avoir perdu sa place. */
export function voisin(index: number, n: number, sens: 1 | -1): number {
  if (n <= 0) return 0;
  return Math.min(n - 1, Math.max(0, index + sens));
}

/** Où le menu se pose (M2) : jamais sur une image qu'on voit.
 *
 * - au bureau et en fenêtre étroite, dans la colonne, à la place de ses rangs ;
 * - tenu droit, sous l'image, à la place du panneau, de la bande et de la
 *   manette à l'écran (la place reste réservée : l'image ne bouge pas) ;
 * - couché, dans une bande à côté de l'image, la gauche d'abord, sous ou
 *   au-dessus de « La salle » et de ton étiquette quand elles y sont ;
 * - couché, quand aucune bande ne se lit (`lieu: "ecran"`), à la place de
 *   l'écran : l'image se cache le temps du menu (`cacheImage`).
 *
 * Le dernier cas vient de la relecture du 24 novembre 2026. Un téléphone
 * couché avec une image 16:9 et la manette Pro (Switch, Xbox 360) laisse deux
 * bandes de 148 px ; sans manette, deux bandes de 75 px. Le repli d'avant
 * posait le menu sur 380 px à gauche : il couvrait 42 % (844×390) à 48 %
 * (780×360) de l'image vivante, et « La salle » passait sur une de ses
 * lignes. L'image garde sa taille et ses pixels ; cachée, elle continue de
 * peindre dessous et revient à la fermeture. Le menu pose pour cela sa
 * propre marque (`IMAGE_SOUS_MENU`, `components/menu/Menu.tsx`), et non
 * celle des transitions du socle, que la neige d'une coupure retire. */
export type PlaceDuMenu =
  | { lieu: "colonne" }
  | { lieu: "sous" | "cote" | "ecran"; rect: Rect; cacheImage: boolean };

/** La bande la plus étroite où le menu se lit encore. */
export const BANDE_MIN = 150;

/** La hauteur la plus petite où le menu montre sa sortie, ses onglets et le
 * haut de sa première ligne sans défiler. */
export const HAUTEUR_MIN = 200;

/** L'écart gardé autour de « La salle » et de ton étiquette. */
const ECART = 4;

const aire = (r: Rect): number => Math.max(0, r.w) * Math.max(0, r.h);
const lisible = (r: Rect): boolean => r.w >= BANDE_MIN && r.h >= HAUTEUR_MIN;

/** Le plus haut morceau libre d'une bande verticale : la bande entière, moins
 * la hauteur de chaque obstacle qui la croise. */
function libre(x: number, w: number, haut: number, bas: number, autour: Rect[]): Rect {
  let morceaux: [number, number][] = [[haut, bas]];
  for (const o of autour) {
    if (o.x >= x + w || o.x + o.w <= x) continue;
    const de = o.y - ECART;
    const a = o.y + o.h + ECART;
    morceaux = morceaux.flatMap(([d, f]): [number, number][] =>
      a <= d || de >= f
        ? [[d, f]]
        : (
            [
              [d, Math.min(f, de)],
              [Math.max(d, a), f],
            ] as [number, number][]
          ).filter(([dd, ff]) => ff > dd),
    );
  }
  const [d, f] = morceaux.reduce((m, c) => (c[1] - c[0] > m[1] - m[0] ? c : m), [haut, haut]);
  return { x, y: d, w: Math.max(0, w), h: f - d };
}

export function placeDuMenu(
  geo: Geometrie,
  fenetre: { width: number; height: number },
  zones: ZonesSures,
): PlaceDuMenu {
  if (geo.mode === "bureau" || geo.mode === "etroit") return { lieu: "colonne" };
  const bas = fenetre.height - zones.bas;
  if (geo.mode === "portrait") {
    const haut = geo.ecran
      ? geo.ecran.y + geo.ecran.h
      : geo.barre
        ? geo.barre.y + geo.barre.h
        : zones.haut;
    return {
      lieu: "sous",
      rect: {
        x: zones.gauche,
        y: haut,
        w: fenetre.width - zones.gauche - zones.droite,
        h: bas - haut,
      },
      cacheImage: false,
    };
  }
  const haut = zones.haut;
  const gaucheZone = zones.gauche;
  const droiteZone = fenetre.width - zones.droite;
  const ecran = geo.ecran;
  if (ecran === null) {
    // Sans écran posé : rien à cacher, la moitié gauche.
    const w = Math.min(380, Math.round((droiteZone - gaucheZone) / 2));
    return {
      lieu: "cote",
      rect: libre(gaucheZone, w, haut, bas, obstacles(geo)),
      cacheImage: false,
    };
  }
  const autour = obstacles(geo);
  const xDroite = Math.ceil(ecran.x + ecran.w);
  const bandes = [
    libre(gaucheZone, Math.floor(ecran.x) - gaucheZone, haut, bas, autour),
    libre(xDroite, droiteZone - xDroite, haut, bas, autour),
  ].filter((b) => b.w > 0 && b.h > 0);
  const plusGrande = (liste: Rect[]) =>
    liste.reduce<Rect | null>((m, r) => (m === null || aire(r) > aire(m) ? r : m), null);
  // La bande gauche d'abord, celle de « La salle », comme avant ; la droite
  // quand la gauche ne se lit pas.
  const bande = bandes.find(lisible);
  if (bande) return { lieu: "cote", rect: bande, cacheImage: false };
  // Aucune bande ne se lit : l'écran, s'il se lit mieux qu'elles. Son
  // rectangle, gardé dans la zone sûre, est celui de l'image cachée.
  // « La salle » peut mordre sur l'écran : sans manette, avec les zones
  // sûres d'un iPhone (844×390), il le déborde de 7 px.
  const x = Math.max(ecran.x, gaucheZone);
  const surEcran = libre(
    x,
    Math.min(ecran.x + ecran.w, droiteZone) - x,
    Math.max(ecran.y, haut),
    Math.min(ecran.y + ecran.h, bas),
    autour,
  );
  const etroite = plusGrande(bandes);
  if (lisible(surEcran) || etroite === null || aire(surEcran) > aire(etroite))
    return { lieu: "ecran", rect: surEcran, cacheImage: true };
  return { lieu: "cote", rect: etroite, cacheImage: false };
}

/** Ce qu'une bande ne couvre jamais : « La salle » et ton étiquette.
 *
 * L'étiquette a un rectangle dans la géométrie posée à côté de l'image
 * (`LieuEtiquette` « cote », sous « La salle ») et en tête de la bande
 * (« bande », depuis la décision du chef de chantier du 24 novembre 2026 :
 * le cadre expose son rectangle, le menu l'évite, `salle-telephone` le
 * mesure). Dans la fente, elle est dans la manette, que le menu remplace. */
function obstacles(geo: Geometrie): Rect[] {
  const etiquette = geo.etiquette && geo.etiquette.lieu !== "fente" ? geo.etiquette.rect : null;
  return [geo.boutonSalle, etiquette].filter((r): r is Rect => r !== null);
}
