/**
 * « ma sauvegarde » de bout en bout dans la page (ADR D83) : le crochet qui
 * lit `/saves`, l'identité et la liste du salon, la fiche d'un jeu, et le
 * rayonnage qui l'ouvre, tous réels. Seul `fetch` est remplacé, et il sert la
 * réponse que le VRAI salon écrit (`test/emplacements-salon.json`, numérotée
 * depuis le 8 décembre 2026), ou, quand l'essai le dit, celle d'un salon
 * d'avant les numéros (`AVANT`, tirée du même fichier).
 *
 * Les essais de `launchPicks` et de `ficheDuJeu` tiennent les règles ; ceux-ci
 * tiennent le câblage (règle « Mutate the wiring » de CLAUDE.md) : une clé de
 * lecture sans l'identité, une liste lue et pas transmise, une fiche qui
 * coche un choix grisé passeraient les premiers.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Game } from "../../client";
import { moment } from "../../lib/bibliotheque";
import { ME_KEY } from "../../lib/me";
import { MA_SAUVEGARDE, MES_SAUVEGARDES, NOUVELLE_PARTIE } from "../../lib/mots";
import { AVANT, NUMEROTEES, TENNIS, numerotee } from "../../test/salon-numerote";
import { Rayonnage } from "../Rayonnage";
import { useLectureDesSauvegardes } from "./crochets";
import { ficheDuJeu, type EntreeJeux } from "./RubriqueJeux";

/** Les jeux de la salle : Tennis a une sauvegarde (écrite le 6 décembre
 * 2026 à 20 h UTC), Smash n'en a pas, Melee a un dossier encore vide. */
const LIBRARY: Game[] = [
  { index: 0, key: "Tennis.nsp", name: "Mario Tennis Aces", console: "switch" },
  { index: 1, key: "Smash.xci", name: "Super Smash Bros. Ultimate", console: "switch" },
  { index: 2, key: "Melee.iso", name: "Super Smash Bros. Melee", console: "gc" },
];
const MAINTENANT = () => new Date("2026-12-07T10:00:00Z");

afterEach(() => vi.unstubAllGlobals());

/** `fetch` : `/saves` du worker et la liste du salon, chacune réglable. La
 * liste reçoit l'adresse demandée, paramètres compris. */
function servir(liste: (adresse: URL) => Promise<Response>) {
  const appels: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string | URL) => {
      const adresse = new URL(String(url), location.origin);
      const chemin = adresse.pathname;
      appels.push(chemin);
      if (chemin === "/api/me/sauvegardes") return liste(adresse);
      if (chemin.endsWith("/saves"))
        return Promise.resolve(new Response(JSON.stringify(LIBRARY.map(() => false))));
      return Promise.resolve(new Response("absent", { status: 404 }));
    }),
  );
  return appels;
}

const reponse = (corps: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(corps), { status }));

/** Le salon qui ne lit pas la racine Switch, alors que le worker y a écrit la
 * partie de Tennis : sans `strict`, il répond la liste sans elle (ce que le
 * carnet montre) ; avec, il refuse et nomme la console, comme
 * `test_la_liste_stricte_refuse_une_console_que_le_salon_ne_lit_pas`.
 * `racineLue` : le jumeau, la racine lue, la partie dans la liste. */
const salonSansRacineSwitch = (racineLue: boolean) => (adresse: URL) =>
  racineLue
    ? reponse(NUMEROTEES)
    : adresse.searchParams.get("strict") === "1"
      ? reponse(
          {
            detail:
              "le salon ne lit pas le dossier des sauvegardes de: Switch. La liste dirait « aucune sauvegarde » de jeux qui en ont une",
          },
          503,
        )
      : reponse(NUMEROTEES.filter((une) => une.console.code !== "switch"));

function Salle({ login, lancerJeu }: { login: string | null; lancerJeu: EntreeJeux["lancerJeu"] }) {
  const { unlockedSaves, checkingIdentity, miennes, relireLaBibliotheque } =
    useLectureDesSauvegardes(false, true, login);
  const e: EntreeJeux = {
    enCours: null,
    port: 1,
    tenues: 1,
    login,
    unlockedSaves,
    checkingIdentity,
    miennes,
    mine: true,
    chef: "Alice",
    whyNotChoose: null,
    lancerJeu,
    maintenant: MAINTENANT,
  };
  return (
    <Rayonnage
      library={LIBRARY}
      ficheDe={(game) => ficheDuJeu(game, e)}
      focusEntree={false}
      cote
      onOuvrir={relireLaBibliotheque}
    />
  );
}

