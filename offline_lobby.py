# -*- coding: utf-8 -*-
"""Connect the installed client's lobby controls to local play."""
import copy
import math
import traceback

import BigWorld
import GUI
import Math
import ResMgr
import game
import gameglobal


BACKGROUND_TEXTURE = '../res/offline-lobby-background.dds'
FALLBACK_BACKGROUND_TEXTURE = '../res/offline-coastal-hangar-rgba.dds'
LOBBY_WIDGETS = ('lobbyButton', 'matchLobby', 'navigationButton', 'headFrame')
COMBAT_WIDGETS = ('latencyInfo', 'pressKeyF', 'equipmentInfo', 'tacticalBattle',
                  'playerPose', 'aimCross', 'playerBlood', 'holdBreath', 'compass',
                  'littleMap', 'teamFrame', 'teamIndicator', 'aliveInfo', 'beHitHelp',
                  'soundDetection', 'hotkeyBlackHud', 'hotkeyWhiteHud', 'weaponInfo',
                  'weaponSlot', 'boardBar', 'playerChat', 'shootWarning', 'killInfoMsg',
                  'combatMsgList', 'inventory', 'gasStatusBar', 'matchResult',
                  'parachuting', 'esc')


COMBAT_ASPECT_FIELDS = ('equipHead', 'equipBag', 'equipVest', 'equipBelt', 'equipBack', 'equipBomb')
DEFAULT_PREVIEW_YAW = 0.16


def clear_old_character_preview(state):
    preview = state.pop('lobby_character', None)
    if preview is None:
        return
    preview['load_id'] = 0
    preview.pop('pending_callback', None)
    if 'image' in preview:
        if preview.get('image_visible', True):
            GUI.delRoot(preview['image'])
        preview['adaptor'].attachment = None
    actor_id = preview.get('actor_id')
    if actor_id is not None and BigWorld.entities.get(actor_id) is not None:
        BigWorld.destroyEntity(actor_id)


def apply_preview_yaw(adaptor, yaw):
    sin_y, cos_y = math.sin(yaw), math.cos(yaw)
    transform = Math.Matrix()
    transform.lookAt((7.0 * sin_y, 0.90, 7.0 * cos_y), (-sin_y, 0.0, -cos_y), (0.0, 1.0, 0.0))
    adaptor.transform = transform
    adaptor.setLightDir(cos_y + 5.0 * sin_y, 0.0, -sin_y + 5.0 * cos_y)


def build_preview_paths(player, outfit, wear_props, char_res):
    aspect = copy.deepcopy(player.battleAspect)
    for field in COMBAT_ASPECT_FIELDS:
        if hasattr(aspect, field):
            setattr(aspect, field, 0)
    for slot, item in outfit:
        field = wear_props.get(slot)
        if field and hasattr(aspect, field):
            setattr(aspect, field, item)
    parts = char_res.MultiPartRes()
    parts.queryByAttribute(player.physique, aspect)
    return tuple(entry for entry in parts.getPrerequisites()
                 if hasattr(entry, 'endswith') and entry.endswith('.model'))


def refresh_preview_material(player, model, const_mod, client_const):
    phys = getattr(player, 'physique', None)
    if phys is None or not hasattr(model, 'getMatterList'):
        return
    default_body = '80402_Base' if phys.sex == const_mod.SEX_MALE else '80502_Base'
    body_matter = 'Df_' + client_const.BODY_DICT.get(phys.bodyColor, default_body)
    hair_matter = 'Df_' + client_const.HAIR_DICT.get(phys.hairColor, '80600_00')
    for part, matters in model.getMatterList():
        if hair_matter in matters:
            setattr(model, part, hair_matter)
        if body_matter in matters:
            setattr(model, part, body_matter)


def play_preview_action(model):
    for name in ('special_idle_relax', 'empty_idle_relax'):
        try:
            if hasattr(model, 'loadActionNow'):
                model.loadActionNow(name)
            model.action(name)(0, None, 0)
            return name
        except (ValueError, EnvironmentError, AttributeError):
            continue
    return None


