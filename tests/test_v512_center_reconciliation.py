"""V512: actual pieces, capped achievement and identical staffing in web/PDF."""
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
import json
import subprocess

from pypdf import PdfReader
from v375_center_card_metrics import center_card_metrics
from v512_center_summary import build_center_summary
from v272_center_pdf_parity_patch import install

ROOT = Path(__file__).resolve().parents[1]


def sample():
    return {
        "period_type":"day","period_value":"2026-12-15",
        "stores":[
            {"store":"Vallejo","is_project":True,"total_pzs":9000,"total_para_ubicar":7000,
             "dev_pzs":100,"muertos":200,"probador":100,"cajas":100,"pendiente_anterior":8500,
             "acondicionado":9500,"ubicado":8000,"recorridos":5,"pendiente_acondicionar":0,"pendiente_ubicar":0},
            {"store":"Ecatepec","is_project":True,"total_pzs":2000,"total_para_ubicar":3000,
             "dev_pzs":500,"muertos":200,"probador":200,"cajas":100,"pendiente_anterior":1000,
             "acondicionado":1000,"ubicado":1000,"recorridos":1,"pendiente_acondicionar":1000,"pendiente_ubicar":2000},
        ],
        "metrics":{"total_pzs":11000,"dev_pzs":600,"muertos":400,"probador":300,"cajas":200,
                   "pendiente_anterior":9500,"acondicionado":10500,"ubicado":9000,
                   "recorridos":6,"meta_recorridos":10,"pct_recorridos":60},
        "goals":{"productividad_diaria":1000},
        "productivity":[{"store":"Vallejo","employee_no":"1","pieces":950},
                        {"store":"Ecatepec","employee_no":"2","pieces":650}],
        "project_stores":["Vallejo","Ecatepec"],"available_dates":["2026-12-15"],
        "score_by_store":[{"store":"Vallejo", "recorridos_goal":5},{"store":"Ecatepec","recorridos_goal":5}],
        "recovery_by_store":[],
    }


def test_actual_card_pieces_and_capped_achievement_are_independent():
    data=sample()
    original=json.dumps(data,sort_keys=True)
    result=center_card_metrics(data)
    assert result["acondicionado_registrado"]==10500
    assert result["ubicado_registrado"]==9000
    assert result["acondicionado"]==10000
    assert result["ubicado"]==8000
    assert result["pct_ubicado"]==80
    assert result["total_para_ubicar"]==10000
    assert result["pendiente_ubicar"]==2000
    assert json.dumps(data,sort_keys=True)==original
    source=(ROOT/"v240_center_routes_calendar_patch.py").read_text()
    assert "monthlyCrossTable(cardDisplay" in source
    assert "mt.ubicado_registrado??data?.metrics?.ubicado" in source


def test_python_pdf_and_javascript_web_use_same_staffing_and_totals():
    data=sample()
    # The fixture never uses production data; test all query types and selected-store scope.
    tests=[("day","2026-12-15","Compañía"),("week","2026-W50","Compañía"),
           ("month","2026-12","Vallejo"),("year","2026","Compañía")]
    script="""const fs=require('fs'),vm=require('vm');let input=JSON.parse(fs.readFileSync(0,'utf8'));
    const window={};vm.runInNewContext(fs.readFileSync('web/centro_indicadores_v448.js','utf8'),{
       window,document:{readyState:'loading',addEventListener(){}}});
    const result=input.tests.map(([period_type,period_value,store])=>window.OR448_BUILD_SUMMARY(input.data,null,{period_type,period_value,store,today:'2026-12-16'}));
    console.log(JSON.stringify(result));"""
    result=subprocess.run(["node","-e",script],input=json.dumps({"tests":tests,"data":data}),
                          cwd=ROOT,text=True,capture_output=True,check=True)
    js=json.loads(result.stdout)
    for (period,value,scope),j in zip(tests,js):
        rows,total=build_center_summary(data,period,value,scope,today="2026-12-16")
        keys=["store","collaborators","requiredCollaborators","additionalCollaborators","theoreticalGap",
              "ingresosPieces","pendingUbicar","average","productivityPct","acondPieces","ubicadoPieces",
              "recorridosPieces","staffingDiagnosis","score"]
        assert [{k:x.get(k) for k in keys} for x in rows]==[{k:x.get(k) for k in keys} for x in j["rows"]]
        for k in total:
            assert total[k]==j["total"][k], (period,k,total[k],j["total"][k])
    daily,_=build_center_summary(data,"day","2026-12-15","Compañía",today="2026-12-16")
    by={x["store"]:x for x in daily}
    assert by["Vallejo"]["additionalCollaborators"]==15
    assert by["Ecatepec"]["theoreticalGap"]==4
    assert by["Ecatepec"]["additionalCollaborators"]==0


def test_pdf_cards_show_new_income_actual_pieces_and_recommended_staffing():
    data=sample()
    module=SimpleNamespace(_build_operations_pdf=lambda *_:b"fallback",
                            _operations_export_sections=lambda d:(d["stores"],d["recovery_by_store"]))
    install(module)
    pdf=module._build_operations_pdf(data,"Centro Operativo","Compañía")
    text=" ".join(" ".join(p.extract_text().split()) for p in PdfReader(BytesIO(pdf)).pages)
    assert "Ingresos nuevos 1,500" in text
    assert "Carga para acond.: 11,000 pzas" in text
    assert "Acondicionado registrado 10,500" in text
    assert "Ubicado registrado 9,000" in text
    assert "80.0% avance topado por tienda" in text
    assert "recomendados" in text
    assert "Baja productividad" in text
    assert "Evaluar refuerzo" in text
