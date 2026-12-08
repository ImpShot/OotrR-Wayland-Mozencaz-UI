"""Drop the Deku Tree Room 2 falling ladder when the Slingshot Chest is opened.

In ``Logic/InsideTheDekuTree_Level_Room_C_Prefab_efa7.logic.module.ainb``,
``EventRequestActor_d457`` (node 8, ``InsideTheDekuTree_Gimmick_FallingLadder``)
is triggered only by ``Obj_EyeSwitch_A_02_0121`` (node 6, ``OnState``). When
``Deku Tree Slingshot Chest`` (node 2, ``Obj_TBox_A_02_473b``) holds a
randomized item other than the Slingshot, a Child Link entering with only a
shield would be trapped in Room 2 and forced to Save & Quit.

Adding an ``OperateOR`` node (node 19) fed by both ``Obj_EyeSwitch_A_02_0121``
(``OnState``) and ``Obj_TBox_A_02_473b`` (``OpenState``) keeps the vanilla
eye-switch trigger working while also dropping the ladder and setting
``InsideTheDekuTree_RoomC_Cleared`` as soon as the Slingshot Chest is opened.
"""
import copy

from oot_rando.patching.repeatable_adapter import stable_guid

MODULE = 'Logic/InsideTheDekuTree_Level_Room_C_Prefab_efa7.logic.module.ainb'


def drop_on_slingshot_chest(raw):
    from oot_rando.patching.story_fixes import edit_ainb_module

    def check(nodes):
        if len(nodes) != 19:
            raise ValueError('Unexpected Deku Tree Room C logic node count (already patched?).')
        chest = nodes[2]
        eye = nodes[6]
        req = nodes[8]
        or_template = nodes[17]
        chest_inst = (chest.get('Properties', {}).get('String') or [{}])[0].get('Default Value')
        eye_inst = (eye.get('Properties', {}).get('String') or [{}])[0].get('Default Value')
        req_inst = (req.get('Properties', {}).get('String') or [{}])[0].get('Default Value')
        trig = req['Parameters']['Inputs']['Bool'][0]
        if (chest['Name'] != 'ActorLogicTreasureBox' or chest_inst != 'Obj_TBox_A_02_473b'
                or eye['Name'] != 'ActorLogicBootUpActorIsFirstOnEventTrigger'
                or eye_inst != 'Obj_EyeSwitch_A_02_0121'
                or req['Name'] != 'ActorLogicEventRequestActor'
                or req_inst != 'EventRequestActor_d457'
                or (trig['Name'], trig['Node Index'], trig['Output Index']) != ('EventRequestTrigger', 6, 4)
                or or_template['Name'] != 'OperateOR'):
            raise ValueError('Unexpected Deku Tree Room C falling ladder wiring.')

    def edit(nodes):
        or_index = len(nodes)
        or_node = copy.deepcopy(nodes[17])
        or_node['Node Index'] = or_index
        or_node['GUID'] = stable_guid('deku_tree_slingshot_ladder_or')
        or_node['Parameters']['Inputs']['Bool'][0]['Sources'] = [
            {'Node Index': 6, 'Output Index': 4, 'Flags': []},
            {'Node Index': 2, 'Output Index': 3, 'Flags': []},
        ]
        or_node['Queries'] = [6, 2]
        or_node['Plugs'] = {
            'Generic': [
                {'Node Index': 6, 'Name': 'BoolMulti'},
                {'Node Index': 2, 'Name': 'BoolMulti'},
            ],
        }
        nodes.append(or_node)

        req = nodes[8]
        trig = req['Parameters']['Inputs']['Bool'][0]
        trig['Node Index'] = or_index
        trig['Output Index'] = 1
        req['Queries'] = [or_index, 4]
        req['Plugs'] = {
            'Generic': [
                {'Node Index': 4, 'Name': 'Logic_Delete'},
                {'Node Index': or_index, 'Name': 'EventRequestTrigger'},
            ],
        }

    return edit_ainb_module(raw, check, edit), {
        'module': MODULE,
        'trigger': 'eye_switch_or_slingshot_chest',
    }
