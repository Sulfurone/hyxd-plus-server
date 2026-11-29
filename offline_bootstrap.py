"""Local startup bridge, executed by the installed Python 2 game client."""
import os
import sys
import time
import traceback

import BigWorld
import Math
import game
import gameglobal

# The client loads local scripts with execfile; their imports need the helper
# directory on sys.path before offline_chips/offline_chip_effects are executed.
SERVER_DIR = 'I:/hyxd/hyp/_local_server'
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

SOURCE = 'I:/hyxd/hyp/_local_server/offline_bootstrap.py'
LOG = 'I:/hyxd/hyp/_local_server/logs/offline-bootstrap.log'
SPAWN = (61.0, 60.0, 108.0)

gameglobal._hypOfflineGeneration = getattr(gameglobal, '_hypOfflineGeneration', 0) + 1
GENERATION = gameglobal._hypOfflineGeneration
gameglobal._hypOfflineMotionGeneration = getattr(gameglobal, '_hypOfflineMotionGeneration', 0) + 1
STATE = getattr(gameglobal, '_hypLocalOffline', {})
gameglobal._hypLocalOffline = STATE
STATE.setdefault('lobby_visited', bool(STATE.get('ready')))
_last_position = None
_last_facing = None
_last_facing_time = 0
_last_move_log_time = 0
_last_performance_time = 0


