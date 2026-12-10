"""In-world Multi-Piece Forging patcher: component packs, GameData, MSBT, and smithy EventFlows."""
from __future__ import annotations

from oot_rando.catalog import forging
from oot_rando.formats import byml_codec, msbt
from oot_rando.formats.inspect_resources import sarc
from oot_rando.game.extra_sources import event_paths
from oot_rando.patching.bow_gated_arrows import add_pouch_stock_entries
from oot_rando.patching.event_info import reachable
from oot_rando.patching.event_patch import GAMEDATA_ACTOR_PARAMS
from oot_rando.patching.progressive import FlowEditor, held_query, link, pouch_name
from oot_rando.patching.soul_adapter import GAMEDATA, MESSAGE_FILE, RSDB_FILES, build_item_files

MODEL = 'Obj_Spirit_Poe'
FORGE_FLAG_PREFIX = 'RandoCraft.'
CLAIM_CHECK_ACTOR = 'Item_ClaimCheck'
BUNNY_ACTORS = ('Item_Mask_Bunny', 'Shop_Mask_Bunny', 'Armor_Child_Mask_Bunny')
BUNNY_ADULT_EQUIP = 'Work/Actor/Armor_Child_Mask_Bunny.engine__actor__ActorParam.gyml'

MEDIGORON_CHILD = 'Npc_Goron_Medigoron_Child'
MEDIGORON_ADULT = 'Npc_Goron_Medigoron_Adult'
BIGGORON_ADULT = 'Npc_Goron_Biggoron_Adult'
SMITHY_FLOWS = (
    (MEDIGORON_CHILD, 'medigoron'),
    (MEDIGORON_ADULT, 'medigoron'),
    (BIGGORON_ADULT, 'biggoron'),
)

FORGE_ENTRY = 'RandoForge_Entry'
GET_FLOW, GET_ENTRY = 'GetPouchContent', 'GetPouchContentByActorName'

BUCKET_DEFS = (
    ('gear', '[Gear & Scales]', '[Équipement & Écailles]', frozenset(('forging_core_items', 'forging_scales'))),
    ('bags', '[Bag Upgrades]', '[Sacs & Carquois]', frozenset(('forging_bag_upgrades',))),
    ('magic', '[Spells & Arrows]', '[Sorts & Flèches]', frozenset(('forging_fairy_spells', 'forging_elemental_arrows'))),
)

CHOICE_FORGE = 8000
CHOICE_GIANT_KNIFE = 8001
CHOICE_CHAT = 8002
CHOICE_TRADE = 8003
CHOICE_CAT_BASE = 8004      # 8004, 8005, 8006
CHOICE_BACK = 8007
CHOICE_NEXT = 8008
CHOICE_CONFIRM = 8009
CHOICE_CANCEL = 8010
CHOICE_RECIPE_BASE = 8100   # 8100 + idx


def forge_flag(recipe: forging.ForgingRecipe | str) -> str:
    rid = recipe.id if isinstance(recipe, forging.ForgingRecipe) else str(recipe)
    return FORGE_FLAG_PREFIX + rid


def part_event_name(actor: str) -> str:
    return f'RandoPart_{actor[len("Item_"):]}.event.root'


def part_messages(component: forging.ForgingComponent, recipe: forging.ForgingRecipe, language: str) -> dict[str, str]:
    is_fr = language.endswith('fr')
    is_bow_socket = recipe.id in getattr(forging, 'BOW_SOCKET_RECIPE_IDS', ())
    if is_fr:
        smithy = 'Biggoron' if component.smithy == 'biggoron' else 'Médigoron'
        if is_bow_socket:
            caption = (
                f"Gemme élémentaire à forger chez {smithy} "
                f"({recipe.ap_item} ; utilisable dès que vous possédez l'Arc des Fées)."
            )
            get_caption = (
                f"Apportez cette gemme à {smithy} pour forger {recipe.ap_item} "
                f"(placées dans l'inventaire utilisable dès que vous avez l'Arc des Fées)."
            )
        else:
            caption = f'Pièce de forge pour « {recipe.label} » chez {smithy}.'
            get_caption = f'Apportez toutes les pièces à {smithy} pour forger : {recipe.label}.'
        return {
            'Name': component.name,
            'Caption': caption,
            'ShopCaption': caption,
            'GetMessage': f'Vous avez obtenu : {component.name} !',
            'GetCaption': get_caption,
        }
    smithy = 'Biggoron' if component.smithy == 'biggoron' else 'Medigoron'
    if is_bow_socket:
        caption = (
            f'Elemental socket gemstone for {smithy} '
            f'(forges {recipe.ap_item}; usable once you own the Fairy Bow).'
        )
        get_caption = (
            f'Bring this gemstone to {smithy} to forge {recipe.ap_item} '
            f'(placed into usable inventory once you own the Fairy Bow).'
        )
    else:
        caption = f'Forging component for {recipe.label} at {smithy}.'
        get_caption = f'Bring all 3 components to {smithy} to forge {recipe.label}.'
    return {
        'Name': component.name,
        'Caption': caption,
        'ShopCaption': caption,
        'GetMessage': f'You got {component.name}!',
        'GetCaption': get_caption,
    }


def part_specs(recipes) -> list[dict]:
    seen = set()
    specs = []
    for recipe in recipes:
        for part in recipe.parts:
            if part.actor in seen:
                continue
            seen.add(part.actor)
            ev_name = part_event_name(part.actor)
            specs.append({
                'actor': part.actor,
                'model': MODEL,
                'event_name': ev_name,
                'event_member': f'AI/{ev_name}.ainb',
                'event_ain': f'Work/AI/Root/Event/{ev_name}.ain',
                'texts': (lambda lang, p=part, r=recipe: part_messages(p, r, lang)),
            })
    return specs


