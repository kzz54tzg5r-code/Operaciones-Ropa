"""Controles comunes de consulta y resumen narrativo de la demo pública.
Sin envíos automáticos ni datos privados. Las fechas Desde/Hasta siguen siendo
la fuente de verdad de las exportaciones y consultas."""
from datetime import date,timedelta
from calendar import monthrange
from html import escape
from reportes_comerciales_posicionamiento_salida import periodo
from reportes_comerciales_mensual_demo import ratio,pct,money

MODES=(("dia","Día"),("semana","Semana ISO"),("mes","Mes"),("anio","Año"),("rango","Personalizado"))

def interval(anchor,mode):
    a=date.fromisoformat(anchor)
    if mode=="dia":return a,a
    if mode=="semana":
        a=a-timedelta(days=a.weekday());return a,a+timedelta(days=6)
    if mode=="mes":return a.replace(day=1),a.replace(day=monthrange(a.year,a.month)[1])
    if mode=="anio":return date(a.year,1,1),date(a.year,12,31)
    raise ValueError("Modo inválido")

def infer(start,end):
    a,b=map(date.fromisoformat,(start,end))
    for mode in ("dia","semana","mes","anio"):
        if interval(start,mode)==(a,b):return mode
    return "rango"

def selector(start,end,cutoff=False):
    mode=infer(start,end)
    options="".join(f'<option value="{v}" {"selected" if v==mode else ""}>{label}</option>' for v,label in MODES)
    note='<small style="color:#566476;max-width:225px">Este reporte acumula hasta la fecha final; el inicio se determina por su regla.</small>' if cutoff else ''
    return f'<label>Consulta<select name="tipo_periodo" data-period-mode>{options}</select></label>'+note

SCRIPT="""<script>
(function(){
  function parse(s){const p=s.split('-').map(Number);return new Date(Date.UTC(p[0],p[1]-1,p[2]));}
  function fmt(d){return d.toISOString().slice(0,10);}
  function add(d,n){const x=new Date(d);x.setUTCDate(x.getUTCDate()+n);return x;}
  for(const mode of document.querySelectorAll('[data-period-mode]')){
    const f=mode.form,a=f.elements.inicio,b=f.elements.fin;
    if(!a||!b)continue;
    function apply(){
      if(mode.value==='rango'||!a.value)return;
      let x=parse(a.value),y=new Date(x);
      if(mode.value==='semana'){x=add(x,-((x.getUTCDay()+6)%7));y=add(x,6);}
      if(mode.value==='mes'){x=new Date(Date.UTC(x.getUTCFullYear(),x.getUTCMonth(),1));y=new Date(Date.UTC(x.getUTCFullYear(),x.getUTCMonth()+1,0));}
      if(mode.value==='anio'){x=new Date(Date.UTC(x.getUTCFullYear(),0,1));y=new Date(Date.UTC(x.getUTCFullYear(),11,31));}
      a.value=fmt(x);b.value=fmt(y);b.min=a.value;
    }
    mode.addEventListener('change',apply);
    a.addEventListener('change',()=>{if(mode.value!=='rango')apply();else b.min=a.value;});
    b.addEventListener('change',()=>{mode.value='rango';b.min=a.value;});
    b.min=a.value;
  }
  for(const btn of document.querySelectorAll('[data-copy-summary]')){
    btn.addEventListener('click',async()=>{
      const t=document.getElementById(btn.dataset.copySummary),status=btn.parentElement.querySelector('[role=status]');
      try{await navigator.clipboard.writeText(t.value);status.textContent='Texto copiado.';}
      catch(e){t.focus();t.select();status.textContent='Selecciona y copia el texto manualmente.';}
    });
  }
})();
</script>"""

def narrative(d,start,end,shop,family):
    p,v,po,old,m,e,s,u,uo=d["total"]
    lines=["RESUMEN COMERCIAL | "+periodo(start,end).upper(),f"Consulta: {shop} · {family}",
           "DEMOSTRACIÓN - CIFRAS FICTICIAS / UNIVERSO PARCIAL","",
           f"Venta neta: {money(v)} | Meta: {money(m)} | Alcance: {pct(ratio(v,m))}",
           f"Crecimiento $ vs año anterior: {pct(ratio(v-old,old))} | Piezas: {p:,}",
           f"Utilidad: {money(u)} | Margen: {pct(ratio(u,v))} | DDI S7: {e/s:,.1f}" if s else f"Utilidad: {money(u)} | DDI S7: —","",
           "RESULTADOS POR FAMILIA"]
    for k,x in d["families"]:
        lines.append(f"• {' / '.join(k)}: {money(x[1])} | Alcance {pct(ratio(x[1],x[4]))}")
    lines.extend(["","TIENDAS CON MAYOR BRECHA VS META"])
    if not d["focus"]:lines.append("Sin tiendas bajo meta en esta muestra.")
    for k,x in d["focus"][:5]:lines.append(f"• {' / '.join(k)}: {money(x[1]-x[4])} | Alcance {pct(ratio(x[1],x[4]))}")
    lines.extend(["",f"Subcategorías/grupos con DDI superior a 120: {len(d['ddi_alerts'])}.",
                  "Inversión pendiente de fuente. No es un cierre oficial."])
    return "\n".join(lines)

def narrative_html(d,start,end,shop,family):
    msg=narrative(d,start,end,shop,family)
    return '<section class="sheet light"><h2>Resumen para correo y WhatsApp</h2><div style="padding:9px"><p class=meta>Texto editable para copiar y compartir manualmente. No se envía automáticamente.</p><textarea id="ej-resumen" style="width:100%;min-height:220px;font:13px Arial;padding:8px;border:1px solid #b4c6e7" aria-label="Resumen comercial">'+escape(msg)+'</textarea><div class=actions><button type="button" data-copy-summary="ej-resumen">Copiar resumen</button><span role="status" class=meta></span></div></div></section>'

def selftest():
    assert tuple(map(str,interval("2026-12-01","semana")))==("2026-11-30","2026-12-06")
    assert tuple(map(str,interval("2028-02-12","mes")))==("2028-02-01","2028-02-29")
    assert infer("2026-01-01","2026-12-31")=="anio"
    assert infer("2026-11-01","2026-11-22")=="rango"
    assert 'data-period-mode' in selector("2026-11-01","2026-11-30")
