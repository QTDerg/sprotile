"""Stage a Sprotile Extension and publish it after Blender install checks."""
from pathlib import Path
import argparse
import ast
import hashlib
import json
import os
import shutil
import sys
import tempfile
import tomllib
import zipfile
from build import build

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT/'tests'))
from sprotile_loader import PACKAGE, release_inputs_hash, source_hash  # noqa: E402

MANIFEST = PACKAGE/'blender_manifest.toml'
REQUIRED_BLENDERS = ('4.4', '5.1', '5.2')


def bl_info():
    module = ast.parse((PACKAGE/'__init__.py').read_text(encoding='utf-8'))
    return ast.literal_eval(next(node.value for node in module.body if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == 'bl_info' for t in node.targets)))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def require_blenders(versions):
    tested = {'.'.join(version.split()[0].split('.')[:2]) for version in versions}
    missing = [version for version in REQUIRED_BLENDERS if version not in tested]
    require(not missing, f"missing Blender {', '.join(missing)}")


def validate_release(validation):
    info = bl_info()
    version = '.'.join(map(str, info['version']))
    manifest = tomllib.loads(MANIFEST.read_text(encoding='utf-8'))
    minimum = '.'.join(map(str, info['blender']))
    require(manifest['version'] == version, 'blender_manifest.toml and bl_info disagree on the version')
    require(manifest['blender_version_min'] == minimum, 'bl_info and the manifest disagree on the minimum Blender')
    require(validation['version'] == version, 'validation.json is for another version; run the quality suite')
    require(validation['source_sha256'] == source_hash(),
            'the sprotile package changed after validation; run the quality suite')
    require(validation.get('release_inputs_sha256') == release_inputs_hash(ROOT),
            'release inputs are missing or changed after validation; run the quality suite')
    require(validation['all_passed'] and all(run['all_passed'] for run in validation['runs']),
            'validation.json records failures')
    require_blenders(run['blender'] for run in validation['runs'])
    return version


def build_candidate(stage, validation):
    version = validate_release(validation)
    archive = build(ROOT, stage)
    require(archive.name == f'Sprotile-{version}.zip', 'version changed while building the candidate')
    validate_release(validation)
    return archive


def publish(archive, release, downloads):
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    require(release['zip'] == archive.name and release['zip_sha256'] == digest,
            'candidate ZIP differs from the checked release')
    require(release['all_passed'] and all(check['zip_sha256'] == digest and
            check['passed'] == check['total'] > 0 for check in release['package_checks']),
            'the candidate did not pass every package check')
    require_blenders(check['blender'] for check in release['package_checks'])

    dist = ROOT/'dist'
    dist.mkdir(exist_ok=True)
    destinations = [(dist/archive.name, archive.read_bytes()),
                    (dist/f"release-validation-{release['version']}.json",
                     json.dumps(release, indent=2).encode('utf-8'))]
    if downloads is not None and downloads.is_dir():
        with zipfile.ZipFile(archive) as z:
            notes = f"Sprotile-{release['version']}-Notes.txt"
            destinations.extend(((downloads/archive.name, destinations[0][1]), (downloads/notes, z.read(notes))))

    # Prepare every file before replacing any destination, including the optional mirror.
    # The previous version's ZIP and validation record remain available in dist.
    staged = []
    try:
        for target, data in destinations:
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix=f'.{target.name}.',
                                             delete=False) as stream:
                staged.append((Path(stream.name), target))
                stream.write(data)
        for temporary, target in staged:
            os.replace(temporary, target)
    finally:
        for temporary, target in staged:
            temporary.unlink(missing_ok=True)


def add_downloads_options(parser):
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--downloads', type=Path,
                       help='also copy the checked ZIP and notes to this existing folder')
    group.add_argument('--no-downloads', action='store_const', const=None, dest='downloads',
                       help='only publish to the project dist folder')


def main():
    from run_quality_suite import add_blender_options, package_verified, select_blenders

    parser = argparse.ArgumentParser(description=__doc__)
    add_blender_options(parser)
    add_downloads_options(parser)
    args = parser.parse_args()
    executables, versions = select_blenders(parser, args.blender, required=True)
    validation = json.loads((ROOT/'validation.json').read_text(encoding='utf-8'))
    return package_verified(executables, versions, validation, args.downloads)


if __name__ == '__main__':
    sys.exit(main())
