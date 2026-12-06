"""Ajan döngüsü: merhaba → (zamanı geldiyse) katalog → işleri çek, uygula, sonucu bildir."""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

import psycopg
from psycopg.rows import dict_row

from . import __version__, executor, snapshot
from .config import AgentConfig
from .errors import AgentError, classify
from .state import State
from .transport import Transport, TransportError

log = logging.getLogger("esm_agent")


class Agent:
    def __init__(self, cfg: AgentConfig, transport: Transport, connect: Callable[[], Any] | None = None,
                 state: State | None = None) -> None:
        self.cfg, self.transport = cfg, transport
        self.connect = connect or self._connect
        self.state = state or State(cfg.state_dir)
        self._last_catalog = 0.0

    def _connect(self) -> Any:
        return psycopg.connect(self.cfg.database_url, row_factory=dict_row, application_name="esm-agent",
                               connect_timeout=10)

    def capabilities(self) -> dict[str, Any]:
        return {"consumer": self.cfg.consumer_enabled, "producer": self.cfg.producer.enabled,
                "adapter": self.cfg.producer.adapter if self.cfg.producer.enabled else None,
                "reader_roles": list(self.cfg.reader_roles)}

    def hello(self) -> dict[str, Any]:
        out = self.transport.request("POST", "/agent/v1/hello", {"version": __version__,
                                                                 "capabilities": self.capabilities()})
        if out.get("agent_id") != self.cfg.agent_id or out.get("app") != self.cfg.app or out.get("env") != self.cfg.env:
            raise AgentError("invariant", "Orkestratördeki kayıt bu ajanın ayarıyla uyuşmuyor (agent_id/app/env).")
        return out

    def send_catalog(self) -> dict[str, Any]:
        with self.connect() as conn:
            snap = snapshot.take(self.cfg, conn)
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
        self.hello()
        jobs = self.process_jobs()
        # İş uygulandıysa katalog hemen tazelenir: orkestratör sapmayı eski görüntüyle değil yeni durumla ölçer.
        due = catalog if catalog is not None else (
            any(j.get("ok") for j in jobs) or time.monotonic() - self._last_catalog > self.cfg.catalog_minutes * 60)
        cat = self.send_catalog() if due else None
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
