"""Build and package the standalone Aircraft PBR add-on for Windows and JSGME."""
from argparse import ArgumentParser
from importlib.metadata import distribution
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from aircraft_pbr_jsgme import ADDON, DLL, INI, SHADER
from install_cloud_addon_host import file_hash, pe32_exports


TOOLS = Path(__file__).resolve().parent
ADDON_SOURCE = next(path for path in (TOOLS / 'aircraft-pbr-addon', TOOLS.parent / 'aircraft-pbr-addon')
                    if path.is_dir())
README = next((path for path in (TOOLS.parent / 'docs/engine/aircraft-pbr.md', TOOLS.parent / 'README.md')
               if path.is_file()))
REVISION = '586e606e025cc7c34a3ea8c354a810d3cc74a1ff'
PATCH = 'aircraft-pbr-586e606e.patch'
SETUP_NAME = 'IL2GE-Aircraft-PBR-Setup'
SOURCE_ZIP = 'IL2GE-Aircraft-PBR-source.zip'
ENGINES = {
    '77ab1c9c6ded4e29ff586c767e4f166dbef7de6f36ec1a4ae50e703d31740f4a': '0.1.0',
    '83899b3c3e88f6a7cc4b5b8a766ff3781ec6f52dc9ef401c95b4f5437057658e': '0.2.0',
    '3653eeeee4f4555afaf8c182f39223dcb569ba355844a0d840940a0278f5d08f': '0.3.0',
    '68bc451564e15045380b55a237255728ae5bb45b43622f513b95282b758217aa': '99f6f3d',
    '0c397b2ddb245e354ce01e84c7338d41c83531b849aa696082f05a61a3d01b7e': '99f6f3d',
    'a1d954649af3b512be913784b9b00bdbaa613ac41244f8e8c24de6c18ca33ff5': '1c47bf9',
    'cacbce2e87e7b95544b76d23b3213ed4e612bbd82b0544c48903aded9d22b83a': '1c47bf9',
    '971287a4821539f946ce7608883315bef57fbc6e30ec3d427f3c480ca93263be': '586e606e',
    'e04aa742ee8fa6f6cbdc52ec11e8d1df51e04175d731e749193b3a3dc3e20eca': '586e606e',
}
SELECTORS = ['5bf131c91f954dd4604c96329e5b0f7a3c46bc21b9589f8e9fd9c36a2d213cbc']
VIRTUAL_MACHINES = ['f177d01ba9a87648cd0ebd900197c5fa67be7e665a5f98a5ffa30e290adb6b4e']


def source_files(package, rules, patch, license_files):
    yield 'README.md', README.read_bytes()
    yield INI, rules
    yield PATCH, patch
    yield from license_files.items()
    for path in sorted(ADDON_SOURCE.iterdir()):
        if path.suffix in ('.cpp', '.h', '.glsl', '.py') and path.is_file():
            yield f'aircraft-pbr-addon/{path.name}', path.read_bytes()
    for name in ('aircraft_pbr_setup.py', 'aircraft_pbr_jsgme.py', 'cloud_addon_setup_gui.py',
                 'install_cloud_addon_host.py', 'build_aircraft_pbr_setup.py'):
        yield f'tools/{name}', (TOOLS / name).read_bytes()
    yield 'manifest.json', (package / 'manifest.json').read_bytes()


