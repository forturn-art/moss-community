"""Own-account locale HTTP handlers with host-injected identity and storage."""
import sqlite3
from fastapi import Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, StrictStr
from ..localepreferencestore import PreferenceConflict


class LocalePreferenceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    locale: StrictStr | None
    expected_revision: StrictStr


def create_handlers(*, get_store, get_current_account):
    def get_locale(account: dict = Depends(get_current_account)):
        try:
            return get_store().get(account["tenant_id"], account["account_id"])
        except (sqlite3.Error, OSError):
            raise HTTPException(503, detail={"code": "locale_preference_unavailable"}) from None

    def put_locale(request: LocalePreferenceRequest, account: dict = Depends(get_current_account)):
        try:
            return get_store().put(account["tenant_id"], account["account_id"], request.locale,
                                   expected_revision=request.expected_revision)
        except PreferenceConflict as conflict:
            raise HTTPException(409, detail={"code": "locale_preference_revision_conflict", "current": conflict.current}) from None
        except ValueError as error:
            # Only bounded public validation codes; no database paths or SQL.
            raise HTTPException(422, detail={"code": str(error)}) from None
        except (sqlite3.Error, OSError):
            raise HTTPException(503, detail={"code": "locale_preference_unavailable"}) from None

    return {"get_locale": get_locale, "put_locale": put_locale}


def create_context_handler(*, get_context, get_current_account):
    def optional_account(authorization: str | None = Header(default=None)):
        # Only absent credentials are anonymous. Invalid/revoked credentials
        # retain the existing authenticated endpoint's 401 behavior.
        return None if authorization is None else get_current_account(authorization)

    def get_context_endpoint(request: Request, account: dict | None = Depends(optional_account)):
        if request.query_params:
            raise HTTPException(422, detail={"code": "locale_context_parameters_forbidden"})
        return get_context(account)

    return get_context_endpoint
