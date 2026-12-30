"""Record native build inputs, including reused targets and unavailable history."""

import hashlib
import json
import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# build_macos.py calls bind_build_dir(BUILD_DIR) right after resolving the
# target dir (--platform/--arch/host). Until then REPORT stays at its default
# so standalone imports and the macOS/Linux ARM64 defaults are unchanged.
_build_dir = None


def bind_build_dir(build_dir):
    global _build_dir, REPORT
    _build_dir = Path(build_dir)
    REPORT = _build_dir / 'build-manifest.json'


def _manifest_dir():
    return _build_dir.name if _build_dir is not None else 'build_macos'


REPORT = ROOT / _manifest_dir() / 'build-manifest.json'
ARCHIVE = '60b02ec56fa93e1b700b776ba6e1081d2099df3f'
EXTERNAL = ('thirdparty/vphysics-jolt/joltphysics/src', 'thirdparty/vphysics-jolt')
RUN_ID = uuid.uuid4().hex[:12]
STARTED_AT = datetime.now(timezone.utc).isoformat(timespec='seconds')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def file_sha(path):
    try:
        return sha(path)
    except OSError:
        return None


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def rel(path):
    try:
        return str(Path(path).relative_to(ROOT))
    except ValueError:
        return str(path)


def git(*args, cwd=ROOT):
    return subprocess.check_output(['git', *args], cwd=cwd, text=True,
                                   stderr=subprocess.DEVNULL).rstrip('\n')


@cache
def snapshot():
    errors = []

    def attempt(label, *args, cwd=ROOT):
        try:
            return git(*args, cwd=cwd)
        except (OSError, subprocess.CalledProcessError) as exc:
            errors.append(f'{label}: {exc}')
            return ''

    head = attempt('head', 'rev-parse', 'HEAD') or None
    branch = attempt('branch', 'rev-parse', '--abbrev-ref', 'HEAD') or None
    if branch == 'HEAD':
        branch = None
    external = {}
    for directory in EXTERNAL:
        repo = ROOT / directory
        if not (repo / '.git').exists():
            continue
        external[directory] = {
            'commit': attempt(f'external {directory}', 'rev-parse', 'HEAD', cwd=repo) or None,
            'changes': attempt(f'external {directory} status', 'status', '--short',
                               cwd=repo).splitlines(),
        }
    patch = ROOT / 'patches/vphysics-jolt.patch'
    vjolt = external.get('thirdparty/vphysics-jolt')
    if vjolt is not None and patch.is_file():
        try:
            diff = subprocess.check_output(['git', 'diff', 'HEAD'],
                                           cwd=ROOT / 'thirdparty/vphysics-jolt')
            vjolt['matches_patch'] = diff == patch.read_bytes()
        except (OSError, subprocess.CalledProcessError) as exc:
            errors.append(f'vphysics-jolt patch: {exc}')
            vjolt['matches_patch'] = None
        vjolt['patch_sha256'] = file_sha(patch)
    port_paths = attempt('port', 'diff', '--name-only', ARCHIVE).splitlines()
    history_available = bool(head) and not any(
        error.startswith('port:') for error in errors)
    try:
        compiler = subprocess.check_output(['/usr/bin/clang', '--version'],
                                           text=True).splitlines()[0]
    except (OSError, subprocess.CalledProcessError, IndexError):
        compiler = None
    return {
        'run_id': RUN_ID,
        'started_at': STARTED_AT,
        'branch': branch,
        'head': head,
        'history_available': history_available,
        'errors': errors,
        'working_changes': attempt('status', 'status', '--short').splitlines(),
        'port_paths': port_paths,
        'external': external,
        'compiler': compiler,
        'driver_sha256': file_sha(ROOT / 'build_macos.py'),
        'provenance_sha256': file_sha(ROOT / 'build_provenance.py'),
    }


@cache
def origins():
    snap = snapshot()
    if not snap['history_available']:
        return None
    try:
        layers = dict.fromkeys(git('ls-tree', '-r', '--name-only', ARCHIVE).splitlines(),
                               'archive')
    except (OSError, subprocess.CalledProcessError):
        return None
    layers.update(dict.fromkeys(snap['port_paths'], 'port'))
    return layers


