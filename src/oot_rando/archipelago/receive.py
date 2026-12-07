"""Handing the items of other worlds to the running game (``patching.ap_mailbox``).

The client signals one item at a time (~4 items/sec while active): it sets the item's
``RandoAP.Recv.<key>`` Bool in the game's memory, then pulses the shared
``RandoAP.Pending`` Bool. ``Sequence/MainUpdate`` requests ``RandoAP_Dispatch`` and
clears ``Pending``; the dispatcher grants any pending item, opens its non-blocking HUD
toast, sets its saved ``RandoAP.Got.<key>`` Bool, and clears ``Recv.<key>``.

Until ``Got`` is true the item remains pending:
* if ``MainUpdate`` dropped the event (``Pending == False`` while ``Recv == True`` and
  ``Got == False``), the item is re-pulsed after ``RETRY_SECONDS`` (1.5s);
* if ``RandoAP.Pending`` itself stays stuck ``True`` for ``RETRY_SECONDS`` without
  ``Got`` advancing, ``LiveDelivery`` clears ``Pending`` to ``False`` so the next tick
  re-pulses a fresh rising edge instead of wedging forever;
* any stale ``Recv.<key> == True`` whose ``Got.<key>`` is already ``True`` (or orphaned
  when idle) is proactively cleared in live memory;
* an item still unconsumed after ``MAX_SIGNALS`` attempts is set aside for
  ``ASIDE_SECONDS`` (8.0s) so items behind it are never blocked.

Only while the running game carries this seed's marker (a save of this seed is
loaded). Memory access: ``tracker.live_memory`` (Hookshot or a yuzu-family emulator).
"""
import time

from oot_rando.patching.ap_mailbox import SIGNAL, record_key
from oot_rando.patching.soul_adapter import murmur3
from oot_rando.pc_port import game_folder
from oot_rando.randomizer.randomizer_core import save_marker

RETRY_SECONDS = 1.5
# One item that never arrives must not hold back the ones after it: after this many
# signals without Got, it goes behind the others and is retried after ASIDE_SECONDS.
MAX_SIGNALS = 6
ASIDE_SECONDS = 8.0


class Deliverer:
    """Which item to signal now (pure: no game access)."""

    def __init__(self, records, hash_of):
        self.records = {r['key']: r for r in records}
        self.recv = {key: hash_of(r['recv']) for key, r in self.records.items()}
        self.got = {key: hash_of(r['got']) for key, r in self.records.items()}
        self.in_flight, self.sent_at = None, 0.0
        self.signals = {}
        self.aside = {}              # key -> time it may be signalled again
        self.newly_stuck = []

    def pending(self, keys, bools):
        """Keys received from the server that the game does not hold yet (server order)."""
        seen, result = set(), []
        for key in keys:
            if key in self.records and key not in seen and bools.get(self.got[key]) is False:
                seen.add(key)
                result.append(key)
        return result

    @property
    def stuck(self):
        """Keys set aside (they go behind the others, retried later)."""
        return list(self.aside)

    def _set_aside(self, key, now):
        self.aside[key] = now + ASIDE_SECONDS
        self.signals[key] = 0
        self.newly_stuck.append(key)
        if self.in_flight == key:
            self.in_flight = None

    def step(self, keys, bools, now):
        """Key to signal now, or None. ``bools``: the game's {hash: value}."""
        pending = self.pending(keys, bools)
        for key in [k for k in self.aside if k not in pending]:
            del self.aside[key]      # handed over after all
        for key in [k for k in self.signals if k not in pending]:
            del self.signals[key]
        if self.in_flight not in pending:
            self.in_flight = None
        if not pending:
            return None
        if self.in_flight is not None and now - self.sent_at < RETRY_SECONDS:
            return None
        # One signal at a time: an unmasked Recv still set means a sequence has not
        # started yet; a second signal would race it.
        if any(bools.get(self.recv[key]) is True for key in pending):
            return None
        ready = ([k for k in pending if k not in self.aside]
                 + [k for k in pending if k in self.aside and now >= self.aside[k]])
        if not ready:
            return None
        head = ready[0]
        if self.signals.get(head, 0) >= MAX_SIGNALS:
            self._set_aside(head, now)
            return self.step(keys, bools, now)
        self.aside.pop(head, None)
        self.signals[head] = self.signals.get(head, 0) + 1
        self.in_flight, self.sent_at = head, now
        return head

    def take_stuck(self):
        """Records set aside since the last call (to report once)."""
        taken, self.newly_stuck = self.newly_stuck, []
        return [self.records[key] for key in taken]


def received_keys(entries, slot, player_name, location_name):
    """Record keys of received items found at a location, in server order.

    Items found in this world count too: they have no record (the game gives them
    itself) and :class:`Deliverer` ignores them. ``slot``: unused, kept for callers.
    ``entries``: NetworkItem dicts; ``player_name(slot)``, ``location_name(location, slot)``.
    """
    keys = []
    for entry in entries:
        finder = entry.get('player')
        if entry.get('location', -1) < 0:
            continue
        keys.append(record_key(player_name(finder), location_name(entry['location'], finder)))
    return keys


