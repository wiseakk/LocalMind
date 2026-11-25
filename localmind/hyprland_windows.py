"""Inspect the current Hyprland session and focus verified application windows."""
import json
import os
from pathlib import Path
import re
import subprocess

from .windows_state import ApplicationState, VerifiedWindow

HYPRCTL = '/usr/bin/hyprctl'
VESKTOP = Path('/usr/bin/vesktop')
LUNA = Path('/opt/luna-mod/luna-mod')
WRAPPER_IMAGES = {VESKTOP: Path('/opt/vesktop/vesktop'), LUNA: Path('/opt/luna-mod/electron')}


LUNA_ASAR = b'/opt/luna-mod/resources/app.asar'
LUNA_TITLE_PREFIX = b'/opt/luna-mod/electron'


def _luna_command(argv):
    if len(argv) > 16384:
        return False
    args = argv.rstrip(b'\0').split(b'\0')
    if LUNA_ASAR in args[1:]:
        return True
    # Electron can rewrite argv[0] to its complete process title. Match
    # only the exact commands emitted by the checked package wrapper.
    return len(args) == 1 and args[0] in (
        LUNA_TITLE_PREFIX + b' ' + LUNA_ASAR,
        LUNA_TITLE_PREFIX + b' --ozone-platform=wayland ' + LUNA_ASAR,
    )


def _matches(target, image, pid):
    if target == image:
        return True
    if image != WRAPPER_IMAGES.get(target):
        return False
    try:
        from .linux_apps import _ordinary
        from .apps import AppError
        _ordinary(image, {0})
        if target == LUNA:
            with (Path('/proc') / str(pid) / 'cmdline').open('rb') as stream:
                argv = stream.read(16385)
            _ordinary(Path(os.fsdecode(LUNA_ASAR)), {0})
            return _luna_command(argv)
        return True
    except (AppError, OSError):
        return False


def available():
    return bool(os.environ.get('HYPRLAND_INSTANCE_SIGNATURE') and Path(HYPRCTL).is_file())


def _ipc(*args):
    if not available():
        raise OSError('Hyprland IPC unavailable')
    output = subprocess.check_output([HYPRCTL, *args], timeout=2, stderr=subprocess.DEVNULL)
    if len(output) > 2 * 1024 * 1024:
        raise ValueError('Hyprland response too large')
    return output


def _window(row):
    address = row.get('address')
    pid = row.get('pid')
    if (not isinstance(address, str) or not re.fullmatch(r'0x[0-9a-fA-F]{1,16}', address)
            or type(pid) is not int or not 1 <= pid <= 2**31 - 1 or row.get('mapped') is not True
            or row.get('hidden') is True):
        return None
    process = Path('/proc') / str(pid)
    try:
        if process.stat().st_uid != os.getuid():
            return None
        started = int((process / 'stat').read_text().rsplit(')', 1)[1].split()[19])
        exe = process / 'exe'
        target = Path(os.readlink(exe))
        if not target.is_absolute() or not exe.samefile(target):
            return None
    except (OSError, ValueError, IndexError):
        return None
    stable_id = row.get('stableId')
    # Use the compositor's stable window ID in the fourth identity slot when
    # supported. Older Hyprland reports address and process identity only.
    instance = stable_id if type(stable_id) is int and stable_id > 0 else 0
    return target, VerifiedWindow(int(address, 16), pid, started, instance, str(row.get('title', ''))[:256])


class HyprlandWindowBackend:
    native_markers = False

    def inspect_many(self, targets):
        states = {target: [] for target in targets}
        if not states:
            return {}
        try:
            rows = json.loads(_ipc('-j', 'clients'))
            if not isinstance(rows, list) or len(rows) > 1024:
                raise ValueError('Invalid Hyprland window list')
            for row in rows:
                match = _window(row) if isinstance(row, dict) else None
                if match:
                    image, window = match
                    for target, windows in states.items():
                        if _matches(target, image, window.pid):
                            windows.append(window)
        except (OSError, subprocess.SubprocessError, ValueError):
            return {target: ApplicationState('unavailable') for target in states}
        return {target: ApplicationState('visible_window' if windows else 'absent', windows=tuple(windows))
                for target, windows in states.items()}

    def inspect(self, target):
        return self.inspect_many((target,))[target]

    def process_running(self, target):
        """Return unknown if the application cannot be inspected safely."""
        state = self.inspect(target).state
        if state == 'unavailable':
            return None
        if state == 'visible_window':
            return True
        try:
            for count, process in enumerate(Path('/proc').iterdir()):
                if count > 32768:
                    return None
                if not process.name.isascii() or not process.name.isdecimal():
                    continue
                try:
                    if process.stat().st_uid == os.getuid():
                        image = Path(os.readlink(process / 'exe'))
                        if _matches(target, image, int(process.name)):
                            return True
                except (FileNotFoundError, ProcessLookupError):
                    continue
                except OSError:
                    return None
        except OSError:
            return None
        return False

    def shows_document(self, window, path):
        path = Path(path)
        process = Path('/proc') / str(window.pid)
        try:
            before = int((process / 'stat').read_text().rsplit(')', 1)[1].split()[19])
            with (process / 'cmdline').open('rb') as stream:
                argv = stream.read(16385)
            after = int((process / 'stat').read_text().rsplit(')', 1)[1].split()[19])
        except (OSError, ValueError, IndexError):
            return False
        if len(argv) > 16384 or before != window.created or before != after:
            return False
        args = argv.split(b'\0')[1:]
        # A generic title alone never identifies a document. Require the exact
        # local path in the verified viewer process and the matching title.
        exact = os.fsencode(path) in args or path.as_uri().encode() in args
        return exact and any(window.title == title or window.title.startswith(title + ' - ')
                             or window.title.startswith(title + ' — ') for title in (path.name, path.stem))

    def _active(self):
        row = json.loads(_ipc('-j', 'activewindow'))
        return _window(row) if isinstance(row, dict) else None

    def is_active(self, target, expected):
        try:
            active = self._active()
            return bool(active and self._identity(active[1]) == self._identity(expected)
                        and _matches(target, active[0], active[1].pid))
        except (OSError, subprocess.SubprocessError, ValueError):
            return False

    @staticmethod
    def _identity(window):
        return window.hwnd, window.pid, window.created, window.thread_id

    def operate(self, target, expected, property_name, marker, operation):
        if operation == 'release':
            return 'released'
        if operation not in ('verify', 'focus'):
            return 'unavailable'
        if not any(self._identity(win) == self._identity(expected) for win in self.inspect(target).windows):
            return 'stale'
        # Hyprland exposes no per-window user properties. Re-observe the
        # compositor address and exact process identity for every selection.
        if operation == 'verify':
            return 'verified'
        try:
            selector = f'address:0x{expected.hwnd:x}'
            version = json.loads(_ipc('-j', 'version'))
            tag = re.match(r'^v?(\d+)\.(\d+)', str(version.get('tag', version.get('version', ''))))
            if not tag:
                return 'foreground_denied'
            if tuple(map(int, tag.groups())) >= (0, 55):
                # Only a bounded compositor address enters the fixed command.
                # No tool argument, title or other user string is executable.
                reply = _ipc('dispatch', f'hl.dsp.focus({{ window = "{selector}" }})')
            else:
                reply = _ipc('dispatch', 'focuswindow', selector)
            if reply.strip() == b'ok' and self.is_active(target, expected):
                return 'focused'
        except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
            pass
        return 'foreground_denied'
