"""Exercise the Strategy context itself, not a mocked dispatch_booking endpoint."""

from unittest.mock import AsyncMock, patch

import httpx
import pytest

import dispatcher
from models import BookingRequest, BookingResponse, OrchestratorType, ScenarioType
from scenarios import resolve_booking_payload


def booking_response(request, payload):
    return BookingResponse(
        booking_id=payload['booking_id'],
        orchestrator=request.orchestrator.value,
        scenario=request.scenario.value,
        status='CONFIRMED',
        total_amount=payload['total_amount'],
    )


@pytest.mark.parametrize('engine', list(OrchestratorType))
async def test_dispatcher_resolves_once_and_selects_only_the_requested_strategy(engine, monkeypatch):
    request = BookingRequest(orchestrator=engine, scenario='fail_payment', booking_id='bk-selected')
    payload = resolve_booking_payload(request)
    active = AsyncMock(spec=dispatcher.SagaOrchestratorStrategy)
    inactive = AsyncMock(spec=dispatcher.SagaOrchestratorStrategy)
    active.execute.return_value = booking_response(request, payload)
    strategies = {key: active if key == engine else inactive for key in OrchestratorType}
    monkeypatch.setattr(dispatcher, 'STRATEGIES', strategies)

    with patch('dispatcher.resolve_booking_payload', wraps=resolve_booking_payload) as resolve:
        result = await dispatcher.dispatch_booking(request)

    resolve.assert_called_once_with(request)
    active.execute.assert_awaited_once_with(request, payload)
    inactive.execute.assert_not_awaited()
    assert result.scenario == 'fail_payment'


def test_registry_uses_concrete_strategies_with_an_abstract_interface():
    with pytest.raises(TypeError):
        dispatcher.SagaOrchestratorStrategy()
    assert isinstance(dispatcher.STRATEGIES[OrchestratorType.TEMPORAL], dispatcher.TemporalSagaStrategy)
    assert isinstance(dispatcher.STRATEGIES[OrchestratorType.VANILLA], dispatcher.VanillaSagaStrategy)


@pytest.mark.parametrize('scenario, expected_status, expected_compensations', [
    (ScenarioType.HAPPY_PATH, 'CONFIRMED', []),
    (ScenarioType.FAIL_HOTEL, 'COMPENSATED', ['cancel_flight']),
    (ScenarioType.FAIL_PAYMENT, 'COMPENSATED', ['cancel_hotel', 'cancel_flight']),
])
async def test_vanilla_strategy_runs_via_http_orchestrator(scenario, expected_status, expected_compensations):
    request = BookingRequest(orchestrator='vanilla', scenario=scenario, booking_id='bk-vanilla-dispatch')
    payload = resolve_booking_payload(request)

    mock_response = httpx.Response(
        200,
        request=httpx.Request('POST', 'http://test'),
        json={
            'booking_id': 'bk-vanilla-dispatch',
            'status': expected_status,
            'total_amount': payload['total_amount'],
            'steps_completed': ['reserve_flight', 'reserve_hotel', 'charge_payment', 'confirm_flight', 'confirm_hotel'] if expected_status == 'CONFIRMED' else ['reserve_flight'],
            'compensations_executed': expected_compensations,
            'error_message': None if expected_status == 'CONFIRMED' else 'Business rule rejection',
        },
    )

    with (
        patch('httpx.AsyncClient.post', new_callable=AsyncMock, return_value=mock_response) as mock_post,
        patch('dispatcher.Client.connect', new_callable=AsyncMock) as temporal_connect,
    ):
        result = await dispatcher.dispatch_booking(request)

    assert result.booking_id == request.booking_id
    assert result.orchestrator == 'vanilla'
    assert result.scenario == scenario.value
    assert result.status == expected_status
    assert result.compensations_executed == expected_compensations
    assert result.temporal_ui_url is None
    assert result.total_amount == payload['total_amount']
    mock_post.assert_awaited_once()
    temporal_connect.assert_not_awaited()


async def test_custom_scenario_and_fields_are_preserved_for_vanilla():
    request = BookingRequest(
        orchestrator='vanilla', scenario='custom', booking_id='bk-custom', customer_id='custom-user',
        flight_number='CUSTOM-1', flight_price=12.5, hotel_name='Custom hotel', hotel_price=10.0,
    )
    mock_response = httpx.Response(
        200,
        request=httpx.Request('POST', 'http://test'),
        json={
            'booking_id': 'bk-custom', 'status': 'CONFIRMED', 'total_amount': 22.5,
            'steps_completed': ['reserve_flight', 'reserve_hotel', 'charge_payment', 'confirm_flight', 'confirm_hotel'],
            'compensations_executed': [], 'error_message': None,
        },
    )
    with patch('httpx.AsyncClient.post', new_callable=AsyncMock, return_value=mock_response) as mock_post:
        result = await dispatcher.dispatch_booking(request)

    mock_post.assert_awaited_once()
    assert result.scenario == 'custom'
    assert result.total_amount == 22.5


