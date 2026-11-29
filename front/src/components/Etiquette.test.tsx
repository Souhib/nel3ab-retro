import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Etiquette } from "./Etiquette";

describe("l'étiquette tapée", () => {
  it("écrit le nom, ses initiales, et la couleur de sa place", () => {
    const { container } = render(<Etiquette nom="Lina" place={3} />);
    const etiquette = container.querySelector<HTMLElement>(".n3-etiquette")!;
    expect(etiquette.querySelector(".rt-nom-plein")?.textContent).toBe("Lina");
    expect(etiquette.querySelector(".rt-initiales")?.textContent).toBe("LIN");
    expect(etiquette.style.getPropertyValue("--etiquette-encre")).toBe("var(--p3-encre)");
    expect(etiquette.dataset.place).toBe("3");
  });

  it("garde le nom entier pour le lecteur d'écran, effet allumé ou non", () => {
    // Les deux textes visibles sont cachés au lecteur d'écran : la feuille en
    // montre un selon l'effet, et le nom entier reste dans le texte caché.
    const { container } = render(<Etiquette nom="Jean-Pierre" place={1} />);
    expect(container.querySelector(".sr-only")?.textContent).toBe("Jean-Pierre");
    for (const visible of container.querySelectorAll(".rt-nom-plein, .rt-initiales")) {
      expect(visible.getAttribute("aria-hidden")).toBe("true");
    }
  });

  it("prend les initiales de la salle quand elles sont données", () => {
    const { container } = render(<Etiquette nom="Lina" place={1} lettres="LI1" />);
    expect(container.querySelector(".rt-initiales")?.textContent).toBe("LI1");
  });

  it("n'a pas de couleur de joueur sans place", () => {
    const { container } = render(<Etiquette nom="Sami" />);
    const etiquette = container.querySelector<HTMLElement>(".n3-etiquette")!;
    expect(etiquette.getAttribute("style")).toBeNull();
    expect(etiquette.dataset.place).toBeUndefined();
  });
});

describe("sur une place, le pseudo en entier (ADR D58)", () => {
  it("n'écrit que le nom entier : ni initiales, ni `rt-nom-plein` que l'effet cache", () => {
    const { container } = render(
      <Etiquette nom="Maximilien_Duchateau" place={4} lettres="MAX" entier />,
    );
    const etiquette = container.querySelector<HTMLElement>(".n3-etiquette")!;
    expect(etiquette.classList.contains("n3-etiquette-entiere")).toBe(true);
    expect(container.querySelector(".rt-initiales")).toBeNull();
    expect(container.querySelector(".rt-nom-plein")).toBeNull();
    expect(container.querySelector(".n3-etiquette-nom")?.textContent).toBe("Maximilien_Duchateau");
    expect(container.querySelector(".sr-only")?.textContent).toBe("Maximilien_Duchateau");
  });

  it("compte les signes du nom pour sa police, pas les unités UTF-16", () => {
    // « Zoé » : trois signes. Un emoji en dehors du plan de base en fait un,
    // et deux unités UTF-16 : `length` dirait 5 pour « Zoé🎮 ».
    const { container } = render(<Etiquette nom="Zoé🎮" place={2} entier />);
    const etiquette = container.querySelector<HTMLElement>(".n3-etiquette")!;
    expect(etiquette.style.getPropertyValue("--lettres")).toBe("4");
    expect(etiquette.style.getPropertyValue("--etiquette-encre")).toBe("var(--p2-encre)");
  });

  it("hors d'une place, l'étiquette garde ses initiales et ne pose pas `--lettres`", () => {
    const { container } = render(<Etiquette nom="Maximilien" place={1} />);
    const etiquette = container.querySelector<HTMLElement>(".n3-etiquette")!;
    expect(etiquette.classList.contains("n3-etiquette-entiere")).toBe(false);
    expect(etiquette.style.getPropertyValue("--lettres")).toBe("");
    expect(container.querySelector(".rt-initiales")?.textContent).toBe("MAX");
    expect(container.querySelector(".rt-nom-plein")?.textContent).toBe("Maximilien");
  });
});

describe("ailleurs, le nom à la ligne plutôt que coupé (29 novembre 2026)", () => {
  it("n'écrit que le nom entier, sans initiales ni `rt-nom-plein`, sans `--lettres`", () => {
    const { container } = render(<Etiquette nom="Maximilien_Duchateau" aLaLigne />);
    const etiquette = container.querySelector(".n3-etiquette") as HTMLElement;
    expect(etiquette.classList.contains("n3-etiquette-a-la-ligne")).toBe(true);
    expect(etiquette.classList.contains("n3-etiquette-entiere")).toBe(false);
    expect(container.querySelector(".rt-initiales")).toBeNull();
    expect(container.querySelector(".rt-nom-plein")).toBeNull();
    expect(container.querySelector(".n3-etiquette-nom")?.textContent).toBe("Maximilien_Duchateau");
    expect(etiquette.style.getPropertyValue("--lettres")).toBe("");
  });

  it("jumeau : sans le mode, l'étiquette garde ses initiales et sa ligne", () => {
    const { container } = render(<Etiquette nom="Maximilien_Duchateau" />);
    expect(container.querySelector(".n3-etiquette-a-la-ligne")).toBeNull();
    expect(container.querySelector(".rt-initiales")).not.toBeNull();
    expect(container.querySelector(".rt-nom-plein")).not.toBeNull();
  });

  it("sur une place, `entier` l'emporte : une seule des deux classes", () => {
    const { container } = render(<Etiquette nom="Lina" place={2} entier aLaLigne />);
    expect(container.querySelector(".n3-etiquette-entiere")).not.toBeNull();
    expect(container.querySelector(".n3-etiquette-a-la-ligne")).toBeNull();
  });
});
