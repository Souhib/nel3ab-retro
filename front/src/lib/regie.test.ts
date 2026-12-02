/**
 * Les jetons de la régie, calculés plutôt que crus.
 *
 * `src/regie.css` est le seul endroit où une couleur de la salle et du salon
 * est choisie. Cet essai le lit tel qu'il est sur le disque, résout chaque rôle
 * jusqu'à sa primitive, et calcule le contraste de chaque paire qui sera
 * réellement posée l'une sur l'autre, dans les DEUX thèmes. Une valeur changée
 * « pour que ce soit plus doux » tombe ici, pas sous les yeux d'un joueur.
 *
 * Ce qu'il ne voit pas: une opacité ajoutée dans un composant, ou un fond peint
 * en dur. C'est le rôle de `spikes/m3-browser-drive/contraste.mjs`, qui mesure
 * le rendu. Les deux se complètent, aucun ne remplace l'autre.
 *
 * Pour recopier la feuille dans le salon après l'avoir changée:
 *
 *     N3_REGIE_ECRIRE=1 npx vitest run src/lib/regie.test.ts
 */
import { describe, expect, it } from "vitest";

import { PLAYER_COLOURS } from "../media/players";
import { CONSOLE_CODES } from "./consoles";
import { AA_TEXT, contrast, declarations, mix, resolve } from "../test/contrast";
import { JETONS_LOGO, LOGO_JOUR, LOGO_NUIT, MIRE } from "./logo";
import { THEMES as CHOIX } from "./theme";

/* Les modules de Node sont importés à l'exécution, comme dans
   `salon-retro.test.ts`: la page n'a pas les types de Node, et ne doit pas
   les avoir. */
type Fs = {
  readFileSync: (chemin: string, codage: "utf-8") => string;
  writeFileSync: (chemin: string, contenu: string) => void;
  readdirSync: (chemin: string, options?: { recursive: true }) => string[];
};
const fs = (await import(/* @vite-ignore */ `node:${"fs"}`)) as Fs;
const ici = (relatif: string) => new URL(relatif, import.meta.url).pathname;
const env = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env;

const SOURCE = ici("../regie.css");
const SALON = ici("../../../control/nel3ab_control/api/routes/regie.css");
const css = fs.readFileSync(SOURCE, "utf-8");

/** Les primitives, posées sur `:root` seul, puis les jetons de composant, qui
 * le sont aussi sur `.regie-nuit`. Aucun des deux ne dépend d'un thème. */
const RACINE = new Map([...declarations(css, ":root"), ...declarations(css, ":root, .regie-nuit")]);
const NUIT = declarations(css, ':root, :root[data-theme="nuit"], .regie-nuit');
const JOUR_SYSTEME = declarations(css, ':root:not([data-theme="nuit"])');
const JOUR_CHOISI = declarations(css, ':root[data-theme="jour"]');

const THEMES = { nuit: NUIT, jour: JOUR_CHOISI } as const;
/** La couleur finale d'un rôle dans un thème, primitives comprises. */
const couleur = (theme: keyof typeof THEMES, nom: string) => resolve(nom, THEMES[theme], RACINE);

/** Les surfaces sur lesquelles du texte est posé. `--survol` en fait partie:
 * un bouton survolé garde son libellé. */
const SURFACES = ["--fond", "--plaque", "--creux", "--survol"] as const;

/** Ce qui s'écrit sur l'écran noir de la borne, de jour comme de nuit. */
const ECRAN = ["--encre-ecran", "--ecran-trame", "--fronton-encre"] as const;

/** Les encres des quatre joueurs. */
const ENCRES_JOUEURS = ["--p1-encre", "--p2-encre", "--p3-encre", "--p4-encre"] as const;

describe("la feuille se lit", () => {
  it("trouve les quatre blocs, et chacun déclare quelque chose", () => {
    // Sans cette précondition, un sélecteur renommé rendrait des blocs vides et
    // tous les essais ci-dessous passeraient sur zéro paire.
    for (const bloc of [RACINE, NUIT, JOUR_SYSTEME, JOUR_CHOISI]) {
      expect(bloc.size).toBeGreaterThan(5);
    }
  });

  it("refuse un nom qui n'existe pas au lieu de rendre une couleur au hasard", () => {
    expect(() => couleur("nuit", "--n-existe-pas")).toThrow();
  });
});

describe("le texte, dans les deux régies", () => {
  for (const theme of ["nuit", "jour"] as const) {
    for (const encre of ["--encre", "--legende", "--discret", "--signal", "--alerte", "--ok"]) {
      for (const surface of SURFACES) {
        it(`${theme}: ${encre} sur ${surface} tient 4,5:1`, () => {
          expect(contrast(couleur(theme, encre), couleur(theme, surface))).toBeGreaterThanOrEqual(
            AA_TEXT,
          );
        });
      }
    }
  }

  it("le bouton plein se lit: son encre sur son fond", () => {
    for (const theme of ["nuit", "jour"] as const) {
      const fond = couleur(theme, "--bouton-plein-fond");
      expect(contrast(couleur(theme, "--bouton-plein-encre"), fond)).toBeGreaterThanOrEqual(
        AA_TEXT,
      );
      expect(
        contrast(couleur(theme, "--bouton-plein-encre"), couleur(theme, "--bouton-plein-survol")),
      ).toBeGreaterThanOrEqual(AA_TEXT);
    }
  });
});

