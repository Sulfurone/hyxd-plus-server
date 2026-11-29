# -*- coding: utf-8 -*-
"""Bind the installed character panels to the offline profile and chip catalog."""


def fill_profile(proxy, widget, player, stats, native):
    proxy.widget = widget
    widget.visible = True
    profile = widget.infoPanel
    summary = profile.summaryMc
    summary.roleNameTf.text = player.roleName or '本地角色'
    summary.mottoTf.text = '离线档案 · 本次启动的单人对局'
    summary.levelTf.text = str(player.lv)
    summary.editBtn.visible = False
    next_level = native['LUD'].data.get(player.lv, {}).get('upExp', 0)
    summary.lvInfoBar.visible = next_level > 0
    if next_level > 0:
        summary.lvInfoBar.maxValue = next_level
        summary.lvInfoBar.currentValue = max(0, min(player.exp, next_level))
    gender = getattr(player, 'realGender', 0) or player.physique.sex
    summary.photoMc.icon.fitSize = True
    summary.photoMc.icon.loadImage(native['uiConst'].REALGENDER_ICON_RES % gender)

    played, wins = stats.get('played', 0), stats.get('wins', 0)
    kills, deaths = stats.get('kills', 0), stats.get('deaths', 0)
    profile.winMc.winCntTf.text = str(wins)
    profile.winMc.matchCntTf.text = str(played)
    profile.winMc.winRateTf.text = '%.2f %%' % (100.0 * wins / max(1, played))
    profile.killMc.killCntTf.text = str(kills)
    profile.killMc.killRateTf.text = '%.2f' % (float(kills) / max(1, deaths))
    profile.rankMc.visible = True
    profile.rankMc.rankText.text = '离线单人'
    profile.rankMc.rankIcon.visible = False
    for name in ('achieveShowMc', 'bestWeaponMc', 'bestToolMc', 'achievementMc', 'medalMc'):
        getattr(profile, name).visible = False
    widget.modelHit.visible = False


