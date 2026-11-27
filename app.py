import json
import logging
import os
import queue
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from flask import Flask, Response, render_template, request, jsonify, redirect, session, url_for

import database as db
import suggestions
import youtube_api as yt
from version import __version__, __release_date__

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

# Cuántas consultas a YouTube se hacen a la vez. Cada una tarda ~0,6 s por la demora de la red,
# no por trabajo local, así que conviene lanzar varias juntas. La cuota gastada es la misma.
API_WORKERS = 16

ACTIVITY_MONTHS_DEFAULT = 6
ACTIVITY_MONTH_OPTIONS = [3, 6, 12, 24]

FAVORITES_MIN_RATING = 4
# Los videos de favoritos se guardan durante esta cantidad de días
FAVORITES_WINDOW_DAYS = 30
# Si se recarga la página enseguida, no se vuelve a consultar YouTube
FAVORITES_MIN_REFRESH_SECONDS = 60

NEWS_TAG = 'news'
NEWS_WINDOW_HOURS = 48
NEWS_CACHE_TTL_SECONDS = 5 * 60

AUTH_NEEDED_MESSAGE = "Hay que autorizar la app con Google. Recargá la página principal y apretá «Autorizar con Google»."

# Estado del relevamiento de actividad (una sola corrida a la vez)
_activity_survey = {
    "running": False,
    "done": 0,
    "total": 0,
    "updated": 0,
    "error": None,
    "started_at": None,
    "finished_at": None
}
_activity_lock = threading.Lock()

# Cache en memoria de los videos de canales "news", para no gastar cuota en cada recarga
_news_cache = {"fetched_at": 0.0, "videos": None, "channel_ids": frozenset()}
_news_cache_lock = threading.Lock()

app = Flask(__name__)
app.secret_key = os.environ.get('FLASK_SECRET_KEY', 'dev-secret-key-replace-in-prod')
app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024  # respaldos a importar
# Sin esto, la indentación de las plantillas era más de la mitad del HTML de la página principal
app.jinja_env.trim_blocks = True
app.jinja_env.lstrip_blocks = True


@app.context_processor
def inject_globals():
    """Datos que usan todas las páginas: versión y números de la barra de navegación."""
    return {
        "version": __version__,
        "release_date": __release_date__,
        "nav_counts": db.get_nav_counts(),
        "news_tag": NEWS_TAG,
        "news_window_hours": NEWS_WINDOW_HOURS,
        "tag_palette": db.TAG_PALETTE,
        "DEFAULT_TAG_COLOR": db.DEFAULT_TAG_COLOR,
    }


