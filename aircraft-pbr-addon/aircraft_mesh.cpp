#include "runtime.h"

#include <algorithm>
#include <atomic>
#include <cctype>
#include <jni.h>
#include <mutex>
#include <string_view>
#include <unordered_map>
#include <unordered_set>

namespace aircraft_pbr
{
namespace
{

using Load = jint(JNICALL*)(JNIEnv*, jobject, jstring);
using LoadSubtree = jint(JNICALL*)(JNIEnv*, jobject, jint);
using LoadSubtreeLoc = jint(JNICALL*)(JNIEnv*, jobject, jint, jdoubleArray);
using Render = void(JNICALL*)(JNIEnv*, jobject, jint);

Load next_load;
LoadSubtree next_load_subtree;
LoadSubtreeLoc next_load_subtree_loc;
Render next_render;

std::mutex model_mutex;
std::unordered_set<std::string> model_paths;
std::unordered_map<jint, const std::string*> model_handles;
thread_local const std::string* active_model;

const std::string* model(jint handle)
{
  const std::lock_guard lock(model_mutex);
  const auto entry = model_handles.find(handle);
  return entry == model_handles.end() ? nullptr : entry->second;
}

void assign(jint handle, const std::string* path)
{
  if (!handle)
    return;
  const std::lock_guard lock(model_mutex);
  if (path)
  {
    try
    {
      model_handles.insert_or_assign(handle, path);
    }
    catch (const std::exception&)
    {
      model_handles.erase(handle);
    }
  }
  else
    model_handles.erase(handle);
}

jint JNICALL load(JNIEnv* env, jobject object, jstring path)
{
  const auto handle = next_load(env, object, path);
  if (!handle)
    return handle;
  if (!path || env->ExceptionCheck())
  {
    assign(handle, nullptr);
    return handle;
  }

  const char* chars = env->GetStringUTFChars(path, nullptr);
  if (!chars)
  {
    assign(handle, nullptr);
    return handle;
  }
  std::string filename;
  try
  {
    filename = chars;
  }
  catch (const std::exception&)
  {
    log("Aircraft model path could not be recorded.");
  }
  env->ReleaseStringUTFChars(path, chars);
  try
  {
    std::replace(filename.begin(), filename.end(), '\\', '/');
    auto lower = filename;
    std::transform(lower.begin(), lower.end(), lower.begin(), [](unsigned char c) { return std::tolower(c); });
    const std::lock_guard lock(model_mutex);
    if (lower.starts_with("3do/plane/") && lower.find("cockpit") == std::string::npos)
    {
      model_handles[handle] = &*model_paths.insert(std::move(filename)).first;
      static bool reported;
      if (!reported)
        log("Aircraft exterior mesh detected.");
      reported = true;
    }
    else
      model_handles.erase(handle);
  }
  catch (const std::exception&)
  {
    assign(handle, nullptr);
  }
  return handle;
}

jint JNICALL load_subtree(JNIEnv* env, jobject object, jint parent)
{
  auto handle = next_load_subtree(env, object, parent);
  assign(handle, model(parent));
  return handle;
}

jint JNICALL load_subtree_loc(JNIEnv* env, jobject object, jint parent, jdoubleArray loc)
{
  auto handle = next_load_subtree_loc(env, object, parent, loc);
  assign(handle, model(parent));
  return handle;
}

void JNICALL render(JNIEnv* env, jobject object, jint handle)
{
  struct RestorePath
  {
    const std::string* previous;
    ~RestorePath() { active_model = previous; }
  } restore{active_model};
  active_model = model(handle);
  if (active_model)
  {
    static std::atomic_flag reported;
    if (!reported.test_and_set())
      log("Aircraft exterior render detected.");
  }
  next_render(env, object, handle);
}

template<class Fn>
FARPROC chain(Fn& next, Fn wrapper, FARPROC target)
{
  if (target == reinterpret_cast<FARPROC>(wrapper))
    return target;
  if (next && next != reinterpret_cast<Fn>(target))
    return target;
  next = reinterpret_cast<Fn>(target);
  return reinterpret_cast<FARPROC>(wrapper);
}

}

const std::string* current_aircraft()
{
  if (core_aircraft_path)
  {
    const char* path = core_aircraft_path();
    if (!path)
      return nullptr;
    if (active_model && *active_model == path)
      return active_model;
    const std::lock_guard lock(model_mutex);
    active_model = &*model_paths.emplace(path).first;
    return active_model;
  }
  return active_model;
}

FARPROC wrap_mesh_proc(const char* name, FARPROC next)
{
  std::string_view symbol(name);
  if (symbol.starts_with('_'))
    symbol.remove_prefix(1);
  constexpr std::string_view prefix = "Java_com_maddox_il2_engine_HierMesh_";
  if (!symbol.starts_with(prefix))
    return next;
  symbol.remove_prefix(prefix.size());
  symbol = symbol.substr(0, symbol.find('@'));
  if (symbol == "Load")
    return chain(next_load, load, next);
  if (symbol == "LoadSubtree")
    return chain(next_load_subtree, load_subtree, next);
  if (symbol == "LoadSubtreeLoc")
    return chain(next_load_subtree_loc, load_subtree_loc, next);
  if (symbol == "Render")
    return chain(next_render, render, next);
  return next;
}

}
