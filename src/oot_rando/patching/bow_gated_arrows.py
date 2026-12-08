"""Gate Elemental Arrows behind owning the Fairy Bow.

In the 2026 Remake's native ``PouchActorInfo`` and ``PouchTable``, holding
``Item_Arrow_Fire``, ``Item_Arrow_Ice``, or ``Item_Arrow_Light`` in the pouch
immediately exposes an equippable ``Bow`` weapon category (allowing Adult Link to
pull out a phantom bow, shoot elemental arrows, and fire normal arrows once MP
runs out — even when ``Weapon_Range_Bow`` has never been found). Disabling their
``IsUsableAdult`` UI flags in ``PouchTable`` also breaks selecting elemental
arrows after the Bow *is* found (see ``patching/elemental_arrows.py``).

Solution (modeled on ``patching/progressive.py`` and ``story_fixes.py``):
1. All chests, world pickups, cutscenes, shops, starting items, and multiworld
   gifts keep their native ``Item_Arrow_<Element>`` actors so item-get models,
   fanfares, and ``IsGet.Item_Arrow_<Element>`` tracker flags stay 100% native.
2. Three Key-Item placeholder actors (``Item_Held_Fire``, ``Item_Held_Ice``,
   ``Item_Held_Light``) are generated from the Forest Medallion KeyItem template
   using each arrow's native 3D model and pose, plus saved ``GameData`` Bool
   flags ``RandoHeldArrow.<Element>``.
3. ``ActionGuide/RandoBowGate`` (chained into ``ActionGuide`` and
   ``ActionGuideForShop`` right after ``RandoProgressive``, and backed by an
   acyclic ``Sequence/MainUpdate`` watcher for starting items, cutscenes, and
   existing saves) checks ``EventQueryIsExistInPouch('Weapon_Range_Bow', 1)``:
   - **Without Bow:** Any ``Item_Arrow_<Element>`` in the pouch sets
     ``RandoHeldArrow.<Element> = True``, is removed from the equippable pouch
     (``Num = -1``), and places ``Item_Held_<Element>`` into **Key Items** so the
     player sees their collected arrows in inventory while unable to equip or
     shoot a bow.
   - **With Bow:** Any ``RandoHeldArrow.<Element> == True`` clears the flag,
     removes ``Item_Held_<Element>`` from Key Items, and restores
     ``Item_Arrow_<Element>`` (``Num = 1``, duplicate-guarded) into the usable
     Bow arrow slots.
"""
from __future__ import annotations

import copy

from oot_rando.formats import byml_codec
from oot_rando.game.tracking_metadata import add_saved_flags
from oot_rando.patching.progressive import (
    ACTION_GUIDE,
    EVENT_SETTINGS as EVENT_SETTINGS,
    GUIDE_ENTRIES,
    MAIN_UPDATE as MAIN_UPDATE,
    WATCH_TEMPLATE_ANALYZED,
    WATCH_TEMPLATE_ROW,
    FlowEditor,
    actor_pose_parts,
    link,
)

ELEMENTS = ('Fire', 'Ice', 'Light')
BOW_POUCH_ACTOR = 'Weapon_Range_Bow'
GATE_ENTRY = 'RandoBowGate'
WATCH_EVENT = GATE_ENTRY

ARROW_ACTORS = {elem: f'Item_Arrow_{elem}' for elem in ELEMENTS}
HELD_ACTORS = {elem: f'Item_Held_{elem}' for elem in ELEMENTS}
HELD_FLAGS = {elem: f'RandoHeldArrow.{elem}' for elem in ELEMENTS}

