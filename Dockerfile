FROM python:3.10-slim
ARG BOOSTUDY_REVISION=unknown
LABEL org.opencontainers.image.revision="${BOOSTUDY_REVISION}"

WORKDIR /app

# Ставим системные пакеты для Postgres и компиляции
# Принудительно используем IPv4 и исключаем лишние recomended пакеты (--no-install-recommends)
RUN echo 'Acquire::ForceIPv4 "true";' > /etc/apt/apt.conf.d/99force-ipv4

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libpq-dev \
    git \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

# Установка основных веб-зависимостей без PyTorch/CUDA
RUN pip install --default-timeout=100 --no-cache-dir -r requirements.txt

COPY . .

# Record the exact bytes embedded in the immutable release image.
RUN set -eu; \
    mkdir -p static/asset-manifests; \
    find static/task_media static/uploads/theory_math -type f ! -name .gitkeep -print0 \
      | LC_ALL=C sort -z \
      | xargs -0 sha256sum > static/asset-manifests/content-assets-20261219.sha256

EXPOSE 8000
