# -*- coding: utf-8 -*-
"""Runtime gameplay effects for all chip IDs and levels.

Single ownership: Claude's ``offline_chip_native.py`` (called from
``offline_chips.apply_loadout``) owns every native scalar property and
skill-flag dictionary.  This module never writes those fields.  It consumes
``state['local_chip_profile']`` plus Claude's explicitly pending array deltas
(``offline_chip_native.pending_array``) and exposes concrete local combat,
hearing, marking, trap, flash, fall, downed and dual-pistol callbacks.

Everything is idempotent.  This module only manages its own transient state
and the single explicitly evidenced one-handed-pistol clone.  Native-owned
arrays are never re-applied by gameplay callbacks.
"""
import copy
import sys
import time
import uuid

# Numeric bonuses are fractions: 0.10 means +10% (or -10% for reductions).
BONUS_KEYS = (
    'bullet_damage', 'vehicle_damage', 'bullet_reduction', 'explosion_damage',
    'explosion_reduction', 'explosion_falloff_reduction', 'move_speed',
    'crawl_speed', 'aim_move_speed', 'reload_speed', 'medicine_speed',
    'equipment_speed', 'revive_speed', 'breath_duration', 'breath_recovery',
    'reload_no_slow', 'carry_capacity', 'dual_spread', 'dual_recoil',
    'spread_reduction', 'aim_speed', 'fall_reduction',
    'melee_interval_reduction', 'flash_reduction',
    'horizontal_recoil_reduction', 'footstep_reduction', 'downed_damage',
    'downed_duration',
)

BOOLEAN_KEYS = (
    'dual_wield', 'radar_immune', 'thermal_immune', 'hit_feedback_hidden',
    'melee_charge', 'heartbeat_immune', 'downed_shoot', 'downed_reload',
)

# Metres (ranges) and seconds (mark durations / delays).
RANGE_KEYS = (
    'bullet_mark_seconds', 'explosion_mark_seconds', 'mine_detection_range',
    'radar_jam_range', 'thrower_mark_seconds', 'mine_delay', 'hearing_range',
)

ALL_KEYS = BONUS_KEYS + BOOLEAN_KEYS + RANGE_KEYS

NEUTRAL_PROFILE = dict((key, 0.0) for key in BONUS_KEYS + RANGE_KEYS)
NEUTRAL_PROFILE.update((key, False) for key in BOOLEAN_KEYS)

# data.skill_flag_data. Keys 19..28 are level variants whose flagType is an
# existing type with a different effectTime/effectRange.
FLAG_TYPES = {
    1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 7, 8: 8, 9: 9, 10: 10,
    11: 11, 12: 12, 13: 13, 14: 14, 15: 15, 16: 16, 17: 17, 18: 18,
    19: 4, 20: 5, 21: 17, 22: 10, 23: 18, 24: 11, 25: 13,
    26: 19, 27: 19, 28: 19,
}
FLAG_TIME = {4: 12, 5: 12, 11: 4, 13: 2, 19: 18, 20: 18, 24: 6, 25: 3}
FLAG_RANGE = {10: 6, 18: 30, 22: 12, 23: 60, 26: 10, 27: 20, 28: 30}
SYNC_ALL_FLAG_TYPES = frozenset((2, 7, 8, 9, 18))

# data.passive_skill_reverse_data flagIds by 10026..10042 and level.
SKILL_FLAGS = {
    10026: {1: (5,), 2: (4, 5), 3: (19, 20)},
    10027: {1: (6, 26), 2: (6, 27), 3: (6, 28)},
    10029: {3: (1,)},
    10030: {2: (17,), 3: (21,)},
    10031: {1: (3,), 2: (3,), 3: (3,)},
    10033: {1: (7, 9), 2: (7, 8, 9), 3: (7, 8, 9)},
    10036: {1: (12,), 2: (12,), 3: (12,)},
    10037: {1: (10,), 2: (10, 18), 3: (22, 23)},
    10038: {2: (11,), 3: (24,)},
    10039: {2: (13,), 3: (25,)},
    10040: {2: (2,), 3: (2,)},
    10041: {1: (15,), 2: (15, 16), 3: (15, 16)},
}

# Claude's adapter records array-like native deltas instead of guessing which
# of the two [1.0, 1.0] indices a gameplay system reads.  These are the only
# native values this module consumes (read-only).
ARRAY_FIELDS = {
    'breath': 'breathEnhanceRatio',
    'footstep': 'footstepsRatio',
    'recoil': 'recoilReduceRatio',
    'spread': 'weaponInstabilityReduceRatio',
}

# Native flag 3 is explicitly "can dual wield pistols". Native item slotId
# data puts pistols 10501..10505 in sidearm slots 3/4, while 10103 uses primary
# slots 1/2. Never clone a primary weapon into a second equipment slot.
DUAL_WIELD_PISTOL_IDS = frozenset((10501, 10502, 10503, 10504, 10505))
DUAL_WIELD_SOURCE_SLOT = 3
DUAL_WIELD_TARGET_SLOT = 4

