"""Importación del Plan Global desde Excel original, sin ejecutar fórmulas."""
import gzip,json,math,posixpath,re,zipfile
from decimal import Decimal,InvalidOperation
from reportes_comprador import read_xml,NS,RID

def convert_plan(src,dest):
    metas=[]
    with zipfile.ZipFile(src) as z:
        if len(z.infolist())>500 or sum(i.file_size for i in z.infolist())>64*1024*1024:
            raise ValueError("Excel de metas excede el límite expandido")
        wb=read_xml(z,"xl/workbook.xml")
        rel={x.attrib["Id"]:x.attrib["Target"] for x in read_xml(z,"xl/_rels/workbook.xml.rels") if x.attrib.get("TargetMode")!="External"}
        ss=["".join(t.text or "" for t in x.findall(".//x:t",NS)) for x in read_xml(z,"xl/sharedStrings.xml")] if "xl/sharedStrings.xml" in z.namelist() else []
        for name,family in (("ROPA","ROPA"),("OTROS","OTROS")):
            sh=next((s for s in wb.findall("x:sheets/x:sheet",NS) if s.attrib.get("name","").strip().upper()==name),None)
            if sh is None:raise ValueError("Falta hoja "+name)
            target=rel[sh.attrib[RID]]
            path=posixpath.normpath(target.lstrip("/") if target.startswith("/") else "xl/"+target)
            if not path.startswith("xl/worksheets/"):raise ValueError("Referencia inválida")
            root=read_xml(z,path);rows={}
            for row in root.findall("x:sheetData/x:row",NS):
                vals={}
                for cell in row.findall("x:c",NS):
                    col=re.match(r"^[A-Z]+",cell.attrib["r"]).group()
                    if col not in "A B C D E F G H I J K L M N".split():continue
                    raw=cell.findtext("x:v",None,NS)
                    if cell.attrib.get("t")=="s" and raw is not None:raw=ss[int(raw)]
                    elif cell.attrib.get("t")=="inlineStr":raw="".join(t.text or "" for t in cell.findall(".//x:t",NS))
                    vals[col]=raw
                if vals:rows[int(row.attrib["r"])]=vals
            found=[]
            for i,vals in rows.items():
                year=re.fullmatch(r"Plan (20\d{2})",str(vals.get("B","")).strip(),re.I)
                if str(vals.get("A","")).strip().upper()=="VENTA NETA (MILES)" and year:found.append((i,vals,year.group(1)))
            if len(found)!=1:raise ValueError("Se requiere una fila Venta Neta (Miles) / Plan por hoja: "+name)
            i,vals,year=found[0]
            months="ENE FEB MAR ABR MAY JUN JUL AGO SEP OCT NOV DIC".split()
            cols="C D E F G H I J K L M N".split()
            if not any([str(r.get(c,"")).strip().upper()[:3] for c in cols]==months for j,r in rows.items() if j<i):
                raise ValueError("Encabezados mensuales no reconocidos: "+name)
            for month,col in enumerate(cols,1):
                try:amount=float(Decimal(str(vals.get(col)))*1000)
                except (InvalidOperation,ValueError,TypeError):raise ValueError("Meta sin valor numérico: "+name+"!"+col+str(i))
                if not math.isfinite(amount) or not 0<=amount<1e13:raise ValueError("Importe fuera de rango")
                metas.append([f"{year}-{month:02d}",family,"CIA",amount,name+"!"+col+str(i)+" / Plan "+year])
    if len({m[0][:4] for m in metas})!=1:raise ValueError("Los años de ROPA y OTROS no coinciden")
    header={"schema":"PS_RC_AGREGADO_1","estado":"REVISION_NO_OFICIAL","scorecard":{"version":1,"metas":metas,"modelos":[]}}
    with gzip.open(dest,"wt",encoding="utf-8") as f:
        for row in (header,{"fin":True,"filas":{"v":0,"i":0},"totales":{"v":[0]*4,"i":[0]*6}}):f.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+"\n")
    return len(metas)
