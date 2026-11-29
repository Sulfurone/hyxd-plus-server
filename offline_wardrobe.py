# -*- coding: utf-8 -*-
"""Local closet using the installed client's item cards and equip slots."""
import json
import os
import traceback
import uuid


OUTFIT = 'I:/hyxd/hyp/_local_server/local-outfit.json'
# Cosmetic equipment that is already preserved when a local round starts.
CATEGORIES = ((15, 57, '上衣'), (16, 58, '外套'), (18, 59, '裤装'),
              (19, 60, '鞋履'), (17, 61, '手套'))
OPTIONAL_CATEGORIES = frozenset((16, 17))
SLOTS = dict((category, slot) for category, slot, _ in CATEGORIES)
LABELS = dict((category, name) for category, _, name in CATEGORIES)


def build_catalog(defs, names, sex):
    catalog = {}
    for category, slot, _ in CATEGORIES:
        # 84–88xxx are the installed cosmetics. Exclude utility gear with
        # the same slot type, such as the field camouflage suit.
        items = [item for item, data in sorted(defs.items())
                 if 84000 <= item < 89000 and data.get('type') == category
                 and slot in data.get('slotId', ()) and data.get('sexReq', sex) == sex
                 and names.get(item, {}).get('nameChs')]
        catalog[category] = items
    return catalog


def read_outfit(path, catalog):
    for filename in (path, path + '.previous'):
        try:
            with open(filename, 'rb') as stream:
                raw = json.load(stream)
            return dict((int(k), v) for k, v in raw.items()
                        if k.isdigit() and v in catalog.get(int(k), ()))
        except (IOError, ValueError, AttributeError, TypeError):
            continue
    return {}


def write_outfit(path, outfit):
    temp, previous = path + '.tmp', path + '.previous'
    with open(temp, 'wb') as stream:
        stream.write(json.dumps(outfit, sort_keys=True).encode('ascii'))
    if os.path.exists(path):
        if os.path.exists(previous):
            os.remove(previous)
        os.rename(path, previous)
    try:
        os.rename(temp, path)
    except OSError:
        if os.path.exists(previous) and not os.path.exists(path):
            os.rename(previous, path)
        raise


