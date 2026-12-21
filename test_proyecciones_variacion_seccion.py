"""Regresión de escenarios por sección, sin datos reales ni escrituras persistentes."""
import sqlite3
import unittest
from datetime import date
from urllib.parse import urlencode
from starlette.requests import Request

from reportes_privados_integracion import (
    parse_section_variations, projection_section_controls, query_data,
    request_section_variations, SECTION_VARIATION_PREFIX,
)
from reportes_privados_recortes import pdf, png, html

class ProjectionSectionTest(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.db.executescript("""
        CREATE TABLE v(fecha TEXT,tienda TEXT,familia TEXT,grupo TEXT,subcat TEXT,disney INTEGER,piezas REAL,dev REAL,pesos REAL,costo REAL);
        CREATE TABLE i(fecha TEXT,tienda TEXT,familia TEXT,grupo TEXT,subcat TEXT,disney INTEGER,existencia REAL,transito REAL,total REAL,inversion REAL,sug7 REAL,invalidas REAL);
        CREATE TABLE meta(json TEXT);
        INSERT INTO meta VALUES ('{}');
        """)
        self.groups=["ROPA DAMA","ROPA CABALLERO","ROPA INFANTIL","LENCERIA"]
        for family,groups in (("ROPA",self.groups),("OTROS",["CALCETINES","PERFUMES","NAVIDAD"])):
            for g in groups:
                for year,days,amount in ((2024,30,80),(2025,30,100),(2026,15,125)):
                    for day in range(1,days+1):
                        self.db.execute("INSERT INTO v VALUES (?,?,?,?,?,?,?,?,?,?)",(date(year,11,day).isoformat(),"VALLEJO",family,g,"X",0,1,0,amount,50))
        self.addCleanup(self.db.close)
    def run_report(self,overrides=None,adjustment=None,family="ROPA"):
        return query_data(self.db,"2026-11-01","2026-11-15","proyecciones",family,"TODAS","",adjustment,"gral",overrides)
    def rows(self,result):
        return {row[0]:row for row,_ in result["recortes"][0]["rows"]}
    def test_default_manual_reset_and_totals(self):
        base=self.rows(self.run_report())
        self.assertEqual(base,self.rows(self.run_report({},100)))
        self.assertEqual(base,self.rows(self.run_report({"ROPA DAMA":""})))
        d=self.run_report({"ROPA DAMA":"10"})
        rows=self.rows(d)
        self.assertEqual(base["ROPA DAMA"][10],3750)
        self.assertAlmostEqual(rows["ROPA DAMA"][10],3300)
        self.assertAlmostEqual(rows["ROPA DAMA"][11],0.10)
        self.assertEqual(rows["ROPA DAMA"][:10],base["ROPA DAMA"][:10])
        self.assertEqual(rows["ROPA CABALLERO"],base["ROPA CABALLERO"])
        self.assertEqual(rows["TOTAL CC"][10],base["TOTAL CC"][10]-450)
        self.assertEqual(rows["Subtotal Ropa"][10],base["Subtotal Ropa"][10]-450)
        detail=d["recortes"][1]
        self.assertAlmostEqual(sum(r[8] for r,_ in detail["rows"]),rows["ROPA DAMA"][10])
        self.assertAlmostEqual(detail["rows"][15][0][8],95)
        self.assertIn("crecimiento de cierre manual 10% vs 2025",detail["note"])
        inputs=projection_section_controls(d)
        self.assertIn('value="10.0"',inputs["ROPA DAMA"])
        self.assertIn('placeholder="25.0"',inputs["ROPA CABALLERO"])
        self.assertNotIn("Subtotal Ropa",inputs)
        rendered=html(d["recortes"][0],"Prueba","","",projection_inputs=inputs,projection_form_id="rc-projection-filters")
        self.assertEqual(rendered.count('class="rc-projection-input"'),4)
        self.assertIn('Aplicar proyección',rendered)
        self.assertIn('form="rc-projection-filters"',rendered)
        # Exporta la misma matriz, sin controles HTML.
        self.assertNotIn('rc-projection-input"><input',html(d["recortes"][0],"Prueba","",""))
        self.assertTrue(pdf(d["recortes"][0],"Prueba").startswith(b"%PDF"))
        self.assertTrue(png(d["recortes"][0],"Prueba").startswith(b"\x89PNG"))
    def test_ol_manual_zero_negative_and_global(self):
        d=self.run_report({"CALCETINES":"0","PERFUMES":"-37.5"},50,"OTROS")
        rows=self.rows(d)
        self.assertNotIn("NAVIDAD",rows)
        self.assertEqual(rows["CALCETINES"][10],3000)
        self.assertEqual(rows["PERFUMES"][10],1875)
        self.assertEqual(rows["TOTAL CC"][10],4875)
        rows=self.rows(self.run_report({"ROPA DAMA":"0"},50))
        self.assertEqual(rows["ROPA DAMA"][10],3000)
        self.assertEqual(rows["ROPA CABALLERO"][10],3562.5)
    def test_query_and_validation(self):
        query=urlencode({SECTION_VARIATION_PREFIX+"ROPA DAMA":"0",SECTION_VARIATION_PREFIX+"LENCERIA":"-12.5","proyeccion_pct":"100"})
        request=Request({"type":"http","query_string":query.encode()})
        self.assertEqual(parse_section_variations(request_section_variations(request)),{"ROPA DAMA":0.0,"LENCERIA":-12.5})
        with self.assertRaisesRegex(ValueError,"menor que la venta real"):
            self.run_report({"ROPA DAMA":"-50"})
        for invalid in ("nan","inf","-101","1001","texto"):
            with self.assertRaises(ValueError):parse_section_variations({"ROPA DAMA":invalid})

if __name__=="__main__":unittest.main()
