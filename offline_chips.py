# -*- coding: utf-8 -*-
"""Chips (levels 1-3) supported by the local battle simulation.

Effect values come from offline_chip_profiles.CHIP_PROFILES (generated from
native levelRows).  This module applies reload_speed, move_speed and the two
legacy rate keys; every other profile key is data for offline_chip_effects.
"""
try:
    from offline_chip_profiles import CHIP_PROFILES, CHIPS
    import offline_chip_native
except ImportError:  # package-relative fallback
    from .offline_chip_profiles import CHIP_PROFILES, CHIPS
    from . import offline_chip_native

LEVELS = (1, 2, 3)
# 3305/3307 are native aliases; their profiles remain loadable but the panel
# shows exactly the 17 canonical chips 3004..3020.
ALIAS_IDS = frozenset((3305, 3307))
PANEL_CHIPS = tuple(i for i in CHIPS if i not in ALIAS_IDS)


def normalise(item_id, level=1):
    try:
        item_id = int(item_id or 0)
    except (TypeError, ValueError):
        item_id = 0
    try:
        level = int(level or 1)
    except (TypeError, ValueError):
        level = 1
    if item_id not in CHIPS:
        item_id = 0
    if level not in LEVELS:
        level = 1
    return item_id, level


def get_profile(item_id, level=1):
    item_id, level = normalise(item_id, level)
    if not item_id:
        return {'item_id': 0, 'level': level, 'skill_ids': [], 'name': u'', 'desc': u''}
    return dict(CHIP_PROFILES[(item_id, level)])


def install_panel(panel, state, log, override, active):
    cls = type(panel)
    native_init = getattr(cls, '_hypLobbyOriginal_initUI', cls.initUI)
    native = native_init.im_func.func_globals
    events = native['events']
    original_object = native['ASObject']
    ui_utils, ui_constants = native['uiUtils'], native['uiConst']
    names = native['IDD'].data

    def selected_level(proxy):
        return normalise(1, getattr(proxy, 'selectLevel', None)
                         or state.get('local_chip_selected_level', 1))[1]

    def refresh(proxy):
        item_id = proxy.selectItemId
        widget = proxy.widget
        level = selected_level(proxy)
        equipped = (item_id == state.get('local_chip_selected', 0)
                    and (not item_id or level == state.get('local_chip_selected_level', 1)))
        title = names.get(item_id, {}).get('nameChs', '不装备')
        if equipped:
            title = title + '（已装备）' if item_id else '未装备芯片'
        widget.nameText.text = title
        widget.equipBtn.enabled = not equipped
        for lv in LEVELS:
            row = getattr(widget, 'lv%dMc' % lv)
            row.visible = item_id in CHIPS
            if row.visible:
                row.lvIcon.gotoAndStop('level%d' % lv)
                row.opMc.visible = lv == level
                desc = native['ICLD'].data.get((item_id, lv), {}).get('desc', '')
                row.descMc.htmlText = desc.replace('\n', '<br/>')
        widget.videoBtn.visible = False

    def select(proxy, item_id, level=None):
        if not active() or proxy.widget is None:
            return
        proxy.selectItemId = item_id
        if level is not None:
            proxy.selectLevel = normalise(item_id, level)[1]
        proxy.refreshChipList()
        refresh(proxy)

    def equip(proxy, *args):
        item_id = proxy.selectItemId
        if item_id not in (0,) + CHIPS:
            return
        level = selected_level(proxy)
        state['local_chip_selected'] = item_id
        state['local_chip_selected_level'] = level
        proxy.refreshChipList()
        refresh(proxy)
        log('Local chip equipped item=%r level=%r' % (item_id, level))

    def render(proxy, on_select, *args):
        data = original_object(args[3][0])
        row = original_object(args[3][1])
        item_id = data.itemId
        row.itemId = item_id
        row.gotoAndStop('type1')
        row.chipName.text = names.get(item_id, {}).get('nameChs', '不装备')
        row.unlockTxt.visible = False
        row.lvUpIcon.visible = False
        lv = state.get('local_chip_selected_level', 1) if item_id == state.get('local_chip_selected', 0) else 1
        row.lvIcon.visible = bool(item_id)
        row.lvIcon.gotoAndStop('level%d' % lv)
        row.slot.visible = bool(item_id)
        if item_id:
            row.slot.dragable = False
            slot_data = ui_utils.getSlotDataByItemId(
                item_id, picPath=ui_constants.ITEM_ICON_IMAGE_RES_256,
                extraInfo={'lv': lv, 'nameType': native['clientConst'].ITEMNAME_DATATYPE_STORE})
            row.slot.setItemSlotData(slot_data)
            row.slot.setLockTag(False)
        row.slot.selected = item_id == proxy.selectItemId
        tag = (ui_constants.SLOT_LEFT_TOP_EQUIP if item_id == state.get('local_chip_selected', 0)
               else ui_constants.SLOT_TAG_STATE_NONE)
        row.slot.setTagState({'leftTop': tag})
        row.addEventListener(events.MOUSE_CLICK, on_select, False, 0, True)

    def init_panel(proxy, widget):
        proxy.widget = widget
        widget.visible = True
        proxy.selectItemId = state.get('local_chip_selected', 0)
        proxy.selectLevel = state.get('local_chip_selected_level', 1)
        chip_list = widget.chipList

        def local_chip_click(*args):
            if proxy.widget is widget:
                row = original_object(args[3][0]).currentTarget
                select(proxy, row.itemId)

        def local_chip_list_label(*args):
            render(proxy, local_chip_click, *args)

        def local_chip_equip(*args):
            if active() and proxy.widget is widget:
                equip(proxy)

        def level_click(lv):
            def handler(*args):
                if active() and proxy.widget is widget:
                    select(proxy, proxy.selectItemId, lv)
            return handler

        chip_list.itemRenderer = 'ChipPanel_ChipItem'
        chip_list.lableFunction = local_chip_list_label
        chip_list.dataArray = [{'itemId': item_id} for item_id in PANEL_CHIPS + (0,)]
        chip_list.validateNow()
        widget.equipBtn.addEventListener(events.MOUSE_CLICK, local_chip_equip, False, 0, True)
        proxy._localChipLevelHandlers = []
        for lv in LEVELS:
            handler = level_click(lv)
            proxy._localChipLevelHandlers.append(handler)  # keep weak refs alive
            try:
                getattr(widget, 'lv%dMc' % lv).addEventListener(
                    events.MOUSE_CLICK, handler, False, 0, True)
            except Exception as exc:
                log('Local chip level row %d not clickable: %r' % (lv, exc))
        refresh(proxy)
        log('Local chip panel opened equipped=%r level=%r' % (proxy.selectItemId, proxy.selectLevel))

    def close_panel(proxy):
        proxy.widget = None
        proxy.selectItemId = None
        proxy.selectItem = None
        proxy.selectLevel = None
        proxy._localChipLevelHandlers = []

    override(panel, 'initPanel', init_panel, active)
    override(panel, 'unRegisterPanel', close_panel, active)


