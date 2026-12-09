"""Link's live position (tracker.live_memory.LiveGameData.where), on a fake game memory."""
import _src_path  # noqa: F401
import struct
import unittest

from oot_rando.catalog.hashing import murmur3
from oot_rando.tracker import live_memory as lm
from oot_rando.tracker.live_memory import (
    CURRENT_BANC, GAMEDATA_SLOT, PLAYER_POS, PLAYER_ROT, LiveGameData, LiveUnavailable,
    parse_banc, parse_where, probe_index, type_headers)

HOLDER, MANAGER = 0x90000000, 0x90001000


class FakeMemory:
    """Guest memory as {address: bytes} pieces; reads must fall inside one piece."""
    def __init__(self):
        self.pieces = {}

    def put(self, address, data):
        self.pieces[address] = bytearray(data)

    def attach(self):
        pass

    def close(self):
        pass

    def read(self, guest, size):
        for start, data in self.pieces.items():
            if start <= guest and guest + size <= start + len(data):
                return bytes(data[guest - start:guest - start + size])
        raise LiveUnavailable(f'unmapped {guest:#x}')


def table(keys, size):
    raw = bytearray(size * 8)
    for index, key in enumerate(keys):
        slot = key % size
        while struct.unpack_from('<I', raw, slot * 8)[0]:
            slot = (slot + 1) % size
        struct.pack_into('<II', raw, slot * 8, key, index)
    return raw


def game(pos=(12.5, 3.0, -40.25), rot=1.5, banc=b'LostWood/LostWood_Child'):
    memory = FakeMemory()
    memory.put(GAMEDATA_SLOT, struct.pack('<Q', HOLDER))
    memory.put(HOLDER, struct.pack('<Q', MANAGER))
    header = bytearray(lm.HEADER_AREA)
    # Bools at +16 (must not be used), then one header per type
    types = {16: ([0x11111111], 24, None), 0x200: ([0x22222222, PLAYER_POS], 64, None),
             0x300: ([PLAYER_ROT], 40, None), 0x400: ([0x33333333, 0x44444444, CURRENT_BANC], 264, None)}
    base = 0xA0000000
    for offset, (keys, stride, _) in types.items():
        entries, hashes, size = base, base + 0x10000, 7
        base += 0x20000
        struct.pack_into('<I', header, offset, len(keys))
        struct.pack_into('<QQ', header, offset + 8, entries, hashes)
        struct.pack_into('<I', header, offset + 28, size)
        memory.put(hashes, table(keys, size))
        body = bytearray(stride * len(keys))
        for index, key in enumerate(keys):
            at = index * stride
            if key == PLAYER_POS:
                struct.pack_into('<3f', body, at + 36, *pos)
            elif key == PLAYER_ROT:
                struct.pack_into('<f', body, at + 28, rot)
            elif key == CURRENT_BANC:
                body[at + 116:at + 116 + len(banc) + 1] = banc + b'\0'
        memory.put(entries, body)
    memory.put(MANAGER, header)
    return memory


class Hashes(unittest.TestCase):
    def test_names(self):
        self.assertEqual(murmur3('Player_Pos_For_Map'), PLAYER_POS)
        self.assertEqual(murmur3('Player_Rot_For_Map'), PLAYER_ROT)
        self.assertEqual(murmur3('Sequence_CurrentBanc'), CURRENT_BANC)


class Pure(unittest.TestCase):
    def test_banc(self):
        self.assertEqual(parse_banc(b'Field/HyruleField\0junk'), 'Field/HyruleField')
        self.assertIsNone(parse_banc(b'\0'))
        self.assertIsNone(parse_banc(b'\xff\xfe garbage\0'))

    def test_where_map_name(self):
        where = parse_where({CURRENT_BANC: b'LostWood/LostWood_Child\0'})
        self.assertEqual(where['map'], 'LostWood_Child')
        self.assertIsNone(where['pos'])

    def test_bad_position(self):
        self.assertIsNone(parse_where({PLAYER_POS: struct.pack('<3f', float('nan'), 0, 0)})['pos'])

    def test_probe(self):
        raw = table([5, 12, 19], 7)       # all three collide on slot 5
        read = lambda n: bytes(raw[n * 8:n * 8 + 8])
        self.assertEqual(probe_index(read, 7, 19), 2)
        self.assertIsNone(probe_index(read, 7, 26))

    def test_headers_skip_empty(self):
        self.assertEqual(type_headers(bytes(64)), [])


class Live(unittest.TestCase):
    def test_where(self):
        where = LiveGameData(game()).where()
        self.assertEqual(where['pos'], (12.5, 3.0, -40.25))
        self.assertEqual(where['rot'], 1.5)
        self.assertEqual(where['banc'], 'LostWood/LostWood_Child')
        self.assertEqual(where['map'], 'LostWood_Child')

    def test_follows_link(self):
        memory = game()
        data = LiveGameData(memory)
        data.where()
        moved = game(pos=(1.0, 2.0, 3.0), banc=b'Field/HyruleField')
        memory.pieces = moved.pieces   # same addresses: the cached entries are re-read
        self.assertEqual(data.where()['pos'], (1.0, 2.0, 3.0))
        self.assertEqual(data.where()['map'], 'HyruleField')

    def test_any_string64(self):
        self.assertEqual(LiveGameData(game()).strings([CURRENT_BANC, 0x12345678]),
                         {CURRENT_BANC: 'LostWood/LostWood_Child', 0x12345678: None})

    def test_not_loaded(self):
        memory = FakeMemory()
        memory.put(GAMEDATA_SLOT, struct.pack('<Q', 0))
        with self.assertRaises(LiveUnavailable):
            LiveGameData(memory).where()


if __name__ == '__main__':
    unittest.main()
