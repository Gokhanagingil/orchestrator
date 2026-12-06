-- ESM Orkestratör: çekirdek şema (orc). Göçleri esm_orchestrator.store.migrate uygular (tek işlem, danışma kilidi).
-- Sırlar bu veritabanına girmez: ajan belirteci yalnız SHA-256 özetiyle, parola yalnız scrypt özetiyle; FDW parolası hiç.

CREATE SCHEMA IF NOT EXISTS orc;

-- ---------------------------------------------------------------- katalog
CREATE TABLE orc.environment (
  key            text PRIMARY KEY CHECK (key ~ '^[a-z][a-z0-9_]{1,20}$'),
  name           text NOT NULL CHECK (length(name) BETWEEN 1 AND 60),
  is_production  boolean NOT NULL DEFAULT false,
  sort           integer NOT NULL DEFAULT 0,
  created_at     timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE orc.environment IS 'Ortam (test, üretim …). Abonelik tek ortamdadır; ortamlar karışmaz (ADR-0006).';

CREATE TABLE orc.app (
  key          text PRIMARY KEY CHECK (key ~ '^[a-z][a-z0-9_]{1,30}$'),
  name         text NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
  description  text NOT NULL DEFAULT '' CHECK (length(description) <= 1000),
  status       text NOT NULL DEFAULT 'active' CHECK (status IN ('planned', 'active', 'retired')),
  owner_group  text NOT NULL DEFAULT '' CHECK (length(owner_group) <= 120),
  adapter      text NOT NULL DEFAULT 'generic' CHECK (adapter IN ('generic', 'evren')),
  repo_url     text CHECK (repo_url IS NULL OR repo_url ~ '^https://[A-Za-z0-9./_-]{3,200}$'),
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE orc.app IS 'ESM uygulaması (Evren, GRC, ITSM …). adapter: üretici tarafını ajanın nasıl uygulayacağı.';

CREATE TABLE orc.app_instance (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  app           text NOT NULL REFERENCES orc.app (key),
  env           text NOT NULL REFERENCES orc.environment (key),
  db_host       text NOT NULL CHECK (db_host ~ '^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$'),
  db_port       integer NOT NULL DEFAULT 5432 CHECK (db_port BETWEEN 1 AND 65535),
  db_name       text NOT NULL CHECK (db_name ~ '^[A-Za-z_][A-Za-z0-9_-]{0,62}$'),
  sslmode       text NOT NULL DEFAULT 'verify-full' CHECK (sslmode IN ('disable', 'require', 'verify-ca', 'verify-full')),
  role_prefix   text NOT NULL DEFAULT 'esm_share_' CHECK (role_prefix ~ '^[a-z][a-z0-9_]{1,30}_$'),
  reader_roles  text[] NOT NULL DEFAULT '{}',
  notes         text NOT NULL DEFAULT '' CHECK (length(notes) <= 2000),
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (app, env)
);
COMMENT ON TABLE orc.app_instance IS 'Uygulama × ortam: veritabanı adresi (tüketicinin bağlanacağı) ve uygulamanın okuyucu rolleri.';

CREATE TABLE orc.agent (
  id             uuid PRIMARY KEY,
  instance_id    bigint NOT NULL UNIQUE REFERENCES orc.app_instance (id),
  name           text NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
  token_hash     text NOT NULL,
  token_hint     text NOT NULL,
  approval_mode  text NOT NULL DEFAULT 'auto' CHECK (approval_mode IN ('auto', 'manual')),
  status         text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'active', 'revoked')),
  version        text,
  capabilities   jsonb NOT NULL DEFAULT '{}',
  last_seen_at   timestamptz,
  created_by     text NOT NULL,
  created_at     timestamptz NOT NULL DEFAULT now(),
  revoked_at     timestamptz
);
COMMENT ON TABLE orc.agent IS 'Uygulama veritabanının yanındaki ajan. Belirteç yalnız SHA-256 özetiyle saklanır (bir kez gösterilir).';

