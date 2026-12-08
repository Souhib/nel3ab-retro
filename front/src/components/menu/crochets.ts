/**
 * Deux crochets du menu et du rayonnage (chantier menus), sortis d'`App.tsx`
 * à la relecture du 24 novembre 2026 : la partition ne laisse à chaque
 * chantier qu'un commit de câblage dans ce fichier. Leur texte est celui
 * qui tournait, déplacé tel quel.
 */
import { useEffect, useRef, useState } from "react";
import { under } from "../../lib/base";
import { useMenuIdentity, useRelireIdentite } from "../../lib/me";
import { readMine, readUnlocked, type MesSauvegardes } from "../../lib/saves";

/** Les sauvegardes débloquées de chaque jeu, la vérification de l'identité
 * et la liste de TES sauvegardes que le salon tient (ADR D83), lues quand
 * une fiche de jeu peut s'ouvrir, et relues à chaque ouverture
 * (`relireLaBibliotheque`). */
export function useLectureDesSauvegardes(
  menu: boolean,
  idle: boolean,
  login: string | null,
  /** Cette page prépare la reprise d'une de ses sauvegardes numérotées
   * (`Room.numero_prepare`) : la ligne de la préparation la nomme d'après la
   * liste, à lire même menu fermé (une page rechargée pendant la préparation
   * n'en a aucune, D86, trou connu). */
  preparationAMoi = false,
): {
  unlockedSaves: readonly boolean[] | null;
  checkingIdentity: boolean;
  /** `null` tant que la liste n'a pas répondu pour la lecture en cours, et
   * toujours sans identité : le salon ne la donne qu'à son nom. */
  miennes: MesSauvegardes | null;
  /** La dernière liste lue pour cette identité, menu fermé compris : ce que
   * cette page sait du salon (s'il numérote) et des noms de tes sauvegardes,
   * entre deux lectures. Jamais une liste lue pour une autre identité. */
  derniere: MesSauvegardes | null;
  relireLaBibliotheque: () => void;
} {
  /* Les sauvegardes débloquées et l'identité se lisent quand une fiche de
     jeu peut s'ouvrir : le menu, ou le rayonnage d'une salle sans jeu. Lues
     menu ouvert seulement, toutes les fiches du rayonnage restaient grisées
     (B6a, 24 novembre 2026). */
  const bibliotheque = menu || idle;
  const checkingIdentity = useMenuIdentity(bibliotheque);
  const aLire = bibliotheque || preparationAMoi;
  /* Et elles se RELISENT à chaque ouverture du menu et de chaque fiche du
     rayonnage. Au repos, le rayonnage reste à l'écran : lues une fois à
     l'arrivée, elles proposaient encore une sauvegarde débloquée dont le
     contenu avait disparu, et une identité absente ne se redemandait
     jamais (save-options.mjs, 24 novembre 2026). La clé dit quelle lecture
     vaut : une réponse d'une autre clé ne compte pas, si bien qu'aucun
     rendu ne montre un ancien choix comme sûr. */
  const [relecture, setRelecture] = useState(0);
  const relireIdentite = useRelireIdentite();
  const relireLaBibliotheque = () => {
    setRelecture((n) => n + 1);
    relireIdentite();
  };
  const cleDesSauvegardes = aLire
    ? `${menu ? "menu" : idle ? "repos" : "preparation"}:${relecture}`
    : null;
  const [sauvegardesLues, setSauvegardesLues] = useState<{
    cle: string;
    debloquees: readonly boolean[];
  } | null>(null);
  useEffect(() => {
    if (cleDesSauvegardes === null) return;
    let current = true;
    const lire = (debloquees: readonly boolean[]) => {
      if (current) setSauvegardesLues({ cle: cleDesSauvegardes, debloquees });
    };
    void readUnlocked(under("/saves"))
      .then(lire)
      .catch(() => lire([]));
    return () => {
      current = false;
    };
  }, [cleDesSauvegardes]);
  const unlockedSaves =
    sauvegardesLues !== null && sauvegardesLues.cle === cleDesSauvegardes
      ? sauvegardesLues.debloquees
      : null;
  /* La liste de tes sauvegardes, sous la MÊME clé de lecture, plus
     l'identité : une liste lue avant que l'identité n'arrive (ou pour une
     autre) ne vaut pas pour celle-ci. Sans identité, rien ne se lit : le
     salon répondrait 401, et la fiche ne propose pas « ma sauvegarde ». */
  const cleDesMiennes =
    cleDesSauvegardes !== null && login !== null ? `${cleDesSauvegardes}:${login}` : null;
  const [miennesLues, setMiennesLues] = useState<{
    cle: string;
    login: string;
    miennes: MesSauvegardes;
  } | null>(null);
  useEffect(() => {
    if (cleDesMiennes === null || login === null) return;
    let current = true;
    void readMine().then((miennes) => {
      if (current) setMiennesLues({ cle: cleDesMiennes, login, miennes });
    });
    return () => {
      current = false;
    };
    // `login` est déjà dans la clé : il ne déclenche aucune lecture de plus.
  }, [cleDesMiennes, login]);
  const miennes =
    miennesLues !== null && miennesLues.cle === cleDesMiennes ? miennesLues.miennes : null;
  const derniere =
    miennesLues !== null && login !== null && miennesLues.login === login
      ? miennesLues.miennes
      : null;
  return { unlockedSaves, checkingIdentity, miennes, derniere, relireLaBibliotheque };
}

/** La colonne repliée par Ctrl se déplie quand le menu s'y ouvre, et se
 * replie à sa fermeture. */
export function useColonneDuMenu(e: {
  menu: boolean;
  bare: boolean;
  /** Le menu se pose dans la colonne (`placeDuMenu`, lieu « colonne »). */
  dansLaColonne: boolean;
  setBare: (oui: boolean) => void;
}): void {
  const { menu, bare, dansLaColonne, setBare } = e;
  /* La colonne repliée par Ctrl se déplie quand le menu s'ouvre : c'est sa
     place au bureau. Elle se replie à la fermeture, pour rendre l'image
     agrandie qu'on avait demandée (focus.mjs, agrandir-ctrl). */
  const replieeAvantMenu = useRef(false);
  useEffect(() => {
    if (menu && bare && dansLaColonne) {
      replieeAvantMenu.current = true;
      setBare(false);
    } else if (!menu && replieeAvantMenu.current) {
      replieeAvantMenu.current = false;
      setBare(true);
    }
  }, [menu, bare, dansLaColonne, setBare]);
}
