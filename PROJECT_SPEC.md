# Especificación funcional y de diseño — YouTube Subscription Tagger

## 1) Propósito del sistema

YouTube Subscription Tagger es una aplicación web personal para **organizar suscripciones de YouTube** con metadatos locales (tags, colores y rating), y para **vigilar videos nuevos** en canales favoritos.

El sistema está diseñado para:
- Importar y mantener sincronizada la lista de suscripciones del usuario autenticado.
- Permitir clasificación flexible por etiquetas múltiples por canal.
- Priorizar canales con un sistema de rating de 1 a 5 estrellas.
- Mostrar una vista especializada de “nuevos videos” para canales favoritos (4★ y 5★).
- Persistir toda la información de organización localmente en SQLite.

---

## 2) Alcance funcional

### 2.1 Gestión de suscripciones
- Obtención de suscripciones del usuario autenticado vía YouTube Data API v3.
- Carga inicial automática en DB cuando la base está vacía.
- Refresco manual que:
  - agrega canales nuevos,
  - actualiza metadatos de canales existentes,
  - **archiva** (no borra) los canales que ya no están en YouTube del usuario, conservando tags y rating,
  - recupera con todos sus datos los canales archivados a los que el usuario se volvió a suscribir.
- Si YouTube no entrega la lista completa, el refresco se cancela sin cambiar nada.

### 2.2 Enriquecimiento local por canal
- Asignación de **tags múltiples** por canal.
- Normalización de tags (trim, deduplicación, orden).
- Asignación de **color por tag** (catálogo global, persistente). Los tags nuevos reciben automáticamente el color menos usado de la paleta.
- Administración global de tags: renombrar, fusionar (renombrar a un nombre existente) y borrar.
- Asignación de **rating** por canal (1–5, o vacío).
- Respaldo: exportar e importar tags, ratings y colores como JSON.
- Respaldo automático de la base: al arrancar, antes de las migraciones, se copia `subscriptions.db` a `respaldos/` (API de respaldo de SQLite) y se conservan las 3 copias más recientes. Si la base no cambió desde el último respaldo, no se hace otra copia.

### 2.3 Exploración y filtrado
- Filtros por tag con tres estados (incluir / excluir / neutro), combinación Y/O, filtro "sin tags".
- Filtro por rating (uno o varios valores, o "sin calificar").
- Búsqueda por texto (título y tags).
- Orden: estrellas, nombre, último video (más reciente / más antiguo), agregados recientemente.
- Filtros, búsqueda y orden se reflejan en la URL (`?tags=…&sin=…&modo=o&estrellas=…&q=…&orden=…`).
- Canales "nuevos" detectados tras un refresco.

### 2.4 Vista de “Nuevos de favoritos”
- Selecciona canales con rating >= 4.
- Guarda los videos de los últimos 30 días, cada uno con marca de **visto**.
- La página se muestra al instante con lo guardado; los videos nuevos se buscan en segundo plano (`POST /api/favoritos/actualizar`), solo los posteriores a la última consulta.
- Abrir un video lo marca como visto; también se puede marcar a mano o "todo como visto".
- Agrupaciones/orden: por canal, fecha descendente, fecha ascendente, últimos 7 días.

### 2.5 Funciones de la 0.4.0
- **Videos por tag:** videos de los últimos 2, 7 o 30 días de los canales con cualquiera de los tags elegidos.
- **Reproducir todo:** en las páginas de videos, abre en YouTube una lista temporal (`watch_videos?video_ids=…`, hasta 50) con los videos en pantalla.
- **Filtro por duración:** todas / sin cortos ni Shorts (≥ 3 min) / largos (> 20 min).
- **Atajos en páginas de videos:** `j`/`k`, `o`/Enter, `v` (visto), `p` (reproducir).
- **Notas por canal**, visibles en la tarjeta, incluidas en la búsqueda y en el respaldo.
- **Sugerencias de tags** en Taguear, a partir de canales tagueados con descripciones parecidas (ver `suggestions.py`).
- **Estadísticas:** totales y barras por tag, estrellas, actividad y videos de favoritos.
- **Desuscribirse** desde Depuración, con doble confirmación; el canal queda archivado.

---

## 3) Actores y contexto de uso

### 3.1 Actor principal
- **Usuario autenticado de YouTube** que desea organizar su feed de suscripciones de forma personalizada.

### 3.2 Entorno
- Ejecución local (desktop/server personal), interfaz web vía navegador.
- Persistencia en archivo SQLite local.
- Integración externa con APIs de Google/YouTube mediante OAuth 2.0.

---

