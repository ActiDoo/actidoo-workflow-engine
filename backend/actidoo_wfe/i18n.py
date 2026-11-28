# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""Backend-wide i18n helpers — top-level layer.

This module owns:

* The **global** gettext catalog at ``backend/actidoo_wfe/locales/`` (domain
  ``messages``), used for everything that is not workflow-specific — mail
  templates, mail subjects, future cross-cutting strings.
* Generic gettext utilities reused by the per-workflow catalog
  implementation in ``actidoo_wfe.wf.service_i18n`` — locale matching,
  catalog loading straight from ``.po``, supported-locale listing,
  Accept-Language parsing.

Catalogs are never compiled to ``.mo``: :func:`load_catalog` reads the ``.po``
on first use and keeps the parsed catalog in memory, keyed by the file's mtime,
so an edited ``.po`` takes effect on the next form load without a build step.
Workflow titles are cached per process in ``service_workflow`` and keep their
translation until restart.

Workflow-specific catalog handling (form labels, BPMN names, per-process
``.po`` files in ``wf/testdata/processes/<wf>/i18n/``) stays in ``wf.service_i18n``
because it depends on the workflow plugin layout.
"""

import gettext
import io
import logging
import pathlib
import re
from functools import cache, lru_cache
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Union

import pycountry
from babel import Locale as BabelLocale
from babel import localedata
from babel.messages.catalog import Catalog
from babel.messages.mofile import write_mo
from babel.messages.pofile import read_po, write_po
from babel.support import Translations

from actidoo_wfe.settings import settings
from actidoo_wfe.venusian_scan import register_on_scan

log = logging.getLogger(__name__)

# --- Global catalog layout ---------------------------------------------------

GLOBAL_CATALOG_DOMAIN = "messages"
GLOBAL_I18N_DIR = pathlib.Path(__file__).parent / "locales"
# extract_global_messages() scans every .py / .mako under here for `_(...)` calls.
GLOBAL_I18N_SCAN_ROOT = pathlib.Path(__file__).parent
GLOBAL_I18N_SCAN_SKIP_DIR_NAMES = {"testdata", "processes", "tests", "__pycache__", "locales", ".venv"}

_GLOBAL_GETTEXT_CALL_RE = re.compile(r'_\(\s*(?:r?"((?:[^"\\]|\\.)*)"|r?\'((?:[^\'\\]|\\.)*)\')\s*\)')

# workflow_users.locale column length
MAX_LOCALE_KEY_LENGTH = 10


# --- Locale matching --------------------------------------------------------


def match_translation(user_locale: str, available: list[str]) -> str:
    """Pick the best available locale for a user locale.

    1) Exact (case-insensitive) match against ``available``.
    2) Fallback to the base language (case-insensitive).
    3) Return ``settings.default_locale``.
    """
    lowered_map = {locale.lower(): locale for locale in available}
    ul = user_locale.lower()
    if ul in lowered_map:
        return lowered_map[ul]
    base = ul.split("-", 1)[0]
    if base in lowered_map:
        return lowered_map[base]
    return settings.default_locale


# --- Global catalog ---------------------------------------------------------


def _available_global_locales() -> List[str]:
    if not GLOBAL_I18N_DIR.exists():
        return []
    return [
        p.name
        for p in GLOBAL_I18N_DIR.iterdir()
        if p.is_dir() and (p / "LC_MESSAGES" / f"{GLOBAL_CATALOG_DOMAIN}.po").exists()
    ]


def _load_global_translations(locale: str) -> Union[gettext.GNUTranslations, gettext.NullTranslations]:
    """Load the global backend gettext catalog for the given locale."""
    available = _available_global_locales()
    chosen = match_translation(user_locale=locale or settings.default_locale, available=available)
    return load_catalog(GLOBAL_I18N_DIR / chosen / "LC_MESSAGES" / f"{GLOBAL_CATALOG_DOMAIN}.po")


def translate(msgid: str, locale: Optional[str] = None) -> str:
    """Translate a global backend string for the given locale.

    Returns ``msgid`` unchanged if no translation is available. Workflow-specific
    strings (form labels, task/instance titles) must use
    ``actidoo_wfe.wf.service_i18n.translate_string`` with the workflow's own
    catalog.
    """
    if not msgid or not msgid.strip():
        return msgid
    effective_locale = locale or settings.default_locale
    t = _load_global_translations(effective_locale)
    return t.gettext(msgid)


def make_translator(locale: Optional[str]) -> Callable[[str], str]:
    """Return a single-argument callable bound to ``locale``.

    Intended as the ``_`` helper injected into Mako templates and as a local
    shortcut in Python functions that render many strings for the same locale.
    """
    return lambda s: translate(s, locale)


# --- Catalog build / merge / compile (generic helpers, used by global + workflow catalogs) ---


def update_catalogue(template_pot: Path, input_po: Path, output_po: Path, locale: str):
    """Merge a fresh .pot into an existing .po, preserving existing translations.

    Re-used by both the global catalog and per-workflow catalogs in service_i18n.
    """
    with open(template_pot, "rb") as f:
        tpl = read_po(f)

    if input_po.exists():
        with open(input_po, "rb") as f:
            existing = read_po(f)
        locale_used = existing.locale or locale
        project = existing.project
    else:
        existing = None
        locale_used = locale
        project = tpl.project

    updated = Catalog(locale=locale_used, project=project)

    for msg in tpl:
        added = False
        if existing:
            old_exact = existing.get(msg.id, msg.context)
            if old_exact and old_exact.string:
                updated.add(id=msg.id, string=old_exact.string, context=msg.context)
                added = True
            else:
                for e in existing:
                    if e.context == msg.context and e.string:
                        m = updated.add(id=msg.id, string=e.string, context=msg.context)
                        m.flags.add("fuzzy")
                        added = True
                        break
        if not added:
            updated.add(id=msg.id, context=msg.context)

    if existing:
        tpl_ctxs = {m.context for m in tpl}
        for old in existing:
            if old.context not in tpl_ctxs:
                obs = updated.add(id=old.id, string=old.string, context=old.context)
                setattr(obs, "obsolete", True)

    output_po.parent.mkdir(parents=True, exist_ok=True)
    with open(output_po, "wb") as f:
        write_po(f, updated)


def _flatten_catalog(catalog: Catalog) -> Catalog:
    """Drop msgctxt: the runtime looks strings up by msgid alone."""
    flat = Catalog(locale=catalog.locale, project=catalog.project)
    for message in catalog:
        if message.id and message.string:
            flat.add(id=message.id, string=message.string)
    return flat


def parse_catalog(po_file: Path) -> gettext.GNUTranslations:
    """Parse a ``.po`` into the runtime catalog; raises on an unreadable file.

    Used by :func:`load_catalog` and by the pytest plugin's catalog check, which
    wants the parse error itself rather than the runtime fallback.
    """
    with open(po_file, "r", encoding="utf-8") as f:
        catalog = read_po(f)
    buffer = io.BytesIO()
    write_mo(buffer, _flatten_catalog(catalog))
    buffer.seek(0)
    return Translations(fp=buffer)


@lru_cache(maxsize=256)
def _load_catalog_cached(po_path: str, mtime_ns: int) -> gettext.GNUTranslations | gettext.NullTranslations:
    try:
        return parse_catalog(Path(po_path))
    except Exception:
        # A broken catalog (wrong encoding, truncated write) must not take forms
        # or mails down; fall back to the msgids and say why. The result is cached
        # like a good one, so the log line appears once per file version.
        log.exception("Cannot read translation catalog %s; using untranslated texts", po_path)
        return gettext.NullTranslations()


def load_catalog(po_file: Path) -> gettext.GNUTranslations | gettext.NullTranslations:
    """Load a gettext catalog straight from its ``.po`` file.

    The parsed catalog is cached per file and mtime, so a changed ``.po`` is
    re-read on the next call and an unchanged one costs a single ``stat``.
    A missing or unreadable file yields ``NullTranslations`` (every msgid falls
    back to itself).
    """
    try:
        mtime_ns = po_file.stat().st_mtime_ns
    except OSError:
        return gettext.NullTranslations()
    return _load_catalog_cached(str(po_file), mtime_ns)


def load_catalog_for_locale(locales_dir: Path, name: str, locale: Optional[str]) -> gettext.GNUTranslations | gettext.NullTranslations:
    """Load ``<locales_dir>/<locale>/LC_MESSAGES/<name>.po`` for the best matching locale."""
    available = []
    if locales_dir.exists():
        available = [p.name for p in locales_dir.iterdir() if p.is_dir() and (p / "LC_MESSAGES" / f"{name}.po").exists()]
    chosen = match_translation(user_locale=locale or settings.default_locale, available=available)
    return load_catalog(locales_dir / chosen / "LC_MESSAGES" / f"{name}.po")


# --- Registered catalogs -------------------------------------------------------

_registered_catalogs: dict[str, Path] = {}


def register_catalog(catalog_id: str, directory: Union[str, Path]) -> None:
    """Make a translation catalog known under ``catalog_id``.

    ``directory`` holds ``locales/<locale>/LC_MESSAGES/<catalog_id>.po``. What
    carries labels names the id to have them translated, see ``translate_label``.
    """
    directory = Path(directory)
    if not directory.is_dir():
        raise FileNotFoundError(f"Catalog '{catalog_id}': the directory {directory} does not exist")

    def register() -> None:
        registered = _registered_catalogs.setdefault(catalog_id, directory)
        if registered != directory:
            raise ValueError(f"Catalog '{catalog_id}' is already registered with the directory {registered}")

    register_on_scan(register)


def is_catalog_registered(catalog_id: str) -> bool:
    return catalog_id in _registered_catalogs


def translate_label(label: str, catalog_id: Optional[str], locale: Optional[str]) -> str:
    """A declared label in the user's locale. Without a catalog it stays as written."""
    if not catalog_id or not label.strip():
        return label
    return load_catalog_for_locale(_registered_catalogs[catalog_id] / "locales", catalog_id, locale).gettext(label)


