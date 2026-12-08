/**
 * La rubrique Jeux du menu et la fiche d'un jeu (chantier menus).
 *
 * Elles vivaient dans `App.tsx` jusqu'à la relecture du 24 novembre 2026 :
 * la partition ne donne à chaque chantier qu'un commit de câblage dans ce
 * fichier, et sa logique dans des fichiers à lui. Le texte est celui qui
 * tournait, déplacé tel quel ; ce qu'il lisait de la salle arrive par
 * `EntreeJeux`.
 *
 * La fiche sert au menu (lignes `game*`) et au rayonnage de l'écran éteint
 * (B4 à B8) : la sauvegarde, ce que « Lancer » arrête ou ce qui le suit, et,
 * pour qui ne choisit pas, la phrase de qui choisit à la place du bouton.
 *
 * # Une console par en-tête (29 novembre 2026)
 *
 * La rubrique montrait tous les jeux d'un coup, deux lignes chacun, sous le
 * nom de leur console : « trop big », a dit le propriétaire, qui voulait
 * « chaque section par console avec des couleurs », comme les rangées de
 * l'écran de choix (D58), et la jaquette du jeu. Quand la bibliothèque a
 * plusieurs consoles, chacune est un en-tête à sa teinte, avec sa petite
 * console et le nombre de ses jeux ; une seule s'ouvre à la fois, celle du
 * jeu qui tourne d'abord (puis celle du dernier jeu lancé, puis la
 * première). Chaque jeu tient sur une ligne, sa jaquette devant son nom.
 * L'aide commune à tous les jeux s'écrit une fois sous la tête de la
 * rubrique (`aideDesJeux`) ; une ligne ne garde que l'aide qui lui est
 * propre (le jeu qui tourne, un disque de console inconnue). Une seule
 * console : ses jeux, sans en-tête, comme avant.
 */
import { useState } from "react";
import type { DernierJeu, Game } from "../../client";
import { pour, type Appareil } from "../../lib/appareil";
import { consequence, suiteDuLancement } from "../../lib/bibliotheque";
import { launchable, preparable } from "../../lib/consoles";
import { estDessinee } from "../../lib/dessin-consoles";
import type { FicheDeLigne, Ligne } from "../../lib/menu";
import { BIBLIO, FICHE, MA_SAUVEGARDE, MENU } from "../../lib/mots";
import {
  demandeLue,
  launchPicks,
  personnellesDuJeu,
  type Demande,
  type MesSauvegardes,
  type Personnelles,
} from "../../lib/saves";
import { Art } from "../Art";
import { IconeConsole } from "../ConsoleLancement";
import { GameCard } from "../GameCard";

/** La largeur d'une jaquette dans le menu : la bannière GameCube à sa taille
 * (96 sur 32), sans agrandissement qui la flouterait. Un menu étroit la
 * montre à moitié (`menu.css`). */
export const JAQUETTE_MENU = 96;

/** Ce que la rubrique et la fiche lisent de la salle. */
export type EntreeJeux = {
  /** Le jeu qui tourne, ou `null`. */
  enCours: Game | null;
  /** La place de cette page, `null` pour qui regarde. */
  port: number | null;
  /** Les places tenues dans la salle. */
  tenues: number;
  /** Une identité connue : la sauvegarde personnelle se propose. */
  login: string | null;
  /** Les sauvegardes débloquées de chaque jeu, `null` tant que /saves n'a
   * pas répondu pour la lecture en cours. */
  unlockedSaves: readonly boolean[] | null;
  checkingIdentity: boolean;
  /** La liste de tes sauvegardes que le salon tient, `null` tant qu'elle n'a
   * pas répondu pour la lecture en cours (ADR D83). Sans identité, ignorée. */
  miennes: MesSauvegardes | null;
  /** L'heure de l'appareil, pour dire quand une sauvegarde a été écrite. */
  maintenant?: () => Date;
  /** Cette page choisit le jeu. */
  mine: boolean;
  /** Le nom de qui choisit, s'il y en a un. */
  chef: string | null;
  /** Pourquoi cette page ne choisit pas, en une phrase. */
  whyNotChoose: string | null;
  /** Lance un jeu : `null` pour un disque sans choix de sauvegarde, sinon la
   * demande du choix coché (`demandeLue`). */
  lancerJeu: (game: Game, demande: Demande | null) => void;
};

/** Ce que la fiche d'un jeu sait de « ma sauvegarde » : rien sans identité,
 * la lecture en cours, ou ce que la liste du salon dit de CE jeu, relié par
 * sa clé et sa console (ADR D83). */
export function personnellesDe(game: Game, e: EntreeJeux): Personnelles | null {
  if (e.login === null) return null;
  if (e.miennes === null) return { etat: "lecture" };
  return personnellesDuJeu(e.miennes, game.key, game.console);
}

/** Ce que la fiche dit sous ses choix quand « ma sauvegarde » n'y est pas :
 * la liste ne répond pas, ou ce jeu n'a pas de clé qui l'y relie. */
