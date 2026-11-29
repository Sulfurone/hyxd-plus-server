# -*- coding: utf-8 -*-
"""Finite local solo rounds, from the staging island to the result screen."""
import math
import random
import time
import traceback

import BigWorld
import gameglobal


ZONE_REVEAL_DELAY = 3 * 60
ISLAND_SECONDS = 60
ISLAND_LOAD_TIMEOUT = 8
# The two southernmost islets on the Hukou map. Resolve the floor once the
# client has streamed the selected island.
ISLAND_ARRIVALS = ((-3630.0, 58.0, -3730.0), (3370.0, 58.0, -3730.0))
# Relative bounds of the southern staging terrain, including the upper plateau.
ISLAND_BOUNDS = (-120, -100, 300, 420)
ISLAND_SPAWN_BATCH = 4
ROUND_RESPAWN_DELAY = 3.0
ISLAND_GROUND_OFFSETS = ((0, 0), (-12, 0), (12, 0), (0, -12), (0, 12),
                          (-24, 14), (24, -14), (0, -30), (0, 30))
# Radius relative to the shorter map side, wait, shrink time and damage per second.
# The first five-minute countdown starts at reveal. The last circle closes at 20:00.
ZONE_PHASES = ((0.32, ZONE_REVEAL_DELAY + 5 * 60, 270, 100), (0.20, 35, 95, 200),
               (0.11, 25, 75, 300), (0.055, 20, 60, 450),
               (0.023, 15, 50, 650), (0.007, 10, 40, 900), (0, 5, 20, 1200))

CLOTHING_PROPERTIES = ('equipShirt', 'equipJacket', 'equipPants', 'equipShoes',
                       'equipHands', 'equipUnderWear', 'equipUnderPants')


def circle_at(stage, elapsed):
    outer, inner, wait, shrink = stage[:4]
    fraction = max(0.0, min(1.0, (elapsed - wait) / float(shrink)))
    return outer + (inner - outer) * fraction


def plan_circles(rect, loot_grid, rng):
    left, top, width, depth = rect
    center = (left + width / 2.0, top - depth / 2.0)
    outer = math.hypot(width, depth) / 2.0
    scale = min(width, depth)
    # Use actual settlement coordinates to keep the final zones on land.
    land = [(row['position'][0], row['position'][2])
            for _, rows in sorted(loot_grid.items()) for _, row in rows]
    stages = []
    for fraction, wait, shrink, damage in ZONE_PHASES:
        inner = fraction * scale
        # Limit center travel so reaching the smaller circle stays practical.
        shift = min((outer - inner) * 0.55, scale * 0.17)
        candidates = [point for point in land
                      if (point[0] - center[0]) ** 2 + (point[1] - center[1]) ** 2 <= shift ** 2
                      and left + inner * 0.65 <= point[0] <= left + width - inner * 0.65
                      and top - depth + inner * 0.65 <= point[1] <= top - inner * 0.65]
        target = rng.choice(candidates) if candidates and inner else center
        stages.append((outer, inner, wait, shrink, damage, center, target))
        outer, center = inner, target
    return stages


def center_at(stage, elapsed):
    fraction = max(0.0, min(1.0, (elapsed - stage[2]) / float(stage[3])))
    return tuple(a + (b - a) * fraction for a, b in zip(stage[5], stage[6]))


def outside(position, center, radius):
    return radius <= 0 or (position[0] - center[0]) ** 2 + (position[2] - center[1]) ** 2 > radius ** 2


def in_island_bounds(position, center, padding=0):
    west, south, east, north = ISLAND_BOUNDS
    dx, dz = position[0] - center[0], position[2] - center[2]
    return west - padding <= dx <= east + padding and south - padding <= dz <= north + padding


def island_spawn_points(center, seed):
    # Fill the entire area at wide spacing before filling gaps in the grid.
    west, south, east, north = ISLAND_BOUNDS
    rng = random.Random(seed)
    for spacing in (20, 10):
        offsets = [(dx, dz) for dx in range(west, east + 1, spacing)
                   for dz in range(south, north + 1, spacing)
                   if dx * dx + dz * dz >= 20 ** 2
                   and (spacing == 20 or dx % 20 or dz % 20)]
        rng.shuffle(offsets)
        for dx, dz in offsets:
            yield center[0] + dx, center[2] + dz, rng.uniform(-math.pi, math.pi)


def island_floor(player, x, z):
    import Math

    # The staging cluster contains raised paths as well as terrain. Probe the
    # walkable collision height and check water against that surface.
    y = None
    for dx, dz in ((0, 0), (-0.8, 0), (0.8, 0), (0, -0.8), (0, 0.8)):
        hit = BigWorld.collide(player.spaceID, (x + dx, 145.0, z + dz),
                               (x + dx, 48.0, z + dz))
        if hit is None or hit[0].y <= 51:
            return None
        if y is None:
            y = hit[0].y
        elif abs(hit[0].y - y) > 0.65:
            return None
    water = BigWorld.findWaterFromPoint(player.spaceID, Math.Vector3(x, y + 3, z), 4.0)
    if water is not None and water[0] > y + 0.05:
        return None
    return (x, y + 0.18, z)


def dry_checkpoint(player):
    import Math

    x, y, z = player.position
    hit = BigWorld.collide(player.spaceID, (x, y + 0.35, z), (x, y - 0.8, z))
    if hit is None:
        return None
    floor = hit[0].y
    water_at = getattr(BigWorld, 'findWaterFromPoint', None)
    if water_at is not None:
        water = water_at(player.spaceID, Math.Vector3(x, floor + 2.0, z), 3.0)
        if water is not None and water[0] > floor + 0.05:
            return None
    return (x, floor + 0.18, z)


def lerp_angle(start, target, t):
    delta = (target - start + math.pi) % (2.0 * math.pi) - math.pi
    return start + delta * t


