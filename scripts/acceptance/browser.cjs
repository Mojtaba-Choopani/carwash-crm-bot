const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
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

async function login(browser, mobile, destination = '/welcome/') {
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  page.setDefaultTimeout(5000);
  await open(page, '/');
  await page.locator('input[name=mobile]').fill(mobile);
  await page.locator('form button[type=submit]').first().click();
  const code = (await page.locator('p.info[role=status]').innerText()).match(/([0-9]{5})\s*$/)?.[1];
  assert.ok(code, 'No local OTP was available. Check the allowlist or resend interval.');
  await page.locator('#code').fill(code);
  await page.locator('button[value=verify]').click();
  const landed = new URL(page.url()).pathname;
  assert.equal(landed, destination, `Login destination: expected ${destination}, reached ${landed}`);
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
    login(browser, '09000000006', '/customer/'), login(browser, '09000000005'), login(browser, '09000000004'),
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

async function customerPanel(browser) {
  const [customer, other] = await Promise.all([
    login(browser, '09000000006', '/customer/'), login(browser, '09000000005'),
  ]);
  const profile = '/customer/profile/';
  const washes = '/customer/washes/';
  const name = await customer.locator('.banner h2').innerText();
  assert.deepEqual((await customer.locator('nav a').allTextContents()).map(text => text.trim()),
    ['خانه', 'کارواش‌ها', 'پیام‌ها', 'حساب من']);
  await open(customer, washes);
  const panels = customer.locator('main .panel');
  assert.deepEqual(await panels.locator('h3').allTextContents(), [WASH_A, WASH_B]);
  assert.deepEqual(await panels.locator('.customer-visit-count b').allTextContents(), ['۲ مرتبه', '۱ مرتبه']);
  const detail = await panels.nth(1).locator('a.btn').getAttribute('href');
  assert.equal((await open(other, detail)).status(), 404, 'Customer can open another membership.');
  await open(customer, detail);
  const route = new URL(await customer.getByRole('link', { name: 'مسیریابی کارواش' }).getAttribute('href'));
  assert.equal(route.origin + route.pathname, 'https://www.google.com/maps/dir/', 'Directions route changed.');
  assert.equal(route.searchParams.get('destination'), '35.700000,51.400000', 'Directions coordinates changed.');
  const preference = customer.getByRole('switch');
  const before = await preference.getAttribute('aria-checked');
  await preference.click();
  await customer.getByRole('switch', { checked: before !== 'true' }).waitFor();
  await preference.click();
  await customer.getByRole('switch', { checked: before === 'true' }).waitFor();
  await open(customer, '/customer/surveys/');
  assert.ok(await customer.locator('main .entry').count() >= 3);

  const reference = await browser.newPage();
  await reference.goto(pathToFileURL(path.resolve(__dirname, '../../reference/ui/index.html')).href);
  const screens = [
    { id: 21, route: '/customer/', selectors: ['.banner', '.banner .art', '.banner small', '.banner h2', '.banner p', '.banner > :last-child', 'main .entry', 'main .entry .badge'] },
    { id: 22, route: profile, selectors: ['.lead', '.hero', '.panel', '.field', '.field input', '.panel .btn'] },
    { id: 23, route: washes, selectors: ['.lead', '.hero', '.panel', '.panel h3', '.panel > div:nth-of-type(2)', '.panel .row', '.panel .btn'] },
    { id: 24, route: detail, selectors: ['.lead', '.hero', '.panel h3', '.panel > div:nth-of-type(1)', '.map svg', '.switch'] },
  ];
  const differences = [];
  for (const screen of screens) {
    await open(customer, screen.route);
    await reference.evaluate(({ id, name, washA, washB, enabled }) => {
      role = 21;
      S.customer.name = name;
      S.washes[0].name = washA;
      S.washes[1].name = washB;
      S.washes[0].status = S.washes[1].status = -1;
      S.washes[1].desc = '';
      S.washes[1].address = 'نشانی نمونه';
      S.washes[1].loc = '35.700000,51.400000';
      for (let index = 0; index < S.washes.length; index++) {
        Object.assign(getCustomerWashRecord(S.customer.mobile, index, true), {
          joined: index < 2, visits: 2 - index, notify: enabled,
        });
      }
      start(id);
      S.selectedWash = 1;
      render();
    }, { id: screen.id, name, washA: WASH_A, washB: WASH_B, enabled: before === 'true' });
    for (const width of [360, 390, 430, 768, 1920]) {
      await layout(customer, width);
      if (![390, 1920].includes(width)) continue;
      await layout(reference, width);
      const actual = await signature(customer, screen.selectors);
      const expected = await signature(reference, screen.selectors);
      for (const [index, selector] of screen.selectors.entries()) {
        assert.ok(actual[index] && expected[index], `UI-${screen.id} missing ${selector} at ${width}px`);
        // The extra latest-visit row moves content after status on UI-024.
        const [x, y, w, h, ...styles] = actual[index];
        const [refX, refY, refW, refH, ...refStyles] = expected[index];
        const label = `UI-${screen.id} ${selector} at ${width}px`;
        if (JSON.stringify(styles) !== JSON.stringify(refStyles)) differences.push(`${label}: style or SVG mismatch`);
        if ([x - refX, w - refW, h - refH].some(difference => Math.abs(difference) > 2)) {
          differences.push(`${label}: geometry ${[x, y, w, h]} / ${[refX, refY, refW, refH]}`);
        }
        if (screen.id !== 24 || index < 4) {
          if (Math.abs(y - refY) > 2) differences.push(`${label}: vertical offset ${y} / ${refY}`);
        }
      }
    }
  }
  console.log('Customer navigation, visits, surveys, directions, preferences, and RTL (5 widths) PASS.');
  if (!differences.length) console.log('Customer UI PASS: 4 screens paired for layout/styles/SVG at 2 widths.');
  else console.log(`Customer UI differences: ${differences.join(' | ')}`);
  assert.equal(differences.length, 0, 'Paired customer UI geometry/styles differ from the reference.');
}

async function customerMobile(browser, expectedSource) {
  const launcher = path.join(__dirname, 'preview.ps1');
  const { mobile: source, alternate: target, alternate_occupied: occupied } = JSON.parse(execFileSync(
    'powershell.exe', ['-NoProfile', '-File', launcher, '-Action', 'MobileFixture'],
    { encoding: 'utf8', timeout: 15000 },
  ));
  if (expectedSource !== undefined) assert.equal(source, expectedSource, 'Source does not match the current fixture number.');
  assert.ok(!occupied, 'The alternate fixture number already belongs to a different account.');
  const profile = '/customer/profile/';
  const change = await login(browser, source);
  await open(change, profile);
  await change.locator('[name=mobile]').fill(target);
  await change.getByRole('button', { name: 'ذخیره تغییرات' }).click();
  const code = (await change.locator('p.info[role=status]').innerText()).match(/([0-9]{5})\s*$/)?.[1];
  assert.ok(code, 'No local mobile-change code was available.');
  await change.locator('#code').fill(code === '00000' ? '00001' : '00000');
  await change.locator('button[value=verify]').click();
  assert.match(await change.locator('#code-error').innerText(), /نادرست یا منقضی/);
  await change.locator('#code').fill(code);
  await change.locator('button[value=verify]').click();
  assert.equal(new URL(change.url()).pathname, profile);
  assert.equal(await change.locator('[name=mobile]').inputValue(), target);
  assert.equal((await open(change, '/wash-admin/')).status(), 200);
  console.log('Customer mobile change PASS: wrong code, verified number, and retained wash-admin access.');
}

async function customerStatusTimer(browser) {
  const page = await browser.newPage();
  const fixture = `${BASE}/__status-timer-check__`;
  let loads = 0;
  await page.route(fixture, route => {
    loads += 1;
    return route.fulfill({
      contentType: 'text/html; charset=utf-8',
      body: loads === 1
        ? '<div data-wash-status-ms="1500"><span data-wash-status-age></span></div>'
          + '<div data-wash-status-ms="60000"><span data-wash-status-age></span></div>'
          + '<script src="/static/js/customer-wash-status.js" defer></script>'
        : '<p>وضعیت اعلام نشده است</p>',
    });
  });
  const scriptResponse = page.waitForResponse(response => response.url().endsWith('/js/customer-wash-status.js'));
  await page.goto(fixture);
  const script = await scriptResponse;
  assert.equal(script.status(), 200);
  assert.equal(script.headers()['x-appcarwash-preview'], 'acceptance');
  await page.getByText('وضعیت اعلام نشده است').waitFor({ timeout: 5000 });
  assert.equal(loads, 2);
  console.log('Customer status timer PASS: the first expiring report revalidated the open list.');
}

async function groupMessages(browser) {
  const owner = await login(browser, '09000000004');
  await open(owner, '/owner/washes/');
  await owner.getByRole('link', {name: WASH_A, exact: false}).first().click();
  await owner.getByRole('link', {name: /مدیریت مشتریان/}).first().click();
  await owner.locator('.customer-group-active').getByRole('link', {name: 'ارسال پیام'}).click();
  await owner.getByRole('heading', {name: 'ارسال پیام گروهی'}).waitFor();
  for (const width of [390, 1280]) await layout(owner, width);
  const composer = owner.locator('#id_body');
  await composer.fill('  آ🧽  ');
  assert.equal(await owner.locator('#message-counter').innerText(), '۲ کاراکتر');

  const workerPage = await browser.newPage();
  await open(workerPage, '/');
  const [worker] = await Promise.all([
    workerPage.context().waitForEvent('serviceworker', {timeout: 5000}),
    workerPage.evaluate(async () => {
      await navigator.serviceWorker.register('/push-worker.js');
      await navigator.serviceWorker.ready;
    }),
  ]);
  const evidence = await worker.evaluate(async () => {
    const displayed = [];
    self.registration.showNotification = async (title, options) => { displayed.push({title, options}); };
    async function deliver(id) {
      let completed;
      const event = new Event('push');
      event.data = {json: () => ({delivery: id})};
      event.waitUntil = result => { completed = result; };
      self.dispatchEvent(event);
      await completed;
    }

    await deliver('1');
    const refused = displayed.length === 0;
    const route = '/customer/messages/promotions/01234567-0123-0123-0123-0123456789ab/';
    self.fetch = async () => new Response(JSON.stringify({url: route}), {status: 200});
    await deliver('1');
    return {refused, displayed};
  });
  assert.equal(evidence.refused, true);
  assert.equal(evidence.displayed.length, 1);
  assert.equal(evidence.displayed[0].options.tag, 'delivery-1');
  assert.equal(evidence.displayed[0].options.body, 'پیام جدیدی در برنامه دارید.');
  console.log(`Section 17 composer: ${new URL(owner.url()).pathname}`);
  await owner.context().close();
  await workerPage.context().close();
  console.log('Section 17 PASS: scoped RTL DOM and counter, real anonymous worker gate and simulated Push display.');
}

module.exports = { open, launch, login, layout, signature };

if (require.main === module) {
  (async () => {
    const scenario = {
      survey, customer: customerPanel, 'customer-mobile': customerMobile, 'customer-status': customerStatusTimer,
      'group-messages': groupMessages,
    }[process.argv[2]];
    assert.ok(scenario, 'Select survey, customer, customer-mobile, customer-status or group-messages.');
    const browser = await launch();
    try { await scenario(browser, process.argv[3]); } finally { await browser.close(); }
  })().catch(error => {
    const source = error.stack?.split('\n').find(line => line.includes('browser.cjs:'));
    console.error(`Acceptance FAIL: ${error.message.split('\n')[0]}${source ? ` (${source.trim()})` : ''}`);
    process.exitCode = 1;
  });
}
