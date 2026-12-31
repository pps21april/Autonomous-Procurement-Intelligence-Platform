"""Procurement request (RFQ) schemas."""

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel


class ProcurementRequestCreate(BaseModel):
    title: str = Field(..., min_length=3, max_length=200)
    user_query: str = Field(..., min_length=5, max_length=4000)
    item_category: str | None = Field(default=None, max_length=100)
    requested_quantity: int | None = Field(default=None, gt=0)
    budget_amount: Decimal | None = Field(default=None, ge=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    created_by: str | None = Field(default=None, max_length=120)


class ProcurementRequestResponse(ORMModel):
    id: uuid.UUID
    title: str
    user_query: str
    item_category: str | None
    requested_quantity: int | None
    budget_amount: Decimal | None
    currency: str
    status: str
    created_by: str | None
    quotation_count: int = 0
    created_at: datetime
    updated_at: datetime
