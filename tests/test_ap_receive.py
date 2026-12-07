"""Handing received items to the game: stall recovery, stale Recv cleanup, 8s aside, and client wake."""
import _src_path  # noqa: F401  (src on sys.path)
import json
import queue
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from oot_rando.archipelago import client as ap
from oot_rando.archipelago.bridge import GAME
from oot_rando.archipelago.receive import (
    ASIDE_SECONDS,
    MAX_SIGNALS,
    RETRY_SECONDS,
    Deliverer,
    LiveDelivery,
    received_keys,
)
from oot_rando.patching.ap_mailbox import SIGNAL, record_key
from oot_rando.patching.soul_adapter import murmur3

RECORDS = [{'key': k, 'recv': 'RandoAP.Recv.' + k, 'got': 'RandoAP.Got.' + k, 'item': f'Item-{k}', 'player': 'Ami'}
           for k in ('a', 'b', 'c', 'd')]
H = {flag: idx for idx, flag in enumerate(
    [f for r in RECORDS for f in (r['recv'], r['got'])], start=1)}


class DelivererTests(unittest.TestCase):
    def setUp(self):
        self.d = Deliverer(RECORDS[:2], H.__getitem__)

    def test_tightened_stall_constants(self):
        self.assertEqual(RETRY_SECONDS, 1.5)
        self.assertEqual(MAX_SIGNALS, 6)
        self.assertEqual(ASIDE_SECONDS, 8.0)

    def test_one_at_a_time_then_retry_after_1_5s(self):
        bools = {1: False, 2: False, 3: False, 4: False}
        self.assertEqual(self.d.step(['a', 'b'], bools, 0.0), 'a')
        self.assertIsNone(self.d.step(['a', 'b'], bools, 1.0))                  # < 1.5s: still waiting
        self.assertEqual(self.d.step(['a', 'b'], bools, RETRY_SECONDS), 'a')    # 1.5s: retried
        bools[2] = True                                                         # a handed over
        self.assertEqual(self.d.step(['a', 'b'], bools, RETRY_SECONDS + 0.25), 'b')

    def test_an_item_never_taken_rotates_to_8s_aside_and_recovers(self):
        bools = {1: False, 2: False, 3: False, 4: False}
        now = 0.0
        for _ in range(MAX_SIGNALS):
            self.assertEqual(self.d.step(['a', 'b'], bools, now), 'a')
            now += RETRY_SECONDS + 0.05
        self.assertEqual(self.d.step(['a', 'b'], bools, now), 'b')              # a set aside after 6 tries
        self.assertEqual([r['key'] for r in self.d.take_stuck()], ['a'])
        self.assertEqual(self.d.take_stuck(), [])                               # reported once
        bools[4] = True                                                         # b handed over
        self.assertIsNone(self.d.step(['a', 'b'], bools, now + 7.9))            # a still in 8s aside window
        later = now + ASIDE_SECONDS
        self.assertEqual(self.d.step(['a', 'b'], bools, later), 'a')            # retried right at 8s!
        for _ in range(MAX_SIGNALS - 1):
            later += RETRY_SECONDS + 0.05
            self.assertEqual(self.d.step(['a', 'b'], bools, later), 'a')        # fresh 6-signal budget
        bools[2] = True
        self.assertIsNone(self.d.step(['a', 'b'], bools, later + RETRY_SECONDS))
        self.assertEqual(self.d.aside, {})

    def test_save_reload_resets_signal_budget(self):
        bools = {1: False, 2: False, 3: False, 4: False}
        now = 0.0
        for _ in range(MAX_SIGNALS - 1):
            self.assertEqual(self.d.step(['a'], bools, now), 'a')
            now += RETRY_SECONDS + 0.1
        bools[2] = True
        self.assertIsNone(self.d.step(['a'], bools, now))
        # Older save reloaded: Got.a reverts to False -> full MAX_SIGNALS budget restored!
        bools[2] = False
        for _ in range(MAX_SIGNALS):
            now += RETRY_SECONDS + 0.1
            self.assertEqual(self.d.step(['a'], bools, now), 'a')

    def test_no_second_signal_while_one_is_unconsumed(self):
        bools = {1: False, 2: False, 3: False, 4: False}
        self.assertEqual(self.d.step(['a', 'b'], bools, 0.0), 'a')
        bools[1] = True                                                         # unmasked Recv kept
        self.assertIsNone(self.d.step(['a', 'b'], bools, 1000.0))
        bools[1], bools[2] = False, True
        self.assertEqual(self.d.step(['a', 'b'], bools, 1001.0), 'b')

    def test_nothing_without_the_flags_or_when_held(self):
        self.assertIsNone(self.d.step(['a'], {}, 0.0))
        self.assertIsNone(self.d.step(['a'], {1: False, 2: True}, 0.0))
        self.assertIsNone(self.d.step(['x'], {1: False, 2: False}, 0.0))
        self.assertIsNone(self.d.step(['a'], {1: True, 2: False}, 0.0))

    def test_received_keys(self):
        entries = [{'item': 1, 'location': 5, 'player': 2}, {'item': 1, 'location': 6, 'player': 1},
                   {'item': 1, 'location': -2, 'player': 0}]
        keys = received_keys(entries, 1, lambda s: {1: 'Moi', 2: 'Ami'}[s], lambda loc, s: f'L{loc}')
        self.assertEqual(keys, [record_key('Ami', 'L5'), record_key('Moi', 'L6')])


