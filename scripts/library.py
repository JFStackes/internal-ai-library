#!/usr/bin/env python3
"""Small, offline-first installer for reviewed Codex components (Python >=3.11)."""
import argparse
from contextlib import contextmanager, nullcontext
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parents[1]
PROVIDER_ID = 'internal-ai-library'
CONTRACT_VERSION = 1
MAX_DISCOVERY_BYTES = 8192
KINDS = ('skill', 'agent', 'plugin', 'mcp-tool', 'hook', 'script', 'workflow', 'resource')
COMPONENT_ROOTS = {'skill': PurePosixPath('skills/external'), 'agent': PurePosixPath('agents/codex')}
INTEGRITY_MANIFEST = 'catalog/files.sha256.json'
RELEASE_INDEX = 'catalog/releases.json'
RELEASE_ROOT = 'releases'
VERSION_PATTERN = r'git:[0-9a-f]{40}\+sha256:[0-9a-f]{64}'
NAMED_PROFILES = ('sysadmin', 'devops', 'development', 'wordpress', 'microsoft365', 'security', 'full')
PROJECT_OVERRIDE = '.internal-ai-library.json'
PROJECT_PROFILES = {
    'docker': 'devops', 'docker-compose': 'devops', 'node': 'development',
    'python': 'development', 'wordpress': 'wordpress',
}
PROJECT_MARKERS = {
    'Dockerfile': 'docker', 'compose.yaml': 'docker-compose', 'compose.yml': 'docker-compose',
    'docker-compose.yaml': 'docker-compose', 'docker-compose.yml': 'docker-compose',
    'wp-config.php': 'wordpress', 'wp-settings.php': 'wordpress',
}


class ProviderError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class ProviderParser(argparse.ArgumentParser):
    def error(self, message):
        raise ProviderError('invalid_request', message[:256])


def fail(message):
    raise ValueError(message)


def read_json(path):
    return json.loads(path.read_text())


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    with tmp.open('x') as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False)
        stream.write('\n')
    tmp.replace(path)


def safe_path(path):
    """Refuse symlinks at any existing path segment, including the leaf."""
    path = Path(os.path.abspath(path.expanduser()))
    for part in (path, *path.parents):
        if part.is_symlink():
            fail(f'Symlink not allowed: {part}')
    return path


def files(path):
    safe_path(path)
    if path.is_file():
        return [path]
    result = []
    for entry in sorted(path.rglob('*')):
        if entry.is_symlink() or not (entry.is_file() or entry.is_dir()):
            fail(f'Unsupported file: {entry}')
        if entry.is_file():
            result.append(entry)
    return result


def file_hashes(paths, root):
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in paths}


def fingerprint(path):
    if not path.exists():
        return None
    result = {(p.relative_to(path).as_posix() if path.is_dir() else '.'): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in files(path)}
    if path.is_dir():
        for entry in path.rglob('*'):
            if entry.is_dir():
                result[entry.relative_to(path).as_posix() + '/'] = 'directory'
    return result


def source_path(component):
    relative = component.get('install_path', component['path'])
    path = safe_path(ROOT / relative)
    if not path.is_relative_to(ROOT) or path == ROOT:
        fail(f'Invalid source path: {relative}')
    return path


def skill_metadata(path):
    text = path.read_text()
    if not text.startswith('---\n') or '\n---' not in text[4:]:
        fail(f'Missing YAML frontmatter: {path}')
    head = text.split('---', 2)[1]
    # Read only name; full YAML semantics and descriptions are checked by Codex.
    match = re.search(r'^name:\s*[\'\"]?([a-zA-Z0-9_-]+)[\'\"]?\s*$', head, re.M)
    if not match or not re.search(r'^description:\s*\S', head, re.M):
        fail(f'Missing name or description: {path}')
    return match.group(1)


def component_records(path):
    data = read_json(path)
    if data['schema_version'] != 1:
        fail('Unsupported catalog schema')
    return data['components']


def validate_discovery_metadata(record):
    metadata = record.get('discovery', {})
    if not isinstance(metadata, dict):
        fail('Invalid discovery metadata')
    for field in ('purpose', 'permissions', 'side_effects'):
        if field in metadata and (not isinstance(metadata[field], str) or not 1 <= len(metadata[field]) <= 512):
            fail(f'Invalid discovery field: {field}')
    for field in ('outcomes', 'codex_versions'):
        if field not in metadata:
            continue
        values = metadata[field]
        if (not isinstance(values, list) or not 1 <= len(values) <= 8
                or any(not isinstance(value, str) or not 1 <= len(value) <= 256 for value in values)):
            fail(f'Invalid discovery field: {field}')


