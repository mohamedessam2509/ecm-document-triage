FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY ecm_triage ./ecm_triage
COPY config ./config
COPY samples ./samples

RUN mkdir -p /app/data
ENV ECM_TRIAGE_DB=/app/data/triage.db \
    ECM_TRIAGE_MODE=auto

EXPOSE 8000

CMD ["uvicorn", "ecm_triage.api:app", "--host", "0.0.0.0", "--port", "8000"]
