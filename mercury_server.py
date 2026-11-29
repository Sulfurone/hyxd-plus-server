"""Local protocol-43 BaseApp channel for the 3.0.43 single-player experiment."""
import ctypes as c
from ctypes import wintypes as w
from dataclasses import dataclass, field
import json
from pathlib import Path
import socket
import socketserver
import struct
import threading
import time
import uuid
import zlib

from mercury_protocol import channel_packet, channel_packets, login_request
from mercury_cipher import encrypt, packet_decode, packet_encode

HERE = Path(__file__).resolve().parent
LOGS = HERE / "logs"
LOCK = threading.Lock()
kernel = c.WinDLL("kernel32", use_last_error=True)
kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
kernel.OpenProcess.restype = w.HANDLE
kernel.CloseHandle.argtypes = [w.HANDLE]
kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD)]
kernel.GetProcessTimes.argtypes = [w.HANDLE, c.POINTER(w.FILETIME),
                                  c.POINTER(w.FILETIME), c.POINTER(w.FILETIME),
                                  c.POINTER(w.FILETIME)]


def event(**data):
    with LOCK:
        with (LOGS / "mercury.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"time": time.time(), **data}) + "\n")


def local_key():
    try:
        meta = json.loads((LOGS / "client_session.json").read_text())
        handle = kernel.OpenProcess(0x1000, False, meta["pid"])
        if not handle:
            return None
        try:
            path = c.create_unicode_buffer(32768)
            size = w.DWORD(len(path))
            if not kernel.QueryFullProcessImageNameW(handle, 0, path, c.byref(size)):
                return None
            if Path(path.value).resolve() != (HERE.parent / "game/hyp_beta.exe").resolve():
                return None
            created, exited, system, user = (w.FILETIME() for _ in range(4))
            if not kernel.GetProcessTimes(handle, c.byref(created), c.byref(exited),
                                          c.byref(system), c.byref(user)):
                return None
            created_at = ((created.dwHighDateTime << 32) | created.dwLowDateTime)
            created_at = created_at / 10_000_000 - 11_644_473_600
            if meta["captured"] < created_at:
                return None
        finally:
            kernel.CloseHandle(handle)
        key = (LOGS / "client_session.bin").read_bytes()
        return key if len(key) == meta["key_bytes"] else None
    except (OSError, ValueError, KeyError):
        return None


def login_reply(request, key, port=25100):
    record = (socket.inet_aton("127.0.0.1") + struct.pack(">H", port)
              + b"\x00\x00" + struct.pack("<I", SESSION_KEY) + b"\x00" * 8)
    # This client copies a 20-byte record at RVA 0x41ff25, then rounds the
    # encrypted stream to 8-byte blocks. Stock engine records are shorter.
    encrypted = encrypt(record.ljust(24, b"\x00"), key)
    payload = struct.pack("<I", request.reply_id) + b"\x01" + encrypted
    return struct.pack("<HBI", 0, MESSAGE_REPLY, len(payload)) + payload


SESSION_KEY = 0x12345678

FLAG_HAS_REQUESTS = 0x01
FLAG_HAS_ACKS = 0x04
FLAG_ON_CHANNEL = 0x08
FLAG_IS_RELIABLE = 0x10
FLAG_HAS_SEQUENCE_NUMBER = 0x40
MESSAGE_REPLY = 255
SPACE_DATA_MAPPING_KEY = 1
MAP_PATH = b"universes/eg/hukou"


def fixed_message(method, body):
    return bytes([method]) + body


def variable_message(method, body):
    return bytes([method]) + struct.pack("<H", len(body)) + body


def packet(messages, flags, sequence, acks=(), first_request=None):
    """Build the packet body and footers in PGX 3.0.43 wire order."""
    footer = bytearray()
    if first_request is not None:
        flags |= FLAG_HAS_REQUESTS
        footer += struct.pack("<H", first_request)
    if sequence is not None:
        flags |= FLAG_HAS_SEQUENCE_NUMBER
        footer += struct.pack("<I", sequence)
    if acks:
        flags |= FLAG_HAS_ACKS
        footer += b"".join(struct.pack("<I", ack) for ack in reversed(acks))
        footer += bytes([len(acks)])
    return struct.pack("<H", flags) + b"".join(messages) + bytes(footer)


def base_login_reply(reply_id, key):
    payload = struct.pack("<II", reply_id, SESSION_KEY)
    clear = struct.pack("<HBI", 8, MESSAGE_REPLY, len(payload)) + payload
    return packet_encode(clear, key)


def channel_acks(sequences, key):
    """Build a single ACK packet for one or more reliable client sequences."""
    clear = packet([], FLAG_HAS_ACKS | FLAG_ON_CHANNEL, None,
                   acks=tuple(sequences))
    return packet_encode(clear, key)


def channel_ack(sequence, key):
    return channel_acks((sequence,), key)


def channel_reliable_ack(sequence, key):
    """Reliable ACK form observed from the client after channel setup."""
    clear = packet([], FLAG_HAS_ACKS | FLAG_ON_CHANNEL | FLAG_IS_RELIABLE,
                   None, acks=(sequence,))
    return packet_encode(clear, key)


def geometry_mapping(space_id, map_path=MAP_PATH):
    # The local space has one mapping at the origin. Its entry ID uses the
    # loopback address, a zero port, and salt 1.
    entry_id = socket.inet_aton("127.0.0.1") + struct.pack("<HH", 0, 1)
    header = struct.pack("<I", space_id) + entry_id + struct.pack("<H", SPACE_DATA_MAPPING_KEY)
    transform = struct.pack("<16f", 1, 0, 0, 0,
                                     0, 1, 0, 0,
                                     0, 0, 1, 0,
                                     0, 0, 0, 1)
    return variable_message(7, header + transform + map_path)


def entity_messages(sequence, key, *, acknowledged_sequence, player_id=1001,
                    space_id=1, position=(0.0, 100.0, 0.0),
                    direction=(0.0, 0.0, 0.0), map_path=MAP_PATH):
    pos_bytes = struct.pack("<fff", *position)
    dir_bytes = struct.pack("<fff", *direction)
    messages = [
        fixed_message(0, struct.pack("<I", SESSION_KEY)),
        fixed_message(1, struct.pack("<I", 1048576)),
        fixed_message(2, bytes([10])),
        fixed_message(3, struct.pack("<I", 1000)),
        variable_message(5, struct.pack("<IH", player_id, 3)),
        variable_message(6, struct.pack("<II", space_id, 0) + pos_bytes + dir_bytes),
        geometry_mapping(space_id, map_path),
        fixed_message(89, struct.pack("<IB", player_id, 1)),
    ]
    return packet_encode(packet(messages, FLAG_ON_CHANNEL | FLAG_IS_RELIABLE,
                                sequence, acks=(acknowledged_sequence,)), key)


def create_entity_message(entity_id, entity_type=3, position=(0.0, 100.0, 0.0),
                          direction=(0.0, 0.0, 0.0), properties=b""):
    """Client method 9 (createEntity) + method 11 (enterAoI) bundle."""
    body = (struct.pack("<IH", entity_id, entity_type)
            + struct.pack("<fff", *position)
            + struct.pack("<fff", *direction)
            + properties)
    return variable_message(9, body) + fixed_message(11, struct.pack("<IB", entity_id, 0))


def leave_aoi_message(entity_id):
    """Client method 14 (leaveAoI)."""
    return variable_message(14, struct.pack("<I", entity_id))


# PGX 3.0.43 BaseApp interface table (from protocol/mercury_interfaces.json).
# Tuple: (name, style, length) where style 0 = fixed bytes, style 1 = uint16-LE length prefix.
BASEAPP_MESSAGES = {
    0: ("baseAppLogin", 1, 2),
    1: ("authenticate", 0, 4),
    2: ("avatarUpdateImplicit", 0, 24),
    3: ("avatarUpdateExplicit", 0, 32),
    4: ("avatarUpdateWardImplicit", 0, 24),
    5: ("avatarUpdateWardExplicit", 0, 32),
    6: ("switchInterface", 0, 0),
    7: ("requestEntityUpdate", 1, 2),
    8: ("enableEntities", 0, 8),
    9: ("setSpaceViewportAck", 0, 8),
    10: ("setVehicleAck", 0, 8),
    11: ("restoreClientAck", 0, 4),
    12: ("identifyVersionPoint", 1, 2),
    13: ("summariseVersionPoint", 1, 2),
    14: ("commenceResourceDownload", 1, 2),
    15: ("disconnectClient", 0, 1),
    16: ("resourceVersionTag", 0, 1),
    17: ("entityMessage", 1, 2),
}


@dataclass(frozen=True)
class BaseAppMessage:
    method: int
    name: str
    payload: bytes


def parse_baseapp_messages(body):
    """Parse a BaseApp channel message stream into individual messages."""
    messages = []
    cursor = 0
    total = len(body)
    while cursor < total:
        method = body[cursor]
        cursor += 1
        if method in BASEAPP_MESSAGES:
            name, style, length = BASEAPP_MESSAGES[method]
            if style == 0:
                if cursor + length > total:
                    raise ValueError(f"truncated fixed BaseApp message {name} ({method})")
                payload = body[cursor:cursor + length]
                cursor += length
            else:
                if cursor + 2 > total:
                    raise ValueError(f"truncated variable BaseApp header {name} ({method})")
                size = struct.unpack_from("<H", body, cursor)[0]
                cursor += 2
                if cursor + size > total:
                    raise ValueError(f"truncated variable BaseApp payload {name} ({method})")
                payload = body[cursor:cursor + size]
                cursor += size
        elif method >= 0x80:
            if cursor + 2 > total:
                raise ValueError(f"truncated entityMessage 0x{method:02x} header")
            size = struct.unpack_from("<H", body, cursor)[0]
            cursor += 2
            if cursor + size > total:
                raise ValueError(f"truncated entityMessage 0x{method:02x} payload")
            name = f"entity_0x{method:02x}"
            payload = body[cursor:cursor + size]
            cursor += size
        else:
            raise ValueError(f"unknown BaseApp message id {method}")
        messages.append(BaseAppMessage(method, name, payload))
    return messages


def parse_avatar_update(method, payload):
    """Extract space_id, vehicle_id, and (x, y, z) from avatarUpdateExplicit/Implicit."""
    if method in (3, 5) and len(payload) == 32:
        space_id, vehicle_id, x, y, z = struct.unpack_from("<IIfff", payload, 0)
        return space_id, vehicle_id, (x, y, z)
    if method in (2, 4) and len(payload) == 24:
        x, y, z = struct.unpack_from("<fff", payload, 0)
        return None, None, (x, y, z)
    return None, None, None


def requests_entities(body):
    """Return True if the message stream contains enableEntities (method 8)."""
    if len(body) >= 14 and body.startswith(struct.pack("<BIB", 1, SESSION_KEY, 8)):
        return True
    try:
        return any(msg.method == 8 for msg in parse_baseapp_messages(body))
    except ValueError:
        return False


@dataclass
class PlayerSession:
    peer_address: tuple
    entity_id: int
    space_id: int = 1
    vehicle_id: int = 0
    position: tuple = (0.0, 100.0, 0.0)
    direction: tuple = (0.0, 0.0, 0.0)
    sequence: int = 0
    bootstrap: bytes | None = None
    bootstrap_sequence: int = 0
    bootstrap_acked: bool = False
    connected_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    packets_in: int = 0
    last_client_seq: int | None = None
    rpc_counts: dict = field(default_factory=dict)


class WorldState:
    """Thread-safe state for connected BaseApp players and world telemetry."""

    def __init__(self, *, map_path=MAP_PATH, spawn_pos=(0.0, 100.0, 0.0)):
        self.lock = threading.RLock()
        self.sessions = {}
        self.next_entity_id = 1001
        self.map_path = map_path
        self.spawn_pos = spawn_pos
        self.total_packets = 0
        self.total_disconnects = 0

    def reset(self):
        with self.lock:
            self.sessions.clear()
            self.next_entity_id = 1001

    def get_or_create(self, peer_address):
        with self.lock:
            session = self.sessions.get(peer_address)
            if session is None:
                session = PlayerSession(
                    peer_address=peer_address,
                    entity_id=self.next_entity_id,
                    position=self.spawn_pos,
                )
                self.next_entity_id += 1
                self.sessions[peer_address] = session
            session.last_seen = time.time()
            return session

    def remove(self, peer_address):
        with self.lock:
            session = self.sessions.pop(peer_address, None)
            if session is not None:
                self.total_disconnects += 1
            return session

    def other_players(self, peer_address, space_id):
        with self.lock:
            return [
                s for addr, s in self.sessions.items()
                if addr != peer_address and s.bootstrap_acked and s.space_id == space_id
            ]

    def snapshot(self):
        with self.lock:
            players = [
                {
                    "entity_id": s.entity_id,
                    "peer": f"{s.peer_address[0]}:{s.peer_address[1]}",
                    "space_id": s.space_id,
                    "position": [round(v, 3) for v in s.position],
                    "packets_in": s.packets_in,
                    "bootstrap_acked": s.bootstrap_acked,
                    "last_client_seq": s.last_client_seq,
                    "rpc_counts": dict(s.rpc_counts),
                }
                for s in self.sessions.values()
            ]
            return {
                "map_path": self.map_path.decode("utf-8", errors="replace"),
                "active_players": len(players),
                "total_packets": self.total_packets,
                "total_disconnects": self.total_disconnects,
                "players": players,
            }


WORLD = WorldState()
SESSIONS = WORLD.sessions
SESSION_LOCK = WORLD.lock


def _decode_telemetry_rpc(payload):
    idx = payload.find(b"\x78\x9c")
    if idx < 0:
        idx = payload.find(b"\x78\x5e")
    if idx < 0:
        return None
    try:
        raw = zlib.decompress(payload[idx:])
        return {"decompressed_bytes": len(raw)}
    except zlib.error:
        return None


class LoginHandler(socketserver.BaseRequestHandler):
    def handle(self):
        data, endpoint = self.request
        # Ignore echoes of our own reply.  They share UDP port 25000 with the
        # client login socket and would otherwise be parsed as malformed
        # requests during local integration.
        if len(data) >= 3 and struct.unpack_from("<HB", data)[0:2] == (0, MESSAGE_REPLY):
            return
        record_packets = getattr(self.server, "record_packets", False)
        name = "hall_login_%d_%s.bin" % (time.time_ns(), uuid.uuid4().hex)
        if record_packets:
            (LOGS / name).write_bytes(data)
        try:
            request = login_request(data)
            if request.version != 43:
                raise ValueError("unsupported login version")
            key = local_key()
            if key is None:
                event(event="waiting_for_local_key", capture=name)
                return
            reply = login_reply(request, key)
            endpoint.sendto(reply, self.client_address)
            event(event="login_reply", version=request.version, size=len(reply), capture=name)
        except (ValueError, OSError) as error:
            event(event="login_error", reason=str(error), capture=name)


class BaseHandler(socketserver.BaseRequestHandler):
    def handle(self):
        data, endpoint = self.request
        record_packets = getattr(self.server, "record_packets", False)
        world = getattr(self.server, "world", WORLD)
        name = "base_request_%d_%s.bin" % (time.time_ns(), uuid.uuid4().hex)
        if record_packets:
            (LOGS / name).write_bytes(data)
        peer_addr = self.client_address
        peer_port = peer_addr[1]
        if record_packets:
            event(event="base_datagram", size=len(data), capture=name,
                  peer_port=peer_port)
        if len(data) == 21 and struct.unpack_from("<HBH", data) == (1, 0, 8):
            reply_id, next_request, session_id, attempt = struct.unpack_from("<IHII", data, 5)
            if next_request != 0 or session_id != SESSION_KEY or data[-2:] != b"\x02\x00":
                event(event="invalid_base_login", capture=name)
                return
            key = local_key()
            if key is None:
                event(event="base_waiting_for_key", capture=name)
                return
            response = base_login_reply(reply_id, key)
            endpoint.sendto(response, peer_addr)
            with world.lock:
                world.remove(peer_addr)
                session = world.get_or_create(peer_addr)
            event(event="base_login_reply", attempt=attempt, size=len(response),
                  entity_id=session.entity_id, capture=name)
            return
        key = local_key()
        if key is None:
            return
        try:
            clear = packet_decode(data, key)
            if len(clear) < 3:
                raise ValueError("short BaseApp packet")
            if record_packets:
                (LOGS / name.replace(".bin", ".decoded.bin")).write_bytes(clear)
            packets = channel_packets(clear)
            reliable_seqs = []
            send_bootstrap = False
            bootstrap_seq_ack = None
            disconnected = False
            newly_bootstrapped = False

            with world.lock:
                world.total_packets += 1
                session = world.get_or_create(peer_addr)
                session.packets_in += 1

                for decoded in packets:
                    flags = decoded.flags
                    client_sequence = decoded.sequence
                    if client_sequence is not None:
                        session.last_client_seq = client_sequence
                    if record_packets:
                        event(event="base_decoded", flags=flags,
                              first_method=decoded.body[0] if decoded.body else None,
                              size=len(clear), client_sequence=client_sequence,
                              client_acks=decoded.acks,
                              piggybacks=len(decoded.piggybacks), capture=name)

                    if session.bootstrap is not None and not session.bootstrap_acked:
                        if (session.bootstrap_sequence in decoded.acks or
                                (decoded.cumulative_ack is not None and
                                 decoded.cumulative_ack > session.bootstrap_sequence)):
                            session.bootstrap_acked = True
                            newly_bootstrapped = True

                    try:
                        parsed_msgs = parse_baseapp_messages(decoded.body)
                    except ValueError as parse_err:
                        parsed_msgs = []
                        event(event="base_unparsed_payload", reason=str(parse_err),
                              size=len(decoded.body), capture=name)

                    wants_entities = any(m.method == 8 for m in parsed_msgs)
                    for msg in parsed_msgs:
                        if msg.method in (2, 3, 4, 5):
                            space_id, vehicle_id, pos = parse_avatar_update(msg.method, msg.payload)
                            if space_id is not None:
                                session.space_id = space_id
                            if vehicle_id is not None:
                                session.vehicle_id = vehicle_id
                            if pos is not None:
                                session.position = pos
                        elif msg.method == 15:
                            disconnected = True
                            reason = msg.payload[0] if msg.payload else 0
                            event(event="disconnect_client", entity_id=session.entity_id,
                                  reason=reason, peer_port=peer_port)
                        elif msg.method >= 0x80:
                            key_name = msg.name
                            count = session.rpc_counts.get(key_name, 0) + 1
                            session.rpc_counts[key_name] = count
                            if count == 1:
                                extra = _decode_telemetry_rpc(msg.payload) if msg.method == 0xd7 else None
                                event(event="entity_rpc", entity_id=session.entity_id,
                                      rpc=key_name, size=len(msg.payload), extra=extra)

                    if client_sequence is not None and wants_entities:
                        if session.bootstrap is None:
                            sequence = session.sequence
                            session.bootstrap = entity_messages(
                                sequence, key, acknowledged_sequence=client_sequence,
                                player_id=session.entity_id, space_id=session.space_id,
                                position=session.position, direction=session.direction,
                                map_path=world.map_path)
                            session.bootstrap_sequence = sequence
                            session.sequence += 1
                            event(event="entity_bootstrap", sequence=sequence,
                                  entity_id=session.entity_id,
                                  size=len(session.bootstrap), capture=name)
                        if not session.bootstrap_acked:
                            send_bootstrap = True
                            bootstrap_seq_ack = client_sequence
                        else:
                            reliable_seqs.append(client_sequence)
                    elif client_sequence is not None and (flags & FLAG_IS_RELIABLE):
                        reliable_seqs.append(client_sequence)

                if send_bootstrap:
                    endpoint.sendto(session.bootstrap, peer_addr)
                    if record_packets and bootstrap_seq_ack is not None:
                        event(event="entity_bootstrap_sent", sequence=session.bootstrap_sequence,
                              ack=bootstrap_seq_ack)
                elif reliable_seqs:
                    endpoint.sendto(channel_acks(reliable_seqs, key), peer_addr)
                    if record_packets:
                        event(event="channel_ack", sequence=reliable_seqs[-1], capture=name)

                if newly_bootstrapped:
                    others = world.other_players(peer_addr, session.space_id)
                    for other in others:
                        # Notify new player of existing player
                        seq_new = session.sequence
                        session.sequence += 1
                        pkt_for_new = packet_encode(
                            packet([create_entity_message(other.entity_id, 3, other.position, other.direction)],
                                   FLAG_ON_CHANNEL | FLAG_IS_RELIABLE, seq_new),
                            key,
                        )
                        endpoint.sendto(pkt_for_new, peer_addr)
                        # Notify existing player of new player
                        seq_other = other.sequence
                        other.sequence += 1
                        pkt_for_other = packet_encode(
                            packet([create_entity_message(session.entity_id, 3, session.position, session.direction)],
                                   FLAG_ON_CHANNEL | FLAG_IS_RELIABLE, seq_other),
                            key,
                        )
                        endpoint.sendto(pkt_for_other, other.peer_address)

                if disconnected:
                    others = world.other_players(peer_addr, session.space_id)
                    removed = world.remove(peer_addr)
                    if removed is not None:
                        for other in others:
                            seq_other = other.sequence
                            other.sequence += 1
                            pkt_leave = packet_encode(
                                packet([leave_aoi_message(removed.entity_id)],
                                       FLAG_ON_CHANNEL | FLAG_IS_RELIABLE, seq_other),
                                key,
                            )
                            endpoint.sendto(pkt_leave, other.peer_address)
        except ValueError as error:
            event(event="base_decode_error", reason=str(error), capture=name)


class Server(socketserver.ThreadingUDPServer):
    allow_reuse_address = True
    daemon_threads = True
    record_packets = False
    world = WORLD
