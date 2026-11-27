import os
import sqlite3
import tempfile
import unittest

from support import AppTestCase, db


class TagTests(AppTestCase):
    def test_tags_are_normalized(self):
        self.add_channel('a', tags=['  música ', 'cocina', 'música', ''])
        self.assertEqual(db.get_channel('a')['tags'], ['cocina', 'música'])

    def test_new_tags_get_distinct_colors(self):
        self.add_channel('a', tags=['uno', 'dos', 'tres'])
        colors = db.get_tag_colors()
        self.assertEqual(len({colors['uno'], colors['dos'], colors['tres']}), 3)
        self.assertTrue(all(color in db.TAG_PALETTE for color in colors.values()))

    def test_tag_reset_to_grey_is_respected(self):
        self.add_channel('a', tags=['uno'])
        db.set_tag_color('uno', db.DEFAULT_TAG_COLOR)
        db.update_channel_tags('a', ['uno', 'dos'])
        self.assertEqual(db.get_tag_colors()['uno'], db.DEFAULT_TAG_COLOR)

    def test_rename_tag(self):
        self.add_channel('a', tags=['gaiming'])
        color = db.get_tag_colors()['gaiming']
        self.assertEqual(db.rename_tag('gaiming', 'gaming'), 1)
        self.assertEqual(db.get_channel('a')['tags'], ['gaming'])
        colors = db.get_tag_colors()
        self.assertNotIn('gaiming', colors)
        self.assertEqual(colors['gaming'], color)

    def test_rename_into_existing_tag_merges(self):
        self.add_channel('a', tags=['gaiming', 'gaming'])
        self.add_channel('b', tags=['gaiming'])
        self.add_channel('c', tags=['gaming'])
        gaming_color = db.get_tag_colors()['gaming']
        self.assertEqual(db.rename_tag('gaiming', 'gaming'), 2)
        self.assertEqual(db.get_channel('a')['tags'], ['gaming'])
        self.assertEqual(db.get_channel('b')['tags'], ['gaming'])
        self.assertEqual(db.get_tag_usage_counts(), {'gaming': 3})
        self.assertEqual(db.get_tag_colors()['gaming'], gaming_color)

    def test_delete_tag(self):
        self.add_channel('a', tags=['favorito', 'music'])
        self.add_channel('b', tags=['favorito'])
        self.assertEqual(db.delete_tag('favorito'), 2)
        self.assertEqual(db.get_channel('a')['tags'], ['music'])
        self.assertEqual(db.get_channel('b')['tags'], [])
        self.assertNotIn('favorito', db.get_tag_colors())


class ArchiveTests(AppTestCase):
    def test_archived_channels_keep_data_and_come_back(self):
        self.add_channel('a', tags=['music'], rating=5)
        self.add_channel('b')
        db.archive_channels(['a'])

        self.assertEqual([c['channel_id'] for c in db.get_all_channels()], ['b'])
        self.assertEqual(db.get_all_channel_ids(), {'b'})
        self.assertEqual(db.get_archived_channel_ids(), {'a'})
        self.assertEqual(db.get_tag_usage_counts(), {})

        db.add_or_update_channel('a', 'Canal a', None)  # te volviste a suscribir
        channel = db.get_channel('a')
        self.assertIsNone(channel['archived_at'])
        self.assertEqual(channel['tags'], ['music'])
        self.assertEqual(channel['rating'], 5)

    def test_only_archived_channels_can_be_deleted(self):
        self.add_channel('a')
        self.assertFalse(db.delete_archived_channel('a'))
        db.archive_channels(['a'])
        self.assertTrue(db.delete_archived_channel('a'))
        self.assertIsNone(db.get_channel('a'))

    def test_new_channels_record_when_they_were_added(self):
        self.add_channel('a')
        self.assertTrue(db.get_channel('a')['added_at'])


class BackupTests(AppTestCase):
    def test_export_and_import_roundtrip(self):
        self.add_channel('a', tags=['music'], rating=4)
        self.add_channel('b', tags=['news'])
        backup = db.export_data()

        db.update_channel_tags('a', [])
        db.update_channel_rating('a', None)
        db.delete_tag('news')
        backup['channels'].append({'channel_id': 'desconocido', 'tags': ['x'], 'rating': 3})

        result = db.import_data(backup)
        self.assertEqual(result['updated'], 2)
        self.assertEqual(result['not_found'], 1)
        self.assertEqual(db.get_channel('a')['tags'], ['music'])
        self.assertEqual(db.get_channel('a')['rating'], 4)
        self.assertEqual(db.get_channel('b')['tags'], ['news'])

    def test_import_rejects_unrelated_files(self):
        with self.assertRaises(ValueError):
            db.import_data({'hola': 'mundo'})


class FavoriteVideoTests(AppTestCase):
    def video(self, video_id, published_at='2026-11-20T10:00:00Z', channel_id='a'):
        return {
            'video_id': video_id, 'channel_id': channel_id, 'channel_title': 'Canal', 'title': video_id,
            'published_at': published_at, 'thumbnail_url': None, 'video_url': f'https://youtu.be/{video_id}',
            'duration_text': None,
        }

    def test_seen_mark_survives_new_fetches(self):
        db.add_favorite_videos([self.video('v1'), self.video('v2')])
        db.mark_videos_seen(['v1'])
        db.add_favorite_videos([self.video('v1'), self.video('v3')])
        seen = {v['video_id']: v['seen'] for v in db.get_favorite_video_cache()}
        self.assertEqual(seen, {'v1': True, 'v2': False, 'v3': False})
        self.assertEqual(db.get_favorite_video_cache_count(), 2)

    def test_prune_removes_old_videos_and_non_favorites(self):
        db.add_favorite_videos([
            self.video('viejo', '2026-01-01T00:00:00Z'),
            self.video('nuevo', '2026-11-25T00:00:00Z'),
            self.video('otro', '2026-11-25T00:00:00Z', channel_id='b'),
        ])
        db.prune_favorite_videos('2026-11-01T00:00:00Z', ['a'])
        self.assertEqual([v['video_id'] for v in db.get_favorite_video_cache()], ['nuevo'])


class AutoBackupTests(unittest.TestCase):
    """Respaldo rotativo que se hace al arrancar la app."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._original_name = db.DATABASE_NAME
        db.DATABASE_NAME = os.path.join(self.tmp.name, 'subscriptions.db')
        self.backup_dir = os.path.join(self.tmp.name, 'respaldos')

    def tearDown(self):
        db.DATABASE_NAME = self._original_name
        self.tmp.cleanup()

    def backups(self):
        return sorted(os.listdir(self.backup_dir)) if os.path.isdir(self.backup_dir) else []

    def test_no_database_no_backup(self):
        self.assertIsNone(db.backup_database())
        self.assertEqual(self.backups(), [])

    def test_keeps_only_the_three_newest_and_skips_unchanged(self):
        db.init_db()
        for number in range(1, 5):
            db.add_or_update_channel(f'c{number}', f'Canal {number}', None)
            self.assertIsNotNone(db.backup_database(stamp=f'20260101-00000{number}'))
        # Sin cambios: no hay copia nueva y no se borra ninguna
        self.assertIsNone(db.backup_database(stamp='20260101-000009'))

        self.assertEqual(self.backups(), [
            'subscriptions-20260101-000002.db', 'subscriptions-20260101-000003.db', 'subscriptions-20260101-000004.db',
        ])
        newest = sqlite3.connect(os.path.join(self.backup_dir, self.backups()[-1]))
        self.assertEqual(newest.execute('SELECT COUNT(*) FROM channels').fetchone()[0], 4)
        newest.close()
