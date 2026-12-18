"""Request bodies. Every model forbids unknown fields and bounds every string."""
from __future__ import annotations

import re
import uuid
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
                       r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")


def _check_email(v: str) -> str:
    v = v.strip()
    if len(v) > 254 or not _EMAIL_RE.match(v):
        raise ValueError("not a valid e-mail address")
    return v.lower()


def _no_control_chars(v: str) -> str:
    v = " ".join(v.split())  # collapse whitespace, drops newlines/tabs
    if any(ord(c) < 32 or ord(c) == 127 for c in v):
        raise ValueError("contains control characters")
    if not v:
        raise ValueError("must not be blank")
    return v


Email = Annotated[str, StringConstraints(max_length=254), AfterValidator(_check_email)]
Name = Annotated[str, StringConstraints(min_length=1, max_length=120), AfterValidator(_no_control_chars)]
Password = Annotated[str, StringConstraints(min_length=1, max_length=256)]
AssignableRole = Literal["owner", "admin", "accountant"]
InviteRole = Literal["admin", "accountant", "client"]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_max_length=4000)


class SignupIn(_Body):
    email: Email
    password: Password
    full_name: Name
    firm_name: Name


class LoginIn(_Body):
    email: Annotated[str, StringConstraints(min_length=1, max_length=254)]
    password: Password


class SwitchFirmIn(_Body):
    firm_id: uuid.UUID


class AcceptInviteIn(_Body):
    full_name: Name | None = None
    password: Password | None = None


class InviteIn(_Body):
    email: Email
    role: InviteRole
    workspace_id: uuid.UUID | None = None


class MemberRoleIn(_Body):
    role: AssignableRole


class WorkspaceIn(_Body):
    name: Name


class AssignmentIn(_Body):
    user_id: uuid.UUID


class ChatSessionIn(_Body):
    title: Annotated[str, StringConstraints(max_length=120), AfterValidator(_no_control_chars)] | None = None


class ChatMessageIn(_Body):
    question: Annotated[str, StringConstraints(min_length=1, max_length=2000)] = Field(...)
    document_id: uuid.UUID | None = None
