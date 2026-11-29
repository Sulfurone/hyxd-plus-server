"""Flight lifecycle and native plane binding checks."""
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


VISIBLE_STAGE_INVISIBLE = 1
VISIBLE_STAGE_VISIBLE = 2


class NativeFunction:
    """Callable stand-in for a native im_func, carrying func_globals metadata."""

    def __init__(self, callback, globals_dict=None):
        self.callback = callback
        self.func_globals = globals_dict or {}

    def __call__(self, *args, **kwargs):
        return self.callback(*args, **kwargs)

    def __get__(self, instance, owner=None):
        if instance is None:
            return self

        def bound(*args, **kwargs):
            return self(instance, *args, **kwargs)

        bound.im_func = self
        return bound


class NativeMethod:
    """Stand-in for a bound native method with Python-2 style function metadata."""

    def __init__(self, callback, globals_dict=None):
        self.callback = callback
        self.im_func = NativeFunction(callback, globals_dict)

    def __call__(self, *args, **kwargs):
        return self.im_func(*args, **kwargs)


class Entities(dict):
    def get(self, key, default=None):
        if key is None:
            raise TypeError('Native entity IDs cannot be None')
        return super().get(key, default)


class Matrix:
    def __init__(self):
        self.yaw = None
        self.translation = None

    def setRotateY(self, yaw):
        self.yaw = yaw


class ExtendAoIEntityManager:
    """Native manager that keeps a second model in player.addModel by entity id."""

    def __init__(self):
        self.instance = self
        self.objList = {}
        self.unregisterExtendAoIEntity = Mock(side_effect=self._unregister)

    def register(self, entity):
        self.objList[entity.id] = entity

    def _unregister(self, entity):
        self.objList.pop(entity.id, None)


class Model:
    sources = ('original_plane.model',)

    def __init__(self):
        self.motors = []
        self.position = (0, 600, 0)
        self.visible = True

    def addMotor(self, motor):
        self.motors.append(motor)

    def delMotor(self, motor):
        self.motors.remove(motor)


class NativePlane:
    """Metadata and calls observed in the installed client/plane.o."""

    def __init__(self, position, entity_id, manager):
        self.id = entity_id
        self.model = Model()
        self.camera_matrix = Matrix()
        self.camera_matrix.translation = position
        self.filter = SimpleNamespace(followTarget=None)
        self.position = position
        self.firstModelFinish = True
        self.setPlanePath = Mock()
        self.visibility = Mock()
        self.afterModelFinished = NativeMethod(
            lambda model, entity=self: manager.register(entity),
            {'extendAoIEntityManager': manager})

    def setAoIModelVisible(self, model, visible):
        self.visibility(model, visible)


class NativeCamera:
    """Camera controller methods patched by the flight module."""

    def __init__(self):
        self.position = (1000, 600, 1000)
        self.cc = SimpleNamespace(target=None, needfixCamera=False,
                                  cameraDHProvider=None,
                                  cameraDHProviderForcePivotPosition=False,
                                  maxDistHalfLife=None, enablePhysXCollide=True)
        self.provider_calls = []
        self.reset_count = 0
        self.owner = None
        self.entities = None

    def resetCamera(self):
        # Native reset derives target and provider together; the local flight
        # only triggers it, it does not supply target/distance values.
        self.reset_count += 1
        target, model = self.getCameraTargetAndModel()
        self.cc.target = target
        self.resetCameraDHProvider({'target': target, 'model': model})


