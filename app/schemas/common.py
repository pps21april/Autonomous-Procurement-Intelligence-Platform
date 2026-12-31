"""Shared schema utilities."""

from pydantic import BaseModel, ConfigDict


class ORMModel(BaseModel):
    """Base schema configured for SQLAlchemy ORM serialization."""

    model_config = ConfigDict(from_attributes=True)


class PaginatedResponse[T](BaseModel):
    """Standard paginated collection envelope."""

    items: list[T]
    total: int
    limit: int
    offset: int
