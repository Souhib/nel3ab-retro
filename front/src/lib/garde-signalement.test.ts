/** Le garde du signalement dit depuis quand un repère est parti, et pour
 * combien de temps encore les boutons restent désarmés. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { COMPLAIN_EVERY, GardeSignalement, SIGNALER_ANNULABLE_MS } from "./garde-signalement";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("depuis et reste", () => {
  it("à 12 s d'un repère : parti il y a 12 s, 8 s à attendre", () => {
    let t = 1000;
    const garde = new GardeSignalement(() => t);
    garde.tenir();
    t += 12_000;
    expect(garde.depuis()).toBe(12);
    expect(garde.reste()).toBe(8);
  });

  it("arrondit l'attente vers le haut : 0,4 s restante se dit 1 s, jamais 0", () => {
    let t = 0;
    const garde = new GardeSignalement(() => t);
    garde.tenir();
    t = COMPLAIN_EVERY - 400;
    expect(garde.tenu()).toBe(true);
    expect(garde.reste()).toBe(1);
  });

  it("jumeau : sans repère, ou à vingt secondes, rien n'est tenu ni compté", () => {
    let t = 0;
    const garde = new GardeSignalement(() => t);
    expect(garde.depuis()).toBeNull();
    expect(garde.reste()).toBe(0);
    garde.tenir();
    t = COMPLAIN_EVERY;
    expect(garde.tenu()).toBe(false);
    expect(garde.depuis()).toBeNull();
    expect(garde.reste()).toBe(0);
  });
});

describe("la demande annulable (29 novembre 2026)", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("part après SIGNALER_ANNULABLE_MS, une seule à la fois", () => {
    const garde = new GardeSignalement();
    const partir = vi.fn();
    expect(garde.demander(partir)).toBe(true);
    // Le jumeau : une seconde demande pendant l'attente est refusée.
    expect(garde.demander(partir)).toBe(false);
    expect(garde.enAttente()).toBe(true);
    expect(garde.resteAvantDepart()).toBe(4);
    vi.advanceTimersByTime(SIGNALER_ANNULABLE_MS - 1);
    expect(partir).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(partir).toHaveBeenCalledTimes(1);
    expect(garde.enAttente()).toBe(false);
    expect(garde.resteAvantDepart()).toBe(0);
  });

  it("annulée, elle ne part jamais ; sans demande, annuler ne fait rien", () => {
    const garde = new GardeSignalement();
    const partir = vi.fn();
    expect(garde.annuler()).toBe(false);
    garde.demander(partir);
    expect(garde.annuler()).toBe(true);
    vi.advanceTimersByTime(SIGNALER_ANNULABLE_MS * 5);
    expect(partir).not.toHaveBeenCalled();
    expect(garde.enAttente()).toBe(false);
  });

  it("refusée pendant que le garde tient, comme le salon le refuserait", () => {
    const garde = new GardeSignalement();
    garde.tenir();
    expect(garde.demander(vi.fn())).toBe(false);
    expect(garde.enAttente()).toBe(false);
    vi.advanceTimersByTime(COMPLAIN_EVERY + 10);
    // Le jumeau : le garde levé, la demande est acceptée.
    expect(garde.demander(vi.fn())).toBe(true);
  });

  it("prévient ses abonnés à la demande, au départ et à l'annulation", () => {
    const garde = new GardeSignalement();
    const vu = vi.fn();
    garde.abonner(vu);
    garde.demander(() => {});
    expect(vu).toHaveBeenCalledTimes(1);
    garde.annuler();
    expect(vu).toHaveBeenCalledTimes(2);
    garde.demander(() => {});
    vi.advanceTimersByTime(SIGNALER_ANNULABLE_MS);
    expect(vu).toHaveBeenCalledTimes(4);
  });
});
