import { chromium } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import process from "node:process";

const VIEWPORT_GROUPS = {
  desktop: [
    {
      name: "1920x1080",
      width: 1920,
      height: 1080,
      isMobile: false,
      hasTouch: false,
    },
    {
      name: "1440x900",
      width: 1440,
      height: 900,
      isMobile: false,
      hasTouch: false,
    },
    {
      name: "1280x800",
      width: 1280,
      height: 800,
      isMobile: false,
      hasTouch: false,
    },
  ],
  mobile: [
    {
      name: "390x844",
      width: 390,
      height: 844,
      isMobile: true,
      hasTouch: true,
    },
    {
      name: "375x667",
      width: 375,
      height: 667,
      isMobile: true,
      hasTouch: true,
    },
  ],
};

function parseArgs(argv) {
  const opts = {
    group: "desktop",
    baseUrl: process.env.PLAYWRIGHT_BASE_URL || "http://127.0.0.1:3000",
    routes: ["/login"],
    storageState: "",
    outDir: resolve(import.meta.dirname, "../test-results/viewport-audit"),
    waitMs: 800,
    failOnIssue: false,
    help: false,
  };

  for (const raw of argv) {
    if (raw === "--help" || raw === "-h") {
      opts.help = true;
    } else if (raw === "--fail-on-issue") {
      opts.failOnIssue = true;
    } else if (raw.startsWith("--group=")) {
      opts.group = raw.slice("--group=".length);
    } else if (raw.startsWith("--base-url=")) {
      opts.baseUrl = raw.slice("--base-url=".length);
    } else if (raw.startsWith("--routes=")) {
      opts.routes = raw
        .slice("--routes=".length)
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean);
    } else if (raw.startsWith("--storage-state=")) {
      opts.storageState = raw.slice("--storage-state=".length);
    } else if (raw.startsWith("--out-dir=")) {
      opts.outDir = resolve(raw.slice("--out-dir=".length));
    } else if (raw.startsWith("--wait-ms=")) {
      opts.waitMs = Number(raw.slice("--wait-ms=".length)) || 800;
    }
  }
  return opts;
}

function resolveViewports(group) {
  if (group === "all") {
    return [...VIEWPORT_GROUPS.desktop, ...VIEWPORT_GROUPS.mobile];
  }
  if (group in VIEWPORT_GROUPS) {
    return VIEWPORT_GROUPS[group];
  }
  throw new Error(
    `Unsupported --group="${group}" (expected desktop|mobile|all)`,
  );
}

function slugifyRoute(routePath) {
  return (
    routePath
      .replace(/^\/+/, "")
      .replace(/[^a-zA-Z0-9_-]+/g, "_")
      .replace(/^_+|_+$/g, "") || "root"
  );
}

async function probePage(page) {
  return page.evaluate(() => {
    const isVisible = (el) => {
      const style = window.getComputedStyle(el);
      if (
        style.display === "none" ||
        style.visibility === "hidden" ||
        Number(style.opacity) === 0
      ) {
        return false;
      }
      const rect = el.getBoundingClientRect();
      return rect.width >= 2 && rect.height >= 2;
    };

    const isFixedAncestor = (el) => {
      let cur = el;
      while (cur && cur !== document.body) {
        if (window.getComputedStyle(cur).position === "fixed") return true;
        cur = cur.parentElement;
      }
      return false;
    };

    const labelOf = (el) =>
      (
        el.getAttribute("data-testid") ||
        el.getAttribute("aria-label") ||
        el.getAttribute("title") ||
        el.textContent ||
        el.tagName
      )
        .replace(/\s+/g, " ")
        .trim()
        .slice(0, 32);

    const overflowX = Math.max(
      0,
      Math.round(document.documentElement.scrollWidth - window.innerWidth),
    );

    const interactive = Array.from(
      document.querySelectorAll(
        'button, a[href], input, select, textarea, [role="button"]',
      ),
    ).filter((el) => {
      if (!isVisible(el)) return false;
      const r = el.getBoundingClientRect();
      return (
        r.right > 0 &&
        r.bottom > 0 &&
        r.left < window.innerWidth &&
        r.top < window.innerHeight
      );
    });

    const overlaps = [];
    const fixedOverlaps = [];
    for (let i = 0; i < interactive.length; i++) {
      const a = interactive[i];
      const ra = a.getBoundingClientRect();
      const aFixed = isFixedAncestor(a);
      for (let j = i + 1; j < interactive.length; j++) {
        const b = interactive[j];
        if (a.contains(b) || b.contains(a)) continue;
        const rb = b.getBoundingClientRect();
        const ix = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left);
        const iy = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
        if (ix <= 2 || iy <= 2) continue;
        const area = Math.round(ix * iy);
        if (area < 16) continue;
        const entry = {
          a: labelOf(a),
          b: labelOf(b),
          area,
        };
        const bFixed = isFixedAncestor(b);
        if (aFixed !== bFixed) {
          fixedOverlaps.push(entry);
        } else {
          overlaps.push(entry);
        }
      }
    }

    const clippedControls = [];
    for (const el of document.querySelectorAll("button, a[href], h1, h2")) {
      if (!isVisible(el)) continue;
      const style = window.getComputedStyle(el);
      if (style.textOverflow === "ellipsis" || style.overflow === "visible") {
        continue;
      }
      if (el.scrollWidth > el.clientWidth + 3) {
        clippedControls.push({
          label: labelOf(el),
          scrollWidth: Math.round(el.scrollWidth),
          clientWidth: Math.round(el.clientWidth),
        });
      }
    }

    const brokenImages = Array.from(document.querySelectorAll("img"))
      .filter((img) => img.complete && img.naturalWidth === 0)
      .map((img) => img.getAttribute("src") || "<empty>");

    const sampleFont = (selector) => {
      const el = document.querySelector(selector);
      if (!el) return null;
      const s = window.getComputedStyle(el);
      return {
        fontFamily: s.fontFamily,
        fontSize: s.fontSize,
        fontWeight: s.fontWeight,
        lineHeight: s.lineHeight,
      };
    };

    return {
      url: window.location.href,
      overflowX,
      overlaps: overlaps.slice(0, 20),
      fixedOverlaps: fixedOverlaps.slice(0, 20),
      clippedControls: clippedControls.slice(0, 20),
      brokenImages,
      fonts: {
        body: sampleFont("body"),
        h1: sampleFont("h1"),
        button: sampleFont("button"),
      },
    };
  });
}

