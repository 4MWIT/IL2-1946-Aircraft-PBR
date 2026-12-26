// Loaded by the game's existing JVM via -Xrun. No DLL is copied over the engine.
#include "runtime.h"

#include <cstring>
#include <cstdio>
#include <jni.h>

namespace aircraft_pbr
{
CurrentAircraftPath core_aircraft_path;

namespace
{

using Resolve = decltype(&GetProcAddress);

Resolve jvm_resolve;
Resolve hpi_resolve;
Resolve renderer_resolve;

FARPROC* find_import(HMODULE module, const char* name)
{
  if (!module)
    return nullptr;

  auto* base = reinterpret_cast<unsigned char*>(module);
  const auto* dos = reinterpret_cast<const IMAGE_DOS_HEADER*>(base);
  const auto* nt = reinterpret_cast<const IMAGE_NT_HEADERS*>(base + dos->e_lfanew);
  const auto directory = nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT];
  if (!directory.VirtualAddress)
    return nullptr;

  auto* imports = reinterpret_cast<const IMAGE_IMPORT_DESCRIPTOR*>(base + directory.VirtualAddress);
  const auto count = directory.Size / sizeof(*imports);
  for (size_t index = 0; index < count && imports[index].Name; ++index)
  {
    const auto& entry = imports[index];
    if (!entry.OriginalFirstThunk || _stricmp(reinterpret_cast<const char*>(base + entry.Name), "kernel32.dll"))
      continue;
    const auto* original = reinterpret_cast<const IMAGE_THUNK_DATA*>(base + entry.OriginalFirstThunk);
    auto* current = reinterpret_cast<FARPROC*>(base + entry.FirstThunk);
    for (; original->u1.AddressOfData; ++original, ++current)
    {
      if (IMAGE_SNAP_BY_ORDINAL(original->u1.Ordinal))
        continue;
      const auto* symbol = reinterpret_cast<const IMAGE_IMPORT_BY_NAME*>(base + original->u1.AddressOfData);
      if (std::strcmp(reinterpret_cast<const char*>(symbol->Name), name) == 0)
        return current;
    }
  }
  return nullptr;
}

template<class Fn>
bool chain_import(HMODULE module, const char* name, Fn wrapper, Fn& next)
{
  FARPROC* slot = find_import(module, name);
  if (!slot)
    return false;

  const auto replacement = reinterpret_cast<FARPROC>(wrapper);
  if (*slot == replacement)
    return true;

  DWORD protection;
  if (!VirtualProtect(slot, sizeof(*slot), PAGE_READWRITE, &protection))
    return false;

  next = reinterpret_cast<Fn>(*slot);
  InterlockedExchangePointer(reinterpret_cast<void* volatile*>(slot), reinterpret_cast<void*>(replacement));
  DWORD unused;
  VirtualProtect(slot, sizeof(*slot), protection, &unused);
  return true;
}

FARPROC resolve_mesh(Resolve next, HMODULE module, const char* name)
{
  FARPROC result = next(module, name);
  return result && HIWORD(name) && module &&
         (module == GetModuleHandleW(L"il2_core.dll") || module == GetModuleHandleW(L"il2_corep4.dll"))
      ? wrap_mesh_proc(name, result) : result;
}

FARPROC WINAPI resolve_from_hpi(HMODULE module, const char* name)
{
  return resolve_mesh(hpi_resolve, module, name);
}

FARPROC WINAPI resolve_from_jvm(HMODULE module, const char* name)
{
  return resolve_mesh(jvm_resolve, module, name);
}

FARPROC WINAPI resolve_from_renderer(HMODULE module, const char* name)
{
  FARPROC result = renderer_resolve(module, name);
  return result && HIWORD(name) ? wrap_gl_proc(module, name, result) : result;
}

FARPROC WINAPI wrap_core_gl_proc(const char* name, FARPROC proc)
{
  return wrap_gl_proc(nullptr, name, proc);
}

}

bool install(HMODULE jvm, HMODULE renderer)
{
  // Pin the add-on before publishing pointers into the already loaded modules.
  HMODULE self;
  if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_PIN,
                          reinterpret_cast<LPCWSTR>(&install), &self))
    return false;
  using RegisterPbr = CurrentAircraftPath (WINAPI*)(decltype(&wrap_core_gl_proc));
  auto register_pbr = reinterpret_cast<RegisterPbr>(GetProcAddress(renderer, "il2geRegisterAircraftPbr"));
  if (register_pbr)
  {
    core_aircraft_path = register_pbr(wrap_core_gl_proc);
    return core_aircraft_path != nullptr;
  }
  if (!chain_import(renderer, "GetProcAddress", resolve_from_renderer, renderer_resolve))
    return false;
  const bool jvm_hook = chain_import(jvm, "GetProcAddress", resolve_from_jvm, jvm_resolve);
  const bool hpi_hook = chain_import(GetModuleHandleW(L"hpi.dll"), "GetProcAddress", resolve_from_hpi, hpi_resolve);
  return jvm_hook || hpi_hook;
}

void log(const char* message)
{
  if (auto* file = std::fopen("il2ge/aircraft-pbr.log", "a"))
  {
    std::fprintf(file, "%s\n", message);
    std::fclose(file);
  }
}

}

extern "C" __declspec(dllexport) jint JNICALL JVM_OnLoad(JavaVM*, char*, void*)
{
  HMODULE renderer = GetModuleHandleW(L"il2ge.dll");
  if (!renderer || !GetProcAddress(renderer, "il2geRegisterAircraftPbr"))
  {
    if (auto original = GetModuleHandleW(L"original-il2ge.dll"))
      renderer = original;
  }
  if (renderer && aircraft_pbr::install(GetModuleHandleW(L"jvm.dll"), renderer))
    aircraft_pbr::log("Aircraft PBR " AIRCRAFT_PBR_VERSION " loaded by the IL-2 JVM.");
  else
    aircraft_pbr::log("Aircraft PBR " AIRCRAFT_PBR_VERSION " inactive: could not connect to IL2GE and the JVM.");
  return JNI_OK;
}
