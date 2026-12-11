"""Non-chest reward sources of the complete randomizer.

Every source becomes an *entry* with the same fields as a chest group of
``remake_world.match_locations`` plus ``source`` and ``form``:

* ``skulltula`` (gold skulltulas): ``Dynamic.Drop__DropActor`` added to the
  enemy, world form. A token placed back on a skulltula leaves it untouched;
* ``shop`` (shelf items): ``Gyaml`` of the shelf actor, shop form;
* ``freestanding`` (heart pieces, rupees and hearts placed in the world):
  ``Gyaml`` of the pickup, world form;
* ``pots``/``bushes``/``rocks``/``crates``/``beehives``/``trees``: explicit native
  ``Drop__DropActor`` of the object, world form (these objects respawn).
  Empty rocks (no drop field at all) receive a new ``Drop__DropActor`` when
  their pack declares it as an instance parameter. Trees (``Obj_Tree_*``) have none either
  and receive one the same way; trees whose drop table is explicitly ``None``
  stay vanilla. Colossus palms are left out (drop never observed);
* ``npc`` (NPC and minigame gifts): the item parameter of the giving event,
  event form. Trade items, songs, cows and masks are never touched;
* ``scrub`` (one-time business scrubs: upgrades and heart pieces): the item
  parameter of their purchase sub-flow, event form; its price follows the option;
* ``boss`` (spiritual stones and medallions), ``fairy`` (great fairy rewards)
  and ``quest`` (story rewards: ocarinas, Zelda's letter, light arrows,
  Biggoron's sword): the item parameter of their giving cutscene, event form;
* ``song`` (the 12 song cutscenes): their silent add, event form; the melody
  teaching and the text-only get are handled by ``song_adapter``;
* ``bossheart`` (boss heart containers): ``Gyaml`` of the placed container,
  world form.

Only static evidence backs these adapters; each family needs an in-game pilot.
"""
import math
import re
from collections import Counter, defaultdict

from oot_rando.game.item_forms import WORLD_CANONICAL
from oot_rando.game.randomizer_categories import candidate_category
from oot_rando.game.remake_world import (FOLDER_AREAS, FOLDER_DUNGEON, actor_item, map_age,
                                        inaccessible_child_actor, source_age)


def _split_age_member(member):
    for age, prefix in (('child', 'Child|'), ('adult', 'Adult|')):
        if member.startswith(prefix):
            return age, member[len(prefix):]
    return None, member

GIVE_PARAMS = ('ActorName', 'ReveiveItem', 'ReceiveItem', 'TakenRewardActor', 'Actor')
ENVIRONMENT = ('pots', 'bushes', 'rocks', 'crates', 'beehives', 'trees', 'signs')
FREESTANDING_JUNK = ('Obj_Rupee_Green', 'Obj_Rupee_Blue', 'Obj_Rupee_Red', 'Obj_Rupee_Purple',
                     'Obj_Rupee_Gold', 'Obj_Heart')
ENV_DROPS = FREESTANDING_JUNK
# Sources without any vanilla drop that still accept an instance Drop__DropActor
# (most rocks of the remake: only 14 of 311 have an explicit drop). Empty pots and
# crates too (Discord 14/11: Kakariko's 30 Obj_Pot_A_08 and every Hyrule Castle pot
# and crate were left out; Obj_Pot_A_01/A_08 and Obj_BrokenBox_A_01 expose
# Drop__DropActor per instance). Pots/crates with a random drop table stay vanilla.
EMPTY_SOURCES = ('rocks', 'pots', 'crates', 'trees', 'bushes', 'beehives', 'signs')
EMPTY_VANILLA = 'Rupee (1)'
# Tier 3.1: non-reset Drop__DropTable actors (strictly excluding SupplyItemResetSystemActor,
# _Dream boss-rush actors, Respawn variants, Presence-gated actors, and 'None' drop tables).
# Tier 4: physical cow spots in the 2026 remake (8 distinct cows across 14 banc instances).
# Each entry: (cow_name, folder, (x, y, z), radius, ap_location_or_None, guards)
COW_SPOTS = (
    ('DMT Cow Grotto Cow', 'DeathMountainTrail', (-25.3, 63.7, -13.9), 4.0, 'DMT Cow Grotto Cow', ()),
    ('HF Cow Grotto Cow', 'HyruleField', (-257.6, 120.3, 129.3), 4.0, 'HF Cow Grotto Cow', ()),
    ('LLR Stables Left Cow', 'HyruleField', (-85.3, 150.7, 205.0), 1.6, 'LLR Stables Left Cow', ()),
    ('LLR Stables Right Cow', 'HyruleField', (-86.0, 150.7, 208.2), 1.6, 'LLR Stables Right Cow', ()),
    ('Kak Impas House Cow', 'KakarikoVillage', (-46.7, 104.6, 114.6), 4.0, 'Kak Impas House Cow', ()),
    ('GV Cow', 'GerudoValley', (-7.9, 47.2, -15.2), 4.0, 'GV Cow', ()),
    ('KF Links House Cow', 'KokiriForest', (-44.5, 118.4, 16.6), 4.0, 'KF Links House Cow', ()),
    ('GF Cow', 'GerudoFortress', (58.2, 115.0, 56.3), 4.0, None,
     ('Region|Gerudo Fortress', 'Souls|Can Play Eponas Song')),
)


def _match_cow_spot(folder, position):
    if not isinstance(position, (list, tuple)) or len(position) != 3:
        return None
    for spec in COW_SPOTS:
        name, s_folder, center, radius, ap_loc, guards = spec
        if s_folder == folder and math.dist(position, center) <= radius:
            return spec
    return None


