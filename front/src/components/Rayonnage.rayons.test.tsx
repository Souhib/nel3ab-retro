/**
 * Aïn fait les rayons (ADR D58) : quand une fiche s'ouvre à côté des
 * rangées, le rayonnage demande la scène « rayons » à l'arbitre de la salle,
 * 1,2 s après, et pas plus d'une fois toutes les 20 s.
 */
import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Game } from "../client";
import type { FicheDeLigne } from "../lib/menu";
import type { Arbitre } from "../lib/scenes-salle";
import { ContexteArbitre } from "./Cadre";
import { RAYONS_APRES_MS, RAYONS_INTERVALLE_MS, Rayonnage } from "./Rayonnage";

const BANC: Game[] = [
  { index: 0, key: "mp4.iso", name: "Mario Party 4", console: "gc" },
  { index: 1, key: "mkw.rvz", name: "Mario Kart Wii", console: "wii" },
];
const ficheDe = (): FicheDeLigne => ({
  consequence: "",
  agir: "Lancer",
  annuler: "Revenir",
  choix: [{ id: "neuve", label: "nouvelle partie" }],
  onAgir: () => {},
});
const cartouche = (i: number) => document.querySelector<HTMLElement>(`[data-jeu="${i}"]`)!;

function monter(cote: boolean) {
  const demander = vi.fn<Arbitre["demander"]>(() => ({}) as ReturnType<Arbitre["demander"]>);
  const arbitre: Arbitre = { demander, couper: vi.fn(), enCours: () => null };
  render(
    <ContexteArbitre.Provider value={arbitre}>
      <Rayonnage library={BANC} ficheDe={ficheDe} focusEntree={false} cote={cote} />
    </ContexteArbitre.Provider>,
  );
  const demandes = () => demander.mock.calls.map(([d]) => d.scene);
  return { demandes };
}

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("Aïn fait les rayons", () => {
  it("vient 1,2 s après l'ouverture d'une fiche à côté des rangées, sur le plateau, par menus", () => {
    const { demandes } = monter(true);
    act(() => cartouche(0).click());
    act(() => vi.advanceTimersByTime(RAYONS_APRES_MS - 1));
    expect(demandes()).toEqual([]);
    act(() => vi.advanceTimersByTime(1));
    expect(demandes()).toEqual(["rayons"]);
  });

  it("pas plus d'une fois par intervalle, puis de nouveau", () => {
    const { demandes } = monter(true);
    act(() => cartouche(0).click());
    act(() => vi.advanceTimersByTime(RAYONS_APRES_MS));
    act(() => cartouche(1).click());
    act(() => vi.advanceTimersByTime(RAYONS_APRES_MS));
    expect(demandes()).toEqual(["rayons"]);
    act(() => vi.advanceTimersByTime(RAYONS_INTERVALLE_MS));
    act(() => cartouche(0).click());
    act(() => vi.advanceTimersByTime(RAYONS_APRES_MS));
    expect(demandes()).toEqual(["rayons", "rayons"]);
  });

  it("jumeaux : rien quand la fiche se ferme avant, ni quand elle prend la place des rangées", () => {
    const { demandes } = monter(true);
    act(() => cartouche(0).click());
    act(() => vi.advanceTimersByTime(RAYONS_APRES_MS / 2));
    // Échap ferme la fiche : la cartouche n'est plus choisie.
    act(() => {
      cartouche(0).dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    });
    act(() => vi.advanceTimersByTime(RAYONS_APRES_MS));
    expect(demandes()).toEqual([]);
  });

  it("au téléphone, la fiche prend la place des rangées : Aïn ne vient pas", () => {
    const { demandes } = monter(false);
    act(() => cartouche(0).click());
    act(() => vi.advanceTimersByTime(RAYONS_APRES_MS * 3));
    expect(demandes()).toEqual([]);
  });
});
