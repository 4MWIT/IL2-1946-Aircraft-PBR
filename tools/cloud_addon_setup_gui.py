"""Windowed setup for the bundled HDR Hybrid Clouds package."""
import ctypes
from pathlib import Path
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import install_cloud_addon_host as installer

TITLE = 'HDR Hybrid Clouds — Setup'

BG = '#F3F3F3'
CARD_BG = '#FFFFFF'
CARD_BORDER = '#D6D6D6'
TEXT = '#1B1B1B'
MUTED = '#5F6368'
DOT_COLORS = {
    'ok': '#107C10',
    'warn': '#B06000',
    'error': '#C42B1C',
    'neutral': '#8A8A8A',
}


def enable_dpi_awareness():
    if sys.platform != 'win32':
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def default_game_directory():
    exe = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve()
    for root in (exe.parent, *exe.parents, Path.cwd()):
        for candidate in (root, root / 'game'):
            if (candidate / 'il2fb.exe').is_file():
                return str(candidate)
    return ''


def is_host_prepared(game, package):
    try:
        report = installer.read_report(package)
        dlls = installer.DLLS
        actual = {name: installer.file_hash(game / name) for name in dlls}
        host = report.get('host')
        if host and all(actual[name] == host[name]['after'] for name in dlls):
            return (game / 'il2ge/backups/before-hdr-cloud-host').is_dir()
        portable = report.get('portable')
        if portable and (set(actual.values()) == {portable['proxy']} or
                         (actual[dlls[0]] is not None and actual[dlls[0]] == actual[dlls[1]] and
                          installer.is_portable_proxy_file(game / dlls[1]))):
            return (game / installer.PORTABLE_BACKUP).is_dir()
    except (OSError, ValueError, KeyError):
        pass
    return False


def local_error(error):
    text = str(error)
    if text.startswith('Close IL-2 and JSGME'):
        return 'Close IL-2 and JSGME, then try again.'
    if text.startswith('Unexpected file version: '):
        return 'Missing, modified, or incompatible file:\n' + text.split(': ', 1)[1]
    if text == 'IL2GE not installed':
        return 'IL2GE was not found in this folder. Install a supported IL2GE build first.'
    if text.startswith('Unsupported IL2GE build: '):
        return 'This IL2GE build is not supported yet. No files were changed.\n\n' + text.split(': ', 1)[1]
    if isinstance(error, PermissionError):
        return 'Access denied. Check write permissions for the game folder.\n\n' + text
    return text


