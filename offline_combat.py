# -*- coding: utf-8 -*-
"""Local combat bridge for the original Python 2 client."""
import sys
import time
import uuid
import copy
import traceback

import BigWorld
import gameglobal


M16_ID = 10201
AUG_ID = 10208
HOLOGRAPHIC_SIGHT_ID = 21002
M16_HOLOGRAPHIC = (M16_ID, HOLOGRAPHIC_SIGHT_ID)
# Optical-axis fallback distances for the native sight models.
OPTIC_CENTER_DEPTHS = {
    (AUG_ID, HOLOGRAPHIC_SIGHT_ID): 0.122008,
    (AUG_ID, 21101): 0.117092,
    (AUG_ID, 21102): 0.03,
    M16_HOLOGRAPHIC: 0.110018,
}
# Bind-pose centers of the holographic glass and AUG 2x rear opening.
OPTIC_LENS_CENTERS = {
    (AUG_ID, HOLOGRAPHIC_SIGHT_ID): (
        'HP_sightBlendBone21002_10208_jm', (0.05223546, 0.19322627, 0.00026567)),
    (AUG_ID, 21101): ('HP_sightBlendBone21101_10208_jm', (0.050, 0.19123, 0.00081732)),
    M16_HOLOGRAPHIC: ('HP_sightBlendBone21002_10201_jm', (0.07985, 0.18946, 0.000005)),
}
AUG_OPTIC_NEAR_PLANE = 0.03
AUG_MIN_OPTIC_EYE_RELIEF = 0.18


class SightCenter(object):
    def __init__(self, position):
        self.pos = position


