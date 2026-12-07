// Tanıtım katmanı: orkestratörün gerçek arayüzü, gerçek sunucudan kaydedilmiş yanıtlarla (sentetik veri).
// /api/ isteklerini kayıttan yanıtlar; okuma dışındaki her istek "tanıtımda kaydedilmez" iletisiyle reddedilir.
(() => {
  const realFetch = window.fetch.bind(window);
  const data = realFetch('data.json').then((r) => r.json()).then((rows) => {
    const m = {};
    for (const r of rows) (m[r.u] ||= {})[r.k] = r;
    return m;
  });
  // Sayfa yönetici oturumuyla açılır; onaycı ekranı için Çıkış yapıp demo.onayci ile girilir.
  let user = 'yonetici';
  const reply = (status, body) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
  const NOTE = 'Tanıtım sürümünde değişiklik kaydedilmez. Gerçek kurulumda bu işlem yetki, dört göz ve denetim iziyle yapılır.';
  const deny = (status, code, message) => reply(status, { error: { code, message } });
  window.fetch = async (input, init = {}) => {
    const url = typeof input === 'string' ? input : input.url;
    if (!url.startsWith('/api/')) return realFetch(input, init);
    const method = (init.method || 'GET').toUpperCase();
    const all = await data;
    if (url === '/api/session') {
      if (method === 'POST') {
        let name = '';
        try { name = String(JSON.parse(init.body || '{}').username || ''); } catch { /* boş */ }
        name = name.trim().toLocaleLowerCase('tr').replace(/ö/g, 'o');
        if (!all[name]) return deny(401, 'invalid_credentials', 'Tanıtımda iki hesap var: yonetici ve demo.onayci. Parola denetlenmez.');
        user = name;
      } else if (method === 'DELETE') {
        user = null;
        return reply(200, { ok: true });
      }
      return user ? reply(200, all[user]['POST /api/session'].b) : deny(401, 'unauthenticated', 'Giriş yapın.');
    }
    if (!user) return deny(401, 'unauthenticated', 'Giriş yapın.');
    if (method === 'GET') {
      const hit = all[user][`GET ${url}`];
      return hit ? reply(hit.s, hit.b) : deny(404, 'demo', 'Tanıtım sürümünde bu görünüm kaydedilmedi.');
    }
    if (url === '/api/notifications/read') return reply(200, { unread: 0 });
    return deny(409, 'demo', NOTE);
  };
})();
