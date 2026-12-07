// Görünümler (1): genel bakış, öneriler, uygulamalar, ajanlar, katılım analizi.
import {
  api, h, mount, state, badge, fmtDate, ago, table, section, field, errorBox, toast, code, copyButton, confirmDialog,
  hasRole, owns, kv, link, rich,
} from './lib.js';

function suggestionCard(s, onChange) {
  const actions = [];
  const a = s.action || {};
  if (s.subscription_id) actions.push(link(`#/baglanti/${s.subscription_id}`, 'Bağlantıyı aç'));
  if (a.type === 'modify' && s.subscription_id) actions.push(link(`#/yeni?modify=${s.subscription_id}`, 'Değişiklik talebi hazırla'));
  if (a.type === 'migrate' && s.subscription_id) actions.push(link(`#/yeni?migrate=${s.subscription_id}`, 'Geçişi başlat'));
  if (a.type === 'rotate' && s.subscription_id) actions.push(link(`#/baglanti/${s.subscription_id}?islem=rotate`, 'Kimlik yenileme talebi'));
  if (a.type === 'revoke' && s.subscription_id) actions.push(link(`#/baglanti/${s.subscription_id}?islem=revoke`, 'Kesme talebi'));
  if (a.type === 'open_request') actions.push(link(`#/talep/${a.request_id}`, `T-${a.request_id} ayrıntısı`));
  if (s.contract_id) actions.push(link(`#/sozlesme/${s.contract_id}`, 'Sözleşmeyi aç'));
  if (onChange && s.status === 'open' && (hasRole('admin') || (s.app && owns(s.app)))) {
    actions.push(h('button', { type: 'button', class: 'link', onclick: async () => {
      const note = await confirmDialog({ title: 'Öneriyi kapat', body: 'Aynı öneri bir daha gösterilmez. Neden gerekmiyor?',
        confirm: 'Kapat', input: { label: 'Gerekçe', required: true, min: 5, minMessage: 'En az 5 karakter yazın.' } });
      if (note === null) return;
      try { await api('POST', `/api/suggestions/${s.id}/decision`, { verdict: 'dismissed', note }); toast('Öneri kapatıldı.'); onChange(); } catch (e) { toast(e.message, true); }
    } }, 'Gerekmiyor'));
  }
  return h('article', { class: `sugg ${s.severity}` },
    h('div', { class: 'row' }, badge(s.severity), h('span', { class: 'badge mute' }, s.kind_label || s.kind)),
    h('h3', {}, s.title), h('p', {}, rich(s.body)), actions.length ? h('div', { class: 'row small' }, actions) : null);
}

export async function overview(main) {
  const o = await api('GET', '/api/overview');
  state.counts = { inbox: o.inbox, critical: o.suggestions.critical };
  const s = o.subscriptions;
  const stat = (n, label, href, cls = '') => h('a', { class: `stat ${cls}`, href }, h('span', { class: 'n' }, String(n)), h('span', { class: 'l' }, label));
  mount(main,
    h('h1', {}, 'Genel bakış'),
    h('p', { class: 'lead' }, `Hoş geldiniz, ${state.user.display_name}. Bağlantıların durumu, kararınızı bekleyenler ve öneriler.`),
    o.inbox ? h('div', { class: 'notice warn' }, h('strong', {}, `${o.inbox} talep kararınızı bekliyor. `), link('#/onay', 'Onay kutusuna git')) : null,
    h('div', { class: 'grid' },
      stat(s.active, 'Aktif bağlantı', '#/baglantilar', 'ok'),
      stat(s.problem, 'Sorunlu bağlantı', '#/baglantilar', s.problem ? 'bad' : ''),
      stat(o.open_requests, 'Açık talep', '#/talepler', o.open_requests ? 'warn' : ''),
      stat(`${o.agents.online}/${o.agents.total}`, 'Çevrimiçi ajan', '#/ajanlar', o.agents.online < o.agents.total ? 'warn' : 'ok'),
      stat(o.suggestions.critical + o.suggestions.warning, 'Dikkat isteyen öneri', '#/oneriler', o.suggestions.critical ? 'bad' : '')),
    h('div', { class: 'grid two' },
      section('Öneriler', o.suggestions.top.length ? h('div', { class: 'stack' }, o.suggestions.top.map((x) => suggestionCard(x)))
        : h('p', { class: 'muted' }, 'Şu an öneri yok. Katalog değiştikçe ve bağlantılar ölçüldükçe burada görünür.'),
        h('p', {}, link('#/oneriler', 'Bütün öneriler'))),
      section('Son olaylar', h('ul', { class: 'timeline' }, o.recent.map((r) => h('li', {}, h('div', {}, r.summary),
        h('div', { class: 'small muted' }, `${fmtDate(r.at)} · ${r.actor}`)))),
        hasRole('admin', 'auditor', 'security_approver') ? h('p', {}, link('#/denetim', 'Denetim izi')) : null)),
    section('Ne yapmak istiyorsunuz?', h('div', { class: 'row' },
      h('a', { class: 'btn primary', href: '#/yeni' }, 'Yeni veri bağlantısı iste'),
      h('a', { class: 'btn', href: '#/katalog' }, 'Paylaşılan verilere göz at'),
      h('a', { class: 'btn', href: '#/katilim' }, 'Yeni uygulama ekle (katılım analizi)'))));
}