# 3018 L1/L2 are generated correctly by Claude; this fallback keeps gameplay
# correct if an older generated profile with hearing_range=75 is ever loaded.
PROFILE_FIXES = {
    3018: {1: {'footstep_reduction': 0.75, 'hearing_range': 0.0},
           2: {'footstep_reduction': 0.75, 'hearing_range': 0.0}},
}


# ---- profile helpers ------------------------------------------------------
def make_profile(raw):
    """Return a neutral-safe copy of an active chip profile."""
    profile = dict(NEUTRAL_PROFILE)
    if isinstance(raw, dict):
        for key in ALL_KEYS:
            if key in raw and raw[key] is not None:
                profile[key] = raw[key]
    return profile


def effective_profile(raw):
    """Profile after known source-map corrections are applied."""
    profile = make_profile(raw)
    if not isinstance(raw, dict):
        return profile
    # Carry identity metadata; effects such as native flags need skill_ids.
    for key in ('item_id', 'level', 'skill_ids', 'name', 'desc'):
        if key in raw:
            profile[key] = raw[key]
    item_id = raw.get('item_id', 0)
    skills = raw.get('skill_ids', ()) or ()
    try:
        level = int(raw.get('level', 1) or 1)
    except (TypeError, ValueError):
        level = 1
    if (item_id == 3018 or 10040 in skills) and not profile['footstep_reduction']:
        fix = PROFILE_FIXES.get(3018, {}).get(level)
        if fix and profile['hearing_range'] == 75.0:
            profile.update(fix)
    return profile


def profile_value(profile, key):
    return effective_profile(profile).get(key, NEUTRAL_PROFILE.get(key, 0.0))


def fraction(profile, key):
    try:
        value = float(profile_value(profile, key))
    except (TypeError, ValueError):
        return 0.0
    if value != value or value in (float('inf'), float('-inf')):
        return 0.0
    return max(0.0, min(1.0, value)) if key in _CLAMPED_KEYS else max(0.0, value)


# Effects that cannot meaningfully exceed 100%: damage taken, spread, etc.
_CLAMPED_KEYS = frozenset((
    'bullet_reduction', 'explosion_reduction', 'explosion_falloff_reduction',
    'spread_reduction', 'dual_spread', 'dual_recoil', 'fall_reduction',
    'melee_interval_reduction', 'flash_reduction',
    'horizontal_recoil_reduction', 'footstep_reduction', 'reload_no_slow',
))


def enabled(profile, key):
    value = profile_value(profile, key)
    if isinstance(value, (int, float)):
        return bool(value)
    return value is True


def apply_bonus(base, value):
    return float(base) * (1.0 + fraction_value(value))


def apply_reduction(base, value):
    return float(base) * (1.0 - min(1.0, fraction_value(value)))


def fraction_value(value):
    """Non-negative numeric value; reductions clamp at the use site."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if number != number or number in (float('inf'), float('-inf')):
        return 0.0
    return max(0.0, number)


def duration_with_speed(seconds, speed_bonus):
    """Additive speed bonus: +30% speed -> /1.30 duration."""
    return max(0.0, float(seconds)) / (1.0 + max(0.0, fraction_value(speed_bonus)))


def duration_with_reduction(seconds, reduction):
    """Native attr134/135/136 semantics: -0.3 -> 70% of the base duration."""
    return max(0.0, float(seconds)) * (1.0 - min(1.0, fraction_value(reduction)))


def medicine_duration(profile, seconds, state=None):
    """Use Claude's successful attr134 factor, never the legacy rate."""
    factor = (state or {}).get('local_chip_medicine_duration')
    if factor is not None:
        try:
            return max(0.0, float(seconds)) * max(0.0, float(factor))
        except (TypeError, ValueError):
            pass
    return duration_with_reduction(seconds, profile_value(profile, 'medicine_speed'))


# ---- Claude-owned native state (read-only) --------------------------------
def _native_adapter():
    try:
        import offline_chip_native as native
    except ImportError:
        from . import offline_chip_native as native
    return native


def native_managed(state):
    """True once Claude has recorded native ownership for this state."""
    adapter = _native_adapter()
    return bool(state and state.get(adapter.STATE_KEY))


def native_scalar_value(state, field):
    """Read a Claude-applied scalar without writing or re-basing it."""
    adapter = _native_adapter()
    st = state.get(adapter.STATE_KEY) if state else None
    if not st:
        return None
    current = getattr(st.get('player'), field, None)
    if isinstance(current, (int, float)) and not isinstance(current, bool):
        return float(current)
    base = (st.get('bases') or {}).get(field)
    if isinstance(base, (int, float)) and not isinstance(base, bool):
        return float(base)
    return None


def native_scalar_owned(state, field):
    """True only when Claude actually wrote this native scalar successfully."""
    if not state:
        return False
    adapter = _native_adapter()
    applied = getattr(adapter, 'applied_scalar', None)
    if callable(applied):
        try:
            if field in (applied(state) or {}):
                return True
        except Exception:
            pass
    st = state.get(adapter.STATE_KEY) or {}
    return field in (st.get('applied_scalar') or {})