class LiveMailboxTests(unittest.TestCase):
    def delivery(self, records=RECORDS[:2]):
        mailbox = {'items': records, 'signal': SIGNAL}
        delivery = LiveDelivery({'seed_id': 'test', 'skips': {'ap_mailbox': mailbox}}, clock=lambda: self.now)
        self.now = 0.0
        self.bools = {delivery.marker: True, murmur3(SIGNAL): False}
        for record in records:
            self.bools.update({murmur3(record['recv']): False, murmur3(record['got']): False})
        delivery.live = SimpleNamespace(snapshot=lambda: {'bool': dict(self.bools)})
        return delivery

    def test_stuck_pending_true_timeout_recovery_and_clean_repulse(self):
        d = self.delivery()
        writes = []

        def write(live, key, value):
            writes.append((key, value))
            self.bools[key] = value

        with patch('oot_rando.tracker.live_memory.set_bool_in', side_effect=write):
            self.assertEqual(d.step(['a', 'b'])['key'], 'a')
            self.assertEqual(writes, [(d.deliverer.recv['a'], True), (d.signal, True)])

            # Under RETRY_SECONDS (1.5s): waits without clearing Pending.
            writes.clear()
            self.now = 0.5
            self.assertIsNone(d.step(['a', 'b']))
            self.assertEqual(d.status, 'waiting for the game mailbox')
            self.assertEqual(writes, [])

            # At RETRY_SECONDS (1.5s) with Pending stuck True and Got unchanged:
            # clears Pending to False so MainUpdate's BoolSelector resets!
            self.now = RETRY_SECONDS
            self.assertIsNone(d.step(['a', 'b']))
            self.assertEqual(writes, [(d.signal, False)])
            self.assertFalse(self.bools[d.signal])

            # Next 0.25s tick: Pending is now False, so 'a' is cleanly re-pulsed!
            writes.clear()
            self.now = RETRY_SECONDS + 0.25
            self.assertEqual(d.step(['a', 'b'])['key'], 'a')
            self.assertEqual(writes, [(d.deliverer.recv['a'], True), (d.signal, True)])

    def test_pending_true_timer_resets_when_got_advances(self):
        d = self.delivery()
        writes = []

        def write(live, key, value):
            writes.append((key, value))
            self.bools[key] = value

        with patch('oot_rando.tracker.live_memory.set_bool_in', side_effect=write):
            self.assertEqual(d.step(['a', 'b'])['key'], 'a')
            writes.clear()
            # At 1.0s, 'a' gets handed over (Got.a = True) while Pending happened to be True:
            # proactive Recv.a cleanup runs, and Pending's stuck timer resets to 1.0s!
            self.now = 1.0
            self.bools[d.deliverer.got['a']] = True
            self.assertIsNone(d.step(['a', 'b']))
            self.assertEqual(writes, [(d.deliverer.recv['a'], False)])
            self.assertTrue(self.bools[d.signal])

            # At 2.0s (1.0s since Got advanced < 1.5s): Pending not cleared yet.
            writes.clear()
            self.now = 2.0
            self.assertIsNone(d.step(['a', 'b']))
            self.assertEqual(writes, [])

            # At 2.5s (1.5s since Got advanced): now cleared!
            self.now = 2.5
            self.assertIsNone(d.step(['a', 'b']))
            self.assertEqual(writes, [(d.signal, False)])

    def test_dropped_main_update_event_repulses_after_retry_seconds(self):
        d = self.delivery()
        writes = []

        def write(live, key, value):
            writes.append((key, value))
            self.bools[key] = value

        with patch('oot_rando.tracker.live_memory.set_bool_in', side_effect=write):
            self.assertEqual(d.step(['a', 'b'])['key'], 'a')
            # MainUpdate consumed Pending = False, event was dropped (Recv.a = True, Got.a = False).
            self.bools[d.signal] = False
            writes.clear()

            # Before RETRY_SECONDS: keeps in-flight Recv.a = True untouched.
            self.now = 0.5
            self.assertIsNone(d.step(['a', 'b']))
            self.assertEqual(writes, [])
            self.assertTrue(self.bools[d.deliverer.recv['a']])

            # At RETRY_SECONDS: re-pulses Recv.a = True and Pending = True!
            self.now = RETRY_SECONDS
            self.assertEqual(d.step(['a', 'b'])['key'], 'a')
            self.assertEqual(writes, [(d.deliverer.recv['a'], True), (d.signal, True)])

    def test_proactive_stale_recv_cleanup_even_when_step_returns_none(self):
        d = self.delivery()
        writes = []

        def write(live, key, value):
            writes.append((key, value))
            self.bools[key] = value

        with patch('oot_rando.tracker.live_memory.set_bool_in', side_effect=write):
            # 1. Got.a == True and Recv.a == True while idle (all items already in game -> returns None).
            self.bools[d.deliverer.got['a']] = True
            self.bools[d.deliverer.recv['a']] = True
            self.assertIsNone(d.step(['a']))
            self.assertEqual(writes, [(d.deliverer.recv['a'], False)])
            self.assertFalse(self.bools[d.deliverer.recv['a']])

            # 2. Orphan Recv.b == True (Got.b == False, Pending == False, not in-flight -> returns None).
            writes.clear()
            self.bools[d.deliverer.recv['b']] = True
            self.assertIsNone(d.step(['a']))
            self.assertEqual(writes, [(d.deliverer.recv['b'], False)])
            self.assertFalse(self.bools[d.deliverer.recv['b']])

            # 3. Single item 'b' hits MAX_SIGNALS and goes to aside (returns None) -> Recv.b cleaned up!
            for _ in range(MAX_SIGNALS):
                self.assertEqual(d.step(['b'])['key'], 'b')
                self.bools[d.signal] = False
                self.now += RETRY_SECONDS + 0.05
            writes.clear()
            self.assertIsNone(d.step(['b']))
            self.assertEqual(writes, [(d.deliverer.recv['b'], False)])
            self.assertFalse(self.bools[d.deliverer.recv['b']])

    def test_stale_recv_cleared_before_signaling_next_item(self):
        d = self.delivery()
        writes = []

        def write(live, key, value):
            writes.append((key, value))
            self.bools[key] = value

        with patch('oot_rando.tracker.live_memory.set_bool_in', side_effect=write):
            for _ in range(MAX_SIGNALS):
                self.assertEqual(d.step(['a', 'b'])['key'], 'a')
                self.bools[d.signal] = False
                self.now += RETRY_SECONDS + 0.1
            writes.clear()
            self.assertEqual(d.step(['a', 'b'])['key'], 'b')
            self.assertEqual(writes, [
                (d.deliverer.recv['a'], False),
                (d.deliverer.recv['b'], True),
                (d.signal, True),
            ])

    def test_rapid_multi_item_delivery_on_025s_ticks(self):
        d = self.delivery(records=RECORDS)
        delivered = []

        def write(live, key, value):
            self.bools[key] = value

        with patch('oot_rando.tracker.live_memory.set_bool_in', side_effect=write):
            keys = ['a', 'b', 'c', 'd']
            for expected in keys:
                rec = d.step(keys)
                self.assertEqual(rec['key'], expected)
                delivered.append((round(self.now, 2), rec['key']))
                # Game consumes non-blocking DefaultBootEvent within a frame (~16ms)
                self.bools[d.signal] = False
                self.bools[d.deliverer.recv[expected]] = False
                self.bools[d.deliverer.got[expected]] = True
                self.now += 0.25
            self.assertIsNone(d.step(keys))
            self.assertEqual(d.waiting, 0)
        self.assertEqual(delivered, [(0.0, 'a'), (0.25, 'b'), (0.5, 'c'), (0.75, 'd')])

    def test_partial_write_failure_can_be_retried(self):
        from oot_rando.tracker.live_memory import LiveUnavailable
        d = self.delivery()

        def write(live, key, value):
            if key == d.signal:
                raise LiveUnavailable('interrupted')
            self.bools[key] = value

        with patch('oot_rando.tracker.live_memory.set_bool_in', side_effect=write):
            self.assertIsNone(d.step(['a']))
        self.now += RETRY_SECONDS + 0.1
        with patch('oot_rando.tracker.live_memory.set_bool_in') as write:
            self.assertEqual(d.step(['a'])['key'], 'a')
            self.assertEqual(write.call_count, 2)

    def test_missing_got_or_signal_flag_reports_status_warning(self):
        d = self.delivery()
        del self.bools[d.deliverer.got['a']]
        self.assertIsNone(d.step(['a']))
        self.assertIn('missing mailbox flags', d.status)

        d2 = self.delivery()
        del self.bools[d2.signal]
        self.assertIsNone(d2.step(['a']))
        self.assertIn('missing in save', d2.status)


