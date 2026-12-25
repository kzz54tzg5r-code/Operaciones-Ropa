const CACHE_NAME = 'operaciones-ropa-runtime-safe-update-v512';
const STATIC_ASSETS = [
  '/static/ac_barcode.js?v=417',
  '/static/ac_scanner.js?v=417',
  '/static/offline.html',
  '/static/ui_responsive_v501.css?v=501',
  '/static/ui_responsive_v501.js?v=511',
  '/static/ui_mobile_v503.css?v=511',
  '/static/ui_mobile_v503.js?v=511',
  '/static/price_shoes_logo.png?v=395',
  '/static/app-icon-192.svg?v=403',
  '/static/app-icon-512.svg?v=403',
  '/static/app-icon-maskable.svg?v=403',
  '/static/app-logo.svg',
  '/static/app-logo-white.svg',
  '/static/pwa_brand.css?v=395',
  '/static/pwa_brand.js?v=403',
  '/static/design_system.css',
  '/static/design_system.js',
  '/static/report_tab_mundial_v7.js',
  '/static/pwa_install.js',
  '/static/ios_native.js',
  '/static/compact_reports.css?v=413',
  '/static/compact_reports.js?v=363',
  '/static/center_lanes.js?v=512',
  '/static/navegacion_unificada_v363.css?v=3635',
  '/static/navegacion_unificada_v363.js?v=3635',
  '/static/detalle_operativo_opcion1_v365.css?v=365',
  '/static/detalle_operativo_opcion1_v365.js?v=511',
  '/static/recuperacion_visible_v373.css?v=373',
  '/static/recuperacion_visible_v373.js?v=373',
  '/static/colaboradores_sin_productividad_v400.css?v=400',
  '/static/colaboradores_sin_productividad_v400.js?v=400',
  '/static/colaborador_bajas_unificacion_v402.css?v=402',
  '/static/colaborador_bajas_unificacion_v402.js?v=402',
  '/static/reporte_visual_v403.css?v=403',
  '/static/centro_periodos_v403.js?v=403',
  '/static/price_shoes_white.svg?v=403',
  '/static/access_history_option4_v405.css?v=405',
  '/static/access_history_option4_v405.js?v=408',
  '/static/reporte_adaptable_v407.css?v=407',
  '/static/reporte_adaptable_v407.js?v=407',
  '/static/designs_25_approved_v410.css?v=414',
  '/static/designs_25_approved_v410.js?v=410',
  '/static/correccion_visual_v411.css?v=411',
  '/static/correccion_visual_v411.js?v=411',
  '/static/acordeon_jerarquico_v412.css?v=412',
  '/static/acordeon_jerarquico_v412.js?v=412',
  '/static/centro_movil_paridad_v413.css?v=445',
  '/static/centro_indicadores_v448.js?v=512'
];

const putInCache = async (request, response) => {
  if (!response || response.status !== 200 || response.type !== 'basic') return;
  const cache = await caches.open(CACHE_NAME);
  await cache.put(request, response.clone());
};

const cachedFallback = async (request, fallbackUrl = null) => {
  // Un logo/versionado nuevo no debe recuperar una versión vieja por ignoreSearch.
  const brandPaths = ['/price_shoes_logo.png', '/app-icon-192.svg',
    '/app-icon-512.svg', '/app-icon-maskable.svg', '/pwa_brand.css', '/pwa_brand.js'];
  const isBrand = brandPaths.some(path => new URL(request.url).pathname.endsWith(path));
  const cached = await caches.match(request, { ignoreSearch: !isBrand });
  if (cached) return cached;
  if (fallbackUrl) {
    const fallback = await caches.match(fallbackUrl, { ignoreSearch: true });
    if (fallback) return fallback;
  }
  return null;
};

const networkFirst = async (request, fallbackUrl = null) => {
  try {
    const response = await fetch(request, { cache: 'no-store' });

    // Render puede devolver 502/503/504 durante el relevo entre deploys.
    // No mostramos esa pantalla al usuario: conservamos el shell que ya tenía
    // funcionando y la app vuelve a consultar el backend cuando éste regresa.
    if ([502, 503, 504].includes(response.status)) {
      const fallback = await cachedFallback(request, fallbackUrl);
      if (fallback) return fallback;
    }

    await putInCache(request, response);
    return response;
  } catch (error) {
    const fallback = await cachedFallback(request, fallbackUrl);
    if (fallback) return fallback;
    throw error;
  }
};

self.addEventListener('install', event => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE_NAME);
    await cache.addAll(STATIC_ASSETS);

    // Guardar un shell de la aplicación sin hacer fallar la instalación si
    // justo coincide con un despliegue de Render.
    try {
      const shellRequest = new Request('/', { cache: 'no-store', credentials: 'same-origin' });
      const shellResponse = await fetch(shellRequest);
      if (shellResponse.ok) await cache.put('/', shellResponse.clone());
    } catch (_) {}

    // Existing pages decide when their pending work permits activation.
  })());
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(key => key.startsWith('operaciones-ropa-runtime-') && key !== CACHE_NAME).map(key => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('message', event => {
  if (event.data?.type === 'SKIP_WAITING') self.skipWaiting();

  if (event.data?.type === 'REFRESH_APP_SHELL') {
    event.waitUntil((async () => {
      const cache = await caches.open(CACHE_NAME);
      await Promise.all(STATIC_ASSETS.map(async url => {
        try {
          const response = await fetch(url, { cache: 'no-store' });
          if (response.ok) await cache.put(url, response.clone());
        } catch (_) {}
      }));
    })());
  }
});

self.addEventListener('fetch', event => {
  const request = event.request;
  const url = new URL(request.url);

  if (request.method !== 'GET' || url.origin !== self.location.origin) return;

  // Datos, sesiones, descargas y reportes nunca se almacenan en caché.
  if (url.pathname.startsWith('/api/')) {
    // Nunca guardar respuestas API en la caché de la PWA.
    // Los reportes autenticados usan caché de servidor acotada a 20 s,
    // con clave por usuario/rol/tienda y revisión de datos; no forzar
    // "no-store" en la PETICIÓN porque desactiva esa optimización.
    const reportPath = /^\/api\/operations\/(?:project-scope-v151|meta|year)$/.test(url.pathname);
    event.respondWith(reportPath ? fetch(request) : fetch(request, { cache: 'no-store' }));
    return;
  }

  // La navegación siempre intenta el servidor primero.
  if (request.mode === 'navigate') {
    event.respondWith((async () => {
      try {
        const response = await networkFirst(request, '/');
        if ([502,503,504].includes(response.status)) {
          const offline = await caches.match('/static/offline.html');
          if (offline) return offline;
        }
        return response;
      } catch (_) {
        const shell = await caches.match('/');
        if (shell) return shell;
        const offline = await caches.match('/static/offline.html');
        if (offline) return offline;
        return new Response('Operaciones Ropa está reconectando…', {
          status: 503,
          headers: {'Content-Type':'text/plain; charset=utf-8','Retry-After':'5'}
        });
      }
    })());
    return;
  }

  // CSS/JS/íconos: siempre red primero; caché sólo como respaldo sin conexión.
  if (url.pathname.startsWith('/static/')) {
    event.respondWith(networkFirst(request));
  }
});
