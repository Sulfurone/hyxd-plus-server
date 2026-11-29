"""Independent, loopback-only entry point for the packaged Windows server."""
import argparse
import json
import os
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Validate files/imports without binding ports')
    parser.add_argument('--game-root', type=Path, help='Optional path for the legacy native session bridge')
    args, remaining = parser.parse_known_args()
    here = Path(__file__).resolve().parent
    if args.game_root:
        os.environ['HYP_GAME_ROOT'] = str(args.game_root.resolve())
    # Sessions are created at runtime, never distributed in the archives.
    (here / 'logs').mkdir(exist_ok=True)
    for name in ('oauth.pem', 'oauth.key', 'protocol/local_serverlist.ini'):
        if not (here / name).is_file():
            raise FileNotFoundError(name)
    import ssl
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(here / 'oauth.pem', here / 'oauth.key')
    import local_stack
    if args.check:
        print(json.dumps({'service': 'pgx-local-stack', 'check': 'ok',
                          'bind': '127.0.0.1', 'python': sys.version.split()[0]}))
        return
    sys.argv = [str(here / 'local_stack.py')] + remaining
    local_stack.main()


if __name__ == '__main__':
    main()