function monter(login: string | null) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(ME_KEY, { name: "Alice", login });
  const lancerJeu = vi.fn();
  const avec = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const { rerender } = render(<Salle login={login} lancerJeu={lancerJeu} />, { wrapper: avec });
  /** Une autre identité, sans recharger la page ni rouvrir la fiche. */
  const devenir = (autre: string) => rerender(<Salle login={autre} lancerJeu={lancerJeu} />);
  return Object.assign(lancerJeu, { devenir });
}

/** Ouvre la fiche d'un jeu et attend qu'elle laisse choisir. */
async function ouvrir(index: number) {
  fireEvent.click(document.querySelector(`[data-jeu="${index}"]`)!);
  await waitFor(() =>
    expect((document.getElementById("ficheJeuAgir") as HTMLButtonElement).disabled).toBe(false),
  );
}

const mienne = () => document.getElementById("ficheJeu-2") as HTMLInputElement | null;
const lancer = () => fireEvent.click(document.getElementById("ficheJeuAgir")!);

describe("« ma sauvegarde » dans la fiche réelle", () => {
  it("un jeu qui en a une : la ligne datée se coche et lance le code 2", async () => {
    // La ligne « ma sauvegarde » de D83 : celle d'un salon d'avant les
    // numéros. Celle du salon d'aujourd'hui est dans le bloc numéroté.
    servir(() => reponse(AVANT));
    const lancerJeu = monter("alice@example.com");
    await ouvrir(0);
    expect(mienne()?.disabled).toBe(false);
    // Dit à l'heure de l'appareil : « hier soir » à Paris comme sur la CI.
    const quand = moment("2026-12-06T20:00:00Z", MAINTENANT());
    expect(quand).not.toBeNull();
    expect(mienne()?.closest("label")?.textContent).toContain(MA_SAUVEGARDE.ecrite(quand!));
    fireEvent.click(mienne()!.closest("label")!);
    lancer();
    expect(lancerJeu).toHaveBeenCalledWith(LIBRARY[0], { save: 2, numero: 1 });
  });

  it("le jumeau, un jeu sans sauvegarde : la ligne grisée dit pourquoi, et un clic ne la coche pas", async () => {
    servir(() => reponse(NUMEROTEES));
    const lancerJeu = monter("alice@example.com");
    await ouvrir(1);
    expect(mienne()?.disabled).toBe(true);
    expect(mienne()?.closest("label")?.textContent).toContain(MA_SAUVEGARDE.aucune);
    fireEvent.click(mienne()!.closest("label")!);
    expect(mienne()?.checked).toBe(false);
    lancer();
    expect(lancerJeu).toHaveBeenCalledWith(LIBRARY[1], { save: 0 });
  });

  it("un dossier encore vide : la ligne se propose, avec sa note honnête", async () => {
    servir(() => reponse(AVANT));
    monter("alice@example.com");
    await ouvrir(2);
    expect(mienne()?.disabled).toBe(false);
    expect(mienne()?.closest("label")?.textContent).toContain(MA_SAUVEGARDE.vide);
  });

  it("la liste ne répond pas : pas de ligne, la fiche le dit, « nouvelle partie » part", async () => {
    servir(() => reponse({ detail: "502" }, 502));
    const lancerJeu = monter("alice@example.com");
    await ouvrir(0);
    expect(mienne()).toBeNull();
    expect(document.getElementById("ficheJeuNote")?.textContent).toBe(MA_SAUVEGARDE.muettes);
    lancer();
    expect(lancerJeu).toHaveBeenCalledWith(LIBRARY[0], { save: 0 });
  });

  it("le salon ne lit pas la racine Switch : la fiche de Tennis ne grise rien et ne conseille rien", async () => {
    // Le cas de la relecture du 7 décembre 2026 (`relecture-ms/racine.py`) :
    // une partie Switch sur le disque, une racine que le salon ne lit pas.
    // Lue sans `strict`, la liste répondait sans elle, et la fiche disait
    // « pas encore de sauvegarde de ce jeu : « nouvelle partie » la crée ».
    servir(salonSansRacineSwitch(false));
    const lancerJeu = monter("alice@example.com");
    await ouvrir(0);
    expect(mienne()).toBeNull();
    const fiche = document.getElementById("ficheJeu")!.textContent ?? "";
    expect(fiche).not.toContain(MA_SAUVEGARDE.aucune);
    expect(document.getElementById("ficheJeuNote")?.textContent).toBe(MA_SAUVEGARDE.muettes);
    // « nouvelle partie » reste, au conditionnel : la page ne sait pas.
    expect(fiche).toContain(NOUVELLE_PARTIE.peutEtre);
    lancer();
    expect(lancerJeu).toHaveBeenCalledWith(LIBRARY[0], { save: 0 });
  });

  it("le jumeau, la racine lue : « ma sauvegarde » se propose pour Tennis", async () => {
    servir(salonSansRacineSwitch(true));
    monter("alice@example.com");
    await ouvrir(0);
    expect(mienne()?.disabled).toBe(false);
    expect(document.getElementById("ficheJeuNote")).toBeNull();
  });

  it("une autre identité sans recharger : la liste de la précédente ne vaut plus", async () => {
    // Dans la page, l'identité connue ne change que par la réponse d'un
    // changement de pseudo (`useRename`), qui porte l'adresse que le proxy
    // donne à ce moment-là. Le crochet tient quand même sa règle : une liste
    // lue pour Alice ne dit rien des sauvegardes de Benoît.
    let qui = "alice";
    servir(() => reponse(qui === "alice" ? NUMEROTEES : []));
    const salle = monter("alice@example.com");
    await ouvrir(0);
    expect(mienne()?.disabled).toBe(false);
    qui = "benoit";
    act(() => salle.devenir("benoit@example.com"));
    await waitFor(() => expect(mienne()?.disabled).toBe(true));
    expect(mienne()?.closest("label")?.textContent).toContain(MA_SAUVEGARDE.aucune);
  });

  it("tant que la liste se lit, la fiche est grisée ; elle se libère à la réponse", async () => {
    let repondre: (r: Response) => void = () => {};
    servir(() => new Promise((ok) => (repondre = ok)));
    monter("alice@example.com");
    fireEvent.click(document.querySelector('[data-jeu="0"]')!);
    // /saves a répondu, l'identité est connue : seule la liste manque.
    await act(async () => {});
    expect((document.getElementById("ficheJeuAgir") as HTMLButtonElement).disabled).toBe(true);
    await act(async () => repondre(new Response(JSON.stringify(NUMEROTEES))));
    await waitFor(() =>
      expect((document.getElementById("ficheJeuAgir") as HTMLButtonElement).disabled).toBe(false),
    );
    expect(mienne()?.disabled).toBe(false);
  });

  it("sans identité : la liste n'est pas demandée, et rien ne change", async () => {
    const appels = servir(() => reponse(NUMEROTEES));
    monter(null);
    await ouvrir(0);
    expect(mienne()).toBeNull();
    expect(document.getElementById("ficheJeuNote")).toBeNull();
    expect(appels).not.toContain("/api/me/sauvegardes");
  });

  it("le jumeau : avec une identité, chaque ouverture d'une fiche relit la liste", async () => {
    const appels = servir(() => reponse(NUMEROTEES));
    monter("alice@example.com");
    await ouvrir(0);
    const avant = appels.filter((c) => c === "/api/me/sauvegardes").length;
    expect(avant).toBeGreaterThan(0);
    fireEvent.keyDown(document.getElementById("ficheJeu")!, { key: "Escape" });
    await ouvrir(1);
    expect(appels.filter((c) => c === "/api/me/sauvegardes").length).toBeGreaterThan(avant);
  });
});

