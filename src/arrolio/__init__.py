"""arrolio — Python runtime for the Arrolio paged-media engine.

Layout, diagnostics and PDF/SVG/HTML/EPUB rendering through the arrolio C
ABI (the same Rust engine as the CLI, WebAssembly, Ruby and Rust runtimes).

    import arrolio

    flavor = arrolio.Flavor.from_directory("/path/to/flavor")
    layout = arrolio.layout_json(xml, flavor)
    pdf = arrolio.render_pdf(xml, flavor, conformance="pdfa4")

    with arrolio.Pipeline(flavor, metadata=arrolio.Metadata(title="Sample")) as p:
        layout = p.layout_json(xml)
"""

from ._ffi import (
    ArrolioError,
    Flavor,
    Metadata,
    Pipeline,
    content_json,
    detect_dialect,
    diagnostics_json,
    engine_version,
    format_model_language,
    layout_json,
    pps_json,
    render_epub,
    render_html,
    render_pdf,
    render_svg_pages,
    validate_json,
)

try:
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as _version

    __version__ = _version("arrolio")
except PackageNotFoundError:  # running from a source checkout
    __version__ = "0.0.0.dev0"

__all__ = [
    "ArrolioError",
    "Flavor",
    "Metadata",
    "Pipeline",
    "content_json",
    "detect_dialect",
    "diagnostics_json",
    "engine_version",
    "format_model_language",
    "layout_json",
    "pps_json",
    "render_epub",
    "render_html",
    "render_pdf",
    "render_svg_pages",
    "validate_json",
    "__version__",
]
