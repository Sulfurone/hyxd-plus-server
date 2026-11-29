# -*- coding: utf-8 -*-
"""Native property / skill-flag adapter for the LOCAL player's chip.

Evidence: logs/chips/native-chip-runtime.json
  - skillTables data.passive_skill_reverse_data keys '(skill, lv)' -> propInfo/flagIds
  - skill_id = chip_item_id + 7022 (3006 -> 10028)
  - properties defaults: scalar ratios 1.0; breathEnhanceRatio, footstepsRatio,
    recoilReduceRatio, weaponInstabilityReduceRatio are array-like [1.0, 1.0]
  - ownClientSkillFlags / allClientsSkillFlags dicts + set_<name>(old) -> refreshSkillEffect

Rules
- value = copied_base + delta (idempotent, never stacks on reapply).
- Native array indices come from const; only successfully written deltas are owned.
- Flags: only keys this adapter newly introduced are tracked and removed;
  pre-existing native keys and values are never touched.
- Owner change restores the old entity first, then records the new one.
- Legacy: old code wrote loadAmmoSpeedAddRatio = 1.0 * (1 + r) without a record.
"""

SKILL_OFFSET = 7022
ALIASES = {3305: 3005, 3307: 3007}
NATIVE_DEFAULT = 1.0
ARRAY_FIELDS = ('breathEnhanceRatio', 'footstepsRatio', 'recoilReduceRatio',
                'weaponInstabilityReduceRatio')

# attrId -> (native field or None, profile key)
ATTR_MAP = {
    102: ('groundSpeedRatio', 'move_speed'),
    104: (None, 'bullet_reduction'),
    107: ('fallDamageReduceRatio', 'fall_reduction'),
    108: (None, 'hearing_range'),
    110: ('aimSpeedAddRatio', 'aim_speed'),
    111: ('aimGroundSpeedAddRatio', 'aim_move_speed'),
    112: ('switchEquipSpeedAddRatio', 'equipment_speed'),
    113: ('loadAmmoSpeedAddRatio', 'reload_speed'),
    114: ('weaponInstabilityReduceRatio', 'spread_reduction'),
    115: (None, 'bullet_damage'),
    116: (None, 'explosion_reduction'),
    117: (None, 'explosion_damage'),
    118: ('footstepsRatio', 'footstep_reduction'),
    119: ('breathRecoverSpeedAddRatio', 'breath_recovery'),
    121: (None, 'explosion_falloff_reduction'),
    123: (None, 'flash_reduction'),
    124: (None, 'vehicle_damage'),
    125: ('breathEnhanceRatio', 'breath_duration'),
    126: (None, 'breath_duration'),
    127: (None, 'downed_damage'),
    129: (None, 'downed_duration'),
    130: ('recoilReduceRatio', 'dual_recoil'),
    131: (None, 'dual_spread'),
    132: ('crawlSpeedAddRatio', 'crawl_speed'),
    133: ('aimHRecoilDecayReduceRatio', 'horizontal_recoil_reduction'),
    134: (None, 'medicine_duration'),
    135: (None, 'drink_duration'),
    136: (None, 'revive_speed'),
}
DURATION_ATTRS = (134, 135)
# Native table vs UI text mismatches; follow UI text (matches profiles).
NATIVE_TYPOS = {(3009, 1): {104: -0.06}, (3018, 2): {118: -0.75}}

# Array consumers (logs/chips/native-array-accessors.json): attr -> [(field, const name)].
# Index VALUES are read from the runtime const module; never guessed.
ARRAY_ATTRS = {
    118: [('footstepsRatio', 'SELF_FOOTSTEPS_REDUCE_INDEX')],        # getFootstepsRatio self
    108: [('footstepsRatio', 'ENEMY_FOOTSTEPS_ADD_INDEX')],          # listener, +3 -> 4x
    125: [('breathEnhanceRatio', 'SHOOT_BREATH_ENHANCE_ADD_INDEX')],  # getHoldBreathTimeHold
    126: [('breathEnhanceRatio', 'RUN_SWIM_BREATH_ENHANCE_ADD_INDEX')],  # swim/run hold
    114: [('weaponInstabilityReduceRatio', 'NORMAL_WEAPON_INSTABILITY_REDUCE_RATIO_INDEX')],
    130: [('recoilReduceRatio', 'DUAL_WIELD_RECOIL_REDUCE_RATIO_INDEX')],
    131: [('weaponInstabilityReduceRatio', 'DUAL_WIELD_WEAPON_INSTABILITY_REDUCE_RATIO_INDEX')],
}
ARRAY_STATE_KEY = 'local_chip_native_arrays'