## 4) Arquitectura lógica

## 4.1 Capas

1. **Presentación (Frontend web)**
   - Plantillas HTML server-side.
   - JavaScript para interacción, filtros dinámicos y llamadas API internas.
   - CSS para layout responsive y componentes UI.

2. **Aplicación (Flask)**
   - Rutas de render y API JSON.
   - Orquestación entre autenticación, obtención de datos externos y persistencia local.

3. **Dominio/Servicios**
   - Módulo de integración YouTube (OAuth, llamadas API, parsing/normalización de respuesta, tratamiento de errores).

4. **Persistencia**
   - Módulo SQLite con funciones CRUD y estado de aplicación.

## 4.2 Principios de diseño observados
- Persistencia local y simple (single-user mindset).
- UI orientada a productividad (filtros rápidos, colorización, búsqueda instantánea).
- Degradación controlada ante errores de API (mensajes útiles + fallback a caché en favoritos).

---

## 5) Modelo de datos (conceptual)

### 5.1 Entidad Channel
- `channel_id` (PK)
- `title`
- `thumbnail_url`
- `tags` (lista serializada como JSON)
- `rating` (nullable, 1–5)
- `last_video_at`, `last_checked_at` (relevamiento de actividad)
- `uploads_playlist_id` (lista de videos subidos; no cambia, se guarda para ahorrar consultas)
- `added_at` (cuándo apareció en la app; NULL para canales anteriores a la 0.3.0)
- `notes` (nota libre del usuario)
- `about_text`, `about_country`, `about_language`, `about_fetched_at` (descripción de YouTube, para sugerir tags)
- `archived_at` (NULL = activo; con fecha = el usuario se desuscribió)

### 5.2 Entidad TagColor
- `tag` (PK)
- `color` (hex)

### 5.3 Entidad AppState
- `key` (PK)
- `value`

Claves usadas: `favorites_last_check_at`, `activity_last_survey_at`, `my_channel_title`.

### 5.4 Entidad FavoriteVideoCache
- `video_id` (PK)
- `channel_id`, `channel_title`, `title`, `published_at`, `thumbnail_url`, `video_url`, `duration_text`
- `duration_seconds`
- `seen` (0/1)

Objetivo: los videos de favoritos de la ventana de 30 días, con su marca de visto.

---

## 6) Integraciones externas

### 6.1 YouTube Data API v3
- Scope pedido: `youtube` (administrar), usado solo para desuscribirse. Con un token anterior de `youtube.readonly` todo lo demás funciona y la UI ofrece volver a autorizar.
- Operaciones usadas:
  - lectura de datos del canal autenticado,
  - lectura paginada de suscripciones,
  - lectura de playlist de uploads por canal,
  - lectura de duración por lote de videos,
  - lectura de descripción, palabras clave, país e idioma de canales (de a 50),
  - búsqueda y borrado de una suscripción (desuscribirse: ~51 unidades).

### 6.2 OAuth 2.0
- Autorización desde la propia web: si no hay credenciales válidas, la app muestra una página con el botón «Autorizar con Google» (`/autorizar` → Google → `/oauth2callback`), con redirección loopback a `127.0.0.1` y PKCE.
- Desde una terminal se puede usar el flujo de app instalada (`get_authenticated_service(interactive=True)`).
- Persistencia de credenciales en token local reutilizable.
- Reintento con refresh token cuando expira.
- Invalidación de token local cuando Google rechaza el permiso (`invalid_grant`). Un fallo de red no borra el token: la página ofrece reintentar.

---

## 7) Especificación de comportamientos clave

### 7.1 Inicio de aplicación y autenticación
1. Verifica existencia de token local.
2. Si falta o es inválido, muestra la página de autorización con el botón «Autorizar con Google» (o «Reintentar» si el problema es de red).
3. Construye cliente YouTube.
4. Si DB está vacía, ejecuta importación inicial de suscripciones.

### 7.2 Refresh de suscripciones
1. Descarga suscripciones actuales desde YouTube. Si la lista no se pudo obtener completa, se cancela.
2. Compara IDs API vs IDs activos y archivados en la DB.
3. Archiva los activos ausentes en la API.
4. Inserta/actualiza todas las suscripciones obtenidas (las archivadas que volvieron se desarchivan).
5. Devuelve los IDs nuevos y recuperados; el cliente recarga la página y muestra el panel de canales nuevos.

### 7.3 Gestión de tags
- Entrada tipo texto CSV.
- Proceso de normalización:
  - trim por ítem,
  - eliminación de vacíos,
  - deduplicación,
  - orden alfabético.
