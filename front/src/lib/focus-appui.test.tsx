/**
 * Un appui ne fait pas rendre la salle deux fois pour rien (28 novembre 2026).
 *
 * `salle-telephone` (clic-court) voyait une tâche de 51 à 91 ms à chaque clic
 * sur une place libre, processeur ralenti quatre fois, sur la page en service
 * comme sur la branche. Un profil de la page construite a dit pourquoi :
 * l'appui donnait le focus au bouton, `useFocusJeu` posait « le clavier ne
 * joue plus » et faisait rendre toute la salle ; le clic rendait le focus à la
 * zone de jeu, et un second rendu remettait l'état d'avant. Pendant un appui,
 * le focus se relit maintenant une fois, derrière le clic.
 */
import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { REND_LE_JEU, ZONE_JEU, useFocusJeu } from "./focus-jeu";

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
  document.body.innerHTML = "";
});

/** La zone de jeu, une prise qui rend le clavier au jeu, et un bouton qui
 * ouvre quelque chose ; `rendus` compte les rendus du composant. */
function salle() {
  const vu = { rendus: 0, auJeu: true };
  function Salle() {
    const { zone, auJeu } = useFocusJeu({ menu: false, playing: true, enPartie: true });
    vu.rendus += 1;
    vu.auJeu = auJeu;
    return (
      <main>
        <div ref={zone} {...{ [ZONE_JEU]: "" }} tabIndex={0} id="zone" />
        <button type="button" id="prise" {...{ [REND_LE_JEU]: "" }}>
          4P
        </button>
        <button type="button" id="menu">
          menu
        </button>
      </main>
    );
  }
  render(<Salle />);
  act(() => vi.runAllTimers());
  const $ = (id: string) => document.getElementById(id)!;
  return { vu, $ };
}

/** Ce que fait un navigateur à un clic de souris : l'appui donne le focus au
 * bouton, puis `pointerup`, puis `click` dans la même tâche. */
function cliquer(bouton: HTMLElement) {
  act(() => {
    bouton.dispatchEvent(new Event("pointerdown", { bubbles: true }));
    bouton.focus();
    bouton.dispatchEvent(new Event("pointerup", { bubbles: true }));
    bouton.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 }));
  });
  act(() => vi.runAllTimers());
}

it("ne rend rien pour un clic sur une prise, qui rend le clavier au jeu", () => {
  const { vu, $ } = salle();
  // La précondition : le focus est au jeu, comme à l'entrée de la salle.
  expect(document.activeElement, "précondition: le focus doit être au jeu").toBe($("zone"));
  const avant = vu.rendus;
  cliquer($("prise"));
  expect(document.activeElement).toBe($("zone"));
  expect(vu.auJeu).toBe(true);
  expect(vu.rendus - avant, "un clic sur une prise fait rendre la salle").toBe(0);
});

// Les jumeaux : le focus se suit toujours hors d'un appui, et un clic qui le
// garde sur la page le dit, une fois.
it("suit encore le focus posé au clavier", () => {
  const { vu, $ } = salle();
  act(() => $("menu").focus());
  expect(vu.auJeu).toBe(false);
  act(() => $("zone").focus());
  expect(vu.auJeu).toBe(true);
});

it("dit une fois que le clavier ne joue plus après un clic qui garde le focus", () => {
  const { vu, $ } = salle();
  const avant = vu.rendus;
  cliquer($("menu"));
  expect(document.activeElement).toBe($("menu"));
  expect(vu.auJeu).toBe(false);
  expect(vu.rendus - avant).toBe(1);
});

it("relit le focus quand la fenêtre perd la main en plein appui", () => {
  const { vu, $ } = salle();
  act(() => {
    $("menu").dispatchEvent(new Event("pointerdown", { bubbles: true }));
    $("menu").focus();
    window.dispatchEvent(new FocusEvent("blur"));
  });
  act(() => vi.runAllTimers());
  expect(vu.auJeu).toBe(false);
});