def find_const(state=None):
    """Runtime const module (state['native_const'] overrides, for tests)."""
    import sys
    c = (state or {}).get('native_const')
    if c is not None:
        return c
    names = set(n for v in ARRAY_ATTRS.values() for _, n in v)
    for name, mod in list(sys.modules.items()):
        if mod is None or not (name == 'const' or name.endswith('.const')):
            continue
        if any(hasattr(mod, n) for n in names):
            return mod
    return None


def _as_list(v):
    """Sequence protocol copy (BigWorld arrays are not list/tuple); None if not one."""
    if v is None or isinstance(v, (str, bytes, dict)):
        return None
    try:
        return list(v)
    except Exception:
        return None


def _array_plan(props, const):
    """-> ({field: {idx: delta}}, {field: {const: delta}} pending, [failures])."""
    plan, pending, fails = {}, {}, []
    for p in props:
        for field, cname in ARRAY_ATTRS.get(p.get('attrId'), ()):
            d = float(p.get('attrVal') or 0)
            idx = getattr(const, cname, None) if const is not None else None
            if not isinstance(idx, int) or isinstance(idx, bool):
                pending.setdefault(field, {})[cname] = d
                fails.append('const %s missing' % cname)
                continue
            slot = plan.setdefault(field, {})
            slot[idx] = slot.get(idx, 0.0) + d
    return plan, pending, fails


def _apply_arrays(player, st, props, const):
    plan, pending, fails = _array_plan(props, const)
    bases = st.setdefault('array_bases', {})
    written = st.setdefault('array_written', {})
    owners = st.setdefault('array_owned', {})
    applied = {}
    for field in set(plan) | set(owners):
        cur = _as_list(getattr(player, field, None))
        if cur is None:
            if field in plan:
                fails.append('%s not array on player' % field)
                pending[field] = dict(plan[field])
            continue
        owned = owners.get(field, {})
        base = bases.get(field, {})
        new = list(cur)
        next_base, next_owned = {}, {}
        for idx in set(plan.get(field, {})) | set(owned):
            if not 0 <= idx < len(new):
                fails.append('%s[%d] out of range' % (field, idx))
                pending.setdefault(field, {})[idx] = plan.get(field, {}).get(idx, 0)
                continue
            clean = _without_delta(cur[idx], base.get(idx), owned.get(idx, 0.0))
            delta = float(plan.get(field, {}).get(idx, 0.0))
            new[idx] = clean + delta
            if abs(delta) > EPS:
                next_base[idx], next_owned[idx] = clean, delta
        try:
            setattr(player, field, list(new))
            back = _as_list(getattr(player, field, None))
            if back is None or len(back) != len(new) or any(
                    abs(float(a) - float(b)) > EPS for a, b in zip(back, new)):
                raise ValueError('setter did not take: %r' % (back,))
            if next_owned:
                bases[field], owners[field] = next_base, next_owned
                written[field] = dict((i, float(back[i])) for i in next_owned)
                applied[field] = dict(next_owned)
            else:
                bases.pop(field, None)
                owners.pop(field, None)
                written.pop(field, None)
        except Exception as e:
            fails.append('%s write failed: %r' % (field, e))
            if field in plan:
                pending.setdefault(field, {}).update(plan[field])
            # The proposed ownership is committed only after readback succeeds.
            try:
                setattr(player, field, list(cur))
            except Exception:
                pass
    st['applied_array'] = applied
    st['pending_array'] = pending
    st['array_failures'] = fails


def _restore_arrays(player, st):
    _apply_arrays(player, st, [], None)


