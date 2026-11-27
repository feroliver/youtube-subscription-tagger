"""Base común de los tests: base de datos temporal y YouTube simulado.

Ningún test toca subscriptions.db ni llama a la API real de YouTube.
"""
import os
import tempfile
import unittest

# Antes de importar la app: que database.py no abra la base real al importarse
_tmp_dir = tempfile.mkdtemp(prefix='ytt-tests-')
os.environ['YTT_DATABASE'] = os.path.join(_tmp_dir, 'import.db')

import database as db  # noqa: E402
import youtube_api as yt  # noqa: E402
import app as app_module  # noqa: E402


class FakeService:
    """Reemplazo de la conexión a YouTube: los tests que la usan simulan las funciones de alto nivel."""


class AppTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db.DATABASE_NAME = os.path.join(self.tmp.name, 'test.db')
        db.init_db()

        # Guardar lo que se simula para restaurarlo después de cada test
        self._originals = {name: getattr(yt, name) for name in (
            'get_authenticated_service', 'get_my_channel_info', 'get_all_subscriptions',
            'get_uploads_playlist_ids', 'get_new_videos_for_channel', 'add_durations',
            'get_latest_video_date', 'can_manage_subscriptions', 'unsubscribe', 'get_channels_about',
        )}
        yt.get_authenticated_service = lambda interactive=False: FakeService()
        yt.get_my_channel_info = lambda service: 'Canal de prueba'
        yt.add_durations = lambda service, videos: None
        app_module._news_cache.update({"fetched_at": 0.0, "videos": None, "channel_ids": frozenset()})

        app_module.app.config['TESTING'] = True
        self.client = app_module.app.test_client()

    def tearDown(self):
        for name, original in self._originals.items():
            setattr(yt, name, original)
        self.tmp.cleanup()

    # Ayudas
    def add_channel(self, channel_id, title=None, tags=None, rating=None):
        db.add_or_update_channel(channel_id, title or f'Canal {channel_id}', None)
        if tags:
            db.update_channel_tags(channel_id, tags)
        if rating:
            db.update_channel_rating(channel_id, rating)
