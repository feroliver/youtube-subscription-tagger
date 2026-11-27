import logging
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from flask import Flask, render_template, request, jsonify, redirect, url_for
import database as db
import youtube_api as yt
import os
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import urllib.parse
from version import __version__, __release_date__

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

ACTIVITY_MONTHS_DEFAULT = 6
ACTIVITY_WORKERS = 6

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

NEWS_TAG = 'news'
NEWS_WINDOW_HOURS = 48
NEWS_CACHE_TTL_SECONDS = 5 * 60

# Cache en memoria de los videos de canales "news", para no gastar cuota en cada recarga
_news_cache = {"fetched_at": 0.0, "videos": None, "channel_ids": frozenset()}
_news_cache_lock = threading.Lock()

app = Flask(__name__)
app.secret_key = os.environ.get('FLASK_SECRET_KEY', 'dev-secret-key-replace-in-prod')


@app.context_processor
def inject_version():
    return {"version": __version__, "release_date": __release_date__}


AUTH_NEEDED_MESSAGE = "Hay que autorizar la app con Google. Recargá la página principal y apretá «Autorizar con Google»."


def render_auth_required():
    """Página que explica por qué no hay conexión con Google y ofrece autorizar de nuevo."""
    problem = yt.get_auth_problem() or {"kind": "auth", "message": "No hay una autorización válida con Google."}
    status = 503 if problem.get("kind") == "network" else 401
    return render_template(
        'autorizar.html',
        problem=problem,
        callback_error=request.args.get('error_message')
    ), status


def group_videos_by_channel(videos):
    grouped = OrderedDict()
    for video in videos:
        channel_title = video.get('channel_title', 'Sin canal')
        grouped.setdefault(channel_title, []).append(video)
    return grouped




@app.route('/')
def index():
    """Main page: Displays channels and filters."""
    service = yt.get_authenticated_service()
    if not service:
        return render_auth_required()

    user_channel_title = yt.get_my_channel_info(service)

    channels = db.get_all_channels()
    unique_tags = db.get_unique_tags(channels)
    tag_colors = db.get_tag_colors()
    favorites_new_count = db.get_favorite_video_cache_count()
    untagged_count = sum(1 for channel in channels if not channel.get('tags'))

    if not channels and service and user_channel_title is not None:
        logging.info("Database is empty. Fetching subscriptions from YouTube API...")
        yt_subscriptions = yt.get_all_subscriptions(service)
        if yt_subscriptions:
            logging.info(f"Adding {len(yt_subscriptions)} channels to the database.")
            for sub in yt_subscriptions:
                db.add_or_update_channel(
                    sub['channel_id'],
                    sub['title'],
                    sub['thumbnail_url']
                )
            channels = db.get_all_channels()
            unique_tags = db.get_unique_tags(channels)
            untagged_count = sum(1 for channel in channels if not channel.get('tags'))
        elif yt_subscriptions is None:
            logging.error("Failed to fetch subscriptions from YouTube API during initial load.")
            return yt.build_user_facing_error_message(
                "Error fetching subscriptions from YouTube. Please check API status or quotas.",
                error_context='subscriptions'
            ), 500
        else:
            logging.warning("Fetched no subscriptions from YouTube API during initial load.")

    return render_template(
        'index.html',
        channels=channels,
        unique_tags=unique_tags,
        tag_colors=tag_colors,
        DEFAULT_TAG_COLOR=db.DEFAULT_TAG_COLOR,
        user_channel_title=user_channel_title,
        favorites_new_count=favorites_new_count,
        untagged_count=untagged_count
    )


@app.route('/autorizar')
def start_authorization():
    """Manda al navegador a Google para dar (o renovar) el permiso de lectura."""
    try:
        google_url = yt.start_web_authorization(url_for('oauth_callback', _external=True))
    except FileNotFoundError:
        return render_auth_required()
    return redirect(google_url)