class FakeSocket:
    def __init__(self):
        self.inbox = queue.Queue()
        self.sent = []

    def push(self, *packets):
        self.inbox.put(json.dumps(list(packets)))

    def recv(self, timeout=None):
        try:
            return self.inbox.get(timeout=min(timeout or 0.05, 0.05))
        except queue.Empty:
            raise TimeoutError from None

    def send(self, text):
        self.sent.extend(json.loads(text))

    def close(self):
        pass


class ClientWakeAndPacingTests(unittest.TestCase):
    def test_deliver_wake_signals_immediately_and_logs_8s_aside(self):
        key_a = record_key('Ami', 'Chest A')
        key_b = record_key('Ami', 'Chest B')
        manifest = {
            'archipelago': {'slot_name': 'Moi', 'location_ids': {'A#1': 11}},
            'settings': {'archipelago': {'seed_key': 'key-1'}},
        }
        socket = FakeSocket()
        step_times = []
        stuck_queue = [[{'item': 'Kokiri Sword', 'player': 'Ami'}]]

        class FakeDelivery:
            def __init__(self):
                self.waiting = 0
                self.status = 'idle'
                self.given = []
                self.deliverer = SimpleNamespace(
                    take_stuck=lambda: stuck_queue.pop(0) if stuck_queue and self.given else [])

            def step(self, keys):
                remaining = [k for k in keys if k not in self.given]
                self.waiting = len(remaining)
                if not remaining:
                    return None
                picked = remaining[0]
                self.given.append(picked)
                self.waiting = len(remaining) - 1
                step_times.append((time.monotonic(), picked))
                return {'key': picked, 'item': f'Item-{picked[:4]}', 'player': 'Ami'}

        delivery = FakeDelivery()
        client = ap.ArchipelagoClient(manifest, 'localhost:38281', connect=lambda url, **kw: socket, delivery=delivery)
        self.addCleanup(client.stop)
        client.start()
        socket.push(
            {'cmd': 'RoomInfo', 'seed_name': 'S', 'games': ['APQuest', GAME]},
            {'cmd': 'Connected', 'team': 0, 'slot': 1, 'checked_locations': [], 'missing_locations': [11],
             'slot_data': {'seed_key': 'key-1'},
             'players': [{'team': 0, 'slot': 1, 'alias': 'Moi', 'name': 'Moi'},
                         {'team': 0, 'slot': 2, 'alias': 'Ami', 'name': 'Ami'}],
             'slot_info': {'1': {'name': 'Moi', 'game': GAME, 'type': 1},
                           '2': {'name': 'Ami', 'game': 'APQuest', 'type': 1}}},
            {'cmd': 'DataPackage', 'data': {'games': {
                GAME: {'item_name_to_id': {'Bow': 7}, 'location_name_to_id': {}},
                'APQuest': {'item_name_to_id': {}, 'location_name_to_id': {'Chest A': 50, 'Chest B': 51}}}}},
        )
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not client.connected:
            time.sleep(0.01)
        self.assertTrue(client.connected)
        # Let _deliver_loop park in its 1.0s idle wait.
        time.sleep(0.08)

        sent_at = time.monotonic()
        socket.push({'cmd': 'ReceivedItems', 'index': 0, 'items': [
            {'item': 7, 'location': 50, 'player': 2, 'flags': 1},
            {'item': 7, 'location': 51, 'player': 2, 'flags': 1},
        ]})

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and len(step_times) < 2:
            time.sleep(0.01)

        self.assertEqual([k for _, k in step_times], [key_a, key_b])
        # First item wakes immediately via _deliver_wake (well below the 1.0s idle poll!).
        self.assertLess(step_times[0][0] - sent_at, 0.2)
        # Second item is paced ~0.25s after the first (~4 items/sec).
        self.assertGreaterEqual(step_times[1][0] - step_times[0][0], 0.20)
        self.assertLess(step_times[1][0] - step_times[0][0], 0.60)
        logs = '\n'.join(client.log)
        self.assertIn('tried again in 8s.', logs)
        self.assertNotIn('in a minute', logs)


if __name__ == '__main__':
    unittest.main()
