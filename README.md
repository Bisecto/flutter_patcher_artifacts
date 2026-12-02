# flutter_patcher_artifacts

Version-bound build sources for flutter_patcher.

This is the Bisecto-maintained fork used by the [Bisecto flutter_patcher CLI](https://github.com/Bisecto/flutter_patcher).
The CLI reads this repository's `index.json` and downloads immutable assets from this repository's GitHub Releases.
The fork starts without published releases, so users cannot build until compatible artifacts have been built and published here.

`supported_versions.txt` is the single support table. Users supply their Flutter
version through the CLI's `flutter --version --machine` detection. Unsupported
versions fail; users are not asked to build an engine or tool snapshot.

The engine and tools workflows run independently. Engine builds use a dedicated
Linux x64 self-hosted runner plus one self-hosted runner per secondary host
(Windows x64 today) that contributes its host tools; tool snapshots are compiled by hosted CI. With
`publish` enabled, a workflow creates a new immutable draft Release. Review its
assets and verification evidence, publish it in GitHub, then add its exact tag
to `index.json` with `python3 engine/scripts/index.py add <tag>` and commit that
change. The indexer validates the published assets. For a tools replacement,
use `--replace-current` as described by the script.

Release assets:

- `libflutter-arm64_v8a-release.jar`
- `libflutter-armeabi_v7a-release.jar`
- `gen_snapshot-linux-x64` (primary host)
- `gen_snapshot-arm64-v8a-linux-x64` and `gen_snapshot-armeabi-v7a-linux-x64` (primary host)
- `gen_snapshot-windows-x64.exe` (secondary host, attached; see engine/README.md host matrix)
- `flutter_embedding_release.jar` (stock jar, passed through unchanged)
- `engine.manifest.json`
- `flutter_patcher_tools-<version>.dill`
- `tools.manifest.json`

YAML is generated on the user's machine by subcommands of the CI-built dill and
cached by the CLI in `~/.flutter_patcher/`. It is not a release asset.
See [engine requirements](engine/README.md) and [tool contract](tools/README.md).

## Fork setup

Before building, configure repository Actions runners and variables:

- Register a Linux x64 self-hosted runner with the `engine-builder` label and set `ENGINE_WORK_DIR` to a dedicated persistent build directory.
- Register a Windows x64 self-hosted runner with the `engine-builder` label for Windows `gen_snapshot` artifacts.
- Keep runner credentials out of the repository; use GitHub's runner registration flow and repository settings.
- Run each build with `publish` disabled first. Review its verification evidence, rerun with `publish` enabled to create a draft, publish the draft, then update `index.json`.

The Android engine manifest schema 3 carries both ARM64 and ARM32 engine jars and host-specific AOT compilers. Android API 24–27 still requires physical-device validation before claiming support.
