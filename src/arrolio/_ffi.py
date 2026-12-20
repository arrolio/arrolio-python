"""ctypes binding to the arrolio C ABI (the `libarrolio` cdylib).

Every call goes through the C ABI in ``crates/arrolio-ffi/include/arrolio.h``:
JSON-level functions plus an opaque pipeline handle. The shared library is
loaded from the packaged ``arrolio/lib`` directory (vendored by
``scripts/vendor_engine.sh``), from ``ARROLIO_LIBRARY_PATH`` when set, or
from the system search path.

The public surface is typed: :class:`Flavor` (in-memory flavor
configuration, or a flavor directory path), :class:`Metadata`, and
:class:`Pipeline` (a loaded flavor reused across calls), with explicit
keyword arguments for every engine option.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import json
import os
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Union

StrPath = Union[str, os.PathLike]
FlavorArg = Union[str, os.PathLike, "Flavor"]
MetadataArg = Union["Metadata", Mapping[str, Any]]


class ArrolioError(RuntimeError):
    """Error raised by the arrolio engine (the C ABI's `arrolio_last_error`)."""

    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Flavor:
    """In-memory flavor configuration (LayoutSpec + adapter/flow rules)."""

    layout_spec: str
    adapter_rules: str
    flow_rules: str
    name: str = ""

    @classmethod
    def from_directory(cls, directory: StrPath, *, name: str | None = None) -> Flavor:
        """Loads ``layout_spec.yml``, ``adapter_rules.yml`` and ``flow_rules.yml``."""
        path = Path(os.fspath(directory)).expanduser().resolve()
        return cls(
            name=path.name if name is None else name,
            layout_spec=(path / "layout_spec.yml").read_text(encoding="utf-8"),
            adapter_rules=(path / "adapter_rules.yml").read_text(encoding="utf-8"),
            flow_rules=(path / "flow_rules.yml").read_text(encoding="utf-8"),
        )


@dataclass(frozen=True)
class Metadata:
    """Document metadata merged into the layout pass."""

    title: str | None = None
    author: str | None = None
    lang: str | None = None
    direction: str | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)

    def entries(self) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        for key, value in (
            ("title", self.title),
            ("author", self.author),
            ("lang", self.lang),
            ("direction", self.direction),
        ):
            if value is not None:
                payload[key] = value
        payload.update(self.extra)
        return payload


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

_lib: ctypes.CDLL | None = None


def _candidate_names() -> list[str]:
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


def _encode(value: str | None) -> bytes | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        return value
    return str(value).encode("utf-8")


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


def _call_text(lib: ctypes.CDLL, name: str, text: str) -> bytes:
    buf = _ArrolioBuffer()
    code = getattr(lib, name)(_encode(text), ctypes.byref(buf))
    _check(lib, code)
    return _take_buffer(lib, buf)


def _flavor_payload(flavor: Flavor) -> dict[str, Any]:
    return {
        "name": flavor.name,
        "layout_spec": flavor.layout_spec,
        "adapter_rules": flavor.adapter_rules,
        "flow_rules": flavor.flow_rules,
    }


def _metadata_payload(metadata: MetadataArg) -> dict[str, Any]:
    if isinstance(metadata, Metadata):
        return metadata.entries()
    if isinstance(metadata, Mapping):
        return dict(metadata)
    raise TypeError("metadata must be an arrolio.Metadata or a mapping")


def _prepare(
    flavor: FlavorArg,
    *,
    input_path: StrPath | None = None,
    extra_image_dirs: Iterable[StrPath] = (),
    logo_path: StrPath | None = None,
    strict: bool = False,
    max_passes: int | None = None,
    metadata: MetadataArg | None = None,
    conformance: str | None = None,
) -> tuple[str, bytes | None]:
    """Validates the flavor and options and builds the FFI JSON payload."""
    payload: dict[str, Any] = {}
    if isinstance(flavor, Flavor):
        flavor_dir = ""
        payload["flavor"] = _flavor_payload(flavor)
    elif isinstance(flavor, (str, os.PathLike)):
        flavor_dir = os.fspath(flavor)
    else:
        raise TypeError(
            "flavor must be an arrolio.Flavor, a flavor directory path or a PathLike"
        )
    if input_path is not None:
        payload["input_path"] = os.fspath(input_path)
    extra_dirs = [os.fspath(directory) for directory in extra_image_dirs]
    if extra_dirs:
        payload["extra_image_dirs"] = extra_dirs
    if logo_path is not None:
        payload["logo_path"] = os.fspath(logo_path)
    if strict:
        payload["strict"] = True
    if max_passes is not None:
        payload["max_passes"] = int(max_passes)
    if metadata is not None:
        payload["metadata"] = _metadata_payload(metadata)
    if conformance is not None:
        payload["conformance"] = str(conformance)
    options_json = (
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
        if payload
        else None
    )
    return flavor_dir, options_json