CREATE TABLE orc.catalog_snapshot (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  instance_id  bigint NOT NULL REFERENCES orc.app_instance (id),
  taken_at     timestamptz NOT NULL,
  received_at  timestamptz NOT NULL DEFAULT now(),
  digest       text NOT NULL,
  content      jsonb NOT NULL
);
CREATE INDEX catalog_snapshot_latest ON orc.catalog_snapshot (instance_id, received_at DESC);
COMMENT ON TABLE orc.catalog_snapshot IS 'Ajanın gönderdiği katalog (yalnız şema meta verisi; iş verisi yok).';

CREATE TABLE orc.contract (
  id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  instance_id       bigint NOT NULL REFERENCES orc.app_instance (id),
  schema_name       text NOT NULL CHECK (schema_name ~ '^[a-z_][a-z0-9_]{0,62}$'),
  version           integer NOT NULL CHECK (version BETWEEN 1 AND 999),
  status            text NOT NULL DEFAULT 'published' CHECK (status IN ('draft', 'published', 'deprecated', 'retired')),
  deprecation_date  date,
  description       text NOT NULL DEFAULT '',
  content           jsonb NOT NULL,
  first_seen_at     timestamptz NOT NULL DEFAULT now(),
  last_seen_at      timestamptz NOT NULL DEFAULT now(),
  UNIQUE (instance_id, schema_name)
);
COMMENT ON TABLE orc.contract IS 'Sözleşme: üreticinin bir ortamdaki paylaşım şeması ve sürümü; içerik ajan katalogundan (ADR-0004).';

CREATE TABLE orc.column_class (
  instance_id     bigint NOT NULL REFERENCES orc.app_instance (id),
  schema_name     text NOT NULL,
  object_name     text NOT NULL,
  column_name     text NOT NULL,
  classification  text NOT NULL CHECK (classification IN ('public', 'internal', 'personal', 'restricted')),
  note            text NOT NULL DEFAULT '',
  set_by          text NOT NULL,
  set_at          timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (instance_id, schema_name, object_name, column_name)
);
COMMENT ON TABLE orc.column_class IS 'Üretici sahibinin sütun veri sınıfı kararı (tahminin yerine geçer).';

CREATE TABLE orc.contract_change (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  contract_id  bigint NOT NULL REFERENCES orc.contract (id),
  detected_at  timestamptz NOT NULL DEFAULT now(),
  kind         text NOT NULL CHECK (kind IN ('object_added', 'object_removed', 'column_added', 'column_removed',
                                             'type_changed', 'described')),
  object_name  text NOT NULL,
  column_name  text NOT NULL DEFAULT '',
  old_value    text NOT NULL DEFAULT '',
  new_value    text NOT NULL DEFAULT '',
  breaking     boolean NOT NULL
);
CREATE INDEX contract_change_by_contract ON orc.contract_change (contract_id, detected_at DESC);

-- ---------------------------------------------------------------- abonelik, talep, onay, iş
CREATE TABLE orc.subscription (
  id                     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  consumer_instance      bigint NOT NULL REFERENCES orc.app_instance (id),
  contract_id            bigint NOT NULL REFERENCES orc.contract (id),
  status                 text NOT NULL DEFAULT 'draft'
                           CHECK (status IN ('draft', 'pending', 'applying', 'active', 'failed', 'revoked', 'broken')),
  spec                   jsonb NOT NULL,
  applied_spec           jsonb,
  health                 text NOT NULL DEFAULT 'unknown' CHECK (health IN ('unknown', 'ok', 'degraded', 'down')),
  health_detail          jsonb NOT NULL DEFAULT '{}',
  credential_rotated_at  timestamptz,
  created_by             text NOT NULL,
  created_at             timestamptz NOT NULL DEFAULT now(),
  updated_at             timestamptz NOT NULL DEFAULT now(),
  UNIQUE (consumer_instance, contract_id)
);
COMMENT ON TABLE orc.subscription IS 'Bağlantı: tüketici örneği × sözleşme. spec istenen, applied_spec son uygulanan durum.';

