"""ctypes binding to the arrolio C ABI (the `libarrolio` cdylib).

Every call goes through the C ABI in ``crates/arrolio-ffi/include/arrolio.h``:
JSON-level functions plus an opaque pipeline handle. The shared library is
loaded from the packaged ``arrolio/lib`` directory (vendored by
``scripts/vendor_engine.sh``), from ``ARROLIO_LIBRARY_PATH`` when set, or
from the system search path.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Union

OptionValue = Union[None, str, bytes, Mapping[str, Any]]


class ArrolioError(RuntimeError):
    """Error raised by the arrolio engine (the C ABI's `arrolio_last_error`)."""

    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


class _ArrolioBuffer(ctypes.Structure):
    _fields_ = [
        ("data", ctypes.POINTER(ctypes.c_uint8)),
        ("len", ctypes.c_size_t),
    ]


_LAYOUT_FUNCTIONS = (
    "arrolio_layout_json",
    "arrolio_pps_json",
    "arrolio_diagnostics_json",
    "arrolio_content_json",
    "arrolio_render_pdf",
    "arrolio_render_svg_pages",
    "arrolio_render_html",
    "arrolio_render_epub",
)
_TEXT_FUNCTIONS = (
    "arrolio_validate_json",
    "arrolio_detect_dialect",
    "arrolio_format_model_language",
)
_PIPELINE_FUNCTIONS = tuple(
    name.replace("arrolio_", "arrolio_pipeline_", 1) for name in _LAYOUT_FUNCTIONS
)

_lib: Optional[ctypes.CDLL] = None


def _candidate_names() -> List[str]:
    if sys.platform == "win32":
        return ["arrolio.dll", "libarrolio.dll"]
    if sys.platform == "darwin":
        return ["libarrolio.dylib", "libarrolio.so"]
    return ["libarrolio.so"]


def _find_library() -> str:
    override = os.environ.get("ARROLIO_LIBRARY_PATH")
    if override:
        path = Path(override)
        if path.is_file():
            return str(path)
        for name in _candidate_names():
            candidate = path / name
            if candidate.is_file():
                return str(candidate)
        raise ArrolioError(
            "ARROLIO_LIBRARY_PATH does not contain an arrolio library: "
            f"{override}"
        )
    here = Path(__file__).resolve().parent
    for name in _candidate_names():
        candidate = here / "lib" / name
        if candidate.is_file():
            return str(candidate)
    found = ctypes.util.find_library("arrolio")
    if found:
        return found
    raise ArrolioError(
        "could not find the arrolio native library (libarrolio); "
        "run scripts/vendor_engine.sh or set ARROLIO_LIBRARY_PATH"
    )


def _load() -> ctypes.CDLL:
    global _lib
    if _lib is not None:
        return _lib
    lib = ctypes.CDLL(_find_library())
    lib.arrolio_version.restype = ctypes.c_char_p
    lib.arrolio_version.argtypes = []
    lib.arrolio_last_error.restype = ctypes.c_char_p
    lib.arrolio_last_error.argtypes = []
    lib.arrolio_buffer_free.argtypes = [_ArrolioBuffer]
    lib.arrolio_buffer_free.restype = None
    for name in _LAYOUT_FUNCTIONS:
        fn = getattr(lib, name)
        fn.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.POINTER(_ArrolioBuffer),
        ]
        fn.restype = ctypes.c_int
    for name in _TEXT_FUNCTIONS:
        fn = getattr(lib, name)
        fn.argtypes = [ctypes.c_char_p, ctypes.POINTER(_ArrolioBuffer)]
        fn.restype = ctypes.c_int
    lib.arrolio_pipeline_new.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
    lib.arrolio_pipeline_new.restype = ctypes.c_void_p
    lib.arrolio_pipeline_free.argtypes = [ctypes.c_void_p]
    lib.arrolio_pipeline_free.restype = None
    for name in _PIPELINE_FUNCTIONS:
        fn = getattr(lib, name)
        fn.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.POINTER(_ArrolioBuffer),
        ]
        fn.restype = ctypes.c_int
    _lib = lib
    return lib


def _encode(value: Optional[str]) -> Optional[bytes]:
    if value is None:
        return None
    if isinstance(value, bytes):
        return value
    return str(value).encode("utf-8")


def _options_json(options: OptionValue) -> Optional[bytes]:
    if options is None:
        return None
    if isinstance(options, bytes):
        return options
    if isinstance(options, str):
        return options.encode("utf-8")
    if isinstance(options, Mapping):
        return json.dumps(options, separators=(",", ":")).encode("utf-8")
    raise TypeError("options must be None, a JSON string or a mapping")


def _last_error(lib: ctypes.CDLL) -> str:
    raw = lib.arrolio_last_error()
    return raw.decode("utf-8", "replace") if raw else ""


def _check(lib: ctypes.CDLL, code: int) -> None:
    if code != 0:
        raise ArrolioError(
            _last_error(lib) or f"arrolio failed with code {code}", code
        )


def _take_buffer(lib: ctypes.CDLL, buf: _ArrolioBuffer) -> bytes:
    try:
        if not buf.data or buf.len == 0:
            return b""
        return ctypes.string_at(buf.data, buf.len)
    finally:
        lib.arrolio_buffer_free(buf)


def _call_bytes(
    lib: ctypes.CDLL, name: str, xml: str, flavor_dir: str, options: OptionValue
) -> bytes:
    buf = _ArrolioBuffer()
    code = getattr(lib, name)(
        _encode(xml), _encode(flavor_dir), _options_json(options), ctypes.byref(buf)
    )
    _check(lib, code)
    return _take_buffer(lib, buf)