def patch_membership_card_pouch_msbt(raw_archive: bytes, language: str) -> bytes:
    """Rename ``Item_ClaimCheck`` to ``Biggoron Membership Card`` in ``ActorMsg/PouchContent.msbt``."""
    files = dict(sarc(raw_archive))
    if MESSAGE_FILE not in files:
        return raw_archive
    message = msbt.load(files[MESSAGE_FILE])
    is_fr = language.endswith('fr')
    if is_fr:
        updates = {
            f'{CLAIM_CHECK_ACTOR}_Name': 'Carte de Membre Biggoron',
            f'{CLAIM_CHECK_ACTOR}_Caption': (
                "Passe de maître forgeron de Biggoron.\n"
                "Permet de réclamer l'Épée de Biggoron et débloque ses forges finales."
            ),
            f'{CLAIM_CHECK_ACTOR}_GetMessage': 'Vous avez obtenu la Carte de Membre Biggoron !',
            f'{CLAIM_CHECK_ACTOR}_GetCaption': (
                "Biggoron honorera votre bon d'épée et forgera ses améliorations finales !"
            ),
            f'{CLAIM_CHECK_ACTOR}_ShopCaption': (
                "Passe de maître forgeron de Biggoron. Débloque ses forges finales."
            ),
        }
    else:
        updates = {
            f'{CLAIM_CHECK_ACTOR}_Name': 'Biggoron Membership Card',
            f'{CLAIM_CHECK_ACTOR}_Caption': (
                "Biggoron's master smithing pass.\n"
                "Allows claiming Biggoron's Sword and unlocks Biggoron's final-tier forging."
            ),
            f'{CLAIM_CHECK_ACTOR}_GetMessage': 'You got the Biggoron Membership Card!',
            f'{CLAIM_CHECK_ACTOR}_GetCaption': (
                "Biggoron will honor your sword claim and forge final-tier upgrades!"
            ),
            f'{CLAIM_CHECK_ACTOR}_ShopCaption': (
                "Biggoron's master smithing pass. Unlocks Biggoron's final-tier forging."
            ),
        }
    for label, text in updates.items():
        if label.endswith('_ShopCaption') and message.get(label) is None:
            continue
        message.set_raw(label, text.encode('utf-8') + b'\0')
    files[MESSAGE_FILE] = msbt.dump(message)
    return byml_codec.build_sarc(files)


def patch_bunny_hood_pouch_table(pouch_raw: bytes) -> bytes:
    """Allow Adult Link to equip Bunny Hood in ``RSDB/PouchActorInfo``."""
    doc = byml_codec.load(pouch_raw)
    by_id = {row['__RowId']: row for row in doc['root'] if isinstance(row, dict) and '__RowId' in row}
    for actor_id in BUNNY_ACTORS:
        row = by_id.get(actor_id)
        if row is None:
            raise ValueError(f'Missing PouchActorInfo row for Adult Bunny Hood: {actor_id}')
        row['AdultEquipment'] = BUNNY_ADULT_EQUIP
    return byml_codec.dump(doc)


def build_part_files(
    read_raw,
    recipes,
    message_archives=(),
    *,
    membership_card: bool = True,
    adult_bunny_hood: bool = False,
):
    """Build component packs, RSDB rows, GameData stocks/flags, Bunny Hood equip, and Claim Check texts."""
    from oot_rando.game.tracking_metadata import add_saved_flags

    modified, new = {}, {}
    specs = part_specs(recipes)
    if specs:
        part_mod, part_new = build_item_files(read_raw, specs, message_archives)
        modified.update(part_mod)
        new.update(part_new)

    def current(path):
        return modified[path] if path in modified else read_raw(path)

    if specs:
        part_actors = [spec['actor'] for spec in specs]
        gd_raw = add_pouch_stock_entries(current(GAMEDATA), part_actors)
    else:
        gd_raw = current(GAMEDATA)
    modified[GAMEDATA] = add_saved_flags(gd_raw, {forge_flag(r): False for r in forging.RECIPES})

    if adult_bunny_hood:
        modified[RSDB_FILES['PouchActorInfo']] = patch_bunny_hood_pouch_table(
            current(RSDB_FILES['PouchActorInfo'])
        )

    if membership_card:
        for path in message_archives:
            lang = path.split('/')[-1].split('.')[0]
            modified[path] = patch_membership_card_pouch_msbt(current(path), lang)

    return modified, new


# ------------------------------------------------------------------ smithy flows & MSBT

class _SmithyFlowEditor(FlowEditor):
    _SYSTEM_ACTORS = frozenset(('GameDataActor', 'PouchSystemActor', 'GameSystemActor', 'UISystemActor'))

    def actor(self, identifier):
        from evfl.actor import Actor
        from evfl.common import ActorIdentifier
        from evfl.container import Container

        owner = next((a for a in self.chart.actors if str(a.identifier) == identifier), None)
        if owner is not None:
            return owner
        if identifier not in self._SYSTEM_ACTORS:
            return super().actor(identifier)
        owner = Actor()
        owner.identifier = ActorIdentifier(identifier)
        owner.concurrent_clips = 1
        owner.params = Container()
        owner.params.data = dict(GAMEDATA_ACTOR_PARAMS)
        self.chart.actors.append(owner)
        return owner


def _talk_params(msg_id: str, choices: tuple[int, ...] = ()) -> dict:
    padded = list(choices) + [0] * (4 - len(choices))
    return {
        'ASName': '',
        'ChangeMstxtForActor': False,
        'ChoiceCancelNo': 0,
        'ChoiceDefaultNo': 0,
        'ChoiceLabel1': padded[0],
        'ChoiceLabel2': padded[1],
        'ChoiceLabel3': padded[2],
        'ChoiceLabel4': padded[3],
        'ChoiceNumber': len(choices),
        'EndDialogOption': 0,
        'IsAnimeDriven': False,
        'IsAnonymous': False,
        'IsCloseDialog': True,
        'IsNotBecomeSpeaker': False,
        'IsNotOpenIfSkipedMostRecent': False,
        'IsOverrideStyle': False,
        'IsPlayASAllSlot': False,
        'IsWaitEnd': True,
        'MaintainPerformanceState': 0,
        'MessageId': msg_id,
        'NotPlayLipSyncAnim': False,
        'OverrideStyle': 0,
    }


