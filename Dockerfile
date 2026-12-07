# 手语窗配位台 — Flask 应用镜像
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    HOST=0.0.0.0 \
    PORT=8000 \
    DATA_DIR=/app/data \
    SEED_DEMO=1

WORKDIR /app

# 先装依赖（利用层缓存）
COPY requirements.txt ./
RUN pip install --upgrade pip && pip install -r requirements.txt

# 复制应用与预置示例片（assets/sample.mp4 由 scripts/make_sample_video.py 生成）
COPY app ./app
COPY run.py ./run.py
COPY scripts ./scripts
COPY assets ./assets

# 若示例片缺失（例如仅复制了源码），用镜像内依赖现场生成
RUN python -c "from pathlib import Path; import subprocess, sys; out=Path('/app/assets/sample.mp4'); ok=out.is_file() and out.stat().st_size>=100000; sys.exit(0 if ok else subprocess.call([sys.executable,'/app/scripts/make_sample_video.py','--out',str(out)]))"

RUN mkdir -p /app/data/projects
VOLUME ["/app/data"]

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --start-period=8s --retries=6 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status==200 else 1)"

CMD ["python", "run.py"]
