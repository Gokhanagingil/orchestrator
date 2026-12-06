-- Adım 3: demo hesabı işareti, kişi başına çok sıfatlı onay (ADR-0006 eki), bağlantı başına tek açık talep,
-- oturumun istemci bilgisi.

ALTER TABLE orc.user_account ADD COLUMN is_demo boolean NOT NULL DEFAULT false;
COMMENT ON COLUMN orc.user_account.is_demo IS 'Demo hesabı: üretim kipinde ORC_ALLOW_DEMO açık değilse giriş yapamaz; panelde işaretli görünür.';

-- Onay: bir kişi bir talepte sahip olduğu her sıfat için bir kayıt (politika distinct_approvers kapalıyken).
ALTER TABLE orc.approval DROP CONSTRAINT approval_request_id_username_key;
ALTER TABLE orc.approval ADD CONSTRAINT approval_one_per_capacity UNIQUE (request_id, username, capacity);

-- Bir bağlantının aynı anda tek açık talebi olur (yarış koşuluna karşı veritabanında da).
CREATE UNIQUE INDEX change_request_one_open ON orc.change_request (subscription_id)
  WHERE status IN ('pending', 'approved', 'applying');

ALTER TABLE orc.web_session ADD COLUMN client_ip text NOT NULL DEFAULT '';
ALTER TABLE orc.web_session ADD COLUMN user_agent text NOT NULL DEFAULT '' CHECK (length(user_agent) <= 200);