- Guardado en canal y actualización de:
  - tags visibles del canal,
  - catálogo global de tags,
  - colores vigentes por tag.

### 7.4 Gestión de color por tag
- Validación de color hex (`#rgb` o `#rrggbb`).
- Persistencia por nombre de tag.
- Propagación visual del color en:
  - filtros,
  - listado interactivo de tags,
  - badges en canales.

### 7.5 Gestión de rating
- Validación entera 1–5 o null.
- Persistencia por canal.
- Reordenamiento natural del listado por rating descendente y luego título.

### 7.6 Nuevos videos en favoritos
1. Obtiene canales activos con rating >= 4.
2. Borra los videos guardados fuera de la ventana de 30 días o de canales que dejaron de ser favoritos.
3. Si la última consulta fue hace menos de 60 s (y no se fuerza), no consulta YouTube.
4. Pide la lista de videos subidos de los canales que no la tienen guardada (de a 50 por consulta).
5. Consulta los canales en paralelo, deteniendo la paginación al aparecer un video anterior a la última consulta.
6. Pide las duraciones en lotes de 50 y agrega los videos nuevos (los existentes conservan su marca de visto).
7. Si todo salió bien, actualiza el timestamp; si falló algún canal, devuelve un aviso y no lo actualiza.

---

## 8) Contratos de interfaz (API interna)

### Páginas
- `GET /`: lista de canales, filtros, orden y acciones.
- `GET /nuevos-favoritos`: videos de favoritos (lo guardado; la actualización la pide el navegador).
- `GET /news`: videos de las últimas 48 h de los canales con tag `news`.
- `GET /taguear`: tagueo rápido de canales sin tags.
- `GET /depuracion`: canales inactivos hace N meses (3, 6, 12, 24) y canales archivados.
- `GET /videos?tags=a,b&dias=2|7|30`: videos recientes de los canales con alguno de esos tags (los busca el navegador con `GET /api/videos`, con caché de 5 min).
- `GET /estadisticas`: totales y gráficos de barras (tags, estrellas, actividad, videos de favoritos).
- `GET /tags`: administración de tags y respaldo. Acepta `?mensaje=` y `?error=` para avisos.
- `GET /ayuda`: instrucciones de uso.
- `GET /autorizar` → Google → `GET /oauth2callback`: autorización OAuth desde el navegador.

### Canales y tags
- `POST /refresh_from_youtube` → `{success, message, new_channel_ids, archived_count}`.
- `POST /api/tags/<channel_id>` `{tags: "a, b" | ["a","b"]}` → `{success, tags, unique_tags, tag_colors}`.
- `POST /api/tags/renombrar` `{old, new}` → `{success, changed, merged, unique_tags, tag_colors}`. Rechaza nombres con comas.
- `POST /api/tags/borrar` `{tag}` → `{success, changed, unique_tags, tag_colors}`.
- `POST /api/tags/color/<tag_name>` `{color: "#rgb" | "#rrggbb"}` → `{success, all_colors}`.
- `POST /api/rating/<channel_id>` `{rating: 1..5 | null}` → `{success, rating}`.
- `POST /api/canales/<channel_id>/borrar`: borra definitivamente un canal **archivado** (404 si no lo está).
- `POST /api/notas/<channel_id>` `{nota}`: guarda o borra la nota.
- `POST /api/canales/descripciones`: lee de YouTube las descripciones que faltan.
- `GET /api/sugerencias` → `{suggestions: {channel_id: {tags: [{tag, score}], similar}}, about}`.
- `POST /api/desuscribir/<channel_id>`: desuscribe en YouTube y archiva. 403 con `needs_permission` y `authorize_url` si el token no tiene el scope `youtube`.

### Videos
- `POST /api/favoritos/actualizar` `{force?}` → `{success, fetched, message, videos, unseen}`.
- `POST /api/videos/visto` `{video_ids, seen}` y `POST /api/videos/visto-todos`.
- `GET /api/news/count` → `{success, count, channel_count, window_hours, message}` (caché de 5 min).

### Depuración
- `POST /api/depuracion/relevar` `{only_missing}` y `GET /api/depuracion/estado`.

### Respaldo
- `GET /respaldo/exportar`: descarga `ytt-respaldo-AAAA-MM-DD.json`.
- `POST /respaldo/importar` (multipart, campo `archivo`): reemplaza tags y rating de los canales presentes en el archivo; redirige a `/tags` con el resultado.

---

## 9) Reglas de negocio

