import { strict as assert } from "node:assert";
import { randomUUID } from "node:crypto";
import { chromium } from "playwright";
import { createServer } from "vite";

process.env.VITE_API_BASE_URL = "";
process.env.VITE_GOOGLE_CLIENT_ID = " ";
const vite = await createServer({server:{host:"127.0.0.1",port:5278}});
let browser;
try {
  await vite.listen();
  browser = await chromium.launch({executablePath:process.env.CHROME_PATH || undefined});
  const page = await browser.newPage();
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.addInitScript(() => localStorage.setItem("finmate_token", "test-only"));
  const session = randomUUID();
  const jobs = new Map();
  const prompt = "How much did I spend on food?";
  const answer = "You spent INR 123 on food.";
  await page.route("**/api/**", async route => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const json = data => route.fulfill({json:data});
    if (path === "/api/users/me") return json({id:"tester",email:"test@example.org"});
    if (path === "/api/chat/jobs" && req.method() === "POST") {
      const id = randomUUID();
      jobs.set(id,{id,request:req.postDataJSON(),stage:"Checking records"});
      return json({id});
    }
    if (path.startsWith("/api/chat/jobs/")) {
      if (path.endsWith("/events")) return route.fulfill({status:200,contentType:"application/x-ndjson",
        body:JSON.stringify({stage:"Checking records",draft:"Reviewing your spending…"})+"\n"});
      const job = jobs.get(path.split("/").pop());
      if (req.method()==="DELETE") job.cancelled=true;
      return json(job);
    }
    if (path==="/api/transactions") return json([{id:"tx",occurred_on:"2026-01-01",amount:"-123.00",currency:"INR",category:"Food",description:"Cafe"}]);
    if (["/api/conversations","/api/budgets","/api/finance/plans","/api/portfolio/summary"].includes(path)) return json([]);
    errors.push(path);
    return route.fulfill({status:404});
  });
  await page.goto(new URL("/chat",vite.resolvedUrls.local[0]).href);
  const composer = page.getByLabel("Message FinMate");
  const send = async message => {
    await composer.fill(message);
    await composer.press("Enter");
    await page.getByText("Checking records").waitFor();
  };
  await send(prompt);
  await page.getByText("Reviewing your spending…").waitFor();
  await page.getByRole("button",{name:"New chat",exact:true}).click();
  await page.locator(".conversation-btn").filter({hasText:prompt}).click();
  await page.getByText("Checking records").waitFor();
  await page.reload();
  await page.getByText("Checking records").waitFor();
  assert.equal(jobs.size,1);
  const job = [...jobs.values()][0];
  job.result = {session_id:session,message_id:randomUUID(),agent:"budget_planner",reply:answer,metadata:{
    chart:JSON.stringify([["INR","Food","75"],["INR","Travel","25"],["USD","Food","30"]]),
    period_start:"2026-01-01",period_end:"2026-01-07"}};
  await page.getByText(answer,{exact:true}).waitFor();
  await page.getByRole("button",{name:"Show shares"}).click();
  await page.getByText("75.0%",{exact:true}).waitFor();
  await page.getByLabel("Chart currency").selectOption("USD");
  await page.getByText("USD 30.00",{exact:true}).waitFor();
  assert.match(await page.getByText(/View expenses for this period/).getAttribute("href"),/currency=USD&start=2026-01-01&end=2026-01-07/);
  await send("And last week?");
  await page.getByRole("button",{name:"Stop",exact:true}).click();
  await page.getByText(/Reply stopped/).waitFor();
  assert.equal(await composer.inputValue(),"And last week?");
  await page.getByRole("button",{name:"Dark mode"}).click();
  await page.getByRole("link",{name:"Transactions",exact:true}).click();
  await page.setViewportSize({width:390,height:844});
  await page.getByText("Cafe",{exact:true}).waitFor();
  assert.equal(await page.evaluate(()=>document.documentElement.dataset.theme),"dark");
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth > innerWidth),false);
  await page.getByRole("link",{name:"Portfolio",exact:true}).click();
  await page.getByRole("heading",{name:"Portfolio",exact:true}).waitFor();
  await page.getByLabel("Ticker",{exact:true}).waitFor();
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth > innerWidth),false);
  assert.deepEqual(errors,[]);
  console.log("Chat recovery, streaming, charts, cancellation, theme, mobile ledger and portfolio passed.");
} finally {
  await browser?.close();
  await vite.close();
}
