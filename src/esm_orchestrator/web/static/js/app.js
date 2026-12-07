// Kabuk: oturum, gezinme, yönlendirme. Görünümler views*.js'de.
import { api, h, mount, state, field, errorBox, toast, hasRole, loading } from './lib.js';
import * as A from './views-a.js';
import * as B from './views-b.js';
import * as C from './views-c.js';

const root = document.getElementById('app');

const NAV = [
  ['genel', 'Genel bakış'], ['onay', 'Onay kutusu', 'inbox'], ['baglantilar', 'Bağlantılar'], ['yeni', 'Yeni bağlantı'],
  ['oneriler', 'Öneriler', 'critical'], ['katalog', 'Katalog'], ['uygulamalar', 'Uygulamalar'], ['talepler', 'Talepler'],
  ['ajanlar', 'Ajanlar'], ['katilim', 'Katılım'], ['denetim', 'Denetim izi', null, ['admin', 'auditor', 'security_approver']],
  ['yonetim', 'Yönetim', null, ['admin']],
];

const ROUTES = {
  genel: A.overview, oneriler: A.suggestions, uygulamalar: A.apps, uygulama: A.appDetail, ajanlar: A.agentsView,
  katilim: A.onboardingView, katalog: B.catalogView, sozlesme: B.contractDetail, baglantilar: B.subscriptions,
  baglanti: B.subscriptionDetail, yeni: B.wizard, talepler: B.requestsView, talep: B.requestDetail, onay: B.inboxView,
  denetim: B.auditView, yonetim: B.adminView, parola: passwordView, bildirimler: C.notificationsView,
};

