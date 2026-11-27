import io
import json

from support import AppTestCase, app_module, db, yt


def sub(channel_id, title=None):
    return {'channel_id': channel_id, 'title': title or f'Canal {channel_id}', 'thumbnail_url': None}


class PageTests(AppTestCase):
    def test_all_pages_render(self):
        self.add_channel('a', tags=['music'], rating=5)
        yt.get_uploads_playlist_ids = lambda service, ids: {}
        for url in ('/', '/tags', '/taguear', '/depuracion', '/ayuda', '/nuevos-favoritos', '/news'):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertIn('app-nav', response.get_data(as_text=True))

    def test_main_page_is_in_spanish(self):
        self.add_channel('a', tags=['music'])
        html = self.client.get('/').get_data(as_text=True)
        for english in ('Show All', 'Save Tags', 'Refresh from YouTube', 'Filter by', 'Search channels'):
            self.assertNotIn(english, html)
        self.assertIn('Actualizar desde YouTube', html)

    def test_channel_title_is_cached(self):
        calls = []
        yt.get_my_channel_info = lambda service: calls.append(1) or 'Mi canal'
        self.add_channel('a')
        self.client.get('/')
        self.client.get('/')
        self.assertEqual(len(calls), 1)
        self.assertIn('Canales de Mi canal', self.client.get('/').get_data(as_text=True))

    def test_auth_page_when_not_authorized(self):
        yt.get_authenticated_service = lambda interactive=False: None
        response = self.client.get('/')
        self.assertEqual(response.status_code, 401)
        self.assertIn('Autorizar con Google', response.get_data(as_text=True))

    def test_time_ago_filter(self):
        self.assertEqual(app_module.time_ago(None), '')
        self.assertEqual(app_module.time_ago('2000-01-01T00:00:00Z')[:5], 'hace ')
        self.assertIn('años', app_module.time_ago('2000-01-01T00:00:00Z'))


class RefreshTests(AppTestCase):
    def test_refresh_archives_and_restores(self):
        self.add_channel('se-va', tags=['music'], rating=5)
        self.add_channel('queda')
        self.add_channel('vuelve', tags=['news'])
        db.archive_channels(['vuelve'])

        yt.get_all_subscriptions = lambda service: [sub('queda'), sub('vuelve'), sub('nuevo')]
        result = self.client.post('/refresh_from_youtube').get_json()

        self.assertTrue(result['success'])
        self.assertEqual(sorted(result['new_channel_ids']), ['nuevo', 'vuelve'])
        self.assertEqual(result['archived_count'], 1)
        self.assertEqual(db.get_all_channel_ids(), {'queda', 'vuelve', 'nuevo'})
        archived = db.get_channel('se-va')
        self.assertIsNotNone(archived['archived_at'])
        self.assertEqual(archived['tags'], ['music'])
        self.assertEqual(db.get_channel('vuelve')['tags'], ['news'])

    def test_failed_refresh_changes_nothing(self):
        self.add_channel('a')
        yt.get_all_subscriptions = lambda service: None
        response = self.client.post('/refresh_from_youtube')
        self.assertEqual(response.status_code, 500)
        self.assertEqual(db.get_all_channel_ids(), {'a'})


