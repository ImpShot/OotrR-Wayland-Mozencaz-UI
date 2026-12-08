"""Effect/sound link files (XLNK: ``ELink2/*.belnk``, ``SLink2/*.bslnk``), layout version 0x24.

Only what grafting one call tree from a user into another needs is decoded
(verified on the game's ``elink2.Product.110.belnk``, 27/11; general layout after
the xlink2 project by dt-12345 and the Nintendo-File-Formats wiki):

* header: user count at 0x48, condition table and name table positions at 0x50 and
  0x58 (absolute), user CRC32 name hashes at 0x60 (sorted), then one u64 absolute
  offset per user (8-aligned); the parameter define table follows (its u32 at +4 is
  the number of user parameters every user stores);
* user: 0x38-byte header (``USER_HEADER``: call table and asset counts, trigger table
  position relative to the user), local property name pointers (u64), user parameters
  (u32 each), the call indices sorted by key name (u16, 4-aligned), the call tables
  (0x30 bytes, ``CALL``), the containers (offsets relative to their area), then the
  triggers, which refer to calls by their offset in the call table;
* call: key name (name table offset), asset index (-1 for a container), flags (bit 0:
  container), emit count, parent call index, GUID, CRC32 of the key, then the asset
  parameter offset (global table; container area for a container) and the condition
  offset (global table, 0xffffffff for none);
* container: type (0 switch, 3 blend, 5 grid...), first and last child call indices,
  then type data; a grid ends with its cells, call indices (-1: empty).

Names, asset parameters and conditions are shared tables: a grafted call keeps the
source offsets, so only the target user grows. Users after it move, as do the
condition and name tables.
"""
import struct
import zlib

USER_COUNT, CONDITION_POS, NAME_POS, USER_HASHES = 0x48, 0x50, 0x58, 0x60
USER_HEADER = struct.Struct('<IHH9I4xQ')
CALL = struct.Struct('<QhHiiIIIQQ')
CONTAINER_FLAG = 1
NO_CONDITION = 0xffffffff
SWITCH, BLEND, GRID = 0, 3, 5
CONTAINER_SIZES = {SWITCH: 0x20, BLEND: 0x10, 4: 0x10, 6: 0x10}   # random kinds are counted apart
GRID_HEAD = 0x28


