/**
 * La fiche d'une décision, partagée par le menu et le rayonnage : qui ne
 * choisit pas la lit sans bouton qui agit (B8), et ses identifiants suivent
 * sa base.
 */
import { fireEvent, render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { FicheDeLigne } from "../../lib/menu";
import { Fiche } from "./Fiche";

const fiche = (plus: Partial<FicheDeLigne> = {}): FicheDeLigne => ({
  consequence: "Kart des Ruelles s'arrête pour les 4 joueurs.",
  agir: "Lancer",
  annuler: "Revenir à la liste",
  choix: [
    { id: "neuve", label: "nouvelle partie" },
    { id: "mienne", label: "ma sauvegarde" },
  ],
  suite: "Le jeu part tout de suite.",
  onAgir: vi.fn(),
  ...plus,
});

describe("Fiche", () => {
  it("qui choisit : la barre [data-lancer], « Lancer » sur le choix coché, et ce qui suit", () => {
    const f = fiche();
    const { container } = render(
      <Fiche
        titre="Tennis Lunaire"
        fiche={f}
        coche="mienne"
        onCocher={() => {}}
        onRevenir={() => {}}
      />,
    );
    expect(container.querySelector("[data-lancer]")).not.toBeNull();
    expect(container.textContent).toContain("Le jeu part tout de suite.");
    fireEvent.click(document.getElementById("ficheAgir")!);
    expect(f.onAgir).toHaveBeenCalledWith("mienne");
  });

  it("qui ne choisit pas : la phrase de qui choisit, aucun bouton qui agit, des choix grisés", () => {
    const f = fiche({ refus: "Lina choisit le jeu et la sauvegarde." });
    const { container } = render(
      <Fiche
        titre="Tennis Lunaire"
        fiche={f}
        coche="neuve"
        onCocher={() => {}}
        onRevenir={() => {}}
      />,
    );
    expect(container.querySelector("[data-lancer]")).toBeNull();
    expect(document.getElementById("ficheAgir")).toBeNull();
    expect(container.textContent).toContain("Lina choisit le jeu et la sauvegarde.");
    expect(container.textContent).not.toContain("Kart des Ruelles");
    expect(container.textContent).not.toContain("tout de suite");
    expect((document.getElementById("ficheChoix") as HTMLFieldSetElement).disabled).toBe(true);
    // « Revenir » reste : la fiche se ferme comme elle s'ouvre.
    expect(document.getElementById("ficheRevenir")).not.toBeNull();
  });

  it("préfixe ses identifiants par sa base, pour tenir à côté de celle du menu", () => {
    render(
      <>
        <Fiche titre="A" fiche={fiche()} coche="neuve" onCocher={() => {}} onRevenir={() => {}} />
        <Fiche
          titre="B"
          base="ficheJeu"
          fiche={fiche()}
          coche="neuve"
          onCocher={() => {}}
          onRevenir={() => {}}
        />
      </>,
    );
    for (const id of [
      "fiche",
      "ficheJeu",
      "ficheAgir",
      "ficheJeuAgir",
      "fiche-neuve",
      "ficheJeu-neuve",
    ])
      expect(document.querySelectorAll(`#${id}`), id).toHaveLength(1);
    // Deux groupes de radios distincts : cocher l'un ne décoche pas l'autre.
    const noms = [...document.querySelectorAll<HTMLInputElement>("input[type=radio]")].map(
      (r) => r.name,
    );
    expect(new Set(noms)).toEqual(new Set(["fiche-choix", "ficheJeu-choix"]));
  });

  it("occupée : choix et « Lancer » grisés tant que les sauvegardes se lisent", () => {
    render(
      <Fiche
        titre="Tennis Lunaire"
        fiche={fiche({ occupe: true })}
        coche="neuve"
        onCocher={() => {}}
        onRevenir={() => {}}
      />,
    );
    expect((document.getElementById("ficheAgir") as HTMLButtonElement).disabled).toBe(true);
    expect((document.getElementById("ficheChoix") as HTMLFieldSetElement).disabled).toBe(true);
  });

  it("le jumeau : une fiche prête laisse agir et choisir", () => {
    render(
      <Fiche titre="T" fiche={fiche()} coche="neuve" onCocher={() => {}} onRevenir={() => {}} />,
    );
    expect((document.getElementById("ficheAgir") as HTMLButtonElement).disabled).toBe(false);
    expect((document.getElementById("ficheChoix") as HTMLFieldSetElement).disabled).toBe(false);
  });

  it("un choix grisé se voit, ne se coche pas, et son nom dit pourquoi (ADR D83)", () => {
    const onCocher = vi.fn();
    const f = fiche({
      choix: [
        { id: "neuve", label: "nouvelle partie" },
        {
          id: "mienne",
          label: "ma sauvegarde",
          hint: "pas encore de sauvegarde de ce jeu",
          disabled: true,
        },
      ],
    });
    render(<Fiche titre="T" fiche={f} coche="mienne" onCocher={onCocher} onRevenir={() => {}} />);
    const mienne = document.getElementById("fiche-mienne") as HTMLInputElement;
    expect(mienne.disabled).toBe(true);
    // Coché par erreur, il ne se montre pas coché : rien ne part sur lui.
    expect(mienne.checked).toBe(false);
    expect(mienne.closest("label")?.hasAttribute("data-indisponible")).toBe(true);
    // Ce qu'un lecteur d'écran lit : le nom ET la raison, portés par le label.
    expect(mienne.closest("label")?.textContent).toBe(
      "ma sauvegardepas encore de sauvegarde de ce jeu",
    );
    fireEvent.click(mienne.closest("label")!);
    expect(onCocher).not.toHaveBeenCalled();
    // Le jumeau : le choix voisin se coche, n'est pas marqué, et c'est lui
    // qui part. Coché à la place du grisé depuis le 8 décembre 2026
    // (`choixCoche`) : avant, rien n'était coché et « Lancer » ne lançait
    // rien.
    const neuve = document.getElementById("fiche-neuve") as HTMLInputElement;
    expect(neuve.disabled).toBe(false);
    expect(neuve.checked).toBe(true);
    expect(neuve.closest("label")?.hasAttribute("data-indisponible")).toBe(false);
    fireEvent.click(document.getElementById("ficheAgir")!);
    expect(f.onAgir).toHaveBeenCalledWith("neuve");
  });

  it("dit sous ses choix ce qu'elle ne propose pas, et le relie au groupe", () => {
    render(
      <Fiche
        titre="T"
        fiche={fiche({ note: "La liste ne répond pas." })}
        coche="neuve"
        onCocher={() => {}}
        onRevenir={() => {}}
      />,
    );
    const note = document.getElementById("ficheNote");
    expect(note?.textContent).toBe("La liste ne répond pas.");
    expect(document.getElementById("ficheChoix")?.getAttribute("aria-describedby")).toBe(
      "ficheNote",
    );
  });

  it("le jumeau : sans note, ni paragraphe ni description", () => {
    render(
      <Fiche titre="T" fiche={fiche()} coche="neuve" onCocher={() => {}} onRevenir={() => {}} />,
    );
    expect(document.getElementById("ficheNote")).toBeNull();
    expect(document.getElementById("ficheChoix")?.hasAttribute("aria-describedby")).toBe(false);
  });
});