TIER3_DROP_TABLE_SOURCES = ('pots', 'rocks', 'crates', 'bushes')
# Tier 3.2: Deku Tree scrub-drop freestanding pickups (gated on room + can_stun_deku + DekuScrub soul).
TIER3_SCRUB_DROP_PRESENCE = frozenset((
    'Enemy_Scrub_Deku_ItemDrop_01',
    'Enemy_Scrub_Deku_ItemDrop_02',
    'Enemy_Scrub_Deku_ItemDrop_03',
))
TIER3_SCRUB_DROP_ROOMS = {
    1: 'Region|Deku Tree Lobby',
    5: 'Region|Deku Tree Basement',
    9: 'Region|Deku Tree Before Boss',
}
# Tier 3 exact per-check guards for overworld sub-areas / Hideout / DMC / DMT / BotW side rooms.
TIER3_EXACT_GUARDS = {
    # Death Mountain Trail rocks (child, adult & shared):
    'DeathMountainTrail#rocks#12245920151873026789': ('Adult|Region|Death Mountain',),
    'DeathMountainTrail#rocks#14939062091580693841': ('Child|Region|Death Mountain',),
    'DeathMountainTrail#rocks#15028130154350955098': ('Adult|Region|Death Mountain',),
    'DeathMountainTrail#rocks#8950244213799048861': ('Adult|Region|Death Mountain', 'Souls|DMT Megaton Rocks Breakable'),
    'DeathMountainTrail#rocks#5670786033047026238': ('Adult|Region|Death Mountain',),
    'DeathMountainTrail#rocks#11840734680907699074': ('Child|Region|Death Mountain',),
    'DeathMountainTrail#rocks#9449864367576682354': ('Adult|Region|Death Mountain', 'Souls|DMT Megaton Rocks Breakable'),
    'DeathMountainTrail#rocks#3834806024043284116': ('Adult|Region|Death Mountain',),
    'DeathMountainTrail#rocks#14984065111564053892': ('Region|Death Mountain', 'Souls|DMT Big Rocks Breakable'),
    'DeathMountainTrail#rocks#18073597818631342065': ('Child|Region|Death Mountain Summit',),
    'DeathMountainTrail#rocks#13595148908038154752': ('Child|Region|Death Mountain Summit',),
    'DeathMountainTrail#rocks#18346525865052973000': ('Child|Region|Death Mountain',),
    'DeathMountainTrail#rocks#327492638871129940': ('Adult|Region|Death Mountain',),
    'DeathMountainTrail#rocks#399653387701256048': ('Region|Death Mountain', 'Souls|DMT Big Rocks Breakable'),
    'DeathMountainTrail#rocks#9677582272997323629': ('Adult|Region|Death Mountain', 'Souls|DMT Megaton Rocks Breakable'),
    'DeathMountainTrail#rocks#3405298614843554622': ('Region|Death Mountain', 'Souls|DMT Big Rocks Breakable'),
    'DeathMountainTrail#rocks#11138816988756551783': ('Child|Region|Death Mountain',),
    'DeathMountainTrail#rocks#3302088556978088009': ('Child|Region|Death Mountain',),
    'DeathMountainTrail#rocks#13948143684682776614': ('Adult|Region|Death Mountain',),
    'DeathMountainTrail#rocks#2851507096200394201': ('Child|Region|Death Mountain',),
    'DeathMountainTrail#rocks#13787606981173272160': ('Child|Region|Death Mountain Summit',),
    # Death Mountain Crater pot & rocks (adult):
    'DeathMountainCrater#pots#16987791207545600180': ('DMC Near GC Pot 1',),
    'DeathMountainCrater#rocks#5461607116687866226': ('Adult|Region|DMC Central Local',),
    'DeathMountainCrater#rocks#6987338395680713863': ('Adult|Region|DMC Central Local',),
    'DeathMountainCrater#rocks#14216626233574515210': ('Adult|Region|DMC Central Local',),
    'DeathMountainCrater#rocks#2109842002649137583': ('Adult|Region|DMC Upper Local', 'Souls|DMC Big Rocks Breakable'),
    'DeathMountainCrater#rocks#8572656032555563605': ('Adult|Region|DMC Upper Nearby',),
    'DeathMountainCrater#rocks#11298927640547352220': ('Adult|Region|DMC Upper Nearby',),
    'DeathMountainCrater#rocks#12189550029126530073': ('Adult|Region|DMC Upper Nearby',),
    'DeathMountainCrater#rocks#1926142912245196445': ('Adult|Region|DMC Upper Nearby',),
    'DeathMountainCrater#rocks#4256755263998205765': ('Adult|Region|DMC Upper Nearby',),
    'DeathMountainCrater#rocks#9284120517102697436': ('Adult|Region|DMC Upper Nearby',),
    'DeathMountainCrater#rocks#14936226666394533208': ('Adult|Region|DMC Upper Nearby',),
    'DeathMountainCrater#rocks#12149948234252356692': ('Adult|Region|DMC Upper Nearby',),
    'DeathMountainCrater#rocks#8039316352414536735': ('Adult|Region|DMC Upper Grotto',),
    'DeathMountainCrater#rocks#163222268581924143': ('Adult|Region|DMC Upper Grotto',),
    'DeathMountainCrater#rocks#3943721227043271732': ('Adult|Region|DMC Upper Grotto',),
    'DeathMountainCrater#rocks#10254537967204215143': ('Adult|Region|DMC Upper Grotto',),
    'DeathMountainCrater#rocks#10520267131921302353': ('Adult|Region|DMC Upper Grotto',),
    'DeathMountainCrater#rocks#8740412976381850469': ('Adult|Region|DMC Ladder Area Nearby',),
    'DeathMountainCrater#rocks#10291266372915035962': ('Adult|Region|DMC Ladder Area Nearby', 'Souls|DMC Ladder Big Rocks Breakable'),
    # Goron City Darunia's Chamber pots & Boulder Maze rocks:
    'GoronCity#pots#10324626920382966851': ('Region|GC Darunias Chamber',),
    'GoronCity#pots#15844472277169991248': ('Child|Region|GC Darunias Chamber',),
    'GoronCity#pots#5321285816867041493': ('Child|Region|GC Darunias Chamber',),
    'GoronCity#rocks#1632991845137831542': ('Child|GC Maze Right Chest',),
    'GoronCity#rocks#12582170880756375404': ('Adult|GC Maze Right Chest',),
    # Hyrule Field & Lake Hylia pots, bushes, crates & trees:
    'HyruleField#crates#1921578605840057080': ('Souls|HF Northwest Storms Grotto', 'Souls|Can Break Crate'),
    'HyruleField#crates#7249046631724680605': ('Souls|HF Northwest Storms Grotto', 'Souls|Can Break Crate'),
    'HyruleField#crates#4115284299259285529': ('Child|Region|Hyrule Field', 'Souls|Child Can Break Crate'),
    'HyruleField#crates#4706627579492125828': ('Souls|HF Northwest Storms Grotto', 'Souls|Adult Can Break Crate'),
    'HyruleField#crates#14654205574115276454': ('Adult|Region|HF Southeast Grotto', 'Souls|Adult Can Break Crate'),
    'HyruleField#crates#4947448008209653397': ('Adult|Region|Hyrule Field', 'Souls|Adult Can Break Crate'),
    'HyruleField#pots#16400245230574378269': ('Child|Region|Lake Hylia',),
    'HyruleField#pots#8977808724731648233': ('Child|Region|Lake Hylia',),
    'HyruleField#bushes#9816312395494594323': ('Adult|Region|HF Cow Grotto', 'Souls|Adult Can Cut Shrubs'),
    'HyruleField#bushes#2570611913323957485': ('Child|Region|HF Cow Grotto', 'Souls|Child Can Cut Shrubs'),
    'HyruleField#trees#10134077160590695461': ('Region|Lake Hylia',),
    'HyruleField#trees#11761573055595605469': ('Region|Lake Hylia',),
    'HyruleField#trees#12172729864173602555': ('Region|Lake Hylia',),
    'HyruleField#trees#15860179658845916455': ('Region|Lake Hylia',),
    'HyruleField#trees#1896783295569823736': ('Region|Lake Hylia',),
    'HyruleField#trees#2533587784369545866': ('Region|Lake Hylia',),
    'HyruleField#trees#2682599170878566033': ('Region|Lake Hylia',),
    'HyruleField#trees#3506101641471264018': ('Region|Lake Hylia',),
    'HyruleField#trees#4470210118987272753': ('Region|Lake Hylia',),
    'HyruleField#trees#7859894763599850819': ('Region|Lake Hylia',),
    # Market, Zora's River, Zora's Domain & Zora's Fountain:
    'Market#crates#4016405848881617652': ('Child|Market Guard House Child Crate', 'Souls|Child Can Break Crate'),
    'ZoraRiver#pots#12253865241549498327': ('Region|ZR Storms Grotto',),
    'ZoraRiver#pots#13505325356541728049': ('Region|ZR Storms Grotto',),
    'ZoraRiver#pots#5095784848033030406': ('Child|Region|ZR Storms Grotto',),
    'ZoraRiver#pots#8953658065056150046': ('Adult|Region|ZR Storms Grotto',),
    'ZoraDomain#pots#17898665685256629105': ('Adult|ZD King Zora Thawed',),
    'ZoraDomain#pots#11485316373740385896': ('Adult|ZD King Zora Thawed',),
    'ZoraDomain#pots#9958385985924819249': ('Adult|ZD King Zora Thawed',),
    'ZoraFountain#pots#11141668837643914565': ('ZF Hidden Cave Pot 1',),
    # Gerudo Valley, Gerudo Fortress, Haunted Wasteland & Desert Colossus:
    'GerudoValley#rocks#4664881360046400269': ('Adult|Region|GV Fortress Side',),
    'GerudoValley#rocks#10113245881984180973': ('Adult|Region|GV Fortress Side',),
    'GerudoValley#rocks#12925874919748100001': ('Adult|Region|GV Fortress Side',),
    'GerudoValley#rocks#13616202327675692596': ('Adult|Region|GV Fortress Side',),
    'GerudoFortress#crates#11192137055889843513': ('Adult|Region|Gerudo Fortress', 'Souls|Adult Can Break Crate'),
    'GerudoFortress#crates#12014882968213567359': ('Adult|Hideout 2 Torch Jail Crate 1', 'Souls|Adult Can Break Crate'),
    'GerudoFortress#crates#12729353069388613701': ('Adult|Region|Hideout 1 Torch Jail', 'Souls|Adult Can Break Crate'),
    'GerudoFortress#crates#8713486340033920524': ('Adult|Hideout Break Room Crate 1', 'Souls|Adult Can Break Crate'),
    'GerudoFortress#crates#2651615114908793933': ('Adult|Hideout Near Kitchen Crate 2', 'Souls|Adult Can Break Crate'),
    'GerudoFortress#pots#5950791967684866655': ('Adult|Region|Hideout 1 Torch Jail',),
    'GerudoFortress#pots#940439159177345831': ('Adult|Hideout 2 Torch Jail Pot 1',),
    'GerudoFortress#pots#14446042898084265136': ('Adult|Region|Hideout 3 Torches Jail',),
    'GerudoFortress#pots#17564413325240842430': ('Adult|Region|Hideout 3 Torches Jail',),
    'GerudoFortress#pots#10284629266025908616': ('Adult|Region|Hideout 3 Torches Jail', 'Souls|Hideout 3 Cell Open'),
    'GerudoFortress#pots#14149922038181651872': ('Adult|Region|Hideout 1 Torch Jail', 'Souls|Hideout 1 Cell Open'),
    'GerudoFortress#pots#6163979871466990965': ('Adult|Region|Hideout 2 Torches Jail', 'Souls|Hideout 2 Cell Open'),
    'GerudoFortress#pots#2601738864413660498': ('Adult|Region|Hideout 4 Torches Jail', 'Souls|Hideout 4 Cell Open'),
    'GerudoFortress#pots#7637566006997697590': ('Adult|Hideout Break Room Pot 1',),
    'GerudoFortress#pots#16326193461159913374': ('Adult|Hideout Break Room Pot 2',),
    'GerudoFortress#pots#18403153827746969167': ('Adult|Hideout Kitchen Pot 2',),
    'GerudoFortress#pots#2056417943849283718': ('Adult|Hideout Kitchen Pot 1',),
    'HountedWasteland#crates#12727181966767362695': ('Adult|Wasteland Crate Near Colossus', 'Souls|Adult Can Break Crate'),
    'HountedWasteland#crates#17072091790119450948': ('Child|Wasteland Crate Near Colossus', 'Souls|Child Can Break Crate'),
    'DesertColossus#rocks#9203224707045543681': ('Adult|Colossus Freestanding PoH',),
    'DesertColossus#rocks#4108432179731449070': ('Adult|Colossus Freestanding PoH',),
    'DesertColossus#rocks#17813319975073074839': ('Adult|Colossus Freestanding PoH',),
    'DesertColossus#rocks#14514022023330510682': ('Adult|Colossus Freestanding PoH',),
    'DesertColossus#rocks#3068749159060442969': ('Adult|Colossus Freestanding PoH',),
    'DesertColossus#rocks#2046759311695128505': ('Adult|Colossus Freestanding PoH',),
    'DesertColossus#rocks#6141646481426607938': ('Adult|Colossus Freestanding PoH',),
    # Dungeons (Dodongo's Cavern, Bottom of the Well, Ice Cavern, Water Temple, Spirit Temple):
    'DodongoCavern#pots#10636680471375736003': ('Region|Dodongos Cavern Climb',),
    'DodongoCavern#pots#3941834049759865192': ('Region|Dodongos Cavern Climb',),
    'DodongoCavern#pots#10493525405478862270': ('Region|Dodongos Cavern Upper Lizalfos',),
    'DodongoCavern#pots#2045413023280716382': ('Region|Dodongos Cavern Upper Lizalfos',),
    'BottomOfTheWell#pots#9048011454024145970': ('Region|Bottom of the Well Behind Fake Walls',),
    'BottomOfTheWell#pots#13474828754365101442': ('Bottom of the Well Underwater Left Chest',),
    'BottomOfTheWell#pots#8241360954609403613': ('Bottom of the Well Near Entrance Pot 1',),
    'BottomOfTheWell#pots#13514633590582184597': ('Bottom of the Well Near Entrance Pot 2',),
    'BottomOfTheWell#pots#9098987026005330221': ('Bottom of the Well Underwater Pot',),
    'BottomOfTheWell#pots#11422150025867601433': ('Bottom of the Well Underwater Front Chest',),
    'BottomOfTheWell#pots#2443543311722520559': ('Region|Bottom of the Well Behind Locked Doors',),
    'BottomOfTheWell#pots#2092886772595448761': ('Region|Bottom of the Well Behind Locked Doors',),
    'BottomOfTheWell#pots#8604373745978042051': ('Bottom of the Well Underwater Left Chest',),
    'BottomOfTheWell#pots#5918144893760685177': ('Bottom of the Well Underwater Left Chest',),
    'IceCavern#pots#3105481948394149361': ('Ice Cavern Frozen Pot',),
    'IceCavern#pots#15995328541699816119': ('Region|Ice Cavern Map Room',),
    'IceCavern#pots#9643663083142689369': ('Region|Ice Cavern Map Room',),
    'IceCavern#pots#7618173156337128046': ('Region|Ice Cavern Map Room',),
    'IceCavern#pots#17314383705983097019': ('Region|Ice Cavern Behind Ice Walls',),
    'IceCavern#pots#15011057361189787608': ('Region|Ice Cavern Behind Ice Walls',),
    'WaterTemple#pots#116284582719887989': ('Souls|WT Lower Central Pillar Chest',),
    'WaterTemple#pots#5604234566446979847': ('Souls|WT Lower Central Pillar Chest',),
    'WaterTemple#pots#16356631288008319500': ('Souls|WT Lower Central Pillar Chest',),
    'WaterTemple#pots#2730270174636576878': ('Souls|WT Lower Central Pillar Chest',),
    'WaterTemple#pots#1279554567131519582': ('Water Temple Cracked Wall Chest',),
    'WaterTemple#pots#4025608826386451139': ('Water Temple Cracked Wall Chest',),
    'WaterTemple#pots#12534845042709325315': ('Water Temple Cracked Wall Chest',),
    'WaterTemple#pots#3591228656871093720': ('Water Temple Cracked Wall Chest',),
    'SpiritTemple#pots#2307858130780472122': ('Region|Spirit Temple Beyond Anubis Room',),
    'SpiritTemple#pots#679707632344397059': ('Region|Spirit Temple Beyond Anubis Room',),
    'SpiritTemple#pots#7796220661333936673': ('Region|Spirit Temple Beyond Anubis Room',),
}
# Tier 3 exact room-level rules for dungeon Drop__DropTable pots & bushes.
TIER3_DUNGEON_ROOM_RULES = {
    ('BottomOfTheWell', 'pots', 1): 'Region|Bottom of the Well Main Area',
    ('BottomOfTheWell', 'pots', 6): 'Region|Bottom of the Well Behind Locked Doors',
    ('BottomOfTheWell', 'pots', 9): 'Bottom of the Well Basement Pot 1',
    ('DodongoCavern', 'pots', 5): 'Region|Dodongos Cavern Staircase Room',
    ('DodongoCavern', 'pots', 13): 'Region|Dodongos Cavern Far Bridge',
    ('DodongoCavern', 'pots', 14): 'Dodongos Cavern Single Eye Switch Room Pot 1',
    ('DodongoCavern', 'pots', 16): 'Region|Dodongos Cavern Upper Lizalfos',
    ('DodongoCavern', 'pots', 17): 'Region|Dodongos Cavern Upper Lizalfos',
    ('DodongoCavern', 'pots', 19): 'Dodongos Cavern Last Block Pot 1',
    ('FireTemple', 'pots', 6): 'Region|Fire Temple Upper',
    ('FireTemple', 'pots', 10): 'Region|Fire Temple Flame Maze',
    ('FireTemple', 'pots', 16): 'Region|Fire Temple Upper',
    ('FireTemple', 'pots', 21): 'Region|Fire Temple Upper',
    ('ForestTemple', 'pots', 4): 'Forest Temple First Stalfos Chest',
    ('ForestTemple', 'pots', 15): 'Forest Temple Well Chest',
    ('ForestTemple', 'pots', 17): 'Region|Forest Temple Bow Region',
    ('IceCavern', 'pots', 5): 'Region|Ice Cavern Map Room',
    ('IceCavern', 'pots', 9): 'Region|Ice Cavern Behind Ice Walls',
    ('IceCavern', 'pots', 11): 'Ice Cavern Iron Boots Chest',
    ('InsideGanonCastle', 'pots', 1): 'Region|Ganons Castle Tower',
    ('InsideGanonCastle', 'pots', 63): 'Region|Ganons Castle Tower Below Boss',
    ('InsideJabuJabuBelly', 'pots', 13): 'Jabu Jabus Belly Basement 2 Octoroks Pot 1',
    ('ShadowTemple', 'pots', 0): 'Region|Shadow Temple First Beamos',
    ('ShadowTemple', 'pots', 14): 'Region|Shadow Temple Wind Tunnel',
    ('SpiritTemple', 'pots', 22): 'Region|Spirit Temple Beyond Anubis Room',
    ('WaterTemple', 'pots', 2): 'Souls|WT Lower Central Pillar Chest',
    ('WaterTemple', 'pots', 25): 'Water Temple Cracked Wall Chest',
}
# The logic region a tree of each area stands in: rolling into it is all it asks. (The remake's
# Lake Hylia and Lon Lon Ranch trees are in the Hyrule Field maps, reached whenever the field is.)
TREE_REGIONS = {'KokiriForest': 'Kokiri Forest', 'HyruleField': 'Hyrule Field', 'LakeHylia': 'Lake Hylia',
                'Market': 'Market', 'HyruleCastle': 'Hyrule Castle Grounds',
                'KakarikoVillage': 'Kakariko Village'}
# Overworld pots and crates reaching the area does not give (30/11): they keep the whole-area
# rule until they have a room of their own. Song of Storms grottos, Medigoron's room (bombs or
# strength), the castle's courtyard path past the guards, a fortress rooftop, and the
# crumbling castle (only after Ganondorf).
BEYOND_THE_AREA = frozenset((
    'HyruleCastle#pots#17403667611047276834', 'HyruleCastle#pots#14678650210325974267',     # near the ladder
    'HyruleCastle#crates#5862372604076992768', 'HyruleCastle#crates#5507607260679107783',   # store room
    'HyruleCastle#pots#6050451915923533728', 'HyruleCastle#pots#4993011432510724566',       # storms grotto
    'GoronCity#pots#13689358890044195995', 'GoronCity#pots#5019133693822726830',            # Medigoron
    'GerudoFortress#crates#2817669269036620933',                                           # above Link's jail
    'GerudoFortress#pots#12401477347800941236',                                            # storms grotto
    'GanonCastle#pots#13784984248963672668', 'GanonCastle#pots#15046736084248795685',       # crumbling castle
    'GanonCastle#pots#7057323129962538362', 'GanonCastle#pots#1337254747199514230',
    # Tier 3 overworld sub-area/grotto/hideout pots & crates: must use TIER3_EXACT_GUARDS, never generic AREA_REGIONS.
    'HyruleField#crates#1921578605840057080', 'HyruleField#crates#7249046631724680605',
    'GerudoFortress#crates#11192137055889843513', 'GerudoFortress#crates#12014882968213567359',
    'GerudoFortress#crates#12729353069388613701',
    'GerudoFortress#pots#10284629266025908616', 'GerudoFortress#pots#5950791967684866655',
    'GerudoFortress#pots#940439159177345831', 'GerudoFortress#pots#17564413325240842430',
    'GerudoFortress#pots#2056417943849283718', 'GerudoFortress#pots#7637566006997697590',
    'GoronCity#pots#10324626920382966851', 'GoronCity#pots#15844472277169991248',
    'GoronCity#pots#5321285816867041493', 'DeathMountainCrater#pots#16987791207545600180',
    'ZoraFountain#pots#11141668837643914565', 'ZoraFountain#pots#18012345028628492631',
    'ZoraRiver#pots#12253865241549498327', 'ZoraRiver#pots#13505325356541728049')) | frozenset(TIER3_EXACT_GUARDS)
# Of those, the ones the N64 logic has a pot or crate for (30/11): the remake's pot takes that
# location's rule. (One AP pot may stand for the remake's child and adult copies.)
N64_POTS = {
    'GoronCity#pots#13689358890044195995': ('GC Medigoron Pot',),        # bombs, hammer or strength
    'GoronCity#pots#5019133693822726830': ('GC Medigoron Pot',),
    'HyruleCastle#pots#6050451915923533728': ('HC Storms Grotto Pot 1',),  # Song of Storms, then bombs or hammer
    'HyruleCastle#pots#4993011432510724566': ('HC Storms Grotto Pot 2',),
    'GerudoFortress#crates#2817669269036620933': ('GF Above Jail Crate',),  # adult, the hideout's balcony
}
# …or a region with no pot of its own: being there is enough.
N64_POT_REGIONS = {'GerudoFortress#pots#12401477347800941236': 'GF Storms Grotto'}   # adult, Song of Storms
# Pots no logic can promise, filler only: those that exist only while the castle collapses
# (after Ganondorf), and the store room crates on child Link's sneaking route to Zelda: a guard
# shuts the castle gate behind the Ocarina of Time scene (Ryan, 01/12), so a second visit is not
# certain. (The pots near the ladder stay reachable: HC Garden rule.)
AFTER_GANONDORF = frozenset(('GanonCastle#pots#13784984248963672668', 'GanonCastle#pots#15046736084248795685',
                             'GanonCastle#pots#7057323129962538362', 'GanonCastle#pots#1337254747199514230',
                             'HyruleCastle#crates#5862372604076992768', 'HyruleCastle#crates#5507607260679107783'))

