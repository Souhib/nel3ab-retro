/**
 * Les consoles du lancement, en pixels : le jeu entre dans sa console
 * (ADR D58, choix du propriétaire du 28 novembre 2026).
 *
 * Chaque console est une liste de formes dans une boîte de 128 × 80, sol à
 * 72 : des rectangles, des polygones, des ellipses et des chemins, dessinés
 * sans lissage (`crispEdges`). Une forme animée porte sa classe ; les
 * animations vivent dans `effets.css` (effet « lancement »). Le dessin seul,
 * sans animation, est la pose finale : le jeu est dans la console, elle est
 * allumée, les places assises sont éclairées. C'est ce qu'on voit au niveau
 * « sobre » et en mouvement réduit.
 *
 * Les couleurs des joueurs sont les jetons de la régie (`--p1` à `--p4`) ;
 * les autres sont celles des consoles, qui ne changent pas de thème : la
 * console se pose sur l'écran noir, noir dans les deux régies.
 *
 * Ce module ne lit ni n'écrit le DOM : `ConsoleLancement` le rend, et les
 * essais lisent ses formes.
 */

export const CONSOLES_DESSINEES = ["gc", "wii", "switch", "switch2", "x360"] as const;
export type ConsoleDessinee = (typeof CONSOLES_DESSINEES)[number];

export const estDessinee = (code: unknown): code is ConsoleDessinee =>
  typeof code === "string" && (CONSOLES_DESSINEES as readonly string[]).includes(code);

export type Point = readonly [number, number];
export type Forme =
  | { t: "r"; x: number; y: number; w: number; h: number; f: string; c?: string }
  | { t: "p"; pts: readonly Point[]; f: string; c?: string }
  | { t: "e"; cx: number; cy: number; rx: number; ry: number; f: string; c?: string }
  | { t: "a"; d: string; f: string; c?: string }
  | { t: "g"; c: string; kids: readonly Forme[]; clip?: string };

const R = (x: number, y: number, w: number, h: number, f: string, c?: string): Forme => ({
  t: "r",
  x,
  y,
  w,
  h,
  f,
  c,
});
const P = (pts: readonly Point[], f: string): Forme => ({ t: "p", pts, f });
const E = (cx: number, cy: number, rx: number, ry: number, f: string): Forme => ({
  t: "e",
  cx,
  cy,
  rx,
  ry,
  f,
});
const A = (d: string, f: string): Forme => ({ t: "a", d, f });
const G = (c: string, kids: readonly Forme[], clip?: string): Forme => ({ t: "g", c, kids, clip });

/** La boîte du dessin. */
export const BOITE = { w: 128, h: 80 } as const;

/** Les découpes : ce qui entre dans une fente disparaît derrière son bord. */
export const DECOUPES: Record<string, { x: number; y: number; w: number; h: number }> = {
  "lancement-sw-dessus": { x: 0, y: 0, w: 128, h: 30 },
  "lancement-sw2-dessus": { x: 0, y: 0, w: 128, h: 26 },
  "lancement-x-avant": { x: 0, y: 50, w: 128, h: 30 },
};

const ombre = (cx: number, w: number): Forme[] => [
  E(cx, 73, w, 2.5, "#000000"),
  E(cx, 72.5, w - 4, 1.5, "#0d0f1e"),
];

/** Un quart d'anneau, centre (cx, cy), rayons `ro` et `ri` ; le quart 0
 * part de midi, dans le sens des aiguilles. */
export function quartDAnneau(cx: number, cy: number, ro: number, ri: number, q: number): string {
  const pt = (r: number, a: number) =>
    `${(cx + r * Math.sin(a)).toFixed(2)},${(cy - r * Math.cos(a)).toFixed(2)}`;
  const a0 = (q * Math.PI) / 2;
  const a1 = a0 + Math.PI / 2;
  return `M${pt(ro, a0)} A${ro},${ro} 0 0 1 ${pt(ro, a1)} L${pt(ri, a1)} A${ri},${ri} 0 0 0 ${pt(ri, a0)} Z`;
}

