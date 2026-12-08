/**
 * La liste d'un salon qui numérote les sauvegardes (contrats des sauvegardes
 * multiples, §3.1), pour les essais de la page, en attendant celle que le
 * salon écrira lui-même.
 *
 * Chaque entrée part d'une entrée de la VRAIE réponse du salon d'aujourd'hui
 * (`emplacements-salon.json`, écrit par `control/tests/api/test_profil.py`)
 * et y ajoute les quatre champs nouveaux : `numero`, `nom`, `nom_par_defaut`
 * et `id`. Les autres champs gardent donc la forme du salon. À l'intégration,
 * le salon réécrit ce fichier avec le scénario du §3.11 : les essais qui
 * lisent ces réponses passeront sur le sien, et celui-ci partira.
 */
import emplacements from "./emplacements-salon.json";

export type Entree = (typeof emplacements)[number];

/** Une entrée du salon qui numérote : le n°`numero` du jeu de `entree`,
 * nommé `nom` (ou sans nom), écrit à `derniere_ecriture`. L'`id` est fait du
 * numéro, 16 chiffres hexadécimaux : la page ne le lit pas. */
export const numerotee = (
  entree: Entree,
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

export const [TENNIS, GAME, MARIO_PARTY, NON_RELIEE, MELEE] = emplacements as [
  Entree,
  Entree,
  Entree,
  Entree,
  Entree,
];

/** Le scénario d'Alice du §3.11 : Tennis n°3 « Run 100 % », écrit le
 * 7 décembre, puis son n°1 ; Melee n°2 sans nom, écrit le 3 décembre, et son
 * n°1 encore vide, rangé en dernier. L'ordre est celui du salon (la dernière
 * écriture d'abord, une vide en dernier, puis le plus grand numéro). */
export const NUMEROTEES = [
  numerotee(TENNIS, 3, "Run 100 %", "2026-12-07T20:00:00Z"),
  numerotee(TENNIS, 1, null),
  numerotee(GAME, 1, null),
  numerotee(MARIO_PARTY, 1, null),
  numerotee(MELEE, 2, null, "2026-12-03T20:00:00Z"),
  numerotee(NON_RELIEE, 1, null),
  numerotee(MELEE, 1, null),
];