@pytest.mark.parametrize('model_result', [False, True])
async def test_temporal_strategy_preserves_invocation_configuration_and_result_mapping(model_result):
    request = BookingRequest(orchestrator='temporal', scenario='fail_payment', booking_id='bk-temporal-dispatch')
    payload = resolve_booking_payload(request)
    result_data = {
        'status': 'COMPENSATED', 'total_amount': 2500.0,
        'steps_completed': ['reserve_flight', 'reserve_hotel'],
        'compensations_executed': ['cancel_hotel', 'cancel_flight'],
        'error_message': 'Payment declined',
    }
    client = AsyncMock()
    if model_result:
        from pydantic import BaseModel

        class WorkflowResult(BaseModel):
            status: str
            total_amount: float
            steps_completed: list[str]
            compensations_executed: list[str]
            error_message: str

        client.execute_workflow.return_value = WorkflowResult(**result_data)
    else:
        client.execute_workflow.return_value = result_data

    with patch('dispatcher.Client.connect', new_callable=AsyncMock, return_value=client) as connect:
        result = await dispatcher.dispatch_booking(request)

    connect.assert_awaited_once_with(
        dispatcher.TEMPORAL_HOST, namespace=dispatcher.TEMPORAL_NAMESPACE,
        data_converter=dispatcher.pydantic_data_converter,
    )
    client.execute_workflow.assert_awaited_once_with(
        'BookingWorkflow', payload, id='bk-temporal-dispatch', task_queue=dispatcher.TEMPORAL_TASK_QUEUE,
    )
    assert result.orchestrator == 'temporal'
    assert result.scenario == 'fail_payment'
    assert result.status == 'COMPENSATED'
    assert result.steps_completed == result_data['steps_completed']
    assert result.compensations_executed == result_data['compensations_executed']
    assert '/workflows/bk-temporal-dispatch' in result.temporal_ui_url


async def test_temporal_connection_failure_retains_existing_response_contract():
    request = BookingRequest(booking_id='bk-unavailable')
    with patch('dispatcher.Client.connect', new_callable=AsyncMock, side_effect=RuntimeError('cluster unavailable')):
        result = await dispatcher.dispatch_booking(request)

    assert result.status == 'FAILED'
    assert result.steps_completed == result.compensations_executed == []
    assert result.error_message == 'Temporal submission error: cluster unavailable'


async def test_temporal_client_pool_reuses_and_invalidates_on_failure():
    pool = dispatcher.TemporalClientPool()
    client = AsyncMock()
    client.execute_workflow.side_effect = [
        {'status': 'CONFIRMED', 'total_amount': 400.0, 'steps_completed': [], 'compensations_executed': []},
        RuntimeError('connection dropped'),
    ]

    with patch('dispatcher.Client.connect', new_callable=AsyncMock, return_value=client) as connect:
        r1 = await dispatcher.dispatch_booking(BookingRequest(booking_id='bk-pool-1'), temporal_client_pool=pool)
        r2 = await dispatcher.dispatch_booking(BookingRequest(booking_id='bk-pool-2'), temporal_client_pool=pool)
        await pool.get_client(dispatcher.TEMPORAL_HOST, dispatcher.TEMPORAL_NAMESPACE)

    assert r1.status == 'CONFIRMED'
    assert r2.status == 'FAILED'
    assert connect.await_count == 2


async def test_health_probes_run_concurrently(monkeypatch):
    import asyncio
    import time
    import health
    from models import ServiceHealth

    async def slow_http(name, base_url):
        await asyncio.sleep(0.1)
        return ServiceHealth(name=name, url=base_url, status='UP', latency_ms=100.0)

    async def slow_temporal():
        await asyncio.sleep(0.1)
        return ServiceHealth(name='Temporal Engine', url='grpc://localhost:7233', status='UP', latency_ms=100.0)

    monkeypatch.setattr(health, 'check_http_service', slow_http)
    monkeypatch.setattr(health, 'check_temporal_service', slow_temporal)

    start = time.perf_counter()
    report = await health.check_all_services()
    elapsed = time.perf_counter() - start

    assert report.overall_status == 'HEALTHY'
    assert len(report.services) == 5
    assert elapsed < 0.35
