# Docker Compose environment management
# Run `make` or `make help` to see available targets

# Ensure bash is used for all commands (required for read -p in clean target)
SHELL := /bin/bash

.PHONY: help dev dev-up dev-down dev-logs dev-ps test test-up test-down test-logs test-ps test-build-frontend pytest prod prod-up prod-down prod-logs prod-ps prod-build prod-build-frontend prod-migrate prod-restart prod-deploy prod-sync-frontend-assets clean check-env-dev check-env-test check-env-prod

# Capture extra arguments for logs commands (e.g., `make dev-logs api`)
ARGS = $(filter-out $@,$(MAKECMDGOALS))

# Default target
help:
	@echo "Usage: make [target]"
	@echo ""
	@echo "Development (HTTP on localhost:3000):"
	@echo "  dev          Start development environment (foreground)"
	@echo "  dev-up       Start development environment (background)"
	@echo "  dev-down     Stop development environment"
	@echo "  dev-logs     Follow all logs"
	@echo "  dev-ps       Show running containers"
	@echo ""
	@echo "Test (HTTPS on test.shuushuu.com):"
	@echo "  test         Start test environment (foreground)"
	@echo "  test-up      Start test environment (background)"
	@echo "  test-down    Stop test environment"
	@echo "  test-logs    Follow all logs"
	@echo "  test-ps      Show running containers"
	@echo "  test-build-frontend     Rebuild frontend image"
	@echo ""
	@echo "Python test suite (dev-stack Postgres, one DB per xdist worker):"
	@echo "  pytest       Run the pytest suite (workers: PYTEST_WORKERS in .env, default auto)"
	@echo ""
	@echo "Production (HTTPS on e-shuushuu.net):"
	@echo "  prod         Start production environment (foreground)"
	@echo "  prod-up      Start production environment (background)"
	@echo "  prod-down    Stop production environment"
	@echo "  prod-logs    Follow all logs"
	@echo "  prod-ps      Show running containers"
	@echo "  prod-build   Build all production images"
	@echo "  prod-build-frontend  Rebuild frontend image"
	@echo "  prod-migrate Apply DB migrations (run BEFORE prod-deploy when a release has one)"
	@echo "  prod-deploy  Zero-downtime rollout of app service(s) (default: api frontend arq-worker)"
	@echo "  prod-restart Force-recreate service(s) — CAUSES DOWNTIME; use for nginx/infra"
	@echo ""
	@echo "Other:"
	@echo "  clean        Stop all and remove volumes (DESTRUCTIVE)"
	@echo ""
	@echo "Tip: Follow specific service logs with:"
	@echo "  make dev-logs api"
	@echo "  make dev-logs api arq-worker"

# Common compose commands
# One env per host: every environment reads the host's .env (docker-compose's
# default behavior). The check-env-* guards below assert the .env matches the
# stack being started, replacing the safety the old per-env filenames provided.
COMPOSE_DEV = docker compose -f docker-compose.yml -f docker-compose.override.yml
COMPOSE_TEST = docker compose -f docker-compose.yml -f docker-compose.test.yml
COMPOSE_PROD = docker compose -f docker-compose.yml -f docker-compose.prod.yml

# Zero-downtime rollout via the docker-rollout CLI plugin. Same files/env as
# COMPOSE_PROD so it acts on the identical merged config. Install once on the
# host (see docs/deployment.md); pinned to a release tag, not main, to avoid
# silently picking up upstream changes:
#   curl -fsSL https://raw.githubusercontent.com/wowu/docker-rollout/v0.13/docker-rollout \
#     -o ~/.docker/cli-plugins/docker-rollout && chmod +x ~/.docker/cli-plugins/docker-rollout
#
# --timeout 90: the new replica's healthcheck can take up to ~50s to pass
# (start_period 20s + interval 10s x 3 retries); 90 leaves headroom above that
# and self-documents the expected window (plugin default is only 60s).
#
# --wait-after-healthy 12: keep the old replica up until every nginx worker's
# DNS cache (resolver valid=10s in docker/nginx/nginx.conf, held up to ~11s)
# has refreshed to include the new one. Stopping it sooner 502s any worker
# that resolved the name just before the new replica appeared and so knows
# only the old IP — every frontend rollout did this (2026-10), because the
# frontend goes healthy in ~5s. Raise this if you raise valid=.
ROLLOUT_PROD = docker rollout --timeout 90 --wait-after-healthy 12 -f docker-compose.yml -f docker-compose.prod.yml