def _exclude_params(flags: tuple[str, ...]) -> dict:
    padded = list(flags) + [''] * (5 - len(flags))
    return {
        'ChoiceExcludeGameData1': padded[0],
        'ChoiceExcludeGameData2': padded[1],
        'ChoiceExcludeGameData3': padded[2],
        'ChoiceExcludeGameData4': padded[3],
        'ChoiceExcludeGameData5': padded[4],
        'IsInvertGameData1': False,
        'IsInvertGameData2': False,
        'IsInvertGameData3': False,
        'IsInvertGameData4': False,
        'IsInvertGameData5': False,
    }


def _pouch_change_params(actor: str, num: int) -> dict:
    return {
        'Actor': actor,
        'Num': num,
        'IsEquipDIrect': False,
        'IsSetMessageTargetActorName': False,
        'IsGetEvent': False,
    }


def _smithy_buckets(recipes, smithy: str) -> list[tuple[str, str, str, list[forging.ForgingRecipe]]]:
    smithy_recipes = [r for r in recipes if r.smithy == smithy]
    buckets = []
    for key, en_label, fr_label, cats in BUCKET_DEFS:
        grouped = [r for r in smithy_recipes if r.category in cats]
        if grouped:
            buckets.append((key, en_label, fr_label, grouped))
    return buckets


def _prereq_display_name(recipe: forging.ForgingRecipe, is_fr: bool) -> str:
    if not recipe.prereq:
        return ''
    item, count = recipe.prereq
    names_en = {
        ('Bomb Bag', 1): 'Bomb Bag',
        ('Bomb Bag', 2): 'Big Bomb Bag',
        ('Bow', 1): 'Fairy Bow',
        ('Bow', 2): 'Big Quiver',
        ('Slingshot', 1): 'Fairy Slingshot',
        ('Slingshot', 2): 'Big Bullet Bag',
        ('Deku Stick Capacity', 1): 'Deku Stick Upgrade (Tier 2)',
        ('Deku Nut Capacity', 1): 'Deku Nut Upgrade (Tier 2)',
        ('Progressive Scale', 1): 'Silver Scale',
        ('Progressive Hookshot', 1): 'Hookshot',
    }
    names_fr = {
        ('Bomb Bag', 1): 'Sac de Bombes',
        ('Bomb Bag', 2): 'Grand Sac de Bombes',
        ('Bow', 1): 'Arc des Fées',
        ('Bow', 2): 'Grand Carquois',
        ('Slingshot', 1): 'Lance-Pierre des Fées',
        ('Slingshot', 2): 'Grand Sac de Graines',
        ('Deku Stick Capacity', 1): 'Bâtons Mojo (Palier 2)',
        ('Deku Nut Capacity', 1): 'Noix Mojo (Palier 2)',
        ('Progressive Scale', 1): 'Écaille d\'Argent',
        ('Progressive Hookshot', 1): 'Grappin',
    }
    table = names_fr if is_fr else names_en
    return table.get((item, count), f'{item} (Tier {count})')


