# -*- coding: utf-8 -*-
"""Timed supply drops for local rounds using the installed lootable crate."""
import math
import random
import time
import traceback

import BigWorld
import Math
import gameglobal


DROP_TIMES = (6 * 60, 13 * 60)
DROP_HEIGHT = 72.0
FALL_TIME = 15.0


def inside(x, z, center, radius):
    return center is not None and radius > 8 and (
        (x - center[0]) ** 2 + (z - center[1]) ** 2 <= (radius - 8) ** 2)


def drop_site(owner, current, rng):
    position = owner.position
    center, radius = current.get('center'), current.get('radius', 0)
    upcoming, upcoming_radius = current.get('next_center'), current.get('next_radius', 0)
    start_angle = rng.uniform(0, 2 * math.pi)
    candidates = []
    for distance in (105, 160, 230):
        for index in range(8):
            angle = start_angle + index * math.pi / 4
            x = position.x + math.sin(angle) * distance
            z = position.z + math.cos(angle) * distance
            if inside(x, z, center, radius):
                candidates.append((not inside(x, z, upcoming, upcoming_radius), x, z))
    for _, x, z in sorted(candidates, key=lambda point: point[0]):
        terrain = BigWorld.getTerrainHeight(x, z)
        if not terrain or terrain[0] is None or abs(terrain[0] - position.y) > 70:
            continue
        y = terrain[0]
        water = BigWorld.findWaterFromPoint(owner.spaceID, Math.Vector3(x, y + 4, z), 4.5)
        if water is not None and water[0] > y + 0.1:
            continue
        for dx, dz in ((0, 0), (3, 0), (-3, 0), (0, 3), (0, -3)):
            hit = BigWorld.collide(owner.spaceID, (x + dx, y + DROP_HEIGHT, z + dz), (x + dx, y - 3, z + dz))
            if hit is None or abs(hit[0].y - y) > 0.85:
                break
        else:
            return x, y + 0.05, z
    return None


def install(state, log):
    state['supply_generation'] = state.get('supply_generation', 0) + 1
    generation = state['supply_generation']

    def destroy(entity_id):
        if entity_id is not None and BigWorld.entities.get(entity_id) is not None:
            BigWorld.destroyEntity(entity_id)

    def announce(owner, point, falling):
        try:
            dx, dz = point[0] - owner.position.x, point[2] - owner.position.z
            bearing = int(round(math.degrees(math.atan2(dx, dz)))) % 360
            tips = gameglobal.rds.ui.systemTips
            label = '空投正在下降' if falling else '空投已落地'
            message = '%s　方位 %03d°　约 %d 米' % (label, bearing, math.hypot(dx, dz))
            if tips.widget is None:
                tips.show()
                BigWorld.callback(0.25, lambda: tips.showCommonMsg(message, 9))
            else:
                tips.showCommonMsg(message, 9)
            if falling:
                gameglobal.rds.sound.playAirDropCreateSound()
        except Exception:
            log('Local supply notification failed: %s' % traceback.format_exc())

    def create_box(owner, point, status):
        clock = owner.syncSafeAreaInfo.im_func.func_globals['utils'].getTrueNow
        return BigWorld.createEntity('AirDropBox', owner.spaceID, 0, Math.Vector3(*point),
                                     Math.Vector3(0, 0, 0), {'airDropStatus': status, 'dropTime': int(clock())})

    def deploy(owner, current, supply, now):
        index = supply['index']
        if index >= len(DROP_TIMES) or now < supply.get('retry_at', 0):
            return
        elapsed = now - current['started']
        due = DROP_TIMES[index]
        if elapsed < due:
            return
        if elapsed > due + 120:
            supply['index'] += 1
            return
        supply['retry_at'] = now + 8
        seed = current['id'] * 31 + index
        point = drop_site(owner, current, random.Random(seed + int(elapsed)))
        if point is None:
            return
        x, y, z = point
        above = (x, y + DROP_HEIGHT, z)
        matrix = Math.Matrix()
        matrix.translation = Math.Vector3(*above)
        types = owner.refreshAvatarStatus.im_func.func_globals['gametypes']
        entity_id = create_box(owner, above, types.AIR_DROP_STATUS_PARACHUTE_OPEN)
        if not entity_id:
            return
        supply['falling'] = {'id': entity_id, 'position': point, 'pose': matrix,
                             'ends_at': now + FALL_TIME, 'seed': seed}
        supply['index'] += 1
        log('Local supply descending id=%r position=%r' % (entity_id, point))
        announce(owner, point, True)

    def descend(owner, supply, now):
        drop = supply['falling']
        box = BigWorld.entities.get(drop['id'])
        x, y, z = drop['position']
        remaining = max(0.0, drop['ends_at'] - now)
        drop['pose'].translation = Math.Vector3(x, y + DROP_HEIGHT * remaining / FALL_TIME, z)
        if box is not None and box.filter is not drop.get('filter'):
            box.filter.followTarget = drop['pose']
            drop['filter'] = box.filter
        if remaining or now < drop.get('retry_at', 0):
            return
        drop['retry_at'] = now + 3
        types = owner.refreshAvatarStatus.im_func.func_globals['gametypes']
        landed = create_box(owner, drop['position'], types.AIR_DROP_STATUS_ON_GROUND)
        if not landed:
            return
        try:
            if not state['fill_local_supply_box'](landed, drop['seed']):
                raise RuntimeError('No native items are available for this supply drop')
        except Exception:
            destroy(landed)
            raise
        supply['landed'].append(landed)
        supply.pop('falling')
        destroy(drop['id'])
        log('Local supply landed id=%r position=%r' % (landed, drop['position']))
        announce(owner, drop['position'], False)

    def update():
        if state.get('supply_generation') != generation:
            return
        delay = 1.0
        try:
            owner = BigWorld.player()
            current = state.get('local_round')
            supply = state.get('local_supply')
            active = (gameglobal.isOffline and not state.get('lobby_active') and current
                      and current['phase'] == 'active')
            if supply is not None and (not active or supply['round_id'] != current['id']):
                falling = supply.get('falling')
                if falling is not None:
                    destroy(falling['id'])
                for entity_id in supply['landed']:
                    destroy(entity_id)
                state['clear_local_supply_loot'](supply['round_id'])
                state.pop('local_supply')
            if active and owner is not None and owner.inWorld:
                supply = state.setdefault('local_supply', {'round_id': current['id'], 'index': 0, 'landed': []})
                now = time.time()
                if 'falling' in supply:
                    delay = 0.1
                    descend(owner, supply, now)
                elif not owner.inParachuting() and not owner.isOnPlane():
                    deploy(owner, current, supply, now)
        except Exception:
            now = time.time()
            if now - state.get('supply_error_at', 0) >= 5:
                state['supply_error_at'] = now
                log('Local supply update failed: %s' % traceback.format_exc())
        finally:
            BigWorld.callback(delay, update)

    BigWorld.callback(1.0, update)
