"""Regresión de metas proporcionales, comparativos al mismo día y recortes V2."""
import sqlite3,json,unittest
from unittest.mock import patch
from datetime import date
from io import BytesIO
from reportes_posicionamiento_metas import ORDER,STORES
from reportes_privados_integracion import query_data,REPORTS
from reportes_privados_recortes import html,pdf,png,render_blocks,with_store_suffix,weekly_header_cells,cell_color
from PIL import Image

class SameDayReports(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.db.executescript("""
        CREATE TABLE v(fecha TEXT,tienda TEXT,familia TEXT,grupo TEXT,subcat TEXT,disney INTEGER,piezas REAL,dev REAL,pesos REAL,costo REAL);
        CREATE TABLE i(fecha TEXT,tienda TEXT,familia TEXT,grupo TEXT,subcat TEXT,disney INTEGER,existencia REAL,transito REAL,total REAL,inversion REAL,sug7 REAL,invalidas REAL);
        CREATE TABLE meta(json TEXT);
        """)
        weights={code:1/len(STORES) for code in STORES}
        plan={"metas_miles":{name:31 for name in ORDER},"participacion":weights}
        self.db.execute("INSERT INTO meta VALUES (?)",(json.dumps({"posicionamiento":{"2026-12":plan,"2026-11":dict(plan,metas_miles={name:30 for name in ORDER})}}),))
        self.env=patch.dict("os.environ",{"RC_LENCERIA_METAS_2026":json.dumps({"VALLEJO":[31000]*12}),"RC_CALCETAS_REGLA":json.dumps({"VALLEJO":weights["VAL"]}),"RC_CALCETAS_META_PV_2026":"{}","RC_POS_BOLSA_META_V3":"{}"})
        self.env.start();self.addCleanup(self.env.stop);self.addCleanup(self.db.close)
        # Different actual days (1, 2, 4) from historical full month, and from the inventory cut.
        for year,days,amount in [(2025,range(1,32),100),(2026,(1,2,4),150)]:
            for dd in days:
                for family,group,sub in [("OTROS","CALCETINES","CALCETAS"),("OTROS","BOLSAS","BOLSA"),("ROPA","LENCERIA","PIJAMA")]:
                    self.db.execute("INSERT INTO v VALUES (?,?,?,?,?,?,?,?,?,?)",(date(year,12,dd).isoformat(),"VALLEJO",family,group,sub,0,1,0,amount,10))
        self.db.execute("INSERT INTO i VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",("2026-12-02","VALLEJO","OTROS","CALCETINES","CALCETAS",0,50,0,50,0,10,0))
    def report(self,r,f="OTROS",store="VALLEJO"):
        return query_data(self.db,"2026-12-01","2026-12-20",r,f,store,"2026-12-02")["recortes"][0]
    def test_v2_one_sheet_and_budget(self):
        t=self.report("posicionamiento_v2")
        self.assertIn("posicionamiento_v2",REPORTS)
        sections=t["sections"]
        self.assertEqual([section["weekly_header"]["name"] for section in sections],list(ORDER)+["TOTAL GENERAL"])
        rows={section["title"]:section["weekly_header"]["summary"] for section in sections}
        calc=rows["CALCETAS"]
        self.assertEqual(calc[2],300)
        self.assertAlmostEqual(calc[3],3000/17)
        self.assertEqual(calc[4],450)
        self.assertEqual(calc[5],150)
        self.assertAlmostEqual(calc[7],.5)
        self.assertEqual(calc[12:], [50,10,5])
        self.assertEqual(rows["TOTAL GENERAL"][4],900)
        self.assertAlmostEqual(rows["TOTAL GENERAL"][3],7*3000/17)
        old=self.report("posicionamiento")
        first=next(r for r,k in old["rows"] if k=="total" and r[0]=="Total CALCETAS")
        self.assertAlmostEqual(first[3],calc[3])
        self.assertEqual(first[6],calc[4])
        self.assertIn("3 días",old["note"])
        markup=html(t,"Prueba","","")
        self.assertIn("POSICIONAMIENTO V2",markup)
        self.assertEqual(markup.count('<table class="rc-matrix"'),8)
        self.assertEqual(markup.count('class="weekly-title"'),24)
        self.assertNotIn('class="weekly-summary"',markup)
        self.assertNotIn(">VALLEJO<",markup)
        self.assertNotIn(">TDA<",markup)
        self.assertIn(">VAL<",markup)
        for section in sections:
            compact=with_store_suffix(section)
            header=weekly_header_cells(compact)
            self.assertEqual(len(header),1)
            self.assertEqual([(j,n,label.replace("\n"," ")) for j,n,label,*_ in header[0][1]],[(0,2,section["title"]),(2,10,"1 AL 4 DE DICIEMBRE · VTA"),(12,3,"EXISTENCIA")])
            self.assertEqual(section["rows"][-1][0][2:],section["weekly_header"]["summary"][2:])
            self.assertEqual(section["rows"][-1][1],"total")
        self.assertEqual(len(set(tuple(geo[0]) for _,geo,_,_ in render_blocks(t,"Prueba"))),1)

        self.assertTrue(pdf(t,"Prueba").startswith(b"%PDF"))
        self.assertTrue(png(t,"Prueba").startswith(b"\x89PNG"))
        full=self.report("posicionamiento_v2",store="TODAS")
        self.assertEqual([len(section["rows"]) for section in full["sections"]],[18]*7+[1])
        self.assertEqual(sum(len(section["rows"]) for section in full["sections"][:-1]),7*18)
        doc=pdf(full,"Prueba")
        self.assertTrue(doc.startswith(b"%PDF"))
        self.assertIn(b"/Count 1",doc)
        with Image.open(BytesIO(png(full,"Prueba"))) as im:self.assertGreater(im.height,1000)
    def test_calcetas_and_lenceria_same_days(self):
        c=self.report("calcetas")["weekly_header"]["summary"]
        l=self.report("lenceria_semanal","ROPA")["weekly_header"]["summary"]
        for row in (c,l):
            self.assertEqual(row[2],300)
            self.assertEqual(row[4],450)
            self.assertAlmostEqual(row[7],.5)
        self.assertAlmostEqual(c[3],3000/17)
        self.assertAlmostEqual(l[3],3000)
    def test_lenceria_compact_footer(self):
        t=self.report("lenceria_semanal","ROPA",store="TODAS")
        compact=with_store_suffix(t)
        self.assertEqual(len(compact["h"]),15)
        self.assertNotIn("TDA",compact["h"])
        rows=compact["rows"]
        self.assertEqual({r[1] for r,k in rows if not k},set(STORES)|{"DAR","COM"})
        self.assertEqual(len(rows),20)
        self.assertFalse(any(k=="category" for _,k in rows))
        self.assertEqual(rows[-1],(t["weekly_header"]["summary"],"total"))
        headers=weekly_header_cells(compact)
        self.assertEqual(len(headers),1)
        self.assertEqual([(j,n,label) for j,n,label,*_ in headers[0][1]],[(0,2,"LENCERÍA"),(2,10,"1 AL 4 DE DICIEMBRE · VTA"),(12,3,"EXISTENCIA")])
        self.assertEqual(cell_color(compact,4,450,""),"#bce4ef")
        markup=html(t,"Prueba","","")
        self.assertNotIn(">VALLEJO<",markup)
        self.assertNotIn(">TDA<",markup)
        self.assertNotIn('class="weekly-summary"',markup)
        self.assertLess(markup.index(">LENCERÍA<"),markup.index(">VAL<"))
        self.assertLess(markup.index(">VAL<"),markup.index(">TOTAL<"))
        self.assertNotIn("LENCERÍA · TOTAL DEL",markup)
        self.assertIn('colspan="2" style="background:#bce4ef;color:#111;text-align:left;font-weight:bold">TOTAL',markup)
        self.assertIn(b"/Count 1",pdf(t,"Prueba"))
        with Image.open(BytesIO(png(t,"Prueba"))) as im:self.assertGreater(im.width,im.height)
        c=with_store_suffix(self.report("calcetas"))
        self.assertIn("TDA",c["h"])
        self.assertEqual(len(weekly_header_cells(c)),2)

    def test_compact_pdf_without_repeated_banner(self):
        for report,family in (("lenceria_semanal","ROPA"),("posicionamiento_v2","OTROS")):
            t=self.report(report,family,store="TODAS")
            with patch("reportes_privados_recortes._draw_pdf",wraps=__import__("reportes_privados_recortes")._draw_pdf) as draw:
                doc=pdf(t,"Fecha repetida")
                self.assertTrue(doc.startswith(b"%PDF"))
                self.assertIn(b"/Count 1",doc)
                self.assertTrue(all(not call.args[4] for call in draw.call_args_list))
                self.assertTrue(draw.call_args_list[-1].args[5])
            self.assertTrue(render_blocks(t,"Prueba")[0][2]) # PNG unchanged
        c=self.report("calcetas")
        with patch("reportes_privados_recortes._draw_pdf",wraps=__import__("reportes_privados_recortes")._draw_pdf) as draw:
            pdf(c,"Prueba")
            self.assertTrue(draw.call_args.args[4])

    def test_v2_pdf_omits_only_grand_total(self):
        t=self.report("posicionamiento_v2",store="TODAS")
        with patch("reportes_privados_recortes._draw_pdf",wraps=__import__("reportes_privados_recortes")._draw_pdf) as draw:
            doc=pdf(t,"Prueba")
            self.assertIn(b"/Count 1",doc)
            self.assertEqual([call.args[1]["weekly_header"]["name"] for call in draw.call_args_list],list(ORDER))
            self.assertEqual([len(call.args[1]["rows"]) for call in draw.call_args_list],[18]*7)
            self.assertEqual([call.args[5] for call in draw.call_args_list],[False]*6+[True])
        self.assertEqual(len(t["sections"]),8)
        self.assertIn("TOTAL GENERAL",html(t,"Prueba","",""))
        self.assertEqual(len(render_blocks(t,"Prueba")),8)

    def test_missing_prior_is_not_a_false_comparison(self):
        self.db.execute("DELETE FROM v WHERE fecha='2025-12-04' AND familia='OTROS'")
        for r in ("posicionamiento_v2","calcetas"):
            t=self.report(r)
            self.assertIsNone(t["weekly_header"]["summary"][2])
            self.assertIsNone(t["weekly_header"]["summary"][7])
            self.assertIn("incompleto",t["note"])

if __name__=="__main__":unittest.main()
