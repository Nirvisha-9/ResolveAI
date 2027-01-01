.PHONY: up setup seed index detect api test lint down

up:      ## start PostgreSQL and wait until it is healthy
	docker compose up -d --wait db
setup:   ## create roles, schemas and tables
	cd backend && uv run resolveai-sim setup
seed:    ## load healthy data for both customers
	cd backend && uv run resolveai-sim seed
index:   ## store both customers' runbooks for search
	cd backend && uv run resolveai index
detect:  ## run alert checks for both customers
	cd backend && uv run resolveai detect --tenant retailco && uv run resolveai detect --tenant fleetco
api:     ## http://127.0.0.1:8000/docs
	cd backend && uv run uvicorn --factory resolveai.api.app:create_app --host 127.0.0.1 --port 8000
test:    ## uses a separate resolveai_test database
	cd backend && uv run pytest
lint:
	cd backend && uv run ruff check . && uv run ruff format --check .
down:
	docker compose down
