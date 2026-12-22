FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY configs ./configs
COPY network_simulator ./network_simulator

RUN useradd --create-home appuser
USER appuser

ENTRYPOINT ["python", "-m", "network_simulator"]
