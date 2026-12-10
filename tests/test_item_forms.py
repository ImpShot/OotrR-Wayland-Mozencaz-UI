import _src_path  # noqa: F401  (src on sys.path)
import os
import unittest

from oot_rando.formats import byml_codec
from oot_rando.formats.inspect_resources import sarc
from oot_rando.game.item_forms import (DROP_PREFIX, DROP_TEMPLATE, GLOW_ACTOR, GLOW_ELINK, NATIVE_WORLD,
                                       WORLD_POUCH_FLAGS, WORLD_TEMPLATE,
                                       add_rsdb_rows, build_pack, canonical_of, form_actor, is_derived, underwater_actor,
                                       is_world_derived, pack_path, replacement_bundle_actor, resolve_components,
                                       _table_components)

# Components that make the gold token's AI save the skulltula it drops from
# (REALAZK pickup_pack/kit.rs, MIT, ae9e4063: REFS and LIFE_REF).
TOKEN_KIT_REFS = ('AIInfoRef', 'BlackboardRef', 'DeathRef', 'GameLifeConditionRef')


def doc(root):
    return byml_codec.dump({'endian': '<', 'version': 7, 'root': root})


def fake_packs():
    """Minimal gold-token template + bomb bag source, shaped like the game packs."""
    template = {
        f'Actor/{WORLD_TEMPLATE}.engine__actor__ActorParam.bgyml': doc({'Components': {
            'GameParameterTableRef': f'?GameParameter/GameParameterTable/{WORLD_TEMPLATE}.engine__actor__GameParameterTable.bgyml',
            'PouchContentRef': '?Component/PouchContentParam/Token.game__component__PouchContentParam.bgyml'}}),
        f'GameParameter/GameParameterTable/{WORLD_TEMPLATE}.engine__actor__GameParameterTable.bgyml': doc({
            '$parent': 'Work/GameParameter/GameParameterTable/Obj_Item_Base.engine__actor__GameParameterTable.gyml'}),
        'GameParameter/GameParameterTable/Obj_Item_Base.engine__actor__GameParameterTable.bgyml': doc({
            'Category': 'GameParameterTableDefault', 'Components': {
                'DropBoundParam': '?GameParameter/DropBoundParam/Obj_Item_Base.game__drop__DropBoundParam.bgyml'}}),
        'GameParameter/DropBoundParam/Obj_Item_Base.game__drop__DropBoundParam.bgyml': doc({'CliffHeight': 9.0}),
        'Component/PouchContentParam/Token.game__component__PouchContentParam.bgyml': doc({'DefaultAutoGet': True}),
    }
    expansion = '?GameParameter/ExpansionMaxNumActor/Item_BombBag_Small.game__actor__ExpansionMaxNumActor.bgyml'
    source = {
        'Actor/Item_BombBag_Small.engine__actor__ActorParam.bgyml': doc({'Components': {
            'GameParameterTableRef': '?GameParameter/GameParameterTable/Item_BombBag_Small.engine__actor__GameParameterTable.bgyml',
            'PouchContentRef': '?Component/PouchContentParam/BombBag.game__component__PouchContentParam.bgyml'}}),
        'GameParameter/GameParameterTable/Item_BombBag_Small.engine__actor__GameParameterTable.bgyml': doc({
            'Category': 'GameParameterTableDefault', 'Components': {
                'ExpansionMaxNumActor': expansion,
                'DropBoundParam': '?GameParameter/DropBoundParam/Other.game__drop__DropBoundParam.bgyml'}}),
        expansion[1:]: doc({'GameData': 'Bomb', 'MaxNum': 20}),
        'Component/PouchContentParam/BombBag.game__component__PouchContentParam.bgyml': doc({'GetType': 1}),
    }
    drop = {
        f'Actor/{DROP_TEMPLATE}.engine__actor__ActorParam.bgyml': doc({
            '$parent': 'Work/Actor/Obj_Item_Base.engine__actor__ActorParam.gyml', 'Components': {
                'CaptureRef': '?Component/CaptureParam/Item_DekuNut.game__component__CaptureParam.bgyml',
                'PouchContentRef': '?Component/PouchContentParam/Nut.game__component__PouchContentParam.bgyml'}}),
        'Actor/Obj_Item_Base.engine__actor__ActorParam.bgyml': doc({'Components': {
            'AIInfoRef': '?AI/AIInfo/DropItem.engine__actor__AIInfo.bgyml',
            'GameParameterTableRef': '?GameParameter/GameParameterTable/Obj_Item_Base.engine__actor__GameParameterTable.bgyml'}}),
        'Component/CaptureParam/Item_DekuNut.game__component__CaptureParam.bgyml': doc({}),
        'Component/PouchContentParam/Nut.game__component__PouchContentParam.bgyml': doc({'DefaultAutoGet': True}),
    }
    for path in ('GameParameter/GameParameterTable/Obj_Item_Base.engine__actor__GameParameterTable.bgyml',
                 'GameParameter/DropBoundParam/Obj_Item_Base.game__drop__DropBoundParam.bgyml'):
        drop[path] = template[path]
    template[GLOW_ELINK] = doc({'UserName': GLOW_ACTOR})   # the token's glow (GLOW_PACK)
    return {WORLD_TEMPLATE: template, DROP_TEMPLATE: drop, 'Item_BombBag_Small': source}


