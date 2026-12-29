// Run on a disposable local workspace. No production data, model or external page is used.
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {once} from "node:events";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import {setTimeout as delay} from "node:timers/promises";
import puppeteer from "puppeteer-core";

const temp = await fs.mkdtemp(path.join(os.tmpdir(), "outerloop-ui-"));
const bundle = process.argv[2];
const cmd = bundle ? ["python", "-I", "-S", "-X", "utf8", path.resolve(bundle)] : ["outerloop", "workbench"];
const server = spawn(cmd[0], [...cmd.slice(1), "--workspace", path.join(temp, "data"), "--no-browser"], {
  stdio: ["ignore", "pipe", "pipe"]
});
let serverErrors = "";
server.stderr.on("data", chunk => { serverErrors = (serverErrors + chunk).slice(-16384); });
server.stderr.pipe(process.stderr);
const downloads = path.join(temp, "downloads");
let browser;
try {
  const [chunk] = await once(server.stdout, "data", {signal: AbortSignal.timeout(30000)});
  const address = new URL(chunk.toString().trim().split(/\s+/)[1]);
  assert.equal(address.hostname, "127.0.0.1");
  assert.ok(address.hash.length > 15);
  const options = process.env.CHROME_BIN ? {executablePath:process.env.CHROME_BIN} : {channel:"chrome"};
  browser = await puppeteer.launch({ ...options, headless:true, pipe:true,
    args:["--disable-dev-shm-usage", "--no-sandbox"] });
  const page = await browser.newPage();
  page.setDefaultTimeout(90000);
  const errors = [];
  const origin = address.origin;
  page.on("pageerror", e => errors.push(e.name));
  page.on("response", r => { if (r.status() >= 400) errors.push(r.status()); });
  await page.setRequestInterception(true);
  page.on("request", req => {
    const url = new URL(req.url());
    if (url.origin !== origin) {
      errors.push("unexpected origin");
      void req.abort();
    } else void req.continue();
  });
  const cdp = await page.createCDPSession();
  await fs.mkdir(downloads);
  await cdp.send("Page.setDownloadBehavior", {behavior:"allow", downloadPath:downloads});
  const visible = s => page.waitForSelector(s, {visible:true});
  const read = s => page.$eval(s, el => el.textContent);
  const idle = async () => {
    await page.waitForSelector("#busy", {hidden:true});
    assert.ok(await page.$eval("#error", el => el.hidden), await read("#error"));
  };
  const click = async s => {await visible(s); await page.click(s); await idle();};
  const step = async n => {
    await visible("#journey");
    await page.waitForFunction(x => document.querySelector("#position").textContent.endsWith(x + " / 05"), {}, n);
    await idle();
  };
  async function download(prefix, extension) {
    for (let i = 0; i < 100; i++){
      const name = (await fs.readdir(downloads)).find(n => n.startsWith("OuterLoop-"+prefix) && n.endsWith(extension));
      if(name) {
        const data = await fs.readFile(path.join(downloads, name), "utf8");
        if (!data.length) {await delay(100);continue;}
        assert.ok(!data.includes(address.hash.slice(1)) && !data.includes("LOCAL_REVIEW_ONLY"));
        return data;
      }
      await delay(100);
    }
    throw Error("export missing: "+prefix);
  }
  const snap = async name => {
    if (process.env.UI_SHOTS) await page.screenshot({path:path.join(process.env.UI_SHOTS, name+".png")});
  };
  await page.setViewport({width:1360,height:940});
  await page.goto(address.href);
  await idle();
  await snap("home");
  await click("#introGuide");
  await snap("guide");
  await click("#beginGuide");
  await step("01");
  await snap("review");
  await click("#guideGo");
  assert.equal(await page.$eval("#filter", e => e.value), "critical");
  await click("#reviewNow");
  await page.type("#note","LOCAL_REVIEW_ONLY");
  await click("#confirm");
  await step("02");
  assert.equal(await read("#active"), "v4");
  await click("#guideGo");
  await page.select("#target","v2");
  await page.type("#note","LOCAL_REVIEW_ONLY");
  await click("#confirm");
  await step("03");
  assert.equal(await read("#active"), "v2");
  await click("#assessment");
  assert.match(await download("review-", ".html"), /当前生效 v2/);
  await page.reload();
  await step("03");
  console.log("Guided approval, rollback, report and reload PASS");

  await click("#guideGo");
  assert.match(await read("#locations"), /第 2 行 第 1 句/);
  assert.match(await read("#draftVerdict"), /冲突/);
  assert.ok(await page.$eval("#saveDraft",e=>e.disabled));
  await snap("conflict");
  await click("#fixExample");
  assert.match(await read("#draftVerdict"), /通过/);
  await click("#saveDraft");
  await step("04");
  await click("#guideGo");
  await step("05");
  assert.equal(await read("#active"), "v5");
  assert.equal(await read("#status"), "已拦截");
  await click("#guideGo");
  await snap("regressions");
  assert.equal(await read("#cmpGain"), "+0.069");
  assert.equal(await page.$$eval("#comparisonRows tbody tr",rows=>rows.length),2);
  await click("#pairReport");
  const html = await download("comparison-",".html");
  for(const expected of ["综合评估报告","跨实验对比","−0.200","−0.120","证据索引"])assert.ok(html.includes(expected),expected);
  assert.ok(!/<script/i.test(html));
  if (process.env.UI_SHOTS) await fs.writeFile(path.join(process.env.UI_SHOTS,"sample.html"),html);
  await click("#wrapFeedback");
  await page.select("#experienceRating","needed_help");
  await page.type("#experienceNote","test-feedback");
  await click("#saveFeedback");
  const record=JSON.parse(await download("exercise-", ".json"));
  assert.equal(record.operator_feedback.note, "test-feedback");
  assert.equal(record.record.real_model_verified,false);
  assert.equal(record.record.comparison.regressed,2);
  assert.equal(record.record.comparison.critical_regressions,1);
  assert.equal(record.record.draft_sha256.length,64);
  assert.ok(record.record.approved && record.record.rolled_back && record.record.blocked);
  console.log("Guided draft, critical block, matched static report and local feedback PASS");

  await click("#endGuide");
  await page.setViewport({width:390,height:844,isMobile:true,deviceScaleFactor:1});
  await page.reload();
  await idle();
  await click("#guideMenu");
  await click("#resumeChoice summary");
  const value = await page.$eval("#trialChoice",el=>el.options[1].value);
  await page.select("#trialChoice",value);
  await click("#resumeGuide");
  await step("05");
  await snap("mobile");
  await click("#guideGo");
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),390);
  assert.deepEqual(errors,[]);
  assert.doesNotMatch(serverErrors,/Traceback|BrokenPipeError|ConnectionResetError/);
  console.log("Mobile resume and zero off-origin requests PASS");
} finally {
  if(browser) await browser.close();
  if(server.exitCode===null && !server.signalCode) {
    const exited=once(server,"exit");
    server.kill();
    await exited;
  }
  // The fixture intentionally seals its evidence trees. Only unseal this
  // process's disposable directories after both server and browser have exited.
  const entries=await fs.readdir(temp,{recursive:true,withFileTypes:true});
  for (const entry of entries) {
    if (entry.isDirectory()) await fs.chmod(path.join(entry.parentPath,entry.name),0o700);
  }
  await fs.rm(temp,{recursive:true,force:true});
}
