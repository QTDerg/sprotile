"""Collect the per-Blender test reports into validation.json and verify the tested source hash."""
from pathlib import Path
import ast
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sprotile_loader import PACKAGE, release_inputs_hash, source_hash  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT/'tests/results'
ALIASES = {
    'test_curved_mapping.py': 'curved_results.json',
    'test_material_brush_fixes.py': 'material_brush_results.json',
    'test_patch_mapping.py': 'results.json',
}


def result_filename(script):
    return ALIASES.get(script, script[5:-3] + '_results.json')


def source_version():
    tree = ast.parse((PACKAGE/'__init__.py').read_text(encoding='utf-8'))
    metadata = ast.literal_eval(next(node.value for node in tree.body if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == 'bl_info' for t in node.targets)))
    return '.'.join(map(str, metadata['version']))


def expected_suites():
    return {p.name for p in (ROOT/'tests').glob('test_*.py') if p.name != 'test_release_package.py'}


def collect_run(folder, tested_source_hash, tested_inputs_hash):
    info = json.loads((folder/'run-info.json').read_text(encoding='utf-8'))
    runs = json.loads((folder/'runs.json').read_text(encoding='utf-8'))
    if info['source_sha256'] != tested_source_hash:
        raise ValueError(f'Source changed since the {info["blender"]} run')
    if info.get('release_inputs_sha256') != tested_inputs_hash:
        raise ValueError(f'Release inputs are missing or changed since the {info["blender"]} run')
    expected = expected_suites()
    assert len(runs) == len(expected) and {r['script'] for r in runs} == expected, \
        f'Missing suite runs for {info["blender"]}'
    suites = []
    for run in runs:
        script = run['script']
        try:
            data = json.loads((folder/result_filename(script)).read_text(encoding='utf-8-sig'))
            checks = data if isinstance(data, list) else data['results']
            assert checks, 'Suite returned no checks'
            passed = sum(bool(c['passed']) for c in checks)
            total = len(checks)
            if isinstance(data, dict):
                assert data.get('passed', passed) == passed and data.get('total', total) == total
            failures = [c for c in checks if not c['passed']]
        except (OSError, ValueError, KeyError, AssertionError) as error:
            passed, total, failures = 0, 1, [dict(error=str(error))]
        suites.append(dict(script='tests/'+script, passed=passed, total=total,
                           exit_code=run['exit_code'], ok=run['exit_code'] == 0 and passed == total,
                           failures=failures))
    return dict(blender=info['blender'], date=info['date'], platform=info.get('platform', 'not recorded'),
                suites=suites,
                total_passed=sum(s['passed'] for s in suites), total=sum(s['total'] for s in suites),
                all_passed=all(s['ok'] for s in suites))


def collect(selected_versions=None):
    tested_hash = source_hash()
    inputs_hash = release_inputs_hash()
    if selected_versions is None:
        folders = sorted((p for p in RESULTS.iterdir() if (p/'run-info.json').exists()),
                         key=lambda p: tuple(int(x) for x in p.name.split('.')))
    else:
        folders = [RESULTS/version for version in selected_versions]
    assert folders, 'No test runs found in tests/results'
    runs = [collect_run(folder, tested_hash, inputs_hash) for folder in folders]
    report = dict(version=source_version(), date=max(r['date'] for r in runs),
                  source_sha256=tested_hash, release_inputs_sha256=inputs_hash,
                  blenders=[r['blender'] for r in runs], runs=runs,
                  total_passed=sum(r['total_passed'] for r in runs), total=sum(r['total'] for r in runs),
                  all_passed=all(r['all_passed'] for r in runs))
    if source_hash() != tested_hash or release_inputs_hash() != inputs_hash:
        raise ValueError('Source or release inputs changed during report collection')
    (ROOT/'validation.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    for run in runs:
        print(f"Blender {run['blender']}: {run['total_passed']}/{run['total']} checks in {len(run['suites'])} suites")
    return report


if __name__ == '__main__':
    sys.exit(0 if collect()['all_passed'] else 1)
