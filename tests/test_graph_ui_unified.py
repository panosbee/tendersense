"""Static UI contract: /graph must expose the unified graph, not only legacy."""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "frontend" / "graph.html").read_text(encoding="utf-8")
JS = (ROOT / "frontend" / "static" / "js" / "graph.js").read_text(encoding="utf-8")


def test_unified_panel_is_before_legacy_project_view():
    assert HTML.index('id="unified-graph-panel"') < HTML.index("Project Lifecycle")


def test_unified_panel_has_entity_and_path_controls():
    for element in ("unified-quality", "unified-model", "unified-entity",
                    "unified-entity-result", "unified-src", "unified-dst",
                    "unified-path-result", "unified-preview",
                    "unified-preview-company", "unified-preview-result",
                    "unified-brief", "unified-brief-items", "unified-brief-context", "unified-brief-period"):
        assert f'id="{element}"' in HTML


def test_js_calls_unified_endpoints():
    assert "/api/graph/unified/quality" in JS
    assert "/api/graph/unified/entity/" in JS
    assert "/api/graph/unified/path?" in JS
    assert "/api/graph/unified/model" in JS
    assert "/api/graph/unified/preview?" in JS
    assert "/api/graph/unified/preview/feedback" in JS
    assert "/api/graph/unified/brief" in JS
    assert "/api/graph/unified/evidence/feedback" in JS
    assert "loadUnifiedQuality()" in JS
    assert "loadUnifiedModel()" in JS
    assert "loadUnifiedPreview" in JS
    assert "loadUnifiedBrief()" in JS
    assert "Χρήσιμο" in HTML
    assert "Δεν είναι ακριβές" in HTML
    assert "loadUnifiedEntity" in JS
    assert "loadUnifiedPath" in JS


def test_legacy_graph_remains_available_but_labeled():
    assert "legacy project graph" in HTML
    assert "await tsApi('/api/graph' + buildQuery())" in JS


def test_graph_asset_is_cache_busted_to_new_logic():
    assert "graph.js?v=20261028-graph4" in HTML
