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

export const CONSOLES_DESSINEES = [
  "gc",
  "wii",
  "switch",
  "switch2",
  "x360",
  "ps2",
  "ps3",
  "ps4",
] as const;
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
  "lancement-ps2-avant": { x: 0, y: 47, w: 128, h: 33 },
  "lancement-ps3-avant": { x: 0, y: 56, w: 128, h: 24 },
  "lancement-ps4-avant": { x: 0, y: 55, w: 128, h: 25 },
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

/* Une place des PlayStation : une prise, un port ou un segment, à la
   couleur du joueur assis, éteint pour une place libre. Ces consoles n'ont
   pas de voyant par manette : on éclaire ce qui reçoit la manette, comme
   les prises de la GameCube. La pièce éteinte est dessinée dessous : avant
   son palier, une place assise a l'air d'une place libre, et non d'un
   trou. */
const place = (
  piece: string,
  n: number,
  places: readonly number[],
  eteinte: string,
  forme: (f: string) => Forme,
): Forme[] => {
  const assise = places.includes(n);
  return [
    forme(eteinte),
    G(`${piece} ${piece}-${n}${assise ? "" : " lancement-libre"}`, [
      forme(assise ? `var(--p${n})` : eteinte),
    ]),
  ];
};

/* ── PlayStation 2, le premier modèle (« fat »), couchée. Noire, le dessus
   rainuré de bandes, le tiroir en haut de la face avant, des bandes
   verticales en bas. Le tiroir sort, le disque s'y pose, le tiroir rentre ;
   la diode verte et le voyant bleu d'éjection s'allument. La PS2 n'a que
   deux prises de manette : à quatre, on passe par l'adaptateur quatre
   joueurs (multitap), branché sur la première prise (décision D4 du
   chantier PlayStation, que l'essai de PCSX2 doit encore confirmer). Il est
   posé à sa gauche, et ses quatre prises s'éclairent une par joueur assis.
   Le dessin ne dit pas quelle prise du moteur tient quelle place. ── */