def catalog():
    result = {}
    names = set()
    for c in component_records(ROOT / 'catalog/components.json'):
        cid = c['id']
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]*', cid) or cid in result:
            fail(f'Invalid or duplicate id: {cid}')
        if c['type'] not in ('skill', 'agent') or c['review']['status'] != 'approved':
            fail(f'Unapproved component: {cid}')
        validate_discovery_metadata(c)
        if not re.fullmatch(r'[0-9a-f]{40}', c['commit']) or not c['license']:
            fail(f'Missing immutable provenance: {cid}')
        metadata_path = ROOT / 'sources' / (c['source'].replace('/', '--')) / 'metadata.json'
        metadata = read_json(metadata_path)
        if metadata['commit'] != c['commit'] or metadata['repo'] != c['source']:
            fail(f'Source metadata mismatch: {cid}')
        src = source_path(c)
        if not src.exists():
            fail(f'Missing component: {src}')
        if c['type'] == 'skill':
            name = skill_metadata(src / 'SKILL.md')
        else:
            agent = tomllib.loads(src.read_text())
            if set(agent) != {'name', 'description', 'developer_instructions'}:
                fail(f'Unexpected custom agent fields: {cid}')
            if not all(isinstance(v, str) and v.strip() for v in agent.values()):
                fail(f'Empty custom agent field: {cid}')
            name = agent['name']
        if name != c['name'] or (c['type'], name) in names:
            fail(f'Name mismatch or duplicate: {cid}: {name}')
        if not re.fullmatch(r'[a-zA-Z0-9_-]+', name):
            fail(f'Invalid install name: {name}')
        names.add((c['type'], name))
        result[cid] = c
    return result


def validate():
    components = catalog()
    manifest = read_json(ROOT / INTEGRITY_MANIFEST)
    expected = {}
    roots = ['skills/external', 'agents/upstream', 'agents/codex', 'sources']
    for folder in roots:
        expected.update(file_hashes(files(ROOT / folder), ROOT))
    if expected != manifest:
        changed = sorted(k for k in set(expected) | set(manifest) if expected.get(k) != manifest.get(k))
        fail('Integrity mismatch: ' + ', '.join(changed[:10]))
    profiles = list((ROOT / 'profiles').glob('*.json'))
    if {p.stem for p in profiles} != set(NAMED_PROFILES):
        fail('Missing or unexpected installation profile')
    for p in profiles:
        profile = read_json(p)
        ids = profile['components']
        if not ids or len(set(ids)) != len(ids) or set(ids) - components.keys():
            fail(f'Invalid profile: {p.name}')
        if p.stem == 'full' and set(ids) != components.keys():
            fail('Full profile must include all approved components')
    for p in (ROOT / 'integrations/mcp').glob('*.toml'):
        for server in tomllib.loads(p.read_text())['mcp_servers'].values():
            if server.get('enabled') is not False:
                fail(f'MCP template must be disabled: {p}')
    print(f'PASS: {len(components)} components, integrity, profiles and MCP templates')
    return components


def named_profile_components(name):
    profile = ROOT / 'profiles' / (name + '.json')
    if not profile.is_file():
        fail(f'Unknown profile: {name}')
    return read_json(profile)['components']


def selection(args, components):
    ids = list(args.component or [])
    if args.profile:
        ids += named_profile_components(args.profile)
    if not ids:
        fail('Select --profile NAME or --component ID')
    unknown = set(ids) - components.keys()
    if unknown:
        fail('Unknown components: ' + ', '.join(sorted(unknown)))
    return [components[cid] for cid in dict.fromkeys(ids)]


def locations(args):
    if args.scope == 'project':
        if not args.target:
            fail('Project scope requires --target PATH')
        target = safe_path(args.target)
        if not target.is_dir():
            fail(f'Target project does not exist: {target}')
        skills, codex = target / '.agents/skills', target / '.codex'
    elif args.scope == 'global':
        if args.target:
            fail('--target is only valid with --scope project')
        skills = Path.home() / '.agents/skills'
        codex = Path(os.environ.get('CODEX_HOME', str(Path.home() / '.codex')))
        target = Path.cwd()
    else:
        fail('Specify --scope project or --scope global')
    return target, safe_path(skills), safe_path(codex)


