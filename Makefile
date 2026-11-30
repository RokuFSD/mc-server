SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c

# Operator inputs (OCIDs, Tailscale key, deploy host) live in a git-ignored
# .env beside this Makefile — copy from .env.example, fill once. Without it,
# `make plan` still prompts interactively; `make apply` refuses loudly.
-include .env

.PHONY: help check plan apply deploy ssh console login destroy

help: ## Show the available operator targets
	@echo "Available targets:"
	@grep -E '^[a-zA-Z_-]+:.*##' Makefile | sort | awk 'BEGIN {FS = ":.*##"}; {printf "  %-10s %s\n", $$1, $$2}'

check: ## Run the repository soundness gate
	@echo "==> shell syntax"
	@shopt -s globstar nullglob; for f in scripts/**/*.sh; do bash -n "$$f" || exit 1; done
	@echo "==> bootstrap"
	@python3 scripts/tests/check.py bootstrap
	@echo "==> assertions"
	@python3 scripts/tests/check.py
	@echo "==> tofu"
	@if [ -d infra ]; then \
		tofu -chdir=infra fmt -check && tofu -chdir=infra validate; \
	else \
		echo "infra/ not present; skipping OpenTofu checks"; \
	fi

plan: ## Show the OpenTofu execution plan
	@if [ ! -d infra ]; then echo "infra/ module not present; cannot plan" >&2; exit 1; fi
	@tofu -chdir=infra init -input=false
	@tofu -chdir=infra plan

apply: ## Apply OpenTofu infrastructure changes
	@if [ ! -d infra ]; then echo "infra/ module not present; cannot apply" >&2; exit 1; fi
	@bash scripts/apply-retry.sh

deploy: ## Deploy the service using scripts/deploy.sh
	@if [ ! -x scripts/deploy.sh ]; then echo "scripts/deploy.sh not present or not executable; cannot deploy" >&2; exit 1; fi
	@DEPLOY_HOST="$(DEPLOY_HOST)" DEPLOY_USER="$(DEPLOY_USER)" SERVICE="$(SERVICE)" DRY_RUN="$(DRY_RUN)" scripts/deploy.sh

ssh: ## SSH into the deployed host via scripts/deploy.sh
	@if [ ! -x scripts/deploy.sh ]; then echo "scripts/deploy.sh not present or not executable; cannot ssh" >&2; exit 1; fi
	@scripts/deploy.sh ssh

console: ## Attach to the Paper server console over the tailnet
	@if [ ! -x scripts/deploy.sh ]; then echo "scripts/deploy.sh not present or not executable; cannot open the console" >&2; exit 1; fi
	@scripts/deploy.sh console

login: ## Authenticate to OCI with a short-lived browser session (60 min)
	@command -v oci >/dev/null || { echo "oci CLI not installed: pipx install oci-cli" >&2; exit 1; }
	@oci session authenticate
	@oci iam region list --auth security_token --profile mc-session >/dev/null \
		&& echo "logged in: profile mc-session, valid up to 60 minutes"

destroy: ## Destroy OpenTofu-managed infrastructure
	@if [ ! -d infra ]; then echo "infra/ module not present; cannot destroy" >&2; exit 1; fi
	@tofu -chdir=infra destroy
