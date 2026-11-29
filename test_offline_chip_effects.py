"""Pure and installed chip effect hooks; no live module is modified."""
import importlib.util
from pathlib import Path
import re
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).parent
SUMMARY = ROOT / 'test_fixtures' / 'chips' / 'native-chip-summary.md'
DATA = ROOT / 'test_fixtures' / 'chips' / 'native-chip-data.json'

spec = importlib.util.spec_from_file_location('_effects_under_test',
                                              ROOT / 'offline_chip_effects.py')
effects = importlib.util.module_from_spec(spec)
spec.loader.exec_module(effects)


class EffectTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        patcher = patch.object(effects.time, 'time', lambda: self.now)
        patcher.start()
        self.addCleanup(patcher.stop)

    # ---- contract / evidence ---------------------------------------------
    def test_contract_keys_have_neutral_defaults(self):
        profile = effects.make_profile({})
        for key in effects.BONUS_KEYS + effects.RANGE_KEYS:
            self.assertEqual(profile[key], 0.0, key)
        for key in effects.BOOLEAN_KEYS:
            self.assertIs(profile[key], False, key)

    def test_profile_ignores_unknown_keys_and_none(self):
        profile = effects.make_profile({'bullet_damage': 0.06, 'unknown': 99,
                                        'move_speed': None})
        self.assertEqual(profile['bullet_damage'], 0.06)
        self.assertEqual(profile['move_speed'], 0.0)
        self.assertNotIn('unknown', profile)

    def test_generated_profiles_match_contract_keys(self):
        import json
        with open(ROOT / 'test_fixtures' / 'chips' / 'profiles.json', encoding='utf-8') as stream:
            profiles = json.load(stream)
        keys = set()
        for profile in profiles.values():
            keys.update(profile)
        metadata = {'item_id', 'level', 'skill_ids', 'name', 'desc'}
        self.assertEqual(keys - metadata, set(effects.ALL_KEYS))

    def test_evidence_has_19_ids_times_three_levels(self):
        with open(SUMMARY, encoding='utf-8') as stream:
            summary = stream.read()
        ids = re.findall(r'^(\d{4}) ', summary, re.M)
        self.assertEqual(len(ids), 19)
        self.assertEqual(len(re.findall(r'^\s+Lv[123] ', summary, re.M)), 19 * 3)
        self.assertEqual(set(ids), set(str(i) for i in range(3004, 3021)) | {'3305', '3307'})
        import json
        with open(DATA, encoding='utf-8') as stream:
            data = json.load(stream)
        self.assertEqual(len(data['levelRows']), 19 * 3)

    # ---- pure math --------------------------------------------------------
    def test_bonus_reduction_and_duration_math(self):
        self.assertAlmostEqual(effects.apply_bonus(100, 0.4), 140)
        self.assertAlmostEqual(effects.apply_reduction(100, 0.45), 55)
        self.assertAlmostEqual(effects.apply_reduction(100, 2.0), 0.0)
        self.assertAlmostEqual(effects.apply_bonus(100, 1.7), 270)
        self.assertAlmostEqual(effects.duration_with_speed(6, 0.5), 4)

    # ---- damage -----------------------------------------------------------
    def test_outgoing_damage_follows_context(self):
        profile = effects.make_profile({'bullet_damage': 0.10, 'vehicle_damage': 0.15,
                                        'explosion_damage': 0.40,
                                        'explosion_falloff_reduction': 0.15,
                                        'downed_damage': 0.20})
        self.assertAlmostEqual(effects.outgoing_damage(profile, 100,
                               {'kind': 'bullet'}), 110)
        self.assertAlmostEqual(effects.outgoing_damage(profile, 100,
                               {'kind': 'bullet', 'vehicle': True}), 126.5)
        self.assertAlmostEqual(effects.outgoing_damage(profile, 100,
                               {'kind': 'explosion'}), 140)
        self.assertAlmostEqual(effects.outgoing_damage(profile, 100,
                               {'kind': 'explosion', 'distance': 50,
                                'max_distance': 100}), 150.5)
        self.assertAlmostEqual(effects.outgoing_damage(profile, 100,
                               {'kind': 'bullet', 'downed': True}), 132)

    def test_incoming_damage_by_kind(self):
        profile = effects.make_profile({'bullet_reduction': 0.20,
                                        'explosion_reduction': 0.60,
                                        'fall_reduction': 1.0})
        self.assertAlmostEqual(effects.incoming_damage(profile, 100,
                               {'kind': 'bullet'}), 80)
        self.assertAlmostEqual(effects.incoming_damage(profile, 100,
                               {'kind': 'explosion'}), 40)
        self.assertAlmostEqual(effects.incoming_damage(profile, 100,
                               {'kind': 'fall'}), 0)
        self.assertEqual(effects.incoming_damage(effects.make_profile({}), 100), 100)

    # ---- marking / footsteps ---------------------------------------------
    def test_enemy_marking_uses_kind_seconds_and_expires(self):
        state = {}
        profile = effects.make_profile({'bullet_mark_seconds': 12,
                                        'explosion_mark_seconds': 12,
                                        'thrower_mark_seconds': 6})
        self.assertEqual(effects.mark_enemy(profile, state, 7, 'bullet'), 1012)
        self.assertEqual(effects.mark_enemy(profile, state, 8, 'explosion'), 1012)
        self.assertEqual(effects.mark_enemy(profile, state, 9, 'thrower'), 1006)
        self.assertTrue(effects.is_marked(state, 7))
        self.now = 1013
        self.assertFalse(effects.is_marked(state, 7))
        self.assertNotIn(7, state['chip_marks'])
        self.assertFalse(effects.mark_enemy(effects.make_profile({}), state, 10))

    def test_footstep_noise_and_hearing_range(self):
        state = {}
        quiet = effects.make_profile({'footstep_reduction': 0.75, 'hearing_range': 20})
        self.assertAlmostEqual(effects.footstep_noise(quiet, 1.0), 0.25)
        self.assertTrue(effects.hear_footstep(quiet, state, 4, 4, loudness=0.25))
        self.assertTrue(effects.heard_recently(state, 4))
        self.assertFalse(effects.hear_footstep(quiet, state, 5, 21, loudness=1.0))
        silent = effects.make_profile({'footstep_reduction': 1.0, 'hearing_range': 30})
        self.assertEqual(effects.footstep_noise(silent), 0.0)
        self.assertFalse(effects.hear_footstep(silent, state, 6, 1, loudness=0.0))
        self.assertFalse(effects.hear_footstep(effects.make_profile({}), state, 7, 1))

    # ---- traps / flash / detection ---------------------------------------
    def test_trap_detection_jamming_and_delay(self):
        state = {}
        profile = effects.make_profile({'mine_detection_range': 12,
                                        'radar_jam_range': 60, 'mine_delay': 3})
        self.assertTrue(effects.detect_trap(profile, state, 11, 12, owner_id=99))
        self.assertEqual(state['chip_detected_traps'][11]['owner'], 99)
        self.assertFalse(effects.detect_trap(profile, state, 12, 13))
        self.assertEqual(effects.radar_jam(profile), 60)
        self.assertEqual(effects.mine_trigger_delay(profile, 1), 4)
        self.assertEqual(effects.radar_jam(effects.make_profile({})), 0)

    def test_flash_duration_and_detection_flags(self):
        profile = effects.make_profile({'flash_reduction': 0.5})
        self.assertEqual(effects.flash_duration(profile, 8), 4)
        immune = effects.make_profile({'flash_reduction': 1.0,
                                       'radar_immune': True, 'thermal_immune': True,
                                       'heartbeat_immune': True,
                                       'hit_feedback_hidden': True})
        self.assertEqual(effects.flash_duration(immune, 8), 0)
        self.assertTrue(effects.is_immune(immune, 'radar'))
        self.assertTrue(effects.is_immune(immune, 'thermal'))
        self.assertTrue(effects.is_immune(immune, 'heartbeat'))
        self.assertTrue(effects.hit_feedback_hidden(immune))
        self.assertFalse(effects.is_immune(immune, 'sonar'))

    # ---- equipment / downed / movement -----------------------------------
    def test_dual_wield_carry_and_downed_state(self):
        profile = effects.make_profile({'dual_wield': True, 'carry_capacity': 80,
                                        'downed_shoot': True, 'downed_reload': True,
                                        'downed_duration': 0.5, 'downed_damage': 0.2})
        self.assertTrue(effects.dual_wield(profile))
        self.assertEqual(effects.carry_limit(profile, 100), 180)
        self.assertEqual(effects.down_state(profile, 10, 100),
                         {'can_shoot': True, 'can_reload': True,
                          'duration': 15.0, 'damage': 120.0})

    def test_speed_modes_and_reload_no_slow(self):
        profile = effects.make_profile({'move_speed': 0.07, 'crawl_speed': 0.5,
                                        'aim_move_speed': 1.7, 'reload_no_slow': 1.0})
        self.assertAlmostEqual(effects.speed_multiplier(profile, 2.0), 2.14)
        self.assertAlmostEqual(effects.speed_multiplier(profile, 2.0, 'crawl'), 3.0)
        self.assertAlmostEqual(effects.speed_multiplier(profile, 2.0, 'aim'), 5.4)
        self.assertAlmostEqual(effects.speed_multiplier(profile, 2.0, 'run', 0.25), 2.14)
        partial = effects.make_profile({'move_speed': 0.07, 'reload_no_slow': 0.5})
        self.assertAlmostEqual(effects.speed_multiplier(partial, 2.0, 'run', 0.2), 1.926)

    def test_weapons_breath_and_melee(self):
        profile = effects.make_profile({'spread_reduction': 0.15, 'dual_spread': 0.1,
                                        'horizontal_recoil_reduction': 0.07,
                                        'dual_recoil': 0.2, 'aim_speed': 1.0,
                                        'breath_duration': 0.5, 'breath_recovery': 0.3,
                                        'melee_interval_reduction': 0.3,
                                        'melee_charge': True})
        self.assertAlmostEqual(effects.spread(profile, 1.0), 0.85)
        self.assertAlmostEqual(effects.spread(profile, 1.0, dual=True), 0.765)
        self.assertAlmostEqual(effects.recoil(profile, 1.0, 'horizontal', True), 0.744)
        self.assertEqual(effects.aim_speed(profile, 1.0), 2.0)
        self.assertEqual(effects.breath_duration(profile, 10), 15)
        self.assertAlmostEqual(effects.breath_recovery(profile, 1.0), 1.3)
        self.assertAlmostEqual(effects.melee_interval(profile, 2.0), 1.4)
        self.assertTrue(effects.melee_charge(profile))

    def test_active_identity_fallbacks(self):
        self.assertEqual(effects.active_identity({}), (0, 1))
        self.assertEqual(effects.active_identity({'active_local_chip': 3015,
                                                  'local_chip_level': 3}), (3015, 3))
        self.assertEqual(effects.active_identity({'active_local_chip_id': 3307,
                                                  'local_chip_selected': 3006,
                                                  'active_local_chip_level': 2}), (3307, 2))
        self.assertEqual(effects.active_identity({'active_local_chip': 3015,
                                                  'active_local_chip_id': 3004,
                                                  'active_local_chip_level': 3,
                                                  'local_chip_level': 1}), (3015, 3))

    # ---- acceptance regressions -------------------------------------------
    def test_3018_levels_one_and_two_use_quiet_step_profile(self):
        import json
        with open(ROOT / 'test_fixtures' / 'chips' / 'profiles.json', encoding='utf-8') as stream:
            profiles = json.load(stream)
        for level in (1, 2):
            source = profiles['3018,%d' % level]
            self.assertEqual(source['footstep_reduction'], 0.75)
            self.assertFalse(source.get('hearing_range'))
            fixed = effects.effective_profile(source)
            self.assertEqual(fixed['footstep_reduction'], 0.75)
            self.assertEqual(fixed['hearing_range'], 0.0)
        legacy = effects.effective_profile({'item_id': 3018, 'level': 1,
                                            'footstep_reduction': 0.0,
                                            'hearing_range': 75.0})
        self.assertEqual(legacy['footstep_reduction'], 0.75)
        self.assertEqual(legacy['hearing_range'], 0.0)

    def test_fall_damage_uses_native_remaining_multiplier(self):
        class Adapter:
            STATE_KEY = 'native'

            @staticmethod
            def pending_array(state):
                return {}

        state = {'native': {'player': SimpleNamespace(fallDamageReduceRatio=1.0),
                            'bases': {}}}
        profile = effects.make_profile({'fall_reduction': 1.0})
        with patch.object(effects, '_native_adapter', return_value=Adapter):
            for remaining, expected in ((1.0, 100.0), (0.5, 50.0), (0.0, 0.0)):
                state['native']['player'].fallDamageReduceRatio = remaining
                self.assertAlmostEqual(effects.incoming_damage(
                    profile, 100, {'kind': 'fall'}, state), expected)
        # Without Claude-owned native state the scalar profile still applies.
        self.assertEqual(effects.incoming_damage(profile, 100, {'kind': 'fall'}), 0)

    def test_native_flag_getters_receive_flag_type_not_variant_key(self):
        calls = []
        player = SimpleNamespace()

        def time_of(flag_type):
            calls.append(('Time', flag_type))
            return 12

        def range_of(flag_type):
            calls.append(('Range', flag_type))
            return 30

        player.getSkillFlagTypeEffectTime = time_of
        player.getSkillFlagTypeEffectRange = range_of
        self.assertEqual(effects.native_flag_type(player, 20), 5)
        self.assertEqual(effects.native_flag_time(player, 5), 12)
        self.assertEqual(effects.native_flag_range(player, 19), 30)
        self.assertEqual(calls, [('Time', 5), ('Range', 19)])

    def test_pending_arrays_apply_their_delta_only_once(self):
        class Adapter:
            STATE_KEY = 'native'

            @staticmethod
            def pending_array(state):
                return (state.get('native') or {}).get('pending_array') or {}

            @staticmethod
            def applied_scalar(state):
                return {'aimHRecoilDecayReduceRatio': -0.07}

        state = {'native': {'pending_array': {
            'footstepsRatio': -0.25, 'weaponInstabilityReduceRatio': -0.15,
            'recoilReduceRatio': -0.1, 'breathEnhanceRatio': 0.5}}}
        profile = effects.make_profile({
            'footstep_reduction': 0.75, 'spread_reduction': 0.15,
            'horizontal_recoil_reduction': 0.07, 'dual_recoil': 0.2,
            'breath_duration': 0.5, 'breath_recovery': 0.3})
        with patch.object(effects, '_native_adapter', return_value=Adapter):
            # Footsteps are read by offline AI from the profile/getter; the
            # pending array belongs to native audio and is not re-applied here.
            self.assertAlmostEqual(effects.footstep_noise(profile, 1.0, state), 0.25)
            self.assertAlmostEqual(effects.spread(profile, 1.0, state=state), 0.85)
            self.assertAlmostEqual(effects.recoil(profile, 1.0, 'horizontal', True, state), 0.9)
            self.assertAlmostEqual(effects.breath_duration(profile, 10, state), 15)
            self.assertEqual(effects.breath_recovery(profile, 2.0, state), 2.0)

    def test_native_applied_arrays_are_not_reapplied_by_gameplay(self):
        class Adapter:
            STATE_KEY = 'native'

            @staticmethod
            def applied_array(state):
                return {'footstepsRatio': {0: -0.75},
                        'weaponInstabilityReduceRatio': {0: -0.15},
                        'recoilReduceRatio': {0: -0.1},
                        'breathEnhanceRatio': {0: 0.5}}

            @staticmethod
            def pending_array(state):
                return {}

        state = {'native': {}}
        profile = effects.make_profile({
            'footstep_reduction': 0.75, 'spread_reduction': 0.15,
            'horizontal_recoil_reduction': 0.07, 'breath_duration': 0.5})
        with patch.object(effects, '_native_adapter', return_value=Adapter):
            # The native array still owns audio; offline AI needs a usable
            # audibility result, so the profile fallback must not be 1.0.
            self.assertEqual(effects.footstep_noise(profile, 1.0, state), 0.25)
            self.assertEqual(effects.spread(profile, 1.0, state=state), 1.0)
            self.assertEqual(effects.recoil(profile, 1.0, 'horizontal', state=state), 1.0)
            self.assertEqual(effects.breath_duration(profile, 10, state), 10)

    def test_footstep_noise_prefers_the_native_getter_for_offline_ai(self):
        profile = effects.make_profile({'footstep_reduction': 0.75})
        player = SimpleNamespace(getFootstepsRatio=Mock(return_value=0.4))
        self.assertEqual(effects.footstep_noise(profile, 1.0, {}, player), 0.4)
        player.getFootstepsRatio.assert_called_once_with(1.0, player)

    def test_horizontal_recoil_skips_profile_when_native_scalar_succeeded(self):
        class Adapter:
            STATE_KEY = 'native'

            @staticmethod
            def applied_array(state):
                return {}

            @staticmethod
            def applied_scalar(state):
                return {'aimHRecoilDecayReduceRatio': -0.1}

            @staticmethod
            def pending_array(state):
                return {}

        state = {'native': {}}
        profile = effects.make_profile({'horizontal_recoil_reduction': 0.1})
        with patch.object(effects, '_native_adapter', return_value=Adapter):
            self.assertEqual(effects.recoil(profile, 1.0, 'horizontal', state=state), 1.0)

    def test_medicine_duration_callback_uses_successful_native_duration(self):
        state = {'local_chip_profile': {'medicine_speed': 0.3},
                 'local_chip_medicine_duration': 0.5}
        scope = {}
        effects.install(SimpleNamespace(id=1), state, Mock())
        self.assertAlmostEqual(state['chip_medicine_duration'](6), 3.0)

    def test_duration_callbacks_match_native_attr_signs(self):
        state = {'local_chip_profile': {'medicine_speed': 0.5,
                                        'equipment_speed': 0.3,
                                        'revive_speed': 0.2},
                 'local_chip_medicine_duration': 0.5}
        effects.install(SimpleNamespace(id=1), state, Mock())
        # attr134 is -0.5 (50% duration), attr112 is +0.3 speed, attr136 is
        # -0.2 (80% duration) even though the UI text says revive speed +20%.
        self.assertAlmostEqual(state['chip_medicine_duration'](10), 5.0)
        self.assertAlmostEqual(state['chip_equipment_duration'](10), 10.0 / 1.3)
        self.assertAlmostEqual(state['chip_revive_duration'](10), 8.0)

    def test_mark_enemy_uses_native_attack_marks_not_the_waypoint(self):
        constants = SimpleNamespace(ATTACK_TYPE_PVP=7,
            ATTACK_SUBTYPE_PVP_WEAPONS=8, ATTACK_SUBTYPE_PVP_BOMBS=9)
        method = Mock()
        method.im_func = SimpleNamespace(func_globals={'combatconst': constants})
        player = SimpleNamespace(id=1, markPos={1: (10, 20, 30)},
            setMarkPos=Mock(), onSetMark=Mock(), showAttackedEnt=method)
        profile = effects.make_profile({'bullet_mark_seconds': 12,
                                        'explosion_mark_seconds': 12})
        state = {}
        effects.mark_enemy(profile, state, 42, 'bullet', 1000, player, (5, 5, 5))
        method.assert_called_once_with(42, 7, 8)
        effects.mark_enemy(profile, state, 43, 'explosion', 1000, player, (5, 5, 5))
        self.assertEqual(method.call_args_list[-1].args, (43, 7, 9))
        self.assertEqual(player.markPos, {1: (10, 20, 30)})
        player.setMarkPos.assert_not_called()
        player.onSetMark.assert_not_called()

    def test_thrower_mark_writes_native_dict_with_native_clock(self):
        true_now = Mock(return_value=1234.5)
        method = Mock()
        method.im_func = SimpleNamespace(func_globals={
            'combatconst': SimpleNamespace(ATTACK_TYPE_PVP=7),
            'utils': SimpleNamespace(getTrueNow=true_now)})
        player = SimpleNamespace(showInMapAttackedEnts={}, showAttackedEnt=method)
        profile = effects.make_profile({'thrower_mark_seconds': 6})
        effects.mark_enemy(profile, {}, 77, 'thrower', 1000, player, (0, 0, 0))
        self.assertEqual(player.showInMapAttackedEnts, {77: 1240.5})
        method.assert_not_called()
        true_now.assert_called_once_with()

    def test_effects_install_writes_no_native_scalar_or_flag_state(self):
        class TrackedPlayer(object):
            def __init__(self):
                object.__setattr__(self, 'clientEquipsAndInv', None)
                object.__setattr__(self, 'ownClientSkillFlags', {20: True})
                object.__setattr__(self, 'allClientsSkillFlags', {})
                object.__setattr__(self, 'writes', [])

            def __setattr__(self, name, value):
                self.writes.append(name)
                object.__setattr__(self, name, value)

        player = TrackedPlayer()
        effects.install(player, {'local_chip_profile': {'dual_wield': True}}, Mock())
        self.assertEqual(player.writes, [])
        self.assertEqual(player.ownClientSkillFlags, {20: True})
        self.assertEqual(player.allClientsSkillFlags, {})

    def test_dual_wield_clone_is_pistol_body_only_and_uuid_safe(self):
        class Item(object):
            def __init__(self, uid, item_id, slots=None):
                self.uuid, self.itemId, self.cwrap = uid, item_id, 1
                self.slots = slots or {}

        class Inventory(object):
            def __init__(self):
                self.equipments = {}
                self.removed = []
                self.loadAmmo = Mock()
                self.loadAmmo.im_func = SimpleNamespace(func_globals={
                    'combatconst': SimpleNamespace(EQUIPMENT_SUBSLOT_BODY=0)})

            def getItemInEquipment(self, slot, subslot):
                return self.equipments.get((slot, subslot))

            def insertItemToEquipment(self, item, slot, subslot):
                self.equipments[(slot, subslot)] = item

            def removeItemInEquipment(self, slot, subslot, *args):
                item = self.equipments.pop((slot, subslot), None)
                self.removed.append(getattr(item, 'uuid', None))
                return item, {}

        ammo = Item(10, 30103)
        attachment = Item(11, 20503)
        pistol = Item(1, 10501, {1: ammo, 3: attachment})
        inv = Inventory()
        inv.equipments[(3, 0)] = pistol
        inv.equipments[(4, 7)] = Item(12, 30103)
        player = SimpleNamespace(clientEquipsAndInv=inv)
        state = {'local_chip_profile': {'dual_wield': True}}
        log = Mock()

        self.assertTrue(effects.apply_local(player, state, log))
        clone = inv.equipments[(4, 0)]
        self.assertEqual(clone.itemId, 10501)
        self.assertEqual(clone.slots, {})
        self.assertEqual(pistol.slots, {1: ammo, 3: attachment})
        self.assertEqual(inv.equipments[(4, 7)].itemId, 30103)

        # An unrelated item in the target slot must never be removed.
        unrelated = Item(99, 10203)
        inv.equipments[(4, 0)] = unrelated
        effects.apply_local(player, state, log)
        self.assertIs(inv.equipments[(4, 0)], unrelated)
        self.assertEqual(inv.removed, [])
        inv.equipments.pop((4, 0))

        effects.apply_local(player, state, log)
        clone_uuid = inv.equipments[(4, 0)].uuid
        state['local_chip_profile'] = {}
        effects.apply_local(player, state, log)
        self.assertNotIn((4, 0), inv.equipments)
        self.assertEqual(inv.removed, [clone_uuid])
        self.assertEqual(inv.equipments[(4, 7)].itemId, 30103)

        rifle_inv = Inventory()
        rifle_inv.equipments[(3, 0)] = Item(2, 10203)
        rifle_state = {'local_chip_profile': {'dual_wield': True}}
        rifle_player = SimpleNamespace(clientEquipsAndInv=rifle_inv)
        self.assertFalse(effects.apply_dual_wield(rifle_player, rifle_state, log))
        self.assertNotIn((4, 0), rifle_inv.equipments)

    def test_explosion_is_applied_once_for_a_recent_throw(self):
        owner = SimpleNamespace(id=1, position=(0, 0, 0), hp=10000, set_hp=Mock())
        target = SimpleNamespace(position=(3, 0, 0), hp=3000, set_hp=Mock())
        state = {'chip_player': owner, 'local_targets': {7: {}},
                 'local_entities': {7: target}, 'local_chip_profile': {},
                 'chip_flash_base_seconds': 6}
        first = effects.explode(state, (0, 0, 0), source_id=2, thrower_id=2, now=1000)
        second = effects.explode(state, (0, 0, 0), source_id=2, thrower_id=2, now=1000.1)
        self.assertEqual(first['targets'], [(7, 2250)])
        self.assertEqual(first['player_damage'], 3000)
        self.assertEqual(first['flash'], 6)
        self.assertEqual(second, {'targets': [], 'player_damage': 0.0, 'flash': 0.0})
        self.assertEqual(target.hp, 750)
        self.assertEqual(owner.hp, 7000)

    # ---- installation -----------------------------------------------------
    def test_install_binds_callbacks_and_wraps_native_weight_limit_once(self):
        class Inventory:
            def getWeightLimit(self):
                return 100.0

        inventory = Inventory()
        player = SimpleNamespace(clientEquipsAndInv=inventory)
        state = {'local_chip_profile': {'carry_capacity': 50, 'bullet_damage': 0.06}}
        log = Mock()
        effects.install(player, state, log)
        effects.install(player, state, log)
        self.assertEqual(inventory.getWeightLimit(), 150.0)
        self.assertIsNotNone(getattr(inventory, '_hypChipOriginal_getWeightLimit'))
        self.assertAlmostEqual(state['chip_outgoing_damage'](100), 106)
        self.assertEqual(state['chip_active_identity'](), (0, 1))
        state['active_local_chip'] = 3020
        state['local_chip_level'] = 2
        self.assertEqual(state['chip_active_identity'](), (3020, 2))
        state['local_chip_profile'] = {'carry_capacity': 80}
        self.assertEqual(inventory.getWeightLimit(), 180.0)

    def test_install_without_inventory_or_profile_is_safe(self):
        state = {}
        effects.install(SimpleNamespace(), state, Mock())
        self.assertAlmostEqual(state['chip_incoming_damage'](100), 100)
        self.assertEqual(state['chip_carry_limit'](100), 100)
        self.assertFalse(state['chip_dual_wield']())


if __name__ == '__main__':
    unittest.main()
