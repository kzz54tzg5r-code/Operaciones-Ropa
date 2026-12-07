"""Storytelling comercial navegable; únicamente universo sintético parcial."""
from datetime import date
from calendar import monthrange
from html import escape
from urllib.parse import urlencode
from fastapi.responses import HTMLResponse
from reportes_comerciales_ejecutivo_demo import dataset,summary,metrics,format_value,NOTE
from reportes_comerciales_posicionamiento_salida import periodo
from reportes_comerciales_mensual_demo import ratio,pct,money

def evolution(end,shop,family):
    b=date.fromisoformat(end)
    result=[]
    for m in range(1,b.month+1):
        first=date(b.year,m,1)
        last=date(b.year,m,b.day if m==b.month else monthrange(b.year,m)[1])
        t=summary(dataset(first.isoformat(),last.isoformat(),shop,family))["total"]
        result.append((first.strftime("%m"),t[1],t[3],t[4],last.day!=monthrange(b.year,m)[1]))
    return result

CSS="""*{box-sizing:border-box}body{margin:0;font:15px Arial,sans-serif;background:#e8edf4;color:#19365c}header{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:12px 20px;background:#19365c;color:white}header b{font-size:20px}header small{display:block}main{max-width:1350px;margin:auto;padding:12px}a,button{font:inherit;color:#19365c;background:white;border:1px solid #b9c9db;border-radius:6px;padding:8px 12px;cursor:pointer;text-decoration:none}button:disabled{opacity:.4;cursor:default}.tools{display:flex;gap:6px;align-items:center;flex-wrap:wrap}.tools span{margin-left:auto;font-size:12px}.progress{height:5px;background:#cbd6e4;margin:10px 0}.progress b{display:block;height:100%;background:#006568;transition:width .35s}.scene{background:white;border:1px solid #c5d2e0;border-radius:12px;padding:clamp(16px,3vw,42px);min-height:570px;margin:10px 0;box-shadow:0 6px 18px #19365c12}.js .scene:not(.active){display:none}.scene.active{animation:enter .45s ease both}@keyframes enter{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:translateY(0)}}.eyebrow{color:#006568;text-transform:uppercase;letter-spacing:1.5px;font-weight:bold;font-size:12px}h1{font-size:clamp(25px,4vw,47px);line-height:1.08;margin:12px 0}h2{font-size:clamp(22px,3vw,36px);margin:10px 0}p{line-height:1.45}.hero{font-size:clamp(30px,6vw,70px);font-weight:bold;color:#19365c;overflow-wrap:anywhere}.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,180px),1fr));gap:10px;margin:24px 0}.metric{border-top:4px solid #006568;background:#f1f5f9;padding:14px}.metric b{display:block;font-size:clamp(20px,2.6vw,32px);margin-top:8px;overflow-wrap:anywhere}.metric small{color:#536b82}.bars{display:grid;gap:12px;margin:18px 0}.bar{display:grid;grid-template-columns:minmax(100px,230px) 1fr minmax(100px,150px);gap:8px;align-items:center}.track{background:#e7edf4;height:20px;border-radius:3px;overflow:hidden}.track i{display:block;height:100%;background:#254d80;border-radius:3px;transform-origin:left}.active .track i{animation:grow .65s ease both}@keyframes grow{from{transform:scaleX(0)}to{transform:scaleX(1)}}.bar strong{text-align:right;font-variant-numeric:tabular-nums}.caption{font-size:12px;color:#536b82}.legend{display:flex;gap:18px;flex-wrap:wrap;font-size:13px}.legend i{display:inline-block;width:12px;height:12px;margin-right:5px}.chart{width:100%;overflow-x:auto}.chart svg{display:block;width:100%;min-width:520px;height:auto}.dots{display:flex;gap:5px;flex-wrap:wrap;margin:8px 0}.dots button{padding:5px 9px;font-size:12px}.dots button[aria-current=true]{background:#19365c;color:white}.notice{background:#fff5d4;color:#705212;padding:8px;font-size:12px;margin:8px 0}.columns{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));gap:16px}.focus{padding:10px;border-left:4px solid #b66335;background:#fff6e6;margin:7px 0}.scene footer{font-size:11px;color:#536b82;margin-top:18px}body:fullscreen{overflow:auto} @media(max-width:600px){main{padding:7px}.scene{min-height:0;padding:16px}.bar{grid-template-columns:1fr auto;gap:4px}.bar .track{grid-column:1 / -1;grid-row:2}.bar strong{grid-column:2;grid-row:1}.tools button,.tools a{font-size:12px;padding:7px}.tools span{margin:0}.metrics{grid-template-columns:repeat(2,minmax(0,1fr));gap:6px}.metric{padding:8px}.metric b{font-size:19px}}@media(prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}@media print{body{background:white}header,.tools,.dots,.progress,.notice{display:none!important}main{padding:0;max-width:none}.js .scene{display:block!important;break-after:page;min-height:0;border:none;box-shadow:none;margin:0;animation:none!important}.scene:last-of-type{break-after:auto}.chart svg{min-width:0}.track i{animation:none!important}*{print-color-adjust:exact;-webkit-print-color-adjust:exact}}"""
JS="""<script>
(function(){
 document.documentElement.classList.add('js');
 const scenes=[...document.querySelectorAll('.scene')],dots=[...document.querySelectorAll('[data-scene]')];
 const prev=document.getElementById('prev'),next=document.getElementById('next'),count=document.getElementById('count'),progress=document.querySelector('.progress b');
 let n=0;
 function show(i){n=Math.max(0,Math.min(scenes.length-1,i));scenes.forEach((s,j)=>{s.classList.toggle('active',j===n);s.setAttribute('aria-hidden',String(j!==n))});dots.forEach((s,j)=>s.setAttribute('aria-current',String(j===n)));prev.disabled=n===0;next.disabled=n===scenes.length-1;count.textContent=(n+1)+' / '+scenes.length;progress.style.width=((n+1)*100/scenes.length)+'%';}
 prev.onclick=()=>show(n-1);next.onclick=()=>show(n+1);dots.forEach((b,i)=>b.onclick=()=>show(i));
 document.addEventListener('keydown',e=>{if(e.ctrlKey||e.metaKey||e.altKey)return;if(e.key==='ArrowRight'){e.preventDefault();show(n+1)}if(e.key==='ArrowLeft'){e.preventDefault();show(n-1)}if(e.key==='Home'){e.preventDefault();show(0)}if(e.key==='End'){e.preventDefault();show(scenes.length-1)}});
 document.getElementById('full').onclick=async()=>{try{if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen()}catch(e){count.textContent='Pantalla completa no disponible en este navegador';}};
 document.getElementById('print').onclick=()=>window.print();show(0);
})();
</script>"""

