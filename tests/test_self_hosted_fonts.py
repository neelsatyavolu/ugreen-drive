"""Fonts come from the Drive itself, not Google Fonts.

A cross-origin font stylesheet blocked first paint on two extra connections
(fonts.googleapis.com, then fonts.gstatic.com), and Geist Mono was only fetched
once text needed it, ~800 ms into a cold load.
"""

from __future__ import annotations

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
PAGES = ("index.html", "share.html", "cli-authorize.html")


def test_pages_do_not_load_google_fonts():
    for page in PAGES:
        html = (STATIC / page).read_text(encoding="utf-8")
        assert "fonts.googleapis.com" not in html, page
        assert "fonts.gstatic.com" not in html, page


def test_every_font_face_points_at_a_bundled_file():
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    urls = re.findall(r'url\("(fonts/[^"]+\.woff2)"\)', css)
    assert len(urls) == 4
    for url in urls:
        data = (STATIC / url).read_bytes()
        assert data[:4] == b"wOF2", url
    for family in ("Lexend", "Geist Mono"):
        assert f'font-family: "{family}"' in css
    assert "font-display: swap" in css


def test_preloads_match_the_font_face_urls_and_licenses_ship():
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    for page in PAGES:
        html = (STATIC / page).read_text(encoding="utf-8")
        for href in re.findall(r'<link rel="preload" href="/assets/(fonts/[^"]+)" as="font"[^>]*crossorigin', html):
            assert f'url("{href}")' in css, (page, href)
            assert (STATIC / href).is_file()
    assert (STATIC / "fonts" / "Lexend-OFL.txt").is_file()
    assert (STATIC / "fonts" / "GeistMono-OFL.txt").is_file()


def test_cli_page_csp_allows_only_our_own_fonts():
    import main

    csp = main._CLI_PAGE_HEADERS["Content-Security-Policy"]
    assert "font-src 'self'" in csp
    assert "googleapis" not in csp and "gstatic" not in csp
