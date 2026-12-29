"""Versioned invoice styles and shared templates; no executable CSS or HTML input."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import re
import secrets
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree

from invoice_text import read_closing_note

FILE_NAME = "invoice_designs.json"
_NEW_FOOTER_FIELDS = {"footer_version", "page_footer_bank_align", "page_footer_bank_labels"}
LINE_BLOCKS = ("header", "details", "page_footer")
LINE_APPEARANCE = {key: values for block in LINE_BLOCKS for key, values in (
    (f"{block}_line_weight", ("1", "0.5", "2")),
    (f"{block}_line_style", ("solid", "dashed", "dotted", "hatched")),
    (f"{block}_line_gap", ("balanced", "near", "far")),
)}
CHOICES = {
    "font": ("sans", "serif"),
    "density": ("standard", "compact", "airy"),
    "header": ("right", "center", "line", "split"),
    "sender_align": ("left", "right"),
    "compact_align": ("left", "center", "right", "justify"),
    "header_line": ("none", "top", "bottom", "both"),
    "recipient_align": ("top", "middle", "bottom"),
    "recipient_position": ("left", "center", "right"),
    "logo_size": ("standard", "small", "large"),
    "logo_align": ("right", "left", "center"),
    "logo_vertical_align": ("top", "middle", "bottom"),
    "details": ("left", "right", "row"),
    "details_align": ("right", "left"),
    "date_labels": ("off", "on"),
    "details_position": ("right", "center", "left"),
    "details_vertical_align": ("top", "middle", "bottom"),
    "details_line": ("none", "top", "bottom", "both"),
    "details_line_width": ("100", "75", "50", "25"),
    "details_line_align": ("left", "center", "right"),
    "table": ("classic", "plain", "tint", "band"),
    "table_stripes": ("off", "on"),
    "total": ("classic", "line", "accent"),
    "footer": ("stacked", "columns", "compact"),
    "footer_position": ("flow", "page"),
    "signoff_position": ("left", "center", "right"),
    "page_footer_style": ("columns", "four_columns", "two_columns", "compact"),
    "page_footer_align": ("center", "left", "right"),
    "page_footer_bank_align": ("right", "left"),
    "page_footer_bank_labels": ("off", "on"),
    "page_footer_vertical_align": ("top", "middle", "bottom"),
    "page_footer_line": ("top", "none", "bottom", "both"),
} | LINE_APPEARANCE
DEFAULT = {key: values[0] for key, values in CHOICES.items()} | {
    "accent": "#333333", "closing_note": "", "signoff": "", "footer_version": "2",
}
# Versioned identities keep assigned built-ins stable when future collections grow.
# Existing layouts and archived snapshots never inherit a new preset implicitly.
LEGACY_BUNDLED = {
    "clear-v1": DEFAULT | {"footer_version": "1", "accent": "#315c85", "details": "row", "details_align": "left",
                           "details_vertical_align": "bottom", "table": "plain", "table_stripes": "on", "total": "accent",
                           "footer": "columns", "footer_position": "page", "page_footer_style": "columns"},
    "editorial-v1": DEFAULT | {"footer_version": "1", "font": "serif", "accent": "#635444", "header": "center",
                               "logo_align": "center", "header_line": "bottom", "header_line_weight": "0.5", "header_line_gap": "far",
                               "details": "row", "total": "line", "footer": "compact",
                               "footer_position": "page", "page_footer_style": "compact"},
    "compact-v1": DEFAULT | {"footer_version": "1", "accent": "#e7bf4f", "density": "compact", "header": "line",
                             "compact_align": "justify", "logo_align": "left", "logo_size": "small",
                             "details": "row", "details_vertical_align": "bottom", "table": "plain", "table_stripes": "on",
                             "total": "accent", "footer_position": "page", "page_footer_style": "columns", "page_footer_line": "none"},
}
# The footer-only upgrade still leads to the 1.6.0 layout, including for Klar.
UPGRADED_PRESETS = {"clear-v1": "clear-v2", "editorial-v1": "editorial-v2", "compact-v1": "compact-v2"}
LEGACY_BUNDLED["clear-v2"] = LEGACY_BUNDLED["clear-v1"] | {"footer_version": "2"}
BUNDLED = {
    "standard": DEFAULT,
    "clear-v3": LEGACY_BUNDLED["clear-v2"] | {"date_labels": "on"},
    "editorial-v2": LEGACY_BUNDLED["editorial-v1"] | {"footer_version": "2"},
    "compact-v2": LEGACY_BUNDLED["compact-v1"] | {"footer_version": "2"},
}
ALL_PRESETS = BUNDLED | LEGACY_BUNDLED
FONT_FAMILIES = {"sans": "IBM Plex Sans", "serif": "IBM Plex Serif", "mono": "IBM Plex Mono",
                 "geist_mono": "Geist Mono", "dm_mono": "DM Mono"}
# Regular and heading faces; the mono families use Medium for a quieter contrast.
FONT_FILES = {
    "sans": ("IBMPlexSans-400.woff2", "IBMPlexSans-600.woff2"),
    "serif": ("IBMPlexSerif-400.ttf", "IBMPlexSerif-600.ttf"),
    "mono": ("IBMPlexMono-400.woff2", "IBMPlexMono-500.woff2"),
    "geist_mono": ("GeistMono-Regular.woff2", "GeistMono-Medium.woff2"),
    "dm_mono": ("DMMono-Regular.ttf", "DMMono-Medium.ttf"),
}
LOGO_PREVIEWS = {"square": (160, 160), "wide": (480, 120), "tall": (120, 240)}


@lru_cache(maxsize=10)
def _glyph_widths(font: str, bold: bool):
    from fontTools.ttLib import TTFont

    with TTFont(Path(__file__).parent / "static" / "fonts" / FONT_FILES[font][int(bold)]) as face:
        units = face["head"].unitsPerEm
        metrics = face["hmtx"].metrics
        widths = {char: metrics[glyph][0] / units for char, glyph in face.getBestCmap().items()}
    return widths


def text_width(text: str, font: str, size: float, *, bold: bool = False) -> float:
    """Conservative advance width in points, using the same bundled PDF fonts."""
    widths = _glyph_widths(font, bold)
    return sum(widths.get(ord(char), 1) for char in text) * size


def compact_header_layout(name: str, facts: list[str], font: str, *, gap_mm: float = 3) -> dict:
    # Keep the same 8 pt size in browser and PDF; wrap long details instead of shrinking.
    available = 174 * 72 / 25.4 - 4
    gaps = len(facts) * gap_mm * 72 / 25.4
    width = text_width(name, font, 8, bold=True) + sum(text_width(s, font, 8) for s in facts) + gaps
    return {"inline": width <= available}


class DesignError(ValueError):
    def __init__(self, code="design_invalid", status=400):
        self.code = code
        self.status = status
        super().__init__(code)


def validate_logo(value) -> str:
    if value == "":
        return ""
    if not isinstance(value, str):
        raise DesignError("design_logo_invalid")
    if len(value) > 700_000:
        raise DesignError("design_logo_too_large")
    match = re.fullmatch(r"data:image/(png|jpeg|svg\+xml);base64,([A-Za-z0-9+/=]+)", value)
    if not match:
        raise DesignError("design_logo_invalid")
    from PIL import Image, UnidentifiedImageError

    try:
        data = base64.b64decode(match[2], validate=True)
        if len(data) > 512 * 1024:
            raise DesignError("design_logo_too_large")
        if match[1] == "svg+xml":
            if ElementTree.fromstring(data).tag not in {"svg", "{http://www.w3.org/2000/svg}svg"}:
                raise ValueError()
        else:
            with Image.open(io.BytesIO(data)) as image:
                if image.format != {"png": "PNG", "jpeg": "JPEG"}[match[1]]:
                    raise ValueError()
                image.verify()
    except DesignError:
        raise
    except (ValueError, SyntaxError, ElementTree.ParseError, UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise DesignError("design_logo_invalid") from exc
    return value


def preview_logo(choice="issuer") -> str | None:
    """A preview-only substitute, never a template setting or saved issuer logo."""
    if choice == "issuer":
        return None
    if choice == "none":
        return ""
    if not isinstance(choice, str) or choice not in LOGO_PREVIEWS:
        raise DesignError()
    width, height = LOGO_PREVIEWS[choice]
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}">
      <rect x="2" y="2" width="{width - 4}" height="{height - 4}" rx="8" fill="#eef2f8" stroke="#8293ad" stroke-width="3" stroke-dasharray="8 5"/>
      <text x="{width / 2}" y="{height / 2 + 8}" text-anchor="middle" font-family="sans-serif" font-size="24" font-weight="bold" fill="#315c85">LOGO</text>
    </svg>'''
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode("ascii")


@lru_cache(maxsize=16)
def _logo_ratio(value: str) -> float | None:
    """Read the embedded image's ratio, including viewBox-only vector logos."""
    try:
        validate_logo(value)
        if not value:
            return None
        data = base64.b64decode(value.split(",", 1)[1])
        if value.startswith("data:image/svg+xml;"):
            root = ElementTree.fromstring(data)

            def length(name):
                match = re.fullmatch(r"\s*([+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)(px|pt|pc|mm|cm|in|q)?\s*", root.get(name, ""))
                if not match:
                    return 0
                return float(match[1]) * {None: 1, "px": 1, "pt": 96 / 72, "pc": 16,
                                         "mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96, "q": 96 / 101.6}[match[2]]

            width, height = length("width"), length("height")
            if not (width > 0 and height > 0):
                _, _, width, height = map(float, re.split(r"[\s,]+", root.get("viewBox", "").strip()))
        else:
            from PIL import Image

            with Image.open(io.BytesIO(data)) as image:
                width, height = image.size
        if width > 0 and height > 0 and math.isfinite(width) and math.isfinite(height):
            return width / height
    except (DesignError, ValueError, ElementTree.ParseError, OSError):
        pass
    return None


def logo_dimensions(value: str, settings: dict) -> tuple[float, float] | None:
    """Fill the selected size proportionally, even for small source images."""
    ratio = _logo_ratio(value)
    if not ratio or not math.isfinite(ratio):
        return None
    width, height = {"small": (30., 12.), "standard": (45., 18.), "large": (65., 26.)}[settings["logo_size"]]
    if settings["header"] == "right" and settings["logo_align"] == "right":
        width = min(width, 61 - 6 * 25.4 / 96)
    width = min(width, height * ratio)
    return width, width / ratio


def validate_settings(value) -> dict:
    if not isinstance(value, dict):
        raise DesignError()
    # Accept the removed postal return-address setting in pre-release templates
    # and snapshots, but omit it from current designs without rewriting storage.
    if "return_address" in value:
        if value["return_address"] not in ("hidden", "shown"):
            raise DesignError()
        value = {key: setting for key, setting in value.items() if key != "return_address"}
    if set(value) - set(DEFAULT):
        raise DesignError()
    result = DEFAULT | value
    # 1.5.1 saved the settings themselves in custom templates and invoice
    # snapshots. Only a running footer or a compact closing changed appearance.
    # Four columns and bank alignment were first introduced in the new layout.
    if (_NEW_FOOTER_FIELDS.isdisjoint(value) and result["page_footer_style"] != "four_columns"
            and (result["footer_position"] == "page" or result["footer"] == "compact")):
        result["footer_version"] = "1"
    if result["footer_version"] not in ("1", "2") or (
            result["footer_version"] == "1" and result["page_footer_style"] == "four_columns"):
        raise DesignError()
    # The former striped style combined a plain header and striped rows. Read
    # it as two independent choices without rewriting templates or archives.
    if result["table"] == "zebra":
        result["table"] = "plain"
        if "table_stripes" not in value:
            result["table_stripes"] = "on"
    # Read older snapshots without changing their line placement or rewriting
    # the stored template. New saves use the explicit positions.
    for key, position in (("header_line", "bottom"), ("details_line", "top"), ("page_footer_line", "top")):
        if result[key] == "shown":
            result[key] = position
        elif result[key] == "hidden":
            result[key] = "none"
    for key, choices in CHOICES.items():
        # Mono is retained for existing templates/archives, not offered anew.
        if key == "font" and result[key] in ("mono", "geist_mono", "dm_mono"):
            continue
        if result[key] not in choices:
            raise DesignError()
    if not isinstance(result["accent"], str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", result["accent"]):
        raise DesignError()
    result["accent"] = result["accent"].lower()
    signoff = result["signoff"]
    if not isinstance(signoff, str) or len(signoff.strip()) > 120 or re.search(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff\ufffe\uffff]", signoff):
        raise DesignError("design_signoff_invalid")
    result["signoff"] = signoff.strip()
    # Read pre-release templates without discarding their note. The form offers
    # it as an editable initial value; exports use the invoice field exclusively.
    note = result["closing_note"]
    if not isinstance(note, str):
        raise DesignError("design_closing_note_invalid")
    note, valid_note = read_closing_note(note)
    if not valid_note:
        raise DesignError("design_closing_note_invalid")
    result["closing_note"] = note
    if 'details_line_align' not in value:
        result['details_line_align'] = 'right' if result['details'] == 'right' else 'left'
    if "details_line" not in value:
        # Older customized templates always drew a line; the original did not.
        legacy_keys = DEFAULT.keys() - LINE_APPEARANCE.keys() - {
            "details_line", "details_line_width", "page_footer_style", "page_footer_align", "page_footer_bank_align",
            "footer_version", "page_footer_bank_labels",
            "page_footer_vertical_align", "logo_align", "logo_vertical_align", "header_line", "page_footer_line",
            "signoff", "sender_align", "details_align", "date_labels", "compact_align", "details_vertical_align",
            "recipient_position", "details_position", "details_line_align", "signoff_position",
        }
        result["details_line"] = "top" if any(result[key] != DEFAULT[key] for key in legacy_keys) else "none"
    return result


def design_for_comparison(design: dict, previous: dict) -> dict:
    """Compare unchanged defaults against 1.5.1 and 1.6.0 snapshots."""
    added = design.keys() - previous.keys()
    if added not in ({"date_labels"}, _NEW_FOOTER_FIELDS | {"date_labels"}, _NEW_FOOTER_FIELDS):
        return design
    legacy = {key: value for key, value in design.items() if key not in added}
    # Undo the migration only if reading that exact design would restore every
    # current option. A deliberate change to the dates or footer must count.
    return legacy if validate_settings(legacy) == design else design


def render_style(value=None) -> dict:
    settings = validate_settings(value if value is not None else {})
    rgb = [int(settings["accent"][i:i + 2], 16) for i in (1, 3, 5)]
    linear = [(c / 255 / 12.92 if c / 255 <= .04045 else ((c / 255 + .055) / 1.055) ** 2.4) for c in rgb]
    luminance = sum(a * b for a, b in zip(linear, (.2126, .7152, .0722), strict=True))
    return settings | {
        "family": FONT_FAMILIES[settings["font"]],
        "font_files": FONT_FILES[settings["font"]],
        "spacing_scale": {"compact": .75, "standard": 1, "airy": 1.25}[settings["density"]],
        "leading_adjustment": {"compact": -.1, "standard": 0, "airy": .15}[settings["density"]],
        "on_accent": "#ffffff" if luminance < .179 else "#000000",
        "tint": "#" + "".join(f"{round(c * .10 + 255 * .90):02x}" for c in rgb),
        "enabled": settings != DEFAULT,
    }


def revision(state: dict) -> str:
    return hashlib.sha256(json.dumps(state, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def read(directory: Path) -> dict:
    path = directory / FILE_NAME
    if path.is_symlink():
        raise DesignError("design_unreadable", 409)
    if not path.exists():
        return {"version": 1, "templates": {}, "assignments": {}}
    try:
        if path.stat().st_size > 1_000_000:
            raise ValueError("oversized")
        state = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(state, dict) or state.get("version") != 1
                or not isinstance(state.get("templates"), dict)
                or not isinstance(state.get("assignments"), dict)
                or len(state["templates"]) > 128):
            raise ValueError("schema")
        for identity, template in state["templates"].items():
            if (not re.fullmatch(r"[a-f0-9]{32}", identity) or not isinstance(template, dict)
                    or not isinstance(template.get("name"), str) or not 1 <= len(template["name"].strip()) <= 80):
                raise ValueError("template")
            validate_settings(template.get("settings"))
        for issuer, template in state["assignments"].items():
            if (issuer != "default" and not re.fullmatch(r"[a-f0-9]{32}", issuer)) or (template not in state["templates"] and template not in ALL_PRESETS):
                raise ValueError("assignment")
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        raise DesignError("design_unreadable", 409) from exc
    return state


def assigned_settings(state: dict, issuer: str) -> dict:
    identity = state["assignments"].get(issuer)
    if identity in ALL_PRESETS:
        return dict(ALL_PRESETS[identity])
    return validate_settings(state["templates"][identity]["settings"]) if identity else dict(DEFAULT)


def changed_state(state: dict, payload: dict, issuer: str) -> dict:
    """Validate the complete mutation before any write. Caller holds the data lock."""
    if payload.get("revision") != revision(state):
        raise DesignError("design_conflict", 409)
    result = json.loads(json.dumps(state))
    action = payload.get("action")
    identity = payload.get("id")
    if action == "delete":
        if not isinstance(identity, str) or identity not in result["templates"]:
            raise DesignError()
        if payload.get("confirm_delete") is not True:
            raise DesignError("design_delete_confirmation")
        del result["templates"][identity]
        result["assignments"] = {owner: selected for owner, selected in result["assignments"].items()
                                 if selected != identity}
        return result
    elif action == "assign":
        if identity == "standard":
            result["assignments"].pop(issuer, None)
            return result
        if not isinstance(identity, str) or (identity not in result["templates"] and identity not in ALL_PRESETS):
            raise DesignError()
    elif action in ("create", "update"):
        name = payload.get("name")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise DesignError("design_name_required")
        settings = validate_settings(payload.get("settings"))
        if action == "create":
            if len(result["templates"]) >= 128:
                raise DesignError("design_limit")
            identity = secrets.token_hex(16)
        elif not isinstance(identity, str) or identity not in result["templates"]:
            raise DesignError()
        if action == "update" and any(owner != issuer and selected == identity for owner, selected in result["assignments"].items()):
            if payload.get("confirm_shared") is not True:
                raise DesignError("design_shared_confirm")
        result["templates"][identity] = {"name": name.strip(), "settings": settings}
    else:
        raise DesignError()
    result["assignments"][issuer] = identity
    return result
