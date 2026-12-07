// Görünümler (2): katalog, bağlantılar, bağlantı sihirbazı, talepler, onay kutusu, denetim izi, yönetim.
import {
  api, h, mount, state, badge, fmtDate, ago, table, section, field, errorBox, toast, code, confirmDialog, hasRole, owns,
  kv, link, lower, loading, download, copyButton, rich,
} from './lib.js';
import { notifySection } from './views-c.js';

const CLASS_HELP = { public: 'Genel', internal: 'İç kullanım', personal: 'Kişisel veri (KVKK): güvenlik onayı ve amaç gerekir', restricted: 'Kısıtlı: paylaşılamaz' };
const SOURCE = { owner: 'üretici sahibinin kararı', producer: 'üreticinin beyanı', guess: 'orkestratörün tahmini', held: 'önceki sınıf korunuyor' };
const ORDER = Object.keys(CLASS_HELP);
const SENSITIVE = ['personal', 'restricted'];
const day = (d) => (d ? String(d).slice(0, 10).split('-').reverse().join('.') : '—');
const NOTICE = { critical: 'bad', warning: 'warn', info: 'info' };
function deadlineText(dl) {
  if (!dl || !dl.date) return 'Üretici henüz kapanış tarihi vermedi.';
  const left = dl.days_left < 0 ? 'geçti' : `${dl.days_left} gün kaldı`;
  return `Eski sürümün kapanış tarihi ${day(dl.date)} (${left}).${dl.note ? ` Not: ${dl.note}` : ''}`;
}
function countsText(c) {
  const parts = [[c.same, 'aynen'], [c.type_changed, 'tipi değişti'], [(c.missing || 0) + (c.object_missing || 0), 'yok'], [c.restricted, 'kısıtlı'], [c.became_personal, 'kişisel veriye yükseldi']];
  return parts.filter(([n]) => n).map(([n, l]) => `${n} ${l}`).join(', ') || '—';
}

// ------------------------------------------------------------------------------------------------ katalog

export async function catalogView(main, route) {
  const data = await api('GET', '/api/contracts');
  const q = h('input', { type: 'search', placeholder: 'Uygulama, şema…', 'aria-label': 'Sözleşmelerde ara', value: route.query.get('q') || '' });
  const list = h('div');
  const draw = () => {
    const term = lower(q.value);
    mount(list, table([
      { label: 'Uygulama', key: 'app' }, { label: 'Ortam', key: 'env' }, { label: 'Paylaşım şeması', render: (c) => link(`#/sozlesme/${c.id}`, c.schema) },
      { label: 'Görünüm / sütun', render: (c) => `${c.objects} / ${c.columns}` },
      { label: 'Veri sınıfları', render: (c) => h('span', { class: 'row' }, Object.entries(c.classes).map(([k, n]) => badge(k, `${badge(k).textContent} ${n}`))) },
      { label: 'Durum', render: (c) => (c.deprecation_date ? badge('deprecated', `Kapanış ${day(c.deprecation_date)}`) : badge(c.status)) }, { label: 'Son görülme', render: (c) => ago(c.last_seen_at) },
    ], data.items.filter((c) => !term || lower(`${c.app} ${c.env} ${c.schema}`).includes(term)), (c) => { location.hash = `#/sozlesme/${c.id}`; }));
  };
  q.addEventListener('input', draw);
  draw();
  mount(main, h('h1', {}, 'Katalog'), h('p', { class: 'lead' }, 'Üretici uygulamaların paylaştığı görünümler ve sütunlar. Ajanlar katalogu düzenli gönderir; burada yalnız şema bilgisi vardır, iş verisi yoktur.'),
    h('div', { class: 'field' }, q), list);
}

export async function contractDetail(main, route) {
  const id = route.args[0];
  const [c, use, mig] = await Promise.all([api('GET', `/api/contracts/${id}`), api('GET', `/api/contracts/${id}/usage`), api('GET', `/api/contracts/${id}/migration`)]);
  const usage = use.usage;
  const impactBox = h('div');
  const showImpact = async (obj, col) => {
    try {
      const r = await api('GET', `/api/contracts/${id}/impact?object=${encodeURIComponent(obj)}${col ? `&column=${encodeURIComponent(col)}` : ''}`);
      mount(impactBox, section(`Etki analizi: ${r.target} kaldırılırsa`, r.affected.length
        ? table([{ label: 'Bağlantı', render: (a) => link(`#/baglanti/${a.subscription_id}`, a.consumer_name) }, { label: 'Ortam', key: 'env' }, { label: 'Kullandığı', render: (a) => a.columns.join(', ') }, { label: 'Durum', render: (a) => badge(a.status) }], r.affected)
        : h('div', { class: 'notice ok' }, 'Hiçbir bağlantı etkilenmez.'), h('ol', { class: 'steps' }, r.steps.map((s) => h('li', {}, s.replace(/^\d+\.\s*/, ''))))));
      impactBox.scrollIntoView({ behavior: 'smooth' });
    } catch (err) { toast(err.message, true); }
  };
  const canClassify = c.can_classify;
  const reload = () => contractDetail(main, route);
  const pendingClass = Object.fromEntries((c.class_changes || []).map((ch) => [`${ch.object}.${ch.column}`, ch]));
  const classCell = (o, col) => {
    const info = h('div', {}, pendingClass[`${o.name}.${col.name}`] ? classChangeLine(pendingClass[`${o.name}.${col.name}`], reload) : null);
    return h('div', {}, canClassify ? classSelect(id, o.name, col, info, reload) : badge(col.classification), h('div', { class: 'small muted' }, sourceText(col)), info);
  };
  mount(main, h('p', { class: 'small' }, link('#/katalog', '← Katalog')),
    h('h1', {}, `${c.app} · ${c.schema}`), h('p', { class: 'lead' }, `${c.env} ortamı · sürüm ${c.version} · ${c.objects} görünüm, ${c.columns} sütun · son görülme ${ago(c.last_seen_at)}`),
    mig.successor ? null : h('div', { class: 'row' }, h('a', { class: 'btn primary', href: `#/yeni?producer=${c.app}&env=${c.env}&schema=${c.schema}` }, 'Bu veriye bağlantı iste')),
    migrationSection(mig, c.can_classify, () => contractDetail(main, route)),
    c.content.objects.map((o) => section(`${o.name}${o.description ? ` — ${o.description}` : ''}`, table([
      { label: 'Sütun', render: (col) => h('div', {}, h('strong', {}, col.name), col.description ? h('div', { class: 'small muted' }, col.description) : null) },
      { label: 'Tip', key: 'type' },
      { label: 'Veri sınıfı', render: (col) => classCell(o, col) },
      { label: 'Kullanan', render: (col) => { const u = (usage[o.name] || {})[col.name] || []; return u.length ? u.map((x) => x.consumer_name).join(', ') : h('span', { class: 'muted' }, '—'); } },
      { label: '', render: (col) => h('button', { type: 'button', class: 'link', onclick: () => showImpact(o.name, col.name) }, 'Kaldırırsam?') },
    ], o.columns), h('button', { type: 'button', class: 'link', onclick: () => showImpact(o.name) }, `${o.name} görünümünü kaldırırsam ne olur?`))),
    impactBox,
    c.changes.length ? section('Değişiklik geçmişi', table([{ label: 'Tarih', render: (x) => fmtDate(x.detected_at) }, { label: 'Değişiklik', key: 'kind' },
      { label: 'Nesne', render: (x) => [x.object_name, x.column_name].filter(Boolean).join('.') }, { label: 'Eski → yeni', render: (x) => `${x.old_value || '—'} → ${x.new_value || '—'}` },
      { label: '', render: (x) => (x.breaking ? badge('critical', 'Kırıcı') : null) }], c.changes)) : null);
}

// Sürüm geçişi (ADR-0018): yardımcı hiçbir şeyi değiştirmez; adımlar dört gözlü taleplerdir.
// Geçiş tablosunda kısa "son okuma" (ADR-0020): yan yana aşamada eski ve yeni bağlantı birlikte. Yenisi okunuyor,
// eskisi bir haftadır okunmuyorsa "taşınmış görünüyor" (migration.looks_moved); karar tüketici sahibinindir.
function readShort(u) {
  if (u?.state === 'seen') return u.days ? `${u.days} gün önce` : 'bugün';
  if (u?.state === 'not_seen') return `${u.observed_days} gündür görülmedi`;
  return u?.state === 'stale' ? 'ölçüm eski' : 'ölçülmüyor';
}
function lastReadCell(s) {
  if (!s.successor_usage) return h('span', { title: usageText(s.usage).textContent }, readShort(s.usage));
  return h('span', { title: 'Üretici ajanı açık oturumlardan ölçer; çok kısa süren oturumlar görülmeyebilir.' },
    `eski: ${readShort(s.usage)} · yeni: ${readShort(s.successor_usage)}`,
    s.looks_moved ? [' ', badge('ready', 'Taşınmış görünüyor')] : null);
}

