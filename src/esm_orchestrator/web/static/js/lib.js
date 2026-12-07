// Ortak yardımcılar. Güvenlik: DOM yalnız createElement/textContent ile kurulur (innerHTML yok), sunucu verisi
// asla HTML olarak yorumlanmaz; her yazan istekte CSRF başlığı gider.

export const state = { user: null, csrf: null, session: null, counts: {} };

export class ApiError extends Error {
  constructor(status, code, message, details) {
    super(message);
    this.status = status; this.code = code; this.details = details;
  }
}

export async function api(method, path, body) {
  const headers = { Accept: 'application/json' };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (method !== 'GET' && state.csrf) headers['X-CSRF-Token'] = state.csrf;
  let res;
  try {
    res = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body),
      credentials: 'same-origin', cache: 'no-store' });
  } catch {
    throw new ApiError(0, 'network', 'Sunucuya ulaşılamadı. Bağlantınızı denetleyip yeniden deneyin.');
  }
  let data = {};
  try { data = await res.json(); } catch { data = {}; }
  if (!res.ok) throw failure(res, data);
  return data;
}

function failure(res, data) {
  const err = data.error || {};
  if (res.status === 401 && err.code === 'unauthenticated' && state.user) {
    // Yalnız açık bir oturum düştüyse haber ver; ilk açılışta oturum yokluğu olağandır.
    state.user = null;
    window.dispatchEvent(new CustomEvent('orc:logout'));
  }
  if (res.status === 403 && err.code === 'password_change_required') {
    window.dispatchEvent(new CustomEvent('orc:password'));
  }
  return new ApiError(res.status, err.code || 'error', err.message || 'İstek başarısız.', err.details);
}

// Dosya indirme (CSV dışa aktarımı): POST + CSRF; yanıt bu sayfada oluşturulan blob bağlantısıyla kaydedilir.
export async function download(path, body) {
  const headers = { Accept: 'text/csv', 'Content-Type': 'application/json' };
  if (state.csrf) headers['X-CSRF-Token'] = state.csrf;
  let res;
  try {
    res = await fetch(path, { method: 'POST', headers, body: JSON.stringify(body || {}), credentials: 'same-origin', cache: 'no-store' });
  } catch {
    throw new ApiError(0, 'network', 'Sunucuya ulaşılamadı. Bağlantınızı denetleyip yeniden deneyin.');
  }
  if (!res.ok) {
    let data = {};
    try { data = await res.json(); } catch { data = {}; }
    throw failure(res, data);
  }
  const match = /filename="([A-Za-z0-9._-]{1,100})"/.exec(res.headers.get('content-disposition') || '');
  const name = match ? match[1] : 'disa-aktarim.csv';
  const url = URL.createObjectURL(await res.blob());
  const a = h('a', { href: url, download: name, hidden: true });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
  return { name, rows: Number(res.headers.get('x-esm-rows') || 0), truncated: res.headers.get('x-esm-truncated') === '1' };
}

// h('div', {class: 'x', onclick: fn}, 'metin', child) — metinler textContent olarak eklenir.
export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
    else if (k === 'value') el.value = v;
    else if (k === 'checked') el.checked = !!v;
    else if (v === true) el.setAttribute(k, '');
    else el.setAttribute(k, String(v));
  }
  add(el, children);
  return el;
}