def _without_delta(current, base, delta):
    """Keep external additions, recognizing native reset to the recorded/default base."""
    current, delta = float(current), float(delta)
    if base is not None and abs(current - (float(base) + delta)) <= EPS:
        return float(base)
    if not delta or (base is not None and abs(current - float(base)) <= EPS):
        return current
    if abs(current - NATIVE_DEFAULT) <= EPS:
        return current
    return current - delta


def applied_scalar(state):
    """Scalar deltas actually written natively (e.g. groundSpeedRatio)."""
    return dict((state.get(STATE_KEY) or {}).get('applied_scalar') or {})


def applied_array(state):
    """Array deltas owned by this adapter; OpenCode must NOT reapply them."""
    return dict((state.get(STATE_KEY) or {}).get('applied_array') or {})


OWN_FLAGS = 'ownClientSkillFlags'
ALL_FLAGS = 'allClientsSkillFlags'
STATE_KEY = 'local_chip_native'
EPS = 1e-6


def canonical(item_id):
    try:
        item_id = int(item_id or 0)
    except (TypeError, ValueError):
        return 0
    return ALIASES.get(item_id, item_id)


def skill_rows(reverse_data, item_id, level):
    item_id = canonical(item_id)
    if not item_id:
        return [], []
    level = int(level or 1)
    sid = item_id + SKILL_OFFSET
    row = (reverse_data.get((sid, level)) or reverse_data.get('(%d, %d)' % (sid, level))
           or reverse_data.get('(%d,%d)' % (sid, level)) or {})
    props = [dict(p) for p in (row.get('propInfo') or [])]
    fix = NATIVE_TYPOS.get((item_id, level), {})
    for p in props:
        if p.get('attrId') in fix:
            p['attrVal'] = fix[p['attrId']]
    return props, list(row.get('flagIds') or [])


def deltas(props):
    scalar, array = {}, {}
    for p in props:
        field = (ATTR_MAP.get(p.get('attrId')) or (None,))[0]
        if not field:
            continue
        bucket = array if field in ARRAY_FIELDS else scalar
        bucket[field] = bucket.get(field, 0.0) + float(p.get('attrVal', 0.0))
    return scalar, array


def duration_multiplier(props, attr_id):
    """134 medicine / 135 drink: duration factor 0.7 / 0.5."""
    for p in props:
        if p.get('attrId') == attr_id:
            return 1.0 + float(p.get('attrVal', 0.0))
    return 1.0


def rate_multiplier(props, attr_id):
    d = duration_multiplier(props, attr_id)
    return 1.0 / d if d > 0 else 1.0


def _copy(v):
    if isinstance(v, (list, tuple)):
        return type(v)(v)
    return v