function migrationSection(m, isOwner, reload) {
  if (!m.successor) {
    if (m.predecessors.length) {
      return h('div', { class: 'notice info' }, 'Bu sürüm şunların yerine geçer: ', m.predecessors.map((p, i) => [i ? ', ' : '',
        link(`#/sozlesme/${p.id}`, p.schema), p.live ? ` (${p.live} bağlantı hâlâ eski sürümde)` : ' (eski sürümde bağlantı kalmadı)']));
    }
    return isOwner ? h('details', { class: 'small' }, h('summary', {}, 'Kırıcı değişiklik mi gerekiyor? Yeni sürüm yayımlayın'),
      h('p', { class: 'muted' }, `Değişikliği bu şemada yapmayın: yeni sürümü ${m.next_schema} adıyla yayımlayın. Ajan katalog gönderince burada geçiş yardımcısı açılır; tüketiciler yan yana geçer, sonra eski sürüm kalkar.`),
      m.share_sql ? [h('p', { class: 'muted' }, 'Şemayı açtıktan sonra ajanın yetki verebilmesi için bir kez çalıştırın (ajan kurulumu yinelenmez):'), code(m.share_sql), copyButton(m.share_sql)] : null) : null;
  }
  const dl = m.deadline;
  const action = (s) => {
    const mine = owns(s.consumer) || hasRole('admin');
    if (s.stage === 'not_started') return mine ? link(`#/yeni?migrate=${s.id}`, 'Geçişi başlat') : h('span', { class: 'muted' }, 'Tüketici sahibi başlatır');
    if (s.stage === 'requested') return s.request_id ? link(`#/talep/${s.request_id}`, `T-${s.request_id}`) : link(`#/baglanti/${s.successor_subscription_id}`, `B-${s.successor_subscription_id}`);
    return mine ? link(`#/baglanti/${s.id}?islem=revoke`, 'Eskisini kes') : link(`#/baglanti/${s.successor_subscription_id}`, `B-${s.successor_subscription_id}`);
  };
  let form = null;
  if (m.can_set_deadline) {
    const date = h('input', { type: 'date', min: m.early_allowed ? new Date().toISOString().slice(0, 10) : m.min_date, max: m.max_date, value: dl.date || m.min_date, required: true });
    const note = h('input', { type: 'text', maxlength: 500, value: dl.note || '', placeholder: 'Ör. v2 özet görünümünü ekler; v1 Mart sonunda kalkar.' });
    const save = async (until) => {
      try { await api('PUT', `/api/contracts/${m.contract.id}/deprecation`, { until, note: note.value }); toast(until ? 'Kapanış tarihi kaydedildi; tüketicilere öneri düşer.' : 'Kapanış tarihi kaldırıldı.'); reload(); } catch (err) { toast(err.message, true); }
    };
    form = h('form', { class: 'stack', onsubmit: (e) => { e.preventDefault(); save(date.value); } },
      field('Eski sürümün kapanış tarihi', date, m.early_allowed ? `Öntanımlı en erken ${day(m.min_date)} (90 gün). Daha erkeni gerekçe ister.` : `Tüketicilere en az 90 gün: en erken ${day(m.min_date)}.`),
      field('Tüketicilere not', note),
      h('div', { class: 'row' }, h('button', { type: 'submit', class: 'primary' }, 'Kapanış tarihini kaydet'),
        dl.date ? h('button', { type: 'button', onclick: () => save(null) }, 'Kapanış tarihini kaldır') : null));
  }
  return section('Sürüm geçişi',
    h('div', { class: `notice ${NOTICE[dl.severity] || 'info'}` }, 'Yeni sürüm yayımda: ', link(`#/sozlesme/${m.successor.id}`, m.successor.schema), `. ${deadlineText(dl)}`),
    m.changes.length ? h('details', {}, h('summary', {}, `Sürümler arasındaki farklar (${m.changes.length})`),
      h('ul', { class: 'plain' }, m.changes.map((x) => h('li', {}, x.text, x.breaking ? [' ', badge('critical', 'Kırıcı')] : null)))) : null,
    m.subscriptions.length ? table([{ label: 'Tüketici', render: (s) => link(`#/baglanti/${s.id}`, s.consumer_name) }, { label: 'Ortam', key: 'env' },
      { label: 'Sütunlar', render: (s) => countsText(s.counts) }, { label: 'Aşama', render: (s) => s.stage_label },
      { label: 'Son okuma', render: lastReadCell }, { label: '', render: action }], m.subscriptions)
      : h('div', { class: 'notice ok' }, 'Eski sürümde etkin bağlantı kalmadı; üretici şemayı kaldırabilir.'),
    h('p', { class: 'small muted' }, 'Sıra: yeni sürüme yeni bağlantı (eski çalışmaya devam eder) → tüketici sorgularını yeni yerel şemaya taşır → eski bağlantı kesilir. Her adım dört gözlü taleptir; orkestratör sorgulara dokunmaz.'),
    form);
}

// Sahip kararının tabanı (ADR-0023): kaynak (beyan ya da tahmin) başka bir sınıf bildiriyorsa sahip kararının altında
// görünür; listede kaynağın sınıfı "(kaynak)" diye işaretlidir, onu seçmek sahip kararını kaldırır.
function sourceText(col) {
  const own = col.class_source === 'owner' && col.source_class && col.source_class !== col.classification;
  return `${SOURCE[col.class_source] || ''}${own ? ` · kaynak ${badge(col.source_class).textContent} bildiriyor` : ''}`;
}

// Sınıf düşürmenin dört gözü (ADR-0022): kişisel/kısıtlı sınıftan aşağı her değişiklik güvenlik onayına gider; karar
// verilene kadar eski (sıkı) sınıf geçerlidir. Sıkılaştırma ve iç → genel hemen uygulanır.
function classSelect(id, obj, col, info, reload) {
  const label = (k) => badge(k).textContent;
  const mark = (k) => (col.class_source === 'owner' && k === col.source_class ? ' (kaynak)' : '');
  const sel = h('select', { 'aria-label': `${obj}.${col.name} veri sınıfı` }, Object.entries(CLASS_HELP).map(([k, l]) => h('option', { value: k, selected: col.classification === k, title: l }, `${label(k)}${mark(k)}`)));
  sel.addEventListener('change', async () => {
    const lowering = SENSITIVE.includes(col.classification) && ORDER.indexOf(sel.value) < ORDER.indexOf(col.classification);
    let note = '';
    if (lowering) {
      note = await confirmDialog({ title: 'Veri sınıfını düşür', body: `${obj}.${col.name}: ${label(col.classification)} → ${label(sel.value)}. Düşürme güvenlik onaylayıcısına gider; onaylanana kadar eski sınıf geçerlidir.`,
        confirm: 'Onaya gönder', input: { label: 'Gerekçe', required: true, min: 10, minMessage: 'Neden artık daha düşük sınıfta olduğunu yazın (en az 10 karakter).', help: 'Güvenlik onaylayıcısı görür; denetim izine yazılır.' } });
    } else if (sel.value === 'restricted' || SENSITIVE.includes(col.classification)) {
      note = await confirmDialog({ title: 'Veri sınıfı değişikliği', body: `${obj}.${col.name}: ${CLASS_HELP[sel.value]}. Denetim izine yazılır.`, confirm: 'Kaydet', input: { label: 'Not (isteğe bağlı)' } });
    }
    if (note === null) { sel.value = col.classification; return; }
    try {
      const r = await api('PUT', `/api/contracts/${id}/columns/${obj}/${col.name}/classification`, { classification: sel.value, note });
      if (r.status === 'pending') {
        sel.value = col.classification;
        toast('Düşürme güvenlik onayına gönderildi; onaylanana kadar eski sınıf geçerli.');
        if (r.change) mount(info, classChangeLine(r.change, reload)); else reload();
      } else { toast(mark(sel.value) ? 'Sahip kararı kaldırıldı; sütun kaynağın sınıfında.' : 'Veri sınıfı kaydedildi.'); reload(); }
    } catch (err) { sel.value = col.classification; toast(err.message, true); }
  });
  return sel;
}

function proposer(ch) { return ch.proposed_by.startsWith('katalog:') ? `Katalog (${ch.source_label})` : ch.proposed_by; }