function playstation2(places: readonly number[]): Forme[] {
  const noir = "#20232c";
  const dessus = "#2a2e3a";
  const flanc = "#14151b";
  const rainure = "#0c0d11";
  const arete = "#565d70";
  const prise = (x: number, n: number): Forme[] => [
    R(x, 62, 5, 5, "#07080b"),
    ...place("lancement-ps2-prise", n, places, "#2c303c", (f) => R(x + 1, 63, 3, 3, f)),
  ];
  return [
    ...ombre(66, 54),
    // L'adaptateur quatre joueurs, posé à gauche, et son câble.
    P(
      [
        [4, 61],
        [7, 58],
        [31, 58],
        [28, 61],
      ],
      dessus,
    ),
    R(4, 61, 24, 9, noir),
    R(4, 61, 24, 1, arete),
    P(
      [
        [28, 61],
        [31, 58],
        [31, 67],
        [28, 70],
      ],
      flanc,
    ),
    ...prise(5, 1),
    ...prise(11, 2),
    ...prise(17, 3),
    ...prise(23, 4),
    R(31, 61, 5, 1, "#3a3f4c"),
    R(35, 60, 1, 1, "#3a3f4c"),
    // Le dessus, rainuré de l'avant vers l'arrière.
    P(
      [
        [34, 46],
        [42, 39],
        [116, 39],
        [108, 46],
      ],
      dessus,
    ),
    ...[40, 47, 54, 61, 68, 75, 82, 89, 96, 103].map((x) =>
      P(
        [
          [x, 46],
          [x + 1, 46],
          [x + 9, 39],
          [x + 8, 39],
        ],
        rainure,
      ),
    ),
    R(34, 46, 74, 1, arete),
    // Le flanc droit.
    P(
      [
        [108, 46],
        [116, 39],
        [116, 57],
        [108, 64],
      ],
      flanc,
    ),
    R(108, 47, 1, 17, "#2c303c"),
    // La face avant : le tiroir en haut, les prises et les bandes en bas.
    R(34, 47, 74, 17, noir),
    R(34, 55, 74, 9, "#17191f"),
    R(34, 55, 74, 1, "#0c0d11"),
    ...[58, 62, 66, 70, 74, 78, 82, 86, 90, 94, 98, 102].map((x) => R(x, 57, 2, 6, rainure)),
    // Les deux prises de manette, la première tenue par l'adaptateur, et les
    // fentes des cartes mémoire au-dessus.
    R(38, 56, 6, 1, rainure),
    R(46, 56, 6, 1, rainure),
    R(38, 58, 6, 5, rainure),
    R(46, 58, 6, 5, rainure),
    R(39, 59, 4, 3, "#5a6072"),
    // L'ouverture du tiroir, sombre quand il sort.
    R(38, 47, 56, 7, "#050608"),
    // Les boutons : marche (diode verte) et éjection (voyant bleu).
    R(97, 48, 7, 2, "#2c303c"),
    R(97, 51, 7, 2, "#2c303c"),
    R(98, 48, 2, 2, "#3a1416"),
    R(98, 51, 2, 2, "#10203a"),
    G("lancement-ps2-diode", [
      R(98, 48, 2, 2, "#5bd66a"),
      R(98, 48, 1, 1, "#c4f5cb"),
      R(98, 51, 2, 2, "#3d7bff"),
      R(98, 51, 1, 1, "#b9d0ff"),
    ]),
    // Le tiroir : son plateau, le disque qui rentre avec lui, sa façade.
    G(
      "lancement-ps2-fente",
      [
        G("lancement-ps2-tiroir", [R(39, 38, 54, 9, "#2b2e38"), E(65, 42, 13, 3.4, "#171920")]),
        G("lancement-ps2-dedans", [
          E(65, 41.5, 12, 3, "#c7ced8"),
          E(62, 40.8, 7, 1.3, "#f4f6fa"),
          E(68, 42.2, 4, 0.9, "#8fb0ff"),
          E(65, 41.5, 1.8, 0.6, "#050509"),
        ]),
        G("lancement-ps2-tiroir", [
          R(38, 47, 56, 7, noir),
          R(38, 47, 56, 1, arete),
          R(38, 53, 56, 1, rainure),
        ]),
      ],
      "lancement-ps2-avant",
    ),
    // Le disque, posé d'en haut sur le tiroir sorti.
    G("lancement-ps2-disque", [
      E(65, 51.5, 12, 3, "#c7ced8"),
      E(62, 50.8, 7, 1.3, "#f4f6fa"),
      E(68, 52.2, 4, 0.9, "#8fb0ff"),
      E(65, 51.5, 1.8, 0.6, "#050509"),
    ]),
  ];
}

/** Un arc bombé de `x0` à `x1`, à la hauteur `y` aux deux bouts et `h` plus
 * haut au milieu, en points tous les 5 pixels. */
function bombe(x0: number, x1: number, y: number, h: number): Point[] {
  const out: Point[] = [];
  for (let x = x0; x <= x1; x += 5) {
    const u = (2 * (x - x0)) / (x1 - x0) - 1;
    out.push([x, Math.round((y - h * (1 - u * u)) * 2) / 2]);
  }
  return out;
}

/* ── PlayStation 3, le premier modèle (« fat »), couchée. Noire et
   brillante, le dessus bombé d'un côté à l'autre, la fente du disque en
   façade. Le disque arrive de devant, s'arrête à la fente, y entre ; la
   diode passe au vert, puis les quatre ports USB de la façade s'éclairent,
   un par joueur assis, comme une manette qu'on y branche. ── */
