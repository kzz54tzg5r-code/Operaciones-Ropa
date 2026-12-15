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
const day = {period_type: 'day', period_value: '2026-12-15'};

test('la plantilla incluye ambas etapas, independientemente del avance y del personal registrado', () => {
  const stores = [
    {store: 'A', total_pzs: 785, acondicionado: 785, ubicado: 785, pendiente_ubicar: 0},
    {store: 'B', ingresos: 785, pendiente_ubicar: 785},
    {store: 'C', total_pzs: 392},
    {store: 'D', total_pzs: 0},
  ];
  const {rows, total} = build({stores, productivity: [{store: 'A', name: 'X', pieces: 1570}]}, null, day);
  assert.deepEqual(Object.fromEntries(rows.map(r => [r.store, r.requiredCollaborators])), {A:3,B:3,C:1,D:0});
  assert.equal(total.requiredCollaborators, 7);
  assert.equal(total.pendingUbicar, 785);
  assert.equal(total.collaborators, 1);
});

test('se respeta la base independiente de ubicación y la meta configurada', () => {
  const stores = [{store: 'A', total_pzs: 100, total_para_ubicar: 450, pendiente_ubicar: 0}];
  const data = {stores, goals: {productividad_diaria: 500}};
  assert.equal(build(data, null, day).total.requiredCollaborators, 2);
  stores[0].total_para_ubicar = 0;
  stores[0].total_pzs = 500;
  assert.equal(build(data, null, day).total.requiredCollaborators, 1);
});

test('la capacidad usa días laborables del periodo y el corte de los datos', () => {
  const stores = [{store: 'Vallejo', total_pzs: 12000}];
  const required = (period_type, period_value, available_dates=[]) =>
    build({stores, available_dates}, null, {period_type, period_value}).total.requiredCollaborators;
  assert.equal(required('day', '2026-12-01'), 31);
  assert.equal(required('week', '2026-W50'), 6);
  assert.equal(required('month', '2026-05'), 2);
  assert.equal(required('month', '2026-12', ['2026-12-07']), 6);
  assert.equal(required('year', '2026'), 1);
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
  assert.equal(total.requiredCollaborators, 2);
  assert.equal(total.collaborators, 3);
  assert.equal(total.average, 100);
  assert.equal(total.productivityPct, 100*300/(784*27*3));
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
  const stores = Array.from({length:17}, (_,i) => ({store:'Tienda '+i, total_pzs:1, pendiente_ubicar:1}));
  const {total} = build({stores}, null, day);
  assert.equal(total.requiredCollaborators, 17);
  assert.equal(total.pendingUbicar, 17);
  assert.equal(total.average, null);
  assert.equal(total.productivityPct, null);
  assert.equal(build({stores:[]}, null, day).total, null);
});
