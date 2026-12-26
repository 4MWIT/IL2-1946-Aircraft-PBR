"""Prepare supported IL2GE builds for HDR Hybrid Clouds (setup.py inside the ZIP)."""
from argparse import ArgumentParser
import ctypes
from ctypes import wintypes
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import struct
from tempfile import NamedTemporaryFile, TemporaryDirectory

MOD = Path('jsgmemods/HDR Hybrid Clouds')
ACTIVE = Path('il2ge/addons/hdr-hybrid-clouds/active.txt')
DLLS = ('il2ge.dll', 'il2ge/lib/il2ge.dll')
PORTABLE_BACKUP = Path('il2ge/backups/hdr-hybrid-portable')
HOST = {
    *DLLS,
    *('#UP#/! ! ! Clouds Natural/Effects/Clouds/' + name
      for name in ('CloBoard.mat', 'Cloud.mat', 'Cloud4x4.mat')),
}
DIRECT_MARK = b'IL2GE-HDR-HYBRID-CLOUDS-1\nsimple-installer\n'
PROXY_MARKER_UTF16 = 'hdr-clouds-overlay.dll'.encode('utf-16le')
LEGACY_PROXY_MARKERS_UTF16 = (
    PROXY_MARKER_UTF16,
    'hdr-cloud-renderer.dll'.encode('utf-16le'),
)
REQUIRED_IL2GE_EXPORTS = frozenset({
    'Init',
    'UpdateConfig',
    'Java_com_maddox_il2ge_GraphicsExtenderJNI_getInterfaceVersion',
    'Java_com_maddox_il2ge_GraphicsExtenderJNI_getNumCommandNames',
    'Java_com_maddox_il2ge_GraphicsExtenderJNI_getCommandName',
    'Java_com_maddox_il2ge_GraphicsExtenderJNI_getCommandDisplayText',
    'Java_com_maddox_il2ge_GraphicsExtenderJNI_isDebugCommand',
    'Java_com_maddox_il2ge_GraphicsExtenderJNI_executeCommand',
    'Java_com_maddox_il2ge_GraphicsExtenderJNI_showMenu',
    'Java_com_maddox_il2ge_GraphicsExtenderJNI_handleKey',
})
JNI_PREFIX = 'Java_com_maddox_il2ge_GraphicsExtenderJNI_'
INDEXED_IL2GE_EXPORTS = {'Init', 'UpdateConfig'} | {
    JNI_PREFIX + suffix for suffix in (
        'getInterfaceVersion@8', 'getCommandCount@8', 'getCommandName@12',
        'getCommandDisplayText@12', 'isDebugCommand@12', 'executeCommand@12',
        'showMenu@12', 'handleKey@28',
    )
}


def pe32_exports(data):
    """Return exported symbol names from a 32-bit PE DLL, or None if invalid."""
    if len(data) < 0x40 or data[:2] != b'MZ':
        return None
    pe_off = struct.unpack_from('<I', data, 0x3C)[0]
    if pe_off + 24 > len(data) or data[pe_off:pe_off + 4] != b'PE\0\0':
        return None
    machine, num_sections, _, _, _, opt_size, characteristics = struct.unpack_from('<HHIIIHH', data, pe_off + 4)
    if machine != 0x014C or opt_size < 104 or not characteristics & 0x2000:  # IMAGE_FILE_DLL
        return None
    opt_off = pe_off + 24
    if opt_off + opt_size > len(data):
        return None
    magic = struct.unpack_from('<H', data, opt_off)[0]
    if magic != 0x010B:  # PE32
        return None
    export_rva, export_size = struct.unpack_from('<II', data, opt_off + 96)
    if export_rva == 0 or export_size == 0:
        return set()
    sec_off = opt_off + opt_size
    if sec_off + num_sections * 40 > len(data):
        return None
    sections = []
    for i in range(num_sections):
        off = sec_off + i * 40
        vsize, vaddr, raw_size, raw_ptr = struct.unpack_from('<IIII', data, off + 8)
        sections.append((vaddr, max(vsize, raw_size), raw_ptr, raw_size))

    def rva_to_off(rva):
        for vaddr, span, raw_ptr, raw_size in sections:
            if vaddr <= rva < vaddr + span:
                delta = rva - vaddr
                return raw_ptr + delta if delta < raw_size else None
        return None

    exp_off = rva_to_off(export_rva)
    if exp_off is None or exp_off + 40 > len(data):
        return None
    num_names = struct.unpack_from('<I', data, exp_off + 24)[0]
    names_rva = struct.unpack_from('<I', data, exp_off + 32)[0]
    names_off = rva_to_off(names_rva)
    if names_off is None or names_off + num_names * 4 > len(data):
        return None
    names = set()
    for i in range(min(num_names, 4096)):
        name_rva = struct.unpack_from('<I', data, names_off + i * 4)[0]
        name_off = rva_to_off(name_rva)
        if name_off is None:
            continue
        end = data.find(b'\0', name_off, min(len(data), name_off + 256))
        if end > name_off:
            names.add(data[name_off:end].decode('ascii', errors='ignore'))
    return names


