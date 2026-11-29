"""
Payment Service Schemas and Data Models.
Defines Pydantic models for customer accounts, charges, and refunds.
"""

from enum import Enum
from typing import Optional
from pydantic import BaseModel, ConfigDict, Field


BOOKING_ID_REGEX = r'^[A-Za-z0-9_-]{1,128}$'


class PaymentStatus(str, Enum):
    CHARGED = 'CHARGED'
    REFUNDED = 'REFUNDED'
    FAILED = 'FAILED'


class AccountResponse(BaseModel):
    customer_id: str
    balance: float


class PaymentChargeRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    booking_id: str = Field(..., pattern=BOOKING_ID_REGEX, description='Unique global transaction / booking ID')
    customer_id: str = Field(..., min_length=1, description='Customer account identifier')
    amount: float = Field(..., gt=0, description='Amount to charge')


class PaymentChargeResponse(BaseModel):
    id: int
    payment_id: str
    booking_id: str
    customer_id: str
    amount: float
    status: PaymentStatus
    created_at: str


class PaymentRefundRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    booking_id: str = Field(..., pattern=BOOKING_ID_REGEX)
    reason: Optional[str] = None


class PaymentRefundResponse(BaseModel):
    id: int
    payment_id: str
    booking_id: str
    customer_id: str
    amount: float
    status: PaymentStatus
    created_at: str
