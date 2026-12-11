"""Per-check gold source models, with vanilla appearance after collection.

Only the shuffled instance changes actor type. Its hash, Presence, physics,
native AI and drop fields remain intact. Two model accesses share the original
geometry: native materials at access 0, gold at access 1. A parallel AI branch
selects their visibility from the existing saved collection flag. No additional
physical actor or Presence condition is introduced (both would change respawns).
"""
import copy
import hashlib
import struct
from pathlib import Path

from oot_rando.formats import byml_codec as codec
from oot_rando.game.item_forms import resolve_components, pack_path
from oot_rando.game.randomizer_categories import SIGN_ACTORS
from oot_rando.patching.repeatable_adapter import (
    ACTOR_DROP_TYPE, DROP_BLACKBOARD, DROP_PARAM_DEFAULT, EVENT_PACK, EVENT_MEMBER, ainb_default, stable_guid,
)
from oot_rando.patching.song_models import read_pointer, read_u16, read_u32, read_name
from oot_rando.formats.inspect_resources import decompress
from oot_rando.formats.inspect_resources import sarc

ASSETS = Path(__file__).with_name('source_textures')
REMAPS = {
    'Rock_Pot_A_Alb': 'random_pot_Alb',
    **{f'Rock_Pot_A_{i:02}_Alb': 'random_pot_Alb' for i in range(2, 9)},
    'Plant_LiftGrass_A_02_Alb': 'random_bush_00000010_Alb',
    'Obj_Plant_Grass_A_03_Alb': 'random_grass_0000004_Alb',
    'MT_Rock_LiftRock_A_01_Alb': 'random_rock_000000002_Alb',
    'Obj_BrokenRock_A_01_A_Alb': 'random_rock_000000002_Alb',
    'Obj_BrokenRock_A_02_A_Alb': 'random_rock_000000002_Alb',
    'Obj_BrokenBox_A_04_Alb': 'random_crate_gold2_Alb',
    'Stone_BrokenBox_A_Alb': 'random_crate_gold_Alb',
    'Obj_HidingHole_Beehive_A_Alb': 'random_beehive_000000001_Alb',
    'Tree_SpruceTrunk_B_01_Alb': 'random_tree_trunk_v01_Alb',
    'Obj_Tree_A_Billboard_01_Alb': 'random_tree_billboard01_Alb',
    'Obj_SmallFarm_A_01_Soils_B_Alb': 'random_bean_soil_00000001_Alb',
    'Wood_SignBoard_A_Alb': 'random_signboard_Alb',
    'Wood_SignBoard_Zora_A_Alb': 'random_signboard_zora_Alb',
    'Wood_GuidePost_A_Alb': 'random_guidepost_Alb',
    'Zora_GuidePost_A_Alb': 'rando_zora_guide_Alb',
}


def material_names(raw):
    """Every material, including LOD/billboard/shadow materials of a BFRES."""
    if raw[:4] != b'FRES':
        raise ValueError('Expected a native BFRES source model.')
    names = []
    models = read_pointer(raw, 0x28)
    for i in range(read_u16(raw, 0xdc)):
        model = models + i * 0x78
        materials = read_pointer(raw, model + 0x38)
        count = read_u32(raw, read_pointer(raw, model + 0x40) + 4)
        names.extend(read_name(raw, read_pointer(raw, materials + j * 0xb0 + 8)) for j in range(count))
    return sorted(set(names))


def gold_model(raw):
    """Remap albedo strings in place; preserve every geometry/shader offset."""
    result = bytearray(raw)
    used = {}
    for old, new in REMAPS.items():
        needle = struct.pack('<H', len(old)) + old.encode() + b'\0'
        offset = raw.find(needle)
        if offset < 0:
            continue
        if len(new) > len(old) or raw.find(needle, offset + 1) >= 0:
            raise ValueError('Unexpected source texture string: ' + old)
        result[offset:offset + len(needle)] = (struct.pack('<H', len(new)) + new.encode()
                                              + bytes(len(old) - len(new) + 1))
        used[old] = new
    return bytes(result), used


def _merged(pack, ref):
    chain = []
    while ref:
        root = codec.load(pack[pack_path(ref)])['root']
        chain.append(root)
        ref = root.get('$parent')
    merged = {}
    for root in reversed(chain):
        merged.update({k: copy.deepcopy(v) for k, v in root.items() if k != '$parent'})
    return merged


