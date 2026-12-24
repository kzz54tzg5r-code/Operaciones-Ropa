"""Convertidor comercial en navegador. Solo sirve código, no lee archivos privados."""
from fastapi import Request
from fastapi.responses import Response

WORKER = r""""use strict";
const MAX=800000, say=message=>postMessage({type:"progress",message}), fail=m=>{throw Error(m)};
let readingFile="";
const fileReadError=e=>["NotReadableError","NotFoundError","SecurityError","NotAllowedError"].includes(e?.name)||/requested file could not be read|permission problems|ERR_UPLOAD_FILE_CHANGED/i.test(String(e?.message||e));
const norm=x=>String(x??"").normalize("NFKD").replace(/[\u0300-\u036f]/g,"").toUpperCase().trim().replace(/\s+/g," ");
const dim=x=>{let s=norm(x)||"-";if(s.length>200||s.includes("\0"))fail("Dimensión inválida");return s};
// Familias ajenas al alcance comercial ROPA/OTROS, identificadas en los cortes de existencias.
const outsideInventory=new Set(["CALZADO","CALZADO DAMA","CALZADO CABALLERO","CALZADO INFANTIL","TOONS","S/AREARESPSEG","NO APLICA"]);
const id=x=>{let s=String(x??"").trim();return !s||s==="-"?"":/^\d+(?:\.0+)?$/.test(s)?s.split(".")[0].replace(/^0+(?=\d)/,""):s};
function num(x){if(x==null||["","-","—"].includes(String(x).trim()))return 0;let v=Number(String(x).trim().replace(/[$,]/g,""));if(!Number.isFinite(v)||Math.abs(v)>1e15)fail("Importe inválido: "+String(x).slice(0,60));return v}
function xml(s){return String(s??"").replace(/&(#x[0-9a-fA-F]+|#\d+|amp|lt|gt|quot|apos);/g,(_,x)=>x[0]==="#"?String.fromCodePoint(x[1]==="x"?parseInt(x.slice(2),16):Number(x.slice(1))):({amp:"&",lt:"<",gt:">",quot:'"',apos:"'"}[x]))}
function attr(s,k){const m=new RegExp("(?:^|\\s)"+k+'\\s*=\\s*("([^"]*)"|\\x27([^\\x27]*)\\x27)').exec(s);return m?xml(m[2]??m[3]):""}
const txt=s=>[...String(s).matchAll(/<t(?:\s[^>]*)?>([\s\S]*?)<\/t>/g)].map(m=>xml(m[1])).join("");
const dateSerial=x=>{let v=Number(x);return Number.isInteger(v)&&v>=40000&&v<=80000?new Date(Date.UTC(1899,11,30)+v*86400000).toISOString().slice(0,10):null};
function dateOk(x){return /^\d{4}-\d\d-\d\d$/.test(x)&&Number.isFinite(Date.parse(x))&&new Date(x).toISOString().slice(0,10)===x}
function col(row,label){let a=Object.keys(row).filter(k=>norm(row[k])===norm(label));if(a.length!==1)fail("Falta o se repite encabezado: "+label);return a[0]}
const u16=(d,p)=>d.getUint16(p,true),u32=(d,p)=>d.getUint32(p,true);
async function zip(file){
 const tail=new Uint8Array(await file.slice(Math.max(0,file.size-65557)).arrayBuffer()),dv=new DataView(tail.buffer);
 let p=tail.length-22;for(;p>=0;p--)if(u32(dv,p)===0x06054b50&&p+22+u16(dv,p+20)===tail.length)break;
 if(p<0||u16(dv,p+4)||u16(dv,p+6))fail("Excel ZIP inválido o dividido");
 const count=u16(dv,p+10),size=u32(dv,p+12),start=u32(dv,p+16);
 if(count===65535||size===0xffffffff||start===0xffffffff||size>64*1024*1024||start+size>file.size)fail("Excel ZIP64 o directorio fuera de límite");
 const c=new Uint8Array(await file.slice(start,start+size).arrayBuffer()),d=new DataView(c.buffer),map=new Map();let q=0;
 for(let i=0;i<count;i++){
  if(q+46>c.length||u32(d,q)!==0x02014b50)fail("Directorio ZIP inválido");
  let len=u16(d,q+28),ex=u16(d,q+30),comment=u16(d,q+32),name=new TextDecoder().decode(c.subarray(q+46,q+46+len)),e={flags:u16(d,q+8),method:u16(d,q+10),compressed:u32(d,q+20),size:u32(d,q+24),offset:u32(d,q+42)};
  if(map.has(name)||e.size===0xffffffff||e.compressed===0xffffffff||e.offset===0xffffffff||q+46+len+ex+comment>c.length)fail("Entrada ZIP inválida o ZIP64");
  map.set(name,e);q+=46+len+ex+comment;
 }
 async function stream(name){
  let e=map.get(name);if(!e||e.flags&1||![0,8].includes(e.method))fail("Hoja no disponible o cifrada");
  const h=new DataView(await file.slice(e.offset,e.offset+30).arrayBuffer());if(h.byteLength!==30||u32(h,0)!==0x04034b50)fail("Cabecera ZIP inválida");
  const a=e.offset+30+u16(h,26)+u16(h,28);if(a+e.compressed>file.size)fail("Hoja incompleta");
  let raw=file.slice(a,a+e.compressed).stream();return e.method===8?raw.pipeThrough(new DecompressionStream("deflate-raw")):raw;
 }
 async function small(name){if(!map.has(name)||map.get(name).size>8*1024*1024)fail("Metadatos Excel fuera de límite");return new Response(await stream(name)).text()}
 return {map,stream,small};
}
async function* elements(stream,tag){
 const reader=stream.pipeThrough(new TextDecoderStream()).getReader();let buf="",started=false;const open=new RegExp("<"+tag+"(?=[\\s>/])"),close="</"+tag+">";
 try{while(true){const {value,done}=await reader.read();if(value)buf+=value;
  while(true){if(!started){const m=open.exec(buf);if(!m){buf=buf.slice(-tag.length-4);break}buf=buf.slice(m.index);started=true}
   let head=buf.indexOf(">");if(head<0)break;
   let end=buf[head-1]==="/"?head+1:buf.indexOf(close,head+1);if(end<0)break;if(buf[head-1]!=="/")end+=close.length;
   yield buf.slice(0,end);buf=buf.slice(end);started=false;
  }
  if(buf.length>16*1024*1024)fail("Fila o texto demasiado grande");if(done){if(started)fail("XML incompleto");break}
 }}finally{try{await reader.cancel()}catch(_){}reader.releaseLock()}
}
async function book(file){
 const z=await zip(file),w=await z.small("xl/workbook.xml"),rel=await z.small("xl/_rels/workbook.xml.rels");
 if(/date1904\s*=\s*["'](?:1|true)["']/.test(w))fail("Calendario 1904 no soportado");
 const rs=new Map();for(const m of rel.matchAll(/<Relationship(?=\s)([^>]+)>/g)){if(attr(m[1],"TargetMode")!=="External")rs.set(attr(m[1],"Id"),attr(m[1],"Target"))}
 const sheets=new Map();for(const m of w.matchAll(/<sheet(?=\s)([^>]+)>/g)){
  if(["hidden","veryHidden"].includes(attr(m[1],"state")))continue;
  let t=rs.get(attr(m[1],"r:id"));if(!t)fail("Relación de hoja inválida");
  let target=t.startsWith("/")?t.slice(1):"xl/"+t;if(!target.startsWith("xl/worksheets/")||target.includes(".."))fail("Ruta de hoja inválida");
  sheets.set(attr(m[1],"name"),target);
 }
 let ss=[];if(z.map.has("xl/sharedStrings.xml")){say("Leyendo textos · "+file.name);for await(const part of elements(await z.stream("xl/sharedStrings.xml"),"si")){ss.push(txt(part));if(ss.length>3000000)fail("Demasiados textos; divide el Excel")}}
 async function* rows(name){
  for await(const part of elements(await z.stream(sheets.get(name)),"row")){
   let row={},nr=attr(part.slice(0,part.indexOf(">")),"r");
   for(const m of part.matchAll(/<c(?=\s|>)([^>]*?)(?:\/>|>([\s\S]*?)<\/c>)/g)){
    let ref=attr(m[1],"r"),key=ref.replace(/\d+$/,""),type=attr(m[1],"t"),body=m[2]??"",vm=/<v(?:\s[^>]*)?>([\s\S]*?)<\/v>/.exec(body),v=vm?xml(vm[1]):null;
    if(type==="s"&&v!==null){v=ss[Number(v)];if(v===undefined)fail("Texto compartido inválido")}
    else if(type==="inlineStr")v=txt(body);else if(type==="e")v="ERROR_EXCEL:"+v;else if(v===null&&/<f(?:\s|>)/.test(body))v="FORMULA_SIN_RESULTADO";
    if(v!==null&&key)row[key]=v;
   }yield [nr,row];
  }
 }
 return {sheets,rows};
}
function plus(agg,key,vals){let k=JSON.stringify(key),old=agg.get(k);if(old){for(let j=0;j<vals.length;j++)old[j]+=vals[j]}else{agg.set(k,vals.slice());if(agg.size>MAX)fail("Más de 800,000 filas agregadas. Divide por meses completos.")}}
// FIFO por tienda, ID, color y semana: cohortes de devolución.
const weekMemo=new Map();
function weekStart(day){if(weekMemo.has(day))return weekMemo.get(day);const d=new Date(day+"T00:00:00Z");d.setUTCDate(d.getUTCDate()-(d.getUTCDay()+6)%7);const w=d.toISOString().slice(0,10);weekMemo.set(day,w);return w}
function dayOffset(day,w){return Math.round((Date.parse(day)-Date.parse(w))/86400000)}
function fifoSummary(map,agg,invalid){
 const daily=new Map(),weeks=new Map();
 for(const [k,v] of agg){const [d,s,f]=JSON.parse(k);if(f!=="ROPA")continue;
  const dk=JSON.stringify([d,s]),wk=JSON.stringify([weekStart(d),s]);if(!daily.has(dk))daily.set(dk,[0,0,0,0,0]);daily.get(dk)[0]+=v[1];
  if(!weeks.has(wk))weeks.set(wk,new Set());weeks.get(wk).add(d)}
 const valid=new Set();for(const [k,ds] of weeks){const [w,s]=JSON.parse(k);if(!invalid.has(k)&&ds.has(w)&&ds.size===dayOffset([...ds].sort().at(-1),w)+1)valid.add(k)}
 const out=new Map();for(const [k,v] of daily){const [d,s]=JSON.parse(k);if(valid.has(JSON.stringify([weekStart(d),s])))out.set(k,[0,0,0,0,0])}
 for(const [k,a] of map){const [s,art,color,w]=JSON.parse(k);if(!valid.has(JSON.stringify([w,s])))continue;
  let sold=0,pesos=0;for(let i=0;i<7;i++){sold+=a[i*5];pesos+=a[i*5+2]}
  const price=sold>0?pesos/sold:0,queue=[],lots=[];
  for(let i=0;i<7;i++){const [sale,dev,,cost,missing]=a.slice(i*5,i*5+5);if(dev>0){const l=[i,dev,0,price>0?price*dev:cost,price>0?0:missing];queue.push(l);lots.push(l)}let n=sale;
   while(n>1e-9&&queue.length){const l=queue[0],take=Math.min(n,l[1]-l[2]);l[2]+=take;n-=take;if(l[2]>=l[1]-1e-9)queue.shift();else if(take<=1e-9)break}}
  for(const [i,dev,rec,val,unknown] of lots){const d=new Date(Date.parse(w)+i*86400000).toISOString().slice(0,10),slot=out.get(JSON.stringify([d,s]));if(slot){slot[0]+=dev;slot[1]+=rec;slot[2]+=val;slot[3]+=val*rec/dev;slot[4]+=unknown}}
 }
 // Una diferencia por DEV negativo o detalle incompleto invalida la semana de la tienda.
 for(const [k,v] of out){const [d,s]=JSON.parse(k);if(Math.abs(v[0]-Math.max(daily.get(k)[0],0))>.001)valid.delete(JSON.stringify([weekStart(d),s]))}
 return {version:1,rows:[...out].filter(([k])=>{const [d,s]=JSON.parse(k);return valid.has(JSON.stringify([weekStart(d),s]))}).map(([k,v])=>[...JSON.parse(k),...v])}
}
async function convert(data,ids){
 let fifo=new Map(),fifoInvalid=new Set(),agg=new Map(),offers=new Map(),basic=new Map(),basicDates=new Set(),vero=new Map(),veroIds=new Map(),veroDates=new Set(),costUnavailableDays=new Set(),scope=new Set(),src=[],count=0,diff=[0,0,0,0],families=new Set(),excluded=new Map(),inv=data.kind==="existencias";
 const labels=["VENTAS NETA PZS","DEV PZS","VENTA NETA EN $","VENTA COSTO"];
 if(inv&&!dateOk(data.cut))fail("Indica la fecha real de corte");
 for(const file of data.files){
  readingFile=file.name;
  const b=await book(file);let valid=0;
  for(const name of b.sheets.keys()){
   if(!inv&&data.sheets.length&&!data.sheets.some(s=>norm(s)===norm(name)))continue;
   const it=b.rows(name),first=await it.next();if(first.done)continue;
   let h1=first.value[1],hdr=h1;
   if(!inv){const second=await it.next();if(second.done)continue;hdr=second.value[1]}
   if(!Object.values(hdr).some(v=>norm(v)===(inv?"EXISTENCIA TIENDA":"FAMILIA RLN"))){await it.return();continue}
   let dims=(inv?["Tienda","Familia","Grupo","SubCategoría","ID_Art"]:["Tienda","Familia RLN","Grupo RLN","Sub Categoria","Id Art"]).map(x=>col(hdr,x));
   let days=[],tm=new Map(),ic=[],seen=new Set(),n=0,statusCol=null,modelCol=col(hdr,"Modelo"),sectionCol=inv?null:col(hdr,"Seccion"),colorCol=inv?null:Object.keys(hdr).find(c=>norm(hdr[c])==="COLOR"),priceCol=inv?null:Object.keys(hdr).find(c=>norm(hdr[c])==="COSTO MAYOREO");
   const basicModels=new Set("S148 S149 NOEL 0345 SID NGER L18D V96 3001 1214 178M HOLI 9240 HC10".split(" ")),basicStores=new Set("AGUASCALIENTES|ARCO NORTE|CENTRO HISTORICO|ECATEPEC|GUADALAJARA|GUADALAJARA MIRAVALLE|IXTAPALUCA|IZTAPALAPA|LEON|NAUCALPAN|OLIVAR DEL CONDE|PUEBLA|PUEBLA SUR|QUERETARO|TOLUCA|VALLEJO|VERACRUZ".split("|"));
   if(inv){ic=["Existencia Tienda","Existencia Tránsito","Existencia Total","Inversión (Precio Neto Sin Iva)","Sugerido 7"].map(x=>col(hdr,x));statusCol=col(hdr,"Estatus");scope.add(data.cut)}
   else{
    let dates=new Map();for(const [c,v] of Object.entries(h1)){let d=dateSerial(v);if(d){if(!dates.has(d))dates.set(d,[]);dates.get(d).push(c)}}
    if(!dates.size)fail("No hay fechas diarias en "+name);
    days=[...dates].sort((a,b)=>a[0].localeCompare(b[0])).map(([day,cols])=>{let m=new Map(cols.map(c=>[norm(hdr[c]),c])),required=labels.slice(0,3),hasCost=m.has(labels[3]);if(![3,4].includes(cols.length)||m.size!==cols.length||required.some(l=>!m.has(l))||(cols.length===4&&!hasCost))fail("Medidas diarias incorrectas: "+name+" "+day);if(scope.has(day))fail("Fecha repetida entre hojas o archivos: "+day);scope.add(day);return [day,labels.map(l=>m.get(l)||null),hasCost]});
    let dailyCost=days.map(x=>x[2]);if(dailyCost.some(Boolean)&&!dailyCost.every(Boolean))fail("La medida Venta Costo debe estar presente para todas las fechas de "+name);
    tm=new Map(Object.keys(hdr).filter(c=>norm(h1[c])==="TOTAL").map(c=>[norm(hdr[c]),c]));let totalHasCost=tm.has(labels[3]);if(tm.size!==(totalHasCost?4:3)||labels.slice(0,3).some(l=>!tm.has(l))||totalHasCost!==days[0][2])fail("Totales de control no reconocidos: "+name);
   }
   valid++;say(file.name+" / "+name);
   for await(const [nr,row] of it){
    if(!Object.keys(row).length)continue;
    let [shop,fam,grp,sub,art]=dims.map(c=>dim(row[c]));
    if(!["ROPA","OTROS"].includes(fam)){
     if(inv&&outsideInventory.has(fam)){const x=excluded.get(fam)||[0,0];x[0]++;x[1]+=num(row[ic[2]]);excluded.set(fam,x);continue}
     if(inv?!ic.some(c=>num(row[c])):labels.every(k=>!num(row[tm.get(k)]))&&!days.some(([,cols])=>cols.some(c=>num(row[c]))))continue;
     fail("Familia no reconocida: "+fam+" en "+name+" fila "+nr+" (columna "+dims[1]+"). No se incorporó información.");
    }
    let disney=Number(ids[fam].has(id(art)));seen.add(fam);
    let model=norm(row[modelCol]);if(model==="345"||model==="345.0")model="0345";const basicMatch=fam==="ROPA"&&basicModels.has(model)&&basicStores.has(shop);
    if(inv){let vals=ic.map(c=>num(row[c]));if(fam==="ROPA")basicDates.add(data.cut);if(basicMatch)plus(basic,[data.cut,model,shop],[vals[2],vals[4]]);plus(agg,[data.cut,shop,fam,grp,sub,disney],[...vals,Number(shop==="-"||!id(art)||art==="-")]);if(["OFERTA","OUTLET"].includes(norm(row[statusCol])))plus(offers,[data.cut,fam,shop,grp,sub],[vals[0],vals[4]])}
    else{
     if(shop==="-"||!id(art)||art==="-")fail("Tienda o ID vacío en "+name+" fila "+nr);
     let color=norm(row[colorCol]),price=Math.max(num(row[priceCol]),0),actual=[0,0,0,0];for(const [day,cols,hasCost] of days){let vals=cols.map(c=>num(row[c]));if(vals.some(Boolean)){plus(agg,[day,shop,fam,grp,sub,disney],vals);if(fam==="ROPA"){if(vals[0]||vals[1]||vals[2]){const w=weekStart(day),wk=JSON.stringify([w,shop]);if(!color||color==="-")fifoInvalid.add(wk);else{const key=JSON.stringify([shop,id(art),color,w]);let a=fifo.get(key);if(!a){if(fifo.size>=1200000)fail("Detalle FIFO demasiado grande. Divide por meses completos.");a=new Float64Array(35);fifo.set(key,a)}let j=dayOffset(day,w)*5;a[j]+=Math.max(vals[0],0);a[j+1]+=Math.max(vals[1],0);a[j+2]+=Math.max(vals[2],0);a[j+3]+=price*Math.max(vals[1],0);if(!price)a[j+4]+=Math.max(vals[1],0)}}basicDates.add(day);veroDates.add(day);if(!hasCost)costUnavailableDays.add(day);const kind=grp==="LENCERIA"?"lenceria":"vero",section=dim(row[sectionCol]);plus(vero,[day,kind,section,sub],[vals[2],vals[0],vals[3]]);const identity=kind==="lenceria"?model:id(art);if(identity&&identity!=="-"&&(vals[0]||vals[1]||vals[2])){const k=JSON.stringify([day.slice(0,7),kind,section,sub,String(identity)]);veroIds.set(k,(veroIds.get(k)||0)|(1<<(Number(day.slice(-2))-1)))}}if(basicMatch)plus(basic,[day,model,shop],[vals[2],vals[0]])}for(let j=0;j<4;j++)actual[j]+=vals[j]}
     for(let j=0;j<4;j++)diff[j]+=actual[j]-num(row[tm.get(labels[j])]);
    }
    n++;count++;if(n%25000===0)say(name+" · "+n.toLocaleString("es-MX")+" filas leídas");
   }
   if(!n)fail("Hoja vacía: "+name);
   for(const fam of seen){if(inv&&families.has(fam))fail("Familia de inventario repetida: "+fam);families.add(fam)}
   src.push([file.name+" / "+name,inv?data.cut:days[0][0],inv?data.cut:days.at(-1)[0],inv?"Corte indicado por usuario":days[0][2]?"Detalle diario con Venta Costo; no sumar columnas Total":"Detalle diario; Venta Costo no incluida y no estimada"]);
  }if(!valid)fail("No se reconoce ninguna hoja seleccionada en "+file.name);
 }
 if(!agg.size)fail("Sin registros para convertir");
 const offerRows=[...offers].map(([key,vals])=>[...JSON.parse(key),...vals]);const offerTotals=[0,0];for(const row of offerRows){offerTotals[0]+=row[5];offerTotals[1]+=row[6]}
 let veroPacked={};
 if(!inv){const raw=new TextEncoder().encode(JSON.stringify({dates:[...veroDates].sort(),rows:[...vero].map(([k,v])=>[...JSON.parse(k),...v]),ids:[...veroIds].map(([k,v])=>[...JSON.parse(k),v])}));const packed=new Uint8Array(await new Response(new Blob([raw]).stream().pipeThrough(new CompressionStream("gzip"))).arrayBuffer());let binary="";for(let i=0;i<packed.length;i+=32768)binary+=String.fromCharCode(...packed.subarray(i,i+32768));veroPacked.info_vero_detalle_v1=btoa(binary)}
 const recovery=inv?null:fifoSummary(fifo,agg,fifoInvalid);
 return {agg,extra:{...veroPacked,...(recovery?{recuperacion_fifo_v1:recovery}:{}),ventas_costo_no_disponible:[...costUnavailableDays].sort(),basicos_modelo_v1:{kind:inv?"i":"v",dates:[...basicDates].sort(),rows:[...basic].map(([k,v])=>[...JSON.parse(k),...v])},fuentes:src,corte_provisional:true,nota:inv?"Corte indicado por usuario; DDI informativo. Disney histórico.":"Ventas por fecha; Disney histórico; recuperación FIFO calculada localmente sin publicar IDs individuales.",...(inv?{oferta_inventario:{version:2,cortes:[...families].map(f=>[data.cut,f]),filas:offerRows}}:{control_diferencias_diario_total:diff})},summary:{recuperacion_dias:recovery?new Set(recovery.rows.map(r=>r[0])).size:0,recuperacion_dev:recovery?recovery.rows.reduce((a,r)=>a+r[2],0):0,recuperacion_pzs:recovery?recovery.rows.reduce((a,r)=>a+r[3],0):0,origen:count,excluidas:[...excluded].map(([f,[rows,pieces]])=>({familia:f,filas:rows,piezas:pieces})),periodos:[...scope].sort(),familias:[...families],diferencias:diff,oferta:offerTotals,costo_no_disponible:[...costUnavailableDays].sort(),dias_ropa:[...veroDates].sort()}};
}
async function pack(kind,result){
 const k=kind==="ventas"?"v":"i",counts={v:0,i:0},tot={v:[0,0,0,0],i:[0,0,0,0,0,0]},enc=new TextEncoder(),cs=new CompressionStream("gzip"),writer=cs.writable.getWriter(),out=new Response(cs.readable).blob();
 let expanded=0,batch=[],bytes=0;
 async function flush(){if(batch.length){await writer.write(enc.encode(batch.join("")));batch=[];bytes=0}}
 async function emit(obj,max=4096){let line=JSON.stringify(obj)+"\n",len=enc.encode(line).length;expanded+=len;if(len>max||expanded>160*1024*1024)fail("Paquete supera límite del servidor");batch.push(line);bytes+=len;if(bytes>=262144)await flush()}
 try{
  await emit({schema:"PS_RC_AGREGADO_1",estado:"REVISION_NO_OFICIAL",corte_provisional:true,scorecard:{version:1,metas:[],modelos:[]},...result.extra},1048576);
  for(const [key,vals] of result.agg){if(vals.some(v=>!Number.isFinite(v)||Math.abs(v)>1e15))fail("Importe agregado fuera de rango");await emit([k,...JSON.parse(key),...vals]);counts[k]++;for(let j=0;j<vals.length;j++)tot[k][j]+=vals[j]}
  await emit({fin:true,filas:counts,totales:tot});await flush();await writer.close();const blob=await out;if(blob.size>16*1024*1024)fail("El paquete excede 16 MB. Divide por meses completos.");return {blob,counts,tot,summary:result.summary};
 }catch(e){try{await writer.abort()}catch(_){}try{await out}catch(_){}throw e}
}
self.onmessage=async({data})=>{readingFile="";try{
 if(!["ventas","existencias"].includes(data.kind)||!data.files?.length)fail("Selecciona fuente y Excel");
 let ids=Object.fromEntries(["ROPA","OTROS"].map(f=>[f,new Set((data.ids[f]||[]).map(id).filter(Boolean))]));if(!ids.ROPA.size||!ids.OTROS.size)fail("Faltan catálogos Disney de Ropa u OL");
 if(!data.files.every(f=>/\.xlsx$/i.test(f.name)))fail("Solo Excel .xlsx");
 if(data.files.reduce((n,f)=>n+f.size,0)>800*1024*1024)fail("Selecciona menos archivos o divide por meses");
 let result=await convert(data,ids);result.extra.disney_catalogo_revision=data.revision;say("Comprimiendo y verificando totales…");postMessage({type:"done",...await pack(data.kind,result)});
 }catch(e){postMessage({type:"error",code:fileReadError(e)?"LOCAL_FILE_READ":"CONVERSION_ERROR",file:readingFile,message:String(e.message??e)})}};
"""
PANEL = r"""<section class="panel" id="convertidor"><h2>Convertidor Comercial · Excel original</h2>
<p>Convierte Ventas o Existencias en este navegador, sin instalar programas. El Excel original permanece en tu equipo; solo se envía el paquete agregado cuando autorizas la carga.</p>
<p class="muted">Para archivos grandes usa Chrome o Edge en computadora. No filtres por tienda si vas a sustituir fechas/familias completas. Metas, INFO VERO y Lencería siguen con carga directa de Excel.</p>
<form id="cv-form" class="filters"><label>Fuente<select id="cv-kind"><option value="ventas">Ventas</option><option value="existencias">Existencias</option></select></label>
<label>Excel original (.xlsx)<input id="cv-files" type="file" accept=".xlsx" multiple required></label>
<label id="cv-cut-label" hidden>Fecha real del corte<span class="rc-calendar"><input id="cv-cut" type="date"></span></label>
<label id="cv-sheets-label">Hojas (opcional, separadas por punto y coma)<input id="cv-sheets" placeholder="DICIEMBRE 26"></label>

<button type="submit" id="cv-convert">Convertir y validar</button><button id="cv-cancel" type="button" hidden>Cancelar</button></form>
<details style="margin:12px 0"><summary><b>Administrar catálogo Disney</b></summary><p>Agrega IDs nuevos sin quitar los existentes, o sustituye el catálogo con un listado completo. CSV UTF-8, una columna ID.</p><div class="filters"><label>Línea<select id="cv-cat-family"><option value="ROPA">Disney Ropa</option><option value="OTROS">Disney OL</option></select></label><label>Catálogo actualizado (.csv)<input id="cv-catalog" type="file" accept=".csv"></label><label>Modo<select id="cv-mode"><option value="agregar">Agregar nuevos IDs</option><option value="sustituir">Sustituir catálogo completo</option></select></label><button id="cv-cat-save" type="button">Actualizar catálogo Disney</button><button id="cv-cat-download" type="button">Descargar catálogo vigente</button></div><p class="muted">Los cambios se aplican a las próximas conversiones; no reclasifican ventas o existencias históricas ya agregadas.</p><p id="cv-cat-result" role="status"></p></details><p id="cv-catalog-status" class="muted"></p><p id="cv-status" role="status" aria-live="polite"></p><pre id="cv-summary" style="white-space:pre-wrap;overflow-wrap:anywhere" hidden></pre>
<div class="filters" id="cv-actions" hidden><button id="cv-download" type="button">Descargar paquete</button><label><input type="checkbox" id="cv-replace"> Autorizar sustitución de fechas/cortes coincidentes</label><button id="cv-upload" type="button">Incorporar a base central</button><button id="cv-recovery" type="button" hidden>Incorporar solo recuperación (sin sustituir ventas)</button></div></section>
<style>#convertidor [hidden]{display:none!important}</style>
<script>(function(){
 const $=id=>document.getElementById(id),kind=$("cv-kind"),files=$("cv-files"),cut=$("cv-cut"),catalog=$("cv-catalog"),status=$("cv-status"),summary=$("cv-summary"),actions=$("cv-actions"),convert=$("cv-convert"),cancel=$("cv-cancel"),upload=$("cv-upload");let worker=null,pkg=null,pkgKind="",ids={},catalogs={};
 let catRevision="",catReady=false;
 const endpoint="/api/reportes-comerciales/catalogo-disney",catSave=$("cv-cat-save"),catDownload=$("cv-cat-download"),catMode=$("cv-mode"),catFamily=$("cv-cat-family"),catResult=$("cv-cat-result");
 function catStatus(j){$("cv-catalog-status").textContent="Disney Ropa: "+j.catalogos.ROPA.total.toLocaleString("es-MX")+" IDs · Disney OL: "+j.catalogos.OTROS.total.toLocaleString("es-MX")+" IDs";}
 async function loadCatalog(){
  const r=await fetch(endpoint,{cache:"no-store"}),j=await r.json();
  if(!r.ok||!j.catalogos||!j.revision)throw Error(j.detail||"No se pudo consultar catálogo Disney");
  if(catRevision&&catRevision!==j.revision)clearPackage();
  catalogs=j.catalogos;ids=Object.fromEntries(Object.entries(catalogs).map(([f,v])=>[f,v.ids]));catRevision=j.revision;catReady=true;catStatus(j);return j
 }
 convert.disabled=true;catSave.disabled=true;catDownload.disabled=true;
 loadCatalog().catch(e=>{$("cv-catalog-status").textContent=e.message}).finally(()=>{convert.disabled=false;catSave.disabled=false;catDownload.disabled=false});
 catSave.onclick=async()=>{
  let f=catalog.files[0];if(!f){catResult.textContent="Selecciona el CSV actualizado.";return}
  if(!confirm(catMode.value==="sustituir"?"¿Sustituir el catálogo completo? Se retirarán los IDs ausentes del nuevo CSV.":"¿Agregar los nuevos IDs al catálogo central?"))return;
  busy(true);cancel.hidden=true;catResult.textContent="Validando catálogo…";
  try{if(!catReady)await loadCatalog();const q=new URLSearchParams({modo:catMode.value,revision:catalogs[catFamily.value].revision,familia:catFamily.value}),r=await fetch(endpoint+"?"+q,{method:"POST",headers:{"Content-Type":"application/octet-stream"},body:f}),j=await r.json();if(!r.ok)throw Error(j.detail||"No se actualizó");
   catalogs=j.catalogos;ids=Object.fromEntries(Object.entries(catalogs).map(([f,v])=>[f,v.ids]));catRevision=j.revision;catReady=true;catStatus(j);clearPackage();catalog.value="";catResult.textContent="Catálogo actualizado · "+j.total+" IDs · Nuevos: "+j.nuevos+" · Retirados: "+j.retirados;
  }catch(e){catResult.textContent=e.message}finally{busy(false)}
 };
 catDownload.onclick=async()=>{try{const j=await loadCatalog();const list=j.catalogos[catFamily.value].ids;if(!list.length)throw Error("No hay catálogo");const url=URL.createObjectURL(new Blob(["ID\r\n"+list.join("\r\n")+"\r\n"],{type:"text/csv;charset=utf-8"})),a=document.createElement("a");a.href=url;a.download="Disney_"+catFamily.value+"_IDs_vigente.csv";a.click();setTimeout(()=>URL.revokeObjectURL(url),30000)}catch(e){catResult.textContent=e.message}};
 function clearPackage(){pkg=null;summary.hidden=true;actions.hidden=true}
 function localReadError(name){
  clearPackage();files.value="";
  status.textContent="No se pudo leer el Excel"+(name?" ("+name+")":"")+". Guarda y cierra Excel, copia el archivo a una carpeta local (por ejemplo Descargas), vuelve a seleccionarlo y pulsa Convertir y validar. Si está en OneDrive, asegúrate de que esté disponible sin conexión. No se modificó la base central.";
 }
 const isLocalReadError=e=>["NotReadableError","NotFoundError","SecurityError","NotAllowedError"].includes(e?.name)||/requested file could not be read|permission problems|ERR_UPLOAD_FILE_CHANGED/i.test(String(e?.message||e));
 function sync(){let inv=kind.value==="existencias";$("cv-cut-label").hidden=!inv;cut.required=inv;$("cv-sheets-label").hidden=inv;clearPackage()}
 kind.onchange=sync;files.onchange=()=>{clearPackage();status.textContent=files.files.length?"Excel seleccionado. Guarda y cierra el archivo antes de convertir.":""};cut.onchange=clearPackage;$("cv-sheets").oninput=clearPackage;sync();
 function busy(on){convert.disabled=on;kind.disabled=on;files.disabled=on;catalog.disabled=on;catSave.disabled=on;catDownload.disabled=on;catMode.disabled=on;catFamily.disabled=on;cut.disabled=on;$("cv-sheets").disabled=on;cancel.hidden=!on}
 function stop(){if(worker){worker.terminate();worker=null}busy(false)}
 cancel.onclick=()=>{stop();clearPackage();status.textContent="Conversión cancelada. No se modificó la base."};
 $("cv-form").onsubmit=async e=>{e.preventDefault();clearPackage();const selected=Array.from(files.files);if(!selected.length)return;busy(true);cancel.hidden=true;status.textContent="Comprobando acceso local al Excel…";
 // Leer sólo pequeñas muestras: no duplicar en RAM archivos de hasta 800 MB.
 for(const f of selected){try{await f.slice(0,4096).arrayBuffer();await f.slice(Math.max(0,f.size-65557)).arrayBuffer()}catch(err){busy(false);localReadError(f.name);return}}
 try{await loadCatalog()}catch(err){busy(false);status.textContent=err.message;return}busy(false);if(!ids.ROPA?.length||!ids.OTROS?.length){status.textContent="Falta un catálogo central. Actualízalo desde Administración.";return}if(!window.Worker||!window.CompressionStream||!window.DecompressionStream){status.textContent="Usa Chrome o Edge actualizado.";return}if(!files.files.length)return;busy(true);status.textContent="Iniciando lectura local…";try{worker=new Worker("/reportes-comerciales/convertidor/worker.js");worker.onerror=()=>{stop();status.textContent="No se pudo iniciar el convertidor. Actualiza la página."};worker.onmessage=({data})=>{if(data.type==="progress"){status.textContent=data.message;return}stop();if(data.type==="error"){if(data.code==="LOCAL_FILE_READ"||isLocalReadError(data))localReadError(data.file);else status.textContent=data.message;return}if(data.type!=="done")return;pkg=data.blob;pkgKind=kind.value;const s=data.summary,k=pkgKind==="ventas"?"v":"i",tot=data.tot[k],money=x=>x.toLocaleString("es-MX",{style:"currency",currency:"MXN"}),n=x=>x.toLocaleString("es-MX");let lines=["Fuente: "+pkgKind,"Fechas: "+s.periodos[0]+" a "+s.periodos.at(-1)+" ("+s.periodos.length+" fechas)","Familias: "+s.familias.join(", "),"Filas Ropa/OL procesadas: "+n(s.origen),"Filas agregadas: "+n(data.counts[k]),"Tamaño comprimido: "+n(pkg.size)+" bytes"];
 if(k==="v"){lines.push("FIFO ID/color: "+n(s.recuperacion_dias)+" días conciliables · DEV: "+n(s.recuperacion_dev)+" · Recuperadas: "+n(s.recuperacion_pzs));const missing=s.costo_no_disponible?.length||0,days=s.dias_ropa?.length||0;lines.push("Piezas netas: "+n(tot[0]),"Devoluciones: "+n(tot[1]),"Venta neta: "+money(tot[2]),missing===days&&days?"Costo: no incluido en Excel":missing?"Costo con dato parcial: "+money(tot[3]):"Costo: "+money(tot[3]),"Diferencias diario vs Total Excel: "+s.diferencias.map(n).join(" / "));if(missing)lines.push("Costo/Utilidad: no incluidos en el Excel para "+n(missing)+" días; no se estimaron.");if(s.diferencias.some(x=>Math.abs(x)>.1))lines.push("Revisa las diferencias antes de incorporar.")}
 else lines.push("Existencia física: "+n(tot[0]),"Tránsito: "+n(tot[1]),"Total: "+n(tot[2]),"Inversión: "+money(tot[3]),"Sugerido 7: "+n(tot[4]),"Registros inválidos: "+n(tot[5]),"OFERTA + OUTLET · EX: "+n(s.oferta[0])+" · SUG 7: "+n(s.oferta[1]));
 if(k==="i"&&s.excluidas?.length){lines.push("Familias fuera de Ropa/OL (no incorporadas):");for(const x of s.excluidas)lines.push("  "+x.familia+": "+n(x.filas)+" filas · "+n(x.piezas)+" pzas de existencia total");lines.push("Total excluido: "+n(s.excluidas.reduce((a,x)=>a+x.filas,0))+" filas · "+n(s.excluidas.reduce((a,x)=>a+x.piezas,0))+" pzas")}
 summary.textContent=lines.join("\n");summary.hidden=false;actions.hidden=false;$("cv-recovery").hidden=pkgKind!=="ventas"||!s.recuperacion_dias;$("cv-replace").checked=false;upload.disabled=false;status.textContent="Paquete generado. Revisa los totales antes de incorporarlo."};worker.postMessage({kind:kind.value,files:selected,cut:cut.value,ids,revision:catRevision,sheets:$("cv-sheets").value.split(";").map(x=>x.trim()).filter(Boolean)})}catch(err){stop();if(isLocalReadError(err))localReadError(selected.map(f=>f.name).join(", "));else status.textContent=err.message}};
 $("cv-download").onclick=()=>{if(!pkg)return;let url=URL.createObjectURL(pkg),a=document.createElement("a");a.href=url;a.download=(pkgKind==="ventas"?"Ventas":"Existencias")+"_"+new Date().toISOString().slice(0,10)+".jsonl.gz";a.click();setTimeout(()=>URL.revokeObjectURL(url),30000)};
 async function incorporate(onlyRecovery){if(!pkg||!confirm(onlyRecovery?"¿Incorporar únicamente recuperación? Las ventas existentes se conservarán.":"¿Incorporar "+pkgKind+" a la base central? Verifica que el archivo incluya todas las tiendas de cada fecha/familia."))return;upload.disabled=true;$("cv-recovery").disabled=true;busy(true);cancel.hidden=true;status.textContent="Validando e incorporando en Render…";try{const q=new URLSearchParams({fuente:onlyRecovery?"recuperacion":pkgKind,reemplazar:String(!onlyRecovery&&$("cv-replace").checked)}),r=await fetch("/api/reportes-comerciales/cargar-agregado?"+q,{method:"POST",headers:{"Content-Type":"application/octet-stream"},body:pkg});let j;try{j=await r.json()}catch(e){throw Error("Respuesta HTTP "+r.status+" sin confirmación; verifica estado antes de repetir.")}if(!r.ok)throw Error(typeof j.detail==="string"?j.detail:"Carga rechazada");status.textContent="Carga confirmada: "+j.estado+" · Ventas: "+(j.filas?.v??"—")+" · Existencias: "+(j.filas?.i??"—")+(j.recuperacion_dias!==undefined?" · FIFO: "+j.recuperacion_dias+" días · DEV: "+j.recuperacion_dev+" · Recuperadas: "+j.recuperacion_pzs:"");pkg=null;actions.hidden=true}catch(e){status.textContent=e.message;upload.disabled=false}finally{busy(false);$("cv-recovery").disabled=false}}
 upload.onclick=()=>incorporate(false);$("cv-recovery").onclick=()=>incorporate(true);
})();</script>"""

def install(m,actor):
    @m.app.get("/reportes-comerciales/convertidor/worker.js",include_in_schema=False)
    def converter_worker(request:Request):
        actor(m,request,True)
        return Response(WORKER,media_type="application/javascript",headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","X-Robots-Tag":"noindex"})
