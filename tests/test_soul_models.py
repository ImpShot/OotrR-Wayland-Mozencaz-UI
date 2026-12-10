"""Custom 3D monster and boss soul models (soul_models.py)."""
import os
import struct
import unittest

import _src_path  # noqa: F401
from oot_rando.catalog import souls as soul_catalog
from oot_rando.formats import bfres_writer, byml_codec as codec
from oot_rando.formats.inspect_resources import decompress, sarc
from oot_rando.patching import song_models, soul_adapter, soul_models

NUP = os.environ.get('OOT_NUP')


def _text(name):
    raw = name.encode('ascii')
    return struct.pack('<H', len(raw)) + raw + b'\0'


class SoulAssetUnitTests(unittest.TestCase):
    def test_family_coverage_and_fallbacks(self):
        all_families = [row[0] for row in soul_catalog.FAMILIES]
        self.assertEqual(len(all_families), 47)
        modeled = [f for f in all_families if soul_models.mesh_for_soul_item(f'Soul ({f})') is not None]
        unmodeled = [f for f in all_families if soul_models.mesh_for_soul_item(f'Soul ({f})') is None]
        self.assertEqual(len(modeled), 47)
        self.assertEqual(unmodeled, [])
        self.assertEqual(soul_models.mesh_for_soul_item('Soul (Wallmaster)'), 'Floormaster')
        self.assertEqual(soul_models.mesh_for_soul_item('Soul (BabyDodongo)'), 'Dodongo')
        self.assertIsNone(soul_models.mesh_for_soul_item('Soul (Region:DekuTree)'))
        self.assertIsNone(soul_models.mesh_for_soul_item('Hookshot'))

    def test_bundled_eye_textures_match_donor_string_lengths(self):
        for mesh_id in ('Gohma', 'Volvagia'):
            _, remaps = soul_models.MESH_DONORS[mesh_id]
            self.assertEqual(len(remaps), 1)
            old_tex, new_tex = remaps[0]
            self.assertEqual(len(old_tex), len(new_tex))
            raw = decompress((soul_models.ASSETS / f'{new_tex}.bntx.zstd').read_bytes(), {})
            self.assertEqual(raw[:4], b'BNTX')
            self.assertIn(_text(new_tex), raw)

    def test_all_soul_meshes_rig_to_poe_spine(self):
        for mesh_id in sorted(soul_models.MESH_DONORS):
            raw = decompress((soul_models.ASSETS / f'{mesh_id}.mesh.zstd').read_bytes(), {})
            mat_names, shapes, lo, hi = bfres_writer.load_mesh_pack(raw)
            self.assertEqual(bfres_writer.pack_mesh_pack(mat_names, shapes), raw, mesh_id)
            self.assertGreaterEqual(lo[1], -0.02, mesh_id)
            self.assertGreater(hi[1], 0.30, mesh_id)
            for shape in shapes:
                attrs = {a[0] for a in shape['attrs']}
                self.assertIn('_i0', attrs, mesh_id)

            scaled = bfres_writer.scale_mesh_pack(
                raw, soul_models.SOUL_TARGET_EXTENT, min_y=soul_models.SOUL_MIN_Y
            )
            _, _, slo, shi = bfres_writer.load_mesh_pack(scaled)
            max_span = max(shi[i] - slo[i] for i in range(3))
            self.assertAlmostEqual(max_span, soul_models.SOUL_TARGET_EXTENT, places=3, msg=mesh_id)
            self.assertGreaterEqual(slo[1], 0.0, mesh_id)


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class SoulModelGameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import dictionaries
        from oot_rando.game.world_maps import effective_members
        cls.nup = Nup(NUP)
        cls.members = effective_members(cls.nup)
        cls.dicts = dictionaries(cls.nup)

    @classmethod
    def tearDownClass(cls):
        cls.nup.stream.close()

    def read_raw(self, path):
        return decompress(self.nup.read(self.members[path]), self.dicts)

    def test_all_47_modeled_families_build_valid_native_bfres_and_leave_fallbacks_vanilla(self):
        items = [f'Soul ({row[0]})' for row in soul_catalog.FAMILIES] + ['Soul (Region:DekuTree)']
        base_mod, base_new = soul_adapter.build_soul_files(self.read_raw, items, ())
        smod_mod, smod_packs, smod_res = soul_models.build_files(
            lambda p: base_mod[p] if p in base_mod else self.read_raw(p),
            lambda a: base_new[f'Pack/Actor/{a}.pack.zs'][0],
            items,
        )
        # 45 unique BFRES models + 2 custom boss eye BNTXs = 47 new resource files.
        model_files = {p for p in smod_res if p.startswith('Model/')}
        tex_files = {p for p in smod_res if p.startswith('Tex/')}
        self.assertEqual(len(model_files), 45)
        self.assertEqual(len(tex_files), 2)
        self.assertEqual(len(smod_packs), 47)

        ext_strings = self.read_raw(song_models.SHADER_NAMES)
        for mesh_id, (_, remaps) in soul_models.MESH_DONORS.items():
            project = soul_models.project_of_mesh(mesh_id)
            path = f'Model/{project}.{soul_models.POE_FMDB}.bfres.zs'
            self.assertNotIn(path, self.members)
            bfres_bytes, tmpl = smod_res[path]
            self.assertEqual(tmpl, soul_models.POE_MODEL)
            self.assertEqual(struct.unpack_from('<HBB', bfres_bytes, 0x0C), (0xFEFF, 12, 0), mesh_id)
            self.assertEqual(struct.unpack_from('<HH', bfres_bytes, 0xEC), (1, 2), mesh_id)
            fmdl = struct.unpack_from('<Q', bfres_bytes, 0x28)[0]
            self.assertNotEqual(struct.unpack_from('<Q', bfres_bytes, fmdl + 0x48)[0], 0, mesh_id)
            self.assertGreaterEqual(struct.unpack_from('<H', bfres_bytes, fmdl + 0x6E)[0], 1, mesh_id)
            self.assertEqual(struct.unpack_from('<H', bfres_bytes, fmdl + 0x70)[0], 0, mesh_id)
            fmat0 = struct.unpack_from('<Q', bfres_bytes, fmdl + 0x38)[0]
            fmat_c = struct.unpack_from('<H', bfres_bytes, fmdl + 0x6C)[0]
            for m_idx in range(fmat_c):
                self.assertEqual(
                    struct.unpack_from('<H', bfres_bytes, fmat0 + m_idx * 0xB0 + 0xA0)[0],
                    m_idx,
                    f'{mesh_id}: FMAT[{m_idx}].sectionIndex',
                )
            param_dicts = bfres_writer.resolve_external_shader_dicts(bfres_bytes, ext_strings)
            self.assertTrue(param_dicts, mesh_id)
            for pdict in param_dicts:
                self.assertGreaterEqual(bfres_writer.lookup_resdic(pdict, 'gsys_material_id'), 0, mesh_id)
            # Every grafted native enemy material parses cleanly through material_params.
            mats = song_models.material_params(bfres_bytes)
            self.assertTrue(mats, mesh_id)
            for old_tex, new_tex in remaps:
                self.assertIn(_text(new_tex), bfres_bytes)
                self.assertNotIn(_text(old_tex), bfres_bytes)

        rows = {r['__RowId']: r for r in codec.load(smod_mod[song_models.ACTOR_INFO])['root']}
        # Wallmaster shares Floormaster's project at song-harp scale; ModelVariationAnims/Fmab stripped.
        wall_actor = soul_catalog.soul_actor('Soul (Wallmaster)')
        self.assertEqual(rows[wall_actor]['ModelProjectName'], 'Soul_Floormaster')
        self.assertNotIn('ModelVariationFmabName', rows[wall_actor])
        self.assertNotIn('ASInfoAutoPlayMaterials', rows[wall_actor])
        wall_min, wall_max = rows[wall_actor]['ModelAabbMin'], rows[wall_actor]['ModelAabbMax']
        wall_span = max(wall_max[k] - wall_min[k] for k in ('X', 'Y', 'Z'))
        self.assertAlmostEqual(wall_span, soul_models.SOUL_TARGET_EXTENT, places=3)
        self.assertGreaterEqual(wall_min['Y'], 0.0)
        wall_pack = sarc(smod_packs[f'Pack/Actor/{wall_actor}.pack.zs'])
        wall_minfo = codec.load(wall_pack[f'Component/ModelInfo/{wall_actor}.engine__component__ModelInfo.bgyml'])['root']
        self.assertNotIn('ModelVariationAnims', wall_minfo)
        self.assertEqual(wall_minfo['ModelProjectName'], 'Soul_Floormaster')

        # IronKnuckle now uses its dedicated 3D helmet model.
        ik_actor = soul_catalog.soul_actor('Soul (IronKnuckle)')
        self.assertIn(f'Pack/Actor/{ik_actor}.pack.zs', smod_packs)
        self.assertEqual(rows[ik_actor]['ModelProjectName'], 'Soul_IronKnuckle')

        # Regional souls stay on vanilla Obj_Spirit_Poe with variation FMAB intact.
        for fallback in ('Soul (Region:DekuTree)',):
            actor = soul_catalog.soul_actor(fallback)
            self.assertNotIn(f'Pack/Actor/{actor}.pack.zs', smod_packs)
            self.assertEqual(rows[actor]['ModelProjectName'], soul_models.POE_FMDB)
            self.assertIn('ModelVariationFmabName', rows[actor])

        # Audit all 44 built Soul_* models against Tex/*.bntx.zs (+ UnifyTex) and
        # Model.Product.110.bfsha compiled gsys_weight shader binaries + FVTX attributes.
        unify_doc = codec.load(self.read_raw('System/Gfx/UnifyTex.Product.100.byml.zs'))['root']
        unify_map = (
            {row['OriginalName']: row['UnifyName'] for row in unify_doc}
            if isinstance(unify_doc, list) else dict(unify_doc)
        )
        bfsha = self.read_raw('Shader/Model.Product.110.product.Nin_Ounce_NVN2.bfsha.zs')
        keys_off, dic_off = struct.unpack_from('<QQ', ext_strings, 0xB8)
        ext_cnt = struct.unpack_from('<I', ext_strings, dic_off + 4)[0]
        ext_by_hash = {
            struct.unpack_from('<Q', ext_strings, keys_off + 8 * i)[0]:
            bfres_writer._read_string(
                ext_strings, struct.unpack_from('<Q', ext_strings, dic_off + 0x20 + 16 * i)[0],
            )
            for i in range(ext_cnt)
        }

        def resolve_key(bfres, val):
            if val in ext_by_hash:
                return ext_by_hash[val]
            return bfres_writer._read_string(bfres, val)

        def parse_bfsha_opts(arr_pos, dic_pos):
            cnt = struct.unpack_from('<I', bfsha, dic_pos + 4)[0]
            res = {}
            for i in range(cnt):
                pos = arr_pos + i * 0x28
                name_p, dic_p, _ = struct.unpack_from('<QQQ', bfsha, pos)
                name = bfres_writer._read_string(bfsha, name_p)
                vcnt = struct.unpack_from('<I', bfsha, dic_p + 4)[0]
                choices = {
                    bfres_writer._read_string(bfsha, struct.unpack_from('<Q', bfsha, dic_p + 0x18 + c * 16 + 8)[0]): c
                    for c in range(vcnt)
                }
                def_idx = struct.unpack_from('<H', bfsha, pos + 0x1A)[0]
                mask = struct.unpack_from('<I', bfsha, pos + 0x20)[0]
                word_idx, shift = struct.unpack_from('<BB', bfsha, pos + 0x24)
                res[name] = (choices, def_idx, word_idx, shift, mask)
            return res

        stat_opts = parse_bfsha_opts(0x2B8, 0xDE99D0)
        dyn_opts = parse_bfsha_opts(0x28B0, 0xDEA918)
        weight_choices_inv = {v: k for k, v in dyn_opts['gsys_weight'][0].items()}
        mat_assign_val = dyn_opts['gsys_assign_type'][0]['gsys_assign_material']
        non_gsys_masks = [0] * 21
        for oname, (_, _, w_idx, _, mask) in stat_opts.items():
            if not oname.startswith('gsys_'):
                non_gsys_masks[w_idx] |= mask

        weights_by_masked = {}
        for p in range(23346):
            k = struct.unpack_from('<22I', bfsha, 0x1714C8 + p * 88)
            masked_k = tuple(k[i] & non_gsys_masks[i] for i in range(21))
            dyn_w = k[21]
            w_idx = (dyn_w & 0xF0000000) >> 28
            a_idx = (dyn_w & 0x07800000) >> 23
            if a_idx == mat_assign_val:
                weights_by_masked.setdefault(masked_k, set()).add(weight_choices_inv.get(w_idx, str(w_idx)))

        def fmat_masked_key(bfres, fm):
            sa_info = struct.unpack_from('<Q', bfres, fm + 0x10)[0]
            sr, _, _, _, _, ob_ptr, os_ptr, oi_ptr = struct.unpack_from('<8Q', bfres, sa_info)
            _, _, _, n_bool = struct.unpack_from('<IBBH', bfres, sa_info + 0x40)
            n_opt = struct.unpack_from('<H', bfres, sa_info + 0x48)[0]
            o_dic = struct.unpack_from('<Q', bfres, sr + 0x40)[0]
            o_dic_cnt = struct.unpack_from('<I', bfres, o_dic + 4)[0]
            opt_names = [
                resolve_key(bfres, struct.unpack_from('<Q', bfres, o_dic + 0x18 + i * 16 + 8)[0])
                for i in range(o_dic_cnt)
            ]
            opt_indices = struct.unpack_from(f'<{n_opt}H', bfres, oi_ptr) if oi_ptr else list(range(n_opt))
            fmat_opts = {}
            if ob_ptr and n_bool:
                words = struct.unpack_from(f'<{(n_bool + 31) // 32}I', bfres, ob_ptr)
                for bi in range(n_bool):
                    fmat_opts[opt_names[opt_indices[bi]]] = str((words[bi // 32] >> (bi % 32)) & 1)
            n_str = n_opt - n_bool
            if os_ptr and n_str > 0:
                for si in range(n_str):
                    fmat_opts[opt_names[opt_indices[n_bool + si]]] = resolve_key(
                        bfres, struct.unpack_from('<Q', bfres, os_ptr + 8 * si)[0],
                    )
            key = [0] * 21
            for oname, (choices, def_idx, w_idx, shift, mask) in stat_opts.items():
                if oname.startswith('gsys_'):
                    continue
                c_idx = choices[fmat_opts[oname]] if oname in fmat_opts else def_idx
                key[w_idx] = (key[w_idx] & ~mask) | ((c_idx << shift) & mask)
            return tuple(key)

        for mesh_id in sorted(soul_models.MESH_DONORS):
            project = soul_models.project_of_mesh(mesh_id)
            bfres_bytes, _ = smod_res[f'Model/{project}.{soul_models.POE_FMDB}.bfres.zs']
            fmdl = struct.unpack_from('<Q', bfres_bytes, 0x28)[0]
            fvtx0 = struct.unpack_from('<Q', bfres_bytes, fmdl + 0x20)[0]
            fshp0 = struct.unpack_from('<Q', bfres_bytes, fmdl + 0x28)[0]
            fmat0 = struct.unpack_from('<Q', bfres_bytes, fmdl + 0x38)[0]
            fshp_c, fmat_c = struct.unpack_from('<HH', bfres_bytes, fmdl + 0x6A)

            mat_info = []
            for m_idx in range(fmat_c):
                fm = fmat0 + m_idx * 0xB0
                mname = bfres_writer._read_string(bfres_bytes, struct.unpack_from('<Q', bfres_bytes, fm + 8)[0])
                tex_arr = struct.unpack_from('<Q', bfres_bytes, fm + 0x20)[0]
                tex_cnt = bfres_bytes[fm + 0xA2]
                tlist = [
                    bfres_writer._read_string(bfres_bytes, struct.unpack_from('<Q', bfres_bytes, tex_arr + ti * 8)[0])
                    for ti in range(tex_cnt)
                ]
                for tname in tlist:
                    tp = f'Tex/{tname}.bntx.zs'
                    if tp not in self.members and tp not in smod_res:
                        ut = unify_map.get(tname)
                        self.assertIsNotNone(ut, f'{mesh_id}.{mname}: unresolved texture {tname}')
                        self.assertIn(f'Tex/{ut}.bntx.zs', self.members, f'{mesh_id}.{mname}: missing unified {ut}')
                sa_info = struct.unpack_from('<Q', bfres_bytes, fm + 0x10)[0]
                sr = struct.unpack_from('<Q', bfres_bytes, sa_info)[0]
                adict = struct.unpack_from('<Q', bfres_bytes, sr + 0x30)[0]
                acnt = struct.unpack_from('<I', bfres_bytes, adict + 4)[0]
                req = [
                    resolve_key(bfres_bytes, struct.unpack_from('<Q', bfres_bytes, adict + 0x18 + i * 16 + 8)[0])
                    for i in range(acnt)
                ]
                mat_info.append((mname, tlist, req, fmat_masked_key(bfres_bytes, fm)))

            for s_idx in range(fshp_c):
                fs = fshp0 + s_idx * 0x60
                mi = struct.unpack_from('<H', bfres_bytes, fs + 0x52)[0]
                fv_i = struct.unpack_from('<H', bfres_bytes, fs + 0x56)[0]
                vtx_skin = bfres_bytes[fs + 0x5A]
                fv = fvtx0 + fv_i * 0x58
                attr_arr = struct.unpack_from('<Q', bfres_bytes, fv + 8)[0]
                st_arr = struct.unpack_from('<Q', bfres_bytes, fv + 0x38)[0]
                stride = struct.unpack_from('<I', bfres_bytes, st_arr)[0]
                attr_cnt, _, _, _, skin_inf, _ = struct.unpack_from('<BBHIHH', bfres_bytes, fv + 0x4C)
                have = {}
                attr_offs = {}
                for a in range(attr_cnt):
                    aname = bfres_writer._read_string(
                        bfres_bytes, struct.unpack_from('<Q', bfres_bytes, attr_arr + a * 16)[0],
                    )
                    afmt, _, aoff, _ = struct.unpack_from('<HHHH', bfres_bytes, attr_arr + a * 16 + 8)
                    have[aname] = afmt
                    attr_offs[aname] = aoff
                    self.assertLessEqual(
                        aoff + bfres_writer.ATTR_SIZES[afmt], stride,
                        f'{mesh_id}[{s_idx}] {aname} exceeds stride {stride}',
                    )
                if vtx_skin > 4:
                    self.assertEqual(attr_offs['_i1'] % 4, 0, f'{mesh_id}[{s_idx}] unaligned _i1')
                    self.assertEqual(
                        attr_offs['_w1'], attr_offs['_i1'] + 4,
                        f'{mesh_id}[{s_idx}] overlapping/misaligned _i1/_w1',
                    )
                    self.assertLessEqual(attr_offs['_w1'] + 4, stride, f'{mesh_id}[{s_idx}] _w1 exceeds stride')
                mname, tlist, req, sk = mat_info[mi]
                self.assertEqual(skin_inf, vtx_skin, f'{mesh_id}[{s_idx}] skin_inf mismatch')
                avail = weights_by_masked.get(sk, set())
                self.assertIn(
                    str(vtx_skin), avail,
                    f'{mesh_id}[{s_idx}] {mname}: vtxSkinCount={vtx_skin} missing from BFSHA {sorted(avail)}',
                )
                for ra in req:
                    if ra == '_w0' and vtx_skin <= 1:
                        continue
                    if ra in ('_i1', '_w1') and vtx_skin <= 4:
                        continue
                    self.assertIn(ra, have, f'{mesh_id}[{s_idx}] {mname}: missing attr {ra}')
                if mesh_id == 'FlyingPot':
                    self.assertEqual(tlist, ['Rock_Pot_A_04_Alb', 'Rock_Pot_A_04_Nrm', 'Rock_Pot_A_04_Rgh'])
                    for tname in tlist:
                        self.assertIn(f'Tex/{tname}.bntx.zs', self.members)
                    self.assertEqual(vtx_skin, 1)
                    self.assertEqual(have['_i0'], 0x0203)
                    self.assertNotIn('_w0', have)


if __name__ == '__main__':
    unittest.main()
