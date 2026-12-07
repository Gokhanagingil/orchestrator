-- Adım 15: ajan istemci sertifikası (mTLS, ADR-0021).
--
-- Sertifikayı ters vekil doğrular; orkestratör vekilin ilettiği konu adındaki CN'i ajanla eşleştirir. Ajan satırında son
-- görülen durum tutulur (sır değil): geçişte hangi ajanın sertifikayla bağlandığı panelde görünür.

ALTER TABLE orc.agent
  ADD COLUMN client_cert_status text NOT NULL DEFAULT 'none'
    CHECK (client_cert_status IN ('none', 'bound', 'mismatch', 'invalid')),
  ADD COLUMN client_cert_cn text CHECK (client_cert_cn IS NULL OR length(client_cert_cn) <= 200),
  ADD COLUMN client_cert_seen_at timestamptz;

COMMENT ON COLUMN orc.agent.client_cert_status IS 'Ters vekilin bildirdiği son istemci sertifikası durumu: none (yok), '
  'bound (CN=esm-agent.<uygulama>.<ortam>), mismatch (başka ad), invalid (vekilde doğrulanamadı).';

-- Yeni ayar: ajan sertifikası politikası (dört gözle değişir; kapatmak gevşetmedir).
ALTER TABLE orc.setting_change DROP CONSTRAINT setting_change_key_check;
ALTER TABLE orc.setting_change ADD CONSTRAINT setting_change_key_check
  CHECK (key IN ('approval_policy', 'insights', 'agent_token', 'agent_mtls'));