ENGLISH_LABELS = {
    'Fire': (
        'Fire Arrows (Unstrung)',
        'Magical arrows of fire. Acquired, and held here until you own the Fairy Bow to equip them.',
    ),
    'Ice': (
        'Ice Arrows (Unstrung)',
        'Magical arrows of ice. Acquired, and held here until you own the Fairy Bow to equip them.',
    ),
    'Light': (
        'Light Arrows (Unstrung)',
        'Sacred arrows of light. Acquired, and held here until you own the Fairy Bow to equip them.',
    ),
}
FRENCH_LABELS = {
    'Fire': (
        'Flèches de Feu (sans arc)',
        "Des flèches magiques de feu. Acquises et conservées ici jusqu'à l'obtention de l'Arc des Fées.",
    ),
    'Ice': (
        'Flèches de Glace (sans arc)',
        "Des flèches magiques de glace. Acquises et conservées ici jusqu'à l'obtention de l'Arc des Fées.",
    ),
    'Light': (
        'Flèches de Lumière (sans arc)',
        "Des flèches sacrées de lumière. Acquises et conservées ici jusqu'à l'obtention de l'Arc des Fées.",
    ),
}

ELEMENTAL_ARROW_POUCH_EN = {
    'Fire': (
        'You acquired the Fire Arrows!',
        'Enchant arrows with fire! Acquired, and not placed in usable inventory unless you own the Fairy Bow.',
    ),
    'Ice': (
        'You acquired the Ice Arrows!',
        'Enchant arrows with ice! Acquired, and not placed in usable inventory unless you own the Fairy Bow.',
    ),
    'Light': (
        'You acquired the Light Arrows!',
        'Enchant arrows with sacred light! Acquired, and not placed in usable inventory unless you own the Fairy Bow.',
    ),
}
ELEMENTAL_ARROW_POUCH_FR = {
    'Fire': (
        'Vous avez acquis les Flèches de Feu !',
        "Enflammez vos flèches ! Acquises, elles n'entrent dans l'inventaire utilisable que si vous possédez l'Arc des Fées.",
    ),
    'Ice': (
        'Vous avez acquis les Flèches de Glace !',
        "Glacez vos flèches ! Acquises, elles n'entrent dans l'inventaire utilisable que si vous possédez l'Arc des Fées.",
    ),
    'Light': (
        'Vous avez acquis les Flèches de Lumière !',
        "Imprégnez vos flèches de lumière sacrée ! Acquises, elles n'entrent dans l'inventaire utilisable que si vous possédez l'Arc des Fées.",
    ),
}


def elemental_arrow_pouch_texts(element: str, language: str) -> dict[str, str]:
    table = ELEMENTAL_ARROW_POUCH_FR if language.endswith('fr') else ELEMENTAL_ARROW_POUCH_EN
    get_msg, get_cap = table[element]
    return {
        'GetMessage': get_msg,
        'GetCaption': get_cap,
    }


def patch_elemental_arrow_pouch_msbt(raw_archive: bytes, language: str) -> bytes:
    """Update native ``Item_Arrow_{Fire,Ice,Light}`` pickup messages in ``ActorMsg/PouchContent.msbt``."""
    from oot_rando.formats import msbt
    from oot_rando.formats.inspect_resources import sarc
    from oot_rando.patching.soul_adapter import MESSAGE_FILE

    files = dict(sarc(raw_archive))
    if MESSAGE_FILE not in files:
        return raw_archive
    message = msbt.load(files[MESSAGE_FILE])
    for elem in ELEMENTS:
        actor = ARROW_ACTORS[elem]
        for suffix, text in elemental_arrow_pouch_texts(elem, language).items():
            label = f'{actor}_{suffix}'
            raw = text.encode('utf-8') + b'\0'
            idx = message.labels.get(label)
            if idx is None:
                message.labels[label] = len(message.texts)
                message.texts.append(raw)
            else:
                message.texts[idx] = raw
    files[MESSAGE_FILE] = msbt.dump(message)
    return byml_codec.build_sarc(files)


def held_arrow_texts(element: str, language: str) -> dict[str, str]:
    if language.endswith('fr'):
        name, caption = FRENCH_LABELS[element]
        return {
            'Name': name,
            'Caption': caption,
            'GetMessage': f'Vous avez obtenu : {name} !',
            'GetCaption': caption,
        }
    name, caption = ENGLISH_LABELS[element]
    return {
        'Name': name,
        'Caption': caption,
        'GetMessage': f'You got {name}!',
        'GetCaption': caption,
    }