CREATE TABLE orc.change_request (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  subscription_id  bigint NOT NULL REFERENCES orc.subscription (id),
  kind             text NOT NULL CHECK (kind IN ('create', 'modify', 'revoke', 'rotate')),
  status           text NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending', 'approved', 'rejected', 'cancelled', 'applying', 'done', 'failed')),
  spec             jsonb NOT NULL,
  previous_spec    jsonb,
  plan             jsonb NOT NULL,
  explanation      jsonb NOT NULL,
  requirement      jsonb NOT NULL,
  facts            jsonb NOT NULL,
  emergency        boolean NOT NULL DEFAULT false,
  justification    text NOT NULL DEFAULT '' CHECK (length(justification) <= 2000),
  external_ref     text CHECK (external_ref IS NULL OR length(external_ref) <= 60),
  requested_by     text NOT NULL,
  created_at       timestamptz NOT NULL DEFAULT now(),
  decided_at       timestamptz,
  finished_at      timestamptz,
  error            jsonb
);
CREATE INDEX change_request_open ON orc.change_request (status) WHERE status IN ('pending', 'approved', 'applying');
COMMENT ON TABLE orc.change_request IS 'Bağlantı değişikliği talebi; plan ve açıklaması onaydan önce donar.';

CREATE TABLE orc.approval (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  request_id  bigint NOT NULL REFERENCES orc.change_request (id),
  username    text NOT NULL,
  capacity    text NOT NULL CHECK (capacity IN ('producer_owner', 'consumer_owner', 'security')),
  verdict     text NOT NULL CHECK (verdict IN ('approve', 'reject')),
  comment     text NOT NULL DEFAULT '' CHECK (length(comment) <= 2000),
  decided_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (request_id, username)
);
COMMENT ON TABLE orc.approval IS 'Onay kararları; değiştirilemez (tetikleyici). Bir kişi bir talepte tek karar verir.';

CREATE TABLE orc.job (
  id             uuid PRIMARY KEY,
  request_id     bigint NOT NULL REFERENCES orc.change_request (id),
  phase_index    integer NOT NULL CHECK (phase_index >= 0),
  agent_id       uuid REFERENCES orc.agent (id),
  side           text NOT NULL CHECK (side IN ('consumer', 'producer')),
  step           text NOT NULL,
  status         text NOT NULL DEFAULT 'waiting'
                   CHECK (status IN ('waiting', 'ready', 'claimed', 'held', 'succeeded', 'failed', 'expired', 'cancelled')),
  envelope       jsonb,
  result         jsonb,
  error_code     text,
  error_message  text,
  created_at     timestamptz NOT NULL DEFAULT now(),
  ready_at       timestamptz,
  claimed_at     timestamptz,
  finished_at    timestamptz,
  UNIQUE (request_id, phase_index)
);
CREATE INDEX job_ready ON orc.job (agent_id, status) WHERE status IN ('ready', 'claimed', 'held');
COMMENT ON TABLE orc.job IS 'Ajana giden imzalı iş (plan aşaması). Sonuçta sır yok: yalnız SCRAM doğrulayıcısı ve sayılar.';

CREATE TABLE orc.probe (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  subscription_id  bigint NOT NULL REFERENCES orc.subscription (id),
  at               timestamptz NOT NULL DEFAULT now(),
  ok               boolean NOT NULL,
  latency_ms       integer,
  error_class      text,
  message          text
);
CREATE INDEX probe_latest ON orc.probe (subscription_id, at DESC);

-- ---------------------------------------------------------------- öneri, katılım, ayar
CREATE TABLE orc.suggestion (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  fingerprint      text NOT NULL UNIQUE,
  kind             text NOT NULL,
  severity         text NOT NULL CHECK (severity IN ('info', 'warning', 'critical')),
  title            text NOT NULL,
  body             text NOT NULL,
  app              text REFERENCES orc.app (key),
  subscription_id  bigint REFERENCES orc.subscription (id),
  contract_id      bigint REFERENCES orc.contract (id),
  action           jsonb NOT NULL DEFAULT '{}',
  status           text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'accepted', 'dismissed', 'resolved')),
  decided_by       text,
  decision_note    text,
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX suggestion_open ON orc.suggestion (status, severity) WHERE status = 'open';
COMMENT ON TABLE orc.suggestion IS 'Kurallı, açıklanabilir öneri; reddedilen aynı parmak iziyle yeniden açılmaz.';

