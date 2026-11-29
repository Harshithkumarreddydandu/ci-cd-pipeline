PYTHON ?= python3
.PHONY: setup test unit validate up down monitoring smoke resilience cluster render scan cloud-validate restore-drill events-smoke events-chaos
setup:
	$(PYTHON) scripts/setup_env.py
test:
	$(PYTHON) scripts/test.py
unit:
	$(PYTHON) -m unittest discover -s tests -v
validate:
	$(PYTHON) scripts/validate.py
	kubectl kustomize deploy/overlays/local > /dev/null
	kubectl kustomize deploy/overlays/staging > /dev/null
	kubectl kustomize deploy/overlays/production > /dev/null
	bash -n scripts/bootstrap.sh scripts/local-cluster.sh
up: setup
	docker compose --profile monitoring up --build -d
monitoring: up
down:
	docker compose --profile monitoring --profile quality down
smoke:
	$(PYTHON) scripts/verify_stack.py
resilience:
	$(PYTHON) scripts/verify_stack.py --resilience
cluster:
	bash scripts/local-cluster.sh
render:
	kubectl kustomize deploy/overlays/production

scan:
	$(PYTHON) scripts/scan_image.py orbit-gateway:local --service gateway
	$(PYTHON) scripts/scan_image.py orbit-catalog:local --service catalog
	$(PYTHON) scripts/scan_image.py orbit-orders:local --service orders
	$(PYTHON) scripts/scan_image.py orbit-worker:local --service worker

TF ?= terraform
cloud-validate:
	$(TF) fmt -check -recursive infra
	$(TF) -chdir=infra/terraform init -backend=false -input=false -lockfile=readonly
	$(TF) -chdir=infra/terraform validate
	$(TF) -chdir=infra/terraform test -no-color
	$(TF) -chdir=infra/bootstrap init -backend=false -input=false -lockfile=readonly
	$(TF) -chdir=infra/bootstrap validate
restore-drill:
	$(PYTHON) scripts/backup_restore.py


events-smoke:
	$(PYTHON) scripts/verify_events.py
events-chaos:
	$(PYTHON) scripts/verify_events.py --chaos
