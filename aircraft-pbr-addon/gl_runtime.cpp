#include "runtime.h"
#include "aircraft_material_mask.h"

#include <GL/gl.h>
#include <GL/glext.h>
#include <atomic>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iterator>
#include <memory>
#include <mutex>
#include <optional>
#include <set>
#include <unordered_map>
#include <utility>

namespace aircraft_pbr
{
namespace
{

void report_outcome(const std::string& model, const char* message)
{
  static std::mutex mutex;
  static std::set<std::pair<std::string, std::string>> seen;
  std::string entry;
  {
    std::lock_guard<std::mutex> lock(mutex);
    if (seen.size() >= 128 || !seen.emplace(model, message).second)
      return;
    entry = std::string(message) + " (" + model + ")";
  }
  log(entry.c_str());
}

decltype(&wglGetProcAddress) next_wgl_lookup;
decltype(&wglDeleteContext) next_delete_context;
decltype(&glDrawElements) next_draw_elements;
decltype(&glDrawArrays) next_draw_arrays;
decltype(&glBegin) next_begin;
decltype(&glEnd) next_end;
PFNGLDRAWRANGEELEMENTSPROC next_draw_range;
PFNGLDRAWRANGEELEMENTSPROC next_draw_range_ext;
PFNGLDRAWELEMENTSBASEVERTEXPROC next_draw_elements_base_vertex;
PFNGLDRAWRANGEELEMENTSBASEVERTEXPROC next_draw_range_base_vertex;
PFNGLDRAWELEMENTSINSTANCEDPROC next_draw_elements_instanced;
PFNGLDRAWELEMENTSINSTANCEDARBPROC next_draw_elements_instanced_arb;
PFNGLDRAWELEMENTSINSTANCEDBASEVERTEXPROC next_draw_elements_instanced_base_vertex;
PFNGLDRAWELEMENTSINSTANCEDBASEINSTANCEPROC next_draw_elements_instanced_base_instance;
PFNGLDRAWELEMENTSINSTANCEDBASEVERTEXBASEINSTANCEPROC next_draw_elements_instanced_base_vertex_base_instance;
PFNGLDRAWARRAYSINSTANCEDPROC next_draw_arrays_instanced;
PFNGLDRAWARRAYSINSTANCEDARBPROC next_draw_arrays_instanced_arb;
PFNGLMULTIDRAWELEMENTSPROC next_multi_draw_elements;
PFNGLMULTIDRAWELEMENTSBASEVERTEXPROC next_multi_draw_elements_base_vertex;
PFNGLMULTIDRAWARRAYSPROC next_multi_draw_arrays;
PFNGLMULTIDRAWELEMENTSINDIRECTPROC next_multi_draw_elements_indirect;
PFNGLSHADERSOURCEPROC next_source;
PFNGLCOMPILESHADERPROC next_compile;
PFNGLLINKPROGRAMPROC next_link;
PFNGLDELETESHADERPROC next_delete_shader;
PFNGLGETSHADERIVPROC shader_parameter;
PFNGLGETPROGRAMIVPROC program_parameter;
PFNGLGETUNIFORMLOCATIONPROC uniform_location;

constexpr char surface_uniform[] = "aircraft_surface_mode";
constexpr char mask_uniform[] = "aircraft_part_mask";

GLint APIENTRY renderer_uniform_location(GLuint program, const char* name)
{
  // IL2GE rejects a shader if its own code hasn't assigned every uniform
  // it discovers. These two belong to the add-on and are set at draw time.
  if (name && (std::strcmp(name, surface_uniform) == 0 || std::strcmp(name, mask_uniform) == 0))
    return -1;
  return uniform_location(program, name);
}

template<class Fn>
Fn driver_proc(const char* name)
{
  const auto proc = wglGetProcAddress(name);
  const auto address = reinterpret_cast<uintptr_t>(proc);
  return address > 3 && address != UINTPTR_MAX ? reinterpret_cast<Fn>(proc) : nullptr;
}

struct DrawFunctions
{
  // IL2GE can use glProgramUniform1i exclusively. Resolve the add-on's
  // functions on the current context even if the engine never looks them up.
  PFNGLGETUNIFORMLOCATIONPROC location = driver_proc<PFNGLGETUNIFORMLOCATIONPROC>("glGetUniformLocation");
  PFNGLUNIFORM1IPROC uniform_int = driver_proc<PFNGLUNIFORM1IPROC>("glUniform1i");
  PFNGLACTIVETEXTUREPROC active_texture = driver_proc<PFNGLACTIVETEXTUREPROC>("glActiveTexture");
  PFNGLBINDBUFFERPROC bind_buffer = driver_proc<PFNGLBINDBUFFERPROC>("glBindBuffer");
  PFNGLBINDSAMPLERPROC bind_sampler = driver_proc<PFNGLBINDSAMPLERPROC>("glBindSampler");
};

struct Context
{
  std::unordered_map<GLuint, std::string> original_sources;
  std::unordered_map<const std::string*, GLuint> masks;
  std::optional<DrawFunctions> draw_functions;
  GLint mask_unit = -1;
};

// IL2GE resolves its own GL entry points and renders on the context owner thread.
thread_local std::unordered_map<HGLRC, Context> contexts;

void APIENTRY submit_source(GLuint shader, GLsizei count, const char* const* strings, const GLint* lengths)
{
  try
  {
    if (count == 1 && strings && strings[0] && wglGetCurrentContext())
    {
      const auto context = wglGetCurrentContext();
      if (const auto entry = contexts.find(context); entry != contexts.end())
        entry->second.original_sources.erase(shader);
      const auto length = lengths && lengths[0] >= 0 ? lengths[0] : std::strlen(strings[0]);
      const std::string_view source(strings[0], length);
      if (source.contains("passObjectPosFlat") || source.contains("local_fragment_parameters"))
      {
        static const std::string material = [] {
          std::ifstream file(std::string(addon_directory) + "aircraft_material.glsl", std::ios::binary);
          if (!file)
            log("Aircraft material shader is missing.");
          return std::string(std::istreambuf_iterator<char>(file), {});
        }();
        if (const auto modified = patch_shader(source, material); !modified.empty())
        {
          contexts[context].original_sources.insert_or_assign(shader, source);
          const char* text = modified.c_str();
          next_source(shader, 1, &text, nullptr);
          return;
        }
      }
    }
  }
  catch (const std::exception&)
  {
    log("Could not prepare an aircraft shader; using IL2GE lighting.");
  }
  next_source(shader, count, strings, lengths);
}

void APIENTRY compile_shader(GLuint shader)
{
  next_compile(shader);
  const auto context = contexts.find(wglGetCurrentContext());
  if (context == contexts.end())
    return;
  auto& sources = context->second.original_sources;
  const auto original = sources.find(shader);
  if (original == sources.end() || !shader_parameter)
    return;

  GLint success = GL_FALSE;
  shader_parameter(shader, GL_COMPILE_STATUS, &success);
  if (!success)
  {
    log("Could not compile an aircraft shader; trying the original IL2GE source.");
    const char* text = original->second.c_str();
    next_source(shader, 1, &text, nullptr);
    next_compile(shader);
    sources.erase(original);
  }
  else
  {
    GLint type = 0;
    shader_parameter(shader, GL_SHADER_TYPE, &type);
    if (type == GL_FRAGMENT_SHADER)
    {
      static std::atomic_flag reported;
      if (!reported.test_and_set())
        log("Aircraft material shader compiled.");
    }
  }
}

void APIENTRY link_program(GLuint program)
{
  next_link(program);
  const auto context = contexts.find(wglGetCurrentContext());
  if (context == contexts.end() || context->second.original_sources.empty() || !program_parameter)
    return;

  GLint success = GL_FALSE;
  program_parameter(program, GL_LINK_STATUS, &success);
  if (success)
    return;

  // A shader mod may pair an otherwise recognizable fragment with a custom
  // vertex shader. Restore both stock inputs before retrying that program.
  const auto attached_shaders = driver_proc<PFNGLGETATTACHEDSHADERSPROC>("glGetAttachedShaders");
  if (!attached_shaders)
    return;
  GLuint shaders[32];
  GLsizei count = 0;
  attached_shaders(program, 32, &count, shaders);
  auto& sources = context->second.original_sources;
  bool restored = false;
  for (GLsizei index = 0; index < count; ++index)
  {
    const auto shader = shaders[index];
    const auto original = sources.find(shader);
    if (original == sources.end())
      continue;
    const auto* text = original->second.c_str();
    next_source(shader, 1, &text, nullptr);
    next_compile(shader);
    sources.erase(original);
    restored = true;
  }
  if (restored)
  {
    log("Could not link an aircraft shader program; trying the original IL2GE sources.");
    next_link(program);
  }
}

void APIENTRY delete_shader(GLuint shader)
{
  if (const auto context = contexts.find(wglGetCurrentContext()); context != contexts.end())
    context->second.original_sources.erase(shader);
  next_delete_shader(shader);
}

BOOL WINAPI delete_context(HGLRC handle)
{
  const BOOL result = next_delete_context(handle);
  if (result)
    contexts.erase(handle);
  return result;
}

bool pbr_enabled()
{
  static thread_local bool pressed;
  static thread_local bool enabled = GetPrivateProfileIntW(L"Aircraft PBR", L"Enabled", 1,
                                                           L".\\il2ge\\addons\\aircraft-pbr\\pbr_aircraft_materials.ini") != 0;
  DWORD owner = 0;
  GetWindowThreadProcessId(GetForegroundWindow(), &owner);
  const bool home = owner == GetCurrentProcessId() && (GetAsyncKeyState(VK_HOME) & 0x8000) != 0;
  if (home && !pressed)
  {
    enabled = !enabled;
    log(enabled ? "Aircraft PBR 2/2: Top PBR." : "Aircraft PBR 1/2: Stock.");
  }
  pressed = home;
  return enabled;
}

GLuint get_mask(Context& context, const std::string* path)
{
  const auto [entry, inserted] = context.masks.try_emplace(path, 0);
  if (!inserted)
    return entry->second;

  const auto pixels = build_mask(*path);
  constexpr int size = il2ge::pbr_mask::MASK_SIZE;
  if (pixels.size() != size * size * 4)
    return 0;

  GLuint texture = 0;
  glGenTextures(1, &texture);
  if (!texture)
    return 0;
  glBindTexture(GL_TEXTURE_2D, texture);
  glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_REPEAT);
  glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_REPEAT);
  glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
  glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);

  GLint buffer = 0;
  glGetIntegerv(GL_PIXEL_UNPACK_BUFFER_BINDING, &buffer);
  const auto bind_buffer = context.draw_functions->bind_buffer;
  if (buffer)
    bind_buffer(GL_PIXEL_UNPACK_BUFFER, 0);
  glPushClientAttrib(GL_CLIENT_PIXEL_STORE_BIT);
  glPixelStorei(GL_UNPACK_ALIGNMENT, 1);
  glPixelStorei(GL_UNPACK_ROW_LENGTH, 0);
  glPixelStorei(GL_UNPACK_SKIP_PIXELS, 0);
  glPixelStorei(GL_UNPACK_SKIP_ROWS, 0);
  glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, size, size, 0, GL_RGBA, GL_UNSIGNED_BYTE, pixels.data());
  glPopClientAttrib();
  if (buffer)
    bind_buffer(GL_PIXEL_UNPACK_BUFFER, buffer);
  entry->second = texture;
  return texture;
}

