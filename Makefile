# On Windows: winget install ezwinports.make
.PHONY: setup up-core up up-light agent down reset logs deploy test test-int lint record \
        recordings replay dbt checks campaign eval dashboard demo-pr
HOURS ?= 3
SPEED ?= 5
CONFIG ?= config/campaigns/core_100.yaml
CAMPAIGN ?= core_100_v1
COMPOSE = docker compose --profile core
ALL = $(COMPOSE) --profile orchestration --profile light --profile agent --profile ui --profile console
TOOL = $(COMPOSE) --profile tools run --rm tools

setup:        ## install dependencies and create .env
	uv sync --all-groups
	uv run python -m healer init-env

up-core:      ## Redpanda, Postgres, producer, consumer
	$(COMPOSE) up -d --build
up:           ## pipeline, Airflow (localhost:8081) and dashboard (localhost:8501)
	$(ALL) stop scheduler
	$(COMPOSE) --profile orchestration --profile ui up -d --build
up-light:     ## the same with a small scheduler instead of Airflow, for 8 GB laptops
	$(ALL) stop airflow
	$(COMPOSE) --profile light --profile ui up -d --build
agent:        ## let the agent work on open incidents. Costs money
	$(COMPOSE) --profile agent up -d --build
dashboard:
	$(COMPOSE) --profile ui up -d --build
down:         ## stop everything, keep the data
	$(ALL) down
reset:        ## stop everything and DELETE the database, the topics and the workspace
	$(ALL) down -v
logs:
	$(ALL) logs -f --tail 50
deploy:       ## bring the running pipeline up to date with dbt/ and config/
	$(TOOL) deploy

record:       ## save live events to data/recordings, no broker needed
	uv run python -m healer record --hours $(HOURS)
recordings:   ## list saved recordings
	uv run python -m healer recordings
replay: export PRODUCER_MODE = replay
replay: export REPLAY_SPEED = $(SPEED)
replay:       ## feed recorded events instead of live ones
	$(COMPOSE) up -d --build
dbt:
	$(TOOL) dbt-build
checks:
	$(TOOL) checks

# A campaign needs replayed events, short schedules and no real pull requests.
campaign demo-pr: export PRODUCER_MODE = replay
campaign demo-pr: export REPLAY_SPEED = 1
campaign demo-pr: export SETTINGS_PROFILE = eval
campaign: export PR_MODE = local
demo-pr: export PR_MODE = github
campaign:     ## run the benchmark. Costs money and replaces the rows in raw
	$(ALL) stop airflow
	$(COMPOSE) --profile light --profile agent --profile ui up -d --build
	$(TOOL) campaign --config $(CONFIG)
eval:         ## score a finished campaign and write eval/results/
	$(TOOL) evaluate $(CAMPAIGN)
demo-pr:      ## one schema drift that ends in a real GitHub pull request
	$(ALL) stop airflow
	$(COMPOSE) --profile light --profile agent --profile ui up -d --build
	$(TOOL) campaign --config config/campaigns/demo_pr.yaml

test:
	uv run pytest
test-int:     ## uses its own throwaway database
	docker compose --profile test up -d --wait postgres-test
	uv run pytest -m integration
lint:
	uv run ruff check .
	uv run ruff format --check .
