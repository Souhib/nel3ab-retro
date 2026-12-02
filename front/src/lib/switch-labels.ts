import type { SwitchTarget } from "../media/switch";
export const labels: Record<SwitchTarget, string> = {
  A: "A",
  B: "B",
  X: "X",
  Y: "Y",
  L: "L · épaule gauche",
  R: "R · épaule droite",
  ZL: "ZL · gâchette gauche",
  ZR: "ZR · gâchette droite",
  PLUS: "+ · pause",
  MINUS: "−",
  LS: "Clic du stick gauche",
  RS: "Clic du stick droit",
  UP: "Croix · haut",
  DOWN: "Croix · bas",
  LEFT: "Croix · gauche",
  RIGHT: "Croix · droite",
  "lx+": "Stick gauche · droite",
  "lx-": "Stick gauche · gauche",
  "ly+": "Stick gauche · haut",
  "ly-": "Stick gauche · bas",
  "rx+": "Stick droit · droite",
  "rx-": "Stick droit · gauche",
  "ry+": "Stick droit · haut",
  "ry-": "Stick droit · bas",
};
/** Les seize boutons d'une manette standard, par leur place, sa croix
 * directionnelle nommée `croix`. Le panneau les écrit sous « Ta manette »
 * (`manettes/reglage/Pro`) avec le mot de la croix de la SALLE : dans une
 * salle PlayStation, « Croix haut » se lisait comme ✕, la Croix du jeu,
 * nommée dans la même table (relecture du 2 décembre 2026). */
export function physicalDe(croix: string): string[] {
  return [
    "Bas · A Xbox / ✕ PlayStation",
    "Droite · B Xbox / ○ PlayStation",
    "Gauche · X Xbox / □ PlayStation",
    "Haut · Y Xbox / △ PlayStation",
    "L1 / LB",
    "R1 / RB",
    "L2 / LT",
    "R2 / RT",
    "Select / Share",
    "Start / Options",
    "Clic gauche",
    "Clic droit",
    `${croix} haut`,
    `${croix} bas`,
    `${croix} gauche`,
    `${croix} droite`,
  ];
}
export const keyName = (code: string | undefined) =>
  code
    ? ({
        ArrowLeft: "←",
        ArrowRight: "→",
        ArrowUp: "↑",
        ArrowDown: "↓",
        Enter: "Entrée",
        Backspace: "Retour arrière",
      }[code] ?? code.replace(/^Key|^Digit/, ""))
    : "Non assigné";

/** Les mêmes commandes, nommées comme sur la manette d'une salle Xbox 360. */
export const xboxLabels: Record<SwitchTarget, string> = {
  ...labels,
  L: "LB · bouton d'épaule gauche",
  R: "RB · bouton d'épaule droit",
  ZL: "LT · gâchette gauche",
  ZR: "RT · gâchette droite",
  PLUS: "Start",
  MINUS: "Back",
};

/** La croix directionnelle d'une manette, dite en entier et en court.
 *
 * `nom` se dit et s'écrit là où la place ne manque pas : le nom du groupe sur
 * le pavé tactile (`aria-label`), le panneau et la fiche d'un jeu. `court`
 * s'écrit dans la vue des touches (`components/VueTouches`), dont les deux
 * colonnes coupent un mot trop long (`truncate`). Il ne dépasse pas « stick
 * gauche », douze caractères, le plus long mot que cette vue écrivait déjà
 * dans la colonne du jeu de la carte du clavier (`faces.test`). */
export type MotsDeLaCroix = { nom: string; court: string };

/** Switch, Xbox 360, GameCube et Wii : la croix. */
export const CROIX_DIRECTIONNELLE: MotsDeLaCroix = { nom: "croix directionnelle", court: "croix" };

/** PlayStation : le mot de Sony, « touches directionnelles ».
 *
 * Ni « croix », que ✕ porte déjà (la Croix), ni « flèches », choisi le
 * 2 décembre 2026 puis retiré le même jour : la carte du clavier écrivait
 * « Flèches → stick gauche » et « T R G Y → flèches », et qui voulait les
 * flèches du jeu pressait celles du clavier (relecture de la couche page).
 * La forme courte garde le début du mot de Sony, pour qu'on la relie à celui
 * du panneau. */
export const TOUCHES_DIRECTIONNELLES: MotsDeLaCroix = {
  nom: "touches directionnelles",
  court: "touches dir.",
};

/** Les mêmes commandes, nommées comme sur la manette d'une salle PS2 ou PS3
 * (décisions D11 et D12 du 2 décembre 2026).
 *
 * La trame range ses quatre boutons par PLACE, comme une Xbox : A en bas est
 * la Croix, B à droite le Rond, X à gauche le Carré, Y en haut le Triangle.
 * PLUS est Start, MOINS Select. La croix directionnelle s'y appelle
 * « touches directionnelles » (`TOUCHES_DIRECTIONNELLES`). Les symboles
 * ✕ ○ □ △ ne s'écrivent pas : la police de la page n'en a aucun, le pavé
 * tactile et les dessins les dessinent (`GLYPHS` de `padmap`). */
export const playstationLabels: Record<SwitchTarget, string> = {
  ...labels,
  A: "Croix",
  B: "Rond",
  X: "Carré",
  Y: "Triangle",
  L: "L1 · épaule gauche",
  R: "R1 · épaule droite",
  ZL: "L2 · gâchette gauche",
  ZR: "R2 · gâchette droite",
  PLUS: "Start",
  MINUS: "Select",
  UP: "Touches directionnelles · haut",
  DOWN: "Touches directionnelles · bas",
  LEFT: "Touches directionnelles · gauche",
  RIGHT: "Touches directionnelles · droite",
};

/** Ceux d'une salle PS4 : PLUS est Options, et MOINS le clic du pavé tactile,
 * la touche que shadPS4 met par défaut sur Back (D11). Share n'a pas de
 * bouton dans la trame. */
export const ps4Labels: Record<SwitchTarget, string> = {
  ...playstationLabels,
  PLUS: "Options",
  MINUS: "Pavé tactile · clic",
};