struct AircraftDraw
{
  const DrawFunctions* gl = nullptr;
  GLint mode_location = -1;
  GLint old_active = GL_TEXTURE0;
  GLint unit = -1;
  GLint old_texture = 0;
  GLint old_sampler = 0;
  GLint mask_location = -1;

  AircraftDraw() = default;
  AircraftDraw(const AircraftDraw&) = delete;
  AircraftDraw& operator=(const AircraftDraw&) = delete;

  void apply()
  {
    const auto* model = current_aircraft();
    if (!model || !pbr_enabled())
      return;

    const auto context = wglGetCurrentContext();
    if (!context)
      return;
    GLint program = 0;
    glGetIntegerv(GL_CURRENT_PROGRAM, &program);
    if (!program)
    {
      report_outcome(*model, "Aircraft PBR skipped draw: no active GLSL program.");
      return;
    }
    auto& data = contexts[context];
    if (!data.draw_functions)
      data.draw_functions.emplace();
    gl = &*data.draw_functions;
    if (!gl->location || !gl->uniform_int)
      return;
    const GLint surface = gl->location(program, surface_uniform);
    if (surface < 0)
    {
      report_outcome(*model, "Aircraft PBR skipped draw: shader lacks aircraft_surface_mode.");
      return;
    }

    enum Mode { Stock, Airframe, Overlay, MaskedAirframe };
    if (glIsEnabled(GL_POLYGON_OFFSET_FILL) && glIsEnabled(GL_ALPHA_TEST))
    {
      mode_location = surface;
      gl->uniform_int(mode_location, Overlay);
      report_outcome(*model, "Aircraft PBR applied to a stock marking draw (Overlay).");
      return;
    }
    if (glIsEnabled(GL_BLEND) || !gl->active_texture || !gl->bind_buffer)
    {
      report_outcome(*model, "Aircraft PBR skipped draw: GL_BLEND enabled or missing multitexture/VBO.");
      return;
    }

    const GLint sampler = gl->location(program, mask_uniform);
    if (sampler < 0)
    {
      report_outcome(*model, "Aircraft PBR skipped draw: shader lacks aircraft_part_mask.");
      return;
    }
    if (data.mask_unit < 0)
    {
      GLint units = 0;
      glGetIntegerv(GL_MAX_TEXTURE_IMAGE_UNITS, &units);
      data.mask_unit = units - 1;
    }
    unit = data.mask_unit;
    if (unit <= 0)
    {
      unit = -1;
      report_outcome(*model, "Aircraft PBR skipped draw: no free texture unit for mask.");
      return;
    }
    glGetIntegerv(GL_ACTIVE_TEXTURE, &old_active);
    gl->active_texture(GL_TEXTURE0 + unit);
    glGetIntegerv(GL_TEXTURE_BINDING_2D, &old_texture);
    if (gl->bind_sampler)
    {
      glGetIntegerv(GL_SAMPLER_BINDING, &old_sampler);
      gl->bind_sampler(unit, 0);
    }
    const auto texture = get_mask(data, model);
    glBindTexture(GL_TEXTURE_2D, texture);
    gl->active_texture(old_active);
    mask_location = sampler;
    mode_location = surface;
    gl->uniform_int(mask_location, unit);
    gl->uniform_int(mode_location, texture ? MaskedAirframe : Airframe);
    report_outcome(*model, texture ? "Aircraft PBR applied to an airframe draw with a material mask."
                                   : "Aircraft PBR applied to an airframe draw with the default material.");
  }

