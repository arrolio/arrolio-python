# arrolio (Python)

Python runtime for the Arrolio paged-media engine
(https://github.com/arrolio/arrolio-python). The wheel vendors the
`libarrolio` C ABI cdylib built from the pinned `arrolio/arrolio-rs`
engine (libleptris linked statically) and calls it through ctypes — no
compiler or Rust toolchain is needed at install time.

```python
import arrolio

layout = arrolio.layout_json(xml, "/path/to/flavor")
pdf = arrolio.render_pdf(xml, "/path/to/flavor")
svgs = arrolio.render_svg_pages(xml, "/path/to/flavor")

with arrolio.Pipeline("/path/to/flavor", {"metadata": {"lang": "en"}}) as p:
    layout = p.layout_json(xml)
```

`options` is an optional mapping or JSON string: `input_path`,
`extra_image_dirs`, `logo_path`, `strict`, `max_passes`, `metadata`,
`conformance`, `flavor` (in-memory flavor sources).

Functions: `layout_json`, `pps_json`, `diagnostics_json`, `content_json`,
`render_pdf`, `render_svg_pages`, `render_html`, `render_epub`,
`validate_json`, `detect_dialect`, `format_model_language`,
`engine_version`, `Pipeline`, `ArrolioError`.

License: BSD-2-Clause.
