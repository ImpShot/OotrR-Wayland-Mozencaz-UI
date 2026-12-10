"""Trade item slot separation (patching/trade_slots.py): Child and Adult trade items
never share a single UI slot and compose cleanly with elemental_arrows.patch_ui."""
import _src_path  # noqa: F401
import os
import unittest

from oot_rando.formats import byml_codec as b
from oot_rando.patching import elemental_arrows as ea
from oot_rando.patching import trade_slots as ts


def _synthetic_pouch_table():
    adult_rows = [
        {'ActorShort': actor, 'IsUsableAdult': True, 'PouchActorShort': actor.replace('Item_', 'Pouch_')}
        for actor in ts.ADULT_TRADE_ACTORS
    ]
    child_rows = [
        {'ActorShort': 'Item_ZeldaLetter', 'IsUsableChild': True, 'PouchActorShort': 'Pouch_ZeldaLetter'},
        {'ActorShort': 'Item_AlarmCucco', 'IsUsableChild': True, 'PouchActorShort': 'Pouch_AlarmCoucco'},
        {'ActorShort': 'Item_WeirdEgg', 'IsUsableChild': True, 'PouchActorShort': 'Pouch_WeirdEgg'},
    ]
    arrow_rows = [
        {'ActorShort': 'Item_Arrow_' + e, 'IsUsableAdult': True, 'PouchActorShort': 'Pouch_Arrow_' + e}
        for e in ea.ELEMENTS
    ]
    return b.dump({
        'root': {
            'ItemArray': [
                {'BtnName': 'Pa_ItemIcon_09', 'Actor': arrow_rows},
                {
                    'BtnName': ts.ADULT_SLOT,
                    'SpecialDeal': 'SwordBigGoronChallenge',
                    'Actor': adult_rows + child_rows,
                },
                {
                    'BtnName': ts.CHILD_SLOT,
                    'Actor': [{'ActorShort': 'Pouch_Amiibo', 'IsUsableAdult': True, 'IsUsableChild': True}],
                },
            ]
        },
        'version': 7,
        'endian': '<',
    })


class TradeSlotsUnitTests(unittest.TestCase):
    def test_splits_child_trade_into_pa_itemicon_24_temporary_first(self):
        patched = ts.patch_ui(_synthetic_pouch_table())
        slots = {s['BtnName']: s for s in b.load(patched)['root']['ItemArray']}
        adult_actors = [r['ActorShort'] for r in slots[ts.ADULT_SLOT]['Actor']]
        child_actors = [r['ActorShort'] for r in slots[ts.CHILD_SLOT]['Actor']]
        self.assertEqual(adult_actors, list(ts.ADULT_TRADE_ACTORS))
        self.assertEqual(slots[ts.ADULT_SLOT]['SpecialDeal'], 'SwordBigGoronChallenge')
        self.assertEqual(child_actors, ['Item_AlarmCucco', 'Item_WeirdEgg', 'Item_ZeldaLetter', 'Pouch_Amiibo'])
        # Exact vanilla PouchActorShort spelling preserved.
        cucco = slots[ts.CHILD_SLOT]['Actor'][0]
        self.assertEqual(cucco['PouchActorShort'], 'Pouch_AlarmCoucco')
        self.assertTrue(cucco['IsUsableChild'])

    def test_idempotent_and_commutes_with_elemental_arrows(self):
        raw = _synthetic_pouch_table()
        once = ts.patch_ui(raw)
        self.assertEqual(ts.patch_ui(once), once)
        self.assertEqual(ea.patch_ui(once), once)
        self.assertEqual(ts.patch_ui(ea.patch_ui(raw)), ea.patch_ui(ts.patch_ui(raw)))

    def test_missing_slots_or_entries_raise(self):
        bad = b.dump({'root': {'ItemArray': []}, 'version': 7, 'endian': '<'})
        with self.assertRaises(ValueError):
            ts.patch_ui(bad)


@unittest.skipUnless(os.environ.get('OOT_NUP'), 'OOT_NUP not set')
class TradeSlotsGameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from game_fixture import _open
        nup, _, members = _open()
        try:
            cls.raw = nup.read(members[ts.UI])
        finally:
            nup.stream.close()

    def test_real_pouch_table_split_and_composition(self):
        patched = ts.patch_ui(self.raw)
        self.assertEqual(ts.patch_ui(patched), patched)
        self.assertEqual(ea.patch_ui(patched), patched)
        self.assertEqual(ts.patch_ui(ea.patch_ui(self.raw)), ea.patch_ui(ts.patch_ui(self.raw)))

        slots = {s['BtnName']: s for s in b.load(patched)['root']['ItemArray']}
        self.assertEqual([r['ActorShort'] for r in slots[ts.ADULT_SLOT]['Actor']], list(ts.ADULT_TRADE_ACTORS))
        self.assertEqual(slots[ts.ADULT_SLOT].get('SpecialDeal'), 'SwordBigGoronChallenge')
        self.assertEqual(
            [r['ActorShort'] for r in slots[ts.CHILD_SLOT]['Actor']],
            ['Item_AlarmCucco', 'Item_WeirdEgg', 'Item_ZeldaLetter', 'Pouch_Amiibo'],
        )
        cucco = slots[ts.CHILD_SLOT]['Actor'][0]
        self.assertEqual(cucco['PouchActorShort'], 'Pouch_AlarmCoucco')


if __name__ == '__main__':
    unittest.main()
