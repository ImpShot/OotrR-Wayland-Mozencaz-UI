"""A sign before the rainbow bridge: what raises it (and what gives Ganon's Boss Key).

Signs (``Obj_SignBoard_A_01``) show the message of ``EventFlowMsg/SignboardWood.msbt`` whose
label is their ``Name`` (``DeathMountainTrail_006``..., signnames_survey / message_survey
05/12). The seed adds one such sign to the Ganon's Castle map, copied from the first native
sign of :data:`TEMPLATE_MAP`, named :data:`NAME`, beside the bridge's outer end (the bridge,
``Obj_GanonCastle_Bridge_A_01``, stands at (59.1, 87.0, 315.1); the castle gate at (43.8, 98.7,
236.2), so the outer cliff lies towards +z, by the Great Fairy's fountain board at (113.8, 84.1,
316.4): bridge_survey 05/12). Its text is added to every language's archive, in English.

Position and facing to be confirmed in game: :data:`POSITION` and :data:`ROTATE`.
"""
import copy
import hashlib

from oot_rando.formats import byml_codec

MAP = 'Banc/GanonCastle/GanonCastle_Static.bcett.byml.zs'
TEMPLATE_MAP = 'Banc/DeathMountainTrail/DeathMountainTrail_Adult_Static.bcett.byml.zs'   # DeathMountainTrail_001
SIGN = 'Obj_SignBoard_A_01'
NAME = 'RandoGanonBridge'
MESSAGE_FILE = 'EventFlowMsg/SignboardWood.msbt'
POSITION = (63.0, 87.0, 320.0)
ROTATE = (0.0, 0.0, 0.0)
SIGN_HASH = int.from_bytes(hashlib.sha256(b'oot-randomizer/ganon-bridge-sign').digest()[:8], 'little') | 1
VANILLA_TEXT = 'the Shadow and Spirit Medallions'
# Fields of the template kept as they are; the rest of the copy is replaced or dropped.
DROPPED = ('Dynamic', 'Links', 'Presence', 'ExternalParameter')


LINE = 40          # characters a sign line holds (native signs: up to ~45; 60+ ran past the box, 07/12)
PAGE = '\f'       # page break in :func:`sign_text`; the message gets the game's page-break tag


def sign_text(bridge, ganon_key=None):
    """The sign's text: the bridge goal (``(mode, count)`` or 'vanilla'), then Ganon's Boss Key's
    goal when it is given on one, on its own page. Lines wrapped to :data:`LINE` characters."""
    import textwrap
    from oot_rando.patching.goal_conditions import goal_text
    from oot_rando.patching.story_fixes import bridge_requirement
    mode, count = bridge_requirement(bridge)
    need = VANILLA_TEXT if mode == 'vanilla' else goal_text(mode, count)
    pages = ['\n'.join(['Rainbow Bridge'] + textwrap.wrap(f'The bridge appears for those who hold {need}.', LINE))]
    if ganon_key is not None:
        pages.append('\n'.join(textwrap.wrap(
            f"Ganon's Boss Key comes to those who hold {goal_text(*ganon_key)}.", LINE)))
    return PAGE.join(pages)


def template_index(actors):
    for index, actor in enumerate(actors):
        if actor.get('Gyaml') == SIGN and actor.get('Name') and not actor.get('Dynamic'):
            return index
    raise ValueError('No native sign to copy in ' + TEMPLATE_MAP)


def sign_actor(template):
    """The new sign: ``template`` (a native sign entry) at :data:`POSITION`, named :data:`NAME`."""
    actor = {key: copy.deepcopy(value) for key, value in template.items() if key not in DROPPED}
    actor['Hash'] = byml_codec.U64(SIGN_HASH)
    actor['Name'] = NAME
    actor['Translate'] = [float(v) for v in POSITION]
    actor['Rotate'] = [float(v) for v in ROTATE]
    if isinstance(actor.get('Phive', {}).get('Placement'), dict):
        actor['Phive']['Placement']['ID'] = actor['Hash']
    for key in ('SRTHash',):
        actor.pop(key, None)
    return actor


def add_sign(map_raw, template_map_raw):
    """``(map bytes, report)``: the Ganon's Castle map with the sign appended."""
    document = byml_codec.load(map_raw)
    actors = document['root']['Actors']
    if any(int(a.get('Hash', 0)) == SIGN_HASH for a in actors):
        raise ValueError('Bridge sign already present.')
    template_actors = byml_codec.load(template_map_raw)['root']['Actors']
    index = template_index(template_actors)
    actors.append(sign_actor(template_actors[index]))
    return byml_codec.dump(document), {'map': MAP, 'template': TEMPLATE_MAP, 'template_index': index,
                                       'hash': SIGN_HASH, 'name': NAME}


def add_message(archive_raw, text):
    """A ``Mals`` archive whose signboard messages hold :data:`NAME` = ``text``."""
    from oot_rando.formats import msbt
    from oot_rando.formats.inspect_resources import sarc
    files = dict(sarc(archive_raw))
    if MESSAGE_FILE not in files:
        raise ValueError('Signboard messages missing from a message archive.')
    message = msbt.load(files[MESSAGE_FILE])
    message.add_pages(NAME, text.split(PAGE))
    files[MESSAGE_FILE] = msbt.dump(message)
    return byml_codec.build_sarc(files)
