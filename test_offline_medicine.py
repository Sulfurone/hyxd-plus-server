"""Medicine casts must drive native animation and consume only on completion."""
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


class MedicineTests(unittest.TestCase):
    def setUp(self):
        self.pending, self.state, self.calls = [], {}, []
        self.item = SimpleNamespace(uuid=12, itemId=50102, cwrap=2)
        class Player(SimpleNamespace):
            def checkStatus_cancel(owner, event, exclude=()):
                if owner.isDoingAction and 'ACTION_SPELL_ST' not in (exclude or ()):
                    self.commands.cancelAction(event)

        self.player = Player(id=77, yaw=1.2, hp=3000, maxHp=10000,
            power=0, position=(0, 0, 0), inWorld=True, isDoingAction=False,
            inParachuting=lambda: False, useItemOfDrugChecker=lambda item: True,
            set_hp=Mock(), set_power=Mock())
        self.player.useItemBeginSpell = lambda *args: self.calls.append(('begin_item', args))
        self.player.useItemEndSpell = lambda *args: self.calls.append(('end_item', args))

        def start(*args):
            self.calls.append(('start_action', args))
            self.player.isDoingAction = True

        def end(*args):
            self.calls.append(('end_action', args))
            self.player.isDoingAction = False

        self.player.startActionProgress = Mock(side_effect=start)
        self.player.startActionProgress.im_func = SimpleNamespace(func_globals={
            'const': SimpleNamespace(ACT_USING_ITEM=5, CT_MOVE='MOVE')})
        self.player.endActionProgress = Mock(side_effect=end)
        self.player.clientEquipsAndInv = SimpleNamespace(
            getItemInInv=lambda uid: self.item if uid == self.item.uuid and self.item.cwrap else None,
            removeInvItem=lambda uid, count: setattr(self.item, 'cwrap', self.item.cwrap - count))
        self.commands = SimpleNamespace(useCommonItem=Mock(), cancelAction=Mock())
        self.original_use = self.commands.useCommonItem
        self.original_cancel = self.commands.cancelAction
        self.globals = SimpleNamespace(isOffline=True)
        patcher = patch.dict(sys.modules, {
            'gameglobal': self.globals,
            'BigWorld': SimpleNamespace(player=lambda: self.player,
                callback=lambda delay, func: self.pending.append(func))})
        patcher.start()
        self.addCleanup(patcher.stop)
        spec = importlib.util.spec_from_file_location('_medicine_test',
            Path(__file__).with_name('offline_medicine.py'))
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.now = 1000
        self.module.time = SimpleNamespace(time=lambda: self.now)
        self.drugs = {50102: {'csmItemAction': 50102, 'spellTime': 6,
                            'hpRecoveryImmediately': 6000, 'maxRecovery': 10000}}
        self.refresh = Mock()
        self.install()

    def install(self):
        self.module.install(self.player, self.state, Mock(), self.commands, self.drugs, self.refresh)

    def test_cast_stows_weapon_and_starts_native_action_and_bar(self):
        self.assertTrue(self.commands.useCommonItem(12, 1))
        self.player.startActionProgress.assert_called_once_with(6, 50102, 77, True, 1.2, 5)
        self.assertEqual(self.item.cwrap, 2)
        self.assertEqual(self.player.hp, 3000)

    def test_success_finishes_animation_restores_weapon_and_consumes_once(self):
        self.commands.useCommonItem(12, 1)
        self.now += 6
        callback = self.pending.pop(0)
        callback()
        callback()
        self.assertEqual(self.player.hp, 9000)
        self.assertEqual(self.item.cwrap, 1)
        self.player.endActionProgress.assert_called_once_with(True, 50102)
        self.assertEqual(self.calls[-2:], [('end_action', (True, 50102)), ('end_item', (True, 12, 1))])
        self.refresh.assert_called_once_with(self.player)

    def test_chip_native_duration_shortens_the_cast_and_consumes_the_same_amount(self):
        self.state['local_chip_medicine_duration'] = 0.7
        self.commands.useCommonItem(12, 1)
        duration = 6 * 0.7
        self.assertAlmostEqual(self.player.startActionProgress.call_args.args[0], duration)
        self.now += duration - 0.01
        self.pending.pop(0)()
        self.assertEqual(self.player.hp, 3000)
        self.assertEqual(self.item.cwrap, 2)
        self.now += 0.02
        self.pending.pop(0)()
        self.assertEqual(self.player.hp, 9000)
        self.assertEqual(self.item.cwrap, 1)

    def test_level_three_medicine_duration_ignores_legacy_rate(self):
        self.state['local_chip_medicine_duration'] = 0.5
        self.state['local_chip_medicine_rate'] = 3
        self.commands.useCommonItem(12, 1)
        duration = 6 * 0.5
        self.assertAlmostEqual(self.player.startActionProgress.call_args.args[0], duration)
        self.now += duration - 0.01
        self.pending.pop(0)()
        self.assertEqual(self.player.hp, 3000)
        self.assertEqual(self.item.cwrap, 2)
        self.now += 0.02
        self.pending.pop(0)()
        self.assertEqual(self.player.hp, 9000)
        self.assertEqual(self.item.cwrap, 1)

    def test_cancel_stops_animation_bar_and_keeps_item(self):
        self.commands.useCommonItem(12, 1)
        self.assertTrue(self.commands.cancelAction(9))
        self.now += 10
        self.pending.pop(0)()
        self.player.endActionProgress.assert_called_once_with(False, 50102)
        self.assertEqual(self.calls[-1], ('end_item', (False, 12, 1)))
        self.assertEqual(self.item.cwrap, 2)
        self.assertEqual(self.player.hp, 3000)

    def test_walking_during_cast_finishes_and_consumes_once(self):
        self.commands.useCommonItem(12, 1)
        self.player.checkStatus_cancel('MOVE')
        self.player.position = (3, 0, 0)
        self.now += 2
        self.pending.pop(0)()
        self.assertIn('active_spell_token', self.state)
        self.assertEqual(self.item.cwrap, 2)
        self.player.position = (9, 0, 5)
        self.now += 4
        tick = self.pending.pop(0)
        tick()
        tick()
        self.assertEqual(self.item.cwrap, 1)
        self.assertEqual(self.player.hp, 9000)
        self.player.endActionProgress.assert_called_once_with(True, 50102)

    def test_other_native_actions_still_cancel_medicine(self):
        self.commands.useCommonItem(12, 1)
        self.player.checkStatus_cancel('JUMP')
        self.now += 8
        self.pending.pop(0)()
        self.assertNotIn('active_spell_token', self.state)
        self.assertEqual(self.item.cwrap, 2)
        self.assertEqual(self.player.hp, 3000)

    def test_hot_reload_invalidates_old_completion(self):
        self.commands.useCommonItem(12, 1)
        old_callback = self.pending.pop(0)
        self.install()
        self.now += 10
        old_callback()
        self.assertEqual(self.item.cwrap, 2)
        self.assertEqual(self.player.hp, 3000)
        self.assertFalse(self.player.isDoingAction)

    def test_begin_failure_cleans_up_started_item_ui(self):
        self.player.startActionProgress.side_effect = RuntimeError('missing animation')
        self.assertFalse(self.commands.useCommonItem(12, 1))
        self.assertNotIn('active_spell_token', self.state)
        self.assertEqual(self.calls[-1], ('end_item', (False, 12, 1)))

    def test_online_calls_use_original_commands(self):
        self.globals.isOffline = False
        self.commands.useCommonItem(12, 1)
        self.commands.cancelAction(4)
        self.original_use.assert_called_once_with(12, 1)
        self.original_cancel.assert_called_once_with(4)
        self.player.startActionProgress.assert_not_called()


if __name__ == '__main__':
    unittest.main()
