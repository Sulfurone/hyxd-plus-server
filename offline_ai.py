"""Bounded local control of original AvatarRobot models, weapons and bullets."""
import math
import random
import sys
import time
import traceback

import BigWorld
import Math
import gameglobal


ZONE_RUN_SPEED = 5.0
ZONE_STEPS_PER_TICK = 24
SEARCH_STEPS_PER_TICK = 18
CROWD_CELL_SIZE = 4.0
BOT_SPACING = 1.8
HUNTER_SQUAD_SIZE = 4
HUNTER_APPROACH_SPEED = 14.0
COMBAT_FIRE_RANGE = 90.0
BOT_COMBAT_STEPS_PER_TICK = 12


def crowd_cell(x, z):
    return int(math.floor(x / CROWD_CELL_SIZE)), int(math.floor(z / CROWD_CELL_SIZE))


def crowded_step(crowd, robot_id, origin, x, z):
    cell_x, cell_z = crowd_cell(x, z)
    for dx in (-1, 0, 1):
        for dz in (-1, 0, 1):
            for other_id, other in crowd.get((cell_x + dx, cell_z + dz), ()):
                if other_id == robot_id or abs(other.y - origin.y) > 1.5:
                    continue
                new_distance = (x - other.x) ** 2 + (z - other.z) ** 2
                if new_distance >= BOT_SPACING ** 2:
                    continue
                old_distance = (origin.x - other.x) ** 2 + (origin.z - other.z) ** 2
                if new_distance < old_distance:
                    return True
    return False


def zone_run_heading(origin, current, now):
    center, radius = current.get('center'), current.get('radius', 0)
    if center is None or radius <= 0:
        return None
    dx, dz = center[0] - origin.x, center[1] - origin.z
    urgent = math.hypot(dx, dz) > radius - min(24.0, radius * 0.20)
    next_radius = current.get('next_radius', 0)
    if next_radius <= 0:
        return math.atan2(dx, dz) if urgent else None
    target = current['next_center']
    dx, dz = target[0] - origin.x, target[1] - origin.z
    travel = math.hypot(dx, dz) - (next_radius - min(24.0, next_radius * 0.20))
    deadline = current.get('zone_shrink_at', current.get('zone_stage_ends_at', now))
    if urgent or (travel > 0 and travel / ZONE_RUN_SPEED * 1.35 + 50.0 >= deadline - now):
        return math.atan2(dx, dz)
    return None


def damage_after_armor(base_damage, multiplier, armor):
    damage = max(0, int(round(base_damage * multiplier)))
    ratio, duration, protects = armor
    ratio = float(ratio)
    if ratio > 1:
        ratio /= 10000.0
    if duration <= 0:
        ratio = 0
    return int(round(damage * (1 - max(0, min(1, ratio)))))


def lerp_angle(start, target, t):
    delta = (target - start + math.pi) % (2.0 * math.pi) - math.pi
    return start + delta * t


def play_bot_action(robot, kind):
    """Safely trigger a native tactical or ambient action on an AvatarRobot."""
    try:
        if kind == 'move_jump':
            fn = getattr(robot, 'playMoveJumpStartAction', None) or getattr(robot, 'playNoMoveJumpAction', None)
            if callable(fn):
                fn()
                return True
        elif kind == 'jump':
            fn = getattr(robot, 'playNoMoveJumpAction', None)
            if callable(fn):
                fn()
                return True
        elif kind == 'pick':
            fn = getattr(robot, 'playPickAction', None)
            if callable(fn):
                fn()
                return True
        elif kind in ('crouch', 'stand'):
            fn = getattr(robot, 'playTranToCrouchAction' if kind == 'crouch' else 'playTranToIdleAction', None)
            if callable(fn):
                fn(getattr(robot, 'moveState', None), None)
                return True
            fashion = getattr(robot, 'fashion', None)
            getter = getattr(fashion, 'getTransToCrouchAction' if kind == 'crouch' else 'getTransToIdleAction', None)
            play = getattr(fashion, 'playSingleAction', None)
            if callable(getter) and callable(play):
                act = getter(getattr(robot, 'moveState', None))
                if act:
                    play(act)
                    return True
    except Exception:
        pass
    return False


