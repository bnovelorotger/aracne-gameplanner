import assert from "node:assert/strict";
import { chromium } from "@playwright/test";

const origin = "https://aracne-gameplanner.onrender.com";
const browser = await chromium.launch();
try {
  for (const width of [390, 1440]) {
    const page = await browser.newPage({ viewport: { width, height: 844 } });
    const start = Date.now();
    await page.goto(origin, { timeout: 120000 });
    await page.getByRole("heading", { name: "Judge access" }).waitFor();
    const loginMs = Date.now() - start;
    assert.equal(new URL(page.url()).origin, origin);
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    const field = page.getByLabel("Private access code");
    await field.fill("invalid");
    await field.press("Enter");
    await page.getByRole("status").filter({ hasText: "Invalid or expired" }).waitFor();
    const response = await page.request.post(origin + "/api/enrichment/draft/v1/options", { data: {} });
    assert.equal(response.status(), 401);
    assert.match(response.headers()["cache-control"], /no-store/);
    console.log({ width, loginMs, anonymousStatus: response.status() });
    await page.close();
  }
} finally {
  await browser.close();
}
