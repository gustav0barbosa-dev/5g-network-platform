FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY network_analytics ./network_analytics

# O volume do estado herda o dono desta pasta.
RUN useradd --create-home appuser && mkdir /state && chown appuser /state
USER appuser

ENTRYPOINT ["python", "-m", "network_analytics"]