@app.template_filter('hace')
def time_ago(iso_value):
    """'2026-03-12T10:00:00Z' → 'hace 8 meses' (o '' si no hay fecha)."""
    if not iso_value:
        return ''
    try:
        moment = datetime.fromisoformat(str(iso_value).replace('Z', '+00:00'))
    except ValueError:
        return ''
    seconds = (datetime.now(moment.tzinfo) - moment).total_seconds()
    if seconds < 3600:
        return 'hace menos de una hora'
    for size, singular, plural in (
        (365 * 86400, 'año', 'años'),
        (30 * 86400, 'mes', 'meses'),
        (7 * 86400, 'semana', 'semanas'),
        (86400, 'día', 'días'),
        (3600, 'hora', 'horas'),
    ):
        if seconds >= size:
            amount = int(seconds // size)
            return f"hace {amount} {singular if amount == 1 else plural}"
    return ''


def render_auth_required():
    """Página que explica por qué no hay conexión con Google y ofrece autorizar de nuevo."""
    problem = yt.get_auth_problem() or {"kind": "auth", "message": "No hay una autorización válida con Google."}
    status = 503 if problem.get("kind") == "network" else 401
    return render_template('autorizar.html', problem=problem), status


def _get_my_channel_title(service):
    """Nombre de tu canal. Se guarda en la base porque no cambia y consultarlo cuesta tiempo y cuota."""
    title = db.get_app_state('my_channel_title')
    if title is None and service:
        title = yt.get_my_channel_info(service)
        if title:
            db.set_app_state('my_channel_title', title)
    return title


# --- Consultas en paralelo -------------------------------------------------

def _build_service_pool(first_service, size=API_WORKERS):
    """Una conexión a YouTube por hilo: las conexiones de la librería de Google no se pueden compartir.

    Se crean acá, en serie: si se crearan dentro de los hilos y el token estuviera vencido,
    varios intentarían renovarlo a la vez.
    """
    pool = queue.Queue()
    pool.put(first_service)
    for _ in range(size - 1):
        extra = yt.get_authenticated_service()
        if not extra:
            break
        pool.put(extra)
    return pool, max(1, pool.qsize())


def _uploads_playlists(service, channels):
    """{channel_id: lista de videos subidos}, usando lo guardado y pidiendo solo lo que falta (de a 50)."""
    ids = [channel['channel_id'] for channel in channels]
    playlists = {c['channel_id']: c['uploads_playlist_id'] for c in channels if c.get('uploads_playlist_id')}
    playlists.update(db.get_uploads_playlist_map([cid for cid in ids if cid not in playlists]))
    missing = [cid for cid in ids if cid not in playlists]
    if missing:
        fetched = yt.get_uploads_playlist_ids(service, missing)
        db.set_uploads_playlist_ids(fetched)
        playlists.update(fetched)
    return playlists


def fetch_recent_videos(service, channels, published_after, max_pages):
    """Videos publicados después de `published_after` en esos canales, consultando en paralelo.

    Devuelve (videos, aviso). El aviso es None si todo salió bien; si algunos canales fallaron,
    se devuelven igual los videos de los demás.
    """
    if not channels:
        return [], None
    try:
        playlists = _uploads_playlists(service, channels)
    except yt.YouTubeApiError as error:
        return [], str(error)

    pool, workers = _build_service_pool(service)

    def fetch(channel):
        worker_service = pool.get()
        try:
            return channel, yt.get_new_videos_for_channel(
                worker_service,
                channel_id=channel['channel_id'],
                channel_title=channel['title'],
                published_after=published_after,
                max_pages=max_pages,
                uploads_playlist_id=playlists.get(channel['channel_id']),
                with_durations=False
            )
        finally:
            pool.put(worker_service)

    # Sin lista de videos subidos, el canal no tiene nada público que mostrar
    targets = [channel for channel in channels if playlists.get(channel['channel_id'])]
    videos, failed = [], []
    with ThreadPoolExecutor(max_workers=workers) as executor:
        for future in as_completed([executor.submit(fetch, channel) for channel in targets]):
            channel, channel_videos = future.result()
            if channel_videos is None:
                failed.append(channel['title'])
            else:
                videos.extend(channel_videos)

    yt.add_durations(service, videos)

    warning = None
    if failed:
        warning = yt.build_user_facing_error_message(
            f"No se pudieron consultar {len(failed)} de {len(targets)} canales en YouTube.",
            error_context='favorite_videos'
        )
    return videos, warning


# --- Páginas ---------------------------------------------------------------

@app.route('/')
def index():
    """Lista de canales con filtros."""
    service = yt.get_authenticated_service()
    if not service:
        return render_auth_required()

    user_channel_title = _get_my_channel_title(service)
    channels = db.get_all_channels()

    if not channels and user_channel_title is not None:
        logging.info("Database is empty. Fetching subscriptions from YouTube API...")
        yt_subscriptions = yt.get_all_subscriptions(service)
        if yt_subscriptions is None:
            logging.error("Failed to fetch subscriptions from YouTube API during initial load.")
            return yt.build_user_facing_error_message(
                "No se pudieron traer tus suscripciones de YouTube. Revisá la cuota o el estado de la API.",
                error_context='subscriptions'
            ), 500
        for sub in yt_subscriptions:
            db.add_or_update_channel(sub['channel_id'], sub['title'], sub['thumbnail_url'])
        channels = db.get_all_channels()

    return render_template(
        'index.html',
        channels=channels,
        unique_tags=db.get_unique_tags(channels),
        tag_colors=db.get_tag_colors(),
        user_channel_title=user_channel_title,
        now_iso=yt.utc_now_iso()
    )


def _safe_next(target):
    """Solo se vuelve a direcciones de esta misma app (evita redirigir a otro sitio)."""
    return target if target and target.startswith('/') and not target.startswith('//') else url_for('index')


@app.route('/autorizar')
def start_authorization():
    """Manda al navegador a Google para dar (o renovar) el permiso. Con ?next= se vuelve a esa página."""
    session['after_auth'] = _safe_next(request.args.get('next'))
    try:
        google_url = yt.start_web_authorization(url_for('oauth_callback', _external=True))
    except FileNotFoundError:
        return render_auth_required()
    return redirect(google_url)


@app.route('/oauth2callback')
def oauth_callback():
    """Google vuelve acá después de que el usuario acepta (o cancela) el permiso."""
    destination = _safe_next(session.pop('after_auth', None))
    if request.args.get('error'):
        message = "Cancelaste la autorización en Google." if request.args['error'] == 'access_denied' \
            else f"Google devolvió un error: {request.args['error']}"
        return redirect(_with_message(destination, error_message=message))

    try:
        yt.finish_web_authorization(request.args.get('state'), request.args.get('code'))
    except Exception as error:  # noqa: BLE001 - se muestra en la página
        logging.exception("Falló la autorización desde la web")
        return redirect(_with_message(destination, error_message=f"No se pudo completar la autorización: {error}"))
    return redirect(destination)


def _with_message(path, **params):
    separator = '&' if '?' in path else '?'
    return path + separator + urllib.parse.urlencode(params)


@app.route('/tags')
def edit_tags():
    """Administración de tags: color, renombrar, fusionar, borrar y respaldo."""
    tag_counts = db.get_tag_usage_counts()
    return render_template(
        'tags.html',
        tags=sorted(tag_counts.items(), key=lambda item: item[0].lower()),
        tag_colors=db.get_tag_colors(),
        message=request.args.get('mensaje'),
        error=request.args.get('error')
    )


@app.route('/ayuda')
def help_page():
    """Instrucciones de uso de la aplicación."""
    return render_template(
        'ayuda.html',
        month_options=ACTIVITY_MONTH_OPTIONS,
        default_months=ACTIVITY_MONTHS_DEFAULT,
        favorites_min_rating=FAVORITES_MIN_RATING,
        favorites_window_days=FAVORITES_WINDOW_DAYS
    )


# --- Depuración ------------------------------------------------------------

def _survey_channel_activity(channel_ids_titles):
    """Consulta YouTube y guarda la fecha del último video de cada canal."""
    checked_at = yt.utc_now_iso()
    service = yt.get_authenticated_service()
    if not service:
        raise yt.YouTubeApiError(AUTH_NEEDED_MESSAGE)

    channel_ids = [cid for cid, _ in channel_ids_titles]
    playlists = yt.get_uploads_playlist_ids(service, channel_ids)
    db.set_uploads_playlist_ids(playlists)

    service_pool, workers = _build_service_pool(service)

    def fetch(channel_id):
        uploads = playlists.get(channel_id)
        if not uploads:
            return channel_id, None
        worker_service = service_pool.get()
        try:
            return channel_id, yt.get_latest_video_date(worker_service, uploads)
        finally:
            service_pool.put(worker_service)

    pending = []

    def flush():
        nonlocal pending
        if pending:
            db.update_channels_activity(pending)
            with _activity_lock:
                _activity_survey["updated"] += len(pending)
            pending = []

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch, cid): cid for cid in channel_ids}
        try:
            for future in as_completed(futures):
                channel_id, last_video_at = future.result()
                pending.append((channel_id, last_video_at, checked_at))
                with _activity_lock:
                    _activity_survey["done"] += 1
                if len(pending) >= 50:
                    flush()
        except yt.YouTubeApiError:
            for future in futures:
                future.cancel()
            flush()
            raise

    flush()
    db.set_last_activity_survey(checked_at)