def held_arrow_specs(read_raw=None) -> list[dict]:
    specs = []
    for elem in ELEMENTS:
        actor = HELD_ACTORS[elem]
        lender = ARROW_ACTORS[elem]
        ev_name = f'RandoHeld_{elem}.event.root'
        spec = {
            'actor': actor,
            'model': lender,
            'event_name': ev_name,
            'event_member': f'AI/{ev_name}.ainb',
            'event_ain': f'Work/AI/Root/Event/{ev_name}.ain',
            'texts': (lambda language, elem=elem: held_arrow_texts(elem, language)),
        }
        if read_raw is not None:
            pose = actor_pose_parts(read_raw, lender)
            if pose is not None:
                spec['files'], spec['components'], spec['actor_info'] = pose
        specs.append(spec)
    return specs


def add_pouch_stock_entries(raw: bytes, actors) -> bytes:
    """Register ``PouchData.<actor>`` Struct & ``StockNum`` Int entries in ``GameDataList``.

    Registering ``PouchData.<actor>.StockNum`` (``SaveFileIndex = 0``, ``ResetTypeValue = 32``)
    ensures KeyItem placeholders persist visually in the Key Items grid across save & reload
    and allows live/offline GameData trainers to park and unpark them directly.
    """
    from oot_rando.patching.soul_adapter import TEMPLATE, murmur3

    actors = sorted(set(actors))
    if not actors:
        return raw
    document = byml_codec.load(raw)
    data, meta = document['root']['Data'], document['root']['MetaData']
    known = {int(e['Hash']) for entries in data.values() for e in entries if 'Hash' in e}

    pouch_struct = next(e for e in data['Struct'] if int(e['Hash']) == murmur3('PouchData'))
    pouch_members = pouch_struct['DefaultValue']
    present_pouch = {int(m['Hash']) for m in pouch_members}

    substruct_template = next(
        e for e in data['Struct'] if int(e['Hash']) == murmur3(f'PouchData.{TEMPLATE}')
    )
    int_template = next(
        e for e in data['Int'] if int(e['Hash']) == murmur3(f'PouchData.{TEMPLATE}.StockNum')
    )
    stock_member_hash = byml_codec.U32(murmur3('StockNum'))

    for actor in actors:
        actor_hash = murmur3(actor)
        struct_hash = murmur3(f'PouchData.{actor}')
        stock_hash = murmur3(f'PouchData.{actor}.StockNum')
        if actor_hash in present_pouch or struct_hash in known or stock_hash in known:
            raise ValueError('PouchData collision for ' + actor)
        pouch_members.append({'Hash': byml_codec.U32(actor_hash), 'Value': byml_codec.U32(struct_hash)})
        present_pouch.add(actor_hash)

        sub = copy.deepcopy(substruct_template)
        sub['Hash'] = byml_codec.U32(struct_hash)
        sub['DefaultValue'] = [{'Hash': stock_member_hash, 'Value': byml_codec.U32(stock_hash)}]
        data['Struct'].append(sub)
        known.add(struct_hash)

        int_entry = copy.deepcopy(int_template)
        int_entry['Hash'] = byml_codec.U32(stock_hash)
        int_entry['DefaultValue'] = 0
        data['Int'].append(int_entry)
        known.add(stock_hash)

    grown = 8 * len(actors)
    idx = int_template['SaveFileIndex']
    meta['SaveDataSize'][idx] += grown
    meta['SaveDataOffsetPos'][idx] += grown
    meta['AllDataSaveSize'] += grown
    meta['AllDataSaveOffset'] += grown
    return byml_codec.dump(document)


