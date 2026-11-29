# -*- coding: utf-8 -*-
"""Original client characters used to exercise local combat and damage."""
import math
import random
import time
import traceback
from collections import deque

import BigWorld
import Math
import game


ROUND_SPAWN_DISTANCE = 100
PRACTICE_SPAWN_DISTANCE = 35
MAX_LOADING_TARGETS = 8
NEARBY_RESERVE = 4
NEARBY_DISTANCE = 85
ROUND_SPAWN_INTERVAL = 1.5
NEARBY_SPAWN_INTERVAL = 12.0
ENCOUNTER_INTERVAL = 35.0
TARGET_HEALTH = 10000


def round_spawn_position(owner, current, grid, targets):
    if 'enemy_spawn_points' not in current:
        rng = random.Random(current['id'])
        cells = [rows for _, rows in sorted(grid.items()) if rows]
        rng.shuffle(cells)
        sample = [rng.sample(rows, min(4, len(rows))) for rows in cells]
        current['enemy_spawn_points'] = deque(
            tuple(rows[index][1]['position']) for index in range(4)
            for rows in sample if index < len(rows))
    points = current['enemy_spawn_points']
    origin = owner.position
    yaw = BigWorld.dcursor().yaw
    facing = (math.sin(yaw), math.cos(yaw))
    center, radius = current.get('center'), current.get('radius')
    for _ in range(min(len(points), 64)):
        x, y, z = points.popleft()
        distance_squared = (x - origin.x) ** 2 + (z - origin.z) ** 2
        if distance_squared < ROUND_SPAWN_DISTANCE ** 2:
            points.append((x, y, z))
            continue
        if center is not None and (x - center[0]) ** 2 + (z - center[1]) ** 2 > radius ** 2:
            continue
        if any((x - entry['spawn'][0]) ** 2 + (z - entry['spawn'][2]) ** 2 < 30 ** 2
               for entry in targets.values() if 'spawn' in entry):
            points.append((x, y, z))
            continue
        front = (x - origin.x) * facing[0] + (z - origin.z) * facing[1]
        if (distance_squared < 180 ** 2 and abs(y - origin.y) < 30
                and front > math.sqrt(distance_squared) * 0.5
                and BigWorld.collide(owner.spaceID, (origin.x, origin.y + 1.3, origin.z),
                                     (x, y + 1.3, z)) is None):
            points.append((x, y, z))
            continue
        return Math.Vector3(x, y + 0.05, z)


def nearby_spawn_position(owner, yaw, targets, minimum):
    origin = owner.position
    fallback = None
    for distance in (minimum + 12, minimum + 20, minimum):
        for index in range(8):
            angle = yaw + math.pi + index * math.pi / 4
            x, z = origin.x + math.sin(angle) * distance, origin.z + math.cos(angle) * distance
            hit = BigWorld.collide(owner.spaceID, (x, origin.y + 2, z),
                                   (x, origin.y - 3, z))
            if hit is None:
                hit = BigWorld.collide(owner.spaceID, (x, origin.y + 12, z),
                                       (x, origin.y - 60, z))
            if hit is None or abs(hit[0].y - origin.y) > 60:
                continue
            position = Math.Vector3(x, hit[0].y + 0.02, z)
            find_water = getattr(BigWorld, 'findWaterFromPoint', None)
            if find_water is not None:
                water = find_water(owner.spaceID, Math.Vector3(x, position.y + 3, z), 4.0)
                if water is not None and water[0] > position.y:
                    continue
            if any(sum((a - b) ** 2 for a, b in zip(position, entity.position)) < 100
                   for entity in (BigWorld.entities.get(entity_id) for entity_id in targets)
                   if entity is not None):
                continue
            cover = BigWorld.collide(owner.spaceID, (origin.x, origin.y + 1.3, origin.z),
                                     (position.x, position.y + 1.3, position.z))
            if cover is not None:
                return position
            if fallback is None and math.cos(angle - yaw) <= 0:
                fallback = position
    return fallback


def nearby_target_count(owner, targets):
    return sum(robot.hp > 0 and (robot.position.x - owner.position.x) ** 2
               + (robot.position.z - owner.position.z) ** 2 < 150 ** 2
               for robot in (BigWorld.entities.get(eid) for eid in targets)
               if robot is not None)