def running_game_hint(live):
    """`` (running game: <folder>)`` for a PC port, so that a seed installed in another build's
    mods folder shows (Longshot keeps one folder per version), else ''."""
    image = getattr(getattr(live, 'memory', None), 'image', '')
    folder = game_folder(image) if image else None
    return f' (running game: {folder})' if folder else ''


class LiveDelivery:
    """Deliverer bound to the running game (``set`` and ``snapshot`` from live_memory)."""

    def __init__(self, manifest, live=None, clock=time.monotonic):
        mailbox = ((manifest.get('skips') or {}).get('ap_mailbox') or {})
        self.records = mailbox.get('items', [])
        self.signal = murmur3(mailbox.get('signal') or SIGNAL)
        self.marker = murmur3(save_marker(manifest))
        self.deliverer = Deliverer(self.records, murmur3)
        self.live, self.clock = live, clock
        self.status, self.waiting = '', 0
        self._pending_since = None
        self._pending_got = frozenset()

    def step(self, keys):
        """One delivery turn. Returns the record signalled, or None."""
        from oot_rando.tracker.live_memory import LiveGameData, LiveUnavailable, set_bool_in
        if not self.records:
            self.waiting = 0
            self.status = 'this seed receives no item from other worlds'
            return None
        if self.live is None:
            self.live = LiveGameData()
        try:
            bools = dict(self.live.snapshot()['bool'])
        except LiveUnavailable as error:
            self.waiting = 0
            self.status = 'game not reachable (' + str(error) + ')'
            return None
        if bools.get(self.marker) is not True:
            self.waiting = 0
            self._pending_since = None
            self._pending_got = frozenset()
            self.status = 'no save of this seed loaded' + running_game_hint(self.live)
            return None

        now = self.clock()
        current_got = frozenset(k for k, flag in self.deliverer.got.items() if bools.get(flag) is True)

        # Proactively clean up any Recv.<k> == True whose Got.<k> is already True,
        # even when step() will return None.
        completed_recv = [k for k, flag in self.deliverer.recv.items()
                          if bools.get(flag) is True and k in current_got]
        if completed_recv:
            try:
                for k in completed_recv:
                    set_bool_in(self.live, self.deliverer.recv[k], False)
                    bools[self.deliverer.recv[k]] = False
            except LiveUnavailable as error:
                self.status = 'cannot signal the item (' + str(error) + ')'
                return None

        self.waiting = len(self.deliverer.pending(keys, bools))
        missing_flags = [k for k in keys if k in self.deliverer.records and self.deliverer.got[k] not in bools]
        if self.signal not in bools:
            self.status = 'mailbox signal flag missing in save: rebuild/reinstall the mod'
            return None

        # Stuck RandoAP.Pending == True recovery: if Pending remains True for
        # >= RETRY_SECONDS without Got advancing, clear it to False so the next
        # tick creates a fresh rising edge for MainUpdate's BoolSelector.
        if bools.get(self.signal) is True:
            if self._pending_since is None or (current_got - self._pending_got):
                self._pending_since = now
                self._pending_got = current_got
            if now - self._pending_since >= RETRY_SECONDS:
                try:
                    set_bool_in(self.live, self.signal, False)
                except LiveUnavailable as error:
                    self.status = 'cannot signal the item (' + str(error) + ')'
                    return None
                self._pending_since = None
                self._pending_got = current_got
                self.status = 'resetting stuck game mailbox signal'
                return None
            self.status = 'waiting for the game mailbox'
            return None

        self._pending_since = None
        self._pending_got = current_got

        # Pending is False: MainUpdate either has not been signaled yet or already
        # consumed the previous request. Mask Recv flags for Deliverer so an
        # in-flight Recv.<k> == True (Got.<k> == False) aged >= RETRY_SECONDS is
        # cleanly re-pulsed (Recv.<k> = True, Pending = True).
        stale_recv = [k for k, flag in self.deliverer.recv.items() if bools.get(flag) is True]
        masked_bools = dict(bools)
        masked_bools.update({flag: False for flag in self.deliverer.recv.values()})
        key = self.deliverer.step(keys, masked_bools, now)

        if self.waiting:
            self.status = f'{self.waiting} item(s) to hand over'
        else:
            self.status = 'every received item is in game'
        if missing_flags:
            self.status += f' ({len(missing_flags)} item(s) missing mailbox flags in save: rebuild/reinstall the mod)'
        if self.deliverer.aside:
            self.status += f' ({len(self.deliverer.aside)} set aside: not taken yet, retried later)'

        if key is None:
            orphan_recv = [k for k in stale_recv if k != self.deliverer.in_flight]
            if orphan_recv:
                try:
                    for other in orphan_recv:
                        set_bool_in(self.live, self.deliverer.recv[other], False)
                except LiveUnavailable as error:
                    self.status = 'cannot signal the item (' + str(error) + ')'
            return None

        try:
            for other in stale_recv:
                if other != key:
                    set_bool_in(self.live, self.deliverer.recv[other], False)
            set_bool_in(self.live, self.deliverer.recv[key], True)
            set_bool_in(self.live, self.signal, True)
        except LiveUnavailable as error:
            self.deliverer.in_flight = None
            if self.deliverer.signals.get(key, 0) > 0:
                self.deliverer.signals[key] -= 1
            self.status = 'cannot signal the item (' + str(error) + ')'
            return None

        self._pending_since = now
        self._pending_got = current_got
        return self.deliverer.records[key]