export async function suggestions(main, route) {
  const status = route.query.get('durum') || 'open';
  const load = async () => {
    const data = await api('GET', `/api/suggestions?status=${encodeURIComponent(status)}`);
    const tabs = [['open', 'Açık'], ['dismissed', 'Kapatılan'], ['resolved', 'Kendiliğinden çözülen']];
    mount(main, h('h1', {}, 'Öneriler'),
      h('p', { class: 'lead' }, 'Katalog değişiklikleri, sapma, sağlık ve güvenlik kurallarından çıkan öneriler. Öneri hiçbir şeyi kendisi değiştirmez; eylem her zaman onaylı bir taleptir.'),
      h('div', { class: 'row', role: 'tablist' }, tabs.map(([k, l]) => h('a', { class: k === status ? 'btn primary' : 'btn', href: `#/oneriler?durum=${k}`, role: 'tab', 'aria-selected': k === status ? 'true' : 'false' }, l))),
      h('div', { class: 'stack' }, data.items.length ? data.items.map((x) => suggestionCard(x, load)) : h('p', { class: 'muted' }, 'Bu durumda öneri yok.')));
  };
  await load();
}

export async function apps(main) {
  const data = await api('GET', '/api/apps');
  const form = hasRole('admin') ? newAppForm() : null;
  mount(main, h('h1', {}, 'Uygulamalar'),
    h('p', { class: 'lead' }, 'Ekosistemdeki uygulamalar, sahipleri ve ortamları. Her uygulama kendi verisinin sahibidir; orkestratör yalnız bağlantıyı yönetir.'),
    table([
      { label: 'Uygulama', render: (r) => link(`#/uygulama/${r.key}`, r.name) },
      { label: 'Anahtar', key: 'key' },
      { label: 'Üretici bağdaştırıcısı', render: (r) => (r.adapter === 'evren' ? 'Evren aracı' : 'Genel') },
      { label: 'Durum', render: (r) => badge(r.status === 'planned' ? 'draft' : r.status, r.status === 'planned' ? 'Planlanan' : null) },
      { label: 'Sahipler', render: (r) => (r.owners || []).join(', ') || '—' },
    ], data.items, (r) => { location.hash = `#/uygulama/${r.key}`; }), form);
}

