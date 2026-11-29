# -*- coding: utf-8 -*-
"""Local parachuting and map item adapters for the original client."""
import sys
import time
import math
import random
import uuid
import traceback
import copy

import BigWorld
import Math
import gameglobal


AUTO_PARACHUTE_HEIGHT = 150.0
LOOT_ITEMS_PER_HEAP = 5
LOOT_NEARBY_HEAPS = 48
LOOT_SPAWN_DISTANCE = 140.0
LOOT_UNLOAD_DISTANCE = 175.0
LOOT_ACTIVE_LIMIT = 220
LOOT_SPAWN_BATCH = 24
LOOT_EVICT_MARGIN = 15.0

# Exact world coordinates of all 21 marked "H" helipads on the Hukou map
# (resolved across all 6,400 chunks exclusively from cj_decal0280_pd_a_2642.tga).
HUKOU_HELIPADS = (
    (-2679.38, 97.34, -1603.90),
    (-2493.23, 63.35, 913.90),
    (-2483.23, 57.77, 1119.37),
    (-2469.49, 66.46, 891.98),
    (-2457.88, 57.77, 1112.14),
    (-2432.61, 57.77, 1105.62),
    (-2269.56, 62.26, 2532.67),
    (-2240.02, 62.24, 2543.95),
    (-1462.39, 90.74, 512.50),
    (-897.24, 116.02, -1306.86),
    (-715.62, 102.52, -1402.76),
    (-697.98, 101.83, -1417.67),
    (-660.07, 53.20, -67.28),
    (-650.45, 53.13, -38.56),
    (-628.12, 53.15, -47.97),
    (-474.51, 75.17, 2878.02),
    (-339.54, 62.22, -1137.21),
    (-326.64, 62.22, -1157.87),
    (681.67, 84.13, 1108.92),
    (708.66, 84.30, 1125.85),
    (920.30, 72.63, -2243.06),
)
HELIPAD_SPAWN_DISTANCE = 320.0
HELIPAD_OCCUPIED_RADIUS = 16.0
HELIPAD_MAX_ACTIVE = 3

# Weapons whose 3.0.43 IPTD/PWSRD attachment compatibility entries are incomplete,
# mapped to an equivalent weapon in the same family whose entries are complete.
WEAPON_PART_TEMPLATES = (
    (10208, 10204),  # AUG <- S-ACR (matchParts [2, 3, 4, 5, 7])
    (10201, 10206),  # M16A4 <- Type 95 (matchParts [2, 3, 4, 7])
    (10207, 10206),  # ZH-05 <- Type 95 (respecting forceParts on slot 2)
    (10107, 10106),  # Val <- SVD (respecting forceParts on slot 2)
    (10404, 10403),  # QBS-09 <- SK12 (matchParts [3])
)


