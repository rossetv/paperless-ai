"""The account-management ``/api`` router: setup, login/logout, and users.

- ``GET  /api/setup/status``  — public; is first-run setup still needed?
- ``POST /api/setup``         — setup-token gated; create the first admin.
- ``POST /api/auth/login``    — public; username/password → session cookie.
- ``POST /api/auth/logout``   — session; destroy the current session.
- ``GET  /api/auth/me``       — session; the current user.
- ``PATCH /api/auth/me``      — session cookie; edit one's own profile.
- ``POST /api/auth/me/password`` — session cookie; change one's own password.
- ``GET  /api/users``         — admin; list users.
- ``POST /api/users``         — admin; create a user.
- ``PATCH  /api/users/{id}``  — admin; partial update.
- ``DELETE /api/users/{id}``  — admin; delete a user.
- ``GET  /api/stats/public``  — public; minimal splash counts.

Every handler but login and the password change is a plain ``def`` (not
``async def``): the bodies call blocking SQLite and argon2id hashing, so FastAPI
runs them in the threadpool, off the event loop. Those two are ``async def`` so
a request waiting for a password-check slot holds no threadpool worker; their
blocking steps are handed to the threadpool once it has a slot.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Annotated, TypeVar, cast

import structlog
from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from appdb import users as user_store
from appdb.connection import transaction
from appdb.passwords import hash_password, verify_password
from common.config import current_settings
from appdb.users import Role, User, UsernameTakenError, UserStatus
from search.accounts import (
    GuardError,
    apply_guarded_delete,
    apply_guarded_update,
    change_own_password,
)
from search.appstate import AppState, get_app_state
from search.auth import SESSION_COOKIE_NAME
from search.cookies import clear_session_cookie, set_session_cookie
from search.deps import (
    Caller,
    get_app_db,
    access_email,
    require_admin,
    resolve_caller,
)
from search.login_throttle import AttemptKey, build_attempt_key, get_login_throttle
from search.passwords_login import authenticate
from search.sessions import (
    SESSION_TTL_SECONDS,
    CurrentUser,
    begin_session,
    cookie_ttl_seconds,
    end_session,
)
from search.setup import SetupState, is_setup_needed, verify_setup_token
from search.wire import (
    CreateUserRequest,
    LoginRequest,
    PublicStatsResponse,
    SetupRequest,
    SetupStatusResponse,
    SsoStatus,
    UpdateUserRequest,
    UserEnvelope,
    UserListResponse,
    to_user_response,
)
from search.wire.accounts import ChangeOwnPasswordRequest, UpdateOwnAccountRequest
from store import StoreError

if TYPE_CHECKING:
    from common.config import Settings
    from store.reader import StoreReader

log = structlog.get_logger(__name__)

_T = TypeVar("_T")

# The app database stores ids as SQLite INTEGER; one outside this range can name no row.
_MIN_ROW_ID = -(2**63)
_MAX_ROW_ID = 2**63 - 1

# Each password check holds about 64 MiB (appdb.passwords), so a burst of
# sign-ins is refused rather than queued without bound.
_MAX_CONCURRENT_PASSWORD_CHECKS = 8
_password_checks = threading.BoundedSemaphore(_MAX_CONCURRENT_PASSWORD_CHECKS)
# One more slot, kept for an address that has signed in as the user before, so
# sign-ins from elsewhere filling every slot do not turn the owner away.
_known_password_check = threading.BoundedSemaphore(1)
# How long a sign-in waits for a free slot before it is refused, so a short
# burst does not turn the owner away.
_PASSWORD_CHECK_WAIT_SECONDS = 2.0
# Slots are released from threadpool workers, so a waiting sign-in polls the
# thread semaphore from the event loop instead of awaiting an asyncio one.
_PASSWORD_CHECK_POLL_SECONDS = 0.05


def _remember_ttl(app_db_path: str, startup: Settings) -> int:
    """The live ``SEARCH_SESSION_TTL``, or the startup value if settings can't load."""
    try:
        return current_settings(app_db_path).SEARCH_SESSION_TTL
    except Exception:
        log.warning("session_ttl_settings_unavailable", exc_info=True)
        return startup.SEARCH_SESSION_TTL


def _require_signed_in_user(caller: Caller = Depends(resolve_caller)) -> CurrentUser:
    """The caller's user when signed in with the session cookie; 403 for an API key.

    An API key is a credential handed to tools, so it must not be able to take
    over the account that issued it.
    """
    if caller.api_key_id is not None:
        raise HTTPException(
            status_code=403, detail="Sign in to the web app to change your account."
        )
    return caller.user