function printHelp() {
  console.log(`Usage: pnpm audit:viewports -- [options]

Options:
  --group=desktop|mobile|all   Viewport preset group (default: desktop)
  --base-url=<url>             Target frontend URL (default: http://127.0.0.1:3000)
  --routes=/a,/b               Comma-separated routes to audit (default: /login)
  --storage-state=<path>       Playwright storageState JSON for authenticated pages
  --out-dir=<path>             Output dir for PNGs & report.json (default: test-results/viewport-audit)
  --wait-ms=<ms>               Extra settle delay after networkidle (default: 800)
  --fail-on-issue              Exit 1 if overflow, overlap, console error or broken image is found
  --help                       Show this help message
`);
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.help) {
    printHelp();
    return;
  }

  const viewports = resolveViewports(opts.group);
  mkdirSync(opts.outDir, { recursive: true });

  const browser = await chromium.launch();
  const results = [];
  let issueCount = 0;

  try {
    for (const vp of viewports) {
      const vpDir = resolve(opts.outDir, vp.name);
      mkdirSync(vpDir, { recursive: true });

      const context = await browser.newContext({
        viewport: { width: vp.width, height: vp.height },
        isMobile: vp.isMobile,
        hasTouch: vp.hasTouch,
        ...(opts.storageState ? { storageState: opts.storageState } : {}),
      });

      const page = await context.newPage();
      for (const routePath of opts.routes) {
        const consoleErrors = [];
        const pageErrors = [];
        const onConsole = (msg) => {
          if (msg.type() === "error") consoleErrors.push(msg.text());
        };
        const onPageError = (err) => pageErrors.push(String(err));
        page.on("console", onConsole);
        page.on("pageerror", onPageError);

        const targetUrl = new URL(routePath, opts.baseUrl).toString();
        await page.goto(targetUrl, {
          waitUntil: "domcontentloaded",
          timeout: 30000,
        });
        await page
          .waitForLoadState("networkidle", { timeout: 10000 })
          .catch(() => {});
        await page.waitForTimeout(opts.waitMs);

        const probe = await probePage(page);
        const shotPath = resolve(vpDir, `${slugifyRoute(routePath)}.png`);
        await page.screenshot({ path: shotPath, fullPage: false });

        page.off("console", onConsole);
        page.off("pageerror", onPageError);

        const issues =
          (probe.overflowX > 1 ? 1 : 0) +
          probe.overlaps.length +
          probe.fixedOverlaps.length +
          probe.brokenImages.length +
          consoleErrors.length +
          pageErrors.length;
        issueCount += issues;

        results.push({
          viewport: vp.name,
          route: routePath,
          screenshot: shotPath,
          consoleErrors,
          pageErrors,
          ...probe,
        });

        console.log(
          `[${vp.name}] ${routePath} | overflowX=${probe.overflowX}px | overlaps=${probe.overlaps.length} | fixedOverlaps=${probe.fixedOverlaps.length} | clipped=${probe.clippedControls.length} | consoleErrors=${consoleErrors.length} | brokenImages=${probe.brokenImages.length}`,
        );
      }

      await context.close();
    }
  } finally {
    await browser.close();
  }

  const reportPath = resolve(opts.outDir, "report.json");
  writeFileSync(
    reportPath,
    JSON.stringify(
      {
        generatedAt: new Date().toISOString(),
        baseUrl: opts.baseUrl,
        group: opts.group,
        routes: opts.routes,
        totalChecks: results.length,
        issueCount,
        results,
      },
      null,
      2,
    ),
    "utf8",
  );
  console.log(`Report written to ${reportPath}`);

  if (opts.failOnIssue && issueCount > 0) {
    process.exitCode = 1;
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