# The rest, by the remake's name of the pot (the team sheet's): the N64 pot, chest or region of
# the same room, whose rule the remake's pot takes (30/11). Where unsure of the room, the
# deeper one. First match wins; "Souls|" names a remake event (remake.json).
N64_POT_NAMES = (
    # overworld rooms and grottos
    (r'^GV Storms Grotto Pot', 'Region|GV Storms Grotto'),
    (r'^ZR Storms Grotto Pot', 'Region|ZR Storms Grotto'),
    (r'^HF Near GV Rock Grotto Pot', 'Region|HF Tektite Grotto'),
    (r'^HF Northwest Storms Grotto Crate', 'Souls|HF Northwest Storms Grotto'),
    (r'^HF South East Pond Grotto Crate', 'Region|HF Southeast Grotto'),
    (r'^LLR Grotto Pot', 'Region|LLR Grotto'),
    (r'^ZF Hidden Cave Pot', 'ZF Hidden Cave Pot 1'),
    (r'^DMC Outside GC Pot', 'DMC Near GC Pot 1'),
    (r'^Wasteland Crate', 'Wasteland Crate After Quicksand 1'),
    (r'^HC (Near Ladder Pot|Store Room Crate)', 'Region|HC Garden'),
    (r'^Fortress Jail 1 Pot', 'Hideout 1 Torch Jail Pot 1'),
    (r'^Fortress Jail 2 Pot 1', 'Hideout 2 Torch Jail Pot 1'),
    (r'^Fortress Jail 2 Pot 2', 'Hideout 2 Torch Jail Pot 2'),
    (r'^Fortress Jail 3 Crate', 'Hideout 3 Torch Jail Crate'),
    (r'^Fortress Jail 3 Pot', 'Region|Hideout 3 Torches Jail'),
    (r'^Fortress Jail 4 Pot', 'Hideout 4 Torch Jail Pot 1'),
    (r'^Fortress Kitchen Pot', 'Hideout Kitchen Pot 1'),
    (r'^Fortress Northeastern Hall Crate 1', 'Hideout Near Kitchen Crate 2'),
    (r'^Fortress Northeastern Hall Crate 2', 'Hideout Near Kitchen Crate 3'),
    (r'^Fortress War Room Crate 1', 'Hideout Break Room Crate 1'),
    (r'^Fortress War Room Crate 2', 'Hideout Break Room Crate 2'),
    (r'^Fortress War Room Pot', 'Hideout Break Room Pot 1'),
    # Dodongo's Cavern
    (r'^DC First Eye Switch Room Pot 1', 'Dodongos Cavern Single Eye Switch Room Pot 1'),
    (r'^DC First Eye Switch Room Pot 2', 'Dodongos Cavern Single Eye Switch Room Pot 2'),
    (r'^DC Near Bomb Bag Pot', 'Region|Dodongos Cavern Far Bridge'),
    (r'^DC Near Boss Door Pot 1', 'Dodongos Cavern Last Block Pot 1'),
    (r'^DC Near Boss Door Pot 2', 'Dodongos Cavern Last Block Pot 2'),
    (r'^DC (Near|Outside) Lower Lizalfos Pot', 'Dodongos Cavern Lower Lizalfos Pot 1'),
    (r'^DC Staircase Pot', 'Dodongos Cavern Staircase Pot 1'),
    (r'^DC Torch Room Pot', 'Dodongos Cavern Torch Room Pot 1'),
    (r'^DC Upper Lizalfos Room Pot', 'Region|Dodongos Cavern Upper Lizalfos'),
    # Jabu-Jabu's Belly
    (r'^Jabu After Big Octo Pot', 'Jabu Jabus Belly Above Big Octo Pot 1'),
    (r'^Jabu B1 Southeast Room Pot', 'Jabu Jabus Belly Basement 2 Octoroks Pot 1'),
    (r'^Jabu Boss Room Pot', 'Jabu Jabus Belly Barinade Pot 1'),
    (r'^Jabu Water Switch Room Pot', 'Jabu Jabus Belly Basement Switch Room Pot 1'),
    # Forest Temple
    (r'^FoT Block Puzzle Room Pot', 'Region|Forest Temple Block Push Room'),
    (r'^FoT Blue Poe Pot', 'Forest Temple Blue Poe Room Pot 1'),
    (r'^FoT Lobby Pot', 'Region|Forest Temple Lobby'),
    (r'^FoT Well Pot', 'Forest Temple Well Chest'),
    # Fire Temple
    (r'^FiT Big Lava Room Pot', 'Fire Temple Big Lava Room Pot 1'),
    (r'^FiT Fire Maze Left Pot', 'Fire Temple Flame Maze Left Side Pot 1'),
    (r'^FiT Fire Maze Right Pot', 'Fire Temple Flame Maze Right Side Pot 1'),
    (r'^FiT (East Central Room|Fire Pillar Room) Pot', 'Region|Fire Temple Upper'),
    # Water Temple
    (r'^WT 2F Lobby Cracked Wall Pot', 'Water Temple Cracked Wall Chest'),
    (r'^WT Compass Chest Pot', 'Water Temple Near Compass Pot 1'),
    (r'^WT River Pot', 'Water Temple River Pot 1'),
    # Shadow Temple
    (r'^Shadow (Map Chest|Whispering Walls) Pot', 'Region|Shadow Temple Beginning'),
    (r'^Shadow (After )?Torches Room Pot', 'Region|Shadow Temple First Beamos'),
    (r'^Shadow Falling Spikes Pot 1', 'Shadow Temple Falling Spikes Upper Pot 1'),
    (r'^Shadow Falling Spikes Pot', 'Shadow Temple Falling Spikes Lower Pot 1'),
    (r'^Shadow B3 Large Room Pot', 'Region|Shadow Temple Huge Pit'),
    (r'^Shadow Invisible Blades Pot', 'Shadow Temple Invisible Blades Visible Chest'),
    (r'^Shadow Wind Tunnel Pot', 'Region|Shadow Temple Wind Tunnel'),
    (r'^Shadow After Wind Room Pot', 'Shadow Temple After Wind Pot 1'),
    (r'^Shadow Ferry Room (Dock|1st Scarecrow) Pot', 'Region|Shadow Temple Boat'),
    (r'^Shadow Ferry Room Falling Pillar Pot', 'Region|Shadow Temple Beyond Boat'),
    (r'^Shadow Ferry Room 2nd Scarecrow Pot', 'Region|Shadow Temple Beyond Boat Scarecrow'),
    # Spirit Temple
    (r'^SpT Lobby (Left|Right) Pot 1', 'Spirit Temple Lobby Pot 1'),
    (r'^SpT Lobby (Left|Right) Pot 2', 'Spirit Temple Lobby Pot 2'),
    (r'^SpT Armos Switch Room Pot', 'Region|Spirit Temple Beyond Anubis Room'),
    (r'^SpT Before Child Climb Pot', 'Spirit Temple Before Child Climb Small Wooden Crate 1'),
    (r'^SpT Big Statue Room Pot 1', 'Spirit Temple Central Chamber Flying Pot 1'),
    (r'^SpT Big Statue Room Pot 2', 'Spirit Temple Central Chamber Flying Pot 2'),
    (r'^SpT Child Anubis Pot', 'Spirit Temple Child Anubis Pot'),
    (r'^SpT Moving Wall Pot 1', 'Spirit Temple Adult Climb Flying Pot 1'),
    (r'^SpT Moving Wall Pot 2', 'Spirit Temple Adult Climb Flying Pot 2'),
    # Bottom of the Well
    (r'^Well Near Entrance Pot 1', 'Bottom of the Well Near Entrance Pot 1'),
    (r'^Well Near Entrance Pot 2', 'Bottom of the Well Near Entrance Pot 2'),
    (r'^Well (Basement|Basement Ladder Climb|Above Water Moat) Pot', 'Bottom of the Well Basement Pot 1'),
    (r'^Well (Under ?[Ww]ater)', 'Bottom of the Well Underwater Pot'),
    (r'^Well Center Left Room Pot', 'Bottom of the Well Left Side Pot 1'),
    (r'^Well Center Skulltula Pot', 'Region|Bottom of the Well Behind Locked Doors'),
    (r'^Well Likelike Room Pot', 'Bottom of the Well Like Like Chest'),
    (r'^Well Hall After Deadhand Pot', 'Bottom of the Well Lens of Truth Chest'),
    (r'^Well Coffin Room', 'Bottom of the Well Freestanding Key'),
    (r'^Well Hidden Scrub Pot', 'Region|Bottom of the Well Behind Fake Walls'),
    # Ice Cavern
    (r'^IC First Room Pot', 'Region|Ice Cavern Beginning'),
    (r'^IC Second Hallway Pot', 'Ice Cavern Hall Pot 1'),
    (r'^IC East Room Pot', 'Region|Ice Cavern Map Room'),
    (r'^IC Back Room Pot', 'Ice Cavern Near End Pot 1'),
    # Inside Ganon's Castle
    (r"^Ganon's Castle Light Boulder Room Pot", 'Ganons Castle Light Trial Boulder Pot'),
    (r"^Ganon's Castle Light Fake Wall Pot", 'Ganons Castle Light Trial Pot 1'),
    (r"^Ganon's Castle Shadow Pot", 'Ganons Castle Shadow Trial Pot 1'),
    (r"^Ganon's Castle Water Pot", 'Ganons Castle Water Trial Pot 1'),
)


def n64_pot_member(entry, logic):
    """The N64 logic member of a pot or crate by its remake name (N64_POT_NAMES), or None."""
    if entry['source'] not in ('pots', 'crates'):
        return None
    from oot_rando.game.check_names import entry_label
    label = entry_label(entry) or ''
    for pattern, member in N64_POT_NAMES:
        if re.search(pattern, label):
            if member.startswith('Region|'):
                return member if member[len('Region|'):] in logic.regions else None
            if member.startswith('Souls|'):
                return member
            return member if member in logic.location_region else None
    return None


# The logic region entered first in each overworld area: its pots and crates count once it is
# reached. (Lake Hylia and Lon Lon Ranch are in the Hyrule Field maps, open from the field.)
AREA_REGIONS = dict(TREE_REGIONS, **{
    'LostWood': 'Lost Woods', 'SacredForestMeadow': 'SFM Entryway', 'Graveyard': 'Graveyard',
    'DeathMountainTrail': 'Death Mountain', 'DeathMountainCrater': 'DMC Lower Nearby', 'GoronCity': 'Goron City',
    'ZoraRiver': 'Zora River', 'ZoraDomain': 'Zoras Domain', 'ZoraFountain': 'Zoras Fountain',
    'GerudoValley': 'Gerudo Valley', 'GerudoFortress': 'Gerudo Fortress', 'HountedWasteland': 'Haunted Wasteland',
    'DesertColossus': 'Desert Colossus', 'GanonCastle': 'Ganons Castle Grounds'})
SKIP_FOLDERS = ('DreamWorld', 'SageRoom')

# Shelf actor → AP shop item. Items referenced by the AP logic keep their name;
# the others are remake-only purchases. Bombchu sizes differ from N64: the AP world
# only knows 5/10/20 packs and accepts any of them (helpers.json ``has_bombchus``), so
# each remake pack stands for the nearest AP name here, for the logic only. What a
# shelf really sells is in SHOP_BUNDLES below. These names also build the check
# labels (game/check_names.py, label_overrides.json): do not rename them.
SHOP_ITEMS = {
    'Shop_Bottle_BlueFire': 'Buy Blue Fire', 'Shop_Bottle_Bug': 'Buy Bottle Bug', 'Shop_Bottle_Fish': 'Buy Fish',
    'Shop_Bottle_Fairy': "Buy Fairy's Spirit", 'Shop_Weapon_Shield_Deku': 'Buy Deku Shield',
    'Shop_Weapon_Shield_Hylian': 'Buy Hylian Shield', 'Shop_Armor_Goron': 'Buy Goron Tunic',
    'Shop_Armor_Zora': 'Buy Zora Tunic', 'Shop_DekuStick': 'Buy Deku Stick (1)',
    'Shop_DekuNutBundle_01': 'Buy Deku Nut (5)', 'Shop_DekuNutBundle_02': 'Buy Deku Nut (10)',
    'Shop_BombchuBundle_01': 'Buy Bombchu (10)', 'Shop_BombchuBundle_02': 'Buy Bombchu (20)',
    'Shop_BombchuBundle_03': 'Buy Bombchu (5)', 'Shop_BombchuBundle_04': 'Buy Bombchu (5)',
    'Shop_BombchuBundle_05': 'Buy Bombchu (5)', 'Shop_BombchuBundle_06': 'Buy Bombchu (10)',
    'Shop_BombchuBundle_07': 'Buy Bombchu (20)', 'Shop_BombchuBundle_08': 'Buy Bombchu (20)',
}
# Ammunition shelves of the remake → (ware, amount sold): the pack's PouchContentParam
# ``BundleActorNum`` (Shop_BombchuBundle_03 has none and sells a single Bombchu, for
# 15 rupees like the others' per-unit price). The shops' price boards agree
# (Shop_Board_Bundle_03/05/08/10/15/20/30/50). Checked against the game's packs by
# tests/test_shop_bundles.py when OOT_NUP is set.
SHOP_BUNDLES = {
    'Shop_ArrowBundle_01': ('Arrows', 10), 'Shop_ArrowBundle_02': ('Arrows', 30),
    'Shop_ArrowBundle_03': ('Arrows', 50),
    'Shop_BombBundle_01': ('Bombs', 5), 'Shop_BombBundle_02': ('Bombs', 10),
    'Shop_BombBundle_03': ('Bombs', 20), 'Shop_BombBundle_04': ('Bombs', 30),
    'Shop_BombchuBundle_01': ('Bombchus', 10), 'Shop_BombchuBundle_02': ('Bombchus', 20),
    'Shop_BombchuBundle_03': ('Bombchus', 1), 'Shop_BombchuBundle_04': ('Bombchus', 3),
    'Shop_BombchuBundle_05': ('Bombchus', 5), 'Shop_BombchuBundle_06': ('Bombchus', 8),
    'Shop_BombchuBundle_07': ('Bombchus', 15), 'Shop_BombchuBundle_08': ('Bombchus', 30),
    'Shop_DekuNutBundle_01': ('Deku Nuts', 5), 'Shop_DekuNutBundle_02': ('Deku Nuts', 10),
    'Shop_DekuSeedBundle_01': ('Deku Seeds', 30), 'Shop_DekuSeedBundle_02': ('Deku Seeds', 10),
    'Shop_DekuStickBundle_Medium': ('Deku Sticks', 5),
}


def shop_ware_label(actor):
    """What an ammunition shelf sells, as the player sees it ('Bombchus (30)'), else None."""
    ware = SHOP_BUNDLES.get(actor or '')
    return f'{ware[0]} ({ware[1]})' if ware else None

SHOP_EXCLUDED_PREFIXES = ('Shop_Mask_', 'Shop_Board_', 'Shop_Item_Base', 'Shop_Sword_')
# Shelves of one shop stand within a few metres (8 slots over ~4 m); two shops of
# one map are tens of metres apart (Market: bazaar, potion shop, bombchu shop).
SHOP_RADIUS = 6.0