def show_character_preview(player, state, log, active, position, outfit, wear_props,
                           char_res, const_mod=None, client_const=None):
    if not active():
        clear_old_character_preview(state)
        return
    preview = state.setdefault('lobby_character', {})
    if outfit == preview.get('requested'):
        return
    preview['requested'] = outfit
    if outfit == preview.get('displayed'):
        preview['load_id'] = preview.get('load_id', 0) + 1
        preview.pop('pending_callback', None)
        return

    load_id = preview.get('load_id', 0) + 1
    preview['load_id'] = load_id

    def current():
        return state.get('lobby_character') is preview and active()

    def render():
        if not current():
            if state.get('lobby_character') is preview:
                clear_old_character_preview(state)
            return
        try:
            width, height = GUI.screenResolution()[:2]
            resolution = (width, height)
            if preview.get('resolution') != resolution:
                preview['image'].size = (1.72 * height / max(width, 1), 1.72)
                preview['resolution'] = resolution
            preview['image'].position = (position(), -0.07, 0.4)
            preview['adaptor'].takePhoto(1, 0, False, False, '', 0, 1, 0, 1)
            BigWorld.callback(0, render)
        except Exception:
            log('Local character rendering failed: %s' % traceback.format_exc())
            clear_old_character_preview(state)

    def publish(model):
        adaptor = preview.get('adaptor')
        yaw = preview.get('yaw', DEFAULT_PREVIEW_YAW)
        if hasattr(model, 'texturePriority'):
            model.texturePriority = 100
        model.position = (0, 0, 0)
        model.scale = (1, 1, 1)
        model.visible = True
        if adaptor is not None:
            apply_preview_yaw(adaptor, yaw)
            adaptor.attachment = model
            play_preview_action(model)
            if const_mod is not None and client_const is not None:
                refresh_preview_material(player, model, const_mod, client_const)
            adaptor.takePhoto(1, 0, False, False, '', 0, 1, 0, 1)
        else:
            adaptor = GUI.MeshAdaptor('gui/photoGen/defaultMask.tga', 0)
            adaptor.setSize(768)
            adaptor.setLights(0xffffff, 0xfffff3)
            adaptor.setLightHDR(2, 3)
            adaptor.modelAlpha = True
            adaptor.mixTextureAlpha = False
            adaptor.photoFov = 0.3
            adaptor.nearPlane, adaptor.farPlane = 2.0, 50.0
            apply_preview_yaw(adaptor, yaw)
            adaptor.attachment = model
            play_preview_action(model)
            if const_mod is not None and client_const is not None:
                refresh_preview_material(player, model, const_mod, client_const)
            image = GUI.Simple('')
            image.position = (position(), -0.07, 0.4)
            image.materialFX = 'BLEND'
            image.texture = adaptor.texture
            GUI.addRoot(image)
            preview.update(image=image, adaptor=adaptor, yaw=yaw)
            render()
        preview['displayed'] = outfit
        log('Local character preview outfit=%r' % (outfit,))

    def discard_failed():
        log('Local character preview failed: %s' % traceback.format_exc())
        if preview.get('load_id') == load_id:
            preview.pop('pending_callback', None)
            preview.pop('requested', None)

    def on_loaded(model):
        if preview.get('load_id') != load_id:
            return
        preview.pop('pending_callback', None)
        if not current():
            if state.get('lobby_character') is preview:
                clear_old_character_preview(state)
            return
        try:
            if model is None:
                raise RuntimeError('Lobby preview model fetch returned None')
            publish(model)
        except Exception:
            discard_failed()

    try:
        paths = build_preview_paths(player, outfit, wear_props, char_res)
        if not paths:
            raise RuntimeError('No preview model paths for outfit %r' % (outfit,))
        preview['pending_callback'] = on_loaded
        preview['fetch_id'] = BigWorld.fetchModel(gameglobal.URGENT_THREAD, on_loaded, *paths)
    except Exception:
        discard_failed()