def is_portable_proxy_file(path):
    if not path.is_file():
        return False
    try:
        data = path.read_bytes()
    except OSError:
        return False
    return any(m in data for m in LEGACY_PROXY_MARKERS_UTF16) and has_il2ge_abi_bytes(data)


def has_il2ge_abi_bytes(data):
    exports = pe32_exports(data)
    return exports is not None and (REQUIRED_IL2GE_EXPORTS <= exports or INDEXED_IL2GE_EXPORTS <= exports)


def has_il2ge_abi(path):
    if not path.is_file():
        return False
    try:
        data = path.read_bytes()
    except OSError:
        return False
    if any(m in data for m in LEGACY_PROXY_MARKERS_UTF16):
        return False
    return has_il2ge_abi_bytes(data)


def running_programs():
    class Entry(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('usage', wintypes.DWORD),
                    ('pid', wintypes.DWORD), ('heap', ctypes.c_size_t),
                    ('module', wintypes.DWORD), ('threads', wintypes.DWORD),
                    ('parent', wintypes.DWORD), ('priority', wintypes.LONG),
                    ('flags', wintypes.DWORD), ('exe', wintypes.WCHAR * 260)]
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateToolhelp32Snapshot(2, 0)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = Entry()
        entry.size = ctypes.sizeof(entry)
        if not kernel.Process32FirstW(handle, ctypes.byref(entry)):
            raise ctypes.WinError(ctypes.get_last_error())
        programs = set()
        while True:
            programs.add(entry.exe.lower())
            if not kernel.Process32NextW(handle, ctypes.byref(entry)):
                return programs
    finally:
        kernel.CloseHandle(handle)


def require_closed():
    if running_programs() & {'il2fb.exe', 'il2.exe', 'jsgme.exe'}:
        raise ValueError('Close IL-2 and JSGME before preparing the host')


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def check_files(root, expected):
    for name, digest in expected.items():
        if file_hash(root / name) != digest:
            raise ValueError(f'Unexpected file version: {root / name}')


def check_mod_tree(root, expected):
    actual = {path.relative_to(root).as_posix() for path in root.rglob('*') if path.is_file()}
    if actual != expected.keys():
        raise ValueError(f'Unexpected addon files in {root}')
    check_files(root, expected)


def is_clean_addon_mod_tree(root):
    """Return True if an existing JSGME mod folder contains only our addon tree (safe to upgrade)."""
    prefix = ACTIVE.parent.as_posix() + '/'
    files = [path.relative_to(root).as_posix() for path in root.rglob('*') if path.is_file()]
    return bool(files) and ACTIVE.as_posix() in files and all(name.startswith(prefix) for name in files)


def resolve_blob(package, fallback, name, digest):
    blobs = package / 'blobs'
    if blobs.is_dir():
        return blobs / digest
    return fallback / name


def check_package_files(package, fallback, expected):
    blobs = package / 'blobs'
    if blobs.is_dir():
        for name, digest in expected.items():
            if digest is not None and file_hash(blobs / digest) != digest:
                raise ValueError(f'Unexpected package blob for {name}')
    else:
        check_files(fallback, expected)