class DerivedGameParameterTests(unittest.TestCase):
    def test_derived_bomb_bag_keeps_bag_capacity(self):
        packs = fake_packs()
        raw, _ = build_pack('Obj_Rando_Item_BombBag_Small', packs.get, byml_codec)
        files = sarc(raw)
        components = resolve_components(files, 'Obj_Rando_Item_BombBag_Small', byml_codec)
        table = _table_components(files, components['GameParameterTableRef'], byml_codec)
        self.assertIn('ExpansionMaxNumActor', table)
        capacity = byml_codec.load(files[table['ExpansionMaxNumActor'][1:]])['root']
        self.assertEqual((capacity['GameData'], capacity['MaxNum']), ('Bomb', 20))
        # The pickup keeps the template's own drop parameters.
        self.assertEqual(table['DropBoundParam'],
                         '?GameParameter/DropBoundParam/Obj_Item_Base.game__drop__DropBoundParam.bgyml')

    @unittest.skipUnless(os.environ.get('OOT_NUP'), 'OOT_NUP absent')
    def test_real_derived_actors_carry_every_item_parameter(self):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries
        from oot_rando.game.world_maps import effective_members
        nup = Nup(os.environ['OOT_NUP'])
        d, members = dictionaries(nup), effective_members(nup)

        def read_pack(name):
            path = f'Pack/Actor/{name}.pack.zs'
            return sarc(decompress(nup.read(members[path]), d)) if path in members else None

        for canonical in ('Item_BombBag_Small', 'Item_BulletBag_Medium', 'Item_Quiver_Large',
                          'Item_Gauntlet_Silver', 'Item_NutBag_Small'):
            source = read_pack(canonical)
            wanted = set(_table_components(source, resolve_components(source, canonical, byml_codec)
                                           .get('GameParameterTableRef'), byml_codec))
            for derived in ('Obj_Rando_' + canonical, 'Shop_Rando_' + canonical):
                with self.subTest(derived=derived):
                    files = sarc(build_pack(derived, read_pack, byml_codec)[0])
                    components = resolve_components(files, derived, byml_codec)
                    table = _table_components(files, components['GameParameterTableRef'], byml_codec)
                    self.assertLessEqual(wanted, set(table))
                    for ref in table.values():
                        if isinstance(ref, str) and ref.startswith('?'):
                            self.assertIn(ref[1:], files)