  ~AircraftDraw()
  {
    if (mode_location >= 0)
      gl->uniform_int(mode_location, 0);
    if (mask_location >= 0)
      gl->uniform_int(mask_location, 0);
    if (unit < 0)
      return;
    gl->active_texture(GL_TEXTURE0 + unit);
    glBindTexture(GL_TEXTURE_2D, old_texture);
    if (gl->bind_sampler)
      gl->bind_sampler(unit, old_sampler);
    gl->active_texture(old_active);
  }
};

void apply_draw(AircraftDraw& draw)
{
  try
  {
    draw.apply();
  }
  catch (const std::exception&)
  {
    log("Could not prepare the airframe mask; using IL2GE lighting for this draw.");
  }
}

thread_local std::unique_ptr<AircraftDraw> immediate;

void APIENTRY begin(GLenum mode)
{
  if (current_aircraft() && !immediate)
  {
    immediate.reset(new (std::nothrow) AircraftDraw);
    if (immediate)
      apply_draw(*immediate);
  }
  next_begin(mode);
}

void APIENTRY end()
{
  next_end();
  immediate.reset();
}

void APIENTRY draw_elements(GLenum mode, GLsizei count, GLenum type, const void* indices)
{
  AircraftDraw draw;
  apply_draw(draw);
  next_draw_elements(mode, count, type, indices);
}

