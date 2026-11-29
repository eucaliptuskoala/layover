"""
Vanilla Saga Orchestrator Service.

Exposes REST API endpoints for in-memory travel booking orchestration.
"""

import math
from typing import Any, Dict

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from coordinator import VanillaSagaCoordinator
from metrics import generate_prometheus_metrics
from models import VanillaSagaInput, VanillaSagaResult


app = FastAPI(
    title='Vanilla Saga Orchestrator',
    description='In-memory Saga baseline with ad-hoc LIFO rollbacks',
    version='0.1.0',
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


@app.get('/health')
async def health_check() -> Dict[str, str]:
    """Basic health check endpoint."""
    return {'service': 'vanilla-orchestrator', 'status': 'ok'}


@app.get('/metrics')
async def get_metrics() -> Response:
    """Exposes Prometheus text metrics for process memory, CPU, and uptime."""
    content = generate_prometheus_metrics('layover-vanilla')
    return Response(content=content, media_type='text/plain; version=0.0.4')


@app.post(
    '/book',
    response_model=VanillaSagaResult,
    status_code=status.HTTP_200_OK,
)
async def execute_booking(request: VanillaSagaInput) -> VanillaSagaResult:
    """
    Executes a single-attempt in-memory booking saga.
    State is kept exclusively in RAM; process termination destroys the compensation stack.
    """
    try:
        coordinator = VanillaSagaCoordinator()
        result = await coordinator.execute(request.model_dump())
        return result

    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f'Coordinator execution error: {exc}',
        )