@app.route('/oauth2callback')
def oauth_callback():
    """Google vuelve acá después de que el usuario acepta (o cancela) el permiso."""
    if request.args.get('error'):
        message = "Cancelaste la autorización en Google." if request.args['error'] == 'access_denied' \
            else f"Google devolvió un error: {request.args['error']}"
        return redirect(url_for('index', error_message=message))

    try:
        yt.finish_web_authorization(request.args.get('state'), request.args.get('code'))
    except Exception as error:  # noqa: BLE001 - se muestra en la página
        logging.exception("Falló la autorización desde la web")
        return redirect(url_for('index', error_message=f"No se pudo completar la autorización: {error}"))
    return redirect(url_for('index'))


@app.route('/tags')
def edit_tags():
    """Dedicated page for editing tag colors."""
    unique_tags = db.get_unique_tags()
    tag_colors = db.get_tag_colors()
    return render_template(
        'tags.html',
        unique_tags=unique_tags,
        tag_colors=tag_colors,
        DEFAULT_TAG_COLOR=db.DEFAULT_TAG_COLOR
    )


@app.route('/ayuda')
def help_page():
    """Instrucciones de uso de la aplicación."""
    return render_template(
        'ayuda.html',
        news_tag=NEWS_TAG,
        news_window_hours=NEWS_WINDOW_HOURS,
        month_options=[3, 6, 12, 24],
        default_months=ACTIVITY_MONTHS_DEFAULT
    )


def _survey_channel_activity(channel_ids_titles):
    """Consulta YouTube y guarda la fecha del último video de cada canal."""
    checked_at = yt.utc_now_iso()
    service = yt.get_authenticated_service()
    if not service:
        raise yt.YouTubeApiError(AUTH_NEEDED_MESSAGE)

    playlists = yt.get_uploads_playlist_ids(service, [cid for cid, _ in channel_ids_titles])

    # Las conexiones se crean acá, en serie: si se crearan dentro de los hilos y el
    # token estuviera vencido, varios intentarían renovarlo (o pedir autorización) a la vez.
    service_pool = queue.Queue()
    service_pool.put(service)
    for _ in range(ACTIVITY_WORKERS - 1):
        extra = yt.get_authenticated_service()
        if not extra:
            break
        service_pool.put(extra)
    workers = max(1, service_pool.qsize())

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
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch, cid): cid for cid, _ in channel_ids_titles}
        try:
            for future in as_completed(futures):
                channel_id, last_video_at = future.result()
                pending.append((channel_id, last_video_at, checked_at))
                with _activity_lock:
                    _activity_survey["done"] += 1
                if len(pending) >= 50:
                    db.update_channels_activity(pending)
                    with _activity_lock:
                        _activity_survey["updated"] += len(pending)
                    pending = []
        except yt.YouTubeApiError:
            for future in futures:
                future.cancel()
            if pending:
                db.update_channels_activity(pending)
                with _activity_lock:
                    _activity_survey["updated"] += len(pending)
            raise

    if pending:
        db.update_channels_activity(pending)
        with _activity_lock:
            _activity_survey["updated"] += len(pending)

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
    """Lista los canales sin videos nuevos hace más de N meses."""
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
        month_options=[3, 6, 12, 24],
        inactive=inactive,
        never_published=never_published,
        not_checked_count=len(not_checked),
        total_channels=len(channels),
        tag_colors=db.get_tag_colors(),
        unique_tags=db.get_unique_tags(),
        DEFAULT_TAG_COLOR=db.DEFAULT_TAG_COLOR,
        last_survey=db.get_last_activity_survey(),
        survey_state=state,
        now_iso=yt.utc_now_iso()
    )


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
        tag_colors=db.get_tag_colors(),
        DEFAULT_TAG_COLOR=db.DEFAULT_TAG_COLOR
    )


