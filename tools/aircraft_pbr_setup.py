"""Stage the standalone Aircraft PBR release for JSGME on Windows."""
from dataclasses import dataclass
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
from queue import Queue, Empty
import shutil
import subprocess
import sys
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from uuid import uuid4
from win32com.shell import shell, shellcon
import win32event
import win32file

from aircraft_pbr_jsgme import (
    ADDON, DLL, INI, RECEIPT, SELECTOR_INI, SHADER, add_jvm_option, jvm_option_present,
    remove_jvm_option, selector_digest,
)
from cloud_addon_setup_gui import (
    BG, CARD_BG, CARD_BORDER, DOT_COLORS, MUTED, TEXT,
    default_game_directory, enable_dpi_awareness, SetupWindow as CloudSetupWindow,
)
from install_cloud_addon_host import (
    JNI_PREFIX, LEGACY_PROXY_MARKERS_UTF16, PORTABLE_BACKUP, check_mod_tree, file_hash,
    jsgme_mod_folder, pe32_exports, running_programs,
)


MOD_NAME = 'IL2GE Aircraft PBR'
TITLE = 'Aircraft PBR — Setup'
ROOT_DLL = 'il2ge.dll'
LIB_DLL = 'il2ge/lib/il2ge.dll'
PROXY_ENGINE = (PORTABLE_BACKUP / 'original-il2ge.dll').as_posix()
PROXY_ENGINE_MARKER = PROXY_ENGINE.replace('/', '\\').encode('utf-16le')
ENGINE_FALLBACK = 'bin/selector/basefiles/il2ge.dll'
PREVIOUS_RUNTIMES = {
    '562a8b9bde86cc30e38c597c44c9c799947d6b41ad859286fbc8e1855f647355',
    '7d59ae2fbf52d1a8db579020e8f82c2785222c012a04e0991873aca434bf17bb',
    'a8a533d8c137079ab22e0c1061e4fe8c00837f7f819184a5187bf7f8cb27e8fb',
    'cc3b7c1072eae8fd56720a482f49f97b91772cda6c1b18550e50b3f6078735cf',
    '90ae44ef404faa4fe4e25252c68b2778ea1a9dd00177a8f931f9dcc7d2e30b71',
    'b3fb514bb228a4bdb96249069c2b7bc25cff74017d54465da5dca063ee9db8e0',
    '413edf3e22fbd579dd7406ce1ccf186ea601b969d2819c8fe4dec5978edcde9f',
    '156ad2bea6b5ac067765734489c0fd4881c31af2f45ee0eb69568563ee53fec1',
}
PREVIOUS_SHADERS = {
    '98cb613563ee216f6e0d2a3c92bfb404feac123e30749aab5d694b8bd61b2ab2',
    '1bf0c9ba017def263c2abbce722e8cd7252b9a5f29e35e1e8ca2239f7dcdc298',
    'fd99540045adc6efbf82d3bd63c31ec7ba1b06672d90ba66002928fd5e17d2d7',
    '4d5fc3dbd29adbd093dde3fc3b5112d1c5f374b7077b95828fc623fb9a1e259d',
}
LOG = Path(os.getenv('LOCALAPPDATA', Path.home())) / MOD_NAME / 'setup.log'


@dataclass(frozen=True)
class Status:
    headline: str
    detail: str = ''
    level: str = 'neutral'
    can_install: bool = False
    can_restore: bool = False
    selector_hash: str | None = None
    can_refresh: bool = False
    can_enable: bool = False
    can_update: bool = False


def mod_folder(game):
    manager_folder = jsgme_mod_folder(game).parent
    if not manager_folder.resolve().is_relative_to(game):
        raise ValueError('The JSGME mods folder must be inside the game folder.')
    return manager_folder / MOD_NAME


def selector_backup(target):
    return target.parent / '!BACKUP' / f'{SELECTOR_INI}.{MOD_NAME}'


def active_install_log(target):
    return target.parent / '!INSTLOGS' / f'{MOD_NAME} install.log'


