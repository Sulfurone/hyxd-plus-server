"""Verify round limits, safe-zone damage, results and restart isolation."""
import importlib.util
import math
from pathlib import Path
import random
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from test_offline_combat import Inventory, Item


class Position:
    x, y, z = 0, 0, 0

    def __iter__(self):
        return iter((self.x, self.y, self.z))


class CircleEffect:
    def __init__(self):
        self.bCEffect = None
        self.fetch = Mock()

    def fetchCallback(self, success):
        return self.fetch(success)


class ResultProxy:
    def __init__(self):
        self.hide, self.show, self.exp = Mock(), Mock(), Mock()
        self.widget = SimpleNamespace(expMc=SimpleNamespace(visible=True))
        self.resultInfo = {}

    def setExpInfo(self, init=1):
        return self.exp(init)


class RoundInventory(Inventory):
    def __init__(self):
        super().__init__()
        self.itemListContainer.itemList = []

    def removeInvItem(self, uid, count):
        it = next(item for item in self.itemListContainer.itemList if item.uuid == uid)
        self.itemListContainer.itemList.remove(it)

    def removeItemInEquipment(self, slot, subslot, *args):
        self.items.pop((slot, subslot))
        self.items.pop((slot, 7), None)


class RoundTests(unittest.TestCase):
    def setUp(self):
        self.inventory = RoundInventory()
        constants = self.inventory.loadAmmo.im_func.func_globals['combatconst']
        constants.SINGLE_EQUIPMENT_ID_PROP_MAP = {53: 'equipBag'}
        constants.HOLDING_EQUIPMENT_NONE = 0
        self.inventory.checkSum = 17
        self.inventory.insertItemToEquipment(Item(1, 10203, 1, {}), 1, 0)
        self.inventory.insertItemToEquipment(Item(2, 30102, 40, {}), 1, 7)
        self.inventory.itemListContainer.itemList.append(Item(3, 30102, 60, {}))
        class Player:
            pass
        self.player = Player()
        self.player.__dict__.update(id=1, gbId=701, spaceID=1, hp=10000, maxHp=10000,
            lifeCode=0, inWorld=True, physique=SimpleNamespace(sex=1),
            position=Position(), holdingEquipment=1, clientEquipsAndInv=self.inventory,
            equipWeapons={1: SimpleNamespace(isGun=True, slotId=1, bulletType=30102)},
            inParachuting=lambda: False, isOnPlane=lambda: False,
            isOnVehicle=lambda: False, isDead=lambda: self.player.lifeCode == 2,
            set_hp=Mock(), set_lifeCode=Mock(), onSyncAliveAvatarCnt=Mock(),
            syncSafeAreaShrinkInfo=Mock(), onLoadAmmo=Mock(), switchHoldingEquip=Mock(),
            updateEquipmentsAndInvData=Mock(), refreshCurrentAmmo=Mock())
        self.player.syncSafeAreaInfo = Mock()
        self.player.syncSafeAreaInfo.im_func = SimpleNamespace(func_globals={
            'utils': SimpleNamespace(getTrueNow=lambda: self.now, getNow=lambda: self.now)})
        self.player.setVehiclePhysics = SimpleNamespace(im_func=SimpleNamespace(
            func_globals={'keys': SimpleNamespace(KEY_F10=10)}))
        self.player.handleKeyEvent = SimpleNamespace(im_func=Mock())
        self.now = 1000.0
        self.engine = SimpleNamespace(entities={}, callback=Mock(), destroyEntity=Mock(),
                                      collide=Mock(return_value=None))
        self.ui = SimpleNamespace(matchResult=ResultProxy(),
            aliveInfo=SimpleNamespace(widget=object(), panel=object(), show=Mock(),
                updateKillInfo=Mock(), updateAliveCnt=Mock()),
            gasStatusBar=SimpleNamespace(reset=Mock(), hide=Mock(), gasCircle=CircleEffect()))
        self.state = {'respawn_local_player': Mock(side_effect=self.recover),
            'refresh_local_inventory': Mock(), 'start_transport_flight': Mock(return_value=True)}
        self.log = Mock()
        modules = {'BigWorld': self.engine, 'gameglobal': SimpleNamespace(
            isOffline=True, rds=SimpleNamespace(ui=self.ui)),
            'Math': SimpleNamespace(Vector3=lambda *p: p),
            'game': SimpleNamespace(getOfflineAvatarInfo=dict)}
        self.player.ap = SimpleNamespace(resetControl=Mock())
        self.player.physics = SimpleNamespace(teleport=Mock())
        self.player.tryChangeToNormalMove = Mock()
        self.player.showStartTimer = Mock()
        self.player.showStartTimer.im_func = self.player.syncSafeAreaInfo.im_func
        self.engine.createEntity = Mock(side_effect=lambda *args: len(self.engine.createEntity.call_args_list) + 19)
        self.module_patch = patch.dict(sys.modules, modules)
        self.module_patch.start()
        self.addCleanup(self.module_patch.stop)
        spec = importlib.util.spec_from_file_location('_round_test',
            Path(__file__).with_name('offline_round.py'))
        self.bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.bridge)
        self.time_patch = patch.object(self.bridge, 'time', SimpleNamespace(time=lambda: self.now))
        self.time_patch.start()
        self.addCleanup(self.time_patch.stop)
        self.bridge.install(self.player, self.state, self.log)

    def recover(self, relocate=True, position=None):
        self.player.hp = 10000
        self.player.lifeCode = 0
        if position is not None:
            self.player.physics.teleport(position)
        return True

    def start(self, **kwargs):
        self.assertTrue(self.state['start_local_round'](transport=False, **kwargs))
        return self.state['local_round']

    def tick(self):
        self.state['tick_local_round'](False)
        for call in self.log.call_args_list:
            self.assertNotIn('failed', call.args[0])

    def test_shrink_interpolation_and_horizontal_distance(self):
        stage = (600, 350, 50, 40, 100, (0, 0), (80, -10))
        self.assertEqual(self.bridge.circle_at(stage, 0), 600)
        self.assertEqual(self.bridge.circle_at(stage, 70), 475)
        self.assertEqual(self.bridge.circle_at(stage, 1000), 350)
        self.assertEqual(self.bridge.center_at(stage, 70), (40, -5))
        self.assertFalse(self.bridge.outside((0, 600, 0), (0, 0), 10))
        self.assertTrue(self.bridge.outside((11, 0, 0), (0, 0), 10))

    def test_native_circle_uses_game_clock_and_shrink_argument_order(self):
        self.state['loot_spatial_grid'] = {(0, 0): [(1, {'position': (500, 25, -800)})]}
        current = self.start()
        outer = math.hypot(4000, 4000)
        self.now += 180
        self.tick()
        self.player.syncSafeAreaInfo.assert_called_once_with((0, 0), outer, (500, -800), 2560, 1480, 1)
        self.now += 435
        self.tick()
        self.player.syncSafeAreaShrinkInfo.assert_called_once_with(
            (0, 0), outer, (500, -800), 2560, (outer - 2560) / 270, 1480, 1750, 1)
        self.assertAlmostEqual(current['radius'], (outer + 2560) / 2)
        self.assertEqual(current['center'], (250, -400))

    def test_circles_use_map_bounds_and_stay_inside_preceding_circle(self):
        land = {(0, 0): [(1, {'position': (1230, 20, 900)}),
                         (2, {'position': (7600, 20, 3900)})]}
        stages = self.bridge.plan_circles((-2000, 3500, 6000, 4000), land, random.Random(1))
        self.assertEqual(stages[0][5], (1000, 1500))
        self.assertEqual(stages[0][6], (1230, 900))
        self.assertEqual(stages[0][1], 1280)
        self.assertEqual(stages[0][0], math.hypot(3000, 2000))
        for outer, inner, _, _, _, center, next_center in stages:
            shift = math.hypot(center[0] - next_center[0], center[1] - next_center[1])
            self.assertLessEqual(shift + inner, outer)
        for previous, following in zip(stages, stages[1:]):
            self.assertEqual((previous[1], previous[6]), (following[0], following[5]))

    def test_last_elimination_wins_exactly_once(self):
        current = self.start(total=2)
        self.state['local_targets'] = {10: {'round_id': current['id']}, 11: {'round_id': current['id']}}
        self.state['on_local_enemy_defeated'](10, True)
        self.assertEqual(current['phase'], 'active')
        self.assertEqual(self.player.killSum, 1)
        self.ui.aliveInfo.updateKillInfo.assert_called_with()
        self.player.onSyncAliveAvatarCnt.assert_called_with(2)
        self.state['on_local_enemy_defeated'](11, False)
        self.assertEqual(current['phase'], 'finished')
        self.assertTrue(current['won'])
        self.assertEqual(current['result']['member'][701]['killSum'], 1)
        self.assertEqual(current['result']['rank'], 1)
        self.assertFalse(self.state['finish_local_round'](False, 'late'))
        self.ui.matchResult.show.assert_called_once()

    def test_missing_normal_round_counter_is_opened(self):
        proxy = self.ui.aliveInfo
        proxy.widget = proxy.panel = None
        self.start()
        proxy.show.assert_called_once_with()
        self.assertEqual(self.player.killSum, 0)
        panel = object()
        proxy.widget = SimpleNamespace(panelMc=SimpleNamespace(normalPanel=panel))
        retry = next(call.args[1] for call in self.engine.callback.call_args_list if call.args[0] == 0.1)
        retry()
        self.assertIs(proxy.panel, panel)
        proxy.updateKillInfo.assert_called_once_with()

    def test_zone_death_respawns_at_last_safe_ground_without_ending_round(self):
        current = self.start()
        current['safe_respawn_point'] = (50, 25, 900)
        current['respawn_point'] = (6000, 25, 0)
        self.player.position.x = 6000
        self.player.hp = 50
        self.now += 180
        self.tick()
        self.assertEqual(self.player.hp, 0)
        self.assertTrue(self.player.isDead())
        self.assertEqual(current['respawn_at'], self.now + 3.0)
        self.assertEqual(current['phase'], 'active')
        self.now += 3
        self.tick()
        self.state['respawn_local_player'].assert_called_with(position=(50, 25, 900))
        self.assertEqual(self.player.hp, self.player.maxHp)
        self.assertEqual(current['deaths'], 1)
        self.assertNotIn('respawn_at', current)
        self.assertNotIn('player_respawn_at', self.state)

    def test_zone_damage_uses_simulation_position_for_culled_bots(self):
        current = self.start(total=2)
        enemy = SimpleNamespace(position=(9000, 0, 0), hp=10000, set_hp=Mock())
        self.engine.entities[10] = enemy
        self.state['local_targets'] = {10: {'round_id': current['id']}}
        self.state['get_local_robot_position'] = Mock(return_value=(0, 0, 0))
        self.now += 180
        self.tick()
        self.assertEqual(enemy.hp, 10000)
        self.assertEqual(current['zone_shrink_at'], current['stage_started'] + current['circles'][0][2])
        self.state['get_local_robot_position'].return_value = (9000, 0, 0)
        self.now += 1
        self.tick()
        self.assertEqual(enemy.hp, 9900)

    def test_final_victory_waits_for_player_to_respawn(self):
        current = self.start(total=1)
        current['respawn_point'] = (50, 25, 900)
        self.player.position.x = 6000
        self.player.hp = 50
        enemy = SimpleNamespace(position=self.player.position, hp=50, set_hp=Mock())
        self.engine.entities[10] = enemy
        self.state['local_targets'] = {10: {'round_id': current['id']}}
        self.state['defeat_local_enemy'] = self.state['on_local_enemy_defeated']
        self.now += 180
        self.tick()
        self.assertEqual(current['eliminated'], 1)
        self.ui.matchResult.show.assert_not_called()
        self.now += 3.0
        self.tick()
        self.assertTrue(current['won'])

    def test_main_island_respawn_uses_local_checkpoint_before_circle_reveal(self):
        current = self.start()
        self.player.position.x, self.player.position.y, self.player.position.z = (1830, 34, -725)
        self.engine.collide.return_value = (SimpleNamespace(y=33.9),)
        self.tick()
        point = (1830, 33.9 + 0.18, -725)
        self.assertEqual(current['respawn_point'], point)
        self.player.hp, self.player.lifeCode = 0, 2
        self.state['on_local_player_defeated']('bullet')
        self.now += 2.75
        self.tick()
        self.state['respawn_local_player'].assert_called_once()
        self.now += 0.25
        self.tick()
        self.state['respawn_local_player'].assert_called_with(position=point)
        self.assertEqual(current['kills'], 0)
        self.assertEqual(current['phase'], 'active')

    def test_round_start_reapplies_core_and_local_chips_before_clearing_transient(self):
        order = []
        self.state['apply_local_chip_loadout'] = lambda player: order.append(('core', player))
        self.state['chip_apply_local'] = lambda player: order.append(('local', player))
        self.state['chip_clear_transient'] = lambda: order.append(('clear',))
        self.start()
        self.assertEqual(order, [('core', self.player), ('local', self.player), ('clear',)])

    def test_round_restart_clears_enemies_and_old_death_timer(self):
        first = self.start()
        first['kills'] = self.player.killSum = 8
        self.engine.entities[10] = object()
        self.state['local_targets'] = {10: {'round_id': first['id']}}
        self.state['player_respawn_at'] = 99
        self.state['finish_local_round'](False, 'test')
        second = self.start()
        self.assertNotEqual(first['id'], second['id'])
        self.engine.destroyEntity.assert_called_once_with(10)
        self.assertEqual(second['eliminated'], 0)
        self.assertEqual(self.player.killSum, 0)
        self.assertEqual(self.state['local_targets'], {})
        self.assertNotIn('player_respawn_at', self.state)

    def test_island_countdown_and_circle_timing_through_deployment(self):
        self.state['start_transport_flight'].side_effect = lambda: self.state.update(
            local_flight={'phase': 'loading', 'route': {'duration': 200}}) or True
        self.assertTrue(self.state['start_local_round']())
        current = self.state['local_round']
        self.tick()
        self.assertEqual(current['phase'], 'warmup')
        self.assertIsNone(current['zone_reveal_at'])
        self.player.physics.teleport.assert_called_once_with(self.bridge.ISLAND_ARRIVALS[0])
        self.now += 2
        floor = self.bridge.ISLAND_ARRIVALS[0]
        self.player.position.x, self.player.position.y, self.player.position.z = floor
        with patch.object(self.bridge, 'island_floor', side_effect=lambda p, x, z: (x, floor[1], z)):
            self.tick()
            self.assertEqual(len(current['island_people']), self.bridge.ISLAND_SPAWN_BATCH)
            while 'island_spawn_points' in current:
                self.tick()
        self.player.showStartTimer.assert_called_once()
        self.assertEqual(current['departure_at'], self.now + 60)
        self.assertEqual(self.player.startTime, self.now + 60)
        self.assertEqual(len(current['island_people']), current['total'])
        self.player.onSyncAliveAvatarCnt.assert_called_with(100)
        self.assertFalse(self.state['ai_enabled'])
        self.assertEqual(self.state.get('local_targets', {}), {})
        self.engine.entities.update((i, object()) for i in current['island_people'])
        self.now += self.bridge.ISLAND_SECONDS - 1
        self.tick()
        self.state['start_transport_flight'].assert_not_called()
        self.now += 1
        departure = self.now
        self.tick()
        self.assertEqual(self.engine.destroyEntity.call_count, current['total'])
        self.assertEqual(current['started'], departure)
        self.assertIsNone(self.player.startTime)
        self.player.syncSafeAreaInfo.assert_not_called()
        self.state['local_flight']['phase'] = 'onboard'
        self.now += 179
        self.player.position.x = 6000
        self.tick()
        self.assertEqual(current['phase'], 'deploying')
        self.assertEqual(self.player.hp, 10000)
        self.player.syncSafeAreaInfo.assert_not_called()
        self.now += 1
        self.tick()
        self.assertEqual(current['phase'], 'deploying')
        self.assertEqual(self.player.hp, 10000)
        self.player.syncSafeAreaInfo.assert_called_once()
        self.assertEqual(self.player.syncSafeAreaInfo.call_args.args[-2], departure + 480)
        del self.state['local_flight']
        self.player.position.x = 1800
        self.tick()
        self.assertEqual(current['phase'], 'active')
        self.assertEqual(current['stage_started'], departure)
        self.player.syncSafeAreaInfo.assert_called_once()
        self.now += 299
        self.tick()
        self.player.syncSafeAreaShrinkInfo.assert_not_called()
        self.now += 1
        self.tick()
        self.player.syncSafeAreaShrinkInfo.assert_called_once()

    def test_lobby_cancels_staging_and_purges_waiting_avatars(self):
        self.assertTrue(self.state['start_local_round']())
        self.state['local_round']['island_people'] = [31]
        self.engine.entities[31] = object()
        self.state['lobby_active'] = True
        self.now += 60
        self.tick()
        self.engine.destroyEntity.assert_called_once_with(31)
        self.assertNotIn('local_round', self.state)
        self.state['start_transport_flight'].assert_not_called()

    def test_staging_timeout_returns_to_lobby_without_boarding(self):
        self.state['battle_checkpoint'] = (10, 1100, 20)
        self.state['show_local_lobby'] = Mock(return_value=True)
        self.assertTrue(self.state['start_local_round']())
        self.state['respawn_local_player'].assert_called_once_with(relocate=False)
        self.tick()
        self.now += self.bridge.ISLAND_LOAD_TIMEOUT
        with patch.object(self.bridge, 'island_floor', return_value=None):
            self.tick()
            self.state['start_transport_flight'].assert_not_called()
            self.assertEqual(self.state['local_round']['island_site'], 1)
            self.tick()
            self.player.physics.teleport.assert_called_with(self.bridge.ISLAND_ARRIVALS[1])
            self.now += self.bridge.ISLAND_LOAD_TIMEOUT
            self.tick()
        self.assertEqual(self.player.physics.teleport.call_count, 2)
        self.state['start_transport_flight'].assert_not_called()
        self.state['show_local_lobby'].assert_called_once()
        self.player.showStartTimer.assert_not_called()
        self.assertNotIn('local_round', self.state)

    def test_staging_retries_and_waits_until_player_reaches_the_floor(self):
        self.assertTrue(self.state['start_local_round']())
        self.tick()
        arrival = self.bridge.ISLAND_ARRIVALS[0]
        x, _, z = arrival
        self.player.position.x, self.player.position.y, self.player.position.z = arrival
        with patch.object(self.bridge, 'island_floor', side_effect=lambda p, x, z: (x, 57.6, z)):
            self.now += 1
            self.tick()
            self.player.physics.teleport.assert_called_with((x, 57.6, z))
            self.player.showStartTimer.assert_not_called()
            self.now += 1
            self.tick()
            self.assertEqual(self.player.physics.teleport.call_count, 3)
            self.player.position.y = 57.44
            self.tick()
        self.player.showStartTimer.assert_called_once_with()
        self.assertEqual(self.state['local_round']['departure_at'], self.now + 60)

    def test_deployment_exit_does_not_record_an_airborne_checkpoint(self):
        previous = (10, 60, 20)
        self.state['battle_checkpoint'] = previous
        current = self.start()
        current['phase'] = 'deploying'
        self.player.position.y = 1149
        self.tick()
        self.assertEqual(self.state['battle_checkpoint'], previous)

    def test_transport_rounds_rotate_sites_and_populate_each_island(self):
        self.start()  # Direct ground starts do not advance the island selection.
        for site in (0, 1, 0):
            with self.subTest(site=site):
                self.assertTrue(self.state['start_local_round'](total=8))
                current = self.state['local_round']
                self.tick()
                arrival = self.bridge.ISLAND_ARRIVALS[site]
                self.player.physics.teleport.assert_called_with(arrival)
                self.player.position.x, self.player.position.y, self.player.position.z = arrival
                self.engine.createEntity.reset_mock()
                with patch.object(self.bridge, 'island_floor',
                                  side_effect=lambda p, x, z: (x, arrival[1], z)):
                    self.tick()
                    while 'island_spawn_points' in current:
                        self.tick()
                self.assertEqual(current['island_position'], arrival)
                self.assertEqual(len(current['island_people']), 8)
                positions = [call.args[3] for call in self.engine.createEntity.call_args_list]
                for call in self.engine.createEntity.call_args_list:
                    self.assertEqual(call.args[0], 'AvatarRobot')
                    self.assertTrue(self.bridge.in_island_bounds(call.args[3], arrival))
                self.assertGreater(max(math.dist(point, arrival) for point in positions), 150)
                self.assertTrue(all(math.dist(point, other) >= 20
                                    for index, point in enumerate(positions) for other in positions[:index]))
                self.assertTrue(self.state['cancel_local_warmup']())

    def test_warmup_allows_exploring_and_respawning_on_upper_shore(self):
        self.assertTrue(self.state['start_local_round'](total=8))
        current = self.state['local_round']
        self.tick()
        x, y, z = self.bridge.ISLAND_ARRIVALS[0]
        self.player.position.x, self.player.position.y, self.player.position.z = (x, y, z)
        with patch.object(self.bridge, 'island_floor', side_effect=lambda p, x, z: (x, y, z)):
            self.tick()
            while 'island_spawn_points' in current:
                self.tick()
        self.player.physics.teleport.reset_mock()
        self.player.position.x, self.player.position.y, self.player.position.z = (x + 180, 82, z + 260)
        self.engine.collide.return_value = (SimpleNamespace(y=81.9),)
        self.now += 1
        self.tick()
        self.player.physics.teleport.assert_not_called()
        self.state['battle_alive_code'] = 0
        self.player.hp, self.player.lifeCode = 0, 2
        self.tick()
        self.player.physics.teleport.assert_called_once_with((x + 180, 81.9 + 0.18, z + 260))
        self.assertFalse(self.player.isDead())
        self.assertEqual(current['phase'], 'warmup')

    def test_late_enemy_death_from_old_round_is_ignored(self):
        current = self.start()
        self.state['local_targets'] = {10: {'round_id': current['id'] - 1}}
        self.state['on_local_enemy_defeated'](10, True)
        self.assertEqual(current['eliminated'], 0)

    def test_round_starts_unarmed_and_restarts_with_only_a_basic_backpack(self):
        self.start()
        self.assertEqual(self.player.clientEquipsAndInv.itemListContainer.itemList, [])
        self.assertIsNone(self.player.clientEquipsAndInv.getItemInEquipment(1, 0))
        self.assertIsNone(self.player.clientEquipsAndInv.getItemInEquipment(1, 7))
        self.assertEqual(self.player.clientEquipsAndInv.getItemInEquipment(53, 0).itemId, 70101)
        self.inventory.insertItemToEquipment(Item(5, 10203, 1, {}), 1, 0)
        self.start()
        self.assertIsNone(self.player.clientEquipsAndInv.getItemInEquipment(1, 0))
        self.assertEqual(self.state['local_round']['total'], 99)

    def test_damage_backlog_is_capped_after_window_pause(self):
        self.start()
        self.player.position.x = 6000
        self.now += 180
        self.tick()
        self.assertEqual(self.player.hp, 9900)

    def test_effect_fetch_after_reset_does_not_touch_destroyed_effect(self):
        circle = self.ui.gasStatusBar.gasCircle
        circle.fetchCallback(True)
        circle.fetch.assert_not_called()
        circle.bCEffect = object()
        circle.fetchCallback(True)
        circle.fetch.assert_called_once_with(True)

    def test_local_result_has_statistics_without_online_progression(self):
        current = self.start()
        self.state['finish_local_round'](True, 'test')
        proxy = self.ui.matchResult
        proxy.resultInfo = current['result']
        proxy.setExpInfo()
        self.assertFalse(proxy.widget.expMc.visible)
        proxy.exp.assert_not_called()
        self.assertEqual(self.player.lv, 1)
        self.assertEqual(self.player.expLimitOfDaily, 0)

    def test_other_result_keeps_original_progression_callback(self):
        self.ui.matchResult.setExpInfo(0)
        self.ui.matchResult.exp.assert_called_once_with(0)

    def test_each_stage_reaches_its_next_radius_and_final_circle_closes(self):
        current = self.start()
        stages = current['circles']
        duration = sum(stage[2] + stage[3] for stage in stages)
        self.assertEqual(duration, 20 * 60)
        for stage in stages:
            self.assertEqual(self.bridge.circle_at(stage, stage[2] + stage[3]), stage[1])
            self.assertEqual(self.bridge.center_at(stage, stage[2] + stage[3]), stage[6])
        self.now += duration + 1
        self.tick()
        self.assertEqual(current['radius'], 0)
        self.assertEqual(self.player.syncSafeAreaShrinkInfo.call_args.args[-1], len(stages))

    def test_airborne_restart_does_not_replace_current_round_or_inventory(self):
        current = self.start()
        inventory = self.player.clientEquipsAndInv
        self.player.inParachuting = lambda: True
        self.assertFalse(self.state['start_local_round']())
        self.assertIs(self.state['local_round'], current)
        self.assertIs(self.player.clientEquipsAndInv, inventory)

    def test_reset_loadout_clears_phantom_visual_equipment_when_slot_empty(self):
        constants = self.inventory.loadAmmo.im_func.func_globals['combatconst']
        constants.COMBINED_EQUIPMENT_ID_PROP_MAP = {1: 'equipMain', 4: 'equipLeft'}
        constants.SINGLE_EQUIPMENT_ID_PROP_MAP = {50: 'equipHead', 53: 'equipBag', 57: 'equipShirt'}
        self.player.battleAspect = SimpleNamespace(
            equipMain=[0], equipLeft=[10501, 0], equipHead=81000, equipBag=70101, equipShirt=84401)
        self.state['refresh_local_inventory'].reset_mock()
        self.start()
        refreshed_slots = [call.args[1] for call in self.state['refresh_local_inventory'].call_args_list
                           if len(call.args) > 1]
        self.assertIn(4, refreshed_slots)
        self.assertIn(50, refreshed_slots)
        self.assertNotIn(57, refreshed_slots)

    def test_staging_departure_forces_transport_boarding_and_exits_vehicle(self):
        board_calls = []
        self.state['start_transport_flight'] = Mock(side_effect=lambda force=False: (
            board_calls.append(force) or self.state.update(
                local_flight={'phase': 'loading', 'route': {'duration': 200}}) or True))
        on_vehicle = [False]
        self.player.isOnVehicle = lambda: on_vehicle[0]
        left_vehicle = []

        def fake_leave(_):
            left_vehicle.append(True)
            on_vehicle[0] = False

        self.player.pickUse = SimpleNamespace(im_func=SimpleNamespace(
            func_globals={'serverCmd': SimpleNamespace(vApplyLeave=fake_leave)}))

        self.assertTrue(self.state['start_local_round']())
        current = self.state['local_round']
        self.tick()
        floor = self.bridge.ISLAND_ARRIVALS[0]
        self.player.position.x, self.player.position.y, self.player.position.z = floor
        with patch.object(self.bridge, 'island_floor', side_effect=lambda p, x, z: (x, floor[1], z)):
            self.tick()

        # Simulate player somehow inside a vehicle whose exit completes asynchronously
        on_vehicle[0] = True
        pending_leave = []

        def async_leave(_):
            pending_leave.append(True)

        self.player.pickUse = SimpleNamespace(im_func=SimpleNamespace(
            func_globals={'serverCmd': SimpleNamespace(vApplyLeave=async_leave)}))
        self.now += self.bridge.ISLAND_SECONDS
        self.tick()
        self.assertGreaterEqual(len(pending_leave), 1)
        self.assertEqual(current['phase'], 'warmup')
        self.assertEqual(board_calls, [])

        # Next tick after vehicle exit completes boards the transport plane with force=True
        on_vehicle[0] = False
        self.now += 0.25
        self.tick()
        self.assertEqual(board_calls, [True])
        self.assertEqual(current['phase'], 'deploying')
        self.assertTrue(current.get('staging_flight_started'))

    def test_island_bots_move_and_perform_warmup_actions_then_clean_up(self):
        class Matrix:
            def __init__(self):
                self.yaw = 0.0
                self.translation = None

            def setRotateY(self, yaw):
                self.yaw = yaw

        sys.modules['Math'].Matrix = Matrix
        self.assertTrue(self.state['start_local_round'](total=8))
        current = self.state['local_round']
        self.tick()
        floor = self.bridge.ISLAND_ARRIVALS[0]
        self.player.position.x, self.player.position.y, self.player.position.z = floor
        with patch.object(self.bridge, 'island_floor', side_effect=lambda p, x, z: (x, floor[1], z)):
            self.tick()

        actions_called = []
        robots = []
        for idx, eid in enumerate(current['island_people']):
            start = (floor[0] + 10.0 + idx * 2.0, floor[1], floor[2] + 5.0)
            robot = SimpleNamespace(
                id=eid, inWorld=True, yaw=0.0, holdingEquipment=0, fireTarget=0, isBindedHere=False,
                position=start, model=SimpleNamespace(sources=('char/body.model',)),
                am=SimpleNamespace(matchActualMovement=False),
                filter=SimpleNamespace(followTarget=None), moveState=object(),
                playNoMoveJumpAction=lambda e=eid: actions_called.append((e, 'jump')),
                playMoveJumpStartAction=lambda e=eid: actions_called.append((e, 'move_jump')),
                playEmptyAttackAction=lambda e=eid: actions_called.append((e, 'punch')),
                playPickAction=lambda e=eid: actions_called.append((e, 'pick')),
                playTranToCrouchAction=lambda old, cb, e=eid: actions_called.append((e, 'crouch')),
                playTranToIdleAction=lambda old, cb, e=eid: actions_called.append((e, 'stand')),
            )
            self.engine.entities[eid] = robot
            robots.append((robot, start))

        def fake_collide(space_id, start, end):
            # Horizontal wall checks keep y equal; vertical ground checks drop y.
            if abs(start[1] - end[1]) < 0.01:
                return None
            return (SimpleNamespace(x=end[0], y=floor[1], z=end[2]),)

        self.engine.collide.side_effect = fake_collide
        with patch.object(self.bridge, 'island_floor', side_effect=lambda p, x, z: (x, floor[1], z)):
            for _ in range(30):
                self.now += 0.25
                self.tick()
                step_cbs = [call.args[1] for call in self.engine.callback.call_args_list if call.args[0] == 0.0]
                if step_cbs:
                    self.now += 0.10
                    step_cbs[-1]()
                for robot, _ in robots:
                    if robot.filter.followTarget is not None and robot.filter.followTarget.translation is not None:
                        robot.position = robot.filter.followTarget.translation

        moved = [r for r, start in robots if r.position != start]
        self.assertGreater(len(moved), 0)
        self.assertTrue(all(r.am.matchActualMovement for r, _ in robots))
        self.assertGreater(len(actions_called), 0)
        self.assertTrue(all(r.fireTarget == 0 for r, _ in robots))

        # Departure cleans up island_actors and destroys all island bots.
        self.now = current['departure_at']
        self.tick()
        self.assertNotIn('island_actors', current)
        self.assertEqual(self.engine.destroyEntity.call_count, len(robots))


if __name__ == '__main__':
    unittest.main()