class FavoritesTests(AppTestCase):
    def test_favorites_are_fetched_incrementally_and_keep_seen_marks(self):
        self.add_channel('fav', title='Favorito', rating=5)
        self.add_channel('meh', rating=2)
        requested = []

        yt.get_uploads_playlist_ids = lambda service, ids: {cid: f'UU{cid}' for cid in ids}

        def fake_videos(service, channel_id, channel_title, published_after=None, max_pages=3,
                        uploads_playlist_id=None, with_durations=True):
            requested.append((channel_id, published_after, uploads_playlist_id))
            return [{
                'video_id': 'v1', 'channel_id': channel_id, 'channel_title': channel_title, 'title': 'Video',
                'published_at': yt.utc_now_iso(), 'thumbnail_url': None,
                'video_url': 'https://www.youtube.com/watch?v=v1', 'duration_text': None,
            }]
        yt.get_new_videos_for_channel = fake_videos

        self.assertEqual(self.client.get('/nuevos-favoritos').status_code, 200)
        self.assertEqual(requested, [])  # la página no espera a YouTube
        result = self.client.post('/api/favoritos/actualizar', json={}).get_json()
        self.assertTrue(result['fetched'])
        self.assertEqual([v['video_id'] for v in result['videos']], ['v1'])
        self.assertEqual([r[0] for r in requested], ['fav'])
        self.assertEqual(requested[0][2], 'UUfav')
        self.assertEqual(db.get_uploads_playlist_map(['fav']), {'fav': 'UUfav'})

        self.client.post('/api/videos/visto', json={'video_ids': ['v1']})
        # Recargar enseguida no vuelve a consultar YouTube...
        self.assertFalse(self.client.post('/api/favoritos/actualizar', json={}).get_json()['fetched'])
        # ...salvo que se fuerce
        self.client.post('/api/favoritos/actualizar', json={'force': True})
        # La segunda vez pide solo lo posterior a la primera consulta y no pierde la marca de visto
        self.assertGreaterEqual(requested[1][1], requested[0][1])
        self.assertEqual(db.get_favorite_video_cache()[0]['seen'], True)
        self.assertEqual(db.get_nav_counts()['favorites_unseen'], 0)

    def test_failed_channels_do_not_advance_the_last_check(self):
        self.add_channel('fav', rating=5)
        yt.get_uploads_playlist_ids = lambda service, ids: {cid: 'UU' for cid in ids}
        yt.get_new_videos_for_channel = lambda *args, **kwargs: None
        result = self.client.post('/api/favoritos/actualizar', json={}).get_json()
        self.assertFalse(result['success'])
        self.assertIn('No se pudieron consultar 1 de 1 canales', result['message'])
        self.assertIsNone(db.get_last_favorites_check())


class TagApiTests(AppTestCase):
    def test_update_tags_accepts_list(self):
        self.add_channel('a')
        result = self.client.post('/api/tags/a', json={'tags': ['b', 'a', 'b']}).get_json()
        self.assertEqual(result['tags'], ['a', 'b'])
        self.assertEqual(result['unique_tags'], ['a', 'b'])

    def test_rename_and_delete(self):
        self.add_channel('x', tags=['gaiming'])
        self.add_channel('y', tags=['gaming'])
        result = self.client.post('/api/tags/renombrar', json={'old': 'gaiming', 'new': 'gaming'}).get_json()
        self.assertTrue(result['merged'])
        self.assertEqual(result['unique_tags'], ['gaming'])
        result = self.client.post('/api/tags/borrar', json={'tag': 'gaming'}).get_json()
        self.assertEqual(result['changed'], 2)

    def test_rename_rejects_commas(self):
        self.add_channel('x', tags=['a'])
        response = self.client.post('/api/tags/renombrar', json={'old': 'a', 'new': 'b, c'})
        self.assertEqual(response.status_code, 400)


class BackupApiTests(AppTestCase):
    def test_export_then_import_file(self):
        self.add_channel('a', tags=['music'], rating=3)
        exported = self.client.get('/respaldo/exportar')
        self.assertIn('attachment', exported.headers['Content-Disposition'])
        db.update_channel_tags('a', [])

        response = self.client.post('/respaldo/importar', data={
            'archivo': (io.BytesIO(exported.data), 'respaldo.json')
        }, content_type='multipart/form-data')
        self.assertEqual(response.status_code, 302)
        self.assertIn('mensaje=', response.headers['Location'])
        self.assertEqual(db.get_channel('a')['tags'], ['music'])

    def test_import_invalid_file(self):
        response = self.client.post('/respaldo/importar', data={
            'archivo': (io.BytesIO(b'esto no es json'), 'x.json')
        }, content_type='multipart/form-data')
        self.assertIn('error=', response.headers['Location'])


class ArchivedApiTests(AppTestCase):
    def test_delete_archived_channel(self):
        self.add_channel('a')
        self.assertEqual(self.client.post('/api/canales/a/borrar').status_code, 404)
        db.archive_channels(['a'])
        self.assertTrue(self.client.post('/api/canales/a/borrar').get_json()['success'])