def stage_from_package(package, fallback, expected, target):
    blobs = package / 'blobs'
    if blobs.is_dir():
        for name, digest in expected.items():
            if digest is None:
                continue
            dst = target / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(blobs / digest, dst)
    else:
        shutil.copytree(fallback, target)


def copy_atomic(source, target, digest):
    with NamedTemporaryFile(dir=target.parent, delete=False) as out:
        tmp = Path(out.name)
    try:
        shutil.copyfile(source, tmp)
        check_files(tmp.parent, {tmp.name: digest})
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def update(game, source, rollback, before, after):
    check_files(source, after)
    check_files(rollback, before)
    check_files(game, before)
    copied = []
    try:
        for name, digest in after.items():
            if digest is None:
                (game / name).unlink()
            else:
                copy_atomic(source / name, game / name, digest)
            copied.append(name)
        check_files(game, after)
    except Exception:
        for name in reversed(copied):
            if before[name] is None:
                (game / name).unlink()
            else:
                copy_atomic(rollback / name, game / name, before[name])
        raise


def activation(game):
    try:
        marker = (game / ACTIVE).read_bytes()
    except FileNotFoundError:
        return None
    return 'simple' if marker == DIRECT_MARK else 'jsgme'


def read_report(package):
    report = json.loads((package / 'manifest.json').read_text(encoding='utf-8'))
    if 'host' in report and report['host'] is not None:
        if set(report['host']) != HOST:
            raise ValueError('Unexpected host manifest targets')
    elif 'portable' not in report:
        raise ValueError('Manifest has neither host nor portable targets')
    if 'portable' in report:
        prefix = ACTIVE.parent.as_posix() + '/'
        names = report['portable']['addon']
        if ACTIVE.as_posix() not in names or any(
                not name.startswith(prefix) or '\\' in name or ':' in name or '..' in Path(name).parts
                for name in names):
            raise ValueError('Unexpected portable addon targets')
    return report


def jsgme_mod_folder(game):
    # Read only JSGME's mod-folder setting, not any other manager state.
    ini = game / 'JSGME.ini'
    folder = 'jsgmemods'
    if ini.is_file():
        for line in ini.read_text(encoding='mbcs' if os.name == 'nt' else 'utf-8', errors='replace').splitlines():
            key, _, value = line.partition('=')
            if key.strip().lower() == 'name' and value.strip():
                folder = value.strip()
                break
    path = Path(folder)
    if path.anchor or len(path.parts) != 1 or folder in ('.', '..'):
        raise ValueError(f'Unsupported JSGME mod folder: {folder}')
    return game / path / MOD.name


def _portable_label(digest, dll_path, known):
    if digest in known:
        return known[digest]
    if has_il2ge_abi(dll_path):
        return 'IL2GE (Compatible ABI)'
    return None