def _run_activity_survey(channel_ids_titles):
    try:
        _survey_channel_activity(channel_ids_titles)
    except yt.YouTubeApiError as error:
        logging.error(f"Relevamiento de actividad interrumpido: {error}")
        with _activity_lock:
            _activity_survey["error"] = str(error)
    except Exception as error:  # noqa: BLE001 - queremos reportarlo en la UI
        logging.exception("Error inesperado en el relevamiento de actividad")
        with _activity_lock:
            _activity_survey["error"] = f"Error inesperado: {error}"
    finally:
        with _activity_lock:
            _activity_survey["running"] = False
            _activity_survey["finished_at"] = yt.utc_now_iso()


@app.route('/api/depuracion/relevar', methods=['POST'])
def start_activity_survey():
    """Arranca el relevamiento en segundo plano (1 unidad de cuota por canal)."""
    data = request.get_json(silent=True) or {}
    only_missing = bool(data.get('only_missing'))

    with _activity_lock:
        if _activity_survey["running"]:
            return jsonify({"success": False, "message": "Ya hay un relevamiento en curso.", "state": dict(_activity_survey)}), 409

    channels = db.get_channels_activity()
    if only_missing:
        channels = [c for c in channels if not c.get('last_checked_at')]
    targets = [(c['channel_id'], c['title']) for c in channels]

    if not targets:
        return jsonify({"success": True, "message": "No hay canales para relevar.", "state": dict(_activity_survey)})

    with _activity_lock:
        _activity_survey.update({
            "running": True,
            "done": 0,
            "total": len(targets),
            "updated": 0,
            "error": None,
            "started_at": yt.utc_now_iso(),
            "finished_at": None
        })

    threading.Thread(target=_run_activity_survey, args=(targets,), daemon=True).start()
    return jsonify({"success": True, "state": dict(_activity_survey)})


@app.route('/api/depuracion/estado')
def activity_survey_state():
    with _activity_lock:
        state = dict(_activity_survey)
    return jsonify({"success": True, "state": state})


