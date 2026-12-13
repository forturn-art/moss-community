"""FastAPI adapter for the public password admission contract."""

import sqlite3
from pathlib import Path

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from .login import LoginStep, for_database


class LoginVerificationFields(BaseModel):
    challenge_id: str | None = Field(default=None, max_length=64)
    challenge_answer: str | None = Field(default=None, max_length=16)


def protected_login(request: Request, body, identity_db, authenticate):
    """Admit one password check before calling the existing authentication handler."""
    try:
        gate = for_database(str(Path(identity_db).with_name('web-login-protection.sqlite3')))
        source = request.client.host if request.client else ''
        return gate.verify(body.username, source, body.challenge_id, body.challenge_answer,
                           lambda: authenticate(body),
                           lambda error: isinstance(error, HTTPException) and error.status_code == 401)
    except LoginStep as step:
        headers = {'Cache-Control': 'no-store'}
        if step.status == 429:
            headers['Retry-After'] = str(step.detail['retry_after'])
        raise HTTPException(step.status, step.detail, headers=headers) from None
    except (OSError, sqlite3.Error, ValueError):
        raise HTTPException(503, '登录验证暂不可用，请稍后重试。', headers={'Cache-Control': 'no-store'}) from None
