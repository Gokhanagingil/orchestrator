// Tarayıcı testi (Playwright): giriş, gezinme, bağlantı sihirbazı → talep, demo onaycıyla dört göz (talep, ayar, sınıf
// düşürme), katılım analizi, klavye, mobilde yatay taşma, konsol/CSP hatası yok. Kullanım: BASE=… ADMIN_PW=… DEMO_PW=… node tests/ui/smoke.mjs
import { createRequire } from 'node:module';
import { readFile } from 'node:fs/promises';
const require = createRequire(import.meta.url);
const { chromium } = require('playwright');

const BASE = process.env.BASE;
const SHOTS = process.env.SHOT_DIR || '';
const problems = [];
const fail = (m) => { throw new Error(m); };
const step = (m) => console.log(`• ${m}`);

function watch(page) {
  page.on('console', (msg) => {
    // Oturumsuz /api/session ve hatalı giriş 401 döner; tarayıcının bunu konsola yazması beklenen davranış.
    if (msg.type() === 'error' && !/status of 401/.test(msg.text())) problems.push(`konsol: ${msg.text()}`);
  });
  page.on('pageerror', (err) => problems.push(`sayfa hatası: ${err.message}`));
}

async function login(page, user, pw) {
  await page.goto(`${BASE}/#/genel`);
  await page.getByLabel('Kullanıcı adı').fill(user);
  await page.getByLabel('Parola').fill(pw);
  await page.getByRole('button', { name: 'Giriş' }).click();
  await page.getByRole('heading', { name: 'Genel bakış' }).waitFor();
}

async function noOverflow(page, label) {
  const { sw, iw } = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, iw: window.innerWidth }));
  if (sw > iw + 1) fail(`${label}: yatay taşma (${sw} > ${iw})`);
}

