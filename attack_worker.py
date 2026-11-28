"""Independent timed Ctrl attack worker.

This module does not import movement or status analysis. It owns no direction
keys and consumes no screenshots.
"""

from __future__ import annotations

import logging
import random
import threading
import time
from typing import Any, Callable, Optional

from atomic_motion import AtomicMotionRunner
from combo_attack import ComboAttackPlan


LOG = logging.getLogger(__name__)

# 定时巡逻 stage of 站桩攻击: the attack gap is multiplied by this factor while the
# circuit walks/returns along the recorded route (operator request: "double the
# attack time gap on the 定时巡逻 stage").  Applies to the whole configured range,
# so a 2.00-2.10s range beats at 4.00-4.20s during that stage and returns to the
# normal range as soon as the character is back at the 桩.
STATIONARY_PATROL_ATTACK_GAP_FACTOR = 2.0


class AttackWorker(threading.Thread):
    """Tap the attack key on a monotonic timer, except during climb input.

    ``enabled`` (default True) can be flipped live from the UI: when False
    the timer keeps running but no key is ever sent.  ``attack_min_interval``
    / ``attack_max_interval`` and ``attack_key`` are plain attributes the UI
    can also update live.

    The fixed attack NEVER pauses the patrol walk: the character attacks
    while walking (normal MapleStory behavior).  Publishing an attack-active
    window here made the movement worker stop every attack - with a fast
    interval the character crawled and looked stuck at the platform edge.
    """

    def __init__(
        self,
        key_sender: Any,
        stop_event: threading.Event,
        attack_interval: float = 3.0,
        *,
        attack_key: str = "ctrl",
        climbing_active_event: Optional[threading.Event] = None,
        automation_active_event: Optional[threading.Event] = None,
        initial_offset: Optional[float] = None,
        attack_jitter_seconds: float = 0.1,
        attack_max_interval: Optional[float] = None,
        motion_arbiter: Any = None,
        direction_transition_event: Optional[threading.Event] = None,
        jump_attack: bool = False,
        jump_attack_delay: float = 0.055,
        attack_resume_event: Optional[threading.Event] = None,
        attack_slot: Any = None,
        atomic_motion_runner: Optional[AtomicMotionRunner] = None,
        layer_attack_allowed_callback: Optional[Callable[[], bool]] = None,
    ) -> None:
        super().__init__(name="attack-worker", daemon=True)
        self.key_sender = key_sender
        self.stop_event = stop_event
        # The UI exposes one inclusive random range, not a base delay plus a
        # second additive "gap".  Keep the old public attributes as aliases
        # for integrations created before the range control was introduced.
        self.attack_min_interval = max(0.2, float(attack_interval))
        legacy_maximum = self.attack_min_interval + max(
            0.0, float(attack_jitter_seconds),
        )
        self.attack_max_interval = max(
            self.attack_min_interval,
            float(legacy_maximum if attack_max_interval is None
                  else attack_max_interval),
        )
        self.attack_interval = self.attack_min_interval
        self.attack_jitter_seconds = (
            self.attack_max_interval - self.attack_min_interval
        )
        self.attack_key = str(attack_key).casefold()
        scan_map = getattr(key_sender, "_SCAN", None)
        if scan_map is not None and self.attack_key not in scan_map:
            LOG.warning("unsupported attack key %r; falling back to 'ctrl'",
                        attack_key)
            self.attack_key = "ctrl"
        self.enabled = True
        self.climbing_active_event = climbing_active_event
        self.automation_active_event = automation_active_event
        # Optional MotionArbiter: while jump/buff events are queued or
        # executing (their action motion is playing) the attack is deferred
        # until the arbiter is idle, so attack motion cannot swallow them.
        self.motion_arbiter = motion_arbiter
        # A patrol endpoint reversal reserves a brief neutral/settle window.
        # Fixed attacks inside that window can make Maple ignore the newly
        # pressed opposite direction.
        self.direction_transition_event = direction_transition_event
        # 跳跃攻击 mode: every cadence beat emits a bundle - jump (Alt) first,
        # then the attack key ``jump_attack_delay`` (default 55ms) later. The
        # jump belongs to the attack bundle in this mode, so NO jump event is
        # registered into the motion-arbiter queue.
        self.jump_attack = bool(jump_attack)
        self.jump_attack_delay = max(0.0, float(jump_attack_delay))
        self.jump_counterattack_enabled = False
        self.jump_counterattack_chance_percent = 100.0
        # Delivery is selected by the shared UI group: stand, jump, charge,
        # or none.  A charge owns only its combat key; patrol Left/Right stays
        # outside this lane.
        self.attack_delivery = "stand"
        self.charge_min_seconds = 0.5
        self.charge_max_seconds = 0.5
        # Raised by stand-still recovery after its exclusive off-layer/far-X
        # phase ends.  A skipped beat must not impose another whole attack
        # interval before the first near-anchor attack can fire.
        self.attack_resume_event = attack_resume_event
        # A one-use key replacement shared with stationary recovery.  It does
        # not schedule an attack; it only changes the key for an approved
        # cadence beat, so a hit cannot race a movement correction.
        self.attack_slot = attack_slot
        # The sequence runner owns Alt -> airborne gap -> attack as one
        # combat-lane transaction.  This worker still owns the existing
        # MotionArbiter attack lease around that call; the sequence is not a
        # second queued arbiter motion and never touches patrol Left/Right.
        self.atomic_motion_runner = atomic_motion_runner
        # 跑花模式 keeps ordinary patrol movement intact, but permits this
        # worker's combat cadence only on the confirmed first layer.  The
        # callback belongs to MovementWorker, which owns layer recognition;
        # this worker merely asks the gate at the moment a beat is due.
        self.layer_attack_only = False
        self.layer_attack_allowed_callback = layer_attack_allowed_callback
        # Recovery gate: unlike the 跑花 layer gate this one is ALWAYS consulted.
        # The operator's rule (2026-11-18): while the client is trying to get back
        # to a normal floor (未解析楼层 changing layer), pause attacking - BOTH 跳打
        # and 站打.  The Alt+Down / Direction+Down chords share the Alt key with the
        # 跳打 beat and a beat in the middle of a hold cancels it.
        self.recovery_block_callback: Optional[Callable[[], bool]] = None
        self._recovery_block_logged = False
        # 站桩攻击 only.  In stand-still mode the anchor correction and 小碎步
        # carry their own attack as the beat itself, so the cadence must not add
        # a second one right after them (see ``spacing_wait_seconds``).  On
        # patrol the cadence is the primary attack source and 小碎步/被撞反击 are
        # deliberate extras, so their attacks must never push the cadence later
        # - the operator's patrol log showed the 2.50s cadence losing a beat to
        # a 小碎步 attack and the character then walking an abnormally long
        # stretch before its own attack.
        self.stationary_mode = False
        # 定时巡逻 (the timed patrol circuit of 站桩攻击) doubles the attack gap
        # while it runs.  The stage itself lives in MovementWorker, so this is a
        # probe rather than a copy of the flag: the operator's rule is "on the
        # 定时巡逻 stage double the attack gap", and a duplicated boolean would
        # drift apart from the stage that actually owns the route.
        self.stationary_patrol_stage_probe: Optional[Callable[[], bool]] = None
        self.exp_stall_paused = False
        # The scale the next delay was actually built with, so a stage change is
        # reported once instead of on every beat.
        self._attack_gap_scale_applied: float = 1.0
        # The optional sequence planner is deliberately separate from this
        # worker: it only selects a key for an already-approved cadence beat.
        self.combo_attack = ComboAttackPlan()
        self.initial_offset = (
            self.attack_min_interval / 2.0
            if initial_offset is None else max(0.0, initial_offset)
        )

    def set_layer_attack_gate(
        self, enabled: bool, callback: Optional[Callable[[], bool]] = None,
    ) -> None:
        """Set the optional movement-owned layer gate for cadence attacks.

        A missing or failing callback is deliberately fail-closed while the
        gate is active: running on an unconfirmed layer must not attack.
        """

        self.layer_attack_only = bool(enabled)
        if callback is not None:
            self.layer_attack_allowed_callback = callback

    def stop_for_abnormal(self, event_type: str) -> None:
        """Stop future combat beats without touching non-combat workers."""

        self.enabled = False
        runner = self.atomic_motion_runner
        interrupt = getattr(runner, "interrupt_charge", None)
        if callable(interrupt):
            try:
                interrupt()
            except Exception:
                LOG.warning("abnormal attack charge interrupt failed", exc_info=True)
        LOG.warning("ATTACK STOPPED: abnormal event=%s", event_type)

    def set_exp_stall_paused(self, paused: bool) -> None:
        """Pause cadence beats without disabling the worker permanently."""
        self.exp_stall_paused = bool(paused)

    def set_recovery_block_gate(
        self, callback: Optional[Callable[[], bool]] = None,
    ) -> None:
        """Attach the movement-owned gate that pauses EVERY attack mode.

        ``True`` means "the layer recovery owns the input right now": the cadence
        beat is dropped, so 跳打 (Alt -> gap -> attack) and 站打 both stand down
        until the floor is resolved.  A missing callback never blocks anything.
        """

        self.recovery_block_callback = callback

    def _recovery_blocked(self) -> bool:
        callback = self.recovery_block_callback
        if not callable(callback):
            return False
        try:
            return bool(callback())
        except Exception:  # noqa: BLE001 - a broken gate must not stop attacks
            LOG.debug("recovery block gate failed", exc_info=True)
            return False

    def _layer_attack_allowed(self) -> bool:
        if not self.layer_attack_only:
            return True
        callback = self.layer_attack_allowed_callback
        if not callable(callback):
            return False
        try:
            return bool(callback())
        except Exception:
            LOG.exception("跑花模式 layer gate failed; suppressing attack")
            return False

    def set_key(self, key: str) -> bool:
        """Validate + apply a new attack key; False when unsupported."""

        scan_map = getattr(self.key_sender, "_SCAN", None)
        key = str(key).casefold()
        if key == "-":
            self.attack_key = key
            return True
        if scan_map is not None and key not in scan_map:
            return False
        self.attack_key = key
        return True

    def set_combo_attack(
        self, enabled: bool, slots: object, *, order: int = 0,
    ) -> None:
        """Apply a UI combo plan after rejecting unsupported non-empty keys.

        ``order`` is the 组合攻击 order mode: 0 plays the configured run order,
        1 shuffles the order of one round (the runs and their counts are
        unchanged).  It is passed through to ``ComboAttackPlan.configure``.
        """

        scan_map = getattr(self.key_sender, "_SCAN", None)
        sanitized = []
        for raw_slot in slots if isinstance(slots, (list, tuple)) else ():
            slot = dict(raw_slot) if isinstance(raw_slot, dict) else {}
            raw_key = str(slot.get("key", "-")).strip().casefold()
            if raw_key not in ("", "-", "none", "null"):
                if scan_map is not None and raw_key not in scan_map:
                    LOG.warning("combo attack key %r unsupported; using idle beat", raw_key)
                    raw_key = "-"
            slot["key"] = raw_key
            sanitized.append(slot)
        self.combo_attack.configure(bool(enabled), sanitized, order=order)

    def attack_once(self, attack_key: Optional[str] = None) -> bool:
        """Send a game-recognizable short attack press; never move.

        A zero-duration down/up pair is visible in the debug log but can be
        ignored by MapleStory between input polls.  Prefer the key sender's
        normal ``tap`` method, which holds the scan code for 25 ms just like
        the reliable potion input path.

        In 跳跃攻击 mode the beat is a bundle: Alt for 45ms, then 55ms of
        airborne gap, then the configured attack key.  The attack therefore
        begins 100ms after Alt-down.
        """

        key = self.attack_key if attack_key is None else attack_key
        delivery = str(getattr(self, "attack_delivery", "stand")).casefold()
        if key == "-" or delivery == "none":
            return False
        runner = self.atomic_motion_runner
        if runner is not None:
            return runner.execute_combat_attack(
                key,
                jump_attack_enabled=self.jump_attack,
                jump_counterattack_enabled=self.jump_counterattack_enabled,
                jump_counterattack_chance_percent=self.jump_counterattack_chance_percent,
                charge_attack_enabled=delivery == "charge",
                charge_hold_seconds=random.uniform(
                    self.charge_min_seconds, self.charge_max_seconds,
                ),
                allowed=self._combat_input_allowed,
                label="fixed-cadence",
            )

        # Compatibility path for integrations that have not supplied the
        # atomic runner yet.
        if delivery == "charge":
            key_down = getattr(self.key_sender, "key_down", None)
            key_up = getattr(self.key_sender, "key_up", None)
            if not callable(key_down) or not callable(key_up):
                return False
            if key_down(key, owner="charge") is False:
                return False
            try:
                duration = random.uniform(
                    self.charge_min_seconds, self.charge_max_seconds,
                )
                return not self.stop_event.wait(max(0.1, duration))
            finally:
                key_up(key, owner="charge")
        if self.jump_attack:
            tap = getattr(self.key_sender, "tap", None)
            if not callable(tap):
                return False
            if tap("alt") is False:
                return False
            if self.stop_event.wait(self.jump_attack_delay):
                # Stopping mid-bundle: skip the attack half.
                return False
            attack_tap = getattr(self.key_sender, "tap_attack", None)
            if not callable(attack_tap):
                attack_tap = tap
            return attack_tap(key) is not False

        # A real WindowKeySender offers the paired two-line attack lifecycle
        # logger.  Small test/dry-run senders may only implement ``tap``;
        # retain that compatible fallback without changing their behaviour.
        tap = getattr(self.key_sender, "tap_attack", None)
        if not callable(tap):
            tap = getattr(self.key_sender, "tap", None)
        if callable(tap):
            return tap(key) is not False

        key_down = getattr(self.key_sender, "key_down", None)
        key_up = getattr(self.key_sender, "key_up", None)
        if key_down is not None and key_up is not None:
            claimed = key_down(key) is not False
            if not claimed:
                return False
            return key_up(key) is not False
        return False

    def _combat_input_allowed(self) -> bool:
        """Whether a currently running combat bundle may complete safely."""

        if not self.enabled or self.exp_stall_paused or self.stop_event.is_set():
            return False
        if (self.automation_active_event is not None
                and not self.automation_active_event.is_set()):
            return False
        if not self._layer_attack_allowed():
            return False
        if self._recovery_blocked():
            return False
        return not (
            self.climbing_active_event is not None
            and self.climbing_active_event.is_set()
        )

    def next_delay(self) -> float:
        """Return the next delay sampled from the configured inclusive range.

        While the 定时巡逻 stage of 站桩攻击 owns movement the whole range is
        multiplied by ``STATIONARY_PATROL_ATTACK_GAP_FACTOR`` (2x).  The stage
        walks the recorded patrol route away from the 桩, where the operator
        wants the cadence spread out instead of running at the same gap the
        stationary attack uses.
        """

        scale = self._attack_gap_scale()
        minimum = max(0.05, float(self.attack_min_interval))
        maximum = max(minimum, float(self.attack_max_interval))
        if scale != 1.0:
            minimum *= scale
            maximum = max(minimum, maximum * scale)
        if scale != self._attack_gap_scale_applied:
            self._attack_gap_scale_applied = scale
            LOG.info(
                "attack gap %s for the 定时巡逻 stage: %.2f-%.2fs -> %.2f-%.2fs "
                "(x%.1f)",
                "doubled" if scale > 1.0 else "restored",
                self.attack_min_interval, self.attack_max_interval,
                minimum, maximum, scale,
            )
        return random.uniform(minimum, maximum)

    def _attack_gap_scale(self) -> float:
        """Interval multiplier for the current mode/stage, 1.0 when normal.

        Fail-soft: a probe that raises (a worker shutting down mid-beat) must
        never stop the cadence, so the ordinary gap is used instead.
        """

        probe = self.stationary_patrol_stage_probe
        if probe is None or not self.stationary_mode:
            return 1.0
        try:
            active = bool(probe())
        except Exception:  # noqa: BLE001 - never break the cadence
            LOG.debug("stationary patrol stage probe failed", exc_info=True)
            return 1.0
        return STATIONARY_PATROL_ATTACK_GAP_FACTOR if active else 1.0

    def spacing_wait_seconds(self) -> Optional[float]:
        """How long this beat must still wait to keep the attack spacing.

        站桩攻击 only (``stationary_mode``).  There the anchor correction walks
        back and taps the attack that belongs to its own motion, and 小碎步
        carries a middle attack, so that motion IS the beat: firing a cadence
        beat right after it is the second, quick attack the operator reported
        ("he went back to the 桩 and then attacked twice"), and the beat is
        rescheduled a full interval after that attack instead.

        On patrol those same motions are deliberate *extras* beside the fixed
        cadence, so this returns ``None`` and their attacks never push the
        cadence later.  ``None`` means the spacing is satisfied and the beat may
        fire.

        Measured from ``last_attack_at()`` (any owner) rather than from "did an
        attack appear while we waited": the correction taps before the arbiter
        sets its own busy window, so a beat that comes due just after that tap
        would otherwise see the attack as already accounted for and fire the
        moment the window expired.
        """

        if self.motion_arbiter is None or not self.stationary_mode:
            return None
        since_last_attack = time.monotonic() - self.motion_arbiter.last_attack_at()
        minimum = max(0.2, float(self.attack_min_interval))
        if since_last_attack >= minimum:
            return None
        return minimum - since_last_attack

    def run(self) -> None:
        LOG.info("attack worker started offset=%.3fs range=%.3f-%.3fs key=%s "
                 "enabled=%s",
                 self.initial_offset, self.attack_min_interval,
                 self.attack_max_interval, self.attack_key,
                 self.enabled)
        next_attack = time.monotonic() + self.initial_offset
        while not self.stop_event.is_set():
            while not self.stop_event.is_set():
                resume = self.attack_resume_event
                if resume is not None and resume.is_set():
                    resume.clear()
                    next_attack = time.monotonic()
                    LOG.info("attack cadence resumed immediately after stand-still recovery")
                    break
                remaining = next_attack - time.monotonic()
                if remaining <= 0.0:
                    break
                # The dedicated event keeps this responsive without a second
                # worker or coupling normal attack cadence to movement frames.
                self.stop_event.wait(min(0.05, remaining))
            if self.stop_event.is_set():
                break
            # A beat must also keep a full interval after an attack another
            # owner made.  The 站桩 correction walks back and taps the attack
            # that belongs to its own motion, and 小碎步 carries a middle
            # attack; the operator's field report is the cadence landing its
            # catch-up beat a fraction of a second after one of those ("he went
            # back to the 桩 and then attacked twice").  A motion that only
            # moved (a buff, a jump) still keeps the ordinary catch-up beat,
            # which must not cost a whole interval after stand-still recovery.
            spacing_wait = self.spacing_wait_seconds()
            if spacing_wait is not None:
                LOG.info(
                    "attack beat rescheduled: the last attack was %.2fs ago "
                    "(a 站桩 correction or 小碎步 that carried its own attack); "
                    "the next beat keeps a full %.2fs away",
                    self.attack_min_interval - spacing_wait,
                    self.attack_min_interval,
                )
                next_attack = time.monotonic() + spacing_wait
                continue
            can_fire = self.enabled and not self.exp_stall_paused
            attack_lease = False
            charge_lease = False
            handoff_deferred = False
            selected_key: Optional[str] = None
            combo_key_replaced = False
            if can_fire and (self.automation_active_event is not None
                    and not self.automation_active_event.is_set()):
                can_fire = False
            if can_fire and (self.climbing_active_event is not None
                    and self.climbing_active_event.is_set()):
                LOG.info("attack skipped: movement recovery/action input is active")
                can_fire = False
            if (can_fire and self.direction_transition_event is not None
                    and self.direction_transition_event.is_set()):
                LOG.info("attack skipped: patrol direction handoff is active")
                can_fire = False
                handoff_deferred = True
            if can_fire and not self._layer_attack_allowed():
                # The patrol route continues as normal on upper layers; only
                # this cadence beat is suppressed until MovementWorker has a
                # fresh, confirmed layer1 reading.
                can_fire = False
            if can_fire and self._recovery_blocked():
                # 未解析楼层 is changing layer: the chords own Alt, so hold every
                # attack mode (跳打 and 站打) until the floor is resolved.  One line
                # per episode, not one per beat.
                if not self._recovery_block_logged:
                    self._recovery_block_logged = True
                    LOG.info(
                        "attack paused: the layer recovery owns the input "
                        "(resuming when the floor is resolved)"
                    )
                can_fire = False
            elif self._recovery_block_logged:
                self._recovery_block_logged = False
                LOG.info("attack resumed: the layer recovery is over")
            if can_fire:
                # Advance only for a beat that passed all non-arbiter gates.
                # A null combo run deliberately consumes this beat without
                # reserving motion input or emitting a key.
                delivery = str(getattr(self, "attack_delivery", "stand")).casefold()
                if self.attack_key == "-" or delivery == "none":
                    # A literal '-' is the only visible no-attack setting.
                    # Do not let an old enabled combo plan substitute a key.
                    can_fire = False
                else:
                    normal_key = self.combo_attack.peek_key(self.attack_key)
                if can_fire and normal_key is None:
                    self.combo_attack.consume()
                    LOG.info("combo attack idle beat")
                    can_fire = False
                elif can_fire and (delivery
                      == "none" or str(normal_key).casefold() == "-"):
                    # A '-' fixed key is the durable no-attack setting.  Do
                    # not consume combo slots or reserve action input for it.
                    can_fire = False
            reschedule_after_wait: Optional[float] = None
            if can_fire and self.motion_arbiter is not None:
                # Reservation is deliberately atomic.  Checking idle and
                # tapping separately allowed a queued 小碎步 to start between
                # those operations, so a directional sequence could overlap
                # the attack animation.  One lease owns this whole tap.
                delivery = str(getattr(self, "attack_delivery", "stand")).casefold()
                begin = (self.motion_arbiter.try_begin_charge
                         if delivery == "charge"
                         else self.motion_arbiter.try_begin_attack)
                charge_lease = delivery == "charge"
                attack_lease = begin()
                if not attack_lease:
                    self.motion_arbiter.wait_until_idle()
                    # The motion we just waited for may have attacked as part
                    # of its own work (the 站桩 correction taps its attack at
                    # the end of its walk back).  That attack has now spent
                    # this beat, so it is rescheduled instead of firing a
                    # second attack a fraction of a second later.
                    reschedule_after_wait = self.spacing_wait_seconds()
                    attack_lease = bool(
                        reschedule_after_wait is None
                        and self.enabled and not self.exp_stall_paused
                        and begin()
                    )
                can_fire = attack_lease
                if can_fire and (self.automation_active_event is not None
                        and not self.automation_active_event.is_set()):
                    can_fire = False
                if can_fire and (self.climbing_active_event is not None
                        and self.climbing_active_event.is_set()):
                    LOG.info("attack skipped: movement recovery/action input is active")
                    can_fire = False
            if not can_fire and attack_lease and self.motion_arbiter is not None:
                # A Stop/climb edge may happen directly after reservation.
                # Always return it, otherwise motion input would stay blocked.
                if charge_lease:
                    self.motion_arbiter.finish_charge(False)
                else:
                    self.motion_arbiter.finish_attack(False)
                attack_lease = False
            if reschedule_after_wait is not None:
                LOG.info(
                    "attack beat rescheduled: the motion it waited for attacked "
                    "on its own (a 站桩 correction or 小碎步 carries its own "
                    "attack); the next beat keeps a full %.2fs away",
                    self.attack_min_interval,
                )
                next_attack = time.monotonic() + reschedule_after_wait
                continue
            if can_fire:
                # The one-use replacement belongs to the beat that really
                # attacks.  Claiming it before the lease let a deferred beat
                # hold the 被撞反击 key while the correction - which taps first,
                # as part of its own motion - used the ordinary key instead.
                slot = self.attack_slot
                consume_with_source = getattr(slot, "consume_with_source", None)
                if callable(consume_with_source):
                    selected_key, combo_key_replaced = consume_with_source(normal_key)
                else:
                    # Backwards-compatible slot implementations cannot say
                    # whether they replaced the normal key.  Preserve their
                    # prior delivery behaviour; the built-in AttackSlot uses
                    # the source-aware path above.
                    consume = getattr(slot, "consume", None)
                    selected_key = (
                        consume(normal_key) if callable(consume) else normal_key
                    )
            if can_fire:
                sent = False
                try:
                    sent = self.attack_once(selected_key)
                    # A combo run represents successful sends of its own
                    # configured key.  Do not burn an occurrence when input
                    # was refused/cancelled, or when 被撞反击 replaced this
                    # cadence beat with its separate counterattack key.
                    if sent and not combo_key_replaced:
                        self.combo_attack.consume()
                finally:
                    if self.motion_arbiter is not None and attack_lease:
                        if charge_lease:
                            self.motion_arbiter.finish_charge(sent)
                        else:
                            self.motion_arbiter.finish_attack(sent)
            if handoff_deferred:
                # A route endpoint turn deliberately reserves a short window
                # around Left-up -> Right-down (or the reverse).  Treating a
                # beat that lands in that window as a completed attack used to
                # lose a whole configured interval, creating the visible
                # ~2-second no-attack pause at every turn.  Wait quietly for
                # the handoff owner to clear its reservation, then retry now.
                while (not self.stop_event.is_set()
                       and self.direction_transition_event is not None
                       and self.direction_transition_event.is_set()):
                    self.stop_event.wait(0.02)
                next_attack = time.monotonic()
                continue
            # The random component is additive only: attack + random_gap.
            next_attack = time.monotonic() + self.next_delay()
        LOG.info("attack worker stopped")


__all__ = ["AttackWorker", "STATIONARY_PATROL_ATTACK_GAP_FACTOR"]
