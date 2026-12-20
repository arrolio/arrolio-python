# arrolio (Python)

Python runtime for the Arrolio paged-media engine
(https://github.com/arrolio/arrolio-python). The wheel vendors the
`libarrolio` C ABI cdylib built from the pinned `arrolio/arrolio-rs`
engine (libleptris linked statically) and calls it through ctypes — no
compiler or Rust toolchain is needed at install time.

Specifications (RS 1000–1004): https://www.arrolio.org/docs/

```python
import arrolio

flavor = arrolio.Flavor.from_directory("/path/to/flavor")
# or in memory:
# flavor = arrolio.Flavor(layout_spec=..., adapter_rules=..., flow_rules=..., name="sample")

layout = arrolio.layout_json(xml, flavor)
pdf = arrolio.render_pdf(xml, flavor, conformance="pdfa4")
svgs = arrolio.render_svg_pages(xml, flavor)

with arrolio.Pipeline(
    flavor,
    metadata=arrolio.Metadata(title="Sample", lang="en"),
) as pipeline:
    layout = pipeline.layout_json(xml)
    pdf = pipeline.render_pdf(xml)
```

Entry points: `layout_json`, `pps_json`, `diagnostics_json`,
`content_json`, `render_pdf`, `render_svg_pages`, `render_html`,
`render_epub`, `validate_json`, `detect_dialect`,
`format_model_language`, `engine_version`.

Types: `Flavor` (in-memory layout specification, or a flavor directory
path accepted anywhere a `Flavor` is), `Metadata` (document metadata),
`Pipeline` (a loaded flavor reused across calls, context manager),
`ArrolioError`.

Keyword options on every entry point and `Pipeline`: `input_path`,
`extra_image_dirs`, `logo_path`, `strict`, `max_passes`, `metadata`,
`conformance` (`pdfa4`, `pdfa4f`, `pdfa4e`, `pdfua2`, `wtpdf1r`,
`wtpdf1a`).

License: BSD-2-Clause.
