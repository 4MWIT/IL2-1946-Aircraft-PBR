# Aircraft PBR 0.3 for IL-2 Sturmovik: 1946

Aircraft PBR gives exterior aircraft separate finishes for painted metal, bare aluminum, plywood and fabric. It builds material masks from the game's SFS model geometry. Stock national insignia and squadron markings retain their original color and transparency and receive their own soft paint highlight.

[Download the Windows installer (.zip)](https://github.com/4MWIT/IL2-1946-Aircraft-PBR/releases/download/v0.3/IL2GE-Aircraft-PBR-Setup-0.3.zip)

## Windows Setup

Aircraft PBR is a standalone add-on for 32-bit IL2GE. It needs a Selector that reads `[JVM]` options from `il2fb.ini` and a 32-bit Java runtime that loads `-Xrun` modules through `JVM_OnLoad`. The SAS IL-2 Selector and Java 1.3.1 are verified. HDR Hybrid Clouds is optional. Enable IL2GE object shaders and use OpenGL. Remaster already includes a separate, integrated Aircraft PBR renderer.

Verified IL2GE builds are 0.1.0, 0.2.0 and 0.3.0 and the GNU and LLVM Windows CI builds for `99f6f3d`, `1c47bf9` and `586e606e`. Setup also accepts unofficial, rebuilt and newer releases that expose the 32-bit IL2GE interface, regardless of the version number or file hash. Other Selector and Java builds can qualify by their interfaces as well. Setup labels these matches **Untested**: it checks for the required interfaces on disk, but cannot verify the rendered result. Aircraft PBR only patches object shaders it recognizes and retries with the original sources if compilation or linking fails.

1. Close IL-2. If the older replacement-based Aircraft PBR is active, disable it in JSGME first.
2. Extract `IL2GE-Aircraft-PBR-Setup-0.3.zip` and run the Setup EXE. Select the folder that contains `il2fb.exe` and `JSGME.exe`.
3. Click **Install to JSGME**, then **Enable in JSGME**. If JSGME is already open, use **Tasks → Refresh lists** in JSGME and enable **IL2GE Aircraft PBR** there. Setup refreshes its copy of `il2fb.ini` when the Selector configuration changes while the mod is disabled.
4. Start IL-2 as usual with `il2fb.exe`. Press **Home** while an aircraft is being rendered to toggle **Stock (1/2)** and **Top PBR (2/2)**. Top PBR uses the lighting model from Remaster's **Physical PBR (3/3)** with the host aircraft skin and the add-on's material mask. The runtime log is `il2ge/aircraft-pbr.log` in the game folder.

To update an enabled copy of the standalone add-on, close IL-2, open the new Setup, and click **Update Aircraft PBR**. JSGME can stay open and the mod stays enabled. Setup updates the active and staged renderer files in place and keeps both copies of your material rules and Selector settings. If the mod is disabled, use **Refresh JSGME Package** instead. Skin alpha still controls cutouts and transparency.

The mod adds its own files under `il2ge/addons/aircraft-pbr/` and one option in the Selector's `[JVM]` section. The Selector starts the add-on from `bin/../il2ge/addons/aircraft-pbr/aircraft_pbr.dll`. Existing DLLs, IL2GE shaders and HDR Hybrid Clouds files remain intact. Shader changes are applied in memory to recognized object shaders.

To roll back, close the JSGME window and use **Disable in JSGME** in Setup. JSGME removes the add-on and Setup preserves changes made to `il2fb.ini` while the mod was active. If you disable the mod directly in an open JSGME window, save your `il2fb.ini` edits first: JSGME restores its saved copy. If another mod also stages `il2fb.ini`, enable that mod before Aircraft PBR and disable Aircraft PBR first when rolling back.

## Material rules

Edit `il2ge/addons/aircraft-pbr/pbr_aircraft_materials.ini` inside the staged JSGME mod, then enable the mod again. Set `[Aircraft PBR]` → `Enabled=0` to start with stock lighting. Restart the game after editing the INI.

```ini
[Family:I-16*]
default   = wood
Engine*   = metal
Wing*In*  = wood
Wing*Mid* = fabric
Wing*Out* = fabric
```

- Family names match model folders under `3DO/Plane/`. Keys match whole part names from `hier.him`. Patterns accept `*` and `?` and are case-insensitive.
- The most specific matching family replaces the general one. `[Family:*]` is the fallback. The Ju 87 uses `satin_metal` throughout the fuselage, including both sides of the seam.
- `metal` is painted metal; `bare_metal` and `satin_metal` use a metallic response with different roughness. `wood` models painted plywood, and `fabric` models matte doped fabric.
- Masks are generated from the model geometry. No hand-painted PNG masks are used. Stock markings are a separate overlay and do not sample the airframe mask.

## Building from source

`Source/` in the Setup archive and `IL2GE-Aircraft-PBR-source.zip` contain the add-on source, the editable rules and the patch that supplies the shared mask generator and material code. Extract the source outside the game folder. For the native build use Python 3, a JDK with Windows JNI headers, and a 32-bit MinGW-w64 compiler with C++23 (built with LLVM MinGW).

In PowerShell, from the extracted source directory:

```powershell
git -c core.autocrlf=false clone https://gitlab.com/vrresto/il2ge.git upstream
git -C upstream config core.autocrlf false
git -C upstream checkout 586e606e025cc7c34a3ea8c354a810d3cc74a1ff
git -C upstream apply (Resolve-Path aircraft-pbr-586e606e.patch).Path
python aircraft-pbr-addon/build_addon.py --upstream upstream `
    --compiler C:/path/to/i686-w64-mingw32-g++.exe --jdk $env:JAVA_HOME `
    --output build/il2ge/addons/aircraft-pbr
Copy-Item il2ge/addons/aircraft-pbr/pbr_aircraft_materials.ini build/il2ge/addons/aircraft-pbr/
```

The outputs are `aircraft_pbr.dll`, `aircraft_material.glsl` and the material INI. The upstream patch is a build dependency for the add-on; only these three files and the Selector option are needed for the runtime. The Setup packager also requires PyInstaller, pywin32, and Python with Tk. In the project checkout, run `python tools/build_aircraft_pbr_setup.py --help` for its build inputs.