def native_array_owned(state, kind):
    """True when Claude already wrote this array at its native const index."""
    if not state:
        return False
    adapter = _native_adapter()
    applied = getattr(adapter, 'applied_array', None)
    if callable(applied):
        try:
            if ARRAY_FIELDS[kind] in (applied(state) or {}):
                return True
        except Exception:
            pass
    st = state.get(adapter.STATE_KEY) or {}
    return ARRAY_FIELDS[kind] in (st.get('applied_array') or {})


def pending_array(state, kind):
    """Delta for an array the native adapter could not apply, else None."""
    if not state or native_array_owned(state, kind):
        return None
    adapter = _native_adapter()
    value = adapter.pending_array(state).get(ARRAY_FIELDS[kind])
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def array_factor(state, kind):
    """Multiplier for [1.0, 1.0] arrays; applies the same delta to both slots."""
    delta = pending_array(state, kind)
    if delta is None:
        return None
    return max(0.0, 1.0 + delta)


def reduced_by_array(profile, value, key, kind, state):
    """Use Claude's pending array when present; never re-apply a native array."""
    if native_array_owned(state, kind):
        return float(value)
    factor = array_factor(state, kind)
    if factor is None:
        return apply_reduction(value, profile_value(profile, key))
    return float(value) * factor


def enhanced_by_array(profile, value, key, kind, state):
    if native_array_owned(state, kind):
        return float(value)
    factor = array_factor(state, kind)
    if factor is None:
        return apply_bonus(value, profile_value(profile, key))
    return float(value) * factor


# ---- native flag readers --------------------------------------------------
def native_flag_keys(player):
    method = getattr(player, 'getAllSkillFlagKeys', None)
    if callable(method):
        try:
            return tuple(method())
        except Exception:
            return ()
    result = []
    for name in ('ownClientSkillFlags', 'allClientsSkillFlags', 'obOwnClientSkillFlags'):
        try:
            result.extend((getattr(player, name, None) or {}).keys())
        except Exception:
            continue
    return tuple(result)


def native_flag_type(player, key):
    try:
        return int(FLAG_TYPES.get(int(key), 0))
    except (TypeError, ValueError):
        return 0


def _native_flag_value(player, flag_type, attribute, default):
    """Native getters take a FLAG TYPE, not the variant dictionary key."""
    method = getattr(player, 'getSkillFlagTypeEffect' + attribute, None)
    if not callable(method):
        return default
    try:
        value = float(method(int(flag_type)))
    except Exception:
        return default
    return value if value > 0 else default


def native_flag_time(player, flag_type):
    return _native_flag_value(player, flag_type, 'Time', float(FLAG_TIME.get(flag_type, 0)))


def native_flag_range(player, flag_type):
    return _native_flag_value(player, flag_type, 'Range', float(FLAG_RANGE.get(flag_type, 0)))


def has_native_flag(player, flag_type):
    method = getattr(player, 'hasSkillFlagType', None)
    if callable(method):
        try:
            return bool(method(flag_type))
        except Exception:
            pass
    return any(native_flag_type(player, key) == flag_type for key in native_flag_keys(player))


def apply_dual_wield(player, state, log):
    """Clone only the evidenced one-handed sidearm; never a rifle or ammo."""
    previous = state.get('chip_dual_clone')
    active = enabled(state.get('local_chip_profile'), 'dual_wield')
    if previous:
        old_player = previous.get('owner', player)
        inv = getattr(old_player, 'clientEquipsAndInv', None)
        if inv is not None and hasattr(inv, 'getItemInEquipment') \
                and hasattr(inv, 'removeItemInEquipment'):
            installed = inv.getItemInEquipment(previous['slot'], previous['body'])
            source = inv.getItemInEquipment(previous.get('source_slot', 3), previous['body'])
            if (active and old_player is player and installed is not None and source is not None
                    and getattr(installed, 'uuid', None) == previous.get('uuid')
                    and getattr(source, 'uuid', None) == previous.get('source_uuid')):
                return True
            if (installed is not None
                    and getattr(installed, 'uuid', None) == previous.get('uuid')):
                removed = inv.removeItemInEquipment(previous['slot'], previous['body'], False, False)
                # Return ammunition/attachments subsequently added by the player.
                extras = removed[1] if isinstance(removed, tuple) and len(removed) > 1 else {}
                for item in (extras or {}).values():
                    inv.insertItemToInv(item)
                refresh = state.get('refresh_local_inventory')
                if callable(refresh):
                    refresh(old_player, previous['slot'])
        state.pop('chip_dual_clone', None)
    if not active:
        return False
    inv = getattr(player, 'clientEquipsAndInv', None)
    load = getattr(inv, 'loadAmmo', None)
    if inv is None or not callable(load) or not hasattr(inv, 'insertItemToEquipment'):
        return False
    try:
        constants = load.im_func.func_globals['combatconst']
        body = constants.EQUIPMENT_SUBSLOT_BODY
    except Exception:
        return False
    pair = None
    for source, target in ((3, 4), (4, 3)):
        original = inv.getItemInEquipment(source, body)
        if (original is not None and getattr(original, 'itemId', 0) in DUAL_WIELD_PISTOL_IDS
                and inv.getItemInEquipment(target, body) is None):
            pair = (source, target, original)
            break
    if pair is None:
        return False
    source, target, original = pair
    clone = copy.deepcopy(original)
    clone.uuid = int(uuid.uuid4().hex[:7], 16)
    # A body clone only: attachments/ammo stay with the original weapon.
    clone.slots = {}
    inv.insertItemToEquipment(clone, target, body)
    state['chip_dual_clone'] = {'player': id(player), 'slot': target,
                                'body': body, 'uuid': clone.uuid,
                                'item_id': original.itemId, 'owner': player,
                                'source_slot': source, 'source_uuid': original.uuid}
    refresh = state.get('refresh_local_inventory')
    if callable(refresh):
        refresh(player, target)
    log('Local chip dual-pistol clone slot=%r from=%r item=%r' % (
        target, source, original.itemId))
    return True