def build_account_router(settings: Settings, store_reader: StoreReader) -> APIRouter:
    """Build the account ``/api`` router.

    The "keep me signed in" cookie reads ``SEARCH_SESSION_TTL`` from the live
    settings on each login, so a Settings save applies without a restart.
    *settings* supplies the lifetime if the live settings cannot be loaded;
    *store_reader* backs ``GET /api/stats/public``.
    """
    router = APIRouter()
    issuer = settings.SEARCH_CF_ACCESS_ISSUER or None
    sso = issuer is not None
    sso_status = SsoStatus(
        enabled=sso,
        logoutUrl=f"{issuer.rstrip('/')}/cdn-cgi/access/logout" if issuer else None,
    )

    @router.get("/api/setup/status")
    def setup_status(
        app_db: sqlite3.Connection = Depends(get_app_db),
    ) -> SetupStatusResponse:
        """Report whether setup is still required and how sign-in works (public)."""
        return SetupStatusResponse(needed=is_setup_needed(app_db), sso=sso_status)

    @router.post("/api/setup", status_code=201)
    def setup(
        body: SetupRequest,
        request: Request,
        response: Response,
        app_db: sqlite3.Connection = Depends(get_app_db),
        state: AppState = Depends(get_app_state),
    ) -> UserEnvelope:
        """Create the first admin, gated by the setup token, and sign them in.

        Raises 409 once any user exists, 403 on a bad setup token or when
        sign-in goes through Cloudflare Access.
        """
        if sso:
            raise HTTPException(
                status_code=403,
                detail=(
                    "Sign-in goes through Cloudflare Access; the first user must "
                    "be created with single sign-on switched off."
                ),
            )
        return _setup(body, request, response, app_db, state.setup_state)

    @router.post("/api/auth/login")
    async def login(
        body: LoginRequest,
        request: Request,
        response: Response,
        app_db: sqlite3.Connection = Depends(get_app_db),
        state: AppState = Depends(get_app_state),
    ) -> UserEnvelope:
        """Verify credentials and set the session cookie.

        401 on bad credentials; 403 when the account is suspended; 429 when
        the (client address, username) pair, the username alone or the client
        address has too many recent failures, or too many sign-ins are being
        checked at once. 404 when sign-in goes through Cloudflare Access.
        """
        if sso:
            raise HTTPException(status_code=404, detail="Not found")
        return await _login(
            body,
            request,
            response,
            app_db,
            forwarded_allow_ips=settings.SEARCH_FORWARDED_ALLOW_IPS,
            app_db_path=state.app_db_path,
            startup=settings,
        )

    @router.post("/api/auth/logout", status_code=204)
    def logout(
        request: Request,
        response: Response,
        app_db: sqlite3.Connection = Depends(get_app_db),
    ) -> Response:
        """Destroy the current session and clear the cookie.

        Under Cloudflare Access there is no session to end: 204, and the web
        app goes on to the Access logout URL.
        """
        if sso:
            return Response(status_code=204)
        resolve_caller(request, app_db)
        end_session(app_db, request.cookies.get(SESSION_COOKIE_NAME))
        clear_session_cookie(response)
        return Response(status_code=204)

    @router.get("/api/auth/me", response_model=UserEnvelope)
    def auth_me(
        request: Request,
        app_db: sqlite3.Connection = Depends(get_app_db),
    ) -> UserEnvelope | JSONResponse:
        """Return the current user (401 when unauthenticated).

        Under Cloudflare Access a valid token that matches no single active
        user gets 401 ``sso_not_set_up``, or ``sso_no_users`` when no user
        exists at all, so the web app can say what to do.
        """
        try:
            caller = resolve_caller(request, app_db)
        except HTTPException as exc:
            if not sso or exc.status_code != 401 or access_email(request) is None:
                raise
            error = "sso_no_users" if is_setup_needed(app_db) else "sso_not_set_up"
            return JSONResponse(status_code=401, content={"error": error})
        return _auth_me(caller.user, app_db)

    @router.patch("/api/auth/me")
    def update_own_account(
        body: UpdateOwnAccountRequest,
        app_db: sqlite3.Connection = Depends(get_app_db),
        user: CurrentUser = Depends(_require_signed_in_user),
    ) -> UserEnvelope:
        """Change the caller's own display name or email (any role).

        403 for an API key, or for an email change under Cloudflare Access;
        409 when the email belongs to another user; 401 when signed out.
        """
        return _update_own_account(body, user, app_db, sso=sso)

    @router.post("/api/auth/me/password", status_code=204)
    async def change_password(
        body: ChangeOwnPasswordRequest,
        request: Request,
        app_db: sqlite3.Connection = Depends(get_app_db),
        user: CurrentUser = Depends(_require_signed_in_user),
    ) -> Response:
        """Change the caller's own password, given the current one (any role).

        Ends every other session of the user. 400 on a wrong current password;
        429 under the same limits as a login; 409 when the password changed
        while the request ran; 403 for an API key; 401 when signed out.
        """
        await _change_own_password(
            body,
            request,
            app_db,
            user,
            forwarded_allow_ips=settings.SEARCH_FORWARDED_ALLOW_IPS,
        )
        return Response(status_code=204)

    @router.get("/api/stats/public")
    def stats_public() -> PublicStatsResponse:
        """Return the minimal splash counts (public)."""
        return _stats_public(store_reader)

    @router.get("/api/users")
    def list_users(
        app_db: sqlite3.Connection = Depends(get_app_db),
        _admin: CurrentUser = Depends(require_admin),
    ) -> UserListResponse:
        """List every user (admin only)."""
        users = user_store.list_all(app_db)
        return UserListResponse(users=[to_user_response(u) for u in users])

    @router.post("/api/users", status_code=201)
    def create_user(
        body: CreateUserRequest,
        app_db: sqlite3.Connection = Depends(get_app_db),
        _admin: CurrentUser = Depends(require_admin),
    ) -> UserEnvelope:
        """Create a user (admin only). 409 when the username is taken."""
        return _create_user(body, app_db, sso=sso)

    @router.patch("/api/users/{user_id}")
    def update_user(
        user_id: Annotated[int, Path(ge=_MIN_ROW_ID, le=_MAX_ROW_ID)],
        body: UpdateUserRequest,
        request: Request,
        app_db: sqlite3.Connection = Depends(get_app_db),
        admin: CurrentUser = Depends(require_admin),
    ) -> UserEnvelope:
        """Partially update a user (admin only).

        A password reset ends the user's sessions, all but the caller's own
        when admins reset their own password. 404 when the user is unknown; 409
        when a guard rejects the change.
        """
        return _update_user(
            user_id,
            body,
            admin,
            app_db,
            actor_session_token=request.cookies.get(SESSION_COOKIE_NAME),
            sso=sso,
        )

    @router.delete("/api/users/{user_id}", status_code=204)
    def delete_user(
        user_id: Annotated[int, Path(ge=_MIN_ROW_ID, le=_MAX_ROW_ID)],
        app_db: sqlite3.Connection = Depends(get_app_db),
        admin: CurrentUser = Depends(require_admin),
    ) -> Response:
        """Delete a user (admin only).

        404 when the user is unknown; 409 when a guard rejects the deletion.
        """
        return _delete_user(user_id, admin, app_db)

    return router


