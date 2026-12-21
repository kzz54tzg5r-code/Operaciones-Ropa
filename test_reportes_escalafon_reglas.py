"""Regresiones del escalafón; sólo datos ficticios."""
import json,sqlite3,unittest,subprocess,tempfile
from pathlib import Path
import reportes_escalafon as escalafon
import reportes_escalafon_modelos as modelos
from reportes_scorecard_automatico import canonical,ALIASES
from reportes_convertidor_web import WORKER

class EscalafonTests(unittest.TestCase):
    def test_por_linea_y_mes(self):
        with tempfile.TemporaryDirectory() as t:
            dbpath=Path(t)/"agregado.sqlite"
            with sqlite3.connect(dbpath) as db:
                db.execute("CREATE TABLE meta(json TEXT)")
                db.execute("INSERT INTO meta VALUES (?)",(json.dumps({"scorecard":{"metas":[["2026-11","ROPA","VALLEJO",300,"fixture"],["2026-11","OTROS","VALLEJO",400,"fixture"],["2026-12","ROPA","VALLEJO",900,"fixture"]]}}),))
                db.execute("CREATE TABLE v(fecha TEXT,tienda TEXT,familia TEXT,pesos REAL,piezas REAL)")
                db.executemany("INSERT INTO v VALUES (?,?,?,?,?)",[("2025-11-15","VALLEJO","ROPA",100,1),("2025-11-15","VALLEJO","OTROS",150,2),("2026-11-15","VALLEJO","ROPA",220,3),("2026-11-15","VALLEJO","OTROS",330,4),("2026-12-15","VALLEJO","ROPA",999,9)])
            metrics,_=escalafon.metrics(dbpath,"2026-11")
            self.assertEqual(metrics[("VALLEJO","ROPA")],(100,220,300))
            self.assertEqual(metrics[("VALLEJO","OTROS")],(150,330,400))
            ref={"rows":{"VALLEJO":555,"PUEBLA":222},"source":"plantilla de prueba"}
            m,notes=escalafon.metrics(dbpath,"2026-11",ref)
            self.assertEqual(m[("VALLEJO","OTROS")][2],400) # oficial tiene prioridad
            self.assertEqual(m[("PUEBLA","OTROS")][2],222)
            self.assertTrue(any("PPTO OL de referencia" in n for n in notes))
            vals=[None]*65;vals[0]="VALLEJO";vals[6]="ROPA";vals[5]="OTRAS LÍNEAS"
            counts={("VALLEJO","ROPA"):[10,2,5,1],("VALLEJO","OTROS"):[20,3,40,4]}
            out=escalafon.calculate(vals,metrics,model_counts=counts)
            self.assertEqual([out[i-1] for i in (10,11,14,17,18,21,22)], [100,220,300,10,2,5,1])
            self.assertEqual([out[i-1] for i in (38,39,42,45,46,49,50)], [150,330,400,20,3,40,4])
            vals[5]=None;vals[37]=999
            self.assertIsNone(escalafon.calculate(vals,metrics,model_counts=counts)[37])

    def test_snapshot_y_control(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)/"escalafon";root.mkdir()
            d={"period":"2026-11","cut":"2026-12-18","sales_end":"2026-11-30","groups":{"ROPA":{"rows":{"VALLEJO":[10,2,6,1]},"controls":{"VALLEJO":[3,220]},"policy":["linea"]}}}
            d["budget_reference"]={"source":"plantilla noviembre","rows":{"VALLEJO":300}}
            obj=modelos.validate(d,canonical)
            self.assertEqual(obj["sales_start"],"2026-11-01")
            path=root/"modelos"/"v2"/"2026-11"/"2026-11-30_2026-12-18.json";path.parent.mkdir(parents=True);path.write_text(json.dumps(obj))
            # Un paquete obsoleto no puede reaparecer por cambiar el mes.
            (root/"modelos"/"2026-12-18.json").write_text(json.dumps({"ROPA":{"rows":{"VALLEJO":[99,99,99,99]}}}))
            counts,notes=modelos.load(root,"2026-11")
            self.assertEqual(counts[("VALLEJO","ROPA")],[10,2,6,1]);self.assertIn("referencia",notes[0])
            self.assertEqual(modelos.load(root,"2026-12")[0],{})
            self.assertEqual(modelos.load_budget_reference(root,"2026-11")["rows"]["VALLEJO"],300)
            self.assertEqual(modelos.load_budget_reference(root,"2026-12"),{})
            dbpath=Path(t)/"agregado.sqlite"
            with sqlite3.connect(dbpath) as db:
                db.execute("CREATE TABLE v(fecha TEXT,tienda TEXT,familia TEXT,piezas REAL,pesos REAL)")
                db.execute("INSERT INTO v VALUES ('2026-11-15','VALLEJO','ROPA',3,220)")
            self.assertEqual(modelos.mismatches(obj,dbpath,canonical),[])
            with sqlite3.connect(dbpath) as db:db.execute("UPDATE v SET piezas=4")
            self.assertEqual(modelos.mismatches(obj,dbpath,canonical),[("VALLEJO","ROPA")])
            self.assertEqual(modelos.load(root,"2026-11",dbpath)[0],{})

    def test_worker_reglas(self):
        import shutil
        if not shutil.which("node"):self.skipTest("Node no instalado")
        # Prueba el worker de producción directamente, con filas pequeñas en lugar de archivos.
        js=WORKER.split("self.onmessage=async")[0]+"\nconst storeAliases="+json.dumps(ALIASES)+";\n"+modelos.JS
        js="globalThis.self=globalThis;let output;globalThis.postMessage=d=>output=d;\n"+js+"""
book=async (file)=>({sheets:new Map([['Sheet',null]]),rows:async function*(){for(let i=0;i<file.length;i++)yield [i+1,file[i]]}});
const it=(f,p,a,ex,status)=>({A:'VALLEJO',B:f,C:p,D:a,E:ex,F:status});
const inv=[{A:'Tienda',B:'Familia',C:'ID_Art Padre',D:'ID_Art',E:'Existencia Tienda',F:'Estatus'},
it('ROPA','p1','a1',3,'Vigente'),it('ROPA','p1','-',3,'Vigente'),
it('ROPA','p2','a3',5,'Próximo a salir'),it('ROPA','p3','a4',6,'Próximo a salir'),
it('ROPA','p4','a5',7,'Oferta por descontinuar'),it('ROPA','p5','a6',8,'Outlet por descontinuar'),
it('ROPA','p6','a7',6,'Vigente'),it('ROPA','p6','a8',1,'Oferta'),it('ROPA','p7','a9',10,'Otro'),
it('OTROS','p1','a1',7,'OUTLET')];
const dateHdr={},hdr={A:'Tienda',B:'Familia RLN',C:'Id Art',D:'Art Padre'};
for(let d=1;d<=30;d++){let x=''+d;dateHdr['P'+d]=dateHdr['M'+d]=String(d).padStart(2,'0')+'/11/2026';hdr['P'+d]='Ventas Neta Pzs';hdr['M'+d]='Venta Neta en $'}
const sales=[dateHdr,hdr,{A:'VALLEJO',B:'ROPA',C:'a4',D:'p3',P1:1,M1:100},{A:'VALLEJO',B:'ROPA',C:'a6',D:'p5',P2:1,M2:200},{A:'VALLEJO',B:'OTROS',C:'a1',D:'p1',P1:0,M1:0}];
await self.onmessage({data:{period:'2026-11',sales_end:'2026-11-30',cut:'2026-12-18',inv:[inv],sales:[sales],policy:[]}});
if(output.type!=='done')throw Error(JSON.stringify(output));
if(JSON.stringify(output.result.groups.ROPA.rows.VALLEJO)!=='[3,1,3,2]')throw Error(JSON.stringify(output));
if(JSON.stringify(output.result.groups.OTROS.rows.VALLEJO)!=='[0,0,1,1]')throw Error(JSON.stringify(output));
if(output.result.groups.ROPA.mixed!==1||output.result.groups.ROPA.excluded!==1)throw Error(JSON.stringify(output));
if(JSON.stringify(output.result.groups.ROPA.controls.VALLEJO)!=='[2,300]')throw Error(JSON.stringify(output));
if(statusGroup('LINEA')!==0||statusGroup('LINEA POR INVENTARIO')!==0||statusGroup('DESCONTINUADO')!==null)throw Error('Política incorrecta');
"""
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/"worker.mjs";path.write_text(js)
            subprocess.run(["node",str(path)],check=True,capture_output=True,text=True)
if __name__=="__main__":unittest.main()