def destination(c, skills, codex):
    return safe_path(skills / c['name'] if c['type'] == 'skill' else codex / 'agents' / (c['name'] + '.toml'))


def load_state(codex):
    path = safe_path(codex / 'internal-ai-library.json')
    if path.exists():
        state = read_json(path)
        if state.get('schema_version') != 1 or not isinstance(state.get('components'), dict):
            fail('Invalid installation state')
        return path, state
    return path, {'schema_version': 1, 'components': {}}


def collision(c, dest, skills, codex):
    directory = skills if c['type'] == 'skill' else codex / 'agents'
    if not directory.exists():
        return
    for candidate in directory.iterdir():
        if candidate == dest:
            continue
        metadata = candidate / 'SKILL.md' if c['type'] == 'skill' else candidate
        if not metadata.is_file():
            continue
        safe_path(metadata)
        try:
            name = skill_metadata(metadata) if c['type'] == 'skill' else tomllib.loads(metadata.read_text()).get('name')
        except (ValueError, OSError):
            fail(f'Cannot inspect existing component safely: {metadata}')
        if name == c['name']:
            fail(f'Existing component with same name: {candidate}')


@contextmanager
def exclusive_lock(path):
    path = safe_path(path)
    if path.exists() and not path.is_file():
        fail(f'Invalid lock file: {path}')
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            fail(f'Invalid lock file: {path}')
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fail(f'Another library write is in progress: {path.parent}')
        yield
    finally:
        os.close(fd)


def mutate(args, components):
    _, skills, codex = locations(args)
    state_path = safe_path(codex / 'internal-ai-library.json')
    journal = safe_path(codex / '.library-transaction')
    if not args.dry_run:
        codex.mkdir(parents=True, exist_ok=True)
    lock = nullcontext() if args.dry_run else exclusive_lock(codex / '.library.lock')
    with lock:
        if journal.exists() or state_path.with_name(state_path.name + '.tmp').exists():
            fail(f'Interrupted library write requires inspection before retry: {codex}')
        mutate_locked(args, components, skills, codex, journal)


def mutate_locked(args, components, skills, codex, journal):
    chosen = selection(args, components)
    state_path, state = load_state(codex)
    validate_installed_dependencies(args, chosen, state, skills, codex)
    plan = []
    for c in chosen:
        dest = destination(c, skills, codex)
        collision(c, dest, skills, codex)
        owned = state['components'].get(c['id'])
        current = fingerprint(dest)
        if owned and owned['destination'] != str(dest):
            fail(f'State destination mismatch: {c["id"]}')
        if args.command == 'install':
            if current is not None:
                if owned and current == owned['files'] == fingerprint(source_path(c)):
                    print(f'UNCHANGED {c["id"]}')
                    continue
                fail(f'Already exists; use update for owned unchanged files: {dest}')
            if owned:
                fail(f'Missing owned files; inspect state before reinstalling: {dest}')
        else:
            if not owned:
                fail(f'Component is not managed by this library: {c["id"]}')
            if current != owned['files']:
                fail(f'Local changes or missing files; preserve and reconcile manually: {dest}')
        plan.append((c, dest))
    for c, dest in plan:
        print(f'{"PLAN " if args.dry_run else ""}{args.command.upper()} {c["id"]} -> {dest}')
    if args.dry_run or not plan:
        return
    # Keep snapshots on disk until completion. A killed process leaves a refusal marker.
    journal.mkdir()
    touched = []
    try:
        if state_path.exists():
            (journal / 'state.before').write_bytes(state_path.read_bytes())
        write_json(journal / 'plan.json', {
            'command': args.command,
            'destinations': [str(dest) for _, dest in plan],
            'existing': [dest.exists() for _, dest in plan],
        })
        for i, (_, dest) in enumerate(plan):
            if dest.exists():
                copy_artifact(dest, journal / str(i))
        (journal / 'prepared').touch()
        for i, (c, dest) in enumerate(plan):
            touched.append((dest, journal / str(i)))
            remove_artifact(dest)
            if args.command == 'uninstall':
                del state['components'][c['id']]
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            copy_artifact(source_path(c), dest)
            installed = fingerprint(dest)
            if '_files' in c and payload_hashes(dest) != c['_files']:
                fail('Installed copy differs from the reviewed release')
            state['components'][c['id']] = {
                'destination': str(dest), 'files': installed, 'name': c['name'],
                'commit': c['commit'], 'source': c['source'], 'type': c['type'],
                'dependencies': c.get('dependencies', []),
            }
        write_json(state_path, state)
    except BaseException:
        for dest, backup in reversed(touched):
            remove_artifact(dest)
            if backup.exists():
                copy_artifact(backup, dest)
        # State replacement is the commit point. If it already happened, restore it.
        if touched:
            before = journal / 'state.before'
            if before.is_file():
                state_path.write_bytes(before.read_bytes())
            else:
                state_path.unlink(missing_ok=True)
        state_path.with_name(state_path.name + '.tmp').unlink(missing_ok=True)
        shutil.rmtree(journal)
        raise
    shutil.rmtree(journal)