/** Aïn, le 3 du logo (`lib/logo.ts`), avec son œil, à `u` pixels par case. */
function ain(x: number, y: number, u: number): Forme[] {
  const grille = ["######.", ".....##", ".....##", "..####.", ".....##", ".....##", "######."];
  const out: Forme[] = [];
  grille.forEach((ligne, r) =>
    [...ligne].forEach((s, k) => {
      if (s === "#") out.push(R(x + k * u, y + r * u, u, u, "#f2e14b"));
    }),
  );
  out.push(R(x + 2 * u, y + u, 2 * u, 2 * u, "#eef0f2"));
  out.push(G("lancement-oeil", [R(x + 3 * u, y + 2 * u, u, u, "#000000")]));
  return out;
}

/* ── GameCube : de trois quarts, le couvercle sur le dessus, la poignée
   derrière. Le couvercle se lève, le mini-disque y descend, le couvercle se
   ferme, la diode s'allume, puis les prises des joueurs assis. ── */
function gamecube(places: readonly number[]): Forme[] {
  const contour = "#120d33";
  const bande = "#2a2068";
  const prise = (x: number, n: number): Forme[] => [
    R(x, 61, 8, 7, contour),
    R(x + 1, 62, 6, 5, "#07061a"),
    R(x + 2, 61, 4, 1, contour),
    R(x + 2, 64, 1, 1, "#8a8fa8"),
    R(x + 4, 64, 1, 1, "#8a8fa8"),
    R(x + 3, 65, 1, 1, "#8a8fa8"),
    ...(places.includes(n)
      ? [
          G(`lancement-gc-prise lancement-gc-prise-${n}`, [
            R(x + 1, 62, 6, 5, `var(--p${n})`),
            R(x + 1, 62, 6, 1, "rgba(255,255,255,.45)"),
            R(x + 1, 66, 6, 1, "rgba(0,0,0,.35)"),
          ]),
        ]
      : []),
  ];
  return [
    ...ombre(66, 30),
    // La poignée, derrière le dessus.
    P(
      [
        [50, 21],
        [53, 14],
        [83, 14],
        [86, 21],
        [83, 21],
        [81, 17],
        [55, 17],
        [53, 21],
      ],
      contour,
    ),
    P(
      [
        [51, 21],
        [54, 15],
        [82, 15],
        [85, 21],
        [84, 21],
        [81, 16],
        [55, 16],
        [52, 21],
      ],
      "#4c3fa6",
    ),
    // Le dessus.
    P(
      [
        [40, 34],
        [52, 22],
        [92, 22],
        [80, 34],
      ],
      contour,
    ),
    P(
      [
        [42, 33],
        [53, 23],
        [90, 23],
        [79, 33],
      ],
      "#8f84e6",
    ),
    P(
      [
        [42, 33],
        [53, 23],
        [56, 23],
        [45, 33],
      ],
      "#7468cf",
    ),
    // Le côté droit.
    P(
      [
        [80, 34],
        [92, 22],
        [92, 60],
        [80, 72],
      ],
      contour,
    ),
    P(
      [
        [81, 34],
        [91, 24],
        [91, 59],
        [81, 70],
      ],
      "#3b2f8f",
    ),
    P(
      [
        [81, 56],
        [91, 46],
        [91, 59],
        [81, 70],
      ],
      "#2c2373",
    ),
    // La face avant.
    R(40, 34, 41, 38, contour),
    R(41, 35, 39, 36, "#5d4dbd"),
    R(41, 35, 39, 1, "#6d5dcb"),
    R(41, 58, 39, 13, bande),
    // Un petit cube.
    P(
      [
        [56, 42],
        [60, 39],
        [65, 39],
        [61, 42],
      ],
      "#a79cf0",
    ),
    R(56, 42, 5, 5, "#8f84e6"),
    P(
      [
        [61, 42],
        [65, 39],
        [65, 44],
        [61, 47],
      ],
      "#6d5dcb",
    ),
    // Le bouton d'ouverture, et la diode.
    R(72, 38, 5, 2, contour),
    R(72, 38, 5, 1, "#4c3fa6"),
    R(44, 38, 3, 2, "#1a1550"),
    G("lancement-gc-diode", [R(44, 38, 3, 2, "#63d488"), R(44, 38, 1, 1, "#b9f5cc")]),
    // Les quatre prises.
    ...prise(43, 1),
    ...prise(52, 2),
    ...prise(61, 3),
    ...prise(70, 4),
    // Le couvercle fermé, puis levé.
    G("lancement-gc-ferme", [
      E(66, 28, 12, 4, contour),
      E(66, 28, 11, 3.2, "#7a6ed8"),
      E(66, 27.5, 7, 1.6, "#8f84e6"),
      E(66, 28, 1.6, 0.7, "#3b2f8f"),
    ]),
    G("lancement-gc-ouvert", [
      E(66, 28, 11, 3.4, "#0b0920"),
      E(66, 28.5, 9, 2.4, "#1a1550"),
      R(60, 23, 14, 3, contour),
      E(68, 15, 12, 9, contour),
      E(68, 15, 11, 8, "#7a6ed8"),
      E(67, 14, 7, 5, "#8f84e6"),
      E(68, 15, 1.8, 1.5, "#3b2f8f"),
    ]),
    // Le mini-disque.
    G("lancement-gc-disque", [
      E(66, 26, 8, 2.6, "#c7ced8"),
      E(64, 25.6, 5, 1.2, "#f4f6fa"),
      E(68, 26.6, 3, 0.8, "#a8b8ff"),
      E(66, 26, 1.5, 0.6, "#050509"),
    ]),
  ];
}

