const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

// Probar el mismo cálculo de las vistas y el PDF, sin montar el panel.
const source = fs.readFileSync(path.join(__dirname, '../../web/centro_indicadores_v448.js'), 'utf8');
const window = {};
vm.runInNewContext(source, {window, document: {readyState: 'loading', addEventListener() {}}});
const build = window.OR448_BUILD_SUMMARY;
const day = {period_type: 'day', period_value: '2026-12-15', today:'2026-12-16'};

test('sin productividad medible se conserva la brecha teórica sin recomendar refuerzos', () => {
  const stores = [
    {store: 'A', total_pzs: 785, acondicionado: 785, ubicado: 785, pendiente_ubicar: 0},
    {store: 'B', ingresos: 785, pendiente_ubicar: 785},
    {store: 'C', total_pzs: 392},
    {store: 'D', total_pzs: 0},
  ];
  const {rows, total} = build({stores}, null, day);
  assert.ok(rows.every(r=>r.additionalCollaborators===0 && r.theoreticalGap===r.requiredCollaborators && r.productivityPct===null && r.staffingDiagnosis==='Validar plantilla'));
  assert.equal(total.additionalCollaborators, 0);
  assert.equal(total.pendingUbicar, 1177);
  assert.equal(total.collaborators, 0);
});

test('el refuerzo positivo sólo se recomienda a partir de 90% de productividad', () => {
  const request = (pieces, workload=2500) => build({
    goals:{productividad_diaria:1000},
    stores:[{store:'A', total_pzs:workload/2, acondicionado:1, pendiente_ubicar:50}],
    productivity:[{store:'A',name:'X',pieces}, {store:'A',name:'Y',pieces}],
  }, null, day).rows[0].additionalCollaborators;
  assert.equal(request(899), 0);
  assert.equal(request(899.9), 0);
  assert.equal(request(900), 1);
  assert.equal(request(999), 1);
  assert.equal(request(1000), 1);
  assert.equal(request(1050,4500), 3);
  assert.equal(request(900,2000), 0);
  assert.equal(request(1000,1500), 0);
});

test('el total suma las brechas positivas por tienda y mantiene el diagnóstico', () => {
  const data = {
    goals:{productividad_diaria:1000},
    stores:[{store:'A', total_pzs:1500, acondicionado:1}, {store:'B', total_pzs:5000, acondicionado:1}],
    productivity:[{store:'A',name:'X',pieces:900}, {store:'B',name:'Y',pieces:300}],
  };
  const {total,rows}=build(data,null,day);
  assert.equal(total.productivityPct,60);
  assert.equal(total.additionalCollaborators,2);
  assert.equal(rows.find(r=>r.store==='B').additionalCollaborators,0);
  assert.equal(rows.find(r=>r.store==='B').theoreticalGap,9);
  const digital={use_digital:true,productivity:[
    {store:'A',employee_no:1,activity:'Acondicionado',pieces:450},
    {store:'A',employee_no:1,activity:'Ubicado',pieces:449},
    {store:'A',employee_no:1,activity:'Recolección',pieces:500},
  ]};
  assert.equal(build(data,digital,day).total.additionalCollaborators,2);
});

test('se respeta la base independiente de ubicación y la meta configurada', () => {
  const stores = [{store: 'A', total_pzs: 100, total_para_ubicar: 450, acondicionado:1, pendiente_ubicar: 0}];
  const data = {stores, goals: {productividad_diaria: 500}, productivity:[{store:'A',name:'X',pieces:450}]};
  assert.equal(build(data, null, day).total.additionalCollaborators, 1);
  stores[0].total_para_ubicar = 0;
  stores[0].total_pzs = 500;
  assert.equal(build(data, null, day).total.additionalCollaborators, 0);
});

test('la capacidad usa días laborables del periodo y el corte de los datos', () => {
  const stores = [{store: 'Vallejo', total_pzs: 12000, acondicionado:1}];
  const required = (period_type, period_value, days, available_dates=[]) =>
    build({stores, available_dates, productivity:[{store:'Vallejo',name:'X',pieces:784*days}]},
      null, {period_type, period_value}).total.additionalCollaborators;
  assert.equal(required('day', '2026-12-01', 1), 30);
  assert.equal(required('week', '2026-W50', 6), 5);
  assert.equal(required('month', '2026-05', 27), 1);
  assert.equal(required('month', '2026-12', 6, ['2026-12-07']), 5);
  assert.equal(required('month', '2026-12', 1, ['2026-11-30']), null);
  assert.equal(required('year', '2026', 313), 0);
});

test('totales ponderados sobre el filtro y por tienda, sin duplicar las capturas', () => {
  const stores = [
    {store:'Vallejo', total_pzs:100, acondicionado:100, ubicado:80, recorridos:15},
    {store:'Ecatepec', total_pzs:300, acondicionado:100, ubicado:20, recorridos:0},
    {store:'Centro', total_pzs:900, acondicionado:900, ubicado:900, recorridos:40},
  ];
  const data = {stores, metrics:{meta_recorridos:30}, productivity:[
    {store:'Vallejo', name:'X', pieces:1000}, {store:'Ecatepec', name:'Y', pieces:90},
    {store:'Ecatepec', name:'Z', pieces:30}, {store:'Centro', name:'A', pieces:500},
  ]};
  const digital = {use_digital:true, productivity:[
    {store:'Vallejo', employee_no:1, activity:'Acondicionado', pieces:100},
    {store:'Vallejo', employee_no:1, activity:'Ubicado', pieces:80},
    {store:'Vallejo', employee_no:1, activity:'Recolección', pieces:200},
  ]};
  const request = {period_type:'month', period_value:'2026-05', store:'Compañía'};
  const {rows, total} = build(data, digital, request);
  assert.equal(rows.length, 2);
  assert.equal(total.additionalCollaborators, 0);
  assert.equal(total.collaborators, 3);
  assert.equal(total.average, 1120/3);
  assert.equal(total.productivityPct, 100*1120/(784*27*3));
  assert.equal(total.acond, 50);
  assert.equal(total.ubicado, 25);
  assert.equal(total.recorridos, 75);
  assert.equal(total.score, 50);
  const one = build(data, digital, {...request, store:'Vallejo'}).total;
  assert.equal(one.recorridos, 150);
  assert.equal(one.score, (100+80+100)/3);
  assert.equal(build(data, digital, {...request, store:'Centro'}).total, null);
});

