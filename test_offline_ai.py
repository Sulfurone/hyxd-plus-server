"""Exercise local damage and native robot callback adapters."""
import ast
import math
from pathlib import Path
import random
import time
import traceback
import copy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


class Vector:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z

    def __iter__(self):
        return iter((self.x, self.y, self.z))

    def __sub__(self, other):
        return Vector(self.x - other.x, self.y - other.y, self.z - other.z)


class Matrix:
    def setRotateY(self, yaw):
        self.yaw = yaw
        self.translation = Vector(0, 0, 0)


class AITests(unittest.TestCase):
    def setUp(self):
        tree = ast.parse(Path(__file__).with_name('offline_ai.py').read_text())
        install = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'install')
        helpers = [n for n in tree.body if isinstance(n, ast.Assign)
                   or isinstance(n, ast.FunctionDef) and n.name in
                   ('damage_after_armor', 'lerp_angle', 'play_bot_action', 'zone_run_heading', 'crowd_cell', 'crowded_step')]
        functions = helpers + [n for n in install.body if isinstance(n, ast.FunctionDef)]
        self.owner = SimpleNamespace(id=77, spaceID=1, hp=10000, maxHp=10000, lifeCode=0,
            equipWeapons={}, holdingEquipment=1,
            inWorld=True, inParachuting=lambda: False, isOnPlane=lambda: False,
            isOnVehicle=lambda: False, position=Vector(0, 0, 0),
            set_hp=Mock(), set_lifeCode=Mock(), playBeHittedEffect=Mock(),
            tryChangeToNormalMove=Mock(), ap=SimpleNamespace(resetControl=Mock()),
            physics=SimpleNamespace(teleport=Mock()))
        self.owner.isDead = lambda: self.owner.lifeCode == 3
        self.inventory = SimpleNamespace(getHeadDamageReduce=lambda: (0.5, 9000, (1, 2)),
            getBodyDamageReduce=lambda: (0.3, 10000, (5, 6, 9)),
            reduceEquipDuration=Mock(), checkSum=123)
        self.owner.clientEquipsAndInv = self.inventory
        self.owner.updateEquipmentsAndInvData = Mock()
        info = {'ai_ready': True, 'ready': True, 'motion_matrix': Matrix(), 'ammo': 5}
        self.state = {'ai_generation': 1, 'ai_enabled': True, 'local_targets': {42: info},
            'battle_alive_code': 0, 'battle_deaths': 0, 'battle_checkpoint': (1, 0, 1),
            'last_ai_spawn_check': time.time(), 'checkpoint_updated': time.time()}
        class Gun:
            @property
            def bulletCnt(gun):
                return info['ammo']
            def getItemData(gun):
                return {'hitDamage': 4200, 'partDamage': {1: 2.4, 5: 1, 7: 0.45}}
        self.gun = Gun()
        self.robot = SimpleNamespace(id=42, hp=10000, inWorld=True,
            getActivedWeapon=lambda: self.gun, position=Vector(0, 0, 10),
            onClientAIFireTimerRobot=Mock())
        self.engine = SimpleNamespace(player=lambda: self.owner,
            entities={42: self.robot}, callback=Mock(), collide=Mock(return_value=None))
        self.online_hit = Mock()
        globals_dict = {'gametypes': SimpleNamespace(RIGIDBODY_NODE_NAME_DICT={
            'head': 1, 'spine': 10, 'arm': 7}), 'utils': SimpleNamespace(
                setHitId=lambda part, front: part << 5,
                getHitId=lambda encoded: 5 if encoded >> 5 == 10 else encoded >> 5)}
        self.original_hit = SimpleNamespace(im_func=SimpleNamespace(func_globals=globals_dict))
        class CallableNative:
            im_func = self.original_hit.im_func
            def __call__(native, *args):
                return self.online_hit(*args)
        self.globals = SimpleNamespace(isOffline=True, rds=SimpleNamespace(
            ui=SimpleNamespace(pressKeyF=SimpleNamespace(show=Mock()))))
        self.scope = dict(BigWorld=self.engine, gameglobal=self.globals,
            Math=SimpleNamespace(Vector3=Vector), state=self.state,
            constants=SimpleNamespace(EQUIPMENT_SLOT_ID_HEAD=51, EQUIPMENT_SLOT_ID_VEST=52, LIFECODE_DEAD=3),
            original_hit=CallableNative(), original_begin=Mock(), original_awareness=Mock(),
            original_hurt=Mock(), original_dead_ragdoll=Mock(), original_corpse_hit=Mock(), log=Mock(),
            math=math, random=random, time=time, traceback=traceback, generation=1,
            spawn_target=Mock(), ground_heights={})
        exec(compile(ast.Module(body=functions, type_ignores=[]), 'ai_adapter', 'exec'), self.scope)

    def hit(self, node='spine', target=77):
        return self.scope['hit'](self.robot, (), (), (), target, node, '', 0, False)

    def test_native_body_codes_map_to_weapon_damage_and_armor(self):
        self.assertTrue(self.hit())
        self.assertEqual(self.owner.hp, 7060)
        self.inventory.reduceEquipDuration.assert_called_once_with(52, 2940, False)

    def add_rival(self):
        rival = copy.copy(self.robot)
        rival.id, rival.position = 43, Vector(4, 0, 12)
        rival.set_hp = Mock()
        rival.onClientAIFireTimerRobot = Mock()
        self.engine.entities[43] = rival
        self.state['local_targets'][42]['round_id'] = 1
        self.state['local_targets'][43] = {
            'round_id': 1, 'ready': True, 'ai_ready': True, 'motion_matrix': Matrix(), 'ammo': 5}
        self.state['local_round'] = {'id': 1, 'phase': 'active'}
        return rival

    def test_native_robot_hit_damages_rival_and_uses_uncredited_elimination(self):
        rival = self.add_rival()
        self.gun.id = 10203
        self.state['defeat_local_enemy'] = Mock()
        self.assertTrue(self.hit(target=43))
        self.assertEqual(rival.hp, 5800)
        self.assertEqual(self.owner.hp, 10000)
        rival.hp = 1000
        self.assertTrue(self.hit(target=43))
        self.state['defeat_local_enemy'].assert_called_once_with(
            43, False, weapon_id=10203, headshot=False, attacker=self.robot)
        self.assertFalse(self.hit(target=43))
        self.assertEqual(self.state['local_targets'][43]['rival_id'], 42)
        self.assertNotIn('battle_kills', self.state)

    def test_bot_duel_prefers_visible_nearby_enemy_and_continues_during_player_vehicle_use(self):
        rival = self.add_rival()
        self.owner.position = Vector(140, 0, 0)
        self.owner.isOnVehicle = lambda: True
        self.scope['update']()
        self.robot.onClientAIFireTimerRobot.assert_called_once_with(rival, 0.15)
        rival.onClientAIFireTimerRobot.assert_called_once_with(self.robot, 0.15)
        self.assertEqual(self.robot.fireTarget, 43)
        self.assertEqual(rival.fireTarget, 42)

    def test_cover_blocks_robot_duel_and_warmup_has_no_bot_damage(self):
        rival = self.add_rival()
        self.owner.position = Vector(140, 0, 0)
        self.engine.collide.return_value = object()
        self.scope['update']()
        self.robot.onClientAIFireTimerRobot.assert_not_called()
        rival.onClientAIFireTimerRobot.assert_not_called()
        self.state['local_round']['phase'] = 'warmup'
        self.assertFalse(self.hit(target=43))
        self.assertEqual(rival.hp, 10000)

    def test_running_bot_keeps_moving_toward_safe_zone_while_firing_at_rival(self):
        rival = self.add_rival()
        self.owner.position = Vector(140, 0, 0)
        self.engine.collide.side_effect = lambda space, start, end: (
            (Vector(end[0], 0, end[2]),) if start[0] == end[0] and start[2] == end[2] else None)
        self.state['local_round'].update(center=(1000, 0), radius=100)
        self.scope['update']()
        info = self.state['local_targets'][42]
        self.assertTrue(info['zone_running'])
        self.assertGreater(info['lerp_to'][0], self.robot.position.x)
        self.robot.onClientAIFireTimerRobot.assert_called_once_with(rival, 0.15)

    def test_unprotected_limb_does_not_spend_vest_durability(self):
        self.hit('arm')
        self.assertEqual(self.owner.hp, 8110)
        self.inventory.reduceEquipDuration.assert_not_called()

    def test_late_hits_do_not_animate_a_local_corpse_or_damage_player(self):
        self.state['local_targets'][42]['defeated'] = True
        self.scope['dead_ragdoll'](self.robot)
        self.scope['corpse_hit'](self.robot, (), 10203)
        self.scope['begin_fire'](self.robot, 0, (), (), 1)
        self.assertFalse(self.hit())
        self.scope['original_dead_ragdoll'].assert_not_called()
        self.scope['original_corpse_hit'].assert_not_called()
        self.assertEqual(self.owner.hp, 10000)
        self.globals.isOffline = False
        self.scope['dead_ragdoll'](self.robot)
        self.scope['corpse_hit'](self.robot, (), 10203)
        self.scope['original_dead_ragdoll'].assert_called_once_with(self.robot)
        self.scope['original_corpse_hit'].assert_called_once_with(self.robot, (), 10203)

    def test_head_armor_reduces_head_multiplier(self):
        self.hit('head')
        self.assertEqual(self.owner.hp, 4960)

    def test_death_triggers_native_life_change_and_one_respawn_deadline(self):
        self.owner.hp = 1000
        self.hit()
        self.assertTrue(self.owner.isDead())
        self.assertEqual(self.state['battle_deaths'], 1)
        self.assertIn('player_respawn_at', self.state)
        self.assertFalse(self.hit())
        self.assertEqual(self.state['battle_deaths'], 1)

    def test_respawn_restores_native_control_and_protects_against_queued_bullets(self):
        self.owner.hp = 0
        self.owner.lifeCode = 3
        self.scope['respawn']()
        self.assertEqual(self.owner.hp, 10000)
        self.assertFalse(self.owner.isDead())
        self.owner.ap.resetControl.assert_called_once()
        self.assertFalse(self.hit())
        self.assertIs(self.owner.clientEquipsAndInv, self.inventory)

    def test_round_death_delegates_to_round_without_practice_respawn(self):
        self.state['local_round'] = {'phase': 'active'}
        self.state['on_local_player_defeated'] = Mock()
        self.owner.hp = 1000
        self.hit()
        self.state['on_local_player_defeated'].assert_called_once_with('bullet')
        self.assertNotIn('player_respawn_at', self.state)

    def test_active_round_cannot_use_practice_recovery(self):
        self.state['local_round'] = {'phase': 'active'}
        self.owner.hp = 2000
        self.assertFalse(self.scope['respawn']())
        self.assertEqual(self.owner.hp, 2000)

    def test_active_round_respawns_dead_player_at_explicit_ground_position(self):
        self.state['local_round'] = {'phase': 'active'}
        self.owner.hp, self.owner.lifeCode = 0, 3
        self.assertTrue(self.scope['respawn'](position=(145, 77, -105)))
        self.assertEqual(self.owner.hp, 10000)
        self.assertEqual(self.owner.physics.teleport.call_count, 1)
        self.assertEqual(tuple(self.owner.physics.teleport.call_args.args[0]), (145, 77, -105))
        self.assertFalse(self.scope['respawn'](position=(0, 0, 0)))

    def test_finished_round_stops_native_ai(self):
        self.state['local_round'] = {'phase': 'finished'}
        self.scope['update']()
        self.robot.onClientAIFireTimerRobot.assert_not_called()

    def test_outside_bot_runs_toward_circle_even_when_far_from_player(self):
        info = self.state['local_targets'][42]
        info['round_id'] = 1
        self.robot.position = Vector(500, 0, 0)
        self.state['local_round'] = {'id': 1, 'phase': 'active', 'center': (1000, 0), 'radius': 80}
        self.scope['update']()
        self.assertTrue(info['zone_running'])
        self.assertGreater(info['motion_matrix'].translation.x, self.robot.position.x)
        self.robot.onClientAIFireTimerRobot.assert_not_called()

    def test_zone_departure_uses_shrink_start_and_leaves_time_for_detours(self):
        current = dict(center=(0, 0), radius=1000, next_center=(500, 0), next_radius=200,
                       zone_shrink_at=1100, zone_stage_ends_at=1370)
        # 624m of travel needs more than the 100s remaining before shrinking starts.
        heading = self.scope['zone_run_heading'](Vector(-300, 0, 0), current, 1000)
        self.assertAlmostEqual(heading, math.pi / 2)
        self.assertIsNone(self.scope['zone_run_heading'](Vector(450, 0, 0), current, 1000))

    def test_culled_robot_advances_from_last_simulated_position(self):
        info = self.state['local_targets'][42]
        info.update(round_id=1, last_zone_step=999, next_zone_step=0)
        info['motion_matrix'].translation = Vector(550, 0, 0)
        self.robot.position = Vector(500, 0, 0)
        self.state['local_round'] = dict(id=1, phase='active', center=(1000, 0), radius=80)
        with patch.object(self.scope['time'], 'time', return_value=1000):
            self.scope['update']()
            first = info['motion_matrix'].translation.x
        self.assertGreater(first, 550)
        self.assertEqual(self.robot.position.x, 500)
        with patch.object(self.scope['time'], 'time', return_value=1001):
            self.scope['update']()
        self.assertGreater(info['motion_matrix'].translation.x, first)

    def test_native_shot_consumes_one_round(self):
        self.scope['begin_fire'](self.robot, 0, (), [(), (), ()], 1)
        self.assertEqual(self.state['local_targets'][42]['ammo'], 4)

    def test_wall_blocks_native_ai_firing(self):
        self.engine.collide.return_value = object()
        self.scope['update']()
        self.robot.onClientAIFireTimerRobot.assert_not_called()
        self.scope['log'].assert_not_called()

    def test_visible_target_runs_original_ai_fire_logic(self):
        self.scope['update']()
        self.robot.onClientAIFireTimerRobot.assert_called_once()
        self.scope['log'].assert_not_called()

    def test_rapid_hits_play_one_reaction_and_pause_robot_aim(self):
        react = self.scope['play_hit_reaction']
        react(self.robot, 5, (), self.owner.id)
        react(self.robot, 5, (), self.owner.id)
        self.scope['original_hurt'].assert_called_once_with(self.robot, 5, (), self.owner.id)
        self.scope['update']()
        self.robot.onClientAIFireTimerRobot.assert_not_called()
        self.assertEqual(self.robot.fireTarget, 0)
        self.state['local_targets'][42]['hit_reaction_until'] = 0
        react(self.robot, 5, (), self.owner.id)
        self.assertEqual(self.scope['original_hurt'].call_count, 2)

    def test_pause_stops_firing_and_damage(self):
        self.state['ai_enabled'] = False
        self.scope['update']()
        self.robot.onClientAIFireTimerRobot.assert_not_called()
        self.assertFalse(self.hit())

    def test_destroyed_armor_provides_no_reduction(self):
        self.assertEqual(self.scope['damage_after_armor'](4200, 1, (0.5, 0, (5,))), 4200)

    def test_local_shooting_does_not_send_awareness_to_missing_robot_cell(self):
        self.scope['shot_awareness'](self.owner, (), (), 0)
        self.scope['original_awareness'].assert_not_called()
        self.assertEqual(self.state['ai_gunshot'][:2], (0, 0))
        self.assertNotIn('next_fire', self.state['local_targets'][42])

    def test_online_shot_awareness_keeps_original_callback(self):
        self.globals.isOffline = False
        self.scope['shot_awareness'](self.owner, (1,), (2,), 3)
        self.scope['original_awareness'].assert_called_once_with(self.owner, (1,), (2,), 3)

    def test_incoming_chip_damage_keeps_armor_and_attacker_context(self):
        incoming = self.state['chip_incoming_damage'] = Mock(
            side_effect=lambda damage, context: damage * 0.9)
        self.assertTrue(self.hit())
        self.assertEqual(self.owner.hp, 7354)
        self.inventory.reduceEquipDuration.assert_called_once_with(52, 2646, False)
        incoming.assert_called_once_with(2940, {'kind': 'bullet',
                                                'attacker': 42, 'part': 5})

    def test_spawn_protection_blocks_incoming_chip_callback(self):
        incoming = self.state['chip_incoming_damage'] = Mock()
        self.state['player_protected_until'] = time.time() + 30
        self.assertFalse(self.hit())
        incoming.assert_not_called()
        self.assertEqual(self.owner.hp, 10000)

    def test_solo_death_never_enters_downed_state(self):
        from offline_chip_effects import can_enter_downed, down_state

        self.owner.teamInfo = {77: {'isDead': True, 'hp': 0}}
        self.state['chip_can_enter_downed'] = lambda: can_enter_downed(self.owner, self.state)
        self.state['chip_down_state'] = lambda duration, damage=1.0: down_state(
            {'downed_shoot': True, 'downed_reload': True}, duration, damage)
        self.owner.hp = 1000
        self.hit()
        self.assertTrue(self.owner.isDead())
        self.assertNotIn('player_downed', self.state)
        self.assertEqual(self.state['battle_deaths'], 1)

    def test_team_downed_requires_a_live_teammate(self):
        from offline_chip_effects import can_enter_downed, down_state

        profile = {'downed_shoot': True}
        self.owner.teamInfo = {77: {'isDead': True, 'hp': 0},
                               88: {'isDead': False, 'hp': 100}}
        self.state['chip_can_enter_downed'] = lambda: can_enter_downed(self.owner, self.state)
        self.state['chip_down_state'] = lambda duration, damage=1.0: down_state(
            profile, duration, damage)
        self.owner.hp = 1000
        self.hit()
        self.assertEqual(self.owner.hp, 1)
        self.assertFalse(self.owner.isDead())
        self.assertTrue(self.state['player_downed']['can_shoot'])

        self.owner.teamInfo = {77: {'isDead': True, 'hp': 0}}
        self.owner.hp = 1000
        self.owner.lifeCode = 0
        self.state.pop('player_downed', None)
        self.hit()
        self.assertTrue(self.owner.isDead())

    def test_respawn_reapplies_chip_loadout_before_local_effects(self):
        calls = []
        self.state['apply_local_chip_loadout'] = lambda owner: calls.append(('loadout', owner))
        self.state['chip_apply_local'] = lambda owner: calls.append(('local', owner))
        self.state['chip_clear_transient'] = lambda: calls.append(('clear', None))
        self.owner.hp = 0
        self.owner.lifeCode = 3
        self.scope['respawn']()
        self.assertEqual(calls, [('loadout', self.owner), ('local', self.owner), ('clear', None)])

    def test_player_footstep_noise_callback_scales_and_silences_awareness(self):
        noise = self.state['chip_footstep_noise'] = Mock(return_value=0.25)
        self.state['local_round'] = {'id': 1, 'phase': 'active'}
        self.owner.position = Vector(6, 0, 0)
        self.state['ai_footstep_sample'] = (0, 0, time.time() - 0.6)
        self.scope['update']()
        noise.assert_called_once_with(1.0)
        self.assertAlmostEqual(self.state['ai_footsteps'][3], 85.0 * 0.25, delta=1.0)
        noise.return_value = 0.0
        self.state['ai_footstep_sample'] = (6, 0, time.time() - 0.6)
        self.owner.position = Vector(12, 0, 0)
        self.scope['update']()
        self.assertNotIn('ai_footsteps', self.state)

    def test_enemy_footsteps_reach_chip_hearing_without_markpos_overwrite(self):
        from offline_chip_effects import hear_footstep

        profile = {'hearing_range': 30.0}
        hear = self.state['chip_hear_footstep'] = Mock(return_value=True)
        native_mark = self.state['chip_mark_native'] = Mock()
        info = self.state['local_targets'][42]
        info['chip_footstep_from'] = (0, 0, 0)
        self.robot.position = Vector(0, 0, 10)
        self.scope['update']()
        hear.assert_called_once_with(42, 10.0, 1.0, (0, 0, 10))
        self.assertIn('chip_heard_at', info)
        native_mark.assert_not_called()  # player.markPos waypoint is untouched

        hear.reset_mock()
        self.scope['update']()
        hear.assert_not_called()

        hear.side_effect = lambda entity_id, distance, loudness=1.0, position=None: hear_footstep(
            profile, self.state, entity_id, distance, loudness, None, None, position)
        info['chip_footstep_from'] = (0, 0, 0)
        self.scope['update']()
        self.assertTrue(self.state['chip_heard'][42] > time.time())
        self.assertEqual(self.state['chip_sound_sources'][42]['position'], (0, 0, 10))
        native_mark.assert_not_called()

    def test_stationary_spawn_and_invalid_elapsed_emit_no_footstep(self):
        hear = self.state['chip_hear_footstep'] = Mock(return_value=True)
        info = self.state['local_targets'][42]
        info.pop('chip_footstep_from', None)
        self.robot.position = Vector(0, 0, 10)
        self.scope['update']()  # first sample only seeds the baseline
        hear.assert_not_called()
        self.assertNotIn('chip_heard_at', info)
        self.assertIn('chip_footstep_from', info)
        self.scope['update']()  # still stationary
        hear.assert_not_called()

        info['chip_footstep_from'] = (0, 0, time.time() + 5)  # invalid elapsed
        self.robot.position = Vector(0, 0, 11)
        self.scope['update']()
        hear.assert_not_called()

        info['chip_footstep_from'] = (0, 0, time.time() - 1)
        self.robot.position = Vector(0, 0, 12)
        self.scope['update']()
        hear.assert_called_once_with(42, 12.0, 1.0, (0, 0, 12))

    def test_cold_start_retries_until_entity_modules_load(self):
        tree = ast.parse(Path(__file__).with_name('offline_ai.py').read_text())
        install = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'install')
        scope = dict(self.scope, sys=SimpleNamespace(modules={}))
        exec(compile(ast.Module(body=[copy.deepcopy(install)], type_ignores=[]), 'ai_startup', 'exec'), scope)
        scope['install'](self.owner, self.state, scope['log'])
        self.assertIn('ai_wait_since', self.state)
        self.assertEqual(self.engine.callback.call_args.args[0], 0.5)

    def test_combat_bot_strafes_and_triggers_tactical_actions(self):
        actions = []
        self.robot.playNoMoveJumpAction = lambda: actions.append('jump')
        self.robot.playMoveJumpStartAction = lambda: actions.append('move_jump')
        self.robot.playTranToCrouchAction = lambda old, cb: actions.append('crouch')
        self.robot.playTranToIdleAction = lambda old, cb: actions.append('stand')
        self.robot.moveState = object()
        self.robot.am = SimpleNamespace(matchActualMovement=False, applyMoveSmooth=False, applyRunRoll=False)
        info = self.state['local_targets'][42]
        info['last_tick'] = time.time() - 0.2
        info['strafe_dir'] = 1
        info['strafe_until'] = time.time() + 10
        info['next_tactical_action'] = 0
        # Wall checks pass (None), ground checks return ground at y=0.
        def collide(space_id, start, end):
            if abs(start[1] - end[1]) < 0.01:
                return None
            if start[1] > 1.0 and end[1] > 1.0:
                return None  # line-of-sight check
            return (Vector(end[0], 0.0, end[2]),)
        self.engine.collide.side_effect = collide
        with patch.object(random, 'choice', return_value='crouch'):
            self.scope['update']()
        self.assertTrue(self.robot.am.matchActualMovement)
        self.assertTrue(self.robot.am.applyMoveSmooth)
        self.assertTrue(self.robot.am.applyRunRoll)
        self.assertNotEqual(info['lerp_to'][0], self.robot.position.x)
        self.assertGreater(info.get('lerp_end', 0), 0)
        self.assertIn('crouch', actions)
        # Running the per-frame stepper advances monotonically with no backward snap.
        step_cb = next(call.args[1] for call in self.engine.callback.call_args_list if call.args[0] == 0.0)
        info['lerp_start'] = time.time() - 0.08
        info['lerp_end'] = time.time() + 0.08
        step_cb()
        mid_x = info['motion_matrix'].translation.x
        self.assertNotEqual(mid_x, self.robot.position.x)
        info['lerp_start'] = time.time() - 0.20
        info['lerp_end'] = time.time() - 0.01
        step_cb()
        self.assertAlmostEqual(info['motion_matrix'].translation.x, info['lerp_to'][0])

    def test_distant_hunter_bot_actively_pursues_player_in_round(self):
        info = self.state['local_targets'][42]
        info['round_id'] = 1
        info['last_tick'] = time.time() - 0.2
        self.robot.position = Vector(450, 0, 0)
        self.state['local_round'] = {'id': 1, 'phase': 'active', 'center': (0, 0), 'radius': 2000}
        self.scope['update']()
        self.assertTrue(info.get('hunting'))
        # Hunter moves closer to the player from 450m away using distant movement.
        self.assertLess(info['motion_matrix'].translation.x, 450)

    def test_looking_toward_player_keeps_ground_position(self):
        info = self.state['local_targets'][42]
        info['next_move'] = time.time() + 10
        self.robot.position = Vector(21, 56, -30)
        self.scope['update']()
        self.assertEqual(tuple(info['motion_matrix'].translation), (21, 56, -30))

    def test_restore_actors_displaced_to_world_origin(self):
        info = self.state['local_targets'][42]
        info['spawn'] = (21, 56, -30)
        info['lerp_end'] = time.time() + 1
        self.robot.position = Vector(0, 0, 0)
        self.scope['update']()
        self.assertEqual(tuple(info['motion_matrix'].translation), (21, 56, -30))
        self.assertEqual(info['lerp_end'], 0.0)


if __name__ == '__main__':
    unittest.main()
