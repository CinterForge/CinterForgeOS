"""CinterForgeTerminal server: hosted by the existing PythonHost JSONL supervisor.

Only serves a pinned, staged application on 127.0.0.1. Terminal capabilities
are explicitly opted in by the native shell and never exposed over the LAN.
All user-writable terminal state lives under sibling Builds, not in source.
"""
from __future__ import annotations

import base64
import hashlib
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from urllib.parse import unquote, urlsplit
import importlib.util
import ipaddress
import mimetypes
import os
import shlex
from pathlib import Path
import platform
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid

if os.name != 'nt':
    import fcntl
    import pty
    import select
    import struct
    import termios

MAX_BODY = 65536
MAX_SESSIONS = 6
MAX_OUTPUT = 1024 * 1024
ASSETS = Path(__file__).resolve().parent
# The staged Code-OSS page runs in a same-origin iframe. Capture bootstrap
# failures before its modules load; report to its owning Terminal WebView.
# This is injected into the HTTP response, never into the published Code tree.
CODEOSS_OBSERVER = r"""<script nonce="cinterforge">
(() => {
  const report = (status, message='') => {
    try {
      if (window.parent !== window) window.parent.postMessage({
        type:'cinterforge-codeoss-health', status, message:String(message).slice(0,450)
      }, window.location.origin);
    } catch (_) { /* no parent on a standalone Code-OSS page */ }
  };
  let ready=false, lastError='';
  const check = () => {
    if (ready) return;
    const workbench=document.querySelector('.monaco-workbench');
    if (workbench && workbench.querySelector('.part, .monaco-grid-view')) {
      ready=true;report('ready');
    }
  };
  window.addEventListener('error', event => {
    const resource=event.target!==window && (event.target?.src || event.target?.href);
    lastError=resource ? 'Resource failed: '+new URL(resource, location.href).pathname
      : (event.message || 'Workbench script error');
    report('error', lastError);
  }, true);
  window.addEventListener('unhandledrejection', event => {
    lastError=String(event.reason?.message || event.reason || 'Unhandled workbench rejection');
    report('error', lastError);
  });
  const observer=new MutationObserver(check);
  const started=() => {
    observer.observe(document.body || document.documentElement, {subtree:true,childList:true});
    check();
    setTimeout(() => {
      if (!ready) report('timeout',lastError || 'Workbench DOM did not initialize');
      observer.disconnect();
    },12000);
  };
  if (document.readyState==='loading') document.addEventListener('DOMContentLoaded',started,{once:true});
  else started();
})();
</script>
""".encode('utf-8')
STATIC_FILES = {
    '/': ('index.html', 'text/html; charset=utf-8'),
    '/index.html': ('index.html', 'text/html; charset=utf-8'),
    '/terminal.js': ('terminal.js', 'text/javascript; charset=utf-8'),
    '/terminal.css': ('terminal.css', 'text/css; charset=utf-8'),
    '/profiles.json': ('profiles.json', 'application/json; charset=utf-8'),
    '/vendor/xterm.js': ('vendor/xterm.js', 'text/javascript; charset=utf-8'),
    '/vendor/xterm.css': ('vendor/xterm.css', 'text/css; charset=utf-8'),
    '/vendor/addon-fit.js': ('vendor/addon-fit.js', 'text/javascript; charset=utf-8'),
}


def _lagomorph_media_url(builds: Path) -> dict:
    """Select an explicitly configured public HTTPS CD image for Infinite Mac.

    Infinite Mac cannot fetch an HTTP loopback image: its CD-ROM worker only
    accepts approved HTTPS origins or HTTPS/CORS-enabled sources. The private
    local ISO remains staged in Builds, but is never uploaded automatically.
    """
    config = builds / 'CinterForgeTerminal/Input/Lagomorph/CDROM_URL.txt'
    value = os.environ.get('CINTER_LAGOMORPH_CDROM_URL', '').strip()
    if not value and config.is_file():
        if config.is_symlink() or config.stat().st_size > 2048:
            raise ValueError('Unsafe Lagomorph CD-ROM URL configuration')
        value = config.read_text(encoding='utf-8').strip()
    if not value:
        # Published, range/CORS-verified production disk. This object is independent
        # of the four release ZIPs, and must also work from the packaged app's
        # resource-only Builds directory (which has no local publish receipt).
        release = ASSETS.parents[1].name
        if not __import__('re').fullmatch(r'20[0-9]{2}\.[0-9]{2}\.[0-9]{2}', release):
            release = '2026.11.23'
        value = ('https://cinterforge.ucreg.io/CinterForgeTerminal/Distribution/'
                 + release + '/Lagomorph-Quadra650.iso')
    parsed = urlsplit(value)
    host = (parsed.hostname or '').lower()
    if (parsed.scheme != 'https' or not host or parsed.username or parsed.password or
            parsed.fragment or any(ch.isspace() for ch in value) or
            host in ('localhost', 'localhost.localdomain') or
            host.endswith(('.localhost', '.local', '.internal')) or not parsed.path.lower().endswith(('.iso', '.img', '.toast', '.bin'))):
        raise ValueError('Lagomorph CD-ROM URL must be a public HTTPS disk-image URL')
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if not ip.is_global:
            raise ValueError('Lagomorph CD-ROM URL cannot use a private or loopback address')
    return {'configured': True, 'url': value}


def _if_catalog() -> dict:
    data = json.loads((ASSETS / 'if_titles.json').read_text(encoding='utf-8'))
    if data.get('schema') != 'cinterforge.terminal.external-if-titles.v1' or len(data.get('titles', [])) != 16:
        raise RuntimeError('Incomplete Terminal IF title manifest')
    return {Path(item['file']).stem:item for item in data['titles']}


