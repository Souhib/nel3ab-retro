/**
 * La vibration que la salle envoie, jouée ou non selon cet appareil
 * (30 novembre 2026). Par la vraie boucle d'entrée et une socket simulée :
 * la secousse arrive comme le worker l'envoie, deux octets.
 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { InputStream } from "./input";

const sockets: FakeSocket[] = [];
class FakeSocket {
  static OPEN = 1;
  readyState = 1;
  onmessage = (_event: { data: ArrayBuffer | string }) => {};
  onclose: (() => void) | null = null;
  readonly url: string;
  constructor(url: string) {
    this.url = url;
    sockets.push(this);
  }
  send() {}
  close() {}
  room(port: number) {
    this.onmessage({ data: new Uint8Array([4, port, 1, 0, 1, 0, 0, 0, 0]).buffer });
  }
  shake(port: number, level: number) {
    this.onmessage({ data: new Uint8Array([port, level]).buffer });
  }
}

let stream: InputStream;
const playEffect = vi.fn(() => Promise.resolve("complete"));
const reset = vi.fn(() => Promise.resolve("complete"));
const vibrate = vi.fn(() => true);

function demarrer(manette: boolean) {
  const pad = {
    id: "Manette (STANDARD GAMEPAD Vendor: 045e Product: 0b13)",
    index: 0,
    connected: true,
    mapping: "standard",
    axes: [0, 0, 0, 0],
    buttons: Array.from({ length: 17 }, () => ({ pressed: false, touched: false, value: 0 })),
    timestamp: 0,
    vibrationActuator: { playEffect, reset },
  };
  vi.stubGlobal("navigator", { getGamepads: () => (manette ? [pad] : []), vibrate });
  stream = new InputStream(
    (path) => path,
    () => {},
    () => {},
  );
  stream.start();
  sockets[0].room(1);
}

beforeEach(() => {
  localStorage.clear();
  vi.useFakeTimers();
  vi.stubGlobal("WebSocket", FakeSocket);
  vi.stubGlobal("requestAnimationFrame", () => 1);
  vi.stubGlobal("cancelAnimationFrame", () => {});
  sockets.length = 0;
  playEffect.mockClear();
  reset.mockClear();
  vibrate.mockClear();
});
afterEach(() => {
  stream.stop();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("une manette vibre quand la salle le demande, par défaut", () => {
  demarrer(true);
  sockets[0].shake(1, 128);
  expect(playEffect).toHaveBeenCalledTimes(1);
  expect(stream.shakesFelt()).toBe(1);
});

it("coupée, la vibration qui tourne s'arrête et la suivante ne se joue pas", () => {
  demarrer(true);
  sockets[0].shake(1, 128);
  stream.setVibration(false);
  expect(reset).toHaveBeenCalled();
  playEffect.mockClear();
  sockets[0].shake(1, 255);
  sockets[0].shake(1, 0);
  sockets[0].shake(1, 200);
  expect(playEffect).not.toHaveBeenCalled();
  // Arrivées quand même : le compteur des pilotes dit ce que la salle a envoyé.
  expect(stream.shakesFelt()).toBe(4);
});

it("permise de nouveau, elle rejoue", () => {
  demarrer(true);
  stream.setVibration(false);
  stream.setVibration(true);
  sockets[0].shake(1, 128);
  expect(playEffect).toHaveBeenCalledTimes(1);
});

it("sur un téléphone, coupée, il ne vibre pas non plus", () => {
  demarrer(false);
  sockets[0].shake(1, 128);
  expect(vibrate).toHaveBeenLastCalledWith(60);
  stream.setVibration(false);
  expect(vibrate).toHaveBeenLastCalledWith(0);
  vibrate.mockClear();
  sockets[0].shake(1, 255);
  expect(vibrate).not.toHaveBeenCalled();
});
