"""Ajan döngüsü: merhaba → (zamanı geldiyse) katalog → işleri çek, uygula, sonucu bildir."""
from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable
from typing import Any

import psycopg
from psycopg.rows import dict_row

from . import __version__, certinfo, executor, keys, snapshot, usage
from .config import AgentConfig
from .errors import AgentError, classify
from .state import State
from .transport import Transport, TransportError

log = logging.getLogger("esm_agent")
TOKEN_PREFIX = "esmag_"  # noqa: S105 - önek, sır değil


def _origin(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


class Agent:
    def __init__(self, cfg: AgentConfig, transport: Transport, connect: Callable[[], Any] | None = None,
                 state: State | None = None) -> None:
        self.cfg, self.transport = cfg, transport
        self.connect = connect or self._connect
        self.state = state or State(cfg.state_dir)
        self._last_catalog = 0.0
        self._last_usage = 0.0
        self._load_token()

    # --- belirteç (ADR-0012) -------------------------------------------------------------------------------------------
    def _load_token(self) -> None:
        """Yenilenmiş belirteç durum dosyasındadır; ayardaki belirteçten türediyse o kullanılır. Ayardaki belirteç
        değiştiyse (ajan panelden yeniden kaydedildi) eski kayıt atılır, ayardaki belirteç kazanır."""
        stored = self.state.get("token")
        if not stored:
            return
        if stored.get("origin") == _origin(self.cfg.token):
            self.transport.set_token(stored["token"])
        else:
            self.state.delete("token")
            log.info("ayardaki belirteç değişmiş (yeniden kayıt); durum dosyasındaki eski belirteç atıldı")

    def renew_token(self, status: dict[str, Any] | None) -> bool:
        """Orkestratör yenileme zamanı geldi derse yeni belirteç ister. Yeni belirteç önce kalıcı olarak kaydedilir, sonra
        kullanılır; orkestratörde ilk kullanımda asıl belirteç olur. Yenileme yarıda kalırsa eski belirteç geçerli kalır."""
        if not status or not status.get("renew"):
            return False
        try:
            out = self.transport.request("POST", "/agent/v1/token/rotate", {})
        except TransportError as exc:
            log.warning("belirteç yenilenemedi (%s); eski belirteç geçerli, sonraki turda yeniden denenir", exc)
            return False
        token = out.get("token")
        if not isinstance(token, str) or not token.startswith(TOKEN_PREFIX) or not 40 <= len(token) <= 100:
            raise AgentError("invariant", "Orkestratörün verdiği yeni belirteç biçimsiz.")
        self.state.put("token", {"token": token, "origin": _origin(self.cfg.token)})
        self.transport.set_token(token)
        log.info("ajan belirteci yenilendi (geçerlilik %s gün)", out.get("lifetime_days", "?"))
        return True

    def _connect(self) -> Any:
        return psycopg.connect(self.cfg.database_url, row_factory=dict_row, application_name="esm-agent",
                               connect_timeout=10)

    def capabilities(self) -> dict[str, Any]:
        return {"consumer": self.cfg.consumer_enabled, "producer": self.cfg.producer.enabled,
                "adapter": self.cfg.producer.adapter if self.cfg.producer.enabled else None,
                "reader_roles": list(self.cfg.reader_roles),
                "trusted_keys": sorted(keys.trusted(self.cfg, self.state)),     # anahtar yenilemenin ilerleyişi
                "client_cert": self._client_cert()}

    def _client_cert(self) -> dict[str, Any] | None:
        """Ajan sertifikasının adı ve bitişi (ADR-0021): panel bitişi yaklaşınca uyarır. Ajanın bildirimidir."""
        info = certinfo.describe(self.cfg)
        if info and info["days_left"] < certinfo.WARN_DAYS:
            log.warning("istemci sertifikası %s gün sonra bitiyor; kurum PKI'sinden yenisini alın", info["days_left"])
        return {"cn": info["cn"], "not_after": info["not_after"]} if info else None

    def hello(self) -> dict[str, Any]:
        out = self.transport.request("POST", "/agent/v1/hello", {"version": __version__,
                                                                 "capabilities": self.capabilities()})
        if out.get("agent_id") != self.cfg.agent_id or out.get("app") != self.cfg.app or out.get("env") != self.cfg.env:
            raise AgentError("invariant", "Orkestratördeki kayıt bu ajanın ayarıyla uyuşmuyor (agent_id/app/env).")
        if out.get("trust") is not None:
            try:
                keys.apply_statement(self.cfg, self.state, out["trust"])
            except AgentError as exc:     # bildirim reddedilirse güvenilen anahtarlar değişmez; işler eskisi gibi denetlenir
                log.warning("%s", exc)
        return out

    def sample_usage(self, *, force: bool = False) -> bool:
        """Üreticide kullanım örneği (ADR-0020): ``usage_seconds`` aralıkla; hata ajanın işini durdurmaz."""
        if not self.cfg.producer.enabled or (
                not force and time.monotonic() - self._last_usage < self.cfg.usage_seconds):
            return False
        self._last_usage = time.monotonic()
        try:
            with self.connect() as conn:
                return usage.try_sample(self.cfg, conn, self.state)
        except psycopg.Error as exc:
            log.warning("kullanım ölçümü için veritabanına bağlanılamadı: %s", type(exc).__name__)
            return False

    def send_catalog(self) -> dict[str, Any]:
        with self.connect() as conn:
            snap = snapshot.take(self.cfg, conn)
            if self.cfg.producer.enabled:
                usage.try_sample(self.cfg, conn, self.state)
                self._last_usage = time.monotonic()
        if self.cfg.producer.enabled:
            snap["usage"] = usage.report(self.cfg, self.state)
        out = self.transport.request("POST", "/agent/v1/catalog", {"snapshot": snap})
        self._last_catalog = time.monotonic()
        return out

    def process_jobs(self) -> list[dict[str, Any]]:
        reports = []
        for envelope in self.transport.request("GET", "/agent/v1/jobs").get("jobs", []):
            job_id = str((envelope.get("payload") or {}).get("job_id", ""))
            try:
                job_id, result = executor.run_job(self.cfg, self.connect, self.state, envelope)
                body: dict[str, Any] = {"ok": True, "result": result}
                log.info("iş %s uygulandı (%s ifade)", job_id, result.get("statements", 0))
            except Exception as exc:  # noqa: BLE001 - her hata sınıflanıp bildirilir
                code, message = classify(exc)
                body = {"ok": False, "error": {"code": code, "message": message}}
                log.warning("iş %s başarısız: %s — %s", job_id, code, message)
            if job_id:
                try:
                    self.transport.request("POST", f"/agent/v1/jobs/{job_id}/result", body)
                except TransportError as exc:
                    log.warning("sonuç bildirilemedi (%s); iş bir sonraki çekişte yeniden gelir", exc)
            reports.append({"job_id": job_id, **body})
        return reports

    def once(self, *, catalog: bool | None = None) -> dict[str, Any]:
        self.renew_token(self.hello().get("token"))
        jobs = self.process_jobs()
        # İş uygulandıysa katalog hemen tazelenir: orkestratör sapmayı eski görüntüyle değil yeni durumla ölçer.
        due = catalog if catalog is not None else (
            any(j.get("ok") for j in jobs) or time.monotonic() - self._last_catalog > self.cfg.catalog_minutes * 60)
        cat = self.send_catalog() if due else None
        if cat is None:
            self.sample_usage()
        return {"catalog": cat, "jobs": jobs}

    def run_forever(self) -> None:  # pragma: no cover - süreç döngüsü
        backoff = self.cfg.poll_seconds
        while True:
            try:
                self.once()
                backoff = self.cfg.poll_seconds
            except Exception as exc:  # noqa: BLE001
                code, message = classify(exc)
                log.error("döngü hatası: %s — %s (yeniden deneme %s sn sonra)", code, message, backoff)
                backoff = min(backoff * 2, 300)
            time.sleep(backoff)