class FlightTests(unittest.TestCase):
    def native_camera_target(self, controller):
        plane = controller.entities.get(controller.owner.boardingPlaneId)
        if plane is not None and controller.owner.avatarStatus == 2:
            return plane.camera_matrix, plane.model
        return None, None

    def native_camera_collide(self, controller):
        return True

    def native_camera_provider(self, controller, info=None):
        info = {} if info is None else info
        collide = controller.getCurrentCameraPhysXCollide()
        provider = SimpleNamespace(source='native', target=info.get('target'),
                                   collide=collide)
        controller.cc.cameraDHProvider = provider
        controller.cc.cameraDHProviderForcePivotPosition = False
        controller.cc.maxDistHalfLife = 0.2
        controller.cc.enablePhysXCollide = collide
        controller.provider_calls.append(info)
        return provider

    def flight_source(self):
        return Path(__file__).with_name('offline_flight.py')

    def make_plane(self, entity_id=42, position=(0, 600, 0), register=True):
        plane = self.Plane(position, entity_id, self.manager)
        if register:
            self.entities[entity_id] = plane
        return plane

    def setUp(self):
        class Owner:
            pass
        self.owner = Owner()
        self.owner.position = (1000, 0, 1000)
        self.owner.id, self.owner.spaceID = 77, 1
        self.owner.hp = 10000
        self.owner.yaw, self.owner.avatarStatus = 0, 5
        self.owner.boardingPlaneId = 0
        self.owner.inWorld, self.owner.isDoingAction, self.owner.climbCode = True, False, ''
        self.owner.isOnPlane = lambda: self.owner.avatarStatus == 2
        self.owner.inParachuting = lambda: self.owner.avatarStatus in (3, 4)
        self.owner.isOnVehicle = lambda: False
        self.owner.physics = SimpleNamespace(teleport=Mock())
        self.owner.initParachuteParams = Mock()
        self.owner.onPlaneBoarding = Mock()
        self.owner.modelServer = SimpleNamespace(leaveAttachModel=Mock())
        self.owner.model = Model()
        statuses = SimpleNamespace(AVATAR_STATUS_IN_COMBAT=5, AVATAR_STATUS_ONBOARD=2,
            AVATAR_STATUS_STARTPARACHUTING=3, PLANE_FUNCTION_PARACHUTING=1,
            AVATAR_STATUS_PATACHUTE_OPEN_SET=(4, 8))
        self.statuses = statuses
        self.owner.refreshAvatarStatus = NativeMethod(Mock(), {'gametypes': statuses})
        self.commands = SimpleNamespace(startParachuting=Mock())
        self.owner.pickUse = NativeMethod(Mock(), {'serverCmd': self.commands})
        self.owner.setVehiclePhysics = NativeMethod(Mock(), {'keys': SimpleNamespace(KEY_F9=120)})
        self.owner.handleKeyEvent = NativeMethod(Mock())
        self.entities = Entities()
        self.pending = []
        self.manager = ExtendAoIEntityManager()

        class Plane(NativePlane):
            pass

        class Camera(NativeCamera):
            pass

        self.native_target_mock = Mock(side_effect=self.native_camera_target)
        self.native_collide_mock = Mock(side_effect=self.native_camera_collide)
        self.native_provider_mock = Mock(side_effect=self.native_camera_provider)
        Camera.getCameraTargetAndModel = NativeMethod(self.native_target_mock)
        Camera.getCurrentCameraPhysXCollide = NativeMethod(self.native_collide_mock)
        Camera.resetCameraDHProvider = NativeMethod(self.native_provider_mock)
        self.native_target_fn = Camera.getCameraTargetAndModel.im_func
        self.native_collide_fn = Camera.getCurrentCameraPhysXCollide.im_func
        self.native_provider_fn = Camera.resetCameraDHProvider.im_func

        self.Plane = Plane
        self.camera = Camera()
        self.camera.owner = self.owner
        self.camera.entities = self.entities

        def create(*args):
            return self.make_plane(42, args[3]).id

        self.clientcom = SimpleNamespace(getPlaneEntity=Mock(return_value=None))
        ui = SimpleNamespace(littleMap=SimpleNamespace(refreshAirline=NativeMethod(
            Mock(), {'clientcom': self.clientcom})))
        self.engine = SimpleNamespace(player=lambda: self.owner, entities=self.entities,
            createEntity=Mock(side_effect=create), destroyEntity=lambda eid: self.entities.pop(eid, None),
            dcursor=lambda: SimpleNamespace(yaw=0), camera=lambda: self.camera,
            callback=lambda delay, callback: self.pending.append((delay, callback)),
            setCameraAnimModel=Mock(),
            Servo=lambda matrix: SimpleNamespace(target=matrix))
        gameglobal = SimpleNamespace(isOffline=True, rds=SimpleNamespace(
            ui=ui, cam=self.camera, configData={}))
        self.gameglobal = gameglobal
        patcher = patch.dict(sys.modules, {'BigWorld': self.engine,
            'Math': SimpleNamespace(Matrix=Matrix, Vector3=lambda *xyz: xyz),
            'gameglobal': gameglobal})
        patcher.start()
        self.addCleanup(patcher.stop)
        spec = importlib.util.spec_from_file_location('_flight_test', self.flight_source())
        self.flight = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.flight)
        self.now = 1000
        self.flight.time = SimpleNamespace(time=lambda: self.now)
        self.state = {'transport_audit_version': 4}
        self.log = Mock()
        self.flight.install(self.owner, self.state, self.log)
        self.update = self.pending[0][1]

    def board(self):
        self.assertTrue(self.state['start_transport_flight']())
        self.update()
        self.assertEqual(self.state['local_flight']['phase'], 'onboard')
        self.owner.position = self.state['local_flight']['route']['source']

    def depart(self):
        self.board()
        self.now += 5
        self.assertTrue(self.commands.startParachuting())

    def correction_logged(self, marker):
        return any(marker in str(call.args[0]) for call in self.log.call_args_list)

    def test_route_interpolation_is_time_based_and_clamped(self):
        route = {'source': (0, 600, 0), 'destination': (600, 600, 0), 'duration': 10}
        self.assertEqual(self.flight.route_at(route, -1), (0, 600, 0))
        self.assertEqual(self.flight.route_at(route, 5), (300, 600, 0))
        self.assertEqual(self.flight.route_at(route, 20), (600, 600, 0))

    def test_boarding_uses_original_plane_and_shared_native_follow_matrix(self):
        self.board()
        self.assertEqual(self.engine.createEntity.call_args.args[0], 'Plane')
        self.owner.onPlaneBoarding.assert_called_once_with(42)
        self.assertIs(self.owner.physics.followTarget, self.state['local_flight']['matrix'])
        plane = self.entities[42]
        self.assertIs(plane.filter.followTarget, self.owner.physics.followTarget)
        self.assertEqual(plane.model.motors, [])
        self.assertNotIn('visual_model', self.state['local_flight'])
        plane.setAoIModelVisible(plane.model, False)
        plane.visibility.assert_called_once_with(plane.model, True)
        self.assertTrue(plane.model.visible)
        self.assertFalse(self.owner.model.visible)
        self.assertEqual(len(self.owner.planeRouteData), 4)

    def test_departure_is_gated_and_detaches_boarding_state(self):
        self.board()
        self.assertFalse(self.commands.startParachuting())
        self.now += 5
        self.assertTrue(self.commands.startParachuting())
        self.assertEqual(self.owner.avatarStatus, 3)
        self.assertEqual(self.owner.boardingPlaneId, 0)
        self.assertTrue(self.owner.model.visible)

    def test_plane_stays_in_flight_after_player_jumps_and_lands(self):
        self.depart()
        self.now += 9
        self.update()
        self.assertIn(42, self.entities)
        self.assertEqual(self.state['local_flight']['phase'], 'parachuting')
        self.assertEqual(self.owner.avatarStatus, 3)
        self.owner.avatarStatus = 5
        self.update()
        self.assertNotIn('local_flight', self.state)
        self.assertIn(42, self.entities)
        departing = self.state['departing_transport']
        self.now = departing['started'] + departing['route']['duration'] + 1
        self.update()
        self.assertEqual(departing['matrix'].translation, departing['route']['destination'])
        self.assertNotIn('departing_transport', self.state)
        self.assertNotIn(42, self.entities)
        self.update()

    def test_native_route_starts_and_ends_at_opposite_edges_regardless_of_spawn(self):
        self.board()
        route = self.state['local_flight']['route']
        self.assertEqual(route['source'], (0, self.flight.TRANSPORT_MIN_ALTITUDE, -3840))
        self.assertEqual(route['destination'], (0, self.flight.TRANSPORT_MIN_ALTITUDE, 3840))
        self.assertEqual(self.owner.planeRouteData[0]['pos'], route['source'])
        self.assertEqual(self.owner.planeRouteData[-1]['pos'], route['destination'])

    def test_original_map_lookup_tracks_moving_transform_not_plane_spawn(self):
        self.board()
        route = self.state['local_flight']['route']
        plane = self.entities[42]
        plane.setPlanePath.assert_called_once_with()
        self.assertEqual(self.clientcom.getPlaneEntity().position, route['source'])
        self.now += 5
        self.owner.position = self.flight.route_at(route, 5)
        self.update()
        view = self.clientcom.getPlaneEntity()
        self.assertEqual(view.id, plane.id)
        self.assertEqual(view.position, self.owner.position)
        self.assertNotEqual(view.position, plane.position)
        self.assertTrue(self.commands.startParachuting())
        self.owner.avatarStatus = 5
        self.update()
        self.assertEqual(self.clientcom.getPlaneEntity().position, self.owner.position)
        self.now += route['duration']
        self.update()
        self.assertIsNone(self.clientcom.getPlaneEntity())

    def test_diagonal_route_honors_a_rectangular_map_with_an_offset(self):
        import math
        route = self.flight.map_route((100, 1000, 1200, 400), math.pi / 4, 600)
        self.assertAlmostEqual(route['source'][0], 540)
        self.assertAlmostEqual(route['source'][2], 640)
        self.assertAlmostEqual(route['destination'][0], 860)
        self.assertAlmostEqual(route['destination'][2], 960)

    def test_failed_native_follow_aborts_and_restores_ground_position(self):
        self.board()
        self.owner.position = (1000, 0, 1000)
        self.now += 3
        self.update()
        self.assertNotIn('local_flight', self.state)
        self.assertNotIn(42, self.entities)
        self.assertEqual(self.owner.avatarStatus, 5)
        self.owner.physics.teleport.assert_called_once_with((1000, 0, 1000))

    def test_missing_plane_model_cannot_leave_player_onboard(self):
        self.state['start_transport_flight']()
        self.entities[42].model = None
        self.now += 21
        self.update()
        self.assertNotIn('local_flight', self.state)
        self.assertEqual(self.owner.avatarStatus, 5)

    def test_normal_install_does_not_start_an_unrequested_flight(self):
        self.update()
        self.engine.createEntity.assert_not_called()
        self.assertNotIn('local_flight', self.state)

    def test_f9_creates_one_flight_even_when_key_repeats(self):
        handler = type(self.owner).handleKeyEvent
        self.assertTrue(handler(self.owner, True, 120, 0))
        self.assertTrue(handler(self.owner, True, 120, 0))
        self.assertTrue(handler(self.owner, False, 120, 0))
        self.engine.createEntity.assert_called_once()

    def test_dead_player_cannot_board_a_new_flight(self):
        self.owner.hp = 0
        self.assertFalse(self.state['start_transport_flight']())
        self.engine.createEntity.assert_not_called()

    def test_onboard_camera_delegates_to_native_reset(self):
        self.board()
        flight = self.state['local_flight']
        plane = self.entities[42]
        self.assertEqual(self.camera.reset_count, 1)
        self.assertEqual(self.native_target_mock.call_count, 1)
        self.assertEqual(self.native_provider_mock.call_count, 1)
        self.assertEqual(self.native_collide_mock.call_count, 1)
        self.assertIs(flight['camera_reset_matrix'], flight['matrix'])
        self.assertNotIn('exterior_camera_pose', flight)
        self.assertNotIn('exterior_curve', flight)
        self.assertIs(self.camera.cc.target, plane.camera_matrix)
        self.assertIsNot(self.camera.cc.target, flight['matrix'])
        provider = self.camera.cc.cameraDHProvider
        self.assertEqual(provider.source, 'native')
        self.assertIs(provider.target, plane.camera_matrix)
        self.assertTrue(provider.collide)
        self.assertFalse(self.camera.cc.cameraDHProviderForcePivotPosition)
        self.assertTrue(self.camera.cc.enablePhysXCollide)
        self.engine.setCameraAnimModel.assert_not_called()
        self.assertEqual(self.gameglobal.rds.configData['enablePlaneExtendAoIEntity'], False)

        target, model = self.camera.getCameraTargetAndModel()
        self.assertIs(target, plane.camera_matrix)
        self.assertIs(model, plane.model)
        self.assertEqual(self.native_target_mock.call_count, 2)

    def test_wingsuit_camera_override_survives_native_delegation(self):
        wingsuit = Matrix()
        self.state['wingsuit_camera'] = wingsuit
        self.owner.avatarStatus = self.statuses.AVATAR_STATUS_STARTPARACHUTING
        self.native_target_mock.reset_mock()
        target, model = self.camera.getCameraTargetAndModel()
        self.assertIs(target, wingsuit)
        self.assertIs(model, self.owner.model)
        self.native_target_mock.assert_not_called()

        self.owner.avatarStatus = self.statuses.AVATAR_STATUS_IN_COMBAT
        target, model = self.camera.getCameraTargetAndModel()
        self.assertIsNone(target)
        self.assertIsNone(model)
        self.native_target_mock.assert_called_once()

    def test_hot_reload_restores_native_collision_and_provider(self):
        self.board()
        plane = self.entities[42]
        cls = type(self.camera)
        self.assertIs(cls.getCurrentCameraPhysXCollide, self.native_collide_fn)
        self.assertIs(cls.resetCameraDHProvider, self.native_provider_fn)
        # A second install must reuse the cached native functions rather than
        # wrapping the already-installed Python-3 function again.
        self.owner.handleKeyEvent = NativeMethod(Mock(), {})
        self.flight.install(self.owner, self.state, self.log)
        self.assertIs(cls.getCurrentCameraPhysXCollide, self.native_collide_fn)
        self.assertIs(cls.resetCameraDHProvider, self.native_provider_fn)
        self.assertIs(cls._hypOriginalTransportCameraTarget, self.native_target_fn)

        self.native_target_mock.reset_mock()
        self.owner.avatarStatus = self.statuses.AVATAR_STATUS_IN_COMBAT
        target, model = self.camera.getCameraTargetAndModel()
        self.assertIsNone(target)
        self.assertIsNone(model)
        self.native_target_mock.assert_called_once()

        self.native_collide_mock.reset_mock()
        self.assertTrue(self.camera.getCurrentCameraPhysXCollide())
        self.native_collide_mock.assert_called_once()

        self.native_provider_mock.reset_mock()
        self.native_collide_mock.reset_mock()
        self.camera.resetCameraDHProvider({'target': plane.camera_matrix})
        self.assertEqual(self.native_provider_mock.call_count, 1)
        self.assertIs(self.camera.provider_calls[-1]['target'], plane.camera_matrix)
        self.assertFalse(self.camera.cc.cameraDHProviderForcePivotPosition)

    def test_stale_exterior_camera_pose_does_not_suppress_native_reset(self):
        self.board()
        flight = self.state['local_flight']
        flight.pop('camera_reset_matrix')
        flight['exterior_camera_pose'] = flight['matrix']
        self.assertEqual(self.camera.reset_count, 1)
        self.now += 1
        self.owner.position = self.flight.route_at(
            flight['route'], self.now - flight['started'])
        self.update()
        self.assertEqual(self.camera.reset_count, 2)
        self.assertIs(flight['camera_reset_matrix'], flight['matrix'])

    def test_healthy_flight_does_not_repeat_native_camera_reset(self):
        self.board()
        flight = self.state['local_flight']
        self.assertEqual(self.camera.reset_count, 1)
        self.assertEqual(self.native_target_mock.call_count, 1)
        for _ in range(3):
            self.now += 1
            self.owner.position = self.flight.route_at(
                flight['route'], self.now - flight['started'])
            self.update()
            self.assertEqual(self.camera.reset_count, 1)
            self.assertEqual(self.native_target_mock.call_count, 1)

    def test_native_reregistration_is_undone_after_cached_binding(self):
        self.board()
        plane = self.entities[42]
        self.manager.unregisterExtendAoIEntity.reset_mock()
        # Native afterModelFinished can run again after boarding and put the
        # same entity back into ExtendAoIEntityManager.objList.
        plane.afterModelFinished(plane.model)
        self.assertIn(42, self.manager.objList)
        self.now += 1
        self.update()
        self.assertNotIn(42, self.manager.objList)
        self.manager.unregisterExtendAoIEntity.assert_called_once_with(plane)
        self.assertTrue(self.correction_logged('re-registered natively'))
        self.assertTrue(plane.model.visible)
        self.assertIs(plane.filter.followTarget, self.state['local_flight']['matrix'])

    def test_replaced_native_filter_target_is_restored_on_cached_binding(self):
        self.board()
        plane = self.entities[42]
        matrix = self.state['local_flight']['matrix']
        replacement = Matrix()
        plane.filter.followTarget = replacement
        self.now += 1
        self.update()
        self.assertIs(plane.filter.followTarget, matrix)
        self.assertIsNot(plane.filter.followTarget, replacement)
        self.assertIs(self.owner.physics.followTarget, matrix)
        self.assertTrue(self.correction_logged('followTarget reasserted'))

    def test_healthy_cached_binding_does_not_churn_native_state(self):
        self.board()
        plane = self.entities[42]
        flight = self.state['local_flight']
        self.manager.unregisterExtendAoIEntity.reset_mock()
        self.log.reset_mock()
        for _ in range(3):
            self.now += 1
            self.owner.position = self.flight.route_at(
                flight['route'], self.now - flight['started'])
            self.update()
            self.assertNotIn(42, self.manager.objList)
            self.assertIs(plane.filter.followTarget, self.state['local_flight']['matrix'])
            self.assertTrue(plane.model.visible)
        self.manager.unregisterExtendAoIEntity.assert_not_called()
        self.assertFalse(self.correction_logged('re-registered natively'))
        self.assertFalse(self.correction_logged('followTarget reasserted'))

    def test_other_planes_and_nonlocal_visibility_are_untouched(self):
        self.board()
        other = self.make_plane(99)
        self.manager.register(other)
        self.now += 1
        self.update()
        self.assertIn(99, self.manager.objList)
        other.visibility.reset_mock()
        other.setAoIModelVisible(other.model, False)
        other.visibility.assert_called_once_with(other.model, False)

        local = self.entities[42]
        local.visibility.reset_mock()
        self.gameglobal.isOffline = False
        try:
            local.setAoIModelVisible(local.model, False)
        finally:
            self.gameglobal.isOffline = True
        local.visibility.assert_called_once_with(local.model, False)


if __name__ == '__main__':
    unittest.main()
