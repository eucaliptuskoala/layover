"""
Hotel Service Application.
Exposes REST API endpoints for hotel reservations and compensating cancellations.
"""

from contextlib import asynccontextmanager
import math
from typing import Annotated, Any, List
from fastapi import FastAPI, HTTPException, Path, Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from database import db_instance
from metrics import generate_prometheus_metrics
from models import (
    BOOKING_ID_REGEX,
    HotelCancellationRequest,
    HotelConfirmationRequest,
    HotelReservationRequest,
    HotelReservationResponse,
)
from service import (
    BookingConflictError,
    BookingNotFoundError,
    hotel_service_instance,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initializes SQLite schema on application startup."""
    await db_instance.init_db()
    yield


app = FastAPI(
    title='Hotel Service',
    description='Microservice managing room reservations and cancellations',
    version='0.1.0',
    lifespan=lifespan,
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
async def health_check():
    return {'service': 'hotel', 'status': 'ok'}


@app.get('/metrics')
async def get_metrics() -> Response:
    """Exposes Prometheus text metrics for process memory, CPU, and uptime."""
    content = generate_prometheus_metrics('layover-hotel')
    return Response(content=content, media_type='text/plain; version=0.0.4')


@app.post(
    '/reserve',
    response_model=HotelReservationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def reserve_hotel(request: HotelReservationRequest):
    try:
        reservation = await hotel_service_instance.reserve(request)
        return reservation
    except BookingConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@app.post(
    '/cancel',
    response_model=HotelReservationResponse,
    status_code=status.HTTP_200_OK,
)
async def cancel_hotel(request: HotelCancellationRequest):
    try:
        reservation = await hotel_service_instance.cancel(
            booking_id=request.booking_id,
            reason=request.reason,
            force=request.force,
        )
        return reservation
    except BookingNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except BookingConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@app.post(
    '/confirm',
    response_model=HotelReservationResponse,
    status_code=status.HTTP_200_OK,
)
async def confirm_hotel(request: HotelConfirmationRequest):
    try:
        reservation = await hotel_service_instance.confirm(booking_id=request.booking_id)
        return reservation
    except BookingNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except BookingConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@app.get(
    '/reservations/{booking_id}',
    response_model=HotelReservationResponse,
    status_code=status.HTTP_200_OK,
)
async def get_reservation(booking_id: Annotated[str, Path(pattern=BOOKING_ID_REGEX)]):
    try:
        return await hotel_service_instance.get_reservation(booking_id)
    except BookingNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@app.get(
    '/reservations',
    response_model=List[HotelReservationResponse],
    status_code=status.HTTP_200_OK,
)
async def list_reservations():
    return await hotel_service_instance.list_reservations()
