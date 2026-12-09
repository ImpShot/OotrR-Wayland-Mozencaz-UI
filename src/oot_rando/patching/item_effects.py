"""Ghostly Poe soul auras, Forge quest flames, and progression-item glow/light effects.

* Monster and regional souls (``Item_Soul_*``): clone ``Obj_Token_Gold``'s ELink
  user into ``Rando_Soul_Poe``, graft ``Obj_Spirit_PoeFlat``'s ``Wait`` call
  (``Obj_PoeFlat_Spirit_01`` on ``Head``) onto both ``Wait`` (``Rotate_Obj`` on the
  ground) and ``GetDemo`` (``Rotate_GetDemo`` in Link's hands), and shift its RGB
  multipliers to vibrant azure blue at the same flame scale/opacity/emission strength.
* Boss souls (the 8 dungeon bosses): clone ``Obj_Token_Gold`` into
  ``Rando_Soul_Boss`` and graft ``Obj_Spirit_PoeSharp``'s ``Wait`` call
  (``Obj_PoeSharp_Spirit_01`` on ``Head``) onto ``Wait`` and ``GetDemo`` with a
  trimmed blue channel for pure scarlet red flames.
* Forge quest drops (``Item_Part_*``): clone ``Obj_Token_Gold`` into
  ``Rando_Forge_Poe`` and graft ``Obj_Spirit_Poe``'s ``Wait`` call
  (``Obj_PoeSpirit_01`` on ``Head``) onto ``Wait`` and ``GetDemo`` in its default
  purple colour at the exact soul flame strength.
* Progression items (dungeon boss keys, key rings, shuffled harp songs,
  progressive tokens, Archipelago items, Master Sword, and world/drop pickups of
  major equipment, stones, medallions and quest items): clone ``Obj_Token_Gold``
  into ``Rando_Item_Glow`` and graft ``Obj_TimeTemple_SpiritStone_A_01``'s
  ``Wait`` tree (``Obj_SpiritStone_02`` shimmer + ``SpiritStone_PointLight_Infinity_00``
  point light on ``Skl_Root``) onto ``Wait`` and ``GetDemo``. Native cutscene
  actors (``Item_Stone_*``, ``Item_Medal_*``) keep their own ELink untouched and
  only receive ``Rando_Item_Glow`` on their derived world/drop pickups.
"""
from oot_rando.catalog.souls import BY_ID
from oot_rando.formats import byml_codec as codec, xlink
from oot_rando.formats.inspect_resources import sarc
from oot_rando.game.item_forms import (
    RANDO_GLOW_USERS,
    canonical_of,
    is_world_derived,
)
from oot_rando.patching.ap_item import SPIN_ANIMATION, SPIN_AS, SPIN_TEMPLATE
from oot_rando.patching.song_models import ACTOR_INFO

ELINK_PATH = 'ELink2/elink2.Product.110.belnk.zs'
EFFECT_FILE_INFO_PATH = 'Effect/EffectFileInfo.Product.110.Nin_Ounce_NVN2.byml.zs'
EFFECT_BANK_TEMPLATE = 'Effect/{name}.Nin_Ounce_NVN2.vsetb.byml.zs'
SOUL_POE_USER, SOUL_BOSS_USER, FORGE_POE_USER, ITEM_GLOW_USER = RANDO_GLOW_USERS
TOKEN_ELINK_SOURCE = 'Obj_Token_Gold'
POE_ELINK_SOURCE = 'Obj_Spirit_Poe'
FLAT_POE_ELINK_SOURCE = 'Obj_Spirit_PoeFlat'
SHARP_POE_ELINK_SOURCE = 'Obj_Spirit_PoeSharp'
STONE_LIGHT_SOURCE = 'Obj_TimeTemple_SpiritStone_A_01'
EFFECT_BANK_SOURCES = (
    (SOUL_POE_USER, FLAT_POE_ELINK_SOURCE),
    (SOUL_BOSS_USER, SHARP_POE_ELINK_SOURCE),
    (FORGE_POE_USER, POE_ELINK_SOURCE),
    (ITEM_GLOW_USER, STONE_LIGHT_SOURCE),
)
# Slight aura trim for Soul & Forge pickups so rising Poe flame tongues remain
# clearly visible around harp-sized meshes without washing them out. Enemy/regional
# souls shift Flat Poe's cyan-green emitters to vibrant azure blue; boss souls trim
# Sharp Poe's minor blue component for pure scarlet red; Forge quest parts keep
# Obj_Spirit_Poe's default purple flame. Vanilla Poe actors remain untouched.
SOUL_POE_PARAMS = {
    'Scale': 0.88,
    'Alpha': 0.82,
    'EmissionRate': 0.90,
    'Red': 0.0,
    'Green': 0.36,
    'Blue': 4.50,
}
SOUL_BOSS_PARAMS = {
    'Scale': 0.92,
    'Alpha': 0.85,
    'EmissionRate': 0.92,
    'Blue': 0.25,
}
FORGE_POE_PARAMS = {
    'Scale': 0.88,
    'Alpha': 0.82,
    'EmissionRate': 0.90,
}
SOUL_EFFECT_PARAMS = {
    SOUL_POE_USER: SOUL_POE_PARAMS,
    SOUL_BOSS_USER: SOUL_BOSS_PARAMS,
    FORGE_POE_USER: FORGE_POE_PARAMS,
}
AS_GET_DEMO = 'Component/ASInfo/Item_GetDemo.engine__component__ASInfo.bgyml'
XLINK_BASIC = '?Component/XLink/ActorBasic.engine__component__XLinkParam.bgyml'

