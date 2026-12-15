"""Exercise the client bridge against the inventory/server-command contract."""
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


class Item:
    def __init__(self, uuid, item_id, count, slots):
        self.uuid, self.itemId, self.cwrap, self.slots = uuid, item_id, count, slots


class Inventory:
    def __init__(self):
        self.items, self.bag = {}, {}
        self.itemListContainer = SimpleNamespace(insertItem=self.insert_bag,
                                                 countTotalWrapById=self.count_bag)
        self.loadAmmo = Mock(side_effect=self.load)
        self.loadAmmo.im_func = SimpleNamespace(func_globals={
            'Item': Item, 'combatconst': SimpleNamespace(
                EQUIPMENT_SUBSLOT_BODY=0, EQUIPMENT_SUBSLOT_AMMO=7,
                LIFECODE_DEAD=2,
                COMBINED_EQUIPMENT_ID_PROP_MAP={1: 'equipMain', 2: 'equipSecondary'})})

    def insert_bag(self, item):
        self.bag[item.itemId] = self.bag.get(item.itemId, 0) + item.cwrap

    def count_bag(self, item_id):
        return self.bag.get(item_id, 0)

    def getItemInEquipment(self, slot, subslot):
        return self.items.get((slot, subslot))

    def insertItemToEquipment(self, item, slot, subslot):
        self.items[slot, subslot] = item

    def calcAmmoCapacity(self, slot):
        # Native inventory decides capacity, including attachments.
        return {1: 40, 2: 5}[slot]

    def reduceAmmoAfterShoot(self, slot, count):
        ammo = self.items.get((slot, 7))
        if not ammo or ammo.cwrap < count:
            return False
        ammo.cwrap -= count
        return True

    def load(self, slot, uuid):
        ammo = self.items[slot, 7]
        amount = min(self.calcAmmoCapacity(slot) - ammo.cwrap, self.bag[ammo.itemId])
        self.bag[ammo.itemId] -= amount
        ammo.cwrap += amount
        return ammo.cwrap