function noteDeLaFiche(perso: Personnelles | null): string | undefined {
  if (perso?.etat === "muettes") return MA_SAUVEGARDE.muettes;
  if (perso?.etat === "sansCle") return MA_SAUVEGARDE.sansCle;
  return undefined;
}

/** Les choix d'une fiche ne sont pas encore sûrs : /saves, l'identité ou
 * la liste de tes sauvegardes se lisent (B6a). Rien ne part. */
function enLecture(e: EntreeJeux): boolean {
  return e.unlockedSaves === null || e.checkingIdentity || (e.login !== null && e.miennes === null);
}

/** La fiche d'un jeu, la même dans le menu et sur l'écran éteint. */
export function ficheDuJeu(game: Game, e: EntreeJeux): FicheDeLigne {
  const { port, tenues, unlockedSaves, mine, whyNotChoose, lancerJeu } = e;
  const room = { game: e.enCours };
  const boss = e.chef === null ? null : { name: e.chef };
  // Le choix de sauvegarde n'existe que pour un disque dont on sait la
  // console (ADR D22) : proposer un choix qui ne décide peut-être rien est
  // pire que ne pas le proposer.
  const saves = preparable(game.console);
  const perso = personnellesDe(game, e);
  const unlocked = unlockedSaves?.[game.index] === true;
  const choix = saves
    ? launchPicks(perso, unlocked, e.maintenant ? e.maintenant() : new Date())
    : undefined;
  const occupe = saves && enLecture(e);
  const enCours = room?.game ?? null;
  const assis = port !== null;
  const arrete = consequence({ enCours, choisi: game, tenues, assis });
  const suite = suiteDuLancement({
    console: game.console,
    allowed: game.guide?.allowed,
    tenues,
    assis,
  });
  return {
    consequence: arrete ?? suite,
    suite: arrete === null ? undefined : suite,
    agir: enCours?.index === game.index ? BIBLIO.relancer : FICHE.lancer,
    annuler: FICHE.revenir,
    choix,
    // La liste ne répond pas, ou ne peut rien dire de ce jeu : « ma
    // sauvegarde » n'est pas proposée, et la fiche dit pourquoi, plutôt que
    // de la retirer en silence.
    note: saves ? noteDeLaFiche(perso) : undefined,
    contenu: <GameCard game={game} />,
    refus: !mine
      ? port !== null
        ? BIBLIO.choisit(boss?.name ?? "Quelqu'un")
        : (whyNotChoose ?? undefined)
      : launchable(game.console)
        ? undefined
        : BIBLIO.pasJouable,
    // Tant que /saves, l'identité ou la liste de tes sauvegardes se lisent,
    // les choix ne sont pas sûrs : rien ne part (B6a).
    occupe,
    // Un identifiant qu'on ne reconnaît pas ne lance RIEN, plutôt que de
    // retomber sur « partie neuve » : c'est ce repli silencieux qui a fait
    // démarrer tous les jeux Wii sur la mauvaise sauvegarde. Un choix grisé
    // non plus : « ma sauvegarde » sans sauvegarde (ADR D83), « nouvelle
    // partie » au plafond (sauvegardes multiples). Ni un choix que la fiche
    // ne montre pas : une demande ne part que si la fiche l'offre.
    onAgir: (id) => {
      if (!saves) return lancerJeu(game, null);
      if (occupe || id === null) return;
      const offert = choix?.find((c) => c.id === id);
      if (offert === undefined || offert.disabled === true) return;
      const demande = demandeLue(id);
      if (demande !== null) lancerJeu(game, demande);
    },
  };
}

/** Une rangée de la rubrique : les jeux d'une console, et son code. */
export type Etagere = { code: string; label: string; games: Game[] };

/** La rubrique Jeux, et ce qu'elle lit de plus que la fiche. */
export type EntreeRubriqueJeux = EntreeJeux & {
  shelves: readonly Etagere[];
  appareil: Appareil;
  /** Le jeu armé d'une première pression (un jeu sans sauvegarde). */
  armed: number | null;
  setArmed: (index: number | null) => void;
  /** La console dont les jeux se montrent quand il y en a plusieurs, ou
   * `null` quand toutes sont repliées (`useConsoleOuverte`). */
  ouverte: string | null;
  /** Ouvre cette console, ou la replie si elle l'est déjà. */
  basculer: (code: string) => void;
};

/** L'identifiant de l'en-tête d'une console. « ? » (à classer) n'est pas un
 * caractère d'identifiant lisible. */
export const idDeConsole = (code: string): string => `console-${code === "?" ? "inconnue" : code}`;

/** La console ouverte d'abord : celle du jeu qui tourne, puis celle du
 * dernier jeu lancé, puis la première. Seulement une console qui a des jeux
 * ici. */
export function consoleParDefaut(
  shelves: readonly Etagere[],
  enCours: Game | null,
  dernier: DernierJeu | null,
): string | null {
  const ici = (code: string | undefined) =>
    code !== undefined && shelves.some((s) => s.code === code) ? code : null;
  const duDernier =
    dernier === null
      ? undefined
      : shelves.find((s) => s.games.some((g) => g.key === dernier.cle))?.code;
  return (
    ici(enCours ? (enCours.console ?? "?") : undefined) ??
    ici(duDernier) ??
    shelves[0]?.code ??
    null
  );
}