def visibility_ai(raw, flag, filename, materials, templates, *, suppress_tree_drop=False):
    """Run the native graph and a flag-driven model visibility branch together."""
    import ainb
    if raw is None:
        script = ainb.AINB()
        script.version, script.category = 0x408, 'AI'
        document = script.as_dict()
        document['Has Section 0x6C'] = True
        hold = copy.deepcopy(templates['hold'])
        hold.update({'Node Index': 0, 'Flags': ['Is Root Node']})
        document['Nodes'] = [hold]
        document['Commands'] = [{'Name': 'Root', 'GUID': stable_guid(flag + '/texture/command'),
                                 'Root Node Index': 0}]
    else:
        document = ainb.AINB.from_binary(raw).as_dict()
    nodes = document['Nodes']
    if suppress_tree_drop:
        # Skulltula bonk trees must never invoke OneShotDropDrop (only ActorLogicTree.IsShake
        # pops out Enemy_Skulltula_Gold); swap any native OneShotDropDrop node to a no-op
        # ExecuteGenericDummyAction in place so the tree never drops bonus rupees/hearts.
        for idx, node in enumerate(nodes):
            if node.get('Name') == 'OneShotDropDrop':
                noop = copy.deepcopy(templates['hold'])
                noop.update({
                    'Node Index': node['Node Index'],
                    'GUID': node['GUID'],
                    'Flags': [],
                    'Queries': [],
                    'Attachments': [],
                    'XLink Actions': [],
                    'Plugs': {},
                    'Parameters': {'Inputs': {}, 'Outputs': {}},
                })
                nodes[idx] = noop
    if len(document['Commands']) != 1 or document['Commands'][0]['Name'] != 'Root':
        raise ValueError('Unexpected source AI commands.')
    old_root = document['Commands'][0]['Root Node Index']
    nodes[old_root]['Flags'] = [f for f in nodes[old_root]['Flags'] if f != 'Is Root Node']

    def add(template, purpose):
        node = copy.deepcopy(template)
        node.update({'Node Index': len(nodes), 'GUID': stable_guid(flag + '/texture/' + purpose),
                     'Flags': [], 'Queries': [], 'Attachments': [], 'XLink Actions': [], 'Plugs': {}})
        nodes.append(node)
        return node

    query = add(templates['query'], 'query')
    query['Flags'] = ['Is Query']
    query['Parameters']['Inputs']['String'] = [ainb_default('GameDataFullName', flag)]
    for prop in query['Properties'].get('Bool', []):
        if prop['Name'] == 'OutputOnlyOnEnter':
            prop['Default Value'] = False
    inverse = add(templates['invert'], 'inverse')
    inverse['Flags'] = ['Is Query']
    inverse['Queries'] = [query['Node Index']]
    inverse['Parameters'] = {'Inputs': {'Bool': [{'Name': 'Bool', 'Default Value': False,
        'Node Index': query['Node Index'], 'Output Index': 0, 'Flags': []}]},
        'Outputs': {'Bool': [{'Name': 'Bool', 'Is Output': True}]}}
    inverse['Plugs'] = {'Generic': [{'Node Index': query['Node Index'], 'Name': 'Bool'}]}
    for prop in inverse['Properties'].get('Bool', []):
        if prop['Name'] == 'OutputOnlyOnEnter':
            prop['Default Value'] = False
    children = [{'Node Index': old_root, 'Name': ''}]
    for access, signal in ((0, query), (1, inverse)):
        for material in materials:
            action = add(templates['visible'], f'{access}/{material}')
            for prop in action['Properties']['Bool']:
                if prop['Name'] == 'ExecuteEveryFrame':
                    prop['Default Value'] = True
            action['Queries'] = [signal['Node Index']]
            action['Parameters'] = {'Inputs': {
                'Int': [ainb_default('ModelAccessIndex', access)],
                'Bool': [{'Name': 'IsVisible', 'Default Value': False,
                          'Node Index': signal['Node Index'], 'Output Index': 0, 'Flags': []}],
                'String': [ainb_default('MaterialName', material)]}, 'Outputs': {}}
            action['Plugs'] = {'Generic': [{'Node Index': signal['Node Index'], 'Name': 'IsVisible'}]}
            children.append({'Node Index': action['Node Index'], 'Name': ''})
    # Cuttable wooden signs: Nintendo's vanilla CuttableSignboard has no DropComponent and
    # never calls OneShotDrop*. Follow Nintendo's own non-dying hit-to-drop pattern
    # (Obj_Gerudo_HangingSign_A_01 / Obj_Gerudo_CowBoneDecoration_A_01 / Obj_Tree):
    #   Step 0: if uncollected, reserve drop item + set ForceDropPos = HomePosition + (0, 0.75, 0)
    #   Step 1: wait until player attack / damage hits the sign's Tgt sensor / Signboard LifeParam
    #           (QuerySensorHitIsHitTgExtention(IsCheckPlayerAttackOnly=True).IsHit
    #            || QueryDamageCalculatorGetDamage().IsHit)
    #   Step 2: if still uncollected, execute OneShotDropDrop once
    #   Step 3: park forever on ExecuteGenericDummyAction (never double-drop on Lullaby repair)
    sign_ctrl = next((n for n in nodes if n.get('Name') == 'ExecuteCuttableSignboardControl'), None)
    needed_sign_tpls = ('drop', 'drop_reserve', 'drop_force_pos', 'home_pos', 'add_vec',
                        'bool_force_result', 'sensor_hit', 'dmg_hit', 'logic_or',
                        'bool_sel', 'seq')
    if sign_ctrl is not None and all(templates.get(k) for k in needed_sign_tpls):
        # Step 0: reserve drop actor & set spawn pos 0.75m above sign HomePosition when uncollected.
        drop_reserve = add(templates['drop_reserve'], 'sign_drop_reserve')
        for prop in (drop_reserve.get('Properties') or {}).get('Bool', []):
            if prop['Name'] == 'ExecuteEveryFrame':
                prop['Default Value'] = False
        drop_reserve['Parameters'] = {'Inputs': {}, 'Outputs': {}}

        home_pos = add(templates['home_pos'], 'sign_home_pos')
        home_pos['Flags'] = ['Is Query']
        for prop in (home_pos.get('Properties') or {}).get('Bool', []):
            if prop['Name'] == 'OutputOnlyOnEnter':
                prop['Default Value'] = False

        add_vec = add(templates['add_vec'], 'sign_drop_pos_add')
        add_vec['Flags'] = ['Is Query']
        add_vec['Queries'] = [home_pos['Node Index']]
        for prop in (add_vec.get('Properties') or {}).get('Bool', []):
            if prop['Name'] == 'OutputOnlyOnEnter':
                prop['Default Value'] = False
        add_vec['Parameters'] = {
            'Inputs': {
                'Vector3F': [
                    {'Name': 'InputA', 'Default Value': (0.0, 0.0, 0.0),
                     'Node Index': home_pos['Node Index'], 'Output Index': 0, 'Flags': []},
                    {'Name': 'InputB', 'Default Value': (0.0, 0.75, 0.0),
                     'Node Index': -1, 'Output Index': 0, 'Flags': ['Uses Default']},
                ],
            },
            'Outputs': {'Vector3F': [{'Name': 'Result', 'Is Output': True}]},
        }

        set_force_pos = add(templates['drop_force_pos'], 'sign_set_force_pos')
        set_force_pos['Queries'] = [add_vec['Node Index']]
        for prop in (set_force_pos.get('Properties') or {}).get('Bool', []):
            if prop['Name'] == 'ExecuteEveryFrame':
                prop['Default Value'] = False
            elif prop['Name'] == 'IsForceAllPostureType':
                prop['Default Value'] = True
        set_force_pos['Parameters'] = {
            'Inputs': {
                'Vector3F': [
                    {'Name': 'Pos', 'Default Value': (0.0, 0.0, 0.0),
                     'Node Index': add_vec['Node Index'], 'Output Index': 0, 'Flags': []},
                ],
            },
            'Outputs': {},
        }
        home_pos['Plugs'] = {'Generic': [{'Node Index': add_vec['Node Index'], 'Name': 'HomePosition'}]}
        add_vec['Plugs'] = {'Generic': [{'Node Index': set_force_pos['Node Index'], 'Name': 'Result'}]}

        reserve_seq = add(templates['seq'], 'sign_reserve_seq')
        for prop in (reserve_seq.get('Properties') or {}).get('Bool', []):
            if prop['Name'] == 'IsLoop':
                prop['Default Value'] = False
            elif prop['Name'] == 'IsUpdateNextInFrame':
                prop['Default Value'] = True
        reserve_seq['Parameters'] = {'Inputs': {}, 'Outputs': {}}
        reserve_seq['Plugs'] = {
            'Child': [
                {'Node Index': drop_reserve['Node Index'], 'Name': ''},
                {'Node Index': set_force_pos['Node Index'], 'Name': ''},
            ],
        }

        already_done = add(templates['hold'], 'sign_already_done')
        already_done['Parameters'] = {'Inputs': {}, 'Outputs': {}}

        init_sel = add(templates['bool_sel'], 'sign_init_sel')
        init_sel['Queries'] = [inverse['Node Index']]
        init_sel['Parameters'] = {
            'Inputs': {'Bool': [{'Name': 'Input', 'Default Value': False,
                                 'Node Index': inverse['Node Index'], 'Output Index': 0, 'Flags': []}]},
            'Outputs': {},
        }
        init_sel['Plugs'] = {
            'Generic': [{'Node Index': inverse['Node Index'], 'Name': 'Input', 'Unknown 1': 0, 'Unknown 2': 0}],
            'Child': [
                {'Node Index': reserve_seq['Node Index'], 'Name': 'True'},
                {'Node Index': already_done['Node Index'], 'Name': 'False'},
            ],
        }

        # Step 1: wait until a player attack or damage event hits the sign's Tgt sensor / LifeParam.
        sensor_hit = add(templates['sensor_hit'], 'sign_sensor_hit')
        sensor_hit['Flags'] = ['Is Query']
        for prop in (sensor_hit.get('Properties') or {}).get('Bool', []):
            if prop['Name'] == 'IsCheckPlayerAttackOnly':
                prop['Default Value'] = True
            elif prop['Name'] == 'IsIgnoreWeaponAttackByOther':
                prop['Default Value'] = True
            elif prop['Name'] == 'OutputOnlyOnEnter':
                prop['Default Value'] = False

        dmg_hit = add(templates['dmg_hit'], 'sign_dmg_hit')
        dmg_hit['Flags'] = ['Is Query']
        for prop in (dmg_hit.get('Properties') or {}).get('Bool', []):
            if prop['Name'] == 'OutputOnlyOnEnter':
                prop['Default Value'] = False

        any_hit = add(templates['logic_or'], 'sign_any_hit')
        any_hit['Flags'] = ['Is Query']
        any_hit['Queries'] = [sensor_hit['Node Index'], dmg_hit['Node Index']]
        for prop in (any_hit.get('Properties') or {}).get('Bool', []):
            if prop['Name'] == 'OutputOnlyOnEnter':
                prop['Default Value'] = False
        any_hit['Parameters'] = {
            'Inputs': {
                'Bool': [
                    {'Name': 'ValueA', 'Default Value': False,
                     'Node Index': sensor_hit['Node Index'], 'Output Index': 0, 'Flags': []},
                    {'Name': 'ValueB', 'Default Value': False,
                     'Node Index': dmg_hit['Node Index'], 'Output Index': 3, 'Flags': []},
                ],
            },
            'Outputs': {'Bool': [{'Name': 'Result', 'Is Output': True}]},
        }
        any_hit['Plugs'] = {
            'Generic': [
                {'Node Index': sensor_hit['Node Index'], 'Name': 'ValueA'},
                {'Node Index': dmg_hit['Node Index'], 'Name': 'ValueB'},
            ],
        }

        wait_hit = add(templates['bool_force_result'], 'sign_wait_hit')
        wait_hit['Queries'] = [any_hit['Node Index']]
        for prop in (wait_hit.get('Properties') or {}).get('Int', []):
            if prop['Name'] == 'FalseResult':
                prop['Default Value'] = 0
            elif prop['Name'] == 'TrueResult':
                prop['Default Value'] = 2
        wait_hit['Parameters'] = {
            'Inputs': {'Bool': [{'Name': 'Bool', 'Default Value': False,
                                 'Node Index': any_hit['Node Index'], 'Output Index': 0, 'Flags': []}]},
            'Outputs': {},
        }
        wait_hit['Plugs'] = {'Generic': [{'Node Index': any_hit['Node Index'], 'Name': 'Bool'}]}

        # Step 2: drop once if still uncollected, then Step 3 parks forever.
        drop_act = add(templates['drop'], 'sign_drop')
        for prop in (drop_act.get('Properties') or {}).get('Bool', []):
            if prop['Name'] == 'ExecuteEveryFrame':
                prop['Default Value'] = False
        drop_act['Parameters'] = {'Inputs': {}, 'Outputs': {}}

        noop_collected = add(templates['hold'], 'sign_drop_collected')
        noop_collected['Parameters'] = {'Inputs': {}, 'Outputs': {}}

        uncollected_sel = add(templates['bool_sel'], 'sign_uncollected_sel')
        uncollected_sel['Queries'] = [inverse['Node Index']]
        uncollected_sel['Parameters'] = {
            'Inputs': {'Bool': [{'Name': 'Input', 'Default Value': False,
                                 'Node Index': inverse['Node Index'], 'Output Index': 0, 'Flags': []}]},
            'Outputs': {},
        }
        uncollected_sel['Plugs'] = {
            'Generic': [{'Node Index': inverse['Node Index'], 'Name': 'Input', 'Unknown 1': 0, 'Unknown 2': 0}],
            'Child': [
                {'Node Index': drop_act['Node Index'], 'Name': 'True'},
                {'Node Index': noop_collected['Node Index'], 'Name': 'False'},
            ],
        }

        drop_done = add(templates['hold'], 'sign_drop_done')
        drop_done['Parameters'] = {'Inputs': {}, 'Outputs': {}}

        sign_seq = add(templates['seq'], 'sign_drop_seq')
        for prop in (sign_seq.get('Properties') or {}).get('Bool', []):
            if prop['Name'] == 'IsLoop':
                prop['Default Value'] = False
            elif prop['Name'] == 'IsUpdateNextInFrame':
                prop['Default Value'] = True
        sign_seq['Parameters'] = {'Inputs': {}, 'Outputs': {}}
        sign_seq['Plugs'] = {
            'Child': [
                {'Node Index': init_sel['Node Index'], 'Name': ''},
                {'Node Index': wait_hit['Node Index'], 'Name': ''},
                {'Node Index': uncollected_sel['Node Index'], 'Name': ''},
                {'Node Index': drop_done['Node Index'], 'Name': ''},
            ],
        }
        children.append({'Node Index': sign_seq['Node Index'], 'Name': ''})
    root = add(templates['parallel'], 'root')
    root['Flags'] = ['Is Root Node']
    root['Parameters'] = {'Inputs': {}, 'Outputs': {}}
    root['Plugs'] = {'Child': children}
    document['Commands'][0]['Root Node Index'] = root['Node Index']
    document['Filename'] = filename
    script = ainb.AINB.from_dict(document)
    # ainb 0.2.17 otherwise writes a 0x30-byte empty blackboard for v0x408,
    # while its offsets reserve 0x38 bytes (the native beehive has no entries).
    if script.blackboard is None:
        from ainb.blackboard import Blackboard
        script.blackboard = Blackboard()
    result = script.to_binary()
    if ainb.AINB.from_binary(result).as_dict() != document:
        raise ValueError('Source visibility AI failed readback.')
    return result


