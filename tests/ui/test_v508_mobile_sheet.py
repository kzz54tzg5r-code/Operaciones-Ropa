"""Regression for grouped mobile tables. No production credentials or data."""
import os
import re
import shutil
from html.parser import HTMLParser
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "web"
INDEX = (WEB / "index.html").read_text()
LEGACY = (ROOT / "v273_mobile_table_headers_patch.py").read_text()


class Styles(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.in_style = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "style":
            self.in_style = True
            self.parts.append("<style>")
        elif tag == "link" and attrs.get("rel") == "stylesheet":
            path = WEB / attrs.get("href", "").split("?")[0].rsplit("/", 1)[-1]
            if path.is_file():
                self.parts.append("<style>" + path.read_text() + "</style>")

    def handle_data(self, data):
        if self.in_style:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "style":
            self.in_style = False
            self.parts.append("</style>")


def fixture():
    styles = Styles()
    styles.feed(INDEX)
    legacy_css = re.search(r'<style id="v273-mobile-table-headers-css">[\s\S]*?</style>', LEGACY).group()
    legacy_js = re.search(r'<script id="v273-mobile-table-headers-js">([\s\S]*?)</script>', LEGACY).group(1)
    filters = re.search(r'(<div id="operativoPeriodBar"[\s\S]*?)<div id="operativoDynamicContent">', INDEX).group(1)
    headers = ["Ranking", "Tienda", "Dev Pzs", "Muertos", "Probador", "Cajas",
               "Pend. Ant.", "Total pzs", "Recorridos realizados", "Acondicionado",
               "Ubicado", "% Acond.", "% Ubicado", "Pendiente de acondicionar",
               "Pendiente de ubicar", "Score"]
    stores = ["Arco Norte", "Querétaro", "Vallejo", "Veracruz", "Ixtapaluca", "Centro",
              "Puebla", "Miravalle", "Toluca", "Aguascalientes", "Atemajac", "Ecatepec",
              "Iztapalapa", "León", "Naucalpan", "Olivar", "Puebla Sur"]
    rows = []
    for i, store in enumerate(stores):
        values = [f"#{i+1}", store, "10,423", "0", "189", "0", "14,803", "31,118",
                  "50", "1,730", "13,844", "90.8%", "89.0%", "1,328", "13,806", "95%"]
        rows.append("<tr>" + "".join(f"<td><b>{v}</b></td>" for v in values) + "</tr>")
    table = ('<div class="tablewrap"><table class="table ops-zero-table"><thead><tr>'
             + "".join(f"<th>{v}</th>" for v in headers) + "</tr></thead><tbody>"
             + "".join(rows) + "</tbody></table></div>")
    return ('<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">'
            + "".join(styles.parts) + legacy_css
            + '</head><body class="or-ui-v501 or-ui-v500 or363-navigation or410-ui or356-center-active">'
            '<div id="appView"><div class="shell"><main class="main"><div id="page-operativo" class="page active">'
            + filters + '<div id="operativoDynamicContent"><div class="ocl-original">'
            + table + '</div></div></div></main></div></div><script>'
            + (WEB / "detalle_operativo_opcion1_v365.js").read_text() + '</script><script>'
            + (WEB / "ui_mobile_v503.js").read_text() + '</script><script>' + legacy_js
            + '</script></body></html>')


def test_grouped_table_mobile_is_not_compressed_and_can_scroll():
    with sync_playwright() as pw:
        binary = os.getenv("ROPA_CHROMIUM_PATH") or shutil.which("google-chrome") or shutil.which("chromium")
        browser = pw.chromium.launch(headless=True, executable_path=binary, args=["--no-sandbox", "--disable-dev-shm-usage"])
        try:
            page = browser.new_page(viewport={"width":390,"height":950}, device_scale_factor=1, is_mobile=True, has_touch=True)
            for width in (320, 390, 430, 768, 1024, 1366):
                page.set_viewport_size({"width":width,"height":950})
                page.set_content(fixture(), wait_until="domcontentloaded")
                page.wait_for_function("document.querySelectorAll('.or-group-band-v442').length===6")
                page.wait_for_timeout(160)
                info = page.evaluate("""()=>{
                  const t=document.querySelector('.ops-zero-table'), w=t.parentElement;
                  const cells=[...t.tBodies[0].querySelectorAll('td')];
                  const overflow=cells.filter(c=>{const ra=document.createRange();ra.selectNodeContents(c);
                    return ra.getBoundingClientRect().width>c.getBoundingClientRect().width-1}).length;
                  const f=document.querySelector('#operPeriodSelect');
                  return {body:document.documentElement.scrollWidth, viewport:innerWidth,
                    width:t.offsetWidth, wrap:w.clientWidth, mode:w.dataset.or503Mode,
                    layout:getComputedStyle(t).tableLayout, groups:t.querySelectorAll('.or-group-band-v442').length,
                    overflow, rows:t.tBodies[0].rows.length, filter:f.getBoundingClientRect().height}
                }""")
                assert info["groups"] == 6 and info["rows"] == 17, (width, info)
                assert info["overflow"] == 0, (width, info)
                assert info["body"] <= width + 1, (width, info)
                if width <= 1024:
                    assert info["mode"] == ("blocks" if width <=600 else "original") and info["layout"] == "auto", (width, info)
                    assert info["width"] > info["wrap"], (width, info)
                if width <= 900:
                    assert info["filter"] <= 36, (width, info)
                if width == 390:
                    wrap = page.locator(".or503-sheet").first
                    reader=page.locator(".or509-reader.or509-visible")
                    assert reader.is_visible()
                    assert wrap.evaluate("(e)=>e.getBoundingClientRect().height") <= 1
                    assert reader.evaluate("(e)=>e.scrollWidth<=e.clientWidth+1")
                    assert reader.locator('[role="row"]').count() == 18
                    assert reader.locator('[role="columnheader"]').all_text_contents() == ["Tienda","Dev Pzs","Muertos"]
                    assert reader.locator('[role="rowheader"]').first.inner_text() == "#1 · Arco Norte"
                    assert reader.locator('[role="cell"]').first.inner_text() == "10,423"
                    page.get_by_role("button",name="Pantalla completa").click()
                    overlay=page.get_by_role("dialog",name="Reporte en pantalla completa")
                    assert overlay.is_visible()
                    assert overlay.locator("tbody tr").count()==17
                    assert overlay.locator("thead tr").last.locator("th").count()==16
                    assert overlay.evaluate("(e)=>e.getBoundingClientRect().width") >= width-1
                    assert overlay.locator(".or510-report-table").evaluate("(e)=>e.getBoundingClientRect().width") <= width+1
                    assert overlay.locator(".or510-report-table").evaluate("(e)=>e.getBoundingClientRect().bottom<=e.closest('.or510-report-viewport').getBoundingClientRect().bottom+1")
                    overlay.get_by_role("button",name="Por indicadores").click()
                    assert overlay.locator(".or509-reader [role=row]").count()==18
                    assert overlay.locator(".or509-reader [role=rowheader]").first.inner_text()=="#1 · Arco Norte"
                    overlay.get_by_role("button",name="Leer",exact=True).click()
                    assert overlay.locator(".or510-report-viewport").evaluate("(e)=>e.scrollWidth>e.clientWidth")
                    overlay.locator(".or510-report-viewport").evaluate("(e)=>e.scrollLeft=600")
                    assert overlay.locator(".or510-report-viewport").evaluate("(e)=>e.scrollLeft>0")
                    overlay.get_by_role("button",name="Cerrar pantalla completa").click()
                    assert not overlay.is_visible()
                    assert reader.is_visible()
                    assert wrap.evaluate("(e)=>e.getBoundingClientRect().height")<=1
                    for group in range(1,7):
                        reader.get_by_role("button",name="Indicadores siguientes").click()
                        assert reader.locator('[role="row"]').count() == 18
                        assert reader.locator('[role="columnheader"]').count() == 3
                    assert reader.locator('[role="columnheader"]').last.inner_text().strip().lower().startswith("score"), reader.locator('[role="columnheader"]').all_text_contents()
                    assert reader.locator('[role="cell"]').nth(1).inner_text() == "95%"
                    assert reader.get_by_role("button",name="Indicadores siguientes").is_disabled()
                    page.get_by_role("button",name="Ocultar filtros").click()
                    assert not page.locator("#operPeriodSelect").is_visible()
                    page.get_by_role("button",name="Mostrar filtros").click()
                    assert page.locator("#operPeriodSelect").is_visible()
                    page.get_by_role("button",name="Tamaño original").first.click()
                    assert not reader.is_visible()
                    wrap.evaluate("(e)=>e.scrollLeft=600")
                    assert wrap.evaluate("(e)=>e.scrollLeft") > 0
                    sticky = page.locator(".or503-sheet tbody tr:first-child td:nth-child(2)")
                    assert sticky.evaluate("(e)=>getComputedStyle(e).position") == "sticky"
                    page.get_by_role("button", name="Ajustar al ancho").first.click()
                    page.wait_for_function("document.querySelector('.or503-sheet').dataset.or503Ready==='1'")
                    assert wrap.evaluate("(w)=>w.firstElementChild.getBoundingClientRect().width<=w.clientWidth+1")
                    assert wrap.evaluate("(w)=>Math.abs(w.getBoundingClientRect().height-w.firstElementChild.getBoundingClientRect().height)<10")
                    assert page.locator(".or-group-band-v442").count() == 6
                if width > 1024:
                    assert info["mode"] is None, (width, info)
            page.close()
        finally:
            browser.close()