def shop_groups(entries):
    """{gid: shop key} of shop entries, a key per shop (shelves clustered by position).

    Shops used to be counted per map folder: with "4 items per shop" the Market's
    three shops shared four slots (Discord 16/11: one in the bazaar, none in the
    potion shop)."""
    by_folder = defaultdict(list)
    for gid, entry in sorted(entries.items()):
        if entry['source'] == 'shop':
            x, _, z = entry['variants'][0]['position']
            by_folder[entry['folder']].append((gid, x, z))
    groups = {}
    for folder, shelves in sorted(by_folder.items()):
        clusters = []
        for gid, x, z in shelves:
            near = [c for c in clusters if any((x - cx) ** 2 + (z - cz) ** 2 <= SHOP_RADIUS ** 2 for _, cx, cz in c)]
            merged = [(gid, x, z)] + [shelf for c in near for shelf in c]
            clusters = [c for c in clusters if not any(c is n for n in near)] + [merged]
        for cluster in sorted(clusters, key=lambda c: min(g for g, _, _ in c)):
            key = f'{folder}#{min(g for g, _, _ in cluster)}'
            groups.update({gid: key for gid, _, _ in cluster})
    return groups

# NPC gifts: (AP locations, guard locations, event file stem, ((event, vanilla actor), …)).
# All branches of one gift (e.g. medium/large bag) receive the same item. Guard
# locations only add their access rule (age known in the remake, not in AP).
NPC_GIFTS = (
    (('Market Bombchu Bowling First Prize',), (), 'MiniGame_BombchuBowling',
     (('Event304', 'Item_BombBag_Medium'), ('Event306', 'Item_BombBag_Large'))),
    (('Market Bombchu Bowling Second Prize',), (), 'MiniGame_BombchuBowling', (('Event143', 'Obj_Heart_Piece'),)),
    (('LH Child Fishing',), (), 'MiniGame_Fishing', (('Event573', 'Obj_Heart_Piece'), ('Event821', 'Obj_Heart_Piece'))),
    (('LH Adult Fishing',), (), 'MiniGame_Fishing', (('Event579', 'Item_Scale_Gold'), ('Event822', 'Item_Scale_Gold'))),
    (('ZR Frogs Ocarina Game', 'ZR Frogs in the Rain'), (), 'MiniGame_FrogTenors', (('Event384', 'Obj_Heart_Piece'),)),
    (('Market Shooting Gallery Reward',), (), 'MiniGame_HitTarget',
     (('Event241', 'Item_BulletBag_Medium'), ('Event378', 'Item_BulletBag_Large'))),
    (('Kak Shooting Gallery Reward',), (), 'MiniGame_HitTarget',
     (('Event381', 'Item_Quiver_Medium'), ('Event242', 'Item_Quiver_Large'))),
    (('ZD Diving Minigame',), (), 'MiniGame_Diving', (('Event21', 'Item_Scale_Silver'),)),
    (('GF HBA 1500 Points',), (), 'Minigame_HorsebackArchery',
     (('Event320', 'Item_Quiver_Medium'), ('Event319', 'Item_Quiver_Large'))),
    (('GF HBA 1000 Points',), (), 'Minigame_HorsebackArchery', (('Event322', 'Obj_Heart_Piece'),)),
    (('GC Rolling Goron as Child',), (), 'Npc_Goron_006_Child',
     (('Event58', 'Item_BombBag_Medium'), ('Event92', 'Item_BombBag_Large'))),
    (('Deku Theater Skull Mask',), (), 'LostWood_ScrubForestStageElder_SkullMaskFirst',
     (('Event29', 'Item_StickBag_Medium'), ('Event32', 'Item_StickBag_Large'))),
    (('Deku Theater Mask of Truth',), (), 'LostWood_ScrubForestStageElder_TrueMaskFirst',
     (('Event2', 'Item_NutBag_Medium'), ('Event31', 'Item_NutBag_Large'))),
    (('LW Target in Woods',), (), 'Dm_LostWood_0040',
     (('Event30', 'Item_BulletBag_Medium'), ('Event17', 'Item_BulletBag_Large'))),
    (('LW Skull Kid',), (), 'Npc_SkullKid_Child', (('Event71', 'Obj_Heart_Piece'),)),
    (('LW Ocarina Memory Game',), (), 'Npc_SkullKid_Child_02', (('Event24', 'Obj_Heart_Piece'),)),
    (('Market Lost Dog',), (), 'SubEvent_FindRichard', (('Event16', 'Obj_Heart_Piece'),)),
    # The remake gives this heart piece to the child scientist only.
    (('LH Lab Dive',), ('LH Child Fishing',), 'Npc_Hylia_045_Child', (('Event113', 'Obj_Heart_Piece'),)),
    # Only the adult man on the roof gives the heart piece in the remake.
    (('Kak Man on Roof',), ('Kak Anju as Adult',), 'Npc_Hylia_001_Adult', (('Event4', 'Obj_Heart_Piece'),)),
    (('Graveyard Dampe Gravedigging Tour',), (), 'Npc_Hylia_Dampe_001', (('Event628', 'Obj_Heart_Piece'),)),
    (('GC Rolling Goron as Adult',), (), 'SageOfFire', (('Event18', 'Obj_Armor_Goron'),)),
    (('ZD King Zora Thawed',), (), 'SageOfWater', (('Event242', 'Obj_Armor_Zora'),)),
    (('GC Darunias Joy',), (), 'Dm_Goron_0030', (('Event127', 'Item_Gauntlet_Goron'),)),
    (('Kak Anju as Child',), (), 'Minigame_CatchCucco', (('Event181', 'Item_Bottle'),)),
    # The Poe collector's two rewards (flow read 01/12, patching/big_poes.py): the bottle at the
    # 5th Big Poe (a remake reward: its rule is the remake event of the same name), the gold
    # rupee at the 10th (the AP location; big_poe_count).
    ((), ('Souls|Market Big Poes 1st Reward',), 'Npc_Hylia_048_BottleShop', (('Event329', 'Item_Bottle'),)),
    (('Market 10 Big Poes',), (), 'Npc_Hylia_048_BottleShop', (('Event330', 'Obj_Rupee_Gold'),)),
    # The child Market potion shop's bug tutorial (a remake reward, flow read 05/12): Event171
    # gives the empty bottle the bug is caught in; Event172 later fills that bottle with a
    # Red Potion (a refill, left as it is).
    ((), ('Souls|Market Potion Shop Bottle',), 'Npc_Hylia_020_Shop_Child', (('Event171', 'Item_Bottle'),)),
    (('LLR Talons Chickens',), (), 'Minigame_FindOutCucco', (('Event23', 'Item_Bottle_Milk'),)),
    (('Kak 10 Gold Skulltula Reward',), (), 'GatheringTokenGold', (('Event398', 'Item_Wallet_Medium'),)),
    (('Kak 20 Gold Skulltula Reward',), (), 'GatheringTokenGold', (('Event75', 'Item_AgonyStone'),)),
    (('Kak 30 Gold Skulltula Reward',), (), 'GatheringTokenGold', (('Event194', 'Item_Wallet_Large'),)),
    (('Kak 40 Gold Skulltula Reward',), (), 'GatheringTokenGold', (('Event200', 'Item_BombchuBundle_Large'),)),
    (('Kak 50 Gold Skulltula Reward',), (), 'GatheringTokenGold', (('Event219', 'Obj_Heart_Piece'),)),
    # Trade quests (flow surveys 06/12; they follow Child / Adult Trading, not the NPC gifts:
    # full_randomizer.TRADE_FAMILIES). Malon's egg get (then the castle quest's Step03); Anju's
    # hand-over of the Pocket Egg (then SubEvent_GetSwordBigGoron's StartSubEvent).
    (('HC Malon Egg',), (), 'Goto_HyruleCastle', (('Event35', 'Item_WeirdEgg'),)),
    (('Kak Anju as Adult',), (), 'Npc_Hylia_049_Adult', (('Event264', 'Item_PocketEgg'),)),
    # Adult Trading "Shuffled": each trader's hand-over (remake events in remake.json; the show-item
    # tables start each trade whatever the quest step: pack surveys 06/12). Repeat gives after a
    # spoiled item (the timers are off then) are the same check.
    *(((), ('Souls|' + name,), stem, sites) for name, stem, sites in (
        ('Kak Anju Trade Pocket Cucco', 'Npc_Hylia_049_Adult', (('Event234', 'Item_CojiroCucco'),)),
        ('LW Grog Trade Cojiro', 'Npc_Hylia_017_Adult', (('Event100', 'Item_OddMushroom'), ('Event116', 'Item_OddMushroom'))),
        ('Kak Granny Trade Odd Mushroom', 'Npc_Hylia_053_Adult', (('Event167', 'Item_OddPowder'),)),
        ('LW Fado Trade Odd Potion', 'Npc_Kokiri_Fado_Adult', (('Event123', 'Item_PoacherSaw'),)),
        ('GV Carpenter Trade Poachers Saw', 'Npc_Hylia_012_Adult', (('Event58', 'Item_BrokenSword'),)),
        ('DMT Biggoron Trade Broken Sword', 'Npc_Goron_Biggoron_Adult', (('Event232', 'Item_Prescription'),)),
        ('ZD King Zora Trade Prescription', 'Npc_Zora_KingZora_adult',
         (('Event131', 'Item_EyeballFrog'), ('Event87', 'Item_EyeballFrog'))),
        ('LH Scientist Trade Eyeball Frog', 'Npc_Hylia_045_Adult',
         (('Event26', 'Item_EyeDrop'), ('Event27', 'Item_EyeDrop'), ('Event45', 'Item_EyeDrop'))),
        ('DMT Biggoron Trade Eyedrops', 'Dm_DeathMtTrail_0050', (('Event21', 'Item_ClaimCheck'),)))),
)
# The trades of Adult Trading "Shuffled" (their remake events, above).
TRADE_EVENTS = tuple(guards[0][len('Souls|'):] for ap, guards, _, _ in NPC_GIFTS
                     if not ap and guards and 'Trade' in guards[0])
# Never shuffled, whatever the options (documented exclusions).
EXCLUDED_NPC_LOCATIONS = ('GC Medigoron', 'Wasteland Bombchu Salesman', 'ZR Magic Bean Salesman',
                          'HF Ocarina of Time Item')
# Ruto's Letter: the bottle Link fishes out of Lake Hylia is a placed pickup of the
# child Hyrule Field map (``Obj_Bottle_Letter``, its AP location below). It is a
# story reward (``quest``): the generic get sequence (``Dm_SY_Get``) sets
# ``Get_StoneOfWater_GetRutoLetter`` from the pouch actor's tag, whatever gives the
# letter, and a derived pickup keeps ``Item_Bottle_Letter`` as its pouch actor.
LETTER_ACTOR = 'Obj_Bottle_Letter'
LETTER_LOCATION = 'LH Underwater Item'
# Fire Arrows (``LH Sun``): a placed pickup of the adult Hyrule Field map, on the
# Lake Hylia island (``Obj_Arrow_Fire`` named ``Item``, its own saved Bool64bitKey).
# Shooting the sun plays ``Dm_LakeHrl_0030``, which binds that actor by name
# (``Obj_Arrow_Fire[Item]``): a shuffled item gets the cutscene retargeted
# (patching/fire_arrows.py). Picking up Fire Arrows anywhere only completes the
# remake's side quest (``SubEvent_GetFireArrow/GetFireArrow``: challenge + Navi).
FIRE_ARROW_ACTOR = 'Obj_Arrow_Fire'
FIRE_ARROW_LOCATION = 'LH Sun'
# Cutscene rewards: (source, AP locations, guards, ((event file stem, event, vanilla actor), ...)).
# Every site of one reward gets the same item: the visible "get" box and, when
# the cutscene adds the item silently first (ocarinas), that pouch addition too.
EVENT_GIFTS = (
    ('master_sword', ('ToT Master Sword',), (),
     (('DoorOfTime', 'Event115', 'Weapon_Sword_Master'),)),
    ('gerudo_card', ('Hideout Gerudo Membership Card',), (),
     (('Dm_Gerudo_0025', 'Event294', 'Item_Token_Gerudo'),)),
    # Dungeon rewards, given after the boss (Deku Tree, Darunia, Ruto, sages, Rauru).
    ('boss', ('Queen Gohma',), (), (('Dm_Kokiri_0130', 'Event22', 'Item_Stone_Forest'),)),
    ('boss', ('King Dodongo',), (), (('Dm_DeathMtTrail_0025', 'Event26', 'Item_Stone_Fire'),)),
    ('boss', ('Barinade',), (), (('Dm_InsideJabu_Jabu_0030', 'Event181', 'Item_Stone_Water'),
                                 ('Dm_ZoraFountain_0030', 'Event3', 'Item_Stone_Water'))),
    ('boss', ('Phantom Ganon',), (), (('Dm_Awake_Forest_Get', 'Event13', 'Item_Medal_Forest'),)),
    ('boss', ('Volvagia',), (), (('Dm_Awake_Fire_Get', 'Event13', 'Item_Medal_Fire'),)),
    ('boss', ('Morpha',), (), (('Dm_Awake_Water_Get', 'Event13', 'Item_Medal_Water'),)),
    ('boss', ('Bongo Bongo',), (), (('Dm_Awake_Shadow_Get', 'Event3', 'Item_Medal_Shadow'),)),
    ('boss', ('Twinrova',), (), (('Dm_Awake_Spirit_Get', 'Event14', 'Item_Medal_Spirit'),)),
    ('boss', ('Links Pocket',), (), (('Dm_SageRoom_0005', 'Event48', 'Item_Medal_Light'),)),
    # Great fairies. The remake swaps two fountains of the original game: the
    # Death Mountain Trail fairy gives Din's Fire and the Hyrule Castle one the
    # magic meter (map icons: DeathMountainTrail → HavePlayedEvent.Dm_FairyFountain_Din,
    # HyruleCastle → HavePlayedEvent.Dm_FairyFountain_Power).
    ('fairy', ('DMT Great Fairy Reward',), (), (('Dm_FairyFountain_Din', 'Event212', 'Item_DinFire'),)),
    ('fairy', ('ZF Great Fairy Reward',), (), (('Dm_FairyFountain_Frore', 'Event174', 'Item_FaroreWind'),)),
    ('fairy', ('Colossus Great Fairy Reward',), (), (('Dm_FairyFountain_Nayru', 'Event163', 'Item_NayruLove'),)),
    ('fairy', ('HC Great Fairy Reward',), (), (('Dm_FairyFountain_Power', 'Event141', 'Item_FairyBless_MP'),)),
    ('fairy', ('DMC Great Fairy Reward',), (), (('Dm_FairyFountain_Wisdom', 'Event144', 'Item_FairyBless_MPDouble'),)),
    ('fairy', ('OGC Great Fairy Reward',), (), (('Dm_FairyFountain_Courage', 'Event144',
                                                 'Item_FairyBless_DefenseDouble'),)),
    # Story rewards.
    ('quest', ('LW Gift from Saria',), (), (('Dm_Kokiri_0155', 'Event68', 'Item_Ocarina_Fairy'),
                                            ('Dm_Kokiri_0155', 'Event77', 'Item_Ocarina_Fairy'))),
    ('quest', ('HF Ocarina of Time Item',), (), (('Dm_MelodyGet_Time', 'Event70', 'Item_Ocarina_Time'),
                                                 ('Dm_MelodyGet_Time', 'Event229', 'Item_Ocarina_Time'))),
    ('quest', ('HC Zeldas Letter',), (), (('Dm_HrlCastle_0050', 'Event59', 'Item_ZeldaLetter'),)),
    ('quest', ('ToT Light Arrows Cutscene',), (), (('Dm_TimeTemple_0130', 'Event85', 'Item_Arrow_Light'),)),
    ('quest', ('DMT Biggoron',), (), (('Npc_Goron_Biggoron_Adult', 'Event123', 'Item_Sword_Biggoron'),)),
)
# Song locations: the silent add of each song cutscene (see patching/song_adapter.py).
from oot_rando.catalog.songs import song_gifts as _song_gifts  # noqa: E402
EVENT_GIFTS = EVENT_GIFTS + _song_gifts()
# One-time business scrubs (``Enemy_Scrub_Business_Common``): the item sold is the
# ``ActorName`` of each ``SimpleShopSub_Scrub_Business_OneTime`` call (one per
# branch: e.g. medium or large bag depending on the pouch), the price its
# ``Price``. Each scrub has its own saved flag, set when the purchase succeeds
# (then the scrub leaves). Scrubs selling refills (3 choices, repeatable) and
# those of the dream world (boss rush) are not checks.
# (AP location, flow stem, ((event, vanilla actor, vanilla price), …), native saved flag)
SCRUB_GIFTS = (
    ('LW Deku Scrub Near Bridge', 'Enemy_Scrub_Business_Common',
     (('Event322', 'Item_StickBag_Medium', 40), ('Event317', 'Item_StickBag_Large', 40),
      ('Event555', 'Item_StickBag_Medium', 40)), 'LostWood_Enemy_Scrub_Business_DekuStickPouch_01'),
    ('LW Deku Scrub Grotto Front', 'Enemy_Scrub_Business_Common',
     (('Event326', 'Item_NutBag_Medium', 40), ('Event318', 'Item_NutBag_Large', 40)),
     'Lostwood_Enemy_Scrub_Business_DekuNutsPouch_01'),
    # Hidden scrub of Hyrule Field (``Secret`` talk).
    ('HF Deku Scrub Grotto', 'Enemy_Scrub_Business_Common', (('Event645', 'Obj_Heart_Piece', 100),),
     'HyruleField_Enemy_Scrub_Business_HeartPiece_01'),
    # The remake's crater scrub (child map only) sells a heart piece, not bombs.
    ('DMC Deku Scrub', 'Enemy_Scrub_Business_Common', (('Event293', 'Obj_Heart_Piece', 100),),
     'DeathMountain_Enemy_Scrub_Business_HeartPiece_01'),
)
SCRUB_LOW_PRICE = 10
# Remake starting wallet: 200 rupees (Pouch_Wallet_Small ExpansionMaxNumActor
# MaxNum 200; then 500 and 1000), not the original game's 99 (issue #17).
CHILD_WALLET = 200
# Highest 'random' scrub price: kept at 99 so existing seeds replay identically.
SCRUB_RANDOM_MAX = 99
EVENT_SOURCES = ('npc', 'boss', 'fairy', 'quest', 'scrub', 'song', 'master_sword', 'gerudo_card')
# Boss heart container of each dungeon map (one placed Obj_Heart_Container each).
BOSS_HEARTS = {
    'InsideTheDekuTree': 'Deku Tree Queen Gohma Heart', 'DodongoCavern': 'Dodongos Cavern King Dodongo Heart',
    'InsideJabuJabuBelly': 'Jabu Jabus Belly Barinade Heart', 'ForestTemple': 'Forest Temple Phantom Ganon Heart',
    'FireTemple': 'Fire Temple Volvagia Heart', 'WaterTemple': 'Water Temple Morpha Heart',
    'ShadowTemple': 'Shadow Temple Bongo Bongo Heart', 'SpiritTemple': 'Spirit Temple Twinrova Heart',
}