function newAppForm() {
  const key = h('input', { type: 'text', pattern: '[a-z][a-z0-9_]{1,30}', required: true, placeholder: 'itsm' });
  const name = h('input', { type: 'text', required: true, maxlength: 80, placeholder: 'ITSM' });
  const adapter = h('select', {}, h('option', { value: 'generic' }, 'Genel (ajan rol ve yetkiyi kendisi yönetir)'), h('option', { value: 'evren' }, 'Evren aracı'));
  const msg = h('div');
  return section('Uygulama ekle', h('form', { onsubmit: async (e) => {
    e.preventDefault();
    try { await api('POST', '/api/apps', { key: key.value.trim(), name: name.value.trim(), adapter: adapter.value }); toast('Uygulama eklendi.'); location.hash = `#/uygulama/${key.value.trim()}`; } catch (err) { mount(msg, errorBox(err)); }
  } }, h('p', { class: 'muted small' }, 'Önce katılım analizini yapmanızı öneririz: neyin hazır neyin eksik olduğunu gösterir.'),
  field('Anahtar', key, 'Küçük harf; sözleşme ve rol adlarında kullanılır, sonradan değişmez.'), field('Ad', name), field('Üretici bağdaştırıcısı', adapter), msg,
  h('button', { class: 'primary', type: 'submit' }, 'Ekle')));
}

export async function appDetail(main, route) {
  const key = route.args[0];
  const [data, subs, envs] = await Promise.all([api('GET', `/api/apps/${encodeURIComponent(key)}`), api('GET', '/api/subscriptions'), api('GET', '/api/environments')]);
  const app = data.app;
  const mine = subs.items.filter((s) => s.consumer === key || s.producer === key);
  const instances = Object.fromEntries(data.instances.map((i) => [i.env, i]));
  mount(main, h('p', { class: 'small' }, link('#/uygulamalar', '← Uygulamalar')),
    h('h1', {}, app.name), h('p', { class: 'lead' }, app.description || `Anahtar: ${app.key} · Bağdaştırıcı: ${app.adapter === 'evren' ? 'Evren aracı' : 'genel'}`),
    section('Ortamlar ve ajanlar', h('div', { class: 'stack' }, envs.items.map((env) => instanceBlock(app, env, instances[env.key], () => appDetail(main, route))))),
    section('Yayınladığı sözleşmeler', table([
      { label: 'Şema', render: (c) => link(`#/sozlesme/${c.id}`, c.schema) }, { label: 'Ortam', key: 'env' },
      { label: 'Görünüm / sütun', render: (c) => `${c.objects} / ${c.columns}` }, { label: 'Durum', render: (c) => badge(c.status) },
      { label: 'Son görülme', render: (c) => ago(c.last_seen_at) }], data.contracts)),
    section('Bağlantıları', table([
      { label: 'Bağlantı', render: (s) => link(`#/baglanti/${s.id}`, `${s.consumer} ← ${s.producer}`) }, { label: 'Ortam', key: 'env' },
      { label: 'Şema', key: 'schema_name' }, { label: 'Durum', render: (s) => badge(s.status) }, { label: 'Sağlık', render: (s) => badge(s.health) }], mine)),
    h('p', {}, link(`#/katilim?app=${encodeURIComponent(key)}`, 'Bu uygulama için katılım analizi')));
}

