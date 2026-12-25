"""Real legacy filter markup, responsive navigation and idle-work regression."""
import os
import re
import runpy
import shutil
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[2]
WEB=ROOT/'web'
BASE=runpy.run_path(str(ROOT/'tests/ui/test_v508_mobile_sheet.py'))['fixture']


def test_v511_filters_drawer_and_idle_reading():
    html=BASE()
    index=(WEB/'index.html').read_text()
    sidebar=re.search(r'(<aside class="side" id="sidebar"[\s\S]*?</aside>)',index).group(1)
    html=html.replace('<main class="main">',sidebar+'<main class="main"><button id="orMobileMenuBtn" aria-label="Abrir menú">Menú</button>')
    legacy_source=(ROOT/'v250_option9b_filters_patch.py').read_text()
    legacy=re.search(r'<script id="v250-option9b-filters-js">([\s\S]*?)</script>',legacy_source).group(1)
    observer="<script>window.__filterMutations=0;new MutationObserver(r=>window.__filterMutations+=r.length).observe(document.querySelector('.or-report-filter-brand'),{childList:true,subtree:true});</script>"
    html=html.replace('</body>',observer+'<script>'+legacy+'</script><script>'+(WEB/'ui_responsive_v501.js').read_text()+'</script></body>')
    with sync_playwright() as pw:
        binary=os.getenv('ROPA_CHROMIUM_PATH') or shutil.which('google-chrome') or shutil.which('chromium')
        browser=pw.chromium.launch(headless=True,executable_path=binary,args=['--no-sandbox','--disable-dev-shm-usage'])
        try:
            page=browser.new_page(viewport={'width':485,'height':846},is_mobile=True,has_touch=True)
            page.set_content(html,wait_until='domcontentloaded')
            page.wait_for_timeout(450)
            start=page.evaluate('window.__filterMutations')
            page.wait_for_timeout(500)
            assert page.evaluate('window.__filterMutations')==start
            reader=page.locator('.or509-reader.or509-visible').first
            assert reader.is_visible()
            page.evaluate("window.__readerFirst=document.querySelector('.or509-reader.or509-visible .or509-reader-row')")
            page.evaluate("""()=>{for(let i=0;i<8;i++){const e=document.createElement('div');e.textContent='unrelated';document.querySelector('.main').append(e);e.remove();}}""")
            page.wait_for_timeout(150)
            assert page.evaluate("window.__readerFirst===document.querySelector('.or509-reader.or509-visible .or509-reader-row')")
            page.locator('.or503-sheet tbody tr:first-child td:nth-child(3) b').evaluate("(e)=>e.textContent='99,999'")
            page.wait_for_function("document.querySelector('.or509-reader.or509-visible [role=cell]').textContent==='99,999'")
            grid=page.locator('#operativoPeriodBar>.or-report-filter-grid')
            grid.evaluate("(e)=>e.style.setProperty('display','grid','important')")
            page.get_by_role('button',name='Ocultar filtros').click()
            assert not grid.is_visible()
            # Simulate an older layout patch attempting to set inline important.
            grid.evaluate("(e)=>e.style.setProperty('display','flex','important')")
            page.wait_for_function("getComputedStyle(document.querySelector('#operativoPeriodBar>.or-report-filter-grid')).display==='none'")
            page.get_by_role('button',name='Mostrar filtros').click()
            assert grid.is_visible()
            toggle=page.get_by_role('button',name='Abrir menú principal')
            assert toggle.is_visible()
            assert not page.locator('#orMobileMenuBtn').is_visible()
            toggle.click()
            page.wait_for_function("document.querySelector('#sidebar').getBoundingClientRect().x>=-1")
            assert page.locator('#sidebar').evaluate("(e)=>getComputedStyle(e).visibility")=='visible'
            page.locator('#sidebar .or-ui-close').click()
            page.wait_for_function("document.querySelector('#sidebar').getBoundingClientRect().right<=1")
        finally:
            browser.close()
