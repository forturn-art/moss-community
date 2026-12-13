"""Pure tenant authorization expiry shared by authentication and directory consumers."""
from datetime import date, datetime, timedelta, timezone


def tenant_authorization_live(tenant: dict | None, current: datetime) -> bool:
    """Reject inactive or expired registered tenants on every authenticated request.

    Date-only tenant expiries retain the existing Beijing end-of-day convention;
    malformed non-empty values fail closed. An account without a live tenant record
    is not an authenticated principal; missing registry entries therefore fail closed.
    """
    if tenant is None:
        return False
    if not isinstance(tenant, dict) or tenant.get("status") != "active":
        return False
    raw = tenant.get("expires_at")
    if raw in (None, ""):
        return True
    value = str(raw).strip()
    try:
        if len(value) == 10:
            expiry_day = date.fromisoformat(value)
            bj_today = (current + timedelta(hours=8)).date()
            return expiry_day >= bj_today
        expiry = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        return expiry > current
    except (TypeError, ValueError, OverflowError):
        return False
