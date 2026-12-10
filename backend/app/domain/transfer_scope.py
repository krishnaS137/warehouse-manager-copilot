from dataclasses import dataclass


@dataclass(frozen=True)
class TransferLocation:
    warehouse_id: str
    bin_id: str | None = None


def validate_transfer_scope(
    *,
    source: TransferLocation,
    destination: TransferLocation,
    is_perishable: bool,
) -> None:
    """
    Validate only the approved warehouse/location boundary.

    WH-01 locations require a bin ID. WH-02 is aggregate-only and
    therefore must not have a bin ID.
    """
    if not isinstance(is_perishable, bool):
        raise ValueError("is_perishable must be a boolean.")

    for location in (source, destination):
        if location.warehouse_id not in {"WH-01", "WH-02"}:
            raise ValueError("Warehouse is outside the managed scope.")

        if location.warehouse_id == "WH-01":
            if not location.bin_id or not location.bin_id.strip():
                raise ValueError("WH-01 locations require a bin ID.")

        if location.warehouse_id == "WH-02":
            if location.bin_id is not None:
                raise ValueError("WH-02 is aggregate-only.")

    if source == destination:
        raise ValueError("Source and destination must be different.")

    if (
        source.warehouse_id == "WH-02"
        and destination.warehouse_id == "WH-02"
    ):
        raise ValueError("General WH-02 management is out of scope.")

    if (
        source.warehouse_id == "WH-02"
        and destination.warehouse_id == "WH-01"
        and is_perishable
    ):
        raise ValueError(
            "Perishable transfers from WH-02 to WH-01 are blocked."
        )