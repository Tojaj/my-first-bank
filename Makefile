.DEFAULT_GOAL := help
.PHONY: help setup doctor check test docs-test browser-test guide-pictures demo-video fix messages messages-check spec rule new-adr container-smoke \
	mutation site ci

UV_RUN := cd app && uv run
# Settings need a secret key; MFB_DEBUG=1 brings one for local tools.
MANAGE := cd app && MFB_DEBUG=1 uv run python manage.py
PO := app/locale/cs/LC_MESSAGES/django.po
MO := $(PO:.po=.mo)
GETTEXT_HINT := missing gettext: sudo apt install gettext (Fedora: sudo dnf install gettext)

# Podman is preferred; Docker is used when Podman is absent.
CONTAINER ?= $(shell command -v podman >/dev/null 2>&1 && echo podman || echo docker)
# `podman compose` would hand over to docker-compose where both are installed, so use
# podman-compose directly when it is there.
COMPOSE ?= $(if $(filter podman,$(CONTAINER)),$(shell command -v podman-compose >/dev/null 2>&1 && echo podman-compose || echo podman compose),docker compose)

help: ## List targets
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | sed -E 's/:.*## /\t/'

setup: ## Install locked dependencies and git hooks, then run doctor
	cd app && uv sync --locked
	@if command -v pre-commit >/dev/null; then \
	  pre-commit install --hook-type pre-commit --hook-type commit-msg --hook-type pre-push; \
	else \
	  echo "pre-commit not installed: hooks skipped"; \
	fi
	@if command -v msgfmt >/dev/null; then $(MAKE) --no-print-directory $(MO); fi
	@$(MAKE) --no-print-directory doctor

doctor: ## Verify tools and hooks, print a fix for each failure
	@fail=0; \
	command -v uv >/dev/null || { echo "missing uv: https://docs.astral.sh/uv/getting-started/installation/"; fail=1; }; \
	uv python find 3.13 >/dev/null 2>&1 || { echo "missing python3.13: uv python install 3.13"; fail=1; }; \
	command -v msgfmt >/dev/null && command -v xgettext >/dev/null || { echo "$(GETTEXT_HINT)"; fail=1; }; \
	command -v pre-commit >/dev/null || { echo "missing pre-commit: uv tool install pre-commit"; fail=1; }; \
	for h in pre-commit commit-msg pre-push; do \
	  grep -qs pre-commit "$$(git rev-parse --git-path hooks)/$$h" || { echo "hook $$h not installed: run make setup"; fail=1; }; \
	done; \
	[ $$fail -eq 0 ] && echo "doctor: ok"; exit $$fail

$(MO): $(PO)
	@command -v msgfmt >/dev/null || { echo "$(GETTEXT_HINT)"; exit 1; }
	msgfmt --check -o $@ $<

messages: ## Update the Czech catalog from the code, then compile it
	$(MANAGE) makemessages --locale=cs --no-location --no-obsolete --ignore=tests --ignore=mutants --ignore=var
	msgfmt --check -o $(MO) $(PO)

messages-check: ## Fail if the Czech catalog is incomplete or out of date
	cd app && MFB_DEBUG=1 uv run python ../tools/check_messages.py

check: $(MO) messages-check ## Inner loop: format, lint, types, import contracts, unit tests
	$(UV_RUN) ruff format --check . ../tools
	$(UV_RUN) ruff check . ../tools
	$(UV_RUN) --group browser pyright
	$(UV_RUN) lint-imports
	$(UV_RUN) pytest tests/unit -q

test: $(MO) ## Full test suite with coverage (ARGS passed to pytest)
	$(UV_RUN) pytest $(ARGS) --cov
	$(if $(strip $(ARGS)),,$(UV_RUN) coverage report --include="domain/*" --fail-under=95)

docs-test: $(MO) ## Only the tests that read documentation (all CI runs when only *.md changed)
	$(UV_RUN) pytest -m docs -q

browser-test: $(MO) ## Check the pages in Chromium (once before: see CONTRIBUTING.md)
	$(UV_RUN) --group browser pytest tests/browser

guide-pictures: $(MO) ## Make the pictures of the parents' guides again, in docs/images/
	cd app && MFB_GUIDE_PICTURES=../docs/images uv run --group browser pytest tests/browser/test_guide_pictures.py -q

demo-video: $(MO) ## Record the video for the README and the website again, in docs/video/ (needs ffmpeg)
	cd app && MFB_DEMO_VIDEO=../docs/video uv run --group browser pytest tests/browser/test_demo_video.py -q

site: ## Build the project website into build/site/, fail on a broken link
	cd app && uv run --locked --only-group site python ../tools/build_site.py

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

mutation: ## Mutation tests of domain/ with its unit tests; survivors are listed, not failed
	rm -rf app/mutants
	$(UV_RUN) mutmut run
	$(UV_RUN) mutmut export-cicd-stats
	$(UV_RUN) mutmut results

container-smoke: ## Run compose.yaml with Podman or Docker (CONTAINER=), check /healthz and UID
	CONTAINER="$(CONTAINER)" COMPOSE="$(COMPOSE)" tools/container_smoke.sh

ci: check test browser-test spec container-smoke ## Everything CI runs
	pre-commit run --all-files