def logged_files(log):
    return {line.lstrip(b'\\').replace(b'\\', b'/').lower() for line in log.splitlines()}


def require_closed():
    if running_programs() & {'il2fb.exe', 'il2.exe'}:
        raise ValueError('Close IL-2 before changing Aircraft PBR. JSGME can stay open.')


def recognized_renderer_files(folder, payload):
    hashes = {name: file_hash(folder / name) for name in (DLL, SHADER)}
    if (hashes[DLL] in PREVIOUS_RUNTIMES | {payload[DLL]} and
            hashes[SHADER] in PREVIOUS_SHADERS | {payload[SHADER]}):
        return hashes
    return None


def has_ge_interface(data):
    exports = pe32_exports(data) or set()
    return 'Init' in exports and any(name.startswith(JNI_PREFIX) for name in exports)


def has_selector_interface(data):
    exports = pe32_exports(data) or set()
    text = data.lower()
    return (bool(exports & {'DirectInputCreateA', 'DirectInputCreateW', 'DirectInputCreateEx', 'DirectInput8Create'}) and
            any(all((token + '\0').encode(encoding) in text for token in ('jvm', 'il2fb.ini'))
                for encoding in ('ascii', 'utf-16le')))


def has_jvm_interface(data):
    exports = pe32_exports(data) or set()
    return ('JNI_CreateJavaVM' in exports and b'-Xrun' in data and b'JVM_OnLoad\0' in data)


def component_status(game, paths, known_hashes, probe):
    """Return True for a verified file, False for a match by capability, or None for neither."""
    recognized = None
    for path in paths:
        candidate = game / path
        if candidate.is_file():
            data = candidate.read_bytes()
            if sha256(data).hexdigest() in known_hashes:
                return True
            if recognized is None and probe(data):
                recognized = False
    return recognized


