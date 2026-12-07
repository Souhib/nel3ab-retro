// La liste des sauvegardes d'une personne, telle que le salon la rend
// (`GET /api/me/sauvegardes`), pour les bancs qui servent un faux salon.
//
// Depuis le 7 décembre 2026 (ADR D83), la fiche d'un jeu lit cette liste pour
// savoir si « ma sauvegarde » existe pour lui. Un banc qui ne la sert pas
// répond 404 : la fiche dit alors que tes sauvegardes ne se lisent pas, et
// ne propose pas la ligne. Ce n'est pas ce qu'un joueur voit, donc chaque
// banc qui donne une identité sert cette liste.
//
// La forme n'est pas recopiée à la main : chaque entrée est comparée, champ
// par champ, à la réponse que le VRAI salon écrit dans ses essais
// (`front/src/test/emplacements-salon.json`, réécrit par
// `control/tests/api/test_profil.py`). Un champ ajouté ou renommé au salon
// arrête le banc au démarrage, au lieu de lui laisser servir une forme
// d'avant.
import { readFileSync } from "node:fs";

const lire = (relatif) => JSON.parse(readFileSync(new URL(relatif, import.meta.url), "utf-8"));
const MANIFESTE = lire("../../consoles/consoles.json");
const VRAIE = lire("../../front/src/test/emplacements-salon.json");

/** Les noms des champs, imbriqués, sans les valeurs. */
const champs = (valeur) =>
  valeur !== null && typeof valeur === "object" && !Array.isArray(valeur)
    ? Object.fromEntries(
        Object.keys(valeur)
          .sort()
          .map((nom) => [nom, champs(valeur[nom])]),
      )
    : null;

/** La console comme le salon la décrit (`console_vue`), lue au manifeste. */
function consoleVue(code) {
  const rang = MANIFESTE.consoles.findIndex((une) => une.code === code);
  if (rang < 0) return { code: "?", label: "console inconnue", media: null, experimental: false, rang: 99 };
  const une = MANIFESTE.consoles[rang];
  return {
    code,
    label: une.label,
    media: ["disc", "cartridge", "card"].includes(une.media) ? une.media : null,
    experimental: une.experimental,
    rang,
  };
}

/** Une sauvegarde reliée à un jeu de la bibliothèque du banc. `ecrite` :
 * l'heure de sa dernière écriture (ISO), ou `null` pour un dossier vide. */
export function emplacement(jeu, ecrite) {
  const une = {
    titre: jeu.name,
    console: consoleVue(jeu.console),
    relie: true,
    cle: jeu.key,
    cles: [jeu.key],
    sauvegarde: { derniere_ecriture: ecrite, octets: ecrite === null ? 0 : 8192, versions: 0, copies: 0 },
  };
  const attendue = JSON.stringify(champs(VRAIE[0]));
  if (JSON.stringify(champs(une)) !== attendue)
    throw new Error(`sauvegardes-banc.mjs : la forme servie n'est plus celle du salon (${attendue})`);
  return une;
}

/** La dernière écriture des sauvegardes du banc : le 6 décembre 2026 au soir. */
export const ECRITE = "2026-12-06T20:00:00Z";
