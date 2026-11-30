# Layover

> **Distributed Transaction Reliability & Workflow Orchestration Experiment**  
> Comparing in-memory Saga execution against durable workflow orchestration (Temporal) under controlled partial failure.

---

## Overview

When building distributed systems, partial failures are inevitable: network timeouts, process crashes, and unhandled exceptions can strike mid-transaction. Without proper coordination, systems are left in an inconsistent "zombie" state (for instance, a flight seat and hotel room are reserved, but payment fails and holds are never released).

**Layover** is a study comparing two approaches to multi-service distributed workflows:

1. **Vanilla In-Memory Saga Baseline:** Direct HTTP coordination (`Flight -> Hotel -> Payment`) maintaining an in-memory LIFO compensation stack in `try/except`.
2. **Durable Saga (Temporal):** Orchestrated execution implementing the **Saga pattern** backed by a persistent event-sourcing engine with automated retries and durable compensating rollbacks.

Full personal development plan, learning outcomes, and research cycle details can be found in [docs/pdp.md](docs/pdp.md).

---

## Architecture

The project consists of three independent microservices following the **database-per-service** pattern, dual orchestrator engines behind a stateless strategy dispatcher, an observability stack, and a reactive control UI:

```mermaid
flowchart TD
    UI["React 19 UI (:5173)<br/>Booking Sandbox & Topology"] -->|HTTP /api/*| GW["API Gateway (:8000)<br/>Stateless Strategy Dispatcher"]

    GW -->|HTTP :8004| Vanilla["Vanilla Orchestrator (:8004)<br/>In-Memory LIFO Stack"]
    GW -->|gRPC :7233| Temporal["Temporal Server (:7233 / :8233)<br/>Durable Event History"]
    Temporal <-->|Task Queue| Worker["Temporal Worker (:8005)<br/>Workflow & Activities"]

    Vanilla -->|HTTP| Flight["Flight Service (:8001)<br/>flight.db (SQLite)"]
    Vanilla -->|HTTP| Hotel["Hotel Service (:8002)<br/>hotel.db (SQLite)"]
    Vanilla -->|HTTP| Payment["Payment Service (:8003)<br/>payment.db (SQLite)"]

    Worker -->|HTTP| Flight
    Worker -->|HTTP| Hotel
    Worker -->|HTTP| Payment

    Prom["Prometheus (:9090)<br/>5s /metrics Scrape"] -.->|Scrapes :8000-8005, :9091| GW
    Grafana["Grafana (:3000)<br/>Provisioned Dashboards"] --> Prom

    classDef clientNode fill:#ffffff,stroke:#64748b,stroke-width:1.5px,color:#0f172a;
    classDef gatewayNode fill:#eff6ff,stroke:#3b82f6,stroke-width:1.5px,color:#1e3a8a;
    classDef vanillaNode fill:#fef3c7,stroke:#d97706,stroke-width:2px,color:#92400e;
    classDef temporalNode fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#14532d;
    classDef serviceNode fill:#f8fafc,stroke:#475569,stroke-width:1.5px,color:#0f172a;
    classDef obsNode fill:#f5f3ff,stroke:#7c3aed,stroke-width:1.5px,color:#4c1d95;

    class UI clientNode;
    class GW gatewayNode;
    class Vanilla vanillaNode;
    class Temporal,Worker temporalNode;
    class Flight,Hotel,Payment serviceNode;
    class Prom,Grafana obsNode;
```

### Services & Components

| Component | Port | Persistence | Primary Endpoints / Role |
| :--- | :--- | :--- | :--- |
| **API Gateway** | `8000` | Stateless | `POST /api/bookings`, `GET /api/bookings/{booking_id}/audit`, `GET /health`, `GET /api/scenarios` |
| **Flight Service** | `8001` | `flight.db` (SQLite) | `POST /reserve`, `POST /confirm`, `POST /cancel`, `GET /health` |
| **Hotel Service** | `8002` | `hotel.db` (SQLite) | `POST /reserve`, `POST /confirm`, `POST /cancel`, `GET /health` |
| **Payment Service** | `8003` | `payment.db` (SQLite) | `POST /charge`, `POST /refund`, `GET /health` |
| **Vanilla Orchestrator** | `8004` | In-Memory RAM | `POST /book`, `GET /health` *(container: `layover-vanilla`)* |
| **Temporal Cluster** | `7233`<br/>`8233` | SQLite (Dev) | gRPC Engine (`:7233`) and Web UI Dashboard (`:8233`) |
| **Temporal Worker** | `8005` | Event Log | Consumes workflows & activities from `booking-task-queue`, exposes `/metrics` (`:8005`) |
| **Prometheus** | `9090` | In-Memory / TSDB | Scrapes process metrics (RSS MB, CPU, Uptime) across all services (`:9090`) |
| **Grafana** | `3000` | SQLite | Pre-configured dashboard for resource footprint analysis (`:3000`) |
| **React UI Dashboard** | `5173` | Local Storage | Interactive developer sandbox & topology visualizer |

