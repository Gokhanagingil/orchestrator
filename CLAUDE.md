# CLAUDE.md — ESM Orkestratör

Bu dosya bu depoda çalışan yapay zekâ yardımcıları için proje yönergesidir. Her oturumun başında bunu ve `DURUM.md`'yi oku.

## Proje

ESM platformu, sahipleri ayrı uygulamaların federasyonudur: Evren CMDB (`Gokhanagingil/evren`), GRC Platformu
(`Gokhanagingil/tedarik`), ITSM (yakında), ileride PPM ve CRM. Uygulamalar PostgreSQL Foreign Data Wrappers
(`postgres_fdw`) ile birbirinin verisini salt okunur okur. **Orkestratör bu bağlantıların denetim düzlemidir**: katalog,
sözleşme, abonelik, talep ve onay, plan, uygulama (ajanla), izleme, öneri, yeni uygulamanın katılım analizi.

Kapsam ve ilkeler: `docs/adr/` (önce 0001 ve 0002). Mimari: `docs/01-mimari.md`.

## Çalışma biçimi (proje sahibinin beklentisi)

- İstenen işi yürüt; yalnız plan sunma. Gerçek bir engelde neyin eksik olduğunu, etkisini ve alternatifleri yaz.
- Taleplere sorgusuz uyma: zayıf ya da çelişkili bulduğuna gerekçeyle itiraz et. Her öneride "bu hangi uygulamanın işi?"
  sorusunu sor (ADR-0001 kapsam süzgeci).
- Büyük adımlardan önce ne kadarının bittiğini ve sıradaki adımı söyle. Oturum sonunda `DURUM.md`'yi güncelle.
- Kalıcı kararlar `docs/adr/` altında ADR olarak yazılır.
- Ekranlar basit, sade ve yönlendirici; bir isteği karşılarken ekranı zorlaştırma.
- Evren ve GRC depolarını okuyabilirsin. **Proje sahibinin talimatı (06.12.2026): o depolarda değişiklik yapılmaz.**
  Gereken düzenlemeler `docs/DIS-DEGISIKLIKLER.md`'ye yazılır ve orkestratör bunlar yapılmış varsayılarak geliştirilir.

## Dil

- Arayüz metinleri, belgeler, hata iletileri ve commit açıklamaları **Türkçe**; kod tanımlayıcıları İngilizce.
- Türkçe büyük/küçük harf: JavaScript'te `toLocaleLowerCase('tr')`, Python'da `core.text.fold`.

## Değişmez kurallar

1. **Orkestratör hiçbir uygulama veritabanına bağlanmaz** (ADR-0002). Uygulama veritabanına yalnız o uygulamanın ajanı
   dokunur.
2. **Orkestratör SQL göndermez**, yapılandırılmış niyet gönderir; SQL'i ajan kendi şablonlarından üretir. Yeni işlem türü
   hem `core/plan.py`'ye hem ajanın `ops.py`'sine hem de ajanın değişmez denetimine eklenir.
3. **Plan imzalıdır** (Ed25519). İmzasız, süresi geçmiş, başka ajana ait ya da daha önce uygulanmış plan uygulanmaz.
4. **Sır orkestratörden geçmez.** FDW parolası tüketici ajanında üretilir; orkestratöre yalnız SCRAM doğrulayıcısı gider
   (ADR-0003). Repoya, günlüğe, test verisine ve hata iletisine sır yazılmaz; sırlar dosya yolundan okunur.
5. **Ortamlar karışmaz** (ADR-0006): test tüketicisi üretim üreticisine bağlanamaz. Bu kural panelden kapatılamaz.
6. **Dört göz**: talep eden onaylayamaz; onay politikası panelden değişir ama gevşetilmesi de dört gözlüdür.
7. **Kısıtlı veri sınıfındaki sütun aboneliğe giremez**; kişisel veri güvenlik onayı ve amaç ister (ADR-0004).
8. **Orkestratör iş verisi görmez**: ajan yalnız katalog (şema meta verisi) ve sağlık ölçümü gönderir.
9. **Denetim izi değiştirilemez**: her yazma işlemi zincirli kayda düşer (`audit.record`); tablo yalnız eklenir.

## Güvenlik kuralları (kurumsal standart)

- SQL her zaman parametrelidir; tanımlayıcılar yalnız `psycopg.sql.Identifier` ile ve önce `core.names` doğrulamasından geçer.
- Arayüzde `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `eval`, satır içi `<script>`/`style=` yok. CSP `script-src 'self'`;
  dış kaynak yüklenmez. Testler denetler.
- Her yazan uç nokta: oturum + CSRF + yetki denetimi + denetim izi. Okuyan uçlar da yetki denetler.
- Yeni bağımlılıktan önce gerekçe ve ADR; bağımlılıklar hash ile kilitli (`requirements/*.txt`). GitHub eylemleri SHA ile.
- Hedef OWASP ASVS Seviye 2; tehdit modeli `docs/02-guvenlik.md`. Yeni dış arayüzde güncelle.

## Komutlar

```bash
python3.12 -m venv .venv && .venv/bin/pip install --require-hashes -r requirements/dev.txt -r requirements/build.txt
.venv/bin/pip install --no-deps --no-build-isolation -e .
.venv/bin/python -m pytest                                    # birim testleri
ORC_TEST_PG=postgresql://postgres:...@127.0.0.1:5432/postgres .venv/bin/python -m pytest   # + PostgreSQL ve gerçek postgres_fdw
ORC_DEV_PG=postgresql://postgres:...@127.0.0.1:5432/postgres .venv/bin/python -m esm_orchestrator.tools.dev   # geliştirme sunucusu (http://127.0.0.1:8095)
.venv/bin/esm-agent --help                                    # ajan
docker build -f deploy/Dockerfile -t esm-orchestrator:0.1.0 .    # imaj; kurulum: docs/KURULUM.md (deploy/)
```

## Tamamlanma tanımı

1. Birim, PostgreSQL (gerçek `postgres_fdw`) ve tarayıcı testleri yeşil (tarayıcı testi Node + Playwright ister;
   `tests/ui/smoke.mjs`); olumsuz senaryolar da test ediliyor.
2. Güvenlik iş akışı yeşil (bandit, pip-audit, gitleaks).
3. Arayüz Türkçe, klavyeyle kullanılabilir, mobilde yatay taşma yok.
4. Kalıcı karar ADR'de; `DURUM.md` ve `docs/YOL_HARITASI.md` güncel.
5. Bilinen sınırlar dürüstçe yazıldı; sentetik testler canlı kabul sayılmaz.