def smithy_msbt_entries(
    stem: str,
    smithy: str,
    recipes,
    *,
    cost_tier: str = 'normal',
    language: str = 'USen',
) -> dict[str, str]:
    """Return ``{msbt_label: text}`` for ``EventFlowMsg/<stem>.msbt``."""
    is_fr = language.endswith('fr')
    smithy_recipes = [r for r in recipes if r.smithy == smithy]
    if not smithy_recipes:
        return {}

    entries: dict[str, str] = {}
    if is_fr:
        entries[f'{CHOICE_FORGE:04d}'] = '[Maître Forge]' if smithy == 'biggoron' else '[Forger]'
        entries[f'{CHOICE_GIANT_KNIFE:04d}'] = '[Lame Géante]'
        entries[f'{CHOICE_CHAT:04d}'] = '[Discuter]'
        entries[f'{CHOICE_TRADE:04d}'] = '[Quête / Épée]'
        entries[f'{CHOICE_BACK:04d}'] = '[Retour]'
        entries[f'{CHOICE_NEXT:04d}'] = '[Page suivante]'
        entries[f'{CHOICE_CONFIRM:04d}'] = '[Forger !]'
        entries[f'{CHOICE_CANCEL:04d}'] = '[Annuler]'
        for idx, (_key, _en, fr_lbl, _grp) in enumerate(BUCKET_DEFS):
            entries[f'{CHOICE_CAT_BASE + idx:04d}'] = fr_lbl
        entries['RandoForge_Top'] = (
            'Besoin de ma maître forge, gorrro ?' if smithy == 'biggoron'
            else 'Que puis-je forger pour toi, goro ?'
        )
        entries['RandoForge_Cats'] = 'Quelle catégorie veux-tu consulter, goro ?'
        entries['RandoForge_Page'] = 'Choisis une pièce à forger, goro !'
        entries['RandoForge_NeedCard'] = (
            "Reviens avec la Carte de Membre Biggoron, gorrro !\n"
            "(Termine la quête des Gouttes pour les Yeux pour l'obtenir.)"
        )
        entries['RandoForge_Bye'] = 'Reviens quand tu veux, goro !'
        entries['RandoForge_Cancel'] = 'Une autre fois peut-être, goro !'
        entries['RandoForge_BunnyUpgraded'] = (
            'Ton Capuchon de Lapin est ajusté pour un adulte et enchanté pour courir plus vite, gorrro !'
        )
    else:
        entries[f'{CHOICE_FORGE:04d}'] = '[Master Forge]' if smithy == 'biggoron' else '[Forge at Smithy]'
        entries[f'{CHOICE_GIANT_KNIFE:04d}'] = "[Giant's Knife]"
        entries[f'{CHOICE_CHAT:04d}'] = '[Just Chat]'
        entries[f'{CHOICE_TRADE:04d}'] = '[Continue Trade Quest]'
        entries[f'{CHOICE_BACK:04d}'] = '[Back]'
        entries[f'{CHOICE_NEXT:04d}'] = '[Next Page]'
        entries[f'{CHOICE_CONFIRM:04d}'] = '[Forge!]'
        entries[f'{CHOICE_CANCEL:04d}'] = '[Never mind]'
        for idx, (_key, en_lbl, _fr, _grp) in enumerate(BUCKET_DEFS):
            entries[f'{CHOICE_CAT_BASE + idx:04d}'] = en_lbl
        entries['RandoForge_Top'] = (
            'Need my master forge, gorrro?' if smithy == 'biggoron'
            else 'What can I hammer out for you, goro?'
        )
        entries['RandoForge_Cats'] = 'Which smithy category are you lookin\' for, goro?'
        entries['RandoForge_Page'] = 'Pick an item to forge, goro!'
        entries['RandoForge_NeedCard'] = (
            "Come back once you have the Biggoron Membership Card, gorrro!\n"
            "(Finish the Eye Drops trade quest to earn it first.)"
        )
        entries['RandoForge_Bye'] = 'Come back anytime, goro!'
        entries['RandoForge_Cancel'] = 'Maybe next time, goro!'
        entries['RandoForge_BunnyUpgraded'] = (
            'Your Bunny Hood is now fitted for an adult and enchanted for swift footing, gorrro!'
        )

    bow_socket_ids = getattr(forging, 'BOW_SOCKET_RECIPE_IDS', ())
    for r_idx, recipe in enumerate(smithy_recipes):
        cost = forging.recipe_cost(recipe, cost_tier)
        parts_str = ', '.join(recipe.components)
        prereq_str = _prereq_display_name(recipe, is_fr)
        is_bow_socket = recipe.id in bow_socket_ids
        entries[f'{CHOICE_RECIPE_BASE + r_idx:04d}'] = f'{recipe.label} ({cost}r)'
        if is_fr:
            entries[f'RandoForge_Held_{recipe.id}'] = (
                f'Tu possèdes déjà {recipe.label} ou une version supérieure, goro !'
            )
            entries[f'RandoForge_Prereq_{recipe.id}'] = (
                f'Tu as besoin de « {prereq_str} » avant de forger {recipe.label}, goro !'
            )
            entries[f'RandoForge_Missing_{recipe.id}'] = (
                f'Pour forger {recipe.label} ({cost} Rubis), apporte :\n{parts_str}'
            )
            entries[f'RandoForge_Confirm_{recipe.id}'] = (
                f'Forger {recipe.label} pour {cost} Rubis ?\nPièces : {parts_str}'
            )
            entries[f'RandoForge_NoRupees_{recipe.id}'] = (
                f"Désolé, goro... Il te faut {cost} Rubis pour forger {recipe.label} !"
            )
            if is_bow_socket:
                entries[f'RandoForge_Done_{recipe.id}'] = (
                    f"Et voilà ! Tes {recipe.ap_item} sont forgées et prêtes dans l'inventaire de ton Arc des Fées, goro !"
                )
                entries[f'RandoForge_DoneNoBow_{recipe.id}'] = (
                    f"{recipe.ap_item} forgées ! Elles sont acquises, mais n'entreront dans ton inventaire utilisable "
                    f"que lorsque tu posséderas l'Arc des Fées, goro !"
                )
            else:
                entries[f'RandoForge_Done_{recipe.id}'] = (
                    f'Et voilà ! Fais bon usage de : {recipe.label}, goro !'
                )
        else:
            entries[f'RandoForge_Held_{recipe.id}'] = (
                f'You already hold {recipe.label} or a superior piece, goro!'
            )
            entries[f'RandoForge_Prereq_{recipe.id}'] = (
                f'You need {prereq_str} before I can forge {recipe.label}, goro!'
            )
            entries[f'RandoForge_Missing_{recipe.id}'] = (
                f'To forge {recipe.label} ({cost} Rupees), bring:\n{parts_str}'
            )
            entries[f'RandoForge_Confirm_{recipe.id}'] = (
                f'Forge {recipe.label} for {cost} Rupees?\nRequires: {parts_str}'
            )
            entries[f'RandoForge_NoRupees_{recipe.id}'] = (
                f'Sorry, goro... You need {cost} Rupees to forge {recipe.label}!'
            )
            if is_bow_socket:
                entries[f'RandoForge_Done_{recipe.id}'] = (
                    f'There you go! Your {recipe.ap_item} are forged and ready in your Fairy Bow inventory, goro!'
                )
                entries[f'RandoForge_DoneNoBow_{recipe.id}'] = (
                    f'Forged {recipe.ap_item}! They have been acquired, and are not placed in your usable inventory '
                    f'unless you own the Fairy Bow, goro!'
                )
            else:
                entries[f'RandoForge_Done_{recipe.id}'] = (
                    f'There you go! Put that {recipe.label} to good use, goro!'
                )
    return entries


def patch_smithy_messages(
    raw_archive: bytes,
    language: str,
    recipes,
    *,
    cost_tier: str = 'normal',
) -> bytes:
    """Add forging dialogue and choice labels to smithy ``EventFlowMsg/*.msbt`` in one Mals archive."""
    files = dict(sarc(raw_archive))
    changed = False
    for stem, smithy in SMITHY_FLOWS:
        msbt_path = f'EventFlowMsg/{stem}.msbt'
        if msbt_path not in files:
            continue
        entries = smithy_msbt_entries(stem, smithy, recipes, cost_tier=cost_tier, language=language)
        if not entries:
            continue
        message = msbt.load(files[msbt_path])
        for label, text in entries.items():
            message.set_raw(label, text.encode('utf-8') + b'\0')
        files[msbt_path] = msbt.dump(message)
        changed = True
    return byml_codec.build_sarc(files) if changed else raw_archive


