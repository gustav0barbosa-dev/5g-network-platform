# backend

API da plataforma: Python 3.12, FastAPI, SQLAlchemy 2 e Alembic sobre PostgreSQL 16.

## Organização

| Caminho | Papel |
|---|---|
| `app/core/` | Configuração, logging e formato único de erros |
| `app/api/` | Rotas HTTP, sem regra de negócio |
| `app/modules/<domínio>/` | Modelo, schemas e regras de cada domínio |
| `app/infrastructure/` | Banco de dados (e, na Etapa 5, mensageria) |
| `alembic/` | Migrações; única forma de alterar o banco |
| `tests/` | Testes contra um PostgreSQL real |

## Rodar localmente

Com o PostgreSQL no ar (`docker compose up -d postgres`, na raiz), dentro de `backend`:

```
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
alembic upgrade head
uvicorn app.main:app --reload
```

No Linux/macOS: `python3.12 -m venv .venv` e `source .venv/bin/activate`.
Documentação interativa: http://localhost:8000/docs

## Testes

```
python -m pytest
ruff check . ../scripts
```

Os testes usam o banco `network_intelligence_test`, criado na primeira subida do container. Para usar outro,
defina `TEST_DATABASE_URL`; o nome do banco precisa terminar em `_test`.

## Alterar o modelo de dados

1. Edite o modelo em `app/modules/...` (um modelo novo deve ser importado em `infrastructure/database/models.py`).
2. `alembic revision --autogenerate -m "descricao"` e revise o arquivo gerado.
3. `alembic upgrade head`. Um teste falha se modelo e migração divergirem.
