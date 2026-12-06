-- Adım 4: ajan yeniden kaydı (eski ajan iptal edilir, kayıt kalır), iş sonuçlarının toplanması.

ALTER TABLE orc.agent DROP CONSTRAINT agent_instance_id_key;
CREATE UNIQUE INDEX agent_one_live ON orc.agent (instance_id) WHERE status <> 'revoked';
COMMENT ON INDEX orc.agent_one_live IS 'Bir uygulama örneğinde tek canlı ajan; iptal edilenler denetim için kalır.';

ALTER TABLE orc.job ADD COLUMN attempts integer NOT NULL DEFAULT 0;