def reserve_in_running_round(owner, current, targets):
    """Recover the landing squad when an older round has already filled the map."""
    current['nearby_spawned'] = 0
    nearby = nearby_target_count(owner, targets)
    slots = min(NEARBY_RESERVE, current['total'])
    needed = current['spawned'] - (current['total'] - max(0, slots - nearby))
    if needed <= 0:
        return
    far = []
    for eid in targets:
        robot = BigWorld.entities.get(eid)
        if (robot is None or getattr(robot, 'fireTarget', 0)
                or robot.hp <= 0 or robot.hp != getattr(robot, 'maxHp', TARGET_HEALTH)):
            continue
        distance = (robot.position.x - owner.position.x) ** 2 + (robot.position.z - owner.position.z) ** 2
        if distance > 400 ** 2:
            far.append((distance, eid))
    for _, eid in sorted(far, reverse=True)[:needed]:
        BigWorld.destroyEntity(eid)
        targets.pop(eid)
        current['spawned'] -= 1


def bring_distant_opponent(owner, current, targets, now, log):
    if current.get('phase') != 'active' or now < current.get('next_encounter_at', 0):
        return
    current['next_encounter_at'] = now + ENCOUNTER_INTERVAL
    if nearby_target_count(owner, targets) >= 3 or current.get('eliminated', 0) >= current['total']:
        return
    candidates = []
    for eid, info in targets.items():
        robot = BigWorld.entities.get(eid)
        if (robot is None or not robot.inWorld or not info.get('ready')
                or info.get('round_id') != current['id'] or info.get('defeated')
                or info.get('shots', 0) or info.get('rival_id') or getattr(robot, 'fireTarget', 0)
                or robot.hp != TARGET_HEALTH):
            continue
        distance = (robot.position.x-owner.position.x)**2 + (robot.position.z-owner.position.z)**2
        if distance > 600**2:
            candidates.append((distance, eid))
    if not candidates:
        return
    point = nearby_spawn_position(owner, BigWorld.dcursor().yaw, targets, NEARBY_DISTANCE)
    if point is None:
        return
    if current.get('center') is not None:
        cx, cz = current['center']
        if (point.x-cx)**2 + (point.z-cz)**2 >= current['radius']**2:
            return
    _, eid = min(candidates)
    robot, info = BigWorld.entities.get(eid), targets[eid]
    matrix = info.get('motion_matrix')
    if matrix is None:
        matrix = Math.Matrix()
        matrix.setRotateY(robot.yaw)
        info['motion_matrix'] = matrix
    matrix.translation = point
    robot.filter.followTarget = matrix
    info.update(spawn=tuple(point), lerp_end=0.0, next_fire=now + 5.0,
                last_tick=now, next_move=now + 1.0)
    for key in ('search_clue', 'hunt_point', 'hunt_refresh_at', 'patrol_point', 'patrol_until',
                'zone_running', 'last_zone_step', 'next_zone_step', 'rival_scan_at'):
        info.pop(key, None)
    current['next_nearby_spawn_at'] = now + NEARBY_SPAWN_INTERVAL
    log('Local encounter moved existing id=%r position=%r' % (eid, tuple(point)))