class Pipeline:
    """A loaded flavor pipeline reused across calls (``arrolio_pipeline_new``).

    Accepts an :class:`arrolio.Flavor` (in-memory) or a flavor directory
    path, plus the same keyword options as the module-level functions.
    """

    def __init__(
        self,
        flavor: FlavorArg,
        *,
        input_path: StrPath | None = None,
        extra_image_dirs: Iterable[StrPath] = (),
        logo_path: StrPath | None = None,
        strict: bool = False,
        max_passes: int | None = None,
        metadata: MetadataArg | None = None,
        conformance: str | None = None,
    ) -> None:
        lib = _load()
        flavor_dir, options_json = _prepare(
            flavor,
            input_path=input_path,
            extra_image_dirs=extra_image_dirs,
            logo_path=logo_path,
            strict=strict,
            max_passes=max_passes,
            metadata=metadata,
            conformance=conformance,
        )
        handle = lib.arrolio_pipeline_new(
            _encode(flavor_dir),
            options_json,
        )
        if not handle:
            raise ArrolioError(_last_error(lib) or "could not load flavor")
        self._lib = lib
        self._handle: int | None = handle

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
        """Canonical PSM ``layout.json`` artifact."""
        return self._call("arrolio_pipeline_layout_json", xml).decode("utf-8")

    def pps_json(self, xml: str) -> str:
        """Canonical PPS artifact."""
        return self._call("arrolio_pipeline_pps_json", xml).decode("utf-8")

    def diagnostics_json(self, xml: str) -> str:
        """Canonical ``diagnostics.json`` artifact."""
        return self._call("arrolio_pipeline_diagnostics_json", xml).decode("utf-8")

    def content_json(self, xml: str) -> str:
        """Canonical ``content.json`` artifact."""
        return self._call("arrolio_pipeline_content_json", xml).decode("utf-8")

    def render_pdf(self, xml: str) -> bytes:
        """Multi-page PDF bytes."""
        return self._call("arrolio_pipeline_render_pdf", xml)

    def render_svg_pages(self, xml: str) -> list[str]:
        """SVG preview documents, one per page."""
        return json.loads(
            self._call("arrolio_pipeline_render_svg_pages", xml).decode("utf-8")
        )

    def render_html(self, xml: str) -> str:
        """Fixed-layout HTML5 document."""
        return self._call("arrolio_pipeline_render_html", xml).decode("utf-8")

    def render_epub(self, xml: str) -> bytes:
        """Fixed-layout EPUB 3 bytes."""
        return self._call("arrolio_pipeline_render_epub", xml)

    def close(self) -> None:
        """Releases the native pipeline handle."""
        if self._handle:
            self._lib.arrolio_pipeline_free(self._handle)
            self._handle = None

    def __enter__(self) -> Pipeline:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass


def engine_version() -> str:
    """Engine crate version (e.g. ``"0.1.0"``)."""
    raw = _load().arrolio_version()
    return raw.decode("utf-8") if raw else ""


def layout_json(
    xml: str,
    flavor: FlavorArg,
    *,
    input_path: StrPath | None = None,
    extra_image_dirs: Iterable[StrPath] = (),
    logo_path: StrPath | None = None,
    strict: bool = False,
    max_passes: int | None = None,
    metadata: MetadataArg | None = None,
    conformance: str | None = None,
) -> str:
    """Runs the flavor pipeline and returns the canonical PSM ``layout.json``."""
    with Pipeline(
        flavor,
        input_path=input_path,
        extra_image_dirs=extra_image_dirs,
        logo_path=logo_path,
        strict=strict,
        max_passes=max_passes,
        metadata=metadata,
        conformance=conformance,
    ) as pipeline:
        return pipeline.layout_json(xml)


def pps_json(
    xml: str,
    flavor: FlavorArg,
    *,
    input_path: StrPath | None = None,
    extra_image_dirs: Iterable[StrPath] = (),
    logo_path: StrPath | None = None,
    strict: bool = False,
    max_passes: int | None = None,
    metadata: MetadataArg | None = None,
    conformance: str | None = None,
) -> str:
    """Runs the flavor pipeline and returns the canonical PPS artifact."""
    with Pipeline(
        flavor,
        input_path=input_path,
        extra_image_dirs=extra_image_dirs,
        logo_path=logo_path,
        strict=strict,
        max_passes=max_passes,
        metadata=metadata,
        conformance=conformance,
    ) as pipeline:
        return pipeline.pps_json(xml)


def diagnostics_json(
    xml: str,
    flavor: FlavorArg,
    *,
    input_path: StrPath | None = None,
    extra_image_dirs: Iterable[StrPath] = (),
    logo_path: StrPath | None = None,
    strict: bool = False,
    max_passes: int | None = None,
    metadata: MetadataArg | None = None,
    conformance: str | None = None,
) -> str:
    """Runs the flavor pipeline and returns ``diagnostics.json``."""
    with Pipeline(
        flavor,
        input_path=input_path,
        extra_image_dirs=extra_image_dirs,
        logo_path=logo_path,
        strict=strict,
        max_passes=max_passes,
        metadata=metadata,
        conformance=conformance,
    ) as pipeline:
        return pipeline.diagnostics_json(xml)


