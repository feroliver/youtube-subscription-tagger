import os
import logging
import pickle
import re
import json
import threading
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import Flow, InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

READ_SCOPE = 'https://www.googleapis.com/auth/youtube.readonly'
# Permiso para administrar la cuenta: hace falta para desuscribirse desde la app.
# Incluye la lectura, así que es el único que se pide al autorizar.
MANAGE_SCOPE = 'https://www.googleapis.com/auth/youtube'
SCOPES = [MANAGE_SCOPE]

# Google puede devolver más permisos que los pedidos (por ejemplo, el de solo lectura que ya
# se había dado antes). Sin esto, la librería lo toma como error al terminar la autorización.
os.environ.setdefault('OAUTHLIB_RELAX_TOKEN_SCOPE', '1')
API_SERVICE_NAME = 'youtube'
API_VERSION = 'v3'
CLIENT_SECRETS_FILE = 'client_secrets.json'
TOKEN_PICKLE_FILE = 'token.pickle'

_last_api_error = None

# Por qué no hay credenciales válidas: {"kind": "auth" | "network" | "config", "message": str}
_auth_problem = None

# Autorizaciones iniciadas desde la web, a la espera de que Google vuelva al callback.
# Se guarda el objeto Flow completo porque tiene el code_verifier (PKCE) del pedido.
_pending_web_flows = {}


def _set_last_api_error(status=None, reason=None, message=None, context=None):
    global _last_api_error
    _last_api_error = {
        "status": status,
        "reason": reason,
        "message": message,
        "context": context
    }


def clear_last_api_error():
    global _last_api_error
    _last_api_error = None


def get_last_api_error():
    return _last_api_error


def _extract_http_error_details(error):
    status = getattr(getattr(error, 'resp', None), 'status', None)
    reason = None
    message = str(error)

    content = getattr(error, 'content', None)
    if content:
        try:
            if isinstance(content, bytes):
                content = content.decode('utf-8', errors='ignore')
            parsed = json.loads(content)
            api_error = parsed.get('error', {})
            message = api_error.get('message') or message
            errors = api_error.get('errors', [])
            if errors:
                reason = errors[0].get('reason')
        except (json.JSONDecodeError, TypeError, ValueError):
            pass

    return status, reason, message


