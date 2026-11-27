"""Funciones de la 0.4.0: notas, sugerencias, videos por tag, estadísticas y desuscribirse."""
import json
import unittest

import httplib2
from googleapiclient.errors import HttpError

import suggestions
from support import AppTestCase, db, yt


def fake_video(video_id, channel_id='a', seconds=600):
    return {
        'video_id': video_id, 'channel_id': channel_id, 'channel_title': f'Canal {channel_id}', 'title': video_id,
        'published_at': yt.utc_now_iso(), 'thumbnail_url': None,
        'video_url': f'https://www.youtube.com/watch?v={video_id}',
        'duration_seconds': seconds, 'duration_text': yt.format_duration(seconds),
    }


class DurationTests(unittest.TestCase):
    def test_parse_and_format(self):
        self.assertEqual(yt.parse_duration_seconds('PT1H2M3S'), 3723)
        self.assertEqual(yt.parse_duration_seconds('PT45S'), 45)
        self.assertEqual(yt.parse_duration_seconds('P1DT1H'), 90000)
        self.assertIsNone(yt.parse_duration_seconds('raro'))
        self.assertEqual(yt.format_duration(3723), '1:02:03')
        self.assertEqual(yt.format_duration(75), '1:15')
        self.assertIsNone(yt.format_duration(0))


class DurationBackfillTests(AppTestCase):
    def test_text_to_seconds(self):
        self.assertEqual(db.duration_text_to_seconds('1:02:03'), 3723)
        self.assertEqual(db.duration_text_to_seconds('0:43'), 43)
        self.assertIsNone(db.duration_text_to_seconds('raro'))
        self.assertIsNone(db.duration_text_to_seconds(None))

    def test_old_cached_videos_get_seconds_on_startup(self):
        # Videos guardados por la 0.3.0: solo duration_text, sin duration_seconds
        db.add_favorite_videos([fake_video('viejo', seconds=1500)])
        with db._connect('test') as conn:
            conn.execute("UPDATE favorite_video_cache SET duration_seconds = NULL")
        db.init_db()
        with db._connect('test') as conn:
            seconds = conn.execute("SELECT duration_seconds FROM favorite_video_cache").fetchone()[0]
        self.assertEqual(seconds, 1500)


class NotesTests(AppTestCase):
    def test_save_note_and_include_it_in_backups(self):
        self.add_channel('a')
        result = self.client.post('/api/notas/a', json={'nota': '  me lo recomendó Juan  '}).get_json()
        self.assertEqual(result['nota'], 'me lo recomendó Juan')
        self.assertEqual(db.get_channel('a')['notes'], 'me lo recomendó Juan')
        self.assertIn('me lo recomendó Juan', self.client.get('/').get_data(as_text=True))

        backup = db.export_data()
        db.set_channel_note('a', '')
        db.import_data(backup)
        self.assertEqual(db.get_channel('a')['notes'], 'me lo recomendó Juan')

    def test_old_backups_without_notes_keep_current_notes(self):
        self.add_channel('a')
        db.set_channel_note('a', 'nota actual')
        db.import_data({'channels': [{'channel_id': 'a', 'tags': ['x'], 'rating': None}]})
        self.assertEqual(db.get_channel('a')['notes'], 'nota actual')

    def test_note_for_unknown_channel(self):
        self.assertEqual(self.client.post('/api/notas/nadie', json={'nota': 'x'}).status_code, 404)


