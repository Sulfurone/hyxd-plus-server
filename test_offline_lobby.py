# -*- coding: utf-8 -*-
import math
import os
import sys
import tempfile
import types
import unittest


def load_lobby_module():
    callbacks = []
    fetches = []
    roots = []

    class FakeMatrix(object):
        def __init__(self):
            self.look_at = None

        def lookAt(self, eye, direction, up):
            self.look_at = (eye, direction, up)

    class FakeMeshAdaptor(object):
        def __init__(self, mask, flag):
            self.mask = mask
            self.flag = flag
            self._attachment = None
            self.transform = None
            self.light_dir = None
            self.texture = object()
            self.photos = 0

        @property
        def attachment(self):
            return self._attachment

        @attachment.setter
        def attachment(self, model):
            self._attachment = model
            if model is not None:
                model.attached = True

        def setSize(self, size):
            self.size = size

        def setLightDir(self, x, y, z):
            self.light_dir = (x, y, z)

        def setLights(self, a, b):
            self.lights = (a, b)

        def setLightHDR(self, a, b):
            self.hdr = (a, b)

        def takePhoto(self, *args):
            self.photos += 1

    class FakeSimple(object):
        def __init__(self, texture):
            self.texture = texture
            self.position = None
            self.size = None
            self.materialFX = None

    bigworld = types.ModuleType('BigWorld')
    bigworld.entities = {}
    bigworld.destroyEntity = lambda eid: bigworld.entities.pop(eid, None)
    bigworld.callback = lambda delay, fn: callbacks.append((delay, fn))

    def fake_fetch(thread_id, cb, *paths):
        fetches.append((thread_id, cb, paths))
        return len(fetches)

    bigworld.fetchModel = fake_fetch

    gui = types.ModuleType('GUI')
    gui.MeshAdaptor = FakeMeshAdaptor
    gui.Simple = FakeSimple
    gui.screenResolution = lambda: (1920.0, 1080.0)
    gui.addRoot = lambda item: roots.append(item)
    gui.delRoot = lambda item: roots.remove(item) if item in roots else None

    math_mod = types.ModuleType('Math')
    math_mod.Matrix = FakeMatrix
    resmgr = types.ModuleType('ResMgr')
    game = types.ModuleType('game')
    gameglobal = types.ModuleType('gameglobal')
    gameglobal.URGENT_THREAD = 1
    gameglobal.isOffline = True

    originals = {}
    injected = {
        'BigWorld': bigworld, 'GUI': gui, 'Math': math_mod,
        'ResMgr': resmgr, 'game': game, 'gameglobal': gameglobal,
    }
    for name, mod in injected.items():
        originals[name] = sys.modules.get(name)
        sys.modules[name] = mod
    try:
        scope = {}
        with open('offline_lobby.py', 'rb') as stream:
            exec(compile(stream.read(), 'offline_lobby.py', 'exec'), scope)
    finally:
        for name, old in originals.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old
    return scope, callbacks, fetches, roots


class FakeModel(object):
    def __init__(self, sources):
        self.sources = tuple(sources)
        self.position = None
        self.scale = None
        self.visible = False
        self.attached = False
        self.attached_before_action = None
        self.actions = []

    def action(self, name):
        self.attached_before_action = self.attached
        self.actions.append(name)
        return lambda *args: None


class FakeAspect(object):
    def __init__(self):
        self.equipHead = 81000
        self.equipBag = 70101
        self.equipVest = 70201
        self.equipBelt = 0
        self.equipBack = 0
        self.equipBomb = 60101
        self.equipShirt = 84401
        self.equipJacket = 0
        self.equipPants = 87401
        self.equipShoes = 88001
        self.equipHands = 0


class FakeMultiPartRes(object):
    last_aspect = None

    def queryByAttribute(self, physique, aspect):
        FakeMultiPartRes.last_aspect = aspect
        self.aspect = aspect

    def getPrerequisites(self):
        paths = [{'hitbody': ('x.repx', 4)}, 'char/10001/hair.model']
        for field in ('equipShirt', 'equipJacket', 'equipPants', 'equipShoes', 'equipHands'):
            item = getattr(self.aspect, field)
            if item:
                paths.append('item/model/%d_01/%d_01.model' % (item, item))
        if self.aspect.equipHead:
            paths.append('item/model/%d_01.model' % self.aspect.equipHead)
        paths.append('char/10001/dummy.model')
        return paths


