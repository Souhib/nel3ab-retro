import { beforeEach, describe, expect, it } from "vitest";
import {
  CLE_DE_LA_COQUE,
  THEMES,
  applyTheme,
  rememberIndicateurs,
  rememberTheme,
  storedIndicateurs,
  oublierManetteSeule,
  showsTouchPad,
  storedTheme,
  storedTouch,
  oublierLaCoque,
} from "./theme";

describe("la forme du menu, retirée (M1)", () => {
  beforeEach(() => localStorage.clear());

  it("efface la clé de la forme au démarrage", () => {
    localStorage.setItem(CLE_DE_LA_COQUE, "wii");
    oublierLaCoque();
    expect(localStorage.getItem("nel3ab:shell")).toBeNull();
  });

  // Le jumeau : un stockage qui refuse ne casse pas le démarrage, et les
  // autres réglages restent.
  it("ne lève rien quand le stockage refuse, et ne touche pas aux autres clés", () => {
    const refuse = {
      removeItem: () => {
        throw new DOMException("refusé", "SecurityError");
      },
    };
    expect(() => oublierLaCoque(refuse)).not.toThrow();
    localStorage.setItem("nel3ab:theme", "nuit");
    oublierLaCoque();
    expect(localStorage.getItem("nel3ab:theme")).toBe("nuit");
  });
});

describe("le choix retenu", () => {
  beforeEach(() => localStorage.clear());

  it("retient le choix des indicateurs de la salle", () => {
    expect(storedIndicateurs()).toBe(false);
    rememberIndicateurs(true);
    expect(storedIndicateurs()).toBe(true);
    rememberIndicateurs(false);
    expect(storedIndicateurs()).toBe(false);
  });

  it("applique la même règle aux ambiances", () => {
    localStorage.setItem("nel3ab:theme", "une ambiance qui n'existe pas");
    expect(THEMES.some((choice) => choice.id === storedTheme())).toBe(true);
  });
});

describe("les deux régies, et le système", () => {
  beforeEach(() => localStorage.clear());

  it("suit l'appareil quand rien n'a été choisi", () => {
    // Une personne en mode clair sur son téléphone recevait une page noire:
    // le défaut était « instrument sombre », quoi que dise le système.
    expect(storedTheme()).toBe("auto");
  });

  it("propose exactement trois choix: l'appareil, la nuit, le jour", () => {
    expect(THEMES.map((choice) => choice.id)).toEqual(["auto", "nuit", "jour"]);
  });

  it("garde un choix déjà fait dans l'ancien vocabulaire, du bon côté", () => {
    // Le cas réel: sept ambiances ont existé jusqu'au 22 novembre 2026, et
    // chaque navigateur garde la sienne. Quelqu'un qui avait choisi un fond
    // clair le retrouve clair, quelqu'un qui avait choisi un fond sombre le
    // retrouve sombre: un choix fait n'est pas effacé par une mise à jour.
    const sombres = ["instrument-sombre", "phosphore", "ambre"];
    const clairs = ["instrument-clair", "indigo", "famicom", "gameboy"];
    for (const ancien of sombres) {
      localStorage.setItem("nel3ab:theme", ancien);
      expect(storedTheme(), ancien).toBe("nuit");
    }
    for (const ancien of clairs) {
      localStorage.setItem("nel3ab:theme", ancien);
      expect(storedTheme(), ancien).toBe("jour");
    }
  });

  it("rend le choix tel quel quand il est déjà dans le nouveau vocabulaire", () => {
    for (const id of ["auto", "nuit", "jour"] as const) {
      rememberTheme(id);
      expect(storedTheme()).toBe(id);
    }
  });

  it("retombe sur l'appareil, et non sur la nuit, devant n'importe quoi d'autre", () => {
    // Le jumeau négatif de la table ci-dessus: une valeur inconnue ne doit pas
    // être prise pour un ancien thème sombre.
    for (const bricole of ["", "INSTRUMENT-CLAIR", "clair", "dark", "nuit "]) {
      localStorage.setItem("nel3ab:theme", bricole);
      expect(storedTheme(), JSON.stringify(bricole)).toBe("auto");
    }
  });

  it("pose le choix sur <html>, où la feuille le lit avant le premier rendu", () => {
    applyTheme("jour");
    expect(document.documentElement.dataset.theme).toBe("jour");
    applyTheme("auto");
    expect(document.documentElement.dataset.theme).toBe("auto");
  });
});

describe("la manette à l'écran", () => {
  it("suit l'appareil quand on ne lui a rien dit", () => {
    expect(showsTouchPad("auto", true)).toBe(true);
    expect(showsTouchPad("auto", false)).toBe(false);
  });

  it("obéit à un choix explicite, contre l'appareil", () => {
    // La détection se trompe des deux côtés: un portable tactile n'en veut pas,
    // une tablette avec un clavier peut en vouloir une.
    expect(showsTouchPad("off", true)).toBe(false);
    expect(showsTouchPad("on", false)).toBe(true);
  });

  it("s'efface en automatique devant une vraie manette, et revient sans elle", () => {
    // Au téléphone, une vraie manette branchée rend l'image entière
    // (en-jeu-manette.4) ; débranchée, les touches reviennent d'elles-mêmes.
    expect(showsTouchPad("auto", true, true)).toBe(false);
    expect(showsTouchPad("auto", true, false)).toBe(true);
    // Un choix explicite tient, manette ou pas.
    expect(showsTouchPad("on", true, true)).toBe(true);
    expect(showsTouchPad("off", true, false)).toBe(false);
  });

  it("retombe sur l'automatique devant une valeur inconnue", () => {
    localStorage.setItem("nel3ab:touchpad", "peut-être");
    expect(storedTouch()).toBe("auto");
    localStorage.removeItem("nel3ab:touchpad");
  });
});

describe("la manette seule, retirée le 27 novembre 2026", () => {
  it("efface la clé qu'un appareil avait posée", () => {
    localStorage.setItem("nel3ab:padonly", "oui");
    oublierManetteSeule();
    expect(localStorage.getItem("nel3ab:padonly")).toBeNull();
  });

  it("le jumeau : laisse les autres réglages de l'appareil", () => {
    localStorage.setItem("nel3ab:touchpad", "on");
    localStorage.setItem("nel3ab:padonly", "non");
    oublierManetteSeule();
    expect(localStorage.getItem("nel3ab:touchpad")).toBe("on");
    localStorage.removeItem("nel3ab:touchpad");
  });
});