def _build_recipe_transaction(
    editor: _SmithyFlowEditor,
    fresh,
    speaker: str,
    msg_stem: str,
    recipe: forging.ForgingRecipe,
    recipe_idx: int,
    cost_tier: str,
):
    """Build the full anti-downgrade / prereq / parts / Rupee / grant event chain for ``recipe``."""
    cost = forging.recipe_cost(recipe, cost_tier)
    msg_prefix = f'EventFlowMsg/{msg_stem}:'

    # Terminal outcome messages
    held_msg = editor.action(
        fresh(f'RF_HeldMsg_{recipe.id}'), speaker, 'EventTalk',
        _talk_params(msg_prefix + f'RandoForge_Held_{recipe.id}'),
    )
    prereq_msg = editor.action(
        fresh(f'RF_PrereqMsg_{recipe.id}'), speaker, 'EventTalk',
        _talk_params(msg_prefix + f'RandoForge_Prereq_{recipe.id}'),
    )
    missing_msg = editor.action(
        fresh(f'RF_MissingMsg_{recipe.id}'), speaker, 'EventTalk',
        _talk_params(msg_prefix + f'RandoForge_Missing_{recipe.id}'),
    )
    cancel_msg = editor.action(
        fresh(f'RF_CancelMsg_{recipe.id}'), speaker, 'EventTalk',
        _talk_params(msg_prefix + 'RandoForge_Cancel'),
    )
    close_cancel = editor.action(
        fresh(f'RF_CloseCancel_{recipe.id}'), 'UISystemActor', 'EventTriggerCloseRupeeDisplay', None,
    )
    link(close_cancel, cancel_msg)

    no_rupees_msg = editor.action(
        fresh(f'RF_NoRupeesMsg_{recipe.id}'), speaker, 'EventTalk',
        _talk_params(msg_prefix + f'RandoForge_NoRupees_{recipe.id}'),
    )
    close_poor = editor.action(
        fresh(f'RF_ClosePoor_{recipe.id}'), 'UISystemActor', 'EventTriggerCloseRupeeDisplay', None,
    )
    link(close_poor, no_rupees_msg)

    is_bow_socket = recipe.id in getattr(forging, 'BOW_SOCKET_RECIPE_IDS', ())

    # Grant step
    if recipe.id == 'adult_bunny_hood':
        bunny_done = editor.action(
            fresh('RF_BunnyDoneMsg'), speaker, 'EventTalk',
            _talk_params(msg_prefix + 'RandoForge_BunnyUpgraded'),
        )
        bunny_give = editor.subflow(
            fresh('RF_GiveBunny'), GET_FLOW, GET_ENTRY, {'ActorName': recipe.output_actor},
        )
        link(bunny_give, bunny_done)
        grant_head = editor.switch(
            fresh('RF_HasBunny'), 'GameDataActor', 'EventQueryIsGameDataBool',
            {'GameDataName': 'IsGet.Armor_Child_Mask_Bunny', 'Index': -1},
            true=bunny_done,
            false=bunny_give,
        )
    elif is_bow_socket:
        done_msg = editor.action(
            fresh(f'RF_DoneMsg_{recipe.id}'), speaker, 'EventTalk',
            _talk_params(msg_prefix + f'RandoForge_Done_{recipe.id}'),
        )
        done_no_bow_msg = editor.action(
            fresh(f'RF_DoneNoBowMsg_{recipe.id}'), speaker, 'EventTalk',
            _talk_params(msg_prefix + f'RandoForge_DoneNoBow_{recipe.id}'),
        )
        has_bow_after = editor.switch(
            fresh(f'RF_HasBowAfter_{recipe.id}'), 'PouchSystemActor', 'EventQueryIsExistInPouch',
            {'Actor': 'Weapon_Range_Bow', 'Num': 1},
            true=done_msg,
            false=done_no_bow_msg,
        )
        bow_gate = editor.subflow(
            fresh(f'RF_BowGate_{recipe.id}'), 'ActionGuide', 'RandoBowGate', None,
        )
        link(bow_gate, has_bow_after)
        grant_head = editor.subflow(
            fresh(f'RF_Give_{recipe.id}'), GET_FLOW, GET_ENTRY, {'ActorName': recipe.output_actor},
        )
        link(grant_head, bow_gate)
    else:
        done_msg = editor.action(
            fresh(f'RF_DoneMsg_{recipe.id}'), speaker, 'EventTalk',
            _talk_params(msg_prefix + f'RandoForge_Done_{recipe.id}'),
        )
        after_give = done_msg
        companion_bags = {
            'Item_Range_SlingShot': (
                'Item_BulletBag_Small',
                ('Item_BulletBag_Small', 'Item_BulletBag_Medium', 'Item_BulletBag_Large'),
            ),
            'Item_Range_Bow': (
                'Item_Quiver_Small',
                ('Item_Quiver_Small', 'Item_Quiver_Medium', 'Item_Quiver_Large'),
            ),
        }.get(recipe.output_actor)
        if companion_bags is not None:
            small_bag, bag_tiers = companion_bags
            give_bag = editor.action(
                fresh(f'RF_GiveBag_{recipe.id}'), 'PouchSystemActor', 'EventTriggerAddOrRemovePouchContent',
                _pouch_change_params(small_bag, 1),
            )
            link(give_bag, after_give)
            bag_check = give_bag
            for tier_idx, bag_actor in enumerate(reversed(bag_tiers)):
                bag_check = editor.switch(
                    fresh(f'RF_HasBag_{recipe.id}_{len(bag_tiers) - 1 - tier_idx}'),
                    'PouchSystemActor', 'EventQueryIsExistInPouch',
                    {'Actor': bag_actor, 'Num': 1},
                    true=after_give,
                    false=bag_check,
                )
            after_give = bag_check
        grant_head = editor.subflow(
            fresh(f'RF_Give_{recipe.id}'), GET_FLOW, GET_ENTRY, {'ActorName': recipe.output_actor},
        )
        link(grant_head, after_give)

    # Close rupee display -> grant item
    close_paid = editor.action(
        fresh(f'RF_ClosePaid_{recipe.id}'), 'UISystemActor', 'EventTriggerCloseRupeeDisplay', None,
    )
    link(close_paid, grant_head)

    # Mark RandoCraft.<recipe.id> = True
    mark_crafted = editor.action(
        fresh(f'RF_Mark_{recipe.id}'), 'GameDataActor', 'EventTriggerSetGameDataBool',
        {'GameDataName': forge_flag(recipe), 'Index': -1, 'Value': True},
    )
    link(mark_crafted, close_paid)

    # Consume each component in reverse so chain runs forward
    cur = mark_crafted
    for part in reversed(recipe.parts):
        take = editor.action(
            fresh(f'RF_Take_{recipe.id}_{part.actor}'),
            'PouchSystemActor', 'EventTriggerAddOrRemovePouchContent',
            _pouch_change_params(part.actor, -1),
        )
        link(take, cur)
        cur = take

    # Deduct Rupees
    sub_rupee = editor.action(
        fresh(f'RF_SubRupee_{recipe.id}'), 'PouchSystemActor', 'EventTriggerAddGameDataIntToRupee',
        {'IsSignInverse': True, 'GameDataName': 'SimpleShop_Price'},
    )
    link(sub_rupee, cur)
    set_price = editor.action(
        fresh(f'RF_SetPrice_{recipe.id}'), 'GameDataActor', 'EventTriggerSetGameDataInt',
        {'GameDataName': 'SimpleShop_Price', 'Index': -1, 'Value': cost},
    )
    link(set_price, sub_rupee)

    # Check Rupee balance
    has_rupees = editor.switch(
        fresh(f'RF_HasRupees_{recipe.id}'), 'PouchSystemActor', 'EventQueryHasRuppe',
        {'Value': cost},
        true=set_price,
        false=close_poor,
    )

    # Confirm choice
    confirm_sw = editor.switch(
        fresh(f'RF_ConfirmChoice_{recipe.id}'), 'GameSystemActor', 'EventQueryTalkChoice2',
        None, true=has_rupees, false=close_cancel,
    )
    confirm_talk = editor.action(
        fresh(f'RF_ConfirmTalk_{recipe.id}'), speaker, 'EventTalk',
        _talk_params(msg_prefix + f'RandoForge_Confirm_{recipe.id}', (CHOICE_CONFIRM, CHOICE_CANCEL)),
    )
    link(confirm_talk, confirm_sw)
    open_rupee = editor.action(
        fresh(f'RF_OpenRupee_{recipe.id}'), 'UISystemActor', 'EventTriggerOpenRupeeDisplay',
        {'IsNeedMaxNum': False, 'IsWaitChoiceBtnIn': True},
    )
    link(open_rupee, confirm_talk)

    # Component checks
    comp_head = open_rupee
    for part in reversed(recipe.parts):
        comp_head = editor.switch(
            fresh(f'RF_HasPart_{recipe.id}_{part.actor}'), 'PouchSystemActor', 'EventQueryIsExistInPouch',
            {'Actor': part.actor, 'Num': 1},
            true=comp_head,
            false=missing_msg,
        )

    # Tier prerequisite check (Elemental Arrows can be forged before owning Fairy Bow;
    # ActionGuide:RandoBowGate parks them until Weapon_Range_Bow is acquired).
    tx_head = comp_head
    if recipe.prereq_actor and not is_bow_socket:
        tx_head = editor.switch(
            fresh(f'RF_Prereq_{recipe.id}'), 'GameDataActor', 'EventQueryIsGameDataBool',
            {'GameDataName': f'IsGet.{pouch_name(recipe.prereq_actor)}', 'Index': -1},
            true=tx_head,
            false=prereq_msg,
        )

    # Anti-downgrade guard (same or higher tier already held)
    for actor in reversed(forging.blocked_if_held_actors(recipe)):
        q_actor, q_name, q_params = held_query(actor)
        tx_head = editor.switch(
            fresh(f'RF_NoDowngrade_{recipe.id}_{actor}'), q_actor, q_name, q_params,
            true=held_msg,
            false=tx_head,
        )

    return tx_head