class LobbyPreviewTests(unittest.TestCase):
    def test_build_preview_paths_strips_combat_gear_and_includes_jacket(self):
        scope, _, _, _ = load_lobby_module()
        player = types.SimpleNamespace(battleAspect=FakeAspect(), physique='male')
        char_res = types.SimpleNamespace(MultiPartRes=FakeMultiPartRes)
        wear_props = {57: 'equipShirt', 58: 'equipJacket', 59: 'equipPants', 60: 'equipShoes', 61: 'equipHands'}
        outfit = ((57, 84003), (58, 85001), (59, 87401), (60, 88001), (61, 86000))

        paths = scope['build_preview_paths'](player, outfit, wear_props, char_res)
        self.assertIn('item/model/85001_01/85001_01.model', paths)
        self.assertIn('item/model/86000_01/86000_01.model', paths)
        self.assertNotIn('item/model/81000_01.model', paths)
        self.assertTrue(all(p.endswith('.model') for p in paths))
        # Original player aspect must stay untouched
        self.assertEqual(player.battleAspect.equipHead, 81000)
        self.assertEqual(player.battleAspect.equipJacket, 0)

    def test_apply_preview_yaw_orbits_camera_and_light(self):
        scope, _, _, _ = load_lobby_module()
        adaptor = types.SimpleNamespace(transform=None, light_dir=None)
        adaptor.setLightDir = lambda x, y, z: setattr(adaptor, 'light_dir', (x, y, z))

        scope['apply_preview_yaw'](adaptor, 0.0)
        eye, direction, up = adaptor.transform.look_at
        self.assertAlmostEqual(eye[0], 0.0, places=5)
        self.assertAlmostEqual(eye[1], 0.90, places=5)
        self.assertAlmostEqual(eye[2], 7.0, places=5)
        self.assertAlmostEqual(direction[2], -1.0, places=5)
        self.assertEqual(up, (0.0, 1.0, 0.0))
        self.assertAlmostEqual(adaptor.light_dir[0], 1.0, places=5)
        self.assertAlmostEqual(adaptor.light_dir[2], 5.0, places=5)

        scope['apply_preview_yaw'](adaptor, math.pi / 2.0)
        eye2, dir2, _ = adaptor.transform.look_at
        self.assertAlmostEqual(eye2[0], 7.0, places=5)
        self.assertAlmostEqual(eye2[2], 0.0, places=5)
        self.assertAlmostEqual(dir2[0], -1.0, places=5)
        self.assertAlmostEqual(adaptor.light_dir[0], 5.0, places=5)
        self.assertAlmostEqual(adaptor.light_dir[2], -1.0, places=5)

    def test_show_character_preview_fetch_swap_preserve_yaw_and_cancel_stale(self):
        scope, callbacks, fetches, roots = load_lobby_module()
        player = types.SimpleNamespace(battleAspect=FakeAspect(), physique='male')
        char_res = types.SimpleNamespace(MultiPartRes=FakeMultiPartRes)
        wear_props = {57: 'equipShirt', 58: 'equipJacket', 59: 'equipPants', 60: 'equipShoes', 61: 'equipHands'}
        state = {}
        logs = []
        active = [True]
        pos = [-0.02]

        outfit_a = ((57, 84401), (58, 0), (59, 87401), (60, 88001), (61, 0))
        outfit_b = ((57, 84003), (58, 85001), (59, 87401), (60, 88001), (61, 0))
        outfit_c = ((57, 84003), (58, 85002), (59, 87401), (60, 88001), (61, 0))

        scope['show_character_preview'](player, state, logs.append, lambda: active[0], lambda: pos[0],
                                        outfit_a, wear_props, char_res)
        self.assertEqual(len(fetches), 1)
        model_a = FakeModel(fetches[0][2])
        fetches[0][1](model_a)
        self.assertEqual(len(roots), 1)
        self.assertEqual(state['lobby_character']['displayed'], outfit_a)
        self.assertEqual(state['lobby_character']['image'].position, (-0.02, -0.07, 0.4))
        # Verify action runs AFTER adaptor.attachment = model
        self.assertEqual(model_a.actions, ['special_idle_relax'])
        self.assertTrue(model_a.attached_before_action)

        # Simulate user rotating preview yaw
        state['lobby_character']['yaw'] = 1.25

        # Request outfit_b then immediately outfit_c before outfit_b resolves
        pos[0] = 0.46
        scope['show_character_preview'](player, state, logs.append, lambda: active[0], lambda: pos[0],
                                        outfit_b, wear_props, char_res)
        scope['show_character_preview'](player, state, logs.append, lambda: active[0], lambda: pos[0],
                                        outfit_c, wear_props, char_res)
        self.assertEqual(len(fetches), 3)

        # Stale callback for outfit_b must be ignored
        model_b = FakeModel(fetches[1][2])
        fetches[1][1](model_b)
        self.assertEqual(state['lobby_character']['displayed'], outfit_a)

        # Latest callback for outfit_c swaps attachment and keeps yaw
        model_c = FakeModel(fetches[2][2])
        fetches[2][1](model_c)
        self.assertEqual(state['lobby_character']['displayed'], outfit_c)
        self.assertIs(state['lobby_character']['adaptor'].attachment, model_c)
        self.assertTrue(model_c.attached_before_action)
        self.assertAlmostEqual(state['lobby_character']['yaw'], 1.25, places=5)

        # Deactivating (e.g. Chip tab) clears root and state
        active[0] = False
        callbacks[-1][1]()
        self.assertNotIn('lobby_character', state)
        self.assertEqual(roots, [])

    def test_override_preserves_method_name_and_evicts_gfx_cache(self):
        scope, _, _, _ = load_lobby_module()

        class DummyProxy(object):
            def mainListLabelFunction(self, *args):
                return 'orig_label'

            def onClickItemSlot(self, *args):
                return 'orig_click'

            def handleSaveBtnClick(self, *args):
                return 'orig_save'

        proxy = DummyProxy()
        guis_pkg = types.ModuleType('guis')
        as_mod = types.ModuleType('guis.asObject')
        as_mod.globalGfxFunc = {}
        guis_pkg.asObject = as_mod
        old_guis = sys.modules.get('guis')
        old_as = sys.modules.get('guis.asObject')
        sys.modules['guis'] = guis_pkg
        sys.modules['guis.asObject'] = as_mod
        try:
            stale_key = str(proxy.onClickItemSlot).replace('.onClickItemSlot of ', '.method of ')
            as_mod.globalGfxFunc[stale_key] = 'stale'
            scope['override'](proxy, 'mainListLabelFunction', lambda p: 'label', lambda: True)
            scope['override'](proxy, 'onClickItemSlot', lambda p: 'click', lambda: True)
            scope['override'](proxy, 'handleSaveBtnClick', lambda p: 'save', lambda: True)

            keys = {str(proxy.mainListLabelFunction), str(proxy.onClickItemSlot), str(proxy.handleSaveBtnClick)}
            self.assertEqual(len(keys), 3)
            self.assertNotIn(stale_key, as_mod.globalGfxFunc)
            self.assertEqual(proxy.mainListLabelFunction(), 'label')
            self.assertEqual(proxy.onClickItemSlot(), 'click')
            self.assertEqual(proxy.handleSaveBtnClick(), 'save')
        finally:
            if old_guis is None:
                sys.modules.pop('guis', None)
            else:
                sys.modules['guis'] = old_guis
            if old_as is None:
                sys.modules.pop('guis.asObject', None)
            else:
                sys.modules['guis.asObject'] = old_as

    def test_refresh_preview_material_sets_body_and_hair_dyes(self):
        scope, _, _, _ = load_lobby_module()
        const_mod = types.SimpleNamespace(SEX_MALE=1)
        client_const = types.SimpleNamespace(
            BODY_DICT={80502: '80502_Base'},
            HAIR_DICT={80603: '80603_03'},
        )
        player = types.SimpleNamespace(
            physique=types.SimpleNamespace(sex=2, bodyColor=80502, hairColor=80603)
        )

        class MatterModel(object):
            def getMatterList(self):
                return [
                    ('20004_hair', ['Default', 'Df_80603_03']),
                    ('20001_body', ['Default', 'Df_80502_Base']),
                    ('20003_head', ['Default', 'Df_80502_Base']),
                    ('84704_02', ['Default']),
                ]

        model = MatterModel()
        scope['refresh_preview_material'](player, model, const_mod, client_const)
        self.assertEqual(getattr(model, '20004_hair'), 'Df_80603_03')
        self.assertEqual(getattr(model, '20001_body'), 'Df_80502_Base')
        self.assertEqual(getattr(model, '20003_head'), 'Df_80502_Base')
        self.assertFalse(hasattr(model, '84704_02'))