function classChangeLine(ch, reload) {
  const withdraw = async () => {
    if (!(await confirmDialog({ title: 'Düşürme önerisini geri çek', body: 'Öneri karar beklemekten çıkar; sütun eski sınıfta kalır.', confirm: 'Geri çek' }))) return;
    try { await api('POST', `/api/class-changes/${ch.id}/withdraw`); toast('Öneri geri çekildi.'); reload(); } catch (err) { toast(err.message, true); }
  };
  if (ch.status === 'rejected') {
    return h('div', { class: 'small muted' }, `→ ${ch.new_label} düşürmesi reddedildi (${ch.decided_by}${ch.decision_note ? `: ${ch.decision_note}` : ''}).`);
  }
  return h('div', { class: 'small' }, badge('warning', 'Onay bekliyor'), ` → ${ch.new_label} düşürmesi (${proposer(ch)}). Onaylanana kadar eski sınıf geçerli. `,
    ch.can_decide ? link('#/onay', 'Karar ver') : null,
    ch.can_withdraw ? h('button', { type: 'button', class: 'link', onclick: withdraw }, 'Geri çek') : null);
}

function classChange(ch, reload) {
  const where = `${ch.schema}.${ch.object}.${ch.column}`;
  const decide = async (verdict) => {
    const note = await confirmDialog({ title: verdict === 'approve' ? 'Sınıf düşürmesini onayla' : 'Sınıf düşürmesini reddet',
      body: verdict === 'approve' ? `${where} hemen ${ch.new_label} olur. Bu sütunu okuyan bağlantılar ve yeni talepler yeni sınıfla değerlendirilir. Karar denetim izine düşer.` : 'Eski sınıf korunur; öneren gerekçenizi görür.',
      confirm: verdict === 'approve' ? 'Onayla' : 'Reddet', danger: verdict !== 'approve',
      input: { label: verdict === 'approve' ? 'Not (isteğe bağlı)' : 'Ret gerekçesi', required: verdict !== 'approve', min: 5, minMessage: 'Ret gerekçesi yazın.' } });
    if (note === null) return;
    try {
      const d = await api('POST', `/api/class-changes/${ch.id}/decision`, { verdict, note });
      toast(d.status === 'applied' ? 'Sınıf düşürüldü.' : d.status === 'stale' ? 'Uygulanmadı: sütunun sınıfı öneriden sonra değişmiş.' : 'Öneri reddedildi; eski sınıf korunuyor.', d.status === 'stale');
      reload();
    } catch (err) { toast(err.message, true); }
  };
  return h('div', { class: 'panel' },
    h('div', { class: 'row' }, h('strong', {}, `${ch.app} · ${ch.env} · ${where}`), badge(ch.status, ch.status_label),
      h('span', { class: 'small muted' }, `${proposer(ch)} · ${fmtDate(ch.proposed_at)}`)),
    kv([['Değişiklik', `${ch.old_label} → ${ch.new_label}`], ['Kaynak', ch.source_label], ['Gerekçe', ch.note || '—'], ['Sözleşme', link(`#/sozlesme/${ch.contract_id}`, 'Sütunu ve kullananları gör')]]),
    ch.can_decide ? h('div', { class: 'row' },
      h('button', { type: 'button', class: 'primary', onclick: () => decide('approve') }, 'Onayla'),
      h('button', { type: 'button', class: 'danger', onclick: () => decide('reject') }, 'Reddet')) : null);
}

// ------------------------------------------------------------------------------------------------ bağlantılar

export async function subscriptions(main) {
  const data = await api('GET', '/api/subscriptions');
  mount(main, h('h1', {}, 'Bağlantılar'), h('p', { class: 'lead' }, 'Bir uygulamanın başka bir uygulamanın verisini okuduğu onaylı FDW bağlantıları.'),
    h('div', { class: 'row' }, h('a', { class: 'btn primary', href: '#/yeni' }, 'Yeni bağlantı iste')),
    table([{ label: 'Okuyan ← paylaşan', render: (s) => link(`#/baglanti/${s.id}`, `${s.consumer} ← ${s.producer}`) }, { label: 'Ortam', key: 'env' },
      { label: 'Şema', key: 'schema_name' }, { label: 'Görünüm', key: 'objects' }, { label: 'Durum', render: (s) => badge(s.status) },
      { label: 'Sağlık', render: (s) => badge(s.health) }, { label: 'Güncelleme', render: (s) => ago(s.updated_at) }],
    data.items.filter((s) => s.status !== 'draft'), (s) => { location.hash = `#/baglanti/${s.id}`; }));
}

async function newRequest(kind, sid, title, body, danger) {
  const just = await confirmDialog({ title, body, confirm: 'Talebi gönder', danger, input: { label: 'Gerekçe', required: kind === 'revoke', min: 5, minMessage: 'Kısa bir gerekçe yazın.', help: 'Onaylayanlar görür; denetim izine yazılır.' } });
  if (just === null) return;
  try {
    const r = await api('POST', '/api/requests', { kind, subscription_id: Number(sid), justification: just });
    toast(`${r.code} oluşturuldu; onay bekliyor.`);
    location.hash = `#/talep/${r.id}`;
  } catch (err) { toast(err.message, true); }
}

export async function subscriptionDetail(main, route) {
  const id = route.args[0];
  const [s, hl] = await Promise.all([api('GET', `/api/subscriptions/${id}`), api('GET', `/api/subscriptions/${id}/health`)]);
  const spec = s.applied_spec || s.spec;
  const canAct = owns(spec.consumer) || owns(spec.producer);
  const live = ['active', 'broken'].includes(s.status);
  mount(main, h('p', { class: 'small' }, link('#/baglantilar', '← Bağlantılar')),
    h('h1', {}, `${spec.consumer} ← ${spec.producer} (${spec.env})`),
    h('div', { class: 'row' }, badge(s.status), badge(s.health)),
    hl.detail && hl.detail.label ? h('div', { class: 'notice bad' }, h('strong', {}, hl.detail.label), hl.detail.message ? ` — ${hl.detail.message}` : '') : null,
    migrationBanner(s.migration, id, canAct),
    canAct && live ? h('div', { class: 'row' },
      h('a', { class: 'btn', href: `#/yeni?modify=${id}` }, 'Sütunları değiştir'),
      h('button', { type: 'button', onclick: () => newRequest('rotate', id, 'Kimlik bilgisini yenile', 'Yeni parola tüketici ajanında üretilir; kimse görmez. Bağlantı kesintisiz sürer.') }, 'Parolayı yenile'),
      h('button', { type: 'button', class: 'danger', onclick: () => newRequest('revoke', id, 'Bağlantıyı kes', 'Onaylanınca önce üreticide erişim kapanır (okuma anında durur), sonra tüketicideki tanımlar kaldırılır.', true) }, 'Bağlantıyı kes')) : null,
    h('div', { class: 'grid two' },
      section('Tanım', kv([['Paylaşım şeması', spec.schema], ['Yerel şema', spec.local_schema], ['Okuyucu roller', (spec.reader_roles || []).join(', ')],
        ['Amaç', spec.purpose], ['Kimlik doğrulama', spec.auth === 'cert' ? 'Kurum sertifikası' : 'SCRAM (parola tüketicide üretilir)'],
        ['Parola yenileme', fmtDate(hl.credential_rotated_at)], ['Bağlantı sınırı', spec.connection_limit], ['Son okuma', usageText(s.usage)]]),
      h('h3', {}, 'Seçilen sütunlar'), h('ul', { class: 'plain' }, Object.entries(spec.selection || {}).map(([o, cols]) => h('li', {}, h('strong', {}, o), `: ${cols.join(', ')}`)))),
      section('Sağlık ve sapma', hl.drift.length ? h('div', { class: 'stack' }, hl.drift.map((d) => h('div', { class: `notice ${{ error: 'bad', warning: 'warn' }[d.severity] || 'info'}` }, d.message)))
        : h('div', { class: 'notice ok' }, live ? 'Onaylı tanım ile veritabanlarındaki durum aynı.' : 'Bağlantı etkin değil.'),
      h('h3', {}, 'Son yoklamalar'), table([{ label: 'Zaman', render: (p) => fmtDate(p.at) }, { label: 'Sonuç', render: (p) => badge(p.ok ? 'ok' : 'down') },
        { label: 'Süre', render: (p) => (p.latency_ms != null ? `${p.latency_ms} ms` : '—') }, { label: 'Hata', render: (p) => p.error_class || '' }], hl.probes.slice(0, 10)))),
    section('Talepler', table([{ label: 'Talep', render: (r) => link(`#/talep/${r.id}`, `T-${r.id}`) }, { label: 'Tür', key: 'kind' },
      { label: 'Durum', render: (r) => badge(r.status) }, { label: 'Açan', key: 'requested_by' }, { label: 'Tarih', render: (r) => fmtDate(r.created_at) }], s.requests)));
  const op = route.query.get('islem');
  if (op === 'rotate' && canAct && live) newRequest('rotate', id, 'Kimlik bilgisini yenile', 'Yeni parola tüketici ajanında üretilir.');
  if (op === 'revoke' && canAct && live) newRequest('revoke', id, 'Bağlantıyı kes', 'Önce üreticide erişim kapanır.', true);
}

