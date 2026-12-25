/* V500: presentation controls, never clones menus or changes report values. */
(() => {
  'use strict';
  const doc = document, body = doc.body;
  const q = (s, root = doc) => root.querySelector(s);
  const qa = (s, root = doc) => Array.from(root.querySelectorAll(s));
  const mobile = matchMedia('(max-width:900px)');
  const button = (label, text, className) => {
    const el = doc.createElement('button');
    el.type = 'button'; el.className = className || '';
    el.setAttribute('aria-label', label); el.textContent = text;
    return el;
  };
  // Existing controls stay in place, retain listeners and role visibility.
  const paths={
    areas:'M4 8h16m-5-5 5 5-5 5M20 16H4m5-5-5 5 5 5',
    operativo:'M20 12a8 8 0 1 1-2.3-5.7M20 4v6h-6',
    operation:'M6 2h8l4 4v16H6zM14 2v5h5M9 13h6M9 17h6',
    analysis:'M4 19V9m6 10V5m6 14v-7m4 7H2',
    ac:'M3 7l9-4 9 4v10l-9 4-9-4zM3 7l9 4 9-4m-9 4v10',
    bonuses:'M8 4h8v4a4 4 0 0 1-8 0V4ZM8 5H3v2a4 4 0 0 0 5 4m8-6h5v2a4 4 0 0 1-5 4M12 12v5m-4 4h8m-7-4h6',
    users:'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8m13 18v-2a4 4 0 0 0-3-3.87',
    share:'M18 6l-12 6 12 6M18 3a3 3 0 1 0 0 6 3 3 0 0 0 0-6M6 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6m12 6a3 3 0 1 0 0 6 3 3 0 0 0 0-6',
    report:'M4 4h16v16H4zM4 9h16M9 9v11m5-11v11',
    ranking:'M3 20h18M6 20V10h4v10m4 0V4h4v16',
    trend:'M3 17l6-6 4 4 8-10m-5 0h5v5',
    stock:'M4 7h16v14H4zM3 3h18v4H3zM9 12h6',
  };
  function icon(key){
    const el=doc.createElement('span');el.className='or501-icon';el.setAttribute('aria-hidden','true');
    const svg=doc.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('fill','none');svg.setAttribute('stroke','currentColor');svg.setAttribute('stroke-width','1.8');svg.setAttribute('stroke-linecap','round');svg.setAttribute('stroke-linejoin','round');
    const p=doc.createElementNS('http://www.w3.org/2000/svg','path');p.setAttribute('d',paths[key]||paths.report);svg.append(p);el.append(svg);return el;
  }
  function setupSidebar(){
    const side=q('#sidebar');if(!side)return;
    const update=()=>{
      qa(':scope > .nav,:scope > .ac-sidebar-entry',side).forEach(a=>{
        const key=a.dataset.main||(a.classList.contains('rc-area-entry')?'areas':'ac');
        const names={areas:'Menú principal',operativo:'Cambios y Muertos',operation:'Operación',analysis:'Análisis Comercial',ac:'Operaciones AC',bonuses:'Bonos',users:'Usuarios',share:'Compartir sistema'};
        const name=names[key]||a.querySelector('.v176-nav-label')?.textContent?.trim()||a.textContent.trim();
        if(!a.querySelector(':scope > .or-icon,:scope > .or501-icon')) {
          const old=a.querySelector(':scope > .ac-icon');if(old)old.replaceWith(icon(key));else a.prepend(icon(key));
        }
        let label=a.querySelector(':scope > .v176-nav-label,:scope > .or501-label');
        if(!label){label=doc.createElement('span');label.className='or501-label';
          // The AC entry originally has an unwrapped text node. Wrap only the label, not its action.
          [...a.childNodes].filter(n=>n.nodeType===3&&n.textContent.trim()).forEach(n=>n.remove());
          a.insertBefore(label,a.querySelector('small')||null);
        }
        if((key==='areas'||key==='ac'||!label.textContent.trim())&&label.textContent!==name)label.textContent=name;
        if(a.getAttribute('aria-label')!==name)a.setAttribute('aria-label',name);
        if(a.title!==name)a.title=name;
      });
    };
    update();let frame=0;
    new MutationObserver(()=>{if(!frame)frame=requestAnimationFrame(()=>{frame=0;update()})}).observe(side,{childList:true,subtree:true});
  }
  function setupReportIcons(rail){
    if(rail.getAttribute('aria-label')==='Línea')return;
    qa(':scope > a.btn',rail).forEach(a=>{
      if(a.querySelector('.or501-icon'))return;
      const url=new URL(a.href,location.href);
      const key=url.pathname==='/'?'operativo':/posicionamiento|escalafon|scorecard/.test(url.href)?'ranking':/proyecciones|ejecutivo/.test(url.href)?'trend':/cobijas|calcetas|lenceria/.test(url.href)?'stock':'report';
      a.prepend(icon(key));
    });
  }
  function setupDrawer() {
    const aside = q('#sidebar'), main = q('#appView .shell>.main'), app = q('#appView');
    if (!aside || !main || !app || q('.or-ui-mobilebar')) return;
    const header = doc.createElement('div'); header.className = 'or-ui-mobilebar';
    const toggle = button('Abrir menú principal', '☰  Menú');
    toggle.setAttribute('aria-controls', 'sidebar'); toggle.setAttribute('aria-expanded', 'false');
    const brand = doc.createElement('strong'); brand.textContent = 'Operaciones Ropa';
    header.append(toggle, brand); main.prepend(header);
    const close = button('Cerrar menú principal', '×', 'or-ui-close');
    aside.prepend(close);
    const backdrop = button('Cerrar menú principal', '', 'or-ui-backdrop');
    backdrop.tabIndex = -1; app.append(backdrop);
    aside.setAttribute('aria-label', 'Menú principal');
    function setOpen(open, restore = true) {
      open = open && mobile.matches && !app.classList.contains('hidden');
      // Only the unified drawer may own the mobile backdrop.
      body.classList.remove('or-mobile-drawer-open');
      const wasOpen = body.classList.contains('or-ui-drawer-open');
      body.classList.toggle('or-ui-drawer-open', open);
      toggle.setAttribute('aria-expanded', String(open));
      if (open) close.focus({preventScroll:true});
      else if (wasOpen && restore && mobile.matches) toggle.focus({preventScroll:true});
    }
    toggle.addEventListener('click', () => setOpen(!body.classList.contains('or-ui-drawer-open')));
    close.addEventListener('click', () => setOpen(false));
    backdrop.addEventListener('click', () => setOpen(false));
    aside.addEventListener('click', e => {
      if (e.target.closest('button[data-main],a[href],#logout')) setOpen(false, false);
    });
    doc.addEventListener('keydown', e => {
      if (!body.classList.contains('or-ui-drawer-open')) return;
      if (e.key === 'Escape') { e.preventDefault(); setOpen(false); }
      if (e.key === 'Tab') {
        const items = qa('button,a[href],select,input,[tabindex="0"]',aside).filter(el => !el.disabled && el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden');
        if (!items.length) return;
        if (e.shiftKey && (doc.activeElement === items[0] || !aside.contains(doc.activeElement))) {e.preventDefault();items[items.length-1].focus();}
        else if (!e.shiftKey && (doc.activeElement === items[items.length-1] || !aside.contains(doc.activeElement))) {e.preventDefault();items[0].focus();}
      }
    });
    const mediaChanged = () => { if (!mobile.matches) setOpen(false,false); };
    if (mobile.addEventListener) mobile.addEventListener('change', mediaChanged);
    else mobile.addListener(mediaChanged);
    new MutationObserver(() => {if(app.classList.contains('hidden'))setOpen(false,false);}).observe(app,{attributes:true,attributeFilter:['class']});
    body.classList.add('or-ui-drawer-ready');
  }
  const seen = new WeakMap();
  function setupRail(rail) {
    if (seen.has(rail)) return;
    const isReports = body.classList.contains('or-ui-commercial');
    if (isReports && !rail.hasAttribute('aria-label')) rail.setAttribute('aria-label','Reportes comerciales');
    const help = doc.createElement('div'); help.className = 'or-ui-rail-help'; help.hidden = true;
    const text = doc.createElement('span'); text.textContent = 'Desliza para ver más pestañas';
    const left = button('Ver pestañas anteriores','‹'), right = button('Ver más pestañas','›');
    help.append(text, left, right); rail.before(help);
    if (rail.id) {left.setAttribute('aria-controls',rail.id);right.setAttribute('aria-controls',rail.id);}
    let previousActive = null, frame = 0, reveal = false;
    const schedule = (bringActive = false) => {
      reveal = reveal || bringActive;
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        const active = q(':scope > .active, :scope > [aria-selected="true"], :scope > a.primary',rail);
        if (isReports) qa(':scope > a',rail).forEach(a => {
          if(a.classList.contains('primary'))a.setAttribute('aria-current','page');
          else a.removeAttribute('aria-current');
        });
        if (reveal && active && active !== previousActive && active.getClientRects().length && rail.clientWidth) {
          const r = rail.getBoundingClientRect(), a = active.getBoundingClientRect();
          if (a.left < r.left + 5) rail.scrollLeft += a.left-r.left-6;
          else if (a.right > r.right-5) rail.scrollLeft += a.right-r.right+6;
          previousActive = active;
        }
        reveal = false;
        const overflow = rail.clientWidth > 0 && rail.getClientRects().length > 0 && rail.scrollWidth > rail.clientWidth + 4;
        help.hidden = !overflow; help.classList.toggle('or-ui-overflow', overflow);
        left.disabled = rail.scrollLeft < 3;
        right.disabled = rail.scrollLeft + rail.clientWidth >= rail.scrollWidth-3;
      });
    };
    const slide = d => rail.scrollBy({left:d*Math.max(100,rail.clientWidth*.75),behavior:matchMedia('(prefers-reduced-motion:reduce)').matches?'auto':'smooth'});
    left.addEventListener('click',()=>slide(-1));right.addEventListener('click',()=>slide(1));
    rail.addEventListener('scroll',()=>schedule(),{passive:true});
    rail.addEventListener('click',()=>schedule(true));
    new MutationObserver(()=>schedule(true)).observe(rail,{childList:true,subtree:true,attributes:true,attributeFilter:['class','hidden','aria-selected','aria-hidden']});
    if ('ResizeObserver' in window) new ResizeObserver(()=>schedule(true)).observe(rail);
    window.addEventListener('resize',()=>schedule(true),{passive:true});
    doc.addEventListener('report-tabs-visibility-changed',()=>schedule(true));
    seen.set(rail,help);schedule(true);
  }
  function dateFallback() {
    // Safari versions without native week/month inputs retain the ISO value expected by current forms.
    qa('input[type="week"],input[type="month"]').forEach(input => {
      const type = input.getAttribute('type');
      if (input.type === type) return;
      const week = type === 'week';
      input.placeholder = week ? '2026-W52' : '2026-12';
      input.title = week ? 'Semana ISO: AAAA-WNN (ej. 2026-W52)' : 'Mes: AAAA-MM (ej. 2026-12)';
      input.pattern = week ? '[0-9]{4}-W(0[1-9]|[1-4][0-9]|5[0-3])' : '[0-9]{4}-(0[1-9]|1[0-2])';
      input.autocomplete = 'off'; input.spellcheck = false;
      input.setAttribute('autocapitalize','characters');
    });
  }
  function init() {
    if(body.classList.contains('or-ui-v500')){setupSidebar();setupDrawer();}
    const scan = () => {
      if(body.classList.contains('or-ui-commercial'))qa('main>nav').forEach(rail=>{setupReportIcons(rail);setupRail(rail);});
      else qa('#operativoNav,#analysisNav,#v200OperationTabs').forEach(setupRail);
      dateFallback();
    };
    scan();
    doc.addEventListener('report-tabs-visibility-changed',scan);
  }
  if(doc.readyState==='loading')doc.addEventListener('DOMContentLoaded',init,{once:true});else init();
})();
