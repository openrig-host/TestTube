"""Policy helpers and known-failure expiration checks."""

from __future__ import annotations

from datetime import date, datetime, timezone

from testtube.contracts import load_policy
from testtube.models import KnownFailureRule, Policy

__all__ = ["load_policy", "find_active_known_failure"]


def _is_expired(expires: str, today: date) -> bool:
    if not expires:
        return False
    try:
        expiry_date = datetime.strptime(expires, "%Y-%m-%d").date()
    except ValueError:
        return True
    return today > expiry_date


def find_active_known_failure(
    policy: Policy,
    test_id: str,
    today: date | None = None,
) -> KnownFailureRule | None:
    """Return a non-expired known-failure rule matching test_id, if present."""
    current = today or datetime.now(timezone.utc).date()
    for rule in policy.known_failures:
        if rule.test_id == test_id and not _is_expired(rule.expires, current):
            return rule
    return None