// Kullanım ölçümü (ADR-0020): üretici ajanı açık FDW oturumlarından ölçer; "görülmedi" "okunmadı" demek değildir.
function usageText(u) {
  const note = 'Üretici ajanı açık oturumlardan ölçer; çok kısa süren oturumlar görülmeyebilir.';
  const text = {
    hidden: 'Ölçülmüyor: üretici ajanı oturum zamanlarını göremiyor',
    stale: `Ölçüm güncel değil (son bildirim ${fmtDate(u?.reported_at)})`,
    seen: `${fmtDate(u?.last_read_at)} (${u?.days ? `${u.days} gün önce` : 'bugün'})`,
    not_seen: `${day(u?.observed_since)} tarihinden beri okuma görülmedi`,
  }[u?.state] || 'Ölçülmüyor (üretici ajanı bildirmedi)';
  return h('span', { title: note }, text);
}

function migrationBanner(m, id, canAct) {
  if (!m) return null;
  const next = {
    not_started: canAct ? h('a', { class: 'btn primary', href: `#/yeni?migrate=${id}` }, 'Yeni sürüme geç') : null,
    requested: m.request_id ? link(`#/talep/${m.request_id}`, `Yeni sürüm talebi: T-${m.request_id}`) : null,
    parallel: [link(`#/baglanti/${m.successor_subscription_id}`, `Yeni sürüm bağlantısı: B-${m.successor_subscription_id}`), '. Sorgular taşınınca bu bağlantıyı kesin.'],
  }[m.stage];
  return h('div', { class: `notice ${NOTICE[m.deadline.severity] || 'info'}` },
    h('strong', {}, `Bu bağlantı ${m.from.schema} sürümünde; yeni sürüm ${m.to.schema} yayımda. `), deadlineText(m.deadline), ' ',
    h('span', {}, `Aşama: ${m.stage_label}. `), next);
}

// ------------------------------------------------------------------------------------------------ sihirbaz

const STEPS = ['Uygulamalar', 'Paylaşım', 'Sütunlar', 'Amaç', 'Önizleme'];