def _catalog_directory(catalog_id: str) -> Path:
    try:
        return _registered_catalogs[catalog_id]
    except KeyError:
        raise KeyError(f"Catalog '{catalog_id}' is not registered. Registered: {sorted(_registered_catalogs)}") from None


def write_catalog_template(catalog_id: str, messages: Iterable[str]) -> Path:
    """Write the template of a registered catalog, ``<directory>/<catalog_id>.pot``, with these message ids."""
    template = Catalog(locale=None, project=catalog_id)
    for message in dict.fromkeys(message for message in messages if message.strip()):
        template.add(id=message)
    pot_path = _catalog_directory(catalog_id) / f"{catalog_id}.pot"
    with open(pot_path, "wb") as f:
        write_po(f, template)
    return pot_path


def update_registered_catalog(catalog_id: str, locale: str) -> Path:
    """Create or update the ``.po`` of a registered catalog for a locale from its template.

    A translation is kept by its message id. A message the template no longer
    holds is dropped, a new one starts untranslated.
    """
    directory = _catalog_directory(catalog_id)
    with open(directory / f"{catalog_id}.pot", "rb") as f:
        template = read_po(f)
    po_path = directory / "locales" / locale / "LC_MESSAGES" / f"{catalog_id}.po"
    existing: dict[str, str] = {}
    if po_path.exists():
        with open(po_path, "rb") as f:
            existing = {message.id: message.string for message in read_po(f) if message.id}

    updated = Catalog(locale=locale, project=catalog_id, fuzzy=False)
    for message in template:
        if message.id:
            updated.add(id=message.id, string=existing.get(message.id, ""))
    po_path.parent.mkdir(parents=True, exist_ok=True)
    with open(po_path, "wb") as f:
        write_po(f, updated)
    return po_path


