/**
 * Le volume de l'appareil, partagé entre ses onglets (29 novembre 2026) : un
 * geste dans un onglet arrive dans les autres, jamais dans le sien, et rien
 * d'autre qu'un volume ne passe.
 */
import { afterEach, describe, expect, it } from "vitest";
import {
  CANAL_DU_VOLUME,
  ouvrirCanalDuVolume,
  volumeRecu,
  type CanalDuVolume,
} from "./volume-partage";

describe("volumeRecu", () => {
  it("lit un volume de 0 à 1", () => {
    expect(volumeRecu({ volume: 0 })).toBe(0);
    expect(volumeRecu({ volume: 0.35 })).toBe(0.35);
    expect(volumeRecu({ volume: 1 })).toBe(1);
  });
  it("refuse ce qui n'en est pas un", () => {
    for (const faux of [
      null,
      undefined,
      0.5,
      "0",
      {},
      { volume: "0" },
      { volume: -0.01 },
      { volume: 1.01 },
      { volume: Number.NaN },
      { volume: Number.POSITIVE_INFINITY },
    ])
      expect(volumeRecu(faux), JSON.stringify(faux)).toBeNull();
  });
});

describe("le canal du volume, entre deux onglets", () => {
  const ouverts: CanalDuVolume[] = [];
  afterEach(() => {
    for (const c of ouverts.splice(0)) c.fermer();
  });
  /** Attend que le canal ait livré : les messages partent après la tâche. */
  const livre = () => new Promise((fin) => setTimeout(fin, 50));

  it("un geste dans un onglet arrive dans l'autre, et pas dans le sien", async () => {
    // Le vrai canal du moteur : celui que la page ouvre.
    expect(typeof globalThis.BroadcastChannel).toBe("function");
    const ici: number[] = [];
    const labas: number[] = [];
    const a = ouvrirCanalDuVolume((v) => ici.push(v));
    const b = ouvrirCanalDuVolume((v) => labas.push(v));
    ouverts.push(a, b);
    a.dire(0);
    await livre();
    expect(labas).toEqual([0]);
    expect(ici).toEqual([]);
    b.dire(0.4);
    await livre();
    expect(ici).toEqual([0.4]);
    expect(labas).toEqual([0]);
  });

  it("un message étranger sur le même canal ne change rien", async () => {
    const recus: number[] = [];
    ouverts.push(ouvrirCanalDuVolume((v) => recus.push(v)));
    const autre = new BroadcastChannel(CANAL_DU_VOLUME);
    autre.postMessage({ volume: "fort" });
    autre.postMessage({ niveau: 0 });
    autre.postMessage({ volume: 0.1 });
    await livre();
    autre.close();
    expect(recus).toEqual([0.1]);
  });

  it("fermé, il ne reçoit plus", async () => {
    const recus: number[] = [];
    const a = ouvrirCanalDuVolume(() => {});
    const b = ouvrirCanalDuVolume((v) => recus.push(v));
    ouverts.push(a);
    b.fermer();
    a.dire(0);
    await livre();
    expect(recus).toEqual([]);
  });

  it("sans BroadcastChannel, chaque onglet garde son volume sans erreur", () => {
    const c = ouvrirCanalDuVolume(() => {}, undefined);
    expect(() => c.dire(0)).not.toThrow();
    expect(() => c.fermer()).not.toThrow();
  });
});
