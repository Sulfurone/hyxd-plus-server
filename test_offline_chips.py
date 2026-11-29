"""Chip UI/loadout regression tests driven by the native evidence dump.

Expectations (IDs, levels, effect fractions) come from
``test_fixtures/chips/native-chip-data.json`` and the level-1/2/3 descriptions; the
Python 2 panel/controller surfaces are mocked with ``im_func.func_globals``
metadata.  Effect execution itself is tested in test_offline_chip_effects.py.
"""
import importlib.util
import json
from pathlib import Path
import re
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).parent
EVIDENCE = ROOT / 'test_fixtures' / 'chips' / 'native-chip-data.json'

# Native description phrases, escaped to keep the source ASCII-clean.
RELOAD_PHRASE = r'\u88c5\u5f39\u901f\u5ea6\u63d0\u5347(\d+)%'
MEDICINE_PHRASE = r'\u4f7f\u7528\u836f\u54c1/\u996e\u54c1\u901f\u5ea6\u52a0\u5feb(\d+)%'
EQUIPMENT_PHRASE = r'\u5207\u6362\u6218\u672f\u88c5\u5907\u901f\u5ea6\u63d0\u5347(\d+)%'
REVIVE_PHRASE = r'\u6551\u52a9\u961f\u53cb\u901f\u5ea6\u52a0\u5feb(\d+)%'
MOVEMENT_PHRASE = r'\u79fb\u52a8\u901f\u5ea6\u589e\u52a0(\d+)%'
FALL_PHRASE = r'\u9ad8\u5904\u5760\u843d\u51cf\u4f24(\d+)%'
BULLET_PHRASE = r'\u589e\u52a0\u5b50\u5f39\u4f24\u5bb3(\d+)%'
VEHICLE_PHRASE = r'\u589e\u52a0\u5b50\u5f39\u5bf9\u8f7d\u5177\u989d\u5916\u4f24\u5bb3(\d+)%'