def install(player, state, log, ui, override, active, refresh_preview, bind_preview_drag):
    import BigWorld
    from data import item_desc_data

    warehouse, dress = ui.wareHousePanel, ui.dress

    def globals_of(proxy, name):
        cls = type(proxy)
        original = getattr(cls, '_hypLobbyOriginal_' + name, getattr(cls, name))
        return original.im_func.func_globals

    g = globals_of(dress, 'initDressData')
    native = player.clientEquipsAndInv.loadAmmo.im_func.func_globals
    props = native['combatconst'].SINGLE_EQUIPMENT_ID_PROP_MAP
    body = native['combatconst'].EQUIPMENT_SUBSLOT_BODY
    names = item_desc_data.data
    defs = g['ID'].data
    label_count = g['CUSTOMITEM_SLOTCNT_PREPAGE']
    columns = g['CUSTOMITEM_SLOTCNT_PRELINE']
    overview = g['OVERVIEW_TYPEKEY']
    ASObject, events = g['ASObject'], g['events']
    flags = g['uiConst']

    def current_outfit():
        return dict((category, getattr(player.battleAspect, props[slot], 0))
                    for category, slot, _ in CATEGORIES)

    def preview_outfit(proxy):
        refresh_preview(dict((SLOTS[category], item) for category, item in proxy.customWares.items()))

    def catalog():
        return build_catalog(defs, names, player.physique.sex)

    def apply(chosen):
        inv = player.clientEquipsAndInv
        refresh = state['refresh_local_inventory']
        changed = []
        try:
            for category, item in chosen.items():
                slot = SLOTS[category]
                old = inv.getItemInEquipment(slot, body)
                old_aspect = getattr(player.battleAspect, props[slot], 0)
                if item == 0:
                    if category not in OPTIONAL_CATEGORIES:
                        raise ValueError('Cannot clear required wardrobe slot %r' % (slot,))
                    if old is None and old_aspect == 0:
                        continue
                    if old is not None:
                        inv.removeItemInEquipment(slot, body, False, False)
                    changed.append((slot, old, old_aspect))
                    setattr(player.battleAspect, props[slot], 0)
                    player.set_battleAspect(None)
                    refresh(player, slot)
                    continue
                if not inv.checkInsertToEquipmentByItemId(player.physique.sex, item, slot, body):
                    raise ValueError('Invalid wardrobe item %r for slot %r' % (item, slot))
                if old is not None and old.itemId == item and old_aspect == item:
                    continue
                if old is not None:
                    inv.removeItemInEquipment(slot, body, False, False)
                changed.append((slot, old, old_aspect))
                new = native['Item'](int(uuid.uuid4().hex[:7], 16), item, 1, {})
                inv.insertItemToEquipment(new, slot, body)
                refresh(player, slot)
        except Exception:
            restore(inv, changed)
            raise
        if changed:
            ms = getattr(player, 'modelServer', None)
            if ms is not None and hasattr(ms, 'bodyUpdate'):
                try:
                    ms.bodyUpdateStatus = 0
                    ms.bodyUpdate()
                except Exception:
                    pass
        return changed

    def restore(inv, changed):
        for slot, old, old_aspect in reversed(changed):
            if inv.getItemInEquipment(slot, body) is not None:
                inv.removeItemInEquipment(slot, body, False, False)
            if old is not None:
                inv.insertItemToEquipment(old, slot, body)
            state['refresh_local_inventory'](player, slot)
            if old is None:
                setattr(player.battleAspect, props[slot], old_aspect)
                player.set_battleAspect(None)

    def restore_saved_outfit():
        if state.get('wardrobe_restored_for') is player:
            return
        try:
            apply(read_outfit(OUTFIT, catalog()))
            state['wardrobe_restored_for'] = player
        except Exception:
            log('Local wardrobe restore failed: %s' % traceback.format_exc())

    def tabs(proxy):
        return [{'tabIdx': 0, 'btnName': 'dressTabBtn', 'btnLabel': '服装',
                 'clsName': 'WareHousePanel_DressViewPanel', 'proxy': 'dress'}]

    def warehouse_panel(proxy, widget):
        proxy.widget = widget
        proxy.localPreviousTabs = proxy.tabList
        proxy.tabList = tabs(proxy)
        bind_preview_drag(proxy, widget.modelHit, g)
        view = widget.getInstByClsName(proxy.tabList[0]['clsName'])
        widget.addChild(view)
        widget.setChildIndex(view, 0)
        proxy.onTabChanged(view, 0)

    def warehouse_close(proxy):
        try:
            super(type(proxy), proxy).unRegisterPanel()
        finally:
            proxy.widget = None
            proxy.localProfileRotate = None
            if hasattr(proxy, 'localPreviousTabs'):
                proxy.tabList = proxy.localPreviousTabs
                del proxy.localPreviousTabs

    def group_items(proxy):
        if proxy.selType == overview:
            # Interleave categories so the overview starts with a full outfit.
            groups = [proxy.localCatalog[category] for category, _, _ in CATEGORIES]
            return [row[i] for i in range(max([len(row) for row in groups] + [0]))
                    for row in groups if i < len(row)]
        return list(proxy.localCatalog.get(proxy.selType, ()))

    def filtered(proxy, *args):
        items = group_items(proxy)
        size = max(label_count, len(items) + (-len(items) % columns))
        return items + [0] * (size - len(items))

    def caption(proxy, message=None):
        title = LABELS.get(proxy.selType, '全部服装')
        if message is None:
            selected = names.get(proxy.selectedItemId, {}).get('nameChs')
            message = '%s · %d 件' % (title, len(group_items(proxy)))
            if selected:
                message = '%s  /  %s' % (message, selected)
            if proxy.customWares != proxy.dressWares:
                message += '  ·  待保存'
        proxy.widget.nameTf.text = message

    def refresh(proxy):
        if proxy.widget is None:
            return
        grid = proxy.widget.mainList
        grid.dataArray = list(range(len(filtered(proxy))))
        grid.validateNow()
        caption(proxy)

    def dress_panel(proxy, widget):
        proxy.widget = widget
        proxy.localCatalog = catalog()
        proxy.dressTypes = [overview] + [category for category, _, _ in CATEGORIES]
        proxy.selType = overview
        proxy.dressWares = current_outfit()
        proxy.customWares = dict(proxy.dressWares)
        proxy.selectedItemId = 0
        widget.filterMc.visible = False
        proxy.initTypeList()
        proxy.initMainList()
        widget.saveBtn.enabled = False
        def on_save(*args):
            if active() and proxy.widget is widget:
                save(proxy, *args)
        def on_click(*args):
            if active() and proxy.widget is widget:
                click_card(proxy, *args)
        proxy.localWardrobeHandlers = [on_save, on_click]
        widget.saveBtn.addEventListener(events.BUTTON_CLICK, on_save, False, 0, True)
        refresh(proxy)
        BigWorld.callback(0, lambda: proxy.widget is widget and preview_outfit(proxy))
        log('Local wardrobe opened catalog=%d' % sum(map(len, proxy.localCatalog.values())))

    def dress_close(proxy):
        proxy.localWardrobeHandlers = []
        proxy.reset()

    def grid_label(proxy, *args):
        # Empty or obsolete renderers can call the label function with only
        # a data value while the scrolling list is being rebuilt.
        if len(args) < 4 or len(args[3]) < 2 or proxy.widget is None:
            return
        index = int(args[3][0].GetNumber())
        items = filtered(proxy)
        if index < 0 or index >= len(items):
            return
        card = ASObject(args[3][1])
        card.name = 'itemSlot_%d' % index
        item = items[index]
        card.slot.visible = bool(item)
        card.emptyBag.visible = not item
        if not item:
            return
        slot = card.slot
        slot.index = index
        slot.setItemSlotData(g['uiUtils'].getSlotDataByItemId(item, count=1, uuid='',
            picPath=flags.ITEM_ICON_IMAGE_RES_256,
            extraInfo={'nameType': g['clientConst'].ITEMNAME_DATATYPE_STORE}))
        slot.selected = item == proxy.selectedItemId
        slot.setTagState({'leftTop': proxy.getLeftTopTag(index),
                          'rightTop': flags.SLOT_TAG_STATE_NONE})
        slot.bGray = False
        slot.setLockTag(False)
        slot.dragable = False
        handlers = getattr(proxy, 'localWardrobeHandlers', None)
        on_click = handlers[1] if handlers and len(handlers) > 1 else proxy.onClickItemSlot
        slot.addEventListener(events.MOUSE_CLICK, on_click, False, 0, True)

    def select(proxy, item):
        category = defs.get(item, {}).get('type')
        if item not in proxy.localCatalog.get(category, ()):
            return False
        unequipped = category in OPTIONAL_CATEGORIES and proxy.customWares.get(category) == item
        if unequipped:
            proxy.selectedItemId = 0
            proxy.customWares[category] = 0
        else:
            proxy.selectedItemId = item
            proxy.customWares[category] = item
        proxy.widget.saveBtn.enabled = proxy.customWares != proxy.dressWares
        refresh(proxy)
        preview_outfit(proxy)
        if proxy.widget.saveBtn.enabled:
            if unequipped:
                caption(proxy, '待保存 · 已卸下%s' % LABELS[category])
            else:
                caption(proxy, '待保存 · %s' % names[item]['nameChs'])
        return True

    def click_card(proxy, *args):
        try:
            event = ASObject(args[3][0])
            if event.buttonIdx == flags.LEFT_BUTTON:
                select(proxy, int(event.currentTarget.data.itemId))
        except Exception:
            log('Local wardrobe click failed: %s' % traceback.format_exc())

    def save(proxy, *args):
        valid = dict((k, v) for k, v in proxy.customWares.items()
                     if v in proxy.localCatalog.get(k, ())
                     or (v == 0 and k in OPTIONAL_CATEGORIES))
        delta = dict((k, v) for k, v in valid.items() if proxy.dressWares.get(k) != v)
        if not delta:
            return False
        stored = dict((k, v) for k, v in valid.items() if v)
        changed = []
        try:
            changed = apply(delta)
            write_outfit(OUTFIT, stored)
        except Exception:
            restore(player.clientEquipsAndInv, changed)
            log('Local wardrobe save failed: %s' % traceback.format_exc())
            caption(proxy, '保存失败，请重试')
            return False
        proxy.dressWares = dict(proxy.customWares)
        proxy.widget.saveBtn.enabled = False
        refresh(proxy)
        preview_outfit(proxy)
        caption(proxy, '已保存 · 下局使用这套搭配')
        log('Local wardrobe saved slots=%r' % sorted(delta))
        return True

    for proxy, name, method in (
            (warehouse, '_getTabList', tabs), (warehouse, 'initPanel', warehouse_panel),
            (warehouse, 'unRegisterPanel', warehouse_close),
            (warehouse, 'refreshRedPoint', lambda proxy: None),
            (dress, 'initPanel', dress_panel), (dress, 'unRegisterPanel', dress_close),
            (dress, 'getFilteredDressData', filtered), (dress, 'refreshDressView', refresh),
            (dress, 'mainListLabelFunction', grid_label), (dress, 'onClickItemSlot', click_card),
            (dress, 'handleSaveBtnClick', save)):
        override(proxy, name, method, active)
    restore_saved_outfit()
    return select, save