def apply_local(player, state, log):
    """Reapply only this module's local state; Claude owns native state."""
    if player is None:
        return False
    state['chip_player'] = player
    apply_dual_wield(player, state, log)
    return True


def clear_transient(state):
    """Forget short-lived combat state when a round or life ends."""
    for key in ('chip_marks', 'chip_heard', 'chip_sound_sources',
                'chip_detected_traps', 'chip_flash_until', 'player_downed',
                'chip_fall_start', 'chip_last_explosion',
                'chip_footstep_loudness'):
        state.pop(key, None)


# ---- damage ---------------------------------------------------------------
def outgoing_damage(profile, damage, context=None):
    """Player -> target damage. context: kind, vehicle, distance, max_distance, downed."""
    context = context or {}
    result = float(damage)
    kind = context.get('kind', 'bullet')
    if kind in ('bullet', 'ray', 'distributed'):
        result = apply_bonus(result, profile_value(profile, 'bullet_damage'))
        if context.get('vehicle'):
            result = apply_bonus(result, profile_value(profile, 'vehicle_damage'))
    elif kind == 'explosion':
        result = apply_bonus(result, profile_value(profile, 'explosion_damage'))
        distance = context.get('distance')
        maximum = context.get('max_distance')
        if distance is not None and maximum:
            falloff = min(1.0, max(0.0, float(distance) / float(maximum)))
            result = apply_bonus(result, profile_value(profile,
                                                       'explosion_falloff_reduction') * falloff)
    if context.get('downed'):
        result = apply_bonus(result, profile_value(profile, 'downed_damage'))
    return result


def incoming_damage(profile, damage, context=None, state=None):
    """Target -> player damage. context: kind ('bullet'/'explosion'/'fall')."""
    context = context or {}
    result = float(damage)
    kind = context.get('kind', 'bullet')
    key = {'bullet': 'bullet_reduction', 'explosion': 'explosion_reduction',
           'fall': 'fall_reduction'}.get(kind)
    if key:
        if kind == 'fall' and native_managed(state):
            # fallDamageReduceRatio is the REMAINING multiplier: 1.0 with no
            # chip, 0.5 at 3012 Lv2, 0.0 at Lv3.  Never invert it.
            remaining = native_scalar_value(state, 'fallDamageReduceRatio')
            if remaining is None:
                result = apply_reduction(result, profile_value(profile, key))
            else:
                result *= max(0.0, min(1.0, remaining))
        else:
            result = apply_reduction(result, profile_value(profile, key))
    return result


def fall_damage(profile, drop_metres, state=None):
    """Minimal local fall-damage model: 4m safe, 500 damage per extra metre."""
    drop = max(0.0, float(drop_metres) - 4.0)
    if drop <= 0:
        return 0.0
    return incoming_damage(profile, min(10000.0, drop * 500.0), {'kind': 'fall'}, state)


# ---- awareness / marking --------------------------------------------------
def _expiry(state, key, entity_id, seconds, now, position=None):
    stamp = (time.time() if now is None else now) + seconds
    state.setdefault(key, {})[entity_id] = stamp
    if position is not None:
        state.setdefault('chip_sound_sources', {})[entity_id] = {
            'position': tuple(position), 'expires': stamp}
    return stamp


def _unexpired(state, key, entity_id, now):
    values = state.get(key, {})
    stamp = values.get(entity_id, 0.0)
    current = time.time() if now is None else now
    if stamp and stamp <= current:
        values.pop(entity_id, None)
        sources = state.get('chip_sound_sources', {})
        sources.pop(entity_id, None)
        return False
    return stamp > current


