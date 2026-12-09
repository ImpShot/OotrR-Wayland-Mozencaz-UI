import _src_path  # noqa: F401  (src on sys.path)
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from oot_rando.pc_port import is_port_process
from oot_rando.tracker import auto_tracker
from oot_rando.tracker.auto_tracker import (find_save_slots, longshot4_save_roots, newest_save,
                                            port_appdata_names, save_roots)


def write_save(folder, slot='slot_00', stamp=None):
    path = Path(folder) / slot / 'progress.sav'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'save')
    if stamp is not None:
        os.utime(path, (stamp, stamp))
    return path


class Longshot4Tests(unittest.TestCase):
    """Longshot 4.x next to 3.2: the new game exe, and saves in %LOCALAPPDATA% profiles."""

    def test_game_exe_is_a_port_process(self):
        exe = 'C:/Users/me/AppData/Local/Longshot/data/versions/8113fa37f374271f/builds/default/longshot-game.exe'
        self.assertTrue(is_port_process(exe))
        self.assertTrue(is_port_process('longshot-game'))         # a native build: no '.exe'
        self.assertTrue(is_port_process('D:/Games/Longshot/longshot.exe'))   # 3.2 still known

    def test_game_exe_saves_as_longshot(self):
        names = port_appdata_names(Path('nowhere'))
        self.assertIn('Longshot', names)
        self.assertNotIn('Longshot-game', names)

    def test_profile_save_roots(self):
        with tempfile.TemporaryDirectory() as tmp:
            profiles = Path(tmp, 'Longshot', 'data', 'profiles')
            (profiles / 'default').mkdir(parents=True)
            (profiles / 'speedrun').mkdir()
            with patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
                self.assertEqual(longshot4_save_roots(), [profiles / 'default' / 'saves',
                                                          profiles / 'speedrun' / 'saves'])
                self.assertIn(profiles / 'default' / 'saves', save_roots())
                self.assertIn(profiles / 'default' / 'saves', auto_tracker.default_port_save_roots())
            with patch.dict(os.environ, {'LOCALAPPDATA': str(Path(tmp, 'missing'))}):
                self.assertEqual(longshot4_save_roots(), [])

    def test_selected_profile_never_follows_the_other_profiles_saves(self):
        with tempfile.TemporaryDirectory() as tmp:
            profiles = Path(tmp, 'Longshot', 'data', 'profiles')
            chosen, other = profiles / 'p-a123', profiles / 'p-b456'
            chosen.mkdir(parents=True)
            (chosen / 'profile.json').write_text('{"v":1}', encoding='utf-8')
            own = write_save(chosen / 'saves' / 'save' / 'player', stamp=1_000_000)
            newer = write_save(other / 'saves' / 'save' / 'player', stamp=2_000_000)
            with patch.dict(os.environ, {'LOCALAPPDATA': tmp, 'APPDATA': str(Path(tmp) / 'Roaming')}):
                self.assertEqual(save_roots(mods=chosen / 'mods'), [chosen / 'saves'])
                self.assertEqual(newest_save(mods=chosen / 'mods'), own)
                self.assertEqual(newest_save(), newer)
                self.assertEqual(auto_tracker.resolve_party_save_root('', chosen / 'mods', newer.parent.parent),
                                 own.parent.parent)

    def test_newest_save_across_3_2_and_4_x(self):
        with tempfile.TemporaryDirectory() as tmp:
            local, roaming = Path(tmp, 'Local'), Path(tmp, 'Roaming')
            old = write_save(roaming / 'Longshot' / 'save' / 'user1', stamp=1_000_000)
            new = write_save(local / 'Longshot' / 'data' / 'profiles' / 'default' / 'saves' / 'save' / 'user1',
                             'slot_01', stamp=2_000_000)
            game = Path(tmp, 'Games', 'Longshot')
            game.mkdir(parents=True)
            with patch.dict(os.environ, {'LOCALAPPDATA': str(local), 'APPDATA': str(roaming)}):
                found = find_save_slots(game)
                self.assertIn(old, found)
                self.assertIn(new, found)
                self.assertEqual(newest_save(game), new)
                self.assertEqual(newest_save(), new)    # no game folder chosen: the 4.x profile still counts


if __name__ == '__main__':
    unittest.main()
