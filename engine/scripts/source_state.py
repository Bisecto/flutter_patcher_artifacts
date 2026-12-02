#!/usr/bin/env python3
"""Audit managed DEPS checkouts and record successful build provenance."""
import argparse
import ast
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import uuid

from artifacts import require, sha256, read_json, write_json


def git(path, *args):
    return subprocess.check_output(['git', '-C', str(path), *args], text=True).strip()


def patches(repo):
    """Shared patches: the Dart checkout's, then the Flutter monorepo's (flutter/)."""
    root = Path(repo) / 'engine_patches'
    paths = sorted(root.glob('*.patch')) + sorted((root / 'flutter').glob('*.patch'))
    require(bool(paths), 'no engine patches')
    require(len({path.name for path in paths}) == len(paths), 'engine patch names must be unique')
    return [{'file': path.name, 'sha256': sha256(path)} for path in paths]


def check_clean(engine):
    engine = Path(engine).resolve()
    entries = engine / '.gclient_entries'
    paths = [engine]
    if entries.exists():
        tree = ast.parse(entries.read_text())
        require(len(tree.body) == 1 and isinstance(tree.body[0], ast.Assign), 'invalid gclient entries')
        mapping = ast.literal_eval(tree.body[0].value)
        for relative in mapping:
            path = (engine / relative).resolve()
            require(path == engine or engine in path.parents, 'DEPS checkout escapes managed root')
            if (path / '.git').exists():
                paths.append(path)
    for path in set(paths):
        # A gitlink may differ: DEPS pins each nested checkout itself (3.50's
        # vulkan-deps records a glslang commit DEPS does not check out), and
        # every DEPS checkout is checked here on its own.
        require(not git(path, 'status', '--porcelain', '--untracked-files=no', '--ignore-submodules=all'),
                f'managed source has tracked edits: {path}')


def record_build(repo, engine, resolved, output):
    repo, engine = Path(repo), Path(engine)
    identity = read_json(resolved)
    require(not git(repo, 'status', '--porcelain'), 'dirty builder repository')
    require(git(engine, 'rev-parse', 'HEAD') == identity['engine_commit'], 'engine commit mismatch')
    outputs = {}
    for abi, target in (('armeabi-v7a', 'arm'), ('arm64-v8a', 'arm64')):
        out = engine / f'engine/src/out/android_release_{target}'
        outputs[abi] = {
            'engine': sha256(out / 'lib.stripped/libflutter.so'),
            'embedding': sha256(out / 'flutter_embedding_release.jar'),
            'target_gen_snapshot': sha256(out / 'clang_x64/gen_snapshot'),
        }
    primary = engine / 'engine/src/out/android_release_arm64'
    identity.update(
        schema=1, builder_repo_commit=git(repo, 'rev-parse', 'HEAD'),
        depot_tools_rev=(repo / 'DEPOT_TOOLS_REV').read_text().strip(),
        build_id=str(uuid.uuid4()),
        built_at=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        patches=patches(repo), build_completed=True,
        output_sha256={
            'engine': outputs['arm64-v8a']['engine'],
            'embedding': outputs['arm64-v8a']['embedding'],
            'gen_snapshot': sha256(primary / 'clang_x64/gen_snapshot'),
            'by_abi': outputs,
        })
    write_json(output, identity)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    check = commands.add_parser('check-clean')
    check.add_argument('engine')
    patch = commands.add_parser('patches')
    patch.add_argument('repo')
    record = commands.add_parser('record-build')
    record.add_argument('repo')
    record.add_argument('engine')
    record.add_argument('resolved')
    record.add_argument('output')
    args = parser.parse_args()
    try:
        if args.command == 'check-clean':
            check_clean(args.engine)
        elif args.command == 'patches':
            print(json.dumps(patches(args.repo), sort_keys=True))
        else:
            record_build(args.repo, args.engine, args.resolved, args.output)
    except (OSError, ValueError, SyntaxError, subprocess.CalledProcessError) as error:
        print(f'SOURCE_INVALID: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
