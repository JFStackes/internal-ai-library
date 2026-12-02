"""Provider v1 behavior through the public CLI and a disposable catalog."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CID = 'internal-ai-library:docker-compose-patterns'
TASK = 'Review a Docker Compose configuration'
SKILL = Path('skills/external/docker-compose-patterns')


class ProviderTests(unittest.TestCase):
    def setUp(self):
        cache = ROOT / '.cache'
        cache.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=cache, prefix='provider-test-')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for directory in ('scripts', 'catalog'):
            (self.root / directory).mkdir()
        for path in ('scripts/library.sh', 'scripts/library.py', 'catalog/components.json',
                     'catalog/files.sha256.json'):
            shutil.copy2(ROOT / path, self.root / path)
        shutil.copytree(ROOT / SKILL, self.root / SKILL)
        self.catalog_path = self.root / 'catalog/components.json'
        self.lock_path = self.root / 'catalog/files.sha256.json'
        self.catalog = json.loads(self.catalog_path.read_bytes())
        self.lock = json.loads(self.lock_path.read_bytes())
        self.original = next(record for record in self.catalog['components']
                             if record['id'] == 'docker-compose-patterns')

    def cli(self, command, *args, error=None):
        result = subprocess.run([self.root / 'scripts/library.sh', command, *args],
                                cwd=self.root, capture_output=True, timeout=5)
        self.assertEqual(result.stderr, b'')
        response = json.loads(result.stdout)
        self.assertEqual(response['contract_version'], 1)
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(response['error']['code'], error)
            self.assertNotIn('artifact', response)
        else:
            self.assertEqual(result.returncode, 0, response)
        return response, result.stdout

    def discover(self, *args, task=TASK):
        response, _ = self.cli('discover', '--contract', '1', '--task', task, *args)
        return response['candidates']

    def resolve(self, reference, error=None):
        response, _ = self.cli('resolve', '--contract', '1', '--id', reference['id'],
                               '--version', reference['version'], error=error)
        return response.get('artifact')

    def write_catalog(self):
        self.catalog_path.write_text(json.dumps(self.catalog))
        self.lock_path.write_text(json.dumps(self.lock))

    def add_skill(self, name, status='approved', **metadata):
        entry = self.root / 'skills/external' / name / 'SKILL.md'
        entry.parent.mkdir()
        entry.write_text(f'---\nname: {name}\ndescription: Fixture skill\n---\nPayload sentinel.\n')
        rel = entry.relative_to(self.root).as_posix()
        self.lock[rel] = hashlib.sha256(entry.read_bytes()).hexdigest()
        self.catalog['components'].append({
            **self.original,
            'id': name, 'name': name, 'path': entry.parent.relative_to(self.root).as_posix(),
            'upstream_path': f'skills/{name}', 'review': {'status': status},
            'discovery': {'purpose': 'Fixture Compose discovery', **metadata},
        })

    def test_round_trip_is_exact_and_read_only(self):
        before = {path.relative_to(self.root): path.read_bytes()
                  for path in self.root.rglob('*') if path.is_file()}
        candidates = self.discover('--kind', 'skill', '--host', 'codex')
        self.assertEqual(candidates, self.discover('--kind', 'skill', '--host', 'codex'))
        selected = candidates[0]
        self.assertEqual(selected['id'], CID)
        self.assertEqual(selected['approval'], 'approved')
        self.assertEqual(selected['provenance']['source'], 'docker/skills')
        artifact = self.resolve(selected['reference'])
        self.assertEqual(artifact['version'], selected['version'])
        self.assertEqual(Path(artifact['path']), self.root / SKILL / 'SKILL.md')
        self.assertTrue(Path(artifact['path']).read_bytes().startswith(b'---\n'))
        self.assertEqual(before, {path.relative_to(self.root): path.read_bytes()
                                  for path in self.root.rglob('*') if path.is_file()})
        self.assertFalse((self.root / '.codex').exists())
        self.assertFalse((self.root / '.agents').exists())

    def test_new_entry_discovered_and_quarantined_entry_hidden(self):
        name = 'compose-fixture-new'
        query = ('--host', 'CODEx', '--host-version', '0.171.0')
        self.assertEqual(self.discover(*query), [])
        self.add_skill(name, codex_versions=['0.171.0'])
        self.add_skill('compose-fixture-quarantined', status='quarantined', codex_versions=['0.171.0'])
        self.write_catalog()
        candidates = self.discover(*query)
        self.assertEqual([item['id'] for item in candidates], [f'internal-ai-library:{name}'])
        selected = candidates[0]
        self.assertNotIn('Payload sentinel', json.dumps(selected))
        self.assertIn('Payload sentinel', Path(self.resolve(selected['reference'])['path']).read_text())
        rejected = {**selected['reference'], 'id': 'internal-ai-library:compose-fixture-quarantined'}
        self.resolve(rejected, error='not_found')
        self.assertEqual(self.discover('--host-version', '0.170.0'), [])

    def test_discovery_works_when_payload_is_inaccessible(self):
        before = self.discover()
        (self.root / SKILL).chmod(0)
        self.addCleanup((self.root / SKILL).chmod, 0o755)
        self.assertEqual(self.discover(), before)
        if not os.access(self.root / SKILL, os.X_OK):
            self.resolve(before[0]['reference'], error='artifact_unavailable')

    def test_missing_entry_point_fails_resolve_but_search_still_advertises(self):
        selected = self.discover()[0]
        (self.root / SKILL / 'SKILL.md').unlink()
        self.assertEqual(self.discover()[0], selected)
        self.resolve(selected['reference'], error='artifact_unavailable')

    def test_agent_resolves_approved_adapter(self):
        relative = Path('agents/codex/devops-engineer.toml')
        (self.root / relative.parent).mkdir(parents=True)
        shutil.copy2(ROOT / relative, self.root / relative)
        selected = self.discover('--kind', 'agent', task='DevOps engineer')[0]
        self.assertEqual(selected['id'], 'internal-ai-library:agent-devops-engineer')
        self.assertEqual(Path(self.resolve(selected['reference'])['path']), self.root / relative)

    def test_modified_helper_or_extra_file_fails_integrity_check(self):
        reference = self.discover()[0]['reference']
        path = self.root / SKILL
        helper = next((path / 'scripts').iterdir())
        original = helper.read_bytes()
        helper.write_bytes(original + b'\nmodified\n')
        self.resolve(reference, error='integrity_error')
        helper.write_bytes(original)
        (path / 'unreviewed.md').write_text('extra file')
        self.resolve(reference, error='integrity_error')

    def test_changed_lock_changes_exact_version_even_at_same_source_commit(self):
        selected = self.discover()[0]
        entry = self.root / SKILL / 'SKILL.md'
        entry.write_bytes(entry.read_bytes() + b'\nReviewed fixture revision.\n')
        self.lock[entry.relative_to(self.root).as_posix()] = hashlib.sha256(entry.read_bytes()).hexdigest()
        self.write_catalog()
        changed = self.discover()[0]
        self.assertEqual(selected['provenance']['commit'], changed['provenance']['commit'])
        self.assertNotEqual(selected['version'], changed['version'])
        self.resolve(selected['reference'], error='version_mismatch')
        self.resolve(changed['reference'])

    def test_resolve_refuses_traversal_and_symlinks(self):
        reference = self.discover()[0]['reference']
        original_path = self.original['path']
        for path in ('skills/external/../../../outside', '/tmp/elsewhere'):
            with self.subTest(path=path):
                self.original['path'] = path
                self.write_catalog()
                self.resolve(reference, error='integrity_error')
        self.original['path'] = original_path
        self.write_catalog()
        entry = self.root / SKILL / 'SKILL.md'
        moved = self.root / 'moved.md'
        entry.rename(moved)
        entry.symlink_to(moved)
        self.resolve(reference, error='integrity_error')
        entry.unlink()
        moved.rename(entry)
        (entry.parent / 'unsafe-reference').symlink_to(moved)
        self.resolve(reference, error='integrity_error')

    def test_output_limits_order_and_no_matches(self):
        for index in reversed(range(12)):
            self.add_skill(f'quota-{index:02}', purpose='quota')
        self.write_catalog()
        task = 'quota'
        self.assertEqual(len(self.discover(task=task)), 5)
        response, raw = self.cli('discover', '--contract', '1', '--task', task, '--limit', '10')
        expected = [f'internal-ai-library:quota-{index:02}' for index in range(10)]
        self.assertEqual([item['id'] for item in response['candidates']], expected)
        self.assertLessEqual(len(raw), 8192)
        for record in self.catalog['components'][-12:]:
            record['discovery']['side_effects'] = 'é' * 450
        self.write_catalog()
        response, raw = self.cli('discover', '--contract', '1', '--task', task, '--limit', '10')
        ids = [item['id'] for item in response['candidates']]
        self.assertTrue(0 < len(ids) < 10)
        self.assertEqual(ids, expected[:len(ids)])
        self.assertLessEqual(len(raw), 8192)
        self.assertEqual(self.discover(task='zzunknownterm'), [])
        self.assertEqual(self.discover('--kind', 'plugin'), [])
        self.assertEqual(self.discover('--host', 'incompatible-host'), [])

    def test_request_errors_have_structured_json(self):
        self.cli('discover', '--contract', '2', '--task', TASK, error='unsupported_contract')
        for args in ([], ['--task', '!!!'], ['--task', 'x' * 1025],
                     ['--task', TASK, '--limit', '11'], ['--task', TASK, '--kind', 'invalid']):
            with self.subTest(args=args[:1]):
                self.cli('discover', '--contract', '1', *args, error='invalid_request')
        self.cli('resolve', '--contract', '1', '--id', 'unqualified',
                 '--version', 'latest', error='invalid_request')

    def test_unavailable_catalog_and_missing_lock_entry_fail_closed(self):
        reference = self.discover()[0]['reference']
        del self.lock[(SKILL / 'SKILL.md').as_posix()]
        self.write_catalog()
        self.resolve(reference, error='integrity_error')
        self.catalog_path.write_text('{broken')
        self.cli('discover', '--contract', '1', '--task', TASK, error='provider_unavailable')


if __name__ == '__main__':
    unittest.main()