def inspect_game(game, report):
    if game is None or not (game / 'il2fb.exe').is_file():
        return Status('Select your IL-2 1946 folder', 'The folder must contain il2fb.exe.')

    selector = game / SELECTOR_INI
    if not selector.is_file():
        return Status('IL-2 Selector not found', 'This add-on uses the Selector’s [JVM] section in il2fb.ini.', 'error')
    target = mod_folder(game)
    payload = report['payload']
    data = selector.read_bytes()
    enabled = jvm_option_present(data)
    has_backup = selector_backup(target).is_file()
    install_log = active_install_log(target)
    if enabled or has_backup or install_log.is_file():
        if not (enabled and has_backup and install_log.is_file()):
            return Status('Aircraft PBR activation is incomplete', 'Check the mod in JSGME.', 'error', can_restore=has_backup)
        active = recognized_renderer_files(game, payload)
        staged = recognized_renderer_files(target, payload)
        if not active or not staged:
            return Status('Unrecognized Aircraft PBR files', 'Check the active and staged renderer files before updating.',
                          'warn', can_restore=True)
        if any(active[name] != payload[name] or staged[name] != payload[name] for name in active):
            return Status('An Aircraft PBR update is available',
                          'The mod stays enabled and JSGME can stay open. Close IL-2 before updating.',
                          'warn', can_restore=True, can_update=True)
        return Status('Aircraft PBR is active', 'Use Disable in JSGME to preserve changes made to il2fb.ini.',
                      'ok', can_restore=True)

    selector_hash = selector_digest(data)
    engine = next((game / name for name in (ROOT_DLL, LIB_DLL, ENGINE_FALLBACK) if (game / name).is_file()), None)
    if engine is None:
        return Status('IL2GE not found', 'Install a supported IL2GE release first.', 'error')
    engine_data = engine.read_bytes()
    proxy = any(marker in engine_data for marker in LEGACY_PROXY_MARKERS_UTF16)
    known_proxy = proxy and PROXY_ENGINE_MARKER in engine_data
    if known_proxy:
        engine = game / PROXY_ENGINE
        if not engine.is_file():
            return Status('HDR Hybrid Clouds engine is missing', f'The loader expects {PROXY_ENGINE}.', 'error')
        engine_data = engine.read_bytes()
    profile = report['engines'].get(sha256(engine_data).hexdigest())
    if profile is None and not has_ge_interface(engine_data):
        return Status('IL2GE interface not found', 'Expected a 32-bit IL2GE DLL with its Init and Java exports.', 'error')

    selector_status = component_status(game, ('DINPUT.dll', 'bin/selector/basefiles/DINPUT.dll'),
                                       report['selectors'], has_selector_interface)
    if selector_status is None:
        return Status('Unsupported IL-2 Selector', 'The Selector must support additional [JVM] options in il2fb.ini.', 'error')
    jvm_status = component_status(game, ('bin/hotspot/jvm.dll', 'bin/client/jvm.dll'),
                                  report['virtual_machines'], has_jvm_interface)
    if jvm_status is None:
        return Status('Unsupported Java runtime', 'Aircraft PBR needs a 32-bit JVM with -Xrun and JVM_OnLoad support.', 'error')
    unverified = [name for name, verified in (('IL2GE', profile is not None), ('Selector', selector_status),
                                               ('Java runtime', jvm_status), ('HDR loader', not proxy or known_proxy))
                  if not verified]
    note = (' Untested: ' + ', '.join(unverified) + '. Check aircraft lighting in game.') if unverified else ''
    level = 'warn' if unverified else 'ok'
    if any((game / name).exists() for name in (DLL, INI, SHADER, RECEIPT)):
        return Status('An Aircraft PBR file already exists', f'Check {ADDON} before staging the mod.', 'warn')

    if not (game / 'JSGME.exe').is_file():
        return Status('JSGME not found', 'Install JSGME in this game folder first.', 'warn')
    if not target.parent.is_dir():
        return Status('JSGME needs setup', 'Open JSGME once to create the mods folder.', 'warn')
    if os.path.lexists(target):
        receipt = target / RECEIPT
        if receipt.is_file() and not receipt.is_symlink() and (target / INI).is_file():
            staged = recognized_renderer_files(target, payload)
            if staged and any(digest != payload[name] for name, digest in staged.items()):
                return Status('Update Aircraft PBR in JSGME', 'Update the staged add-on before enabling it.' + note,
                              'warn', selector_hash=selector_hash, can_refresh=True)
            if staged:
                expected = receipt.read_text(encoding='ascii').strip()
                if expected == selector_hash and (target / SELECTOR_INI).is_file() and (target / SELECTOR_INI).read_bytes() == add_jvm_option(data):
                    return Status('Aircraft PBR is ready in JSGME', 'Enable the add-on through JSGME.' + note,
                                  level, can_enable=True)
                return Status('Update the JSGME package',
                              'il2fb.ini changed since staging. Refresh the package before enabling it.' + note,
                              'warn', selector_hash=selector_hash, can_refresh=True)
        return Status('Mod folder already exists', f'Back up or move {target.name} out of the JSGME mods folder before installing.', 'warn')
    label = f'IL2GE {profile}' if profile else 'IL2GE build detected'
    if known_proxy:
        label += ' + HDR Hybrid Clouds'
    return Status(label, 'Install to JSGME, then click Enable in JSGME.' + note,
                  level, can_install=True, selector_hash=selector_hash)


