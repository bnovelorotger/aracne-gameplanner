import { chromium } from "@playwright/test";
import { readFileSync } from "node:fs";

const review = process.argv.includes("--review") ? JSON.parse(readFileSync(0,"utf8")) : null;
const direct = process.argv.includes("--direct");
let step = "browser startup";
async function walkthrough(page, handoff) {
  // Keep team evidence and draft moves in a disposable browser context.
  const origin = process.argv.includes("--hosted") ? "https://aracne-gameplanner.onrender.com" : review ? "https://review.test" : "http://127.0.0.1:3371";
  const check = (v, label) => { if (!v) throw Error(label); };
  const button = name => page.getByRole("button", {name, exact:true});
  const reads = new Set(["options","lineups","preparation","evidence","ban-clean","standard-risk","fearless-risk"]);
  const blocked = [];
  await page.context().route("**/*", route => {
    const req = route.request(), url = new URL(req.url());
    if (url.origin === origin && (req.method() === "GET" ||
        (review && req.method()==="POST" && ["/auth/review","/auth/logout"].includes(url.pathname)) ||
        (req.method() === "POST" &&
        url.pathname.startsWith("/api/enrichment/draft/v1/") && reads.has(url.pathname.split("/").pop()))))
      return route.continue();
    blocked.push(req.method());
    return route.abort();
  });
  const mobile = await page.evaluate(() => innerWidth < 600);
  const mode = mobile ? "Fearless" : "Standard";
  const endpoint = mobile ? "fearless-risk" : "standard-risk";
  const result = {mode, bans:0, picks:0, turns:0, leaders:[], locks:0};
  const wait = route => page.waitForResponse(r => r.url().endsWith("/v1/"+route) && r.ok(), {timeout:90000});
  const read = async response => {
    check(response.headers()["cache-control"]?.includes("no-store"), "cache");
    const body = await response.json();
    check(body.origin === "real", "origin");
    return body;
  };
  step = "matchup";
  await page.goto(origin+"/draft/preparation",{waitUntil:"domcontentloaded"});
  if (review && !direct) {
    step = "reviewer sign-in";
    await page.getByRole("heading",{name:"Judge access"}).waitFor({timeout:15000});
    check(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),"login overflow");
    const field = page.getByLabel("Private access code");
    if (!handoff) {
      await field.fill("invalid");
      await field.press("Enter");
      await page.getByRole("status").filter({hasText:"Invalid or expired"}).waitFor({timeout:10000});
    }
    await field.fill(review.code);
    await field.press("Enter");
    await page.waitForURL(origin+"/draft/preparation",{timeout:30000});
    step = "reviewer matchup";
  }
  const blue = page.getByRole("button",{name:/^(My team: |Work as )Blue Team$/});
  await blue.waitFor({timeout:90000});
  page.setDefaultTimeout(30000);
  for (const [side,team] of [["Blue","FlyQuest"],["Red","Cloud9 Kia"]]) {
    await page.getByLabel(side+" Competition",{exact:true}).selectOption("LCS");
    const box = page.getByRole("combobox",{name:side+" Team",exact:true});
    await box.fill(team);
    await box.press("Enter");
  }
  if (await blue.getAttribute("aria-pressed") !== "true") await blue.click();
  await page.getByText("More filters").first().click();
  await page.getByLabel("Planned pick position").selectOption("First");
  await page.getByLabel("Planned series").selectOption("BO3");
  step = "report";
  const [response] = await Promise.all([wait("preparation"),button("Analyze Cloud9 Kia").click()]);
  check(response.headers()["cache-control"]?.includes("no-store"), "preparation cache");
  if (direct) {
    const report = await response.json();
    check(report.origin === "real" && report.aggregate_only, "aggregate report");
    check([...report.windows, ...report.combined].every(w =>
      !w.drafts?.length && !w.draft_results?.length && w.tables.every(t => !t.draft_indices?.length)), "history hidden");
  }
  step = "scouting recommendations";
  await page.locator('.sc-ban-targets[data-ban-mode="B12"]').waitFor({timeout:90000});
  check(await page.locator(".sc-picks .sc-stat").count() >= 3 &&
        await page.locator(".sc-picks").getByText(/Our picks · FlyQuest/).count()===1, "scouting picks");
  if (handoff) {
    check(!blocked.length,"unexpected request");
    return {ready:true};
  }
  step = "draft setup";
  await page.getByRole("button",{name:/Open Draft/}).first().click();
  await page.getByLabel("Draft mode").selectOption(mode);
  const board = page.locator(".dr:visible").first();
  const grid = page.getByRole("group",{name:"Practice choices"});
  const tile = name=>grid.getByRole("button",{name,exact:true});
  for (let game=1; game<=(mobile?2:1); game++) {
    const played = [];
    for(let i=0;i<(game===1?20:7);i++) {
      step = mode+" game "+game+" turn "+(i+1);
      const ban = i<6 || (i>=12 && i<16);
      const ours = "ABABABABBAABBABABAAB"[i]==="A";
      if (ours && ban) {
        await page.locator('.dr[data-ban-mode="'+(game===1?"B12":"B6")+'"]:visible').first().waitFor();
        result.bans++;
      }
      if (ours && !ban) {
        await board.locator("strong").filter({hasText:"Suggested picks"}).first().waitFor();
        result.picks++;
      }
      const options = board.locator(".rec-strip button");
      await options.first().waitFor();
      const name = (await options.first().getAttribute("aria-label")).slice(8);
      check(!played.includes(name) && await tile(name).isEnabled(), "unavailable action");
      await options.first().click();
      const confirm = button((ban?"Ban ":"Pick ")+name);
      if(i===5) {
        const [res] = await Promise.all([wait(endpoint),confirm.click()]);
        const risk = await read(res);
        const expected = mobile ? (game===1?"opener":"refit") : "pick";
        check(risk.leader===expected && risk.order.length>=3, "risk leader "+String(risk.leader));
        result.leaders.push(expected);
        const live = page.locator(".di03-live");
        await live.locator(":scope > summary").click();
        await live.getByText("Evidence",{exact:true}).first().click();
        const hint = mobile ? (game===1?"S3":"F6 Pick") : "#1 Pick only";
        await live.locator('.aware-risk small[title*="'+hint+'"]').waitFor();
        check(await live.locator(".aware-risk button").count()===3 &&
              await live.locator(".aware-cost button").count()>0, "risk and cost");
        await live.locator(":scope > summary").click();
      } else await confirm.click();
      check(await tile(name).isDisabled(), "confirmed action");
      played.push(name);
      result.turns++;
      check(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1), "overflow");
    }
    if(game===1 && mobile) {
      await page.getByRole("button",{name:/Record result/}).click();
      await page.locator(".series-panel button.di-primary").first().click();
      await page.locator(".dw-config").getByLabel("First pick").selectOption("us");
      result.locks = await grid.locator('[data-state="Fearless"]').count();
      check(result.locks===10 && await tile(played[0]).isEnabled(),"carryover");
    }
  }
  if (review && !direct) {
    step = "reviewer logout";
    const signedOut = await page.evaluate(async () => {
      const response = await fetch("/auth/logout",{method:"POST"});
      const denied = await fetch("/api/enrichment/draft/v1/options",{
        method:"POST",headers:{"Content-Type":"application/json"},body:"{}",
      });
      return response.ok && denied.status===401;
    });
    check(signedOut,"logout");
  }
  check(!blocked.length,"unexpected request");
  return result;
}

const present = process.argv.includes("--present");
const ready = present || process.argv.includes("--ready");
if (review && (!Number.isInteger(review.port) || !/^[a-zA-Z0-9+/]{43}=$/.test(review.pin)))
  throw Error("Invalid local TLS configuration");
const browser = await chromium.launch({headless:!present,args:review ? [
  "--no-proxy-server",
  "--host-resolver-rules=MAP review.test 127.0.0.1:"+review.port+", MAP * ~NOTFOUND",
  "--ignore-certificate-errors-spki-list="+review.pin,
] : []});
try {
  for (const width of ready ? [1440] : [1440,390]) {
    const context = await browser.newContext({
      viewport:present ? null : {width,height:844}, serviceWorkers:"block", acceptDownloads:false,
    });
    const page = await context.newPage();
    page.setDefaultTimeout(90000);
    console.log(await walkthrough(page,ready));
    if (present && !page.isClosed()) await page.waitForEvent("close",{timeout:0});
    await context.close();
  }
} catch (error) {
  // Avoid locator details, request payloads and private page excerpts in logs.
  console.error("Gameplanner rehearsal failed during",step,error.name,"Check the local app and active models.");
  process.exitCode = 1;
} finally {
  await browser.close();
}
