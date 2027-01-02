import assert from "node:assert/strict";
import { chromium } from "@playwright/test";

const origin = "https://aracne-gameplanner.onrender.com";
const browser = await chromium.launch();
try {
  for (const width of [390, 1440]) {
    const page = await browser.newPage({ viewport: { width, height: 844 } });
    const start = Date.now();
    await page.goto(origin, { timeout: 180000 });
    await page.getByRole("button", { name: /^(My team: |Work as )Blue Team$/ }).waitFor({ timeout: 90000 });
    assert.equal(page.url(), origin + "/draft/preparation");
    assert.equal(await page.locator("input[type=password]").count(), 0);
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    const preparationMs = Date.now() - start;
    for (const path of ["/api/enrichment/draft/v1/evidence", "/api/enrichment/matches"]) {
      const response = await page.request.post(origin + path, { data: {}, headers: { Origin: origin } });
      assert.equal(response.status(), 404);
      assert.match(response.headers()["cache-control"], /no-store/);
    }
    console.log({ width, preparationMs, historyDenied: true });
    await page.close();
  }
} finally {
  await browser.close();
}
