"""Request validation for feed events."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

UPSERT_ONLY_FIELDS = ("supplier", "visibility", "excerpt")
PG_INT_MAX = 2_147_483_647


class EventIn(BaseModel):
    # extra="forbid": unknown fields (including "company") are rejected.
    # strict=True: no coercion, so "3", 3.0 or true are not accepted as revision 3.
    model_config = ConfigDict(extra="forbid", strict=True)

    event_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    revision: int = Field(gt=0, le=PG_INT_MAX)
    operation: Literal["upsert", "withdraw"]
    supplier: str | None = None
    visibility: Literal["operations", "finance"] | None = None
    excerpt: str | None = None

    @model_validator(mode="after")
    def check_shape(self) -> "EventIn":
        if not self.event_id.strip():
            raise ValueError("event_id must not be blank")
        if not self.document_id.strip():
            raise ValueError("document_id must not be blank")
        if self.operation == "upsert":
            missing = [f for f in UPSERT_ONLY_FIELDS if getattr(self, f) is None]
            if missing:
                raise ValueError(f"upsert requires: {', '.join(missing)}")
            if not self.supplier.strip():
                raise ValueError("supplier must not be blank")
        else:
            present = [f for f in UPSERT_ONLY_FIELDS if f in self.model_fields_set]
            if present:
                raise ValueError(f"withdraw must omit: {', '.join(present)}")
        return self

    def payload(self) -> dict:
        """The event exactly as sent (fields that were present), for retry comparison."""
        return self.model_dump(exclude_unset=True)

    def business_fields(self) -> dict:
        """Fields that define what a revision *says*; used for duplicate/conflict checks."""
        if self.operation == "withdraw":
            return {"operation": "withdraw"}
        return {
            "operation": "upsert",
            "supplier": self.supplier,
            "visibility": self.visibility,
            "excerpt": self.excerpt,
        }