def _if_story(server, name: str) -> bytes:
    item = _if_catalog().get(name)
    if not item or not server.bedrock or not server.bedrock.steamapps:
        raise FileNotFoundError('IF game or Steam library unavailable: '+name)
    root = server.bedrock.steamapps / 'common/CinterForge/InteractiveFiction/Titles' / name
    path = root / item['file']
    if root.is_symlink() or path.is_symlink() or not path.is_file() or path.stat().st_size > 32*1024*1024:
        raise FileNotFoundError('Install the game first: '+name+' install')
    story = path.read_bytes()
    if path.suffix != '.zblorb':
        if story[:1] not in (b'\x03', b'\x05', b'\x08'):
            raise ValueError('Invalid installed Z-code story')
        return story
    # Blorb FORM/IFRS: extract only an embedded ZCOD chunk for the JS VM.
    if len(story) < 12 or story[:4] != b'FORM' or story[8:12] != b'IFRS':
        raise ValueError('Invalid ZBlorb container')
    offset = 12
    while offset + 8 <= len(story):
        kind = story[offset:offset+4]
        length = int.from_bytes(story[offset+4:offset+8], 'big')
        end = offset + 8 + length
        if end > len(story):
            raise ValueError('Malformed ZBlorb chunk length')
        if kind == b'ZCOD':
            content = story[offset+8:end]
            if content[:1] not in (b'\x03',b'\x05',b'\x08'):
                raise ValueError('Unsupported ZBlorb executable')
            return content
        offset = end + (length & 1)
    raise ValueError('ZBlorb has no ZCOD executable')




def _if_save_path(server, name: str) -> Path:
    if name not in _if_catalog():
        raise ValueError('Unknown IF title')
    steam = getattr(getattr(server, 'bedrock', None), 'steamapps', None)
    if not steam:
        raise RuntimeError('IF saves require a resolved host Steam library')
    root = steam / 'common/CinterForge/InteractiveFiction/Saves' / name
    if root.is_symlink() or root.parent.is_symlink():
        raise ValueError('Unsafe IF save location')
    return root / 'autosave.conv.json'


def _if_load_save(server, name: str) -> dict:
    story_hash = hashlib.sha256(_if_story(server, name)).hexdigest()
    path = _if_save_path(server, name)
    if path.is_symlink():
        raise ValueError('Unsafe IF autosave link')
    if not path.is_file():
        return {'found': False, 'story_sha256': story_hash}
    if path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError('IF autosave exceeds size limit')
    saved = json.loads(path.read_text(encoding='utf-8'))
    if (saved.get('schema') != 'cinterforge.conv.if.v1' or
            saved.get('story') != name or saved.get('story_sha256') != story_hash or
            not isinstance(saved.get('vm_state'), dict)):
        raise ValueError('Autosave is incompatible with the installed story')
    return {'found': True, 'story_sha256': story_hash, 'save': saved}


