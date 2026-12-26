#pragma once

#include <windows.h>

#include <string>
#include <string_view>
#include <vector>

namespace aircraft_pbr
{

inline constexpr char addon_directory[] = "il2ge/addons/aircraft-pbr/";

// Wrap the resolver's result, preserving the game's and other add-ons' chain.
FARPROC wrap_gl_proc(HMODULE module, const char* name, FARPROC next);
FARPROC wrap_mesh_proc(const char* name, FARPROC next);
using CurrentAircraftPath = const char* (WINAPI*)();
extern CurrentAircraftPath core_aircraft_path;
const std::string* current_aircraft();
bool install(HMODULE jvm, HMODULE renderer);
void log(const char* message);
std::string patch_shader(std::string_view source, std::string_view material_shader);
std::vector<unsigned char> build_mask(const std::string& path);

}