# Native progression actors whose derived world/drop pickups receive Rando_Item_Glow
# (never traps, maps/compasses, minor bundles, or items with their own ground glow
# such as Heart Pieces, Heart Containers, Gold Skulltula Tokens and Gold/Purple Rupees).
MAJOR_WORLD_ACTORS = frozenset({
    'TBox_Shield_Deku', 'TBox_Shield_Hylian', 'Item_Shield_Mirror',
    'Item_Range_SlingShot', 'Item_Range_Bow', 'Item_Boomerang',
    'Item_Hookshot', 'Item_Longshot', 'Item_Hammer',
    'Item_HeavyBoot', 'Item_HoverBoot',
    'Item_Gauntlet_Goron', 'Item_Gauntlet_Silver', 'Item_Gauntlet_Gold',
    'Item_GlassTruth', 'Item_Arrow_Ice', 'Item_Arrow_Fire', 'Item_Arrow_Light',
    'Item_Sword_Kokiri', 'Item_Sword_Biggoron', 'Weapon_Sword_Master', 'Item_Rando_MasterSword',
    'Item_BombBag_Small', 'Item_BombBag_Medium', 'Item_BombBag_Large',
    'Item_Wallet_Medium', 'Item_Wallet_Large',
    'Item_Scale_Silver', 'Item_Scale_Gold',
    'Item_Quiver_Medium', 'Item_Quiver_Large',
    'Item_BulletBag_Medium', 'Item_BulletBag_Large',
    'Item_AgonyStone', 'Item_Bottle', 'Item_Bottle_Milk', 'Item_Bottle_Letter',
    'Item_ZeldaLetter', 'Item_Token_Gerudo',
    'Item_Stone_Forest', 'Item_Stone_Fire', 'Item_Stone_Water',
    'Item_Medal_Forest', 'Item_Medal_Fire', 'Item_Medal_Water',
    'Item_Medal_Shadow', 'Item_Medal_Spirit', 'Item_Medal_Light',
    'Item_DinFire', 'Item_FaroreWind', 'Item_NayruLove',
    'Item_FairyBless_MP', 'Item_FairyBless_MPDouble', 'Item_FairyBless_DefenseDouble',
    'Item_Ocarina_Fairy', 'Item_Ocarina_Time',
    'Obj_Armor_Goron', 'Obj_Armor_Zora',
    'Item_Dungeon_BossKey',
})
GENERATED_GLOW_PREFIXES = (
    'Item_BossKey_', 'Item_KeyRing_', 'Item_Melody_', 'Item_AP_', 'Item_Prog_',
    'Item_Held_',
)


def soul_effect_user(actor):
    """ELink user of a ``Item_Soul_*`` actor: red Poe aura for dungeon bosses, blue Poe aura otherwise."""
    key = actor[len('Item_Soul_'):]
    is_boss = bool(BY_ID.get(key, (None, None, None))[2])
    return SOUL_BOSS_USER if is_boss else SOUL_POE_USER


