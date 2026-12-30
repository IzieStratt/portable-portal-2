# What counts as an asset

`tools/assets.py pack` takes only the file types listed here, and stops at any other. The lists in the script and this page change together.

Cloud downloads use a private bucket with signed requests. [Retail files](../docs/build.md#retail-files) describes the environment variables. The `test-assets/` folder holds both the game archive and the compiled shader archive. Website releases and their clean-up must leave this folder alone.

**An asset is data that Valve made for the game and that the game or its map tools read:** models, textures, sounds, movies, levels, text, fonts and tables of settings. Three rules decide the rest:

- **Programs are never assets.** That covers executables, libraries and anything else a processor runs. The script also refuses a file that starts like a program, whatever its name.
- **What can be built from source is not an asset.** It belongs in the build. That covers the 371 compiled shaders (`.vcs`), which `tools/shaders/build.py` makes.
- **A file that nothing reads is not an asset,** even when Steam installs it.

A type is **borderline** when it breaks one of these rules in part, or when it is closer to code or engine settings than to art. Borderline types stay in the bundle.

The counts are from Steam build 25240193: 2,401 files, plus 31,330 inside the four VPKs and 71,781 inside the maps. "Nothing" under "Read by" means that no code in this repository names the type or the file. It was found by reading code, not by watching the game. The leak has no copy of any of these files, except eight cursors in `hammer/res`. "Source" below says when it has something to make them from.

## Assets

| Type | Files | MB | What it is | Read by |
| --- | --- | --- | --- | --- |
| `.vpk` | 361 | 7,165.6 | Valve's package, four in 361 parts. Its contents are counted below. | File system |
| `.bsp` | 118 | 2,977.6 | Compiled level | Engine |
| `.vmf` | 114 | 5.6 | Level pieces for the map compiler, all in `sdk_content` | `vbsp` |
| `.mdl` | 2,350 | 90.6 | Model | Engine |
| `.vvd` | 2,341 | 676.4 | Model vertices | Engine |
| `.vtx` | 4,519 | 308.2 | Model triangles, laid out for the graphics card | Engine |
| `.phy` | 1,077 | 3.6 | Model collision shape | Engine, `vbsp` |
| `.ani` | 69 | 274.5 | Model animation | Engine |
| `.vhv` | 63,288 | 430.1 | Baked light for the props in a level, only inside maps | Engine |
| `.vtf` | 9,078 | 3,506.1 | Texture | Material system |
| `.vmt` | 6,547 | 1.2 | Material: names a shader and its textures | Material system, map tools |
| `.pcf` | 78 | 2.1 | Particle effect | Particle system |
| `.raw` | 5 | 0.5 | Color correction table | Client |
| `.wav` | 8,626 | 3,908.7 | Sound. 2,512 of them hold MP3 data. | Sound engine |
| `.bik` | 59 | 1,632.9 | Bink movie | `avi` |
| `.image` | 3 | 2.5 | All scenes in one file, with lip sync and gestures | `scenefilecache` |
| `.vcd` | 4,860 | 4.6 | One scene as text, the source of `.image` | Client and server |
| `.dat` | 114 | 38.9 | Compiled captions in each language | Client |
| `.ttf` | 9 | 4.3 | Font | VGUI |
| `.vfont` | 11 | 1.1 | Font, lightly scrambled | VGUI |
| `.vbf` | 4 | 0.0 | Bitmap font with controller buttons | VGUI |
| `.tga` | 18 | 0.0 | Icon for file windows and old panels | VGUI |
| `.png` | 192 | 5.7 | Puzzle Maker picture | Nothing. Puzzle Maker's source is missing. |
| `.3ds` | 188 | 17.8 | Puzzle Maker model | Nothing, for the same reason |
| `.jpg` | 1 | 0.0 | Picture of the blank Puzzle Maker level | Nothing, for the same reason |
| `.cur` | 88 | 0.2 | Mouse cursor for Hammer and Puzzle Maker | Hammer |
| `.bmp` | 26 | 0.3 | Window icon, and 25 buttons of the Faceposer tool | Engine, for the window icon only |
| `.icns` | 1 | 0.1 | Mac app icon | Engine |
| `.ico` | 1 | 0.0 | Windows icon in one color | Nothing. The engine asks for `game.ico`. |

## Borderline

| Type | Files | MB | What it is | Source | What breaks without it |
| --- | --- | --- | --- | --- | --- |
| `.nut` | 106 | 3.4 | Squirrel scripts that run the levels, such as GLaDOS's lines and the order of the maps | None. The three engine scripts in the leak are others, and the build compiles them in. | The story, elevators and co-op hub |
| `.cfg` | 48 | 0.3 | 45 lists of console commands: key bindings, controller setups, difficulty. The other three are described below. | None | Default keys, difficulty and controllers |
| `.txt` | 633 | 152.7 | 394 files of translated text. The rest names sounds, surfaces, weapons, captions, video defaults and other tables. | None | The game does not start, or has no sound or text |
| `.res` | 525 | 2.5 | Layout of menus, the HUD and screens in levels, and lists of game events | None | Menus, the HUD and game events |
| `.ekv` | 26 | 0.0 | Scrambled settings for each speed of processor, graphics card and memory | None | Low, medium and high video settings do nothing |
| `.rc` | 1 | 0.0 | `valve.rc`, the first commands the engine runs | None | `autoexec.cfg` and commands given at launch |
| `.inf` | 3 | 0.0 | `steam.inf`, the game's version and Steam number | None | The engine stops at launch |
| `.lst` | 4 | 0.0 | Lists for the key binding menu, and the default keys | None | The key binding menu |
| `.cache` | 15 | 10.4 | Index of sound lengths and formats | The engine can write it from the sounds. | The engine reads each sound file to find out |
| `.fgd` | 4 | 0.5 | Descriptions of everything a mapper can place | None | The map tools |
| `.rad` | 1 | 0.0 | `lights.rad`, how bright each glowing texture is | None | `vrad` lights levels wrongly |

Three `.cfg` files are engine settings:

- `bin/dxsupport.cfg` (Windows) and `bin/dxsupport_mac.cfg` (Mac and Linux) are tables of fixes for graphics cards. Valve made them with `dxsupport.pl` and `dxsupport_mac.pl`, which the leak lacks. `cfg/moddefaults.txt` and `cfg/moddefaults_mac.txt`, the video defaults, come from the same scripts.
- `portal2/glbaseshaders.cfg` lists shaders to prepare at launch on Mac and Linux.

## Left out, because neither the game nor the map tools read them

Steam installs these 770 files (77 MB). `pack` skips them by name. The Mac quick tests pass without them.

| Files | Count | What they are |
| --- | --- | --- |
| `portal2/reslists` | 633 | `.lst` and `.snd` lists of what each level loads, which the engine writes with `-makereslists` |
| `.manifest` | 102 | Sounds that each level uses, only for rebuilding the sound index |
| `.lua`, `.ui` | 20 | Test menus for two menu systems that the build leaves out |
| `.swatch` | 7 | Thumbnails that Maya, a 3D modeling program, left behind |
| `.vcc` | 1 | Editor file that one color correction table was made from |
| `.vdf` | 1 | `controller.vdf`, controller buttons for Steam |
| `.gam` | 1 | `liblist.gam`, game information for the dedicated server's window, in a format older than `gameinfo.txt` |
| `.lmp` | 1 | `palette.lmp`, a color palette older than Source |
| `.cfg` | 4 | `whitelist`, `unusedcontent`, `dxsupport_override` and `dxsupport_episodic`, settings for Valve's own tools or for code that is not used |