def build_files(records, maps, raw_maps, read_pack, read_raw, tables):
    """Build source packs/models/textures and repoint only shuffled map instances."""
    import ainb
    if not any(r['kind'] == 'pickup' and r.get('variants') for r in records):
        return {}
    global_ai = sarc(read_raw(EVENT_PACK))
    event = ainb.AINB.from_binary(global_ai[EVENT_MEMBER]).as_dict()['Nodes']
    stalchild = ainb.AINB.from_binary(global_ai['AI/Enemy_Stalchild.utility.root.ainb']).as_dict()['Nodes']
    def find(nodes, name):
        return next(n for n in nodes if n['Name'] == name or n['Node Type'] == name)
    templates = {k: find(event, v) for k, v in {
        'query': 'QueryGetNonStructGameDataBool', 'invert': 'QueryInvertBool',
        'parallel': 'Element_Simultaneous',
        'hold': 'ExecuteGenericDummyAction'}.items()}
    templates['visible'] = find(stalchild, 'OneshotModelSetMaterialVisible')
    templates['bool_sel'] = find(event, 'Element_BoolSelector')
    templates['seq'] = find(event, 'Element_Sequential')
    tree_pack = read_pack('Obj_Tree_A_01')
    if tree_pack and 'AI/Obj_Tree.root.ainb' in tree_pack:
        tree_nodes = ainb.AINB.from_binary(tree_pack['AI/Obj_Tree.root.ainb']).as_dict()['Nodes']
        templates['drop'] = find(tree_nodes, 'OneShotDropDrop')
        templates['dmg_hit'] = find(tree_nodes, 'QueryDamageCalculatorGetDamage')
    hanging_pack = read_pack('Obj_Gerudo_HangingSign_B_01')
    if hanging_pack and 'AI/Obj_Gerudo_HangingSign_A_01.root.ainb' in hanging_pack:
        hs_nodes = ainb.AINB.from_binary(hanging_pack['AI/Obj_Gerudo_HangingSign_A_01.root.ainb']).as_dict()['Nodes']
        for k, name in (
            ('drop_reserve', 'OneShotDropReserveDropItemCreate'),
            ('drop_force_pos', 'OneShotDropSetForceDropPos'),
            ('home_pos', 'QueryActorGetHomePosition'),
            ('add_vec', 'QueryMathAddVector3f'),
            ('bool_force_result', 'ExecuteGenericBoolForceResult'),
            ('sensor_hit', 'QuerySensorHitIsHitTgExtention'),
            ('logic_or', 'QueryLogicalDisjunction'),
        ):
            templates[k] = find(hs_nodes, name)
    files, documents, model_cache = {}, {}, {}
    row_index = {name: {r['__RowId']: r for r in rows} for name, rows in tables.items()}
    for record in records:
        for variant in record.get('variants', []):
            source = variant.get('source')
            if not source or record['kind'] != 'pickup':
                continue
            pack = read_pack(source)
            components = resolve_components(pack, source, codec)
            model = _merged(pack, components['ModelInfoRef'])
            project, fmdb = model['ModelProjectName'], model['FmdbName']
            model_path = f'Model/{project}.{fmdb}.bfres.zs'
            if model_path not in model_cache:
                raw = read_raw(model_path)
                gold, remaps = gold_model(raw)
                model_cache[model_path] = (gold, remaps, material_names(raw))
            gold, remaps, materials = model_cache[model_path]
            if not remaps:
                variant['texture_skip'] = 'No compatible supplied texture for ' + fmdb
                continue
            if model.get('SubModels'):
                raise ValueError('Source already has submodels: ' + source)
            gold_project = 'Rando_' + project
            files[f'Model/{gold_project}.{fmdb}.bfres.zs'] = (gold, model_path)
            for old, new in remaps.items():
                dest = f'Tex/{new}.bntx.zs'
                if dest not in files:
                    files[dest] = (decompress((ASSETS / (new + '.bntx.zstd')).read_bytes(), {}),
                                   f'Tex/{old}.bntx.zs')
            key = hashlib.sha256((record['flag'] + '/' + source).encode()).hexdigest()[:16]
            actor = 'Obj_RandoSource_' + key
            path = f'Pack/Actor/{actor}.pack.zs'
            if path not in files:
                cloned = dict(pack)
                model['SubModels'] = [{'FmdbName': fmdb, 'ModelProjectName': gold_project}]
                model['IsExclusiveControl'] = False
                model_ref = f'Component/ModelInfo/{actor}.engine__component__ModelInfo.bgyml'
                cloned[model_ref] = codec.dump({'endian': '<', 'version': 7, 'root': model})
                info = _merged(pack, components['AIInfoRef']) if components.get('AIInfoRef') else {}
                native_ai = 'AI/' + info['RootAIRef'].split('/')[-1] + 'b' if info.get('RootAIRef') else None
                filename = actor + '.root'
                is_gs_bonk_tree = (
                    source.startswith(('Obj_Tree', 'Land_Tree'))
                    and bool(record.get('gs_hash'))
                    and not record.get('actor')
                )
                try:
                    cloned['AI/' + filename + '.ainb'] = visibility_ai(
                        (pack.get(native_ai) or global_ai[native_ai]) if native_ai else None,
                        record['flag'], filename, materials, templates,
                        suppress_tree_drop=is_gs_bonk_tree)
                except Exception as error:
                    raise ValueError('Cannot build source texture AI for ' + source) from error
                info['RootAIRef'] = f'Work/AI/Root/{filename}.ain'
                info_ref = f'AI/AIInfo/{actor}.engine__actor__AIInfo.bgyml'
                cloned[info_ref] = codec.dump({'endian': '<', 'version': 7, 'root': info})
                # Disable pre-rendering: material selection must run before this source is drawn.
                override = {'ModelInfoRef': '?' + model_ref, 'AIInfoRef': '?' + info_ref}
                override['PreActorSettingRef'] = (
                    '?ActorSystem/PreActorSetting/ActorOnly.game__actor__PreActorSetting.bgyml')
                # Invincible trees drop via AI OneShotDropDrop, which rolls their default ""
                # DropTable (DropTable_ResourceSupply_00) instead of Dynamic.Drop__DropActor.
                # Replace the default "" DropTable on each shuffled tree pack with a 100%
                # single-item table pointing at its Obj_RandoOnce_* pickup actor.
                drop_actor = record.get('actor')
                if (source.startswith(('Obj_Tree', 'Land_Tree')) or source in SIGN_ACTORS) and drop_actor:
                    sub_ref = f'Work/Drop/DropSubTable/{actor}.game__drop__DropSubTable.gyml'
                    tbl_ref = f'Work/Drop/DropTable/{actor}.game__drop__DropTable.gyml'
                    drop_param_path = f'Component/DropParam/{actor}.game__component__DropParam.bgyml'
                    drop_item = {
                        'BadLuckValueRate': 1.0,
                        'DropActorName': f'Work/Actor/{drop_actor}.engine__actor__ActorParam.gyml',
                        'DropCreateCount': codec.U32(1),
                        'DropProbability': 100,
                        'IsReplace': False,
                        'MostDepletedResource': [],
                        'Type': codec.U32(ACTOR_DROP_TYPE),
                    }
                    cloned[pack_path(sub_ref)] = codec.dump({
                        'endian': '<', 'version': 7, 'root': {'Items': [drop_item]},
                    })
                    cloned[pack_path(tbl_ref)] = codec.dump({
                        'endian': '<', 'version': 7, 'root': {'DropTableName': '', 'SubTableList': [sub_ref]},
                    })
                    drop_tables = [tbl_ref]
                    if 'Drop/DropTable/Obj_Tree_None.game__drop__DropTable.bgyml' in cloned:
                        drop_tables.append('Work/Drop/DropTable/Obj_Tree_None.game__drop__DropTable.gyml')
                    cloned[drop_param_path] = codec.dump({
                        'endian': '<', 'version': 7,
                        'root': {'$parent': DROP_PARAM_DEFAULT, 'DropTableResourceList': drop_tables},
                    })
                    override['DropRef'] = '?' + drop_param_path
                    if source in SIGN_ACTORS:
                        default_drop_param = pack_path(DROP_PARAM_DEFAULT)
                        if default_drop_param not in cloned and tree_pack and default_drop_param in tree_pack:
                            cloned[default_drop_param] = tree_pack[default_drop_param]
                        if DROP_BLACKBOARD not in cloned and tree_pack and DROP_BLACKBOARD in tree_pack:
                            cloned[DROP_BLACKBOARD] = tree_pack[DROP_BLACKBOARD]
                        bb_info = _merged(pack, components['BlackboardRef']) if components.get('BlackboardRef') else {}
                        tables_list = list(bb_info.get('BlackboardParamTables') or [])
                        drop_bb_work = 'Work/' + DROP_BLACKBOARD.replace('.bgyml', '.gyml')
                        if drop_bb_work not in tables_list:
                            tables_list.append(drop_bb_work)
                        bb_info['BlackboardParamTables'] = tables_list
                        bb_ref = f'Component/Blackboard/BlackboardInfo/{actor}.engine__component__BlackboardInfo.bgyml'
                        cloned[bb_ref] = codec.dump({'endian': '<', 'version': 7, 'root': bb_info})
                        override['BlackboardRef'] = '?' + bb_ref
                elif is_gs_bonk_tree:
                    # Skulltula bonk trees must never roll DropTable_ResourceSupply_00 and drop
                    # a bonus rupee alongside the Gold Skulltula; in addition to neutering
                    # OneShotDropDrop in AI above, point every drop table (including inherited
                    # Obj_Tree / DropTable_ResourceSupply_00 entries inside the pack) at
                    # DropTable_None (Items: []).
                    none_sub = 'Work/Drop/DropSubTable/DropTable_None.game__drop__DropSubTable.gyml'
                    empty_tbl = f'Work/Drop/DropTable/{actor}_Empty.game__drop__DropTable.gyml'
                    drop_param_path = f'Component/DropParam/{actor}.game__component__DropParam.bgyml'
                    empty_sub_bytes = codec.dump({'endian': '<', 'version': 7, 'root': {'Items': []}})
                    empty_tbl_bytes = codec.dump({
                        'endian': '<', 'version': 7, 'root': {'DropTableName': '', 'SubTableList': [none_sub]},
                    })
                    cloned[pack_path(none_sub)] = empty_sub_bytes
                    cloned[pack_path(empty_tbl)] = empty_tbl_bytes
                    res_sub = 'Drop/DropSubTable/DropTable_ResourceSupply_00.game__drop__DropSubTable.bgyml'
                    res_tbl = 'Drop/DropTable/DropTable_ResourceSupply_00.game__drop__DropTable.bgyml'
                    if res_sub in cloned:
                        cloned[res_sub] = empty_sub_bytes
                    if res_tbl in cloned:
                        cloned[res_tbl] = empty_tbl_bytes
                    drop_tables = [empty_tbl]
                    if 'Drop/DropTable/Obj_Tree_None.game__drop__DropTable.bgyml' in cloned:
                        drop_tables.append('Work/Drop/DropTable/Obj_Tree_None.game__drop__DropTable.gyml')
                    empty_param_bytes = codec.dump({
                        'endian': '<', 'version': 7,
                        'root': {'$parent': DROP_PARAM_DEFAULT, 'DropTableResourceList': drop_tables},
                    })
                    cloned[drop_param_path] = empty_param_bytes
                    tree_drop_param = 'Component/DropParam/Obj_Tree.game__component__DropParam.bgyml'
                    if tree_drop_param in cloned:
                        cloned[tree_drop_param] = empty_param_bytes
                    override['DropRef'] = '?' + drop_param_path
                cloned[f'Actor/{actor}.engine__actor__ActorParam.bgyml'] = codec.dump({
                    'endian': '<', 'version': 7, 'root': {
                        '$parent': f'Work/Actor/{source}.engine__actor__ActorParam.gyml', 'Components': override}})
                files[path] = (codec.build_sarc(cloned), f'Pack/Actor/{source}.pack.zs')
                for name in ('ActorInfo', 'GameActorInfo'):
                    row = copy.deepcopy(row_index[name][source])
                    row['__RowId'] = actor
                    # The second model and extra AI nodes need their own instance allocation.
                    if name == 'ActorInfo':
                        row['InstanceHeapSize'] = row.get('InstanceHeapSize', 0) * 2 + 0x10000
                        row['ModelProjectName'] = project
                        row['UsePreActorRenderer'] = False
                    tables[name].append(row)
                    row_index[name][actor] = row
            resource, index = variant['resource'], variant['index']
            if resource not in documents:
                documents[resource] = codec.load(raw_maps.get(resource, maps[resource]['raw']))
            original = documents[resource]['root']['Actors'][index]
            if original['Gyaml'] != source:
                raise ValueError('Source actor changed before texture selection.')
            original['Gyaml'] = actor
            variant['textured_actor'] = actor
    for resource, document in documents.items():
        raw_maps[resource] = codec.dump(document)
    for rows in tables.values():
        rows.sort(key=lambda r: r['__RowId'])
    return files


def collect_skulltula_source_records(plan, maps, raw_maps, options=None):
    """Build source-texture records for Skulltula bonk trees and bean soil patches.

    In Full Randomizer seeds (anything other than Standalone Forging), every Skulltula
    bonk tree (``Gimmick_SwayingTree_Skulltula_Gold_*``) gets a Triforce banner driven
    by its Skulltula's native ``IsGoldSkullDead.IsGoldSkullDead_<hash>`` flag, keeping
    the actor's vanilla drop table and AI group links intact. Magic Bean soft-soil
    patches (``Obj_SmallFarm_A_01`` / ``Obj_SmallFarm_A_02`` beside an
    ``Enemy_Skulltula_Gold`` with ``Enemy_Skulltula_Gold_IsMagicBeanSoil``) receive
    Triforce banners only when overworld Skulltulas are randomized
    (``tokensanity in ('overworld', 'all')``).
    """
    from oot_rando.logic.rando_options import is_standalone_forging

    opts = options if isinstance(options, dict) else ((plan or {}).get('settings') or {})
    include_trees = not is_standalone_forging(opts)
    include_beans = opts.get('tokensanity', 'off') in ('overworld', 'all')
    skip_castle = bool(opts.get('skip_child_zelda'))
    if not (include_trees or include_beans) or not maps:
        return []
    by_gs = {}
    for res in sorted(maps):
        if skip_castle and '/HyruleCastle/' in res:
            continue
        if res in raw_maps and raw_maps[res] is not None:
            root = codec.load(raw_maps[res])['root']
        else:
            entry = maps[res]
            root = entry.get('root')
            if root is None and entry.get('raw') is not None:
                root = codec.load(entry['raw'])['root']
        if not isinstance(root, dict):
            continue
        actors = root.get('Actors', ())
        by_hash = {int(a['Hash']): (idx, a) for idx, a in enumerate(actors) if isinstance(a.get('Hash'), int)}
        gs_hashes = {
            h for h, (_, a) in by_hash.items()
            if str(a.get('Gyaml', '')) == 'Enemy_Skulltula_Gold'
        }
        if not gs_hashes:
            continue
        # 1. Skulltula bonk trees via Gimmick_SwayingTree_Skulltula_Gold_* AiGroup
        if include_trees:
            for group in root.get('AiGroups', ()):
                if 'SwayingTree_Skulltula_Gold' not in str(group.get('Logic', '')):
                    continue
                refs = [int(r['Reference']) for r in group.get('References', ()) if isinstance(r.get('Reference'), int)]
                gs_in_group = [h for h in refs if h in gs_hashes]
                if not gs_in_group:
                    continue
                gs_h = gs_in_group[0]
                for oh in refs:
                    if oh == gs_h or oh not in by_hash:
                        continue
                    idx, actor = by_hash[oh]
                    gy = actor.get('Gyaml', '')
                    if gy.startswith(('Obj_Tree', 'Land_Tree')):
                        by_gs.setdefault(gs_h, []).append({'resource': res, 'index': idx, 'source': gy})
        # 2. Magic Bean soft-soil patches beside Enemy_Skulltula_Gold_IsMagicBeanSoil
        if include_beans:
            for gs_h in sorted(gs_hashes):
                _, gs_actor = by_hash[gs_h]
                if not (gs_actor.get('Dynamic') or {}).get('Enemy_Skulltula_Gold_IsMagicBeanSoil'):
                    continue
                gx, gy_pos, gz = gs_actor.get('Translate', (0.0, 0.0, 0.0))
                for idx, actor in enumerate(actors):
                    gy = actor.get('Gyaml', '')
                    if gy not in ('Obj_SmallFarm_A_01', 'Obj_SmallFarm_A_02'):
                        continue
                    ax, ay, az = actor.get('Translate', (0.0, 0.0, 0.0))
                    if (ax - gx) ** 2 + (ay - gy_pos) ** 2 + (az - gz) ** 2 < 2.25:
                        by_gs.setdefault(gs_h, []).append({'resource': res, 'index': idx, 'source': gy})
    records = []
    for gs_h, variants in sorted(by_gs.items()):
        records.append({
            'kind': 'pickup',
            'flag': f'IsGoldSkullDead.IsGoldSkullDead_{gs_h}',
            'actor': None,
            'gs_hash': gs_h,
            'variants': variants,
        })
    return records


