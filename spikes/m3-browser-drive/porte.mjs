// La sorte de chaque étape d'un pilote, et les étapes que la porte lance
// (ADR D82, décision du propriétaire du 7 décembre 2026).
//
// Personne ne joue sur un téléphone ni sur une tablette, et les animations
// d'Aïn ne comptent plus. La porte locale (`just local`, recette
// `navigateur-porte`) passe `--porte` à chaque pilote : il ne lance que ses
// étapes de bureau et celles qui gardent tous les joueurs. Les autres restent
// dans le pilote, lancées sans option ou par `--hors-porte`
// (`just navigateur-hors-porte`).
//
// Chaque pilote écrit la sorte de CHAQUE étape à côté de ses étapes, et
// `etapesChoisies` refuse de démarrer si une étape n'a pas de sorte, ou si
// une sorte nomme une étape qui n'existe plus : une étape ajoutée plus tard
// ne peut pas sortir de la porte par oubli.
//
//   --porte          les étapes de la porte
//   --hors-porte     les autres (sauf « mesure »)
//   --etapes a,b     celles-là, quelle que soit leur sorte
//   --lister         la sorte de chaque étape, en JSON, sans en lancer aucune
//   (rien)           toutes, sauf « mesure », comme avant la porte allégée

/** Les sortes, et si la porte les lance. */
export const SORTES = Object.freeze({
  // À la souris et au clavier, sur un écran de bureau. Une étape qui mesure
  // aussi un téléphone, à côté du bureau, en est : elle garde le jeu sur PC.
  bureau: true,
  // Sur un écran tenu en main, mais ce qu'elle garde vaut pour tous : la page
  // construite sous la vraie politique du worker (étape 19 de
  // `salle-telephone`), et Aïn jamais sur l'image (`mascotte-hors-image`).
  partout: true,
  // Un téléphone, une tablette, le toucher ou la manette à l'écran seuls.
  tenu: false,
  // Les scènes d'Aïn, ses poses, sa maison.
  ain: false,
  // Une mesure longue, lancée seulement par son nom (`just cadre-mesure`).
  mesure: false,
});

/** Les étapes à lancer, dans l'ordre de `noms`, selon `args`. */
export function etapesChoisies(noms, sortes, args) {
  const sansSorte = noms.filter((nom) => !(nom in sortes));
  const disparues = Object.keys(sortes).filter((nom) => !noms.includes(nom));
  const inconnues = Object.entries(sortes).filter(([, sorte]) => !(sorte in SORTES));
  const fautes = [
    ...sansSorte.map((nom) => `l'étape ${nom} n'a pas de sorte`),
    ...disparues.map((nom) => `la sorte de ${nom} nomme une étape qui n'existe pas`),
    ...inconnues.map(([nom, sorte]) => `${nom} : sorte inconnue « ${sorte} »`),
  ];
  if (fautes.length) throw new Error(`porte.mjs (ADR D82) : ${fautes.join(" ; ")}`);
  if (args.includes("--lister")) {
    console.log(JSON.stringify({ etapes: Object.fromEntries(noms.map((nom) => [nom, sortes[nom]])) }));
    return [];
  }

  const i = args.indexOf("--etapes");
  const nommees = i >= 0 ? (args[i + 1] ?? "").split(",").filter(Boolean) : null;
  const porte = args.includes("--porte");
  const hors = args.includes("--hors-porte");
  if ([nommees !== null, porte, hors].filter(Boolean).length > 1)
    throw new Error("--porte, --hors-porte et --etapes ne se combinent pas");
  if (nommees) {
    const inconnues = nommees.filter((nom) => !noms.includes(nom));
    if (inconnues.length) throw new Error(`étape inconnue : ${inconnues.join(", ")}`);
    return nommees;
  }
  if (porte) {
    // Une épreuve de la porte qui ne lance rien sortirait verte : chaque
    // pilote compte ses résultats contre ses étapes choisies, 0 contre 0
    // (relecture du 7 décembre 2026).
    const choisies = noms.filter((nom) => SORTES[sortes[nom]]);
    if (!choisies.length) throw new Error("porte.mjs (ADR D82) : --porte ne choisit aucune étape");
    console.log(
      `porte : ${choisies.length} étape(s) lancée(s), ${noms.length - choisies.length} laissée(s) ` +
        "hors de la porte (--hors-porte, ADR D82)",
    );
    return choisies;
  }
  if (hors) return noms.filter((nom) => !SORTES[sortes[nom]] && sortes[nom] !== "mesure");
  return noms.filter((nom) => sortes[nom] !== "mesure");
}