class SuggestionTests(AppTestCase):
    def test_suggests_tags_of_similar_channels(self):
        channels = [
            {'channel_id': 'c1', 'title': 'Cocina fácil', 'tags': ['cocina', 'es'],
             'about_text': 'recetas caseras de cocina argentina, postres y tortas', 'about_country': 'AR'},
            {'channel_id': 'c2', 'title': 'Recetas de la abuela', 'tags': ['cocina', 'es'],
             'about_text': 'recetas caseras, cocina tradicional y postres', 'about_country': 'AR'},
            {'channel_id': 'g1', 'title': 'Speedruns', 'tags': ['gaming', 'en'],
             'about_text': 'speedrun videos, retro games and world records', 'about_country': 'US'},
            {'channel_id': 'nuevo', 'title': 'Postres de mamá', 'tags': [],
             'about_text': 'postres y tortas caseras, recetas de cocina', 'about_country': 'AR'},
        ]
        result = suggestions.suggest_tags(channels)
        suggested = [item['tag'] for item in result['nuevo']['tags']]
        self.assertIn('cocina', suggested)
        self.assertNotIn('gaming', suggested)
        self.assertIn('Cocina fácil', result['nuevo']['similar'] + ['Cocina fácil'])

    def test_endpoints_fetch_descriptions_once_and_suggest(self):
        self.add_channel('c1', title='Cocina fácil', tags=['cocina'])
        self.add_channel('c2', title='Recetas', tags=['cocina'])
        self.add_channel('nuevo', title='Postres')
        calls = []

        def fake_about(service, ids):
            calls.append(list(ids))
            texts = {'c1': 'recetas de cocina y postres', 'c2': 'cocina casera, recetas', 'nuevo': 'postres y recetas de cocina'}
            return {cid: {'description': texts[cid], 'keywords': '', 'country': 'AR', 'language': ''} for cid in ids}
        yt.get_channels_about = fake_about

        self.assertEqual(self.client.post('/api/canales/descripciones').get_json()['fetched'], 3)
        self.assertEqual(self.client.post('/api/canales/descripciones').get_json()['fetched'], 0)
        self.assertEqual(len(calls), 1)

        result = self.client.get('/api/sugerencias').get_json()
        self.assertEqual(result['suggestions']['nuevo']['tags'][0]['tag'], 'cocina')
        self.assertIn('postres', result['about']['nuevo'])


class TagVideosTests(AppTestCase):
    def test_videos_by_tag_are_cached(self):
        self.add_channel('a', tags=['ai'])
        self.add_channel('b', tags=['cocina'])
        yt.get_uploads_playlist_ids = lambda service, ids: {cid: f'UU{cid}' for cid in ids}
        requested = []

        def fake_videos(service, channel_id, *args, **kwargs):
            requested.append(channel_id)
            return [fake_video(f'v-{channel_id}', channel_id)]
        yt.get_new_videos_for_channel = fake_videos

        page = self.client.get('/videos?tags=ai&dias=7').get_data(as_text=True)
        self.assertIn('Videos por tag', page)
        first = self.client.get('/api/videos?tags=ai&dias=7').get_json()
        self.assertEqual([v['video_id'] for v in first['videos']], ['v-a'])
        second = self.client.get('/api/videos?tags=ai&dias=7').get_json()
        self.assertTrue(second['cached'])
        self.assertEqual(requested, ['a'])

    def test_invalid_request(self):
        self.assertEqual(self.client.get('/api/videos?tags=&dias=7').status_code, 400)
        self.assertEqual(self.client.get('/api/videos?tags=ai&dias=3').status_code, 400)


class StatsTests(AppTestCase):
    def test_stats_page(self):
        self.add_channel('a', tags=['ai', 'en'], rating=5)
        self.add_channel('b', tags=['ai'])
        db.update_channels_activity([('a', '2020-01-01T00:00:00Z', yt.utc_now_iso())])
        db.add_favorite_videos([fake_video('v1', 'a', 30), fake_video('v2', 'a', 3600)])
        html = self.client.get('/estadisticas').get_data(as_text=True)
        self.assertIn('Canales por tag', html)
        self.assertIn('Más de 2 años', html)
        self.assertIn('bar-fill', html)