def _setup(
    body: SetupRequest,
    request: Request,
    response: Response,
    app_db: sqlite3.Connection,
    setup_state: SetupState,
) -> UserEnvelope:
    """Check the setup token, create the first admin and sign them in.

    The session and cookie are those of a login without "keep me signed in".

    Two concurrent setups can both pass ``is_setup_needed``; the race is closed
    by ``create_initial_admin``, a single ``INSERT … SELECT … WHERE NOT EXISTS``
    that SQLite runs atomically, so the loser inserts nothing and gets ``None``.
    """
    # Cheap pre-check so every request after setup skips the INSERT.
    if not is_setup_needed(app_db):
        raise HTTPException(status_code=409, detail="Setup has already been completed.")
    if not verify_setup_token(setup_state, body.token):
        log.warning("search.setup_rejected")
        raise HTTPException(status_code=403, detail="Invalid setup token.")

    user = user_store.create_initial_admin(
        app_db,
        username=body.username,
        password_hash=hash_password(body.password),
        display_name=body.display_name,
        email=body.email,
    )
    if user is None:
        raise HTTPException(status_code=409, detail="Setup has already been completed.")

    # Setup is complete: drop the token so it can never be reused.
    setup_state.token = None
    log.info("search.setup_completed", user_id=user.id)
    issued = begin_session(
        app_db,
        user_id=user.id,
        ttl_seconds=SESSION_TTL_SECONDS,
        user_agent=request.headers.get("user-agent"),
        ip=request.client.host if request.client else None,
    )
    set_session_cookie(
        response,
        token=issued.token,
        max_age=SESSION_TTL_SECONDS,
        secure=request.url.scheme == "https",
    )
    user_store.record_login(app_db, user.id)
    return UserEnvelope(user=to_user_response(user))