@app.route('/depuracion')
def cleanup_page():
    """Canales sin videos nuevos hace más de N meses, y los archivados."""
    try:
        months = int(request.args.get('meses', ACTIVITY_MONTHS_DEFAULT))
    except (TypeError, ValueError):
        months = ACTIVITY_MONTHS_DEFAULT
    months = max(1, min(months, 60))

    cutoff = yt.utc_iso_hours_ago(months * 30 * 24)
    channels = db.get_channels_activity()

    inactive = [c for c in channels if c.get('last_video_at') and c['last_video_at'] < cutoff]
    never_published = [c for c in channels if c.get('last_checked_at') and not c.get('last_video_at')]
    not_checked = [c for c in channels if not c.get('last_checked_at')]

    with _activity_lock:
        state = dict(_activity_survey)

    return render_template(
        'depuracion.html',
        months=months,
        month_options=ACTIVITY_MONTH_OPTIONS,
        inactive=inactive,
        never_published=never_published,
        archived=db.get_archived_channels(),
        not_checked_count=len(not_checked),
        total_channels=len(channels),
        tag_colors=db.get_tag_colors(),
        unique_tags=db.get_unique_tags(),
        last_survey=db.get_last_activity_survey(),
        can_unsubscribe=yt.can_manage_subscriptions(),
        survey_state=state,
        now_iso=yt.utc_now_iso()
    )


@app.route('/api/canales/<channel_id>/borrar', methods=['POST'])
def delete_archived_channel(channel_id):
    """Borra para siempre un canal archivado (con sus tags y rating)."""
    if db.delete_archived_channel(channel_id):
        return jsonify({"success": True, "channel_id": channel_id})
    return jsonify({"success": False, "message": "El canal no existe o no está archivado."}), 404


@app.route('/taguear')
def tag_pending():
    """Modo de tagueo rápido: recorre de a uno los canales sin tags."""
    pending = db.get_untagged_channels()
    tag_counts = db.get_tag_usage_counts()
    popular_tags = sorted(tag_counts.items(), key=lambda item: (-item[1], item[0].lower()))
    return render_template(
        'taguear.html',
        pending=pending,
        popular_tags=popular_tags,
        tag_colors=db.get_tag_colors()
    )


# --- Videos: favoritos y News ----------------------------------------------

@app.route('/nuevos-favoritos')
def favorites_new_videos():
    """Videos de los últimos días de tus canales favoritos, con marca de visto.

    La página se muestra al instante con lo guardado; los videos nuevos los busca el
    navegador en segundo plano con /api/favoritos/actualizar.
    """
    if not yt.get_authenticated_service():
        return render_auth_required()

    favorites = db.get_favorite_channels(min_rating=FAVORITES_MIN_RATING)
    return render_template(
        'favorites_new.html',
        mode='favorites',
        page_title=f"Nuevos de favoritos ({FAVORITES_MIN_RATING}★ y 5★)",
        videos=db.get_favorite_video_cache(),
        channel_count=len(favorites),
        warning_message=None,
        empty_message=(
            f"No tenés canales con {FAVORITES_MIN_RATING} o 5 estrellas. Calificá tus canales preferidos para verlos acá."
            if not favorites else
            f"No hay videos de los últimos {FAVORITES_WINDOW_DAYS} días."
        ),
        window_days=FAVORITES_WINDOW_DAYS
    )


def update_favorite_videos(force=False):
    """Busca en YouTube los videos nuevos de los favoritos y los agrega a los guardados.

    Devuelve (consultó YouTube, aviso).
    """
    favorites = db.get_favorite_channels(min_rating=FAVORITES_MIN_RATING)
    window_start = yt.utc_iso_hours_ago(FAVORITES_WINDOW_DAYS * 24)
    db.prune_favorite_videos(window_start, [channel['channel_id'] for channel in favorites])

    last_check = db.get_last_favorites_check()
    recent_threshold = yt.utc_iso_hours_ago(FAVORITES_MIN_REFRESH_SECONDS / 3600)
    if not force and last_check and last_check > recent_threshold:
        return False, None

    service = yt.get_authenticated_service()
    if not service:
        return False, AUTH_NEEDED_MESSAGE

    # Solo se piden los videos posteriores a la última consulta: los anteriores ya están guardados
    published_after = max(last_check, window_start) if last_check else window_start
    checked_at = yt.utc_now_iso()
    videos, warning = fetch_recent_videos(service, favorites, published_after, max_pages=3)
    db.add_favorite_videos(videos)
    if warning is None:
        db.set_last_favorites_check(checked_at)
    return True, warning


@app.route('/api/favoritos/actualizar', methods=['POST'])
def refresh_favorite_videos():
    data = request.get_json(silent=True) or {}
    fetched, warning = update_favorite_videos(force=bool(data.get('force')))
    return jsonify({
        "success": warning is None,
        "fetched": fetched,
        "message": warning,
        "videos": db.get_favorite_video_cache(),
        "unseen": db.get_favorite_video_cache_count()
    })


@app.route('/api/videos/visto', methods=['POST'])
def mark_videos_seen():
    data = request.get_json(silent=True) or {}
    video_ids = [vid for vid in data.get('video_ids', []) if isinstance(vid, str)]
    if not video_ids:
        return jsonify({"success": False, "message": "Faltan 'video_ids'."}), 400
    db.mark_videos_seen(video_ids, seen=data.get('seen', True) is not False)
    return jsonify({"success": True, "unseen": db.get_favorite_video_cache_count()})


