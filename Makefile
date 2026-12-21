# Atalhos para Linux/macOS/WSL. No Windows (CMD), use os comandos equivalentes do README.
.PHONY: up down test integration lint migrate contracts

up:
	docker compose up -d --build

down:
	docker compose down

test:
	cd backend && python -m pytest
	cd simulator && python -m pytest
	cd analytics && python -m pytest

# Precisa de: docker compose up -d --wait postgres kafka
integration:
	cd integration && python -m pytest

lint:
	cd backend && ruff check . ../scripts && ruff format --check . ../scripts
	cd simulator && ruff check . && ruff format --check .
	cd analytics && ruff check . && ruff format --check .
	cd integration && ruff check . && ruff format --check .
	cd frontend && npm run lint

migrate:
	cd backend && alembic upgrade head

contracts:
	python scripts/export_contracts.py