function instanceBlock(app, env, inst, reload) {
  const canEdit = owns(app.key);
  const box = h('div', { class: 'panel' });
  const show = () => mount(box, h('div', { class: 'row' }, h('h3', {}, env.name), env.is_production ? badge('warning', 'Üretim') : badge('info', 'Test')),
    inst ? kv([['Veritabanı', `${inst.db_host}:${inst.db_port}/${inst.db_name}`], ['TLS', inst.sslmode],
      ['Okuyucu roller', (inst.reader_roles || []).join(', ') || '—'], ['Ajan', inst.agent_id ? h('span', {}, badge(inst.agent_status === 'active' ? 'active' : 'pending', inst.agent_status === 'active' ? 'Bağlı' : 'Bekliyor'), ` son görülme ${ago(inst.agent_last_seen)}`) : 'Kayıtlı değil']])
      : h('p', { class: 'muted' }, 'Bu ortam için veritabanı bilgisi girilmedi.'),
    canEdit ? h('div', { class: 'row' }, h('button', { type: 'button', onclick: edit }, inst ? 'Düzenle' : 'Veritabanı bilgisini gir'),
      inst ? h('button', { type: 'button', onclick: register }, inst.agent_id ? 'Ajanı yeniden kaydet' : 'Ajan kaydet') : null) : null);
  const edit = () => {
    const host = h('input', { type: 'text', required: true, value: inst?.db_host || '' });
    const port = h('input', { type: 'number', min: 1, max: 65535, value: inst?.db_port || 5432 });
    const db = h('input', { type: 'text', required: true, value: inst?.db_name || '' });
    const ssl = h('select', {}, ['verify-full', 'verify-ca', 'require'].map((m) => h('option', { value: m, selected: (inst?.sslmode || 'verify-full') === m }, m)));
    const readers = h('input', { type: 'text', value: (inst?.reader_roles || []).join(', '), placeholder: `${app.key}_app` });
    const msg = h('div');
    mount(box, h('form', { onsubmit: async (e) => {
      e.preventDefault();
      try {
        await api('PUT', `/api/apps/${app.key}/instances/${env.key}`, { db_host: host.value.trim(), db_port: Number(port.value), db_name: db.value.trim(), sslmode: ssl.value,
          reader_roles: readers.value.split(',').map((x) => x.trim()).filter(Boolean) });
        toast('Kaydedildi.'); reload();
      } catch (err) { mount(msg, errorBox(err)); }
    } }, h('h3', {}, `${env.name}: veritabanı`), field('Sunucu', host), field('Port', port), field('Veritabanı adı', db),
    field('TLS modu', ssl, 'verify-full önerilir (sertifika ve ad doğrulanır).'),
    field('Okuyucu roller', readers, 'Yabancı tabloları okuyacak uygulama rolü (süper kullanıcı olmamalı). Virgülle ayırın.'), msg,
    h('div', { class: 'row' }, h('button', { class: 'primary', type: 'submit' }, 'Kaydet'), h('button', { type: 'button', onclick: show }, 'Vazgeç'))));
    host.focus();
  };
  const register = async () => {
    const ok = await confirmDialog({ title: 'Ajan kaydı', body: inst.agent_id ? 'Yeni kayıt eski ajanı hemen iptal eder. Devam edilsin mi?' : 'Belirteç yalnız bir kez gösterilecek.', confirm: 'Kaydet' });
    if (!ok) return;
    try {
      const r = await api('POST', `/api/apps/${app.key}/instances/${env.key}/agent`);
      const cfg = `agent_id: ${r.agent_id}\napp: ${r.app}\nenv: ${r.env}\norchestrator:\n  url: ${location.origin}\n  token_file: /etc/esm-agent/token\n  public_key_file: /etc/esm-agent/orchestrator.pub\ndatabase:\n  url_file: /etc/esm-agent/database-url\nstate_dir: /var/lib/esm-agent\nconsumer:\n  enabled: true\n  reader_roles: [${(inst.reader_roles || []).join(', ')}]\nproducer:\n  enabled: ${app.adapter === 'evren' ? 'true\n  adapter: evren' : 'false'}\n`;
      mount(box, h('h3', {}, 'Ajan kaydedildi'),
        h('div', { class: 'notice warn' }, 'Belirteç yalnız şimdi görünür. Ajan sunucusunda /etc/esm-agent/token dosyasına yazın ve izni 600 yapın. Sayfadan ayrılınca yeniden gösterilemez.'),
        h('div', { class: 'secret' }, r.token), h('div', { class: 'row' }, copyButton(r.token, 'Belirteci kopyala')),
        h('h3', {}, 'Orkestratör açık anahtarı'), h('p', { class: 'small muted' }, `Parmak izi: ${r.key_fingerprint || '—'} (esm-agent check aynı değeri göstermeli)`),
        r.orchestrator_public_key ? code(r.orchestrator_public_key) : h('p', { class: 'notice bad' }, 'Orkestratörde imza anahtarı tanımlı değil (ORC_SIGNING_KEY_FILE).'),
        h('h3', {}, 'Ajan ayarı (agent.yaml)'), code(cfg), copyButton(cfg, 'Ayarı kopyala'),
        h('p', { class: 'small' }, 'Sonra: esm-agent check --config agent.yaml → esm-agent run --config agent.yaml'),
        h('button', { type: 'button', onclick: reload }, 'Tamam'));
    } catch (err) { toast(err.message, true); }
  };
  show();
  return box;
}

