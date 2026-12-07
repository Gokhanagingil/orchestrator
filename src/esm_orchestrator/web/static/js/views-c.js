// Bildirimler (ADR-0014): kişinin panel kutusu ve e-posta tercihi; yöneticinin kanal durumu ve deneme bildirimi.
import { api, h, mount, state, toast, badge, table, section, kv, ago, loading, errorBox } from './lib.js';

const STATE = { unread: ['Yeni', 'warn'], read: ['Okundu', 'mute'], resolved: ['Kapandı', 'ok'] };
const SEVERITY = { critical: ['Kritik', 'bad'], warning: ['Uyarı', 'warn'], info: ['Bilgi', 'info'] };
const pill = (map, key) => { const [t, c] = map[key] || [key, 'mute']; return h('span', { class: `badge ${c}` }, t); };

export async function notificationsView(main) {
  const [list, prefs] = await Promise.all([api('GET', '/api/notifications'), api('GET', '/api/me/notifications')]);
  const read = async (ids) => {
    try {
      const r = await api('POST', '/api/notifications/read', ids ? { ids } : {});
      state.counts = { ...state.counts, notifications: r.unread };
      await notificationsView(main);
    } catch (err) { toast(err.message, true); }
  };
  const open = async (n) => {
    if (n.state === 'unread') {
      try { await api('POST', '/api/notifications/read', { ids: [n.id] }); } catch { /* bağlantı yine açılır */ }
    }
    location.hash = n.link;
  };
  mount(main, h('h1', {}, 'Bildirimler'),
    h('p', { class: 'lead' }, 'Kararınızı bekleyen talepler ve ayar değişiklikleri, kritik öneriler, başarısız talepler ve ajan belirteci uyarıları. Konu kapanınca (karar verildi, sorun giderildi) bildirim kendiliğinden kapanır.'),
    section(null,
      list.unread ? h('div', { class: 'row end' }, h('button', { type: 'button', onclick: () => read(null) }, 'Tümünü okundu say')) : null,
      table([
        { label: 'Bildirim', render: (n) => h('a', { href: n.link, onclick: (e) => { e.preventDefault(); open(n); } }, n.title) },
        { label: 'Önem', render: (n) => pill(SEVERITY, n.severity) },
        { label: 'Durum', render: (n) => pill(STATE, n.state) },
        { label: 'Zaman', render: (n) => ago(n.created_at) },
      ], list.items)),
    prefsSection(prefs, main));
}

function prefsSection(p, main) {
  const box = h('input', { type: 'checkbox', checked: p.email_enabled, disabled: !p.email });
  box.addEventListener('change', async () => {
    try { await api('PUT', '/api/me/notifications', { email_enabled: box.checked }); toast(box.checked ? 'E-posta bildirimi açıldı.' : 'E-posta bildirimi kapatıldı.'); } catch (err) { toast(err.message, true); box.checked = !box.checked; }
  });
  let help;
  if (!p.email_channel) help = 'Bu kurulumda e-posta kanalı ayarlı değil; bildirimler yalnız panelde görünür.';
  else if (!p.email) help = 'E-posta adresiniz kayıtlı değil; platform yöneticisi Yönetim ekranından ekler.';
  else help = `E-postalar ${p.email} adresine gider; iletide yalnız başlık ve panel bağlantısı vardır.`;
  return section('Tercihim', h('label', { class: 'check' }, box, 'Bildirimleri e-postayla da al'), h('p', { class: 'small muted' }, help),
    h('p', { class: 'small muted' }, 'Panel bildirimleri kapatılamaz; onay kutusu ve öneriler zaten bunları gösterir.'));
}

const OUTBOX = { pending: 'Sırada', sent: 'Gönderildi', dead: 'Gönderilemedi', skipped: 'Atlandı' };

export async function notifySection(box) {
  const s = await api('GET', '/api/notify/status');
  const channel = (c, what) => (c.configured ? badge('ok', 'Ayarlı') : h('span', { class: 'small muted' }, `${what} ayarlı değil`));
  const result = h('div');
  mount(box, section('Bildirim kanalları',
    kv([
      ['E-posta', h('span', {}, channel(s.email, 'SMTP'), s.email.configured ? ` ${s.email.host}:${s.email.port} · ${s.email.tls} · gönderen ${s.email.sender}` : '')],
      ['Webhook', h('span', {}, channel(s.webhook, 'Teams/webhook'), s.webhook.configured ? ` ${s.webhook.format === 'teams' ? 'Teams' : 'genel JSON'} · ${s.webhook.host}${s.webhook.signed ? ' · imzalı' : ''}` : '')],
      ['İşçi', h('span', {}, s.interval_seconds ? `${s.interval_seconds} sn'de bir` : 'kapalı (esm-orchestrator notify run zamanlayıcıyla çalışmalı)',
        s.worker.ago ? ` · son başarılı tur ${s.worker.ago} önce` : '')],
    ]),
    s.worker.problem ? h('p', { class: s.worker.state === 'never' ? 'notice' : 'notice bad' }, s.worker.problem) : null,
    h('p', { class: 'small muted' }, 'Kanal adresleri ve parolaları sunucu ayarıdır (KURULUM.md §10); panelde gösterilmez ve buradan değişmez.'),
    s.counts.length ? table([{ label: 'Kanal', render: (r) => (r.channel === 'email' ? 'E-posta' : 'Webhook') }, { label: 'Durum', render: (r) => OUTBOX[r.status] || r.status }, { label: 'Adet', key: 'n' }], s.counts) : null,
    s.problems.length ? h('div', { class: 'notice warn' }, h('strong', {}, 'Son gönderim sorunları'), s.problems.map((p) => h('div', { class: 'small' }, `${p.channel === 'email' ? 'E-posta' : 'Webhook'}: ${p.last_error} (${p.attempts} deneme, ${OUTBOX[p.status]})`))) : null,
    (s.email.configured || s.webhook.configured) ? h('div', { class: 'row' }, h('button', { type: 'button', onclick: async (e) => {
      e.target.disabled = true;
      mount(result, loading());
      try {
        const r = (await api('POST', '/api/notify/test')).result;
        mount(result, kv([['E-posta', r.email], ['Webhook', r.webhook]]));
        notifySection(box).then(() => box.querySelector('section').append(result));
      } catch (err) { mount(result, errorBox(err)); } finally { e.target.disabled = false; }
    } }, 'Deneme bildirimi gönder')) : null,
    result));
}
