from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


CountScopeKind = Literal[
    "SKU",
    "BIN",
    "ZONE",
    "ALL_SKUS",
    "ALL_BINS",
    "ALL_ZONES",
]


class CountScopeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope_kind: CountScopeKind
    target_id: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def validate_scope(self):
        individual_scopes = {"SKU", "BIN", "ZONE"}

        if self.scope_kind in individual_scopes:
            if self.target_id is None or not self.target_id.strip():
                raise ValueError(
                    "An individual scope requires a target ID."
                )
        elif self.target_id is not None:
            raise ValueError(
                "An all-target scope must not include a target ID."
            )

        return self