@cache
def source(path):
    path = Path(path)
    name = rel(path)
    layer = next((directory for directory in EXTERNAL if name.startswith(directory + '/')), None)
    if layer is None:
        layers = origins()
        layer = 'unknown' if layers is None else layers.get(name, 'port')
    return {'origin': layer, 'sha256': file_sha(path)}


def load_report():
    if not REPORT.exists():
        return {'archive': ARCHIVE, 'targets': {}}
    try:
        report = json.loads(REPORT.read_text())
    except (OSError, ValueError):
        return {'archive': ARCHIVE, 'targets': {}}
    if not isinstance(report, dict) or not isinstance(report.get('targets'), dict):
        return {'archive': ARCHIVE, 'targets': {}}
    return report


def write_report(report):
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2) + '\n')


def mark_package_stale(report, name):
    package = report.get('package')
    if not isinstance(package, dict):
        return
    package['stale'] = True
    invalidated = package.get('invalidated_by')
    if not isinstance(invalidated, list):
        invalidated = []
    if name not in invalidated:
        invalidated.append(name)
    package['invalidated_by'] = invalidated
    package['invalidated_at'] = now()


def record(name, output, files, missing, tasks, command, excluded=(), provider=None):
    report = load_report()
    mark_package_stale(report, name)
    report['targets'][name] = {
        'checkout': snapshot(),
        'recorded_at': now(),
        'provider': provider,
        'output': rel(output),
        'sha256': file_sha(output),
        'sources': {rel(f): source(f) for f in files},
        'excluded': list(excluded),
        'skipped_missing': [rel(f) for f in missing],
        'recompiled': [rel(task[0]) for task in tasks],
        # Keep object arguments: link order decides which archive member satisfies a symbol.
        'link': [arg.replace(str(ROOT) + '/', '') for arg in command],
        'static_inputs': {Path(arg).name: file_sha(arg) for arg in command
                          if arg.endswith('.a') and Path(arg) != Path(output)},
    }
    write_report(report)


def record_output(name, output, command=(), provider=None):
    """Record one already-built output without recompiling it.

    build_target() relinks and records every time it runs, so a target
    whose objects are up to date still gets a fresh record on a normal
    `build_macos.py <target> app` invocation. The packaged app path runs
    only `app`, though: it copies pre-built outputs from the build tree,
    and a tree built before provenance recording existed (or built by a
    target list that skipped a module) has outputs with no record at
    all. The resulting UNVERIFIED is then indistinguishable from a
    genuinely unknown binary, and the physics provider (keyed on the
    vphysics target's static_inputs) can never resolve.

    This records exactly what record() would for the current bytes --
    the output hash plus the .a inputs of the link command the target
    definition implies -- and marks it 'synthesized' so a reader can
    tell it apart from a record captured at link time. It never
    overwrites an existing record: a real link-time record (with its
    checkout snapshot and source hashes) always wins.
    """
    report = load_report()
    if report['targets'].get(name):
        return False
    output = Path(output)
    mark_package_stale(report, name)
    report['targets'][name] = {
        'checkout': snapshot(),
        'recorded_at': now(),
        'provider': provider,
        'output': rel(output),
        'sha256': file_sha(output),
        'sources': {},
        'excluded': [],
        'skipped_missing': [],
        'recompiled': [],
        'link': [arg.replace(str(ROOT) + '/', '') for arg in command],
        'static_inputs': {Path(arg).name: file_sha(arg) for arg in command
                          if arg.endswith('.a') and Path(arg) != output},
        'synthesized': True,
    }
    write_report(report)
    return True


