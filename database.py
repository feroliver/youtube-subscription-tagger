import sqlite3
import logging
import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone

# Se puede apuntar a otra base (por ejemplo una copia para pruebas) con la variable YTT_DATABASE
DATABASE_NAME = os.environ.get('YTT_DATABASE', 'subscriptions.db')
DEFAULT_TAG_COLOR = '#cccccc'

# Paleta para los tags: la usa la interfaz y la asignación automática de colores
TAG_PALETTE = ['#ffadad', '#ffd6a5', '#fdffb6', '#caffbf', '#9bf6ff', '#a0c4ff', '#bdb2ff', '#ffc6ff']

# Solo los canales a los que seguís suscripto; los archivados quedan guardados aparte
ACTIVE = "archived_at IS NULL"

EXPORT_FORMAT_VERSION = 1

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')


def _now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def get_db_connection():
    """Establishes a connection to the SQLite database."""
    try:
        conn = sqlite3.connect(DATABASE_NAME)
        conn.row_factory = sqlite3.Row
        return conn
    except sqlite3.Error as e:
        logging.error(f"Database connection error: {e}")
        return None


@contextmanager
def _connect(action):
    """Abre una conexión, hace commit si todo salió bien y la cierra siempre.

    Si hay un error de SQLite lo registra con `action` como contexto y lo vuelve a lanzar.
    """
    conn = get_db_connection()
    if conn is None:
        raise sqlite3.OperationalError("No se pudo abrir la base de datos")
    try:
        yield conn
        conn.commit()
    except sqlite3.Error as e:
        logging.error(f"Error {action}: {e}")
        raise
    finally:
        conn.close()


def _parse_tags(raw):
    try:
        tags = json.loads(raw or '[]')
        return tags if isinstance(tags, list) else []
    except (json.JSONDecodeError, TypeError):
        return []


def normalize_tags(tags):
    """Saca espacios sobrantes y vacíos, elimina repetidos y ordena alfabéticamente."""
    return sorted({tag.strip() for tag in tags if tag and tag.strip()})


def _row_to_channel(row):
    channel = dict(row)
    channel['tags'] = _parse_tags(channel.get('tags'))
    return channel


def _ensure_column(cursor, table, column, ddl):
    try:
        cursor.execute(f"SELECT {column} FROM {table} LIMIT 1")
    except sqlite3.OperationalError:
        logging.info(f"Adding '{column}' column to existing '{table}' table.")
        cursor.execute(ddl)


def duration_text_to_seconds(text):
    """'1:02:03' → 3723; '4:05' → 245. Texto vacío o inválido → None."""
    try:
        parts = [int(part) for part in (text or '').strip().split(':')]
    except ValueError:
        return None
    if not 2 <= len(parts) <= 3:
        return None
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + part
    return seconds or None


def _backfill_duration_seconds(cursor):
    """Completa duration_seconds de los videos guardados antes de la 0.4.0, que solo tenían el texto."""
    rows = cursor.execute(
        "SELECT video_id, duration_text FROM favorite_video_cache "
        "WHERE duration_seconds IS NULL AND duration_text IS NOT NULL"
    ).fetchall()
    updates = [(duration_text_to_seconds(text), video_id) for video_id, text in rows]
    updates = [item for item in updates if item[0]]
    if updates:
        cursor.executemany("UPDATE favorite_video_cache SET duration_seconds = ? WHERE video_id = ?", updates)
        logging.info(f"Filled duration_seconds for {len(updates)} cached videos.")