describe("ce qui n'est pas du texte", () => {
  for (const theme of ["nuit", "jour"] as const) {
    it(`${theme}: le trait et l'anneau de focus tiennent 3:1 sur chaque surface`, () => {
      // Le trait dessine les cadres des champs et les cases vides des jauges:
      // invisible, il fait disparaître l'échelle (mesuré au salon, 1,54:1).
      for (const surface of SURFACES) {
        expect(contrast(couleur(theme, "--trait"), couleur(theme, surface))).toBeGreaterThanOrEqual(
          3,
        );
        expect(contrast(couleur(theme, "--focus"), couleur(theme, surface))).toBeGreaterThanOrEqual(
          3,
        );
      }
    });
  }

  it("le filet, lui, est un décor: il ne doit pas passer pour un trait", () => {
    // Le jumeau du précédent. Deux jetons qui finiraient égaux ne diraient plus
    // la différence entre une ligne qui informe et une ligne qui sépare.
    for (const theme of ["nuit", "jour"] as const) {
      expect(contrast(couleur(theme, "--filet"), couleur(theme, "--plaque"))).toBeLessThan(3);
    }
  });
});

describe("la zone d'image", () => {
  it("reste noire dans les deux régies", () => {
    // Des bandes claires autour d'une image 4:3 tirent l'oeil vers les bords.
    expect(couleur("nuit", "--ecran")).toBe("#000000");
    expect(couleur("jour", "--ecran")).toBe("#000000");
  });
});

/* Les jetons demandés par les plans des chantiers d'écran (partition du
   23 novembre 2026, K28), livrés par le socle avant leur départ. Chaque paire
   est celle qu'un plan pose réellement, avec son jumeau. */
describe("l'écran de la borne: écran éteint, plein cadre, fronton, tramage", () => {
  it("ses jetons ne changent pas avec le thème", () => {
    // Le plan de la salle: « un jeton qui ne change pas de thème ».
    for (const nom of [...ECRAN, "--ecran"]) {
      expect(couleur("jour", nom), nom).toBe(couleur("nuit", nom));
    }
  });

  it("le texte de l'écran et le titre du fronton tiennent 4,5:1 sur le noir", () => {
    for (const theme of ["nuit", "jour"] as const) {
      for (const encre of ["--encre-ecran", "--fronton-encre"]) {
        expect(
          contrast(couleur(theme, encre), couleur(theme, "--ecran")),
          `${theme}: ${encre}`,
        ).toBeGreaterThanOrEqual(AA_TEXT);
      }
    }
  });

  it("l'encre, la légende et l'afficheur du jour ne se liraient pas sur l'écran", () => {
    // Le jumeau, et la raison d'un jeton à part: un écran éteint écrit à
    // l'encre de la page serait du marine sur du noir le jour (1,16:1).
    for (const encre of ["--encre", "--legende", "--afficheur-encre"]) {
      expect(contrast(couleur("jour", encre), couleur("jour", "--ecran")), encre).toBeLessThan(
        AA_TEXT,
      );
    }
  });

  it("la trame est un second noir: distinct de l'écran, à 1,2:1 au plus", () => {
    // Le tramage des bandes noires doit rester un grain: au-delà de 1,2:1,
    // les bandes d'une image 4:3 deviennent un motif qui tire l'oeil.
    for (const theme of ["nuit", "jour"] as const) {
      const trame = couleur(theme, "--ecran-trame");
      expect(trame, theme).not.toBe(couleur(theme, "--ecran"));
      expect(contrast(trame, couleur(theme, "--ecran")), theme).toBeLessThanOrEqual(1.2);
    }
  });

  it("la plaque de nuit serait déjà trop claire pour une trame", () => {
    // Le jumeau: la borne de 1,2:1 sépare bien les noirs voisins (1,22:1).
    expect(contrast(couleur("nuit", "--plaque"), couleur("nuit", "--ecran"))).toBeGreaterThan(1.2);
  });
});

describe("le panneau de commande de la borne", () => {
  for (const theme of ["nuit", "jour"] as const) {
    it(`${theme}: chaque encre posée sur le panneau tient 4,5:1, celles des joueurs comprises`, () => {
      // Les places (nom et numéro à la couleur du joueur), le crédit, le temps
      // de jeu en chiffres d'afficheur et la ligne d'état s'y écrivent.
      const panneau = couleur(theme, "--panneau");
      for (const encre of [
        "--encre",
        "--legende",
        "--signal",
        "--alerte",
        "--ok",
        "--afficheur-encre",
        ...ENCRES_JOUEURS,
      ]) {
        expect(contrast(couleur(theme, encre), panneau), encre).toBeGreaterThanOrEqual(AA_TEXT);
      }
    });

    it(`${theme}: le trait, le focus, une offre et le contour d'un START éteint y tiennent 3:1`, () => {
      const panneau = couleur(theme, "--panneau");
      for (const trait of ["--trait", "--focus", "--offre", "--start-eteint-trait"]) {
        expect(contrast(couleur(theme, trait), panneau), trait).toBeGreaterThanOrEqual(3);
      }
    });

    it(`${theme}: son filet est un décor, visible mais sous 3:1`, () => {
      const rapport = contrast(couleur(theme, "--panneau-filet"), couleur(theme, "--panneau"));
      expect(rapport).toBeGreaterThan(1);
      expect(rapport).toBeLessThan(3);
    });
  }

  it("l'aplat brut du joueur 3 ne s'écrit pas sur le panneau du jour", () => {
    // Le jumeau: sans encre à part, « 3P » en jaune sur le givre tombe à 1,84:1.
    expect(contrast(couleur("jour", "--p3"), couleur("jour", "--panneau"))).toBeLessThan(AA_TEXT);
  });
});