def copy_artifact(source, destination):
    if source.is_dir():
        shutil.copytree(source, destination)
    else:
        shutil.copy2(source, destination)


def remove_artifact(path):
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def payload_hashes(path):
    if path.is_file():
        return {'.': hashlib.sha256(path.read_bytes()).hexdigest()}
    return file_hashes(files(path), path)


def validate_installed_dependencies(args, chosen, state, skills, codex):
    installed = state['components']
    chosen_ids = {c['id'] for c in chosen}
    if args.command == 'uninstall':
        for cid, record in installed.items():
            if cid not in chosen_ids and chosen_ids.intersection(record.get('dependencies', [])):
                fail(f'Removing a dependency of installed component: {cid}')
        return
    for c in chosen:
        for dependency in set(c.get('dependencies', [])) - chosen_ids:
            owned = installed.get(dependency)
            if not owned or not owned.get('name'):
                fail(f'Install required component explicitly: {dependency}')
            dest = destination(owned, skills, codex)
            if str(dest) != owned['destination'] or fingerprint(dest) != owned['files']:
                fail(f'Installed dependency has local changes or is missing: {dependency}')


def verify(args, components):
    chosen = selection(args, components)
    target, skills, codex = locations(args)
    _, state = load_state(codex)
    for c in chosen:
        dest = destination(c, skills, codex)
        owned = state['components'].get(c['id'])
        if not owned or owned['destination'] != str(dest) or fingerprint(dest) != owned['files']:
            fail(f'Unmanaged, missing or locally changed: {c["id"]}')
        if fingerprint(dest) != fingerprint(source_path(c)):
            fail(f'Installed version differs from reviewed catalog; run update: {c["id"]}')
    print(f'PASS: {len(chosen)} installed components match reviewed catalog')
    if args.codex:
        from codex_probe import probe
        skills_expected = [str(destination(c, skills, codex) / 'SKILL.md') for c in chosen if c['type'] == 'skill']
        probe(target, skills_expected, args.codex_bin)


def provider_records():
    path = safe_path(ROOT / 'catalog/components.json')
    if not path.is_file():
        fail('Missing component catalog')
    approved = {}
    for record in component_records(path):
        if record['review']['status'] != 'approved' or record['type'] not in COMPONENT_ROOTS:
            continue
        cid = record['id']
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,127}', cid) or cid in approved:
            fail('Invalid or duplicate approved component ID')
        validate_discovery_metadata(record)
        approved[cid] = record
    return approved


def integrity_manifest():
    path = safe_path(ROOT / INTEGRITY_MANIFEST)
    if not path.is_file():
        fail('Missing integrity manifest')
    manifest = read_json(path)
    if not isinstance(manifest, dict):
        fail('Invalid integrity manifest')
    return manifest


def approved_revision(record, manifest):
    kind = record['type']
    relative = record.get('install_path', record['path'])
    path = PurePosixPath(relative)
    base = COMPONENT_ROOTS[kind]
    if (path.as_posix() != relative or path == base or not path.is_relative_to(base)
            or '..' in path.parts or '\\' in relative):
        raise ProviderError('integrity_error', 'Invalid catalog artifact path')
    if kind == 'skill':
        entry = (path / 'SKILL.md').as_posix()
        locked = {name: digest for name, digest in manifest.items() if name.startswith(relative + '/')}
    else:
        entry = relative
        locked = {entry: manifest[entry]} if entry in manifest else {}
    if entry not in locked or any(not re.fullmatch(r'[0-9a-f]{64}', digest) for digest in locked.values()):
        raise ProviderError('integrity_error', 'Artifact has no complete SHA-256 lock')
    commit = record['commit']
    if not re.fullmatch(r'[0-9a-f]{40}', commit) or not record['license']:
        raise ProviderError('integrity_error', 'Artifact has no immutable provenance or license')
    digest = hashlib.sha256(json.dumps(locked, sort_keys=True).encode('ascii')).hexdigest()
    return entry, locked, f'git:{commit}+sha256:{digest}'


