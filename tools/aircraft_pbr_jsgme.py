"""Preserve Selector options when adding Aircraft PBR to a JSGME mod tree."""
from hashlib import sha256
import re


ADDON = 'il2ge/addons/aircraft-pbr'
DLL = f'{ADDON}/aircraft_pbr.dll'
INI = f'{ADDON}/pbr_aircraft_materials.ini'
SHADER = f'{ADDON}/aircraft_material.glsl'
SELECTOR_INI = 'il2fb.ini'
RECEIPT = f'{ADDON}/selector-base.sha256'
JVM_OPTION = '-Xrun../il2ge/addons/aircraft-pbr/aircraft_pbr'
SECTION = re.compile(r'(?:^|(?<=[\r\n]))[ \t]*\[([^\]\r\n]+)\][ \t]*(?=[\r\n]|$)')


def section_entries(data):
    # The Selector reads the Windows profile section as Unicode. Preserve the
    # original bytes; only the new, ASCII option needs encoding.
    if data.startswith(b'\xff\xfe'):
        return data[2:].decode('utf-16le'), b'\xff\xfe', 'utf-16le'
    if data.startswith((b'\xfe\xff', b'\xef\xbb\xbf')) or b'\0' in data:
        raise ValueError('il2fb.ini must use the original Windows encoding or UTF-16 LE with BOM.')
    return data.decode('latin-1'), b'', 'latin-1'


def jvm_option_present(data):
    text, _, _ = section_entries(data)
    sections = SECTION.split(text)
    options = {JVM_OPTION.casefold(), JVM_OPTION.replace('../', '').casefold()}
    return any(line.strip().casefold().split(':', 1)[0].replace('\\', '/') in options
               for section, body in zip(sections[1::2], sections[2::2]) if section.strip().casefold() == 'jvm'
               for line in body.splitlines())


def remove_jvm_option(data, staged, original):
    if data == staged:
        return original
    if not jvm_option_present(data):
        return data
    text, bom, encoding = section_entries(data)
    lines = text.splitlines(keepends=True)
    section = ''
    for i, line in enumerate(lines):
        value = line.strip()
        if value.startswith('[') and value.endswith(']'):
            section = value[1:-1].strip().casefold()
        elif section == 'jvm' and value == JVM_OPTION:
            del lines[i]
            return bom + ''.join(lines).encode(encoding)
    raise ValueError('The active Selector configuration no longer contains the Aircraft PBR JVM option.')


def add_jvm_option(data):
    text, bom, encoding = section_entries(data)
    if jvm_option_present(data):
        raise ValueError('The Aircraft PBR JVM option is already present in il2fb.ini.')
    newline = next(iter(re.findall(r'\r\n|\n|\r', text)), '\r\n')
    targets = [section for section in SECTION.finditer(text) if section[1].strip().casefold() == 'jvm']
    if len(targets) > 1:
        raise ValueError('il2fb.ini has more than one [JVM] section.')
    if targets:
        at = targets[0].end()
        text = text[:at] + newline + JVM_OPTION + (text[at:] or newline)
    else:
        text += (newline if text and not text.endswith(('\r', '\n')) else '') + '[JVM]' + newline + JVM_OPTION + newline
    return bom + text.encode(encoding)


def selector_digest(data):
    return sha256(data).hexdigest()
