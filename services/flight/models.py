"""
Flight Service Schemas and Data Models.
Defines Pydantic models for reservations, confirmations, and cancellations.
"""

from enum import Enum
from typing import Optional
from pydantic import BaseModel, ConfigDict, Field


BOOKING_ID_REGEX = r'^[A-Za-z0-9_-]{1,128}$'


class FlightBookingStatus(str, Enum):
    RESERVED = 'RESERVED'
    CONFIRMED = 'CONFIRMED'
    CANCELLED = 'CANCELLED'


class FlightReservationRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    booking_id: str = Field(..., pattern=BOOKING_ID_REGEX, description='Unique global transaction / booking ID')
    customer_id: str = Field(..., min_length=1, description='Customer account identifier')
    flight_number: str = Field(..., min_length=1, description='Flight code (e.g. FL-101)')
    price: float = Field(..., gt=0, description='Price for the flight reservation')


class FlightReservationResponse(BaseModel):
    id: int
    booking_id: str
    customer_id: str
    flight_number: str
    price: float
    status: FlightBookingStatus
    created_at: str


class FlightCancellationRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    booking_id: str = Field(..., pattern=BOOKING_ID_REGEX)
    reason: Optional[str] = None
    force: bool = False


class FlightConfirmationRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    booking_id: str = Field(..., pattern=BOOKING_ID_REGEX)