def candidate_metadata(record, version):
    metadata = record.get('discovery', {})
    cid = f'{PROVIDER_ID}:{record["id"]}'
    source = record['source']
    return {
        'id': cid,
        'kind': record['type'],
        'version': version,
        'purpose': metadata.get('purpose', record['name'].replace('-', ' ')),
        'outcomes': metadata.get('outcomes'),
        'compatibility': {'host': 'codex', 'verified_versions': metadata.get('codex_versions')},
        'prerequisites': record.get('requirements'),
        'permissions': metadata.get('permissions'),
        'side_effects': metadata.get('side_effects'),
        'publisher': source.split('/')[0],
        'provenance': {'source': source, 'commit': record['commit'], 'path': record['upstream_path']},
        'license': record['license'],
        'approval': 'approved',
        'availability': 'local',
        'cost': {'setup': None, 'execution': None},
        'reference': {'id': cid, 'version': version},
    }


def search_terms(text):
    return set(re.findall(r'[^\W_]{2,}', text.casefold()))


def discover(args, records, manifest):
    terms = search_terms(args.task)
    if not terms:
        raise ProviderError('invalid_request', 'Provide a task with at least one searchable word')
    ranked = []
    for cid, record in records.items():
        metadata = record.get('discovery', {})
        if args.kind and record['type'] != args.kind:
            continue
        if args.host and args.host != 'codex':
            continue
        if args.host_version and args.host_version not in (metadata.get('codex_versions') or []):
            continue
        name_terms = search_terms(cid + ' ' + record['name'])
        context = [metadata.get('purpose', ''), *(metadata.get('outcomes') or []), *record['categories']]
        context_terms = search_terms(' '.join(context)) - name_terms
        score = 2 * len(terms & name_terms) + len(terms & context_terms)
        if score:
            ranked.append((score, cid))

    response = {'contract_version': CONTRACT_VERSION, 'candidates': []}
    ranked.sort(key=lambda result: (-result[0], result[1]))
    for score, cid in ranked:
        if score * 2 < ranked[0][0]:
            break
        record = records[cid]
        _, _, version = approved_revision(record, manifest)
        entry = candidate_metadata(record, version)
        proposed = response['candidates'] + [entry]
        if len(encode_response({**response, 'candidates': proposed})) + 1 <= MAX_DISCOVERY_BYTES:
            response['candidates'].append(entry)
        if len(response['candidates']) == args.limit:
            break
    return response


def resolve(args, records, manifest):
    cid = args.id.removeprefix(f'{PROVIDER_ID}:')
    if cid not in records:
        raise ProviderError('not_found', 'No approved artifact has that ID')
    record = records[cid]
    entry, locked, version = approved_revision(record, manifest)
    if args.version != version:
        raise ProviderError('version_mismatch', 'The requested version is no longer advertised')
    try:
        path = source_path(record)
        entry_path = safe_path(ROOT / entry)
        if not entry_path.is_file():
            raise ProviderError('artifact_unavailable', 'Approved entry point is missing or inaccessible')
        if file_hashes(files(path), ROOT) != locked:
            raise ProviderError('integrity_error', 'Artifact differs from its approved SHA-256 lock')
    except ProviderError:
        raise
    except OSError as error:
        raise ProviderError('artifact_unavailable', 'Approved artifact could not be read') from error
    except ValueError as error:
        raise ProviderError('integrity_error', 'Artifact contains an unsafe path or unsupported file') from error
    return {'contract_version': CONTRACT_VERSION, 'artifact': {
        'id': args.id, 'version': version, 'kind': record['type'], 'path': str(entry_path),
    }}


def encode_response(response):
    return json.dumps(response, separators=(',', ':'))


