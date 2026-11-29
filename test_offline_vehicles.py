"""Regression checks against the actual client-side vehicle adapter functions."""
import ast
import math
from pathlib import Path
import random
import time
import traceback
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


class VehicleTests(unittest.TestCase):
    def setUp(self):
        tree = ast.parse(Path(__file__).with_name('offline_world.py').read_text())
        constants = [node for node in tree.body if isinstance(node, ast.Assign)]
        install = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                       and node.name == 'install_vehicles')
        functions = constants + [node for node in install.body if isinstance(node, ast.FunctionDef)]
        functions += [node for node in ast.walk(install) if isinstance(node, ast.FunctionDef)
                      and node.name == 'handle_vehicle_key']
        self.owner = SimpleNamespace(id=77, position=SimpleNamespace(x=0, y=0, z=0), spaceID=1,
            inWorld=True, isOnLoaded=True, hp=10000,
            inParachuting=lambda: False, isOnPlane=lambda: False,
            ap=SimpleNamespace(needShowCursor=Mock(return_value=False)),
            clientVehicleInfo={'vEntId': 42, 'vSeatNum': 0})
        self.vehicle = SimpleNamespace(id=42, inWorld=True, vTypeId=3,
            vPassengers=[77, 0, 0, 0, 0], position=SimpleNamespace(x=0, y=0, z=1),
            set_vPassengers=Mock(), onLeaveVehicle=Mock(), onSwitchVehicleSeat=Mock(),
            onEnteredVehicle=Mock(), collisionCallBack=Mock(), nodifyVehicleInfo=Mock())
        self.entities = {42: self.vehicle}
        self.registry = {42: {}}
        self.engine = SimpleNamespace(player=lambda: self.owner, entities=self.entities,
            entity=lambda eid: self.entities.get(eid), createEntity=Mock(return_value=55),
            callback=Mock(), dcursor=lambda: SimpleNamespace(yaw=0),
            collide=Mock(return_value=None), destroyEntity=Mock(), isKeyDown=Mock(return_value=False))
        self.scope = dict(BigWorld=self.engine, gameglobal=SimpleNamespace(isOffline=True),
            Math=SimpleNamespace(Vector3=lambda *xyz: xyz), vd={
                3: {'seatNum': 5, 'wheelNum': 4, 'wheelDuration': 8000, 'duration': 220000},
                5: {'seatNum': 2, 'wheelNum': 4, 'wheelDuration': 8000, 'duration': 120000},
                9: {'seatNum': 4, 'duration': 180000, 'topPropellerDuration': 100, 'tailPropellerDuration': 100}},
            vehicles=self.registry, state={'vehicle_generation': 1, 'vehicle_limit': 1}, generation=1,
            original_enter=Mock(), original_leave=Mock(), original_switch=Mock(),
            orig_key=Mock(return_value=False), f7_key=None, helicopter_input={},
            key_mod=SimpleNamespace(KEY_W=17, KEY_A=30, KEY_S=31, KEY_D=32),
            translation_keys=(17, 30, 31, 32),
            log=Mock(), math=math, time=time, random=random, traceback=traceback,
            land_types=[3, 5], helicopter_types=[])
        exec(compile(ast.Module(body=functions, type_ignores=[]), 'vehicle_adapter', 'exec'), self.scope)

    def use_helicopter(self):
        self.vehicle.vTypeId = 9
        self.scope['helicopter_types'][:] = [9]
        motor = SimpleNamespace(move=(0, 0.5, 0), steer=0.3)
        self.vehicle.model = SimpleNamespace(motors=(motor,))
        self.owner.vehicleEnt = self.vehicle
        self.owner.isDriver = lambda: self.owner.clientVehicleInfo['vSeatNum'] == 0
        self.owner._vehiclePhysics = SimpleNamespace(needShowCursor=Mock(return_value=False))
        self.owner.setVehiclePhysics = Mock(
            side_effect=lambda: setattr(self.owner, 'ap', self.owner._vehiclePhysics))
        return motor

    def test_wasd_translates_helicopter_and_preserves_vertical_and_steering(self):
        motor = self.use_helicopter()
        key = self.scope['handle_vehicle_key']
        for down, button, expected in ((True, 17, (1, 0.5, 0)), (True, 30, (1, 0.5, 1)),
                (True, 31, (0, 0.5, 1)), (False, 17, (-1, 0.5, 1)),
                (False, 30, (-1, 0.5, 0)), (True, 32, (-1, 0.5, -1)),
                (False, 31, (0, 0.5, -1)), (False, 32, (0, 0.5, 0))):
            self.assertTrue(key(self.owner, down, button, 0))
            self.assertEqual(motor.move, expected)
        self.assertEqual(motor.steer, 0.3)
        self.scope['orig_key'].assert_not_called()
        self.engine.callback.assert_called_once()

    def test_missing_key_up_and_seat_change_neutralize_translation(self):
        motor = self.use_helicopter()
        key = self.scope['handle_vehicle_key']
        key(self.owner, True, 17, 0)
        check = self.engine.callback.call_args.args[1]
        check()
        self.assertEqual(motor.move, (0, 0.5, 0))
        key(self.owner, True, 30, 0)
        self.engine.isKeyDown.return_value = True
        self.scope['v_apply_switch'](self.owner, 1)
        self.owner.clientVehicleInfo['vSeatNum'] = 1
        check()
        self.assertEqual(motor.move, (0, 0.5, 0))
        self.assertFalse(key(self.owner, True, 17, 0))
        self.scope['orig_key'].assert_called_once_with(self.owner, True, 17, 0)

    def test_ground_vehicle_and_open_cursor_keep_native_key_path(self):
        key = self.scope['handle_vehicle_key']
        self.assertFalse(key(self.owner, True, 17, 0))
        motor = self.use_helicopter()
        self.owner.ap.needShowCursor.return_value = True
        self.assertFalse(key(self.owner, True, 17, 0))
        self.assertEqual(motor.move, (0, 0.5, 0))
        self.assertEqual(self.scope['orig_key'].call_count, 2)

    def test_boarding_empty_helicopter_selects_driver_over_nearest_seat(self):
        self.use_helicopter()
        self.vehicle.vPassengers = [0] * 4
        self.assertTrue(self.scope['v_apply_enter'](42, True, 3))
        self.assertEqual(self.vehicle.vPassengers, [77, 0, 0, 0])
        self.vehicle.onEnteredVehicle.assert_called_once_with(77, 0)

    def test_driver_seat_restores_native_vehicle_physics_once_after_attachment(self):
        self.use_helicopter()
        self.vehicle.vPassengers = [0, 77, 0, 0]
        self.owner.clientVehicleInfo['vSeatNum'] = 1
        self.assertTrue(self.scope['v_apply_switch'](self.owner, 0))
        sync = self.engine.callback.call_args.args[1]
        sync()
        self.owner.setVehiclePhysics.assert_not_called()
        self.owner.clientVehicleInfo['vSeatNum'] = 0
        sync()
        self.assertIs(self.owner.ap, self.owner._vehiclePhysics)
        sync()
        self.owner.setVehiclePhysics.assert_called_once_with()

    def test_suv_driver_restores_vehicle_input_and_pins_native_callbacks(self):
        motor = self.use_helicopter()
        self.vehicle.vTypeId = 3
        self.scope['sync_vehicle_input'](self.owner)
        self.assertIs(self.owner.ap, self.owner._vehiclePhysics)
        bind = self.scope['bind_vehicle_callbacks']
        bind(self.vehicle)
        held = self.registry[42]['motor_callbacks']
        self.assertIs(held[0], motor)
        motor.nodifyVehicleInfo((3, 0, 4), (0, 0, 0), 1800, 2)
        self.vehicle.nodifyVehicleInfo.assert_called_once_with((3, 0, 4), (0, 0, 0), 1800, 2)
        bind(self.vehicle)
        self.assertIs(self.registry[42]['motor_callbacks'], held)
        replacement = SimpleNamespace()
        self.vehicle.model.motors = (replacement,)
        bind(self.vehicle)
        self.assertIs(self.registry[42]['motor_callbacks'][0], replacement)
        self.assertIs(replacement.collisionCallback, self.vehicle.collisionCallBack)

    def test_model_finish_installs_retained_callbacks_on_new_motor(self):
        motor = self.use_helicopter()
        original = Mock(return_value=True)
        loaded = self.scope['wrap_motor_loaded'](original)
        self.assertTrue(loaded(self.vehicle, 'trigger', None))
        original.assert_called_once_with(self.vehicle, 'trigger', None)
        self.assertIs(self.registry[42]['motor_callbacks'][0], motor)
        self.assertIs(motor.nodifyVehicleInfo, self.vehicle.nodifyVehicleInfo)

    def test_spawn_uses_native_seats_wheels_and_durability(self):
        self.scope['spawn_vehicle'](3, (0, 1, 0), 0)
        props = self.engine.createEntity.call_args.args[-1]
        self.assertEqual(props['vPassengers'], [0] * 5)
        self.assertEqual(props['wheelDurations'], [8000] * 4)
        self.assertEqual(props['hp'], 220000)
        self.assertIn(55, self.registry)

    def test_two_seat_vehicle_has_two_entries(self):
        self.scope['spawn_vehicle'](5, (0, 1, 0), 0)
        self.assertEqual(self.engine.createEntity.call_args.args[-1]['vPassengers'], [0, 0])

    def test_pending_model_load_does_not_trigger_repeated_spawning(self):
        self.vehicle.inWorld = False
        self.scope['refresh_vehicles']()
        self.assertIn(42, self.registry)
        self.engine.createEntity.assert_not_called()
        self.engine.callback.assert_called_once()

    def test_leave_reads_native_dictionary_and_calls_vehicle_callback(self):
        self.assertTrue(self.scope['v_apply_leave']((2, 0, 0)))
        self.assertEqual(self.vehicle.vPassengers, [0] * 5)
        self.vehicle.onLeaveVehicle.assert_called_once_with(77, 0, (2, 0, 0))

    def test_switch_seat_updates_via_vehicle_callback(self):
        self.assertTrue(self.scope['v_apply_switch'](self.owner, 1))
        self.assertEqual(self.vehicle.vPassengers, [0, 77, 0, 0, 0])
        self.vehicle.onSwitchVehicleSeat.assert_called_once_with(77, 0, 1)

    def test_invalid_seat_does_not_change_occupancy(self):
        self.assertFalse(self.scope['v_apply_switch'](self.owner, -1))
        self.assertEqual(self.vehicle.vPassengers, [77, 0, 0, 0, 0])
        self.vehicle.onSwitchVehicleSeat.assert_not_called()

    def test_stalled_empty_vehicle_is_removed_after_load_timeout(self):
        self.vehicle.inWorld = False
        self.vehicle.vPassengers = [0] * 5
        self.registry[42]['created_at'] = time.time() - 31
        self.scope['refresh_vehicles']()
        self.engine.destroyEntity.assert_called_once_with(42)
        self.assertNotIn(42, self.registry)

    def test_helicopter_only_spawns_on_helipads_not_open_ground(self):
        self.scope['helicopter_types'][:] = [9]
        pad = self.scope['HUKOU_HELIPADS'][0]
        # Far away from every helipad: flat ground everywhere must still spawn zero helicopters.
        self.owner.position = SimpleNamespace(x=-3000.0, y=55.0, z=2300.0)
        self.engine.collide.return_value = (SimpleNamespace(x=-3000.0, y=55.0, z=2300.0),)
        self.scope['spawn_nearby_helicopter'](self.owner)
        self.engine.createEntity.assert_not_called()

        # Move near helipad 0: spawns exactly on the helipad and tags helipad_index=0.
        self.owner.position = SimpleNamespace(x=pad[0] + 50.0, y=pad[1], z=pad[2])
        self.engine.collide.return_value = (SimpleNamespace(x=pad[0], y=pad[1], z=pad[2]),)
        self.scope['spawn_nearby_helicopter'](self.owner)
        self.engine.createEntity.assert_called_once()
        args = self.engine.createEntity.call_args.args
        self.assertEqual(args[0], 'Helicopter')
        self.assertAlmostEqual(args[3][0], pad[0])
        self.assertAlmostEqual(args[3][1], pad[1] + 0.1)
        self.assertAlmostEqual(args[3][2], pad[2])
        self.assertEqual(self.registry[55]['helipad_index'], 0)

        # Calling again must not double-spawn on the same helipad.
        self.scope['spawn_nearby_helicopter'](self.owner)
        self.engine.createEntity.assert_called_once()

    def test_helipad_catalog_covers_full_map_and_excludes_staging_islets(self):
        pads = self.scope['HUKOU_HELIPADS']
        self.assertEqual(len(pads), 21)
        # Marked "H" helipad at northern base is covered, while roadside yw6200 pads are excluded.
        self.assertTrue(any(math.hypot(hx - (-474.51), hz - 2878.02) < 2.0 for hx, _, hz in pads))
        self.assertFalse(any(math.hypot(hx - (-870.45), hz - (-1643.73)) < 2.0 for hx, _, hz in pads))
        # Staging islands at z ~ -3468 are excluded.
        self.assertFalse(any(hz < -3200.0 for _, _, hz in pads))


if __name__ == '__main__':
    unittest.main()