describe("tes sauvegardes numérotées dans la fiche réelle (sauvegardes multiples)", () => {
  const radio = (id: string) =>
    document.getElementById(`ficheJeu-${id}`) as HTMLInputElement | null;
  const lignes = () =>
    [...document.querySelectorAll<HTMLInputElement>("#ficheJeuChoix input[type=radio]")].map((r) =>
      r.id.replace("ficheJeu-", ""),
    );
  /** Un salon nouveau : sans `numeros=1`, il ne rend que les n°1 (§3.1). */
  const salonNouveau = (liste: readonly { numero: number }[]) => (adresse: URL) =>
    reponse(
      adresse.searchParams.get("numeros") === "1" ? liste : liste.filter((u) => u.numero === 1),
    );

  it("une ligne par sauvegarde, dans l'ordre du salon, et la choisie part avec son numéro", async () => {
    const appels: URL[] = [];
    servir((adresse) => {
      appels.push(adresse);
      return salonNouveau(NUMEROTEES)(adresse);
    });
    const lancerJeu = monter("alice@example.com");
    await ouvrir(0);
    // L'adresse lue porte `numeros=1`, et `strict=1`.
    expect(appels.length).toBeGreaterThan(0);
    for (const adresse of appels) {
      expect(adresse.searchParams.get("numeros")).toBe("1");
      expect(adresse.searchParams.get("strict")).toBe("1");
    }
    expect(lignes()).toEqual(["0", "2-3", "2"]);
    expect(radio("0")?.closest("label")?.textContent).toContain(MES_SAUVEGARDES.enPlus);
    expect(radio("2-3")?.closest("label")?.textContent).toContain("Run 100 %");
    expect(radio("2")?.closest("label")?.textContent).toContain("Sauvegarde 1");
    fireEvent.click(radio("2-3")!.closest("label")!);
    lancer();
    expect(lancerJeu).toHaveBeenLastCalledWith(LIBRARY[0], { save: 2, numero: 3 });
    // Le jumeau : le n°1 part sans numéro.
    fireEvent.click(radio("2")!.closest("label")!);
    lancer();
    expect(lancerJeu).toHaveBeenLastCalledWith(LIBRARY[0], { save: 2, numero: 1 });
  });

  it("un dossier encore vide, au salon qui numérote : sa ligne le dit, et l'écrite garde sa date", async () => {
    servir(salonNouveau(NUMEROTEES));
    monter("alice@example.com");
    await ouvrir(2);
    expect(lignes()).toEqual(["0", "2-2", "2"]);
    expect(radio("2")?.disabled).toBe(false);
    expect(radio("2")?.closest("label")?.textContent).toContain(MES_SAUVEGARDES.vide);
    const quand = moment("2026-12-03T20:00:00Z", MAINTENANT());
    expect(quand).not.toBeNull();
    expect(radio("2-2")?.closest("label")?.textContent).toContain(MES_SAUVEGARDES.ecrite(quand!));
  });

  it("un nom choisi est du texte, jamais du HTML", async () => {
    const piege = "<b>x</b><img src=x onerror=alert(1)>";
    servir(() => reponse([numerotee(TENNIS, 3, piege), numerotee(TENNIS, 1, null)]));
    monter("alice@example.com");
    await ouvrir(0);
    const label = radio("2-3")!.closest("label")!;
    expect(label.textContent).toContain(piege);
    expect(document.querySelector("#ficheJeu b, #ficheJeu img[src='x']")).toBeNull();
  });

  it("au plafond, « nouvelle partie » est grisée et le curseur part sur la plus récente", async () => {
    const cinq = [5, 4, 3, 2, 1].map((n) => numerotee(TENNIS, n, null));
    servir(() => reponse(cinq));
    const lancerJeu = monter("alice@example.com");
    await ouvrir(0);
    expect(lignes()).toEqual(["0", "2-5", "2-4", "2-3", "2-2", "2"]);
    expect(radio("0")?.disabled).toBe(true);
    expect(radio("0")?.closest("label")?.textContent).toContain(MES_SAUVEGARDES.plafond(5));
    expect(radio("2-5")?.checked).toBe(true);
    // Un clic sur la ligne grisée ne la coche pas, et « Lancer » reprend la
    // plus récente.
    fireEvent.click(radio("0")!.closest("label")!);
    expect(radio("0")?.checked).toBe(false);
    lancer();
    expect(lancerJeu).toHaveBeenCalledWith(LIBRARY[0], { save: 2, numero: 5 });
  });

  it("le jumeau : à 4, « nouvelle partie » reste cochée d'office et part", async () => {
    servir(() => reponse([4, 3, 2, 1].map((n) => numerotee(TENNIS, n, null))));
    const lancerJeu = monter("alice@example.com");
    await ouvrir(0);
    expect(radio("0")?.disabled).toBe(false);
    expect(radio("0")?.checked).toBe(true);
    lancer();
    expect(lancerJeu).toHaveBeenCalledWith(LIBRARY[0], { save: 0 });
  });

  it("face à un salon d'avant, la fiche de D83 : « ma sauvegarde », sans numéro", async () => {
    // Un salon d'avant ignore `numeros` et rend sa liste sans numéro.
    servir(() => reponse(AVANT));
    const lancerJeu = monter("alice@example.com");
    await ouvrir(0);
    expect(lignes()).toEqual(["0", "2"]);
    expect(mienne()?.closest("label")?.textContent).toContain("ma sauvegarde");
    expect(radio("0")?.closest("label")?.textContent).toContain(NOUVELLE_PARTIE.gardee);
    fireEvent.click(mienne()!.closest("label")!);
    lancer();
    expect(lancerJeu).toHaveBeenCalledWith(LIBRARY[0], { save: 2, numero: 1 });
  });
});