function playstation3(places: readonly number[]): Forme[] {
  const avant = bombe(20, 100, 50, 6);
  const arriere = avant.map(([x, y]): Point => [x + 10, y - 8]);
  const reflet = avant.map(([x, y]): Point => [x + 3, y - 2.5]);
  const port = (x: number, n: number): Forme[] => [
    R(x, 60, 5, 4, "#050608"),
    ...place("lancement-ps3-port", n, places, "#2a2e38", (f) => R(x + 1, 61, 3, 2, f)),
  ];
  return [
    ...ombre(66, 50),
    // Le dessus bombé, brillant : un reflet suit sa courbe.
    P([...avant, ...[...arriere].reverse()], "#262a34"),
    P(
      [
        ...reflet.slice(1, 10),
        ...reflet
          .slice(1, 10)
          .map(([x, y]): Point => [x + 2, y - 2])
          .reverse(),
      ],
      "#3a3f4c",
    ),
    P(
      [
        ...reflet.slice(2, 7).map(([x, y]): Point => [x + 1, y - 1]),
        ...reflet
          .slice(2, 7)
          .map(([x, y]): Point => [x + 1.5, y - 2])
          .reverse(),
      ],
      "#7a8194",
    ),
    // Le flanc droit.
    P(
      [
        [100, 50],
        [110, 42],
        [110, 58],
        [100, 66],
      ],
      "#121318",
    ),
    R(100, 50, 1, 16, "#2e323c"),
    // La façade, sous la courbe du dessus, son arête claire.
    P([...avant, [100, 66], [20, 66]], "#1b1d24"),
    ...avant.slice(0, -1).map(([x, y], k): Forme => {
      const [x2, y2] = avant[k + 1]!;
      return P(
        [
          [x, y],
          [x2, y2],
          [x2, y2 + 1],
          [x, y + 1],
        ],
        "#565d70",
      );
    }),
    R(20, 65, 80, 1, "#0d0e12"),
    // La fente, sa lèvre, les touches marche et éjection, la diode.
    R(26, 55, 48, 2, "#020203"),
    R(26, 57, 48, 1, "#353a46"),
    R(84, 54, 7, 1, "#5a6072"),
    R(84, 57, 7, 1, "#5a6072"),
    R(93, 54, 3, 1, "#4a1a1c"),
    G("lancement-ps3-diode", [R(93, 54, 3, 1, "#5bd66a")]),
    // Les quatre ports USB.
    ...port(74, 1),
    ...port(80, 2),
    ...port(86, 3),
    ...port(92, 4),
    // Le disque, de devant jusque dans la fente.
    G(
      "lancement-ps3-fente",
      [
        G("lancement-ps3-disque", [
          E(50, 60, 14, 3.2, "#c7ced8"),
          E(47, 59.3, 8, 1.4, "#f4f6fa"),
          E(54, 60.8, 5, 1, "#b7a8ff"),
          E(50, 60, 2, 0.6, "#050509"),
        ]),
      ],
      "lancement-ps3-avant",
    ),
  ];
}

/* ── PlayStation 4, le premier modèle, couchée : deux plaques décalées, le
   dessus brillant sur un tiers et mat sur le reste, la barre de lumière
   dans la rainure qui les sépare, la fente du disque entre les plaques. Le
   disque entre par la fente ; la lumière bleue s'allume en façade, puis la
   barre s'éclaire d'un segment par joueur assis, à sa couleur, comme la
   barre de lumière d'une manette. ── */
