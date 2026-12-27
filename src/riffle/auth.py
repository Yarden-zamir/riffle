from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

import httpx
from fastapi import HTTPException, Request
from pydantic import BaseModel, Field, ValidationError

from riffle import store
from riffle.models import AgentScope, utc_now

AGENT_TOKEN_PREFIX = "clg_"

# The level names of kitshn: view reads, use also changes data, control also manages access and imports.
type Level = Literal["view", "use", "control"]
_SCOPE_LEVELS: dict[AgentScope, Level] = {"read": "view", "write": "use"}


class GitHubUser(BaseModel):
    id: int = Field(strict=True, gt=0)
    login: str = Field(min_length=1, max_length=100)


@dataclass(frozen=True)
class Identity:
    """Who calls (`caller_id`), whose data they reach (`owner_id`) and what they may do there (`level`)."""

    caller_id: str
    owner_id: str
    login: str | None
    level: Level
    anonymous_owner: str | None = None
    agent_token_id: int | None = None

    @property
    def authenticated(self) -> bool:
        return self.login is not None


def anonymous_owner(token: str | None) -> str | None:
    if token is None:
        return None
    try:
        parsed = UUID(token)
        if parsed.version != 4 or str(parsed) != token.lower():
            raise ValueError
    except ValueError:
        raise HTTPException(401, "Invalid browser identity") from None
    return "anon:" + hashlib.sha256(str(parsed).encode("ascii")).hexdigest()


def hash_secret(value: str) -> str:
    """Hash a high-entropy agent token or device code for storage and lookup."""
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _has_session_cookie(request: Request) -> bool:
    # Proxy cookies can span numbered chunks.
    return any(
        name == "_riffle_oauth"
        or name.startswith("_riffle_oauth_")
        and name.removeprefix("_riffle_oauth_").isdecimal()
        for name in request.cookies
    )


def _bearer_agent_token(request: Request) -> str | None:
    """Return a riffle agent token. Other Authorization values grant nothing and stay ignored."""
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    value = value.strip()
    if scheme.lower() != "bearer" or not value.startswith(AGENT_TOKEN_PREFIX):
        return None
    return value


def _agent_caller(request: Request) -> Identity | None:
    token = _bearer_agent_token(request)
    if token is None:
        return None
    if "X-Anonymous-Token" in request.headers or _has_session_cookie(request):
        raise HTTPException(400, "Send an agent token or a browser identity, not both")
    agent = store.resolve_agent_token(hash_secret(token), utc_now()) if token.isascii() else None
    if agent is None:
        raise HTTPException(401, "The agent token is unknown, revoked, or expired. Run riffle auth login.")
    return Identity(
        caller_id=f"agent-token:{agent.id}",
        owner_id=agent.owner_id,
        login=agent.login,
        level=_SCOPE_LEVELS[agent.scope],
        agent_token_id=agent.id,
    )


def _github_user(request: Request) -> GitHubUser:
    """The GitHub user behind the session cookie, which oauth2-proxy and GitHub both confirm."""
    if not request.app.state.auth_enabled:
        raise HTTPException(401, "GitHub authentication is disabled")
    client: httpx.Client = request.app.state.auth_client
    try:
        response = client.get(
            f"{request.app.state.oauth2_proxy_url}/auth/auth",
            headers={"Cookie": request.headers.get("cookie", "")},
        )
        if response.status_code == 401:
            raise HTTPException(401, "GitHub session expired; sign in again")
        if response.status_code != 202:
            raise HTTPException(503, "Authentication service unavailable")
        token = response.headers.get("X-Auth-Request-Access-Token")
        if not token:
            raise HTTPException(503, "Authentication service did not provide an identity token")
        # The proxy still validates every cookie. Cache only the token's verified identity.
        cache = getattr(request.app.state, "github_identity_cache", None)
        if cache is None:
            cache = {}
            request.app.state.github_identity_cache = cache
        key = (id(client), hashlib.sha256(token.encode()).hexdigest())
        cached = cache.get(key)
        if request.url.path != "/me" and cached and cached[0] > time.monotonic():
            return cached[1]
        github = client.get(
            "https://api.github.com/user",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        if github.status_code == 401:
            raise HTTPException(401, "GitHub session expired; sign in again")
        if github.status_code != 200:
            raise HTTPException(503, "GitHub identity service unavailable")
        user = GitHubUser.model_validate(github.json())
        if len(cache) >= 256:
            cache.clear()
        cache[key] = (time.monotonic() + 60, user)
        return user
    except (httpx.HTTPError, ValidationError, ValueError):
        raise HTTPException(503, "Could not verify GitHub identity") from None


def _browser_caller(request: Request) -> Identity | None:
    anonymous = anonymous_owner(request.headers.get("X-Anonymous-Token"))
    # A rejected login never falls back to the anonymous owner.
    if _has_session_cookie(request):
        user = _github_user(request)
        owner = f"github:{user.id}"
        return Identity(caller_id=owner, owner_id=owner, login=user.login, level="control", anonymous_owner=anonymous)
    if anonymous is None:
        return None
    return Identity(caller_id=anonymous, owner_id=anonymous, login=None, level="control", anonymous_owner=anonymous)


def request_caller(request: Request) -> Identity:
    """The one place that decides who calls. A new kind of sign-in adds its own function here."""
    caller = _agent_caller(request) or _browser_caller(request)
    if caller is None:
        raise HTTPException(401, "A browser identity or GitHub session is required")
    expected = request.headers.get("X-Riffle-Owner")
    if expected is not None and expected != caller.owner_id:
        raise HTTPException(412, "The active account changed")
    # A browser can change its account between two requests. A token cannot, so it needs no owner header.
    if expected is None and caller.agent_token_id is None and request.url.path != "/me":
        raise HTTPException(412, "Resolve the account through /me before access")
    return caller


def request_identity(request: Request) -> Identity:
    caller = request_caller(request)
    if caller.level == "view" and request.method not in {"GET", "HEAD"}:
        raise HTTPException(403, "This agent token can only read. Run riffle auth login --write for write access.")
    return caller


def agent_identity(request: Request) -> Identity:
    """Identity for routes that act on the agent token of the request."""
    if _bearer_agent_token(request) is None:
        raise HTTPException(401, "An agent token is required")
    return request_caller(request)


def browser_identity(request: Request) -> Identity:
    """Identity for routes that only a browser may use, such as imports. Agent tokens get 403."""
    if _bearer_agent_token(request) is not None:
        raise HTTPException(403, "Agent tokens cannot use this route")
    return request_identity(request)


def github_browser_identity(request: Request) -> Identity:
    """Identity for agent approval and token management: a GitHub browser session, never a token."""
    identity = browser_identity(request)
    if not identity.authenticated:
        raise HTTPException(403, "Sign in with GitHub to manage agent access")
    return identity
