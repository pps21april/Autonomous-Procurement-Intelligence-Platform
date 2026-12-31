"""Vendor and purchase history schemas."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.schemas.common import ORMModel


class VendorResponse(ORMModel):
    id: uuid.UUID
    code: str
    name: str
    category: str
    contact_person: str | None
    contact_email: str
    location: str | None
    payment_terms: str | None
    reliability_score: Decimal | None
    is_active: bool
    metadata_json: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


class PurchaseHistoryResponse(ORMModel):
    id: uuid.UUID
    vendor_id: uuid.UUID
    po_number: str
    item_name: str
    item_category: str
    quantity: int
    unit_price: Decimal
    total_price: Decimal
    currency: str
    expected_delivery_days: int
    actual_delivery_days: int
    warranty_months: int
    delivered_on_time: bool
    quality_rating: Decimal | None
    purchase_date: date
    notes: str | None
    created_at: datetime
    updated_at: datetime
