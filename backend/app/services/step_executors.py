"""
Step executors for different workflow step types
"""
import asyncio
import logging
import multiprocessing as mp
import re
import resource
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple

import httpx
from sqlalchemy import func, select
from sqlalchemy import text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


async def _resolve_effective_run_user(db, run):
    """Return the User whose permissions apply to a workflow run, or None.

    Engine items 6/9: a run triggered by an authenticated user carries
    ``custom_data["triggered_by_user_id"]``. For system triggers (schedule,
    webhook, API trigger) fall back to the workflow owner/creator so automation
    still runs with a real user's table permissions. Legacy runs with neither
    value return None (no per-user restriction).
    """
    if db is None or run is None:
        return None
    from sqlalchemy.orm import selectinload

    from app.models.auth import User
    from app.models.schemas import Workflow

    user_id = (run.custom_data or {}).get("triggered_by_user_id")
    if user_id is None and getattr(run, "workflow_id", None) is not None:
        wf = await db.get(Workflow, int(run.workflow_id))
        if wf is not None:
            user_id = wf.owner_user_id or wf.created_by
    if user_id is None:
        # Residual 4: fail closed. A run with no triggering user and no workflow
        # owner/creator cannot be checked, so deny instead of skipping checks.
        raise ValueError("Run has no triggering user or workflow owner for permission checks")
    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        raise ValueError("Invalid run context user id")
    user = (
        await db.execute(
            select(User).options(selectinload(User.groups)).where(User.id == user_id)
        )
    ).scalar_one_or_none()
    if user is None or getattr(user, "is_active", True) is False:
        raise ValueError("Run context user not found or inactive")
    return user


async def _get_run_context_user(db, input_data):
    """Return (run, user) for ``input_data["_workflow_run_id"]``.

    Direct executor calls without a run id (unit tests, standalone tools) return
    (None, None). Engine-executed steps always carry the run id.
    """
    if db is None:
        return None, None
    run_id = input_data.get("_workflow_run_id")
    if run_id is None:
        return None, None
    from app.models.schemas import WorkflowRun

    try:
        run_id = int(run_id)
    except (TypeError, ValueError):
        raise ValueError("Invalid workflow run id")
    run = await db.get(WorkflowRun, run_id)
    if run is None:
        raise ValueError(f"Workflow run {run_id} not found")
    return run, await _resolve_effective_run_user(db, run)


def _is_safe_url(url: str, allow_loopback: bool = False) -> bool:
    """Check if URL is safe (not private/loopback).

    C4 fix: DNS-resolves hostnames and inspects all A/AAAA records.
    Blocks private, loopback, link-local, and reserved addresses.
    For literal IP hosts, checks directly without DNS.
    For hostname hosts, resolves via socket.getaddrinfo and validates each record.

    Args:
        url: The URL to check
        allow_loopback: If True, allow localhost/loopback URLs (for tests)
    """
    import ipaddress
    import socket
    from urllib.parse import urlparse

    parsed = urlparse(url)
    host = parsed.hostname

    if not host:
        return False

    # Block localhost/loopback hostnames (unless explicitly allowed)
    loopback_hosts = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
    if host.lower() in loopback_hosts:
        return allow_loopback

    # Try parsing as a literal IP address first
    try:
        ip = ipaddress.ip_address(host)
        if _is_private_ip(ip):
            return allow_loopback  # treat private IPs like loopback when flag is set
        return True  # public IP
    except ValueError:
        pass  # not a literal IP — resolve via DNS

    # DNS resolution: check all A/AAAA records
    try:
        addr_infos = socket.getaddrinfo(host, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except (TimeoutError, socket.gaierror):
        logger.info(f"SSRF check: hostname {host!r} failed DNS resolution — blocked")
        return False

    for info in addr_infos:
        ip_str = info[4][0]  # address tuple (ip, port, ...)
        try:
            ip = ipaddress.ip_address(ip_str)
            if _is_private_ip(ip):
                logger.info(f"SSRF check: {host!r} resolved to private IP {ip_str} — blocked")
                return False
        except ValueError:
            continue  # unexpected address format

    return True


class _PinnedTarget(NamedTuple):
    """A validated outbound request target pinned to one resolved IP address."""
    url: str          # URL rewritten to the pinned IP literal
    host_header: str  # original Host header (hostname[:port])
    extensions: dict[str, str]  # httpx extensions (TLS SNI hostname)


def _resolve_safe_target(url: str, allow_loopback: bool = False) -> _PinnedTarget:
    """Resolve *url* once, validate every address, and pin the request to one IP.

    Second review SSRF DNS-rebinding TOCTOU: ``_is_safe_url`` resolved the
    hostname, then ``httpx`` resolved it again, so a short-TTL DNS answer could
    pass the check as a public IP and then connect to 127.0.0.1 or 169.254.x.x.
    This function is the single DNS lookup used by the request paths. It returns
    a URL with the approved IP literal, plus the original Host header and (for
    HTTPS) the original hostname as TLS SNI so certificates still verify.

    Raises ValueError when the URL is blocked, invalid or cannot be resolved.
    """
    import ipaddress
    import socket
    from urllib.parse import urlsplit, urlunsplit

    try:
        parsed = urlsplit(url)
    except ValueError as e:
        raise ValueError(f"invalid URL {url!r}: {e}") from e

    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"unsupported URL scheme {parsed.scheme!r}; only http and https are allowed")

    host = parsed.hostname
    if not host:
        raise ValueError("URL has no host")
    try:
        port = parsed.port
    except ValueError as e:
        raise ValueError(f"invalid port in URL: {e}") from e

    default_port = 80 if scheme == "http" else 443
    effective_port = port or default_port
    host_lower = host.lower()
    loopback_names = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}

    literal_ip = None
    try:
        literal_ip = ipaddress.ip_address(host_lower)
    except ValueError:
        literal_ip = None

    sni_host: str | None = None
    if literal_ip is not None:
        if _is_private_ip(literal_ip) and not allow_loopback:
            raise ValueError(f"address {host} is private, loopback, reserved or multicast")
        pinned_ip = str(literal_ip)
    elif host_lower in loopback_names:
        if not allow_loopback:
            raise ValueError(f"host {host!r} is loopback")
        pinned_ip = "127.0.0.1"
        sni_host = host
    else:
        try:
            addr_infos = socket.getaddrinfo(
                host, effective_port, socket.AF_UNSPEC, socket.SOCK_STREAM
            )
        except (TimeoutError, socket.gaierror, OSError) as e:
            raise ValueError(f"host {host!r} failed DNS resolution") from e

        candidates: list[str] = []
        for info in addr_infos:
            ip_str = info[4][0]
            try:
                ip = ipaddress.ip_address(str(ip_str).split("%")[0])
            except ValueError:
                continue
            if _is_private_ip(ip) and not allow_loopback:
                raise ValueError(
                    f"host {host!r} resolves to blocked address {ip_str}"
                )
            text_ip = str(ip)
            if text_ip not in candidates:
                candidates.append(text_ip)
        if not candidates:
            raise ValueError(f"host {host!r} did not resolve to a usable address")
        pinned_ip = candidates[0]
        sni_host = host

    ip_part = f"[{pinned_ip}]" if ":" in pinned_ip else pinned_ip
    new_netloc = f"{ip_part}:{port}" if port is not None else ip_part
    pinned_url = urlunsplit(
        (scheme, new_netloc, parsed.path or "", parsed.query, parsed.fragment)
    )

    original_host_part = f"[{host}]" if ":" in host else host
    if port is not None and port != default_port:
        host_header = f"{original_host_part}:{port}"
    else:
        host_header = original_host_part

    extensions = {"sni_hostname": sni_host} if scheme == "https" and sni_host else {}
    return _PinnedTarget(url=pinned_url, host_header=host_header, extensions=extensions)


def _prepare_pinned_request(
    url: str, headers: dict[str, Any] | None = None, allow_loopback: bool = False
) -> tuple:
    """Pin *url* to its validated IP and apply the original Host header.

    Returns ``(target, headers_copy)`` for ``httpx``. Caller headers are copied;
    an existing Host header (any case) is replaced by the original URL host.
    """
    target = _resolve_safe_target(url, allow_loopback=allow_loopback)
    clean_headers = {
        k: v for k, v in (headers or {}).items() if str(k).lower() != "host"
    }
    clean_headers["Host"] = target.host_header
    return target, clean_headers


def _is_private_ip(ip) -> bool:
    """Return True if the IP falls in a private, loopback, link-local, or reserved range."""
    if ip.is_loopback:
        return True
    if ip.is_private:
        return True
    if ip.is_reserved:
        return True
    if ip.is_link_local:
        return True
    # Second review: multicast (224.0.0.0/4, ff00::/8) and unspecified addresses
    # are not private by the flags above on all Python versions; block them too.
    if ip.is_multicast:
        return True
    if ip.is_unspecified:
        return True
    return False


def _is_json_response(response) -> bool:
    """Check if response content-type indicates JSON (L6 fix).

    Handles both exact matches and MIME parameters like charset.
    """
    ct = (response.headers.get("content-type") or "").lower()
    return ct.startswith("application/json")


# Engine item 12: delay limits. A delay step cannot sleep forever, and cron
# delays are bounded to the next occurrence within one year.
MAX_DELAY_SECONDS = 3600
MAX_CRON_DELAY_SECONDS = 366 * 24 * 3600


def _coerce_delay_seconds(value: Any, *, max_seconds: int = MAX_DELAY_SECONDS,
                          label: str = "seconds") -> float:
    """Convert a delay value (number or numeric string) to a bounded float.

    Before, a templated/unresolved string caused ``TypeError: '>' not supported``.
    Now non-numeric, negative, NaN/inf and over-limit values raise ValueError.
    """
    if isinstance(value, bool) or value is None:
        raise ValueError(f"Delay {label} must be a number, got {value!r}")
    if isinstance(value, (int, float)):
        seconds = float(value)
    elif isinstance(value, str):
        try:
            seconds = float(value.strip())
        except ValueError:
            raise ValueError(
                f"Delay {label} must be a number, got {value!r}"
            ) from None
    else:
        raise ValueError(f"Delay {label} must be a number, got {value!r}")
    if seconds != seconds or seconds in (float("inf"), float("-inf")):
        raise ValueError(f"Delay {label} must be a finite number, got {value!r}")
    if seconds < 0:
        raise ValueError(f"Delay {label} cannot be negative: {seconds}")
    if seconds > max_seconds:
        raise ValueError(
            f"Delay of {seconds:g} {label} exceeds the maximum of {max_seconds} seconds"
        )
    return seconds


def _parse_cron_field_set(field: str, name: str, min_val: int, max_val: int) -> set:
    """Parse one cron field into the set of matching values (engine item 12).

    Supports ``*``, ``N``, ``N-M``, ``*/S``, ``N-M/S`` and comma lists.
    Raises ValueError on invalid syntax or out-of-range values.
    """
    if not isinstance(field, str) or not field.strip():
        raise ValueError(f"Invalid cron {name} field: {field!r}")
    values = set()
    for part in field.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"Invalid cron {name} field: {field!r}")
        step = 1
        base = part
        if "/" in part:
            base, _, step_text = part.partition("/")
            try:
                step = int(step_text)
            except ValueError:
                raise ValueError(f"Invalid cron {name} field: {field!r}") from None
            if step <= 0:
                raise ValueError(f"Invalid cron {name} step: {field!r}")
        if base == "*":
            lo, hi = min_val, max_val
        elif "-" in base:
            a, _, b = base.partition("-")
            try:
                lo, hi = int(a), int(b)
            except ValueError:
                raise ValueError(f"Invalid cron {name} field: {field!r}") from None
        else:
            try:
                lo = hi = int(base)
            except ValueError:
                raise ValueError(f"Invalid cron {name} field: {field!r}") from None
        if lo < min_val or hi > max_val or lo > hi:
            raise ValueError(
                f"Cron {name} field {field!r} out of range [{min_val}-{max_val}]"
            )
        values.update(range(lo, hi + 1, step))
    return values


def _parse_cron_field(field: str, name: str, min_val: int, max_val: int) -> int:
    """Backward-compatible helper: lowest value matched by a cron field."""
    return min(_parse_cron_field_set(field, name, min_val, max_val))


def _next_cron_occurrence(expression: str, now: datetime) -> datetime:
    """Return the first datetime after ``now`` that matches a 5-field cron.

    Fields: minute hour day-of-month month day-of-week (0/7 = Sunday).
    Day-of-month and day-of-week follow standard cron: when both are restricted
    (not ``*``) either may match; otherwise each restricted field must match.
    Raises ValueError for a bad expression or when no match exists within 8 years.
    """
    from datetime import time as dtime
    parts = (expression or "").split()
    if len(parts) != 5:
        raise ValueError(
            "Cron expression must have 5 fields "
            f"(minute hour day month day_of_week), got {len(parts)}: {expression!r}"
        )
    minutes = _parse_cron_field_set(parts[0], "minute", 0, 59)
    hours = _parse_cron_field_set(parts[1], "hour", 0, 23)
    days = _parse_cron_field_set(parts[2], "day", 1, 31)
    months = _parse_cron_field_set(parts[3], "month", 1, 12)
    dows = {v % 7 for v in _parse_cron_field_set(parts[4], "day_of_week", 0, 7)}
    dom_restricted = parts[2].strip() != "*"
    dow_restricted = parts[4].strip() != "*"

    tzinfo = now.tzinfo
    start = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
    day = start.date()
    for _ in range(366 * 8 + 1):
        if day.month in months:
            dom_ok = day.day in days
            dow_ok = ((day.weekday() + 1) % 7) in dows
            if dom_restricted and dow_restricted:
                day_ok = dom_ok or dow_ok
            elif dom_restricted:
                day_ok = dom_ok
            elif dow_restricted:
                day_ok = dow_ok
            else:
                day_ok = True
            if day_ok:
                for h in sorted(hours):
                    for m in sorted(minutes):
                        candidate = datetime.combine(day, dtime(h, m))
                        if tzinfo is not None:
                            candidate = candidate.replace(tzinfo=tzinfo)
                        if candidate > now:
                            return candidate
        day = day + timedelta(days=1)
    raise ValueError(
        f"No matching time within 8 years for cron expression: {expression!r}"
    )