async def _take_password_check_slot(
    *, known: bool
) -> threading.BoundedSemaphore | None:
    """Take a password-check slot, waiting up to the limit on the event loop.

    A *known* caller may also take the kept slot. Returns the semaphore to
    release, or ``None`` when no slot freed in time.
    """
    deadline = time.monotonic() + _PASSWORD_CHECK_WAIT_SECONDS
    while True:
        if _password_checks.acquire(blocking=False):
            return _password_checks
        if known and _known_password_check.acquire(blocking=False):
            return _known_password_check
        if time.monotonic() >= deadline:
            return None
        await asyncio.sleep(_PASSWORD_CHECK_POLL_SECONDS)


async def _throttled_password_check(
    attempt_key: AttemptKey, check: Callable[[], _T | None], *, username: str
) -> _T | None:
    """Run *check*, a password check, under the login throttle and check slots.

    The throttle (see :mod:`search.login_throttle`) denies with 429 before any
    argon2 work, as does a full set of password-check slots that stays full for
    a short wait. The wait runs on the event loop; *check* runs in the
    threadpool. A ``None`` result counts as a failure. Any other result is a
    correct password and clears the key's failure history, so a user is never
    throttled by their own past typos, even when the account turns out to be
    suspended. An error counts as neither.
    """
    throttle = get_login_throttle()
    if not throttle.begin_attempt(attempt_key):
        # Generic message, no account hints.
        log.warning("search.login_throttled", username=username)
        raise HTTPException(
            status_code=429,
            detail="Too many failed login attempts. Try again later.",
            headers={"Retry-After": str(throttle.retry_after_seconds(attempt_key))},
        )

    try:
        slot = await _take_password_check_slot(
            known=throttle.has_signed_in(attempt_key)
        )
        if slot is None:
            log.warning("search.login_busy")
            raise HTTPException(
                status_code=429,
                detail="Too many sign-ins at once. Try again.",
                headers={"Retry-After": "1"},
            )
        try:
            result = await run_in_threadpool(check)
        finally:
            slot.release()
    except BaseException:
        throttle.abandon_attempt(attempt_key)
        raise
    if result is None:
        throttle.record_failure(attempt_key)
    else:
        throttle.record_success(attempt_key)
    return result


async def _login(
    body: LoginRequest,
    request: Request,
    response: Response,
    app_db: sqlite3.Connection,
    *,
    forwarded_allow_ips: str,
    app_db_path: str,
    startup: Settings,
) -> UserEnvelope:
    """Throttle, authenticate, open a session, and set the cookie.

    The session runs in the threadpool.
    """
    client_ip = request.client.host if request.client else None
    attempt_key = build_attempt_key(
        client_ip=client_ip,
        username=body.username,
        forwarded_allow_ips=forwarded_allow_ips,
    )
    user = await _throttled_password_check(
        attempt_key,
        partial(authenticate, app_db, body.username, body.password),
        username=body.username,
    )
    if user is None:
        # Wrong username or password — one message for both, so the response
        # does not reveal whether the username exists.
        log.warning("search.login_rejected", username=body.username)
        raise HTTPException(status_code=401, detail="Invalid username or password.")
    return await run_in_threadpool(
        _open_session, body, request, response, app_db, user, app_db_path, startup
    )