@app.route('/api/videos/visto-todos', methods=['POST'])
def mark_all_videos_seen():
    db.mark_all_videos_seen()
    return jsonify({"success": True, "unseen": 0})


def fetch_news_videos(force=False):
    """Devuelve (videos, cantidad de canales, aviso) de los canales con el tag NEWS_TAG.

    Solo incluye videos de las últimas NEWS_WINDOW_HOURS horas. El resultado se guarda en memoria
    durante NEWS_CACHE_TTL_SECONDS, salvo que force=True.
    """
    cutoff = yt.utc_iso_hours_ago(NEWS_WINDOW_HOURS)
    news_channels = db.get_channels_by_tag(NEWS_TAG)
    channel_ids = {channel['channel_id'] for channel in news_channels}

    with _news_cache_lock:
        cached_videos = _news_cache["videos"]
        cache_is_fresh = (
            cached_videos is not None
            and time.time() - _news_cache["fetched_at"] < NEWS_CACHE_TTL_SECONDS
            and _news_cache["channel_ids"] == frozenset(channel_ids)
        )
        if not force and cache_is_fresh:
            videos = [
                video for video in cached_videos
                if video.get('channel_id') in channel_ids and (video.get('published_at') or '') > cutoff
            ]
            return videos, len(news_channels), None

    if not news_channels:
        return [], 0, None

    service = yt.get_authenticated_service()
    if not service:
        return [], len(news_channels), AUTH_NEEDED_MESSAGE

    videos, warning = fetch_recent_videos(service, news_channels, cutoff, max_pages=1)
    if warning is None:
        with _news_cache_lock:
            _news_cache["videos"] = videos
            _news_cache["fetched_at"] = time.time()
            _news_cache["channel_ids"] = frozenset(channel_ids)

    return videos, len(news_channels), warning


@app.route('/api/news/count')
def news_count():
    videos, channel_count, warning = fetch_news_videos()
    return jsonify({
        "success": warning is None,
        "count": len(videos),
        "channel_count": channel_count,
        "window_hours": NEWS_WINDOW_HOURS,
        "message": warning
    })


@app.route('/news')
def news_videos():
    videos, channel_count, warning = fetch_news_videos(force=True)
    if channel_count == 0:
        empty_message = f"No hay canales con el tag “{NEWS_TAG}”. Agregá ese tag a tus canales de noticias."
    else:
        empty_message = f"No hay videos nuevos en las últimas {NEWS_WINDOW_HOURS} horas."

    return render_template(
        'favorites_new.html',
        mode='news',
        page_title=f"News (últimas {NEWS_WINDOW_HOURS} h)",
        videos=videos,
        channel_count=channel_count,
        warning_message=warning,
        empty_message=empty_message
    )


# --- Sincronización con YouTube --------------------------------------------

@app.route('/refresh_from_youtube', methods=['POST'])
def refresh_from_youtube():
    """Trae tus suscripciones: agrega las nuevas, actualiza las existentes y ARCHIVA las que ya no tenés."""
    logging.info("Attempting to refresh subscriptions from YouTube API...")
    service = yt.get_authenticated_service()
    if not service:
        return jsonify({"success": False, "message": AUTH_NEEDED_MESSAGE}), 401

    yt_subscriptions = yt.get_all_subscriptions(service)
    if yt_subscriptions is None:
        api_error = yt.get_last_api_error() or {}
        return jsonify({
            "success": False,
            "message": yt.build_user_facing_error_message(
                "No se pudieron traer tus suscripciones de YouTube.",
                error_context='subscriptions'
            ),
            "error_reason": api_error.get('reason'),
            "error_status": api_error.get('status')
        }), 500

    api_ids = {sub['channel_id'] for sub in yt_subscriptions}
    active_ids = db.get_all_channel_ids()
    archived_ids = db.get_archived_channel_ids()

    to_archive = active_ids - api_ids
    new_ids = api_ids - active_ids - archived_ids
    restored_ids = api_ids & archived_ids

    db.archive_channels(to_archive)
    for sub in yt_subscriptions:
        db.add_or_update_channel(sub['channel_id'], sub['title'], sub['thumbnail_url'])

    title = yt.get_my_channel_info(service)
    if title:
        db.set_app_state('my_channel_title', title)

    parts = [f"{len(yt_subscriptions)} suscripciones", f"{len(new_ids)} nuevas"]
    if restored_ids:
        parts.append(f"{len(restored_ids)} recuperadas del archivo")
    if to_archive:
        parts.append(f"{len(to_archive)} archivadas porque ya no estás suscripto")
    logging.info(f"Refresh complete: {', '.join(parts)}")

    return jsonify({
        "success": True,
        "message": "Actualizado: " + ", ".join(parts) + ".",
        "new_channel_ids": sorted(new_ids | restored_ids),
        "archived_count": len(to_archive)
    })


# --- API de canales y tags -------------------------------------------------