/* ── Wii : debout sur son socle. Le disque vient devant la fente, y entre,
   et la fente s'allume en bleu. ── */
function wii(): Forme[] {
  const contour = "#30384a";
  const blanc = "#f4f6f9";
  const gris = "#d8dde6";
  return [
    ...ombre(64, 22),
    // Le socle.
    P(
      [
        [46, 66],
        [52, 62],
        [84, 62],
        [78, 66],
      ],
      contour,
    ),
    R(46, 66, 32, 5, contour),
    R(47, 66, 30, 4, "#9aa3b4"),
    P(
      [
        [47, 66],
        [52, 63],
        [83, 63],
        [78, 66],
      ],
      "#b3bccb",
    ),
    // Le côté droit, long et fin, et le dessus.
    P(
      [
        [70, 18],
        [78, 12],
        [78, 60],
        [70, 66],
      ],
      contour,
    ),
    P(
      [
        [71, 18],
        [77, 14],
        [77, 59],
        [71, 64],
      ],
      "#bcc4d0",
    ),
    P(
      [
        [52, 18],
        [60, 12],
        [78, 12],
        [70, 18],
      ],
      contour,
    ),
    P(
      [
        [53, 18],
        [60, 13],
        [77, 13],
        [70, 18],
      ],
      blanc,
    ),
    // La face avant.
    R(52, 18, 19, 48, contour),
    R(53, 19, 17, 46, blanc),
    R(53, 19, 1, 46, "#ffffff"),
    R(66, 19, 4, 46, gris),
    // La fente et son halo, les boutons, la diode, la trappe.
    R(56, 22, 2, 30, "#20242e"),
    G("lancement-wii-fente", [
      R(56, 22, 2, 30, "#5ad1ff"),
      R(55, 21, 4, 32, "rgba(90,209,255,.35)"),
    ]),
    R(62, 22, 3, 3, "#c9cfda"),
    R(62, 22, 3, 1, contour),
    R(62, 27, 3, 2, "#c9cfda"),
    R(63, 23, 1, 1, "#d9534f"),
    G("lancement-wii-diode", [R(63, 23, 1, 1, "#63d488")]),
    R(60, 56, 8, 5, gris),
    R(60, 56, 8, 1, contour),
    // Le disque, de profil, devant la fente.
    G("lancement-wii-disque", [
      E(57, 37, 3.5, 14, "#c7ced8"),
      E(56.5, 36, 2.2, 9, "#f4f6fa"),
      E(57, 37, 1, 2.5, "#050509"),
      E(58, 41, 1.2, 4, "#b9a8f0"),
    ]),
  ];
}