def _open_session(
    body: LoginRequest,
    request: Request,
    response: Response,
    app_db: sqlite3.Connection,
    user: User,
    app_db_path: str,
    startup: Settings,
) -> UserEnvelope:
    """Open a session for the checked *user* and set the cookie.

    The session is opened in one transaction with a re-read of the user, so a
    password change or suspension that lands after the check (and deletes the
    user's sessions) is never followed by a session from the old password.
    """
    # Only read when "remember" is set, so a plain login loads no settings.
    remember_ttl_seconds = _remember_ttl(app_db_path, startup) if body.remember else 0
    ttl = cookie_ttl_seconds(
        remember=body.remember, remember_ttl_seconds=remember_ttl_seconds
    )
    with transaction(app_db):
        current = user_store.get_by_id(app_db, user.id)
        if current is None or current.password_changed_at != user.password_changed_at:
            log.warning("search.login_rejected", username=body.username)
            raise HTTPException(status_code=401, detail="Invalid username or password.")
        if current.status != "active":
            log.warning("search.login_suspended", username=body.username)
            raise HTTPException(status_code=403, detail="This account is suspended.")
        issued = begin_session(
            app_db,
            user_id=user.id,
            ttl_seconds=ttl,
            user_agent=request.headers.get("user-agent"),
            # uvicorn runs with proxy_headers=True, so this is the client IP from
            # the trusted X-Forwarded-For header, not the reverse proxy's.
            ip=request.client.host if request.client else None,
        )
    set_session_cookie(
        response,
        token=issued.token,
        max_age=ttl,
        secure=request.url.scheme == "https",
    )
    user_store.record_login(app_db, user.id)
    log.info("search.login_ok", user_id=user.id)
    return UserEnvelope(user=to_user_response(user))


def _auth_me(user: CurrentUser, app_db: sqlite3.Connection) -> UserEnvelope:
    """Re-read the full user row; ``get_current_user`` yields only the slim one."""
    row = user_store.get_by_id(app_db, user.id)
    if row is None:
        # The session resolved a moment ago but the row is gone — treat it
        # as unauthenticated rather than 500.
        raise HTTPException(status_code=401, detail="Not authenticated")
    return UserEnvelope(user=to_user_response(row))


def _refuse_taken_email(
    app_db: sqlite3.Connection, email: str | None, *, excluding_id: int | None = None
) -> None:
    """409 when *email* already belongs to another user, whatever its case."""
    if email and user_store.email_in_use(app_db, email, excluding_id=excluding_id):
        raise HTTPException(
            status_code=409, detail="That email belongs to another user."
        )


# Sign-in matches emails ASCII-only; str.lower() would also fold the Kelvin sign to "k".
_ASCII_LOWER = {c: c + 32 for c in range(ord("A"), ord("Z") + 1)}


def _ascii_lower(email: str) -> str:
    return email.strip().translate(_ASCII_LOWER)


def _refuse_own_email_change(
    app_db: sqlite3.Connection, user_id: int, email: str | None
) -> None:
    """403 when *email* would change the user's own address (``""`` clears it).

    Under Cloudflare Access the address is how the user is recognised.
    """
    if email is None:
        return
    row = user_store.get_by_id(app_db, user_id)
    current = (row.email or "") if row is not None else ""
    if _ascii_lower(email) != _ascii_lower(current):
        raise HTTPException(
            status_code=403,
            detail="Your email is managed by Cloudflare Access sign-in and cannot be changed here.",
        )


def _update_own_account(
    body: UpdateOwnAccountRequest,
    user: CurrentUser,
    app_db: sqlite3.Connection,
    *,
    sso: bool,
) -> UserEnvelope:
    """Apply the caller's profile change; 401 if their row has gone."""
    if sso:
        _refuse_own_email_change(app_db, user.id, body.email)
        _refuse_taken_email(app_db, body.email, excluding_id=user.id)
    updated = user_store.update(
        app_db,
        user.id,
        display_name=body.display_name,
        email=body.email or None,
        clear_email=body.email == "",
    )
    if updated is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    log.info("search.own_account_updated", user_id=user.id)
    return UserEnvelope(user=to_user_response(updated))


def _check_own_password(
    app_db: sqlite3.Connection, user_id: int, current: str, new: str
) -> tuple[str | None, str] | None:
    """Check *current* against the user's password and hash *new*.

    Returns the ``password_changed_at`` the check saw and the new hash, or
    ``None`` when *current* is wrong. Both argon2 steps run here, inside one
    password-check slot.
    """
    row = user_store.get_by_id(app_db, user_id)
    if row is None or not verify_password(current, row.password_hash):
        return None
    return row.password_changed_at, hash_password(new)