def _call_text(lib: ctypes.CDLL, name: str, text: str) -> bytes:
    buf = _ArrolioBuffer()
    code = getattr(lib, name)(_encode(text), ctypes.byref(buf))
    _check(lib, code)
    return _take_buffer(lib, buf)


def engine_version() -> str:
    """Engine crate version (e.g. ``"0.1.0"``)."""
    raw = _load().arrolio_version()
    return raw.decode("utf-8") if raw else ""


def layout_json(xml: str, flavor_dir: str, options: OptionValue = None) -> str:
    """Runs the flavor pipeline and returns the canonical PSM ``layout.json``."""
    return _call_bytes(_load(), "arrolio_layout_json", xml, flavor_dir, options).decode(
        "utf-8"
    )


def pps_json(xml: str, flavor_dir: str, options: OptionValue = None) -> str:
    """Runs the flavor pipeline and returns the canonical PPS artifact."""
    return _call_bytes(_load(), "arrolio_pps_json", xml, flavor_dir, options).decode(
        "utf-8"
    )


def diagnostics_json(xml: str, flavor_dir: str, options: OptionValue = None) -> str:
    """Runs the flavor pipeline and returns ``diagnostics.json``."""
    return _call_bytes(
        _load(), "arrolio_diagnostics_json", xml, flavor_dir, options
    ).decode("utf-8")


def content_json(xml: str, flavor_dir: str, options: OptionValue = None) -> str:
    """Converts flavor XML to the Content model and returns ``content.json``."""
    return _call_bytes(_load(), "arrolio_content_json", xml, flavor_dir, options).decode(
        "utf-8"
    )


def render_pdf(xml: str, flavor_dir: str, options: OptionValue = None) -> bytes:
    """Renders flavor XML to multi-page PDF bytes."""
    return _call_bytes(_load(), "arrolio_render_pdf", xml, flavor_dir, options)


def render_svg_pages(
    xml: str, flavor_dir: str, options: OptionValue = None
) -> List[str]:
    """Renders the PPS pages as SVG preview documents."""
    raw = _call_bytes(_load(), "arrolio_render_svg_pages", xml, flavor_dir, options)
    return json.loads(raw.decode("utf-8"))


def render_html(xml: str, flavor_dir: str, options: OptionValue = None) -> str:
    """Renders the flavor pipeline as a fixed-layout HTML5 document."""
    return _call_bytes(_load(), "arrolio_render_html", xml, flavor_dir, options).decode(
        "utf-8"
    )


def render_epub(xml: str, flavor_dir: str, options: OptionValue = None) -> bytes:
    """Packages the flavor pipeline as a fixed-layout EPUB 3."""
    return _call_bytes(_load(), "arrolio_render_epub", xml, flavor_dir, options)


def validate_json(text: str) -> Dict[str, str]:
    """Validates a JSON model document; returns ``{schema, schema_version, kind}``."""
    raw = _call_text(_load(), "arrolio_validate_json", text)
    return json.loads(raw.decode("utf-8"))


def detect_dialect(text: str) -> str:
    """Returns the model-language dialect keyword (``psm``/``pps``/``layoutspec``)."""
    return _call_text(_load(), "arrolio_detect_dialect", text).decode("utf-8")


def format_model_language(text: str) -> str:
    """Parses a model-language document and returns its canonical projection."""
    return _call_text(_load(), "arrolio_format_model_language", text).decode("utf-8")


class Pipeline:
    """A loaded flavor pipeline reused across calls (``arrolio_pipeline_new``)."""

    def __init__(self, flavor_dir: str, options: OptionValue = None) -> None:
        lib = _load()
        handle = lib.arrolio_pipeline_new(_encode(flavor_dir), _options_json(options))
        if not handle:
            raise ArrolioError(_last_error(lib) or "could not load flavor")
        self._lib = lib
        self._handle: Optional[int] = handle

    def _call(self, name: str, xml: str) -> bytes:
        if not self._handle:
            raise ArrolioError("pipeline is closed")
        buf = _ArrolioBuffer()
        code = getattr(self._lib, name)(
            self._handle, _encode(xml), ctypes.byref(buf)
        )
        _check(self._lib, code)
        return _take_buffer(self._lib, buf)

    def layout_json(self, xml: str) -> str:
        return self._call("arrolio_pipeline_layout_json", xml).decode("utf-8")

    def pps_json(self, xml: str) -> str:
        return self._call("arrolio_pipeline_pps_json", xml).decode("utf-8")

    def diagnostics_json(self, xml: str) -> str:
        return self._call("arrolio_pipeline_diagnostics_json", xml).decode("utf-8")

    def content_json(self, xml: str) -> str:
        return self._call("arrolio_pipeline_content_json", xml).decode("utf-8")

    def render_pdf(self, xml: str) -> bytes:
        return self._call("arrolio_pipeline_render_pdf", xml)

    def render_svg_pages(self, xml: str) -> List[str]:
        return json.loads(
            self._call("arrolio_pipeline_render_svg_pages", xml).decode("utf-8")
        )

    def render_html(self, xml: str) -> str:
        return self._call("arrolio_pipeline_render_html", xml).decode("utf-8")

    def render_epub(self, xml: str) -> bytes:
        return self._call("arrolio_pipeline_render_epub", xml)

    def close(self) -> None:
        if self._handle:
            self._lib.arrolio_pipeline_free(self._handle)
            self._handle = None

    def __enter__(self) -> "Pipeline":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass
