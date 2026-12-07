"""Native Ounce BFRES v10.4.0 model builder and compact mesh codec.

Switch Toolbox exports BFRES previews with local shader parameter strings
(``ExternalFlags = 0x100``), unaligned/overlapping GPU buffer sections, embedded
textures/animations, and simplified 1-texture preview materials. Every model
loaded by the Ocarina of Time remake (BFRES 10.4.0) uses ``ExternalFlags = 0x2``
(``Shader/ExternalBinaryString.bfres`` keys), ``0x100``-aligned GPU index and
vertex pools, a 6-section ``_RLT`` relocation table, and the game's multi-texture
PBR ``FMAT`` materials.

This module stores custom 3D item/soul geometry in a compact pure-mesh binary
(``RMSH``, containing no game shaders, skeletons, animations or native textures)
and assembles a native BFRES 10.4.0 file at generation time by grafting ``FSKL``
(skeleton) and ``FMAT`` (PBR materials) sub-graphs from the local game's own
BFRES files.
"""
import math
import struct

MESH_MAGIC = b'RMSH\x01\x00\x00\x00'
ATTR_SIZES = {
    0x0201: 1, 0x0202: 1, 0x0203: 1, 0x0204: 1,
    0x0901: 2, 0x0902: 2, 0x0903: 2,
    0x0B01: 4, 0x0B02: 4, 0x0B03: 4,
    0x0E01: 4, 0x0E02: 4,
    0x0A01: 2, 0x0A05: 2,
    0x1201: 4, 0x1202: 4, 0x1205: 4,
    0x1501: 8, 0x1505: 8,
    0x1405: 4, 0x1705: 8, 0x1805: 12, 0x1905: 16,
    0x1703: 8, 0x1803: 12, 0x1903: 16,
}
INDEX_BPE = {0: 1, 1: 2, 2: 4}
FMAT_PTR_OFFSETS = (0x08, 0x10, 0x18, 0x20, 0x28, 0x30, 0x38, 0x40, 0x48, 0x50,
                    0x58, 0x60, 0x70, 0x78, 0x80, 0x90, 0x98)


