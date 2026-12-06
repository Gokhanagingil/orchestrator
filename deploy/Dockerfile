# syntax=docker/dockerfile:1
# ESM Orkestratör imajı. Sunucu (esm-orchestrator) ve ajan (esm-agent) aynı pakettedir.
#
#   docker build -f deploy/Dockerfile -t esm-orchestrator:0.1.0 .
#   docker build -f deploy/Dockerfile --target wheel --output type=local,dest=dist .   # ajan sunucuları için tekerlek
#   (TLS denetimli kurum vekili: --secret id=ca,src=/yol/kurum-ca.pem ve gerekirse --build-arg HTTPS_PROXY=...)
#
# İlkeler (CLAUDE.md, docs/02-guvenlik.md):
# - Taban imaj özetle (digest) sabit; bağımlılıklar hash ile kilitli (--require-hashes). Derleme yalıtımı kapalı:
#   derleme sırasında da kilitsiz paket inmez (setuptools requirements/build.txt'ten hash ile gelir).
# - Çalışma kullanıcısı root değil (10001); imajda sır yok. Veritabanı adresi ve imza anahtarı çalışırken dosya olarak
#   bağlanır (ORC_DATABASE_URL_FILE, ORC_SIGNING_KEY_FILE).
ARG PYTHON_IMAGE=python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

FROM ${PYTHON_IMAGE} AS build
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /src
COPY requirements/app.txt requirements/build.txt requirements/
# Kurumsal TLS denetimli vekil arkasında: --secret id=ca,src=kurum-ca.pem (CA imaja ve katmanlara girmez).
RUN --mount=type=secret,id=ca,required=false \
    if [ -s /run/secrets/ca ]; then export PIP_CERT=/run/secrets/ca; fi \
 && python -m venv /opt/build \
 && /opt/build/bin/pip install --require-hashes -r requirements/build.txt \
 && python -m venv /opt/esm \
 && /opt/esm/bin/pip install --require-hashes -r requirements/app.txt
COPY pyproject.toml README.md ./
COPY src ./src
RUN /opt/build/bin/pip wheel --no-deps --no-build-isolation --wheel-dir /wheels . \
 && /opt/esm/bin/pip install --no-deps /wheels/*.whl \
 && /opt/esm/bin/python -m compileall -q /opt/esm/lib

# Yalnız tekerlek: ajan sunucusuna kurulum için (docs/KURULUM.md, "Ajan").
FROM scratch AS wheel
COPY --from=build /wheels/ /

FROM ${PYTHON_IMAGE} AS runtime
LABEL org.opencontainers.image.title="esm-orchestrator" \
      org.opencontainers.image.description="ESM platformu: uygulamalar arası PostgreSQL FDW bağlantılarının denetim düzlemi" \
      org.opencontainers.image.source="https://github.com/Gokhanagingil/orchestrator" \
      org.opencontainers.image.version="0.1.0"
ENV PATH=/opt/esm/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ORC_MODE=production
RUN groupadd --system --gid 10001 esm \
 && useradd --system --uid 10001 --gid esm --home-dir /var/lib/esm --no-create-home --shell /usr/sbin/nologin esm \
 && install -d -o esm -g esm -m 0700 /var/lib/esm /var/lib/esm/keys /var/lib/esm/agent
COPY --from=build /opt/esm /opt/esm
USER 10001:10001
WORKDIR /var/lib/esm
EXPOSE 8095
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8095/api/health', timeout=4)"]
ENTRYPOINT ["esm-orchestrator"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8095"]