def build_held_arrow_files(read_raw, message_archives=()):
    """Build KeyItem packs, RSDB rows, texts, ``PouchData`` stocks, and saved ``RandoHeldArrow.*`` flags."""
    from oot_rando.patching.soul_adapter import GAMEDATA, build_item_files

    modified, new = build_item_files(read_raw, held_arrow_specs(read_raw), message_archives)
    for m_path in message_archives:
        lang = m_path.split('/')[-1].split('.')[0]
        cur_mal = modified[m_path] if m_path in modified else read_raw(m_path)
        modified[m_path] = patch_elemental_arrow_pouch_msbt(cur_mal, lang)
    raw = modified.get(GAMEDATA)
    raw = add_pouch_stock_entries(
        raw if raw is not None else read_raw(GAMEDATA),
        HELD_ACTORS.values(),
    )
    modified[GAMEDATA] = add_saved_flags(
        raw,
        {HELD_FLAGS[elem]: False for elem in ELEMENTS},
    )
    return modified, new


def _pouch_change_params(actor: str, num: int) -> dict:
    return {
        'Actor': actor,
        'Num': num,
        'IsEquipDIrect': False,
        'IsSetMessageTargetActorName': False,
        'IsGetEvent': False,
    }


def add_bow_gate(raw: bytes) -> tuple[bytes, dict]:
    """Add ``RandoBowGate`` to ``ActionGuide`` and run it in both item-get entries."""
    from evfl.entry_point import EntryPoint
    from evfl.util import make_index

    editor = FlowEditor(raw, ACTION_GUIDE)
    chart = editor.chart
    entries = {e.name: e for e in chart.entry_points}
    if any(name not in entries or entries[name].main_event.v is None for name in GUIDE_ENTRIES):
        raise ValueError('Unexpected ActionGuide flow.')
    if GATE_ENTRY in entries or any(e.name.startswith('RandoBowGate') for e in chart.events):
        raise ValueError('ActionGuide flow already has RandoBowGate.')

    # 1. Divert branch (when Link does NOT own Weapon_Range_Bow):
    #    For each elemental arrow currently in the Pouch, mark RandoHeldArrow.<E> = True,
    #    remove Item_Arrow_<E> (Num = -1), and add KeyItem Item_Held_<E> (Num = 1) if absent.
    divert_next = None
    for elem in reversed(ELEMENTS):
        arrow = ARROW_ACTORS[elem]
        held = HELD_ACTORS[elem]
        flag = HELD_FLAGS[elem]

        add_key = editor.action(
            f'RandoBowGate_AddHeld_{elem}',
            'PouchSystemActor',
            'EventTriggerAddOrRemovePouchContent',
            _pouch_change_params(held, 1),
        )
        link(add_key, divert_next)

        has_key = editor.switch(
            f'RandoBowGate_HasHeld_{elem}',
            'PouchSystemActor',
            'EventQueryIsExistInPouch',
            {'Actor': held, 'Num': 1},
            divert_next,
            add_key,
        )

        take_arrow = editor.action(
            f'RandoBowGate_TakeArrow_{elem}',
            'PouchSystemActor',
            'EventTriggerAddOrRemovePouchContent',
            _pouch_change_params(arrow, -1),
        )
        link(take_arrow, has_key)

        mark_held = editor.action(
            f'RandoBowGate_MarkHeld_{elem}',
            'GameDataActor',
            'EventTriggerSetGameDataBool',
            {'GameDataName': flag, 'Index': -1, 'Value': True},
        )
        link(mark_held, take_arrow)

        divert_next = editor.switch(
            f'RandoBowGate_HasArrow_{elem}',
            'PouchSystemActor',
            'EventQueryIsExistInPouch',
            {'Actor': arrow, 'Num': 1},
            mark_held,
            divert_next,
        )

    # 2. Restore branch (when Link DOES own Weapon_Range_Bow):
    #    For each RandoHeldArrow.<E> == True (or lingering Item_Held_<E> in Pouch),
    #    clear RandoHeldArrow.<E> = False, remove Item_Held_<E> if present, and restore
    #    Item_Arrow_<E> (Num = 1) if not already in the Pouch.
    restore_next = None
    for elem in reversed(ELEMENTS):
        arrow = ARROW_ACTORS[elem]
        held = HELD_ACTORS[elem]
        flag = HELD_FLAGS[elem]

        give_arrow = editor.action(
            f'RandoBowGate_GiveArrow_{elem}',
            'PouchSystemActor',
            'EventTriggerAddOrRemovePouchContent',
            _pouch_change_params(arrow, 1),
        )
        link(give_arrow, restore_next)

        already_arrow = editor.switch(
            f'RandoBowGate_AlreadyArrow_{elem}',
            'PouchSystemActor',
            'EventQueryIsExistInPouch',
            {'Actor': arrow, 'Num': 1},
            restore_next,
            give_arrow,
        )

        drop_key = editor.action(
            f'RandoBowGate_DropHeld_{elem}',
            'PouchSystemActor',
            'EventTriggerAddOrRemovePouchContent',
            _pouch_change_params(held, -1),
        )
        link(drop_key, already_arrow)

        check_key = editor.switch(
            f'RandoBowGate_CheckHeld_{elem}',
            'PouchSystemActor',
            'EventQueryIsExistInPouch',
            {'Actor': held, 'Num': 1},
            drop_key,
            already_arrow,
        )

        clear_flag = editor.action(
            f'RandoBowGate_ClearHeld_{elem}',
            'GameDataActor',
            'EventTriggerSetGameDataBool',
            {'GameDataName': flag, 'Index': -1, 'Value': False},
        )
        link(clear_flag, check_key)

        restore_next = editor.switch(
            f'RandoBowGate_IsParked_{elem}',
            'GameDataActor',
            'EventQueryIsGameDataBool',
            {'GameDataName': flag, 'Index': -1},
            clear_flag,
            restore_next,
        )

    gate_root = editor.switch(
        'RandoBowGate_HasBow',
        'PouchSystemActor',
        'EventQueryIsExistInPouch',
        {'Actor': BOW_POUCH_ACTOR, 'Num': 1},
        restore_next,
        divert_next,
    )

    gate_ep = EntryPoint(GATE_ENTRY)
    gate_ep.main_event = make_index(gate_root)
    gate_ep._sub_flow_event_indices = []
    chart.entry_points.append(gate_ep)

    for name in GUIDE_ENTRIES:
        entry = entries[name]
        head = entry.main_event.v
        run = editor.subflow(f'RandoBowGateRun_{name}', '', GATE_ENTRY, None)
        # Run immediately after RandoProgRun_<name> when present so a newly converted
        # Item_Prog_Bow_1 is already Weapon_Range_Bow in the Pouch when RandoBowGate checks it.
        if head.name == f'RandoProgRun_{name}':
            run.data.nxt = head.data.nxt
            head.data.nxt = make_index(run)
        else:
            run.data.nxt = entry.main_event
            entry.main_event = make_index(run)
        entry._sub_flow_event_indices = list(entry._sub_flow_event_indices) + [chart.events.index(run)]

    result, checked = editor.write('The elemental arrow bow gate')
    written = {e.name: e for e in checked.flowchart.entry_points}
    if GATE_ENTRY not in written or written[GATE_ENTRY].main_event.v.name != 'RandoBowGate_HasBow':
        raise ValueError('RandoBowGate entry wrongly written.')
    return result, {'entry': GATE_ENTRY, 'elements': list(ELEMENTS), 'guides': list(GUIDE_ENTRIES)}