def install_local_optics(model_module):
    model_class = model_module.WeaponModel
    camera = getattr(model_class, '_hypOriginalGetIronSightCameraNode', model_class.getIronSightCameraNode)
    center = getattr(model_class, '_hypOriginalGetIronSightCenterNode', model_class.getIronSightCenterNode)
    near_plane = getattr(model_class, '_hypOriginalGetIronSightNearPlane', model_class.getIronSightNearPlane)
    shot = getattr(model_class, '_hypOriginalPlayShotAction', model_class.playShotAction)
    telescope_visible = getattr(model_class, '_hypOriginalUpdateTelescopeModelVisible',
                                model_class.updateTelescopeModelVisible)
    model_class._hypOriginalGetIronSightCameraNode = camera
    model_class._hypOriginalGetIronSightCenterNode = center
    model_class._hypOriginalGetIronSightNearPlane = near_plane
    model_class._hypOriginalPlayShotAction = shot
    model_class._hypOriginalUpdateTelescopeModelVisible = telescope_visible
    offsets = model_module.clientConst.IRON_SIGHT_CAMERA_OFFSET_DICT
    for key in OPTIC_CENTER_DEPTHS:
        offsets.pop(key, None)

    def local_optic(weapon_model):
        owner = BigWorld.player()
        if (not gameglobal.isOffline or owner is None or weapon_model.entityID != owner.id
                or weapon_model.weaponID not in (AUG_ID, M16_ID)):
            return None
        optic = weapon_model.getTelescope()
        if optic is not None and (weapon_model.weaponID, optic.itemId) in OPTIC_CENTER_DEPTHS:
            return optic

    def lens_position(model, key, model_space=False):
        lens = OPTIC_LENS_CENTERS.get(key)
        if lens is None:
            return None
        try:
            bone = model.node(lens[0])
        except (AttributeError, LookupError, ValueError, RuntimeError):
            return None
        if bone is not None:
            matrix = bone.modelMatrix if model_space else model_module.Math.Matrix(bone)
            return matrix.applyPoint(lens[1])

    def camera_node(weapon_model):
        optic = local_optic(weapon_model)
        if optic is None or weapon_model.model is None:
            return camera(weapon_model)
        key = (weapon_model.weaponID, optic.itemId)
        if key in offsets:
            return camera(weapon_model)
        scoped = weapon_model.getIronSightAccessory(optic.part)
        node = weapon_model.model.node('HP_camera')
        if scoped is None or scoped.model is None:
            node.useOffset = False
            return node
        # The normal sight uses different anchors. Calibrate against the
        # first-person optic even when the camera asks before the model swap.
        optic_sight = scoped.model.node('HP_sight').modelMatrix
        optic_sight.invert()
        optic_camera = scoped.model.node('HP_camera').modelMatrix
        lens = lens_position(scoped.model, key, model_space=True)
        if lens is not None:
            view = model_module.Math.Matrix(optic_camera)
            view.invert()
            relative = view.applyPoint(lens)
            setback = 0.0
            if weapon_model.weaponID == AUG_ID:
                setback = min(0.0, relative.z - AUG_MIN_OPTIC_EYE_RELIEF)
            optic_camera.translation = optic_camera.applyPoint((relative.x, relative.y, setback))
        optic_camera.postMultiply(optic_sight)
        optic_camera.postMultiply(weapon_model.model.node('HP_sight').modelMatrix)
        offsets[key] = optic_camera.position - node.modelPos
        return camera(weapon_model)

    def center_node(weapon_model):
        optic = local_optic(weapon_model)
        if optic is None:
            return center(weapon_model)
        scoped = weapon_model.getIronSightAccessory(optic.part)
        if scoped is None or scoped.model is None:
            return None
        key = (weapon_model.weaponID, optic.itemId)
        # Use the same optical point as the camera offset, including during recoil.
        lens = lens_position(scoped.model, key)
        if lens is not None:
            return SightCenter(lens)
        try:
            node = scoped.model.node('HP_center')
        except (AttributeError, LookupError, ValueError, RuntimeError):
            node = None
        if node is not None:
            return node
        # Follow the first-person optic's moving camera node during recoil.
        camera_matrix = model_module.Math.Matrix(scoped.model.node('HP_camera'))
        return SightCenter(camera_matrix.applyPoint((0, 0, OPTIC_CENTER_DEPTHS[key])))

    def scope_near_plane(weapon_model):
        distance = near_plane(weapon_model)
        optic = local_optic(weapon_model)
        if (optic is not None and weapon_model.weaponID == AUG_ID
                and (AUG_ID, optic.itemId) in OPTIC_LENS_CENTERS):
            return min(distance, AUG_OPTIC_NEAR_PLANE)
        return distance

    def play_shot(weapon_model):
        optic = local_optic(weapon_model)
        if (optic is not None and weapon_model.weaponID == AUG_ID
                and (AUG_ID, optic.itemId) in OPTIC_LENS_CENTERS
                and BigWorld.player().equipState.isIronSightState):
            # Limit housing movement with the AUG's shorter weapon clip.
            # The native view recoil runs separately.
            return weapon_model.playConfigAction('gunShotAction')
        return shot(weapon_model)

    def update_telescope_visible(weapon_model):
        result = telescope_visible(weapon_model)
        if weapon_model.weaponID != M16_ID:
            return result
        optic = local_optic(weapon_model)
        if optic is None or not BigWorld.player().equipState.isIronSightState:
            return result
        scoped = weapon_model.getIronSightAccessory(optic.part)
        if scoped is None or scoped.model is None:
            return result
        slots = model_module.combatconst
        for part in (slots.EQUIPMENT_SUBSLOT_TELESCOPE, slots.EQUIPMENT_SUBSLOT_TELE_SECOND):
            for accessory in (weapon_model.getNormalAccessory(part), weapon_model.getIronSightAccessory(part)):
                # Item 0 in a telescope slot uses the factory rear sight for this gun.
                if accessory is not None and accessory.itemId == 0 and accessory.model is not None:
                    accessory.model.visible(False)
        return result

    model_class.getIronSightCameraNode = camera_node
    model_class.getIronSightCenterNode = center_node
    model_class.getIronSightNearPlane = scope_near_plane
    model_class.playShotAction = play_shot
    model_class.updateTelescopeModelVisible = update_telescope_visible


