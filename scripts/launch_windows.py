"""Bootstrap the local Windows environment and open AutoApply safely."""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP_PIP = '26.3'
sys.path.insert(0, str(ROOT))


def initialize(root=ROOT, install=True):
    python = root / '.venv' / 'Scripts' / 'python.exe'
    if not python.exists():
        if not install:
            raise RuntimeError('Virtual environment missing')
        venv.EnvBuilder(with_pip=True).create(root / '.venv')
    fingerprint = hashlib.sha256((root / 'pyproject.toml').read_bytes() + BOOTSTRAP_PIP.encode()).hexdigest()
    stamp = root / '.venv' / '.autoapply-dependencies'
    if install and (not stamp.exists() or stamp.read_text().strip() != fingerprint):
        subprocess.run([str(python), '-m', 'pip', 'install', '--upgrade', '--only-binary=:all:', 'pip==' + BOOTSTRAP_PIP], check=True)
        subprocess.run([str(python), '-m', 'pip', 'install', '-e', str(root)], check=True)
        subprocess.run([str(python), '-m', 'playwright', 'install', 'chromium'], check=True)
        stamp.write_text(fingerprint)
    return python


def existing_dashboard(url):
    """Reuse only a server authenticated by this profile's local token."""
    import requests

    from config.settings import get_data_dir

    token = get_data_dir() / '.api_token'
    if not token.is_file():
        return False
    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.get(url + '/api/config', headers={
                'Authorization': 'Bearer ' + token.read_text().strip(),
            }, timeout=2, allow_redirects=False)
            return response.status_code == 200
    except requests.RequestException:
        return False


def main():
    from core.standalone import isolate
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Check the existing runtime without installs or launch')
    parser.add_argument('--no-browser', action='store_true', help='Start without opening a browser')
    parser.add_argument('--gui', action='store_true', help='Open the native desktop window instead of the browser')
    parser.add_argument('--profile', help='Use an isolated named candidate data profile')
    args = parser.parse_args()
    if args.profile:
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", args.profile):
            parser.error("Profile names must use letters, numbers, underscore or hyphen")
        os.environ['AUTOAPPLY_DATA_DIR'] = str(Path.home() / '.autoapply' / 'profiles' / args.profile)

    if sys.version_info < (3, 11):
        raise SystemExit('Install Python 3.11 or newer, then retry Start-AutoApply.cmd.')
    python = initialize(install=not args.check)
    if args.check:
        subprocess.run([str(python), '-c', 'import flask, flask_socketio, playwright, pydantic, webview; print("AUTOAPPLY_LAUNCHER_OK")'], check=True)
        return
    if Path(sys.executable).resolve() != python.resolve():
        raise SystemExit(subprocess.call([str(python), str(Path(__file__)), *sys.argv[1:]], cwd=ROOT))
    isolate()
    url = 'http://127.0.0.1:' + os.environ.get('AUTOAPPLY_PORT', '5000')
    if existing_dashboard(url):
        if not args.no_browser:
            import webbrowser

            webbrowser.open(url + '/operations')
        return
    try:
        subprocess.run([str(python), '-c', "from core.ollama import health; h=health(); print('Local AI: '+(', '.join(h['models']) if h['available'] else 'offline; verified rule-based fallback available'))"], cwd=ROOT, timeout=12, check=False)
    except subprocess.TimeoutExpired:
        print("Local AI check timed out; verified rule-based fallback available")
    command = [str(python), str(ROOT / 'run.py')]
    if args.gui:
        command.append('--gui')
    if args.no_browser:
        command.append('--no-browser')
    if os.name == 'nt' and not args.gui:
        from config.settings import get_data_dir
        from shell.main import _wait_for_health

        directory = get_data_dir()
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / 'launcher.log').open('ab') as log:
            subprocess.Popen(
                command + ([] if args.no_browser else ['--no-browser']), cwd=ROOT,
                stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
        port = int(os.environ.get('AUTOAPPLY_PORT', '5000'))
        if not _wait_for_health('127.0.0.1', port):
            raise SystemExit('AutoApply startup did not complete. See the profile launcher.log.')
        if not args.no_browser:
            import webbrowser

            webbrowser.open(url + '/operations')
        return
    raise SystemExit(subprocess.call(command, cwd=ROOT))


if __name__ == '__main__':
    main()