def watch_bow_gate_event_row(settings_raw: bytes) -> bytes:
    """EventSetting row requesting ``ActionGuide/RandoBowGate`` (no actor)."""
    document = byml_codec.load(settings_raw)
    rows = document['root']
    by_id = {row['__RowId']: row for row in rows}
    if WATCH_EVENT in by_id:
        raise ValueError('EventSetting row already present: ' + WATCH_EVENT)
    row = copy.deepcopy(by_id[WATCH_TEMPLATE_ROW])
    row.pop('EventEffectSetting', None)
    row['__RowId'] = WATCH_EVENT
    row['FlowchartFileName'] = f'Work/Event/EventFlow/{ACTION_GUIDE}.evfc'
    row['EntryPointName'] = GATE_ENTRY
    rows.append(row)
    rows.sort(key=lambda r: r['__RowId'])
    return byml_codec.dump(document)


def watch_bow_gate_analyzed_row(info_raw: bytes, current) -> tuple[bytes, dict]:
    """GameAnalyzedEventInfo row for ``ActionGuide/RandoBowGate``."""
    from oot_rando.patching.event_info import cached_charts, closure, reachable_transitions

    document = byml_codec.load(info_raw)
    rows = document['root']
    by_id = {row['__RowId']: row for row in rows}
    if WATCH_EVENT in by_id:
        raise ValueError('GameAnalyzedEventInfo row already present: ' + WATCH_EVENT)
    current = cached_charts(current)
    call = (ACTION_GUIDE, GATE_ENTRY)
    row = copy.deepcopy(by_id[WATCH_TEMPLATE_ANALYZED])
    flows = closure({call}, current) - {ACTION_GUIDE}
    if flows:
        row['SubFlowList'] = sorted(flows, key=str.lower)
    children = set(reachable_transitions(call, current))
    for child in list(children):
        children.update((by_id.get(child) or {}).get('ChildEventList') or [])
    if children:
        row['ChildEventList'] = sorted(children, key=str.lower)
    row['__RowId'] = WATCH_EVENT
    rows.append(row)
    rows.sort(key=lambda r: r['__RowId'])
    return byml_codec.dump(document), {'subflows': row.get('SubFlowList', []), 'children': row.get('ChildEventList', [])}


