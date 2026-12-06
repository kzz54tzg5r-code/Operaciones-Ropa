"""Centro de Control Comercial - laboratorio local.
Ejecutar: streamlit run reportes_comerciales_control.py
Requiere REPORTES_COMERCIALES_DB y REPORTES_COMERCIALES_CONFIG apuntando a
una SQLite y al Excel de configuración independientes. No publicar sin
autenticación de Operaciones Ropa. No modifica datos ni app de producción.
"""
import os
import sqlite3
from pathlib import Path
from datetime import date
import pandas as pd
import streamlit as st
from reportes_comerciales_rln import key

st.set_page_config(page_title="Reportes Comerciales | Price Shoes", layout="wide")
st.markdown("""<style>
[data-testid="stAppViewContainer"] {background:#f3f6fa}
h1,h2,h3 {color:#19365c}
[data-testid="stMetric"] {background:white;border:1px solid #dbe4ef;border-radius:10px;padding:14px}
</style>""",unsafe_allow_html=True)
st.title("Reportes Comerciales")
st.caption("PRICE SHOES · Ropa y Otras Líneas · Laboratorio independiente")
st.warning("Vista de pruebas. No es un cierre oficial ni está integrada a la sesión de producción.")
dbpath=os.environ.get("REPORTES_COMERCIALES_DB","")
cfgpath=os.environ.get("REPORTES_COMERCIALES_CONFIG","")
if not dbpath or not Path(dbpath).is_file() or not cfgpath or not Path(cfgpath).is_file():
    st.info("Configurar en el entorno local las rutas de la base comercial y el Excel maestro. No incluir bases privadas en GitHub.")
    st.stop()