# App services that support zero-downtime rollout. api/frontend are stateless
# and fronted by nginx, which re-resolves their service name via Docker DNS at
# request time. arq-worker is queue-fed rather than nginx-fronted, but rolls
# just as safely: arq claims jobs atomically and cron jobs dedup via
# deterministic ids, so the transient two-replica overlap never double-runs
# anything. Override by passing service names, e.g. `make prod-deploy api`.
ROLLOUT_SERVICES = api frontend arq-worker
DEPLOY_SERVICES = $(if $(ARGS),$(ARGS),$(ROLLOUT_SERVICES))

# Development targets
dev: check-env-dev
	$(COMPOSE_DEV) up

dev-up: check-env-dev
	$(COMPOSE_DEV) up -d

dev-down: check-env-dev
	$(COMPOSE_DEV) down

dev-logs:
	$(COMPOSE_DEV) logs --tail 40 -f $(ARGS)

dev-ps:
	$(COMPOSE_DEV) ps

# Guards: with a single .env per host, the filename no longer encodes the
# environment, so assert the config matches the stack before acting on it
# (stops e.g. `make prod` on the dev box from consuming the dev .env).
# Read-only targets (down/logs/ps) stay unguarded so cleanup always works.
#
# check-env-dev is the exception on both counts. It refuses a prod or test .env
# rather than requiring a dev marker, because a dev .env may leave ENVIRONMENT
# unset (app/config.py defaults it to development). And it guards dev-down:
# dev, test and prod all share this directory's compose project name, so
# `make dev-down` on the prod host removes the live prod containers. Nothing
# legitimate runs dev-down against a production .env. Being a refusal, it fails
# open on a spelling it doesn't recognise, so it matches every form compose's
# dotenv parser accepts: leading space, `export`, spaces around `=`, quotes.
check-env-dev:
	@if grep -qsE "^[[:space:]]*(export[[:space:]]+)?ENVIRONMENT[[:space:]]*=[[:space:]]*[\"']?(production|staging)" .env; then \
		echo "ERROR: .env is not a dev config (ENVIRONMENT is production or staging) — wrong host?"; exit 1; \
	fi

check-env-test:
	@grep -q '^DOMAIN=test\.shuushuu\.com' .env || \
		{ echo "ERROR: .env is not the test config (expected DOMAIN=test.shuushuu.com) — wrong host?"; exit 1; }

check-env-prod:
	@grep -q '^NGINX_HOST=e-shuushuu\.net' .env || \
		{ echo "ERROR: .env is not the prod config (expected NGINX_HOST=e-shuushuu.net) — wrong host?"; exit 1; }

# Test targets
test: check-env-test
	$(COMPOSE_TEST) up

test-up: check-env-test
	$(COMPOSE_TEST) up -d

test-down:
	$(COMPOSE_TEST) down

test-logs:
	$(COMPOSE_TEST) logs --tail 40 -f $(ARGS)

test-ps:
	$(COMPOSE_TEST) ps

test-build-frontend: check-env-test
	$(COMPOSE_TEST) build --no-cache frontend

# xdist worker count, same .env-or-default mechanism. 'auto' takes every core,
# which is right on a machine doing nothing else; a host also running a dev
# stack (or two) wants a cap, since each worker carries its own DB connections
# and temp tables on top of whatever the stack already holds. Overshooting here
# is what invites the OOM killer, not a slow suite.
PYTEST_WORKERS ?= $(shell sed -n 's/^PYTEST_WORKERS=[[:space:]]*//p' .env 2>/dev/null | tail -1)
ifeq ($(strip $(PYTEST_WORKERS)),)
PYTEST_WORKERS := auto
endif

# Python test suite against the dev-stack Postgres (docker compose up -d
# postgres). run-tests.sh loads .env and pins DATABASE_URL and
# TEST_DATABASE_URL at the shuushuu_pytest database, so nothing reaching the
# app-level engine can touch the dev database; each xdist worker gets its own
# shuushuu_pytest_<worker> database. Keep PYTEST_WORKERS below the core count
# on a host that also serves the dev stack.
pytest:
	./run-tests.sh -n $(PYTEST_WORKERS) --dist loadgroup $(ARGS)

# Production targets
prod: check-env-prod
	$(COMPOSE_PROD) up

prod-up: check-env-prod
	$(COMPOSE_PROD) up -d

