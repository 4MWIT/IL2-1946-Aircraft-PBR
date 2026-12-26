#include "runtime.h"
#include "aircraft_material_mask.h"
#include <il2ge/sfs_hash.h>

#include <algorithm>
#include <filesystem>
#include <fstream>
#include <iterator>

namespace aircraft_pbr
{
namespace
{

template<class Fn>
Fn resolve(HMODULE module, const char* name)
{
  return module ? reinterpret_cast<Fn>(GetProcAddress(module, name)) : nullptr;
}

bool read_sfs(const std::string& filename, std::vector<char>& out)
{
  using Open = int(__cdecl*)(char*, int);
  using OpenHash = int(__cdecl*)(uint64_t, int);
  using OpenRouted = int(WINAPI*)(uint64_t, int);
  using Read = int(WINAPI*)(int, void*, unsigned int);
  using Seek = long(WINAPI*)(int, long, int);
  using Close = int(WINAPI*)(int);

  const auto exe = GetModuleHandleW(nullptr);
  const auto wrapper = GetModuleHandleW(L"wrapper.dll");
  const auto open = resolve<Open>(exe, "SFS_open");
  const auto open_hash = resolve<OpenHash>(wrapper, "__SFS_openf");
  const auto open_routed = resolve<OpenRouted>(wrapper, "__SAS_openf@12");
  const auto read = resolve<Read>(exe, "SFS_read");
  const auto seek = resolve<Seek>(exe, "SFS_lseek");
  const auto close = resolve<Close>(exe, "SFS_close");
  if (!close || !read || !seek)
    return false;

  auto path = std::filesystem::path(filename).lexically_normal().generic_string();
  const auto hash = sfs::getHash(path);
  int fd = -1;
  if (open_routed)
    fd = open_routed(hash, 0);
  else if (open_hash)
    fd = open_hash(hash, 0);
  if (fd == -1 && open)
    fd = open(path.data(), 0);
  if (fd < 0)
    return false;

  struct File
  {
    int fd;
    Close close;
    ~File() { close(fd); }
  } file{fd, close};
  const auto size = seek(fd, 0, SEEK_END);
  if (size <= 0 || size > 64 * 1024 * 1024 || seek(fd, 0, SEEK_SET) != 0)
    return false;

  out.resize(size);
  return read(fd, out.data(), size) == size;
}

}

std::vector<unsigned char> build_mask(const std::string& path)
{
  using namespace il2ge::pbr_mask;
  static const auto rules = [] {
    std::ifstream ini(std::string(addon_directory) + "pbr_aircraft_materials.ini");
    if (!ini)
      log("Aircraft material INI not found; using the default finish.");
    return parseConfigText(std::string(std::istreambuf_iterator<char>(ini), {}));
  }();

  const auto* family = matchFamilyRule(rules, extractPlaneName(path));
  if (!family || (family->default_material == MaterialClass::PaintedMetal &&
      std::all_of(family->chunks.begin(), family->chunks.end(), [](const ChunkRule& rule) {
        return rule.material == MaterialClass::PaintedMetal;
      })))
    return {};

  std::vector<unsigned char> mask;
  if (buildAircraftMaskFromReader(path, rules, read_sfs, mask))
    return mask;
  return {};
}

}
