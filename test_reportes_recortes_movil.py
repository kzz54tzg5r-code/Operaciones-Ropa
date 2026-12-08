"""Comprueba los recortes en viewport móvil y escritorio, con filas sintéticas."""
from playwright.sync_api import sync_playwright
from reportes_privados_recortes import table,html

def run():
    h=["#","TIENDA","VTA 25","META","REAL 26","25 VS 26","26 VS META","25 VS 26","26 VS META","REG","%","VAR","EX","SUG7","DDI"]
    k=["n","t","$","$","$","$","$","%","%","%","%","%","n","d","d"]
    rows=[([i,f"TIENDA {i}",50000,None,60000,10000,None,.2,None,None,.05,None,100,2,50],"") for i in range(1,20)]
    rows.append(([None,"TOTAL",950000,None,1140000,190000,None,.2,None,None,1,None,1900,38,50],"grand"))
    t=table("LENCERÍA · PRUEBA",h,k,rows,[("CLASIFICACIÓN",2),("VENTA",7),("PARTICIPACIÓN",3),("EXISTENCIA",3)],sem=(7,),ddi=(14,))
    markup='<html><meta name="viewport" content="width=device-width,initial-scale=1"><style>*{box-sizing:border-box}body{margin:0}main{padding:16px;max-width:1450px;margin:auto}button{font-size:12px;padding:6px}</style><main>'+html(t,"PRUEBA SINTÉTICA","", "")+'</main></html>'
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        for width,height in ((390,844),(844,390),(1440,900)):
            page=browser.new_page(viewport={"width":width,"height":height},device_scale_factor=1)
            errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
            page.set_content(markup)
            vp=page.locator(".rc-viewport")
            assert vp.get_attribute("data-fit-mode")=="ancho"
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+2")
            page.locator("#rc-full").click()
            assert vp.get_attribute("data-fit-mode")=="hoja"
            assert page.locator("#rc-view").evaluate("el=>el.classList.contains('rc-full')")
            assert page.locator(".rc-matrix").bounding_box()["width"]<=vp.bounding_box()["width"]+2
            assert page.locator(".rc-matrix").bounding_box()["height"]<=height+2
            assert page.locator(".rc-matrix tbody tr").count()==20
            page.locator("#rc-fit").click();assert vp.get_attribute("data-fit-mode")=="detalle"
            assert vp.evaluate("el=>el.scrollWidth>=el.clientWidth")
            page.keyboard.press("Escape");assert vp.get_attribute("data-fit-mode")=="ancho"
            assert not errors,errors
            print("RECORTE NAVEGADOR OK",width,height,flush=True)
            page.close()
        browser.close()
if __name__=="__main__":run()