def persist_skulltula_dead_flags(gamedata_raw, gs_records):
    """Mark ``IsGoldSkullDead.IsGoldSkullDead_<hash>`` rows persistent in GameDataList."""
    if not gs_records:
        return gamedata_raw
    from oot_rando.patching.repeatable_adapter import murmur3
    target_hashes = {murmur3(r['flag']) for r in gs_records if r.get('flag')}
    if not target_hashes:
        return gamedata_raw
    document = codec.load(gamedata_raw)
    changed = False
    newly_saved = 0
    for row in document['root'].get('Data', {}).get('Bool', ()):
        if row.get('Hash') in target_hashes:
            if row.get('SaveFileIndex') != 0:
                newly_saved += 1
            row['SaveFileIndex'] = 0
            row['ResetTypeValue'] = 24
            changed = True
    if newly_saved and 'MetaData' in document['root']:
        grown = 8 * newly_saved
        meta = document['root']['MetaData']
        meta['SaveDataSize'][0] += grown
        meta['SaveDataOffsetPos'][0] += grown
        if 'AllDataSaveSize' in meta:
            meta['AllDataSaveSize'] += grown
        if 'AllDataSaveOffset' in meta:
            meta['AllDataSaveOffset'] += grown
    return codec.dump(document) if changed else gamedata_raw
