# ADR-0005: Uygulama yığını — Python 3.12, FastAPI, psycopg 3, derlemesiz arayüz

- Durum: Kabul edildi
- Tarih: 06.12.2026

## Bağlam

Evren (ADR-0005) Python 3.12, FastAPI, psycopg 3 ve derlemesiz ES modülü arayüzle; GRC Python 3.12, standart kütüphane HTTP
ve derlemesiz arayüzle yazıldı. Orkestratör ekosistemin merkezinde duracak; ekip ve platform tutarlılığı önemli.

## Karar

- Python 3.12. Alan mantığı G/Ç içermeyen saf modüllerde (`esm_orchestrator.core`), testli.
- Sunucu: FastAPI (ASGI) + uvicorn, psycopg 3 + psycopg-pool, Pydantic v2. Orkestratörün kendi veritabanı PostgreSQL 16+.
- Ajan: aynı depoda ayrı paket (`esm_agent`), yalnız standart kütüphane + psycopg + cryptography; sunucu bağımlılıklarını
  (FastAPI) içermez. Tek imajdan iki giriş noktası.
- İmza: `cryptography` (Ed25519). Parola özeti: standart kütüphane `hashlib.scrypt`.
- Arayüz: derlemesiz ES modülleri; dış kaynak yok (CDN, yazı tipi); CSP `script-src 'self'`; `innerHTML` ve benzerleri
  kullanılmaz (DOM yalnız `createElement`/`textContent` ile). Görsel dil GRC ve Evren ile aynı (beyaz yüzey, kırmızı vurgu,
  Ctrl+K, sağdan açılan ayrıntı paneli).
- Bağımlılıklar `uv pip compile --generate-hashes` ile CPython 3.12 / Linux için kilitlenir, `--require-hashes` ile kurulur.
  En az 14 gün önce yayımlanmış sürümler kilitlenir (`--exclude-newer`), Evren ile aynı.

## Bağımlılıklar ve gerekçeleri

| Paket | Nerede | Gerekçe |
| --- | --- | --- |
| fastapi, starlette, uvicorn | sunucu | ASGI servis, OpenAPI; uvicorn `[standard]` ekleri alınmaz |
| pydantic | sunucu | İstek doğrulama |
| psycopg, psycopg-binary, psycopg-pool | sunucu, ajan | PostgreSQL sürücüsü; Evren ve GRC ile aynı |
| cryptography | sunucu, ajan | Ed25519 plan imzası |
| PyYAML | sunucu, ajan | Ajan ayarı ve istenen durumun YAML dışa/içe aktarımı (yalnız `safe_load`) |
| httpx | yalnız test | FastAPI `TestClient` |
| pytest, ruff | yalnız geliştirme | Test, lint |

## Sonuçlar

- Evren ekibiyle aynı araçlar; ileride ortak kabuğa ekran vermek kolay.
- Ajanın bağımlılığı az: uygulama sunucularına kurulumu hafif.