const browser = await chromium.launch();
try {
  // 1) Yönetici: klavye, genel bakış, sihirbaz, talep.
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  watch(page);
  await page.goto(`${BASE}/`);
  await page.getByRole('heading', { name: 'ESM Orkestratör' }).waitFor();
  const focused = () => page.evaluate(() => {
    const el = document.activeElement;
    return el ? (el.labels?.[0]?.textContent || el.textContent || '').trim() : '';
  });
  if (await focused() !== 'Kullanıcı adı') fail('giriş ekranında odak kullanıcı adında olmalı');
  for (const want of ['Parola', 'Giriş']) {
    await page.keyboard.press('Tab');
    if (await focused() !== want) fail(`Tab sırası bozuk: "${want}" bekleniyordu, odak: ${await focused()}`);
  }
  await page.getByLabel('Kullanıcı adı').focus();
  await page.keyboard.press('Shift+Tab');
  if (await focused() !== 'İçeriğe geç') fail(`"İçeriğe geç" bağlantısı klavyeyle ulaşılabilir olmalı, odak: ${await focused()}`);
  const skipLeft = await page.locator('a.skip').evaluate((el) => el.getBoundingClientRect().left);
  if (skipLeft < 0) fail('"İçeriğe geç" odaklanınca görünür olmalı');
  step('klavye: odak sırası ve "İçeriğe geç" bağlantısı');
  await page.getByLabel('Kullanıcı adı').fill('yonetici');
  await page.getByLabel('Parola').fill('yanlis-parola-deneme');
  await page.getByRole('button', { name: 'Giriş' }).click();
  await page.getByRole('alert').filter({ hasText: 'hatalı' }).waitFor();
  step('hatalı giriş: genel ileti');
  await login(page, 'yonetici', process.env.ADMIN_PW);
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/01-genel-bakis.png`, fullPage: true });
  step('genel bakış');

  for (const [hash, title] of [['katalog', 'Katalog'], ['uygulamalar', 'Uygulamalar'], ['ajanlar', 'Ajanlar'], ['oneriler', 'Öneriler'],
    ['talepler', 'Talepler'], ['denetim', 'Denetim izi'], ['yonetim', 'Yönetim'], ['katilim', 'Katılım analizi'], ['baglantilar', 'Bağlantılar']]) {
    await page.goto(`${BASE}/#/${hash}`);
    await page.getByRole('heading', { name: title, exact: true }).waitFor();
  }
  step('bütün ekranlar açıldı');

  await page.goto(`${BASE}/#/katalog`);
  await page.getByRole('link', { name: 'share_v1' }).first().click();
  await page.getByRole('heading', { name: /evren · share_v1/ }).waitFor();
  await page.getByRole('button', { name: 'ci görünümünü kaldırırsam ne olur?' }).click();
  await page.getByText('Hiçbir bağlantı etkilenmez.').waitFor();
  step('sözleşme ayrıntısı ve etki analizi');

  // Sürüm geçişi (ADR-0018): üretici sahibi kapanış tarihi verir; tüketici geçişi sihirbazla, eski seçimle başlatır.
  const grcTest = await (await page.request.get(`${BASE}/api/contracts?app=grc&env=test`)).json();
  const v1 = grcTest.items.find((c) => c.schema === 'grc_share_v1');
  const migSid = (await (await page.request.get(`${BASE}/api/contracts/${v1.id}/migration`)).json()).subscriptions[0].id;
  await page.goto(`${BASE}/#/sozlesme/${v1.id}`);
  await page.getByRole('heading', { name: 'Sürüm geçişi' }).waitFor();
  await page.getByRole('link', { name: 'grc_share_v2' }).first().waitFor();
  await page.getByText('Üretici henüz kapanış tarihi vermedi.').first().waitFor();
  await page.getByRole('button', { name: 'Kapanış tarihini kaydet' }).click();
  await page.getByText('Kapanış tarihi kaydedildi; tüketicilere öneri düşer.').waitFor();
  await page.getByText(/Eski sürümün kapanış tarihi \d{2}\.\d{2}\.\d{4} \((89|90|91) gün kaldı\)/).first().waitFor();
  await page.getByRole('columnheader', { name: 'Son okuma' }).waitFor();          // "taşıma bitti mi?" (ADR-0020)
  await page.getByRole('cell', { name: '3 gün önce', exact: true }).waitFor();
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/07-surum-gecisi.png`, fullPage: true });
  await page.getByRole('link', { name: 'Geçişi başlat' }).click();
  await page.getByRole('heading', { name: 'Yeni sürüme geçiş' }).waitFor();
  await page.getByText('Sürüm geçişi: grc_share_v1 → grc_share_v2.').waitFor();
  await page.getByText(/Yeni sürümde olmayan sütunlar: /).waitFor();
  if (!(await page.locator('input[type=checkbox]:checked').count())) fail('geçiş sihirbazı eski seçimi getirmedi');
  step('sürüm geçişi: kapanış tarihi verildi, geçiş sihirbazı eski seçimle açıldı');

  // Kullanım ölçümü (ADR-0020): bağlantı ekranında son okuma.
  await page.goto(`${BASE}/#/baglanti/${migSid}`);
  await page.getByText('Son okuma').waitFor();
  await page.getByText(/\d{2}\.\d{2}\.\d{4}.* \(3 gün önce\)/).waitFor();
  step('kullanım ölçümü: bağlantı ekranında son okuma');

  // Sınıf düşürmenin dört gözü (ADR-0022): üretici sahibi kişisel veriyi düşürmek ister; öneri güvenlik onayına gider,
  // o zamana kadar eski sınıf geçerli kalır.
  await page.goto(`${BASE}/#/sozlesme/${v1.id}`);
  const ownerSel = page.getByLabel('risk.owner veri sınıfı', { exact: true });
  if ((await ownerSel.inputValue()) !== 'personal') fail('GRC risk.owner kişisel veri sayılmadı');
  await ownerSel.selectOption('internal');
  await page.getByRole('dialog').getByLabel('Gerekçe').fill('kısa');
  await page.getByRole('dialog').getByRole('button', { name: 'Onaya gönder' }).click();
  await page.getByText('Neden artık daha düşük sınıfta olduğunu yazın (en az 10 karakter).').waitFor();
  await page.getByRole('dialog').getByLabel('Gerekçe').fill('Ad yerine rol kodu taşıyor (GRC beyanı)');
  await page.getByRole('dialog').getByRole('button', { name: 'Onaya gönder' }).click();
  await page.getByText('Düşürme güvenlik onayına gönderildi; onaylanana kadar eski sınıf geçerli.').waitFor();
  await page.getByText(/→ İç düşürmesi \(yonetici\)/).waitFor();
  if ((await ownerSel.inputValue()) !== 'personal') fail('sınıf düşürme onaysız uygulandı');
  if (!(await page.getByRole('button', { name: 'Geri çek' }).count())) fail('öneren geri çekme düğmesini görmüyor');
  if (await page.getByRole('link', { name: 'Karar ver' }).count()) fail('öneren kendi düşürmesine karar verebiliyor görünüyor');
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/08-sinif-dusurme.png`, fullPage: true });
  step('sınıf düşürme: öneri güvenlik onayına gitti, eski sınıf (kişisel) geçerli');

  await page.goto(`${BASE}/#/yeni`);
  await page.getByLabel('Ortam').selectOption('uretim');
  await page.getByLabel('Veriyi okuyacak uygulama (tüketici)').selectOption('itsm');
  await page.getByLabel('Veriyi paylaşan uygulama (üretici)').selectOption('evren');
  await page.getByRole('button', { name: 'İleri' }).click();
  await page.getByText('share_v1').first().waitFor();
  await page.getByRole('button', { name: 'İleri' }).click();
  await page.getByRole('heading', { name: 'Hangi sütunlar gerekli?' }).waitFor();
  for (const col of ['sys_id', 'name', 'sys_class_name']) {
    await page.locator('fieldset', { hasText: /^ci —/ }).first().locator(`input[value="${col}"]`).check();
  }
  await page.getByRole('button', { name: 'İleri' }).click();
  await page.getByLabel('Amaç').fill('Olay kaydında etkilenen CI adını ve sınıfını göstermek (ITSM olay modülü)');
  await page.getByRole('button', { name: 'Önizle' }).click();
  await page.getByRole('heading', { name: 'Sade özet' }).waitFor();
  await page.getByRole('heading', { name: 'Gerekecek onaylar' }).waitFor();
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/02-sihirbaz-onizleme.png`, fullPage: true });
  await page.getByRole('button', { name: 'Talebi gönder' }).click();
  await page.getByRole('heading', { name: /^T-\d+: Yeni bağlantı$/ }).waitFor();
  const code = (await page.getByRole('heading', { name: /^T-\d+/ }).textContent()).split(':')[0];
  if (await page.getByRole('button', { name: 'Onayla' }).count()) fail('talep eden kendi talebini onaylayabiliyor görünüyor');
  step(`sihirbaz → ${code} (talep eden onay düğmesi görmüyor)`);

  await page.goto(`${BASE}/#/katilim`);
  await page.getByLabel('Uygulama anahtarı').fill('ppm');
  await page.getByLabel('Uygulama adı').fill('PPM');
  await page.getByLabel('PostgreSQL ana sürümü').fill('14');
  await page.getByRole('button', { name: 'Analiz et', exact: true }).click();
  await page.getByText(/Hazırlık: %\d+/).waitFor();
  await page.getByRole('heading', { name: 'Ben olsam' }).waitFor();
  await page.getByText('Engel', { exact: true }).first().waitFor();
  // Sunucu metnindeki `komut` satır içi kod olarak gösterilir (ham ters tırnak yok, HTML yorumlanmaz).
  await page.locator('td code', { hasText: 'esm-agent check' }).first().waitFor();
  if (await page.getByText('`esm-agent').count()) throw new Error('ham ters tırnak görünüyor');
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/03-katilim.png`, fullPage: true });
  step('katılım analizi (PostgreSQL 14 engel olarak işaretlendi; komut kod olarak)');

  await page.goto(`${BASE}/#/uygulama/grc`);
  await page.getByRole('button', { name: 'Ajan kaydet' }).first().click();
  await page.getByRole('dialog').getByRole('button', { name: 'Kaydet' }).click();
  await page.getByRole('heading', { name: 'Ajan kaydedildi' }).waitFor();
  await page.getByRole('button', { name: 'Tamam' }).click();
  await page.goto(`${BASE}/#/ajanlar`);
  await page.getByRole('cell', { name: /…\S{4} (89|90) gün/ }).first().waitFor();
  step('ajan kaydı: belirteç bir kez gösterildi, listede kalan süre');
  // Ajan sertifikası (ADR-0021): bir ajan sertifika sunduğu için kip satırı ve sütun görünür.
  await page.getByText('Ajan sertifikası (mTLS): kapalı. 1 / 1 ajan sertifikayla bağlanıyor.').waitFor();
  await page.getByRole('columnheader', { name: 'Sertifika' }).waitFor();
  await page.getByRole('cell', { name: 'Eşleşiyor' }).waitFor();
  step('ajan sertifikası: kip ve hazırlık satırı, sertifika sütunu');

  await page.goto(`${BASE}/#/yonetim`);
  const ready = page.locator('section', { has: page.getByRole('heading', { name: 'Canlıya hazırlık' }) });
  await ready.getByText('Evren CMDB: uygulamanın sahibi yok (demo hesaplar sayılmaz).', { exact: false }).waitFor();
  await ready.getByText('Bugün yalnız demo hesap aşıyor; canlıda demo hesaplar kapalıdır.').first().waitFor();
  await ready.getByText('Ne yapmalı:').first().waitFor();
  await ready.getByRole('heading', { name: /Üretim kontrol listesi: \d+\/10 tamam/ }).waitFor();
  const demoRow = ready.getByRole('row', { name: /Demo hesaplar kapalı/ });
  await demoRow.getByText('Eksik', { exact: true }).waitFor();
  await ready.getByRole('row', { name: /Orkestratörün göremedikleri/ }).getByText('Elle', { exact: true }).waitFor();
  step('canlıya hazırlık: dört göz tıkanması, demo hesaplar sayılmadan; üretim kontrol listesi');
  await page.getByRole('heading', { name: 'İmza anahtarı' }).waitFor();
  await page.getByRole('heading', { name: 'Bildirim kanalları' }).waitFor();
  await page.getByRole('heading', { name: 'Ajan istemci sertifikası (mTLS)' }).waitFor();
  await page.getByText('SMTP ayarlı değil').waitFor();
  await page.getByText(/son başarılı tur \d+ sn önce/).waitFor();          // işçinin nabzı (ADR-0025)
  const thresholds = page.locator('section', { has: page.getByRole('heading', { name: 'Öneri eşikleri' }) });
  await thresholds.getByLabel('FDW parolasının en çok yaşı (gün)').fill('120');
  await thresholds.getByLabel('Gerekçe').fill('Parolalar 120 günde yenilensin (denetim bulgusu)');
  await thresholds.getByRole('button', { name: 'Değişikliği öner' }).click();
  await page.getByText('Bu ayar için onay bekleyen bir öneri var').waitFor();
  if (await page.getByRole('button', { name: 'Onayla' }).count()) fail('öneren kendi ayar önerisini onaylayabiliyor');
  step('ayar önerisi (öneren onay düğmesi görmüyor)');
  await page.getByRole('button', { name: 'Çıkış' }).click();
  await page.getByRole('button', { name: 'Giriş' }).waitFor();

  // 2) Demo onaycı: bildirim → talep; onay kutusu → onay.
  await login(page, 'demo.onayci', process.env.DEMO_PW);
  const note = page.getByRole('link', { name: new RegExp(`^Kararınızı bekleyen talep ${code}:`) });
  for (let i = 0; i < 40 && !(await note.count()); i++) {           // arka plan işçisi birkaç saniyede bir çalışır
    await page.goto(`${BASE}/#/genel`);
    await page.goto(`${BASE}/#/bildirimler`);
    await page.getByRole('heading', { name: 'Bildirimler' }).waitFor();
    if (!(await note.count())) await page.waitForTimeout(500);
  }
  await page.getByRole('link', { name: /^Bildirimler/ }).locator('.count').waitFor();
  await page.getByText('Bu kurulumda e-posta kanalı ayarlı değil').waitFor();
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/04-bildirimler.png`, fullPage: true });
  await note.click();
  await page.getByRole('heading', { name: new RegExp(`^${code}:`) }).waitFor();
  step(`bildirim: demo onaycı ${code} için bildirim aldı, bağlantı talebi açtı`);
  await page.goto(`${BASE}/#/onay`);
  await page.getByRole('link', { name: code }).click();
  await page.getByRole('heading', { name: new RegExp(`^${code}:`) }).waitFor();
  await page.getByRole('button', { name: 'Onayla' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Onayla' }).click();
  await page.locator('.badge', { hasText: 'Onaylandı' }).first().waitFor();
  await page.getByText('demo', { exact: true }).first().waitFor();
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/05-talep-onaylandi.png`, fullPage: true });
  step(`demo onaycı ${code} talebini onayladı (ajan bekleniyor)`);
  await page.goto(`${BASE}/#/onay`);
  await page.getByRole('heading', { name: 'Ayar değişiklikleri' }).waitFor();
  await page.getByText('FDW parolasının en çok yaşı: 180 gün → 120 gün').waitFor();
  await page.locator('.panel', { hasText: 'FDW parolasının en çok yaşı' }).getByRole('button', { name: 'Onayla' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Onayla' }).click();
  await page.getByText('Ayar değişti.').waitFor();
  await page.getByRole('heading', { name: 'Veri sınıfı düşürmeleri' }).waitFor();
  const cls = page.locator('.panel', { hasText: 'grc_share_v1.risk.owner' });
  await cls.getByText('Kişisel veri → İç', { exact: true }).waitFor();
  await cls.getByText('Ad yerine rol kodu taşıyor (GRC beyanı)').waitFor();
  await cls.getByRole('button', { name: 'Onayla' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Onayla' }).click();
  await page.getByText('Sınıf düşürüldü.').waitFor();
  await page.getByText('Kararınızı bekleyen talep yok.').waitFor();
  if (await page.getByRole('heading', { name: 'Veri sınıfı düşürmeleri' }).count()) fail('karar verilen düşürme onay kutusunda kaldı');
  step('demo onaycı ayar değişikliğini ve sınıf düşürmesini onay kutusundan onayladı');
  await page.goto(`${BASE}/#/sozlesme/${v1.id}`);
  await page.getByRole('heading', { name: 'Sürüm geçişi' }).waitFor();
  if ((await page.getByLabel('risk.owner veri sınıfı', { exact: true }).inputValue()) !== 'internal') fail('onaylanan düşürme uygulanmadı');
  // Sahip kararının tabanı (ADR-0023): kaynağın bildirdiği sınıf kararın altında ve listede "(kaynak)" diye görünür.
  await page.getByText('üretici sahibinin kararı · kaynak Kişisel veri bildiriyor').first().waitFor();
  if (!(await page.getByLabel('risk.owner veri sınıfı', { exact: true }).locator('option', { hasText: 'Kişisel veri (kaynak)' }).count())) fail('kaynağın sınıfı listede işaretli değil');
  step('sözleşmede sütun artık İç (sahip kararı; kaynak Kişisel veri bildiriyor)');
  await page.goto(`${BASE}/#/denetim`);
  await page.getByRole('heading', { name: 'Dışa aktar (CSV)' }).waitFor();
  const [dl] = await Promise.all([page.waitForEvent('download'),
    page.getByRole('button', { name: 'Talep ve onay geçmişi' }).click()]);
  if (!/^esm-talepler-\d{4}-\d{2}-\d{2}\.csv$/.test(dl.suggestedFilename())) fail(`dosya adı: ${dl.suggestedFilename()}`);
  const csvText = await readFile(await dl.path(), 'utf8');
  if (!csvText.startsWith('\ufeff"Talep";"Tür";"Durum"')) fail('CSV başlığı beklenmedik (BOM, ; ayraç, tırnak)');
  if (!csvText.includes(`"${code}";"Yeni bağlantı";"Onaylandı"`)) fail(`CSV ${code} satırını içermiyor`);
  await page.getByText(/^esm-talepler-.* indirildi \(\d+ satır\)\.$/).waitFor();
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/06-denetim-disa-aktar.png` });
  step('denetim: talep ve onay geçmişi CSV olarak indirildi (BOM, ; ayraç, talep satırı)');

  // 3) Mobil: yatay taşma yok.
  const mctx = await browser.newContext({ viewport: { width: 375, height: 800 }, deviceScaleFactor: 1 });
  const m = await mctx.newPage();
  watch(m);
  await login(m, 'yonetici', process.env.ADMIN_PW);
  for (const hash of ['genel', 'katalog', 'yeni', 'talepler', `talep/${code.slice(2)}`, 'katilim', 'uygulamalar', 'denetim', 'yonetim', 'oneriler', 'bildirimler',
    `sozlesme/${v1.id}`, `baglanti/${migSid}`, `yeni?migrate=${migSid}`]) {
    await m.goto(`${BASE}/#/${hash}`);
    await m.locator('main h1').first().waitFor();
    await m.waitForTimeout(150);
    await noOverflow(m, hash);
  }
  if (SHOTS) await m.screenshot({ path: `${SHOTS}/08-mobil-talep.png`, fullPage: true });
  step('mobil (375 px): yatay taşma yok');
  if (problems.length) fail(problems.join('\n'));
  console.log('TAMAM');
} catch (err) {
  console.error(`HATA: ${err.message}`);
  if (problems.length) console.error(problems.join('\n'));
  process.exitCode = 1;
} finally {
  await browser.close();
}
