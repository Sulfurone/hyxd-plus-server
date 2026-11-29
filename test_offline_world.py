"""Regression checks for asynchronous dropping and local loot lifecycle."""
import importlib.util
import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


class Vector:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z

    def __iter__(self):
        return iter((self.x, self.y, self.z))


class NativeMethod:
    def __init__(self, globals_dict, callback):
        self.im_func = SimpleNamespace(func_globals=globals_dict)
        self.callback = callback

    def __call__(self, *args):
        return self.callback(*args)


class WorldTests(unittest.TestCase):
    def setUp(self):
        self.pending = []
        self.owner = SimpleNamespace(position=Vector(0, 0, 0), spaceID=1, inWorld=True, id=1,
            hp=10000, avatarStatus=5, climbCode='', initParachuteParams=Mock(),
            physique=SimpleNamespace(sex=1), getActiveWeaponSlotId=lambda: 1,
            switchHoldingEquip=Mock(), playFootstep=Mock(),
            getWeaponSpread=Mock(return_value=1.0), getHorizontalRecoil=Mock(return_value=1.0),
            physics=SimpleNamespace(teleport=Mock()))
        types = SimpleNamespace(AVATAR_STATUS_STARTPARACHUTING=3)
        self.owner.inParachuting = lambda: self.owner.avatarStatus in (3, 4)
        self.owner.isOnPlane = lambda: self.owner.avatarStatus == 2
        self.owner.isOnVehicle = lambda: False
        self.refresh = Mock()
        self.owner.refreshAvatarStatus = NativeMethod({'gametypes': types}, self.refresh)
        self.bw = SimpleNamespace(player=lambda: self.owner,
            collide=Mock(return_value=(Vector(0, 0, 0),)),
            callback=lambda delay, callback: self.pending.append((delay, callback)))
        self.module_patch = patch.dict(sys.modules, {'BigWorld': self.bw,
            'Math': SimpleNamespace(Vector3=Vector), 'gameglobal': SimpleNamespace(isOffline=True,
                rds=SimpleNamespace(ui=SimpleNamespace(inventory=SimpleNamespace(widget=None, refreshInfo=Mock()))))})
        self.module_patch.start()
        self.addCleanup(self.module_patch.stop)
        spec = importlib.util.spec_from_file_location('_world_under_test',
            Path(__file__).with_name('offline_world.py'))
        self.world = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.world)
        self.state, self.log = {}, Mock()

    def test_drop_waits_for_engine_to_apply_teleport_before_running_detection(self):
        self.world.start_drop(self.owner, self.state, self.log)
        self.assertEqual(self.owner.avatarStatus, 5)
        self.pending.pop(0)[1]()
        self.assertEqual(self.owner.avatarStatus, 5)
        self.owner.position.y = 599
        self.pending.pop(0)[1]()
        self.assertEqual(self.owner.avatarStatus, 3)
        self.refresh.assert_called_once_with(5)
        self.assertFalse(self.state['drop_pending'])

    def test_repeated_key_does_not_start_multiple_pending_drops(self):
        self.world.start_drop(self.owner, self.state, self.log)
        self.world.start_drop(self.owner, self.state, self.log)
        self.owner.physics.teleport.assert_called_once()

    def test_missing_ground_does_not_move_player(self):
        self.bw.collide.return_value = None
        self.world.start_drop(self.owner, self.state, self.log)
        self.owner.physics.teleport.assert_not_called()

    def test_dead_player_cannot_bypass_respawn_by_starting_a_drop(self):
        self.owner.hp = 0
        self.world.start_drop(self.owner, self.state, self.log)
        self.owner.physics.teleport.assert_not_called()

    def test_wingsuit_uses_one_live_camera_target_until_parachute_opens(self):
        class Camera:
            target = None
            changes = 0

            def __setattr__(self, name, value):
                if name == 'target':
                    self.changes += 1
                super().__setattr__(name, value)

        cc = Camera()
        camera = self.world.gameglobal.rds.cam = SimpleNamespace(cc=cc, resetCamera=Mock())
        target = object()
        self.bw.PlayerMatrixFixRotate = Mock(return_value=target)
        self.bw.Servo = lambda matrix: SimpleNamespace(target=matrix)
        self.world.Math.Matrix = lambda: SimpleNamespace(setRotateY=Mock())
        cursor = SimpleNamespace(yaw=0.0)
        self.bw.dcursor = lambda: cursor
        motors = []
        self.owner.model = SimpleNamespace(yaw=0, motors=motors,
            addMotor=motors.append, delMotor=motors.remove)
        self.owner.stopShakeCamera = Mock()
        self.world.update_wingsuit_view(self.owner, self.state, True)
        self.assertIs(cc.target, target)
        cursor.yaw = 1.57
        self.world.update_wingsuit_view(self.owner, self.state, True)
        self.bw.PlayerMatrixFixRotate.assert_called_once_with()
        self.assertEqual(cc.changes, 1)
        self.assertEqual(self.owner.model.yaw, 0)
        self.state['wingsuit_heading'] = -0.7
        self.world.update_wingsuit_view(self.owner, self.state, True)
        self.assertEqual(self.owner.model.yaw, -0.7)
        self.assertEqual(cursor.yaw, 1.57)
        self.world.update_wingsuit_view(self.owner, self.state, False)
        camera.resetCamera.assert_called_once_with()
        self.assertEqual(motors, [])
        self.assertNotIn('wingsuit_camera', self.state)
        self.assertNotIn('wingsuit_heading', self.state)

    def test_wingsuit_turns_with_key_hold_and_keeps_the_selected_heading(self):
        right = self.world.turn_wingsuit(0, 1, False, True)
        self.assertAlmostEqual(right, 1.4)
        self.assertAlmostEqual(self.world.turn_wingsuit(right, 1, False, False), right)
        self.assertAlmostEqual(self.world.turn_wingsuit(right, 1, True, False), 0)
        self.assertLess(self.world.turn_wingsuit(math.pi - 0.01, 0.1, False, True), 0)

    def prepare_loot(self):
        class Item:
            def __init__(self, uid, item_id, count, slots):
                self.uuid, self.itemId, self.cwrap = uid, item_id, count
                self.slots = slots

            def packToNetwork(self):
                return self.uuid, self.itemId, self.cwrap, self.slots

        self.entities, self.bag, self.bag_items = {}, {}, {}
        self.fake_next = 0

        def create(cls, position, direction, props):
            self.fake_next += 1
            self.entities[self.fake_next] = SimpleNamespace(**props)
            return self.fake_next

        def insert(item):
            self.bag[item.itemId] = self.bag.get(item.itemId, 0) + item.cwrap
            self.bag_items[item.uuid] = item

        def remove(uid, count):
            it = self.bag_items[uid]
            self.bag[it.itemId] -= count
            it.cwrap -= count
            if it.cwrap == 0:
                del self.bag_items[uid]

        fake = SimpleNamespace(createFakeEntity=create,
            destroyFakeEntity=lambda eid: self.entities.pop(eid, None),
            entity=lambda eid: self.entities.get(eid))
        self.drop_module = SimpleNamespace(FakeEntity=fake, DroppedItem=object,
            IHRIDD=SimpleNamespace(data={1: {'position': (1, 0, 0)}}))
        self.commands = SimpleNamespace(**{name: Mock() for name in
            ('pickItemToInvFromGround', 'pickItemToInvFromItemHeap',
             'pickItemToEquipmentFromGround', 'pickItemToEquipmentFromItemHeap',
             'pickItemToInvFromBox', 'pickItemToEquipmentFromBox', 'replaceItemToEquipmentFromBox',
             'discardItemToGroundFromInv', 'discardItemToGroundFromEquipment',
             'pickItemToEquipmentFromInv', 'replaceItemToEquipmentFromInv',
             'pickItemToEquipmentFromEquipment', 'replaceItemToEquipmentFromEquipment',
             'replaceItemToEquipmentFromGround', 'replaceItemToEquipmentFromItemHeap',
             'discardItemToInvFromEquipment', 'cancelAction', 'useCommonItem')})
        self.commands.placeTrap = Mock(return_value=SimpleNamespace(
            id=77, position=(1, 0, 2)))
        self.commands.throwGrenade = Mock(return_value=SimpleNamespace(
            id=88, position=(2, 0, 3)))
        self.world.find_module = lambda name: self.commands if 'servercmd' in name else self.drop_module
        self.weapon_data = {10203: {'bulletType': 30102}, 10103: {'bulletType': 30103},
                            10501: {'bulletType': 30105}}
        constants = SimpleNamespace(EQUIPMENT_SUBSLOT_BODY=0, EQUIPMENT_SUBSLOT_AMMO=1,
            HOLDING_EQUIPMENT_NONE=0, COMBINED_EQUIPMENT_ID_PROP_MAP={},
            SINGLE_EQUIPMENT_ID_PROP_MAP={})
        definitions = {item_id: {} for item_id in (10203, 10103, 10501, 30102, 30103, 30105)}
        equipments = {}

        def equipment_item(slot, subslot):
            return equipments.get((slot, subslot))

        def insert_equipment(item, slot, subslot):
            equipments[(slot, subslot)] = item

        def remove_equipment(slot, subslot, *args):
            item = equipments.pop((slot, subslot), None)
            return item, {}

        inv = SimpleNamespace(loadAmmo=NativeMethod({'Item': Item, 'combatconst': constants,
            'ID': SimpleNamespace(data=definitions), 'IRWD': SimpleNamespace(data=self.weapon_data)}, Mock()),
            calcMaxNumCanInsertItemToInv=lambda item_id: 1000,
            insertItemToInv=insert, checkSum=123,
            itemListContainer=SimpleNamespace(itemList=[]), _modifiedInvIds=set(),
            equipments=equipments, getItemInEquipment=equipment_item,
            insertItemToEquipment=insert_equipment, removeItemInEquipment=remove_equipment,
            checkInsertToEquipmentByItem=lambda sex, item, slot, subslot: True,
            checkInsertToInvByItem=lambda item: True,
            getItemInInv=lambda uid: self.bag_items.get(uid), removeInvItem=remove,
            getInvWeight=lambda: 0, getWeightLimit=lambda: 1000)
        self.state['starter_backpack_initialized'] = True
        self.state['consumable_probe'] = 1
        self.owner.useItemOfDrugChecker = NativeMethod({'IDD': SimpleNamespace(data={})}, Mock())
        # Medicine has its own lifecycle tests; isolate the loot scheduler here.
        self.world.execfile = lambda path, scope: scope.update(install=lambda *args: None)
        self.bw.callback = lambda delay, callback: self.pending.append((delay, callback)) if delay < 3 else None
        self.bw.dcursor = lambda: SimpleNamespace(yaw=0)
        self.owner.clientEquipsAndInv = inv
        self.owner.refreshCurrentAmmo = Mock()
        self.owner.updateEquipmentsAndInvData = Mock()
        self.clock = 1000
        self.world.time = SimpleNamespace(time=lambda: self.clock)
        self.world.install_loot(self.owner, self.state, self.log)
        self.pending.pop(0)[1]()
        self.owner.updateEquipmentsAndInvData.reset_mock()

    def test_loot_uses_native_models_and_pickup_updates_inventory(self):
        self.prepare_loot()
        uid, entry = next(iter(self.state['local_loot'].items()))
        ammo_id = self.weapon_data[entry['item_id']]['bulletType']
        self.assertTrue(any(item.itemId == ammo_id for item in self.entities.values()))
        self.assertEqual(self.entities[entry['fake_id']].slots, {})
        self.assertTrue(self.commands.pickItemToInvFromGround((), uid, entry['count']))
        self.assertEqual(self.bag[entry['item_id']], entry['initial_count'])
        self.assertIsNone(entry['fake_id'])
        self.owner.updateEquipmentsAndInvData.assert_called_once_with([], 123)

    def test_missing_backpack_models_recover_ground_entities_without_changing_items(self):
        self.prepare_loot()
        item_defs = self.owner.clientEquipsAndInv.loadAmmo.im_func.func_globals['ID'].data
        pack_ids = (70101, 70111, 70121)
        variants = (70104, 70112, 70123)
        item_defs.update((iid, {'dropModel': str(iid)}) for iid in pack_ids + variants)
        fallback_paths = {'{0}/{0}.model'.format(iid) for iid in variants}

        class DroppedItem:
            def getModelName(self):
                return str(self.showItemId) + '.model'

        DroppedItem.getModelName.func_globals = {'clientcom': SimpleNamespace(
            getItemModelPath=lambda model_id, name, sub: model_id + '/' + name + '.model')}
        self.drop_module.DroppedItem = DroppedItem
        records = self.state['local_loot']
        existing = next(iter(records.values()))
        existing_fake = existing['fake_id']
        for uid, iid in enumerate(pack_ids, 201):
            fake_id = self.drop_module.FakeEntity.createFakeEntity(
                DroppedItem, (), (), {'itemId': iid, 'slots': {}})
            records[uid] = {'item_id': iid, 'dropped': True, 'fake_id': fake_id,
                            'position': (1, 0, 0), 'count': 1, 'initial_count': 1}
        records[204] = {'item_id': 70111, 'fake_id': None, 'position': (1, 0, 0),
                        'count': 0, 'initial_count': 1, 'respawn_at': 1050}

        self.pending.clear()
        resmgr = SimpleNamespace(openSection=lambda path: object() if path in fallback_paths else None)
        with patch.dict(sys.modules, {'ResMgr': resmgr}):
            self.world.install_loot(self.owner, self.state, self.log)
            for uid, iid, variant in zip(range(201, 204), pack_ids, variants):
                self.assertIsNone(records[uid]['fake_id'])
                self.assertEqual(DroppedItem.getModelName(SimpleNamespace(showItemId=iid)),
                                 '{0}/{0}.model'.format(variant))
            self.assertEqual(DroppedItem.getModelName(SimpleNamespace(showItemId=30102)), '30102.model')
            self.assertEqual(existing['fake_id'], existing_fake)
            self.pending.pop(0)[1]()
            rebuilt = records[202]['fake_id']
            self.assertEqual(self.entities[rebuilt].itemId, 70111)
            self.world.install_loot(self.owner, self.state, self.log)
        self.assertEqual(records[202]['fake_id'], rebuilt)
        self.assertEqual(records[204]['respawn_at'], 1050)
        self.assertTrue(self.commands.pickItemToEquipmentFromGround((), 202, 53, 0))
        self.assertEqual(self.owner.clientEquipsAndInv.getItemInEquipment(53, 0).itemId, 70111)

    def test_item_identifiers_round_trip_through_inventory_ui_numbers(self):
        self.prepare_loot()
        for uid in self.state['local_loot']:
            self.assertIsInstance(uid, int)
            self.assertLess(uid, 2 ** 30)
            self.assertEqual(uid, int(float(uid)))
        uid, entry = next(iter(self.state['local_loot'].items()))
        self.assertTrue(self.commands.pickItemToInvFromGround((), int(float(uid)), entry['count']))

    def test_tier_three_helmet_has_ground_and_wear_models_with_original_item_stats(self):
        self.prepare_loot()
        definitions = self.owner.clientEquipsAndInv.loadAmmo.im_func.func_globals['ID'].data
        for iid in (40121, 40123, 70101, 70104):
            definitions[iid] = {'dropModel': str(iid), 'durable': 23000 if iid == 40121 else 0}
        class DroppedItem:
            def getModelName(self):
                return str(self.showItemId) + '.model'
            def afterModelFinish(self):
                self.model.position = tuple(self.position)
        DroppedItem.getModelName.func_globals = {'clientcom': SimpleNamespace(
            getItemModelPath=lambda model_id, name, sub: name + '.model')}
        class Parts:
            def queryByAttribute(self, physique, aspect):
                self.head = aspect.equipHead
        self.drop_module.DroppedItem = DroppedItem
        old_find = self.world.find_module
        self.world.find_module = lambda name: SimpleNamespace(MultiPartRes=Parts) if name == 'helpers.charres' else old_find(name)
        paths = {'item/model/40123_01/40123_01.model', 'item/model/40123_02/40123_02.model'}
        section = SimpleNamespace(readVector3=lambda field: (0, 1.52411, 0))
        with patch.dict(sys.modules, {'ResMgr': SimpleNamespace(openSection=lambda path: section if path in paths else None)}):
            self.world.install_loot(self.owner, self.state, self.log)
            self.world.install_loot(self.owner, self.state, self.log)
        aspect = SimpleNamespace(equipHead=40121)
        parts = Parts()
        parts.queryByAttribute(self.owner.physique, aspect)
        self.assertEqual(parts.head, 40123)
        self.assertEqual(aspect.equipHead, 40121)
        self.assertEqual(definitions[40121]['durable'], 23000)
        self.assertEqual(DroppedItem.getModelName(SimpleNamespace(showItemId=40121)),
                         'item/model/40123_01/40123_01.model')
        ground = DroppedItem()
        ground.itemId = ground.showItemId = 40121
        ground.position = (12, 50, 34)
        ground.model = SimpleNamespace(scale=(1.2, 1.2, 1.2))
        ground.afterModelFinish()
        expected_y = 50 - 1.52411 * 1.2
        self.assertAlmostEqual(ground.model.position[1], expected_y)
        ground.afterModelFinish()
        self.assertAlmostEqual(ground.model.position[1], expected_y)
        self.assertEqual(ground.position, (12, 50, 34))

    def test_legacy_uuid_values_migrate_into_windows_python_int_range(self):
        for old in ('a42bc901cc11ff229ac58ff327740106', 393335206705284):
            new = self.world.ui_uuid(old)
            self.assertIsInstance(new, int)
            self.assertLess(new, 2 ** 30)
            self.assertEqual(self.world.ui_uuid(new), new)

    def test_picked_loot_stays_absent_until_refresh_deadline(self):
        self.prepare_loot()
        uid, entry = next(iter(self.state['local_loot'].items()))
        self.commands.pickItemToInvFromGround((), uid, entry['count'])
        self.pending.pop(0)[1]()
        self.assertIsNone(entry['fake_id'])
        self.clock += 121
        self.pending.pop(0)[1]()
        self.assertIsNotNone(entry['fake_id'])
        self.assertEqual(entry['count'], entry['initial_count'])

    def test_out_of_range_pickup_is_rejected(self):
        self.prepare_loot()
        uid, entry = next(iter(self.state['local_loot'].items()))
        self.owner.position = Vector(100, 0, 0)
        self.assertFalse(self.commands.pickItemToInvFromGround((), uid, entry['count']))
        self.assertEqual(self.bag, {})

    def test_discard_and_pickup_conserve_item_count(self):
        self.prepare_loot()
        uid, entry = next(iter(self.state['local_loot'].items()))
        self.commands.pickItemToInvFromGround((), uid, entry['count'])
        original = entry['initial_count']
        self.assertTrue(self.commands.discardItemToGroundFromInv(uid, original))
        self.assertEqual(self.bag[entry['item_id']], 0)
        dropped_uid, dropped = next((uid, item) for uid, item in self.state['local_loot'].items() if item.get('dropped'))
        self.assertTrue(self.commands.pickItemToInvFromGround((), dropped_uid, original))
        self.assertEqual(self.bag[entry['item_id']], original)
        self.assertEqual(dropped['count'], 0)

    def test_dropping_a_packed_gun_splits_attachments_and_keeps_magazine_ammo(self):
        self.prepare_loot()
        uid, entry = next(iter(self.state['local_loot'].items()))
        self.commands.pickItemToInvFromGround((), uid, 1)
        gun = self.bag_items[uid]
        gun.slots = {1: type(gun)(18, 30102, 8, {}), 3: type(gun)(19, 20503, 1, {})}
        self.assertTrue(self.commands.discardItemToGroundFromInv(uid, 1))
        drops = {item['item_id']: item['item'] for item in self.state['local_loot'].values()
                 if item.get('dropped')}
        self.assertEqual(set(drops), {entry['item_id'], 20503})
        self.assertEqual(set(drops[entry['item_id']].slots), {1})
        self.assertEqual(drops[entry['item_id']].slots[1].cwrap, 8)

    def test_full_inventory_does_not_remove_ground_item(self):
        self.prepare_loot()
        self.owner.clientEquipsAndInv.calcMaxNumCanInsertItemToInv = lambda item_id: 0
        uid, entry = next(iter(self.state['local_loot'].items()))
        self.assertFalse(self.commands.pickItemToInvFromGround((), uid, entry['count']))
        self.assertIsNotNone(entry['fake_id'])
        self.assertEqual(self.bag, {})

    def test_loot_creation_is_batched_and_live_models_are_bounded(self):
        self.prepare_loot()
        self.pending.clear()
        self.state.pop('loot_spatial_grid', None)
        self.drop_module.IHRIDD.data = {index: {'position': (index % 10, 0, index // 10)}
                                         for index in range(100)}
        self.world.install_loot(self.owner, self.state, self.log)
        before = len(self.entities)
        self.pending.pop(0)[1]()
        self.assertLessEqual(len(self.entities) - before, self.world.LOOT_SPAWN_BATCH)
        for _ in range(30):
            self.pending.pop(0)[1]()
            self.assertLessEqual(len(self.entities), self.world.LOOT_ACTIVE_LIMIT)
        self.assertEqual(len(self.entities), self.world.LOOT_ACTIVE_LIMIT)

    def test_closer_loot_evicts_distant_map_loot_when_active_cap_is_reached(self):
        self.prepare_loot()
        self.pending.clear()
        self.state.pop('loot_spatial_grid', None)
        heaps = {index: {'position': (index % 8, 0, index // 8)} for index in range(60)}
        heaps[999] = {'position': (112, 0, 0)}
        self.drop_module.IHRIDD.data = heaps
        self.world.install_loot(self.owner, self.state, self.log)
        for _ in range(25):
            self.pending.pop(0)[1]()
        self.assertEqual(len(self.entities), self.world.LOOT_ACTIVE_LIMIT)
        # Move 110m away: old loot is still within LOOT_UNLOAD_DISTANCE (175m),
        # so eviction must free slots for the closer heap at (112, 0, 0).
        self.owner.position = Vector(110, 0, 0)
        self.pending.pop(0)[1]()
        near_spawned = [entry for entry in self.state['local_loot'].values()
                        if entry.get('fake_id') is not None and entry['position'][0] > 100]
        self.assertGreater(len(near_spawned), 0)
        self.assertLessEqual(len(self.entities), self.world.LOOT_ACTIVE_LIMIT)

    def test_map_loot_skips_spawning_during_warmup(self):
        self.prepare_loot()
        self.pending.clear()
        self.state['local_round'] = {'phase': 'warmup'}
        self.owner.position = Vector(500, 0, 500)
        self.drop_module.IHRIDD.data = {500: {'position': (502, 0, 500)}}
        self.state.pop('loot_spatial_grid', None)
        self.world.install_loot(self.owner, self.state, self.log)
        before = len(self.entities)
        self.pending.pop(0)[1]()
        self.assertEqual(len(self.entities), before)


    def test_chip_state_refreshes_after_equipment_inventory_and_discard_changes(self):
        self.prepare_loot()
        refresh = Mock()
        self.state['chip_apply_local'] = refresh
        gun_uid, gun = next((uid, entry) for uid, entry in self.state['local_loot'].items()
                            if entry['item_id'] in self.weapon_data)
        self.assertTrue(self.commands.pickItemToEquipmentFromGround((), gun_uid, 1, 0))
        refresh.assert_called_once_with(self.owner)

        # The gun bundle spawns with ammo; move that ammo into the bag so the
        # equipment-from-inventory and unequip paths have a non-weapon item.
        ammo_uid, ammo_entry = next((uid, entry) for uid, entry in self.state['local_loot'].items()
                                    if entry['item_id'] in (30102, 30103, 30105)
                                    and entry.get('fake_id') is not None)
        self.assertTrue(self.commands.pickItemToInvFromGround(
            (), ammo_uid, ammo_entry['count']))

        refresh.reset_mock()
        inv_uid = next(uid for uid, item in self.bag_items.items()
                       if item.itemId not in self.weapon_data)
        self.assertTrue(self.commands.pickItemToEquipmentFromInv(inv_uid, 3, 0))
        refresh.assert_called_once_with(self.owner)

        refresh.reset_mock()
        self.assertTrue(self.commands.discardItemToInvFromEquipment(inv_uid, 3, 0))
        refresh.assert_called_once_with(self.owner)

        refresh.reset_mock()
        equipped = self.owner.clientEquipsAndInv.getItemInEquipment(1, 0)
        self.assertTrue(self.commands.discardItemToGroundFromEquipment(equipped.uuid, 1, 0))
        refresh.assert_called_once_with(self.owner)

        refresh.reset_mock()
        uid = next(iter(self.bag_items))
        self.assertTrue(self.commands.discardItemToGroundFromInv(
            uid, self.bag_items[uid].cwrap))
        refresh.assert_called_once_with(self.owner)

    def test_world_tick_feeds_state_driven_chip_callbacks(self):
        self.prepare_loot()
        self.state.update(chip_detect_trap=Mock(),
            chip_check_traps=Mock(return_value=[9]), chip_radar_jam=Mock(return_value=60))
        # Name-based wrappers for footsteps, accuracy, trap placement and throw
        # events were rejected: native bindings own those effects.
        for target, name in ((self.owner, 'playFootstep'),
                             (self.owner, 'getWeaponSpread'),
                             (self.owner, 'getHorizontalRecoil'),
                             (self.commands, 'placeTrap'),
                             (self.commands, 'throwGrenade')):
            self.assertFalse(hasattr(target, '_hypChipWorldOriginal_' + name))

        self.state['local_traps'] = {9: {'position': (1, 0, 0), 'owner': 5}}
        # Chip ticking is throttled to 0.1s, so advance the fake clock between
        # scheduled world updates instead of expecting a same-stamp tick.
        self.clock += 0.5
        self.pending.pop(0)[1]()
        self.state['chip_detect_trap'].assert_called_once_with(9, 1.0, 5)
        self.state['chip_check_traps'].assert_called_once_with(1, self.owner.position)
        self.assertEqual(self.state['chip_radar_jam_range'], 60)
        # A second update at the same instant stays throttled; one after the
        # next 0.5s interval is a legitimate fresh tick.
        self.pending.pop(0)[1]()
        self.state['chip_detect_trap'].assert_called_once_with(9, 1.0, 5)
        self.clock += 0.5
        self.pending.pop(0)[1]()
        self.assertEqual(self.state['chip_detect_trap'].call_count, 2)

    def test_aug_and_missing_weapons_restore_iptd_and_pwsrd_compatibility(self):
        constants = SimpleNamespace(EQUIPMENT_SUBSLOT_GUN_PIPE=3)
        item_defs = {i: {} for i in (20301, 20302, 20303, 20401, 20402, 20403, 20501, 20502, 20503,
                                     20801, 21001, 21401, 21402, 30102, 30104)}
        weapon_defs = {
            10204: {'bulletType': 30102},
            10208: {'bulletType': 30102},
            10206: {'bulletType': 30102},
            10207: {'bulletType': 30102},
            10403: {'bulletType': 30104},
            10404: {'bulletType': 30104},
        }
        weapon_slots = {
            10101: {'matchParts': [2, 3, 4, 6, 7]},
            10204: {'matchParts': [2, 3, 4, 5, 7]},
            10208: {'matchParts': [2, 3, 4, 5, 7]},
            10206: {'matchParts': [2, 3, 4, 7]},
            10207: {'matchParts': [2, 3, 4], 'forceParts': ((2, 21001),)},
            10301: {'matchParts': [2, 3, 4, 6, 7]},
            10403: {'matchParts': [2, 3, 4, 7]},
            10404: {'matchParts': [3]},
        }
        part_mod = SimpleNamespace(data={
            20401: {'forGun': (10204, 10206, 10403), 'position': (3,)},
            20402: {'forGun': (10204, 10206, 10403), 'position': (3,)},
            20403: {'forGun': (10204, 10206, 10403), 'position': (3,)},
            20801: {'forGun': (10204, 10206), 'position': (4,), 'capacity': (30, 30)},
            20803: {'forGun': (10204, 10206, 10208), 'position': (4,), 'capacity': (40, 40)},
            21001: {'forGun': (10204, 10206), 'position': (2, 7)},
            21401: {'forGun': (10204, 10208), 'position': (5,)},
            21402: {'forGun': (10204,), 'position': (5,)},
            30102: {'forGun': (10204, 10206), 'position': ()},
            30104: {'forGun': (10403,), 'position': ()},
        })
        rev_mod = SimpleNamespace(data={(21401, 10208): (5,)})
        self.world.restore_part_compatibility(item_defs, weapon_defs, weapon_slots, part_mod, rev_mod, constants)
        # AUG (10208) gets scopes, muzzles, mags, grips, and 5.56mm ammo in both IPTD and PWSRD.
        for pid, expected_slots in ((21001, (2, 7)), (20403, (3,)), (20801, (4,)), (20803, (4,)), (21402, (5,))):
            self.assertIn(10208, part_mod.data[pid]['forGun'])
            self.assertEqual(rev_mod.data[(pid, 10208)], expected_slots)
        # Parallel capacity array is extended in lockstep with forGun (preventing calcAmmoCapacity IndexError).
        for mag_id, expected_cap in ((20801, 30), (20803, 40)):
            fg = part_mod.data[mag_id]['forGun']
            cap = part_mod.data[mag_id]['capacity']
            self.assertEqual(len(cap), len(fg))
            self.assertEqual(cap[fg.index(10208)], expected_cap)
        self.assertIn(10208, part_mod.data[30102]['forGun'])
        # ZH-05 (10207) respects forceParts on slot 2 (does not add scopes) while allowing muzzles & mags.
        self.assertNotIn(10207, part_mod.data[21001]['forGun'])
        self.assertIn(10207, part_mod.data[20401]['forGun'])
        self.assertIn(10207, part_mod.data[20801]['forGun'])
        # QBS-09 (10404) gets shotgun muzzles and 12-gauge ammo.
        self.assertIn(10404, part_mod.data[20401]['forGun'])
        self.assertIn(10404, part_mod.data[30104]['forGun'])
        # Class-specific sniper & SMG muzzles also populate PWSRD.
        self.assertEqual(rev_mod.data[(20503, 10101)], (3,))
        self.assertEqual(rev_mod.data[(20303, 10301)], (3,))

    def test_equip_to_equip_move_and_swap_between_weapon_slots(self):
        self.prepare_loot()
        inv = self.owner.clientEquipsAndInv
        Item = inv.loadAmmo.im_func.func_globals['Item']
        gun1 = Item(101, 10203, 1, {})
        gun2 = Item(102, 10208, 1, {})
        scope1 = Item(201, 21001, 1, {})
        scope2 = Item(202, 21102, 1, {})
        inv.insertItemToEquipment(gun1, 1, 0)
        inv.insertItemToEquipment(gun2, 2, 0)
        inv.insertItemToEquipment(scope1, 1, 2)
        # Move scope from weapon 1 to empty scope slot on weapon 2.
        self.assertTrue(self.commands.pickItemToEquipmentFromEquipment(201, 1, 2, 2, 2))
        self.assertIsNone(inv.getItemInEquipment(1, 2))
        self.assertIs(inv.getItemInEquipment(2, 2), scope1)
        # Swap scopes between weapon 2 and weapon 1.
        inv.insertItemToEquipment(scope2, 1, 2)
        self.assertTrue(self.commands.replaceItemToEquipmentFromEquipment(201, 2, 2, 202, 1, 2))
        self.assertIs(inv.getItemInEquipment(1, 2), scope1)
        self.assertIs(inv.getItemInEquipment(2, 2), scope2)

    def test_supply_uses_native_box_inventory_without_ground_items(self):
        self.prepare_loot()
        crate = SimpleNamespace(position=self.owner.position, itemPackList=[], itemList=[], itemDict={})

        def unpack(old):
            crate.itemList = [SimpleNamespace(uuid=uid, itemId=item_id, cwrap=count, slots=slots,
                              packToNetwork=lambda p=packed: p)
                              for packed in crate.itemPackList for uid, item_id, count, slots in [packed]]

        crate.set_itemPackList = unpack
        self.bw.entities = {500: crate}
        before = self.fake_next
        self.assertTrue(self.state['fill_local_supply_box'](500, 7))
        self.assertGreaterEqual(len(crate.itemList), 2)
        self.assertEqual(self.fake_next, before)
        first = crate.itemList[0]
        self.assertTrue(self.commands.pickItemToInvFromBox(500, first.uuid, first.cwrap))
        self.assertNotIn(first.uuid, [item.uuid for item in crate.itemList])
        self.assertEqual(self.fake_next, before)

    def test_death_box_spawns_random_gear_and_supports_box_looting(self):
        self.prepare_loot()
        boxes = {}
        def create_ent(ent_type, space_id, cell_id, pos, rot, props):
            self.assertEqual(ent_type, 'DeathBox')
            bid = 500 + len(boxes)
            boxes[bid] = SimpleNamespace(id=bid, inWorld=True, position=pos,
                playerName=props['playerName'], ownerId=props['ownerId'],
                itemPackList=props['itemPackList'], itemList=[], itemDict={})
            return bid
        self.bw.entities = boxes
        self.bw.createEntity = Mock(side_effect=create_ent)
        self.bw.destroyEntity = Mock(side_effect=lambda eid: boxes.pop(eid, None))
        box_id = self.state['spawn_local_death_box'](42, (1.0, 0.0, 1.0), name='人机 01', round_id=7, preferred_weapon=10203)
        self.assertIsNotNone(box_id)
        box = boxes[box_id]
        self.assertEqual(box.playerName, '人机 01')
        self.assertGreaterEqual(len(box.itemList), 2)
        first_item = box.itemList[0]
        self.assertEqual(first_item.itemId, 10203)
        # Loot gun directly into equipment slot 1 via pickItemToEquipmentFromBox.
        self.assertTrue(self.commands.pickItemToEquipmentFromBox(box_id, first_item.uuid, 1, 0))
        self.assertEqual(self.owner.clientEquipsAndInv.getItemInEquipment(1, 0).itemId, 10203)
        self.assertNotIn(first_item, box.itemList)
        # Loot ammo into inventory via pickItemToInvFromBox.
        ammo_item = box.itemList[0]
        self.assertTrue(self.commands.pickItemToInvFromBox(box_id, ammo_item.uuid, ammo_item.cwrap))
        self.assertGreater(self.bag.get(ammo_item.itemId, 0), 0)
        self.state['clear_local_death_boxes'](7)
        self.assertNotIn(box_id, boxes)


if __name__ == '__main__':
    unittest.main()