// Belirteç kendiliğinden yenilenir (ADR-0012); son altıda birde hâlâ yenilenmediyse uyarı, süresi dolduysa kırmızı.
function tokenCell(a) {
  const left = a.token_days_left;
  const life = (new Date(a.token_expires_at) - new Date(a.token_issued_at)) / 86400000;
  const state = new Date(a.token_expires_at) <= new Date() ? ['failed', 'Süresi doldu']
    : left <= life / 6 ? ['warning', `${left} gün kaldı`] : null;
  return h('span', { title: `Son kullanma: ${fmtDate(a.token_expires_at)} · yenileme sayısı: ${a.token_rotations}` },
    `…${a.token_hint} `, state ? badge(state[0], state[1]) : h('span', { class: 'small muted' }, `${left} gün`));
}

// İstemci sertifikası (ADR-0021): ters vekilin doğruladığı sertifika ajana bağlı mı. Bitiş ajanın bildirimidir.
const CERT_STATES = { bound: ['active', 'Eşleşiyor'], mismatch: ['failed', 'Başka ad'], invalid: ['failed', 'Geçersiz'] };
function certCell(a) {
  const state = CERT_STATES[a.client_cert_status];
  if (!state) return h('span', { class: 'small muted' }, 'yok');
  const ends = a.capabilities?.client_cert?.not_after;
  const tip = [a.client_cert_cn ? `Ad: ${a.client_cert_cn}` : null, ends ? `Bitiş: ${fmtDate(ends)}` : null,
    a.client_cert_seen_at ? `Son görülme: ${fmtDate(a.client_cert_seen_at)}` : null].filter(Boolean).join(' · ');
  return h('span', { title: tip }, badge(state[0], state[1]));
}

function mtlsLine(mtls, items) {
  const mode = mtls?.required ? 'zorunlu' : mtls?.bind ? 'sunulan sertifika ajanla eşleşmeli' : 'kapalı';
  const live = items.filter((a) => a.status === 'active');
  const bound = live.filter((a) => a.client_cert_status === 'bound').length;
  return h('p', { class: 'small' }, `Ajan sertifikası (mTLS): ${mode}. ${bound} / ${live.length} ajan sertifikayla bağlanıyor. `,
    link('#/yonetim', 'Ayar: Yönetim'));
}

export async function agentsView(main) {
  const load = async () => {
    const data = await api('GET', '/api/agents');
    // mTLS kullanılmıyorsa ekran sade kalır: sütun ve satır yalnız ayar açıkken ya da bir ajan sertifika sunduğunda görünür.
    const mtlsUsed = data.mtls?.bind || data.mtls?.required || data.items.some((a) => a.client_cert_status && a.client_cert_status !== 'none');
    mount(main, h('h1', {}, 'Ajanlar'),
      h('p', { class: 'lead' }, 'Her uygulama veritabanının yanında bir ajan çalışır; orkestratöre yalnız dışarı doğru bağlanır, imzalı işi kendi kurallarıyla denetleyip uygular. Kayıt uygulama sayfasından yapılır.'),
      mtlsUsed ? mtlsLine(data.mtls, data.items) : null,
      table([
        { label: 'Uygulama', render: (a) => link(`#/uygulama/${a.app}`, a.app) }, { label: 'Ortam', key: 'env' },
        { label: 'Durum', render: (a) => badge(a.status === 'active' ? 'active' : 'pending', a.status === 'active' ? 'Bağlı' : 'Hiç bağlanmadı') },
        { label: 'Son görülme', render: (a) => ago(a.last_seen_at) }, { label: 'Sürüm', render: (a) => a.version || '—' },
        { label: 'Görevler', render: (a) => [a.capabilities?.consumer ? 'tüketici' : null, a.capabilities?.producer ? `üretici (${a.capabilities.adapter})` : null].filter(Boolean).join(', ') || '—' },
        { label: 'Belirteç', render: (a) => tokenCell(a) },
        mtlsUsed ? { label: 'Sertifika', render: (a) => certCell(a) } : null,
        { label: '', render: (a) => (owns(a.app) ? h('button', { type: 'button', class: 'danger', onclick: async () => {
          if (!(await confirmDialog({ title: 'Ajanı iptal et', body: `${a.app} · ${a.env} ajanı orkestratöre bağlanamaz; bağlantılar çalışmaya devam eder ama yeni talepler uygulanmaz.`, confirm: 'İptal et', danger: true }))) return;
          try { await api('DELETE', `/api/agents/${a.id}`); toast('Ajan iptal edildi.'); load(); } catch (err) { toast(err.message, true); }
        } }, 'İptal et') : null) },
      ].filter(Boolean), data.items));
  };
  await load();
}