function parse() {
  const raw = location.hash.replace(/^#\/?/, '');
  const [path, query] = raw.split('?');
  const [name, ...rest] = (path || 'genel').split('/');
  return { name: name || 'genel', args: rest.map(decodeURIComponent), query: new URLSearchParams(query || '') };
}

export function go(hash) {
  if (location.hash === hash) render(); else location.hash = hash;
}

function header(route) {
  const user = state.user;
  const nav = h('nav', { class: 'main', 'aria-label': 'Ana gezinme' }, NAV.filter((n) => !n[3] || hasRole(...n[3])).map(([key, label, count]) => {
    const n = count ? state.counts[count] : 0;
    const current = route === key || (route === 'talep' && key === 'talepler') || (route === 'baglanti' && key === 'baglantilar')
      || (route === 'sozlesme' && key === 'katalog') || (route === 'uygulama' && key === 'uygulamalar');
    return h('a', { href: `#/${key}`, 'aria-current': current ? 'page' : null }, label,
      n ? h('span', { class: 'count', 'aria-label': `${n} adet` }, String(n)) : null);
  }));
  return h('header', { class: 'top' },
    h('a', { class: 'brand', href: '#/genel' }, 'ESM Orkestratör'),
    state.session && state.session.mode === 'development' ? h('span', { class: 'env' }, 'geliştirme') : null,
    h('div', { class: 'user' },
      h('span', { class: 'small muted' }, user.display_name, user.is_demo ? ' (demo)' : ''),
      h('a', { href: '#/bildirimler', class: 'small', 'aria-current': route === 'bildirimler' ? 'page' : null }, 'Bildirimler',
        state.counts.notifications ? h('span', { class: 'count', 'aria-label': `${state.counts.notifications} okunmamış` }, String(state.counts.notifications)) : null),
      h('a', { href: '#/parola', class: 'small' }, 'Parola'),
      h('button', { type: 'button', onclick: logout }, 'Çıkış')),
    nav);
}

async function refreshCounts() {
  try {
    const o = await api('GET', '/api/overview');
    state.counts = { inbox: o.inbox, critical: o.suggestions.critical, notifications: o.notifications };
    state.overview = o;
  } catch { /* sayılar olmadan da çalışır */ }
}

let rendering = 0;
export async function render() {
  const ticket = ++rendering;
  if (!state.user) return loginView();
  if (state.user.must_change_password) return passwordView(null, null, true);
  const route = parse();
  const view = ROUTES[route.name] || A.overview;
  const main = h('main', { id: 'main', tabindex: -1 }, loading());
  mount(root, header(route.name), main);
  try {
    await view(main, route);
  } catch (err) {
    if (ticket === rendering) mount(main, errorBox(err));
  }
  if (ticket === rendering) {
    document.title = `${(main.querySelector('h1') || {}).textContent || 'Panel'} · ESM Orkestratör`;
    if (route.name !== 'genel') refreshCounts().then(() => { if (ticket === rendering) root.firstChild.replaceWith(header(route.name)); });
  }
}

export function setSession(data) {
  state.session = data; state.user = data.user; state.csrf = data.csrf;
}

function loginView() {
  const user = h('input', { type: 'text', autocomplete: 'username', required: true, maxlength: 64, autocapitalize: 'none' });
  const pass = h('input', { type: 'password', autocomplete: 'current-password', required: true, maxlength: 256 });
  const msg = h('div');
  const form = h('form', { class: 'panel login', onsubmit: async (e) => {
    e.preventDefault();
    mount(msg);
    try {
      setSession(await api('POST', '/api/session', { username: user.value.trim(), password: pass.value }));
      pass.value = '';
      for (const w of state.session.warnings || []) toast(w, true);
      await refreshCounts();
      render();
    } catch (err) { mount(msg, errorBox(err)); pass.select(); }
  } },
  h('h1', {}, 'ESM Orkestratör'), h('p', { class: 'lead' }, 'Uygulamalar arası veri bağlantılarının onay ve yönetim paneli.'),
  field('Kullanıcı adı', user), field('Parola', pass), msg, h('button', { class: 'primary', type: 'submit' }, 'Giriş'));
  mount(root, h('main', { id: 'main' }, form));
  user.focus();
}

async function passwordView(main, route, forced = false) {
  const cur = h('input', { type: 'password', autocomplete: 'current-password', required: true });
  const nw = h('input', { type: 'password', autocomplete: 'new-password', required: true, minlength: 12 });
  const again = h('input', { type: 'password', autocomplete: 'new-password', required: true });
  const msg = h('div');
  const form = h('form', { class: 'panel', onsubmit: async (e) => {
    e.preventDefault();
    if (nw.value !== again.value) { mount(msg, errorBox({ message: 'Yeni parolalar aynı değil.' })); return; }
    try {
      setSession(await api('POST', '/api/session/password', { current: cur.value, new: nw.value }));
      toast('Parolanız değişti; diğer oturumlarınız kapatıldı.');
      go('#/genel');
    } catch (err) { mount(msg, errorBox(err)); }
  } },
  h('h1', {}, forced ? 'Devam etmeden önce parolanızı değiştirin' : 'Parola değiştir'),
  forced && state.user.password_breached ? h('p', { class: 'notice warn', role: 'alert' }, 'Parolanız bilinen veri sızıntılarında yayımlanmış parolalar listesinde çıktı. Saldırganlar bu listeleri dener; yeni bir parola seçin. Aynı parolayı başka yerde kullanıyorsanız orada da değiştirin.') : null,
  h('p', { class: 'lead' }, 'En az 12 karakter; kullanıcı adınızı içermesin ve sızmış parola listelerinde olmasın. Uzun bir cümle iyi bir paroladır.'),
  field('Şimdiki parola', cur), field('Yeni parola', nw), field('Yeni parola (yeniden)', again), msg,
  h('div', { class: 'row' }, h('button', { class: 'primary', type: 'submit' }, 'Değiştir'),
    forced ? h('button', { type: 'button', onclick: logout }, 'Çıkış') : null));
  if (forced) mount(root, h('main', { id: 'main' }, form)); else mount(main, form);
  cur.focus();
}

async function logout() {
  try { await api('DELETE', '/api/session'); } catch { /* yine de çık */ }
  state.user = null; state.csrf = null;
  location.hash = '#/genel';
  render();
}

window.addEventListener('hashchange', render);
window.addEventListener('orc:logout', () => { toast('Oturumunuz sona erdi; yeniden giriş yapın.', true); render(); });
window.addEventListener('orc:password', () => { if (state.user) { state.user.must_change_password = true; render(); } });

(async () => {
  try {
    setSession(await api('GET', '/api/session'));
    await refreshCounts();
  } catch { state.user = null; }
  render();
})();
