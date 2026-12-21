.DEFAULT_GOAL := help
.PHONY: help setup doctor check test fix spec rule ci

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

ci: check test spec ## Everything CI runs
	pre-commit run --all-files
