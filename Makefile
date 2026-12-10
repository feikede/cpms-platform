# Bedienung:  make deploy SERVICE=cpms TAG=v0.1.0
SERVICE ?= cpms
TAG ?=

.PHONY: test test-unit network deploy up down logs

test:            ## alle Tests (braucht PostgreSQL, siehe docs/entwicklung.md)
	python -m pytest

test-unit:       ## nur Tests ohne Datenbank
	python -m pytest -m "not db and not e2e"

network:
	./deploy/network.sh

deploy:
	./deploy/deploy.sh $(SERVICE) $(TAG)

up:
	docker compose -f services/$(SERVICE)/compose.yml up -d

down:
	docker compose -f services/$(SERVICE)/compose.yml down

build:
	docker compose -f services/$(SERVICE)/compose.yml build

recreate:
	docker compose -f services/$(SERVICE)/compose.yml up -d --force-recreate

logs:
	docker compose -f services/$(SERVICE)/compose.yml logs -f --tail=200
