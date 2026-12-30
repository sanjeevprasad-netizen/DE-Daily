"""Pydantic schemas for API payloads + entity metadata.

Schema-change policy: unknown fields are IGNORED by the model (extra="ignore") so a new API field
can never break a run, but the full payload is always kept in the `raw` column / JSONL file so
nothing is lost. A field we choose to adopt (like `channel`) is added as Optional with a default,
so old payloads without it still validate.
"""

from datetime import datetime
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class _Base(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    @field_validator("*", mode="after")
    @classmethod
    def _tz_aware(cls, v):
        if isinstance(v, datetime) and v.tzinfo is None:
            raise ValueError("timestamp must include a timezone offset")
        return v


class Order(_Base):
    order_id: int
    customer_id: int
    status: str = Field(min_length=1)
    total_amount: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    currency: str = Field(min_length=3, max_length=3)
    created_at: datetime
    updated_at: datetime
    channel: Optional[str] = None  # new API field (schema change): optional on purpose


class Customer(_Base):
    customer_id: int
    name: str = Field(min_length=1)
    email: Optional[str] = None
    city: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class Entity:
    def __init__(self, name: str, model: type[BaseModel], table: str, staging: str, key: str):
        self.name, self.model, self.table, self.staging, self.key = name, model, table, staging, key

    @property
    def columns(self) -> list[str]:
        return list(self.model.model_fields)


ENTITIES = {
    "orders": Entity("orders", Order, "orders", "stg_orders", "order_id"),
    "customers": Entity("customers", Customer, "customers", "stg_customers", "customer_id"),
}