def generated_effect_user(actor):
    """ELink user for a generated/repointed pouch item, or None."""
    if actor.startswith('Item_Soul_'):
        return soul_effect_user(actor)
    if actor.startswith('Item_Part_'):
        return FORGE_POE_USER
    if actor == 'Item_Rando_MasterSword' or actor.startswith(GENERATED_GLOW_PREFIXES):
        return ITEM_GLOW_USER
    return None


def is_major_world_pickup(canonical):
    """Whether a derived world/drop pickup of ``canonical`` receives ``Rando_Item_Glow``."""
    return canonical in MAJOR_WORLD_ACTORS or canonical.startswith(GENERATED_GLOW_PREFIXES)


def patch_elink_table(raw_elink, users):
    """Add any requested ``RANDO_GLOW_USERS`` to ``ELink2/elink2.Product.110.belnk``."""
    wanted = set(users) & set(RANDO_GLOW_USERS)
    if not wanted:
        return raw_elink
    existing = set(xlink.Xlink(raw_elink).hashes)
    import zlib
    for user_name, donor in EFFECT_BANK_SOURCES:
        if user_name not in wanted:
            continue
        if zlib.crc32(user_name.encode()) not in existing:
            raw_elink = xlink.clone_user(raw_elink, TOKEN_ELINK_SOURCE, user_name)
            for slot in ('Wait', 'GetDemo'):
                raw_elink = xlink.graft_call(raw_elink, donor, user_name, slot, ('Wait',), reseed_guids=True)
            tune = SOUL_EFFECT_PARAMS.get(user_name)
            if tune:
                raw_elink = xlink.set_call_float_params(
                    raw_elink, user_name, (('Wait',), ('GetDemo',)), tune, multiply=False,
                )
    return raw_elink


def build_effect_banks(read_raw, users):
    """Clone donor ``Effect/<user>.Nin_Ounce_NVN2.vsetb.byml.zs`` banks for active glow users.

    Returns a ``new``-file mapping ``path -> (raw_bytes, donor_template_path)`` so
    ``rom_builder`` recompresses with the donor dictionary and registers each bank
    in ``ResourceSizeTable``.
    """
    wanted = set(users) & set(RANDO_GLOW_USERS)
    if not wanted:
        return {}
    banks = {}
    for user_name, donor in EFFECT_BANK_SOURCES:
        if user_name not in wanted:
            continue
        donor_path = EFFECT_BANK_TEMPLATE.format(name=donor)
        target_path = EFFECT_BANK_TEMPLATE.format(name=user_name)
        banks[target_path] = (read_raw(donor_path), donor_path)
    return banks


def patch_effect_file_info(raw_info, users):
    """Register requested ``RANDO_GLOW_USERS`` in ``Effect/EffectFileInfo.Product.110.Nin_Ounce_NVN2.byml``."""
    wanted = [user_name for user_name, _ in EFFECT_BANK_SOURCES if user_name in set(users)]
    if not wanted:
        return raw_info
    doc = codec.load(raw_info)
    root = doc['root']
    binary_dict = root.setdefault('BinaryDict', {})
    esetb_list = root.setdefault('EsetbList', [])
    esetb_set = set(esetb_list)
    for user_name in wanted:
        binary_dict[user_name] = user_name
        if user_name not in esetb_set:
            esetb_list.append(user_name)
            esetb_set.add(user_name)
    return codec.dump(doc)