def package(resources, transforms=None):
    """Record a macOS app package (mirror of package_linux() for Mach-O).

    `resources` is Contents/Resources; `transforms` maps
    game-relative path -> pre-relink (built) SHA256 captured by
    build_app before _relink_bundle/_sign_bundle. The manifest hashes
    SHIPPED (post-relink, post-sign) bytes, which never equal the
    pre-transform build-record hashes, so a pure hash join marks every
    relinked binary (and the physics provider) unverified. Instead,
    first-party targets join by their recorded output path/basename --
    only for files whose basename is a known first-party output -- and
    both hashes plus the transform are retained. A joined target whose
    built hash disagrees with its record never claims a match (stays
    UNVERIFIED); genuinely unrecorded dependencies (bundled lib/)
    stay UNVERIFIED. No hash equality is fabricated.
    """
    resources = Path(resources)
    report = load_report()
    transforms = transforms or {}
    # Recorded outputs keyed by basename, plus exact recorded paths.
    by_basename = {}
    exact_outputs = {}
    for name, target in report['targets'].items():
        output = target.get('output') or ''
        exact_outputs[output] = name
        if output:
            by_basename.setdefault(Path(output).name, []).append(name)
    known = {target['sha256']: name for name, target in report['targets'].items()
             if target.get('sha256')}
    binaries = {}
    game = resources / 'game'
    paths = [p for p in [game / 'portal2_osx', *sorted(game.rglob('*.dylib'))]
             if p.is_file()]
    for path in paths:
        rel_path = str(path.relative_to(game))
        digest = sha(path)
        built = transforms.get(rel_path)
        # 1) Exact hash match (unaltered file, or no transform supplied).
        target = known.get(digest)
        via = 'hash' if target else None
        # 2) Recorded-output join for first-party basenames only.
        if target is None and built is not None:
            candidates = by_basename.get(path.name, [])
            matched = [name for name in candidates
                       if report['targets'].get(name, {}).get('sha256') == built]
            if matched:
                target = matched[0]
                via = 'recorded_output'
            elif exact_outputs.get(str(path)) in candidates:
                # Same recorded path, hash disagrees: no fabricated
                # match -- the built-vs-record mismatch stays visible.
                target = None
        if target is None:
            target = 'UNVERIFIED'
            print(f'  [WARN] No matching build record for {path.name}')
        deps = subprocess.check_output(['otool', '-L', path], text=True).splitlines()[1:]
        entry = {'target': target, 'sha256': digest,
                 'otool': [line.strip() for line in deps]}
        if built is not None:
            entry['built_sha256'] = built
            entry['transform'] = ('install_name_tool + builder path removed + codesign -s -'
                                  if built != digest
                                  else 'none (bytes unchanged)')
            entry['transform_via'] = via or 'unverified'
        binaries[rel_path] = entry
    physics = binaries.get('bin/vphysics.dylib', {}).get('target')
    inputs = report['targets'].get(physics, {}).get('static_inputs', {})
    provider = _physics_provider(inputs)
    print(f'  Physics: {provider}')
    report['package'] = {
        'checkout': snapshot(),
        'recorded_at': now(),
        'stale': False,
        'invalidated_by': [],
        'platform': 'macos',
        'binaries': binaries,
        'physics': provider,
        'transforms': transforms,
        'launcher_sha256': file_sha(resources.parent / 'MacOS/Portal 2'),
    }
    write_report(report)
    (resources / REPORT.name).write_bytes(REPORT.read_bytes())


def _elf_needed(path):
    """DT_NEEDED entries of one ELF, via readelf -d (objdump fallback)."""
    readelf = shutil.which('readelf')
    if readelf:
        try:
            out = subprocess.check_output([readelf, '-d', str(path)],
                                          text=True, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.CalledProcessError):
            out = ''
        else:
            return [line.split('[')[-1].rstrip(']').strip()
                    for line in out.splitlines() if '(NEEDED)' in line]
    objdump = shutil.which('objdump')
    if objdump:
        try:
            out = subprocess.check_output([objdump, '-p', str(path)],
                                          text=True, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.CalledProcessError):
            return []
        return [line.split()[-1] for line in out.splitlines()
                if line.split()[:1] == ['NEEDED']]
    return []