class EnvironmentDropTests(unittest.TestCase):
    def test_replacement_bundle_keeps_requested_quantity(self):
        packs = fake_packs()
        canonical = 'TBox_DekuNutBundle'
        packs[canonical] = {
            f'Actor/{canonical}.engine__actor__ActorParam.bgyml': doc({'Components': {
                'PouchContentRef': '?Component/PouchContentParam/NutBundle.bgyml'}}),
            'Component/PouchContentParam/NutBundle.bgyml': doc({
                'BundleActor': 'Work/Actor/Item_DekuNut.engine__actor__ActorParam.gyml',
                'BundleActorNum': 3, 'IsBundle': True}),
        }
        actor = replacement_bundle_actor(canonical, 'drop')
        self.assertEqual(canonical_of(actor), canonical)
        self.assertLessEqual(len(actor), 25)
        files = sarc(build_pack(actor, packs.get, byml_codec)[0])
        components = resolve_components(files, actor, byml_codec)
        pouch = byml_codec.load(files[components['PouchContentRef'][1:]])['root']
        self.assertEqual(pouch['BundleActorNum'], 5)
        self.assertTrue(pouch['IsBundle'])
        self.assertEqual(pouch['PouchActor'], 'Work/Actor/Item_DekuNut.engine__actor__ActorParam.gyml')

    def test_drop_form_keeps_falling_native_pickups_and_converts_standing_ones(self):
        self.assertEqual(form_actor('TBox_Rupee_Green', 'drop'), 'Obj_Rupee_Green')
        self.assertEqual(form_actor('Item_Bottle_Milk', 'drop'), 'Obj_RandoDrop_Item_Bottle_Milk')
        self.assertEqual(form_actor('Item_Token_Gold', 'drop'), 'Obj_RandoDrop_Item_Token_Gold')
        self.assertEqual(form_actor('Obj_Heart_Piece', 'drop'), 'Obj_RandoDrop_Obj_Heart_Piece')

    def test_drop_names_round_trip(self):
        actor = DROP_PREFIX + 'Item_Hookshot'
        self.assertTrue(is_world_derived(actor))
        self.assertEqual(canonical_of(actor), 'Item_Hookshot')
        self.assertFalse(actor.startswith('Obj_Rando_'))

    def test_drop_is_built_on_the_falling_pickup(self):
        derived = DROP_PREFIX + 'Item_BombBag_Small'
        raw, template = build_pack(derived, fake_packs().get, byml_codec)
        self.assertEqual(template, f'Pack/Actor/{DROP_TEMPLATE}.pack.zs')
        files = sarc(raw)
        components = resolve_components(files, derived, byml_codec)
        # Behaviour inherited from Obj_Item_Base (DropItem AI), not the token's.
        self.assertEqual(components['AIInfoRef'], '?AI/AIInfo/DropItem.engine__actor__AIInfo.bgyml')
        self.assertNotIn('CaptureRef', components)
        # The game parameters inherited by the template still receive the item's.
        table = _table_components(files, components['GameParameterTableRef'], byml_codec)
        self.assertIn('ExpansionMaxNumActor', table)
        self.assertEqual(table['DropBoundParam'],
                         '?GameParameter/DropBoundParam/Obj_Item_Base.game__drop__DropBoundParam.bgyml')
        pouch = byml_codec.load(files[components['PouchContentRef'][1:]])['root']
        self.assertEqual({key: pouch[key] for key in WORLD_POUCH_FLAGS}, WORLD_POUCH_FLAGS)
        self.assertEqual(pouch['PouchActor'], 'Work/Actor/Item_BombBag_Small.engine__actor__ActorParam.gyml')

    def test_drop_rows_take_the_falling_pickup_and_the_item_pouch(self):
        def row(name, **extra):
            return dict({'__RowId': name}, **extra)
        tables = {'ActorInfo': [row(WORLD_TEMPLATE, DisplayRadius=300.0), row(DROP_TEMPLATE, DisplayRadius=40.0),
                                row('Item_Hookshot', FmdbName='Hookshot')],
                  'GameActorInfo': [row(WORLD_TEMPLATE, IsRespawn=True), row(DROP_TEMPLATE, IsRespawn=True)],
                  'PouchActorInfo': [row(WORLD_TEMPLATE, PouchCategory='KeyItem'),
                                     row(DROP_TEMPLATE, PouchCategory='Material')]}
        actor = DROP_PREFIX + 'Item_Hookshot'
        add_rsdb_rows(tables, [actor])
        rows = {name: {r['__RowId']: r for r in t} for name, t in tables.items()}
        self.assertEqual(rows['ActorInfo'][actor]['DisplayRadius'], 40.0)
        self.assertEqual(rows['ActorInfo'][actor]['FmdbName'], 'Hookshot')
        # No pouch row for the item: the token's, never the deku nut's ammunition row.
        self.assertEqual(rows['PouchActorInfo'][actor]['PouchCategory'], 'KeyItem')


