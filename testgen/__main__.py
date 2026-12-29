"""Start the app: python -m testgen"""

import argparse
import socket
import sys
import webbrowser
from threading import Timer

import uvicorn

from testgen import __version__
from testgen.server import create_app
from testgen.storage import DEFAULT_DATABASE_PATH

HOST = "127.0.0.1"


def _is_free(port: int) -> bool:
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((HOST, port))
        except OSError:
            return False
    return True


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m testgen", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--port", type=int, default=8321)
    parser.add_argument("--no-browser", action="store_true", help="don't open a browser window")
    parser.add_argument("--data", default=str(DEFAULT_DATABASE_PATH), help="where cases are saved")
    parser.add_argument("--env", default=".env", help="where AI settings and keys are saved")
    options = parser.parse_args()
    if not _is_free(options.port):
        sys.exit(
            f"Port {options.port} is already in use. The app may be open already at "
            f"http://{HOST}:{options.port}. To start another, add --port {options.port + 1}"
        )
    app = create_app(options.data, options.env)
    address = f"http://{HOST}:{options.port}"
    print(f"Test Case Generator is running at {address}\nPress Ctrl+C to stop it.", flush=True)
    if not options.no_browser:
        Timer(0.8, webbrowser.open, [address]).start()
    uvicorn.run(app, host=HOST, port=options.port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