def mark_enemy(profile, state, entity_id, kind='bullet', now=None, player=None,
               position=None):
    key = {'bullet': 'bullet_mark_seconds', 'explosion': 'explosion_mark_seconds',
           'thrower': 'thrower_mark_seconds'}.get(kind)
    seconds = float(profile_value(profile, key)) if key else 0.0
    if player is not None:
        flag_type = {'bullet': 5, 'explosion': 4, 'thrower': 11}.get(kind)
        if flag_type:
            seconds = max(seconds, native_flag_time(player, flag_type))
    if seconds <= 0:
        return 0.0
    expiry = _expiry(state, 'chip_marks', entity_id, seconds, now)
    if player is not None and entity_id is not None:
        mark_native(player, entity_id, kind, position, seconds)
    return expiry


def _native_method_globals(player):
    """Globals of the native mark method; no native API name is guessed."""
    method = getattr(player, 'showAttackedEnt', None)
    func = getattr(method, 'im_func', None) or getattr(method, '__func__', None)
    return (getattr(func, 'func_globals', None)
            or getattr(func, '__globals__', None) or {})


def native_true_now(player):
    """Use the client's discovered utils.getTrueNow for native expiry stamps."""
    utils = _native_method_globals(player).get('utils')
    if utils is None:
        for module in list(sys.modules.values()):
            if module is not None and callable(getattr(module, 'getTrueNow', None)):
                utils = module
                break
    if utils is None:
        return None
    try:
        return float(utils.getTrueNow())
    except Exception:
        return None


def mark_native(player, entity_id, kind='bullet', position=None, seconds=0.0):
    """Use native chip marks; never overwrite the player's waypoint markPos."""
    if player is None or entity_id is None:
        return False
    glob = _native_method_globals(player)
    if kind == 'thrower':
        marks = getattr(player, 'showInMapAttackedEnts', None)
        now = native_true_now(player)
        if not isinstance(marks, dict) or now is None:
            return False
        marks[entity_id] = now + max(0.0, float(seconds))
        return True
    method = getattr(player, 'showAttackedEnt', None)
    combatconst = glob.get('combatconst')
    if not callable(method) or combatconst is None:
        return False
    attack_type = getattr(combatconst, 'ATTACK_TYPE_PVP', None)
    subtype_name = ('ATTACK_SUBTYPE_PVP_BOMBS' if kind == 'explosion'
                    else 'ATTACK_SUBTYPE_PVP_WEAPONS')
    subtype = getattr(combatconst, subtype_name, None)
    if attack_type is None or subtype is None:
        return False
    try:
        method(entity_id, attack_type, subtype)
        return True
    except Exception:
        return False


def is_marked(state, entity_id, now=None):
    return _unexpired(state, 'chip_marks', entity_id, now)


def native_footstep_ratio(player, loudness=1.0, emitter=None):
    """Read the evidenced impskillflag getter; no guessed sound proxy API."""
    method = getattr(player, 'getFootstepsRatio', None)
    if not callable(method):
        return None
    try:
        value = float(method(float(loudness), emitter if emitter is not None else player))
    except Exception:
        return None
    if value != value or value in (float('inf'), float('-inf')):
        return None
    return max(0.0, value)


def footstep_noise(profile, loudness=1.0, state=None, player=None, emitter=None):
    """Offline AI audibility only; native audio keeps its own array consumer."""
    native = native_footstep_ratio(player, loudness, emitter)
    if native is not None:
        return native
    # The native footstepsRatio array is never re-applied by gameplay.  When a
    # getter is unavailable, the AI consumer still needs the profile ratio;
    # this return value is not written back to native audio.
    return apply_reduction(loudness, profile_value(profile, 'footstep_reduction'))


def hear_footstep(profile, state, entity_id, distance, loudness=1.0, now=None,
                  player=None, position=None):
    """Listener side: audible within hearing_range after emitter noise reduction."""
    reach = float(profile_value(profile, 'hearing_range'))
    if player is not None:
        reach = max(reach, native_flag_range(player, 19))
    effective_range = reach * min(1.0, max(0.0, float(loudness)))
    if effective_range <= 0 or distance > effective_range:
        return False
    _expiry(state, 'chip_heard', entity_id, 2.0, now, position)
    return True


def heard_recently(state, entity_id, now=None):
    return _unexpired(state, 'chip_heard', entity_id, now)


def sound_source(state, entity_id, now=None):
    if not heard_recently(state, entity_id, now):
        return None
    return (state.get('chip_sound_sources') or {}).get(entity_id)


def detect_trap(profile, state, trap_id, distance, owner_id=None, now=None,
                player=None):
    radius = float(profile_value(profile, 'mine_detection_range'))
    if player is not None:
        radius = max(radius, native_flag_range(player, 10))
    found = radius > 0 and distance <= radius
    if found:
        state.setdefault('chip_detected_traps', {})[trap_id] = {
            'owner': owner_id, 'at': time.time() if now is None else now}
    return found


def register_trap(state, trap_id, owner_id, position, delay=0.0, armed_at=None):
    state.setdefault('local_traps', {})[trap_id] = {
        'owner': owner_id, 'position': tuple(position), 'delay': max(0.0, float(delay)),
        'armed_at': time.time() if armed_at is None else armed_at}