class SkulltulaDropTests(unittest.TestCase):
    def test_skulltula_drops_are_token_kits(self):
        self.assertEqual(form_actor('Item_Token_Gold', 'world', skulltula_drop=True), 'Obj_Token_Gold')
        self.assertEqual(form_actor('TBox_Rupee_Red', 'world', skulltula_drop=True), 'Obj_Rupee_Red_GS')
        self.assertEqual(form_actor('Obj_Heart_Piece', 'world', skulltula_drop=True), 'Obj_Heart_Piece_GS')
        self.assertEqual(form_actor('Item_Hookshot', 'world', skulltula_drop=True), 'Obj_Rando_Item_Hookshot')
        # Other world locations keep the native pickups.
        self.assertEqual(form_actor('TBox_Rupee_Red', 'world'), 'Obj_Rupee_Red')
        self.assertEqual(form_actor('Obj_Heart_Piece', 'world'), 'Obj_Heart_Piece')

    def test_kit_names_round_trip_and_fit(self):
        from oot_rando.patching.soul_adapter import MAX_ACTOR_NAME
        for canonical in NATIVE_WORLD:
            actor = form_actor(canonical, 'world', skulltula_drop=True)
            with self.subTest(actor=actor):
                if actor == WORLD_TEMPLATE:
                    self.assertFalse(is_derived(actor))
                    continue
                self.assertTrue(is_world_derived(actor))
                self.assertEqual(canonical_of(actor), canonical)
                self.assertLessEqual(len(actor), MAX_ACTOR_NAME)
        self.assertFalse(is_derived('Obj_Token_Gold_GS'))
        self.assertFalse(is_derived('Enemy_Unknown_GS'))

    def test_kit_keeps_token_behaviour_and_always_plays_get_event(self):
        packs = fake_packs()
        packs['TBox_Rupee_Red'] = {
            'Actor/TBox_Rupee_Red.engine__actor__ActorParam.bgyml': doc({'Components': {
                'ModelInfoRef': '?Component/ModelInfo/Obj_Rupee_Red.engine__component__ModelInfo.bgyml',
                'PouchContentRef': '?Component/PouchContentParam/Red.game__component__PouchContentParam.bgyml'}}),
            'Component/ModelInfo/Obj_Rupee_Red.engine__component__ModelInfo.bgyml': doc({'FmdbName': 'Rupee'}),
            'Component/PouchContentParam/Red.game__component__PouchContentParam.bgyml': doc({
                'PlayGetEventManyTimes': False}),
        }
        template = packs[WORLD_TEMPLATE]
        param = f'Actor/{WORLD_TEMPLATE}.engine__actor__ActorParam.bgyml'
        components = byml_codec.load(template[param])['root']['Components']
        components.update({key: f'Work/Component/{key}/Item_Token_Gold.gyml' for key in TOKEN_KIT_REFS})
        template[param] = doc({'Components': components})
        files = sarc(build_pack('Obj_Rupee_Red_GS', packs.get, byml_codec)[0])
        kit = resolve_components(files, 'Obj_Rupee_Red_GS', byml_codec)
        for key in TOKEN_KIT_REFS:
            self.assertEqual(kit[key], f'Work/Component/{key}/Item_Token_Gold.gyml')
        self.assertEqual(kit['ModelInfoRef'], '?Component/ModelInfo/Obj_Rupee_Red.engine__component__ModelInfo.bgyml')
        # No skulltula-shaped token aura, and no glow out of the water.
        self.assertEqual(kit['ELinkRef'], '')
        pouch = byml_codec.load(files[kit['PouchContentRef'][1:]])['root']
        self.assertEqual({key: pouch[key] for key in WORLD_POUCH_FLAGS}, WORLD_POUCH_FLAGS)
        self.assertEqual(pouch['PouchActor'], 'Work/Actor/TBox_Rupee_Red.engine__actor__ActorParam.gyml')