export async function onboardingView(main, route) {
  const [appsData, saved] = await Promise.all([api('GET', '/api/apps'), api('GET', '/api/onboarding')]);
  const pre = route.query.get('app') || '';
  const known = appsData.items.find((a) => a.key === pre);
  const key = h('input', { type: 'text', required: true, pattern: '[a-z][a-z0-9_]{1,30}', value: pre, placeholder: 'itsm' });
  const name = h('input', { type: 'text', value: known?.name || '', placeholder: 'ITSM' });
  const cons = h('input', { type: 'checkbox', checked: true });
  const prod = h('input', { type: 'checkbox' });
  const pg = h('input', { type: 'number', min: 9, max: 40, placeholder: '16' });
  const su = h('select', {}, h('option', { value: '' }, 'Bilmiyorum'), h('option', { value: 'no' }, 'Hayır (doğru)'), h('option', { value: 'yes' }, 'Evet'));
  const readers = h('input', { type: 'text', placeholder: `${pre || 'itsm'}_app` });
  const shares = h('input', { type: 'text', placeholder: `${pre || 'itsm'}_share_v1` });
  const wants = h('fieldset', {}, h('legend', {}, 'Hangi uygulamaların verisini okuyacak?'),
    appsData.items.filter((a) => a.key !== pre).map((a) => h('label', { class: 'check' }, h('input', { type: 'checkbox', value: a.key }), a.name)));
  const net = h('select', {}, h('option', { value: '' }, 'Bilmiyorum'), h('option', { value: 'yes' }, 'Evet'), h('option', { value: 'no' }, 'Hayır'));
  const out = h('div');
  const tri = (v) => (v === '' ? null : v === 'yes');
  const answers = () => ({ key: key.value.trim(), name: name.value.trim(), roles: [cons.checked ? 'consumer' : null, prod.checked ? 'producer' : null].filter(Boolean),
    pg_version: pg.value ? Number(pg.value) : null, app_role_superuser: tri(su.value), network_ok: tri(net.value),
    reader_roles: readers.value.split(',').map((x) => x.trim()).filter(Boolean), share_schemas: shares.value.split(',').map((x) => x.trim()).filter(Boolean),
    wants: [...wants.querySelectorAll('input:checked')].map((i) => i.value) });
  const run = async (save) => {
    try {
      const r = save ? (await api('POST', '/api/onboarding', answers())).report : await api('POST', '/api/onboarding/analyze', answers());
      if (save) toast('Analiz kaydedildi.');
      mount(out, report(r));
      out.querySelector('h2')?.focus();
    } catch (err) { mount(out, errorBox(err)); }
  };
  mount(main, h('h1', {}, 'Katılım analizi'),
    h('p', { class: 'lead' }, 'Yeni bir uygulama (ITSM, PPM, CRM…) ekosisteme katılırken neyin hazır, neyin eksik olduğunu ve her işin kime düştüğünü gösterir; kurulum betiklerini ve ajan ayarını üretir. DBA gerekmez: betik bir kez çalıştırılır.'),
    h('form', { class: 'panel', onsubmit: (e) => { e.preventDefault(); run(false); } },
      field('Uygulama anahtarı', key), field('Uygulama adı', name),
      h('fieldset', {}, h('legend', {}, 'Rolü'), h('label', { class: 'check' }, cons, 'Tüketici: başka uygulamaların verisini okur'), h('label', { class: 'check' }, prod, 'Üretici: kendi verisinin bir kısmını paylaşır')),
      field('PostgreSQL ana sürümü', pg), field('Uygulama veritabanına süper kullanıcıyla mı bağlanıyor?', su),
      field('Okuyucu rol(ler)', readers, 'Uygulamanın bağlandığı rol. Virgülle ayırın.'), field('Paylaşım şeması (üreticiyse)', shares, 'Sürüm ekiyle: <uygulama>_share_v1'),
      wants, field('Uygulama sunucusu orkestratöre HTTPS ile çıkabiliyor mu?', net),
      h('div', { class: 'row' }, h('button', { class: 'primary', type: 'submit' }, 'Analiz et'),
        hasRole('admin') ? h('button', { type: 'button', onclick: () => run(true) }, 'Analiz et ve kaydet') : null)),
    out,
    saved.items.length ? section('Kaydedilmiş analizler', table([{ label: 'Başlık', key: 'title' }, { label: 'Hazırlık', render: (r) => `%${r.readiness}` },
      { label: 'Engel', key: 'blockers' }, { label: 'Kaydeden', key: 'created_by' }, { label: 'Tarih', render: (r) => fmtDate(r.created_at) }], saved.items,
    async (r) => { const d = await api('GET', `/api/onboarding/${r.id}`); mount(out, report(d.report)); out.scrollIntoView(); })) : null);
}

