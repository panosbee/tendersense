"""Tests: browser extension manifest (static, no network)."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "extension"


def test_manifest_is_valid_mv3():
    data = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    assert data["manifest_version"] == 3
    assert data["name"] and data["version"]
    assert data["action"]["default_popup"] == "popup.html"


def test_popup_files_exist():
    for name in ("popup.html", "popup.js", "styles.css"):
        assert (ROOT / name).is_file(), name


def test_host_permissions_cover_tendersense():
    data = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    hosts = " ".join(data.get("host_permissions") or [])
    assert "tendersense.gr" in hosts


def test_no_broad_host_permissions():
    data = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    for host in data.get("host_permissions") or []:
        assert host.startswith("https://")
        assert "<all_urls>" not in host


def test_popup_uses_api_key_header():
    js = (ROOT / "popup.js").read_text(encoding="utf-8")
    assert "X-API-Key" in js
    assert "/api/v1/search" in js
    assert "chrome.storage.local" in js


def test_popup_has_no_eval():
    js = (ROOT / "popup.js").read_text(encoding="utf-8")
    assert "eval(" not in js
    assert "innerHTML = row." not in js


def test_readme_exists():
    assert (ROOT / "README.md").is_file()
