"""Wire models for login, first-run setup and user management.

Field validators delegate to :mod:`search.validation`.
"""

from __future__ import annotations

from typing import Annotated, TYPE_CHECKING

from pydantic import AfterValidator, BeforeValidator, BaseModel, Field, field_validator

from search.validation import (
    validate_display_name,
    validate_email,
    validate_password,
    validate_role,
    validate_username,
)

if TYPE_CHECKING:
    from appdb.users import User

_Username = Annotated[str, AfterValidator(validate_username)]
_Password = Annotated[str, AfterValidator(validate_password)]
# Login checks only that something was sent: the creation minimum is newer than
# some existing accounts' passwords.
_LoginPassword = Annotated[str, Field(min_length=1)]
_Role = Annotated[str, AfterValidator(validate_role)]
_DisplayName = Annotated[str | None, AfterValidator(validate_display_name)]


def _blank_to_none(value: object) -> object:
    return None if isinstance(value, str) and not value.strip() else value


# A blank email on a new account counts as absent.
_Email = Annotated[
    str | None, BeforeValidator(_blank_to_none), AfterValidator(validate_email)
]


def _validate_optional_role(value: str | None) -> str | None:
    return None if value is None else validate_role(value)


def _validate_optional_password(value: str | None) -> str | None:
    return None if value is None else validate_password(value)


def _validate_clearable_email(value: str | None) -> str | None:
    if value is not None and not value.strip():
        return ""
    return validate_email(value)


_OptionalRole = Annotated[str | None, AfterValidator(_validate_optional_role)]
_OptionalPassword = Annotated[str | None, AfterValidator(_validate_optional_password)]
# In an update ``null`` leaves the email as it is, so a blank string clears it.
_ClearableEmail = Annotated[str | None, AfterValidator(_validate_clearable_email)]


class LoginRequest(BaseModel):
    """Body for ``POST /api/auth/login``.

    ``remember`` selects the session lifetime: seven days, else eight hours.
    """

    username: _Username
    password: _LoginPassword
    remember: bool = False


class SetupRequest(BaseModel):
    """Body for ``POST /api/setup`` — the setup token plus the first admin."""

    token: str
    username: _Username
    password: _Password
    display_name: _DisplayName = None
    email: _Email = None


class CreateUserRequest(BaseModel):
    """Body for ``POST /api/users`` — a new account created by an admin."""

    username: _Username
    password: _Password
    role: _Role
    display_name: _DisplayName = None
    email: _Email = None


class UpdateUserRequest(BaseModel):
    """Body for ``PATCH /api/users/{id}`` — a partial account update.

    Every field is optional; only those present are applied. ``email: ""``
    clears the email. ``status`` accepts ``active`` or ``suspended``;
    ``password`` triggers a reset, and ``revoke_api_keys`` makes that reset
    also revoke the user's API keys (it has no effect without a ``password``).
    """

    display_name: _DisplayName = None
    email: _ClearableEmail = None
    role: _OptionalRole = None
    status: str | None = None
    password: _OptionalPassword = None
    revoke_api_keys: bool = False

    @field_validator("revoke_api_keys", mode="before")
    @classmethod
    def _null_means_false(cls, value: object) -> object:
        """Read an explicit ``null`` as ``False``."""
        return False if value is None else value

    @field_validator("status")
    @classmethod
    def _check_status(cls, value: str | None) -> str | None:
        """Reject a status outside active/suspended when one is supplied."""
        if value is not None and value not in ("active", "suspended"):
            raise ValueError("status must be 'active' or 'suspended'")
        return value


class UpdateOwnAccountRequest(BaseModel):
    """Body for ``PATCH /api/auth/me`` — the caller's own profile.

    Only the fields present are applied; ``email: ""`` clears the email.
    """

    display_name: _DisplayName = None
    email: _ClearableEmail = None


class ChangeOwnPasswordRequest(BaseModel):
    """Body for ``POST /api/auth/me/password``.

    ``current_password`` has no minimum, like a login: the creation minimum is
    newer than some existing accounts' passwords.
    """

    current_password: _LoginPassword
    new_password: _Password


class UserResponse(BaseModel):
    """A user as returned to the browser — never carries the password hash."""

    id: int
    username: str
    display_name: str | None
    email: str | None
    role: str
    status: str
    created_at: str
    last_login_at: str | None


class UserEnvelope(BaseModel):
    """The ``{"user": User}`` envelope for single-user responses."""

    user: UserResponse


class UserListResponse(BaseModel):
    """The ``{"users": [User, ...]}`` envelope for ``GET /api/users``."""

    users: list[UserResponse]


class SsoStatus(BaseModel):
    """Whether sign-in is delegated to Cloudflare Access, and where to sign out."""

    enabled: bool
    # camelCase on the wire, as the web client reads it.
    logoutUrl: str | None = None  # noqa: N815


class SetupStatusResponse(BaseModel):
    """Response body for ``GET /api/setup/status``."""

    needed: bool
    sso: SsoStatus = SsoStatus(enabled=False)


def to_user_response(user: User) -> UserResponse:
    """Convert an :class:`appdb.users.User` to its public wire shape.

    Drops ``password_hash``, ``updated_at`` and ``password_changed_at``.
    """
    return UserResponse(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        email=user.email,
        role=user.role,
        status=user.status,
        created_at=user.created_at,
        last_login_at=user.last_login_at,
    )