def inspect_game(game, package):
    """Read-only probe of the selected game directory."""
    if not game or not (game / 'il2fb.exe').is_file():
        return {
            'level': 'neutral',
            'headline': 'Select your IL-2 1946 folder',
            'detail': 'Choose the folder containing il2fb.exe (Browse or Ctrl+V).',
            'can_install': False,
            'can_jsgme': False,
            'can_restore': False,
            'can_log': False,
        }

    has_jsgme = (game / 'JSGME.exe').is_file()
    has_jsgme_ini = (game / 'JSGME.ini').is_file()
    has_log = (game / 'il2ge/hdr-hybrid-clouds.log').is_file() or (game / 'il2ge.log').is_file()
    mode = installer.activation(game)
    prepared = is_host_prepared(game, package)

    try:
        profile = installer.setup(game, package, 'check')
    except Exception as error:
        text = str(error)
        if text == 'IL2GE not installed':
            headline = 'IL2GE not found in this folder'
            detail = 'Install a supported IL2GE build first (Stock Game is not supported).'
        elif text.startswith('Unsupported IL2GE build:'):
            headline = 'Unsupported IL2GE build'
            detail = 'This IL2GE DLL pair is not recognized. No files will be modified.'
        elif text.startswith('Disable the addon with its previous installer'):
            headline = 'Legacy cloud installer is active'
            detail = 'Disable the clouds using the previous installer first.'
        elif text.startswith('Unexpected file version:'):
            headline = 'Modified or incomplete IL2GE files'
            detail = text.split(': ', 1)[1]
        else:
            headline = 'Cannot verify IL2GE'
            detail = local_error(error).splitlines()[0]
        return {
            'level': 'error',
            'headline': headline,
            'detail': detail,
            'can_install': False,
            'can_jsgme': has_jsgme,
            'can_restore': prepared,
            'can_log': has_log,
        }

    mod_exists = False
    if has_jsgme_ini:
        try:
            mod_exists = installer.jsgme_mod_folder(game).is_dir()
        except ValueError:
            mod_exists = False

    if not has_jsgme:
        return {
            'level': 'warn',
            'headline': f'{profile} detected  ·  JSGME not found',
            'detail': 'Install JSGME in this folder separately, run it once, then install the mod.',
            'can_install': False,
            'can_jsgme': False,
            'can_restore': prepared,
            'can_log': has_log,
        }

    if not has_jsgme_ini:
        return {
            'level': 'warn',
            'headline': f'{profile} detected  ·  JSGME needs first launch',
            'detail': 'Click Open JSGME once to create its mods folder, close it, then click Install to JSGME.',
            'can_install': True,
            'can_jsgme': True,
            'can_restore': prepared,
            'can_log': has_log,
        }

    if mode == 'jsgme':
        is_portable = False
        try:
            is_portable = installer.match_profile(game, installer.read_report(package))[0] == 'portable'
        except Exception:
            is_portable = False
        if not is_portable:
            return {
                'level': 'ok',
                'headline': f'{profile}  ·  Mod enabled in JSGME',
                'detail': 'Clouds are active. Disable HDR Hybrid Clouds in JSGME before updating or restoring.',
                'can_install': False,
                'install_label': 'Install to JSGME',
                'can_jsgme': True,
                'can_restore': prepared,
                'can_log': has_log,
            }
        up_to_date = installer.is_portable_active_up_to_date(game, package)
        if up_to_date:
            return {
                'level': 'ok',
                'headline': f'{profile}  ·  Mod enabled in JSGME (up to date)',
                'detail': 'Clouds are active and up to date. Click Reinstall Mod to refresh files, or Open JSGME to manage.',
                'can_install': True,
                'install_label': 'Reinstall Mod',
                'can_jsgme': True,
                'can_restore': prepared,
                'can_log': has_log,
            }
        return {
            'level': 'warn',
            'headline': f'{profile}  ·  Update available (active in JSGME)',
            'detail': 'Click Update Mod to install the latest version directly — no need to disable in JSGME.',
            'can_install': True,
            'install_label': 'Update Mod',
            'can_jsgme': True,
            'can_restore': prepared,
            'can_log': has_log,
        }

    if prepared and mod_exists:
        return {
            'level': 'ok',
            'headline': f'{profile}  ·  Ready in JSGME (not enabled)',
            'detail': 'Open JSGME and enable "HDR Hybrid Clouds", or click Update in JSGME to refresh files.',
            'can_install': True,
            'install_label': 'Update in JSGME',
            'can_jsgme': True,
            'can_restore': True,
            'can_log': has_log,
        }

    return {
        'level': 'ok',
        'headline': f'{profile} detected  ·  JSGME found',
        'detail': 'Ready to install. Click Install to JSGME, then enable the mod in JSGME.',
        'can_install': True,
        'install_label': 'Install to JSGME',
        'can_jsgme': True,
        'can_restore': prepared,
        'can_log': has_log,
    }


def operation(game, package, action):
    if not (game / 'il2fb.exe').is_file():
        raise ValueError('Select the game folder containing il2fb.exe.')
    installer.require_closed()
    mode = installer.activation(game)
    if mode == 'simple':
        raise ValueError('Clouds were enabled by an older installer. Disable them with that installer first.')
    if action == 'restore':
        if mode == 'jsgme':
            raise ValueError('Disable "HDR Hybrid Clouds" in JSGME and close JSGME first.')
        installer.setup(game, package, 'restore')
        return 'Original IL2GE files and materials have been restored.'
    if not (game / 'JSGME.exe').is_file():
        raise ValueError('JSGME.exe was not found in this folder. Install JSGME separately first.')
    if not (game / 'JSGME.ini').is_file():
        raise ValueError('Open JSGME once to set up its mods folder, close it, then try again.')
    profile = installer.setup(game, package, 'prepare')
    if mode == 'jsgme':
        return f'{profile}: HDR Hybrid Clouds updated! Changes are active immediately — you can launch IL-2 now.'
    return f'{profile}: mod added to JSGME. Click Open JSGME and enable "HDR Hybrid Clouds".'


