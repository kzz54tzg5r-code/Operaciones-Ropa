"""Pruebas de interacción real con Chromium, escritorio y móvil; sólo demo."""
import subprocess,sys,time
from urllib.request import urlopen
from playwright.sync_api import sync_playwright
from reportes_comerciales_vistas_excel import REPORTS
BASE="http://127.0.0.1:8765"

def selftest():
    proc=subprocess.Popen([sys.executable,"-m","uvicorn","reportes_comerciales_smoke:app","--host","127.0.0.1","--port","8765"],stdout=subprocess.DEVNULL,stderr=subprocess.STDOUT)
    try:
        for i in range(60):
            try:
                with urlopen(BASE+"/healthz",timeout=2) as r:
                    if r.status==200:break
            except Exception:time.sleep(.5)
        else:raise AssertionError("Servidor de prueba no inició")
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True)
            for width in (390,1440):
                ctx=browser.new_context(viewport={"width":width,"height":844 if width==390 else 900})
                page=ctx.new_page();errors=[]
                page.on("pageerror",lambda e:errors.append(str(e)))
                urls=["/","/administracion","/administracion/diseno","/ejecutivo/storytelling"]+["/vista/"+rid for rid in REPORTS]
                for url in urls:
                    page.goto(BASE+url,wait_until="networkidle")
                    assert page.locator("body").inner_text().strip(),url
                    assert not errors,(width,url,errors)
                    # Scroll interno de tablas es correcto; no debe desbordarse la página.
                    overflow=page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                    assert overflow<=4,(width,url,overflow)
                page.goto(BASE+"/",wait_until="networkidle")
                page.locator("[data-period-mode]").select_option("semana")
                page.locator('input[name="inicio"]').fill("2026-12-01")
                page.locator('input[name="inicio"]').dispatch_event("change")
                assert page.locator('input[name="inicio"]').input_value()=="2026-11-30"
                assert page.locator('input[name="fin"]').input_value()=="2026-12-06"
                page.locator('form button').click()
                page.wait_for_load_state("networkidle")
                assert "inicio=2026-11-30" in page.url and "fin=2026-12-06" in page.url
                page.goto(BASE+"/administracion/diseno",wait_until="networkidle")
                page.locator("#design-fields input[data-kind=metrics]").first.wait_for()
                first=page.locator("#design-fields input[data-kind=metrics]").first
                label=first.get_attribute("value");first.uncheck()
                page.locator("#design-save").click()
                assert "guardadas" in page.locator("#design-status").inner_text()
                page.goto(BASE+"/",wait_until="networkidle")
                assert page.locator(".ej-card").filter(has_text=label).first.is_hidden(),label
                page.goto(BASE+"/administracion/diseno",wait_until="networkidle")
                page.locator("#design-fields input[data-kind=metrics]").first.wait_for()
                page.locator("#design-reset").click()
                page.goto(BASE+"/ejecutivo/storytelling",wait_until="networkidle")
                assert page.locator(".scene.active").count()==1
                page.locator("#next").click()
                assert page.locator("#escena-2").is_visible() and page.locator("#count").inner_text()=="2 / 6"
                page.keyboard.press("ArrowRight");assert page.locator("#escena-3").is_visible()
                assert not errors,errors
                print("NAVEGADOR OK",width,len(urls),"rutas, filtros, configuración y storytelling",flush=True)
                ctx.close()
            browser.close()
    finally:
        proc.terminate()
        try:proc.wait(timeout=8)
        except subprocess.TimeoutExpired:proc.kill()
if __name__=="__main__":selftest()
