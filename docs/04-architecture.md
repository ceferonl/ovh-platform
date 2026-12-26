---
title: Architecture & Conventions
icon: lucide/blocks
---

# Architecture & Conventions

## Architecture model

This page is the full reference.
For a first introduction, read the [platform overview](02-platform-overview.md).

The architecture model shows how SRDP is built, who uses it and where it runs.
Use the view list in the viewer to move between the context, component, deployment and sequence views.
Dashed items are planned.
Dotted amber items are still open for discussion.
Each element links to the ADRs that relate to it.

<iframe src="/architecture-viewer/#/view/index/" title="SRDP architecture model" style="width: 100%; height: 80vh; min-height: 600px; border: 0;" loading="lazy"></iframe>

The [architecture viewer](/architecture-viewer/#/view/index/) opens the same model in its own browser tab.
The model lives in the `architecture/` folder of the repository.

## Service topology

Both deployment targets (Docker Compose and Helm) run the same logical services.
Compose runs 18 containers (15 long-running, 3 that run once).
The profile `s3` adds 1 container, the profile `iceberg` adds 4, and the profile `monitoring` adds 7.
Quarto is a Helm chart service that is off by default.
Compose does not run it.

| Container | Role | Image | Notes |
|:---|:---|:---|:---|
| `srdp-postgres` | Shared platform database | `postgres:18-alpine` | Hosts databases for Zitadel, Dagster, Marquez and DuckLake, and with Iceberg also for Lakekeeper and OpenFGA |
| `srdp-setup` | Creates databases, roles and the Garage bucket | Built from `deploy/docker/srdp-setup.Dockerfile` | Runs on every deploy, then exits |
| `srdp-lakekeeper-init` | Prepares Lakekeeper: administrator, warehouse and privileges | Same image as `srdp-setup` | Runs on every deploy, then exits, at once without Iceberg |
| `srdp-traefik` | Reverse proxy, TLS termination | `traefik:v3.8.3` | |
| `srdp-zitadel-init` | Database schema bootstrap | `ghcr.io/zitadel/zitadel:v4.11.1` | Runs once then exits |
| `srdp-zitadel` | Identity provider (OIDC) | `ghcr.io/zitadel/zitadel:v4.11.1` | API, console, OIDC endpoints |
| `srdp-zitadel-login` | Hosted login UI | `ghcr.io/zitadel/zitadel-login:v4.11.1` | Separate Next.js app since Zitadel v4 |
| `srdp-oauth2-proxy` | Forward-auth middleware | `quay.io/oauth2-proxy/oauth2-proxy:v7.13.0` | |
| `srdp-dagster-code` | User pipeline code (gRPC) | Built from `projects/cbs-example/Dockerfile` | Separate so pipeline code can update independently |
| `srdp-dagster-webserver` | Orchestration UI | Built from `deploy/docker/dagster-webserver.Dockerfile` | No source code, connects to code server over gRPC |
| `srdp-dagster-daemon` | Schedule & sensor execution | Same image as webserver | Must be a separate process per Dagster's architecture |
| `srdp-api` | Catalog and Dagster status API | Built from `projects/cbs-example/api/Dockerfile` | FastAPI |
| `srdp-marimo` | Reactive notebook app | Built from `projects/cbs-example/notebooks/` | App content is tenant-owned |
| `srdp-streamlit` | Dashboard app | Built from `projects/cbs-example/streamlit/` | App content is tenant-owned |
| `srdp-duckdb-ui` | SQL console on DuckLake | Built from `services/duckdb-ui/` | |
| `srdp-hub` | Start page with an overview of the data flow and links to the active apps | Built from `services/hub/`, code in `src/srdp/hub/` | Renders the page from `HUB_*` at startup |
| `srdp-marquez` | Lineage API | `marquezproject/marquez:0.51.1` | |
| `srdp-marquez-web` | Lineage UI | `marquezproject/marquez-web:0.51.1` | |
| `srdp-garage` | S3 server for testing DuckLake on S3, and the storage of Iceberg in Compose | `dxflrs/garage:v2.4.1` | Optional, Compose profile `s3` |
| `srdp-lakekeeper` | Iceberg REST catalog | `quay.io/lakekeeper/catalog:v0.15.3` | Optional, Compose profile `iceberg` |
| `srdp-openfga` | Stores and checks the privileges of Lakekeeper | `openfga/openfga:v1.14.0` | Optional, Compose profile `iceberg` |
| `srdp-lakekeeper-migrate`, `srdp-openfga-migrate` | Database migrations of the two servers | Same images as their servers | Run on every start with the profile `iceberg`, then exit |

**Why so many containers?** Zitadel requires a one-time init container and ships its login UI as a separate app since v4. Dagster requires three processes by design: the code server (isolates user code), the webserver (UI), and the daemon (runs schedules/sensors/backfills). These cannot be merged without breaking the tools' architecture.

## Background: edge routing & authentication

Three components cooperate at the edge (Traefik, OAuth2-Proxy, and Zitadel), and the relationship between them is a recurring source of confusion. This section is the shared mental model; the mechanical config lives under [Component configuration](#component-configuration).

### Roles at the front door

They are not competing proxies. Each plays a distinct role:

| | Traefik | OAuth2-Proxy (our mode) | Zitadel |
|:---|:---|:---|:---|
| Category | Reverse proxy / router | Authentication checker | Identity provider (OIDC issuer) |
| Moves application traffic? | **Yes**, every request | **No**, only the `/oauth2/auth` yes/no check | No |
| Routes by hostname | Yes (`dagster`/`marimo`/`streamlit`/`api` and others) | No | No |
| TLS termination | Yes | No | Terminates its own |
| Load balancing | Yes | No | No |
| Runs the OIDC login flow | No | Yes | Yes (is the issuer) |
| Issues the session cookie | No | Yes | No |

Despite its name, **OAuth2-Proxy is not a general-purpose reverse proxy in this setup.** It *can* run as one (see "standalone" below), but we run it in **forward-auth mode**, where it carries no application traffic and only answers one question (*is this request authenticated?*), running the login redirect if not.
> Keeper sentence: *Traefik routes and load-balances all traffic; OAuth2-Proxy only decides whether a request is authenticated. The reverse proxy cannot be replaced by the auth checker.*

### Why SRDP uses forward-auth

OAuth2-Proxy supports two deployment models. We deliberately use the second.

**Standalone (rejected).** OAuth2-Proxy is the edge server and carries every byte to a single upstream:

```mermaid
flowchart LR
    C[Client] -->|TLS| O["OAuth2-Proxy<br/>(edge, in the data path)"]
    O --> A[one upstream app]
```

**Forward-auth (what SRDP runs).** Traefik is the edge and the data path; OAuth2-Proxy sits to the side as an auth oracle:

```mermaid
flowchart LR
    C[Client] -->|TLS| T["Traefik<br/>(router + TLS + LB)"]
    T -. "subrequest /oauth2/auth" .-> O["OAuth2-Proxy<br/>(auth checker)"]
    O -. OIDC .-> Z["Zitadel<br/>(issuer)"]
    O -. "202 + X-Auth-* headers" .-> T
    T -->|dagster.domain| D[dagster-webserver]
    T -->|marimo.domain| M[marimo]
```

Per request, as a sequence:

```mermaid
sequenceDiagram
    participant C as Client (browser)
    participant T as Traefik
    participant O as OAuth2-Proxy
    participant Z as Zitadel
    participant B as Backend
    C->>T: HTTPS request (TLS terminated)
    T->>O: forward-auth subrequest /oauth2/auth
    alt no valid session
        O-->>T: 401
        T-->>C: 302 redirect to login
        C->>O: /oauth2/sign_in
        O->>Z: OIDC handshake
        Z-->>O: identity + tokens
        O-->>C: set session cookie
    else valid session
        O-->>T: 202 + X-Auth-Request-* headers
        T->>B: forward original request + headers
        B-->>C: response
    end
```

Standalone is rejected because SRDP fronts several apps on separate hostnames behind one Zitadel. Standalone fronts essentially **one** app per instance and lacks host-based routing, multi-domain TLS/ACME, load balancing (algorithms, health checks, failover), and middleware chaining. The reverse proxy is mandatory; the auth checker plugs into it. Traefik could be swapped for nginx/Envoy/a cloud load balancer, but it cannot be deleted in favour of OAuth2-Proxy.

### Traefik is the north-south edge only

Traefik handles **external** traffic (client → platform). It is **not** in the path for **east-west** service-to-service calls, which run directly on the internal network. Traefik is only on `srdp-app` and `srdp-issuer`, and cannot even reach PostgreSQL on `srdp-db`.

This is why edge authentication is not sufficient on its own:

```mermaid
flowchart LR
    X["Any process on<br/>the internal network"] -->|"direct call, forged X-Auth-Request-* headers<br/>(skips Traefik + the auth check)"| B[Backend service]
    T[Traefik edge check] -.->|bypassed| B
```

Any process on the internal network can call a backend directly with forged `X-Auth-Request-*` headers, bypassing the edge check entirely. "It's behind Traefik" is **not** a security guarantee for internal callers. The resolution is that every service making an authorization decision must validate the forwarded Zitadel JWT itself (signature/issuer/audience/expiry) and never trust plain headers (see [ADR-0008](adr/0008-identity-propagation-and-data-contracts.md)).

### What Zitadel authorizes (and what it does not)

This section and the access model below describe the target design.
Today the platform has edge authentication with Traefik, OAuth2-Proxy and Zitadel.
The policy enforcement point, capability tokens, data contracts and project roles are not built yet ([ADR-0005](adr/0005-authorization-and-data-access.md), [ADR-0008](adr/0008-identity-propagation-and-data-contracts.md), [ADR-0009](adr/0009-data-plane-credential-materialization.md)).

Zitadel is the single OIDC issuer: **one user = one login** (one username/password), with SSO across all apps via the shared OAuth2-Proxy session cookie on the base domain (`srdp.localhost` locally). Zitadel covers **authentication** and **coarse authorization** only. Fine-grained data and compute scope live one layer down:

```mermaid
flowchart TD
    U["WHO you are<br/>Zitadel: one login (SSO via OAuth2-Proxy)"] -->|identity JWT + coarse claims| PEP
    R["COARSE authz<br/>Zitadel roles: reader/writer/admin per project;<br/>which edge services you may open"] -.-> PEP
    PEP["PEP / API (ADR-0008)<br/>validates JWT, looks up grants,<br/>mints capability token<br/>(principal · project · contract@version · actions · TTL)"]
    PEP -->|"read: columns/rows"| DC["FINE data authz<br/>data contract → which tables/columns/rows"]
    PEP -->|"action: trigger-job"| CMP["COMPUTE authz<br/>Dagster job"]
```

So a data contract is **not** attached inside Zitadel; it is a separate artifact the PEP joins to your Zitadel identity at request time. See [ADR-0008](adr/0008-identity-propagation-and-data-contracts.md) for the capability-token and data-contract model, and the access model below for how subjects and scopes relate.

### Access model: tenants, projects, and grants

The access model uses a small, fixed vocabulary; keeping the terms separate is what keeps it simple.

- **Deployment**: the broadest scope and the strongest isolation boundary. One SRDP instance with its own Zitadel, storage, and PostgreSQL. Nothing crosses a deployment (no tenant, project, grant, or contract); separate deployments are independent islands.
- **Tenant**: an organization (a Zitadel Organization), and the single subject-org term. Each tenant has **principals**: users (people) and service keys (machine-to-machine). One tenant is the **deployment owner**: it owns the deployment and decides single vs multi tenancy and the project landscape; other tenants are admitted as participants. A deployment hosts one or many tenants at the owner's choice. Single-tenant is the recommended default for hard isolation; co-hosted tenants are separated by catalog/project plus RBAC, which is softer than separate deployments.
- **Project**: a bundle of Dagster code locations, services and endpoints (see [ADR-0011](adr/0011-project-onboarding-and-extension.md)). Owned by a tenant; the data and pipeline unit. It shares its tenant's DuckLake catalog by default and can be split into its own. A deployment may also attach non-project catalogs (shared reference data), so not every catalog is a project.

A *consumer* is not a separate entity: it is a participant tenant whose access is contract-scoped read (the shared-BI mode).

```mermaid
erDiagram
    DEPLOYMENT ||--|| TENANT : "owned by (1 owner tenant)"
    DEPLOYMENT ||--o{ TENANT : "hosts (owner sets single/multi)"
    TENANT ||--o{ PRINCIPAL : "has users + service keys"
    TENANT ||--o{ PROJECT : owns
    TENANT }o--o{ PROJECT : "participates in"

    PRINCIPAL ||--o{ RBAC_GRANT : holds
    PROJECT ||--o{ RBAC_GRANT : "scoped to"

    PROJECT ||--o{ DATA_CONTRACT : exposes
    DATA_CONTRACT ||--o{ CONTRACT_GRANT : "exposed via"
    PRINCIPAL ||--o{ CONTRACT_GRANT : grantee

    TENANT {
        string zitadel_org
    }
    PRINCIPAL {
        enum kind "user | service_key"
    }
    PROJECT {
        string ducklake_catalog
        string code_location
    }
    RBAC_GRANT {
        enum role "reader | writer | admin | service"
    }
    DATA_CONTRACT {
        string version
    }
    CONTRACT_GRANT {
        string scope "columns / rows / consent / purpose"
    }
```

**Two tiers of access.** Project access is granted at two grains:

- **Tenant ↔ project (membership, coarse).** Every project has an owner tenant (normally its creator, the deployment owner by default) that controls its grants and lifecycle. Other tenants can *participate* in a project they don't own (the cross-tenant, shared case). Membership gates which organizations may touch a project at all.
- **Principal ↔ project (RBAC, fine).** Within a project the tenant can reach, each principal (user or service key) holds its own role (reader, writer, admin, or a service role). Not everyone in a tenant has the same access.

A principal's grant on a project is valid only if its tenant owns or participates in that project: tenant membership is the outer gate, the principal grant is the actual permission.

**Resource types**, granted through the roles above:

- **Service** (Dagster UI, marimo, the API and the other services): a service role, enforced at the Traefik edge.
- **Compute** (jobs, asset materializations): the writer role's trigger-job capability.
- **Data** (catalog and table, down to columns and rows): project RBAC for coarse access, data contracts for fine scope.

**Tiered by design.** The mandatory core is deployment, tenant, project, principals, and project-scoped RBAC ([ADR-0005](adr/0005-authorization-and-data-access.md)); this is a complete access model on its own. Data contracts, fine column/row/consent scope, contract-scoped consumer access, and finer compute management ([ADR-0008](adr/0008-identity-propagation-and-data-contracts.md), [ADR-0009](adr/0009-data-plane-credential-materialization.md)) are an opt-in layer enabled only when a deployment needs shared BI, regulated data, or per-consumer scope. The core never depends on the optional layer. Fine-grained or shared access does require the contract layer; without it, access is coarse (whole-project).

### What a data contract enforces on reads and writes

A data contract is one artifact doing different jobs depending on direction:

| Direction | Contract's role | What authorizes the principal |
|:---|:---|:---|
| **Read / consume** | enforces fine-grained access (which columns/rows you may see) via the evaluator on mediated tiers | the contract grant itself |
| **Write / ingest** | validates incoming data (schema + quality) | the coarse project writer grant (RBAC) |

```mermaid
flowchart LR
    subgraph Read [Read path]
        RU[Consumer] -->|capability token| EV["Evaluator (mediated tier)"]
        EV -->|contract: allowed columns/rows| RD[(Project data)]
    end
    subgraph Write [Write path]
        WU[Writer] -->|"action: trigger-job (RBAC)"| DAG[Dagster pipeline]
        DAG -->|"platform-held writer credential"| GATE{"Quality + integrity gate<br/>(schema checks, reject replace on raw)"}
        GATE -->|conforms| RD
        GATE -.->|rejects| QZ[Quarantine]
    end
```

Fine-grained, column/row access control applies to **reads**. On the **write** path the contract is a data-quality gate, not a per-principal permission, and that is sufficient, because the write-path risk is **integrity/availability, not confidentiality**: a write can corrupt or destroy data, but it cannot leak it. Write authorization is therefore coarse: endpoint availability + a project-level writer grant.

Two properties must hold for this to stay safe:

- **The ingest gate covers integrity, not just schema.** It must reject destructive writes on raw (the append-only / write-mode invariant, [ADR-0004](adr/0004-data-organization-and-ingestion.md)), not only validate that data conforms; schema validation alone does not stop a `replace` that wipes history.
- **The writer credential is platform-held, never user-held.** The DuckLake Writer role grants `SELECT` alongside `INSERT/UPDATE/DELETE`, so a direct writer connection is also a read-everything connection that bypasses contract-scoped reads. Writes stay leak-free only because the credential lives with Dagster (writes are pipeline-mediated) and the user holds the `trigger-job` action, not the connection. See [ADR-0008](adr/0008-identity-propagation-and-data-contracts.md) and the H1 credential-materialization spike.

## Naming conventions

### Containers

All containers use the prefix `srdp-`:

```
srdp-postgres
srdp-setup
srdp-traefik
srdp-zitadel
srdp-zitadel-init
srdp-zitadel-login
srdp-oauth2-proxy
srdp-dagster-webserver
srdp-dagster-daemon
srdp-dagster-code
srdp-api
srdp-marimo
srdp-streamlit
srdp-duckdb-ui
srdp-hub
srdp-marquez
srdp-marquez-web
srdp-garage
srdp-lakekeeper
srdp-lakekeeper-init
srdp-lakekeeper-migrate
srdp-openfga
srdp-openfga-migrate
```

Every container has an explicit `container_name` in `docker-compose.yml` to prevent auto-generated names.

### Networks

| Name | Purpose |
|:---|:---|
| `srdp-app` | Services exposed via Traefik (HTTP traffic) |
| `srdp-db` | Access to PostgreSQL, Garage, Lakekeeper and OpenFGA. The comparison overlay moves Lakekeeper and OpenFGA off this network |
| `srdp-issuer` | Way of the Dagster code servers and Lakekeeper to the login on Traefik |
| `srdp-lake-compare` | Lakekeeper without login and OpenFGA, with PostgreSQL and Garage, only with the overlay of [the comparison setup](#comparing-both-formats) |
| `srdp-monitoring` | Traffic between Prometheus, Loki, Alloy, Grafana and the two exporters, with the `monitoring` profile |
| `srdp-socket` | Internal network for `socket-proxy` and Alloy only, with the `monitoring` profile |

### Volumes

| Name | Purpose |
|:---|:---|
| `srdp-pgdata` | PostgreSQL data directory |
| `srdp-dagster-compute-logs` | Dagster compute log storage |
| `srdp-ducklake-data` | DuckLake data files on a local volume |
| `srdp-garage-data` | Garage data, with the `s3` profile. On Iceberg it holds the data files of the lake |

### Domains

Local development uses `*.srdp.localhost` with mkcert certificates:

| Domain | Service |
|:---|:---|
| `auth.srdp.localhost` | Zitadel |
| `dagster.srdp.localhost` | Dagster webserver |
| `marimo.srdp.localhost` | Marimo |
| `streamlit.srdp.localhost` | Streamlit |
| `api.srdp.localhost` | API |
| `duckdb.srdp.localhost` | DuckDB UI |
| `marquez.srdp.localhost` | Marquez |
| `srdp.localhost` | Start page |

### Databases

One shared PostgreSQL instance. Each service gets its own database and user, created by the `srdp-setup` service from the `[setup]` table in the repo-root `srdp.toml` (Compose) or `setup.databases` in the chart's `values.yaml` (Kubernetes):

| Database | User | Used by |
|:---|:---|:---|
| `zitadel` | `zitadel` | Zitadel identity provider |
| `dagster` | `dagster` | Dagster run/event storage |
| `marquez` | `marquez` | Marquez lineage storage |
| `ducklake` | `postgres` | DuckLake catalog metadata (one schema per catalog) |
| `lakekeeper` | `lakekeeper` | Iceberg catalog of Lakekeeper, only when Lakekeeper is on |
| `openfga` | `openfga` | Privileges of Lakekeeper in OpenFGA, only when Lakekeeper is on |

Today DuckLake uses its default metadata schema (`public`) in the `ducklake` database. The planned catalog definition ([ADR-0012](adr/0012-dlt-alongside-dagster.md)) gives each DuckLake catalog its own metadata schema. By default a tenant's projects share one catalog, and a project that is split out into a dedicated catalog gets its own schema (for example `ducklake_sales`, see [ADR-0006](adr/0006-deployment-and-project-isolation-model.md)). All databases live in the single PostgreSQL instance, so one backup covers them.
On Kubernetes, the Bitnami subchart's `auth.*` fields create `zitadel` instead, so its entry in `setup.databases` is disabled.

## Component configuration

### PostgreSQL

Shared across all services. The `srdp-setup` service (`src/srdp/setup/`) creates the per-service databases and roles before any consumer starts, and it resets each role's password on every run, so it also repairs an existing volume. Adding a new service database means adding an entry to both the `[setup]` table in `srdp.toml` and the chart's `setup.databases`, plus a `SETUP_PASSWORDS__<ROLE>` env var on the setup service if the entry has its own role.

### Lake catalog and table format

Project and app code reaches the lake through the `LakeCatalog` base class in `src/srdp/io/lake.py`.
It attaches the catalog to a DuckDB connection under the alias `ducklake`, creates, replaces and drops schemas and tables, lists the versions of a table, hands dlt what it needs to write, and prepares the catalog during setup.
It also does the maintenance of the lake, which merges small files, expires snapshots and deletes files.
Only DuckLake has this maintenance.
On Iceberg the methods raise `NotImplementedError` and the daily schedule skips, see [Limits of Iceberg](#limits-of-iceberg).
The deletion of scheduled files and the deletion of orphaned files hold a file lock, a PostgreSQL advisory lock that the nightly backup in `src/srdp/backup/` takes too.
[Nightly backup outside the cluster](06-deployment.md#nightly-backup-outside-the-cluster) describes that backup.
`get_lake_catalog(LakeSettings())` in the same module builds the variant of the deploy.

| Module | What it holds |
|:---|:---|
| `srdp.io.lake` | `LakeSettings`, `LakeCatalog`, `get_lake_catalog`, `table_ref` and `lineage_namespace` |
| `srdp.io.ducklake` | `DuckLakeCatalog`, the DuckLake variant, with its `DUCKLAKE_*` settings |
| `srdp.io.iceberg` | `IcebergCatalog`, the Iceberg variant on Lakekeeper, with its `ICEBERG_*` settings |
| `srdp.io.io_manager` | `LakeIOManager`, registered as `lake_io_manager`, the Dagster IO manager on any `LakeCatalog` |
| `srdp.io.lake_dlt` | `dlt_destination`, which builds the dlt destination from a `LakeCatalog` |
| `srdp.io.storage` | `StorageBackend` with its local and S3 variants, which decide where the data files live |
| `srdp.maintenance` | `make_lake_maintenance_job` and its daily schedule, which run the maintenance on a `LakeCatalog` with `has_maintenance`, see [DuckLake maintenance](06-deployment.md#ducklake-maintenance) |

The table format and the storage backend are separate choices.
`LAKE_FORMAT` selects the table format, with the values `ducklake` and `iceberg`.
`ducklake` is the default, also when the variable is empty.
Any other value raises a validation error when a process reads the setting.

Lineage uses one namespace per table format, `ducklake` or `iceberg`, so that the datasets of the two formats do not merge in Marquez.
The function `lineage_namespace` returns it.
In OpenMetadata, the setup maps the namespace of the deploy to the service `srdp_ducklake` for both formats, so a table keeps its entity.

Some code knows the format.
On DuckLake, `srdp-setup` builds a `DuckLakeCatalog` to prepare the catalog tables, and on Iceberg `lakekeeper-init` does the preparation.
The report reads an earlier version of a table with `AT (VERSION => ...)` in its own SQL, which works on both formats.

#### Lakekeeper and OpenFGA

On Iceberg, Lakekeeper holds the catalog and OpenFGA holds the privileges on it.
The data files are in an S3 bucket, which is the bundled Garage in Compose and an external bucket on Kubernetes.
Neither server has a host port or a route.

```mermaid
flowchart LR
    Z["Zitadel, behind Traefik<br/>(issuer)"]
    D[Dagster code servers] -->|writer account| L[Lakekeeper]
    A["Marimo, Streamlit, API, DuckDB UI"] -->|reader account| L
    I[lakekeeper-init] -->|admin account| L
    D & A & I -.->|token| Z
    L --> F[OpenFGA]
    L --> P[(PostgreSQL)]
    F --> P
    L -->|own S3 key| B[(Bucket)]
    D -->|writer key| B
    A -->|reader key| B
```

Three service accounts in the Zitadel project `lakekeeper` log in with client credentials.
Lakekeeper accepts only tokens with the ID of that project as audience.

| Account | Used by | Privileges on the warehouse | S3 key |
|:---|:---|:---|:---|
| `lakekeeper-writer` | Dagster code servers | `create` and `modify` | `srdp-iceberg-s3-writer`, reads and writes |
| `lakekeeper-reader` | Marimo, Streamlit, the API and the DuckDB UI | `select` | `srdp-iceberg-s3-reader`, only reads |
| `lakekeeper-admin` | `lakekeeper-init` | administrator of the server | None |

Lakekeeper itself has a third S3 key, in the Secret `srdp-lakekeeper`, because it writes the metadata files of each table.
`lakekeeper-init` gives Lakekeeper that key, and it gets only the user IDs of the writer and the reader.

A client uses its own S3 key for the data files, because the storage gives out no temporary keys.
The privileges in Lakekeeper therefore protect the catalog, and the S3 keys protect the files.
Without the check in Lakekeeper, the reader account could still create and drop tables, because those changes need no S3 key of the client.

The switch for that check is `authorization` in `[setup.lakekeeper]` of `srdp.toml`, or `lakekeeper.authorization` in the chart.
The default is `true`.
The variable `LAKEKEEPER_AUTHZ_BACKEND=allowall` alone does not turn it off, because `srdp-setup` then stops the deploy.
With the check off, Lakekeeper still asks for a login.
Only the overlay of [the comparison setup](#comparing-both-formats) removes the login.

#### Start order on Iceberg

In Compose, the steps wait for each other in this order:

1. `srdp-setup` checks the settings and creates the databases, the bucket and its three keys.
2. `openfga-migrate` and then `openfga` start.
3. `lakekeeper-migrate` and then `lakekeeper` start. Lakekeeper reads the login settings of the issuer once, so Traefik must be healthy.
4. `lakekeeper-init` makes its account the administrator of a new server, creates the warehouse, sends the S3 key and sets the privileges.
5. The Dagster code servers and the apps start, only after `lakekeeper-init` succeeded.

`lakekeeper-init` runs in every deploy, because the clients always wait for it.
Without Lakekeeper it ends at once with exit code 0.

The accounts must exist before step 4, and only a running Zitadel can make them.
A fresh install on Iceberg therefore starts on DuckLake first, as [Troubleshooting](07-troubleshooting.md#a-fresh-install-on-iceberg) describes.

The network `srdp-issuer` lets the code servers and Lakekeeper reach the login on Traefik without a place on `srdp-app`.
The gRPC port of a code server has no login, so the code servers stay off `srdp-app`, where the hub and OAuth2-Proxy could reach it.

#### Turn on Iceberg

| Target | Settings |
|:---|:---|
| Compose | `LAKE_FORMAT=iceberg`, `COMPOSE_PROFILES=iceberg,s3` and `SETUP_GARAGE_ENABLED=true` |
| Beelink stack | The same values as `--env` options of `just beelink-up`, see `docs/demo/beelink-runbook.md` |
| Chart | `values-iceberg.yaml`, which sets `lake.format: iceberg` and `lakekeeper.enabled: true`, with `lakekeeper.projectId` and `lakekeeper.s3` in your own values file |

Set the profiles with `COMPOSE_PROFILES`, in `.env` or in the environment.
Setup reads that variable, and it cannot see the option `--profile` of `docker compose`.

`lake.format` chooses the format of the clients, and `lakekeeper.enabled` runs the two servers.
The chart refuses `lake.format: iceberg` without `lakekeeper.enabled`.
Lakekeeper can also run next to a lake on DuckLake, and then no client uses it.
The one-off service of [the comparison setup](#comparing-both-formats) is the exception.

A change of format moves no data.
Each format keeps its own tables, and the pipelines fill an empty lake again.

In Compose, both formats share the local state of dlt in the volume `srdp-dlt-state`.
A switch to an empty lake loads all rows again, which a test showed.
A switch to a lake that already holds data can skip changes, because dlt keeps its local state when that state has a higher version than the state in the lake.
This follows from the code of dlt, and nobody measured it.
After every switch to a lake that is not empty, run `just hr-seed reset` and then `just hr-seed init`.
On the Beelink stack, run both through `just beelink-run`.

#### Versions and resets on Iceberg

The technical schema `_lake` holds one register per table, `_lake."<schema>__<table>"`, with the snapshot of each write.
An overwrite makes two snapshots, and only the last one counts as a version.
The versions are in the order of the time that the writer registered.
The API and the OpenMetadata setup leave `_lake` out of their lists.

The register is a second commit after the table, because Iceberg has no commit over two tables.
When it fails, the asset fails with `LakeRegisterError`, and the snapshot does not count as a version.

`drop_schemas` drops all registers, the given schemas and the files that dlt keeps below `<warehouse>/<schema>/`.
The files of tables that DuckDB wrote stay in the bucket as orphans, and maintenance has to remove them.

`drop_dlt_tables` resets one dlt pipeline, for example with `just hr-seed cdc-reset`.
It drops the given tables with their registers and files, and it deletes the state and version files of that pipeline.
Other tables in the same schema stay, and other pipelines keep their state.

DuckDB cannot add a nested column to an existing Iceberg table.
An asset with a new or changed struct or list column therefore fails, and the old version stays.
Drop the table to continue, which also ends its history.

#### Limits of Iceberg

- Every overwrite adds a data file and a delete file to the table, and keeps the old ones.
  A platform in production needs maintenance, which SRDP does not have yet.
  [Spike #369](reference/lake-op-objectopslag.md#opruimen-op-iceberg) measured that `expire_snapshots` and `remove_orphan_files` of Trino delete the old files, and that `expire_snapshots` of PyIceberg deletes no objects.
- Maintenance that expires snapshots must also delete their rows from the register in `_lake`.
  Otherwise the register lists versions that nobody can read.
- A schema or table that was created with the check of privileges off is not visible after the check is on again.
- One backup must hold the databases `lakekeeper` and `openfga` from the same moment, and `encryption-key` of the Secret `srdp-lakekeeper` (`LAKEKEEPER_ENCRYPTION_KEY` in Compose).
  Without that key, Lakekeeper cannot read the S3 key that it stored.
- The nightly backup outside the cluster does not copy the Iceberg warehouse, and the chart refuses that backup with `lake.format: iceberg`.
  See [What the backup does not hold](06-deployment.md#what-the-backup-does-not-hold).
- kind does not support Iceberg, because `curl` in the wait containers sends names on `.localhost` to loopback.
- The templates for Iceberg in the chart are tested as renders, and they never ran in a cluster.
  The Compose stack did run on Iceberg, as [the live run](reference/iceberg-probe.md#live-op-de-beelink) of 25 December 2026 shows.

#### dlt and dbt on Iceberg

On Iceberg, `dlt_destination` returns a destination of its own, `IcebergRestDestination`, and the table format `iceberg` to pass to `pipeline.run`.
It is the `filesystem` destination of dlt with one change, which is that the destination carries the REST catalog with its login.
dlt normally reads that catalog from its process-wide configuration, and then writes the client secret and the S3 secret in plain text to `trace.pickle` in its working directory.

dlt writes each table to the fixed path `<warehouse>/<schema>/<table>/`, and keeps its state files next to the tables.
PyIceberg writes the tables with PyArrow, and dlt writes its state files with s3fs.
On OVHcloud the process therefore needs `AWS_RESPONSE_CHECKSUM_VALIDATION=when_required`, because PyIceberg with PyArrow cannot read there without it.
`values-iceberg.yaml` sets this variable on the code locations.
Compose does not set it, because Iceberg runs there on Garage.
`ICEBERG_CA_CERT_FILE` applies to the catalog and the token endpoint in dlt, and not to the bucket.

dbt runs on DuckLake only.
With `LAKE_FORMAT=iceberg` the dbt plugin raises `NotImplementedError`, because dbt-duckdb builds a table with a temporary table, a rename and a drop.

#### Comparing both formats

The command `just lake-parity` runs the HR chain on DuckLake and on Iceberg and compares the results.
An operator runs it.
CI does not run it, because it needs a running stack and empties the lake of that stack.
The stack must include the integration layer, because one route reads the CDC topics from Kafka.
The procedure for the Beelink stack is in `docs/demo/beelink-runbook.md`.

The overlay `deploy/docker/docker-compose.lake-compare.yml` adds this to a stack that stays on DuckLake:

- Lakekeeper with the backend `allowall` and without login, next to the DuckLake catalog.
- The network `srdp-lake-compare`, with only PostgreSQL, Garage, OpenFGA, the Lakekeeper steps and the service `parity`.
- A warehouse of its own, `lake-compare`, under the prefix `lake-compare` in the Iceberg bucket.
- The one-off service `parity`, with the image stage `parity` of `projects/hr/Dockerfile`, which adds pytest to the code server.

Lakekeeper checks no token and no privilege in this setup, so every service that reaches it can write.
It therefore leaves the network `srdp-db`, and no app and no code server is on its network.
The overlay only works with `authorization = false` in `srdp.toml`, as [Lakekeeper and OpenFGA](#lakekeeper-and-openfga) describes.
The warehouse is separate, because a table that was created without the check is not visible after the check is on again.

The HR chain has two routes to the same gold and platinum tables, from the source database and from the CDC topics.
Both routes are in `projects/hr/src/etl/routes.py`, so Dagster and the test run the same assets.
For each route and each format, the test empties the lake, runs the route with platinum and a new dlt state, and reads gold and platinum.
The ODS copy of Gold and the Gold events are not part of the run.

The test compares the list of tables and the values of every row.
Each format has its own types, so the test first casts timestamps, integers and decimals to shared types and rounds floats to 6 decimals.
An empty source, an empty or missing table and a skipped asset each fail the test, so two empty lakes never count as equal.
A bronze table with a different number of rows on the two formats also fails the test, because silver removes duplicates and can hide a double load.
The assets use the date of today, so the report rejects a comparison when the UTC date changed during a route.
The report lists the rows per route and table, and the recipe writes it to `.lighthouse/work/`.

On 25 December 2026, two runs on the Beelink Compose stack found every table equal on both routes.
That stack was no fresh install, and only the warehouse `lake-compare` was new.
The versions were DuckDB 2.0.0, dlt 1.33.0, PyIceberg 0.12.0 and Lakekeeper 0.15.3.

### Traefik

- `config/traefik/traefik.yml` holds the static configuration, and the file provider reads the routing from `/etc/traefik/dynamic/`.
- Every router, service and middleware is in `config/traefik/dynamic/srdp.yml`, with hostnames templated from `SRDP_DOMAIN`.
  Zitadel and Zitadel Login use a `serversTransport` with `insecureSkipVerify` for the self-signed backend.
- Compose mounts each routing file on its own, so an overlay can add a routing file of its own to `/etc/traefik/dynamic/`.
- Traefik allows every encoded character in a path by default, so SRDP sets the filter `encodedCharacters` against CVE-2025-66490.
  The entrypoints `web` and `websecure` refuse `%5C`, `%00`, `%3B`, `%25`, `%3F` and `%23`.
  The middleware `no-encoded-slash` refuses `%2F` on every route except the Marquez UI.
  A refused request gets `400 Bad Request`.
- The slash is filtered per route, because an entrypoint has no exception per route.
  The Marquez UI puts namespaces and names such as `uc3%2Fhr_csv_delivery` in the path.
  The only other route on the Marquez host is `/oauth2`.
  An encoded path such as `/a%2Fb` on that host still reaches the Marquez route with login.
  The path `/oauth2%2Fx` also reaches that route in Compose, because the Compose rule for `/oauth2/` needs a literal slash.
  The chart Ingress uses `/oauth2` with `pathType: Prefix`, which Traefik matches by character, so there the middleware refuses `/oauth2%2Fx` with `400`.
- The Helm chart sets the same filter in `values.yaml`, under `traefik.ports`, and renders the same middleware.
- The private Traefik of pad C and the edge `gateway-edge` of pad D have no Marquez route, so their entrypoints refuse all seven characters, including `%2F`.
- TLS: mkcert certificates locally (via `tls.stores.default` in `dynamic/local-tls.yml`, mounted by `docker-compose.override.yml`), Let's Encrypt in production (via the ACME cert resolver on the `websecure` entrypoint in `docker-compose.prod.yml`).
- `docker-compose.prod.yml` replaces the static configuration with one that has no `metrics` entrypoint, so the `monitoring` profile does not work with it yet.

### Zitadel

- Runs with TLS enabled (`ZITADEL_TLS_ENABLED: true`) using the same mkcert certificates.
- `zitadel-init` runs once to bootstrap the database schema, then exits.
- `zitadel-login` is the hosted Next.js login UI, connected via a personal access token generated during init.

### OAuth2-Proxy

- Configured as a Traefik forward-auth middleware (`zitadel-auth`).
- Protects all app services (Dagster, Marimo, Streamlit, API, DuckDB UI, Marquez and the hub). Requests are redirected to Zitadel for OIDC login.
- The `dagster.srdp.localhost` domain is included in the oauth2-proxy router rule alongside the other app domains.

### Dagster

Three containers, two images:

- **dagster-webserver** and **dagster-daemon** share an image (`dagster-webserver.Dockerfile`) that installs only the `[infra]` extra, with no source code. They connect to the code server over gRPC.
  On Kubernetes the chart runs the same image for them, so both targets run the Dagster version in `uv.lock`.
- **dagster-code** uses the project Dockerfile (`projects/cbs-example/Dockerfile`) which installs the full `srdp` package plus project code. It runs `dagster code-server start` to expose definitions over gRPC.
- The Helm chart uses `dagsterApiGrpcArgs` to configure the same gRPC server. The Dagster Helm chart manages the command internally, so `code-server` vs `api grpc` only applies to the Docker Compose setup.
- `dagster.yaml` configures PostgreSQL storage and the run launcher (`DefaultRunLauncher` locally, `K8sRunLauncher` in production).
- `workspace.yaml` tells the webserver/daemon where to find the code server (`srdp-dagster-code:3030`).

### Apps

Marimo, Streamlit, the DuckDB UI and the start page need no database of their own.
Traefik routes them through the same OAuth2-Proxy auth chain as Dagster.
Quarto is a generic runtime in `services/quarto/`.
The Helm chart can run it, and it is off by default.

## Directory layout

```
config/
  dagster/
    dagster.yaml          # Dagster storage & run launcher config
    workspace.yaml        # Code server location
  traefik/
    traefik.yml           # Traefik static configuration
    dynamic/              # Routing (srdp.yml) and the local certificate (local-tls.yml)
deploy/
  docker/
    docker-compose.yml    # Local development stack
    docker-compose.override.yml  # TLS cert mounts
    dagster-webserver.Dockerfile
    srdp-setup.Dockerfile # Database/role bootstrap service
    certs/                # mkcert certificates (gitignored)
  kubernetes/
    srdp-chart/           # Helm umbrella chart
projects/
  cbs-example/            # Example Dagster project
    Dockerfile
    src/etl/
    notebooks/            # Marimo notebook (tenant-owned content)
  hr/                     # HR code location
    Dockerfile
    contracts/            # Data contracts of the HR gold tables
    probes/               # Manual probe of the dlt destination
    report/               # Image of the HR dashboard
    src/etl/              # HR assets, definitions and commands
    src/hr_model/         # HR rules, mapping and the HR source of the OEAPI API
    src/report/           # HR report and dashboard
    src/seed/             # Synthetic data for the HR source
  oeapi/                  # OEAPI v6 read API over the HR gold tables
    Dockerfile
    src/api/
services/
  duckdb-ui/              # SQL console runtime
  hub/                    # Image of the start page
  quarto/                 # Generic reporting runtime (Helm only, off by default)
src/
  srdp/                   # Core platform library
    api/                  # Read-only FastAPI over the lake catalog and Dagster
    assets/               # Package for base asset patterns, with no modules yet
    cdc.py                # Debezium change events: Kafka reader, bronze and silver assets
    delivery/             # Delivery to a receiver: event model, sensors and check
    duckdb_ui/            # Proxy in front of the DuckDB UI
    hub/                  # Start page: renders one HTML page from HUB_* and serves it
    events/               # Gold events: model, sensor, listener and Kafka access check
    io/                   # Lake catalog, IO manager, object storage and dlt destination
    kafka_auth.py         # Sign-in settings of the Kafka clients
    layers.py             # Names of the lakehouse layers and shared row selections
    lineage/              # Column lineage, OpenLineage bridge, sensor and check
    maintenance.py        # Maintenance job of the lake, its schedule and settings
    ods/                  # ODS in PostgreSQL: tables, assets and reader
    oeapi/                # OEAPI v6 routes, token checks and models, without a domain
    openmetadata/         # OpenMetadata client, sensor, setup and check
    orchestration/        # Chain job, schedule, freshness checks and their GraphQL control
    quarantine.py         # Quarantine table for rejected rows, with a warning check
    resources/            # Shared Dagster resources, such as run profiles for Kubernetes
    setup/                # Bootstrap for srdp-setup and tools for deployments
```
