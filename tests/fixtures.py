"""Sentetik sözleşme ve örnekler (Evren share_v1'in küçük bir alt kümesi ve genel bir üretici)."""
from esm_orchestrator.core.model import Column, Contract, Endpoint, Instance, SharedObject, Subscription

EVREN_CI = SharedObject("ci", "view", "CI'lar", (
    Column("sys_id", "text", "CI kimliği", "internal", 1),
    Column("name", "text", "CI adı", "internal", 2),
    Column("sys_class_name", "text", "Sınıf", "internal", 3),
    Column("retired", "boolean", "Emekli mi", "internal", 4),
    Column("ip_address", "text", "IP adresi", "internal", 5),
    Column("owned_by_name", "text", "Sahibin adı", "personal", 6),
    Column("updated_at", "timestamp with time zone", "Güncelleme zamanı", "internal", 7),
))
EVREN_SUPPORT = SharedObject("ci_support", "view", "Destek sonu", (
    Column("sys_id", "text", "CI kimliği", "internal", 1),
    Column("os_end_of_support", "date", "İşletim sistemi destek sonu", "internal", 2),
    Column("state", "text", "Durum", "internal", 3),
))
EVREN_CONTRACT = Contract("evren", "uretim", "share_v1", 1, (EVREN_CI, EVREN_SUPPORT))

EVREN = Instance("evren", "uretim", Endpoint("evren-db.kurum.local", "evren"), True, "evren", "evren_share_", "a-ev")
GRC = Instance("grc", "uretim", Endpoint("grc-db.kurum.local", "tedarik"), True, "generic", "esm_share_", "a-grc")
GRC_TEST = Instance("grc", "test", Endpoint("grc-db-test.kurum.local", "tedarik"), False)


def grc_sub(**kw) -> Subscription:
    base = dict(consumer="grc", producer="evren", env="uretim", schema="share_v1", version=1,
                selection={"ci": ["sys_id", "name", "retired"], "ci_support": ["sys_id", "os_end_of_support", "state"]},
                local_schema="evren", reader_roles=["tedarik_app"], connection_limit=10, auth="scram",
                purpose="Destek sonu riskinde sunucu seçimi ve risk kaydında CI gösterimi (GRC risk modülü)",
                scope={"classes": ["cmdb_ci_server"], "retired": True})
    base.update(kw)
    return Subscription(**base)
