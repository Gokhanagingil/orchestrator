-- Adım 11: bildirimler (ADR-0014) ve sızmış parola denetimi (ADR-0015).
--
-- Bildirim yalnız ne olduğunu ve panel bağlantısını taşır: sır, iş verisi, talep gerekçesi ya da sütun adı taşımaz.
-- Panel kutusu her zaman çalışır; e-posta ve webhook giden kutusundan, yeniden denemeyle gönderilir.

-- ---------------------------------------------------------------- kişi tercihi ve sızmış parola işareti
ALTER TABLE orc.user_account
  ADD COLUMN notify_email     boolean NOT NULL DEFAULT true,
  ADD COLUMN password_breached boolean NOT NULL DEFAULT false;
COMMENT ON COLUMN orc.user_account.notify_email IS 'Kişi e-posta bildirimini kapatabilir; panel kutusu kapanmaz.';
COMMENT ON COLUMN orc.user_account.password_breached IS 'Girişte parolanın sızmış parola listesinde olduğu görüldü; '
  'parola değişene kadar başka işlem yapılamaz (ADR-0015).';

-- ---------------------------------------------------------------- panel kutusu
CREATE TABLE orc.notification (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  username     text NOT NULL REFERENCES orc.user_account (username) ON DELETE CASCADE,
  kind         text NOT NULL CHECK (kind IN ('approval', 'setting', 'suggestion', 'key', 'test')),
  severity     text NOT NULL CHECK (severity IN ('info', 'warning', 'critical')),
  title        text NOT NULL CHECK (length(title) BETWEEN 1 AND 200 AND title !~ '[[:cntrl:]]'),
  link         text NOT NULL CHECK (link ~ '^#/[a-z0-9/_?=&-]{0,120}$'),
  dedupe_key   text NOT NULL CHECK (length(dedupe_key) <= 100),
  created_at   timestamptz NOT NULL DEFAULT now(),
  read_at      timestamptz,
  resolved_at  timestamptz,                         -- konu kapandı (karar verildi, öneri çözüldü)
  UNIQUE (username, dedupe_key)
);
CREATE INDEX notification_unread ON orc.notification (username) WHERE read_at IS NULL AND resolved_at IS NULL;
COMMENT ON TABLE orc.notification IS 'Kişinin panel bildirimleri. Konu kapanınca kendiliğinden kapanır; aynı konu için '
  'ikinci bildirim üretilmez.';

-- ---------------------------------------------------------------- giden kutusu (e-posta, webhook)
CREATE TABLE orc.notification_outbox (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  channel          text NOT NULL CHECK (channel IN ('email', 'webhook')),
  notification_id  bigint REFERENCES orc.notification (id) ON DELETE CASCADE,   -- e-posta: kişinin bildirimi
  kind             text NOT NULL,
  severity         text NOT NULL CHECK (severity IN ('info', 'warning', 'critical')),
  title            text NOT NULL CHECK (length(title) BETWEEN 1 AND 200 AND title !~ '[[:cntrl:]]'),
  link             text NOT NULL CHECK (link ~ '^#/[a-z0-9/_?=&-]{0,120}$'),
  dedupe_key       text NOT NULL CHECK (length(dedupe_key) <= 100),
  status           text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sent', 'dead', 'skipped')),
  attempts         integer NOT NULL DEFAULT 0,
  next_attempt_at  timestamptz NOT NULL DEFAULT now(),
  last_error       text CHECK (last_error IS NULL OR length(last_error) <= 300),
  created_at       timestamptz NOT NULL DEFAULT now(),
  sent_at          timestamptz,
  CONSTRAINT outbox_email_has_notification CHECK ((channel = 'email') = (notification_id IS NOT NULL))
);
-- Kişiye bir konu için bir e-posta; kanala bir konu için bir webhook iletisi.
CREATE UNIQUE INDEX outbox_email_once ON orc.notification_outbox (notification_id) WHERE channel = 'email';
CREATE UNIQUE INDEX outbox_webhook_once ON orc.notification_outbox (dedupe_key) WHERE channel = 'webhook';
CREATE INDEX outbox_due ON orc.notification_outbox (next_attempt_at) WHERE status = 'pending';
COMMENT ON TABLE orc.notification_outbox IS 'E-posta ve webhook giden kutusu. Alıcı adresi burada tutulmaz (gönderimde '
  'kullanıcı kaydından okunur); kanal adresi ve parolası sunucu ayarıdır. Hata metni yalnız durum kodu taşır.';