### Engine Behavior

The API Gateway (`POST /api/bookings`) accepts `orchestrator: 'temporal' | 'vanilla'`. The gateway selects `TemporalSagaStrategy` or `VanillaSagaStrategy` from `STRATEGIES`:

- **Vanilla In-Memory Baseline (`layover-vanilla` on port `:8004`):** An autonomous microservice executing steps sequentially (`reserve_flight → reserve_hotel → charge_payment → confirm_flight → confirm_hotel`). It registers compensations in an in-memory LIFO stack in process RAM. If an error occurs (such as HTTP 400 Insufficient Funds), it executes compensations in reverse order (`cancel_hotel → cancel_flight`). However, if the `layover-vanilla` container is terminated mid-flight (`docker kill layover-vanilla`), the compensation stack in RAM is destroyed, leaving orphaned holds in SQLite.
- **Temporal (`layover-worker` via `layover-temporal`):** Orchestrated execution backed by Temporal's append-only event history. Each step and compensation is an isolated activity with exponential retries. If the worker process is killed mid-booking, the pending workflow is preserved in Temporal Server and automatically resumes upon worker restart.

---

## Screenshots

### Booking Sandbox & Live Cluster Health

![Layover UI — Checkout and Cluster Health](docs/assets/ui-checkout.png)

### Confirmed Saga & Consistent Database Audit

![Layover UI — Confirmed Saga and Consistent State](docs/assets/ui-confirmed.png)

### LIFO Compensation Rollback on Insufficient Funds

![Layover UI — LIFO Compensation Rollback](docs/assets/ui-compensated.png)

---

## Prerequisites

