const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {JSDOM}=require('jsdom');
const code=fs.readFileSync(path.join(__dirname,'../../v193_sellthrough_clean_ui.py'),'utf8').match(/<script id="v193-sellthrough-clean-js">([\s\S]*?)<\/script>/)[1];

function fixture(visible){
  const dom=new JSDOM('<main class="main"><div id="analysisNav"><button class="switch active" data-sub="sellthrough" data-tab-key="commercial.sellthrough">Sell Through</button><button data-sub="more">Más</button></div><section class="page active" id="page-sellthrough"></section><div class="commercialFilter"></div></main>',{url:'https://example.test',runScripts:'dangerously',pretendToBeVisual:true});
  const w=dom.window, requests=[];
  w.MAIN='analysis';w.SUB='macro';w.TAB_VISIBILITY={'commercial.sellthrough':visible};
  w.fetch=async url=>{requests.push(url);return {ok:true,text:async()=>JSON.stringify({})}};
  w.eval(code);
  w.document.dispatchEvent(new w.Event('DOMContentLoaded'));
  return {dom,w,requests};
}

test('modern Sell Through takes sole canonical tab key and opens its own report',()=>{
  const {dom,w,requests}=fixture(true);
  try{
    const legacy=w.document.querySelector('[data-sub="sellthrough"]');
    const current=w.document.getElementById('v193SellBtn');
    assert.equal(legacy.hidden,true);
    assert.equal(legacy.classList.contains('hidden'),true);
    assert.equal(legacy.style.getPropertyPriority('display'),'important');
    assert.equal(legacy.dataset.tabKey,undefined);
    assert.equal(current.hidden,false);
    assert.equal(w.document.querySelectorAll('[data-tab-key="commercial.sellthrough"]').length,1);
    current.click();
    assert.equal(w.SUB,'sellthrough-clean');
    assert.equal(w.document.querySelector('.page.active').id,'page-sellthrough-clean');
    assert.equal(w.document.querySelector('#analysisNav .active').id,'v193SellBtn');
    assert.ok(requests.some(x=>x.startsWith('/api/commercial-sellthrough-v2?')));
  }finally{dom.window.close();}
});

test('modern Sell Through honors an existing administrator visibility restriction',()=>{
  const {dom,w}=fixture(false);
  try{
    assert.equal(w.document.getElementById('v193SellBtn').hidden,true);
    assert.equal(w.document.querySelector('[data-sub="sellthrough"]').hidden,true);
  }finally{dom.window.close();}
});
