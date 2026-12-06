import { readFileSync, writeFileSync } from "node:fs";
import { defineConfig } from "vitest/config";
import type { Reporter } from "vitest/node";

// La part d'une tranche de la CI (ADR D78), et rien d'autre.
//
// La CI coupe les essais de la page en tranches parallèles, réparties par
// Bunpō selon la durée de chaque fichier au passage précédent
// (`.github/workflows/ci.yml`, tâche `vitest`). Chaque tranche reçoit sa liste
// dans le fichier que nomme `BUNPO_TESTS_FILE`. Sans cette variable, comme sur
// une machine de travail, la configuration est celle d'avant : mêmes 198
// fichiers, mêmes 2 671 essais (vérifié le 6 décembre 2026 avec
// `npx vitest run` avant et après ce changement).
//
// `include` lit des motifs et pas des chemins : chaque caractère de motif est
// échappé, pour que `a[b].test.ts` ne prenne pas aussi `ab.test.ts`. C'est le
// guide de Bunpō pour Vitest (docs/guides/vitest.md, v0.1.4), recopié.
const tranche = process.env.BUNPO_TESTS_FILE
  ? readFileSync(process.env.BUNPO_TESTS_FILE, "utf8")
      .split("\n")
      .filter(Boolean)
      .map((file) => file.replace(/[*?[\]{}()!+@\\]/g, "\\$&"))
  : undefined;

// Le coût entier de chaque fichier, en millisecondes : l'environnement jsdom,
// les imports, la mise en place et les essais. Le rapport JUnit de Vitest ne
// compte que le corps des essais ; mesuré le 5 décembre 2026 sur la CI, les
// environnements faisaient 133 s des 263 s cumulées. Un fichier en échec
// s'écrit avec « - » : vu, mais sans durée, pour ne pas fausser la suivante.
const durees: string[] = [];
const rapportBunpo: Reporter = {
  onTestModuleEnd(mod) {
    if (mod.state() === "failed") {
      durees.push(`${mod.relativeModuleId} -`);
      return;
    }
    const d = mod.diagnostic();
    const ms = Math.max(
      0,
      Math.round(
        d.environmentSetupDuration + d.prepareDuration + d.collectDuration + d.setupDuration + d.duration,
      ),
    );
    durees.push(`${mod.relativeModuleId} ${ms}`);
  },
  onTestRunEnd() {
    writeFileSync("bunpo-times.txt", durees.length ? durees.join("\n") + "\n" : "");
  },
};

export default defineConfig({
  test: {
    environment: "jsdom",
    setupFiles: ["src/test/setup.ts"],
    coverage: { reporter: ["text"], include: ["src/media/**"] },
    // Nommer des rapporteurs retire ceux que Vitest ajoute de lui-même, dont
    // `github-actions`, qui pose chaque essai en échec sur sa ligne dans la
    // CI. Il est remis ici, sinon une tranche rouge le dirait moins bien que
    // l'ancienne tâche unique.
    ...(tranche && {
      include: tranche,
      reporters: [
        "default",
        ...(process.env.GITHUB_ACTIONS === "true" ? ["github-actions"] : []),
        rapportBunpo,
      ],
    }),
  },
});