function report(r) {
  const by = {};
  for (const i of r.items) (by[i.area] ||= []).push(i);
  const art = r.artifacts;
  return h('div', {},
    h('h2', { tabindex: -1 }, r.title),
    h('div', { class: `notice ${r.blockers ? 'bad' : r.readiness >= 80 ? 'ok' : 'warn'}` },
      h('strong', {}, `Hazırlık: %${r.readiness}`), r.blockers ? ` · ${r.blockers} engel önce giderilmeli` : ' · engel yok'),
    r.auto ? h('p', { class: 'small muted' }, `Ajanın ${r.auto.env} katalogundan otomatik denetlendi (${fmtDate(r.auto.received_at)}).`) : null,
    Object.entries(by).map(([area, items]) => section(area, table([
      { label: 'Gereksinim', render: (i) => h('div', {}, h('strong', {}, i.title), h('div', { class: 'small muted' }, rich(i.detail))) },
      { label: 'Durum', render: (i) => badge(i.status === 'ok' ? 'ok' : i.status === 'unknown' ? 'unknown' : i.status, i.status_label) },
      { label: 'Kimin işi', key: 'owner' }, { label: 'Ne yapılmalı', render: (i) => (i.fix ? h('span', {}, rich(i.fix)) : '—') }], items))),
    section('Ben olsam', h('ul', { class: 'plain' }, r.recommendations.map((x) => h('li', {}, x)))),
    art.consumer_sql ? section('Tüketici kurulum betiği (süper kullanıcı bir kez çalıştırır)', code(art.consumer_sql), copyButton(art.consumer_sql)) : null,
    art.producer_sql ? section('Üretici kurulum betiği', code(art.producer_sql), copyButton(art.producer_sql), h('h3', {}, 'pg_hba.conf'), code(art.pg_hba.join('\n'))) : null,
    section('Ajan ayarı', code(art.agent_yaml), copyButton(art.agent_yaml)),
    art.firewall.length ? section('Ağ kuralları', table([{ label: 'Kaynak', key: 'from' }, { label: 'Hedef', key: 'to' }, { label: 'Port', key: 'port' }], art.firewall)) : null);
}
