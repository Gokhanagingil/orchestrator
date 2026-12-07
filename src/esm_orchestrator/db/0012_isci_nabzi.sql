-- Adım 20: izleme (ADR-0025).
--
-- Arka plan işçisi (öneri motoru, bildirim türetme ve gönderim; ADR-0014) her turun sonucunu buraya yazar. İşçi turda
-- hata alırsa yalnız günlüğe yazıp sürüyordu: öneriler ve bildirimler sessizce eskiyordu. `check` ve panel artık son
-- başarılı turun yaşına bakar. Hata metni tutulmaz, yalnız hata türünün adı (sır ve adres taşımaz).
CREATE TABLE orc.worker_heartbeat (
  name           text PRIMARY KEY CHECK (name IN ('notify')),
  last_ok_at     timestamptz,
  last_error_at  timestamptz,
  last_error     text CHECK (last_error IS NULL OR last_error ~ '^[A-Za-z_][A-Za-z0-9_.]{0,79}$')
);

COMMENT ON TABLE orc.worker_heartbeat IS 'Arka plan işçisinin son başarılı ve başarısız turu (ADR-0025). Hata yalnız '
  'türünün adıdır. Denetim izine yazılmaz: kişi işlemi değil, işletim ölçümüdür (ajanın last_seen_at alanı gibi).';