with sqlite3.connect(Path(dbpath).resolve().as_uri()+"?mode=ro",uri=True) as db:
    bounds=db.execute("SELECT MIN(fecha),MAX(fecha),COUNT(*) FROM ventas").fetchone()
    cortes=[r[0] for r in db.execute("SELECT DISTINCT corte FROM inventario ORDER BY corte DESC")]
    tienda=pd.read_excel(cfgpath,sheet_name="Tiendas",dtype=str).fillna("")
    catalogo=pd.read_excel(cfgpath,sheet_name="Catalogo RLN",dtype=str).fillna("")
    tabs=st.tabs(["Centro de control","Ventas RLN","Existencias RLN","Tiendas","Configuración RLN","Reportes"])
    with tabs[0]:
        c1,c2,c3=st.columns(3)
        c1.metric("Movimientos diarios",f"{bounds[2]:,}")
        c2.metric("Cortes de inventario",len(cortes))
        c3.metric("Reportes previstos",9)
        st.write("Periodo de ventas disponible:",bounds[0],"a",bounds[1])
        st.write("Inventarios disponibles:",", ".join(cortes) or "Ninguno")
        st.info("Las ventas de noviembre sólo incluyen Ropa y Home. Los cortes de inventario requieren confirmar fecha oficial.")
    with tabs[3]:
        st.caption("Cambios de agrupación válidos en esta sesión de laboratorio; no se guardan ni modifican producción.")
        tienda=st.data_editor(tienda,disabled=["Origen"],hide_index=True,key="tiendas",num_rows="fixed")
    with tabs[4]:
        st.dataframe(catalogo,hide_index=True,use_container_width=True)
        st.caption("Familia RLN y Grupo RLN son los criterios principales. Línea Price no reclasifica.")
    groups={}
    for _,r in tienda.iterrows():
        original=key(r["Origen"])
        if not original or original in groups:
            st.error("Catálogo con origen vacío o duplicado.")
            st.stop()
        groups[original]=(str(r["Grupo visible"]).strip(),key(r["Incluir"])=="SI")
    rules={}
    for _,r in catalogo.iterrows():
        if key(r["Activo / validación"])=="SI":
            rules[(key(r["Familia original"]),key(r["Grupo original"]))]=(r["Familia reporte"],r["Grupo reporte"])
    def transform(df):
        if df.empty:return df,df
        df["grupo_visible"]=df["tienda"].map(lambda t:groups.get(key(t),(t,False))[0])
        df["incluir"]=df["tienda"].map(lambda t:groups.get(key(t),(t,False))[1])
        pairs=[rules.get((key(f),key(g)),({"ROPA":"ROPA","OTROS":"OTRAS LÍNEAS"}.get(key(f),"PENDIENTE"),"PENDIENTE: "+g)) for f,g in zip(df.familia,df.grupo)]
        df["familia_reporte"]=[p[0] for p in pairs]
        df["grupo_reporte"]=[p[1] for p in pairs]
        return df.loc[df.incluir].copy(),df.loc[~df.incluir].copy()
    with tabs[1]:
        if not bounds[0]:
            st.info("Sin ventas cargadas.")
        else:
            period=st.date_input("Periodo de ventas",value=(date.fromisoformat(bounds[0]),date.fromisoformat(bounds[1])))
            if len(period)==2:
                f1,f2=map(str,period)
                raw=pd.read_sql_query("SELECT tienda,familia,grupo,SUM(piezas) piezas,SUM(dev) dev,SUM(pesos) pesos,SUM(costo) costo FROM ventas WHERE fecha BETWEEN ? AND ? GROUP BY 1,2,3",db,params=(f1,f2))
                active,excluded=transform(raw)
                if not active.empty:
                    fam=st.selectbox("Familia RLN",["TODAS"]+sorted(active.familia_reporte.unique()))
                    if fam!="TODAS":active=active[active.familia_reporte==fam]
                    out=active.groupby(["grupo_visible","familia_reporte","grupo_reporte"],as_index=False)[["piezas","dev","pesos","costo"]].sum()
                    out["utilidad"]=out.pesos-out.costo
                    out["utilidad_pct"]=out.utilidad.div(out.pesos.where(out.pesos!=0))
                    c1,c2,c3=st.columns(3)
                    c1.metric("Venta neta",f"${out.pesos.sum():,.0f}")
                    c2.metric("Piezas",f"{out.piezas.sum():,.0f}")
                    c3.metric("Utilidad",f"${out.utilidad.sum():,.0f}")
                    st.dataframe(out,hide_index=True,use_container_width=True)
                    st.download_button("Descargar resumen CSV",out.to_csv(index=False).encode("utf-8-sig"),"ventas_rln.csv","text/csv")
                else:st.info("No hay registros incluidos.")
                if not excluded.empty:st.write("Canales excluidos o pendientes:",sorted(excluded.tienda.unique()))
    with tabs[2]:
        if cortes:
            corte=st.selectbox("Corte de inventario (confirmar fecha oficial)",cortes)
            raw=pd.read_sql_query("SELECT tienda,familia,grupo,SUM(existencia) existencia,SUM(inversion) inversion,SUM(sug7) sug7 FROM inventario WHERE corte=? GROUP BY 1,2,3",db,params=(corte,))
            active,excluded=transform(raw)
            if not active.empty:
                out=active.groupby(["grupo_visible","familia_reporte","grupo_reporte"],as_index=False)[["existencia","inversion","sug7"]].sum()
                out["DDI"]=out.existencia.div(out.sug7.where(out.sug7>0))
                st.dataframe(out,hide_index=True,use_container_width=True)
                st.download_button("Descargar resumen CSV",out.to_csv(index=False).encode("utf-8-sig"),"existencias_rln.csv","text/csv")
            if not excluded.empty:st.write("Canales excluidos o pendientes:",sorted(excluded.tienda.unique()))
        else:st.info("Sin inventario.")
    with tabs[5]:
        st.dataframe(pd.DataFrame({"Reporte":["Posicionamiento","Lencería semanal","Calcetas","Ropa mensual","Lencería mensual","Disney","Básicos otoño","Levi's","Proyecciones"],"Estado":["Conciliación disponible en Excel"]+["Pendiente integración"]*8}),hide_index=True,use_container_width=True)
        st.info("Carga de archivos, conexión con metas y generación de plantillas originales aún no integradas a esta pantalla.")
