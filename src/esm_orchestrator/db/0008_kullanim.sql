-- Adım 14: kullanım ölçümü (ADR-0020).
--
-- Üretici ajanı giriş rollerinin FDW oturumlarından rol başına son okuma zamanını ve kesintisiz gözlemin başlangıcını
-- gönderir; orkestratör bunu bağlantıya bağlar. İş verisi ve sorgu metni yoktur. Son okuma yalnız ileri gider.

CREATE TABLE orc.subscription_usage (
  subscription_id  bigint PRIMARY KEY REFERENCES orc.subscription (id),
  visible          boolean NOT NULL,
  sessions         integer NOT NULL DEFAULT 0 CHECK (sessions >= 0),
  last_read_at     timestamptz,
  observed_since   timestamptz,
  reported_at      timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE orc.subscription_usage IS 'Bağlantının kullanımı: üretici ajanının gördüğü son okuma (en az bilgisi: '
  'örnekleme aralığından kısa süren oturumlar görülmeyebilir). visible=false: ajan oturum zamanlarını göremiyor.';