def content_json(
    xml: str,
    flavor: FlavorArg,
    *,
    input_path: StrPath | None = None,
    extra_image_dirs: Iterable[StrPath] = (),
    logo_path: StrPath | None = None,
    strict: bool = False,
    max_passes: int | None = None,
    metadata: MetadataArg | None = None,
    conformance: str | None = None,
) -> str:
    """Converts flavor XML to the Content model and returns ``content.json``."""
    with Pipeline(
        flavor,
        input_path=input_path,
        extra_image_dirs=extra_image_dirs,
        logo_path=logo_path,
        strict=strict,
        max_passes=max_passes,
        metadata=metadata,
        conformance=conformance,
    ) as pipeline:
        return pipeline.content_json(xml)


def render_pdf(
    xml: str,
    flavor: FlavorArg,
    *,
    input_path: StrPath | None = None,
    extra_image_dirs: Iterable[StrPath] = (),
    logo_path: StrPath | None = None,
    strict: bool = False,
    max_passes: int | None = None,
    metadata: MetadataArg | None = None,
    conformance: str | None = None,
) -> bytes:
    """Renders flavor XML to multi-page PDF bytes.

    ``conformance`` selects a PDF conformance claim (``pdfa4``, ``pdfa4f``,
    ``pdfa4e``, ``pdfua2``, ``wtpdf1r``, ``wtpdf1a``).
    """
    with Pipeline(
        flavor,
        input_path=input_path,
        extra_image_dirs=extra_image_dirs,
        logo_path=logo_path,
        strict=strict,
        max_passes=max_passes,
        metadata=metadata,
        conformance=conformance,
    ) as pipeline:
        return pipeline.render_pdf(xml)


def render_svg_pages(
    xml: str,
    flavor: FlavorArg,
    *,
    input_path: StrPath | None = None,
    extra_image_dirs: Iterable[StrPath] = (),
    logo_path: StrPath | None = None,
    strict: bool = False,
    max_passes: int | None = None,
    metadata: MetadataArg | None = None,
    conformance: str | None = None,
) -> list[str]:
    """Renders the PPS pages as SVG preview documents."""
    with Pipeline(
        flavor,
        input_path=input_path,
        extra_image_dirs=extra_image_dirs,
        logo_path=logo_path,
        strict=strict,
        max_passes=max_passes,
        metadata=metadata,
        conformance=conformance,
    ) as pipeline:
        return pipeline.render_svg_pages(xml)


def render_html(
    xml: str,
    flavor: FlavorArg,
    *,
    input_path: StrPath | None = None,
    extra_image_dirs: Iterable[StrPath] = (),
    logo_path: StrPath | None = None,
    strict: bool = False,
    max_passes: int | None = None,
    metadata: MetadataArg | None = None,
    conformance: str | None = None,
) -> str:
    """Renders the flavor pipeline as a fixed-layout HTML5 document."""
    with Pipeline(
        flavor,
        input_path=input_path,
        extra_image_dirs=extra_image_dirs,
        logo_path=logo_path,
        strict=strict,
        max_passes=max_passes,
        metadata=metadata,
        conformance=conformance,
    ) as pipeline:
        return pipeline.render_html(xml)


def render_epub(
    xml: str,
    flavor: FlavorArg,
    *,
    input_path: StrPath | None = None,
    extra_image_dirs: Iterable[StrPath] = (),
    logo_path: StrPath | None = None,
    strict: bool = False,
    max_passes: int | None = None,
    metadata: MetadataArg | None = None,
    conformance: str | None = None,
) -> bytes:
    """Packages the flavor pipeline as a fixed-layout EPUB 3."""
    with Pipeline(
        flavor,
        input_path=input_path,
        extra_image_dirs=extra_image_dirs,
        logo_path=logo_path,
        strict=strict,
        max_passes=max_passes,
        metadata=metadata,
        conformance=conformance,
    ) as pipeline:
        return pipeline.render_epub(xml)


def validate_json(text: str) -> dict[str, str]:
    """Validates a JSON model document; returns ``{schema, schema_version, kind}``."""
    raw = _call_text(_load(), "arrolio_validate_json", text)
    return json.loads(raw.decode("utf-8"))


def detect_dialect(text: str) -> str:
    """Returns the model-language dialect keyword (``psm``/``pps``/``layoutspec``)."""
    return _call_text(_load(), "arrolio_detect_dialect", text).decode("utf-8")


def format_model_language(text: str) -> str:
    """Parses a model-language document and returns its canonical projection."""
    return _call_text(_load(), "arrolio_format_model_language", text).decode("utf-8")