def check_traps(state, entity_id, position, now=None):
    """Trigger traps whose owner delay has elapsed; return the triggered ids."""
    current = time.time() if now is None else now
    triggered = []
    point = tuple(position)
    for trap_id, trap in list((state.get('local_traps') or {}).items()):
        origin = trap.get('position')
        if origin is None or trap.get('owner') == entity_id:
            continue
        distance_sq = sum((a - b) ** 2 for a, b in zip(point, origin))
        if distance_sq > 2.5 ** 2 or current - trap.get('armed_at', current) < trap.get('delay', 0):
            continue
        state['local_traps'].pop(trap_id, None)
        triggered.append(trap_id)
    return triggered


def radar_jam(profile, player=None):
    reach = float(profile_value(profile, 'radar_jam_range'))
    if player is not None:
        reach = max(reach, native_flag_range(player, 18))
    return reach


def mine_trigger_delay(profile, base=0.0, player=None):
    delay = float(profile_value(profile, 'mine_delay'))
    if player is not None:
        delay = max(delay, native_flag_time(player, 13))
    return float(base) + delay


def flash_duration(profile, seconds, player=None):
    if player is not None and has_native_flag(player, 14):
        return 0.0
    return apply_reduction(seconds, profile_value(profile, 'flash_reduction'))


# ---- detection / equipment / downed --------------------------------------
def is_immune(profile, kind, player=None):
    flag_type = {'radar': 7, 'thermal': 8, 'heartbeat': 2}.get(kind)
    if player is not None and flag_type and has_native_flag(player, flag_type):
        return True
    key = {'radar': 'radar_immune', 'thermal': 'thermal_immune',
           'heartbeat': 'heartbeat_immune'}.get(kind)
    return bool(key and enabled(profile, key))


def hit_feedback_hidden(profile, player=None):
    return (player is not None and has_native_flag(player, 9)) or enabled(
        profile, 'hit_feedback_hidden')


def dual_wield(profile, player=None):
    return (player is not None and has_native_flag(player, 3)) or enabled(
        profile, 'dual_wield')


def carry_limit(profile, base):
    return float(base) + float(profile_value(profile, 'carry_capacity'))


def can_enter_downed(player, state=None):
    """Team-only guard: solo death must never become a downed state."""
    team = getattr(player, 'teamInfo', None) or {}
    ids = set(team.keys())
    ids.update(getattr(player, 'teamEntIds', ()) or ())
    if len(ids) < 2:
        return False
    owner_id = getattr(player, 'id', None)
    for entity_id in ids:
        if entity_id == owner_id:
            continue
        info = team.get(entity_id, {}) or {}
        if not info.get('isDead') and float(info.get('hp', 1)) > 0:
            return True
    return False


def down_state(profile, duration, damage=1.0):
    return {
        'can_shoot': enabled(profile, 'downed_shoot'),
        'can_reload': enabled(profile, 'downed_reload'),
        'duration': apply_bonus(duration, profile_value(profile, 'downed_duration')),
        'damage': apply_bonus(damage, profile_value(profile, 'downed_damage')),
    }


def melee_interval(profile, seconds):
    """Melee charge is a capability flag; interval reduction is numeric."""
    return apply_reduction(seconds, profile_value(profile, 'melee_interval_reduction'))


def melee_charge(profile, player=None):
    return (player is not None and has_native_flag(player, 12)) or enabled(
        profile, 'melee_charge')


# ---- movement / weapons / breath -----------------------------------------
def speed_multiplier(profile, base, mode='run', reload_slow=0.0):
    key = {'crawl': 'crawl_speed', 'aim': 'aim_move_speed'}.get(mode, 'move_speed')
    result = apply_bonus(base, profile_value(profile, key))
    if reload_slow > 0:
        kept = float(reload_slow) * (1.0 - fraction(profile, 'reload_no_slow'))
        result *= (1.0 - min(1.0, kept))
    return result


def spread(profile, value, dual=False, state=None):
    """Pending weaponInstability array replaces the scalar profile reduction."""
    result = reduced_by_array(profile, value, 'spread_reduction', 'spread', state)
    if dual and not native_array_owned(state, 'spread'):
        result = apply_reduction(result, profile_value(profile, 'dual_spread'))
    return result


def recoil(profile, value, axis=None, dual=False, state=None):
    """Pending recoil array replaces the scalar profile reduction."""
    result = float(value)
    owned = native_array_owned(state, 'recoil')
    # attr133 aimHRecoilDecayReduceRatio is the native owner of horizontal
    # recoil.  Only a successful write counts; a failed native write falls back
    # to the profile exactly once.
    horizontal_owned = native_scalar_owned(state, 'aimHRecoilDecayReduceRatio')
    factor = array_factor(state, 'recoil')
    if factor is not None:
        result *= factor
    if axis == 'horizontal' and not owned and not horizontal_owned:
        result = apply_reduction(result, profile_value(profile, 'horizontal_recoil_reduction'))
    if dual and not owned and factor is None:
        result = apply_reduction(result, profile_value(profile, 'dual_recoil'))
    return result


