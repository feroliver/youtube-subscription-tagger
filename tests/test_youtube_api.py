import unittest

from support import yt  # noqa: F401 - prepara el entorno de pruebas


class _Request:
    def __init__(self, response):
        self._response = response

    def execute(self):
        return self._response


class FakePlaylistService:
    """Simula playlistItems().list(): páginas de 50 videos, del más nuevo al más viejo."""

    def __init__(self, pages):
        self.pages = pages
        self.calls = 0

    def playlistItems(self):
        return self

    def list(self, **params):
        index = self.calls
        self.calls += 1
        items = [
            {'snippet': {'title': vid}, 'contentDetails': {'videoId': vid, 'videoPublishedAt': date}}
            for vid, date in self.pages[index]
        ]
        response = {'items': items}
        if index + 1 < len(self.pages):
            response['nextPageToken'] = f'p{index + 1}'
        return _Request(response)


class FakeSubscriptionsService:
    def __init__(self):
        self.calls = 0

    def subscriptions(self):
        return self

    def list(self, **params):
        self.calls += 1
        return _Request({
            'items': [{'snippet': {'resourceId': {'channelId': f'c{self.calls}'}, 'title': 't', 'thumbnails': {}}}],
            'nextPageToken': 'siempre-hay-otra'
        })


class VideoPagingTests(unittest.TestCase):
    def test_stops_paging_when_older_videos_appear(self):
        service = FakePlaylistService([
            [('nuevo1', '2026-11-27T10:00:00Z'), ('viejo', '2026-11-01T00:00:00Z')],
            [('mas_viejo', '2026-10-01T00:00:00Z')],
            [('antiquisimo', '2026-01-01T00:00:00Z')],
        ])
        videos = yt.get_new_videos_for_channel(
            service, 'c', 'Canal', published_after='2026-11-20T00:00:00Z',
            max_pages=3, uploads_playlist_id='UU', with_durations=False
        )
        self.assertEqual([v['video_id'] for v in videos], ['nuevo1'])
        self.assertEqual(service.calls, 1)

    def test_keeps_paging_while_everything_is_new(self):
        service = FakePlaylistService([
            [('a', '2026-11-27T10:00:00Z')],
            [('b', '2026-11-26T10:00:00Z')],
        ])
        videos = yt.get_new_videos_for_channel(
            service, 'c', 'Canal', published_after='2026-11-20T00:00:00Z',
            max_pages=3, uploads_playlist_id='UU', with_durations=False
        )
        self.assertEqual([v['video_id'] for v in videos], ['a', 'b'])
        self.assertEqual(service.calls, 2)


class SubscriptionTests(unittest.TestCase):
    def test_never_returns_a_partial_list(self):
        # Si YouTube no termina nunca de paginar, es mejor fallar que archivar canales por error
        service = FakeSubscriptionsService()
        self.assertIsNone(yt.get_all_subscriptions(service))
        self.assertEqual(service.calls, 100)