def read_project_manifest(path, loader, limit):
    if not stat.S_ISREG(path.lstat().st_mode):
        fail('Expected a regular file')

    def open_manifest(filename, flags):
        return os.open(filename, flags | os.O_NOFOLLOW | os.O_NONBLOCK)

    with open(path, 'rb', opener=open_manifest) as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            fail('Expected a regular file')
        data = stream.read(limit + 1)
    if len(data) > limit:
        fail('Manifest exceeds its read limit')
    manifest = loader(data.decode('utf-8'))
    if not isinstance(manifest, dict):
        fail('Expected a manifest object')
    return manifest


def detect_project(target):
    evidence = {}
    issues = []
    for filename, technology in PROJECT_MARKERS.items():
        try:
            mode = (target / filename).lstat().st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISREG(mode):
            evidence.setdefault(technology, []).append(filename)
        else:
            issues.append({'file': filename, 'code': 'unsafe_marker'})

    for filename, loader in (('package.json', json.loads), ('pyproject.toml', tomllib.loads)):
        try:
            manifest = read_project_manifest(target / filename, loader, 65536)
        except FileNotFoundError:
            continue
        except (ValueError, OSError, RecursionError):
            issues.append({'file': filename, 'code': 'unusable_manifest'})
            continue
        if filename == 'package.json':
            dependencies = [manifest.get(key) for key in
                            ('dependencies', 'devDependencies', 'peerDependencies', 'optionalDependencies')]
            dependencies = [group for group in dependencies if isinstance(group, dict) and group]
            scripts = manifest.get('scripts')
            if (isinstance(manifest.get('name'), str) and manifest['name'].strip()
                    or dependencies or isinstance(scripts, dict) and scripts):
                evidence.setdefault('node', []).append(filename)
                if any(name.startswith('@wordpress/') for group in dependencies for name in group):
                    evidence.setdefault('wordpress', []).append(filename)
                continue
        else:
            tools = manifest.get('tool')
            poetry = tools.get('poetry') if isinstance(tools, dict) else None
            if any(isinstance(table, dict) and table for table in
                   (manifest.get('project'), manifest.get('build-system'), poetry)):
                evidence.setdefault('python', []).append(filename)
                continue
        issues.append({'file': filename, 'code': 'ambiguous_manifest'})

    return ([{'technology': name, 'evidence': sorted(paths)} for name, paths in sorted(evidence.items())],
            sorted(issues, key=lambda issue: issue['file']))


def project_override(target, records):
    try:
        override = read_project_manifest(target / PROJECT_OVERRIDE, json.loads, 16384)
        allowed = {'profiles': NAMED_PROFILES, 'include': records, 'exclude': records}
        for field, values in override.items():
            if (field not in allowed or not isinstance(values, list)
                    or any(not isinstance(value, str) or value not in allowed[field] for value in values)
                    or len(values) != len(set(values))):
                fail('Unknown or invalid override field or value')
        return override
    except FileNotFoundError:
        return {}
    except (ValueError, OSError, RecursionError) as error:
        raise ProviderError('invalid_profile', f'Invalid or unreadable {PROJECT_OVERRIDE}') from error


def project_main(argv):
    parser = ProviderParser(prog='library.sh project', allow_abbrev=False,
                            description='Detect project technologies and suggest approved components')
    parser.add_argument('--target', type=Path, required=True)
    try:
        args = parser.parse_args(argv)
        try:
            target = safe_path(args.target)
            if not target.is_dir():
                fail('Missing project root')
        except (ValueError, OSError) as error:
            raise ProviderError('invalid_target', 'Specify an existing project directory without symlinks') from error
        technologies, issues = detect_project(target)
        records = provider_records()
        override = project_override(target, records)
        suggested = sorted({PROJECT_PROFILES[item['technology']] for item in technologies})
        profiles = sorted(override.get('profiles', suggested))
        components = set(override.get('include', []))
        for name in profiles:
            components.update(named_profile_components(name))
        components.difference_update(override.get('exclude', []))
        manifest = integrity_manifest()
        for cid in sorted(components):
            approved_revision(records[cid], manifest)
        response = {'technologies': technologies, 'issues': issues, 'suggested_profiles': suggested,
                    'profiles': profiles, 'components': sorted(components)}
    except ProviderError as error:
        print(encode_response({'error': {'code': error.code, 'message': str(error)}}))
        return 2 if error.code in ('invalid_request', 'invalid_target', 'invalid_profile') else 1
    except (KeyError, ValueError, TypeError, OSError, AttributeError) as error:
        print(encode_response({'error': {'code': 'project_unavailable',
                                        'message': 'Project evidence or library metadata could not be read'}}))
        return 1
    print(encode_response(response))
    return 0