CREATE TABLE orc.onboarding (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  app         text REFERENCES orc.app (key),
  title       text NOT NULL,
  answers     jsonb NOT NULL,
  report      jsonb NOT NULL,
  created_by  text NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE orc.setting (
  key         text PRIMARY KEY,
  value       jsonb NOT NULL,
  updated_by  text NOT NULL,
  updated_at  timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- kimlik
CREATE TABLE orc.user_account (
  username              text PRIMARY KEY CHECK (username ~ '^[a-z0-9][a-z0-9._-]{2,63}$'),
  display_name          text NOT NULL CHECK (length(display_name) BETWEEN 1 AND 120),
  email                 text CHECK (email IS NULL OR length(email) <= 200),
  password_hash         text,
  must_change_password  boolean NOT NULL DEFAULT true,
  disabled              boolean NOT NULL DEFAULT false,
  session_version       integer NOT NULL DEFAULT 1,
  failed_logins         integer NOT NULL DEFAULT 0,
  locked_until          timestamptz,
  created_at            timestamptz NOT NULL DEFAULT now(),
  last_login_at         timestamptz
);

CREATE TABLE orc.user_role (
  username  text NOT NULL REFERENCES orc.user_account (username),
  role      text NOT NULL CHECK (role IN ('admin', 'security_approver', 'auditor', 'viewer')),
  PRIMARY KEY (username, role)
);

CREATE TABLE orc.app_owner (
  username  text NOT NULL REFERENCES orc.user_account (username),
  app       text NOT NULL REFERENCES orc.app (key),
  PRIMARY KEY (username, app)
);

CREATE TABLE orc.web_session (
  id_hash          text PRIMARY KEY,
  username         text NOT NULL REFERENCES orc.user_account (username),
  session_version  integer NOT NULL,
  csrf_token_hash  text NOT NULL,
  created_at       timestamptz NOT NULL DEFAULT now(),
  last_seen_at     timestamptz NOT NULL DEFAULT now(),
  expires_at       timestamptz NOT NULL
);
CREATE INDEX web_session_user ON orc.web_session (username);

-- ---------------------------------------------------------------- denetim izi (zincirli, yalnız eklenir)
CREATE TABLE orc.audit_event (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  at           timestamptz NOT NULL DEFAULT clock_timestamp(),
  actor        text NOT NULL,
  action       text NOT NULL,
  object_type  text NOT NULL,
  object_id    text NOT NULL DEFAULT '',
  summary      text NOT NULL,
  detail       jsonb NOT NULL DEFAULT '{}',
  prev_hash    text NOT NULL,
  hash         text NOT NULL UNIQUE
);
CREATE INDEX audit_event_object ON orc.audit_event (object_type, object_id);
COMMENT ON TABLE orc.audit_event IS 'Denetim izi: her kayıt öncekinin özetini taşır (hash zinciri); güncelleme ve silme yasak.';

CREATE FUNCTION orc.forbid_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION '% tablosu değiştirilemez (yalnız eklenir)', TG_TABLE_NAME USING ERRCODE = 'insufficient_privilege';
END $$;
CREATE TRIGGER audit_event_immutable BEFORE UPDATE OR DELETE ON orc.audit_event
  FOR EACH ROW EXECUTE FUNCTION orc.forbid_change();
CREATE TRIGGER audit_event_no_truncate BEFORE TRUNCATE ON orc.audit_event
  FOR EACH STATEMENT EXECUTE FUNCTION orc.forbid_change();
CREATE TRIGGER approval_immutable BEFORE UPDATE OR DELETE ON orc.approval
  FOR EACH ROW EXECUTE FUNCTION orc.forbid_change();

-- ---------------------------------------------------------------- başlangıç verisi
INSERT INTO orc.environment (key, name, is_production, sort) VALUES
  ('test', 'Test', false, 10),
  ('uretim', 'Üretim', true, 20);