1. Un canal se identifica de forma única por `channel_id`.
2. Los tags son metadatos locales y no alteran YouTube.
3. Un canal puede tener cero o múltiples tags.
4. El rating es opcional, entero de 1 a 5.
5. “Favorito” se define por rating mínimo configurable (actualmente 4).
6. Los colores se asignan por tag global (no por canal); los tags nuevos reciben uno automáticamente.
7. La sincronización archiva (no borra) los canales no vigentes en las suscripciones remotas. Borrar es una acción explícita del usuario sobre un canal archivado.
8. Una sincronización con datos incompletos no debe archivar canales.
9. Un video de favoritos marcado como visto conserva la marca aunque se vuelva a consultar.

---

## 10) Requisitos no funcionales

### 10.1 Usabilidad
- Interfaz orientada a acciones frecuentes (etiquetar, filtrar, buscar, refrescar).
- Feedback inmediato de estados y errores.

### 10.2 Rendimiento
- Consultas a YouTube en paralelo (hasta 16 a la vez) con una conexión por hilo.
- Datos que no cambian guardados en la base: lista de videos subidos de cada canal y título del canal propio.
- El token renovado se guarda en disco, así no se renueva en cada pedido.
- Paginación de videos que se detiene al llegar a videos ya consultados; duraciones en lotes de 50.
- Filtrado y orden del lado del cliente sobre un índice en memoria; `content-visibility` para las tarjetas fuera de pantalla.

### 10.3 Robustez
- Manejo explícito de errores HTTP/API.
- Mensajes de error amigables para usuario final.
- Migraciones simples de esquema al inicializar DB.

### 10.4 Persistencia y portabilidad
- Base SQLite local portable por archivo.
- Estado OAuth y DB migrables entre instalaciones.

### 10.5 Seguridad operativa
- Requiere secreto de cliente OAuth local.
- Recomendada configuración de `FLASK_SECRET_KEY` en entornos no dev.
- El sistema solo modifica la cuenta de YouTube cuando el usuario aprieta «Desuscribirme» (con doble confirmación).

---

## 11) Diseño de la experiencia de usuario (UX)

### 11.1 Estructura común
- Barra de navegación fija en todas las páginas: Canales, Favoritos (videos sin ver), News (videos recientes), Taguear (canales sin tags), Depuración, Tags; accesos a YouTube, historial, ayuda y tema claro/oscuro.
- Toda la interfaz en castellano.

### 11.2 Vista principal
- Barra lateral con filtros de tags (incluir/excluir, Y/O, Limpiar) y de estrellas.
- Encabezado con nombre del canal propio, contador de canales visibles y "Actualizar desde YouTube".
- Buscador (atajo `/`, `Esc` para limpiar), selector de orden y vista tarjetas/lista.
- Tarjetas con miniatura, enlace al canal, estrellas, "último video hace X" y tags como chips (× para quitar, "+ tag" con sugerencias para agregar).

### 11.3 Vista “Favoritos”
- Resumen de videos sin ver, "Mostrar vistos", "Marcar todo como visto".
- Agrupación/orden con botones; cada video con miniatura, título, canal, fecha relativa, duración y botón de visto.

---

## 12) Observabilidad y diagnósticos

- Logging estructurado básico en backend.
- Distinción de contextos de error API (suscripciones, channel_info, favorite_videos).
- Mensajería específica para `quotaExceeded` con pista de próximo reset diario.

---

## 13) Restricciones y supuestos

1. Escenario primario de un solo usuario por instancia.
2. Dependencia de disponibilidad/cuota de YouTube Data API.
3. No existe sincronización multi-dispositivo en tiempo real (solo por mover archivos locales).
4. No hay control de usuarios/roles internos (se delega identidad a OAuth Google).

---

## 14) Criterios de aceptación del sistema (alto nivel)

1. El usuario puede autenticarse y visualizar sus suscripciones.
2. Puede etiquetar canales y ver los tags aplicados de forma persistente.
3. Puede filtrar por tags (incluyendo combinaciones y “sin tags”).
4. Puede asignar y reutilizar colores por tag en toda la UI.
5. Puede refrescar y reflejar altas/bajas de suscripciones remotas.
6. Puede puntuar canales y obtener priorización visual.
7. Puede consultar videos nuevos de favoritos desde la última verificación.
8. Ante fallo de API en favoritos, recibe aviso y datos cacheados.

---

## 15) Entregable esperado para agentes de codificación

Este documento define el **qué** del sistema (objetivos, comportamiento, reglas, datos, endpoints, UX y restricciones) para que un agente pueda reconstruirlo o evolucionarlo sin necesidad de conocer la implementación concreta actual.