void APIENTRY draw_arrays(GLenum mode, GLint first, GLsizei count)
{
  AircraftDraw draw;
  apply_draw(draw);
  next_draw_arrays(mode, first, count);
}

void APIENTRY draw_range(GLenum mode, GLuint start, GLuint end_index, GLsizei count, GLenum type, const void* indices)
{
  AircraftDraw draw;
  apply_draw(draw);
  next_draw_range(mode, start, end_index, count, type, indices);
}

void APIENTRY draw_range_ext(GLenum mode, GLuint start, GLuint end_index, GLsizei count, GLenum type, const void* indices)
{
  AircraftDraw draw;
  apply_draw(draw);
  next_draw_range_ext(mode, start, end_index, count, type, indices);
}

void APIENTRY draw_elements_base_vertex(GLenum mode, GLsizei count, GLenum type, const void* indices, GLint basevertex)
{
  AircraftDraw draw;
  apply_draw(draw);
  next_draw_elements_base_vertex(mode, count, type, indices, basevertex);
}

void APIENTRY draw_range_base_vertex(GLenum mode, GLuint start, GLuint end_index, GLsizei count, GLenum type,
                                    const void* indices, GLint basevertex)
{
  AircraftDraw draw;
  apply_draw(draw);
  next_draw_range_base_vertex(mode, start, end_index, count, type, indices, basevertex);
}

