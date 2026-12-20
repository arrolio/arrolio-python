"""Behavioural tests for the arrolio Python runtime (C ABI over ctypes).

The flavor fixtures live in the repository under
crates/arrolio/tests/fixtures; the tests are replayed by the PyPI audit job
against the published wheel.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import arrolio
from arrolio import ArrolioError, Pipeline

FIXTURES = Path(__file__).resolve().parent / "fixtures"
FLAVOR_DIR = FIXTURES


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def xml() -> str:
    return _read(FIXTURES / "sample.xml")


@pytest.fixture(scope="module")
def flavor_dir() -> str:
    return str(FLAVOR_DIR)


def test_engine_version() -> None:
    assert arrolio.engine_version()
    assert arrolio.__version__


def test_one_shot_artifacts(xml: str, flavor_dir: str) -> None:
    layout = arrolio.layout_json(xml, flavor_dir)
    assert '"schema": "arrolio.psm"' in layout

    pps = arrolio.pps_json(xml, flavor_dir)
    assert pps.strip()

    diagnostics = arrolio.diagnostics_json(xml, flavor_dir)
    assert "arrolio.diagnostics" in diagnostics

    content = arrolio.content_json(xml, flavor_dir)
    assert "arrolio.content" in content

    pdf = arrolio.render_pdf(xml, flavor_dir)
    assert pdf.startswith(b"%PDF-")

    svgs = arrolio.render_svg_pages(xml, flavor_dir)
    assert isinstance(svgs, list) and svgs
    assert "<svg" in svgs[0]

    html = arrolio.render_html(xml, flavor_dir)
    assert "<html" in html

    epub = arrolio.render_epub(xml, flavor_dir)
    assert epub.startswith(b"PK")


def test_pipeline_handle_matches_one_shot(xml: str, flavor_dir: str) -> None:
    with Pipeline(flavor_dir, {"metadata": {"title": "Sample"}}) as pipeline:
        assert pipeline.layout_json(xml) == arrolio.layout_json(
            xml, flavor_dir, {"metadata": {"title": "Sample"}}
        )
        assert pipeline.render_pdf(xml).startswith(b"%PDF-")
        assert pipeline.render_svg_pages(xml)
        assert "arrolio.pps" in pipeline.pps_json(xml)
        assert "arrolio.diagnostics" in pipeline.diagnostics_json(xml)
        assert "arrolio.content" in pipeline.content_json(xml)
        assert "<html" in pipeline.render_html(xml)
        assert pipeline.render_epub(xml).startswith(b"PK")
    with pytest.raises(ArrolioError):
        pipeline.layout_json(xml)


def test_in_memory_flavor_sources(xml: str) -> None:
    options = {
        "flavor": {
            "name": "sample",
            "layout_spec": _read(FLAVOR_DIR / "layout_spec.yml"),
            "adapter_rules": _read(FLAVOR_DIR / "adapter_rules.yml"),
            "flow_rules": _read(FLAVOR_DIR / "flow_rules.yml"),
        }
    }
    layout = arrolio.layout_json(xml, "", options)
    assert '"schema": "arrolio.psm"' in layout
    pdf = arrolio.render_pdf(xml, "", json.dumps(options))
    assert pdf.startswith(b"%PDF-")


def test_options_validation_and_errors(xml: str, flavor_dir: str) -> None:
    with pytest.raises(ArrolioError) as excinfo:
        arrolio.layout_json(xml, flavor_dir, {"unknown_option": True})
    assert "unknown option" in str(excinfo.value)

    with pytest.raises(ArrolioError):
        arrolio.layout_json(xml, "/nonexistent/arrolio-flavor")

    with pytest.raises(ArrolioError):
        Pipeline("/nonexistent/arrolio-flavor")


def test_conformance_option(xml: str, flavor_dir: str) -> None:
    pdf = arrolio.render_pdf(xml, flavor_dir, {"conformance": "pdfa-4"})
    assert pdf.startswith(b"%PDF-")
    assert b"pdfaid" in pdf


def test_model_language_and_validation() -> None:
    assert arrolio.detect_dialect("psm\n") == "psm"
    assert arrolio.detect_dialect("  # note\npps\n") == "pps"
    with pytest.raises(ArrolioError):
        arrolio.detect_dialect("not-a-dialect")

    summary = arrolio.validate_json(
        json.dumps(
            {
                "schema": "arrolio.content",
                "schema_version": "0.1.0",
                "meta": {},
                "body": [],
            }
        )
    )
    assert summary == {
        "schema": "arrolio.content",
        "schema_version": "0.1.0",
        "kind": "content",
    }