def install_to_jsgme(game, package, report):
    require_closed()
    status = inspect_game(game, report)
    if status.can_update:
        update_active(game, package, report)
        return
    if not (status.can_install or status.can_refresh):
        raise ValueError(f'{status.headline}. {status.detail}')
    target = mod_folder(game)
    payload = package / 'addon'
    expected = report['payload'].copy()
    check_mod_tree(payload, expected)
    current = (game / SELECTOR_INI).read_bytes()
    if selector_digest(current) != status.selector_hash:
        raise ValueError('il2fb.ini changed. Check the folder and try again.')
    selector = add_jvm_option(current)

    # Use a regular directory so Windows inherits the game ACL rather than
    # keeping an owner-only temporary ACL when the completed mod is renamed.
    temp = target.parent.parent / f'.aircraft-pbr-{uuid4().hex}'
    temp.mkdir()
    try:
        staged = temp / MOD_NAME
        shutil.copytree(payload, staged)
        if status.can_refresh:
            shutil.copyfile(target / INI, staged / INI)
            expected[INI] = file_hash(staged / INI)
        (staged / SELECTOR_INI).write_bytes(selector)
        (staged / RECEIPT).write_text(status.selector_hash + '\n', encoding='ascii')
        expected[SELECTOR_INI] = selector_digest(selector)
        expected[RECEIPT] = file_hash(staged / RECEIPT)
        check_mod_tree(staged, expected)
        require_closed()
        if inspect_game(game, report) != status or mod_folder(game) != target:
            raise ValueError('The selected game setup changed. Check the folder and try again.')
        if status.can_refresh:
            previous = recognized_renderer_files(target, expected)
            if previous is None:
                raise ValueError('The staged renderer files changed. Check the folder and try again.')
            check_mod_tree(target, expected | previous | {SELECTOR_INI: file_hash(target / SELECTOR_INI),
                                                            RECEIPT: file_hash(target / RECEIPT)})
            os.replace(staged / SELECTOR_INI, target / SELECTOR_INI)
            os.replace(staged / RECEIPT, target / RECEIPT)
            # Known combinations of the old and new payload can be retried.
            for name in (SHADER, DLL):
                if previous[name] != expected[name]:
                    os.replace(staged / name, target / name)
        else:
            staged.rename(target)
    finally:
        shutil.rmtree(temp)
    logging.info('Added the mod to %s', target)


def update_active(game, package, report):
    target = mod_folder(game)
    payload = package / 'addon'
    expected = report['payload']
    check_mod_tree(payload, expected)

    install_log = active_install_log(target)
    log = install_log.read_bytes()
    names = {name.encode('ascii') for name in (DLL, SHADER)}
    if not names <= logged_files(log):
        raise ValueError('JSGME does not list both Aircraft PBR renderer files in this active installation.')
    for other in install_log.parent.glob('* install.log'):
        if other != install_log and names & logged_files(other.read_bytes()):
            raise ValueError(f'Another active mod also supplies the Aircraft PBR renderer: {other.name}.')
    active = recognized_renderer_files(game, expected)
    staged = recognized_renderer_files(target, expected)
    if active is None or staged is None:
        raise ValueError('The renderer files changed. Check the folder and try again.')
    check_mod_tree(target, staged | {name: file_hash(target / name) for name in (INI, RECEIPT, SELECTOR_INI)})

    # Leave JSGME's activation record, backups and both sets of settings in place.
    # Stage on the same volume, outside the JSGME mod list, before replacing either copy.
    temp = game / f'.aircraft-pbr-{uuid4().hex}'
    temp.mkdir()
    try:
        updates = []
        for folder, hashes in ((target, staged), (game, active)):
            for name in (SHADER, DLL):
                if hashes[name] != expected[name]:
                    replacement = temp / str(len(updates))
                    shutil.copyfile(payload / name, replacement)
                    updates.append((folder / name, replacement, hashes[name]))
        require_closed()
        for destination, replacement, previous in updates:
            if (not install_log.is_file() or install_log.read_bytes() != log or
                    not selector_backup(target).is_file() or
                    not jvm_option_present((game / SELECTOR_INI).read_bytes()) or file_hash(destination) != previous):
                raise ValueError('The active JSGME package changed. Check its state and try the update again.')
            # ReplaceFile requires an existing target, so an in-progress JSGME
            # disable cannot leave a newly created file outside its mod record.
            win32file.ReplaceFile(str(replacement), str(destination), None, 0)
    finally:
        shutil.rmtree(temp)
    logging.info('Updated Aircraft PBR in place in %s', game)