def init_db():
    """Initializes the database and creates tables if they don't exist."""
    try:
        with _connect("initializing database") as conn:
            cursor = conn.cursor()
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS channels (
                    channel_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    thumbnail_url TEXT,
                    tags TEXT DEFAULT '[]',
                    rating INTEGER DEFAULT NULL
                )
            ''')
            cursor.execute(f'''
                CREATE TABLE IF NOT EXISTS tag_colors (
                    tag TEXT PRIMARY KEY,
                    color TEXT DEFAULT '{DEFAULT_TAG_COLOR}'
                )
            ''')
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS app_state (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            ''')
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS favorite_video_cache (
                    video_id TEXT PRIMARY KEY,
                    channel_id TEXT NOT NULL,
                    channel_title TEXT NOT NULL,
                    title TEXT NOT NULL,
                    published_at TEXT NOT NULL,
                    thumbnail_url TEXT,
                    video_url TEXT NOT NULL,
                    duration_text TEXT
                )
            ''')

            # Migraciones: columnas agregadas en versiones posteriores
            for column, ddl in (
                ('rating', "ALTER TABLE channels ADD COLUMN rating INTEGER DEFAULT NULL"),
                ('last_video_at', "ALTER TABLE channels ADD COLUMN last_video_at TEXT"),
                ('last_checked_at', "ALTER TABLE channels ADD COLUMN last_checked_at TEXT"),
                # Lista de videos subidos del canal: no cambia nunca, así no hay que pedirla cada vez
                ('uploads_playlist_id', "ALTER TABLE channels ADD COLUMN uploads_playlist_id TEXT"),
                # Cuándo apareció el canal en la app (NULL para los que ya estaban antes de la 0.3.0)
                ('added_at', "ALTER TABLE channels ADD COLUMN added_at TEXT"),
                # Cuándo te desuscribiste: el canal se archiva con sus tags y rating en vez de borrarse
                ('archived_at', "ALTER TABLE channels ADD COLUMN archived_at TEXT"),
                # Nota libre del usuario sobre el canal
                ('notes', "ALTER TABLE channels ADD COLUMN notes TEXT"),
                # Descripción del canal en YouTube (para sugerir tags) y cuándo se leyó
                ('about_text', "ALTER TABLE channels ADD COLUMN about_text TEXT"),
                ('about_country', "ALTER TABLE channels ADD COLUMN about_country TEXT"),
                ('about_language', "ALTER TABLE channels ADD COLUMN about_language TEXT"),
                ('about_fetched_at', "ALTER TABLE channels ADD COLUMN about_fetched_at TEXT"),
            ):
                _ensure_column(cursor, 'channels', column, ddl)

            for column, ddl in (
                ('duration_text', "ALTER TABLE favorite_video_cache ADD COLUMN duration_text TEXT"),
                ('seen', "ALTER TABLE favorite_video_cache ADD COLUMN seen INTEGER NOT NULL DEFAULT 0"),
                ('duration_seconds', "ALTER TABLE favorite_video_cache ADD COLUMN duration_seconds INTEGER"),
            ):
                _ensure_column(cursor, 'favorite_video_cache', column, ddl)

            _backfill_duration_seconds(cursor)

        logging.info("Database initialized successfully.")
    except sqlite3.Error:
        logging.error("Could not initialize the database.")


# --- Canales ---------------------------------------------------------------

def add_or_update_channel(channel_id, title, thumbnail_url):
    """Agrega un canal o actualiza nombre y miniatura. Conserva tags y rating.

    Si el canal estaba archivado (te habías desuscripto y volviste), lo recupera.
    """
    try:
        with _connect(f"adding/updating channel {channel_id}") as conn:
            conn.execute('''
                INSERT OR IGNORE INTO channels (channel_id, title, thumbnail_url, tags, rating, added_at)
                VALUES (?, ?, ?, '[]', NULL, ?)
            ''', (channel_id, title, thumbnail_url, _now_iso()))
            conn.execute('''
                UPDATE channels
                SET title = ?, thumbnail_url = ?, archived_at = NULL
                WHERE channel_id = ?
            ''', (title, thumbnail_url, channel_id))
    except sqlite3.Error:
        pass


def update_channel_tags(channel_id, tags_list):
    """Guarda los tags de un canal y les asigna color a los tags nuevos."""
    tags = normalize_tags(tags_list)
    try:
        with _connect(f"updating tags for channel {channel_id}") as conn:
            conn.execute('UPDATE channels SET tags = ? WHERE channel_id = ?', (json.dumps(tags), channel_id))
            _assign_missing_colors(conn, tags)
        logging.info(f"Updated tags for channel {channel_id}: {tags}")
        return True
    except sqlite3.Error:
        return False


CHANNEL_COLUMNS = "channel_id, title, thumbnail_url, tags, rating, last_video_at, last_checked_at, added_at, notes"


def get_all_channels():
    """Canales activos, ordenados por rating (desc, sin rating al final) y luego por nombre."""
    try:
        with _connect("fetching all channels") as conn:
            rows = conn.execute(f'''
                SELECT {CHANNEL_COLUMNS}
                FROM channels
                WHERE {ACTIVE}
                ORDER BY rating DESC NULLS LAST, title COLLATE NOCASE ASC
            ''').fetchall()
        return [_row_to_channel(row) for row in rows]
    except sqlite3.Error:
        return []


def get_favorite_channels(min_rating=4):
    """Canales activos con rating >= min_rating, con su lista de videos subidos si se conoce."""
    try:
        with _connect("fetching favorite channels") as conn:
            rows = conn.execute(f'''
                SELECT channel_id, title, thumbnail_url, rating, uploads_playlist_id
                FROM channels
                WHERE rating >= ? AND {ACTIVE}
                ORDER BY rating DESC, title COLLATE NOCASE ASC
            ''', (min_rating,)).fetchall()
        return [dict(row) for row in rows]
    except sqlite3.Error:
        return []


def get_channel(channel_id):
    """Un canal por id (activo o archivado), o None."""
    try:
        with _connect(f"fetching channel {channel_id}") as conn:
            row = conn.execute(
                f"SELECT {CHANNEL_COLUMNS}, archived_at FROM channels WHERE channel_id = ?",
                (channel_id,)
            ).fetchone()
        return _row_to_channel(row) if row else None
    except sqlite3.Error:
        return None


def get_tag_usage_counts():
    """{tag: cantidad de canales activos que lo usan}."""
    counts = {}
    try:
        with _connect("counting tag usage") as conn:
            rows = conn.execute(f'SELECT tags FROM channels WHERE {ACTIVE}').fetchall()
        for row in rows:
            for tag in _parse_tags(row['tags']):
                counts[tag] = counts.get(tag, 0) + 1
    except sqlite3.Error:
        pass
    return counts


def get_untagged_channels():
    """Canales activos sin ningún tag, en el mismo orden que la lista principal."""
    return [channel for channel in get_all_channels() if not channel.get('tags')]


def get_nav_counts():
    """Números que muestra la barra de navegación, con una sola conexión."""
    try:
        with _connect("reading navigation counts") as conn:
            untagged = conn.execute(
                f"SELECT COUNT(1) FROM channels WHERE {ACTIVE} AND (tags IS NULL OR tags = '[]' OR tags = '')"
            ).fetchone()[0]
            unseen = conn.execute("SELECT COUNT(1) FROM favorite_video_cache WHERE seen = 0").fetchone()[0]
        return {"untagged": untagged, "favorites_unseen": unseen}
    except sqlite3.Error:
        return {"untagged": 0, "favorites_unseen": 0}


def get_channels_activity():
    """Canales activos con su actividad conocida: último video y última consulta."""
    try:
        with _connect("fetching channel activity") as conn:
            rows = conn.execute(f'''
                SELECT channel_id, title, thumbnail_url, tags, rating, last_video_at, last_checked_at
                FROM channels
                WHERE {ACTIVE}
                ORDER BY last_video_at IS NULL, last_video_at ASC, title COLLATE NOCASE ASC
            ''').fetchall()
        return [_row_to_channel(row) for row in rows]
    except sqlite3.Error:
        return []


def update_channels_activity(rows):
    """Guarda [(channel_id, last_video_at, last_checked_at), ...] en un solo commit."""
    if not rows:
        return 0
    try:
        with _connect("updating channel activity") as conn:
            conn.executemany(
                "UPDATE channels SET last_video_at = ?, last_checked_at = ? WHERE channel_id = ?",
                [(last_video_at, checked_at, channel_id) for channel_id, last_video_at, checked_at in rows]
            )
        return len(rows)
    except sqlite3.Error:
        return 0


def get_last_activity_survey():
    return get_app_state('activity_last_survey_at')


def set_last_activity_survey(timestamp_iso):
    return set_app_state('activity_last_survey_at', timestamp_iso)


def get_channels_by_tag(tag):
    """Canales activos que tienen el tag (sin distinguir mayúsculas), ordenados por nombre."""
    wanted = (tag or '').strip().lower()
    if not wanted:
        return []
    channels = [
        channel for channel in get_all_channels()
        if any((t or '').strip().lower() == wanted for t in channel.get('tags', []))
    ]
    return sorted(channels, key=lambda channel: (channel.get('title') or '').lower())


def get_unique_tags(channels=None):
    """Lista ordenada de los tags en uso.

    Se le puede pasar la lista de canales ya cargada para no volver a leer la tabla.
    """
    if channels is None:
        return sorted(get_tag_usage_counts().keys(), key=str.lower)
    unique_tags = set()
    for channel in channels:
        unique_tags.update(channel.get('tags', []))
    return sorted(unique_tags, key=str.lower)


def get_all_channel_ids():
    """Set con los channel_id de los canales activos."""
    try:
        with _connect("fetching active channel IDs") as conn:
            return {row['channel_id'] for row in conn.execute(f'SELECT channel_id FROM channels WHERE {ACTIVE}')}
    except sqlite3.Error:
        return set()


def get_archived_channel_ids():
    try:
        with _connect("fetching archived channel IDs") as conn:
            return {row['channel_id'] for row in conn.execute('SELECT channel_id FROM channels WHERE archived_at IS NOT NULL')}
    except sqlite3.Error:
        return set()


def archive_channels(channel_ids, archived_at=None):
    """Marca canales como archivados (te desuscribiste). Conservan tags y rating."""
    channel_ids = list(channel_ids)
    if not channel_ids:
        return 0
    archived_at = archived_at or _now_iso()
    try:
        with _connect("archiving channels") as conn:
            conn.executemany(
                "UPDATE channels SET archived_at = ? WHERE channel_id = ? AND archived_at IS NULL",
                [(archived_at, channel_id) for channel_id in channel_ids]
            )
        return len(channel_ids)
    except sqlite3.Error:
        return 0


def get_archived_channels():
    """Canales archivados, el más recientemente archivado primero."""
    try:
        with _connect("fetching archived channels") as conn:
            rows = conn.execute(f'''
                SELECT {CHANNEL_COLUMNS}, archived_at
                FROM channels
                WHERE archived_at IS NOT NULL
                ORDER BY archived_at DESC, title COLLATE NOCASE ASC
            ''').fetchall()
        return [_row_to_channel(row) for row in rows]
    except sqlite3.Error:
        return []


def delete_archived_channel(channel_id):
    """Borra definitivamente un canal, solo si está archivado. Devuelve True si lo borró."""
    try:
        with _connect(f"deleting archived channel {channel_id}") as conn:
            cursor = conn.execute(
                "DELETE FROM channels WHERE channel_id = ? AND archived_at IS NOT NULL", (channel_id,)
            )
            deleted = cursor.rowcount > 0
        if deleted:
            logging.info(f"Deleted archived channel {channel_id}")
        return deleted
    except sqlite3.Error:
        return False


def update_channel_rating(channel_id, rating):
    """Guarda el rating (1 a 5) de un canal, o lo borra con None."""
    try:
        validated_rating = int(rating) if rating is not None and 1 <= int(rating) <= 5 else None
    except (TypeError, ValueError):
        return False
    try:
        with _connect(f"updating rating for channel {channel_id}") as conn:
            cursor = conn.execute('UPDATE channels SET rating = ? WHERE channel_id = ?', (validated_rating, channel_id))
            found = cursor.rowcount > 0
        if not found:
            logging.warning(f"Attempted to update rating for channel {channel_id}, but it was not found.")
        return found
    except sqlite3.Error:
        return False


def set_channel_note(channel_id, note):
    """Guarda la nota de un canal ('' o None la borra). Devuelve True si el canal existe."""
    note = (note or '').strip() or None
    try:
        with _connect(f"saving note for channel {channel_id}") as conn:
            return conn.execute('UPDATE channels SET notes = ? WHERE channel_id = ?', (note, channel_id)).rowcount > 0
    except sqlite3.Error:
        return False


def get_channel_ids_missing_about():
    """Canales activos cuya descripción de YouTube todavía no se leyó."""
    try:
        with _connect("fetching channels without description") as conn:
            return [row['channel_id'] for row in conn.execute(
                f'SELECT channel_id FROM channels WHERE {ACTIVE} AND about_fetched_at IS NULL'
            )]
    except sqlite3.Error:
        return []


def set_channels_about(about_by_id, fetched_at=None):
    """Guarda {channel_id: {description, keywords, country, language}} leído de YouTube."""
    fetched_at = fetched_at or _now_iso()
    rows = [
        (
            f"{info.get('keywords', '')}\n{info.get('description', '')}".strip(),
            (info.get('country') or '').upper() or None,
            (info.get('language') or '').lower() or None,
            fetched_at,
            channel_id,
        )
        for channel_id, info in about_by_id.items()
    ]
    try:
        with _connect("saving channel descriptions") as conn:
            conn.executemany(
                "UPDATE channels SET about_text = ?, about_country = ?, about_language = ?, about_fetched_at = ? "
                "WHERE channel_id = ?",
                rows
            )
    except sqlite3.Error:
        pass


def mark_about_fetched(channel_ids, fetched_at=None):
    """Marca como leídos canales que YouTube no devolvió (borrados o privados), para no pedirlos de nuevo."""
    fetched_at = fetched_at or _now_iso()
    try:
        with _connect("marking descriptions as fetched") as conn:
            conn.executemany(
                "UPDATE channels SET about_fetched_at = ? WHERE channel_id = ? AND about_fetched_at IS NULL",
                [(fetched_at, channel_id) for channel_id in channel_ids]
            )
    except sqlite3.Error:
        pass


def get_channels_for_suggestions():
    """Canales activos con lo necesario para sugerir tags: nombre, tags y descripción."""
    try:
        with _connect("fetching channels for suggestions") as conn:
            rows = conn.execute(
                "SELECT channel_id, title, tags, about_text, about_country, about_language "
                f"FROM channels WHERE {ACTIVE}"
            ).fetchall()
        return [_row_to_channel(row) for row in rows]
    except sqlite3.Error:
        return []


def get_uploads_playlist_map(channel_ids):
    """{channel_id: uploads_playlist_id} de los canales que ya lo tienen guardado."""
    channel_ids = list(channel_ids)
    if not channel_ids:
        return {}
    result = {}
    try:
        with _connect("reading uploads playlists") as conn:
            for start in range(0, len(channel_ids), 500):
                chunk = channel_ids[start:start + 500]
                placeholders = ','.join('?' * len(chunk))
                for row in conn.execute(
                    f"SELECT channel_id, uploads_playlist_id FROM channels "
                    f"WHERE channel_id IN ({placeholders}) AND uploads_playlist_id IS NOT NULL",
                    chunk
                ):
                    result[row['channel_id']] = row['uploads_playlist_id']
    except sqlite3.Error:
        pass
    return result


def set_uploads_playlist_ids(playlists):
    """Guarda {channel_id: uploads_playlist_id}."""
    if not playlists:
        return
    try:
        with _connect("saving uploads playlists") as conn:
            conn.executemany(
                "UPDATE channels SET uploads_playlist_id = ? WHERE channel_id = ?",
                [(playlist_id, channel_id) for channel_id, playlist_id in playlists.items()]
            )
    except sqlite3.Error:
        pass


# --- Tags y colores --------------------------------------------------------

def set_tag_color(tag, color):
    """Guarda o actualiza el color de un tag."""
    try:
        with _connect(f"setting color for tag {tag}") as conn:
            conn.execute('INSERT OR REPLACE INTO tag_colors (tag, color) VALUES (?, ?)', (tag, color))
        logging.info(f"Set color for tag '{tag}' to {color}")
        return True
    except sqlite3.Error:
        return False


def get_tag_colors():
    """Diccionario {tag: color}."""
    try:
        with _connect("fetching tag colors") as conn:
            rows = conn.execute('SELECT tag, color FROM tag_colors').fetchall()
        return {row['tag']: row['color'] or DEFAULT_TAG_COLOR for row in rows}
    except sqlite3.Error:
        return {}


def _assign_missing_colors(conn, tags):
    """Les da un color de la paleta a los tags que nunca tuvieron uno.

    Elige el color menos usado, así los tags nuevos se distinguen entre sí.
    Un tag que se reseteó a gris a propósito ya figura en tag_colors y no se toca.
    """
    if not tags:
        return
    existing = {row['tag']: row['color'] for row in conn.execute('SELECT tag, color FROM tag_colors')}
    usage = {color: 0 for color in TAG_PALETTE}
    for color in existing.values():
        if color in usage:
            usage[color] += 1
    for tag in tags:
        if tag in existing:
            continue
        color = min(TAG_PALETTE, key=lambda c: (usage[c], TAG_PALETTE.index(c)))
        conn.execute('INSERT INTO tag_colors (tag, color) VALUES (?, ?)', (tag, color))
        existing[tag] = color
        usage[color] += 1


def rename_tag(old_tag, new_tag):
    """Renombra un tag en todos los canales (activos y archivados).

    Si `new_tag` ya existe, los dos se fusionan. Devuelve la cantidad de canales cambiados,
    o None si hubo un error.
    """
    old_tag = (old_tag or '').strip()
    new_tag = (new_tag or '').strip()
    if not old_tag or not new_tag or old_tag == new_tag:
        return 0
    try:
        with _connect(f"renaming tag {old_tag} to {new_tag}") as conn:
            changed = 0
            for row in conn.execute('SELECT channel_id, tags FROM channels').fetchall():
                tags = _parse_tags(row['tags'])
                if old_tag not in tags:
                    continue
                updated = normalize_tags([new_tag if tag == old_tag else tag for tag in tags])
                conn.execute('UPDATE channels SET tags = ? WHERE channel_id = ?', (json.dumps(updated), row['channel_id']))
                changed += 1

            # El nuevo nombre hereda el color del viejo, salvo que ya tuviera uno propio
            old_color = conn.execute('SELECT color FROM tag_colors WHERE tag = ?', (old_tag,)).fetchone()
            new_color = conn.execute('SELECT color FROM tag_colors WHERE tag = ?', (new_tag,)).fetchone()
            if old_color and not new_color:
                conn.execute('INSERT INTO tag_colors (tag, color) VALUES (?, ?)', (new_tag, old_color['color']))
            conn.execute('DELETE FROM tag_colors WHERE tag = ?', (old_tag,))
            _assign_missing_colors(conn, [new_tag])
        logging.info(f"Renamed tag '{old_tag}' to '{new_tag}' in {changed} channels")
        return changed
    except sqlite3.Error:
        return None


def delete_tag(tag):
    """Saca un tag de todos los canales y borra su color. Devuelve la cantidad de canales cambiados."""
    tag = (tag or '').strip()
    if not tag:
        return 0
    try:
        with _connect(f"deleting tag {tag}") as conn:
            changed = 0
            for row in conn.execute('SELECT channel_id, tags FROM channels').fetchall():
                tags = _parse_tags(row['tags'])
                if tag not in tags:
                    continue
                conn.execute(
                    'UPDATE channels SET tags = ? WHERE channel_id = ?',
                    (json.dumps([t for t in tags if t != tag]), row['channel_id'])
                )
                changed += 1
            conn.execute('DELETE FROM tag_colors WHERE tag = ?', (tag,))
        logging.info(f"Deleted tag '{tag}' from {changed} channels")
        return changed
    except sqlite3.Error:
        return None


# --- Respaldo --------------------------------------------------------------

def export_data():
    """Todo lo que cargaste a mano (tags, ratings y colores), listo para guardar como JSON."""
    with _connect("exporting data") as conn:
        channels = [
            {
                "channel_id": row['channel_id'],
                "title": row['title'],
                "tags": _parse_tags(row['tags']),
                "rating": row['rating'],
                "notes": row['notes'],
                "archived": row['archived_at'] is not None,
            }
            for row in conn.execute(
                'SELECT channel_id, title, tags, rating, notes, archived_at FROM channels ORDER BY title COLLATE NOCASE'
            )
        ]
        colors = {row['tag']: row['color'] for row in conn.execute('SELECT tag, color FROM tag_colors ORDER BY tag')}
    return {
        "app": "youtube-subscription-tagger",
        "format_version": EXPORT_FORMAT_VERSION,
        "exported_at": _now_iso(),
        "channels": channels,
        "tag_colors": colors,
    }


def import_data(data):
    """Restaura tags, ratings y colores desde un respaldo hecho con export_data().

    Solo toca los canales que ya existen en la base (activos o archivados); los demás se
    cuentan como no encontrados. Para los encontrados, reemplaza tags y rating por los del
    respaldo. Devuelve {"updated": n, "not_found": n, "colors": n}.
    """
    if not isinstance(data, dict) or not isinstance(data.get('channels'), list):
        raise ValueError("El archivo no parece un respaldo de esta app.")

    updated = not_found = colors = 0
    with _connect("importing data") as conn:
        known = {row['channel_id'] for row in conn.execute('SELECT channel_id FROM channels')}
        for item in data['channels']:
            if not isinstance(item, dict) or not item.get('channel_id'):
                continue
            if item['channel_id'] not in known:
                not_found += 1
                continue
            tags = normalize_tags(str(tag) for tag in (item.get('tags') or []))
            rating = item.get('rating')
            if not (isinstance(rating, int) and 1 <= rating <= 5):
                rating = None
            conn.execute(
                'UPDATE channels SET tags = ?, rating = ? WHERE channel_id = ?',
                (json.dumps(tags), rating, item['channel_id'])
            )
            # Los respaldos anteriores a la 0.4.0 no tienen notas: así no se borran las actuales
            if 'notes' in item:
                note = str(item['notes']).strip() if item['notes'] else ''
                conn.execute('UPDATE channels SET notes = ? WHERE channel_id = ?', (note or None, item['channel_id']))
            updated += 1
        for tag, color in (data.get('tag_colors') or {}).items():
            if isinstance(tag, str) and isinstance(color, str) and color.startswith('#') and len(color) in (4, 7):
                conn.execute('INSERT OR REPLACE INTO tag_colors (tag, color) VALUES (?, ?)', (tag, color))
                colors += 1
    logging.info(f"Imported backup: {updated} channels updated, {not_found} not found, {colors} colors")
    return {"updated": updated, "not_found": not_found, "colors": colors}


# --- Estado de la app ------------------------------------------------------

def set_app_state(key, value):
    try:
        with _connect(f"setting app state for key {key}") as conn:
            conn.execute('''
                INSERT INTO app_state (key, value)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
            ''', (key, value))
        return True
    except sqlite3.Error:
        return False


def get_app_state(key, default_value=None):
    try:
        with _connect(f"getting app state for key {key}") as conn:
            row = conn.execute('SELECT value FROM app_state WHERE key = ?', (key,)).fetchone()
        return row['value'] if row else default_value
    except sqlite3.Error:
        return default_value


def get_last_favorites_check():
    return get_app_state('favorites_last_check_at')


def set_last_favorites_check(timestamp_iso):
    return set_app_state('favorites_last_check_at', timestamp_iso)


# --- Videos de favoritos ---------------------------------------------------

VIDEO_COLUMNS = ("video_id, channel_id, channel_title, title, published_at, thumbnail_url, video_url, "
                 "duration_text, duration_seconds, seen")


def add_favorite_videos(videos):
    """Agrega videos al listado de favoritos. Los que ya estaban conservan su marca de visto."""
    if not videos:
        return 0
    try:
        with _connect("adding favorite videos") as conn:
            conn.executemany('''
                INSERT OR IGNORE INTO favorite_video_cache (
                    video_id, channel_id, channel_title, title, published_at, thumbnail_url, video_url,
                    duration_text, duration_seconds, seen
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            ''', [
                (
                    video.get('video_id'), video.get('channel_id'), video.get('channel_title'), video.get('title'),
                    video.get('published_at'), video.get('thumbnail_url'), video.get('video_url'),
                    video.get('duration_text'), video.get('duration_seconds')
                )
                for video in videos if video.get('video_id') and video.get('published_at')
            ])
        return len(videos)
    except sqlite3.Error:
        return 0


def prune_favorite_videos(older_than_iso, keep_channel_ids):
    """Borra los videos más viejos que la ventana y los de canales que dejaron de ser favoritos."""
    try:
        with _connect("pruning favorite videos") as conn:
            conn.execute('DELETE FROM favorite_video_cache WHERE published_at < ?', (older_than_iso,))
            keep = list(keep_channel_ids)
            if keep:
                placeholders = ','.join('?' * len(keep))
                conn.execute(f'DELETE FROM favorite_video_cache WHERE channel_id NOT IN ({placeholders})', keep)
            else:
                conn.execute('DELETE FROM favorite_video_cache')
    except sqlite3.Error:
        pass


def get_favorite_video_cache():
    """Todos los videos guardados de favoritos (vistos y sin ver)."""
    try:
        with _connect("reading favorite video cache") as conn:
            rows = conn.execute(f'''
                SELECT {VIDEO_COLUMNS}
                FROM favorite_video_cache
                ORDER BY channel_title COLLATE NOCASE ASC, published_at DESC
            ''').fetchall()
        videos = [dict(row) for row in rows]
        for video in videos:
            video['seen'] = bool(video['seen'])
        return videos
    except sqlite3.Error:
        return []


def get_favorite_video_cache_count():
    """Cantidad de videos de favoritos sin ver."""
    return get_nav_counts()["favorites_unseen"]


def mark_videos_seen(video_ids, seen=True):
    video_ids = list(video_ids)
    if not video_ids:
        return 0
    try:
        with _connect("marking videos as seen") as conn:
            conn.executemany(
                'UPDATE favorite_video_cache SET seen = ? WHERE video_id = ?',
                [(1 if seen else 0, video_id) for video_id in video_ids]
            )
        return len(video_ids)
    except sqlite3.Error:
        return 0


def mark_all_videos_seen():
    try:
        with _connect("marking all videos as seen") as conn:
            return conn.execute('UPDATE favorite_video_cache SET seen = 1 WHERE seen = 0').rowcount
    except sqlite3.Error:
        return 0


# --- Estadísticas ----------------------------------------------------------

def get_stats_data():
    """Datos crudos para la página de estadísticas (canales activos, archivados y videos de favoritos)."""
    with _connect("reading stats data") as conn:
        channels = [_row_to_channel(row) for row in conn.execute(
            f'SELECT tags, rating, last_video_at, last_checked_at, added_at FROM channels WHERE {ACTIVE}'
        )]
        archived = conn.execute('SELECT COUNT(1) FROM channels WHERE archived_at IS NOT NULL').fetchone()[0]
        videos = [dict(row) for row in conn.execute(
            'SELECT channel_id, channel_title, published_at, duration_seconds, seen FROM favorite_video_cache'
        )]
    return {"channels": channels, "archived": archived, "videos": videos}


# --- Respaldos automáticos ----------------------------------------------------

BACKUP_DIR_NAME = 'respaldos'
BACKUPS_TO_KEEP = 3


def backup_database(keep=BACKUPS_TO_KEEP, stamp=None):
    """Copia la base a respaldos/ y deja solo las `keep` copias más recientes.

    Se llama al arrancar, antes de las migraciones. Si la base no cambió desde el último
    respaldo no se hace otra copia, así varios reinicios seguidos no tapan respaldos útiles.
    Devuelve la ruta de la copia nueva, o None si no hizo falta.
    """
    if not os.path.isfile(DATABASE_NAME) or os.path.getsize(DATABASE_NAME) == 0:
        return None
    backup_dir = os.path.join(os.path.dirname(os.path.abspath(DATABASE_NAME)), BACKUP_DIR_NAME)
    base_name = os.path.splitext(os.path.basename(DATABASE_NAME))[0]
    try:
        os.makedirs(backup_dir, exist_ok=True)
        stamp = stamp or datetime.now().strftime('%Y%m%d-%H%M%S')
        target = os.path.join(backup_dir, f"{base_name}-{stamp}.db")
        temporary = target + '.tmp'
        # La API de respaldo de SQLite hace una copia consistente aunque la base esté en uso
        source = sqlite3.connect(DATABASE_NAME)
        destination = sqlite3.connect(temporary)
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()

        existing = _list_backups(backup_dir, base_name)
        if existing and _same_content(existing[-1], temporary):
            os.remove(temporary)
            logging.info("Database unchanged since the last backup; no new copy.")
            return None
        os.replace(temporary, target)
        for old in _list_backups(backup_dir, base_name)[:-keep]:
            os.remove(old)
        logging.info(f"Database backed up to {target}.")
        return target
    except (OSError, sqlite3.Error) as error:
        logging.error(f"Could not back up the database: {error}")
        return None


def _list_backups(backup_dir, base_name):
    """Respaldos de más viejo a más nuevo (el nombre lleva la fecha, así que alcanza con ordenar)."""
    prefix = f"{base_name}-"
    return sorted(
        os.path.join(backup_dir, name) for name in os.listdir(backup_dir)
        if name.startswith(prefix) and name.endswith('.db')
    )


def _same_content(path_a, path_b):
    import filecmp
    return filecmp.cmp(path_a, path_b, shallow=False)


# Al importar el módulo: respaldar y después crear o migrar la base
backup_database()
init_db()
