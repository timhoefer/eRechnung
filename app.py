"""Lokale Web-App zur Erstellung von ZUGFeRD-E-Rechnungen."""
from __future__ import annotations

import codecs
import collections
import dataclasses
import hashlib
import json
import logging
import os
import secrets
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from datetime import date, timedelta
from http.client import HTTPException
from itertools import count
from pathlib import Path
from typing import Any, NamedTuple, cast
from urllib.parse import urlparse

from flask import (
    Flask,
    Response,
    abort,
    flash,
    g,
    has_request_context,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from itsdangerous import BadSignature, URLSafeTimedSerializer
from packaging.version import Version

import app_updates
import archive_guard
import archive_management
import archive_recovery
import archive_view
import data_directory
import data_move
import designer_preview
import document_validation
import invoice_archive
import invoice_currencies
import invoice_design
import invoice_documents
import invoice_generation
import invoice_journal
import invoice_revisions
import issuer_store
import journal_export
import update_installation
import update_packages
import upgrade_snapshot
import validation_status
from change_confirmation import Confirmations
from countries import BUYER_STATES, COUNTRIES
from desktop_platform import can_browse_folder
from i18n import LANGUAGES, get_ui_lang, localize_rule, text_sort_key
from i18n import t as translate
from invoice_archive import (
    ArchiveError,
    archive_row_revision,
    belongs_to_issuer,
    config_lock,
    correction_snapshot,
    data_lock,
    delete_archive_bundle,
    is_sync_conflict,
    legacy_document_number,
    pending_invoice_number,
    publish_csv,
    recover_interrupted_deletion,
    with_history_numbers,
)
from invoice_core import (
    UNITS,
    UNRESOLVED_ACCOUNT_KEY,
    BankSelectionError,
    DuplicateBankAccount,
    account_key,
    archived_account_key,
    datefmt_filter,
    money_filter,
    price_filter,
    qtyfmt_filter,
    render_invoice_preview,
    select_account,
    submitted_account_key,
    suggest_invoice_number,
)
from invoice_core import safe_name as safe_name
from invoice_core import seller_accounts as seller_accounts
from invoice_identity import REFERENCE_TYPES, InvoiceIdentity, read_invoice_identity
from invoice_journal import JournalConflict
from invoice_journal import journal_record as _journal_record
from invoice_validation import (
    PROFILES,
    ValidatedInputs,
    parse_items,
    read_invoice_header,
    valid_seller_email,
    validate_invoice_inputs,
)
from issuer_store import SELLER_FIELDS, clean_account_identifier, valid_seller
from issuer_store import seller_revision as seller_revision
from seller_legal import LEGAL_FIELDS
from version import __version__ as APP_VERSION
from whats_new import ANNOUNCEMENT
from zugferd import (
    TAX_TREATMENTS,
    build_pdf,
    loc,
    payment_amounts,
    render_html_pdf,
    render_html_pdf_with_pages,
)
from zugferd import (
    build_xml as build_xml,
)

logger = logging.getLogger("erechnung")

# Als gebündelte .app (PyInstaller) liegen Code/Ressourcen schreibgeschützt im
# Bundle (sys._MEIPASS), Nutzerdaten gehören nach ~/Library/Application Support.
# Im normalen Quell-Start (run.sh / start.command) bleibt alles wie gehabt.
FROZEN = getattr(sys, "frozen", False)
if FROZEN:
    RESOURCE_BASE = Path(sys._MEIPASS)  # type: ignore[attr-defined]  # nur im Bundle
    from desktop_platform import frozen_data_dir
    BASE = frozen_data_dir(sys.platform, Path.home(), os.environ)
else:
    RESOURCE_BASE = Path(__file__).parent
    BASE = Path(__file__).parent


TEST_MODE = os.environ.get("ERECHNUNG_TEST_MODE") == "1"
if TEST_MODE or "--selftest" in sys.argv or "--gui-selftest" in sys.argv:
    # Fontconfig may still memory-map a cache file during Windows interpreter
    # shutdown. Remove what is possible without an atexit traceback.
    _SELFTEST_DIR = tempfile.TemporaryDirectory(
        prefix="erechnung-selftest-", ignore_cleanup_errors=(sys.platform == "win32"))
    BASE = Path(_SELFTEST_DIR.name).resolve()
BASE.mkdir(parents=True, exist_ok=True)


def _patch_cffi_dlopen() -> None:
    """WeasyPrint lädt native Libs per Leaf-Name, z. B. cffi.dlopen('libpango-1.0.dylib').
    dlopen durchsucht das App-Bundle aber nicht. Wir mappen darum jeden gesuchten
    Namen, der als Datei im Bundle existiert, auf seinen absoluten Pfad.

    Bewusst OHNE DYLD_*-Variablen gelöst – die werden unter macOS Hardened Runtime
    (für die spätere Notarisierung nötig) ignoriert. Läuft vor dem ersten Import
    von WeasyPrint, da dieser erst in build_pdf() erfolgt."""
    import os as _os

    import cffi

    libdir = Path(sys._MEIPASS)  # type: ignore[attr-defined]
    _dbg = _os.environ.get("ERECHNUNG_DEBUG")

    # WeasyPrint probiert je Lib mehrere Namensvarianten der Reihe nach und nimmt
    # den ersten Treffer. Damit schon der ERSTE Versuch ins Bundle zeigt (und nicht
    # zufällig ein systemweit installiertes Homebrew-Pango erwischt), mappen wir
    # alle Varianten explizit auf die gebündelte Datei.
    _ALIASES = {
        "libgobject-2.0.0.dylib": ("libgobject-2.0-0", "gobject-2.0-0", "gobject-2.0"),
        "libpango-1.0.dylib": ("libpango-1.0-0", "pango-1.0-0", "pango-1.0"),
        "libharfbuzz.0.dylib": ("libharfbuzz-0", "harfbuzz", "harfbuzz-0.0"),
        "libharfbuzz-subset.0.dylib": ("libharfbuzz-subset-0", "harfbuzz-subset", "harfbuzz-subset-0.0"),
        "libfontconfig.1.dylib": ("libfontconfig-1", "fontconfig-1", "fontconfig"),
        "libpangoft2-1.0.dylib": ("libpangoft2-1.0-0", "pangoft2-1.0-0", "pangoft2-1.0"),
    }
    _name_map = {}
    for _file, _variants in _ALIASES.items():
        if (libdir / _file).exists():
            for _v in _variants:
                _name_map[_v] = str(libdir / _file)

    _orig = cffi.FFI.dlopen

    def _dlopen(self, name=None, *args, **kwargs):
        if name:
            if name in _name_map:
                name = _name_map[name]
            else:
                cand = libdir / Path(name).name
                if cand.exists():
                    name = str(cand)
            if _dbg:
                print(f"[patch] dlopen -> {name}", file=sys.stderr)
        return _orig(self, name, *args, **kwargs)

    cffi.FFI.dlopen = _dlopen


if FROZEN and sys.platform == "darwin":
    _patch_cffi_dlopen()
elif FROZEN and sys.platform == "win32":
    from desktop_platform import configure_windows_runtime
    configure_windows_runtime(RESOURCE_BASE, BASE)

CONFIG_FILE = BASE / "config.json"  # Datenordner und lokal gelesene Feature-Hinweise
_config_state = data_directory.ConfigState()


def _load_app_config() -> dict | None:
    return _config_state.load(CONFIG_FILE)


def _save_app_config(config: dict) -> bool:
    try:
        _write_json(CONFIG_FILE, config)
    except (OSError, ValueError, RecursionError):
        logger.warning("Could not save app configuration", exc_info=True)
        return False
    _config_state.known = CONFIG_FILE
    return True


def _update_app_config(change: Callable[[dict], None]) -> dict | None:
    """Serialize all settings changes, even when two apps lock different backups."""
    try:
        with config_lock(CONFIG_FILE):
            config = _load_app_config()
            if config is None or not _config_state.matches(CONFIG_FILE, config, BASE, DATA_DIR):
                return None
            updated = config.copy()
            change(updated)
            if updated != config and not _save_app_config(updated):
                return None
            return updated
    except (OSError, ArchiveError):
        logger.warning("Cannot lock app configuration", exc_info=True)
        return None


def _resolve_data_dir() -> Path | None:
    """Keep the selected archive even while its volume is disconnected."""
    if TEST_MODE:
        return BASE
    config = _load_app_config()
    return data_directory.configured_folder(BASE, config) if config is not None else None


# Leave the paths unbound until startup (or a retry) identifies the archive.
DATA_DIR: Path
SELLER_FILE: Path
CUSTOMERS_FILE: Path
OUTPUT_DIR: Path
_protection: archive_guard.ArchiveGuard | None = None


def _bind_data_dir(directory: Path) -> None:
    global DATA_DIR, SELLER_FILE, CUSTOMERS_FILE, OUTPUT_DIR
    DATA_DIR = directory
    SELLER_FILE = directory / "seller.json"
    CUSTOMERS_FILE = directory / "customers.json"
    OUTPUT_DIR = directory / "output"


def _open_configured_archive() -> bool:
    global _protection
    _protection = None
    config = {} if TEST_MODE else _load_app_config()
    if config is None:
        return False
    directory = data_directory.configured_folder(BASE, config)
    _config_state.bound(CONFIG_FILE, config)
    fresh = None
    if not config.get("data_dir") and _config_state.pending_move is None:
        fresh = data_directory.initialize_default_archive(directory, CONFIG_FILE)
    if not TEST_MODE:
        _protection = archive_guard.ArchiveGuard(
            CONFIG_FILE.parent, APP_VERSION, fresh=fresh,
            needs_review=str(directory) != str(BASE.resolve()) or not CONFIG_FILE.is_file())
    _bind_data_dir(directory)
    return True


_archive_initialized = _open_configured_archive()


def _selection_error() -> str:
    """A second running app can finish a move while this one waits for the lock."""
    if TEST_MODE or _config_state.active_file != CONFIG_FILE:
        return ""
    config = _load_app_config()
    if config is None:
        return "config_unreadable"
    return "" if _config_state.matches(CONFIG_FILE, config, BASE, DATA_DIR) else "data_dir_changed"


def _move_target(raw: str) -> Path:
    """Reject invalid requests before creating the destination or its lock file."""
    target = data_directory.selected_folder(raw).resolve() if raw else BASE.resolve()
    if TEST_MODE and str(target) != str(BASE.resolve()):
        raise data_move.MoveError("test_data_dir_locked")
    config = _load_app_config() if _archive_initialized else None
    if config is None:
        raise data_move.MoveError("config_unreadable")
    if not _config_state.matches(CONFIG_FILE, config, BASE, DATA_DIR):
        raise data_move.MoveError("data_dir_changed")
    if not data_directory.stable_target(target):
        raise data_move.MoveError("data_dir_err_write")
    if error := data_directory.root_error(DATA_DIR):
        raise data_move.MoveError(error)
    if data_directory.nested(DATA_DIR, target):
        raise data_move.MoveError("data_dir_err_nested")
    target.mkdir(parents=True, exist_ok=True)
    return target


def set_data_dir(raw: str) -> tuple[bool, str]:
    try:
        target = _move_target(raw)
        # Keep profiles in place while another process finalizes an invoice.
        # Nonblocking target acquisition also avoids opposing moves deadlocking.
        with DATA_LOCK, data_lock(DATA_DIR), data_lock(target, blocking=False):
            if error := _selection_error():
                return False, error
            if _config_state.pending_move == CONFIG_FILE:
                return False, "data_dir_move_incomplete"
            if _protection is not None:
                _protection.check(DATA_DIR)
            if has_request_context() and request.form.get("origin") == "onboarding":
                # Never create output for a partially synced archive. From an
                # empty installation, open existing data without merging it.
                output = target / "output"
                existing = data_directory.has_archive_data(target)
                if existing and not output.is_dir():
                    return False, "data_dir_unavailable"
                if (_protection is not None and str(target) != str(DATA_DIR) and _protection.empty(DATA_DIR)
                        and (existing or output.is_symlink() or output.is_junction()
                             or (output.is_dir() and not archive_guard.output_empty(output)))):
                    if error := data_directory.root_error(target):
                        return False, error
                    data_directory.check_shared_paths(target)
                    _check_move_editor(DATA_DIR)
                    _protection.select(target, _write_json, _activate_data_dir, blank=DATA_DIR)
                    _bind_issuer_paths("default")
                    g.moved_scopes = _editor_scopes()
                    return True, "data_dir_ok"
            data_move.recover_profiles(DATA_DIR, target)
            return _set_data_dir(target)
    except data_move.MoveError as exc:
        return False, exc.key
    except upgrade_snapshot.SnapshotError:
        return False, "backup_failed"
    except archive_guard.ArchiveMismatch:
        return False, "archive_unrecognized"
    except ArchiveError as exc:
        if exc.code == "invalid_archive" and exc.filename:
            if has_request_context():
                g.invalid_archive_file = exc.filename
            return False, "data_dir_err_archive"
        return False, "data_dir_err_write"
    except (OSError, ValueError, RuntimeError):
        return False, "data_dir_err_write"


def _check_move_editor(source: Path) -> None:
    # The archive may have been replaced between validating the request
    # and taking the source snapshot, even at the same path.
    if has_request_context() and "write_scope" in g:
        if (issuer_store.issuer_scope(source) != g.write_scope
                or ("output_scope" in request.form and request.form["output_scope"] != _profile_output_scope())):
            raise data_move.MoveError("data_dir_changed")


def _set_data_dir(target: Path) -> tuple[bool, str]:
    """Activate a verified folder under the source and destination locks."""
    if TEST_MODE and str(target.resolve()) != str(BASE.resolve()):
        return False, "test_data_dir_locked"
    move = data_move.prepare(DATA_DIR, target, check_editor=_check_move_editor)
    if move:
        if has_request_context():
            # Only this verified destination can receive the open draft.
            profile = issuer_store.issuer_directory(target, current_issuer())
            g.moved_scopes = issuer_store.issuer_scope(target), issuer_store.issuer_scope(profile)
        move.check_directories()
    if not data_directory.is_ready(target):
        return False, "data_dir_err_write"
    # A second instance can see the marker and try to reopen a different
    # backup. Keep the selection locked until cleanup and marker removal finish.
    with config_lock(CONFIG_FILE):
        if not _activate_data_dir(target, pending_move=move.recovery_marker() if move else None):
            return False, "data_dir_err_save"
        if move:
            _finish_move(move)
    if has_request_context():
        # Rebind paths only. The request belongs to the source directory.
        _bind_issuer_paths(current_issuer())
    return True, "data_dir_ok"


def _finish_move(move: data_move.VerifiedMove) -> None:
    old, target = move.source.root, move.target.root
    if _selection_error() or not move.cleanup():
        # Roll back only to a complete source, without overwriting a third
        # party's choice of a different archive.
        try:
            if (move.can_restore_source() and not _selection_error()
                    and _remember_data_dir(old) and _resolve_data_dir() == old):
                raise data_move.MoveError("data_dir_err_write")
        except OSError:
            pass  # The source or configuration volume also became unavailable.
        _bind_data_dir(old)
        _config_state.failed = CONFIG_FILE
        raise data_move.MoveError("data_dir_err_save")

    validation_status.relocate_unsaved(old, target)
    # The source may now be partial. Keep the durable recovery marker until
    # the complete target passes verification, including cleaned-up members.
    if not move.target_intact() or not _remember_data_dir(target):
        raise data_move.MoveError("data_dir_move_incomplete")


def _activate_data_dir(target: Path, *, pending_move: dict | None = None) -> bool:
    # Recheck after the copy and cover explicit reconnection without a move.
    data_directory.check_shared_paths(target)
    return _remember_data_dir(target, pending_move=pending_move)


def _remember_data_dir(target: Path, *, pending_move: dict | None = None) -> bool:
    if data_directory.root_error(target) or not data_directory.stable_target(target):
        return False

    def select(config: dict) -> None:
        config["data_dir"] = "" if str(target.resolve()) == str(BASE.resolve()) else str(target)
        if pending_move is None:
            config.pop("pending_move", None)
        else:
            config["pending_move"] = pending_move

    cfg = _update_app_config(select)
    if cfg is None:
        return False
    _config_state.bound(CONFIG_FILE, cfg)
    # Bind the verified path even if the default alias changed during the save.
    _bind_data_dir(target)
    # A pending move may still roll back to the original folder.
    if pending_move is None:
        _downloads.invalidate_archive(target)
    archive_management.clear_summary_cache()
    return True


app = Flask(
    __name__,
    template_folder=str(RESOURCE_BASE / "templates"),
    static_folder=str(RESOURCE_BASE / "static"),
)
# Flash-Messages signieren. Lokal/Single-User: aus Env, sonst pro Start zufällig
# (kein hartkodiertes Secret mehr; Flash überlebt einen Neustart nicht – egal hier).
app.secret_key = os.environ.get("ERECHNUNG_SECRET_KEY") or secrets.token_hex(32)
# Upload-/Form-Größe begrenzen (Schutz vor Speicher-DoS über /validate).
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024  # 25 MB
# Templates bei Änderung neu laden, ohne Server-Neustart (Quell-Start). Vernachlässig-
# barer Aufwand lokal; verhindert „neues CSS auf altem HTML" nach einem git pull.
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.jinja_env.auto_reload = True


@app.after_request
def static_javascript_mimetype(response):
    # Windows registry entries can map .mjs/.js to text/plain. Module scripts
    # require a JavaScript MIME type, regardless of the machine's file mappings.
    filename = (request.view_args or {}).get("filename", "")
    if (request.endpoint == "static" and response.status_code in {200, 206}
            and filename.endswith((".js", ".mjs"))):
        response.mimetype = "text/javascript"
    return response


# Die App ist ein rein lokales Tool (127.0.0.1). Hostnamen, die als „lokal"
# gelten – schützt gegen DNS-Rebinding und Cross-Site-Zugriffe von Webseiten.
DATA_LOCK = threading.RLock()
CHANGE_CONFIRMATIONS = Confirmations()


class ChangeConfirmationRequired(Exception):
    def __init__(self, confirmation: dict):
        self.confirmation = confirmation


def confirm_change(title: str, message: str, before, after, details: list[dict], *, prefix: str = "") -> None:
    """Protect changes to saved data while DATA_LOCK is held.

    All handlers check before their first persistent side effect. The signature
    includes the complete request and current data, not a client 'confirmed' flag.
    """
    if not has_request_context():
        return
    owner = session.setdefault("change_confirmation_owner", secrets.token_urlsafe(24))
    fields = request.form.to_dict(flat=False)
    fields.pop("_change_confirmation", None)
    fields.pop("_change_acknowledged", None)
    payload = [str(DATA_DIR.resolve()), current_issuer(), request.path,
               request.args.to_dict(flat=False), fields, before, after]
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    token = request.headers.get("X-Change-Confirmation") or request.form.get("_change_confirmation", "")
    acknowledgement = (translate(get_ui_lang(request))["revision_ack"]
                       if request.endpoint == "archive_revise" else "")
    fresh = CHANGE_CONFIRMATIONS.check(token, owner, fingerprint, prefix=prefix)
    if fresh:
        raise ChangeConfirmationRequired({
            "token": fresh, "title": title, "message": message, "details": details,
            "cancel_url": url_for("change_confirmation_cancel", issuer=None),
            "acknowledgement": acknowledgement,
            "confirm_label": translate(get_ui_lang(request))["revision_start"] if acknowledgement else "",
            "alternative_label": translate(get_ui_lang(request))["issuer_correct_invoice"] if acknowledgement else "",
        })


@app.errorhandler(ChangeConfirmationRequired)
def change_confirmation_required(error):
    ui = translate(get_ui_lang(request))
    if request.headers.get("X-Requested-With") == "fetch":
        response = app.make_response(({
            "ok": False, "message": ui["change_pending"], "confirmation": error.confirmation,
        }, 428))
    else:
        draft_key = f"erechnung:lang:{issuer_scope()}:{current_issuer()}"
        if g.get("revision_ticket"):
            draft_key += ":revision:" + g.revision_ticket
        elif g.get("correction_source"):
            draft_key += ":correction:" + g.correction_source
        response = app.make_response((render_template(
            "confirm_change.html", confirmation=error.confirmation,
            action=request.full_path.rstrip("?"), fields=request.form.lists(),
            back=url_for("index"),
            draft_key=draft_key if request.endpoint == "generate" else "",
        ), 428))
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/changes/cancel", methods=["POST"])
def change_confirmation_cancel():
    CHANGE_CONFIRMATIONS.discard(request.form.get("token", ""), session.get("change_confirmation_owner", ""))
    if request.headers.get("X-Requested-With") != "fetch" and "back" in request.form:
        back = request.form["back"]
        parsed = urlparse(back)
        if parsed.scheme or parsed.netloc or parsed.path != "/":
            back = url_for("index", issuer=None)
        return redirect(back, code=303)
    return "", 204


def change_details(before: dict, after: dict) -> list[dict]:
    ui = translate(get_ui_lang(request))
    aliases = {"address_line": "street", "account_name": "account_holder",
               "kind": "account_kind", "bank_kind": "account_kind", "contact": "attn",
               "reference": "buyer_reference", "profile_label": "issuer_profile_label",
               "payment_term_days": "buyer_term_days", "accounts": "sec_payment",
               "unit": "unit", "unit_price": "unit_price", "quantity": "quantity"}

    def display(value):
        if value is None or value == "" or value == []:
            return "—"
        if isinstance(value, bool):
            return ui["change_yes"] if value else ui["change_no"]
        if isinstance(value, list):
            return "\n\n".join(display(v) for v in value)
        if isinstance(value, dict):
            return "\n".join(f"{ui.get(aliases.get(k, k), k)}: {display(v)}" for k, v in value.items() if v)
        return str(value)

    def value(record, key):
        if key == "show_tax_number":
            return record.get(key, True)
        if key == "bank_kind":
            return record.get(key) or ("intl" if record.get("account_number") else "iban")
        return record.get(key, "")

    details = []
    for key in sorted(before.keys() | after.keys()):
        if key.startswith("_") or key == "last_invoice_number":
            continue
        old, new = value(before, key), value(after, key)
        if old == new or (old in (None, "", []) and new in (None, "", [])):
            continue
        label = ui.get(aliases.get(key, key), key)
        if key == "logo":
            old = ui["change_old_logo"] if old else "—"
            new = ui["change_new_logo"] if new else "—"
        if key == "bank_kind":
            old, new = (ui.get("kind_" + str(v), str(v)) for v in (old, new))
        details.append({"label": label, "before": display(old), "after": display(new)})
    return details

LOCAL_HOSTNAMES = {"127.0.0.1", "localhost", "::1"}


def _netloc_is_local(netloc: str | None) -> bool:
    """True, wenn host[:port] auf 127.0.0.1/localhost/::1 zeigt."""
    if not netloc:
        return False
    try:
        host = urlparse("//" + netloc).hostname
    except ValueError:
        return False
    return host in LOCAL_HOSTNAMES


@app.before_request
def _guard_local_only():
    """Zwei Schutzschichten für das localhost-Tool:
    1) Host-Header muss lokal sein  -> blockt DNS-Rebinding.
    2) Bei zustandsändernden Methoden muss Origin/Referer lokal sein -> blockt
       CSRF (eine fremde Webseite kann sonst Formulare an 127.0.0.1 senden und
       z. B. die Bankverbindung in den Stammdaten überschreiben)."""
    if not _netloc_is_local(request.host):
        abort(403)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("Origin")
        if origin is not None:
            if not _netloc_is_local(urlparse(origin).netloc):
                abort(403)
        else:
            referer = request.headers.get("Referer")
            if referer is not None and not _netloc_is_local(urlparse(referer).netloc):
                abort(403)


# These routes must remain available without a mounted data folder or a
# selected issuer. Keep the two request guards in sync as features are added.
UPDATE_ENDPOINTS = {
    "check_updates", "update_preference",
    "update_state", "update_notice",
    "update_download_status", "install_update",
}
APP_LOCAL_ENDPOINTS = UPDATE_ENDPOINTS | {
    "static", "save_theme", "setlang", "data_dir_browse", "data_dir_reconnect", "archive_restore",
}


ARCHIVE_READ_ENDPOINTS = {
    "export_csv", "download", "download_zip", "view", "archive_preview", "reveal",
    "archive_versions", "archive_version_file", "archive_version_reveal",
}


def _config_recovery(*, changed=False):
    lang = get_ui_lang(request)
    ui = translate(lang)
    message = ui["config_restart" if changed else "config_unreadable"]
    if request.is_json or request.headers.get("X-Requested-With") == "fetch":
        return {"ok": False, "message": message}, 503
    # The normal template context itself reads config.json.
    page = app.jinja_env.get_template("data_recovery.html")
    return page.render(t=ui, lang=lang, path=CONFIG_FILE, title=message,
                       retry=None if changed else url_for("index", issuer=None)), 503


@app.before_request
def _guard_configuration():
    """Do not touch an archive or acquire its lock until its location is known."""
    global _archive_initialized
    if request.endpoint in {"static", "save_theme"} or request.endpoint in UPDATE_ENDPOINTS:
        return
    if _archive_initialized:
        if _config_state.failed != CONFIG_FILE:
            return
        # Recover an earlier read failure only if open forms still belong
        # to the active archive. A new selection requires a restart.
        with DATA_LOCK:
            restored = _resolve_data_dir()
            if restored is None or str(restored) != str(DATA_DIR):
                return _config_recovery(changed=restored is not None)
            _config_state.failed = None
            return
    if request.method == "GET" and request.endpoint == "index":
        with DATA_LOCK:
            if not _archive_initialized:
                _archive_initialized = _open_configured_archive()
            if _archive_initialized:
                return
    return _config_recovery()


def _interrupted_draft(status: int):
    # Do not read an unrelated issuer via the normal template context.
    lang = get_ui_lang(request)
    ui = translate(lang)
    page = app.jinja_env.get_template("revision_error.html")
    return page.render(lang=lang, t=ui, title=ui["draft_folder_title"],
                       message=ui["draft_folder_help"], retry_draft=True), status


def _unavailable_folder(error_key: str = ""):
    if request.endpoint == "index" and "draft_scope" in request.args:
        return _interrupted_draft(503)
    lang = get_ui_lang(request)
    ui = translate(lang)
    if request.is_json or request.headers.get("X-Requested-With") == "fetch":
        return {"ok": False, "message": ui[error_key or "data_dir_unavailable"]}, 503
    # Rendering recovery must not depend on reading the missing issuer again.
    page = app.jinja_env.get_template("data_unavailable.html")
    backups = []
    if _protection and _config_state.pending_move != CONFIG_FILE and error_key != "backup_failed":
        backups = upgrade_snapshot.available_snapshots(_protection.local)
    return page.render(lang=lang, t=ui, folder=str(DATA_DIR), error=ui.get(error_key, ""),
                       backups=backups, backup_failed=error_key == "backup_failed",
                       can_browse=can_browse_folder(app.config)), 503


@app.errorhandler(issuer_store.ScopeUnavailable)
def _scope_unavailable(error):
    return _unavailable_folder()


def _confirm_archive(review: archive_guard.Review):
    ui = translate(get_ui_lang(request))
    if request.endpoint != "index" or request.method != "GET":
        return {"ok": False, "message": ui["archive_check"]}, 503
    page = app.jinja_env.get_template("archive_check.html")
    return page.render(lang=get_ui_lang(request), t=ui, folder=str(DATA_DIR), review=review,
                       can_browse=can_browse_folder(app.config))


def _protect_archive():
    # The first document request precedes _select_issuer, which can recover
    # interrupted writes. Never perform such a recovery before a verified copy.
    guard = _protection
    if guard is None:
        return None
    try:
        if guard.active:
            guard.check(DATA_DIR)
            return None
        with DATA_LOCK, data_lock(DATA_DIR), config_lock(CONFIG_FILE):
            if error := _selection_error():
                return _config_recovery(changed=error == "data_dir_changed")
            approved = ""
            if request.endpoint == "archive_accept" and request.form.get("confirm") == "yes":
                approved = request.form.get("scope", "")
            review = guard.prepare(DATA_DIR, _write_json, approved)
            if review is not None:
                return _confirm_archive(review)
    except upgrade_snapshot.SnapshotError:
        return _unavailable_folder("backup_failed")
    except (archive_guard.ArchiveMismatch, OSError, ValueError, ArchiveError, issuer_store.IssuerError):
        return _unavailable_folder("archive_unrecognized")
    return None


@app.post("/data-dir/accept")
def archive_accept():
    return redirect(url_for("index", issuer=None), code=303)


@app.before_request
def _guard_data_dir():
    # This runs after the local-only check and before any data lock, issuer
    # lookup, recovery or write. Reconnecting the original volume suffices.
    # setlang only sets a cookie and redirects. The destination checks the
    # folder before resolving the issuer so even an offline draft is retryable.
    if request.endpoint not in APP_LOCAL_ENDPOINTS:
        if _config_state.pending_move == CONFIG_FILE:
            return _unavailable_folder("data_dir_move_incomplete")
        if error := data_directory.root_error(DATA_DIR):
            return _unavailable_folder("" if error == "data_dir_unavailable" else error)
        return _protect_archive()


# Every editor write carries the folder identity captured when the form opened.
# Archive actions and designs have their own scope and revision checks.
EDITOR_WRITES = {
    "settings", "settings_autosave", "customers_autosave", "customers_items_save",
    "customers_save", "customers_delete", "generate", "data_dir_set",
    "issuer_create", "issuer_delete", "issuer_set_default", "issuer_restore",
}


class EditorFolderChanged(OSError):
    """A pending editor write no longer owns the selected folder."""


@app.errorhandler(EditorFolderChanged)
def _stale_editor(error=None):
    if request.endpoint == "index" and "draft_scope" in request.args:
        return _interrupted_draft(409)
    lang = get_ui_lang(request)
    ui = translate(lang)
    message = ui["data_dir_changed"]
    if request.is_json or request.headers.get("X-Requested-With") == "fetch":
        return {"ok": False, "message": message}, 409
    page = app.jinja_env.get_template("revision_error.html")
    return page.render(lang=lang, t=ui, title=ui["data_dir_unavailable"], message=message), 409


def _profile_output_scope() -> str:
    """The selected profile may go offline independently of the shared root."""
    if current_issuer() == "default":
        return issuer_scope()
    try:
        return issuer_store.issuer_scope(seller_file().parent)
    except OSError:
        return ""  # An offline profile has no usable export token.


@app.before_request
def _lock_data_changes():
    # Serialize writes in the threaded local server, including read-modify-write
    # operations. Archive reads hold the same lock until all response bytes have
    # been read, so a ZIP cannot mix files from before and after a replacement.
    # Live previews do not need to wait for invoice generation.
    editor_write = request.method == "POST" and request.endpoint in EDITOR_WRITES
    if editor_write or (request.method == "POST" and request.endpoint in {
        "archive_delete", "archive_revise", "whats_new_seen", "design_save", "design_logo_save",
        "validate", "settings_panel",
    }) or (request.method in {"GET", "HEAD", "POST"} and request.endpoint in ARCHIVE_READ_ENDPOINTS) or (
        # Read each displayed row and its revision from the same snapshot.
        request.method in {"GET", "HEAD"} and request.endpoint in {"settings_panel", "validate", "index"}
    ):
        DATA_LOCK.acquire()
        g.data_locked = True
        if _config_state.pending_move == CONFIG_FILE:
            return _unavailable_folder("data_dir_move_incomplete")
        # Hold the shared process lock across the complete read/modify/write operation.
        lock = data_lock(SELLER_FILE.parent)
        try:
            lock.__enter__()
        except (OSError, ArchiveError):
            return _unavailable_folder()
        g.archive_lock = lock
        if error := _selection_error():
            return _config_recovery(changed=error == "data_dir_changed")
        if _protection is not None:
            try:
                _protection.check(DATA_DIR)
            except (archive_guard.ArchiveMismatch, OSError, ValueError):
                return _unavailable_folder("archive_unrecognized")
        if request.endpoint == "index":
            # Bind every read (including the defaults and archive links) to
            # the same folder. A sync client is not covered by DATA_LOCK.
            try:
                g.editor_scope = issuer_store.issuer_scope(SELLER_FILE.parent)
            except OSError:
                return _unavailable_folder()
            if "draft_scope" in request.args and request.args.getlist("draft_scope") != [g.editor_scope]:
                return _stale_editor()
        if editor_write:
            return _check_editor_scope()


def _check_editor_scope():
    scopes = request.form.getlist("data_scope") + request.headers.getlist("X-Data-Scope")
    try:
        scope = issuer_scope()
        if set(scopes) != {scope}:
            return _stale_editor()
        # The approved source stays fixed even during a verified move.
        # Only the export also needs a pinned scope for its response.
        g.write_scope = scope
        if request.endpoint == "generate":
            # The receipt and any rejected draft belong to this request.
            # A second stat while rendering either response can fail or
            # silently rebind links to a different archive.
            g.editor_scope = scope
    except OSError:
        return _unavailable_folder()


@app.after_request
def _remember_saved_files(response):
    if (_protection is not None and g.get("archive_lock") and request.method == "POST"
            and response.status_code < 400):
        try:
            _protection.remember_files(DATA_DIR, _write_json)
        except (archive_guard.ArchiveMismatch, OSError, ValueError):
            return app.make_response(_unavailable_folder("archive_unrecognized"))
    return response


@app.teardown_request
def _unlock_data_changes(error=None):
    lock = g.pop("archive_lock", None)
    try:
        if lock is not None:
            lock.__exit__(None, None, None)
    finally:
        if g.pop("data_locked", False):
            DATA_LOCK.release()


def _write_json(path: Path, data) -> None:
    # Readers always see the complete old or new file, even during autosave.
    guarded = has_request_context() and "write_scope" in g and path in (CUSTOMERS_FILE, seller_file())
    if guarded:
        _check_editor_folder(path)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                         dir=path.parent, delete=False) as f:
            name = f.name
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        if guarded:
            _check_editor_folder(path)
        os.replace(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


# The original issuer stays at the original paths. Additional issuers have their
# own seller.json and output directory; customers remain shared. Never switch
# global paths when selecting an issuer: concurrent tabs must remain independent.
def issuer_directory(issuer: str) -> Path:
    try:
        return issuer_store.issuer_directory(SELLER_FILE.parent, issuer)
    except issuer_store.IssuerError as exc:
        return abort(400 if exc.code == "invalid_issuer" else 404)


def _issuer_deleted(path: Path) -> bool:
    try:
        seller = json.loads(path.read_text(encoding="utf-8"))
        return isinstance(seller, dict) and seller.get("_deleted") is True
    except (OSError, ValueError):
        return False


CORRECTION_ENDPOINTS = {
    "index", "generate", "preview", "preview_html", "preview_pdf",
    "customers_autosave", "customers_items_save", "customers_save", "customers_delete",
}
REVISION_LIFETIME = 4 * 60 * 60


def _revision_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(cast(str, app.secret_key), salt="invoice-revision")


def _bind_issuer_paths(issuer: str) -> None:
    directory = issuer_directory(issuer)
    g.issuer_id = issuer
    g.issuer_seller_file = SELLER_FILE if issuer == "default" else directory / "seller.json"
    g.issuer_output_dir = OUTPUT_DIR if issuer == "default" else directory / "output"


_RECOVERY_PREFIX = "recover."


def _review_pending_export(manifest: dict, record: dict, profile: dict) -> None:
    """Approve this existing receipt only, never the invoice in the open form."""
    ui = translate(get_ui_lang(request))
    confirm_change(
        ui["recover_title"].format(number=manifest["number"]),
        ui["recover_question"].format(name=record["buyer"].get("name", "")),
        [g.output_scope, manifest, profile], "resume_export", change_details(record["seller"], profile),
        prefix=_RECOVERY_PREFIX,
    )


def _recover_before_write() -> None:
    if request.endpoint != "generate":
        restoring = request.endpoint == "issuer_restore" and _issuer_deleted(seller_file())
        archive_recovery.before_write(output_dir(), seller_file(), current_issuer(),
                                      restoring=load_seller() if restoring else None)
        return
    # A replay after another window completed recovery must never submit the
    # unrelated draft, even if the original journal has disappeared.
    token = request.headers.get("X-Change-Confirmation") or request.form.get("_change_confirmation", "")
    g.recovery_only = "_review_pending" in request.form or token.startswith(_RECOVERY_PREFIX)
    if g.recovery_only and not archive_recovery.pending_review(output_dir(), load_seller()):
        g.recovery_gone = True
        return
    g.recovered_number = archive_recovery.before_export(
        output_dir(), seller_file(), current_issuer(), expected_output_scope=g.output_scope,
        confirm=_review_pending_export,
    )
    if g.recovered_number:
        g.pop("archive_snapshot", None)


@app.before_request
def _select_issuer():
    if request.endpoint in APP_LOCAL_ENDPOINTS or request.endpoint in {"change_confirmation_cancel", "archive_accept", "update_backup"}:
        return
    preview = request.endpoint in {"preview_html", "preview_pdf", "preview", "design_preview"}
    if preview or request.endpoint == "design_state":
        # Preview requests need no process lock, but must honor a changed selection.
        if error := _selection_error():
            return _config_recovery(changed=error == "data_dir_changed")
    if preview:
        # Older clients submit nine multipart fields per item. Keep the higher
        # form limit confined to previews.
        request.max_form_parts = 5000
        # A stale tab must not preview its draft with another folder's issuer.
        # Standalone previews (including the packaged self-test) have no editor.
        if "data_scope" in request.form and request.form["data_scope"] != issuer_scope():
            return _stale_editor()
    values = request.args.getlist("issuer") + request.form.getlist("issuer")
    if len(set(values)) > 1:
        abort(400)
    if values:
        issuer = values[0]
    else:
        profiles = issuer_profiles()
        if not profiles:
            abort(410)
        issuer = default_issuer(profiles)
    g.archive_all = request.args.get("archive") == "all" and request.endpoint in {"validate", "settings_panel"}
    if issuer == "all":
        # An archive filter is never an identity for invoice creation or changes.
        if request.endpoint not in {"validate", "settings_panel", "export_csv"}:
            abort(400)
        if request.form.get("filename") or request.args.get("file"):
            abort(400)  # A single file always needs its actual issuer.
        g.archive_all = True
        issuer = default_issuer()
    _bind_issuer_paths(issuer)
    if issuer != "default" and "write_scope" in g and request.endpoint in {"settings", "settings_autosave"}:
        # A secondary profile can be replaced without replacing the root.
        g.output_scope = _profile_output_scope()
    if request.endpoint == "index":
        g.output_scope = _profile_output_scope()
    if (request.endpoint == "data_dir_set" and issuer != "default"
            and request.headers.get("X-Requested-With") == "fetch"):
        expected = _profile_output_scope()
        if not expected or request.form.getlist("output_scope") != [expected]:
            return _stale_editor()
    if request.endpoint == "generate" and request.method == "POST":
        # A profile can be replaced independently of the shared data folder.
        # Reject a stale form before even recovering a pending transaction.
        g.output_scope = _profile_output_scope()
        if issuer != "default" and (not g.output_scope or request.form.getlist("output_scope") != [g.output_scope]):
            if _issuer_deleted(seller_file()):
                abort(410)
            # Keep an ordinary draft editable while its archive is offline.
            # Never grant a new identity or turn a revision into a new invoice.
            submitted = request.form.getlist("output_scope")
            if (not g.output_scope and len(submitted) == 1 and submitted[0]
                    and not request.form.get("revision_ticket") and not request.form.get("correction_source")):
                g.output_scope = submitted[0]
                return index(submitted_form=request.form), 409
            return _stale_editor()
    # A cancelled confirmation may need a read-only POST if session storage
    # is unavailable. It must not publish a pending invoice on its way back.
    restoring = request.endpoint == "generate" and "_restore_draft" in request.form
    # Bind the original before asking for review, so cancelling a correction
    # or revision takes the user back to that exact editor. Interrupted
    # replacements and deletions still need recovery before reading the source.
    reviewing = (request.endpoint == "generate" and (output_dir() / ".archive-pending").is_dir()
                 and pending_invoice_number(output_dir()) is not None)
    if reviewing:
        if response := _bind_invoice_context(issuer):
            return response
    if (g.get("data_locked") and request.method == "POST"
            and request.endpoint not in ARCHIVE_READ_ENDPOINTS and not restoring):
        try:
            _recover_before_write()
        except (OSError, ValueError) as exc:
            raise ArchiveError("archive_io", str(exc)) from exc
    elif request.endpoint in {"index", "validate", "settings_panel"} and (output_dir() / ".archive-pending").is_dir():
        try:
            with DATA_LOCK, data_lock(SELLER_FILE.parent):
                recover_interrupted_deletion(output_dir(), expected_issuer=current_issuer())
        except (OSError, ArchiveError):
            flash(translate(get_ui_lang(request))["archive_delete_failed"], "err")
    _guard_archive_action()
    if not reviewing:
        return _bind_invoice_context(issuer)


def _bind_invoice_context(issuer: str):
    # Retired issuers allow archive access and adjustments to an archived original,
    # but no regular invoices or late writes from an old master-data form.
    archive_endpoints = {
        "validate", "settings_panel", "settings_depinfo", "view", "archive_preview",
        "download", "download_zip", "reveal", "export_csv",
        "data_dir_set", "data_dir_browse", "whats_new_seen", "issuer_restore",
        "archive_versions", "archive_version_file", "archive_version_reveal",
    }
    retired = _issuer_deleted(g.issuer_seller_file)
    # Only current-invoice designer previews use the active form context.
    # Samples use today's issuer details and their own invoice data.
    # Keep designer URLs context-free so switching issuers cannot carry a grant
    # in the query string; the form supplies it when it is actually needed.
    moving_editor = request.endpoint == "data_dir_set" and request.headers.get("X-Requested-With") == "fetch"
    invoice_context = moving_editor or request.endpoint in CORRECTION_ENDPOINTS or (
        request.endpoint == "design_preview" and request.form.get("design_sample") not in {"short", "long"}
    )
    source = request.form.get("correction_source", request.args.get("correction_source", ""))
    if (retired and request.endpoint not in archive_endpoints
            or source and invoice_context):
        kind = request.form.get("doc_type", request.args.get("doc_type"))
        original = correction_original(source) if source else None
        if original is None and (moving_editor or request.endpoint == "generate") and request.form.get("correction_revision"):
            raise ArchiveError("revision_conflict", "The correction source is no longer available.")
        if not invoice_context or kind not in REFERENCE_TYPES or original is None:
            abort(410)
        g.correction_source = source
        g.correction_kind = kind
        g.correction_original = original
        # Also validate previews and autosaves carrying a correction context.
        revision = _correction_revision()
        if kind == "381" and invoice_documents.is_cancellation(original):
            return Response(translate(get_ui_lang(request))["cancel_cancellation"], status=422, mimetype="text/plain")
        if moving_editor and request.form.getlist("correction_revision") != [revision]:
            raise ArchiveError("revision_conflict", "Cannot move a stale correction.")
    ticket = request.form.get("revision_ticket", request.args.get("revision_ticket", ""))
    if ticket and invoice_context:
        try:
            grant, issued = _revision_serializer().loads(ticket, max_age=REVISION_LIFETIME, return_timestamp=True)
            # Signing for a verified destination must never restart the four-hour clock.
            expires = grant.setdefault("expires", int(issued.timestamp()) + REVISION_LIFETIME)
            if (retired or source or grant["issuer"] != issuer or grant["scope"] != issuer_scope()
                    or grant["owner"] != session.get("change_confirmation_owner") or int(time.time()) > expires):
                raise ArchiveError("revision_conflict", "The revision session is no longer current.")
            original = invoice_revisions.source_for_grant(output_dir(), grant)
        except (BadSignature, KeyError, TypeError, AttributeError, OSError, ValueError) as exc:
            raise ArchiveError("revision_conflict", "The revision session is no longer current.") from exc
        g.revision_ticket, g.revision_grant, g.revision_original = ticket, grant, original


def current_issuer() -> str:
    return g.get("issuer_id", "default") if has_request_context() else "default"


def seller_file() -> Path:
    return g.get("issuer_seller_file", SELLER_FILE) if has_request_context() else SELLER_FILE


def output_dir() -> Path:
    return g.get("issuer_output_dir", OUTPUT_DIR) if has_request_context() else OUTPUT_DIR


def issuer_output_dir(issuer: str) -> Path:
    directory = issuer_directory(issuer)  # Validate identity and reject linked folders.
    return OUTPUT_DIR if issuer == "default" else directory / "output"


def issuer_scope() -> str:
    """Stable namespace for browser drafts belonging to this data directory."""
    if has_request_context() and "editor_scope" in g:
        return g.editor_scope
    return issuer_store.issuer_scope(SELLER_FILE.parent)


def _archive_snapshot() -> archive_management.ArchiveSnapshot:
    if "archive_snapshot" not in g:
        g.archive_snapshot = archive_management.ArchiveSnapshot()
    return g.archive_snapshot


def _archive_action(document: Path, issuer: str, scope: str) -> dict[str, str]:
    revision = _archive_snapshot().revision(document, issuer)
    return {"issuer": issuer, "scope": scope, "archive_revision": revision}


def _guard_archive_action() -> None:
    """Resolve links from an archive snapshot only while that same invoice is current."""
    revision = request.args.get("archive_revision")
    if revision is None:
        return  # Direct routes without a displayed row retain their existing checks.
    if request.endpoint in {"index", "data_dir_set"}:
        filename = request.args.get("correction_source") or request.args.get("from")
    elif request.endpoint == "export_csv":
        filename = request.args.get("file")
    elif request.endpoint in ARCHIVE_READ_ENDPOINTS:
        filename = (request.view_args or {}).get("filename")
    elif request.method == "POST" and request.endpoint in {"archive_delete", "archive_revise", "settings_panel", "validate"}:
        filename = request.form.get("filename")
    else:
        return
    if (revision and request.args.get("scope") == issuer_scope() and filename and "\0" not in filename
            and Path(filename).name == filename and Path(filename).suffix.lower() in {".pdf", ".xml"}
            and revision == archive_row_revision(output_dir() / filename, current_issuer())):
        return
    ui = translate(get_ui_lang(request))
    message = ui["archive_changed"]
    if request.headers.get("X-Requested-With") == "fetch" or request.endpoint in {"reveal", "archive_version_reveal"}:
        abort(app.make_response(({"ok": False, "message": message}, 409)))
    abort(app.make_response((render_template("revision_error.html", title=ui["archive"], message=message), 409)))


@app.url_defaults
def _issuer_urls(endpoint, values):
    if endpoint != "static":
        # The legacy profile also needs an explicit ID once the startup default
        # can point elsewhere. Otherwise its archive links change issuer.
        values.setdefault("issuer", current_issuer())
        if (endpoint in CORRECTION_ENDPOINTS and has_request_context()
                and g.get("correction_source") and values["issuer"] == current_issuer()):
            values.setdefault("correction_source", g.correction_source)
            values.setdefault("doc_type", g.correction_kind)
        if (endpoint in CORRECTION_ENDPOINTS and has_request_context()
                and g.get("revision_ticket") and values["issuer"] == current_issuer()):
            values.setdefault("revision_ticket", g.revision_ticket)


def issuer_label(seller: dict) -> str:
    return seller.get("profile_label") or seller.get("name") or translate(get_ui_lang(request))["issuer_default"]


def issuer_profiles(*, include_deleted: bool = False) -> list[dict]:
    ui = translate(get_ui_lang(request))
    profiles = issuer_store.issuer_profiles(SELLER_FILE.parent)
    return [{**p, "label": p["label"] or ui["issuer_default" if p["available"] or (p["id"] == "default" and not SELLER_FILE.exists())
                                            else "issuer_unavailable"]}
            for p in profiles if include_deleted or not p["deleted"]]


def default_issuer(profiles: list[dict] | None = None) -> str:
    return issuer_store.default_issuer(SELLER_FILE.parent, issuer_profiles() if profiles is None else profiles)


@app.context_processor
def _issuer_context():
    if not g.get("issuer_id"):
        return {}
    seller = g.get("receipt_seller")
    if seller is None:
        seller = invoice_seller()
    return {"issuer_id": current_issuer(), "issuer_name": issuer_label(seller),
            "issuer_deleted": seller.get("_deleted") is True,
            "correction_source": g.get("correction_source", ""),
            "revision_ticket": g.get("revision_ticket", ""),
            "revision_mode": bool(g.get("revision_ticket"))}


def _create_issuer(seller: dict) -> str:
    issuer = secrets.token_hex(16)
    root = SELLER_FILE.parent / "issuers"
    if root.is_symlink():
        abort(400)
    directory = root / issuer
    output = directory / "output"
    created = []
    try:
        for folder in (directory, output):
            folder.mkdir(parents=folder == directory)
            created.append((folder, folder.lstat()))
        _write_json(directory / "seller.json", seller)
    except OSError:
        # A failed first write must not leave a phantom issuer in the CSV
        # inventory. Only remove our own empty directories, never synced data.
        try:
            if (created and not root.is_symlink()
                    and all(not p.is_symlink() and os.path.samestat(info, p.lstat()) for p, info in created)
                    and set(directory.iterdir()) <= {output}):
                for folder, _ in reversed(created):
                    folder.rmdir()
        except OSError:
            pass
        raise
    return issuer


@app.route("/issuers/create", methods=["POST"])
def issuer_create():
    label = request.form.get("profile_label", "").strip()
    if not label or len(label) > 100:
        abort(400)
    issuer = _create_issuer({"country": "DE", "profile_label": label})
    return redirect(url_for("index", issuer=issuer))


@app.route("/issuers/default", methods=["POST"])
def issuer_set_default():
    if request.form.get("issuer") != current_issuer():
        abort(400)
    try:
        _write_json(SELLER_FILE.parent / "issuer_preferences.json", {"default_issuer": current_issuer()})
    except OSError:
        logger.warning("Could not save default issuer", exc_info=True)
        return {"ok": False}, 503
    return {"ok": True}


@app.route("/issuers/delete", methods=["POST"])
def issuer_delete():
    if request.form.get("issuer") != current_issuer() or request.form.get("confirm") != "delete":
        abort(400)
    t = translate(get_ui_lang(request))
    seller = load_seller()
    profiles = issuer_profiles()
    confirm_change(t["issuer_delete_title"], t["issuer_delete_text"],
                   [seller, profiles], {"retire": current_issuer()},
                   [{"label": t["issuer"], "before": issuer_label(seller), "after": t["issuer_archived"]}])
    try:
        remaining = [p for p in profiles if p["id"] != current_issuer()]
        # Use a fresh identity even when deleting the final profile. Old tabs
        # must not be able to autosave into the new, empty issuer.
        next_issuer = default_issuer(remaining) if remaining else _create_issuer({"country": "DE"})
        # Retire the identity without losing details needed for later corrections.
        _write_json(seller_file(), dict(seller, _deleted=True, profile_label=issuer_label(seller)))
    except OSError:
        logger.warning("Could not delete issuer", exc_info=True)
        return {"ok": False, "message": t["action_failed"]}, 503
    flash(t["issuer_deleted"], "ok")
    return {"ok": True, "next_url": url_for("index", issuer=next_issuer, edit_issuer="1")}


@app.route("/issuers/restore", methods=["POST"])
def issuer_restore():
    if request.form.get("issuer") != current_issuer() or request.form.get("confirm") != "restore":
        abort(400)
    seller = load_seller()
    if seller.get("_deleted") is True:
        try:
            if not seller.get("name"):
                # Early prototypes retained only a label. Recover the latest
                # available snapshot without touching the original invoices.
                originals = sorted(invoice_archive.archive_documents(output_dir()), key=lambda p: p.stat().st_mtime, reverse=True)
                for pdf in originals:
                    original = correction_original(pdf.name)
                    if original:
                        seller = {**original["seller"], **seller}
                        break
            # Reinstating an old default must not change the current startup choice.
            _write_json(SELLER_FILE.parent / "issuer_preferences.json", {"default_issuer": default_issuer()})
            seller.pop("_deleted", None)
            # Tabs opened before deletion must still reload before saving edits.
            seller["_revision"] = secrets.token_hex(16)
            save_seller(seller)
        except OSError:
            logger.warning("Could not restore issuer", exc_info=True)
            abort(503, description=translate(get_ui_lang(request))["action_failed"])
    flash(translate(get_ui_lang(request))["issuer_restored"], "ok")
    return redirect(url_for("index", edit_issuer="1"))


@app.template_global()
def desktop_theme() -> str | None:
    """The native webview uses a different local origin on each launch."""
    try:
        data = json.loads((BASE / "appearance.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    theme = data.get("theme") if isinstance(data, dict) else None
    return theme if theme in ("light", "dark") else None


# Each document starts its own sequence. Keep only recent documents in this
# desktop process, never store identifiers in the user's preferences.
_theme_lock = threading.Lock()
_theme_pages = count(1)
_theme_sequences: collections.OrderedDict[int, int] = collections.OrderedDict()


@app.template_global()
def desktop_theme_page() -> int:
    return next(_theme_pages)


@app.post("/settings/theme")
@app_updates.pending_preference()
def save_theme():
    if not app.config.get("DESKTOP"):
        abort(404)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get("theme") not in ("light", "dark"):
        abort(400)
    page, sequence = data.get("page"), data.get("sequence")
    if "page" in data or "sequence" in data:
        if not all(type(value) is int and 1 <= value < 2**53 for value in (page, sequence)):
            abort(400)
    with _theme_lock:
        if page is not None:
            if sequence <= _theme_sequences.get(page, 0):
                return {"ok": True}
            _theme_sequences[page] = sequence
            _theme_sequences.move_to_end(page)
            if len(_theme_sequences) > 32:
                _theme_sequences.popitem(last=False)
        try:
            BASE.mkdir(parents=True, exist_ok=True)
            _write_json(BASE / "appearance.json", {"theme": data["theme"]})
        except OSError:
            return {"ok": False}, 503
    return {"ok": True}


@app.template_global()
def asset_version(filename: str) -> str:
    """Cache-Busting-Token aus der mtime der Static-Datei – automatisch, ohne
    manuelles Hochzählen von ?v=. Ändert sich die Datei, ändert sich das Token."""
    try:
        return str(int((RESOURCE_BASE / "static" / filename).stat().st_mtime))
    except OSError:
        return "0"


@app.context_processor
def inject_i18n():
    lang = get_ui_lang(request)
    countries = sorted(COUNTRIES, key=lambda c: text_sort_key(loc(c[1], lang)))
    return {
        "t": {**translate(lang), **({"reveal_finder": "Im Explorer zeigen" if lang == "de" else "Show in Explorer"}
                                   if sys.platform == "win32" else {})},
        "lang": lang,
        "languages": LANGUAGES,
        "loc": loc,
        "countries": countries,
        "is_desktop": bool(app.config.get("DESKTOP")),
        "whats_new": whats_new_context(lang),
    }


def whats_new_context(lang: str) -> dict | None:
    if not ANNOUNCEMENT or not ANNOUNCEMENT["items"]:
        return None
    config = _load_app_config()
    if config is None:
        return None
    seen = config.get("seen_announcements", [])
    return {
        "id": ANNOUNCEMENT["id"],
        "version": APP_VERSION,
        "auto_open": ANNOUNCEMENT.get("auto_open") is True,
        "seen": ANNOUNCEMENT["id"] in seen,
        "items": [{"icon": item["icon"], "title": loc(item["title"], lang),
                   "text": loc(item["text"], lang)} for item in ANNOUNCEMENT["items"]],
    }


@app.route("/whats-new/seen", methods=["POST"])
def whats_new_seen():
    data = request.get_json(silent=True)
    if not ANNOUNCEMENT or not ANNOUNCEMENT["items"]:
        return abort(404)
    if not isinstance(data, dict) or data.get("id") != ANNOUNCEMENT["id"]:
        return abort(400)
    announcement_id = ANNOUNCEMENT["id"]

    def acknowledge(config: dict) -> None:
        seen = config.get("seen_announcements", [])
        if announcement_id not in seen:
            config["seen_announcements"] = [*seen, announcement_id]

    if _update_app_config(acknowledge) is None:
        return _config_recovery()
    return {"ok": True}


@app.route("/setlang/<code>")
def setlang(code):
    target = request.args.get("next", "")
    parsed = urlparse(target)
    # A form returned after a rejected POST must go back to a GET-capable URL.
    # Accept only this app's invoice form, never an external redirect target.
    if parsed.scheme or parsed.netloc or parsed.path != "/":
        target = request.referrer or url_for("index")
    resp = redirect(target)
    if code in LANGUAGES:
        resp.set_cookie("lang", code, max_age=60 * 60 * 24 * 365)
    return resp


# --- Persistenz ------------------------------------------------------------
class MasterDataError(Exception):
    """Stop data-dependent edits until the unreadable file has been restored."""

    def __init__(self, path: Path):
        super().__init__(path.name)
        self.path = path


@app.errorhandler(MasterDataError)
def master_data_error(error):
    lang = get_ui_lang(request)
    ui = translate(lang)
    if request.headers.get("X-Requested-With") == "fetch" or request.is_json:
        return {"ok": False, "message": f"{ui['data_unreadable']} ({error.path.name})"}, 409
    # The normal template context itself reads the damaged issuer.
    page = app.jinja_env.get_template("data_recovery.html")
    return page.render(t=ui, lang=lang, path=error.path, retry=url_for("index")), 409


def _read_master(path: Path, missing):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return missing
    except (ValueError, OSError) as exc:
        raise MasterDataError(path) from exc


def load_seller() -> dict:
    seller = _read_master(seller_file(), {"country": "DE"})
    if not valid_seller(seller):
        raise MasterDataError(seller_file())
    return seller


def save_seller(data: dict) -> None:
    _write_json(seller_file(), data)


class IncompleteAccount(ValueError):
    """An additional payment account has details but no active identifier."""


def save_seller_form() -> tuple[dict, int]:
    """Compare and write under DATA_LOCK; an old tab must never overwrite newer data."""
    seller = load_seller()
    expected = request.form.get("seller_revision")
    current_revision = seller_revision(seller)
    try:
        updated = apply_seller_form(dict(seller), request.form)
    except IncompleteAccount:
        return {"ok": False, "message": translate(get_ui_lang(request))["acct_incomplete"]}, 422
    updated_revision = seller_revision(updated)
    if not expected or (expected != current_revision and updated_revision != current_revision):
        return {"ok": False, "message": translate(get_ui_lang(request))["master_conflict"]}, 409
    if not valid_seller_email(updated.get("email", "")):
        return {"ok": False, "message": translate(get_ui_lang(request))["input_seller_email_invalid"]}, 422
    # A repeated identical save is harmless, including normalization of old files.
    if updated_revision != current_revision:
        existing_details = any(seller.get(key) for key in (*SELLER_FIELDS, "logo", "accounts")
                               if key not in {"profile_label", "country", "bank_kind"})
        if existing_details:
            details = change_details(seller, updated)
            if details:
                ui = translate(get_ui_lang(request))
                confirm_change(f'{ui["master"]}: {issuer_label(seller)}', ui["change_master_warning"],
                               seller, updated, details)
        save_seller(updated)
    return {"ok": True, "revision": updated_revision,
            "message": translate(get_ui_lang(request))["master_saved"]}, 200


def apply_seller_form(seller: dict, form) -> dict:
    for field in SELLER_FIELDS:
        if field in form:
            value = form.get(field, "").strip()
            if field in ("iban", "account_number"):
                value = clean_account_identifier(field, value)
            # Keep the revision of existing issuers stable when no company details are set.
            if field in LEGAL_FIELDS and not value:
                seller.pop(field, None)
            else:
                seller[field] = value
    # Checkbox "Steuernummer ausblenden": aktiv -> show_tax_number = False.
    seller["show_tax_number"] = form.get("hide_tax_number") is None
    # Logo (Briefkopf) als data-URI – nur echte Bild-URIs akzeptieren, Größe deckeln
    # (~1,5 MB data-URI), damit seller.json nicht unbegrenzt wächst.
    if "logo" in form:
        logo = form.get("logo", "").strip()
        seller["logo"] = logo if logo.startswith("data:image/") and len(logo) <= 1_500_000 else ""
    # Weitere Bankkonten (optional). Das Hauptkonto bleibt in den flachen Feldern
    # (iban/bic/...); zusätzliche Konten landen in seller["accounts"]. Nur anfassen,
    # wenn das Formular die Sektion wirklich enthält -> Teil-Posts wischen nichts weg.
    if form.get("has_accounts_section"):
        columns = {name: form.getlist("acct_" + name) for name in ("kind", *issuer_store.ACCOUNT_FIELDS)}
        count = max(map(len, columns.values()))
        # Older forms omit entire columns. A short column could silently
        # attach an identifier to the wrong bank or holder.
        if any(values and len(values) != count for values in columns.values()):
            raise IncompleteAccount
        extras = []
        for i in range(count):
            row = {name: values[i].strip() if values else "" for name, values in columns.items()}
            kind = row.pop("kind") or "iban"
            for field in ("iban", "account_number"):
                row[field] = clean_account_identifier(field, row[field])
            if not any(row.values()):
                continue
            fields = ("account_number", "routing", "swift") if kind == "intl" else ("iban", "bic")
            if kind not in ("iban", "intl") or not row[fields[0]]:
                raise IncompleteAccount
            extras.append({"kind": kind, **{name: row[name] for name in ("account_name", "bank_name", *fields)}})
        seller["accounts"] = extras
    return seller


def load_customers() -> list[dict]:
    customers = _read_master(CUSTOMERS_FILE, [])
    if not isinstance(customers, list) or not all(
            isinstance(c, dict) and isinstance(c.get("name"), str) for c in customers):
        raise MasterDataError(CUSTOMERS_FILE)
    return customers


def previous_customer_name(form) -> str:
    """The selected customer's identity survives errors, confirmation and navigation."""
    return form.get("_customer_identity", form.get("prev_name", "")).strip()


def _customer_revision(record: dict) -> str:
    return hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()


def _editor_customers() -> list[dict]:
    """Disambiguate legacy names in the editor without changing the saved format."""
    customers = load_customers()
    counts = Counter(c["name"].strip().lower() for c in customers)
    for customer in customers:
        if counts[customer["name"].strip().lower()] > 1:
            customer["_selection"] = _customer_revision(customer)
        else:
            customer.pop("_selection", None)
    return customers


def _saved_selection() -> dict:
    if "selected_customer" not in g:
        return {}
    return {"selection": _customer_revision(g.selected_customer)}


def confirm_customer_changes(customers: list[dict], before: list[dict] | None = None) -> None:
    if has_request_context():
        if before is None:
            before = load_customers()
        details = []
        removed = False
        # Updates keep list order, including renames. Deletion removes just
        # the selected record, so compare only that record against an empty row.
        if request.endpoint == "customers_delete":
            name = request.form.get("buyer_name", "").strip()
            selected = _customer_target(before, name, "")
            if selected is None or [old for old in before if old is not selected] != customers:
                raise CustomerSelectionMissing
            before_rows = [selected]
            after_rows: list[dict] = [{}]
        else:
            before_rows = before
            after_rows = customers[:len(before)]
            if len(before_rows) != len(after_rows):
                raise CustomerSelectionMissing
        for old, new in zip(before_rows, after_rows, strict=True):
            removed = removed or not new
            for detail in change_details(old, new):
                detail["label"] = f'{old.get("name", "")} · {detail["label"]}'
                details.append(detail)
        if details:
            ui = translate(get_ui_lang(request))
            title = ui["customer"]
            message = ui["change_customer_delete" if removed else "change_customer_warning"]
            if request.endpoint == "customers_delete":
                title = ui["confirm_cust_delete_title"]
                name = request.form.get("buyer_name", "").strip()
                message = ui["confirm_cust_delete_text"].replace("{name}", name)
            confirm_change(title, message, before, customers, details)


class CustomerWriteError(Exception):
    """The editor could not publish the updated customer list."""


@app.errorhandler(CustomerWriteError)
def customer_write_error(error):
    message = translate(get_ui_lang(request))["customer_write_failed"]
    if (request.endpoint in {"customers_autosave", "customers_items_save"}
            or request.headers.get("X-Requested-With") == "fetch"):
        return {"ok": False, "message": message}, 503
    flash(message, "err")
    return index(submitted_form=request.form), 503


def save_customers(customers: list[dict]) -> None:
    confirm_customer_changes(customers)
    try:
        _write_json(CUSTOMERS_FILE, customers)
    except (EditorFolderChanged, issuer_store.ScopeUnavailable):
        raise
    except OSError as exc:
        raise CustomerWriteError from exc


class CustomerNameConflict(Exception):
    """The selected customer cannot take another saved customer's name."""

    message_key = "customer_name_conflict"


class CustomerRenameRequired(CustomerNameConflict):
    """Saving items cannot also rename the selected customer."""

    message_key = "customer_rename_required"


class CustomerSelectionMissing(CustomerNameConflict):
    """Another editor deleted or renamed the selected customer."""

    message_key = "customer_selection_missing"


class CustomerSelectionAmbiguous(CustomerNameConflict):
    message_key = "customer_selection_ambiguous"


@app.errorhandler(CustomerNameConflict)
def customer_name_conflict(error):
    message = translate(get_ui_lang(request))[error.message_key]
    errors = [{"field": "buyer_name", "index": 0, "message": message}]
    if (request.endpoint in {"customers_autosave", "customers_items_save"}
            or request.headers.get("X-Requested-With") == "fetch"):
        return {"ok": False, "message": message, "form_errors": errors}, 409
    flash(message, "err")
    return index(submitted_form=request.form, form_errors=errors), 409


def _customer_target(customers: list[dict], name: str, previous_name: str) -> dict | None:
    # A missing selection is never permission to create or switch customers.
    key = (previous_name or name).lower()
    matches = [c for c in customers if c["name"].strip().lower() == key]
    revision = request.form.get("_customer_revision") if has_request_context() else None
    target: dict | None
    if revision or len(matches) > 1:
        selected = [c for c in matches if _customer_revision(c) == revision]
        if len(selected) != 1:
            raise CustomerSelectionAmbiguous
        # Return the updated revision after an in-place edit to a duplicate.
        target = selected[0]
        if key == name.lower() and len(matches) > 1:
            g.selected_customer = target
    else:
        target = matches[0] if matches else None
    if previous_name:
        if target is None:
            raise CustomerSelectionMissing
        if key != name.lower() and any(c["name"].strip().lower() == name.lower() for c in customers):
            raise CustomerNameConflict
    return target


def prepare_customer_update(buyer: dict, previous_name: str = "", *, existing: list[dict] | None = None) -> list[dict]:
    """Kunden anhand des Namens anlegen oder aktualisieren."""
    customers = load_customers() if existing is None else [dict(c) for c in existing]
    if not buyer.get("name"):
        return customers
    target = _customer_target(customers, buyer["name"], previous_name)
    if target is None:
        customers.append(buyer)
    else:
        target.update(buyer)
    return customers


def _check_editor_folder(path: Path | None = None) -> None:
    """Check the editor's original folder again before publishing master data."""
    if not has_request_context() or "write_scope" not in g:
        return
    try:
        if issuer_store.issuer_scope(CUSTOMERS_FILE.parent) != g.write_scope:
            raise EditorFolderChanged("Data folder changed during save")
        if path == seller_file() and current_issuer() != "default" and "output_scope" in g:
            if not g.output_scope or _profile_output_scope() != g.output_scope:
                raise EditorFolderChanged("Issuer folder changed during save")
    except issuer_store.ScopeUnavailable as exc:
        raise EditorFolderChanged("Data folder unavailable during save") from exc


def _save_reviewed_customer(buyer: dict, previous: str, before: list[dict]) -> bool:
    """Reapply only the approved edit to the latest file, preserving unrelated sync changes."""
    _check_editor_folder()
    latest = load_customers()
    names = {previous.lower(), buyer["name"].lower()} - {""}

    def affected(records):
        return [c for c in records if c["name"].strip().lower() in names]

    if affected(before) != affected(latest):
        return False
    updated = prepare_customer_update(buyer, previous, existing=latest)
    if updated != latest:
        _write_json(CUSTOMERS_FILE, updated)
    return True


def upsert_customer(buyer: dict, previous_name: str = "") -> None:
    save_customers(prepare_customer_update(buyer, previous_name))


def save_customer_items(name: str, items: list, buyer: dict, previous_name: str = "") -> list:
    """Positionen beim Kunden (per Name) ablegen; Kunde anlegen, falls neu."""
    customers = load_customers()
    target = _customer_target(customers, name, previous_name)
    if previous_name and previous_name.lower() != name.lower():
        raise CustomerRenameRequired
    if target is None:
        customers.append({**buyer, "items": items})
    else:
        target["items"] = items
    save_customers(customers)
    return items


def buyer_from_form(form) -> dict:
    country = form.get("buyer_country", "").strip().upper() or "DE"
    state = form.get("buyer_state", "").strip().upper()
    return {
        "name": form.get("buyer_name", "").strip(),
        "contact": form.get("buyer_contact", "").strip(),
        "address_line": form.get("buyer_address_line", "").strip(),
        "postcode": form.get("buyer_postcode", "").strip(),
        "city": form.get("buyer_city", "").strip(),
        "state": state if any(code == state for code, _ in BUYER_STATES.get(country, [])) else "",
        "country": country,
        "vat_id": form.get("buyer_vat_id", "").strip(),
        "email": form.get("buyer_email", "").strip(),
        "reference": form.get("buyer_reference", "").strip(),
        # Optionales kundenspezifisches Zahlungsziel (überschreibt den Standard;
        # nur fürs Vorbelegen von "Fällig am" – das Datum selbst bleibt maßgeblich).
        "payment_term_days": form.get("buyer_payment_term_days", "").strip(),
    }


# --- Helfer ----------------------------------------------------------------


def load_draft(src: str | None) -> dict | None:
    """Sidecar-JSON einer archivierten Rechnung laden (für „als Vorlage öffnen")."""
    if not src:
        return None
    if Path(src).name != src or Path(src).suffix.lower() not in {".pdf", ".xml"}:
        return None
    document = output_dir() / src
    path = document.with_suffix(".json")
    issuer = current_issuer()
    revision = archive_row_revision(document, issuer)
    if path.is_symlink() or path.parent.is_symlink():
        raise MasterDataError(path)
    if not path.exists():
        return None
    draft = _read_master(path, None)
    if (not isinstance(draft, dict) or not isinstance(draft.get("invoice", {}), dict)
            or not isinstance(draft.get("buyer", {}), dict) or not isinstance(draft.get("items", []), list)
            or any(not isinstance(item, dict) for item in draft.get("items", []))):
        raise MasterDataError(path)
    # Early versions also stored standalone JSON templates. A receipt, on
    # the other hand, always requires the matching archived document.
    if not belongs_to_issuer(draft, issuer) or is_sync_conflict(document):
        raise ArchiveError("revision_conflict", "This template does not belong to this archive.")
    siblings = {document, document.with_suffix(".pdf"), document.with_suffix(".xml")}
    if "_archive" in draft or any(p.exists() or p.is_symlink() for p in siblings):
        invoice_documents.verified_documents(document, draft, issuer)
    if not revision or revision != archive_row_revision(document, issuer):
        raise ArchiveError("revision_conflict", "The template changed during loading.")
    return draft


def correction_original(source: str, *, issuer: str | None = None) -> dict | None:
    """Load a correction source only from the selected issuer's own archive."""
    if Path(source).name != source or Path(source).suffix.lower() not in {".pdf", ".xml"}:
        return None
    identity = issuer if issuer is not None else current_issuer()
    directory = issuer_output_dir(identity) if issuer is not None else output_dir()
    return archive_management.read_correction(directory / source, identity)


def invoice_seller(seller: dict | None = None) -> dict:
    if has_request_context() and g.get("revision_original"):
        return g.revision_original["seller"]
    if seller is None:
        seller = load_seller()
    if has_request_context() and g.get("correction_original") and not seller.get("name"):
        # Older retired profiles kept only a label. Recover their details from
        # the selected original, while preserving the retired marker and counter.
        return {**g.correction_original["seller"], **seller}
    return seller


def _invoice_identity(form) -> InvoiceIdentity:
    """Use only the archive context verified for this request and issuer."""
    return read_invoice_identity(
        form,
        revision=g.revision_original["invoice"] if g.get("revision_original") else None,
        correction=(g.correction_kind, g.correction_original["invoice"]) if g.get("correction_original") else None,
        sample=request.endpoint == "design_preview" and form.get("design_sample") in {"short", "long"},
    )


def _assigned_design() -> dict:
    return invoice_design.assigned_settings(invoice_design.read(SELLER_FILE.parent), current_issuer())


def _reviewed_design(form, *, exporting: bool) -> dict:
    """Render the checked snapshot. Other issuers' template edits do not affect it."""
    settings = _assigned_design()
    revisions = form.getlist("design_revision")
    # Older forms can only imply the original standard layout, both when
    # previewing and exporting. A reset must not change a legacy preview.
    if not revisions and settings == invoice_design.DEFAULT:
        return settings
    if revisions == [invoice_design.revision(settings)]:
        return settings
    raise invoice_design.DesignError("export_design_conflict" if exporting else "design_conflict", 409)


def _submitted_bank_key(form, seller: dict) -> str:
    original = g.get("revision_original") or g.get("correction_original")
    return submitted_account_key(form.get("bank_account"), seller, original)


def _assemble(form, *, inputs: ValidatedInputs | None = None, design_override=None, seller_override=None,
              exporting: bool = False, visual_preview: bool = False):
    """Formulardaten -> (data-dict, gerendertes HTML, totals-bundle)."""
    # Both export and the embedded-XML preview use validated inputs. Only
    # export restores the form and highlights errors in individual fields.
    if inputs is None:
        items = parse_items(form)
        header, _ = read_invoice_header(form, _invoice_identity(form))
        if header is None:
            return abort(422)
    else:
        if inputs.errors or inputs.header is None:
            raise ValueError("Expected validated invoice inputs")
        items = inputs.items
        header = inputs.header
    seller = invoice_seller() if seller_override is None else seller_override
    inv_lang = form.get("language", "") or get_ui_lang(request)
    inv = {
        **header.invoice_fields(inv_lang),
        "language": inv_lang,
        "note": form.get("note", "").strip() or None,
        "order_reference": form.get("order_reference", "").strip() or None,
        "bank_account": _submitted_bank_key(form, seller),
    }
    # The designer supplies its validated draft, export its checked snapshot.
    # Ordinary previews read the current settings and compare the editor token.
    design = design_override if design_override is not None else _reviewed_design(form, exporting=exporting)
    if design != invoice_design.DEFAULT:
        inv["design"] = design
    buyer = buyer_from_form(form)
    # Only the visual editor may omit a pending payment choice. An empty
    # key would silently use the first account. Keep the placeholder intact.
    bank_pending = visual_preview and inv["bank_account"] == UNRESOLVED_ACCOUNT_KEY
    bank = None if bank_pending else select_account(seller, inv["bank_account"], strict=True)
    if bank:
        inv["bank_account"] = account_key(bank)
    data = {"seller": seller, "buyer": buyer, "invoice": inv, "items": items, "bank": bank}

    try:
        html, (line_total, discount, tax_basis, tax_total, grand_total, treatment) = \
            render_invoice_preview(seller, buyer, inv, items, mode=form.get("_full") or "",
                                   bank_pending=bank_pending)
        prepaid, due_amount = payment_amounts(grand_total, inv["prepaid"])
    except ArithmeticError:
        # Valid individual inputs may exceed the supported range in aggregate.
        if exporting:
            raise
        abort(Response(translate(get_ui_lang(request))["input_number_range"], status=422, mimetype="text/plain"))
    totals = {
        "line_total": line_total,
        "discount": discount,
        "tax_basis": tax_basis,
        "tax_total": tax_total,
        "grand_total": grand_total,
        "prepaid": prepaid,
        "due_amount": due_amount,
        "treatment_label": loc(treatment["label"], get_ui_lang(request)),
    }
    return data, html, totals


app.jinja_env.filters.update(price=price_filter, money=money_filter, datefmt=datefmt_filter, qtyfmt=qtyfmt_filter)


def archive_records(issuer: str | None = None) -> archive_management.ArchiveRows:
    identity = issuer if issuer is not None else current_issuer()
    directory = issuer_output_dir(issuer) if issuer is not None else output_dir()
    return _archive_snapshot().scan([(identity, directory)])[identity]


def used_invoice_numbers() -> list[str]:
    """Reserve pending exports too, even though they are hidden from archive_records."""
    pending = pending_invoice_number(output_dir())
    rows = archive_records()
    numbers = {number for document, data in rows
               if (number := invoice_documents.record_number(data) or legacy_document_number(document))}
    numbers.update(invoice_archive.orphan_numbers(output_dir(), {p.stem for p, _ in rows}))
    if pending:
        numbers.add(pending)
    return sorted(with_history_numbers(output_dir(), numbers))


def archived_invoices() -> list[dict]:
    """References and complete adjustment-editor links for the selected issuer."""
    rows = []
    counts: Counter[str] = Counter()
    scope = issuer_scope()
    for document, data in archive_records():
        number = invoice_documents.record_number(data)
        # A conflicting sidecar cannot release the number reserved by the
        # filename. Count both claims once per document, in filename form
        # (TR-1/02 and Invoice_TR-1_02.pdf), before filtering unusable rows.
        counts.update({safe_name(value) for value in (number, legacy_document_number(document)) if value})
        if (not number or data is None or not belongs_to_issuer(data, current_issuer())
                or data.get("_document_hashes") == {}):
            continue
        issue = data["invoice"].get("issue_date")
        if issue and not isinstance(issue, str):
            continue
        row: dict = {"number": number, "date": issue or ""}
        if invoice_documents.is_cancellation(data):
            row["is_cancellation"] = True
        if invoice_documents.correction_record(data, current_issuer()):
            action = _archive_action(document, current_issuer(), scope)
            row.update({kind: url_for("index", correction_source=document.name, doc_type=kind, revision_ticket=None,
                                      **action)
                        for kind in REFERENCE_TYPES if kind != "381" or not row.get("is_cancellation")})
        rows.append(row)
    # A synced duplicate must never silently select the wrong buyer or amount.
    # The archive still lets the user open a specific document by filename.
    return sorted((row for row in rows if counts[safe_name(row["number"])] == 1),
                  key=lambda row: (row["date"], row["number"]), reverse=True)


def _editor_archive_updates() -> dict:
    """Refresh all archive-dependent choices together after an in-place change."""
    references = archived_invoices()
    try:
        customers = load_customers()
    except (MasterDataError, RecursionError):
        # A committed deletion, recovery or move still succeeded.
        customers = []
    return {"ref_invoices": references, "used_numbers": used_invoice_numbers(),
            "customer_currencies": archive_management.customer_currencies(customers, archive_records(), references)}


DEFAULT_TERM_DAYS = 14  # Standard-Zahlungsziel für neue Kunden (pro Kunde änderbar)


def _correction_snapshot(original: dict, scope: str) -> tuple[str, dict[str, str]]:
    try:
        path = output_dir() / g.correction_source
        contents = invoice_documents.verified_documents(path, original, current_issuer())
        return correction_snapshot(path, original, current_issuer(), scope, contents)
    except (OSError, ValueError) as exc:
        raise ArchiveError("revision_conflict", "Cannot read the correction source.") from exc


def _correction_revision() -> str:
    if not g.get("correction_original"):
        return ""
    if "correction_revision" not in g:
        g.correction_revision, g.correction_files = _correction_snapshot(g.correction_original, issuer_scope())
    return g.correction_revision


@app.route("/")
def index(submitted_form=None, master_conflict=False, form_errors=None, correction_conflict=False,
          validation_errors=None, validation_intro=None, design_error=None):
    profile_scope = g.output_scope if "output_scope" in g else _profile_output_scope()
    seller = invoice_seller()
    archive_ready = profile_scope != "" and data_directory.is_ready(seller_file().parent)
    numbers = used_invoice_numbers() if archive_ready else []
    profiles = issuer_profiles(include_deleted=True)
    today = date.today()
    next_number = suggest_invoice_number(seller, numbers) if archive_ready else ""
    if archive_ready and not next_number:
        flash(translate(get_ui_lang(request))["invalid_number_sequence"], "err")
    defaults: dict[str, str | bool] = {
        "number": next_number,
        "issue_date": today.isoformat(),
        "due_date": (today + timedelta(days=DEFAULT_TERM_DAYS)).isoformat(),
    }
    draft = load_draft(request.args.get("from"))
    # Both the template above and any verified correction in g must still
    # belong to the archive row that was selected before these reads.
    if request.endpoint == "index" and (request.args.get("from") or g.get("correction_original")):
        _guard_archive_action()
    if g.get("correction_original") or g.get("revision_original"):
        identity = _invoice_identity(defaults)
        draft = g.revision_original if identity.is_revision else g.correction_original
        defaults.update({key: value or "" for key, value in identity.invoice_fields().items()})
        defaults["due_date"] = draft["invoice"].get("due_date") or ""
        if identity.is_revision:
            defaults["issue_date"] = draft["invoice"].get("issue_date") or ""
    if draft is not None:
        # Only the editor gets a resolved key. Receipts and correction snapshots
        # must continue to refer to the unmodified archived invoice.
        invoice = dict(draft.get("invoice", {}), bank_account=archived_account_key(draft, seller))
        draft = dict(draft, invoice=invoice)
    submitted = submitted_form.to_dict(flat=False) if submitted_form is not None else None
    if submitted is not None and (g.get("correction_original") or g.get("revision_original")):
        submitted["bank_account"] = [_submitted_bank_key(submitted_form, seller)]
    # Render saved references expanded immediately, including after a rejected
    # export. Submitted values take precedence so removing a reference stays removed.
    defaults["order_reference"] = (submitted_form.get("order_reference", "") if submitted_form is not None
                                   else (draft or {}).get("invoice", {}).get("order_reference")) or ""
    # Keep old template notes visible and editable when starting a fresh invoice.
    # Explicitly cleared/submitted and archived values always take precedence.
    try:
        design = _assigned_design()
        design_revision = invoice_design.revision(design)
        defaults["closing_note"] = design["closing_note"]
    except invoice_design.DesignError as error:
        # Keep the draft editable even with an unreadable template store.
        design_revision = ""
        design_error = error.code
        defaults["closing_note"] = ""
    if submitted_form is not None:
        defaults["closing_note"] = submitted_form.get("closing_note", "")
    elif draft is not None:
        defaults["closing_note"] = draft.get("invoice", {}).get("closing_note") or ""
    # Erststart: noch kein Datenordner gewählt UND keine Stammdaten -> beim ersten
    # Öffnen aktiv nach dem Speicherort fragen (Vorschlag: sichtbarer Dokumente-Ordner
    # statt des versteckten Application-Support-Standards).
    config = _load_app_config()
    if config is None:
        return _config_recovery()
    first_run = not TEST_MODE and "data_dir" not in config and not SELLER_FILE.exists()
    active_profiles = [p for p in profiles if not p["deleted"]]
    customers = _editor_customers()
    references = archived_invoices()
    page = render_template(
        "form.html",
        **_update_settings(),
        seller=seller,
        seller_revision=seller_revision(seller),
        design_revision=design_revision,
        default_design_revision=invoice_design.revision(invoice_design.DEFAULT),
        design_error=design_error,
        correction_revision=_correction_revision(),
        can_cancel=not invoice_documents.is_cancellation(g.get("correction_original")),
        correction_conflict=correction_conflict,
        archive_ready=archive_ready,
        pending_review=(archive_recovery.pending_review(output_dir(), load_seller())
                        if archive_ready and (output_dir() / ".archive-pending").is_dir() else None),
        issuers=active_profiles,
        retired_issuers=[p for p in profiles if p["deleted"]],
        default_issuer_id=default_issuer(active_profiles),
        issuer_scope=issuer_scope(),
        output_scope=profile_scope,
        treatments=TAX_TREATMENTS,
        buyer_states=BUYER_STATES,
        currency_codes=invoice_currencies.CURRENCY_CODES,
        defaults=defaults,
        customers=customers,
        customer_currency_fields=archive_management.CUSTOMER_CURRENCY_FIELDS,
        customer_currencies=(archive_management.customer_currencies(customers, archive_records(), references)
                             if archive_ready and customers and references else []),
        units=UNITS,
        draft=draft,
        submitted_form=submitted,
        master_conflict=master_conflict,
        form_errors=form_errors or [],
        validation_errors=validation_errors,
        validation_intro=validation_intro,
        used_numbers=numbers,
        ref_invoices=references,
        first_run=first_run,
        show_whats_new=not first_run,
        suggested_data_dir=str(Path.home() / "Documents" /
                               ("eRechnung Beta" if sys.platform == "win32" and app.config.get("DESKTOP") else "eRechnung")),
        can_browse=can_browse_folder(app.config),
    )
    if request.endpoint == "index":
        try:
            if (issuer_store.issuer_scope(SELLER_FILE.parent) != g.editor_scope
                    or _profile_output_scope() != profile_scope):
                return _stale_editor()
        except OSError:
            return _unavailable_folder()
    return page


@app.route("/settings", methods=["POST"])
def settings():
    result, status = save_seller_form()
    # Per fetch (JS): kein Redirect/Reload -> Scrollposition bleibt, Toast statt Banner.
    if request.headers.get("X-Requested-With") == "fetch" or status != 200:
        return result, status
    flash(result["message"], "ok")
    return redirect(url_for("index"))


@app.route("/settings/autosave", methods=["POST"])
def settings_autosave():
    """Stammdaten beim Tippen sichern (ohne Redirect/Flash)."""
    result, status = save_seller_form()
    if status != 200:
        return result, status
    return "", 204, {"X-Seller-Revision": result["revision"]}


@app.route("/customers/autosave", methods=["POST"])
def customers_autosave():
    """Kunden beim Tippen sichern. prev_name erlaubt Umbenennen ohne Duplikat."""
    buyer = buyer_from_form(request.form)
    if not buyer["name"]:
        return ("", 204)
    upsert_customer(buyer, previous_customer_name(request.form))
    return {"name": buyer["name"], "customer": buyer, **_saved_selection()}


@app.route("/customers/items/save", methods=["POST"])
def customers_items_save():
    """Aktuelle Rechnungspositionen beim ausgewählten Kunden speichern (AJAX)."""
    name = request.form.get("buyer_name", "").strip()
    ui = translate(get_ui_lang(request))
    if not name:
        return {"ok": False, "error": "no_name", "message": ui["customer_name_missing"]}, 400
    inputs = validate_invoice_inputs(request.form, items_only=True)
    if inputs.errors:
        return {"ok": False, "error": "invalid_items", "message": ui["input_check_fields"],
                "errors": [dict(error, message=ui[error["key"]]) for error in inputs.errors]}, 422
    items = inputs.items
    if not items:
        return {"ok": False, "error": "no_items", "message": ui["need_item"]}, 400
    saved = save_customer_items(name, items, buyer_from_form(request.form), previous_customer_name(request.form))
    return {"ok": True, "name": name, "items": saved, "customers": _editor_customers(), **_saved_selection()}


@app.route("/customers/save", methods=["POST"])
def customers_save():
    buyer = buyer_from_form(request.form)
    ui = translate(get_ui_lang(request))
    is_fetch = request.headers.get("X-Requested-With") == "fetch"
    if not buyer["name"]:
        msg = ui["customer_name_missing"]
        if is_fetch:
            return {"ok": False, "message": msg}
        flash(msg, "err")
        return redirect(url_for("index"))
    upsert_customer(buyer, previous_customer_name(request.form))
    msg = ui["customer_saved"].replace("{name}", buyer["name"])
    # Per fetch (JS): kein Redirect/Reload -> Scrollposition bleibt, Toast statt Banner;
    # aktualisierte Kundenliste mitliefern, damit die Combobox frisch bleibt.
    if is_fetch:
        return {"ok": True, "message": msg, "customers": _editor_customers(), **_saved_selection()}
    flash(msg, "ok")
    return redirect(url_for("index"))


@app.route("/customers/delete", methods=["POST"])
def customers_delete():
    name = request.form.get("buyer_name", "").strip()
    customers = load_customers()
    match = _customer_target(customers, name, "") if name else None
    ui = translate(get_ui_lang(request))
    is_fetch = request.headers.get("X-Requested-With") == "fetch"
    if match:
        customers.remove(match)
        save_customers(customers)
        msg, ok = ui["customer_deleted"].replace("{name}", match["name"]), True
    else:
        msg, ok = ui["customer_not_found"], False
    # Per fetch (JS): kein Reload -> Scrollposition bleibt, Toast; frische Kundenliste mit.
    if is_fetch:
        return {"ok": ok, "message": msg, "customers": _editor_customers()}
    flash(msg, "ok" if ok else "err")
    return redirect(url_for("index"))


def _preview_revision(data: dict) -> str:
    # Both views use the same invoice inputs, including the actual issuer and
    # design. The rendered HTML differs because only the thumbnail uses "mini".
    payload = json.dumps(data, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


@app.route("/preview-html", methods=["POST"])
def preview_html():
    """Live-HTML-Vorschau (gleiches Layout wie das PDF), für das Panel rechts."""
    data, html, _ = _assemble(request.form, visual_preview=request.form.get("_full") == "mini")
    headers = {"X-Preview-Revision": _preview_revision(data)}
    if data["invoice"]["bank_account"] == UNRESOLVED_ACCOUNT_KEY:
        headers["X-Preview-Bank-Pending"] = "1"
    return Response(html, mimetype="text/html", headers=headers)


def _design_issuer():
    seller = load_seller()
    return {"id": current_issuer(), "has_logo": bool(seller.get("logo")),
            "logo": seller.get("logo", ""), "revision": seller_revision(seller)}


def _design_response(state):
    profiles = issuer_profiles(include_deleted=True)
    ui = translate(get_ui_lang(request))
    assigned = state["assignments"].get(current_issuer(), "standard")
    templates = [{"id": identity, "name": ui["design_" + identity.split("-")[0]],
                  "description": ui["design_preset_" + identity.split("-")[0]],
                  "settings": settings, "bundled": True, "used_by": []}
                 for identity, settings in invoice_design.BUNDLED.items()]
    # Offer legacy presets only to their issuer. The 1.5.1 footer switch
    # still needs its exact 1.6.0 target when newer layouts are available.
    if assigned in invoice_design.UPGRADED_PRESETS:
        templates.append({"id": assigned, "name": ui["design_" + assigned.split("-")[0]],
                          "description": ui["design_legacy_footer_hint"],
                          "settings": invoice_design.LEGACY_BUNDLED[assigned], "bundled": True,
                          "successor": invoice_design.UPGRADED_PRESETS[assigned], "used_by": []})
    if assigned in ("clear-v1", "clear-v2"):
        templates.append({"id": "clear-v2", "name": ui["design_clear"] + " · 1.6.0",
                          "description": ui["design_legacy_footer_hint"],
                          "settings": invoice_design.LEGACY_BUNDLED["clear-v2"], "bundled": True, "used_by": []})
    for identity, template in state["templates"].items():
        templates.append({**template, "settings": invoice_design.validate_settings(template["settings"]), "id": identity, "used_by": [
            {"id": profile["id"], "label": profile["label"]} for profile in profiles
            if state["assignments"].get(profile["id"]) == identity
        ]})
    return {"templates": templates, "assigned": assigned,
            "issuer": _design_issuer(),
            "assigned_revision": invoice_design.revision(invoice_design.assigned_settings(state, current_issuer())),
            "revision": invoice_design.revision(state), "scope": issuer_scope()}


@app.errorhandler(invoice_design.DesignError)
def _design_error(error):
    if request.endpoint == "generate":
        return index(submitted_form=request.form, design_error=error.code), error.status
    return {"error": translate(get_ui_lang(request))[error.code]}, error.status


@app.route("/designs")
def design_state():
    response = app.json.response(_design_response(invoice_design.read(SELLER_FILE.parent)))
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/designs/save", methods=["POST"])
def design_save():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise invoice_design.DesignError()
    if payload.get("scope") != issuer_scope():
        raise invoice_design.DesignError("design_conflict", 409)
    state = invoice_design.read(SELLER_FILE.parent)
    updated = invoice_design.changed_state(state, payload, current_issuer())
    try:
        _write_json(SELLER_FILE.parent / invoice_design.FILE_NAME, updated)
    except OSError as exc:
        code = "design_delete_failed" if payload.get("action") == "delete" else "design_save_failed"
        raise invoice_design.DesignError(code, 500) from exc
    result = _design_response(updated)
    # The designer can edit a shared template from a different issuer. Only
    # advance the invoice editor if this operation affected its own design.
    editor = payload.get("editor_issuer")
    if isinstance(editor, str):
        before = invoice_design.assigned_settings(state, editor)
        after = invoice_design.assigned_settings(updated, editor)
        if before != after:
            result["editor_change"] = {"before": invoice_design.revision(before), "after": invoice_design.revision(after)}
    return result


@app.route("/designs/logo", methods=["POST"])
def design_logo_save():
    """Change only the selected issuer's logo, independently of its template."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise invoice_design.DesignError()
    seller = load_seller()
    if payload.get("scope") != issuer_scope() or payload.get("revision") != seller_revision(seller):
        raise invoice_design.DesignError("design_conflict", 409)
    logo = invoice_design.validate_logo(payload.get("logo"))
    if logo != seller.get("logo", ""):
        updated = seller | {"logo": logo}
        ui = translate(get_ui_lang(request))
        confirm_change(ui["design_logo_issuer"], ui["design_logo_change"], seller, updated, change_details(seller, updated))
        try:
            save_seller(updated)
        except OSError as exc:
            raise invoice_design.DesignError("design_logo_save_failed", 500) from exc
    return {"issuer": _design_issuer()}


@app.route("/designs/preview", methods=["POST"])
def design_preview():
    if request.form.get("design_scope") != issuer_scope():
        raise invoice_design.DesignError("design_conflict", 409)
    try:
        settings = invoice_design.validate_settings(json.loads(request.form.get("design", "")))
    except (ValueError, TypeError) as exc:
        raise invoice_design.DesignError() from exc
    form = request.form.copy()
    # Work on a preview copy, including the archived logo when editing a revision.
    seller = invoice_seller().copy()
    logo = invoice_design.preview_logo(form.get("design_logo", "issuer"))
    placeholder = settings["header"] == "split" and logo is None and not seller.get("logo")
    if placeholder:
        seller["logo"] = invoice_design.preview_logo("wide")
    elif logo is not None:
        seller["logo"] = logo
    if form.get("design_sample") in {"short", "long"}:
        english = form.get("language") == "en"
        for key, value in {
            "number": "2026-001", "buyer_name": "Nordlicht Studio · " + ("Example" if english else "Beispiel"),
            "buyer_address_line": "Musterstraße 12", "buyer_postcode": "10115", "buyer_city": "Berlin",
            "buyer_country": "DE", "buyer_contact": "", "buyer_vat_id": "", "buyer_reference": "",
            "doc_type": "380", "ref_number": "", "ref_date": "", "tax_treatment": "de_19",
            "order_reference": "", "service_start": "", "service_end": "",
            "discount": "0", "prepaid": "0", "note": "", "closing_note": "", "currency": "EUR",
        }.items():
            form[key] = value
        if form.get("design_sample_extra") == "1":
            seller["address_line"] = "An der Alten Musterwerkstatt 123–125, Hinterhaus, 3. Obergeschoss"
            for key, value in {
                "buyer_address_line": "Bürgermeister-Friedrich-Wilhelm-Straße 47, Gebäude B, 2. Obergeschoss",
                "buyer_reference": "PROJECT-2026-0042", "order_reference": "ORDER-2026-0187",
                "ref_number": "2026-042", "ref_date": "2026-11-02",
                "service_start": "2026-11-01", "service_end": "2026-11-30",
            }.items():
                form[key] = value
        count = 32 if form.get("design_sample") == "long" else 3
        form.setlist("description", [("Design and implementation" if english else "Konzeption und Gestaltung") + f" · {i + 1}" for i in range(count)])
        for key, value in {"quantity": "2", "unit": "HUR", "unit_price": "95", "item_start": "", "item_end": "", "item_discount": "0"}.items():
            form.setlist(key, [value] * count)
    form["_full"] = "designer"
    _, html, _ = _assemble(form, design_override=settings, seller_override=seller, visual_preview=True)
    if request.form.get("design_pdf") == "1":
        return Response(render_html_pdf(html), mimetype="application/pdf")
    if request.form.get("design_pages") == "1":
        response = Response(render_template('designer_pages.html', preview=designer_preview.paginated_preview(html),
                            settings=settings, logo_placeholder=placeholder,
                            preview_id=secrets.token_urlsafe(12), language=form.get('language', 'de'),
                            t=translate(get_ui_lang(request))), mimetype='text/html')
        response.headers['Cache-Control'] = 'no-store'
        return response
    return html


@app.route("/preview", methods=["POST"])
def preview():
    """Volles ZUGFeRD-PDF (mit eingebettetem XML) inline – wird NICHT archiviert.
    Genutzt vom Build-Selbsttest (desktop.py _selftest), der das eingebettete XML
    extrahiert und validiert; daher kein toter Code."""
    inputs = validate_invoice_inputs(request.form, identity=_invoice_identity(request.form))
    ui = translate(get_ui_lang(request))
    if inputs.errors:
        return Response(ui[inputs.errors[0]["key"]], status=422, mimetype="text/plain")
    if not inputs.items:
        return Response(ui["need_item"], status=400, mimetype="text/plain")
    data, html, _ = _assemble(request.form, inputs=inputs)
    try:
        xml = invoice_generation.invoice_xml(data)
    except invoice_generation.InvalidInvoice:
        return Response(ui["input_xml_invalid"], status=422, mimetype="text/plain")
    pdf = build_pdf(html, xml)
    return Response(
        pdf,
        mimetype="application/pdf",
        headers={"Content-Disposition": 'inline; filename="vorschau.pdf"'},
    )


@app.route("/preview-pdf", methods=["POST"])
def preview_pdf():
    """Visuelle PDF-Vorschau (ohne ZUGFeRD-XML-Einbettung) für die ausgeklappte
    Ansicht – zeigt die echten Seitenumbrüche, deutlich schneller als die volle
    Erzeugung (die Seitenumbrüche sind identisch; nur das XML fehlt). Rendert auch
    ohne Positionen das Template (wie die Mini-Vorschau)."""
    try:
        data, html, _ = _assemble(request.form, visual_preview=True)
        pdf, pages = render_html_pdf_with_pages(html)
    except Exception:
        logger.debug("preview_pdf render failed (meist unvollständige Eingabe)", exc_info=True)
        # Unvollständige/fehlerhafte Eingaben (z. B. beim Tippen) -> kein 500,
        # sondern eine schlichte Meldung; der Client zeigt ohnehin „keine Vorschau".
        msg = translate(get_ui_lang(request))["no_preview"]
        return Response(
            f"<!doctype html><meta charset='utf-8'>"
            f"<body style='font:15px sans-serif;padding:40px;color:#888'>{msg}</body>",
            status=400,
            mimetype="text/html",
        )
    return Response(
        pdf,
        mimetype="application/pdf",
        headers={
            "Content-Disposition": 'inline; filename="vorschau.pdf"',
            "X-Preview-Revision": _preview_revision(data),
            "X-Preview-Pages": str(pages),
        },
    )


@app.errorhandler(BankSelectionError)
def bank_selection_error(error):
    key = "bank_duplicate" if isinstance(error, DuplicateBankAccount) else "bank_choose_again"
    message = translate(get_ui_lang(request))[key]
    if request.endpoint == "generate":
        flash(message, "err")
        return index(submitted_form=request.form), 422
    return {"ok": False, "message": message}, 422


_PROFILE_NAMES = {"en16931": "ZUGFeRD (EN 16931)", "xrechnung": "XRechnung"}


def _xml_messages(checked: document_validation.DocumentValidation) -> list[str]:
    if checked.missing_xml:
        return [translate(get_ui_lang(request))["validation_missing_xml"]]
    return list(checked.xsd_messages)


def _failed_export(checked: document_validation.DocumentValidation, *, archived_file: str | None = None):
    # Keep the draft and diagnostics together. Large validator reports do
    # not belong in the session cookie or a transient notification.
    lang = get_ui_lang(request)
    ui = translate(lang)
    messages = _xml_messages(checked)
    if checked.profile_mismatch and checked.expected_profile is not None:
        key = "validation_profile_mismatch" if archived_file else "export_profile_mismatch"
        messages.append(ui[key].format(profile=_PROFILE_NAMES[checked.expected_profile]))
    sch = checked.sch or {}
    rules = sch.get("errors", [])
    messages.extend(localize_rule(msg, lang) for msg in rules)
    if sch.get("error"):
        messages.append(sch["error"])
    elif checked.sch and not sch.get("available"):
        messages.append(ui["val_sch_unavailable"])
    field_errors = []
    if not archived_file and any("BR-CL-04" in msg for msg in rules):
        field_errors.append({"field": "currency", "index": 0, "message": ui["input_currency_invalid"]})
    intro = ui["archive_retry_failed"].format(filename=archived_file) if archived_file else None
    return index(submitted_form=request.form, form_errors=field_errors, validation_intro=intro,
                 validation_errors=messages or [ui["input_xml_invalid"]]), 422


def _invalid_invoice(error: invoice_generation.InvalidInvoice):
    ui = translate(get_ui_lang(request))
    message = ui[error.key]
    errors = []
    if error.missing:
        fields = {"xr_seller_phone": "phone", "xr_seller_email": "email",
                  "xr_buyer_email": "buyer_email", "xr_buyer_ref": "buyer_reference"}
        message += " " + ", ".join(ui[k] for k in error.missing)
        errors = [{"field": fields[k], "index": 0, "message": ui["input_required"], "profile": "xrechnung"}
                  for k in error.missing]
    elif error.field:
        errors = [{"field": error.field, "index": 0, "message": message}]
    flash(message, "err")
    return index(submitted_form=request.form, form_errors=errors), 422


@dataclasses.dataclass(frozen=True)
class _CustomerReview:
    previous: str
    before: list[dict]
    reuse_only: bool = False


def _review_export_customer(buyer: dict) -> _CustomerReview:
    """Review implicit customer changes before publishing any invoice files."""
    previous = previous_customer_name(request.form)
    before = load_customers()
    try:
        customers = prepare_customer_update(buyer, previous, existing=before)
    except (CustomerSelectionMissing, CustomerSelectionAmbiguous) as error:
        # A previous export may have renamed the customer or changed the
        # selected duplicate's revision. Only a single unchanged buyer may
        # retrieve that exact receipt. Never use a stale selection to write.
        if isinstance(error, CustomerSelectionAmbiguous) and not (previous and request.form.get("_customer_revision")):
            raise
        if sum((customer | buyer) == customer for customer in before) != 1:
            raise
        return _CustomerReview(previous, before, reuse_only=True)
    confirm_customer_changes(customers, before)
    return _CustomerReview(previous, before)


def _export_result(receipt: invoice_generation.ExportReceipt, data: dict, totals: dict, review: _CustomerReview):
    customer_conflict = False
    customer_save_failed = False
    try:
        if not review.reuse_only:
            customer_conflict = not _save_reviewed_customer(data["buyer"], review.previous, review.before)
    except (OSError, MasterDataError, UnicodeError, RecursionError):
        # A synced customer record can parse but fail to round-trip as UTF-8 JSON.
        # Publication is already committed. Keep its success, links and number
        # visible; a failed customer update must not invite another invoice.
        logger.warning("Invoice archived, but customer update failed", exc_info=True)
        customer_save_failed = True

    lang = get_ui_lang(request)
    return render_template(
        "result.html",
        action={"issuer": current_issuer(), "scope": issuer_scope(), "archive_revision": receipt.archive_revision},
        filename=receipt.filename,
        xml_filename=receipt.xml_filename,
        is_xrechnung=receipt.xml_filename is not None,
        inv=data["invoice"],
        buyer=data["buyer"],
        totals=totals,
        reused=receipt.reused,
        validation_warnings=[localize_rule(msg, lang) for msg in receipt.warnings],
        validation_save_failed=receipt.validation_save_failed,
        customer_save_failed=customer_save_failed,
        customer_conflict=customer_conflict,
    )


@app.route("/generate", methods=["POST"])
def generate():
    ui = translate(get_ui_lang(request))
    if "_restore_draft" in request.form:
        return index(submitted_form=request.form)
    if g.get("recovery_only") or g.get("recovered_number"):
        # Recovery is a separate action. Keep this draft open for review.
        completed = g.get("recovered_number") and "_review_pending" in request.form
        if request.headers.get("X-Requested-With") == "fetch":
            if completed:
                return {"ok": True, "message": ui["recover_done"].format(number=g.recovered_number),
                        **_editor_archive_updates()}
            return {"ok": False, "message": ui["recover_gone"]}, 409
        return index(submitted_form=request.form), 200 if completed else 409
    # Keep one snapshot from review through rendering. A retired issuer may
    # supply only a marker, so compare the raw file again at publication.
    if not data_directory.is_ready(seller_file().parent):
        return index(submitted_form=request.form), 409
    expected_seller = None if g.get("revision_original") else load_seller()
    verified_seller = invoice_seller(expected_seller)
    master_changed = request.form.get("seller_revision") != seller_revision(verified_seller)
    # _select_issuer reread the source under the same lock as publication. Do
    # not rebind an old draft to a revised original without explicit approval.
    if g.get("correction_original") and request.form.get("correction_revision") != _correction_revision():
        draft = request.form.copy()
        draft.pop("correction_revision", None)
        return index(submitted_form=draft, correction_conflict=True, master_conflict=master_changed), 409
    # Keep conflict detection ahead of input errors: an invalid amount must not
    # silently refresh the issuer revision and conceal an external master edit.
    if master_changed:
        return index(submitted_form=request.form, master_conflict=True), 409
    verified_design = _reviewed_design(request.form, exporting=True)

    identity = _invoice_identity(request.form)
    inputs = validate_invoice_inputs(request.form, identity=identity)
    if inputs.errors:
        flash(ui["input_check_fields"], "err")
        errors = [dict(error, message=ui[error["key"]]) for error in inputs.errors]
        return index(submitted_form=request.form, form_errors=errors), 422
    try:
        data, html, totals = _assemble(request.form, inputs=inputs, seller_override=verified_seller,
                                       design_override=verified_design, exporting=True)
    except ArithmeticError:
        return _invalid_invoice(invoice_generation.InvalidInvoice("input_number_range", "unit_price"))

    try:
        invoice_generation.check_requirements(data, identity)
        review = _review_export_customer(data["buyer"])
        target = invoice_generation.ArchiveTarget(
            issuer=current_issuer(), output=output_dir(), seller_file=seller_file(),
            lock_directory=SELLER_FILE.parent, expected_seller=expected_seller,
            expected_output_scope=g.output_scope, allow_inactive=bool(g.get("correction_original")),
            correction_files=g.get("correction_files"), revision=g.get("revision_grant"),
        )
        receipt = invoice_generation.export_invoice(data, html, target, reuse_only=review.reuse_only)
    except invoice_generation.InvalidInvoice as exc:
        return _invalid_invoice(exc)
    except invoice_generation.ValidationFailed as exc:
        return _failed_export(exc.checked, archived_file=exc.archived_file)
    except invoice_generation.EmbeddedXMLMismatch:
        return index(submitted_form=request.form, validation_errors=[ui["archive_xml_mismatch"]]), 422
    except invoice_generation.ReusedDocumentChanged:
        flash(ui["archive_changed"], "err")
        return index(submitted_form=request.form), 409
    except ArchiveError as exc:
        if exc.code == "retry_missing":
            raise CustomerSelectionMissing from exc
        raise

    # A later profile sync must not change the issuer or hide a committed receipt.
    g.receipt_seller = verified_seller
    return _export_result(receipt, data, totals, review)


@app.errorhandler(ArchiveError)
def archive_error(error):
    if error.code == "invalid_seller":
        return master_data_error(MasterDataError(seller_file()))
    if error.code == "stale_seller" and request.endpoint == "generate":
        return index(submitted_form=request.form, master_conflict=True), 409
    ui = translate(get_ui_lang(request))
    if error.code == "stale_seller" and request.endpoint == "settings_autosave":
        number = archive_recovery.pending_review(output_dir(), load_seller())
        if number:
            return {"ok": False, "pending_export": True, "message": ui["recover_notice"].format(number=number)}, 409
    if error.code == "revision_conflict" and request.endpoint == "index" and request.args.get("from"):
        return render_template("revision_error.html", title=ui["archive"], message=ui["archive_document_conflict"]), 409
    bundle_conflict = error.code == "revision_conflict" and request.endpoint == "download_zip" and error.filename
    key = {
        "number_conflict": "archive_number_conflict",
        "revision_conflict": "revision_conflict",
        "xml_conflict": "archive_unexpected_xml",
    }.get(error.code, "archive_save_failed")
    message = ui["archive_zip_conflict" if bundle_conflict else key].format(filename=error.filename)
    if request.headers.get("X-Requested-With") == "fetch":
        return {"ok": False, "message": message}, 409
    if error.code == "revision_conflict" and not g.get("revision_original"):
        title = ui["pdf_xml_download" if bundle_conflict else "revision_title"]
        return render_template("revision_error.html", title=title, message=message), 409
    flash(message, "err")
    if request.endpoint == "generate":
        return index(submitted_form=request.form), 409
    return redirect(url_for("index"))


def _archive_file(filename: str) -> Path:
    """Resolve a committed invoice file while the request holds the data lock."""
    path = archive_management.document_file(output_dir(), filename)
    if path is None:
        return abort(404)
    if not archive_management.is_committed(path):
        message = translate(get_ui_lang(request))["archive_incomplete"]
        if request.endpoint == "reveal":
            abort(app.make_response(({"ok": False, "message": message}, 409)))
        abort(Response(message, status=409, mimetype="text/plain"))
    return path


@app.route("/download/<path:filename>")
def download(filename):
    return _serve(filename, inline=False)


@app.route("/download-zip/<path:filename>")
def download_zip(filename):
    """PDF + zugehörige XRechnung-XML als ZIP (ein Klick -> beide Belege)."""
    import io
    import zipfile

    if Path(filename).suffix.lower() != ".pdf":
        abort(404)
    path = _archive_file(filename)
    contents = archive_management.read_bundle(path, current_issuer())
    _guard_archive_action()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, raw in contents.items():
            z.writestr(name, raw)
    return Response(
        buf.getvalue(),
        mimetype="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{path.stem}.zip"'},
    )


def reveal_in_finder(path: Path) -> bool:
    """Final step of a desktop request, after all archive operations are complete."""
    absolute = path.absolute()
    if has_request_context():
        # Teardown tolerates an already released lock. Do not block autosaves
        # while Explorer starts or Finder waits for the selected volume.
        _unlock_data_changes()
        if not absolute.is_file() or absolute.is_symlink():
            return False
    return _show_in_file_manager(absolute)


def _show_in_file_manager(path: Path) -> bool:
    """Datei im Finder oder Windows-Explorer markieren (auch für CSV-Exporte)."""
    if sys.platform not in ("darwin", "win32"):
        return False
    import subprocess

    try:
        if sys.platform == "win32":
            from desktop_platform import reveal_windows_file
            reveal_windows_file(Path(path))
        else:
            subprocess.run(["open", "-R", str(path)], timeout=10, check=True)
    except Exception:
        logger.warning("reveal_in_finder failed for %s", path, exc_info=True)
        return False
    return True


@app.route("/reveal/<path:filename>", methods=["POST"])
def reveal(filename):
    """Datei im Finder zeigen. In der Desktop-App ersetzt das den Download –
    die Belege liegen ohnehin schon im output/-Ordner."""
    path = _archive_file(filename)
    _guard_archive_action()
    if not reveal_in_finder(path):
        return {"ok": False, "error": "failed"}
    return {"ok": True}


@app.route("/view/<path:filename>")
def view(filename):
    if Path(filename).suffix.lower() == ".xml":
        return archive_preview(filename)
    return _serve(filename, inline=True)


@app.route("/archive/preview/<path:filename>")
def archive_preview(filename):
    """Original PDF or inert XML text, independent of current invoice templates."""
    path = _archive_file(filename)
    if path.suffix.lower() == ".xml":
        raw = _read_archive_file(path)
        encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        response = app.make_response(render_template("archive_xml.html", filename=path.name,
                                                     xml=raw.decode(encoding, errors="replace")))
        response.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'"
        return response
    return _serve(filename, inline=True)


def _archive_delete_message(data: dict, ui: dict) -> str:
    warning = ui["change_archive_warning"]
    try:
        if not data:
            return warning
        record = _journal_record(data)
        total = money_filter(record["gross"], get_ui_lang(request))
    except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError):
        return warning  # Legacy documents can lack usable invoice metadata.
    return (f'{ui["invoice_no"]}: {record["number"]} · {ui["customer"]}: {record["buyer"]} · '
            f'{ui["amount"]}: {record["currency"]} {total} · {ui["issuer"]}: {record["seller"]}\n\n{warning}')


@app.route("/archive/delete", methods=["POST"])
def archive_delete():
    """Delete an archived PDF/XML with its siblings, after explicit confirmation."""
    filename = request.form.get("filename", "")
    path = archive_management.document_file(output_dir(), filename)
    if path is not None:
        ui = translate(get_ui_lang(request))
        try:
            snapshot = archive_management.deletion_snapshot(path, current_issuer())
            if snapshot is None:
                return ui["revision_delete_protected"], 409
            data, hashes = snapshot
            _guard_archive_action()
            confirm_change(ui["confirm_delete_title"], _archive_delete_message(data, ui), hashes, None,
                           [{"label": name, "before": ui["change_exists"], "after": ui["change_deleted"]}
                            for name in hashes])
            delete_archive_bundle(path, hashes, issuer=current_issuer())
        except (OSError, ArchiveError) as exc:
            conflict = isinstance(exc, ArchiveError) and exc.code == "revision_conflict"
            message = ui["archive_delete_conflict" if conflict else "archive_delete_failed"]
            if request.headers.get("X-Requested-With") == "fetch":
                return {"ok": False, "message": message}, 409
            flash(message, "err")
            return render_template("validate.html", result=None, depinfo={}, **_settings_context()), 409
        if request.form.get("refresh_references") == "1":
            return {"ok": True, "issuer": current_issuer(), "issuer_scope": issuer_scope(),
                    **_editor_archive_updates()}
        flash(ui["invoice_deleted"], "ok")
    return redirect(url_for("validate"))


@app.route("/archive/revise", methods=["POST"])
def archive_revise():
    source = request.form.get("filename", "")
    original, hashes, revision = archive_management.revision_snapshot(
        output_dir(), source, current_issuer(), request.args.get("archive_revision"),
    )
    ui = translate(get_ui_lang(request))
    confirm_change(ui["revision_title"] + " · " + original["invoice"]["number"],
                   ui["revision_explain"], hashes, None, [])
    if (request.headers.get("X-Change-Acknowledged") or request.form.get("_change_acknowledged")) != "1":
        destination = url_for("index", correction_source=source, doc_type="384",
                              issuer=current_issuer(), scope=issuer_scope(), archive_revision=revision)
        if request.headers.get("X-Requested-With") == "fetch":
            return {"ok": True, "url": destination}
        return redirect(destination, code=303)
    grant = {"id": secrets.token_hex(16), "source": source, "sha256": hashes,
             "issuer": current_issuer(), "scope": issuer_scope(),
             "owner": session["change_confirmation_owner"]}
    ticket = _revision_serializer().dumps(grant)
    destination = url_for("index", revision_ticket=ticket)
    if request.headers.get("X-Requested-With") == "fetch":
        return {"ok": True, "url": destination}
    return redirect(destination, code=303)


@app.route("/archive/versions/<filename>")
def archive_versions(filename):
    try:
        history = invoice_revisions.linked_versions(output_dir(), filename, current_issuer())
        if not history.records:
            abort(404)
    except (OSError, ValueError, ArchiveError):
        abort(404)
    return render_template("archive_versions.html", filename=filename, versions=history.records,
                           incomplete=history.incomplete,
                           action=_archive_action(output_dir() / filename, current_issuer(), issuer_scope()))


@app.route("/archive/versions/<filename>/<version>/<extension>")
def archive_version_file(filename, version, extension):
    try:
        path, raw = invoice_revisions.read_version_file(output_dir(), filename, version, extension, issuer=current_issuer())
    except (OSError, ValueError, ArchiveError):
        abort(404)
    _guard_archive_action()
    return Response(raw, mimetype="application/pdf" if extension == "pdf" else "application/xml",
                    headers={"Content-Disposition": f'attachment; filename="{path.name}"'})


@app.route("/archive/versions/<filename>/<version>/<extension>/reveal", methods=["POST"])
def archive_version_reveal(filename, version, extension):
    try:
        path, _ = invoice_revisions.read_version_file(output_dir(), filename, version, extension, issuer=current_issuer())
    except (OSError, ValueError, ArchiveError):
        abort(404)
    if not reveal_in_finder(path):
        return {"ok": False}, 503
    return {"ok": True}


def _read_archive_file(path: Path) -> bytes:
    """A sync client can replace a document between the request guard and the read."""
    try:
        raw = archive_management.read_document(path, current_issuer())
        if raw is None:
            return abort(404)
    except OSError:
        _guard_archive_action()
        return abort(404)
    _guard_archive_action()
    return raw


def _serve(filename, inline):
    path = _archive_file(filename)
    disp = "inline" if inline else "attachment"
    mime = "application/xml" if path.suffix.lower() == ".xml" else "application/pdf"
    return Response(
        _read_archive_file(path),
        mimetype=mime,
        headers={"Content-Disposition": f'{disp}; filename="{filename}"'},
    )


def _version_gt(a: str, b: str) -> bool:
    """Compare releases and prereleases, including 1.7.0-rc.2 and 2025.2.0."""
    try:
        return Version(a) > Version(b)
    except (ValueError, TypeError):
        return False


_deps_lock = threading.Lock()
_deps_cache: tuple[float, dict] | None = None


def drafthorse_version_info() -> dict:
    """Share one check across archive page changes and concurrent requests."""
    global _deps_cache
    with _deps_lock:
        if _deps_cache is None or time.monotonic() >= _deps_cache[0]:
            try:
                info = app_updates.fetch_until_exit(_fetch_drafthorse_version, app.config.get("DESKTOP_STOPPING"))
            except OSError:
                info = {"current": None, "latest": None, "update_available": False, "error": "offline"}
            _deps_cache = (time.monotonic() + (30 if info.get("error") else 300), info)
        return _deps_cache[1].copy()


def _fetch_drafthorse_version() -> dict:
    """Installierte drafthorse-Version mit der neuesten auf PyPI vergleichen."""
    import importlib.metadata as meta

    info: dict[str, Any] = {"current": None, "latest": None, "update_available": False, "error": None}
    try:
        info["current"] = meta.version("drafthorse")
    except meta.PackageNotFoundError:
        info["error"] = "not_installed"
        return info

    import json as _json
    import urllib.request as _req

    try:
        with _req.urlopen(
            "https://pypi.org/pypi/drafthorse/json", timeout=4, context=app_updates.tls_context()
        ) as resp:
            data = _json.loads(resp.read().decode("utf-8"))
        info["latest"] = data["info"]["version"]
    except Exception:
        info["error"] = "offline"
        return info

    info["update_available"] = _version_gt(info["latest"], info["current"])
    return info


def _update_preference() -> bool | None:
    return app_updates.read_state(BASE / "update-check.json").get("enabled")


_downloads = update_packages.Downloads()
# A failed reservation can leave a previously valid package on disk. In this
# process it stays unusable until we persist a fresh, successful check.
_blocked_update_store: Path | None = None


_UPDATE_SESSION = secrets.token_hex(12)


def _update_settings() -> dict:
    # Render the checkbox and its revision from one atomic snapshot.
    try:
        state = app_updates.read_state(BASE / "update-check.json", strict=True)
        unreadable = False
    except OSError:
        state = {}
        unreadable = True
    # Render a cached warning without starting or approving a download.
    notice = _local_notice(state, get_ui_lang(request)) if state.get("enabled") else None
    return {
        "update_notice": notice,
        "update_state_unreadable": unreadable,
        "update_session": _UPDATE_SESSION,
        "update_checks_enabled": state.get("enabled"),
        "consent_revision": state.get("consent_revision", "0"),
        "update_backup_required": _protection is not None,
        "update_windows_manual": sys.platform == "win32" and bool(app.config.get("DESKTOP")),
        "update_download_supported": bool(app.config.get("UPDATE_INSTALLER")),
        "update_download_enabled": state.get("download") is True,
    }


@app.get("/updates/state")
def update_state():
    """Reconcile a lost local write response without triggering an update check."""
    headers = {"Cache-Control": "no-store"}
    try:
        with data_lock(BASE, updates=True):
            state = app_updates.read_state(BASE / "update-check.json", strict=True)
    except (OSError, ArchiveError):
        return {"error": "storage"}, 503, headers
    return {
        "enabled": state.get("enabled"),
        "download": state.get("download") is True,
        "consent_revision": state.get("consent_revision", "0"),
    }, 200, headers


def _package_lifetime_ms(state: dict) -> int | None:
    """Remaining approval lifetime, zero if stale, None without a successful check."""
    success = state.get("last_success", 0)
    if not success or success != state.get("last_attempt") or not state.get("approval"):
        return None
    age = time.time_ns() - success
    if not 0 <= age < app_updates.INTERVAL_NS:
        return 0
    return (app_updates.INTERVAL_NS - age + 999_999) // 1_000_000


def _permitted_package(state: dict) -> update_packages.Package | None:
    if (app.config.get("UPDATE_INSTALLER") and state.get("enabled") and state.get("download")
            and _blocked_update_store != BASE and _pending_release(state) is None and _package_lifetime_ms(state)
            and not state.get("failed_install")):
        return update_packages.verify(state.get("release", {}), APP_VERSION, app.config["UPDATE_PLATFORM"],
                                      approval=state["approval"])
    return None


def _current_package() -> update_packages.Package | None:
    return _permitted_package(app_updates.read_state(BASE / "update-check.json"))


def _sync_download(*, fetch: bool) -> None:
    _downloads.sync(BASE, _current_package(), fetch=fetch, current=_current_package)


def _add_download_status(info: dict, state: dict) -> None:
    if not state.get("download"):
        info["download"] = "off"
        return
    if app.config.get("UPDATE_PLATFORM") == "windows":
        try:
            if update_installation.setup_running(BASE):
                info["download"] = "installing"
                return
        except OSError:
            info["download"] = "unavailable"
            return
    if info.get("update_available") and state.get("failed_install") == info["latest"]:
        info["download"] = "install_failed"
        return
    package = _permitted_package(state)
    # A ready or queued package is usable only while this check is fresh.
    # Report the remaining lifetime, independent of the webview's clock.
    lifetime = _package_lifetime_ms(state)
    if lifetime is not None:
        info["download_valid_ms"] = lifetime
    if not lifetime or not package or package.version != info["latest"]:
        info["download"] = "unavailable"
        return
    status, job = _downloads.status(package)
    # A second instance may have selected a different archive. Check only
    # local configuration here, so an offline data volume cannot block polling.
    if status in {"installing", "queued"} and _protection is not None:
        config = _load_app_config()
        if (config is not None and "pending_move" not in config
                and _downloads.invalidate_archive(data_directory.configured_folder(BASE, config), identity=job)):
            status = "folder_changed"
    if status == "folder_changed":
        info["download"] = status
        return
    if state.get("install_claim") and status not in {"installing", "queued", "install_failed"}:
        # Another process may still be preparing the install, or a Windows
        # helper may have exited since this window opened. Never reuse a claim.
        try:
            outcome = update_installation.Installation(BASE, state["install_claim"]).outcome()
        except OSError:
            outcome = "active"
        info["download"] = {"active": "unavailable", "applying": "installing"}.get(outcome, "install_failed")
        return
    info["download"] = "installing" if status == "preparing" else status
    if job is not None:
        info["job"] = job


@app.get("/updates/download-status")
def update_download_status():
    try:
        state = app_updates.read_state(BASE / "update-check.json", strict=True)
    except OSError:
        return {"error": "storage"}, 503, {"Cache-Control": "no-store"}
    # Restore the same localized notice on /validate without checking GitHub.
    release = (_pending_release(state) or state.get("release")) if state.get("download") else None
    info = app_updates.result(APP_VERSION, get_ui_lang(request), state.get("enabled"), release)
    # Switches and package status must refer to the same preference snapshot.
    info["consent_revision"] = state.get("consent_revision", "0")
    _add_download_status(info, state)
    return info, 200, {"Cache-Control": "no-store"}


@app.post("/updates/install")
def install_update():
    # A different localhost port must not be able to request installation.
    if request.headers.get("Origin") != request.host_url.rstrip("/"):
        abort(403)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data) not in ({"version"}, {"version", "job"}):
        abort(400)
    package = _current_package()
    if not package or data["version"] != package.version or not isinstance(data.get("job"), str):
        return {"error": "unavailable"}, 409
    archive = DATA_DIR if _archive_initialized and _protection is not None else None
    with _downloads.preparing(package, data["job"], archive) as reserved:
        if not reserved:
            return {"error": "unavailable"}, 409
        return _prepare_install(package, data["job"])


def _prepare_install(package: update_packages.Package, job: str):
    # A cached notice or an earlier manual download link is no substitute for
    # protecting the latest data. Do this before claiming the installation,
    # without blocking another window from revoking its download consent.
    backup, confirmed = _backup_before_update()
    if not backup["ok"]:
        return backup, 409 if backup["error"] == "scope" else 503
    path = BASE / "update-check.json"

    def record_failure() -> None:
        # A late failure cannot reinstate a withdrawn or superseded approval.
        with data_lock(path.parent, updates=True):
            current = app_updates.read_state(path, strict=True)
            if current.get("install_claim") == package.approval:
                _write_json(path, dict(current, failed_install=package.version))

    try:
        # Claim this approval across processes before returning 202. The worker
        # can then hash the file and call the native adapter outside this lock.
        with data_lock(path.parent, updates=True):
            state = app_updates.read_state(path, strict=True)
            if (state.get("install_claim") or _permitted_package(state) != package
                    or (package.platform == "windows" and update_installation.setup_running(path.parent))):
                abort(409)

            def claim() -> None:
                _write_json(path, dict(state, install_claim=package.approval))

            if not _downloads.install(package, job, app.config["UPDATE_INSTALLER"],
                                      lambda: _current_package() == package, claim, record_failure,
                                      protect_archive=confirmed.protect if confirmed else nullcontext):
                abort(409)
    except (OSError, ArchiveError):
        return {"error": "storage"}, 503
    return {"download": "installing", "latest": package.version}, 202


@app.post("/updates/preference")
@app_updates.pending_preference()
def update_preference():
    global _blocked_update_store
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("enabled"), bool):
        abort(400)
    download = data.get("download", False)
    downloads_only = data.get("downloads_only", False)
    if type(downloads_only) is not bool or (downloads_only and (
            "download" not in data or not data["enabled"] or data.get("initial"))):
        abort(400)
    if type(download) is not bool or (download and (not data["enabled"] or not app.config.get("UPDATE_INSTALLER"))):
        abort(400)
    if download and request.headers.get("Origin") != request.host_url.rstrip("/"):
        abort(403)
    path = BASE / "update-check.json"
    try:
        with data_lock(BASE, updates=True):
            state = app_updates.read_state(path, strict=True)
            was_downloading = state.get("download", False)
            # A stale downloads checkbox cannot grant consent for startup checks.
            if downloads_only and not state.get("enabled"):
                return {"enabled": state.get("enabled"), "download": False}, 409
            revision = state.get("consent_revision", "0")
            if data["enabled"]:
                if data.get("initial") is True and "enabled" in state:
                    return {"enabled": state["enabled"]}, 200, {"X-Update-Consent": revision}
                expected = request.headers.get("X-Update-Consent")
                if expected is not None and expected != revision and (not downloads_only or download):
                    return {"error": "stale"}, 409
            # A downloads-only change must not interrupt a valid metadata request.
            # A new revision for either switch protects against stale opt-ins.
            state["consent_revision"] = secrets.token_hex(16)
            if not downloads_only:
                if state.get("enabled") != data["enabled"]:
                    state["check_revision"] = state["consent_revision"]
                state["enabled"] = data["enabled"]
            state["download"] = download
            if not download:
                state.pop("approval", None)
                state.pop("install_claim", None)
                state.pop("failed_install", None)
            elif not was_downloading:
                state["approval"] = secrets.token_hex(16)
            _write_json(path, state)
    except (OSError, ArchiveError):
        if not download:
            _blocked_update_store = BASE
            _sync_download(fetch=False)
        return {"error": "storage"}, 503
    if was_downloading != download:
        # A new consent can use today's cached release. Never fetch stale metadata.
        _sync_download(fetch=download)
    result = {"enabled": state["enabled"]}
    if "download" in data:
        result["download"] = download
    return result, 200, {"X-Update-Consent": state["consent_revision"]}


class _SessionRelease(NamedTuple):
    base: Path
    order: tuple[int, int] | None
    release: dict
    recovered: tuple[int, int] | None = None


_update_check_lock = threading.Lock()
_update_check_order = count(1)
_session_release: _SessionRelease | None = None
# A manual check can succeed just before the user turns startup checks off.
# Keep its identity for navigation without treating it as an unsaved result.
_last_manual: tuple[Path, dict] | None = None


def _saved_order(state: dict) -> tuple[int, int]:
    return state.get("result_id", 0), state.get("manual_order", 0)


def _manual_order(state: dict) -> tuple[int, int]:
    # Without a writable reservation, order requests against the same snapshot.
    # Windows' monotonic clock can give consecutive checks the same tick on
    # Python 3.12. The high-resolution counter is shared across processes.
    # Add the saved base because it may belong to a previous boot.
    return state.get("attempt_id", 0), state.get("manual_order", 0) + max(1, time.perf_counter_ns())


def _notice_priority(release: dict) -> tuple[int, tuple[int, ...]]:
    # Eligibility depends on the installed version, independently of language.
    notice = app_updates.result(APP_VERSION, "en", None, release)
    return app_updates.LEVELS.index(notice["severity"]), tuple(map(int, (notice["latest"] or "0").split(".")))


def _pending_release(state: dict) -> dict | None:
    pending = _session_release
    if not pending or pending.base != BASE:
        return None
    if pending.order is None:
        # At first recovery neither result has a provable order. Protect the
        # more urgent warning, then prefer the higher version. A subsequent
        # saved success has a definite order and supersedes both.
        if pending.recovered not in (None, _saved_order(state)):
            return None
        saved = state.get("release")
        if state.get("enabled") and saved and _notice_priority(saved) > _notice_priority(pending.release):
            return None
        return pending.release
    return pending.release if pending.order > _saved_order(state) else None


def _manual_notice(state: dict) -> dict | None:
    # Only restore the same notice, never an old result from a previous launch
    # or a notice superseded by a different successful check.
    release = _pending_release(state) or state.get("release")
    return release if release and _last_manual == (BASE, release) else None


def _local_notice(state: dict, language: str) -> dict:
    enabled = state.get("enabled")
    release = (_pending_release(state) or state.get("release")) if enabled else _manual_notice(state)
    info = app_updates.result(APP_VERSION, language, enabled, release)
    # Another process can still be filling a recent reservation. A failed
    # check also leaves a reservation, so only retry locally for a short time.
    if (enabled and state["attempt_id"] > state["result_id"]
            and 0 <= time.time_ns() - state["last_attempt"] < 30_000_000_000):
        info["pending"] = True
    return info


@app.get("/updates/notice")
def update_notice():
    """Read an atomic snapshot without waiting for the network or changing consent."""
    # Number the read before it starts so a concurrent, later success wins.
    order = next(_update_check_order)
    headers = {"Cache-Control": "no-store"}
    try:
        state = app_updates.read_state(BASE / "update-check.json", strict=True)
    except OSError:
        return {"error": "storage"}, 503, headers
    # A restored draft may have a different language from the current cookie.
    language = request.args.get("lang", "")
    info = _local_notice(state, language if language in LANGUAGES else get_ui_lang(request))
    # Read the current job without syncing, granting permission or starting a transfer.
    if app.config.get("UPDATE_INSTALLER"):
        _add_download_status(info, state)
    info.update(check_order=order, update_session=_UPDATE_SESSION)
    return info, 200, headers


@contextmanager
def _automatic_dispatch(path: Path, revision: str | None, reservation: int | None):
    # The lock covers the final consent read and dispatch, never the reply.
    with data_lock(path.parent, updates=True):
        current = app_updates.read_state(path, strict=True)
        if (not current.get("enabled") or current.get("check_revision") != revision
                or current.get("attempt_id") != reservation):
            raise InterruptedError("Automatic update check cancelled")
        # Sleep during TLS preparation must not spend the cooldown before
        # the request is sent. A failed send also counts as an attempt.
        current["last_attempt"] = time.time_ns()
        _write_json(path, current)
        yield


@app.post("/updates/startup", defaults={"automatic": True})
@app.post("/check-updates")
def check_updates(automatic: bool = False):
    """Only explicit manual checks may bypass consent and the startup interval."""
    # On a language switch or reload, read the first request's result instead
    # of returning the old cache while that request is still in flight.
    with _update_check_lock:
        info = _check_release(automatic, get_ui_lang(request))
        if app.config.get("UPDATE_INSTALLER"):
            _sync_download(fetch=False)
            _add_download_status(info, app_updates.read_state(BASE / "update-check.json"))
        # Requests and responses can arrive out of order in the webview.
        info.update(check_order=next(_update_check_order), update_session=_UPDATE_SESSION)
    # A passive notice must never create a new archive copy on every launch.
    # Manual checks still protect the selected folder before exposing the link.
    if not automatic and info["update_available"] and _protection is not None:
        result, _ = _backup_before_update()
        if not result["ok"]:
            if result["error"] == "scope":
                return result, 409
            # Keep the warning and exact tag for a local retry, never the link.
            info.update(error="backup", backup_error=result["message"],
                        tag=info["url"].rsplit("/", 1)[-1], url=None)
        else:
            info["backup"] = result["backup"]
    return info


@dataclasses.dataclass
class _UpdateBackup:
    """The installation may only use the archive confirmed by the user."""
    scope: str
    archive_id: str
    path: Path | None = None

    def check_current(self) -> None:
        if (not _archive_initialized or _protection is None or self.archive_id != _protection.active
                or self.scope != issuer_store.issuer_scope(DATA_DIR)
                or _selection_error() or _config_state.pending_move == CONFIG_FILE):
            raise EditorFolderChanged
        _protection.check(DATA_DIR)

    def check_snapshot(self) -> None:
        """Abort on external changes during the final approval or native checks."""
        self.check_current()
        if (_protection is None or self.path is None or not upgrade_snapshot.matches_snapshot(
                self.path, _protection.local, DATA_DIR, APP_VERSION, archive_id=self.archive_id)):
            raise upgrade_snapshot.SnapshotError("Backup no longer covers the current archive")
        self.check_current()

    @contextmanager
    def protect(self) -> Iterator[_UpdateBackup]:
        """Keep the folder locked through handoff, even during a final consent check."""
        with DATA_LOCK:
            if _protection is None or self.scope != issuer_store.issuer_scope(DATA_DIR):
                raise EditorFolderChanged
            with data_lock(DATA_DIR), config_lock(CONFIG_FILE):
                self.check_current()
                local = _protection.local
                if self.path is None or not upgrade_snapshot.matches_snapshot(
                        self.path, local, DATA_DIR, APP_VERSION, archive_id=self.archive_id):
                    # A sync or remount can also change the folder during verification.
                    self.check_current()
                    self.path = upgrade_snapshot.create_snapshot(
                        local, DATA_DIR, APP_VERSION, archive_id=self.archive_id)
                self.check_current()
                yield self


def _backup_before_update() -> tuple[dict, _UpdateBackup | None]:
    """Keep local paths and archive identities out of HTTP responses."""
    ui = translate(get_ui_lang(request))
    try:
        with DATA_LOCK:
            if not _archive_initialized:
                raise EditorFolderChanged
            if _protection is None:
                return {"ok": True, "backup": ""}, None
            scope = request.headers.get("X-Data-Scope")
            if not scope or not _protection.active:
                raise EditorFolderChanged
            backup = _UpdateBackup(scope, _protection.active)
            with backup.protect():
                return {"ok": True, "backup": ui["backup_done"]}, backup
    except EditorFolderChanged:
        return {"ok": False, "error": "scope", "message": ui["data_dir_changed"]}, None
    except upgrade_snapshot.SnapshotUnstable:
        return {"ok": False, "error": "backup", "message": ui["backup_sync_failed"]}, None
    except (archive_guard.ArchiveMismatch, upgrade_snapshot.SnapshotError, OSError,
            ValueError, ArchiveError, issuer_store.IssuerError):
        return {"ok": False, "error": "backup", "message": ui["backup_failed"]}, None


@app.post("/updates/backup")
def update_backup():
    """Back up on demand before following a cached notice. No network request."""
    result, _ = _backup_before_update()
    if not result["ok"]:
        return result, 409 if result["error"] == "scope" else 503
    return result


def _setup_running(path: Path, state: dict) -> bool:
    """Reconcile the claim under the preference lock. Never retry a setup here."""
    claim = state.get("install_claim")
    if not claim:
        return False
    installation = update_installation.Installation(path.parent, claim)
    outcome = installation.outcome()
    if outcome in {"active", "applying"}:
        # A queued job is revocable. Once the Windows helper owns the
        # handoff, even a manual check must not replace its reservation.
        return outcome == "applying"
    version = state.get("release", {}).get("tag", "").removeprefix("v")
    # The installed version is authoritative, even after a successful helper exit.
    if app_updates._version(version) > app_updates._version(APP_VERSION):
        logger.warning("Update did not reach the requested version (last stage: %s)", outcome)
        state["failed_install"] = version
    else:
        state.pop("failed_install", None)
    state.pop("install_claim", None)
    state.pop("approval", None)
    _write_json(path, state)
    installation.cleanup()
    return False


def _check_release(automatic: bool, language: str) -> dict:
    global _session_release, _blocked_update_store
    path = BASE / "update-check.json"
    cached_only = automatic and request.args.get("cached") == "1"

    def checked(enabled: bool | None, release: dict | None) -> dict:
        global _last_manual
        if not automatic and release:
            _last_manual = (BASE, release)
        return app_updates.result(APP_VERSION, language, enabled, release)

    def unavailable() -> dict:
        saved = app_updates.read_state(path)
        enabled = saved.get("enabled")
        if automatic and enabled:
            cached = _pending_release(saved) or saved.get("release")
            if cached:
                return app_updates.result(APP_VERSION, language, True, cached)
        if cached_only and not enabled:
            return app_updates.result(APP_VERSION, language, enabled, _manual_notice(saved))
        return app_updates.result(APP_VERSION, language, enabled, offline=True)

    state: dict | None = None
    reservation = None
    order = None
    try:
        with data_lock(BASE, updates=True):
            state = app_updates.read_state(path, strict=True)
            if _setup_running(path, state):
                return _local_notice(state, language)
            # Sample under the lock so two instances cannot reorder their reads.
            if not automatic:
                order = _manual_order(state)
            if (_session_release and _session_release.base == BASE and
                    _session_release.order is None and _session_release.recovered is None):
                _session_release = _session_release._replace(recovered=_saved_order(state))
            enabled = state.get("enabled")
            if automatic and not enabled:
                manual = _manual_notice(state) if cached_only else None
                return app_updates.result(APP_VERSION, language, enabled, manual)
            if enabled:
                now = time.time_ns()
                pending = _pending_release(state)
                prepared = state.copy()
                # A restored notice or reserved attempt never approves a package.
                prepared.pop("last_success", None)
                prepared.pop("approval", None)
                prepared.pop("install_claim", None)
                pending_order = _session_release.order if pending and _session_release else None
                if pending_order is not None:
                    # Preserve the original ordering even when a cache read
                    # happens while another instance awaits a newer response.
                    prepared["result_id"], prepared["manual_order"] = pending_order
                    prepared["release"] = pending
                if automatic and (cached_only or now - state["last_attempt"] < app_updates.INTERVAL_NS):
                    if pending_order is not None or state["last_attempt"] > now:
                        # Restart the cooldown once after a clock rollback.
                        prepared["last_attempt"] = min(state["last_attempt"], now)
                        _write_json(path, prepared)
                    if pending_order is not None:
                        _session_release = None
                    return _local_notice(prepared, language)
                prepared.update(last_attempt=now, attempt_id=prepared["attempt_id"] + 1)
                _write_json(path, prepared)
                state = prepared
                reservation = state["attempt_id"]
                order = (reservation, 0)
                if pending_order is not None:
                    _session_release = None
    except (OSError, ArchiveError):
        _blocked_update_store = BASE
        _sync_download(fetch=False)
        if automatic:
            return unavailable()
        if state is None:
            # Even a read-only directory may still have readable settings.
            try:
                state = app_updates.read_state(path, strict=True)
                order = _manual_order(state)
            except OSError:
                pass

    revision = state.get("check_revision") if state else None
    try:
        guard = app_updates.guard_dispatch(lambda: _automatic_dispatch(path, revision, reservation)) if automatic else nullcontext()
        with guard:
            metadata = app_updates.fetch_until_exit(app_updates.fetch_release, app.config.get("DESKTOP_STOPPING"))
            release = app_updates.parse_release(metadata)
    except (OSError, ArchiveError, ValueError, RecursionError, HTTPException):
        return unavailable()

    if state is None:
        # The manual result is usable on navigation but has no reliable
        # place in the shared history. Never write it into that cache.
        _session_release = _SessionRelease(BASE, None, release)
        return checked(None, release)
    if reservation is None:
        # A manual-only or read-only check can still overlap another instance.
        current = app_updates.read_state(path)
        if order is not None and _saved_order(current) >= order and "release" in current:
            return checked(current.get("enabled"), current["release"])
    else:
        try:
            with data_lock(BASE, updates=True):
                current = app_updates.read_state(path, strict=True)
                enabled = current.get("enabled")
                if automatic and (not enabled or current.get("check_revision") != revision):
                    return checked(enabled, current.get("release") if enabled else None)
                if current.get("result_id", 0) >= reservation:
                    # A newer successful check wins in both the cache and the UI.
                    return checked(enabled, current.get("release"))
                state = current
                if enabled and current.get("check_revision") == revision:
                    # Preserve the cooldown of any later attempt, even if it failed.
                    saved = dict(current, release=release, result_id=reservation)
                    saved.pop("manual_order", None)
                    latest = current["attempt_id"] == reservation
                    if latest:
                        # Keep the error visible across automatic retries. A successful
                        # explicit check lets the user download and confirm again.
                        if not automatic or release["tag"].removeprefix("v") != saved.get("failed_install"):
                            saved.pop("failed_install", None)
                        saved["last_success"] = current["last_attempt"]
                        if current.get("download"):
                            saved["approval"] = secrets.token_hex(16)
                    else:
                        # Keep this warning, but a later unfinished or failed
                        # check must still prevent installation of this package.
                        saved.pop("last_success", None)
                        saved.pop("approval", None)
                    _write_json(path, saved)
                    _session_release = None
                    if latest:
                        _blocked_update_store = None
        except (OSError, ArchiveError):
            _blocked_update_store = BASE
            _sync_download(fetch=False)
            logger.warning("Could not cache the update check")
        else:
            if enabled and current.get("check_revision") == revision:
                if latest and current.get("download"):
                    _sync_download(fetch=True)
                return checked(True, release)
    # Manual checks may finish after an opt-out. Keep the result locally
    # without persisting it or granting permission for a future request.
    _session_release = _SessionRelease(BASE, order, release)
    if automatic:
        return unavailable()
    return checked(state.get("enabled"), release)


def _settings_context() -> dict:
    """Gemeinsamer Kontext für die Einstellungen/Archiv (Vollseite + In-Place-Panel)."""
    ruleset = document_validation.validation_ruleset()
    profiles = issuer_profiles(include_deleted=True)
    issuer = None if g.get("archive_all", False) else current_issuer()
    selected = issuer_store.archive_profiles(profiles, issuer)
    # Validate each issuer's directory immediately before scanning it.
    records = _archive_snapshot().scan((identity, issuer_output_dir(identity)) for identity in selected)
    scope = issuer_store.issuer_scope(DATA_DIR)
    entries = [
        archive_view.ArchiveEntry(document, profile, summary, _archive_action(document, identity, scope))
        for identity, profile in selected.items() for document, summary in records[identity]
    ]
    try:
        invoice_journal.verify_csv_inventory(SELLER_FILE.parent, set(selected),
                                             ((e.profile["id"], e.document) for e in entries), issuer)
        csv_problem = ""
    except JournalConflict as exc:
        csv_problem = exc.filename
    return {
        **archive_view.page_context(
            entries, output_dir=issuer_output_dir, ruleset=ruleset, csv_problem=csv_problem,
            year=request.args.get("year", ""), sort=request.args.get("sort", request.cookies.get("archive_sort", "")),
            page=request.args.get("page", 1, type=int) or 1,
        ),
        "archive_scope": scope,
        "archive_all": issuer is None,
        "archive_issuers": profiles,
        "default_issuer_id": default_issuer(),
        "data_dir": str(DATA_DIR),
        "data_dir_custom": str(DATA_DIR.resolve()) != str(BASE.resolve()),
        "can_browse": can_browse_folder(app.config),
        "conflicts": data_directory.conflicts(BASE, DATA_DIR),
        "app_version": APP_VERSION,
        "backup_dir": str(_protection.local / upgrade_snapshot.BACKUP_DIR) if _protection else "",
        **_update_settings(),
    }


@app.after_request
def remember_archive_sort(response):
    sort = request.args.get("sort")
    if (request.endpoint in {"settings_panel", "validate"} and response.status_code == 200
            and sort is not None and sort in archive_view.SORTS):
        response.set_cookie("archive_sort", sort, max_age=365 * 86400, httponly=True, samesite="Lax")
    return response


def _localized_validation():
    """Datei-/Archiv-Prüfung auswerten und Schematron-Texte lokalisieren."""
    result = _validate_request()
    if result:
        lang = get_ui_lang(request)
        sch = result.get("sch")
        if sch and sch.get("available"):
            sch["errors"] = [localize_rule(m, lang) for m in sch["errors"]]
            sch["warnings"] = [localize_rule(m, lang) for m in sch["warnings"]]
    return result


@app.route("/validate", methods=["GET", "POST"])
def validate():
    """Prüfseite (Vollseite, Fallback). Erzeugte Rechnungen prüfen oder Datei hochladen."""
    result = _localized_validation() if request.method == "POST" else None
    return render_template(
        "validate.html", result=result,
        **_settings_context(),
    )


@app.route("/settings/panel", methods=["GET", "POST"])
def settings_panel():
    """Einstellungen/Archiv als HTML-Fragment für das In-Place-Panel auf der Startseite.
    Die PyPI-Abfrage erfolgt erst auf ausdrücklichen Klick."""
    result = _localized_validation() if request.method == "POST" else None
    return render_template(
        "settings_panel.html", result=result, inplace=True,
        **_settings_context(),
    )


@app.post("/settings/depinfo")
def settings_depinfo():
    """Nur die Versions-Karte (wird vom Panel asynchron nachgeladen)."""
    return render_template("_deps_card.html", depinfo=drafthorse_version_info())


@app.route("/export/csv", methods=["GET", "POST"])
def export_csv():
    """Rechnungen als Buchungsjournal-CSV (für eigene Buchhaltung/EÜR/USt-VA).
    Optional gefiltert über ?from=YYYY-MM-DD&to=YYYY-MM-DD oder eine Einzelrechnung
    über ?file=<dateiname>. Quelle ist die Sidecar-JSON (nur app-erzeugte Rechnungen)."""
    scope = request.args.get("scope")
    if scope is not None and scope != issuer_store.issuer_scope(DATA_DIR):
        raise JournalConflict("", "scope")
    lang = get_ui_lang(request)
    try:
        period = journal_export.Period.from_query(request.args.getlist("from"), request.args.getlist("to"))
    except ValueError:
        return {"ok": False, "message": translate(lang)["csv_invalid_range"]}, 400

    only = request.args.get("file")
    all_issuers = g.get("archive_all", False)
    entries = None
    if request.method == "POST":
        if request.is_json:
            payload = request.get_json()
            entries = payload.get("entries") if isinstance(payload, dict) else None
        else:
            try:
                entries = [json.loads(entry) for entry in request.form.getlist("entry")]
            except (ValueError, TypeError):
                return abort(400)
        if not isinstance(entries, list):
            return abort(400)

    journal = journal_export.JournalExport(
        root=SELLER_FILE.parent, issuer=None if all_issuers else current_issuer(),
        profiles=lambda: issuer_profiles(include_deleted=True), output_dir=issuer_output_dir,
    )
    try:
        name, data = journal.render(lang=lang, period=period, only=only, entries=entries)
    except journal_export.InvalidSelection:
        return abort(400)
    except journal_export.MissingSelection:
        return abort(409)
    if only:
        _guard_archive_action()
    if app.config.get("DESKTOP") and sys.platform in ("darwin", "win32"):
        # Desktop-App: WKWebView lädt nichts herunter -> CSV in den Datenordner
        # schreiben und im Finder zeigen.
        directory = DATA_DIR / "exports" if all_issuers else output_dir()
        if directory.is_symlink():
            abort(400)
        try:
            if all_issuers:
                directory.mkdir(exist_ok=True)
            elif not directory.is_dir():
                # Sync disconnected the archive after the last inventory check.
                raise JournalConflict("output", "issuer")
            out = publish_csv(directory, name, data)
        except OSError:
            return {"ok": False, "message": translate(lang)["csv_write_failed"]}, 500
        if not reveal_in_finder(out):
            message = translate(get_ui_lang(request))["csv_reveal_failed"].format(path=out)
            return {"ok": True, "name": out.name, "revealed": False, "message": message}
        return {"ok": True, "name": out.name}
    return Response(
        data, mimetype="text/csv",  # Flask ergänzt charset=utf-8 automatisch
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@app.errorhandler(JournalConflict)
def journal_conflict(error):
    lang = get_ui_lang(request)
    ui = translate(lang)
    message = ui["csv_conflict_" + error.reason].format(filename=error.filename)
    if request.is_json or request.headers.get("X-Requested-With") == "fetch" or app.config.get("DESKTOP"):
        return {"ok": False, "message": message}, 409
    if error.reason == "issuer":
        # The normal template context loads the very profile that failed.
        page = app.jinja_env.get_template("revision_error.html")
        return page.render(lang=lang, t=ui, title=ui["archive"], message=message), 409
    flash(message, "err")
    return render_template("validate.html", result=None, **_settings_context()), 409


def _needs_reconnection() -> bool:
    if TEST_MODE:
        return False
    if _config_state.pending_move == CONFIG_FILE or data_directory.needs_recovery(DATA_DIR):
        return True
    return _protection is not None and _protection.can_reconnect(DATA_DIR)


@app.post("/data-dir/restore")
def archive_restore():
    """Only switch to a new, verified copy. Never replace the inaccessible original."""
    with DATA_LOCK:
        guard = _protection
        if not guard or _config_state.pending_move == CONFIG_FILE or not _needs_reconnection():
            return redirect(url_for("index", issuer=None), code=303)
        if error := _selection_error():
            return _config_recovery(changed=error == "data_dir_changed")
        choices = {p.name: p for p in upgrade_snapshot.available_snapshots(guard.local)}
        selected = choices.get(request.form.get("backup", ""))
        if request.form.get("confirm") != "yes" or selected is None:
            return _unavailable_folder("restore_failed")
        try:
            destination = guard.local / ("Restored-" + secrets.token_hex(8))
            folder = guard.restore_copy(selected, destination)
            with data_lock(folder, blocking=False), config_lock(CONFIG_FILE):
                if data_directory.root_error(folder) or _selection_error() or not _needs_reconnection():
                    return _unavailable_folder("restore_failed")
                guard.select(folder, _write_json, _activate_data_dir, restored=True)
        except (archive_guard.ArchiveMismatch, upgrade_snapshot.SnapshotError, OSError,
                ValueError, RuntimeError, ArchiveError):
            return _unavailable_folder("restore_failed")
    flash(translate(get_ui_lang(request))["restore_done"], "ok")
    return redirect(url_for("index", issuer=None), code=303)


@app.route("/data-dir/reconnect", methods=["POST"])
def data_dir_reconnect():
    """Reopen an existing archive explicitly, without copying or deleting anything."""
    with DATA_LOCK:
        if not _needs_reconnection():
            return redirect(url_for("index", issuer=None), code=303)
        try:
            target = data_directory.selected_folder(request.form.get("data_dir", ""))
            if not target.is_absolute():
                return _unavailable_folder("data_dir_reconnect_invalid")
            target = target.resolve(strict=True)
            if error := data_directory.root_error(target):
                return _unavailable_folder("data_dir_reconnect_invalid" if error == "data_dir_unavailable" else error)
            with data_lock(target, blocking=False):
                if error := _selection_error():
                    return _config_recovery(changed=error == "data_dir_changed")
                if not data_directory.stable_target(target):
                    return _unavailable_folder("data_dir_reconnect_invalid")
                if _config_state.pending_move == CONFIG_FILE and not data_move.may_reconnect(DATA_DIR, target, _load_app_config()):
                    return _unavailable_folder("data_dir_move_incomplete")
                if _protection is not None:
                    try:
                        _protection.check(target)
                    except (archive_guard.ArchiveMismatch, ValueError, OSError):
                        return _unavailable_folder("archive_unrecognized")
                if not _activate_data_dir(target):
                    return _unavailable_folder("data_dir_err_save")
                if _protection is not None:
                    _protection.fresh = None
                    _protection.needs_review = True
        except (OSError, ValueError, RuntimeError, ArchiveError):
            return _unavailable_folder("data_dir_reconnect_invalid")
    return redirect(url_for("index", issuer=None), code=303)


def _editor_scopes() -> tuple[str, str]:
    scope = issuer_scope()
    return scope, scope if current_issuer() == "default" else _profile_output_scope()


def _moved_editor(scope: str) -> dict:
    """Rebuild links from the copied files. Transfer only the original approval."""
    updates = _editor_archive_updates()
    if g.get("revision_grant"):
        grant = dict(g.revision_grant, scope=scope)
        invoice_revisions.source_for_grant(output_dir(), grant)
        updates["revision_ticket"] = _revision_serializer().dumps(grant)
        updates["form_url"] = url_for("index", revision_ticket=updates["revision_ticket"])
    elif g.get("correction_source"):
        original = correction_original(g.correction_source)
        if original is None:
            raise ArchiveError("revision_conflict", "Missing correction source after move.")
        revision, files = _correction_snapshot(original, scope)
        if files != g.correction_files:
            raise ArchiveError("revision_conflict", "Correction source changed during move.")
        updates["correction_revision"] = revision
        # A draft carries its own revision for conflict review. A plain reload
        # must still match the archive row selected for this correction.
        updates["form_url"] = url_for("index")
        action = _archive_action(output_dir() / g.correction_source, current_issuer(), scope)
        updates["reload_url"] = url_for("index", **action)
    elif "template_original" in g:
        source = request.args["from"]
        action = _archive_action(output_dir() / source, current_issuer(), scope)
        if load_draft(source) != g.template_original:
            raise ArchiveError("revision_conflict", "Template changed during move.")
        updates["form_url"] = url_for("index")
        updates["reload_url"] = url_for("index", **{"from": source}, **action)
    return updates


@app.route("/data-dir", methods=["POST"])
def data_dir_set():
    if request.args.get("from") and request.headers.get("X-Requested-With") == "fetch":
        g.template_original = load_draft(request.args["from"])
        if g.template_original is None:
            raise ArchiveError("revision_conflict", "Missing template before move.")
        _guard_archive_action()
    ok, key = set_data_dir(request.form.get("data_dir", ""))
    if _config_state.pending_move == CONFIG_FILE:
        return _unavailable_folder("data_dir_move_incomplete")
    if key == "data_dir_changed":
        return _stale_editor()
    ui = translate(get_ui_lang(request))
    message = ui.get(key, key)
    if key == "data_dir_err_archive":
        message = message.format(filename=g.invalid_archive_file)
    if request.headers.get("X-Requested-With") == "fetch":
        expected = (g.write_scope, request.form.get("output_scope", g.write_scope))
        updates = {}
        try:
            if ok and "moved_scopes" in g:
                expected = g.moved_scopes
                if expected != _editor_scopes():
                    return _stale_editor()
                updates = _moved_editor(expected[0])
            # A sync client could have replaced either directory during the scan.
            if expected != _editor_scopes():
                return _stale_editor()
        except OSError:
            return _unavailable_folder()
        return {"ok": ok, "message": message, "issuer_scope": expected[0], "output_scope": expected[1], **updates}
    flash(message, "ok" if ok else "err")
    # Beim Erststart kommt die Auswahl aus dem Willkommens-Dialog -> zurück aufs
    # Formular (nicht in die Einstellungen).
    if request.form.get("origin") == "onboarding":
        return redirect(url_for("index", issuer=None))
    return redirect(url_for("validate"))


@app.route("/data-dir/browse", methods=["POST"])
def data_dir_browse():
    """Nativen Ordner-Dialog öffnen und den gewählten Pfad zurückgeben."""
    import subprocess

    browse = app.config.get("BROWSE_FOLDER")
    if callable(browse):
        try:
            return {"ok": True, "path": browse()}
        except Exception:
            logger.warning("data_dir_browse: native dialog failed", exc_info=True)
            return {"ok": False, "error": "failed"}
    if sys.platform != "darwin":
        return {"ok": False, "error": "unsupported"}
    # Den Dialog über System Events aktiviert öffnen, sonst erscheint er u. U. HINTER
    # dem App-Fenster und wirkt dadurch verzögert.
    script = (
        'tell application "System Events"\n'
        "  activate\n"
        '  set f to choose folder with prompt "Datenordner wählen" '
        "default location (path to home folder)\n"
        "end tell\n"
        "POSIX path of f"
    )
    try:
        r = subprocess.run(
            ["osascript", "-e", script], capture_output=True, text=True, timeout=600
        )
    except Exception:
        logger.warning("data_dir_browse: osascript failed", exc_info=True)
        return {"ok": False, "error": "failed"}
    if r.returncode != 0:  # vom Nutzer abgebrochen
        return {"ok": True, "path": None}
    return {"ok": True, "path": r.stdout.strip() or None}


def _validate_request():
    upload = request.files.get("file")
    filename = request.form.get("filename")
    archive_path = None
    expected_profile = None
    if upload and upload.filename:
        raw = upload.read()
        label = upload.filename
    elif filename:
        path = archive_management.document_file(output_dir(), filename)
        if path is None:
            return {"label": filename, "ok": False, "xsd_messages": ["Datei nicht gefunden."], "sch": None}
        raw = path.read_bytes()
        label = filename
        archive_path = path
        sidecar = path.with_suffix(".json")
        if sidecar.is_file() and not sidecar.is_symlink():
            try:
                draft = json.loads(sidecar.read_text(encoding="utf-8"))
                profile = (draft.get("invoice") or {}).get("profile")
                if profile in PROFILES:
                    expected_profile = profile
            except (OSError, ValueError, AttributeError, TypeError):
                pass  # Legacy files without usable metadata still allow a file check.
    else:
        return None

    ruleset = document_validation.validation_ruleset()

    # Archived files have a known container: an XML named .pdf (or vice versa)
    # must not acquire a successful persisted status through content sniffing.
    is_xml = (archive_path.suffix.lower() == ".xml" if archive_path is not None
              else raw.removeprefix(codecs.BOM_UTF8).lstrip().startswith(b"<"))
    xml = document_validation.document_xml(raw, is_xml=is_xml, label=label)
    checked = document_validation.check_xml(xml, expected_profile=expected_profile)
    profile_message = None
    if checked.profile_mismatch and expected_profile is not None:
        profile_message = translate(get_ui_lang(request))["validation_profile_mismatch"].format(
            profile=_PROFILE_NAMES[expected_profile])
    result = {
        "label": label,
        "ok": checked.ok,
        "xsd_ok": checked.xsd_ok,
        "xsd_messages": _xml_messages(checked),
        "sch": checked.sch,
        "profile_message": profile_message,
    }
    if archive_path is not None:
        result["save_failed"] = not document_validation.remember_validation(archive_path, raw, ruleset, checked)
    return result


if __name__ == "__main__":
    import os

    # Debugger standardmäßig AUS: der Werkzeug-Debugger erlaubt sonst bei jeder
    # Exception Code-Ausführung und leakt Quellcode/Variablen (z. B. Bankdaten).
    # Nur bei Bedarf in der Entwicklung via FLASK_DEBUG=1 einschalten.
    debug = os.environ.get("FLASK_DEBUG") == "1"
    if TEST_MODE:
        print(f"Testmodus: separater Datenordner {BASE}; wird beim Beenden entfernt.")
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5001 if TEST_MODE else 5000)), debug=debug)
