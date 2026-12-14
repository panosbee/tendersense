"""Regression guard: session isolation (incident 6/10 — «μικτή κατάσταση»!)."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FE = ROOT / "frontend"


def test_nav_cache_is_token_bound() -> None:
    nav = (FE / "static" / "js" / "nav.js").read_text(encoding="utf-8")
    assert "parsed.tok === curTok.slice(-12)" in nav, (
        "Το ts_me_cache ΠΡΕΠΕΙ να είναι δεμένο με το τρέχον token — αλλιώς "
        "ο επόμενος χρήστης βλέπει το sidebar του προηγούμενου!")
    assert "tok: token.slice(-12)" in nav


def test_tslogout_helper_and_legacy_migration() -> None:
    api = (FE / "static" / "js" / "api.js").read_text(encoding="utf-8")
    assert "function tsLogout" in api
    assert "window.tsLogout" in api
    assert "/api/auth/logout" in api, "Server-side revocation λείπει"
    assert "indexOf('ts_') === 0" in api, "Καθαρισμός ΟΛΩΝ των ts_* λείπει"
    assert "sessionStorage.clear" in api, "Session storage δεν καθαρίζεται"
    assert "!JSON.parse(_legacyMc).tok" in api, "Legacy migration λείπει"


def test_no_bare_logout_links() -> None:
    """ΚΑΝΕΝΑ html δεν επιτρέπεται να σβήνει ΜΟΝΟ το ts_token στο logout."""
    bad = []
    for p in FE.glob("*.html"):
        t = p.read_text(encoding="utf-8", errors="ignore")
        if "removeItem('ts_token'); window.location='/'" in t:
            bad.append(p.name)
    assert not bad, f"Bare logout (χωρίς καθάρισμα cache) σε: {bad} — χρησιμοποίησε tsLogout()!"


def test_login_pages_clear_foreign_session() -> None:
    for name in ("index.html", "login.html"):
        t = (FE / name).read_text(encoding="utf-8")
        assert "indexOf('ts_') === 0" in t, name
        assert "sessionStorage.clear" in t, name
        assert "cache: 'no-store'" in t, name