def _update_subflow_indices(chart) -> None:
    from evfl.event import SubFlowEvent, SubFlowSwitchEvent

    for ep in chart.entry_points:
        if ep.main_event is None or ep.main_event.v is None:
            continue
        existing = list(getattr(ep, '_sub_flow_event_indices', ()) or ())
        existing_set = set(existing)
        for ev in reachable(ep.main_event.v):
            if isinstance(ev.data, (SubFlowEvent, SubFlowSwitchEvent)):
                idx = chart.events.index(ev)
                if idx not in existing_set:
                    existing.append(idx)
                    existing_set.add(idx)
        ep._sub_flow_event_indices = existing


def patch_smithy_flow(
    stem: str,
    raw: bytes,
    recipes,
    *,
    cost_tier: str = 'normal',
    membership_card: bool = True,
) -> bytes:
    """Patch one smithy EventFlow (Medigoron Child/Adult or Biggoron Adult) with in-world forging."""
    from evfl.entry_point import EntryPoint
    from evfl.util import make_index

    smithy_map = {
        MEDIGORON_CHILD: 'medigoron',
        MEDIGORON_ADULT: 'medigoron',
        BIGGORON_ADULT: 'biggoron',
    }
    base_stem = stem[:-4] if stem.endswith('.110') else stem
    if base_stem not in smithy_map:
        raise ValueError(f'Unknown smithy EventFlow: {stem}')
    smithy = smithy_map[base_stem]

    smithy_recipes = [r for r in recipes if r.smithy == smithy]
    if not smithy_recipes:
        return raw

    editor = _SmithyFlowEditor(raw, base_stem)
    chart = editor.chart
    if any(ep.name == FORGE_ENTRY for ep in chart.entry_points):
        raise ValueError(f'{stem} already patched for forging.')

    for sys_actor in ('GameDataActor', 'PouchSystemActor', 'GameSystemActor', 'UISystemActor'):
        editor.actor(sys_actor)

    speaker = BIGGORON_ADULT if smithy == 'biggoron' else 'Npc_EventStarter'
    msg_prefix = f'EventFlowMsg/{base_stem}:'

    existing_names = {e.name for e in chart.events}
    seq = 0

    def fresh(prefix: str) -> str:
        nonlocal seq
        while True:
            cand = f'{prefix}_{seq}'
            seq += 1
            if cand not in existing_names:
                existing_names.add(cand)
                return cand

    # Build transaction chains for each recipe
    recipe_idx_map = {r.id: idx for idx, r in enumerate(smithy_recipes)}
    tx_heads = {
        r.id: _build_recipe_transaction(editor, fresh, speaker, base_stem, r, recipe_idx_map[r.id], cost_tier)
        for r in smithy_recipes
    }

    bye_msg = editor.action(fresh('RF_Bye'), speaker, 'EventTalk', _talk_params(msg_prefix + 'RandoForge_Bye'))

    # Build Category Menu & paginated recipe menus
    buckets = _smithy_buckets(recipes, smithy)
    bucket_entries = []
    # Placeholder for category menu head so Last Page [Back] can loop back
    cat_choices = tuple(
        CHOICE_CAT_BASE + [b_key for b_key, _, _, _ in BUCKET_DEFS].index(key)
        for key, _, _, _ in buckets
    ) + (CHOICE_BACK,)
    cat_talk = editor.action(
        fresh('RF_CatTalk'), speaker, 'EventTalk',
        _talk_params(msg_prefix + 'RandoForge_Cats', cat_choices),
    )

    for b_key, _en, _fr, grp in buckets:
        pages = [grp[i:i + 3] for i in range(0, len(grp), 3)]
        page_heads = []
        # Create page head events in forward order, wire transitions cleanly
        page_talks = []
        page_excludes = []
        for p_idx, page_recipes in enumerate(pages):
            is_last = p_idx == len(pages) - 1
            tail_choice = CHOICE_BACK if is_last else CHOICE_NEXT
            choices = tuple(CHOICE_RECIPE_BASE + recipe_idx_map[r.id] for r in page_recipes) + (tail_choice,)
            excl = editor.action(
                fresh(f'RF_Excl_{b_key}_p{p_idx}'), 'GameDataActor', 'EventTriggerExcludeNextTalkChoice',
                _exclude_params(tuple(forge_flag(r) for r in page_recipes)),
            )
            ptalk = editor.action(
                fresh(f'RF_PageTalk_{b_key}_p{p_idx}'), speaker, 'EventTalk',
                _talk_params(msg_prefix + 'RandoForge_Page', choices),
            )
            link(excl, ptalk)
            page_excludes.append(excl)
            page_talks.append(ptalk)

            # Pre-check held same/higher progressive tiers so already-superseded recipes are hidden too
            head = excl
            for r in reversed(page_recipes):
                blocked = forging.blocked_if_held_actors(r)
                if not blocked:
                    continue
                mark_sup = editor.action(
                    fresh(f'RF_MarkSup_{r.id}'), 'GameDataActor', 'EventTriggerSetGameDataBool',
                    {'GameDataName': forge_flag(r), 'Index': -1, 'Value': True},
                )
                link(mark_sup, head)
                cur_chk = head
                for ba in reversed(blocked):
                    qa, qn, qp = held_query(ba)
                    cur_chk = editor.switch(
                        fresh(f'RF_SupChk_{r.id}_{ba}'), qa, qn, qp,
                        true=mark_sup,
                        false=cur_chk,
                    )
                head = cur_chk
            page_heads.append(head)

        for p_idx, page_recipes in enumerate(pages):
            tail_target = cat_talk if p_idx == len(pages) - 1 else page_heads[p_idx + 1]
            cases = {i: tx_heads[r.id] for i, r in enumerate(page_recipes)}
            cases[len(page_recipes)] = tail_target
            q_name = f'EventQueryTalkChoice{len(page_recipes) + 1}'
            sw = editor.actor('GameSystemActor')
            from evfl.event import SwitchEvent
            from evfl.util import make_index as _mk_idx, make_rindex as _mk_ridx
            sw_data = SwitchEvent()
            sw_data.actor = _mk_ridx(sw)
            sw_data.actor_query = _mk_ridx(editor._holder(sw.queries, q_name))
            sw_data.cases = {k: _mk_idx(t) for k, t in cases.items()}
            sw_ev = editor._event(fresh(f'RF_PageChoice_{b_key}_p{p_idx}'), sw_data, None)
            link(page_talks[p_idx], sw_ev)

        bucket_entries.append(page_heads[0])

    # Wire Category Menu switch -> bucket_entries[i] or bye_msg
    from evfl.event import SwitchEvent
    from evfl.util import make_index as _mk_idx, make_rindex as _mk_ridx
    cat_sw_cases = {i: head for i, head in enumerate(bucket_entries)}
    cat_sw_cases[len(bucket_entries)] = bye_msg
    gs_actor = editor.actor('GameSystemActor')
    cat_sw_data = SwitchEvent()
    cat_sw_data.actor = _mk_ridx(gs_actor)
    cat_sw_data.actor_query = _mk_ridx(editor._holder(gs_actor.queries, f'EventQueryTalkChoice{len(cat_choices)}'))
    cat_sw_data.cases = {k: _mk_idx(t) for k, t in cat_sw_cases.items()}
    cat_sw = editor._event(fresh('RF_CatChoice'), cat_sw_data, None)
    link(cat_talk, cat_sw)

    # Entry point RandoForge_Entry: membership check for Biggoron when enabled
    entry_head = cat_talk
    if smithy == 'biggoron' and membership_card:
        need_card = editor.action(
            fresh('RF_NeedCard'), speaker, 'EventTalk',
            _talk_params(msg_prefix + 'RandoForge_NeedCard'),
        )
        entry_head = editor.switch(
            fresh('RF_CheckCard'), 'GameDataActor', 'EventQueryIsGameDataBool',
            {'GameDataName': f'IsGet.{CLAIM_CHECK_ACTOR}', 'Index': -1},
            true=cat_talk,
            false=need_card,
        )

    forge_ep = EntryPoint(FORGE_ENTRY)
    forge_ep.main_event = make_index(entry_head)
    forge_ep._sub_flow_event_indices = []
    chart.entry_points.append(forge_ep)

    events_by_name = {e.name: e for e in chart.events}

    def splice_top_choice(src_name: str, expected_nxt: str, choices: tuple[int, ...], branches: list):
        src_ev = events_by_name.get(src_name)
        if src_ev is None or getattr(src_ev.data, 'nxt', None) is None or src_ev.data.nxt.v is None:
            raise ValueError(f'Missing expected smithy anchor {src_name} in {stem}')
        if src_ev.data.nxt.v.name != expected_nxt:
            raise ValueError(
                f'Unexpected smithy anchor target for {src_name} in {stem}: '
                f'{src_ev.data.nxt.v.name} != {expected_nxt}'
            )
        forge_call = editor.subflow(fresh('RF_OpenForge'), '', FORGE_ENTRY, None)
        sw_data = SwitchEvent()
        sw_data.actor = _mk_ridx(gs_actor)
        sw_data.actor_query = _mk_ridx(editor._holder(gs_actor.queries, f'EventQueryTalkChoice{len(choices)}'))
        all_branches = [forge_call] + list(branches)
        sw_data.cases = {k: _mk_idx(target) for k, target in enumerate(all_branches)}
        sw_ev = editor._event(fresh('RF_TopChoice'), sw_data, None)
        talk_ev = editor.action(
            fresh('RF_TopTalk'), speaker, 'EventTalk',
            _talk_params(msg_prefix + 'RandoForge_Top', choices),
        )
        link(talk_ev, sw_ev)
        src_ev.data.nxt = make_index(talk_ev)

    if base_stem == MEDIGORON_CHILD:
        splice_top_choice('Event30', 'Event4', (CHOICE_FORGE, CHOICE_CHAT), [events_by_name['Event4']])
    elif base_stem == MEDIGORON_ADULT:
        splice_top_choice(
            'Event54', 'Event19',
            (CHOICE_FORGE, CHOICE_GIANT_KNIFE, CHOICE_CHAT),
            [events_by_name['Event19'], bye_msg],
        )
    else:
        # Npc_Goron_Biggoron_Adult: preserve all proximity/camera/first-meeting & trade steps;
        # insert [Master Forge] / [Continue Trade Quest or Just Chat] after camera/mask-talk setup.
        # Verify Claim Check is never removed from Pouch.
        for ev in chart.events:
            params = dict(ev.data.params.data) if getattr(ev.data, 'params', None) else {}
            if params.get('Actor') == CLAIM_CHECK_ACTOR and int(params.get('Num', 0)) < 0:
                raise ValueError('Item_ClaimCheck removal detected in Biggoron flow!')

        biggoron_hooks = (
            ('Event3', 'Event130', CHOICE_CHAT),
            ('Event259', 'Event5', CHOICE_CHAT),
            ('Event203', 'Event92', CHOICE_TRADE),
            ('Event169', 'Event10', CHOICE_TRADE),
            ('Event210', 'Event36', CHOICE_TRADE),
            ('Event266', 'Event36', CHOICE_TRADE),
            ('Event204', 'Event103', CHOICE_TRADE),
            ('Event97', 'Event66', CHOICE_TRADE),
            ('Event239', 'Event242', CHOICE_TRADE),
            ('Event9', 'Event42', CHOICE_CHAT),
        )
        for src_name, dst_name, fallback_choice in biggoron_hooks:
            splice_top_choice(src_name, dst_name, (CHOICE_FORGE, fallback_choice), [events_by_name[dst_name]])

    _update_subflow_indices(chart)
    result, _ = editor.write(f'Smithy forging flow ({stem})')
    return result