/** Un Joy-Con de la Switch, à gauche ou à droite de la tablette. */
function joyCon(x: number, couleur: string, sombre: string, droite: boolean): Forme[] {
  const contour = "#101218";
  const bord: Point[] = droite
    ? [
        [x, 30],
        [x + 6, 30],
        [x + 11, 34],
        [x + 11, 60],
        [x + 6, 64],
        [x, 64],
      ]
    : [
        [x + 11, 30],
        [x + 5, 30],
        [x, 34],
        [x, 60],
        [x + 5, 64],
        [x + 11, 64],
      ];
  const dedans: Point[] = droite
    ? [
        [x, 31],
        [x + 6, 31],
        [x + 10, 34],
        [x + 10, 60],
        [x + 6, 63],
        [x, 63],
      ]
    : [
        [x + 11, 31],
        [x + 5, 31],
        [x + 1, 34],
        [x + 1, 60],
        [x + 5, 63],
        [x + 11, 63],
      ];
  const sx = droite ? x + 5 : x + 6;
  const sy = droite ? 50 : 39;
  const bx = droite ? x + 5 : x + 5;
  const by = droite ? 35 : 46;
  return [
    P(bord, contour),
    P(dedans, couleur),
    R(droite ? x : x + 9, 31, 2, 32, sombre),
    E(sx, sy, 2.6, 2.6, contour),
    E(sx, sy, 1.6, 1.6, "#2b2e38"),
    R(bx, by, 2, 2, contour),
    R(bx - 2, by + 2, 2, 2, contour),
    R(bx + 2, by + 2, 2, 2, contour),
    R(bx, by + 4, 2, 2, contour),
    R(droite ? x + 2 : x + 8, 32, 2, 1, contour),
  ];
}

/* ── Switch : la console en main. La carte de jeu descend dans la fente du
   dessus, l'écran s'éclaire, puis Aïn s'y affiche. ── */
function nintendoSwitch(): Forme[] {
  const contour = "#101218";
  return [
    ...ombre(64, 36),
    ...joyCon(27, "#00b9e8", "#0089b0", false),
    ...joyCon(90, "#ff4f45", "#c7322b", true),
    R(38, 30, 52, 34, contour),
    R(39, 31, 50, 32, "#2a2d35"),
    R(39, 31, 50, 1, "#3a3e48"),
    R(42, 34, 44, 26, "#000000"),
    // Les ouïes, et la fente avec son volet.
    R(44, 29, 6, 1, "#2a2d35"),
    R(52, 29, 2, 1, "#2a2d35"),
    R(76, 29, 8, 2, contour),
    G("lancement-sw-volet", [R(77, 29, 6, 1, "#4a4e58")]),
    // L'écran : l'éclair, puis Aïn.
    G("lancement-sw-eclair", [R(42, 34, 44, 26, "#eef0f2")]),
    G("lancement-sw-accueil", [
      R(42, 34, 44, 26, "#0c0e1a"),
      ...ain(58, 39, 2),
      R(46, 56, 36, 1, "#2a2f55"),
    ]),
    // La carte de jeu.
    G(
      "lancement-sw-fente",
      [
        G("lancement-sw-carte", [
          R(77, 16, 6, 8, "#d5d9e0"),
          R(77, 16, 6, 1, "#ffffff"),
          R(78, 18, 4, 4, "#e0604f"),
          R(78, 23, 4, 1, "#9aa3b4"),
        ]),
      ],
      "lancement-sw-dessus",
    ),
  ];
}

/* ── Switch 2 : plus grande, Joy-Con sombres aux liserés de couleur, carte
   rouge. Puis les quatre places se dessinent à l'écran, allumées pour les
   joueurs assis. ── */