def match_profile(game, report):
    portable = report.get('portable')
    host = report.get('host')
    if portable is None:
        return 'remaster', 'Remaster', None
    actual = {name: file_hash(game / name) for name in DLLS}
    if host is not None and any(all(actual[name] == host[name][state] for name in DLLS) for state in ('before', 'after')):
        return 'remaster', 'Remaster', None
    backup_meta = game / PORTABLE_BACKUP / 'original.json'
    is_current_proxy = set(actual.values()) == {portable['proxy']}
    is_prev_proxy = (not is_current_proxy and backup_meta.is_file()
                     and actual[DLLS[0]] is not None and actual[DLLS[0]] == actual[DLLS[1]]
                     and is_portable_proxy_file(game / DLLS[1]))
    if is_current_proxy or is_prev_proxy:
        saved = json.loads(backup_meta.read_text(encoding='utf-8'))
        before = saved['before']
        if set(before) != set(DLLS) or before[DLLS[1]] is None or before[DLLS[0]] not in (None, before[DLLS[1]]):
            raise ValueError('Unexpected portable backup metadata')
        check_files(game / PORTABLE_BACKUP, {**before, 'original-il2ge.dll': before[DLLS[1]]})
        label = _portable_label(before[DLLS[1]], game / PORTABLE_BACKUP / 'original-il2ge.dll', portable['known'])
        if label is None:
            raise ValueError('Unexpected portable backup metadata')
        return 'portable', label, before
    before = dict(actual)
    # If another mod overwrote only root il2ge.dll (leaving old proxy in il2ge/lib/il2ge.dll)
    # or only il2ge/lib/il2ge.dll, prefer whichever side is the non-proxy IL2GE build.
    if before[DLLS[0]] and is_portable_proxy_file(game / DLLS[1]) and not is_portable_proxy_file(game / DLLS[0]):
        before[DLLS[1]] = before[DLLS[0]]
    elif before[DLLS[1]] and before[DLLS[0]] and is_portable_proxy_file(game / DLLS[0]) and not is_portable_proxy_file(game / DLLS[1]):
        before[DLLS[0]] = before[DLLS[1]]
    primary = before[DLLS[1]] or before[DLLS[0]]
    if primary is not None and before[DLLS[0]] in (None, primary) and before[DLLS[1]] in (None, primary):
        src_path = game / DLLS[1] if file_hash(game / DLLS[1]) == primary else game / DLLS[0]
        label = _portable_label(primary, src_path, portable['known'])
        if label is not None:
            before[DLLS[1]] = primary
            return 'portable', label, before
    if not any(actual.values()):
        raise ValueError('IL2GE not installed')
    raise ValueError('Unsupported IL2GE build: ' + ', '.join(f'{name}: {value or "missing"}'
                                                             for name, value in actual.items()))


def is_portable_active_up_to_date(game, package):
    """Return True if the active portable addon, JSGME mod tree, and proxy all match package."""
    try:
        report = read_report(package)
        portable = report.get('portable')
        if not portable:
            return False
        hashes = portable['addon']
        if any(file_hash(game / name) != portable['proxy'] for name in DLLS):
            return False
        mod = jsgme_mod_folder(game)
        if not mod.is_dir():
            return False
        check_mod_tree(mod, hashes)
        addon_dir = game / ACTIVE.parent
        if not addon_dir.is_dir():
            return False
        prefix = ACTIVE.parent.as_posix() + '/'
        actual_live = {
            prefix + p.relative_to(addon_dir).as_posix()
            for p in addon_dir.rglob('*') if p.is_file()
        }
        if actual_live != set(hashes.keys()):
            return False
        check_files(game, hashes)
        return True
    except (OSError, ValueError, KeyError):
        return False


def _replace_directory_atomic(staged, target):
    """Atomically replace target directory with staged directory (both on same volume)."""
    if target.exists():
        old = staged.parent / (target.name + '-old')
        target.rename(old)
        try:
            staged.rename(target)
        except Exception:
            old.rename(target)
            raise
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        staged.rename(target)


