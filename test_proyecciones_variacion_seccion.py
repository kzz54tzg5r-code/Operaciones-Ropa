"""Regresión de escenarios por sección, sin datos reales ni escrituras persistentes."""
import sqlite3
import unittest
from datetime import date
from urllib.parse import urlencode
from starlette.requests import Request

from reportes_privados_integracion import (
    parse_section_variations, projection_section_controls, projection_total_control, parse_total_projection, query_data,
    request_section_variations, SECTION_VARIATION_PREFIX,
)
from reportes_privados_recortes import pdf, png, html, fmt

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
        self.assertEqual(base,self.rows(self.run_report({},25)))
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
        d=self.run_report({"CALCETINES":"0","PERFUMES":"-37.5"},None,"OTROS")
        rows=self.rows(d)
        self.assertNotIn("NAVIDAD",rows)
        self.assertEqual(rows["CALCETINES"][10],3000)
        self.assertEqual(rows["PERFUMES"][10],1875)
        self.assertEqual(rows["TOTAL CC"][10],4875)
        rows=self.rows(self.run_report({"ROPA DAMA":"0"},50))
        self.assertEqual(rows["ROPA DAMA"][10],3000)
        self.assertEqual(rows["ROPA CABALLERO"][10],5000)
    def test_total_target_by_tendency_and_pinned_sections(self):
        # Distinct tendencies, different historical amounts and different real sales.
        self.db.execute("UPDATE v SET pesos=200 WHERE familia='ROPA' AND grupo='ROPA CABALLERO' AND fecha LIKE '2025-%'")
        self.db.execute("UPDATE v SET pesos=220 WHERE familia='ROPA' AND grupo='ROPA CABALLERO' AND fecha LIKE '2026-%'")
        self.db.execute("UPDATE v SET pesos=150 WHERE familia='ROPA' AND grupo='ROPA INFANTIL' AND fecha LIKE '2026-%'")
        base=self.rows(self.run_report())
        d=self.run_report(adjustment=30.5)
        rows=self.rows(d)
        self.assertAlmostEqual(rows["TOTAL CC"][11],0.305)
        self.assertAlmostEqual(rows["TOTAL CC"][10],rows["TOTAL CC"][2]*1.305)
        factors=[(rows[g][10]-rows[g][6])/(base[g][10]-base[g][6]) for g in self.groups]
        for f in factors:self.assertAlmostEqual(f,factors[0])
        for i,g in enumerate(self.groups,1):
            self.assertEqual(rows[g][:10],base[g][:10])
            self.assertAlmostEqual(sum(r[8] for r,_ in d["recortes"][i]["rows"]),rows[g][10])
        self.assertIn('value="30.5"',projection_total_control(d))
        self.assertIn('placeholder="30.5"',projection_total_control(d))
        self.assertIn('name="proyeccion_total_pct"',projection_total_control(d))
        self.assertIn('objetivo TOTAL CC 30.5%',d["recortes"][0]["note"])
        pinned=self.rows(self.run_report({"ROPA DAMA":"20"},30.5))
        self.assertAlmostEqual(pinned["ROPA DAMA"][11],0.20)
        self.assertAlmostEqual(pinned["TOTAL CC"][11],0.305)
        self.assertAlmostEqual(sum(pinned[g][10] for g in self.groups),pinned["TOTAL CC"][10])
        with self.assertRaisesRegex(ValueError,"menor que la venta real"):
            self.run_report(adjustment=-99)
        with self.assertRaisesRegex(ValueError,"No hay secciones automáticas"):
            self.run_report({g:"25" for g in self.groups},30)
        # Changing target clears existing manual parameters; editing a section without changing target retains it.
        q={SECTION_VARIATION_PREFIX+"ROPA DAMA":"20","proyeccion_total_pct":"30.5","proyeccion_total_anterior":"25"}
        request=Request({"type":"http","query_string":urlencode(q).encode()})
        self.assertEqual(request_section_variations(request,reset_for_total_change=True),{})
        q["proyeccion_total_anterior"]="30.50"
        request=Request({"type":"http","query_string":urlencode(q).encode()})
        self.assertEqual(request_section_variations(request,reset_for_total_change=True),{"ROPA DAMA":"20"})
        ol=self.run_report(adjustment=12.75,family="OTROS")
        self.assertAlmostEqual(self.rows(ol)["TOTAL CC"][11],0.1275)
        self.assertEqual(fmt(self.rows(ol)["TOTAL CC"][11],ol["recortes"][0]["k"][11]),"12.75%")
        self.assertTrue(pdf(d["recortes"][0],"Prueba").startswith(b"%PDF"))
        self.assertTrue(png(d["recortes"][0],"Prueba").startswith(b"\x89PNG"))
    def test_query_and_validation(self):
        query=urlencode({SECTION_VARIATION_PREFIX+"ROPA DAMA":"0",SECTION_VARIATION_PREFIX+"LENCERIA":"-12.5","proyeccion_pct":"100"})
        request=Request({"type":"http","query_string":query.encode()})
        self.assertEqual(parse_section_variations(request_section_variations(request)),{"ROPA DAMA":0.0,"LENCERIA":-12.5})
        with self.assertRaisesRegex(ValueError,"menor que la venta real"):
            self.run_report({"ROPA DAMA":"-50"})
        for invalid in ("nan","inf","-101","1001","texto"):
            with self.assertRaises(ValueError):parse_section_variations({"ROPA DAMA":invalid})
            with self.assertRaises(ValueError):parse_total_projection(invalid)

if __name__=="__main__":unittest.main()
