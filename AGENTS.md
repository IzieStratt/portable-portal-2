# AGENTS.md

Guide for agents working on this native port of Portal 2. It targets ARM64 Macs, Linux on x86-64, ARM64 and 32-bit ARM, the original 32-bit Windows, and 64-bit Windows. [docs/build.md](docs/build.md) covers setup, build commands and what works. [tools/tests/README.md](tools/tests/README.md) covers tests.

## Rules for changes

- Commit `60b02ec` is the unmodified leak. Keep `git diff 60b02ec` small, and prefer Valve's original text to a rewrite.
- Match retail behavior. Fix a class of bugs at its source, not at each place it shows up.
- Keep test-only behavior in `tools/tests`, never in game code.
- List everything you leave out, turn off, stand in for or skip in [known-gaps.txt](known-gaps.txt), and tell the owner before giving them a version with a gap marked `not-told`. Start each stand-in with `STAND_IN( "name" )` from `compat/stand_in.h`, and skip a test with `skip()` from `tools/tests/skips.py`. `tools/gaps.py` checks the list, but cannot find a stand-in that nobody marked.
- Build from source. A build fails on any prebuilt library, object file, DLL or tool that [prebuilt-allowed.txt](prebuilt-allowed.txt) does not list with a reason.
- Keep personal names, machine names, home folder paths and thread links out of files and commit messages.

## Building

[build_macos.py](build_macos.py) builds the Mac and Linux targets, and [tools/windows/build.py](tools/windows/build.py) builds 32-bit Windows, or 64-bit with `--arch x64`. On Debian 13, run `tools/build-targets.sh quick` while working and `tools/build-targets.sh all` before a merge. The Mac needs its own build.

- `tools/package.py` makes the copies people play, with or without the game files. [docs/build.md](docs/build.md) explains the difference.
- [browser/build.py](browser/build.py) builds the version for web pages. Read [its guide](browser/README.md) first. Code for the web stays in `browser/`, apart from short `__wasm__` branches.
- Name the targets you changed, such as `python3 build_macos.py server client engine`. The first build needs `all`.
- `tools/shaders/build.py` compiles the shaders on Linux, under Wine. A Mac cannot, and downloads the finished ones when `PORTAL2_FILES_URL` is set.
- Object files do not notice changed compiler flags. Add `-f` after changing them.
- `-O1` is the default. Use `--opt -f all` to measure speed.
- Mac output goes to `build_macos/game/`, Linux output to `build_linux/` (ARM64), `build_linux_x86_64/` or `build_linux_armhf/`, and Windows output to `build_windows/game/` or `build_windows_x64/game/`. Engine libraries are in `bin/`, and `client`, `server` and `matchmaking` are in `portal2/bin/`.
- After changing `compat/puzzlemaker/` or `thirdparty/xboxrecomp/`, run `functions.py` and `maps.py` in `tools/tests/puzzlemaker/`. They compare the translated Puzzle Maker with Valve's library.
- `ivp/` and `vphysics/` are matched against retail's machine code. After changing them, run `tools/matching/compile.py` and `match.py`, and check that no function stopped matching.

The build fails when a pointer is cut to 32 bits or an `int` becomes a pointer. Fix the type that is too small. An explicit `(int)(intp)` cast hides the error, so use it only for a small number stored in a pointer.

## Running and debugging

- `./start-test.sh` and `./start-fullres.sh` run a development build. **Both kill any running `portal2_osx` first, so never use them while someone is playing.**
- Their output goes to `build_macos/p2run.log`, and the engine console goes to `build_macos/game/portal2/console.log`.
- The packaged app writes to `~/Library/Application Support/Portal 2/portal2.log` and copies crash reports into `crashes/` beside it.
- macOS keeps crash reports in `~/Library/Logs/DiagnosticReports/portal2_osx*.ips`.
- On Linux, `tools/test-targets.sh quick` plays the game and checks what happens. Run it after every change, and `tools/test-targets.sh all` before a merge.
- On a Mac, automated games go through `tools/tests/campaign/run.py`, which hides the window and keeps saves apart.

## What must stay true

1. **Pass `-glmdisablemtgl` in every Mac launch command.** `togl/linuxwin/glmgr.cpp` otherwise turns on Apple's multithreaded OpenGL, which corrupts memory at random on Apple Silicon.
2. **Build `engine`, `client` and `server` with the same Puzzle Maker setting.** `PORTAL2_PUZZLEMAKER` adds virtual functions to `IBaseClientDLL`, so a mismatch makes the engine call the wrong function. It is on in every build.
3. **Do not assume that `long` or a pointer is 4 bytes.** Both are 8 on 64-bit Mac and Linux, and 4 on 32-bit ARM and 32-bit Windows. On 64-bit Windows a pointer is 8 and `long` is 4. Use fixed-size types for files and network data, and `intp` for an integer that holds a pointer. Saves, prediction and network tables describe fields by size, and the compiler does not check those sizes.
4. **Keep `-ffp-contract=off`.** Retail does not merge a multiply and an add into one step, and physics and portal clipping depend on the exact result.

## Replaced libraries

- **Video**: FFmpeg stands in for Bink in `avi/bik_ffmpeg.cpp`. The client refuses to start without it.
- **MP3**: dr_mp3 stands in for Miles, and still builds as `vaudio_miles`.
- **Steam**: off in every build. `build_macos/stubs/steam_api_stub.cpp` stands in for `steam_api` and is the switch. Code that loads Steam any other way asks `SteamAPI_IsSteamRunning` first.
- **Physics**: the matched IVP source is the default. `vphysics_jolt` builds the Jolt fallback over the same file.

The Linux tests record the game's sound and measure its pitch, length and timing. They cannot hear distortion or a bad mix, so a person has to listen to any change in how sound is mixed.