export async function wizard(main, route) {
  const [appsData, envs] = await Promise.all([api('GET', '/api/apps'), api('GET', '/api/environments')]);
  const names = Object.fromEntries(appsData.items.map((a) => [a.key, a.name]));
  const w = { step: 0, kind: 'create', spec: { env: route.query.get('env') || envs.items.at(-1)?.key, consumer: '', producer: route.query.get('producer') || '', schema: route.query.get('schema') || '', selection: {}, purpose: '' }, contract: null, sid: null };
  const modify = route.query.get('modify');
  if (modify) {
    const s = await api('GET', `/api/subscriptions/${modify}`);
    const spec = s.applied_spec || s.spec;
    Object.assign(w, { kind: 'modify', sid: Number(modify), step: 2 });
    w.spec = JSON.parse(JSON.stringify(spec));
  }
  const migrate = route.query.get('migrate');
  if (migrate) {             // yeni sürüme geçiş: taslak yardımcıdan, talep yine "yeni bağlantı" ve dört gözlü (ADR-0018)
    w.migration = await api('GET', `/api/subscriptions/${migrate}/migration`);
    Object.assign(w, { step: 2, spec: JSON.parse(JSON.stringify(w.migration.draft)) });
  }
  const firstStep = w.kind === 'modify' || w.migration ? 2 : 0;
  const body = h('div');
  const steps = h('ol', { class: 'wizard-steps', 'aria-label': 'Adımlar' });
  const draw = async () => {
    mount(steps, STEPS.map((t, i) => h('li', { 'aria-current': i === w.step ? 'step' : null, class: i < w.step ? 'done' : null }, `${i + 1}. ${t}`)));
    mount(body, loading());
    try { await [stepApps, stepContract, stepColumns, stepPurpose, stepPreview][w.step](); } catch (err) { mount(body, errorBox(err)); }
    body.querySelector('select, input, textarea, button.primary')?.focus();
  };
  const nav = (canNext, nextLabel = 'İleri') => h('div', { class: 'row' },
    w.step > firstStep ? h('button', { type: 'button', onclick: () => { w.step -= 1; draw(); } }, 'Geri') : null,
    h('button', { type: 'submit', class: 'primary', disabled: !canNext }, nextLabel));
  const form = (children, onNext) => h('form', { class: 'panel', onsubmit: (e) => { e.preventDefault(); onNext(); } }, children);

  async function stepApps() {
    const env = h('select', {}, envs.items.map((e) => h('option', { value: e.key, selected: e.key === w.spec.env }, e.name)));
    const mineFirst = [...appsData.items].sort((a, b) => Number(owns(b.key)) - Number(owns(a.key)));
    const cons = h('select', { required: true }, h('option', { value: '' }, 'Seçin'), mineFirst.map((a) => h('option', { value: a.key, selected: a.key === w.spec.consumer }, a.name)));
    const prod = h('select', { required: true }, h('option', { value: '' }, 'Seçin'), appsData.items.map((a) => h('option', { value: a.key, selected: a.key === w.spec.producer }, a.name)));
    const msg = h('div');
    mount(body, form([h('h2', {}, 'Hangi uygulama, kimin verisini okuyacak?'),
      field('Ortam', env, 'Test bağlantısı yalnız test verisini okur; ortamlar karışmaz.'),
      field('Veriyi okuyacak uygulama (tüketici)', cons), field('Veriyi paylaşan uygulama (üretici)', prod), msg, nav(true)], () => {
      if (!cons.value || !prod.value) { mount(msg, errorBox({ message: 'İki uygulamayı da seçin.' })); return; }
      if (cons.value === prod.value) { mount(msg, errorBox({ message: 'Uygulama kendi verisini FDW ile okumaz; aynı veritabanında zaten erişebilir.' })); return; }
      Object.assign(w.spec, { env: env.value, consumer: cons.value, producer: prod.value });
      w.step = 1; draw();
    }));
  }

  async function stepContract() {
    const data = await api('GET', `/api/contracts?app=${encodeURIComponent(w.spec.producer)}&env=${encodeURIComponent(w.spec.env)}`);
    const live = data.items.filter((c) => c.status === 'published');
    if (!live.length) {
      mount(body, h('div', { class: 'panel' }, h('div', { class: 'notice warn' }, `${names[w.spec.producer] || w.spec.producer} bu ortamda henüz paylaşım yayınlamıyor. Üretici ajanı katalog gönderdiğinde burada görünür.`), nav(false)));
      body.querySelector('button')?.addEventListener('click', () => { w.step = 0; draw(); });
      return;
    }
    const pick = h('fieldset', {}, h('legend', {}, 'Paylaşım şeması'), live.map((c, i) => h('label', { class: 'check' },
      h('input', { type: 'radio', name: 'schema', value: c.schema, checked: c.schema === w.spec.schema || (!w.spec.schema && i === 0) }),
      h('span', {}, h('strong', {}, c.schema), ` — ${c.objects} görünüm, ${c.columns} sütun`))));
    mount(body, form([h('h2', {}, `${names[w.spec.producer]} hangi paylaşımı sunuyor?`), pick, nav(true)], () => {
      const v = pick.querySelector('input:checked')?.value;
      if (v !== w.spec.schema) w.spec.selection = {};
      w.spec.schema = v; w.step = 2; draw();
    }));
  }

  async function stepColumns() {
    const list = await api('GET', `/api/contracts?app=${encodeURIComponent(w.spec.producer)}&env=${encodeURIComponent(w.spec.env)}`);
    const summary = list.items.find((c) => c.schema === w.spec.schema);
    if (!summary) throw new Error('Sözleşme bulunamadı.');
    w.contract = await api('GET', `/api/contracts/${summary.id}`);
    const msg = h('div');
    const m = w.migration;
    const fresh = new Set((m?.added || []).map((a) => `${a.object}.${a.column}`));
    const boxes = w.contract.content.objects.map((o) => h('fieldset', {}, h('legend', {}, `${o.name}${o.description ? ` — ${o.description}` : ''}`),
      h('div', { class: 'cols' }, o.columns.map((c) => h('label', { class: 'check' },
        h('input', { type: 'checkbox', 'data-obj': o.name, value: c.name, disabled: c.classification === 'restricted', checked: (w.spec.selection[o.name] || []).includes(c.name) }),
        h('span', {}, c.name, ' ', c.classification !== 'internal' ? badge(c.classification) : null, fresh.has(`${o.name}.${c.name}`) ? badge('info', 'yeni') : null,
          c.description ? h('span', { class: 'small muted' }, ` ${c.description}`) : null))))));
    const migNote = m ? h('div', { class: 'notice info' },
      h('strong', {}, `Sürüm geçişi: ${m.from.schema} → ${m.to.schema}. `),
      `Eski bağlantıdaki sütunlar işaretli geldi (${countsText(m.counts)}). Yeni yerel şema: ${w.spec.local_schema}; eski bağlantı siz kesene kadar çalışır.`,
      m.notes.length ? h('ul', { class: 'plain' }, m.notes.map((n) => h('li', {}, n))) : null) : null;
    mount(body, form([h('h2', {}, 'Hangi sütunlar gerekli?'), migNote,
      h('p', { class: 'muted' }, 'Yalnız işinizin gerektirdiği sütunları seçin. Kişisel veri güvenlik onayı ister; kısıtlı sütun paylaşılamaz. Seçmediğiniz sütun tüketicide hiç görünmez.'),
      boxes, msg, nav(true)], () => {
      const sel = {};
      for (const cb of body.querySelectorAll('input[type=checkbox]:checked')) (sel[cb.dataset.obj] ||= []).push(cb.value);
      if (!Object.keys(sel).length) { mount(msg, errorBox({ message: 'En az bir sütun seçin.' })); return; }
      w.spec.selection = sel; w.step = 3; draw();
    }));
  }

  async function stepPurpose() {
    const purpose = h('textarea', { required: true, maxlength: 1000, value: w.spec.purpose || '' });
    const isEvren = appsData.items.find((a) => a.key === w.spec.producer)?.adapter === 'evren';
    const classes = h('input', { type: 'text', value: (w.spec.scope?.classes || []).join(', '), placeholder: 'cmdb_ci_server, cmdb_ci_database' });
    const just = h('textarea', { maxlength: 2000, value: w.justification || '' });
    mount(body, form([h('h2', {}, 'Neden gerekli?'),
      field('Amaç', purpose, 'Onaylayanlar bunu okur; kişisel veride zorunludur (KVKK amaçla sınırlılık). Ör. "Risk kaydında etkilenen sunucuyu göstermek".'),
      isEvren ? field('Satır kapsamı: CI sınıfları (isteğe bağlı)', classes, 'Boş bırakılırsa bütün sınıflar. Evren aracı uygular.') : null,
      field('Gerekçe / talep notu (isteğe bağlı)', just, 'Ör. değişiklik kaydı numarası.'), nav(true, 'Önizle')], () => {
      w.spec.purpose = purpose.value.trim();
      if (isEvren) {
        const cl = classes.value.split(',').map((x) => x.trim()).filter(Boolean);
        w.spec.scope = cl.length ? { ...(w.spec.scope || {}), classes: cl } : Object.fromEntries(Object.entries(w.spec.scope || {}).filter(([k]) => k !== 'classes'));
      }
      w.justification = just.value.trim(); w.step = 4; draw();
    }));
  }

  async function stepPreview() {
    const payload = { kind: w.kind, spec: w.spec, ...(w.sid ? { subscription_id: w.sid } : {}) };
    const p = await api('POST', '/api/requests/preview', payload);
    const errors = p.issues.filter((i) => i.severity === 'error');
    const warns = p.issues.filter((i) => i.severity !== 'error');
    const ex = p.explanation || {};
    const msg = h('div');
    mount(body, form([h('h2', {}, `Önizleme: ${p.kind_label}`),
      errors.length ? h('div', { class: 'notice bad', role: 'alert' }, h('strong', {}, 'Gönderilmeden önce düzeltilmeli:'), h('ul', { class: 'plain' }, errors.map((i) => h('li', {}, i.message)))) : null,
      warns.length ? h('div', { class: 'notice warn' }, h('ul', { class: 'plain' }, warns.map((i) => h('li', {}, i.message)))) : null,
      ex.summary ? section('Sade özet', h('ul', { class: 'plain' }, ex.summary.map((s) => h('li', {}, s)))) : null,
      ex.plan ? section('Ne olacak?', ex.plan.phases.map((ph) => h('div', {}, h('h3', {}, ph.title), h('ol', { class: 'steps' }, ph.steps.map((s) => h('li', {}, s))))),
        ex.plan.notes.length ? h('div', { class: 'notice' }, ex.plan.notes.join(' ')) : null) : null,
      ex.sql ? h('details', { class: 'panel' }, h('summary', {}, 'Ajanların çalıştıracağı SQL (teknik)'),
        h('p', { class: 'small muted' }, 'Orkestratör SQL göndermez; ajanlar bu SQL\'i kendi şablonlarından üretir. Parola yerine yer tutucu gösterilir.'),
        ex.sql.map((s) => h('div', {}, h('h3', {}, s.title), code(s.statements.join(';\n') + ';')))) : null,
      section('Gerekecek onaylar', p.approvals.length ? h('ul', { class: 'plain' }, p.approvals.map((a) => h('li', {}, h('strong', {}, a.label), a.reason ? ` — ${a.reason}` : '')))
        : h('p', {}, 'Ek onay gerekmiyor.'), h('p', { class: 'small muted' }, 'Talebi açan kişi onaylayamaz (dört göz).')),
      msg, nav(!errors.length && p.ok, 'Talebi gönder')], async () => {
      try {
        const r = await api('POST', '/api/requests', { ...payload, justification: w.justification || '' });
        toast(`${r.code} oluşturuldu; onaylayanlara düştü.`);
        location.hash = `#/talep/${r.id}`;
      } catch (err) { mount(msg, errorBox(err)); }
    }));
  }

  mount(main, h('h1', {}, w.kind === 'modify' ? 'Bağlantı değişikliği' : w.migration ? 'Yeni sürüme geçiş' : 'Yeni veri bağlantısı'),
    h('p', { class: 'lead' }, 'Adım adım: kim kimin verisini okuyacak, hangi sütunlar, neden. Sonunda ne olacağını sade dille ve SQL olarak görürsünüz; onaydan sonra ajanlar uygular. DBA gerekmez.'),
    steps, body);
  await draw();
}

// ------------------------------------------------------------------------------------------------ talepler

const REQ_COLS = [
  { label: 'Talep', render: (r) => link(`#/talep/${r.id}`, r.code || `T-${r.id}`) }, { label: 'Tür', render: (r) => r.kind_label || r.kind },
  { label: 'Bağlantı', render: (r) => `${r.consumer} ← ${r.producer} (${r.env})` }, { label: 'Durum', render: (r) => badge(r.status, r.status_label) },
  { label: 'Açan', render: (r) => r.requested_by_name || r.requested_by }, { label: 'Tarih', render: (r) => fmtDate(r.created_at) },
];

export async function requestsView(main, route) {
  const status = route.query.get('durum') || 'open';
  const data = await api('GET', `/api/requests?status=${encodeURIComponent(status)}`);
  const tabs = [['open', 'Açık'], ['done', 'Tamamlanan'], ['failed', 'Başarısız'], ['rejected', 'Reddedilen']];
  mount(main, h('h1', {}, 'Talepler'), h('div', { class: 'row' }, tabs.map(([k, l]) => h('a', { class: k === status ? 'btn primary' : 'btn', href: `#/talepler?durum=${k}` }, l))),
    h('p'), table(REQ_COLS, data.items, (r) => { location.hash = `#/talep/${r.id}`; }));
}

export async function inboxView(main) {
  const data = await api('GET', '/api/inbox');
  const reload = () => inboxView(main);
  mount(main, h('h1', {}, 'Onay kutusu'), h('p', { class: 'lead' }, 'Sahip olduğunuz uygulamalar ya da güvenlik onaylayıcısı sıfatınızla kararınızı bekleyen talepler.'),
    data.items.length ? table(REQ_COLS, data.items, (r) => { location.hash = `#/talep/${r.id}`; }) : h('div', { class: 'notice ok' }, 'Kararınızı bekleyen talep yok.'),
    data.settings.length ? h('div', {}, h('h2', {}, 'Ayar değişiklikleri'), data.settings.map((ch) => settingChange(ch, reload))) : null,
    data.classes?.length ? h('div', {}, h('h2', {}, 'Veri sınıfı düşürmeleri'), h('p', { class: 'small muted' }, 'Kişisel ya da kısıtlı sınıftan düşürme sizin onayınızı bekliyor; o zamana kadar eski sınıf geçerli.'), data.classes.map((ch) => classChange(ch, reload))) : null);
}