def cards(items):
    return '<div class="metrics">'+''.join(f'<div class=metric><small>{escape(n)}</small><b>{escape(format_value(v,k))}</b></div>' for n,v,k in items)+'</div>'

def bars(items):
    ceiling=max([abs(v) for _,v,k in items]+[1])
    return '<div class=bars>'+''.join(f'<div class=bar><span>{escape(n)}</span><div class=track><i style="width:{abs(v)*100/ceiling:.2f}%"></i></div><strong>{escape(format_value(v,k))}</strong></div>' for n,v,k in items)+'</div>'

def chart(series):
    # Paired bars for current and previous comparable period, with budget markers.
    peak=max([max(v,o,m) for _,v,o,m,_ in series]+[1])
    width=780;height=285;left=45;base=235;plot=190;step=(width-left-15)/len(series)
    out=[f'<div class=chart><svg role="img" aria-label="Comparativo mensual de ventas y meta" viewBox="0 0 {width} {height}">']
    for tick in (0,.25,.5,.75,1):
        y=base-tick*plot
        out.append(f'<line x1="{left}" y1="{y}" x2="765" y2="{y}" stroke="#dce4ed"/><text x="40" y="{y+3}" text-anchor="end" font-size="10" fill="#536b82">{peak*tick/1000000:.0f} M</text>')
    for i,(m,v,o,meta,partial) in enumerate(series):
        x=left+i*step+step*.15;bw=step*.27
        for j,value,color in ((0,o,"#a9b9cc"),(1,v,"#254d80")):
            hh=value/peak*plot
            out.append(f'<rect x="{x+j*bw}" y="{base-hh}" width="{bw-1}" height="{hh}" fill="{color}"><title>{m}: {money(value)}</title></rect>')
        yy=base-meta/peak*plot
        out.append(f'<line x1="{x}" x2="{x+2*bw}" y1="{yy}" y2="{yy}" stroke="#008b86" stroke-width="3"><title>Meta: {money(meta)}</title></line><text x="{x+bw}" y="252" font-size="11" fill="#19365c" text-anchor="middle">{m}{"*" if partial else ""}</text>')
    out.append('</svg></div><div class=legend><span><i style="background:#a9b9cc"></i>Año anterior</span><span><i style="background:#254d80"></i>Año actual</span><span><i style="background:#008b86"></i>Meta de muestra</span></div>')
    return "".join(out)