def log(message):
    with open(LOG, 'a') as stream:
        stream.write('%s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), message))


def stage(message):
    if STATE.get('stage') != message:
        STATE['stage'] = message
        log(message)


def current():
    return GENERATION == gameglobal._hypOfflineGeneration


def retry(delay=1.0):
    BigWorld.callback(delay, run)


def ensure_chip_helpers():
    """Import Claude's helper modules from the local server directory."""
    try:
        import offline_chip_profiles
        import offline_chip_native
    except ImportError:
        log('Local chip helpers unavailable: %s' % traceback.format_exc())
        return False
    return True


def install_lobby(player):
    ensure_chip_helpers()
    scope = {}
    execfile('I:/hyxd/hyp/_local_server/offline_lobby.py', scope)
    return scope['install'](player, STATE, log)


def _chip_data_table(module_name, attr_name):
    """Read data.<name>.data; import the real submodule when only a package exists."""
    module = sys.modules.get(module_name)
    if module is None:
        try:
            __import__(module_name)
        except ImportError:
            module = None
        else:
            module = sys.modules.get(module_name)
    if module is None:
        package = sys.modules.get('data')
        module = getattr(package, attr_name, None) if package is not None else None
    if isinstance(module, dict):
        return module
    return getattr(module, 'data', None) if module is not None else None


def cache_native_chip_tables():
    """Give Claude's native adapter the real dict tables before core.apply."""
    reverse = _chip_data_table('data.passive_skill_reverse_data',
                               'passive_skill_reverse_data')
    flags = _chip_data_table('data.skill_flag_data', 'skill_flag_data')
    if reverse:
        STATE['native_passive_skill_reverse_data'] = reverse
    if flags:
        STATE['native_skill_flag_data'] = flags
    return bool(reverse and flags)


def install_chip_effects(player):
    ensure_chip_helpers()
    cache_native_chip_tables()
    scope = {}
    execfile('I:/hyxd/hyp/_local_server/offline_chip_effects.py', scope)
    scope['install'](player, STATE, log)
    return scope


def reapply_chip_runtime(player):
    """Single entry for startup/reload/respawn/reset callers."""
    apply_core = STATE.get('apply_local_chip_loadout')
    if callable(apply_core):
        apply_core(player)
    apply_local = STATE.get('chip_apply_local')
    if callable(apply_local):
        apply_local(player)


def enable_battle_terrain():
    # Same terrain renderer initialization as the native login video setup.
    BigWorld.renderTerrainUFO(True)
    BigWorld.setTerrainRenderLevel(4)
    BigWorld.terrainNormalMapViewDist(700)
    BigWorld.setTerrainEnable(True)


def dress_local_player(aspect, physique):
    # Use garments the installed client has loaded for each skeleton.
    shirt, pants = (84704, 87709) if physique.isFemale() else (84401, 87401)
    clothes = (('equipShirt', shirt), ('equipPants', pants), ('equipShoes', 88001))
    changed = False
    for slot, item_id in clothes:
        equipped = getattr(aspect, slot)
        if not equipped or (slot == 'equipPants' and equipped == 87000):
            setattr(aspect, slot, item_id)
            changed = True
    return changed


def install_clean_model_prerequisites():
    """Fallback missing *_big.model paths in MultiPartRes.getPrerequisites so bodyUpdate never stalls."""
    charres = next((mod for name, mod in sys.modules.items()
                    if name.lower().endswith('helpers.charres')), None)
    if charres is None or not hasattr(charres, 'MultiPartRes'):
        return False
    mpr_cls = charres.MultiPartRes
    original = getattr(mpr_cls, '_hypOriginalGetPrerequisites', mpr_cls.getPrerequisites)
    mpr_cls._hypOriginalGetPrerequisites = original
    import ResMgr

    def clean_prerequisites(self):
        prereqs = original(self)
        if not gameglobal.isOffline or not prereqs:
            return prereqs
        cleaned = []
        for entry in prereqs:
            if hasattr(entry, 'endswith') and entry.endswith('.model'):
                if ResMgr.fileExist(entry):
                    cleaned.append(entry)
                elif entry.endswith('_big.model'):
                    fallback = entry[:-10] + '.model'
                    if ResMgr.fileExist(fallback):
                        cleaned.append(fallback)
            else:
                cleaned.append(entry)
        return cleaned

    mpr_cls.getPrerequisites = clean_prerequisites
    return True


def strip_conflicting_naked_parts(player):
    """Immediately detach stale naked submodels that conflict with equipped clothing."""
    model = getattr(player, 'model', None)
    aspect = getattr(player, 'battleAspect', None)
    if model is None or aspect is None:
        return False
    sources = getattr(model, 'sources', ()) or ()
    if not sources:
        return False
    checks = (
        (getattr(aspect, 'equipPants', 0), '_leg.model'),
        (getattr(aspect, 'equipShirt', 0) or getattr(aspect, 'equipJacket', 0), '_body.model'),
        (getattr(aspect, 'equipShoes', 0), '_foot.model'),
        (getattr(aspect, 'equipHands', 0), '_hand.model'),
        (getattr(aspect, 'equipHead', 0), '_hair.model'),
    )
    removed = False
    del_sub = getattr(model, 'delSubModel', None)
    for equipped, suffix in checks:
        if not equipped:
            continue
        for src in list(sources):
            if hasattr(src, 'endswith') and src.endswith(suffix):
                if callable(del_sub):
                    try:
                        del_sub(src)
                        removed = True
                    except Exception:
                        pass
                else:
                    removed = True
    return removed


def has_conflicting_naked_parts(player):
    """Detect stale naked body/leg/foot/hand/hair submodels left behind by incremental bodyPartsUpdate."""
    model = getattr(player, 'model', None)
    aspect = getattr(player, 'battleAspect', None)
    if model is None or aspect is None:
        return False
    sources = getattr(model, 'sources', ()) or ()
    if not sources:
        return False
    checks = (
        (getattr(aspect, 'equipPants', 0), '_leg.model'),
        (getattr(aspect, 'equipShirt', 0) or getattr(aspect, 'equipJacket', 0), '_body.model'),
        (getattr(aspect, 'equipShoes', 0), '_foot.model'),
        (getattr(aspect, 'equipHands', 0), '_hand.model'),
        (getattr(aspect, 'equipHead', 0), '_hair.model'),
    )
    for equipped, suffix in checks:
        if equipped and any(hasattr(src, 'endswith') and src.endswith(suffix) for src in sources):
            return True
    return False


def bind_model(player):
    model = getattr(player, 'model', None)
    if model is None:
        return
    servo = STATE.get('pose_servo')
    if servo is not None and servo in model.motors:
        model.delMotor(servo)
    on_vehicle = player.isOnVehicle()
    on_plane = player.isOnPlane()
    hand_climbing = getattr(getattr(player, 'moveState', None), 'isClimbState', False)
    climbing = getattr(player, 'climbCode', '') or (player.physics is not None and player.physics.isClimbing)
    if player.inParachuting() or on_vehicle or on_plane or hand_climbing or climbing:
        STATE['bound_model'] = None
        if climbing and not hand_climbing:
            heading = STATE.get('climb_heading', player.yaw)
            model.yaw = heading
        return
    # Strip any stale naked leg/body/foot submodels underneath clothes immediately
    # and trigger a clean bodyUpdate() if any remain.
    if has_conflicting_naked_parts(player):
        strip_conflicting_naked_parts(player)
        ms = getattr(player, 'modelServer', None)
        if (ms is not None and getattr(ms, 'bodyUpdateStatus', 0) == 0
                and time.time() - STATE.get('body_clean_rebuild_at', 0.0) > 3.0):
            STATE['body_clean_rebuild_at'] = time.time()
            try:
                ms.bodyUpdateStatus = 0
                ms.bodyUpdate()
                log('Rebuilding player body model to strip conflicting naked parts')
            except Exception:
                pass
    # Let native PlayerAvatarFilter + ActionMatcher drive smooth footsteps,
    # upper/lower body twist, run banking, and turn-in-place without a rigid Servo.
    if STATE.get('bound_model') is not model:
        matcher = getattr(player, 'am', None)
        if matcher is None and model.motors:
            matcher = model.motors[0]
        if matcher is not None:
            try:
                matcher.target = None
            except Exception:
                pass
            if hasattr(matcher, 'enableYaw'):
                matcher.enableYaw = True
            if hasattr(matcher, 'matchActionOnly'):
                matcher.matchActionOnly = False
            if hasattr(matcher, 'matcherCoupled'):
                matcher.matcherCoupled = True
            if hasattr(matcher, 'applyMoveSmooth'):
                matcher.applyMoveSmooth = True
            if hasattr(matcher, 'applyRunRoll'):
                matcher.applyRunRoll = True
        if hasattr(player, 'resetTwistSpeed'):
            try:
                player.resetTwistSpeed()
            except Exception:
                pass
        if hasattr(player, 'setEnableDirSmooth'):
            try:
                player.setEnableDirSmooth(True)
            except Exception:
                pass
        STATE['bound_model'] = model
        log('Restored native ActionMatcher smooth locomotion')


def run():
    if not current():
        return
    try:
        if not hasattr(gameglobal, '_hypOfflineStderr'):
            gameglobal._hypOfflineStderr = open('I:/hyxd/hyp/_local_server/logs/offline-python-errors.log', 'a', 0)
        sys.stderr = gameglobal._hypOfflineStderr
        if not hasattr(gameglobal.rds.ui, 'uiObj'):
            stage('Waiting for UI initOK')
            retry()
            return
        gameglobal.isOffline = True
        BigWorld.enableOfflineFocus(False)
        install_clean_model_prerequisites()
        player = BigWorld.player()
        in_lobby = STATE.get('lobby_active', False)
        if player is None:
            manager = game.lobbyScene.getManagerInstance()
            if manager.lobbyScene is not None:
                manager.lobbyScene.unLoadSpace()
            if 'space' not in STATE:
                STATE['space'] = BigWorld.createSpace()
            space = STATE['space']
            gameglobal.rds.spaceName = 'universes/eg/hukou'
            if 'mapping' not in STATE:
                STATE['mapping'] = BigWorld.addSpaceGeometryMapping(space, None, 'universes/eg/hukou')
                gameglobal.rds.clientSpaceMapping = STATE['mapping']
                log('Loaded original hukou map into space %r' % space)
            info = game.getOfflineAvatarInfo()
            info.update(hp=100, maxHp=100, avatarStatus=5)
            dress_local_player(info['battleAspect'], info['physique'])
            player_id = BigWorld.createEntity('Avatar', space, 0, Math.Vector3(*SPAWN), Math.Vector3(0, 0, 0), info)
            BigWorld.player(BigWorld.entities.get(player_id))
            player = BigWorld.player()
            log('Created original Avatar id=%r' % player_id)
        if not hasattr(player, 'clientEquipsAndInv'):
            player.onBecomePlayer()
        if player.physics is None:
            player.enterWorld()
        if STATE.get('battle_renderer_space') != player.spaceID:
            BigWorld.camera().spaceID = player.spaceID
            BigWorld.darkWorld(False)
            enable_battle_terrain()
            BigWorld.setFloraEnable(True)
            BigWorld.worldDrawEnabled(True)
            STATE['battle_renderer_space'] = player.spaceID
        sources = getattr(player.model, 'sources', ()) if player.model else ()
        if not sources or sources == ('effect/dummy/effectdummy.model',):
            if time.time() - STATE.get('body_retry_at', 0) > 10:
                player.modelServer.bodyUpdateStatus = 0
                player.modelServer.bodyUpdate()
                STATE['body_retry_at'] = time.time()
            stage('Waiting for original body model')
            retry()
            return
        if dress_local_player(player.battleAspect, player.physique):
            player.set_battleAspect(None)
        if not STATE.get('health_initialized'):
            old_max_hp = getattr(player, 'maxHp', 0)
            old_hp = getattr(player, 'hp', 0)
            player.maxHp = 10000
            player.hp = 10000
            if hasattr(player, 'power'):
                old_power = player.power
                player.power = 0
                if hasattr(player, 'set_power'):
                    player.set_power(old_power)
            if hasattr(player, 'set_maxHp'):
                player.set_maxHp(old_max_hp)
            if hasattr(player, 'set_hp'):
                player.set_hp(old_hp)
            STATE['health_initialized'] = True
        types = player._onLoaded.im_func.func_globals['gametypes']
        if (player.avatarStatus != types.AVATAR_STATUS_IN_COMBAT
                and player.avatarStatus != types.AVATAR_STATUS_ONBOARD
                and player.avatarStatus not in types.AVATAR_STATUS_PARACHUTINGS):
            player.avatarStatus = types.AVATAR_STATUS_IN_COMBAT
            player.refreshAvatarStatus(player.avatarStatus)
        if not STATE.get('positioned'):
            hit = BigWorld.collide(player.spaceID, (SPAWN[0], 1000.0, SPAWN[2]), (SPAWN[0], -1000.0, SPAWN[2]))
            if hit is None:
                stage('Waiting for spawn collision geometry')
                retry()
                return
            position = hit[0]
            player.physics.teleport(Math.Vector3(position.x, position.y + 0.2, position.z))
            STATE['positioned'] = True
        bind_model(player)
        if not getattr(player, 'teamEntIds', None):
            player.teamEntIds = [player.id]
        if not getattr(player, 'teamInfo', None) or player.id not in player.teamInfo:
            player.teamInfo = {
                player.id: {
                    'roleName': getattr(player, 'roleName', 'Player'),
                    'pos': tuple(player.position),
                    'yaw': BigWorld.dcursor().yaw,
                    'isOnVehicle': False,
                    'avatarStatus': player.avatarStatus,
                    'isDead': False,
                    'isOffline': False,
                }
            }
        gameglobal.rds.ui.loginView.hide()
        if not in_lobby:
            gameglobal.rds.ui.littleMap.show()
            lm = gameglobal.rds.ui.littleMap
            if lm.widget is not None and getattr(lm, 'playerIcon', None) is None:
                lm.loadTeamIcon()
                lm.refreshIcons()
            gameglobal.rds.ui.playerChat.show()
        STATE['ready'] = True
        stage('Offline map and player ready')
        log('Native transform motors=%r' % [name for name in dir(BigWorld) if any(word in name.lower() for word in ('servo', 'motor', 'tracker', 'yaw', 'filter', 'matrix'))])
        log('Combat snapshot holding=%r hp=%r maxHp=%r equipState=%r inScriptControl=%r' % (player.holdingEquipment, player.hp, player.maxHp, player.equipState, player.inScriptControl))
        interaction_scope = {}
        execfile('I:/hyxd/hyp/_local_server/offline_interactions.py', interaction_scope)
        interaction_scope['install'](player, STATE, log)
        combat_scope = {}
        execfile('I:/hyxd/hyp/_local_server/offline_combat.py', combat_scope)
        combat_scope['install'](player, STATE, log)
        # Effects must bind callbacks before world install so pickup, weapon,
        # trap and footstep hooks call real consumers.  Native table caching
        # also happens here, before lobby registers core native apply.
        install_chip_effects(player)
        world_scope = {}
        execfile('I:/hyxd/hyp/_local_server/offline_world.py', world_scope)
        world_scope['install'](player, STATE, log)
        if not in_lobby:
            target_scope = {}
            execfile('I:/hyxd/hyp/_local_server/offline_targets.py', target_scope)
            target_scope['install'](player, STATE, log)
        ai_scope = {}
        execfile('I:/hyxd/hyp/_local_server/offline_ai.py', ai_scope)
        ai_scope['install'](player, STATE, log)
        round_scope = {}
        execfile('I:/hyxd/hyp/_local_server/offline_round.py', round_scope)
        round_scope['install'](player, STATE, log)
        show_lobby = install_lobby(player)
        reapply_chip_runtime(player)
        if not STATE.get('lobby_visited'):
            def open_initial_lobby():
                if not current() or BigWorld.player() is not player or STATE.get('lobby_visited'):
                    return
                # The avatar model and collision are ready before the native
                # terrain loader finishes. Keep the battle camera in its own
                # space until _onLoaded completes the remaining streaming.
                if not player.isOnLoaded or player.ap.inLoadingProgress:
                    BigWorld.callback(0.5, open_initial_lobby)
                    return
                show_lobby()
            open_initial_lobby()
        weapon = player.getActivedWeapon()
        if weapon and hasattr(weapon, 'waitRealThrow') and weapon.isThrow:
            log('Completing stalled local grenade throw')
            weapon.realThrowGrenade()
            weapon.isHold = False
            weapon.isThrow = False
            weapon.waitRealThrow = False
        cam = BigWorld.camera()
        dc = BigWorld.dcursor()
        ap = getattr(player, 'ap', None)
        ap_info = {k: getattr(ap, k, None) for k in dir(ap) if 'yaw' in k.lower() or 'turn' in k.lower() or 'seek' in k.lower() or 'lock' in k.lower() or 'dir' in k.lower()} if ap else {}
        dc_info = {k: getattr(dc, k, None) for k in dir(dc) if not k.startswith('_') and not callable(getattr(dc, k, None))}
        log('Ready id=%r pos=%r yaw=%r model_yaw=%r cam_dir=%r dc=%r ap=%r' % (
            player.id, player.position, player.yaw, player.model.yaw, getattr(cam, 'direction', None),
            dc_info, ap_info))
    except Exception:
        log(traceback.format_exc())
        retry(2.0)


def monitor_movement():
    global _last_position, _last_facing, _last_facing_time, _last_move_log_time, _last_performance_time
    if not current():
        return
    try:
        player = BigWorld.player()
        if (STATE.get('ready') and not STATE.get('lobby_active')
                and player is not None and player.model is not None):
            native_model_yaw = player.model.yaw
            bind_model(player)
            update_view = STATE.get('update_wingsuit_view')
            if update_view is not None:
                update_view(player)
            facing = (BigWorld.dcursor().yaw, player.yaw, player.model.yaw)
            if time.time() - _last_facing_time > 0.5 and (not _last_facing or abs(facing[0] - _last_facing[0]) > 0.15):
                log('Facing cameraYaw=%r playerYaw=%r modelYaw=%r nativeModelYaw=%r pitch=%r roll=%r' % (facing[0], facing[1], facing[2], native_model_yaw, player.pitch, player.roll))
                _last_facing = facing
                _last_facing_time = time.time()
            position = tuple(player.position)
            if time.time() - _last_performance_time > 10:
                log('Local performance fps=%r entities=%r vehicles=%r lootModels=%r' % (
                    BigWorld.getFps(), len(BigWorld.entities), len(STATE.get('local_vehicles', {})),
                    sum(entry.get('fake_id') is not None for entry in STATE.get('local_loot', {}).values())))
                _last_performance_time = time.time()
            if time.time() - _last_move_log_time > 1 and (_last_position is None or sum((a-b)**2 for a, b in zip(position, _last_position)) > 0.0025):
                log('Movement position=%r model=%r camera=%r' % (position, player.model.position, BigWorld.camera().position))
                _last_position = position
                _last_move_log_time = time.time()
    except Exception:
        log(traceback.format_exc())
    BigWorld.callback(0.5 if STATE.get('lobby_active') else 0.0, monitor_movement)


def watch_source(previous=os.stat(SOURCE).st_mtime):
    if not current():
        return
    if os.stat(SOURCE).st_mtime != previous:
        execfile(SOURCE, {'__name__': '_hyp_local_offline'})
    else:
        BigWorld.callback(1.0, watch_source)


run()
BigWorld.callback(0.0, monitor_movement)
BigWorld.callback(1.0, watch_source)
