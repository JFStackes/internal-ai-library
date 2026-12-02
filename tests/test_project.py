"""Project detection and overrides through the public read-only CLI."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
OVERRIDE = '.internal-ai-library.json'


class ProjectTests(unittest.TestCase):
    def setUp(self):
        cache = ROOT / '.cache'
        cache.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=cache, prefix='project-test-')
        self.addCleanup(tmp.cleanup)
        self.target = Path(tmp.name)

    def write(self, name, text):
        (self.target / name).write_text(text)

    def run_project(self, target=None, *, error=None):
        result = subprocess.run([ROOT / 'scripts/library.sh', 'project', '--target',
                                 target or self.target], cwd=self.target,
                                capture_output=True, timeout=5)
        self.assertEqual(result.stderr, b'')
        response = json.loads(result.stdout)
        if error:
            self.assertEqual(result.returncode, 2, response)
            self.assertEqual(response['error']['code'], error)
            self.assertNotIn('components', response)
        else:
            self.assertEqual(result.returncode, 0, response)
        return response

    def test_mixed_stack_is_reproducible_and_files_are_unchanged(self):
        self.write('Dockerfile', 'FROM scratch\n')
        self.write('compose.yaml', 'services: {}\n')
        self.write('pyproject.toml', '[project]\nname = "private-python-name"\n')
        self.write('wp-config.php', 'private-config-sentinel')
        self.write('package.json', json.dumps({
            'name': 'private-package-name',
            'devDependencies': {'@wordpress/scripts': '1'},
            'scripts': {'prepare': 'touch ran-script'},
        }))
        before = {path.name: path.read_bytes() for path in self.target.iterdir()}
        response = self.run_project()
        self.assertEqual(response, self.run_project())
        self.assertEqual(response['technologies'], [
            {'technology': 'docker', 'evidence': ['Dockerfile']},
            {'technology': 'docker-compose', 'evidence': ['compose.yaml']},
            {'technology': 'node', 'evidence': ['package.json']},
            {'technology': 'python', 'evidence': ['pyproject.toml']},
            {'technology': 'wordpress', 'evidence': ['package.json', 'wp-config.php']},
        ])
        self.assertEqual(response['issues'], [])
        profiles = ['development', 'devops', 'wordpress']
        self.assertEqual(response['suggested_profiles'], profiles)
        self.assertEqual(response['profiles'], profiles)
        expected = set()
        for name in profiles:
            expected.update(json.loads((ROOT / 'profiles' / f'{name}.json').read_text())['components'])
        self.assertEqual(response['components'], sorted(expected))
        self.assertNotIn('private-', json.dumps(response))
        self.assertEqual(before, {path.name: path.read_bytes() for path in self.target.iterdir()})

    def test_ambiguous_and_unknown_stacks(self):
        self.write('README.md', 'unknown')
        unknown = {'technologies': [], 'issues': [], 'suggested_profiles': [],
                   'profiles': [], 'components': []}
        self.assertEqual(self.run_project(), unknown)
        self.write('package.json', '{}')
        self.write('pyproject.toml', '[tool.ruff]\nline-length = 100\n')
        self.assertEqual(self.run_project(), {**unknown, 'issues': [
            {'file': 'package.json', 'code': 'ambiguous_manifest'},
            {'file': 'pyproject.toml', 'code': 'ambiguous_manifest'},
        ]})

    def test_override_can_replace_profiles_and_adjust_components(self):
        self.write('compose.yml', 'services: {}\n')
        override = {'profiles': ['development'], 'include': ['sysadmin-monitor', 'systematic-debugging'],
                    'exclude': ['systematic-debugging']}
        self.write(OVERRIDE, json.dumps(override))
        response = self.run_project()
        self.assertEqual(response['suggested_profiles'], ['devops'])
        self.assertEqual(response['profiles'], ['development'])
        self.assertIn('sysadmin-monitor', response['components'])
        self.assertNotIn('systematic-debugging', response['components'])
        self.assertNotIn('docker-compose-patterns', response['components'])
        self.write(OVERRIDE, '{"profiles":[],"include":["sysadmin-monitor"]}')
        self.assertEqual(self.run_project()['components'], ['sysadmin-monitor'])
        self.write(OVERRIDE, '{"exclude":["docker-compose-patterns"]}')
        self.assertEqual(self.run_project()['profiles'], ['devops'])
        self.assertNotIn('docker-compose-patterns', self.run_project()['components'])

    def test_bad_override_fails_closed(self):
        for bad in ('{"profiles":["../../elsewhere"]}', '{"include":["missing"]}',
                    '{"include":["sysadmin-monitor","sysadmin-monitor"]}',
                    '{"exclude":"sysadmin-monitor"}', '{"command":"install"}', '{'):
            with self.subTest(bad=bad):
                self.write(OVERRIDE, bad)
                self.run_project(error='invalid_profile')

    def test_unsafe_marker_and_manifest_are_ignored_and_override_is_rejected(self):
        self.write('decoy', '{"name":"redirected"}')
        (self.target / 'compose.yaml').symlink_to('decoy')
        (self.target / 'package.json').symlink_to('decoy')
        os.mkfifo(self.target / 'pyproject.toml')
        response = self.run_project()
        self.assertEqual(response['technologies'], [])
        self.assertEqual(response['issues'], [
            {'file': 'compose.yaml', 'code': 'unsafe_marker'},
            {'file': 'package.json', 'code': 'unusable_manifest'},
            {'file': 'pyproject.toml', 'code': 'unusable_manifest'},
        ])
        (self.target / OVERRIDE).symlink_to('decoy')
        self.run_project(error='invalid_profile')

    def test_manifest_read_limits(self):
        self.write('package.json', '{"name":"detected-if-read"}' + ' ' * 65536)
        self.assertEqual(self.run_project()['issues'], [
            {'file': 'package.json', 'code': 'unusable_manifest'},
        ])
        self.write(OVERRIDE, '{}' + ' ' * 16384)
        self.run_project(error='invalid_profile')

    def test_invalid_target(self):
        self.run_project(self.target / 'missing', error='invalid_target')
        alias = self.target / 'alias'
        alias.symlink_to(self.target, target_is_directory=True)
        self.run_project(alias, error='invalid_target')
