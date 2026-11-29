"""
Hotel Service Schemas and Data Models.
Defines Pydantic models for reservations, confirmations, and cancellations.
"""

from enum import Enum
from typing import Optional
from pydantic import BaseModel, ConfigDict, Field


BOOKING_ID_REGEX = r'^[A-Za-z0-9_-]{1,128}$'


class HotelBookingStatus(str, Enum):
    RESERVED = 'RESERVED'
    CONFIRMED = 'CONFIRMED'
    CANCELLED = 'CANCELLED'


class HotelReservationRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    booking_id: str = Field(..., pattern=BOOKING_ID_REGEX, description='Unique global transaction / booking ID')
    customer_id: str = Field(..., min_length=1, description='Customer account identifier')
    hotel_name: str = Field(..., min_length=1, description='Name of hotel (e.g. Hilton Prague)')
    price: float = Field(..., gt=0, description='Price for the hotel reservation')


class HotelReservationResponse(BaseModel):
    id: int
    booking_id: str
    customer_id: str
    hotel_name: str
    price: float
    status: HotelBookingStatus
    created_at: str


class HotelCancellationRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    booking_id: str = Field(..., pattern=BOOKING_ID_REGEX)
    reason: Optional[str] = None
    force: bool = False


class HotelConfirmationRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    booking_id: str = Field(..., pattern=BOOKING_ID_REGEX)
