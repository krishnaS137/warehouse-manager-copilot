from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator


class ReplenishmentLineInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_bin_id: str = Field(min_length=1, max_length=100)
    batch_id: str = Field(min_length=1, max_length=100)
    quantity: StrictInt = Field(gt=0)


class ReplenishmentAssessmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sku_id: str = Field(min_length=1, max_length=100)
    destination_bin_id: str = Field(min_length=1, max_length=100)
    staff_id: str = Field(min_length=1, max_length=100)
    due_at: datetime

    lines: list[ReplenishmentLineInput] = Field(
        min_length=1,
        max_length=100,
    )

    @model_validator(mode="after")
    def validate_request(self):
        for value in (
            self.sku_id,
            self.destination_bin_id,
            self.staff_id,
        ):
            if not value.strip():
                raise ValueError("Identifiers cannot be blank.")

        if self.due_at.tzinfo is None or self.due_at.utcoffset() is None:
            raise ValueError("Due time must include a timezone.")

        seen: set[tuple[str, str]] = set()

        for line in self.lines:
            if not line.source_bin_id.strip() or not line.batch_id.strip():
                raise ValueError("Line identifiers cannot be blank.")

            key = (line.source_bin_id, line.batch_id)

            if key in seen:
                raise ValueError(
                    "Duplicate source-bin and batch line."
                )

            seen.add(key)

        return self