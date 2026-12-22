.DEFAULT_GOAL := help
.PHONY: help setup doctor check test fix spec rule docker-smoke ci

UV_RUN := cd app && uv run

help: ## List targets
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | sed -E 's/:.*## /\t/'

setup: ## Install locked dependencies and git hooks, then run doctor
	cd app && uv sync --locked
	@if command -v pre-commit >/dev/null; then \
	  pre-commit install --hook-type pre-commit --hook-type commit-msg --hook-type pre-push; \
	else \
	  echo "pre-commit not installed: hooks skipped"; \
	fi
	@$(MAKE) --no-print-directory doctor

doctor: ## Verify tools and hooks, print a fix for each failure
	@fail=0; \
	command -v uv >/dev/null || { echo "missing uv: https://docs.astral.sh/uv/getting-started/installation/"; fail=1; }; \
	uv python find 3.13 >/dev/null 2>&1 || { echo "missing python3.13: uv python install 3.13"; fail=1; }; \
	command -v pre-commit >/dev/null || { echo "missing pre-commit: uv tool install pre-commit"; fail=1; }; \
	for h in pre-commit commit-msg pre-push; do \
	  grep -qs pre-commit "$$(git rev-parse --git-path hooks)/$$h" || { echo "hook $$h not installed: run make setup"; fail=1; }; \
	done; \
	[ $$fail -eq 0 ] && echo "doctor: ok"; exit $$fail

check: ## Inner loop: format, lint, types, import contracts, unit tests
	$(UV_RUN) ruff format --check . ../tools
	$(UV_RUN) ruff check . ../tools
	$(UV_RUN) pyright
	$(UV_RUN) lint-imports
	$(UV_RUN) pytest tests/unit -q

test: ## Full test suite with coverage (ARGS passed to pytest)
	$(UV_RUN) pytest --cov $(ARGS)

fix: ## Apply ruff format and safe lint fixes
	$(UV_RUN) ruff format . ../tools
	$(UV_RUN) ruff check --fix . ../tools

spec: ## Validate the web specification schema and fixtures, report rules without tests
	$(UV_RUN) python ../web-spec/tools/validate.py --schema ../web-spec/schema/mfb-backup.schema.json --dir ../web-spec/schema/fixtures
	$(UV_RUN) python ../tools/rule_coverage.py

rule: ## Print one spec rule: make rule ID=OPR-011
	@test -n "$(ID)" || { echo "usage: make rule ID=OPR-011 (or run tools/spec_rule.py --list)"; exit 2; }
	$(UV_RUN) python ../tools/spec_rule.py "$(ID)"

new-adr: ## Create the next numbered ADR: make new-adr TITLE="Use X for Y"
	@test -n "$(TITLE)" || { echo 'usage: make new-adr TITLE="Use X for Y"'; exit 2; }
	python3 tools/new_adr.py "$(TITLE)"

docker-smoke: ## Build the image, run it, check /healthz, UID and the healthcheck
	@set -eu; \
	name=mfb-smoke; port=18000; \
	trap 'docker stop $$name >/dev/null 2>&1 || true' EXIT; \
	docker build -f deploy/Dockerfile -t mfb:smoke .; \
	docker run -d --rm --name $$name -e MFB_SECRET_KEY=smoke-only-throwaway \
	  -e MFB_ALLOWED_HOSTS=localhost -p 127.0.0.1:$$port:8000 mfb:smoke >/dev/null; \
	for i in $$(seq 1 30); do \
	  status=$$(docker inspect -f '{{.State.Health.Status}}' $$name); \
	  [ "$$status" = healthy ] && break; sleep 2; \
	done; \
	[ "$$(docker inspect -f '{{.State.Health.Status}}' $$name)" = healthy ] \
	  || { echo "docker-smoke: container not healthy"; docker logs $$name; exit 1; }; \
	body=$$(curl -fsS -H 'Host: localhost' http://127.0.0.1:$$port/healthz); \
	[ "$$body" = ok ] || { echo "docker-smoke: /healthz returned '$$body', expected 'ok'"; exit 1; }; \
	uid=$$(docker exec $$name id -u); \
	[ "$$uid" != 0 ] || { echo "docker-smoke: process runs as root"; exit 1; }; \
	echo "docker-smoke: ok (uid $$uid)"

ci: check test spec docker-smoke ## Everything CI runs
	pre-commit run --all-files