def setup_portable(game, package, action, report, before):
    after = dict.fromkeys(DLLS, report['proxy'])
    backup = game / PORTABLE_BACKUP
    hashes = report['addon']
    actual = {name: file_hash(game / name) for name in DLLS}
    prepared = all(actual[name] == value for name, value in after.items())
    prev_proxy_active = (not prepared and backup.is_dir()
                         and actual[DLLS[0]] is not None and actual[DLLS[0]] == actual[DLLS[1]]
                         and is_portable_proxy_file(game / DLLS[1]))
    live_active = activation(game) == 'jsgme'
    if action == 'verify':
        check_files(game, {**after, **(hashes if activation(game) else {})})
        print('Verified portable IL2GE host')
        return

    if action == 'restore' and not (prepared or prev_proxy_active):
        raise ValueError('Portable IL2GE host is not prepared')
    if action == 'prepare':
        # All portable resources, including the renderer DLL, live inside the
        # overlay's private directory. Do not overwrite other IL2GE files.
        addon_dir = game / ACTIVE.parent
        if not live_active and addon_dir.exists():
            # Clean inert leftovers from an earlier in-place upgrade after JSGME disable.
            shutil.rmtree(addon_dir)
        mod = jsgme_mod_folder(game)
        source = package / 'portable' / MOD
        if (package / 'blobs').is_dir():
            check_package_files(package, source, hashes)
        else:
            check_mod_tree(source, hashes)
        if mod.exists():
            try:
                check_mod_tree(mod, hashes)
                mod_up_to_date = True
            except ValueError:
                if not is_clean_addon_mod_tree(mod):
                    raise
                mod_up_to_date = False
        else:
            mod_up_to_date = False
    check_package_files(package, package / 'portable', {'proxy.dll': report['proxy']})
    if prev_proxy_active:
        current_dll_state = actual
    else:
        current_dll_state = actual if not prepared else after
        if prepared:
            check_files(game, current_dll_state)

    if not prepared and not prev_proxy_active:
        backup.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix='hdr-backup-', dir=backup.parent) as temp:
            staged = Path(temp) / 'backup'
            (staged / 'il2ge/lib').mkdir(parents=True)
            for name, value in before.items():
                if value is not None:
                    src = game / name if file_hash(game / name) == value else (game / DLLS[0] if file_hash(game / DLLS[0]) == value else game / DLLS[1])
                    shutil.copy2(src, staged / name)
            orig_src = game / DLLS[1] if file_hash(game / DLLS[1]) == before[DLLS[1]] else game / DLLS[0]
            shutil.copy2(orig_src, staged / 'original-il2ge.dll')
            (staged / 'original.json').write_text(json.dumps({'before': before}), encoding='utf-8')
            check_files(staged, {**before, 'original-il2ge.dll': before[DLLS[1]]})
            _replace_directory_atomic(staged, backup)
    check_files(backup, {**before, 'original-il2ge.dll': before[DLLS[1]]})
    if json.loads((backup / 'original.json').read_text(encoding='utf-8')) != {'before': before}:
        raise ValueError('Unexpected portable backup metadata')

    if action == 'prepare' and not mod_up_to_date:
        mod.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix='hdr-stage-', dir=mod.parent.parent) as temp:
            staged = Path(temp) / mod.name
            stage_from_package(package, source, hashes, staged)
            check_mod_tree(staged, hashes)
            _replace_directory_atomic(staged, mod)

    if action == 'prepare' and live_active:
        # Update the live active addon tree inside our private directory atomically
        # so users upgrading an active JSGME install get new shaders/DLL immediately.
        addon_dir = game / ACTIVE.parent
        addon_dir.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix='hdr-live-', dir=addon_dir.parent) as temp:
            staged_root = Path(temp) / 'root'
            stage_from_package(package, source, hashes, staged_root)
            check_mod_tree(staged_root, hashes)
            _replace_directory_atomic(staged_root / ACTIVE.parent, addon_dir)

    if prepared and action == 'prepare':
        return
    proxy_src = resolve_blob(package, package / 'portable', 'proxy.dll', report['proxy'])
    with TemporaryDirectory(prefix='hdr-bridge-', dir=backup.parent) as temp:
        payload = Path(temp) / 'new'
        prev_save = Path(temp) / 'prev'
        (payload / 'il2ge/lib').mkdir(parents=True)
        for name in after:
            shutil.copyfile(proxy_src, payload / name)
        if action == 'restore':
            if prev_proxy_active or current_dll_state != before:
                (prev_save / 'il2ge/lib').mkdir(parents=True)
                for name in DLLS:
                    if current_dll_state.get(name):
                        shutil.copyfile(game / name, prev_save / name)
                update(game, backup, prev_save, current_dll_state, before)
            else:
                update(game, backup, payload, after, before)
        else:
            if prev_proxy_active or current_dll_state != before:
                (prev_save / 'il2ge/lib').mkdir(parents=True)
                for name in DLLS:
                    if current_dll_state.get(name):
                        shutil.copyfile(game / name, prev_save / name)
                update(game, payload, prev_save, current_dll_state, after)
            else:
                update(game, payload, backup, before, after)


