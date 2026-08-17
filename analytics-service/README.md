# analytics-service

Detecção de anomalias e previsão de demanda com ML (scikit-learn).

- Porta: `8000`

## Rodar localmente
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```