function add(el, children) {
  for (const c of children.flat(Infinity)) {
    if (c === undefined || c === null || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
}

export function mount(el, ...children) {
  el.replaceChildren();
  add(el, children);
  return el;
}

export function fmtDate(v) {
  if (!v) return '—';
  const d = new Date(v);
  if (Number.isNaN(d.getTime())) return String(v);
  return d.toLocaleString('tr-TR', { dateStyle: 'short', timeStyle: 'short' });
}

export function ago(v) {
  if (!v) return 'hiç';
  const s = Math.round((Date.now() - new Date(v).getTime()) / 1000);
  if (s < 60) return 'az önce';
  if (s < 3600) return `${Math.round(s / 60)} dk önce`;
  if (s < 86400) return `${Math.round(s / 3600)} sa önce`;
  return `${Math.round(s / 86400)} gün önce`;
}

const BADGES = {
  active: ['Aktif', 'ok'], pending: ['Onay bekliyor', 'warn'], applying: ['Uygulanıyor', 'info'],
  approved: ['Onaylandı', 'info'], done: ['Tamamlandı', 'ok'], failed: ['Başarısız', 'bad'], broken: ['Kırık', 'bad'],
  revoked: ['Kesildi', 'mute'], draft: ['Taslak', 'mute'], rejected: ['Reddedildi', 'bad'], cancelled: ['Geri çekildi', 'mute'],
  ok: ['Sağlıklı', 'ok'], down: ['Çalışmıyor', 'bad'], degraded: ['Sorunlu', 'warn'], unknown: ['Bilinmiyor', 'mute'],
  published: ['Yayında', 'ok'], retired: ['Kaldırıldı', 'mute'], deprecated: ['Eskiyor', 'warn'],
  critical: ['Kritik', 'bad'], warning: ['Uyarı', 'warn'], info: ['Bilgi', 'info'],
  applied: ['Uygulandı', 'ok'], withdrawn: ['Geri çekildi', 'mute'], stale: ['Eskidi', 'mute'],
  public: ['Genel', 'mute'], internal: ['İç', 'info'], personal: ['Kişisel veri', 'warn'], restricted: ['Kısıtlı', 'bad'],
  succeeded: ['Başarılı', 'ok'], waiting: ['Sırada', 'mute'], ready: ['Hazır', 'info'], claimed: ['Ajanda', 'info'],
  blocker: ['Engel', 'bad'], todo: ['Yapılacak', 'warn'],
};

export function badge(value, label) {
  const [text, cls] = BADGES[value] || [value, 'mute'];
  return h('span', { class: `badge ${cls}` }, label || text);
}

export function toast(message, bad = false) {
  const box = document.getElementById('toasts');
  const t = h('div', { class: bad ? 'toast bad' : 'toast', role: bad ? 'alert' : 'status' }, message);
  while (box.children.length >= 3) box.firstChild.remove();
  box.append(t);
  setTimeout(() => t.remove(), bad ? 8000 : 4000);
}

export function errorBox(err) {
  const lines = [err.message || String(err)];
  if (Array.isArray(err.details)) {
    for (const d of err.details) lines.push(d.message || `${d.field}: ${d.problem}`);
  }
  return h('div', { class: 'notice bad', role: 'alert' }, lines.map((l, i) => (i ? h('div', { class: 'small' }, l) : h('strong', {}, l))));
}

export function field(label, input, help) {
  const id = input.id || `f${Math.random().toString(36).slice(2, 9)}`;
  input.id = id;
  return h('div', { class: 'field' }, h('label', { for: id }, label), input, help ? h('div', { class: 'help' }, help) : null);
}

export function table(columns, rows, onRow) {
  const head = h('tr', {}, columns.map((c) => h('th', { scope: 'col' }, c.label)));
  const body = rows.map((r) => {
    const tr = h('tr', onRow ? { class: 'clickable', tabindex: 0 } : {}, columns.map((c) => h('td', {}, c.render ? c.render(r) : (r[c.key] ?? '—'))));
    if (onRow) {
      tr.addEventListener('click', () => onRow(r));
      tr.addEventListener('keydown', (e) => { if (e.key === 'Enter') onRow(r); });
    }
    return tr;
  });
  if (!rows.length) body.push(h('tr', {}, h('td', { colspan: columns.length, class: 'muted' }, 'Kayıt yok.')));
  return h('div', { class: 'table-wrap' }, h('table', {}, h('thead', {}, head), h('tbody', {}, body)));
}

export function code(text) {
  return h('pre', { class: 'code' }, text);
}

// Sunucu metnindeki `komut` parçaları satır içi kod olarak gösterilir. Metin HTML olarak yorumlanmaz: parçalar
// textContent ile eklenir. Ters tırnaklar eşleşmiyorsa metin olduğu gibi kalır.
export function rich(text) {
  const parts = String(text ?? '').split('`');
  if (parts.length < 3 || parts.length % 2 === 0) return text;
  return parts.map((p, i) => (i % 2 ? h('code', {}, p) : p)).filter((p) => p !== '');
}

export function copyButton(text, label = 'Kopyala') {
  return h('button', { type: 'button', onclick: async (e) => {
    try { await navigator.clipboard.writeText(text); toast('Panoya kopyalandı.'); } catch { toast('Kopyalanamadı; metni seçip kopyalayın.', true); }
    e.target.focus();
  } }, label);
}

export function confirmDialog({ title, body, confirm = 'Onayla', danger = false, input = null }) {
  return new Promise((resolve) => {
    const area = input ? h('textarea', { required: input.required, 'aria-label': input.label, maxlength: 1000 }) : null;
    const err = h('div', { class: 'small', role: 'alert' });
    const dlg = h('dialog', { 'aria-labelledby': 'dlg-title' },
      h('h2', { id: 'dlg-title' }, title), body ? h('p', {}, body) : null,
      area ? field(input.label, area, input.help) : null, err,
      h('div', { class: 'row end' },
        h('button', { type: 'button', onclick: () => { dlg.close(); resolve(null); } }, 'Vazgeç'),
        h('button', { type: 'button', class: danger ? 'danger' : 'primary', onclick: () => {
          if (area && input.required && area.value.trim().length < (input.min || 1)) {
            err.textContent = input.minMessage || 'Bu alan gerekli.';
            area.focus();
            return;
          }
          dlg.close(); resolve(area ? area.value.trim() : true);
        } }, confirm)));
    dlg.addEventListener('cancel', () => resolve(null));
    dlg.addEventListener('close', () => dlg.remove());
    document.body.append(dlg);
    dlg.showModal();
    (area || dlg.querySelector('button.primary, button.danger')).focus();
  });
}

export function hasRole(...roles) {
  return !!state.user && state.user.roles.some((r) => roles.includes(r));
}

export function owns(app) {
  return !!state.user && (state.user.roles.includes('admin') || state.user.owns.includes(app));
}

export function lower(s) { return String(s || '').toLocaleLowerCase('tr'); }

export function link(href, text, props = {}) { return h('a', { href, ...props }, text); }

export function section(title, ...children) {
  return h('section', { class: 'panel' }, title ? h('h2', {}, title) : null, ...children);
}

export function kv(pairs) {
  return h('dl', { class: 'kv' }, pairs.filter(Boolean).flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, v ?? '—')]));
}

export function loading() { return h('p', { class: 'muted' }, 'Yükleniyor…'); }