function switch2(places: readonly number[]): Forme[] {
  const contour = "#0b0c10";
  const jc = (x: number, lisere: string, droite: boolean): Forme[] => {
    const bord: Point[] = droite
      ? [
          [x, 27],
          [x + 7, 27],
          [x + 12, 32],
          [x + 12, 62],
          [x + 7, 67],
          [x, 67],
        ]
      : [
          [x + 12, 27],
          [x + 5, 27],
          [x, 32],
          [x, 62],
          [x + 5, 67],
          [x + 12, 67],
        ];
    const dedans: Point[] = droite
      ? [
          [x, 28],
          [x + 7, 28],
          [x + 11, 32],
          [x + 11, 62],
          [x + 7, 66],
          [x, 66],
        ]
      : [
          [x + 12, 28],
          [x + 5, 28],
          [x + 1, 32],
          [x + 1, 62],
          [x + 5, 66],
          [x + 12, 66],
        ];
    const sy = droite ? 50 : 38;
    const by = droite ? 34 : 46;
    const bx = droite ? x + 6 : x + 5;
    return [
      P(bord, contour),
      P(dedans, "#25272e"),
      R(droite ? x : x + 11, 30, 1, 34, lisere),
      E(x + 6, sy, 2.8, 2.8, contour),
      E(x + 6, sy, 1.8, 1.8, "#3a3d47"),
      R(bx, by, 2, 2, "#3a3d47"),
      R(bx - 2, by + 2, 2, 2, "#3a3d47"),
      R(bx + 2, by + 2, 2, 2, "#3a3d47"),
      R(bx, by + 4, 2, 2, "#3a3d47"),
    ];
  };
  const barre = (n: number, y: number): Forme[] => [
    R(46, y, 36, 4, "#1a1d2a"),
    G(
      `lancement-sw2-barre lancement-sw2-barre-${n}${places.includes(n) ? "" : " lancement-libre"}`,
      [R(46, y, 36, 4, places.includes(n) ? `var(--p${n})` : "#3a3f5c")],
    ),
  ];
  return [
    ...ombre(64, 44),
    ...jc(20, "#36c4f0", false),
    ...jc(96, "#ff5a6e", true),
    R(32, 27, 64, 40, contour),
    R(33, 28, 62, 38, "#1c1e24"),
    R(33, 28, 62, 1, "#2c2f38"),
    R(36, 31, 56, 32, "#000000"),
    R(80, 25, 9, 2, contour),
    G("lancement-sw-volet", [R(81, 25, 7, 1, "#3a3d47")]),
    G("lancement-sw-eclair", [R(36, 31, 56, 32, "#eef0f2")]),
    G("lancement-sw-accueil", [R(36, 31, 56, 32, "#0a0c16")]),
    ...barre(1, 36),
    ...barre(2, 42),
    ...barre(3, 48),
    ...barre(4, 54),
    G(
      "lancement-sw-fente",
      [
        G("lancement-sw-carte", [
          R(80, 12, 9, 10, "#d93a3a"),
          R(80, 12, 9, 1, "#ff8a80"),
          R(81, 14, 7, 5, "#f4f6fa"),
          R(81, 20, 7, 1, "#7a1f1c"),
        ]),
      ],
      "lancement-sw2-dessus",
    ),
  ];
}

/* ── Xbox 360 : couchée. Le tiroir sort, le disque s'y pose, le tiroir
   rentre, et l'anneau de lumière s'allume d'un quart par joueur assis : 1 en
   haut à gauche, 2 en haut à droite, 3 en bas à gauche, 4 en bas à droite,
   comme la console le faisait pour ses manettes. ── */
function xbox360(places: readonly number[]): Forme[] {
  const contour = "#2c3240";
  const blanc = "#f2f4f7";
  const creux = "#c2c9d4";
  const quart = (n: number, q: number): Forme =>
    G(`lancement-x-quart lancement-x-quart-${n}${places.includes(n) ? "" : " lancement-libre"}`, [
      A(quartDAnneau(88, 52, 6.5, 3.6, q), places.includes(n) ? "#7cff4f" : "#2f4a2a"),
    ]);
  return [
    ...ombre(64, 50),
    // Le dessus, et le côté droit.
    P(
      [
        [14, 42],
        [24, 34],
        [112, 34],
        [102, 42],
      ],
      contour,
    ),
    P(
      [
        [16, 41],
        [25, 35],
        [110, 35],
        [101, 41],
      ],
      blanc,
    ),
    P(
      [
        [102, 42],
        [112, 34],
        [113, 52],
        [102, 62],
      ],
      contour,
    ),
    P(
      [
        [103, 42],
        [111, 36],
        [111, 53],
        [103, 60],
      ],
      creux,
    ),
    R(105, 45, 1, 9, "#aab2bf"),
    R(107, 43, 1, 9, "#aab2bf"),
    R(109, 42, 1, 8, "#aab2bf"),
    // La face avant, aux flancs creusés.
    P(
      [
        [14, 42],
        [102, 42],
        [100, 47],
        [100, 57],
        [102, 62],
        [14, 62],
        [16, 57],
        [16, 47],
      ],
      contour,
    ),
    P(
      [
        [15, 43],
        [101, 43],
        [99, 47],
        [99, 57],
        [101, 61],
        [15, 61],
        [17, 57],
        [17, 47],
      ],
      blanc,
    ),
    R(17, 58, 82, 3, "#d5dae2"),
    // La fente du tiroir, et l'éjection.
    R(22, 47, 44, 3, "#3a4050"),
    R(70, 47, 6, 3, creux),
    R(70, 47, 6, 1, contour),
    // L'anneau de lumière.
    E(88, 52, 7.5, 7.5, contour),
    quart(2, 0),
    quart(4, 1),
    quart(3, 2),
    quart(1, 3),
    R(87.5, 44, 1, 16, contour),
    R(80, 51.5, 16, 1, contour),
    E(88, 52, 3, 3, "#e9edf2"),
    G("lancement-x-centre", [E(88, 52, 2, 2, "#7cff4f")]),
    // Le tiroir et le disque.
    G(
      "lancement-x-fente",
      [
        G("lancement-x-tiroir", [
          R(23, 50, 42, 10, contour),
          R(24, 50, 40, 9, "#2b303c"),
          E(44, 54, 15, 3.6, "#1b1f28"),
          R(24, 58, 40, 1, "#3d4352"),
        ]),
        G("lancement-x-disque", [
          E(44, 53.5, 14, 3.3, "#c7ced8"),
          E(41, 52.8, 8, 1.4, "#f4f6fa"),
          E(47, 54.3, 5, 1, "#a6f0c8"),
          E(44, 53.5, 2, 0.6, "#050509"),
        ]),
      ],
      "lancement-x-avant",
    ),
  ];
}

