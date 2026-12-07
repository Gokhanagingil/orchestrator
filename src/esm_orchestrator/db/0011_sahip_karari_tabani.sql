-- Adım 17: sahip kararının tabanı (ADR-0023).
--
-- Sahip kararı (orc.column_class) verildiği andaki kaynak sınıfını (üreticinin beyanı ya da orkestratörün tahmini)
-- "taban" olarak saklar. Kaynak sonradan değişip sahip kararından daha sıkı bir sınıf bildirirse sıkılaştırma hemen
-- uygulanır ve sahip kararı kalkar; kaynak aynı kaldıkça sahip kararı geçerlidir. NULL: bu göçten önce verilmiş karar;
-- ilk katalog alımında o anki kaynak sınıfıyla doldurulur.
ALTER TABLE orc.column_class ADD COLUMN basis text
  CHECK (basis IS NULL OR basis IN ('public', 'internal', 'personal', 'restricted'));
COMMENT ON COLUMN orc.column_class.basis IS 'Karar verildiğinde kaynağın (beyan ya da tahmin) bildirdiği sınıf (ADR-0023).';
COMMENT ON TABLE orc.column_class IS 'Üretici sahibinin sütun veri sınıfı kararı. Kaynağın yerine geçer; kaynak tabandan '
  'farklı ve daha sıkı bir sınıf bildirirse kalkar (ADR-0023). Düşürme güvenlik onayı ister (ADR-0022).';
