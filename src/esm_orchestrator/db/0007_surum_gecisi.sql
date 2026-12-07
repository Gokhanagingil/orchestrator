-- Adım 13: sözleşme sürüm geçişi (ADR-0018).
--
-- Üretici kırıcı değişikliği yeni sürüm şemasında (ör. grc_share_v2) yayımlar ve eski sürüme kapanış tarihi verir.
-- Tarih zaten vardı (deprecation_date); tüketicilere gösterilecek kısa not ve tarihi kimin verdiği eklenir. Kimin
-- verdiği denetim izinde de vardır; burada ekranda göstermek için tutulur.

ALTER TABLE orc.contract
  ADD COLUMN deprecation_note text NOT NULL DEFAULT '' CHECK (length(deprecation_note) <= 500),
  ADD COLUMN deprecated_by text;

COMMENT ON COLUMN orc.contract.deprecation_date IS 'Eski sürümün kapanış tarihi: üretici bu tarihten sonra şemayı '
  'kaldırabilir. Öntanımlı en az 90 gün sonrası; daha erkeni yalnız güvenlik onaylayıcısı, gerekçeyle verir (ADR-0018).';
