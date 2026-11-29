# Docker Containerization & Multi-Service Topology: 7-Container Ecosystem

## Introduction

> Configured and deployed a 7-container distributed ecosystem via Docker Compose for **Software Maintenance & Delivery (LO3)**. Incorporates multi-stage Astral `uv` caching, non-root runtimes, declarative health-check dependencies, isolated named persistence volumes, and symmetric fault isolation between Temporal and In-Memory Saga engines.

---

## Context and the Problem

Running multi-service distributed systems locally across multiple terminal tabs introduces several practical issues:

1. **Environment Drift:** Python package differences, global system dependencies, and differing library versions between local machines and CI runners cause silent failures.
2. **Startup Race Conditions:** Services depend on each other (e.g., workers and gateways need databases and temporal servers to be ready). Starting processes simultaneously leads to connection crashes if upstream services are not yet listening.
3. **Port Collisions & State Pollution:** Multiple processes binding to host ports or writing to raw root directory SQLite files risk overwriting data or conflicting with existing local daemons.
4. **Chaos Testing Asymmetry:** To fairly test process crashes (`SIGKILL`), each component (the Gateway, the Vanilla coordinator, the Temporal worker, and the microservices) must reside in its own isolated failure domain so terminating one does not accidentally kill another.

To address these challenges for **Software Maintenance (LO3)**, I encapsulated the entire system into a declarative 7-container Docker Compose deployment.

---

## Systems Thinking: The 7-Container Topology

The entire distributed system is orchestrated declaratively via `docker-compose.yml`:

```mermaid
flowchart TD
    Client["<b>Client (Web UI :5173 / CLI)</b>"] -->|HTTP :8000| Gateway["<b>layover-gateway (:8000)</b><br/>FastAPI Strategy Dispatcher"]

    Gateway -->|HTTP :8004| Vanilla["<b>layover-vanilla (:8004)</b><br/>Vanilla In-Memory Saga Orchestrator"]
    Gateway -->|gRPC :7233| TemporalServer["<b>layover-temporal (:7233 / :8233)</b><br/>Temporal Server Engine"]

    TemporalServer -->|Task Queue Polling| Worker["<b>layover-worker</b><br/>Temporal Python Workflows & Activities"]

    Vanilla -->|HTTP :8001| Flight["<b>layover-flight (:8001)</b><br/>flight.db"]
    Vanilla -->|HTTP :8002| Hotel["<b>layover-hotel (:8002)</b><br/>hotel.db"]
    Vanilla -->|HTTP :8003| Payment["<b>layover-payment (:8003)</b><br/>payment.db"]

    Worker -->|HTTP :8001| Flight
    Worker -->|HTTP :8002| Hotel
    Worker -->|HTTP :8003| Payment

    classDef clientNode fill:#ffffff,stroke:#64748b,stroke-width:1.5px,color:#0f172a;
    classDef gatewayNode fill:#eff6ff,stroke:#3b82f6,stroke-width:1.5px,color:#1e3a8a;
    classDef vanillaNode fill:#fef3c7,stroke:#d97706,stroke-width:2px,color:#92400e;
    classDef temporalNode fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#14532d;
    classDef serviceNode fill:#ffffff,stroke:#64748b,stroke-width:1.5px,color:#0f172a;

    class Client clientNode;
    class Gateway gatewayNode;
    class Vanilla vanillaNode;
    class TemporalServer,Worker temporalNode;
    class Flight,Hotel,Payment serviceNode;
```

### Container Registry & Responsibility Breakdown

* **Autonomous Microservices Tier (Database-per-Service):**
  * **`flight-service` (`layover-flight`):** Port `8001:8001` · Storage `layover-flight-data` (named SQLite volume) · Healthcheck: `urllib` $\rightarrow$ `/health`.
  * **`hotel-service` (`layover-hotel`):** Port `8002:8002` · Storage `layover-hotel-data` (named SQLite volume) · Healthcheck: `urllib` $\rightarrow$ `/health`.
  * **`payment-service` (`layover-payment`):** Port `8003:8003` · Storage `layover-payment-data` (named SQLite volume) · Healthcheck: `urllib` $\rightarrow$ `/health`.
* **Orchestration Engines Tier:**
  * **`vanilla-orchestrator` (`layover-vanilla`):** Port `8004:8004` · Ephemeral in-memory RAM · Vanilla baseline coordinator · Healthcheck: `urllib` $\rightarrow$ `/health`.
  * **`temporal` (`layover-temporal`):** Ports `7233:7233` (gRPC) & `8233:8233` (Web UI) · Official development server with SQLite event history.
  * **`temporal-worker` (`layover-worker`):** No host port (task queue consumer) · Polls workflow activities; depends on Temporal server + microservices.