def aim_speed(profile, value):
    return apply_bonus(value, profile_value(profile, 'aim_speed'))


def breath_duration(profile, seconds, state=None):
    """Pending breathEnhance array replaces the scalar profile duration bonus."""
    return enhanced_by_array(profile, seconds, 'breath_duration', 'breath', state)


def breath_recovery(profile, rate, state=None):
    if native_managed(state):
        return float(rate)  # breathRecoverSpeedAddRatio applied by Claude
    return apply_bonus(rate, profile_value(profile, 'breath_recovery'))


def active_identity(state):
    # Prefer the applied identity written by apply_loadout over UI selection.
    item_id = state.get('active_local_chip', state.get('active_local_chip_id',
                        state.get('local_chip_selected', 0)))
    level = state.get('active_local_chip_level', state.get('local_chip_level', 1))
    return item_id, level


# ---- local explosion simulation ------------------------------------------
def explode(state, origin, radius=12.0, max_damage=3000.0, source_id=None,
            thrower_id=None, now=None):
    """Apply one local explosion: falloff, marks, flash, defeat and self-harm."""
    owner = state.get('chip_player')
    owner_id = getattr(owner, 'id', None)
    summary = {'targets': [], 'player_damage': 0.0, 'flash': 0.0}
    if not radius or not max_damage:
        return summary
    current = time.time() if now is None else now
    # Combat and world bridges can observe the same native throw.  One local
    # explosion per origin/thrower/time is enough; never apply it twice.
    recent = state.get('chip_last_explosion')
    if recent and abs(current - recent[0]) < 0.5 and recent[1:] == (
            tuple(origin), source_id, thrower_id):
        return summary
    state['chip_last_explosion'] = (current, tuple(origin), source_id, thrower_id)
    profile = state.get('local_chip_profile')
    for entity_id, info in list((state.get('local_targets') or {}).items()):
        target = (state.get('local_entities') or {}).get(entity_id)
        if target is None or getattr(target, 'hp', 0) <= 0:
            continue
        try:
            distance = min(1.0, sum((a - b) ** 2 for a, b in zip(
                tuple(origin), tuple(target.position))) ** 0.5 / float(radius))
        except Exception:
            continue
        damage = outgoing_damage(profile, float(max_damage) * (1.0 - distance),
                                 {'kind': 'explosion', 'distance': distance * radius,
                                  'max_distance': radius})
        old_hp = target.hp
        target.hp = max(0, old_hp - damage)
        target.set_hp(old_hp)
        summary['targets'].append((entity_id, old_hp - target.hp))
        mark_enemy(profile, state, entity_id, 'explosion', current, owner, target.position)
        if target.hp == 0:
            defeat = state.get('defeat_local_enemy')
            if callable(defeat):
                defeat(entity_id, source_id == owner_id)
    if owner is not None and source_id != owner_id:
        distance = min(1.0, sum((a - b) ** 2 for a, b in zip(
            tuple(origin), tuple(owner.position))) ** 0.5 / float(radius))
        damage = incoming_damage(profile, float(max_damage) * (1.0 - distance),
                                 {'kind': 'explosion'})
        if damage > 0 and getattr(owner, 'hp', 0) > 0:
            old_hp = owner.hp
            owner.hp = max(0, old_hp - damage)
            owner.set_hp(old_hp)
            summary['player_damage'] = old_hp - owner.hp
        duration = flash_duration(profile, float(state.get('chip_flash_base_seconds', 6)),
                                  owner)
        if duration > 0:
            summary['flash'] = duration
            state['chip_flash_until'] = current + duration
    if thrower_id is not None and thrower_id != owner_id:
        mark_enemy(profile, state, thrower_id, 'thrower', current, owner, origin)
    return summary