describe("les places, des prises GameCube", () => {
  it("prise : la fiche de chaque joueur se détache du trou d'une prise libre", () => {
    // Prise ou libre se lit sans le mot : la fiche à la couleur du joueur
    // contre le trou noir aux broches. Ni l'une ni l'autre ne porte de texte.
    for (const theme of ["nuit", "jour"] as const) {
      for (let port = 1; port <= 4; port += 1) {
        expect(
          contrast(couleur(theme, `--p${port}`), couleur(theme, "--trou-prise")),
          `${theme}: fiche ${port}`,
        ).toBeGreaterThanOrEqual(3);
      }
      expect(
        contrast(couleur(theme, "--broche-prise"), couleur(theme, "--trou-prise")),
        `${theme}: broches`,
      ).toBeGreaterThanOrEqual(3);
    }
  });

  for (const theme of ["nuit", "jour"] as const) {
    it(`${theme}: le numéro se lit sous la prise, et son contour la dessine sur le panneau`, () => {
      const panneau = couleur(theme, "--panneau");
      expect(contrast(couleur(theme, "--encre"), panneau), "prise").toBeGreaterThanOrEqual(AA_TEXT);
      expect(
        contrast(couleur(theme, "--start-eteint-encre"), panneau),
        "libre",
      ).toBeGreaterThanOrEqual(AA_TEXT);
      expect(
        contrast(couleur(theme, "--start-eteint-trait"), panneau),
        "contour",
      ).toBeGreaterThanOrEqual(3);
    });
  }

  it("le bord de l'ouverture la détache du boîtier et du trou, comme sur l'ancienne prise", () => {
    // 29 novembre 2026 : la fiche est plus petite que l'ouverture, et le noir
    // du trou l'entoure. Sans son bord, le trou se fondait dans le boîtier
    // gris foncé (1,2:1). Le bord est plus clair que les deux, de 1,4:1 au
    // moins : un trait d'objet, pas du texte.
    for (const theme of ["nuit", "jour"] as const) {
      const bord = couleur(theme, "--bord-trou-prise");
      expect(
        contrast(bord, couleur(theme, "--boitier-prise")),
        `${theme}: boîtier`,
      ).toBeGreaterThanOrEqual(1.4);
      expect(
        contrast(bord, couleur(theme, "--trou-prise")),
        `${theme}: trou`,
      ).toBeGreaterThanOrEqual(2);
    }
    // Le jumeau : le trou contre le boîtier, sans bord, ne se détache pas.
    expect(
      contrast(couleur("nuit", "--trou-prise"), couleur("nuit", "--boitier-prise")),
    ).toBeLessThan(1.4);
  });

  it("le boîtier seul ne dessinerait pas la prise sur le panneau de nuit", () => {
    // Le jumeau : sans son contour, le plastique noir disparaît dans la
    // plaque de nuit (1,15:1), et une place libre n'aurait plus de bord.
    expect(contrast(couleur("nuit", "--boitier-prise"), couleur("nuit", "--panneau"))).toBeLessThan(
      3,
    );
  });

  it("le filet ne dessinerait pas le contour d'une lampe éteinte", () => {
    // Les quatre lampes de la rangée en petit gardent le creux d'un START
    // éteint : un contour au filet y disparaîtrait (2,09:1 la nuit, 1,51:1
    // le jour), quand le trait le dessine.
    for (const theme of ["nuit", "jour"] as const) {
      const fond = couleur(theme, "--start-eteint-fond");
      expect(contrast(couleur(theme, "--filet"), fond), theme).toBeLessThan(3);
      expect(contrast(couleur(theme, "--start-eteint-trait"), fond), theme).toBeGreaterThanOrEqual(
        3,
      );
    }
  });
});

describe("une offre n'est pas une alerte", () => {
  for (const theme of ["nuit", "jour"] as const) {
    it(`${theme}: son contour en pointillés tient 3:1 sur chaque surface`, () => {
      for (const surface of [...SURFACES, "--panneau"]) {
        expect(
          contrast(couleur(theme, "--offre"), couleur(theme, surface)),
          surface,
        ).toBeGreaterThanOrEqual(3);
      }
    });
  }

  it("l'offre et l'alerte n'ont pas la même couleur", () => {
    // Le plan des états: « une offre, pas une alerte ». Le dessin du contour
    // les distingue, la couleur aussi.
    for (const theme of ["nuit", "jour"] as const) {
      expect(couleur(theme, "--offre"), theme).not.toBe(couleur(theme, "--alerte"));
    }
  });
});

