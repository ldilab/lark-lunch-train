FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Seoul
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY lunchtrain ./lunchtrain

# The scheduler touches this file every 15 seconds; a stuck bot stops touching it.
HEALTHCHECK --interval=60s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import os, sys, time; sys.exit(0 if time.time() - os.path.getmtime('/tmp/lunchtrain.heartbeat') < 120 else 1)"

CMD ["python", "-m", "lunchtrain"]