class BaseExecutor:
    """Base class for step executors"""

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
        raise NotImplementedError

    async def compensate(
        self,
        input_data: dict[str, Any],
        step_definition: dict[str, Any],
        output_data: dict[str, Any],
        db: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Reverse this step's side effects as a SAGA compensating transaction (G6).

        Default is a no-op: read-only or naturally idempotent steps have nothing to
        undo. Executors that perform irreversible side effects override this to reverse
        them (e.g. :class:`APICallExecutor` turning a POST into a DELETE). Best-effort —
        the engine never lets one compensation abort another.
        """
        return {"compensated": False, "note": "no-op"}


async def _credential_for_step(
    db: AsyncSession | None,
    input_data: dict[str, Any],
    step_definition: dict[str, Any],
):
    """Load the named credential for an outbound step inside the run tenant.

    Credentials are looked up by name in the tenant of the workflow run that
    carries this step (``_workflow_run_id`` is injected by the engine). Secrets
    never enter the step definition; resolved headers are added to the
    per-request header copy only.
    """
    name = step_definition.get("credential_name")
    if not name:
        return None
    if db is None:
        raise ValueError("API call credential requires a database session")
    run_id = input_data.get("_workflow_run_id")
    if run_id is None:
        raise ValueError("API call credential requires a workflow run context")
    from app.models.schemas import WorkflowRun
    from app.services.credential_service import get_credential_by_name

    try:
        run_id = int(run_id)
    except (TypeError, ValueError):
        raise ValueError("Invalid workflow run id for credential lookup")
    run = await db.get(WorkflowRun, run_id)
    if run is None:
        raise ValueError(f"Workflow run {run_id} not found for credential lookup")
    if getattr(run, "tenant_id", None) is None:
        raise ValueError("Workflow run has no tenant for credential lookup")
    credential = await get_credential_by_name(db, run.tenant_id, str(name))
    if credential is None:
        raise ValueError(f"Credential '{name}' not found in the run tenant")
    return credential


async def _credential_headers_for_step(
    db: AsyncSession | None,
    input_data: dict[str, Any],
    step_definition: dict[str, Any],
    force_refresh: bool = False,
) -> dict[str, str]:
    """Resolve auth headers for a step credential, refreshing OAuth2 tokens."""
    credential = await _credential_for_step(db, input_data, step_definition)
    if credential is None:
        return {}
    from app.services.credential_service import build_auth_headers

    return await build_auth_headers(db, credential, force_refresh=force_refresh)


class APICallExecutor(BaseExecutor):
    """Execute HTTP API calls with SSRF protection (P6.1)."""

    def _is_safe_url(self, url: str, allow_loopback: bool = False) -> bool:
        """Check if URL is safe (not private/loopback) for SSRF protection.

        This method delegates to the module-level _is_safe_url function so that
        tests can patch it via patch.object(APICallExecutor, '_is_safe_url').
        """
        return _is_safe_url(url, allow_loopback=allow_loopback)

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
        method = step_definition.get("method", "GET").upper()
        url = step_definition.get("url", "")
        # Engine item 11: work on a copy. headers.update(input_data) used to
        # mutate step_definition["headers"] in place (persisting input values
        # such as tokens into the stored step definition).
        headers = dict(step_definition.get("headers") or {})
        body = step_definition.get("body")
        # Engine item 11: HTTP 4xx/5xx is a step failure by default so retries,
        # on-failure routes and try_catch can handle it. Set fail_on_error=false
        # in the step definition to keep the old "always success" behaviour.
        fail_on_error = step_definition.get("fail_on_error", True)

        # Merge input data into request
        if "$input" in headers:
            headers.update(input_data)
        if body is not None and "$input" in body:
            body = input_data

        # Credentials vault: add auth headers from the named credential in the
        # run tenant. The credential wins over inline auth headers; the secret
        # is only placed on this request copy, never in the step definition.
        credential = None
        if step_definition.get("credential_name"):
            from app.services.credential_service import build_auth_headers

            credential = await _credential_for_step(db, input_data, step_definition)
            if credential is not None:
                headers.update(await build_auth_headers(db, credential))

        # P6.1 / SSRF DNS-rebinding: validate and pin to one resolved public IP
        # (single DNS lookup); Host header + TLS SNI keep the original hostname.
        try:
            target, request_headers = _prepare_pinned_request(url, headers)
        except ValueError as e:
            raise ValueError(
                f"API call to private/loopback URL blocked for security: {url} ({e})"
            ) from e

        async with httpx.AsyncClient() as client:
            try:
                response = await client.request(
                    method=method,
                    url=target.url,
                    headers=request_headers,
                    json=body,
                    timeout=30.0,
                    extensions=target.extensions,
                )
                # OAuth2 helper: a 401 means the cached token was revoked or
                # expired early. Force one token refresh and retry the request.
                if (
                    response.status_code == 401
                    and credential is not None
                    and credential.auth_type == "oauth2"
                ):
                    from app.services.credential_service import build_auth_headers

                    retry_headers = {
                        **request_headers,
                        **await build_auth_headers(db, credential, force_refresh=True),
                    }
                    response = await client.request(
                        method=method,
                        url=target.url,
                        headers=retry_headers,
                        json=body,
                        timeout=30.0,
                        extensions=target.extensions,
                    )
            except ValueError:
                raise
            except Exception as e:
                logger.error(f"API call failed: {e!s}")
                raise ValueError(f"API call failed: {e!s}")

            if fail_on_error and response.status_code >= 400:
                snippet = (response.text or "")[:300]
                logger.error(
                    "API call failed with HTTP %s: %s", response.status_code, snippet
                )
                raise ValueError(
                    f"API call failed with HTTP {response.status_code}: {snippet}"
                )

            return {
                "status_code": response.status_code,
                "headers": dict(response.headers),
                "body": response.json() if _is_json_response(response) else response.text,
                "executed_at": datetime.utcnow().isoformat()
            }

    async def compensate(
        self,
        input_data: dict[str, Any],
        step_definition: dict[str, Any],
        output_data: dict[str, Any],
        db: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Undo a completed API call via a declared compensating request (G6).

        If the step definition carries a ``compensate`` block
        (``{"method", "url", "headers?", "body?"}``) — typically POST -> DELETE — that
        request is issued to reverse the original side effect. No-op (recorded) when no
        compensating block was declared. SSRF protection still applies to the URL.
        """
        comp = step_definition.get("compensate")
        if not isinstance(comp, dict) or not comp.get("url"):
            return {"compensated": False, "note": "no compensate block declared"}

        method = str(comp.get("method", "DELETE")).upper()
        url = comp["url"]
        headers = dict(comp.get("headers") or {})
        body = comp.get("body")
        if comp.get("credential_name"):
            headers.update(await _credential_headers_for_step(db, input_data, comp))

        try:
            target, request_headers = _prepare_pinned_request(url, headers)
        except ValueError as e:
            raise ValueError(
                f"Compensating call to private/loopback URL blocked: {url} ({e})"
            ) from e

        async with httpx.AsyncClient() as client:
            try:
                response = await client.request(
                    method=method,
                    url=target.url,
                    headers=request_headers,
                    json=body,
                    timeout=30.0,
                    extensions=target.extensions,
                )
            except Exception as e:
                raise ValueError(f"Compensating API call failed: {e}")

        return {
            "compensated": True,
            "method": method,
            "url": url,
            "status_code": response.status_code,
        }


class DatabaseQueryExecutor(BaseExecutor):
    """Execute parameterized database queries safely (P2.2).

    Supports: select, insert, update, delete, upsert.
    All user input is parameterized — never string-interpolated into SQL.
    Also supports visual_query format from the QueryBuilder component.
    """

    ALLOWED_QUERY_TYPES = {"select", "insert", "update", "delete", "upsert"}
    # Second review engine item 6: cap rows returned by a SELECT step.
    MAX_SELECT_ROWS = 1000

    @staticmethod
    def _validate_identifier(name: Any, kind: str) -> str:
        """Validate one SQL identifier (table, column, data key, condition key).

        Engine item 6: only identifiers matching ^[A-Za-z_][A-Za-z0-9_]*$ reach
        the SQL text. Before, SELECT/UPDATE/DELETE condition keys and UPDATE
        data keys were interpolated with no check at all (SQL injection).
        """
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ValueError(f"Invalid {kind}: {name}")
        return name

    def _validate_keys(self, mapping: Any, kind: str, required_label: str) -> dict:
        if not isinstance(mapping, dict):
            raise ValueError(f"{required_label} requires '{kind}' as a dict")
        for key in mapping.keys():
            self._validate_identifier(key, "column name")
        return mapping

    async def _run_user_for_query(
        self, db: AsyncSession | None, input_data: dict[str, Any],
        table: str, action: str,
    ):
        """Return the run user when the run context has one; enforce table access.

        Engine item 6: the /data-query API checks QuerySecurityService table
        permissions, but the workflow executor did not. Now a run triggered by a
        user (or owned by one) must have ``action`` permission on ``table``.
        """
        _, user = await _get_run_context_user(db, input_data)
        if user is None:
            return None
        from app.services.query_security_service import query_security_service

        allowed = await query_security_service.validate_query_access(db, user, table, action)
        if not allowed:
            raise ValueError(f"Access denied to table: {table}")
        return user

    async def _validate_editable_fields(
        self, db: AsyncSession | None, user, table: str, data: Any
    ) -> None:
        """Engine item 6: writes may only set fields the run user can edit."""
        if user is None or db is None or not isinstance(data, dict):
            return
        from app.services.query_security_service import (
            is_builtin_privileged,
            query_security_service,
        )

        if is_builtin_privileged(user):
            return
        editable = await query_security_service.get_editable_fields(db, user, table)
        if editable == ["*"]:
            return
        denied = sorted(k for k in data.keys() if k not in editable)
        if denied:
            raise ValueError(f"Access denied to fields: {', '.join(denied)}")

    def _interpolate_value(self, value: Any, input_data: dict[str, Any]) -> Any:
        """Recursively interpolate $input.* references in values."""
        if isinstance(value, str) and value.startswith("$input."):
            field = value[7:]  # Remove "$input." prefix
            return input_data.get(field, value)
        elif isinstance(value, dict):
            return {k: self._interpolate_value(v, input_data) for k, v in value.items()}
        elif isinstance(value, list):
            return [self._interpolate_value(item, input_data) for item in value]
        return value

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
        # Check for visual_query format from QueryBuilder
        visual_query = step_definition.get("visual_query")
        if visual_query and isinstance(visual_query, dict):
            table = visual_query.get("table", step_definition.get("table", ""))
            if not table:
                raise ValueError("Visual query requires a 'table'")
            self._validate_identifier(table, "table name")
            from app.services.data_query_service import QUERYABLE_TABLES
            if table not in QUERYABLE_TABLES:
                raise ValueError(f"Table not allowed: {table}")
            run_user = await self._run_user_for_query(db, input_data, table, "view")
            result = await self._execute_visual_query(
                input_data, step_definition, visual_query, db
            )
            if run_user is not None and db is not None and "rows" in result:
                from app.services.query_security_service import query_security_service
                result["rows"] = await query_security_service.filter_query_results(
                    db, run_user, table, result["rows"], "view"
                )
                tenant_value = getattr(run_user, "tenant_id", None)
                if tenant_value is not None:
                    result["rows"] = [
                        row for row in result["rows"]
                        if not isinstance(row, dict) or row.get("tenant_id") in (None, tenant_value)
                    ]
                result["row_count"] = len(result["rows"])
            return result

        query_type = step_definition.get("type", "select").lower()

        if query_type not in self.ALLOWED_QUERY_TYPES:
            raise ValueError(f"Unsupported query type: {query_type}. Allowed: {self.ALLOWED_QUERY_TYPES}")

        table = step_definition.get("table")
        if not table:
            raise ValueError("Database query requires a 'table' name")

        # Engine item 6: strict identifier check, then restrict to the same
        # application tables that /data-query allows (blocks api_tokens,
        # system_settings, role tables, etc.).
        self._validate_identifier(table, "table name")
        from app.services.data_query_service import QUERYABLE_TABLES
        if table not in QUERYABLE_TABLES:
            raise ValueError(f"Table not allowed: {table}")

        # Interpolate values from input_data
        data = self._interpolate_value(step_definition.get("data"), input_data)
        conditions = self._interpolate_value(step_definition.get("conditions"), input_data)

        # Engine item 6: per-run-user table/field checks (view / edit / delete).
        action = "view" if query_type == "select" else ("delete" if query_type == "delete" else "edit")
        run_user = await self._run_user_for_query(db, input_data, table, action)
        if action in ("edit", "delete") and data is not None:
            await self._validate_editable_fields(db, run_user, table, data)

        # Residual 4: tenant row-level scope. When the run user belongs to a tenant
        # and the target table has a tenant_id column, force that predicate on reads
        # and writes so query steps cannot read or change another tenant's rows.
        tenant_value = getattr(run_user, "tenant_id", None) if run_user is not None else None
        table_has_tenant = False
        if tenant_value is not None:
            from app.core.database import Base
            table_obj = Base.metadata.tables.get(table)
            table_has_tenant = table_obj is not None and "tenant_id" in table_obj.columns
        if table_has_tenant:
            if query_type in ("select", "update", "delete"):
                conditions = dict(conditions or {})
                conditions["tenant_id"] = tenant_value
            elif query_type in ("insert", "upsert") and isinstance(data, dict):
                if data.get("tenant_id") not in (None, tenant_value):
                    raise ValueError("Tenant mismatch: run user cannot write another tenant's rows")
                data = {**data, "tenant_id": tenant_value}

        # Build parameterized query (simulated for now — real impl would use asyncpg)
        param_idx = 1

        def next_param():
            nonlocal param_idx
            p = f"${param_idx}"
            param_idx += 1
            return p

        if query_type == "select":
            columns = step_definition.get("columns", "*")
            if columns == "*":
                sql = f"SELECT * FROM {table}"  # nosec B608 - table validated by _validate_identifier
            else:
                # Validate column names
                col_list = [c.strip() for c in str(columns).split(",")]
                for col in col_list:
                    self._validate_identifier(col, "column name")
                sql = f"SELECT {', '.join(col_list)} FROM {table}"  # nosec B608 - identifiers validated

            if conditions:
                self._validate_keys(conditions, "conditions", "SELECT")
                where_parts = []
                for k in conditions.keys():
                    where_parts.append(f"{k} = {next_param()}")
                sql += f" WHERE {' AND '.join(where_parts)}"
                params = list(conditions.values())
            else:
                params = []

        elif query_type == "insert":
            if not data or not isinstance(data, dict):
                raise ValueError("INSERT requires 'data' as a dict")
            self._validate_keys(data, "data", "INSERT")
            columns = list(data.keys())
            placeholders = ", ".join(next_param() for _ in columns)
            sql = f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})"  # nosec B608 - identifiers validated, values bound
            params = list(data.values())

        elif query_type == "update":
            if not data or not isinstance(data, dict):
                raise ValueError("UPDATE requires 'data' as a dict")
            if not conditions or not isinstance(conditions, dict):
                raise ValueError("UPDATE requires 'conditions' as a dict")
            self._validate_keys(data, "data", "UPDATE")
            self._validate_keys(conditions, "conditions", "UPDATE")

            set_parts = []
            for k in data.keys():
                set_parts.append(f"{k} = {next_param()}")
            where_parts = []
            for k in conditions.keys():
                where_parts.append(f"{k} = {next_param()}")
            sql = f"UPDATE {table} SET {', '.join(set_parts)} WHERE {' AND '.join(where_parts)}"  # nosec B608 - identifiers validated, values bound
            params = list(data.values()) + list(conditions.values())

        elif query_type == "delete":
            if not conditions or not isinstance(conditions, dict):
                raise ValueError("DELETE requires 'conditions' as a dict")
            self._validate_keys(conditions, "conditions", "DELETE")
            where_parts = []
            for k in conditions.keys():
                where_parts.append(f"{k} = {next_param()}")
            sql = f"DELETE FROM {table} WHERE {' AND '.join(where_parts)}"  # nosec B608 - identifiers validated, values bound
            params = list(conditions.values())

        elif query_type == "upsert":
            # Simplified upsert: try insert, catch unique violation and update
            if not data or not isinstance(data, dict):
                raise ValueError("UPSERT requires 'data' as a dict")
            self._validate_keys(data, "data", "UPSERT")
            columns = list(data.keys())
            placeholders = ", ".join(next_param() for _ in columns)
            set_clauses = ", ".join(f"{col} = EXCLUDED.{col}" for col in columns)
            sql = f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders}) ON CONFLICT DO UPDATE SET {set_clauses}"  # nosec B608 - identifiers validated, values bound
            params = list(data.values())

        # M14 fix: actually execute the parameterized query instead of returning
        # a simulated result.  Convert positional placeholders ($1, $2, ...) to
        # SQLAlchemy named parameters (:p1, :p2, ...). The bind *name* must be
        # colon-free (``bindparams(p1=...)``) — including the colon here (the old
        # ``":p{i}"`` key) made bindparams raise ArgumentError, so any real
        # parameterized DB query silently broke.
        named_sql = sql
        named_params: dict[str, Any] = {}
        for i, val in enumerate(params, 1):
            placeholder = f"${i}"
            named = f"p{i}"
            named_sql = named_sql.replace(placeholder, f":{named}")
            named_params[named] = val

        logger.info(f"DatabaseQueryExecutor: {named_sql} with {len(named_params)} params")

        # Residual 2: capture a compensation snapshot before mutating rows.
        compensation: dict[str, Any] = {}
        before_rows: list[dict[str, Any]] = []
        if db is not None and query_type in ("update", "delete") and isinstance(conditions, dict) and conditions:
            cond_keys = list(conditions.keys())
            before_sql = (
                f"SELECT * FROM {table} WHERE "
                + " AND ".join(f"{k} = :b{i}" for i, k in enumerate(cond_keys, 1))
            )
            before_params = {f"b{i}": v for i, v in enumerate(conditions.values(), 1)}
            before_result = await db.execute(sa_text(before_sql).bindparams(**before_params))
            before_rows = [dict(r) for r in before_result.mappings().all()]
        if query_type in ("insert", "update", "delete"):
            compensation = {
                "query_type": query_type,
                "table": table,
                "data": data if isinstance(data, dict) else None,
                "before_rows": [self._json_safe_row(r) for r in before_rows],
            }

        rows: list[dict[str, Any]] = []
        row_count = 0
        truncated = False
        if db is not None:
            bound = sa_text(named_sql).bindparams(**named_params)
            result = await db.execute(bound)
            if query_type == "select":
                # Engine item 6: SELECT now returns its rows (bounded) so the step
                # can pass data downstream. Before, only rows_affected was returned.
                fetched = result.mappings().fetchmany(self.MAX_SELECT_ROWS + 1)
                truncated = len(fetched) > self.MAX_SELECT_ROWS
                rows = [dict(r) for r in fetched[: self.MAX_SELECT_ROWS]]
                if run_user is not None:
                    from app.services.query_security_service import (
                        query_security_service,
                    )
                    rows = await query_security_service.filter_query_results(
                        db, run_user, table, rows, "view"
                    )
                row_count = len(rows)
                rows_affected = row_count
            else:
                rows_affected = result.rowcount if result.rowcount is not None else 0
        else:
            rows_affected = -1  # no session available

        return {
            "query_type": query_type,
            "table": table,
            "rows_affected": rows_affected,
            "rows": rows,
            "row_count": row_count,
            "truncated": truncated,
            "executed_at": datetime.utcnow().isoformat(),
            "sql": named_sql,
            "params_count": len(named_params),
            "_compensation": compensation,
        }

    @staticmethod
    def _json_safe_row(row: dict[str, Any]) -> dict[str, Any]:
        """Make a row dict JSON-safe for the compensation audit payload."""
        safe: dict[str, Any] = {}
        for key, value in row.items():
            if isinstance(value, (datetime,)):
                safe[key] = value.isoformat()
            elif value is None or isinstance(value, (str, int, float, bool, list, dict)):
                safe[key] = value
            else:
                safe[key] = str(value)
        return safe

    @staticmethod
    def _coerce_compensation_row(table: str, row: dict[str, Any]) -> dict[str, Any]:
        """Convert ISO strings back to datetimes for typed timestamp columns."""

        from sqlalchemy import DateTime

        from app.core.database import Base

        table_obj = Base.metadata.tables.get(table)
        coerced: dict[str, Any] = {}
        for key, value in row.items():
            col = table_obj.columns.get(key) if table_obj is not None else None
            if isinstance(value, str) and col is not None and isinstance(col.type, DateTime):
                try:
                    value = datetime.fromisoformat(value)
                except ValueError:
                    pass
            coerced[key] = value
        return coerced

    @staticmethod
    def _comp_bind(name: str, table: str, column: str, value: Any):
        """Build a typed bind parameter so JSON/timestamp columns adapt correctly."""
        from sqlalchemy import bindparam

        from app.core.database import Base

        table_obj = Base.metadata.tables.get(table)
        col = table_obj.columns.get(column) if table_obj is not None else None
        if col is None:
            return bindparam(name, value=value)
        return bindparam(name, value=value, type_=col.type)

    async def compensate(
        self,
        input_data: dict[str, Any],
        step_definition: dict[str, Any],
        output_data: dict[str, Any],
        db: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Residual 2: undo a database_query mutation where the snapshot allows it."""
        comp = (output_data or {}).get("_compensation")
        if not isinstance(comp, dict) or not comp.get("query_type"):
            return {"compensated": False, "note": "no compensation snapshot"}
        if db is None:
            return {"compensated": False, "note": "no database session"}
        query_type = comp.get("query_type")
        table = self._validate_identifier(comp.get("table"), "table name")
        if query_type == "insert":
            data = comp.get("data") or {}
            if not isinstance(data, dict) or not data:
                return {"compensated": False, "note": "insert has no key values to undo"}
            cols = list(data.keys())
            for col in cols:
                self._validate_identifier(col, "column name")
            sql = f"DELETE FROM {table} WHERE " + " AND ".join(
                f"{c} = :p{i}" for i, c in enumerate(cols, 1)
            )  # nosec B608 - identifiers validated, values bound
            res = await db.execute(
                sa_text(sql).bindparams(**{f"p{i}": v for i, v in enumerate(data.values(), 1)})
            )
            await db.flush()
            affected = res.rowcount if res.rowcount is not None else 0
            return {"compensated": affected > 0, "rows_affected": affected}
        if query_type == "update":
            rows = comp.get("before_rows") or []
            if not rows:
                return {"compensated": False, "note": "no previous rows captured"}
            restored = 0
            for row in rows:
                if "id" not in row:
                    continue
                cols = [c for c in row if c != "id"]
                for col in cols:
                    self._validate_identifier(col, "column name")
                if not cols:
                    continue
                sql = f"UPDATE {table} SET " + ", ".join(
                    f"{c} = :p{i}" for i, c in enumerate(cols, 1)
                ) + " WHERE id = :row_id"  # nosec B608 - identifiers validated, values bound
                coerced = self._coerce_compensation_row(table, row)
                binds = [
                    self._comp_bind(f"p{i}", table, c, coerced[c])
                    for i, c in enumerate(cols, 1)
                ]
                binds.append(self._comp_bind("row_id", table, "id", coerced["id"]))
                res = await db.execute(sa_text(sql).bindparams(*binds))
                restored += res.rowcount if res.rowcount is not None else 0
            await db.flush()
            return {"compensated": restored > 0, "rows_affected": restored}
        if query_type == "delete":
            rows = comp.get("before_rows") or []
            if not rows:
                return {"compensated": False, "note": "no deleted rows captured"}
            reinserted = 0
            for row in rows:
                cols = list(row.keys())
                for col in cols:
                    self._validate_identifier(col, "column name")
                sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES (" + ", ".join(
                    f":p{i}" for i in range(1, len(cols) + 1)
                ) + ")"  # nosec B608 - identifiers validated, values bound
                coerced = self._coerce_compensation_row(table, row)
                binds = [
                    self._comp_bind(f"p{i}", table, c, coerced[c])
                    for i, c in enumerate(cols, 1)
                ]
                await db.execute(sa_text(sql).bindparams(*binds))
                reinserted += 1
            await db.flush()
            return {"compensated": reinserted > 0, "rows_affected": reinserted}
        return {"compensated": False, "note": f"{query_type} cannot be compensated"}

    async def _execute_visual_query(self, input_data: dict[str, Any], step_definition: dict[str, Any], visual_query: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
        """Execute a visual query built with the QueryBuilder component.

        Delegates to shared query_executor service (Phase 4).
        """
        from app.core.database import async_session_factory
        from app.services.query_executor import execute_visual_query as run_visual

        table = visual_query.get("table", step_definition.get("table", ""))
        filters = visual_query.get("filters", [])
        logic = visual_query.get("logic", "AND")
        sort_by = visual_query.get("sortBy") or visual_query.get("sort_by")
        sort_order = visual_query.get("sortOrder", "desc")
        limit = min(visual_query.get("limit", 100), 10000)

        session = db
        if not session:
            session = async_session_factory()
            if hasattr(session, '__aenter__'):
                session = await session.__aenter__()

        try:
            result = await run_visual(
                session,
                table_name=table,
                raw_filters=filters,
                input_data=input_data,
                logic=logic,
                sort_by=sort_by,
                sort_order=sort_order,
                limit=limit,
                offset=0,
            )

            return {
                "query_type": "select",
                "table": table,
                "visual_query": True,
                "rows": result.get("items", []),
                "total": result.get("total", 0),
                "executed_at": datetime.utcnow().isoformat(),
            }
        finally:
            if not db and hasattr(session, 'close'):
                await session.close()


class EmailExecutor(BaseExecutor):
    """Send email notifications via SMTP (P2.1)."""

    def _interpolate(self, value: str, input_data: dict[str, Any]) -> str:
        """Replace $input.field references with actual values from input_data."""
        if not isinstance(value, str) or "$input." not in value:
            return str(value)

        import re
        def replace_match(match):
            field = match.group(1)
            return str(input_data.get(field, match.group(0)))

        return re.sub(r'\$input\.(\w+)', replace_match, value)

    def _recipient_list(self, value: Any, input_data: dict[str, Any]) -> list[str]:
        """Interpolate and split a string/list of recipients into clean addresses."""
        if value is None:
            return []
        items = value if isinstance(value, (list, tuple)) else [value]
        addresses: list[str] = []
        for item in items:
            if item is None:
                continue
            text = self._interpolate(str(item), input_data)
            for part in text.replace(";", ",").split(","):
                addr = part.strip()
                if addr:
                    addresses.append(addr)
        return addresses

    @staticmethod
    def _config_values(value: Any) -> list[str]:
        """Return non-empty config values from a list or comma-separated string."""
        if value is None:
            return []
        items = value if isinstance(value, (list, tuple)) else [value]
        out: list[str] = []
        for item in items:
            if item is None:
                continue
            for part in str(item).replace(";", ",").split(","):
                part = part.strip()
                if part:
                    out.append(part)
        return out

    @staticmethod
    def _dedupe(addresses: list[str]) -> list[str]:
        seen = set()
        out: list[str] = []
        for addr in addresses:
            key = addr.lower()
            if key not in seen:
                seen.add(key)
                out.append(addr)
        return out

    async def _tenant_for_run(self, db: AsyncSession, input_data: dict[str, Any]) -> int | None:
        """Resolve the workflow run's tenant for template/group scoping."""
        run_id = input_data.get("_workflow_run_id") or input_data.get("workflow_run_id")
        if not run_id:
            return None
        from sqlalchemy import select

        from app.models.schemas import WorkflowRun

        try:
            run_id_int = int(run_id)
        except (TypeError, ValueError):
            return None
        result = await db.execute(select(WorkflowRun.tenant_id).where(WorkflowRun.id == run_id_int))
        return result.scalar_one_or_none()

    async def _resolve_template(self, db: AsyncSession, input_data: dict[str, Any], step_definition: dict[str, Any]):
        """Load an active EmailTemplate by id or name, scoped to the run tenant."""
        from sqlalchemy import select

        from app.models.email_templates import EmailTemplate

        tenant_id = await self._tenant_for_run(db, input_data)
        template_id = step_definition.get("template_id")
        template_name = str(step_definition.get("template_name") or "").strip()

        if template_id not in (None, ""):
            try:
                template_id_int = int(template_id)
            except (TypeError, ValueError) as e:
                raise ValueError(f"Email template_id must be an integer: {template_id!r}") from e
            stmt = select(EmailTemplate).where(
                EmailTemplate.id == template_id_int, EmailTemplate.is_active.is_(True)
            )
            if tenant_id is not None:
                stmt = stmt.where(EmailTemplate.tenant_id == tenant_id)
            template = (await db.execute(stmt)).scalar_one_or_none()
            if not template:
                raise ValueError(f"Email template {template_id_int} not found")
            return template

        if template_name:
            stmt = select(EmailTemplate).where(
                EmailTemplate.name == template_name, EmailTemplate.is_active.is_(True)
            )
            if tenant_id is not None:
                stmt = stmt.where(EmailTemplate.tenant_id == tenant_id)
            template = (await db.execute(stmt)).scalar_one_or_none()
            if not template:
                raise ValueError(f"Email template '{template_name}' not found")
            return template
        return None

    async def _resolve_groups(
        self,
        db: AsyncSession,
        input_data: dict[str, Any],
        step_definition: dict[str, Any],
        ids_key: str,
        names_key: str,
        generic_key: str,
    ) -> list[str]:
        """Resolve requested recipient groups into a deduplicated address list."""
        ids = self._config_values(step_definition.get(ids_key))
        names = self._config_values(step_definition.get(names_key))
        generic = self._config_values(step_definition.get(generic_key))
        for value in generic:
            if value.isdigit():
                ids.append(value)
            else:
                names.append(value)
        if not ids and not names:
            return []

        from sqlalchemy import select

        from app.models.email_templates import RecipientGroup

        if db is None:
            raise ValueError("Email recipient groups require database access")
        tenant_id = await self._tenant_for_run(db, input_data)
        stmt = select(RecipientGroup).where(RecipientGroup.is_active.is_(True))
        if tenant_id is not None:
            stmt = stmt.where(RecipientGroup.tenant_id == tenant_id)
        groups = (await db.execute(stmt)).scalars().all()
        by_id = {str(g.id): g for g in groups}
        by_name = {g.name: g for g in groups}

        found = []
        for value in ids:
            group = by_id.get(str(value))
            if group is None:
                raise ValueError(f"Recipient group id {value} not found")
            found.append(group)
        for value in names:
            group = by_name.get(value)
            if group is None:
                raise ValueError(f"Recipient group '{value}' not found")
            found.append(group)

        addresses: list[str] = []
        for group in found:
            addresses.extend(self._recipient_list(group.emails or "", input_data))
        return self._dedupe(addresses)

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
        definition = step_definition or {}
        to_list = self._recipient_list(definition.get("to", ""), input_data)
        cc_list = self._recipient_list(definition.get("cc"), input_data)
        bcc_list = self._recipient_list(definition.get("bcc"), input_data)
        subject_source = definition.get("subject", "") or ""
        body_source = definition.get("body", "") or ""

        wants_template = definition.get("template_id") not in (None, "") or bool(
            str(definition.get("template_name") or "").strip()
        )
        if wants_template:
            if db is None:
                raise ValueError("Email template resolution requires database access")
            try:
                template = await self._resolve_template(db, input_data, definition)
            except ValueError:
                # An explicit fallback subject and body keep old step definitions
                # usable even if the template was removed or renamed.
                if str(subject_source).strip() and str(body_source).strip():
                    template = None
                else:
                    raise
            if template is not None:
                if not str(subject_source).strip():
                    subject_source = template.subject or ""
                if not str(body_source).strip():
                    body_source = template.body or ""

        if db is not None:
            to_list = self._dedupe(
                to_list
                + await self._resolve_groups(
                    db, input_data, definition,
                    "recipient_group_ids", "recipient_group_names", "recipient_groups",
                )
            )
            cc_list = self._dedupe(
                cc_list
                + await self._resolve_groups(
                    db, input_data, definition,
                    "cc_group_ids", "cc_group_names", "cc_groups",
                )
            )
            bcc_list = self._dedupe(
                bcc_list
                + await self._resolve_groups(
                    db, input_data, definition,
                    "bcc_group_ids", "bcc_group_names", "bcc_groups",
                )
            )
        elif any(definition.get(k) for k in (
            "recipient_group_ids", "recipient_group_names", "recipient_groups",
            "cc_group_ids", "cc_group_names", "cc_groups",
            "bcc_group_ids", "bcc_group_names", "bcc_groups",
        )):
            raise ValueError("Email recipient groups require database access")

        subject = self._interpolate(subject_source, input_data)
        body = self._interpolate(body_source, input_data)

        if not to_list:
            raise ValueError("Email step requires a 'to' recipient")
        to = ", ".join(to_list)

        # M11 fix: run blocking SMTP I/O in a thread pool so the async event
        # loop is not blocked for the duration of the SMTP transaction.
        from app.services.email_service import send_email
        kwargs: dict[str, Any] = {"to": to, "subject": subject, "body": body}
        if cc_list:
            kwargs["cc"] = cc_list
        if bcc_list:
            kwargs["bcc"] = bcc_list
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(
            None, lambda: send_email(**kwargs)
        )

        if not result["sent"]:
            logger.warning(f"Email not sent to {to}: {subject} (SMTP not configured)")

        return result


class ConditionExecutor(BaseExecutor):
    """Evaluate conditions for branching"""

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
        routes = step_definition.get("routes")
        expression = "True"
        if isinstance(routes, list) and routes:
            expression = (routes[0].get("expression") or "").strip() or "True"
        else:
            expression = (step_definition.get("expression") or "").strip() or "True"

        # C2 fix: use shared AST-based safe evaluator instead of raw eval
        from app.services.safe_eval import SafeEvalError, safe_eval
        try:
            result = safe_eval(expression, input_data)
            return {
                "condition_met": bool(result),
                "executed_at": datetime.utcnow().isoformat()
            }
        except SafeEvalError as e:
            raise ValueError(
                f"Condition evaluation failed for expression {expression!r}: {e}"
            ) from e
        except Exception as e:
            raise ValueError(
                f"Condition evaluation failed for expression {expression!r}: "
                f"{type(e).__name__}: {e}"
            )


class DelayExecutor(BaseExecutor):
    """Add a delay/sleep"""

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
        # Engine item 12: numeric strings (templated input) now work, invalid
        # or oversized delays raise ValueError instead of TypeError/sleeping forever.
        seconds = _coerce_delay_seconds(step_definition.get("seconds", 0))

        if seconds > 0:
            await asyncio.sleep(seconds)

        return {
            "delayed_by": seconds,
            "executed_at": datetime.utcnow().isoformat()
        }


class FormExecutor(BaseExecutor):
    """Handle form collection steps (P2.3).

    Pulls the latest submission data for a form into the step output.
    If no submission exists, creates a new one from input_data.
    """

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
        form_id = step_definition.get("form_id")
        if not form_id:
            raise ValueError("Form step requires a 'form_id'")

        # Try to get existing submission for this form
        from app.core.database import async_session_factory
        from app.services.form_service import form_service

        # Engine item 7: only reuse a submission created by THIS workflow run.
        # Before, get_submissions(limit=1) picked the newest submission of the
        # form from any user/run/tenant, so a shared form leaked data across runs.
        run_id = input_data.get("_workflow_run_id")

        # Low finding: use the step's session when the engine passes one. Before,
        # this opened its own session (and form_service.submit_form committed it),
        # so a submission survived even when the step transaction rolled back and
        # a retried step could submit twice.
        session = db
        owned_cm = None
        if session is None:
            owned_cm = async_session_factory()
            if hasattr(owned_cm, "__aenter__"):
                session = await owned_cm.__aenter__()
            else:
                session = owned_cm
        owns_session = owned_cm is not None and hasattr(owned_cm, "__aenter__")
        created_new = False

        try:
            # Get the form
            form = await form_service.get_form(session, form_id)
            if not form:
                raise ValueError(f"Form {form_id} not found")

            # Get this run's latest submission (none when the run is unknown:
            # fail closed rather than reuse someone else's submission).
            submissions = []
            if run_id is not None:
                submissions = await form_service.get_submissions(
                    session, form_id, limit=1, run_id=int(run_id)
                )

            if submissions:
                # Use existing submission data from this run
                submission = submissions[0]
                submission_data = submission.data or {}
            else:
                # Create new submission from input_data
                # Filter input_data to only include form fields
                schema = form.schema_json or {}
                properties = schema.get("properties", {})

                filtered_data = {}
                for field_name, field_def in properties.items():
                    if field_name in input_data:
                        value = input_data[field_name]
                        # Type coercion based on schema
                        expected_type = field_def.get("type", "string")
                        if expected_type in ("number", "currency") and isinstance(value, (int, float)) and not isinstance(value, bool):
                            filtered_data[field_name] = float(value)
                        elif expected_type == "integer" and isinstance(value, int) or expected_type == "boolean" and isinstance(value, bool):
                            filtered_data[field_name] = value
                        else:
                            filtered_data[field_name] = str(value) if value is not None else ""

                # With the caller's session, leave the commit to the engine so
                # the submission is part of the step's transaction.
                submission = await form_service.submit_form(
                    session, form_id, filtered_data, commit=(db is None),
                    tenant_id=form.tenant_id,
                )
                created_new = True
                if run_id is not None:
                    submission.workflow_run_id = int(run_id)
                    if db is not None:
                        await session.flush()
                    else:
                        await session.commit()
                submission_data = submission.data
        finally:
            if owns_session:
                await owned_cm.__aexit__(None, None, None)

        return {
            "form_id": form_id,
            "submission_id": submission.id,
            "data": submission_data,
            "status": "form_submitted",
            "created_new": created_new,
            "executed_at": datetime.utcnow().isoformat(),
        }

    async def compensate(
        self,
        input_data: dict[str, Any],
        step_definition: dict[str, Any],
        output_data: dict[str, Any],
        db: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Residual 2: delete a submission this step created (reused ones stay)."""
        if not (output_data or {}).get("created_new"):
            return {"compensated": False, "note": "no new submission created"}
        submission_id = (output_data or {}).get("submission_id")
        if not submission_id or db is None:
            return {"compensated": False, "note": "no database session or submission id"}
        from app.models.forms import FormSubmission

        submission = await db.get(FormSubmission, int(submission_id))
        if submission is None:
            return {"compensated": False, "note": "submission already gone"}
        await db.delete(submission)
        await db.flush()
        return {"compensated": True, "deleted_submission_id": int(submission_id)}


class WebhookExecutor(BaseExecutor):
    """Handle webhook callbacks (P2.4).

    Makes an HTTP POST request to the configured URL with the input data as JSON.
    """

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
        url = step_definition.get("url")
        if not url:
            raise ValueError("Webhook step requires a 'url'")

        method = step_definition.get("method", "POST").upper()
        headers = step_definition.get("headers", {"Content-Type": "application/json"})
        timeout = step_definition.get("timeout", 30)

        # SSRF protection — validate and pin to one resolved public IP so a
        # DNS answer cannot change between the check and the connection.
        try:
            target, request_headers = _prepare_pinned_request(url, headers)
        except ValueError as e:
            raise ValueError(
                f"Webhook to private/loopback URL blocked for security: {url} ({e})"
            ) from e

        async with httpx.AsyncClient(timeout=timeout) as client:
            try:
                response = await client.request(
                    method=method,
                    url=target.url,
                    json=input_data,
                    headers=request_headers,
                    extensions=target.extensions,
                )

                return {
                    "status_code": response.status_code,
                    "headers": dict(response.headers),
                    "body": response.json() if _is_json_response(response) else response.text,
                    "executed_at": datetime.utcnow().isoformat(),
                }
            except Exception as e:
                logger.error(f"Webhook call to {url} failed: {e!s}")
                raise ValueError(f"Webhook call failed: {e!s}")


# ---------------------------------------------------------------------------
# C1 fix: Restricted namespace that blocks dangerous dunder attributes.
# Wraps every value returned from the sandbox so that attribute traversal
# (e.g. obj.__class__.__bases__) hits a gate before reaching the real object.
# ---------------------------------------------------------------------------

_DANGEROUS_ATTRS = frozenset({
    "__class__", "__bases__", "__subclasses__", "__mro__",
    "__globals__", "__closure__", "__code__", "__builtins__",
    "__dict__", "__getattribute__", "__setattr__", "__reduce__",
    "__reduce_ex__", "__setstate__", "__getstate__",
})


class _RestrictedProxy:
    """Wrap an object so that dangerous dunder attributes are blocked.

    Uses ``__getattribute__`` (not ``__getattr__``) so that *every* attribute
    access — including built-in dunders like ``__class__`` — passes through the
    gate before reaching the wrapped object.

    For ``isinstance`` / ``issubclass`` compatibility, ``__class__`` returns a
    synthetic class object whose ``__bases__`` and ``__subclasses__`` are also
    gated.
    """

    __slots__ = ("_obj",)

    def __init__(self, obj: Any):
        object.__setattr__(self, "_obj", obj)

    def __getattribute__(self, name: str) -> Any:
        # Let the proxy's own internal attributes pass through
        if name == "_obj":
            return object.__getattribute__(self, "_obj")
        # Proxy methods used by the sandbox's custom builtins
        if name in ("_getattr", "_hasattr", "_setattr"):
            return object.__getattribute__(self, name)
        if name == "__class__":
            # Return a synthetic class that preserves isinstance() but gates
            # further traversal (__bases__, __subclasses__).
            obj = object.__getattribute__(self, "_obj")
            return _SyntheticClass(type(obj))
        if name in _DANGEROUS_ATTRS:
            obj = object.__getattribute__(self, "_obj")
            raise AttributeError(
                f"'{type(obj).__name__}' sandbox attribute '{name}' blocked"
            )
        # Delegate to the wrapped object
        obj = object.__getattribute__(self, "_obj")
        val = getattr(obj, name)
        return _wrap(val)

    def __getitem__(self, key: Any) -> Any:
        obj = object.__getattribute__(self, "_obj")
        return _wrap(obj[key])

    def __iter__(self):
        obj = object.__getattribute__(self, "_obj")
        return (_wrap(item) for item in obj)

    def __len__(self) -> int:
        obj = object.__getattribute__(self, "_obj")
        return len(obj)

    def __bool__(self) -> bool:
        obj = object.__getattribute__(self, "_obj")
        return bool(obj)

    def __eq__(self, other: object) -> bool:
        obj = object.__getattribute__(self, "_obj")
        return obj == _unwrap(other)

    def __ne__(self, other: object) -> bool:
        obj = object.__getattribute__(self, "_obj")
        return obj != _unwrap(other)

    def __lt__(self, other: Any) -> bool:
        obj = object.__getattribute__(self, "_obj")
        return obj < _unwrap(other)

    def __le__(self, other: Any) -> bool:
        obj = object.__getattribute__(self, "_obj")
        return obj <= _unwrap(other)

    def __gt__(self, other: Any) -> bool:
        obj = object.__getattribute__(self, "_obj")
        return obj > _unwrap(other)

    def __ge__(self, other: Any) -> bool:
        obj = object.__getattribute__(self, "_obj")
        return obj >= _unwrap(other)

    def __contains__(self, item: Any) -> bool:
        obj = object.__getattribute__(self, "_obj")
        return item in obj

    def __add__(self, other: Any) -> Any:
        obj = object.__getattribute__(self, "_obj")
        return _wrap(obj + _unwrap(other))

    def __sub__(self, other: Any) -> Any:
        obj = object.__getattribute__(self, "_obj")
        return _wrap(obj - _unwrap(other))

    def __mul__(self, other: Any) -> Any:
        obj = object.__getattribute__(self, "_obj")
        return _wrap(obj * _unwrap(other))

    def __truediv__(self, other: Any) -> Any:
        obj = object.__getattribute__(self, "_obj")
        return _wrap(obj / _unwrap(other))

    def __mod__(self, other: Any) -> Any:
        obj = object.__getattribute__(self, "_obj")
        return _wrap(obj % _unwrap(other))

    def __str__(self) -> str:
        obj = object.__getattribute__(self, "_obj")
        return str(obj)

    def __repr__(self) -> str:
        obj = object.__getattribute__(self, "_obj")
        return repr(obj)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        """Allow calling proxied callables (e.g., bound methods like str.upper())."""
        obj = object.__getattribute__(self, "_obj")
        result = obj(*(_unwrap(a) for a in args), **{k: _unwrap(v) for k, v in kwargs.items()})
        return _wrap(result)

    # --- Custom getattr/hasattr/setattr that route through the proxy gate ---

    def _getattr(self, name: str, default: tuple) -> Any:
        """Called by the sandbox's builtins.getattr(obj, attr, default)."""
        if name in _DANGEROUS_ATTRS:
            if default:
                return _wrap(default[0])
            raise AttributeError(
                f"'{type(self._obj).__name__}' sandbox attribute '{name}' blocked"
            )
        val = getattr(self._obj, name, *default)
        return _wrap(val)

    def _hasattr(self, name: str) -> bool:
        """Called by the sandbox's builtins.hasattr(obj, attr)."""
        try:
            self._getattr(name, ())
            return True
        except AttributeError:
            return False

    def _setattr(self, name: str, value: Any) -> None:
        """Called by the sandbox's builtins.setattr(obj, attr, value)."""
        if name in _DANGEROUS_ATTRS:
            raise AttributeError(
                f"'{type(self._obj).__name__}' sandbox attribute '{name}' blocked"
            )
        setattr(self._obj, name, _unwrap(value))


class _SyntheticClass:
    """A lightweight class wrapper that preserves isinstance() but gates
    __bases__ / __subclasses__ / __mro__ traversal.

    Used as the return value for ``_RestrictedProxy.__class__`` so that
    ``isinstance(proxy, int)`` still works while blocking the classic
    ``().__class__.__bases__[0].__subclasses__()`` escape chain.
    """

    __slots__ = ("_real_cls",)

    def __init__(self, real_cls: type):
        object.__setattr__(self, "_real_cls", real_cls)

    def __getattribute__(self, name: str) -> Any:
        if name == "_real_cls":
            return object.__getattribute__(self, "_real_cls")
        real = object.__getattribute__(self, "_real_cls")
        if name in ("__bases__", "__subclasses__", "__mro__", "__mro_entries__"):
            raise AttributeError(
                f"sandbox attribute '{name}' blocked on {real.__name__}"
            )
        return getattr(real, name)

    def __instancecheck__(self, instance: Any) -> bool:
        real = object.__getattribute__(self, "_real_cls")
        # For isinstance(proxy, int): unwrap the proxy and check against real class
        if isinstance(instance, _RestrictedProxy):
            return isinstance(instance._obj, real)
        return isinstance(instance, real)

    def __subclasscheck__(self, subclass: type) -> bool:
        real = object.__getattribute__(self, "_real_cls")
        return issubclass(subclass, real)

    def __str__(self) -> str:
        real = object.__getattribute__(self, "_real_cls")
        return str(real)

    def __repr__(self) -> str:
        real = object.__getattribute__(self, "_real_cls")
        return repr(real)


def _wrap(obj: Any) -> Any:
    """Wrap an object in a RestrictedProxy.

    All values (including primitives) are wrapped so that attribute access
    on *any* sandbox value passes through the gate.
    """
    if obj is None:
        return obj  # None.__class__ is rarely useful; leave it bare
    # Never stack proxies on top of proxies: that made isinstance/unwrap checks
    # unstable and leaked a proxy into JSON results from safe_eval.
    if type(obj) is _RestrictedProxy:
        return obj
    return _RestrictedProxy(obj)


def _unwrap(obj: Any) -> Any:
    """Unwrap a RestrictedProxy (all layers) to get the real object."""
    while type(obj) is _RestrictedProxy:
        obj = object.__getattribute__(obj, "_obj")
    return obj


def _sandbox_isinstance(obj: Any, cls_tuple: Any) -> bool:
    """isinstance that unwraps proxies before checking.

    Allows ``isinstance(proxy_wrapping_int, int)`` to return True.
    The class argument is also unwrapped so that ``isinstance(x, proxy_wrapping_int)``
    works when the class itself comes from the sandbox.
    """
    real_obj = _unwrap(obj)
    if isinstance(cls_tuple, _RestrictedProxy):
        cls_tuple = cls_tuple._obj
    # Handle single class or tuple of classes
    if isinstance(cls_tuple, tuple):
        cls_tuple = tuple(_unwrap(c) if isinstance(c, _RestrictedProxy) else c for c in cls_tuple)
    return isinstance(real_obj, cls_tuple)


# H9: static gate on custom code. The proxy/dunder gate only applied to values
# read from input_data, so attribute access on literals such as
# ``().__class__.__bases__[0].__subclasses__()`` bypassed it. The AST check
# rejects every route to dunder/implementation attributes, imports and
# str.format attribute traversal before the code runs.
_BLOCKED_CODE_ATTRS = frozenset({
    # frame / code / function internals that expose globals or builtins
    "f_globals", "f_builtins", "f_locals", "f_back", "f_code",
    "gi_frame", "gi_code", "cr_frame", "cr_code", "ag_frame", "ag_code",
    "tb_frame", "tb_next", "func_globals", "func_code", "im_func", "im_self",
    # sandbox internals
    "_obj", "_getattr", "_hasattr", "_setattr", "_unwrap", "_wrap",
    # str.format can read attributes (e.g. "{0.__class__}") from a string
    # constant, which the AST attribute check cannot see.
    "format", "format_map",
})


def _validate_custom_code(code: str) -> None:
    """Reject custom code that tries to leave the sandbox (H9).

    Raises ``ValueError`` for syntax errors, imports, names or attributes that
    start with ``__``, and the blocked attribute list above.
    """
    import ast
    try:
        tree = ast.parse(code, "<custom_code>", "exec")
    except SyntaxError as exc:
        raise ValueError(f"Custom code has a syntax error: {exc}") from exc

    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            raise ValueError("Custom code cannot use imports")
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            raise ValueError(
                f"Custom code cannot access the reserved name {node.id!r}"
            )
        if isinstance(node, ast.Attribute):
            attr = node.attr
            if attr.startswith("__") or attr in _BLOCKED_CODE_ATTRS:
                raise ValueError(
                    f"Custom code cannot access attribute {attr!r}"
                )


# Audit events denied inside the custom-code child process (H9). The child
# inherits the backend process, so deny process creation, network access,
# native code loading and file opens (except the result file) at the C level
# as a second layer behind the restricted interpreter.
_BLOCKED_AUDIT_EVENTS = frozenset({
    "os.system", "os.exec", "os.fork", "os.forkpty", "os.posix_spawn",
    "os.spawn", "os.kill", "os.killpg", "os.remove", "os.unlink", "os.rmdir",
    "os.mkdir", "os.chmod", "os.chown", "os.truncate", "os.symlink",
    "os.link", "os.putenv", "os.unsetenv", "os.chdir", "os.chroot",
    "subprocess.Popen", "pty.spawn", "webbrowser.open",
    "socket.connect", "socket.bind", "socket.getaddrinfo",
    "socket.getnameinfo", "socket.sendto", "socket.sendmsg", "socket.gethostbyname",
    "ctypes.dlopen", "ctypes.dlsym", "ctypes.call_function", "ctypes.cdata",
    "shutil.rmtree", "shutil.move", "shutil.copyfile", "shutil.copytree",
    "glob.glob", "tempfile.mkstemp",
})
_BLOCKED_AUDIT_IMPORTS = frozenset({
    "os", "subprocess", "socket", "ctypes", "shutil", "sys", "importlib",
    "builtins", "pty", "multiprocessing", "signal", "inspect", "gc",
    "resource", "code", "marshal", "threading", "urllib", "http", "ftplib",
    "smtplib", "telnetlib", "webbrowser", "pathlib", "tempfile",
})


def _install_custom_code_audit_hook(result_path: str) -> None:
    """Install an irreversible audit hook in the custom-code child (H9)."""
    import sys as _s

    prefix = result_path

    def _hook(event, args):
        if event in _BLOCKED_AUDIT_EVENTS:
            raise PermissionError(
                f"custom code sandbox blocked operation: {event}"
            )
        if event == "import":
            mod = args[0] if args else ""
            root = str(mod).split(".")[0]
            if root in _BLOCKED_AUDIT_IMPORTS:
                raise PermissionError(
                    f"custom code sandbox blocked import: {mod}"
                )
        elif event == "open":
            path = args[0] if args else None
            if isinstance(path, int):
                raise PermissionError(
                    "custom code sandbox blocked file descriptor access"
                )
            if not isinstance(path, str) or not path.startswith(prefix):
                raise PermissionError(
                    f"custom code sandbox blocked file access: {path}"
                )
        elif event == "os.rename":
            src, dst = (args[0], args[1]) if len(args) >= 2 else (None, None)
            if not (isinstance(src, str) and isinstance(dst, str)
                    and src.startswith(prefix) and dst.startswith(prefix)):
                raise PermissionError(
                    "custom code sandbox blocked file rename"
                )

    _s.addaudithook(_hook)


def _custom_code_context():
    """Return a multiprocessing context that never forks the backend process.

    Engine item 10: the old code used ``mp.get_context("fork")`` from a
    thread-pool worker while uvicorn/asyncio/SQLAlchemy threads were running.
    Forking a multi-threaded process can deadlock the child (inherited locks,
    Queue/pipe state) and only exists on POSIX. Prefer ``forkserver`` (a clean
    single-threaded server process forks each worker) and fall back to
    ``spawn`` where forkserver is unavailable.
    """
    methods = mp.get_all_start_methods()
    if "forkserver" in methods:
        return mp.get_context("forkserver")
    if "spawn" in methods:
        return mp.get_context("spawn")
    return mp.get_context()


def _custom_code_worker(code: str, input_data: dict[str, Any], result_path: str, timeout: int) -> None:
    """Run custom code inside a child process and report the result by writing it
    to ``result_path`` (a temp file).

    A temp-file channel is used instead of a multiprocessing ``Queue`` on purpose:
    under heavy concurrent-fork load from a multi-threaded parent, the child has
    been observed blocking *inside* ``Queue.put()`` even though its code finished
    in milliseconds (the inherited queue's feeder/pipe path deadlocks). Writing a
    file avoids that fragile put()/feeder-thread path entirely.

    Resource limits (CPU time + address space) are applied *inside* the child so a
    runaway step cannot exhaust host resources. See findings/PythonWorkflow-Findings.md #1.
    """
    import os as _os
    import pickle as _pickle

    def _d(msg):
        # Engine item 10: no raw stderr diagnostics to the server log; keep
        # child lifecycle details at debug level only.
        try:
            logger.debug("custom code child pid=%s: %s", _os.getpid(), msg)
        except Exception:
            pass

    try:
        # Hard CPU-time ceiling with a small grace margin above the configured
        # timeout; an address-space cap bounds memory-based DoS. No core dumps.
        resource.setrlimit(resource.RLIMIT_CPU, (timeout + 5, timeout + 5))
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
        try:
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        except Exception:
            pass
        # H9: the forked child inherits the backend environment (DB URL,
        # SECRET_KEY, SMTP/AI keys, ...). Remove it and deny dangerous
        # operations at the C level via an irreversible audit hook. Only the
        # result temp file may be opened/renamed.
        _os.environ.clear()
        _install_custom_code_audit_hook(result_path)
        _d("rlimits set, env cleared, audit hook installed")
        data = CustomCodeExecutor()._run_code(code, input_data, timeout)
        _d(f"code done result_bytes={len(_pickle.dumps(data))}")
        _write_result(result_path, ("ok", data))
        _d("result written")
    except BaseException as exc:  # noqa: BLE001 - re-raised in the parent
        _d(f"exc {type(exc).__name__}: {str(exc)[:80]}")
        # Store type name + message (not the exception object) so the parent can
        # reconstruct an equivalent exception without relying on picklability.
        _write_result(result_path, ("err", type(exc).__name__, str(exc)))
    _d("worker exiting")


def _write_result(result_path: str, record) -> None:
    """Atomically write ``record`` (pickled) to ``result_path`` so the parent
    never observes a partially written file."""
    import os as _os
    import pickle as _pickle
    tmp = f"{result_path}.tmp.{_os.getpid()}"
    try:
        with open(tmp, "wb") as _f:
            _pickle.dump(record, _f, protocol=_pickle.HIGHEST_PROTOCOL)
            _f.flush()
            _os.fsync(_f.fileno())
        _os.replace(tmp, result_path)
    except Exception:
        # Last resort: leave a marker so the parent stops polling and times out
        # rather than waiting forever on a file that will never be valid.
        try:
            with open(tmp, "wb") as _f:
                _f.write(b"<cc-write-error>")
            _os.replace(tmp, result_path)
        except Exception:
            pass


# Exceptions we can reconstruct by name in the parent. Unknown types fall back to
# RuntimeError so a custom exception still surfaces (wrapped by execute()).
_EXCEPTION_TYPES = {
    "ValueError": ValueError,
    "TypeError": TypeError,
    "KeyError": KeyError,
    "IndexError": IndexError,
    "RuntimeError": RuntimeError,
    "ZeroDivisionError": ZeroDivisionError,
    "OverflowError": OverflowError,
    "FloatingPointError": FloatingPointError,
    "ImportError": ImportError,
    "ModuleNotFoundError": ModuleNotFoundError,
    "NameError": NameError,
    "AttributeError": AttributeError,
    "OSError": OSError,
    "IOError": IOError,
}


def _reconstruct_exception(err_type: str, err_msg: str) -> BaseException:
    cls = _EXCEPTION_TYPES.get(err_type, RuntimeError)
    try:
        return cls(err_msg)
    except Exception:
        return RuntimeError(err_msg)


def _run_custom_code_in_docker(code: str, input_data: dict[str, Any], timeout: int) -> dict[str, Any]:
    """Residual 1: run custom code in a locked-down, network-less container.

    Enabled with ``CUSTOM_CODE_SANDBOX_MODE=docker``. The backend source is mounted
    read-only and the container runs as an unprivileged user with all capabilities
    dropped, a read-only root filesystem, no network, a small /tmp, and memory/PID
    limits. The Python-level AST sandbox in ``_custom_code_worker`` still applies
    inside the container.
    """
    import base64
    import pickle as _pickle
    import shutil
    import subprocess
    from pathlib import Path

    from app.core.config import settings

    docker = shutil.which("docker")
    if not docker:
        raise ValueError("custom_code_sandbox_mode='docker' requires the docker CLI")
    app_root = Path(__file__).resolve().parents[2]
    image = (
        getattr(settings, "custom_code_docker_image", "pythonworkflow-backend:latest")
        or "pythonworkflow-backend:latest"
    )
    runner = (
        "import base64,pickle,sys;"
        "from app.services.step_executors import _custom_code_worker;"
        "code,data,timeout=pickle.loads(sys.stdin.buffer.read());"
        "path='/tmp/cc_result.pkl';"
        "_custom_code_worker(code,data,path,timeout);"
        "sys.stdout.buffer.write(base64.b64encode(open(path,'rb').read()))"
    )
    cmd = [
        docker, "run", "--rm", "-i", "--network", "none", "--read-only",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--pids-limit", "64", "--memory", "256m",
        "--tmpfs", "/tmp:rw,size=32m", "--user", "65534:65534",
        "-e", "PYTHONPATH=/app", "-v", f"{app_root}:/app:ro",
        image, "python", "-c", runner,
    ]
    payload = _pickle.dumps((code, input_data, timeout))
    try:
        completed = subprocess.run(
            cmd, input=payload, capture_output=True, timeout=timeout + 15, check=False
        )
    except subprocess.TimeoutExpired:
        raise TimeoutError(
            f"Custom code step exceeded timeout of {timeout}s and was terminated"
        ) from None
    if completed.returncode != 0:
        err = completed.stderr.decode("utf-8", "replace")[:500]
        raise RuntimeError(f"Custom code sandbox container failed: {err}")
    try:
        record = _pickle.loads(base64.b64decode(completed.stdout))  # nosec B301 - own container output
    except Exception as exc:
        raise RuntimeError("Custom code sandbox container returned no valid result") from exc
    status = record[0] if isinstance(record, tuple) and record else None
    if status == "err":
        _, err_type, err_msg = record
        raise _reconstruct_exception(err_type, err_msg)
    return record[1]


class CustomCodeExecutor(BaseExecutor):
    """Execute custom Python code in a thread with timeout (P2.4).

    Trust boundary (C1 fix):
    - Code runs in a restricted namespace with only ``input_data`` and
      ``output`` available.
    - All values returned from the sandbox are wrapped in ``_RestrictedProxy``
      which blocks dangerous dunder attributes (``__class__``, ``__bases__``,
      ``__subclasses__``, ``__globals__``, etc.).
    - Builtins are restricted to a safe subset; ``getattr``/``hasattr``/
      ``setattr`` route through the proxy so dunder traversal is caught.
    - Execution is bounded by a timeout (default 30s, configurable via
      step_definition["timeout"]).
    - Code is run in a separate thread to prevent blocking the async event
      loop.
    """

    DEFAULT_TIMEOUT = 60

    def _run_code(self, code: str, input_data: dict[str, Any], timeout: int) -> dict[str, Any]:
        """Synchronous code execution in restricted namespace."""
        # H9: reject code before running it (dunder/frame/format/import checks).
        _validate_custom_code(code)
        # Wrap input_data so that every value accessed by the user code is
        # proxied through _RestrictedProxy.
        wrapped_input = {k: _wrap(v) for k, v in (input_data or {}).items()}
        output_dict: dict[str, Any] = {}
        local_vars = {"input_data": wrapped_input, "output": output_dict}

        # Restrict builtins to safe subset.  getattr/hasattr/setattr are
        # customised so they route through the proxy gate.
        safe_builtins: dict[str, Any] = {
            "len": len,
            "str": str,
            "int": int,
            "float": float,
            "bool": bool,
            "list": list,
            "dict": dict,
            "tuple": tuple,
            "set": set,
            "range": range,
            "enumerate": enumerate,
            "zip": zip,
            "map": map,
            "filter": filter,
            "sorted": sorted,
            "reversed": reversed,
            "min": min,
            "max": max,
            "sum": sum,
            "abs": abs,
            "round": round,
            "isinstance": _sandbox_isinstance,
            "issubclass": issubclass,
            # Custom getattr/hasattr/setattr that route through the proxy gate
            "getattr": lambda obj, attr, *default: _RestrictedProxy(obj)._getattr(attr, default),
            "hasattr": lambda obj, attr: _RestrictedProxy(obj)._hasattr(attr),
            "setattr": lambda obj, attr, value: _RestrictedProxy(obj)._setattr(attr, value),
            "print": print,
            # NOTE: ``type`` is intentionally omitted. Exposing the real
            # ``type`` builtin lets user code obtain a genuine class object
            # (e.g. ``type("")`` -> ``str``) whose ``__subclasses__`` /
            # ``__mro__`` are not proxied, enabling the classic sandbox-escape
            # chain to reach ``os.system``. See findings/PythonWorkflow-Findings.md #1.
            "repr": repr,
            "ord": ord,
            "chr": chr,
            "hex": hex,
            "oct": oct,
            "bin": bin,
            "pow": pow,
            "divmod": divmod,
            "any": any,
            "all": all,
            "iter": iter,
            "next": next,
            "callable": callable,
            # Exception classes
            "Exception": Exception,
            "ValueError": ValueError,
            "TypeError": TypeError,
            "KeyError": KeyError,
            "IndexError": IndexError,
            "RuntimeError": RuntimeError,
            "AttributeError": AttributeError,
            "ImportError": ImportError,
            "NameError": NameError,
            "ZeroDivisionError": ZeroDivisionError,
            "OverflowError": OverflowError,
            "FloatingPointError": FloatingPointError,
        }

        exec(code, {"__builtins__": safe_builtins}, local_vars)  # nosec B102 - deliberate sandbox-executed AST-validated user code

        # Unwrap output values before returning
        return {k: _unwrap(v) for k, v in (output_dict or {}).items()}

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
        code = step_definition.get("code", "")
        if not code:
            raise ValueError("Custom code step requires 'code'")

        timeout = step_definition.get("timeout", self.DEFAULT_TIMEOUT)

        from app.core.config import settings

        sandbox_mode = str(
            getattr(settings, "custom_code_sandbox_mode", "subprocess") or "subprocess"
        ).strip().lower()
        if sandbox_mode == "docker":
            loop = asyncio.get_running_loop()
            try:
                output = await loop.run_in_executor(
                    None, _run_custom_code_in_docker, code, input_data, timeout
                )
            except TimeoutError:
                raise
            except Exception as e:
                raise ValueError(f"Custom code execution failed: {e!s}")
            return {
                **output,
                "executed_at": datetime.utcnow().isoformat(),
            }

        # Run in a child process so we can enforce a *hard* wall-clock timeout
        # (terminate a runaway / infinite-loop step) and apply per-process
        # resource limits. run_in_executor keeps the event loop free while the
        # blocking Process.join(timeout) runs in a thread-pool worker.
        def _run_blocking():
            import os as _os
            import pickle as _pickle
            import tempfile as _tempfile
            import time as _t
            import uuid as _uuid
            # Engine item 10: never fork the multi-threaded parent process.
            ctx = _custom_code_context()
            # Unique temp file for this step's result. The child writes it as soon
            # as its code finishes; the parent polls for it. This avoids the
            # multiprocessing Queue put()/feeder-thread deadlock seen under heavy
            # concurrent-fork load (child blocked in put() despite fast code).
            result_path = _os.path.join(
                _tempfile.gettempdir(),
                f"cc_result_{_os.getpid()}_{_uuid.uuid4().hex}",
            )
            proc = ctx.Process(
                target=_custom_code_worker, args=(code, input_data, result_path, timeout)
            )
            proc.start()

            def _load_record():
                with open(result_path, "rb") as _f:
                    # reads the pickled result written by this process's own child
                    return _pickle.load(_f)  # nosec B301 - trusted own-child output file

            _deadline = _t.monotonic() + timeout + 2.0
            record = None
            while True:
                try:
                    if _os.path.exists(result_path):
                        record = _load_record()
                        break
                except Exception:
                    # File may be mid-write or not yet flushed; keep polling.
                    pass
                if not proc.is_alive():
                    # Child exited without producing a usable result file.
                    try:
                        record = _load_record()
                        break
                    except Exception:
                        pass
                    logger.debug("Custom code step child exited without a result")
                    proc.terminate()
                    try:
                        proc.join(5)
                    except Exception:
                        pass
                    raise TimeoutError(
                        "Custom code step exited without delivering a result"
                    )
                if _t.monotonic() >= _deadline:
                    _cstate = "?"
                    try:
                        with open(f"/proc/{proc.pid}/status") as _sf:
                            _cstate = next(
                                (line.split(None, 1)[1].strip()
                                 for line in _sf.read().splitlines()
                                 if line.startswith("State:")), "?"
                            )
                    except Exception:
                        pass
                    logger.debug(
                        "Custom code step timeout=%ss child_state=%s", timeout, _cstate
                    )
                    proc.terminate()
                    try:
                        proc.join(5)
                    except Exception:
                        pass
                    raise TimeoutError(
                        f"Custom code step exceeded timeout of {timeout}s and was terminated"
                    )
                # Yield CPU between polls: a tight busy-wait in many concurrent
                # thread-pool threads starves the main event loop under full-suite
                # load (manifested as flaky "run did not finish in time" in
                # test_retry_backoff). A short sleep keeps latency low (~50ms) while
                # letting other work proceed.
                _t.sleep(0.05)

            # Reap the child (bounded) so zombies do not accumulate across many steps.
            try:
                proc.join(2)
            except Exception:
                pass
            try:
                _os.unlink(result_path)
            except Exception:
                pass

            status = record[0] if isinstance(record, tuple) and record else None
            if status == "err":
                _, err_type, err_msg = record
                raise _reconstruct_exception(err_type, err_msg)
            return record[1]

        loop = asyncio.get_running_loop()
        try:
            output = await loop.run_in_executor(None, _run_blocking)
        except TimeoutError:
            raise
        except Exception as e:
            raise ValueError(f"Custom code execution failed: {e!s}")

        return {
            **output,
            "executed_at": datetime.utcnow().isoformat(),
        }

    async def compensate(
        self,
        input_data: dict[str, Any],
        step_definition: dict[str, Any],
        output_data: dict[str, Any],
        db: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Custom code can do arbitrary side effects; these cannot be undone safely."""
        return {
            "compensated": False,
            "note": "custom code side effects cannot be reversed automatically",
        }


class CalculationExecutor(BaseExecutor):
    """Safe calculation executor using condition machinery (P5.1).

    Reuses the strict eval from P1 with a safe namespace.
    Expression is evaluated against `data` (step input).

    INCIDENT_CHANGE_PLAN Phase 0.4: When step_definition includes
    ``date_target_key``, the evaluated result is interpreted as an ISO
    datetime string and a ``DateTarget`` record is created so that
    calendar-based deadlines can be tracked independently of SLA/OLA.

    ``date_targets`` adds ordered milestone/named targets. Each item is
    ``{"key": "...", "expression": "data['some_date']"}`` (``target_key`` is
    accepted as an alias for ``key``). Each expression is evaluated with
    safe_eval; bad expressions fail the step, while missing/invalid date
    values are logged and skipped. ``date_targets_created`` lists every
    created target as ``{"target_key": key, "id": id}``.
    """

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
        expression = step_definition.get("expression", "")
        if not expression:
            raise ValueError("Calculation step requires an 'expression'")

        # C2 fix: use shared AST-based safe evaluator instead of raw eval
        from app.services.safe_eval import SafeEvalError, safe_eval
        try:
            result = safe_eval(expression, input_data)
        except SafeEvalError as e:
            raise ValueError(f"Calculation failed for expression {expression!r}: {e}") from e
        except Exception as e:
            raise ValueError(f"Calculation failed for expression {expression!r}: {type(e).__name__}: {e}")

        output = {
            "result": result,
            "expression": expression,
            "executed_at": datetime.utcnow().isoformat(),
        }

        date_target_key = step_definition.get("date_target_key")
        date_targets = step_definition.get("date_targets")
        created_targets: list[dict[str, Any]] = []

        # Phase 0.4: create DateTarget when date_target_key is present
        if date_target_key and db is not None:
            output["date_target_key"] = date_target_key
            target_id = await self._create_date_target(db, input_data, date_target_key, result)
            output["date_target_created"] = target_id
            if target_id > 0:
                created_targets.append({"target_key": date_target_key, "id": target_id})

        if date_targets is not None and db is not None:
            if not isinstance(date_targets, list):
                raise ValueError("Calculation step 'date_targets' must be a list")
            for index, spec in enumerate(date_targets):
                if not isinstance(spec, dict):
                    raise ValueError(f"date_targets[{index}] must be an object")
                target_key = spec.get("key") or spec.get("target_key")
                target_expr = (spec.get("expression") or "").strip()
                if not target_key or not target_expr:
                    raise ValueError(
                        f"date_targets[{index}] requires 'key' and 'expression'"
                    )
                # Expression failures fail closed (same as the main expression);
                # invalid/missing dates are handled by _create_date_target (skip).
                try:
                    target_value = safe_eval(target_expr, input_data)
                except SafeEvalError as e:
                    raise ValueError(
                        f"Calculation failed for date_targets[{index}] expression "
                        f"{target_expr!r}: {e}"
                    ) from e
                except Exception as e:
                    raise ValueError(
                        f"Calculation failed for date_targets[{index}] expression "
                        f"{target_expr!r}: {type(e).__name__}: {e}"
                    ) from e
                target_id = await self._create_date_target(
                    db, input_data, str(target_key), target_value
                )
                if target_id > 0:
                    created_targets.append({"target_key": str(target_key), "id": target_id})

        if date_target_key or date_targets is not None:
            output["date_targets_created"] = created_targets

        return output

    @staticmethod
    async def _create_date_target(db: AsyncSession, input_data: dict[str, Any], target_key: str, result) -> int:
        """Persist a DateTarget record and return its ID."""
        from app.models.date_targets import DateTarget

        # Resolve workflow_run_id from input_data (set by engine at step execution)
        run_id = input_data.get("_workflow_run_id") or input_data.get("workflow_run_id")
        if not run_id:
            logger.warning(f"date_target_key '{target_key}' — no workflow_run_id in input_data, skipping creation")
            return -1

        # Phase 4.3: stamp the originating step so the run inspector can annotate its node
        step_ref = input_data.get("_workflow_step_id")
        try:
            step_id = int(step_ref) if step_ref is not None else None
        except (TypeError, ValueError):
            step_id = None

        # Parse the result as an ISO datetime
        try:
            if isinstance(result, str):
                target_dt = datetime.fromisoformat(result.replace("Z", "+00:00"))
            elif isinstance(result, datetime):
                target_dt = result
            else:
                logger.warning(f"date_target_key '{target_key}' — result is not a datetime string ({type(result).__name__}), skipping")
                return -1
        except (ValueError, TypeError) as e:
            logger.error(f"date_target_key '{target_key}' — failed to parse result as datetime: {e}")
            return -1

        # Inherit the run's tenant: date_targets.tenant_id is NOT NULL in
        # production and the executor has no request context of its own.
        from sqlalchemy import select

        from app.models.schemas import WorkflowRun

        tenant_result = await db.execute(
            select(WorkflowRun.tenant_id).where(WorkflowRun.id == int(run_id))
        )
        tenant_id = tenant_result.scalar_one_or_none()

        target = DateTarget(
            tenant_id=tenant_id,
            workflow_run_id=int(run_id),
            step_id=step_id,
            target_key=target_key,
            target_datetime=target_dt,
            status="pending",
        )
        db.add(target)
        await db.flush()
        logger.info(f"Created DateTarget {target.id} for key '{target_key}' on run #{run_id}")
        return target.id


class TransformExecutor(BaseExecutor):
    """Data transform / map / merge node (M2).

    Applies an ordered list of field ``operations`` to derive a new object from
    the step input, so non-trivial rename / restructure / merge / join /
    derived-object work does not require dropping into ``custom_code``. Each
    operation is
    applied in order to a working copy of the step input; the resulting object is
    returned under ``transformed`` (merged into ``run.input_data`` for downstream
    steps).

    Supported operations (all optional, applied top-to-bottom):

    * ``rename``   -- ``{"op": "rename", "fields": {"old": "new"}}``
    * ``remove``   -- ``{"op": "remove", "fields": ["k", ...]}``
    * ``set``      -- ``{"op": "set", "fields": {"k": value}}`` (value may use
                      ``$input.*`` references, resolved against the current
                      working data so later ops can reference earlier output)
    * ``project``  -- ``{"op": "project", "fields": ["k", ...]}`` (keep only these)
    * ``merge``    -- ``{"op": "merge", "fields": <obj | "$input.src">}`` (deep merge)
    * ``map``      -- ``{"op": "map", "items_field": "k", "operations": [...]}``
                      (apply the sub-operations to each element of list ``k``)
    * ``join``     -- ``{"op": "join", "left_field": "k", "right": <list | "$input.r">,
                      "on": "key"}`` (left join; matching right fields are attached)

    ``{{ ... }}`` templates in the definition are pre-resolved by the engine;
    only ``$input.*`` references are interpolated here.
    """

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
        operations = step_definition.get("operations")
        if not isinstance(operations, list) or not operations:
            raise ValueError("Transform step requires a non-empty 'operations' list")

        data = dict(input_data or {})
        applied = 0
        for op in operations:
            data = self._apply_op(data, op)
            applied += 1

        return {
            "transformed": data,
            "operations_applied": applied,
            "executed_at": datetime.utcnow().isoformat(),
        }

    # -- operation dispatch -------------------------------------------------- #
    def _apply_op(self, data: dict[str, Any], op: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(op, dict) or "op" not in op:
            raise ValueError(f"Invalid transform operation: {op!r} (expected an 'op' key)")
        kind = op["op"]
        handler = getattr(self, f"_op_{kind}", None)
        if handler is None:
            raise ValueError(f"Unknown transform operation '{kind}'")
        return handler(data, op)

    def _op_rename(self, data, op):
        mapping = op.get("fields", {})
        if not isinstance(mapping, dict):
            raise ValueError("rename 'fields' must be an object of {old: new}")
        result = {}
        for key, value in data.items():
            new_key = mapping.get(key, key)
            if new_key in result:
                # Low finding: silently overwrote the earlier value, dropping
                # data when two keys mapped to the same target.
                raise ValueError(
                    f"rename would overwrite existing key {new_key!r}; "
                    f"target keys must be unique"
                )
            result[new_key] = value
        return result

    def _op_remove(self, data, op):
        fields = op.get("fields", [])
        if not isinstance(fields, list):
            raise ValueError("remove 'fields' must be a list")
        drop = set(fields)
        return {k: v for k, v in data.items() if k not in drop}

    def _op_project(self, data, op):
        fields = op.get("fields", [])
        if not isinstance(fields, list):
            raise ValueError("project 'fields' must be a list")
        keep = set(fields)
        return {k: v for k, v in data.items() if k in keep}

    def _op_set(self, data, op):
        fields = op.get("fields", {})
        if not isinstance(fields, dict):
            raise ValueError("set 'fields' must be an object of {key: value}")
        result = dict(data)
        for key, raw in fields.items():
            result[key] = self._interpolate_value(raw, data)
        return result

    def _op_merge(self, data, op):
        source = op.get("fields")
        if source is None:
            raise ValueError("merge requires a 'fields' object or '$input.*' source")
        src = self._interpolate_value(source, data) if isinstance(source, str) else source
        if not isinstance(src, dict):
            raise ValueError("merge source must resolve to an object")
        return self._deep_merge(dict(data), src)

    def _op_map(self, data, op):
        items_field = op.get("items_field")
        if not items_field:
            raise ValueError("map requires 'items_field'")
        sub_ops = op.get("operations", [])
        if not isinstance(sub_ops, list):
            raise ValueError("map 'operations' must be a list")
        raw = data.get(items_field)
        if not isinstance(raw, list):
            raise ValueError(f"map 'items_field' '{items_field}' must be an existing list")
        result = []
        for item in raw:
            elem = dict(item) if isinstance(item, dict) else {"value": item}
            for sub in sub_ops:
                elem = self._apply_op(elem, sub)
            result.append(elem)
        new_data = dict(data)
        new_data[items_field] = result
        return new_data

    def _op_join(self, data, op):
        left_field = op.get("left_field")
        right = op.get("right")
        on = op.get("on")
        if not left_field or right is None or on is None:
            raise ValueError("join requires 'left_field', 'right', and 'on'")
        left = data.get(left_field)
        if not isinstance(left, list):
            raise ValueError(f"join 'left_field' '{left_field}' must be a list")
        right_list = self._interpolate_value(right, data) if isinstance(right, str) else right
        if not isinstance(right_list, list):
            raise ValueError("join 'right' must resolve to a list")
        result = []
        for left_rec in left:
            merged = dict(left_rec) if isinstance(left_rec, dict) else {"value": left_rec}
            matches = [
                right_rec for right_rec in right_list
                if isinstance(right_rec, dict) and right_rec.get(on) == merged.get(on)
            ]
            if not matches:
                result.append(merged)
                continue
            # Low finding: join stopped at the first matching right record, so
            # duplicate keys on the right were silently dropped. Emit one row
            # per match (many-to-many), like a SQL join.
            for right_rec in matches:
                row = dict(merged)
                row.update(right_rec)
                result.append(row)
        new_data = dict(data)
        new_data[left_field] = result
        return new_data

    # -- helpers ------------------------------------------------------------- #
    @staticmethod
    def _deep_merge(dst: dict[str, Any], src: dict[str, Any]) -> dict[str, Any]:
        for key, value in src.items():
            if isinstance(value, dict) and isinstance(dst.get(key), dict):
                TransformExecutor._deep_merge(dst[key], value)
            else:
                dst[key] = value
        return dst

    def _interpolate_value(self, value: Any, input_data: dict[str, Any]) -> Any:
        """Recursively interpolate $input.* references (same style as other executors)."""
        if isinstance(value, str) and value.startswith("$input."):
            field = value[len("$input."):]
            return input_data.get(field, value)
        elif isinstance(value, dict):
            return {k: self._interpolate_value(v, input_data) for k, v in value.items()}
        elif isinstance(value, list):
            return [self._interpolate_value(item, input_data) for item in value]
        return value


class JoinExecutor(BaseExecutor):
    """Workflow-level output aggregation / join node (M9).

    Unlike ``TransformExecutor``'s data-level ``join`` operation, this node
    collects *branch outputs* from a fan-in and publishes one deterministic,
    aliased object for downstream steps.

    Definition::

        {
          "sources": [
            {"step_id": 12, "as": "validation"},
            {"step_id": 13, "as": "enrichment"},
            {"key": "manual_input", "as": "manual"}
          ],
          "output_key": "joined",
          "include_input": false,
          "missing": "error"
        }

    * ``step_id`` sources read the latest completed/skipped ``StepInstance`` for
      the current run from the database (the engine injects ``_workflow_run_id``).
      Real graph edges must still wire the branches into this step — source
      declarations only select and alias outputs, they do not create edges.
    * ``key`` sources read an already-flat ``$input`` key. Useful when a branch
      published a value directly into run state and for unit testing.
    * ``as`` gives each source a stable alias, avoiding collisions when branches
      both emit keys like ``rows``. With no ``sources``, all non-meta input keys
      are collected under ``output_key``.
    * ``include_input`` defaults to false when sources are declared and true
      otherwise. ``missing: "skip"`` omits absent sources; the default fails
      closed so a broken join is visible instead of silently producing partial data.

    Read-only: the default ``BaseExecutor.compensate`` no-op is correct.
    """

    META_KEYS = {"_workflow_run_id", "_workflow_step_id"}

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
        sources = step_definition.get("sources") or []
        if not isinstance(sources, list):
            raise ValueError("Join 'sources' must be a list")

        raw_output_key = step_definition.get("output_key")
        output_key = "joined" if raw_output_key is None else raw_output_key
        if not isinstance(output_key, str) or not output_key.strip():
            raise ValueError("Join 'output_key' must be a non-empty string")

        missing_policy = str(step_definition.get("missing", "error")).lower()
        if missing_policy not in ("error", "skip"):
            raise ValueError("Join 'missing' must be 'error' or 'skip'")

        include_input = step_definition.get(
            "include_input", not bool(sources)
        )
        joined = {
            k: v for k, v in (input_data or {}).items() if k not in self.META_KEYS
        } if include_input else {}

        resolved = []
        missing = []
        # Validate every source before any I/O so a bad definition fails with a
        # precise message even when it contains a step_id source.
        parsed = [self._parse_source(source, index) for index, source in enumerate(sources)]
        db_outputs = await self._load_step_outputs(sources, input_data, db) if any(
            step_id is not None for step_id, _, _ in parsed
        ) else {}

        for step_id, key, alias in parsed:
            value = None
            found = False

            if step_id is not None:
                key = ("step_id", step_id)
                if key in db_outputs:
                    value = db_outputs[key]
                    found = True
            elif key is not None:
                found = key in (input_data or {})
                if found:
                    value = (input_data or {})[key]

            if not found:
                if missing_policy == "error":
                    raise ValueError(
                        f"Join source {step_id if step_id is not None else key!r} "
                        "has no completed output in this run"
                    )
                missing.append(str(step_id if step_id is not None else key))
                continue

            alias = alias or str(step_id if step_id is not None else key)
            if isinstance(value, dict):
                TransformExecutor._deep_merge(joined.setdefault(alias, {}), value)
            else:
                joined[alias] = value
            resolved.append({
                "step_id": step_id,
                "key": key if step_id is None else None,
                "as": alias,
                "status": "resolved",
            })

        if not sources:
            for key, value in (input_data or {}).items():
                if key not in self.META_KEYS:
                    joined[key] = value

        return {
            output_key: joined,
            "sources": resolved,
            "source_count": len(resolved),
            "missing_sources": missing,
            "executed_at": datetime.utcnow().isoformat(),
        }

    def _parse_source(self, source: Any, index: int):
        """Return ``(step_id, input_key, alias)`` for one source declaration."""
        if isinstance(source, dict):
            step_id = source.get("step_id")
            key = source.get("key")
            alias = source.get("as")
        else:
            step_id = None
            key = source
            alias = None

        if step_id is not None:
            try:
                step_id = int(step_id)
            except (TypeError, ValueError) as e:
                raise ValueError(f"Join source #{index} has invalid step_id: {step_id!r}") from e
        elif key is None or not str(key):
            raise ValueError(f"Join source #{index} needs a 'step_id' or 'key'")

        if alias is not None and (not isinstance(alias, str) or not alias.strip()):
            raise ValueError(f"Join source #{index} has an invalid alias: {alias!r}")
        return step_id, key, alias

    async def _load_step_outputs(self, sources, input_data: dict[str, Any], db):
        """Fetch latest completed/skipped outputs for all step_id sources at once."""
        if db is None:
            raise ValueError(
                "Join sources with 'step_id' require a database session "
                "(use 'key' sources for flat $input values)"
            )
        run_id = input_data.get("_workflow_run_id")
        if run_id is None:
            raise ValueError("Join 'step_id' sources require the current workflow run id")

        step_ids = []
        for source in sources:
            if isinstance(source, dict) and source.get("step_id") is not None:
                try:
                    step_ids.append(int(source["step_id"]))
                except (TypeError, ValueError):
                    continue
        if not step_ids:
            return {}

        from app.models.schemas import StepInstance  # local import avoids engine cycles

        stmt = (
            select(StepInstance)
            .where(
                StepInstance.workflow_run_id == run_id,
                StepInstance.step_id.in_(step_ids),
                StepInstance.status.in_(["completed", "skipped"]),
            )
            .order_by(StepInstance.id.desc())
        )
        result = await db.execute(stmt)
        outputs = {}
        for instance in result.scalars().all():
            marker = ("step_id", instance.step_id)
            if marker not in outputs:  # first row is the latest attempt
                outputs[marker] = dict(instance.output_data or {})
        return outputs


class ReportExecutor(BaseExecutor):
    """Render read-only report (P5.3), including SQL query execution.

    Delegates read operations to the shared query_executor service (Phase 4).
    Supports visual_query format from the QueryBuilder component (Phase 3).
    """

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
        report_type = step_definition.get("report_type", "table")
        title = step_definition.get("title", "Report")
        data_source_step_id = step_definition.get("data_source_step_id")

        # Phase 3: Check for visual_query format from QueryBuilder
        visual_query = step_definition.get("visual_query")
        if visual_query and isinstance(visual_query, dict):
            return await self._execute_visual_query(title, step_definition, visual_query, input_data, db)

        if report_type == "sql_query":
            return await self._execute_sql(title, step_definition, input_data, db)

        # In a real implementation, this would fetch data from the specified step
        # For now, return a placeholder
        return {
            "report_type": report_type,
            "title": title,
            "data_source_step_id": data_source_step_id,
            "rendered_html": f"<h2>{title}</h2><p>Report type: {report_type}</p>",
            "executed_at": datetime.utcnow().isoformat(),
        }

    async def _execute_visual_query(self, title: str, step_definition: dict[str, Any], visual_query: dict[str, Any], input_data: dict[str, Any], db: AsyncSession | None) -> dict[str, Any]:
        """Execute a visual query via shared query_executor service (Phase 4)."""
        from app.core.database import async_session_factory
        from app.services.query_executor import execute_visual_query as run_visual

        table = visual_query.get("table", "")
        filters = visual_query.get("filters", [])
        logic = visual_query.get("logic", "AND")
        sort_by = visual_query.get("sortBy") or visual_query.get("sort_by")
        sort_order = visual_query.get("sortOrder", "desc")
        limit = min(visual_query.get("limit", 100) or step_definition.get("sql_limit", 100), 10000)

        session = db
        owned_session = False
        if not session:
            session = async_session_factory()
            if hasattr(session, '__aenter__'):
                session = await session.__aenter__()
            owned_session = True

        try:
            result = await run_visual(
                session,
                table_name=table,
                raw_filters=filters,
                input_data=input_data,
                logic=logic,
                sort_by=sort_by,
                sort_order=sort_order,
                limit=limit,
                offset=0,
            )
        finally:
            # Release a session we opened ourselves; the caller's session is
            # owned by the engine.
            if owned_session and hasattr(session, 'close'):
                await session.close()

        # L2: let execution errors propagate so the engine marks the step failed
        # instead of silently returning an error dict. The engine treats a
        # returned dict as success and spreads it into run.input_data, so a
        # failing visual-query report was previously swallowed.
        return {
            "report_type": "sql_query",
            "title": title,
            "visual_query": True,
            "table": table,
            "columns": [],
            "rows": result.get("items", []),
            "row_count": result.get("total", 0),
            "limit": limit,
            "executed_at": datetime.utcnow().isoformat(),
        }

    async def _execute_sql(self, title: str, step_definition: dict[str, Any], input_data: dict[str, Any], db: AsyncSession | None) -> dict[str, Any]:
        """Execute raw SQL via shared query_executor service (Phase 4).

        C3 fix: delegates parameterization to execute_raw_sql which uses
        positional placeholders ($1, $2, ...) resolved by the DB driver.
        L8 fix: removed duplicate validate_readonly_sql call (execute_raw_sql validates internally).
        """
        from app.services.query_executor import execute_raw_sql

        sql = step_definition.get("sql_query", "").strip()
        limit = min(step_definition.get("sql_limit", 100), 10000)

        if not sql:
            raise ValueError("SQL query is required for sql_query report type")

        if db is None:
            return {
                "report_type": "sql_query",
                "title": title,
                "sql": sql,
                "limit": limit,
                "columns": [],
                "rows": [],
                "row_count": 0,
                "error": "Database session not available — query was validated but not executed",
                "executed_at": datetime.utcnow().isoformat(),
            }

        try:
            result = await execute_raw_sql(db, sql, input_data, max_rows=limit)
            return {
                "report_type": "sql_query",
                "title": title,
                "sql": sql,
                "limit": limit,
                "columns": result.get("columns", []),
                "rows": result.get("items", []),
                "row_count": result.get("total", 0),
                "executed_at": datetime.utcnow().isoformat(),
            }
        except Exception as e:
            # L2: Raise consistently like other executors instead of returning error dict
            logger.error(f"SQL report query failed: {e!s}")
            raise ValueError(f"SQL report query failed: {e!s}") from e


class ReadonlyFormExecutor(BaseExecutor):
    """Render read-only form (P5.3)."""

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
        form_id = step_definition.get("form_id")
        title = step_definition.get("title", "Form")

        return {
            "form_id": form_id,
            "title": title,
            "rendered_html": f"<h2>{title}</h2><p>Form ID: {form_id}</p>",
            "executed_at": datetime.utcnow().isoformat(),
        }


class AIConditionExecutor(BaseExecutor):
    """AI-generated condition node (P5.2).

    Uses the AI service to generate a condition expression based on user description.
    Falls back to a default expression if AI generation fails.
    """

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
        description = step_definition.get("description", "")
        fallback_expression = step_definition.get("fallback_expression", "True")

        if not description:
            # No description, use fallback
            return await self._evaluate_expression(fallback_expression, input_data)

        try:
            # Try to use AI service to generate expression
            from app.services.ai_service import ai_service
            expression = await ai_service.generate_condition_expression(description, input_data)
            return await self._evaluate_expression(expression, input_data)
        except Exception as e:
            # AI service not available or failed, use fallback
            logger.warning(f"AI condition generation failed, using fallback: {e}")
            return await self._evaluate_expression(fallback_expression, input_data)

    async def _evaluate_expression(self, expression: str, input_data: dict[str, Any]) -> dict[str, Any]:
        """Evaluate an expression using the shared AST-based safe evaluator (C2 fix)."""
        from app.services.safe_eval import SafeEvalError, safe_eval
        try:
            result = safe_eval(expression, input_data)
            return {
                "condition_met": bool(result),
                "expression": expression,
                "executed_at": datetime.utcnow().isoformat(),
            }
        except SafeEvalError as e:
            raise ValueError(f"AI condition evaluation failed: {e}") from e
        except Exception as e:
            raise ValueError(f"AI condition evaluation failed: {e!s}")


class ProgrammableDelayExecutor(BaseExecutor):
    """Programmable delay with SQL wait support (P5.5).

    Supports:
    - Simple seconds-based delay
    - SQL WAITFOR DELAY (SQL Server)
    - SQL SELECT SLEEP() (MySQL/PostgreSQL)
    - Cron-like expressions (basic)
    """

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
        delay_type = step_definition.get("delay_type", "seconds")

        if delay_type == "seconds":
            # Engine item 12: same validation/limit as DelayExecutor.
            seconds = _coerce_delay_seconds(step_definition.get("seconds", 0))
            if seconds > 0:
                await asyncio.sleep(seconds)
            return {
                "delayed_by": seconds,
                "delay_type": "seconds",
                "executed_at": datetime.utcnow().isoformat(),
            }

        elif delay_type == "sql_wait":
            # SQL WAITFOR DELAY or SELECT SLEEP
            sql_statement = step_definition.get("sql_statement", "SELECT SLEEP(1)")
            # In a real implementation, this would execute the SQL wait
            # For now, just return the statement
            return {
                "sql_statement": sql_statement,
                "delay_type": "sql_wait",
                "executed_at": datetime.utcnow().isoformat(),
            }

        elif delay_type == "cron":
            # Engine item 12: wait until the next time the expression matches
            # (day/month/day-of-week fields, steps and ranges are honoured).
            # Residual 6: use the configured scheduler timezone (default UTC).
            cron_expr = str(step_definition.get("cron_expression", "") or "")
            from zoneinfo import ZoneInfo

            from app.core.config import settings

            tz_name = (getattr(settings, "scheduler_timezone", "UTC") or "UTC").strip() or "UTC"
            try:
                tz = ZoneInfo(tz_name)
            except Exception:
                tz = UTC
            now = datetime.now(tz)
            target = _next_cron_occurrence(cron_expr, now)
            delay_seconds = (target - now).total_seconds()
            if delay_seconds > MAX_CRON_DELAY_SECONDS:
                raise ValueError(
                    f"Cron delay of {delay_seconds:g} seconds exceeds the maximum "
                    f"of {MAX_CRON_DELAY_SECONDS} seconds"
                )
            if delay_seconds > 0:
                await asyncio.sleep(delay_seconds)
            return {
                "delayed_by": round(delay_seconds, 3),
                "delay_type": "cron",
                "cron_expression": cron_expr,
                "next_run_at": target.isoformat(),
                "executed_at": datetime.utcnow().isoformat(),
            }

        else:
            raise ValueError(f"Unknown delay type: {delay_type}")


class CmdbLookupExecutor(BaseExecutor):
    """Look up CMDB configuration items by type and field criteria.

    step_definition:
      ci_type_id: int — the CI type to search within
      lookup_fields: list of {field_key, operator, value} — match criteria
        operators: =, !=, >, <, >=, <=, contains, starts_with, ends_with
        value can reference $input.* for dynamic lookups
      output_var: str — key name to store result under in output_data
      match_mode: "first" (default) or "all" — return first match or all matches
    """

    def _interpolate_value(self, value: Any, input_data: dict[str, Any]) -> Any:
        if isinstance(value, str) and value.startswith("$input."):
            field = value[7:]
            return input_data.get(field, value)
        elif isinstance(value, dict):
            return {k: self._interpolate_value(v, input_data) for k, v in value.items()}
        elif isinstance(value, list):
            return [self._interpolate_value(item, input_data) for item in value]
        return value

    def _match_field(self, ci_value: Any, operator: str, lookup_value: Any) -> bool:
        op = operator.lower().strip()
        if op == "=" or op == "eq":
            return str(ci_value) == str(lookup_value)
        elif op == "!=" or op == "neq":
            return str(ci_value) != str(lookup_value)
        elif op in (">", "gt"):
            try:
                return float(ci_value) > float(lookup_value)
            except (ValueError, TypeError):
                return str(ci_value) > str(lookup_value)
        elif op in ("<", "lt"):
            try:
                return float(ci_value) < float(lookup_value)
            except (ValueError, TypeError):
                return str(ci_value) < str(lookup_value)
        elif op in (">=", "gte"):
            try:
                return float(ci_value) >= float(lookup_value)
            except (ValueError, TypeError):
                return str(ci_value) >= str(lookup_value)
        elif op in ("<=", "lte"):
            try:
                return float(ci_value) <= float(lookup_value)
            except (ValueError, TypeError):
                return str(ci_value) <= str(lookup_value)
        elif op == "contains":
            return str(lookup_value).lower() in str(ci_value).lower()
        elif op == "starts_with":
            return str(ci_value).lower().startswith(str(lookup_value).lower())
        elif op == "ends_with":
            return str(ci_value).lower().endswith(str(lookup_value).lower())
        return str(ci_value) == str(lookup_value)

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
        if not db:
            raise ValueError("cmdb_lookup requires a database session")

        ci_type_id = step_definition.get("ci_type_id")
        if not ci_type_id:
            raise ValueError("cmdb_lookup requires ci_type_id in definition")

        lookup_fields = step_definition.get("lookup_fields", [])
        output_var = step_definition.get("output_var", "cmdb_result")
        match_mode = step_definition.get("match_mode", "first")

        from app.models.cmdb import CIType, ConfigurationItem

        # Verify type exists
        type_stmt = select(CIType).where(CIType.id == ci_type_id)
        type_result = await db.execute(type_stmt)
        ci_type = type_result.scalar_one_or_none()
        if not ci_type:
            raise ValueError(f"CI type with id {ci_type_id} not found")

        # N12: push equality filters on ci_data into SQL with JSONB text extraction
        # instead of loading every item of the type and filtering in Python. The SQL
        # comparison is case-insensitive, which is a superset of the Python str()
        # equality check below -- any extra rows are removed by the Python pass.
        # Fields with a fallback ("name", "status") stay in Python to keep the
        # exact fallback semantics.
        push_conditions = []
        for criterion in lookup_fields:
            op = str(criterion.get("operator", "=")).lower().strip()
            if op not in ("=", "eq"):
                continue
            field_key = criterion.get("field_key", "")
            if not field_key or field_key in ("name", "status"):
                continue
            lookup_value = self._interpolate_value(criterion.get("value", ""), input_data)
            if lookup_value is None or isinstance(lookup_value, (dict, list)):
                continue
            push_conditions.append(
                func.lower(ConfigurationItem.ci_data[field_key].as_string())
                == str(lookup_value).lower()
            )

        # Cap rows loaded in memory (10k) to prevent OOM on very large types. The
        # SQL pushdown keeps equality lookups small. "first" mode stops at the first
        # Python-level match, so it no longer misses matches beyond the first rows.
        max_items = 10000
        items_stmt = (
            select(ConfigurationItem)
            .where(ConfigurationItem.type_id == ci_type_id)
        )
        if push_conditions:
            items_stmt = items_stmt.where(*push_conditions)
        items_stmt = items_stmt.limit(max_items + 1)  # +1 to detect if we hit the cap
        items_result = await db.execute(items_stmt)
        all_items = items_result.scalars().all()

        # Filter by lookup criteria
        matched = []
        for item in all_items:
            ci_data = item.ci_data or {}
            all_match = True
            for criterion in lookup_fields:
                field_key = criterion.get("field_key", "")
                operator = criterion.get("operator", "=")
                raw_value = criterion.get("value", "")
                lookup_value = self._interpolate_value(raw_value, input_data)

                ci_value = ci_data.get(field_key)
                if ci_value is None:
                    # Check item.name and status as fallback
                    if field_key == "name":
                        ci_value = item.name
                    elif field_key == "status":
                        ci_value = item.status
                    else:
                        all_match = False
                        break

                if not self._match_field(ci_value, operator, lookup_value):
                    all_match = False
                    break

            if all_match:
                matched.append({
                    "id": item.id,
                    "type_id": item.type_id,
                    "name": item.name,
                    "status": item.status,
                    "ci_data": item.ci_data or {},
                })
                # M12: early exit for "first" mode once we have a match
                if match_mode == "first":
                    break

        result = {
            "ci_type_name": ci_type.name,
            "ci_type_key": ci_type.key,
            "match_count": len(matched),
            "lookup_fields": lookup_fields,
            "executed_at": datetime.utcnow().isoformat(),
        }

        if match_mode == "all":
            result["items"] = matched
            result[output_var] = matched
        elif matched:
            single = matched[0]
            result["item"] = single
            result[output_var] = single
        else:
            result["items"] = []
            result[output_var] = None
            result["message"] = "No matching CIs found"

        return result


class CmdbUpdateExecutor(BaseExecutor):
    """Update a CMDB configuration item by ID or lookup.

    step_definition:
      ci_id: int or $input.* reference — direct CI id to update
      lookup_fields: list of {field_key, operator, value} — alternative: find CI by criteria
      updates: dict of field_key → new_value — fields to update in ci_data
      status: str — optional: update the CI's status field directly
      name: str — optional: update the CI's name
    """

    def _interpolate_value(self, value: Any, input_data: dict[str, Any]) -> Any:
        if isinstance(value, str) and value.startswith("$input."):
            field = value[7:]
            return input_data.get(field, value)
        elif isinstance(value, dict):
            return {k: self._interpolate_value(v, input_data) for k, v in value.items()}
        elif isinstance(value, list):
            return [self._interpolate_value(item, input_data) for item in value]
        return value

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
        if not db:
            raise ValueError("cmdb_update requires a database session")

        from app.models.cmdb import CIType, ConfigurationItem

        ci_id_raw = step_definition.get("ci_id")
        ci_id = self._interpolate_value(ci_id_raw, input_data)

        item = None

        # Direct ID lookup
        if ci_id is not None:
            try:
                ci_id_int = int(ci_id)
                stmt = select(ConfigurationItem).where(ConfigurationItem.id == ci_id_int)
                result = await db.execute(stmt)
                item = result.scalar_one_or_none()
            except (ValueError, TypeError):
                pass

        # Fallback: lookup by criteria
        if not item and step_definition.get("lookup_fields"):
            lookup_fields = step_definition["lookup_fields"]
            # Find the CI type from first lookup field or ci_type_id
            ci_type_id = step_definition.get("ci_type_id")
            if not ci_type_id:
                raise ValueError("cmdb_update requires ci_id, ci_type_id+lookup_fields, or both")

            items_stmt = select(ConfigurationItem).where(ConfigurationItem.type_id == ci_type_id)
            items_result = await db.execute(items_stmt)
            all_items = items_result.scalars().all()

            for candidate in all_items:
                ci_data = candidate.ci_data or {}
                all_match = True
                for criterion in lookup_fields:
                    field_key = criterion.get("field_key", "")
                    operator = criterion.get("operator", "=")
                    raw_value = criterion.get("value", "")
                    lookup_value = self._interpolate_value(raw_value, input_data)

                    ci_value = ci_data.get(field_key)
                    if ci_value is None:
                        if field_key == "name":
                            ci_value = candidate.name
                        elif field_key == "status":
                            ci_value = candidate.status
                        else:
                            all_match = False
                            break

                    op = operator.lower().strip()
                    if op in ("=", "eq"):
                        match = str(ci_value) == str(lookup_value)
                    elif op in ("!=", "neq"):
                        match = str(ci_value) != str(lookup_value)
                    else:
                        match = str(ci_value) == str(lookup_value)

                    if not match:
                        all_match = False
                        break

                if all_match:
                    item = candidate
                    break

        if not item:
            raise ValueError(f"Configuration item not found (ci_id={ci_id_raw})")

        # Apply updates
        old_data = dict(item.ci_data or {})
        old_status = item.status
        old_name = item.name
        new_data = dict(old_data)

        updates = self._interpolate_value(step_definition.get("updates", {}), input_data)
        if updates:
            new_data.update(updates)

        item.ci_data = new_data

        if "status" in step_definition:
            item.status = self._interpolate_value(step_definition["status"], input_data)
        if "name" in step_definition:
            item.name = self._interpolate_value(step_definition["name"], input_data)

        await db.commit()
        await db.refresh(item)

        # Fetch type info
        type_stmt = select(CIType).where(CIType.id == item.type_id)
        type_result = await db.execute(type_stmt)
        ci_type = type_result.scalar_one_or_none()

        return {
            "updated": True,
            "ci_id": item.id,
            "ci_name": item.name,
            "ci_status": item.status,
            "ci_data": item.ci_data or {},
            "ci_type_name": ci_type.name if ci_type else "",
            "ci_type_key": ci_type.key if ci_type else "",
            "fields_updated": list(updates.keys()) if updates else [],
            "old_values": {k: old_data.get(k) for k in updates} if updates else {},
            "previous_ci_data": old_data,
            "previous_status": old_status,
            "previous_name": old_name,
            "executed_at": datetime.utcnow().isoformat(),
        }

    async def compensate(
        self,
        input_data: dict[str, Any],
        step_definition: dict[str, Any],
        output_data: dict[str, Any],
        db: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Residual 2: restore the CI fields changed by this step."""
        if not (output_data or {}).get("updated"):
            return {"compensated": False, "note": "nothing updated"}
        if db is None or not output_data.get("ci_id"):
            return {"compensated": False, "note": "no database session or ci_id"}
        from app.models.cmdb import ConfigurationItem

        item = await db.get(ConfigurationItem, int(output_data["ci_id"]))
        if item is None:
            return {"compensated": False, "note": "configuration item no longer exists"}
        if "previous_ci_data" in output_data:
            item.ci_data = output_data.get("previous_ci_data") or {}
        if "previous_status" in output_data:
            item.status = output_data.get("previous_status")
        if "previous_name" in output_data:
            item.name = output_data.get("previous_name")
        await db.flush()
        return {"compensated": True, "ci_id": item.id}


class LoopExecutor(BaseExecutor):
    """M1: Iterate over a collection, running an inner step once per item.

    This is the missing loop/foreach primitive. It lets a workflow "send an email
    per recipient", "process each row of a query result", or "run the same approval
    against a list of items" without hand-rolled ``custom_code`` or manual unrolling.

    Configuration (step_definition):
      collection:  How to obtain the list to iterate. One of:
        - a literal Python list                 (collection_source="explicit")
        - a key name whose value in input_data is a list   (collection_source="input")
        - a "$input.<key>" reference resolving to a list    (collection_source="input")
        - an inner query definition (visual_query, or type+table) whose output has a
          "rows" key                            (collection_source="query")
      inner_step:  {"step_type": ..., "definition": {...}} — any registered executor
                    runs once per item. Unknown step_type fails the step (fail closed).
      item_key:    Key under which each item is injected into the inner step's input
                   (default "item"). The inner step sees input_data["<item_key>"].
      index_key:   Key for the 0-based iteration index (default "index").
      max_items:   Optional cap on how many items to process.
      break_condition: Optional expression (same safe syntax as a condition step,
                   scoped to "data" = the per-item input). When it evaluates truthy,
                   iteration stops early.
      concurrent:  If true, run inner steps with a bounded async pool (default false;
                   sequential is deterministic and safer for shared side effects).
      max_workers: Pool size when concurrent=true (default 5).
      collect:     If true (default), collect per-item results into the output.

    Output (merged into run.input_data by the engine):
      loop_count:         number of items actually processed
      loop_requested:     number of items in the resolved collection (before cap/break)
      loop_results:       [{"index", "item", "output"}, ...] for processed items
      loop_items:         [item, ...] — the processed items themselves (convenient for
                          downstream steps that only need the values)
      executed_at
    """

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any],
                        db: AsyncSession | None = None) -> dict[str, Any]:
        # Engine item 9: a loop whose inner step is another loop recursed until
        # RecursionError. Count nesting through input_data["_loop_depth"] and
        # fail with a clear error at the limit.
        try:
            loop_depth = int((input_data or {}).get("_loop_depth", 0) or 0)
        except (TypeError, ValueError):
            loop_depth = 0
        from app.core.config import settings

        _loop_setting = getattr(settings, "max_loop_depth", MAX_LOOP_DEPTH)
        max_loop_depth = int(_loop_setting) if _loop_setting is not None else MAX_LOOP_DEPTH
        if loop_depth >= max_loop_depth:
            raise ValueError(
                f"Loop nesting too deep: depth {loop_depth + 1} exceeds the "
                f"maximum of {max_loop_depth}"
            )

        item_key = step_definition.get("item_key", "item")
        index_key = step_definition.get("index_key", "index")
        max_items = step_definition.get("max_items")
        break_condition = step_definition.get("break_condition")
        concurrent = bool(step_definition.get("concurrent", False))
        max_workers = int(step_definition.get("max_workers", 5))
        collect = bool(step_definition.get("collect", True))

        inner_step = step_definition.get("inner_step")
        if not isinstance(inner_step, dict) or "step_type" not in inner_step:
            raise ValueError("loop step requires an 'inner_step' with a 'step_type'")
        inner_def = dict(inner_step.get("definition") or {})

        # --- Resolve the collection -------------------------------------------------
        collection = await self._resolve_collection(input_data, step_definition, db)
        if not isinstance(collection, list):
            raise ValueError(
                f"loop collection resolved to {type(collection).__name__}, expected a list"
            )
        requested = len(collection)
        if max_items is not None:
            collection = collection[: int(max_items)]

        # --- Grab the inner executor from the engine's registry ---------------------
        from app.services.workflow_engine import workflow_engine
        inner_exec = workflow_engine.step_executors.get(inner_step["step_type"])
        if inner_exec is None:
            raise ValueError(
                f"loop inner_step has unknown step_type {inner_step['step_type']!r}; "
                f"registered executors: {sorted(workflow_engine.step_executors)}"
            )

        # --- Run one item -----------------------------------------------------------
        async def run_one(i: int) -> dict[str, Any]:
            item = collection[i]
            item_input = {
                **(input_data or {}), item_key: item, index_key: i,
                "_loop_depth": loop_depth + 1,
            }
            if break_condition:
                if workflow_engine._evaluate_condition(break_condition, item_input):
                    return {"index": i, "item": item, "output": None, "broken": True}
            output = await inner_exec.execute(item_input, inner_def, db=db)
            entry = {"index": i, "item": item, "output": output}
            if output and isinstance(output, dict):
                entry["output"] = _unwrap(output)
            return entry

        results: list[dict[str, Any]] = []
        if concurrent and len(collection) > 1:
            # Low finding: concurrent mode used an unbounded bare gather()
            # (max_workers ignored), so one failing item did not stop the
            # others and a break_condition only took effect after every item
            # had already run. Now: bounded pool, cancel pending work on the
            # first failure, and stop items after a break index.
            workers = max(1, min(int(max_workers or 5), len(collection)))
            sem = asyncio.Semaphore(workers)

            async def _guarded(i: int) -> dict[str, Any]:
                async with sem:
                    return await run_one(i)

            tasks = {asyncio.ensure_future(_guarded(i)): i for i in range(len(collection))}
            pending = set(tasks)
            by_index: dict[int, dict[str, Any]] = {}
            broken_at: int | None = None
            cancelled_tasks = []
            try:
                while pending:
                    done, pending = await asyncio.wait(
                        pending, return_when=asyncio.FIRST_COMPLETED
                    )
                    for t in done:
                        exc = t.exception()
                        if exc is not None:
                            raise exc
                        idx = tasks[t]
                        entry = t.result()
                        by_index[idx] = entry
                        if entry.get("broken") and (broken_at is None or idx < broken_at):
                            broken_at = idx
                            # Drop work that would only run after the break point.
                            for p in list(pending):
                                if tasks[p] > broken_at:
                                    p.cancel()
                                    pending.discard(p)
                                    cancelled_tasks.append(p)
            except BaseException:
                for p in pending:
                    p.cancel()
                    cancelled_tasks.append(p)
                pending.clear()
                if cancelled_tasks:
                    await asyncio.gather(*cancelled_tasks, return_exceptions=True)
                raise
            if cancelled_tasks:
                await asyncio.gather(*cancelled_tasks, return_exceptions=True)
            limit = broken_at if broken_at is not None else len(collection) - 1
            results = [by_index[i] for i in range(limit + 1) if i in by_index]
        else:
            for i in range(len(collection)):
                entry = await run_one(i)
                results.append(entry)
                if entry.get("broken"):
                    break

        processed_items = [e["item"] for e in results]
        output: dict[str, Any] = {
            "loop_count": len(results),
            "loop_requested": requested,
            "loop_items": processed_items,
        }
        if collect:
            output["loop_results"] = results
        output["executed_at"] = datetime.utcnow().isoformat()
        return output

    async def _resolve_collection(self, input_data: dict[str, Any],
                                  step_definition: dict[str, Any],
                                  db: AsyncSession | None) -> Any:
        """Resolve the loop collection from its configured source.

        Sources:
          - explicit: a literal list (or an inline query dict) in ``collection``.
          - input: a key name or ``$input.<key>`` reference into step input data.
          - query: rows from a database query, configured via the flat ``query_*``
            fields the designer emits (query_table, query_query, query_conditions,
            query_limit). Delegates to the registered database_query executor, whose
            visual-query path returns ``rows``.
        """
        source = step_definition.get("collection_source", "explicit")
        raw = step_definition.get("collection")

        # --- query source -------------------------------------------------------
        is_inline_query = isinstance(raw, dict) and (
            "visual_query" in raw or "table" in raw or "type" in raw
        )
        if source == "query" or is_inline_query:
            from app.services.workflow_engine import workflow_engine
            query_exec = workflow_engine.step_executors.get("database_query")
            if query_exec is None:
                raise ValueError("loop query source requires the database_query executor")

            if is_inline_query:
                # caller passed a ready-made database_query definition under `collection`
                query_def = raw
            else:
                # designer emits flat query_* fields; build a visual_query so we get rows
                table = step_definition.get("query_table") or ""
                limit = int(step_definition.get("query_limit") or 100 or 100)
                if step_definition.get("query_visual") and isinstance(
                        step_definition.get("query_query"), dict):
                    vq = dict(step_definition["query_query"])
                    vq.setdefault("table", table)
                    vq.setdefault("limit", limit)
                else:
                    conds = step_definition.get("query_conditions") or {}
                    vq = {
                        "table": table,
                        "filters": [
                            {"field": k, "operator": "=", "value": v}
                            for k, v in conds.items()
                        ],
                        "logic": "AND",
                        "limit": limit,
                    }
                query_def = {"visual_query": vq, "type": "select"}

            q_out = await query_exec.execute(input_data, query_def, db=db)
            rows = q_out.get("rows") if isinstance(q_out, dict) else None
            return rows if isinstance(rows, list) else []

        # explicit or input: both ultimately need a list from `raw` / input_data
        value = raw
        if source == "input":
            if isinstance(value, str) and value.startswith("$input."):
                return input_data.get(value[len("$input."):])
            if isinstance(value, str):
                # treat as a key name whose value in input_data is the list
                return input_data.get(value)
        return value


class TryCatchExecutor(BaseExecutor):
    """M6: a try/catch boundary around a group of nested steps.

    Unlike a single-step ``on_failure_target_step_id`` edge, this executor
    provides a subgraph-level boundary. Configuration (step_definition):

      try_steps:    non-empty list of ``{"step_type", "definition"}`` steps run
                    in order. Any exception enters the catch path.
      catch_steps:  list of nested steps run (in order) after an exception. Each
                    catch step receives the original step input plus error
                    context: ``error``, ``error_type``, ``_last_error``,
                    ``_failed_step_id`` / ``_failed_step_type``.
      error_filter: optional safe expression (same syntax as condition steps,
                    evaluated with ``data`` = step input + error context). A
                    false result re-raises the original error instead of
                    catching it. A malformed expression fails closed.
      compensate_try_steps: default true — successfully completed try steps are
                    compensated in reverse order (via their executor's
                    ``compensate()`` hook) before catch steps run.

    Output is merged into run input by the engine:
      success, caught, error, error_type, try_results, catch_results,
      compensations, executed_at.

    Nested steps are ordinary registered executors, but they are *not* separate
    StepInstances: they have no per-step retries, route_taken, or compensation
    audit at the run level. Use graph-mode ``on_failure_target_step_id`` when
    those are required.
    """

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any],
                      db: AsyncSession | None = None) -> dict[str, Any]:
        try_steps = step_definition.get("try_steps") or []
        catch_steps = step_definition.get("catch_steps") or []
        if not isinstance(try_steps, list) or not try_steps:
            raise ValueError("try_catch step requires a non-empty 'try_steps' list")
        if not isinstance(catch_steps, list):
            raise ValueError("try_catch 'catch_steps' must be a list")

        # Validate nested step specs up front: a malformed configuration is a
        # definition error, not an exception that the catch path should swallow.
        self._validate_steps(try_steps, "try_steps")
        self._validate_steps(catch_steps, "catch_steps")

        compensate_try_steps = step_definition.get("compensate_try_steps", True) is not False
        completed: list[dict[str, Any]] = []
        result: dict[str, Any] = {"try_results": [], "catch_results": [], "compensations": []}

        try:
            await self._run_steps(
                try_steps, input_data, db, completed=completed,
                results=result["try_results"],
            )
        except Exception as e:
            error_msg = str(e)
            failed_step = result["try_results"][-1] if result["try_results"] else {}
            error_context = self._error_context(
                input_data, e, error_msg, failed_step.get("step_type")
            )
            error_filter = step_definition.get("error_filter")
            if error_filter:
                from app.services.workflow_engine import workflow_engine

                if not workflow_engine._evaluate_condition(
                    error_filter, {**(input_data or {}), **error_context}
                ):
                    # Not our exception to catch — preserve the original failure.
                    raise

            if compensate_try_steps:
                result["compensations"] = await self._compensate(completed, db)

            catch_input = {**(input_data or {}), **error_context}
            await self._run_steps(
                catch_steps, catch_input, db, completed=None,
                results=result["catch_results"],
            )
            result.update({
                "success": True,
                "caught": True,
                "error": error_msg,
                "error_type": type(e).__name__,
                "executed_at": datetime.utcnow().isoformat(),
            })
            return result

        result.update({
            "success": True,
            "caught": False,
            "error": None,
            "error_type": None,
            "executed_at": datetime.utcnow().isoformat(),
        })
        return result

    @staticmethod
    def _error_context(
        input_data, error: Exception, error_msg: str, failed_step_type=None
    ) -> dict[str, Any]:
        """Error fields injected into every catch step's input."""
        return {
            "error": error_msg,
            "error_type": type(error).__name__,
            "_last_error": error_msg,
            "_last_error_type": type(error).__name__,
            "_failed_step_id": (input_data or {}).get("_workflow_step_id"),
            "_failed_step_type": failed_step_type
            or (input_data or {}).get("_failed_step_type"),
        }

    @staticmethod
    def _validate_steps(steps, field: str) -> None:
        """Reject malformed nested step definitions before entering the try block."""
        from app.services.workflow_engine import workflow_engine

        for index, spec in enumerate(steps):
            if not isinstance(spec, dict) or not spec.get("step_type"):
                raise ValueError(
                    f"try_catch {field} step #{index} requires a 'step_type'"
                )
            if spec["step_type"] not in workflow_engine.step_executors:
                raise ValueError(
                    f"try_catch {field} step #{index} has unknown step_type "
                    f"{spec['step_type']!r}"
                )

    async def _run_steps(self, steps, input_data, db, completed, results) -> list[dict[str, Any]]:
        """Run nested steps sequentially through the shared executor registry.

        ``results`` is supplied by the caller so a failing step is still visible
        in the audit list when the exception propagates to the catch boundary.
        """
        from app.services.workflow_engine import workflow_engine

        for index, spec in enumerate(steps):
            if not isinstance(spec, dict) or not spec.get("step_type"):
                raise ValueError(
                    f"try_catch nested step #{index} requires a 'step_type'"
                )
            executor = workflow_engine.step_executors.get(spec["step_type"])
            if executor is None:
                raise ValueError(
                    f"try_catch nested step #{index} has unknown step_type "
                    f"{spec['step_type']!r}"
                )
            definition = dict(spec.get("definition") or {})
            try:
                output = await executor.execute(input_data, definition, db=db)
            except Exception as e:
                # Keep the failing step in the audit list, then let the outer
                # try/catch boundary decide whether to catch or re-raise.
                results.append({
                    "index": index,
                    "step_type": spec["step_type"],
                    "output": {},
                    "error": str(e),
                    "error_type": type(e).__name__,
                })
                raise
            results.append({
                "index": index,
                "step_type": spec["step_type"],
                "output": _unwrap(output),
            })
            if completed is not None:
                completed.append({
                    "executor": executor,
                    "step_type": spec["step_type"],
                    "input_data": dict(input_data or {}),
                    "step_definition": definition,
                    "output_data": output,
                })
        return results

    async def _compensate(self, completed, db) -> list[dict[str, Any]]:
        """Undo completed try steps in reverse order; never abort on one failure."""
        results: list[dict[str, Any]] = []
        for rec in reversed(completed):
            try:
                detail = await rec["executor"].compensate(
                    rec["input_data"], rec["step_definition"], rec["output_data"], db=db
                )
                results.append({
                    "step_type": rec["step_type"],
                    "status": "compensated",
                    "detail": detail,
                })
            except Exception as e:
                results.append({
                    "step_type": rec["step_type"],
                    "status": "failed",
                    "detail": f"{type(e).__name__}: {e}",
                })
        return results