@app.route('/nuevos-favoritos')
def favorites_new_videos():
    view_mode = request.args.get('view', 'channel')
    valid_view_modes = {'channel', 'date_desc', 'date_asc', 'last_7_days', 'last_30_days'}
    if view_mode not in valid_view_modes:
        view_mode = 'channel'

    service = yt.get_authenticated_service()
    if not service:
        return render_auth_required()

    favorite_channels = db.get_favorite_channels(min_rating=4)
    last_check = db.get_last_favorites_check()

    if not favorite_channels:
        return render_template(
            'favorites_new.html',
            videos_by_channel=OrderedDict(),
            total_new_videos=0,
            total_channels=0,
            warning_message=None,
            last_check=last_check,
            used_cache=False,
            view_mode=view_mode
        )

    fetched_videos = []
    warning_message = None
    used_cache = False

    for channel in favorite_channels:
        channel_videos = yt.get_new_videos_for_channel(
            service,
            channel_id=channel['channel_id'],
            channel_title=channel['title'],
            published_after=last_check,
            max_pages=3
        )
        if channel_videos is None:
            warning_message = yt.build_user_facing_error_message(
                "No se pudieron actualizar los videos en vivo de YouTube. "
                "Mostrando el último resultado cacheado.",
                error_context='favorite_videos'
            )
            used_cache = True
            break
        fetched_videos.extend(channel_videos)

    if used_cache:
        videos = db.get_favorite_video_cache()
    else:
        videos = sorted(
            fetched_videos,
            key=lambda video: (video.get('channel_title', '').lower(), video.get('published_at', '')),
            reverse=False
        )
        db.replace_favorite_video_cache(videos)
        db.set_last_favorites_check(yt.utc_now_iso())

    videos_by_channel = group_videos_by_channel(videos)
    total_channels = len(videos_by_channel)
    total_new_videos = len(videos)

    return render_template(
        'favorites_new.html',
        videos_by_channel=videos_by_channel,
        total_new_videos=total_new_videos,
        total_channels=total_channels,
        warning_message=warning_message,
        last_check=last_check,
        used_cache=used_cache,
        view_mode=view_mode
    )


