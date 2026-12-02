# DNF 蚊子腿助手 Web UI：跨平台、容器内运行
# 构建：docker build -t dnf-helper:latest .
# 运行：见 docker-compose.yml

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DNF_IN_DOCKER=1 \
    DNF_DATABASE_URL=sqlite:////data/dnf_helper_local.db \
    PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright

WORKDIR /app

# 系统依赖：SQLite/证书/中文字体/Playwright Chromium 运行库
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    fonts-noto-cjk \
    libffi8 \
    libglib2.0-0 \
    libnss3 \
    libnspr4 \
    libatk1.0-0 \
    libatk-bridge2.0-0 \
    libcups2 \
    libdrm2 \
    libxkbcommon0 \
    libxcomposite1 \
    libxdamage1 \
    libxfixes3 \
    libxrandr2 \
    libgbm1 \
    libasound2 \
    && rm -rf /var/lib/apt/lists/*

# 用 uv 安装依赖（含 qr 组：二维码投屏需要 Playwright）
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev --group qr

COPY src/ ./src/
COPY README.md ./

# 安装 Playwright Chromium（headless 扫码投屏用）
RUN uv run --no-sync playwright install chromium

# 数据卷：登录态数据库持久化
RUN mkdir -p /data && chmod 777 /data
VOLUME ["/data"]

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)" || exit 1

CMD ["uv", "run", "--no-sync", "python", "-m", "app.cli", "ui", "--host", "0.0.0.0", "--port", "8080"]
