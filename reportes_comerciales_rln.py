"""Catálogo RLN compartido por Excel y web. No usar Línea Price como familia.
Las equivalencias iniciales reflejan las fuentes de noviembre y semana 40.
Los grupos nuevos quedan pendientes de asignación, nunca se inventa una meta.
"""
import unicodedata

def key(value):
    return " ".join("".join(c for c in unicodedata.normalize("NFKD",str(value or "")) if not unicodedata.combining(c)).upper().split())

RULES = {
    ("ROPA","ROPA DAMA"): ("ROPA","ROPA DAMA","R_DAMA"),
    ("ROPA","ROPA CAB"): ("ROPA","ROPA CABALLERO","R_CABALLERO"),
    ("ROPA","ROPA CABALLERO"): ("ROPA","ROPA CABALLERO","R_CABALLERO"),
    ("ROPA","ROPA INFANTIL"): ("ROPA","ROPA INFANTIL","R_INFANTIL"),
    ("ROPA","LENCERIA"): ("ROPA","LENCERÍA","R_LENCERIA"),
    ("ROPA","TOONS ROPA"): ("ROPA","TOONS ROPA","R_TOONS"),
    ("OTROS","HOME"): ("OTRAS LÍNEAS","HOME","O_HOME"),
}

def classify(familia, grupo, rules=None):
    f,g=key(familia),key(grupo)
    rule=(RULES if rules is None else rules).get((f,g))
    if rule is None:
        return {"familia_original":familia,"grupo_original":grupo,
                "familia_reporte":{"ROPA":"ROPA","OTROS":"OTRAS LÍNEAS"}.get(f),
                "grupo_reporte":None,"pestana_meta":None,"estado":"PENDIENTE"}
    return dict(familia_original=familia,grupo_original=grupo,
                familia_reporte=rule[0],grupo_reporte=rule[1],pestana_meta=rule[2],estado="VALIDADO")

def classify_source(row, source, rules=None):
    """Acepta encabezados de ventas o inventario; conserva ambos originales."""
    fields={key(k):v for k,v in row.items()}
    if source=="ventas":
        names=("FAMILIA RLN","GRUPO RLN")
    elif source=="inventario":
        names=("FAMILIA","GRUPO")
    else:
        raise ValueError("Fuente desconocida")
    if any(n not in fields for n in names):
        raise ValueError("Faltan columnas de clasificación RLN")
    return classify(fields[names[0]],fields[names[1]],rules)

def selftest():
    assert classify_source({"Familia RLN":"OTROS","Grupo RLN":"HOME","Linea Price":"PRICE ROPA"},"ventas")["familia_reporte"]=="OTRAS LÍNEAS"
    assert classify("ROPA","ROPA CAB")["pestana_meta"]==classify("ROPA","ROPA CABALLERO")["pestana_meta"]
    assert classify("ROPA","LENCERÍA")["pestana_meta"]=="R_LENCERIA"
    assert classify("OTROS","NUEVO")["estado"]=="PENDIENTE"

if __name__=="__main__":
    selftest()
