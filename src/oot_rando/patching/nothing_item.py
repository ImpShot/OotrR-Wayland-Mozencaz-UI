"""Custom ``Item_Rando_Nothing`` actor for 0.5% ``Remake: Nothing`` synthetic filler rolls.

Built on ``soul_adapter.build_item_files`` with ``NotPushToPouch`` (``SpecialDeal``
hash ``2292023464``) and ``TabCategory`` ``None`` (``3069107721``) so collecting
``Nothing`` from a chest, world pickup, repeatable drop, shop shelf, cow, or NPC
records the check flag and shows a HUD toast without adding anything to Link's
inventory or pause menu.
"""
from __future__ import annotations

from oot_rando.catalog.filler_drops import NOTHING_ACTOR, NOTHING_ITEM
from oot_rando.catalog.hashing import murmur3
from oot_rando.formats import byml_codec
from oot_rando.patching.soul_adapter import MODEL, RSDB_FILES, build_item_files

EVENT_NAME = 'RandoNothing.event.root'
EVENT_MEMBER = f'AI/{EVENT_NAME}.ainb'
EVENT_AIN = f'Work/AI/Root/Event/{EVENT_NAME}.ain'
POUCH_PARAM_PATH = f'Component/PouchContentParam/{NOTHING_ACTOR}.game__component__PouchContentParam.bgyml'
POUCH_PARENT = 'Work/Component/PouchContentParam/Default.game__component__PouchContentParam.gyml'


def nothing_messages(language: str) -> dict[str, str]:
    is_fr = language.endswith('fr')
    if is_fr:
        return {
            'Name': 'Rien',
            'Caption': 'Absolument rien.',
            'ShopCaption': 'Absolument rien.',
            'GetMessage': 'Vous n’avez rien obtenu !',
            'GetCaption': 'Pas de chance cette fois.',
        }
    return {
        'Name': 'Nothing',
        'Caption': 'Nothing at all.',
        'ShopCaption': 'Nothing at all.',
        'GetMessage': 'You got nothing!',
        'GetCaption': 'Better luck next time.',
    }


def build_nothing_files(read_raw, message_archives=()):
    """Return ``(modified, new)`` raw resources for ``Item_Rando_Nothing``."""
    pouch_doc = {
        'endian': '<',
        'version': 7,
        'root': {
            '$parent': POUCH_PARENT,
            'Category': byml_codec.U32(murmur3('None')),
            'DefaultAutoGet': True,
            'GetDemoOffsetPos': {'X': 0.0, 'Y': 0.20000000298023224, 'Z': 0.0},
            'IsAutoSaveAfterPlayGet': False,
            'IsNotOpenStockNumDisplay': True,
            'IsPlayGetEventPouchMax': True,
            'SpecialDeal': byml_codec.U32(murmur3('NotPushToPouch')),
            'TabCategory': byml_codec.U32(murmur3('None')),
        },
    }
    spec = {
        'actor': NOTHING_ACTOR,
        'model': MODEL,
        'event_name': EVENT_NAME,
        'event_member': EVENT_MEMBER,
        'event_ain': EVENT_AIN,
        'files': {POUCH_PARAM_PATH: byml_codec.dump(pouch_doc)},
        'components': {'PouchContentRef': '?' + POUCH_PARAM_PATH},
        'texts': nothing_messages,
    }
    modified, new = build_item_files(read_raw, [spec], message_archives)
    pouch_table_path = RSDB_FILES['PouchActorInfo']
    pouch_table = byml_codec.load(modified[pouch_table_path])
    for row in pouch_table['root']:
        if isinstance(row, dict) and row.get('__RowId') == NOTHING_ACTOR:
            row['PouchCategory'] = 'None'
            row['PouchSpecialDeal'] = 'NotPushToPouch'
            row['PouchTabCategory'] = 'None'
            row['PouchGetType'] = 'Small'
            row['IsNotOpenStockNumDisplay'] = True
            break
    modified[pouch_table_path] = byml_codec.dump(pouch_table)
    return modified, new