// ------------------------------------------------------------------------------------------------ ayarlar (dört göz)

function settingValue(v, unit) { return typeof v === 'boolean' ? (v ? 'açık' : 'kapalı') : `${v}${unit ? ` ${unit}` : ''}`; }

function settingChange(ch, reload) {
  const decide = async (verdict) => {
    const note = await confirmDialog({ title: verdict === 'approve' ? 'Ayar değişikliğini onayla' : 'Ayar değişikliğini reddet',
      body: verdict === 'approve' ? 'Onayınızla ayar hemen değişir; karar denetim izine düşer.' : 'Öneren gerekçenizi görür.',
      confirm: verdict === 'approve' ? 'Onayla' : 'Reddet', danger: verdict !== 'approve',
      input: { label: verdict === 'approve' ? 'Not (isteğe bağlı)' : 'Ret gerekçesi', required: verdict !== 'approve', min: 5, minMessage: 'Ret gerekçesi yazın.' } });
    if (note === null) return;
    try {
      const d = await api('POST', `/api/settings/changes/${ch.id}/decision`, { verdict, note });
      toast(d.status === 'applied' ? 'Ayar değişti.' : d.status === 'stale' ? 'Uygulanmadı: ayar öneriden sonra değişmiş; yeniden önerilmeli.' : 'Öneri reddedildi.', d.status === 'stale');
      reload();
    } catch (err) { toast(err.message, true); }
  };
  const withdraw = async () => {
    if (!(await confirmDialog({ title: 'Öneriyi geri çek', body: 'Öneri karar beklemekten çıkar; ayar değişmez.', confirm: 'Geri çek' }))) return;
    try { await api('POST', `/api/settings/changes/${ch.id}/withdraw`); toast('Öneri geri çekildi.'); reload(); } catch (err) { toast(err.message, true); }
  };
  return h('div', { class: 'panel' },
    h('div', { class: 'row' }, h('strong', {}, ch.label), badge(ch.status, ch.status_label), ch.relaxes ? badge('warning', 'Gevşetme') : null,
      h('span', { class: 'small muted' }, `${ch.proposed_by} · ${fmtDate(ch.proposed_at)}`)),
    h('ul', { class: 'plain' }, ch.changes.map((c) => h('li', {}, `${c.label}: ${settingValue(c.old, c.unit)} → ${settingValue(c.new, c.unit)}`))),
    kv([['Gerekçe', ch.reason], ch.status === 'pending' ? ['Kim onaylar', ch.needs] : ['Karar', `${ch.decided_by || '—'} · ${fmtDate(ch.decided_at)}${ch.decision_note ? ` · ${ch.decision_note}` : ''}`]]),
    ch.can_decide || ch.can_withdraw ? h('div', { class: 'row' },
      ch.can_decide ? h('button', { type: 'button', class: 'primary', onclick: () => decide('approve') }, 'Onayla') : null,
      ch.can_decide ? h('button', { type: 'button', class: 'danger', onclick: () => decide('reject') }, 'Reddet') : null,
      ch.can_withdraw ? h('button', { type: 'button', onclick: withdraw }, 'Geri çek') : null) : null);
}

function settingForm(item, pending, canPropose, reload) {
  const inputs = {};
  const controls = item.fields.map((f) => {
    if (f.kind === 'flag') {
      inputs[f.name] = h('input', { type: 'checkbox', checked: item.value[f.name] });
      return h('label', { class: 'check' }, inputs[f.name], f.label);
    }
    inputs[f.name] = h('input', { type: 'number', min: f.min, max: f.max, step: 1, required: true, value: String(item.value[f.name]) });
    return field(`${f.label} (${f.unit})`, inputs[f.name], `${f.min}–${f.max}; öntanımlı ${item.defaults[f.name]}`);
  });
  const reason = h('textarea', { required: true, minlength: 10, maxlength: 500 });
  const open = pending.find((c) => c.key === item.key);
  if (!canPropose || open) {
    Object.values(inputs).forEach((i) => { i.disabled = true; });
  }
  return section(item.label, h('p', { class: 'small muted' }, item.help),
    h('form', { onsubmit: async (e) => {
      e.preventDefault();
      const value = Object.fromEntries(item.fields.map((f) => [f.name, f.kind === 'flag' ? inputs[f.name].checked : Number(inputs[f.name].value)]));
      try {
        const ch = await api('POST', `/api/settings/${item.key}/changes`, { value, reason: reason.value.trim() });
        toast(ch.relaxes ? 'Öneri kaydedildi; gevşetme olduğu için güvenlik onaylayıcısı onaylayacak.' : 'Öneri kaydedildi; başka bir yönetici ya da güvenlik onaylayıcısı onaylayacak.');
        reload();
      } catch (err) { toast(err.message, true); }
    } }, controls,
    open ? h('div', { class: 'notice warn', role: 'status' }, 'Bu ayar için onay bekleyen bir öneri var; sonuçlanınca yeni öneri yapılabilir.')
      : canPropose ? h('div', {}, field('Gerekçe', reason, 'Neden değişiyor, kimin isteği? (10–500 karakter) Ayar, başka biri onaylayınca değişir.'),
        h('button', { type: 'submit', class: 'primary' }, 'Değişikliği öner')) : null));
}

async function settingsSection(container) {
  const data = await api('GET', '/api/settings');
  const reload = () => settingsSection(container);
  const pending = data.changes.filter((c) => c.status === 'pending');
  mount(container, h('h2', {}, 'Ayarlar (dört göz)'),
    h('p', { class: 'small muted' }, 'Ayar doğrudan değişmez: yönetici önerir, başka biri onaylar. Gevşetmeyi yalnız güvenlik onaylayıcısı onaylar.'),
    pending.map((ch) => settingChange(ch, reload)),
    data.settings.map((item) => settingForm(item, pending, data.can_propose, reload)),
    data.changes.some((c) => c.status !== 'pending') ? h('details', { class: 'panel' }, h('summary', {}, 'Geçmiş öneriler'),
      data.changes.filter((c) => c.status !== 'pending').map((ch) => settingChange(ch, reload))) : null);
}