def _align(value, alignment):
    return -(-value // alignment) * alignment


def _read_string(data, offset):
    size = struct.unpack_from('<H', data, offset)[0]
    return data[offset + 2:offset + 2 + size].decode('utf-8')


# ------------------------------------------------------------------ ResDic
def _bit_at(raw, ref):
    if ref < 0:
        return 0
    pos = len(raw) - 1 - (ref >> 3)
    if pos < 0:
        return 0
    return (raw[pos] >> (ref & 7)) & 1


def build_resdic_nodes(names):
    """Build ``[(ref_u32, left, right, name), ...]`` of a ``nn::util::ResDic`` Patricia trie."""
    encoded = [n.encode('utf-8') for n in names]
    if len(set(encoded)) != len(encoded):
        raise ValueError('Duplicate dictionary names.')
    refs = [-1]
    left = [0]
    right = [0]
    for index, raw in enumerate(encoded, 1):
        if index == 1:
            ref = 0
            while _bit_at(raw, ref) == 0 and (ref >> 3) <= len(raw):
                ref += 1
            refs.append(ref)
            if _bit_at(raw, ref):
                left.append(0)
                right.append(1)
            else:
                left.append(1)
                right.append(0)
            left[0] = 1
            continue
        cur = left[0]
        prev = 0
        while refs[cur] > refs[prev]:
            prev = cur
            cur = right[cur] if _bit_at(raw, refs[cur]) else left[cur]
        best = encoded[cur - 1] if cur > 0 else b''
        limit = max(len(raw), len(best)) * 8 + 8
        ref = 0
        while ref < limit and _bit_at(raw, ref) == _bit_at(best, ref):
            ref += 1
        if ref >= limit:
            raise ValueError('Indistinguishable ResDic keys.')
        refs.append(ref)
        cur = left[0]
        prev = 0
        side_from_prev = 0
        while refs[cur] > refs[prev] and refs[cur] < ref:
            prev = cur
            side_from_prev = _bit_at(raw, refs[cur])
            cur = right[cur] if side_from_prev else left[cur]
        if _bit_at(raw, ref):
            left.append(cur)
            right.append(index)
        else:
            left.append(index)
            right.append(cur)
        if prev == 0:
            left[0] = index
        elif side_from_prev:
            right[prev] = index
        else:
            left[prev] = index
    return [(r & 0xFFFFFFFF, left[i], right[i], '' if i == 0 else names[i - 1])
            for i, r in enumerate(refs)]


def lookup_resdic(nodes, query):
    """0-based entry index of ``query`` in ``nodes``, or -1."""
    if len(nodes) <= 1:
        return -1
    raw = query.encode('utf-8')
    prev_ref = -1
    cur = nodes[0][1]
    while True:
        ref = struct.unpack('<i', struct.pack('<I', nodes[cur][0]))[0]
        if ref <= prev_ref:
            break
        prev_ref = ref
        cur = nodes[cur][2 if _bit_at(raw, ref) else 1]
    return cur - 1 if cur > 0 and nodes[cur][3] == query else -1


# ------------------------------------------------------------------ Mesh Codec
def extract_mesh_pack(bfres):
    """Extract pure geometry shapes from a BFRES v10 model into ``RMSH`` bytes."""
    if bfres[:8] != b'FRES    ':
        raise ValueError('Not a BFRES v10 file.')
    rlt = struct.unpack_from('<I', bfres, 0x18)[0]
    if bfres[rlt:rlt + 4] != b'_RLT':
        raise ValueError('Missing BFRES _RLT table.')
    sec0_end = struct.unpack_from('<I', bfres, rlt + 0x10 + 0x0C)[0]
    sec1_pos = struct.unpack_from('<I', bfres, rlt + 0x10 + 1 * 0x18 + 8)[0]
    fmdl = struct.unpack_from('<Q', bfres, 0x28)[0]
    fvtx0 = struct.unpack_from('<Q', bfres, fmdl + 0x20)[0]
    fshp0 = struct.unpack_from('<Q', bfres, fmdl + 0x28)[0]
    fmat0 = struct.unpack_from('<Q', bfres, fmdl + 0x38)[0]
    fshp_cnt = struct.unpack_from('<H', bfres, fmdl + 0x6A)[0]
    fmat_cnt = struct.unpack_from('<H', bfres, fmdl + 0x6C)[0]
    mat_names = [_read_string(bfres, struct.unpack_from('<Q', bfres, fmat0 + m * 0xB0 + 8)[0])
                 for m in range(fmat_cnt)]

    out = bytearray(MESH_MAGIC)
    out += struct.pack('<HH', fshp_cnt, fmat_cnt)
    for mname in mat_names:
        mb = mname.encode('utf-8')
        out += struct.pack('<H', len(mb)) + mb

    for s in range(fshp_cnt):
        fs = fshp0 + s * 0x60
        sname = _read_string(bfres, struct.unpack_from('<Q', bfres, fs + 8)[0]).encode('utf-8')
        _, _, mat_idx, bone_idx, fvtx_idx, skin_cnt, vtx_skin, mesh_cnt, _, _, _ = struct.unpack_from(
            '<QHHHHHBBBBH', bfres, fs + 0x48)
        skin_ptr = struct.unpack_from('<Q', bfres, fs + 0x20)[0]
        skin_indices = bfres[skin_ptr:skin_ptr + skin_cnt * 2] if skin_ptr and skin_cnt else b''
        fv = fvtx0 + fvtx_idx * 0x58
        attr_cnt, vbuf_cnt, _, vtx_cnt, skin_inf, vtx_align = struct.unpack_from('<BBHIHH', bfres, fv + 0x4C)
        sz_arr = struct.unpack_from('<Q', bfres, fv + 0x30)[0]
        st_arr = struct.unpack_from('<Q', bfres, fv + 0x38)[0]
        vbuf_off = sec1_pos + struct.unpack_from('<I', bfres, fv + 0x48)[0]
        attr_arr = struct.unpack_from('<Q', bfres, fv + 8)[0]
        raw_attrs = []
        for a in range(attr_cnt):
            aname = _read_string(bfres, struct.unpack_from('<Q', bfres, attr_arr + a * 16)[0]).encode('utf-8')
            afmt, apad, aoff, abuf = struct.unpack_from('<HHHH', bfres, attr_arr + a * 16 + 8)
            raw_attrs.append((aname, afmt, apad, aoff, abuf))

        if vbuf_cnt == 1:
            stride = struct.unpack_from('<I', bfres, st_arr)[0]
            attrs = raw_attrs
            vbuf_bytes = bfres[vbuf_off:vbuf_off + stride * vtx_cnt]
        else:
            # Interleave Switch Toolbox's 0x100-aligned per-attribute buffers into buffer 0.
            sub_bufs = []
            cur = vbuf_off
            for b in range(vbuf_cnt):
                bsz = struct.unpack_from('<I', bfres, sz_arr + b * 16)[0]
                bst = struct.unpack_from('<I', bfres, st_arr + b * 16)[0]
                sub_bufs.append((bfres[cur:cur + bsz], bst))
                cur += _align(bsz, 0x100)
            attrs = []
            new_off = 0
            slices = []
            for aname, afmt, apad, aoff, abuf in raw_attrs:
                esz = ATTR_SIZES[afmt]
                attrs.append((aname, afmt, apad, new_off, 0))
                slices.append((abuf, aoff, esz, new_off))
                new_off = _align(new_off + esz, min(esz, 4))
            stride = _align(new_off, 4)
            interleaved = bytearray(stride * vtx_cnt)
            for abuf, aoff, esz, dst_off in slices:
                bdata, bst = sub_bufs[abuf]
                for v in range(vtx_cnt):
                    s_pos = v * bst + aoff
                    d_pos = v * stride + dst_off
                    interleaved[d_pos:d_pos + esz] = bdata[s_pos:s_pos + esz]
            vbuf_bytes = bytes(interleaved)

        mesh_arr = struct.unpack_from('<Q', bfres, fs + 0x18)[0]
        lods = []
        sub_total = 0
        for m in range(mesh_cnt):
            ms = mesh_arr + m * 0x38
            sub_ptr = struct.unpack_from('<Q', bfres, ms)[0]
            ib_off, prim, idx_fmt, idx_cnt, base_vtx, sub_cnt = struct.unpack_from('<6I', bfres, ms + 0x20)
            ib_byte_len = idx_cnt * INDEX_BPE[idx_fmt]
            ib_bytes = bfres[sec1_pos + ib_off:sec1_pos + ib_off + ib_byte_len]
            subs = bfres[sub_ptr:sub_ptr + sub_cnt * 8]
            sub_total += sub_cnt
            lods.append((prim, idx_fmt, idx_cnt, base_vtx, sub_cnt, subs, ib_bytes))

        bbox_ptr = struct.unpack_from('<Q', bfres, fs + 0x38)[0]
        rad_ptr = struct.unpack_from('<Q', bfres, fs + 0x40)[0]
        bbox_cnt = (rad_ptr - bbox_ptr) // 24 if rad_ptr > bbox_ptr and (rad_ptr - bbox_ptr) % 24 == 0 else (sub_total + mesh_cnt)
        bboxes = bfres[bbox_ptr:bbox_ptr + bbox_cnt * 24]
        sphere_floats = max(1, skin_cnt) * 4
        rad_floats = sphere_floats if rad_ptr and rad_ptr + sphere_floats * 4 <= sec0_end else mesh_cnt
        radii = bfres[rad_ptr:rad_ptr + rad_floats * 4]

        out += struct.pack('<H', len(sname)) + sname
        out += struct.pack('<HHHHBBBBIIHH', mat_idx, bone_idx, skin_cnt, skin_inf,
                           vtx_skin, mesh_cnt, attr_cnt, 0, vtx_cnt, stride, vtx_align, bbox_cnt)
        out += skin_indices
        for aname, afmt, apad, aoff, abuf in attrs:
            out += struct.pack('<BHHHH', len(aname), afmt, apad, aoff, abuf) + aname
        out += bboxes
        out += struct.pack('<H', rad_floats) + radii
        out += vbuf_bytes
        for prim, idx_fmt, idx_cnt, base_vtx, sub_cnt, subs, ib_bytes in lods:
            out += struct.pack('<5I', prim, idx_fmt, idx_cnt, base_vtx, sub_cnt)
            out += subs + ib_bytes
    return bytes(out)


def load_mesh_pack(raw):
    """Unpack ``RMSH`` bytes into ``(mat_names, shapes, aabb_min, aabb_max)``."""
    if raw[:8] != MESH_MAGIC:
        raise ValueError('Invalid RMSH mesh pack.')
    pos = 8
    fshp_cnt, fmat_cnt = struct.unpack_from('<HH', raw, pos)
    pos += 4
    mat_names = []
    for _ in range(fmat_cnt):
        ln = struct.unpack_from('<H', raw, pos)[0]
        pos += 2
        mat_names.append(raw[pos:pos + ln].decode('utf-8'))
        pos += ln
    shapes = []
    mins = [1e9, 1e9, 1e9]
    maxs = [-1e9, -1e9, -1e9]
    for _ in range(fshp_cnt):
        ln = struct.unpack_from('<H', raw, pos)[0]
        pos += 2
        sname = raw[pos:pos + ln].decode('utf-8')
        pos += ln
        (mat_idx, bone_idx, skin_cnt, skin_inf, vtx_skin, mesh_cnt, attr_cnt, _,
         vtx_cnt, stride, vtx_align, bbox_cnt) = struct.unpack_from('<HHHHBBBBIIHH', raw, pos)
        pos += 24
        skin_indices = raw[pos:pos + skin_cnt * 2]
        pos += skin_cnt * 2
        attrs = []
        for _ in range(attr_cnt):
            aln, afmt, apad, aoff, abuf = struct.unpack_from('<BHHHH', raw, pos)
            pos += 9
            aname = raw[pos:pos + aln].decode('utf-8')
            pos += aln
            attrs.append([aname, afmt, apad, aoff, abuf])
        bboxes = raw[pos:pos + bbox_cnt * 24]
        pos += bbox_cnt * 24
        # Last bbox is the shape root bounding box (center xyz + extent xyz).
        cx, cy, cz, ex, ey, ez = struct.unpack_from('<6f', bboxes, (bbox_cnt - 1) * 24)
        for axis, c, e in ((0, cx, ex), (1, cy, ey), (2, cz, ez)):
            mins[axis] = min(mins[axis], c - e)
            maxs[axis] = max(maxs[axis], c + e)
        rad_floats = struct.unpack_from('<H', raw, pos)[0]
        pos += 2
        radii = raw[pos:pos + rad_floats * 4]
        pos += rad_floats * 4
        vbuf = raw[pos:pos + stride * vtx_cnt]
        pos += stride * vtx_cnt
        lods = []
        for _ in range(mesh_cnt):
            prim, idx_fmt, idx_cnt, base_vtx, sub_cnt = struct.unpack_from('<5I', raw, pos)
            pos += 20
            subs = raw[pos:pos + sub_cnt * 8]
            pos += sub_cnt * 8
            ib_len = idx_cnt * INDEX_BPE[idx_fmt]
            ib = raw[pos:pos + ib_len]
            pos += ib_len
            lods.append((prim, idx_fmt, idx_cnt, base_vtx, sub_cnt, subs, ib))
        shapes.append({
            'name': sname, 'mat_idx': mat_idx, 'bone_idx': bone_idx,
            'skin_cnt': skin_cnt, 'skin_inf': skin_inf, 'vtx_skin': vtx_skin,
            'skin_indices': skin_indices, 'attrs': attrs, 'vtx_cnt': vtx_cnt,
            'stride': stride, 'vtx_align': vtx_align or 1, 'bboxes': bboxes,
            'radii': radii, 'vbuf': vbuf, 'lods': lods,
        })
    if pos != len(raw):
        raise ValueError('Trailing bytes in RMSH mesh pack.')
    return mat_names, shapes, tuple(mins), tuple(maxs)


def pack_mesh_pack(mat_names, shapes):
    """Serialize ``(mat_names, shapes)`` into ``RMSH`` bytes."""
    out = bytearray(MESH_MAGIC)
    out += struct.pack('<HH', len(shapes), len(mat_names))
    for mname in mat_names:
        mb = mname.encode('utf-8')
        out += struct.pack('<H', len(mb)) + mb
    for sh in shapes:
        sname = sh['name'].encode('utf-8')
        bbox_cnt = len(sh['bboxes']) // 24
        rad_floats = len(sh['radii']) // 4
        out += struct.pack('<H', len(sname)) + sname
        out += struct.pack(
            '<HHHHBBBBIIHH',
            sh['mat_idx'], sh['bone_idx'], sh['skin_cnt'], sh['skin_inf'],
            sh['vtx_skin'], len(sh['lods']), len(sh['attrs']), 0,
            sh['vtx_cnt'], sh['stride'], sh['vtx_align'], bbox_cnt,
        )
        out += sh['skin_indices']
        for aname, afmt, apad, aoff, abuf in sh['attrs']:
            ab = aname.encode('utf-8') if isinstance(aname, str) else aname
            out += struct.pack('<BHHHH', len(ab), afmt, apad, aoff, abuf) + ab
        out += sh['bboxes']
        out += struct.pack('<H', rad_floats) + sh['radii']
        out += sh['vbuf']
        for prim, idx_fmt, idx_cnt, base_vtx, sub_cnt, subs, ib in sh['lods']:
            out += struct.pack('<5I', prim, idx_fmt, idx_cnt, base_vtx, sub_cnt)
            out += subs + ib
    return bytes(out)


def scale_mesh_pack(raw, target_extent, min_y=0.01):
    """Uniformly scale all shapes in ``raw`` so the model's max axis equals ``target_extent``.

    Preserves the horizontal spin axis ``(X=0, Z=0)``, keeps the lowest vertex at
    or above ``min_y``, and recomputes per-shape ``bboxes`` and 16-byte bounding spheres.
    """
    mat_names, shapes, _, _ = load_mesh_pack(raw)
    if not shapes:
        return raw

    model_min = [1e9, 1e9, 1e9]
    model_max = [-1e9, -1e9, -1e9]
    shape_pos_specs = []
    for sh in shapes:
        p_attr = next((a for a in sh['attrs'] if a[0] == '_p0'), None)
        if p_attr is None:
            raise ValueError(f"Shape {sh['name']} missing _p0 attribute.")
        afmt, poff = p_attr[1], p_attr[3]
        stride, vtx_cnt, vbuf = sh['stride'], sh['vtx_cnt'], sh['vbuf']
        shape_pos_specs.append((afmt, poff, stride, vtx_cnt))
        if not vtx_cnt:
            continue
        if afmt in (0x1805, 0x1905) and stride % 4 == 0 and poff % 4 == 0:
            fview = memoryview(vbuf).cast('f')
            fstep = stride // 4
            fbase = poff // 4
            xs = fview[fbase::fstep]
            ys = fview[fbase + 1::fstep]
            zs = fview[fbase + 2::fstep]
            model_min[0] = min(model_min[0], min(xs))
            model_max[0] = max(model_max[0], max(xs))
            model_min[1] = min(model_min[1], min(ys))
            model_max[1] = max(model_max[1], max(ys))
            model_min[2] = min(model_min[2], min(zs))
            model_max[2] = max(model_max[2], max(zs))
        else:
            fmt = '<3f' if afmt == 0x1805 else ('<4f' if afmt == 0x1905 else '<4e')
            if afmt not in (0x1805, 0x1905, 0x1505):
                raise ValueError(f'Unsupported _p0 vertex format {afmt:#x}.')
            for v in range(vtx_cnt):
                vals = struct.unpack_from(fmt, vbuf, v * stride + poff)
                for axis in range(3):
                    model_min[axis] = min(model_min[axis], vals[axis])
                    model_max[axis] = max(model_max[axis], vals[axis])

    max_dim = max(model_max[i] - model_min[i] for i in range(3))
    if max_dim <= 0.0:
        return raw
    scale = target_extent / max_dim
    center_y = (model_min[1] + model_max[1]) * 0.5
    half_y = (model_max[1] - model_min[1]) * 0.5 * scale
    y_bias = max(center_y, half_y + min_y) - center_y * scale

    for sh, (afmt, poff, stride, vtx_cnt) in zip(shapes, shape_pos_specs):
        if not vtx_cnt:
            continue
        buf = bytearray(sh['vbuf'])
        if afmt in (0x1805, 0x1905) and stride % 4 == 0 and poff % 4 == 0:
            fview = memoryview(buf).cast('f')
            fstep = stride // 4
            fbase = poff // 4
            xs = [x * scale for x in fview[fbase::fstep]]
            ys = [y * scale + y_bias for y in fview[fbase + 1::fstep]]
            zs = [z * scale for z in fview[fbase + 2::fstep]]
            from array import array
            fview[fbase::fstep] = array('f', xs)
            fview[fbase + 1::fstep] = array('f', ys)
            fview[fbase + 2::fstep] = array('f', zs)
            sh_min = (min(xs), min(ys), min(zs))
            sh_max = (max(xs), max(ys), max(zs))
            fview.release()
        elif afmt == 0x1805:
            sh_min = [1e9, 1e9, 1e9]
            sh_max = [-1e9, -1e9, -1e9]
            for v in range(vtx_cnt):
                off = v * stride + poff
                x, y, z = struct.unpack_from('<3f', buf, off)
                nx, ny, nz = x * scale, y * scale + y_bias, z * scale
                struct.pack_into('<3f', buf, off, nx, ny, nz)
                for axis, nv in enumerate((nx, ny, nz)):
                    sh_min[axis] = min(sh_min[axis], nv)
                    sh_max[axis] = max(sh_max[axis], nv)
        else:
            fmt = '<4f' if afmt == 0x1905 else '<4e'
            sh_min = [1e9, 1e9, 1e9]
            sh_max = [-1e9, -1e9, -1e9]
            for v in range(vtx_cnt):
                off = v * stride + poff
                x, y, z, w = struct.unpack_from(fmt, buf, off)
                nx, ny, nz = x * scale, y * scale + y_bias, z * scale
                struct.pack_into(fmt, buf, off, nx, ny, nz, w)
                for axis, nv in enumerate((nx, ny, nz)):
                    sh_min[axis] = min(sh_min[axis], nv)
                    sh_max[axis] = max(sh_max[axis], nv)
        sh['vbuf'] = bytes(buf)
        cx, cy, cz = ((sh_min[i] + sh_max[i]) * 0.5 for i in range(3))
        ex, ey, ez = (max((sh_max[i] - sh_min[i]) * 0.5, 1e-4) for i in range(3))
        bbox_cnt = max(1, len(sh['bboxes']) // 24)
        sh['bboxes'] = struct.pack('<6f', cx, cy, cz, ex, ey, ez) * bbox_cnt
        sphere_cnt = max(1, sh['skin_cnt'])
        sh['radii'] = struct.pack('<4f', cx, cy, cz, math.hypot(ex, ey, ez)) * sphere_cnt
    return pack_mesh_pack(mat_names, shapes)


# ------------------------------------------------------------------ Native BFRES 10.4 Builder
def _sec0_relocs_and_size(bfres):
    rlt = struct.unpack_from('<I', bfres, 0x18)[0]
    sec_cnt = struct.unpack_from('<I', bfres, rlt + 8)[0]
    _, _, sz, eidx, ecnt = struct.unpack_from('<QIIII', bfres, rlt + 0x10)
    relocs = []
    for e in range(ecnt):
        epos, scnt, ucnt, pcnt = struct.unpack_from('<IHBB', bfres, rlt + 0x10 + sec_cnt * 0x18 + (eidx + e) * 8)
        stride = (ucnt + pcnt) * 8
        for si in range(max(1, scnt)):
            for ui in range(ucnt):
                relocs.append(epos + si * stride + ui * 8)
    return sz, sorted(set(relocs))


def _donor_material_info(fmat_donor):
    """Map material name -> ``(fmat_idx, required_attrs, color_defaults)`` from a native BFRES."""
    rlt = struct.unpack_from('<I', fmat_donor, 0x18)[0]
    sec1_pos = struct.unpack_from('<I', fmat_donor, rlt + 0x10 + 1 * 0x18 + 8)[0]
    fmdl = struct.unpack_from('<Q', fmat_donor, 0x28)[0]
    fvtx0 = struct.unpack_from('<Q', fmat_donor, fmdl + 0x20)[0]
    fshp0 = struct.unpack_from('<Q', fmat_donor, fmdl + 0x28)[0]
    fmat0 = struct.unpack_from('<Q', fmat_donor, fmdl + 0x38)[0]
    fshp_cnt = struct.unpack_from('<H', fmat_donor, fmdl + 0x6A)[0]
    fmat_cnt = struct.unpack_from('<H', fmat_donor, fmdl + 0x6C)[0]

    color_by_mat = {}
    for s in range(fshp_cnt):
        fs = fshp0 + s * 0x60
        mat_idx = struct.unpack_from('<H', fmat_donor, fs + 0x52)[0]
        fv_idx = struct.unpack_from('<H', fmat_donor, fs + 0x56)[0]
        fv = fvtx0 + fv_idx * 0x58
        voff = sec1_pos + struct.unpack_from('<I', fmat_donor, fv + 0x48)[0]
        attr_arr = struct.unpack_from('<Q', fmat_donor, fv + 8)[0]
        for a in range(fmat_donor[fv + 0x4C]):
            aname = _read_string(fmat_donor, struct.unpack_from('<Q', fmat_donor, attr_arr + a * 16)[0])
            if aname.startswith('_c'):
                afmt, _, ao = struct.unpack_from('<HHH', fmat_donor, attr_arr + a * 16 + 8)
                sz = ATTR_SIZES[afmt]
                color_by_mat.setdefault(mat_idx, {})[aname] = (afmt, fmat_donor[voff + ao:voff + ao + sz])

    info = {}
    for m in range(fmat_cnt):
        fm = fmat0 + m * 0xB0
        mname = _read_string(fmat_donor, struct.unpack_from('<Q', fmat_donor, fm + 8)[0])
        sa_info = struct.unpack_from('<Q', fmat_donor, fm + 0x10)[0]
        sa = struct.unpack_from('<Q', fmat_donor, sa_info)[0]
        adict = struct.unpack_from('<Q', fmat_donor, sa + 0x30)[0]
        acnt = struct.unpack_from('<I', fmat_donor, adict + 4)[0]
        req = [_read_string(fmat_donor, struct.unpack_from('<Q', fmat_donor, adict + 0x18 + i * 16 + 8)[0])
               for i in range(acnt)]
        info[mname] = (m, req, color_by_mat.get(m, {}))
    return fmat0, info


def _augment_shape_vertex_attrs(shape, req_attrs, color_defaults):
    """Ensure ``shape`` provides any ``_u1``/``_u2``/``_c0``/``_c1`` requested by its native shader."""
    attrs = [list(a) for a in shape['attrs']]
    have = {a[0]: a for a in attrs}
    stride = shape['stride']
    vbuf = shape['vbuf']
    vtx_cnt = shape['vtx_cnt']
    extra_chunks = []

    for req in req_attrs:
        if req in have or req in ('_i1', '_w1'):
            continue
        if req.startswith('_u') and '_u0' in have:
            u0 = have['_u0']
            attrs.append([req, u0[1], u0[2], u0[3], u0[4]])
            have[req] = attrs[-1]
        elif req.startswith('_c'):
            cfmt, cbytes = color_defaults.get(req, (0x0B01, b'\xff\xff\xff\xff'))
            attrs.append([req, cfmt, 0, stride + sum(len(c) for c in extra_chunks), 0])
            have[req] = attrs[-1]
            extra_chunks.append(cbytes)

    if extra_chunks:
        suffix = b''.join(extra_chunks)
        new_stride = _align(stride + len(suffix), 4)
        pad = bytes(new_stride - stride - len(suffix))
        expanded = bytearray(new_stride * vtx_cnt)
        for v in range(vtx_cnt):
            src = v * stride
            dst = v * new_stride
            expanded[dst:dst + stride] = vbuf[src:src + stride]
            expanded[dst + stride:dst + new_stride] = suffix + pad
        vbuf = bytes(expanded)
        stride = new_stride
    return attrs, stride, vbuf


def build_native_bfres(file_name, model_name, mesh_pack, fskl_donor, fmat_donor,
                       mat_specs=None):
    """Build a native Ounce BFRES v10.4.0 model from ``mesh_pack`` and native donors.

    ``mat_specs`` optionally maps a mesh material name to
    ``{'source': donor_mat_name, 'textures': [...], 'scalars': {key_u64: float},
    'colors': {key_u64: (r, g, b, a)}}``.
    """
    mat_names, shapes, _, _ = load_mesh_pack(mesh_pack)
    donor_fmat0, donor_mats = _donor_material_info(fmat_donor)
    mat_specs = mat_specs or {}

    out = bytearray(0xF0)  # FRES header at 0x00
    sec0_relocs = []
    sec1_relocs = []
    sec4_relocs = []

    def alloc(size, align=8):
        pad = _align(len(out), align) - len(out)
        if pad:
            out.extend(bytes(pad))
        pos = len(out)
        out.extend(bytes(size))
        return pos

    def set_ptr(offset, target, sec=0):
        struct.pack_into('<Q', out, offset, target)
        if sec == 0:
            sec0_relocs.append(offset)
        elif sec == 1:
            sec1_relocs.append(offset)
        elif sec == 4:
            sec4_relocs.append(offset)

    strings = {}

    def str_ptr(text):
        if text not in strings:
            raw = text.encode('utf-8')
            pos = alloc(2 + len(raw) + 1, 2)
            struct.pack_into('<H', out, pos, len(raw))
            out[pos + 2:pos + 2 + len(raw)] = raw
            strings[text] = pos
        return strings[text]

    def write_resdic(names):
        nodes = build_resdic_nodes(names)
        pos = alloc(8 + 16 * len(nodes), 8)
        struct.pack_into('<II', out, pos, 0, len(names))
        for i, (ref, l, r, s) in enumerate(nodes):
            entry = pos + 8 + i * 16
            struct.pack_into('<IHH', out, entry, ref, l, r)
            set_ptr(entry + 8, str_ptr(s))
        return pos

    # Fixed top-level blocks matching Nintendo's layout.
    fmdl_pos = alloc(0x78, 8)
    binfo_pos = alloc(0x20, 8)
    emb_pos = alloc(0x10, 8)
    fmdl_dict_pos = write_resdic([model_name])
    emb_dict_pos = write_resdic(['LoadAttachAnim.flag'])

    # Prepare shapes with augmented vertex attributes if needed by native materials.
    prepared = []
    for sh in shapes:
        mname = mat_names[sh['mat_idx']]
        src_mname = mat_specs.get(mname, {}).get('source', mname)
        if src_mname not in donor_mats:
            raise ValueError(f'Material {src_mname} not found in native donor.')
        _, req_attrs, color_defs = donor_mats[src_mname]
        attrs, stride, vbuf = _augment_shape_vertex_attrs(sh, req_attrs, color_defs)
        prepared.append((sh, attrs, stride, vbuf))

    fvtx_arr_pos = alloc(len(prepared) * 0x58, 8)
    fshp_arr_pos = alloc(len(prepared) * 0x60, 8)
    fmat_arr_pos = alloc(len(mat_names) * 0xB0, 8)
    fshp_dict_pos = write_resdic([sh['name'] for sh, _, _, _ in prepared])
    fmat_dict_pos = write_resdic(mat_names)

    def _scrub_donor_headers(blob_start, blob_len, donor_buf, keep_fskl=False):
        dm = struct.unpack_from('<Q', donor_buf, 0x28)[0]
        out[blob_start + dm:blob_start + dm + 4] = b'\0\0\0\0'
        for off, cnt_off, stride_sz in ((0x20, 0x68, 0x58), (0x28, 0x6A, 0x60), (0x38, 0x6C, 0xB0)):
            arr = struct.unpack_from('<Q', donor_buf, dm + off)[0]
            cnt = struct.unpack_from('<H', donor_buf, dm + cnt_off)[0]
            for idx in range(cnt):
                p = arr + idx * stride_sz
                if p + 4 <= blob_len:
                    out[blob_start + p:blob_start + p + 4] = b'\0\0\0\0'
        if not keep_fskl:
            sk = struct.unpack_from('<Q', donor_buf, dm + 0x18)[0]
            if sk and sk + 4 <= blob_len:
                out[blob_start + sk:blob_start + sk + 4] = b'\0\0\0\0'

    # Graft native FSKL blob from fskl_donor.
    fskl_sz, fskl_rels = _sec0_relocs_and_size(fskl_donor)
    donor_fmdl = struct.unpack_from('<Q', fskl_donor, 0x28)[0]
    donor_fskl = struct.unpack_from('<Q', fskl_donor, donor_fmdl + 0x18)[0]
    fskl_base = alloc(fskl_sz, 8)
    out[fskl_base:fskl_base + fskl_sz] = fskl_donor[:fskl_sz]
    out[fskl_base:fskl_base + 0xF0] = bytes(0xF0)
    for roff in fskl_rels:
        if roff >= 0xF0:
            val = struct.unpack_from('<Q', fskl_donor, roff)[0]
            set_ptr(fskl_base + roff, (val + fskl_base) if val else 0)
    _scrub_donor_headers(fskl_base, fskl_sz, fskl_donor, keep_fskl=True)
    fskl_pos = fskl_base + donor_fskl

    # Graft native FMAT blob from fmat_donor and populate fmat_arr_pos.
    donor_fmat_fmdl = struct.unpack_from('<Q', fmat_donor, 0x28)[0]
    donor_sr_arr = struct.unpack_from('<Q', fmat_donor, donor_fmat_fmdl + 0x48)[0]
    donor_sr_cnt = struct.unpack_from('<H', fmat_donor, donor_fmat_fmdl + 0x6E)[0]
    fmat_sz, fmat_rels = _sec0_relocs_and_size(fmat_donor)
    fmat_base = alloc(fmat_sz, 8)
    out[fmat_base:fmat_base + fmat_sz] = fmat_donor[:fmat_sz]
    out[fmat_base:fmat_base + 0xF0] = bytes(0xF0)
    fmat_rel_set = set(fmat_rels)
    for roff in fmat_rels:
        if roff >= 0xF0:
            val = struct.unpack_from('<Q', fmat_donor, roff)[0]
            set_ptr(fmat_base + roff, (val + fmat_base) if val else 0)

    seen_src_mats = set()
    for m_idx, mname in enumerate(mat_names):
        spec = mat_specs.get(mname, {})
        src_mname = spec.get('source', mname)
        src_idx, _, _ = donor_mats[src_mname]
        src_fm = fmat_base + donor_fmat0 + src_idx * 0xB0
        dst_fm = fmat_arr_pos + m_idx * 0xB0
        out[dst_fm:dst_fm + 0xB0] = out[src_fm:src_fm + 0xB0]
        struct.pack_into('<H', out, dst_fm + 0xA0, m_idx)
        for poff in FMAT_PTR_OFFSETS:
            if (donor_fmat0 + src_idx * 0xB0 + poff) in fmat_rel_set:
                sec0_relocs.append(dst_fm + poff)
        # Override material name if distinct from donor material name.
        if mname != src_mname:
            set_ptr(dst_fm + 8, str_ptr(mname))
        is_cloned = src_idx in seen_src_mats
        if (is_cloned or 'textures' in spec) and out[dst_fm + 0xA2] > 0:
            tex_cnt = out[dst_fm + 0xA2]
            tex_rt = alloc(8 * tex_cnt, 8)
            desc_rt = alloc(8 * tex_cnt, 8)
            out[desc_rt:desc_rt + 8 * tex_cnt] = b'\xff' * (8 * tex_cnt)
            set_ptr(dst_fm + 0x18, tex_rt)
            set_ptr(dst_fm + 0x98, desc_rt)
        if is_cloned:
            samp_cnt = out[dst_fm + 0xA3]
            if samp_cnt > 0:
                samp_rt = alloc(0x78 * samp_cnt, 8)
                samp_slots = alloc(8 * samp_cnt, 8)
                out[samp_slots:samp_slots + 8 * samp_cnt] = b'\xff' * (8 * samp_cnt)
                set_ptr(dst_fm + 0x28, samp_rt)
                set_ptr(dst_fm + 0x90, samp_slots)
            if struct.unpack_from('<Q', out, dst_fm + 0x80)[0]:
                set_ptr(dst_fm + 0x80, alloc(0x18, 8))
        seen_src_mats.add(src_idx)
        # Optional custom texture array or parameter overrides (leaves shared donor arrays untouched).
        if 'textures' in spec:
            tex_list = spec['textures']
            old_cnt = out[dst_fm + 0xA2]
            if len(tex_list) != old_cnt:
                raise ValueError(f'Material {mname} texture count {len(tex_list)} != donor {old_cnt}.')
            tarr = alloc(8 * len(tex_list), 8)
            for ti, tname in enumerate(tex_list):
                set_ptr(tarr + ti * 8, str_ptr(tname))
            set_ptr(dst_fm + 0x20, tarr)
        if spec.get('scalars') or spec.get('colors'):
            sa_info = struct.unpack_from('<Q', out, dst_fm + 0x10)[0]
            sa = struct.unpack_from('<Q', out, sa_info)[0]
            parr = struct.unpack_from('<Q', out, sa + 0x20)[0]
            pcnt = struct.unpack_from('<H', out, sa + 0x4A)[0]
            val_size = struct.unpack_from('<H', out, sa + 0x4C)[0]
            old_vals = struct.unpack_from('<Q', out, dst_fm + 0x58)[0]
            new_vals = alloc(val_size, 8)
            out[new_vals:new_vals + val_size] = out[old_vals:old_vals + val_size]
            offsets_by_key = {
                struct.unpack_from('<Q', out, parr + pi * 0x18 + 8)[0]:
                struct.unpack_from('<HH', out, parr + pi * 0x18 + 0x10)
                for pi in range(pcnt)
            }
            for k, fval in (spec.get('scalars') or {}).items():
                voff, ptype = offsets_by_key[k]
                if ptype != 12:
                    raise ValueError(f'Expected scalar float param for {k:#x}.')
                struct.pack_into('<f', out, new_vals + voff, fval)
            for k, rgba in (spec.get('colors') or {}).items():
                voff, ptype = offsets_by_key[k]
                if ptype != 15:
                    raise ValueError(f'Expected float4 color param for {k:#x}.')
                struct.pack_into('<4f', out, new_vals + voff, *rgba)
            set_ptr(dst_fm + 0x58, new_vals)
    _scrub_donor_headers(fmat_base, fmat_sz, fmat_donor, keep_fskl=False)

    # Assemble GPU index buffers (sec[1]) and vertex buffers (sec[2]) in memory first.
    ibuf_pool = bytearray()
    vbuf_pool = bytearray()
    total_vtx = 0

    mesh_ib_offsets = []
    for sh, attrs, stride, vbuf in prepared:
        total_vtx += sh['vtx_cnt']
        lod_offs = []
        for prim, idx_fmt, idx_cnt, base_vtx, sub_cnt, subs, ib in sh['lods']:
            pad = _align(len(ibuf_pool), 0x40) - len(ibuf_pool)
            if pad:
                ibuf_pool.extend(bytes(pad))
            lod_offs.append(len(ibuf_pool))
            ibuf_pool.extend(ib)
        mesh_ib_offsets.append(lod_offs)

    pad = _align(len(ibuf_pool), 0x100) - len(ibuf_pool)
    if pad:
        ibuf_pool.extend(bytes(pad))
    ibuf_total_size = len(ibuf_pool)

    fvtx_vbuf_offsets = []
    for sh, attrs, stride, vbuf in prepared:
        pad = _align(len(vbuf_pool), 0x100) - len(vbuf_pool)
        if pad:
            vbuf_pool.extend(bytes(pad))
        fvtx_vbuf_offsets.append(ibuf_total_size + len(vbuf_pool))
        vbuf_pool.extend(vbuf)
    pad = _align(len(vbuf_pool), 0x100) - len(vbuf_pool)
    if pad:
        vbuf_pool.extend(bytes(pad))
    vbuf_total_size = len(vbuf_pool)

    # Populate FVTX and FSHP structs in sec[0].
    mem_pool_placeholders = [0xA8]
    for i, (sh, attrs, stride, vbuf) in enumerate(prepared):
        fv = fvtx_arr_pos + i * 0x58
        attr_arr = alloc(len(attrs) * 16, 8)
        for ai, (aname, afmt, apad, aoff, abuf) in enumerate(attrs):
            ae = attr_arr + ai * 16
            set_ptr(ae, str_ptr(aname))
            struct.pack_into('<HHHH', out, ae + 8, afmt, apad, aoff, abuf)
        attr_dict = write_resdic([a[0] for a in attrs])
        vbuf_rt_objs = alloc(0x48, 8)
        vbuf_rt_ptrs = alloc(8, 8)
        sz_info = alloc(16, 8)
        st_info = alloc(16, 8)
        struct.pack_into('<IIII', out, sz_info, len(vbuf), 0, 0, 0)
        struct.pack_into('<IIII', out, st_info, stride, 0, 0, 0)
        out[fv:fv + 8] = b'FVTX\x01\x00\x00\x00'
        set_ptr(fv + 0x08, attr_arr)
        set_ptr(fv + 0x10, attr_dict)
        mem_pool_placeholders.append(fv + 0x18)
        set_ptr(fv + 0x20, vbuf_rt_objs)
        set_ptr(fv + 0x28, vbuf_rt_ptrs)
        set_ptr(fv + 0x30, sz_info)
        set_ptr(fv + 0x38, st_info)
        struct.pack_into('<QIBBHIHH', out, fv + 0x40, 0, fvtx_vbuf_offsets[i],
                         len(attrs), 1, i, sh['vtx_cnt'], sh['skin_inf'], sh['vtx_align'])

        fs = fshp_arr_pos + i * 0x60
        lods = sh['lods']
        mesh_arr = alloc(len(lods) * 0x38, 8)
        for mi, (prim, idx_fmt, idx_cnt, base_vtx, sub_cnt, subs, ib) in enumerate(lods):
            ms = mesh_arr + mi * 0x38
            sub_pos = alloc(len(subs), 8)
            out[sub_pos:sub_pos + len(subs)] = subs
            ib_rt = alloc(0x48, 8)
            ib_sz = alloc(16, 8)
            struct.pack_into('<IIII', out, ib_sz, len(ib), 0, 0, 0)
            set_ptr(ms + 0x00, sub_pos)
            mem_pool_placeholders.append(ms + 0x08)
            set_ptr(ms + 0x10, ib_rt)
            set_ptr(ms + 0x18, ib_sz)
            struct.pack_into('<6I', out, ms + 0x20, mesh_ib_offsets[i][mi],
                             prim, idx_fmt, idx_cnt, base_vtx, sub_cnt)

        skin_pos = 0
        if sh['skin_cnt']:
            skin_pos = alloc(len(sh['skin_indices']), 2)
            out[skin_pos:skin_pos + len(sh['skin_indices'])] = sh['skin_indices']
        bbox_pos = alloc(len(sh['bboxes']), 4)
        out[bbox_pos:bbox_pos + len(sh['bboxes'])] = sh['bboxes']
        sphere_cnt = max(1, sh['skin_cnt'])
        radii_bytes = sh['radii']
        if len(radii_bytes) != sphere_cnt * 16:
            cx, cy, cz, ex, ey, ez = struct.unpack_from('<6f', sh['bboxes'], len(sh['bboxes']) - 24)
            radii_bytes = struct.pack('<4f', cx, cy, cz, math.hypot(ex, ey, ez)) * sphere_cnt
        rad_pos = alloc(len(radii_bytes), 4)
        out[rad_pos:rad_pos + len(radii_bytes)] = radii_bytes

        out[fs:fs + 8] = b'FSHP\x02\x00\x00\x00'
        set_ptr(fs + 0x08, str_ptr(sh['name']))
        set_ptr(fs + 0x10, fvtx_arr_pos + i * 0x58)
        set_ptr(fs + 0x18, mesh_arr)
        set_ptr(fs + 0x20, skin_pos)
        set_ptr(fs + 0x38, bbox_pos)
        set_ptr(fs + 0x40, rad_pos)
        struct.pack_into('<QHHHHHBBBBH', out, fs + 0x48, 0, i, sh['mat_idx'],
                         sh['bone_idx'], i, sh['skin_cnt'], sh['vtx_skin'], len(lods), 0, 0, 0)

    # Ensure root empty string and header names exist inside sec[0].
    empty_pos = str_ptr('')
    fname_pos = str_ptr(file_name)
    mname_pos = str_ptr(model_name)

    # Populate FMDL header at fmdl_pos (0x78 bytes).
    out[fmdl_pos:fmdl_pos + 8] = b'FMDL\x00\x00\x00\x00'
    set_ptr(fmdl_pos + 0x08, mname_pos)
    set_ptr(fmdl_pos + 0x10, empty_pos)
    set_ptr(fmdl_pos + 0x18, fskl_pos)
    set_ptr(fmdl_pos + 0x20, fvtx_arr_pos)
    set_ptr(fmdl_pos + 0x28, fshp_arr_pos)
    set_ptr(fmdl_pos + 0x30, fshp_dict_pos)
    set_ptr(fmdl_pos + 0x38, fmat_arr_pos)
    set_ptr(fmdl_pos + 0x40, fmat_dict_pos)
    sr_pos = (fmat_base + donor_sr_arr) if (donor_sr_arr and donor_sr_cnt) else 0
    set_ptr(fmdl_pos + 0x48, sr_pos)
    set_ptr(fmdl_pos + 0x50, 0)
    set_ptr(fmdl_pos + 0x58, 0)
    struct.pack_into('<Q6HI', out, fmdl_pos + 0x60, 0,
                     len(prepared), len(prepared), len(mat_names),
                     donor_sr_cnt if sr_pos else 0, 0, 0, 0)

    # Embedded LoadAttachAnim.flag (0 bytes, data_ptr = 0).
    set_ptr(emb_pos + 0x00, 0)
    struct.pack_into('<Q', out, emb_pos + 0x08, 0)

    # String pool bounds in FRES header.
    str_start = min(strings.values())
    last_s = max(strings.values())
    str_end = last_s + 2 + struct.unpack_from('<H', out, last_s)[0] + 1
    sec0_end = _align(len(out), 8)
    out.extend(bytes(sec0_end - len(out)))

    # Append GPU sections: sec[1] (0x1000-aligned), sec[2], sec[4] (MemoryPool 0x120 B).
    sec1_pos = _align(len(out), 0x1000)
    out.extend(bytes(sec1_pos - len(out)))
    out.extend(ibuf_pool)
    sec2_pos = len(out)
    out.extend(vbuf_pool)
    sec4_pos = len(out)
    out.extend(bytes(0x120))
    rlt_pos = len(out)

    # BufferInfo at binfo_pos (0x20 bytes).
    buf_unk = 0x24
    struct.pack_into('<II', out, binfo_pos, buf_unk, ibuf_total_size + vbuf_total_size)
    set_ptr(binfo_pos + 8, sec1_pos, sec=1)

    for mp_off in mem_pool_placeholders:
        set_ptr(mp_off, sec4_pos, sec=4)

    # Populate FRES header (0x00..0xF0).
    out[0:8] = b'FRES    '
    struct.pack_into('<BBBBHH', out, 0x08, 0, 4, 10, 0, 0xFEFF, 0x000C)
    # 0x10: filename ptr (+2 past u16 len in FRES header!), 0x18: rlt_pos, 0x1c: file_size
    struct.pack_into('<IHH', out, 0x10, fname_pos + 2, 0, str_start & 0xFFFF)
    set_ptr(0x20, fname_pos)
    set_ptr(0x28, fmdl_pos)
    set_ptr(0x30, fmdl_dict_pos)
    for zero_ptr in range(0x58, 0xA8, 8):
        set_ptr(zero_ptr, 0)
    set_ptr(0xB0, binfo_pos)
    set_ptr(0xB8, emb_pos)
    set_ptr(0xC0, emb_dict_pos)
    set_ptr(0xD0, str_start)
    struct.pack_into('<II', out, 0xD8, str_end - str_start, 1)  # str pool size, fmdl_cnt = 1
    struct.pack_into('<HH', out, 0xEC, 1, 2)  # emb_cnt = 1, ExternalFlags = 0x2 (HasExternalString)

    # Build _RLT relocation table (6 sections).
    def pack_entries(offsets):
        offsets = sorted(set(offsets))
        entries = []
        i = 0
        while i < len(offsets):
            start = offsets[i]
            run = 1
            while i + run < len(offsets) and run < 255 and offsets[i + run] == start + run * 8:
                run += 1
            entries.append((start, 1, run, 0))
            i += run
        return entries

    sec_defs = [
        (0, sec0_end, pack_entries(sec0_relocs)),
        (sec1_pos, ibuf_total_size, pack_entries(sec1_relocs)),
        (sec2_pos, vbuf_total_size, []),
        (sec4_pos, 0, []),
        (sec4_pos, 0x120, pack_entries(sec4_relocs)),
        (rlt_pos, 0, []),
    ]
    all_entries = []
    rlt_buf = bytearray(struct.pack('<4sIII', b'_RLT', rlt_pos, 6, 0))
    for spos, ssz, sents in sec_defs:
        rlt_buf.extend(struct.pack('<QIIII', 0, spos, ssz, len(all_entries), len(sents)))
        all_entries.extend(sents)
    for epos, scnt, ucnt, pcnt in all_entries:
        rlt_buf.extend(struct.pack('<IHBB', epos, scnt, ucnt, pcnt))
    out.extend(rlt_buf)
    struct.pack_into('<II', out, 0x18, rlt_pos, len(out))
    return bytes(out)


def resolve_external_shader_dicts(bfres, external_strings_bfres):
    """Simulate ``nn::gfx::ResFile::SetExternalBinaryString`` on ``FMDL.pShaderReflectionArray``.

    Returns resolved ``pShaderParamDic`` node lists and raises ``ValueError`` if any
    ``ShaderReflection`` dictionary hash cannot be resolved from ``ExternalBinaryString``.
    """
    keys_off, dic_off = struct.unpack_from('<QQ', external_strings_bfres, 0xB8)
    ext_cnt = struct.unpack_from('<I', external_strings_bfres, dic_off + 4)[0]
    ext_by_hash = {
        struct.unpack_from('<Q', external_strings_bfres, keys_off + 8 * i)[0]:
        _read_string(external_strings_bfres, struct.unpack_from('<Q', external_strings_bfres, dic_off + 0x20 + 16 * i)[0])
        for i in range(ext_cnt)
    }
    fmdl = struct.unpack_from('<Q', bfres, 0x28)[0]
    sr_arr, usr_arr = struct.unpack_from('<QQ', bfres, fmdl + 0x48)
    sr_cnt, usr_cnt = struct.unpack_from('<HH', bfres, fmdl + 0x6E)
    if usr_cnt and not usr_arr:
        raise ValueError('BFRES FMDL has non-zero numUserData with null pUserDataArray.')
    if not sr_arr or not sr_cnt:
        raise ValueError('BFRES FMDL has null pShaderReflectionArray or zero numShaderReflection.')
    param_dicts = []
    for i in range(sr_cnt):
        sr = sr_arr + i * 0x58
        for doff in (0x18, 0x28, 0x30, 0x38, 0x40):
            dic = struct.unpack_from('<Q', bfres, sr + doff)[0]
            if not dic:
                continue
            cnt = struct.unpack_from('<I', bfres, dic + 4)[0]
            nodes = []
            for n in range(cnt + 1):
                ref, left, right, key_val = struct.unpack_from('<IHHQ', bfres, dic + 8 + n * 16)
                if n == 0:
                    name = ''
                elif key_val in ext_by_hash:
                    name = ext_by_hash[key_val]
                elif 0 < key_val < len(bfres):
                    name = _read_string(bfres, key_val)
                else:
                    raise ValueError(f'Unresolved external shader key {key_val:#x} at ShaderReflection[{i}]+{doff:#x}.')
                nodes.append((ref, left, right, name))
            if doff == 0x28:
                param_dicts.append(nodes)
    return param_dicts
