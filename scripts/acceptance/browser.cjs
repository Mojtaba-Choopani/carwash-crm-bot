const assert = require('node:assert/strict');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const BASE = 'http://127.0.0.1:8001';
const WASH_A = 'آزمون ایزوله نظرسنجی ۱۴ الف';
const WASH_B = 'آزمون ایزوله نظرسنجی ۱۴ ب';

async function open(page, route) {
  const url = new URL(route, BASE);
  assert.equal(url.origin, BASE);
  const response = await page.goto(url.href);
  assert.equal(response.headers()['x-appcarwash-preview'], 'acceptance', 'Unverified acceptance preview');
  return response;
}

async function launch() {
  const { chromium } = require(process.env.APPCARWASH_PLAYWRIGHT || 'playwright');
  return chromium.launch({ executablePath: process.env.APPCARWASH_CHROMIUM });
}

async function login(browser, mobile) {
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  page.setDefaultTimeout(5000);
  await open(page, '/');
  await page.locator('input[name=mobile]').fill(mobile);
  await page.locator('form button[type=submit]').first().click();
  const code = (await page.locator('p.info[role=status]').innerText()).match(/([0-9]{5})\s*$/)?.[1];
  assert.ok(code, 'No local OTP was available. Check the allowlist or resend interval.');
  await page.locator('#code').fill(code);
  await page.locator('button[value=verify]').click();
  assert.equal(new URL(page.url()).pathname, '/welcome/');
  const names = (await page.context().cookies(BASE)).map(cookie => cookie.name);
  assert.ok(names.includes('appcarwash_acceptance_session'));
  assert.ok(names.includes('appcarwash_acceptance_session_csrf'));
  return page;
}

async function layout(page, width) {
  await page.setViewportSize({ width, height: 844 });
  assert.ok(await page.evaluate(() => {
    const root = document.documentElement;
    return root.dir === 'rtl' && root.scrollWidth <= innerWidth;
  }), `RTL or horizontal overflow at ${width}px`);
}

async function signature(page, selectors) {
  return page.evaluate(async selectors => {
    await document.fonts.ready;
    return selectors.map(selector => {
      const el = document.querySelector(selector);
      if (!el) return null;
      const style = getComputedStyle(el);
      const { x, y, width, height } = el.getBoundingClientRect();
      return [
        ...[x, y, width, height].map(value => Math.round(value)),
        style.fontFamily, style.fontWeight, style.color, style.backgroundColor, style.direction,
        ...[...el.querySelectorAll('svg path')].map(node => node.getAttribute('d')),
      ];
    });
  }, selectors);
}

async function survey(browser) {
  const anonymous = await browser.newPage();
  await open(anonymous, '/');
  await anonymous.locator('input[name=mobile]').fill('09000000009');
  const blocked = anonymous.waitForResponse(response => response.request().method() === 'POST');
  await anonymous.locator('form button[type=submit]').first().click();
  assert.equal((await blocked).status(), 403);
  await anonymous.close();

  const [first, second, owner] = await Promise.all([
    login(browser, '09000000006'), login(browser, '09000000005'), login(browser, '09000000004'),
  ]);
  await open(owner, '/owner/washes/');
  const washA = await owner.getByRole('link', { name: WASH_A, exact: true }).getAttribute('href');
  const washB = await owner.getByRole('link', { name: WASH_B, exact: true }).getAttribute('href');
  const [washId] = washA.match(/\d+/);
  const summary = page => page.locator('section.panel').filter({ hasText: 'خلاصهٔ نظرسنجی' }).locator('dd');
  await open(owner, washA);
  assert.deepEqual(await summary(owner).allTextContents(), ['4 از ۵', '2']);
  await open(second, `/wash-admin/${washId}/`);
  assert.deepEqual(await summary(second).allTextContents(), ['4 از ۵', '2']);
  assert.equal((await open(second, washB)).status(), 404);
  await open(second, '/customer/surveys/');
  const foreign = await second.locator('main a.entry').filter({ hasText: WASH_A }).first().getAttribute('href');
  assert.equal((await open(first, foreign)).status(), 404);
  await open(first, '/customer/surveys/');
  const receipts = await first.locator('main a.entry').filter({ hasText: WASH_A }).evaluateAll(
    links => links.map(link => link.getAttribute('href')),
  );
  assert.equal(receipts.length, 2);
  for (const [index, rating] of ['۵', '۴'].entries()) {
    await open(first, receipts[index]);
    assert.ok((await first.locator('.panel').innerText()).includes(`امتیاز ثبت‌شده: ${rating} از ۵`));
  }
  await open(first, '/customer/surveys/');
  const route = await first.locator('main a.entry').filter({ hasText: WASH_B }).first().getAttribute('href');
  await open(first, route);
  const isOpen = await first.locator('#survey-form').count() === 1;
  if (isOpen) {
    await first.locator('#survey-form button[type=submit]').click();
    assert.match(await first.locator('.form-error').innerText(), /امتیاز از ۱ تا ۵/);
    await open(first, route);
  }
  for (const width of [360, 390, 430, 768, 1920]) await layout(first, width);

  const reference = await browser.newPage();
  const referencePath = path.resolve(__dirname, '../../reference/ui/index.html');
  await reference.goto(pathToFileURL(referencePath).href);
  await reference.evaluate(({ name, submitted }) => {
    role = 21;
    currentWash().name = name;
    S.rating = submitted ? 4 : 0;
    S.surveySent = submitted;
    start(20);
  }, { name: isOpen ? WASH_B : WASH_A, submitted: !isOpen });
  if (!isOpen) await open(first, receipts[1]);
  const selectors = isOpen
    ? ['.lead', '.hero', '.panel', '.rating', '.rating button', 'textarea', 'form .btn.full']
    : ['.lead', '.hero', '.panel', '.panel .success', '.panel>p'];
  for (const width of [390, 1920]) {
    await layout(first, width);
    await layout(reference, width);
    assert.deepEqual(await signature(first, selectors), await signature(reference, selectors));
  }
  console.log(`Survey PASS: OTP, authorization, summaries, RTL (5 widths), paired ${isOpen ? 'form' : 'receipt'} (2 widths).`);
}

module.exports = { open, launch, login, layout, signature };

if (require.main === module) {
  (async () => {
    assert.equal(process.argv[2], 'survey', 'Select the survey scenario.');
    const browser = await launch();
    try { await survey(browser); } finally { await browser.close(); }
  })().catch(error => {
    console.error(`Acceptance FAIL: ${error.message.split('\n')[0]}`);
    process.exitCode = 1;
  });
}
