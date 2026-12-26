#include "runtime.h"

namespace aircraft_pbr
{
namespace
{

bool replace(std::string& source, std::string_view anchor, std::string_view value)
{
  const auto index = source.find(anchor);
  if (index == std::string::npos)
    return false;
  source.replace(index, anchor.size(), value);
  return true;
}

std::string patch_vertex(std::string_view source)
{
  if (!source.contains("varying vec3 passObjectPosFlat;") ||
      !source.contains("layout(std140) uniform local_vertex_parameters") ||
      !source.contains("vec4 viewPos = gl_ModelViewMatrix * "))
    return {};

  std::string result(source);
  const auto instanced = source.contains("INSTANCE_DATA_START") ? "1.0" : "0.0";
  if (!replace(result, "passObjectPosFlat = passObjectPos;",
               "passObjectPosFlat = passObjectPos;\n  aircraft_view_pos = viewPos.xyz;\n  aircraft_instanced = " +
               std::string(instanced) + ';'))
    return {};
  replace(result, "varying vec3 passObjectPosFlat;",
          "varying vec3 passObjectPosFlat;\nvarying vec3 aircraft_view_pos;\nvarying float aircraft_instanced;");
  return result;
}

std::string patch_fragment(std::string_view source, std::string_view material_shader)
{
  if (!source.contains("vec3 getSpecular(vec3 view_dir, vec3 incoming)") ||
      !source.contains("layout(std140) uniform local_fragment_parameters") ||
      !source.contains("const float DIRECT_LIGHT_SCALE") ||
      !source.contains("#define ENABLE_UNLIT_OUTPUT") || source.contains("pbr_part_mask"))
    return {};

  const bool fast = source.contains("uniform vec3 sun_dir;");
  if (!fast && !source.contains("uniform vec3 sunDir;"))
    return {};

  std::string result(source);
  std::string material;
  if (fast)
  {
    // The original CI MRT branch references undeclared symbols. Use the same
    // lighting inputs as its single-output branch when IL2GE requests MRT.
    if (result.contains("getReflectedObjectLight(passObjectPos, normal,"))
    {
      const auto first = result.find("    vec3 view_dir = normalize(cameraPosWorld");
      const auto last = result.find("    vec3 color = tex_color.xyz", first);
      if (first == std::string::npos || last == std::string::npos)
        return {};
      result.replace(first, last - first, R"(
    vec3 view_dir = normalize(camera_pos - passObjectPos);
    vec4 tex_color = texture2D(sampler_0, pass_texcoord);
    tex_color.xyz = textureColorCorrection(tex_color.xyz);
    LightParams light;
    getIncomingLight(passObjectPos, light);
    vec3 light_direct = getReflectedDirectLight(light.sun, sun_dir, pass_normal) * DIRECT_LIGHT_SCALE;
    vec3 light_ambient = getReflectedAmbientLight(light.ambient, pass_normal) * AMBIENT_LIGHT_SCALE;
    vec3 light_specular = getSpecular(view_dir, light.sun);

)");
      replace(result, "fogAndToneMap(color, color_unlit, out_color0.xyz, out_color1.xyz);",
              "out_color0.xyz = fogAndToneMap(color);\n      out_color1.xyz = fogAndToneMap(color_unlit);");
    }
    replace(result, "layout(location = 0) out vec4 out_color0;\n#if ENABLE_UNLIT_OUTPUT",
            "#if ENABLE_UNLIT_OUTPUT\nlayout(location = 0) out vec4 out_color0;");

    const auto fog = result.find("\n  gl_FragColor.xyz = fogAndToneMap(gl_FragColor.xyz);");
    if (fog == std::string::npos)
      return {};
    const auto condition = result.rfind('\n', fog - 1);
    const auto line = std::string_view(result).substr(condition + 1, fog - condition - 1);
    material = line.starts_with("#if ") ? "#define AIRCRAFT_SKY " + std::string(line.substr(4)) + '\n'
                                         : "#define AIRCRAFT_SKY 0\n";
    material += R"(
#define AIRCRAFT_FAST 1
#define aircraft_sun sun_dir
#define aircraft_view_to_world view_to_world
uniform mat4 view_to_world;
vec3 fogAndToneMap(vec3, vec3, vec3);
)";
  }
  else
  {
    material = R"(
#define AIRCRAFT_FAST 0
#define aircraft_sun sunDir
#define aircraft_view_to_world view2WorldMatrix
vec3 getSkyColor(vec3, vec3);
)";
  }
  material.append(material_shader);

  const std::string inputs = fast ? "light.ambient, light.sun" : "light_ambient_incoming, light_direct_incoming";
  const auto color = "    vec3 color = tex_color.xyz * (light_direct + light_ambient) + light_specular;";
  const auto unlit = "      vec3 color_unlit = tex_color.xyz * light_ambient;";
  const auto single_output = "    gl_FragColor.xyz = gl_FragColor.xyz * (light_direct + light_ambient) + light_specular;";
  if (!replace(result, color, std::string(color) +
               "\n    vec3 color_unlit = tex_color.xyz * light_ambient;\n"
               "    aircraft_shade(tex_color, " + inputs + ", color, color_unlit);") ||
      !replace(result, unlit, "") ||
      !replace(result, single_output,
               "    vec4 aircraft_tex = gl_FragColor;\n" + std::string(single_output) +
               "\n    vec3 aircraft_lit = gl_FragColor.xyz;\n    vec3 aircraft_unlit;\n"
               "    aircraft_shade(aircraft_tex, " + inputs + ", aircraft_lit, aircraft_unlit);\n"
               "    gl_FragColor.xyz = aircraft_lit;") ||
      !replace(result, "vec3 getSpecular(vec3 view_dir, vec3 incoming)",
               material + "\nvec3 getSpecular(vec3 view_dir, vec3 incoming)"))
    return {};
  return result;
}

}

std::string patch_shader(std::string_view source, std::string_view material_shader)
{
  if (material_shader.empty() || source.contains("aircraft_view_pos"))
    return {};
  std::string normalized;
  if (source.contains('\r'))
  {
    normalized.reserve(source.size());
    for (const char c : source)
      if (c != '\r')
        normalized += c;
    source = normalized;
  }
  if (source.contains("#define IS_SHADOW"))
    return patch_fragment(source, material_shader);
  return patch_vertex(source);
}

}
