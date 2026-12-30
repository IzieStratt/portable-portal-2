Minimal loose materials for native-map-tool compile tests.

The retail install keeps its materials inside pak01 VPKs, which only the engine can read. VBSP
needs a material for every brush side, so these minimal VMTs (and matching placeholder VTFs made
by test map generation) let a sealed test map compile from the isolated tools/game tree.

Lighting note: the tools run materialsystem with shaderapiempty, so stdshader_dx9 never loads
and LightmappedGeneric never sets MATERIAL_VAR2_LIGHTING_LIGHTMAP. VBSP therefore flags every
texinfo SURF_NOLIGHT and VRAD writes empty light lumps unless vbsp is run with -lightifmissing
(and vrad with -both for HDR lump 53). With those flags the smoke map produces 14208-byte
LDR (lump 8) and HDR (lump 53) lighting. toolsnodraw is UnlitGeneric and never lights, so the
smoke map uses only LightmappedGeneric dev materials on all faces.
