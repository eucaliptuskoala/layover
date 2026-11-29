"""
Layover API Gateway Application.
Provides unified HTTP ingress for client applications (CLI, Web UI),
exposing health telemetry, scenario metadata, and booking dispatch endpoints.
"""

from contextlib import asynccontextmanager
import math
import os
import sys
from pathlib import Path
from typing import Annotated, Any, Dict, List

from fastapi import FastAPI, Path as FastAPIPath, Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

# Ensure gateway directory is on sys.path for direct module imports
GATEWAY_DIR = Path(__file__).resolve().parent
if str(GATEWAY_DIR) not in sys.path:
    sys.path.insert(0, str(GATEWAY_DIR))

try:
    from .audit import audit_booking_state
    from .dispatcher import TemporalClientPool, dispatch_booking
    from .health import check_all_services
    from .metrics import generate_prometheus_metrics
    from .models import (
        BOOKING_ID_REGEX,
        BookingAuditReport,
        BookingRequest,
        BookingResponse,
        SystemHealthReport,
    )
    from .scenarios import DEFAULT_SCENARIOS
except ImportError:
    from audit import audit_booking_state
    from dispatcher import TemporalClientPool, dispatch_booking
    from health import check_all_services
    from metrics import generate_prometheus_metrics
    from models import (
        BOOKING_ID_REGEX,
        BookingAuditReport,
        BookingRequest,
        BookingResponse,
        SystemHealthReport,
    )
    from scenarios import DEFAULT_SCENARIOS


DEFAULT_CORS_ORIGINS = [
    'http://localhost:5173',
    'http://127.0.0.1:5173',
    'http://localhost:4173',
    'http://127.0.0.1:4173',
]


def get_cors_origins() -> List[str]:
    raw = os.getenv('CORS_ORIGINS', '').strip()
    if not raw:
        return DEFAULT_CORS_ORIGINS
    return [origin.strip() for origin in raw.split(',') if origin.strip()]


@asynccontextmanager
async def lifespan(fastapi_app: FastAPI):
    pool = TemporalClientPool()
    fastapi_app.state.temporal_client_pool = pool
    try:
        yield
    finally:
        pool.clear()


app = FastAPI(
    title='Layover Gateway API',
    description='API Gateway and orchestrator dispatcher for distributed travel booking system.',
    version='1.0.0',
    lifespan=lifespan,
)


# -----------------------------------------------------------------------------
# CORS Configuration
# -----------------------------------------------------------------------------
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_cors_origins(),
    allow_credentials=False,
    allow_methods=['GET', 'POST', 'OPTIONS'],
    allow_headers=['Content-Type', 'Accept'],
)


def _sanitize_non_finite(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {k: _sanitize_non_finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_non_finite(v) for v in value]
    return value


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={'detail': jsonable_encoder(_sanitize_non_finite(exc.errors()))},
    )


# -----------------------------------------------------------------------------
# Root & Information Endpoints
# -----------------------------------------------------------------------------
@app.get(
    '/',
    summary='Gateway Index',
    tags=['General'],
)
async def get_index() -> Dict[str, str]:
    return {
        'service': 'Layover API Gateway',
        'status': 'OPERATIONAL',
        'version': '1.0.0',
        'docs_url': '/docs',
    }


# -----------------------------------------------------------------------------
# Health Telemetry Endpoints
# -----------------------------------------------------------------------------
@app.get(
    '/metrics',
    summary='Prometheus Metrics Telemetry',
    tags=['Telemetry'],
)
async def get_metrics() -> Response:
    """Exposes Prometheus text metrics for process memory, CPU, and uptime."""
    content = generate_prometheus_metrics('layover-gateway')
    return Response(content=content, media_type='text/plain; version=0.0.4')


@app.get(
    '/health',
    response_model=SystemHealthReport,
    summary='Overall System Health Telemetry',
    tags=['Telemetry'],
)
@app.get(
    '/api/health',
    response_model=SystemHealthReport,
    summary='Cluster Health Telemetry (API prefix)',
    tags=['Telemetry'],
)
async def get_system_health() -> SystemHealthReport:
    """
    Executes live on-demand health probes across all microservices
    (Flight, Hotel, Payment) and the Temporal orchestration cluster.
    """
    return await check_all_services()


# -----------------------------------------------------------------------------
# Scenarios Metadata Endpoint
# -----------------------------------------------------------------------------
@app.get(
    '/api/scenarios',
    summary='List Available Testing Scenarios',
    tags=['Scenarios'],
)
async def list_scenarios() -> List[Dict[str, Any]]:
    """
    Returns predefined scenarios available for experimental testing.
    Includes deterministic fault descriptions and default values.
    """
    result = []

    for scenario_enum, details in DEFAULT_SCENARIOS.items():
        result.append({
            'key': scenario_enum.value,
            'name': scenario_enum.value.replace('_', ' ').title(),
            'description': details.get('description', ''),
            'customer_id': details.get('customer_id'),
            'flight_number': details.get('flight_number'),
            'flight_price': details.get('flight_price'),
            'hotel_name': details.get('hotel_name'),
            'hotel_price': details.get('hotel_price'),
            'expected_total': round(details.get('flight_price', 0.0) + details.get('hotel_price', 0.0), 2),
        })

    return result


# -----------------------------------------------------------------------------
# Booking Dispatch Endpoint
# -----------------------------------------------------------------------------
@app.post(
    '/api/bookings',
    response_model=BookingResponse,
    status_code=status.HTTP_200_OK,
    summary='Dispatch Travel Booking Transaction',
    tags=['Bookings'],
)
async def create_booking(request: BookingRequest) -> BookingResponse:
    """
    Dispatches a unified travel booking request to the chosen orchestrator.
    Executes forward activities or coordinates LIFO compensation rollbacks.
    """
    pool = getattr(app.state, 'temporal_client_pool', None)
    if pool is not None:
        return await dispatch_booking(request, temporal_client_pool=pool)

    return await dispatch_booking(request)


# -----------------------------------------------------------------------------
# Booking Audit & Reconciliation Endpoint
# -----------------------------------------------------------------------------
@app.get(
    '/api/bookings/{booking_id}/audit',
    response_model=BookingAuditReport,
    status_code=status.HTTP_200_OK,
    summary='Audit Distributed Database State for Booking',
    tags=['Bookings'],
)
async def get_booking_audit(
    booking_id: Annotated[str, FastAPIPath(pattern=BOOKING_ID_REGEX)],
) -> BookingAuditReport:
    """
    Audits the current state across all independent databases (Flight, Hotel, Payment)
    via their HTTP APIs, detecting stranded holds or uncompensated state.
    """
    return await audit_booking_state(booking_id)


# -----------------------------------------------------------------------------
# CLI Entrypoint for Local Development
# -----------------------------------------------------------------------------
if __name__ == '__main__':
    import uvicorn

    uvicorn.run(
        'main:app',
        host='0.0.0.0',
        port=8000,
        reload=True,
    )