class CombatBridgeTests(unittest.TestCase):
    def setUp(self):
        class Gun:
            isGun = True
            bulletCnt = property(lambda self: 1)
            bulletMaxCnt = property(lambda self: 30)
            bulletInBag = property(lambda self: 30)

        self.inventory = Inventory()
        self.player = SimpleNamespace(
            clientEquipsAndInv=self.inventory,
            battleAspect=SimpleNamespace(equipMain=(10203, 20803), equipSecondary=(10103,)),
            refreshCurrentAmmo=Mock(), onLoadAmmo=Mock(),
            getActiveWeaponSlotId=lambda: 1,
            getBulletCntInBag=lambda ammo: self.inventory.bag.get(ammo, 0))
        self.guns = []
        for slot, gun_id, ammo in ((1, 10203, 30102), (2, 10103, 30103)):
            gun = Gun()
            gun.slotId, gun.id, gun.bulletType, gun.owner = slot, gun_id, ammo, self.player
            gun.getItemData = lambda: {'hitDamage': 4200, 'partDamage': {1: 2.4, 5: 1}}
            self.guns.append(gun)
        self.player.equipWeapons = {gun.slotId: gun for gun in self.guns}
        self.commands = SimpleNamespace(beginAttackWithRayWeapon=Mock(),
            beginAttackWithDestributeWeapon=Mock(), reloadActiveWeapon=Mock(),
            attackWithRayWeapon=Mock(), attackWithDestributeWeapon=Mock(),
            utils=SimpleNamespace(getHitId=lambda encoded: encoded >> 5))
        self.original_fire = self.commands.beginAttackWithRayWeapon
        self.original_reload = self.commands.reloadActiveWeapon
        self.global_state = SimpleNamespace(isOffline=True)
        self.entities = {}
        self.callbacks = Mock()
        self.destroy_entity = Mock(side_effect=self.entities.pop)
        self.state = {}
        modules = {'BigWorld': SimpleNamespace(player=lambda: self.player,
                       entities=self.entities, callback=self.callbacks, destroyEntity=self.destroy_entity),
                   'gameglobal': self.global_state,
                   'weapon.weaponGun': SimpleNamespace(WeaponBaseGun=Gun),
                   'helpers.serverCmd': self.commands}
        self.module_patch = patch.dict(sys.modules, modules)
        self.module_patch.start()
        self.addCleanup(self.module_patch.stop)
        spec = importlib.util.spec_from_file_location('_combat_under_test',
            Path(__file__).with_name('offline_combat.py'))
        self.bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.bridge)
        self.install()

    def install(self):
        self.bridge.install(self.player, self.state, lambda message: None)

    def test_original_capacity_and_inventory_drive_display(self):
        self.assertEqual([(g.bulletCnt, g.bulletMaxCnt, g.bulletInBag) for g in self.guns],
                         [(40, 40, 200), (5, 5, 25)])
        self.assertIn(1, self.inventory.items[1, 0].slots)

    def test_multi_ray_shot_costs_one_round_and_empty_gun_stops(self):
        for _ in range(40):
            self.assertTrue(self.commands.beginAttackWithDestributeWeapon(0, (), [(), (), ()], 1))
        self.assertEqual(self.guns[0].bulletCnt, 0)
        self.assertFalse(self.commands.beginAttackWithRayWeapon(0, (), (), 1))
        self.assertEqual(self.guns[1].bulletCnt, 5)

    def test_reload_transfers_reserve_only_when_native_cue_calls_command(self):
        self.commands.beginAttackWithRayWeapon(0, (), (), 1)
        self.assertEqual((self.guns[0].bulletCnt, self.guns[0].bulletInBag), (39, 200))
        self.commands.reloadActiveWeapon()
        self.assertEqual((self.guns[0].bulletCnt, self.guns[0].bulletInBag), (40, 199))
        self.player.onLoadAmmo.assert_called_once_with(40, 1)

    def test_hot_reload_preserves_spent_ammunition_and_does_not_stack_hooks(self):
        self.commands.beginAttackWithRayWeapon(0, (), (), 1)
        self.install()
        self.commands.beginAttackWithRayWeapon(0, (), (), 1)
        self.assertEqual((self.guns[0].bulletCnt, self.guns[0].bulletInBag), (38, 200))

    def test_online_commands_and_properties_keep_original_behavior(self):
        self.global_state.isOffline = False
        self.commands.beginAttackWithRayWeapon(1, (2,), (3,), 1)
        self.commands.reloadActiveWeapon(2)
        self.original_fire.assert_called_once_with(1, (2,), (3,), 1)
        self.original_reload.assert_called_once_with(2)
        self.assertEqual(self.guns[0].bulletCnt, 1)

    def test_scope_camera_uses_the_first_person_anchors_before_the_model_swap(self):
        native_camera, native_center, native_shot = object(), object(), object()
        update_telescope = Mock()

        class WeaponModel:
            weaponID = 10208
            entityID = 42

            def getIronSightCameraNode(self):
                return native_camera

            def getIronSightCenterNode(self):
                return native_center

            def getIronSightNearPlane(self):
                return 0.2

            def playShotAction(self):
                return native_shot

            def updateTelescopeModelVisible(self):
                return update_telescope()

        weapon = WeaponModel()
        weapon.playConfigAction = Mock()
        offsets = {}
        self.player.id = 42
        self.player.equipState = SimpleNamespace(isIronSightState=True)
        matrix = Mock(side_effect=lambda node: node.modelMatrix)
        self.bridge.install_local_optics(SimpleNamespace(WeaponModel=WeaponModel,
            clientConst=SimpleNamespace(IRON_SIGHT_CAMERA_OFFSET_DICT=offsets),
            combatconst=SimpleNamespace(EQUIPMENT_SUBSLOT_TELESCOPE=2, EQUIPMENT_SUBSLOT_TELE_SECOND=7),
            Math=SimpleNamespace(Matrix=matrix)))
        normal_optic = SimpleNamespace(itemId=21102, part=2, model=Mock())
        weapon.getTelescope = lambda: normal_optic
        weapon_camera = SimpleNamespace(modelPos=2, useOffset=True)
        weapon_sight = SimpleNamespace(modelMatrix=object())
        weapon.model = SimpleNamespace(node={'HP_camera': weapon_camera, 'HP_sight': weapon_sight}.__getitem__)
        scoped = SimpleNamespace(model=None)
        weapon.getIronSightAccessory = Mock(return_value=scoped)

        self.assertIs(weapon.getIronSightCameraNode(), weapon_camera)
        self.assertFalse(weapon_camera.useOffset)
        self.assertIsNone(weapon.getIronSightCenterNode())
        self.assertEqual(offsets, {})

        optic_camera = Mock(position=5, applyPoint=Mock(return_value=(1, 2, 3)))
        optic_sight = Mock()
        native_nodes = {'HP_camera': SimpleNamespace(modelMatrix=optic_camera),
                        'HP_sight': SimpleNamespace(modelMatrix=optic_sight)}
        scoped.model = SimpleNamespace(node=native_nodes.__getitem__)
        self.assertIs(weapon.getIronSightCameraNode(), native_camera)
        self.assertEqual(offsets, {(10208, 21102): 3})
        optic_sight.invert.assert_called_once()
        self.assertEqual([call.args[0] for call in optic_camera.postMultiply.call_args_list],
                         [optic_sight, weapon_sight.modelMatrix])
        self.assertEqual(weapon.getIronSightCenterNode().pos, (1, 2, 3))
        optic_camera.applyPoint.assert_called_once_with((0, 0, 0.03))
        normal_optic.model.node.assert_not_called()
        self.assertEqual(weapon.getIronSightNearPlane(), 0.2)
        self.assertIs(weapon.playShotAction(), native_shot)

        for item_id, depth in ((21002, 0.122008), (21101, 0.117092)):
            with self.subTest(item_id=item_id):
                normal_optic.itemId = item_id
                self.assertIs(weapon.getIronSightCameraNode(), native_camera)
                self.assertEqual(offsets[(10208, item_id)], 3)
                optic_camera.applyPoint.return_value = (item_id, 2, 3)
                self.assertEqual(weapon.getIronSightCenterNode().pos, (item_id, 2, 3))
                optic_camera.applyPoint.assert_called_with((0, 0, depth))
                self.assertEqual(weapon.getIronSightNearPlane(), 0.03)
                weapon.playConfigAction.reset_mock()
                weapon.playShotAction()
                weapon.playConfigAction.assert_called_once_with('gunShotAction')

        bone_name, lens_point = self.bridge.OPTIC_LENS_CENTERS[(10208, 21101)]
        lens = object()
        aligned_camera = object()
        bone = Mock(applyPoint=Mock(return_value=lens))
        native_nodes[bone_name] = SimpleNamespace(modelMatrix=bone)
        view = Mock(applyPoint=Mock(return_value=SimpleNamespace(x=0.01, y=0.02, z=0.117092)))
        matrix.side_effect = lambda node: view if node is optic_camera else node.modelMatrix
        optic_camera.applyPoint.return_value = aligned_camera
        del offsets[(10208, 21101)]
        self.assertIs(weapon.getIronSightCameraNode(), native_camera)
        view.applyPoint.assert_called_once_with(lens)
        x, y, setback = optic_camera.applyPoint.call_args.args[0]
        self.assertEqual((x, y), (0.01, 0.02))
        self.assertAlmostEqual(setback, -0.062908)
        self.assertIs(optic_camera.translation, aligned_camera)
        self.assertIs(weapon.getIronSightCenterNode().pos, lens)
        bone.applyPoint.assert_called_with(lens_point)

        native_nodes['HP_center'] = object()
        self.assertIs(weapon.getIronSightCenterNode().pos, lens)
        del native_nodes[bone_name]
        self.assertIs(weapon.getIronSightCenterNode(), native_nodes['HP_center'])

        weapon.playConfigAction.reset_mock()
        self.player.equipState.isIronSightState = False
        self.assertIs(weapon.playShotAction(), native_shot)
        self.player.equipState.isIronSightState = True
        weapon.entityID = 43
        self.assertIs(weapon.playShotAction(), native_shot)
        weapon.entityID = 42
        normal_optic.itemId = 21001
        self.assertIs(weapon.getIronSightCameraNode(), native_camera)
        self.assertIs(weapon.getIronSightCenterNode(), native_center)
        self.assertEqual(weapon.getIronSightNearPlane(), 0.2)
        self.assertIs(weapon.playShotAction(), native_shot)
        weapon.playConfigAction.assert_not_called()

        weapon.weaponID = self.bridge.M16_ID
        normal_optic.itemId = self.bridge.HOLOGRAPHIC_SIGHT_ID
        scoped.itemId = normal_optic.itemId
        bone_name, lens_point = self.bridge.OPTIC_LENS_CENTERS[self.bridge.M16_HOLOGRAPHIC]
        native_nodes[bone_name] = SimpleNamespace(modelMatrix=bone)
        self.assertIs(weapon.getIronSightCameraNode(), native_camera)
        self.assertIn(self.bridge.M16_HOLOGRAPHIC, offsets)
        optic_camera.applyPoint.assert_called_with((0.01, 0.02, 0.0))
        self.assertIs(weapon.getIronSightCenterNode().pos, lens)
        bone.applyPoint.assert_called_with(lens_point)
        self.assertEqual(weapon.getIronSightNearPlane(), 0.2)
        self.assertIs(weapon.playShotAction(), native_shot)

        stock_sight = SimpleNamespace(itemId=0, model=Mock())
        accessory_models = {2: normal_optic, 7: stock_sight}
        weapon.getNormalAccessory = accessory_models.get
        weapon.getIronSightAccessory = {2: scoped}.get
        weapon.updateTelescopeModelVisible()
        update_telescope.assert_called_once_with()
        stock_sight.model.visible.assert_called_once_with(False)
        normal_optic.model.visible.assert_not_called()
        stock_sight.model.visible.reset_mock()
        self.player.equipState.isIronSightState = False
        weapon.updateTelescopeModelVisible()
        self.player.equipState.isIronSightState = True
        normal_optic.itemId = 21101
        weapon.updateTelescopeModelVisible()
        stock_sight.model.visible.assert_not_called()

    def target(self):
        target = SimpleNamespace(hp=10000, lifeCode=0, set_hp=Mock(), set_lifeCode=Mock())
        target.isDead = lambda: target.lifeCode == 2
        self.entities[42] = target
        self.state['local_targets'] = {42: {}}
        return target

    def test_body_hits_use_weapon_damage_and_trigger_native_death_once(self):
        target = self.target()
        self.player.roleName = 'Player <1>'
        self.player.showCombatMsg = Mock()
        self.global_state.rds = SimpleNamespace(ui=SimpleNamespace(
            combatMsgList=SimpleNamespace(widget=object())))
        target.roleName = 'Training bot'
        for expected in (5800, 1600, 0):
            self.commands.attackWithRayWeapon(0, (), (), (), 1, 42, 5 << 5, ())
            self.assertEqual(target.hp, expected)
        self.assertTrue(target.isDead())
        target.set_lifeCode.assert_called_once_with(0)
        self.assertFalse(self.commands.attackWithRayWeapon(0, (), (), (), 1, 42, 5 << 5, ()))
        self.callbacks.assert_called_once()
        self.player.showCombatMsg.assert_called_once_with(('Player &lt;1&gt;', 10203, 'die', 'Training bot'))

    def test_death_box_replaces_corpse_at_its_visible_torso(self):
        target = self.target()
        target.position = (12.0, 5.0, -8.0)
        target.roleName = 'Bot 07'
        bone = SimpleNamespace(position=(12.8, 5.2, -9.1))
        target.getAvatarModel = lambda: SimpleNamespace(node=lambda name: bone)
        spawn_box = Mock(side_effect=lambda *args, **kwargs: self.assertNotIn(42, self.entities))
        self.state['spawn_local_death_box'] = spawn_box
        self.commands.attackWithRayWeapon(0, (), (), (), 1, 42, 1 << 5, ())
        self.callbacks.assert_called_once()
        delay, drop_cb = self.callbacks.call_args.args
        self.assertEqual(delay, 2.0)
        target.position = (80.0, 40.0, -50.0)
        drop_cb()
        drop_cb()
        spawn_box.assert_called_once_with(42, bone.position, name='Bot 07', round_id=None, preferred_weapon=None)

    def test_invalid_corpse_pose_falls_back_to_last_living_position(self):
        target = self.target()
        target.position = (12.0, 5.0, -8.0)
        target.getAvatarModel = lambda: SimpleNamespace(
            node=lambda name: SimpleNamespace(position=(0.0, 0.0, 0.0)))
        spawn_box = self.state['spawn_local_death_box'] = Mock()
        self.state['defeat_local_enemy'](42)
        target.position = (0.0, 0.0, 0.0)
        self.callbacks.call_args.args[1]()
        self.assertEqual(spawn_box.call_args.args[1], (12.0, 5.0, -8.0))

    def test_robot_follow_pose_and_actions_stop_before_native_death(self):
        target = self.target()
        target.position = (2.0, 5.0, -8.0)
        pose = SimpleNamespace(translation=(1.0, 5.0, -8.0))
        target.filter = SimpleNamespace(followTarget=pose)
        target.fireTarget = 1
        target.am = SimpleNamespace(enable=True, matchActualMovement=True)
        target.fashion = SimpleNamespace(stopAction=Mock())
        entry = self.state['local_targets'][42]
        entry.update(motion_matrix=pose, lerp_end=2.0)

        def on_death(old):
            self.assertIs(target.filter.followTarget, pose)
            self.assertEqual(pose.translation, target.position)
            self.assertEqual(entry['lerp_end'], 0.0)
            self.assertNotIn('motion_matrix', entry)
            self.assertEqual(target.fireTarget, 0)
            self.assertFalse(target.am.enable)
            target.fashion.stopAction.assert_called_once_with()

        target.set_lifeCode.side_effect = on_death
        self.commands.attackWithRayWeapon(0, (), (), (), 1, 42, 1 << 5, ())
        target.set_lifeCode.assert_called_once()

    def test_head_damage_and_distributed_hits_use_native_hit_reports(self):
        target = self.target()
        self.commands.attackWithDestributeWeapon(0, (), (), [()], 1, [42], [1 << 5], [()])
        self.assertEqual(target.hp, 0)

    def test_bullet_chip_applies_to_native_hit_damage(self):
        target = self.target()
        self.state['local_chip_bullet_multiplier'] = 1.06
        self.commands.attackWithRayWeapon(0, (), (), (), 1, 42, 5 << 5, ())
        self.assertEqual(target.hp, 5548)

    def test_bullet_chip_callback_uses_real_context_without_double_buff(self):
        from offline_chip_effects import outgoing_damage

        target = self.target()
        profile = {'bullet_damage': 0.10, 'vehicle_damage': 0.20}
        # A stale legacy multiplier must not stack with the callback.
        self.state['local_chip_bullet_multiplier'] = 2.0
        self.state['chip_outgoing_damage'] = lambda damage, context=None: outgoing_damage(
            profile, damage, context)
        self.commands.attackWithRayWeapon(0, (), (), (), 1, 42, 5 << 5, ())
        self.assertEqual(target.hp, 10000 - 4620)
        self.state['local_vehicles'] = {42: {}}
        self.commands.attackWithRayWeapon(0, (), (), (), 1, 42, 5 << 5, ())
        self.assertEqual(target.hp, 0)  # overkill is clamped by native hp path

    def test_ray_mark_accepts_direct_triple_and_reported_point_list(self):
        target = self.target()
        target.position = (9, 8, 7)
        mark = self.state['chip_mark_enemy'] = Mock()
        self.commands.attackWithRayWeapon(0, (), (), (), 1, 42, 5 << 5, (3, 4, 5))
        mark.assert_called_once_with(42, 'bullet', (3, 4, 5))
        mark.reset_mock()
        self.commands.attackWithRayWeapon(0, (), (), (), 1, 42, 5 << 5, [(6, 7, 8)])
        mark.assert_called_once_with(42, 'bullet', (6, 7, 8))

    def test_chip_mark_enemy_gets_native_hit_position(self):
        target = self.target()
        target.position = (9, 8, 7)
        mark = self.state['chip_mark_enemy'] = Mock()
        self.commands.attackWithRayWeapon(0, (), (), (3, 4, 5), 1, 42, 5 << 5, ())
        mark.assert_called_once_with(42, 'bullet', (3, 4, 5))
        self.commands.attackWithDestributeWeapon(0, (), (), [()], 1, [42],
                                                 [5 << 5], [(6, 7, 8)])
        mark.assert_called_with(42, 'bullet', (6, 7, 8))
        self.commands.attackWithRayWeapon(0, (), (), (), 1, 42, 5 << 5, ())
        mark.assert_called_with(42, 'bullet', (9, 8, 7))

    def test_real_throw_does_not_fire_local_explosion(self):
        weapon = self.guns[0]
        weapon.isThrow = True
        throw = weapon.realThrowGrenade = Mock(return_value='native')
        self.state['chip_explode'] = Mock()
        self.install()  # install after the throwing weapon is registered
        self.assertEqual(weapon.realThrowGrenade(), 'native')
        throw.assert_called_once_with()
        self.state['chip_explode'].assert_not_called()

    def test_unregistered_entities_do_not_take_local_target_damage(self):
        target = self.target()
        self.state['local_targets'].clear()
        self.assertFalse(self.commands.attackWithRayWeapon(0, (), (), (), 1, 42, 5 << 5, ()))
        self.assertEqual(target.hp, 10000)

    def test_round_damage_caps_overkill_and_defeat_is_counted_once(self):
        self.target()
        self.state['local_targets'][42]['round_id'] = 7
        self.state['local_round'] = {'id': 7, 'phase': 'active', 'damage': 0}
        notify = self.state['on_local_enemy_defeated'] = Mock()
        self.commands.attackWithRayWeapon(0, (), (), (), 1, 42, 1 << 5, ())
        self.assertEqual(self.state['local_round']['damage'], 10000)
        notify.assert_called_once_with(42, True)
        self.assertFalse(self.state['defeat_local_enemy'](42))
        notify.assert_called_once()

    def test_zone_defeat_does_not_grant_player_kill(self):
        target = self.target()
        target.hp = 0
        notify = self.state['on_local_enemy_defeated'] = Mock()
        self.assertTrue(self.state['defeat_local_enemy'](42, False))
        self.assertEqual(self.state.get('battle_kills', 0), 0)
        notify.assert_called_once_with(42, False)


if __name__ == '__main__':
    unittest.main()