def _is_scalar(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _eid(player):
    """Identity must distinguish entities and wrapper/proxy objects, even when
    they share a game id or Python object id (Python reuses id after GC)."""
    native_id = getattr(player, 'id', None)
    return (id(player), native_id, type(player).__name__)


def _set_flags(player, name, new, old):
    setattr(player, name, new)
    cb = getattr(player, 'set_' + name, None)
    if callable(cb):
        try:
            cb(old)
        except Exception:
            pass


def _restore_entity(player, st):
    _restore_arrays(player, st)
    st['applied_scalar'] = {}
    delta_state = st.get('scalar_delta') or {}
    written = st.get('scalar_written') or {}
    for attr, delta in delta_state.items():
        cur = getattr(player, attr, None)
        if not _is_scalar(cur):
            continue
        try:
            setattr(player, attr, _without_delta(cur, st.get('bases', {}).get(attr), delta))
        except Exception:
            pass
    st['scalar_delta'], st['scalar_written'] = {}, {}
    for name in (OWN_FLAGS, ALL_FLAGS):
        added = st.get('flags', {}).get(name, [])
        old = dict(getattr(player, name, None) or {})
        cur = dict(old)
        for k in added:
            if cur.get(k) == True:
                cur.pop(k, None)
        if cur != old:
            _set_flags(player, name, cur, old)


def restore(state):
    st = state.pop(STATE_KEY, None)
    state.pop(ARRAY_STATE_KEY, None)
    if st and st.get('player') is not None:
        _restore_entity(st['player'], st)


def apply(player, state, reverse_data, flag_data, item_id, level, legacy_item=None):
    """Apply the local chip natively; item_id 0 == unequip.
    legacy_item: (item_id, level) that the OLD code had active (it wrote
    loadAmmoSpeedAddRatio = default * (1 + r) without recording a base)."""
    if player is None:
        return None
    st = state.get(STATE_KEY)
    if st and st.get('owner') != _eid(player):
        restore(state)
        st = None
    if st is None:
        st = {'owner': _eid(player), 'player': player, 'bases': {},
              'flags': {OWN_FLAGS: [], ALL_FLAGS: []}}
        state[STATE_KEY] = st
        if legacy_item and legacy_item[0]:
            old_scalar = deltas(skill_rows(reverse_data, *legacy_item)[0])[0]
            for attr, d in old_scalar.items():
                cur = getattr(player, attr, None)
                if _is_scalar(cur) and abs(d) > EPS and (
                        abs(cur - NATIVE_DEFAULT * (1 + d)) < EPS
                        or abs(cur - (NATIVE_DEFAULT + d)) < EPS):
                    st['bases'][attr] = NATIVE_DEFAULT
                    st.setdefault('scalar_delta', {})[attr] = d
                    st.setdefault('scalar_written', {})[attr] = float(cur)
    props, flags = skill_rows(reverse_data, item_id, level)
    scalar, array = deltas(props)
    delta_state = st.setdefault('scalar_delta', {})
    written = st.setdefault('scalar_written', {})
    failures = st.setdefault('scalar_failures', {})
    applied_scalar = {}
    for attr in set(scalar) | set(delta_state):
        cur = getattr(player, attr, None)
        old_delta = float(delta_state.get(attr, 0.0))
        if not _is_scalar(cur):
            failures[attr] = 'not a scalar on player'
            continue
        clean = _without_delta(cur, st['bases'].get(attr), old_delta)
        delta = float(scalar.get(attr, 0.0))
        target = clean + delta
        try:
            setattr(player, attr, target)
            back = getattr(player, attr, None)
            if not _is_scalar(back) or abs(float(back) - target) > EPS:
                raise ValueError('setter did not take: %r' % (back,))
            if abs(delta) > EPS:
                st['bases'][attr] = clean
                delta_state[attr] = delta
                written[attr] = float(back)
                applied_scalar[attr] = delta
                failures.pop(attr, None)
            else:
                st['bases'].pop(attr, None)
                delta_state.pop(attr, None)
                written.pop(attr, None)
                failures.pop(attr, None)
        except Exception as exc:
            failures[attr] = repr(exc)
            try:
                setattr(player, attr, cur)
            except Exception:
                pass
    st['applied_scalar'] = applied_scalar
    _apply_arrays(player, st, props, find_const(state))
    state[ARRAY_STATE_KEY] = {'applied': st['applied_array'],
                              'pending': st['pending_array'],
                              'failures': st['array_failures']}
    wanted = {OWN_FLAGS: [], ALL_FLAGS: []}
    for fid in flags:
        row = flag_data.get(fid) or flag_data.get(str(fid)) or {}
        wanted[ALL_FLAGS if row.get('syncType') == 2 else OWN_FLAGS].append(fid)
    for name in (OWN_FLAGS, ALL_FLAGS):
        old = dict(getattr(player, name, None) or {})
        cur = dict(old)
        added = [k for k in st['flags'][name] if k in wanted[name]]
        for k in st['flags'][name]:
            if k not in wanted[name]:
                if cur.get(k) == True:
                    cur.pop(k, None)
        for k in wanted[name]:
            if k not in cur:
                cur[k] = True
                added.append(k)
        st['flags'][name] = added
        if cur != old:
            _set_flags(player, name, cur, old)
    st['props'] = props
    st['item'] = (canonical(item_id), level)
    return st


def pending_array(state):
    return dict((state.get(STATE_KEY) or {}).get('pending_array') or {})