/** La console ouverte de la rubrique, et le geste qui en ouvre une autre.
 * Tant que personne n'a rien ouvert ni replié, elle suit `consoleParDefaut` ;
 * le choix fait ensuite reste celui de la page, tant que sa console a des
 * jeux. */
export function useConsoleOuverte(
  shelves: readonly Etagere[],
  enCours: Game | null,
  dernier: DernierJeu | null,
): [string | null, (code: string) => void] {
  const [choisie, setChoisie] = useState<string | null | undefined>(undefined);
  const encore = choisie === null || shelves.some((s) => s.code === choisie);
  const ouverte =
    choisie === undefined || !encore ? consoleParDefaut(shelves, enCours, dernier) : choisie;
  return [ouverte, (code) => setChoisie(ouverte === code ? null : code)];
}

/** L'aide commune aux jeux de la rubrique, écrite une fois sous sa tête :
 * pour qui ne choisit pas, pourquoi ; sinon le geste d'un jeu qui a des
 * sauvegardes. Rien quand aucun jeu n'en a : chaque ligne dit le sien. */
export function aideDesJeux(e: {
  shelves: readonly Etagere[];
  appareil: Appareil;
  mine: boolean;
  whyNotChoose: string | null;
}): string | undefined {
  if (!e.mine) return e.whyNotChoose ?? undefined;
  const avecSauvegardes = e.shelves.some((s) => s.games.some((g) => preparable(g.console)));
  return avecSauvegardes ? pour(e.appareil, MENU.jeux.sauvegardeEtLancer) : undefined;
}

/** Les lignes de la rubrique Jeux : un en-tête par console quand il y en a
 * plusieurs, et les jeux de la console ouverte, un par ligne. */
export function lignesJeux(e: EntreeRubriqueJeux): Ligne[] {
  const plusieursConsoles = e.shelves.length > 1;
  return e.shelves.flatMap((shelf) => {
    const jeux = shelf.games.map((game) => ligneDuJeu(game, shelf.code, e));
    if (!plusieursConsoles) return jeux;
    const ouverte = e.ouverte === shelf.code;
    const entete: Ligne = {
      id: idDeConsole(shelf.code),
      label: shelf.label,
      console: shelf.code,
      value: MENU.jeux.compte(shelf.games.length),
      deplie: ouverte,
      vignette: estDessinee(shelf.code) ? <IconeConsole console={shelf.code} /> : undefined,
      onEnter: () => e.basculer(shelf.code),
    };
    return ouverte ? [entete, ...jeux] : [entete];
  });
}

/** La ligne d'un jeu : sa jaquette, son nom, ce qu'il vaut en ce moment, et
 * l'aide qui lui est propre. */
function ligneDuJeu(game: Game, code: string, e: EntreeRubriqueJeux): Ligne {
  const { appareil, armed, setArmed, mine, lancerJeu } = e;
  // Le choix de sauvegarde n'existe que pour un disque dont on sait la
  // console (ADR D22) : proposer un choix qui ne décide peut-être rien est
  // pire que ne pas le proposer.
  const saves = preparable(game.console);
  const running = game.index === e.enCours?.index;
  const jouable = launchable(game.console);
  return {
    id: `game${game.index}`,
    label: game.name,
    console: code,
    vignette: (
      <Art
        index={game.index}
        has={game.art === true}
        width={JAQUETTE_MENU}
        console={game.console}
      />
    ),
    value: running ? MENU.jeux.enCours : armed === game.index ? MENU.jeux.confirmer : undefined,
    // L'aide commune (`aideDesJeux`) dit le geste d'un jeu à sauvegardes et
    // pourquoi rien ne se choisit : la ligne ne garde que la sienne.
    hint: running
      ? saves
        ? pour(appareil, MENU.jeux.relancer)
        : MENU.jeux.tourne
      : !mine
        ? undefined
        : !jouable
          ? BIBLIO.pasJouable
          : saves
            ? undefined
            : armed === game.index
              ? MENU.jeux.armer
              : `${pour(appareil, MENU.jeux.deuxFois)} : ${MENU.jeux.inconnue}.`,
    // Le jeu QUI TOURNE reste choisissable : le relancer change de
    // sauvegarde ou de manette. Grisé pour qui ne décide pas du jeu, et pour
    // une console décrite mais pas encore jouable.
    disabled: !mine || !jouable || (saves && enLecture(e)),
    // Sans sauvegarde à choisir, l'armement à deux pressions : ce qu'on
    // confirme reste la fin de la partie de tout le monde.
    onEnter: saves
      ? undefined
      : () => {
          if (armed !== game.index) return setArmed(game.index);
          setArmed(null);
          lancerJeu(game, null);
        },
    // La décision s'ouvre dans la fiche du jeu, la même qu'au repos.
    fiche: saves ? ficheDuJeu(game, e) : undefined,
  };
}
