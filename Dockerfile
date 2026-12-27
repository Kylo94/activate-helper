# DNF 蚊子腿助手 Web UI：容器内运行
# CI：推送整包 tag（vX.Y.0，补丁位为 0）后 .github/workflows/docker.yml 构建并推送 kylo94c/activate_helper
# 本地调试：docker build -t kylo94c/activate_helper:dev .
# 运行：docker compose up -d（从 Docker Hub 拉取镜像）

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DNF_IN_DOCKER=1 \
    DNF_DATABASE_URL=sqlite:////data/dnf_helper_local.db \
    DNF_APP_UPDATE_DIR=/data/app_update \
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
# 先复制源码再 sync，让本项目以 editable 方式装进 venv，避免 uv run 找不到 app 包。
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock README.md ./
COPY src/ ./src/
RUN uv sync --frozen --no-dev --group qr

# 安装 Playwright Chromium（headless 扫码投屏用；与桌面端一致不装 Headless Shell）
RUN uv run --no-sync playwright install chromium --no-shell

# 数据卷：登录态数据库持久化
RUN mkdir -p /data && chmod 777 /data
VOLUME ["/data"]

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)" || exit 1

CMD ["uv", "run", "--no-sync", "python", "-m", "boot_main", "ui", "--host", "0.0.0.0", "--port", "8080"]