def run_jsgme(game, switch):
    if 'jsgme.exe' in running_programs():
        if switch == '/e':
            raise ValueError('The package is ready. Enable IL2GE Aircraft PBR in the open JSGME window.')
        raise ValueError('Use the open JSGME window to disable Aircraft PBR, or close it to let Setup preserve edits to il2fb.ini.')
    process = shell.ShellExecuteEx(fMask=shellcon.SEE_MASK_NOCLOSEPROCESS, lpVerb='open',
                                   lpFile=str(game / 'JSGME.exe'), lpDirectory=str(game),
                                   lpParameters=f'{switch} "{MOD_NAME}" /x', nShow=1)
    handle = process['hProcess']
    try:
        win32event.WaitForSingleObject(handle, win32event.INFINITE)
    finally:
        handle.Close()


def set_activation(game, package, report, enable):
    require_closed()
    status = inspect_game(game, report)
    if enable:
        if status.can_refresh:
            install_to_jsgme(game, package, report)
        if not inspect_game(game, report).can_enable:
            raise ValueError('Stage or refresh the Aircraft PBR package before enabling it.')
        target = mod_folder(game)
        expected = {name: report['payload'][name] for name in (DLL, SHADER)}
        expected.update({name: file_hash(target / name) for name in (INI, RECEIPT, SELECTOR_INI)})
        check_mod_tree(target, expected)
        run_jsgme(game, '/e')
        if any(file_hash(game / name) != digest for name, digest in expected.items()) or not selector_backup(target).is_file():
            raise ValueError('JSGME did not enable Aircraft PBR. Open JSGME to check its mod list.')
        return

    if not status.can_restore:
        raise ValueError('Aircraft PBR is not active.')
    if 'jsgme.exe' in running_programs():
        raise ValueError('Close JSGME to use Setup’s Disable action and keep any edits to il2fb.ini.')
    target = mod_folder(game)
    ini = game / SELECTOR_INI
    staged = (target / SELECTOR_INI).read_bytes()
    backup = selector_backup(target)
    if not backup.is_file():
        raise ValueError('JSGME has no Selector backup for Aircraft PBR. Check its mod list before disabling the add-on.')
    original = backup.read_bytes()
    current = ini.read_bytes()
    kept = remove_jvm_option(current, staged, original)
    # Keep a recoverable copy if JSGME or Windows interrupts the merge.
    recovery = ini.with_name(f'{ini.name}.pbr-{uuid4().hex}.bak') if kept != original else None
    if recovery:
        recovery.write_bytes(kept)
    try:
        run_jsgme(game, '/d')
        if (game / DLL).is_file() or jvm_option_present(ini.read_bytes()):
            raise ValueError('JSGME did not disable Aircraft PBR. Check for later mods that also replace il2fb.ini.')
        if recovery:
            if ini.read_bytes() != original:
                raise ValueError('The Selector configuration changed while JSGME was running.')
            os.replace(recovery, ini)
    except Exception as error:
        if recovery:
            raise ValueError(f'{error}\nYour Selector settings were saved to {recovery}.') from error
        raise