class WardrobeTests(unittest.TestCase):
    def test_catalog_and_outfit_roundtrip(self):
        import offline_wardrobe

        defs = {
            84401: {'type': 15, 'slotId': (57,), 'sexReq': 1},
            85001: {'type': 16, 'slotId': (58,), 'sexReq': 1},
            85099: {'type': 16, 'slotId': (58,), 'sexReq': 2},
            87401: {'type': 18, 'slotId': (59,), 'sexReq': 1},
            88001: {'type': 19, 'slotId': (60,), 'sexReq': 1},
            86000: {'type': 17, 'slotId': (61,), 'sexReq': 1},
            90001: {'type': 16, 'slotId': (58,), 'sexReq': 1},
        }
        names = dict((item, {'nameChs': 'Item %d' % item}) for item in defs)
        cat = offline_wardrobe.build_catalog(defs, names, 1)
        self.assertEqual(cat[15], [84401])
        self.assertEqual(cat[16], [85001])
        self.assertEqual(cat[17], [86000])
        self.assertEqual(cat[18], [87401])
        self.assertEqual(cat[19], [88001])

        fd, path = tempfile.mkstemp(suffix='.json')
        os.close(fd)
        os.remove(path)
        try:
            offline_wardrobe.write_outfit(path, {15: 84401, 16: 85001})
            loaded = offline_wardrobe.read_outfit(path, cat)
            self.assertEqual(loaded, {15: 84401, 16: 85001})
        finally:
            for suffix in ('', '.previous', '.tmp'):
                if os.path.exists(path + suffix):
                    os.remove(path + suffix)

    def test_leave_battle_royale_hook_returns_to_lobby_from_active_flight_or_match(self):
        import ast
        from pathlib import Path
        from unittest.mock import Mock

        tree = ast.parse(Path('offline_lobby.py').read_text(encoding='utf-8'))
        install_fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'install')
        ret_fn = next(n for n in install_fn.body if isinstance(n, ast.FunctionDef) and n.name == 'return_to_lobby')
        closed = []
        shown = []
        aborted = []
        cancelled = []
        state = {
            'lobby_active': False,
            'local_flight': {'phase': 'onboard'},
            'local_round': {'phase': 'active'},
            'drop_pending': True,
            'cancel_local_warmup': lambda: cancelled.append(True),
            'abort_transport_flight': lambda reason: (aborted.append(reason), state.pop('local_flight', None)),
        }
        gt = types.SimpleNamespace(AVATAR_STATUS_IN_COMBAT=5)
        player = types.SimpleNamespace(
            avatarStatus=3, boardingPlaneId=99, climbCode='wall',
            moveState=types.SimpleNamespace(isClimbState=True),
            modelServer=types.SimpleNamespace(leaveAttachModel=Mock()),
            isOnPlane=lambda: False, inParachuting=lambda: player.avatarStatus == 3,
            refreshAvatarStatus=types.SimpleNamespace(
                im_func=types.SimpleNamespace(func_globals={'gametypes': gt}),
                __call__=Mock()),
            tryChangeToNormalMove=Mock(),
        )
        refreshed = []
        player.refreshAvatarStatus = Mock(side_effect=lambda old: refreshed.append(old))
        player.refreshAvatarStatus.im_func = types.SimpleNamespace(func_globals={'gametypes': gt})
        scope = dict(
            in_lobby=lambda: state.get('lobby_active', False),
            close_proxies=lambda names: closed.append(tuple(names)),
            state=state, player=player, log=Mock(), traceback=__import__('traceback'),
            show=lambda exit_vehicle=True: (shown.append(exit_vehicle), state.update(lobby_active=True)) or True,
        )
        exec(compile(ast.Module(body=[ret_fn], type_ignores=[]), 'lobby_return', 'exec'), scope)
        self.assertTrue(scope['return_to_lobby']())
        self.assertEqual(closed, [('esc', 'messageBox', 'matchResult')])
        self.assertEqual(cancelled, [True])
        self.assertEqual(aborted, ['return_to_lobby'])
        self.assertEqual(player.avatarStatus, 5)
        self.assertEqual(refreshed, [3])
        self.assertEqual(player.climbCode, '')
        self.assertNotIn('local_round', state)
        self.assertNotIn('drop_pending', state)
        self.assertEqual(shown, [True])


if __name__ == '__main__':
    unittest.main()