def _tags_payload():
    return {"unique_tags": db.get_unique_tags(), "tag_colors": db.get_tag_colors()}


@app.route('/api/tags/<channel_id>', methods=['POST'])
def update_tags(channel_id):
    data = request.get_json(silent=True)
    if not data or 'tags' not in data:
        return jsonify({"success": False, "message": "Falta 'tags' en el pedido."}), 400

    tags_value = data['tags']
    tags_list = tags_value if isinstance(tags_value, list) else str(tags_value).split(',')
    if not db.update_channel_tags(channel_id, [str(tag) for tag in tags_list]):
        return jsonify({"success": False, "message": "No se pudieron guardar los tags."}), 500

    channel = db.get_channel(channel_id)
    return jsonify({
        "success": True,
        "channel_id": channel_id,
        "tags": channel.get('tags', []) if channel else [],
        **_tags_payload()
    })


@app.route('/api/tags/renombrar', methods=['POST'])
def rename_tag():
    """Renombra un tag en todos los canales. Si el nombre nuevo ya existe, los fusiona."""
    data = request.get_json(silent=True) or {}
    old_tag = str(data.get('old', '')).strip()
    new_tag = str(data.get('new', '')).strip()
    if not old_tag or not new_tag:
        return jsonify({"success": False, "message": "Faltan el nombre actual y el nuevo."}), 400
    if ',' in new_tag:
        return jsonify({"success": False, "message": "El nombre de un tag no puede tener comas."}), 400

    merged = new_tag in db.get_tag_usage_counts() and new_tag != old_tag
    changed = db.rename_tag(old_tag, new_tag)
    if changed is None:
        return jsonify({"success": False, "message": "No se pudo renombrar el tag."}), 500
    return jsonify({"success": True, "changed": changed, "merged": merged, "tag": new_tag, **_tags_payload()})


@app.route('/api/tags/borrar', methods=['POST'])
def delete_tag():
    """Saca un tag de todos los canales."""
    data = request.get_json(silent=True) or {}
    tag = str(data.get('tag', '')).strip()
    if not tag:
        return jsonify({"success": False, "message": "Falta el tag a borrar."}), 400
    changed = db.delete_tag(tag)
    if changed is None:
        return jsonify({"success": False, "message": "No se pudo borrar el tag."}), 500
    return jsonify({"success": True, "changed": changed, **_tags_payload()})


@app.route('/api/tags/color/<tag_name>', methods=['POST'])
def update_tag_color(tag_name):
    data = request.get_json(silent=True)
    if not data or 'color' not in data:
        return jsonify({"success": False, "message": "Falta 'color' en el pedido."}), 400

    color = str(data['color'])
    if not (color.startswith('#') and len(color) in (4, 7)):
        return jsonify({"success": False, "message": "Color inválido (se espera #rrggbb o #rgb)."}), 400

    decoded_tag_name = urllib.parse.unquote(tag_name)
    if not db.set_tag_color(decoded_tag_name, color):
        return jsonify({"success": False, "message": "No se pudo guardar el color."}), 500
    return jsonify({
        "success": True,
        "tag": decoded_tag_name,
        "color": color,
        "all_colors": db.get_tag_colors()
    })


@app.route('/api/rating/<channel_id>', methods=['POST'])
def update_rating(channel_id):
    data = request.get_json(silent=True)
    if not data or 'rating' not in data:
        return jsonify({"success": False, "message": "Falta 'rating' en el pedido."}), 400

    try:
        rating_value = data['rating']
        if rating_value is not None:
            rating_value = int(rating_value)
            if not 1 <= rating_value <= 5:
                raise ValueError("Rating must be between 1 and 5.")
    except (ValueError, TypeError):
        return jsonify({"success": False, "message": "Rating inválido: tiene que ser un entero de 1 a 5, o null."}), 400

    if not db.update_channel_rating(channel_id, rating_value):
        return jsonify({"success": False, "message": "No se pudo guardar el rating."}), 500
    return jsonify({"success": True, "channel_id": channel_id, "rating": rating_value})


@app.route('/api/notas/<channel_id>', methods=['POST'])
def update_note(channel_id):
    data = request.get_json(silent=True) or {}
    note = str(data.get('nota') or '')[:2000]
    if not db.set_channel_note(channel_id, note):
        return jsonify({"success": False, "message": "No se encontró el canal."}), 404
    return jsonify({"success": True, "channel_id": channel_id, "nota": note.strip()})


# --- Sugerencias de tags ---------------------------------------------------

@app.route('/api/canales/descripciones', methods=['POST'])
def fetch_channel_descriptions():
    """Lee de YouTube la descripción de los canales que todavía no la tienen (1 unidad cada 50 canales)."""
    missing = db.get_channel_ids_missing_about()
    if not missing:
        return jsonify({"success": True, "fetched": 0})
    service = yt.get_authenticated_service()
    if not service:
        return jsonify({"success": False, "message": AUTH_NEEDED_MESSAGE}), 401
    try:
        about = yt.get_channels_about(service, missing)
    except yt.YouTubeApiError as error:
        return jsonify({"success": False, "message": str(error)}), 502
    db.set_channels_about(about)
    db.mark_about_fetched(set(missing) - set(about))
    return jsonify({"success": True, "fetched": len(about)})