def show_background(state, log):
    if state.get('lobby_background') is not None:
        return
    texture = next((name for name in (BACKGROUND_TEXTURE, FALLBACK_BACKGROUND_TEXTURE)
                    if ResMgr.fileExist(name)), None)
    if texture is None:
        return
    background = GUI.Simple(texture)
    background.position = (0, 0, 0.5)
    background.size = (2, 2)
    background.materialFX = 'SOLID'
    width, height = GUI.screenResolution()[:2]
    aspect = max(width, 1) / float(max(height, 1))
    # The original scene capture includes the top window border and a sliver on the right.
    top, right = (23.0 / 1040.0, 0.985) if texture == BACKGROUND_TEXTURE else (0.0, 1.0)
    source_aspect = (1920.0 * right / (1040.0 * (1.0 - top)) if texture == BACKGROUND_TEXTURE
                     else 16.0 / 9)
    x = right * max(0.0, (1.0 - aspect / source_aspect) / 2.0)
    y = (1.0 - top) * max(0.0, (1.0 - source_aspect / aspect) / 2.0)
    background.mapping = ((x, top + y), (x, 1.0 - y), (right - x, 1.0 - y), (right - x, top + y))
    state['lobby_background'] = background

    def display(attempts=20):
        if state.get('lobby_background') is not background:
            return
        if background.texture.getWidth() < 16:
            if attempts:
                BigWorld.callback(0.1, lambda: display(attempts - 1))
            else:
                state.pop('lobby_background', None)
                log('Local lobby background texture could not load')
            return
        GUI.enable(True)
        GUI.addRoot(background)
        state['lobby_background_visible'] = True
        log('Local lobby background displayed: %s' % texture)

    display()


def hide_background(state):
    background = state.pop('lobby_background', None)
    if state.pop('lobby_background_visible', False):
        GUI.delRoot(background)


def override(proxy, name, local, active):
    cls = proxy.__class__
    saved = '_hypLobbyOriginal_' + name
    original = getattr(cls, saved, getattr(cls, name))
    setattr(cls, saved, original)

    def method(instance, *args, **kwargs):
        if gameglobal.isOffline and active():
            return local(instance, *args, **kwargs)
        return original(instance, *args, **kwargs)

    # Scaleform caches callbacks in guis.asObject.globalGfxFunc keyed by str(val),
    # which for bound methods uses the function name. Keep the original name and
    # evict stale cache entries so distinct handlers never collide.
    method.__name__ = name
    method.__qualname__ = '%s.%s' % (getattr(cls, '__qualname__', cls.__name__), name)
    setattr(cls, name, method)
    try:
        from guis import asObject
        cache = getattr(asObject, 'globalGfxFunc', None)
        if isinstance(cache, dict):
            bound = getattr(proxy, name)
            cache.pop(str(bound), None)
            suffix = ' of %r>' % (proxy,)
            for key in list(cache.keys()):
                if key.endswith(suffix) and '.method of ' in key:
                    cache.pop(key, None)
    except Exception:
        pass