void APIENTRY draw_elements_instanced(GLenum mode, GLsizei count, GLenum type, const void* indices, GLsizei instancecount)
{
  AircraftDraw draw;
  apply_draw(draw);
  next_draw_elements_instanced(mode, count, type, indices, instancecount);
}

void APIENTRY draw_elements_instanced_arb(GLenum mode, GLsizei count, GLenum type, const void* indices, GLsizei primcount)
{
  AircraftDraw draw;
  apply_draw(draw);
  next_draw_elements_instanced_arb(mode, count, type, indices, primcount);
}

void APIENTRY draw_elements_instanced_base_vertex(GLenum mode, GLsizei count, GLenum type, const void* indices,
                                                 GLsizei instancecount, GLint basevertex)
{
  AircraftDraw draw;
  apply_draw(draw);
  next_draw_elements_instanced_base_vertex(mode, count, type, indices, instancecount, basevertex);
}

void APIENTRY draw_elements_instanced_base_instance(GLenum mode, GLsizei count, GLenum type, const void* indices,
                                                   GLsizei instancecount, GLuint baseinstance)
{
  AircraftDraw draw;
  apply_draw(draw);
  next_draw_elements_instanced_base_instance(mode, count, type, indices, instancecount, baseinstance);
}

void APIENTRY draw_elements_instanced_base_vertex_base_instance(GLenum mode, GLsizei count, GLenum type,
                                                               const void* indices, GLsizei instancecount,
                                                               GLint basevertex, GLuint baseinstance)
{
  AircraftDraw draw;
  apply_draw(draw);
  next_draw_elements_instanced_base_vertex_base_instance(mode, count, type, indices, instancecount, basevertex,
                                                         baseinstance);
}

void APIENTRY draw_arrays_instanced(GLenum mode, GLint first, GLsizei count, GLsizei instancecount)
{
  AircraftDraw draw;
  apply_draw(draw);
  next_draw_arrays_instanced(mode, first, count, instancecount);
}

void APIENTRY draw_arrays_instanced_arb(GLenum mode, GLint first, GLsizei count, GLsizei primcount)
{
  AircraftDraw draw;
  apply_draw(draw);
  next_draw_arrays_instanced_arb(mode, first, count, primcount);
}

void APIENTRY multi_draw_elements(GLenum mode, const GLsizei* count, GLenum type, const void* const* indices,
                                 GLsizei drawcount)
{
  AircraftDraw draw;
  apply_draw(draw);
  next_multi_draw_elements(mode, count, type, indices, drawcount);
}

void APIENTRY multi_draw_elements_base_vertex(GLenum mode, const GLsizei* count, GLenum type, const void* const* indices,
                                             GLsizei drawcount, const GLint* basevertex)
{
  AircraftDraw draw;
  apply_draw(draw);
  next_multi_draw_elements_base_vertex(mode, count, type, indices, drawcount, basevertex);
}

void APIENTRY multi_draw_arrays(GLenum mode, const GLint* first, const GLsizei* count, GLsizei drawcount)
{
  AircraftDraw draw;
  apply_draw(draw);
  next_multi_draw_arrays(mode, first, count, drawcount);
}

void APIENTRY multi_draw_elements_indirect(GLenum mode, GLenum type, const void* indirect, GLsizei drawcount,
                                          GLsizei stride)
{
  AircraftDraw draw;
  apply_draw(draw);
  next_multi_draw_elements_indirect(mode, type, indirect, drawcount, stride);
}

template<class Fn>
FARPROC chain(FARPROC proc, Fn& next, Fn wrapper)
{
  if (proc == reinterpret_cast<FARPROC>(wrapper))
    return proc;
  if (next && next != reinterpret_cast<Fn>(proc))
    return proc;
  next = reinterpret_cast<Fn>(proc);
  return reinterpret_cast<FARPROC>(wrapper);
}