def build_payload(args, work):
    with ZipFile(args.patches) as patches:
        patch = patches.read(PATCH)
        license_files = {'LICENSE': patches.read('LICENSE'), 'COPYING': args.gpl.read_bytes()}
    tree = work / 'upstream'
    data = subprocess.check_output(['git', '-c', 'core.autocrlf=false', '-C', str(args.upstream), 'archive', REVISION])
    with tarfile.open(fileobj=BytesIO(data)) as archive:
        archive.extractall(tree, filter='data')
    subprocess.run(['git', '-c', 'core.autocrlf=false', 'apply', '--whitespace=error', '-'],
                   cwd=tree, input=patch, check=True)

    spec = spec_from_file_location('build_addon', ADDON_SOURCE / 'build_addon.py')
    builder = module_from_spec(spec)
    spec.loader.exec_module(builder)
    package = work / 'payload'
    addon = package / 'addon' / ADDON
    builder.build(addon, args.compiler, args.jdk, tree, tree / 'core_wrapper/core')
    runtime = package / 'addon'
    if pe32_exports((runtime / DLL).read_bytes()) != {'JVM_OnLoad'}:
        raise ValueError('Expected one 32-bit JVM add-on DLL with the JVM_OnLoad export.')

    rules = (args.rules or tree / 'pbr_aircraft_materials.ini').read_bytes().removeprefix(b'\xef\xbb\xbf')
    if b'[Aircraft PBR]' not in rules:
        rules = b'[Aircraft PBR]\r\nEnabled=1\r\n\r\n' + rules
    (runtime / INI).write_bytes(rules)
    report = {'version': builder.VERSION, 'engines': ENGINES,
              'selectors': SELECTORS, 'virtual_machines': VIRTUAL_MACHINES,
              'payload': {name: file_hash(runtime / name) for name in (DLL, INI, SHADER)}}
    (package / 'manifest.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    shutil.copyfile(README, package / 'README.md')

    source_zip = work / SOURCE_ZIP
    with ZipFile(source_zip, 'w', ZIP_DEFLATED, compresslevel=9) as archive:
        for name, content in source_files(package, (runtime / INI).read_bytes(), patch, license_files):
            archive.writestr(name, content)
    return package, source_zip


def package_setup(exe, source_zip, output, compiler_license):
    with ZipFile(output, 'w', ZIP_DEFLATED, compresslevel=9) as archive, ZipFile(source_zip) as source:
        archive.write(exe, exe.name, compress_type=ZIP_STORED)
        archive.write(README, 'README.md')
        for name in source.namelist():
            if name != 'README.md':
                archive.writestr(f'Source/{name}', source.read(name))
        archive.write(Path(sys.base_prefix) / 'LICENSE.txt', 'licenses/Python.txt')
        archive.write(Path(sys.base_prefix) / 'tcl/tk8.6/license.terms', 'licenses/Tk.txt')
        if compiler_license:
            archive.write(compiler_license, 'licenses/Compiler-Runtime.txt')
        pywin32 = distribution('pywin32')
        for name in ('win32/License.txt', 'win32com/License.txt', 'win32comext/License.txt'):
            archive.write(pywin32.locate_file(name), f'licenses/pywin32/{name}')
        pyinstaller = distribution('pyinstaller')
        for entry in pyinstaller.files:
            if entry.name == 'COPYING.txt':
                archive.write(pyinstaller.locate_file(entry), 'licenses/PyInstaller.txt')
                break


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--upstream', type=Path, required=True, help='Git checkout containing IL2GE commit ' + REVISION)
    parser.add_argument('--patches', type=Path, required=True, help=f'Source ZIP with {PATCH} and LICENSE')
    parser.add_argument('--gpl', type=Path, required=True, help='Full GNU GPL v3 text')
    parser.add_argument('--rules', type=Path, help='Optional replacement material INI')
    parser.add_argument('--compiler', default='i686-w64-mingw32-g++')
    parser.add_argument('--compiler-license', type=Path, help='License notices for the linked compiler runtime')
    parser.add_argument('--jdk', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='aircraft-pbr-setup-', dir=args.output) as directory:
        work = Path(directory).resolve()
        package, source_zip = build_payload(args, work)
        subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--onefile', '--windowed',
                        '--name', SETUP_NAME, '--specpath', str(work), '--workpath', str(work / 'build'),
                        '--distpath', str(work / 'dist'), '--add-data', f'{package}:payload',
                        str(TOOLS / 'aircraft_pbr_setup.py')], check=True)
        exe = work / 'dist' / f'{SETUP_NAME}.exe'
        setup_zip = work / f'{SETUP_NAME}.zip'
        package_setup(exe, source_zip, setup_zip, args.compiler_license)
        for artifact in (exe, source_zip, setup_zip):
            target = args.output / artifact.name
            os.replace(artifact, target)
            print(target)


if __name__ == '__main__':
    main()