export async function requestDetail(main, route) {
  const rid = route.args[0];
  const r = await api('GET', `/api/requests/${rid}`);
  const ex = r.explanation || {};
  const reload = () => requestDetail(main, route);
  const decide = async (verdict) => {
    const comment = await confirmDialog({ title: verdict === 'approve' ? 'Onayla' : 'Reddet', body: verdict === 'approve' ? `${r.my_capacities.length > 1 ? 'Sahip olduğunuz bütün sıfatlarla' : 'Sıfatınızla'} onaylıyorsunuz. Onaydan sonra ajanlar uygular.` : 'Talep eden gerekçeyi görür.',
      confirm: verdict === 'approve' ? 'Onayla' : 'Reddet', danger: verdict !== 'approve', input: { label: 'Yorum', required: verdict !== 'approve', min: 5, minMessage: 'Ret gerekçesi yazın.' } });
    if (comment === null) return;
    try { const d = await api('POST', `/api/requests/${rid}/decision`, { verdict, comment }); toast(d.status === 'applying' ? 'Onaylandı; ajanlar uyguluyor.' : d.status === 'approved' ? `Onaylandı; ${(d.waiting || []).join(' ve ')} ajanı bekleniyor (ajan bağlanınca uygulama kendiliğinden başlar).` : 'Karar kaydedildi.'); reload(); } catch (err) { toast(err.message, true); }
  };
  const act = async (path, okText, dialog) => {
    let body = {};
    if (dialog) { const reason = await confirmDialog(dialog); if (reason === null) return; body = { reason: typeof reason === 'string' ? reason : '' }; }
    try { await api('POST', `/api/requests/${rid}/${path}`, path === 'cancel' ? body : undefined); toast(okText); reload(); } catch (err) { toast(err.message, true); }
  };
  mount(main, h('p', { class: 'small' }, link('#/talepler', '← Talepler')),
    h('h1', {}, `${r.code}: ${r.kind_label}`),
    h('div', { class: 'row' }, badge(r.status, r.status_label), r.production ? badge('warning', 'Üretim') : null, r.personal ? badge('personal') : null, r.emergency ? badge('critical', 'Acil') : null,
      h('span', { class: 'small muted' }, `${r.requested_by_name} · ${fmtDate(r.created_at)}`)),
    r.error ? h('div', { class: 'notice bad', role: 'alert' }, h('strong', {}, `${r.error.phase_index + 1}. aşamada durdu: ${r.error.label}`), r.error.message ? h('div', { class: 'small' }, r.error.message) : null) : null,
    h('div', { class: 'row' },
      r.can_approve ? h('button', { type: 'button', class: 'primary', onclick: () => decide('approve') }, 'Onayla') : null,
      r.can_decide ? h('button', { type: 'button', class: 'danger', onclick: () => decide('reject') }, 'Reddet') : null,
      r.can_retry ? h('button', { type: 'button', onclick: () => act('retry', 'Yeniden deneniyor.') }, 'Yeniden dene') : null,
      r.status === 'approved' && r.can_cancel ? h('button', { type: 'button', onclick: () => act('apply', 'Uygulama denendi.') }, 'Şimdi uygula') : null,
      r.can_cancel ? h('button', { type: 'button', onclick: () => act('cancel', 'Talep geri çekildi.', { title: 'Talebi geri çek', confirm: 'Geri çek', input: { label: 'Neden (isteğe bağlı)' } }) }, 'Geri çek') : null,
      r.subscription_id ? link(`#/baglanti/${r.subscription_id}`, 'Bağlantıyı aç') : null),
    h('div', { class: 'grid two' },
      section('Özet', ex.summary ? h('ul', { class: 'plain' }, ex.summary.map((s) => h('li', {}, s))) : null, r.justification ? kv([['Gerekçe', r.justification]]) : null),
      section('Onaylar', h('ul', { class: 'plain' }, r.needed.map((n) => h('li', {}, n.done ? '✓ ' : '○ ', h('strong', {}, n.label), n.reason ? h('span', { class: 'small muted' }, ` — ${n.reason}`) : null))),
        r.approvals.length ? table([{ label: 'Kim', render: (a) => h('span', {}, a.display_name, a.is_demo ? ' ' : '', a.is_demo ? badge('warning', 'demo') : null) }, { label: 'Sıfat', key: 'capacity_label' },
          { label: 'Karar', render: (a) => badge(a.verdict === 'approve' ? 'ok' : 'down', a.verdict === 'approve' ? 'Onay' : 'Ret') }, { label: 'Yorum', key: 'comment' }, { label: 'Zaman', render: (a) => fmtDate(a.decided_at) }], r.approvals) : h('p', { class: 'muted' }, 'Henüz karar yok.'),
        r.distinct_approvers ? h('p', { class: 'small muted' }, 'Politika: her sıfat ayrı kişiden.') : null)),
    r.jobs.length ? section('Uygulama', table([{ label: 'Aşama', render: (j) => `${j.phase_index + 1}. ${j.app} (${j.side === 'consumer' ? 'tüketici' : 'üretici'})` },
      { label: 'Durum', render: (j) => badge(j.status) }, { label: 'Deneme', key: 'attempts' }, { label: 'Bitiş', render: (j) => fmtDate(j.finished_at) },
      { label: 'Hata', render: (j) => (j.error_label ? h('div', {}, j.error_label, h('div', { class: 'small muted' }, j.error_message || '')) : '') }], r.jobs)) : null,
    ex.plan ? section('Plan', ex.plan.phases.map((ph) => h('div', {}, h('h3', {}, ph.title), h('ol', { class: 'steps' }, ph.steps.map((s) => h('li', {}, s)))))) : null,
    ex.sql ? h('details', { class: 'panel' }, h('summary', {}, 'SQL (teknik)'), ex.sql.map((s) => h('div', {}, h('h3', {}, s.title), code(s.statements.join(';\n') + ';')))) : null,
    section('Zaman çizelgesi', h('ul', { class: 'timeline' }, r.timeline.map((t) => h('li', {}, t.summary, h('div', { class: 'small muted' }, `${fmtDate(t.at)} · ${t.actor}`))))));
}

// ------------------------------------------------------------------------------------------------ denetim izi, yönetim

export async function auditView(main, route) {
  const type = route.query.get('tur') || '';
  const data = await api('GET', `/api/audit?limit=200${type ? `&object_type=${encodeURIComponent(type)}` : ''}`);
  const result = h('div');
  const types = [['', 'Tümü'], ['request', 'Talepler'], ['subscription', 'Bağlantılar'], ['agent', 'Ajanlar'], ['user', 'Kullanıcılar'], ['contract', 'Sözleşmeler'], ['suggestion', 'Öneriler']];
  mount(main, h('h1', {}, 'Denetim izi'), h('p', { class: 'lead' }, 'Her yazma işlemi zincirli bir kayda düşer; kayıtlar değiştirilemez ve silinemez. Zincirin bozulmadığını doğrulayabilirsiniz.'),
    h('div', { class: 'row' }, types.map(([k, l]) => h('a', { class: k === type ? 'btn primary' : 'btn', href: `#/denetim${k ? `?tur=${k}` : ''}` }, l)),
      h('button', { type: 'button', onclick: async () => {
        try { const v = await api('GET', '/api/audit/verify'); mount(result, h('div', { class: `notice ${v.ok ? 'ok' : 'bad'}`, role: 'status' }, v.ok ? `Zincir sağlam: ${v.count} kayıt doğrulandı.` : `Zincir ${v.broken_at} numaralı kayıtta bozulmuş! Güvenlik ekibine bildirin.`)); } catch (err) { toast(err.message, true); }
      } }, 'Zinciri doğrula')), result, exportSection(),
    table([{ label: 'Zaman', render: (e) => fmtDate(e.at) }, { label: 'Kim', key: 'actor' }, { label: 'İşlem', key: 'action_label' },
      { label: 'Açıklama', key: 'summary' }, { label: 'Nesne', render: (e) => (e.object_type === 'request' ? link(`#/talep/${e.object_id}`, `T-${e.object_id}`) : `${e.object_type} ${e.object_id || ''}`) }], data.items));
}

// Dışa aktarma (ADR-0017): üç düğme ve isteğe bağlı tarih aralığı. Her dışa aktarma denetim izine yazılır.
function exportSection() {
  const start = h('input', { type: 'date' });
  const end = h('input', { type: 'date' });
  const range = () => ({ start: start.value || null, end: end.value || null });
  const run = (report, body) => async (ev) => {
    const btn = ev.currentTarget;
    btn.disabled = true;
    try {
      const r = await download(`/api/export/${report}`, body());
      toast(`${r.name} indirildi (${r.rows} satır).${r.truncated ? ' İlk 50.000 satır alındı; tarih aralığını daraltın.' : ''}`);
    } catch (err) { toast(err.message, true); } finally { btn.disabled = false; }
  };
  return section('Dışa aktar (CSV)',
    h('p', { class: 'small muted' }, 'Kişisel veri envanteri bugün açık bağlantılarda kimin hangi kişisel sütunu, hangi amaçla ve kimin onayıyla okuduğunu gösterir (KVKK envanteri için). Tarih aralığı talep geçmişi ve denetim izi içindir; boş bırakılırsa hepsi alınır. Dosya Excel\'de doğrudan açılır; dışa aktarma denetim izine yazılır.'),
    h('div', { class: 'row' }, field('Başlangıç', start), field('Bitiş', end)),
    h('div', { class: 'row' },
      h('button', { type: 'button', class: 'primary', onclick: run('kisisel-veri', () => ({})) }, 'Kişisel veri envanteri'),
      h('button', { type: 'button', onclick: run('talepler', range) }, 'Talep ve onay geçmişi'),
      h('button', { type: 'button', onclick: run('denetim-izi', range) }, 'Denetim izi')));
}

