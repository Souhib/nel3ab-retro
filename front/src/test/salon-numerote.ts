/**
 * La liste du salon sous ses deux formes, pour les essais de la page.
 *
 * `emplacements-salon.json` est la réponse que le VRAI salon écrit
 * (`control/tests/api/test_profil.py`, lue avec `numeros=1`) : le scénario
 * d'Alice du §3.11 des contrats des sauvegardes multiples. `NUMEROTEES` est ce
 * fichier tel quel ; aucun essai ne le recompose.
 *
 * `AVANT` est la réponse d'un salon d'avant les numéros (ADR D83) : les seules
 * entrées n°1, sans les quatre champs nouveaux (`numero`, `nom`,
 * `nom_par_defaut`, `id`). Ce n'est pas une forme inventée : le 8 décembre
 * 2026, à l'intégration, elle était égale, en JSON lu, au fichier que le salon
 * d'avant écrivait sur le même scénario (`git show 11c44e2:` de ce fichier).
 * La page rencontre les deux salons (§3.10) : un onglet resté ouvert, ou un
 * salon remis en arrière.
 *
 * `numerotee` compose une entrée de plus, pour les cas que le scénario du
 * salon ne montre pas (le plafond, un nom piégé, une entrée mal formée).
 */
import emplacements from "./emplacements-salon.json";

export type Entree = (typeof emplacements)[number];

/** Une entrée d'un salon d'avant les numéros. */
export type Avant = Omit<Entree, "numero" | "nom" | "nom_par_defaut" | "id">;

/** La réponse du salon d'aujourd'hui, lue avec `numeros=1`. */
export const NUMEROTEES: readonly Entree[] = emplacements;

/** La réponse d'un salon d'avant, tirée de la même réponse. */
export const AVANT: readonly Avant[] = emplacements
  .filter((entree) => entree.numero === 1)
  .map(({ numero: _n, nom: _nom, nom_par_defaut: _defaut, id: _id, ...reste }) => reste);

export const [TENNIS, GAME, MARIO_PARTY, NON_RELIEE, MELEE] = AVANT as [
  Avant,
  Avant,
  Avant,
  Avant,
  Avant,
];

/** Une entrée du salon qui numérote : le n°`numero` du jeu de `entree`,
 * nommé `nom` (ou sans nom), écrit à `derniere_ecriture`. L'`id` est fait du
 * numéro, 16 chiffres hexadécimaux : la page ne le lit pas. */
export const numerotee = (
  entree: Avant,
  numero: number,
  nom: string | null,
  derniere_ecriture: string | null = entree.sauvegarde.derniere_ecriture,
) => ({
  ...entree,
  numero,
  nom,
  nom_par_defaut: `Sauvegarde ${numero}`,
  id: numero.toString(16).padStart(16, "0"),
  sauvegarde: { ...entree.sauvegarde, derniere_ecriture },
});
