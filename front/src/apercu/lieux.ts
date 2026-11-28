/**
 * Les scènes que la planche joue dans chacun de ses décors (`planche.tsx`),
 * lues aussi par son gardien (`planche.test.tsx`) et par `planche-ain.mjs`.
 */
import { SCENES, type Scene } from "../mascotte";
import { AU_SALON } from "../mascotte/scenes-ain";

/** Les scènes de chaque décor. Le salon joue ses scènes et les variantes
 * de cinq scènes de la salle (`AU_SALON`). */
export const DE_LA_SALLE: readonly Scene[] = SCENES.filter(
  (s) => !["ouvre", "range", "depot", "refus", "demo", "premiere-image", "rayons"].includes(s),
);
/** Le plateau, l'écran noir, joue aussi « rayons » : Aïn n'y va voir une
 * cartouche que là, quand une fiche est ouverte (ADR D58). */
export const DU_PLATEAU: readonly Scene[] = [...DE_LA_SALLE, "rayons"];
export const DU_SALON: readonly Scene[] = [
  "ouvre",
  "range",
  "depot",
  "refus",
  "demo",
  ...(Object.keys(AU_SALON) as Scene[]),
];
export const LIEUX = { salle: DE_LA_SALLE, plateau: DU_PLATEAU, salon: DU_SALON } as const;
export type Lieu = keyof typeof LIEUX;