async def _change_own_password(
    body: ChangeOwnPasswordRequest,
    request: Request,
    app_db: sqlite3.Connection,
    user: CurrentUser,
    *,
    forwarded_allow_ips: str,
) -> None:
    """Check the current password under the login throttle, then store the new one.

    Wrong guesses count toward the same limits as failed logins for the
    username, so a stolen session cannot be used to guess the password.
    """
    attempt_key = build_attempt_key(
        client_ip=request.client.host if request.client else None,
        username=user.username,
        forwarded_allow_ips=forwarded_allow_ips,
    )
    checked = await _throttled_password_check(
        attempt_key,
        partial(
            _check_own_password,
            app_db,
            user.id,
            body.current_password,
            body.new_password,
        ),
        username=user.username,
    )
    if checked is None:
        log.warning("search.password_change_rejected", user_id=user.id)
        # Not 401: the caller is still signed in.
        raise HTTPException(status_code=400, detail="Current password is incorrect.")
    checked_password_changed_at, new_hash = checked
    changed = await run_in_threadpool(
        partial(
            change_own_password,
            app_db,
            user_id=user.id,
            checked_password_changed_at=checked_password_changed_at,
            password_hash=new_hash,
            session_token=request.cookies.get(SESSION_COOKIE_NAME),
        )
    )
    if changed is None:
        raise HTTPException(
            status_code=409,
            detail="Your password was changed elsewhere. Sign in again.",
        )
    log.info("search.password_changed", user_id=user.id)


def _stats_public(store_reader: StoreReader) -> PublicStatsResponse:
    """Return the splash counts; a store failure gives zeroes, not a 500."""
    try:
        stats = store_reader.get_stats()
        return PublicStatsResponse(
            document_count=stats.document_count,
            chunk_count=stats.chunk_count,
        )
    except StoreError:
        log.info("search.stats_public_unavailable")
        return PublicStatsResponse(document_count=0, chunk_count=0)


def _create_user(
    body: CreateUserRequest, app_db: sqlite3.Connection, *, sso: bool
) -> UserEnvelope:
    """Hash the password and insert the user; 409 when the username is taken.

    Under Cloudflare Access an email another user has is refused too, since
    sign-in matches on it.
    """
    if sso:
        _refuse_taken_email(app_db, body.email)
    try:
        user = user_store.create(
            app_db,
            username=body.username,
            password_hash=hash_password(body.password),
            # The wire model's `validate_role` field validator has already
            # rejected anything outside the Role enum, so this cast is safe.
            role=cast(Role, body.role),
            display_name=body.display_name,
            email=body.email,
        )
    except UsernameTakenError as exc:
        raise HTTPException(
            status_code=409, detail="That username is already taken."
        ) from exc
    log.info("search.user_created", user_id=user.id)
    return UserEnvelope(user=to_user_response(user))


def _update_user(
    user_id: int,
    body: UpdateUserRequest,
    actor: CurrentUser,
    app_db: sqlite3.Connection,
    *,
    actor_session_token: str | None,
    sso: bool,
) -> UserEnvelope:
    """404 on an unknown user, else apply the guarded atomic update.

    The existence check sits outside the guard's transaction on purpose: it only
    decides 404-vs-proceed.
    """
    if user_store.get_by_id(app_db, user_id) is None:
        raise HTTPException(status_code=404, detail="User not found.")

    if sso and user_id == actor.id:
        _refuse_own_email_change(app_db, actor.id, body.email)
    if sso:
        _refuse_taken_email(app_db, body.email, excluding_id=user_id)
    password_hash = hash_password(body.password) if body.password is not None else None
    # `validate_role` and `validate_status` on the wire model have already
    # rejected anything outside the Role / UserStatus enums; the casts narrow
    # the validated `str | None` fields to the literal types appdb expects.
    try:
        updated = apply_guarded_update(
            app_db,
            target_id=user_id,
            actor_id=actor.id,
            display_name=body.display_name,
            email=body.email or None,
            clear_email=body.email == "",
            role=cast("Role | None", body.role),
            status=cast("UserStatus | None", body.status),
            password_hash=password_hash,
            actor_session_token=actor_session_token,
            revoke_api_keys=body.revoke_api_keys,
        )
    except GuardError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    log.info("search.user_updated", user_id=user_id)
    return UserEnvelope(user=to_user_response(updated))


def _delete_user(
    user_id: int, actor: CurrentUser, app_db: sqlite3.Connection
) -> Response:
    """404 on an unknown user, else apply the guarded atomic delete."""
    if user_store.get_by_id(app_db, user_id) is None:
        raise HTTPException(status_code=404, detail="User not found.")

    # The sessions foreign key cascades, so this also revokes their sessions.
    try:
        apply_guarded_delete(app_db, target_id=user_id, actor_id=actor.id)
    except GuardError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    log.info("search.user_deleted", user_id=user_id)
    return Response(status_code=204)
