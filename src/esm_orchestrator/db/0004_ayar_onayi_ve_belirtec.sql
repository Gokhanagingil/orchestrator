-- Adım 10: platform ayarlarının dört gözle değiştirilmesi (ADR-0011) ve süreli, kendiliğinden yenilenen ajan belirteci
-- (ADR-0012).

-- ---------------------------------------------------------------- ayar değişikliği önerileri
CREATE TABLE orc.setting_change (
  id             bigserial PRIMARY KEY,
  key            text NOT NULL CHECK (key IN ('approval_policy', 'insights', 'agent_token')),
  old_value      jsonb NOT NULL,
  new_value      jsonb NOT NULL,
  changes        jsonb NOT NULL,                     -- alan bazında fark (görüntü ve denetim için)
  relaxes        boolean NOT NULL,                   -- gevşetme mi (onay kalkıyor, eşik büyüyor)
  reason         text NOT NULL CHECK (length(reason) BETWEEN 10 AND 500),
  status         text NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'applied', 'rejected', 'withdrawn', 'stale')),
  proposed_by    text NOT NULL REFERENCES orc.user_account (username),
  proposed_at    timestamptz NOT NULL DEFAULT now(),
  decided_by     text REFERENCES orc.user_account (username),
  decided_at     timestamptz,
  decision_note  text CHECK (decision_note IS NULL OR length(decision_note) <= 500),
  -- Dört göz veritabanında da: öneren yalnız kendi önerisini geri çekebilir, karar veremez.
  CONSTRAINT setting_change_four_eyes CHECK (status IN ('pending', 'withdrawn') OR decided_by IS DISTINCT FROM proposed_by),
  CONSTRAINT setting_change_decided CHECK ((status = 'pending') = (decided_at IS NULL))
);
CREATE UNIQUE INDEX setting_change_one_open ON orc.setting_change (key) WHERE status = 'pending';
COMMENT ON TABLE orc.setting_change IS 'Onay politikası ve eşik değişiklikleri: biri önerir, başka biri onaylar; gevşetmeyi '
  'yalnız güvenlik onaylayıcısı onaylar. Ayar öneriden sonra değiştiyse öneri uygulanmaz (stale).';

-- ---------------------------------------------------------------- ajan belirtecinin süresi ve yenilenmesi
ALTER TABLE orc.agent
  ADD COLUMN token_issued_at      timestamptz,
  ADD COLUMN token_expires_at     timestamptz,
  ADD COLUMN next_token_hash      text,
  ADD COLUMN next_token_issued_at timestamptz,
  ADD COLUMN token_rotations      integer NOT NULL DEFAULT 0;
UPDATE orc.agent SET token_issued_at = created_at, token_expires_at = created_at + interval '90 days';
ALTER TABLE orc.agent
  ALTER COLUMN token_issued_at SET NOT NULL,
  ALTER COLUMN token_expires_at SET NOT NULL,
  ADD CONSTRAINT agent_next_token CHECK ((next_token_hash IS NULL) = (next_token_issued_at IS NULL));
CREATE UNIQUE INDEX agent_token_hash ON orc.agent (token_hash);
CREATE UNIQUE INDEX agent_next_token_hash ON orc.agent (next_token_hash) WHERE next_token_hash IS NOT NULL;
COMMENT ON COLUMN orc.agent.next_token_hash IS 'Yenilemede verilen yeni belirtecin özeti; ajan onu ilk kullandığında asıl '
  'belirteç olur. O ana kadar eski belirteç geçerlidir (yenileme yarıda kalırsa ajan kilitlenmez).';