def patch_smithy_files(
    extra_raw: dict,
    members,
    read_raw,
    recipes,
    *,
    cost_tier: str = 'normal',
    membership_card: bool = True,
) -> dict:
    """Patch all smithy EventFlows (base and ``.110`` variants) and Mals MSBTs into ``extra_raw``."""
    if not any(r.smithy in ('medigoron', 'biggoron') for r in recipes):
        return {'flows': [], 'messages': []}

    patched_flows = []
    for stem, _smithy in SMITHY_FLOWS:
        for path in event_paths(members, stem):
            flow_stem = path[len('Event/EventFlow/'):-len('.bfevfl.zs')]
            raw = extra_raw.get(path) or read_raw(path)
            extra_raw[path] = patch_smithy_flow(
                flow_stem, raw, recipes, cost_tier=cost_tier, membership_card=membership_card,
            )
            patched_flows.append(path)

    mals_paths = sorted(m for m in members if m.startswith('Mals/') and '.Product.110.' in m)
    patched_mals = []
    for m_path in mals_paths:
        lang = m_path.split('/', 1)[1].split('.', 1)[0]
        raw = extra_raw.get(m_path) or read_raw(m_path)
        patched = patch_smithy_messages(raw, lang, recipes, cost_tier=cost_tier)
        if patched != raw:
            extra_raw[m_path] = patched
            patched_mals.append(m_path)

    return {
        'flows': patched_flows,
        'messages': patched_mals,
        'recipes': [r.id for r in recipes],
        'cost_tier': cost_tier,
        'membership_card': bool(membership_card),
    }
