"""Tests for XLNK call key CRC32 repair on hex-edited character mod ELink2 tables."""
import _src_path  # noqa: F401  (src on sys.path)
import struct
import unittest
import zlib

from oot_rando.formats import xlink
from oot_rando.patching import fake_traps


def _make_minimal_xlink(users_spec):
    name_offsets = {}
    name_blob = bytearray()

    def _intern(s):
        b = s.encode('utf-8')
        if b not in name_offsets:
            name_offsets[b] = len(name_blob)
            name_blob.extend(b + b'\x00')
        return name_offsets[b]

    for uname, calls in users_spec.items():
        _intern(uname)
        for key, _fl, _pa, _sw in calls:
            _intern(key)

    sorted_users = sorted(users_spec.items(), key=lambda kv: zlib.crc32(kv[0].encode('utf-8')))
    user_count = len(sorted_users)
    hashes = [zlib.crc32(u.encode('utf-8')) for u, _ in sorted_users]
    offset_table = xlink._align(xlink.USER_HASHES + 4 * user_count, 8)
    param_def_pos = offset_table + 8 * user_count
    users_start = xlink._align(param_def_pos + 8, 8)

    user_blobs = []
    user_offsets = []
    cur_pos = users_start
    guid_seq = 1000

    for _uname, calls in sorted_users:
        user_offsets.append(cur_pos)
        call_count = len(calls)
        sorted_indices = sorted(range(call_count), key=lambda idx: calls[idx][0].encode('utf-8'))
        containers = bytearray()
        call_records = []
        asset_count = 0
        for key, flags, parent_idx, sw_children in calls:
            guid_seq += 1
            n_off = _intern(key)
            k_crc = zlib.crc32(key.encode('utf-8'))
            if flags & xlink.CONTAINER_FLAG:
                first_c, last_c = sw_children or (0, 0)
                c_off = len(containers)
                raw_sw = bytearray(xlink.CONTAINER_SIZES[xlink.SWITCH])
                struct.pack_into('<Iii', raw_sw, 0, xlink.SWITCH, first_c, last_c)
                containers.extend(raw_sw)
                asset_idx, param_or_cont = -1, c_off
            else:
                asset_idx, asset_count, param_or_cont = asset_count, asset_count + 1, 0
            call_records.append(
                xlink.CALL.pack(
                    n_off, asset_idx, flags, 1, parent_idx, guid_seq, k_crc, 0, param_or_cont, xlink.NO_CONDITION
                )
            )

        sorted_bytes = struct.pack(f'<{call_count}H', *sorted_indices)
        pad_sorted = bytes(
            xlink._align(xlink.USER_HEADER.size + len(sorted_bytes), 4)
            - (xlink.USER_HEADER.size + len(sorted_bytes))
        )
        head_len = xlink.USER_HEADER.size + len(sorted_bytes) + len(pad_sorted) + xlink.CALL.size * call_count
        cont_pad = bytes((-(head_len + len(containers))) % 8)
        trigger_rel = head_len + len(containers) + len(cont_pad)
        hdr = xlink.USER_HEADER.pack(0, 0, 0, call_count, asset_count, 0, 0, 0, 0, 0, 0, 0, trigger_rel)
        ublob = hdr + sorted_bytes + pad_sorted + b''.join(call_records) + bytes(containers) + cont_pad
        user_blobs.append(ublob)
        cur_pos += len(ublob)

    cond_pos = cur_pos
    name_pos = cond_pos + 8
    out = bytearray(users_start)
    out[:4] = b'XLNK'
    struct.pack_into('<I', out, 8, 0x24)
    struct.pack_into('<I', out, xlink.USER_COUNT, user_count)
    struct.pack_into('<QQ', out, xlink.CONDITION_POS, cond_pos, name_pos)
    struct.pack_into(f'<{user_count}I', out, xlink.USER_HASHES, *hashes)
    struct.pack_into(f'<{user_count}Q', out, offset_table, *user_offsets)
    struct.pack_into('<II', out, param_def_pos, 0, 0)
    for ub in user_blobs:
        out.extend(ub)
    out.extend(b'\x00' * 8)
    out.extend(name_blob)
    out.extend(bytes((-len(out)) % 8))
    struct.pack_into('<I', out, 4, len(out))
    return bytes(out)


class XlinkCallHashRepairTests(unittest.TestCase):
    def test_repair_call_hashes_leaves_valid_xlink_unchanged(self):
        clean = _make_minimal_xlink(
            {
                'Player': [('Condition_Frozen', 0, -1, None), ('NayruLove', 0, -1, None)],
            }
        )
        self.assertEqual(xlink.repair_call_hashes(clean), clean)
        self.assertEqual(xlink.repair_call_hashes(b'NOPE'), b'NOPE')

    def test_child_ice_shell_heals_swapped_call_hashes_from_hex_edited_mods(self):
        clean = _make_minimal_xlink(
            {
                'Player': [
                    ('Condition_Frozen', 0, -1, None),
                    ('Condition_Frozen_End', 0, -1, None),
                    ('NayruLove', 0, -1, None),
                    ('激化中のオーラ', 0, -1, None),
                ],
                'Player_Adult': [
                    ('Condition_Frozen', xlink.CONTAINER_FLAG, -1, (1, 1)),
                    ('全身凍結', xlink.CONTAINER_FLAG, 0, (2, 2)),
                    ('Pose_Wait', 0, 1, None),
                    ('Condition_Frozen_End', 0, -1, None),
                ],
            }
        )
        corrupted = bytearray(clean)
        xl = xlink.Xlink(clean)
        p_start = xl.offsets[xl.hashes.index(zlib.crc32(b'Player'))]
        hdr = xlink.USER_HEADER.unpack_from(corrupted, p_start)
        sorted_pos = p_start + xlink.USER_HEADER.size + 8 * hdr[1] + 4 * xl.user_params
        call_pos = p_start + xlink._align(sorted_pos + 2 * hdr[3] - p_start, 4)
        crc_a = struct.unpack_from('<I', corrupted, call_pos + 2 * xlink.CALL.size + 24)[0]
        crc_b = struct.unpack_from('<I', corrupted, call_pos + 3 * xlink.CALL.size + 24)[0]
        struct.pack_into('<I', corrupted, call_pos + 2 * xlink.CALL.size + 24, crc_b)
        struct.pack_into('<I', corrupted, call_pos + 3 * xlink.CALL.size + 24, crc_a)

        with self.assertRaises(ValueError):
            xlink.Xlink(bytes(corrupted)).user('Player')

        patched = fake_traps.child_ice_shell(bytes(corrupted))
        player = xlink.Xlink(patched).user('Player')
        self.assertGreater(len(player.tree(player.top_call('Condition_Frozen'))), 1)


if __name__ == '__main__':
    unittest.main()