describe("les couleurs d'objet des manettes", () => {
  /** Les primitives de la section des manettes. */
  const OBJETS = [...RACINE.keys()].filter((nom) => nom.startsWith("--manette-"));
  /** Les jetons d'un bloc qui s'habillent d'une couleur d'objet. */
  const emprunts = (bloc: Map<string, string>) =>
    [...bloc].filter(([, valeur]) => /var\(\s*--manette-/.test(valeur)).map(([nom]) => nom);

  it("sont des couleurs pleines, posées une fois pour les deux thèmes", () => {
    // La précondition: la section existe et a été lue.
    expect(OBJETS.length).toBeGreaterThan(0);
    for (const nom of OBJETS) {
      expect(RACINE.get(nom), nom).toMatch(/^#[0-9a-f]{6}$/);
      expect(NUIT.has(nom) || JOUR_SYSTEME.has(nom) || JOUR_CHOISI.has(nom), nom).toBe(false);
    }
  });

  it("aucun rôle ni composant de la page ne s'habille d'une couleur de manette", () => {
    // Le jumeau d'abord: la lecture voit un emprunt quand il y en a un.
    expect(emprunts(new Map([["--essai", "var(--manette-xbox-coque-bas)"]]))).toEqual(["--essai"]);
    for (const bloc of [NUIT, JOUR_CHOISI, declarations(css, ":root, .regie-nuit")]) {
      expect(emprunts(bloc)).toEqual([]);
    }
  });
});

describe("une teinte, un sens: les quatre joueurs", () => {
  it("les aplats sont ceux de la page, et ne changent pas avec le thème", () => {
    // Le joueur 1 reste rouge quoi qu'il arrive; une couleur de joueur qui
    // suivrait l'ambiance repeindrait le joueur.
    PLAYER_COLOURS.forEach((attendue, rang) => {
      expect(resolve(`--p${rang + 1}`, RACINE)).toBe(attendue);
      expect(couleur("nuit", `--p${rang + 1}`)).toBe(attendue);
      expect(couleur("jour", `--p${rang + 1}`)).toBe(attendue);
    });
  });

  for (const theme of ["nuit", "jour"] as const) {
    it(`${theme}: « P1 » à « P4 » se lisent, sur chaque surface et sur la case teintée du joueur`, () => {
      // Le cas de l'audit du 22 novembre 2026: « P3 » en #d9b64a sur le thème
      // clair tombait à 1,81:1. La case d'une place prise est teintée de la
      // couleur du joueur à 12 % (Lobby.tsx), donc elle compte aussi.
      for (let port = 1; port <= 4; port += 1) {
        const encre = couleur(theme, `--p${port}-encre`);
        const teinte = mix(couleur(theme, `--p${port}`), couleur(theme, "--plaque"), 0.12);
        for (const surface of [...SURFACES.map((s) => couleur(theme, s)), teinte]) {
          expect(contrast(encre, surface), `P${port} sur ${surface}`).toBeGreaterThanOrEqual(
            AA_TEXT,
          );
        }
      }
    });
  }

  it("l'aplat du joueur 3 ne suffit pas comme encre en régie de jour", () => {
    // Le jumeau négatif: si cet aplat passait, la seconde encre ne servirait à
    // rien et l'essai au-dessus ne prouverait rien de plus que celui-ci.
    expect(contrast(couleur("jour", "--p3"), couleur("jour", "--plaque"))).toBeLessThan(AA_TEXT);
  });

  it("aucun rôle de la page n'emprunte une couleur de joueur", () => {
    // Le jaune était la salle 1 à l'accueil ET le joueur 3 dans la salle. Un
    // rôle qui pointerait sur une primitive de joueur referait ce mélange.
    for (const bloc of [NUIT, JOUR_CHOISI, RACINE]) {
      for (const [nom, valeur] of bloc) {
        if (/^--p[1-4](-encre)?$/.test(nom)) continue;
        expect(valeur, nom).not.toMatch(/--joueur-/);
      }
    }
  });
});

describe("le thème rétro: seize couleurs, la mire et le logo", () => {
  /** Les couleurs qu'un thème peint pour son interface: chaque rôle et chaque
   * composant résolu, plus les quatre aplats des joueurs. Hors du compte,
   * comme `regie.css` le dit: les encres des joueurs (la couleur du joueur,
   * éclaircie ou foncée), ce qui est une image peinte aux couleurs de la
   * mire (le logo, le tableau des scores), et ce qui s'écrit sur l'écran de
   * la borne, qui garde sa nuit le jour (`ECRAN`, vérifié plus bas). */
  const HORS_COMPTE =
    /^--(p[1-4]-encre|logo-.+|score-[1-5]|encre-ecran|ecran-trame|fronton-encre)$/;
  const palette = (theme: keyof typeof THEMES, extra: Map<string, string> = new Map()) => {
    const noms = [
      ...[...THEMES[theme].keys()],
      ...[...declarations(css, ":root, .regie-nuit").keys()],
      ...extra.keys(),
      "--p1",
      "--p2",
      "--p3",
      "--p4",
    ].filter((nom) => !HORS_COMPTE.test(nom));
    const valeurs = noms
      .map((nom) => {
        const valeur = extra.get(nom) ?? THEMES[theme].get(nom) ?? RACINE.get(nom);
        if (!valeur || !/^(var\(--[\w-]+\)|#[0-9a-f]{6})$/i.test(valeur)) return null;
        return extra.has(nom) ? valeur : couleur(theme, nom);
      })
      .filter((v): v is string => v !== null);
    return new Set(valeurs);
  };

  for (const theme of ["nuit", "jour"] as const) {
    it(`${theme}: l'interface et les joueurs tiennent en seize couleurs`, () => {
      const vues = palette(theme);
      // La précondition: les quatre joueurs et au moins le fond et l'encre.
      expect(vues.size).toBeGreaterThan(8);
      expect(vues.size, [...vues].join(" ")).toBeLessThanOrEqual(16);
    });
  }

  it("une dix-septième couleur se voit", () => {
    // Le jumeau: un rôle de plus avec sa propre teinte doit faire déborder la
    // nuit, sinon le compte ne prouve rien.
    const extra = new Map([["--essai", "#123456"]]);
    expect(palette("nuit", extra).size).toBe(palette("nuit").size + 1);
    expect(palette("nuit", extra).size).toBeGreaterThan(16);
  });

  it("l'écran garde sa nuit: ses jetons sont des couleurs que la nuit compte déjà", () => {
    // Ce qui met ces jetons hors du compte du jour. Un jeton d'écran d'une
    // couleur nouvelle passerait sinon sans être compté nulle part.
    const nuit = palette("nuit");
    for (const nom of ECRAN) {
      expect(nuit.has(couleur("jour", nom)), nom).toBe(true);
    }
  });

  it("le blanc pur, l'erreur la plus probable pour un texte sur l'écran, n'est pas de la nuit", () => {
    // Le jumeau du précédent: la vérification sait dire non.
    expect(palette("nuit").has("#ffffff")).toBe(false);
  });

  it("la mire a ses sept barres, dans l'ordre de l'écran", () => {
    const barres = ["blanc", "jaune", "cyan", "vert", "magenta", "rouge", "bleu"];
    expect(barres.map((b) => resolve(`--mire-${b}`, RACINE))).toEqual([...MIRE]);
  });

  it("les couleurs vives du thème viennent de la mire, la nuit", () => {
    expect(couleur("nuit", "--signal")).toBe(resolve("--mire-jaune", RACINE));
    expect(couleur("nuit", "--alerte")).toBe(resolve("--mire-rouge", RACINE));
    expect(couleur("nuit", "--ok")).toBe(resolve("--mire-vert", RACINE));
  });

  it("le logo lit les couleurs choisies, de nuit comme de jour", () => {
    for (const [theme, attendu] of [
      ["nuit", LOGO_NUIT],
      ["jour", LOGO_JOUR],
    ] as const) {
      expect(couleur(theme, JETONS_LOGO.lettre), theme).toBe(attendu.lettre);
      expect(couleur(theme, JETONS_LOGO.trois), theme).toBe(attendu.trois);
      JETONS_LOGO.relief.forEach((jeton, rang) => {
        expect(couleur(theme, jeton), `${theme} ${jeton}`).toBe(attendu.relief[rang]);
      });
    }
  });

  for (const theme of ["nuit", "jour"] as const) {
    it(`${theme}: l'afficheur et les cinq lignes du tableau des scores se lisent`, () => {
      for (const encre of [
        "--afficheur-encre",
        "--score-1",
        "--score-2",
        "--score-3",
        "--score-4",
        "--score-5",
      ]) {
        for (const surface of SURFACES) {
          expect(
            contrast(couleur(theme, encre), couleur(theme, surface)),
            `${encre} sur ${surface}`,
          ).toBeGreaterThanOrEqual(AA_TEXT);
        }
      }
    });
  }

  it("la nuit, chaque ligne du tableau prend une barre de la mire, toutes différentes", () => {
    const barres = new Set<string>(MIRE);
    const lignes = [1, 2, 3, 4, 5].map((n) => couleur("nuit", `--score-${n}`));
    for (const ligne of lignes) expect(barres.has(ligne), ligne).toBe(true);
    expect(new Set(lignes).size).toBe(5);
  });
});

describe("les deux portes de la régie de jour", () => {
  it("le système et le choix posent exactement les mêmes valeurs", () => {
    // Le bloc est écrit deux fois, parce qu'une règle sous `@media` ne peut pas
    // partager son sélecteur avec une règle qui n'y est pas. Deux copies qui
    // divergent donneraient deux régies de jour selon le chemin.
    expect([...JOUR_SYSTEME]).toEqual([...JOUR_CHOISI]);
  });

  it("la nuit et le jour déclarent les mêmes rôles", () => {
    // Un rôle oublié dans un thème retomberait sur la valeur de l'autre: du
    // texte clair sur fond clair, sans erreur nulle part.
    expect([...NUIT.keys()].sort()).toEqual([...JOUR_CHOISI.keys()].sort());
  });
});

describe("personne d'autre ne choisit une couleur de la régie", () => {
  /** Chaque nom que la feuille déclare: primitives, rôles et composants. */
  const JETONS = new Set([...css.matchAll(/(?<![\w-])(--[a-z0-9-]+)\s*:/g)].map((m) => m[1]));
  /** Les jetons de la régie qu'un texte déclare à nouveau: en CSS
   * (`--encre: …`) comme dans un style en ligne (`"--encre": …`). */
  const redeclares = (texte: string) =>
    [...texte.matchAll(/(?<![\w-])(--[a-z0-9-]+)["']?\s*:/g)]
      .map((m) => m[1])
      .filter((nom) => JETONS.has(nom));

  it("lit la liste dans la feuille, et sait la lire", () => {
    // La précondition et ses jumeaux: une liste vide rendrait l'essai muet, et
    // un motif trop large prendrait `--color-fond` (le nom Tailwind) pour
    // `--fond`.
    for (const nom of ["--fond", "--encre", "--signal", "--p3-encre", "--ecran", "--joueur-1"]) {
      expect(JETONS.has(nom), nom).toBe(true);
    }
    expect(redeclares("@theme { --color-fond: var(--fond); }")).toEqual([]);
    expect(redeclares(".x { color: var(--encre); }")).toEqual([]);
    expect(redeclares(".tampon { --encre: var(--alerte); }")).toEqual(["--encre"]);
    expect(redeclares('style={{ "--signal": "#f0f" }}')).toEqual(["--signal"]);
  });

  it("aucune feuille, aucun composant ni aperçu de la page ne redéclare un jeton", () => {
    // Un rôle reposé ailleurs contourne cet essai: les contrastes calculés
    // plus haut sont ceux de la feuille, pas ceux qu'un composant aurait mis
    // par-dessus. Relecture du 22 novembre 2026: le garde du salon ne
    // cherchait que cinq rôles, et `--encre` redéclaré passait.
    const racine = ici("../../");
    const fichiers = [
      ...fs
        .readdirSync(ici("../"), { recursive: true })
        .filter((f) => /\.(css|tsx?)$/.test(f) && !/\.test\.tsx?$/.test(f))
        .map((f) => `src/${f}`)
        .filter((f) => f !== "src/regie.css"),
      ...fs.readdirSync(racine).filter((f) => f.endsWith(".html")),
    ];
    // La précondition: sans fichiers lus, l'essai ne prouverait rien.
    expect(fichiers).toContain("src/index.css");
    expect(fichiers).toContain("bench-preview.html");
    const fautes = fichiers.flatMap((f) =>
      redeclares(fs.readFileSync(`${racine}${f}`, "utf-8")).map((nom) => `${f}: ${nom}`),
    );
    expect(fautes).toEqual([]);
  });
});

describe("ce qui flotte sur l'image garde la régie de nuit", () => {
  /** Les rôles qui changent d'un thème à l'autre. */
  const ROLES = new Set(NUIT.keys());
  /** Les blocs posés sur `:root` qui calculent un jeton à partir d'un rôle.
   *
   * Une propriété personnalisée qui vaut `var(--encre)` est calculée là où elle
   * est déclarée, puis héritée TOUTE FAITE. Déclarée sur `:root` seul, elle
   * garde sous `.regie-nuit` la valeur du jour: une plaque blanche posée sur
   * l'image noire (relecture du 22 novembre 2026, `bg-panel` sous `#unbare`).
   * Un tel bloc doit donc être reposé sur `.regie-nuit`. */
  const blocsSansNuit = (texte: string) => {
    const nu = texte.replace(/\/\*[\s\S]*?\*\//g, "");
    const fautes: string[] = [];
    let calcules = 0;
    for (const [, tete = "", corps = ""] of nu.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      const selecteurs = (tete.split(";").pop() ?? "").split(",").map((part) => part.trim());
      if (!selecteurs.includes(":root")) continue;
      const derives = [...corps.matchAll(/(--[\w-]+)\s*:([^;]+);/g)].filter(([, , valeur = ""]) =>
        [...valeur.matchAll(/var\(\s*(--[\w-]+)/g)].some(([, nom = ""]) => ROLES.has(nom)),
      );
      if (derives.length === 0) continue;
      calcules += 1;
      if (!selecteurs.includes(".regie-nuit")) {
        fautes.push(`${selecteurs.join(", ")} { ${derives.map(([, nom]) => nom).join(" ")} }`);
      }
    }
    return { calcules, fautes };
  };

  it("sait reconnaître un bloc fautif, et laisse passer un bloc sans rôle", () => {
    // Les jumeaux du garde: sans eux, un motif qui ne lit rien passerait vert.
    expect(blocsSansNuit(":root { --bouton: var(--encre); }").fautes).toHaveLength(1);
    expect(blocsSansNuit(":root, .regie-nuit { --bouton: var(--encre); }").fautes).toEqual([]);
    expect(blocsSansNuit(":root { --touche: clamp(34px, 9vmin, 52px); }")).toEqual({
      calcules: 0,
      fautes: [],
    });
  });

  for (const [nom, chemin] of [
    ["regie.css", "../regie.css"],
    ["index.css", "../index.css"],
  ] as const) {
    it(`${nom}: chaque jeton calculé depuis un rôle est aussi calculé sous .regie-nuit`, () => {
      const { calcules, fautes } = blocsSansNuit(fs.readFileSync(ici(chemin), "utf-8"));
      // La précondition: le bloc des composants (regie.css) et celui des
      // anciens noms (index.css) existent et ont bien été lus.
      expect(calcules).toBeGreaterThan(0);
      expect(fautes).toEqual([]);
    });
  }
});

describe("les feuilles ne visent que les deux régies", () => {
  /** Chaque feuille de la page et du salon, avec son texte sans commentaires. */
  const FEUILLES = [
    ...fs
      .readdirSync(ici("../"), { recursive: true })
      .filter((f) => f.endsWith(".css"))
      .map((f) => [`src/${f}`, ici(`../${f}`)] as const),
    // La copie de Bobine pour le salon est partie le 24 novembre 2026 (ADR D41).
    ...["accueil.html", "importer.html", "profil.html"].map(
      (f) => [`salon/${f}`, ici(`../../../control/nel3ab_control/api/routes/${f}`)] as const,
    ),
  ].map(
    ([nom, chemin]) =>
      [nom, fs.readFileSync(chemin, "utf-8").replace(/\/\*[\s\S]*?\*\//g, "")] as const,
  );
  const SAVOIR = new Set<string>(CHOIX.map((choix) => choix.id));

  it("aucun sélecteur ne nomme un thème qui n'existe plus", () => {
    // Le 22 novembre 2026, les sept ambiances sont devenues deux régies, et
    // bobine.css visait encore `instrument-clair` et `famicom` pour sa console:
    // une règle qui ne s'appliquait plus à rien, et une console sombre sur la
    // craie du jour. Bobine est partie le 24 novembre 2026 ; la précondition
    // vérifie que la marche lit encore les feuilles de la page et celles du
    // salon.
    expect(FEUILLES.map(([nom]) => nom)).toEqual(
      expect.arrayContaining([
        "src/regie.css",
        "src/index.css",
        "src/components/etat-salle.css",
        "salon/accueil.html",
      ]),
    );
    const morts = FEUILLES.flatMap(([nom, texte]) =>
      [...texte.matchAll(/data-theme="([^"]+)"/g)]
        .map((m) => m[1] ?? "")
        .filter((id) => !SAVOIR.has(id))
        .map((id) => `${nom}: ${id}`),
    );
    expect(morts).toEqual([]);
  });

  it("une règle de jour choisie a sa jumelle quand le système demande le jour", () => {
    // Le jour a deux portes (`data-theme="jour"`, et le système clair sans
    // choix de nuit). Une règle posée sur une seule ne vaut que pour la moitié
    // de ceux qui sont en jour: le salon, qui ne lit aucun choix, ne passe que
    // par la seconde.
    const portes = (texte: string, porte: string) => {
      const trouve = new Map<string, string>();
      for (const [, tete = "", corps = ""] of texte.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
        for (const selecteur of (tete.split(";").pop() ?? "").split(",").map((x) => x.trim())) {
          if (selecteur.startsWith(porte)) {
            trouve.set(selecteur.slice(porte.length).trim(), corps.replace(/\s+/g, " ").trim());
          }
        }
      }
      return trouve;
    };
    let paires = 0;
    for (const [nom, texte] of FEUILLES) {
      const choisi = portes(texte, ':root[data-theme="jour"]');
      const systeme = portes(texte, ':root:not([data-theme="nuit"])');
      if (systeme.size > 0) {
        expect(texte, `${nom}: la porte du système vit sous sa requête`).toContain(
          "@media (prefers-color-scheme: light)",
        );
      }
      expect([...systeme].sort(), nom).toEqual([...choisi].sort());
      paires += choisi.size;
    }
    // La précondition: au moins la régie elle-même a été lue.
    expect(paires).toBeGreaterThan(0);
  });
});

it("la copie du salon est celle de la page", () => {
  // Le salon sert ses pages sans la page React: il reçoit la même feuille,
  // recopiée, et cet essai échoue si la copie dérive.
  if (env?.N3_REGIE_ECRIRE === "1") fs.writeFileSync(SALON, css);
  expect(fs.readFileSync(SALON, "utf-8"), "control/.../routes/regie.css est périmé").toBe(css);
});

/* ==== chantier personnes ==== */
/* L'annonce des places sur l'ancre du socle (`AnnonceEnLettres`) : son encre
   vient de `components/places.css`, et l'ancre vit sur quatre hôtes. Sur le
   fronton, le fond est l'écran, noir dans les deux régies ; l'encre
   commune `--signal` y tombait à 3,28:1 de jour, en 17 px (relecture du
   24 novembre 2026). L'essai lit la règle que la cascade applique au
   fronton, la sienne si elle existe, sinon la règle commune. */
describe("chantier personnes : l'annonce des places sur ses hôtes", () => {
  const places = fs.readFileSync(ici("../components/places.css"), "utf-8");
  /** Le jeton de `color` d'une règle de `places.css`, ou `null`. */
  const encreDe = (selecteur: string): string | null => {
    const nue = places.replace(/\/\*[\s\S]*?\*\//g, "");
    for (const regle of nue.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      if ((regle[1] ?? "").replace(/\s+/g, " ").trim() !== selecteur) continue;
      const lu = /(?:^|;|\s)color\s*:\s*var\((--[\w-]+)\)/.exec(regle[2] ?? "");
      if (lu) return lu[1] ?? null;
    }
    return null;
  };
  const COMMUNE = '[data-ancre="annonce"]:not(:empty)';
  const FRONTON = `.n3-fronton ${COMMUNE}`;

  it("lit la règle commune : la précondition de l'essai", () => {
    expect(encreDe(COMMUNE)).toBe("--signal");
  });

  it("sur le fronton, l'annonce tient 4,5:1 sur l'écran, dans les deux régies", () => {
    const encre = encreDe(FRONTON) ?? encreDe(COMMUNE);
    expect(encre).not.toBeNull();
    for (const theme of ["nuit", "jour"] as const) {
      expect(
        contrast(couleur(theme, encre ?? ""), couleur(theme, "--ecran")),
        `${theme}: ${encre} sur --ecran`,
      ).toBeGreaterThanOrEqual(AA_TEXT);
    }
  });

  it("jumeau : le signal du jour ne se lirait pas sur l'écran", () => {
    expect(contrast(couleur("jour", "--signal"), couleur("jour", "--ecran"))).toBeLessThan(AA_TEXT);
  });
});
/* ==== fin personnes ==== */

/* ==== chantier menus ==== */
// L'essai du socle sur la teinte du sélecteur (`TEINTE_SELECTION` de
// Picker.tsx) est parti avec le sélecteur des trois anciennes formes de
// menu ; celui-ci le remplace dans son propre bloc (protocole de la
// partition, relecture du 24 novembre 2026). Le jumeau : la légende ne se
// lirait pas sur le signal plein.
describe("chantier menus : la ligne choisie du menu", () => {
  it("l'encre et la légende se lisent sur la ligne choisie du menu", () => {
    // Le menu unique (chantier menus, 24 novembre 2026) teinte la ligne
    // choisie du survol, et non plus du signal à 12 % comme le sélecteur des
    // trois anciennes formes : son libellé est à l'encre, sa valeur et son
    // aide en légende (components/menu/menu.css).
    for (const theme of ["nuit", "jour"] as const) {
      const fond = couleur(theme, "--survol");
      expect(contrast(couleur(theme, "--encre"), fond), `${theme}: encre`).toBeGreaterThanOrEqual(
        AA_TEXT,
      );
      expect(
        contrast(couleur(theme, "--legende"), fond),
        `${theme}: légende`,
      ).toBeGreaterThanOrEqual(AA_TEXT);
    }
  });

  it("jumeau : la légende ne se lirait pas sur le signal plein", () => {
    for (const theme of ["nuit", "jour"] as const)
      expect(contrast(couleur(theme, "--legende"), couleur(theme, "--signal")), theme).toBeLessThan(
        AA_TEXT,
      );
  });
});
/* ==== fin menus ==== */

/* La relecture d'Aïn (24 novembre 2026) : les teintes sombres des joueurs,
   la première marche de son relief à la couleur d'un joueur, étaient écrites
   dans `mascotte/dessin.ts` sans jeton. Ce sont des couleurs d'objet, comme
   celles des manettes : posées une fois pour les deux thèmes, lues par sa
   palette, et chacune se détache du corps jaune d'Aïn. */
describe("les teintes sombres des joueurs, au relief d'Aïn", () => {
  const SOMBRES = [1, 2, 3, 4].map((n) => `--joueur-${n}-sombre`);

  it("sont des couleurs pleines de la régie, posées une fois pour les deux thèmes", () => {
    for (const nom of SOMBRES) {
      expect(RACINE.get(nom), nom).toMatch(/^#[0-9a-f]{6}$/);
      expect(NUIT.has(nom) || JOUR_SYSTEME.has(nom) || JOUR_CHOISI.has(nom), nom).toBe(false);
    }
  });

  it("chacune tient 3:1 contre le corps d'Aïn ; la couleur vive du joueur 3, non", () => {
    const corps = resolve("--mire-jaune", RACINE);
    for (const nom of SOMBRES)
      expect(contrast(resolve(nom, RACINE), corps), nom).toBeGreaterThanOrEqual(3);
    // Le jumeau : la raison de ces teintes. Le jaune du joueur 3 contre le
    // corps tombait à 1,46:1.
    expect(contrast(resolve("--joueur-3", RACINE), corps)).toBeLessThan(3);
  });

  it("la palette d'Aïn les lit : lettres 5 à 8, et plus aucune couleur sans jeton", async () => {
    const { PALETTE } = await import("../mascotte/dessin");
    expect(["5", "6", "7", "8"].map((l) => PALETTE[l][0])).toEqual(SOMBRES);
    for (const [lettre, [jeton, repli]] of Object.entries(PALETTE)) {
      expect(jeton, lettre).not.toBe("");
      // Le repli écrit est la valeur de la feuille, pour une page sans elle.
      if (RACINE.has(jeton)) expect(resolve(jeton, RACINE), lettre).toBe(repli);
    }
  });
});

describe("l'écran de choix, une rangée par console (ADR D58)", () => {
  // Les consoles du manifeste, et non une liste recopiée : le 2 décembre
  // 2026, la PS2, la PS3 et la PS4 y entraient sans teinte pendant que ces
  // essais lisaient encore les cinq consoles d'avant.
  const CONSOLES = CONSOLE_CODES;

  it("chaque console du manifeste a sa teinte, et un code inconnu n'en a pas", () => {
    expect(CONSOLES.length).toBeGreaterThan(5);
    for (const c of CONSOLES) expect(RACINE.get(`--console-${c}`), c).toMatch(/^#[0-9a-f]{6}$/);
    // Le jumeau : la lecture ne trouve pas une teinte qui n'est pas écrite.
    expect(RACINE.get("--console-zzz")).toBeUndefined();
  });
  // L'écran éteint est noir dans les deux régies (`regie-nuit`).
  const ecran = () => couleur("nuit", "--ecran");

  it("le filet de chaque console se voit sur l'écran noir : 3:1 au moins", () => {
    for (const c of CONSOLES)
      expect(contrast(couleur("nuit", `--console-${c}`), ecran()), c).toBeGreaterThanOrEqual(3);
  });

  it("le titre d'une rangée se lit sur son fond teinté à 18 % : 4,5:1 au moins", () => {
    for (const c of CONSOLES) {
      const fond = mix(couleur("nuit", `--console-${c}`), ecran(), 0.18);
      expect(contrast(couleur("nuit", "--encre-ecran"), fond), c).toBeGreaterThanOrEqual(AA_TEXT);
    }
  });

  it("deux consoles voisines ne se confondent pas, ni avec la surbrillance", () => {
    // Le jumeau des deux précédents : cinq fois la même teinte passerait.
    const teintes = CONSOLES.map((c) => couleur("nuit", `--console-${c}`));
    expect(new Set(teintes).size).toBe(CONSOLES.length);
    for (const t of teintes) expect(t).not.toBe(couleur("nuit", "--signal"));
  });
});

describe("le menu, une console par bloc (29 novembre 2026)", () => {
  const CONSOLES = CONSOLE_CODES;
  /** Le menu se pose sur la colonne (`--panel`, la plaque) dans les deux
   * thèmes ; son bloc d'une console y met la teinte à 14 % (`menu.css`). */
  const PART = 0.14;

  it("le titre et le nombre de jeux se lisent sur le fond teinté : 4,5:1 au moins", () => {
    for (const theme of ["nuit", "jour"] as const)
      for (const c of CONSOLES) {
        const fond = mix(couleur(theme, `--console-${c}`), couleur(theme, "--plaque"), PART);
        for (const encre of ["--encre", "--legende"])
          expect(
            contrast(couleur(theme, encre), fond),
            `${theme} ${c} ${encre}`,
          ).toBeGreaterThanOrEqual(AA_TEXT);
      }
  });

  it("le filet de chaque console se voit sur la plaque : 3:1 au moins", () => {
    for (const theme of ["nuit", "jour"] as const)
      for (const c of CONSOLES)
        expect(
          contrast(filetDuMenu(theme, c), couleur(theme, "--plaque")),
          `${theme} ${c}`,
        ).toBeGreaterThanOrEqual(3);
    // Mêlés d'encre, cinq filets restent cinq.
    for (const theme of ["nuit", "jour"] as const)
      expect(new Set(CONSOLES.map((c) => filetDuMenu(theme, c))).size, theme).toBe(CONSOLES.length);
  });

  it("le jumeau : le jour, la teinte seule ne se verrait pas sur la plaque claire", () => {
    // C'est pourquoi le jour la mêle d'encre : sans ce mélange, la Wii, la
    // Switch 2 et la Xbox 360 tombent sous 3:1 (calculé le 29 novembre 2026),
    // et la PS3 et la PS4 avec elles (2,02 et 1,99:1, le 2 décembre 2026).
    const seules = CONSOLES.filter(
      (c) => contrast(couleur("jour", `--console-${c}`), couleur("jour", "--plaque")) < 3,
    );
    expect(seules).toEqual(["wii", "switch2", "x360", "ps3", "ps4"]);
  });
});

/** Le filet d'une console dans le menu, tel que `menu.css` le mêle : la
 * teinte et 45 % de l'encre du thème, une seule règle pour les deux. La nuit
 * l'encre est claire et éclaircit la teinte ; le jour elle est sombre et
 * l'assombrit sur la plaque claire. */
function filetDuMenu(theme: "nuit" | "jour", c: string): string {
  return mix(couleur(theme, "--encre"), couleur(theme, `--console-${c}`), 0.45);
}