def install_chip_catalog(panel, state, log, override, active, equipped_items, equip_levels):
    cls = type(panel)
    native_init = getattr(cls, '_hypLobbyOriginal_initUI', cls.initUI)
    native = native_init.im_func.func_globals
    events, ASObject = native['events'], native['ASObject']
    ui_utils, flags = native['uiUtils'], native['uiConst']
    names, rows = native['IDD'].data, native['ICLD'].data
    levels = (1, 2, 3)
    catalog = tuple(item for item in range(3004, 3021)
                    if item in names and all((item, level) in rows for level in levels))
    equipped_items = frozenset(equipped_items)

    def can_equip(item, level):
        return item == 0 or (item in equipped_items and level in equip_levels)

    def label(item):
        return names.get(item, {}).get('nameChs', '不装备')

    def fill_slot(slot, item, level):
        slot.dragable = False
        slot.setItemSlotData(ui_utils.getSlotDataByItemId(
            item, picPath=flags.ITEM_ICON_IMAGE_RES_256,
            extraInfo={'lv': level, 'nameType': native['clientConst'].ITEMNAME_DATATYPE_STORE}))
        slot.setLockTag(False)

    def refresh(proxy):
        item, level = proxy.selectItemId, proxy.selectLevel
        widget = proxy.widget
        selected = (item == state.get('local_chip_selected', 0)
                    and (not item or level == state.get('local_chip_selected_level', 1)))
        allowed = can_equip(item, level)
        title = label(item)
        if item:
            title = 'Lv.%d  %s' % (level, title)
            if selected:
                title += ' · 已装备'
            elif not allowed:
                title += ' · 图鉴预览'
        widget.nameText.text = title
        widget.equipBtn.enabled = allowed and not selected
        for tier in levels:
            row = getattr(widget, 'lv%dMc' % tier)
            row.visible = bool(item)
            if item:
                row.lvIcon.gotoAndStop('level%d' % tier)
                row.opMc.visible = False
                desc = rows[item, tier]['desc'].strip().replace('\n', '<br/>')
                row.descMc.htmlText = ('<font color="#e7d3a7">%s</font>' if tier == level else '%s') % desc
        art = proxy.localChipPreview
        art.visible = bool(item)
        if item:
            fill_slot(art.slot, item, level)
            art.lvIcon.gotoAndStop('level%d' % level)

    def select(proxy, item, level):
        if item != 0 and item not in catalog:
            return
        proxy.selectItemId, proxy.selectLevel = item, level
        proxy.refreshChipList()
        refresh(proxy)

    def equip(proxy):
        item, level = proxy.selectItemId, proxy.selectLevel
        if not can_equip(item, level):
            return
        state['local_chip_selected'] = item
        state['local_chip_selected_level'] = level if item else 1
        proxy.refreshChipList()
        refresh(proxy)
        log('Local chip equipped item=%r level=%r' % (item, level))

    def init_panel(proxy, widget):
        proxy.widget = widget
        widget.visible = True
        proxy.selectItemId = state.get('local_chip_selected', 0) or (catalog[0] if catalog else 0)
        if proxy.selectItemId not in catalog:
            proxy.selectItemId = 0
        proxy.selectLevel = state.get('local_chip_selected_level', 1)
        art = widget.getInstByClsName('ChipPanel_ChipItem')
        art.gotoAndStop('type1')
        art.chipName.visible = False
        art.unlockTxt.visible = False
        art.lvUpIcon.visible = False
        art.mouseEnabled = False
        art.mouseChildren = False
        hit = widget.chipHit
        scale = min(hit.width / max(1.0, art.width), hit.height / max(1.0, art.height)) * 0.8
        art.scaleX = art.scaleY = scale
        art.x = hit.x + (hit.width - art.width) / 2.0
        art.y = hit.y + (hit.height - art.height) / 2.0
        widget.addChild(art)
        proxy.localChipPreview = art
        hit.visible = False
        widget.videoBtn.visible = False

        def on_select(*args):
            if active() and proxy.widget is widget:
                card = ASObject(args[3][0]).currentTarget
                select(proxy, int(card.itemId), int(card.previewLevel))

        def render(*args):
            if proxy.widget is not widget or len(args) < 4 or len(args[3]) < 2:
                return
            item = int(ASObject(args[3][0]).itemId)
            card = ASObject(args[3][1])
            equipped = item == state.get('local_chip_selected', 0)
            level = state.get('local_chip_selected_level', 1) if equipped else 1
            card.gotoAndStop('type1')
            card.itemId, card.previewLevel = item, level
            card.chipName.text = label(item)
            card.unlockTxt.visible = False
            card.lvUpIcon.visible = False
            card.lvIcon.visible = bool(item)
            card.lvIcon.gotoAndStop('level%d' % level)
            card.slot.visible = bool(item)
            if item:
                fill_slot(card.slot, item, level)
                card.slot.bGray = not can_equip(item, level)
                card.slot.selected = item == proxy.selectItemId
                tag = flags.SLOT_LEFT_TOP_EQUIP if equipped else flags.SLOT_TAG_STATE_NONE
                card.slot.setTagState({'leftTop': tag})
            card.addEventListener(events.MOUSE_CLICK, on_select, False, 0, True)

        def on_equip(*args):
            if active() and proxy.widget is widget:
                equip(proxy)

        def tier_click(level):
            def handler(*args):
                if active() and proxy.widget is widget:
                    select(proxy, proxy.selectItemId, level)
            return handler

        widget.chipList.itemRenderer = 'ChipPanel_ChipItem'
        widget.chipList.lableFunction = render
        widget.chipList.dataArray = [{'itemId': item} for item in catalog + (0,)]
        widget.chipList.validateNow()
        widget.equipBtn.addEventListener(events.MOUSE_CLICK, on_equip, False, 0, True)
        proxy.localChipHandlers = [on_equip, on_select, render]
        for level in levels:
            handler = tier_click(level)
            proxy.localChipHandlers.append(handler)
            getattr(widget, 'lv%dMc' % level).addEventListener(events.MOUSE_CLICK, handler, False, 0, True)
        refresh(proxy)
        log('Local chip catalog opened items=%d' % len(catalog))

    def close_panel(proxy):
        proxy.widget = None
        proxy.selectItemId = None
        proxy.selectLevel = None
        proxy.selectItem = None
        proxy.localChipPreview = None
        proxy.localChipHandlers = []

    override(panel, 'initPanel', init_panel, active)
    override(panel, 'unRegisterPanel', close_panel, active)