def _native_tables(state, item_id, level, profile):
    """(reverse_data, flag_data) for offline_chip_native.apply.

    Prefer native tables cached in state by the runtime hook
    ('native_passive_skill_reverse_data' / 'native_skill_flag_data').
    Fallback: synthesize the row for this chip only -- attr 113 from the
    profile reload_speed and flagIds from offline_chip_effects.SKILL_FLAGS;
    syncType 2 when the flag type is in SYNC_ALL_FLAG_TYPES.
    """
    reverse = state.get('native_passive_skill_reverse_data')
    flag_data = state.get('native_skill_flag_data')
    if reverse is None or flag_data is None:
        import sys
        mods = sys.modules
        rmod = mods.get('data.passive_skill_reverse_data')
        fmod = mods.get('data.skill_flag_data')
        if reverse is None and rmod is not None and isinstance(getattr(rmod, 'data', None), dict):
            reverse = rmod.data
        if flag_data is None and fmod is not None and isinstance(getattr(fmod, 'data', None), dict):
            flag_data = fmod.data
        if reverse is None or flag_data is None:
            for _n, mod in list(mods.items()):
                if mod is None:
                    continue
                r = getattr(mod, 'passive_skill_reverse_data', None)
                f = getattr(mod, 'skill_flag_data', None)
                rd = getattr(mod, 'data', None)
                if reverse is None and isinstance(r, dict) and r:
                    reverse = r
                elif reverse is None and isinstance(rd, dict) and _n.endswith('passive_skill_reverse_data'):
                    reverse = rd
                if flag_data is None and isinstance(f, dict) and f:
                    flag_data = f
                elif flag_data is None and isinstance(rd, dict) and _n.endswith('skill_flag_data'):
                    flag_data = rd
    if reverse is not None and flag_data is not None:
        state['local_chip_tables_source'] = 'native'
        return reverse, flag_data
    state['local_chip_tables_source'] = 'synthetic'
    try:
        import offline_chip_effects as fx
    except ImportError:
        from . import offline_chip_effects as fx
    cid = offline_chip_native.canonical(item_id)
    sid = cid + offline_chip_native.SKILL_OFFSET if cid else 0
    flags = list((getattr(fx, 'SKILL_FLAGS', {}).get(sid) or {}).get(level, ()))
    props = []
    if profile.get('reload_speed'):
        props.append({'attrId': 113, 'attrVal': float(profile['reload_speed'])})
    reverse = {(sid, level): {'propInfo': props, 'flagIds': flags}} if sid else {}
    types = getattr(fx, 'FLAG_TYPES', {})
    sync_all = getattr(fx, 'SYNC_ALL_FLAG_TYPES', frozenset())
    flag_data = dict((f, {'syncType': 2 if types.get(f, f) in sync_all else 1})
                     for f in flags)
    return reverse, flag_data


