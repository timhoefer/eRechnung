"""Opt-in release checks. Only the public latest release is fetched. All
version comparisons, language selection and decisions happen locally.
"""
from __future__ import annotations

import json
import os
import re
import ssl
import sys
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from contextlib import AbstractContextManager, contextmanager, nullcontext
from contextvars import ContextVar
from pathlib import Path
from typing import Any

REPO = "timhoefer/eRechnung"
RELEASES = f"https://github.com/{REPO}/releases"
INTERVAL_NS = 24 * 60 * 60 * 1_000_000_000
MAX_BYTES = 512 * 1024
MARKER = "<!-- erechnung-updates-v1"
LEVELS = ("normal", "important", "critical")
PACKAGE_MARKER = "<!-- erechnung-packages-v1"
MAX_ENVELOPE = 4096

_preferences = threading.Condition()
_pending = 0


@contextmanager
def pending_preference() -> Iterator[None]:
    """Track only received preference changes, independently of invoice requests."""
    global _pending
    with _preferences:
        _pending += 1
    try:
        yield
    finally:
        with _preferences:
            _pending -= 1
            if not _pending:
                _preferences.notify_all()


def wait_for_preferences(timeout: float = 15) -> bool:
    # A local client might have sent headers but never supplied the JSON body.
    with _preferences:
        return _preferences.wait_for(lambda: not _pending, timeout)


_DispatchGuard = Callable[[], AbstractContextManager[None]]
_dispatch_guard: ContextVar[_DispatchGuard] = ContextVar("update_dispatch", default=nullcontext)


@contextmanager
def guard_dispatch(guard: _DispatchGuard) -> Iterator[None]:
    """Limit the startup consent check to this request's HTTP dispatch."""
    token = _dispatch_guard.set(guard)
    try:
        yield
    finally:
        _dispatch_guard.reset(token)


def fetch_until_exit(fetch: Callable[[], dict], stopping: threading.Event | None) -> dict:
    """Let the desktop drain real writes even if a passive lookup is stuck in DNS.

    Only the external request runs on the daemon. The server worker retains
    sole responsibility for accepting, saving and acting on the result.
    """
    if stopping is None:
        return fetch()
    if stopping.is_set():
        raise InterruptedError()
    dispatch = _dispatch_guard.get()
    result: Future[dict] = Future()

    @contextmanager
    def unless_closing() -> Iterator[None]:
        if stopping.is_set():
            raise InterruptedError()
        with dispatch():
            if stopping.is_set():
                raise InterruptedError()
            yield

    def request() -> None:
        try:
            with guard_dispatch(unless_closing):
                result.set_result(fetch())
        except Exception as exc:
            result.set_exception(exc)

    try:
        threading.Thread(target=request, daemon=True).start()
    except (RuntimeError, MemoryError) as exc:
        raise OSError("Could not start metadata lookup") from exc
    while not stopping.is_set():
        if result.done():
            return result.result()
        stopping.wait(0.05)
    raise InterruptedError()


def tls_context() -> ssl.SSLContext:
    # A frozen Mac app cannot rely on its build machine's Homebrew CA path.
    context = ssl.create_default_context()
    if (sys.platform == "darwin" and not context.cert_store_stats()["x509_ca"]
            and "SSL_CERT_FILE" not in os.environ and "SSL_CERT_DIR" not in os.environ):
        context.load_verify_locations(cafile="/etc/ssl/cert.pem")
    return context


def fetch_release() -> dict:
    # Single fixed destination, no cookies, query parameters or redirects.
    from http.client import HTTPSConnection

    connection = HTTPSConnection("api.github.com", timeout=5, context=tls_context())
    try:
        # Check consent and record the attempt before any network activity.
        # DNS can outlast the socket timeout, so never hold the preferences
        # lock during connect (DNS, TCP and TLS) or while reading the reply.
        dispatch = _dispatch_guard.get()
        with dispatch():
            connection.auto_open = False  # Never reconnect implicitly in request().
        connection.connect()
        # An opt-out or a newer reservation during connect cancels the GET.
        with dispatch():
            connection.request("GET", f"/repos/{REPO}/releases/latest",
                               headers={"Accept": "application/vnd.github+json", "User-Agent": "eRechnung"})
        response = connection.getresponse()
        if response.status != 200:
            raise OSError("GitHub release unavailable")
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("Oversized GitHub response")
        return json.loads(raw.decode("utf-8"))
    finally:
        connection.close()


def _version(value: Any) -> tuple[int, ...]:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", value):
        return ()
    return tuple(map(int, value.split(".")))


