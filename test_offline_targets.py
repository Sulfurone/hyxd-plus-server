"""Keep the finite enemy budget correct across loading, cleanup and restarts."""
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from test_offline_ai import Vector


class TargetTests(unittest.TestCase):
    def setUp(self):
        self.pending, self.entities = [], {}
        self.owner = SimpleNamespace(id=1, inWorld=True, spaceID=1, position=Vector(0, 0, 0))
        self.engine = SimpleNamespace(player=lambda: self.owner, entities=self.entities,
            callback=lambda delay, fn: self.pending.append(fn),
            dcursor=lambda: SimpleNamespace(yaw=0), createEntity=Mock(side_effect=self.create),
            destroyEntity=Mock(), collide=self.collide)
        self.state = {'local_enemy_count': 2, 'local_round': {
            'id': 1, 'phase': 'active', 'spawned': 0, 'total': 1}}
        self.log = Mock()
        self.module_patch = patch.dict(sys.modules, {
            'BigWorld': self.engine, 'Math': SimpleNamespace(Vector3=Vector),
            'PhysX': Mock(), 'game': SimpleNamespace(getOfflineAvatarInfo=lambda: {})})
        self.module_patch.start()
        self.addCleanup(self.module_patch.stop)
        spec = importlib.util.spec_from_file_location('_targets_test',
            Path(__file__).with_name('offline_targets.py'))
        self.bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.bridge)
        self.now = 1000.0
        self.bridge.time = SimpleNamespace(time=lambda: self.now)

    def collide(self, space, start, end):
        return (Vector(start[0], 0, start[2]),) if start[1] == 2 else None

    def create(self, name, space, vehicle, position, rotation, props):
        entity_id = len(self.entities) + 10
        self.entities[entity_id] = SimpleNamespace(position=position, hp=10000,
            model=SimpleNamespace(sources=('original.model',)))
        return entity_id

    def install(self):
        self.now += 2.0
        self.bridge.install(self.owner, self.state, self.log)

    def test_successful_creation_spends_one_finite_slot(self):
        self.install()
        self.pending.pop(0)()
        self.assertEqual(self.state['local_round']['spawned'], 1)
        self.assertEqual(self.state['local_targets'][10]['round_id'], 1)
        self.install()
        self.engine.createEntity.assert_called_once()

    def test_finished_round_does_not_repopulate(self):
        self.state['local_round']['phase'] = 'finished'
        self.install()
        self.assertEqual(self.pending, [])

    def test_restart_cancels_old_pending_spawn(self):
        self.install()
        self.state['local_round'] = dict(self.state['local_round'], id=2)
        self.pending.pop(0)()
        self.engine.createEntity.assert_not_called()

    def test_round_preserves_distant_living_enemy_and_budget(self):
        self.state['local_round']['total'] = 2
        self.entities[10] = SimpleNamespace(position=Vector(500, 0, 0), hp=3000)
        self.state['local_targets'] = {10: {'native_health_initialized': True}}
        self.install()
        self.engine.destroyEntity.assert_not_called()
        self.assertEqual(self.entities[10].hp, 3000)

    def test_missing_body_releases_budget_for_replacement(self):
        self.install()
        self.pending.pop(0)()
        del self.entities[10]
        self.pending.pop(0)()
        self.assertEqual(self.state['local_round']['spawned'], 0)
        self.assertEqual(self.state['local_targets'], {})

    def test_finished_round_cancels_queued_creation(self):
        self.install()
        self.state['local_round']['phase'] = 'finished'
        self.pending.pop(0)()
        self.engine.createEntity.assert_not_called()

    def test_missing_ready_enemy_releases_exhausted_budget(self):
        self.state['local_round']['spawned'] = 1
        self.state['local_targets'] = {10: {'ready': True}}
        self.install()
        self.assertEqual(self.state['local_round']['spawned'], 0)
        self.assertEqual(self.state['local_targets'], {})
        self.assertEqual(len(self.pending), 1)

    def test_flight_reserves_slots_for_nearby_opponents_after_landing(self):
        current = self.state['local_round']
        current.update(phase='deploying', total=99, spawned=95)
        self.state['loot_spatial_grid'] = {(10, 10): [(1, {'position': (1000, 0, 1000)})]}
        self.install()
        self.assertFalse(self.pending)

        current['phase'] = 'active'
        self.install()
        self.pending.pop(0)()
        self.assertEqual(current['spawned'], 96)
        self.assertTrue(self.state['local_targets'][10]['nearby_spawn'])
        self.assertLessEqual(self.entities[10].position.x ** 2 + self.entities[10].position.z ** 2, 110 ** 2)

    def test_round_spawns_are_paced_and_nearby_spawns_have_longer_cooldown(self):
        self.state['local_round']['total'] = 99
        self.state['loot_spatial_grid'] = {(9, 9): [(1, {'position': (1000, 0, 1000)})]}
        self.install()
        self.pending.pop(0)()
        current = self.state['local_round']
        self.assertEqual(current['next_target_spawn_at'], self.now + 1.5)
        self.assertEqual(current['next_nearby_spawn_at'], self.now + 12.0)
        self.pending.clear()
        self.bridge.install(self.owner, self.state, self.log)
        self.assertEqual(self.pending, [])
        self.install()
        self.pending.pop(0)()
        self.assertEqual(current['spawned'], 2)
        self.assertEqual(current['nearby_spawned'], 1)

    def test_quiet_round_reuses_untouched_distant_bot_without_changing_population(self):
        from test_offline_ai import Matrix
        current = self.state['local_round']
        current.update(total=2, spawned=2, encounter_spawns_initialized=True)
        self.state['loot_spatial_grid'] = {(9, 9): [(1, {'position': (1000, 0, 1000)})]}
        sys.modules['Math'].Matrix = Matrix
        bot = SimpleNamespace(inWorld=True, hp=10000, fireTarget=0, yaw=0,
                              position=Vector(800, 0, 0), filter=SimpleNamespace(followTarget=None))
        wounded = SimpleNamespace(inWorld=True, hp=5000, fireTarget=0, position=Vector(900, 0, 0))
        self.entities.update({10: bot, 11: wounded})
        self.state['local_targets'] = {
            10: {'ready': True, 'round_id': 1, 'native_health_initialized': True,
                 'hunt_point': (300, 400), 'hunt_refresh_at': 2000,
                 'patrol_point': (300, 400), 'patrol_until': 2000},
            11: {'ready': True, 'round_id': 1, 'native_health_initialized': True}}
        self.install()
        self.assertIsNotNone(bot.filter.followTarget)
        self.assertLess(abs(bot.filter.followTarget.translation.x), 110)
        self.assertEqual(current['spawned'], 2)
        self.assertNotIn('hunt_refresh_at', self.state['local_targets'][10])
        self.assertNotIn('patrol_until', self.state['local_targets'][10])
        self.engine.createEntity.assert_not_called()
        self.engine.destroyEntity.assert_not_called()
        previous = bot.filter.followTarget.translation
        self.install()
        self.assertIs(bot.filter.followTarget.translation, previous)

    def test_existing_round_recovers_slots_from_untouched_distant_bots(self):
        current = self.state['local_round']
        current.update(total=2, spawned=2)
        self.state['loot_spatial_grid'] = {(9, 9): [(1, {'position': (1000, 0, 1000)})]}
        self.state['local_targets'] = {10: {'ready': True, 'native_health_initialized': True},
                                       11: {'ready': True, 'native_health_initialized': True}}
        self.entities[10] = SimpleNamespace(position=Vector(800, 0, 0), hp=10000)
        self.entities[11] = SimpleNamespace(position=Vector(900, 0, 0), hp=3000, maxHp=10000)
        self.engine.destroyEntity.side_effect = lambda eid: self.entities.pop(eid)

        self.install()
        self.engine.destroyEntity.assert_called_once_with(10)
        self.assertEqual(current['spawned'], 1)
        self.assertIn(11, self.state['local_targets'])

    def test_rooftop_player_can_spawn_enemy_on_visible_ground_below(self):
        self.owner.position.y = 25
        def collision(space, start, end):
            vertical = start[0] == end[0] and start[2] == end[2]
            if vertical and end[1] <= 0 <= start[1]:
                return (Vector(start[0], 0, start[2]),)
            return None
        self.engine.collide = collision
        self.install()
        self.pending.pop(0)()
        self.assertEqual(self.entities[10].position.y, 0.02)
        self.assertEqual(self.state['local_round']['spawned'], 1)

    def test_obscured_ground_does_not_stall_finite_round_forever(self):
        def collision(space, start, end):
            if start[0] == end[0] and start[2] == end[2]:
                return (Vector(start[0], 0, start[2]),)
            return (Vector(1, 1, 1),)
        self.engine.collide = collision
        self.install()
        self.pending.pop(0)()
        self.assertEqual(self.state['local_round']['spawned'], 1)


if __name__ == '__main__':
    unittest.main()