class SetupWindow:
    def __init__(self, root, package):
        self.root = root
        self.package = package
        self.worker_result = queue.Queue()
        self.probe_result = queue.Queue()
        self.probe_seq = 0
        self.probe_done_seq = 0
        self.probe_after_id = None
        self.busy = False
        self.last_info = {
            'level': 'neutral',
            'headline': 'Select your IL-2 1946 folder',
            'detail': '',
            'can_install': False,
            'can_jsgme': False,
            'can_restore': False,
            'can_log': False,
        }
        self.feedback_override = None

        root.title(TITLE)
        root.configure(bg=BG)
        root.resizable(True, False)
        root.minsize(560, 0)
        root.protocol('WM_DELETE_WINDOW', self.close)

        self._configure_styles()

        self.directory = tk.StringVar(value=default_game_directory())
        self.headline = tk.StringVar()
        self.detail = tk.StringVar()

        main = ttk.Frame(root, padding=(20, 18, 20, 16), style='App.TFrame')
        main.pack(expand=True, fill='both')

        # Header
        version = installer.read_report(package)['version']
        ttk.Label(main, text=f'HDR Hybrid Clouds v{version}', style='Title.TLabel').pack(anchor='w')
        ttk.Label(main, text='Volumetric & cirrus clouds for IL-2 1946 (IL2GE)',
                  style='Subtitle.TLabel').pack(anchor='w', pady=(2, 14))

        # Game directory input
        ttk.Label(main, text='Game folder (containing il2fb.exe)', style='Field.TLabel').pack(anchor='w')
        row = ttk.Frame(main, style='App.TFrame')
        row.pack(fill='x', pady=(4, 12))
        self.entry = ttk.Entry(row, textvariable=self.directory, font=('Segoe UI', 9))
        self.entry.pack(side='left', expand=True, fill='x', padx=(0, 8), ipady=2)
        self.bind_clipboard(self.entry)
        self.browse_btn = ttk.Button(row, text='Browse…', command=self.browse)
        self.browse_btn.pack(side='left')

        # Status card (auto-detects IL2GE + JSGME without a separate Check button)
        card = tk.Frame(main, bg=CARD_BG, highlightthickness=1,
                        highlightbackground=CARD_BORDER, bd=0, padx=12, pady=10)
        card.pack(fill='x', pady=(0, 14))
        top_status = tk.Frame(card, bg=CARD_BG)
        top_status.pack(fill='x')
        self.dot = tk.Label(top_status, text='●', bg=CARD_BG, fg=DOT_COLORS['neutral'],
                            font=('Segoe UI', 10))
        self.dot.pack(side='left', padx=(0, 7))
        tk.Label(top_status, textvariable=self.headline, bg=CARD_BG, fg=TEXT,
                 font=('Segoe UI', 9, 'bold'), anchor='w').pack(side='left', fill='x', expand=True)
        detail_lbl = tk.Label(card, textvariable=self.detail, bg=CARD_BG, fg=MUTED,
                              font=('Segoe UI', 9), anchor='w', justify='left',
                              wraplength=490)
        detail_lbl.pack(fill='x', pady=(4, 0))
        card.bind('<Configure>', lambda e: detail_lbl.configure(wraplength=max(260, e.width - 28)))

        # Primary action row (2 clear buttons)
        actions = ttk.Frame(main, style='App.TFrame')
        actions.pack(fill='x')
        self.install_btn = ttk.Button(actions, text='Install to JSGME', style='Primary.TButton',
                                      command=lambda: self.run('jsgme'))
        self.install_btn.pack(side='left', padx=(0, 8))
        self.jsgme_btn = ttk.Button(actions, text='Open JSGME', command=self.open_jsgme)
        self.jsgme_btn.pack(side='left')

        # Footer utilities
        ttk.Separator(main, orient='horizontal').pack(fill='x', pady=(14, 10))
        footer = ttk.Frame(main, style='App.TFrame')
        footer.pack(fill='x')
        self.restore_btn = ttk.Button(footer, text='Restore IL2GE', command=lambda: self.run('restore'))
        self.restore_btn.pack(side='left')
        self.log_btn = ttk.Button(footer, text='Open Log', command=self.open_log)
        self.log_btn.pack(side='right')
        self.readme_btn = ttk.Button(footer, text='README', command=self.open_readme)
        self.readme_btn.pack(side='right', padx=(0, 8))

        self.directory.trace_add('write', lambda *_: self.schedule_refresh(120))
        self.schedule_refresh(0)
        self.root.after(80, self.poll_probe)

        self.entry.focus_set()
        if self.directory.get():
            self.entry.selection_range(0, 'end')
            self.entry.icursor('end')

    def _configure_styles(self):
        style = ttk.Style(self.root)
        for preferred in ('vista', 'xpnative', 'winnative', 'clam'):
            if preferred in style.theme_names():
                style.theme_use(preferred)
                break
        style.configure('App.TFrame', background=BG)
        style.configure('Title.TLabel', background=BG, foreground=TEXT, font=('Segoe UI', 15, 'bold'))
        style.configure('Subtitle.TLabel', background=BG, foreground=MUTED, font=('Segoe UI', 9))
        style.configure('Field.TLabel', background=BG, foreground=TEXT, font=('Segoe UI', 9))
        style.configure('TButton', font=('Segoe UI', 9), padding=(10, 4))
        style.configure('Primary.TButton', font=('Segoe UI', 9, 'bold'), padding=(14, 5))

    def bind_clipboard(self, entry):
        # On Windows, Tkinter's built-in <Control-v>/<Control-c>/<Control-x>/<Control-a>
        # bindings only match Latin keysyms and fail under non-Latin keyboard layouts.
        # Handle physical Windows virtual keycodes (V=86, C=67, X=88, A=65) directly.
        def on_ctrl_key(event):
            if self.busy:
                return 'break'
            code = getattr(event, 'keycode', 0)
            keysym = getattr(event, 'keysym', '')
            if code == 86 or keysym in ('v', 'V', 'Cyrillic_em', 'Cyrillic_EM'):
                self.paste_into_entry()
                return 'break'
            if code == 67 or keysym in ('c', 'C', 'Cyrillic_es', 'Cyrillic_ES'):
                entry.event_generate('<<Copy>>')
                return 'break'
            if code == 88 or keysym in ('x', 'X', 'Cyrillic_che', 'Cyrillic_CHE'):
                entry.event_generate('<<Cut>>')
                return 'break'
            if code == 65 or keysym in ('a', 'A', 'Cyrillic_ef', 'Cyrillic_EF'):
                entry.selection_range(0, 'end')
                entry.icursor('end')
                return 'break'
            return None

        self._on_ctrl_key = on_ctrl_key
        entry.bind('<Control-KeyPress>', on_ctrl_key)
        entry.bind('<Shift-Insert>', lambda _e: (self.paste_into_entry(), 'break')[1])
        entry.bind('<<Paste>>', lambda _e: (self.paste_into_entry(), 'break')[1])

        def on_root_ctrl_key(event):
            if self.busy or self.root.focus_get() is entry:
                return None
            code = getattr(event, 'keycode', 0)
            keysym = getattr(event, 'keysym', '')
            if code == 86 or keysym in ('v', 'V', 'Cyrillic_em', 'Cyrillic_EM'):
                entry.focus_set()
                entry.selection_range(0, 'end')
                self.paste_into_entry()
                return 'break'
            return None

        self._on_root_ctrl_key = on_root_ctrl_key
        self.root.bind('<Control-KeyPress>', on_root_ctrl_key)

        menu = tk.Menu(entry, tearoff=0)
        menu.add_command(label='Paste', command=self.paste_into_entry)
        menu.add_command(label='Copy', command=lambda: entry.event_generate('<<Copy>>'))
        menu.add_command(label='Cut', command=lambda: entry.event_generate('<<Cut>>'))
        menu.add_separator()
        menu.add_command(label='Select All', command=lambda: (entry.selection_range(0, 'end'), entry.icursor('end')))
        self.entry_menu = menu

        def show_menu(event):
            if self.busy:
                return 'break'
            entry.focus_set()
            menu.tk_popup(event.x_root, event.y_root)
            return 'break'

        entry.bind('<Button-3>', show_menu)

    def paste_into_entry(self):
        if self.busy:
            return
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            return
        text = text.replace('\r', '').replace('\n', '').strip().strip('"')
        if not text:
            return
        entry = self.entry
        if entry.selection_present():
            entry.delete('sel.first', 'sel.last')
        entry.insert('insert', text)
        self.feedback_override = None

    def game(self):
        text = self.directory.get().strip().strip('"')
        return Path(text).resolve() if text else None

    def schedule_refresh(self, delay_ms=0):
        self.feedback_override = None
        if self.probe_after_id is not None:
            try:
                self.root.after_cancel(self.probe_after_id)
            except tk.TclError:
                pass
            self.probe_after_id = None
        if delay_ms <= 0:
            self.refresh()
        else:
            self.probe_after_id = self.root.after(delay_ms, self.refresh)

    def refresh(self):
        self.probe_after_id = None
        self.probe_seq += 1
        seq = self.probe_seq
        try:
            game = self.game()
        except (OSError, ValueError):
            self._apply_info({
                'level': 'error',
                'headline': 'Invalid folder path',
                'detail': 'Check the path and select your IL-2 1946 folder.',
                'can_install': False,
                'can_jsgme': False,
                'can_restore': False,
                'can_log': False,
            })
            return

        if not game or not (game / 'il2fb.exe').is_file():
            self.probe_done_seq = seq
            self._apply_info(inspect_game(None, self.package))
            return

        if not self.busy and not self.headline.get():
            self.headline.set('Checking folder…')

        def probe():
            try:
                info = inspect_game(game, self.package)
            except Exception as error:
                info = {
                    'level': 'error',
                    'headline': 'Could not read game folder',
                    'detail': local_error(error).splitlines()[0],
                    'can_install': False,
                    'can_jsgme': False,
                    'can_restore': False,
                    'can_log': False,
                }
            self.probe_result.put((seq, info))

        threading.Thread(target=probe, daemon=True).start()

    def poll_probe(self):
        latest = None
        while True:
            try:
                latest = self.probe_result.get_nowait()
            except queue.Empty:
                break
        if latest is not None:
            seq, info = latest
            if seq == self.probe_seq:
                self.probe_done_seq = seq
                self._apply_info(info)
        try:
            self.root.after(80, self.poll_probe)
        except tk.TclError:
            pass

    def _set_enabled(self, widget, enabled):
        widget.state(['!disabled'] if (enabled and not self.busy) else ['disabled'])

    def _apply_info(self, info):
        self.last_info = info
        if not self.busy:
            self.dot.configure(fg=DOT_COLORS.get(info['level'], DOT_COLORS['neutral']))
            self.headline.set(info['headline'])
            self.detail.set(self.feedback_override or info['detail'])
        self._sync_controls()

    def _sync_controls(self):
        info = self.last_info
        self.install_btn.configure(text=info.get('install_label', 'Install to JSGME'))
        self._set_enabled(self.entry, True)
        self._set_enabled(self.browse_btn, True)
        self._set_enabled(self.install_btn, info['can_install'])
        self._set_enabled(self.jsgme_btn, info['can_jsgme'])
        self._set_enabled(self.restore_btn, info['can_restore'])
        self._set_enabled(self.log_btn, info['can_log'])
        self._set_enabled(self.readme_btn, True)

    def browse(self):
        selected = filedialog.askdirectory(parent=self.root, initialdir=self.directory.get() or None)
        if selected:
            self.feedback_override = None
            self.directory.set(selected)
            self.schedule_refresh(0)

    def open_jsgme(self):
        try:
            game = self.game()
            jsgme = game / 'JSGME.exe' if game else None
            if not game or not jsgme.is_file():
                raise ValueError('JSGME.exe was not found in this folder.')
            installer.require_closed()
            if sys.platform == 'win32':
                # Use ShellExecuteW so Windows handles UAC elevation cleanly
                # instead of failing with WinError 740 on elevated JSGME.exe.
                ret = ctypes.windll.shell32.ShellExecuteW(
                    None, 'open', str(jsgme), None, str(game), 1
                )
                if ret <= 32:
                    if ret == 5:  # User cancelled UAC elevation prompt
                        return
                    raise OSError(f'Could not launch JSGME.exe (Windows ShellExecute error {ret}).')
            else:
                subprocess.Popen([str(jsgme)], cwd=game)
        except (OSError, ValueError) as error:
            messagebox.showerror(TITLE, local_error(error), parent=self.root)
        else:
            self.root.after(1000, self.watch_jsgme)

    def watch_jsgme(self):
        self.refresh()
        self.root.bind('<FocusIn>', self.refresh_on_focus)

    def refresh_on_focus(self, _event):
        self.root.unbind('<FocusIn>')
        self.refresh()

    def open_readme(self):
        self.open_text(self.package / 'README.txt')

    def open_log(self):
        try:
            game = self.game()
            if not game:
                raise ValueError('Select your game folder first.')
            log = game / 'il2ge/hdr-hybrid-clouds.log'
            if not log.is_file():
                log = game / 'il2ge.log'
            if not log.is_file():
                raise ValueError('No log was found. Launch IL-2 at least once first.')
        except (OSError, ValueError) as error:
            messagebox.showerror(TITLE, local_error(error), parent=self.root)
        else:
            self.open_text(log)

    def open_text(self, path):
        try:
            subprocess.Popen(['notepad.exe', str(path)])
        except OSError as error:
            messagebox.showerror(TITLE, local_error(error), parent=self.root)

    def run(self, action):
        try:
            game = self.game()
            if not game:
                raise ValueError('Select your game folder first.')
        except (OSError, ValueError) as error:
            messagebox.showerror(TITLE, local_error(error), parent=self.root)
            return
        if action == 'restore' and not messagebox.askyesno(
                TITLE, 'Restore original IL2GE files and materials from backup?', parent=self.root):
            return
        self.busy = True
        self.feedback_override = None
        self._sync_controls()
        self.dot.configure(fg=DOT_COLORS['neutral'])
        label = self.last_info.get('install_label', 'Install to JSGME')
        self.headline.set('Restoring IL2GE…' if action == 'restore'
                          else ('Updating mod…' if 'Update' in label or 'Reinstall' in label else 'Installing to JSGME…'))
        self.detail.set('Verifying files and updating backup…')

        def task():
            try:
                self.worker_result.put((True, operation(game, self.package, action)))
            except Exception as error:
                self.worker_result.put((False, local_error(error)))

        threading.Thread(target=task, daemon=True).start()
        self.root.after(80, self.finish)

    def finish(self):
        try:
            success, text = self.worker_result.get_nowait()
        except queue.Empty:
            self.root.after(80, self.finish)
            return
        self.busy = False
        self.feedback_override = text if success else None
        self.refresh()
        self._sync_controls()
        if not success:
            messagebox.showerror(TITLE, text, parent=self.root)

    def close(self):
        if not self.busy:
            self.root.destroy()


if __name__ == '__main__':
    enable_dpi_awareness()
    package = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent)) / 'payload'
    root = tk.Tk()
    SetupWindow(root, package)
    root.mainloop()