def play_island_bot_action(robot, kind):
    """Trigger a native non-lethal warmup animation on an AvatarRobot."""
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
        elif kind == 'punch':
            fn = getattr(robot, 'playEmptyAttackAction', None)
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
    state['round_generation'] = state.get('round_generation', 0) + 1
    generation = state['round_generation']
    native = player.clientEquipsAndInv.loadAmmo.im_func.func_globals
    constants, Item = native['combatconst'], native['Item']
    clock = player.syncSafeAreaInfo.im_func.func_globals['utils'].getTrueNow
    ui = gameglobal.rds.ui
    maps = tuple(proxy for proxy in (getattr(ui, 'littleMap', None), getattr(ui, 'map', None))
                 if proxy is not None)

    for proxy in maps:
        cls = type(proxy)
        original = getattr(cls, '_hypOriginalRoundRefreshCircle', proxy.refreshCircle.im_func)
        cls._hypOriginalRoundRefreshCircle = original

        def refresh_circle(map_proxy, index, original=original):
            if gameglobal.isOffline and map_proxy.circleInfo[index] is None:
                return
            return original(map_proxy, index)

        cls.refreshCircle = refresh_circle

    def clear_zone_ui():
        ui.gasStatusBar.reset()
        ui.gasStatusBar.hide()
        for proxy in maps:
            proxy.circleInfo = [None, None]
            for ring in proxy.circles:
                ring.visible = False

    def new_circles():
        return plan_circles(state.get('battle_map_rect', (-4000, 4000, 8000, 8000)),
                            state.get('loot_spatial_grid', {}), random)

    def sync_zone(current, stage, elapsed):
        event = (current['stage'], elapsed >= stage[2])
        if current['zone_event'] == event:
            return
        center, next_center = stage[5:7]
        if event[1]:
            began = clock() - (elapsed - stage[2])
            player.syncSafeAreaShrinkInfo(center, stage[0], next_center, stage[1],
                (stage[0] - stage[1]) / float(stage[3]), began, began + stage[3], event[0] + 1)
        else:
            player.syncSafeAreaInfo(center, stage[0], next_center, stage[1],
                clock() + stage[2] - elapsed, event[0] + 1)
        current['zone_event'] = event
        log('Local round circle stage=%r shrinking=%r radius=%r next=%r center=%r nextCenter=%r' % (
            event[0] + 1, event[1], circle_at(stage, elapsed), stage[1], center, next_center))

    previous_round = state.get('local_round')
    if (previous_round and previous_round['phase'] in ('deploying', 'active')
            and (not previous_round.get('circles') or previous_round.get('stage_started') is None)):
        started = previous_round.get('started', time.time())
        previous_round.update(circles=new_circles(), stage=0, stage_started=started,
                              zone_reveal_at=started + ZONE_REVEAL_DELAY, zone_event=None)
        clear_zone_ui()
    # The offline PlayerAvatar omits lobby-only properties used by the shared
    # match result widget. Supply its local account fields without network RPCs.
    if not hasattr(player, 'lv'):
        player.lv = 1
    if not hasattr(player, 'exp'):
        player.exp = 0
    if not hasattr(player, 'expLimitOfDaily'):
        player.expLimitOfDaily = 0
    if not hasattr(type(player), 'hideAllActivityUI'):
        def hide_activity(owner):
            for name in ('newPlayerReward', 'activityList'):
                proxy = getattr(gameglobal.rds.ui, name, None)
                if proxy is not None:
                    proxy.hide()
        type(player).hideAllActivityUI = hide_activity
    circle = getattr(gameglobal.rds.ui.gasStatusBar, 'gasCircle', None)
    if circle is not None:
        circle_cls = circle.__class__
        original_fetch = getattr(circle_cls, '_hypLocalOriginalFetch', circle_cls.fetchCallback)
        circle_cls._hypLocalOriginalFetch = original_fetch

        def fetch_circle(effect, success):
            # Result/restart may reset the effect while its resource is loading.
            if gameglobal.isOffline and effect.bCEffect is None:
                return
            return original_fetch(effect, success)

        circle_cls.fetchCallback = fetch_circle
    result_proxy = gameglobal.rds.ui.matchResult
    if hasattr(result_proxy, 'setExpInfo'):
        result_cls = result_proxy.__class__
        original_exp = getattr(result_cls, '_hypLocalOriginalExp', result_cls.setExpInfo)
        result_cls._hypLocalOriginalExp = original_exp

        def local_exp(proxy, init=1):
            current = state.get('local_round')
            if (gameglobal.isOffline and current
                    and current.get('result') is proxy.resultInfo):
                if proxy.widget is not None:
                    proxy.widget.expMc.visible = False
                return
            return original_exp(proxy, init)

        result_cls.setExpInfo = local_exp

    alive_info = getattr(ui, 'aliveInfo', None)

    def bind_alive_panel():
        if alive_info is None or alive_info.widget is None:
            return False
        if getattr(alive_info, 'panel', None) is None:
            # The Flash timeline can finish entering its normal frame after
            # the proxy's first initialization on this local client.
            movie = getattr(alive_info.widget, 'panelMc', None)
            alive_info.panel = getattr(movie, 'normalPanel', None)
        return alive_info.panel is not None

    def sync_population(count):
        if alive_info is not None and alive_info.widget is not None and not bind_alive_panel():
            player.totalPlayer = count
            alive_info.aliveCnt = count
        else:
            player.onSyncAliveAvatarCnt(count)

    def population():
        current = state.get('local_round')
        if current:
            remaining = max(0, current['total'] - current['eliminated'])
            sync_population(remaining + int(player.hp > 0 and not player.isDead()))
            return remaining
        return 0

    def sync_player_kills(kills):
        player.killSum = kills
        if alive_info is None or state.get('lobby_active'):
            return
        current = state.get('local_round')
        if alive_info.widget is None:
            if current['phase'] == 'finished':
                return
            alive_info.show()

        def refresh(retries):
            if (state.get('round_generation') != generation or state.get('local_round') is not current
                    or state.get('lobby_active')):
                return
            if bind_alive_panel():
                alive_info.updateKillInfo()
                if hasattr(player, 'totalPlayer'):
                    alive_info.updateAliveCnt(player.totalPlayer)
            elif retries and current['phase'] != 'finished':
                BigWorld.callback(0.1, lambda: refresh(retries - 1))

        refresh(10)

    if previous_round:
        sync_player_kills(previous_round['kills'])

    def finish(won, reason):
        current = state.get('local_round')
        if not current or current['phase'] not in ('deploying', 'active'):
            return False
        current.update(phase='finished', won=bool(won), reason=reason, ended=time.time())
        stats = state.setdefault('local_profile_stats', {'played': 0, 'wins': 0, 'kills': 0, 'deaths': 0})
        stats['played'] += 1
        stats['wins'] += int(won)
        stats['kills'] += current['kills']
        stats['deaths'] += current.get('deaths', 0) + int(player.isDead())
        state['ai_enabled'] = False
        state.pop('player_respawn_at', None)
        remaining = population()
        result = {'tStart': current['game_started'],
                  'tEnd': max(clock(), current['game_started'] + 1),
                  'member': {player.gbId: {'killSum': current['kills'], 'assistSum': 0,
                      'dmgSum': current['damage'], 'realGender': player.physique.sex}},
                  'rank': 1 if won else remaining + 1, 'totalSideCnt': current['total'] + 1,
                  'restCnt': remaining, 'mode': 0, 'deathReason': 0 if won else 1,
                  'addExpList': [], 'addBindCashList': []}
        current['result'] = result
        current['result_ui_error'] = None
        try:
            gameglobal.rds.ui.gasStatusBar.reset()
            gameglobal.rds.ui.gasStatusBar.hide()
            # Calling onBattleRoyaleEnd also starts a forced quit countdown.
            # Show the original result directly so F10 can restart locally.
            gameglobal.rds.ui.matchResult.show(result)
        except Exception:
            current['result_ui_error'] = traceback.format_exc()
            log('Local round result UI failed: %s' % traceback.format_exc())
        log('Local round finished id=%r won=%r reason=%r kills=%r remaining=%r result=%r' % (
            current['id'], won, reason, current['kills'], remaining, result))
        return True

    state['finish_local_round'] = finish

    def enemy_defeated(entity_id, credited):
        current = state.get('local_round')
        info = state.get('local_targets', {}).get(entity_id, {})
        if not current or current['phase'] != 'active' or info.get('round_id') != current['id']:
            return
        current['eliminated'] += 1
        if credited:
            current['kills'] += 1
            sync_player_kills(current['kills'])
        if population() == 0 and player.hp > 0 and not player.isDead():
            finish(True, 'last_survivor')

    state['on_local_enemy_defeated'] = enemy_defeated

    def clear_enemies():
        state.pop('target_spawn_pending', None)
        for entity_id in list(state.get('local_targets', {})):
            if BigWorld.entities.get(entity_id) is not None:
                BigWorld.destroyEntity(entity_id)
        state['local_targets'] = {}
        clear_boxes = state.get('clear_local_death_boxes')
        if callable(clear_boxes):
            clear_boxes()

    def has_visual_equip(prop):
        if not prop:
            return False
        value = getattr(getattr(player, 'battleAspect', None), prop, 0)
        if isinstance(value, (list, tuple)):
            return any(value)
        return bool(value)

    def reset_loadout():
        inv = player.clientEquipsAndInv
        body = constants.EQUIPMENT_SUBSLOT_BODY
        empty = constants.HOLDING_EQUIPMENT_NONE
        player.switchHoldingEquip(empty, True, True)
        state['battle_holding'] = empty
        for item in list(inv.itemListContainer.itemList):
            inv.removeInvItem(item.uuid, item.cwrap)
        combined = constants.COMBINED_EQUIPMENT_ID_PROP_MAP
        single = constants.SINGLE_EQUIPMENT_ID_PROP_MAP
        slots = set(combined) | set(single)
        for slot in sorted(slots):
            prop = combined.get(slot, single.get(slot))
            if prop in CLOTHING_PROPERTIES:
                continue
            item = inv.getItemInEquipment(slot, body)
            if slot == 53 and item is not None and item.itemId == 70101:
                continue
            if item is not None:
                inv.removeItemInEquipment(slot, body, False, False)
                state['refresh_local_inventory'](player, slot)
            elif has_visual_equip(prop):
                # Clear phantom equipment (such as default melee pan/helmet/sidearm)
                # left in battleAspect when the inventory slot is already empty.
                state['refresh_local_inventory'](player, slot)
        if inv.getItemInEquipment(53, body) is None:
            inv.insertItemToEquipment(Item(random.randrange(1, 0x10000000), 70101, 1, {}), 53, body)
            state['refresh_local_inventory'](player, 53)
        state['refresh_local_inventory'](player)

    def teleport(point):
        import Math

        player.ap.resetControl()
        player.physics.teleport(Math.Vector3(*point))

    def ground_checkpoint():
        x, y, z = player.position
        hit = BigWorld.collide(player.spaceID, (x, y + 0.4, z), (x, y - 1.5, z))
        if hit is not None:
            return (x, hit[0].y + 0.18, z)

    def remember_ground(current, key, now):
        if now < current.get('ground_sample_at', 0):
            return
        current['ground_sample_at'] = now + 0.5
        point = dry_checkpoint(player)
        if point is None:
            return
        current[key] = point
        if key == 'respawn_point' and 'radius' in current:
            if not outside(point, current['center'], current['radius']):
                current['safe_respawn_point'] = point

    def player_defeated(reason):
        current = state.get('local_round')
        if current is None:
            return
        if current['phase'] == 'deploying':
            finish(False, reason)
        elif current['phase'] == 'active' and 'respawn_at' not in current:
            current['respawn_at'] = time.time() + ROUND_RESPAWN_DELAY
            population()

    state['on_local_player_defeated'] = player_defeated

    def update_round_respawn(current, now):
        player_defeated('death')
        if now < current['respawn_at']:
            return
        if player.isOnVehicle():
            leave_vehicle_if_needed()
            return
        point = (current.get('respawn_point') or dry_checkpoint(player)
                 or state.get('battle_checkpoint') or current.get('return_checkpoint'))
        safe = current.get('safe_respawn_point')
        if (safe is not None and current['radius'] > 0
                and (point is None or outside(point, current['center'], current['radius']))
                and not outside(safe, current['center'], current['radius'])):
            point = safe
        if point is None or not state['respawn_local_player'](position=point):
            current['respawn_at'] = now + 0.5
            return
        current.pop('respawn_at')
        current['deaths'] = current.get('deaths', 0) + 1
        current['last_damage'] = now
        if population() == 0:
            finish(True, 'last_survivor')

    def clear_island(current):
        if not current or current.get('phase') != 'warmup':
            return
        current.pop('island_actors', None)
        current.pop('island_spawn_points', None)
        current['island_motion_running'] = False
        for entity_id in current.pop('island_people', []):
            if BigWorld.entities.get(entity_id) is not None:
                BigWorld.destroyEntity(entity_id)
        if 'island_timer_before' in current:
            handle = getattr(player, 'showStartTimeHandle', None)
            if handle is not None:
                try:
                    BigWorld.cancelCallback(handle)
                except (ValueError, TypeError):
                    pass  # The native countdown may have already reached zero.
                player.showStartTimeHandle = None
            player.startTime = current.pop('island_timer_before')
            tips = getattr(ui, 'systemTips', None)
            if tips is not None and tips.widget is not None:
                tips.hideCommonMsg()

    def cancel_warmup():
        current = state.get('local_round')
        if current and current.get('phase') == 'warmup':
            clear_island(current)
            state.pop('local_round', None)
            state['ai_enabled'] = False
            log('Local staging cancelled id=%r' % current['id'])
            return True
        return False

    state['cancel_local_warmup'] = cancel_warmup

    def populate_island(current):
        import game
        import Math

        people = current.setdefault('island_people', [])
        points = current['island_spawn_points']
        count_before = len(people)
        for _ in range(ISLAND_SPAWN_BATCH * 6):
            if len(people) >= current['total'] or len(people) - count_before >= ISLAND_SPAWN_BATCH:
                break
            candidate = next(points, None)
            if candidate is None:
                current.pop('island_spawn_points')
                break
            x, z, yaw = candidate
            floor = island_floor(player, x, z)
            if floor is None:
                continue
            info = game.getOfflineAvatarInfo()
            info.update(hp=10000, maxHp=10000, avatarStatus=5)
            entity_id = BigWorld.createEntity('AvatarRobot', player.spaceID, 0,
                Math.Vector3(*floor), Math.Vector3(0, 0, yaw + math.pi), info)
            if entity_id:
                people.append(entity_id)
        if len(people) != count_before:
            sync_population(1 + len(people))
        if len(people) == current['total'] or 'island_spawn_points' not in current:
            current.pop('island_spawn_points', None)
            log('Local staging population id=%r count=%r expected=%r' % (
                current['id'], len(people), current['total']))

    def pick_island_waypoint(home, island, rng):
        for _ in range(8):
            angle = rng.uniform(-math.pi, math.pi)
            radius = rng.uniform(5.0, 26.0)
            tx = home[0] + math.sin(angle) * radius
            tz = home[2] + math.cos(angle) * radius
            if not in_island_bounds((tx, home[1], tz), island):
                continue
            floor = island_floor(player, tx, tz)
            if floor is not None and abs(floor[1] - home[1]) < 3.5:
                return (floor[0], floor[2])
        return None

    def ensure_island_motion_stepper(current):
        if current.get('island_motion_running'):
            return
        current['island_motion_running'] = True

        def step_island_motion():
            if (state.get('round_generation') != generation
                    or state.get('local_round') is not current
                    or current.get('phase') != 'warmup'
                    or state.get('lobby_active')):
                current['island_motion_running'] = False
                return
            actors = current.get('island_actors')
            if not actors:
                current['island_motion_running'] = False
                return
            import Math
            now_frame = time.time()
            any_active = False
            for eid, actor in actors.items():
                lerp_end = actor.get('lerp_end', 0.0)
                if not lerp_end:
                    continue
                mat = actor.get('matrix')
                if mat is None:
                    actor['lerp_end'] = 0.0
                    continue
                lerp_start = actor['lerp_start']
                span = max(0.001, lerp_end - lerp_start)
                t = (now_frame - lerp_start) / span
                fx, fy, fz = actor['lerp_from']
                tx, ty, tz = actor['lerp_to']
                yaw_from = actor.get('lerp_yaw_from', actor['yaw'])
                yaw_to = actor.get('lerp_yaw', actor['yaw'])
                if t >= 1.0:
                    actor['yaw'] = yaw_to
                    mat.setRotateY(yaw_to)
                    mat.translation = Math.Vector3(tx, ty, tz)
                    actor['lerp_end'] = 0.0
                else:
                    if t < 0.0:
                        t = 0.0
                    cur_yaw = lerp_angle(yaw_from, yaw_to, min(1.0, t * 1.5))
                    actor['yaw'] = cur_yaw
                    mat.setRotateY(cur_yaw)
                    mat.translation = Math.Vector3(
                        fx + (tx - fx) * t, fy + (ty - fy) * t, fz + (tz - fz) * t)
                    any_active = True
            if any_active:
                BigWorld.callback(0.0, step_island_motion)
            else:
                current['island_motion_running'] = False

        BigWorld.callback(0.0, step_island_motion)

    def update_island_people(current, now):
        import Math

        people = current.get('island_people')
        center = current.get('island_position')
        if not people or center is None:
            return
        matrix_cls = getattr(Math, 'Matrix', None)
        if matrix_cls is None:
            return
        actors = current.setdefault('island_actors', {})
        player_pos = tuple(player.position)
        live = []
        for eid in people:
            robot = BigWorld.entities.get(eid)
            if robot is None or not getattr(robot, 'inWorld', False) or not hasattr(robot, 'position'):
                continue
            live.append((eid, robot, tuple(robot.position)))
        if not live:
            return
        water_fn = getattr(BigWorld, 'findWaterFromPoint', None)
        nearby = sorted(live, key=lambda bot: (bot[2][0] - player_pos[0]) ** 2
                                             + (bot[2][2] - player_pos[2]) ** 2)[:18]
        for index, (eid, robot, origin) in enumerate(nearby):
            actor = actors.get(eid)
            if actor is None:
                rng = random.Random(int(eid) ^ int(current['id'] * 131 + index * 17))
                actor = {
                    'rng': rng,
                    'ready': False,
                    'mode': 'wander' if index % 3 else 'social',
                    'mode_until': now + rng.uniform(1.5, 4.5),
                    'waypoint': None,
                    'home': origin,
                    'speed': rng.choice((2.4, 3.8, 5.0)),
                    'next_action_at': now + rng.uniform(0.8, 2.5),
                    'crouching': False,
                    'yaw': float(getattr(robot, 'yaw', 0.0)),
                    'last_tick': now,
                    'body_nudge_at': now + 1.5,
                    'lerp_end': 0.0,
                }
                actors[eid] = actor
            if not actor['ready']:
                model = getattr(robot, 'model', None)
                sources = getattr(model, 'sources', ()) if model is not None else ()
                if not sources or sources == ('effect/dummy/effectdummy.model',):
                    if now >= actor['body_nudge_at']:
                        actor['body_nudge_at'] = now + 2.5
                        ms = getattr(robot, 'modelServer', None)
                        if ms is not None and hasattr(ms, 'bodyUpdate'):
                            try:
                                ms.bodyUpdateStatus = 0
                                ms.bodyUpdate()
                            except Exception:
                                pass
                    continue
                filt = getattr(robot, 'filter', None)
                if filt is None:
                    continue
                try:
                    if getattr(robot, 'holdingEquipment', 0) != 0 and hasattr(robot, 'switchHoldingEquip'):
                        robot.switchHoldingEquip(0, False, True)
                except Exception:
                    pass
                robot.fireTarget = 0
                robot.isBindedHere = True
                am = getattr(robot, 'am', None)
                if am is not None:
                    am.matchActualMovement = True
                    if hasattr(am, 'applyMoveSmooth'):
                        am.applyMoveSmooth = True
                    if hasattr(am, 'applyRunRoll'):
                        am.applyRunRoll = True
                if hasattr(filt, 'enableDirSmooth'):
                    filt.enableDirSmooth = True
                    filt.dirSmoothPeriod = 0.3
                mat = matrix_cls()
                mat.setRotateY(actor['yaw'])
                mat.translation = Math.Vector3(*origin)
                filt.followTarget = mat
                actor['matrix'] = mat
                actor['ready'] = True
                actor['last_tick'] = now
                continue
            am = getattr(robot, 'am', None)
            if am is not None:
                if not getattr(am, 'matchActualMovement', True):
                    am.matchActualMovement = True
                if hasattr(am, 'applyMoveSmooth') and not am.applyMoveSmooth:
                    am.applyMoveSmooth = True
                if hasattr(am, 'applyRunRoll') and not am.applyRunRoll:
                    am.applyRunRoll = True
            elapsed = max(0.0, min(0.5, now - actor['last_tick']))
            actor['last_tick'] = now
            if elapsed <= 0:
                continue
            rng = actor['rng']
            mat = actor['matrix']
            home = actor.setdefault('home', origin)
            if now >= actor['mode_until']:
                if actor['crouching']:
                    play_island_bot_action(robot, 'stand')
                    actor['crouching'] = False
                if rng.random() < 0.65:
                    actor['mode'] = 'wander'
                    actor['waypoint'] = pick_island_waypoint(home, center, rng)
                    actor['speed'] = rng.choice((2.3, 3.8, 5.2))
                    actor['mode_until'] = now + rng.uniform(3.0, 6.5)
                else:
                    actor['mode'] = 'social'
                    actor['waypoint'] = None
                    actor['lerp_end'] = 0.0
                    actor['mode_until'] = now + rng.uniform(2.2, 4.8)
                    actor['next_action_at'] = min(actor['next_action_at'], now + rng.uniform(0.3, 0.9))
            if actor['mode'] == 'wander':
                wp = actor.get('waypoint')
                if wp is None:
                    wp = pick_island_waypoint(home, center, rng)
                    actor['waypoint'] = wp
                if wp is None:
                    actor['mode'] = 'social'
                    actor['lerp_end'] = 0.0
                    actor['mode_until'] = now + rng.uniform(1.8, 3.5)
                    continue
                dx, dz = wp[0] - origin[0], wp[1] - origin[2]
                remaining = math.hypot(dx, dz)
                if remaining < 1.2:
                    actor['mode'] = 'social'
                    actor['waypoint'] = None
                    actor['lerp_end'] = 0.0
                    actor['mode_until'] = now + rng.uniform(2.0, 4.2)
                    actor['next_action_at'] = now + rng.uniform(0.2, 0.8)
                    continue
                heading = math.atan2(dx, dz)
                step = min(remaining, actor['speed'] * elapsed)
                moved = False
                for offset in (0.0, 0.65, -0.65, 1.25, -1.25):
                    yaw = heading + offset
                    nx = origin[0] + math.sin(yaw) * step
                    nz = origin[2] + math.cos(yaw) * step
                    if not in_island_bounds((nx, origin[1], nz), center):
                        continue
                    if (nx - player_pos[0]) ** 2 + (nz - player_pos[2]) ** 2 < 1.6 ** 2:
                        continue
                    if any(oid != eid and (nx - opos[0]) ** 2 + (nz - opos[2]) ** 2 < 1.6 ** 2
                           for oid, _, opos in live):
                        continue
                    wall = BigWorld.collide(player.spaceID, (origin[0], origin[1] + 0.6, origin[2]),
                                            (nx, origin[1] + 0.6, nz))
                    if wall is not None:
                        continue
                    ground = BigWorld.collide(player.spaceID, (nx, origin[1] + 1.2, nz),
                                              (nx, origin[1] - 1.5, nz))
                    if ground is None or abs(ground[0].y - origin[1]) > 0.9:
                        continue
                    ny = ground[0].y
                    if callable(water_fn):
                        try:
                            water = water_fn(player.spaceID, Math.Vector3(nx, ny + 2.0, nz), 3.0)
                            if water is not None and water[0] > ny + 0.05:
                                continue
                        except Exception:
                            pass
                    dest = (nx, ny + 0.02, nz)
                    prev_pos = origin
                    cur_tr = getattr(mat, 'translation', None)
                    if cur_tr is not None and actor.get('lerp_end', 0.0) > 0.0:
                        try:
                            cx, cy, cz = float(cur_tr[0]), float(cur_tr[1]), float(cur_tr[2])
                            if (cx - origin[0]) ** 2 + (cz - origin[2]) ** 2 <= 4.0:
                                prev_pos = (cx, cy, cz)
                        except (TypeError, ValueError, IndexError):
                            pass
                    actor['lerp_from'] = prev_pos
                    actor['lerp_to'] = dest
                    actor['lerp_start'] = now
                    actor['lerp_end'] = now + max(0.20, elapsed + 0.04)
                    actor['lerp_yaw_from'] = actor['yaw']
                    actor['lerp_yaw'] = yaw
                    ensure_island_motion_stepper(current)
                    moved = True
                    break
                if moved:
                    if now >= actor['next_action_at']:
                        actor['next_action_at'] = now + rng.uniform(2.5, 5.5)
                        if rng.random() < 0.45:
                            play_island_bot_action(robot, 'move_jump')
                else:
                    actor['mode'] = 'social'
                    actor['waypoint'] = None
                    actor['lerp_end'] = 0.0
                    actor['mode_until'] = now + rng.uniform(1.5, 3.0)
                    actor['next_action_at'] = now + 0.2
            else:
                # Social / warmup idle: face player or nearby bot and perform varied actions.
                actor['lerp_end'] = 0.0
                if now >= actor['next_action_at']:
                    actor['next_action_at'] = now + rng.uniform(1.1, 2.2)
                    if actor['crouching']:
                        play_island_bot_action(robot, 'stand')
                        actor['crouching'] = False
                    else:
                        face_yaw = math.atan2(player_pos[0] - origin[0], player_pos[2] - origin[2])
                        if rng.random() < 0.35:
                            face_yaw += rng.uniform(-1.2, 1.2)
                        actor['yaw'] = face_yaw
                        mat.setRotateY(face_yaw)
                        mat.translation = Math.Vector3(*origin)
                        action_kind = rng.choice(('jump', 'punch', 'punch', 'crouch', 'pick', 'look'))
                        if action_kind == 'crouch':
                            if play_island_bot_action(robot, 'crouch'):
                                actor['crouching'] = True
                        elif action_kind != 'look':
                            play_island_bot_action(robot, action_kind)

    def leave_vehicle_if_needed():
        if not player.isOnVehicle():
            return False
        pick_use = getattr(player, 'pickUse', None)
        commands = getattr(getattr(pick_use, 'im_func', None), 'func_globals', {}).get('serverCmd')
        if commands is not None and hasattr(commands, 'vApplyLeave'):
            try:
                commands.vApplyLeave(None)
                return True
            except Exception:
                log('Local staging vehicle exit failed: %s' % traceback.format_exc())
        return False

    def clear_island_vehicles(point):
        vehicles = state.get('local_vehicles')
        if not isinstance(vehicles, dict):
            return
        for eid in list(vehicles):
            ent = BigWorld.entities.get(eid)
            if ent is None:
                vehicles.pop(eid, None)
                continue
            if any(getattr(ent, 'vPassengers', ()) or ()):
                continue
            if point is None or in_island_bounds(tuple(ent.position), point, padding=80):
                BigWorld.destroyEntity(eid)
                vehicles.pop(eid, None)

    def begin_battle(current, now):
        clear_island(current)
        clear_island_vehicles(current.get('island_position'))
        reset_loadout()
        current.update(phase='deploying', started=now, game_started=clock(),
                       stage_started=now, zone_reveal_at=now + ZONE_REVEAL_DELAY,
                       last_damage=now, last_population=None)
        state['ai_enabled'] = True
        population()
        try:
            start_flight = state['start_transport_flight']
            try:
                transport_started = start_flight(force=True)
            except TypeError:
                transport_started = start_flight()
        except Exception:
            transport_started = False
            log('Local round transport request error: %s' % traceback.format_exc())
        if transport_started:
            flight = state.get('local_flight')
            if flight is not None:
                flight['return_position'] = current['return_checkpoint']
                current['staging_flight_started'] = True
        else:
            # Loading failures must leave the player at the original ground entry.
            state.pop('local_round', None)
            try:
                state['battle_checkpoint'] = current['return_checkpoint']
                state['respawn_local_player']()
            finally:
                state['local_round'] = current
                current['phase'] = 'active'
            log('Local round transport unavailable; starting at ground checkpoint')
        log('Local round departure id=%r phase=%r' % (current['id'], current['phase']))

    def update_island(current, now):
        if 'island_position' not in current:
            site = current.get('island_site', 0)
            arrival = ISLAND_ARRIVALS[site]
            x, _, z = arrival
            deadline = current.setdefault('landing_attempt_until', now + ISLAND_LOAD_TIMEOUT)
            position = tuple(player.position)
            point = None
            if not outside(position, (x, z), 40.0):
                for dx, dz in ISLAND_GROUND_OFFSETS:
                    point = island_floor(player, x + dx, z + dz)
                    if point is not None:
                        break
            if (point is None or abs(position[1] - point[1]) > 0.35
                    or outside(position, (point[0], point[2]), 0.75)):
                if now < deadline:
                    if now >= current.get('island_retry_at', 0):
                        # The physics bridge applies teleports asynchronously.
                        # Keep an arrival request alive until the player reaches dry ground.
                        if point is not None or outside(position, (x, z), 40.0):
                            teleport(point or arrival)
                        current['island_retry_at'] = now + 1
                    return
                if not current.get('island_fallback'):
                    current.update(island_site=(site + 1) % len(ISLAND_ARRIVALS), island_fallback=True)
                    del current['landing_attempt_until']
                    current.pop('island_retry_at', None)
                    log('Local staging terrain unavailable at site=%r; trying the other island' % site)
                    return
                log('Local staging terrain unavailable on both islands; returning to lobby')
                cancel_warmup()
                if current['return_checkpoint'] is not None:
                    teleport(current['return_checkpoint'])
                state['show_local_lobby']()
                return
            if current['return_checkpoint'] is None:
                current['return_checkpoint'] = point
            current.update(island_position=point, departure_at=now + ISLAND_SECONDS)
            current['island_spawn_points'] = island_spawn_points(point, current['id'])
            log('Local staging ready id=%r site=%r position=%r seconds=%r' % (
                current['id'], site, point, ISLAND_SECONDS))
            try:
                populate_island(current)
            except Exception:
                log('Local staging avatars unavailable: %s' % traceback.format_exc())
            try:
                timer = player.showStartTimer
                native_clock = timer.im_func.func_globals['utils'].getNow
                current['island_timer_before'] = getattr(player, 'startTime', None)
                player.startTime = native_clock() + ISLAND_SECONDS
                timer()
            except Exception:
                log('Local staging timer unavailable: %s' % traceback.format_exc())
            return

        point = current['island_position']
        if now < current['departure_at']:
            try:
                if 'island_spawn_points' in current:
                    populate_island(current)
                update_island_people(current, now)
            except Exception:
                if now - current.get('island_ai_error_at', 0) > 5:
                    current['island_ai_error_at'] = now
                    log('Local staging avatars update failed: %s' % traceback.format_exc())
        if player.isOnVehicle():
            leave_vehicle_if_needed()
        elif player.hp <= 0 or player.isDead() or player.position.y < 42.0:
            old_life, old_hp = player.lifeCode, player.hp
            player.hp = player.maxHp
            if player.isDead():
                player.lifeCode = state['battle_alive_code']
                player.set_lifeCode(old_life)
            player.set_hp(old_hp)
            player.tryChangeToNormalMove()
            teleport(current.get('island_checkpoint', point))
        else:
            remember_ground(current, 'island_checkpoint', now)
        if now >= current['departure_at']:
            if player.isOnVehicle():
                deadline = current.setdefault('departure_retry_until', now + 5.0)
                if now < deadline:
                    leave_vehicle_if_needed()
                    return
            player.tryChangeToNormalMove()
            player.ap.resetControl()
            begin_battle(current, now)

    def start(transport=True, total=99):
        if (state.get('local_round') or {}).get('phase') == 'warmup':
            return False
        if (not player.inWorld or player.inParachuting() or player.isOnPlane()
                or getattr(getattr(player, 'moveState', None), 'isClimbState', False)
                or player.isOnVehicle() or state.get('local_flight')):
            return False
        # Temporarily leave the old round so native practice recovery is legal.
        previous = state.pop('local_round', None)
        return_checkpoint = ground_checkpoint() if transport else None
        if not state['respawn_local_player'](relocate=not transport):
            if previous:
                state['local_round'] = previous
            return False
        gameglobal.rds.ui.matchResult.hide()
        clear_zone_ui()
        if getattr(player, 'playerMarkPos', None) is not None:
            player.removeMarkPos()
        clear_enemies()
        reset_loadout()
        # reset_loadout removes the old inventory body/clone; reapply core
        # native ownership first, then this module's local pistol clone.
        apply_core = state.get('apply_local_chip_loadout')
        if callable(apply_core):
            apply_core(player)
        apply_local = state.get('chip_apply_local')
        if callable(apply_local):
            apply_local(player)
        clear_transient = state.get('chip_clear_transient')
        if callable(clear_transient):
            clear_transient()
        old_power = getattr(player, 'power', 0)
        if hasattr(player, 'power'):
            player.power = 0
            player.set_power(old_power)
        state['round_serial'] = state.get('round_serial', 0) + 1
        started = time.time()
        current = {'id': state['round_serial'], 'phase': 'warmup' if transport else 'active',
                   'total': max(1, int(total)), 'spawned': 0, 'nearby_spawned': 0, 'eliminated': 0,
                   'encounter_spawns_initialized': True,
                   'kills': 0, 'damage': 0, 'game_started': clock(),
                   'started': started, 'stage': 0, 'stage_started': started,
                   'circles': new_circles(), 'zone_event': None, 'zone_reveal_at': started + ZONE_REVEAL_DELAY,
                   'last_damage': started, 'last_population': None}
        state['local_round'] = current
        sync_player_kills(0)
        state['ai_enabled'] = not transport
        state.pop('player_respawn_at', None)
        for key in ('ai_gunshot', 'ai_footsteps', 'ai_footstep_sample'):
            state.pop(key, None)
        if transport:
            site = state.get('next_island_site', 0)
            state['next_island_site'] = (site + 1) % len(ISLAND_ARRIVALS)
            current['island_site'] = site
            current['started'] = None
            current['stage_started'] = None
            current['zone_reveal_at'] = None
            current['return_checkpoint'] = return_checkpoint
            sync_population(1)
        else:
            population()
        log('Local round started id=%r total=%r phase=%r' % (
            current['id'], current['total'] + 1, current['phase']))
        return True

    state['start_local_round'] = start

    def update(schedule=True):
        if state.get('round_generation') != generation:
            return
        if state.get('lobby_active'):
            cancel_warmup()
            if schedule:
                BigWorld.callback(0.5, update)
            return
        try:
            current = state.get('local_round')
            now = time.time()
            if current and current['phase'] == 'warmup':
                update_island(current, now)
                return
            if current and current['phase'] in ('deploying', 'active'):
                dead = player.hp <= 0 or player.isDead()
                if dead and current['phase'] == 'deploying':
                    player_defeated('death')
                    return
                if not dead:
                    if (current['phase'] == 'deploying' and not state.get('local_flight')
                            and not player.inParachuting() and not player.isOnPlane()):
                        island = current.get('island_position')
                        if (current.get('staging_flight_started') and island
                                and in_island_bounds(tuple(player.position), island, padding=15)):
                            teleport(current['return_checkpoint'])
                            current.update(phase='active', last_damage=now)
                            log('Local round recovered after transport returned to staging')
                            return
                        current.update(phase='active', last_damage=now)
                        checkpoint = ground_checkpoint()
                        if checkpoint is not None:
                            state['battle_checkpoint'] = checkpoint
                            log('Local round landed id=%r position=%r' % (current['id'], checkpoint))
                        else:
                            log('Local round deployment ended without ground contact id=%r' % current['id'])
                    if current['phase'] == 'active' and not player.isOnVehicle():
                        remember_ground(current, 'respawn_point', now)
                if dead:
                    update_round_respawn(current, now)
                if now >= current.get('zone_reveal_at', 0):
                    stage_index = current['stage']
                    circles = current['circles']
                    stage = circles[stage_index]
                    elapsed = now - current['stage_started']
                    while elapsed >= stage[2] + stage[3] and stage_index + 1 < len(circles):
                        current['stage'] += 1
                        current['stage_started'] += stage[2] + stage[3]
                        stage_index = current['stage']
                        stage = circles[stage_index]
                        elapsed = now - current['stage_started']
                    radius = circle_at(stage, elapsed)
                    current.update(radius=radius, center=center_at(stage, elapsed),
                                   next_center=stage[6], next_radius=stage[1],
                                   zone_shrink_at=current['stage_started'] + stage[2],
                                   zone_stage_ends_at=current['stage_started'] + stage[2] + stage[3])
                    sync_zone(current, stage, elapsed)
                    if current['phase'] != 'active':
                        return
                    # Elapsed ticks are capped so a paused client never receives a
                    # lethal backlog of damage when the window resumes.
                    if now - current['last_damage'] >= 1:
                        current['last_damage'] = now
                        if not dead and outside(tuple(player.position), current['center'], radius):
                            old_hp = player.hp
                            player.hp = max(0, old_hp - stage[4])
                            player.set_hp(old_hp)
                            if player.hp == 0:
                                state['battle_holding'] = player.holdingEquipment
                                old_life = player.lifeCode
                                player.lifeCode = constants.LIFECODE_DEAD
                                player.set_lifeCode(old_life)
                                show_elimination = state.get('show_local_elimination')
                                if show_elimination is not None:
                                    show_elimination(None, player, 'attack_102')
                                player_defeated('safe_zone')
                        for entity_id, info in list(state.get('local_targets', {}).items()):
                            enemy = BigWorld.entities.get(entity_id)
                            robot_position = state.get('get_local_robot_position')
                            position = (robot_position(enemy, info) if enemy is not None and callable(robot_position)
                                        else enemy.position if enemy is not None else ())
                            if (enemy is not None and enemy.hp > 0
                                    and info.get('round_id') == current['id']
                                    and outside(tuple(position), current['center'], radius)):
                                old_hp = enemy.hp
                                enemy.hp = max(0, old_hp - stage[4])
                                enemy.set_hp(old_hp)
                                if enemy.hp == 0:
                                    state['defeat_local_enemy'](entity_id, False)
                    count = current['total'] - current['eliminated']
                    if count != current['last_population']:
                        current['last_population'] = count
                        population()
        except Exception:
            if time.time() - state.get('round_last_error', 0) > 5:
                state['round_last_error'] = time.time()
                log('Local round update failed: %s' % traceback.format_exc())
        finally:
            if schedule:
                BigWorld.callback(0.25, update)

    state['tick_local_round'] = update
    previous_key = player.handleKeyEvent.im_func
    keys = player.setVehiclePhysics.im_func.func_globals['keys']
    round_key = getattr(keys, 'KEY_F10', None)
    island_disabled_keys = tuple(getattr(keys, name) for name in
                                 ('KEY_F6', 'KEY_F7', 'KEY_F8', 'KEY_F9') if hasattr(keys, name))

    def handle_key(owner, is_down, key, mods):
        if (gameglobal.isOffline and key in island_disabled_keys
                and (state.get('local_round') or {}).get('phase') == 'warmup'):
            return True
        if gameglobal.isOffline and round_key is not None and key == round_key:
            if is_down:
                start()
            return True
        return previous_key(owner, is_down, key, mods)

    type(player).handleKeyEvent = handle_key
    BigWorld.callback(0.25, update)
    log('Local solo round ready: F10 start/restart, 100 participants, initial circle at 3m, shrink at 8m, collapse at 20m')
    if state.pop('round_selfcheck_requested', False):
        scope = {}
        execfile('I:/hyxd/hyp/_local_server/verify_offline_round.py', scope)
        BigWorld.callback(2, lambda: scope['run'](state, log))
