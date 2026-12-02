#!/usr/bin/env python3
"""Install a dedicated smoke app with the published engine and its AOT snapshot.

`work/<abi>/libapp.so` files must have been produced by the matching
host/target compiler from the release. Device verification records one result
per target ABI.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import zipfile

import hosts
from artifacts import elf_machine, require, snapshot_record, validate, write_json


def run(*args, capture=False, cwd=None, env=None):
    result = subprocess.run([str(arg) for arg in args], cwd=cwd, env=env, check=True,
                            text=True, stdout=subprocess.PIPE if capture else None)
    return result.stdout if capture else None


def connected_devices(output):
    lines = [line.split() for line in output.splitlines()[1:] if line.strip()]
    devices = [parts[0] for parts in lines if len(parts) >= 2 and parts[1] == 'device']
    require(not lines or devices, 'Android devices are offline or unauthorized; device verification cannot be skipped')
    return devices


def record_result(release, manifest, host, result, abi=None):
    if abi is not None:
        record = next((row for row in manifest['files']
                       if row['role'] == 'target_gen_snapshot' and row['target_abi'] == abi
                       and hosts.key(row['host_os'], row['host_arch']) == host), None)
        require(record is not None, f'release has no {abi} target gen_snapshot for {host}')
        record['verify'] = dict(result)
    elif manifest['schema'] in (2, 3):
        record = snapshot_record(manifest, host)
        require(record is not None, f'release has no gen_snapshot for {host}')
        record['verify'] = dict(result)
    if manifest['schema'] == 1 or host == hosts.PRIMARY:
        manifest['verify'] = dict(result)
    write_json(release / 'engine.manifest.json', manifest)
    validate(release)


def verify(release, sdk, work):
    release, sdk, work = Path(release), Path(sdk), Path(work)
    host = hosts.current()
    manifest = validate(release)
    require(manifest['schema'] == 3 or host == hosts.PRIMARY,
            f'schema {manifest["schema"]} releases pair only on {hosts.PRIMARY}')
    target_abis = ('armeabi-v7a', 'arm64-v8a') if manifest['schema'] == 3 else ('arm64-v8a',)
    specs = {'armeabi-v7a': (40, 1), 'arm64-v8a': (183, 2)}
    for abi in target_abis:
        path = work / abi / 'libapp.so'
        require(path.is_file(), f'{abi} minimal snapshot missing')
        with path.open('rb') as snapshot:
            elf_machine(snapshot.read(20), specs[abi][0], f'{abi} minimal AOT snapshot', specs[abi][1])
    adb = shutil.which('adb')
    devices = connected_devices(run(adb, 'devices', capture=True)) if adb else []
    if not devices:
        for abi in target_abis:
            result = {'snapshot': 'passed', 'device': 'skipped', 'device_reason': 'no_android_device'}
            if manifest['schema'] == 3:
                record_result(release, manifest, host, result, abi)
        record_result(release, manifest, host, {'snapshot': 'passed', 'device': 'skipped',
                                                'device_reason': 'no_android_device'})
        print('DEVICE_SKIPPED: no_android_device; snapshot compilation passed')
        return
    # A connected but incompatible device is a failure, not an unavailable device.
    serial = os.environ.get('ANDROID_SERIAL')
    require(serial in devices if serial else len(devices) == 1,
            'set ANDROID_SERIAL when more than one device is connected')
    serial = serial or devices[0]
    command = [adb, '-s', serial]
    device_abis = run(*command, 'shell', 'getprop', 'ro.product.cpu.abilist', capture=True).strip().split(',')
    supported = [abi for abi in target_abis if abi in device_abis]
    for abi in target_abis:
        if abi not in supported:
            result = {'snapshot': 'passed', 'device': 'skipped', 'device_reason': 'no_compatible_device'}
            if manifest['schema'] == 3:
                record_result(release, manifest, host, result, abi)
    require(bool(supported), f'device supports none of the target ABIs: {target_abis}')
    env = dict(os.environ)
    env.pop('FLUTTER_STORAGE_BASE_URL', None)
    flutter = hosts.flutter_launcher(host, sdk)
    app = work / 'app'
    run(flutter, '--suppress-analytics', 'create', '--platforms=android',
        '--org=dev.flutterpatcher', '--project-name=engine_pair', app, env=env)
    shutil.copyfile(work / 'main.dart', app / 'lib/main.dart')
    shutil.copyfile(work / 'main.dart', app / 'lib/main.dart')
    android_sdk = os.environ.get('ANDROID_SDK_ROOT') or os.environ.get('ANDROID_HOME')
    if not android_sdk and host.startswith('windows-') and os.environ.get('LOCALAPPDATA'):
        android_sdk = str(Path(os.environ['LOCALAPPDATA']) / 'Android/Sdk')
    require(bool(android_sdk) and Path(android_sdk).is_dir(), 'ANDROID_SDK_ROOT is required for device verification')
    candidates = sorted((Path(android_sdk) / 'build-tools').iterdir(),
                        key=lambda path: tuple(int(part) for part in path.name.split('.') if part.isdigit()))
    require(bool(candidates), 'Android build-tools missing')
    build_tools = candidates[-1]
    # Test-only key lives inside the pairing output, not in the user's key store.
    keystore = work / 'pair-test.jks'
    run(hosts.exe(host, 'keytool'), '-genkeypair', '-noprompt', '-keystore', keystore, '-storepass', 'android',
        '-keypass', 'android', '-alias', 'pair', '-keyalg', 'RSA', '-validity', '1',
        '-dname', 'CN=flutter_patcher engine pair test')
    package = 'dev.flutterpatcher.engine_pair'
    try:
        for abi in supported:
            platform = 'android-arm' if abi == 'armeabi-v7a' else 'android-arm64'
            run(flutter, '--suppress-analytics', 'build', 'apk', '--release',
                f'--target-platform={platform}', cwd=app, env=env)
            original = app / 'build/app/outputs/flutter-apk/app-release.apk'
            unsigned = work / f'pair-{abi}-unsigned.apk'
            spec = {'armeabi-v7a': ('libflutter-armeabi_v7a-release.jar', 'lib/armeabi-v7a'),
                    'arm64-v8a': ('libflutter-arm64_v8a-release.jar', 'lib/arm64-v8a')}[abi]
            with zipfile.ZipFile(release / spec[0]) as archive:
                engine = archive.read(spec[1] + '/libflutter.so')
            replacements = {spec[1] + '/libflutter.so': engine,
                            spec[1] + '/libapp.so': (work / abi / 'libapp.so').read_bytes()}
            with zipfile.ZipFile(original) as source, zipfile.ZipFile(unsigned, 'w') as target:
                require(all(name in source.namelist() for name in replacements), 'APK native entry missing')
                for entry in source.infolist():
                    if entry.filename.startswith('META-INF/'):
                        continue
                    if entry.filename in replacements:
                        entry.compress_type = zipfile.ZIP_STORED
                        target.writestr(entry, replacements[entry.filename])
                    else:
                        target.writestr(entry, source.read(entry.filename))
            aligned, signed = work / f'pair-{abi}-aligned.apk', work / f'pair-{abi}-signed.apk'
            run(build_tools / hosts.exe(host, 'zipalign'), '-p', '-f', '4', unsigned, aligned)
            run(build_tools / hosts.script(host, 'apksigner'), 'sign', '--ks', keystore,
                '--ks-pass', 'pass:android', '--key-pass', 'pass:android', '--out', signed, aligned)
            run(*command, 'install', '-r', signed)
            run(*command, 'shell', 'am', 'force-stop', package)
            run(*command, 'shell', 'am', 'start', '-W', '-n', package + '/.MainActivity')
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                pid = run(*command, 'shell', 'pidof', package, capture=True).strip()
                require(bool(pid), f'{abi} pair app exited')
                log = run(*command, 'logcat', '-d', '--pid=' + pid, '-v', 'brief', capture=True)
                (work / f'{abi}-device.log').write_text(log, encoding='utf-8', errors='replace')
                if 'PAIR_OK' in log:
                    result = {'snapshot': 'passed', 'device': 'passed', 'device_reason': None}
                    if manifest['schema'] == 3:
                        record_result(release, manifest, host, result, abi)
                    break
                time.sleep(1)
            else:
                raise ValueError(f'{abi} pair app did not render its first frame within 30 seconds')
        result = {'snapshot': 'passed', 'device': 'passed' if len(supported) == len(target_abis)
                  else 'skipped', 'device_reason': None if len(supported) == len(target_abis)
                  else 'no_compatible_device'}
        record_result(release, manifest, host, result)
        print('DEVICE_PAIR_PASSED: ' + ', '.join(supported))
    finally:
        run(*command, 'uninstall', package)


if __name__ == '__main__':
    try:
        require(len(sys.argv) == 4, 'usage: pair_device.py <release> <sdk> <work>')
        verify(*sys.argv[1:])
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f'PAIR_VERIFICATION_FAILED: {error}', file=sys.stderr)
        sys.exit(1)
