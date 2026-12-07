// Le choix des étapes de la porte (`porte.mjs`, ADR D82), sous `node --test`.
// Lancé par `just outils-test`, donc par `check` et la CI.
//
// Chaque choix a son jumeau : ce que `--porte` lance, `--hors-porte` ne le
// lance pas, et une étape « mesure » n'entre ni dans l'un ni dans l'autre.
// Les refus portent sur la table elle-même : une étape sans sorte, une sorte
// sans étape, une sorte inconnue.
import assert from "node:assert/strict";
import { mock, test } from "node:test";
import { etapesChoisies, SORTES } from "./porte.mjs";

// `--porte` écrit une ligne de compte ; dans la porte, elle se mêlerait à la
// sortie d'`outils-test`. Les essais qui la lisent la mettent sous leur
// propre écoute.
mock.method(console, "log", () => {});

const NOMS = ["bureau-1", "tenu-1", "ain-1", "partout-1", "mesure-1", "bureau-2"];
const TABLE = {
  "bureau-1": "bureau",
  "tenu-1": "tenu",
  "ain-1": "ain",
  "partout-1": "partout",
  "mesure-1": "mesure",
  "bureau-2": "bureau",
};

test("la porte lance le bureau et « partout », dans l'ordre du pilote", () => {
  assert.deepEqual(etapesChoisies(NOMS, TABLE, ["--porte"]), ["bureau-1", "partout-1", "bureau-2"]);
});

test("hors de la porte : le téléphone et Aïn, jamais la mesure", () => {
  assert.deepEqual(etapesChoisies(NOMS, TABLE, ["--hors-porte"]), ["tenu-1", "ain-1"]);
});

test("la porte et le hors-porte se partagent tout, sauf la mesure", () => {
  const porte = etapesChoisies(NOMS, TABLE, ["--porte"]);
  const hors = etapesChoisies(NOMS, TABLE, ["--hors-porte"]);
  assert.equal(
    porte.some((nom) => hors.includes(nom)),
    false,
  );
  assert.deepEqual([...porte, ...hors].sort(), NOMS.filter((nom) => nom !== "mesure-1").sort());
});

test("sans option, tout comme avant, sauf la mesure", () => {
  assert.deepEqual(etapesChoisies(NOMS, TABLE, []), NOMS.filter((nom) => nom !== "mesure-1"));
});

test("--etapes lance celles-là, mesure comprise, quelle que soit leur sorte", () => {
  assert.deepEqual(etapesChoisies(NOMS, TABLE, ["--etapes", "mesure-1,tenu-1"]), ["mesure-1", "tenu-1"]);
});

test("--etapes refuse une étape inconnue", () => {
  assert.throws(() => etapesChoisies(NOMS, TABLE, ["--etapes", "bureau-1,absente"]), /étape inconnue : absente/);
});

test("une étape sans sorte arrête le pilote, même sans --porte", () => {
  assert.throws(() => etapesChoisies([...NOMS, "nouvelle"], TABLE, []), /l'étape nouvelle n'a pas de sorte/);
});

test("une sorte qui nomme une étape disparue arrête le pilote", () => {
  assert.throws(
    () => etapesChoisies(NOMS.slice(1), TABLE, ["--porte"]),
    /la sorte de bureau-1 nomme une étape qui n'existe pas/,
  );
});

test("une sorte inconnue arrête le pilote", () => {
  assert.throws(() => etapesChoisies(NOMS, { ...TABLE, "tenu-1": "telephone" }, []), /tenu-1 : sorte inconnue/);
});

test("--porte, --hors-porte et --etapes ne se combinent pas", () => {
  for (const args of [
    ["--porte", "--hors-porte"],
    ["--porte", "--etapes", "bureau-1"],
    ["--hors-porte", "--etapes", "tenu-1"],
  ])
    assert.throws(() => etapesChoisies(NOMS, TABLE, args), /ne se combinent pas/);
});

test("--lister ne lance rien et dit chaque sorte", (t) => {
  const lignes = [];
  t.mock.method(console, "log", (ligne) => lignes.push(ligne));
  assert.deepEqual(etapesChoisies(NOMS, TABLE, ["--lister"]), []);
  assert.deepEqual(JSON.parse(lignes[0]), { etapes: TABLE });
});

test("la porte ne lance que « bureau » et « partout »", () => {
  assert.deepEqual(
    Object.keys(SORTES).filter((sorte) => SORTES[sorte]),
    ["bureau", "partout"],
  );
});

test("--porte qui ne choisit rien arrête le pilote, au lieu de passer au vert", () => {
  const tenues = { "tenu-1": "tenu", "ain-1": "ain" };
  assert.throws(() => etapesChoisies(["tenu-1", "ain-1"], tenues, ["--porte"]), /--porte ne choisit aucune étape/);
  // Le jumeau : une seule étape de bureau suffit.
  const avecBureau = { ...tenues, "bureau-1": "bureau" };
  assert.deepEqual(etapesChoisies(["tenu-1", "ain-1", "bureau-1"], avecBureau, ["--porte"]), ["bureau-1"]);
});

test("--porte dit combien d'étapes il laisse hors de la porte", (t) => {
  const lignes = [];
  t.mock.method(console, "log", (ligne) => lignes.push(ligne));
  etapesChoisies(NOMS, TABLE, ["--porte"]);
  assert.deepEqual(lignes, [
    "porte : 3 étape(s) lancée(s), 3 laissée(s) hors de la porte (--hors-porte, ADR D82)",
  ]);
});
