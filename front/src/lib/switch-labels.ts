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
export const physical = [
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
  "Croix haut",
  "Croix bas",
  "Croix gauche",
  "Croix droite",
];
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

/** Les mêmes commandes, nommées comme sur la manette d'une salle PS2 ou PS3
 * (décisions D11 et D12 du 2 décembre 2026).
 *
 * La trame range ses quatre boutons par PLACE, comme une Xbox : A en bas est
 * la Croix, B à droite le Rond, X à gauche le Carré, Y en haut le Triangle.
 * PLUS est Start, MOINS Select. La croix directionnelle s'y appelle
 * « flèches » : dans une salle PlayStation, la Croix est le bouton du bas, et
 * « Ta manette » ne doit pas dire la même chose des deux. Les symboles ✕ ○ □ △
 * ne s'écrivent pas : la police de la page n'en a aucun, le pavé tactile et
 * les dessins les dessinent (`GLYPHS` de `padmap`). */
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
  UP: "Flèches · haut",
  DOWN: "Flèches · bas",
  LEFT: "Flèches · gauche",
  RIGHT: "Flèches · droite",
};

/** Ceux d'une salle PS4 : PLUS est Options, et MOINS le clic du pavé tactile,
 * la touche que shadPS4 met par défaut sur Back (D11). Share n'a pas de
 * bouton dans la trame. */
export const ps4Labels: Record<SwitchTarget, string> = {
  ...playstationLabels,
  PLUS: "Options",
  MINUS: "Pavé tactile · clic",
};
