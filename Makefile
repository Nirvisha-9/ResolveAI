.PHONY: up setup seed detect test lint down

up:      ## start PostgreSQL and wait until it is healthy
	docker compose up -d --wait db
setup:   ## create roles, schemas and tables
	cd backend && uv run resolveai-sim setup
seed:    ## load healthy data for both customers
	cd backend && uv run resolveai-sim seed
detect:  ## run alert checks for both customers
	cd backend && uv run resolveai detect --tenant retailco && uv run resolveai detect --tenant fleetco
test:    ## uses a separate resolveai_test database
	cd backend && uv run pytest
lint:
	cd backend && uv run ruff check . && uv run ruff format --check .
down:
	docker compose down
