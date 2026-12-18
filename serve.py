#!/usr/bin/env python3
"""Start Gulaman Orders with waitress. Works on Windows and Linux.

    python serve.py            # normal: listen on 127.0.0.1 only, behind `tailscale serve` (HTTPS)
    python serve.py --setup    # (re)create the config: passwords + secret key
    python serve.py --lan      # testing only: plain HTTP on every network interface

Config (passwords, secret key), the orders database and the log live outside the project
folder, so replacing the folder with a new version never touches the data:
    Windows: %APPDATA%\\gulaman\\     Linux: ~/.config/gulaman/
    files:   config.env, gulaman.db, gulaman.log, gulaman.pid
Daily backups: ~/Backups/gulaman/ (Windows: C:\\Users\\<you>\\Backups\\gulaman\\).
Environment variables (GULAMAN_CONFIG, GULAMAN_DB, GULAMAN_BACKUP_DIR, ...) win over defaults.
"""
import argparse, getpass, logging, os, secrets, sys

KEYS = ("GULAMAN_SECRET", "GULAMAN_ADMIN_PW", "GULAMAN_VIEWER_PW")
MIN_PW = 10


def config_dir():
    if os.name == "nt":
        return os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "gulaman")
    return os.path.join(os.path.expanduser("~"), ".config", "gulaman")


def config_path():
    return os.environ.get("GULAMAN_CONFIG", os.path.join(config_dir(), "config.env"))


def read_config(path):
    cfg = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\r\n")
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                cfg[k.strip()] = v
    return cfg


def ask_password(label):
    while True:
        a = getpass.getpass(f"{label} password ({MIN_PW}+ characters): ")
        if len(a) < MIN_PW:
            print("Too short.")
        elif a != getpass.getpass("Type it again: "):
            print("Didn't match, try again.")
        else:
            return a


def setup(path):
    print(f"Creating {path}")
    admin = ask_password("Admin (can add/edit/delete orders)")
    viewer = ask_password("Viewer (read-only)")
    if admin == viewer:
        sys.exit("Admin and viewer passwords must be different. Run setup again.")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(f"GULAMAN_SECRET={secrets.token_hex(32)}\n"
                f"GULAMAN_ADMIN_PW={admin}\nGULAMAN_VIEWER_PW={viewer}\n")
    print("Saved. To change passwords later, run:  python serve.py --setup")


def main():
    ap = argparse.ArgumentParser(description="Start Gulaman Orders.")
    ap.add_argument("--setup", action="store_true", help="create/replace passwords, then exit")
    ap.add_argument("--lan", action="store_true", help="testing: plain HTTP on all interfaces")
    ap.add_argument("--port", type=int, default=int(os.environ.get("GULAMAN_PORT", 5000)))
    args = ap.parse_args()

    path = config_path()
    if args.setup:
        setup(path)
        return
    if not os.path.exists(path) and not all(os.environ.get(k) for k in KEYS):
        if not sys.stdin or not sys.stdin.isatty():
            sys.exit(f"gulaman: no config at {path}. Run once by hand:  python serve.py --setup")
        setup(path)
    if os.path.exists(path):
        for k, v in read_config(path).items():
            if k in KEYS:
                os.environ.setdefault(k, v)

    data_dir = os.path.dirname(path)
    os.environ.setdefault("GULAMAN_DB", os.path.join(data_dir, "gulaman.db"))
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    os.environ["GULAMAN_PROXY"] = "0" if args.lan else "1"

    # Log to a file next to the config too: on Windows it runs without a console window.
    os.makedirs(data_dir, exist_ok=True)
    handlers = [logging.FileHandler(os.path.join(data_dir, "gulaman.log"), encoding="utf-8")]
    if sys.stderr:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    with open(os.path.join(data_dir, "gulaman.pid"), "w") as f:   # used by stop-gulaman.bat
        f.write(str(os.getpid()))

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from waitress import serve
    from app import app
    logging.getLogger("gulaman").info("serving on http://%s:%d (%s), db %s", host, args.port,
                                      "LAN test mode" if args.lan else "behind tailscale serve",
                                      os.environ["GULAMAN_DB"])
    # Behind tailscale serve: keep its X-Forwarded-* headers (ProxyFix in app.py reads them).
    # Safe because we only listen on 127.0.0.1, so only local processes can set them.
    serve(app, host=host, port=args.port, threads=4,
          clear_untrusted_proxy_headers=args.lan)


if __name__ == "__main__":
    main()