def install(player, state, log):
    clear_old_character_preview(state)
    ui = gameglobal.rds.ui
    character_bg = ui.characterBg
    detail = ui.characterDetail
    head_frame = ui.headFrame
    character_tabs = character_bg._getTabList.im_func.func_globals['uiConst']
    character_scope = {}
    execfile('I:/hyxd/hyp/_local_server/offline_character_ui.py', character_scope)
    chip_scope = {}
    execfile('I:/hyxd/hyp/_local_server/offline_chips.py', chip_scope)
    apply_chip = chip_scope['apply_loadout']
    chip_scope['install_reapply'](lambda: player, state)

    def in_lobby():
        return state.get('lobby_active', False)

    def in_character_page():
        return in_lobby() and state.get('lobby_character_page', False)

    def preview_position():
        if not in_character_page():
            return 0.08
        if character_bg.currentTabIndex == character_tabs.TAB_WAREHOUSE_IDX:
            return 0.46
        if character_bg.currentTabIndex == character_tabs.TAB_CHIP_IDX:
            return 0.34
        return 0.54

    combat = player.clientEquipsAndInv.loadAmmo.im_func.func_globals['combatconst']
    char_res = player.modelServer.bodyUpdate.im_func.func_globals['charRes']
    material_globals = player.refreshMaterial.im_func.func_globals
    const_mod = material_globals['const']
    client_const = material_globals['clientConst']
    wear_props = dict((slot, combat.SINGLE_EQUIPMENT_ID_PROP_MAP[slot])
                      for slot in (57, 58, 59, 60, 61))
    from guis.asObject import ASObject
    from guis import events as ui_events

    def refresh_preview(draft=None):
        draft = draft or {}
        outfit = tuple((slot, draft.get(slot, getattr(player.battleAspect, field)))
                       for slot, field in sorted(wear_props.items()))
        show_character_preview(player, state, log, in_lobby, preview_position,
                               outfit, wear_props, char_res, const_mod, client_const)

    def rotate_preview(delta_x, width):
        preview = state.get('lobby_character')
        adaptor = preview.get('adaptor') if preview is not None else None
        if adaptor is None:
            return
        yaw = preview.get('yaw', DEFAULT_PREVIEW_YAW) - math.pi * delta_x / max(width, 1)
        preview['yaw'] = yaw
        apply_preview_yaw(adaptor, yaw)

    def bind_preview_drag(proxy, hit, native=None):
        hit.visible = True
        last_x = [None]

        def rotate(*args):
            event = ASObject(args[3][0])
            if not event.buttonDown:
                last_x[0] = None
                return
            x = event.stageX
            if last_x[0] is not None:
                rotate_preview(x - last_x[0], hit.width)
            last_x[0] = x

        proxy.localProfileRotate = rotate
        hit.addEventListener(ui_events.MOUSE_MOVE, rotate, False, 0, True)

    def unbind_lobby_drag():
        binding = state.pop('lobby_stage_drag', None)
        if binding is None:
            return
        stage, handler = binding
        try:
            stage.removeEventListener(ui_events.MOUSE_MOVE, handler)
        except Exception:
            pass

    def bind_lobby_drag():
        widget = getattr(ui.matchLobby, 'widget', None)
        stage = getattr(widget, 'stage', None) if widget is not None else None
        if stage is None:
            return
        existing = state.get('lobby_stage_drag')
        if existing is not None and existing[0] is stage:
            return
        unbind_lobby_drag()
        last_x = [None]

        def rotate(*args):
            if not in_lobby() or in_character_page():
                last_x[0] = None
                return
            event = ASObject(args[3][0])
            if not event.buttonDown:
                last_x[0] = None
                return
            stage_w = max(getattr(stage, 'stageWidth', 1920), 1)
            x, y = event.stageX, event.stageY
            if last_x[0] is None:
                if y < 120 or x < stage_w * 0.22 or x > stage_w * 0.75:
                    return
            else:
                rotate_preview(x - last_x[0], stage_w * 0.45)
            last_x[0] = x

        stage.addEventListener(ui_events.MOUSE_MOVE, rotate, False, 0, True)
        state['lobby_stage_drag'] = (stage, rotate)

    unbind_lobby_drag()

    wardrobe_ready = False
    try:
        wardrobe_scope = {}
        execfile('I:/hyxd/hyp/_local_server/offline_wardrobe.py', wardrobe_scope)
        state['local_wardrobe_actions'] = wardrobe_scope['install'](
            player, state, log, ui, override, in_character_page, refresh_preview, bind_preview_drag)
        wardrobe_ready = True
    except Exception:
        state.pop('local_wardrobe_actions', None)
        log('Local wardrobe setup failed: %s' % traceback.format_exc())

    def close_proxies(names):
        # Avoid loading a proxy solely to close it.
        for name in names:
            proxy = ui.__dict__.get(name)
            if proxy is not None:
                proxy.hide()

    def leave_scene():
        unbind_lobby_drag()
        close_proxies(('characterBg',))
        state.pop('lobby_character_page', None)
        state['lobby_active'] = False
        clear_old_character_preview(state)
        hide_background(state)
        close_proxies(('gameSetting',) + LOBBY_WIDGETS)
        player.ap.changeCursor()
        ui.initHud()

    def show(exit_vehicle=True):
        if in_lobby():
            return True
        if (not player.inWorld or not player.isOnLoaded or player.isOnPlane()
                or player.inParachuting() or state.get('local_flight')
                or getattr(getattr(player, 'moveState', None), 'isClimbState', False)
                or state.get('drop_pending') or getattr(player, 'climbCode', '')):
            return False
        if player.isOnVehicle():
            if not exit_vehicle or state.get('lobby_vehicle_exit'):
                return False
            commands = player.pickUse.im_func.func_globals['serverCmd']
            if not commands.vApplyLeave(None):
                return False
            state['lobby_vehicle_exit'] = True

            def after_exit():
                state.pop('lobby_vehicle_exit', None)
                show(exit_vehicle=False)

            BigWorld.callback(0.5, after_exit)
            return True
        state['lobby_active'] = True
        try:
            # Keep the battle space mounted while presenting its separate menu.
            player.ap.resetControl()
            state['ai_enabled'] = False
            state.pop('player_respawn_at', None)
            if getattr(player, 'playerMarkPos', None) is not None:
                player.removeMarkPos()
            ui.gasStatusBar.reset()
            close_proxies(COMBAT_WIDGETS)
            ui.loginView.hide()
            for name in LOBBY_WIDGETS:
                getattr(ui, name).show()
            player.ap.restore(False)
            show_background(state, log)
            bind_lobby_drag()
            refresh_preview()
            state['lobby_visited'] = True
            log('Local lobby ready space=%r' % player.spaceID)
            return True
        except Exception:
            log('Local lobby show failed: %s' % traceback.format_exc())
            try:
                leave_scene()
            except Exception:
                log('Local lobby rollback failed: %s' % traceback.format_exc())
            return False

    def start(transport=True):
        if not in_lobby():
            return False
        try:
            leave_scene()
            chip = state.get('local_chip_selected', 0)
            apply_chip(player, state, chip)
            reapply = state.get('apply_local_chip_loadout')
            if callable(reapply):
                reapply(player)
            local = state.get('chip_apply_local')
            if callable(local):
                local(player)
            log('Local battle chip item=%r' % chip)
            if not transport:
                state.pop('local_round', None)
                recovered = state['respawn_local_player']()
                if recovered:
                    log('Local lobby started practice')
                    return True
            elif state['start_local_round']():
                log('Local lobby started solo round')
                return True
        except Exception:
            log('Local lobby start failed: %s' % traceback.format_exc())
        show()
        return False

    def solo_mode(owner):
        return match_constants.BATTLE_ROYALE_MODE_ONE, False

    def is_solo(owner):
        return True

    def match_ready(proxy):
        if proxy.widget is not None:
            proxy.widget.startMatchBtn.visible = True
            proxy.widget.cancelMatchBtn.visible = False
            proxy.refreshMatchModeBtn()
            bind_lobby_drag()

    def refresh_mode(proxy):
        if proxy.widget is None:
            return
        mode = proxy.widget.matchMode
        selected = '自由练习' if state.get('lobby_practice') else '单人对局'
        mode.labels = ['对局模式', selected]
        mode.enabled = True
        mode.canMergeMc.visible = False

    def change_mode(proxy, event=None):
        state['lobby_practice'] = not state.get('lobby_practice', False)
        proxy.refreshMatchModeBtn()

    def match_click(proxy, event=None):
        transport = not state.get('lobby_practice', False)
        BigWorld.callback(0, lambda: start(transport))

    def lobby_tabs(proxy):
        if proxy.widget is None:
            return
        reviewing = in_character_page()
        proxy.widget.lobbyBtn.selected = not reviewing
        proxy.widget.characterBtn.visible = True
        proxy.widget.characterBtn.selected = reviewing
        for name in ('rankBtn', 'marketBtn', 'boxBtn'):
            btn = getattr(proxy.widget, name, None)
            if btn is not None:
                btn.visible = True
                btn.enabled = False
                btn.selected = False
                btn.redPot.visible = False

    def refresh_lobby_profile(proxy):
        widget = proxy.widget
        if widget is None:
            return
        widget.roleName.text = player.roleName or '本地角色'
        widget.lvMc.lvTxt.text = str(player.lv)
        level_table = native_head_frame.im_func.func_globals['LUD'].data
        next_level = level_table.get(player.lv, {}).get('upExp', 0)
        progress = widget.lvMc.expProgress
        progress.visible = next_level > 0
        if next_level > 0:
            progress.maxValue = next_level
            progress.currentValue = max(0, min(player.exp, next_level))
        gender = getattr(player, 'realGender', 0) or player.physique.sex
        portrait = widget.headMc.headIcon
        portrait.fitSize = True
        portrait.loadImage(character_tabs.REALGENDER_ICON_RES % gender)

    def close_character_page(proxy, event=None):
        if in_character_page():
            character_bg.hide()
            state.pop('lobby_character_page', None)
            ui.matchLobby.show()
            head_frame.show()
            bind_lobby_drag()
            refresh_preview()
        lobby_tabs(proxy)

    def open_character_page(proxy, event=None):
        if in_character_page():
            return
        state['lobby_character_page'] = True
        try:
            ui.matchLobby.hide()
            head_frame.hide()
            character_bg.show(character_tabs.TAB_CHARACTERINFO_IDX)
            lobby_tabs(proxy)
            log('Local lobby character page opened')
        except Exception:
            log('Local lobby character page failed: %s' % traceback.format_exc())
            close_character_page(proxy)

    def hide_remote_tabs(proxy):
        proxy.setTabVisible(character_tabs.TAB_APPEARANCE_IDX, False, False)
        proxy.setTabVisible(character_tabs.TAB_WAREHOUSE_IDX, wardrobe_ready, False)
        proxy.setTabVisible(character_tabs.TAB_CHIP_IDX, True, False)
        proxy.relayoutTab()

    def init_character_bg(proxy):
        proxy.initTabUI()
        proxy._link2SubView()
        hide_remote_tabs(proxy)

    def profile_subtabs(proxy):
        proxy.selectSubTab(info_constants['TAB_DETAILINFO_IDX'])
        proxy.widget.allDetailTabBtn.visible = False
        proxy.widget.careerTabBtn.visible = False

    def init_profile(proxy, widget):
        native = proxy.initSummary.im_func.func_globals
        character_scope['fill_profile'](
            proxy, widget, player, state.get('local_profile_stats', {}),
            native)
        bind_preview_drag(proxy, widget.modelHit, native)
        BigWorld.callback(0, lambda: proxy.widget is widget and refresh_preview())

    def close_profile(proxy):
        proxy.localProfileRotate = None
        proxy.widget = None

    def navigation(proxy):
        if proxy.widget is None:
            return
        for name in ('securityBtn', 'signInBtn', 'activityBtn', 'announceBtn',
                     'friendBtn', 'mailBoxBtn', 'wikiBtn', 'activityHint', 'activityHintOfWiki'):
            btn = getattr(proxy.widget, name, None)
            if btn is not None:
                btn.visible = False

    def return_to_lobby():
        if in_lobby():
            return True
        close_proxies(('esc', 'messageBox', 'matchResult'))
        cancel_warmup = state.get('cancel_local_warmup')
        if callable(cancel_warmup):
            try:
                cancel_warmup()
            except Exception:
                log('Local lobby warmup cancel failed: %s' % traceback.format_exc())
        abort_flight = state.get('abort_transport_flight')
        if state.get('local_flight') is not None and callable(abort_flight):
            try:
                abort_flight('return_to_lobby')
            except Exception:
                log('Local lobby flight abort failed: %s' % traceback.format_exc())
        state.pop('drop_pending', None)
        if player.isOnPlane() or player.inParachuting():
            try:
                types = player.refreshAvatarStatus.im_func.func_globals['gametypes']
                if player.isOnPlane() and hasattr(player, 'modelServer'):
                    player.modelServer.leaveAttachModel()
                if hasattr(player, 'boardingPlaneId'):
                    player.boardingPlaneId = 0
                old_status = player.avatarStatus
                if old_status != types.AVATAR_STATUS_IN_COMBAT:
                    player.avatarStatus = types.AVATAR_STATUS_IN_COMBAT
                    player.refreshAvatarStatus(old_status)
            except Exception:
                log('Local lobby airborne reset failed: %s' % traceback.format_exc())
        if (getattr(getattr(player, 'moveState', None), 'isClimbState', False)
                or getattr(player, 'climbCode', '')):
            try:
                if hasattr(player, 'tryChangeToNormalMove'):
                    player.tryChangeToNormalMove()
                if hasattr(player, 'climbCode'):
                    player.climbCode = ''
            except Exception:
                pass
        current_round = state.get('local_round')
        if current_round and current_round.get('phase') != 'finished':
            state.pop('local_round', None)
        return show(exit_vehicle=True)

    def return_from_result(proxy, event=None):
        BigWorld.callback(0, return_to_lobby)

    def has_local_result():
        current = state.get('local_round')
        return current is not None and current.get('phase') == 'finished'

    def not_in_lobby():
        return not in_lobby()

    result = ui.matchResult
    original_result_init = getattr(result.__class__, '_hypLobbyOriginal_initUI', result.__class__.initUI)

    def result_init(proxy):
        original_result_init(proxy)
        if proxy.widget is not None:
            controls = proxy.widget.pageCtrlMc
            controls.visible = True
            controls.showRankBtn.visible = False
            controls.showCardBtn.visible = False

    match = ui.matchLobby
    native_mode = getattr(type(match), '_hypLobbyOriginal_refreshMatchModeBtn', type(match).refreshMatchModeBtn)
    match_constants = native_mode.im_func.func_globals['const']
    player_class = type(player)
    for name, value in (('getGameMatchMode', solo_mode), ('isSinglePlayer', is_solo), ('isHeader', is_solo)):
        if not hasattr(player_class, name):
            setattr(player_class, name, value)
    for name, value in (('member', {}), ('singleReady', False), ('groupNUID', 0)):
        if not hasattr(player, name):
            setattr(player, name, value)
    override(match, 'refreshInfo', match_ready, in_lobby)
    override(match, 'refreshMatchModeBtn', refresh_mode, in_lobby)
    override(match, '_onStartMatchBtnClick', match_click, in_lobby)
    override(match, '_onMatchModeClick', change_mode, in_lobby)
    override(ui.lobbyButton, 'refreshUI', lobby_tabs, in_lobby)
    override(ui.lobbyButton, '_onLobbyBtnClick', close_character_page, in_lobby)
    override(ui.lobbyButton, '_onCharacterBtnClick', open_character_page, in_lobby)
    native_head_frame = getattr(type(head_frame), '_hypLobbyOriginal_refreshInfo', type(head_frame).refreshInfo)
    override(head_frame, 'refreshInfo', refresh_lobby_profile, in_lobby)
    for btn_name in ('_onMarketBtnClick', '_onRankBtnClick', '_onBoxBtnClick'):
        override(ui.lobbyButton, btn_name, lambda proxy, *args: None, in_lobby)
    info = ui.characterInfoPanel
    info_constants = getattr(type(info), '_hypLobbyOriginal_initSubTab', type(info).initSubTab).im_func.func_globals
    override(character_bg, 'initUI', init_character_bg, in_character_page)
    override(character_bg, 'updateAllRedPot', lambda proxy: None, in_character_page)
    character_scope['install_chip_catalog'](
        ui.chipPanel, state, log, override, in_character_page,
        chip_scope['CHIPS'], chip_scope.get('LEVELS', (1,)), refresh_preview, bind_preview_drag)
    chip_scope['install_movement'](player, state, override, lambda: not in_lobby())
    override(info, 'initSubTab', profile_subtabs, in_character_page)
    override(info, 'queryPersonalStats', lambda proxy: None, in_character_page)
    override(info, 'refreshRedPoint', lambda proxy: None, in_character_page)
    override(detail, 'initPanel', init_profile, in_character_page)
    override(detail, 'unRegisterPanel', close_profile, in_character_page)
    override(ui.navigationButton, 'initUI', navigation, in_lobby)
    override(result, 'initUI', result_init, has_local_result)
    override(result, '_onGoBackBtnClick', return_from_result, not_in_lobby)
    override(player.ap, 'uiNeedShowCursor', lambda controller: True, in_lobby)

    pick_use = getattr(player, 'pickUse', None)
    commands = getattr(getattr(pick_use, 'im_func', None), 'func_globals', {}).get('serverCmd')
    if commands is not None and hasattr(commands, 'leaveBattleRoyale'):
        orig_leave = getattr(commands, '_hypLobbyOriginal_leaveBattleRoyale', commands.leaveBattleRoyale)
        commands._hypLobbyOriginal_leaveBattleRoyale = orig_leave

        def local_leave_battle():
            if not gameglobal.isOffline:
                return orig_leave()
            log('Local return to lobby requested via leaveBattleRoyale')
            BigWorld.callback(0, return_to_lobby)
            return True

        commands.leaveBattleRoyale = local_leave_battle

    keys = player.setVehiclePhysics.im_func.func_globals['keys']
    current_key = player.handleKeyEvent.im_func
    if current_key is state.get('lobby_key_handler'):
        previous_key = state['lobby_previous_key']
    else:
        previous_key = current_key

    def handle_key(owner, is_down, key, mods):
        if not gameglobal.isOffline:
            return previous_key(owner, is_down, key, mods)
        if key == keys.KEY_F11:
            if is_down:
                show()
            return True
        if in_lobby():
            if is_down and key == keys.KEY_F10:
                start()
            elif is_down and key == keys.KEY_F6:
                start(transport=False)
            return True
        return previous_key(owner, is_down, key, mods)

    player_class.handleKeyEvent = handle_key
    state['lobby_previous_key'] = previous_key
    state['lobby_key_handler'] = handle_key
    state['show_local_lobby'] = show
    state['return_to_local_lobby'] = return_to_lobby
    state['start_from_local_lobby'] = start
    if in_lobby():
        if in_character_page() and detail.widget is not None:
            init_profile(detail, detail.widget)
        elif in_character_page() and wardrobe_ready and ui.dress.widget is not None:
            draft = ui.dress.customWares
            refresh_preview(dict((wardrobe_scope['SLOTS'][category], item)
                                 for category, item in draft.items()))
            bind_preview_drag(ui.wareHousePanel, ui.wareHousePanel.widget.modelHit,
                              ui.dress.initDressData.im_func.func_globals)
        else:
            bind_lobby_drag()
            refresh_preview()
        match.refreshInfo()
        lobby_tabs(ui.lobbyButton)
        navigation(ui.navigationButton)
        if not in_character_page():
            head_frame.show()
        close_proxies(COMBAT_WIDGETS)
        hide_background(state)
        show_background(state, log)
    return show