def _if_store_save(server, name: str, saved: dict) -> None:
    path = _if_save_path(server, name)
    story_hash = hashlib.sha256(_if_story(server, name)).hexdigest()
    if (saved.get('schema') != 'cinterforge.conv.if.v1' or
            saved.get('card_type') != 'CONV' or saved.get('story') != name or
            saved.get('story_sha256') != story_hash or
            not isinstance(saved.get('vm_state'), dict) or
            saved['vm_state'].get('schema') != 'cinterforge.if.quetzal.v1'):
        raise ValueError('Invalid CONV IF autosave or story fingerprint')
    raw = json.dumps(saved, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError('IF autosave exceeds size limit')
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError('Unsafe IF autosave target')
    # One previous save survives a torn write or a newer incompatible save.
    candidate = path.with_name('autosave-' + uuid.uuid4().hex + '.tmp')
    with candidate.open('xb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        if path.exists():
            shutil.copyfile(path, path.with_name('autosave.previous.conv.json'))
        os.replace(candidate, path)
    finally:
        candidate.unlink(missing_ok=True)


def target_platform() -> str:
    return {'Darwin': 'mac', 'Linux': 'linux', 'Windows': 'win'}[platform.system()]


def _bounded_size(cols: int, rows: int) -> tuple[int, int]:
    return max(20, min(int(cols), 300)), max(5, min(int(rows), 120))


def _shell_command(system: str, scripts: Path, builds: Path | None = None) -> list[str]:
    """Use the actual native Bash; Windows Bash must be staged MSYS2 UCRT64."""
    if system == 'win':
        if builds is None:
            raise RuntimeError('Windows native Bash requires the staged Builds root')
        root = builds / 'CinterForgeTerminal/Runtime/MSYS2'
        if not root.is_dir():
            root = builds / 'CinterForgeTerminal/Toolchains/Windows/MSYS2'  # developer Setup only
        bash = root / 'usr/bin/bash.exe'
        if not bash.is_file():
            raise RuntimeError(f'Pinned MSYS2 UCRT64 Bash not staged: {bash}')
        cygpath = root / 'usr/bin/cygpath.exe'
        if not cygpath.is_file():
            raise RuntimeError(f'MSYS2 Windows path translator missing: {cygpath}')
        translate = subprocess.run([str(cygpath), '-u', str(scripts / 'terminal-init.sh')],
                                   capture_output=True, text=True, timeout=15, check=False)
        if translate.returncode or not translate.stdout.strip():
            raise RuntimeError('MSYS2 cannot translate the Terminal initialization script path')
        return [str(bash), '--noprofile', '--rcfile', translate.stdout.strip(), '-i']
    bash = Path('/bin/bash')
    if bash.is_file():
        return [str(bash), '--noprofile', '--rcfile', str(scripts / 'terminal-init.sh'), '-i']
    raise RuntimeError(f'Native Bash required on {system}; refusing unverified shell fallback')


def _install_shell_commands(root: Path, system: str, env: dict[str, str]) -> Path:
    """Author command bindings and native directory listing under Builds."""
    directory = root / 'scripts'
    directory.mkdir(parents=True, exist_ok=True)
    cli = ASSETS / 'command_cli.py'
    if not cli.is_file():
        raise RuntimeError(f'Missing staged CinterForgeTerminal command helper: {cli}')
    python = str(Path(sys.executable).resolve())
    functions = '\n'.join(
        f'{name}() {{ {shlex.quote(python)} {shlex.quote(str(cli))} {name} "$@"; }}'
        for name in ('help', 'debugger', 'bedrock', 'lagomorph'))
    # These exact source filenames are the shell commands. Load the bundled
    # Terminal manifest; no sibling WebApp source or story package is required.
    catalog = json.loads((ASSETS / 'if_titles.json').read_text(encoding='utf-8'))
    if len(catalog.get('titles', [])) != 16:
        raise RuntimeError('Incomplete staged external IF catalog')
    story_names = []
    for entry in catalog['titles']:
        stem = Path(entry['file']).stem
        if not __import__('re').fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_-]*', stem):
            raise RuntimeError('Unsafe IF command name: ' + stem)
        story_names.append(stem)
    if len(set(story_names)) != 16:
        raise RuntimeError('Duplicate IF commands')
    functions += '\n' + '\n'.join(
        f'function {name} {{ {shlex.quote(python)} {shlex.quote(str(cli))} {name} "$@"; }}'
        for name in ['games'] + story_names)
    # only the explicitly requested `install devtools` native-app command.
    functions += ('\ninstall() { if [ "$1" = devtools ]; then '
                  + shlex.quote(python) + ' ' + shlex.quote(str(cli))
                  + ' install "$@"; else command install "$@"; fi; }')
    preamble = ("# macOS/Linux native Bash or Windows MSYS2 UCRT64 Bash\n"
                "if [ \"${MSYSTEM:-}\" = UCRT64 ] && [ -r /etc/profile ]; then . /etc/profile; fi\n"
                "cinter_log=\"${CINTER_TERMINAL_DIRECTORY_LOG:-}\"\n"
                "if [ -n \"$cinter_log\" ] && command -v cygpath >/dev/null 2>&1; then "
                "cinter_log=\"$(cygpath -u \"$cinter_log\")\"; fi\n"
                "{ printf \"[CinterForgeTerminal %s] DIRECTORY_BEGIN\\n\" \"${CINTER_TARGET_PLATFORM:-unknown}\"; "
                "pwd; ls -la; "
                "printf \"[CinterForgeTerminal %s] DIRECTORY_END\\n\" \"${CINTER_TARGET_PLATFORM:-unknown}\"; } "
                "| if [ -n \"$cinter_log\" ]; then tee -a \"$cinter_log\"; else cat; fi\n")
    (directory / 'terminal-init.sh').write_text(preamble + functions + '\n', encoding='utf-8')
    return directory


def _session_environment(builds: Path, system: str) -> dict[str, str]:
    """Confine shell-generated caches, history, temp and profile data to Builds."""
    root = builds / 'Run' / 'CinterForgeTerminal' / system
    paths = {name: root / name for name in ('home', 'tmp', 'cache', 'config', 'data')}
    for path in paths.values():
        path.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    if system == 'win':
        user_home = env.get('USERPROFILE','')
    else:
        try:
            import pwd
            user_home = pwd.getpwuid(os.getuid()).pw_dir
        except (ImportError, KeyError, OSError):
            user_home = str(Path.home())
    env['CINTER_USER_HOME'] = str(user_home)
    # The interactive shell HOME is intentionally relocated to managed Builds.
    # Preserve the *real* Steam root before rewriting HOME, otherwise an
    # optional public DevTools install would target the session sandbox.
    # An installed application may be on any Steam library drive. Its real
    # installation path takes precedence over the inherited/default library,
    # and must be passed into the PTY before its HOME is moved into Builds.
    installed_steam = None
    for parent in (builds.resolve(), *builds.resolve().parents):
        if (parent.name.lower() == 'steamapps' and
                builds.resolve().relative_to(parent).parts[:3] == ('common', 'CinterForge', 'Applications')):
            installed_steam = parent
            break
    if installed_steam is not None:
        env['CINTER_STEAMAPPS'] = str(installed_steam)
    elif not env.get('CINTER_STEAMAPPS'):
        if platform.system() in ('Darwin', 'Linux'):
            try:
                import pwd
                login_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
            except (ImportError, KeyError, OSError):
                login_home = Path.home()
            steam = (login_home / 'Library/Application Support/Steam/steamapps'
                     if platform.system() == 'Darwin'
                     else login_home / '.local/share/Steam/steamapps')
        else:
            steam = Path(env.get('PROGRAMFILES(X86)', 'C:/Program Files (x86)')) / 'Steam/steamapps'
        env['CINTER_STEAMAPPS'] = str(steam)
    # In the installed Host tree this directory is named <release>.
    # The checkout path uses the same canonical pinned release as the builder.
    release = ASSETS.parents[1].name
    if not (release[:4].isdigit() and release.count('.') == 2):
        from host import HOST_RELEASE
        release = HOST_RELEASE
    env['CINTER_TERMINAL_RELEASE'] = release
    env.update({'HOME': str(paths['home']), 'TMPDIR': str(paths['tmp']),
                'TMP': str(paths['tmp']), 'TEMP': str(paths['tmp']),
                'XDG_CACHE_HOME': str(paths['cache']), 'XDG_CONFIG_HOME': str(paths['config']),
                'XDG_DATA_HOME': str(paths['data']), 'HISTFILE': str(paths['home'] / 'history'),
                'TERM': 'xterm-256color', 'COLORTERM': 'truecolor', 'PYTHONDONTWRITEBYTECODE': '1'})
    logs = builds / 'Logs/CinterForgeTerminal'
    logs.mkdir(parents=True, exist_ok=True)
    env['CINTER_TERMINAL_DIRECTORY_LOG'] = str(logs / ('native-terminal-' + system + '.log'))
    if system == 'win':
        env.update({'USERPROFILE': str(paths['home']), 'APPDATA': str(paths['data']),
                    'LOCALAPPDATA': str(paths['data'])})
    return env


class TerminalSession:
    def __init__(self, builds: Path, system: str, cols: int, rows: int, *, url: str, token: str):
        self.id = uuid.uuid4().hex
        self.system = system
        self.cols, self.rows = _bounded_size(cols, rows)
        self.lock = threading.Condition()
        self.output = deque()
        self.output_size = 0
        self.closed = False
        env = _session_environment(builds, system)
        env['CINTER_TERMINAL_URL'] = url
        env['CINTER_TERMINAL_TOKEN'] = token
        self.root = builds / 'Run' / 'CinterForgeTerminal' / system
        env['CINTER_TARGET_PLATFORM'] = system
        if system == 'win':
            msys = builds / 'CinterForgeTerminal/Runtime/MSYS2'
            if not msys.is_dir():
                msys = builds / 'CinterForgeTerminal/Toolchains/Windows/MSYS2'
            env['MSYSTEM'] = 'UCRT64'
            env['CHERE_INVOKING'] = '1'
            env['PATH'] = os.pathsep.join([str(msys / 'ucrt64/bin'),
                                            str(msys / 'usr/bin'), env.get('PATH', '')])
        scripts = _install_shell_commands(self.root, system, env)
        self.shell = _shell_command(system, scripts, builds)
        if system == 'win':
            # pywinpty uses the native Windows pseudoterminal API. Do not fake
            # an interactive terminal by piping cmd.exe stdout/stdin.
            try:
                from winpty import PtyProcess
            except ImportError as exc:
                raise RuntimeError('Windows CinterForgeTerminal requires the pinned pywinpty wheel in the Host environment') from exc
            self.process = PtyProcess.spawn(self.shell, cwd=str(self.root), env=env,
                                            dimensions=(self.rows, self.cols))
            self.fd = None
        else:
            self.fd, slave = pty.openpty()
            self._winsize(self.cols, self.rows)
            try:
                self.process = subprocess.Popen(self.shell, cwd=self.root, env=env,
                                                stdin=slave, stdout=slave, stderr=slave,
                                                start_new_session=True, close_fds=True)
            finally:
                os.close(slave)
        self.reader = threading.Thread(target=self._read_output, name='cinter-pty-' + self.id[:8], daemon=True)
        self.reader.start()

    def _winsize(self, cols: int, rows: int) -> None:
        if self.fd is not None:
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack('HHHH', rows, cols, 0, 0))

    def _read_output(self) -> None:
        while not self.closed:
            try:
                if self.system == 'win':
                    data = self.process.read(4096)
                    if isinstance(data, str):
                        data = data.encode('utf-8', errors='replace')
                else:
                    ready, _, _ = select.select([self.fd], [], [], 0.25)
                    if not ready:
                        if self.process.poll() is not None:
                            break
                        continue
                    data = os.read(self.fd, 4096)
                if not data:
                    break
            except (OSError, EOFError):
                break
            with self.lock:
                self.output.append(data)
                self.output_size += len(data)
                # Bound memory on a stalled browser, never allow unbounded output.
                while self.output_size > MAX_OUTPUT and self.output:
                    self.output_size -= len(self.output.popleft())
                self.lock.notify_all()
        with self.lock:
            self.closed = True
            self.lock.notify_all()

    def poll(self, wait_ms: int) -> tuple[bytes, bool]:
        with self.lock:
            if not self.output and not self.closed:
                self.lock.wait(timeout=max(0, min(int(wait_ms), 750)) / 1000)
            data = b''.join(self.output)
            self.output.clear()
            self.output_size = 0
            return data, self.closed

    def write(self, value: str) -> None:
        if self.closed:
            raise RuntimeError('Terminal has closed')
        if not isinstance(value, str) or len(value) > 8192:
            raise ValueError('Invalid terminal input')
        if self.system == 'win':
            self.process.write(value)
        else:
            os.write(self.fd, value.encode('utf-8'))

    def resize(self, cols: int, rows: int) -> None:
        self.cols, self.rows = _bounded_size(cols, rows)
        if self.system == 'win':
            self.process.setwinsize(self.rows, self.cols)
        else:
            self._winsize(self.cols, self.rows)
            try:
                os.killpg(self.process.pid, signal.SIGWINCH)
            except ProcessLookupError:
                pass

    def close(self) -> None:
        if self.closed and self.system == 'win':
            return
        self.closed = True
        if self.system == 'win':
            try:
                self.process.terminate(force=True)
            except (OSError, AttributeError):
                pass
        else:
            if self.process.poll() is None:
                try:
                    os.killpg(self.process.pid, signal.SIGHUP)
                    self.process.wait(timeout=1.0)
                except (OSError, subprocess.TimeoutExpired):
                    try:
                        os.killpg(self.process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            os.close(self.fd)
        with self.lock:
            self.lock.notify_all()


def _load_bedrock_manager():
    spec = importlib.util.spec_from_file_location('cinterterminal_bedrock', ASSETS / 'bedrock.py')
    if spec is None or spec.loader is None:
        raise RuntimeError('Bedrock service not included in staged CinterForgeTerminal')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.BedrockManager


def _terminal_mutable_root(builds: Path) -> Path:
    """Keep writable shell state outside the signed macOS application bundle."""
    physical = builds.resolve()
    # The packaged Mac executable reads its frozen Builds closure inside
    # Contents/Resources, but runtime files must never modify that seal.
    if any(part.endswith('.app') for part in physical.parts):
        for parent in (physical, *physical.parents):
            if parent.name.lower() == 'steamapps':
                candidate = parent / 'common/CinterForge/Applications/TerminalState'
                candidate.mkdir(parents=True,exist_ok=True)
                return candidate
        for parent in physical.parents:
            if parent.name == 'Builds':
                return parent  # Developer-built .app under sibling Builds.
        configured = os.environ.get('CINTER_STEAMAPPS')
        if configured and Path(configured).name.lower() == 'steamapps' and Path(configured).is_dir():
            candidate = Path(configured).resolve() / 'common/CinterForge/Applications/TerminalState'
            candidate.mkdir(parents=True,exist_ok=True)
            return candidate
        raise RuntimeError('Installed Terminal requires its actual host Steam library for writable runtime state')
    return physical


class CinterShellServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, builds: Path):
        self.builds = builds
        self.mutable_builds = _terminal_mutable_root(builds)
        self.system = target_platform()
        self.token = secrets.token_urlsafe(36)
        self.sessions: dict[str, TerminalSession] = {}
        self.sessions_lock = threading.Lock()
        self.debug_requests = 0
        self.lagomorph_requests = 0
        self.if_action = None
        self.if_active = None
        self.debug_lock = threading.Lock()
        self.eula_lock = threading.Lock()
        self.eula_requested = False
        # Bedrock is optional. A missing user Steam library must never prevent
        # the WebView, real PTY, Code, debugger or Help from starting.
        self.bedrock = None
        self.bedrock_error = ''
        try:
            self.bedrock = _load_bedrock_manager()(builds, self.system, user_install=True)
        except RuntimeError as exc:
            self.bedrock_error = str(exc)
            print('[CinterForgeTerminal] Bedrock unavailable: ' + self.bedrock_error,
                  file=sys.stderr, flush=True)
        super().__init__(('127.0.0.1', 0), Handler)
        self.origin = f'http://127.0.0.1:{self.server_port}'

    def stop(self) -> None:
        for item in list(self.sessions.values()):
            item.close()
        self.sessions.clear()
        if self.bedrock is not None:
            self.bedrock.stop()
        self.shutdown()
        self.server_close()


