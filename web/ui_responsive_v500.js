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
    if(body.classList.contains('or-ui-v500'))setupDrawer();
    const scan = () => {
      if(body.classList.contains('or-ui-commercial'))qa('main>nav').forEach(setupRail);
      else qa('#operativoNav,#analysisNav,#v200OperationTabs').forEach(setupRail);
      dateFallback();
    };
    scan();
    doc.addEventListener('report-tabs-visibility-changed',scan);
  }
  if(doc.readyState==='loading')doc.addEventListener('DOMContentLoaded',init,{once:true});else init();
})();