prod-down:
	$(COMPOSE_PROD) down

prod-logs:
	$(COMPOSE_PROD) logs --tail 40 -f $(ARGS)

prod-ps:
	$(COMPOSE_PROD) ps

prod-build: check-env-prod
	$(COMPOSE_PROD) build

prod-build-frontend: check-env-prod
	$(COMPOSE_PROD) build --no-cache frontend

# Apply database migrations as an explicit, gated step. Run this BEFORE
# prod-deploy when a release includes a migration. Migrations must be
# backward-compatible (expand/contract): during the rollout the old and new app
# versions briefly run against the same DB at once, so a column the old code
# still reads must not disappear yet. Defer destructive (contract) changes to a
# later release, once no old container remains.
prod-migrate: check-env-prod
	# prod-deploy rebuilds too; this build ensures the migrator runs the NEW
	# migration code even if prod-migrate is run on its own. The duplicate
	# build is a cache-cheap no-op.
	$(COMPOSE_PROD) build api
	$(COMPOSE_PROD) run --rm --no-deps api uv run --no-project alembic upgrade head

# Zero-downtime deploy: build the app image(s), then roll each service one at a
# time. docker-rollout starts a new replica, waits for its healthcheck, waits
# out nginx's DNS cache (see ROLLOUT_PROD), then drains the old one — nginx
# re-resolves the service name via Docker DNS, so no requests are dropped.
# Does NOT run migrations (see prod-migrate).
#
# arq-worker is always built, even when ARGS narrows the rollout set: skipping
# its rebuild is how the worker once kept running an image whose deps predated
# a uv.lock bump until its freshness check crash-looped it (2026-08). The
# rollout no-ops when the built image is unchanged, so this costs nothing on
# deploys that don't touch Python code.
prod-deploy: check-env-prod
	$(COMPOSE_PROD) build $(sort $(DEPLOY_SERVICES) arq-worker)
	$(if $(filter frontend,$(DEPLOY_SERVICES)),@$(MAKE) --no-print-directory prod-sync-frontend-assets)
	@for svc in $(DEPLOY_SERVICES); do \
		echo "==> Rolling out $$svc (zero-downtime)"; \
		$(ROLLOUT_PROD) $$svc || exit 1; \
	done

# Copy the built frontend image's hashed chunks into the frontend_assets volume,
# where nginx looks when a frontend replica 404s one. prod-deploy runs this
# BEFORE rolling the frontend: for the ~20s both replicas are up, nginx sends
# each request to either one, so a page from the new replica asks the old one
# for chunks it never had, and those 404s made SvelteKit's hydration show a
# "500" error page (2026-10-30).
# The volume must already exist (compose creates it with nginx); creating it
# here instead would leave compose warning that it didn't make it.
FRONTEND_ASSETS_VOLUME = frontend_assets_prod
prod-sync-frontend-assets: check-env-prod
	@docker volume inspect $(FRONTEND_ASSETS_VOLUME) >/dev/null 2>&1 || \
		{ echo "ERROR: volume $(FRONTEND_ASSETS_VOLUME) missing — recreate nginx first (make prod-restart nginx)"; exit 1; }
	$(COMPOSE_PROD) run --rm --no-deps -T \
		-v $(FRONTEND_ASSETS_VOLUME):/frontend-assets \
		-v $(CURDIR)/docker/frontend/sync-assets.sh:/sync-assets.sh:ro \
		--entrypoint sh frontend /sync-assets.sh

# Force-recreate service(s). This is the OLD deploy path and CAUSES a brief
# outage (stop-then-start with no overlap), and with no args it recreates nginx
# and everything else. Use it for nginx/config/infra changes, not app code —
# for api/frontend use prod-deploy.
prod-restart: check-env-prod
	$(COMPOSE_PROD) up -d --force-recreate $(ARGS)

# Cleanup (removes volumes - use with caution)
clean:
	@echo "This will stop containers and DELETE ALL DATA (volumes)."
	@read -p "Are you sure? [y/N] " confirm && [ "$$confirm" = "y" ] || exit 1
	$(COMPOSE_DEV) down -v 2>/dev/null || true
	$(COMPOSE_TEST) down -v 2>/dev/null || true
	$(COMPOSE_PROD) down -v 2>/dev/null || true

# Catch-all to allow passing service names as arguments (e.g., `make dev-logs api`)
%:
	@:
