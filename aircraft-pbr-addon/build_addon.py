"""Build the 32-bit Aircraft PBR module and its material shader on Windows."""
from argparse import ArgumentParser
from pathlib import Path
import re
import subprocess


HERE = Path(__file__).resolve().parent
VERSION = '0.3'


def material_source(template):
    # Reuse the CI renderer's BRDF helpers and procedural skin relief. The
    # standalone shader implements Remaster's level 3 lighting separately.
    body = template[template.index('const float PBR_PI'):template.index('void getAircraftMetallicPBR(')]
    body = body.replace('#if @enable_atmosphere@', '#if AIRCRAFT_FAST && AIRCRAFT_SKY')
    body = body.replace('  vec3 sky = paintLightToWorkingSpace(ambient_incoming);', '''#if AIRCRAFT_FAST
  vec3 sky = paintLightToWorkingSpace(ambient_incoming);''')
    body = body.replace('  vec3 wide_sky = sky;\n#endif', '''  vec3 wide_sky = sky;
#elif USE_HDR
  vec3 sky = max(getSkyColor(cameraPosWorld, ray), vec3(0.0)) * 0.55;
  vec3 wide_sky = max(getSkyColor(cameraPosWorld, wide_ray), vec3(0.0)) * 0.55;
#else
  vec3 sky = srgbToLinear(clamp(getSkyColor(cameraPosWorld, ray), 0.0, 1.0));
  vec3 wide_sky = srgbToLinear(clamp(getSkyColor(cameraPosWorld, wide_ray), 0.0, 1.0));
#endif
#endif''')
    body = body.replace('sun_dir', 'aircraft_sun').replace('view_to_world', 'aircraft_view_to_world')
    body = body.replace('passViewPos', 'aircraft_view_pos')
    # Follow the host's texture LOD for skin color and derived panel relief.
    # Keep the material/part mask sampling independent of the skin bias.
    body = re.sub(r'(texture2D\(sampler_0, [^\n]+?)(?:, dlss_mip_bias)?\)(?=\.rgb)',
                  r'\1, AIRCRAFT_MIP_BIAS)', body)
    if '@' in body or 'pbr_marking_paint' in body or 'pbr_part_mask' in body:
        raise ValueError('Unexpected template for the aircraft material shader')
    return '\n'.join(((HERE / 'material_header.glsl').read_text(), body,
                      (HERE / 'top_pbr.glsl').read_text(), (HERE / 'overlay.glsl').read_text()))


def build(output, compiler, jdk, upstream, mask_source):
    output.mkdir(parents=True, exist_ok=True)
    jni = jdk / 'include'
    subprocess.run([str(compiler), '-std=c++23', '-O2', '-Wall', '-Wextra', '-Werror',
                    '-Wno-cast-function-type', '-Wno-ignored-attributes', '-Wno-unused-parameter',
                    '-Wno-unused-function', '-DWIN32_LEAN_AND_MEAN', '-DNOMINMAX', '-DIL2GE_MASK_NO_SFS',
                    f'-DAIRCRAFT_PBR_VERSION="{VERSION}"',
                    '-static', '-shared', '-s', '-Wl,--kill-at', '-Wl,--exclude-all-symbols',
                    '-I' + str(jni), '-I' + str(jni / 'win32'), '-I' + str(mask_source),
                    '-I' + str(upstream / 'include'), *map(str, sorted(HERE.glob('*.cpp'))),
                    str(mask_source / 'aircraft_material_mask.cpp'), str(upstream / 'common/sfs/hash.cpp'),
                    '-lopengl32', '-o', str(output / 'aircraft_pbr.dll')], check=True)
    template = (upstream / 'object_shaders/ObjectsL0.frag').read_text(encoding='utf-8')
    (output / 'aircraft_material.glsl').write_text(material_source(template), encoding='utf-8')


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--compiler', default='i686-w64-mingw32-g++')
    parser.add_argument('--jdk', type=Path, required=True)
    parser.add_argument('--upstream', type=Path, required=True, help='IL2GE 586e606e with aircraft-pbr-586e606e.patch applied')
    parser.add_argument('--mask-source', type=Path, help='Optional directory with the shared mask generator')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    build(args.output, args.compiler, args.jdk, args.upstream,
          args.mask_source or args.upstream / 'core_wrapper/core')


if __name__ == '__main__':
    main()