test('todas las tiendas cuentan aunque se muestren sólo las primeras diez', () => {
  const stores = Array.from({length:17}, (_,i) => ({store:'Tienda '+i, total_pzs:784, acondicionado:1, pendiente_ubicar:1}));
  const productivity = stores.map(r=>({store:r.store,name:'X',pieces:784}));
  const {total} = build({stores,productivity}, null, day);
  assert.equal(total.additionalCollaborators, 17);
  assert.equal(total.pendingUbicar, 17);
  assert.equal(total.average, 784);
  assert.equal(total.productivityPct, 100);
  assert.equal(build({stores}, null, day).total.productivityPct, null);
  assert.equal(build({stores:[]}, null, day).total, null);
});

 test('distingue plantilla teórica, refuerzo y diagnóstico, incluso sin capturas', () => {
 const {rows,total}=build({goals:{productividad_diaria:1000},stores:[
 {store:'A',total_pzs:2500,acondicionado:1},{store:'B',total_pzs:2500,acondicionado:1},{store:'C',total_pzs:1000}
 ],productivity:[{store:'A',name:'X',pieces:900},{store:'B',name:'Y',pieces:650}]},null,day);
 const by=Object.fromEntries(rows.map(r=>[r.store,r]));
 assert.equal(by.A.requiredCollaborators,5);
 assert.equal(by.A.additionalCollaborators,4);
 assert.equal(by.A.staffingDiagnosis,'Evaluar refuerzo');
 assert.equal(by.B.requiredCollaborators,5);
 assert.equal(by.B.additionalCollaborators,0);
 assert.equal(by.B.theoreticalGap,4);
 assert.equal(by.B.staffingDiagnosis,'Baja productividad');
 assert.equal(by.C.requiredCollaborators,2);
 assert.equal(by.C.additionalCollaborators,0);
 assert.equal(by.C.theoreticalGap,2);
 assert.equal(by.C.staffingDiagnosis,'Validar plantilla');
 assert.equal(total.requiredCollaborators,12);
 assert.equal(total.additionalCollaborators,4);
 assert.equal(total.staffingDiagnosis,'1 por validar');
 });

 test('muestra excedentes negativos sin descontarlos del total adicional', () => {
  const {rows,total}=build({goals:{productividad_diaria:1000},stores:[
    {store:'A',total_pzs:1000,acondicionado:1},{store:'B',total_pzs:1500,acondicionado:1},{store:'C',total_pzs:500}
  ],productivity:[{store:'A',name:'X',pieces:800},{store:'A',name:'Y',pieces:900},{store:'A',name:'Z',pieces:700},{store:'B',name:'X',pieces:950}]},null,day);
  const by=Object.fromEntries(rows.map(r=>[r.store,r]));
  assert.equal(by.A.additionalCollaborators,-1);
  assert.equal(by.B.additionalCollaborators,2);
  assert.equal(by.C.additionalCollaborators,0);
  assert.equal(total.additionalCollaborators,2);
 });

 test('ingresos suma solo los cuatro orígenes y excluye saldos anteriores', () => {
 const {rows,total}=build({stores:[
 {store:'A',dev_pzs:100,muertos:200,cajas:30,probador:40,pendiente_anterior:500,total_pzs:870,sistema_devoluciones:90},
 {store:'B',dev_pzs:50,muertos:60,cajas:10,probador:20,total_pzs:140}
 ]},null,day);
 assert.equal(rows.find(r=>r.store==='A').ingresosPieces,370);
 assert.equal(total.ingresosPieces,510);
 });

 test('día actual usa saldo al cierre, histórico y periodos largos conservan la carga inicial', () => {
 const data={stores:[{store:'Arco Norte',total_pzs:1558,total_para_ubicar:1558,acondicionado:1115,ubicado:860,pendiente_acondicionar:443,pendiente_ubicar:698}],productivity:[{store:'Arco Norte',name:'X',pieces:988},{store:'Arco Norte',name:'Y',pieces:988}]};
 const historical=build(data,null,{...day,today:'2026-12-16'}).rows[0];
 const current=build(data,null,{...day,today:'2026-12-15'}).rows[0];
 assert.equal(historical.requiredCollaborators,4);
 assert.equal(historical.additionalCollaborators,2);
 assert.equal(current.requiredCollaborators,2);
 assert.equal(current.additionalCollaborators,0);
 const independent=build({stores:[{store:'A',total_pzs:100,total_para_ubicar:400,acondicionado:100,ubicado:200}]},null,{...day,today:'2026-12-16'});
 assert.equal(independent.rows[0].ubicado,50);
 assert.equal(independent.total.ubicado,50);
 });
