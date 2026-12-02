// Exécute `rayonDe`, `pileDe` et `phrasePile` de la page de dépôt sous Node.
//
// Reçoit `{ jeux, noms, cartes, envois, piles }` et rend la rangée, la pile comptée
// et la phrase de chaque nombre de `piles`.
import { text } from "node:stream/consumers";

import "./mots_du_salon.mjs";
import { phrasePile, pileDe, rayonDe } from "../../nel3ab_control/api/routes/importer.mjs";

const entree = JSON.parse(await text(process.stdin));
process.stdout.write(
  JSON.stringify({
    rayon: rayonDe(entree.jeux, entree.noms, entree.cartes),
    pile: pileDe(entree.envois),
    phrases: (entree.piles ?? []).map(phrasePile),
  }),
);
