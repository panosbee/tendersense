#!/usr/bin/env python3
"""md → PDF (styled vendor documents) — playwright chromium.

Χρήση (στον server):
    .venv/bin/python scripts/md_to_pdf.py docs/security/external/01_*.md ...
Τα PDF γράφονται στον υποφάκελο pdf/ του ίδιου directory με το πρώτο .md.

Σχεδίαση: enterprise look (A4, επικεφαλίδες με accent, styled tables,
footer «TenderSense OS — Confidential»). Καμία εξάρτηση από headless
Chromium flags πέραν του playwright (υπάρχει στο σύστημα).
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

CSS = """
@page { size: A4; }
body { font-family: 'Segoe UI', 'Helvetica Neue', Arial, sans-serif;
       font-size: 10.5pt; color: #1e293b; line-height: 1.55; }
h1 { font-size: 20pt; color: #0f172a; border-bottom: 3px solid #4f46e5;
     padding-bottom: 8px; margin-bottom: 6px; }
h2 { font-size: 14pt; color: #4338ca; margin-top: 24px;
     border-bottom: 1px solid #e2e8f0; padding-bottom: 4px; }
h3 { font-size: 12pt; color: #0f172a; margin-top: 16px; }
table { border-collapse: collapse; width: 100%; margin: 10px 0;
        font-size: 9.5pt; }
th { background: #eef2ff; color: #3730a3; text-align: left;
     padding: 6px 9px; border: 1px solid #c7d2fe; }
td { padding: 6px 9px; border: 1px solid #e2e8f0; vertical-align: top; }
code { background: #f1f5f9; padding: 1px 5px; border-radius: 4px;
       font-size: 9pt; }
pre { background: #0f172a; color: #e2e8f0; padding: 10px 12px;
      border-radius: 8px; font-size: 8.5pt; white-space: pre-wrap;
      word-break: break-word; }
blockquote { border-left: 4px solid #818cf8; background: #f8fafc;
             margin: 8px 0; padding: 6px 14px; color: #475569; }
hr { border: none; border-top: 1px solid #e2e8f0; margin: 18px 0; }
a { color: #4f46e5; text-decoration: none; }
ul, ol { margin: 6px 0 6px 6px; }
li { margin: 3px 0; }
"""

FOOTER = "TenderSense OS — Confidential"


async def convert(playwright, md_path: Path, pdf_dir: Path) -> bool:
    from markdown_it import MarkdownIt

    md = MarkdownIt("commonmark", {"html": False})
    md.enable("table").enable("strikethrough")
    body = md.render(md_path.read_text(encoding="utf-8"))
    html = (
        "<!doctype html><html lang='el'><head><meta charset='utf-8'>"
        f"<style>{CSS}</style></head><body>{body}"
        f"<div style='position:fixed;bottom:-10mm;right:0;font-size:7.5pt;"
        f"color:#94a3b8'>{FOOTER}</div></body></html>"
    )
    out = pdf_dir / (md_path.stem + ".pdf")
    browser = await playwright.chromium.launch()
    try:
        page = await browser.new_page()
        await page.set_content(html, wait_until="load")
        await page.pdf(
            path=str(out), format="A4", print_background=True,
            margin={"top": "16mm", "bottom": "16mm",
                    "left": "15mm", "right": "15mm"},
            display_header_footer=True,
            header_template="<div></div>",
            footer_template=(
                f"<div style='font-size:7.5pt;color:#94a3b8;width:100%;"
                f"padding:0 15mm;display:flex;justify-content:space-between'>"
                f"<span>{FOOTER}</span>"
                f"<span class='pageNumber'></span>"
                f"<span class='totalPages'></span></div>"),
        )
    finally:
        await browser.close()
    print(f"OK: {out}")
    return True


async def main() -> int:
    from playwright.async_api import async_playwright

    args = [a for a in sys.argv[1:] if a.lower().endswith(".md")]
    if not args:
        print("usage: md_to_pdf.py <file.md> [...]")
        return 1
    pdf_dir = Path(args[0]).resolve().parent / "pdf"
    pdf_dir.mkdir(exist_ok=True)
    ok = 0
    async with async_playwright() as pw:
        for a in args:
            p = Path(a)
            if p.exists():
                await convert(pw, p, pdf_dir)
                ok += 1
    print(f"Σύνολο: {ok}/{len(args)} PDF → {pdf_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
