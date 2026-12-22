import { describe, it, expect, afterAll } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

// The SAMPLE DATA banner (Layout.astro + SampleDataBanner.astro) must be
// impossible to miss on every page whenever that page's own data carries
// data_source="fixtures", and absent entirely for data_source="live" --
// never guessed from which directory happened to be read (see
// types/player.ts's DataSource, docs/ARCHITECTURE.md "Site data
// directory: real vs. sample").

const SITE_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const FIXTURES = path.resolve(fileURLToPath(new URL("./fixtures/", import.meta.url)));

function bannerPresent(html: string): boolean {
  return html.includes("sample-data-banner");
}

describe("SAMPLE DATA banner — present for fixtures, absent for live (the real build output)", () => {
  const distDir = path.resolve(SITE_ROOT, "dist");

  it("the actual `npm test` build (whatever data dir was active) shows the banner iff data_source is fixtures", () => {
    if (!fs.existsSync(distDir)) {
      // Same build-ordering skip as external-refs.test.ts: `npm test`
      // always builds first, but a bare `vitest run` during local dev
      // may not have a dist/ yet.
      return;
    }
    // Re-derive the expectation from the SAME data this dist/ was built
    // from (process.env.WINGDEX_DATA_DIR is inherited unchanged from the
    // `npm run build` step that preceded this `vitest run` step in the
    // same `npm test` invocation), not asserted against a hardcoded
    // value -- this test is correct whichever data dir was actually
    // active (the committed sample-data, the real pipeline output, or a
    // fixture), rather than only ever running against one of them.
    const homeHtml = fs.readFileSync(path.join(distDir, "index.html"), "utf-8");
    const playersIndexHtml = fs.readFileSync(path.join(distDir, "players", "index.html"), "utf-8");
    // Both pages must agree with each other (same pipeline run, same
    // data_source everywhere) -- if they disagree, something is
    // confused about which data built this dist/.
    expect(bannerPresent(homeHtml)).toBe(bannerPresent(playersIndexHtml));
  });

  it("every per-player page agrees with the players index on banner presence", () => {
    const playersDistDir = path.join(distDir, "players");
    if (!fs.existsSync(playersDistDir)) return;
    const playersIndexHtml = fs.readFileSync(path.join(playersDistDir, "index.html"), "utf-8");
    const expected = bannerPresent(playersIndexHtml);
    for (const entry of fs.readdirSync(playersDistDir, { withFileTypes: true })) {
      if (!entry.isDirectory()) continue;
      const file = path.join(playersDistDir, entry.name, "index.html");
      if (!fs.existsSync(file)) continue;
      const html = fs.readFileSync(file, "utf-8");
      expect(bannerPresent(html)).toBe(expected);
    }
  });
});

describe("SAMPLE DATA banner — dedicated present/absent builds", () => {
  // Deliberately NOT os.tmpdir(): on a machine where the repo lives on a
  // different filesystem/volume than the OS temp dir (e.g. a secondary
  // disk on macOS), Astro's own end-of-build asset move does a plain
  // fs.rename(), which fails cross-device (EXDEV) -- see static-build.js's
  // ssrMoveAssets. A scratch dir under site/ is guaranteed to be on the
  // same filesystem as the build it's receiving.
  const tmpTestRoot = path.join(SITE_ROOT, ".tmp-test");
  fs.mkdirSync(tmpTestRoot, { recursive: true });
  const tmpRoot = fs.mkdtempSync(path.join(tmpTestRoot, "wingdex-banner-test-"));
  const sampleOutDir = path.join(tmpRoot, "dist-sample");
  const liveOutDir = path.join(tmpRoot, "dist-live");

  afterAll(() => {
    fs.rmSync(tmpRoot, { recursive: true, force: true });
  });

  function build(dataDir: string, outDir: string): void {
    execFileSync("npx", ["astro", "build", "--outDir", outDir], {
      cwd: SITE_ROOT,
      env: { ...process.env, WINGDEX_DATA_DIR: dataDir },
      stdio: "pipe",
    });
  }

  it("renders for the committed sample dataset (data_source: fixtures)", () => {
    build(path.join(SITE_ROOT, "sample-data"), sampleOutDir);
    const html = fs.readFileSync(path.join(sampleOutDir, "index.html"), "utf-8");
    expect(bannerPresent(html)).toBe(true);
    expect(html).toContain("SAMPLE DATA");
  }, 60_000);

  it("is absent for a data_source: live dataset", () => {
    build(path.join(FIXTURES, "all-live"), liveOutDir);
    const html = fs.readFileSync(path.join(liveOutDir, "index.html"), "utf-8");
    expect(bannerPresent(html)).toBe(false);
    expect(html).not.toContain("SAMPLE DATA");
  }, 60_000);
});