def _next_quota_reset_hint():
    """Returns a human-friendly hint for YouTube daily quota reset time."""
    try:
        pt_tz = ZoneInfo("America/Los_Angeles")
    except Exception:
        return "Google suele restablecer la cuota cada día cerca de las 00:00 PT."

    now_pt = datetime.now(pt_tz)
    next_midnight_pt = (now_pt + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    next_midnight_utc = next_midnight_pt.astimezone(timezone.utc)

    pt_text = next_midnight_pt.strftime("%Y-%m-%d %H:%M %Z")
    utc_text = next_midnight_utc.strftime("%Y-%m-%d %H:%M UTC")
    return f"Próximo reset estimado: {pt_text} ({utc_text})."

def build_user_facing_error_message(default_message, error_context=None):
    details = get_last_api_error()
    if not details:
        return default_message

    if details.get('reason') == 'quotaExceeded':
        return (
            "Se superó la cuota diaria de la YouTube Data API para este proyecto. "
            f"{_next_quota_reset_hint()} "
            "Probá de nuevo más tarde o usá otra API key/proyecto con cuota disponible."
        )

    if error_context and details.get('context') and error_context != details.get('context'):
        return default_message

    return details.get('message') or default_message


def get_auth_problem():
    """Motivo de la última falla al obtener credenciales, o None si no hubo."""
    return _auth_problem


def _set_auth_problem(kind, message):
    global _auth_problem
    _auth_problem = {"kind": kind, "message": message}


_token_file_lock = threading.Lock()


def _save_credentials(credentials):
    """Guarda las credenciales en token.pickle sin dejar nunca un archivo a medio escribir."""
    temp_file = f"{TOKEN_PICKLE_FILE}.tmp"
    try:
        with _token_file_lock:
            with open(temp_file, 'wb') as token:
                pickle.dump(credentials, token)
            os.replace(temp_file, TOKEN_PICKLE_FILE)
        logging.info(f"Credentials saved to {TOKEN_PICKLE_FILE}")
    except Exception as e:
        logging.error(f"Error saving token file: {e}")


def can_manage_subscriptions():
    """True si el permiso guardado permite administrar suscripciones (desuscribirse).

    Los tokens autorizados antes de la 0.4.0 solo tienen permiso de lectura: la app sigue
    funcionando con ellos, pero para desuscribirse hay que volver a autorizar.
    """
    if not os.path.exists(TOKEN_PICKLE_FILE):
        return False
    try:
        with open(TOKEN_PICKLE_FILE, 'rb') as token:
            credentials = pickle.load(token)
    except Exception:
        return False
    granted = getattr(credentials, 'granted_scopes', None) or getattr(credentials, 'scopes', None) or []
    return MANAGE_SCOPE in granted


def get_authenticated_service(interactive=False):
    """Returns a YouTube API service object, or None if there are no valid credentials.

    With interactive=False (the web app) it never opens a browser: it records the
    reason in get_auth_problem() so the page can offer the "Autorizar con Google" button.
    interactive=True keeps the old desktop flow, for use from a terminal.
    """
    global _auth_problem
    credentials = None
    if os.path.exists(TOKEN_PICKLE_FILE):
        try:
            with open(TOKEN_PICKLE_FILE, 'rb') as token:
                credentials = pickle.load(token)
        except Exception as e:
            logging.error(f"Error loading token file: {e}, attempting re-authentication.")
            credentials = None

    missing_reason = "Todavía no autorizaste la app con tu cuenta de Google."
    if not credentials or not credentials.valid:
        if credentials and credentials.expired and credentials.refresh_token:
            try:
                credentials.refresh(Request())
                logging.info("Credentials refreshed successfully.")
                # Sin guardarlo, cada pedido volvía a renovar el permiso (unos 0,25 s cada vez)
                _save_credentials(credentials)
            except RefreshError as e:
                # Google rechazó el permiso guardado (vencido o revocado): no sirve más.
                logging.warning(f"Could not refresh credentials: {e}. Need re-authentication.")
                if os.path.exists(TOKEN_PICKLE_FILE):
                    os.remove(TOKEN_PICKLE_FILE)
                credentials = None
                missing_reason = "El permiso que le habías dado a la app en Google venció o fue revocado."
            except Exception as e:
                # Sin red o Google caído: el token puede seguir sirviendo, no se borra.
                logging.warning(f"Could not reach Google to refresh credentials: {e}")
                _set_auth_problem('network', "No se pudo conectar con Google. Revisá la conexión a internet y probá de nuevo.")
                return None
        if not credentials:
            if not os.path.exists(CLIENT_SECRETS_FILE):
                logging.error(f"'{CLIENT_SECRETS_FILE}' not found. Please download it from Google Cloud Console.")
                _set_auth_problem('config', f"Falta el archivo '{CLIENT_SECRETS_FILE}' en la carpeta de la app. Sin él no se puede autorizar.")
                if interactive:
                    raise FileNotFoundError(f"'{CLIENT_SECRETS_FILE}' not found.")
                return None
            if not interactive:
                _set_auth_problem('auth', missing_reason)
                return None
            try:
                flow = InstalledAppFlow.from_client_secrets_file(CLIENT_SECRETS_FILE, SCOPES)
                credentials = flow.run_local_server(port=0)
                logging.info("Authentication successful.")
                _save_credentials(credentials)
            except Exception as e:
                logging.error(f"Authentication flow failed: {e}")
                _set_auth_problem('auth', f"Falló la autorización: {e}")
                return None

    try:
        clear_last_api_error()
        youtube_service = build(API_SERVICE_NAME, API_VERSION, credentials=credentials)
        _auth_problem = None
        return youtube_service
    except HttpError as e:
        logging.error(f'An HTTP error {e.resp.status} occurred building service: {e.content}')
        if e.resp.status in [401, 403] and os.path.exists(TOKEN_PICKLE_FILE):
            logging.warning("Received auth error, removing potentially invalid token file.")
            os.remove(TOKEN_PICKLE_FILE)
            _set_auth_problem('auth', "Google rechazó el permiso guardado. Hay que volver a autorizar.")
        else:
            _set_auth_problem('network', "No se pudo conectar con YouTube.")
        return None
    except Exception as e:
        logging.error(f"Failed to build YouTube service: {e}")
        _set_auth_problem('network', "No se pudo conectar con YouTube.")
        return None


def start_web_authorization(redirect_uri):
    """Arranca la autorización desde el navegador. Devuelve la URL de Google a la que hay que ir."""
    if not os.path.exists(CLIENT_SECRETS_FILE):
        raise FileNotFoundError(f"'{CLIENT_SECRETS_FILE}' not found.")
    flow = Flow.from_client_secrets_file(CLIENT_SECRETS_FILE, scopes=SCOPES, redirect_uri=redirect_uri)
    # offline + consent: Google entrega un refresh token nuevo para no tener que repetir esto
    authorization_url, state = flow.authorization_url(access_type='offline', prompt='consent')
    if len(_pending_web_flows) > 20:
        _pending_web_flows.clear()
    _pending_web_flows[state] = flow
    return authorization_url


def finish_web_authorization(state, code):
    """Cambia el código que devolvió Google por credenciales y las guarda en token.pickle."""
    global _auth_problem
    flow = _pending_web_flows.pop(state, None)
    if flow is None:
        raise ValueError("La autorización no corresponde a un pedido de esta app o ya se usó. Probá de nuevo.")
    flow.fetch_token(code=code)
    _save_credentials(flow.credentials)
    _auth_problem = None
    logging.info("Web authorization completed.")


def get_all_subscriptions(youtube_service):
    """Fetches all subscribed channels for the authenticated user."""
    if not youtube_service:
        logging.error("YouTube service not authenticated for get_all_subscriptions.")
        return None

    subscriptions = []
    clear_last_api_error()
    next_page_token = None
    logging.info("Fetching subscriptions from YouTube API...")
    page_count = 0
    max_pages = 100  # 5.000 suscripciones

    while True:
        if page_count >= max_pages:
            # Una lista incompleta haría que el refresh archive canales a los que seguís suscripto
            message = f"YouTube devolvió más de {max_pages} páginas de suscripciones; se canceló para no perder datos."
            logging.error(message)
            _set_last_api_error(message=message, context='subscriptions')
            return None
        page_count += 1
        try:
            request_params = {
                "part": "snippet",
                "mine": True,
                "maxResults": 50
            }
            if next_page_token:
                request_params["pageToken"] = next_page_token

            request = youtube_service.subscriptions().list(
                **request_params
            )
            response = request.execute()

            for item in response.get('items', []):
                snippet = item.get('snippet', {})
                channel_id = snippet.get('resourceId', {}).get('channelId')
                title = snippet.get('title')
                thumbnail_url = snippet.get('thumbnails', {}).get('default', {}).get('url')

                if channel_id and title:
                    subscriptions.append({
                        'channel_id': channel_id,
                        'title': title,
                        'thumbnail_url': thumbnail_url
                    })

            next_page_token = response.get('nextPageToken')
            if not next_page_token:
                break

        except HttpError as e:
            status, reason, message = _extract_http_error_details(e)
            _set_last_api_error(status=status, reason=reason, message=message, context='subscriptions')
            logging.error(f'An HTTP error {e.resp.status} occurred while fetching subscriptions page {page_count}: {e.content}')
            return None
        except Exception as e:
            logging.error(f"An unexpected error occurred while fetching subscriptions page {page_count}: {e}")
            return None

    logging.info(f"Fetched {len(subscriptions)} subscriptions across {page_count} pages.")
    return subscriptions


def get_my_channel_info(youtube_service):
    """Fetches the authenticated user's own channel title."""
    if not youtube_service:
        logging.error("YouTube service not authenticated for get_my_channel_info.")
        return None

    try:
        clear_last_api_error()
        request = youtube_service.channels().list(
            part="snippet",
            mine=True,
            maxResults=1
        )
        response = request.execute()

        items = response.get('items', [])
        if items:
            title = items[0].get('snippet', {}).get('title')
            logging.info(f"Fetched user's channel title: {title}")
            return title

        logging.warning("Could not find channel information for the authenticated user.")
        return None
    except HttpError as e:
        status, reason, message = _extract_http_error_details(e)
        _set_last_api_error(status=status, reason=reason, message=message, context='channel_info')
        logging.error(f'An HTTP error {e.resp.status} occurred fetching user channel info: {e.content}')
        return None
    except Exception as e:
        logging.error(f"An unexpected error occurred fetching user channel info: {e}")
        return None


_DURATION_RE = re.compile(r'^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$')


def parse_duration_seconds(duration_iso):
    """'PT1H2M3S' → 3723. Devuelve None si el formato no se reconoce."""
    match = _DURATION_RE.match(duration_iso or '')
    if not match or not any(match.groups()):
        return None
    days, hours, minutes, seconds = (int(group or 0) for group in match.groups())
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def format_duration(total_seconds):
    """3723 → '1:02:03'; 75 → '1:15'. None o 0 (vivos, estrenos) → None."""
    if not total_seconds:
        return None
    hours, rest = divmod(int(total_seconds), 3600)
    minutes, seconds = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def load_video_durations(youtube_service, video_ids):
    """{video_id: duración en segundos}, pidiendo de a 50 videos por consulta."""
    durations = {}
    if not video_ids:
        return durations

    for start in range(0, len(video_ids), 50):
        chunk = video_ids[start:start + 50]
        try:
            response = youtube_service.videos().list(
                part="contentDetails",
                id=','.join(chunk),
                maxResults=50
            ).execute()
            for item in response.get('items', []):
                durations[item.get('id')] = parse_duration_seconds(item.get('contentDetails', {}).get('duration'))
        except Exception as e:
            logging.warning(f"Could not fetch video durations for chunk: {e}")

    return durations


def get_new_videos_for_channel(youtube_service, channel_id, channel_title, published_after=None,
                               max_pages=3, uploads_playlist_id=None, with_durations=True):
    """Videos más nuevos de un canal, opcionalmente solo los publicados después de `published_after`.

    Usa la lista de videos subidos del canal en vez de `search.list` para gastar poca cuota.
    Si se conoce `uploads_playlist_id` se ahorra una consulta. La lista viene del más nuevo
    al más viejo, así que deja de pedir páginas en cuanto aparece un video anterior a la fecha.
    Devuelve None si la API falló.
    """
    if not youtube_service:
        return None

    if not uploads_playlist_id:
        try:
            clear_last_api_error()
            channel_response = youtube_service.channels().list(
                part="contentDetails",
                id=channel_id,
                maxResults=1
            ).execute()
            channel_items = channel_response.get('items', [])
            if not channel_items:
                return []
            uploads_playlist_id = (
                channel_items[0]
                .get('contentDetails', {})
                .get('relatedPlaylists', {})
                .get('uploads')
            )
            if not uploads_playlist_id:
                return []
        except HttpError as e:
            status, reason, message = _extract_http_error_details(e)
            _set_last_api_error(status=status, reason=reason, message=message, context='favorite_videos')
            logging.error(f"YouTube API error fetching uploads playlist for {channel_id}: {e}")
            return None
        except Exception as e:
            logging.error(f"Unexpected error fetching uploads playlist for {channel_id}: {e}")
            return None

    videos = []
    page_token = None
    pages = 0

    while pages < max_pages:
        pages += 1
        try:
            request_params = {
                "part": "snippet,contentDetails",
                "playlistId": uploads_playlist_id,
                "maxResults": 50
            }
            if page_token:
                request_params["pageToken"] = page_token

            response = youtube_service.playlistItems().list(**request_params).execute()
        except HttpError as e:
            status, reason, message = _extract_http_error_details(e)
            if status == 404 and reason == 'playlistNotFound':
                return []  # canal sin videos públicos
            _set_last_api_error(status=status, reason=reason, message=message, context='favorite_videos')
            logging.error(f"YouTube API error fetching videos for {channel_id}: {e}")
            return None
        except Exception as e:
            logging.error(f"Unexpected error fetching videos for {channel_id}: {e}")
            return None

        items = response.get('items', [])
        reached_older = False
        for item in items:
            snippet = item.get('snippet', {})
            content_details = item.get('contentDetails', {})
            video_id = content_details.get('videoId') or snippet.get('resourceId', {}).get('videoId')
            published_at = content_details.get('videoPublishedAt') or snippet.get('publishedAt')
            if not video_id:
                continue
            if published_after and published_at and published_at <= published_after:
                reached_older = True
                continue

            thumbnails = snippet.get('thumbnails', {})
            videos.append({
                "video_id": video_id,
                "channel_id": channel_id,
                "channel_title": channel_title,
                "title": snippet.get('title', 'Sin título'),
                "published_at": published_at,
                "thumbnail_url": thumbnails.get('medium', {}).get('url') or thumbnails.get('default', {}).get('url'),
                "video_url": f"https://www.youtube.com/watch?v={video_id}",
                "duration_text": None
            })

        page_token = response.get('nextPageToken')
        if not items or not page_token or reached_older:
            break

    if with_durations:
        add_durations(youtube_service, videos)

    videos.sort(key=lambda video: video.get('published_at') or '', reverse=True)
    return videos


def add_durations(youtube_service, videos):
    """Completa duration_text de los videos, pidiendo las duraciones de a 50."""
    duration_map = load_video_durations(youtube_service, [video['video_id'] for video in videos])
    for video in videos:
        seconds = duration_map.get(video['video_id'])
        video['duration_seconds'] = seconds
        video['duration_text'] = format_duration(seconds)


class YouTubeApiError(Exception):
    """Error de la API que corta un relevamiento (cuota, permisos, red)."""


def get_uploads_playlist_ids(youtube_service, channel_ids):
    """{channel_id: uploads_playlist_id} pidiendo de a 50 canales por llamada (1 unidad cada una)."""
    playlists = {}
    if not youtube_service or not channel_ids:
        return playlists

    ids = list(channel_ids)
    for start in range(0, len(ids), 50):
        chunk = ids[start:start + 50]
        try:
            response = youtube_service.channels().list(
                part="contentDetails",
                id=','.join(chunk),
                maxResults=50
            ).execute()
        except HttpError as e:
            status, reason, message = _extract_http_error_details(e)
            _set_last_api_error(status=status, reason=reason, message=message, context='activity')
            raise YouTubeApiError(build_user_facing_error_message(
                "No se pudieron consultar los canales en YouTube.",
                error_context='activity'
            )) from e
        except Exception as e:
            raise YouTubeApiError(f"Error inesperado consultando canales: {e}") from e

        for item in response.get('items', []):
            uploads = (
                item.get('contentDetails', {})
                .get('relatedPlaylists', {})
                .get('uploads')
            )
            if uploads:
                playlists[item.get('id')] = uploads

    return playlists


def get_latest_video_date(youtube_service, uploads_playlist_id):
    """Fecha ISO del video más reciente de un canal, o None si no tiene. 1 unidad por llamada."""
    if not youtube_service or not uploads_playlist_id:
        return None

    try:
        response = youtube_service.playlistItems().list(
            part="contentDetails",
            playlistId=uploads_playlist_id,
            maxResults=1
        ).execute()
    except HttpError as e:
        status, reason, message = _extract_http_error_details(e)
        # Una playlist inexistente o privada no debe cortar todo el relevamiento
        if status in (403, 404) and reason in ('playlistNotFound', 'playlistItemsNotAccessible'):
            return None
        _set_last_api_error(status=status, reason=reason, message=message, context='activity')
        raise YouTubeApiError(build_user_facing_error_message(
            "No se pudieron consultar los videos en YouTube.",
            error_context='activity'
        )) from e
    except Exception as e:
        raise YouTubeApiError(f"Error inesperado consultando videos: {e}") from e

    items = response.get('items', [])
    if not items:
        return None
    details = items[0].get('contentDetails', {})
    return details.get('videoPublishedAt')


def utc_now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def utc_iso_hours_ago(hours):
    moment = datetime.now(timezone.utc) - timedelta(hours=hours)
    return moment.replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def get_channels_about(youtube_service, channel_ids):
    """Descripción, palabras clave, país e idioma de los canales, pidiendo de a 50 (1 unidad cada consulta).

    Devuelve {channel_id: {"description", "keywords", "country", "language"}}.
    """
    about = {}
    ids = list(channel_ids)
    for start in range(0, len(ids), 50):
        chunk = ids[start:start + 50]
        try:
            response = youtube_service.channels().list(
                part="snippet,brandingSettings",
                id=','.join(chunk),
                maxResults=50
            ).execute()
        except HttpError as e:
            status, reason, message = _extract_http_error_details(e)
            _set_last_api_error(status=status, reason=reason, message=message, context='about')
            raise YouTubeApiError(build_user_facing_error_message(
                "No se pudieron leer las descripciones de los canales.", error_context='about'
            )) from e
        except Exception as e:
            raise YouTubeApiError(f"Error inesperado leyendo descripciones: {e}") from e

        for item in response.get('items', []):
            snippet = item.get('snippet', {})
            branding = item.get('brandingSettings', {}).get('channel', {})
            about[item.get('id')] = {
                "description": snippet.get('description') or branding.get('description') or '',
                "keywords": branding.get('keywords') or '',
                "country": snippet.get('country') or branding.get('country') or '',
                "language": snippet.get('defaultLanguage') or branding.get('defaultLanguage') or '',
            }
    return about


class NotSubscribedError(Exception):
    """El canal ya no figura entre tus suscripciones en YouTube."""


class PermissionNeededError(Exception):
    """El permiso guardado no alcanza: hay que volver a autorizar con el permiso de administración."""


def unsubscribe(youtube_service, channel_id):
    """Te desuscribe de un canal en YouTube. Cuesta ~51 unidades de cuota (buscar + borrar)."""
    try:
        response = youtube_service.subscriptions().list(
            part="id", mine=True, forChannelId=channel_id, maxResults=1
        ).execute()
        items = response.get('items', [])
        if not items:
            raise NotSubscribedError(channel_id)
        youtube_service.subscriptions().delete(id=items[0]['id']).execute()
        logging.info(f"Unsubscribed from channel {channel_id}")
    except HttpError as e:
        status, reason, message = _extract_http_error_details(e)
        if status in (401, 403) and reason in ('insufficientPermissions', 'forbidden', 'ACCESS_TOKEN_SCOPE_INSUFFICIENT', None):
            raise PermissionNeededError(message) from e
        _set_last_api_error(status=status, reason=reason, message=message, context='unsubscribe')
        raise YouTubeApiError(build_user_facing_error_message(
            "YouTube no permitió desuscribirte del canal.", error_context='unsubscribe'
        )) from e
