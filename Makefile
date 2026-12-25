.PHONY: install up down migrate api worker lint check demo evaluate

install:
	uv sync --locked --python 3.12

up:
	docker compose up --build -d --wait

down:
	docker compose down

migrate:
	uv run --locked alembic upgrade head

api:
	uv run --locked uvicorn atlasrag.main:app --no-access-log --no-proxy-headers

worker:
	uv run --locked python -m atlasrag.worker

lint:
	uv run --locked ruff check .
	uv run --locked ruff format --check .
	uv run --locked mypy src

check: lint
	uv run --locked pytest

demo:
	uv run --locked python scripts/create_demo_data.py

evaluate:
	uv run --locked python scripts/run_evaluation.py