def event_paths(members, stem):
    """Base and ``.110`` update variants of an event flow."""
    return [path for path in (f'Event/EventFlow/{stem}.bfevfl.zs', f'Event/EventFlow/{stem}.110.bfevfl.zs')
            if path in members]


def _entry(source, form, gid, folder, before, vanilla, ident=''):
    return {'id': gid, 'source': source, 'form': form, 'folder': folder, 'hash': ident, 'actor': before,
            'before': before, 'vanilla': vanilla, 'variants': [], 'event': None,
            'dungeon': FOLDER_DUNGEON.get(folder), 'kind': 'junk', 'ap': [], 'guards': [], 'reason': None}


BURNT_BANC = 'Adult_Alternative_'
BURNT_MERGE_RADIUS = 0.5  # observed offsets between the two bancs: at most 0.15


def merge_burnt_kakariko(entries):
    """Merge each adult Kakariko source with its copy of the burnt banc.

    The village has two adult bancs (before / after the fire) whose actors carry
    different hashes at the same place: pots, beehives, the central tree. One
    reward across both bancs prevents losing a check to that irreversible
    transition (and a duplicate one). The repeatable adapter keys its shared
    collection flag by gid. Pairing is one-to-one by source and position."""
    normal, burnt = [], []
    for gid, entry in sorted(entries.items()):
        if entry['folder'] != 'KakarikoVillage' or entry['source'] == 'shop' or len(entry['variants']) != 1:
            continue
        resource = entry['variants'][0]['resource']
        if '_Adult_' in resource:
            (burnt if BURNT_BANC in resource else normal).append(gid)
    pairs = sorted((math.dist(entries[n]['variants'][0]['position'], entries[b]['variants'][0]['position']), n, b)
                   for n in normal for b in burnt
                   if entries[n]['source'] == entries[b]['source']
                   and entries[n]['variants'][0]['resource'].endswith(
                       entries[b]['variants'][0]['resource'].split(BURNT_BANC)[-1]))
    done = set()
    for distance, n, b in pairs:
        if distance > BURNT_MERGE_RADIUS:
            break
        if n in done or b in done:
            continue
        done |= {n, b}
        original, replacement = entries[n], entries[b]
        if replacement['reason'] is not None:
            original['reason'] = replacement['reason']
        if original['before'] != replacement['before']:
            original['reason'] = 'variant_mismatch'
        original['variants'].extend(entries.pop(b)['variants'])
    return entries


def scan_map_sources(maps, instance_param=None, world_respawn=None):
    """Entries of map-based sources. ``maps`` maps resource → {'root': …}.

    ``instance_param(actor, field)`` tells whether a field is an instance
    parameter of the actor pack; ``world_respawn(actor)`` whether a placed
    pickup respawns. Both default to the conservative answer (refuse).
    """
    instance_param = instance_param or (lambda actor, field: False)
    world_respawn = world_respawn or (lambda actor: True)
    entries = {}

    def add(source, form, gid, folder, before, vanilla, variant, ident):
        variant.setdefault('position', position)
        entry = entries.get(gid)
        if entry is None:
            entry = entries[gid] = _entry(source, form, gid, folder, before, vanilla, ident)
        elif entry['before'] != before:
            entry['reason'] = 'variant_mismatch'
        entry['variants'].append(variant)

    # Pre-scan SupplyItemResetSystemActor links so Tier 3 permanently skips refill/reset duplicates.
    reset_targets = set()
    for path, mdata in maps.items():
        for a in mdata['root'].get('Actors', []):
            if a.get('Gyaml') == 'SupplyItemResetSystemActor':
                for lnk in a.get('Links', []):
                    if lnk.get('Dst') is not None:
                        reset_targets.add((path, lnk['Dst']))
            for lnk in a.get('Links', []):
                if 'SupplyItemReset' in str(lnk.get('Name', '')):
                    reset_targets.add((path, a.get('Hash')))

    for path in sorted(maps):
        folder = path.split('/')[1]
        if folder in SKIP_FOLDERS:
            continue
        for index, actor in enumerate(maps[path]['root'].get('Actors', [])):
            if inaccessible_child_actor(path, actor):
                continue
            name = actor.get('Gyaml', '')
            ident = actor.get('Hash')
            if type(ident) is not int:
                continue
            dynamic = actor.get('Dynamic') if isinstance(actor.get('Dynamic'), dict) else {}
            ident = str(ident)
            position = actor.get('Translate')
            if name.startswith('Animal_Cow'):
                spec = _match_cow_spot(folder, position)
                if spec is None:
                    continue
                cow_name, _, _, _, ap_loc, cow_guards = spec
                gid = f'cow#{cow_name}'
                add('cow', 'event', gid, folder, 'Item_Bottle_Milk', 'Rupees (5)',
                    {'resource': path, 'index': index, 'field': 'Gyaml', 'before': name}, ident)
                if ap_loc:
                    entries[gid].update(kind='exact', ap=[ap_loc], guards=list(cow_guards))
                else:
                    entries[gid].update(kind='group', ap=[], guards=list(cow_guards))
                continue
            if name == 'Enemy_Skulltula_Gold':
                before = dynamic.get('Drop__DropActor')
                add('skulltula', 'world', f'{folder}#gs#{ident}', folder, 'Obj_Token_Gold', 'Gold Skulltula Token',
                    {'resource': path, 'index': index, 'field': 'Drop__DropActor', 'before': before}, ident)
                if before is not None:
                    entries[f'{folder}#gs#{ident}']['reason'] = 'existing_drop'
            elif name == LETTER_ACTOR:
                gid = f'{folder}#letter#{ident}'
                add('quest', 'world', gid, folder, name, 'Rutos Letter',
                    {'resource': path, 'index': index, 'field': 'Gyaml', 'before': name}, ident)
                entries[gid].update(kind='exact', ap=[LETTER_LOCATION])
                if 'Presence' in actor:
                    entries[gid]['reason'] = 'conditional_presence'
            elif name == FIRE_ARROW_ACTOR:
                gid = f'{folder}#firearrow#{ident}'
                add('quest', 'world', gid, folder, name, 'Fire Arrows',
                    {'resource': path, 'index': index, 'field': 'Gyaml', 'before': name}, ident)
                entries[gid].update(kind='exact', ap=[FIRE_ARROW_LOCATION])
                if 'Presence' in actor:
                    entries[gid]['reason'] = 'conditional_presence'
            elif name == 'Obj_Heart_Container':
                gid = f'{folder}#heart#{ident}'
                add('bossheart', 'world', gid, folder, name, 'Heart Container',
                    {'resource': path, 'index': index, 'field': 'Gyaml', 'before': name}, ident)
                if 'Presence' in actor:
                    entries[gid]['reason'] = 'conditional_presence'
            elif name in ('Obj_Heart_Piece', 'Obj_GerudoValley_Heart_Piece') \
                    or (name in FREESTANDING_JUNK and not world_respawn(name)):
                gid = f'{folder}#free#{ident}'
                presence = actor.get('Presence')
                scrub_drop = (
                    folder == 'InsideTheDekuTree'
                    and isinstance(presence, dict)
                    and presence.get('FlagName') in TIER3_SCRUB_DROP_PRESENCE
                    and not presence.get('IsNegation')
                )
                variant = {'resource': path, 'index': index, 'field': 'Gyaml', 'before': name}
                if scrub_drop:
                    variant['room'] = dynamic.get('DefaultDungeonRoomIndex')
                    variant['scrub_drop'] = True
                add('freestanding', 'world', gid, folder, name, actor_item(WORLD_CANONICAL.get(name, name), folder),
                    variant, ident)
                if 'Presence' in actor and not scrub_drop:
                    entries[gid]['reason'] = 'conditional_presence'
            elif name.startswith('Shop_') and not name.startswith(SHOP_EXCLUDED_PREFIXES):
                slot = dynamic.get('ShopItemIndex', 0)
                gid = f'{folder}#shop#{name}#{slot}'
                add('shop', 'shop', gid, folder, name, SHOP_ITEMS.get(name, 'Remake: ' + name),
                    {'resource': path, 'index': index, 'field': 'Gyaml', 'before': name}, ident)
            else:
                category = candidate_category(actor)
                drop = dynamic.get('Drop__DropActor')
                dt = dynamic.get('Drop__DropTable')
                dtw = dynamic.get('Drop__DropTableOverWrite')
                if category == 'signs' and 'Presence' not in actor \
                        and 'Respawn' not in name and '_Dream' not in name:
                    # Cuttable wooden post signs: separate Child/Adult checks (distinct Hash IDs).
                    # Drop is wired via CuttableSignboard.root.ainb OneShotDropDrop + DropTable.
                    gid = f'{folder}#signs#{ident}'
                    add('signs', 'world', gid, folder, None, EMPTY_VANILLA,
                        {'resource': path, 'index': index, 'field': 'Drop__DropActor', 'before': None,
                         'room': dynamic.get('DefaultDungeonRoomIndex')}, ident)
                    continue
                if category in EMPTY_SOURCES and not any(k.startswith('Drop__') for k in dynamic) \
                        and 'Respawn' not in name and '_Dream' not in name and 'Presence' not in actor \
                        and instance_param(name, 'Drop__DropActor'):
                    # Empty object whose pack exposes Drop__DropActor per instance:
                    # the field is added (like gold skulltulas), filler by default.
                    gid = f'{folder}#{category}#{ident}'
                    add(category, 'world', gid, folder, None, EMPTY_VANILLA,
                        {'resource': path, 'index': index, 'field': 'Drop__DropActor', 'before': None,
                         'room': dynamic.get('DefaultDungeonRoomIndex')}, ident)
                    continue
                if category in TIER3_DROP_TABLE_SOURCES and dt \
                        and (dt != 'None' or category in ('pots', 'crates')) and not dtw \
                        and drop in (None, *ENV_DROPS) \
                        and ((path, int(ident)) not in reset_targets
                             or (dt == 'None' and category in ('pots', 'crates'))) \
                        and 'Respawn' not in name and '_Dream' not in name and 'Presence' not in actor \
                        and not any(k in dynamic for k in ('Drop__CheckActor', 'Drop__DropActor_Substitute', 'GetEventName')) \
                        and instance_param(name, 'Drop__DropActor') and instance_param(name, 'Drop__DropTable'):
                    # Tier 3.1: non-reset Drop__DropTable actor (clear Drop__DropTable='' + write Drop__DropActor).
                    gid = f'{folder}#{category}#{ident}'
                    vanilla_item = actor_item(WORLD_CANONICAL[drop], folder) if drop in ENV_DROPS else EMPTY_VANILLA
                    add(category, 'world', gid, folder, drop, vanilla_item,
                        {'resource': path, 'index': index, 'field': 'Drop__DropActor', 'before': drop,
                         'drop_table': dt, 'room': dynamic.get('DefaultDungeonRoomIndex')}, ident)
                    continue
                if category not in ENVIRONMENT or drop not in ENV_DROPS:
                    continue
                gid = f'{folder}#{category}#{ident}'
                add(category, 'world', gid, folder, drop, actor_item(WORLD_CANONICAL[drop], folder),
                    {'resource': path, 'index': index, 'field': 'Drop__DropActor', 'before': drop,
                     'room': dynamic.get('DefaultDungeonRoomIndex')}, ident)
                if 'Respawn' in name or any(dynamic.get(k) for k in ('Drop__DropTable', 'Drop__DropTableOverWrite')):
                    entries[gid]['reason'] = 'drop_table_or_respawn_variant'
                elif any(k in dynamic for k in ('Drop__CheckActor', 'Drop__DropActor_Substitute', 'GetEventName')):
                    entries[gid]['reason'] = 'special_drop_behavior'
                elif not instance_param(name, 'Drop__DropActor'):
                    entries[gid]['reason'] = 'instance_parameter_not_proven'
    merge_burnt_kakariko(entries)
    for entry in entries.values():
        if entry['reason'] is None and len({v['resource'] for v in entry['variants']}) != len(entry['variants']) \
                and entry['source'] != 'shop':
            entry['reason'] = 'ambiguous_hash'
    return entries