def _align(value, alignment):
    return -(-value // alignment) * alignment


class Xlink:
    """Users of an XLNK file, by name hash."""

    def __init__(self, data):
        if data[:4] != b'XLNK' or struct.unpack_from('<I', data, 8)[0] != 0x24:
            raise ValueError('XLNK version 0x24 expected.')
        self.data = bytes(data)
        count = struct.unpack_from('<I', data, USER_COUNT)[0]
        self.hashes = struct.unpack_from(f'<{count}I', data, USER_HASHES)
        self.offset_table = _align(USER_HASHES + 4 * count, 8)
        self.offsets = struct.unpack_from(f'<{count}Q', data, self.offset_table)
        self.condition_pos, self.name_pos = struct.unpack_from('<QQ', data, CONDITION_POS)
        self.user_params = struct.unpack_from('<I', data, self.offset_table + 8 * count + 4)[0]
        ends = sorted(self.offsets) + [self.condition_pos]
        self.ends = {start: ends[i + 1] for i, start in enumerate(ends[:-1])}

    def name(self, offset):
        start = self.name_pos + offset
        return self.data[start:self.data.index(b'\0', start)]

    def user(self, name):
        key = zlib.crc32(name.encode())
        if key not in self.hashes:
            raise KeyError(f'XLNK user {name} not found.')
        start = self.offsets[self.hashes.index(key)]
        return User(self, start, self.ends[start])


class User:
    """One user: header counts, calls, raw container and trigger areas."""

    def __init__(self, xlink, start, end):
        data = self.data = xlink.data
        self.xlink, self.start, self.end = xlink, start, end
        self.header = list(USER_HEADER.unpack_from(data, start))
        locals_count, calls = self.header[1], self.header[3]
        params = start + USER_HEADER.size + 8 * locals_count
        sorted_pos = params + 4 * xlink.user_params
        self.prefix = data[start + USER_HEADER.size:sorted_pos]
        self.sorted = list(struct.unpack_from(f'<{calls}H', data, sorted_pos))
        call_pos = start + _align(sorted_pos + 2 * calls - start, 4)
        self.calls = [list(CALL.unpack_from(data, call_pos + i * CALL.size)) for i in range(calls)]
        self.container_pos = call_pos + CALL.size * calls
        trigger_pos = start + self.header[-1]
        self.containers = data[self.container_pos:trigger_pos]
        self.triggers = data[trigger_pos:end]
        for i, call in enumerate(self.calls):
            if call[6] != zlib.crc32(xlink.name(call[0])):
                raise ValueError(f'XLNK call {i} of user at {start:#x}: key hash mismatch.')

    def key(self, index):
        return self.xlink.name(self.calls[index][0])

    def top_call(self, key):
        found = [i for i, call in enumerate(self.calls) if call[4] == -1 and self.key(i) == key.encode()]
        if len(found) != 1:
            raise ValueError(f'Expected one top-level XLNK call {key}, found {len(found)}.')
        return found[0]

    def container(self, index):
        """(type, first child, last child, raw bytes) of a container call."""
        offset = self.calls[index][8]
        kind, first, last = struct.unpack_from('<Iii', self.containers, offset)
        if kind == GRID:
            rows, columns = self.containers[offset + 0x26], self.containers[offset + 0x27]
            size = GRID_HEAD + 4 * (rows + columns + rows * columns)
        elif kind in CONTAINER_SIZES:
            size = CONTAINER_SIZES[kind]
        else:
            raise ValueError(f'Unsupported XLNK container type {kind}.')
        return kind, first, last, bytearray(self.containers[offset:offset + size])

    def children(self, index):
        if not self.calls[index][2] & CONTAINER_FLAG:
            return []
        _, first, last, _ = self.container(index)
        for child in range(first, last + 1):
            if self.calls[child][4] != index:
                raise ValueError(f'XLNK call {child} is not a child of {index}.')
        return list(range(first, last + 1))

    def find(self, path):
        """Call at ``path``: a top-level key, then one child key per level."""
        index = self.top_call(path[0])
        for key in path[1:]:
            found = [child for child in self.children(index) if self.key(child) == key.encode()]
            if len(found) != 1:
                raise ValueError(f'Expected one XLNK call {key} under {path[0]}, found {len(found)}.')
            index = found[0]
        return index

    def tree(self, index):
        """Calls under ``index`` (itself first), each container's children in a row."""
        order = [index]
        for call in order:
            order.extend(self.children(call))
        return order

    def build(self):
        """The user's bytes, triggers last."""
        out = bytearray(USER_HEADER.pack(*self.header))
        out += self.prefix
        out += struct.pack(f'<{len(self.sorted)}H', *self.sorted)
        out += bytes(_align(len(out), 4) - len(out))
        for call in self.calls:
            out += CALL.pack(*call)
        out += self.containers
        out += self.triggers
        return bytes(out)


def graft_call(data, source, target, key, source_path=None, reseed_guids=False):
    """``data`` where ``target``'s top-level call ``key`` plays a tree of ``source``.

    The tree is ``source``'s call at ``source_path`` (default: its own ``key``). It is
    copied (containers and assets) into the target call, which keeps its key, GUID
    and lack of condition (its triggers refer to it by position). The descendants are
    appended to the target's calls."""
    xlink = Xlink(data)
    src, dst = xlink.user(source), xlink.user(target)
    root, slot = src.find(source_path or (key,)), dst.top_call(key)
    order = src.tree(root)
    new_index = {root: slot}
    for call in order[1:]:
        new_index[call] = len(dst.calls) + len(new_index) - 1
    guids = {call[5] for call in dst.calls}
    free_assets = [dst.calls[slot][1]] if dst.calls[slot][1] >= 0 else []
    assets = dst.header[4]
    containers = bytearray(dst.containers)
    added = []
    for call in order:
        record = list(src.calls[call])
        if call == root:
            record[0], record[5], record[6] = dst.calls[slot][0], dst.calls[slot][5], dst.calls[slot][6]
            record[9] = NO_CONDITION
        elif reseed_guids:
            salt = 0
            while True:
                candidate = zlib.crc32(f'{target}/{key}/{call}/{record[5]:08x}/{salt}'.encode())
                if candidate and candidate not in guids:
                    record[5] = candidate
                    guids.add(candidate)
                    break
                salt += 1
        elif record[5] in guids:
            raise ValueError(f'XLNK GUID {record[5]:#x} already used by {target}.')
        record[4] = new_index[record[4]] if call != root else -1
        if record[2] & CONTAINER_FLAG:
            kind, first, last, raw = src.container(call)
            if kind not in CONTAINER_SIZES and kind != GRID:
                raise ValueError(f'Unsupported XLNK container type {kind}.')
            struct.pack_into('<ii', raw, 4, new_index[first], new_index[last])
            if kind == GRID:
                rows, columns = raw[0x26], raw[0x27]
                cells = GRID_HEAD + 4 * (rows + columns)
                for cell in range(rows * columns):
                    value = struct.unpack_from('<i', raw, cells + 4 * cell)[0]
                    if value >= 0:
                        struct.pack_into('<i', raw, cells + 4 * cell, new_index[value])
            containers += bytes(_align(len(containers), 4) - len(containers))
            record[8] = len(containers)
            containers += raw
        else:
            if free_assets:
                record[1] = free_assets.pop()
            else:
                record[1], assets = assets, assets + 1
        if call == root:
            dst.calls[slot] = record
        else:
            added.append(record)
    dst.calls += added
    dst.header[3], dst.header[4] = len(dst.calls), assets
    old_size = dst.end - dst.start
    order_by_key = dst.sorted + list(range(len(dst.calls) - len(added), len(dst.calls)))
    dst.sorted = sorted(order_by_key, key=_key_of(dst))   # stable: ties keep their order
    head = len(dst.build()) - len(dst.containers) - len(dst.triggers)
    trigger_pos = head + len(containers)
    # Same alignment as before for the triggers and everything after the user.
    containers += bytes((dst.header[-1] - trigger_pos) % 8)
    dst.containers = bytes(containers)
    dst.header[-1] = head + len(dst.containers)
    user = dst.build()
    delta = len(user) - old_size
    if delta % 8:
        raise ValueError('XLNK user grew by an unaligned size.')
    out = bytearray(data[:dst.start] + user + data[dst.end:])
    struct.pack_into('<I', out, 4, struct.unpack_from('<I', out, 4)[0] + delta)
    struct.pack_into('<QQ', out, CONDITION_POS, xlink.condition_pos + delta, xlink.name_pos + delta)
    offsets = [offset + delta if offset > dst.start else offset for offset in xlink.offsets]
    struct.pack_into(f'<{len(offsets)}Q', out, xlink.offset_table, *offsets)
    return bytes(out)


def clone_user(data, source, new_name):
    """Return ``data`` with a new XLNK user ``new_name`` cloned from ``source``."""
    xlink = Xlink(data)
    new_hash = zlib.crc32(new_name.encode())
    if new_hash in xlink.hashes:
        raise ValueError(f'XLNK user {new_name} already exists.')
    src = xlink.user(source)
    user_bytes = data[src.start:src.end]
    if len(user_bytes) % 8:
        raise ValueError(f'XLNK user {source} has unaligned size.')

    count = len(xlink.hashes)
    new_count = count + 1
    old_after_table = xlink.offset_table + 8 * count
    new_offset_table = _align(USER_HASHES + 4 * new_count, 8)
    new_after_table = new_offset_table + 8 * new_count
    header_delta = new_after_table - old_after_table

    # Append the cloned user right before the condition table; keep hash table sorted.
    new_user_offset = xlink.condition_pos + header_delta
    pairs = sorted(
        [(h, off + header_delta) for h, off in zip(xlink.hashes, xlink.offsets)]
        + [(new_hash, new_user_offset)]
    )
    new_hashes = [p[0] for p in pairs]
    new_offsets = [p[1] for p in pairs]

    head = bytearray(data[:USER_HASHES])
    total_delta = header_delta + len(user_bytes)
    struct.pack_into('<I', head, 4, struct.unpack_from('<I', head, 4)[0] + total_delta)
    for pos_off in (0x18, 0x20, 0x40):
        val = struct.unpack_from('<Q', head, pos_off)[0]
        if val:
            struct.pack_into('<Q', head, pos_off, val + header_delta)
    struct.pack_into('<I', head, USER_COUNT, new_count)
    struct.pack_into('<QQ', head, CONDITION_POS,
                     xlink.condition_pos + total_delta, xlink.name_pos + total_delta)

    out = bytearray(head)
    out.extend(struct.pack(f'<{new_count}I', *new_hashes))
    out.extend(bytes(new_offset_table - len(out)))
    out.extend(struct.pack(f'<{new_count}Q', *new_offsets))
    out.extend(data[old_after_table:xlink.condition_pos])
    out.extend(user_bytes)
    out.extend(data[xlink.condition_pos:])
    return bytes(out)


def _key_of(user):
    keys = {}

    def key(index):
        if index not in keys:
            keys[index] = user.key(index)
        return keys[index]
    return key


def call_tree(data, user, path):
    """``[(key, flags, emit count, asset params, condition, container type, depth)]`` of a call tree.

    The tree of the call at ``path`` (see :meth:`User.find`), its root without key and
    condition: comparable across users and grafts (no indices)."""
    target = Xlink(data).user(user)
    root = target.find(path)
    depth = {root: 0}
    rows = []
    for call in target.tree(root):
        record = target.calls[call]
        for child in target.children(call):
            depth[child] = depth[call] + 1
        kind = target.container(call)[0] if record[2] & CONTAINER_FLAG else None
        params = None if kind is not None else record[8]
        if call == root:
            rows.append((None, record[2], record[3], params, None, kind, 0))
        else:
            rows.append((target.key(call), record[2], record[3], params, record[9], kind, depth[call]))
    return rows


def _param_layout(data, xl):
    """Locate ``AssetParamTable``, ``DirectValueTable``, and float parameter bits in XLNK v0x24."""
    magic, data_size, version, num_res_param, num_res_asset_param, _num_trig = struct.unpack_from('<4s5I', data, 0)
    if magic != b'XLNK' or version != 0x24 or data_size != len(data):
        raise ValueError('Unexpected XLNK v0x24 header layout.')
    trig_pos, local_prop_pos = struct.unpack_from('<QQ', data, 0x18)
    num_lpn, num_lpe, num_direct = struct.unpack_from('<3I', data, 0x28)
    ex_pos = struct.unpack_from('<Q', data, 0x40)[0]

    pdef_pos = xl.offset_table + 8 * len(xl.offsets)
    pdef_size, n_user, n_asset, _n_user_asset, n_trig = struct.unpack_from('<5I', data, pdef_pos)
    total_defs = n_user + n_asset + n_trig
    str_base = pdef_pos + 24 + 24 * total_defs
    float_bits = {}
    for bit in range(n_asset):
        noff, ptype, _pad, _defval = struct.unpack_from('<QIIQ', data, pdef_pos + 24 + 24 * (n_user + bit))
        if ptype == 1:
            s = str_base + noff
            name = data[s:data.index(b'\0', s)].decode('ascii', 'replace')
            float_bits[name] = bit
    if 'Scale' not in float_bits:
        raise ValueError('XLNK Scale float asset parameter definition not found.')

    ap_base = pdef_pos + pdef_size
    direct_pos = local_prop_pos + 8 * (num_lpn + num_lpe)
    return {
        'num_res_param': num_res_param,
        'num_res_asset_param': num_res_asset_param,
        'ap_base': ap_base,
        'trig_pos': trig_pos,
        'local_prop_pos': local_prop_pos,
        'direct_pos': direct_pos,
        'num_direct': num_direct,
        'ex_pos': ex_pos,
        'scale_bit': float_bits['Scale'],
        'float_bits': float_bits,
    }


def call_structure(data, user, path, strip_params=('Scale',)):
    """``call_tree`` with each leaf's ``AssetParam`` normalized by stripping ``strip_params``.

    Preserves the emitter call identity while allowing comparisons across parameter-tuned
    copies of the same call tree.
    """
    xl = Xlink(data)
    lay = _param_layout(data, xl)
    ap_base, float_bits = lay['ap_base'], lay['float_bits']
    strip_bits = sorted((float_bits[name] for name in strip_params if name in float_bits), reverse=True)
    rows = []
    for k, flags, emit, params, cond, kind, depth in call_tree(data, user, path):
        if params is None:
            norm_ap = None
        else:
            pos = ap_base + params
            mask = struct.unpack_from('<Q', data, pos)[0]
            bits = mask.bit_count()
            vals = list(struct.unpack_from(f'<{bits}I', data, pos + 8))
            for bit in strip_bits:
                if mask & (1 << bit):
                    pos_idx = (mask & ((1 << bit) - 1)).bit_count()
                    vals.pop(pos_idx)
                    mask &= ~(1 << bit)
            norm_ap = (mask, tuple(vals))
        rows.append((k, flags, emit, norm_ap, cond, kind, depth))
    return rows


def leaf_float_params(data, user, path, names):
    """``[(key_bytes, {name: float_or_None})]`` for every leaf asset call under ``(user, path)``."""
    xl = Xlink(data)
    lay = _param_layout(data, xl)
    ap_base, direct_pos, float_bits = lay['ap_base'], lay['direct_pos'], lay['float_bits']
    bit_for = {}
    for name in names:
        if name not in float_bits:
            raise ValueError(f'XLNK float asset parameter {name!r} not found.')
        bit_for[name] = float_bits[name]
    u = xl.user(user)
    root = u.find(path)
    out = []
    for c in u.tree(root):
        rec = u.calls[c]
        if rec[2] & CONTAINER_FLAG:
            continue
        pos = ap_base + rec[8]
        mask = struct.unpack_from('<Q', data, pos)[0]
        found = {}
        for name, bit in bit_for.items():
            if mask & (1 << bit):
                idx_in_ap = (mask & ((1 << bit) - 1)).bit_count()
                pv = struct.unpack_from('<I', data, pos + 8 + 4 * idx_in_ap)[0]
                rtype, vidx = pv >> 24, pv & 0xFFFFFF
                if rtype != 0:
                    raise ValueError(f'Unsupported non-direct {name} reference type {rtype}.')
                found[name] = struct.unpack_from('<f', data, direct_pos + 4 * vidx)[0]
            else:
                found[name] = None
        out.append((u.key(c), found))
    return out


def leaf_scales(data, user, path):
    """``[(key_bytes, scale_or_None)]`` for every leaf asset call under ``(user, path)``."""
    return [(k, vals['Scale']) for k, vals in leaf_float_params(data, user, path, ('Scale',))]


def set_call_float_params(data, user, paths, params, *, multiply=True):
    """Set or multiply float asset parameters on every leaf call under ``paths`` of ``user``.

    Appends cloned ``AssetParam`` records and any new float entries to ``DirectValueTable``
    with 8-byte-aligned section deltas so all other users, conditions, and names stay intact.
    When ``multiply`` is True, existing values are multiplied by the given factor and unset
    parameters receive the factor directly (matching default 1.0 multiplicative parameters
    such as ``Scale``, ``Alpha``, ``Red``, ``Green``, ``Blue``, ``EmissionRate``, and
    ``EmissionScale``).
    """
    if not params:
        return bytes(data)
    xl = Xlink(data)
    lay = _param_layout(data, xl)
    ap_base = lay['ap_base']
    trig_pos = lay['trig_pos']
    local_prop_pos = lay['local_prop_pos']
    direct_pos = lay['direct_pos']
    num_direct = lay['num_direct']
    float_bits = lay['float_bits']

    resolved_params = []
    for name, value in params.items():
        if name not in float_bits:
            raise ValueError(f'XLNK float asset parameter {name!r} not found.')
        resolved_params.append((float_bits[name], name, float(value)))
    resolved_params.sort(key=lambda item: item[0])

    u = xl.user(user)
    leaf_indices = []
    seen_leaves = set()
    for path in paths:
        root = u.find(path)
        for c in u.tree(root):
            if not (u.calls[c][2] & CONTAINER_FLAG) and c not in seen_leaves:
                seen_leaves.add(c)
                leaf_indices.append(c)
    if not leaf_indices:
        return bytes(data)

    direct_u32s = list(struct.unpack_from(f'<{num_direct}I', data, direct_pos))
    direct_index_by_u32 = {}
    for idx, u32_val in enumerate(direct_u32s):
        direct_index_by_u32.setdefault(u32_val, idx)
    added_direct_u32s = []

    def resolve_float_index(fval):
        u32_val = struct.unpack('<I', struct.pack('<f', float(fval)))[0]
        if u32_val in direct_index_by_u32:
            return direct_index_by_u32[u32_val]
        new_idx = num_direct + len(added_direct_u32s)
        added_direct_u32s.append(u32_val)
        direct_index_by_u32[u32_val] = new_idx
        return new_idx

    added_ap = bytearray()
    added_ap_count = 0
    added_param_values = 0
    new_off_by_old = {}

    for c in leaf_indices:
        orig_off = u.calls[c][8]
        if orig_off not in new_off_by_old:
            pos = ap_base + orig_off
            mask = struct.unpack_from('<Q', data, pos)[0]
            bits = mask.bit_count()
            vals = list(struct.unpack_from(f'<{bits}I', data, pos + 8))
            new_mask = mask
            new_vals = list(vals)
            for bit, name, fval in resolved_params:
                pos_idx = (new_mask & ((1 << bit) - 1)).bit_count()
                if new_mask & (1 << bit):
                    pv = new_vals[pos_idx]
                    rtype, vidx = pv >> 24, pv & 0xFFFFFF
                    if rtype != 0:
                        raise ValueError(f'Unsupported non-direct {name} reference type {rtype}.')
                    if multiply:
                        base_val = struct.unpack_from('<f', data, direct_pos + 4 * vidx)[0]
                        target_val = base_val * fval
                    else:
                        target_val = fval
                    new_vals[pos_idx] = resolve_float_index(target_val)
                else:
                    dv_idx = resolve_float_index(fval)
                    new_mask |= (1 << bit)
                    new_vals = new_vals[:pos_idx] + [dv_idx] + new_vals[pos_idx:]

            new_off = (trig_pos - ap_base) + len(added_ap)
            added_ap += struct.pack(f'<Q{len(new_vals)}I', new_mask, *new_vals)
            added_ap_count += 1
            added_param_values += len(new_vals)
            new_off_by_old[orig_off] = new_off
        u.calls[c][8] = new_off_by_old[orig_off]

    if len(added_ap) % 8 == 4:
        added_ap += struct.pack('<QI', 1, 0)
        added_ap_count += 1
        added_param_values += 1
    if (4 * len(added_direct_u32s)) % 8 == 4:
        added_direct_u32s.append(0)

    user_bytes = u.build()
    if len(user_bytes) != u.end - u.start:
        raise ValueError('XLNK user size changed unexpectedly while updating AssetParam offsets.')

    direct_end = direct_pos + 4 * num_direct
    added_dv_bytes = struct.pack(f'<{len(added_direct_u32s)}I', *added_direct_u32s) if added_direct_u32s else b''
    out = bytearray()
    out += data[:trig_pos]
    out += added_ap
    out += data[trig_pos:direct_end]
    out += added_dv_bytes
    out += data[direct_end:u.start]
    out += user_bytes
    out += data[u.end:]

    ap_delta = len(added_ap)
    dv_delta = len(added_dv_bytes)
    total_delta = ap_delta + dv_delta
    if ap_delta % 8 or dv_delta % 8:
        raise ValueError('Unaligned XLNK AssetParam / DirectValue growth.')

    struct.pack_into('<I', out, 0x04, len(out))
    struct.pack_into('<II', out, 0x0C, lay['num_res_param'] + added_param_values, lay['num_res_asset_param'] + added_ap_count)
    struct.pack_into('<QQ', out, 0x18, trig_pos + ap_delta, local_prop_pos + ap_delta)
    struct.pack_into('<I', out, 0x30, num_direct + len(added_direct_u32s))
    struct.pack_into('<Q', out, 0x40, lay['ex_pos'] + total_delta)
    struct.pack_into('<QQ', out, CONDITION_POS, xl.condition_pos + total_delta, xl.name_pos + total_delta)
    offsets = [off + total_delta for off in xl.offsets]
    struct.pack_into(f'<{len(offsets)}Q', out, xl.offset_table, *offsets)
    return bytes(out)


def scale_calls(data, user, paths, factor):
    """Multiply the ``Scale`` asset parameter of every leaf call under ``paths`` of ``user`` by ``factor``."""
    return set_call_float_params(data, user, paths, {'Scale': factor}, multiply=True)


def scale_call_tree(data, user, path, factor):
    """Multiply the ``Scale`` asset parameter of every leaf call under ``(user, path)`` by ``factor``."""
    return scale_calls(data, user, (path,), factor)


def repair_call_hashes(data):
    """Return ``data`` with stale call key CRC32s (``call[6]``) recomputed from the name table.

    Hex-edited XLNK mods (such as Playable Dark Link's ``ELink2``) sometimes edit or swap
    call key offsets without updating ``call[6]``, which otherwise raises in :class:`User`
    when grafting effects."""
    if len(data) < USER_HASHES or data[:4] != b'XLNK' or struct.unpack_from('<I', data, 8)[0] != 0x24:
        return bytes(data)
    buf = bytearray(data)
    count = struct.unpack_from('<I', buf, USER_COUNT)[0]
    offset_table = _align(USER_HASHES + 4 * count, 8)
    offsets = struct.unpack_from(f'<{count}Q', buf, offset_table)
    _cond_pos, name_pos = struct.unpack_from('<QQ', buf, CONDITION_POS)
    user_params = struct.unpack_from('<I', buf, offset_table + 8 * count + 4)[0]
    changed = False
    for start in offsets:
        hdr = USER_HEADER.unpack_from(buf, start)
        locals_count, calls = hdr[1], hdr[3]
        sorted_pos = start + USER_HEADER.size + 8 * locals_count + 4 * user_params
        call_pos = start + _align(sorted_pos + 2 * calls - start, 4)
        user_changed = False
        names = []
        for i in range(calls):
            c_off = call_pos + i * CALL.size
            name_off = struct.unpack_from('<Q', buf, c_off)[0]
            n_start = name_pos + name_off
            n_end = buf.index(b'\0', n_start)
            key_bytes = bytes(buf[n_start:n_end])
            names.append(key_bytes)
            actual_crc = zlib.crc32(key_bytes)
            if struct.unpack_from('<I', buf, c_off + 24)[0] != actual_crc:
                struct.pack_into('<I', buf, c_off + 24, actual_crc)
                user_changed = True
                changed = True
        if user_changed and calls:
            cur_sorted = list(struct.unpack_from(f'<{calls}H', buf, sorted_pos))
            resorted = sorted(cur_sorted, key=lambda idx: names[idx])
            if resorted != cur_sorted:
                struct.pack_into(f'<{calls}H', buf, sorted_pos, *resorted)
    return bytes(buf) if changed else bytes(data)
