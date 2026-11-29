"""
Core Booking Dispatcher.
Mediates between user interfaces (CLI, Web UI) and the underlying workflow orchestrators.
"""

import asyncio
import os
from abc import ABC, abstractmethod
from typing import Any, Optional

import httpx
from temporalio.client import Client
from temporalio.contrib.pydantic import pydantic_data_converter

from models import BookingRequest, BookingResponse, OrchestratorType
from scenarios import resolve_booking_payload

try:
    from .audit import audit_booking_state
except ImportError:
    from audit import audit_booking_state


TEMPORAL_HOST = os.getenv('TEMPORAL_HOST', 'localhost:7233')
TEMPORAL_NAMESPACE = os.getenv('TEMPORAL_NAMESPACE', 'layover')
TEMPORAL_TASK_QUEUE = os.getenv('TEMPORAL_TASK_QUEUE', 'booking-task-queue')
TEMPORAL_WEB_UI = os.getenv('TEMPORAL_WEB_UI', 'http://localhost:8233')
VANILLA_ORCHESTRATOR_URL = os.getenv('VANILLA_ORCHESTRATOR_URL', 'http://localhost:8004').rstrip('/')


class TemporalClientPool:
    """Thread/task-safe lazy cache for reusing Temporal gRPC connections across requests."""

    def __init__(self) -> None:
        self._clients: dict[tuple[str, str], Client] = {}
        self._lock = asyncio.Lock()

    async def get_client(self, host: str, namespace: str) -> Client:
        key = (host, namespace)
        if key in self._clients:
            return self._clients[key]

        async with self._lock:
            if key not in self._clients:
                self._clients[key] = await Client.connect(
                    host,
                    namespace=namespace,
                    data_converter=pydantic_data_converter,
                )
            return self._clients[key]

    def invalidate(self, host: str, namespace: str) -> None:
        self._clients.pop((host, namespace), None)

    def clear(self) -> None:
        self._clients.clear()


class SagaOrchestratorStrategy(ABC):
    """Common engine contract retaining gateway metadata alongside the resolved payload."""

    @abstractmethod
    async def execute(self, request: BookingRequest, payload: dict[str, Any]) -> BookingResponse:
        """Execute a single booking without storing request-specific state on the strategy."""


class TemporalSagaStrategy(SagaOrchestratorStrategy):
    """Durable execution delegated to Temporal; existing workflow behavior is unchanged."""

    async def execute(
        self,
        request: BookingRequest,
        payload: dict[str, Any],
        *,
        client_pool: Optional[TemporalClientPool] = None,
    ) -> BookingResponse:
        booking_id = payload['booking_id']
        try:
            if client_pool is not None:
                client = await client_pool.get_client(TEMPORAL_HOST, TEMPORAL_NAMESPACE)
            else:
                client = await Client.connect(
                    TEMPORAL_HOST,
                    namespace=TEMPORAL_NAMESPACE,
                    data_converter=pydantic_data_converter,
                )

            result = await client.execute_workflow(
                'BookingWorkflow',
                payload,
                id=booking_id,
                task_queue=TEMPORAL_TASK_QUEUE,
            )

            # Extract fields whether result is a Pydantic model or dict
            res_dict = result.model_dump() if hasattr(result, 'model_dump') else dict(result)

            return BookingResponse(
                booking_id=booking_id,
                orchestrator='temporal',
                scenario=request.scenario.value,
                status=res_dict.get('status', 'UNKNOWN'),
                total_amount=res_dict.get('total_amount', payload['total_amount']),
                steps_completed=res_dict.get('steps_completed', []),
                compensations_executed=res_dict.get('compensations_executed', []),
                error_message=res_dict.get('error_message'),
                temporal_ui_url=f'{TEMPORAL_WEB_UI}/namespaces/{TEMPORAL_NAMESPACE}/workflows/{booking_id}',
            )

        except Exception as exc:
            if client_pool is not None:
                client_pool.invalidate(TEMPORAL_HOST, TEMPORAL_NAMESPACE)

            return BookingResponse(
                booking_id=booking_id,
                orchestrator='temporal',
                scenario=request.scenario.value,
                status='FAILED',
                total_amount=payload['total_amount'],
                steps_completed=[],
                compensations_executed=[],
                error_message=f'Temporal submission error: {exc}',
                temporal_ui_url=f'{TEMPORAL_WEB_UI}/namespaces/{TEMPORAL_NAMESPACE}/workflows/{booking_id}',
            )


class VanillaSagaStrategy(SagaOrchestratorStrategy):
    """External in-memory baseline: killing layover-vanilla destroys its volatile compensation stack."""

    async def execute(self, request: BookingRequest, payload: dict[str, Any]) -> BookingResponse:
        booking_id = payload['booking_id']
        try:
            timeout_seconds = max(60.0, float(payload.get('delay_seconds', 0.0)) * 6 + 15.0)
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                resp = await client.post(f'{VANILLA_ORCHESTRATOR_URL}/book', json=payload)
                resp.raise_for_status()
                result_data = resp.json()

            return BookingResponse(
                booking_id=booking_id,
                orchestrator='vanilla',
                scenario=request.scenario.value,
                status=result_data['status'],
                total_amount=result_data['total_amount'],
                steps_completed=result_data.get('steps_completed', []),
                compensations_executed=result_data.get('compensations_executed', []),
                error_message=result_data.get('error_message'),
                temporal_ui_url=None,
            )
        except Exception as exc:
            audit_report = None
            try:
                audit_report = await audit_booking_state(booking_id)
            except Exception:
                pass

            return BookingResponse(
                booking_id=booking_id,
                orchestrator='vanilla',
                scenario=request.scenario.value,
                status='FAILED',
                total_amount=payload['total_amount'],
                error_message=f'Vanilla execution error: {exc}. No complete result is available; reconciliation may be required.',
                audit=audit_report,
            )


STRATEGIES: dict[OrchestratorType, SagaOrchestratorStrategy] = {
    OrchestratorType.TEMPORAL: TemporalSagaStrategy(),
    OrchestratorType.VANILLA: VanillaSagaStrategy(),
}


async def dispatch_booking(
    request: BookingRequest,
    *,
    temporal_client_pool: Optional[TemporalClientPool] = None,
) -> BookingResponse:
    """Resolve the booking once and select its engine via the Strategy registry."""
    payload = resolve_booking_payload(request)
    strategy = STRATEGIES.get(request.orchestrator)
    if strategy is None:
        raise ValueError(f'Unsupported orchestrator: {request.orchestrator}')

    if temporal_client_pool is not None and isinstance(strategy, TemporalSagaStrategy):
        return await strategy.execute(request, payload, client_pool=temporal_client_pool)

    return await strategy.execute(request, payload)
