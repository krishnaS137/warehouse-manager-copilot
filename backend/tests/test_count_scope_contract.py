import pytest
from pydantic import ValidationError

from app.domain.count_scope import CountScopeRequest


def test_all_skus_needs_no_target_id() -> None:
    request = CountScopeRequest(scope_kind="ALL_SKUS")

    assert request.target_id is None


def test_individual_zone_requires_target_id() -> None:
    with pytest.raises(ValidationError):
        CountScopeRequest(scope_kind="ZONE")