def _notices(items: Any, latest: tuple[int, ...]) -> list[dict]:
    notices = []
    if isinstance(items, list):
        for item in items[:50]:
            if not isinstance(item, dict) or item.get("severity") not in ("important", "critical"):
                continue
            start, end = _version(item.get("from")), _version(item.get("before"))
            if not start or not start < end <= latest:
                continue
            if all(isinstance(item.get(k), str) and item[k].strip() and len(item[k]) <= 600
                   and not re.search(r"[\ud800-\udfff]", item[k]) for k in ("de", "en")):
                notices.append({k: item[k] for k in ("from", "before", "severity", "de", "en")})
    return notices


def parse_release(data: dict) -> dict:
    """Keep only a stable tag and the optional, bounded bilingual notices."""
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        raise ValueError("Expected stable release")
    tag = data.get("tag_name")
    latest = _version(tag.removeprefix("v")) if isinstance(tag, str) else ()
    if not latest:
        raise ValueError("Unexpected release tag")
    notices = []
    body = data.get("body")
    if isinstance(body, str) and MARKER in body:
        block, end, _ = body.partition(MARKER)[2].partition("-->")
        if end:
            try:
                notices = _notices(json.loads(block), latest)
            except (ValueError, RecursionError):
                pass  # A broken optional comment must not hide a new release.
    release = {"tag": tag, "notices": notices}
    if isinstance(body, str) and body.count(PACKAGE_MARKER) == 1:
        block, end, _ = body.partition(PACKAGE_MARKER)[2].partition("-->")
        if end and _bounded_envelope(block):
            release["packages"] = block
    return release


def _bounded_envelope(value: Any) -> bool:
    # The cache is untrusted. Verification is deferred until downloads are enabled.
    return isinstance(value, str) and 0 < len(value) <= MAX_ENVELOPE and value.isascii()


def read_state(path: Path, *, strict: bool = False) -> dict:
    """Readers default to no consent. Writers must distinguish I/O errors from first use."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, RecursionError):
        return {}
    except OSError:
        if strict:
            raise
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("enabled"), bool):
        return {}
    last = data.get("last_attempt", 0)
    if type(last) is not int or last < 0:
        return {}
    release = data.get("release")
    state: dict[str, Any] = {"enabled": data["enabled"], "last_attempt": last}
    for field in ("consent_revision", "check_revision"):
        revision = data.get(field)
        if isinstance(revision, str) and re.fullmatch(r"[0-9a-f]{32}", revision):
            state[field] = revision
    # These counters order checks even if clocks disagree or two requests
    # start in the same tick. An older cache has at most one known result.
    attempt = data.get("attempt_id")
    result_id = data.get("result_id")
    if type(attempt) is int and type(result_id) is int and 0 <= result_id <= attempt < 2**63:
        state.update(attempt_id=attempt, result_id=result_id)
    else:
        state.update(attempt_id=0, result_id=0)
    if type(data.get("last_success")) is int and 0 < data["last_success"] <= last:
        state["last_success"] = data["last_success"]
    if state["enabled"] and data.get("download") is True:
        state["download"] = True
        approval = data.get("approval")
        if isinstance(approval, str) and re.fullmatch(r"[a-f0-9]{32}", approval):
            state["approval"] = approval
            # A different check or download consent issues a fresh approval.
            if data.get("install_claim") == approval:
                state["install_claim"] = approval
        failed = data.get("failed_install")
        if _version(failed):
            state["failed_install"] = failed
    if isinstance(release, dict):
        tag = release.get("tag")
        latest = _version(tag.removeprefix("v")) if isinstance(tag, str) else ()
        if latest:
            state["release"] = {"tag": tag, "notices": _notices(release.get("notices"), latest)}
            if _bounded_envelope(release.get("packages")):
                state["release"]["packages"] = release["packages"]
            # A manual-only result falls after the attempt visible at its
            # start, possibly before any numbered attempt has been made.
            manual_order = data.get("manual_order")
            if type(manual_order) is int and 0 < manual_order < 2**63:
                state["manual_order"] = manual_order
            elif not state["result_id"]:
                state.update(attempt_id=max(1, state["attempt_id"]), result_id=1)
    return state


def result(current: str, language: str, enabled: bool | None, release: Any = None,
           *, offline: bool = False) -> dict:
    """Re-evaluate cached notices after app updates and changes of UI language."""
    info: dict[str, Any] = {
        "current": current, "enabled": enabled, "latest": None, "url": RELEASES,
        "error": "offline" if offline else None, "update_available": False,
        "severity": "normal", "message": "",
    }
    tag = release.get("tag") if isinstance(release, dict) else None
    if not isinstance(tag, str):
        return info
    latest = tag.removeprefix("v")
    installed, available = _version(current), _version(latest)
    if not installed or not available:
        return info
    info.update(latest=latest, url=f"{RELEASES}/tag/{tag}", update_available=available > installed)
    if info["update_available"]:
        for item in release["notices"]:
            if (_version(item["from"]) <= installed < _version(item["before"])
                    and LEVELS.index(item["severity"]) > LEVELS.index(info["severity"])):
                info.update(severity=item["severity"], message=item[language].strip())
    return info
