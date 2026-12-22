"""Final presentation layer. Does not modify authentication, data or report exports."""
from starlette.responses import HTMLResponse

ASSETS = '<link rel="stylesheet" href="/static/ui_responsive_v500.css?v=1"><script defer src="/static/ui_responsive_v500.js?v=1"></script>'
BOOT = '<div id="or-ui-session-check" role="status" aria-live="polite"><img src="/static/price_shoes_white.svg?v=403" alt="Price Shoes"><strong>Operaciones Ropa</strong><span>Validando sesión…</span></div>'
START = "start().catch(e=>{document.getElementById('bootLoading')?.remove();$('#loginMsg').textContent=e.message});"

def decorate(html):
    if 'id="appView"' not in html or 'ui_responsive_v500.css' in html:
        return html
    if START in html:
        html = html.replace('<body>', '<body class="or-ui-v500 or-ui-checking">'+BOOT, 1)
        html = html.replace(START, START[:-1]+".finally(()=>{document.body.classList.remove('or-ui-checking');document.getElementById('or-ui-session-check')?.remove()});", 1)
        # Fallback if an unrelated legacy script fails before calling start().
        html = html.replace('</head>', '<style>body.or-ui-checking #loginView{visibility:hidden!important}body.or-ui-checking #or-ui-session-check{position:fixed;inset:0;z-index:9999;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:14px;background:#123b73;color:white;font:16px Arial,sans-serif}#or-ui-session-check img{width:105px;height:auto}body:not(.or-ui-checking) #or-ui-session-check{display:none}</style><script>setTimeout(function(){document.body?.classList.remove("or-ui-checking")},65000)</script></head>', 1)
    else:
        html = html.replace('<body>', '<body class="or-ui-v500">', 1)
    return html.replace('</body>', ASSETS+'</body>', 1) if '</body>' in html else html+ASSETS

def install(m):
    if getattr(m, '_V500_INTERFACE_RESPONSIVE', False):
        return
    @m.app.middleware("http")
    async def v500_ui(request, call_next):
        response = await call_next(request)
        if request.url.path != "/" or response.status_code != 200 or "text/html" not in response.headers.get("content-type", ""):
            return response
        if response.headers.get("content-encoding"):
            return response
        raw = b"".join([chunk async for chunk in response.body_iterator])
        try:
            payload = decorate(raw.decode("utf-8")).encode("utf-8")
        except Exception:
            payload = raw
        result = HTMLResponse(payload, status_code=response.status_code, background=response.background)
        result.raw_headers = [(k,v) for k,v in response.raw_headers if k.lower() not in (b"content-length", b"etag")]
        result.headers["content-length"] = str(len(payload))
        result.headers["cache-control"] = "no-store, no-cache, must-revalidate, max-age=0"
        result.headers["x-operations-ui-version"] = "V500-RESPONSIVE"
        return result
    m._V500_INTERFACE_RESPONSIVE = True
