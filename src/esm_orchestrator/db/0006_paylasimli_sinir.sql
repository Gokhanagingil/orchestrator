-- Adım 12: paylaşımlı deneme sınırı (ADR-0016).
--
-- Giriş denemesi sınırı eskiden süreç belleğindeydi; birden çok orkestratör örneğinde her örnek ayrı sayıyordu. Sayaç
-- artık burada: anahtar başına tek satır, tek zaman damgası (GCRA). Hakkı dolmuş satır silinir; tablo yalnız son
-- dakikalarda deneme yapan istemcileri tutar.

CREATE TABLE orc.rate_limit (
  scope  text NOT NULL CHECK (scope IN ('login', 'password_change')),
  key    text NOT NULL CHECK (length(key) BETWEEN 1 AND 100),
  tat    timestamptz NOT NULL,           -- bir sonraki hakkın kuramsal zamanı; geçmişteyse kova dolu
  PRIMARY KEY (scope, key)
);
CREATE INDEX rate_limit_tat ON orc.rate_limit (tat);
COMMENT ON TABLE orc.rate_limit IS 'Paylaşımlı deneme sınırı (giriş: istemci ağı; parola değiştirme: kullanıcı). '
  'Satır, hakkı dolunca arka plan işçisince silinir. İstemci adresi burada en çok sınır penceresi kadar kalır.';
