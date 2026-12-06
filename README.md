# ESM Orkestratör

ESM platformundaki uygulamalar (Evren CMDB, GRC Platformu, ITSM ve sonrakiler) arasındaki **PostgreSQL FDW veri paylaşım
bağlantılarını** kuran, onaylatan ve izleyen platform bileşeni. DBA olmayan ama işin mantığını bilen biri, bir uygulamanın
başka bir uygulamanın verisini salt okunur okumasını birkaç adımda tanımlar; orkestratör planı iki taraf için üretir,
onaylatır, uygulama tarafındaki ajanlar uygular ve bağlantı sürekli izlenir.

- **Güvenli tasarım:** orkestratör hiçbir uygulama veritabanına bağlanmaz ve sır taşımaz; planı imzalar, ajan yerel
  kurallarla denetleyip uygular ([ADR-0002](docs/adr/0002-yetki-modeli-ve-ajan.md), [ADR-0003](docs/adr/0003-fdw-kimlik-dogrulama.md)).
- **Sütun düzeyinde abonelik:** tüketici yalnız seçtiği sütunları görür; etki analizi sütun düzeyinde
  ([ADR-0004](docs/adr/0004-sozlesme-ve-abonelik-modeli.md)).
- **Öneriler:** üreticiye yeni görünüm ya da sütun eklenince, sözleşme kırılınca, sapma olunca ya da süre dolmak üzereyken.
- **Katılım analizi:** ekosisteme yeni uygulama katılırken gereksinim analizi, eksikler ve tek seferlik kurulum betiği.

Durum ve sıradaki adımlar: [DURUM.md](DURUM.md) · Mimari: [docs/01-mimari.md](docs/01-mimari.md) ·
Kararlar: [docs/adr](docs/adr/README.md)

## Yerel geliştirme

```bash
python3.12 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements/dev.txt
.venv/bin/pip install --no-deps -e .
.venv/bin/python -m pytest
```

PostgreSQL ve gerçek `postgres_fdw` testleri için: `ORC_TEST_PG=postgresql://<kullanıcı>@127.0.0.1:5432/postgres`.

Kurulum (şirket sunucuları): `docs/KURULUM.md` (son aşamada hazırlanır).
