"""Tek seferlik veritabanı kurulum betikleri (uygulama sahibinin DBA'sı bir kez çalıştırır). Ajan süper kullanıcı
değildir: tüketicide FDW kullanımı ve veritabanında CREATE; üreticide yalnız kendi açtığı rolleri yönetebilen CREATEROLE
ve paylaşım şemasında yetki verme hakkı."""
from __future__ import annotations


def consumer_sql(database: str, reader_roles: list[str], agent_role: str = "esm_agent") -> str:
    lines = [
        f"-- {database}: ESM ajanı tüketici kurulumu (süper kullanıcı bir kez çalıştırır)",
        "CREATE EXTENSION IF NOT EXISTS postgres_fdw;",
        f"CREATE ROLE {agent_role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;",
        f"-- parola: \\password {agent_role}   (ajan sunucusunda 0600 dosyaya yazılır)",
        f"GRANT USAGE ON FOREIGN DATA WRAPPER postgres_fdw TO {agent_role};",
        f"GRANT CREATE ON DATABASE {database} TO {agent_role};",
    ]
    for role in reader_roles:
        lines.append(f"GRANT {role} TO {agent_role} WITH INHERIT FALSE, SET TRUE;   -- yalnız yoklama için (SET ROLE)")
    return "\n".join(lines) + "\n"


def producer_sql(database: str, share_schemas: list[str], login_group: str = "esm_share_login",
                 agent_role: str = "esm_agent", schema_owner: str = "<paylaşım şemasının sahibi>") -> str:
    lines = [
        f"-- {database}: ESM ajanı üretici kurulumu (süper kullanıcı bir kez çalıştırır)",
        f"CREATE ROLE {agent_role} LOGIN NOSUPERUSER NOCREATEDB CREATEROLE NOBYPASSRLS;",
        f"-- parola: \\password {agent_role}",
        f"CREATE ROLE {login_group} NOLOGIN;",
        f"GRANT {login_group} TO {agent_role} WITH ADMIN OPTION;",
    ]
    for schema in share_schemas:
        lines += share_schema_lines(schema, agent_role, schema_owner)
    lines += ["-- pg_hba.conf (tüketici sunucularının ağı):",
              f"-- hostssl {database} +{login_group} <tüketici-ağı> scram-sha-256"]
    return "\n".join(lines) + "\n"


def share_schema_lines(schema: str, agent_role: str = "esm_agent",
                       schema_owner: str = "<paylaşım şemasının sahibi>") -> list[str]:
    """Bir paylaşım şeması için ajanın yetki verme hakkı. Yeni sürüm şeması (ör. grc_share_v2) yayımlanınca üreticinin
    DBA'sı yalnız bu satırları çalıştırır (ADR-0018); ajan kurulumu yinelenmez."""
    return [
        f"GRANT USAGE ON SCHEMA {schema} TO {agent_role} WITH GRANT OPTION;",
        f"GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO {agent_role} WITH GRANT OPTION;",
        f"ALTER DEFAULT PRIVILEGES FOR ROLE {schema_owner} IN SCHEMA {schema} GRANT SELECT ON TABLES TO {agent_role} "
        "WITH GRANT OPTION;",
    ]


def share_schema_sql(schema: str, agent_role: str = "esm_agent", schema_owner: str = "<paylaşım şemasının sahibi>") -> str:
    return "\n".join([f"-- {schema}: yeni paylaşım şeması için ajan yetkisi (süper kullanıcı ya da şema sahibi çalıştırır)",
                      *share_schema_lines(schema, agent_role, schema_owner)]) + "\n"