# ---- installation ---------------------------------------------------------
def install(player, state, log):
    """Bind all effect callbacks and install only this module's local clone."""
    state['chip_player'] = player

    def bind(name, func):
        state['chip_' + name] = func

    def current():
        return effective_profile(state.get('local_chip_profile'))

    bind('active_identity', lambda: active_identity(state))
    bind('profile', current)
    bind('value', lambda key: profile_value(state.get('local_chip_profile'), key))
    bind('flag', lambda key: enabled(state.get('local_chip_profile'), key))
    bind('bonus', lambda base, key: apply_bonus(base, profile_value(
        state.get('local_chip_profile'), key)))
    bind('reduction', lambda base, key: apply_reduction(base, profile_value(
        state.get('local_chip_profile'), key)))
    # Claude's apply_local_chip_loadout writes all native scalar properties and
    # skill flags; this callback refreshes only this module's local clone.
    bind('apply_native', lambda owner=None: apply_local(owner if owner is not None else player,
                                                        state, log))
    bind('apply_local', lambda owner=None: apply_local(owner if owner is not None else player,
                                                       state, log))
    bind('clear_transient', lambda: clear_transient(state))
    bind('native_array_factor', lambda kind: array_factor(state, kind))
    bind('native_managed', lambda: native_managed(state))

    bind('outgoing_damage', lambda damage, context=None: outgoing_damage(
        state.get('local_chip_profile'), damage, context))
    bind('incoming_damage', lambda damage, context=None: incoming_damage(
        state.get('local_chip_profile'), damage, context, state))
    bind('fall_damage', lambda drop: fall_damage(state.get('local_chip_profile'), drop, state))
    bind('mark_enemy', lambda entity_id, kind='bullet', position=None: mark_enemy(
        state.get('local_chip_profile'), state, entity_id, kind, None, player, position))
    bind('is_marked', lambda entity_id: is_marked(state, entity_id))
    bind('footstep_noise', lambda loudness=1.0: footstep_noise(
        state.get('local_chip_profile'), loudness, state, player))
    bind('hear_footstep', lambda entity_id, distance, loudness=1.0, position=None: hear_footstep(
        state.get('local_chip_profile'), state, entity_id, distance, loudness,
        None, player, position))
    bind('heard_recently', lambda entity_id: heard_recently(state, entity_id))
    bind('sound_source', lambda entity_id: sound_source(state, entity_id))
    bind('detect_trap', lambda trap_id, distance, owner_id=None: detect_trap(
        state.get('local_chip_profile'), state, trap_id, distance, owner_id, None, player))
    bind('register_trap', lambda trap_id, owner_id, position, delay=0, armed_at=None: register_trap(
        state, trap_id, owner_id, position, delay, armed_at))
    bind('check_traps', lambda entity_id, position: check_traps(state, entity_id, position))
    bind('radar_jam', lambda: radar_jam(state.get('local_chip_profile'), player))
    bind('mine_trigger_delay', lambda base=0.0: mine_trigger_delay(
        state.get('local_chip_profile'), base, player))
    bind('flash_duration', lambda seconds: flash_duration(
        state.get('local_chip_profile'), seconds, player))
    bind('is_immune', lambda kind: is_immune(state.get('local_chip_profile'), kind, player))
    bind('hit_feedback_hidden', lambda: hit_feedback_hidden(state.get('local_chip_profile'), player))
    bind('dual_wield', lambda: dual_wield(state.get('local_chip_profile'), player))
    bind('carry_limit', lambda base: carry_limit(state.get('local_chip_profile'), base))
    bind('can_enter_downed', lambda: can_enter_downed(player, state))
    bind('down_state', lambda duration, damage=1.0: down_state(
        state.get('local_chip_profile'), duration, damage))
    bind('melee_interval', lambda seconds: melee_interval(
        state.get('local_chip_profile'), seconds))
    bind('melee_charge', lambda: melee_charge(state.get('local_chip_profile'), player))
    bind('speed_multiplier', lambda base, mode='run', reload_slow=0.0: speed_multiplier(
        state.get('local_chip_profile'), base, mode, reload_slow))
    bind('spread', lambda value, dual=False: spread(
        state.get('local_chip_profile'), value, dual, state))
    bind('recoil', lambda value, axis=None, dual=False: recoil(
        state.get('local_chip_profile'), value, axis, dual, state))
    bind('aim_speed', lambda value: aim_speed(state.get('local_chip_profile'), value))
    bind('breath_duration', lambda seconds: breath_duration(
        state.get('local_chip_profile'), seconds, state))
    bind('breath_recovery', lambda rate: breath_recovery(
        state.get('local_chip_profile'), rate, state))
    bind('reload_duration', lambda seconds: duration_with_speed(seconds,
        profile_value(state.get('local_chip_profile'), 'reload_speed')))
    bind('medicine_duration', lambda seconds: medicine_duration(
        state.get('local_chip_profile'), seconds, state))
    bind('equipment_duration', lambda seconds: duration_with_speed(seconds,
        profile_value(state.get('local_chip_profile'), 'equipment_speed')))
    bind('revive_duration', lambda seconds: duration_with_reduction(seconds,
        profile_value(state.get('local_chip_profile'), 'revive_speed')))
    bind('explode', lambda origin, radius=12.0, damage=3000.0, source_id=None,
         thrower_id=None: explode(state, origin, radius, damage, source_id, thrower_id))

    inventory = getattr(player, 'clientEquipsAndInv', None)
    original = getattr(inventory, 'getWeightLimit', None)
    saved = '_hypChipOriginal_getWeightLimit'
    if callable(original) and getattr(inventory, saved, None) is None:
        setattr(inventory, saved, original)

        def weight_limit():
            return carry_limit(state.get('local_chip_profile'), original())

        inventory.getWeightLimit = weight_limit
        log('Local chip effects: native weight limit wrapper installed')
    apply_local(player, state, log)
    log('Local chip effects installed identity=%r (native owned by offline_chip_native)' % (
        active_identity(state),))
    return state