@unittest.skipUnless(os.environ.get('OOT_NUP'), 'OOT_NUP absent')
class RealPackNameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries
        from oot_rando.game.world_maps import effective_members
        cls.nup = Nup(os.environ['OOT_NUP'])
        cls.d, cls.members = dictionaries(cls.nup), effective_members(cls.nup)
        cls.decompress = staticmethod(decompress)

    @classmethod
    def tearDownClass(cls):
        cls.nup.stream.close()

    def read_raw(self, path):
        return self.decompress(self.nup.read(self.members[path]), self.d)

    def read_pack(self, name):
        path = f'Pack/Actor/{name}.pack.zs'
        return sarc(self.read_raw(path)) if path in self.members else None

    def test_replacement_ammo_packs_preserve_named_quantities(self):
        for canonical, count in (('TBox_DekuNutBundle', 5), ('Item_BombBundle_Small', 5),
                                 ('Item_BombchuBundle_Small', 5), ('Item_BombchuBundle_Large', 10),
                                 ('TBox_ArrowBundle_Small', 5), ('TBox_ArrowBundle_Medium', 10),
                                 ('TBox_ArrowBundle_Large', 30), ('TBox_DekuSeedBundle', 30)):
            for form in ('world', 'drop'):
                with self.subTest(canonical=canonical, form=form):
                    actor = replacement_bundle_actor(canonical, form)
                    self.assertLessEqual(len(actor), 25)
                    files = sarc(build_pack(actor, self.read_pack, byml_codec)[0])
                    components = resolve_components(files, actor, byml_codec)
                    pouch = byml_codec.load(files[components['PouchContentRef'][1:]])['root']
                    self.assertEqual(pouch['BundleActorNum'], count)
                    self.assertEqual(pouch['PouchActor'], pouch['BundleActor'])
                    self.assertTrue(pouch['IsBundle'])

    def test_soul_actor_name_is_its_own(self):
        """IsGet.<ActorName> is the flag the enemies wait for: it must be the soul's name."""
        from oot_rando.patching import soul_adapter
        item = 'Soul (Skulltula)'
        actor = soul_adapter.soul_actor(item)
        _, new = soul_adapter.build_soul_files(self.read_raw, [item])
        files = sarc(new[f'Pack/Actor/{actor}.pack.zs'][0])
        ref = resolve_components(files, actor, byml_codec)['ActorNameRef']
        self.assertEqual(ref.split('/')[-1].split('.')[0], actor)
        packs = {actor: files}
        derived = sarc(build_pack('Obj_Rando_' + actor, lambda n: packs.get(n) or self.read_pack(n), byml_codec)[0])
        ref = resolve_components(derived, 'Obj_Rando_' + actor, byml_codec)['ActorNameRef']
        self.assertEqual(ref.split('/')[-1].split('.')[0], actor)

    def test_soul_get_pose_only_lowers_the_y_offset(self):
        from oot_rando.patching import soul_adapter

        template = soul_adapter.TEMPLATE
        native = self.read_pack(template)
        native_ref = resolve_components(native, template, byml_codec)['PouchContentRef']
        original = byml_codec.load(native[native_ref[1:]])['root']
        items = ('Soul (Gohma)', 'Soul (Region:DekuTree)', 'Soul (NPC:Saria)', 'Soul (Lang:Kokiri)')
        _, new = soul_adapter.build_soul_files(self.read_raw, items)
        for item in items:
            with self.subTest(item=item):
                actor = soul_adapter.soul_actor(item)
                files = sarc(new[f'Pack/Actor/{actor}.pack.zs'][0])
                components = resolve_components(files, actor, byml_codec)
                pouch_ref = components['PouchContentRef']
                pouch = byml_codec.load(files[pouch_ref[1:]])['root']
                if item.startswith('Soul (Lang:'):
                    self.assertEqual(pouch_ref, native_ref)
                    self.assertEqual(pouch, original)
                    continue
                self.assertNotEqual(pouch_ref, native_ref)
                self.assertEqual(files[native_ref[1:]], native[native_ref[1:]])
                self.assertAlmostEqual(pouch['GetDemoOffsetPos']['Y'], original['GetDemoOffsetPos']['Y'] - 0.1)
                self.assertEqual(
                    {**pouch, 'GetDemoOffsetPos': {**pouch['GetDemoOffsetPos'], 'Y': original['GetDemoOffsetPos']['Y']}},
                    original,
                )
                derived = 'Obj_Rando_' + actor
                world = sarc(build_pack(derived, lambda n: files if n == actor else self.read_pack(n), byml_codec)[0])
                world_components = resolve_components(world, derived, byml_codec)
                world_pouch = byml_codec.load(world[world_components['PouchContentRef'][1:]])['root']
                self.assertNotIn('GetDemoOffsetPos', world_pouch)
                self.assertEqual(world[pouch_ref[1:]], files[pouch_ref[1:]])
                self.assertEqual(world[components['ModelInfoRef'][1:]], files[components['ModelInfoRef'][1:]])

    def _setters_after_push(self, raw):
        import ainb
        nodes = ainb.AINB.from_binary(raw).as_dict()['Nodes']
        push = next(n['Node Index'] for n in nodes if n['Name'] == 'OneShotPouchContentPushToPouchOwnInEvent')
        for node in nodes:
            children = [p['Node Index'] for p in node.get('Plugs', {}).get('Child', [])]
            if node['Node Type'] == 'Element_Sequential' and children and children[0] == push:
                return [nodes[i]['Parameters']['Inputs']['String'][0]['Default Value'] for i in children[1:]]
        return []

    def test_soul_get_event_writes_its_flag(self):
        """The game never writes IsGet for new names: the soul's own get event does."""
        from oot_rando.patching import soul_adapter
        from oot_rando.patching.repeatable_adapter import instrument_pickup_event, EVENT_PACK, EVENT_MEMBER
        item = 'Soul (DekuBaba)'
        actor = soul_adapter.soul_actor(item)
        _, new = soul_adapter.build_soul_files(self.read_raw, [item])
        files = sarc(new[f'Pack/Actor/{actor}.pack.zs'][0])
        components = resolve_components(files, actor, byml_codec)
        param = byml_codec.load(files[components['EventPerformerRef'][1:]])['root']
        self.assertEqual(param['EventUniqueAin'], soul_adapter.soul_event_ain(actor))
        member = soul_adapter.soul_event_member(actor)
        self.assertEqual(self._setters_after_push(files[member]), ['IsGet.' + actor])
        # World pickup (gold-token template) runs the same flagged event.
        packs = {actor: files}
        derived = 'Obj_Rando_' + actor
        world = sarc(build_pack(derived, lambda n: packs.get(n) or self.read_pack(n), byml_codec)[0])
        wc = resolve_components(world, derived, byml_codec)
        wparam = byml_codec.load(world[wc['EventPerformerRef'][1:]])['root']
        self.assertEqual(wparam['EventUniqueAin'], soul_adapter.soul_event_ain(actor))
        self.assertEqual(world[member], files[member])
        # First-collection pot pickup of a soul: check flag then soul flag.
        event = sarc(self.read_raw(EVENT_PACK))[EVENT_MEMBER]
        raw = instrument_pickup_event(event, 'Rando.Check.x', 'X.event.root', actor, ('IsGet.' + actor,))
        self.assertEqual(self._setters_after_push(raw), ['Rando.Check.x', 'IsGet.' + actor])

    def test_soul_is_member_of_native_isget_struct(self):
        """Chests add the soul by name (GetPouchContent): only the IsGet struct records it."""
        from oot_rando.patching import soul_adapter
        items = ['Soul (Gohma)', 'Soul (GohmaLarva)']
        modified, _ = soul_adapter.build_soul_files(self.read_raw, items)
        data = byml_codec.load(modified[soul_adapter.GAMEDATA])['root']['Data']
        struct = next(e for e in data['Struct'] if e['Hash'] == soul_adapter.murmur3('IsGet'))
        members = {m['Hash']: m['Value'] for m in struct['DefaultValue']}
        bools = {e['Hash'] for e in data['Bool']}
        for item in items:
            actor = soul_adapter.soul_actor(item)
            flag = soul_adapter.murmur3('IsGet.' + actor)
            self.assertEqual(members.get(soul_adapter.murmur3(actor)), flag)
            self.assertIn(flag, bools)
        original = byml_codec.load(self.read_raw(soul_adapter.GAMEDATA))['root']['Data']
        before = next(e for e in original['Struct'] if e['Hash'] == soul_adapter.murmur3('IsGet'))
        self.assertEqual(struct['DefaultValue'][:len(before['DefaultValue'])], before['DefaultValue'])
        self.assertEqual(len(struct['DefaultValue']), len(before['DefaultValue']) + len(items))

    def test_derived_heart_piece_is_contact_pickup(self):
        for canonical in ('Obj_Heart_Piece', 'Obj_Heart_Container'):
            with self.subTest(canonical=canonical):
                derived = form_actor(canonical, 'world', skulltula_drop=True)
                files = sarc(build_pack(derived, self.read_pack, byml_codec)[0])
                components = resolve_components(files, derived, byml_codec)
                self.assertIn('AutoPickUp', components['AttentionSenderRef'])
                self.assertEqual(components['ActorNameRef'].split('/')[-1].split('.')[0], canonical)
                pouch = byml_codec.load(files[components['PouchContentRef'][1:]])['root']
                self.assertEqual(pouch['PouchActor'], f'Work/Actor/{canonical}.engine__actor__ActorParam.gyml')

    def test_derived_world_pickup_glow(self):
        # An item with its own pickup effect and sound (Heart Piece) keeps them; a key
        # item without (Hover Boots) takes the token's hum, and under water only Ruto's
        # bottle's glow (17/11: a progressive Slingshot under water could not be seen;
        # 18/11: the token's own effect draws a skulltula-shaped aura, the moat
        # ocarina's an ocarina, and the glow is wanted under water only).
        for canonical, effect, sound in (('Obj_Heart_Piece', 'Obj_Heart_Piece', 'Obj_Heart_Piece'),
                                         ('Item_HoverBoot', GLOW_ACTOR, WORLD_TEMPLATE)):
            with self.subTest(canonical=canonical):
                derived = underwater_actor(form_actor(canonical, 'world', skulltula_drop=True))
                files = sarc(build_pack(derived, self.read_pack, byml_codec)[0])
                components = resolve_components(files, derived, byml_codec)
                self.assertIn(effect, components['ELinkRef'])
                self.assertIn(sound, components['SLinkRef'])
                user = byml_codec.load(files[components['ELinkRef'][1:]])['root']['UserName']
                self.assertEqual(user, effect)

    def test_key_item_glows_under_water_only(self):
        derived = form_actor('Item_HoverBoot', 'world')
        self.assertEqual(underwater_actor(derived), 'Obj_RandoWater_Item_HoverBoot')
        self.assertEqual(canonical_of(underwater_actor(derived)), 'Item_HoverBoot')
        self.assertTrue(is_world_derived(underwater_actor(derived)))
        self.assertEqual(underwater_actor('Obj_Rupee_Red'), 'Obj_Rupee_Red')   # native: own effect
        dry = resolve_components(sarc(build_pack(derived, self.read_pack, byml_codec)[0]), derived, byml_codec)
        self.assertEqual(dry['ELinkRef'], '')
        self.assertIn(WORLD_TEMPLATE, dry['SLinkRef'])

    def test_under_water_only_ground_glows_count_as_own(self):
        from oot_rando.game.item_forms import keeps_own_effect
        wet = underwater_actor(form_actor('Item_NayruLove', 'world'))
        # A spell's own effect shows nothing on a pickup: the token's glow under water.
        self.assertFalse(keeps_own_effect(wet, 'Item_NayruLove', 'Item_NayruLove'))
        self.assertTrue(keeps_own_effect(form_actor('Item_NayruLove', 'world'), 'Item_NayruLove', 'Item_NayruLove'))
        for canonical in ('Item_Stone_Forest', 'Obj_Heart_Piece'):
            self.assertTrue(keeps_own_effect(underwater_actor(form_actor(canonical, 'world', True)), canonical, canonical))

    def test_dropped_item_glows_under_water(self):
        packs = fake_packs()
        dry = DROP_PREFIX + 'Item_BombBag_Small'
        wet = underwater_actor(dry)
        self.assertEqual(wet, 'Obj_RandoWaterDrop_Item_BombBag_Small')
        self.assertEqual(canonical_of(wet), 'Item_BombBag_Small')
        raw, template = build_pack(wet, packs.get, byml_codec)
        self.assertEqual(template, f'Pack/Actor/{DROP_TEMPLATE}.pack.zs')
        files = sarc(raw)
        self.assertEqual(resolve_components(files, wet, byml_codec)['ELinkRef'], '?' + GLOW_ELINK)
        self.assertIn(GLOW_ELINK, files)
        files = sarc(build_pack(dry, packs.get, byml_codec)[0])
        self.assertEqual(resolve_components(files, dry, byml_codec)['ELinkRef'], '')

    def test_world_rows_take_the_token_glow_under_water(self):
        def row(name, **extra):
            return dict({'__RowId': name}, **extra)
        token = row(WORLD_TEMPLATE, ELinkUserName=WORLD_TEMPLATE, SLinkUserName=WORLD_TEMPLATE)
        tables = {'ActorInfo': [token, row('Item_HoverBoot', FmdbName='Boots'),
                                row('Obj_Heart_Piece', ELinkUserName='Obj_Heart_Piece', SLinkUserName='Obj_Heart_Piece'),
                                row('Item_Prog_Bow_1', ELinkUserName='Item_Medal_Forest')],
                  'GameActorInfo': [row(WORLD_TEMPLATE)], 'PouchActorInfo': [row(WORLD_TEMPLATE)]}
        boots = underwater_actor(form_actor('Item_HoverBoot', 'world', True))
        heart = underwater_actor(form_actor('Obj_Heart_Piece', 'world', True))
        bow = underwater_actor(form_actor('Item_Prog_Bow_1', 'world', True))
        dry = form_actor('Item_HoverBoot', 'world', True)
        add_rsdb_rows(tables, [boots, heart, bow, dry])
        rows = {r['__RowId']: r for r in tables['ActorInfo']}
        self.assertEqual((rows[boots]['ELinkUserName'], rows[boots]['FmdbName']), (GLOW_ACTOR, 'Boots'))
        self.assertEqual(rows[heart]['ELinkUserName'], 'Obj_Heart_Piece')
        # The medallion template's effect is not the token's own.
        self.assertEqual(rows[bow]['ELinkUserName'], GLOW_ACTOR)
        self.assertEqual(rows[boots]['ELinkUserName'], WORLD_TEMPLATE)   # main's token glow
        self.assertNotIn('ELinkUserName', rows[dry])   # out of the water: no glow

    def test_every_skulltula_drop_is_a_token_kit(self):
        """What REALAZK's kit check verifies (pickup_pack/kit.rs, MIT, ae9e4063): the
        token's AI, blackboard, death and life refs, a pouch that always plays the get
        event, and a pickup taken on contact. The kit names are free in the game."""
        token = resolve_components(self.read_pack(WORLD_TEMPLATE), WORLD_TEMPLATE, byml_codec)
        for canonical in NATIVE_WORLD:
            actor = form_actor(canonical, 'world', skulltula_drop=True)
            if actor == WORLD_TEMPLATE:
                continue
            with self.subTest(actor=actor):
                self.assertNotIn(f'Pack/Actor/{actor}.pack.zs', self.members)
                files = sarc(build_pack(actor, self.read_pack, byml_codec)[0])
                components = resolve_components(files, actor, byml_codec)
                for key in TOKEN_KIT_REFS + ('AttentionSenderRef', 'PhysicsRef'):
                    self.assertEqual(components[key], token[key], key)
                pouch = byml_codec.load(files[components['PouchContentRef'][1:]])['root']
                self.assertEqual({key: pouch.get(key) for key in WORLD_POUCH_FLAGS}, WORLD_POUCH_FLAGS)
                self.assertIs(pouch['DefaultAutoGet'], True)
                # The item's own resources (model, pouch, game parameters) travel in the pack.
                source = self.read_pack(canonical)
                for ref in components.values():
                    if isinstance(ref, str) and ref.startswith('?') and ref[1:] in source:
                        self.assertTrue(ref[1:] in files, ref)

    def test_environment_drops_fall_like_native_drops(self):
        """Pots, trees, rocks...: the DropItem AI (ExecuteDropBound), physics, blackboard
        and death of a native drop, none of the token's standing behaviour."""
        rupee = resolve_components(self.read_pack('Obj_Rupee_Green'), 'Obj_Rupee_Green', byml_codec)
        nut_pack = self.read_pack(DROP_TEMPLATE)
        nut = resolve_components(nut_pack, DROP_TEMPLATE, byml_codec)
        token = resolve_components(self.read_pack(WORLD_TEMPLATE), WORLD_TEMPLATE, byml_codec)
        self.assertEqual(nut['AIInfoRef'], '?AI/AIInfo/DropItem.engine__actor__AIInfo.bgyml')
        def read_resource(files, ref):
            return byml_codec.load(files[pack_path(ref)])['root']

        native_physics = read_resource(nut_pack, nut['PhysicsRef'])
        self.assertIn('/DropItem.phive', native_physics['ControllerSetPath'])
        native_controller = read_resource(nut_pack, native_physics['ControllerSetPath'])
        native_shapes = {shape['Name']: shape['FilePath'] for shape in native_controller['ShapeNamePathAry']}
        bound = _table_components(nut_pack, nut['GameParameterTableRef'], byml_codec)['DropBoundParam']
        for canonical in ('Item_Hookshot', 'TBox_Rupee_Red', 'Obj_Heart_Piece', 'Item_Token_Gold',
                          'Item_BombBag_Small', 'Item_Ocarina_Time', 'Item_Dungeon_SmallKey'):
            actor = DROP_PREFIX + canonical
            with self.subTest(actor=actor):
                files = sarc(build_pack(actor, self.read_pack, byml_codec)[0])
                components = resolve_components(files, actor, byml_codec)
                for key in ('AIInfoRef', 'BlackboardRef', 'DeathRef', 'AttentionSenderRef'):
                    self.assertEqual(components[key], rupee[key], key)
                self.assertEqual(components['EventPerformerRef'], nut['EventPerformerRef'])
                # Dev preserves the native DropItem physics/controller settings; only
                # their cache keys and the body/pickup shape paths get private copies.
                self.assertIn('/RandoDrop_Lift', components['PhysicsRef'])
                physics = read_resource(files, components['PhysicsRef'])
                controller_ref = physics.pop('ControllerSetPath')
                self.assertIn('/RandoDrop_Lift', controller_ref)
                self.assertEqual(physics, {k: v for k, v in native_physics.items() if k != 'ControllerSetPath'})
                controller = read_resource(files, controller_ref)
                edited_shapes = set()
                for shape in controller['ShapeNamePathAry']:
                    name = shape['Name']
                    if name in ('Body_Body', 'Tgt_TgtBody'):
                        self.assertIn('/RandoDrop_Lift', shape['FilePath'])
                        lifted = read_resource(files, shape['FilePath'])
                        native = read_resource(nut_pack, native_shapes[name])
                        self.assertLess(lifted['AutoCalc']['Min']['Y'], native['AutoCalc']['Min']['Y'])
                        for axis in ('X', 'Z'):
                            self.assertEqual(lifted['AutoCalc']['Min'][axis], native['AutoCalc']['Min'][axis])
                            self.assertEqual(lifted['AutoCalc']['Max'][axis], native['AutoCalc']['Max'][axis])
                        edited_shapes.add(name)
                        shape['FilePath'] = native_shapes[name]
                self.assertEqual(edited_shapes, {'Body_Body', 'Tgt_TgtBody'})
                self.assertEqual(controller, native_controller)
                for key in TOKEN_KIT_REFS:
                    self.assertNotEqual(components.get(key), token[key], key)
                self.assertNotIn('CaptureRef', components)
                own = resolve_components(self.read_pack(canonical), canonical, byml_codec)
                self.assertEqual(components['ActorNameRef'], own['ActorNameRef'])
                self.assertEqual(components['ModelInfoRef'], own['ModelInfoRef'])
                for key in ('AIInfoRef', 'DeathRef', 'BlackboardRef', 'EventPerformerRef'):
                    path = pack_path(nut[key])
                    self.assertEqual(files[path], nut_pack[path], key)
                self.assertEqual(_table_components(files, components['GameParameterTableRef'], byml_codec)['DropBoundParam'],
                                 bound)
                self.assertEqual(files[pack_path(bound)], nut_pack[pack_path(bound)])
                pouch = byml_codec.load(files[components['PouchContentRef'][1:]])['root']
                self.assertEqual({key: pouch.get(key) for key in WORLD_POUCH_FLAGS}, WORLD_POUCH_FLAGS)
                self.assertEqual(pouch['PouchActor'], f'Work/Actor/{canonical}.engine__actor__ActorParam.gyml')


if __name__ == '__main__':
    unittest.main()
