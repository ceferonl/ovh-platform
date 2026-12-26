set shell := ["bash", "-c"]
set dotenv-load := false

namespace := "srdp"
# Registry prefix of every image this repo builds, from srdp.toml [deploy]. The
# deploy recipes pass it to the chart as global.srdpRegistry and as the Dagster
# code location's repository, a subchart value the chart cannot template.
registry := `uv run --no-project python -c 'import sys, tomllib; sys.stdout.write(tomllib.load(open("srdp.toml", "rb"))["deploy"]["registry"])'`
# Registry of the project images (hr, srdp-oeapi-api, srdp-hr-dashboard, srdp-platform-setup), from srdp.toml [deploy]. The chart reads it as global.projectRegistry.
project_registry := `uv run --no-project python -c 'import sys, tomllib; sys.stdout.write(tomllib.load(open("srdp.toml", "rb"))["deploy"]["project_registry"])'`
# Registry of the platform images SRDP publishes, the chart's global.platformRegistry.
platform_registry := "ghcr.io/srdp-hub"
# Helm patches deployments[0] in place only when a -f file defines the list
# (values.yaml or values-prod.yaml do), otherwise the --set replaces it.
registry_args := "--set-string 'global.srdpRegistry=" + registry + "' --set-string 'dagster.dagster-user-deployments.deployments[0].image.repository=" + registry + "/cbs-example'"
# Base domain of every hostname, from srdp.toml [deploy]. Compose reads it as
# SRDP_DOMAIN. The local kind deploy passes it to the chart as global.domain
# and to the Zitadel and OAuth2-Proxy subchart values derived from it, which
# the chart cannot template. The prod recipes keep taking the domain from
# values-prod.yaml.
domain := `uv run --no-project python -c 'import sys, tomllib; sys.stdout.write(tomllib.load(open("srdp.toml", "rb"))["deploy"]["domain"])'`
# Helm patches the list items in place because values.yaml defines the lists.
# The Zitadel login config is a single string in values-local.yaml, so it is
# set as a JSON string to keep its newlines.
domain_args := "--set-string 'global.domain=" + domain + "' --set-string 'zitadel.zitadel.configmapConfig.ExternalDomain=auth." + domain + "' --set-string 'oauth2-proxy.extraArgs.cookie-domain=." + domain + "' --set-string 'oauth2-proxy.extraArgs.whitelist-domain=." + domain + "' --set-string 'oauth2-proxy.extraArgs.oidc-issuer-url=https://auth." + domain + "' --set-string 'oauth2-proxy.extraArgs.extra-jwt-issuers=https://auth." + domain + "=$(OAUTH2_PROXY_CLIENT_ID)' --set-string 'oauth2-proxy.customRequestHeaders[0]=Host:auth." + domain + "' --set-string 'oauth2-proxy.hostAliases[0].hostnames[0]=auth." + domain + "'"
local_domain_args := domain_args + " --set-json 'zitadel.login.customConfigmapConfig=\"ZITADEL_SERVICE_USER_TOKEN_FILE=\\\"/login-client/pat\\\"\\nZITADEL_API_URL=\\\"http://srdp-zitadel:8080\\\"\\nCUSTOM_REQUEST_HEADERS=\\\"Host:auth." + domain + ",X-Zitadel-Public-Host:auth." + domain + "\\\"\\n\"'"
# Every hostname the stack serves, for the mkcert certificates. The wildcard
# also covers a client project's own hostnames under the domain.
domain_hosts := '"' + domain + '" "*.' + domain + '" "auth.' + domain + '" "marimo.' + domain + '" "dagster.' + domain + '" "streamlit.' + domain + '" "marquez.' + domain + '" "api.' + domain + '" "duckdb.' + domain + '"'
# Compose files of the Beelink stack, in load order and relative to deploy/docker,
# where the docker-* recipes run. The Beelink override loads last, after the platform, HR and integration overlays.
# SRDP_STACK_PROFILE=lakehouse leaves out the integration layer, the default integratie keeps it.
beelink_profile := env("SRDP_STACK_PROFILE", "integratie")
beelink_default_files := if beelink_profile == "integratie" { "docker-compose.yml:docker-compose.override.yml:docker-compose.platform.yml:docker-compose.hr.yml:docker-compose.integration.yml:docker-compose.hr-integration.yml:docker-compose.beelink-integration.yml:docker-compose.beelink.yml" } else if beelink_profile == "lakehouse" { "docker-compose.yml:docker-compose.override.yml:docker-compose.platform.yml:docker-compose.hr.yml:docker-compose.beelink.yml" } else { error("unknown SRDP_STACK_PROFILE '" + beelink_profile + "', use integratie or lakehouse") }
# The files for the owner recipes, with the extra file that scripts/beelink_stack.py passes from the lease.
# Only the private _beelink-* recipes use this list. In a public recipe, the variable would come from the shell of the caller.
beelink_compose_files := beelink_default_files + (if env("SRDP_EXTRA_COMPOSE_FILE", "") == "" { "" } else { ":" + env("SRDP_EXTRA_COMPOSE_FILE") })
# Staged prod rollout: apps that every partial stage leaves off.
prod_apps_off := "--set dagster.enabled=false --set marimo.enabled=false --set quarto.enabled=false --set streamlit.enabled=false --set api.enabled=false --set duckdbUi.enabled=false --set marquez.enabled=false --set offsiteBackup.enabled=false --set lakekeeper.enabled=false --set lake.format=ducklake"
prod_traefik_only_args := "--set zitadel.enabled=false --set zitadel-db.enabled=false --set oauth2-proxy.enabled=false --set setup.enabled=false --set hub.enabled=false " + prod_apps_off
# Traefik, the hub page and the auth stack (Zitadel, its database, OAuth2-Proxy).
prod_auth_only_args := "--set zitadel.enabled=true --set oauth2-proxy.enabled=true " + prod_apps_off
kubeconfig := justfile_directory() + "/deploy/opentofu/ovhcloud/kubeconfig.yaml"

default: help

# List all available commands
help:
	@just --list

# ─── Local development ────────────────────────────────────────────────────────

# Build the project images (hr, srdp-oeapi-api, srdp-hr-dashboard), tagged dev, and load them into kind
kind-load-project-images: kind-up
	docker build -t {{project_registry}}/hr:dev -f projects/hr/Dockerfile .
	docker build -t {{project_registry}}/srdp-oeapi-api:dev -f projects/oeapi/Dockerfile .
	docker build -t {{project_registry}}/srdp-hr-dashboard:dev -f projects/hr/report/Dockerfile .
	kind load docker-image {{project_registry}}/hr:dev {{project_registry}}/srdp-oeapi-api:dev {{project_registry}}/srdp-hr-dashboard:dev --name srdp

# Trust mkcert's local CA (no-op once done), generate TLS certs for the local Docker Compose stack
# and render the Zitadel scrape job of the monitoring profile, which checks that certificate
docker-tls:
	mkcert -install
	mkdir -p deploy/docker/certs
	mkcert -cert-file deploy/docker/certs/selfsigned.crt -key-file deploy/docker/certs/selfsigned.key {{domain_hosts}}
	cp "$(mkcert -CAROOT)/rootCA.pem" deploy/docker/certs/mkcert-root-ca.pem
	sed 's/@SRDP_DOMAIN@/{{domain}}/' config/prometheus/zitadel.yml.in > deploy/docker/certs/prometheus-zitadel.yml

# Create (or reuse) the local kind cluster
kind-up:
	kind get clusters 2>/dev/null | grep -qx srdp || kind create cluster --config deploy/kubernetes/kind-config.yaml
	kubectl config use-context kind-srdp

# Delete the local kind cluster
kind-down:
	kind delete cluster --name srdp

# Log in to dhi.io, the Docker Hardened Images registry. Building the SRDP images from source needs it.
dhi-login:
	docker login dhi.io

# Build all images, tagged dev, and load them into kind
kind-load-images: kind-up
	docker build -t {{project_registry}}/srdp-platform-setup:dev -f deploy/docker/srdp-setup.Dockerfile .
	docker build -t {{platform_registry}}/dagster-webserver:dev -f deploy/docker/dagster-webserver.Dockerfile .
	docker build -t {{platform_registry}}/duckdb-ui:dev --build-arg DUCKDB_EXTENSIONS="${DUCKDB_EXTENSIONS:-}" -f services/duckdb-ui/Dockerfile .
	docker build -t {{project_registry}}/platform-hub:dev -f services/hub/Dockerfile .
	docker build -t {{registry}}/marimo:dev -f projects/cbs-example/notebooks/Dockerfile .
	docker build -t {{registry}}/cbs-example:dev -f projects/cbs-example/Dockerfile .
	docker build -t {{registry}}/srdp-api:dev -f projects/cbs-example/api/Dockerfile .
	docker build -t {{registry}}/streamlit:dev -f projects/cbs-example/streamlit/Dockerfile .
	kind load docker-image \
		{{project_registry}}/srdp-platform-setup:dev \
		{{platform_registry}}/dagster-webserver:dev \
		{{platform_registry}}/duckdb-ui:dev \
		{{project_registry}}/platform-hub:dev \
		{{registry}}/marimo:dev \
		{{registry}}/cbs-example:dev \
		{{registry}}/srdp-api:dev \
		{{registry}}/streamlit:dev \
		--name srdp

# Trust mkcert's local CA (no-op once done) and generate TLS certs for the kind stack
local-tls: kind-up
	mkcert -install
	mkdir -p deploy/kubernetes/certs
	mkcert -cert-file deploy/kubernetes/certs/selfsigned.crt -key-file deploy/kubernetes/certs/selfsigned.key {{domain_hosts}}
	kubectl create namespace {{namespace}} --dry-run=client -o yaml | kubectl apply -f -
	kubectl create secret tls custom-ingress-cert --namespace {{namespace}} --key deploy/kubernetes/certs/selfsigned.key --cert deploy/kubernetes/certs/selfsigned.crt --dry-run=client -o yaml | kubectl apply -f -

# Attempts of `helm dependency build` in chart-deps, and the seconds before the
# next attempt, times the attempt number. Docker Hub can refuse an anonymous pull
# of the Bitnami subchart for a while with a 403 or 429.
chart_deps_attempts := "3"
chart_deps_retry_delay := "20"

# Fetch the subcharts pinned in Chart.lock into srdp-chart/charts/
chart-deps:
	cd deploy/kubernetes/srdp-chart && \
		awk '$2 == "name:" {name = $3} $1 == "repository:" {print name, $2}' Chart.yaml | \
		while read -r name url; do helm repo add --force-update "srdp-$name" "$url" >/dev/null; done && \
		for attempt in $(seq 1 {{chart_deps_attempts}}); do \
			helm dependency build && exit 0; \
			if [ "$attempt" -lt {{chart_deps_attempts}} ]; then \
				echo "helm dependency build failed, attempt $attempt of {{chart_deps_attempts}}" >&2; \
				sleep $((attempt * {{chart_deps_retry_delay}})); \
			fi; \
		done; \
		exit 1

# Fetch the upstream charts of OpenMetadata, for tests/deploy. The versions are those of the HelmReleases.
openmetadata-charts:
	#!/usr/bin/env bash
	set -euo pipefail
	retry() {
		for attempt in $(seq 1 {{chart_deps_attempts}}); do
			"$@" && return 0
			if [ "$attempt" -lt {{chart_deps_attempts}} ]; then
				echo "helm pull failed, attempt $attempt of {{chart_deps_attempts}}" >&2
				sleep $((attempt * {{chart_deps_retry_delay}}))
			fi
		done
		return 1
	}
	# helm pull does not make the destination directory.
	mkdir -p deploy/gitops/openmetadata/charts
	retry helm pull openmetadata --repo https://helm.open-metadata.org --version 2.1.2 --destination deploy/gitops/openmetadata/charts
	retry helm pull opensearch --repo https://opensearch-project.github.io/helm-charts --version 3.4.0 --destination deploy/gitops/openmetadata/charts

# Generate the credentials of the kind stack as Secrets, once. Existing values stay.
local-secrets: kind-up
	kubectl create namespace {{namespace}} --dry-run=client -o yaml | kubectl apply -f -
	uv run --no-project python src/srdp/setup/local_secrets.py kind {{namespace}}

# Create or update the oauth2-proxy app in the kind Zitadel and store its client. srdp-setup takes this over in #60.
local-oidc:
	kubectl config use-context kind-srdp
	SSL_CERT_FILE="$(mkcert -CAROOT)/rootCA.pem" uv run --no-project python src/srdp/setup/local_secrets.py oidc-kind {{namespace}} '{{domain}}'

# Give the API the mkcert CA, then set the demo project, roles and service accounts in the kind Zitadel and the project ID ConfigMap
local-demo-accounts secrets_dir="~/.config/platform":
	kubectl config use-context kind-srdp
	kubectl create configmap srdp-oeapi-ca --namespace {{namespace}} --from-file=ca.pem="$(mkcert -CAROOT)/rootCA.pem" --dry-run=client -o yaml | kubectl apply -f -
	SSL_CERT_FILE="$(mkcert -CAROOT)/rootCA.pem" uv run --no-project python src/srdp/setup/local_secrets.py demo-accounts-kind {{namespace}} '{{domain}}' '{{secrets_dir}}'

# Deploy the full stack plus the platform and HR layers (OEAPI, HR source, code location hr, HR dashboard) to local kind
local-deploy-platform: kind-load-project-images
	just local-deploy -f srdp-chart/values-platform.yaml -f srdp-chart/values-hr.yaml -f srdp-chart/values-local-platform.yaml -f srdp-chart/values-local-hr.yaml
	just local-demo-accounts

# Print the generated password of the Zitadel admin in the kind stack
local-admin-password:
	@kubectl config use-context kind-srdp >/dev/null
	@kubectl get secret srdp-zitadel --namespace {{namespace}} --output jsonpath='{.data.admin-password}' | base64 -d; echo

# Apply the CRDs of the subcharts, because helm upgrade never changes a CRD that exists.
_traefik-crds chart='deploy/kubernetes/srdp-chart':
	helm show crds {{quote(chart)}} | kubectl apply --server-side --force-conflicts -f -

# Deploy the full stack to local kind via Helm (extra args go to helm, e.g. -f srdp-chart/values-local-s3.yaml)
local-deploy *args: kind-load-images chart-deps local-tls local-secrets
	just _traefik-crds
	cd deploy/kubernetes && helm upgrade --install srdp srdp-chart --namespace {{namespace}} --create-namespace -f srdp-chart/values.yaml -f srdp-chart/values-local.yaml {{registry_args}} {{local_domain_args}} {{args}}
	@echo "Reading Traefik's assigned ClusterIP to wire it into oauth2-proxy's hostAliases..."
	@TRAEFIK_IP=$(kubectl get svc srdp-traefik -n {{namespace}} -o jsonpath='{.spec.clusterIP}'); \
	echo "Traefik ClusterIP: $TRAEFIK_IP"; \
	cd deploy/kubernetes && helm upgrade srdp srdp-chart --namespace {{namespace}} -f srdp-chart/values.yaml -f srdp-chart/values-local.yaml {{registry_args}} {{local_domain_args}} {{args}} --set-string "oauth2-proxy.hostAliases[0].ip=$TRAEFIK_IP"
	just local-oidc

# Uninstall the local Helm release and its PVCs
local-delete:
	kubectl config use-context kind-srdp
	helm uninstall srdp -n {{namespace}} || true
	# Dagster run Jobs are created by the run launcher, not by Helm, and their
	# pods keep the ducklake-data PVC in Terminating until they are gone. The
	# srdp-setup hook Job also outlives helm uninstall (no hook-succeeded).
	kubectl delete jobs --all -n {{namespace}} || true
	kubectl delete pvc --all -n {{namespace}} || true

# Generate the empty credentials in deploy/docker/.env, once. Values you set stay.
docker-secrets:
	uv run --no-project python src/srdp/setup/local_secrets.py compose deploy/docker/.env deploy/docker/.env.example
	mkdir -p -m 700 deploy/zitadel-admin

# Start the Docker Compose stack (local dev). Attached by default; pass -d to detach.
# Builds from source and tags the platform and project images dev, whatever SRDP_VERSION says.
docker-up *args: docker-tls docker-secrets
	cd deploy/docker && SRDP_UID=$(id -u) SRDP_GID=$(id -g) SRDP_DOMAIN='{{domain}}' SRDP_REGISTRY='{{registry}}' SRDP_VERSION=dev SRDP_DEV_PASSWORD_CHANGE_REQUIRED=false docker compose up --build {{args}}

# Start the Docker Compose stack with the published images of a release, e.g. `just docker-up-release 0.4.0 -d`.
# The project images come from [deploy] registry in srdp.toml, at the same version.
docker-up-release version *args: docker-tls docker-secrets
	cd deploy/docker && SRDP_DOMAIN='{{domain}}' SRDP_REGISTRY='{{registry}}' SRDP_VERSION='{{version}}' docker compose pull
	cd deploy/docker && SRDP_UID=$(id -u) SRDP_GID=$(id -g) SRDP_DOMAIN='{{domain}}' SRDP_REGISTRY='{{registry}}' SRDP_VERSION='{{version}}' docker compose up {{args}}

# Create or update the oauth2-proxy app in the Compose Zitadel and recreate oauth2-proxy. srdp-setup takes this over in #60.
docker-oidc:
	SSL_CERT_FILE="$(mkcert -CAROOT)/rootCA.pem" uv run --no-project python src/srdp/setup/local_secrets.py oidc-compose deploy/docker/.env '{{domain}}'
	cd deploy/docker && SRDP_DOMAIN='{{domain}}' docker compose up -d --no-deps oauth2-proxy

# Create the project and the service accounts of Lakekeeper in the Compose Zitadel and store them in .env.
# When Lakekeeper runs, start srdp-setup, Lakekeeper, lakekeeper-init and the clients of the lake again with them.
docker-lakekeeper: && _lakekeeper-restart
	SSL_CERT_FILE="$(mkcert -CAROOT)/rootCA.pem" uv run --no-project python src/srdp/setup/local_secrets.py lakekeeper-compose deploy/docker/.env '{{domain}}'

# The files and the image tag come from the running stack, so the clients keep their overlays and version.
_lakekeeper-restart:
	#!/usr/bin/env bash
	set -euo pipefail
	id=$(docker ps -aq --filter label=com.docker.compose.project=srdp --filter label=com.docker.compose.service=lakekeeper)
	if [ -z "$id" ]; then echo "Lakekeeper does not run, so nothing restarts."; exit 0; fi
	files=$(docker inspect --format '{{{{index .Config.Labels "com.docker.compose.project.config_files"}}' "$id")
	image=$(docker inspect --format '{{{{.Config.Image}}' srdp-setup)
	export COMPOSE_FILE="${COMPOSE_FILE:-${files//,/:}}" SRDP_VERSION="${image##*:}" SRDP_REGISTRY='{{registry}}'
	export SRDP_UID="$(id -u)" SRDP_GID="$(id -g)" SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}'
	cd deploy/docker
	services=$(docker compose config --services)
	if ! grep -qx lakekeeper <<< "$services"; then echo "The profile iceberg is off, so nothing restarts."; exit 0; fi
	clients=$(docker compose config --format json | uv run --no-project python -c 'import json, sys; services = json.load(sys.stdin)["services"]; print(*sorted(n for n, s in services.items() if "ICEBERG_CATALOG_URL" in (env := s.get("environment") or {}) and env.get("LAKE_FORMAT") == "iceberg"))')
	run_once() {
		docker compose up -d --no-deps --no-build "$1" && [ "$(docker wait "$(docker compose ps -aq "$1")")" = 0 ] && return
		docker compose logs --tail 20 "$1" >&2
		return 1
	}
	# srdp-setup refuses settings that make Lakekeeper unsafe, so it goes first.
	if ! run_once srdp-setup; then echo "srdp-setup failed, so Lakekeeper did not restart." >&2; exit 1; fi
	docker compose up -d --no-deps --no-build --wait lakekeeper
	if ! run_once lakekeeper-init; then docker compose stop lakekeeper; echo "lakekeeper-init failed, so Lakekeeper stopped and the clients did not restart." >&2; exit 1; fi
	if [ -z "$clients" ]; then echo "No service runs on LAKE_FORMAT=iceberg, so no client restarts."; exit 0; fi
	docker compose up -d --no-deps --no-build $clients

# Stop the Docker Compose stack
docker-down:
	cd deploy/docker && SRDP_DOMAIN='{{domain}}' docker compose down

# SPDX-License-Identifier: MPL-2.0 (platform recipes)
# Explicit -f files make Compose ignore COMPOSE_FILE, so a local extra file goes in this variable.
platform_compose := "docker compose -f docker-compose.yml -f docker-compose.override.yml -f docker-compose.platform.yml -f docker-compose.hr.yml"
# Login V2 picks http for a public host with "localhost" in it, see config/traefik/dynamic/login.yml.
login_public_host := "auth." + uppercase(domain)

# Refuse to run when the shared Beelink stack has an owner clone on this host.
_refuse-stack-owner:
	owner={{quote(stack_owner)}}; if [ -d "$owner" ]; then echo "The stack owner '$owner' exists, so the Compose stack belongs to the shared Beelink stack. Use 'just beelink-up' and see docs/demo/beelink-runbook.md." >&2; exit 1; fi

# Start the Compose stack with the platform and HR overlays. Pass -d to detach.
platform-up *args: _refuse-stack-owner docker-tls docker-secrets
	cd deploy/docker && SRDP_UID=$(id -u) SRDP_GID=$(id -g) SRDP_DOMAIN='{{domain}}' SRDP_REGISTRY='{{registry}}' SRDP_VERSION=dev SRDP_DEV_PASSWORD_CHANGE_REQUIRED=false SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' {{platform_compose}} up --build {{args}}

# Stop the platform stack, including the services only the overlays define.
platform-down: _refuse-stack-owner
	cd deploy/docker && SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' {{platform_compose}} down --remove-orphans

# Pad D adds Gravitee APIM in front of the OEAPI router, see docs/demo/api-gateway.md,
# and real CDC from the HR source with Debezium and Kafka Connect.
integration_compose := platform_compose + " -f docker-compose.integration.yml -f docker-compose.hr-integration.yml"

# Start the platform stack with the integration overlays (pad D). Pass -d to detach.
integration-up *args: _refuse-stack-owner docker-tls docker-secrets
	cd deploy/docker && SRDP_UID=$(id -u) SRDP_GID=$(id -g) SRDP_DOMAIN='{{domain}}' SRDP_REGISTRY='{{registry}}' SRDP_VERSION=dev SRDP_DEV_PASSWORD_CHANGE_REQUIRED=false SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' {{integration_compose}} up --build {{args}}

# Stop the platform stack with the integration overlays.
integration-down: _refuse-stack-owner
	cd deploy/docker && SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' {{integration_compose}} down --remove-orphans

# Send one SOAP case to camel with the soap-stub: valid, xsd-invalid, tampered, untrusted, unsigned, body-not-signed, expired, resend or doctype. The exit code is the one of the sender.
soap-send case:
	case {{quote(case)}} in valid|xsd-invalid|tampered|untrusted|unsigned|body-not-signed|expired|resend|doctype) ;; *) echo "Unknown case '"{{quote(case)}}"'. Use valid, xsd-invalid, tampered, untrusted, unsigned, body-not-signed, expired, resend or doctype." >&2; exit 2;; esac && cd deploy/docker && SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' DOCKER_BUILDKIT=0 COMPOSE_BAKE=false {{integration_compose}} run --build --rm --no-deps soap-stub send {{quote(case)}}

# Read the event topic and the dead-letter topic of camel as admin: follow them, or dump both from the start.
# The client config is built in the kafka container from its own JAAS setting, so the password stays there.
hr-contract-events mode='follow':
	case {{quote(mode)}} in follow|dump) ;; *) echo "Unknown mode '"{{quote(mode)}}"'. Use follow or dump." >&2; exit 2;; esac && cd deploy/docker && SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' {{integration_compose}} exec -T kafka bash -c 'set -eu; conf=/tmp/soap-events.properties; trap "rm -f $conf" EXIT; umask 077; jaas="${KAFKA_LISTENER_NAME_INTERNAL_PLAIN_SASL_JAAS_CONFIG%% user_*};"; printf "security.protocol=SASL_PLAINTEXT\nsasl.mechanism=PLAIN\nsasl.jaas.config=%s\n" "$jaas" > "$conf"; consume=/opt/kafka/bin/kafka-console-consumer.sh; if [ "$1" = dump ]; then eol=$(printf "|EOR|\n_"); rc=0; for topic in srdp.hr.contract.changed srdp.hr.contract.changed.dlt; do echo "== $topic"; "$consume" --bootstrap-server kafka:9092 --command-config "$conf" --topic "$topic" --from-beginning --timeout-ms 10000 --formatter-property print.headers=true --formatter-property headers.separator="|#|" --formatter-property key.separator="|K|" --formatter-property line.separator="${eol%_}" || rc=$?; done; exit "$rc"; else "$consume" --bootstrap-server kafka:9092 --command-config "$conf" --include "srdp[.]hr[.]contract[.]changed([.]dlt)?" --formatter-property print.headers=true --formatter-property print.topic=true; fi' bash {{quote(mode)}}

# Stop or start uc3-camel or uc3-sftp-receiver, to show a delivery with a stopped receiver.
uc3 action service:
	#!/usr/bin/env bash
	set -euo pipefail
	action={{quote(action)}}
	service={{quote(service)}}
	case "$action $service" in
		"stop uc3-camel"|"start uc3-camel"|"stop uc3-sftp-receiver"|"start uc3-sftp-receiver") ;;
		*) echo "uc3: use stop or start on uc3-camel or uc3-sftp-receiver" >&2; exit 2 ;;
	esac
	cd deploy/docker
	if [ -n "${COMPOSE_FILE:-}" ]; then compose="docker compose"; else compose="{{integration_compose}}"; fi
	SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' $compose "$action" "$service"

# Replay the UC3 deliveries with uc3-camel stopped, then start uc3-camel again. The mode halt-after-write kills the replay after the write.
# The exit code is the one of the replay run, also 137 after a halt.
# Exit code 0 prints only the log lines of the UC3 routes and classes. Another exit code prints the full log on stderr.
uc3-replay mode='':
	#!/usr/bin/env bash
	set -euo pipefail
	mode={{quote(mode)}}
	case "$mode" in
		""|halt-after-write) ;;
		*) echo "uc3-replay: unknown mode '$mode'. Use halt-after-write or no mode." >&2; exit 2 ;;
	esac
	cd deploy/docker
	if [ -n "${COMPOSE_FILE:-}" ]; then compose="docker compose"; else compose="{{integration_compose}}"; fi
	export SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}'
	log=$(mktemp)
	trap 'rm -f "$log"' EXIT
	$compose stop uc3-camel
	rc=0
	DOCKER_BUILDKIT=0 COMPOSE_BAKE=false $compose --profile uc3-replay run --build --rm --no-deps --name srdp-uc3-replay {{ if mode == "halt-after-write" { "-e UC3_HALT_AFTER_WRITE=true" } else { "" } }} uc3-replay >"$log" 2>&1 || rc=$?
	$compose start uc3-camel
	if [ "$rc" -ne 0 ]; then
		cat "$log" >&2
		echo "uc3-replay: the replay ended with exit code $rc, the full log is above." >&2
	else
		sed -nE 's/^.*\] (INFO|WARN|ERROR) (uc3-[a-z-]+|org\.example\.integration\.uc3\.[A-Za-z]+) - /\1 \2 - /p' "$log"
		echo "uc3-replay: the replay ended with exit code 0."
	fi
	exit "$rc"

# Turn the UC3 schedule of Dagster on or off.
uc3-schedule state:
	#!/usr/bin/env bash
	set -euo pipefail
	state={{quote(state)}}
	case "$state" in
		on|off) ;;
		*) echo "uc3-schedule: use on or off" >&2; exit 2 ;;
	esac
	cd deploy/docker
	if [ -n "${COMPOSE_FILE:-}" ]; then compose="docker compose"; else compose="{{integration_compose}}"; fi
	SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' $compose exec -T dagster-code-hr python -m etl.cli schedule "$state"

# Run the UC3 chain once in Dagster.
uc3-chain:
	#!/usr/bin/env bash
	set -euo pipefail
	cd deploy/docker
	if [ -n "${COMPOSE_FILE:-}" ]; then compose="docker compose"; else compose="{{integration_compose}}"; fi
	SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' $compose exec -T dagster-code-hr python -m etl.cli chain

# Dump the headers of the UC3 dead-letter topic as admin, one line per message.
# The client config is built in the kafka container from its own JAAS setting, so the password stays there.
uc3-dlt:
	#!/usr/bin/env bash
	set -euo pipefail
	cd deploy/docker
	if [ -n "${COMPOSE_FILE:-}" ]; then compose="docker compose"; else compose="{{integration_compose}}"; fi
	SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' $compose exec -T kafka bash -c 'set -eu; conf=/tmp/uc3-dlt.properties; trap "rm -f $conf" EXIT; umask 077; jaas="${KAFKA_LISTENER_NAME_INTERNAL_PLAIN_SASL_JAAS_CONFIG%% user_*};"; printf "security.protocol=SASL_PLAINTEXT\nsasl.mechanism=PLAIN\nsasl.jaas.config=%s\n" "$jaas" > "$conf"; /opt/kafka/bin/kafka-console-consumer.sh --bootstrap-server kafka:9092 --command-config "$conf" --topic srdp.uc3.dlt --from-beginning --timeout-ms 10000 --formatter-property print.headers=true --formatter-property print.value=false --formatter-property headers.separator="|#|"'

# List the CSV files in the SFTP receiver, or show one file by name.
uc3-files name='':
	#!/usr/bin/env bash
	set -euo pipefail
	name={{quote(name)}}
	if [ -n "$name" ] && ! [[ "$name" =~ ^hr-medewerkers-[0-9a-f-]+\.csv$ ]]; then
		echo "uc3-files: unknown file name '$name'" >&2
		exit 2
	fi
	cd deploy/docker
	if [ -n "${COMPOSE_FILE:-}" ]; then compose="docker compose"; else compose="{{integration_compose}}"; fi
	export SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}'
	if [ -z "$name" ]; then
		$compose exec -T uc3-sftp-receiver ls -1 /srv/sftp/upload/hr
	else
		$compose exec -T uc3-sftp-receiver cat "/srv/sftp/upload/hr/$name"
	fi

# Empty the UC3 delivery state and the idempotent repository of Camel.
uc3-reset:
	#!/usr/bin/env bash
	set -euo pipefail
	cd deploy/docker
	if [ -n "${COMPOSE_FILE:-}" ]; then compose="docker compose"; else compose="{{integration_compose}}"; fi
	SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' $compose exec -T postgres psql -U postgres -d uc3 -v ON_ERROR_STOP=1 -c "TRUNCATE uc3_watermark, uc3_delivery; DELETE FROM camel_messageprocessed WHERE processorname = 'uc3-hr-csv-delivery'"

# Check the UC3 deliveries. Pass no argument, or deliveries <ce_id> for the deliveries of one dataset version.
check-uc3 *args:
	#!/usr/bin/env bash
	set -euo pipefail
	args={{quote(args)}}
	if [ -n "$args" ] && ! [[ "$args" =~ ^deliveries\ [0-9a-f-]+:gold/hr_employee$ ]]; then
		echo "check-uc3: use no argument or deliveries <ce_id>" >&2
		exit 2
	fi
	parts=()
	if [ -n "$args" ]; then read -r -a parts <<< "$args"; fi
	cd deploy/docker
	if [ -n "${COMPOSE_FILE:-}" ]; then compose="docker compose"; else compose="{{integration_compose}}"; fi
	SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' $compose exec -T dagster-code-hr python -m etl.cli check-uc3 ${parts[@]+"${parts[@]}"}

# Drop the replication slot of Debezium, if it exists. Run it before a rollout without wal_level=logical, see docs/demo/beelink-runbook.md.
hr-cdc-drop-slot:
	cd deploy/docker && SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' {{platform_compose}} exec -T hr-source psql -U hr -d hr -v ON_ERROR_STOP=1 -c "SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name = 'hr_cdc'"

# Run a seed command in the hr code location: reset, init, mutate-fte, inject-bad, fix-bad, cdc-demo, cdc-update, cdc-delete or cdc-reset.
hr-seed command:
	cd deploy/docker && SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' {{platform_compose}} exec dagster-code-hr python -m seed {{quote(command)}}

# Check that the daemon started a scheduled chain run and that the run-status sensor fired.
check-orchestration:
	cd deploy/docker && SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' {{platform_compose}} exec dagster-code-hr python -m etl.cli check-orchestration

# Check that every hr asset is a job and a dataset in Marquez.
check-lineage:
	cd deploy/docker && SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' {{platform_compose}} exec dagster-code-hr python -m etl.cli check-lineage

# Follow the log of the gold event listener.
events:
	docker logs --follow srdp-gold-event-listener

# Stop or start kafka or the gold event listener, to show that the sensor does not depend on the listener.
kafka action service:
	#!/usr/bin/env bash
	set -euo pipefail
	action={{quote(action)}}
	service={{quote(service)}}
	case "$action $service" in
		"stop kafka"|"start kafka"|"stop gold-event-listener"|"start gold-event-listener") ;;
		*) echo "kafka: use stop or start on kafka or gold-event-listener" >&2; exit 2 ;;
	esac
	cd deploy/docker && SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' {{integration_compose}} "$action" "$service"

# Compose only: check that subscriber cannot publish and that a foreign group and a wrong password are refused.
check-kafka-access:
	cd deploy/docker && SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' {{integration_compose}} exec -T gold-event-listener python -m srdp.events.access_check

# Run the demo script twice against the pad A or pad D stack: steps 0 to 5 on both, step 6 (CDC) on pad D only. It wipes the demo data, see docs/demo/beelink-runbook.md.
platform-demo:
	for run in 1 2; do echo "Demo run $run of 2"; SRDP_DOMAIN='{{domain}}' uv run --extra api --extra ducklake --extra platform --extra openlineage env SSL_CERT_FILE="$(mkcert -CAROOT)/rootCA.pem" pytest e2e/test_demo.py -x -vv --tb=short || exit 1; done

# Run the cloud-run test set against a domain, see docs/demo/testset-cloudrun.md. It wipes the demo data.
# profile is lakehouse or integratie, target compose or kubernetes. An empty ca keeps the system trust store.
# Only Python gets the CA, so that uv keeps the system trust store for PyPI.
testset domain profile target="compose" ca="":
	#!/usr/bin/env bash
	set -euo pipefail
	domain={{quote(domain)}}
	profile={{quote(profile)}}
	target={{quote(target)}}
	ca={{quote(ca)}}
	case "$profile" in
	  lakehouse) marker=(-m "not integration") ;;
	  integratie) marker=() ;;
	  *) echo "unknown profile '$profile', use lakehouse or integratie" >&2; exit 2 ;;
	esac
	case "$target" in
	  compose|kubernetes) ;;
	  *) echo "unknown target '$target', use compose or kubernetes" >&2; exit 2 ;;
	esac
	if [ -n "$ca" ] && [ ! -f "$ca" ]; then echo "ca file '$ca' not found" >&2; exit 2; fi
	unset SSL_CERT_FILE
	SRDP_DOMAIN="$domain" SRDP_TESTSET_TARGET="$target" TESTSET_CA_FILE="$ca" uv run --extra api --extra ducklake --extra platform --extra openlineage sh -c 'if [ -n "$TESTSET_CA_FILE" ]; then export SSL_CERT_FILE="$TESTSET_CA_FILE"; fi; exec pytest e2e/test_demo.py e2e/test_cloudrun.py -x -vv --tb=short "$@"' sh ${marker[@]+"${marker[@]}"}
	if [ "$profile" = integratie ]; then
	  if [ "$target" = compose ]; then
	    {{just_executable()}} --justfile {{quote(justfile())}} --set domain "$domain" soap-send valid
	  else
	    echo "NOT RUN: SOAP case valid, the recipe of the environment sends it" >&2
	  fi
	fi

# Create the Zitadel user demo-viewer for demo-record, without admin rights. Run it through beelink-run.
# Only Python gets the stack CA, so that uv keeps the system trust store for PyPI.
demo-record-viewer:
	PYTHONPATH=projects/hr/src:e2e uv run env SSL_CERT_FILE="$(mkcert -CAROOT)/rootCA.pem" SRDP_DOMAIN='{{domain}}' python e2e/record_viewer.py

# Record the chain from source change to gateway answer (<= 180 s). It wipes the demo data. Run it through beelink-run, see docs/demo/opname.md.
# Only Python gets the stack CA, so that uv and the Chromium download keep the system trust store.
demo-record:
	SRDP_DOMAIN='{{domain}}' PYTHONPATH=projects/hr/src:e2e uv run --group recording --extra api --extra ducklake --extra platform --extra openlineage sh -c 'playwright install chromium && SSL_CERT_FILE="$(mkcert -CAROOT)/rootCA.pem" python e2e/record.py'

# Film the whole chain as video 1, with a failed delivery and its recovery (<= 360 s). It wipes the demo data and stops the SFTP receiver for some minutes. Run it through beelink-run.
# Only Python gets the stack CA, so that uv and the Chromium download keep the system trust store.
demo-record-full:
	SRDP_DOMAIN='{{domain}}' PYTHONPATH=projects/hr/src:e2e uv run --group recording --extra api --extra ducklake --extra platform --extra openlineage sh -c 'playwright install chromium && export SSL_CERT_FILE="$(mkcert -CAROOT)/rootCA.pem" && exec python e2e/record_full.py'

# Log in as demo-user through the Microsoft button, check hr-reader in the token and GET /catalog/tables. Run it through beelink-run, see docs/reference/zitadel-entra.md.
# The env is beelink (default, mkcert CA), dev, stage or prod. A pad C env uses <env>.hhs.<padc_zone> and sets no CA, so Python trusts the system store.
# Only Python gets the stack CA, so that uv and the Chromium download keep the system trust store.
entra-check env="beelink":
	#!/usr/bin/env bash
	set -euo pipefail
	env={{quote(env)}}
	case "$env" in
	  beelink) domain={{quote(domain)}}; ca="$(mkcert -CAROOT)/rootCA.pem" ;;
	  dev|stage|prod) domain="$env.hhs.{{padc_zone}}"; ca="" ;;
	  *) echo "unknown env '$env', use beelink, dev, stage or prod" >&2; exit 1 ;;
	esac
	unset SSL_CERT_FILE
	SRDP_DOMAIN="$domain" ENTRA_CHECK_CA_FILE="$ca" PYTHONPATH=projects/hr/src:e2e uv run --group recording --extra api --extra ducklake --extra platform --extra openlineage sh -c 'playwright install chromium && if [ -n "$ENTRA_CHECK_CA_FILE" ]; then export SSL_CERT_FILE="$ENTRA_CHECK_CA_FILE"; fi && exec python e2e/entra_check.py'

# Film the platform on dev, the only env that the subtitles fit, as video 2: Entra login, HR chain, API and operator access over the mesh.
# The mesh session starts after the installs, because its key lives 10 minutes. The host needs the hub access of padc-mesh-probe.
demo-record-platform env="dev":
	#!/usr/bin/env bash
	set -euo pipefail
	env={{quote(env)}}
	[ "$env" = dev ] || { echo "cannot film env '$env', use dev" >&2; exit 2; }
	unset SSL_CERT_FILE
	export SRDP_DOMAIN="$env.hhs.{{padc_zone}}" SRDP_RECORD_ENV="$env" PYTHONPATH=projects/hr/src:e2e
	extras=(--group recording --extra api --extra ducklake --extra platform --extra openlineage)
	uv run "${extras[@]}" playwright install chromium
	exec scripts/padc-mesh-session.sh "$env" uv run --no-sync "${extras[@]}" python e2e/record_platform.py

# Film one stage of a change on dev as video 3: before, plan, apply, merge or after, and then finish.
# Give the number of the pull request as second argument, except for before and finish. Give retake as third argument to film a stage again, so a retake of before is `just demo-record-change before "" retake`.
# The recorder only reads, so open, apply and merge the pull request yourself, as docs/demo/videos.md describes.
demo-record-change stage pr="" retake="":
	#!/usr/bin/env bash
	set -euo pipefail
	stage={{quote(stage)}}
	pr={{quote(pr)}}
	retake={{quote(retake)}}
	case "$stage" in
	  before|finish) numbers='^([1-9][0-9]*)?$' ;;
	  *) numbers='^[1-9][0-9]*$' ;;
	esac
	[[ "$pr" =~ $numbers ]] || { echo "'$pr' is no number of a pull request, use: just demo-record-change <stage> <pr> [retake]" >&2; exit 2; }
	unset SSL_CERT_FILE
	export SRDP_PR="$pr" PYTHONPATH=projects/hr/src:e2e
	extras=(--group recording --extra api --extra ducklake --extra platform --extra openlineage)
	uv run "${extras[@]}" playwright install chromium
	exec uv run --no-sync "${extras[@]}" python e2e/record_change.py "$stage" ${retake:+"$retake"}

# Film one stage of a fresh installation on OVHcloud as video 4: empty, cluster, platform, login, chain or answers, and then finish.
# Give retake as second argument to film a stage again. The recorder only reads, so run each prod recipe yourself before its stage.
demo-record-install stage retake="":
	#!/usr/bin/env bash
	set -euo pipefail
	stage={{quote(stage)}}
	retake={{quote(retake)}}
	unset SSL_CERT_FILE SRDP_DOMAIN
	case "$stage" in
	  platform|login|chain|answers)
	    SRDP_DOMAIN="$(KUBECONFIG="{{kubeconfig}}" helm get values srdp --namespace {{namespace}} -o json | jq -er .global.domain)" || { echo "the release srdp has no domain" >&2; exit 1; }
	    export SRDP_DOMAIN ;;
	esac
	export SRDP_KUBECONFIG="{{kubeconfig}}" PYTHONPATH=projects/hr/src:e2e
	extras=(--group recording --extra api --extra ducklake --extra platform --extra openlineage)
	uv run "${extras[@]}" playwright install chromium
	exec uv run --no-sync "${extras[@]}" python e2e/record_install.py "$stage" ${retake:+"$retake"}

# Film one stage of a Kafka video, and then finish. The variant is managed (video 5: cluster, change, flow, upgrade, count) or strimzi (video 6: cluster, flow, broker, broker_count, node, node_count).
# Give retake as third argument to film a stage again. The recorder only reads, so run each kafka-spike recipe yourself, as docs/demo/videos.md describes.
demo-record-kafka variant stage retake="":
	#!/usr/bin/env bash
	set -euo pipefail
	variant={{quote(variant)}}
	stage={{quote(stage)}}
	retake={{quote(retake)}}
	unset SSL_CERT_FILE
	export PYTHONPATH=projects/hr/src:e2e
	extras=(--group recording --extra api --extra ducklake --extra platform --extra openlineage)
	uv run "${extras[@]}" playwright install chromium
	exec uv run --no-sync "${extras[@]}" python e2e/record_kafka.py "$variant" "$stage" ${retake:+"$retake"}

# Film one stage of video 7, the integration layer on dev: rollout, uc3, soap, and then finish. Give retake as second argument to film a stage again.
# Needs Kafka on. The stages uc3 and soap run padd-uc3-check and padd-soap-send themselves, so uc3 changes one surname in the HR source of dev.
demo-record-integration stage retake="":
	#!/usr/bin/env bash
	set -euo pipefail
	stage={{quote(stage)}}
	retake={{quote(retake)}}
	unset SSL_CERT_FILE
	export PYTHONPATH=projects/hr/src:e2e
	extras=(--group recording --extra api --extra ducklake --extra platform --extra openlineage)
	uv run "${extras[@]}" playwright install chromium
	exec uv run --no-sync "${extras[@]}" python e2e/record_integration.py "$stage" ${retake:+"$retake"}

# Pack demo/presentatie with a recording into presentatie.zip next to the video. Pass the demo date as YYYY-MM-DD, or nothing.
demo-presentation video date="":
	PYTHONPATH=projects/hr/src:e2e uv run python e2e/presentation_package.py {{quote(video)}} {{quote(stack_owner / "deploy/docker/.env")}} {{quote(date)}}

# Set the openmetadata profile and its secrets in deploy/docker/.env: on, sensor=on or off. Restart the stack after it.
openmetadata-env mode="on":
	uv run --no-project python src/srdp/setup/local_secrets.py openmetadata-env deploy/docker/.env '~/.config/platform' {{quote(mode)}}

# Replace the OpenMetadata admin password and register the hr tables and source lines.
openmetadata-setup:
	cd deploy/docker && SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' {{platform_compose}} exec dagster-code-hr python -m etl.cli openmetadata-setup

# Check that every hr table and its lineage is in OpenMetadata.
check-openmetadata:
	cd deploy/docker && SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' {{platform_compose}} exec dagster-code-hr python -m etl.cli check-openmetadata

# Stop only the OpenMetadata server, so the chain runs without it.
openmetadata-stop:
	cd deploy/docker && SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' {{platform_compose}} stop openmetadata

# Start the OpenMetadata server again after openmetadata-stop.
openmetadata-start:
	cd deploy/docker && SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' {{platform_compose}} start openmetadata

# Stop and remove the four OpenMetadata containers after openmetadata-env off. The volumes stay.
openmetadata-remove:
	cd deploy/docker && SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' {{platform_compose}} --profile openmetadata rm -sf openmetadata openmetadata-migrate openmetadata-search openmetadata-db

# Set the Zitadel roles, service accounts and Entra IdP of the platform, then recreate oauth2-proxy for SRDP_PROJECT_ID.
# The secrets folder holds entra.secrets and entra-user.secrets, and gets zitadel-service-accounts.secrets.
demo-accounts secrets_dir="~/.config/platform":
	SSL_CERT_FILE="$(mkcert -CAROOT)/rootCA.pem" uv run --no-project python src/srdp/setup/local_secrets.py demo-accounts-compose deploy/docker/.env '{{domain}}' {{quote(secrets_dir)}}
	cd deploy/docker && if [ -n "${COMPOSE_FILE:-}" ]; then compose="docker compose"; else compose="{{platform_compose}}"; fi && SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' $compose up -d --no-deps oauth2-proxy

# On a stack with LAKE_FORMAT=iceberg, check what the login of the apps can change in the lake, with a scratch table of Dagster.
# Give refused with authorization on, or allowed with [setup.lakekeeper] authorization = false. Run it through beelink-run.
check-lake-access expected:
	#!/usr/bin/env bash
	set -euo pipefail
	expected={{quote(expected)}}
	case "$expected" in refused|allowed) ;; *) echo "Give refused or allowed, not '$expected'." >&2; exit 2 ;; esac
	step() { docker exec -i "$1" python - "${@:2}" < scripts/lake_access_check.py; }
	trap 'code=$?; step srdp-dagster-code cleanup || code=1; exit $code' EXIT
	step srdp-dagster-code prepare
	result=0
	step srdp-marimo attempt "$expected" || result=1
	step srdp-dagster-code verify "$expected" || result=1
	exit $result

# Run the HR chain on DuckLake and on Iceberg and compare gold and platinum. This EMPTIES the lake of the stack and the dlt state in it.
# The stack must run on DuckLake with the integration layer and docker-compose.lake-compare.yml, and chain_schedule must be paused, because its runs write to the same lake.
# The recipe does not check the schedule. The report goes to .lighthouse/work/. Exit code 0 means that both lakes are equal, and 2 that the recipe refused and emptied nothing.
lake-parity:
	#!/usr/bin/env bash
	set -euo pipefail
	authorization=$(uv run --no-project python -c 'import json, tomllib; print(json.dumps(tomllib.load(open("srdp.toml", "rb"))["setup"]["lakekeeper"]["authorization"]))')
	if [ "$authorization" != false ]; then
		echo "lake-parity: Lakekeeper runs without login in this comparison. Set 'authorization = false' in [setup.lakekeeper] of srdp.toml, commit it and start the stack again." >&2
		exit 2
	fi
	stamp=$(date +%Y-%m-%d-%H%M%S)
	report="$PWD/.lighthouse/work/parity-$stamp.md"
	container="srdp-parity-$stamp"
	start_hint="Start the stack with docker-compose.lake-compare.yml, COMPOSE_PROFILES with iceberg,s3 and SETUP_GARAGE_ENABLED=true."
	cd deploy/docker
	if [ -n "${COMPOSE_FILE:-}" ]; then compose="docker compose"; else compose="{{integration_compose}} -f docker-compose.lake-compare.yml"; fi
	export SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}'
	services=$($compose --profile parity config --services)
	if ! grep -qx parity <<< "$services"; then
		echo "lake-parity: the Compose files of this stack have no service parity. $start_hint" >&2
		exit 2
	fi
	on_network=$(docker ps --filter network=srdp-lake-compare --format '{{{{.Names}}')
	for name in srdp-lakekeeper srdp-garage srdp-postgres; do
		if ! grep -qx "$name" <<< "$on_network"; then
			echo "lake-parity: $name does not run on the network srdp-lake-compare. $start_hint" >&2
			exit 2
		fi
	done
	# The route over the CDC topics needs Kafka, which only the integration layer starts.
	on_db=$(docker ps --filter network=srdp-db --format '{{{{.Names}}')
	if ! grep -qx srdp-kafka <<< "$on_db"; then
		echo "lake-parity: srdp-kafka does not run on the network srdp-db, and the comparison needs the integration layer. Start the stack again with that layer, on the Beelink with SRDP_STACK_PROFILE unset." >&2
		exit 2
	fi
	lake_format=$(docker inspect --format '{{{{range .Config.Env}}{{{{$pair := split . "="}}{{{{if eq (index $pair 0) "LAKE_FORMAT"}}{{{{index $pair 1}}{{{{end}}{{{{end}}' srdp-dagster-code-hr)
	if [ "$lake_format" != ducklake ]; then
		echo "lake-parity: srdp-dagster-code-hr runs with LAKE_FORMAT='$lake_format', and the comparison needs a stack on DuckLake. Start the stack again with LAKE_FORMAT=ducklake." >&2
		exit 2
	fi
	trap 'code=$?; docker rm --force --volumes "$container" >/dev/null || true; exit $code' EXIT
	code=0
	DOCKER_BUILDKIT=0 COMPOSE_BAKE=false $compose --profile parity run --build --no-deps -T --name "$container" parity || code=$?
	# Pytest can end with 2 after the lake is empty, and 2 of this recipe means that nothing was emptied.
	if [ "$code" -eq 2 ]; then code=1; fi
	mkdir -p "$(dirname "$report")"
	if docker cp "$container:/var/lib/parity/report.md" "$report"; then
		# The output of the run can end without a newline.
		echo
		cat "$report"
		echo "lake-parity: the comparison ended with exit code $code, the report is in $report"
	else
		echo "lake-parity: the run ended with exit code $code before it wrote a report." >&2
		if [ "$code" -eq 0 ]; then code=1; fi
	fi
	exit "$code"

# ─── Beelink (rootless Podman, loopback only) ────────────────────────────────

# Clone that owns the shared Beelink stack, from SRDP_STACK_OWNER.
stack_owner := env("SRDP_STACK_OWNER", home_directory() / "repositories" / "polder-stack")
beelink_stack := "uv run --no-project python scripts/beelink_stack.py --owner " + quote(stack_owner)

# Pass minutes to wait for a busy stack.
# After the minutes, `--env KEY=VALUE` and `--compose-file <name>` change this stack until the next beelink-up.
# Take the lease and start the shared Beelink stack from this worktree, SRDP_STACK_PROFILE=lakehouse without the integration layer.
[positional-arguments]
beelink-up wait='0' *args:
	{{beelink_stack}} up --wait {{quote(wait)}} "${@:2}"

# Run a stack recipe of the owner clone, at the deployed commit, on the shared stack, such as hr-seed.
beelink-run recipe *args:
	COMPOSE_FILE='{{beelink_default_files}}' {{beelink_stack}} run {{quote(recipe)}} {{args}}

# Create or update the oauth2-proxy app in the Beelink Zitadel and recreate oauth2-proxy.
beelink-oidc:
	{{beelink_stack}} oidc

# Create the service accounts of Lakekeeper in the Beelink Zitadel, see docker-lakekeeper.
beelink-lakekeeper:
	{{beelink_stack}} lakekeeper

# Set the Zitadel settings of the platform in the Beelink stack, see demo-accounts.
beelink-zitadel *args:
	{{beelink_stack}} zitadel {{args}}

# Stop the shared Beelink stack and keep the lease.
beelink-down:
	{{beelink_stack}} down

# Claim the lease of the shared Beelink stack for this worktree, for up to 480 minutes.
beelink-claim minutes='60':
	{{beelink_stack}} claim {{quote(minutes)}}

# Release the lease of the shared Beelink stack.
beelink-release:
	{{beelink_stack}} release

# Show who holds the lease of the shared Beelink stack.
beelink-status:
	{{beelink_stack}} status

# Owner recipe for beelink-up. Start the Compose stack on the Beelink, detached. See docs/demo/beelink-runbook.md.
_beelink-up *args: && _beelink-remove-inactive
	COMPOSE_FILE='{{beelink_compose_files}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' just docker-up -d {{args}}

# Remove the containers of the Compose profiles iceberg and s3 when their profile is off. The volumes stay.
# Compose itself leaves them on `up --remove-orphans` and on `down`, because it knows their services.
_beelink-remove-inactive:
	#!/usr/bin/env bash
	set -euo pipefail
	export COMPOSE_FILE='{{beelink_compose_files}}' SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}'
	cd deploy/docker
	active=$(docker compose config --services | sort)
	optional=$(docker compose --profile iceberg --profile s3 config --services | sort)
	inactive=$(comm -13 <(echo "$active") <(echo "$optional"))
	if [ -n "$inactive" ]; then docker compose --profile iceberg --profile s3 rm --stop --force $inactive; fi

# Owner recipe for beelink-up. Mark a STARTED run as failed when its code server container started after the run.
_beelink-fail-orphaned-runs:
	cd deploy/docker && export COMPOSE_FILE='{{beelink_compose_files}}' SRDP_DOMAIN='{{domain}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' && starts=$(docker inspect --format '{{{{.Name}}={{{{.State.StartedAt}}' $(docker compose ps -q)) && docker exec -i "$(docker compose ps -q dagster-daemon)" python - $starts < ../../scripts/orphaned_runs.py

_beelink-oidc:
	COMPOSE_FILE='{{beelink_compose_files}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' just docker-oidc

# Owner recipe for beelink-lakekeeper. The restart can recreate a code server, so mark its runs as failed afterwards.
_beelink-lakekeeper: && _beelink-fail-orphaned-runs
	COMPOSE_FILE='{{beelink_compose_files}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' just docker-lakekeeper

# Owner recipe for beelink-zitadel. Set the Zitadel settings of the platform in the Beelink stack, see demo-accounts.
_beelink-zitadel *args:
	COMPOSE_FILE='{{beelink_compose_files}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' just demo-accounts {{args}}

_beelink-down: _beelink-remove-inactive
	COMPOSE_FILE='{{beelink_compose_files}}' SRDP_LOGIN_PUBLIC_HOST='{{login_public_host}}' just docker-down

# ─── Spike Camel with Kafka (#95, separate Compose project) ──────────────────

# Secret file of the spike: the Postgres user on one line, its password on the next.
spike_camel_secrets := home_directory() / ".config" / "platform" / "camel-spike.secrets"
# Use the user's rootless Podman socket when DOCKER_HOST is empty, and build with the classic builder: the shared buildkit container stalled on dhi.io pulls.
_spike_camel_env := 'if [ -z "${DOCKER_HOST:-}" ] && [ -S "/run/user/$(id -u)/podman/podman.sock" ]; then export DOCKER_HOST="unix:///run/user/$(id -u)/podman/podman.sock"; fi; export DOCKER_BUILDKIT=0 COMPOSE_BAKE=false; set -a; . ' + quote(spike_camel_secrets) + '; set +a'

# Create the spike secret file with mode 600 when it is missing.
_spike-camel-secret:
	f={{quote(spike_camel_secrets)}}; if [ ! -f "$f" ]; then mkdir -p "$(dirname "$f")" && (umask 077 && printf 'CAMEL_SPIKE_PG_USER=spike\nCAMEL_SPIKE_PG_PASSWORD=%s\n' "$(openssl rand -hex 24)" > "$f"); fi

# Start the Camel-Kafka spike stack, detached. It never touches the shared SRDP stack.
spike-camel-up: _spike-camel-secret
	{{_spike_camel_env}}; docker compose -f spikes/camel-kafka/compose.yml up -d --build --wait

# Build the spike images, then run test cases T1-T9; the test starts and removes the stack. Takes several minutes.
spike-camel-test *args: _spike-camel-secret
	{{_spike_camel_env}}; docker compose -f spikes/camel-kafka/compose.yml build && SRDP_SPIKE_CAMEL=1 uv run pytest tests/spikes/test_camel_kafka.py -p no:cacheprovider {{args}}

# Stop the spike stack and remove its volumes.
spike-camel-down: _spike-camel-secret
	{{_spike_camel_env}}; docker compose -f spikes/camel-kafka/compose.yml --profile replay down -v --remove-orphans

# ─── Spike Cube Core (#155, separate Compose project) ────────────────────────

# Secret file of the spike: each user on the line before its password.
spike_cube_secrets := home_directory() / ".config" / "platform" / "cube-spike.secrets"
# Use the rootless Podman socket of the user when DOCKER_HOST is empty. The env variant also loads the spike secrets.
_spike_cube_docker := 'if [ -z "${DOCKER_HOST:-}" ] && [ -S "/run/user/$(id -u)/podman/podman.sock" ]; then export DOCKER_HOST="unix:///run/user/$(id -u)/podman/podman.sock"; fi'
_spike_cube_env := _spike_cube_docker + '; set -a; . ' + quote(spike_cube_secrets) + '; set +a'

# Create the spike secret file with mode 600 when it is missing.
_spike-cube-secret:
	f={{quote(spike_cube_secrets)}}; if [ ! -f "$f" ]; then mkdir -p "$(dirname "$f")" && (umask 077 && printf 'CUBE_SPIKE_PG_USER=spike\nCUBE_SPIKE_PG_PASSWORD=%s\nCUBE_SPIKE_PG_WRITER_PASSWORD=%s\nCUBE_SPIKE_PG_READER_PASSWORD=%s\nCUBE_SPIKE_SQL_USER=bi\nCUBE_SPIKE_SQL_PASSWORD=%s\nCUBE_SPIKE_API_SECRET=%s\n' "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" > "$f"); fi

# Run the Cube Core spike tests; the test starts and removes the stack. The data directory goes under .data.
# Keep --tb=short: a long traceback prints the arguments of a failing call, and those hold passwords.
[positional-arguments]
spike-cube-test *args: _spike-cube-secret
	mkdir -p .data; {{_spike_cube_env}}; SRDP_SPIKE_CUBE=1 uv run --extra ducklake --extra platform pytest tests/spikes/test_cube_core.py -p no:cacheprovider --basetemp={{justfile_directory()}}/.data/cube-spike --tb=short -o log_cli=true --log-cli-level=INFO "$@"

# Stop the Cube Core spike stack, then remove its data directory and its secret file.
spike-cube-down:
	{{_spike_cube_docker}}; f={{quote(spike_cube_secrets)}}; if [ -f "$f" ]; then set -a; . "$f"; set +a; fi; CUBE_SPIKE_PG_USER=${CUBE_SPIKE_PG_USER:-unused} CUBE_SPIKE_PG_PASSWORD=${CUBE_SPIKE_PG_PASSWORD:-unused} CUBE_SPIKE_PG_READER_PASSWORD=${CUBE_SPIKE_PG_READER_PASSWORD:-unused} CUBE_SPIKE_SQL_USER=${CUBE_SPIKE_SQL_USER:-unused} CUBE_SPIKE_SQL_PASSWORD=${CUBE_SPIKE_SQL_PASSWORD:-unused} CUBE_SPIKE_API_SECRET=${CUBE_SPIKE_API_SECRET:-unused} CUBE_SPIKE_DATA_DIR={{justfile_directory()}}/.data/cube-spike CUBE_SPIKE_ROUTE=unused CUBE_SPIKE_REFERENCE_DATE=unused docker compose -f spikes/cube-core/compose.yml down -v --remove-orphans
	rm -rf .data/cube-spike
	rm -f {{quote(spike_cube_secrets)}}

# ─── Spike Trino op Iceberg met Cube (#226, separate Compose project) ────────

# Secret file of the spike: each user on the line before its password.
spike_trino_secrets := home_directory() / ".config" / "platform" / "trino-spike.secrets"
# The OVHcloud bucket and S3 user of the Iceberg spike (#94), with its tfstate as fallback. The spike writes only under trino-spike/.
spike_trino_ovh_secrets := home_directory() / ".config" / "platform" / "iceberg-spike.secrets"
spike_trino_ovh_tfstate := home_directory() / ".config" / "platform" / "ovhcloud-iceberg-spike.tfstate"
_spike_trino_compose := 'docker compose -f spikes/trino-cube/compose.yml'
_spike_trino_env := _spike_cube_docker + '; set -a; . ' + quote(spike_trino_secrets) + '; set +a'
# Export the five TRINO_SPIKE_S3_* keys of the OVHcloud target from the secret file of #94, else from its tfstate outputs. It only reads, and it prints no value.
_spike_trino_ovh_env := 'for pair in BUCKET:bucket ENDPOINT:s3_endpoint REGION:s3_region ACCESS_KEY_ID:access_key_id SECRET_ACCESS_KEY:secret_access_key; do key=${pair%%:*}; value=$(sed -n "s/^ICEBERG_SPIKE_S3_${key}=//p" ' + quote(spike_trino_ovh_secrets) + ' 2>/dev/null | tail -n 1); if [ -z "$value" ] && [ -f ' + quote(spike_trino_ovh_tfstate) + ' ]; then value=$(jq -r ".outputs.${pair#*:}.value // empty" ' + quote(spike_trino_ovh_tfstate) + '); fi; export "TRINO_SPIKE_S3_${key}=$value"; done'

# Create the spike secret file with mode 600 when it is missing.
_spike-trino-secret:
	f={{quote(spike_trino_secrets)}}; if [ ! -f "$f" ]; then mkdir -p "$(dirname "$f")" && (umask 077 && printf 'TRINO_SPIKE_PG_USER=spike_pg\nTRINO_SPIKE_PG_PASSWORD=%s\nTRINO_SPIKE_LAKEKEEPER_ENCRYPTION_KEY=%s\nTRINO_SPIKE_LOCAL_S3_ACCESS_KEY_ID=spike_s3\nTRINO_SPIKE_LOCAL_S3_SECRET_ACCESS_KEY=%s\nTRINO_SPIKE_SQL_USER=spike_bi\nTRINO_SPIKE_SQL_PASSWORD=%s\nTRINO_SPIKE_API_SECRET=%s\n' "$(openssl rand -hex 24)" "$(openssl rand -hex 32)" "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" > "$f"); fi

# Run the Trino spike tests on target local (silo in the stack) or ovh (the bucket of #94); the test starts and removes the stack.
# Keep --tb=short: a long traceback prints the arguments of a failing call, and those hold passwords.
[positional-arguments]
spike-trino-test target *args: _spike-trino-secret
	{{_spike_cube_docker}}; export TRINO_SPIKE_TARGET="$1"; shift; SRDP_SPIKE_TRINO=1 uv run --extra ducklake --extra platform pytest tests/spikes/test_trino_cube.py -p no:cacheprovider --tb=short -o log_cli=true --log-cli-level=INFO "$@"

# Remove every object under trino-spike/<target>/ in the OVHcloud bucket of #94. The bucket stays.
spike-trino-clean target: _spike-trino-secret
	{{_spike_trino_env}}; {{_spike_trino_ovh_env}}; TRINO_SPIKE_WAREHOUSE=${TRINO_SPIKE_WAREHOUSE:-unused} {{_spike_trino_compose}} --profile clean run --rm cleaner {{quote(target)}}

# Stop the Trino spike stack with every profile, then remove its volumes and its secret file. The secret file of #94 stays.
spike-trino-down:
	{{_spike_cube_docker}}; f={{quote(spike_trino_secrets)}}; if [ -f "$f" ]; then set -a; . "$f"; set +a; fi; TRINO_SPIKE_PG_USER=${TRINO_SPIKE_PG_USER:-unused} TRINO_SPIKE_PG_PASSWORD=${TRINO_SPIKE_PG_PASSWORD:-unused} TRINO_SPIKE_LAKEKEEPER_ENCRYPTION_KEY=${TRINO_SPIKE_LAKEKEEPER_ENCRYPTION_KEY:-unused} TRINO_SPIKE_LOCAL_S3_ACCESS_KEY_ID=${TRINO_SPIKE_LOCAL_S3_ACCESS_KEY_ID:-unused} TRINO_SPIKE_LOCAL_S3_SECRET_ACCESS_KEY=${TRINO_SPIKE_LOCAL_S3_SECRET_ACCESS_KEY:-unused} TRINO_SPIKE_SQL_USER=${TRINO_SPIKE_SQL_USER:-unused} TRINO_SPIKE_SQL_PASSWORD=${TRINO_SPIKE_SQL_PASSWORD:-unused} TRINO_SPIKE_API_SECRET=${TRINO_SPIKE_API_SECRET:-unused} TRINO_SPIKE_WAREHOUSE=${TRINO_SPIKE_WAREHOUSE:-unused} TRINO_SPIKE_S3_BUCKET=${TRINO_SPIKE_S3_BUCKET:-unused} TRINO_SPIKE_S3_ENDPOINT=${TRINO_SPIKE_S3_ENDPOINT:-unused} TRINO_SPIKE_S3_REGION=${TRINO_SPIKE_S3_REGION:-unused} TRINO_SPIKE_S3_ACCESS_KEY_ID=${TRINO_SPIKE_S3_ACCESS_KEY_ID:-unused} TRINO_SPIKE_S3_SECRET_ACCESS_KEY=${TRINO_SPIKE_S3_SECRET_ACCESS_KEY:-unused} {{_spike_trino_compose}} --profile local --profile clean down -v --remove-orphans
	rm -f {{quote(spike_trino_secrets)}}

# ─── Spike Qlik on Cube (#306, separate Compose project) ─────────────────────

# Secret file of the Qlik route: the SQL user on the line before its password.
spike_qlik_secrets := home_directory() / ".config" / "platform" / "qlik-cube.secrets"
# Compose file of the Qlik Data Gateway, downloaded from the Qlik tenant by hand.
qlik_gateway_compose := home_directory() / ".config" / "platform" / "qlik-gateway" / "docker-compose.qlik-data-gateway-direct-access.yml"
_spike_qlik_env := _spike_cube_docker + '; set -a; . ' + quote(spike_cube_secrets) + '; . ' + quote(spike_qlik_secrets) + '; set +a; export QLIK_GATEWAY_COMPOSE=' + quote(qlik_gateway_compose)
_spike_qlik_run := 'PYTHONPATH=projects/hr/src uv run --extra ducklake --extra platform python spikes/qlik-gateway/run.py'

# Create the Qlik secret file with mode 600 when it is missing.
_spike-qlik-secret:
	f={{quote(spike_qlik_secrets)}}; if [ ! -f "$f" ]; then mkdir -p "$(dirname "$f")" && (umask 077 && printf 'CUBE_QLIK_SQL_USER=qlik\nCUBE_QLIK_SQL_PASSWORD=%s\n' "$(openssl rand -hex 24)" > "$f"); fi

# Check the Qlik route to the Cube spike without opening it.
spike-qlik-check: _spike-cube-secret _spike-qlik-secret
	{{_spike_qlik_env}}; {{_spike_qlik_run}} check

# Open the Qlik route: start the Cube spike stack and the Qlik Data Gateway.
spike-qlik-open: _spike-cube-secret _spike-qlik-secret
	{{_spike_qlik_env}}; {{_spike_qlik_run}} open

# Close the Qlik route and remove the gateway containers; both secret files stay.
spike-qlik-close: _spike-cube-secret _spike-qlik-secret
	{{_spike_qlik_env}}; {{_spike_qlik_run}} close

# ─── Spike Entra groups to roles (#167, separate Compose project) ─────────────

_spike_entra := 'uv run --extra ducklake --extra api --extra platform --with playwright'

# Create the TLS certificate of the spike when it is missing. Needs mkcert.
_spike-entra-cert:
	d=.data/entra-spike; mkdir -p $d/certs $d/pat; if [ ! -f $d/certs/tls.crt ]; then unset JAVA_HOME; export TRUST_STORES=system; mkcert -install && mkcert -cert-file $d/certs/tls.crt -key-file $d/certs/tls.key auth.spike167.localhost idp.spike167.localhost && cp "$(mkcert -CAROOT)/rootCA.pem" $d/certs/; fi

# Start the Entra groups spike stack and set up Zitadel. It never touches the shared SRDP stack.
spike-entra-up: _spike-entra-cert
	{{_spike_entra}} python spikes/entra-groepen/run.py up
	if [ ! -f .data/entra-spike/state.json ]; then {{_spike_entra}} python spikes/entra-groepen/run.py provision; fi

# Run the webhook, the stub IdP and the HR API of the spike until interrupted.
spike-entra-serve:
	{{_spike_entra}} python spikes/entra-groepen/run.py serve

# Run the login tests of the spike. Needs spike-entra-up, spike-entra-serve and Google Chrome.
spike-entra-test *args:
	SRDP_SPIKE_ENTRA=1 {{_spike_entra}} pytest tests/spikes/test_entra_groepen.py -p no:cacheprovider {{args}}

# Stop the spike stack and remove its volumes, data and generated secrets.
spike-entra-down:
	{{_spike_entra}} python spikes/entra-groepen/run.py down
	rm -rf .data/entra-spike
	rm -f {{quote(home_directory() / ".config" / "platform" / "entra-spike.secrets")}}

# ─── Spike Unity Catalog OSS (#249, separate Compose project) ────────────────

# Secret file of the spike: each user on the line before its password.
spike_unity_secrets := home_directory() / ".config" / "platform" / "unity-spike.secrets"
# The OVHcloud bucket and S3 user of the Iceberg spike (#94); the spike writes only under unity-spike/.
spike_unity_ovh_secrets := home_directory() / ".config" / "platform" / "iceberg-spike.secrets"

# Create the spike secret file with mode 600 when it is missing.
_spike-unity-secret:
	f={{quote(spike_unity_secrets)}}; if [ ! -f "$f" ]; then mkdir -p "$(dirname "$f")" && (umask 077 && printf 'UNITY_SPIKE_PG_PASSWORD=%s\nUNITY_SPIKE_ZITADEL_DB_PASSWORD=%s\nUNITY_SPIKE_ZITADEL_MASTERKEY=%s\nUNITY_SPIKE_ZITADEL_ADMIN_PASSWORD=Aa1!%s\nUNITY_SPIKE_UC_ENCRYPTION_KEY=%s\nUNITY_SPIKE_LOCAL_S3_ACCESS_KEY_ID=spike\nUNITY_SPIKE_LOCAL_S3_SECRET_ACCESS_KEY=%s\n' "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" "$(openssl rand -hex 16)" "$(openssl rand -hex 16)" "$(openssl rand -base64 32)" "$(openssl rand -hex 24)" > "$f"); fi

# Run the Unity Catalog spike against the local S3 store or the OVHcloud bucket (target local or ovh). Logs a RESULT line per outcome.
spike-unity-run target: _spike-unity-secret
	#!/usr/bin/env bash
	set -euo pipefail
	{{_spike_cube_docker}}
	cd spikes/unity-catalog
	compose=(docker compose --env-file {{quote(spike_unity_secrets)}})
	services=(zitadel uc-endpoint uc-static)
	case "{{target}}" in
	  local) compose+=(--profile local); services+=(silo) ;;
	  ovh) compose+=(--env-file {{quote(spike_unity_ovh_secrets)}}) ;;
	  *) echo "target must be local or ovh" >&2; exit 2 ;;
	esac
	# Start from a fresh install: remove the containers and volumes of an earlier run first.
	"${compose[@]}" --profile local --profile auth --profile run down -v --remove-orphans
	"${compose[@]}" up -d --wait "${services[@]}"
	project=$("${compose[@]}" --profile run run --rm -T runner zitadel-project | tail -n 1)
	export UNITY_SPIKE_ZITADEL_PROJECT_ID="$project"
	"${compose[@]}" --profile auth up -d --wait uc-auth
	# The admin token of the auth server goes to the runner through the environment, never to a file or the log.
	UNITY_SPIKE_UC_ADMIN_TOKEN=$(docker exec srdp-unity-spike-uc-auth-1 bin/uc-admin-token | tail -n 1)
	export UNITY_SPIKE_UC_ADMIN_TOKEN
	"${compose[@]}" --profile run run --rm -T runner run {{target}}
	docker stats --no-stream srdp-unity-spike-uc-endpoint-1 srdp-unity-spike-uc-static-1 srdp-unity-spike-uc-auth-1 srdp-unity-spike-zitadel-1

# Stop the Unity Catalog spike stack, then remove its volumes and its secret file. The OVHcloud bucket stays.
spike-unity-down:
	{{_spike_cube_docker}}; f={{quote(spike_unity_secrets)}}; if [ -f "$f" ]; then cd spikes/unity-catalog && docker compose --env-file "$f" --profile local --profile auth --profile run down -v --remove-orphans; fi
	rm -f {{quote(spike_unity_secrets)}}

# ─── Spike Apache Polaris (#163, separate Compose project) ───────────────────

# Secret file of the spike: each user on the line before its password.
spike_polaris_secrets := home_directory() / ".config" / "platform" / "polaris-spike.secrets"
# The OVHcloud bucket and S3 user of the Iceberg spike (#94); the spike writes only under polaris-spike/.
spike_polaris_ovh_secrets := home_directory() / ".config" / "platform" / "iceberg-spike.secrets"

# Create the spike secret file with mode 600 when it is missing.
_spike-polaris-secret:
	f={{quote(spike_polaris_secrets)}}; if [ ! -f "$f" ]; then mkdir -p "$(dirname "$f")" && (umask 077 && printf 'POLARIS_SPIKE_PG_PASSWORD=%s\nPOLARIS_SPIKE_ROOT_CLIENT_ID=root\nPOLARIS_SPIKE_ROOT_CLIENT_SECRET=%s\nPOLARIS_SPIKE_KEYCLOAK_ADMIN=admin\nPOLARIS_SPIKE_KEYCLOAK_ADMIN_PASSWORD=%s\nPOLARIS_SPIKE_READER_CLIENT_SECRET=%s\nPOLARIS_SPIKE_LOCAL_S3_ACCESS_KEY_ID=spike\nPOLARIS_SPIKE_LOCAL_S3_SECRET_ACCESS_KEY=%s\n' "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" > "$f"); fi

# Run the Polaris spike against the local S3 store or the OVHcloud bucket (target local or ovh). Logs a RESULT line per outcome.
spike-polaris-run target: _spike-polaris-secret
	#!/usr/bin/env bash
	set -euo pipefail
	{{_spike_cube_docker}}
	cd spikes/polaris
	compose=(docker compose --env-file {{quote(spike_polaris_secrets)}})
	services=(polaris-db keycloak)
	case "{{target}}" in
	  local) compose+=(--profile local); services+=(silo) ;;
	  ovh)
	    if [ ! -f {{quote(spike_polaris_ovh_secrets)}} ]; then echo "missing "{{quote(spike_polaris_ovh_secrets)}}": run just iceberg-spike-bucket first" >&2; exit 2; fi
	    compose+=(--env-file {{quote(spike_polaris_ovh_secrets)}}) ;;
	  *) echo "target must be local or ovh" >&2; exit 2 ;;
	esac
	# Start from a fresh install: remove the containers and volumes of an earlier run first.
	"${compose[@]}" --profile local --profile bootstrap --profile run down -v --remove-orphans
	run_id=$(date -u +%Y%m%dT%H%M%SZ)-$(openssl rand -hex 3)
	# Remove the prefix of this run from the bucket, also after a failure.
	trap '"${compose[@]}" --profile run run --rm -T runner cleanup {{target}} "$run_id" || true' EXIT
	"${compose[@]}" up -d --wait "${services[@]}"
	# The admin tool echoes its command line, which holds the root secret: mask it.
	"${compose[@]}" --profile bootstrap run --rm polaris-bootstrap 2>&1 | sed -E 's/(--credential=[^,]*,[^,]*,)[^ ]+/\1***/'
	"${compose[@]}" up -d --wait polaris
	"${compose[@]}" --profile run run --rm -T runner run {{target}} "$run_id"
	# Restart Polaris and check that its catalogs survive; docker compose restart has no --wait.
	"${compose[@]}" restart polaris
	"${compose[@]}" up -d --wait polaris
	"${compose[@]}" --profile run run --rm -T runner restart {{target}} "$run_id"
	docker stats --no-stream srdp-polaris-spike-polaris-1 srdp-polaris-spike-polaris-db-1 srdp-polaris-spike-keycloak-1

# Stop the Polaris spike stack, then remove its volumes and its secret file. The OVHcloud bucket stays.
spike-polaris-down:
	{{_spike_cube_docker}}; f={{quote(spike_polaris_secrets)}}; if [ -f "$f" ]; then cd spikes/polaris && docker compose --env-file "$f" --profile local --profile bootstrap --profile run down -v --remove-orphans; fi
	rm -f {{quote(spike_polaris_secrets)}}

# ─── Spike Lakekeeper login and privileges (#389, separate Compose project) ──

# Secret file of the spike, for the containers of the spike only.
spike_lakekeeper_authz_secrets := home_directory() / ".config" / "platform" / "lakekeeper-authz-spike.secrets"

# Create the spike secret file with mode 600 when it is missing.
_spike-lakekeeper-authz-secret:
	f={{quote(spike_lakekeeper_authz_secrets)}}; if [ ! -f "$f" ]; then mkdir -p "$(dirname "$f")" && (umask 077 && printf 'LAKEKEEPER_AUTHZ_SPIKE_PG_PASSWORD=%s\nLAKEKEEPER_AUTHZ_SPIKE_ZITADEL_PG_PASSWORD=%s\nLAKEKEEPER_AUTHZ_SPIKE_ZITADEL_DB_PASSWORD=%s\nLAKEKEEPER_AUTHZ_SPIKE_ZITADEL_MASTERKEY=%s\nLAKEKEEPER_AUTHZ_SPIKE_ZITADEL_ADMIN_PASSWORD=Aa1!%s\nLAKEKEEPER_AUTHZ_SPIKE_ENCRYPTION_KEY=%s\nLAKEKEEPER_AUTHZ_SPIKE_OPENFGA_KEY=%s\nLAKEKEEPER_AUTHZ_SPIKE_S3_ACCESS_KEY_ID=spike\nLAKEKEEPER_AUTHZ_SPIKE_S3_SECRET_ACCESS_KEY=%s\n' "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" "$(openssl rand -hex 16)" "$(openssl rand -hex 16)" "$(openssl rand -base64 32)" "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" > "$f"); fi

# Run the Lakekeeper login and privileges spike, with a restart of Lakekeeper and OpenFGA. Logs a RESULT line per outcome.
spike-lakekeeper-authz-run: _spike-lakekeeper-authz-secret
	#!/usr/bin/env bash
	set -euo pipefail
	{{_spike_cube_docker}}
	cd spikes/lakekeeper-authz
	compose=(docker compose --env-file {{quote(spike_lakekeeper_authz_secrets)}})
	stats() { date -u '+STATS %FT%TZ'; docker stats --no-stream $(printf 'srdp-lakekeeper-authz-spike-%s-1 ' lakekeeper openfga db zitadel); }
	# Start from a fresh install: remove the containers and volumes of an earlier run first.
	"${compose[@]}" --profile run down -v --remove-orphans
	"${compose[@]}" up -d --wait zitadel openfga silo
	# Lakekeeper checks the audience of a token against the id of the Zitadel project.
	project=$("${compose[@]}" --profile run run --rm -T runner project | tail -n 1)
	if [ -z "$project" ]; then echo "The runner gave no id of the Zitadel project, so Lakekeeper has no audience." >&2; exit 1; fi
	export LAKEKEEPER_AUTHZ_SPIKE_ZITADEL_PROJECT_ID="$project"
	"${compose[@]}" up -d --wait lakekeeper
	"${compose[@]}" --profile run run --rm -T runner run
	stats
	# docker compose restart has no --wait. Lakekeeper stops when OpenFGA is not ready at its start.
	"${compose[@]}" restart openfga
	"${compose[@]}" up -d --wait openfga
	"${compose[@]}" restart lakekeeper
	"${compose[@]}" up -d --wait lakekeeper
	"${compose[@]}" --profile run run --rm -T runner restart
	stats
	# The audit log tells a refusal (cannot_see_resource, action_forbidden) from a missing table.
	# A token with a wrong audience has no audit line, only an error line with the cause.
	"${compose[@]}" logs --no-log-prefix lakekeeper | { grep -E '"decision":"denied"|audience is not accepted' || true; }

# Stop the Lakekeeper login and privileges spike stack, then remove its volumes and its secret file.
spike-lakekeeper-authz-down:
	{{_spike_cube_docker}}; f={{quote(spike_lakekeeper_authz_secrets)}}; if [ -f "$f" ]; then cd spikes/lakekeeper-authz && docker compose --env-file "$f" --profile run down -v --remove-orphans; fi
	rm -f {{quote(spike_lakekeeper_authz_secrets)}}

# ─── Probe Iceberg on Lakekeeper with Garage (#382, separate Compose project) ─

# Secret file of the probe, with the clients of Zitadel after the first iceberg-probe-up.
iceberg_probe_secrets := home_directory() / ".config" / "platform" / "iceberg-probe.secrets"
# The own CA of the probe, its server certificate and the admin token of the probe Zitadel.
iceberg_probe_dir := home_directory() / ".config" / "platform" / "iceberg-probe"
_iceberg_probe_compose := 'docker compose --env-file ' + quote(iceberg_probe_secrets) + ' -p srdp-iceberg-probe -f deploy/docker/docker-compose.iceberg-probe.yml'
_iceberg_probe_python := "uv run --extra ducklake --extra dlt python projects/hr/probes"

# Create the secret file with mode 600, the CA and the server certificate of the probe when they are missing.
_iceberg-probe-secret:
	#!/usr/bin/env bash
	set -euo pipefail
	umask 077
	f={{quote(iceberg_probe_secrets)}}
	d={{quote(iceberg_probe_dir)}}
	mkdir -p "$d/certs" "$d/pat"
	if [ ! -f "$f" ]; then
	  {
	    printf 'ICEBERG_PROBE_DIR=%s\n' "$d"
	    for name in PG_PASSWORD LAKEKEEPER_DB_PASSWORD OPENFGA_DB_PASSWORD ZITADEL_DB_PASSWORD OPENFGA_KEY GARAGE_ADMIN_TOKEN; do printf 'ICEBERG_PROBE_%s=%s\n' "$name" "$(openssl rand -hex 24)"; done
	    printf 'ICEBERG_PROBE_ZITADEL_MASTERKEY=%s\n' "$(openssl rand -hex 16)"
	    printf 'ICEBERG_PROBE_ZITADEL_ADMIN_PASSWORD=Aa1!%s\n' "$(openssl rand -hex 16)"
	    for name in LAKEKEEPER_ENCRYPTION_KEY GARAGE_RPC_SECRET; do printf 'ICEBERG_PROBE_%s=%s\n' "$name" "$(openssl rand -hex 32)"; done
	    for role in WRITER READER; do printf 'ICEBERG_PROBE_S3_%s_KEY_ID=GK%s\nICEBERG_PROBE_S3_%s_SECRET=%s\n' "$role" "$(openssl rand -hex 12)" "$role" "$(openssl rand -hex 32)"; done
	  } > "$f"
	fi
	if [ ! -f "$d/certs/tls.crt" ]; then
	  cd "$d/certs"
	  openssl req -x509 -newkey rsa:2048 -nodes -days 365 -subj '/CN=iceberg-probe CA' -addext 'basicConstraints=critical,CA:TRUE' -addext 'keyUsage=critical,keyCertSign,cRLSign' -keyout ca.key -out ca.crt 2>/dev/null
	  openssl req -newkey rsa:2048 -nodes -subj '/CN=auth.iceberg-probe.localhost' -keyout tls.key -out tls.csr 2>/dev/null
	  openssl x509 -req -in tls.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 365 -extfile <(printf 'subjectAltName=DNS:auth.iceberg-probe.localhost\nauthorityKeyIdentifier=keyid\nbasicConstraints=CA:FALSE\n') -out tls.crt 2>/dev/null
	  chmod 644 ca.crt
	  rm tls.csr
	fi

# Start the Iceberg probe stack and set up its bucket, accounts, warehouse and grants. A second run changes only what is missing.
iceberg-probe-up: _iceberg-probe-secret
	{{_spike_cube_docker}}; {{_iceberg_probe_compose}} up -d --wait tls-proxy openfga garage
	{{_iceberg_probe_python}}/iceberg_lakekeeper_setup.py identities
	{{_spike_cube_docker}}; {{_iceberg_probe_compose}} up -d --wait lakekeeper lakekeeper-allowall
	{{_iceberg_probe_python}}/iceberg_lakekeeper_setup.py warehouse

# Run the questions of the Iceberg probe, all of them or the given ones, such as 4 7. Logs a RESULT line per outcome.
iceberg-probe-run *questions:
	{{_iceberg_probe_python}}/iceberg_lakekeeper.py {{questions}}

# Run the login of the Iceberg probe from a container in the network of the stack.
iceberg-probe-run-container:
	{{_spike_cube_docker}}; {{_iceberg_probe_compose}} --profile run run --rm -T runner

# Run the tests with the marker lakekeeper against the Iceberg probe stack, all of them or with arguments for pytest.
iceberg-probe-test *args:
	LAKEKEEPER_TEST_URL=http://127.0.0.1:18181 LAKEKEEPER_ALLOWALL_TEST_URL=http://127.0.0.1:18182 uv run --extra ducklake --extra openlineage --extra api --extra dbt --extra platform pytest -m lakekeeper {{args}}

# Stop the Iceberg probe stack. The data and the secret file stay.
iceberg-probe-stop:
	{{_spike_cube_docker}}; {{_iceberg_probe_compose}} stop

# Remove the Iceberg probe stack with its volumes, its secret file and its CA.
iceberg-probe-down:
	{{_spike_cube_docker}}; if [ -f {{quote(iceberg_probe_secrets)}} ]; then {{_iceberg_probe_compose}} --profile run down -v --remove-orphans; fi
	rm -rf {{quote(iceberg_probe_dir)}}
	rm -f {{quote(iceberg_probe_secrets)}}

# ─── Spike data catalog: OpenMetadata and DataHub (#168, separate Compose project) ─

# Secret file of the spike: each user on the line before its password.
spike_catalog_secrets := home_directory() / ".config" / "platform" / "catalog-spike.secrets"

# Create the spike secret file with mode 600 when it is missing.
_spike-catalog-secret:
	f={{quote(spike_catalog_secrets)}}; if [ ! -f "$f" ]; then mkdir -p "$(dirname "$f")" && (umask 077 && printf 'CATALOG_SPIKE_PG_PASSWORD=%s\nCATALOG_SPIKE_ZITADEL_MASTERKEY=%s\nCATALOG_SPIKE_ZITADEL_ADMIN_PASSWORD=Aa1!%s\nCATALOG_SPIKE_STEWARD_USER=steward\nCATALOG_SPIKE_STEWARD_PASSWORD=Aa1!%s\nCATALOG_SPIKE_READER_USER=reader\nCATALOG_SPIKE_READER_PASSWORD=Aa1!%s\nCATALOG_SPIKE_ADMIN_USER=catalog-admin\nCATALOG_SPIKE_ADMIN_PASSWORD=Aa1!%s\nCATALOG_SPIKE_OM_FERNET_KEY=%s\nCATALOG_SPIKE_DATAHUB_ROOT_USER=datahub\nCATALOG_SPIKE_DATAHUB_ROOT_PASSWORD=%s\nCATALOG_SPIKE_DATAHUB_SECRET=%s\nCATALOG_SPIKE_DATAHUB_SYSTEM_SECRET=%s\nCATALOG_SPIKE_DATAHUB_TOKEN_SALT=%s\nCATALOG_SPIKE_DATAHUB_SIGNING_KEY=%s\n' "$(openssl rand -hex 24)" "$(openssl rand -hex 16)" "$(openssl rand -hex 16)" "$(openssl rand -hex 16)" "$(openssl rand -hex 16)" "$(openssl rand -hex 16)" "$(openssl rand -base64 32 | tr '+/' '-_')" "$(openssl rand -hex 16)" "$(openssl rand -hex 32)" "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" > "$f"); fi

# Run the catalog spike on one catalog (openmetadata or datahub) from empty volumes. Logs a RESULT line per outcome and the memory of the containers.
spike-catalog-run catalog: _spike-catalog-secret
	#!/usr/bin/env bash
	set -euo pipefail
	{{_spike_cube_docker}}
	case "{{catalog}}" in
	  openmetadata|datahub) ;;
	  *) echo "catalog must be openmetadata or datahub" >&2; exit 2 ;;
	esac
	cd spikes/datacatalogus
	f={{quote(spike_catalog_secrets)}}
	set -a; . "$f"; set +a
	compose=(docker compose --env-file "$f")
	runner=("${compose[@]}" --profile run run --rm -T runner)
	dagster=("${compose[@]}" --profile dagster)
	# Start from a fresh install: remove the containers and volumes of an earlier run first.
	"${compose[@]}" --profile dagster --profile openmetadata --profile datahub --profile run down -v --remove-orphans
	rm -rf ../../.data/catalog-spike/run
	mkdir -p ../../.data/catalog-spike/run ../../.data/catalog-spike/out
	export CATALOG_SPIKE_CATALOG={{catalog}}
	# DataHub reads its root login from user.props, which only the owner may read.
	(umask 077 && printf '%s:%s\n' "$CATALOG_SPIKE_DATAHUB_ROOT_USER" "$CATALOG_SPIKE_DATAHUB_ROOT_PASSWORD" > ../../.data/catalog-spike/run/user.props)
	"${compose[@]}" up -d --wait spike-db zitadel
	# The OIDC client id and secret go to the containers through the environment, never to a file or the log.
	# A command substitution keeps pipefail, so a crash of the runner stops the recipe.
	out=$("${runner[@]}" zitadel {{catalog}} | tail -n 1)
	read -r CATALOG_SPIKE_OIDC_CLIENT_ID CATALOG_SPIKE_OIDC_CLIENT_SECRET <<<"$out"
	if [ -z "${CATALOG_SPIKE_OIDC_CLIENT_ID:-}" ] || [ -z "${CATALOG_SPIKE_OIDC_CLIENT_SECRET:-}" ]; then echo "runner zitadel returned no client id and secret" >&2; exit 1; fi
	export CATALOG_SPIKE_OIDC_CLIENT_ID CATALOG_SPIKE_OIDC_CLIENT_SECRET
	"${compose[@]}" --profile {{catalog}} up -d --wait
	token=$("${runner[@]}" bootstrap {{catalog}} | tail -n 1)
	if [ -z "$token" ]; then echo "runner bootstrap returned no token" >&2; exit 1; fi
	case "{{catalog}}" in
	  openmetadata) export CATALOG_SPIKE_OM_BOT_TOKEN="$token" ;;
	  datahub) export CATALOG_SPIKE_DATAHUB_TOKEN="$token" ;;
	esac
	"${dagster[@]}" run --rm dagster -m seed init </dev/null
	"${dagster[@]}" up -d --wait dagster
	"${runner[@]}" run {{catalog}} chain
	if [ "{{catalog}}" = openmetadata ]; then "${dagster[@]}" run --rm dagster -m om_ingest </dev/null; fi
	"${runner[@]}" run {{catalog}} edit
	# A new FTE value in the source, then the chain runs again and the catalog ingests the change.
	"${dagster[@]}" run --rm dagster -m seed mutate-fte </dev/null
	"${runner[@]}" run {{catalog}} chain
	if [ "{{catalog}}" = openmetadata ]; then "${dagster[@]}" run --rm dagster -m om_ingest </dev/null; fi
	"${runner[@]}" run {{catalog}} compare
	docker stats --no-stream $("${compose[@]}" --profile {{catalog}} ps -a -q)

# Stop the catalog spike stack, then remove its volumes, its runtime files and its secret file. The logs and exports in .data/catalog-spike/out stay.
spike-catalog-down:
	{{_spike_cube_docker}}; f={{quote(spike_catalog_secrets)}}; if [ -f "$f" ]; then cd spikes/datacatalogus && docker compose --env-file "$f" --profile dagster --profile openmetadata --profile datahub --profile run down -v --remove-orphans; fi
	rm -rf .data/catalog-spike/run
	rm -f {{quote(spike_catalog_secrets)}}

# ─── Spike Apache Flink to Iceberg (#247, separate Compose project) ──────────

# Secret file of the spike, for the containers of the spike only.
spike_flink_secrets := home_directory() / ".config" / "platform" / "flink-spike.secrets"

# Create the spike secret file with mode 600 when it is missing.
_spike-flink-secret:
	f={{quote(spike_flink_secrets)}}; if [ ! -f "$f" ]; then mkdir -p "$(dirname "$f")" && (umask 077 && printf 'FLINK_SPIKE_PG_PASSWORD=%s\nFLINK_SPIKE_LAKEKEEPER_ENCRYPTION_KEY=%s\nFLINK_SPIKE_S3_ACCESS_KEY_ID=spike\nFLINK_SPIKE_S3_SECRET_ACCESS_KEY=%s\n' "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" > "$f"); fi

# Run the Flink spike from empty volumes: all scenarios and measurements. Logs a RESULT line per outcome and the memory of Flink.
spike-flink-run: _spike-flink-secret
	#!/usr/bin/env bash
	set -euo pipefail
	{{_spike_cube_docker}}
	cd spikes/flink-iceberg
	compose=(docker compose --env-file {{quote(spike_flink_secrets)}})
	runner=("${compose[@]}" --profile run run --rm -T runner)
	flink=(srdp-flink-spike-jobmanager-1 srdp-flink-spike-taskmanager-1)
	memory() { docker stats --no-stream --format "MEMORY $1 {{{{.Name}} {{{{.MemUsage}}" "${flink[@]}"; }
	"${compose[@]}" --profile run down -v --remove-orphans
	"${compose[@]}" --profile run build
	"${compose[@]}" up -d --wait
	"${runner[@]}" setup
	"${compose[@]}" --profile run run --rm -T submit /sql/pipeline.sql
	"${runner[@]}" scenarios
	"${runner[@]}" latency
	memory rest
	"${runner[@]}" volume &
	volume=$!
	while kill -0 "$volume" 2>/dev/null; do memory volume; sleep 2; done
	wait "$volume"
	"${runner[@]}" orchestration
	"${runner[@]}" compare
	memory end

# Stop the Flink spike stack, then remove its volumes and its secret file.
spike-flink-down:
	{{_spike_cube_docker}}; f={{quote(spike_flink_secrets)}}; if [ -f "$f" ]; then cd spikes/flink-iceberg && docker compose --env-file "$f" --profile run down -v --remove-orphans; fi
	rm -f {{quote(spike_flink_secrets)}}

# ─── Spike pseudonymisation with OpenBao (#380, separate Compose project) ────

# Secret file of the spike, for the containers of the spike only.
spike_openbao_secrets := home_directory() / ".config" / "platform" / "openbao-spike.secrets"

# Create the spike secret file with mode 600 when it is missing. The run adds the tokens and keys of both vaults.
_spike-openbao-secret:
	f={{quote(spike_openbao_secrets)}}; if [ ! -f "$f" ]; then mkdir -p "$(dirname "$f")" && (umask 077 && printf 'OPENBAO_SPIKE_PG_PASSWORD=%s\n' "$(openssl rand -hex 24)" > "$f"); fi

# Run the OpenBao spike from empty volumes: load with and without pseudonyms, check every place, measure, and close and revoke the customer vault. Logs a RESULT line per outcome, and exits with 1 if a check fails.
spike-openbao-run: _spike-openbao-secret
	#!/usr/bin/env bash
	set -euo pipefail
	{{_spike_cube_docker}}
	secrets={{quote(spike_openbao_secrets)}}
	{{_secrets_edit}}
	logs={{quote(justfile_directory() / ".data" / "openbao-spike")}}
	cd spikes/openbao-pseudonimisering
	compose=(docker compose --env-file "$secrets")
	# An init phase prints secrets on stdout, so only its stderr goes to the screen and to a log that the scan reads.
	run_init() { local log=$1; shift; { "${compose[@]}" --profile run run --rm --no-deps -T runner "$@" 2>&1 1>&3 | tee -a "$logs/$log.log" >&2; } 3>&1; }
	# Every other phase logs both streams, because a library can print a source value on stdout.
	run() { local log=$1; shift; "${compose[@]}" --profile run run --rm --no-deps -T runner "$@" 2>&1 | tee -a "$logs/$log.log" >&2; }
	mkdir -p "$logs"
	"${compose[@]}" --profile run down -v --remove-orphans
	rm -f "$logs"/*.log
	chmod 600 "$secrets"
	edit_secrets '/^OPENBAO_SPIKE_PG_PASSWORD=/!d'
	"${compose[@]}" up -d --wait hr-source lake-db
	"${compose[@]}" up -d klantkluis
	run_init setup init-klant >> "$secrets"
	"${compose[@]}" up -d kluis
	run_init setup init-kluis >> "$secrets"
	run setup source
	run bron load bron
	run pseudo load pseudo
	run setup change
	run bron load-again bron
	run pseudo load-again pseudo
	"${compose[@]}" logs --no-log-prefix kluis klantkluis > "$logs/openbao.log" 2>&1
	rc=0
	run check check || rc=1
	run check measure || rc=1
	# Case 1: the customer vault is up. Case 2: it is down.
	"${compose[@]}" restart kluis
	run byok byok klant-aan || rc=1
	"${compose[@]}" stop klantkluis
	"${compose[@]}" restart kluis
	run byok byok klant-uit || rc=1
	"${compose[@]}" start klantkluis
	run byok unseal-klant || rc=1
	"${compose[@]}" up -d kluis
	run byok byok hersteld || rc=1
	# Case 4 goes before case 3, because after case 3 the vault never opens again.
	run byok byok exporteerbaar || rc=1
	run byok byok ingetrokken || rc=1
	"${compose[@]}" restart kluis || true
	run byok byok na-intrekken || rc=1
	"${compose[@]}" ps -a --format 'STATE {{{{.Service}} {{{{.Status}}' kluis
	"${compose[@]}" logs --no-log-prefix kluis klantkluis > "$logs/openbao.log" 2>&1
	run check scan-logs || rc=1
	exit "$rc"

# Run the split Gold (#421) from empty volumes: load batch and CDC, build and check four catalogs, let an analyst try to link persons, and rotate the key. Logs a RESULT line per outcome, and exits with 1 if a check fails.
spike-pseudo-split-run: _spike-openbao-secret
	#!/usr/bin/env bash
	set -euo pipefail
	{{_spike_cube_docker}}
	secrets={{quote(spike_openbao_secrets)}}
	{{_secrets_edit}}
	logs={{quote(justfile_directory() / ".data" / "openbao-spike")}}
	cd spikes/openbao-pseudonimisering
	compose=(docker compose --env-file "$secrets")
	# An init phase prints secrets on stdout, so only its stderr goes to the screen and to a log that the scan reads.
	run_init() { local log=$1; shift; { "${compose[@]}" --profile run run --rm --no-deps -T runner "$@" 2>&1 1>&3 | tee -a "$logs/$log.log" >&2; } 3>&1; }
	# Every other phase logs both streams, because a library can print a source value on stdout.
	# dlt logs the error of a load job itself, with the message of the database. That can hold a source value.
	# The analyst mounts `/cache`, so the home of these phases is a volume that only the runner has.
	run() { "${compose[@]}" --profile run run --rm --no-deps -T -e HOME=/work -e RUNTIME__LOG_LEVEL=CRITICAL -e SPIKE_SCRIPT=split.py runner "$@" 2>&1 | tee -a "$logs/split.log" >&2; }
	run_analyst() { "${compose[@]}" --profile run run --rm --no-deps -T analist "$@" 2>&1 | tee -a "$logs/analist.log" >&2; }
	mkdir -p "$logs"
	"${compose[@]}" --profile run down -v --remove-orphans
	rm -f "$logs"/*.log
	chmod 600 "$secrets"
	edit_secrets '/^OPENBAO_SPIKE_PG_PASSWORD=/!d'
	for role in WRITER READER ANALYST; do printf 'OPENBAO_SPIKE_SPLIT_%s_PASSWORD=%s\n' "$role" "$(openssl rand -hex 24)"; done >> "$secrets"
	"${compose[@]}" up -d --wait hr-source lake-db
	"${compose[@]}" up -d klantkluis
	run_init setup init-klant >> "$secrets"
	"${compose[@]}" up -d kluis
	run_init setup init-kluis >> "$secrets"
	run prepare
	run source
	run bronze batch
	run change
	run bronze batch
	run bronze cdc
	run silver batch
	run silver cdc
	rc=0
	run build batch || rc=1
	run build cdc || rc=1
	run check || rc=1
	# Both vaults and the source stay up, so that a refused connection says something about the network.
	run_analyst analist || rc=1
	run rotate || rc=1
	"${compose[@]}" logs --no-log-prefix kluis klantkluis > "$logs/openbao.log" 2>&1
	run scan-logs || rc=1
	exit "$rc"

# Stop the OpenBao spike stack, then remove its volumes, its logs and its secret file.
spike-openbao-down:
	{{_spike_cube_docker}}; f={{quote(spike_openbao_secrets)}}; if [ -f "$f" ]; then cd spikes/openbao-pseudonimisering && docker compose --env-file "$f" --profile run down -v --remove-orphans; fi
	rm -rf .data/openbao-spike
	rm -f {{quote(spike_openbao_secrets)}}

# ─── Spike schema registry (#166, separate Compose project) ───

# Secret file of the spike, for the containers of the spike only.
spike_registry_secrets := home_directory() / ".config" / "platform" / "registry-spike.secrets"

# Create the spike secret file with mode 600 when it is missing.
_spike-registry-secret:
	f={{quote(spike_registry_secrets)}}; if [ ! -f "$f" ]; then mkdir -p "$(dirname "$f")" && (umask 077 && printf 'REGISTRY_SPIKE_PG_PASSWORD=%s\n' "$(openssl rand -hex 24)" > "$f"); fi

# Run the schema registry spike from empty volumes: rules, Bronze comparison and sizes. Logs a RESULT line per outcome and the memory of the registry and Connect. Mode `closed` sets COMPATIBILITY=BACKWARD and additionalProperties=false.
spike-registry-run mode='full': _spike-registry-secret
	#!/usr/bin/env bash
	set -euo pipefail
	case {{quote(mode)}} in full) compat=FULL;; closed) compat=BACKWARD;; *) echo "unknown mode '{{mode}}', use full or closed" >&2; exit 1;; esac
	export REGISTRY_SPIKE_MODE={{quote(mode)}} REGISTRY_SPIKE_COMPATIBILITY=$compat
	echo "RESULT mode $REGISTRY_SPIKE_MODE"
	echo "RESULT global-compatibility $compat"
	{{_spike_cube_docker}}
	export DOCKER_BUILDKIT=0 COMPOSE_BAKE=false
	cd spikes/schema-registry
	compose=(docker compose --env-file {{quote(spike_registry_secrets)}})
	runner=("${compose[@]}" --profile run run --rm -T runner)
	"${compose[@]}" --profile run down -v --remove-orphans
	"${compose[@]}" --profile run build
	"${compose[@]}" up -d --wait
	psql() { "${compose[@]}" exec -T hr-source psql -U hr -d hr -v ON_ERROR_STOP=1 "$@"; }
	offset() { "${compose[@]}" exec -T kafka /opt/kafka/bin/kafka-get-offsets.sh --bootstrap-server kafka:9092 --topic "$1" | cut -d: -f3; }
	wait_offset() { local i; for i in $(seq 30); do [ "$(offset "$1" || echo 0)" -ge "$2" ] && return 0; sleep 2; done; echo "RESULT wait-timeout $1 $2"; return 0; }
	registry_get() { "${compose[@]}" exec -T connect bash -c 'exec 3<>/dev/tcp/registry/8080; printf "GET %s HTTP/1.0\r\nHost: registry\r\n\r\n" "$1" >&3; cat <&3' _ "$1" | tail -n 1; }
	task_status() { local status; echo "RESULT step $2"; status=$("${compose[@]}" exec -T connect bash -c "source /usr/local/lib/kafka-connect/rest.sh; connect_rest GET /connectors/$1/status" | sed -n '/^{/,$p'); printf '%s' "$status" | "${runner[@]}" task-status || echo "RESULT task-status-error $1"; }
	subject_versions() { echo "RESULT subject-versions-$2 $1 $(registry_get /apis/ccompat/v7/subjects/$1.public.contract-value/versions)"; }
	"${runner[@]}" rules
	psql -c "UPDATE employee SET status = 'uit dienst' WHERE employee_id = 'E001'" -c "DELETE FROM contract WHERE contract_id = 'C003'"
	for topic in registry inline; do wait_offset "$topic.public.contract" 4; wait_offset "$topic.public.employee" 4; done
	"${runner[@]}" bronze
	"${runner[@]}" sizes
	before=$(offset registry.public.contract)
	psql -c "ALTER TABLE contract ADD COLUMN opmerking text" -c "INSERT INTO contract (contract_id, employee_id, org_unit_id, kostenplaats, contracttype, fte, startdatum, mutatiedatum, opmerking) VALUES ('C004', 'E001', 'OU-3', 'KP-300', 'temporary', 0.5000, '2026-02-01', '2026-02-01 09:00:00+00', 'testopmerking')"
	wait_offset registry.public.contract $((before + 1))
	task_status hr-cdc-registry after-compatible
	subject_versions registry after-compatible
	"${compose[@]}" exec -T connect bash /spike/connect.sh break
	wait_offset registrybreak.public.contract "$(psql -At -c "SELECT count(*) FROM contract" | tr -d '\r')"
	task_status hr-cdc-registry-break before-breaking
	subject_versions registrybreak before-breaking
	psql -c "ALTER TABLE contract DROP COLUMN kostenplaats" -c "INSERT INTO contract (contract_id, employee_id, org_unit_id, contracttype, fte, startdatum, mutatiedatum, opmerking) VALUES ('C005', 'E002', 'OU-3', 'permanent', 1.0000, '2026-03-01', '2026-03-01 09:00:00+00', 'zonder kostenplaats')"
	sleep 30
	task_status hr-cdc-registry-break after-breaking
	echo "RESULT offset-after-breaking $(offset registrybreak.public.contract)"
	subject_versions registrybreak after-breaking
	echo "RESULT registry-image-bytes $(docker image inspect --format '{{{{.Size}}' "$(docker inspect --format '{{{{.Image}}' srdp-registry-spike-registry-1)")"
	docker stats --no-stream --format "MEMORY {{{{.Name}} {{{{.MemUsage}}" srdp-registry-spike-registry-1 srdp-registry-spike-connect-1

# Stop the schema registry spike stack, then remove its volumes and its secret file.
spike-registry-down:
	{{_spike_cube_docker}}; f={{quote(spike_registry_secrets)}}; if [ -f "$f" ]; then cd spikes/schema-registry && docker compose --env-file "$f" --profile run down -v --remove-orphans; fi
	rm -f {{quote(spike_registry_secrets)}}

# ─── Spike Stackable (#176, separate kind cluster) ───────────────────────────

# Secret file of the spike, for the pods of the spike only.
spike_stackable_secrets := home_directory() / ".config" / "platform" / "stackable-spike.secrets"

# Kubeconfig of the spike cluster. Mode 600, removed by spike-stackable-down.
spike_stackable_kubeconfig := home_directory() / ".config" / "platform" / "stackable-spike.kubeconfig"

# Stackable Data Platform release (latest on https://docs.stackable.tech/home/stable/release-notes/, fetched 2026-12-24). It supports Kubernetes 1.33 to 1.37.
spike_stackable_release := "26.11.0"

# kind node image with Kubernetes 1.36, from the release notes of kind v0.33.0 (fetched 2026-12-24).
spike_stackable_kind_image := "kindest/node:v1.36.4@sha256:099e049362a1526b2db71494e1947aae99bd16290d7c895f2b7ea312e3cbfaed"

# Create the spike secret file with mode 600 when it is missing.
_spike-stackable-secret:
	f={{quote(spike_stackable_secrets)}}; if [ ! -f "$f" ]; then mkdir -p "$(dirname "$f")" && (umask 077 && printf 'STACKABLE_SPIKE_PG_PASSWORD=%s\nSTACKABLE_SPIKE_LAKEKEEPER_PG_PASSWORD=%s\nSTACKABLE_SPIKE_LAKEKEEPER_ENCRYPTION_KEY=%s\n' "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" "$(openssl rand -hex 32)" > "$f"); fi

# Run the Stackable spike on its own kind cluster. The steps run in the given order: up, chain, failover, trino, memory.
spike-stackable-run *steps='up chain failover trino memory': _spike-stackable-secret
	#!/usr/bin/env bash
	set -euo pipefail
	{{_spike_cube_docker}}
	export DOCKER_BUILDKIT=0 COMPOSE_BAKE=false
	{{_spike_trino_ovh_env}}
	set -a; . {{quote(spike_stackable_secrets)}}; set +a
	export STACKABLE_SPIKE_KUBECONFIG={{quote(spike_stackable_kubeconfig)}} STACKABLE_SPIKE_RELEASE={{quote(spike_stackable_release)}} STACKABLE_SPIKE_KIND_IMAGE={{quote(spike_stackable_kind_image)}} STACKABLE_SPIKE_SECRETS={{quote(spike_stackable_secrets)}}
	mkdir -p .data/stackable-spike
	bash spikes/stackable/spike.sh {{steps}}

# Delete the spike cluster, its images and archives, empty stackable-spike/ in the bucket, then remove the secret file and kubeconfig.
spike-stackable-down:
	#!/usr/bin/env bash
	set -uo pipefail
	{{_spike_cube_docker}}
	{{_spike_trino_ovh_env}}
	STACKABLE_SPIKE_KUBECONFIG={{quote(spike_stackable_kubeconfig)}} bash spikes/stackable/spike.sh down
	rc=0
	uv run --no-project --python=3.13 --with=boto3==1.44.21 python spikes/stackable/clean.py || rc=$?
	rm -f {{quote(spike_stackable_secrets)}} {{quote(spike_stackable_kubeconfig)}}
	exit "$rc"

# ─── Spike OpenLakeForge (#602, own Compose project and kind cluster) ────────

# Commit of github.com/openlakeforge/openlakeforge under test. v0.8.0 has no DuckDB or Polars profile for Gold.
spike_openlakeforge_commit := "6f96d68a3e0afe935805f47f24fb13b6bc18748f"

# Secret file of the spike, for its own containers and pods only.
spike_openlakeforge_secrets := home_directory() / ".config" / "platform" / "openlakeforge-spike.secrets"

# Kubeconfig of the spike cluster. Mode 600, removed by spike-openlakeforge-down.
spike_openlakeforge_kubeconfig := home_directory() / ".config" / "platform" / "openlakeforge-spike.kubeconfig"

# The project name is explicit, so COMPOSE_PROJECT_NAME of the caller cannot point the spike at another stack.
_spike_openlakeforge_compose := "docker compose -p srdp-openlakeforge-spike -f spikes/openlakeforge/compose.yml"

# Create the spike secret file with mode 600 when it is missing.
_spike-openlakeforge-secret:
	f={{quote(spike_openlakeforge_secrets)}}; if [ ! -f "$f" ]; then mkdir -p "$(dirname "$f")" && (umask 077 && printf 'OPENLAKEFORGE_SPIKE_PG_USER=spike\nOPENLAKEFORGE_SPIKE_PG_PASSWORD=%s\nOPENLAKEFORGE_SPIKE_LAKEKEEPER_ENCRYPTION_KEY=%s\nOPENLAKEFORGE_SPIKE_S3_ACCESS_KEY_ID=%s\nOPENLAKEFORGE_SPIKE_S3_SECRET_ACCESS_KEY=%s\n' "$(openssl rand -hex 24)" "$(openssl rand -hex 32)" "$(openssl rand -hex 10)" "$(openssl rand -hex 24)" > "$f"); fi

# Clone OpenLakeForge and check out the pinned commit. The test on .git keeps git away from this repository.
_spike-openlakeforge-src:
	#!/usr/bin/env bash
	set -euo pipefail
	src=.data/openlakeforge-spike/src
	[ -d "$src/.git" ] || git clone --quiet https://github.com/openlakeforge/openlakeforge "$src"
	git -C "$src" checkout --quiet --detach {{spike_openlakeforge_commit}}
	head=$(git -C "$src" rev-parse HEAD)
	if [ "$head" != {{spike_openlakeforge_commit}} ]; then
	    echo "$src is at $head, not at {{spike_openlakeforge_commit}}" >&2
	    exit 1
	fi

# Run the OpenLakeForge spike. The default repeats the core, and the steps for the engines and the measurements are in spike.sh. Engine names, pipeline names and numbers belong to the step before them.
spike-openlakeforge-run *steps='lakekeeper up costs pipeline sales_core_pipeline pipeline order_revenue_pipeline maintenance': _spike-openlakeforge-src _spike-openlakeforge-secret
	#!/usr/bin/env bash
	set -euo pipefail
	{{_spike_cube_docker}}
	export DOCKER_BUILDKIT=0 COMPOSE_BAKE=false
	set -a; . {{quote(spike_openlakeforge_secrets)}}; set +a
	export OPENLAKEFORGE_SPIKE_KUBECONFIG={{quote(spike_openlakeforge_kubeconfig)}} OPENLAKEFORGE_SPIKE_SECRETS={{quote(spike_openlakeforge_secrets)}}
	mkdir -p .data/openlakeforge-spike-logs
	set -- {{steps}}
	while [ "$#" -gt 0 ]; do
	    step=("$1")
	    shift
	    while [[ "${1:-}" =~ ^([0-9]+|trino|duckdb|polars|[a-z_]+_pipeline)$ ]]; do
	        step+=("$1")
	        shift
	    done
	    if [ "${step[0]}" = lakekeeper ]; then
	        {{_spike_openlakeforge_compose}} --profile run down -v --remove-orphans
	        {{_spike_openlakeforge_compose}} up -d --wait lakekeeper silo
	        {{_spike_openlakeforge_compose}} --profile run run --rm -T runner
	    else
	        bash spikes/openlakeforge/spike.sh "${step[@]}"
	    fi
	done

# Delete the spike cluster, the Compose project, the host images olf recorded, the work directory, the secret file and the kubeconfig. The logs stay.
spike-openlakeforge-down:
	#!/usr/bin/env bash
	set -euo pipefail
	{{_spike_cube_docker}}
	f={{quote(spike_openlakeforge_secrets)}}
	if [ -f "$f" ]; then set -a; . "$f"; set +a; fi
	# Compose reads every variable of the file, also to remove a project of which the secret file is gone.
	for name in PG_USER PG_PASSWORD LAKEKEEPER_ENCRYPTION_KEY S3_ACCESS_KEY_ID S3_SECRET_ACCESS_KEY; do
	    var="OPENLAKEFORGE_SPIKE_$name"
	    export "$var=${!var:-unused}"
	done
	if [ -f spikes/openlakeforge/spike.sh ]; then
	    OPENLAKEFORGE_SPIKE_KUBECONFIG={{quote(spike_openlakeforge_kubeconfig)}} OPENLAKEFORGE_SPIKE_SECRETS="$f" bash spikes/openlakeforge/spike.sh down
	fi
	{{_spike_openlakeforge_compose}} --profile run down -v --remove-orphans
	work=.data/openlakeforge-spike
	if [ -d "$work" ]; then
	    # olf records each host image that it built, pulled or tagged. Without --force an image in use stays.
	    find "$work" -name olf-host-images.txt -exec cat {} + | sort -u | while read -r image; do
	        docker rmi "$image" || echo "Kept host image $image" >&2
	    done
	    # Go module caches are read-only.
	    chmod -R u+w "$work"
	    rm -rf "$work"
	fi
	rm -f "$f" {{quote(spike_openlakeforge_kubeconfig)}}

# ─── Spike storage access (#164, separate Compose project) ───────────────────

# Secret file of the spike: the keys of the bucket recipe and the Lakekeeper secrets of the Compose project.
spike_access_secrets := home_directory() / ".config" / "platform" / "storage-access-spike.secrets"

# Command prefix that stops a command after a number of seconds, such as `{{_limit}} 60 docker wait x`. macOS has no `timeout`.
_limit := 'perl -e "alarm shift; exec @ARGV"'

# Shell functions that change the file "$secrets" of the caller. The suffix of sed works on Linux and macOS.
_secrets_edit := '''
# Edit the secrets file in place with these sed arguments. The trap removes the copy that sed makes, also after an error or a signal.
edit_secrets() ( trap 'rm -f "$secrets.bak"' EXIT; sed -i.bak "$@" "$secrets" )
# Replace one KEY=value line and keep every other line of the secrets file.
put() { touch "$secrets"; chmod 600 "$secrets"; edit_secrets "/^$1=/d"; printf '%s=%s\n' "$1" "$2" >> "$secrets"; }
'''

# Shell prelude of the access recipes: apply account of platform-dev, refuse the demo project, define put, get and put_layer_keys.
_spike_access_prelude := '''
set -euo pipefail
umask 077
unset OVH_ACCESS_TOKEN OVH_APPLICATION_KEY OVH_APPLICATION_SECRET OVH_CONSUMER_KEY AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_PROFILE
cfg="$HOME/.config/platform"
secrets="$cfg/storage-access-spike.secrets"
mkdir -p "$cfg" && chmod 700 "$cfg"
dev="$cfg/ovhcloud-dev.secrets"
[ -f "$dev" ] || { echo "refuse: $dev not found" >&2; exit 1; }
set -a; . "$dev"; set +a
demo="$cfg/ovhcloud.secrets"
[ -f "$demo" ] || { echo "refuse: $demo not found, so the demo project is unknown" >&2; exit 1; }
demo_project=$(set -a; . "$demo"; printf '%s' "${TF_VAR_service_name:-}")
if [ -z "${TF_VAR_service_name:-}" ] || [ -z "$demo_project" ] || [ "$demo_project" = "$TF_VAR_service_name" ]; then echo "refuse: the spike project is empty or equals the demo project, or a secrets file has no TF_VAR_service_name" >&2; exit 1; fi
export OVH_ENDPOINT=ovh-eu OVH_CLIENT_ID="${OVH_APPLY_CLIENT_ID:?OVH_APPLY_CLIENT_ID missing in $dev, run padc-access first}" OVH_CLIENT_SECRET="${OVH_APPLY_CLIENT_SECRET:?OVH_APPLY_CLIENT_SECRET missing in $dev, run padc-access first}"
unset OVH_PLAN_CLIENT_ID OVH_PLAN_CLIENT_SECRET OVH_APPLY_CLIENT_ID OVH_APPLY_CLIENT_SECRET PADC_PLAN_S3_ACCESS_KEY_ID PADC_PLAN_S3_SECRET_ACCESS_KEY PADC_APPLY_S3_ACCESS_KEY_ID PADC_APPLY_S3_SECRET_ACCESS_KEY
# Print the value of one KEY of the secrets file, or nothing when it is missing.
get() { [ -f "$secrets" ] && sed -n "s/^$1=//p" "$secrets" || true; }
# Write the layer keys of one generation (the current directory is the root) straight from tofu output into the secrets file.
put_layer_keys() { tofu output -json layer_keys | jq -r --arg g "$1" 'to_entries[] | select(.key | endswith("_" + $g)) | [(.key | sub("_" + $g + "$"; "") | ascii_upcase), .value.access_key_id, .value.secret_access_key] | @tsv' | while IFS=$'\t' read -r layer id sec; do put "STORAGE_ACCESS_SPIKE_${layer}_ACCESS_KEY_ID" "$id"; put "STORAGE_ACCESS_SPIKE_${layer}_SECRET_ACCESS_KEY" "$sec"; done; }
''' + _secrets_edit

# Spike #164: create the bucket and one S3 user per layer in platform-dev and write their keys to the spike secret file. Extra arguments go to tofu apply, such as -var list_prefix_condition=false.
spike-access-bucket *args:
	#!/usr/bin/env bash
	{{_spike_access_prelude}}
	cond=true
	case " {{args}} " in *" -var list_prefix_condition=false "*) cond=false;; esac
	cd deploy/opentofu/ovhcloud/storage-access-spike
	tofu init -reconfigure -input=false -backend-config="path=$cfg/ovhcloud-storage-access-spike.tfstate"
	tofu apply -auto-approve -input=false -var 'key_generations=["1"]' {{args}} | sed -E 's/[0-9a-f]{32}/<key>/g'
	put STORAGE_ACCESS_SPIKE_S3_BUCKET "$(tofu output -raw bucket)"
	put STORAGE_ACCESS_SPIKE_S3_ENDPOINT "$(tofu output -raw s3_endpoint)"
	put STORAGE_ACCESS_SPIKE_S3_REGION "$(tofu output -raw s3_region)"
	put STORAGE_ACCESS_SPIKE_SEED_ACCESS_KEY_ID "$(tofu output -raw seed_access_key_id)"
	put STORAGE_ACCESS_SPIKE_SEED_SECRET_ACCESS_KEY "$(tofu output -raw seed_secret_access_key)"
	put_layer_keys 1
	put STORAGE_ACCESS_SPIKE_GENERATION 1
	put STORAGE_ACCESS_SPIKE_LIST_CONDITION "$cond"
	echo "keys written to $secrets"

# Spike #164: rotate the layer keys. Create a second generation, prove the old bronze key still reads, revoke it and time until it is refused.
spike-access-rotate:
	#!/usr/bin/env bash
	{{_spike_access_prelude}}
	SECONDS=0
	n=$(get STORAGE_ACCESS_SPIKE_GENERATION)
	cond=$(get STORAGE_ACCESS_SPIKE_LIST_CONDITION)
	[[ "$n" =~ ^[0-9]+$ ]] || { echo "STORAGE_ACCESS_SPIKE_GENERATION missing or not a number in $secrets, run spike-access-bucket first" >&2; exit 1; }
	case "$cond" in true|false) ;; *) echo "STORAGE_ACCESS_SPIKE_LIST_CONDITION missing or not true or false in $secrets" >&2; exit 1;; esac
	next=$((n + 1))
	cd deploy/opentofu/ovhcloud/storage-access-spike
	tofu init -reconfigure -input=false -backend-config="path=$cfg/ovhcloud-storage-access-spike.tfstate"
	tofu apply -auto-approve -input=false -var "key_generations=[\"$n\",\"$next\"]" -var "list_prefix_condition=$cond" | sed -E 's/[0-9a-f]{32}/<key>/g'
	IFS=$'\t' read -r old_id old_secret <<< "$(tofu output -json layer_keys | jq -r --arg k "bronze_$n" '.[$k] | [.access_key_id, .secret_access_key] | @tsv')"
	: "${old_id:?no old bronze key in the tofu output}" "${old_secret:?no old bronze secret in the tofu output}"
	put_layer_keys "$next"
	put STORAGE_ACCESS_SPIKE_GENERATION "$next"
	just spike-access-run prefix
	export STORAGE_ACCESS_SPIKE_REVOKED_ACCESS_KEY_ID="$old_id" STORAGE_ACCESS_SPIKE_REVOKED_SECRET_ACCESS_KEY="$old_secret" STORAGE_ACCESS_SPIKE_REVOKE_TIMEOUT=120
	just spike-access-run revoked-check
	tofu apply -auto-approve -input=false -var "key_generations=[\"$next\"]" -var "list_prefix_condition=$cond" | sed -E 's/[0-9a-f]{32}/<key>/g'
	# The revoked part times from here, not from its own start after the stack is up.
	export STORAGE_ACCESS_SPIKE_REVOKED_AT=$(date +%s)
	just spike-access-run revoked
	echo "ROTATION steps=8 seconds=$SECONDS"

# Spike #164: destroy everything of the access root in platform-dev, check that its state is empty, and remove its lines from the spike secret file. The Lakekeeper secrets stay.
spike-access-destroy:
	#!/usr/bin/env bash
	{{_spike_access_prelude}}
	n=$(get STORAGE_ACCESS_SPIKE_GENERATION)
	cond=$(get STORAGE_ACCESS_SPIKE_LIST_CONDITION)
	# A failed first apply leaves no file lines behind, and destroy must still clean up.
	n=${n:-1}
	cond=${cond:-true}
	cd deploy/opentofu/ovhcloud/storage-access-spike
	tofu init -reconfigure -input=false -backend-config="path=$cfg/ovhcloud-storage-access-spike.tfstate"
	tofu destroy -auto-approve -input=false -var "key_generations=[\"$n\"]" -var "list_prefix_condition=$cond" | sed -E 's/[0-9a-f]{32}/<key>/g'
	left=$(tofu state list)
	[ -z "$left" ] || { echo "state not empty after destroy: $left" >&2; exit 1; }
	[ ! -f "$secrets" ] || edit_secrets -e '/^STORAGE_ACCESS_SPIKE_S3_/d' -e '/^STORAGE_ACCESS_SPIKE_SEED_/d' -e '/^STORAGE_ACCESS_SPIKE_GENERATION=/d' -e '/^STORAGE_ACCESS_SPIKE_LIST_CONDITION=/d' -e '/^STORAGE_ACCESS_SPIKE_BRONZE_/d' -e '/^STORAGE_ACCESS_SPIKE_SILVER_/d' -e '/^STORAGE_ACCESS_SPIKE_GOLD_/d'
	echo "destroyed, state is empty"

# The bucket and S3 user of the Iceberg spike (#94), read-only here; STS and remote signing write only under storage-access-spike/.
spike_access_iceberg_secrets := home_directory() / ".config" / "platform" / "iceberg-spike.secrets"

# Add the Postgres password and the Lakekeeper key to the spike secret file, each one only when its line is missing.
_spike-access-secret:
	#!/usr/bin/env bash
	set -euo pipefail
	umask 077
	f={{quote(spike_access_secrets)}}
	mkdir -p "$(dirname "$f")"
	touch "$f"
	chmod 600 "$f"
	# A last line without a newline would merge with the appended line.
	if [ -s "$f" ] && [ -n "$(tail -c 1 "$f")" ]; then echo >> "$f"; fi
	grep -q '^STORAGE_ACCESS_SPIKE_PG_PASSWORD=' "$f" || printf 'STORAGE_ACCESS_SPIKE_PG_PASSWORD=%s\n' "$(openssl rand -hex 24)" >> "$f"
	grep -q '^STORAGE_ACCESS_SPIKE_LAKEKEEPER_ENCRYPTION_KEY=' "$f" || printf 'STORAGE_ACCESS_SPIKE_LAKEKEEPER_ENCRYPTION_KEY=%s\n' "$(openssl rand -hex 24)" >> "$f"

# Spike #164: run one part of spike.py from empty volumes: sts, signing, prefix, ducklake, revoked-check, revoked or clean. Logs a RESULT line per case.
spike-access-run part: _spike-access-secret
	#!/usr/bin/env bash
	set -euo pipefail
	{{_spike_cube_docker}}
	part={{quote(part)}}
	compose=(docker compose --env-file {{quote(spike_access_secrets)}})
	case "$part" in
	  sts|signing|clean) compose+=(--env-file {{quote(spike_access_iceberg_secrets)}}) ;;
	  prefix|ducklake|revoked-check|revoked) ;;
	  *) echo "part must be sts, signing, prefix, ducklake, revoked-check, revoked or clean" >&2; exit 2 ;;
	esac
	case "$part" in
	  sts|signing)
	    # Two ids without a secret from the state of #94, read with jq only.
	    state="$HOME/.config/platform/ovhcloud-iceberg-spike.tfstate"
	    user_attribute() { jq -er --arg a "$1" '[.resources[] | select(.type == "ovh_cloud_project_user")][0].instances[0].attributes[$a] | strings' "$state"; }
	    STORAGE_ACCESS_SPIKE_ICEBERG_PROJECT_ID=$(user_attribute service_name)
	    STORAGE_ACCESS_SPIKE_ICEBERG_USER_ID=$(user_attribute id)
	    export STORAGE_ACCESS_SPIKE_ICEBERG_PROJECT_ID STORAGE_ACCESS_SPIKE_ICEBERG_USER_ID
	    ;;
	  *) unset STORAGE_ACCESS_SPIKE_ICEBERG_PROJECT_ID STORAGE_ACCESS_SPIKE_ICEBERG_USER_ID ;;
	esac
	cd spikes/storage-access
	# Start from a fresh install: remove the containers and volumes of an earlier run first.
	"${compose[@]}" --profile run down -v --remove-orphans
	"${compose[@]}" up -d --wait
	"${compose[@]}" --profile run run --rm -T runner "$part"

# Stop the storage access spike stack and remove its volumes. The secret file and the buckets stay.
spike-access-down:
	{{_spike_cube_docker}}; cd spikes/storage-access && STORAGE_ACCESS_SPIKE_PG_PASSWORD=unused STORAGE_ACCESS_SPIKE_LAKEKEEPER_ENCRYPTION_KEY=unused docker compose --profile run down -v --remove-orphans

# ─── Spike DuckLake on S3 (#368, separate Compose project) ───────────────────

# Secret file of the spike: the keys of the bucket recipe and the Postgres password of the Compose project.
spike_ducklake_secrets := home_directory() / ".config" / "platform" / "ducklake-s3-spike.secrets"

# Spike #368: create the bucket and one S3 user in srdp-hhs-dev and write their keys to the spike secret file.
spike-ducklake-bucket:
	#!/usr/bin/env bash
	{{_spike_access_prelude}}
	secrets="$cfg/ducklake-s3-spike.secrets"
	cd deploy/opentofu/ovhcloud/ducklake-s3-spike
	tofu init -reconfigure -input=false -backend-config="path=$cfg/ovhcloud-ducklake-s3-spike.tfstate"
	tofu apply -auto-approve -input=false | sed -E 's/[0-9a-f]{32}/<key>/g'
	put DUCKLAKE_S3_SPIKE_S3_BUCKET "$(tofu output -raw bucket)"
	put DUCKLAKE_S3_SPIKE_S3_ENDPOINT "$(tofu output -raw s3_endpoint)"
	put DUCKLAKE_S3_SPIKE_S3_REGION "$(tofu output -raw s3_region)"
	put DUCKLAKE_S3_SPIKE_ACCESS_KEY_ID "$(tofu output -raw access_key_id)"
	put DUCKLAKE_S3_SPIKE_SECRET_ACCESS_KEY "$(tofu output -raw secret_access_key)"
	echo "keys written to $secrets"

# Add the Postgres password to the spike secret file when its line is missing.
_spike-ducklake-secret:
	#!/usr/bin/env bash
	set -euo pipefail
	umask 077
	f={{quote(spike_ducklake_secrets)}}
	mkdir -p "$(dirname "$f")"
	touch "$f"
	chmod 600 "$f"
	# A last line without a newline would merge with the appended line.
	if [ -s "$f" ] && [ -n "$(tail -c 1 "$f")" ]; then echo >> "$f"; fi
	grep -q '^DUCKLAKE_S3_SPIKE_PG_PASSWORD=' "$f" || printf 'DUCKLAKE_S3_SPIKE_PG_PASSWORD=%s\n' "$(openssl rand -hex 24)" >> "$f"

# Spike #368: run one part of spike.py: maintenance, concurrency, multipart, multipart-check, restore, clients or clean. Logs a RESULT line per case.
spike-ducklake-run part: _spike-ducklake-secret
	#!/usr/bin/env bash
	set -euo pipefail
	{{_spike_cube_docker}}
	part={{quote(part)}}
	case "$part" in
	  maintenance|concurrency|multipart|multipart-check|restore|clients|clean) ;;
	  *) echo "part must be maintenance, concurrency, multipart, multipart-check, restore, clients or clean" >&2; exit 2 ;;
	esac
	compose=(docker compose --env-file {{quote(spike_ducklake_secrets)}})
	cd spikes/ducklake-s3
	# multipart-check only reads S3 and keeps the volumes of the earlier run.
	if [ "$part" != multipart-check ]; then
	  "${compose[@]}" --profile run down -v --remove-orphans
	fi
	"${compose[@]}" up -d --wait
	"${compose[@]}" --profile run run --rm -T runner "$part"

# Spike #368: create the bucket, then run maintenance, concurrency, multipart, restore and clients from empty volumes.
spike-ducklake:
	just spike-ducklake-bucket
	just spike-ducklake-run maintenance
	just spike-ducklake-run concurrency
	just spike-ducklake-run multipart
	just spike-ducklake-run restore
	just spike-ducklake-run clients

# Spike #368: empty the bucket, destroy everything of the root in srdp-hhs-dev, check that its state is empty, and remove its lines from the spike secret file. The Postgres password stays.
spike-ducklake-destroy:
	#!/usr/bin/env bash
	{{_spike_access_prelude}}
	secrets="$cfg/ducklake-s3-spike.secrets"
	# A failed first apply leaves no bucket line behind, and destroy must still clean up.
	if [ -n "$(get DUCKLAKE_S3_SPIKE_S3_BUCKET)" ]; then
	  just spike-ducklake-run clean
	else
	  echo "no bucket in $secrets, clean skipped" >&2
	fi
	cd deploy/opentofu/ovhcloud/ducklake-s3-spike
	tofu init -reconfigure -input=false -backend-config="path=$cfg/ovhcloud-ducklake-s3-spike.tfstate"
	tofu destroy -auto-approve -input=false | sed -E 's/[0-9a-f]{32}/<key>/g'
	left=$(tofu state list)
	[ -z "$left" ] || { echo "state not empty after destroy: $left" >&2; exit 1; }
	[ ! -f "$secrets" ] || edit_secrets -e '/^DUCKLAKE_S3_SPIKE_S3_/d' -e '/^DUCKLAKE_S3_SPIKE_ACCESS_KEY_ID=/d' -e '/^DUCKLAKE_S3_SPIKE_SECRET_ACCESS_KEY=/d'
	echo "destroyed, state is empty"

# Stop the DuckLake S3 spike stack and remove its volumes. The secret file and the bucket stay.
spike-ducklake-down:
	{{_spike_cube_docker}}; cd spikes/ducklake-s3 && DUCKLAKE_S3_SPIKE_PG_PASSWORD=unused docker compose --profile run down -v --remove-orphans

# ─── Spike Iceberg on S3 (#369, separate Compose project) ────────────────────

# Secret file of the spike: the keys of the bucket recipe and the two secrets of the Compose project.
spike_iceberg_secrets := home_directory() / ".config" / "platform" / "iceberg-s3-spike.secrets"

# Spike #369: create the bucket, one owner and two readers in platform-dev and write their keys to the spike secret file.
spike-iceberg-s3-bucket:
	#!/usr/bin/env bash
	{{_spike_access_prelude}}
	secrets="$cfg/iceberg-s3-spike.secrets"
	cd deploy/opentofu/ovhcloud/iceberg-s3-spike
	tofu init -reconfigure -input=false -backend-config="path=$cfg/ovhcloud-iceberg-s3-spike.tfstate"
	tofu apply -auto-approve -input=false 2>&1 | sed -E 's/[0-9a-f]{32}/<key>/g'
	put ICEBERG_S3_SPIKE_BUCKET "$(tofu output -raw bucket)"
	put ICEBERG_S3_SPIKE_ENDPOINT "$(tofu output -raw s3_endpoint)"
	put ICEBERG_S3_SPIKE_REGION "$(tofu output -raw s3_region)"
	put ICEBERG_S3_SPIKE_OWNER_ACCESS_KEY_ID "$(tofu output -raw owner_access_key_id)"
	put ICEBERG_S3_SPIKE_OWNER_SECRET_ACCESS_KEY "$(tofu output -raw owner_secret_access_key)"
	tofu output -json reader_keys | jq -r 'to_entries[] | [(.key | ascii_upcase), .value.access_key_id, .value.secret_access_key] | @tsv' | while IFS=$'\t' read -r reader id sec; do put "ICEBERG_S3_SPIKE_READER_${reader}_ACCESS_KEY_ID" "$id"; put "ICEBERG_S3_SPIKE_READER_${reader}_SECRET_ACCESS_KEY" "$sec"; done
	echo "keys written to $secrets"

# Add the Postgres password and the Lakekeeper encryption key to the spike secret file when a line is missing.
_spike-iceberg-s3-secret:
	#!/usr/bin/env bash
	set -euo pipefail
	umask 077
	f={{quote(spike_iceberg_secrets)}}
	mkdir -p "$(dirname "$f")"
	touch "$f"
	chmod 600 "$f"
	# A last line without a newline would merge with the appended line.
	if [ -s "$f" ] && [ -n "$(tail -c 1 "$f")" ]; then echo >> "$f"; fi
	grep -q '^ICEBERG_S3_SPIKE_PG_PASSWORD=' "$f" || printf 'ICEBERG_S3_SPIKE_PG_PASSWORD=%s\n' "$(openssl rand -hex 24)" >> "$f"
	grep -q '^ICEBERG_S3_SPIKE_LAKEKEEPER_ENCRYPTION_KEY=' "$f" || printf 'ICEBERG_S3_SPIKE_LAKEKEEPER_ENCRYPTION_KEY=%s\n' "$(openssl rand -hex 32)" >> "$f"

# Spike #369: run one part of spike.py (checksums, maintenance, race or clean) from empty volumes. The mode (default, request, both or crc32) sets the checksum variables of checksums. maintenance and race take only both, and clean ignores it.
spike-iceberg-s3-run part mode='both': _spike-iceberg-s3-secret
	#!/usr/bin/env bash
	set -euo pipefail
	part={{quote(part)}}
	mode={{quote(mode)}}
	case "$part" in
	  checksums) ;;
	  maintenance|race) [ "$mode" = both ] || { echo "the mode of $part must be both" >&2; exit 2; } ;;
	  clean) mode=both ;;
	  *) echo "part must be checksums, maintenance, race or clean" >&2; exit 2 ;;
	esac
	# The Java SDK rejects an empty variable, so a mode removes what it does not set.
	unset AWS_REQUEST_CHECKSUM_CALCULATION AWS_RESPONSE_CHECKSUM_VALIDATION ICEBERG_S3_SPIKE_TRINO_CHECKSUM
	case "$mode" in
	  default) ;;
	  request) export AWS_REQUEST_CHECKSUM_CALCULATION=when_required ;;
	  both) export AWS_REQUEST_CHECKSUM_CALCULATION=when_required AWS_RESPONSE_CHECKSUM_VALIDATION=when_required ;;
	  crc32) export ICEBERG_S3_SPIKE_TRINO_CHECKSUM=CRC32 ;;
	  *) echo "mode must be default, request, both or crc32" >&2; exit 2 ;;
	esac
	export ICEBERG_S3_SPIKE_MODE="$mode"
	{{_spike_cube_docker}}
	compose=(docker compose --env-file {{quote(spike_iceberg_secrets)}})
	cd spikes/iceberg-s3
	# clean only talks to S3, so it starts no engine and keeps the volumes.
	if [ "$part" = clean ]; then
	  "${compose[@]}" --profile run run --rm --no-deps -T runner "$part"
	  exit 0
	fi
	"${compose[@]}" --profile run down -v --remove-orphans
	"${compose[@]}" build
	"${compose[@]}" up -d --wait
	# Log the checksum variables that each engine really has, and no other variable.
	for service in trino jobmanager taskmanager sql-gateway; do
	  id=$("${compose[@]}" ps -q "$service")
	  found=$(docker inspect --format '{{{{json .Config.Env}}' "$id" | jq -c '[.[] | select(test("^AWS_.*CHECKSUM"))]')
	  echo "CHECKSUM_ENV $service $found"
	done
	"${compose[@]}" --profile run run --rm -T runner "$part"

# Spike #369: make the tables of both layouts, limit each reader to its own table and read with both keys. Run spike-iceberg-s3-bucket first.
spike-iceberg-s3-layout: _spike-iceberg-s3-secret
	#!/usr/bin/env bash
	{{_spike_access_prelude}}
	# PyArrow reads from OVHcloud only with the response variable. Mode "both" sets the two variables.
	unset ICEBERG_S3_SPIKE_TRINO_CHECKSUM
	export AWS_REQUEST_CHECKSUM_CALCULATION=when_required
	export AWS_RESPONSE_CHECKSUM_VALIDATION=when_required
	export ICEBERG_S3_SPIKE_MODE=both
	{{_spike_cube_docker}}
	compose=(docker compose --env-file {{quote(spike_iceberg_secrets)}})
	root="$PWD/deploy/opentofu/ovhcloud/iceberg-s3-spike"
	log=$(mktemp)
	trap 'rm -f "$log"' EXIT
	cd spikes/iceberg-s3
	"${compose[@]}" --profile run down -v --remove-orphans
	"${compose[@]}" build
	"${compose[@]}" up -d --wait
	"${compose[@]}" --profile run run --rm -T runner tables | tee "$log"
	policy=$(sed -n 's/^POLICY //p' "$log")
	if [ -z "$policy" ] || ! jq -es 'length == 1 and (.[0] | keys == ["default", "hash"])' <<<"$policy" >/dev/null; then
	  echo "the part tables gave no POLICY line for exactly default and hash" >&2
	  exit 1
	fi
	(
	  cd "$root"
	  tofu init -reconfigure -input=false -backend-config="path=$cfg/ovhcloud-iceberg-s3-spike.tfstate"
	  tofu apply -auto-approve -input=false -var "reader_access=$policy" 2>&1 | sed -E 's/[0-9a-f]{32}/<key>/g'
	)
	# The same stack reads the tables, because the catalog lives in its volume.
	"${compose[@]}" --profile run run --rm -T runner layout

# Spike #369: create the bucket, measure layout, checksums per mode, maintenance and the race, then stop the stack. The bucket stays.
spike-iceberg-s3:
	just spike-iceberg-s3-bucket
	just spike-iceberg-s3-layout
	just spike-iceberg-s3-run checksums default
	just spike-iceberg-s3-run checksums request
	just spike-iceberg-s3-run checksums both
	just spike-iceberg-s3-run checksums crc32
	just spike-iceberg-s3-run maintenance
	just spike-iceberg-s3-run race
	just spike-iceberg-s3-down

# Spike #369: stop the stack, empty the bucket, destroy everything of the root in platform-dev, check that its state is empty, and remove its lines from the spike secret file. The two secrets of the Compose project stay.
spike-iceberg-s3-destroy:
	#!/usr/bin/env bash
	{{_spike_access_prelude}}
	secrets="$cfg/iceberg-s3-spike.secrets"
	# A job that still writes would fill the bucket again.
	just spike-iceberg-s3-down
	# A failed first apply leaves no bucket line behind, and destroy must still clean up.
	if [ -n "$(get ICEBERG_S3_SPIKE_BUCKET)" ]; then
	  just spike-iceberg-s3-run clean
	else
	  echo "no bucket in $secrets, clean skipped" >&2
	fi
	cd deploy/opentofu/ovhcloud/iceberg-s3-spike
	tofu init -reconfigure -input=false -backend-config="path=$cfg/ovhcloud-iceberg-s3-spike.tfstate"
	tofu destroy -auto-approve -input=false 2>&1 | sed -E 's/[0-9a-f]{32}/<key>/g'
	left=$(tofu state list)
	[ -z "$left" ] || { echo "state not empty after destroy: $left" >&2; exit 1; }
	[ ! -f "$secrets" ] || edit_secrets -n -e '/^ICEBERG_S3_SPIKE_PG_PASSWORD=/p' -e '/^ICEBERG_S3_SPIKE_LAKEKEEPER_ENCRYPTION_KEY=/p'
	echo "destroyed, state is empty"
	# clean makes the network and the uv-cache volume again.
	just spike-iceberg-s3-down

# Stop the Iceberg S3 spike stack and remove its volumes. The secret file and the bucket stay.
spike-iceberg-s3-down:
	{{_spike_cube_docker}}; cd spikes/iceberg-s3 && ICEBERG_S3_SPIKE_PG_PASSWORD=unused ICEBERG_S3_SPIKE_LAKEKEEPER_ENCRYPTION_KEY=unused docker compose --profile run down -v --remove-orphans

# ─── Production / infra ───────────────────────────────────────────────────────

# Shell prelude of the pad C recipes: validate env, drop ambient credentials, find the secrets file, define put and put_output.
_padc_prelude := '''
set -euo pipefail
case "$env" in dev|stage|prod) ;; *) echo "unknown env '$env', use dev, stage or prod" >&2; exit 1;; esac
unset OVH_ACCESS_TOKEN OVH_APPLICATION_KEY OVH_APPLICATION_SECRET OVH_CONSUMER_KEY AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_PROFILE
cfg="$HOME/.config/platform"
secrets="$cfg/ovhcloud-$env.secrets"
mkdir -p "$cfg" && chmod 700 "$cfg"
# Write a tofu output (the current directory) under a key, without printing it.
put_output() { local v; v=$(tofu output -raw "$2"); put "$1" "$v"; }
''' + _secrets_edit

# Shell function of the pad C recipes that read the marker of a destroy on main (#337).
# destroy_on_main <message> [fetch_message] fetches origin/main and prints the message and exits when the DESTROY file of the env is on it. A failed fetch prints fetch_message and exits.
_padc_destroy_on_main := '''
destroy_on_main() {
  if ! git fetch --quiet origin main; then
    echo "${2:-cannot fetch origin/main, so the DESTROY file of $env is not checked}" >&2
    exit 1
  fi
  if git cat-file -e "origin/main:deploy/opentofu/ovhcloud/lakehouse/envs/$env/DESTROY" 2>/dev/null; then
    echo "$1" >&2
    exit 1
  fi
}
'''

# Shell functions of the recipes that check a plan against the state (#261, #286, #311).
# read_state <file> <message> <command...> writes the state list of the command to the file. A missing state gives an empty file and state_missing=yes. Any other error prints the message and exits.
# guarded_apply <retry> <protected_prefix> <state> [plan args...] plans with the tofu command in the array tf, checks the plan against the state, then applies the saved plan.
# A caller of guarded_apply sets tf and root to the repo root. Every caller sets umask 077.
_tofu_guarded_apply := '''
read_state() {
  local file="$1" message="$2"
  shift 2
  state_missing=no
  # A plan does not save its refresh, so this list still holds an object that the API reports as gone.
  if ! "$@" > "$file" 2> "$file.err"; then
    if grep -qF 'No state file was found' "$file.err"; then
      : > "$file"
      state_missing=yes
    else
      cat "$file.err" >&2
      echo "$message" >&2
      exit 1
    fi
  fi
}
guarded_apply() {
  local retry="$1" prefix="$2" state="$3"
  shift 3
  # The saved plan holds secret values.
  dir=$(mktemp -d)
  trap 'rm -rf "$dir"' EXIT
  read_state "$dir/state" "cannot read the state of $state, nothing was planned or applied" "${tf[@]}" state list
  "${tf[@]}" plan -input=false "$@" -out="$dir/plan.tfplan"
  "${tf[@]}" show -json "$dir/plan.tfplan" > "$dir/plan.json"
  PYTHONPATH="$root/src" uv run --no-project python -m srdp.setup.plan_guard "$dir/state" "$dir/plan.json" "$retry" "$prefix"
  "${tf[@]}" apply -input=false "$dir/plan.tfplan"
}
'''

# Shell lines of _padd-tofu, _padd-kafka-tofu and _ops-lb-tofu that read the backend file of the env and export the region and endpoint of the state bucket.
# A caller sets env and cfg.
_state_bucket_env := '''
backend="$cfg/ovhcloud-$env-backend.hcl"
[ -f "$backend" ] || { echo "$backend not found, run padc-bootstrap" >&2; exit 1; }
region=$(sed -n 's/^region[[:space:]]*=[[:space:]]*"\(.*\)"$/\1/p' "$backend")
endpoint=$(sed -n 's/^[[:space:]]*s3[[:space:]]*=[[:space:]]*"\(.*\)"$/\1/p' "$backend")
export TF_VAR_state_s3_region="${region:?region missing in $backend, run padc-bootstrap}"
export TF_VAR_state_s3_endpoint="${endpoint:?s3 endpoint missing in $backend, run padc-bootstrap}"
'''

# Create the OpenTofu state bucket on OVHcloud, once. Its own state stays in ~/.config/platform. A project such as platform-dev gets its own state and secrets file. Apply a saved plan after the plan guard (#286).
prod-bootstrap project="":
	#!/usr/bin/env bash
	set -euo pipefail
	umask 077
	project={{quote(project)}}
	cfg="$HOME/.config/platform"
	mkdir -p "$cfg" && chmod 700 "$cfg"
	root="$PWD"
	tf=(tofu)
	{{_tofu_guarded_apply}}
	cd deploy/opentofu/ovhcloud/bootstrap
	if [ -z "$project" ]; then
	  retry="just prod-bootstrap"
	  source ../secrets.sh
	  state="$cfg/ovhcloud-bootstrap.tfstate"
	else
	  case "$project" in platform-dev|platform-stage|platform-prod) ;; *) echo "unknown project '$project', use platform-dev, platform-stage or platform-prod" >&2; exit 1;; esac
	  env="${project#platform-}"
	  retry="just padc-bootstrap $env"
	  state="$cfg/ovhcloud-bootstrap-$project.tfstate"
	  # An empty state under the new name creates a second state bucket.
	  old_state="$cfg/ovhcloud-bootstrap-srdp-hhs-$env.tfstate"
	  if [ -e "$old_state" ] && [ ! -e "$state" ]; then echo "refuse: rename $old_state to $state, then run $retry again" >&2; exit 1; fi
	  unset OVH_ACCESS_TOKEN OVH_APPLICATION_KEY OVH_APPLICATION_SECRET OVH_CONSUMER_KEY AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_PROFILE
	  f="$cfg/ovhcloud-$env.secrets"
	  [ -f "$f" ] || { echo "$f not found" >&2; exit 1; }
	  set -a; . "$f"; set +a
	  export OVH_ENDPOINT=ovh-eu OVH_CLIENT_ID="${OVH_APPLY_CLIENT_ID:?OVH_APPLY_CLIENT_ID missing in $f, run padc-access first}" OVH_CLIENT_SECRET="${OVH_APPLY_CLIENT_SECRET:?OVH_APPLY_CLIENT_SECRET missing in $f, run padc-access first}"
	  unset OVH_PLAN_CLIENT_ID OVH_PLAN_CLIENT_SECRET OVH_APPLY_CLIENT_ID OVH_APPLY_CLIENT_SECRET PADC_PLAN_S3_ACCESS_KEY_ID PADC_PLAN_S3_SECRET_ACCESS_KEY PADC_APPLY_S3_ACCESS_KEY_ID PADC_APPLY_S3_SECRET_ACCESS_KEY
	fi
	tofu init -reconfigure -input=false -backend-config="path=$state"
	guarded_apply "$retry" "ovh_cloud_storage_object_bucket." "$PWD"

# Pad C: create the state bucket of one environment and write the apply S3 key, TF_VAR_state_bucket and the backend file.
padc-bootstrap env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	just prod-bootstrap "platform-$env"
	cd deploy/opentofu/ovhcloud/bootstrap
	put_output PADC_APPLY_S3_ACCESS_KEY_ID state_access_key_id
	put_output PADC_APPLY_S3_SECRET_ACCESS_KEY state_secret_access_key
	put_output TF_VAR_state_bucket state_bucket
	backend="$cfg/ovhcloud-$env-backend.hcl"
	printf 'bucket = "%s"\nregion = "%s"\nendpoints = {\n  s3 = "%s"\n}\n' "$(tofu output -raw state_bucket)" "$(tofu output -raw s3_region)" "$(tofu output -raw s3_endpoint)" > "$backend"
	chmod 600 "$backend"
	echo "keys written to $secrets, backend written to $backend"

# Pad C: create the plan and apply accounts of one environment on the vRack in TF_VAR_vrack_id of ovhcloud-<env>.secrets, and write their keys there. Run again after padc-bootstrap. Apply a saved plan after the plan guard (#286).
padc-access env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	# An empty state under the new name creates a second set of accounts.
	old_state="$cfg/ovhcloud-access-srdp-hhs-$env.tfstate"
	new_state="$cfg/ovhcloud-access-platform-$env.tfstate"
	if [ -e "$old_state" ] && [ ! -e "$new_state" ]; then echo "refuse: rename $old_state to $new_state, then run just padc-access $env again" >&2; exit 1; fi
	set -a; . "$cfg/ovhcloud-admin.secrets"; . "$secrets"; set +a
	: "${TF_VAR_vrack_id:?TF_VAR_vrack_id missing in $secrets, set the vRack of the project}"
	export OVH_ENDPOINT=ovh-eu TF_VAR_env="$env"
	root="$PWD"
	tf=(tofu)
	{{_tofu_guarded_apply}}
	cd deploy/opentofu/ovhcloud/lakehouse/access
	tofu init -reconfigure -input=false -backend-config="path=$cfg/ovhcloud-access-platform-$env.tfstate"
	guarded_apply "just padc-access $env" "" "$PWD"
	put_output TF_VAR_vrack_id vrack_id
	put_output TF_VAR_okms_id okms_id
	put_output OVH_PLAN_CLIENT_ID plan_client_id
	put_output OVH_PLAN_CLIENT_SECRET plan_client_secret
	put_output OVH_APPLY_CLIENT_ID apply_client_id
	put_output OVH_APPLY_CLIENT_SECRET apply_client_secret
	put_output OKMS_ID okms_id
	put_output OKMS_REST_ENDPOINT okms_rest_endpoint
	put_output TF_VAR_eso_okms_token eso_okms_token
	put_output INTEGRATION_OKMS_ID integration_okms_id
	put_output INTEGRATION_OKMS_REST_ENDPOINT integration_okms_rest_endpoint
	put_output TF_VAR_integration_eso_okms_token integration_eso_okms_token
	if plan_key=$(tofu output -raw plan_s3_access_key_id 2>/dev/null) && plan_secret=$(tofu output -raw plan_s3_secret_access_key 2>/dev/null); then
	  put PADC_PLAN_S3_ACCESS_KEY_ID "$plan_key"
	  put PADC_PLAN_S3_SECRET_ACCESS_KEY "$plan_secret"
	elif [ -n "${TF_VAR_state_bucket:-}" ]; then
	  echo "tofu output of the plan S3 key failed although TF_VAR_state_bucket is set, check the access state" >&2
	  exit 1
	else
	  echo "plan S3 key follows after padc-bootstrap, run padc-access again"
	fi
	echo "keys written to $secrets"

# Owner recipe of _padc-tofu, _padd-tofu, _padd-kafka-tofu and _ops-lb-tofu. Run tofu in <stack>/envs/<env> (lakehouse, integration or ops-lb) or in integration/envs/<env>-kafka (integration-kafka) with the keys of an account (PLAN or APPLY).
_ovhcloud-tofu stack env account *args:
	#!/usr/bin/env bash
	stack={{quote(stack)}}
	env={{quote(env)}}
	account={{quote(account)}}
	umask 077
	{{_padc_prelude}}
	case "$stack" in
	  lakehouse|integration|ops-lb) root_dir="$stack/envs/$env";;
	  integration-kafka) root_dir="integration/envs/$env-kafka";;
	  *) echo "unknown stack '$stack', use lakehouse, integration, integration-kafka or ops-lb" >&2; exit 1;;
	esac
	set -a; . "$secrets"; set +a
	# Each stack keeps only its own ESO token. The Kafka root and the ops load balancer need none.
	case "$stack" in
	  lakehouse) unset TF_VAR_integration_eso_okms_token;;
	  integration) unset TF_VAR_eso_okms_token;;
	  integration-kafka|ops-lb) unset TF_VAR_eso_okms_token TF_VAR_integration_eso_okms_token;;
	esac
	key_id="OVH_${account}_CLIENT_ID"; key_secret="OVH_${account}_CLIENT_SECRET"
	s3_id="PADC_${account}_S3_ACCESS_KEY_ID"; s3_secret="PADC_${account}_S3_SECRET_ACCESS_KEY"
	export OVH_ENDPOINT=ovh-eu
	export OVH_CLIENT_ID="${!key_id:?$key_id missing in $secrets, run padc-access}" OVH_CLIENT_SECRET="${!key_secret:?$key_secret missing in $secrets, run padc-access}"
	export AWS_ACCESS_KEY_ID="${!s3_id:?$s3_id missing in $secrets, run padc-access}" AWS_SECRET_ACCESS_KEY="${!s3_secret:?$s3_secret missing in $secrets, run padc-access}"
	unset OVH_PLAN_CLIENT_ID OVH_PLAN_CLIENT_SECRET OVH_APPLY_CLIENT_ID OVH_APPLY_CLIENT_SECRET PADC_PLAN_S3_ACCESS_KEY_ID PADC_PLAN_S3_SECRET_ACCESS_KEY PADC_APPLY_S3_ACCESS_KEY_ID PADC_APPLY_S3_SECRET_ACCESS_KEY
	cd "deploy/opentofu/ovhcloud/$root_dir"
	tofu init -reconfigure -input=false -backend-config="$cfg/ovhcloud-$env-backend.hcl" >&2
	tofu {{args}}

# Owner recipe of padc-plan, padc-apply and padc-use-kubeconfig. Run tofu in lakehouse/envs/<env> with the keys of an account (PLAN or APPLY).
_padc-tofu env account *args:
	@just _ovhcloud-tofu lakehouse {{quote(env)}} {{quote(account)}} {{args}}

# Owner recipe of padc-apply, padd-apply, padd-kafka-up and ops-lb-apply. Apply a saved plan with the apply account, and stop when it creates an object from the state again or deletes or replaces a protected object (#261, #483).
_ovhcloud-guarded-apply stack env *plan_args:
	#!/usr/bin/env bash
	stack={{quote(stack)}}
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	# No trailing dot: the prefix covers module.storage and module.storage_per_service.
	case "$stack" in
	  lakehouse) wrapper=_padc-tofu; retry="just padc-apply $env"; prefix="module.storage"; where="lakehouse/envs/$env";;
	  integration) wrapper=_padd-tofu; retry="just padd-apply $env"; prefix=""; where="integration/envs/$env";;
	  integration-kafka) wrapper=_padd-kafka-tofu; retry="just padd-kafka-up $env --yes"; prefix=""; where="integration/envs/$env-kafka";;
	  ops-lb) wrapper=_ops-lb-tofu; retry="just ops-lb-apply $env"; prefix=""; where="ops-lb/envs/$env";;
	  *) echo "unknown stack '$stack', use lakehouse, integration, integration-kafka or ops-lb" >&2; exit 1;;
	esac
	root="$PWD"
	tf=(just "$wrapper" "$env" APPLY)
	{{_tofu_guarded_apply}}
	guarded_apply "$retry" "$prefix" "$where" {{plan_args}}

# Pad C: plan one environment with the plan account.
padc-plan env:
	just _padc-tofu {{quote(env)}} PLAN plan -input=false

# Pad C: apply one environment with the apply account. The first pass builds the cluster, so the second pass can read its nodes for the public load balancer.
# Both passes apply a checked saved plan (#261).
padc-apply env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	{{_padc_prelude}}
	just _ovhcloud-guarded-apply lakehouse "$env" -target=module.cluster
	just _ovhcloud-guarded-apply lakehouse "$env"

# Pad C: write the kubeconfig of one environment to ~/.config/platform/kubeconfig-padc-<env>.yaml
padc-use-kubeconfig env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	f="$cfg/kubeconfig-padc-$env.yaml"
	trap 'rm -f "$f.tmp"' EXIT
	just _padc-tofu {{quote(env)}} PLAN output -raw kubeconfig > "$f.tmp"
	chmod 600 "$f.tmp" && mv "$f.tmp" "$f"
	echo "kubeconfig written to $f"

# Shell lines of _padd-tofu and _padd-kafka-tofu: export the TF_VAR_* of the pad D roots. Needs _padc_prelude first.
_padd_tfvars := _state_bucket_env + '''
# Without set -a: the caller exports only the four TF_VAR_* below. _ovhcloud-tofu loads the secrets file again.
. "$secrets"
export TF_VAR_okms_id="${OKMS_ID:?OKMS_ID missing in $secrets, run padc-access}"
export TF_VAR_integration_okms_id="${INTEGRATION_OKMS_ID:?INTEGRATION_OKMS_ID missing in $secrets, run padc-access}"
[ "$env" != dev ] || : "${TF_VAR_integration_service_name:?TF_VAR_integration_service_name missing in $secrets, set the project ID of platform-demo, then run just padc-access dev}"
'''

# Owner recipe of padd-plan, padd-apply and padd-use-kubeconfig. Run tofu in integration/envs/<env> with both OKMS IDs and the region and endpoint of the state bucket.
_padd-tofu env account *args:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	{{_padd_tfvars}}
	just _ovhcloud-tofu integration {{quote(env)}} {{quote(account)}} {{args}}

# Owner recipe of padd-kafka-plan, padd-kafka-up, padd-kafka-down, padd-down and padd-kafka-probe. Run tofu in integration/envs/dev-kafka with the same TF_VAR_* as _padd-tofu. Only dev has a Kafka root.
_padd-kafka-tofu env account *args:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	[ "$env" = dev ] || { echo "only dev has a Kafka root, got '$env'" >&2; exit 1; }
	{{_padd_tfvars}}
	just _ovhcloud-tofu integration-kafka {{quote(env)}} {{quote(account)}} {{args}}

# Pad D: plan the integration cluster of one environment with the plan account.
padd-plan env:
	just _padd-tofu {{quote(env)}} PLAN plan -input=false

# Pad D: apply the integration cluster of one environment with the apply account. The recipe applies a checked saved plan (#261).
padd-apply env:
	just _ovhcloud-guarded-apply integration {{quote(env)}}

# Pad D: write the kubeconfig of the integration cluster of one environment to ~/.config/platform/kubeconfig-padd-<env>.yaml
padd-use-kubeconfig env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	f="$cfg/kubeconfig-padd-$env.yaml"
	trap 'rm -f "$f.tmp"' EXIT
	just _padd-tofu {{quote(env)}} PLAN output -raw kubeconfig > "$f.tmp"
	chmod 600 "$f.tmp" && mv "$f.tmp" "$f"
	echo "kubeconfig written to $f"

# Owner recipe of ops-lb-apply and ops-lb-down. Run tofu in ops-lb/envs/<env> with the project of platform-demo and the region and endpoint of the state bucket.
_ops-lb-tofu env account *args:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	[ -d "deploy/opentofu/ovhcloud/ops-lb/envs/$env" ] || { echo "no ops-lb root for $env" >&2; exit 1; }
	# Without set -a: _ovhcloud-tofu loads the secrets file again.
	. "$secrets"
	: "${TF_VAR_integration_service_name:?TF_VAR_integration_service_name missing in $secrets, set the project ID of platform-demo, then run just padc-access dev}"
	{{_state_bucket_env}}
	just _ovhcloud-tofu ops-lb {{quote(env)}} {{quote(account)}} {{args}}

# Pad C dev (#236): apply the ops load balancer in platform-demo with the apply account. Run it after every change of the dev nodes, after just padc-apply dev.
ops-lb-apply env:
	just _ovhcloud-guarded-apply ops-lb {{quote(env)}}

# Pad C dev (#236): remove the ops load balancer in platform-demo with the apply account.
ops-lb-down env:
	just _ops-lb-tofu {{quote(env)}} APPLY destroy -input=false -auto-approve

# Pad D: remove the integration cluster of one environment. For dev the cluster runs in platform-demo, and its state stays in the bucket of dev. Stops before any change while ops-lb/envs/<env> has resources. Turn off Kafka if its state has resources, suspend Flux, delete the HelmReleases, wait until no LoadBalancer is left, then destroy. Env PADD_DOWN_LB_TIMEOUT and PADD_DOWN_LB_INTERVAL (seconds) override the wait.
padd-down env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	lb_timeout="${PADD_DOWN_LB_TIMEOUT:-600}"
	lb_interval="${PADD_DOWN_LB_INTERVAL:-10}"
	api_tries=3
	padd="$cfg/kubeconfig-padd-$env.yaml"
	dir=$(mktemp -d)
	trap 'rm -rf "$dir"' EXIT
	{{_tofu_guarded_apply}}
	# The ops load balancer of dev sits on the network of demo, which this run tears down (#236), so it goes first.
	if [ -d "deploy/opentofu/ovhcloud/ops-lb/envs/$env" ]; then
		# The S3 key of the plan account does not reach the state of ops-lb, so the check reads with the apply account.
		read_state "$dir/ops-lb-state" "cannot read the state of ops-lb/envs/$env, padd-down stopped before any change" just _ops-lb-tofu "$env" APPLY state list
		if [ -n "$(cat "$dir/ops-lb-state")" ]; then
			echo "ops-lb/envs/$env still has resources: run just ops-lb-down $env first, then run just padd-down $env again" >&2
			exit 1
		fi
	fi
	# Kafka is on the network of the integration cluster, and its slot drop needs a pod in that cluster, so Kafka goes before the cluster. Only dev has a Kafka root.
	if [ "$env" = dev ]; then
		read_state "$dir/kafka-state" "cannot read the state of integration/envs/dev-kafka, padd-down stopped before any change" just _padd-kafka-tofu "$env" PLAN state list
		[ ! -s "$dir/kafka-state" ] || just padd-kafka-down "$env"
	fi
	# The state tells whether the cluster exists. A failure here stops the recipe, so it never reads as "no cluster".
	state="$(just _padd-tofu "$env" PLAN state list)"
	if grep -q '^module\.cluster\.' <<<"$state"; then
		just padd-use-kubeconfig "$env"
		k() { kubectl --kubeconfig "$padd" "$@"; }
		tries=0
		until k get namespace flux-system >/dev/null; do
			tries=$((tries + 1))
			[ "$tries" -lt "$api_tries" ] || { echo "the API of the integration cluster does not answer, destroy not started" >&2; exit 1; }
			sleep "$lb_interval"
		done
		# Capture first: a failing kubectl must stop the recipe before the suspend.
		monitoring="$(k get kustomization.kustomize.toolkit.fluxcd.io monitoring -n flux-system --ignore-not-found -o name)"
		flux --kubeconfig "$padd" suspend kustomization infra config network apps ${monitoring:+monitoring} -n flux-system
		# Delete every HelmRelease outside flux-system and external-secrets, so its LoadBalancer Service goes away before the destroy.
		releases="$(k get helmreleases -A -o jsonpath='{range .items[*]}{.metadata.namespace} {.metadata.name}{"\n"}{end}')"
		while read -r ns name; do
			case "$ns" in ""|flux-system|external-secrets) continue;; esac
			k delete helmrelease "$name" -n "$ns"
		done <<<"$releases"
		waited=0
		while :; do
			# Capture first: a failing kubectl must stop the recipe, not end the wait.
			types="$(k get svc -A -o jsonpath='{range .items[*]}{.spec.type}{"\n"}{end}')"
			grep -qx LoadBalancer <<<"$types" || break
			if [ "$waited" -ge "$lb_timeout" ]; then
				echo "a LoadBalancer Service is still present after $lb_timeout seconds, destroy not started" >&2
				exit 1
			fi
			sleep "$lb_interval"
			waited=$((waited + lb_interval))
		done
	else
		echo "no integration cluster for $env in the state, skip Flux, HelmRelease and LoadBalancer steps"
	fi
	just _padd-tofu "$env" APPLY destroy -input=false -auto-approve
	echo "integration cluster of $env destroyed. integration/api-address is gone: set TF_VAR_integration_api=false in the secrets file or remove the line, then run just padc-apply $env"

# Pad C: write the generated secrets, the outputs okms_secrets and lake_service_secrets (read with the plan account), the DNS key, the Entra values and the dhi.io pull token of one environment to its Secret Manager (apply account). An existing generated value stays. An OpenTofu path, the DNS key, the Entra values or the pull token with other data gets a new version.
padc-secrets env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	okms_secrets=$(just _padc-tofu "$env" PLAN output -json okms_secrets)
	lake_secrets=$(just _padc-tofu "$env" PLAN output -json lake_service_secrets)
	# printf is a shell builtin, so no secret reaches argv.
	tofu_secrets=$(printf '%s\n' "$okms_secrets" "$lake_secrets" | jq -cs add)
	set -a; . "$secrets"; set +a
	: "${OKMS_ID:?OKMS_ID missing in $secrets, run padc-access}" "${OKMS_REST_ENDPOINT:?OKMS_REST_ENDPOINT missing in $secrets, run padc-access}"
	export OVH_CLIENT_ID="${OVH_APPLY_CLIENT_ID:?OVH_APPLY_CLIENT_ID missing in $secrets, run padc-access}" OVH_CLIENT_SECRET="${OVH_APPLY_CLIENT_SECRET:?OVH_APPLY_CLIENT_SECRET missing in $secrets, run padc-access}"
	unset OVH_PLAN_CLIENT_ID OVH_PLAN_CLIENT_SECRET OVH_APPLY_CLIENT_ID OVH_APPLY_CLIENT_SECRET PADC_PLAN_S3_ACCESS_KEY_ID PADC_PLAN_S3_SECRET_ACCESS_KEY PADC_APPLY_S3_ACCESS_KEY_ID PADC_APPLY_S3_SECRET_ACCESS_KEY TF_VAR_eso_okms_token TF_VAR_integration_eso_okms_token
	printf '%s' "$tofu_secrets" | PYTHONPATH=src uv run --no-project python -m srdp.setup.okms_secrets "$env" "$cfg/ovhcloud-padc-dns.secrets" "$cfg/entra.secrets" "$cfg/entra-user.secrets" "$cfg/dhi.secrets"

# Pad C: print each known Secret Manager path of one environment with its current version, without data (apply account).
padc-secret-paths env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	set -a; . "$secrets"; set +a
	: "${OKMS_ID:?OKMS_ID missing in $secrets, run padc-access}" "${OKMS_REST_ENDPOINT:?OKMS_REST_ENDPOINT missing in $secrets, run padc-access}"
	export OVH_CLIENT_ID="${OVH_APPLY_CLIENT_ID:?OVH_APPLY_CLIENT_ID missing in $secrets, run padc-access}" OVH_CLIENT_SECRET="${OVH_APPLY_CLIENT_SECRET:?OVH_APPLY_CLIENT_SECRET missing in $secrets, run padc-access}"
	unset OVH_PLAN_CLIENT_ID OVH_PLAN_CLIENT_SECRET OVH_APPLY_CLIENT_ID OVH_APPLY_CLIENT_SECRET PADC_PLAN_S3_ACCESS_KEY_ID PADC_PLAN_S3_SECRET_ACCESS_KEY PADC_APPLY_S3_ACCESS_KEY_ID PADC_APPLY_S3_SECRET_ACCESS_KEY TF_VAR_eso_okms_token TF_VAR_integration_eso_okms_token
	PYTHONPATH=src uv run --no-project python -m srdp.setup.okms_paths

# Pad C (#388): measure live which lake layers the S3 key of each service opens (plan account for the outputs). It takes 5 to 20 minutes and removes its test objects at the end. With old_key_file, a JSON file with key-id and secret, it waits until S3 refuses that key for 5 minutes without a break. That takes 5 to 35 minutes.
padc-s3-key-check env old_key_file="":
	#!/usr/bin/env bash
	env={{quote(env)}}
	old_key_file={{quote(old_key_file)}}
	umask 077
	{{_padc_prelude}}
	command=(check)
	if [ -n "$old_key_file" ]; then
	  [ -f "$old_key_file" ] || { echo "$old_key_file not found" >&2; exit 1; }
	  command=(old-key "$old_key_file")
	fi
	s3_host=$(just _padc-tofu "$env" PLAN output -raw s3_host)
	region=$(just _padc-tofu "$env" PLAN output -raw s3_region)
	bucket=$(just _padc-tofu "$env" PLAN output -raw lake_bucket)
	prefix=$(just _padc-tofu "$env" PLAN output -raw lake_prefix)
	services=$(just _padc-tofu "$env" PLAN output -json lake_services)
	service_secrets=$(just _padc-tofu "$env" PLAN output -json lake_service_secrets)
	key_id=$(just _padc-tofu "$env" PLAN output -raw lake_owner_access_key_id)
	secret_key=$(just _padc-tofu "$env" PLAN output -raw lake_owner_secret_access_key)
	export PADC_LAKE_BUCKET="$bucket" PADC_LAKE_ENDPOINT="https://$s3_host" PADC_LAKE_REGION="$region" PADC_LAKE_PREFIX="$prefix"
	export PADC_LAKE_ACCESS_KEY_ID="$key_id" PADC_LAKE_SECRET_ACCESS_KEY="$secret_key" PADC_LAKE_SERVICES="$services" PADC_LAKE_SERVICE_SECRETS="$service_secrets"
	PYTHONPATH=src exec uv run --no-project --with 'boto3==1.44.21' python -m srdp.setup.padc_s3_keys "${command[@]}"

# Pad C (#388): replace the S3 user of one service after its key leaked, with the apply account. The leaked key goes to ~/.config/platform/s3-old-key-<env>-<service>.json. From the apply until the restart the service has no valid key. It runs padc-secrets before the apply too, so a missing file or login stops it before it changes the S3 user. After a stop, run the recipe again. Needs the mesh or the break-glass address. Env PADC_SYNC_TIMEOUT (seconds) overrides the wait for the Secret.
padc-s3-key-replace env service:
	#!/usr/bin/env bash
	env={{quote(env)}}
	service={{quote(service)}}
	umask 077
	{{_padc_prelude}}
	{{_tofu_guarded_apply}}
	replace() { PYTHONPATH=src uv run --no-project python -m srdp.setup.padc_s3_key_replace "$@"; }
	service_secrets() { just _padc-tofu "$env" PLAN output -json lake_service_secrets; }
	kubeconfig="$cfg/kubeconfig-padc-$env.yaml"
	k() { kubectl --kubeconfig "$kubeconfig" -n srdp "$@"; }
	refresh_time() { k get externalsecret "$external_secret" -o 'jsonpath={.status.refreshTime}'; }
	# Every check that can fail before the apply comes first. plan-args also refuses an unknown service.
	limit="${PADC_SYNC_TIMEOUT:-120}"
	# Bash reads a number with a leading zero as octal.
	[[ "$limit" =~ ^[1-9][0-9]*$ ]] || { echo "PADC_SYNC_TIMEOUT must be a number of seconds, got '$limit'" >&2; exit 1; }
	plan_args=$(replace plan-args "$service")
	external_secret="srdp-ducklake-s3-$service"
	case "$service" in hr|cbs-example) deployment="srdp-dagster-user-deployments-$service";; *) deployment="$service";; esac
	[ -f "$kubeconfig" ] || { echo "$kubeconfig not found, run just padc-use-kubeconfig $env" >&2; exit 1; }
	k get externalsecret "$external_secret" -o name >/dev/null \
	  || { echo "cannot read ExternalSecret $external_secret with $kubeconfig, so this run did not change the S3 user of $service, and this run saved no key. Check the mesh, or run just padc-use-kubeconfig $env" >&2; exit 1; }
	# The run after the apply needs the same files, variables and login. Existing generated values stay.
	just padc-secrets "$env" \
	  || { echo "just padc-secrets $env failed, so this run did not change the S3 user of $service, and this run saved no key. Fix the error above and run just padc-s3-key-replace $env $service again" >&2; exit 1; }
	old_key="$cfg/s3-old-key-$env-$service.json"
	current=$(service_secrets) \
	  || { echo "cannot read the output lake_service_secrets of lakehouse/envs/$env, so this run did not change the S3 user of $service, and this run saved no key. An environment without it has no S3 user per service" >&2; exit 1; }
	# printf is a shell builtin, so no secret reaches argv.
	printf '%s' "$current" | replace save "$service" "$old_key"
	# The saved plan holds secret values.
	dir=$(mktemp -d "${TMPDIR:-/tmp}/s3-key.XXXXXX")
	apply_started=no
	finished=no
	on_exit() {
	  rm -rf "$dir"
	  # After Ctrl-C the exit status in this trap can be 0, so it does not show a stop.
	  if [ "$apply_started" = yes ] && [ "$finished" = no ]; then
	    echo "stopped after the start of the apply, so $service may have no valid S3 key. Fix the error and run just padc-s3-key-replace $env $service again" >&2
	  fi
	}
	trap on_exit EXIT
	# Without this trap, a late SIGINT can stop on_exit before its message.
	trap 'exit 130' INT
	read_state "$dir/state" "cannot read the state of lakehouse/envs/$env, so this run did not change the S3 user of $service" just _padc-tofu "$env" APPLY state list
	[ "$state_missing" = no ] || { echo "lakehouse/envs/$env has no state, so there is no S3 user to replace" >&2; exit 1; }
	# Quotes in an address do not survive the nested just calls, and an environment variable does.
	TF_CLI_ARGS_plan="$plan_args" just _padc-tofu "$env" APPLY plan -input=false -out="$dir/plan.tfplan"
	just _padc-tofu "$env" APPLY show -json "$dir/plan.tfplan" > "$dir/plan.json"
	replace check-plan "$env" "$service" "$dir/state" "$dir/plan.json"
	apply_started=yes
	just _padc-tofu "$env" APPLY apply -input=false "$dir/plan.tfplan"
	current=$(service_secrets)
	printf '%s' "$current" | replace is-new "$service" "$old_key"
	just padc-secrets "$env"
	# Each successful sync gives the ExternalSecret a new refreshTime. Read it after padc-secrets, so an earlier sync does not count.
	refreshed_before=$(refresh_time)
	k annotate externalsecret "$external_secret" force-sync="$(date +%s)" --overwrite
	deadline=$((SECONDS + limit))
	while :; do
	  # A failed kubectl gives an empty value, which is not a new sync.
	  refreshed=$(refresh_time) || refreshed=""
	  if [ -n "$refreshed" ] && [ "$refreshed" != "$refreshed_before" ]; then break; fi
	  if [ "$SECONDS" -ge "$deadline" ]; then echo "ExternalSecret $external_secret has no new sync after $limit s" >&2; exit 1; fi
	  sleep 5
	done
	k rollout restart "deployment/$deployment"
	k rollout status "deployment/$deployment" --timeout=10m
	echo "the S3 user of $service is replaced. Now measure until S3 refuses the leaked key:"
	echo "  just padc-s3-key-check $env $old_key"
	finished=yes

# Pad C (#131, #287): create the oauth2-proxy OIDC client in Zitadel, put it in Secret Manager and restart oauth2-proxy. It also sets the Entra IdP and gives demo-user the role hr-reader. Needs the mesh or the break-glass address.
padc-oidc env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	set -a; . "$secrets"; set +a
	: "${OKMS_ID:?OKMS_ID missing in $secrets, run padc-access}" "${OKMS_REST_ENDPOINT:?OKMS_REST_ENDPOINT missing in $secrets, run padc-access}"
	export OVH_CLIENT_ID="${OVH_APPLY_CLIENT_ID:?OVH_APPLY_CLIENT_ID missing in $secrets, run padc-access}" OVH_CLIENT_SECRET="${OVH_APPLY_CLIENT_SECRET:?OVH_APPLY_CLIENT_SECRET missing in $secrets, run padc-access}"
	unset OVH_PLAN_CLIENT_ID OVH_PLAN_CLIENT_SECRET OVH_APPLY_CLIENT_ID OVH_APPLY_CLIENT_SECRET PADC_PLAN_S3_ACCESS_KEY_ID PADC_PLAN_S3_SECRET_ACCESS_KEY PADC_APPLY_S3_ACCESS_KEY_ID PADC_APPLY_S3_SECRET_ACCESS_KEY TF_VAR_eso_okms_token TF_VAR_integration_eso_okms_token
	export KUBECONFIG="$cfg/kubeconfig-padc-$env.yaml"
	domain="$env.hhs.{{padc_zone}}"
	# Zitadel fails on a TLS error at once, so wait until auth.<domain> has a valid certificate.
	cert_wait=900
	deadline=$((SECONDS + cert_wait))
	until curl -sf -o /dev/null "https://auth.$domain/.well-known/openid-configuration"; do
		[ "$SECONDS" -lt "$deadline" ] || { echo "auth.$domain has no valid certificate after $cert_wait s" >&2; exit 1; }
		sleep 10
	done
	client_id="$(PYTHONPATH=src uv run --no-project python -m srdp.setup.padc_oidc srdp "$domain" "$env" | tail -n 1)"
	kubectl -n srdp annotate externalsecret srdp-oauth2-proxy force-sync="$(date +%s)" --overwrite
	# Ready is not enough: the ExternalSecret is Ready with only the cookie secret, so wait for the new client ID.
	deadline=$((SECONDS + 120))
	until [ "$(kubectl -n srdp get secret srdp-oauth2-proxy -o jsonpath='{.data.client-id}' 2>/dev/null | base64 -d 2>/dev/null)" = "$client_id" ]; do
		[ "$SECONDS" -lt "$deadline" ] || { echo "Secret srdp-oauth2-proxy does not carry the new client after 120 s" >&2; exit 1; }
		sleep 5
	done
	kubectl -n srdp rollout restart deployment/srdp-oauth2-proxy

# Pad C (#117): replace the default admin password of OpenMetadata, register the tables and lineage, and start its sensor. Retries for 30 minutes. Needs the mesh or the break-glass address.
padc-openmetadata-setup env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	kubeconfig="$cfg/kubeconfig-padc-$env.yaml"
	[ -f "$kubeconfig" ] || { echo "$kubeconfig not found, run just padc-use-kubeconfig $env" >&2; exit 1; }
	export KUBECONFIG="$kubeconfig"
	PYTHONPATH=src uv run --no-project python -m srdp.setup.padc_openmetadata setup

# Pad C (#117): check that OpenMetadata holds every hr table and the lineage of the platinum table. Needs the mesh or the break-glass address.
padc-check-openmetadata env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	kubeconfig="$cfg/kubeconfig-padc-$env.yaml"
	[ -f "$kubeconfig" ] || { echo "$kubeconfig not found, run just padc-use-kubeconfig $env" >&2; exit 1; }
	export KUBECONFIG="$kubeconfig"
	PYTHONPATH=src uv run --no-project python -m srdp.setup.padc_openmetadata check

# Pad D: fill the integration OKMS domain from the data-platform OKMS domain: the passwords of ods_reader, uc3 and hr_cdc, the secrets of Gravitee, SFTP and SOAP, the dhi.io pull login and the metrics write password. Makes the public SFTP keys and, one time, the SOAP keystores. Needs ssh-keygen and OpenSSL 3.2 or newer.
padd-secrets env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	set -a; . "$secrets"; set +a
	: "${OKMS_ID:?OKMS_ID missing in $secrets, run padc-access}" "${OKMS_REST_ENDPOINT:?OKMS_REST_ENDPOINT missing in $secrets, run padc-access}"
	: "${INTEGRATION_OKMS_ID:?INTEGRATION_OKMS_ID missing in $secrets, run padc-access}" "${INTEGRATION_OKMS_REST_ENDPOINT:?INTEGRATION_OKMS_REST_ENDPOINT missing in $secrets, run padc-access}"
	export OVH_CLIENT_ID="${OVH_APPLY_CLIENT_ID:?OVH_APPLY_CLIENT_ID missing in $secrets, run padc-access}" OVH_CLIENT_SECRET="${OVH_APPLY_CLIENT_SECRET:?OVH_APPLY_CLIENT_SECRET missing in $secrets, run padc-access}"
	unset OVH_PLAN_CLIENT_ID OVH_PLAN_CLIENT_SECRET OVH_APPLY_CLIENT_ID OVH_APPLY_CLIENT_SECRET PADC_PLAN_S3_ACCESS_KEY_ID PADC_PLAN_S3_SECRET_ACCESS_KEY PADC_APPLY_S3_ACCESS_KEY_ID PADC_APPLY_S3_SECRET_ACCESS_KEY TF_VAR_eso_okms_token TF_VAR_integration_eso_okms_token
	uv run python -m srdp.setup.okms_integration

# Image of the padd-netcheck pod: psql 18, curl 8 and OpenBSD nc, pinned by the digest of its multi-arch index.
padd_netcheck_image := "docker.io/wbitt/network-multitool:sha-a180b64-extra@sha256:4f0eb76de357295b7753d809c1f9ef1d8922cb76de288edbb3873aad7bea383d"

# Pad D: check from a pod in the integration cluster what it can and cannot reach (spec #104, section 6), and the mTLS of Kafka while it is on. Needs both kubeconfigs.
padd-netcheck env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	padc="$cfg/kubeconfig-padc-$env.yaml"
	padd="$cfg/kubeconfig-padd-$env.yaml"
	[ -f "$padc" ] || { echo "$padc not found, run padc-use-kubeconfig $env" >&2; exit 1; }
	[ -f "$padd" ] || { echo "$padd not found, run padd-use-kubeconfig $env" >&2; exit 1; }
	ops_lb_ip="$(just _padc-tofu "$env" PLAN output -raw ops_lb_ip)"
	data_api_url="$(kubectl --kubeconfig "$padc" config view --minify -o jsonpath='{.clusters[0].cluster.server}')"
	k_padc() { kubectl --kubeconfig "$padc" "$@"; }
	namespaces="$(k_padc get namespaces -o name)" \
		|| { echo "cannot list the namespaces of the data cluster with $padc: use the mesh or the break-glass /32" >&2; exit 1; }
	nodeport=""
	if grep -qx 'namespace/traefik-private' <<<"$namespaces"; then
		# The namespace exists, so the private Traefik must exist: a missing Service, NodePort or pod is an error.
		service="$(k_padc get service srdp-traefik-private -n traefik-private -o json)" \
			|| { echo "service srdp-traefik-private not found in namespace traefik-private" >&2; exit 1; }
		nodeport="$(jq -r '[.spec.ports[] | select(.port == 443) | .nodePort] | first // empty' <<<"$service")"
		[ -n "$nodeport" ] || { echo "service srdp-traefik-private has no NodePort for port 443" >&2; exit 1; }
		node_name="$(k_padc get pods -n traefik-private -l app.kubernetes.io/name=traefik --field-selector=status.phase=Running -o jsonpath='{.items[0].spec.nodeName}')" \
			|| { echo "cannot read the Traefik pod in namespace traefik-private" >&2; exit 1; }
		[ -n "$node_name" ] || { echo "no Traefik pod found in namespace traefik-private" >&2; exit 1; }
		data_node_ip="$(k_padc get node "$node_name" -o jsonpath='{.status.addresses[?(@.type=="InternalIP")].address}')" \
			|| { echo "cannot read node $node_name of the data cluster" >&2; exit 1; }
	else
		echo "namespace traefik-private does not exist, the NodePort check is skipped and the first node is the target"
		data_node_ip="$(k_padc get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}')" \
			|| { echo "cannot read the nodes of the data cluster with $padc: use the mesh or the break-glass /32" >&2; exit 1; }
	fi
	[ -n "$data_node_ip" ] || { echo "no InternalIP found for the data cluster node" >&2; exit 1; }
	targets="$(jq -cn --arg api "https://api.$env.hhs.{{padc_zone}}/persons" --arg node "$data_node_ip" --arg lb "$ops_lb_ip" --arg server "$data_api_url" --arg port "$nodeport" \
		'{api_url: $api, data_node_ip: $node, ops_lb_ip: $lb, data_api_url: $server, traefik_nodeport: (if $port == "" then null else ($port | tonumber) end), kafka_bootstrap: null}')"
	pod=padd-netcheck
	k() { kubectl --kubeconfig "$padd" -n integration "$@"; }
	# The Secret kafka-verify exists only while Kafka is on.
	verify="$(k get secret kafka-verify --ignore-not-found -o jsonpath='{.metadata.name}={.data.bootstrap}')"
	if [ -z "$verify" ]; then
	  echo "Secret kafka-verify does not exist, so Kafka is off and the Kafka checks are skipped"
	else
	  bootstrap="$(printf '%s' "${verify#*=}" | base64 -d)"
	  [ -n "$bootstrap" ] || { echo "Secret kafka-verify has no bootstrap" >&2; exit 1; }
	  targets="$(jq -c --arg bootstrap "$bootstrap" '.kafka_bootstrap = $bootstrap' <<<"$targets")"
	fi
	trap 'k delete pod "$pod" --ignore-not-found >/dev/null' EXIT
	k delete pod "$pod" --ignore-not-found >/dev/null
	k apply -f - <<EOF
	apiVersion: v1
	kind: Pod
	metadata:
	  name: $pod
	  namespace: integration
	  labels:
	    app.kubernetes.io/name: padd-netcheck
	spec:
	  restartPolicy: Never
	  terminationGracePeriodSeconds: 1
	  activeDeadlineSeconds: 900
	  automountServiceAccountToken: false
	  securityContext:
	    runAsNonRoot: true
	    runAsUser: 65534
	    runAsGroup: 65534
	    seccompProfile:
	      type: RuntimeDefault
	  containers:
	    - name: netcheck
	      image: {{padd_netcheck_image}}
	      resources:
	        requests: {cpu: 10m, memory: 32Mi}
	        limits: {cpu: 200m, memory: 128Mi}
	      command: ["sleep", "900"]
	      envFrom:
	        - secretRef:
	            name: integration-db
	      securityContext:
	        allowPrivilegeEscalation: false
	        readOnlyRootFilesystem: true
	        capabilities:
	          drop: ["ALL"]
	      volumeMounts:
	        - name: pg-ca
	          mountPath: /etc/pg
	          readOnly: true
	        - name: kafka
	          mountPath: /etc/kafka
	          readOnly: true
	  volumes:
	    - name: pg-ca
	      secret:
	        secretName: integration-db
	        items:
	          - key: ca.crt
	            path: ca.crt
	    - name: kafka
	      secret:
	        secretName: kafka-verify
	        optional: true
	EOF
	k wait --for=condition=Ready "pod/$pod" --timeout=180s
	uv run python -m srdp.setup.padd_netcheck "$padd" "$pod" "$targets"

# Kafka of dev costs this many euros per month without VAT while it is on. Source: research note #165, question 4.
padd_kafka_price := "609,26"

# Deployment of the hr code location in the data cluster.
padc_hr_deployment := "srdp-dagster-user-deployments-hr"

# The ExternalSecrets and Secrets of Kafka in namespace integration of the integration cluster, and in namespace srdp of the data cluster.
padd_kafka_secrets := "kafka-cdc-connect kafka-uc3 kafka-camel-soap kafka-verify"
# The integration layer in one cluster has the same Secrets in the namespace of the release. Only the access check of the test set reads kafka-subscriber.
padc_kafka_secrets := "kafka-cdc-reader kafka-publisher kafka-lineage kafka-subscriber"

# Shell lines of the recipes that turn Kafka on or off or check the chain. Needs _padc_prelude first. Refuses every env but dev and finds both kubeconfigs.
# ki and kd run kubectl in namespace integration of the integration cluster and in namespace srdp of the data cluster.
# hr_exec <seed command> runs a seed command in the hr Deployment. restart_hr restarts that Deployment and waits for it.
# reconcile_integration lets Flux apply the HelmRelease integration now. It fails when the upgrade fails.
# The functions of _integration_jobs come with it. Env PADD_JOB_TIMEOUT (seconds) is the limit of wait_job.
_padd_chain := '''
[ "$env" = dev ] || { echo "only dev has a Kafka root, got '$env'" >&2; exit 1; }
padc="$cfg/kubeconfig-padc-$env.yaml"
padd="$cfg/kubeconfig-padd-$env.yaml"
[ -f "$padc" ] || { echo "$padc not found, run just padc-use-kubeconfig $env" >&2; exit 1; }
[ -f "$padd" ] || { echo "$padd not found, run just padd-use-kubeconfig $env" >&2; exit 1; }
interval="${PADD_KAFKA_INTERVAL:-5}"
ki() { kubectl --kubeconfig "$padd" -n integration "$@"; }
kd() { kubectl --kubeconfig "$padc" -n srdp "$@"; }
hr_exec() { kd exec "deploy/$hr" -c dagster-user-deployments -- python -m seed "$1"; }
restart_hr() {
  kd rollout restart "deployment/$hr"
  kd rollout status "deployment/$hr" --timeout=600s
}
# After a failed upgrade helm-controller tries no more, so --reset clears its failure count. The HelmRelease has a time limit of 20 minutes, and the wait of flux must be longer.
reconcile_integration() { flux --kubeconfig "$padd" reconcile helmrelease integration -n integration --reset --timeout=21m; }
job_timeout="${PADD_JOB_TIMEOUT:-600}"
ready_hint="Is Kafka on? Run just padd-kafka-up $env"
''' + _integration_jobs

# Shell lines that start Jobs in namespace integration and send one SOAP message. Pad D and _cluster-soap-send share them.
# Needs ki, which runs kubectl in that namespace, interval and job_timeout in seconds, and ready_hint, the advice for a Deployment without a ready pod.
# require_ready <deployment> <seconds> <message> waits for a ready pod, or prints the message and stops the recipe.
# start_job <cronjob> <job> starts a Job from a suspended CronJob and prints the creation time of the API server.
# wait_job <job> waits until a Job is complete. A failed Job, a kubectl error or the limit job_timeout stops the recipe.
# send_soap <seconds> waits for camel-soap, sends one message, and stops the recipe when the topic has no event from the send or later.
_integration_jobs := '''
# A Deployment with 0 replicas is Available, so wait for a ready pod.
require_ready() {
  ki wait --for=jsonpath='{.status.readyReplicas}'=1 "deployment/$1" --timeout="$2s" \
    || { echo "$1 is not ready, $3. $ready_hint" >&2; exit 1; }
}
start_job() { ki create job "--from=cronjob/$1" "$2" -o jsonpath='{.metadata.creationTimestamp}'; }
wait_job() {
  local limit="$job_timeout" conditions
  local deadline=$((SECONDS + limit))
  while :; do
    # Capture first: a failing kubectl must stop the recipe, not end the wait.
    conditions="$(ki get job "$1" -o jsonpath='{range .status.conditions[?(@.status=="True")]}{.type}{"\n"}{end}')"
    if grep -qx Complete <<<"$conditions"; then return 0; fi
    if grep -qx Failed <<<"$conditions"; then
      echo "job $1 failed, read its log with kubectl -n integration logs job/$1" >&2
      exit 1
    fi
    if [ "$SECONDS" -ge "$deadline" ]; then echo "job $1 is not complete after $limit seconds" >&2; exit 1; fi
    sleep "$interval"
  done
}
send_soap() {
  # The readiness probe of camel-soap checks the port that soap-stub sends to.
  require_ready camel-soap "$1" "nothing was sent"
  local epoch created skew_ms start_ms log latest
  epoch="$(date +%s)"
  created="$(start_job soap-stub "soap-send-$epoch")"
  # The producer in camel-soap sets the timestamp with the clock of its node. The start is the time that the API server gave the Job, so the clock of this host plays no part.
  # The allowance covers a skew of at most 5 seconds between both clocks. kafka-verify waits 15 seconds after the last event, so within that skew the event of an earlier complete run does not count.
  skew_ms=5000
  start_ms="$(jq -ern --arg created "$created" --argjson skew "$skew_ms" '($created | fromdateiso8601) * 1000 - $skew')" \
    || { echo "job soap-send-$epoch has no creation time" >&2; exit 1; }
  wait_job "soap-send-$epoch"
  start_job kafka-verify "soap-verify-$epoch" >/dev/null
  wait_job "soap-verify-$epoch"
  # kafka-verify exits 0 without a message, so only a timestamp counts.
  log="$(ki logs "job/soap-verify-$epoch")"
  latest="$(sed -nE 's/^(CreateTime|LogAppendTime):([0-9]+).*/\2/p' <<<"$log" | sort -n | tail -n 1)"
  if [ -z "$latest" ] || [ "$latest" -lt "$start_ms" ]; then
    echo "no new message on srdp.hr.contract.changed: the last timestamp is ${latest:-absent}, the send started at $start_ms (ms, $skew_ms ms allowed for clock skew)" >&2
    exit 1
  fi
  echo "new message on srdp.hr.contract.changed with timestamp $latest ms, the send started at $start_ms ms"
}
'''

# Pad D: turn on the managed Kafka of dev, which costs padd_kafka_price per month. Needs --yes; --issue <number> puts the price and the start time on that issue.
# Apply, check the port, sync the Secrets, start or restart the Kafka workloads, reset the CDC generation and restart hr. Env PADD_KAFKA_SECRETS_TIMEOUT, PADD_KAFKA_CONNECT_TIMEOUT, PADD_KAFKA_ROLLOUT_TIMEOUT and PADD_KAFKA_INTERVAL (seconds) override the waits.
padd-kafka-up env *flags:
	#!/usr/bin/env bash
	env={{quote(env)}}
	hr={{quote(padc_hr_deployment)}}
	umask 077
	{{_padc_prelude}}
	{{_padd_chain}}
	usage() { echo "usage: just padd-kafka-up dev --yes [--issue <number>]" >&2; exit 1; }
	yes=no
	issue=""
	read -ra flags <<<{{quote(flags)}}
	set -- ${flags[@]+"${flags[@]}"}
	while [ "$#" -gt 0 ]; do
	  case "$1" in
	    --yes) yes=yes; shift;;
	    --issue) [[ "${2:-}" =~ ^[0-9]+$ ]] || usage; issue="$2"; shift 2;;
	    *) usage;;
	  esac
	done
	echo "the managed Kafka of dev costs EUR {{padd_kafka_price}} per month without VAT (note #165, question 4)"
	[ "$yes" = yes ] || { echo "nothing was changed: add --yes to accept the price" >&2; exit 1; }
	# Every check that can fail before the paid apply comes first.
	for tool in kubectl flux ${issue:+gh}; do
	  command -v "$tool" >/dev/null || { echo "$tool not found, nothing was changed" >&2; exit 1; }
	done
	policy_port="$(just _padd-tofu "$env" PLAN output -raw kafka_port)" && [[ "$policy_port" =~ ^[0-9]+$ ]] \
	  || { echo "cannot read the output kafka_port of integration/envs/$env, which the network policy uses. Nothing was changed: run just padd-apply $env with that output first" >&2; exit 1; }
	# Each successful sync gives an ExternalSecret a new refreshTime, so a Secret of an earlier Kafka does not count.
	refresh_times() { local k="$1"; shift; "$k" get externalsecrets.external-secrets.io "$@" -o jsonpath='{range .items[*]}{.metadata.name}={.status.refreshTime}{"\n"}{end}'; }
	{ refresh_times ki {{padd_kafka_secrets}} && refresh_times kd {{padc_kafka_secrets}}; } >/dev/null \
	  || { echo "cannot read the ExternalSecrets of Kafka in both clusters. Nothing was changed: check the API of the cluster and the Flux Kustomization apps first" >&2; exit 1; }
	trap '[ "$?" = 0 ] || echo "padd-kafka-up stopped. Kafka may be on and cost EUR {{padd_kafka_price}} per month: fix the error and run the recipe again, or run just padd-kafka-down dev" >&2' EXIT
	started="$(date -u '+%Y-%m-%d %H:%M UTC')"
	just _ovhcloud-guarded-apply integration-kafka "$env"
	port="$(just _padd-kafka-tofu "$env" PLAN output -raw kafka_port)"
	if [ "$port" != "$policy_port" ]; then
	  echo "Kafka listens on port '$port', but kafka_port of integration/envs/$env is $policy_port, so the network policy blocks Kafka" >&2
	  exit 1
	fi
	wait_secrets() {
	  local k="$1" before="$2" limit="${PADD_KAFKA_SECRETS_TIMEOUT:-120}" now present name line missing
	  local deadline=$((SECONDS + limit))
	  shift 2
	  while :; do
	    now="$(refresh_times "$k" "$@")"
	    present="$("$k" get secrets -o name)"
	    missing=""
	    for name in "$@"; do
	      line="$(grep "^$name=." <<<"$now" || true)"
	      if [ -z "$line" ] || grep -qxF "$line" <<<"$before" || ! grep -qx "secret/$name" <<<"$present"; then missing="$name"; break; fi
	    done
	    [ -n "$missing" ] || return 0
	    if [ "$SECONDS" -ge "$deadline" ]; then echo "Secret $missing is not synced after $limit seconds, read the status of its ExternalSecret" >&2; exit 1; fi
	    sleep "$interval"
	  done
	}
	integration_before="$(refresh_times ki {{padd_kafka_secrets}})"
	data_before="$(refresh_times kd {{padc_kafka_secrets}})"
	ki annotate externalsecrets.external-secrets.io {{padd_kafka_secrets}} "force-sync=$(date +%s)" --overwrite
	kd annotate externalsecrets.external-secrets.io {{padc_kafka_secrets}} "force-sync=$(date +%s)" --overwrite
	wait_secrets ki "$integration_before" {{padd_kafka_secrets}}
	wait_secrets kd "$data_before" {{padc_kafka_secrets}}
	ki apply -f - <<EOF
	apiVersion: v1
	kind: ConfigMap
	metadata:
	  name: integration-kafka-replicas
	  namespace: integration
	data:
	  values.yaml: |
	    {kafkaConnect: {replicas: 1}, uc3: {replicas: 1}, camelSoap: {replicas: 1}}
	EOF
	reconcile_integration
	# A rerun can replace a user while the ConfigMap stays the same, and a running client keeps its old certificate.
	ki rollout restart deployment/kafka-connect deployment/uc3 deployment/camel-soap
	# Ready of the HelmRelease says nothing about pods (disableWait), so ask the connector itself.
	connect_limit="${PADD_KAFKA_CONNECT_TIMEOUT:-600}"
	deadline=$((SECONDS + connect_limit))
	until health="$(ki exec deploy/kafka-connect -- bash /usr/local/lib/kafka-connect/health.sh 2>&1)"; do
	  if [ "$SECONDS" -ge "$deadline" ]; then echo "connector hr-source-cdc does not run after $connect_limit seconds: ${health##*$'\n'}" >&2; exit 1; fi
	  sleep "$interval"
	done
	# The health check can reach the old pod of kafka-connect while it stops, so its rollout counts too.
	for name in kafka-connect uc3 camel-soap; do
	  ki rollout status "deployment/$name" --timeout="${PADD_KAFKA_ROLLOUT_TIMEOUT:-300}s" \
	    || { echo "$name does not run after its restart, read its log with kubectl -n integration logs deployment/$name" >&2; exit 1; }
	done
	hr_exec cdc-reset || { echo "the reset of the CDC generation failed, so hr is not restarted" >&2; exit 1; }
	restart_hr
	if [ -n "$issue" ]; then
	  gh issue comment "$issue" --body "$(printf 'De managed Kafka van dev staat aan sinds %s. De prijs is € %s per maand zonder btw (notitie #165, vraag 4). Zet hem uit met `just padd-kafka-down dev`.' "$started" {{quote(padd_kafka_price)}})"
	fi
	echo "Kafka of $env is on since $started and costs EUR {{padd_kafka_price}} per month. Turn it off with just padd-kafka-down $env"

# Pad D: turn off the managed Kafka of dev. Stop the Kafka workloads, drop the replication slot, destroy Kafka, delete its Secrets and restart hr. A second run is safe.
# Without the slot drop the managed Postgres keeps its WAL until the disk is full, so a failed drop stops the recipe before the destroy. Env PADD_KAFKA_DOWN_TIMEOUT and PADD_KAFKA_INTERVAL (seconds) override the wait for the pods.
padd-kafka-down env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	hr={{quote(padc_hr_deployment)}}
	umask 077
	{{_padc_prelude}}
	{{_padd_chain}}
	{{_tofu_guarded_apply}}
	dir=$(mktemp -d)
	pod=""
	kafka_on=no
	cleanup() {
	  local rc=$?
	  [ -z "$pod" ] || ki delete pod "$pod" --ignore-not-found >/dev/null || echo "WARNING: pod $pod may remain in the integration cluster" >&2
	  rm -rf "$dir"
	  [ "$rc" = 0 ] || [ "$kafka_on" = no ] || echo "padd-kafka-down stopped. Kafka may still be on and cost EUR {{padd_kafka_price}} per month: fix the error and run just padd-kafka-down $env again" >&2
	}
	trap cleanup EXIT
	read_state "$dir/state" "cannot read the state of integration/envs/$env-kafka, nothing was changed" just _padd-kafka-tofu "$env" PLAN state list
	[ ! -s "$dir/state" ] || kafka_on=yes
	ki delete configmap integration-kafka-replicas --ignore-not-found
	# Helm sets the Deployments to 0 replicas before it runs the hook gravitee-setup. So a failed upgrade can still stop the pods, and only the pods decide.
	reconcile_integration \
	  || echo "WARNING: Flux did not reconcile the HelmRelease integration. The recipe goes on when no pod of kafka-connect is left" >&2
	limit="${PADD_KAFKA_DOWN_TIMEOUT:-300}"
	deadline=$((SECONDS + limit))
	while :; do
	  # Capture first: a failing kubectl must stop the recipe, not end the wait.
	  pods="$(ki get pods -l app=kafka-connect -o name)"
	  [ -n "$pods" ] || break
	  if [ "$SECONDS" -ge "$deadline" ]; then
	    echo "a pod of kafka-connect is still present after $limit seconds, so the replication slot is in use. Follow \"Remove Kafka by hand\" in docs/06-deployment.md when a second run stops here too" >&2
	    exit 1
	  fi
	  sleep "$interval"
	done
	slot_pod() {
	cat <<MANIFEST
	apiVersion: v1
	kind: Pod
	metadata:
	  name: $pod
	  namespace: integration
	  labels:
	    app.kubernetes.io/name: $pod
	spec:
	  restartPolicy: Never
	  terminationGracePeriodSeconds: 1
	  activeDeadlineSeconds: 600
	  automountServiceAccountToken: false
	  securityContext:
	    runAsNonRoot: true
	    runAsUser: 65534
	    runAsGroup: 65534
	    seccompProfile:
	      type: RuntimeDefault
	  containers:
	    - name: slot
	      image: {{padd_netcheck_image}}
	      resources:
	        requests: {cpu: 10m, memory: 32Mi}
	        limits: {cpu: 200m, memory: 128Mi}
	      command: ["sleep", "600"]
	      env:
	        - {name: PGHOST, valueFrom: {secretKeyRef: {name: integration-db, key: PGHOST}}}
	        - {name: PGPORT, valueFrom: {secretKeyRef: {name: integration-db, key: PGPORT}}}
	        - {name: PGPASSWORD, valueFrom: {secretKeyRef: {name: integration-db, key: HR_CDC_PASSWORD}}}
	        - {name: PGUSER, value: hr_cdc}
	        - {name: PGDATABASE, value: hr}
	        - {name: PGSSLMODE, value: verify-full}
	        - {name: PGSSLROOTCERT, value: /etc/pg/ca.crt}
	      securityContext:
	        allowPrivilegeEscalation: false
	        readOnlyRootFilesystem: true
	        capabilities:
	          drop: ["ALL"]
	      volumeMounts:
	        - name: pg-ca
	          mountPath: /etc/pg
	          readOnly: true
	  volumes:
	    - name: pg-ca
	      secret:
	        secretName: integration-db
	        items:
	          - key: ca.crt
	            path: ca.crt
	MANIFEST
	}
	slot_sql="SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name = 'hr_cdc'"
	pod=padd-kafka-slot
	if ! { ki delete pod "$pod" --ignore-not-found >/dev/null \
	  && slot_pod | ki apply -f - >/dev/null \
	  && ki wait --for=condition=Ready "pod/$pod" --timeout=180s \
	  && ki exec "$pod" -- psql -X -v ON_ERROR_STOP=1 -tAc "$slot_sql"; }; then
	  echo "the replication slot hr_cdc is not dropped, so Kafka is not destroyed. Run this SQL as role hr_cdc in database hr, or run the recipe again:" >&2
	  echo "$slot_sql" >&2
	  exit 1
	fi
	if [ "$kafka_on" = yes ]; then
	  just _padd-kafka-tofu "$env" APPLY destroy -input=false -auto-approve
	  kafka_on=no
	else
	  echo "integration/envs/$env-kafka has no resources, skip the destroy"
	fi
	# ESO keeps the Secrets (deletionPolicy Retain), and hr reads Kafka as long as they exist.
	ki delete secrets {{padd_kafka_secrets}} --ignore-not-found
	kd delete secrets {{padc_kafka_secrets}} --ignore-not-found
	restart_hr
	remaining="$(just _padd-tofu "$env" PLAN state list)"
	echo "Kafka of $env is off. These resources of integration/envs/$env still exist:"
	echo "${remaining:-none}"

# Pad D: send one signed SOAP message in dev, and check as the Kafka user verify that srdp.hr.contract.changed has an event with a timestamp from the send or later, with 5 seconds for clock skew. The check reads only timestamps, so it does not show which message made that event. Env PADD_SOAP_READY_TIMEOUT and PADD_JOB_TIMEOUT (seconds) override the waits.
padd-soap-send env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	{{_padd_chain}}
	send_soap "${PADD_SOAP_READY_TIMEOUT:-300}"

# Pad D: deliver the failed UC3 events of dev again, with one Job from the CronJob uc3-replay. Env PADD_JOB_TIMEOUT (seconds) overrides the wait.
padd-uc3-replay env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	{{_padd_chain}}
	job="uc3-replay-$(date +%s)"
	start_job uc3-replay "$job" >/dev/null
	wait_job "$job"
	echo "job $job is complete"

# Pad D: change one surname in the HR source of dev, and wait until a new .csv with its .done file is on the SFTP receiver. Prints the name and the number of lines. The check does not read the file, so it does not show that the file holds the changed surname. Env PADD_UC3_READY_TIMEOUT, PADD_UC3_CHECK_TIMEOUT and PADD_UC3_CHECK_INTERVAL (seconds) override the waits.
padd-uc3-check env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	hr={{quote(padc_hr_deployment)}}
	umask 077
	{{_padc_prelude}}
	{{_padd_chain}}
	for name in kafka-connect uc3; do
	  require_ready "$name" "${PADD_UC3_READY_TIMEOUT:-60}" "the source was not changed"
	done
	upload=/srv/sftp/upload/hr
	list() { ki exec deploy/uc3-sftp-receiver -- ls -1 "$upload"; }
	before="$(list)"
	hr_exec cdc-toggle
	# The schedule of the chain runs every ten minutes.
	limit="${PADD_UC3_CHECK_TIMEOUT:-1200}"
	deadline=$((SECONDS + limit))
	new=""
	while :; do
	  # Capture first: a failing kubectl must stop the recipe, not end the wait.
	  now="$(list)"
	  while read -r file; do
	    case "$file" in *.csv) ;; *) continue;; esac
	    if ! grep -qxF "$file" <<<"$before" && grep -qxF "$file.done" <<<"$now"; then new="$file"; fi
	  done <<<"$now"
	  [ -z "$new" ] || break
	  if [ "$SECONDS" -ge "$deadline" ]; then echo "no new .csv with a .done after $limit seconds" >&2; exit 1; fi
	  sleep "${PADD_UC3_CHECK_INTERVAL:-15}"
	done
	count="$(ki exec deploy/uc3-sftp-receiver -- wc -l "$upload/$new")"
	echo "UC3 delivered $new with ${count%% *} lines"

# Pad D: plan the managed Kafka of dev with the plan account.
padd-kafka-plan env:
	just _padd-kafka-tofu {{quote(env)}} PLAN plan -input=false

# Image of the Java client pod of padd-kafka-probe: the public Apache Kafka 4.4.0 image, pinned by digest. It is not the Connect base image, because dhi.io needs a login that the clusters do not have.
padd_kafka_client_image := "docker.io/apache/kafka:4.4.0@sha256:833b867a9585a141da455dc2b57431c65cbccb27f11c91f694444cca9f777e0f"

# Pad D: probe the mTLS listener of the managed Kafka of dev from a pod in each cluster, and with the Java client (PEM keystore) from the integration cluster. Pods run in the default namespace, which has no egress policy, so the probe measures the network only. Needs both kubeconfigs. Prints no certificate or key.
padd-kafka-probe env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	padc="$cfg/kubeconfig-padc-$env.yaml"
	padd="$cfg/kubeconfig-padd-$env.yaml"
	[ -f "$padc" ] || { echo "$padc not found, run padc-use-kubeconfig $env" >&2; exit 1; }
	[ -f "$padd" ] || { echo "$padd not found, run padd-use-kubeconfig $env" >&2; exit 1; }
	dir=$(mktemp -d)
	name=padd-kafka-probe
	k() { local cfg_file="$1"; shift; kubectl --kubeconfig "$cfg_file" -n default "$@"; }
	cleanup() {
	  local target
	  for target in "data:$padc" "integration:$padd"; do
	    k "${target#*:}" delete pod "$name" "$name-java" --ignore-not-found >/dev/null || echo "WARNING: pods $name may remain in the ${target%%:*} cluster" >&2
	    k "${target#*:}" delete secret "$name" --ignore-not-found >/dev/null || echo "WARNING: Secret $name may remain in the ${target%%:*} cluster" >&2
	  done
	  rm -rf "$dir"
	}
	trap cleanup EXIT
	bootstrap="$(just _padd-kafka-tofu "$env" PLAN output -raw bootstrap)"
	just _padd-kafka-tofu "$env" PLAN output -raw ca > "$dir/ca.pem"
	just _padd-kafka-tofu "$env" PLAN output -json verify_access > "$dir/verify_access.json"
	jq -r .cert "$dir/verify_access.json" > "$dir/tls.crt"
	jq -r .key "$dir/verify_access.json" > "$dir/tls.key"
	rm -f "$dir/verify_access.json"
	# The Java PEM keystore takes key and certificate in one file.
	cat "$dir/tls.key" "$dir/tls.crt" > "$dir/keystore.pem"
	pod_manifest() {
	  local pod="$1" image="$2"
	cat <<MANIFEST
	apiVersion: v1
	kind: Pod
	metadata:
	  name: $pod
	  namespace: default
	  labels:
	    app.kubernetes.io/name: padd-kafka-probe
	spec:
	  restartPolicy: Never
	  terminationGracePeriodSeconds: 1
	  activeDeadlineSeconds: 900
	  automountServiceAccountToken: false
	  securityContext:
	    runAsNonRoot: true
	    runAsUser: 65534
	    runAsGroup: 65534
	    fsGroup: 65534
	    seccompProfile:
	      type: RuntimeDefault
	  containers:
	    - name: probe
	      image: $image
	      command: ["sleep", "900"]
	      securityContext:
	        allowPrivilegeEscalation: false
	        readOnlyRootFilesystem: true
	        capabilities:
	          drop: ["ALL"]
	      volumeMounts:
	        - name: probe
	          mountPath: /etc/probe
	          readOnly: true
	        - name: tmp
	          mountPath: /tmp
	  volumes:
	    - name: probe
	      secret:
	        secretName: $name
	        defaultMode: 0440
	    - name: tmp
	      emptyDir: {}
	MANIFEST
	}
	failed=0
	# probe <label> <kubeconfig> <pod> <image> <command...>: start the pod, run the command in it and report its result.
	probe() {
	  local label="$1" f="$2" pod="$3" image="$4" out
	  shift 4
	  pod_manifest "$pod" "$image" | k "$f" apply -f - >/dev/null
	  if out=$(k "$f" wait --for=condition=Ready "pod/$pod" --timeout=180s 2>&1 && k "$f" exec "$pod" -- "$@" 2>&1); then
	    echo "$label ok"
	  else
	    echo "$label FAILED"
	    # openssl prints the server certificate and the client prints brokers, so show only the lines that explain the error.
	    printf '%s\n' "$out" | grep -iE 'error|fail|refused|timed out|timeout|denied|unable|exception|verif' | head -n 5 >&2 || true
	    failed=1
	  fi
	}
	tls_check='openssl s_client -brief -connect "$1" -CAfile /etc/probe/ca.pem -cert /etc/probe/tls.crt -key /etc/probe/tls.key -verify_return_error </dev/null'
	java_check='printf "%s\n" security.protocol=SSL ssl.keystore.type=PEM ssl.keystore.location=/etc/probe/keystore.pem ssl.truststore.type=PEM ssl.truststore.location=/etc/probe/ca.pem > /tmp/client.properties && /opt/kafka/bin/kafka-broker-api-versions.sh --bootstrap-server "$1" --command-config /tmp/client.properties'
	for target in "data:$padc" "integration:$padd"; do
	  cluster="${target%%:*}"
	  f="${target#*:}"
	  k "$f" delete secret "$name" --ignore-not-found >/dev/null
	  k "$f" create secret generic "$name" --from-file=ca.pem="$dir/ca.pem" --from-file=tls.crt="$dir/tls.crt" --from-file=tls.key="$dir/tls.key" --from-file=keystore.pem="$dir/keystore.pem" >/dev/null
	  probe "$cluster cluster: kafka mTLS" "$f" "$name" {{padd_netcheck_image}} sh -c "$tls_check" sh "$bootstrap"
	  [ "$cluster" != integration ] || probe "$cluster cluster: kafka java PEM" "$f" "$name-java" {{padd_kafka_client_image}} sh -c "$java_check" sh "$bootstrap"
	done
	exit "$failed"

# Iceberg spike (#94): create its bucket and S3 user, and write the keys to ~/.config/platform/iceberg-spike.secrets
iceberg-spike-bucket:
	#!/usr/bin/env bash
	set -euo pipefail
	secrets="$HOME/.config/platform/iceberg-spike.secrets"
	{{_secrets_edit}}
	mkdir -p "$HOME/.config/platform" && chmod 700 "$HOME/.config/platform"
	umask 077 && cd deploy/opentofu/ovhcloud/iceberg-spike
	source ../secrets.sh
	tofu init -input=false -backend-config="path=$HOME/.config/platform/ovhcloud-iceberg-spike.tfstate"
	tofu apply -auto-approve
	put ICEBERG_SPIKE_S3_BUCKET "$(tofu output -raw bucket)"
	put ICEBERG_SPIKE_S3_ENDPOINT "$(tofu output -raw s3_endpoint)"
	put ICEBERG_SPIKE_S3_REGION "$(tofu output -raw s3_region)"
	put ICEBERG_SPIKE_S3_ACCESS_KEY_ID "$(tofu output -raw access_key_id)"
	put ICEBERG_SPIKE_S3_SECRET_ACCESS_KEY "$(tofu output -raw secret_access_key)"
	echo "keys written to $secrets"

# Iceberg spike (#94): remove its bucket and S3 user
iceberg-spike-destroy:
	umask 077 && cd deploy/opentofu/ovhcloud/iceberg-spike && source ../secrets.sh && tofu init -input=false -backend-config="path=$HOME/.config/platform/ovhcloud-iceberg-spike.tfstate" && tofu destroy -auto-approve

# Iceberg spike (#94): run spike.py against the local S3 store or the OVHcloud bucket (target local or ovh)
iceberg-spike-run target:
	cd spikes/iceberg-duckdb && docker compose --env-file "$HOME/.config/platform/iceberg-spike.secrets" --profile local up -d --wait && docker compose --env-file "$HOME/.config/platform/iceberg-spike.secrets" --profile run run --rm runner {{target}}

# Iceberg spike (#94): stop the spike containers and remove their volumes
iceberg-spike-down:
	cd spikes/iceberg-duckdb && docker compose --env-file "$HOME/.config/platform/iceberg-spike.secrets" --profile local --profile run down -v

# Netwerkproef (#274): shared prelude. Reads ~/.config/platform/ovhcloud-netproef.secrets and refuses the dev project.
_netproef_prelude := '''
set -euo pipefail
unset OVH_ACCESS_TOKEN OVH_APPLICATION_KEY OVH_APPLICATION_SECRET OVH_CONSUMER_KEY AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_PROFILE
cfg="$HOME/.config/platform"
secrets="$cfg/ovhcloud-netproef.secrets"
mkdir -p "$cfg" && chmod 700 "$cfg"
[ -f "$secrets" ] || { echo "$secrets not found" >&2; exit 1; }
set -a; . "$secrets"; set +a
: "${TF_VAR_service_name:?TF_VAR_service_name of platform-demo missing in $secrets}"
dev_project=$(set -a; . "$cfg/ovhcloud-dev.secrets"; printf '%s' "${TF_VAR_service_name:-}")
if [ -z "$dev_project" ] || [ "$dev_project" = "$TF_VAR_service_name" ]; then echo "refuse: the trial project is the dev project, or ovhcloud-dev.secrets has no TF_VAR_service_name" >&2; exit 1; fi
hdr=$(mktemp)
trap 'rm -f "$hdr"' EXIT
# Write the bearer header of an OAuth2 client to a private file. printf is a builtin, so no secret reaches an argument list.
login() { local tok; tok=$(printf 'grant_type=client_credentials&scope=all&client_id=%s&client_secret=%s' "$1" "$2" | curl -sS --fail -d @- https://www.ovh.com/auth/oauth2/token | jq -r .access_token); if [ -z "$tok" ] || [ "$tok" = null ]; then echo "login failed: no access token" >&2; return 1; fi; printf 'Authorization: Bearer %s\n' "$tok" > "$hdr"; }
api() { curl -sS --fail-with-body -X "$1" -H @"$hdr" -H 'Content-Type: application/json' ${3:+-d "$3"} "https://eu.api.ovh.com/v1$2"; }
''' + _secrets_edit

# Netwerkproef (#274): OpenStack login of the console user from the trial state; needs _netproef_prelude first.
_netproef_openstack := '''
OS_USERNAME=$(just _netproef-tofu output -raw console_username)
OS_PASSWORD=$(just _netproef-tofu output -raw console_password)
export OS_USERNAME OS_PASSWORD OS_AUTH_URL=https://auth.cloud.ovh.net/v3 OS_IDENTITY_API_VERSION=3 OS_USER_DOMAIN_NAME=Default OS_PROJECT_DOMAIN_NAME=Default OS_PROJECT_ID="$TF_VAR_service_name" OS_REGION_NAME=RBX-A
openstack() { uvx -q --from python-openstackclient openstack "$@"; }
'''

# Netwerkproef (#274): create the temporary OAuth2 client with rights in platform-demo only, with the admin account, and write its keys to ovhcloud-netproef.secrets.
netproef-access:
	#!/usr/bin/env bash
	umask 077
	{{_netproef_prelude}}
	set -a; . "$cfg/ovhcloud-admin.secrets"; set +a
	export OVH_ENDPOINT=ovh-eu
	cd deploy/opentofu/ovhcloud/netproef/access
	tofu init -reconfigure -input=false -backend-config="path=$cfg/ovhcloud-netproef-access.tfstate"
	tofu apply -auto-approve -input=false
	put NETPROEF_CLIENT_ID "$(tofu output -raw client_id)"
	put NETPROEF_CLIENT_SECRET "$(tofu output -raw client_secret)"
	echo "keys written to $secrets"

# Netwerkproef (#274): remove the temporary OAuth2 client and its policy with the admin account
netproef-access-destroy:
	#!/usr/bin/env bash
	umask 077
	{{_netproef_prelude}}
	set -a; . "$cfg/ovhcloud-admin.secrets"; set +a
	export OVH_ENDPOINT=ovh-eu
	cd deploy/opentofu/ovhcloud/netproef/access
	tofu init -reconfigure -input=false -backend-config="path=$cfg/ovhcloud-netproef-access.tfstate"
	tofu destroy -auto-approve -input=false
	edit_secrets '/^NETPROEF_CLIENT_/d'

# Owner recipe of netproef-apply, netproef-destroy and netproef-log. Run tofu in netproef with the trial client.
_netproef-tofu *args:
	#!/usr/bin/env bash
	umask 077
	{{_netproef_prelude}}
	export OVH_ENDPOINT=ovh-eu OVH_CLIENT_ID="${NETPROEF_CLIENT_ID:?NETPROEF_CLIENT_ID missing, run netproef-access}" OVH_CLIENT_SECRET="${NETPROEF_CLIENT_SECRET:?NETPROEF_CLIENT_SECRET missing, run netproef-access}"
	unset NETPROEF_CLIENT_ID NETPROEF_CLIENT_SECRET
	cd deploy/opentofu/ovhcloud/netproef
	tofu init -reconfigure -input=false -backend-config="path=$cfg/ovhcloud-netproef.tfstate" >&2
	tofu {{args}}

# Netwerkproef (#274): apply one stage in platform-demo (0 network, 1 gateway, 2 VM, 3 port in the subnet of dev); clean up with netproef-destroy, not with a lower stage
netproef-apply stage:
	just _netproef-tofu apply -input=false -auto-approve -var stage={{quote(stage)}}

# Netwerkproef (#274): remove every trial resource in platform-demo
netproef-destroy:
	just _netproef-tofu destroy -input=false -auto-approve

# Netwerkproef (#274): show the NETPROEF lines from the serial console of the probe VM
netproef-log:
	#!/usr/bin/env bash
	umask 077
	{{_netproef_prelude}}
	{{_netproef_openstack}}
	openstack console log show "$(just _netproef-tofu output -raw vm_id)" | grep NETPROEF || { echo "no NETPROEF line yet" >&2; exit 1; }

# Owner recipe of netproef-baseline and netproef-watch. Print the state of dev: nodes, unhealthy pods in srdp, instances, load balancers and gateway. Reads dev only.
_netproef-snapshot:
	#!/usr/bin/env bash
	umask 077
	{{_netproef_prelude}}
	export KUBECONFIG="$cfg/kubeconfig-padc-dev.yaml"
	kubectl get nodes --no-headers -o custom-columns='NAME:.metadata.name,READY:.status.conditions[?(@.type=="Ready")].status,IP:.status.addresses[?(@.type=="InternalIP")].address' | sort | sed 's/^/node /'
	# Dagster run pods come and go, so only the long-running pods count: Failed, Unknown, or Running with a container that is not ready.
	echo "srdp_not_running $(kubectl get pods -n srdp -o json | jq '[.items[] | select(.metadata.name | startswith("dagster-run-") | not) | select(.status.phase == "Failed" or .status.phase == "Unknown" or (.status.phase == "Running" and ([.status.containerStatuses[]?.ready] | all | not)))] | length')"
	plan_id=$(set -a; . "$cfg/ovhcloud-dev.secrets"; printf '%s' "$OVH_PLAN_CLIENT_ID")
	plan_secret=$(set -a; . "$cfg/ovhcloud-dev.secrets"; printf '%s' "$OVH_PLAN_CLIENT_SECRET")
	login "$plan_id" "$plan_secret"
	api GET "/cloud/project/$dev_project/instance" | jq -r '.[] | "instance \(.name) \(.status) \([.ipAddresses[].ip] | join(",")) gw=\([.ipAddresses[].gatewayIp] | join(","))"' | sort
	api GET "/cloud/project/$dev_project/region/RBX-A/loadbalancing/loadbalancer" | jq -r '.[] | "lb \(.name) \(.vipAddress) \(.operatingStatus)"' | sort
	api GET "/cloud/project/$dev_project/region/RBX-A/gateway" | jq -r '.[] | "gateway \(.name) \(.status) \([.externalInformation.ips[].ip] | join(","))"' | sort

# Netwerkproef (#274): write the state of dev to ~/.config/platform/netproef-baseline.txt
netproef-baseline:
	#!/usr/bin/env bash
	set -euo pipefail
	umask 077
	f="$HOME/.config/platform/netproef-baseline.txt"
	just _netproef-snapshot > "$f.new" && mv "$f.new" "$f"
	cat "$f"

# Kafka spike (#165): shared prelude. Reads ~/.config/platform/ovhcloud-kafka-spike.secrets and refuses the dev project.
_kafka_spike_prelude := '''
set -euo pipefail
unset OVH_ACCESS_TOKEN OVH_APPLICATION_KEY OVH_APPLICATION_SECRET OVH_CONSUMER_KEY AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_PROFILE
cfg="$HOME/.config/platform"
secrets="$cfg/ovhcloud-kafka-spike.secrets"
dir="$cfg/kafka-spike"
logs="$cfg/kafka-spike-logs"
mkdir -p "$cfg" "$dir" "$logs" && chmod 700 "$cfg" "$dir" "$logs"
[ -f "$secrets" ] || { echo "$secrets not found" >&2; exit 1; }
set -a; . "$secrets"; set +a
: "${TF_VAR_service_name:?TF_VAR_service_name of platform-demo missing in $secrets}"
: "${TF_VAR_client_cidr:?TF_VAR_client_cidr missing in $secrets}"
case "$TF_VAR_client_cidr" in */32) ;; *) echo "TF_VAR_client_cidr must end in /32" >&2; exit 1;; esac
dev_project=$(set -a; . "$cfg/ovhcloud-dev.secrets" 2>/dev/null; printf '%s' "${TF_VAR_service_name:-}")
if [ -z "$dev_project" ] || [ "$dev_project" = "$TF_VAR_service_name" ]; then echo "refuse: the spike project is the dev project, or ovhcloud-dev.secrets has no TF_VAR_service_name" >&2; exit 1; fi
# Hide the project ID, the own IP, database hosts and every password or secret field.
redact() { local ip; ip=$(printf '%s' "${TF_VAR_client_cidr%/32}" | sed 's/\./\\./g'); sed -E -e "s/$TF_VAR_service_name/platform-demo/g" -e "s/$ip/<client-ip>/g" -e 's/[A-Za-z0-9-]+\.database\.cloud\.ovh\.net/<host>.database.cloud.ovh.net/g' -e 's/("[^"]*(password|secret)[^"]*"[[:space:]]*:[[:space:]]*)"[^"]*"/\1"<redacted>"/Ig'; }
hdr=$(mktemp)
trap 'rm -f "$hdr"' EXIT
# Write the bearer header of an OAuth2 client to a private file. printf is a builtin, so no secret reaches an argument list.
login() { local tok; tok=$(printf 'grant_type=client_credentials&scope=all&client_id=%s&client_secret=%s' "$1" "$2" | curl -sS --fail -d @- https://www.ovh.com/auth/oauth2/token | jq -r .access_token); if [ -z "$tok" ] || [ "$tok" = null ]; then echo "login failed: no access token" >&2; return 1; fi; printf 'Authorization: Bearer %s\n' "$tok" > "$hdr"; }
# api METHOD PATH [BODY]: a BODY of - reads the body from stdin, so a secret stays out of the argument list.
api() { if [ "${3:-}" = "-" ]; then curl -sS --fail-with-body -X "$1" -H @"$hdr" -H 'Content-Type: application/json' -d @- "https://eu.api.ovh.com/v1$2"; else curl -sS --fail-with-body -X "$1" -H @"$hdr" -H 'Content-Type: application/json' ${3:+-d "$3"} "https://eu.api.ovh.com/v1$2"; fi; }
''' + _secrets_edit

# Kafka spike (#165): create the temporary OAuth2 client and its policy with the admin account, write its keys to ovhcloud-kafka-spike.secrets and set a budget alert on platform-demo.
kafka-spike-access:
	#!/usr/bin/env bash
	umask 077
	{{_kafka_spike_prelude}}
	# The spike secrets come last, so the admin file cannot replace the checked demo project.
	set -a; . "$cfg/ovhcloud-admin.secrets"; . "$secrets"; set +a
	export OVH_ENDPOINT=ovh-eu
	cd deploy/opentofu/ovhcloud/kafka-spike/access
	{ tofu init -reconfigure -input=false -backend-config="path=$cfg/ovhcloud-kafka-spike-access.tfstate"; tofu apply -auto-approve -input=false; } 2>&1 | redact
	put KAFKA_SPIKE_CLIENT_ID "$(tofu output -raw client_id)"
	put KAFKA_SPIKE_CLIENT_SECRET "$(tofu output -raw client_secret)"
	echo "keys written to $secrets"
	# The admin account cannot read platform-demo, so the spike client sets the alert. A new policy works only after some seconds.
	login "$OVH_CLIENT_ID" "$OVH_CLIENT_SECRET"
	email=$(api GET /me | jq -r .email)
	set -a; . "$secrets"; set +a
	alerts=""
	for attempt in 1 2 3 4 5 6; do
		if login "$KAFKA_SPIKE_CLIENT_ID" "$KAFKA_SPIKE_CLIENT_SECRET" && alerts=$(api GET "/cloud/project/$TF_VAR_service_name/alerting" 2>/dev/null); then break; fi
		alerts=""
		[ "$attempt" = 6 ] || sleep 10
	done
	if [ -z "$alerts" ]; then echo "budget alert failed: spike client cannot read the alerts of the project" >&2; exit 0; fi
	if [ "$(printf '%s' "$alerts" | jq length)" = 0 ]; then
		if alert=$(jq -n --arg email "$email" '{delay: 3600, email: $email, monthlyThreshold: 100}' | api POST "/cloud/project/$TF_VAR_service_name/alerting" - 2>&1); then
			printf '%s' "$alert" | jq -c '{id, monthlyThreshold}'
		else
			echo "budget alert failed: $(printf '%s' "$alert" | sed "s/$email/<email>/g" | redact)" >&2
		fi
	else
		echo "budget alert exists: $alerts" | redact
	fi

# Kafka spike (#165): remove the temporary OAuth2 client and its policy with the admin account
kafka-spike-access-destroy:
	#!/usr/bin/env bash
	umask 077
	{{_kafka_spike_prelude}}
	# The spike secrets come last, so the admin file cannot replace the checked demo project.
	set -a; . "$cfg/ovhcloud-admin.secrets"; . "$secrets"; set +a
	export OVH_ENDPOINT=ovh-eu
	cd deploy/opentofu/ovhcloud/kafka-spike/access
	{ tofu init -reconfigure -input=false -backend-config="path=$cfg/ovhcloud-kafka-spike-access.tfstate"; tofu destroy -auto-approve -input=false; } 2>&1 | redact
	edit_secrets '/^KAFKA_SPIKE_CLIENT_/d'
	# The prelude makes the secrets dir again, so remove it when it holds nothing.
	rmdir "$dir" 2>/dev/null || true

# Kafka spike (#165): one API call as the spike client, output through redact. Owner recipe of the other kafka-spike recipes.
_kafka-spike-api method path body="":
	#!/usr/bin/env bash
	umask 077
	{{_kafka_spike_prelude}}
	login "${KAFKA_SPIKE_CLIENT_ID:?KAFKA_SPIKE_CLIENT_ID missing, run kafka-spike-access}" "${KAFKA_SPIKE_CLIENT_SECRET:?KAFKA_SPIKE_CLIENT_SECRET missing, run kafka-spike-access}"
	api {{quote(method)}} {{quote(path)}} {{quote(body)}} | redact

# Kafka spike (#165): estimate the cost of the spike resources from their creation times, output through redact. KAFKA_SPIKE_HIDE_COST=1 hides it.
kafka-spike-cost:
	#!/usr/bin/env bash
	if [ "${KAFKA_SPIKE_HIDE_COST:-}" = 1 ]; then echo "cost: hidden (KAFKA_SPIKE_HIDE_COST is set)"; exit 0; fi
	umask 077
	{{_kafka_spike_prelude}}
	login "${KAFKA_SPIKE_CLIENT_ID:?KAFKA_SPIKE_CLIENT_ID missing, run kafka-spike-access}" "${KAFKA_SPIKE_CLIENT_SECRET:?KAFKA_SPIKE_CLIENT_SECRET missing, run kafka-spike-access}"
	base="/cloud/project/$TF_VAR_service_name"
	items=""
	for kind in kafka kafkaConnect postgresql; do
		ids=$(api GET "$base/database/$kind" | jq -r '.[]')
		for id in $ids; do
			item=$(api GET "$base/database/$kind/$id" | jq -c --arg kind "$kind" 'select((.description // "") | startswith("platform-kafka-spike-")) | {kind: $kind, plan, flavor, nodes: .nodeNumber, created_at: .createdAt}')
			items+="$item"$'\n'
		done
	done
	item=$(api GET "$base/instance" | jq -c '.[] | select((.name // "") | startswith("platform-kafka-spike-")) | {kind: "instance", plan: "", flavor: "d2-2", nodes: 1, created_at: .created}')
	items+="$item"$'\n'
	printf '%s' "$items" | jq -s . | (cd spikes/managed-kafka && uv run --no-project --python 3.13 --with pydantic==2.13.4 python cost.py) | redact

# Kafka spike (#165): run tofu in kafka-spike with the spike client. Owner recipe of the other kafka-spike recipes.
_kafka-spike-tofu *args:
	#!/usr/bin/env bash
	umask 077
	{{_kafka_spike_prelude}}
	export OVH_ENDPOINT=ovh-eu OVH_CLIENT_ID="${KAFKA_SPIKE_CLIENT_ID:?KAFKA_SPIKE_CLIENT_ID missing, run kafka-spike-access}" OVH_CLIENT_SECRET="${KAFKA_SPIKE_CLIENT_SECRET:?KAFKA_SPIKE_CLIENT_SECRET missing, run kafka-spike-access}"
	unset KAFKA_SPIKE_CLIENT_ID KAFKA_SPIKE_CLIENT_SECRET
	cd deploy/opentofu/ovhcloud/kafka-spike
	tofu init -reconfigure -input=false -backend-config="path=$cfg/ovhcloud-kafka-spike.tfstate" >&2
	tofu {{args}}

# Kafka spike (#165): create or change the tfvars file. Without a file, the five defaults apply. Takes key=value for kafka_version, kafka_flavor, phase3, fallback_vm and connect_egress_extra.
[positional-arguments]
_kafka-spike-tfvars *changes:
	#!/usr/bin/env bash
	set -euo pipefail
	umask 077
	f="$HOME/.config/platform/kafka-spike.tfvars"
	mkdir -p "$HOME/.config/platform"
	work=$(mktemp "$f.XXXXXX")
	trap 'rm -f "$work" "$work.bak"' EXIT
	if [ -f "$f" ]; then cat "$f" > "$work"; else printf 'kafka_version = "4.2"\nkafka_flavor  = "b3-8"\nphase3        = true\nfallback_vm   = false\nconnect_egress_extra = []\n' > "$work"; fi
	bad() { echo "bad change '$1': use kafka_version=<n.n>, kafka_flavor=<flavor>, phase3=true|false, fallback_vm=true|false or connect_egress_extra=<ipv4>[,<ipv4>]" >&2; exit 1; }
	for change in "$@"; do
		key=${change%%=*}
		[ "$key" != "$change" ] || bad "$key"
		val=${change#*=}
		case "$key" in
			kafka_version) [[ "$val" =~ ^[0-9]+(\.[0-9]+)*$ ]] || bad "$key"; hcl="\"$val\"" ;;
			kafka_flavor) [[ "$val" =~ ^[a-z0-9]+(-[a-z0-9]+)*$ ]] || bad "$key"; hcl="\"$val\"" ;;
			phase3|fallback_vm) case "$val" in true|false) hcl=$val ;; *) bad "$key" ;; esac ;;
			connect_egress_extra)
				hcl=""
				if [ -n "$val" ]; then
					IFS=, read -ra addrs <<< "$val"
					for a in "${addrs[@]}"; do
						[[ "$a" =~ ^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$ ]] || bad "$key"
						for o in "${BASH_REMATCH[@]:1}"; do [ "$o" -le 255 ] || bad "$key"; done
						hcl+="${hcl:+, }\"$a\""
					done
				fi
				hcl="[$hcl]" ;;
			*) bad "$key" ;;
		esac
		if grep -q "^$key *=" "$work"; then sed -i.bak -E "s/^($key *= *).*/\1$hcl/" "$work"; else printf '%s = %s\n' "$key" "$hcl" >> "$work"; fi
	done
	chmod 600 "$work"
	mv "$work" "$f"

# Kafka spike (#165): turn the PEM cert and key of one Kafka user into a PKCS#8 key and a PKCS#12 keystore for Java clients
[positional-arguments]
_kafka-spike-keystore user:
	#!/usr/bin/env bash
	set -euo pipefail
	umask 077
	user=$1
	case "$user" in ''|*/*|.*) echo "bad user '$user'" >&2; exit 1;; esac
	dir="$HOME/.config/platform/kafka-spike"
	mkdir -p "$dir" && chmod 700 "$dir"
	[ -s "$dir/keystore.password" ] || openssl rand -hex 24 > "$dir/keystore.password"
	openssl pkcs8 -topk8 -nocrypt -in "$dir/$user.key" -out "$dir/$user.key.new"
	mv "$dir/$user.key.new" "$dir/$user.key"
	openssl pkcs12 -export -in "$dir/$user.cert" -inkey "$dir/$user.key" -passout file:"$dir/keystore.password" -out "$dir/$user.p12"
	openssl pkcs12 -in "$dir/$user.p12" -passin file:"$dir/keystore.password" -noout
	chmod 600 "$dir/keystore.password" "$dir/$user.key" "$dir/$user.cert" "$dir/$user.p12"

# Kafka spike (#165): write ca.pem, the user keys and keystores, spike.env and connect-worker.properties from the tofu outputs
_kafka-spike-files:
	#!/usr/bin/env bash
	umask 077
	{{_kafka_spike_prelude}}
	out=$(just _kafka-spike-tofu output -json)
	val() { jq -r --arg k "$1" '.[$k].value | select(. != null)' <<< "$out"; }
	bootstrap=$(val bootstrap)
	ca=$(val ca)
	[ -n "$bootstrap" ] || { echo "tofu output bootstrap is empty or null" >&2; exit 1; }
	[ -n "$ca" ] || { echo "tofu output ca is empty or null" >&2; exit 1; }
	printf '%s\n' "$ca" > "$dir/ca.pem"
	for u in $(jq -r '.user_access.value | keys[]' <<< "$out"); do
		jq -r --arg u "$u" '.user_access.value[$u].cert' <<< "$out" > "$dir/$u.cert"
		jq -r --arg u "$u" '.user_access.value[$u].key' <<< "$out" > "$dir/$u.key"
		just _kafka-spike-keystore "$u"
	done
	for pair in PG_HOST:pg_host PG_PORT:pg_port PG_ID:pg_id PG_PASSWORD:pg_password CONNECT_ID:connect_id KAFKA_ID:kafka_id VM_ID:vm_id VM_PG_PASSWORD:vm_pg_password; do
		v=$(val "${pair#*:}")
		[ -z "$v" ] || printf '%s=%s\n' "${pair%%:*}" "$v"
	done | just _kafka-spike-client-env "$bootstrap"
	echo "files written to $dir"

# Kafka spike (#165): write spike.env and connect-worker.properties to kafka-spike for one bootstrap. Reads extra KEY=value lines for spike.env from stdin, so no secret reaches an argument list.
[positional-arguments]
_kafka-spike-client-env bootstrap:
	#!/usr/bin/env bash
	set -euo pipefail
	umask 077
	bootstrap=$1
	dir="$HOME/.config/platform/kafka-spike"
	[ -s "$dir/keystore.password" ] || { echo "$dir/keystore.password not found, run _kafka-spike-keystore first" >&2; exit 1; }
	keystore_password=$(cat "$dir/keystore.password")
	local_pg=$(sed -n "s/^KAFKA_SPIKE_LOCAL_PG_PASSWORD='\(.*\)'\$/\1/p" "$dir/spike.env" 2>/dev/null || true)
	[ -n "$local_pg" ] || local_pg=$(openssl rand -hex 24)
	env_new=$(mktemp "$dir/spike.env.XXXXXX")
	trap 'rm -f "$env_new"' EXIT
	# Values are single-quoted so $, # and double quotes survive docker compose --env-file and bash; a single quote cannot be quoted.
	quoted() { case "$2" in *"'"*) echo "value of $1 contains a single quote" >&2; exit 1;; esac; printf "KAFKA_SPIKE_%s='%s'\n" "$1" "$2"; }
	{
		quoted BOOTSTRAP "$bootstrap"
		quoted KEYSTORE_PASSWORD "$keystore_password"
		quoted LOCAL_PG_PASSWORD "$local_pg"
		while IFS= read -r line; do
			[ -n "$line" ] || continue
			key=${line%%=*}
			if [ "$key" = "$line" ] || ! [[ "$key" =~ ^[A-Z0-9_]+$ ]]; then echo "bad spike.env line for key '$key', use KEY=value" >&2; exit 1; fi
			quoted "$key" "${line#*=}"
		done
	} > "$env_new"
	chmod 600 "$env_new"
	mv "$env_new" "$dir/spike.env"
	sed -e "s|@BOOTSTRAP@|$bootstrap|g" -f <(printf 's|@KEYSTORE_PASSWORD@|%s|g\n' "$keystore_password") spikes/managed-kafka/connect-worker.properties.tmpl > "$dir/connect-worker.properties"
	chmod 600 "$dir/connect-worker.properties"

# Kafka spike (#165): create the spike resources, write the key files and print the cost estimate. Output goes through redact into the logs directory.
[positional-arguments]
kafka-spike-apply *changes:
	#!/usr/bin/env bash
	umask 077
	{{_kafka_spike_prelude}}
	log="$logs/apply-$(date -u +%Y%m%dT%H%M%SZ).log"
	{
		just _kafka-spike-tfvars "$@"
		just _kafka-spike-tofu apply -auto-approve -input=false -var-file="$cfg/kafka-spike.tfvars"
		just _kafka-spike-files
		just kafka-spike-cost
	} 2>&1 | redact | tee "$log"

# Kafka spike (#165): wait until an upgrade is really over: the service and its three nodes are READY, and a broker supports the version. The API can say READY before the first node is replaced. Needs a running probe, whose Connect container asks the broker.
kafka-spike-settle version:
	#!/usr/bin/env bash
	umask 077
	version={{quote(version)}}
	[[ "$version" =~ ^[0-9]+\.[0-9]+$ ]] || { echo "bad version '$version'" >&2; exit 1; }
	{{_kafka_spike_prelude}}
	id=$(sed -n "s/^KAFKA_SPIKE_KAFKA_ID='\(.*\)'\$/\1/p" "$dir/spike.env")
	[ -n "$id" ] || { echo "KAFKA_SPIKE_KAFKA_ID missing in spike.env, run kafka-spike-apply" >&2; exit 1; }
	path="/cloud/project/$TF_VAR_service_name/database/kafka/$id"
	# Print the highest metadata.version that a broker supports, such as 4.3-IV0.
	broker_version() { docker compose -f spikes/managed-kafka/compose.yml --env-file "$dir/spike.env" exec -T connect bash -c 'c=$(mktemp); grep -E "^(security|ssl)" /secrets/connect-worker.properties > "$c"; /opt/kafka/bin/kafka-features.sh --bootstrap-server "$(sed -n "s/^bootstrap.servers=//p" /secrets/connect-worker.properties)" --command-config "$c" describe; rm -f "$c"' 2>/dev/null | sed -n 's/^Feature: metadata.version.*SupportedMaxVersion: \([^[:space:]]*\).*/\1/p'; }
	last=""
	for ((i = 0; i < ${KAFKA_SPIKE_SETTLE_POLLS:-180}; i++)); do
		[ "$i" = 0 ] || sleep 20
		# A token can expire during the wait, and one failed call must not end it.
		service=$(login "$KAFKA_SPIKE_CLIENT_ID" "$KAFKA_SPIKE_CLIENT_SECRET" 2>/dev/null && api GET "$path" 2>/dev/null | jq -r '"\(.version) \(.status)"') || service=unknown
		nodes=$(api GET "$path/node" 2>/dev/null | jq -r '.[]' | while read -r node; do api GET "$path/node/$node" 2>/dev/null </dev/null | jq -r .status; done | sort | uniq -c | xargs) || nodes=unknown
		broker=$(broker_version) || broker=unknown
		line="service $service, nodes $nodes, broker $broker"
		[ "$line" = "$last" ] || echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $line"
		last=$line
		if [ "$service" = "$version READY" ] && [ "$nodes" = "3 READY" ] && [[ "$broker" == "$version"-* ]]; then echo "settled on $version"; exit 0; fi
	done
	echo "not settled on $version" >&2
	exit 1

# Kafka spike (#165): stop the local Compose project, destroy the spike resources and check with the API that nothing is left. Files stay when something is left.
kafka-spike-destroy:
	#!/usr/bin/env bash
	umask 077
	{{_kafka_spike_prelude}}
	compose=spikes/managed-kafka/compose.yml
	if [ -f "$compose" ]; then
		if [ -f "$dir/spike.env" ]; then
			docker compose -f "$compose" --env-file "$dir/spike.env" --profile run down -v || echo "compose down failed" >&2
		else
			KAFKA_SPIKE_LOCAL_PG_PASSWORD=unused KAFKA_SPIKE_BOOTSTRAP=unused KAFKA_SPIKE_KEYSTORE_PASSWORD=unused docker compose -f "$compose" --profile run down -v || echo "compose down failed" >&2
		fi
	fi
	vf=()
	if [ -f "$cfg/kafka-spike.tfvars" ]; then vf=(-var-file="$cfg/kafka-spike.tfvars"); fi
	destroy_rc=0
	just _kafka-spike-tofu destroy -auto-approve -input=false "${vf[@]}" 2>&1 | redact || destroy_rc=$?
	login "${KAFKA_SPIKE_CLIENT_ID:?KAFKA_SPIKE_CLIENT_ID missing, run kafka-spike-access}" "${KAFKA_SPIKE_CLIENT_SECRET:?KAFKA_SPIKE_CLIENT_SECRET missing, run kafka-spike-access}"
	base="/cloud/project/$TF_VAR_service_name"
	left=""
	for path in database/kafka database/kafkaConnect database/postgresql; do
		ids=$(api GET "$base/$path" | jq -r '.[]')
		echo "GET $path: $(printf '%s' "$ids" | tr '\n' ' ')" | redact
		for id in $ids; do
			item=$(api GET "$base/$path/$id" | jq -c --arg path "$path" '{path: $path, id, description: (.description // "")}')
			printf '%s\n' "$item" | redact
			left+=$(printf '%s' "$item" | jq -c 'select(.description | startswith("platform-kafka-spike-"))')$'\n'
		done
	done
	instances=$(api GET "$base/instance")
	printf '%s' "$instances" | jq -c '{path: "instance", names: [.[].name]}' | redact
	left+=$(printf '%s' "$instances" | jq -c '.[] | select((.name // "") | startswith("platform-kafka-spike-")) | {path: "instance", id, name}')
	left=$(printf '%s' "$left" | sed '/^$/d')
	if [ -n "$left" ] || [ "$destroy_rc" != 0 ]; then
		printf '%s\n' "$left" | redact
		echo "spike resources left or tofu destroy failed (rc $destroy_rc), files kept" >&2
		exit 1
	fi
	rm -f "$cfg/kafka-spike.tfvars"
	rm -rf "${dir:?}"
	echo "no spike resource left"

# Kafka spike (#165): print every Kafka and Kafka Connect availability line in RBX as engine version plan flavor region network status, then the public essential db1-4 PostgreSQL 18 regions as engine version plan flavor region status
kafka-spike-availability:
	#!/usr/bin/env bash
	umask 077
	{{_kafka_spike_prelude}}
	login "${KAFKA_SPIKE_CLIENT_ID:?KAFKA_SPIKE_CLIENT_ID missing, run kafka-spike-access}" "${KAFKA_SPIKE_CLIENT_SECRET:?KAFKA_SPIKE_CLIENT_SECRET missing, run kafka-spike-access}"
	avail=$(api GET "/cloud/project/$TF_VAR_service_name/database/availability")
	jq -r '.[] | select(.region == "RBX" and (.engine == "kafka" or .engine == "kafkaConnect")) | [.engine, .version, .plan, .flavor, .region, .network, .status] | map(. // "") | join(" ")' <<< "$avail" | redact
	jq -r '.[] | select(.engine == "postgresql" and .version == "18" and .plan == "essential" and .flavor == "db1-4" and .network == "public") | [.engine, .version, .plan, .flavor, .region, .status] | map(. // "") | join(" ")' <<< "$avail" | redact

# Kafka spike (#165): build the Connect and Camel images of the local Compose project.
kafka-spike-build:
	#!/usr/bin/env bash
	set -euo pipefail
	KAFKA_SPIKE_LOCAL_PG_PASSWORD=unused KAFKA_SPIKE_BOOTSTRAP=unused KAFKA_SPIKE_KEYSTORE_PASSWORD=unused DOCKER_BUILDKIT=0 COMPOSE_BAKE=false docker compose -f spikes/managed-kafka/compose.yml --profile run build connect camel

# Kafka spike (#165): run the clients of one target against the managed Kafka (local, managed, vm, probe-start or probe-stop). Output goes through redact into the logs directory.
kafka-spike-run target:
	#!/usr/bin/env bash
	umask 077
	target={{quote(target)}}
	case "$target" in
		local|managed|vm|probe-start|probe-stop) ;;
		*) echo "unknown target '$target', use local, managed, vm, probe-start or probe-stop" >&2; exit 1;;
	esac
	{{_kafka_spike_prelude}}
	compose=spikes/managed-kafka/compose.yml
	spike_dir=spikes/managed-kafka
	[ -f "$dir/spike.env" ] || { echo "$dir/spike.env not found, run kafka-spike-apply" >&2; exit 1; }
	docker image inspect kafka-spike/connect:dev kafka-spike/camel:dev > /dev/null 2>&1 || { echo "images missing, run just kafka-spike-build" >&2; exit 1; }
	run=$(date -u +%Y%m%d%H%M%S)
	if [ "$target" = probe-stop ]; then
		run=$(cat "$logs/probe.run" 2>/dev/null || true)
		[ -n "$run" ] || { echo "$logs/probe.run not found, run probe-start first" >&2; exit 1; }
	fi
	export KAFKA_SPIKE_RUN_ID="$run"
	log="$logs/run-$target-$run.log"
	dc() { docker compose -f "$compose" --env-file "$dir/spike.env" "$@"; }
	# Run a REST call against the Connect worker through rest.sh inside the container.
	connect_rest() { dc exec -T connect bash -c 'source /usr/local/lib/kafka-connect/rest.sh; connect_rest "$@"' bash "$@"; }
	# step NAME CMD...: print the output of CMD; on failure print FAILED NAME with the last 50 connect log lines and count the failure.
	failed=0
	step() {
		local name=$1 out; shift
		if out=$("$@" 2>&1); then
			last=0
			printf 'OK %s\n%s\n' "$name" "$out"
		else
			failed=1; last=1
			printf 'FAILED %s\n%s\n--- last 50 lines of connect\n' "$name" "$out"
			fail_context
		fi
	}
	# fail_context: show the log of the local Connect worker; the remote targets have no local worker.
	fail_context() { dc logs --no-color --tail 50 connect 2>&1 || true; }
	# State of the run that a step keeps for the trap. A step runs in a subshell, so a variable would be lost.
	state=$(mktemp)
	st_set() { printf '%s=%s\n' "$1" "$2" >> "$state"; }
	st_get() { sed -n "s/^$1=//p" "$state" | tail -n 1; }
	# envval KEY: read KAFKA_SPIKE_<KEY> from spike.env without exporting it.
	envval() { sed -n "s/^KAFKA_SPIKE_$1='\(.*\)'\$/\1/p" "$dir/spike.env"; }
	base="/cloud/project/$TF_VAR_service_name"
	connect_base() { printf '%s/database/kafkaConnect/%s' "$base" "$(envval CONNECT_ID)"; }
	# connector_put NAME: create the connector from connector-local.json with a slot named after the run.
	connector_put() {
		local out
		out=$(connect_rest PUT "/connectors/$1/config" "$(sed "s/@SLOT@/spike_local_$run/" "$spike_dir/connector-local.json" | jq -c .)")
		printf '%s\n' "$out"
		case "$out" in "HTTP/1.1 20"*) ;; *) return 1;; esac
	}
	# connector_wait NAME SECONDS: wait until the connector and every task report RUNNING.
	connector_wait() {
		local waited=0 out states
		while [ "$waited" -lt "$2" ]; do
			out=$(connect_rest GET "/connectors/$1/status" 2>/dev/null || true)
			states=$(printf '%s' "$out" | grep -o '"state":"[A-Z]*"' || true)
			case "$states" in *FAILED*) printf '%s\n' "$out"; return 1;; esac
			if [ "$(printf '%s\n' "$states" | grep -c .)" -ge 2 ] && ! printf '%s\n' "$states" | grep -qv RUNNING; then printf '%s\n' "$out"; return 0; fi
			sleep 3; waited=$((waited + 3))
		done
		printf 'connector %s not RUNNING after %s s\n%s\n' "$1" "$2" "$out"
		return 1
	}
	connector_delete() { connect_rest DELETE "/connectors/$1" || true; }
	source_update() { dc exec -T source psql -v ON_ERROR_STOP=1 -U postgres -d hr -c "UPDATE employee SET unit = 'HR-$run' WHERE id = 2"; }
	# cdc_read TOPIC: wait for the changed row on the CDC topic.
	cdc_read() { dc --profile run run --rm -T runner cdc --topic "$1" --unit "HR-$run" --timeout 120; }
	# camel_roundtrip: run the Camel route and look for the message of this run in its log.
	camel_roundtrip() {
		local out
		out=$(dc --profile run run --rm -T camel 2>&1) || { printf '%s\n' "$out"; return 1; }
		printf '%s\n' "$out" | tail -n 20
		grep "CAMEL-SPIKE received spike-$run" <<< "$out"
	}
	# drop_slot: drop the replication slot of the remote connector, where it exists; errors are ignored.
	# The connection values come from the state file, because run_remote runs in a subshell.
	drop_slot() {
		local host u p
		host=$(st_get pg_host)
		[ -n "$host" ] || return 0
		u=$(st_get pg_user); p=$(envval PG_PASSWORD)
		[ "$target" != vm ] || p=$(envval VM_PG_PASSWORD)
		if [ -n "$(st_get sqluser)" ]; then u=$(st_get sqluser); p=$(envval PG_ADMIN_PASSWORD); fi
		sleep 10
		PGPASSWORD=$p remote_psql "$host" "$(st_get pg_port)" "$(st_get pg_db)" "$u" "$(st_get pg_ssl)" -c "SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name = 'spike_${target}_$run'" || true
	}
	# One EXIT trap, in this order: delete the connector, stop the project, remove the state and the bearer header file of the prelude.
	# A probe-start that succeeded sets keep, so the probe goes on until probe-stop.
	cleanup() {
		if [ "$(st_get keep)" != 1 ]; then
			{
				case "$target" in
					managed|vm)
						[ -z "$(st_get mconn)" ] || api DELETE "$(connect_base)/connector/$(st_get mconn)" || true
						drop_slot;;
					*) connector_delete "spike-local-$run";;
				esac
				dc --profile run down -v || true
			} 2>&1 | redact | tee -a "$log" || true
		fi
		rm -f "$hdr" "$state"
	}
	trap cleanup EXIT
	# chain_step NAME CMD...: like step, but print SKIPPED NAME when the previous step of the chain failed.
	last=0
	chain_step() {
		if [ "$last" = 0 ]; then step "$@"; else printf 'SKIPPED %s\n' "$1"; fi
	}
	# start_local: the local Postgres and Connect with the connector, up to RUNNING.
	start_local() {
		step "cost" just kafka-spike-cost
		last=0
		chain_step "compose up" dc up -d --wait source connect
		chain_step "connector put" connector_put "spike-local-$run"
		chain_step "connector running" connector_wait "spike-local-$run" 180
	}
	run_local() {
		echo "run $run, target $target"
		start_local
		chain_step "source update" source_update
		chain_step "cdc read" cdc_read spike.hr-cdc.public.employee
		step "python event" dc --profile run run --rm -T runner event
		step "camel roundtrip" camel_roundtrip
		return "$failed"
	}
	# remote_psql HOST PORT DB USER SSLMODE PSQL_ARGS...: run psql in the source image against a remote Postgres. PGPASSWORD comes from the caller.
	remote_psql() {
		local conn="host=$1 port=$2 dbname=$3 user=$4 sslmode=$5"; shift 5
		dc run --rm -T --no-deps -e PGPASSWORD --entrypoint psql source "$conn" -v ON_ERROR_STOP=1 "$@"
	}
	# admin_script: reset the password of the admin user of the managed Postgres and run source.sql as that user.
	admin_script() {
		local pg_id ids id rec name="" apw env_new
		pg_id=$(envval PG_ID)
		[ -n "$pg_id" ] || { echo "KAFKA_SPIKE_PG_ID missing in spike.env, run kafka-spike-apply" >&2; return 1; }
		ids=$(api GET "$base/database/postgresql/$pg_id/user" | jq -r '.[]') || return 1
		for id in $ids; do
			rec=$(api GET "$base/database/postgresql/$pg_id/user/$id") || return 1
			if [ "$(jq -r '.isAdmin' <<< "$rec")" = true ]; then name=$(jq -r '.username' <<< "$rec"); break; fi
		done
		[ -n "$name" ] || { echo "no admin user in the user list of $pg_id" >&2; return 1; }
		apw=$(api POST "$base/database/postgresql/$pg_id/user/$id/credentials/reset" | jq -r '.password // empty') || return 1
		[ -n "$apw" ] || { echo "credentials/reset returned no password" >&2; return 1; }
		case "$apw" in *"'"*) echo "admin password contains a single quote" >&2; return 1;; esac
		env_new=$(mktemp "$dir/spike.env.XXXXXX")
		{ grep -v '^KAFKA_SPIKE_PG_ADMIN_PASSWORD=' "$dir/spike.env" || true; printf "KAFKA_SPIKE_PG_ADMIN_PASSWORD='%s'\n" "$apw"; } > "$env_new" || return 1
		mv "$env_new" "$dir/spike.env" || return 1
		st_set sqluser "$name"
		PGPASSWORD=$apw remote_psql "$pg_host" "$pg_port" "$pg_db" "$name" "$pg_ssl" -f /docker-entrypoint-initdb.d/source.sql || return 1
		PGPASSWORD=$apw remote_psql "$pg_host" "$pg_port" "$pg_db" "$name" "$pg_ssl" -c "GRANT SELECT ON employee TO spike_cdc"
	}
	# remote_source: run source.sql as the CDC user; on permission denied print the error and retry as the admin user.
	remote_source() {
		local out
		if out=$(PGPASSWORD=$pg_pw remote_psql "$pg_host" "$pg_port" "$pg_db" "$pg_user" "$pg_ssl" -f /docker-entrypoint-initdb.d/source.sql 2>&1); then
			printf '%s\n' "$out"
			return 0
		fi
		printf '%s\n' "$out"
		grep -qi 'permission denied' <<< "$out" || return 1
		echo "permission denied for $pg_user, retry as the admin user"
		admin_script
	}
	# catalog_pick: print the connector catalog of the managed Connect and keep the ID of the Debezium PostgreSQL source.
	catalog_pick() {
		local id ids row rows="" pick
		ids=$(api GET "$(connect_base)/capabilities/connector" | jq -r '.[]') || return 1
		for id in $ids; do
			row=$(api GET "$(connect_base)/capabilities/connector/$id" | jq -c '{id, name, version, type, latest}') || return 1
			rows+=$row$'\n'
		done
		jq -r '[.id, .name, .version, .type] | join(" ")' <<< "$rows"
		pick=$(jq -rs 'map(select((.name | ascii_downcase | contains("debezium")) and (.name | ascii_downcase | contains("postgres")))) | (map(select(.latest)) + .)[0].id // empty' <<< "$rows")
		if [ -z "$pick" ]; then
			echo "Debezium PostgreSQL not in catalog"
			st_set nocatalog 1
			return 3
		fi
		st_set catalog "$pick"
	}
	# connector_body: the creation body of the managed connector. The password goes through the environment of jq, not its arguments.
	connector_body() {
		PW=$pg_pw jq -c --arg name "spike-$label-$run" --arg cid "$(st_get catalog)" --arg host "$pg_host" --arg port "$pg_port" --arg db "$pg_db" --arg user "$pg_user" --arg ssl "$pg_ssl" --arg slot "spike_${label}_$run" \
			'{name: $name, connectorId: $cid, configuration: (with_entries(.value |= (gsub("@HOST@"; $host) | gsub("@PORT@"; $port) | gsub("@DB@"; $db) | gsub("@USER@"; $user) | gsub("@PASSWORD@"; env.PW) | gsub("@SLOT@"; $slot))) | .["database.sslmode"] = $ssl)}' \
			"$spike_dir/connector-managed.json"
	}
	# managed_connector_create: create the connector on the managed Connect; the body, with the password, goes through stdin.
	managed_connector_create() {
		local resp
		resp=$(connector_body | just _kafka-spike-api POST "$(connect_base)/connector" -) || { printf '%s\n' "$resp"; return 1; }
		printf '%s\n' "$resp"
		st_set mconn "$(jq -r '.id // empty' <<< "$resp")"
		[ -n "$(st_get mconn)" ]
	}
	# managed_status: the status of the managed connector and of its tasks, with the trace of a failed task.
	managed_status() {
		local tasks="" t ids one conn
		ids=$(api GET "$(connect_base)/connector/$(st_get mconn)/task" | jq -r '.[]') || return 1
		for t in $ids; do
			one=$(api GET "$(connect_base)/connector/$(st_get mconn)/task/$t" | jq -c .) || return 1
			tasks+=$one$'\n'
		done
		conn=$(api GET "$(connect_base)/connector/$(st_get mconn)") || return 1
		jq -c --argjson tasks "$(jq -sc . <<< "$tasks")" '{name, status, tasks: $tasks}' <<< "$conn"
	}
	# managed_wait SECONDS: wait until the managed connector and every task report RUNNING.
	managed_wait() {
		local waited=0 out
		while [ "$waited" -lt "$1" ]; do
			out=$(managed_status 2>&1 || true)
			if jq -e '.status == "RUNNING" and (.tasks | length > 0) and all(.tasks[]; .status == "RUNNING")' <<< "$out" > /dev/null 2>&1; then printf '%s\n' "$out"; return 0; fi
			sleep 5; waited=$((waited + 5))
		done
		printf 'connector spike-%s-%s not RUNNING after %s s\n%s\n' "$label" "$run" "$1" "$out"
		return 1
	}
	# remote_update: change one row in the remote source, as the user that created the tables.
	remote_update() {
		local u=$pg_user p=$pg_pw a
		a=$(st_get sqluser)
		if [ -n "$a" ]; then u=$a; p=$(envval PG_ADMIN_PASSWORD); fi
		PGPASSWORD=$p remote_psql "$pg_host" "$pg_port" "$pg_db" "$u" "$pg_ssl" -c "UPDATE employee SET unit = 'HR-$run' WHERE id = 2"
	}
	# run_remote: the connector on the managed Connect, with the managed Postgres (managed) or the Postgres on the VM (vm) as source.
	run_remote() {
		local vm_ip
		label=$target
		pg_db=spike pg_user=spike_cdc pg_ssl=require
		pg_host=$(envval PG_HOST) pg_port=$(envval PG_PORT) pg_pw=$(envval PG_PASSWORD)
		if [ "$target" = vm ]; then
			vm_ip=$(api GET "$base/instance/$(envval VM_ID)" | jq -r '[.ipAddresses[] | select(.type == "public" and .version == 4)][0].ip // empty') || vm_ip=""
			[ -n "$vm_ip" ] || { echo "no public IPv4 for KAFKA_SPIKE_VM_ID" >&2; return 1; }
			pg_host=$vm_ip pg_port=5432 pg_db=hr pg_user=postgres pg_ssl=disable pg_pw=$(envval VM_PG_PASSWORD)
		fi
		st_set pg_host "$pg_host"; st_set pg_port "$pg_port"; st_set pg_db "$pg_db"; st_set pg_user "$pg_user"; st_set pg_ssl "$pg_ssl"
		fail_context() { :; }
		echo "run $run, target $target"
		step "cost" just kafka-spike-cost
		last=0
		[ "$target" = vm ] || chain_step "source script" remote_source
		chain_step "connector catalog" catalog_pick
		chain_step "connector create" managed_connector_create
		chain_step "connector running" managed_wait 300
		chain_step "source update" remote_update
		chain_step "cdc read" dc --profile run run --rm -T runner cdc --topic spike.hr-cdc-managed.public.employee --unit "HR-$run" --timeout 180
		[ "$(st_get nocatalog)" != 1 ] || return 3
		return "$failed"
	}
	# run_probe_start: the local connector up to RUNNING, then the probe containers. The project stays up for probe-stop.
	run_probe_start() {
		local list others
		echo "run $run, target $target"
		if [ -f "$logs/probe.run" ] || docker container inspect kafka-spike-probe-produce > /dev/null 2>&1; then
			echo "a probe is already started or not cleaned up, run probe-stop first" >&2
			return 1
		fi
		start_local
		[ "$failed" = 0 ] || return 1
		list=$(connect_rest GET /connectors | tail -n 1)
		others=$(jq -r --arg n "spike-local-$run" '.[] | select(. != $n)' <<< "$list")
		if [ -n "$others" ]; then
			printf 'other connectors on the worker, they give double CDC events: %s\n' "$list"
			return 1
		fi
		printf '%s\n' "$run" > "$logs/probe.run"
		last=0
		chain_step "start consume" dc --profile run run -d -T --name kafka-spike-probe-consume runner consume
		chain_step "start cdc-count" dc --profile run run -d -T --name kafka-spike-probe-cdc runner cdc-count --topic spike.hr-cdc.public.employee
		chain_step "start produce" dc --profile run run -d -T --name kafka-spike-probe-produce runner produce
		chain_step "start probe_tick" dc exec -d source psql -U postgres -d hr -c "CALL probe_tick('$run')"
		[ "$failed" = 0 ] || return 1
		st_set keep 1
		echo "probe $run started"
	}
	# last_line CONTAINER: the last stdout line of a container, the result line of spike.py.
	last_line() { docker logs "$1" 2>/dev/null | grep '^{' | tail -n 1; }
	# summary LABEL SENT_LINE RECEIVED_LINE: print the summary of one sent and one received line, and count a failure when there is none.
	summary() {
		local out
		out=$(printf '%s\n%s\n' "$2" "$3" | dc --profile run run --rm -T runner summarize 2>/dev/null | tail -n 1) || out=""
		if [ -z "$out" ]; then failed=1; printf '%s: no summary\n' "$1"; else printf '%s: %s\n' "$1" "$out"; fi
	}
	# run_probe_stop: stop the probe, print the loss of the Kafka probe and of the CDC probe, then the trap removes the project.
	run_probe_stop() {
		local row_seq
		echo "run $run, target $target"
		# demo-record-kafka compares this moment with the end of the upgrade or the fault.
		echo "producer stops at $(date -u +%Y-%m-%dT%H:%M:%SZ)"
		# produce flushes for up to 30 s after SIGTERM, so send SIGTERM and wait; the 10 s grace of a stop would cut it.
		step "stop producer" bash -c 'docker kill --signal TERM kafka-spike-probe-produce && {{_limit}} 60 docker wait kafka-spike-probe-produce'
		step "probe_stop" dc exec -T source psql -v ON_ERROR_STOP=1 -U postgres -d hr -c "INSERT INTO probe_stop (run_id) VALUES ('$run')"
		sleep 60
		step "stop consume" bash -c 'docker kill --signal TERM kafka-spike-probe-consume && {{_limit}} 60 docker wait kafka-spike-probe-consume'
		step "stop cdc-count" bash -c 'docker kill --signal TERM kafka-spike-probe-cdc && {{_limit}} 60 docker wait kafka-spike-probe-cdc'
		summary probe "$(last_line kafka-spike-probe-produce)" "$(last_line kafka-spike-probe-consume)"
		if row_seq=$(dc exec -T source psql -v ON_ERROR_STOP=1 -U postgres -d hr -At -c "SELECT probe_seq FROM employee WHERE id = 1") && [[ "$row_seq" =~ ^[0-9]+$ ]]; then
			summary cdc "$(jq -nc --argjson n "$row_seq" '{sent: $n, failed: []}')" "$(last_line kafka-spike-probe-cdc)"
		else
			failed=1; echo "cdc: probe_seq of row 1 not readable"
		fi
		docker rm kafka-spike-probe-produce kafka-spike-probe-consume kafka-spike-probe-cdc > /dev/null 2>&1 || true
		rm -f "$logs/probe.run"
		return "$failed"
	}
	case "$target" in
		local) run_local 2>&1 | redact | tee "$log";;
		managed|vm)
			login "${KAFKA_SPIKE_CLIENT_ID:?KAFKA_SPIKE_CLIENT_ID missing, run kafka-spike-access}" "${KAFKA_SPIKE_CLIENT_SECRET:?KAFKA_SPIKE_CLIENT_SECRET missing, run kafka-spike-access}"
			run_remote 2>&1 | redact | tee "$log";;
		probe-start) run_probe_start 2>&1 | redact | tee "$log";;
		probe-stop) run_probe_stop 2>&1 | redact | tee "$log";;
	esac

# Kafka spike (#165): print the counter of a running probe, which is probe_seq of employee 1 in the local source. demo-record-kafka reads it.
_kafka-spike-probe-seq:
	#!/usr/bin/env bash
	umask 077
	{{_kafka_spike_prelude}}
	docker compose -f spikes/managed-kafka/compose.yml --env-file "$dir/spike.env" exec -T source psql -v ON_ERROR_STOP=1 -U postgres -d hr -At -c "SELECT probe_seq FROM employee WHERE id = 1"

# Kafka spike (#165): start a spike recipe (kafka-spike-apply, kafka-spike-settle, kafka-spike-destroy, kafka-spike-build or kafka-profile-spike-up, -down, -upgrade, -fault) in its own user unit, outside the session
[positional-arguments]
kafka-spike-bg recipe *args:
	#!/usr/bin/env bash
	set -euo pipefail
	umask 077
	recipe=$1; shift
	case "$recipe" in kafka-spike-apply|kafka-spike-settle|kafka-spike-destroy|kafka-spike-build|kafka-profile-spike-up|kafka-profile-spike-down|kafka-profile-spike-upgrade|kafka-profile-spike-fault) ;; *) echo "kafka-spike-bg: '$recipe' is not a spike recipe" >&2; exit 1;; esac
	logs="$HOME/.config/platform/kafka-spike-logs"
	mkdir -p "$logs" && chmod 700 "$logs"
	if [ -f "$logs/$recipe.start" ] && [ ! -f "$logs/$recipe.rc" ]; then echo "$recipe is still running" >&2; exit 1; fi
	rm -f "$logs/$recipe".{start,end,rc,log}
	epoch=$(date +%s)
	echo "$epoch" > "$logs/$recipe.start"
	# The unit does not inherit the environment of this shell. DOCKER_HOST points the docker CLI to rootless Podman, KAFKA_SPIKE_HIDE_COST keeps amounts out of the log, COMPOSE_PROJECT_NAME selects the Compose project.
	if ! systemd-run --user --collect --unit="kafka-spike-$recipe-$epoch" --setenv=PATH="$PATH" --setenv=HOME="$HOME" ${DOCKER_HOST:+"--setenv=DOCKER_HOST=$DOCKER_HOST"} ${KAFKA_SPIKE_HIDE_COST:+"--setenv=KAFKA_SPIKE_HIDE_COST=$KAFKA_SPIKE_HIDE_COST"} ${COMPOSE_PROJECT_NAME:+"--setenv=COMPOSE_PROJECT_NAME=$COMPOSE_PROJECT_NAME"} -p WorkingDirectory="$PWD" \
		bash -c 'umask 077; logs=$1; recipe=$2; shift 2; rc=0; just "$recipe" "$@" > "$logs/$recipe.log" 2>&1 || rc=$?; date +%s > "$logs/$recipe.end"; echo "$rc" > "$logs/$recipe.rc.tmp"; mv "$logs/$recipe.rc.tmp" "$logs/$recipe.rc"' bash "$logs" "$recipe" "$@"; then
		rm -f "$logs/$recipe.start"
		exit 1
	fi
	echo "started $recipe as kafka-spike-$recipe-$epoch, wait with: just kafka-spike-bg-wait $recipe"

# Kafka spike (#165): wait for a recipe started by kafka-spike-bg. Exit 75 while it runs, else its exit code.
[positional-arguments]
kafka-spike-bg-wait recipe timeout="540":
	#!/usr/bin/env bash
	set -euo pipefail
	umask 077
	recipe=$1; timeout=$2
	[[ "$recipe" =~ ^kafka-(profile-)?spike-[a-z-]+$ ]] || { echo "bad recipe '$recipe'" >&2; exit 1; }
	[[ "$timeout" =~ ^[0-9]+$ ]] || { echo "bad timeout '$timeout'" >&2; exit 1; }
	logs="$HOME/.config/platform/kafka-spike-logs"
	[ -f "$logs/$recipe.start" ] || { echo "not started" >&2; exit 1; }
	waited=0
	while [ ! -f "$logs/$recipe.rc" ] && [ "$waited" -lt "$timeout" ]; do sleep 1; waited=$((waited + 1)); done
	if [ ! -f "$logs/$recipe.rc" ]; then echo "still running after $timeout s"; exit 75; fi
	tail -n 40 "$logs/$recipe.log" 2>/dev/null || true
	echo "duration: $(( $(cat "$logs/$recipe.end") - $(cat "$logs/$recipe.start") )) s"
	exit "$(cat "$logs/$recipe.rc")"

# Kafka profile spike (#394): Strimzi chart version, the newest release that supports two Kafka versions (4.3.x and 4.4.0).
# Release notes: https://github.com/strimzi/strimzi-kafka-operator/releases/tag/1.4.0
kafka_profile_spike_strimzi_version := "1.4.0"

# Shell functions stamp and wait_kafka, for a script that sets ns to the namespace of Kafka.
_wait_kafka := '''
stamp() { date -u +%Y-%m-%dT%H:%M:%SZ; }
# wait_kafka SECONDS: wait until Strimzi has reconciled the last change of the Kafka resource and reports Ready.
wait_kafka() {
	local waited=0
	until kubectl get kafka srdp-kafka -n "$ns" -o json 2>/dev/null | jq -e '.status.observedGeneration == .metadata.generation and any(.status.conditions[]?; .type == "Ready" and .status == "True")' > /dev/null; do
		[ "$waited" -lt "$1" ] || { echo "Kafka srdp-kafka not Ready after $1 s" >&2; return 1; }
		sleep 10; waited=$((waited + 10))
	done
	echo "$(stamp) Kafka srdp-kafka Ready"
}
'''

# Kafka profile spike (#394): shared functions, after the prelude and pdir. kubectl and helm reach only the spike cluster.
_kafka_profile_spike_lib := _wait_kafka + '''
ns=kafka-profile
mkdir -p "$pdir" && chmod 700 "$pdir"
# Also when the file is missing, so that no other cluster is reached.
export KUBECONFIG="$pdir/kubeconfig"
# Hide also the node addresses and the API host of the cluster.
mask() { redact | sed -E -e 's/\b[0-9]{1,3}(\.[0-9]{1,3}){3}\b/<ip>/g' -e 's/[A-Za-z0-9.-]+\.k8s\.ovh\.net/<host>.k8s.ovh.net/g'; }
spike_login() { login "${KAFKA_SPIKE_CLIENT_ID:?KAFKA_SPIKE_CLIENT_ID missing, run kafka-spike-access}" "${KAFKA_SPIKE_CLIENT_SECRET:?KAFKA_SPIKE_CLIENT_SECRET missing, run kafka-spike-access}"; }
need_kubeconfig() { [ -s "$KUBECONFIG" ] || { echo "$KUBECONFIG not found, run kafka-profile-spike-up" >&2; exit 1; }; }
# record_pvs: add the volume IDs of the PVs of the namespace to pv-volumes.txt.
record_pvs() {
	local pvs
	pvs=$(kubectl get pv -o json | jq -r --arg ns "$ns" '.items[] | select(.spec.claimRef.namespace == $ns) | .spec.csi.volumeHandle // empty') || return 1
	{ cat "$pdir/pv-volumes.txt" 2>/dev/null || true; printf '%s\n' "$pvs"; } | sed '/^$/d' | sort -u > "$pdir/pv-volumes.txt.new"
	mv "$pdir/pv-volumes.txt.new" "$pdir/pv-volumes.txt"
}
'''

# Kafka profile spike (#394): run tofu in kafka-profile-spike with the spike client. Owner recipe of the other kafka-profile-spike recipes.
_kafka-profile-spike-tofu *args:
	#!/usr/bin/env bash
	umask 077
	{{_kafka_spike_prelude}}
	export OVH_ENDPOINT=ovh-eu OVH_CLIENT_ID="${KAFKA_SPIKE_CLIENT_ID:?KAFKA_SPIKE_CLIENT_ID missing, run kafka-spike-access}" OVH_CLIENT_SECRET="${KAFKA_SPIKE_CLIENT_SECRET:?KAFKA_SPIKE_CLIENT_SECRET missing, run kafka-spike-access}"
	unset KAFKA_SPIKE_CLIENT_ID KAFKA_SPIKE_CLIENT_SECRET
	cd deploy/opentofu/ovhcloud/kafka-profile-spike
	tofu init -reconfigure -input=false -backend-config="path=$cfg/ovhcloud-kafka-profile-spike.tfstate" >&2
	tofu {{args}}

# Kafka profile spike (#394): write the runtime kustomization with the own IP and Connect at 0 replicas. Takes <broker ID>=<IPv4> per broker to advertise the node IPs.
[positional-arguments]
_kafka-profile-spike-kustomization *hosts:
	#!/usr/bin/env bash
	umask 077
	{{_kafka_spike_prelude}}
	pdir="$cfg/kafka-profile-spike"
	mkdir -p "$pdir" && chmod 700 "$pdir"
	for h in "$@"; do
		[[ "$h" =~ ^[0-9]+=[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || { echo "bad broker host '$h', use <broker ID>=<IPv4>" >&2; exit 1; }
	done
	# Kustomize refuses an absolute path to a kustomization directory.
	profile=$(uv run --no-project python -c 'import os, sys; print(os.path.relpath(os.path.realpath(sys.argv[1]), os.path.realpath(sys.argv[2])))' deploy/kubernetes/kafka-profile "$pdir")
	work=$(mktemp "$pdir/kustomization.yaml.XXXXXX")
	trap 'rm -f "$work" "$hdr"' EXIT
	{
		printf '%s\n' \
			'apiVersion: kustomize.config.k8s.io/v1beta1' \
			'kind: Kustomization' \
			'resources:' \
			"  - $profile/overlays/ovhcloud" \
			'components:' \
			"  - $profile/components/spike-probes" \
			'patches:' \
			'  - target:' \
			'      group: kafka.strimzi.io' \
			'      version: v1' \
			'      kind: Kafka' \
			'      name: srdp-kafka' \
			'    patch: |-' \
			'      - op: test' \
			'        path: /spec/kafka/listeners/1/name' \
			'        value: external' \
			'      - op: replace' \
			'        path: /spec/kafka/listeners/1/networkPolicyPeers/0/ipBlock/cidr' \
			"        value: $TF_VAR_client_cidr"
		if [ "$#" -gt 0 ]; then
			printf '%s\n' '      - op: add' '        path: /spec/kafka/listeners/1/configuration/brokers' '        value:'
			for h in "$@"; do printf '          - broker: %s\n            advertisedHost: %s\n' "${h%%=*}" "${h#*=}"; done
			printf '%s\n' '      - op: add' '        path: /spec/kafka/listeners/1/configuration/bootstrap' '        value:' '          alternativeNames:'
			for h in "$@"; do printf '            - %s\n' "${h#*=}"; done
		fi
		# The Connect image is in no registry that MKS reads, so Connect runs locally as in #165.
		printf '%s\n' \
			'  - target:' \
			'      group: apps' \
			'      version: v1' \
			'      kind: Deployment' \
			'      name: srdp-kafka-connect' \
			'    patch: |-' \
			'      - op: add' \
			'        path: /spec/replicas' \
			'        value: 0'
	} > "$work"
	chmod 600 "$work"
	mv "$work" "$pdir/kustomization.yaml"

# Kafka profile spike (#394): check the egress IP and the quota, create the MKS cluster, install Strimzi and the profile, and write the client files to kafka-spike. Output goes through redact into the logs directory.
kafka-profile-spike-up:
	#!/usr/bin/env bash
	umask 077
	{{_kafka_spike_prelude}}
	pdir="$cfg/kafka-profile-spike"
	{{_kafka_profile_spike_lib}}
	log="$logs/profile-up-$(date -u +%Y%m%dT%H%M%SZ).log"
	candidates="GRA11 SBG5 DE1 WAW1 UK1 GRA9"
	# pick_region: print the first candidate region with room for three b3-8 nodes and MKS. Else print the shortfall per region and return 1.
	pick_region() {
		local quota kube r short
		quota=$(api GET "/cloud/project/$TF_VAR_service_name/quota") || return 1
		kube=$(api GET "/cloud/project/$TF_VAR_service_name/capabilities/kube/regions") || return 1
		for r in $candidates; do
			short=$(jq -r --arg r "$r" --argjson kube "$kube" '
				(map(select(.region == $r))[0].instance) as $i
				| if (any($kube[]; . == $r) | not) then "no MKS"
				  elif $i == null then "no quota"
				  else [
					((($i.maxCores // 0) - ($i.usedCores // 0)) as $n | if $n < 6 then "\($n) of 6 cores free" else empty end),
					((($i.maxInstances // 0) - ($i.usedInstances // 0)) as $n | if $n < 3 then "\($n) of 3 instances free" else empty end),
					((($i.maxRam // 0) - ($i.usedRAM // 0)) as $n | if $n < 24576 then "\($n) of 24576 MB RAM free" else empty end)
				  ] | join(", ") end' <<< "$quota") || return 1
			if [ -z "$short" ]; then
				echo "region $r has room" >&2
				printf '%s\n' "$r"
				return 0
			fi
			echo "region $r: $short" >&2
		done
		echo "no candidate region has room for three b3-8 nodes" >&2
		return 1
	}
	# broker_nodes: print one line per broker pod with its broker ID, the public IPv4 of its node (ExternalIP, else InternalIP) and every address of its node.
	broker_nodes() {
		jq -nr --slurpfile n <(kubectl get nodes -o json) --slurpfile p <(kubectl get pods -n "$ns" -l strimzi.io/cluster=srdp-kafka,strimzi.io/pool-name=brokers -o json) '
			($n[0].items | map({key: .metadata.name, value: .status.addresses}) | from_entries) as $addr
			| $p[0].items | sort_by(.metadata.name)[]
			| ($addr[.spec.nodeName] // []) as $a
			| [(.metadata.name | sub(".*-"; "")),
			   (([$a[] | select(.type == "ExternalIP")] + [$a[] | select(.type == "InternalIP")]) | map(.address | select(test("^[0-9]+(\\.[0-9]+){3}$"))) | .[0] // "-"),
			   ($a[].address)] | join(" ")'
	}
	# tls_ok HOST PORT: true when the broker behind HOST:PORT shows a certificate of the cluster CA that names HOST.
	tls_ok() {
		local check=-verify_ip
		[[ "$1" =~ ^[0-9]+(\.[0-9]+){3}$ ]] || check=-verify_hostname
		{{_limit}} 30 openssl s_client -connect "$1:$2" -CAfile "$dir/ca.pem" -cert "$dir/spike-probe.cert" -key "$dir/spike-probe.key" "$check" "$1" -verify_return_error < /dev/null > /dev/null 2>&1
	}
	# tls_check STEP: append ok or fail for the bootstrap and per broker ID to tls-check.txt, without the address. Returns 1 on a failed check, 2 on an error.
	tls_check() {
		local rc=0 nodes addresses host port id
		nodes=$(broker_nodes) || return 2
		addresses=$(kubectl get kafka srdp-kafka -n "$ns" -o json | jq -r '.status.listeners[]? | select(.name == "external") | .addresses[]? | "\(.host) \(.port)"') || return 2
		[ -n "$addresses" ] || { echo "no external address in the status of Kafka srdp-kafka" >&2; return 2; }
		echo "step $1" >> "$pdir/tls-check.txt"
		if tls_ok "$bootstrap_host" "$bootstrap_port"; then echo "bootstrap ok"; else echo "bootstrap fail"; rc=1; fi >> "$pdir/tls-check.txt"
		while read -r host port; do
			id=$(awk -v h="$host" '{ for (i = 3; i <= NF; i++) if ($i == h) { print $1; exit } }' <<< "$nodes")
			if tls_ok "$host" "$port"; then echo "broker ${id:-unknown} ok"; else echo "broker ${id:-unknown} fail"; rc=1; fi >> "$pdir/tls-check.txt"
		done <<< "$addresses"
		return "$rc"
	}
	# client_files BOOTSTRAP: write ca.pem, the cert, key and keystore per user, spike.env and connect-worker.properties to kafka-spike.
	client_files() {
		local u
		kubectl get secret srdp-kafka-cluster-ca-cert -n "$ns" -o jsonpath='{.data.ca\.crt}' | base64 -d > "$dir/ca.pem"
		[ -s "$dir/ca.pem" ] || { echo "ca.crt of srdp-kafka-cluster-ca-cert is empty" >&2; return 1; }
		for u in spike-connect spike-dagster spike-camel spike-probe subscriber; do
			kubectl get secret "$u" -n "$ns" -o jsonpath='{.data.user\.crt}' | base64 -d > "$dir/$u.cert"
			kubectl get secret "$u" -n "$ns" -o jsonpath='{.data.user\.key}' | base64 -d > "$dir/$u.key"
			[ -s "$dir/$u.cert" ] && [ -s "$dir/$u.key" ] || { echo "user.crt or user.key of Secret $u is empty" >&2; return 1; }
			just _kafka-spike-keystore "$u"
		done
		just _kafka-spike-client-env "$1" < /dev/null
	}
	# no_hostname_check: turn the hostname check off for Connect, Camel and spike.py. Camel and librdkafka take none, Connect an empty value.
	no_hostname_check() {
		local p
		for p in "" producer. consumer. admin.; do printf '%sssl.endpoint.identification.algorithm=\n' "$p"; done >> "$dir/connect-worker.properties"
		printf "KAFKA_SPIKE_SSL_ENDPOINT_ALGORITHM='none'\n" >> "$dir/spike.env"
	}
	up() {
		local egress region tfstate state bootstrap_host bootstrap_port tls_rc=0 id ip hosts=()
		egress=$(curl -fsS https://api.ipify.org) || { echo "egress IP lookup failed" >&2; return 1; }
		[ "$egress/32" = "$TF_VAR_client_cidr" ] || { echo "TF_VAR_client_cidr is not the current egress IP" >&2; return 1; }
		spike_login
		# A run with resources in the state keeps their region, because apply in another region replaces the cluster.
		# The quota of that region counts the spike nodes, so the quota check is skipped.
		region=$(cat "$pdir/region" 2>/dev/null || true)
		tfstate="$cfg/ovhcloud-kafka-profile-spike.tfstate"
		state=""
		# Without a state file, as on a first run, tofu state list also exits 1.
		if [ -e "$tfstate" ]; then
			state=$(just _kafka-profile-spike-tofu state list) || { echo "cannot read the state $tfstate, nothing applied" >&2; return 1; }
		fi
		if [ -n "$state" ]; then
			if [[ ! "$region" =~ ^[A-Z0-9-]+$ ]] || [[ " $candidates " != *" $region "* ]]; then
				# tofu output exits 0 with a warning text when the state has no outputs, so check the value.
				region=$(just _kafka-profile-spike-tofu output -raw region) || region=""
				[[ "$region" =~ ^[A-Z0-9-]+$ ]] || { echo "the state has resources but no region, and $pdir/region is lost or invalid: run kafka-profile-spike-down first" >&2; return 1; }
				printf '%s\n' "$region" > "$pdir/region"
			fi
			echo "region $region from an earlier run with resources in the state, quota check skipped"
		else
			region=$(pick_region)
			printf '%s\n' "$region" > "$pdir/region"
		fi
		just _kafka-profile-spike-tofu apply -auto-approve -input=false -var "region=$region"
		just _kafka-profile-spike-tofu output -raw kubeconfig > "$pdir/kubeconfig.new"
		chmod 600 "$pdir/kubeconfig.new"
		mv "$pdir/kubeconfig.new" "$KUBECONFIG"
		kubectl wait --for=condition=Ready nodes --all --timeout=900s
		kubectl get storageclass csi-cinder-high-speed > /dev/null || { echo "StorageClass csi-cinder-high-speed not found" >&2; return 1; }
		helm upgrade --install strimzi oci://quay.io/strimzi-helm/strimzi-kafka-operator --version {{kafka_profile_spike_strimzi_version}} --namespace "$ns" --create-namespace --wait
		just _kafka-profile-spike-kustomization
		kubectl apply -k "$pdir"
		record_pvs
		wait_kafka 1800
		kubectl wait kafkauser --all -n "$ns" --for=condition=Ready --timeout=300s
		record_pvs
		echo "$(grep -c . "$pdir/pv-volumes.txt") PV volume IDs in $pdir/pv-volumes.txt"
		read -r id bootstrap_host _ <<< "$(broker_nodes | head -n 1)"
		bootstrap_port=$(kubectl get service srdp-kafka-kafka-external-bootstrap -n "$ns" -o jsonpath='{.spec.ports[0].nodePort}')
		if [ -z "$bootstrap_host" ] || [ "$bootstrap_host" = - ] || [ -z "$bootstrap_port" ]; then echo "bootstrap address is empty" >&2; return 1; fi
		client_files "$bootstrap_host:$bootstrap_port"
		: > "$pdir/tls-check.txt"
		tls_check default || tls_rc=$?
		if [ "$tls_rc" = 1 ]; then
			# Advertise the IP of the node of each broker and name the three node IPs in the bootstrap certificate.
			while read -r id ip _; do hosts+=("$id=$ip"); done < <(broker_nodes)
			just _kafka-profile-spike-kustomization "${hosts[@]}"
			kubectl apply -k "$pdir"
			wait_kafka 1800
			tls_rc=0
			tls_check advertised-host || tls_rc=$?
			if [ "$tls_rc" = 1 ]; then
				no_hostname_check
				echo "result no-hostname-check" >> "$pdir/tls-check.txt"
			fi
		fi
		[ "$tls_rc" != 2 ] || return 1
		grep -q '^result ' "$pdir/tls-check.txt" || echo "result $(sed -n 's/^step //p' "$pdir/tls-check.txt" | tail -n 1)" >> "$pdir/tls-check.txt"
		cat "$pdir/tls-check.txt"
		echo "files written to $dir"
	}
	up 2>&1 | mask | tee "$log"

# Kafka profile spike (#394): stop the local Compose project, remove the uv cache volume of the access check, remove the profile, Strimzi and the namespace, wait until the PVs are gone, destroy the cluster and check with the API that nothing is left. Files stay when something is left or a step failed.
kafka-profile-spike-down:
	#!/usr/bin/env bash
	umask 077
	{{_kafka_spike_prelude}}
	pdir="$cfg/kafka-profile-spike"
	{{_kafka_profile_spike_lib}}
	log="$logs/profile-down-$(date -u +%Y%m%dT%H%M%SZ).log"
	compose=spikes/managed-kafka/compose.yml
	uv_cache=kafka-profile-spike-uv-cache
	# remove_uv_cache: remove the volume of kafka-profile-spike-access-check. An absent volume is fine.
	remove_uv_cache() {
		local names
		names=$(docker volume ls -q) || return 1
		! grep -Fxq "$uv_cache" <<< "$names" || docker volume rm "$uv_cache"
	}
	# unfinalize KINDS: remove the finalizers of every resource of KINDS that is left in the namespace.
	unfinalize() {
		local r
		for r in $(kubectl get "$1" -n "$ns" -o name 2>/dev/null); do
			kubectl patch "$r" -n "$ns" --type=merge -p '{"metadata":{"finalizers":null}}' || true
		done
	}
	# delete_all KINDS: delete every resource of KINDS in the namespace. After a timeout, remove the finalizers of the rest.
	delete_all() {
		kubectl delete "$1" --all -n "$ns" --wait --timeout=300s && return 0
		echo "delete $1 failed or timed out, remove the finalizers of the rest"
		unfinalize "$1"
	}
	# k8s_down: the custom resources while the operator runs, then Strimzi and the namespace, then wait until every recorded PV is gone.
	k8s_down() {
		local waited=0 pvs left kinds
		record_pvs || echo "PV list failed"
		delete_all kafkatopic,kafkauser
		delete_all kafka,kafkanodepool
		helm uninstall strimzi -n "$ns" --wait || echo "helm uninstall failed"
		if ! kubectl delete namespace "$ns" --ignore-not-found --wait --timeout=300s; then
			echo "namespace delete failed or timed out, remove the finalizers of the rest"
			kinds=$(kubectl api-resources --verbs=list --namespaced -o name | paste -sd, -)
			[ -z "$kinds" ] || unfinalize "$kinds"
			kubectl wait --for=delete "namespace/$ns" --timeout=120s || echo "namespace $ns still there"
		fi
		[ -s "$pdir/pv-volumes.txt" ] || return 0
		while :; do
			if pvs=$(kubectl get pv -o json); then
				left=$(printf '%s' "$pvs" | jq -r '.items[].spec.csi.volumeHandle // empty' | grep -Fxf "$pdir/pv-volumes.txt" || true)
				[ -n "$left" ] || { echo "every recorded PV is gone"; return 0; }
			fi
			[ "$waited" -lt 600 ] || { echo "recorded PVs still there after 600 s"; return 1; }
			sleep 10; waited=$((waited + 10))
		done
	}
	# read_left: read the kube, instance and volume lists, print them and set left to the spike resources in them.
	# Call it as a plain command: in a condition it loses errexit, and a failed read then looks like an empty list.
	read_left() {
		local ids id cluster clusters="" instances volumes want regions
		left=""
		ids=$(api GET "$base/kube" | jq -r '.[]')
		for id in $ids; do
			# A deleted cluster can stay in the list while its GET answers 404. An unreadable cluster counts as left.
			if cluster=$(api GET "$base/kube/$id"); then
				clusters+=$(printf '%s' "$cluster" | jq -c '{id, name}')$'\n'
			else
				echo "GET kube/$id failed: $cluster"
				left+=$(jq -cn --arg id "$id" '{path: "kube", id: $id}')$'\n'
			fi
		done
		printf '%s' "$clusters" | jq -sc '{path: "kube", names: map(.name)}'
		left+=$(printf '%s' "$clusters" | jq -c 'select(.name | startswith("platform-kafka-profile-spike-")) | {path: "kube", id, name}')$'\n'
		instances=$(api GET "$base/instance")
		printf '%s' "$instances" | jq -c '{path: "instance", names: [.[].name]}'
		left+=$(printf '%s' "$instances" | jq -c '.[] | select((.name // "") | startswith("platform-kafka-profile-spike-")) | {path: "instance", id, name}')$'\n'
		volumes=$(api GET "$base/volume")
		printf '%s' "$volumes" | jq -c '{path: "volume", ids: [.[].id]}'
		want=$(cat "$pdir/pv-volumes.txt" 2>/dev/null || true)
		# The CSI driver names its volumes pvc-* or ovh-managed-kubernetes-<id>-pvc-*, and MKS leaves them when the cluster goes. Without a region file, every candidate region counts.
		regions=${region:-GRA11 SBG5 DE1 WAW1 UK1 GRA9}
		left+=$(printf '%s' "$volumes" | jq -c --arg want "$want" --arg regions "$regions" '($want | split("\n") | map(select(length > 0))) as $w | ($regions | split(" ")) as $r | .[] | select((.id as $v | any($w[]; . == $v)) or (((.name // "") | startswith("pvc-") or test("^ovh-managed-kubernetes-[a-z0-9]+-pvc-")) and (.region as $g | any($r[]; . == $g)))) | {path: "volume", id, name, region}')
		left=$(printf '%s' "$left" | sed '/^$/d')
	}
	down() {
		local compose_rc=0 volume_rc=0 destroy_rc=0 region base left="" waited=0 failed=""
		if [ -f "$compose" ]; then
			if [ -f "$dir/spike.env" ]; then
				docker compose -f "$compose" --env-file "$dir/spike.env" --profile run down -v || compose_rc=$?
			else
				KAFKA_SPIKE_LOCAL_PG_PASSWORD=unused KAFKA_SPIKE_BOOTSTRAP=unused KAFKA_SPIKE_KEYSTORE_PASSWORD=unused docker compose -f "$compose" --profile run down -v || compose_rc=$?
			fi
			[ "$compose_rc" = 0 ] || echo "docker compose down failed (rc $compose_rc), the cloud teardown runs anyway" >&2
		fi
		remove_uv_cache || volume_rc=$?
		if [ -s "$KUBECONFIG" ] && kubectl get --raw=/readyz --request-timeout=20s > /dev/null 2>&1; then
			k8s_down || echo "Kubernetes cleanup incomplete, tofu destroy runs anyway"
		else
			echo "spike cluster not reachable, Kubernetes cleanup skipped"
		fi
		# Destroy reads the resources from the state, so any region does when the file is lost.
		region=$(cat "$pdir/region" 2>/dev/null || true)
		just _kafka-profile-spike-tofu destroy -auto-approve -input=false -var "region=${region:-none}" || destroy_rc=$?
		spike_login
		base="/cloud/project/$TF_VAR_service_name"
		# The API lists can show a destroyed resource for a while. After a good destroy, read them again for at most 300 s.
		while :; do
			read_left
			[ -n "$left" ] && [ "$destroy_rc" = 0 ] && [ "$waited" -lt 300 ] || break
			echo "spike resources still listed after $waited s, read again in 10 s"
			sleep 10; waited=$((waited + 10))
		done
		[ -z "$left" ] || { printf '%s\n' "$left"; failed+="spike resources left, "; }
		[ "$destroy_rc" = 0 ] || failed+="tofu destroy failed (rc $destroy_rc), "
		[ "$compose_rc" = 0 ] || failed+="docker compose down failed (rc $compose_rc), "
		[ "$volume_rc" = 0 ] || failed+="docker volume $uv_cache not removed, "
		if [ -n "$failed" ]; then
			echo "${failed}files kept" >&2
			return 1
		fi
		rm -rf "${pdir:?}" "${dir:?}"
		rm -f "$cfg/ovhcloud-kafka-profile-spike.tfstate" "$cfg/ovhcloud-kafka-profile-spike.tfstate.backup"
		echo "no spike resource left"
	}
	down 2>&1 | mask | tee "$log"

# Kafka profile spike (#394): patch the Kafka version and its metadataVersion, and wait until the rolling update is done (4.3.2 or 4.4.0). The overlay keeps its pin on 4.3.2, so a later kafka-profile-spike-up renders 4.3.2 again and asks Strimzi for a downgrade.
kafka-profile-spike-upgrade version:
	#!/usr/bin/env bash
	umask 077
	version={{quote(version)}}
	# metadataVersion per Kafka version, from kafka-versions.yaml of Strimzi 1.4.0.
	case "$version" in
		4.3.2) metadata=4.3-IV0;;
		4.4.0) metadata=4.4-IV2;;
		*) echo "unknown Kafka version '$version', use 4.3.2 or 4.4.0" >&2; exit 1;;
	esac
	{{_kafka_spike_prelude}}
	pdir="$cfg/kafka-profile-spike"
	{{_kafka_profile_spike_lib}}
	need_kubeconfig
	# upgraded: true when the status reports both versions and the three broker pods run the version and are Ready.
	upgraded() {
		kubectl get kafka srdp-kafka -n "$ns" -o json | jq -e --arg v "$version" --arg m "$metadata" '.status.kafkaVersion == $v and .status.kafkaMetadataVersion == $m' > /dev/null || return 1
		kubectl get pods -n "$ns" -l strimzi.io/cluster=srdp-kafka,strimzi.io/pool-name=brokers -o json | jq -e --arg v "$version" '(.items | length) == 3 and all(.items[]; .metadata.annotations["strimzi.io/kafka-version"] == $v and any(.status.conditions[]?; .type == "Ready" and .status == "True"))' > /dev/null
	}
	upgrade() {
		local start waited=0
		start=$(date +%s)
		echo "$(stamp) patch Kafka srdp-kafka to version $version with metadataVersion $metadata"
		kubectl patch kafka srdp-kafka -n "$ns" --type=merge -p "$(jq -nc --arg v "$version" --arg m "$metadata" '{spec: {kafka: {version: $v, metadataVersion: $m}}}')"
		until upgraded; do
			[ "$waited" -lt 1800 ] || { echo "rolling update to $version not done after 1800 s" >&2; return 1; }
			sleep 10; waited=$((waited + 10))
		done
		wait_kafka 600
		echo "$(stamp) upgrade to $version done after $(( $(date +%s) - start )) s"
	}
	upgrade 2>&1 | mask | tee "$logs/profile-upgrade-$version-$(date -u +%Y%m%dT%H%M%SZ).log"

# Kafka profile spike (#394): delete one broker pod (broker) or hard reboot the node of one broker (node), then print the UTC times and the seconds until the broker is Ready again.
kafka-profile-spike-fault kind:
	#!/usr/bin/env bash
	umask 077
	kind={{quote(kind)}}
	case "$kind" in broker|node) ;; *) echo "unknown kind '$kind', use broker or node" >&2; exit 1;; esac
	{{_kafka_spike_prelude}}
	pdir="$cfg/kafka-profile-spike"
	{{_kafka_profile_spike_lib}}
	need_kubeconfig
	pod_ready() { kubectl get pod "$1" -n "$ns" -o json 2>/dev/null | jq -e 'any(.status.conditions[]?; .type == "Ready" and .status == "True")' > /dev/null; }
	# wait_pod POD ready|unready SECONDS: wait until the Ready condition of POD has that state.
	wait_pod() {
		local waited=0 now
		while :; do
			if pod_ready "$1"; then now=ready; else now=unready; fi
			if [ "$now" = "$2" ]; then return 0; fi
			[ "$waited" -lt "$3" ] || { echo "pod $1 not $2 after $3 s" >&2; return 1; }
			sleep 5; waited=$((waited + 5))
		done
	}
	fault() {
		local pod node base cluster pool instance start
		pod=$(kubectl get pods -n "$ns" -l strimzi.io/cluster=srdp-kafka,strimzi.io/pool-name=brokers -o jsonpath='{.items[0].metadata.name}')
		[ -n "$pod" ] || { echo "no broker pod found" >&2; return 1; }
		if [ "$kind" = broker ]; then
			start=$(date +%s)
			echo "$(stamp) delete pod $pod"
			kubectl delete pod "$pod" -n "$ns" --wait=true
		else
			node=$(kubectl get pod "$pod" -n "$ns" -o jsonpath='{.spec.nodeName}')
			spike_login
			base="/cloud/project/$TF_VAR_service_name"
			cluster=$(just _kafka-profile-spike-tofu output -raw cluster_id)
			pool=$(api GET "$base/kube/$cluster/nodepool" | jq -r '.[] | select(.name == "platform-kafka-profile-spike-pool") | .id')
			[ -n "$pool" ] || { echo "node pool platform-kafka-profile-spike-pool not found" >&2; return 1; }
			instance=$(api GET "$base/kube/$cluster/nodepool/$pool/nodes" | jq -r --arg n "$node" '.[] | select(.name == $n) | .instanceId')
			[ -n "$instance" ] || { echo "no instance for node $node" >&2; return 1; }
			start=$(date +%s)
			echo "$(stamp) hard reboot of node $node with broker pod $pod"
			api POST "$base/instance/$instance/reboot" '{"type":"hard"}' > /dev/null
			wait_pod "$pod" unready 300 2> /dev/null || { echo "$(stamp) pod $pod stayed Ready for 300 s" >&2; return 1; }
			echo "$(stamp) pod $pod not Ready"
		fi
		wait_pod "$pod" ready 900
		echo "$(stamp) pod $pod Ready after $(( $(date +%s) - start )) s"
		wait_kafka 900
	}
	fault 2>&1 | mask | tee "$logs/profile-fault-$kind-$(date -u +%Y%m%dT%H%M%SZ).log"

# Kafka profile spike (#394): print the requests and limits per container, kubectl top of the pods and nodes, and the size of each PVC.
kafka-profile-spike-usage:
	#!/usr/bin/env bash
	umask 077
	{{_kafka_spike_prelude}}
	pdir="$cfg/kafka-profile-spike"
	{{_kafka_profile_spike_lib}}
	need_kubeconfig
	usage() {
		echo "pod container cpu-request memory-request cpu-limit memory-limit"
		kubectl get pods -n "$ns" -o json | jq -r '.items[] | .metadata.name as $p | .spec.containers[] | [$p, .name, (.resources.requests.cpu // "-"), (.resources.requests.memory // "-"), (.resources.limits.cpu // "-"), (.resources.limits.memory // "-")] | join(" ")'
		kubectl top pods -n "$ns" --containers || echo "kubectl top pods failed"
		kubectl top nodes || echo "kubectl top nodes failed"
		kubectl get pvc -n "$ns" -o custom-columns=NAME:.metadata.name,SIZE:.status.capacity.storage,CLASS:.spec.storageClassName
	}
	usage 2>&1 | mask

# Kafka profile spike (#394): run the three checks of srdp.events.access_check with mTLS against the spike cluster, with a stranger certificate of a CA of its own for the third. Output goes through mask into the logs directory.
kafka-profile-spike-access-check:
	#!/usr/bin/env bash
	umask 077
	{{_kafka_spike_prelude}}
	pdir="$cfg/kafka-profile-spike"
	{{_kafka_profile_spike_lib}}
	log="$logs/profile-access-check-$(date -u +%Y%m%dT%H%M%SZ).log"
	compose=spikes/managed-kafka/compose.yml
	spike_dir="$PWD/spikes/strimzi-profiel"
	[ -f "$dir/spike.env" ] || { echo "$dir/spike.env not found, run kafka-profile-spike-up" >&2; exit 1; }
	# The runner image of the #165 spike, so that the digest lives in one place.
	image=$(awk '/^  runner:/ { r = 1 } r && $1 == "image:" { print $2; exit }' "$compose")
	[ -n "$image" ] || { echo "no runner image in $compose" >&2; exit 1; }
	check() {
		# A CA that the cluster does not know, and a certificate of it. The keys stay in $dir with mode 600.
		openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=stranger-ca" -keyout "$dir/stranger-ca.key" -out "$dir/stranger-ca.pem" 2> /dev/null
		openssl req -newkey rsa:2048 -nodes -subj "/CN=stranger" -keyout "$dir/stranger.key" -out "$dir/stranger.csr" 2> /dev/null
		openssl x509 -req -days 2 -in "$dir/stranger.csr" -CA "$dir/stranger-ca.pem" -CAkey "$dir/stranger-ca.key" -CAcreateserial -out "$dir/stranger.cert" 2> /dev/null
		rm -f "$dir/stranger.csr" "$dir/stranger-ca.srl"
		just _kafka-spike-keystore stranger
		chmod 600 "$dir"/stranger*
		set -a; . "$dir/spike.env"; set +a
		# -e NAME passes the value without a secret in the argument list.
		docker run --rm --user 0:0 -w /spike --entrypoint uv \
			-v "$spike_dir:/spike:ro,z" -v "$dir:/secrets:ro,z" -v kafka-profile-spike-uv-cache:/root/.cache/uv \
			-e KAFKA_SPIKE_BOOTSTRAP -e KAFKA_SPIKE_KEYSTORE_PASSWORD -e KAFKA_SPIKE_SSL_ENDPOINT_ALGORITHM \
			"$image" run --no-project --python=3.13 --with=confluent-kafka==2.16.2 --with=pydantic==2.13.4 --with=pydantic-settings==2.16.2 \
			python access_check_mtls.py
	}
	check 2>&1 | mask | tee "$log"

# Recovery test (#383): build the platform on a temporary cluster in GRA11 of platform-demo, fill it and check it. It costs money until restore-test-down. With stop_after=network it stops after the check of the cluster network. A second call goes on where the first stopped.
restore-test-up version stop_after="":
	PYTHONPATH=src uv run --extra ducklake --extra platform --with boto3==1.43.117 python spikes/restore-test/run.py up {{quote(version)}} {{quote(stop_after)}}

# Recovery test (#383, #422): prove that the key of the nightly backup cannot delete or read, stop the schedules and sensors of Dagster, wait up to 30 minutes for the next Job of the CronJob srdp-offsite-backup, check its folder in the backup bucket, save the Secrets in ~/.config/platform/restore-test, and start the schedules and sensors again. After a failure, a second call waits for a new Job.
restore-test-backup:
	PYTHONPATH=src uv run --extra ducklake --extra platform --with boto3==1.43.117 python spikes/restore-test/run.py backup

# Recovery test (#383): change data after the backup, then DESTROY the test cluster and its data bucket. It refuses without a usable backup. After a restore it only destroys, and keeps the data and the time of the first loss.
restore-test-lose:
	PYTHONPATH=src uv run --extra ducklake --extra platform --with boto3==1.43.117 python spikes/restore-test/run.py lose

# Recovery test (#383): build a new cluster and restore the platform from the backup. It costs money until restore-test-lose or restore-test-down. With mode=omit-zitadel-secrets it leaves out the Secrets that Zitadel makes, and records what fails. After a failure, run restore-test-lose first.
restore-test-restore mode="full":
	PYTHONPATH=src uv run --extra ducklake --extra platform --with boto3==1.43.117 python spikes/restore-test/run.py restore {{quote(mode)}}

# Recovery test (#383): compare the restored platform with the backup, start the schedules, run the HR chain, check the OEAPI and the login, and write the report to ~/.config/platform/restore-test-logs/<run ID>/. After a failure, a second call goes on after the comparison.
restore-test-check:
	PYTHONPATH=src uv run --extra ducklake --extra platform --with boto3==1.43.117 python spikes/restore-test/run.py check

# Recovery test (#383): film the test. Run it with part=before after restore-test-backup, and with part=after after restore-test-check. The second call joins both parts into ~/.local/share/platform/opname/<time>/hersteltest-platform.webm with its .srt. Do both before restore-test-down.
restore-test-film part:
	PYTHONPATH=src uv run --extra ducklake --extra platform --with boto3==1.43.117 python spikes/restore-test/run.py film {{quote(part)}}

# Recovery test (#383): remove everything of the run, from every phase, and check with the API that nothing is left. The client and the state directory stay when a step failed, so that a second call can finish.
restore-test-down:
	PYTHONPATH=src uv run --extra ducklake --extra platform --with boto3==1.43.117 python spikes/restore-test/run.py down

# Recovery test (#383): start a restore-test recipe in its own user unit, outside the session. Each run keeps its own log, end time and exit code.
[positional-arguments]
_restore-test-bg recipe *args:
	#!/usr/bin/env bash
	set -euo pipefail
	umask 077
	recipe=$1; shift
	case "$recipe" in restore-test-up|restore-test-backup|restore-test-lose|restore-test-restore|restore-test-check|restore-test-film|restore-test-down) ;; *) echo "_restore-test-bg: '$recipe' is not a restore-test recipe" >&2; exit 1;; esac
	logs="$HOME/.config/platform/restore-test-logs"
	mkdir -p "$logs" && chmod 700 "$logs"
	# A unit that died without an exit code does not block a new start.
	if [ -f "$logs/$recipe.current" ] && systemctl --user --quiet is-active "$(cat "$logs/$recipe.current").service"; then echo "$recipe is still running" >&2; exit 1; fi
	run="$recipe-$(date +%s)"
	# The unit does not inherit the environment of this shell.
	systemd-run --user --collect --unit="$run" --setenv=PATH="$PATH" --setenv=HOME="$HOME" -p WorkingDirectory="$PWD" \
		bash -c 'umask 077; base=$1; shift; rc=0; just "$@" > "$base.log" 2>&1 || rc=$?; date +%s > "$base.end"; echo "$rc" > "$base.rc.tmp"; mv "$base.rc.tmp" "$base.rc"' bash "$logs/$run" "$recipe" "$@"
	echo "$run" > "$logs/$recipe.current"
	echo "started $run, wait with: just _restore-test-wait $recipe"

# Recovery test (#383): wait for a recipe started by _restore-test-bg. Exit 75 while it runs, else its exit code.
[positional-arguments]
_restore-test-wait recipe timeout="540":
	#!/usr/bin/env bash
	set -euo pipefail
	recipe=$1; timeout=$2
	[[ "$recipe" =~ ^restore-test-(up|backup|lose|restore|check|film|down)$ ]] || { echo "bad recipe '$recipe'" >&2; exit 1; }
	[[ "$timeout" =~ ^[0-9]+$ ]] || { echo "bad timeout '$timeout'" >&2; exit 1; }
	logs="$HOME/.config/platform/restore-test-logs"
	[ -f "$logs/$recipe.current" ] || { echo "not started" >&2; exit 1; }
	run=$(cat "$logs/$recipe.current")
	waited=0
	while [ ! -f "$logs/$run.rc" ] && [ "$waited" -lt "$timeout" ]; do
		if ! systemctl --user --quiet is-active "$run.service"; then
			# The exit code comes just before the unit ends.
			sleep 1
			[ ! -f "$logs/$run.rc" ] || break
			tail -n 40 "$logs/$run.log" 2>/dev/null || true
			echo "$run stopped without an exit code" >&2
			exit 1
		fi
		sleep 1; waited=$((waited + 1))
	done
	if [ ! -f "$logs/$run.rc" ]; then echo "still running after $timeout s"; exit 75; fi
	tail -n 40 "$logs/$run.log" 2>/dev/null || true
	echo "duration: $(( $(cat "$logs/$run.end") - ${run##*-} )) s"
	exit "$(cat "$logs/$run.rc")"

# Netwerkproef (#274): compare dev with the baseline; exit 1 when a line differs or more srdp pods fail
netproef-watch:
	#!/usr/bin/env bash
	set -euo pipefail
	base="$HOME/.config/platform/netproef-baseline.txt"
	now=$(just _netproef-snapshot)
	pods() { awk '$1 == "srdp_not_running" {print $2}'; }
	b=$(pods < "$base"); n=$(pods <<< "$now")
	date -u +%Y-%m-%dT%H:%M:%SZ
	if diff <(grep -v '^srdp_not_running' "$base") <(grep -v '^srdp_not_running' <<< "$now") && [ "$n" -le "$b" ]; then echo "dev unchanged, srdp pods not running: $n (baseline $b)"; else echo "dev CHANGED, srdp pods not running: $n (baseline $b): stop and clean up" >&2; exit 1; fi

# Netwerkproef (#274): plan the subnet of dev in four variants (base, pool, route, both) in a temporary copy of lakehouse/, with the plan account and without a state lock. Shows the actions on module.network and changes nothing.
netproef-dev-plan:
	#!/usr/bin/env bash
	env=dev
	umask 077
	{{_padc_prelude}}
	set -a; . "$secrets"; set +a
	export OVH_ENDPOINT=ovh-eu
	export OVH_CLIENT_ID="${OVH_PLAN_CLIENT_ID:?OVH_PLAN_CLIENT_ID missing in $secrets, run padc-access}" OVH_CLIENT_SECRET="${OVH_PLAN_CLIENT_SECRET:?OVH_PLAN_CLIENT_SECRET missing in $secrets, run padc-access}"
	export AWS_ACCESS_KEY_ID="${PADC_PLAN_S3_ACCESS_KEY_ID:?PADC_PLAN_S3_ACCESS_KEY_ID missing in $secrets, run padc-access}" AWS_SECRET_ACCESS_KEY="${PADC_PLAN_S3_SECRET_ACCESS_KEY:?PADC_PLAN_S3_SECRET_ACCESS_KEY missing in $secrets, run padc-access}"
	unset TF_VAR_integration_eso_okms_token OVH_PLAN_CLIENT_ID OVH_PLAN_CLIENT_SECRET OVH_APPLY_CLIENT_ID OVH_APPLY_CLIENT_SECRET PADC_PLAN_S3_ACCESS_KEY_ID PADC_PLAN_S3_SECRET_ACCESS_KEY PADC_APPLY_S3_ACCESS_KEY_ID PADC_APPLY_S3_SECRET_ACCESS_KEY
	work=$(mktemp -d "${TMPDIR:-/tmp}/netproef.XXXXXX")
	trap 'rm -rf "$work"' EXIT
	cp -r deploy/opentofu/ovhcloud/lakehouse "$work/lakehouse"
	root="$work/lakehouse/envs/dev"
	override="$work/lakehouse/modules/network/zz_netproef_override.tf"
	pool='allocation_pools = [{ start = "10.10.0.2", end = "10.10.11.254" }]'
	route='host_routes = [{ destination = "10.10.16.0/20", next_hop = "10.10.15.1" }]'
	tofu -chdir="$root" init -reconfigure -input=false -backend-config="$cfg/ovhcloud-dev-backend.hcl" >&2
	# The plan file and the plan text hold values of dev, so only the actions reach the terminal.
	show_plan() {
	  if [ $# -gt 1 ]; then { echo 'resource "ovh_cloud_network_private_vrack_subnet" "this" {'; printf '  %s\n' "${@:2}"; echo '}'; } > "$override"; fi
	  tofu -chdir="$root" plan -lock=false -input=false -no-color -out="$work/$1.tfplan" > "$work/$1.log"
	  echo "== $1"
	  tofu -chdir="$root" show -json "$work/$1.tfplan" | jq -r '[.resource_changes[]? | select((.address | startswith("module.network.")) and .change.actions != ["no-op"])] | if length == 0 then "no change on module.network" else .[] | "\(.address) \(.change.actions | join("/")) replace_paths=\(.change.replace_paths // [] | tojson)" end'
	}
	show_plan base
	show_plan pool "$pool"
	show_plan route "$route"
	show_plan both "$pool" "$route"

# Netwerkproef (#274): print the IP restrictions of the Postgres of dev and every address of dev that the OVHcloud API shows. Reads dev only, with its plan client.
netproef-dev-read:
	#!/usr/bin/env bash
	umask 077
	{{_netproef_prelude}}
	plan_id=$(set -a; . "$cfg/ovhcloud-dev.secrets"; printf '%s' "$OVH_PLAN_CLIENT_ID")
	plan_secret=$(set -a; . "$cfg/ovhcloud-dev.secrets"; printf '%s' "$OVH_PLAN_CLIENT_SECRET")
	login "$plan_id" "$plan_secret"
	dev="/cloud/project/$dev_project"
	clusters=$(api GET "$dev/database/postgresql" | jq -r '.[]')
	for id in $clusters; do api GET "$dev/database/postgresql/$id" | jq -r '(.ipRestrictions[] | "pg_restriction \(.ip) \(.status)"), (.endpoints[] | "pg_endpoint \(.domain):\(.port)")'; done
	networks=$(api GET "$dev/network/private" | jq -r '.[].id')
	for id in $networks; do api GET "$dev/network/private/$id/subnet" | jq -r '.[] | "subnet \(.cidr) gw=\(.gatewayIp) pools=\([.ipPools[] | "\(.start)-\(.end)"] | join(","))"'; done
	api GET "$dev/region/RBX-A/gateway" | jq -r '.[] | .name as $n | .interfaces[] | "address \(.ip) gateway \($n)"'
	api GET "$dev/region/RBX-A/loadbalancing/loadbalancer" | jq -r '.[] | "address \(.vipAddress) lb \(.name)"'
	api GET "$dev/instance" | jq -r '.[] | .name as $n | .ipAddresses[] | "address \(.ip) instance \($n)"'

# Netwerkproef (#274): fail when platform-demo still has an instance, network, gateway, load balancer or console user. Run it before netproef-access-destroy, because only the trial client can read demo.
netproef-empty:
	#!/usr/bin/env bash
	umask 077
	{{_netproef_prelude}}
	login "${NETPROEF_CLIENT_ID:?NETPROEF_CLIENT_ID missing, run netproef-access}" "${NETPROEF_CLIENT_SECRET:?NETPROEF_CLIENT_SECRET missing, run netproef-access}"
	left=""
	for path in instance network/private region/RBX-A/gateway region/RBX-A/loadbalancing/loadbalancer; do
	  found=$(api GET "/cloud/project/$TF_VAR_service_name/$path" | jq -rn --arg path "$path" 'input | if type == "array" then .[] else error("no list") end | "\($path) \(.name)"')
	  left+="${found:+$found$'\n'}"
	done
	found=$(api GET "/cloud/project/$TF_VAR_service_name/user" | jq -rn 'input | if type == "array" then .[] else error("no list") end | select(.description | startswith("platform-netproef")) | "user \(.description)"')
	left+="${found:+$found$'\n'}"
	if [ -n "$left" ]; then printf 'left in platform-demo:\n%s' "$left" >&2; exit 1; fi
	echo "platform-demo is empty"

# Delta Lake spike (#248): run spike.py against the local S3 store or the prefix delta-spike/ in the bucket of #94 (target local or ovh)
delta-spike-run target:
	cd spikes/delta-duckdb && docker compose --env-file "$HOME/.config/platform/iceberg-spike.secrets" --profile local up -d --wait && docker compose --env-file "$HOME/.config/platform/iceberg-spike.secrets" --profile run run --rm runner {{target}}

# Delta Lake spike (#248): remove the prefix delta-spike/ from the bucket of #94; the bucket itself stays
delta-spike-clean:
	cd spikes/delta-duckdb && docker compose --env-file "$HOME/.config/platform/iceberg-spike.secrets" --profile run run --rm runner clean-ovh

# Delta Lake spike (#248): stop the spike containers and remove their volumes
delta-spike-down:
	cd spikes/delta-duckdb && docker compose --env-file "$HOME/.config/platform/iceberg-spike.secrets" --profile local --profile run down -v

# Pad C DNS zone (#123): a test domain for now, platform.cefero.nl later. The environments are <env>.hhs.<padc_zone>.
padc_zone := "demo-platform.eu"

# Pad C hub (#123): plan the DNS zones and keys, and save the plan for review before padc-hub-apply
padc-hub-plan *args:
	#!/usr/bin/env bash
	set -euo pipefail
	mkdir -p "$HOME/.config/platform" && chmod 700 "$HOME/.config/platform"
	# Every plan reads all router key files, so a plain plan never deletes a key. printf is a builtin, so no key reaches an argument list.
	export TF_VAR_router_auth_keys="$(
		for f in "$HOME"/.config/platform/ovhcloud-padc-router-*.key; do
			[ -e "$f" ] || continue
			name="${f##*/ovhcloud-padc-router-}"
			printf '%s\t%s\n' "${name%.key}" "$(sed -n 's/^ROUTER_[A-Z]*_AUTH_KEY=//p' "$f")"
		done | jq -Rsc 'split("\n") | map(select(length > 0) | split("\t") | {(.[0]): .[1]}) | add // {}'
	)"
	umask 077 && cd deploy/opentofu/ovhcloud/lakehouse/hub && source "$HOME/.config/platform/ovhcloud-hub.secrets" && tofu init -input=false -backend-config="path=$HOME/.config/platform/ovhcloud-padc-hub.tfstate" && tofu plan -input=false -var="parent_zone={{padc_zone}}" -out="$HOME/.config/platform/ovhcloud-padc-hub.tfplan" {{args}}

# Pad C hub (#125): create a reusable pre-auth key for the mesh router of one environment, store it and write it to OKMS
padc-mesh-key env:
	#!/usr/bin/env bash
	set -euo pipefail
	umask 077
	env={{quote(env)}}
	case "$env" in dev|stage|prod) ;; *) echo "env must be dev, stage or prod" >&2; exit 2;; esac
	cfg="$HOME/.config/platform"
	mkdir -p "$cfg" && chmod 700 "$cfg"
	f="$cfg/ovhcloud-padc-router-$env.key"
	hub=deploy/opentofu/ovhcloud/lakehouse/hub
	ip="$(cd "$hub" && source "$cfg/ovhcloud-hub.secrets" && tofu init -input=false -backend-config="path=$cfg/ovhcloud-padc-hub.tfstate" >/dev/null && tofu output -raw mesh_public_ip)"
	# The key leaves the VM on stdout of ssh and goes straight into a variable, never into an argument.
	key="$(ssh -i "$cfg/padc-hub-ssh" -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=accept-new "debian@$ip" sudo headscale preauthkeys create --reusable --expiration 2160h --tags "tag:router-$env" -o json | jq -er .key)"
	printf 'ROUTER_%s_AUTH_KEY=%s\n' "$(echo "$env" | tr a-z A-Z)" "$key" > "$f.new" && mv "$f.new" "$f"
	echo "key written to $f"
	just padc-hub-plan
	echo "review the plan, then run: just padc-hub-apply"

# Pad C hub (#338): create a reusable pre-auth key for one Atlantis server, store it and plan the hub
padc-atlantis-mesh-key server:
	#!/usr/bin/env bash
	set -euo pipefail
	umask 077
	server={{quote(server)}}
	case "$server" in nonprod|prod) ;; *) echo "server must be nonprod or prod" >&2; exit 2;; esac
	cfg="$HOME/.config/platform"
	mkdir -p "$cfg" && chmod 700 "$cfg"
	f="$cfg/ovhcloud-padc-atlantis-$server.key"
	hub=deploy/opentofu/ovhcloud/lakehouse/hub
	ip="$(cd "$hub" && source "$cfg/ovhcloud-hub.secrets" && tofu init -input=false -backend-config="path=$cfg/ovhcloud-padc-hub.tfstate" >/dev/null && tofu output -raw mesh_public_ip)"
	# The key leaves the VM on stdout of ssh and goes straight into a variable, never into an argument.
	key="$(ssh -i "$cfg/padc-hub-ssh" -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=accept-new "debian@$ip" sudo headscale preauthkeys create --reusable --expiration 2160h --tags "tag:atlantis-$server" -o json | jq -er .key)"
	printf 'ATLANTIS_%s_MESH_AUTH_KEY=%s\n' "$(echo "$server" | tr a-z A-Z)" "$key" > "$f.new" && mv "$f.new" "$f"
	echo "key written to $f"
	just padc-hub-plan
	echo "review the plan, then run: just padc-hub-apply"

# Pad C hub (#125): prove the mesh from a private userspace tailscaled, so the tailnet of this host stays untouched
padc-mesh-probe env:
	#!/usr/bin/env bash
	set -euo pipefail
	env={{quote(env)}}
	case "$env" in dev|stage|prod) ;; *) echo "env must be dev, stage or prod" >&2; exit 2;; esac
	export SRDP_DOMAIN="$env.hhs.{{padc_zone}}"
	exec scripts/padc-mesh-session.sh "$env" just _padc-mesh-probe-checks "$env"

# The checks of padc-mesh-probe. They run inside scripts/padc-mesh-session.sh, which sets the MESH_ variables and cleans up.
_padc-mesh-probe-checks env:
	#!/usr/bin/env bash
	set -euo pipefail
	umask 077
	env={{quote(env)}}
	sock="$MESH_SOCKET"
	proxy="$MESH_PROXY"
	# Without -F none, ssh refuses the system config in a sandbox that maps the owner of system files.
	hub_ssh() { ssh -F none -i "$HOME/.config/platform/padc-hub-ssh" -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=accept-new "debian@$MESH_HUB_ADDRESS" "$@"; }
	router_ip="$(just _padc-tofu "$env" PLAN output -raw mesh_router_private_ip)"
	just _padc-tofu "$env" PLAN output -raw kubeconfig > "$MESH_WORK_DIR/kubeconfig"
	export KUBECONFIG="$MESH_WORK_DIR/kubeconfig"
	cluster="$(kubectl config view --minify -o jsonpath='{.clusters[0].name}')"
	server="$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')"
	kubectl config set-cluster "$cluster" --proxy-url="socks5://$proxy" >/dev/null
	mesh_ip="$(hub_ssh sudo headscale nodes list -o json | jq -er --arg tag "tag:router-$env" '[.[] | select((.tags // []) | index($tag))][0].ip_addresses | map(select(contains("."))) | first')"
	status=0
	# A userspace tailscaled sends every destination outside the tailnet through the host dialer, so this check proves the API is closed without the mesh.
	echo "== 0. API without the mesh and the router routes in the tailnet"
	check_direct() {
		if curl -sk --noproxy '*' --max-time 10 "$server/version" >/dev/null 2>&1; then
			echo "API reachable without the mesh: break-glass still open" >&2
			status=1
		else
			echo "API unreachable without the mesh (expected)"
		fi
	}
	check_direct
	subnet="$(just _padc-tofu "$env" PLAN output -raw subnet_cidr)"
	api_host="${server#https://}"
	api_host="${api_host%%/*}"
	api_host="${api_host%%:*}"
	api_ip="$(getent ahostsv4 "$api_host" | awk 'NR == 1 {print $1}')"
	route_ok=no
	for _ in $(seq 1 15); do
		if tailscale --socket="$sock" status --json | jq -e --arg tag "tag:router-$env" --arg subnet "$subnet" --arg api "$api_ip/32" '[.Peer[] | select((.Tags // []) | index($tag)) | select((.PrimaryRoutes // []) | (index($subnet) != null and index($api) != null))] | length > 0' >/dev/null; then route_ok=yes; break; fi
		sleep 2
	done
	if [ "$route_ok" != yes ]; then
		echo "no peer tag:router-$env with PrimaryRoutes $subnet and $api_ip/32: the router did not join or its routes are not approved" >&2
		exit 1
	fi
	echo "router peer holds $subnet and $api_ip/32 (expected)"
	echo "== 1. kubectl get nodes -o wide through the mesh"
	kubectl get nodes -o wide || status=1
	echo "== 2. API /version through the mesh"
	check_version() {
		if ! curl -sk --max-time 20 --socks5-hostname "$proxy" "$server/version"; then
			echo "API /version through the mesh failed. See \"Connections through the mesh time out\" in docs/11-operator-mesh.md." >&2
			status=1
		fi
	}
	check_version
	echo
	# Dial host:port through the SOCKS proxy. Sets dial_granted (yes or no) and dial_rc (curl exit code).
	dial() {
		local out
		set +e
		out="$(curl -sv --max-time 10 --socks5-hostname "$proxy" -o /dev/null "telnet://$1:$2" </dev/null 2>&1)"
		dial_rc=$?
		set -e
		# curl 7 and curl 8 word the SOCKS grant and the SOCKS refusal differently.
		dial_granted=no
		if grep -qE 'SOCKS5 request granted|Opened SOCKS connection' <<<"$out"; then dial_granted=yes; fi
		dial_socks_reply=no
		if grep -qE 'SOCKS5 connect to .* failed|cannot complete SOCKS5 connection to' <<<"$out"; then dial_socks_reply=yes; fi
	}
	# Control: port 443 on the API host is allowed by the ACL, so the negative checks below mean something.
	check_control() {
		dial "$api_host" 443
		if [ "$dial_granted" != yes ]; then
			echo "control failed: no SOCKS grant for $api_host:443 (curl exit $dial_rc), so the blocked checks prove nothing. Check that probe (the ACL holds probe@) is in TF_VAR_operators, so the ACL admits the probe user. If the dial timed out, see \"Connections through the mesh time out\" in docs/11-operator-mesh.md." >&2
			exit 1
		fi
	}
	check_control
	echo "control: $api_host:443 granted (expected)"
	# Blocked means the SOCKS server refused (curl 7 with a SOCKS5 failure reply, or 97) or the dial timed out (28).
	# Any other failure, such as a dead proxy, counts as an error.
	port_blocked() {
		dial "$1" "$2"
		if [ "$dial_granted" = yes ]; then
			echo "$1:$2 reachable (expected to fail)"
			status=1
		elif [ "$dial_rc" = 97 ] || [ "$dial_rc" = 28 ] || { [ "$dial_rc" = 7 ] && [ "$dial_socks_reply" = yes ]; }; then
			echo "$1:$2 blocked (expected, curl exit $dial_rc)"
		else
			echo "$1:$2 error (curl exit $dial_rc, no SOCKS answer)" >&2
			status=1
		fi
	}
	echo "== 3. port 22 on the router subnet IP"
	port_blocked "$router_ip" 22
	echo "== 4. port 10250 on a node and port 22 on the router mesh IP"
	node_ip="$(kubectl get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}')"
	port_blocked "$node_ip" 10250
	port_blocked "$mesh_ip" 22
	exit "$status"

# Pad C hub (#338): prove that the Atlantis UI answers only through the mesh and that the public path passes only POST /events
padc-atlantis-probe server:
	#!/usr/bin/env bash
	set -euo pipefail
	umask 077
	server={{quote(server)}}
	case "$server" in
		nonprod) zone_env=dev ;;
		prod) zone_env=prod ;;
		*) echo "server must be nonprod or prod" >&2; exit 2 ;;
	esac
	host="atlantis.$zone_env.hhs.{{padc_zone}}"
	cfg="$HOME/.config/platform"
	hub=deploy/opentofu/ovhcloud/lakehouse/hub
	tmp="$(mktemp -d)"
	sock="$tmp/ts.sock"
	proxy=localhost:1055
	tsd_pid=""
	user_id=""
	hub_ip=""
	public_ip=""
	status=0
	# ssh names the address in its warnings and errors, so its stderr stays in the temp dir.
	hub_ssh() { ssh -i "$cfg/padc-hub-ssh" -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=accept-new "debian@$hub_ip" "$@" 2>>"$tmp/ssh.log"; }
	vm_ssh() { ssh -i "$cfg/padc-hub-ssh" -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=accept-new "debian@$public_ip" "$@" 2>>"$tmp/ssh.log"; }
	cleanup() {
		set +e
		if [ -n "$tsd_pid" ]; then kill "$tsd_pid" 2>/dev/null; fi
		if [ -n "$hub_ip" ]; then
			node_id="$(hub_ssh sudo headscale nodes list -o json | jq -r --arg n "probe-atlantis-$server" '[.[]? | select(.name == $n)][0].id // empty')"
			if [ -n "$node_id" ]; then hub_ssh sudo headscale nodes delete --identifier "$node_id" --force >/dev/null; fi
			if [ -n "$user_id" ]; then hub_ssh sudo headscale users destroy --identifier "$user_id" --force >/dev/null; fi
		fi
		rm -rf "$tmp"
	}
	trap cleanup EXIT
	# Read only the outputs that are no secret, so the other hub outputs stay out of this shell.
	tofu_hub() { (cd "$hub" && source "$cfg/ovhcloud-hub.secrets" && tofu init -input=false -backend-config="path=$cfg/ovhcloud-padc-hub.tfstate" >/dev/null && tofu output "$@"); }
	public_ip="$(tofu_hub -json atlantis_public_ips | jq -er --arg s "$server" '.[$s] // empty')" || { echo "atlantis-$server has no public IP in the hub outputs: is atlantis_enabled on?" >&2; exit 1; }
	# Port 443 is open only to GitHub, so the public path is checked on the VM itself.
	# --resolve keeps the Traefik router and the certificate that GitHub sees. Prints the HTTP status, or 000 without an answer.
	public_status() {
		local method="$1" path="$2" code
		code="$(vm_ssh "curl -s -o /dev/null -w '%{http_code}' --noproxy '*' --max-time 10 -X $method --resolve $host:443:127.0.0.1 https://$host$path" || true)"
		[ -n "$code" ] || echo "no answer over ssh from atlantis-$server" >&2
		case "$code" in [0-9][0-9][0-9]) printf '%s' "$code" ;; *) printf '000' ;; esac
	}
	public_check() {
		local nr="$1" method="$2" path="$3" want="$4" code
		code="$(public_status "$method" "$path")"
		if [ "$code" = "$want" ]; then
			echo "== $nr. $host $method $path: HTTP $code (expected)"
		else
			echo "== $nr. $host $method $path: HTTP $code (unexpected, want $want)"
			status=1
		fi
	}
	public_check 1 GET / 404
	public_check 2 GET /events 404
	code="$(public_status POST /events)"
	if [ "$code" -ge 400 ] && [ "$code" -le 499 ] && [ "$code" != 404 ]; then
		echo "== 3. $host POST /events without a signature: HTTP $code from Atlantis (expected)"
	else
		echo "== 3. $host POST /events without a signature: HTTP $code (unexpected, want 4xx except 404)"
		status=1
	fi
	# Outside the mesh: dial the public IP from this host and print only the label. --noproxy '*' keeps a proxy from the environment out of the way.
	outside_blocked() {
		local label="$1" port="$2" out rc
		set +e
		out="$(curl -sv --noproxy '*' --connect-timeout 10 --max-time 15 -o /dev/null "telnet://$public_ip:$port" </dev/null 2>&1)"
		rc=$?
		set -e
		if grep -qE 'Connected to|Established connection' <<<"$out"; then
			echo "== 4. $label from outside the mesh: connected, curl exit $rc (unexpected)"
			status=1
		elif [ "$rc" = 28 ] || [ "$rc" = 7 ]; then
			echo "== 4. $label from outside the mesh: no connection, curl exit $rc (expected)"
		else
			echo "== 4. $label from outside the mesh: error, curl exit $rc (unexpected)" >&2
			status=1
		fi
	}
	outside_blocked "$host:4141" 4141
	outside_blocked "$host:443" 443
	login_server="$(tofu_hub -raw mesh_login_server)"
	hub_ip="$(tofu_hub -raw mesh_public_ip)"
	# A user from an earlier failed run is reused, the trap removes it again.
	user_id="$(hub_ssh sudo headscale users list -o json | jq -r '[.[]? | select(.name == "probe")][0].id // empty')"
	if [ -z "$user_id" ]; then
		user_id="$(hub_ssh sudo headscale users create probe -o json | jq -er .id)"
	fi
	# The key goes from stdout of ssh straight into a file, never into a variable or an argument.
	hub_ssh sudo headscale preauthkeys create --user "$user_id" --expiration 10m -o json | jq -er .key > "$tmp/auth.key"
	tailscaled --tun=userspace-networking --statedir="$tmp/state" --socket="$sock" --socks5-server="$proxy" --port=0 >"$tmp/tailscaled.log" 2>&1 &
	tsd_pid=$!
	for _ in $(seq 1 30); do [ -S "$sock" ] && break; sleep 1; done
	if ! tailscale --socket="$sock" up --login-server="$login_server" --auth-key=file:"$tmp/auth.key" --hostname="probe-atlantis-$server" --timeout=60s >"$tmp/up.log" 2>&1; then
		echo "== 5. probe-atlantis-$server did not join the mesh (unexpected)" >&2
		exit 1
	fi
	mesh_ip="$(hub_ssh sudo headscale nodes list -o json | jq -r --arg tag "tag:atlantis-$server" '[.[]? | select(.online == true) | select((.tags // []) | index($tag))][0].ip_addresses // [] | map(select(contains("."))) | first // empty')"
	if [ -z "$mesh_ip" ]; then
		echo "== 5. atlantis-$server: no online node with tag:atlantis-$server (unexpected)"
		exit 1
	fi
	ui_code=000
	for _ in $(seq 1 10); do
		ui_code="$(curl -s --max-time 20 --socks5-hostname "$proxy" -o "$tmp/ui.html" -w '%{http_code}' "http://$mesh_ip:4141/" || true)"
		[ "$ui_code" = 200 ] && break
		sleep 3
	done
	if [ "$ui_code" = 200 ] && grep -qi atlantis "$tmp/ui.html"; then
		echo "== 5. atlantis-$server:4141 through the mesh: HTTP $ui_code with the Atlantis page (expected)"
	else
		echo "== 5. atlantis-$server:4141 through the mesh: HTTP $ui_code (unexpected, want 200 with the Atlantis page)"
		echo "The ACL admits group:operators only, so check that probe is in TF_VAR_operators." >&2
		status=1
	fi
	# Dial through the SOCKS proxy and print only the label.
	# Blocked means a SOCKS refusal (curl 7 with a SOCKS5 failure reply, or 97) or a timeout (28). Any other failure is an error.
	atlantis_port_blocked() {
		local label="$1" target="$2" port="$3" out rc granted=no socks_reply=no
		set +e
		out="$(curl -sv --max-time 10 --socks5-hostname "$proxy" -o /dev/null "telnet://$target:$port" </dev/null 2>&1)"
		rc=$?
		set -e
		# curl 7 and curl 8 word the SOCKS grant and the SOCKS refusal differently.
		if grep -qE 'SOCKS5 request granted|Opened SOCKS connection' <<<"$out"; then granted=yes; fi
		if grep -qE 'SOCKS5 connect to .* failed|cannot complete SOCKS5 connection to' <<<"$out"; then socks_reply=yes; fi
		if [ "$granted" = yes ]; then
			echo "== 6. $label through the mesh: reachable, curl exit $rc (unexpected)"
			status=1
		elif [ "$rc" = 97 ] || [ "$rc" = 28 ] || { [ "$rc" = 7 ] && [ "$socks_reply" = yes ]; }; then
			echo "== 6. $label through the mesh: blocked, curl exit $rc (expected)"
		else
			echo "== 6. $label through the mesh: error, curl exit $rc, no SOCKS answer (unexpected)" >&2
			status=1
		fi
	}
	atlantis_port_blocked "atlantis-$server:22" "$mesh_ip" 22
	exit "$status"

# Pad C hub (#123): apply the saved plan and write the DNS keys to ~/.config/platform/ovhcloud-padc-dns.secrets
padc-hub-apply:
	#!/usr/bin/env bash
	set -euo pipefail
	root="$PWD"
	mkdir -p "$HOME/.config/platform" && chmod 700 "$HOME/.config/platform"
	# The saved plan holds secret values.
	umask 077
	dir=$(mktemp -d)
	trap 'rm -rf "$dir"' EXIT
	{{_tofu_guarded_apply}}
	(
	  cd deploy/opentofu/ovhcloud/lakehouse/hub
	  source "$HOME/.config/platform/ovhcloud-hub.secrets"
	  tofu init -input=false -backend-config="path=$HOME/.config/platform/ovhcloud-padc-hub.tfstate"
	  read_state "$dir/state" "cannot read the hub state, nothing was applied" tofu state list
	  tofu show -json "$HOME/.config/platform/ovhcloud-padc-hub.tfplan" > "$dir/plan.json"
	  PYTHONPATH="$root/src" uv run --no-project python -m srdp.setup.plan_guard "$dir/state" "$dir/plan.json" "just padc-hub-plan, then just padc-hub-apply" ""
	  tofu apply -input=false "$HOME/.config/platform/ovhcloud-padc-hub.tfplan"
	  rm -f "$HOME/.config/platform/ovhcloud-padc-hub.tfplan"
	)
	umask 077 && set -o pipefail && cd deploy/opentofu/ovhcloud/lakehouse/hub && f="$HOME/.config/platform/ovhcloud-padc-dns.secrets" && tofu output -json | jq -r '. as $o | ("dev", "stage", "prod") as $e | "DNS_\($e | ascii_upcase)_CLIENT_ID=\($o.dns_client_ids.value[$e] // error("no client ID for \($e)"))", "DNS_\($e | ascii_upcase)_CLIENT_SECRET=\($o.dns_client_secrets.value[$e] // error("no client secret for \($e)"))"' > "$f.new" && mv "$f.new" "$f" && echo "keys written to $f" || exit 1
	tofu output parent_name_servers

# Pad C hub (#123): prove that the dev DNS key writes only in its own zone (OVHcloud answers 404 for a zone without rights)
padc-dns-key-check:
	#!/usr/bin/env bash
	set -euo pipefail
	umask 077
	f="$HOME/.config/platform/ovhcloud-padc-dns.secrets"
	tmp=$(mktemp)
	record_id=""
	token=""
	zone=""
	trap 'if [ -n "$record_id" ]; then curl -sS -o /dev/null --config <(printf "header = \"Authorization: Bearer %s\"\n" "$token") -X DELETE "https://eu.api.ovh.com/v1/domain/zone/$zone/record/$record_id" || true; fi; rm -f "$tmp"' EXIT
	get_token() {
		local client_id client_secret
		client_id=$(sed -n "s/^DNS_$1_CLIENT_ID=//p" "$f")
		client_secret=$(sed -n "s/^DNS_$1_CLIENT_SECRET=//p" "$f")
		curl -sS -f --config <(printf 'data-urlencode = "client_id=%s"\ndata-urlencode = "client_secret=%s"\n' "$client_id" "$client_secret") -d grant_type=client_credentials -d scope=all https://www.ovh.com/auth/oauth2/token | jq -er .access_token
	}
	status=0
	# A wrong zone name also gives 404, so prove first that the zone answers to its own key.
	control() {
		local own code
		own=$(get_token "$1")
		code=$(curl -sS -o /dev/null -w '%{http_code}' --config <(printf 'header = "Authorization: Bearer %s"\n' "$own") "https://eu.api.ovh.com/v1/domain/zone/$2/record")
		echo "$2 with its own key: HTTP $code (expected 200)"
		if [ "$code" != 200 ]; then status=1; fi
	}
	control STAGE stage.hhs.{{padc_zone}}
	control PROD prod.hhs.{{padc_zone}}
	token=$(get_token DEV)
	attempt() {
		zone="$1"; sub="$2"; expected="$3"
		body=$(jq -nc --arg sub "$sub" --arg q '"key-check"' '{fieldType: "TXT", subDomain: $sub, target: $q, ttl: 60}')
		code=$(curl -sS -o "$tmp" -w '%{http_code}' --config <(printf 'header = "Authorization: Bearer %s"\n' "$token") -H 'Content-Type: application/json' -X POST --data "$body" "https://eu.api.ovh.com/v1/domain/zone/$zone/record")
		echo "$zone $sub: HTTP $code (expected $expected)"
		if [ "$code" = 200 ]; then record_id=$(jq -r .id "$tmp"); fi
		if [ "$code" != "$expected" ]; then status=1; fi
	}
	attempt dev.hhs.{{padc_zone}} _srdp-key-check 200
	if [ -n "$record_id" ]; then
		curl -sS -o /dev/null --config <(printf 'header = "Authorization: Bearer %s"\n' "$token") -X DELETE "https://eu.api.ovh.com/v1/domain/zone/dev.hhs.{{padc_zone}}/record/$record_id"
		record_id=""
		curl -sS -o /dev/null --config <(printf 'header = "Authorization: Bearer %s"\n' "$token") -X POST "https://eu.api.ovh.com/v1/domain/zone/dev.hhs.{{padc_zone}}/refresh"
	fi
	attempt stage.hhs.{{padc_zone}} _srdp-key-check 404
	attempt prod.hhs.{{padc_zone}} _srdp-key-check 404
	attempt {{padc_zone}} _srdp-key-check.dev.hhs 404
	exit "$status"

# Pad C: build one environment, or finish a build that stopped. With a mesh router it stops on a hub change, for review. See docs/06-deployment.md.
padc-up env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	{{_padc_destroy_on_main}}
	destroy_on_main "origin/main has deploy/opentofu/ovhcloud/lakehouse/envs/$env/DESTROY: merge the PR that removes it, then run just padc-up $env again"
	just padc-apply "$env"
	just padc-use-kubeconfig "$env"
	just padc-secrets "$env"
	if grep -qx 'TF_VAR_mesh_router=true' "$secrets"; then
	  # The hub reads the routes of the environment from Secret Manager.
	  plan=$(just padc-hub-plan)
	  printf '%s\n' "$plan"
	  case "$plan" in
	    *"No changes."*) ;;
	    *) echo "the hub has changes: review the plan, run just padc-hub-apply, then run just padc-up $env again" >&2; exit 1;;
	  esac
	fi
	export KUBECONFIG="$cfg/kubeconfig-padc-$env.yaml"
	PYTHONPATH=src uv run --no-project python -m srdp.setup.padc_env sync
	just padc-oidc "$env"
	openmetadata=$(kubectl get helmreleases.helm.toolkit.fluxcd.io --all-namespaces --field-selector metadata.name=openmetadata --output name)
	if [ -n "$openmetadata" ]; then
	  just padc-openmetadata-setup "$env"
	fi

# Pad C: remove SRDP, its load balancers, DNS records and volumes from one environment, then open the destroy PR for Atlantis. Secret Manager keeps its values. Stops while integration/envs/<env> has resources.
padc-down env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	# The integration cluster hangs on the network of pad C, also in platform-demo for dev (ADR 0023), so pad D goes first.
	dir=$(mktemp -d)
	trap 'rm -rf "$dir"' EXIT
	{{_tofu_guarded_apply}}
	# state list needs none of the TF_VAR_* of _padd-tofu, so a secrets file without INTEGRATION_OKMS_ID still works.
	read_state "$dir/padd-state" "cannot read the state of integration/envs/$env, padc-down stopped before any change; run just padc-access $env first if its access state predates the pad D policy" just _ovhcloud-tofu integration "$env" PLAN state list
	if [ "$state_missing" = yes ]; then
	  echo "integration/envs/$env has no state, go on"
	fi
	padd_state="$(cat "$dir/padd-state")"
	if [ -n "$padd_state" ]; then
	  echo "integration/envs/$env still has resources: run just padd-down $env first, then run just padc-down $env again" >&2
	  exit 1
	fi
	just padc-use-kubeconfig "$env"
	export KUBECONFIG="$cfg/kubeconfig-padc-$env.yaml"
	PYTHONPATH=src uv run --no-project python -m srdp.setup.padc_env drain "$env" "$env.hhs.{{padc_zone}}" "$cfg/ovhcloud-padc-dns.secrets"
	just _padc-destroy "$env"

# Owner recipe of padc-down: open the destroy PR of lakehouse/envs/<env> for Atlantis (#337).
# Step 1 stops when a destroy of the env is not finished, or its branch is on origin. Step 2 copies the lake bucket to ~/.local/share/platform with the key of its owner. Step 3 empties the bucket. Step 4 opens the PR as the agent App.
# Atlantis plans and applies after a comment in the PR. The recipe prints those commands.
_padc-destroy env:
	#!/usr/bin/env bash
	env={{quote(env)}}
	umask 077
	{{_padc_prelude}}
	{{_padc_destroy_on_main}}
	fail() { echo "_padc-destroy: step $1 ($2) of $env failed; run just padc-down $env again after the fix$3" >&2; exit 1; }
	destroy_pr() { PYTHONPATH=src uv run --no-project --with 'pyjwt[crypto]==2.15.0' python -m srdp.setup.padc_destroy_pr "$@"; }
	lake() { PYTHONPATH=src uv run --no-project --with 'boto3==1.44.21' python -m srdp.setup.padc_lake "$@"; }
	destroy_on_main "an earlier destroy of $env is not finished: origin/main has deploy/opentofu/ovhcloud/lakehouse/envs/$env/DESTROY" "_padc-destroy: step 1 (check) of $env failed; run just padc-down $env again after the fix"
	origin=$(git remote get-url origin) || fail 1 check ""
	destroy_pr check "$env" "$origin" "$cfg" || fail 1 check ""
	copy="$HOME/.local/share/platform/lake-$env-$(date -u +%Y%m%dT%H%M%SZ)"
	s3_host=$(just _padc-tofu "$env" PLAN output -raw s3_host) || fail 2 copy ""
	region=$(just _padc-tofu "$env" PLAN output -raw s3_region) || fail 2 copy ""
	bucket=$(just _padc-tofu "$env" PLAN output -raw lake_bucket) || fail 2 copy ""
	key_id=$(just _padc-tofu "$env" PLAN output -raw lake_owner_access_key_id) || fail 2 copy ""
	secret_key=$(just _padc-tofu "$env" PLAN output -raw lake_owner_secret_access_key) || fail 2 copy ""
	export PADC_LAKE_BUCKET="$bucket" PADC_LAKE_ENDPOINT="https://$s3_host" PADC_LAKE_REGION="$region" PADC_LAKE_ACCESS_KEY_ID="$key_id" PADC_LAKE_SECRET_ACCESS_KEY="$secret_key"
	lake copy "$copy/$bucket" || fail 2 copy ""
	kept="; complete copy of: $bucket, in $copy"
	lake empty || fail 3 empty "$kept"
	unset bucket s3_host region key_id secret_key PADC_LAKE_BUCKET PADC_LAKE_ENDPOINT PADC_LAKE_REGION PADC_LAKE_ACCESS_KEY_ID PADC_LAKE_SECRET_ACCESS_KEY
	url=$(destroy_pr open "$env" "$origin" "$cfg") || fail 4 open "$kept"
	case "$env" in prod) atlantis=atlantis-prod;; *) atlantis=atlantis;; esac
	echo "Destroy PR of $env: $url"
	echo "Wait for green checks and the plan of Atlantis. Without a plan, comment: $atlantis plan -d deploy/opentofu/ovhcloud/lakehouse/envs/$env"
	echo "Read the plan in the PR."
	echo "Then comment: $atlantis apply -d deploy/opentofu/ovhcloud/lakehouse/envs/$env"

# Provision the OVHcloud cluster with OpenTofu
prod-apply:
	cd deploy/opentofu/ovhcloud && source ./secrets.sh && tofu init -backend-config=backend.hcl && tofu apply -auto-approve

# Create or update the off-site backup bucket; its state stays when the cluster goes
prod-backup-bucket:
	cd deploy/opentofu/ovhcloud/backup && source ../secrets.sh && tofu init -backend-config=../backend.hcl && tofu apply -auto-approve

# List the resources in the OpenTofu state of the OVHcloud cluster. A state that does not exist yet gives no lines. Run tofu init first.
prod-state-list:
	#!/usr/bin/env bash
	set -euo pipefail
	cd deploy/opentofu/ovhcloud
	source ./secrets.sh
	errors="$(mktemp)"
	trap 'rm -f "$errors"' EXIT
	if ! tofu state list 2> "$errors" && ! grep -qF 'No state file was found' "$errors"; then
		cat "$errors" >&2
		exit 1
	fi

# Tear down the OVHcloud cluster
prod-destroy:
	just prod-uninstall || echo "Helm uninstall skipped (cluster may already be down)"
	cd deploy/opentofu/ovhcloud && source ./secrets.sh && tofu init -input=false -backend-config=backend.hcl && tofu destroy -auto-approve

# Write the OVHcloud kubeconfig locally
prod-use-kubeconfig:
	cd deploy/opentofu/ovhcloud && source ./secrets.sh && tofu init -input=false -backend-config=backend.hcl && umask 077 && tofu output -raw kubeconfig > "{{kubeconfig}}" && chmod 600 "{{kubeconfig}}" && echo "kubeconfig written to {{kubeconfig}}"

# Print Traefik's LoadBalancer IP
prod-get-values:
	@echo "Fetching dynamic values..."
	@if [ ! -f "{{kubeconfig}}" ]; then echo "kubeconfig not found, run 'just prod-use-kubeconfig' first"; exit 1; fi
	@KUBECONFIG="{{kubeconfig}}" kubectl get svc srdp-traefik -n {{namespace}} -o jsonpath='{.status.loadBalancer.ingress[0].ip}' | xargs -I{} printf "LOAD_BALANCER_IP:\t%s\n" "{}"

# Deploy only Traefik, to get the first LoadBalancer IP
prod-traefik-only: chart-deps
	cd deploy/kubernetes && \
		if [ ! -f "{{kubeconfig}}" ]; then echo "kubeconfig not found, run 'just prod-use-kubeconfig' first"; exit 1; fi; \
		export KUBECONFIG="{{kubeconfig}}"; \
		just _traefik-crds && \
		helm upgrade --install srdp srdp-chart --namespace {{namespace}} --create-namespace -f srdp-chart/values-prod.yaml {{registry_args}} {{prod_traefik_only_args}}

# Deploy Traefik plus the auth stack only
prod-auth-only: chart-deps
	cd deploy/kubernetes && \
		if [ ! -f "{{kubeconfig}}" ]; then echo "kubeconfig not found, run 'just prod-use-kubeconfig' first"; exit 1; fi; \
		export KUBECONFIG="{{kubeconfig}}"; \
		just _traefik-crds && \
		helm upgrade srdp srdp-chart --namespace {{namespace}} --reset-values -f srdp-chart/values-prod.yaml {{registry_args}} {{prod_auth_only_args}}

# Deploy the complete production stack
prod-full: chart-deps
	cd deploy/kubernetes && \
		if [ ! -f "{{kubeconfig}}" ]; then echo "kubeconfig not found, run 'just prod-use-kubeconfig' first"; exit 1; fi; \
		export KUBECONFIG="{{kubeconfig}}"; \
		just _traefik-crds && \
		helm upgrade srdp srdp-chart --namespace {{namespace}} --reset-values -f srdp-chart/values-prod.yaml {{registry_args}}

# Deploy the released chart with the platform and HR layers, the pinned project tags come from the package
prod-full-platform version:
	#!/usr/bin/env bash
	set -euo pipefail
	cd deploy/kubernetes
	if [ ! -f "{{kubeconfig}}" ]; then echo "kubeconfig not found, run 'just prod-use-kubeconfig' first"; exit 1; fi
	export KUBECONFIG="{{kubeconfig}}"
	tmp="$(mktemp -d)"
	trap 'rm -rf "$tmp"' EXIT
	helm pull oci://{{project_registry}}/charts/srdp-chart --version {{version}} --untar --untardir "$tmp"
	just _traefik-crds "$tmp/srdp-chart"
	helm upgrade srdp "$tmp/srdp-chart" --namespace {{namespace}} --reset-values -f srdp-chart/values-prod.yaml -f "$tmp/srdp-chart/values-platform.yaml" -f "$tmp/srdp-chart/values-hr.yaml" -f "$tmp/srdp-chart/values-ovhcloud-hr.yaml" {{registry_args}}

# Set the demo project, roles and service accounts in Zitadel and the project ID ConfigMap on the OVHcloud cluster
prod-demo-accounts secrets_dir="~/.config/platform/ovhcloud":
	#!/usr/bin/env bash
	set -euo pipefail
	if [ ! -f "{{kubeconfig}}" ]; then echo "kubeconfig not found, run 'just prod-use-kubeconfig' first"; exit 1; fi
	export KUBECONFIG="{{kubeconfig}}"
	dir={{quote(secrets_dir)}}
	dir="${dir/#\~/$HOME}"
	mkdir -p -m 700 "$dir"
	domain="$(helm get values srdp --namespace {{namespace}} -o json | jq -r .global.domain)"
	uv run --no-project python src/srdp/setup/local_secrets.py demo-accounts-kind {{namespace}} "$domain" "$dir"

# Create the Zitadel user demo-viewer for demo-record-install on the OVHcloud cluster, without admin rights
prod-demo-viewer secrets_dir="~/.config/platform/ovhcloud":
	#!/usr/bin/env bash
	set -euo pipefail
	umask 077
	if [ ! -f "{{kubeconfig}}" ]; then echo "kubeconfig not found, run 'just prod-use-kubeconfig' first"; exit 1; fi
	export KUBECONFIG="{{kubeconfig}}"
	dir={{quote(secrets_dir)}}
	dir="${dir/#\~/$HOME}"
	mkdir -p -m 700 "$dir"
	domain="$(helm get values srdp --namespace {{namespace}} -o json | jq -er .global.domain)"
	token_file="$(mktemp)"
	trap 'rm -f "$token_file"' EXIT
	kubectl -n {{namespace}} get secret iam-admin-pat -o jsonpath='{.data.pat}' | base64 -d > "$token_file" || true
	[ -s "$token_file" ] || { echo "Secret iam-admin-pat not found, is Zitadel deployed?" >&2; exit 1; }
	unset SSL_CERT_FILE
	SRDP_DOMAIN="$domain" SRDP_ADMIN_PAT_PATH="$token_file" SRDP_SECRETS_DIR="$dir" PYTHONPATH=projects/hr/src:e2e uv run python e2e/record_viewer.py

# Start the HR chain job in the HR code location and wait for its result
prod-hr-chain:
	#!/usr/bin/env bash
	set -euo pipefail
	if [ ! -f "{{kubeconfig}}" ]; then echo "kubeconfig not found, run 'just prod-use-kubeconfig' first"; exit 1; fi
	export KUBECONFIG="{{kubeconfig}}"
	kubectl -n {{namespace}} exec deploy/srdp-dagster-user-deployments-hr -c dagster-user-deployments -- python -c "import os; os.environ['CHECK_GRAPHQL_URL'] = 'http://srdp-dagster-webserver.{{namespace}}.svc.cluster.local:80/graphql'; import logging; logging.basicConfig(level=logging.INFO); from etl.cli import main; main(['chain'])"

# Check the OEAPI without token, without role and with role, and print the status codes only
prod-oeapi-check secrets_dir="~/.config/platform/ovhcloud":
	#!/usr/bin/env bash
	set -euo pipefail
	if [ ! -f "{{kubeconfig}}" ]; then echo "kubeconfig not found, run 'just prod-use-kubeconfig' first"; exit 1; fi
	export KUBECONFIG="{{kubeconfig}}"
	dir={{quote(secrets_dir)}}
	dir="${dir/#\~/$HOME}"
	accounts="$dir/zitadel-service-accounts-kind.secrets"
	value() { grep -m1 "^$1=" "$accounts" | cut -d= -f2-; }
	domain="$(helm get values srdp --namespace {{namespace}} -o json | jq -r .global.domain)"
	project_id="$(kubectl -n {{namespace}} get configmap srdp-oeapi -o jsonpath='{.data.project-id}')"
	scope="openid urn:zitadel:iam:org:project:id:$project_id:aud urn:zitadel:iam:org:projects:roles"
	curl_max_time=20
	fetch_token() {
		if ! curl -s --max-time "$curl_max_time" --config <(printf 'user = "%s:%s"\n' "$(value "CLIENT_ID_$1")" "$(value "CLIENT_SECRET_$1")") "https://auth.$domain/oauth/v2/token" -d grant_type=client_credentials --data-urlencode "scope=$scope" | jq -er .access_token 2>/dev/null; then
			echo "token fetch failed for account $1" >&2
			return 1
		fi
	}
	status() {
		if [ -z "$1" ]; then
			curl -s --max-time "$curl_max_time" -o /dev/null -w '%{http_code}' "https://api.$domain/persons" || { rc=$?; echo "API call to /persons failed with exit $rc" >&2; return 1; }
		else
			curl -s --max-time "$curl_max_time" -o /dev/null -w '%{http_code}' --config <(printf 'header = "Authorization: Bearer %s"\n' "$1") "https://api.$domain/persons" || { rc=$?; echo "API call to /persons failed with exit $rc" >&2; return 1; }
		fi
	}
	code_none="$(status "")"
	token_norole="$(fetch_token NO_ROLE)"
	code_norole="$(status "$token_norole")"
	token_role="$(fetch_token WITH_ROLE)"
	code_role="$(status "$token_role")"
	echo "no-token=$code_none no-role=$code_norole with-role=$code_role"
	[ "$code_none $code_norole $code_role" = "401 403 200" ]

# Uninstall the production Helm release and release the LoadBalancer
prod-uninstall:
	cd deploy/kubernetes && \
		if [ ! -f "{{kubeconfig}}" ]; then echo "kubeconfig not found, run 'just prod-use-kubeconfig' first"; exit 1; fi; \
		export KUBECONFIG="{{kubeconfig}}"; \
		echo "Deleting LoadBalancer service (releases the cloud load balancer)..." && \
		kubectl delete svc srdp-traefik -n {{namespace}} --ignore-not-found && \
		echo "Waiting 90s for LB cleanup..." && sleep 90 && \
		helm uninstall srdp -n {{namespace}} || true && \
		kubectl delete jobs --all -n {{namespace}} --ignore-not-found && \
		kubectl delete pvc --all -n {{namespace}} --ignore-not-found && \
		echo "Waiting until the cloud volumes are deleted..." && \
		volumes="$(kubectl get pv -o name)" && \
		{ [ -z "$volumes" ] || kubectl wait --for=delete pv --all --timeout=300s; }

# ─── Scaleway lakehouse testrun (#349) ────────────────────────────────────────

# Platform release of the Scaleway testrun, the same version as deploy/gitops/srdp/base/helmchart.yaml.
scaleway_platform_version := "0.1.0-rc.14"

# Shell prelude of the Scaleway recipes: drop ambient credentials, read scaleway.secrets, set the paths, define the shared checks and state functions.
_scaleway_prelude := '''
set -euo pipefail
umask 077
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_PROFILE SCW_PROFILE SCW_CONFIG_PATH SCW_API_URL SCW_ACCESS_KEY SCW_SECRET_KEY SCW_DEFAULT_ORGANIZATION_ID SCW_DEFAULT_PROJECT_ID SCW_DEFAULT_REGION SCW_DEFAULT_ZONE SRDP_BILLING_ALERT
cfg="$HOME/.config/platform"
secrets="$cfg/scaleway.secrets"
mkdir -p "$cfg" && chmod 700 "$cfg"
[ -f "$secrets" ] || { echo "$secrets not found, copy deploy/opentofu/scaleway/scaleway.secrets.example there" >&2; exit 1; }
[ -n "$(find "$secrets" -maxdepth 0 -perm 600)" ] || echo "warning: $secrets is not mode 600, run chmod 600 $secrets" >&2
set -a
# shellcheck source=/dev/null
. "$secrets"
set +a
: "${SCW_ACCESS_KEY:?SCW_ACCESS_KEY missing in $secrets}" "${SCW_SECRET_KEY:?SCW_SECRET_KEY missing in $secrets}" "${SCW_DEFAULT_ORGANIZATION_ID:?SCW_DEFAULT_ORGANIZATION_ID missing in $secrets}" "${SCW_DEFAULT_PROJECT_ID:?SCW_DEFAULT_PROJECT_ID missing in $secrets}"
region=nl-ams
zone="$region-1"
stack=deploy/opentofu/scaleway
boot_state="$cfg/scaleway-bootstrap.tfstate"
backend="$cfg/scaleway-backend.hcl"
kubeconfig_file="$cfg/kubeconfig-scaleway.yaml"
accounts="$cfg/scaleway/zitadel-service-accounts-kind.secrets"
integration_marker="$cfg/scaleway-integration.on"
require_billing_alert() {
  [ "${SRDP_BILLING_ALERT:-}" = set ] || { echo "billing alert missing: set SRDP_BILLING_ALERT=set in $secrets after the 200 euro alert exists" >&2; exit 1; }
}
# Flux reads the branch on origin, so the local commit must be pushed.
require_pushed_head() {
  local branch remote_ref remote_sha
  branch="$(git branch --show-current)"
  [ -n "$branch" ] || { echo "HEAD is detached, check out the branch that Flux must read" >&2; exit 1; }
  # ls-remote asks origin itself. It runs outside a pipe, so pipefail cannot hide its exit code.
  remote_ref="$(git ls-remote --exit-code origin "refs/heads/$branch")" || { echo "branch $branch is not on origin, run git push -u origin HEAD" >&2; exit 1; }
  remote_sha="${remote_ref%%[[:space:]]*}"
  [ "$(git rev-parse HEAD)" = "$remote_sha" ] || { echo "HEAD differs from $branch on origin, push first, because Flux reads the branch on origin" >&2; exit 1; }
}
# Write the S3 backend config of the stack from the bootstrap outputs. Each step returns 1 on failure, also inside an if.
write_backend() {
  local bucket s3_region endpoint
  bucket="$(cd "$stack/bootstrap" && tofu output -raw state_bucket)" || return 1
  s3_region="$(cd "$stack/bootstrap" && tofu output -raw region)" || return 1
  endpoint="$(cd "$stack/bootstrap" && tofu output -raw s3_endpoint)" || return 1
  printf 'bucket = "%s"\nregion = "%s"\nendpoints = {\n  s3 = "%s"\n}\n' "$bucket" "$s3_region" "$endpoint" > "$backend" || return 1
  chmod 600 "$backend"
}
# Connect this worktree to the state of the bootstrap and of the stack. Each step returns 1 on failure, also inside an if.
init_stack() {
  (cd "$stack/bootstrap" && tofu init -input=false -reconfigure -backend-config="path=$boot_state") || return 1
  write_backend || return 1
  (cd "$stack" && tofu init -input=false -reconfigure -backend-config="$backend") || return 1
}
# Set the ACL of the Kubernetes API to the current operator IP, so a changed IP cannot block tofu or kubectl.
# It runs only with a known IP and an ACL in the state. The targeted plan refreshes only the ACL, the cluster and the gateway IP.
# Before the first apply the backend holds no state, and tofu state list exits 1. A real state error stops the apply or destroy after it.
update_acl() {
  local addresses
  [ -n "${TF_VAR_operator_cidr:-}" ] || return 0
  addresses="$(cd "$stack" && tofu state list 2>/dev/null)" || { echo "tofu state list found no state of the stack, so the ACL update is skipped"; return 0; }
  grep -qx 'scaleway_k8s_acl.srdp' <<<"$addresses" || return 0
  echo "== ACL of the Kubernetes API"
  (cd "$stack" && tofu apply -input=false -auto-approve -target=scaleway_k8s_acl.srdp)
}
'''

# Environment of tofu for the Scaleway recipes: S3 backend keys, stack variables and the operator /32 for the Kubernetes API ACL.
_scaleway_env := '''
# A recipe that sets operator_ip_optional=yes goes on without the IP and leaves TF_VAR_operator_cidr unset (null in tofu).
# tofu destroy does not use the ACL value.
if operator_ip="$(curl -4 -sSf --max-time 10 https://api.ipify.org)" && [[ "$operator_ip" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; then
  export TF_VAR_operator_cidr="$operator_ip/32"
elif [ "${operator_ip_optional:-no}" = yes ]; then
  unset TF_VAR_operator_cidr
  echo "warning: no public IP of the operator from api.ipify.org, TF_VAR_operator_cidr stays unset" >&2
else
  echo "cannot read the public IPv4 address of the operator from api.ipify.org" >&2
  exit 1
fi
export AWS_ACCESS_KEY_ID="$SCW_ACCESS_KEY" AWS_SECRET_ACCESS_KEY="$SCW_SECRET_KEY"
export TF_VAR_project_id="$SCW_DEFAULT_PROJECT_ID" TF_VAR_tofu_access_key="$SCW_ACCESS_KEY"
export TF_VAR_region="$region" TF_VAR_zone="$zone"
TF_VAR_git_branch="$(git branch --show-current)"
export TF_VAR_git_branch
# Only the marker of scaleway-integration-up counts, not a value from scaleway.secrets or the shell.
export TF_VAR_integration_enabled=false
if [ -f "$integration_marker" ]; then TF_VAR_integration_enabled=true; fi
'''

# Scaleway testrun (#349): build the lakehouse in nl-ams as a fresh install, from the pushed branch. Needs SRDP_BILLING_ALERT=set in ~/.config/platform/scaleway.secrets.
scaleway-up:
	#!/usr/bin/env bash
	{{_scaleway_prelude}}
	require_billing_alert
	require_pushed_head
	{{_scaleway_env}}
	echo "== bootstrap: the state bucket"
	(cd "$stack/bootstrap" && tofu init -input=false -reconfigure -backend-config="path=$boot_state" && tofu apply -input=false -auto-approve)
	chmod 600 "$boot_state"
	write_backend
	echo "== stack"
	(cd "$stack" && tofu init -input=false -reconfigure -backend-config="$backend")
	update_acl
	(cd "$stack" && tofu apply -input=false -auto-approve)
	out() { (cd "$stack" && tofu output -raw "$1"); }
	domain="$(out domain)"
	kubernetes_version="$(out kubernetes_version)"
	postgres_version="$(out postgres_version)"
	out kubeconfig > "$kubeconfig_file"
	chmod 600 "$kubeconfig_file"
	export KUBECONFIG="$kubeconfig_file"
	echo "== ExternalSecrets in srdp"
	# Flux applies apps after infra has installed External Secrets, so the seven ExternalSecrets come some minutes after the apply.
	es_expected=7
	es_wait=900
	deadline=$((SECONDS + es_wait))
	until [ "$(kubectl -n srdp get externalsecret -o name 2>/dev/null | grep -c . || true)" -ge "$es_expected" ]; do
		[ "$SECONDS" -lt "$deadline" ] || { echo "fewer than $es_expected ExternalSecrets in srdp after $es_wait s, see kubectl -n flux-system get kustomizations" >&2; exit 1; }
		sleep 10
	done
	kubectl wait --for=condition=Ready externalsecret --all -n srdp --timeout=900s
	uv run --no-project python src/srdp/setup/local_secrets.py kind srdp
	echo "== HelmRelease srdp"
	# The install failed without the generated Secrets. forceAt with the same value as requestedAt makes helm-controller run it again.
	requested="$(date +%s)"
	kubectl -n srdp annotate --overwrite helmrelease.helm.toolkit.fluxcd.io/srdp "reconcile.fluxcd.io/requestedAt=$requested" "reconcile.fluxcd.io/forceAt=$requested"
	# A Ready from before the request does not count, so also wait until helm-controller has handled this request.
	hr_wait=1200
	deadline=$((SECONDS + hr_wait))
	until [ "$(kubectl -n srdp get helmrelease.helm.toolkit.fluxcd.io srdp -o jsonpath='{.status.lastHandledForceAt} {.status.conditions[?(@.type=="Ready")].status}' 2>/dev/null || true)" = "$requested True" ]; do
		if [ "$SECONDS" -ge "$deadline" ]; then
			echo "HelmRelease srdp is not Ready after $hr_wait s:" >&2
			kubectl -n srdp get helmrelease.helm.toolkit.fluxcd.io srdp -o jsonpath='{.status.conditions[?(@.type=="Ready")].message}' >&2 || true
			echo >&2
			exit 1
		fi
		sleep 10
	done
	echo "== certificate of auth.$domain"
	# Zitadel fails on a TLS error at once, so wait until auth.<domain> has a valid certificate.
	cert_wait=900
	deadline=$((SECONDS + cert_wait))
	until curl -sf -o /dev/null --max-time 20 "https://auth.$domain/.well-known/openid-configuration"; do
		if [ "$SECONDS" -ge "$deadline" ]; then
			# sslip.io is not on the Public Suffix List, so all its users share one Let's Encrypt rate limit.
			# The logs go to a variable first: grep -q in a pipe can end kubectl with SIGPIPE, which pipefail reports as a failure.
			traefik_logs="$(kubectl -n srdp logs deployment/srdp-traefik --tail=-1 2>/dev/null || true)"
			if grep -q rateLimited <<<"$traefik_logs"; then
				echo "acme rate limited for sslip.io" >&2
			else
				echo "no valid certificate on auth.$domain" >&2
			fi
			exit 1
		fi
		sleep 10
	done
	uv run --no-project python src/srdp/setup/local_secrets.py oidc-kind srdp "$domain"
	mkdir -p "$cfg/scaleway" && chmod 700 "$cfg/scaleway"
	uv run --no-project python src/srdp/setup/local_secrets.py demo-accounts-kind srdp "$domain" "$cfg/scaleway"
	revision="$(kubectl -n flux-system get gitrepository flux2-sync -o jsonpath='{.status.artifact.revision}')"
	echo "domain: $domain"
	echo "kubernetes_version: $kubernetes_version"
	echo "postgres_version: $postgres_version"
	echo "flux2-sync revision: $revision"

# Add the integration layer to a running Scaleway testrun: the nodes and logical WAL, then Kafka, Gravitee and the integration chart. A second run is safe
scaleway-integration-up:
	#!/usr/bin/env bash
	{{_scaleway_prelude}}
	require_billing_alert
	if [ ! -s "$kubeconfig_file" ]; then echo "kubeconfig not found or empty, run 'just scaleway-up' first" >&2; exit 1; fi
	require_pushed_head
	{{_scaleway_env}}
	export KUBECONFIG="$kubeconfig_file"
	init_stack || { echo "cannot open the state of the stack, see the error above. Without a stack, run 'just scaleway-up' first" >&2; exit 1; }
	# The kubeconfig can stay after scaleway-down, so the state decides. Without outputs in the state, only -json exits 1.
	domain="$(cd "$stack" && tofu output -json domain | jq -er .)" || { echo "no domain in the state, run 'just scaleway-up' first" >&2; exit 1; }
	# Every check that can fail before the paid apply comes first.
	uv run python scripts/cluster_integration_secrets.py --check "$accounts" || { echo "nothing was changed: fix the error above and run the recipe again" >&2; exit 1; }
	touch "$integration_marker"
	export TF_VAR_integration_enabled=true
	trap '[ "$?" = 0 ] || echo "scaleway-integration-up stopped. The extra nodes may be on and each node costs money: fix the error and run the recipe again, or run just scaleway-down" >&2' EXIT
	update_acl
	(cd "$stack" && tofu apply -input=false -auto-approve)
	# Fills srdp-hr-source, srdp-gravitee and srdp-uc3, and keeps the keys that exist.
	uv run --no-project python src/srdp/setup/local_secrets.py kind srdp
	{{_self_just}} _cluster-integration-up "$kubeconfig_file" scaleway "$domain" "$accounts" "{{scaleway_platform_version}}"

# Run the test set against the Scaleway testrun with profile lakehouse or integratie, see docs/demo/testset-cloudrun.md. It wipes the demo data.
scaleway-testset profile="lakehouse":
	#!/usr/bin/env bash
	profile={{quote(profile)}}
	case "$profile" in
	  lakehouse|integratie) ;;
	  *) echo "unknown profile '$profile', use lakehouse or integratie" >&2; exit 2 ;;
	esac
	{{_scaleway_prelude}}
	if [ ! -s "$kubeconfig_file" ]; then echo "kubeconfig not found or empty, run 'just scaleway-up' first" >&2; exit 1; fi
	operator_ip_optional=yes
	{{_scaleway_env}}
	init_stack || { echo "cannot open the state of the stack, see the error above. Without a stack, run 'just scaleway-up' first" >&2; exit 1; }
	update_acl
	# Without outputs in the state, -raw exits 0 with a warning on stdout, and -json exits 1.
	domain="$(cd "$stack" && tofu output -json domain | jq -er .)" || { echo "no domain in the state, run 'just scaleway-up' first" >&2; exit 1; }
	{{_self_just}} _cluster-testset "$kubeconfig_file" "$domain" "$profile" "$accounts"

# Scaleway testrun (#349): remove the integration layer and SRDP from the cluster, destroy the stack and the bootstrap, then count what is left in the Project. Exits 1 on a leftover or a failed destroy.
scaleway-down:
	#!/usr/bin/env bash
	{{_scaleway_prelude}}
	operator_ip_optional=yes
	{{_scaleway_env}}
	# A failed step sets status=1 and the recipe goes on, so the leftover check always runs. The recipe exits with status at the end.
	status=0
	warn() { echo "warning: $*, go on" >&2; }
	echo "== state"
	boot_ready=no
	stack_ready=no
	stack_gone=no
	if [ ! -f "$boot_state" ]; then
		echo "no bootstrap state in $boot_state, so tofu destroys nothing"
	elif (cd "$stack/bootstrap" && tofu init -input=false -reconfigure -backend-config="path=$boot_state"); then
		boot_ready=yes
	else
		echo "error: tofu init of the bootstrap failed" >&2
		status=1
	fi
	if [ "$boot_ready" = yes ]; then
		# scaleway-up stops when the bootstrap apply fails, so a bootstrap without outputs means the stack never ran.
		if ! write_backend; then
			echo "the bootstrap has no outputs, so the stack never ran"
			stack_gone=yes
		elif (cd "$stack" && tofu init -input=false -reconfigure -backend-config="$backend"); then
			stack_ready=yes
		else
			echo "error: tofu init of the stack failed, so the stack and the bootstrap stay" >&2
			status=1
		fi
	fi
	if [ "$stack_ready" = yes ]; then
		update_acl || warn "update of the ACL failed"
	fi
	echo "== SRDP on the cluster"
	# A Kubernetes step that fails, for example because the cluster is gone, prints a warning.
	# delete_additional_resources = true and the leftover check catch what stays.
	if [ "$stack_ready" = yes ] && (cd "$stack" && tofu output -raw kubeconfig) > "$kubeconfig_file" 2>/dev/null; then
		chmod 600 "$kubeconfig_file"
		export KUBECONFIG="$kubeconfig_file"
		# Wait until every object of a kind is deleted. kubectl wait --all fails when nothing is there, so check that first.
		wait_deleted() {
			local names
			names="$(kubectl get "$@" -o name --request-timeout=30s 2>/dev/null)" || { warn "kubectl get $* failed"; return 0; }
			[ -z "$names" ] || kubectl wait --for=delete "$@" --all --timeout=300s --request-timeout=30s || warn "$1 still there after 300 s"
		}
		# --request-timeout ends each API request after 30 s, so an unreachable API cannot block the recipe.
		# Flux must not bring back what the next steps delete.
		kubectl -n flux-system patch kustomization.kustomize.toolkit.fluxcd.io apps --type merge -p '{"spec":{"suspend":true}}' --request-timeout=30s || warn "suspend of Kustomization apps failed"
		# Without a look at the marker: it is on one machine only, and the state is not. The leftover check finds what stays.
		{{_self_just}} _cluster-integration-down "$kubeconfig_file" || warn "integration layer cleanup incomplete"
		# The cloud controller deletes the load balancer while the cluster still runs.
		kubectl -n srdp delete service srdp-traefik --ignore-not-found --timeout=300s --request-timeout=30s || warn "delete of Service srdp-traefik failed"
		# helm-controller uninstalls the release when its HelmRelease goes.
		kubectl -n srdp delete helmrelease.helm.toolkit.fluxcd.io srdp --ignore-not-found --timeout=300s --request-timeout=30s || warn "delete of HelmRelease srdp failed"
		# A Job keeps its pods, so the jobs go before the wait on the pods. Their pods go with them.
		kubectl -n srdp delete jobs --all --ignore-not-found --request-timeout=30s || warn "delete of the jobs in srdp failed"
		wait_deleted pod -n srdp
		# External Secrets clears the finalizer of an ExternalSecret. tofu destroy removes that controller, so the ExternalSecrets go first.
		kubectl -n srdp delete externalsecrets.external-secrets.io --all --ignore-not-found --timeout=300s --request-timeout=30s || warn "delete of the ExternalSecrets in srdp failed"
		# A PVC that a running pod mounts stays Terminating, so the PVCs go after the pods.
		kubectl -n srdp delete pvc --all --ignore-not-found --timeout=300s --request-timeout=30s || warn "delete of the PVCs in srdp failed"
		wait_deleted pv
	else
		rm -f "$kubeconfig_file"
		echo "the state holds no cluster, skip the Kubernetes steps"
	fi
	echo "== tofu destroy"
	# The state of the stack lives in the bootstrap bucket, so the bootstrap goes only after the stack.
	if [ "$stack_ready" = yes ]; then
		if (cd "$stack" && tofu destroy -input=false -auto-approve); then
			stack_gone=yes
			# The Zitadel clients go with the stack. A stale file would pass the pre-check of scaleway-integration-up.
			rm -f "$integration_marker" "$accounts"
		else
			echo "error: tofu destroy of the stack failed, so the bootstrap stays; run just scaleway-down again" >&2
			status=1
		fi
	fi
	if [ "$stack_gone" = yes ]; then
		if (cd "$stack/bootstrap" && tofu init -input=false -reconfigure -backend-config="path=$boot_state" && tofu destroy -input=false -auto-approve); then
			rm -f "$backend" "$kubeconfig_file" "$boot_state" "$boot_state.backup"
		else
			echo "error: tofu destroy of the bootstrap failed, run just scaleway-down again" >&2
			status=1
		fi
	fi
	echo "== leftovers in the Project"
	# The keys go to curl on stdin (--config -), so they are not in the process list. No answer counts as a leftover.
	# Print the body of an answer with HTTP 200. Print the HTTP code of another answer to stderr, and return 1.
	# The label goes first, and the other arguments go to curl. The body can hold an error text, so it is not printed.
	http_body() {
		local label="$1" response code
		shift
		response="$(curl -sS --max-time 30 -w '\n%{http_code}' "$@")" || return 1
		code="${response##*$'\n'}"
		[ "$code" = 200 ] || { echo "$label: HTTP $code" >&2; return 1; }
		printf '%s\n' "${response%$'\n'*}"
	}
	api_count() {
		local body count
		if body="$(printf 'header = "X-Auth-Token: %s"\n' "$SCW_SECRET_KEY" | http_body "$1" --config - "https://api.scaleway.com/$2")" && count="$(jq -er .total_count <<<"$body")"; then
			echo "$1: $count"
			[ "$count" -eq 0 ] || status=1
		else
			echo "$1: no answer" >&2
			status=1
		fi
	}
	# The REST API with X-Auth-Token lists no buckets. S3 ListBuckets lists the buckets of the preferred Project of the key.
	bucket_count() {
		local body count
		if body="$(printf 'user = "%s:%s"\n' "$SCW_ACCESS_KEY" "$SCW_SECRET_KEY" | http_body "s3 buckets" --config - --aws-sigv4 "aws:amz:$region:s3" "https://s3.$region.scw.cloud/")" && grep -q '<ListAllMyBucketsResult' <<<"$body"; then
			count="$(awk -F'<Bucket>' '{n += NF - 1} END {print n + 0}' <<<"$body")"
			echo "s3 buckets: $count"
			[ "$count" -eq 0 ] || status=1
		else
			echo "s3 buckets: no answer" >&2
			status=1
		fi
	}
	project="project_id=$SCW_DEFAULT_PROJECT_ID"
	api_count "k8s clusters" "k8s/v1/regions/$region/clusters?$project"
	api_count "rdb instances" "rdb/v1/regions/$region/instances?$project"
	api_count "vpc private-networks" "vpc/v2/regions/$region/private-networks?$project"
	api_count "vpc vpcs" "vpc/v2/regions/$region/vpcs?$project&is_default=false"
	# The stack puts every zonal resource in TF_VAR_zone: the nodes and their volumes, the gateway and the load balancer.
	api_count "lb lbs $zone" "lb/v1/zones/$zone/lbs?$project"
	api_count "lb ips $zone" "lb/v1/zones/$zone/ips?$project"
	api_count "block volumes $zone" "block/v1/zones/$zone/volumes?$project"
	api_count "vpc-gw gateways $zone" "vpc-gw/v2/zones/$zone/gateways?$project"
	api_count "vpc-gw ips $zone" "vpc-gw/v2/zones/$zone/ips?$project"
	bucket_count
	exit "$status"

# ─── Development ──────────────────────────────────────────────────────────────

# Install all dependencies and set up pre-commit
init:
	uv sync --all-groups --all-extras
	uv run pre-commit install

# Run all pre-commit hooks on every file
pre-commit:
	uv run pre-commit run --all-files

# Run ruff check and format check
lint:
	uv run ruff check src/ projects/
	uv run ruff format --check src/ projects/

# Run ty on src/srdp
typecheck:
	uv run ty check src/srdp

# Run pytest if tests/ has any, skip with a warning otherwise
test:
	@if [ -d tests ] && find tests -name 'test_*.py' -o -name '*_test.py' 2>/dev/null | grep -q .; then \
		uv run pytest tests --cov=srdp; \
	else \
		echo "warning: no tests/ found, skipping."; \
	fi

# Run lint + typecheck + test
ci: lint typecheck test

# Auto-fix all ruff lint + format issues
fix:
	uv run ruff check --fix src/ projects/
	uv run ruff format src/ projects/

# ─── Architecture (LikeC4) ────────────────────────────────────────────────────

# Pinned so the model renders the same for everyone.
likec4 := "npx --yes likec4@1.60.0"

# Serve the LikeC4 model with live reload, and open the overview
c4-serve port="5173":
	cd architecture && ( ( sleep 6; open "http://localhost:{{port}}/view/index/" || xdg-open "http://localhost:{{port}}/view/index/" ) >/dev/null 2>&1 & ) ; {{likec4}} start --port {{port}}

# Check the LikeC4 model, and fail on warnings
c4-validate:
	cd architecture && out="$(mktemp -d)" && \
		{{likec4}} validate > "$out/log" 2>&1; \
		status=$?; cat "$out/log"; \
		if grep -q 'WARN' "$out/log"; then echo "LikeC4 reported warnings" >&2; status=1; fi; \
		rm -rf "$out"; exit $status

# Build the LikeC4 viewer into the docs folder, for the docs site
c4-build:
	cd architecture && {{likec4}} build -o ../docs/architecture-viewer --base /architecture-viewer/ --use-hash-history

# Cut a release: bump version, run CI, commit, tag
release version:
	./scripts/release.sh "{{version}}"

# Run Maven for integration/ in the pinned dhi.io build image, with a persistent repository volume
integration-mvn *args:
	docker run --rm --entrypoint mvn -v "$PWD/integration:/build:z" -v srdp-integration-m2:/m2 -w /build dhi.io/maven:3-jdk21-dev@sha256:f522690942da16482bf52f2deeacd09004a75add44b6e9e12c6a86a357c5b9a2 -Dmaven.repo.local=/m2 {{args}}

# ─── Integration layer in one cluster ─────────────────────────────────────────

# Runs a recipe of this Justfile from another recipe.
_self_just := quote(just_executable()) + " --justfile " + quote(justfile())

# Install Strimzi, Kafka, Gravitee and the integration chart next to a running lakehouse, on any cloud. A second run is safe.
# overlay is a folder in deploy/kubernetes/kafka-profile/overlays, accounts the file with the UC3 client, version a platform release.
# The caller first turns on logical WAL and fills srdp-hr-source/cdc-password and srdp-gravitee/properties-encryption-secret.
# Env INTEGRATION_KAFKA_TIMEOUT (seconds) overrides the wait for Kafka.
[positional-arguments]
_cluster-integration-up kubeconfig overlay domain accounts version:
	#!/usr/bin/env bash
	set -euo pipefail
	umask 077
	overlay="deploy/kubernetes/kafka-profile/overlays/$2"
	domain="$3"
	accounts="$4"
	version="$5"
	for file in "$1" "$accounts" "$overlay/kustomization.yaml"; do
		[ -f "$file" ] || { echo "$file not found" >&2; exit 1; }
	done
	export KUBECONFIG="$1"
	ns=kafka-profile
	hr=deployment/{{padc_hr_deployment}}
	{{_wait_kafka}}
	seed_hr() { kubectl --namespace {{namespace}} exec "deploy/{{padc_hr_deployment}}" -c dagster-user-deployments -- python -m seed "$1"; }
	work="$(mktemp -d)"
	trap 'rm -rf "$work"' EXIT
	kubectl delete job hr-cdc-role --namespace {{namespace}} --ignore-not-found --timeout=120s
	kubectl apply -f deploy/kubernetes/integration-in-cluster/hr-cdc-role-job.yaml
	kubectl wait --for=condition=Complete job/hr-cdc-role --namespace {{namespace}} --timeout=300s \
		|| { echo "job hr-cdc-role is not complete, read its log with kubectl -n {{namespace}} logs job/hr-cdc-role" >&2; exit 1; }
	helm upgrade --install strimzi oci://quay.io/strimzi-helm/strimzi-kafka-operator --version {{kafka_profile_spike_strimzi_version}} --namespace "$ns" --create-namespace --wait
	kubectl apply -k "$overlay"
	wait_kafka "${INTEGRATION_KAFKA_TIMEOUT:-1800}"
	kubectl wait kafkauser --all --namespace "$ns" --for=condition=Ready --timeout=300s
	kubectl apply -k deploy/kubernetes/integration-in-cluster
	platform_secrets=()
	for name in {{padc_kafka_secrets}}; do platform_secrets+=("externalsecret/$name"); done
	# A second run can find new certificates, and an ExternalSecret reads its source only once an hour.
	kubectl annotate externalsecret --all --namespace integration --overwrite "force-sync=$(date +%s)"
	kubectl annotate "${platform_secrets[@]}" --namespace {{namespace}} --overwrite "force-sync=$(date +%s)"
	kubectl wait externalsecret --all --namespace integration --for=condition=Ready --timeout=300s
	kubectl wait "${platform_secrets[@]}" --namespace {{namespace}} --for=condition=Ready --timeout=300s
	uv run python scripts/cluster_integration_secrets.py "$accounts"
	mkdir "$work/gravitee"
	chart_ref="$(uv run python scripts/gravitee_manifest.py "$work/gravitee")"
	read -r gravitee_repo gravitee_chart gravitee_version <<< "$chart_ref"
	helm template gravitee "$gravitee_chart" --repo "$gravitee_repo" --version "$gravitee_version" --namespace integration -f "$work/gravitee/values.yaml" > "$work/gravitee/gravitee.yaml"
	kubectl apply -k "$work/gravitee"
	for name in gravitee-apim-api gravitee-apim-gateway; do
		kubectl rollout status "deployment/$name" --namespace integration --timeout=600s
	done
	seed_hr cdc-publication
	# Package a copy of the chart like platform-release.yml does, because only the release version has published images.
	cp -RL deploy/kubernetes/integration-chart "$work/integration-chart"
	uv run --no-project python scripts/platform_release.py pin-chart "$work/integration-chart/values.yaml" "$version"
	helm package "$work/integration-chart" --version "$version" --destination "$work"
	# The pod of kafka-connect is ready only when the connector runs, and a wait for it holds back the hook gravitee-setup. So there is no wait here.
	helm upgrade --install integration "$work/integration-chart-$version.tgz" --namespace integration --timeout 20m \
		-f deploy/kubernetes/integration-in-cluster/values.yaml \
		--set-string "global.domain=$domain" \
		--set-string "graviteeSetup.upstream=https://api.$domain"
	# A running client keeps its old Secrets.
	kubectl rollout restart deployment/kafka-connect deployment/uc3 deployment/camel-soap --namespace integration
	waited=0
	until health="$(kubectl exec deploy/kafka-connect --namespace integration -- bash /usr/local/lib/kafka-connect/health.sh 2>&1)"; do
		[ "$waited" -lt 600 ] || { echo "the connector does not run after 600 s: ${health##*$'\n'}" >&2; exit 1; }
		sleep 10; waited=$((waited + 10))
	done
	# The health check can reach the old pod while it stops, so the rollout counts too.
	for name in kafka-connect uc3 camel-soap; do
		kubectl rollout status "deployment/$name" --namespace integration --timeout=300s
	done
	seed_hr cdc-reset
	# hr reads the Kafka Secrets only at its start.
	kubectl rollout restart "$hr" --namespace {{namespace}}
	kubectl rollout status "$hr" --namespace {{namespace}} --timeout=600s

# Remove the integration layer from a cluster and wait until its volumes are gone. The lakehouse stays, and a second run is safe.
# It exits 1 when the cluster does not answer or when something is left.
# Env INTEGRATION_VOLUME_TIMEOUT (seconds) overrides the wait for the volumes.
[positional-arguments]
_cluster-integration-down kubeconfig:
	#!/usr/bin/env bash
	set -euo pipefail
	[ -f "$1" ] || { echo "$1 not found" >&2; exit 1; }
	export KUBECONFIG="$1"
	ns=kafka-profile
	failed=0
	# --ignore-not-found does not cover an unknown type, so skip each type without a CRD.
	crds="$(kubectl get crd -o name --request-timeout=60s)" || { echo "cannot read the CRDs of the cluster, nothing was removed" >&2; exit 1; }
	# known TYPE...: print the types that the cluster has, with commas.
	known() {
		local type
		for type; do if grep -qx "customresourcedefinition.apiextensions.k8s.io/$type" <<< "$crds"; then echo "$type"; fi; done | paste -sd, -
	}
	# remove NAMESPACE TYPE NAME...: delete objects, and remember a failure.
	remove() {
		local namespace="$1"
		shift
		kubectl delete "$@" --namespace "$namespace" --ignore-not-found --timeout=120s || failed=1
	}
	remove_namespace() { kubectl delete namespace "$1" --ignore-not-found --timeout=300s || failed=1; }
	# remove_kafka TYPE...: delete every resource of the types. After a timeout, remove the finalizers of the rest.
	remove_kafka() {
		local types resource left
		types="$(known "$@")"
		[ -n "$types" ] || return 0
		kubectl delete "$types" --all --namespace "$ns" --ignore-not-found --timeout=300s && return 0
		echo "delete of $types failed or timed out, remove the finalizers of the rest" >&2
		left="$(kubectl get "$types" --namespace "$ns" -o name --request-timeout=60s)" || { failed=1; return 0; }
		for resource in $left; do
			# The resource can go in the meantime. The delete of the namespace fails when one stays.
			kubectl patch "$resource" --namespace "$ns" --type=merge -p '{"metadata":{"finalizers":null}}' --request-timeout=60s || true
		done
	}
	volumes="$(kubectl get pv -o json --request-timeout=60s | jq -r '.items[] | select(.spec.claimRef.namespace | IN("integration", "kafka-profile")) | "persistentvolume/" + .metadata.name')" \
		|| { echo "cannot read the volumes of the cluster, nothing was removed" >&2; exit 1; }
	remove_namespace integration
	if [ -n "$(known externalsecrets.external-secrets.io)" ]; then remove {{namespace}} externalsecrets.external-secrets.io {{padc_kafka_secrets}}; fi
	if [ -n "$(known secretstores.external-secrets.io)" ]; then remove {{namespace}} secretstores.external-secrets.io kafka-clients; fi
	remove {{namespace}} secret {{padc_kafka_secrets}}
	remove {{namespace}} rolebinding integration-platform
	remove {{namespace}} role integration-platform
	remove {{namespace}} serviceaccount kafka-clients
	# The operator removes the finalizers of the topics and stops the brokers, so it goes last.
	remove_kafka kafkatopics.kafka.strimzi.io kafkausers.kafka.strimzi.io
	remove_kafka kafkas.kafka.strimzi.io kafkanodepools.kafka.strimzi.io
	helm uninstall strimzi --namespace "$ns" --ignore-not-found --wait --timeout 300s || failed=1
	remove_namespace "$ns"
	limit="${INTEGRATION_VOLUME_TIMEOUT:-600}"
	deadline=$((SECONDS + limit))
	while [ -n "$volumes" ]; do
		# A failed read does not count as an empty list.
		if present="$(kubectl get pv -o name --request-timeout=60s)"; then volumes="$(grep -Fx "$volumes" <<< "$present" || true)"; fi
		[ -n "$volumes" ] || break
		if [ "$SECONDS" -ge "$deadline" ]; then printf 'volumes left, or not readable, after %s s:\n%s\n' "$limit" "$volumes" >&2; exit 1; fi
		sleep 10
	done
	if [ "$failed" -ne 0 ]; then echo "a part of the integration layer may be left in the cluster, see the errors above" >&2; fi
	exit "$failed"

# Send one signed SOAP message in a cluster with the integration layer, and check that srdp.hr.contract.changed has an event from the send or later.
# Env INTEGRATION_JOB_TIMEOUT (seconds) overrides the wait for each Job.
[positional-arguments]
_cluster-soap-send kubeconfig:
	#!/usr/bin/env bash
	set -euo pipefail
	[ -f "$1" ] || { echo "$1 not found" >&2; exit 1; }
	export KUBECONFIG="$1"
	interval=5
	job_timeout="${INTEGRATION_JOB_TIMEOUT:-600}"
	ready_hint="Read its log with kubectl -n integration logs deployment/camel-soap"
	ki() { kubectl -n integration "$@"; }
	{{_integration_jobs}}
	send_soap 300

# Run the test set in a running cluster with profile lakehouse or integratie, on any cloud. It wipes the demo data.
# accounts is the file with the demo clients. The gateway has no public host, so profile integratie reaches it through a port-forward
# that ends with the recipe. After the set it sends one SOAP message.
[positional-arguments]
_cluster-testset kubeconfig domain profile accounts:
	#!/usr/bin/env bash
	set -euo pipefail
	domain="$2"
	profile="$3"
	accounts="$4"
	case "$profile" in
	  lakehouse|integratie) ;;
	  *) echo "unknown profile '$profile', use lakehouse or integratie" >&2; exit 2 ;;
	esac
	[ -f "$1" ] || { echo "$1 not found" >&2; exit 1; }
	export KUBECONFIG="$1"
	project_id="$(kubectl --namespace {{namespace}} get configmap srdp-oeapi -o jsonpath='{.data.project-id}')"
	export SRDP_PROJECT_ID="$project_id"
	export DEMO_CLIENTS_FILE="$accounts"
	if [ "$profile" = lakehouse ]; then
		{{_self_just}} testset "$domain" lakehouse kubernetes
		exit
	fi
	forward_log="$(mktemp)"
	forward=""
	stop_forward() {
		if [ -n "$forward" ]; then kill "$forward" 2>/dev/null || true; wait "$forward" 2>/dev/null || true; fi
		rm -f "$forward_log"
	}
	trap stop_forward EXIT
	# forward_failed MESSAGE: print the message and the output of the forward.
	forward_failed() { echo "the forward to gravitee-apim-gateway $1:" >&2; cat "$forward_log" >&2; }
	kubectl port-forward --namespace integration svc/gravitee-apim-gateway 18082:82 > "$forward_log" 2>&1 &
	forward=$!
	export SRDP_TESTSET_GATEWAY_URL=http://127.0.0.1:18082
	waited=0
	# Another process can hold the port, so an answer counts only after kubectl reports that it listens. Any HTTP status is an answer.
	until grep -q '^Forwarding from 127.0.0.1:18082 ' "$forward_log" && curl -s -o /dev/null --max-time 5 "$SRDP_TESTSET_GATEWAY_URL"; do
		kill -0 "$forward" 2>/dev/null || { forward_failed "ended before the test set"; exit 1; }
		[ "$waited" -lt 60 ] || { forward_failed "does not answer"; exit 1; }
		sleep 2; waited=$((waited + 2))
	done
	code=0
	{{_self_just}} testset "$domain" integratie kubernetes || code=$?
	if ! kill -0 "$forward" 2>/dev/null; then
		forward_failed "ended during the test set"
		[ "$code" -ne 0 ] || code=1
	fi
	[ "$code" -eq 0 ] || exit "$code"
	{{_self_just}} _cluster-soap-send "$1"

# ─── Azure testrun ────────────────────────────────────────────────────────────

# Print the helm args for the domain paths of the Azure testrun, one shell-quoted line for eval or shlex.split.
# The paths of domain_args plus the Zitadel admin e-mail and login config, without hostAliases (the prod layer empties it).
[positional-arguments]
_azure-domain-args domain:
	#!/usr/bin/env bash
	set -euo pipefail
	domain="$1"
	if ! [[ "$domain" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]]; then
		echo "not a plain hostname: $domain" >&2
		exit 1
	fi
	auth="auth.$domain"
	login="ZITADEL_SERVICE_USER_TOKEN_FILE=\\\"/login-client/pat\\\"\\nZITADEL_API_URL=\\\"http://srdp-zitadel:8080\\\"\\nCUSTOM_REQUEST_HEADERS=\\\"Host:$auth,X-Zitadel-Public-Host:$auth\\\"\\n"
	printf '%s ' \
		"--set-string 'global.domain=$domain'" \
		"--set-string 'zitadel.zitadel.configmapConfig.ExternalDomain=$auth'" \
		"--set-string 'zitadel.zitadel.configmapConfig.FirstInstance.Org.Human.Email.Address=zitadel-admin@$auth'" \
		"--set-string 'oauth2-proxy.extraArgs.cookie-domain=.$domain'" \
		"--set-string 'oauth2-proxy.extraArgs.whitelist-domain=.$domain'" \
		"--set-string 'oauth2-proxy.extraArgs.oidc-issuer-url=https://$auth'" \
		"--set-string 'oauth2-proxy.extraArgs.extra-jwt-issuers=https://$auth=\$(OAUTH2_PROXY_CLIENT_ID)'" \
		"--set-string 'oauth2-proxy.customRequestHeaders[0]=Host:$auth'"
	printf '%s\n' "--set-json 'zitadel.login.customConfigmapConfig=\"$login\"'"

# Print the helm args for the PostgreSQL host and port of the Azure testrun, one shell-quoted line for eval or shlex.split.
# The scalar paths that the path C HelmRelease sets through valuesFrom.
[positional-arguments]
_azure-postgres-args host port:
	#!/usr/bin/env bash
	set -euo pipefail
	host="$1"
	port="$2"
	if ! [[ "$host" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]]; then
		echo "not a plain hostname: $host" >&2
		exit 1
	fi
	if ! [[ "$port" =~ ^[0-9]{1,5}$ ]]; then
		echo "not a port: $port" >&2
		exit 1
	fi
	printf '%s\n' "--set 'global.postgresqlHost=$host' --set 'global.postgresqlPort=$port' --set 'zitadel.zitadel.configmapConfig.Database.Postgres.Host=$host' --set 'zitadel.zitadel.configmapConfig.Database.Postgres.Port=$port' --set 'dagster.postgresql.postgresqlHost=$host' --set 'dagster.postgresql.service.port=$port'"

# Values files of the Azure testrun in load order, relative to the chart.
azure_layers := "values.yaml values-prod.example.yaml values-platform.yaml values-hr.yaml values-padc.yaml values-azure.yaml"
# Chart version of External Secrets Operator, the same pin as deploy/gitops/platform/base/helmrelease.yaml.
azure_eso_version := "2.15.0"
# Platform release that publishes the project images of the Azure testrun, see platform-release.yml.
azure_platform_version := "0.1.0-rc.9"

# Shell prelude of the Azure recipes: umask 077, the paths in ~/.config/platform, and exit 2 when a setting is missing.
_azure_prelude := '''
set -euo pipefail
umask 077
cfg="$HOME/.config/platform"
settings="$cfg/azure.secrets"
dns_settings="$cfg/azure-dns.secrets"
kubeconfig_file="$cfg/kubeconfig-azure.yaml"
integration_marker="$cfg/azure-integration.on"
# require <file> <name>... exits 2 when the file is missing or leaves a name empty. Only the file counts, not the environment.
require() {
	local file="$1" missing
	shift
	if [ ! -f "$file" ]; then echo "$file not found" >&2; exit 2; fi
	missing="$(env -i "$BASH" -c 'set -a; . "$1"; shift; for name; do [ -n "${!name:-}" ] || printf "%s " "$name"; done' _ "$file" "$@")"
	if [ -n "$missing" ]; then echo "missing in $file: $missing" >&2; exit 2; fi
}
require "$settings" ARM_SUBSCRIPTION_ID TF_VAR_resource_group_name TF_VAR_budget_amount TF_VAR_budget_contact_email TF_VAR_api_authorized_cidrs TF_VAR_dns_zone TF_VAR_dns_subdomain TF_VAR_kube_version
require "$dns_settings" OVH_ENDPOINT OVH_CLIENT_ID OVH_CLIENT_SECRET
'''

# Run tofu in deploy/opentofu/azure with the settings and OVH credentials from ~/.config/platform, and the state in azure-lakehouse.tfstate.
# The init output goes to stderr, so that stdout carries only the output of the tofu command.
# The file azure-integration.on turns on the resources of the integration layer, so a later azure-up keeps them.
[positional-arguments]
_azure-tofu *args:
	#!/usr/bin/env bash
	{{_azure_prelude}}
	set -a
	. "$settings"
	. "$dns_settings"
	TF_VAR_integration_enabled=false
	if [ -f "$integration_marker" ]; then TF_VAR_integration_enabled=true; fi
	set +a
	tofu -chdir=deploy/opentofu/azure init -input=false -backend-config="path=$cfg/azure-lakehouse.tfstate" >&2
	tofu -chdir=deploy/opentofu/azure "$@"

# Build the Azure testrun: the budget first, then the OpenTofu stack, External Secrets and the chart with the platform and HR layers
azure-up: chart-deps
	#!/usr/bin/env bash
	{{_azure_prelude}}
	. "$settings"
	tofu_azure() { {{_self_just}} _azure-tofu "$@"; }
	tofu_azure apply -auto-approve -input=false -target=azurerm_consumption_budget_resource_group.test
	tofu_azure apply -auto-approve -input=false
	tofu_azure output -raw kubeconfig > "$kubeconfig_file"
	chmod 600 "$kubeconfig_file"
	export KUBECONFIG="$kubeconfig_file"
	eso_client_id="$(tofu_azure output -raw eso_client_id)"
	helm upgrade --install external-secrets external-secrets --repo https://charts.external-secrets.io --version {{azure_eso_version}} \
		--namespace external-secrets --create-namespace --wait \
		--set-string "serviceAccount.annotations.azure\.workload\.identity/client-id=$eso_client_id" \
		--set-string 'podLabels.azure\.workload\.identity/use=true'
	vault_url="$(tofu_azure output -raw key_vault_url)"
	kubectl apply -f - <<EOF
	apiVersion: external-secrets.io/v1
	kind: ClusterSecretStore
	metadata:
	  name: azure-key-vault
	spec:
	  provider:
	    azurekv:
	      authType: WorkloadIdentity
	      vaultUrl: "$vault_url"
	EOF
	kubectl create namespace {{namespace}} --dry-run=client -o yaml | kubectl apply -f -
	# srdp-oauth2-proxy stays outside Key Vault. Create it once, oidc-kind fills in the client below.
	if ! kubectl --namespace {{namespace}} get secret srdp-oauth2-proxy >/dev/null 2>&1; then
		cookie_dir="$(mktemp -d)"
		trap 'rm -rf "$cookie_dir"' EXIT
		head -c 1024 /dev/urandom | LC_ALL=C tr -dc 'A-Za-z0-9' | head -c 32 > "$cookie_dir/cookie-secret"
		kubectl --namespace {{namespace}} create secret generic srdp-oauth2-proxy --from-file=cookie-secret="$cookie_dir/cookie-secret" \
			--from-literal=client-id=CHANGE_ME_azure --from-literal=client-secret=CHANGE_ME_azure
	fi
	kubectl apply -f deploy/kubernetes/azure/externalsecrets.yaml
	kubectl wait --for=condition=Ready externalsecret --all --namespace {{namespace}} --timeout=300s
	domain="$(tofu_azure output -raw domain)"
	pg_host="$(tofu_azure output -raw postgres_host)"
	pg_port="$(tofu_azure output -raw postgres_port)"
	pip_name="$(tofu_azure output -raw ingress_ip_name)"
	domain_args="$({{_self_just}} _azure-domain-args "$domain")"
	pg_args="$({{_self_just}} _azure-postgres-args "$pg_host" "$pg_port")"
	eval "chart_args=($pg_args $domain_args)"
	# Package a copy of the chart like platform-release.yml does, because only the release version has published project images.
	chart_dir="$(mktemp -d)"
	trap 'rm -rf "${cookie_dir:-}" "$chart_dir"' EXIT
	# -L copies the files behind the symlink files/dashboards, which points outside the chart.
	cp -RL deploy/kubernetes/srdp-chart "$chart_dir/srdp-chart"
	for values in values-hr.yaml values-padc.yaml; do
		uv run --no-project python scripts/platform_release.py pin-chart "$chart_dir/srdp-chart/$values" "{{azure_platform_version}}"
	done
	helm package "$chart_dir/srdp-chart" --version "{{azure_platform_version}}" --destination "$chart_dir"
	layer_args=()
	for layer in {{azure_layers}}; do layer_args+=(-f "$chart_dir/srdp-chart/$layer"); done
	annotation='traefik.service.annotations.service\.beta\.kubernetes\.io'
	{{_self_just}} _traefik-crds "$chart_dir/srdp-chart-{{azure_platform_version}}.tgz"
	helm upgrade --install srdp "$chart_dir/srdp-chart-{{azure_platform_version}}.tgz" --namespace {{namespace}} --timeout 15m "${layer_args[@]}" {{registry_args}} "${chart_args[@]}" \
		--set-string "$annotation/azure-pip-name=$pip_name" \
		--set-string "$annotation/azure-load-balancer-resource-group=$TF_VAR_resource_group_name"
	# oidc-kind trusts the system store, so wait until Traefik serves the Let's Encrypt certificate and Zitadel answers.
	attempts=60
	for attempt in $(seq 1 "$attempts"); do
		if curl -sf --max-time 10 -o /dev/null "https://auth.$domain/.well-known/openid-configuration"; then break; fi
		if [ "$attempt" -eq "$attempts" ]; then echo "https://auth.$domain does not answer with a trusted certificate" >&2; exit 1; fi
		sleep 15
	done
	# With entra.secrets in $cfg, oidc-kind also adds the IdP Microsoft. Add the redirect URI of the domain in Entra first.
	uv run --no-project python src/srdp/setup/local_secrets.py oidc-kind {{namespace}} "$domain" "$cfg"
	{{_self_just}} --set kubeconfig "$kubeconfig_file" prod-demo-accounts "$cfg/azure"

# Add the integration layer to a running Azure testrun: the node pool, logical WAL and role hr_cdc, then Kafka, Gravitee and the integration chart. A second run is safe
azure-integration-up:
	#!/usr/bin/env bash
	{{_azure_prelude}}
	if [ ! -s "$kubeconfig_file" ]; then echo "kubeconfig not found or empty, run 'just azure-up' first" >&2; exit 1; fi
	export KUBECONFIG="$kubeconfig_file"
	tofu_azure() { {{_self_just}} _azure-tofu "$@"; }
	# The kubeconfig stays after azure-down, so the state decides. Without this check the apply builds a new stack before its budget.
	# Without outputs in the state, -raw exits 0 with a warning on stdout, and -json exits 1.
	domain="$(tofu_azure output -json domain | jq -er .)" || { echo "no domain in the state, run 'just azure-up' first" >&2; exit 1; }
	# Every check that can fail before the paid apply comes first.
	accounts="$cfg/azure/zitadel-service-accounts-kind.secrets"
	uv run python scripts/cluster_integration_secrets.py --check "$accounts" || { echo "nothing was changed: fix the error above and run the recipe again" >&2; exit 1; }
	touch "$integration_marker"
	trap '[ "$?" = 0 ] || echo "azure-integration-up stopped. The Kafka node pool may be on and costs money: fix the error and run the recipe again, or run just azure-down" >&2' EXIT
	tofu_azure apply -auto-approve -input=false
	kubectl apply -f deploy/kubernetes/azure/externalsecrets.yaml
	kubectl annotate -f deploy/kubernetes/azure/externalsecrets.yaml --overwrite "force-sync=$(date +%s)"
	# wait_key SECRET KEY: an ExternalSecret is Ready since azure-up, so only the key in the Secret shows the new content.
	wait_key() {
		local waited=0
		until kubectl get secret "$1" --namespace {{namespace}} -o json 2>/dev/null | jq -e --arg key "$2" '.data[$key] // "" | . != ""' >/dev/null; do
			[ "$waited" -lt 300 ] || { echo "Secret $1 has no key $2 after 300 s" >&2; return 1; }
			sleep 5; waited=$((waited + 5))
		done
	}
	wait_key srdp-hr-source cdc-password
	wait_key srdp-gravitee properties-encryption-secret
	{{_self_just}} _cluster-integration-up "$kubeconfig_file" azure "$domain" "$accounts" "{{azure_platform_version}}"

# Tear down the Azure testrun, also after a failed azure-up, and fail when a resource is left.
# A soft-deleted Key Vault is the expected end state: it is not in the resource group and stays until its purge date.
azure-down:
	#!/usr/bin/env bash
	{{_azure_prelude}}
	. "$settings"
	tofu_azure() { {{_self_just}} _azure-tofu "$@"; }
	# A second run finds no outputs, and only -json fails then.
	node_group="$(tofu_azure output -json node_resource_group 2>/dev/null | jq -er .)" || node_group=""
	vault_name="$(tofu_azure output -json key_vault_name 2>/dev/null | jq -er .)" || vault_name=""
	if [ -s "$kubeconfig_file" ]; then
		{{_self_just}} _cluster-integration-down "$kubeconfig_file" || echo "integration layer cleanup incomplete, tofu destroy goes on" >&2
	fi
	{{_self_just}} --set kubeconfig "$kubeconfig_file" prod-uninstall || echo "Helm uninstall skipped (cluster may already be down)"
	# A delete of wal_level lowers it and restarts PostgreSQL, which refuses to start with the slot hr_cdc of Debezium. The delete of the server removes both.
	wal_level="azurerm_postgresql_flexible_server_configuration.wal_level[0]"
	state_file="$cfg/azure-lakehouse.tfstate"
	state_warning="cannot take wal_level out of the state, tofu destroy goes on and can hang on the restart of PostgreSQL"
	# Without a state file, state list fails and there is nothing to remove.
	if resources="$(tofu_azure state list 2>/dev/null)"; then
		if grep -qxF "$wal_level" <<< "$resources"; then
			# The default place of the backup is in the repository, and a state holds passwords.
			tofu_azure state rm "-backup=$state_file.backup" "$wal_level" || echo "$state_warning" >&2
		fi
	elif [ -f "$state_file" ]; then
		echo "$state_warning" >&2
	fi
	tofu_azure destroy -auto-approve -input=false
	rm -f "$integration_marker"
	leftovers="$(az resource list --resource-group "$TF_VAR_resource_group_name" --subscription "$ARM_SUBSCRIPTION_ID" --query '[].id' -o tsv)"
	state="$(tofu_azure state list)"
	failed=0
	if [ -n "$leftovers" ]; then
		printf 'resources left in %s:\n' "$TF_VAR_resource_group_name" >&2
		az resource list --resource-group "$TF_VAR_resource_group_name" --subscription "$ARM_SUBSCRIPTION_ID" -o table >&2 || printf '%s\n' "$leftovers" >&2
		failed=1
	fi
	if [ -n "$state" ]; then printf 'resources left in the state:\n%s\n' "$state" >&2; failed=1; fi
	if [ -n "$node_group" ]; then
		# AKS removes the node group after the cluster, so give it time.
		exists=""
		for attempt in $(seq 1 10); do
			exists="$(az group exists --name "$node_group" --subscription "$ARM_SUBSCRIPTION_ID")"
			if [ "$exists" = false ]; then break; fi
			if [ "$attempt" -lt 10 ]; then sleep 30; fi
		done
		if [ "$exists" != false ]; then echo "node resource group $node_group still exists" >&2; failed=1; fi
	fi
	if [ -n "$vault_name" ]; then echo "Key Vault $vault_name stays soft-deleted until its purge date, purge it to reuse the name" >&2; fi
	exit "$failed"

# Run the test set against the Azure testrun with profile lakehouse or integratie, see docs/demo/testset-cloudrun.md. It wipes the demo data.
# The gateway has no public host, so profile integratie reaches it through a port-forward that ends with the recipe. After the set it sends one SOAP message.
azure-testset profile="lakehouse":
	#!/usr/bin/env bash
	{{_azure_prelude}}
	profile={{quote(profile)}}
	case "$profile" in
	  lakehouse|integratie) ;;
	  *) echo "unknown profile '$profile', use lakehouse or integratie" >&2; exit 2 ;;
	esac
	if [ ! -s "$kubeconfig_file" ]; then echo "kubeconfig not found or empty, run 'just azure-up' first" >&2; exit 1; fi
	export KUBECONFIG="$kubeconfig_file"
	# Without outputs in the state, -raw exits 0 with a warning on stdout, and -json exits 1.
	domain="$({{_self_just}} _azure-tofu output -json domain | jq -er .)" || { echo "no domain in the state, run 'just azure-up' first" >&2; exit 1; }
	{{_self_just}} _cluster-testset "$kubeconfig_file" "$domain" "$profile" "$cfg/azure/zitadel-service-accounts-kind.secrets"