def scan_npc_sources(members, read_event):
    """Entries of NPC gifts and cutscene rewards. ``read_event(path)`` returns a parsed ``evfl.EventFlow``."""
    gifts = [('npc', ap, guards, tuple((stem, event, actor) for event, actor in sites))
             for ap, guards, stem, sites in NPC_GIFTS] + list(EVENT_GIFTS)
    gifts += [('scrub', (ap,), (), tuple((stem, event, actor) for event, actor, _ in sites))
              for ap, stem, sites, _ in SCRUB_GIFTS]
    entries = scan_event_sources(members, read_event, gifts)
    for ap, stem, sites, flag in SCRUB_GIFTS:
        entry = entries['scrub#' + ap]
        entry['native_flag'] = flag
        prices = {event: price for event, _, price in sites}
        entry['price'] = max(prices.values())
        for variant in list(entry['variants']):
            events = {e.name: e for e in read_event(variant['resource']).flowchart.events}
            event = events[variant['event']]
            if event.data.params.data.get('Price') != prices[variant['event']]:
                entry.update(kind='junk', ap=[], reason='event_param_mismatch')
                continue
            variant['price'] = prices[variant['event']]
    return entries


def scrub_price(option, rng_key, entry):
    """Price of a shuffled scrub for the ``shuffle_scrubs`` option value."""
    if option == 'low':
        return SCRUB_LOW_PRICE
    if option == 'random':
        import hashlib
        digest = hashlib.sha256((rng_key + '\0scrub-price\0' + entry['id']).encode('utf-8')).digest()
        return SCRUB_LOW_PRICE + int.from_bytes(digest[:8], 'big') % (SCRUB_RANDOM_MAX - SCRUB_LOW_PRICE + 1)
    return entry['price']


def scan_event_sources(members, read_event, gifts):
    from evfl.event import ActionEvent, SubFlowEvent
    entries, flows = {}, {}

    def flow_of(path):
        if path not in flows:
            flows[path] = read_event(path)
        return flows[path]

    for source, ap, guards, sites in gifts:
        own = ap[0] if ap else guards[0].split('|', 1)[-1]     # a remake reward: named by its event
        gid = ('npc#' if source == 'npc' else source + '#') + own
        first = sites[0][2]
        entry = _entry(source, 'event', gid, 'Npc', first, actor_item(first, ''))
        entry.update(kind='exact' if len(ap) == 1 else 'group', ap=list(ap), guards=list(guards),
                     actors=sorted({actor for _, _, actor in sites}))
        for stem, name, before in sites:
            paths = event_paths(members, stem)
            if not paths:
                entry.update(kind='junk', ap=[], reason='event_missing')
            for path in paths:
                events = {event.name: event for event in flow_of(path).flowchart.events}
                event = events.get(name)
                params = getattr(event.data, 'params', None) if event else None
                keys = [k for k in GIVE_PARAMS if params is not None and params.data.get(k) == before]
                if not isinstance(getattr(event, 'data', None), (ActionEvent, SubFlowEvent)) or len(keys) != 1:
                    # The .110 update may drop an event: only the base file is mandatory.
                    if path.endswith('.110.bfevfl.zs') and event is None:
                        continue
                    entry.update(kind='junk', ap=[], reason='event_param_mismatch')
                    continue
                entry['variants'].append({'resource': path, 'event': name, 'param': keys[0], 'before': before})
        entries[gid] = entry
    return entries


# Kokiri Forest spots, from remake coordinates (x, y, z). Objects in the village
# are reachable from the start; their AP "anchor" proves it (the planner adds the
# age of the maps holding them, see ``full_randomizer.prepare``).
# Mido stands at x = 26 on the path to the Deku Tree (x = 103); the storms
# grotto lies underground around (-60, 104, -63); the bean platform rupees
# circle (21.5, 117, -14) and only exist in the adult map.
KF_SPOT_SOURCES = ('pots', 'freestanding', 'rocks', 'bushes', 'crates')
KF_MIDO_GATE_X = 26.0
KF_GROTTO = ((-60.0, 104.0, -63.0), 16.0)
KF_BEAN_PLATFORM = ((21.5, 117.0, -14.0), 4.0)
KF_ANCHOR_VILLAGE = ('KF Links House Pot',)
KF_ANCHOR_BEAN = ('KF Bean Platform Red Rupee',)


def _near(position, sphere):
    (cx, cy, cz), radius = sphere
    x, y, z = position
    return (x - cx) ** 2 + (y - cy) ** 2 + (z - cz) ** 2 <= radius ** 2


# Rooms of the remake's maps that the AP world has as regions of their own, by position
# (x, y, z, radius): every pot of the room is a pot of that region. The Market guard house
# (the adult's Poe hut) stands around (12, 103, 58) in Market_Child and Market_Adult (30/11).
ROOM_REGIONS = (('Market', ('pots', 'crates'), ((12.0, 103.0, 58.0), 8.0), 'Market Guard House'),)


def room_region(entry):
    """The AP region of a room whose objects ``entry`` belongs to (ROOM_REGIONS), or None."""
    positions = [v.get('position') for v in entry['variants']]
    if not positions or any(not isinstance(p, (list, tuple)) or len(p) != 3 for p in positions):
        return None
    for folder, sources, sphere, region in ROOM_REGIONS:
        if entry['folder'] == folder and entry['source'] in sources and all(_near(p, sphere) for p in positions):
            return region
    return None


def kokiri_spot(entry):
    """AP anchors proving access to a Kokiri Forest object, or None (unknown spot)."""
    if entry['folder'] != 'KokiriForest' or entry['source'] not in KF_SPOT_SOURCES:
        return None
    positions = [v.get('position') for v in entry['variants']]
    if not positions or any(not isinstance(p, (list, tuple)) or len(p) != 3 for p in positions):
        return None
    ages = {map_age(v['resource']) for v in entry['variants']}
    if None in ages:
        return None
    if all(_near(p, KF_BEAN_PLATFORM) for p in positions):
        return KF_ANCHOR_BEAN if ages == {'adult'} else None
    if any(_near(p, KF_GROTTO) or p[0] >= KF_MIDO_GATE_X for p in positions):
        return None
    return KF_ANCHOR_VILLAGE


# Physically identified sources must keep their own mechanism instead of the
# conjunction of every AP check of their type in the area. The cemetery wall
# drop is adult-only; the soil Skulltula is a separate child check.
# Remake-only rupees and hearts lying in the open: in logic once their logic region is reached
# (Ryan, 01/12: the Zora River rupees lie along the river, past the boulders). Label pattern ->
# region.
FREESTANDING_REGIONS = (
    (r'^ZR Rupee \d+$', 'Zora River'),
)

# Checks the whole-area rule left "logic unknown" (Ryan, 01/12: clear them all), by label.
# The original randomizer's own locations where it has them (its freestanding rupees and
# hearts): label pattern -> AP locations (the check is one of them; \1 is the label's number).
LABEL_LOCATIONS = (
    (r'^Dampe Race Rupee (\d)$', (r'Graveyard Dampe Race Rupee \1',)),
    (r'^KF Sarias Heart \d$', tuple(f'KF Sarias House Recovery Heart {i}' for i in range(1, 5))),
    (r'^KF Bean Platform Rupee \d$', tuple(f'KF Bean Platform Green Rupee {i}' for i in range(1, 7))
     + ('KF Bean Platform Red Rupee',)),
    (r'^KF Shop Rupee$', ('KF Shop Blue Rupee',)),
    (r'^KF Rupee Behind Crawlspace \d$', ('KF Boulder Maze Blue Rupee 1', 'KF Boulder Maze Blue Rupee 2')),
    (r'^KF Fado Bridge Rupee$', ('KF End of Bridge Blue Rupee',)),
    (r'^DMC Lower Scarecrow Rupee \d$', tuple(f'DMC Adult Green Rupee {i}' for i in range(1, 7))
     + ('DMC Adult Red Rupee',)),
    # The remake calls it the storms grotto; its six rupees are the cow grotto's of the N64.
    (r'^DMT Storms Grotto Rupee \d$', tuple(f'DMT Cow Grotto Green Rupee {i}' for i in range(1, 7))),
    (r'^ZF Underwater Rupee \d+$', tuple(f'ZF Bottom Green Rupee {i}' for i in range(1, 19))),
    (r'^LH Lab Rupee \d$', tuple(f'LH Lab Dive Red Rupee {i}' for i in range(1, 4))),
    (r'^LH Lab Roof PoH$', ('LH Freestanding PoH',)),
    (r'^LLR Tower Crawlspace PoH$', ('LLR Freestanding PoH',)),
)

# The others: label pattern -> (logic region reached, remake event also needed or None). The
# events (remake.json) hold the item each needs: bombs or the hammer for big rocks, the hammer
# for megaton rocks, the scarecrow, diving… Regions marked "guess" were chosen from the map.
LABEL_RULES = (
    (r'^KF Central Pond Rupee \d$', 'Kokiri Forest', None),
    (r"^KF Mido's Rock Circle", 'Kokiri Forest', None),
    (r'^KF Small Rock ', 'Kokiri Forest', None),
    (r'^KF Near (Know It All|Know it All|Twins) .*Pot \d$', 'Kokiri Forest', None),
    (r'^KF Underwater Rupee by Shop$', 'Kokiri Forest', 'KF Underwater Rupee Reach'),
    # The N64's roof hearts and lake rupees are a child's: the remake's copies are on the adult map.
    (r'^KF Sarias Roof Heart \d$', 'Kokiri Forest', None),
    (r'^LH Outside Water Temple Rupee \d$', 'Lake Hylia', 'LH Underwater Rupees Reach'),
    (r'^HF East Pond Rupee \d$', 'Hyrule Field', None),
    (r'^HF East Pond Grotto Rupee \d$', 'HF Southeast Grotto', None),          # guess
    (r'^HF Bush Near ', 'Hyrule Field', 'HF Bushes Cuttable'),
    (r'^HF Big Rock Near GV \d$', 'Hyrule Field', 'HF Big Rocks Breakable'),
    (r'^LH Outside ZD Rupee \d$', 'Lake Hylia', 'LH Outside ZD Rupees Reach'),
    (r'^LH Scarecrow by Warp Pad Rupee$', 'Lake Hylia', 'LH Scarecrow Rupee Reach'),
    (r'^DMC Lower Rupee \d$', 'DMC Lower Local', None),
    (r'^DMC Big Rock ', 'DMC Upper Local', 'DMC Big Rocks Breakable'),
    (r'^DMC Megaton Rock ', 'DMC Lower Nearby', 'DMC Megaton Rocks Breakable'),
    (r'^DMT Path to DMC Big Rock \d$', 'Death Mountain Summit', 'DMT Summit Big Rocks Breakable'),
    (r'^DMT .*Megaton Rock', 'Death Mountain', 'DMT Megaton Rocks Breakable'),
    (r'^GC (Boulder Maze|Outside Maze) Big Rock \d$', 'Goron City', 'GC Big Rocks Breakable'),
    (r'^GC Boulder Maze Megaton Rock \d$', 'Goron City', 'GC Megaton Rocks Breakable'),
    (r'^GV Big Rock Before Big Bridge$', 'Gerudo Valley', 'GV Big Rock Breakable'),
    (r'^GV Megaton Rock \d$', 'GV Fortress Side', 'GV Megaton Rocks Breakable'),
    (r'^LW Big Rock Near SFM Entrance$', 'LW Beyond Mido', 'LW Big Rock Breakable'),
    (r'^ZR Big Rock Entrance \d$', 'ZR Front', 'ZR Big Rocks Breakable'),
    (r'^ZD Grotto Rupee \d$', 'ZD Storms Grotto', None),
    (r'^ZF Scarecrow Chest$', 'Zoras Fountain', 'ZF Scarecrow Chest Reach'),
    (r'^KaK Skullhouse Grotto Hive \d$', 'Kak Redead Grotto', 'Kak Grotto Beehives Breakable'),
    (r'^Colossus Silver Boulder Chest$', 'Desert Colossus', 'Colossus Silver Boulder Chest Reach'),
    (r'^Fortress Grotto Chest$', 'GF Storms Grotto', None),
    (r'^SFM Bomb Grotto Chest$', 'SFM Storms Grotto', 'SFM Storms Grotto Chest'),
    (r'^Well Basement Big Rock \d$', 'Bottom of the Well Main Area', 'Well Big Rocks Breakable'),
    (r'^DT Top Floor Recovery Heart \d$', 'Deku Tree Lobby', None),
    (r'^Jabu B1 Southeast Room Chest$', 'Jabu Jabus Belly Main', None),
    (r'^IC Block Puzzle SoT Chest$', 'Ice Cavern Spinning Blades', 'IC Block Puzzle SoT Chest Reach'),
    (r'^FiT Fire Wall Chase Heart \d$', 'Fire Temple Upper', None),
    (r'^FiT .*Megaton Rock', 'Fire Temple Upper', 'FiT Megaton Rocks Breakable'),
)