def setup(game, package, action):
    if not (game / 'il2fb.exe').is_file():
        raise ValueError(f'Expected IL-2: {game}')
    if action == 'prepare' and not (game / 'JSGME.exe').is_file():
        raise ValueError(f'JSGME.exe not found: {game}')
    report = read_report(package)
    mode = activation(game)
    if mode == 'simple':
        raise ValueError('Disable the addon with its previous installer first')
    profile, label, portable_before = match_profile(game, report)
    if mode and action not in ('verify', 'check'):
        if not (profile == 'portable' and action == 'prepare' and mode == 'jsgme'):
            raise ValueError('Disable HDR Hybrid Clouds in JSGME first')
    if profile == 'portable':
        if action != 'check':
            setup_portable(game, package, action, report['portable'], portable_before)
        return label
    before = {name: info['before'] for name, info in report['host'].items()}
    after = {name: info['after'] for name, info in report['host'].items()}
    backup = game / 'il2ge/backups/before-hdr-cloud-host'
    payload = package / 'host/payload'

    if action == 'check':
        check_files(game, report['shared'])
        for name in DLLS:
            if file_hash(game / name) not in (before[name], after[name]):
                raise ValueError(f'Unexpected file version: {game / name}')
        if not mode:
            for name in HOST - set(DLLS):
                if file_hash(game / name) not in (before[name], after[name]):
                    raise ValueError(f'Unexpected file version: {game / name}')
        return label
    if action == 'verify':
        check_files(game, report['shared'])
        active = report['addon'] if mode else {}
        check_files(game, {**after, **active})
        check_files(backup, before)
        print('Verified cloud host; addon is ' + ('active' if (game / ACTIVE).exists() else 'inactive'))
        return label
    check_package_files(package, payload, after)
    if action == 'restore':
        if (package / 'blobs').is_dir():
            with TemporaryDirectory(prefix='hdr-host-', dir=backup.parent) as temp:
                host_stage = Path(temp)
                stage_from_package(package, payload, after, host_stage)
                update(game, backup, host_stage, after, before)
        else:
            update(game, backup, payload, after, before)
        print(f'Restored original Remaster files from {backup}')
        return label

    hashes = report['addon']
    check_files(game, report['shared'])
    check_files(game, {name: None for name in hashes if name not in HOST})
    source_mod = package / MOD
    if (package / 'blobs').is_dir():
        check_package_files(package, source_mod, hashes)
    else:
        check_mod_tree(source_mod, hashes)
    target_mod = jsgme_mod_folder(game)
    if target_mod.exists():
        check_mod_tree(target_mod, hashes)
    prepared = all(file_hash(game / name) == digest for name, digest in after.items())
    if prepared:
        check_files(backup, before)
    else:
        check_files(game, before)
        if not backup.exists():
            backup.mkdir(parents=True)
            for name in before:
                target = backup / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(game / name, target)

    if not target_mod.exists():
        target_mod.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix='hdr-stage-', dir=target_mod.parent.parent) as temp:
            staged = Path(temp) / target_mod.name
            stage_from_package(package, source_mod, hashes, staged)
            check_mod_tree(staged, hashes)
            staged.rename(target_mod)
    check_mod_tree(target_mod, hashes)
    if not prepared:
        if (package / 'blobs').is_dir():
            with TemporaryDirectory(prefix='hdr-host-', dir=backup.parent) as temp:
                host_stage = Path(temp)
                stage_from_package(package, payload, after, host_stage)
                update(game, host_stage, backup, before, after)
        else:
            update(game, payload, backup, before, after)
    print(f'Prepared IL2GE host. Activate "{MOD.name}" in JSGME and restart the game.')
    print(f'Backup: {backup}')
    return label


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('check', 'prepare', 'verify', 'restore'))
    parser.add_argument('--game', type=Path, required=True, help='Directory containing il2fb.exe and JSGME.exe')
    args = parser.parse_args()
    try:
        if args.action in ('prepare', 'restore'):
            require_closed()
        profile = setup(args.game.resolve(), Path(__file__).resolve().parent, args.action)
        print(f'IL2GE profile: {profile}')
    except (OSError, ValueError) as exc:
        parser.exit(1, f'{exc}\n')