/** Les formes d'une console, ses places assises éclairées. */
export function formesDe(code: ConsoleDessinee, places: readonly number[]): Forme[] {
  switch (code) {
    case "gc":
      return gamecube(places);
    case "wii":
      return wii();
    case "switch":
      return nintendoSwitch();
    case "switch2":
      return switch2(places);
    case "x360":
      return xbox360(places);
  }
}

/** Toutes les classes d'une liste de formes, groupes compris. */
export function classesDe(formes: readonly Forme[]): string[] {
  return formes.flatMap((f) => [
    ...(f.c ? f.c.split(" ") : []),
    ...(f.t === "g" ? classesDe(f.kids) : []),
  ]);
}

/** La petite console du titre d'une rangée, dans une boîte de 12 × 9. */
export const BOITE_ICONE = { w: 12, h: 9 } as const;

/** Les formes de la petite console d'une rangée. */
export function iconeDe(code: ConsoleDessinee): Forme[] {
  switch (code) {
    case "gc":
      return [
        R(4, 0, 6, 1, "#4c3fa6"),
        P(
          [
            [2, 3],
            [4, 1],
            [11, 1],
            [9, 3],
          ],
          "#8f84e6",
        ),
        P(
          [
            [9, 3],
            [11, 1],
            [11, 7],
            [9, 9],
          ],
          "#3b2f8f",
        ),
        R(2, 3, 7, 6, "#5d4dbd"),
        R(2, 7, 7, 2, "#2a2068"),
        R(3, 8, 1, 1, "#07061a"),
        R(5, 8, 1, 1, "#07061a"),
        R(7, 8, 1, 1, "#07061a"),
      ];
    case "wii":
      return [
        R(3, 8, 6, 1, "#9aa3b4"),
        R(4, 0, 4, 8, "#f4f6f9"),
        R(7, 0, 1, 8, "#bcc4d0"),
        R(5, 1, 1, 5, "#5ad1ff"),
      ];
    case "switch":
      return [
        R(0, 2, 2, 6, "#00b9e8"),
        R(10, 2, 2, 6, "#ff4f45"),
        R(2, 2, 8, 6, "#2a2d35"),
        R(3, 3, 6, 4, "#000000"),
      ];
    case "switch2":
      return [
        R(0, 2, 2, 6, "#25272e"),
        R(1, 2, 1, 6, "#36c4f0"),
        R(10, 2, 2, 6, "#25272e"),
        R(10, 2, 1, 6, "#ff5a6e"),
        R(2, 2, 8, 6, "#1c1e24"),
        R(3, 3, 6, 4, "#0a0c16"),
      ];
    case "x360":
      return [
        R(1, 2, 11, 1, "#d5dae2"),
        R(0, 3, 12, 4, "#f2f4f7"),
        R(1, 4, 6, 1, "#3a4050"),
        R(9, 4, 2, 2, "#6fd12f"),
      ];
  }
}