PROC WINAPI wgl_lookup(const char* name)
{
  auto proc = next_wgl_lookup(name);
  return reinterpret_cast<PROC>(wrap_gl_proc(nullptr, name, reinterpret_cast<FARPROC>(proc)));
}

}

FARPROC wrap_gl_proc(HMODULE module, const char* name, FARPROC proc)
{
  if (reinterpret_cast<uintptr_t>(proc) <= 3 || reinterpret_cast<intptr_t>(proc) == -1)
    return proc;
  if (module && module != GetModuleHandleW(L"opengl32.dll"))
    return proc;

  const std::string_view symbol(name);
  if (symbol == "wglGetProcAddress")
    return chain(proc, next_wgl_lookup, wgl_lookup);
  if (symbol == "wglDeleteContext")
    return chain(proc, next_delete_context, delete_context);
  if (symbol == "glShaderSource")
    return chain(proc, next_source, submit_source);
  if (symbol == "glCompileShader")
    return chain(proc, next_compile, compile_shader);
  if (symbol == "glLinkProgram")
    return chain(proc, next_link, link_program);
  if (symbol == "glDeleteShader")
    return chain(proc, next_delete_shader, delete_shader);
  if (symbol == "glDrawRangeElements")
    return chain(proc, next_draw_range, draw_range);
  if (symbol == "glDrawRangeElementsEXT")
    return chain(proc, next_draw_range_ext, draw_range_ext);
  if (symbol == "glDrawElementsBaseVertex")
    return chain(proc, next_draw_elements_base_vertex, draw_elements_base_vertex);
  if (symbol == "glDrawRangeElementsBaseVertex")
    return chain(proc, next_draw_range_base_vertex, draw_range_base_vertex);
  if (symbol == "glDrawElementsInstanced")
    return chain(proc, next_draw_elements_instanced, draw_elements_instanced);
  if (symbol == "glDrawElementsInstancedARB")
    return chain(proc, next_draw_elements_instanced_arb, draw_elements_instanced_arb);
  if (symbol == "glDrawElementsInstancedBaseVertex")
    return chain(proc, next_draw_elements_instanced_base_vertex, draw_elements_instanced_base_vertex);
  if (symbol == "glDrawElementsInstancedBaseInstance")
    return chain(proc, next_draw_elements_instanced_base_instance, draw_elements_instanced_base_instance);
  if (symbol == "glDrawElementsInstancedBaseVertexBaseInstance")
    return chain(proc, next_draw_elements_instanced_base_vertex_base_instance,
                 draw_elements_instanced_base_vertex_base_instance);
  if (symbol == "glDrawArraysInstanced")
    return chain(proc, next_draw_arrays_instanced, draw_arrays_instanced);
  if (symbol == "glDrawArraysInstancedARB")
    return chain(proc, next_draw_arrays_instanced_arb, draw_arrays_instanced_arb);
  if (symbol == "glMultiDrawElements")
    return chain(proc, next_multi_draw_elements, multi_draw_elements);
  if (symbol == "glMultiDrawElementsBaseVertex")
    return chain(proc, next_multi_draw_elements_base_vertex, multi_draw_elements_base_vertex);
  if (symbol == "glMultiDrawArrays")
    return chain(proc, next_multi_draw_arrays, multi_draw_arrays);
  if (symbol == "glMultiDrawElementsIndirect")
    return chain(proc, next_multi_draw_elements_indirect, multi_draw_elements_indirect);
  if (symbol == "glDrawElements")
    return chain(proc, next_draw_elements, draw_elements);
  if (symbol == "glDrawArrays")
    return chain(proc, next_draw_arrays, draw_arrays);
  if (symbol == "glBegin")
    return chain(proc, next_begin, begin);
  if (symbol == "glEnd")
    return chain(proc, next_end, end);
  if (symbol == "glGetShaderiv")
    shader_parameter = reinterpret_cast<PFNGLGETSHADERIVPROC>(proc);
  if (symbol == "glGetProgramiv")
    program_parameter = reinterpret_cast<PFNGLGETPROGRAMIVPROC>(proc);
  if (symbol == "glGetUniformLocation")
    return chain(proc, uniform_location, renderer_uniform_location);
  return proc;
}

}