def _physics_provider(inputs):
    """Physics provider label from a target's static-input names."""
    if 'libjoltphysics.a' in inputs:
        return 'VPhysics-Jolt + Jolt Physics (replacement)'
    if 'libivp_physics.a' in inputs:
        return 'IVP/Havok (ivp/ and vphysics/)'
    return 'unknown'


def package_linux(pkg, transforms=None):
    """Record a Linux runtime package (mirror of package() for ELF).

    `pkg` is the packaged tree root (portal2_linux, bin/, portal2/bin/,
    lib/, run.sh). Writes build-manifest.json into
    the package and records physics provider the same way package() does,
    keyed on the same static-input names, so an IVP build can never be
    mislabelled Jolt (or vice versa) in either package.

    `transforms` maps package-relative path -> pre-patchelf (built)
    SHA256 captured by build_linux_app before _linux_relink. The
    manifest hashes SHIPPED (post-patchelf) bytes, which never equal the
    pre-patchelf build-record hashes, so a pure hash join marks every
    first-party binary (and the physics provider) unknown. Instead,
    first-party targets join by their recorded output path/basename --
    only for files whose basename is a known first-party output -- and
    both hashes plus the patchelf transform are retained. A joined
    target whose built hash disagrees with its record never claims a
    match (stays UNVERIFIED); genuinely unrecorded dependencies
    (bundled lib/) stay UNVERIFIED. No hash equality is fabricated.
    """
    pkg = Path(pkg)
    report = load_report()
    transforms = transforms or {}
    # Recorded outputs keyed by basename, plus exact recorded paths.
    by_basename = {}
    exact_outputs = {}
    for name, target in report['targets'].items():
        output = target.get('output') or ''
        exact_outputs[output] = name
        if output:
            by_basename.setdefault(Path(output).name, []).append(name)
    known = {target['sha256']: name for name, target in report['targets'].items()
             if target.get('sha256')}
    binaries = {}
    # Versioned SONAMEs (libcurl.so.4, libSDL2-2.0.so.0) live in lib/ and
    # must be recorded too: '*.so' alone would silently omit them.
    paths = [pkg / 'portal2_linux',
             *sorted(p for p in pkg.rglob('*.so*') if p.is_file())]
    paths = [p for p in paths if p.is_file()]
    for path in paths:
        rel_path = str(path.relative_to(pkg))
        digest = sha(path)
        built = transforms.get(rel_path)
        # 1) Exact hash match (unaltered file, or no transform supplied).
        target = known.get(digest)
        via = 'hash' if target else None
        # 2) Recorded-output join for first-party basenames only.
        if target is None and built is not None:
            candidates = by_basename.get(path.name, [])
            matched = [name for name in candidates
                       if report['targets'].get(name, {}).get('sha256') == built]
            if matched:
                target = matched[0]
                via = 'recorded_output'
            elif exact_outputs.get(str(path)) in candidates:
                # Same recorded path, hash dis/agrees: no fabricated
                # match -- the built-vs-record mismatch stays visible.
                target = None
        if target is None:
            target = 'UNVERIFIED'
            print(f'  [WARN] No matching build record for {path.name}')
        entry = {'target': target, 'sha256': digest, 'needed': _elf_needed(path)}
        if built is not None:
            entry['built_sha256'] = built
            entry['transform'] = ('patchelf' if built != digest
                                  else 'none (bytes unchanged)')
            entry['transform_via'] = via or 'unverified'
        binaries[rel_path] = entry
    physics = binaries.get('bin/vphysics.so', {}).get('target')
    inputs = report['targets'].get(physics, {}).get('static_inputs', {})
    provider = _physics_provider(inputs)
    print(f'  Physics: {provider}')
    report['package'] = {
        'checkout': snapshot(),
        'recorded_at': now(),
        'stale': False,
        'invalidated_by': [],
        'platform': 'linux',
        'binaries': binaries,
        'physics': provider,
        'transforms': transforms,
        'launcher_sha256': file_sha(pkg / 'run.sh'),
    }
    write_report(report)
    (pkg / REPORT.name).write_bytes(REPORT.read_bytes())