def fetch_news_videos(force=False):
    """Returns (videos, channel_count, warning_message) for channels tagged NEWS_TAG.

    Only videos published in the last NEWS_WINDOW_HOURS hours are included.
    Results are cached in memory for NEWS_CACHE_TTL_SECONDS unless force=True.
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

    videos = []
    for channel in news_channels:
        channel_videos = yt.get_new_videos_for_channel(
            service,
            channel_id=channel['channel_id'],
            channel_title=channel['title'],
            published_after=cutoff,
            max_pages=1
        )
        if channel_videos is None:
            warning = yt.build_user_facing_error_message(
                "No se pudieron consultar los videos de YouTube.",
                error_context='favorite_videos'
            )
            return videos, len(news_channels), warning
        videos.extend(channel_videos)

    with _news_cache_lock:
        _news_cache["videos"] = videos
        _news_cache["fetched_at"] = time.time()
        _news_cache["channel_ids"] = frozenset(channel_ids)

    return videos, len(news_channels), None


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
    # Canal alfabético y, dentro de cada canal, el video más reciente primero
    videos = sorted(videos, key=lambda video: video.get('published_at') or '', reverse=True)
    videos = sorted(videos, key=lambda video: (video.get('channel_title') or '').lower())
    videos_by_channel = group_videos_by_channel(videos)

    if channel_count == 0:
        empty_message = f"No hay canales con el tag “{NEWS_TAG}”. Agregá ese tag a tus canales de noticias."
    else:
        empty_message = f"No hay videos nuevos en las últimas {NEWS_WINDOW_HOURS} horas."

    return render_template(
        'favorites_new.html',
        page_title=f"News (últimas {NEWS_WINDOW_HOURS} h)",
        tab_title='News',
        videos_by_channel=videos_by_channel,
        total_new_videos=len(videos),
        total_channels=len(videos_by_channel),
        warning_message=warning,
        last_check=None,
        used_cache=False,
        view_mode='channel',
        show_day_filters=False,
        empty_message=empty_message
    )


@app.route('/refresh_from_youtube', methods=['POST'])
def refresh_from_youtube():
    """Fetches latest subscriptions, adds new ones, updates existing, and REMOVES unsubscribed."""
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
                "Failed to fetch subscriptions from YouTube API.",
                error_context='subscriptions'
            ),
            "error_reason": api_error.get('reason'),
            "error_status": api_error.get('status')
        }), 500

    logging.info(f"Fetched {len(yt_subscriptions)} channels from YouTube. Comparing with database...")
    api_channel_ids = {sub['channel_id'] for sub in yt_subscriptions}
    db_channel_ids = db.get_all_channel_ids()

    ids_to_delete = db_channel_ids - api_channel_ids
    new_channel_ids = list(api_channel_ids - db_channel_ids)
    if ids_to_delete:
        logging.info(f"Found {len(ids_to_delete)} channels to remove from local DB.")
        deleted_count = 0
        for channel_id in ids_to_delete:
            if db.delete_channel(channel_id):
                deleted_count += 1
        logging.info(f"Successfully removed {deleted_count} channels.")
    else:
        logging.info("No channels found to remove from local DB.")

    added_updated_count = 0
    logging.info("Adding new subscriptions and updating existing ones...")
    for sub in yt_subscriptions:
        db.add_or_update_channel(
            sub['channel_id'],
            sub['title'],
            sub['thumbnail_url']
        )
        added_updated_count += 1
    logging.info(f"Processed {added_updated_count} channels for add/update.")

    logging.info("Database update complete after refresh.")

    updated_channels = db.get_all_channels()
    updated_tags = db.get_unique_tags(updated_channels)
    updated_colors = db.get_tag_colors()
    return jsonify({
        "success": True,
        "message": f"Refresh complete. Found {len(yt_subscriptions)} subs. New {len(new_channel_ids)}. Removed {len(ids_to_delete)}. Processed {added_updated_count}.",
        "channels": updated_channels,
        "unique_tags": updated_tags,
        "tag_colors": updated_colors,
        "new_channel_ids": new_channel_ids
    })


@app.route('/api/tags/<channel_id>', methods=['POST'])
def update_tags(channel_id):
    data = request.get_json()
    if not data or 'tags' not in data:
        return jsonify({"success": False, "message": "Missing 'tags' in request data."}), 400

    tags_string = data['tags']
    tags_list = [tag.strip() for tag in tags_string.split(',') if tag.strip()]
    success = db.update_channel_tags(channel_id, tags_list)

    if success:
        updated_channel_data = db.get_channel(channel_id)
        current_tags = updated_channel_data.get('tags', []) if updated_channel_data else []
        unique_tags = db.get_unique_tags()
        tag_colors = db.get_tag_colors()
        return jsonify({
            "success": True,
            "channel_id": channel_id,
            "tags": current_tags,
            "unique_tags": unique_tags,
            "tag_colors": tag_colors
        })

    return jsonify({"success": False, "message": "Failed to update tags in database."}), 500


@app.route('/api/tags/color/<tag_name>', methods=['POST'])
def update_tag_color(tag_name):
    data = request.get_json()
    if not data or 'color' not in data:
        return jsonify({"success": False, "message": "Missing 'color' in request data."}), 400

    color = data['color']
    if not (color.startswith('#') and (len(color) == 7 or len(color) == 4)):
        return jsonify({"success": False, "message": "Invalid color format (expecting #rrggbb or #rgb)."}), 400

    decoded_tag_name = urllib.parse.unquote(tag_name)
    success = db.set_tag_color(decoded_tag_name, color)

    if success:
        updated_colors = db.get_tag_colors()
        return jsonify({
            "success": True,
            "tag": decoded_tag_name,
            "color": color,
            "all_colors": updated_colors
        })

    return jsonify({"success": False, "message": "Failed to update tag color in database."}), 500


@app.route('/api/rating/<channel_id>', methods=['POST'])
def update_rating(channel_id):
    data = request.get_json()
    if not data or 'rating' not in data:
        return jsonify({"success": False, "message": "Missing 'rating' in request data."}), 400

    try:
        rating_value = data['rating']
        if rating_value is not None:
            rating_value = int(rating_value)
            if not 1 <= rating_value <= 5:
                raise ValueError("Rating must be between 1 and 5.")
    except (ValueError, TypeError):
        return jsonify({"success": False, "message": "Invalid rating value. Must be an integer between 1 and 5, or null."}), 400

    success = db.update_channel_rating(channel_id, rating_value)

    if success:
        return jsonify({
            "success": True,
            "channel_id": channel_id,
            "rating": rating_value
        })

    return jsonify({"success": False, "message": "Failed to update rating in database."}), 500


if __name__ == '__main__':
    db.init_db()
    app.run(debug=True, port=5000)
