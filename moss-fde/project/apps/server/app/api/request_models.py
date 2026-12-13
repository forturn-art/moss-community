"""Requests used by the standalone FDE authentication service."""
from pydantic import BaseModel, StrictBool, StrictInt, Field


class LoginRequest(BaseModel):
    username: str
    password: str
    # None preserves legacy callers; False selects the finite short session.
    keep_login: StrictBool | None = None
    remember_days: StrictInt | None = Field(default=None, ge=1, le=30)


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str


class ProfileRequest(BaseModel):
    name: str = ""
    phone: str = ""
    email: str = ""
    phone_confirmed: bool = False
    email_confirmed: bool = False
