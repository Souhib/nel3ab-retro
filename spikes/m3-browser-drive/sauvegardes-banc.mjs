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
import { createHash } from "node:crypto";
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

/** Les quatre champs qu'un salon qui numérote ajoute à chaque entrée
 * (contrats des sauvegardes multiples, §3.1, 8 décembre 2026). */
const NUMEROTES = ["numero", "nom", "nom_par_defaut", "id"];

/** Les noms des champs d'une entrée, sans les quatre champs numérotés. */
const sansNumeros = (valeur) =>
  Object.fromEntries(Object.entries(champs(valeur)).filter(([nom]) => !NUMEROTES.includes(nom)));

/** La forme d'une entrée comparée à celle du vrai salon.
 *
 * Une entrée sans numéro est celle d'un salon d'avant : ses champs sont ceux
 * du vrai salon, sans les quatre champs numérotés. Une entrée numérotée porte
 * les quatre. Tant que le salon ne les écrit pas dans son fichier, ils
 * viennent du §3.1 ; dès qu'il les écrit (à l'intégration du chantier),
 * l'entrée numérotée doit avoir exactement ses champs, et un champ renommé
 * arrête le banc. */
function verifierLaForme(une) {
  const vraie = VRAIE[0];
  const attendue = JSON.stringify(sansNumeros(vraie));
  if (JSON.stringify(sansNumeros(une)) !== attendue)
    throw new Error(`sauvegardes-banc.mjs : la forme servie n'est plus celle du salon (${attendue})`);
  const portes = NUMEROTES.filter((nom) => nom in une);
  if (portes.length !== 0 && portes.length !== NUMEROTES.length)
    throw new Error(`sauvegardes-banc.mjs : une entrée numérotée sans ${NUMEROTES.join(", ")}`);
  if (portes.length > 0 && "numero" in vraie && JSON.stringify(champs(une)) !== JSON.stringify(champs(vraie)))
    throw new Error(
      `sauvegardes-banc.mjs : l'entrée numérotée n'a plus la forme du salon (${JSON.stringify(champs(vraie))})`,
    );
}

/** Une sauvegarde reliée à un jeu de la bibliothèque du banc. `ecrite` :
 * l'heure de sa dernière écriture (ISO), ou `null` pour un dossier vide.
 *
 * Sans `numero`, l'entrée d'un salon d'avant les sauvegardes multiples
 * (ADR D83). Avec, celle d'un salon qui numérote (§3.1) : `nom` est le nom
 * choisi, ou `null` ; « Sauvegarde n » est le nom par défaut que le salon
 * compose, et l'`id` 16 chiffres hexadécimaux qu'aucune page de la salle ne
 * lit. */
export function emplacement(jeu, ecrite, { numero = null, nom = null } = {}) {
  const une = {
    titre: jeu.name,
    console: consoleVue(jeu.console),
    relie: true,
    cle: jeu.key,
    cles: [jeu.key],
    ...(numero === null
      ? {}
      : {
          numero,
          nom,
          nom_par_defaut: `Sauvegarde ${numero}`,
          id: createHash("sha256").update(`${jeu.key}/${numero}`).digest("hex").slice(0, 16),
        }),
    sauvegarde: { derniere_ecriture: ecrite, octets: ecrite === null ? 0 : 8192, versions: 0, copies: 0 },
  };
  verifierLaForme(une);
  return une;
}

/** La dernière écriture des sauvegardes du banc : le 6 décembre 2026 au soir. */
export const ECRITE = "2026-12-06T20:00:00Z";