def patch_main_update_bow_gate(raw: bytes) -> bytes:
    """Add acyclic global sequence watchers for Bow-gated Elemental Arrows in ``MainUpdate``.

    For each element ``E`` in ``('Fire', 'Ice', 'Light')``:
    1. Divert watcher: ``IsGet.Item_Arrow_<E> && !RandoHeldArrow.<E> && !IsGet.Weapon_Range_Bow``
       -> requests ``RandoBowGate`` once (diverts starting/cutscene/save arrows without Bow).
    2. Restore watcher: ``RandoHeldArrow.<E> && IsGet.Weapon_Range_Bow``
       -> requests ``RandoBowGate`` once (restores parked arrows as soon as Bow is acquired).
    """
    import ainb
    from oot_rando.patching.ap_mailbox import ainb_input, ainb_to_binary

    document = ainb.AINB.from_binary(raw).as_dict()
    nodes = document['Nodes']
    root = nodes[0]
    if root['Node Type'] != 'Element_Simultaneous' or 'Is Root Node' not in root['Flags']:
        raise ValueError('Unexpected MainUpdate root.')
    dummy = next(n for n in nodes if n['Name'] == 'SeqExecuteGenericDummyAction')
    selector_model = next(n for n in nodes if n['Node Type'] == 'Element_BoolSelector')
    once = {'Bool': [{'Name': 'ExecuteEveryFrame', 'Default Value': False, 'Flags': []}]}

    def guid(index: int) -> str:
        return f'0b9a9b00-0000-4000-8000-{index:012x}'

    def user(index: int, name: str, inputs: dict, outputs=None, flags=(), properties=None) -> dict:
        return {
            'Node Type': 'UserDefined',
            'Node Index': index,
            'Name': name,
            'GUID': guid(index),
            'Flags': list(flags),
            'Queries': [],
            'Attachments': [],
            'Properties': properties or {},
            'Parameters': {'Inputs': inputs, 'Outputs': outputs or {}},
            'XLink Actions': [],
            'Plugs': {},
        }

    def query(index: int, flag: str) -> dict:
        return user(
            index,
            'SeqQueryGetNonStructGameDataBool',
            {
                'Int': [ainb_input('GameDataIndex', -1, True)],
                'Bool': [ainb_input('IsDirect', True)],
                'String': [ainb_input('GameDataFullName', flag)],
            },
            {'Bool': [{'Name': 'Value', 'Is Output': True}]},
            ['Is Query'],
            {'Bool': [{'Name': 'OutputOnlyOnEnter', 'Default Value': False, 'Flags': []}]},
        )

    def selector(index: int, query_index: int, true_index: int, false_index: int) -> dict:
        node = copy.deepcopy(selector_model)
        node.update({
            'Node Index': index,
            'GUID': guid(index),
            'Queries': [query_index],
            'Flags': [f for f in node['Flags'] if f != 'Is Root Node'],
        })
        node['Parameters'] = {
            'Inputs': {
                'Bool': [{
                    'Name': 'Input',
                    'Default Value': False,
                    'Node Index': query_index,
                    'Output Index': 0,
                    'Flags': [],
                }]
            },
            'Outputs': {},
        }
        node['Plugs'] = {
            'Generic': [{'Node Index': query_index, 'Name': 'Input', 'Unknown 1': 0, 'Unknown 2': 0}],
            'Child': [
                {'Node Index': true_index, 'Name': 'True'},
                {'Node Index': false_index, 'Name': 'False'},
            ],
        }
        return node

    def make_idle(index: int) -> dict:
        node = copy.deepcopy(dummy)
        node.update({'Node Index': index, 'GUID': guid(index)})
        return node

    def make_request(index: int) -> dict:
        return user(
            index,
            'SeqOneShotRequestEvent',
            {
                'Bool': [ainb_input('IsBancParamValue', False, True)],
                'String': [ainb_input('EventName', WATCH_EVENT)],
            },
            properties=once,
        )

    group = copy.deepcopy(root)
    group.update({'Node Index': len(nodes), 'GUID': guid(len(nodes)), 'Flags': [], 'Plugs': {'Child': []}})
    nodes.append(group)
    root['Plugs']['Child'].append({'Node Index': group['Node Index'], 'Name': ''})

    bow_flag = f'IsGet.{BOW_POUCH_ACTOR}'
    for elem in ELEMENTS:
        got_arrow_flag = f'IsGet.{ARROW_ACTORS[elem]}'
        held_flag = HELD_FLAGS[elem]

        # Watcher 1 (Divert): IsGet.Item_Arrow_<E> -> !RandoHeldArrow.<E> -> !IsGet.Weapon_Range_Bow -> Request
        q_got, s_got, q_held, s_held, q_bow, s_bow, req_div, idle1, idle2, idle3 = range(len(nodes), len(nodes) + 10)
        nodes.extend([
            query(q_got, got_arrow_flag),
            selector(s_got, q_got, s_held, idle1),
            query(q_held, held_flag),
            selector(s_held, q_held, idle2, s_bow),
            query(q_bow, bow_flag),
            selector(s_bow, q_bow, idle3, req_div),
            make_request(req_div),
            make_idle(idle1),
            make_idle(idle2),
            make_idle(idle3),
        ])
        group['Plugs']['Child'].append({'Node Index': s_got, 'Name': ''})

        # Watcher 2 (Restore): RandoHeldArrow.<E> -> IsGet.Weapon_Range_Bow -> Request
        q_rh, s_rh, q_rbow, s_rbow, req_res, idle4, idle5 = range(len(nodes), len(nodes) + 7)
        nodes.extend([
            query(q_rh, held_flag),
            selector(s_rh, q_rh, s_rbow, idle4),
            query(q_rbow, bow_flag),
            selector(s_rbow, q_rbow, req_res, idle5),
            make_request(req_res),
            make_idle(idle4),
            make_idle(idle5),
        ])
        group['Plugs']['Child'].append({'Node Index': s_rh, 'Name': ''})

    result = ainb_to_binary(document)
    checked = ainb.AINB.from_binary(result).as_dict()['Nodes']
    if checked[group['Node Index']]['Node Type'] != 'Element_Simultaneous' or len(checked[group['Node Index']]['Plugs']['Child']) != 6:
        raise ValueError('MainUpdate bow-gate watchers not written as expected.')
    return result
