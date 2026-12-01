"""Run every runtime suite on each Blender version, then optionally build and install-check the Extension.

With no --blender, every standard Windows install of the supported versions is used.
Each run uses a temporary copy of the source and isolated Blender settings; only the
current reports and logs are kept, in tests/results/<blender version>/.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path
import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading

from collect_validation import collect, result_filename
import sprotile_loader

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT/'tests'
RESULTS = TESTS/'results'
sys.path.insert(0, str(ROOT))
import package_release  # noqa: E402

STANDARD = r'C:\Program Files\Blender Foundation\Blender {}\blender.exe'


def default_blenders():
    found = [Path(STANDARD.format(v)) for v in package_release.REQUIRED_BLENDERS]
    return [p for p in found if p.exists()]


def blender_version(executable):
    line = subprocess.check_output([str(executable), '--version'], text=True).splitlines()[0]
    return line.removeprefix('Blender ').strip()


def short(version):
    return '.'.join(version.split()[0].split('.')[:2])


TIMEOUT = 330


def blender_environment(profile):
    profile = profile.resolve()
    temporary = profile/'temp'
    temporary.mkdir(parents=True)
    env = {name: value for name, value in os.environ.items()
           if not name.upper().startswith('BLENDER_USER_') and name.upper() not in {'TEMP', 'TMP', 'TMPDIR'}}
    # Explicit category paths win over BLENDER_USER_RESOURCES in Blender.
    env.update(BLENDER_USER_RESOURCES=str(profile), PYTHONDONTWRITEBYTECODE='1',
               TEMP=str(temporary), TMP=str(temporary), TMPDIR=str(temporary))
    return env


def launch(executable, work, script, log, env):
    command = [str(executable), '--background', '--factory-startup', '--disable-autoexec',
               '-t', '2', '--python-exit-code', '1', '--python', str(work/'tests'/script)]
    with log.open('w', encoding='utf-8') as stream:
        try:
            return subprocess.run(command, cwd=work, env=env, stdout=stream,
                                  stderr=subprocess.STDOUT, timeout=TIMEOUT).returncode
        except subprocess.TimeoutExpired:
            stream.write(f'\nSuite exceeded {TIMEOUT} seconds.\n')
            return -1


def make_sandbox(scratch):
    sandbox = Path(tempfile.mkdtemp(prefix='sprotile-check-', dir=scratch))
    work = sandbox/'project'
    (work/'tests').mkdir(parents=True)
    (work/'dist').mkdir()
    shutil.copytree(ROOT/'sprotile', work/'sprotile', ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copy2(TESTS/'sprotile_loader.py', work/'tests'/'sprotile_loader.py')
    for script in TESTS.glob('test_*.py'):
        shutil.copy2(script, work/'tests'/script.name)
    shutil.copytree(TESTS/'fixtures', work/'tests'/'fixtures', ignore=shutil.ignore_patterns('__pycache__'))
    return sandbox, work


def run_suites(executable, version, scratch, run_date, workers, baseline):
    out = RESULTS/short(version)
    out.mkdir(parents=True, exist_ok=True)
    (out/'run-info.json').unlink(missing_ok=True)
    scripts = sorted(p for p in TESTS.glob('test_*.py') if p.name != 'test_release_package.py')
    verify_baseline(baseline)
    render_lock = threading.Lock()
    sandbox, work = make_sandbox(scratch)
    try:
        package_release.require(sprotile_loader.source_hash(work/'sprotile') == baseline['source_sha256'],
                                'the source changed while copying suite inputs')
        verify_baseline(baseline)

        def run(script):
            result = out/result_filename(script.name)
            result.unlink(missing_ok=True)
            env = blender_environment(sandbox/'profiles'/script.stem)
            log = out/(script.stem+'.log')
            uses_render = 'bpy.ops.render.render' in script.read_text(encoding='utf-8-sig')
            if uses_render:
                with render_lock:
                    code = launch(executable, work, script.name, log, env)
            else:
                code = launch(executable, work, script.name, log, env)
            if script.name == 'test_modal_fixes.py':
                match = re.search(r'^MODAL_FIX_RESULTS=(\[.*\])$', log.read_text(encoding='utf-8'), re.MULTILINE)
                if match:
                    result.write_text(match[1], encoding='utf-8')
            else:
                generated = work/'tests'/result_filename(script.name)
                if generated.exists():
                    shutil.move(str(generated), result)
            print(f'  {script.name}', 'finished' if code == 0 else f'exited {code}', flush=True)
            return dict(script=script.name, exit_code=code)

        records = []
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for task in as_completed([pool.submit(run, p) for p in scripts]):
                records.append(task.result())
        records.sort(key=lambda r: r['script'])
        verify_baseline(baseline)
        (out/'runs.json').write_text(json.dumps(records, indent=2), encoding='utf-8')
        (out/'run-info.json').write_text(json.dumps(dict(date=run_date, blender=version,
            platform=platform.platform(), **baseline), indent=2), encoding='utf-8')
    finally:
        shutil.rmtree(sandbox, ignore_errors=True)


def zip_version(path):
    """(5, 12, 0) from Sprotile-5.12.0.zip, so 5.12.0 sorts after 5.9.0."""
    return tuple(int(part) for part in path.stem.split('-')[1].split('.') if part.isdigit())


def is_extension_zip(path):
    """Extensions carry a manifest; the old-copy check needs a pre-Extension add-on ZIP."""
    import zipfile
    with zipfile.ZipFile(path) as archive:
        return any(name.endswith('blender_manifest.toml') for name in archive.namelist())


def check_package(executable, version, scratch, archive, validation):
    sandbox, work = make_sandbox(scratch)
    try:
        (work/'validation.json').write_text(json.dumps(validation), encoding='utf-8')
        shutil.copy2(ROOT/'blender_manifest.toml', work/'blender_manifest.toml')
        backups = sorted((ROOT/'backups').glob('Sprotile-*.zip'), key=zip_version)
        legacy = [path for path in backups if not is_extension_zip(path)]
        previous = [path for path in backups if is_extension_zip(path)]
        env = blender_environment(sandbox/'install')
        env.update(SPROTILE_PACKAGE=str(archive))
        if legacy:
            # The last pre-Extension release, for the old-copy-still-enabled check.
            env['SPROTILE_LEGACY_PACKAGE'] = str(legacy[-1])
        if previous:
            # The rollback release, for the update-in-place check.
            env['SPROTILE_PREVIOUS_PACKAGE'] = str(previous[-1])
        upstream = ROOT/'upstream'/'sprotile.py'
        provenance = json.loads((ROOT/'upstream.json').read_text(encoding='utf-8'))
        data = upstream.read_bytes().replace(b'\r\n', b'\n')
        blob = hashlib.sha1(f'blob {len(data)}\0'.encode('ascii') + data).hexdigest()
        package_release.require(blob == provenance['blob'], 'retained upstream source differs from its Git blob')
        fixture = sandbox/'upstream-legacy'/'sprotile.py'
        fixture.parent.mkdir()
        shutil.copy2(upstream, fixture)
        env['SPROTILE_UPSTREAM_LEGACY'] = str(fixture)
        log = RESULTS/short(version)/'installer.log'
        log.parent.mkdir(parents=True, exist_ok=True)
        code = launch(executable, work, 'test_release_package.py', log, env)
        report = work/'dist'/'release-check.json'
        if code or not report.exists():
            return None
        return json.loads(report.read_text(encoding='utf-8'))
    finally:
        shutil.rmtree(sandbox, ignore_errors=True)


def current_baseline():
    return dict(source_sha256=sprotile_loader.source_hash(),
                release_inputs_sha256=sprotile_loader.release_inputs_hash())


def verify_baseline(baseline):
    package_release.require(current_baseline() == baseline,
                            'source or release inputs changed during the suite run')


def add_blender_options(parser):
    parser.add_argument('--blender', type=Path, action='append',
                        help='Blender executable to test with; repeat for several versions')


def select_blenders(parser, supplied, *, required=False):
    executables = [p.resolve(strict=True) for p in (supplied or default_blenders())]
    if not executables:
        parser.error('No Blender found; pass --blender for each version to test')
    versions = [blender_version(p) for p in executables]
    if len({short(v) for v in versions}) != len(versions):
        parser.error('Pass each Blender version once')
    if required:
        try:
            package_release.require_blenders(versions)
        except ValueError as error:
            parser.error(str(error))
    return executables, versions


def scratch_path():
    # Windows sandbox TEMP paths can contain braces, which Blender 5.2
    # interprets as render-path template expressions. Use workspace scratch.
    scratch = TESTS/'.work'
    scratch.mkdir(exist_ok=True)
    return scratch


def package_verified(executables, versions, validation, downloads):
    package_release.require_blenders(versions)
    package_release.require(len(executables) == len(versions),
                            'every Blender version must have a matching executable')
    scratch = scratch_path()
    with tempfile.TemporaryDirectory(prefix='sprotile-release-', dir=scratch) as directory:
        archive = package_release.build_candidate(Path(directory), validation)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        checks = []
        for executable, version in zip(executables, versions):
            result = check_package(executable, version, scratch, archive, validation)
            if (result is None or result['passed'] != result['total'] or result['total'] <= 0
                    or result['zip'] != archive.name or result['zip_sha256'] != digest
                    or short(result['blender']) != short(version)):
                print(f'Package check failed on Blender {version}. See tests/results/{short(version)}/installer.log.')
                return 1
            checks.append(result)
            print(f"Blender {version}: {result['passed']}/{result['total']} package checks passed", flush=True)

        package_release.validate_release(validation)
        release = dict(version=validation['version'], date=validation['date'], zip=archive.name,
                       zip_sha256=digest, source_sha256=validation['source_sha256'],
                       release_inputs_sha256=validation['release_inputs_sha256'],
                       feature_suite_reference='validation.json',
                       feature_checks_passed=validation['total_passed'], feature_checks_total=validation['total'],
                       blenders=[check['blender'] for check in checks], package_checks=checks, all_passed=True)
        package_release.publish(archive, release, downloads)
        print(ROOT/'dist'/archive.name, archive.stat().st_size)
    return 0


def main():
    global TIMEOUT
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_blender_options(parser)
    package_release.add_downloads_options(parser)
    parser.add_argument('--date', default=date.today().isoformat())
    parser.add_argument('--workers', type=int, default=2, help='suites run at once per Blender version')
    parser.add_argument('--timeout', type=int, default=TIMEOUT, help='seconds allowed per suite')
    parser.add_argument('--package', action='store_true',
                        help='after all suites pass, install-check and publish the Extension ZIP')
    args = parser.parse_args()
    date.fromisoformat(args.date)
    TIMEOUT = args.timeout
    executables, versions = select_blenders(parser, args.blender, required=args.package)
    baseline = current_baseline()
    scratch = scratch_path()
    for executable, version in zip(executables, versions):
        print(f'Blender {version}', flush=True)
        run_suites(executable, version, scratch, args.date, args.workers, baseline)
    verify_baseline(baseline)
    report = collect(short(version) for version in versions)
    if not report['all_passed']:
        return 1
    if not args.package:
        return 0

    return package_verified(executables, versions, report, args.downloads)


if __name__ == '__main__':
    sys.exit(main())
