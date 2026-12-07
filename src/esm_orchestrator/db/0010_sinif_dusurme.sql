-- Adım 16: veri sınıfı düşürmenin dört gözü (ADR-0022).
--
-- Kişisel ya da kısıtlı sınıftan her düşürme (panelden sahip kararı, üreticinin beyanı, tahmin, yeni sürüm şeması)
-- öneri olarak bekler; sözleşmede eski (sıkı) sınıf kalır. Güvenlik onaylayıcısı (öneren değil) karar verir.

CREATE TABLE orc.class_change (
  id             bigserial PRIMARY KEY,
  contract_id    bigint NOT NULL REFERENCES orc.contract (id),
  object_name    text NOT NULL,
  column_name    text NOT NULL,
  old_class      text NOT NULL CHECK (old_class IN ('personal', 'restricted')),
  new_class      text NOT NULL CHECK (new_class IN ('public', 'internal', 'personal')),
  source         text NOT NULL CHECK (source IN ('owner', 'producer', 'guess')),
  note           text NOT NULL DEFAULT '' CHECK (length(note) <= 500),
  status         text NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'applied', 'rejected', 'withdrawn', 'stale')),
  proposed_by    text NOT NULL CHECK (length(proposed_by) BETWEEN 1 AND 100),   -- kullanıcı ya da "katalog:<uygulama>-<ortam>"
  proposed_at    timestamptz NOT NULL DEFAULT now(),
  decided_by     text REFERENCES orc.user_account (username),
  decided_at     timestamptz,
  decision_note  text CHECK (decision_note IS NULL OR length(decision_note) <= 500),
  CONSTRAINT class_change_lowers CHECK (
    array_position(ARRAY['public', 'internal', 'personal', 'restricted'], new_class)
      < array_position(ARRAY['public', 'internal', 'personal', 'restricted'], old_class)),
  -- Dört göz veritabanında da: öneren yalnız geri çekebilir; karar başkasınındır.
  CONSTRAINT class_change_four_eyes CHECK (status IN ('pending', 'withdrawn') OR decided_by IS DISTINCT FROM proposed_by),
  CONSTRAINT class_change_decided CHECK ((status = 'pending') = (decided_at IS NULL)),
  CONSTRAINT class_change_approver CHECK (status <> 'applied' OR decided_by IS NOT NULL)
);
CREATE UNIQUE INDEX class_change_one_open ON orc.class_change (contract_id, object_name, column_name)
  WHERE status = 'pending';
CREATE INDEX class_change_contract ON orc.class_change (contract_id, status);
COMMENT ON TABLE orc.class_change IS 'Veri sınıfı düşürme önerileri (kişisel/kısıtlı → daha düşük). Karar verilene kadar '
  'sözleşmede eski sınıf geçerlidir; yalnız güvenlik onaylayıcısı, öneren dışında, onaylar (ADR-0022).';

-- Bildirim türü: onay bekleyen sınıf düşürmesi (güvenlik onaylayıcılarına).
ALTER TABLE orc.notification DROP CONSTRAINT notification_kind_check;
ALTER TABLE orc.notification ADD CONSTRAINT notification_kind_check
  CHECK (kind IN ('approval', 'setting', 'suggestion', 'key', 'test', 'classification'));
