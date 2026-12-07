// Tanıtım kaydı: gerçek sunucuda iki kullanıcıyla bütün ekranları gezer, GET yanıtlarını (ve giriş yanıtını) kaydeder.
// Önce yöneticiyle iki bekleyen iş açar (demo onaycının onay kutusu dolu olsun). Kullanım: BASE ADMIN_PW DEMO_PW OUT
import { writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
// Playwright, tarayıcı testinin kilitli kopyasından (tests/ui) yüklenir; yoksa NODE_PATH'ten.
const require = createRequire(new URL('../../tests/ui/package.json', import.meta.url));
const { chromium } = require('playwright');
const { BASE, ADMIN_PW, DEMO_PW, OUT } = process.env;
const browser = await chromium.launch();
const rec = {};

async function session(user, pw) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  const store = rec[user] = {};
  page.on('response', async (r) => {
    const u = new URL(r.url());
    const m = r.request().method();
    if (!u.pathname.startsWith('/api/') || !(m === 'GET' || (m === 'POST' && u.pathname === '/api/session'))) return;
    try { store[`${m} ${u.pathname}${u.search}`] = { s: r.status(), b: await r.json() }; } catch { /* gövdesiz */ }
  });
  await page.goto(`${BASE}/`);
  await page.getByLabel('Kullanıcı adı').fill(user);
  await page.getByLabel('Parola').fill(pw);
  await page.getByRole('button', { name: 'Giriş' }).click();
  await page.getByRole('heading', { name: 'Genel bakış' }).waitFor();
  const csrf = store['POST /api/session'].b.csrf;
  const get = async (path) => {
    const r = await page.request.get(`${BASE}${path}`);
    try { store[`GET ${path}`] = { s: r.status(), b: await r.json() }; } catch { /* yok */ }
    return store[`GET ${path}`]?.b;
  };
  const post = async (path, body) => {
    const r = await page.request.post(`${BASE}${path}`, { data: body, headers: { 'X-CSRF-Token': csrf } });
    if (!r.ok()) console.log(`uyarı: ${path} ${r.status()} ${await r.text()}`);
    return r.ok() ? r.json() : null;
  };
  const visit = async (hash) => {
    await page.evaluate((x) => { location.hash = x; }, hash);
    await page.waitForTimeout(150);
    await page.waitForLoadState('networkidle');
    await page.waitForTimeout(250);
  };
  return { ctx, page, store, get, post, visit };
}

async function crawl(s) {
  const routes = ['#/genel', '#/onay', '#/baglantilar', '#/yeni', '#/oneriler', '#/oneriler?durum=dismissed',
    '#/oneriler?durum=resolved', '#/katalog', '#/uygulamalar', '#/talepler', '#/talepler?durum=done',
    '#/talepler?durum=failed', '#/talepler?durum=rejected', '#/ajanlar', '#/katilim', '#/denetim', '#/yonetim',
    '#/bildirimler', '#/parola'];
  for (const t of ['request', 'subscription', 'agent', 'user', 'contract', 'suggestion']) routes.push(`#/denetim?tur=${t}`);
  const contracts = (await s.get('/api/contracts')).items;
  for (const c of contracts) routes.push(`#/sozlesme/${c.id}`);
  const subs = (await s.get('/api/subscriptions')).items;
  for (const x of subs) routes.push(`#/baglanti/${x.id}`, `#/yeni?modify=${x.id}`, `#/yeni?migrate=${x.id}`);
  for (const st of ['open', 'done', 'failed', 'rejected']) {
    for (const r of (await s.get(`/api/requests?status=${st}`))?.items || []) routes.push(`#/talep/${r.id}`);
  }
  for (const a of (await s.get('/api/apps')).items) routes.push(`#/uygulama/${a.key}`);
  for (const o of (await s.get('/api/onboarding'))?.items || []) await s.get(`/api/onboarding/${o.id}`);
  for (const r of [...new Set(routes)]) await s.visit(r);
  // Sihirbaz ve etki analizi: kişinin seçimine göre değişen okumalar önceden kaydedilir.
  const envs = ['test', 'uretim'];
  for (const a of (await s.get('/api/apps')).items) for (const e of envs) await s.get(`/api/contracts?app=${a.key}&env=${e}`);
  for (const c of contracts) {
    const d = await s.get(`/api/contracts/${c.id}`);
    for (const o of d.content.objects) {
      await s.get(`/api/contracts/${c.id}/impact?object=${encodeURIComponent(o.name)}`);
      for (const col of o.columns) await s.get(`/api/contracts/${c.id}/impact?object=${encodeURIComponent(o.name)}&column=${encodeURIComponent(col.name)}`);
    }
  }
  await s.get('/api/audit/verify');
}

// 1) Yönetici: bekleyen işler (kişisel veri içeren yeni bağlantı talebi; sınıf düşürme önerisi), sonra gezinti.
const admin = await session('yonetici', ADMIN_PW);
const grcTest = (await admin.get('/api/contracts?app=grc&env=test')).items.find((c) => c.schema === 'grc_share_v1');
await admin.page.request.put(`${BASE}/api/contracts/${grcTest.id}/columns/control/owner/classification`, {
  data: { classification: 'internal', note: 'Kontrol sahibi alanı ekip adı taşıyor, kişi değil' },
  headers: { 'X-CSRF-Token': admin.store['POST /api/session'].b.csrf } });
await admin.post('/api/requests', { kind: 'create', justification: 'Risk kaydında sorumlu kişinin adını göstermek',
  spec: { consumer: 'grc', producer: 'evren', env: 'uretim', schema: 'share_v1',
    selection: { ci: ['sys_id', 'name', 'sys_class_name', 'owned_by_name'] }, local_schema: 'evren',
    reader_roles: ['tedarik_app'], connection_limit: 10, auth: 'scram',
    purpose: 'Risk kaydında CI sahibinin adını göstermek (GRC risk modülü; KVKK envanterine girer)', scope: {} } });
await crawl(admin);
await admin.ctx.close();
// 2) Demo onaycı: aynı ekranlar, kendi onay kutusu ve bildirimleriyle.
const demo = await session('demo.onayci', DEMO_PW);
await crawl(demo);
await demo.ctx.close();
await browser.close();
await writeFile(OUT, JSON.stringify(rec));
console.log(Object.entries(rec).map(([u, s]) => `${u}: ${Object.keys(s).length} yanıt`).join(' · '));
