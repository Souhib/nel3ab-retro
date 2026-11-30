import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { retenirVibration, vibrationPermise } from "./vibration";

beforeEach(() => localStorage.clear());
afterEach(() => vi.restoreAllMocks());

it("est permise sur un appareil qui n'a rien choisi", () => {
  expect(vibrationPermise()).toBe(true);
});

it("reste coupée d'une visite à l'autre, et revient quand on la permet", () => {
  retenirVibration(false);
  expect(localStorage.getItem("nel3ab:vibration")).toBe("non");
  expect(vibrationPermise()).toBe(false);
  retenirVibration(true);
  expect(vibrationPermise()).toBe(true);
});

it("un stockage refusé laisse jouer avec la vibration, sans exception", () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
    throw new Error("refusé");
  });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("refusé");
  });
  expect(() => retenirVibration(false)).not.toThrow();
  expect(vibrationPermise()).toBe(true);
});