def install(player, state, log):
    module = next((module for name, module in sys.modules.items()
                   if name.lower().endswith('avatarrobot')), None)
    guns = next((module for name, module in sys.modules.items()
                 if name.lower().endswith('weapon.weapongun')), None)
    if module is None or guns is None:
        requested_generation = getattr(gameglobal, '_hypOfflineGeneration', None)
        if 'ai_wait_since' not in state:
            state['ai_wait_since'] = time.time()
            log('Local AI waiting for native entity and weapon modules')
        if time.time() - state['ai_wait_since'] < 30:
            def retry_install():
                if getattr(gameglobal, '_hypOfflineGeneration', None) == requested_generation:
                    install(player, state, log)
            BigWorld.callback(0.5, retry_install)
        else:
            log('Local AI installation timed out waiting for original client modules')
        return
    state.pop('ai_wait_since', None)
    robot_cls, gun_cls = module.AvatarRobot, guns.RobotNormalGun
    native = player.clientEquipsAndInv.loadAmmo.im_func.func_globals
    constants = native['combatconst']
    state['ai_generation'] = state.get('ai_generation', 0) + 1
    generation = state['ai_generation']
    state.setdefault('ai_enabled', False)
    state.setdefault('local_enemy_count', 2)
    state.setdefault('battle_checkpoint', tuple(player.position))
    state.setdefault('battle_alive_code', player.lifeCode)
    state.setdefault('battle_kills', 0)
    state.setdefault('battle_deaths', 0)
    ground_heights = {cell: min(record['position'][1] for _, record in rows)
                      for cell, rows in state.get('loot_spatial_grid', {}).items() if rows}
    target_scope = {}
    execfile('I:/hyxd/hyp/_local_server/offline_targets.py', target_scope)
    spawn_target = target_scope['install']
    state['spawn_local_target'] = spawn_target

    def local(robot):
        return gameglobal.isOffline and robot.id in state.get('local_targets', {})

    def entry(robot):
        return state.get('local_targets', {}).get(robot.id, {})

    def current_robot_position(robot, info):
        matrix = info.get('motion_matrix')
        position = getattr(matrix, 'translation', None)
        owner = BigWorld.player()
        distant = owner is not None and ((robot.position.x-owner.position.x)**2
                                         + (robot.position.z-owner.position.z)**2 > 260**2)
        if info.get('ai_ready') and position is not None and distant:
            # Distant entities stop ticking their filters when culled. Their
            # movement matrix still carries the authoritative simulation pose.
            return Math.Vector3(*tuple(position))
        return robot.position

    state['get_local_robot_position'] = current_robot_position

    original_dead_ragdoll = getattr(robot_cls, '_hypOriginalDeadRagdoll', robot_cls.setDeadRagdoll)
    robot_cls._hypOriginalDeadRagdoll = original_dead_ragdoll

    def dead_ragdoll(robot):
        # clientLife already plays the native death animation.
        if not (local(robot) and entry(robot).get('defeated')):
            return original_dead_ragdoll(robot)

    robot_cls.setDeadRagdoll = dead_ragdoll
    original_corpse_hit = getattr(robot_cls, '_hypOriginalCorpseHit', robot_cls.ragdollHited)
    robot_cls._hypOriginalCorpseHit = original_corpse_hit

    def corpse_hit(robot, end_point, item_id):
        if not (local(robot) and entry(robot).get('defeated')):
            return original_corpse_hit(robot, end_point, item_id)

    robot_cls.ragdollHited = corpse_hit

    original_hurt = getattr(robot_cls, '_hypOriginalLocalHitReaction', robot_cls.playHittedAction)
    robot_cls._hypOriginalLocalHitReaction = original_hurt

    def play_hit_reaction(robot, *args, **kwargs):
        if local(robot):
            info = entry(robot)
            now = time.time()
            if robot.hp <= 0 or now < info.get('hit_reaction_until', 0):
                return
            # Native ray hits can arrive several times per frame. Let one
            # additive play through without having movement or aim restart it.
            info['hit_reaction_until'] = now + 0.45
            robot.fireTarget = 0
        return original_hurt(robot, *args, **kwargs)

    robot_cls.playHittedAction = play_hit_reaction

    for name in ('bulletCnt', 'bulletMaxCnt', 'bulletInBag'):
        original = getattr(gun_cls, '_hypLocalOriginal_' + name, getattr(gun_cls, name))
        setattr(gun_cls, '_hypLocalOriginal_' + name, original)

        def ammo(weapon, name=name, original=original):
            if not local(weapon.owner):
                return original.fget(weapon)
            data = weapon.getItemData()
            capacity = int(data.get('defaultCapacity', 30))
            if name == 'bulletMaxCnt':
                return capacity
            if name == 'bulletInBag':
                return capacity * 5
            return entry(weapon.owner).setdefault('ammo', capacity)

        setattr(gun_cls, name, property(ammo))

    clientcom = robot_cls.fireBullet.im_func.func_globals['clientcom']
    original_enabled = getattr(clientcom, '_hypOriginalRobotEnabled', clientcom.enableRobot)
    clientcom._hypOriginalRobotEnabled = original_enabled

    def robot_enabled():
        if gameglobal.isOffline:
            return bool(state.get('ai_enabled'))
        return original_enabled()

    clientcom.enableRobot = robot_enabled
    original_suggest = getattr(robot_cls, '_hypOriginalSuggestFace', robot_cls.suggestFaceDir)
    robot_cls._hypOriginalSuggestFace = original_suggest

    def suggest_face(robot, direction):
        if not local(robot):
            return original_suggest(robot, direction)
        info = entry(robot)
        if info.get('defeated'):
            return
        transform = info.get('motion_matrix')
        if (transform is not None and not (info.get('zone_running') or info.get('searching'))
                and time.time() >= info.get('hit_reaction_until', 0)):
            if time.time() < info.get('lerp_end', 0):
                info['lerp_yaw_from'] = info.get('cur_yaw', direction[1])
                info['lerp_yaw'] = direction[1]
            else:
                info['cur_yaw'] = direction[1]
                transform.setRotateY(direction[1])
                position = tuple(robot.position)
                transform.translation = Math.Vector3(*position)

    robot_cls.suggestFaceDir = suggest_face
    original_begin = getattr(robot_cls, '_hypOriginalBeginLocalFire', robot_cls.broadCastBeginAttackWithRayWeapon)
    robot_cls._hypOriginalBeginLocalFire = original_begin

    def begin_fire(robot, timestamp, start, rays, slot):
        if not local(robot):
            return original_begin(robot, timestamp, start, rays, slot)
        info = entry(robot)
        if info.get('defeated'):
            return
        gun = robot.getActivedWeapon()
        info['ammo'] = max(0, gun.bulletCnt - 1)
        info['shots'] = info.get('shots', 0) + 1
        if info['shots'] % 10 == 1:
            log('Local AI native shot id=%r count=%r ammo=%r' % (robot.id, info['shots'], info['ammo']))

    robot_cls.broadCastBeginAttackWithRayWeapon = begin_fire
    avatar_cls = type(player)
    original_awareness = getattr(avatar_cls, '_hypOriginalRobotShotAwareness', avatar_cls.broadcastfirebulletToRobot)
    original_awareness = getattr(original_awareness, 'im_func', original_awareness)
    avatar_cls._hypOriginalRobotShotAwareness = original_awareness

    def shot_awareness(owner, start, direction, timestamp):
        if not gameglobal.isOffline:
            return original_awareness(owner, start, direction, timestamp)
        position = owner.position
        state['ai_gunshot'] = (position.x, position.z, time.time(), 320.0)

    avatar_cls.broadcastfirebulletToRobot = shot_awareness

    def respawn(relocate=True, position=None):
        current_round = state.get('local_round')
        owner = BigWorld.player()
        if owner is None or not owner.inWorld:
            return False
        phase = current_round.get('phase') if current_round else None
        if phase == 'deploying' or (phase == 'active' and
                (position is None or (owner.hp > 0 and not owner.isDead()))):
            return False
        if owner.isOnVehicle():
            native_commands = owner.reloadAmmoActionEnd.im_func.func_globals['serverCmd']
            native_commands.vApplyLeave(None)
            state['player_respawn_at'] = time.time() + 0.5
            return True
        if owner.isOnPlane() or owner.inParachuting():
            return False
        old_life = owner.lifeCode
        owner.lifeCode = state['battle_alive_code']
        owner.hp = owner.maxHp
        owner.set_lifeCode(old_life)
        owner.set_hp(0)
        owner.tryChangeToNormalMove()
        owner.ap.resetControl()
        destination = position if position is not None else state['battle_checkpoint'] if relocate else None
        if destination is not None:
            owner.physics.teleport(Math.Vector3(*destination))
        preferred = state.get('battle_holding', 0)
        if not preferred or preferred not in owner.equipWeapons:
            preferred = next((slot for slot, weapon in owner.equipWeapons.items()
                if weapon is not None and getattr(weapon, 'isGun', False)
                and owner.clientEquipsAndInv.getItemInEquipment(slot, constants.EQUIPMENT_SUBSLOT_BODY) is not None), 0)
        if preferred:
            owner.switchHoldingEquip(preferred, True, True)
        # Respawn replaces native state; re-establish single-owned chip state
        # only after the new body/equipment is active.
        apply_core = state.get('apply_local_chip_loadout')
        if callable(apply_core):
            apply_core(owner)
        apply_local = state.get('chip_apply_local')
        if callable(apply_local):
            apply_local(owner)
        clear_transient = state.get('chip_clear_transient')
        if callable(clear_transient):
            clear_transient()
        gameglobal.rds.ui.pressKeyF.show()
        state.pop('player_respawn_at', None)
        state['player_protected_until'] = time.time() + 5
        for info in state.get('local_targets', {}).values():
            info['next_fire'] = time.time() + 5
        log('Local player respawned hp=%r life=%r position=%r' % (
            owner.hp, owner.lifeCode, destination if destination is not None else tuple(owner.position)))
        def check_control():
            gun = owner.getActivedWeapon()
            log('Local respawn control weapon=%r canFire=%r action=%r equipState=%r' % (
                type(gun).__name__ if gun is not None else None,
                gun.canPrimaryAttack() if gun is not None else None,
                owner.fashion.getDoingActionType(), type(owner.equipState).__name__))
        BigWorld.callback(1, check_control)
        return True

    state['respawn_local_player'] = respawn
    original_hit = getattr(robot_cls, '_hypOriginalLocalBulletHit', robot_cls.broadCastAttackWithRayWeapon_robot)
    robot_cls._hypOriginalLocalBulletHit = original_hit

    def hit(robot, start, end, direction, hit_id, node, shape, timestamp, distributed):
        if not local(robot):
            return original_hit(robot, start, end, direction, hit_id, node, shape, timestamp, distributed)
        if entry(robot).get('defeated'):
            return False
        owner = BigWorld.player()
        if owner is not None and hit_id != owner.id:
            return hit_other_robot(robot, hit_id, node)
        if not state.get('ai_enabled') or owner is None or hit_id != owner.id or owner.hp <= 0:
            return False
        if time.time() < state.get('player_protected_until', 0) or owner.inParachuting() or owner.isOnPlane():
            return False
        gun = robot.getActivedWeapon()
        if gun is None:
            return False
        data = gun.getItemData()
        hit_globals = original_hit.im_func.func_globals
        raw_part = hit_globals['gametypes'].RIGIDBODY_NODE_NAME_DICT.get(node)
        if raw_part is None:
            log('Local AI hit unknown body node=%r' % node)
            return False
        utils = hit_globals['utils']
        part = utils.getHitId(utils.setHitId(raw_part, True))
        inv = owner.clientEquipsAndInv
        armor_slot = constants.EQUIPMENT_SLOT_ID_HEAD if part in (1, 2) else constants.EQUIPMENT_SLOT_ID_VEST
        armor = inv.getHeadDamageReduce() if part in (1, 2) else inv.getBodyDamageReduce()
        if part not in armor[2]:
            armor = (0, 0, ())
        multiplier = data.get('partDamage', {}).get(part, 1)
        damage = damage_after_armor(data.get('hitDamage', 0), multiplier, armor)
        incoming = state.get('chip_incoming_damage')
        if callable(incoming):
            damage = int(round(incoming(damage, {'kind': 'bullet',
                                                 'attacker': robot.id, 'part': part})))
        old_hp = owner.hp
        owner.hp = max(0, old_hp - damage)
        if armor[1] > 0:
            inv.reduceEquipDuration(armor_slot, damage, False)
            owner.updateEquipmentsAndInvData([], inv.checkSum)
        owner.set_hp(old_hp)
        owner.playBeHittedEffect(node, robot.id)
        state['last_player_damage'] = time.time()
        log('Local AI bullet hit attacker=%r part=%r damage=%r hp=%r->%r' % (
            robot.id, part, damage, old_hp, owner.hp))
        if owner.hp == 0:
            down_allowed = state.get('chip_can_enter_downed')
            down_state = state.get('chip_down_state')
            if callable(down_allowed) and callable(down_state) and down_allowed():
                down = down_state(8.0, max(1.0, damage))
                if down.get('can_shoot') or down.get('can_reload'):
                    owner.hp = 1
                    owner.set_hp(0)
                    state['player_downed'] = down
                    state['player_downed_until'] = time.time() + down['duration']
                    log('Local player downed attacker=%r duration=%r shoot=%r reload=%r' % (
                        robot.id, down['duration'], down['can_shoot'], down['can_reload']))
                    return True
            state['battle_holding'] = owner.holdingEquipment
            old_life = owner.lifeCode
            owner.lifeCode = constants.LIFECODE_DEAD
            owner.set_lifeCode(old_life)
            state['battle_deaths'] += 1
            show_elimination = state.get('show_local_elimination')
            if show_elimination is not None:
                show_elimination(robot, owner, gun.id, part in (1, 2))
            current_round = state.get('local_round')
            if current_round and current_round.get('phase') in ('deploying', 'active'):
                state['on_local_player_defeated']('bullet')
            else:
                state['player_respawn_at'] = time.time() + 8
            log('Local player defeated deaths=%r nativeDead=%r' % (state['battle_deaths'], owner.isDead()))
        return True

    robot_cls.broadCastAttackWithRayWeapon_robot = hit

    def hit_other_robot(robot, hit_id, node):
        current = state.get('local_round')
        victim = BigWorld.entities.get(hit_id)
        source, target = entry(robot), state.get('local_targets', {}).get(hit_id)
        if (not state.get('ai_enabled') or not current or current.get('phase') != 'active'
                or robot.id == hit_id or robot.hp <= 0 or victim is None or not victim.inWorld
                or victim.hp <= 0 or not target or target.get('defeated')
                or source.get('round_id') != current['id'] or target.get('round_id') != current['id']):
            return False
        weapon = robot.getActivedWeapon()
        if weapon is None:
            return False
        native_hit = original_hit.im_func.func_globals
        raw_part = native_hit['gametypes'].RIGIDBODY_NODE_NAME_DICT.get(node)
        if raw_part is None:
            return False
        utils = native_hit['utils']
        part = utils.getHitId(utils.setHitId(raw_part, True))
        inv = getattr(victim, 'clientEquipsAndInv', None)
        armor = (0, 0, ())
        slot = constants.EQUIPMENT_SLOT_ID_HEAD if part in (1, 2) else constants.EQUIPMENT_SLOT_ID_VEST
        if inv is not None:
            armor = inv.getHeadDamageReduce() if part in (1, 2) else inv.getBodyDamageReduce()
            if part not in armor[2]:
                armor = (0, 0, ())
        data = weapon.getItemData()
        damage = damage_after_armor(data.get('hitDamage', 0), data.get('partDamage', {}).get(part, 1), armor)
        old_hp = victim.hp
        victim.hp = max(0, old_hp - damage)
        if armor[1] > 0:
            inv.reduceEquipDuration(slot, damage, False)
        victim.set_hp(old_hp)
        target['rival_id'] = robot.id
        target['rival_until'] = time.time() + 4.0
        if victim.hp == 0:
            state['defeat_local_enemy'](hit_id, False, weapon_id=weapon.id,
                                        headshot=part in (1, 2), attacker=robot)
        return True

    def prepare(robot, info):
        if not info.get('ready') or robot.hp <= 0 or info.get('ai_ready'):
            return
        robot.switchHoldingEquip(1, False, True)
        robot.fireTarget = player.id
        robot.isBindedHere = True
        am = getattr(robot, 'am', None)
        if am is not None:
            am.matchActualMovement = True
            if hasattr(am, 'applyMoveSmooth'):
                am.applyMoveSmooth = True
            if hasattr(am, 'applyRunRoll'):
                am.applyRunRoll = True
        filt = getattr(robot, 'filter', None)
        if filt is not None and hasattr(filt, 'enableDirSmooth'):
            filt.enableDirSmooth = True
            filt.dirSmoothPeriod = 0.3
        transform = Math.Matrix()
        transform.setRotateY(robot.yaw)
        transform.translation = robot.position
        robot.filter.followTarget = transform
        info['motion_matrix'] = transform
        info['cur_yaw'] = float(getattr(robot, 'yaw', 0.0))
        info['ai_ready'] = True
        info['last_tick'] = time.time()
        info['next_fire'] = time.time() + 3
        info['next_move'] = time.time() + 1
        log('Local AI native controller ready id=%r gun=%r hp=%r' % (
            robot.id, robot.getActivedWeapon().id, robot.hp))

    def ensure_motion_stepper():
        if state.get('ai_motion_generation') == generation:
            return
        state['ai_motion_generation'] = generation

        def step_motion():
            if state.get('ai_generation') != generation:
                state.pop('ai_motion_generation', None)
                return
            if state.get('lobby_active'):
                state.pop('ai_motion_generation', None)
                return
            now_frame = time.time()
            any_active = False
            targets = state.get('local_targets', {})
            for eid, info in targets.items():
                lerp_end = info.get('lerp_end', 0.0)
                if not lerp_end:
                    continue
                matrix = info.get('motion_matrix')
                robot = BigWorld.entities.get(eid)
                if matrix is None or robot is None or not robot.inWorld or robot.hp <= 0:
                    info['lerp_end'] = 0.0
                    continue
                lerp_start = info['lerp_start']
                span = max(0.001, lerp_end - lerp_start)
                t = (now_frame - lerp_start) / span
                fx, fy, fz = info['lerp_from']
                tx, ty, tz = info['lerp_to']
                yaw_to = info.get('lerp_yaw', info.get('cur_yaw', 0.0))
                yaw_from = info.get('lerp_yaw_from', yaw_to)
                if t >= 1.0:
                    info['cur_yaw'] = yaw_to
                    matrix.setRotateY(yaw_to)
                    matrix.translation = Math.Vector3(tx, ty, tz)
                    info['lerp_end'] = 0.0
                else:
                    if t < 0.0:
                        t = 0.0
                    cur_yaw = lerp_angle(yaw_from, yaw_to, min(1.0, t * 1.5))
                    info['cur_yaw'] = cur_yaw
                    matrix.setRotateY(cur_yaw)
                    matrix.translation = Math.Vector3(
                        fx + (tx - fx) * t, fy + (ty - fy) * t, fz + (tz - fz) * t)
                    any_active = True
            if any_active:
                BigWorld.callback(0.0, step_motion)
            else:
                state.pop('ai_motion_generation', None)

        BigWorld.callback(0.0, step_motion)

    def move_robot(robot, info, origin, heading, step, distant, space_id, crowd, now,
                   face_yaw=None, duration=0.17):
        side = 1 if robot.id % 2 else -1
        offsets = (0, side * 0.75, side * 1.3) if distant else (0, side * 0.75, -side * 0.75,
                                                              side * 1.3, -side * 1.3)
        steering = info.get('steering_offset', 0)
        steering_until = info.get('steering_until', 0)
        if steering and now < steering_until:
            offsets = (steering,) + tuple(offset for offset in offsets if offset != steering)
        clearance = max(0.45, step * 0.65)
        for offset in offsets:
            yaw = heading + offset
            x, z = origin.x + math.sin(yaw) * step, origin.z + math.cos(yaw) * step
            if crowded_step(crowd, robot.id, origin, x, z):
                continue
            wall = BigWorld.collide(space_id, (origin.x, origin.y + 0.6, origin.z), (x, origin.y + 0.6, z))
            if wall is not None:
                continue
            reach = 24 if distant and info.get('zone_estimated_ground') else clearance
            ground = BigWorld.collide(space_id, (x, origin.y + reach, z), (x, origin.y - reach - 0.2, z))
            if ground is not None:
                y = ground[0].y
            elif distant:
                # Terrain collision can be unloaded well beyond the player.
                # Advance on the map's recorded ground heights until it streams in.
                cell = (int(math.floor(x / 128)), int(math.floor(z / 128)))
                height = ground_heights.get(cell, origin.y)
                y = origin.y + max(-clearance, min(clearance, height - origin.y))
            else:
                continue
            info['zone_estimated_ground'] = ground is None
            matrix = info['motion_matrix']
            target_yaw = yaw if face_yaw is None else face_yaw
            dest = (x, y + (0.02 if ground is not None else 0), z)
            if distant:
                info['lerp_end'] = 0.0
                info['cur_yaw'] = target_yaw
                matrix.setRotateY(target_yaw)
                matrix.translation = Math.Vector3(*dest)
            else:
                am = getattr(robot, 'am', None)
                if am is not None:
                    if not getattr(am, 'matchActualMovement', True):
                        am.matchActualMovement = True
                    if hasattr(am, 'applyMoveSmooth') and not am.applyMoveSmooth:
                        am.applyMoveSmooth = True
                    if hasattr(am, 'applyRunRoll') and not am.applyRunRoll:
                        am.applyRunRoll = True
                start_pos = (origin.x, origin.y, origin.z)
                cur_tr = getattr(matrix, 'translation', None)
                if cur_tr is not None and info.get('lerp_end', 0.0) > 0.0:
                    try:
                        cx, cy, cz = float(cur_tr[0]), float(cur_tr[1]), float(cur_tr[2])
                        if (cx - origin.x) ** 2 + (cz - origin.z) ** 2 <= 4.0:
                            start_pos = (cx, cy, cz)
                    except (TypeError, ValueError, IndexError):
                        pass
                info['lerp_from'] = start_pos
                info['lerp_to'] = dest
                info['lerp_start'] = now
                info['lerp_end'] = now + max(0.14, duration)
                info['lerp_yaw_from'] = info.get('cur_yaw', target_yaw)
                info['lerp_yaw'] = target_yaw
                ensure_motion_stepper()
            if offset != steering or now >= steering_until:
                info.update(steering_offset=offset, steering_until=now + 0.6)
            return

    def run_zone_step(robot, info, origin, heading, now, distant, space_id, crowd):
        interval = 0.45 if distant else 0.15
        elapsed = max(0.0, min(1.2, now - info.get('last_zone_step', now - interval)))
        info.update(last_zone_step=now, next_zone_step=now + interval)
        move_robot(robot, info, origin, heading, ZONE_RUN_SPEED * elapsed, distant, space_id, crowd, now,
                   duration=interval + 0.02)

    def fire_at(robot, info, opponent, now, elapsed, distance):
        robot.fireTarget = opponent.id
        if now < info.get('next_fire', 0):
            return
        gun = robot.getActivedWeapon()
        if gun is None:
            return
        if gun.bulletCnt == 0:
            if not info.get('reload_until'):
                info['reload_until'] = now + 2.5
                robot.playReloadStartAction()
            elif now >= info['reload_until']:
                info['ammo'] = gun.bulletMaxCnt
                info.pop('reload_until', None)
                robot.playReloadEndAction()
                log('Local AI reloaded id=%r ammo=%r' % (robot.id, info['ammo']))
            return
        robot.onClientAIFireTimerRobot(opponent, max(elapsed, 0.1))
        info['next_fire'] = now + (0.65 if distance < 35.0 else 0.95 if distance < 65.0 else 1.35)

    def fight_other_robots(live, owner, now, current, player_active):
        fighters = set()
        if not state.get('ai_enabled') or not current or current.get('phase') != 'active':
            return fighters
        cells = {}
        for robot, info, origin in live:
            if info.get('ready') and info.get('round_id') == current['id'] and not info.get('defeated'):
                cell = (int(math.floor(origin.x / COMBAT_FIRE_RANGE)), int(math.floor(origin.z / COMBAT_FIRE_RANGE)))
                cells.setdefault(cell, []).append((robot, info, origin))
        # Rotate the bounded set of vision checks, including while the player drives.
        offset = state.get('bot_combat_cursor', 0)
        ordered = live[offset:] + live[:offset]
        state['bot_combat_cursor'] = (offset + BOT_COMBAT_STEPS_PER_TICK) % max(1, len(live))
        checked = 0
        for robot, info, origin in ordered:
            if info.get('round_id') != current['id'] or not info.get('ready') or robot.hp <= 0:
                continue
            rival = BigWorld.entities.get(info.get('rival_id', 0))
            if now >= info.get('rival_until', 0):
                rival = None
            if (checked < BOT_COMBAT_STEPS_PER_TICK and now >= info.get('rival_scan_at', 0)
                    and (origin.x-owner.position.x)**2 + (origin.z-owner.position.z)**2 <= 300**2):
                checked += 1
                info['rival_scan_at'] = now + 0.6
                cx, cz = int(math.floor(origin.x / COMBAT_FIRE_RANGE)), int(math.floor(origin.z / COMBAT_FIRE_RANGE))
                candidates = [(other, pos) for dx in (-1, 0, 1) for dz in (-1, 0, 1)
                              for other, _, pos in cells.get((cx+dx, cz+dz), ())
                              if other.id != robot.id and other.hp > 0]
                candidates.sort(key=lambda row: (row[1].x-origin.x)**2 + (row[1].z-origin.z)**2)
                rival = None
                for other, pos in candidates[:4]:
                    distance_sq = (pos.x-origin.x)**2 + (pos.z-origin.z)**2
                    if distance_sq > COMBAT_FIRE_RANGE**2 or abs(pos.y-origin.y) > 20:
                        continue
                    if (player_active and owner.hp > 0
                            and (owner.position.x-origin.x)**2 + (owner.position.z-origin.z)**2 < distance_sq
                            and BigWorld.collide(owner.spaceID, (origin.x,origin.y+1.4,origin.z),
                                                 (owner.position.x,owner.position.y+1.2,owner.position.z)) is None):
                        break
                    if BigWorld.collide(owner.spaceID, (origin.x,origin.y+1.4,origin.z), (pos.x,pos.y+1.2,pos.z)) is None:
                        rival = other
                        info.update(rival_id=other.id, rival_until=now + 1.0)
                        break
            if (rival is None or rival.hp <= 0 or not rival.inWorld
                    or entry(rival).get('round_id') != current['id'] or entry(rival).get('defeated')):
                info.pop('rival_id', None)
                continue
            pos = rival.position
            distance = math.hypot(pos.x-origin.x, pos.z-origin.z)
            if distance > COMBAT_FIRE_RANGE or now < info.get('hit_reaction_until', 0) or now < info.get('heal_until', 0):
                continue
            prepare(robot, info)
            if not info.get('ai_ready'):
                continue
            fighters.add(robot.id)
            if zone_run_heading(origin, current, now) is None:
                info['searching'] = False
                info['lerp_end'] = 0.0
                heading = math.atan2(pos.x-origin.x, pos.z-origin.z)
                info['motion_matrix'].setRotateY(heading)
                info['motion_matrix'].translation = Math.Vector3(origin.x, origin.y, origin.z)
            # Confirm cover on every shot so a cached opponent cannot be hit through walls.
            if now >= info.get('next_fire', 0):
                if BigWorld.collide(owner.spaceID, (origin.x,origin.y+1.4,origin.z), (pos.x,pos.y+1.2,pos.z)) is not None:
                    info.pop('rival_id', None)
                    robot.fireTarget = 0
                    continue
            fire_at(robot, info, rival, now, 0.15, distance)
        return fighters

    def observe_footsteps(position, now):
        previous = state.get('ai_footstep_sample')
        if previous is not None:
            x, z, sampled_at = previous
            elapsed = now - sampled_at
            if elapsed < 0.4:
                return
            speed = math.hypot(position.x - x, position.z - z) / elapsed
            if 2.0 <= speed <= 12.0 and elapsed < 1.5:
                # Emitter side: quiet-step chips shrink (or silence) the noise
                # clue that local robots can follow.
                noise = state.get('chip_footstep_noise')
                try:
                    loudness = float(noise(1.0)) if callable(noise) else 1.0
                except (TypeError, ValueError):
                    loudness = 1.0
                if loudness > 0:
                    state['ai_footsteps'] = (position.x, position.z, now,
                                             (35.0 + 5.0 * speed) * loudness)
                else:
                    state.pop('ai_footsteps', None)
        state['ai_footstep_sample'] = (position.x, position.z, now)

    def observe_enemy_footsteps(robot, info, origin, listener, now):
        """Listener side: actual enemy displacement feeds chip hearing."""
        hear = state.get('chip_hear_footstep')
        if not callable(hear):
            return
        previous = info.get('chip_footstep_from')
        info['chip_footstep_from'] = (origin.x, origin.z, now)
        # A newly seen robot only seeds the baseline; a stationary spawn must
        # never look like a footstep event.
        if previous is None:
            return
        elapsed = now - previous[2]
        if elapsed <= 0:
            return
        if math.hypot(origin.x - previous[0], origin.z - previous[1]) < 0.5:
            return
        point = tuple(origin)
        distance = math.hypot(listener.x - origin.x, listener.z - origin.z)
        try:
            heard = bool(hear(robot.id, distance, 1.0, point))
        except Exception:
            return
        if heard:
            info['chip_heard_at'] = now
        # Sound-source UI is owned by the native soundDetection consumer;
        # never write player.markPos here (it holds the waypoint marker).

    def search_target(info, origin, target, visible, noises, now, hunting=False):
        if visible:
            info['search_clue'] = (target.x, target.z, now)
            return (target.x, target.z), 14.0
        clue = info.get('search_clue')
        for x, z, stamp, reach in noises:
            if ((clue is None or stamp > clue[2])
                    and (x - origin.x) ** 2 + (z - origin.z) ** 2 <= reach ** 2):
                clue = info['search_clue'] = (x, z, stamp)
        if clue is not None and now - clue[2] >= 25:
            info.pop('search_clue', None)
            clue = None
        if clue is not None:
            if (clue[0] - origin.x) ** 2 + (clue[1] - origin.z) ** 2 > 3 ** 2:
                return (clue[0], clue[1]), 3.0
        if hunting:
            if now >= info.get('hunt_refresh_at', 0):
                flank = info.setdefault('hunt_flank', random.uniform(-math.pi, math.pi))
                flank += random.uniform(-0.45, 0.45)
                info['hunt_flank'] = flank
                spread = random.uniform(14.0, 38.0)
                info['hunt_point'] = (target.x + math.sin(flank) * spread,
                                      target.z + math.cos(flank) * spread)
                info['hunt_refresh_at'] = now + random.uniform(5.0, 9.0)
            return info['hunt_point'], 6.0
        if now >= info.get('patrol_until', 0):
            heading = random.uniform(-math.pi, math.pi)
            info['patrol_point'] = (origin.x + math.sin(heading) * 32, origin.z + math.cos(heading) * 32)
            info['patrol_until'] = now + random.uniform(6, 12)
        return info['patrol_point'], 3.0

    def update():
        if state.get('ai_generation') != generation:
            return
        if state.get('lobby_active'):
            BigWorld.callback(0.5, update)
            return
        try:
            owner = BigWorld.player()
            now = time.time()
            if owner is None or not owner.inWorld:
                BigWorld.callback(1, update)
                return
            respawn_at = state.get('player_respawn_at')
            if respawn_at is not None and now >= respawn_at:
                respawn()
            current_round = state.get('local_round')
            round_active = current_round is None or current_round.get('phase') == 'active'
            active = (state.get('ai_enabled') and round_active and owner.hp > 0
                and not owner.isDead() and not owner.inParachuting()
                and not owner.isOnPlane() and not owner.isOnVehicle())
            targets = state.get('local_targets', {})
            position = owner.position
            field_search = active and current_round is not None
            if field_search:
                observe_footsteps(position, now)
            noises = tuple(noise for noise in (state.get('ai_gunshot'), state.get('ai_footsteps'))
                           if noise is not None and 0 <= now - noise[2] < 4) if field_search else ()
            distance_limit_squared = (260 if field_search else 65) ** 2
            zone_active = (state.get('ai_enabled') and current_round
                and current_round['phase'] in ('deploying', 'active') and current_round.get('center') is not None)
            entries = list(targets.items())
            zone_steps_left = ZONE_STEPS_PER_TICK
            search_steps_left = SEARCH_STEPS_PER_TICK
            if (zone_active or field_search) and entries:
                offset = state.get('zone_run_cursor', 0) % len(entries)
                entries = entries[offset:] + entries[:offset]
                state['zone_run_cursor'] = offset + ZONE_STEPS_PER_TICK
            live, crowd = [], {}
            for entity_id, info in entries:
                robot = BigWorld.entities.get(entity_id)
                if robot is None or not robot.inWorld or robot.hp <= 0:
                    continue
                origin = current_robot_position(robot, info)
                if (info.get('motion_matrix') is not None and info.get('spawn') is not None
                        and max(abs(origin.x), abs(origin.y), abs(origin.z)) < 0.01):
                    # Recover actors sent to the world origin by older rotation updates.
                    info['lerp_end'] = 0.0
                    info['motion_matrix'].translation = Math.Vector3(*info['spawn'])
                    continue
                live.append((robot, info, origin))
                observe_enemy_footsteps(robot, info, origin, position, now)
                if field_search or zone_active:
                    crowd.setdefault(crowd_cell(origin.x, origin.z), []).append((entity_id, origin))
            hunter_ids = set()
            if field_search and live:
                ready_by_dist = sorted(
                    (((position.x - origin.x) ** 2 + (position.z - origin.z) ** 2), robot.id)
                    for robot, info, origin in live if info.get('ready'))
                for _, hid in ready_by_dist[:HUNTER_SQUAD_SIZE]:
                    hunter_ids.add(hid)
            fighters = fight_other_robots(live, owner, now, current_round, active)
            for robot, info, origin in live:
                if robot.hp <= 0 or info.get('defeated'):
                    continue
                delta = position - origin
                distance_squared = delta.x**2 + delta.z**2
                escape = zone_run_heading(origin, current_round, now) if (
                    zone_active and info.get('round_id') == current_round['id']) else None
                if escape is not None:
                    info['zone_running'] = True
                    if robot.id not in fighters:
                        robot.fireTarget = 0
                    if info.pop('crouching', False):
                        play_bot_action(robot, 'stand')
                    if (zone_steps_left and info.get('ready') and now >= info.get('next_zone_step', 0)
                            and now >= info.get('hit_reaction_until', 0)):
                        zone_steps_left -= 1
                        prepare(robot, info)
                        if robot.id not in fighters:
                            robot.fireTarget = 0
                        if info.get('ai_ready'):
                            run_zone_step(robot, info, origin, escape, now, distance_squared > 260 ** 2,
                                          owner.spaceID, crowd)
                            if distance_squared <= 140 ** 2 and now >= info.get('next_tactical_action', 0):
                                info['next_tactical_action'] = now + random.uniform(4.5, 9.0)
                                if random.random() < 0.35:
                                    play_bot_action(robot, 'move_jump')
                    continue
                if info.pop('zone_running', False):
                    info.pop('last_zone_step', None)
                    info.pop('next_zone_step', None)
                if robot.id in fighters:
                    continue
                clue = info.get('search_clue')
                following_clue = field_search and clue is not None and now - clue[2] < 25
                hunting = field_search and robot.id in hunter_ids
                info['hunting'] = hunting
                if not active or (distance_squared > distance_limit_squared and not following_clue and not hunting):
                    if info.get('ai_ready'):
                        robot.fireTarget = 0
                    info.pop('searching', None)
                    continue
                prepare(robot, info)
                if not info.get('ai_ready'):
                    continue
                elapsed = max(0, min(0.35, now - info.get('last_tick', now)))
                info['last_tick'] = now
                if now < info.get('hit_reaction_until', 0):
                    robot.fireTarget = 0
                    continue
                if info.get('heal_until', 0) > now:
                    robot.fireTarget = 0
                    continue
                elif info.pop('heal_until', None):
                    if robot.hp > 0:
                        old_rhp = robot.hp
                        robot.hp = min(getattr(robot, 'maxHp', 10000), old_rhp + 3200)
                        if hasattr(robot, 'set_hp'):
                            robot.set_hp(old_rhp)
                    if info.pop('crouching', False):
                        play_bot_action(robot, 'stand')
                distance = math.sqrt(distance_squared)
                aim_from = (origin.x, origin.y + 1.4, origin.z)
                aim_to = (position.x, position.y + 1.2, position.z)
                if distance > 175:
                    info['visible'] = False
                elif now - info.get('last_vision_check', 0) >= (0.35 if distance < 80 else 0.7):
                    info['visible'] = BigWorld.collide(owner.spaceID, aim_from, aim_to) is None
                    info['last_vision_check'] = now
                visible = info.get('visible', False)
                robot.fireTarget = owner.id if visible and distance <= COMBAT_FIRE_RANGE else 0
                info['searching'] = field_search and not visible
                if (not visible and robot.hp < 4800 and not info.get('healed_once')
                        and distance <= 120):
                    info['healed_once'] = True
                    info['heal_until'] = now + 2.8
                    if not info.get('crouching') and play_bot_action(robot, 'crouch'):
                        info['crouching'] = True
                    continue
                if field_search:
                    waypoint, stop_at = search_target(info, origin, position, visible, noises, now, hunting=hunting)
                elif visible:
                    waypoint, stop_at = (position.x, position.z), 12.0
                else:
                    continue
                dx, dz = waypoint[0] - origin.x, waypoint[1] - origin.z
                remaining = math.hypot(dx, dz)
                heading = math.atan2(dx, dz)
                matrix = info['motion_matrix']
                if now >= info.get('lerp_end', 0.0):
                    info['cur_yaw'] = heading
                    matrix.setRotateY(heading)
                    matrix.translation = Math.Vector3(origin.x, origin.y, origin.z)
                if 'next_tactical_action' not in info:
                    info['next_tactical_action'] = now + random.uniform(2.0, 5.0)
                distant_hunt = hunting and distance > 180.0
                if search_steps_left and remaining > stop_at and now >= info.get('next_move', 0) and elapsed > 0:
                    search_steps_left -= 1
                    if info.pop('crouching', False):
                        play_bot_action(robot, 'stand')
                    if distant_hunt:
                        speed = HUNTER_APPROACH_SPEED
                    elif field_search and (visible or info.get('search_clue') or hunting):
                        speed = 4.6 if distance > 45.0 else 3.8
                    else:
                        speed = 2.0
                    move_heading = heading
                    if visible and 26.0 < distance <= COMBAT_FIRE_RANGE:
                        flank_sign = 1 if (robot.id % 2) else -1
                        move_heading = heading + flank_sign * 0.45
                    step = min(remaining - stop_at, speed * elapsed)
                    move_robot(robot, info, origin, move_heading, step, distant_hunt, owner.spaceID, crowd, now,
                               face_yaw=heading if visible else None)
                    if not distant_hunt and distance <= 120 and now >= info['next_tactical_action']:
                        info['next_tactical_action'] = now + random.uniform(3.5, 7.5)
                        if random.random() < 0.35:
                            play_bot_action(robot, 'move_jump')
                elif visible and distance <= COMBAT_FIRE_RANGE and elapsed > 0 and now >= info.get('next_move', 0):
                    # Combat strafe and tactical actions so close/mid-range bots do not stand frozen.
                    if now >= info.get('strafe_until', 0):
                        info['strafe_dir'] = random.choice((-1, 0, 1))
                        info['strafe_until'] = now + random.uniform(1.2, 2.5)
                    strafe_dir = info.get('strafe_dir', 0)
                    if strafe_dir and search_steps_left and not info.get('crouching'):
                        search_steps_left -= 1
                        strafe_heading = heading + strafe_dir * (math.pi * 0.5)
                        move_robot(robot, info, origin, strafe_heading, 2.5 * elapsed, False, owner.spaceID, crowd, now,
                                   face_yaw=heading, duration=max(0.15, elapsed + 0.02))
                    if now >= info['next_tactical_action'] and not info.get('reload_until'):
                        info['next_tactical_action'] = now + random.uniform(2.5, 5.5)
                        if info.get('crouching'):
                            play_bot_action(robot, 'stand')
                            info['crouching'] = False
                        else:
                            act = random.choice(('crouch', 'jump', 'move_jump', 'none'))
                            if act == 'crouch':
                                if play_bot_action(robot, 'crouch'):
                                    info['crouching'] = True
                            elif act != 'none':
                                play_bot_action(robot, act)
                elif field_search and not visible and distance <= 120 and now >= info['next_tactical_action']:
                    info['next_tactical_action'] = now + random.uniform(4.0, 8.5)
                    patrol_act = random.choice(('pick', 'jump', 'look', 'none'))
                    if patrol_act == 'look':
                        matrix.setRotateY(heading + random.uniform(-1.3, 1.3))
                        matrix.translation = Math.Vector3(origin.x, origin.y, origin.z)
                    elif patrol_act != 'none':
                        play_bot_action(robot, patrol_act)
                if not visible or distance > COMBAT_FIRE_RANGE or now < info.get('next_fire', 0):
                    continue
                fire_at(robot, info, owner, now, elapsed, distance)
            if now - state.get('last_ai_spawn_check', 0) > (0.25 if current_round else 2):
                state['last_ai_spawn_check'] = now
                if current_round and current_round['phase'] in ('deploying', 'active'):
                    spawn_target(owner, state, log)
                elif not current_round and active:
                    spawn_target(owner, state, log)
            if active and now - state.get('last_player_damage', 0) > 15 and now - state.get('checkpoint_updated', 0) > 10:
                if owner.getDistanceFromGround() < 2:
                    state['battle_checkpoint'] = tuple(owner.position)
                    state['checkpoint_updated'] = now
        except Exception:
            if time.time() - state.get('ai_last_error', 0) > 3:
                state['ai_last_error'] = time.time()
                log('Local AI update failed: %s' % traceback.format_exc())
        BigWorld.callback(0.15, update)

    previous_key = player.handleKeyEvent.im_func
    keys = player.setVehiclePhysics.im_func.func_globals['keys']
    pause_key = getattr(keys, 'KEY_F5', None)
    respawn_key = getattr(keys, 'KEY_F6', None)
    def handle_key(owner, is_down, key, mods):
        if gameglobal.isOffline and key in (pause_key, respawn_key):
            if is_down:
                if key == pause_key:
                    state['ai_enabled'] = not state.get('ai_enabled')
                    log('Local AI enabled=%r' % state['ai_enabled'])
                else:
                    if not state.get('local_round'):
                        respawn()
            return True
        return previous_key(owner, is_down, key, mods)
    type(player).handleKeyEvent = handle_key
    BigWorld.callback(0.3, update)
    log('Local active AI ready: F5 toggle combat, F6 recover player')
    if state.pop('battle_selfcheck_requested', False):
        def selfcheck():
            scope = {}
            execfile('I:/hyxd/hyp/_local_server/verify_offline_battle.py', scope)
            scope['run'](state, log)
        BigWorld.callback(2, selfcheck)