def install(player, state, log):
    current_round = state.get('local_round')
    grid = state.get('loot_spatial_grid', {})
    phases = ('deploying', 'active') if grid else ('active',)
    if state.get('lobby_active') or (current_round and current_round.get('phase') not in phases):
        return
    targets = state.setdefault('local_targets', {})
    for entity_id in list(targets):
        entity = BigWorld.entities.get(entity_id)
        if entity is None:
            info = targets[entity_id]
            if current_round and not info.get('defeated'):
                current_round['spawned'] = max(0, current_round['spawned'] - 1)
                if info.get('nearby_spawn'):
                    current_round['nearby_spawned'] = max(0, current_round.get('nearby_spawned', 0) - 1)
            del targets[entity_id]
        elif not current_round and sum((a - b) ** 2 for a, b in zip(entity.position, player.position)) > 10000:
            BigWorld.destroyEntity(entity_id)
            del targets[entity_id]
            log('Local practice target removed outside nearby area id=%r' % entity_id)
        elif not targets[entity_id].get('native_health_initialized'):
            entity.maxHp = TARGET_HEALTH
            entity.hp = TARGET_HEALTH
            targets[entity_id]['native_health_initialized'] = True
    if current_round:
        if grid and current_round['phase'] == 'active' and not current_round.get('encounter_spawns_initialized'):
            reserve_in_running_round(player, current_round, targets)
            current_round['encounter_spawns_initialized'] = True
        if grid and current_round['spawned'] >= current_round['total']:
            bring_distant_opponent(player, current_round, targets, time.time(), log)
        if time.time() < current_round.get('next_target_spawn_at', 0):
            return
        limit = current_round['total']
        if current_round['phase'] == 'deploying':
            limit -= min(NEARBY_RESERVE, limit)
        if (current_round['spawned'] >= limit
                or sum(not entry.get('ready') for entry in targets.values()) >= MAX_LOADING_TARGETS):
            return
    elif len(targets) >= state.get('local_enemy_count', 1):
        return
    if state.get('target_spawn_pending'):
        return
    pending = object()
    state['target_spawn_pending'] = pending

    def release_budget(entity_id):
        info = targets.pop(entity_id, None)
        if (current_round and info and not info.get('defeated')
                and state.get('local_round') is current_round):
            current_round['spawned'] = max(0, current_round['spawned'] - 1)
            if info.get('nearby_spawn'):
                current_round['nearby_spawned'] = max(0, current_round.get('nearby_spawned', 0) - 1)

    def create_target():
        if state.get('target_spawn_pending') is not pending:
            return
        state.pop('target_spawn_pending', None)
        if state.get('lobby_active') or state.get('local_round') is not current_round:
            return
        if current_round and (current_round.get('phase') not in phases
                or current_round['spawned'] >= current_round['total']):
            return
        try:
            owner = BigWorld.player()
            if owner is None or not owner.inWorld:
                return
            yaw = BigWorld.dcursor().yaw
            if current_round and grid:
                candidate = None
                nearby = 0
                if current_round['phase'] == 'active':
                    nearby = nearby_target_count(owner, targets)
                    if nearby < NEARBY_RESERVE and time.time() >= current_round.get('next_nearby_spawn_at', 0):
                        candidate = nearby_spawn_position(owner, yaw, targets, NEARBY_DISTANCE)
                if candidate is None:
                    reserve = max(0, min(NEARBY_RESERVE, current_round['total']) -
                                  current_round.get('nearby_spawned', 0))
                    if nearby < NEARBY_RESERVE and current_round['spawned'] >= current_round['total'] - reserve:
                        return
                    candidate = round_spawn_position(owner, current_round, grid, targets)
                    is_nearby = False
                else:
                    is_nearby = True
            else:
                minimum = ROUND_SPAWN_DISTANCE if current_round else PRACTICE_SPAWN_DISTANCE
                candidate = nearby_spawn_position(owner, yaw, targets, minimum)
            if candidate is None:
                return
            info = game.getOfflineAvatarInfo()
            info.update(hp=TARGET_HEALTH, maxHp=TARGET_HEALTH, avatarStatus=5)
            entity_id = BigWorld.createEntity('AvatarRobot', owner.spaceID, 0,
                candidate, Math.Vector3(0, yaw + math.pi, 0), info)
            target = BigWorld.entities.get(entity_id)
            if target is None:
                raise RuntimeError('Native target entity was not created')
            targets[entity_id] = {'spawn': tuple(candidate), 'ready': False,
                                  'native_health_initialized': True, 'feed_name': '练习人机'}
            if current_round:
                serial = current_round.get('enemy_serial', current_round['spawned']) + 1
                current_round['enemy_serial'] = serial
                targets[entity_id].update(round_id=current_round['id'], feed_name='人机 %02d' % serial)
                current_round['spawned'] += 1
                current_round['next_target_spawn_at'] = time.time() + ROUND_SPAWN_INTERVAL
                if grid and is_nearby:
                    targets[entity_id]['nearby_spawn'] = True
                    current_round['nearby_spawned'] = current_round.get('nearby_spawned', 0) + 1
                    current_round['next_nearby_spawn_at'] = time.time() + NEARBY_SPAWN_INTERVAL
            log('Local target created id=%r position=%r type=%r' % (
                entity_id, target.position, type(target).__name__))

            def wait_for_model(attempt=0):
                entity = BigWorld.entities.get(entity_id)
                if entity is None or entity_id not in targets:
                    release_budget(entity_id)
                    return
                try:
                    sources = getattr(entity.model, 'sources', ()) if entity.model else ()
                    if sources and sources != ('effect/dummy/effectdummy.model',):
                        targets[entity_id]['ready'] = True
                        log('Local target ready id=%r hp=%r model=%r position=%r' % (
                            entity_id, entity.hp, sources, entity.position))

                        return
                    if attempt >= 20:
                        BigWorld.destroyEntity(entity_id)
                        release_budget(entity_id)
                        log('Local target removed: original body did not load')
                        return
                    if attempt % 5 == 0:
                        entity.modelServer.bodyUpdateStatus = 0
                        entity.modelServer.bodyUpdate()
                    BigWorld.callback(1, lambda: wait_for_model(attempt + 1))
                except Exception:
                    log('Local target setup failed: %s' % traceback.format_exc())
                    BigWorld.destroyEntity(entity_id)
                    release_budget(entity_id)

            BigWorld.callback(0.2, wait_for_model)
        except Exception:
            log('Local target creation failed: %s' % traceback.format_exc())

    BigWorld.callback(0.05 if current_round and grid else 0.2, create_target)
