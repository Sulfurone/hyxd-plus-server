"""Run local SDK/login/Mercury servers for the 3.0.43 client."""
import argparse
import ssl
import threading
import time

from login_server import Server as LoginServer, Handler as LoginHandler, LOGS
from sdk_auth import AuthorizationServer, HERE
from tcp_probe import Server as TapServer, Handler as TapHandler
from mercury_server import (
    Server as MercuryServer,
    LoginHandler as MercuryLogin,
    BaseHandler,
    WORLD,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record-packets", action="store_true",
                        help="Save raw/decoded UDP datagrams and per-tick logs")
    parser.add_argument("--map", default="universes/eg/hukou",
                        help="Space geometry mapping path sent during bootstrap")
    args = parser.parse_args()

    WORLD.map_path = args.map.encode("utf-8")
    LOGS.mkdir(exist_ok=True)
    servers = []
    serving = []
    try:
        auth = AuthorizationServer(("127.0.0.1", 443),
                                   log_path=LOGS / "authorization.jsonl", local_login=True)
        auth.status_provider = WORLD.snapshot
        servers.append(auth)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1
        context.maximum_version = ssl.TLSVersion.TLSv1_2
        context.set_ciphers("DEFAULT:@SECLEVEL=0")
        context.load_cert_chain(HERE / "oauth.pem", HERE / "oauth.key")
        auth.tls_context = context
        plain = AuthorizationServer(("127.0.0.1", 18443),
                                    log_path=LOGS / "authorization.jsonl", local_login=True)
        plain.status_provider = WORLD.snapshot
        servers.append(plain)
        # Share the dictionary and lock. Handlers update the dictionary in place.
        plain.sessions = auth.sessions
        plain.session_lock = auth.session_lock
        login = LoginServer(("127.0.0.1", 8766), LoginHandler)
        login.bootstrap_account = True
        servers.append(login)
        for port in (25000, 25100):
            servers.append(TapServer(("127.0.0.1", port), TapHandler))
        hall = MercuryServer(("127.0.0.1", 25000), MercuryLogin)
        hall.record_packets = args.record_packets
        hall.world = WORLD
        base = MercuryServer(("127.0.0.1", 25100), BaseHandler)
        base.record_packets = args.record_packets
        base.world = WORLD
        servers.extend([hall, base])
        for server in servers:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            serving.append(server)
        print("Local SDK/login/Mercury stack ready (status: http://127.0.0.1:18443/status)", flush=True)
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for server in serving:
            server.shutdown()
        for server in servers:
            server.server_close()


if __name__ == "__main__":
    main()