def extract_global_messages() -> Path:
    """Extract translatable strings from all backend .py + .mako files into messages.pot.

    Scans every ``.py`` / ``.mako`` file under ``backend/actidoo_wfe/`` for
    underscore-gettext calls, skipping workflow-specific ``processes/`` (those
    have their own catalogs), ``tests/``, ``__pycache__/``, ``locales/`` and ``.venv/``.
    """
    pot_path = GLOBAL_I18N_DIR / f"{GLOBAL_CATALOG_DOMAIN}.pot"
    pot_path.parent.mkdir(parents=True, exist_ok=True)

    catalog = Catalog(locale=None, project=GLOBAL_CATALOG_DOMAIN)
    seen: set[str] = set()

    def _add(msgid: str):
        s = msgid.strip()
        if not s or s in seen:
            return
        seen.add(s)
        catalog.add(id=s)

    for path in GLOBAL_I18N_SCAN_ROOT.rglob("*"):
        if not path.is_file() or path.suffix not in (".py", ".mako"):
            continue
        if any(p in GLOBAL_I18N_SCAN_SKIP_DIR_NAMES for p in path.parts):
            continue
        text = path.read_text(encoding="utf-8")
        for m in _GLOBAL_GETTEXT_CALL_RE.finditer(text):
            _add(m.group(1) or m.group(2))

    with open(pot_path, "wb") as f:
        write_po(f, catalog, ignore_obsolete=True)
    return pot_path