def render(start,end,shop,family):
    d=summary(dataset(start,end,shop,family));p,v,po,old,m,e,s,u,uo=d["total"]
    series=evolution(end,shop,family);tag=periodo(start,end);q=urlencode(dict(inicio=start,fin=end,tienda=shop,familia=family))
    scenes=[]
    def scene(title,body):
        i=len(scenes)+1
        scenes.append(f'<section class="scene" id="escena-{i}"><div class=eyebrow>Escena {i:02d} · {escape(tag)}</div><h2>{escape(title)}</h2>{body}<footer>PRICE SHOES · DEMOSTRACIÓN · UNIVERSO PARCIAL · CIFRAS FICTICIAS</footer></section>')
    scene("Resultados comerciales",f'<p>Venta neta del periodo seleccionado</p><div class=hero>{money(v)}</div>'+cards(metrics(d["total"])[:6])+'<p class=caption>Lectura ejecutiva de Ropa y Otras Líneas según el filtro aplicado.</p>')
    scene("Evolución mensual",chart(series)+'<p class=caption>De enero al corte final. * Mes parcial. Los cortes mensuales sintéticos se calculan de manera independiente y no constituyen un histórico conciliado con el total de la consulta.</p>')
    scene("Ropa y Otras Líneas",bars([(" / ".join(k),x[1],"$") for k,x in d["families"]])+cards([("Alcance "+k[0],ratio(x[1],x[4]),"%") for k,x in d["families"]])+'<p class=caption>Familia RLN de demostración. No se suman reportes especializados superpuestos.</p>')
    scene("Grupos y subcategorías",'<div class=columns><div><h3>Top grupos por venta</h3>'+bars([(" / ".join(k),x[1],"$") for k,x in d["groups"][:5]])+'</div><div><h3>Top subcategorías</h3>'+bars([(" / ".join(k[1:]),x[1],"$") for k,x in d["cats"][:5]])+'</div></div>')
    scene("Tiendas: desempeño y oportunidad",'<div class=columns><div><h3>Top 5 por venta</h3>'+bars([(k[0],x[1],"$") for k,x in d["stores"][:5]])+'</div><div><h3>Mayor brecha vs meta</h3>'+(''.join(f'<div class=focus><b>{escape(k[0])}</b><div>{money(x[1]-x[4])} · Alcance {pct(ratio(x[1],x[4]))}</div></div>' for k,x in d["focus"][:5]) or '<p>Sin tiendas bajo meta en esta muestra.</p>')+'</div></div>')
    alerts=sorted(d["ddi_alerts"],key=lambda item:-item[1][5]/item[1][6])
    scene("Inventario y decisiones",cards([("Existencia simulada",e,"n"),("DDI S7",ratio(e,s),"d"),("Alertas DDI >120",len(alerts),"n"),("Tiendas bajo meta",len(d["focus"]),"n")])+(''.join(f'<div class=focus><b>{escape(" / ".join(k))}</b> · DDI {x[5]/x[6]:.1f}</div>' for k,x in alerts[:5]) or '<p>Sin alertas de DDI superior a 120 en esta muestra.</p>')+'<p>Validar metas, histórico y existencias reales antes de tomar decisiones. Inversión pendiente de fuente.</p><p class=caption>'+escape(NOTE)+'</p>')
    labels=["Resultados","Evolución","Familias","Grupos","Tiendas","Decisiones"]
    dots=''.join(f'<button type=button data-scene="{i}">{i+1}. {n}</button>' for i,n in enumerate(labels))
    page='<!doctype html><html lang=es><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Storytelling Ejecutivo Comercial</title><style>'+CSS+'</style><header><div><b>PRICE SHOES</b><small>Storytelling Ejecutivo Comercial</small></div><small>'+escape(shop)+' · '+escape(family)+'</small></header><main><div class=notice>Demostración · cifras ficticias · no es un cierre oficial.</div><div class=tools><a href="/?'+escape(q,quote=True)+'">Volver al Centro Ejecutivo</a><button id=prev type=button>Anterior</button><button id=next type=button>Siguiente</button><button id=full type=button>Pantalla completa</button><button id=print type=button>Imprimir / guardar PDF</button><span id=count aria-live=polite></span></div><div class=progress><b></b></div><div class=dots>'+dots+'</div>'+''.join(scenes)+'</main>'+JS+'</html>'
    return HTMLResponse(page,headers={"Cache-Control":"no-store"})

def install(app):
    @app.get("/ejecutivo/storytelling",response_class=HTMLResponse)
    def story(inicio:str="2026-11-01",fin:str="2026-11-30",tienda:str="TODAS",familia:str="TODAS"):
        return render(inicio,fin,tienda,familia)

def selftest():
    page=render("2026-11-01","2026-11-22","TODAS","TODAS")
    assert page.status_code==200 and page.body.count(b'class="scene"')==6
    assert b'Pantalla completa' in page.body and b'Imprimir / guardar PDF' in page.body
    series=evolution("2026-11-22","TODAS","TODAS")
    assert len(series)==11 and series[-1][-1] and not series[0][-1]