def _attach_pack_effect(pack_bytes, actor, user_name, add_spin_from=None):
    """Write ``ELinkParam`` (and optional ``Item_Common`` spin) into ``actor``'s pack."""
    files = sarc(pack_bytes)
    param_path = f'Actor/{actor}.engine__actor__ActorParam.bgyml'
    param = codec.load(files[param_path])
    components = param['root'].setdefault('Components', {})

    elink_path = f'Component/ELink/{actor}.engine__component__ELinkParam.bgyml'
    files[elink_path] = codec.dump({'endian': '<', 'version': 7, 'root': {'UserName': user_name}})
    components['ELinkRef'] = '?' + elink_path
    components.setdefault('XLinkRef', XLINK_BASIC)

    added_anim = False
    if add_spin_from is not None and components.get('ASRef') in (None, '', '?AS/DemoDummy.root.asb'):
        files[AS_GET_DEMO] = add_spin_from
        anim_path = f'Component/AnimationParam/{actor}.engine__component__AnimationParam.bgyml'
        resources = [{'ModelProjectName': SPIN_ANIMATION}]
        if actor.startswith(('Item_Soul_', 'Item_Part_')):
            resources.append({'ModelProjectName': 'Obj_Spirit_Poe_Animation'})
        files[anim_path] = codec.dump({'endian': '<', 'version': 7, 'root': {'AnimationResources': resources}})
        components['ASRef'] = SPIN_AS
        components['ASInfoRef'] = '?' + AS_GET_DEMO
        components['AnimationRef'] = '?' + anim_path
        added_anim = True

    files[param_path] = codec.dump(param)
    return codec.build_sarc(files), added_anim


def apply_pouch_effects(read_raw, modified, new, actors):
    """Attach Poe/major auras and ``Item_Common`` spin to generated/harp pouch actors.

    Returns the set of ELink users used. Runs before ``derived_actors`` so world
    and pot/skulltula pickups inherit the aura and spin automatically.
    """
    targets = [(a, generated_effect_user(a)) for a in sorted(set(actors))]
    targets = [(a, u) for a, u in targets if u is not None]
    if not targets:
        return set()

    wallet_pack = sarc(read_raw(f'Pack/Actor/{SPIN_TEMPLATE}.pack.zs'))
    get_demo_as = wallet_pack[AS_GET_DEMO]
    table = codec.load(modified[ACTOR_INFO] if ACTOR_INFO in modified else read_raw(ACTOR_INFO))
    by_id = {r['__RowId']: r for r in table['root']}
    used_users = set()

    for actor, user_name in targets:
        pack_path = f'Pack/Actor/{actor}.pack.zs'
        if pack_path in new:
            raw_pack, tmpl = new[pack_path]
            updated, spun = _attach_pack_effect(raw_pack, actor, user_name, get_demo_as)
            new[pack_path] = (updated, tmpl)
        elif pack_path in modified:
            updated, spun = _attach_pack_effect(modified[pack_path], actor, user_name, get_demo_as)
            modified[pack_path] = updated
        else:
            continue
        used_users.add(user_name)
        row = by_id[actor]
        row['ELinkUserName'] = user_name
        if spun:
            anim_list = list(row.get('AnimationResources', ()))
            if {'ModelProjectName': SPIN_ANIMATION} not in anim_list:
                anim_list.insert(0, {'ModelProjectName': SPIN_ANIMATION})
            row['AnimationResources'] = anim_list

    modified[ACTOR_INFO] = codec.dump(table)
    return used_users


def apply_world_major_effects(new_packs, actor_info_rows, derived_list, repeatable_records):
    """Attach ``Rando_Item_Glow`` to derived world/drop/repeatable pickups of native major items."""
    by_id = {r['__RowId']: r for r in actor_info_rows}
    used = set()

    candidates = []
    for derived in derived_list:
        if is_world_derived(derived):
            candidates.append((derived, canonical_of(derived)))
    for rec in repeatable_records:
        if rec.get('kind') == 'pickup':
            candidates.append((rec['actor'], rec['canonical']))

    for actor, canonical in candidates:
        if canonical.startswith('Item_Soul_'):
            user_name = soul_effect_user(canonical)
        elif canonical.startswith('Item_Part_'):
            user_name = FORGE_POE_USER
        elif is_major_world_pickup(canonical):
            user_name = ITEM_GLOW_USER
        else:
            continue
        pack_path = f'Pack/Actor/{actor}.pack.zs'
        if pack_path not in new_packs:
            continue
        row = by_id.get(actor)
        if row is not None and row.get('ELinkUserName') == user_name:
            used.add(user_name)
            continue
        raw_pack, tmpl = new_packs[pack_path]
        updated, _ = _attach_pack_effect(raw_pack, actor, user_name, add_spin_from=None)
        new_packs[pack_path] = (updated, tmpl)
        if row is not None:
            row['ELinkUserName'] = user_name
        used.add(user_name)
    return used
