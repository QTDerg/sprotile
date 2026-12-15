"""Host-only tests for release staging. Run with normal Python, without Blender."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import collect_validation
import run_quality_suite as runner

package = runner.package_release


class ReleaseTests(unittest.TestCase):
    def test_bundled_guide_is_current(self):
        script = Path(__file__).resolve().parents[1]/'docs'/'build_guide.py'
        subprocess.run([sys.executable, '-B', str(script), '--check'], check=True)

    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory(dir=runner.ROOT.parent))
        self.root = Path(temporary)
        self.versions = ['4.4.3', '5.1.1', '5.2.3 LTS']
        self.executables = [Path(version.split()[0]) for version in self.versions]
        self.downloads = self.root/'downloads'
        self.downloads.mkdir()
        self.dist = self.root/'dist'
        self.dist.mkdir()
        self.backup = self.root/'backups'/'Sprotile-5.17.4.zip'
        self.backup.parent.mkdir()
        self.prior = {self.dist/'Sprotile-5.17.4.zip': b'old archive',
                      self.dist/'release-validation-5.17.4.json': b'old report',
                      self.downloads/'Sprotile-5.17.4.zip': b'old download',
                      self.backup: b'rollback'}
        for path, data in self.prior.items():
            path.write_bytes(data)

        self.source = self.root/'sprotile'/'__init__.py'
        self.source.parent.mkdir()
        manifest = self.source.with_name('blender_manifest.toml')
        manifest.write_text('version = "6.0.0"\nblender_version_min = "4.4.0"\n', encoding='utf-8')
        self.notes = self.root/'docs'/'Sprotile-6.0.0-Notes.txt'
        self.notes.parent.mkdir()
        self.notes.write_bytes(b'6.0 release notes')
        (self.root/'LICENSE').write_bytes(b'license')
        self.source.write_bytes(b'add-on source')
        self.atlas = self.source.parent/'assets'/'practice-atlas.png'
        self.atlas.parent.mkdir()
        self.atlas.write_bytes(b'practice atlas fixture')
        self.guide = self.atlas.with_name('guide.html')
        self.guide.write_bytes(b'<h1>Sprotile guide</h1>')
        self.validation = dict(version='6.0.0', date='2026-11-19', total=3, total_passed=3,
                               all_passed=True, runs=[dict(blender=version, all_passed=True)
                                                      for version in self.versions],
                               source_sha256=self.source_digest(), release_inputs_sha256=self.inputs_digest())
        (self.root/'validation.json').write_text(json.dumps(self.validation), encoding='utf-8')
        self.enterContext(patch.object(runner, 'ROOT', self.root))
        self.enterContext(patch.object(runner, 'scratch_path', return_value=self.root))
        self.enterContext(patch.object(package, 'ROOT', self.root))
        self.enterContext(patch.object(package, 'MANIFEST', manifest))
        self.enterContext(patch.object(package, 'bl_info', return_value=dict(version=(6, 0, 0), blender=(4, 4, 0))))
        self.enterContext(patch.object(package, 'source_hash', side_effect=self.source_digest))
        self.enterContext(patch.object(package, 'release_inputs_hash', side_effect=self.inputs_digest))

    def source_digest(self):
        return hashlib.sha256(self.source.read_bytes()).hexdigest()

    def inputs_digest(self, root=None):
        return hashlib.sha256(self.notes.read_bytes()).hexdigest()

    def successful_install(self, executable, version, scratch, archive, validation):
        self.assertFalse((self.dist/archive.name).exists())
        self.assertFalse((self.downloads/archive.name).exists())
        return dict(blender=version, zip=archive.name, passed=8, total=8,
                    zip_sha256=hashlib.sha256(archive.read_bytes()).hexdigest())

    def verify_prior(self):
        for path, data in self.prior.items():
            self.assertEqual(path.read_bytes(), data)

    def publish(self, installer):
        with patch.object(runner, 'check_package', side_effect=installer) as checks:
            result = runner.package_verified(self.executables, self.versions, self.validation, self.downloads)
        return result, checks.call_count

    def test_successful_release_publishes_checked_bytes(self):
        self.assertEqual(self.publish(self.successful_install), (0, 3))
        self.verify_prior()
        archive = self.dist/'Sprotile-6.0.0.zip'
        self.assertEqual((self.downloads/archive.name).read_bytes(), archive.read_bytes())
        self.assertEqual((self.downloads/self.notes.name).read_bytes(), self.notes.read_bytes())
        report = json.loads((self.dist/'release-validation-6.0.0.json').read_bytes())
        self.assertEqual(report['zip_sha256'], hashlib.sha256(archive.read_bytes()).hexdigest())
        self.assertEqual(report['blenders'], self.versions)
        with zipfile.ZipFile(archive) as release:
            self.assertEqual(release.read(self.notes.name), self.notes.read_bytes())

    def test_public_checkout_build_matches_candidate_bytes_with_other_timestamps(self):
        public = self.root/'public'
        build_script = Path(package.__file__).with_name('build.py')
        for path in [package.MANIFEST, self.root/'LICENSE', self.notes, self.source, self.atlas, self.guide]:
            copy = public/path.relative_to(self.root)
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, copy)
            os.utime(copy, (1234567890, 1234567890))
            self.assertNotEqual(path.stat().st_mtime, copy.stat().st_mtime)
        shutil.copyfile(build_script, public/'build.py')
        stage = self.root/'candidate'
        stage.mkdir()
        candidate = package.build_candidate(stage, self.validation)

        command = [sys.executable, '-B', str(public/'build.py')]
        subprocess.run(command, cwd=public, check=True, capture_output=True)
        public_archive = public/'dist'/candidate.name
        self.assertEqual(public_archive.read_bytes(), candidate.read_bytes())
        subprocess.run(command, cwd=public, check=True, capture_output=True)
        self.assertEqual(public_archive.read_bytes(), candidate.read_bytes())

    def test_failed_installer_keeps_all_published_files(self):
        def fail_last(executable, version, scratch, archive, validation):
            if version == self.versions[-1]:
                return None
            return self.successful_install(executable, version, scratch, archive, validation)

        self.assertEqual(self.publish(fail_last), (1, 3))
        self.verify_prior()
        self.assertEqual(set(self.dist.iterdir()), {path for path in self.prior if path.parent == self.dist})
        self.assertEqual(set(self.downloads.iterdir()), {path for path in self.prior if path.parent == self.downloads})

    def test_an_installer_reporting_other_bytes_is_rejected(self):
        def wrong_digest(*args):
            return dict(self.successful_install(*args), zip_sha256='wrong')

        self.assertEqual(self.publish(wrong_digest), (1, 1))
        self.verify_prior()
        self.assertFalse((self.dist/'Sprotile-6.0.0.zip').exists())

    def test_rejects_source_or_inputs_changed_since_validation(self):
        for path in (self.source, self.notes):
            with self.subTest(path=path):
                original = path.read_bytes()
                path.write_bytes(original + b'changed')
                try:
                    with self.assertRaisesRegex(ValueError, 'changed after validation'):
                        self.publish(self.successful_install)
                finally:
                    path.write_bytes(original)
        self.verify_prior()

    def test_rejects_inputs_changed_during_the_install_checks(self):
        def change_inputs(*args):
            if args[1] == self.versions[-1]:
                self.notes.write_bytes(b'changed during checks')
            return self.successful_install(*args)

        with self.assertRaisesRegex(ValueError, 'changed after validation'):
            self.publish(change_inputs)
        self.verify_prior()
        self.assertFalse((self.dist/'Sprotile-6.0.0.zip').exists())

    def test_collect_rejects_input_hash_missing_or_changed(self):
        folder = self.root/'5.2'
        folder.mkdir()
        (folder/'runs.json').write_text('[]', encoding='utf-8')
        for fields in ({}, {'release_inputs_sha256': 'different'}):
            with self.subTest(fields=fields):
                info = dict(source_sha256='source', blender='5.2.3', **fields)
                (folder/'run-info.json').write_text(json.dumps(info), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'Release inputs'):
                    collect_validation.collect_run(folder, 'source', 'inputs')

    def test_child_environment_replaces_inherited_profile_and_temporary_paths(self):
        outside = str(self.root/'existing-profile')
        profile = self.root/'isolated-profile'
        inherited = dict.fromkeys(('BLENDER_USER_RESOURCES', 'BLENDER_USER_CONFIG', 'BLENDER_USER_SCRIPTS',
                                   'BLENDER_USER_EXTENSIONS', 'BLENDER_USER_DATAFILES', 'TEMP', 'TMP', 'TMPDIR'),
                                  outside)
        original = dict(inherited, BLENDER_SYSTEM_SCRIPTS='bundled-scripts', PATH='existing-path')
        with patch.dict(os.environ, original, clear=True):
            env = runner.blender_environment(profile)
            self.assertEqual(dict(os.environ), original)
        self.assertEqual({key for key in env if key.startswith('BLENDER_USER_')}, {'BLENDER_USER_RESOURCES'})
        self.assertEqual(env['BLENDER_USER_RESOURCES'], str(profile.resolve()))
        self.assertEqual({env[name] for name in ('TEMP', 'TMP', 'TMPDIR')}, {str(profile.resolve()/'temp')})
        self.assertTrue((profile/'temp').is_dir())
        self.assertEqual(env['BLENDER_SYSTEM_SCRIPTS'], 'bundled-scripts')
        self.assertEqual(env['PATH'], 'existing-path')

    def test_standalone_entry_point_installs_without_rerunning_feature_suites(self):
        with (patch.object(sys, 'argv', ['package_release.py', '--no-downloads']),
              patch.object(runner, 'select_blenders', return_value=(self.executables, self.versions)),
              patch.object(runner, 'package_verified', return_value=0) as publish):
            self.assertEqual(package.main(), 0)
            publish.assert_called_once_with(self.executables, self.versions, self.validation, None)

    def test_suite_only_entry_point_collects_just_requested_versions(self):
        with (patch.object(sys, 'argv', ['run_quality_suite.py']),
              patch.object(runner, 'select_blenders', return_value=(self.executables[:1], self.versions[:1])),
              patch.object(runner, 'current_baseline', return_value={'source_sha256': 'snapshot'}),
              patch.object(runner, 'run_suites') as run,
              patch.object(runner, 'collect', side_effect=lambda selected: dict(
                  all_passed=True, versions=list(selected))) as collect,
              patch.object(runner, 'package_verified') as publish):
            self.assertEqual(runner.main(), 0)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[-1], {'source_sha256': 'snapshot'})
            collect.assert_called_once()
            publish.assert_not_called()


if __name__ == '__main__':
    unittest.main()