@app.route('/api/sugerencias')
def tag_suggestions():
    """Tags sugeridos para los canales sin tags, con un extracto de la descripción de cada uno."""
    channels = db.get_channels_for_suggestions()
    proposals = suggestions.suggest_tags(channels)
    about = {
        channel['channel_id']: (channel.get('about_text') or '').strip()[:400]
        for channel in channels if not channel.get('tags')
    }
    return jsonify({"success": True, "suggestions": proposals, "about": about})


# --- Videos por tag --------------------------------------------------------

TAG_VIDEO_DAY_OPTIONS = [2, 7, 30]
TAG_VIDEOS_CACHE_TTL_SECONDS = 5 * 60
_tag_videos_cache = {}
_tag_videos_lock = threading.Lock()


def _channels_with_any_tag(tags):
    wanted = set(tags)
    return [channel for channel in db.get_all_channels() if wanted & set(channel.get('tags', []))]


@app.route('/videos')
def tag_videos_page():
    """Videos recientes de los canales con los tags elegidos. Los busca el navegador con /api/videos."""
    tag_counts = db.get_tag_usage_counts()
    selected = [tag for tag in request.args.get('tags', '').split(',') if tag in tag_counts]
    try:
        days = int(request.args.get('dias', 7))
    except ValueError:
        days = 7
    if days not in TAG_VIDEO_DAY_OPTIONS:
        days = 7
    return render_template(
        'favorites_new.html',
        mode='tags',
        page_title='Videos por tag',
        videos=[],
        channel_count=len(_channels_with_any_tag(selected)) if selected else 0,
        warning_message=None,
        empty_message='Elegí uno o más tags para ver los videos recientes de esos canales.',
        tags=sorted(tag_counts.items(), key=lambda item: item[0].lower()),
        tag_colors=db.get_tag_colors(),
        selected_tags=selected,
        days=days,
        day_options=TAG_VIDEO_DAY_OPTIONS
    )


@app.route('/api/videos')
def tag_videos_api():
    tags = sorted({tag for tag in request.args.get('tags', '').split(',') if tag})
    try:
        days = int(request.args.get('dias', 7))
    except ValueError:
        days = 7
    if not tags or days not in TAG_VIDEO_DAY_OPTIONS:
        return jsonify({"success": False, "message": "Elegí al menos un tag y un período válido."}), 400

    channels = _channels_with_any_tag(tags)
    key = (tuple(tags), days)
    with _tag_videos_lock:
        cached = _tag_videos_cache.get(key)
        if cached and time.time() - cached[0] < TAG_VIDEOS_CACHE_TTL_SECONDS:
            return jsonify({"success": True, "videos": cached[1], "channel_count": len(channels), "cached": True})

    service = yt.get_authenticated_service()
    if not service:
        return jsonify({"success": False, "message": AUTH_NEEDED_MESSAGE}), 401
    cutoff = yt.utc_iso_hours_ago(days * 24)
    videos, warning = fetch_recent_videos(service, channels, cutoff, max_pages=1 if days <= 7 else 2)
    if warning is None:
        with _tag_videos_lock:
            _tag_videos_cache[key] = (time.time(), videos)
    return jsonify({
        "success": warning is None,
        "message": warning,
        "videos": videos,
        "channel_count": len(channels)
    })


# --- Estadísticas ----------------------------------------------------------

ACTIVITY_BUCKETS = [
    ("Último mes", 30),
    ("1 a 6 meses", 182),
    ("6 a 12 meses", 365),
    ("1 a 2 años", 730),
    ("Más de 2 años", None),
]


