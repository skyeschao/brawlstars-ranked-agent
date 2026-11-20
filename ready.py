"""`ready up`: start True IGL from any terminal.

One-time install (adds a `ready` command, then open a new terminal):
    Mac:      python3 ready.py install
    Windows:  python ready.py install

Then, from anywhere:
    ready up                   start True IGL from local code and data, opens the browser
    ready up --pull            pull latest code and data before starting
    ready up --no-reload       disable automatic restart when local source files change
    ready up --min-rank 19     any app.py option works (--spotlight EDGAR, --port 9000, ...)
    ready uninstall            remove the `ready` command
"""

import os
import random
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "ready.py")
BEGIN, END = "# >>> brawlstars ready up >>>", "# <<< brawlstars ready up <<<"
WIN_DIR = os.path.join(os.environ.get("LOCALAPPDATA", ""), "brawlstars-ready")

HYPE = [
    "🔥 Readying up... Masters, here we come.",
    "🦶 Fang is lacing up his kicks...",
    "📈 Loading the meta. Please do not blind first-pick a thrower.",
    "🧊 Scouting the bans... someone always bans Mr. P.",
    "🎮 Ready up! Remember: it's never your fault. (It's the random's fault.)",
    "🏆 Legendary is just Masters that hasn't happened yet.",
    "🍿 Fresh Kicks equipped. Corn-Fu loaded. Let's draft.",
    "📣 GG EZ in advance.",
]
NOT_READY = [
    "😴 You're not ready. Type: ready up",
    "🛑 Unready. The only way is: ready up",
    "🤨 Ready... what? Try: ready up",
]


def say(msg):
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:  # old Windows consoles
        print(msg.encode("ascii", "ignore").decode().strip(), flush=True)


def up(args):
    say(random.choice(HYPE))
    no_reload = "--no-reload" in args
    app_args = [arg for arg in args if arg != "--no-reload"]
    app_script = os.path.join(HERE, "app.py")
    if no_reload:
        return subprocess.call([sys.executable, app_script, *app_args], cwd=HERE)

    def source_snapshot():
        paths = list(Path(HERE).glob("*.py"))
        paths.extend(path for path in (Path(HERE) / "accounts.json",) if path.exists())
        for folder in ("web", "knowledge"):
            root = Path(HERE) / folder
            if root.exists():
                paths.extend(path for path in root.rglob("*") if path.is_file() and "__pycache__" not in path.parts)
        snapshot = {}
        for path in paths:
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue  # an editor may replace a file while we take the snapshot
            snapshot[str(path)] = (stat.st_mtime_ns, stat.st_size)
        return snapshot

    def start_app(restarted=False):
        command = [sys.executable, app_script, *app_args]
        if restarted and "--no-browser" not in command:
            command.append("--no-browser")
        return subprocess.Popen(command, cwd=HERE)

    snapshot = source_snapshot()
    process = start_app()
    say("Watching local Python, web, and knowledge files. Changes restart the app automatically.")
    try:
        while True:
            code = process.poll()
            if code is not None:
                return code
            time.sleep(0.5)
            current = source_snapshot()
            if current != snapshot:
                say("Local code changed; restarting True IGL...")
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                snapshot = source_snapshot()
                process = start_app(restarted=True)
    except KeyboardInterrupt:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        return 0


# ---------- install / uninstall ----------

def _strip_block(text):
    if BEGIN not in text:
        return text
    head, _, rest = text.partition(BEGIN)
    _, _, tail = rest.partition(END)
    return head.rstrip("\n") + ("\n" if head.strip() else "") + tail.lstrip("\n")


def posix_rc_files(home):
    """zsh is the macOS default; also cover bash if the user has its rc files."""
    files = [os.path.join(home, ".zshrc")]
    files += [os.path.join(home, f) for f in (".bashrc", ".bash_profile") if os.path.exists(os.path.join(home, f))]
    return files


def install_posix(home=None):
    home = home or os.path.expanduser("~")
    block = f'{BEGIN}\nready() {{ python3 {shlex.quote(SCRIPT)} "$@"; }}\n{END}\n'
    for rc in posix_rc_files(home):
        text = open(rc, encoding="utf-8").read() if os.path.exists(rc) else ""
        text = _strip_block(text)
        with open(rc, "w", encoding="utf-8") as f:
            f.write(text + ("\n" if text and not text.endswith("\n") else "") + block)
        say(f"  added `ready` to {rc}")


def uninstall_posix(home=None):
    home = home or os.path.expanduser("~")
    for rc in posix_rc_files(home):
        if os.path.exists(rc):
            text = open(rc, encoding="utf-8").read()
            if BEGIN in text:
                with open(rc, "w", encoding="utf-8") as f:
                    f.write(_strip_block(text))
                say(f"  removed `ready` from {rc}")


def _win_user_path(update=None):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            value, kind = "", winreg.REG_EXPAND_SZ
        if update is None:
            return value
        winreg.SetValueEx(key, "Path", 0, kind, update(value))
    import ctypes  # tell Explorer/new terminals that PATH changed
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 2, 5000, None)


def install_windows():
    os.makedirs(WIN_DIR, exist_ok=True)
    with open(os.path.join(WIN_DIR, "ready.cmd"), "w", encoding="utf-8") as f:
        f.write(f'@echo off\n"{sys.executable}" "{SCRIPT}" %*\n')
    parts = lambda v: [p for p in v.split(";") if p]
    if WIN_DIR.lower() not in (p.lower() for p in parts(_win_user_path())):
        _win_user_path(lambda v: ";".join(parts(v) + [WIN_DIR]))
        say(f"  added {WIN_DIR} to your user PATH")
    say(f"  created {os.path.join(WIN_DIR, 'ready.cmd')}")


def uninstall_windows():
    shutil.rmtree(WIN_DIR, ignore_errors=True)
    _win_user_path(lambda v: ";".join(p for p in v.split(";") if p and p.lower() != WIN_DIR.lower()))
    say(f"  removed {WIN_DIR} and its PATH entry")


def main(argv):
    cmd, rest = (argv[0].lower(), argv[1:]) if argv else ("", [])
    if cmd == "up":
        return up(rest)
    if cmd == "install":
        say("Installing the `ready` command...")
        install_windows() if os.name == "nt" else install_posix()
        say("✅ Done. Open a NEW terminal and type: ready up")
        return
    if cmd == "uninstall":
        uninstall_windows() if os.name == "nt" else uninstall_posix()
        say("👋 `ready` removed.")
        return
    if cmd == "down":
        return say("🙅 There is no ready down. Only ready up. (Ctrl+C stops the app.)")
    say(random.choice(NOT_READY))
    say("Usage:\n" + __doc__.split("Then, from anywhere:\n", 1)[1].rstrip())


if __name__ == "__main__":
    main(sys.argv[1:])