def update_global_catalogue(locale: str) -> Path:
    pot = GLOBAL_I18N_DIR / f"{GLOBAL_CATALOG_DOMAIN}.pot"
    po = GLOBAL_I18N_DIR / locale / "LC_MESSAGES" / f"{GLOBAL_CATALOG_DOMAIN}.po"
    update_catalogue(template_pot=pot, input_po=po, output_po=po, locale=locale)
    return po


# --- Supported locales (Babel-driven) + Accept-Language parsing -------------


@cache
def get_supported_locales() -> List[dict[str, str]]:
    """Return all Babel-known locales with human labels like "German (Germany)".

    Skips codes that don't parse or don't map to a known language/country.
    """
    entries: List[dict[str, str]] = []
    seen_keys: set[str] = set()
    for code in localedata.locale_identifiers():
        hyphenated = code.replace("_", "-")
        if len(hyphenated) > MAX_LOCALE_KEY_LENGTH:
            continue
        try:
            loc = BabelLocale.parse(code)
        except (ValueError, LookupError):
            continue

        lang = pycountry.languages.get(alpha_2=loc.language)
        if not lang:
            continue
        lang_name = lang.name

        label_parts = [lang_name]
        territory = loc.territory
        script = loc.script
        if territory:
            country = pycountry.countries.get(alpha_2=territory)
            if not country:
                continue
            label_parts.append(country.name)
        else:
            continue
        if script:
            label_parts.append(script)

        if len(label_parts) > 1:
            label = f"{label_parts[0]} ({', '.join(label_parts[1:])})"
        else:
            label = label_parts[0]

        if hyphenated in seen_keys:
            continue
        entries.append({"key": hyphenated, "label": label})
        seen_keys.add(hyphenated)

    entries.sort(key=lambda x: x["label"])
    return entries


ACCEPT_LANG_RE = re.compile(
    r"""
    \s*
    (?P<lang>[A-Za-z0-9\-_]+)      # language[-REGION]
    (?:\s*;\s*q=(?P<q>0(\.\d+)?|1(\.0+)?))?  # optional ;q=0.xxx or 1.0
    \s*
""",
    re.VERBOSE,
)


def extract_primary_locale(accept_language_header: str) -> Optional[str]:
    """Parse Accept-Language, sort by quality, return a code that's in ``get_supported_locales()``.

    Exact match wins, then language-only fallback. Returns None when nothing matches.
    """
    entries = []
    for part in accept_language_header.split(","):
        m = ACCEPT_LANG_RE.fullmatch(part)
        if not m:
            continue
        code = m.group("lang")
        q = float(m.group("q")) if m.group("q") is not None else 1.0
        entries.append((code, q))

    if not entries:
        return None

    entries.sort(key=lambda x: x[1], reverse=True)

    supported = {loc["key"].lower(): loc["key"] for loc in get_supported_locales()}

    for code, _ in entries:
        lc = code.lower()
        if lc in supported:
            return supported[lc]
        base = lc.split("-", 1)[0]
        if base in supported:
            return supported[base]

    return None