function playstation4(places: readonly number[]): Forme[] {
  const brillant = "#2d313c";
  const mat = "#1d1f26";
  // La barre va de l'avant (46, 46) à l'arrière (60, 34) : un quart par place.
  const segment = (n: number): Forme[] => {
    const t0 = (n - 1) / 4 + 0.03;
    const t1 = n / 4 - 0.05;
    const pt = (t: number, dx: number): Point => [
      Math.round((46 + dx + 14 * t) * 2) / 2,
      Math.round((46 - 12 * t) * 2) / 2,
    ];
    return place("lancement-ps4-barre", n, places, "#2e3b57", (f) =>
      P([pt(t0, 0), pt(t0, 2.5), pt(t1, 2.5), pt(t1, 0)], f),
    );
  };
  return [
    ...ombre(66, 48),
    // Le dessus : un tiers brillant, avec ses reflets, le reste mat.
    P(
      [
        [20, 46],
        [34, 34],
        [60, 34],
        [46, 46],
      ],
      brillant,
    ),
    P(
      [
        [27, 44],
        [37, 36],
        [39, 36],
        [29, 44],
      ],
      "#4a5060",
    ),
    P(
      [
        [32, 44],
        [40, 37.5],
        [41, 37.5],
        [33, 44],
      ],
      "#3c414e",
    ),
    P(
      [
        [48, 46],
        [62, 34],
        [110, 34],
        [96, 46],
      ],
      mat,
    ),
    // La rainure, et la barre de lumière en quatre segments.
    P(
      [
        [46, 46],
        [60, 34],
        [62, 34],
        [48, 46],
      ],
      "#0b0c10",
    ),
    ...segment(1),
    ...segment(2),
    ...segment(3),
    ...segment(4),
    // Les flancs droits des deux plaques, et la rainure entre elles.
    P(
      [
        [96, 46],
        [110, 34],
        [112, 42],
        [98, 54],
      ],
      "#14151b",
    ),
    P(
      [
        [98, 54],
        [112, 42],
        [112, 44],
        [98, 56],
      ],
      "#050608",
    ),
    P(
      [
        [98, 56],
        [112, 44],
        [110, 49],
        [96, 61],
      ],
      "#101116",
    ),
    // Les façades : la plaque du haut penche vers l'avant, celle du bas
    // rentre ; entre elles, la fente et les deux ports USB.
    P(
      [
        [20, 46],
        [96, 46],
        [98, 54],
        [22, 54],
      ],
      mat,
    ),
    P(
      [
        [20, 46],
        [46, 46],
        [48, 54],
        [22, 54],
      ],
      "#262a34",
    ),
    R(20, 46, 76, 1, "#4a5062"),
    R(22, 54, 76, 2, "#050608"),
    R(28, 54, 44, 2, "#000000"),
    R(82, 55, 4, 1, "#4a5062"),
    R(88, 55, 4, 1, "#4a5062"),
    P(
      [
        [24, 56],
        [98, 56],
        [96, 61],
        [22, 61],
      ],
      "#17181e",
    ),
    R(24, 56, 74, 1, "#2a2d36"),
    // La lumière en façade : le bout de la barre, bleu à l'allumage.
    P(
      [
        [46, 47],
        [48, 47],
        [49.5, 53],
        [47.5, 53],
      ],
      "#0f1830",
    ),
    G("lancement-ps4-lumiere", [
      P(
        [
          [46, 47],
          [48, 47],
          [49.5, 53],
          [47.5, 53],
        ],
        "#3d8bff",
      ),
      R(46, 47, 2, 1, "#b9d6ff"),
    ]),
    // Le disque, de devant jusque dans la fente.
    G(
      "lancement-ps4-fente",
      [
        G("lancement-ps4-disque", [
          E(50, 59, 14, 3.2, "#c7ced8"),
          E(47, 58.3, 8, 1.4, "#f4f6fa"),
          E(54, 59.8, 5, 1, "#8fd0ff"),
          E(50, 59, 2, 0.6, "#050509"),
        ]),
      ],
      "lancement-ps4-avant",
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
    case "ps2":
      return playstation2(places);
    case "ps3":
      return playstation3(places);
    case "ps4":
      return playstation4(places);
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
    case "ps2":
      return [
        R(1, 2, 11, 1, "#2a2e3a"),
        R(3, 2, 1, 1, "#0c0d11"),
        R(6, 2, 1, 1, "#0c0d11"),
        R(9, 2, 1, 1, "#0c0d11"),
        R(0, 3, 11, 5, "#20232c"),
        R(0, 3, 11, 1, "#565d70"),
        R(1, 4, 7, 2, "#121419"),
        R(9, 4, 1, 1, "#5bd66a"),
        R(9, 5, 1, 1, "#3d7bff"),
        R(4, 6, 1, 2, "#0c0d11"),
        R(6, 6, 1, 2, "#0c0d11"),
        R(8, 6, 1, 2, "#0c0d11"),
        R(11, 2, 1, 5, "#14151b"),
      ];
    case "ps3":
      return [
        R(3, 2, 6, 1, "#3a3f4c"),
        R(4, 2, 2, 1, "#7a8194"),
        R(1, 3, 10, 1, "#262a34"),
        R(0, 4, 12, 5, "#1b1d24"),
        R(0, 4, 12, 1, "#565d70"),
        R(2, 6, 6, 1, "#020203"),
        R(10, 6, 1, 1, "#5bd66a"),
      ];
    case "ps4":
      return [
        R(1, 2, 4, 2, "#2d313c"),
        R(5, 2, 1, 2, "#3d8bff"),
        R(6, 2, 6, 2, "#1d1f26"),
        R(0, 4, 12, 2, "#1d1f26"),
        R(0, 4, 5, 2, "#262a34"),
        R(5, 4, 1, 2, "#3d8bff"),
        R(1, 6, 11, 1, "#050608"),
        R(1, 7, 10, 2, "#17181e"),
      ];
  }
}