def apply_loadout(player, state, item_id, level=None):
    """Set the battle chip/level and refresh the native reload speed.

    Native loadAmmoSpeedAddRatio defaults to 1.0 and is a multiplier.  The
    base is re-captured whenever the native value no longer equals the value
    this module last wrote (new entity, respawn or another native buff), so
    the chip bonus is never stacked twice nor applied to a stale base.
    """
    if level is None:
        level = state.get('local_chip_selected_level', 1)
    item_id, level = normalise(item_id, level)
    profile = get_profile(item_id, level)
    reverse, flag_data = _native_tables(state, item_id, level, profile)
    legacy = None
    if offline_chip_native.STATE_KEY not in state and state.get('active_local_chip'):
        # old code wrote loadAmmoSpeedAddRatio = 1.0*(1+r) and recorded nothing usable
        legacy = (state.get('active_local_chip'), state.get('active_local_chip_level', 1))
    offline_chip_native.apply(player, state, reverse, flag_data, item_id, level,
                              legacy_item=legacy)
    value = getattr(player, 'loadAmmoSpeedAddRatio', None)
    nst = state.get(offline_chip_native.STATE_KEY) or {}
    state['local_chip_base_reload_speed'] = nst.get('bases', {}).get('loadAmmoSpeedAddRatio')
    state['local_chip_written_reload_speed'] = value
    state['local_chip_medicine_duration'] = offline_chip_native.duration_multiplier(
        nst.get('props', []), 134)
    state['local_chip_drink_duration'] = offline_chip_native.duration_multiplier(
        nst.get('props', []), 135)
    state['active_local_chip'] = item_id
    state['active_local_chip_level'] = level
    state['local_chip_profile'] = dict(profile)
    # Profile fallback when native props lack attr134/135 (synthetic rows).
    _attrs = set(p.get('attrId') for p in nst.get('props', []))
    if 134 not in _attrs and profile.get('medicine_speed'):
        state['local_chip_medicine_duration'] = max(0.1, 1.0 - profile['medicine_speed'])
    if 135 not in _attrs and profile.get('drink_speed'):
        state['local_chip_drink_duration'] = max(0.1, 1.0 - profile['drink_speed'])
    # rate = 1/duration (0.7 duration -> 1/.7); duration keys are authoritative.
    state['local_chip_medicine_rate'] = 1.0 / max(0.1, state.get('local_chip_medicine_duration') or 1.0)
    state['local_chip_drink_rate'] = 1.0 / max(0.1, state.get('local_chip_drink_duration') or 1.0)
    state['local_chip_bullet_multiplier'] = 1 + profile.get('bullet_damage', 0)
    recalc = getattr(getattr(player, 'ap', None), 'recalcSpeed', None)
    if recalc is not None:
        recalc()
    return profile


def install_reapply(player_getter, state):
    """Expose state['apply_local_chip_loadout'](owner=None) for root resets."""
    def reapply(owner=None):
        player = owner if owner is not None else player_getter()
        if player is None:
            return None
        return apply_loadout(player, state, state.get('local_chip_selected', 0),
                             state.get('local_chip_selected_level', 1))
    state['apply_local_chip_loadout'] = reapply
    return reapply


def install_movement(player, state, override, active):
    cls = type(player.ap)
    original = getattr(cls, '_hypLobbyOriginal__calcSpeedMultiplier', cls._calcSpeedMultiplier)

    def move_speed(controller):
        result = original(controller)
        bonus = (state.get('local_chip_profile') or {}).get('move_speed', 0)
        if 'groundSpeedRatio' in offline_chip_native.applied_scalar(state):
            bonus = 0  # native groundSpeedRatio owns it; avoid double apply
        if (bonus and controller is getattr(player, 'ap', None)
                and not player.inParachuting() and not player.isOnPlane()
                and not player.isOnVehicle() and not player.ap.lockedSpeed):
            controller.speedMultiplier *= 1 + bonus
        return result

    override(player.ap, '_calcSpeedMultiplier', move_speed, active)
