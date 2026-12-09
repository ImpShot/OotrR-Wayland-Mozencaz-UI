"""Dampé's race: a Song of Time block at the finish, a step up to the exit.

The race ends in the room of its prize chests, under the graveyard (``Graveyard_Adult_Static``:
the chests at (-6.0, 82.5, 77.7), the floor at 82.5). The way out, towards the windmill, starts
from a ledge to the west (the scene change at (-40.6, 87.7, 77.6), its start points at
(-28.5, 87.7, 77.6)): about 5 m higher, out of reach without the Hookshot, so a player without it
ran the whole course back (Discord #issues 06/12, Tyeia). The seed adds a Song of Time block
between the two, copied from a native standalone one (Sacred Forest Meadow's stack, no links:
sot_blocks survey 06/12), always there, as a step.

Its spot, (-22.42, 84.1, 77.33) turned a quarter turn, is the one OOTRR (ootrando/ootrr) reports
using for the same purpose: a position in the game's map, no code taken. Not validated in game.
"""
import copy
import hashlib
import math
import struct

from oot_rando.formats import byml_codec

MAP = 'Banc/Graveyard/Graveyard_Adult_Static.bcett.byml.zs'
TEMPLATE_MAP = 'Banc/SacredForestMeadow/SacredForestMeadow_Adult_Static.bcett.byml.zs'
BLOCK = 'Obj_SongOfTimeBlock_A_01'
POSITION = (-22.4205, 84.1, 77.3269)
TURN = math.pi / 2
BLOCK_HASH = int.from_bytes(hashlib.sha256(b'oot-randomizer/dampe-race-exit-block').digest()[:8], 'little') | 1
DROPPED = ('Dynamic', 'Links', 'Presence', 'ExternalParameter', 'SRTHash', 'Name')


def f32(value):
    """``value`` as the map stores it (a 32-bit float), so the seed and verify build the same actor."""
    return struct.unpack('<f', struct.pack('<f', float(value)))[0]


def template_index(actors):
    """The first native Song of Time block standing alone (no links, no presence flag)."""
    for index, actor in enumerate(actors):
        if actor.get('Gyaml') == BLOCK and not actor.get('Links') and not actor.get('Presence'):
            return index
    raise ValueError('No standalone Song of Time block to copy in ' + TEMPLATE_MAP)


def block_actor(template):
    """The new block: ``template`` at :data:`POSITION`, turned by :data:`TURN`."""
    actor = {key: copy.deepcopy(value) for key, value in template.items() if key not in DROPPED}
    actor['Hash'] = byml_codec.U64(BLOCK_HASH)
    actor['Translate'] = [f32(v) for v in POSITION]
    rotate = [f32(v) for v in (template.get('Rotate') or (0.0, 0.0, 0.0))]
    actor['Rotate'] = [rotate[0], f32(TURN), rotate[2]]
    if isinstance(actor.get('Phive', {}).get('Placement'), dict):
        actor['Phive']['Placement']['ID'] = actor['Hash']
    return actor


def add_block(map_raw, template_map_raw):
    """``(map bytes, report)``: the graveyard map with the block appended."""
    document = byml_codec.load(map_raw)
    actors = document['root']['Actors']
    if any(int(a.get('Hash', 0)) == BLOCK_HASH for a in actors):
        raise ValueError("Dampé race exit block already present.")
    template_actors = byml_codec.load(template_map_raw)['root']['Actors']
    index = template_index(template_actors)
    actors.append(block_actor(template_actors[index]))
    return byml_codec.dump(document), {'map': MAP, 'template': TEMPLATE_MAP, 'template_index': index,
                                       'hash': BLOCK_HASH}