KNOWN_SOURCE_LOCATIONS = {
    'Graveyard#gs#229475726653285413': 'Graveyard GS Wall',
    'Graveyard#gs#16798263777516949500': 'Graveyard GS Bean Patch',
    # DMC_heart_piece_2: matched with the Volcano heart as a group, it was filler only (the
    # Volcano one needs a child bean, out of the logic) though the Wall one is reachable (30/11).
    'DeathMountainCrater#free#10331043360028932045': 'DMC Wall Freestanding PoH',
    # DMC_heart_piece_1, on the volcano: matched by nothing, it was filler only and AP's own
    # location stayed listed beside it (team, 01/12). Child plants the bean, adult rides it.
    'DeathMountainCrater#free#744856631664786545': 'DMC Volcano Freestanding PoH',
    # Graveyard_heart_piece_1, on the crate ledge: the N64 location's own rule (01/12: it was
    # matched to the whole Graveyard and showed "logic unknown").
    'Graveyard#free#2157466067026784951': 'Graveyard Freestanding PoH',
    'GerudoValley#free#16129198288828948135': 'GV Waterfall Freestanding PoH',
    # Tier 1 precision pins: 58 verified 1-to-1 Gold Skulltulas across 16 areas where the
    # 2026 remake placements match the exact AP rules (areas with relocated remake GS such as
    # HyruleField, WaterTemple, SpiritTemple, ShadowTemple, ZoraRiver, DesertColossus stay grouped).
    # Kokiri Forest (3)
    'KokiriForest#gs#9623998892552467148': 'KF GS Bean Patch',
    'KokiriForest#gs#17067594426901953848': 'KF GS Know It All House',
    'KokiriForest#gs#7116603238806634901': 'KF GS House of Twins',
    # Lost Woods (3)
    'LostWood#gs#9333354743976439033': 'LW GS Bean Patch Near Bridge',
    'LostWood#gs#17796658857969527112': 'LW GS Bean Patch Near Theater',
    'LostWood#gs#4335656213162247230': 'LW GS Above Theater',
    # Hyrule Castle (2)
    'HyruleCastle#gs#2504273934093629549': 'HC GS Tree',
    'HyruleCastle#gs#9162653017526462607': 'HC GS Storms Grotto',
    # Kakariko Village (6)
    'KakarikoVillage#gs#11629189455828560791': 'Kak GS Near Gate Guard',
    'KakarikoVillage#gs#14107117960174262321': 'Kak GS House Under Construction',
    'KakarikoVillage#gs#15314554401574296838': 'Kak GS Skulltula House',
    'KakarikoVillage#gs#15118290503807073158': 'Kak GS Watchtower',
    'KakarikoVillage#gs#7677963516305772491': 'Kak GS Tree',
    'KakarikoVillage#gs#3310819903461047792': 'Kak GS Above Impas House',
    # Goron City (2)
    'GoronCity#gs#569390966671955163': 'GC GS Boulder Maze',
    'GoronCity#gs#18139423190738716302': 'GC GS Center Platform',
    # Death Mountain Trail (4)
    'DeathMountainTrail#gs#17425319789138387506': 'DMT GS Bean Patch',
    'DeathMountainTrail#gs#351345377871782696': 'DMT GS Near Kak',
    'DeathMountainTrail#gs#17669199296215821346': 'DMT GS Above Dodongos Cavern',
    'DeathMountainTrail#gs#832677387023638406': 'DMT GS Falling Rocks Path',
    # Gerudo Valley (4)
    'GerudoValley#gs#8326970197618554626': 'GV GS Bean Patch',
    'GerudoValley#gs#15265071047503310220': 'GV GS Small Bridge',
    'GerudoValley#gs#11535915511003753934': 'GV GS Pillar',
    'GerudoValley#gs#13584527502619061465': 'GV GS Behind Tent',
    # Gerudo Fortress (2)
    'GerudoFortress#gs#13037049463363052038': 'GF GS Archery Range',
    'GerudoFortress#gs#9362225887419425752': 'GF GS Top Floor',
    # Zora's Fountain (3)
    'ZoraFountain#gs#17355397719442343054': 'ZF GS Tree',
    'ZoraFountain#gs#7152962033963346563': 'ZF GS Above the Log',
    'ZoraFountain#gs#9537398183107003742': 'ZF GS Hidden Cave',
    # Inside the Deku Tree (4)
    'InsideTheDekuTree#gs#13609975487234437568': 'Deku Tree GS Compass Room',
    'InsideTheDekuTree#gs#16101480770659370603': 'Deku Tree GS Basement Gate',
    'InsideTheDekuTree#gs#18075358844331090388': 'Deku Tree GS Basement Vines',
    'InsideTheDekuTree#gs#17501688996789643983': 'Deku Tree GS Basement Back Room',
    # Dodongo's Cavern (5)
    'DodongoCavern#gs#1171854281537584829': 'Dodongos Cavern GS Side Room Near Lower Lizalfos',
    'DodongoCavern#gs#960362013021648957': 'Dodongos Cavern GS Scarecrow',
    'DodongoCavern#gs#8470399761714006011': 'Dodongos Cavern GS Vines Above Stairs',
    'DodongoCavern#gs#4565265801822094851': 'Dodongos Cavern GS Alcove Above Stairs',
    'DodongoCavern#gs#13690401647626643497': 'Dodongos Cavern GS Back Room',
    # Inside Jabu-Jabu's Belly (4)
    'InsideJabuJabuBelly#gs#13852835165271311030': 'Jabu Jabus Belly GS Lobby Basement Lower',
    'InsideJabuJabuBelly#gs#11283202900158580106': 'Jabu Jabus Belly GS Lobby Basement Upper',
    'InsideJabuJabuBelly#gs#11513774157335944149': 'Jabu Jabus Belly GS Water Switch Room',
    'InsideJabuJabuBelly#gs#15983944335296207002': 'Jabu Jabus Belly GS Near Boss',
    # Forest Temple (5)
    'ForestTemple#gs#11081821111317815057': 'Forest Temple GS First Room',
    'ForestTemple#gs#17612196129225973969': 'Forest Temple GS Lobby',
    'ForestTemple#gs#10970805784153267902': 'Forest Temple GS Level Island Courtyard',
    'ForestTemple#gs#2014780391754316762': 'Forest Temple GS Raised Island Courtyard',
    'ForestTemple#gs#3072474196008424241': 'Forest Temple GS Basement',
    # Fire Temple (5)
    'FireTemple#gs#6789992996625105554': 'Fire Temple GS Song of Time Room',
    'FireTemple#gs#14706322686481615109': 'Fire Temple GS Boss Key Loop',
    'FireTemple#gs#12751796212121957464': 'Fire Temple GS Boulder Maze',
    'FireTemple#gs#5556173334779815044': 'Fire Temple GS Scarecrow Climb',
    'FireTemple#gs#9172014785497046138': 'Fire Temple GS Scarecrow Top',
    # Ice Cavern (3)
    'IceCavern#gs#7165255787572043804': 'Ice Cavern GS Spinning Scythe Room',
    'IceCavern#gs#1612219105489330028': 'Ice Cavern GS Heart Piece Room',
    'IceCavern#gs#14822647495538506998': 'Ice Cavern GS Push Block Room',
    # Bottom of the Well (3)
    'BottomOfTheWell#gs#12165938013608963606': 'Bottom of the Well GS East Inner Room',
    'BottomOfTheWell#gs#7460556442932201772': 'Bottom of the Well GS West Inner Room',
    'BottomOfTheWell#gs#3889761319471426870': 'Bottom of the Well GS Like Like Cage',
    # Hyrule Field / Lon Lon Ranch / Lake Hylia (7 verified 1-to-1; 4 relocated remake GS stay grouped)
    'HyruleField#gs#341792603838029977': 'LLR GS Tree',
    'HyruleField#gs#15889002414176907668': 'LLR GS House Window',
    'HyruleField#gs#2730878115209290675': 'LLR GS Back Wall',
    'HyruleField#gs#7014193622407727514': 'LH GS Bean Patch',
    'HyruleField#gs#13944703896577680014': 'LH GS Lab Wall',
    'HyruleField#gs#7388645484070660331': 'LH GS Lab Crate',
    'HyruleField#gs#789492162651991711': 'LH GS Tree',
    # Zora's River (2 verified adult ranged GS; child bean-patch/waterfall stay grouped)
    'ZoraRiver#gs#9450239379321634455': 'ZR GS Above Bridge',
    'ZoraRiver#gs#10917372215719266172': 'ZR GS Near Raised Grottos',
    # Desert Colossus (1 verified child bean patch; 2 adult GS stay grouped)
    'DesertColossus#gs#234735562946824289': 'Colossus GS Bean Patch',
    # Water Temple (3 verified 1-to-1; 2 relocated central/east GS stay grouped)
    'WaterTemple#gs#15506432733081566465': 'Water Temple GS River',
    'WaterTemple#gs#186694424287048567': 'Water Temple GS Near Boss Key Chest',
    'WaterTemple#gs#11571778270592589517': 'Water Temple GS Central Pillar',
    # Shadow Temple (5)
    'ShadowTemple#gs#15148554628675590606': 'Shadow Temple GS Falling Spikes Room',
    'ShadowTemple#gs#16933078188088206331': 'Shadow Temple GS Invisible Blades Room',
    'ShadowTemple#gs#8823884712433934372': 'Shadow Temple GS Near Ship',
    'ShadowTemple#gs#10270336409167849808': 'Shadow Temple GS Triple Giant Pot',
    'ShadowTemple#gs#15564367841356014861': 'Shadow Temple GS Single Giant Pot',
    # Spirit Temple (3 verified 1-to-1; 2 Big Statue GS stay grouped)
    'SpiritTemple#gs#8120267919866495114': 'Spirit Temple GS Boulder Room',
    'SpiritTemple#gs#10530233152473742636': 'Spirit Temple GS Metal Fence',
    'SpiritTemple#gs#10127391959410674946': 'Spirit Temple GS Hall After Sun Block Room',
}


_AGED_EVENTS = {
    'Can Cut Shrubs': ('Child Can Cut Shrubs', 'Adult Can Cut Shrubs'),
    'Can Break Crate': ('Child Can Break Crate', 'Adult Can Break Crate'),
    'Can Stun Deku': ('Child Can Stun Deku', 'Adult Can Stun Deku'),
    'Can Cut Signs': ('Child Can Cut Signs', 'Adult Can Cut Signs'),
    'HF Bushes Cuttable': ('Child HF Bushes Cuttable', 'Adult HF Bushes Cuttable'),
    'Kak Grotto Beehives Breakable': ('Child Kak Grotto Beehives Breakable', 'Adult Kak Grotto Beehives Breakable'),
}


def _effective_age(entry):
    age = source_age(entry.get('variants') or ())
    if age in ('child', 'adult'):
        return age
    folder = entry.get('folder')
    if folder in ('InsideTheDekuTree', 'BottomOfTheWell', 'InsideJabuJabuBelly'):
        return 'child'
    if folder in ('GerudoTrainingGround', 'InsideGanonCastle'):
        return 'adult'
    return None


def _aged_event(entry, event):
    if not event or event not in _AGED_EVENTS:
        return event
    age = _effective_age(entry)
    if age == 'child':
        return _AGED_EVENTS[event][0]
    if age == 'adult':
        return _AGED_EVENTS[event][1]
    return event


def _aged_guard(entry, event):
    return 'Souls|' + _aged_event(entry, event)


def _normalize_exact_guards(entry, guards):
    s_age = source_age(entry.get('variants') or ())
    out = []
    for g in guards:
        if g.startswith('Souls|'):
            ev = g.split('|', 1)[1]
            out.append(_aged_guard(entry, ev) if ev in _AGED_EVENTS else g)
            continue
        only, inner = _split_age_member(g)
        # Strip explicit age prefix when source_age matches so full_randomizer.prepare
        # validates the member and re-attaches the age prefix cleanly.
        out.append(inner if (only and only == s_age) else g)
    return out


# Checks matched to a whole group (every Skulltula of a dungeon) whose label names a gimmick the
# group's rules ignore: label pattern -> remake event (remake.json) also needed.
GROUP_LABEL_EVENTS = (
    (r'^DC GS Scarecrow$', 'DC GS Scarecrow Reach'),
    (r'^SpT GS Big Statue Scarecrow$', 'SpT GS Big Statue Scarecrow Reach'),
)


def apply_label_rules(entries, logic, used=(), unmatched=False):
    """Checks the whole-area rule leaves "logic unknown", by label (LABEL_LOCATIONS, LABEL_RULES):
    map-based sources here, chests too (full_randomizer.prepare). ``area`` entries change, and with
    ``unmatched`` the filler-only ones no AP location matched (remake chests in strict matching)."""
    from oot_rando.game.check_names import entry_label
    taken = set(used) | {l for e in entries.values() if e['kind'] in ('exact', 'group') for l in e['ap']}
    for entry in entries.values():
        if entry['kind'] == 'group':
            label = re.sub(r'\s*\((?:child|adult)\)$', '', entry_label(entry) or '')
            for pattern, event in GROUP_LABEL_EVENTS:
                if re.match(pattern, label) and 'Souls|' + event not in entry.get('guards', ()):
                    entry['guards'] = list(entry.get('guards', ())) + ['Souls|' + event]
            continue
        if not (entry['kind'] == 'area' or (unmatched and entry['kind'] == 'junk'
                                            and entry.get('reason') == 'no_reliable_ap_match')):
            continue
        label = re.sub(r'\s*\((?:child|adult)\)$', '', entry_label(entry) or '')
        for pattern, locations in LABEL_LOCATIONS:
            found = re.match(pattern, label)
            if found:
                locations = [found.expand(l) if '\\' in l else l for l in locations]
                if all(l in logic.location_region for l in locations) and not taken & set(locations):
                    entry.update(kind='exact' if len(locations) == 1 else 'group', ap=locations, reason=None)
                    if len(locations) == 1:
                        taken.add(locations[0])
                break
        else:
            for pattern, region, event in LABEL_RULES:
                if re.match(pattern, label):
                    chosen_event = _aged_event(entry, event) if event else None
                    entry.update(kind='group', ap=[], reason=None,
                                 guards=list(entry.get('guards', ())) + ['Region|' + region]
                                 + (['Souls|' + chosen_event] if chosen_event else []))
                    break