- **Python:** 3.11 or newer (managed via `uv`)
- **Package Manager:** [`uv`](https://docs.astral.sh/uv/)
- **Temporal CLI:** For running the local development server ([installation guide](https://docs.temporal.io/cli))
- **Node.js:** See [ui/README.md](ui/README.md) for supported versions and frontend setup
- **Docker Compose:** For the full local stack; not required for isolated Python integration tests

---

## Getting Started

### 1. Clone & Set Up Python Environment

Each microservice, orchestrator, and client module is an independent package with its own virtual environment:

```bash
# Clone the repository
git clone <repo-url>
cd layover

# Sync dependencies across all subprojects
for d in services/* orchestrators/vanilla orchestrators/temporal gateway clients; do (cd "$d" && uv sync); done
```

### 2. Configure Environment

Copy `.env.example` to `.env` (already done by default):

```bash
cp .env.example .env
```

### 3. Run the Test Suite (151 Automated Tests)

The platform is backed by a 151-test multi-tier quality harness across backend and frontend:
* **103 Backend Tests (Pytest):** 94 unit/contract tests (`services/` [39], `orchestrators/vanilla` [18], `orchestrators/temporal` [11], `gateway` [26]) covering SQLite CAS updates, ASGI contracts, strategy dispatching, and Temporal **Workflow Replay Determinism Verification**, plus 9 opt-in live & `SIGKILL` chaos integration tests (`gateway/tests/integration`).
* **48 Frontend Tests (Vitest):** Component state synchronization, topology playback, audit card behavior, and API error guard testing.

```bash
# Run default backend unit & contract suites (94 tests)
for d in services/* orchestrators/vanilla orchestrators/temporal gateway; do (cd "$d" && uv run pytest); done

# Run frontend Vitest suite (48 tests)
cd ui && npm test -- --run

# On-demand cross-container database integrity & orphaned hold check
python scripts/check_integrity.py
```

Live gateway tests and `SIGKILL` comparisons are opt-in. They create fresh databases,
ephemeral loopback ports, and owned subprocesses, without resetting existing Compose volumes:

```bash
uv run --directory gateway pytest --run-integration tests/integration -v -s
```

See [the integration test guide](gateway/tests/integration/README.md) for prerequisites,
the exact crash checkpoint, and evidence output. Frontend checks live in [ui/README.md](ui/README.md).

### 4. Run Services via Docker Compose

Build and launch the microservices, Temporal dev server, worker, and gateway:

```bash
# Build and start services in the background
docker compose up -d --build

# Inspect status and healthcheck results
docker compose ps

# View aggregated logs
docker compose logs -f

# Stop services
docker compose down
```

All services use strictly scoped build contexts and cached `uv` dependency layers. To rebuild any specific service after code changes:

```bash
docker compose up -d --build gateway
docker compose up -d --build vanilla-orchestrator
```

### 5. Alternative: Local Python Processes

Use this instead of full-stack Compose, or start only the three services with
`docker compose up -d flight-service hotel-service payment-service`. Do not also launch
local Temporal or gateway processes on ports already used by Compose.

For local Temporal:

```bash
temporal server start-dev --namespace layover
```

This starts a lightweight, single-binary Temporal cluster, automatically creates the `layover` namespace, and launches the Web UI at [http://localhost:8233](http://localhost:8233).

### 6. Start Local Worker and Gateway

In a separate terminal tab, run the worker listening for booking workflows on `booking-task-queue`:

```bash
# Run directly from repository root:
uv run --directory orchestrators/temporal python worker.py

# Or by navigating into the orchestrator directory:
cd orchestrators/temporal && uv run python worker.py
```

Start the gateway in another terminal:

```bash
uv run --directory gateway python main.py
```

Vanilla bookings need the three services and gateway, but no running Temporal server or worker.

### 7. Dispatch Bookings via CLI Client

In another terminal, use the CLI client to check system health or execute booking scenarios:

The existing CLI imports the gateway dispatcher rather than calling the gateway over HTTP.
Vanilla CLI runs therefore keep their compensation stack in the CLI process and do not need a
running gateway. The crash harness tests API bookings, so it kills the gateway for vanilla.

```bash
# On-demand health check across all microservices and Temporal
uv run --directory clients python cli.py --health

# Execute Happy Path booking (expect CONFIRMED)
uv run --directory clients python cli.py --scenario happy_path

# Run the same booking through the in-memory baseline
uv run --directory clients python cli.py --scenario happy_path --orchestrator vanilla

# Demonstrate Saga Rollback on Payment failure (Insufficient Funds -> COMPENSATED)
uv run --directory clients python cli.py --scenario fail_payment

# Demonstrate Saga Rollback on Hotel rejection (COMPENSATED)
uv run --directory clients python cli.py --scenario fail_hotel

# Or navigate to clients directory first:
cd clients && uv run python cli.py --health
```

---

## Project Structure

```text
layover/
├── services/                  # Autonomous Microservices (FastAPI & SQLite)
│   ├── flight/                # Port 8001 (flight.db)
│   ├── hotel/                 # Port 8002 (hotel.db)
│   └── payment/               # Port 8003 (payment.db)
│
├── orchestrators/             # Workflow Coordinators
│   ├── vanilla/               # Standalone In-Memory Saga Orchestrator (:8004, volatile RAM stack)
│   └── temporal/              # Temporal Saga Orchestrator (Workflows, Activities, Worker)
│
├── gateway/                   # Stateless API Gateway & Facade (:8000)
│   ├── models.py              # Unified BookingRequest & BookingResponse schemas
│   ├── scenarios.py           # Predefined test scenario profiles
│   ├── health.py              # On-demand healthcheck engine
│   ├── dispatcher.py          # Strategy interface, concrete engines, and dispatch context
│   └── tests/                 # Unit & dispatcher mocks (isolated live tests in integration/)
│
├── clients/                   # Consumer Adapters
│   └── cli.py                 # Command-line interface with pre-flight & scenario flags
│
├── ui/                        # React 19 UI Dashboard (:5173); interactive sandbox & state visualizer
│
├── monitoring/                # Declarative Observability Stack
│   ├── prometheus/            # Scrape configuration for services, worker, and Temporal server
│   └── grafana/               # Auto-provisioned datasources & resource footprint dashboard
│
├── scripts/                   # Operational & Integrity Tooling
│   └── check_integrity.py     # Cross-container SQLite audit (orphaned holds & balance checks)
│
├── docs/                      # Personal Development Plan, Cycle Reports & Portfolio Evidences
│   ├── assets/                # UI screenshots used in README
│   ├── collection-description.md # Portfolio collection index mapped to LO1–LO5
│   ├── pdp.md                 # 5-Cycle Research & Learning Outcomes plan
│   ├── cycle-1.md             # Cycle 1 Research & Problem Scoping report
│   ├── cycle-4.md             # Cycle 4 Baseline In-Memory & UI Dashboard report
│   ├── cycle-5.md             # Cycle 5 Empirical Comparison, Monitoring & ADR Synthesis
│   ├── feedback.md            # Peer knowledge sharing feedback notes
│   └── evidences/             # Portfolio evidence documents (LO1, LO2, LO3, LO4 ADR, LO5)
│       ├── lo1/               # Microservices architecture, UI, and orchestrators
│       ├── lo2/               # Multi-tier quality suite, Replayer & SIGKILL chaos testing
│       ├── lo3/               # 9-container Docker + Observability ecosystem & CI/CD pipeline
│       ├── lo4/               # Architectural Decision Record (ADR: In-Memory vs. Temporal)
│       └── lo5/               # Peer feedback analysis & Personal Leadership reflection
│
├── docker-compose.yml         # Container orchestration with healthchecks & volumes
├── ruff.toml                  # Pragmatic linter configuration
└── AGENTS.md                  # Workspace guidelines for AI pair programming
```

---

## License

Academic / Personal Project — Semester 2026.