class SetupWindow:
    def __init__(self, root, package):
        self.root = root
        self.package = package
        self.report = json.loads((package / 'manifest.json').read_text(encoding='utf-8'))
        self.busy = False
        self.jobs = Queue()
        self.probe_id = None
        self.revision = 0
        self.directory = tk.StringVar(value=default_game_directory())
        self.headline = tk.StringVar()
        self.detail = tk.StringVar()

        root.title(TITLE)
        root.configure(bg=BG)
        root.resizable(True, False)
        root.minsize(550, 0)
        root.protocol('WM_DELETE_WINDOW', self.close)
        CloudSetupWindow._configure_styles(self)

        main = ttk.Frame(root, padding=(16, 18, 16, 14), style='App.TFrame')
        main.pack(expand=True, fill='both')
        ttk.Label(main, text=f'Aircraft PBR v{self.report["version"]}', style='Title.TLabel').pack(anchor='w')
        ttk.Label(main, text='Physically based aircraft materials for IL-2 1946 (IL2GE)',
                  style='Subtitle.TLabel').pack(anchor='w', pady=(2, 14))

        ttk.Label(main, text='Game folder (containing il2fb.exe)', style='Field.TLabel').pack(anchor='w')
        folder_row = ttk.Frame(main, style='App.TFrame')
        folder_row.pack(fill='x', pady=(5, 12))
        self.entry = ttk.Entry(folder_row, textvariable=self.directory, font=('Segoe UI', 9))
        self.entry.pack(side='left', expand=True, fill='x', padx=(0, 9), ipady=2)
        self.browse_btn = ttk.Button(folder_row, text='Browse…', command=self.browse)
        self.browse_btn.pack(side='right')

        card = tk.Frame(main, bg=CARD_BG, highlightthickness=1,
                        highlightbackground=CARD_BORDER, bd=0, padx=12, pady=10)
        card.pack(fill='x', pady=(0, 14))
        top = tk.Frame(card, bg=CARD_BG)
        top.pack(fill='x')
        self.dot = tk.Label(top, text='●', bg=CARD_BG, font=('Segoe UI', 10))
        self.dot.pack(side='left', padx=(0, 7))
        tk.Label(top, textvariable=self.headline, bg=CARD_BG, fg=TEXT,
                 font=('Segoe UI', 9, 'bold')).pack(side='left')
        detail = tk.Label(card, textvariable=self.detail, bg=CARD_BG, fg=MUTED,
                          font=('Segoe UI', 9), anchor='w', justify='left', wraplength=480)
        detail.pack(fill='x', pady=(4, 0))
        card.bind('<Configure>', lambda event: detail.configure(wraplength=max(260, event.width - 28)))

        actions = ttk.Frame(main, style='App.TFrame')
        actions.pack(fill='x')
        self.install_btn = ttk.Button(actions, text='Install to JSGME', style='Primary.TButton', command=self.install)
        self.install_btn.pack(side='left', padx=(0, 8))
        self.jsgme_btn = ttk.Button(actions, text='Open JSGME', command=self.open_jsgme)
        self.jsgme_btn.pack(side='left')

        ttk.Separator(main).pack(fill='x', pady=(14, 10))
        footer = ttk.Frame(main, style='App.TFrame')
        footer.pack(fill='x')
        self.restore_btn = ttk.Button(footer, text='Disable in JSGME', command=self.restore)
        self.restore_btn.pack(side='left')
        ttk.Button(footer, text='Open Log', command=self.open_log).pack(side='right')
        ttk.Button(footer, text='README', command=self.open_readme).pack(side='right', padx=(0, 8))

        CloudSetupWindow.bind_clipboard(self, self.entry)
        self.directory.trace_add('write', self.schedule_probe)
        root.bind('<FocusIn>', self.on_focus, add=True)
        root.after(75, self.poll)
        self.entry.focus_set()
        self.schedule_probe()

    paste_into_entry = CloudSetupWindow.paste_into_entry

    def game(self):
        text = self.directory.get().strip().strip('"')
        return Path(text).expanduser().resolve() if text else None

    def browse(self):
        selected = filedialog.askdirectory(parent=self.root, initialdir=self.directory.get() or str(Path.home()))
        if selected:
            self.directory.set(selected)

    def on_focus(self, event):
        if event.widget is self.root and not self.busy:
            self.schedule_probe()

    def schedule_probe(self, *_):
        if self.probe_id is not None:
            self.root.after_cancel(self.probe_id)
        self.revision += 1
        self.show(Status('Checking folder…'))
        self.probe_id = self.root.after(140, self.probe)

    def probe(self):
        self.probe_id = None
        try:
            game = self.game()
        except (OSError, ValueError, RuntimeError) as error:
            self.show(Status('Invalid folder path', str(error), 'error'))
            return
        self.start_job('probe', lambda: inspect_game(game, self.report))

    def start_job(self, kind, action):
        revision = self.revision

        def work():
            try:
                result = action()
            except Exception as error:
                logging.exception('%s failed', kind)
                self.jobs.put((revision, kind, None, str(error)))
            else:
                self.jobs.put((revision, kind, result, None))

        Thread(target=work, daemon=True).start()

    def poll(self):
        try:
            while True:
                revision, kind, result, error = self.jobs.get_nowait()
                if revision != self.revision:
                    continue
                if kind != 'probe':
                    self.busy = False
                    self.entry.state(['!disabled'])
                    self.browse_btn.state(['!disabled'])
                    if error:
                        messagebox.showerror(TITLE, error, parent=self.root)
                    self.schedule_probe()
                elif error:
                    self.show(Status('Could not check the game folder', error, 'error'))
                else:
                    self.show(result)
        except Empty:
            self.root.after(75, self.poll)

    def show(self, status):
        self.headline.set(status.headline)
        self.detail.set(status.detail)
        self.dot.configure(fg=DOT_COLORS[status.level])
        try:
            game = self.game()
            can_open_jsgme = bool(game and (game / 'il2fb.exe').is_file() and (game / 'JSGME.exe').is_file())
        except (OSError, ValueError, RuntimeError):
            can_open_jsgme = False
        self.install_btn.configure(text='Update Aircraft PBR' if status.can_update else
                                   'Enable in JSGME' if status.can_enable else
                                   'Refresh JSGME Package' if status.can_refresh else 'Install to JSGME',
                                   command=self.enable if status.can_enable else self.install)
        for button, enabled in ((self.install_btn, status.can_install or status.can_refresh or status.can_enable or status.can_update),
                                (self.jsgme_btn, can_open_jsgme),
                                (self.restore_btn, can_open_jsgme and status.can_restore)):
            button.state(['!disabled' if enabled and not self.busy else 'disabled'])

    def manage(self, label, action):
        self.busy = True
        self.entry.state(['disabled'])
        self.browse_btn.state(['disabled'])
        self.show(Status(label, 'Preserving your Selector configuration.'))
        self.start_job('manage', action)

    def install(self):
        game = self.game()
        self.manage('Preparing Aircraft PBR…', lambda: install_to_jsgme(game, self.package, self.report))

    def enable(self):
        game = self.game()
        if 'jsgme.exe' in running_programs():
            messagebox.showinfo(TITLE, 'In JSGME, choose Tasks → Refresh lists, then enable IL2GE Aircraft PBR.',
                                parent=self.root)
            return
        self.manage('Enabling Aircraft PBR…', lambda: set_activation(game, self.package, self.report, True))

    def open_jsgme(self):
        try:
            game = self.game()
            os.startfile(game / 'JSGME.exe', cwd=game)
        except (OSError, ValueError, RuntimeError, TypeError) as error:
            messagebox.showerror(TITLE, str(error), parent=self.root)

    def restore(self):
        game = self.game()
        if 'jsgme.exe' in running_programs():
            messagebox.showinfo(TITLE, 'Close JSGME to let Setup disable Aircraft PBR and preserve edits to il2fb.ini.',
                                parent=self.root)
            return
        self.manage('Disabling Aircraft PBR…', lambda: set_activation(game, self.package, self.report, False))

    def open_readme(self):
        self.open_file('notepad.exe', self.package / 'README.md')

    def open_log(self):
        self.open_file('notepad.exe', LOG)

    def open_file(self, *args, cwd=None):
        try:
            subprocess.Popen(args, cwd=cwd)
        except OSError as error:
            messagebox.showerror(TITLE, str(error), parent=self.root)

    def close(self):
        if not self.busy:
            self.root.destroy()


def main():
    enable_dpi_awareness()
    package = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent)) / 'payload'
    root = tk.Tk()
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(filename=LOG, encoding='utf-8', level=logging.INFO,
                            format='%(asctime)s %(levelname)s %(message)s')
        logging.info('Aircraft PBR Setup started')
        SetupWindow(root, package)
    except (OSError, ValueError) as error:
        messagebox.showerror(TITLE, str(error), parent=root)
        root.destroy()
        return
    root.mainloop()


if __name__ == '__main__':
    main()