def provider_main(command, argv):
    parser = ProviderParser(prog=f'library.sh {command}', allow_abbrev=False)
    parser.add_argument('--contract', type=int, required=True)
    if command == 'discover':
        parser.add_argument('--task', required=True)
        parser.add_argument('--kind', choices=KINDS)
        parser.add_argument('--host')
        parser.add_argument('--host-version')
        parser.add_argument('--limit', type=int, choices=range(1, 11), default=5)
    else:
        parser.add_argument('--id', required=True)
        parser.add_argument('--version', required=True)
    try:
        args = parser.parse_args(argv)
        if args.contract != CONTRACT_VERSION:
            raise ProviderError('unsupported_contract', 'Only provider contract 1 is supported')
        if command == 'discover':
            if len(args.task) > 1024 or any(value is not None and not re.fullmatch(
                    r'[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}', value) for value in (args.host, args.host_version)):
                raise ProviderError('invalid_request', 'Invalid task length, host or host version')
            if args.host:
                args.host = args.host.lower()
        elif (not re.fullmatch(rf'{PROVIDER_ID}:[a-z0-9][a-z0-9-]{{0,127}}', args.id)
              or not re.fullmatch(r'git:[0-9a-f]{40}\+sha256:[0-9a-f]{64}', args.version)):
            raise ProviderError('invalid_request', 'Provide a provider-qualified ID and exact advertised version')
        operation = discover if command == 'discover' else resolve
        response = operation(args, provider_records(), integrity_manifest())
    except (ValueError, KeyError, TypeError, OSError, AttributeError) as error:
        if isinstance(error, ProviderError):
            code, message = error.code, str(error)
        else:
            code, message = 'provider_unavailable', 'Provider catalog or integrity metadata could not be read'
        print(encode_response({'contract_version': CONTRACT_VERSION, 'error': {'code': code, 'message': message}}))
        return 2 if code in ('invalid_request', 'unsupported_contract') else 1
    print(encode_response(response))
    return 0


def main():
    if len(sys.argv) > 1 and sys.argv[1] == 'project':
        return project_main(sys.argv[2:])
    if len(sys.argv) > 1 and sys.argv[1] in ('discover', 'resolve'):
        return provider_main(sys.argv[1], sys.argv[2:])
    parser = argparse.ArgumentParser(description=__doc__,
                                     epilog='Read-only JSON commands: discover --help, resolve --help, project --help')
    parser.add_argument('command', choices=['list', 'validate', 'install', 'update', 'uninstall', 'verify', 'check-updates'])
    parser.add_argument('--profile', choices=NAMED_PROFILES)
    parser.add_argument('--component', action='append')
    parser.add_argument('--scope', choices=['project', 'global'])
    parser.add_argument('--target', type=Path)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--codex', action='store_true', help='Ask local Codex app-server to enumerate skills (no model call)')
    parser.add_argument('--codex-bin', help='Codex executable path or name; overrides CODEX_BIN and PATH lookup')
    args = parser.parse_args()
    if args.codex_bin and (args.command != 'verify' or not args.codex):
        parser.error('--codex-bin requires verify --codex')
    try:
        components = validate() if args.command != 'list' else catalog()
        if args.command == 'list':
            chosen = selection(args, components) if args.profile or args.component else components.values()
            for c in chosen:
                print(f'{c["id"]:38} {c["type"]:6} {c["name"]:32} {c["commit"][:12]}')
        elif args.command == 'validate':
            pass
        elif args.command in ('install', 'update', 'uninstall'):
            mutate(args, components)
        elif args.command == 'verify':
            verify(args, components)
        elif args.command == 'check-updates':
            chosen = selection(args, components) if args.profile or args.component else components.values()
            repos = {}
            for c in chosen:
                repos.setdefault(c['source'], set()).add(c['commit'])
            for repo, commits in repos.items():
                if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo):
                    fail(f'Invalid GitHub source: {repo}')
                out = subprocess.check_output(['git', 'ls-remote', '--exit-code', f'https://github.com/{repo}.git', 'HEAD'], text=True, timeout=40)
                latest = out.split()[0]
                print(f'{repo}: {"CURRENT" if commits == {latest} else "REVIEW REQUIRED"} HEAD={latest} pinned={",".join(sorted(commits))}')
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        print(f'ERROR: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