class Handler(BaseHTTPRequestHandler):
    server: CinterShellServer

    def _local(self) -> bool:
        # DNS rebinding protection even though the listener is loopback-only.
        return self.headers.get('Host') == f'127.0.0.1:{self.server.server_port}'

    def _authorized(self) -> bool:
        # WebKit may classify an in-app loopback request as `same-site` rather
        # than `same-origin`. Classification alone is not an auth decision:
        # require the unguessable session token, exact Host, and exact Origin
        # whenever the browser supplies one; reject genuinely cross-site calls.
        origin = self.headers.get('Origin')
        host_ok = self._local()
        token_ok = secrets.compare_digest(self.headers.get('X-CPH-Token', ''), self.server.token)
        origin_ok = origin is None or origin == self.server.origin
        site = self.headers.get('Sec-Fetch-Site', 'same-origin')
        allowed = host_ok and token_ok and origin_ok and site != 'cross-site'
        if not allowed:
            # No token, URL, or session identifier in logs. Keep a precise
            # rejection reason for diagnosing native WebView initialization.
            sys.stderr.write('[CinterForgeTerminal] rejected local API request: '
                             f'host={host_ok} token={token_ok} origin={origin_ok} '
                             f'fetch_site={site!r}\n')
        return allowed

    def _send(self, code: int, body: bytes, ctype='application/json; charset=utf-8', *, same_origin_frame: bool = False) -> None:
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'SAMEORIGIN' if same_origin_frame else 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-src 'self' https://infinitemac.org; object-src 'none'; base-uri 'none'; frame-ancestors " + ("'self'" if same_origin_frame else "'none'"))
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _serve_artifact(self, raw_path: str, *, head: bool = False) -> bool:
        """Serve only the built Code Web tree or one private Lagomorph CD image.

        The Code source tree, Node toolchain, other Builds artifacts and game
        source files are never visible over HTTP. The CD supports byte ranges
        and allows only Infinite Mac to request the mounted content image.
        """
        path = unquote(raw_path)
        is_code = path.startswith('/codeoss/')
        is_lag = path == '/lagomorph/Lagomorph-Quadra650.iso'
        if not (is_code or is_lag):
            return False
        if is_code:
            rel = path[len('/codeoss/'):]
            if not rel or '\\' in rel or '..' in Path(rel).parts or Path(rel).is_absolute():
                self._json(400, {'error': 'unsafe Code path'})
                return True
            # Production has a single CodeOSS folder directly under the app's
            # Builds payload. The producer's shared Builds input stays in its
            # established location for local Setup and development.
            packaged = self.server.builds / 'CodeOSS'
            root = packaged if packaged.is_dir() else self.server.builds / 'InteractiveFiction/CodeOSS/Web'
            file = root / rel
        else:
            root = self.server.builds / 'Applications/CinterForgeCode/Emulators/Quadra650/Lagomorph'
            file = root / 'Lagomorph-Quadra650.iso'
        # Check the source path before resolving it: symlinks are never
        # accepted as public workbench/image assets, even if they point into
        # an otherwise allowed Builds directory.
        source_root = root
        source_file = file
        if source_root.is_symlink() or any(
                current.is_symlink() for current in
                [source_file, *source_file.parents]
                if current == source_root or current.is_relative_to(source_root)):
            self._json(403, {'error': 'Symlinked product assets cannot be served'})
            return True
        root = source_root.resolve()
        file = source_file.resolve()
        if not file.is_relative_to(root) or not file.is_file():
            self._json(503 if not root.is_dir() else 404,
                       {'error': 'Staged Code or Lagomorph asset unavailable; run ./Cinter setup all'})
            return True
        # Instrument only the staged workbench HTML. A native WebKit failure
        # otherwise produces a white iframe with no diagnostic in Terminal.
        code_workbench = is_code and rel == 'out/vs/code/browser/workbench/workbench.html'
        workbench_body = None
        if code_workbench:
            source = file.read_bytes()
            # The upstream page uses a nonce-bearing script bootstrap. Place
            # the observer before that first script so module startup failures
            # reach Terminal, while retaining the original CSP and assets.
            import re
            marker = re.search(rb'<script\b', source, flags=re.IGNORECASE)
            if marker:
                workbench_body = source[:marker.start()] + CODEOSS_OBSERVER + source[marker.start():]
            # Other static fixtures and simple diagnostic HTML keep their
            # original bytes; producer.validate_codeoss_web checks real builds.
        total = len(workbench_body) if workbench_body is not None else file.stat().st_size
        start, end = 0, total - 1
        status = 200
        if is_lag and self.headers.get('Range'):
            value = self.headers['Range']
            if not value.startswith('bytes=') or ',' in value:
                self._json(416, {'error': 'unsupported byte range'})
                return True
            start_text, sep, end_text = value[6:].partition('-')
            try:
                if not sep:
                    raise ValueError()
                if not start_text:
                    suffix = int(end_text)
                    if suffix <= 0:
                        raise ValueError()
                    start = max(0, total - suffix)
                else:
                    start = int(start_text)
                    if end_text:
                        end = min(total - 1, int(end_text))
                if start < 0 or end < start or start >= total:
                    raise ValueError()
            except ValueError:
                self._json(416, {'error': 'invalid byte range'})
                return True
            status = 206
        ctype = mimetypes.guess_type(file.name)[0] or 'application/octet-stream'
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(end - start + 1))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'private, max-age=3600')
        if is_code:
            # VS Code's Web worker needs a broader CSP than the control shell.
            self.send_header('X-Frame-Options', 'SAMEORIGIN')
            self.send_header('Content-Security-Policy', "default-src 'self' data: blob:; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:; worker-src 'self' blob:; style-src 'self' 'unsafe-inline'; connect-src 'self' https:; img-src 'self' data: blob:; font-src 'self' data:; frame-src 'self' blob:; frame-ancestors 'self'")
        else:
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Access-Control-Allow-Origin', 'https://infinitemac.org')
            self.send_header('Vary', 'Origin')
            self.send_header('Access-Control-Allow-Private-Network', 'true')
            if status == 206:
                self.send_header('Content-Range', f'bytes {start}-{end}/{total}')
        self.end_headers()
        if not head:
            try:
                if workbench_body is not None:
                    self.wfile.write(workbench_body)
                else:
                    with file.open('rb') as stream:
                        stream.seek(start)
                        remaining = end - start + 1
                        while remaining:
                            block = stream.read(min(1024 * 1024, remaining))
                            if not block:
                                break
                            self.wfile.write(block)
                            remaining -= len(block)
            except (BrokenPipeError, ConnectionResetError):
                pass
        return True

    def do_HEAD(self) -> None:
        if not self._local():
            self._json(403, {'error': 'invalid host'})
            return
        if not self._serve_artifact(urlsplit(self.path).path, head=True):
            self._json(404, {'error': 'not found'})

    def do_OPTIONS(self) -> None:
        if not self._local() or urlsplit(self.path).path != '/lagomorph/Lagomorph-Quadra650.iso':
            self._json(403, {'error': 'invalid origin or path'})
            return
        if self.headers.get('Origin') != 'https://infinitemac.org':
            self._json(403, {'error': 'unapproved emulator origin'})
            return
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin', 'https://infinitemac.org')
        self.send_header('Access-Control-Allow-Methods', 'GET, HEAD, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Range, Content-Type')
        self.send_header('Access-Control-Allow-Private-Network', 'true')
        self.send_header('Content-Length', '0')
        self.end_headers()

    def _json(self, code: int, data: dict) -> None:
        self._send(code, json.dumps(data, separators=(',', ':')).encode('utf-8'))

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if not self._local():
            self._json(403, {'error': 'invalid host'})
            return
        if self._serve_artifact(path):
            return
        if path == '/healthz':
            self._json(200, {'ready': True})
            return
        if path == '/api/status':
            if not self._authorized():
                self._json(403, {'error': 'not authorized'})
                return
            self._json(200, {'platform': self.server.system, 'sessions': len(self.server.sessions),
                             'debug': True})
            return
        if path.startswith('/zmachine/'):
            # Exact scoped staged runtime, no arbitrary Builds path access.
            # Upstream TypeScript emits extensionless ESM imports (for example
            # ./core/ZMachine). Browsers request those paths verbatim; Python's
            # static server must resolve them to the compiled .js files.
            # Keep all resolution inside the staged dist tree, not the source repo.
            rel = unquote(path[len('/zmachine/'):])
            root = self.server.builds / 'CinterForgeTerminal/Dependencies/ZMachine/0.3.2/dist'
            member = Path(rel)
            if (not rel or '\\' in rel or member.is_absolute() or
                    any(part in ('', '.', '..') for part in rel.split('/'))):
                self._json(400, {'error': 'Invalid ZMachine module path'})
                return
            candidate = root / member
            options = (candidate,) if candidate.suffix else (candidate.with_suffix('.js'), candidate / 'index.js')
            file = next((p for p in options if p.is_file() and not p.is_symlink() and
                         all(not parent.is_symlink() for parent in p.parents if parent != root and root in parent.parents)), None)
            if file is None:
                self._json(404, {'error': 'ZMachine compiled module missing: ' + rel})
                return
            # Normalize upstream TypeScript's extensionless ESM specifiers in
            # the response itself. WebKit requires resolvable module URLs and
            # some deployed hosts do not route extensionless imports reliably.
            # This leaves the SHA-verified compiled artifact untouched.
            source = file.read_text(encoding='utf-8')
            def explicit_js(match):
                spec = match.group('spec')
                target = (file.parent / spec).resolve()
                if not target.is_relative_to(root.resolve()):
                    return match.group(0)
                if target.suffix == '' and target.with_suffix('.js').is_file():
                    return match.group(0).replace(spec, spec + '.js')
                if target.is_dir() and (target / 'index.js').is_file():
                    return match.group(0).replace(spec, spec.rstrip('/') + '/index.js')
                return match.group(0)
            source = re.sub(
                r'''(?P<head>\b(?:from\s*|import\s*|import\s*\(\s*)[\"'])(?P<spec>\.{1,2}/[^\"']+)(?P<tail>[\"'])''',
                explicit_js, source,
            )
            self._send(200, source.encode('utf-8'), 'text/javascript; charset=utf-8')
            return
        if path.startswith('/if/player/'):
            from html import escape
            name = path[len('/if/player/'):]
            if name not in _if_catalog():
                self._json(404, {'error':'Unknown IF title'})
                return
            # Child WebView owns its interpreter; unloading the frame stops it.
            markup = ('<!doctype html><html data-if-name="'+escape(name,quote=True)+'" '
                      'data-cph-token="'+self.server.token+'"><meta charset="utf-8">'
                      '<title>'+escape(name)+'</title><style>'
                      'body{margin:0;padding:1rem;background:#101a12;color:#b5f6a1;font:16px monospace}'
                      '#if-output{min-height:60vh;white-space:pre-wrap;overflow:auto}'
                      '#if-input{font:inherit;width:95%;background:#102d17;color:inherit}'
                      '</style><div id="if-status"></div><div id="if-output"></div>'
                      '<input id="if-input" aria-label="Story command" autofocus>'
                      '<button id="if-stop" type="button">Stop game</button>'
                      '<script src="/terminal.js" defer></script></html>')
            # Only the dedicated player document may be embedded by this same-origin Terminal.
            self._send(200, markup.encode(), 'text/html; charset=utf-8', same_origin_frame=True)
            return
        if path.startswith('/api/if/save/'):
            if not self._authorized():
                self._json(403, {'error':'not authorized'})
                return
            try:
                self._json(200, _if_load_save(self.server, unquote(path[len('/api/if/save/'):])))
            except (ValueError, FileNotFoundError, OSError, RuntimeError, json.JSONDecodeError) as exc:
                self._json(400, {'error':str(exc)})
            return
        if path.startswith('/api/if/story/'):
            if not self._authorized():
                self._json(403,{'error':'not authorized'})
                return
            try:
                self._send(200,_if_story(self.server,path[len('/api/if/story/'):]),
                           'application/octet-stream')
            except (ValueError,FileNotFoundError,OSError) as exc:
                self._json(404,{'error':str(exc)})
            return
        if path == '/api/if/next':
            if not self._authorized():
                self._json(403,{'error':'not authorized'})
                return
            with self.server.debug_lock:
                action = self.server.if_action
                self.server.if_action = None
            self._json(200,action or {})
            return
        if path == '/api/lagomorph/manual':
            if not self._authorized():
                self._json(403,{'error':'not authorized'})
                return
            root = self.server.builds / 'Applications/CinterForgeCode/Emulators/Quadra650/Lagomorph'
            manual = root / 'Lagomorph Manual.pdf'
            if (root.is_symlink() or manual.is_symlink() or not manual.is_file() or
                    manual.stat().st_size > 40*1024*1024 or manual.read_bytes()[:4] != b'%PDF'):
                self._json(503,{'error':'Missing staged original Lagomorph PDF manual'})
                return
            self._send(200,manual.read_bytes(),'application/pdf')
            return
        if path == '/api/lagomorph/media':
            if not self._authorized():
                self._json(403, {'error': 'not authorized'})
                return
            try:
                self._json(200, _lagomorph_media_url(self.server.builds))
            except (ValueError, OSError, UnicodeError) as error:
                self._json(400, {'error': str(error)})
            return
        if path == '/api/lagomorph/next':
            if not self._authorized():
                self._json(403, {'error': 'not authorized'})
                return
            with self.server.debug_lock:
                ready = self.server.lagomorph_requests > 0
                if ready:
                    self.server.lagomorph_requests -= 1
            self._json(200, {'open': ready, 'profile': 'quadra-650' if ready else None})
            return
        if path in ('/api/bedrock/log', '/api/bedrock/events', '/api/bedrock/status') and self.server.bedrock is None:
            if not self._authorized():
                self._json(403, {'error': 'not authorized'})
            else:
                self._json(503, {'error': 'Bedrock requires a host Steam library: '
                                 + self.server.bedrock_error})
            return
        if path == '/api/bedrock/log':
            if not self._authorized():
                self._json(403, {'error': 'not authorized'})
                return
            self._json(200, self.server.bedrock.log_tail())
            return
        if path == '/api/bedrock/events':
            if not self._authorized():
                self._json(403, {'error': 'not authorized'})
                return
            try:
                cursor = int(urlsplit(self.path).query.removeprefix('cursor=')) if urlsplit(self.path).query else 0
                self._json(200, self.server.bedrock.events_since(cursor))
            except (ValueError, OverflowError) as error:
                self._json(400, {'error': str(error)})
            return
        if path == '/api/bedrock/status':
            if not self._authorized():
                self._json(403, {'error': 'not authorized'})
                return
            status = self.server.bedrock.status()
            with self.server.eula_lock:
                status['eula_requested'] = self.server.eula_requested
            self._json(200, status)
            return
        info = STATIC_FILES.get(path)
        if not info:
            self._json(404, {'error': 'not found'})
            return
        name, ctype = info
        file = ASSETS / name
        if not file.is_file():
            self._json(503, {'error': f'Incomplete shell package: {name}'})
            return
        data = file.read_bytes()
        if name == 'index.html':
            data = data.replace(b'__CPH_TOKEN__', self.server.token.encode('ascii'))
        self._send(200, data, ctype)

    def do_POST(self) -> None:
        if not self._authorized():
            self._json(403, {'error': 'not authorized'})
            return
        try:
            n = int(self.headers.get('Content-Length', '0'))
            route = self.path.split('?', 1)[0]
            limit = 2 * 1024 * 1024 if route.startswith('/api/if/save/') else MAX_BODY
            if not (0 < n <= limit):
                raise ValueError('Invalid request length')
            body = json.loads(self.rfile.read(n))
            if not isinstance(body, dict):
                raise ValueError('Expected a JSON object')
            if route.startswith('/api/if/save/'):
                _if_store_save(self.server, unquote(route[len('/api/if/save/'):]), body)
                self._json(200, {'saved':True})
                return
            if route == '/api/bedrock/eula':
                with self.server.eula_lock:
                    self.server.eula_requested = True
                self._json(200, {'requested': True, 'message': 'Review EULA in the WebView'})
                return
            if route == '/api/bedrock/eula/ack':
                with self.server.eula_lock:
                    self.server.eula_requested = False
                self._json(200, {'ok': True})
                return
            if route.startswith('/api/bedrock/') and self.server.bedrock is None and route not in ('/api/bedrock/eula', '/api/bedrock/eula/ack'):
                raise RuntimeError('Bedrock requires a host Steam library: ' + self.server.bedrock_error)
            if route == '/api/bedrock/accept':
                # Only the trusted displayed WebView can accept the license.
                # Native terminal commands may request the dialog but cannot
                # silently record consent on the user's behalf.
                if self.headers.get('Origin') != self.server.origin:
                    self._json(403, {'error': 'EULA acceptance requires the application WebView'})
                    return
                with self.server.eula_lock:
                    if not self.server.eula_requested:
                        self._json(403, {'error': 'Display the Bedrock EULA before accepting'})
                        return
                self.server.bedrock.accept(body.get('accepted'))
                # Consent is the user's install action. Begin fetching the
                # official verified server now, not on startup and not after a
                # second manual command. A worker keeps the WebView responsive.
                with self.server.eula_lock:
                    self.server.eula_requested = False
                self._json(200, self.server.bedrock.begin_install())
                return
            if route == '/api/bedrock/install':
                # Optional retry for an already accepted EULA, never a second
                # way to bypass consent or a request for package.json.
                self._json(200, self.server.bedrock.begin_install())
                return
            if route in ('/api/bedrock/start', '/api/bedrock/stop'):
                operation = route.rsplit('/', 1)[1]
                self._json(200, getattr(self.server.bedrock, operation)())
                return
            if route == '/api/terminal/open':
                with self.server.sessions_lock:
                    if len(self.server.sessions) >= MAX_SESSIONS:
                        raise ValueError('Maximum terminal sessions reached')
                    session = TerminalSession(self.server.mutable_builds, self.server.system,
                                              body.get('cols', 80), body.get('rows', 24),
                                              url=self.server.origin, token=self.server.token)
                    self.server.sessions[session.id] = session
                self._json(200, {'id': session.id, 'shell': Path(session.shell[0]).name,
                                 'platform': self.server.system})
                return
            if route in ('/api/if/start','/api/if/stop'):
                command = str(body.get('command',''))
                if command not in _if_catalog():
                    raise ValueError('Unknown story filename command')
                if route.endswith('/start'):
                    _if_story(self.server,command)  # Verify installed story first.
                    with self.server.debug_lock:
                        self.server.if_active = command
                        self.server.if_action = {'start':command}
                    self._json(200,{'requested':True})
                else:
                    with self.server.debug_lock:
                        stopped = self.server.if_active == command
                        if stopped:
                            self.server.if_action = {'stop':command}
                            self.server.if_active = None
                    self._json(200,{'stopped':stopped})
                return
            if route == '/api/lagomorph/open':
                with self.server.debug_lock:
                    self.server.lagomorph_requests += 1
                self._json(200, {'requested': True})
                return
            if route == '/api/debugger':
                # Already authenticated, strictly loopback-only, and polled by
                # the native Host. A second, ambient environment-variable gate
                # blocked the actual installed application even after login.
                with self.server.debug_lock:
                    self.server.debug_requests += 1
                self._json(200, {'requested': True})
                return
            with self.server.sessions_lock:
                item = self.server.sessions.get(str(body.get('id', '')))
            if not item:
                self._json(404, {'error': 'Unknown terminal session'})
                return
            if route == '/api/terminal/input':
                item.write(body.get('data', ''))
                self._json(200, {'ok': True})
            elif route == '/api/terminal/poll':
                data, closed = item.poll(body.get('wait_ms', 100))
                with self.server.eula_lock:
                    eula_requested = self.server.eula_requested
                self._json(200, {'output': base64.b64encode(data).decode('ascii'),
                                 'closed': closed, 'bedrock_eula_requested': eula_requested})
            elif route == '/api/terminal/resize':
                item.resize(body.get('cols', 80), body.get('rows', 24))
                self._json(200, {'ok': True})
            elif route == '/api/terminal/close':
                with self.server.sessions_lock:
                    self.server.sessions.pop(item.id, None)
                item.close()
                self._json(200, {'ok': True})
            else:
                self._json(404, {'error': 'Not found'})
        except (ValueError, TypeError, RuntimeError, PermissionError, OSError, json.JSONDecodeError) as exc:
            self._json(400, {'error': str(exc)})

    def log_message(self, fmt, *args):
        # No request URI or auth token in host stdout's RPC protocol.
        return