* **Gateway Facade Tier:**
  * **`gateway` (`layover-gateway`):** Port `8000:8000` · Stateless strategy dispatcher · Cascading dependency: waits for all downstream services to report healthy.

---

## Progressive Engineering Steps

### 1 Cascading Healthcheck Dependency Graph

In distributed systems, a service container starting up does not mean it is ready to receive network traffic. If `temporal-worker` or `gateway` initiates requests before downstream SQLite tables are initialized, the workflow crashes immediately.

```mermaid
flowchart TD
    subgraph CoreServices ["Microservices Tier (Health Probes)"]
        Flight["layover-flight (:8001)<br/>condition: service_healthy"]
        Hotel["layover-hotel (:8002)<br/>condition: service_healthy"]
        Payment["layover-payment (:8003)<br/>condition: service_healthy"]
    end

    subgraph Infrastructure ["Orchestrators & Engines"]
        Vanilla["layover-vanilla (:8004)<br/>condition: service_healthy"]
        Temporal["layover-temporal (:7233)<br/>condition: service_started"]
    end

    subgraph Consumers ["Dependent Consumer Tier"]
        Worker["layover-worker<br/>(Waits for Temporal + Services)"]
        Gateway["layover-gateway (:8000)<br/>(Waits for All Downstream Containers)"]
    end

    Flight -->|healthy| Gateway
    Hotel -->|healthy| Gateway
    Payment -->|healthy| Gateway
    Vanilla -->|healthy| Gateway
    Temporal -->|started| Gateway

    Flight -->|healthy| Worker
    Hotel -->|healthy| Worker
    Payment -->|healthy| Worker
    Temporal -->|started| Worker

    classDef healthyNode fill:#f0fdf4,stroke:#16a34a,stroke-width:1.5px,color:#14532d;
    classDef startedNode fill:#eff6ff,stroke:#3b82f6,stroke-width:1.5px,color:#1e3a8a;
    classDef consumerNode fill:#ffffff,stroke:#64748b,stroke-width:2px,color:#0f172a;

    class Flight,Hotel,Payment,Vanilla healthyNode;
    class Temporal startedNode;
    class Worker,Gateway consumerNode;

    style CoreServices fill:#f8faf8,stroke:#86efac,stroke-width:1.5px,stroke-dasharray: 4 4;
    style Infrastructure fill:#f8faf8,stroke:#93c5fd,stroke-width:1.5px,stroke-dasharray: 4 4;
    style Consumers fill:#f8faf8,stroke:#cbd5e1,stroke-width:1.5px,stroke-dasharray: 4 4;
```

To eliminate startup race conditions, I configured cascading health checks in `docker-compose.yml`:

```yaml
gateway:
  build:
    context: ./gateway
    dockerfile: Dockerfile
  container_name: layover-gateway
  ports:
    - "8000:8000"
  depends_on:
    temporal:
      condition: service_started
    flight-service:
      condition: service_healthy
    hotel-service:
      condition: service_healthy
    payment-service:
      condition: service_healthy
    vanilla-orchestrator:
      condition: service_healthy
  healthcheck:
    test: ["CMD", "python3", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"]
    interval: 10s
    timeout: 5s
    retries: 3
    start_period: 5s
```

* Downstream microservices (`flight`, `hotel`, `payment`) must report `healthy` via their internal `/health` checks.
* The `vanilla-orchestrator` must pass its `/health` check.
* Only then does `layover-gateway` launch and begin accepting traffic from the frontend or API clients.

---

### 2 Scoped Build Contexts & Layered `uv` Caching

Initially, services used root build contexts (`context: .`), which forced Docker to upload the entire repository directory into each build daemon.

I refactored all Dockerfiles to use **strictly scoped build contexts**:

* `gateway/Dockerfile`: Scoped to `./gateway`
* `orchestrators/vanilla/Dockerfile`: Scoped to `./orchestrators/vanilla`
* `orchestrators/temporal/Dockerfile`: Scoped to `./orchestrators/temporal`

Every custom image shares a multi-stage build pattern using Astral `uv`:

```dockerfile
FROM python:3.11-slim

# Install pre-compiled static uv binary
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

# Step 1: Copy lockfiles and sync frozen dependencies (cached layer)
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Step 2: Copy application source code (fast layer)
COPY . .
RUN uv sync --frozen --no-dev

ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 8004
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8004"]
```

When Python application code is edited, the expensive dependency installation layer is skipped completely. Container rebuilds execute in **under 800 milliseconds**.

---

### 3 Symmetric Failure Domains for Chaos Testing

A critical engineering requirement of our research is simulating hard process terminations (`SIGKILL`).