def build_stats():
    data = db.get_stats_data()
    channels = data["channels"]
    now = datetime.now(timezone.utc)

    def days_since(iso):
        return (now - datetime.fromisoformat(iso.replace('Z', '+00:00'))).total_seconds() / 86400

    tag_counts = {}
    for channel in channels:
        for tag in channel['tags']:
            tag_counts[tag] = tag_counts.get(tag, 0) + 1

    ratings = [(f"{value}★", sum(1 for c in channels if c['rating'] == value)) for value in range(5, 0, -1)]
    ratings.append(("Sin calificar", sum(1 for c in channels if not c['rating'])))

    activity = [[label, 0] for label, _ in ACTIVITY_BUCKETS]
    never, unchecked = 0, 0
    for channel in channels:
        if not channel['last_checked_at']:
            unchecked += 1
        elif not channel['last_video_at']:
            never += 1
        else:
            age = days_since(channel['last_video_at'])
            for position, (_, limit) in enumerate(ACTIVITY_BUCKETS):
                if limit is None or age < limit:
                    activity[position][1] += 1
                    break
    activity.append(["Sin videos públicos", never])

    videos = data["videos"]
    weekly = [[f"Hace {w} semana{'s' if w != 1 else ''}" if w else "Esta semana", 0] for w in range(5)]
    by_channel = {}
    for video in videos:
        weeks_ago = int(days_since(video['published_at']) // 7)
        if 0 <= weeks_ago < len(weekly):
            weekly[weeks_ago][1] += 1
        by_channel[video['channel_title']] = by_channel.get(video['channel_title'], 0) + 1
    hours = sum(video['duration_seconds'] or 0 for video in videos) / 3600
    durations_known = [v['duration_seconds'] for v in videos if v['duration_seconds']]

    return {
        "totals": {
            "active": len(channels),
            "archived": data["archived"],
            "tagged": sum(1 for c in channels if c['tags']),
            "rated": sum(1 for c in channels if c['rating']),
            "favorites": sum(1 for c in channels if (c['rating'] or 0) >= FAVORITES_MIN_RATING),
            "tags": len(tag_counts),
        },
        "tags": sorted(tag_counts.items(), key=lambda item: (-item[1], item[0].lower())),
        "ratings": ratings,
        "activity": activity,
        "activity_unchecked": unchecked,
        "videos": {
            "total": len(videos),
            "seen": sum(1 for v in videos if v['seen']),
            "hours": round(hours, 1),
            "short": sum(1 for d in durations_known if d < 180),
            "long": sum(1 for d in durations_known if d > 1200),
            "weekly": list(reversed(weekly)),
            "top_channels": sorted(by_channel.items(), key=lambda item: -item[1])[:10],
        },
    }


@app.route('/estadisticas')
def stats_page():
    return render_template('estadisticas.html', stats=build_stats(), tag_colors=db.get_tag_colors(),
                           window_days=FAVORITES_WINDOW_DAYS, last_survey=db.get_last_activity_survey())


# --- Desuscribirse ---------------------------------------------------------

@app.route('/api/desuscribir/<channel_id>', methods=['POST'])
def unsubscribe_channel(channel_id):
    """Te desuscribe del canal en YouTube y lo archiva (con sus tags y estrellas)."""
    reauthorize = url_for('start_authorization', next=url_for('cleanup_page'))
    if not yt.can_manage_subscriptions():
        return jsonify({
            "success": False,
            "needs_permission": True,
            "authorize_url": reauthorize,
            "message": "Para desuscribirte desde la app hay que darle un permiso nuevo en Google."
        }), 403
    service = yt.get_authenticated_service()
    if not service:
        return jsonify({"success": False, "message": AUTH_NEEDED_MESSAGE}), 401
    try:
        yt.unsubscribe(service, channel_id)
        message = "Te desuscribiste. El canal quedó archivado con sus tags y estrellas."
    except yt.NotSubscribedError:
        message = "Ya no estabas suscripto a este canal en YouTube. Quedó archivado."
    except yt.PermissionNeededError:
        return jsonify({
            "success": False,
            "needs_permission": True,
            "authorize_url": reauthorize,
            "message": "Google no aceptó el permiso guardado. Volvé a autorizar la app."
        }), 403
    except yt.YouTubeApiError as error:
        return jsonify({"success": False, "message": str(error)}), 502
    db.archive_channels([channel_id])
    return jsonify({"success": True, "message": message})


# --- Respaldo --------------------------------------------------------------

@app.route('/respaldo/exportar')
def export_backup():
    """Descarga un archivo JSON con tus tags, ratings y colores."""
    data = db.export_data()
    filename = f"ytt-respaldo-{datetime.now().strftime('%Y-%m-%d')}.json"
    return Response(
        json.dumps(data, ensure_ascii=False, indent=2),
        mimetype='application/json',
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )


@app.route('/respaldo/importar', methods=['POST'])
def import_backup():
    """Restaura tags, ratings y colores desde un archivo exportado."""
    uploaded = request.files.get('archivo')
    if not uploaded or not uploaded.filename:
        return redirect(url_for('edit_tags', error="Elegí un archivo de respaldo para importar."))
    try:
        data = json.load(uploaded.stream)
        result = db.import_data(data)
    except (ValueError, UnicodeDecodeError) as error:
        message = str(error) if isinstance(error, ValueError) and not isinstance(error, json.JSONDecodeError) \
            else "El archivo no es un JSON válido."
        return redirect(url_for('edit_tags', error=message))

    message = f"Respaldo importado: {result['updated']} canales actualizados"
    if result['not_found']:
        message += f", {result['not_found']} que ya no están en tu lista"
    message += f" y {result['colors']} colores."
    return redirect(url_for('edit_tags', mensaje=message))


if __name__ == '__main__':
    db.init_db()
    app.run(debug=True, port=5000)