class FakeSubscriptions:
    def __init__(self, items, delete_error=None):
        self.items = items
        self.deleted = []
        self.delete_error = delete_error

    def subscriptions(self):
        return self

    def list(self, **params):
        outer = self

        class _Request:
            def execute(self_inner):
                return {'items': outer.items}
        return _Request()

    def delete(self, id):
        outer = self

        class _Request:
            def execute(self_inner):
                if outer.delete_error:
                    raise outer.delete_error
                outer.deleted.append(id)
                return {}
        return _Request()


def http_error(status, reason):
    content = json.dumps({'error': {'message': reason, 'errors': [{'reason': reason}]}}).encode()
    return HttpError(httplib2.Response({'status': status}), content)


class UnsubscribeApiTests(unittest.TestCase):
    def test_deletes_the_subscription(self):
        service = FakeSubscriptions([{'id': 'sub-123'}])
        yt.unsubscribe(service, 'canal')
        self.assertEqual(service.deleted, ['sub-123'])

    def test_not_subscribed(self):
        with self.assertRaises(yt.NotSubscribedError):
            yt.unsubscribe(FakeSubscriptions([]), 'canal')

    def test_missing_permission(self):
        service = FakeSubscriptions([{'id': 's'}], delete_error=http_error(403, 'insufficientPermissions'))
        with self.assertRaises(yt.PermissionNeededError):
            yt.unsubscribe(service, 'canal')


class UnsubscribeRouteTests(AppTestCase):
    def test_asks_for_permission_first(self):
        self.add_channel('a')
        yt.can_manage_subscriptions = lambda: False
        response = self.client.post('/api/desuscribir/a')
        self.assertEqual(response.status_code, 403)
        result = response.get_json()
        self.assertTrue(result['needs_permission'])
        self.assertIn('/autorizar', result['authorize_url'])
        self.assertIsNone(db.get_channel('a')['archived_at'])

    def test_unsubscribe_archives_the_channel(self):
        self.add_channel('a', tags=['music'])
        yt.can_manage_subscriptions = lambda: True
        done = []
        yt.unsubscribe = lambda service, channel_id: done.append(channel_id)
        result = self.client.post('/api/desuscribir/a').get_json()
        self.assertTrue(result['success'])
        self.assertEqual(done, ['a'])
        self.assertIsNotNone(db.get_channel('a')['archived_at'])
        self.assertEqual(db.get_channel('a')['tags'], ['music'])

    def test_already_unsubscribed_also_archives(self):
        self.add_channel('a')
        yt.can_manage_subscriptions = lambda: True

        def not_subscribed(service, channel_id):
            raise yt.NotSubscribedError(channel_id)
        yt.unsubscribe = not_subscribed
        result = self.client.post('/api/desuscribir/a').get_json()
        self.assertIn('Ya no estabas suscripto', result['message'])
        self.assertIsNotNone(db.get_channel('a')['archived_at'])

    def test_permission_notice_in_cleanup_page(self):
        self.add_channel('a')
        yt.can_manage_subscriptions = lambda: False
        html = self.client.get('/depuracion').get_data(as_text=True)
        self.assertIn('id="permission-notice">', html)
        yt.can_manage_subscriptions = lambda: True
        html = self.client.get('/depuracion').get_data(as_text=True)
        self.assertIn('id="permission-notice" hidden>', html)


class AuthorizationReturnTests(AppTestCase):
    def test_returns_to_the_page_that_asked(self):
        yt.start_web_authorization_original = yt.start_web_authorization
        try:
            yt.start_web_authorization = lambda redirect_uri: 'https://accounts.google.com/fake'
            self.client.get('/autorizar?next=/depuracion')
            response = self.client.get('/oauth2callback?error=access_denied')
            self.assertTrue(response.headers['Location'].startswith('/depuracion?error_message='))
            # Una dirección externa no se acepta como destino
            self.client.get('/autorizar?next=https://malo.example.com')
            response = self.client.get('/oauth2callback?error=access_denied')
            self.assertTrue(response.headers['Location'].startswith('/?error_message='))
        finally:
            yt.start_web_authorization = yt.start_web_authorization_original
