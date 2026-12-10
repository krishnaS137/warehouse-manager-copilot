from pydantic import BaseModel, ConfigDict, Field


class ChatMessageRequest(BaseModel):
    """A manager's chat message."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=4000)


class RejectPreviewRequest(BaseModel):
    """
    The client must identify the preview content it displayed.

    This is not an authentication mechanism.
    """

    model_config = ConfigDict(extra="forbid")

    expected_payload_hash: str = Field(
        pattern=r"^[0-9a-f]{64}$"
    )