def load_chips():
    spec = importlib.util.spec_from_file_location('_chips_under_test',
                                                  ROOT / 'offline_chips.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def native_method(func, globs):
    func.im_func = SimpleNamespace(func_globals=globs)
    return func


def lobby_override(proxy, name, local, active):
    cls = proxy.__class__
    saved = '_hypLobbyOriginal_' + name
    original = getattr(cls, saved, getattr(cls, name))
    setattr(cls, saved, original)

    def method(instance, *args, **kwargs):
        if active():
            return local(instance, *args, **kwargs)
        return original(instance, *args, **kwargs)

    setattr(cls, name, method)


def as_object(value):
    if not isinstance(value, dict):
        return value
    obj = SimpleNamespace()
    for key, item in value.items():
        setattr(obj, key, item)
    return obj


class FakeIcon:
    def __init__(self):
        self.frames = []

    def gotoAndStop(self, frame):
        self.frames.append(frame)


class FakeLevelRow:
    def __init__(self):
        self.visible = True
        self.lvIcon = FakeIcon()
        self.opMc = SimpleNamespace(visible=True)
        self.descMc = SimpleNamespace(htmlText='')
        self.listeners = []

    def addEventListener(self, *args):
        self.listeners.append(args)


class FakeSlot:
    def __init__(self):
        self.visible = True
        self.dragable = True
        self.selected = None
        self.tag = None
        self.slot_data = None
        self.lock_tag = None

    def setItemSlotData(self, data):
        self.slot_data = data

    def setLockTag(self, value):
        self.lock_tag = value

    def setTagState(self, tag):
        self.tag = tag


class FakeRow:
    def __init__(self):
        self.itemId = None
        self.chipName = SimpleNamespace(text='')
        self.unlockTxt = SimpleNamespace(visible=True)
        self.lvUpIcon = SimpleNamespace(visible=True)
        self.lvIcon = FakeIcon()
        self.slot = FakeSlot()
        self.frames = []
        self.listeners = []

    def gotoAndStop(self, frame):
        self.frames.append(frame)

    def addEventListener(self, *args):
        self.listeners.append(args)


class FakeChipList:
    def __init__(self):
        self.itemRenderer = None
        self.lableFunction = None
        self.dataArray = None
        self.validations = 0
        self.refreshes = 0

    def validateNow(self):
        self.validations += 1

    def refreshAllItems(self):
        self.refreshes += 1


class FakeWidget:
    def __init__(self):
        self.visible = False
        self.nameText = SimpleNamespace(text='')
        self.equipBtn = SimpleNamespace(enabled=True, listeners=[])
        self.equipBtn.addEventListener = lambda *args: self.equipBtn.listeners.append(args)
        self.lv1Mc, self.lv2Mc, self.lv3Mc = FakeLevelRow(), FakeLevelRow(), FakeLevelRow()
        self.videoBtn = SimpleNamespace(visible=True)
        self.chipList = FakeChipList()


class ChipPanel:
    def initUI(self):
        return None

    def initPanel(self, widget):
        return None

    def refreshChipList(self):
        self.widget.chipList.refreshAllItems()

    def unRegisterPanel(self):
        return None


class FakeController:
    base_speed = 2.0

    def __init__(self):
        self.speedMultiplier = 0.0
        self.lockedSpeed = False
        self.recalcSpeed = Mock()

    def _calcSpeedMultiplier(self):
        self.speedMultiplier = self.base_speed
        return self.speedMultiplier


class ChipRegressionTests(unittest.TestCase):
    def setUp(self):
        self.module = load_chips()
        with open(EVIDENCE, encoding='utf-8') as stream:
            self.evidence = json.load(stream)
        self.state = {}
        self.log = Mock()

    # ---- evidence helpers -------------------------------------------------
    def level_desc(self, item_id, level):
        return self.evidence['levelRows']['(%d, %d)' % (item_id, level)]['desc']

    def declared(self, item_id, level, phrase):
        match = re.search(phrase, self.level_desc(item_id, level))
        self.assertIsNotNone(match, 'missing phrase for %r lv%d' % (item_id, level))
        return int(match.group(1)) / 100.0

    def build_native_globals(self):
        items = dict((int(key), value) for key, value in self.evidence['items'].items())
        levels = {}
        for key, value in self.evidence['levelRows'].items():
            match = re.match(r'\((\d+), (\d+)\)', key)
            if match:
                levels[int(match.group(1)), int(match.group(2))] = value
        return {
            'events': SimpleNamespace(MOUSE_CLICK='mouseClick'),
            'ASObject': as_object,
            'uiUtils': SimpleNamespace(
                getSlotDataByItemId=lambda item_id, **kw: ('slot', item_id, kw)),
            'uiConst': SimpleNamespace(ITEM_ICON_IMAGE_RES_256='res256',
                                       SLOT_LEFT_TOP_EQUIP='equipTag',
                                       SLOT_TAG_STATE_NONE='noneTag'),
            'IDD': SimpleNamespace(data=items),
            'ICLD': SimpleNamespace(data=levels),
            'clientConst': SimpleNamespace(ITEMNAME_DATATYPE_STORE=7),
        }

    def make_player(self, ratio=1.0):
        return SimpleNamespace(loadAmmoSpeedAddRatio=ratio,
                               ap=SimpleNamespace(recalcSpeed=Mock()))

    # ---- ids / profiles ---------------------------------------------------
    def test_supported_ids_and_levels_cover_native_evidence(self):
        ids = set(int(key[1:-1].split(',')[0]) for key in self.evidence['levelRows'])
        self.assertEqual(set(self.module.CHIPS), ids)
        self.assertEqual(self.module.LEVELS, (1, 2, 3))

    def test_profile_fractions_match_native_descriptions(self):
        for level, reload, medicine, equipment, revive in (
                (1, 40, 30, 0, 0), (2, 50, 30, 30, 20), (3, 60, 50, 50, 50)):
            profile = self.module.get_profile(3006, level)
            self.assertAlmostEqual(profile.get('reload_speed', 0), reload / 100.0)
            self.assertAlmostEqual(profile.get('medicine_speed', 0), medicine / 100.0)
            self.assertEqual(profile.get('equipment_speed', 0), equipment / 100.0)
            self.assertEqual(profile.get('revive_speed', 0), revive / 100.0)
            if equipment:
                self.assertAlmostEqual(self.declared(3006, level, EQUIPMENT_PHRASE),
                                       equipment / 100.0)
        for level, move, fall in ((1, 7, 0), (2, 9, 50), (3, 12, 100)):
            profile = self.module.get_profile(3012, level)
            self.assertAlmostEqual(profile.get('move_speed', 0), move / 100.0)
            self.assertAlmostEqual(profile.get('fall_reduction', 0), fall / 100.0)
            self.assertAlmostEqual(self.declared(3012, level, MOVEMENT_PHRASE), move / 100.0)
        for level, bullet, vehicle in ((1, 6, 0), (2, 6, 15), (3, 10, 20)):
            profile = self.module.get_profile(3020, level)
            self.assertAlmostEqual(profile.get('bullet_damage', 0), bullet / 100.0)
            self.assertAlmostEqual(profile.get('vehicle_damage', 0), vehicle / 100.0)
            if vehicle:
                self.assertAlmostEqual(self.declared(3020, level, VEHICLE_PHRASE),
                                       vehicle / 100.0)

    def test_unknown_ids_and_levels_normalise(self):
        self.assertEqual(self.module.normalise(9999, 9), (0, 1))
        self.assertEqual(self.module.normalise(3305, 3), (3305, 3))
        self.assertEqual(self.module.get_profile(9999, 9)['item_id'], 0)

    # ---- loadout ----------------------------------------------------------
    def test_apply_loadout_uses_profile_levels_without_stacking(self):
        player = self.make_player()
        self.module.apply_loadout(player, self.state, 3006, 1)
        self.assertAlmostEqual(player.loadAmmoSpeedAddRatio, 1.4)
        self.assertEqual(self.state['active_local_chip_level'], 1)
        # rate = 1/duration: 0.7 duration -> 1/0.7, 0.5 duration -> 2.0
        self.assertAlmostEqual(self.state['local_chip_medicine_rate'], 1 / 0.7)
        for level, reload, medicine in ((2, 1.5, 1 / 0.7), (3, 1.6, 2.0), (3, 1.6, 2.0)):
            self.module.apply_loadout(player, self.state, 3006, level)
            self.assertAlmostEqual(player.loadAmmoSpeedAddRatio, reload)
            self.assertAlmostEqual(self.state['local_chip_medicine_rate'], medicine)
            self.assertEqual(self.state['active_local_chip_level'], level)
        self.assertAlmostEqual(self.state['local_chip_base_reload_speed'], 1.0)

    def test_switching_and_unequipping_reset_all_level_effects(self):
        player = self.make_player()
        self.module.apply_loadout(player, self.state, 3020, 3)
        self.assertAlmostEqual(player.loadAmmoSpeedAddRatio, 1.0)
        self.assertEqual(self.state['active_local_chip_level'], 3)
        self.assertAlmostEqual(self.state['local_chip_bullet_multiplier'], 1.10)
        self.assertAlmostEqual(self.state['local_chip_profile']['vehicle_damage'], 0.2)
        self.module.apply_loadout(player, self.state, 3012, 2)
        self.assertEqual(self.state['active_local_chip'], 3012)
        self.assertAlmostEqual(self.state['local_chip_profile']['move_speed'], 0.09)
        self.assertAlmostEqual(self.state['local_chip_profile']['fall_reduction'], 0.5)
        self.assertAlmostEqual(self.state['local_chip_bullet_multiplier'], 1.0)
        self.assertAlmostEqual(player.loadAmmoSpeedAddRatio, 1.0)
        self.module.apply_loadout(player, self.state, 0)
        self.assertEqual(self.state['active_local_chip'], 0)
        self.assertEqual(self.state['active_local_chip_level'], 1)
        self.assertAlmostEqual(player.loadAmmoSpeedAddRatio, 1.0)
        self.assertAlmostEqual(self.state['local_chip_medicine_rate'], 1.0)
        self.assertAlmostEqual(self.state['local_chip_bullet_multiplier'], 1.0)

    def test_reapply_callback_uses_selected_chip_and_level(self):
        player = self.make_player()
        self.state.update(local_chip_selected=3006, local_chip_selected_level=2)
        reapply = self.module.install_reapply(lambda: player, self.state)
        self.assertIs(self.state['apply_local_chip_loadout'], reapply)
        self.assertAlmostEqual(reapply().get('reload_speed', 0), 0.5)
        self.assertAlmostEqual(player.loadAmmoSpeedAddRatio, 1.5)
        other = self.make_player()
        reapply(other)
        self.assertAlmostEqual(other.loadAmmoSpeedAddRatio, 1.5)

    # ---- panel ------------------------------------------------------------
    def build_panel(self, active=None):
        native = self.build_native_globals()
        ChipPanel.initUI = native_method(ChipPanel.initUI, native)
        panel = ChipPanel()
        self.module.install_panel(panel, self.state, self.log, lobby_override,
                                  active or (lambda: True))
        self.widget = FakeWidget()
        panel.initPanel(self.widget)
        return panel

    def click_row(self, panel, item_id):
        row = FakeRow()
        self.widget.chipList.lableFunction(None, None, None, [{'itemId': item_id}, row])
        row.listeners[0][1](None, None, None, [{'currentTarget': row}])
        return row

    def click_level(self, panel, level):
        panel._localChipLevelHandlers[level - 1]()

    def test_panel_lists_all_supported_chips_and_none(self):
        panel = self.build_panel()
        self.assertEqual(self.widget.chipList.dataArray,
                         [{'itemId': item_id} for item_id in range(3004, 3021)] + [{'itemId': 0}])
        self.assertEqual(self.widget.chipList.itemRenderer, 'ChipPanel_ChipItem')
        self.assertEqual(len(self.widget.equipBtn.listeners), 1)
        self.assertEqual(len(panel._localChipLevelHandlers), 3)

    def test_level_rows_show_all_three_native_descriptions(self):
        panel = self.build_panel()
        self.click_row(panel, 3012)
        self.assertEqual(panel.selectItemId, 3012)
        self.assertEqual(self.widget.nameText.text,
                         self.evidence['items']['3012']['nameChs'])
        for level in (1, 2, 3):
            row = getattr(self.widget, 'lv%dMc' % level)
            self.assertTrue(row.visible)
            self.assertEqual(row.lvIcon.frames, ['level%d' % level])
            self.assertEqual(row.opMc.visible, level == 1)
            self.assertEqual(row.descMc.htmlText,
                             self.level_desc(3012, level).replace('\n', '<br/>'))
        self.assertTrue(self.widget.equipBtn.enabled)

    def test_level_click_then_equip_records_selected_level(self):
        panel = self.build_panel()
        self.click_row(panel, 3006)
        self.click_level(panel, 3)
        self.assertEqual(panel.selectLevel, 3)
        self.assertTrue(self.widget.lv3Mc.opMc.visible)
        self.widget.equipBtn.listeners[0][1]()
        self.assertEqual(self.state['local_chip_selected'], 3006)
        self.assertEqual(self.state['local_chip_selected_level'], 3)
        self.log.assert_any_call('Local chip equipped item=3006 level=3')
        self.assertIn('\u5df2\u88c5\u5907', self.widget.nameText.text)
        self.assertFalse(self.widget.equipBtn.enabled)

    def test_reopening_panel_shows_equipped_level(self):
        panel = self.build_panel()
        self.click_row(panel, 3020)
        self.click_level(panel, 2)
        self.widget.equipBtn.listeners[0][1]()
        self.widget = FakeWidget()
        panel.initPanel(self.widget)
        self.assertEqual(panel.selectItemId, 3020)
        self.assertEqual(panel.selectLevel, 2)
        self.assertTrue(self.widget.lv2Mc.opMc.visible)
        self.assertFalse(self.widget.equipBtn.enabled)

    def test_unsupported_chip_cannot_be_equipped(self):
        panel = self.build_panel()
        row = self.click_row(panel, 9999)
        self.assertEqual(panel.selectItemId, 9999)
        self.assertFalse(self.widget.lv1Mc.visible)
        self.widget.equipBtn.listeners[0][1]()
        self.assertEqual(self.state.get('local_chip_selected', 0), 0)
        self.assertFalse(any('equipped item=9999' in str(call)
                             for call in self.log.call_args_list))

    def test_render_uses_equipped_level_slot_metadata(self):
        panel = self.build_panel()
        self.click_row(panel, 3006)
        self.click_level(panel, 2)
        self.widget.equipBtn.listeners[0][1]()
        row = FakeRow()
        self.widget.chipList.lableFunction(None, None, None, [{'itemId': 3006}, row])
        self.assertEqual(row.slot.tag, {'leftTop': 'equipTag'})
        self.assertFalse(row.slot.dragable)
        self.assertIs(row.slot.lock_tag, False)
        self.assertEqual(row.slot.slot_data[1], 3006)
        self.assertEqual(row.slot.slot_data[2]['extraInfo']['lv'], 2)
        self.assertEqual(row.slot.slot_data[2]['extraInfo']['nameType'],
                         self.build_native_globals()['clientConst'].ITEMNAME_DATATYPE_STORE)
        other = FakeRow()
        self.widget.chipList.lableFunction(None, None, None, [{'itemId': 3012}, other])
        self.assertEqual(other.slot.tag, {'leftTop': 'noneTag'})

    def test_close_panel_ignores_further_input(self):
        panel = self.build_panel()
        panel.unRegisterPanel()
        self.assertIsNone(panel.widget)
        self.assertIsNone(panel.selectLevel)
        self.click_row(panel, 3006)
        self.assertEqual(self.state.get('local_chip_selected', 0), 0)

    # ---- movement ---------------------------------------------------------
    def build_movement(self, active=None):
        native_method(FakeController._calcSpeedMultiplier,
                      {'native': self.evidence['movementFunction']})
        player = SimpleNamespace(ap=FakeController(),
                                 inParachuting=lambda: False,
                                 isOnPlane=lambda: False,
                                 isOnVehicle=lambda: False)
        self.state['local_chip_profile'] = self.module.get_profile(3012, 1)
        self.module.install_movement(player, self.state, lobby_override,
                                     active or (lambda: True))
        return player

    def current_speed(self, player, controller=None):
        controller = controller if controller is not None else player.ap
        controller._calcSpeedMultiplier()
        return controller.speedMultiplier

    def test_movement_bonus_follows_profile_level(self):
        player = self.build_movement()
        saved = getattr(FakeController, '_hypLobbyOriginal__calcSpeedMultiplier')
        metadata = saved.im_func.func_globals['native']
        self.assertEqual(metadata['arguments'], ['self'])
        self.assertTrue({'speedMultiplier', 'moveState',
                         'getSpeedRatioByActiveWeapon'}.issubset(set(metadata['names'])))
        self.assertAlmostEqual(self.current_speed(player), 2.0 * 1.07)
        self.state['local_chip_profile'] = self.module.get_profile(3012, 3)
        self.assertAlmostEqual(self.current_speed(player), 2.0 * 1.12)
        self.state['local_chip_profile'] = self.module.get_profile(3020, 3)
        self.assertAlmostEqual(self.current_speed(player), 2.0)

    def test_movement_bonus_excluded_for_parachute_plane_vehicle_and_lock(self):
        player = self.build_movement()
        for method in ('inParachuting', 'isOnPlane', 'isOnVehicle'):
            setattr(player, method, lambda: True)
            self.assertAlmostEqual(self.current_speed(player), 2.0)
            setattr(player, method, lambda: False)
        player.ap.lockedSpeed = True
        self.assertAlmostEqual(self.current_speed(player), 2.0)

    def test_movement_bonus_applies_only_to_player_controller(self):
        player = self.build_movement()
        self.assertAlmostEqual(self.current_speed(player, FakeController()), 2.0)
        self.assertAlmostEqual(self.current_speed(player), 2.0 * 1.07)

    def test_movement_override_respects_active_flag(self):
        player = self.build_movement(active=lambda: False)
        self.assertAlmostEqual(self.current_speed(player), 2.0)


if __name__ == '__main__':
    unittest.main()