def restore_part_compatibility(item_defs, weapon_defs, weapon_slots, part_module, reverse_module, constants):
    """Restore incomplete IPTD and PWSRD weapon-attachment compatibility tables."""
    if part_module is None:
        return {}
    part_defs = part_module.data
    updated_parts = dict(part_defs)
    reverse_data = getattr(reverse_module, 'data', None) if reverse_module is not None else None
    updated_reverse = dict(reverse_data) if isinstance(reverse_data, dict) else None
    muzzle_slot = getattr(constants, 'EQUIPMENT_SUBSLOT_GUN_PIPE', 3)

    # Restore older class-specific muzzle items (sniper 20501-20503, SMG 20301-20303).
    for family, prefix in ((101, 20500), (103, 20300)):
        compatible = tuple(sorted(
            gun for gun, data in weapon_slots.items()
            if gun // 100 == family and muzzle_slot in data.get('matchParts', ())))
        if not compatible:
            continue
        for suffix in (1, 2, 3):
            item_id = prefix + suffix
            template = part_defs.get(20400 + suffix)
            if item_id in item_defs and template is not None:
                if item_id not in updated_parts:
                    updated_parts[item_id] = dict(template, forGun=compatible)
                if updated_reverse is not None:
                    positions = tuple(updated_parts[item_id].get('position', (muzzle_slot,))) or (muzzle_slot,)
                    for gun in updated_parts[item_id].get('forGun', ()):
                        updated_reverse.setdefault((item_id, gun), positions)

    # Restore weapons missing from IPTD / PWSRD (e.g. AUG 10208, M16A4 10201, ZH-05 10207, QBS-09 10404).
    for gun, template_gun in WEAPON_PART_TEMPLATES:
        wslot = weapon_slots.get(gun)
        if not wslot:
            continue
        match_parts = set(wslot.get('matchParts', ()))
        forced_parts = set(entry[0] for entry in wslot.get('forceParts', ()))
        allowed = match_parts - forced_parts
        for part_id, pdata in list(updated_parts.items()):
            if 30000 <= part_id < 40000:
                continue
            for_gun = pdata.get('forGun', ())
            if template_gun not in for_gun:
                continue
            positions = tuple(pos for pos in pdata.get('position', ()) if pos in allowed)
            if not positions:
                continue
            template_idx = list(for_gun).index(template_gun)
            new_for_gun = tuple(for_gun) if gun in for_gun else tuple(for_gun) + (gun,)
            new_pdata = None
            if new_for_gun != for_gun:
                new_pdata = dict(pdata, forGun=new_for_gun)
            # Extend parallel per-gun capacity array (used by equipments.calcAmmoCapacity)
            # so magazine attachments (20801/20802/20803) never raise IndexError on reload.
            cap_val = pdata.get('capacity')
            if isinstance(cap_val, (tuple, list)) and template_idx < len(cap_val):
                gun_idx = list(new_for_gun).index(gun)
                if len(cap_val) <= gun_idx:
                    cap_list = list(cap_val)
                    while len(cap_list) <= gun_idx:
                        cap_list.append(cap_val[template_idx])
                    if new_pdata is None:
                        new_pdata = dict(pdata)
                    new_pdata['capacity'] = tuple(cap_list)
            # Copy per-gun scope camera/FOV calibration dicts if present.
            for dict_key in ('cameraPosList', 'nearPlaneList', 'projectionCtrlFovList'):
                mapping = pdata.get(dict_key)
                if isinstance(mapping, dict) and template_gun in mapping and gun not in mapping:
                    if new_pdata is None:
                        new_pdata = dict(pdata)
                    copied = dict(mapping)
                    copied[gun] = mapping[template_gun]
                    new_pdata[dict_key] = copied
            if new_pdata is not None:
                updated_parts[part_id] = new_pdata
            if updated_reverse is not None and (part_id, gun) not in updated_reverse:
                updated_reverse[(part_id, gun)] = positions

    # Ensure every weapon's own bulletType lists that weapon in IPTD.forGun.
    for gun, wdata in weapon_defs.items():
        ammo_id = wdata.get('bulletType')
        if not ammo_id or ammo_id not in updated_parts:
            continue
        pdata = updated_parts[ammo_id]
        for_gun = pdata.get('forGun', ())
        if gun not in for_gun:
            updated_parts[ammo_id] = dict(pdata, forGun=tuple(for_gun) + (gun,))

    if updated_parts != part_defs:
        part_module.data = part_defs = updated_parts
    if updated_reverse is not None and updated_reverse != reverse_data:
        reverse_module.data = updated_reverse
    return part_defs


def find_module(suffix):
    return next((module for name, module in sys.modules.items()
                 if name.lower().endswith(suffix.lower())), None)


def install_map_markers(player, log):
    commands = player.setMarkPos.im_func.func_globals['serverCmd']
    original = getattr(commands, '_hypOriginalSetMark', commands.setMark)
    commands._hypOriginalSetMark = original
    default_type = original.func_defaults[0]

    def set_mark(isReset, pos, markType=default_type):
        if not gameglobal.isOffline:
            return original(isReset, pos, markType)
        owner = BigWorld.player()
        if owner is None or not owner.inWorld:
            return
        # Map clicks normally wait for the Cell to acknowledge the mark.
        try:
            owner.onSetMark(owner.id, isReset, pos, markType)
        except Exception:
            log('Local map mark effect failed: %s' % traceback.format_exc())
            owner.markPos[owner.id] = None if isReset else pos
            owner.refreshMarkPos()

    commands.setMark = set_mark


def item_uuid():
    # Windows Python 2 uses a 32-bit C long. Larger IDs become PyLong and the
    # original Scaleform bridge serializes those as strings (area headings).
    return int(uuid.uuid4().hex[:7], 16)


def ui_uuid(value):
    if isinstance(value, str):
        value = int(value[:13], 16)
    return int(value % 0x3fffffff)


def set_status(owner, status, log):
    old = owner.avatarStatus
    if old != status:
        owner.avatarStatus = status
        owner.refreshAvatarStatus(old)
        log('Local parachute status=%r->%r position=%r' % (old, status, owner.position))


def start_drop(owner, state, log):
    types = owner.refreshAvatarStatus.im_func.func_globals['gametypes']
    if (owner.hp <= 0 or owner.isOnVehicle() or owner.inParachuting() or owner.isOnPlane()
            or getattr(getattr(owner, 'moveState', None), 'isClimbState', False)
            or getattr(owner, 'climbCode', '') or state.get('drop_pending')):
        return
    position = owner.position
    hit = BigWorld.collide(owner.spaceID, (position.x, position.y + 2, position.z),
                           (position.x, -1000, position.z))
    if hit is None:
        log('Local parachute start deferred: ground geometry unavailable')
        return
    height = hit[0].y + 600
    state['drop_pending'] = True
    owner.physics.teleport(Math.Vector3(position.x, height, position.z))

    def begin(attempt=0):
        if owner.position.y < height - 100:
            if attempt < 10:
                BigWorld.callback(0.1, lambda: begin(attempt + 1))
            else:
                state['drop_pending'] = False
                log('Local parachute start failed: high altitude teleport was not applied')
            return
        state['drop_pending'] = False
        owner.initParachuteParams()
        set_status(owner, types.AVATAR_STATUS_STARTPARACHUTING, log)

    BigWorld.callback(0.1, begin)


def wingsuit_heading(state, camera_yaw):
    if 'wingsuit_heading' not in state:
        flight = state.get('local_flight')
        state['wingsuit_heading'] = (flight.get('yaw', camera_yaw)
                                     if flight and flight['phase'] == 'parachuting' else camera_yaw)
    return state['wingsuit_heading']


def turn_wingsuit(heading, elapsed, left, right):
    heading += (int(right) - int(left)) * elapsed * 1.4
    return (heading + math.pi) % (2 * math.pi) - math.pi


def remove_wingsuit_pose(state):
    pose = state.pop('wingsuit_pose', None)
    if pose is not None:
        model, _, servo = pose
        if servo in model.motors:
            model.delMotor(servo)


def update_wingsuit_view(owner, state, flying):
    camera = gameglobal.rds.cam
    target = state.get('wingsuit_camera')
    if not flying:
        state.pop('wingsuit_heading', None)
        state.pop('wingsuit_control_at', None)
        remove_wingsuit_pose(state)
        if target is not None:
            state.pop('wingsuit_camera')
            if camera.cc.target is target:
                camera.resetCamera()
        return
    yaw = wingsuit_heading(state, BigWorld.dcursor().yaw)
    pose = state.get('wingsuit_pose')
    if pose is None or pose[0] is not owner.model:
        remove_wingsuit_pose(state)
        transform = Math.Matrix()
        servo = BigWorld.Servo(transform)
        pose = state['wingsuit_pose'] = (owner.model, transform, servo)
    _, transform, servo = pose
    transform.setRotateY(yaw)
    transform.translation = owner.position
    owner.model.yaw = yaw
    if servo not in owner.model.motors:
        owner.model.addMotor(servo)
    # A live position provider follows physics at render time. Freeze its
    # rotation so camera orbit only uses the direction cursor, not body yaw.
    if target is None:
        owner.stopShakeCamera()
        BigWorld.dcursor().roll = 0
        target = state['wingsuit_camera'] = BigWorld.PlayerMatrixFixRotate()
    if camera.cc.target is not target:
        camera.cc.target = target


def install_parachute(player, state, log):
    commands = find_module('helpers.servercmd')
    types = player.refreshAvatarStatus.im_func.func_globals['gametypes']
    keys = player.setVehiclePhysics.im_func.func_globals['keys']
    turn_keys = (keys.KEY_A, keys.KEY_D)
    statuses = {'startParachuting': types.AVATAR_STATUS_STARTPARACHUTING,
                'startParachutingInCombat': types.AVATAR_STATUS_PARACHUTING_IN_COMBAT,
                'startOpenParachut': types.AVATAR_STATUS_PARACHUTE_OPEN,
                'startLanding': types.AVATAR_STATUS_IN_COMBAT}
    for name, status in statuses.items():
        original = getattr(commands, '_hypOriginal_' + name, getattr(commands, name))
        setattr(commands, '_hypOriginal_' + name, original)

        def change(status=status, original=original, name=name):
            if not gameglobal.isOffline:
                return original()
            owner = BigWorld.player()
            if name == 'startOpenParachut':
                if owner.avatarStatus == types.AVATAR_STATUS_PARACHUTING_IN_COMBAT:
                    status = types.AVATAR_STATUS_PATACHUTE_OPEN_IN_COMBAT
                elif owner.avatarStatus not in types.AVATAR_STATUS_STARTPARACHUTING_SET:
                    return
            set_status(owner, status, log)

        setattr(commands, name, change)

    cls = type(player)
    ground_original = getattr(cls, '_hypOriginalAirGroundDistance', player.getDistanceFromGround.im_func)
    cls._hypOriginalAirGroundDistance = ground_original

    def ground_distance(owner, checkWater=False, position=None):
        if not gameglobal.isOffline or not owner.inParachuting() or position is not None:
            return ground_original(owner, checkWater, position)
        # An old rendered body can still be on the ground as the real player
        # exits the aircraft or is teleported for practice.
        return ground_original(owner, checkWater, owner.position)

    cls.getDistanceFromGround = ground_distance
    original_tick = getattr(cls, '_hypOriginalParachutingTick', player.startParachutingTick.im_func)
    cls._hypOriginalParachutingTick = original_tick
    tick_interval = original_tick.func_globals['PARACHUTING_TICK_INTERVAL']

    def parachuting_tick(owner):
        if not gameglobal.isOffline or owner.avatarStatus != types.AVATAR_STATUS_STARTPARACHUTING:
            return original_tick(owner)
        if not owner.inWorld:
            return
        previous = getattr(owner, 'parachutingTick', None)
        if previous:
            BigWorld.cancelCallback(previous)
        owner.parachutingTick = BigWorld.callback(tick_interval, owner.startParachutingTick)
        height = owner.getDistanceFromGround(checkWater=True)
        if height is not None and 0 <= height <= AUTO_PARACHUTE_HEIGHT:
            commands.startOpenParachut()
            return
        owner.refreshFallingSpeed()
        owner.recordVelocity()
        owner.refreshMarker()
        owner.refreshCameraRoll()
        owner.refreshParachtingAction()
        owner.refreshProjectionNearPlane()

    cls.startParachutingTick = parachuting_tick
    original_speed = getattr(cls, '_hypOriginalFallingSpeed', player.refreshFallingSpeed.im_func)
    cls._hypOriginalFallingSpeed = original_speed

    def falling_speed(owner):
        if not gameglobal.isOffline or owner.avatarStatus != types.AVATAR_STATUS_STARTPARACHUTING:
            return original_speed(owner)
        dc = BigWorld.dcursor()
        steering = not owner.ap.needShowCursor()
        if steering:
            dc.canRotate = True
        now = owner.getServerTime()
        previous = state.get('wingsuit_control_at', now)
        elapsed = max(0.0, min(0.1, now - previous))
        state['wingsuit_control_at'] = now
        forward = owner.ap.forwardMagnitude - owner.ap.backwardMagnitude if steering else 0.0
        heading = wingsuit_heading(state, dc.yaw)
        if steering:
            left, right = [bool(BigWorld.getKeyDownState(key, 0)) for key in turn_keys]
            heading = turn_wingsuit(heading, elapsed, left, right)
            state['wingsuit_heading'] = heading
        # Use the model-directed mode the client already uses for canopies.
        # The filter and model both follow the chosen heading.
        owner.filter.yaw = heading
        owner.model.yaw = heading
        owner.physics.modelDirected = True
        dive = max(0.0, min(1.0, -dc.pitch / 1.5))
        horizontal = max(12.0, 24.0 + 12.0 * forward - 8.0 * dive)
        vertical = -(23.0 + 30.0 * dive)
        owner.physics.setVelocity(0, vertical, horizontal, 2, None)
        owner.physics.maxVelocity = horizontal
        owner.physics.maxTopVelocity = (0, vertical, horizontal)
        owner.lastPosInfo = (owner.position, now)

    cls.refreshFallingSpeed = falling_speed
    original_camera_roll = getattr(cls, '_hypOriginalAirCameraRoll', player.refreshCameraRoll.im_func)
    cls._hypOriginalAirCameraRoll = original_camera_roll

    def camera_roll(owner):
        if not gameglobal.isOffline or owner.avatarStatus != types.AVATAR_STATUS_STARTPARACHUTING:
            return original_camera_roll(owner)

    cls.refreshCameraRoll = camera_roll

    def update_view(owner):
        update_wingsuit_view(owner, state, owner.avatarStatus == types.AVATAR_STATUS_STARTPARACHUTING)

    state['update_wingsuit_view'] = update_view

    original = getattr(type(player), '_hypOriginalWorldHandleKeyEvent',
                       player.handleKeyEvent.im_func)
    type(player)._hypOriginalWorldHandleKeyEvent = original
    drop_key = keys.KEY_F8

    def handle_key(owner, is_down, key, mods):
        if gameglobal.isOffline and is_down:
            if key == drop_key:
                try:
                    start_drop(owner, state, log)
                except Exception:
                    log('Local parachute start failed: %s' % traceback.format_exc())
                return True
            if (key in turn_keys and owner.avatarStatus == types.AVATAR_STATUS_STARTPARACHUTING
                    and not owner.ap.needShowCursor()):
                return True
        return original(owner, is_down, key, mods)

    type(player).handleKeyEvent = handle_key
    log('Local parachute controls ready: F8 practice, A/D wingsuit turn')


def install_loot(player, state, log):
    module = find_module('helpers.droppeditemmanager')
    commands = find_module('helpers.servercmd')
    if module is None:
        raise RuntimeError('Original dropped item manager is not loaded')
    fake = module.FakeEntity
    inventory = player.clientEquipsAndInv
    native = inventory.loadAmmo.im_func.func_globals
    Item, constants = native['Item'], native['combatconst']
    if state.get('consumable_probe') != 1:
        pick_globals = player.useItemOfDrugChecker.im_func.func_globals
        drug_data = pick_globals['IDD'].data
        ui_utils = module.DroppedItem.getPickUIInfo.im_func.func_globals['uiUtils']
        log('Local drug definitions=%r' % [(item_id, ui_utils.getItemNameById(item_id), data)
            for item_id, data in sorted(drug_data.items())[:12]])
        log('Local armor definitions=%r' % [(item_id, ui_utils.getItemNameById(item_id), data)
            for item_id, data in sorted(native['ID'].data.items())
            if any(slot in data.get('slotId', ()) for slot in (51, 52)) and data.get('level') in (1, 2)][:10])
        log('Local medicine APIs=%r' % [name for name in dir(player)
            if any(word in name.lower() for word in ('spell', 'commonitem', 'usingitem', 'restorehp'))])
        state['consumable_probe'] = 1
    def migrate_item(it):
        if it is None:
            return
        it.uuid = ui_uuid(it.uuid)
        for part in getattr(it, 'slots', {}).values():
            migrate_item(part)

    for it in inventory.itemListContainer.itemList:
        migrate_item(it)
    for equipment in inventory.equipments.values():
        migrate_item(getattr(equipment, '_bodyItem', None))
        for it in getattr(equipment, '_slots', {}).values():
            migrate_item(it)
    if not state.get('starter_backpack_initialized'):
        if inventory.getItemInEquipment(53, constants.EQUIPMENT_SUBSLOT_BODY) is None:
            inventory.insertItemToEquipment(Item(item_uuid(), 70101, 1, {}),
                                            53, constants.EQUIPMENT_SUBSLOT_BODY)
            player.battleAspect.equipBag = 70101
            player.set_battleAspect(None)
        state['starter_backpack_initialized'] = True
    inventory._modifiedInvIds.update(it.itemId for it in inventory.itemListContainer.itemList)
    player.updateEquipmentsAndInvData([], inventory.checkSum)
    log('Local inventory synchronized weight=%r limit=%r' % (
        inventory.getInvWeight(), inventory.getWeightLimit()))
    proxy = gameglobal.rds.ui.inventory
    proxy_cls = type(proxy)
    for label in ('inventoryViewLabelFunc', 'groundViewLabelFunc'):
        original = getattr(proxy_cls, '_hypOriginal_' + label, None)
        if original is not None:
            setattr(proxy_cls, label, getattr(original, 'im_func', original))
    if proxy.widget is not None:
        proxy.widget.inventoryPanel.inventoryView.labelFunction = proxy.inventoryViewLabelFunc
        proxy.widget.groundPanel.groundView.labelFunction = proxy.groundViewLabelFunc
    proxy.refreshInfo()
    records = state.setdefault('local_loot', {})
    if state.get('loot_choices_version') != 6:
        for old_uuid, entry in list(records.items()):
            if not entry.get('dropped'):
                if entry.get('fake_id') is not None:
                    fake.destroyFakeEntity(entry['fake_id'])
                del records[old_uuid]
        state['loot_choices_version'] = 6
    for old_uuid, entry in list(records.items()):
        new_uuid = ui_uuid(old_uuid)
        if new_uuid != old_uuid:
            if entry.get('fake_id') is not None:
                fake.destroyFakeEntity(entry['fake_id'])
                entry['fake_id'] = None
            if entry.get('item') is not None:
                migrate_item(entry['item'])
            records[new_uuid] = entry
            del records[old_uuid]
    for entry in records.values():
        entity = fake.entity(entry['fake_id']) if entry.get('fake_id') is not None else None
        if entity is not None and not hasattr(entity, 'slots'):
            fake.destroyFakeEntity(entry['fake_id'])
            entry['fake_id'] = None
    state['world_generation'] = state.get('world_generation', 0) + 1
    generation = state['world_generation']
    heaps = module.IHRIDD.data
    if 'loot_spatial_grid' not in state:
        grid = {}
        for heap_id, data in heaps.items():
            x, y, z = data['position']
            cell = (int(math.floor(x / 128)), int(math.floor(z / 128)))
            grid.setdefault(cell, []).append((heap_id, data))
        state['loot_spatial_grid'] = grid
    grid = state['loot_spatial_grid']
    item_defs = native['ID'].data

    # These inventory IDs share capacity with the shipped ground-model variants.
    backpack_models = ((70101, 70104), (70102, 70104), (70111, 70112),
                       (70121, 70123), (70122, 70123))
    aliases = {}
    if any(source in item_defs and variant in item_defs for source, variant in backpack_models):
        import ResMgr

        drop_cls = module.DroppedItem
        original_model_name = getattr(drop_cls, '_hypOriginalBackpackGroundModel', drop_cls.getModelName)
        original_model_name = getattr(original_model_name, 'im_func', original_model_name)
        drop_cls._hypOriginalBackpackGroundModel = original_model_name
        get_model_path = original_model_name.func_globals['clientcom'].getItemModelPath

        def ground_model(item_id):
            data = item_defs.get(item_id, {})
            name = data.get('dropModel')
            if name:
                model_id = str(name)
                return get_model_path(model_id, model_id, data.get('subModel', ''))

        for source, variant in backpack_models:
            if source not in item_defs or variant not in item_defs:
                continue
            model = ground_model(source)
            if isinstance(model, str) and ResMgr.openSection(model) is not None:
                continue
            replacement = ground_model(variant)
            if isinstance(replacement, str) and ResMgr.openSection(replacement) is not None:
                aliases[source] = replacement

        helmet_path = 'item/model/40123_01/40123_01.model'
        if ResMgr.openSection(helmet_path) is not None:
            for item_id in (40121, 40122, 40123):
                model = ground_model(item_id)
                if item_id in item_defs and (not model or ResMgr.openSection(model) is None):
                    aliases[item_id] = helmet_path

            helmet_bottom = ResMgr.openSection(helmet_path).readVector3('visibilityBox/min')[1]
            original_drop_finish = getattr(drop_cls, '_hypOriginalHelmetDropFinish', drop_cls.afterModelFinish)
            original_drop_finish = getattr(original_drop_finish, 'im_func', original_drop_finish)
            drop_cls._hypOriginalHelmetDropFinish = original_drop_finish

            def align_helmet_drop(entity):
                model = getattr(entity, 'model', None)
                if (gameglobal.isOffline and entity.itemId in (40121, 40122, 40123)
                        and model is not None and entity.getModelName() == helmet_path):
                    x, y, z = entity.position
                    model.position = (x, y - helmet_bottom * model.scale[1], z)

            def finish_helmet_drop(entity):
                result = original_drop_finish(entity)
                align_helmet_drop(entity)
                return result

            drop_cls.afterModelFinish = finish_helmet_drop
            for entry in records.values():
                if entry['item_id'] in (40121, 40122, 40123) and entry.get('fake_id') is not None:
                    entity = fake.entity(entry['fake_id'])
                    if entity is not None:
                        align_helmet_drop(entity)

        char_res = find_module('helpers.charres')
        if (char_res is not None and ResMgr.openSection(helmet_path) is not None
                and ResMgr.openSection('item/model/40123_02/40123_02.model') is not None):
            parts_cls = char_res.MultiPartRes
            original_query = getattr(parts_cls, '_hypOriginalHelmetQuery', parts_cls.queryByAttribute)
            original_query = getattr(original_query, 'im_func', original_query)
            parts_cls._hypOriginalHelmetQuery = original_query

            def query_with_helmet(parts, physique, aspect):
                if gameglobal.isOffline and aspect.equipHead in (40121, 40122):
                    aspect = copy.deepcopy(aspect)
                    aspect.equipHead = 40123
                return original_query(parts, physique, aspect)

            parts_cls.queryByAttribute = query_with_helmet

        def get_model_name(entity):
            if gameglobal.isOffline and entity.showItemId in aliases:
                return aliases[entity.showItemId]
            return original_model_name(entity)

        drop_cls.getModelName = get_model_name

    previous_models = state.get('local_backpack_ground_models', {})
    if aliases != previous_models:
        # Recreate only affected ground entities so the native model loader also
        # registers their pickup traps. Keep IDs, counts, positions and cooldowns.
        for entry in records.values():
            item_id = entry['item_id']
            if (entry.get('fake_id') is not None
                    and previous_models.get(item_id) != aliases.get(item_id)):
                fake.destroyFakeEntity(entry['fake_id'])
                entry['fake_id'] = None
        head = getattr(getattr(player, 'battleAspect', None), 'equipHead', 0)
        model_server = getattr(player, 'modelServer', None)
        if head in (40121, 40122) and head in aliases and model_server is not None:
            model_server.bodyUpdateStatus = 0
            model_server.bodyUpdate()
    state['local_backpack_ground_models'] = aliases

    weapon_defs = native['IRWD'].data
    drug_defs = player.useItemOfDrugChecker.im_func.func_globals['IDD'].data
    part_module = native.get('IPTD')
    reverse_module = native.get('PWSRD') or find_module('data.part_weapon_subslot_reverse_data')
    weapon_slots = native.get('WPRD').data if native.get('WPRD') is not None else {}
    part_defs = restore_part_compatibility(
        item_defs, weapon_defs, weapon_slots, part_module, reverse_module, constants)

    def initialize_loot_item(it):
        if it is None:
            return it
        item_data = item_defs.get(it.itemId, {})
        durable = item_data.get('durable', 0)
        if durable and not getattr(it, 'duration', 0):
            it.duration = durable
        weapon_data = weapon_defs.get(it.itemId, {})
        modes = weapon_data.get('shootModes', ())
        if modes and getattr(it, 'shootMode', None) not in modes:
            it.shootMode = weapon_data.get('defaultShootMode', modes[0])
        return it

    for equipment in inventory.equipments.values():
        initialize_loot_item(getattr(equipment, '_bodyItem', None))
    for it in inventory.itemListContainer.itemList:
        initialize_loot_item(it)

    # Native weapons, ammo, attachments, medical items, armor, and backpacks.
    firearm_ids = (10101, 10102, 10103, 10104, 10201, 10202, 10203, 10204, 10206, 10208,
                   10301, 10302, 10305, 10401, 10403, 10501, 10502, 10504, 10601)
    ammunition = [
        (30101, 30), (30102, 30), (30103, 30), (30104, 10), (30105, 30), (30106, 10),
    ]
    base_choices = [
        # Medical & energy
        (50101, 5), (50102, 1), (50103, 1),
        (50201, 1), (50202, 1), (50203, 1),
        # Attachments (scopes, muzzles, mags, grips, stocks)
        (21001, 1), (21002, 1), (21101, 1), (21102, 1), (21103, 1), (21104, 1),
        (20201, 1), (20303, 1), (20401, 1), (20402, 1), (20403, 1),
        (20501, 1), (20502, 1), (20503, 1), (20801, 1), (20802, 1), (20803, 1),
        (21401, 1), (21402, 1), (21201, 1), (21203, 1), (21301, 1),
    ]
    choices = tuple(pair for pair in ammunition + base_choices
                    if (pair[0] in item_defs or pair[0] in drug_defs)
                    and (not 20000 <= pair[0] < 30000 or pair[0] in part_defs))
    equipment_pools = [
        tuple((item_id, 1) for item_id, weight in zip(ids, (5, 3, 1))
              if item_defs.get(item_id, {}).get('dropModel') for _ in range(weight))
        for ids in ((40101, 40111, 40121), (40202, 40211, 40222), (70101, 70111, 70121))]
    ammo_counts = dict(ammunition)
    firearm_bundles = []
    for item_id in firearm_ids:
        ammo_id = weapon_defs.get(item_id, {}).get('bulletType')
        if ammo_id and item_id in item_defs and ammo_id in item_defs:
            firearm_bundles.append(((item_id, 1), (ammo_id, ammo_counts.get(ammo_id, 30))))
    heap_plans = {}

    def heap_groups(heap_id, position):
        if heap_id in heap_plans:
            return heap_plans[heap_id]
        rng = random.Random(heap_id)
        has_gun = firearm_bundles and (not choices or rng.random() < 0.9)
        drops = list(rng.choice(firearm_bundles)) if has_gun else []
        supplies = LOOT_ITEMS_PER_HEAP - len(drops)
        for index, pool in enumerate(equipment_pools):
            if pool and (index < 2 or rng.random() < 0.70):
                drops.append(rng.choice(pool))
        if choices:
            drops.extend(rng.choice(choices) for _ in range(supplies))
        x, y, z = position
        entries = []
        for index, (item_id, count) in enumerate(drops):
            uid = ui_uuid(int(uuid.uuid5(uuid.NAMESPACE_DNS,
                'hyp-local-loot-%s-%s' % (heap_id, index)).hex[:13], 16))
            entry = records.setdefault(uid, {'item_id': item_id, 'initial_count': count, 'count': count,
                'position': (x + (index % 3 - 1) * 0.45, y + 0.05, z + index // 3 * 0.45),
                'fake_id': None})
            entries.append((uid, entry))
        groups = [entries[:2]] + [[entry] for entry in entries[2:]] if has_gun else [[entry] for entry in entries]
        heap_plans[heap_id] = groups
        return groups

    def spawn_record(item_uuid, entry, yaw=0):
        source = entry.get('item')
        props = {'uuid': item_uuid, 'itemId': entry['item_id'],
                 'cwrap': entry['count'], 'heapId': 0,
                 'slots': copy.deepcopy(source.slots) if source is not None else {}}
        if source is not None and hasattr(source, 'duration'):
            props['duration'] = source.duration
        elif entry['item_id'] in item_defs and item_defs[entry['item_id']].get('durable'):
            props['duration'] = item_defs[entry['item_id']]['durable']
        entry['fake_id'] = fake.createFakeEntity(module.DroppedItem,
            entry['position'], (0, yaw, 0), props)

    def spawn_group(group, now, budget):
        missing = [(uid, entry) for uid, entry in group if entry['fake_id'] is None]
        if len(missing) > budget or any(entry.get('respawn_at', 0) > now for _, entry in missing):
            return 0
        created = []
        try:
            for uid, entry in missing:
                old_count = entry['count']
                if old_count <= 0:
                    entry['count'] = entry['initial_count']
                created.append((entry, old_count))
                spawn_record(uid, entry, random.Random(uid ^ 0x45D9F3B).random() * math.pi * 2)
        except Exception:
            for entry, old_count in created:
                if entry['fake_id'] is not None:
                    fake.destroyFakeEntity(entry['fake_id'])
                    entry['fake_id'] = None
                entry['count'] = old_count
            raise
        return len(created)

    def remove_ground_drops(ids):
        for uid in ids:
            entry = records.pop(uid)
            if entry['fake_id'] is not None:
                fake.destroyFakeEntity(entry['fake_id'])

    def fill_supply_box(box_id, seed):
        box = BigWorld.entities.get(box_id)
        if box is None:
            return False
        rng = random.Random(seed)
        supply_weapons = [bundle for bundle in firearm_bundles
                          if bundle[0][0] in (10101, 10102, 10206, 10601)] or firearm_bundles
        drops = list(rng.choice(supply_weapons)) if supply_weapons else []
        drops.extend((item_id, count) for item_id, count in
                     ((40121, 1), (40222, 1), (70121, 1), (50102, 2), (50201, 1))
                     if item_id in item_defs or item_id in drug_defs)
        if not drops:
            return False
        packed = []
        used = set()
        for item_id, count in drops:
            uid = item_uuid()
            while uid in used:
                uid = item_uuid()
            used.add(uid)
            item = Item(uid, item_id, count, {})
            initialize_loot_item(item)
            packed.append(item.packToNetwork())
        old_pack = list(box.itemPackList)
        box.itemPackList = packed
        box.set_itemPackList(old_pack)
        return bool(box.itemList)

    def clear_supply_loot(round_id):
        remove_ground_drops([uid for uid, entry in records.items()
                             if 'supply_round' in entry and entry['supply_round'] == round_id])

    state.pop('publish_local_supply_loot', None)
    state['fill_local_supply_box'] = fill_supply_box
    state['clear_local_supply_loot'] = clear_supply_loot

    death_boxes = state.setdefault('local_death_boxes', {})
    part_choices = tuple(pair for pair in base_choices if 20000 <= pair[0] < 30000 and pair[0] in part_defs)
    med_choices = tuple(pair for pair in base_choices if 50000 <= pair[0] < 60000
                        and (pair[0] in item_defs or pair[0] in drug_defs))

    def build_death_box_items(seed, preferred_weapon=None):
        rng = random.Random(seed)
        drops = []
        primary_bundle = None
        if preferred_weapon is not None:
            for bundle in firearm_bundles:
                if bundle[0][0] == preferred_weapon:
                    primary_bundle = bundle
                    break
        if primary_bundle is None and firearm_bundles:
            primary_bundle = rng.choice(firearm_bundles)
        if primary_bundle is not None:
            gun_id, ammo_pair = primary_bundle[0][0], primary_bundle[1]
            ammo_id, base_ammo = ammo_pair
            drops.append((gun_id, 1))
            drops.append((ammo_id, base_ammo * rng.randint(2, 4)))
        if len(firearm_bundles) > 1 and rng.random() < 0.55:
            secondary = rng.choice(firearm_bundles)
            if primary_bundle is None or secondary[0][0] != primary_bundle[0][0]:
                drops.append(secondary[0])
                drops.append((secondary[1][0], secondary[1][1] * rng.randint(1, 2)))
        for pool in equipment_pools:
            if pool and rng.random() < 0.72:
                drops.append(rng.choice(pool))
        if part_choices:
            attach_count = rng.randint(1, min(3, len(part_choices)))
            for pair in rng.sample(part_choices, attach_count):
                drops.append(pair)
        if med_choices:
            med_count = rng.randint(2, min(4, len(med_choices)))
            for _ in range(med_count):
                drops.append(rng.choice(med_choices))
        built = []
        used_uids = set()
        for item_id, count in drops:
            uid = item_uuid()
            while uid in used_uids:
                uid = item_uuid()
            used_uids.add(uid)
            it = Item(uid, item_id, count, {})
            initialize_loot_item(it)
            built.append(it)
        return built

    def spawn_death_box(entity_id, position, name='', round_id=None, preferred_weapon=None):
        owner = BigWorld.player()
        if owner is None or not owner.inWorld or position is None:
            return None
        try:
            x, y, z = float(position[0]), float(position[1]), float(position[2])
        except (TypeError, ValueError, IndexError):
            return None
        # The input is the visible corpse's torso. Start there so a ceiling
        # directly above it cannot become the box's landing surface.
        hit = BigWorld.collide(owner.spaceID, (x, y + 0.15, z), (x, y - 4.0, z))
        ground_y = hit[0].y if hit is not None else y
        seed = int(entity_id) ^ int(time.time() * 1000)
        items = build_death_box_items(seed, preferred_weapon=preferred_weapon)
        if not items:
            return None
        packed = []
        for it in items:
            if hasattr(it, 'packToNetwork'):
                packed.append(it.packToNetwork())
        box_name = name or '人机'
        yaw = random.Random(seed).uniform(0.0, math.pi * 2.0)
        box_id = BigWorld.createEntity(
            'DeathBox', owner.spaceID, 0,
            Math.Vector3(x, ground_y + 0.05, z),
            Math.Vector3(0, 0, yaw),
            {'playerName': box_name, 'ownerId': int(entity_id), 'itemPackList': packed})
        if not box_id:
            return None
        box = BigWorld.entities.get(box_id)
        if box is not None:
            if not getattr(box, 'itemList', None) and hasattr(box, 'set_itemPackList') and packed:
                try:
                    box.set_itemPackList([])
                except Exception:
                    pass
            if not getattr(box, 'itemList', None):
                box.itemList = list(items)
                box.itemDict = dict((it.uuid, it) for it in items)
        death_boxes[box_id] = {
            'round_id': round_id,
            'owner_id': entity_id,
            'name': box_name,
            'position': (x, ground_y + 0.05, z),
            'items': list(items),
            'created_at': time.time(),
        }
        log('Local death box spawned id=%r owner=%r name=%r items=%r pos=(%.1f, %.1f, %.1f)' % (
            box_id, entity_id, box_name, len(items), x, ground_y + 0.05, z))
        return box_id

    def clear_death_boxes(round_id=None):
        for box_id, entry in list(death_boxes.items()):
            if round_id is not None and entry.get('round_id') != round_id:
                continue
            if BigWorld.entities.get(box_id) is not None:
                BigWorld.destroyEntity(box_id)
            death_boxes.pop(box_id, None)

    state['spawn_local_death_box'] = spawn_death_box
    state['clear_local_death_boxes'] = clear_death_boxes

    def drop_item(owner, it, extra=()):
        body = copy.deepcopy(it)
        items = [body]
        if body.itemId in weapon_defs:
            ammo_slot = getattr(constants, 'EQUIPMENT_SUBSLOT_AMMO', 1)
            for slot in sorted(body.slots):
                if slot != ammo_slot:
                    attachment = body.slots.pop(slot)
                    if attachment is not None:
                        items.append(attachment)
        items.extend(copy.deepcopy(list(extra)))
        yaw = BigWorld.dcursor().yaw
        position = owner.position
        created = []
        try:
            for index, drop in enumerate(items):
                uid = item_uuid()
                while uid in records:
                    uid = item_uuid()
                drop.uuid = uid
                forward = 1 + (index // 3) * 0.45
                side = (0, -0.45, 0.45)[index % 3]
                x = position.x + math.sin(yaw) * forward + math.cos(yaw) * side
                z = position.z + math.cos(yaw) * forward - math.sin(yaw) * side
                hit = BigWorld.collide(owner.spaceID, (x, position.y + 1, z), (x, position.y - 3, z))
                ground = hit[0].y if hit is not None else position.y
                entry = {'item_id': drop.itemId, 'count': drop.cwrap, 'initial_count': drop.cwrap,
                         'position': (x, ground + 0.05, z), 'item': drop, 'dropped': True, 'fake_id': None}
                records[uid] = entry
                created.append(uid)
                spawn_record(uid, entry, yaw)
        except Exception:
            remove_ground_drops(created)
            raise
        log('Local items dropped uidItems=%r' % [(uid, records[uid]['item_id']) for uid in created])
        return created

    def refresh_inventory(owner, slot=None):
        inv = owner.clientEquipsAndInv
        if slot is not None:
            prop = constants.COMBINED_EQUIPMENT_ID_PROP_MAP.get(slot)
            if prop is None:
                prop = constants.SINGLE_EQUIPMENT_ID_PROP_MAP.get(slot)
            if prop is not None:
                setattr(owner.battleAspect, prop, inv.getBroadcastDataBySlotId(slot))
                owner.set_battleAspect(None)
        owner.updateEquipmentsAndInvData([], inv.checkSum)
        owner.refreshCurrentAmmo()

    state['refresh_local_inventory'] = refresh_inventory

    # ---- chip gameplay hooks ---------------------------------------------
    # Effects are installed before world install, so these callbacks are real
    # consumers, not placeholders.  Only methods discovered on the live
    # objects are wrapped; no unsupported native API name is assumed.
    def refresh_chip_local(owner):
        apply_local = state.get('chip_apply_local')
        if callable(apply_local):
            apply_local(owner)

    def chip_world_tick(owner, now):
        detect = state.get('chip_detect_trap')
        if callable(detect):
            for trap_id, trap in list((state.get('local_traps') or {}).items()):
                position = trap.get('position')
                if position is None:
                    continue
                distance = math.sqrt(sum((a - b) ** 2 for a, b in zip(owner.position, position)))
                detect(trap_id, distance, trap.get('owner'))
        check = state.get('chip_check_traps')
        if callable(check):
            for trap_id in check(owner.id, owner.position):
                log('Local trap triggered id=%r' % trap_id)
        jam = state.get('chip_radar_jam')
        if callable(jam):
            state['chip_radar_jam_range'] = jam()

    # No name-based method wrapping here.  Native recoil/spread/footstep array
    # consumers are bound by Claude; trap placement and grenade explosion events
    # need exact native signatures before a gameplay caller may be installed.

    def pick(item_uuid, count=None, slot=None, subslot=None):
        entry = records.get(item_uuid)
        owner = BigWorld.player()
        if entry is None or entry.get('fake_id') is None:
            return False
        if sum((a - b) ** 2 for a, b in zip(entry['position'], owner.position)) > 36:
            return False
        inv = owner.clientEquipsAndInv
        amount = entry['count'] if count is None else min(int(count), entry['count'])
        if amount <= 0:
            return False
        it = copy.deepcopy(entry['item']) if entry.get('item') is not None else Item(item_uuid, entry['item_id'], amount, {})
        it.cwrap = amount
        initialize_loot_item(it)
        if slot is None:
            amount = min(amount, inv.calcMaxNumCanInsertItemToInv(entry['item_id']))
            if amount <= 0:
                return False
            it.cwrap = amount
            inv.insertItemToInv(it)
        else:
            if not inv.checkInsertToEquipmentByItem(owner.physique.sex, it, slot, subslot):
                return False
            old = inv.getItemInEquipment(slot, subslot)
            if old is not None:
                old, extra = inv.removeItemInEquipment(slot, subslot, False, False)
                if inv.checkInsertToInvByItem(old):
                    inv.insertItemToInv(old)
                else:
                    drop_item(owner, old)
                for extra_item in extra.values():
                    if inv.checkInsertToInvByItem(extra_item):
                        inv.insertItemToInv(extra_item)
                    else:
                        drop_item(owner, extra_item)
            inv.insertItemToEquipment(it, slot, subslot)
        entry['count'] -= amount
        if entry['count'] == 0:
            fake.destroyFakeEntity(entry['fake_id'])
            entry['fake_id'] = None
            entry['respawn_at'] = time.time() + 120
        else:
            entity = fake.entity(entry['fake_id'])
            if entity is not None:
                entity.updateCWrap(entry['count'])
        refresh_inventory(owner, slot)
        if slot is not None:
            refresh_chip_local(owner)
        log('Local loot picked uuid=%r item=%r count=%r equipmentSlot=%r' % (
            item_uuid, entry['item_id'], amount, slot))
        return True

    for name in ('pickItemToInvFromGround', 'pickItemToInvFromItemHeap',
                 'pickItemToEquipmentFromGround', 'pickItemToEquipmentFromItemHeap',
                 'replaceItemToEquipmentFromGround', 'replaceItemToEquipmentFromItemHeap'):
        original = getattr(commands, '_hypOriginal_' + name, getattr(commands, name))
        setattr(commands, '_hypOriginal_' + name, original)

        def pickup(location, item_uuid, arg, subslot=None, original=original,
                   equip=('Equipment' in name)):
            if not gameglobal.isOffline:
                if equip:
                    return original(location, item_uuid, arg, subslot)
                return original(location, item_uuid, arg)
            try:
                return pick(item_uuid, slot=arg, subslot=subslot) if equip else pick(item_uuid, count=arg)
            except Exception:
                log('Local loot pickup failed: %s' % traceback.format_exc())
                return False

        setattr(commands, name, pickup)

    def pick_from_box(box_id, target_uuid, count=None, slot=None, subslot=None):
        owner = BigWorld.player()
        if owner is None or not owner.inWorld:
            return False
        box = BigWorld.entities.get(box_id)
        if box is None:
            return False
        if sum((a - b) ** 2 for a, b in zip(box.position, owner.position)) > 36:
            return False
        box_items = list(getattr(box, 'itemList', ()) or ())
        if not box_items and box_id in death_boxes:
            box_items = list(death_boxes[box_id].get('items', ()))
        norm_uid = ui_uuid(target_uuid)
        found = None
        for candidate in box_items:
            if candidate.uuid == target_uuid or ui_uuid(candidate.uuid) == norm_uid:
                found = candidate
                break
        if found is None or found.cwrap <= 0:
            return False
        inv = owner.clientEquipsAndInv
        amount = found.cwrap if count is None else min(int(count), found.cwrap)
        if amount <= 0:
            return False
        it = copy.deepcopy(found)
        it.cwrap = amount
        initialize_loot_item(it)
        if slot is None:
            amount = min(amount, inv.calcMaxNumCanInsertItemToInv(it.itemId))
            if amount <= 0:
                return False
            it.cwrap = amount
            inv.insertItemToInv(it)
        else:
            it.cwrap = 1
            amount = 1
            if not inv.checkInsertToEquipmentByItem(owner.physique.sex, it, slot, subslot):
                return False
            old = inv.getItemInEquipment(slot, subslot)
            if old is not None:
                old, extra = inv.removeItemInEquipment(slot, subslot, False, False)
                if inv.checkInsertToInvByItem(old):
                    inv.insertItemToInv(old)
                else:
                    drop_item(owner, old)
                for extra_item in extra.values():
                    if inv.checkInsertToInvByItem(extra_item):
                        inv.insertItemToInv(extra_item)
                    else:
                        drop_item(owner, extra_item)
            inv.insertItemToEquipment(it, slot, subslot)
        found.cwrap -= amount
        remaining = [entry_it for entry_it in box_items if entry_it.cwrap > 0]
        if box_id in death_boxes:
            death_boxes[box_id]['items'] = remaining
        old_pack = list(getattr(box, 'itemPackList', ()) or ())
        if hasattr(found, 'packToNetwork'):
            box.itemPackList = [entry_it.packToNetwork() for entry_it in remaining]
            if hasattr(box, 'set_itemPackList'):
                box.set_itemPackList(old_pack)
            else:
                box.itemList = remaining
                box.itemDict = dict((entry_it.uuid, entry_it) for entry_it in remaining)
        else:
            box.itemList = remaining
            box.itemDict = dict((entry_it.uuid, entry_it) for entry_it in remaining)
        refresh_inventory(owner, slot)
        if slot is not None:
            refresh_chip_local(owner)
        inv_proxy = getattr(gameglobal.rds.ui, 'inventory', None)
        if inv_proxy is not None and getattr(inv_proxy, 'widget', None) is not None:
            inv_proxy.refreshInfo()
        log('Local box picked box=%r uuid=%r item=%r count=%r slot=%r remaining=%r' % (
            box_id, target_uuid, it.itemId, amount, slot, len(remaining)))
        return True

    for name in ('pickItemToInvFromBox', 'pickItemToEquipmentFromBox', 'replaceItemToEquipmentFromBox'):
        if not hasattr(commands, name):
            continue
        original = getattr(commands, '_hypOriginal_' + name, getattr(commands, name))
        setattr(commands, '_hypOriginal_' + name, original)

        def pickup_box(boxId, item_uuid, arg, subslot=None, original=original,
                       equip=('Equipment' in name)):
            if not gameglobal.isOffline:
                if equip:
                    return original(boxId, item_uuid, arg, subslot)
                return original(boxId, item_uuid, arg)
            try:
                return pick_from_box(boxId, item_uuid, slot=arg, subslot=subslot) if equip else pick_from_box(boxId, item_uuid, count=arg)
            except Exception:
                log('Local box pickup failed: %s' % traceback.format_exc())
                return False

        setattr(commands, name, pickup_box)

    def equip_from_inv(item_uuid, slot, subslot, callback_id=0, replace_uuid=None):
        owner = BigWorld.player()
        inv = owner.clientEquipsAndInv
        it = inv.getItemInInv(item_uuid)
        if it is None:
            return False
        equip_it = copy.deepcopy(it)
        equip_it.cwrap = 1
        initialize_loot_item(equip_it)
        if not inv.checkInsertToEquipmentByItem(owner.physique.sex, equip_it, slot, subslot):
            return False
        inv.removeInvItem(item_uuid, 1)
        old = inv.getItemInEquipment(slot, subslot)
        if old is not None:
            old, extra = inv.removeItemInEquipment(slot, subslot, False, False)
            if inv.checkInsertToInvByItem(old):
                inv.insertItemToInv(old)
            else:
                drop_item(owner, old)
            for extra_item in extra.values():
                if inv.checkInsertToInvByItem(extra_item):
                    inv.insertItemToInv(extra_item)
                else:
                    drop_item(owner, extra_item)
        inv.insertItemToEquipment(equip_it, slot, subslot)
        refresh_inventory(owner, slot)
        refresh_chip_local(owner)
        if replace_uuid is not None and hasattr(owner, 'onReplaceItemToEquipmentFromInv'):
            owner.onReplaceItemToEquipmentFromInv(item_uuid, replace_uuid, slot, subslot, callback_id)
        elif hasattr(owner, 'onPickItemToEquipmentFromInv'):
            owner.onPickItemToEquipmentFromInv(item_uuid, slot, subslot, callback_id)
        log('Local equip from inv uuid=%r item=%r slot=%r subslot=%r' % (
            item_uuid, equip_it.itemId, slot, subslot))
        return True

    original_pick_eq = getattr(commands, '_hypOriginal_pickItemToEquipmentFromInv',
                               commands.pickItemToEquipmentFromInv)
    commands._hypOriginal_pickItemToEquipmentFromInv = original_pick_eq

    def pick_eq_from_inv(item_uuid, slotId, subSlotId, callbackId=0):
        if not gameglobal.isOffline:
            return original_pick_eq(item_uuid, slotId, subSlotId, callbackId)
        try:
            return equip_from_inv(item_uuid, slotId, subSlotId, callbackId)
        except Exception:
            log('Local equip from inv failed: %s' % traceback.format_exc())
            return False

    commands.pickItemToEquipmentFromInv = pick_eq_from_inv

    original_rep_eq = getattr(commands, '_hypOriginal_replaceItemToEquipmentFromInv',
                              commands.replaceItemToEquipmentFromInv)
    commands._hypOriginal_replaceItemToEquipmentFromInv = original_rep_eq

    def replace_eq_from_inv(item_uuid, slotId, subSlotId, uuidEquipment, callbackId=0):
        if not gameglobal.isOffline:
            return original_rep_eq(item_uuid, slotId, subSlotId, uuidEquipment, callbackId)
        try:
            return equip_from_inv(item_uuid, slotId, subSlotId, callbackId, replace_uuid=uuidEquipment)
        except Exception:
            log('Local replace from inv failed: %s' % traceback.format_exc())
            return False

    commands.replaceItemToEquipmentFromInv = replace_eq_from_inv

    def reinsert_extras(owner, inv, slot_id, extras):
        for extra_sub, extra_item in extras.items():
            if extra_item is None:
                continue
            if inv.checkInsertToEquipmentByItem(owner.physique.sex, extra_item, slot_id, extra_sub):
                inv.insertItemToEquipment(extra_item, slot_id, extra_sub)
            elif inv.checkInsertToInvByItem(extra_item):
                inv.insertItemToInv(extra_item)
            else:
                drop_item(owner, extra_item)

    def move_between_equip(item_uuid, src_slot, src_sub, dst_slot, dst_sub):
        if src_slot == dst_slot and src_sub == dst_sub:
            return False
        owner = BigWorld.player()
        inv = owner.clientEquipsAndInv
        src = inv.getItemInEquipment(src_slot, src_sub)
        if src is None or src.uuid != item_uuid:
            return False
        if not inv.checkInsertToEquipmentByItem(owner.physique.sex, src, dst_slot, dst_sub):
            return False
        dst = inv.getItemInEquipment(dst_slot, dst_sub)
        if dst is not None:
            return swap_between_equip(item_uuid, src_slot, src_sub, dst.uuid, dst_slot, dst_sub)
        src_item, src_extra = inv.removeItemInEquipment(src_slot, src_sub, False, False)
        inv.insertItemToEquipment(src_item, dst_slot, dst_sub)
        if src_sub == constants.EQUIPMENT_SUBSLOT_BODY and dst_sub == constants.EQUIPMENT_SUBSLOT_BODY:
            reinsert_extras(owner, inv, dst_slot, src_extra)
        refresh_inventory(owner, src_slot)
        refresh_inventory(owner, dst_slot)
        refresh_chip_local(owner)
        if src_slot == owner.getActiveWeaponSlotId() and src_sub == constants.EQUIPMENT_SUBSLOT_BODY:
            owner.switchHoldingEquip(dst_slot if dst_sub == constants.EQUIPMENT_SUBSLOT_BODY
                                     else constants.HOLDING_EQUIPMENT_NONE, True, True)
        log('Local equip move uuid=%r item=%r (%r,%r)->(%r,%r)' % (
            item_uuid, src_item.itemId, src_slot, src_sub, dst_slot, dst_sub))
        return True

    def swap_between_equip(src_uuid, src_slot, src_sub, dst_uuid, dst_slot, dst_sub):
        if src_slot == dst_slot and src_sub == dst_sub:
            return False
        owner = BigWorld.player()
        inv = owner.clientEquipsAndInv
        src = inv.getItemInEquipment(src_slot, src_sub)
        dst = inv.getItemInEquipment(dst_slot, dst_sub)
        if src is None or src.uuid != src_uuid:
            return False
        if dst is None:
            return move_between_equip(src_uuid, src_slot, src_sub, dst_slot, dst_sub)
        if dst_uuid is not None and dst.uuid != dst_uuid:
            return False
        if (not inv.checkInsertToEquipmentByItem(owner.physique.sex, src, dst_slot, dst_sub)
                or not inv.checkInsertToEquipmentByItem(owner.physique.sex, dst, src_slot, src_sub)):
            return False
        src_item, src_extra = inv.removeItemInEquipment(src_slot, src_sub, False, False)
        dst_item, dst_extra = inv.removeItemInEquipment(dst_slot, dst_sub, False, False)
        inv.insertItemToEquipment(src_item, dst_slot, dst_sub)
        inv.insertItemToEquipment(dst_item, src_slot, src_sub)
        if src_sub == constants.EQUIPMENT_SUBSLOT_BODY and dst_sub == constants.EQUIPMENT_SUBSLOT_BODY:
            reinsert_extras(owner, inv, dst_slot, src_extra)
            reinsert_extras(owner, inv, src_slot, dst_extra)
        refresh_inventory(owner, src_slot)
        refresh_inventory(owner, dst_slot)
        refresh_chip_local(owner)
        log('Local equip swap (%r,%r)<->(%r,%r)' % (src_slot, src_sub, dst_slot, dst_sub))
        return True

    if hasattr(commands, 'pickItemToEquipmentFromEquipment'):
        original_pick_eq_eq = getattr(commands, '_hypOriginal_pickItemToEquipmentFromEquipment',
                                      commands.pickItemToEquipmentFromEquipment)
        commands._hypOriginal_pickItemToEquipmentFromEquipment = original_pick_eq_eq

        def pick_eq_from_eq(item_uuid, sourceSlotId, sourceSubSlotId, dstSlotId, dstSubSlotId):
            if not gameglobal.isOffline:
                return original_pick_eq_eq(item_uuid, sourceSlotId, sourceSubSlotId, dstSlotId, dstSubSlotId)
            try:
                return move_between_equip(item_uuid, sourceSlotId, sourceSubSlotId, dstSlotId, dstSubSlotId)
            except Exception:
                log('Local equip-to-equip move failed: %s' % traceback.format_exc())
                return False

        commands.pickItemToEquipmentFromEquipment = pick_eq_from_eq

    if hasattr(commands, 'replaceItemToEquipmentFromEquipment'):
        original_rep_eq_eq = getattr(commands, '_hypOriginal_replaceItemToEquipmentFromEquipment',
                                     commands.replaceItemToEquipmentFromEquipment)
        commands._hypOriginal_replaceItemToEquipmentFromEquipment = original_rep_eq_eq

        def replace_eq_from_eq(sourceUUID, sourceSlotId, sourceSubSlotId, dstUUID, dstSlotId, dstSubSlotId):
            if not gameglobal.isOffline:
                return original_rep_eq_eq(sourceUUID, sourceSlotId, sourceSubSlotId, dstUUID, dstSlotId, dstSubSlotId)
            try:
                return swap_between_equip(sourceUUID, sourceSlotId, sourceSubSlotId, dstUUID, dstSlotId, dstSubSlotId)
            except Exception:
                log('Local equip-to-equip swap failed: %s' % traceback.format_exc())
                return False

        commands.replaceItemToEquipmentFromEquipment = replace_eq_from_eq

    original_unequip = getattr(commands, '_hypOriginal_discardItemToInvFromEquipment',
                               commands.discardItemToInvFromEquipment)
    commands._hypOriginal_discardItemToInvFromEquipment = original_unequip

    def discard_to_inv(item_uuid, slotId, subSlotId):
        if not gameglobal.isOffline:
            return original_unequip(item_uuid, slotId, subSlotId)
        try:
            owner = BigWorld.player()
            inv = owner.clientEquipsAndInv
            it = inv.getItemInEquipment(slotId, subSlotId)
            if it is None or it.uuid != item_uuid:
                return False
            if not inv.checkInsertToInvByItem(it):
                return False
            it, extra = inv.removeItemInEquipment(slotId, subSlotId, False, False)
            inv.insertItemToInv(it)
            for extra_item in extra.values():
                if inv.checkInsertToInvByItem(extra_item):
                    inv.insertItemToInv(extra_item)
                else:
                    drop_item(owner, extra_item)
            refresh_inventory(owner, slotId)
            refresh_chip_local(owner)
            if slotId == owner.getActiveWeaponSlotId() and subSlotId == constants.EQUIPMENT_SUBSLOT_BODY:
                owner.switchHoldingEquip(constants.HOLDING_EQUIPMENT_NONE, True, True)
            log('Local unequipped to inv uuid=%r item=%r slot=%r subslot=%r' % (
                item_uuid, it.itemId, slotId, subSlotId))
            return True
        except Exception:
            log('Local unequip to inv failed: %s' % traceback.format_exc())
            return False

    commands.discardItemToInvFromEquipment = discard_to_inv

    medicine_scope = {}
    execfile('I:/hyxd/hyp/_local_server/offline_medicine.py', medicine_scope)
    medicine_scope['install'](player, state, log, commands, drug_defs, refresh_inventory)

    def energy_tick():
        if state.get('world_generation') != generation:
            return
        try:
            owner = BigWorld.player()
            if (not state.get('lobby_active') and owner is not None and owner.inWorld and owner.hp > 0
                    and not owner.isDead() and hasattr(owner, 'power') and owner.power > 0):
                old_power = owner.power
                heal = 200 if old_power >= 6000 else 100
                if owner.hp < owner.maxHp:
                    old_hp = owner.hp
                    owner.hp = min(owner.maxHp, old_hp + heal)
                    if hasattr(owner, 'set_hp'):
                        owner.set_hp(old_hp)
                owner.power = max(0, old_power - 150)
                if hasattr(owner, 'set_power'):
                    owner.set_power(old_power)
        except Exception:
            pass
        BigWorld.callback(3.0, energy_tick)

    BigWorld.callback(3.0, energy_tick)

    for name in ('discardItemToGroundFromInv', 'discardItemToGroundFromEquipment'):
        original = getattr(commands, '_hypOriginal_' + name, getattr(commands, name))
        setattr(commands, '_hypOriginal_' + name, original)

        def discard(item_uuid, value, subslot=None, original=original,
                    equip=('Equipment' in name)):
            if not gameglobal.isOffline:
                return original(item_uuid, value, subslot) if equip else original(item_uuid, value)
            try:
                owner = BigWorld.player()
                inv = owner.clientEquipsAndInv
                log('Local discard requested uuid=%r value=%r subslot=%r equipment=%r' % (
                    item_uuid, value, subslot, equip))
                if equip:
                    it = inv.getItemInEquipment(value, subslot)
                    if it is None or it.uuid != item_uuid:
                        return False
                    it, extra = inv.removeItemInEquipment(value, subslot, False, False)
                    try:
                        drop_item(owner, it, extra.values())
                    except Exception:
                        inv.insertItemToEquipment(it, value, subslot)
                        for extra_slot, extra_item in extra.items():
                            inv.insertItemToEquipment(extra_item, value, extra_slot)
                        raise
                    refresh_inventory(owner, value)
                    refresh_chip_local(owner)
                    if value == owner.getActiveWeaponSlotId() and subslot == constants.EQUIPMENT_SUBSLOT_BODY:
                        owner.switchHoldingEquip(constants.HOLDING_EQUIPMENT_NONE, True, True)
                else:
                    it = inv.getItemInInv(item_uuid)
                    if it is None or int(value) <= 0:
                        log('Local discard rejected missingItem=%r count=%r' % (it is None, value))
                        return False
                    amount = min(int(value), it.cwrap)
                    dropped = copy.deepcopy(it)
                    dropped.cwrap = amount
                    drops = drop_item(owner, dropped)
                    try:
                        inv.removeInvItem(item_uuid, amount)
                    except Exception:
                        remove_ground_drops(drops)
                        raise
                    refresh_inventory(owner)
                    refresh_chip_local(owner)
                return True
            except Exception:
                log('Local discard failed: %s' % traceback.format_exc())
                return False

        setattr(commands, name, discard)

    def update():
        if state.get('world_generation') != generation:
            return
        flight = state.get('local_flight')
        in_warmup = (state.get('local_round') or {}).get('phase') == 'warmup'
        if state.get('lobby_active') or in_warmup or (flight is not None and flight['phase'] in ('loading', 'onboard')):
            BigWorld.callback(1, update)
            return
        try:
            owner = BigWorld.player()
            if owner is None or not owner.inWorld:
                return
            position, now = owner.position, time.time()
            if now - state.get('chip_world_tick_at', 0.0) >= 0.1:
                state['chip_world_tick_at'] = now
                chip_world_tick(owner, now)
            cell_x, cell_z = int(math.floor(position.x / 128)), int(math.floor(position.z / 128))
            candidates = [pair for dx in range(-2, 3) for dz in range(-2, 3)
                          for pair in grid.get((cell_x + dx, cell_z + dz), ())]
            nearby = sorted(((sum((a - b) ** 2 for a, b in zip(data['position'], position)), heap_id, data)
                             for heap_id, data in candidates), key=lambda row: row[0])[:LOOT_NEARBY_HEAPS]
            if nearby and state.get('nearest_loot_heap') != nearby[0][1]:
                state['nearest_loot_heap'] = nearby[0][1]
                log('Local loot nearest heap=%r distance=%.1f position=%r' % (
                    nearby[0][1], math.sqrt(nearby[0][0]), nearby[0][2]['position']))
            active = sum(entry.get('fake_id') is not None for entry in records.values())
            spawned = 0
            for item_uuid, entry in records.items():
                distance = sum((a - b) ** 2 for a, b in zip(entry['position'], position))
                if entry.get('fake_id') is not None and distance > LOOT_UNLOAD_DISTANCE ** 2:
                    fake.destroyFakeEntity(entry['fake_id'])
                    entry['fake_id'] = None
                    active -= 1
                elif ((entry.get('dropped') or 'supply_round' in entry)
                        and entry['count'] > 0 and entry.get('fake_id') is None
                        and distance < LOOT_SPAWN_DISTANCE ** 2 and spawned < LOOT_SPAWN_BATCH
                        and (active < LOOT_ACTIVE_LIMIT or 'supply_round' in entry)):
                    spawn_record(item_uuid, entry)
                    active += 1
                    spawned += 1
            if active > LOOT_ACTIVE_LIMIT:
                surplus = sorted((entry for entry in records.values() if entry.get('fake_id') is not None),
                    key=lambda entry: ('supply_round' not in entry,
                        sum((a-b)**2 for a,b in zip(entry['position'], position))), reverse=True)
                for entry in surplus[:min(LOOT_SPAWN_BATCH, active - LOOT_ACTIVE_LIMIT)]:
                    fake.destroyFakeEntity(entry['fake_id'])
                    entry['fake_id'] = None
                    active -= 1
            for distance, heap_id, data in nearby:
                if distance > LOOT_SPAWN_DISTANCE ** 2 or spawned >= LOOT_SPAWN_BATCH:
                    break
                groups_for_heap = heap_groups(heap_id, data['position'])
                pending = 0
                for group in groups_for_heap:
                    missing = [(uid, entry) for uid, entry in group if entry['fake_id'] is None]
                    if missing and not any(entry.get('respawn_at', 0) > now for _, entry in missing):
                        pending += len(missing)
                if not pending:
                    continue
                if active >= LOOT_ACTIVE_LIMIT:
                    min_evict_dist_sq = (math.sqrt(distance) + LOOT_EVICT_MARGIN) ** 2
                    evictable = sorted(
                        ((sum((a - b) ** 2 for a, b in zip(entry['position'], position)), entry)
                         for entry in records.values()
                         if entry.get('fake_id') is not None
                         and not entry.get('dropped') and 'supply_round' not in entry),
                        key=lambda row: row[0], reverse=True)
                    evictable = [entry for dist_sq, entry in evictable if dist_sq > min_evict_dist_sq]
                    if not evictable:
                        break
                    need = min(pending, LOOT_SPAWN_BATCH - spawned, len(evictable))
                    for entry in evictable[:need]:
                        fake.destroyFakeEntity(entry['fake_id'])
                        entry['fake_id'] = None
                        active -= 1
                for group in groups_for_heap:
                    if active >= LOOT_ACTIVE_LIMIT or spawned >= LOOT_SPAWN_BATCH:
                        break
                    count = spawn_group(group, now, min(LOOT_ACTIVE_LIMIT - active, LOOT_SPAWN_BATCH - spawned))
                    spawned += count
                    active += count
            if spawned:
                log('Local map loot spawned=%r active=%r nearestHeapDistance=%.1f' % (
                    spawned, sum(entry.get('fake_id') is not None for entry in records.values()),
                    math.sqrt(nearby[0][0]) if nearby else -1))
        except Exception:
            log('Local loot refresh failed: %s' % traceback.format_exc())
        BigWorld.callback(0.5, update)

    BigWorld.callback(0.2, update)


def install_vehicles(player, state, log):
    commands = find_module('helpers.servercmd')
    veh_mod = find_module('vehicle')
    if commands is None or veh_mod is None or not hasattr(veh_mod, 'VD'):
        log('Local vehicles skipped: vehicle module unavailable')
        return
    vd = veh_mod.VD.data
    types = player.refreshAvatarStatus.im_func.func_globals['gametypes']
    helicopter_types = [vid for vid, data in sorted(vd.items())
                        if data.get('vehicleType') == types.VEHICLE_TYPE_HELICOPTER]
    land_types = [vid for vid, vdata in sorted(vd.items())
                  if vdata.get('vehicleType') == 1 and vid >= 3]
    if not land_types:
        land_types = [vid for vid, vdata in sorted(vd.items())
                      if vdata.get('vehicleType') == 1] or [0]

    vehicles = state.setdefault('local_vehicles', {})
    actual = [entity for entity in BigWorld.entities.values()
              if type(entity).__name__ in ('Vehicle', 'Helicopter')]
    log('Vehicle fleet audit tracked=%r actual=%r loaded=%r fps=%r' % (
        len(vehicles), len(actual), sum(bool(entity.isVehicleLoadComplete()) for entity in actual),
        BigWorld.getFps()))
    # Keep pending entities registered: asynchronous load is not destruction.
    for entity in actual:
        vehicles.setdefault(entity.id, {'vTypeId': entity.vTypeId, 'position': tuple(entity.position)})
        seats = max(1, int(vd.get(entity.vTypeId, {}).get('seatNum', 4)))
        old = list(entity.vPassengers)
        if len(old) != seats:
            entity.vPassengers = (old + [0] * seats)[:seats]
            log('Local vehicle seats repaired id=%r count=%r->%r' % (entity.id, len(old), seats))
        if entity.vTypeId in helicopter_types:
            continue
        data = vd.get(entity.vTypeId, {})
        wheels = max(2, int(data.get('wheelNum', 4)))
        old_wheels = list(entity.wheelDurations)
        if len(old_wheels) != wheels:
            entity.wheelDurations = (old_wheels + [int(data.get('wheelDuration', 8000))] * wheels)[:wheels]
            log('Local vehicle wheel state repaired id=%r count=%r->%r' % (entity.id, len(old_wheels), wheels))
    # Retire surplus unoccupied physics vehicles left by the previous spawner.
    ground_vehicles = (entity for entity in actual if entity.vTypeId not in helicopter_types)
    keep = sorted(ground_vehicles, key=lambda entity: sum((a-b)**2 for a,b in zip(entity.position, player.position)))
    for entity in keep[1:]:
        if not any(entity.vPassengers):
            BigWorld.destroyEntity(entity.id)
            vehicles.pop(entity.id, None)
    state['vehicle_limit'] = 1
    if state.get('vehicle_spawn_version') != 8:
        for old_eid in list(vehicles):
            ent = BigWorld.entities.get(old_eid)
            if ent is None or any(getattr(ent, 'vPassengers', ()) or ()):
                continue
            if ent.vTypeId not in helicopter_types:
                BigWorld.destroyEntity(old_eid)
                vehicles.pop(old_eid, None)
            elif not any((ent.position.x - hx) ** 2 + (ent.position.z - hz) ** 2 <= 25.0 ** 2
                         for hx, _, hz in HUKOU_HELIPADS):
                # Retire legacy off-helipad helicopters from older versions.
                BigWorld.destroyEntity(old_eid)
                vehicles.pop(old_eid, None)
        state.pop('local_helicopter_spawned', None)
        state['vehicle_spawn_version'] = 8
    state['vehicle_generation'] = state.get('vehicle_generation', 0) + 1
    generation = state['vehicle_generation']

    def get_seat_count(vdata):
        return max(1, int(vdata.get('seatNum', 4)))

    def spawn_vehicle(vid, pos, yaw, extra=None):
        vdata = vd.get(vid, {})
        is_helicopter = vid in helicopter_types
        max_hp = int(vdata.get('duration', 220000))
        max_fuel = int(vdata.get('fuelMax', 1000000) or 1000000)
        wheel_count = int(vdata.get('wheelNum', 4))
        seat_count = get_seat_count(vdata)
        props = {
            'vTypeId': vid,
            'originalTypeId': vid,
            'hp': max_hp,
            'maxHp': max_hp,
            'fuelNow': max_fuel,
            'vPassengers': [0] * seat_count,
            'vLastDriverId': 0,
            'skinId': 0,
            'airDropStatus': 1,
        }
        if is_helicopter:
            props.update(topPropellerDuration=int(vdata.get('topPropellerDuration', 100)),
                         tailPropellerDuration=int(vdata.get('tailPropellerDuration', 100)))
        else:
            props['wheelDurations'] = [int(vdata.get('wheelDuration', 8000))] * max(2, wheel_count)
        entity_type = 'Helicopter' if is_helicopter else 'Vehicle'
        ent_id = BigWorld.createEntity(entity_type, BigWorld.player().spaceID, 0,
                                       Math.Vector3(*pos), Math.Vector3(0, 0, yaw), props)
        if ent_id:
            record = {'vTypeId': vid, 'position': pos, 'created_at': time.time()}
            if extra:
                record.update(extra)
            vehicles[ent_id] = record
            log('Local vehicle spawned id=%r type=%r pos=%r' % (ent_id, vid, pos))
        return ent_id

    def in_staging():
        return (state.get('local_round') or {}).get('phase') == 'warmup'

    def piloted_helicopter(owner):
        if owner is None or not owner.inWorld or owner.hp <= 0 or state.get('lobby_active'):
            return None
        info = owner.clientVehicleInfo
        vehicle_id = info.get('vEntId', 0)
        if info.get('vSeatNum') != 0 or vehicle_id not in vehicles:
            return None
        helicopter = BigWorld.entities.get(vehicle_id)
        if (helicopter is not None and helicopter.inWorld and helicopter.vTypeId in helicopter_types
                and helicopter.vPassengers and helicopter.vPassengers[0] == owner.id):
            return helicopter
        return None

    def sync_vehicle_input(owner):
        if not gameglobal.isOffline or state.get('vehicle_generation') != generation:
            return
        vehicle = getattr(owner, 'vehicleEnt', None)
        if (vehicle is not None and vehicle.id in vehicles and vehicle.inWorld and owner.isDriver()
                and owner.ap is not owner._vehiclePhysics):
            # Offline seat callbacks can attach the pilot before the avatar's
            # input state changes. Reload the original vehicle key bindings.
            owner.setVehiclePhysics()
            log('Local vehicle input restored id=%r' % vehicle.id)

    def bind_vehicle_callbacks(vehicle):
        model = getattr(vehicle, 'model', None)
        motors = getattr(model, 'motors', ())
        if not motors:
            return
        motor = motors[0]
        record = vehicles[vehicle.id]
        binding = record.get('motor_callbacks')
        if binding is not None and binding[0] is motor:
            return
        # Keep bound Python callbacks alive for the lifetime of the C++ motor.
        # Otherwise its borrowed pointers can refer to subsequently reused objects.
        collision = vehicle.collisionCallBack
        speed = vehicle.nodifyVehicleInfo
        record['motor_callbacks'] = (motor, collision, speed)
        motor.collisionCallback = collision
        motor.nodifyVehicleInfo = speed

    def wrap_motor_loaded(original):
        def motor_loaded(vehicle, *args, **kwargs):
            result = original(vehicle, *args, **kwargs)
            if gameglobal.isOffline and vehicle.id in vehicles:
                bind_vehicle_callbacks(vehicle)
            return result
        return motor_loaded

    motor_loaders = [(veh_mod.Vehicle, 'setVehicleModelsLoadComplete')]
    helicopter_module = find_module('helicopter')
    if helicopter_module is not None:
        motor_loaders.append((helicopter_module.Helicopter, 'setHelicopterModelsLoadComplete'))
    for cls, name in motor_loaders:
        backup_name = '_hypOriginalLocal_' + name
        original_loaded = getattr(cls, backup_name, getattr(cls, name))
        original_loaded = getattr(original_loaded, 'im_func', original_loaded)
        setattr(cls, backup_name, original_loaded)
        setattr(cls, name, wrap_motor_loaded(original_loaded))

    def set_helicopter_translation(motor, pressed):
        forward = int(key_mod.KEY_W in pressed) - int(key_mod.KEY_S in pressed)
        lateral = int(key_mod.KEY_A in pressed) - int(key_mod.KEY_D in pressed)
        motion = motor.move
        # The native flight motor uses (forward, vertical, left) in body space.
        if motion[0] != forward or motion[2] != lateral:
            motor.move = (forward, motion[1], lateral)

    def check_helicopter_keys():
        if state.get('vehicle_generation') != generation:
            return
        active = helicopter_input.pop('active', None)
        if active is None:
            return
        helicopter, motor, pressed = active
        owner = BigWorld.player()
        if (piloted_helicopter(owner) is helicopter and not owner.ap.needShowCursor()
                and not getattr(owner, 'lockHotKey', False)):
            pressed.intersection_update(key for key in translation_keys if BigWorld.isKeyDown(key))
        else:
            pressed.clear()
        if BigWorld.entities.get(helicopter.id) is helicopter and helicopter.inWorld:
            set_helicopter_translation(motor, pressed)
        if pressed:
            helicopter_input['active'] = helicopter, motor, pressed
            BigWorld.callback(0.05, check_helicopter_keys)

    def handle_helicopter_key(owner, is_down, key):
        if key not in translation_keys:
            return False
        helicopter = piloted_helicopter(owner)
        if helicopter is None:
            return False
        if owner.ap.needShowCursor() or getattr(owner, 'lockHotKey', False):
            return False
        motors = getattr(helicopter.model, 'motors', ())
        if not motors or not hasattr(motors[0], 'move'):
            return True
        motor = motors[0]
        active = helicopter_input.get('active')
        if active is not None and active[0] is helicopter and active[1] is motor:
            pressed = active[2]
        else:
            if active is not None and active[0] is not helicopter and active[0].inWorld:
                set_helicopter_translation(active[1], ())
            pressed = set()
        if is_down:
            pressed.add(key)
        else:
            pressed.discard(key)
        set_helicopter_translation(motor, pressed)
        if active is not None or pressed:
            helicopter_input['active'] = helicopter, motor, pressed
        if active is None and pressed:
            BigWorld.callback(0.05, check_helicopter_keys)
        return True

    def spawn_nearby_helicopter(owner):
        if (not helicopter_types or state.get('lobby_active') or in_staging()
                or owner.hp <= 0 or owner.inParachuting() or owner.isOnPlane()):
            return
        active_helicopters = [(eid, entry) for eid, entry in vehicles.items()
                              if entry.get('vTypeId') in helicopter_types]
        if len(active_helicopters) >= HELIPAD_MAX_ACTIVE:
            return
        origin = owner.position
        claimed_pads = set(entry.get('helipad_index') for _, entry in active_helicopters
                           if entry.get('helipad_index') is not None)
        pad_candidates = []
        for idx, (hx, hy, hz) in enumerate(HUKOU_HELIPADS):
            if idx in claimed_pads:
                continue
            dist_sq = (hx - origin.x) ** 2 + (hz - origin.z) ** 2
            if dist_sq <= HELIPAD_SPAWN_DISTANCE ** 2:
                pad_candidates.append((dist_sq, idx, hx, hy, hz))
        pad_candidates.sort(key=lambda row: row[0])
        for dist_sq, idx, hx, hy, hz in pad_candidates:
            occupied = False
            for eid in vehicles:
                ent = BigWorld.entities.get(eid)
                if ent is not None and (ent.position.x - hx) ** 2 + (ent.position.z - hz) ** 2 < HELIPAD_OCCUPIED_RADIUS ** 2:
                    occupied = True
                    break
            if occupied:
                continue
            hit = BigWorld.collide(owner.spaceID, (hx, hy + 12.0, hz), (hx, hy - 12.0, hz))
            if hit is None:
                hit = BigWorld.collide(owner.spaceID, (hx, hy + 25.0, hz), (hx, hy - 25.0, hz))
            if hit is None or abs(hit[0].y - hy) > 15.0:
                continue
            pad_y = hit[0].y + 0.1
            entity_id = spawn_vehicle(helicopter_types[0], (hx, pad_y, hz), 0.0,
                                      extra={'helipad_index': idx})
            if entity_id:
                log('Local helicopter placed on helipad=%r id=%r distance=%.0f pos=(%.1f, %.1f, %.1f)' % (
                    idx, entity_id, math.sqrt(dist_sq), hx, pad_y, hz))
                return

    veh_cls = veh_mod.Vehicle
    editor = gameglobal.rds.ui.vehicleEditor
    editor_cls = type(editor)
    editor_show = getattr(editor_cls, '_hypOriginalLocalShow', editor_cls.show)
    editor_cls._hypOriginalLocalShow = editor_show

    def show_editor(view, vehicle):
        if gameglobal.isOffline and vehicle.id in state.get('local_vehicles', {}):
            return
        return editor_show(view, vehicle)

    editor_cls.show = show_editor
    if editor.widget is not None:
        editor.clearWidget()
    orig_pick_use = getattr(veh_cls, '_hypOriginal_pickUse', veh_cls.pickUse)
    veh_cls._hypOriginal_pickUse = orig_pick_use

    def diag_pick_use(veh_self, *args, **kwargs):
        owner = BigWorld.player()
        const_mod = orig_pick_use.im_func.func_globals.get('const')
        ct = getattr(const_mod, 'CT_ENTER_VEHICLE', None)
        log('Vehicle.pickUse called id=%r visible=%r onVeh=%r checkStatus=%r motors=%r passengers=%r' % (
            veh_self.id,
            getattr(owner, 'isModelVisible', None),
            owner.isOnVehicle() if owner and hasattr(owner, 'isOnVehicle') else None,
            owner.checkStatus(ct) if owner and ct is not None else None,
            getattr(getattr(veh_self, 'model', None), 'motors', None),
            getattr(veh_self, 'vPassengers', None)))
        return orig_pick_use(veh_self, *args, **kwargs)

    veh_cls.pickUse = diag_pick_use

    original_enter = getattr(commands, '_hypOriginal_vApplyEnter', commands.vApplyEnter)
    commands._hypOriginal_vApplyEnter = original_enter

    def v_apply_enter(vEntId, specifySeat=False, seatNum=0, p=None):
        if not gameglobal.isOffline:
            return original_enter(vEntId, specifySeat, seatNum, p)
        try:
            owner = BigWorld.player()
            veh = BigWorld.entity(vEntId)
            if owner is None or veh is None or not veh.inWorld:
                return False
            vdata = vd.get(getattr(veh, 'vTypeId', 0), {})
            max_seats = get_seat_count(vdata)
            passengers = list(getattr(veh, 'vPassengers', ()) or [0] * max_seats)
            if owner.id in passengers:
                return False
            if specifySeat and not 0 <= seatNum < len(passengers):
                return False
            if vEntId in vehicles and veh.vTypeId in helicopter_types and not any(passengers):
                # The pick prompt normally proposes the nearest seat, often a passenger seat.
                target_seat = 0
            else:
                target_seat = seatNum if specifySeat else None
            if target_seat is None or target_seat >= len(passengers) or passengers[target_seat]:
                target_seat = None
                for candidate, occ in enumerate(passengers):
                    if not occ:
                        target_seat = candidate
                        break
            if target_seat is None:
                return False
            old_passengers = list(passengers)
            passengers[target_seat] = owner.id
            veh.vPassengers = passengers
            if target_seat == 0:
                veh.vLastDriverId = owner.id
            if hasattr(veh, 'set_vPassengers'):
                veh.set_vPassengers(old_passengers)
            veh.onEnteredVehicle(owner.id, target_seat)
            if target_seat == 0 and vEntId in vehicles:
                bind_vehicle_callbacks(veh)
                BigWorld.callback(0.0, lambda: sync_vehicle_input(owner))
            log('Local vehicle entered id=%r seat=%r' % (vEntId, target_seat))
            return True
        except Exception:
            log('Local vApplyEnter failed: %s' % traceback.format_exc())
            return False

    commands.vApplyEnter = v_apply_enter

    original_leave = getattr(commands, '_hypOriginal_vApplyLeave', commands.vApplyLeave)
    commands._hypOriginal_vApplyLeave = original_leave

    def v_apply_leave(suggestPos=None, p=None):
        if not gameglobal.isOffline:
            return original_leave(suggestPos, p)
        try:
            owner = BigWorld.player()
            info = getattr(owner, 'clientVehicleInfo', None)
            vEntId = info.get('vEntId', 0)
            from_seat = info.get('vSeatNum', 0)
            veh = BigWorld.entity(vEntId) if vEntId else None
            if veh is None:
                return False
            old_passengers = list(getattr(veh, 'vPassengers', ()) or [])
            passengers = [0 if eid == owner.id else eid for eid in old_passengers]
            veh.vPassengers = passengers
            if hasattr(veh, 'set_vPassengers'):
                veh.set_vPassengers(old_passengers)
            pos = suggestPos if suggestPos is not None else owner.getSeatOffsetPos(from_seat, 2.0)
            veh.onLeaveVehicle(owner.id, from_seat, pos)
            log('Local vehicle left id=%r seat=%r' % (vEntId, from_seat))
            return True
        except Exception:
            log('Local vApplyLeave failed: %s' % traceback.format_exc())
            return False

    commands.vApplyLeave = v_apply_leave

    original_switch = getattr(commands, '_hypOriginal_vApplySwitchSeat', commands.vApplySwitchSeat)
    commands._hypOriginal_vApplySwitchSeat = original_switch

    def v_apply_switch(player_arg, targetSeatNum):
        if not gameglobal.isOffline:
            return original_switch(player_arg, targetSeatNum)
        try:
            owner = BigWorld.player()
            info = getattr(owner, 'clientVehicleInfo', None)
            vEntId = info.get('vEntId', 0)
            from_seat = info.get('vSeatNum', 0)
            veh = BigWorld.entity(vEntId) if vEntId else None
            if veh is None:
                return False
            old_passengers = list(getattr(veh, 'vPassengers', ()) or [])
            if not 0 <= targetSeatNum < len(old_passengers) or old_passengers[targetSeatNum]:
                return False
            passengers = [0 if eid == owner.id else eid for eid in old_passengers]
            passengers[targetSeatNum] = owner.id
            veh.vPassengers = passengers
            if targetSeatNum == 0:
                veh.vLastDriverId = owner.id
            if hasattr(veh, 'set_vPassengers'):
                veh.set_vPassengers(old_passengers)
            veh.onSwitchVehicleSeat(owner.id, from_seat, targetSeatNum)
            if targetSeatNum == 0 and vEntId in vehicles:
                bind_vehicle_callbacks(veh)
                BigWorld.callback(0.0, lambda: sync_vehicle_input(owner))
            log('Local vehicle switched seat=%r->%r' % (from_seat, targetSeatNum))
            return True
        except Exception:
            log('Local vApplySwitchSeat failed: %s' % traceback.format_exc())
            return False

    commands.vApplySwitchSeat = v_apply_switch

    for noop_name in ('updateVehicleDir', 'updateVehicleMovement'):
        orig = getattr(commands, '_hypOriginal_' + noop_name, getattr(commands, noop_name))
        setattr(commands, '_hypOriginal_' + noop_name, orig)

        def make_noop(original):
            def noop(*args, **kwargs):
                if not gameglobal.isOffline:
                    return original(*args, **kwargs)
                return None
            return noop

        setattr(commands, noop_name, make_noop(orig))

    def refresh_vehicles():
        if state.get('vehicle_generation') != generation:
            return
        try:
            owner = BigWorld.player()
            if owner is not None and owner.inWorld:
                sync_vehicle_input(owner)
                origin = owner.position
                for eid in list(vehicles):
                    ent = BigWorld.entities.get(eid)
                    if ent is None:
                        vehicles.pop(eid, None)
                        continue
                    if not ent.inWorld:
                        created = vehicles[eid].setdefault('created_at', time.time())
                        if time.time() - created > 30 and not any(ent.vPassengers):
                            BigWorld.destroyEntity(eid)
                            vehicles.pop(eid, None)
                            log('Local vehicle unloaded after model timeout id=%r' % eid)
                        continue
                    bind_vehicle_callbacks(ent)
                    dist_sq = sum((a - b) ** 2 for a, b in zip(ent.position, origin))
                    if dist_sq > 160000 and not any(getattr(ent, 'vPassengers', ()) or ()):
                        BigWorld.destroyEntity(eid)
                        vehicles.pop(eid, None)
                spawn_nearby_helicopter(owner)
                ground_count = sum(entry.get('vTypeId') not in helicopter_types for entry in vehicles.values())
                if (ground_count < state['vehicle_limit'] and not state.get('lobby_active')
                        and not in_staging() and not owner.inParachuting() and not owner.isOnPlane()):
                    yaw = BigWorld.dcursor().yaw
                    rng = random.Random(int(time.time() * 10) + len(vehicles))
                    offsets = [(18.0, 0.0)] if not ground_count else []
                    while len(offsets) < state['vehicle_limit'] - ground_count:
                        offsets.append((rng.uniform(30.0, 180.0), rng.uniform(-math.pi, math.pi)))
                    for dist, ang in offsets:
                        x = origin.x + math.sin(yaw + ang) * dist
                        z = origin.z + math.cos(yaw + ang) * dist
                        if any((x - hx) ** 2 + (z - hz) ** 2 < (HELIPAD_OCCUPIED_RADIUS + 6.0) ** 2
                               for hx, _, hz in HUKOU_HELIPADS):
                            continue
                        hit = BigWorld.collide(owner.spaceID, (x, 1000.0, z),
                                               (x, -1000.0, z))
                        if hit is None:
                            continue
                        pos = (x, hit[0].y + 0.05, z)
                        if any(sum((a - b) ** 2 for a, b in zip(pos, BigWorld.entities.get(eid).position)) < 144
                               for eid in vehicles if BigWorld.entities.get(eid) is not None):
                            continue
                        vid = land_types[rng.randrange(len(land_types))]
                        spawn_vehicle(vid, pos, rng.uniform(0, math.pi * 2))
                        break
        except Exception:
            log('Local vehicle refresh failed: %s' % traceback.format_exc())
        BigWorld.callback(3.0, refresh_vehicles)

    BigWorld.callback(0.3, refresh_vehicles)

    # Keep PressKeyF F_VEHICLE and F_BOX markers synced with nearby vehicles and death boxes.
    ui_pick_const = getattr(gameglobal.rds.ui.pressKeyF.addFakeMarker.im_func.func_globals.get('uiPickConst'), 'F_VEHICLE', None)
    pick_mod = find_module('guis.uipickconst')
    if ui_pick_const is None:
        ui_pick_const = getattr(pick_mod, 'F_VEHICLE', None)
    ui_box_const = getattr(pick_mod, 'F_BOX', None)
    marked_vehicles = state.setdefault('marked_vehicles', set())
    marked_boxes = state.setdefault('marked_death_boxes', set())

    def update_vehicle_markers():
        if state.get('vehicle_generation') != generation:
            return
        if state.get('lobby_active'):
            BigWorld.callback(1, update_vehicle_markers)
            return
        try:
            owner = BigWorld.player()
            pkf = getattr(gameglobal.rds.ui, 'pressKeyF', None)
            if owner is not None and owner.inWorld and pkf is not None and ui_pick_const is not None:
                on_vehicle = owner.isOnVehicle()
                want = set()
                if not on_vehicle:
                    origin = owner.position
                    for eid in list(vehicles):
                        ent = BigWorld.entities.get(eid)
                        if ent is None or not ent.inWorld:
                            continue
                        dist_sq = sum((a - b) ** 2 for a, b in zip(ent.position, origin))
                        reach = ent.trapDist if ent.vTypeId in helicopter_types else 4.5
                        if dist_sq <= reach ** 2:
                            want.add(ent)
                current_marked = pkf.markerEntities.get(ui_pick_const, set())
                removed = [ent for ent in marked_vehicles if ent not in want]
                added = [ent for ent in want if ent not in current_marked]
                if removed:
                    pkf.removeMarker(ui_pick_const, removed)
                    for ent in removed:
                        marked_vehicles.discard(ent)
                if added:
                    pkf.addMarker(ui_pick_const, added)
                    for ent in added:
                        marked_vehicles.add(ent)
                    log('Local vehicle F-prompt shown count=%r pickUI=%r' % (
                        len(added), added[0].getPickUIInfo() if hasattr(added[0], 'getPickUIInfo') else None))
                if ui_box_const is not None:
                    want_boxes = set()
                    if not on_vehicle:
                        origin = owner.position
                        corpses = state.get('local_death_boxes', {})
                        supplies = (state.get('local_supply') or {}).get('landed', ())
                        for bid in list(corpses) + list(supplies):
                            box_ent = BigWorld.entities.get(bid)
                            if box_ent is None or not box_ent.inWorld:
                                corpses.pop(bid, None)
                                continue
                            if not getattr(box_ent, 'itemList', None):
                                continue
                            dist_sq = sum((a - b) ** 2 for a, b in zip(box_ent.position, origin))
                            if dist_sq <= 3.5 ** 2:
                                want_boxes.add(box_ent)
                    cur_box_marked = pkf.markerEntities.get(ui_box_const, set())
                    rem_boxes = [ent for ent in marked_boxes if ent not in want_boxes]
                    add_boxes = [ent for ent in want_boxes if ent not in cur_box_marked]
                    if rem_boxes:
                        pkf.removeMarker(ui_box_const, rem_boxes)
                        for ent in rem_boxes:
                            marked_boxes.discard(ent)
                    if add_boxes:
                        pkf.addMarker(ui_box_const, add_boxes)
                        for ent in add_boxes:
                            marked_boxes.add(ent)
        except Exception:
            log('Local vehicle marker update failed: %s' % traceback.format_exc())
        BigWorld.callback(0.25, update_vehicle_markers)

    BigWorld.callback(0.25, update_vehicle_markers)

    # Bind F7 to summon a nearby vehicle 8m ahead of the player.
    # install_parachute has installed this generation's key handler already.
    orig_key = player.handleKeyEvent.im_func
    type(player)._hypOriginalVehicleHandleKeyEvent = orig_key
    base_key_fn = getattr(type(player), '_hypOriginalWorldHandleKeyEvent', orig_key)
    key_mod = base_key_fn.func_globals.get('keys')
    translation_keys = tuple(getattr(key_mod, name) for name in ('KEY_W', 'KEY_A', 'KEY_S', 'KEY_D')
                             if hasattr(key_mod, name))
    helicopter_input = state.setdefault('local_helicopter_input', {})
    previous_input = helicopter_input.pop('active', None)
    if previous_input is not None and previous_input[0].inWorld:
        set_helicopter_translation(previous_input[1], ())
    f7_key = getattr(key_mod, 'KEY_F7', None)
    if f7_key is not None or translation_keys:
        def handle_vehicle_key(owner, is_down, key, mods):
            if gameglobal.isOffline and handle_helicopter_key(owner, is_down, key):
                return True
            if gameglobal.isOffline and f7_key is not None and key == f7_key and is_down:
                try:
                    yaw = BigWorld.dcursor().yaw
                    x = owner.position.x + math.sin(yaw) * 8.0
                    z = owner.position.z + math.cos(yaw) * 8.0
                    hit = BigWorld.collide(owner.spaceID, (x, 1000.0, z), (x, -1000.0, z))
                    if hit is not None:
                        for eid in list(vehicles):
                            entity = BigWorld.entities.get(eid)
                            if (entity is not None and entity.vTypeId not in helicopter_types
                                    and not any(entity.vPassengers)):
                                BigWorld.destroyEntity(eid)
                                vehicles.pop(eid, None)
                        vid = land_types[int(time.time()) % len(land_types)]
                        spawn_vehicle(vid, (x, hit[0].y + 0.05, z), yaw + math.pi * 0.5)
                except Exception:
                    log('Local F7 vehicle spawn failed: %s' % traceback.format_exc())
                return True
            return orig_key(owner, is_down, key, mods)
        type(player).handleKeyEvent = handle_vehicle_key
        log('Local vehicle controls ready: F7 summon, WASD helicopter translation')


def install(player, state, log):
    install_map_markers(player, log)
    install_parachute(player, state, log)
    install_loot(player, state, log)
    install_vehicles(player, state, log)
    supply_scope = {}
    execfile('I:/hyxd/hyp/_local_server/offline_supply.py', supply_scope)
    supply_scope['install'](state, log)
    lm = gameglobal.rds.ui.littleMap
    rect = getattr(lm, 'mapRect', None)
    if rect and len(rect) == 4 and rect[2] > 0 and rect[3] > 0:
        state['battle_map_rect'] = tuple(rect)
    flight_scope = {}
    execfile('I:/hyxd/hyp/_local_server/offline_flight.py', flight_scope)
    flight_scope['install'](player, state, log)
    if state.get('world_diagnostic_version') == 11:
        return
    module = next((module for name, module in sys.modules.items()
                   if name.lower().endswith('helpers.droppeditemmanager')), None)
    if module is not None:
        records = module.IHRIDD.data
        log('Original loot heap count=%r sample=%r' % (len(records), list(records.items())[:2]))
        log('Original dropped item APIs=%r' % [name for name in dir(module.FakeEntity)
            if any(word in name.lower() for word in ('entity', 'destroy', 'remove'))])
    types = player.refreshAvatarStatus.im_func.func_globals['gametypes']
    log('Original parachute statuses=%r' % {name: getattr(types, name) for name in dir(types)
        if name.startswith('AVATAR_STATUS_') and ('PARA' in name or 'COMBAT' in name)})
    log('Original inventory callbacks=%r' % [name for name in dir(player)
        if any(word in name.lower() for word in ('invupdated', 'equipupdated', 'equipchange', 'invchange', 'ownitem', 'invand', 'equipand'))])
    log('LittleMap diag widget=%r canShow=%r spaceNo=%r teamEntIds=%r teamInfo=%r playerIcon=%r mapRect=%r' % (
        lm.widget, lm.canShow(), getattr(player, 'spaceNo', None),
        getattr(player, 'teamEntIds', None), getattr(player, 'teamInfo', None),
        getattr(lm, 'playerIcon', None), getattr(lm, 'mapRect', None)))
    log('Player energy/hp attrs=%r' % [k for k in dir(player) if any(w in k.lower() for w in ('ep', 'ener', 'power', 'hp'))])
    try:
        ui_utils = module.DroppedItem.getPickUIInfo.im_func.func_globals['uiUtils']
        veh_mod = find_module('vehicle')
        vd = getattr(veh_mod, 'VD', None)
        if vd is not None:
            log('Vehicle defs=%r' % [(vid, sorted(vdata.keys())[:15], vdata.get('vehicleType'), vdata.get('vehicleName'), vdata.get('maxHp'), vdata.get('maxFuel'))
                                     for vid, vdata in sorted(vd.data.items())[:15]])
        item_defs_all = player.clientEquipsAndInv.loadAmmo.im_func.func_globals['ID'].data
        guns = [(iid, ui_utils.getItemNameById(iid), d.get('bulletType'), d.get('slotId'))
                for iid, d in sorted(item_defs_all.items()) if 10000 <= iid < 20000]
        ammos = [(iid, ui_utils.getItemNameById(iid))
                 for iid, d in sorted(item_defs_all.items()) if 30000 <= iid < 40000]
        log('All guns (%d)=%r' % (len(guns), guns))
        log('All ammos (%d)=%r' % (len(ammos), ammos))
        veh_diag = [(eid, getattr(BigWorld.entities.get(eid), 'vTypeId', None),
                     BigWorld.entities.get(eid).isVehicleLoadComplete() if BigWorld.entities.get(eid) else None,
                     getattr(BigWorld.entities.get(eid), 'brokenState', None),
                     getattr(getattr(BigWorld.entities.get(eid), 'model', None), 'attachments', None))
                    for eid in list(state.get('local_vehicles', {}))[:4]]
        log('Local vehicle models=%r' % veh_diag)
        pkf = gameglobal.rds.ui.pressKeyF
        near_veh = next(iter(state.get('marked_vehicles', ())), None)
        log('PressKeyF diag target=%r markers=%r markerEnts=%r veh=%r keyFuncs=%r pickUI=%r motors=%r' % (
            pkf.getPickTargetEnt() if hasattr(pkf, 'getPickTargetEnt') else None,
            getattr(pkf, 'markers', None),
            {k: [getattr(e, 'id', e) for e in v] for k, v in getattr(pkf, 'markerEntities', {}).items()},
            getattr(near_veh, 'id', None),
            near_veh.getKeyFuncInfos() if near_veh and hasattr(near_veh, 'getKeyFuncInfos') else None,
            near_veh.getPickUIInfo() if near_veh and hasattr(near_veh, 'getPickUIInfo') else None,
            getattr(getattr(near_veh, 'model', None), 'motors', None)))
        if vd is not None:
            log('VD detail=%r' % [
                (vid, vdata.get('vehicleType'), vdata.get('modelName'), vdata.get('vehicleModel'),
                 {k: v for k, v in vdata.items() if 'hp' in k.lower() or 'fuel' in k.lower() or 'smoke' in k.lower() or 'broken' in k.lower() or 'type' in k.lower() or 'name' in k.lower()})
                for vid, vdata in sorted(vd.data.items())
            ])
    except Exception:
        log('Catalog diag failed: %s' % traceback.format_exc())
    state['world_diagnostic_version'] = 11