# Engine item 9: nesting limits so A -> B -> A and self-referential loops fail
# with a clear error instead of creating runs or recursing without bound.
MAX_SUBWORKFLOW_DEPTH = 5
MAX_LOOP_DEPTH = 5


class SubWorkflowExecutor(BaseExecutor):
    """B3/G8: sub-workflow invocation (call/wait/merge, or fire-and-forget).

    Configuration:
      - workflow_id: int — target workflow to invoke
      - input_data: dict — data to pass to sub-workflow (supports $input.* interpolation)
      - execution_mode: "sync" (default) or "async". Sync waits for the child
        and merges its result; async returns immediately with the child run id.
      - timeout_seconds: int — max wait for a *sync* sub-run (default 300).
        Ignored in async mode.

    Launch errors always fail the parent step (so retries / on-failure routing /
    try_catch can handle them). In async mode, later child failures do not fail
    the parent — the child run owns its own outcome and error hooks.
    """

    def _interpolate_input(self, template: Any, input_data: dict[str, Any]) -> Any:
        """Recursively interpolate $input.* in a template value."""
        if isinstance(template, str) and "$input." in template:
            import re
            def replace(match):
                field = match.group(1)
                return str(input_data.get(field, match.group(0)))
            return re.sub(r'\$input\.(\w+)', replace, template)
        elif isinstance(template, dict):
            return {k: self._interpolate_input(v, input_data) for k, v in template.items()}
        elif isinstance(template, list):
            return [self._interpolate_input(item, input_data) for item in template]
        return template

    async def execute(self, input_data: dict[str, Any], step_definition: dict[str, Any],
                     db: AsyncSession | None = None) -> dict[str, Any]:
        """Execute a sub-workflow synchronously, or launch it in the background."""
        from app.services.workflow_engine import workflow_engine

        workflow_id = step_definition.get("workflow_id")
        if not workflow_id:
            raise ValueError("sub_workflow step requires 'workflow_id'")

        # G8: default to sync so existing workflows are unchanged. Fail closed on
        # a typo rather than silently waiting forever or dropping the child run.
        execution_mode = str(step_definition.get("execution_mode", "sync")).lower()
        if execution_mode not in ("sync", "async"):
            raise ValueError(
                f"sub_workflow execution_mode must be 'sync' or 'async', got {execution_mode!r}"
            )

        # Engine item 9: validate the target workflow before creating any run.
        # Checked here (before trigger_workflow) so a cycle, too-deep nesting or
        # cross-tenant target fails the parent step instead of spawning runs.
        try:
            target_workflow_id = int(workflow_id)
        except (TypeError, ValueError):
            raise ValueError(
                f"sub_workflow 'workflow_id' must be an integer, got {workflow_id!r}"
            ) from None

        parent_run_id = input_data.get("_workflow_run_id")
        child_depth: int | None = None
        child_user_id: int | None = None
        if db is not None:
            from app.models.schemas import Workflow as WorkflowModel
            from app.models.schemas import WorkflowRun as WorkflowRunModel

            target_wf = await db.get(WorkflowModel, target_workflow_id)
            if target_wf is None:
                raise ValueError(f"Sub-workflow {target_workflow_id} not found")
            if not target_wf.is_active:
                raise ValueError(f"Sub-workflow {target_workflow_id} is not active")

            parent_run = None
            if parent_run_id is not None:
                try:
                    parent_run = await db.get(WorkflowRunModel, int(parent_run_id))
                except (TypeError, ValueError):
                    parent_run = None
            if parent_run is not None:
                if target_wf.tenant_id != parent_run.tenant_id:
                    raise ValueError(
                        f"Sub-workflow {target_workflow_id} belongs to a different tenant"
                    )
                # Engine item 9: the parent run's user (triggering user, else the
                # parent workflow owner/creator) must be allowed to access the
                # target workflow (tenant membership + group grant for non-admin).
                effective_user = await _resolve_effective_run_user(db, parent_run)
                if effective_user is not None:
                    from app.api.auth import user_can_access_workflow
                    if not await user_can_access_workflow(db, effective_user, target_workflow_id):
                        raise ValueError(
                            f"Access denied to sub-workflow {target_workflow_id}"
                        )
                    child_user_id = int(effective_user.id)
                # Walk the parent chain: reject a cycle (A -> B -> A) and cap depth.
                seen_runs: set[int] = set()
                cur = parent_run
                chain_length = 0
                while cur is not None and cur.id not in seen_runs:
                    seen_runs.add(cur.id)
                    if cur.workflow_id == target_workflow_id:
                        raise ValueError(
                            f"Sub-workflow cycle detected: workflow {target_workflow_id} "
                            "is already an ancestor of this run"
                        )
                    chain_length += 1
                    if chain_length > MAX_SUBWORKFLOW_DEPTH + 2:
                        break
                    parent_pid = (cur.custom_data or {}).get("parent_run_id")
                    if parent_pid is None:
                        cur = None
                    else:
                        try:
                            cur = await db.get(WorkflowRunModel, int(parent_pid))
                        except (TypeError, ValueError):
                            cur = None
                from app.core.config import settings

                _depth_setting = getattr(settings, "max_subworkflow_depth", MAX_SUBWORKFLOW_DEPTH)
                max_depth = (
                    int(_depth_setting) if _depth_setting is not None else MAX_SUBWORKFLOW_DEPTH
                )
                recorded_depth = int((parent_run.custom_data or {}).get("sub_workflow_depth", 0) or 0)
                child_depth = max(chain_length, recorded_depth + 1)
                if child_depth > max_depth:
                    raise ValueError(
                        f"Sub-workflow nesting too deep: depth {child_depth} exceeds "
                        f"the maximum of {max_depth}"
                    )

        # Interpolate input data
        raw_input = step_definition.get("input_data", {})
        resolved_input = self._interpolate_input(raw_input, input_data)

        # M16 fix: track parent run ID for audit trail.
        # The WorkflowRun model doesn't have a dedicated parent_run_id column yet,
        # so we store it in custom_data.  When the column is added via migration,
        # this can be moved to the proper field.
        parent_run_id = input_data.get("_workflow_run_id")

        # Create run data for sub-workflow
        from app.schemas.workflow import WorkflowRunCreate
        run_data = WorkflowRunCreate(
            workflow_id=workflow_id,
            input_data=resolved_input,
            triggered_by="sub_workflow",
            triggered_by_user_id=child_user_id,
        )

        # Trigger sub-workflow
        sub_run = await workflow_engine.trigger_workflow(db, workflow_id, run_data)

        # M16/G8: record lineage on the sub-run for audit trail. This is a
        # secondary write after the child was created; if it fails we must not
        # raise, because a parent retry would launch a duplicate child run.
        if parent_run_id is not None:
            try:
                sub_run.custom_data = dict(sub_run.custom_data or {})
                sub_run.custom_data["parent_run_id"] = int(parent_run_id)
                sub_run.custom_data["parent_step_id"] = input_data.get("_workflow_step_id")
                sub_run.custom_data["execution_mode"] = execution_mode
                if child_depth is not None:
                    sub_run.custom_data["sub_workflow_depth"] = child_depth
                await db.commit()
            except Exception:
                logger.warning(
                    "Could not attach parent lineage to sub-workflow run %s",
                    sub_run.id,
                    exc_info=True,
                )

        if execution_mode == "async":
            # G8: fire-and-forget. The child run is already committed and its
            # execution detaches inside trigger_workflow(); return a handle the
            # parent can pass downstream via $input.run_id without waiting.
            return {
                "success": True,
                "execution_mode": "async",
                "run_id": sub_run.id,
                "status": sub_run.status or "pending",
                "result_data": {},
                "duration_seconds": None,
            }

        # Wait for completion (synchronous)
        timeout = step_definition.get("timeout_seconds", 300)
        import asyncio
        try:
            await asyncio.wait_for(
                self._wait_for_run_completion(db, sub_run.id, timeout),
                timeout=timeout
            )
        except TimeoutError:
            # H8: do not leave the child running after the parent step gave up.
            await self._cancel_run_if_active(db, sub_run.id)
            # M6: surface a timed-out child as a failed *step* so on-failure
            # routing and try_catch boundaries can handle it. Returning a dict
            # here would make the parent step look successful.
            raise TimeoutError(
                f"Sub-workflow run {sub_run.id} timed out after {timeout}s"
            ) from None

        # Fetch final run state. H8: refresh the identity-map copy, otherwise the
        # object loaded when the child was triggered can be returned stale.
        from sqlalchemy import select as sa_select

        from app.models.schemas import WorkflowRun
        run_stmt = (
            sa_select(WorkflowRun)
            .where(WorkflowRun.id == sub_run.id)
            .execution_options(populate_existing=True)
        )
        run_result = await db.execute(run_stmt)
        final_run = run_result.scalar_one_or_none()

        if final_run.status == "completed":
            return {
                "success": True,
                "run_id": final_run.id,
                "status": final_run.status,
                # WorkflowRun stores a run's final output in ``output_data`` (not
                # ``result_data`` -- that column belongs to the Task model). Reading
                # ``result_data`` here raised AttributeError on every successful
                # sub-workflow. See Feature-Plan §2.1.
                "result_data": final_run.output_data or {},
                "duration_seconds": final_run.duration_seconds
            }
        if final_run.status == "waiting":
            # A child paused at a human step is not a failure. Preserve the
            # historical status-only result; the parent can decide what to do.
            return {
                "success": False,
                "run_id": final_run.id,
                "status": final_run.status,
                "error_message": final_run.error_message or "Sub-workflow is waiting on a human task",
            }

        # M6: failed / timeout / cancelled children are step failures, not a
        # successful step with a misleading ``success: False`` payload. Raising
        # lets the engine's retries, on-failure routing and try_catch boundaries
        # see the real outcome.
        detail = final_run.error_message or f"Sub-workflow ended with status: {final_run.status}"
        raise RuntimeError(
            f"Sub-workflow run {final_run.id} failed with status "
            f"{final_run.status}: {detail}"
        )

    async def _wait_for_run_completion(self, db: AsyncSession, run_id: int, timeout: int):
        """Poll until run completes, fails, times out, or pauses at a human step.

        Mirrors the engine's own terminal set (workflow_engine._execute_workflow):
        a sub-run may legitimately end in ``timeout`` (its own timeout fired) or
        sit at ``waiting`` (paused at a human_task/approval step). Both are real
        outcomes for a synchronous wait — treat them as terminal so the parent
        reports the true state instead of spinning until a spurious parent-side
        timeout.
        """
        import asyncio

        from sqlalchemy import select as sa_select

        from app.core.database import async_session_factory
        from app.models.schemas import WorkflowRun

        start = asyncio.get_event_loop().time()
        while True:
            await asyncio.sleep(5)  # Poll every 5 seconds

            # H8: populate_existing refreshes the identity-map copy. Residual 3:
            # poll in a short-lived session so the parent's transaction is not
            # held open for the whole wait (the child writes on its own session).
            stmt = (
                sa_select(WorkflowRun)
                .where(WorkflowRun.id == run_id)
                .execution_options(populate_existing=True)
            )
            async with async_session_factory() as poll_db:
                result = await poll_db.execute(stmt)
                run = result.scalar_one_or_none()

            if not run:
                raise ValueError(f"Sub-workflow run {run_id} not found")

            if run.status in ("completed", "failed", "cancelled", "timeout", "waiting"):
                return  # Done

            elapsed = asyncio.get_event_loop().time() - start
            if elapsed > timeout:
                raise TimeoutError(f"Timed out after {timeout}s")

    async def _cancel_run_if_active(self, db: AsyncSession, run_id: int) -> None:
        """H8: mark an unfinished child run cancelled when the parent gives up.

        Best effort: a failure here must not hide the parent's timeout error.
        """
        from sqlalchemy import select as sa_select

        from app.models.schemas import WorkflowRun

        try:
            stmt = (
                sa_select(WorkflowRun)
                .where(WorkflowRun.id == run_id)
                .execution_options(populate_existing=True)
            )
            run = (await db.execute(stmt)).scalar_one_or_none()
            if run is None or run.status not in ("pending", "running", "waiting", "paused"):
                return
            run.status = "cancelled"
            run.completed_at = datetime.now(UTC)
            if not run.error_message:
                run.error_message = (
                    f"Cancelled: parent sub-workflow step timed out (run {run_id})"
                )
            await db.commit()
        except Exception:
            logger.warning(
                "Could not cancel timed-out sub-workflow run %s", run_id, exc_info=True
            )