_server = None
_server_thread = None


def handle(method: str, params: dict) -> dict:
    """Invoked through the already-shipped PythonHost service RPC worker."""
    global _server, _server_thread
    if method == 'start':
        if _server is not None:
            raise RuntimeError('CinterForgeTerminal HTTP server already started')
        builds = Path(params['builds']).resolve(strict=True)
        if builds.name != 'Builds' or not ASSETS.is_relative_to(builds):
            raise ValueError('Shell resources must be staged inside the shared Builds directory')
        _server = CinterShellServer(builds)
        _server_thread = threading.Thread(target=_server.serve_forever, name='cinter-http', daemon=True)
        _server_thread.start()
        return {'url': _server.origin + '/', 'port': _server.server_port,
                'platform': _server.system}
    if method == 'next_debugger_request':
        if _server is None:
            return {'requested': False}
        with _server.debug_lock:
            if _server.debug_requests:
                _server.debug_requests -= 1
                return {'requested': True}
            return {'requested': False}
    if method == 'stop':
        if _server is not None:
            _server.stop()
            _server = None
        return {'stopped': True}
    raise ValueError(f'Unsupported CinterForgeTerminal host method: {method}')


def bootstrap_smoke_main(argv: list[str] | None = None) -> int:
    """Launch the *staged* HTTP service using the packaged Python interpreter.

    This entry point is used only by the CinterForgeTerminal Setup smoke. Readiness
    is sent through a private file in Builds, rather than an unauthenticated
    public API or an application log containing the bearer token.
    """
    import argparse
    parser = argparse.ArgumentParser(description='CinterForgeTerminal staged HTTP smoke')
    parser.add_argument('--builds', type=Path, required=True)
    parser.add_argument('--ready', type=Path, required=True)
    args = parser.parse_args(argv)
    builds = args.builds.resolve(strict=True)
    ready = args.ready.resolve()
    if builds.name != 'Builds' or not ready.is_relative_to(builds) or ready.parent.is_symlink():
        raise ValueError('Bootstrap smoke must run entirely under sibling Builds')
    if not ASSETS.resolve().is_relative_to(builds):
        raise ValueError('Bootstrap smoke requires staged HTML/service under Builds')
    server = CinterShellServer(builds)
    stopped = threading.Event()

    def request_stop(_signum, _frame):
        stopped.set()

    for name in ('SIGINT', 'SIGTERM'):
        sig = getattr(signal, name, None)
        if sig is not None:
            signal.signal(sig, request_stop)
    ready.parent.mkdir(parents=True, exist_ok=True)
    with ready.open('x', encoding='utf-8') as stream:
        os.chmod(ready, 0o600) if os.name != 'nt' else None
        json.dump({'schema': 'cinterforge.terminal.http-ready.v1',
                   'origin': server.origin, 'token': server.token,
                   'pid': os.getpid(), 'platform': server.system}, stream)
        stream.flush()
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        stopped.wait()
    finally:
        server.stop()
        worker.join(timeout=5)
        ready.unlink(missing_ok=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(bootstrap_smoke_main())