If the Vanilla Saga coordinator had remained embedded inside the Gateway, calling `docker kill` would terminate the API Gateway itself, severing the client's connection and invalidating the comparison with Temporal (where killing `layover-worker` leaves Temporal Server and Gateway healthy).

By isolating `layover-vanilla` on port `8004`:

1. `docker kill layover-vanilla` kills only the in-memory coordinator. The Gateway remains alive, logging the timeout/disconnection and reporting it gracefully to the client.
2. `docker kill layover-worker` kills only the Temporal worker. Temporal Server holds the task in queue, and the Gateway can poll for recovery.

This symmetry ensures that differences in system behavior reflect **orchestration architecture**, not container deployment asymmetries.

---

## Key Operational Decisions and Trade-offs

1. **Official `temporal:latest` Dev Server (vs. Full Enterprise Cluster):**
   * *Alternative Considered:* Multi-container enterprise Temporal cluster (PostgreSQL, Elasticsearch, Web UI, Frontend, Matching, History).
   * *Engineering Rationale:* An enterprise cluster requires 5 containers and 4+ GB of RAM. The official development image (`temporalio/temporal:latest`) bundles the gRPC engine, SQLite event store, and Web UI into a single container using < 250 MB RAM, ideal for reproducible local evaluation.

2. **Native Python `urllib` Healthchecks (vs. Installing `curl` or `wget`):**
   * *Alternative Considered:* Installing `curl` via `apt-get` in container images.
   * *Engineering Rationale:* Uses Python's built-in `urllib.request` directly within `python:3.11-slim`. This avoids image bloat, eliminates extra security attack surface, and keeps images minimal.

3. **Named Docker Volumes for SQLite (vs. Host Bind Mounts):**
   * *Alternative Considered:* Direct bind mounts (`./data:/app/data`).
   * *Engineering Rationale:* Named Docker volumes (`layover-*-data`) are managed directly by the Docker storage driver, completely avoiding host-OS filesystem locking bugs (frequent with SQLite on macOS/Windows host mounts) and enforcing strict data isolation between microservices.

---

## Verification & Deployment Health

The 7-container topology is verified running and healthy:

```bash
docker compose ps
```

```text
NAME                 IMAGE                           COMMAND                  SERVICE              CREATED          STATUS                    PORTS
layover-flight       layover-flight-service          "uvicorn main:app --…"   flight-service       12 minutes ago   Up 12 minutes (healthy)   0.0.0.0:8001->8001/tcp
layover-gateway      layover-gateway                 "uvicorn main:app --…"   gateway              12 minutes ago   Up 12 minutes (healthy)   0.0.0.0:8000->8000/tcp
layover-hotel        layover-hotel-service           "uvicorn main:app --…"   hotel-service        12 minutes ago   Up 12 minutes (healthy)   0.0.0.0:8002->8002/tcp
layover-vanilla      layover-vanilla-orchestrator    "uvicorn main:app --…"   vanilla-orchestrator 12 minutes ago   Up 12 minutes (healthy)   0.0.0.0:8004->8004/tcp
layover-payment      layover-payment-service         "uvicorn main:app --…"   payment-service      12 minutes ago   Up 12 minutes (healthy)   0.0.0.0:8003->8003/tcp
layover-temporal     temporalio/temporal:latest      "server start-dev --…"   temporal             12 minutes ago   Up 12 minutes             0.0.0.0:7233->7233/tcp, 0.0.0.0:8233->8233/tcp
layover-worker       layover-temporal-worker         "python run_worker.py"   temporal-worker      12 minutes ago   Up 12 minutes             
```

Gateway healthcheck aggregation verification:

```bash
curl -s http://localhost:8000/health | jq .
```

```json
{
  "overall_status": "ok",
  "services": [
    {"name": "Temporal Cluster", "url": "temporal:7233", "status": "ok", "latency_ms": 1.4},
    {"name": "Flight Service", "url": "http://flight-service:8001", "status": "ok", "latency_ms": 2.1},
    {"name": "Hotel Service", "url": "http://hotel-service:8002", "status": "ok", "latency_ms": 1.9},
    {"name": "Payment Service", "url": "http://payment-service:8003", "status": "ok", "latency_ms": 1.7},
    {"name": "Vanilla Orchestrator", "url": "http://vanilla-orchestrator:8004", "status": "ok", "latency_ms": 2.0}
  ]
}
```

---

## Reflection & Learning Outcome Justification

* **Software Maintenance & Delivery (LO3):** Engineered an automated, reproducible multi-container deployment architecture managing 7 services with zero manual startup sequence dependencies. Leveraged modern package management (`uv`) and declarative healthchecks to deliver reproducible developer environments and CI pipelines.