def install(player, state, log):
    weapons = getattr(player, 'equipWeapons', {})
    inventory = player.clientEquipsAndInv
    native = inventory.loadAmmo.im_func.func_globals
    constants = native['combatconst']
    Item = native['Item']
    if not state.get('damage_data_logged'):
        for weapon in weapons.values():
            if weapon is not None and getattr(weapon, 'isGun', False):
                log('Local gun damage configuration id=%r data=%r' % (
                    weapon.id, {key: value for key, value in weapon.getItemData().items()
                     if any(word in key.lower() for word in ('damage', 'hurt', 'power', 'hit'))}))
        state['damage_data_logged'] = True

    def item(item_id, count=1, slots=None):
        return Item(int(uuid.uuid4().hex[:7], 16), item_id, count, slots or {})

    def down_state():
        return state.get('player_downed') or {}

    def tick_breath(owner, elapsed):
        duration = state.get('chip_breath_duration')
        recovery = state.get('chip_breath_recovery')
        if not callable(duration) or not callable(recovery):
            return
        maximum = state.get('chip_breath_max')
        if maximum is None:
            maximum = duration(4.0)
            state['chip_breath_max'] = maximum
        left = state.get('chip_breath_left', maximum)
        held = getattr(owner, 'inHoldBreath', None)
        held = bool(held()) if callable(held) else False
        if held:
            left = max(0.0, left - elapsed)
        else:
            left = min(maximum, left + elapsed * recovery(1.0))
        state['chip_breath_left'] = left

    # Use the original inventory objects, so the reload animation's cue can
    # transfer real ammunition rather than updating a separate HUD counter.
    starter_weapons = weapons.values() if not state.get('starter_weapons_initialized') and not state.get('local_round') else ()
    for weapon in starter_weapons:
        if weapon is None or not getattr(weapon, 'isGun', False):
            continue
        slot = weapon.slotId
        if inventory.getItemInEquipment(slot, constants.EQUIPMENT_SUBSLOT_BODY) is None:
            prop = constants.COMBINED_EQUIPMENT_ID_PROP_MAP[slot]
            appearance = getattr(player.battleAspect, prop)
            parts = {index: item(part_id) for index, part_id in enumerate(appearance)
                     if index != constants.EQUIPMENT_SUBSLOT_BODY and part_id}
            inventory.insertItemToEquipment(item(weapon.id, slots=parts), slot,
                                            constants.EQUIPMENT_SUBSLOT_BODY)
            capacity = inventory.calcAmmoCapacity(slot)
            inventory.insertItemToEquipment(item(weapon.bulletType, capacity), slot,
                                            constants.EQUIPMENT_SUBSLOT_AMMO)
            inventory.itemListContainer.insertItem(item(weapon.bulletType, capacity * 5))
            log('Local ammunition initialized slot=%r gun=%r capacity=%r reserve=%r' % (
                slot, weapon.id, capacity, capacity * 5))
    state['starter_weapons_initialized'] = True

    gun_module = next((module for name, module in sys.modules.items()
                       if name.lower().endswith('weapon.weapongun')), None)
    if gun_module is None:
        raise RuntimeError('Original weapon module is not loaded')
    gun_cls = gun_module.WeaponBaseGun
    for name in ('bulletCnt', 'bulletMaxCnt', 'bulletInBag'):
        saved = '_hypOriginal_' + name
        original = getattr(gun_cls, saved, getattr(gun_cls, name))
        setattr(gun_cls, saved, original)

        def ammo_value(weapon, name=name, original=original):
            if not gameglobal.isOffline or weapon.owner is not BigWorld.player():
                return original.fget(weapon)
            if name == 'bulletCnt':
                ammo = weapon.owner.clientEquipsAndInv.getItemInEquipment(
                    weapon.slotId, constants.EQUIPMENT_SUBSLOT_AMMO)
                return ammo.cwrap if ammo is not None else 0
            if name == 'bulletMaxCnt':
                return weapon.owner.clientEquipsAndInv.calcAmmoCapacity(weapon.slotId)
            return weapon.owner.getBulletCntInBag(weapon.bulletType)

        setattr(gun_cls, name, property(ammo_value, original.fset, original.fdel))

    # Apply the explicitly pending spread/recoil arrays at real weapon read
    # sites.  Only numeric native results are changed; unknown vector methods
    # keep their original behaviour.  Native spread/recoil arrays and the
    # aimHRecoilDecayReduceRatio scalar are bound by Claude; no name-based
    # accuracy wrapper is installed here.

    command_module = next((module for name, module in sys.modules.items()
                           if name.lower().endswith('helpers.servercmd')), None)
    if command_module is None:
        raise RuntimeError('Original server command module is not loaded')

    for name in ('beginAttackWithRayWeapon', 'beginAttackWithDestributeWeapon'):
        original = getattr(command_module, '_hypOriginal_' + name,
                           getattr(command_module, name))
        setattr(command_module, '_hypOriginal_' + name, original)

        def fire(now, start, ends, slot, original=original):
            if not gameglobal.isOffline:
                return original(now, start, ends, slot)
            owner = BigWorld.player()
            if down_state() and not down_state().get('can_shoot'):
                return False
            if owner is not None:
                tick_breath(owner, 0.1)
            if state.get('battle_ray_audit'):
                log('Native player audit ray start=%r ends=%r camera=%r direction=%r dcYaw=%r dcPitch=%r' % (
                    start, ends, BigWorld.camera().position, BigWorld.camera().direction,
                    BigWorld.dcursor().yaw, BigWorld.dcursor().pitch))
            inv = owner.clientEquipsAndInv
            result = inv.reduceAmmoAfterShoot(slot, 1)
            owner.refreshCurrentAmmo()
            ammo = inv.getItemInEquipment(slot, constants.EQUIPMENT_SUBSLOT_AMMO)
            log('Local shot slot=%r remaining=%r accepted=%r' % (
                slot, ammo.cwrap if ammo is not None else 0, result))
            return result

        setattr(command_module, name, fire)

    original_reload = getattr(command_module, '_hypOriginalReloadActiveWeapon',
                              command_module.reloadActiveWeapon)
    command_module._hypOriginalReloadActiveWeapon = original_reload

    def reload_active_weapon(slotId=None):
        if not gameglobal.isOffline:
            return original_reload(slotId)
        owner = BigWorld.player()
        if down_state() and not down_state().get('can_reload'):
            return False
        slot = owner.getActiveWeaponSlotId() if slotId is None else slotId
        result = owner.clientEquipsAndInv.loadAmmo(slot, int(uuid.uuid4().hex[:7], 16))
        owner.onLoadAmmo(result, slot)
        log('Local reload completed slot=%r loaded=%r' % (slot, result))
        return result

    command_module.reloadActiveWeapon = reload_active_weapon

    model_module = next((module for name, module in sys.modules.items()
                         if name.lower().endswith('helpers.weaponmodel')), None)
    if model_module is not None:
        install_local_optics(model_module)

    # Any native melee attack command discovered at runtime uses the real
    # interval callback; no API name is assumed.
    for name in tuple(dir(command_module)):
        lower = name.lower()
        if name.startswith('_') or 'melee' not in lower or not callable(
                getattr(command_module, name, None)):
            continue
        original_melee = getattr(command_module, '_hypChipOriginal_' + name,
                                 getattr(command_module, name))
        setattr(command_module, '_hypChipOriginal_' + name, original_melee)

        def make_melee_attack(method_name, original_method):
            # Python 2 compatible closure: no keyword-only captures after *args.
            def melee_attack(*args):
                if not gameglobal.isOffline:
                    return original_method(*args)
                ready = state.setdefault('chip_melee_ready_at', {})
                now = time.time()
                if now < ready.get(method_name, 0):
                    return False
                interval = state.get('chip_melee_interval')
                if callable(interval):
                    ready[method_name] = now + max(0.0, interval(1.0))
                return original_method(*args)
            return melee_attack

        setattr(command_module, name, make_melee_attack(name, original_melee))

    def show_elimination(attacker, victim, attack_icon, headshot=False):
        owner = BigWorld.player()
        if (owner is None or state.get('lobby_active') or not gameglobal.isOffline
                or not hasattr(owner, 'showCombatMsg')):
            return
        current_round = state.get('local_round')

        def display_name(entity):
            if entity is None:
                return ''
            if entity is owner:
                name = getattr(owner, 'roleName', '') or '本地玩家'
            else:
                entry = state.get('local_targets', {}).get(getattr(entity, 'id', None), {})
                name = entry.get('feed_name') or getattr(entity, 'roleName', '') or '人机'
            return name.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')

        line = (display_name(attacker), attack_icon, 'die_2' if headshot else 'die', display_name(victim))

        def deliver(attempts):
            if (state.get('lobby_active') or BigWorld.player() is not owner
                    or state.get('local_round') is not current_round):
                return
            try:
                feed = gameglobal.rds.ui.combatMsgList
                if feed.widget is not None:
                    owner.showCombatMsg(line)
                elif attempts:
                    feed.show()
                    BigWorld.callback(0.1, lambda: deliver(attempts - 1))
            except Exception:
                log('Local elimination display failed: %s' % traceback.format_exc())

        deliver(3)

    state['show_local_elimination'] = show_elimination

    def corpse_position(target, anchor):
        if target is None or len(anchor) != 3:
            return anchor
        try:
            model = target.getAvatarModel()
            point = tuple(model.node('biped Spine1').position)
        except (AttributeError, TypeError, ValueError, RuntimeError):
            return anchor
        if len(point) == 3 and sum((a - b) ** 2 for a, b in zip(point, anchor)) <= 5 ** 2:
            return point
        return anchor

    def defeat_target(entity_id, credited=True, weapon_id=None, headshot=False, attacker=None):
        targets = state.get('local_targets', {})
        entry = targets.get(entity_id)
        target = BigWorld.entities.get(entity_id)
        if entry is None or target is None or entry.get('defeated'):
            return False
        entry['defeated'] = True
        death_pos = tuple(getattr(target, 'position', ()))
        death_round = state.get('local_round')
        if credited:
            state['battle_kills'] = state.get('battle_kills', 0) + 1
        # Freeze the last valid pose. Detaching the filter here can make it
        # reuse its last network position, which predates local movement.
        pose = entry.pop('motion_matrix', None)
        entry['lerp_end'] = 0.0
        if pose is not None and len(death_pos) == 3:
            pose.translation = target.position
        if hasattr(target, 'fireTarget'):
            target.fireTarget = 0
        if hasattr(target, 'isBindedHere'):
            target.isBindedHere = False
        matcher = getattr(target, 'am', None)
        if matcher is not None:
            matcher.matchActualMovement = False
            matcher.enable = False
        stop_action = getattr(getattr(target, 'fashion', None), 'stopAction', None)
        if callable(stop_action):
            stop_action()
        old_life = target.lifeCode
        target.lifeCode = constants.LIFECODE_DEAD
        target.set_lifeCode(old_life)
        bot_name = entry.get('feed_name') or getattr(target, 'roleName', '') or '人机'
        active_gun = target.getActivedWeapon() if hasattr(target, 'getActivedWeapon') else None
        bot_weapon = getattr(active_gun, 'id', None) or entry.get('preferred_weapon')
        round_id = entry.get('round_id')
        log('Local target defeated id=%r nativeDeath=%r position=%r' % (
            entity_id, target.isDead(), death_pos))
        if attacker is not None:
            show_elimination(attacker, target, weapon_id or 'attack_0', headshot)
        elif credited:
            show_elimination(BigWorld.player(), target, weapon_id or 'attack_0', headshot)
        else:
            show_elimination(None, target, 'attack_102')
        notify = state.get('on_local_enemy_defeated')
        if notify:
            notify(entity_id, credited)

        def replace_target():
            if targets.get(entity_id) is not entry:
                return
            corpse = BigWorld.entities.get(entity_id)
            pos = corpse_position(corpse, death_pos)
            if corpse is not None:
                BigWorld.destroyEntity(entity_id)
            targets.pop(entity_id, None)
            spawn_box = state.get('spawn_local_death_box')
            if (callable(spawn_box) and not state.get('lobby_active') and len(pos) == 3
                    and state.get('local_round') is death_round):
                try:
                    spawn_box(entity_id, pos, name=bot_name, round_id=round_id, preferred_weapon=bot_weapon)
                except Exception:
                    log('Local death box spawn failed: %s' % traceback.format_exc())
            spawn = state.get('spawn_local_target')
            if spawn is not None and not state.get('local_round'):
                spawn(BigWorld.player(), state, log)

        BigWorld.callback(2.0 if callable(state.get('spawn_local_death_box')) else 3.0, replace_target)
        return True

    state['defeat_local_enemy'] = defeat_target

    def hit_position(candidate):
        """Normalise a native hit point for chip marks; ignore non-coordinates."""
        if candidate is None:
            return None
        if isinstance(candidate, (tuple, list)):
            if len(candidate) >= 3 and all(isinstance(value, (int, float))
                                           for value in candidate[:3]):
                return tuple(candidate[:3])
            return None
        if hasattr(candidate, '__iter__'):
            try:
                point = tuple(candidate)
                return point[:3] if len(point) >= 3 else None
            except Exception:
                return None
        return None

    def apply_hit(slot, entity_id, encoded_part, position=None):
        targets = state.get('local_targets', {})
        entry = targets.get(entity_id)
        vehicle = state.get('local_vehicles', {}).get(entity_id)
        if entry is None and vehicle is not None:
            entry = {}
        target = BigWorld.entities.get(entity_id)
        owner = BigWorld.player()
        if entry is None or target is None or target.hp <= 0:
            return False
        weapon = next((weapon for weapon in owner.equipWeapons.values()
                       if weapon is not None and getattr(weapon, 'slotId', None) == slot), None)
        if weapon is None:
            return False
        data = weapon.getItemData()
        part = command_module.utils.getHitId(encoded_part)
        raw = data.get('hitDamage', 0) * data.get('partDamage', {}).get(part, 1)
        damage_callback = state.get('chip_outgoing_damage')
        context = {'kind': 'bullet', 'slot': slot, 'entity_id': entity_id,
                   'vehicle': vehicle is not None,
                   'downed': bool(state.get('player_downed'))}
        if callable(damage_callback):
            damage = int(round(damage_callback(raw, context)))
        else:
            damage = int(round(raw * state.get('local_chip_bullet_multiplier', 1)))
        old_hp = target.hp
        target.hp = max(0, old_hp - damage)
        target.set_hp(old_hp)
        # Prefer the native impact point so chip marks/HUD use the real hit
        # position; fall back to the entity position for native reports that
        # omit coordinates.
        mark_position = position if position is not None else getattr(target, 'position', None)
        mark = state.get('chip_mark_enemy')
        if callable(mark):
            mark(entity_id, 'bullet', mark_position)
        current_round = state.get('local_round')
        if (current_round and current_round.get('phase') == 'active'
                and entry.get('round_id') == current_round['id']):
            current_round['damage'] += old_hp - target.hp
        log('Local bullet hit id=%r slot=%r part=%r damage=%r hp=%r->%r' % (
            entity_id, slot, part, damage, old_hp, target.hp))
        if target.hp == 0:
            defeat_target(entity_id, weapon_id=weapon.id, headshot=part in (1, 2))
        return True

    # No immediate explosion on realThrowGrenade.  The native fuse/impact event
    # and thrown item type must be supplied before chip_explode may consume a
    # real grenade; otherwise flash/smoke could be treated as a lethal blast.

    for name in ('attackWithRayWeapon', 'attackWithDestributeWeapon'):
        original = getattr(command_module, '_hypOriginal_' + name,
                           getattr(command_module, name))
        setattr(command_module, '_hypOriginal_' + name, original)

        def hit(now, start, direction, end, slot, entity_ids, body_parts, positions,
                original=original, distributed=(name == 'attackWithDestributeWeapon')):
            if not gameglobal.isOffline:
                return original(now, start, direction, end, slot, entity_ids, body_parts, positions)
            if distributed:
                results = []
                for index, (entity_id, part) in enumerate(zip(entity_ids, body_parts)):
                    pellet = positions[index] if (isinstance(positions, (list, tuple))
                                                  and index < len(positions)) else None
                    results.append(apply_hit(slot, entity_id, part, hit_position(pellet)))
                return results
            # Native reports use either a direct (x, y, z) triple or a
            # sequence of impact points. Normalise the triple first so a
            # leading float is never mistaken for the whole position.
            ray_point = hit_position(positions)
            if ray_point is None:
                first = positions[0] if isinstance(positions, (list, tuple)) and positions else None
                ray_point = hit_position(first)
            if ray_point is None:
                ray_point = hit_position(end)
            return apply_hit(slot, entity_ids, body_parts, ray_point)

        setattr(command_module, name, hit)

    if not state.get('native_ammo_audited'):
        # Verify the extracted client's real inventory methods on a copy.
        # This neither fires the player's weapon nor spends their ammunition.
        audit = copy.deepcopy(inventory)
        for weapon in weapons.values():
            if weapon is None or not getattr(weapon, 'isGun', False):
                continue
            slot = weapon.slotId
            ammo = audit.getItemInEquipment(slot, constants.EQUIPMENT_SUBSLOT_AMMO)
            if ammo is None or ammo.cwrap <= 0:
                continue
            before = ammo.cwrap
            reserve = audit.itemListContainer.countTotalWrapById(weapon.bulletType)
            audit.reduceAmmoAfterShoot(slot, 1)
            after = audit.getItemInEquipment(slot, constants.EQUIPMENT_SUBSLOT_AMMO)
            assert (after.cwrap if after is not None else 0) == before - 1
            audit.loadAmmo(slot, int(uuid.uuid4().hex[:7], 16))
            after = audit.getItemInEquipment(slot, constants.EQUIPMENT_SUBSLOT_AMMO)
            left = audit.itemListContainer.countTotalWrapById(weapon.bulletType)
            assert after.cwrap + left == before + reserve - 1
            log('Native ammunition audit slot=%r before=%r afterReload=%r reserve=%r conservation=OK' % (
                slot, before, after.cwrap, left))
        state['native_ammo_audited'] = True
    player.refreshCurrentAmmo()
    log('Local combat ready guns=%r' % [
        (weapon.slotId, weapon.bulletCnt, weapon.bulletMaxCnt, weapon.bulletInBag)
        for weapon in weapons.values() if weapon is not None and getattr(weapon, 'isGun', False)])
