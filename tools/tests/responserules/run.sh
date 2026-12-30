#!/bin/bash
# From repository root, after python3 build_macos.py responserules.
set -eu
retail=${1:?Pass the retail portal2 content directory}
out=.amp/in/responserules-tests
mkdir -p "$out"
# Compile the exact game tokenizer, without its engine-dependent host class.
python3 - "$out/tokenizer.h" <<'PY'
from pathlib import Path
import sys
source = Path('game/server/ai_responsesystem.cpp').read_text()
start = source.index('static characterset_t\tg_BreakSetIncludingColons;')
end = source.index('\nnamespace ResponseRules', start)
Path(sys.argv[1]).write_text(source[start:end])
PY
clang++ -std=gnu++17 -O1 -g -DGNUC -DPOSIX -D_POSIX -DCOMPILER_GCC -D_OSX -DOSX -DPLATFORM_OSX \
    -DPLATFORM_64BITS -DPLATFORM_POSIX -DPORTAL2 -DUSE_POSIX_MMAP -DTIER1_STATIC_LIB -DUSE_SDL \
    -I"$out" -Icompat/arm -Ibuild_macos/compat_inc -Icommon -isystem public -isystem public/tier0 -isystem public/tier1 \
    -Ibuild_macos/libraries/include tools/tests/responserules/runtime.cpp \
    -Lbuild_macos/lib -lresponserules -ltier2 -ltier1 -lmathlib -linterfaces \
    -Lbuild_macos/game/bin -lvstdlib -ltier0 -liconv \
    -Wl,-rpath,"$PWD/build_macos/game/bin" -o "$out/runtime"
"$out/runtime" "$PWD/build_macos/game/bin/filesystem_stdio.dylib" "$retail"