export async function adminView(main) {
  const [users, apps] = await Promise.all([api('GET', '/api/users'), api('GET', '/api/apps')]);
  const out = h('div');
  const settingsBox = h('div', {}, loading());
  const keysBox = h('div', {}, loading());
  const notifyBox = h('div', {}, loading());
  const readyBox = h('div', {}, loading());
  const uname = h('input', { type: 'text', required: true, pattern: '[a-z0-9][a-z0-9._-]{2,63}', placeholder: 'ad.soyad' });
  const dname = h('input', { type: 'text', required: true, maxlength: 120 });
  const email = h('input', { type: 'email', maxlength: 200, autocomplete: 'off', placeholder: 'ad.soyad@kurum.example' });
  const roles = h('fieldset', {}, h('legend', {}, 'Roller'), Object.entries(users.roles).map(([k, l]) => h('label', { class: 'check' }, h('input', { type: 'checkbox', value: k }), l)));
  const ownsBox = h('fieldset', {}, h('legend', {}, 'Sahibi olduğu uygulamalar'), apps.items.map((a) => h('label', { class: 'check' }, h('input', { type: 'checkbox', value: a.key }), a.name)));
  mount(main, h('h1', {}, 'Yönetim'), readyBox,
    section('Kullanıcılar', table([{ label: 'Kullanıcı', render: (u) => h('span', {}, u.display_name, ' ', h('span', { class: 'small muted' }, u.username), u.is_demo ? ' ' : '', u.is_demo ? badge('warning', 'demo') : null) },
      { label: 'Roller', render: (u) => (u.roles || []).map((r) => users.roles[r] || r).join(', ') || '—' }, { label: 'Sahiplik', render: (u) => (u.owns || []).join(', ') || '—' },
      { label: 'Durum', render: (u) => (u.disabled ? badge('revoked', 'Kapalı') : u.must_change_password ? badge('pending', 'Parola değişecek') : badge('active')) },
      { label: 'E-posta', render: (u) => h('span', { class: 'small' }, u.email || '—') },
      { label: 'Son giriş', render: (u) => ago(u.last_login_at) },
      { label: '', render: (u) => h('div', { class: 'row' },
        h('button', { type: 'button', onclick: async () => {
          const v = await confirmDialog({ title: `${u.username}: bildirim e-postası`, body: `Şimdiki: ${u.email || 'yok'}.`, confirm: 'Kaydet', input: { label: 'E-posta adresi', help: 'Bildirimler bu adrese gider. Boş bırakırsanız adres silinir.' } });
          if (v === null) return;
          try { await api('PATCH', `/api/users/${u.username}`, { email: v }); toast('Kaydedildi.'); adminView(main); } catch (err) { toast(err.message, true); }
        } }, 'E-posta'),
        u.username === state.user.username ? null : [
        h('button', { type: 'button', onclick: async () => {
          if (!(await confirmDialog({ title: 'Parola sıfırla', body: `${u.username} için tek kullanımlık parola üretilecek; bütün oturumları kapanır.`, confirm: 'Sıfırla' }))) return;
          try { const r = await api('POST', `/api/users/${u.username}/reset-password`); mount(out, oneTime(u.username, r.one_time_password)); } catch (err) { toast(err.message, true); }
        } }, 'Parola sıfırla'),
        h('button', { type: 'button', onclick: async () => {
          try { await api('PATCH', `/api/users/${u.username}`, { disabled: !u.disabled }); toast('Kaydedildi.'); adminView(main); } catch (err) { toast(err.message, true); }
        } }, u.disabled ? 'Aç' : 'Kapat')]) }], users.items), out),
    section('Kullanıcı ekle', h('form', { onsubmit: async (e) => {
      e.preventDefault();
      try {
        const r = await api('POST', '/api/users', { username: uname.value.trim(), display_name: dname.value.trim(), email: email.value.trim() || null,
          roles: [...roles.querySelectorAll('input:checked')].map((i) => i.value), owns: [...ownsBox.querySelectorAll('input:checked')].map((i) => i.value) });
        await adminView(main);
        main.querySelector('h1').after(oneTime(r.username, r.one_time_password));
      } catch (err) { toast(err.message, true); }
    } }, field('Kullanıcı adı', uname), field('Görünen ad', dname), field('E-posta (bildirimler için, isteğe bağlı)', email), roles, ownsBox, h('button', { class: 'primary', type: 'submit' }, 'Ekle'))),
    settingsBox, keysBox, notifyBox);
  settingsSection(settingsBox).catch((err) => mount(settingsBox, errorBox(err)));
  keysSection(keysBox).catch((err) => mount(keysBox, errorBox(err)));
  notifySection(notifyBox).catch((err) => mount(notifyBox, errorBox(err)));
  readinessSection(readyBox).catch((err) => mount(readyBox, errorBox(err)));
}

// Canlıya hazırlık: dört gözün bugünkü kişilerle işleyip işlemediği ve hesap uyarıları. Demo hesaplar sayılmaz.
async function readinessSection(box) {
  const r = await api('GET', '/api/readiness');
  const item = (kind, label, x) => h('li', {}, badge(kind, label), ' ', x.text,
    x.demo_note ? h('div', { class: 'small muted' }, x.demo_note) : null,
    h('div', { class: 'small' }, h('strong', {}, 'Ne yapmalı: '), rich(x.fix)));
  mount(box, section('Canlıya hazırlık',
    h('p', { class: 'small muted' }, 'Bugünkü kişiler ve onay politikasıyla her talebin onaylanabildiği denetlenir. Demo hesaplar sayılmaz; canlıda kapalıdır.'),
    r.ok ? h('p', { class: 'notice ok', role: 'status' }, 'Dört göz bütün uygulamalarda işliyor; hesap uyarısı yok.')
      : h('ul', { class: 'plain' }, r.four_eyes.map((x) => item('down', 'Dört göz tıkalı', x)), r.accounts.map((x) => item('warning', 'Uyarı', x))),
    r.checklist ? checklistTable(r.checklist) : null));
}

// Üretim kontrol listesi (YOL_HARITASI §2): durum orkestratörün kendi verisinden; "Elle" orkestratörün göremedikleri.
const CHECK_STATUS = { ok: ['ok', 'Tamam'], missing: ['down', 'Eksik'], manual: ['pending', 'Elle'] };
function checklistTable(items) {
  const counted = items.filter((x) => x.key !== 'manual');
  const done = counted.filter((x) => x.status === 'ok').length;
  return [h('h3', {}, `Üretim kontrol listesi: ${done}/${counted.length} tamam`),
    table([{ label: 'Madde', key: 'label' }, { label: 'Durum', render: (x) => badge(...CHECK_STATUS[x.status]) },
      { label: 'Açıklama', render: (x) => h('div', {}, rich(x.detail), x.fix ? h('div', { class: 'small muted' }, rich(x.fix)) : null) }], items)];
}

// İmza anahtarı yenileme (ADR-0013): panel yalnız gösterir; anahtar sunucu ayarından değişir (KURULUM.md).
const KEY_STAGE = {
  steady: ['Yenileme yok', 'Anahtarı yenilemek için sıradaki anahtarı üretip ORC_SIGNING_KEY_NEXT_FILE ile verin; ajanlar onu kendiliğinden alır.'],
  announcing: ['Sıradaki anahtar duyuruluyor', 'Bağlı bütün ajanlar sıradaki anahtarı alınca anahtar değiştirilir: ORC_SIGNING_KEY_FILE yeni anahtar olur, eskisinin parmak izi ORC_SIGNING_KEYS_RETIRED\'e yazılır.'],
  retiring: ['Eski anahtar emekliye ayrılıyor', 'Ajanlar eski anahtarı bir sonraki bağlantıda bırakır. Hepsi bıraktığında eski anahtar dosyası güvenle silinebilir.'],
};

async function keysSection(box) {
  const k = await api('GET', '/api/signing-keys');
  if (!k.configured) { mount(box, section('İmza anahtarı', h('p', { class: 'notice warn' }, 'İmza anahtarı tanımlı değil (ORC_SIGNING_KEY_FILE): planlar imzalanmaz, ajanlar uygulamaz.'))); return; }
  const [title, help] = KEY_STAGE[k.stage];
  const mark = (ok) => (ok ? badge('ok', 'Evet') : badge('warning', 'Hayır'));
  const columns = [{ label: 'Ajan', render: (a) => `${a.app} · ${a.env}` }, { label: 'Son görülme', render: (a) => ago(a.last_seen_at) }];
  if (k.stage === 'announcing') columns.push({ label: 'Sıradaki anahtarı aldı', render: (a) => (a.status === 'active' ? mark(a.trusts_next) : h('span', { class: 'small muted' }, 'bağlanınca alır')) });
  if (k.stage === 'retiring') columns.push({ label: 'Eski anahtarı bıraktı', render: (a) => (a.status === 'active' ? mark(a.reports && !a.still_trusts_retired.length) : h('span', { class: 'small muted' }, '—')) });
  mount(box, section('İmza anahtarı',
    kv([['Kullanılan anahtar', k.current], k.next ? ['Sıradaki anahtar', k.next] : null, k.retired.length ? ['Emekli', k.retired.join(', ')] : null,
      ['Durum', h('span', {}, title, ' ', k.stage === 'steady' ? null : badge(k.ready ? 'ok' : 'pending', k.ready ? 'Hazır' : `${k.waiting} ajan bekleniyor`))]]),
    h('p', { class: 'small muted' }, help),
    k.stage === 'steady' ? null : table(columns, k.agents)));
}

function oneTime(user, pw) {
  return h('div', { class: 'notice warn', role: 'status' }, h('p', {}, `${user} için tek kullanımlık parola (yalnız şimdi görünür; ilk girişte değiştirilecek):`), h('div', { class: 'secret' }, pw));
}