def match_sources(entries, data, logic, used=()):
    """Assign AP locations to map-based entries (NPC entries come pre-matched)."""
    used = set(used)
    by_type = defaultdict(list)
    for location in logic.location_names():
        areas = data.location_areas(location) or ()
        if 'Master Quest' in areas and 'Vanilla' not in areas:
            continue
        by_type[data.location_type(location)].append((location, data.vanilla_item(location), areas))
    for entry in entries.values():
        if entry['source'] in EVENT_SOURCES or entry['source'] == 'cow':
            used.update(entry['ap'])

    def candidates(types, folder, item=None):
        areas = set(FOLDER_AREAS.get(folder, ()))
        return sorted(l for t in types for l, v, cats in by_type[t]
                      if l not in used and set(cats) & areas and (item is None or v == item))

    groups = defaultdict(list)
    for gid, location in KNOWN_SOURCE_LOCATIONS.items():
        entry = entries.get(gid)
        if entry and not entry['reason'] and location in logic.location_region and location not in used:
            entry.update(kind='exact', ap=[location])
            used.add(location)
    for entry in entries.values():
        if entry['source'] in EVENT_SOURCES or entry['source'] == 'cow' or entry['reason']:
            continue
        if entry['id'] in KNOWN_SOURCE_LOCATIONS and entry['kind'] == 'exact':
            continue
        if entry['source'] == 'bossheart':
            location = BOSS_HEARTS.get(entry['folder'])
            if location and location not in used:
                entry.update(kind='exact', ap=[location])
                used.add(location)
            else:
                entry['reason'] = 'no_reliable_ap_match'
            continue
        if entry['folder'] not in FOLDER_AREAS:
            entry['reason'] = 'remake_only_area'
            continue
        anchors = kokiri_spot(entry)
        if anchors and all(a in logic.location_region for a in anchors):
            entry.update(kind='area', ap=list(anchors), spot=True)
            continue
        groups[(entry['source'], entry['folder'], entry['vanilla'] if entry['source'] == 'freestanding' else '')
               ].append(entry)
    for (source, folder, item), members in sorted(groups.items()):
        if source == 'skulltula':
            options = candidates(('GS Token',), folder)
        elif source == 'shop':
            options = candidates(('Shop',), folder)
        elif source == 'freestanding' and item == 'Piece of Heart':
            options = candidates(('Collectable', 'Freestanding'), folder, item)
        else:
            options = []
        if options and (len(options) == len(members) or source == 'shop'):
            kind = 'exact' if len(options) == 1 and len(members) == 1 else 'group'
            if source == 'shop':
                # Match each shop cluster to its own AP shop region (Market has three
                # shops, Kakariko two), falling back to ``options`` for single-shop maps.
                by_region = defaultdict(list)
                for loc in options:
                    by_region[logic.location_region[loc]].append(loc)
                if len(by_region) > 1:
                    clusters = defaultdict(list)
                    for gid, key in shop_groups({e['id']: e for e in members}).items():
                        clusters[key].append(entries[gid])
                    pairs = [
                        (sum((Counter(e['vanilla'] for e in shelves)
                              & Counter(data.vanilla_item(loc) for loc in locs)).values()),
                         key, region)
                        for key, shelves in clusters.items()
                        for region, locs in by_region.items()
                    ]
                    assigned, taken = {}, set()
                    for _, key, region in sorted(pairs, key=lambda p: (-p[0], p[1], p[2])):
                        if key not in assigned and region not in taken:
                            assigned[key] = sorted(by_region[region])
                            taken.add(region)
                    for key, shelves in clusters.items():
                        chosen = assigned.get(key, list(options))
                        for entry in shelves:
                            entry.update(kind='group', ap=list(chosen))
                    used.update(options)
                    continue
            for entry in members:
                entry.update(kind=kind, ap=list(options))
            used.update(options)
        else:
            for entry in members:
                entry.update(kind='area', ap=[])  # resolved by the planner: every check of the area
    # Exact per-check guards take highest precedence before room/area/label heuristics.
    for entry in entries.values():
        if entry['kind'] == 'area' and not entry.get('spot') and entry['id'] in TIER3_EXACT_GUARDS:
            entry.update(kind='group', ap=[],
                         guards=list(entry.get('guards', ()))
                         + _normalize_exact_guards(entry, TIER3_EXACT_GUARDS[entry['id']]))
    for entry in entries.values():
        region = room_region(entry)
        if region and entry['kind'] == 'area' and not entry.get('spot'):
            # A pot of a room the AP world has as a region of its own: its pots ask nothing
            # but being there (AP: "Market Guard House Child Pot n": is_child).
            extra_guards = ['Region|' + region] + ([_aged_guard(entry, 'Can Break Crate')] if entry['source'] == 'crates' else [])
            entry.update(kind='group', ap=[], guards=list(entry.get('guards', ())) + extra_guards)
    for entry in entries.values():                     # the N64 rules of pots reaching the area does not give
        if entry['kind'] != 'area' or entry.get('spot'):
            continue
        if entry['id'] in AFTER_GANONDORF:
            entry.update(kind='junk', ap=[])           # filler only: no logic reaches the escape
        elif entry['id'] in N64_POTS and all(l in logic.location_region for l in N64_POTS[entry['id']]):
            entry.update(kind='group', ap=list(N64_POTS[entry['id']]))
        elif entry['id'] in N64_POT_REGIONS:
            extra_guards = ['Region|' + N64_POT_REGIONS[entry['id']]]
            if entry['source'] == 'crates':
                extra_guards.append(_aged_guard(entry, 'Can Break Crate'))
            entry.update(kind='group', ap=[], guards=list(entry.get('guards', ())) + extra_guards)
        else:
            member = n64_pot_member(entry, logic)
            if member:
                extra_guards = [member]
                if entry['source'] == 'crates' and member.startswith(('Region|', 'Souls|')):
                    extra_guards.append(_aged_guard(entry, 'Can Break Crate'))
                entry.update(kind='group', ap=[], guards=list(entry.get('guards', ())) + extra_guards)
    for entry in entries.values():
        region = AREA_REGIONS.get(entry['folder'])
        if (entry['source'] in ('pots', 'crates') and entry['kind'] == 'area' and not entry.get('spot') and region
                and entry['id'] not in BEYOND_THE_AREA):
            # Ryan, 30/11: a pot or crate of an overworld area is in logic once the area is
            # reached (lifting or rolling into it is all it asks), not once every check of the
            # area is. Dungeons keep the whole-dungeon rule: their pots sit behind its puzzles.
            extra_guards = ['Region|' + region] + ([_aged_guard(entry, 'Can Break Crate')] if entry['source'] == 'crates' else [])
            entry.update(kind='group', ap=[], guards=list(entry.get('guards', ())) + extra_guards)
    from oot_rando.game.check_names import entry_label
    apply_label_rules(entries, logic, used)
    for entry in entries.values():
        label = entry_label(entry) or ''
        for pattern, region in FREESTANDING_REGIONS:
            if (entry['source'] == 'freestanding' and entry['kind'] == 'area' and not entry.get('spot')
                    and re.match(pattern, label)):
                entry.update(kind='group', ap=[], guards=list(entry.get('guards', ())) + ['Region|' + region])
                break
    for entry in entries.values():
        region = AREA_REGIONS.get(entry['folder'])
        if (entry['source'] == 'rocks' and entry['kind'] == 'area' and not entry.get('spot') and region
                and 'Small Rock' in (entry_label(entry) or '')):
            # A small rock is lifted by anyone, child or adult, with nothing: reaching its area is
            # enough (Ryan, 01/12). Big rocks and boulders keep the area rule (strength, bombs…).
            entry.update(kind='group', ap=[], guards=list(entry.get('guards', ())) + ['Region|' + region])
    for entry in entries.values():
        region = TREE_REGIONS.get(entry['folder'])
        if entry['source'] == 'trees' and entry['kind'] == 'area' and not entry.get('spot') and region:
            # A tree only asks to be rolled into: reaching its area is enough (Ryan, 30/11),
            # not every check of the area.
            entry.update(kind='group', ap=[], guards=list(entry.get('guards', ())) + ['Region|' + region])
    for entry in entries.values():
        if entry['source'] != 'signs' or entry['kind'] != 'area' or entry.get('spot'):
            continue
        folder = entry['folder']
        pos = entry['variants'][0].get('position') or (0.0, 0.0, 0.0)
        if folder == 'GerudoTrainingGround':
            sign_region = 'Gerudo Training Ground Lobby'
        elif folder == 'HyruleField' and pos[2] > 400.0 and pos[1] < 140.0:
            sign_region = 'Lake Hylia'
        elif folder == 'DeathMountainTrail' and pos[1] >= 140.0:
            sign_region = 'Death Mountain Summit'
        else:
            sign_region = AREA_REGIONS.get(folder)
        if sign_region:
            entry.update(kind='group', ap=[], guards=list(entry.get('guards', ()))
                         + ['Region|' + sign_region, _aged_guard(entry, 'Can Cut Signs')])
    # Tier 2.1, 2.2, 3.1 & 3.2: exact region/grotto/room + tool guards for empty/DropTable actors & DT scrub drops.
    for entry in entries.values():
        if entry['source'] == 'bushes' and entry.get('spot'):
            shrub_guard = _aged_guard(entry, 'Can Cut Shrubs')
            if shrub_guard not in entry.get('guards', ()):
                entry['guards'] = [g for g in entry.get('guards', ()) if g != 'Souls|Can Cut Shrubs'] + [shrub_guard]
        if entry['kind'] != 'area' or entry.get('spot'):
            continue
        folder = entry['folder']
        v0 = entry['variants'][0]
        pos = v0.get('position') or (0.0, 0.0, 0.0)
        room = v0.get('room')
        if v0.get('scrub_drop') and room in TIER3_SCRUB_DROP_ROOMS:
            entry.update(kind='group', ap=[], guards=list(entry.get('guards', ()))
                         + [TIER3_SCRUB_DROP_ROOMS[room], _aged_guard(entry, 'Can Stun Deku')])
            continue
        if (folder, entry['source'], room) in TIER3_DUNGEON_ROOM_RULES:
            entry.update(kind='group', ap=[], guards=list(entry.get('guards', ()))
                         + [TIER3_DUNGEON_ROOM_RULES[(folder, entry['source'], room)]])
            continue
        if entry['source'] == 'beehives' and folder == 'KakarikoVillage':
            entry.update(kind='group', ap=[], guards=list(entry.get('guards', ()))
                         + ['Region|Kak Redead Grotto', _aged_guard(entry, 'Kak Grotto Beehives Breakable')])
        elif entry['source'] == 'bushes':
            bush_rule = None
            if folder == 'HyruleField':
                if pos[1] < 125.0:
                    bush_rule = 'Region|HF Cow Grotto'
                elif pos[2] > 500.0:
                    bush_rule = 'Region|Lake Hylia'
                else:
                    bush_rule = 'Region|Hyrule Field'
            elif folder == 'KokiriForest':
                bush_rule = 'Region|Kokiri Forest'
            elif folder == 'KakarikoVillage':
                bush_rule = 'Region|Kakariko Village'
            elif folder == 'SacredForestMeadow':
                bush_rule = 'Region|Sacred Forest Meadow' if pos[2] < 25.0 else 'Region|SFM Entryway'
            elif folder == 'DeathMountainTrail':
                bush_rule = 'Region|DMT Cow Grotto' if pos[1] < 80.0 else 'Region|Death Mountain'
            elif folder == 'ZoraRiver':
                bush_rule = 'Region|ZR Open Grotto' if pos[1] < 85.0 else 'Region|Zora River'
            elif folder == 'InsideTheDekuTree':
                if room in (0, 3):
                    bush_rule = 'Region|Deku Tree Lobby'
                elif room == 2:
                    bush_rule = 'Region|Deku Tree Slingshot Room'
                elif room in (4, 7):
                    bush_rule = 'Region|Deku Tree Basement'
                elif room in (5, 8):
                    bush_rule = 'Region|Deku Tree Basement Back Room'
            elif folder == 'BottomOfTheWell' and room == 9:
                bush_rule = 'Bottom of the Well Basement Pot 1'
            if bush_rule:
                entry.update(kind='group', ap=[], guards=list(entry.get('guards', ()))
                             + [bush_rule, _aged_guard(entry, 'Can Cut Shrubs')])
    for entry in entries.values():
        if entry['kind'] == 'junk' and not entry['reason']:
            entry['reason'] = 'no_reliable_ap_match'
    return entries


def area_locations(data, logic, folder):
    areas = set(FOLDER_AREAS.get(folder, ()))
    return sorted(l for l in logic.location_names()
                  if areas & set(data.location_areas(l) or ())
                  and not ('Master Quest' in (data.location_areas(l) or ())
                           and 'Vanilla' not in (data.location_areas(l) or ()))
                  and data.location_type(l) not in ('HintStone', 'Hint', 'Drop', 'Event'))


def collect(nup, dictionaries, members, maps, raw_cache: dict[str, bytes] | None = None):
    """All candidate entries of the local game (read-only)."""
    from oot_rando.formats.inspect_resources import Byml, decompress, sarc
    from oot_rando.formats import byml_codec
    from oot_rando.game.item_forms import resolve_components
    from evfl import EventFlow
    packs = {}

    def pack(actor):
        if actor not in packs:
            path = 'Pack/Actor/' + actor + '.pack.zs'
            packs[actor] = sarc(decompress(nup.read(members[path]), dictionaries)) if path in members else None
        return packs[actor]

    def instance_param(actor, field):
        data = pack(actor) or {}
        for path, raw in data.items():
            if 'BlackboardParamTable/' in path and path.endswith('.bgyml'):
                root = Byml(raw).root
                for entry in (root.get('BlackboardParamStringArray', []) if isinstance(root, dict) else []):
                    if entry.get('BBKey') == field and entry.get('IsInstanceParam') is True:
                        return True
        return False

    def world_respawn(actor):
        data = pack(actor)
        if data is None:
            return True
        setting = resolve_components(data, actor, byml_codec).get('ActorGameDataSetting', '')
        return 'NoRespawn' not in setting

    def read_event(path):
        flow = EventFlow()
        if raw_cache is not None and path in raw_cache:
            raw = raw_cache[path]
        else:
            raw = decompress(nup.read(members[path]), dictionaries)
            if raw_cache is not None:
                raw_cache[path] = raw
        flow.read(raw)
        return flow

    entries = scan_map_sources(maps, instance_param, world_respawn)
    entries.update(scan_npc_sources(members, read_event))
    return entries


UNDERWATER_INFO = 'RSDB/ActorInfo.Product.111.rstbl.byml.zs'


def mark_underwater(nup, dictionaries, members, maps, extra):
    """Mark the world-form spots under water (:mod:`oot_rando.game.underwater`)."""
    from oot_rando.formats import byml_codec
    from oot_rando.formats.inspect_resources import decompress
    from oot_rando.game.underwater import drop_child_deep, mark_deep, mark_entries
    if UNDERWATER_INFO not in members:
        return 0
    rows = byml_codec.load(decompress(nup.read(members[UNDERWATER_INFO]), dictionaries))['root']
    boxes = {row['__RowId']: (row['ModelAabbMin'], row['ModelAabbMax']) for row in rows
             if 'WaterPlane' in row.get('__RowId', '') and 'ModelAabbMin' in row and 'ModelAabbMax' in row}
    marked = mark_entries(maps, extra, boxes.get)
    # Deep crates (Lake Hylia lab, Hyrule Field storms grotto): out of child reach.
    mark_deep(maps, extra, boxes.get)
    drop_child_deep(extra)
    return marked


def scan_world(nup, dictionaries, members, progress=None, raw_cache: dict[str, bytes] | None = None):
    """Maps, chest groups, enemies and the other reward sources."""
    from oot_rando.game.remake_world import scan_maps
    from oot_rando.game.check_names import label_entries
    maps, groups, enemies = scan_maps(nup, dictionaries, members, progress, raw_cache=raw_cache)
    extra = collect(nup, dictionaries, members, maps, raw_cache=raw_cache)
    label_entries(maps, groups, extra)   # readable check names (game/check_names.py)
    mark_underwater(nup, dictionaries, members, maps, extra)
    return maps, groups, enemies, extra
