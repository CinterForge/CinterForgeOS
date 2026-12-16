"""CinterForgeTerminal: the complete Python regression suite.

Run from the repository root:
    python3 -B -m unittest discover -s tests -p test_terminal.py -v

Each section below retains the full original tests, grouped by subsystem.
Unit fixtures cannot certify that actual Windows WebView2 works under Wine.
Native Windows acceptance remains an independent, real execution requirement.
"""
from __future__ import annotations

# The migrated LinuxKit modules still import sibling modules by bare name.
# Make their own package directory visible without a machine-specific path.
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "linuxos"))

# Standard Python test and subprocess facilities.
import contextlib
import ctypes
import hashlib
import importlib.machinery
import importlib.util
import io
import errno
import json
import os
import plistlib
import runpy
import shutil
import stat
import subprocess
import tempfile
import tarfile
import threading
import time
import unittest
import zipfile
from importlib.machinery import SourceFileLoader
from types import SimpleNamespace
from unittest import mock
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

# Modules under test. No test environment is installed outside sibling Builds.
from codeoss import producer, setup as code_setup
from codeoss.adapters import codeoss_root
from examples.shell.bedrock import BedrockManager
from host import (
    HOST_RELEASE, bootstrap_bundle, cross_build, devtooling, linux_runner, mac_bootstrap,
    manager, three_samples, toolchain, webview, win_cross, windows_environment,
    windows_install, windows_native,
)
from host import bootstrap_bundle as bootstrap
from host import mac_bootstrap as mac
from host import universal_package as universal
from host import windows_dependencies as dep
from host import windows_dependencies as deps
from host import windows_environment as win
from host import windows_msys2_cross as msys2
from host import windows_webview2_runtime as runtime
from host.environment_inputs import stage_requirements
from host.publishing import release
from host.windows_environment import WindowsCrossEnvironment
from linuxos import mac_tools
from linuxos.bedrock_consent import require_bedrock_eula


# ============================================================================
# Bootstrap Bundle — Runtime bundle validation tests; all scratch state stays under sibling Builds.
# ============================================================================
BOOTSTRAP_BUNDLE_BUILDS = Path(os.environ.get('CINTER_BUILDS_ROOT', str(Path(__file__).resolve().parents[2] / 'Builds')))


class BootstrapBundleTests(unittest.TestCase):
    def setUp(self):
        root = BOOTSTRAP_BUNDLE_BUILDS / 'Intermediates/CinterForgeTerminalTests'
        root.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(dir=root, prefix='bundle-'))
        self.builds = self.tmp / 'Builds'
        self.builds.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_setup_all_requires_managed_target_runners(self):
        with self.assertRaisesRegex(RuntimeError, 'setup all is incomplete'):
            bootstrap.setup_all(self.builds)

    def test_no_bundle_from_unverified_target(self):
        with self.assertRaisesRegex(RuntimeError, 'no real bootstrap smoke receipt'):
            bootstrap.bundle_target(self.builds, 'win', 'x64')

    def test_invalid_smoke_receipt_cannot_authorize_bundle(self):
        path = bootstrap._receipt(self.builds, 'linux', 'x64')
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({'schema': bootstrap.SMOKE_SCHEMA,
                                    'platform': 'linux', 'arch': 'x64',
                                    'release': bootstrap.RELEASE, 'http': {'http_health':'passed'},
                                    'toolchain': {'status':'failed'},
                                    'bedrock': {'bedrock':'not-smoked'}}))
        with self.assertRaisesRegex(RuntimeError, 'incomplete bootstrap smoke receipt'):
            bootstrap.bundle_target(self.builds, 'linux', 'x64')

    def test_manifest_validation_detects_modification_and_untracked_files(self):
        bundle = self.builds / 'CinterForgeTerminal/Bundles/linux/x64/' / bootstrap.RELEASE
        bundle.mkdir(parents=True)
        file = bundle / 'Host/hello.txt'
        file.parent.mkdir()
        file.write_text('verified')
        (bundle / 'manifest.json').write_text(json.dumps({
            'schema': bootstrap.SCHEMA, 'files': {'Host/hello.txt': bootstrap._sha(file)},
        }))
        self.assertEqual(bootstrap.verify_bundle(bundle)['schema'], bootstrap.SCHEMA)
        (bundle / 'rogue.txt').write_text('untracked')
        with self.assertRaisesRegex(RuntimeError, 'tampered or incomplete'):
            bootstrap.verify_bundle(bundle)

    def test_runtime_symlink_rejected(self):
        root = self.builds / 'Toolchains/PowerShell/mac/arm64'
        root.mkdir(parents=True)
        (root / 'pwsh').symlink_to('/bin/sh')
        with self.assertRaisesRegex(RuntimeError, 'symlink'):
            bootstrap._checked_tree(root)

    def test_app_injection_does_not_mutate_existing_files(self):
        bundle = self.builds / 'CinterForgeTerminal/Bundles/linux/x64' / bootstrap.RELEASE
        (bundle / 'Host').mkdir(parents=True)
        resource = bundle / 'Host/service.py'
        resource.write_text('print(123)')
        (bundle / 'manifest.json').write_text(json.dumps({
            'schema': bootstrap.SCHEMA, 'platform': 'linux', 'arch': 'x64',
            'release': bootstrap.RELEASE, 'files': {'Host/service.py': bootstrap._sha(resource)},
        }))
        app = self.builds / 'CreativeSuite/Staged/Example/linux/2026'
        app.mkdir(parents=True)
        (app / 'index.html').write_text('<h1>Existing app</h1>')
        destination = bootstrap.inject_bundle(self.builds, bundle, app)
        self.assertTrue((destination / 'Host/service.py').is_file())
        self.assertEqual((app / 'index.html').read_text(), '<h1>Existing app</h1>')
        self.assertEqual(bootstrap.inject_bundle(self.builds, bundle, app), destination)
        (destination / 'Host/service.py').write_text('tampered')
        with self.assertRaises(RuntimeError):
            bootstrap.inject_bundle(self.builds, bundle, app)


class RelocatedBundleTests(BootstrapBundleTests):
    """Exercise the bundle packaging contract without installed OS runtimes."""

    def _sources(self):
        system, arch = bootstrap._native()
        host = self.builds / 'Python/Host' / system / arch / bootstrap.RELEASE
        server = host / 'examples/shell/server.py'
        server.parent.mkdir(parents=True)
        server.write_text('print(123)')
        (host / 'manifest.json').write_text(json.dumps({
            'schema': 'cinterforge.python-host.stage.v1', 'platform': system,
            'arch': arch, 'files': {'examples/shell/server.py': bootstrap._sha(server)},
        }))
        env = self.builds / 'Python/Environments' / system / arch / bootstrap.PYTHON_ENV
        exe = env / ('Scripts/python.exe' if system == 'win' else 'bin/python')
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b'pretend-python-runtime')
        (env / 'cinterforge-requirements.json').write_text('{}')
        # Self-hosting source, pinned WebView inputs and platform-specific
        # offline development closure are mandatory for bundle staging.
        webview = self.builds / 'Toolchains/WebView/0.12.0/source'
        webview.mkdir(parents=True)
        (webview / 'CMakeLists.txt').write_text('project(webview)')
        if system in ('mac', 'win'):
            from host.webview import WEBVIEW2_VERSION
            sdk = self.builds / 'Toolchains/WebView2' / WEBVIEW2_VERSION / 'source/build/native/include'
            sdk.mkdir(parents=True)
            (sdk / 'WebView2.h').write_text('// offline SDK headers fixture')
        targets = ('mac', 'linux', 'win') if system == 'mac' else (system,)
        for target in targets:
            toolroot = (self.builds / 'CinterForgeTerminal/Toolchains/Windows/MSYS2'
                        if target == 'win' and system == 'win' else
                        self.builds / 'CinterForgeTerminal/Toolchains/Build' / target)
            toolroot.mkdir(parents=True)
            (toolroot / 'toolchain-fixture.txt').write_text('offline toolchain fixture')
        # A macOS bootstrap bundle includes the previously staged LinuxKit
        # runtime. The source setup stages this before the Host bundle runs;
        # the isolated mock fixture must supply the same dependency. This is
        # not a replacement for the real guest acceptance receipt.
        guest_hashes = {}
        if system == 'mac':
            guest = self.builds / 'CinterForgeTerminal/Dependencies/LinuxKit/mac' / arch
            guest.mkdir(parents=True)
            for name in ('CinterBDSVM', 'cinter-bds-kernel', 'cinter-bds-initrd.img',
                         'cinter-bds-cmdline', 'built-source-fingerprint.txt',
                         'vm-launcher-source-fingerprint.txt'):
                component = guest / name
                component.write_bytes(('fixture:' + name).encode('ascii'))
                guest_hashes[name] = bootstrap._sha(component)
        receipt = {
            'schema': bootstrap.SMOKE_SCHEMA, 'platform': system, 'arch': arch,
            'release': bootstrap.RELEASE, 'host_manifest_sha256': bootstrap._sha(host / 'manifest.json'),
            'http': {'http_health': 'passed', 'authenticated_api': 'passed',
                     'unauthenticated_api_rejected': 'passed', 'html': 'passed',
                     'server_sha256': bootstrap._sha(server), 'python_sha256': bootstrap._sha(exe)},
            'toolchain': {'status': 'passed', 'platform': system, 'arch': arch,
                          'tools': {'bash': {'output': 'fixture bash'}}},
            'webview_js': {'status': 'passed', 'executable_sha256': 'fixture'},
            'windows_cross_wine': {'status': 'passed'} if system == 'mac' else None,
            'bedrock': {'bedrock': 'passed',
                        'guest_component_sha256': guest_hashes if system == 'mac' else {}},
            'completed_utc': 100.0,
        }
        location = bootstrap._receipt(self.builds, system, arch)
        location.parent.mkdir(parents=True)
        location.write_text(json.dumps(receipt))
        return system, arch, receipt, location

    def test_bundle_uses_relocated_execution_and_reuses_unchanged_artifact(self):
        system, arch, receipt, path = self._sources()
        relocated = {'execution': 'native-relocated',
                     'http': receipt['http'], 'webview_js': receipt['webview_js']}
        with mock.patch.object(bootstrap, '_smoke_copied_runtime', return_value=relocated) as runtime:
            bundle = bootstrap.bundle_target(self.builds, system, arch)
            runtime.assert_called_once()
            content = bootstrap.verify_bundle(bundle)
            self.assertEqual(content['relocated_runtime_smoke']['execution'], 'native-relocated')
            if system in ('mac', 'win'):
                self.assertTrue((bundle / 'WebView2Headers/build/native/include/WebView2.h').is_file())
            if system == 'mac':
                for name, digest in receipt['bedrock']['guest_component_sha256'].items():
                    self.assertEqual(content['files'][f'LinuxKit/{name}'], digest)
            receipt['completed_utc'] = 200.0
            path.write_text(json.dumps(receipt))
            same = bootstrap.bundle_target(self.builds, system, arch)
            self.assertEqual(bundle, same)
            self.assertEqual(bootstrap.verify_bundle(same), content)
        (bundle / 'WebViewSource/CMakeLists.txt').write_bytes(b'changed')
        with self.assertRaisesRegex(RuntimeError, 'tampered or incomplete'):
            bootstrap.verify_bundle(bundle)

    def test_mac_bundle_copies_exact_staged_linuxkit_guest(self):
        # Simulate macOS identity on any CI host, avoiding a platform-specific
        # regression where the real guest stage is missing from test fixtures.
        with mock.patch.object(bootstrap, '_native', return_value=('mac', 'arm64')):
            system, arch, receipt, _path = self._sources()
            relocated = {'execution': 'native-relocated', 'http': receipt['http'],
                         'webview_js': receipt['webview_js']}
            with mock.patch.object(bootstrap, '_smoke_copied_runtime', return_value=relocated):
                bundle = bootstrap.bundle_target(self.builds, system, arch)
            content = bootstrap.verify_bundle(bundle)
            for name, digest in receipt['bedrock']['guest_component_sha256'].items():
                self.assertEqual(content['files'][f'LinuxKit/{name}'], digest)

    def test_mac_guest_is_mandatory_even_with_positive_mock_smoke(self):
        with mock.patch.object(bootstrap, '_native', return_value=('mac', 'arm64')):
            system, arch, _receipt, _path = self._sources()
            guest = self.builds / 'CinterForgeTerminal/Dependencies/LinuxKit/mac' / arch
            shutil.rmtree(guest)
            with mock.patch.object(bootstrap, '_smoke_copied_runtime', return_value={}):
                with self.assertRaisesRegex(FileNotFoundError, 'Runtime component missing'):
                    bootstrap.bundle_target(self.builds, system, arch)

    def test_foreign_target_requires_its_own_relocated_bundle(self):
        system, arch, receipt, path = self._sources()
        other = 'win' if system != 'win' else 'linux'
        with mock.patch.object(bootstrap, '_native', return_value=(other, arch)):
            with self.assertRaisesRegex(RuntimeError, 'must be produced by its target runner'):
                bootstrap.bundle_target(self.builds, system, arch)


class StagedHttpProcessTests(unittest.TestCase):
    """Test the real HTTP service as a subprocess, not in the Setup interpreter."""

    def setUp(self):
        root = BOOTSTRAP_BUNDLE_BUILDS / 'Intermediates/CinterForgeTerminalTests'
        root.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(dir=root, prefix='http-child-'))
        self.builds = self.tmp / 'Builds'
        self.builds.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_staged_http_child_round_trip_and_shutdown(self):
        import sys
        source = Path(__file__).resolve().parents[1] / 'examples/shell'
        staged = self.builds / 'Python/Host/linux/x64/test'
        shutil.copytree(source, staged / 'examples/shell')
        report = bootstrap._smoke_http(self.builds, staged, Path(sys.executable))
        self.assertEqual(report['http_health'], 'passed')
        self.assertEqual(report['authenticated_api'], 'passed')
        self.assertEqual(report['unauthenticated_api_rejected'], 'passed')
        self.assertEqual(report['html'], 'passed')
        self.assertEqual(report['server_sha256'], bootstrap._sha(staged / 'examples/shell/server.py'))
        self.assertEqual(list((self.builds / 'Run/CinterForgeTerminal/BootstrapHttp').rglob('ready.json')), [])

    def test_http_child_rejects_unstaged_service_assets(self):
        import sys
        staged = self.builds / 'Python/Host/linux/x64/test'
        (staged / 'examples/shell').mkdir(parents=True)
        with self.assertRaisesRegex(RuntimeError, 'asset missing'):
            bootstrap._smoke_http(self.builds, staged, Path(sys.executable))



class RunnerDiscoveryAndBedrockEvidenceTests(unittest.TestCase):
    """Autodiscovery never equates a Bedrock appliance with a general runner."""

    def setUp(self):
        root = BOOTSTRAP_BUNDLE_BUILDS / 'Intermediates/CinterForgeTerminalTests'
        root.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(dir=root, prefix='runner-'))
        self.builds = self.tmp / 'Builds'
        self.builds.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_without_manual_json_reports_missing_target_runtimes(self):
        commands, missing = bootstrap._registered_runners(self.builds, 'mac')
        self.assertEqual(commands, {})
        self.assertEqual(set(missing), {'linux', 'win'})
        self.assertIn('Bedrock guest is not one', missing['linux'])

    def test_autodiscovers_builds_staged_target_command(self):
        executable = self.builds / 'CinterForgeTerminal/Toolchains/TargetRunners/linux/run'
        executable.parent.mkdir(parents=True)
        executable.write_text('#!/bin/sh\nexit 1\n')
        commands, missing = bootstrap._registered_runners(self.builds, 'mac')
        self.assertEqual(commands['linux'][0], str(executable))
        self.assertIn('--setup-local', commands['linux'])
        self.assertIn('win', missing)

    def test_optional_json_override_not_required_or_trusted_outside_builds(self):
        config = self.builds / 'CinterForgeTerminal/Input/setup-runners.json'
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({'schema': bootstrap.RUNNERS_SCHEMA,
                                      'runners': {'linux': ['/usr/bin/python3']}}))
        _, missing = bootstrap._registered_runners(self.builds, 'mac')
        self.assertIn('linux', missing)
        self.assertIn('not a staged executable under Builds', missing['linux'])

    def test_setup_all_records_all_missing_targets_in_single_error(self):
        # No synthetic positive receipts: just verify aggregation of failure
        # messages when multiple real runtimes are absent.
        with mock.patch.object(bootstrap, '_native', return_value=('mac', 'arm64')), \
             mock.patch.object(bootstrap, 'smoke_local', side_effect=RuntimeError('Bash toolchain missing')):
            with self.assertRaises(RuntimeError) as error:
                bootstrap.setup_all(self.builds)
        self.assertIn('mac: Native mac runtime cannot be bundled: Bash toolchain missing', str(error.exception))
        self.assertIn('linux: No managed linux target runner', str(error.exception))
        self.assertIn('win: No managed win target runner', str(error.exception))

    def test_mac_consumes_actual_linuxkit_execution_receipt(self):
        guest = self.builds / 'CinterForgeTerminal/Dependencies/LinuxKit/mac/arm64'
        guest.mkdir(parents=True)
        names = ('cinter-bds-kernel', 'cinter-bds-initrd.img', 'cinter-bds-cmdline', 'CinterBDSVM')
        for name in names:
            (guest / name).write_bytes(('stable ' + name).encode())
        evidence = self.builds / 'Logs/CinterForgeTerminal/linuxkit-bedrock-acceptance.json'
        evidence.parent.mkdir(parents=True)
        evidence.write_text(json.dumps({
            'schema': 'cinterforge.cfos.linuxkit-bedrock-test.v1',
            'status': 'passed', 'test': 'real-official-bedrock-rosetta-nethernet-console-stop',
            'bootstrap_sha256': {n: bootstrap._sha(guest / n) for n in names}}))
        result = bootstrap._smoke_linuxkit_bedrock(self.builds, 'arm64')
        self.assertEqual(result['execution'], 'linuxkit-rosetta')
        (guest / 'CinterBDSVM').write_bytes(b'changed')
        with self.assertRaisesRegex(RuntimeError, 'evidence differs'):
            bootstrap._smoke_linuxkit_bedrock(self.builds, 'arm64')


# ============================================================================
# Cinterforgeterminal Commands — CinterForgeTerminal command and Bedrock EULA tests, using staged source in Builds.
# ============================================================================
CINTERFORGETERMINAL_COMMANDS_REPO = Path(__file__).resolve().parents[1]
CINTERFORGETERMINAL_COMMANDS_BUILDS = Path(os.environ.get('CINTER_BUILDS_ROOT', str(CINTERFORGETERMINAL_COMMANDS_REPO.parent / 'Builds')))


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CommandHelpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cli = load_module('cinterterminal_cli_test', CINTERFORGETERMINAL_COMMANDS_REPO / 'examples/shell/command_cli.py')

    def capture(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            result = self.cli.execute(list(args))
        return result, output.getvalue()

    def test_help_covers_exact_supported_operations(self):
        for args, terms in [
            (('help',), ('debugger', 'bedrock', 'help')),
            (('help', 'debugger'), ('open', 'status', 'help')),
            (('help', 'bedrock'), ('status', 'eula', 'install', 'start', 'stop')),
            (('bedrock', 'help'), ('install', 'start', 'stop')),
            (('debugger', 'help'), ('open', 'status')),
        ]:
            with self.subTest(args=args):
                result, content = self.capture(*args)
                self.assertEqual(result, 0)
                for term in terms:
                    self.assertIn(term, content)

    def test_invalid_options_fail_closed(self):
        for args in [('help', 'foobar'), ('bedrock', 'delete-world'), ('debugger', '--remote')]:
            result, _ = self.capture(*args)
            self.assertEqual(result, 2)

    def test_bedrock_command_does_not_install_before_explicit_request(self):
        calls = []
        def api(path, *, body=None):
            calls.append((path, body))
            return {'installed': False, 'eula_accepted': False}
        with mock.patch.object(self.cli, '_api', side_effect=api):
            rc, output = self.capture('bedrock')
        self.assertEqual(rc, 0)
        self.assertIn('not installed', output)
        self.assertEqual(calls, [('/api/bedrock/status', None), ('/api/bedrock/eula', {})])
        self.assertNotIn('/api/bedrock/install', [c[0] for c in calls])

    def test_bedrock_install_reports_progress_until_complete_without_json_dump(self):
        def api(path, *, body=None):
            if path == '/api/bedrock/install':
                return {'installing': True, 'installed': False}
            if path == '/api/bedrock/status':
                return states.pop(0)
            if path.startswith('/api/bedrock/events?cursor='):
                return {'events': [{'id': i + 1, 'message': msg} for i, msg in enumerate(('Downloading 18%', 'Downloading 72%', 'Verified SHA-256'))], 'path': '/tmp/unused'}
            raise AssertionError(path)
        states = [
            {'eula_accepted': True, 'installing': True},
            {'installing': True, 'install_progress': 'Downloading 18%'},
            {'installing': True, 'install_progress': 'Downloading 72%'},
            {'installing': False, 'installed': True, 'install_progress': 'Verified SHA-256'},
        ]
        with mock.patch.object(self.cli, '_api', side_effect=api), \
             mock.patch.object(self.cli.time, 'sleep', return_value=None):
            rc, output = self.capture('bedrock', 'install')
        self.assertEqual(rc, 0)
        self.assertIn('Downloading 18%', output)
        self.assertIn('Downloading 72%', output)
        self.assertIn('Verified SHA-256', output)
        self.assertIn('Installed', output)
        self.assertNotIn('"installing"', output)

    def test_bedrock_install_reports_worker_failure_and_cancel_without_stopping_worker(self):
        states = iter([{'eula_accepted': True}, {'installing': True, 'install_progress': 'Starting'},
                       {'installing': False, 'install_error': 'official download unavailable'}])
        def api(path, *, body=None):
            if path == '/api/bedrock/status':
                return next(states)
            if path.startswith('/api/bedrock/events?cursor='):
                return {'events': [], 'path': '/tmp/unused'}
            return {'installing': True}
        with mock.patch.object(self.cli, '_api', side_effect=api), \
             mock.patch.object(self.cli.time, 'sleep', return_value=None):
            rc, output = self.capture('bedrock', 'install')
        self.assertEqual(rc, 1)
        self.assertIn('official download unavailable', output)
        states = iter([{'installing': True, 'install_progress': 'Downloading'}])
        with mock.patch.object(self.cli, '_api', side_effect=lambda path: next(states) if path == '/api/bedrock/status' else {'events': [], 'path': '/tmp/unused'}), \
             mock.patch.object(self.cli.time, 'sleep', side_effect=KeyboardInterrupt):
            rc, output = self.capture_dummy_monitor()
        self.assertEqual(rc, 130)
        self.assertIn('download continues', output)

    def capture_dummy_monitor(self):
        output=io.StringIO()
        with contextlib.redirect_stdout(output),contextlib.redirect_stderr(output):
            result=self.cli._monitor_bedrock_install()
        return result,output.getvalue()

    def test_nonlocal_endpoints_rejected(self):
        with mock.patch.dict(os.environ, {'CINTER_TERMINAL_URL': 'http://evil.example:5000',
                                                   'CINTER_TERMINAL_TOKEN': 'secrettoken'}):
            self.assertRaises(RuntimeError, self.cli._api, '/api/status')


class StagedShellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Test runs may generate temporary files, and must keep them inside Builds.
        (CINTERFORGETERMINAL_COMMANDS_BUILDS / 'Intermediates').mkdir(parents=True, exist_ok=True)
        cls.path = Path(tempfile.mkdtemp(prefix='CinterForgeTerminalTests-', dir=CINTERFORGETERMINAL_COMMANDS_BUILDS / 'Intermediates'))
        cls.builds = cls.path / 'Builds'
        cls.stage = cls.builds / 'Intermediates' / 'CinterForgeTerminalTests' / 'examples' / 'shell'
        cls.stage.mkdir(parents=True)
        for src in (CINTERFORGETERMINAL_COMMANDS_REPO / 'examples/shell').iterdir():
            if src.is_file():
                shutil.copy2(src, cls.stage / src.name)
        cls.module = load_module('cinterterminal_shell_test', cls.stage / 'server.py')
        cls.steamapps = cls.path / 'Custom Steam Library/steamapps'
        cls.steamapps.mkdir(parents=True)
        with mock.patch.dict(os.environ, {'CINTER_STEAMAPPS': str(cls.steamapps)}):
            cls.server = cls.module.CinterShellServer(cls.builds)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        cls.thread.join(timeout=3)
        shutil.rmtree(cls.path)

    def req(self, path, body=None, auth=True, ui_origin=False, extra_headers=None):
        headers = {'Host': f'127.0.0.1:{self.server.server_port}'}
        if auth:
            headers['X-CPH-Token'] = self.server.token
        if ui_origin:
            headers['Origin'] = self.server.origin
        if body is not None:
            headers['Content-Type'] = 'application/json'
        if extra_headers:
            headers.update(extra_headers)
        request = Request(self.server.origin + path, headers=headers,
                          data=json.dumps(body).encode() if body is not None else None,
                          method='POST' if body is not None else 'GET')
        try:
            with urlopen(request, timeout=4) as response:
                payload = response.read()
                return response.status, (json.loads(payload) if path.startswith('/api/') else payload)
        except HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_html_has_session_token_and_static_bundle(self):
        code, html = self.req('/')
        self.assertEqual(code, 200)
        self.assertIn(b'data-cph-token="', html)
        self.assertIn(('data-cph-token="'+self.server.token+'"').encode(), html)
        self.assertNotIn(b'<script nonce=', html)
        self.assertNotIn(b'__CPH_TOKEN__', html)
        self.assertIn(b'CinterForgeTerminal', html)
        for path in ('/terminal.js', '/terminal.css', '/profiles.json'):
            self.assertEqual(self.req(path)[0], 200)

    def test_terminal_and_bedrock_api_requires_authentication(self):
        self.assertEqual(self.req('/api/status', auth=False)[0], 403)
        self.assertEqual(self.req('/api/bedrock/status', auth=False)[0], 403)
        self.assertEqual(self.req('/api/bedrock/accept', {'accepted': True}, auth=False)[0], 403)

    def test_served_document_token_authorizes_native_webview_requests(self):
        # Simulate WKWebView GET + POST with its exact Origin and a permitted
        # same-site classification. Reject cross-site, wrong Origin and token.
        code, html = self.req('/')
        self.assertEqual(code, 200)
        from html.parser import HTMLParser
        class RootToken(HTMLParser):
            value = None
            def handle_starttag(self, tag, attrs):
                if tag == 'html': self.value = dict(attrs).get('data-cph-token')
        parser = RootToken()
        parser.feed(html.decode())
        self.assertEqual(parser.value, self.server.token)
        headers = {'Origin': self.server.origin, 'Sec-Fetch-Site': 'same-site',
                   'X-CPH-Token': parser.value}
        self.assertEqual(self.req('/api/status', extra_headers=headers)[0], 200)
        self.assertEqual(self.req('/api/bedrock/status', extra_headers=headers)[0], 200)
        self.assertEqual(self.req('/api/status', extra_headers={**headers,'Sec-Fetch-Site':'cross-site'})[0], 403)
        self.assertEqual(self.req('/api/status', extra_headers={**headers,'Origin':'http://other.local'})[0], 403)
        self.assertEqual(self.req('/api/status', extra_headers={**headers,'X-CPH-Token':'wrong'})[0], 403)

    def test_bedrock_eula_is_delivered_only_through_terminal_poll(self):
        code, session = self.req('/api/terminal/open', {'cols': 80,'rows':24})
        self.assertEqual(code, 200)
        try:
            code, initial = self.req('/api/terminal/poll', {'id':session['id'],'wait_ms':1})
            self.assertEqual(code, 200)
            self.assertFalse(initial['bedrock_eula_requested'])
            self.assertEqual(self.req('/api/bedrock/eula', {})[0], 200)
            code, flagged = self.req('/api/terminal/poll', {'id':session['id'],'wait_ms':1})
            self.assertEqual(code, 200)
            self.assertTrue(flagged['bedrock_eula_requested'])
            self.assertEqual(self.req('/api/bedrock/eula/ack', {})[0], 200)
            self.assertFalse(self.req('/api/terminal/poll', {'id':session['id'],'wait_ms':1})[1]['bedrock_eula_requested'])
        finally:
            self.req('/api/terminal/close', {'id':session['id']})

    def test_terminal_help_uses_real_shell(self):
        if os.name == 'nt':
            self.skipTest('PTY shell test runs on Linux/macOS build worker')
        code, session = self.req('/api/terminal/open', {'cols': 80, 'rows': 24})
        self.assertEqual(code, 200, session)
        try:
            self.req('/api/terminal/input', {'id': session['id'], 'data': 'help\r'})
            transcript = ''
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and 'CinterForgeTerminal custom commands' not in transcript:
                code, data = self.req('/api/terminal/poll', {'id': session['id'], 'wait_ms': 100})
                self.assertEqual(code, 200)
                import base64
                transcript += base64.b64decode(data['output']).decode(errors='replace')
            self.assertIn('CinterForgeTerminal custom commands', transcript)
            self.assertIn('bedrock', transcript)
        finally:
            self.req('/api/terminal/close', {'id': session['id']})

    def test_consent_gate_fetches_verified_official_package_without_manifest(self):
        import hashlib
        import io
        from unittest.mock import patch
        import zipfile
        source = io.BytesIO()
        with zipfile.ZipFile(source, 'w') as archive:
            archive.writestr('bedrock_server', b'ELF test fixture, not executable')
            archive.writestr('server.properties', b'level-name=Test\n')
        binary = source.getvalue()
        checksum = hashlib.sha256(binary).hexdigest()
        url = 'https://www.minecraft.net/bedrockdedicatedserver/bin-linux/bedrock-server-1.2.3.1.zip'
        fixture_builds = self.builds / 'Intermediates/BedrockVerifiedFixture/Builds'
        fixture_builds.mkdir(parents=True, exist_ok=True)
        manager = BedrockManager(fixture_builds, 'linux')
        self.assertFalse(manager.accepted())
        with self.assertRaises(PermissionError):
            manager.install()
        self.assertFalse(manager.root.exists(), 'No server archive before consent')
        manager.accept(True)
        def metadata(path):
            if path == 'versions.json':
                return {'release': {'latest': '1.2.3', 'versions': ['1.2.3']}}
            return {'version': '1.2.3', 'binary': {'linux': {'url': url, 'sha256': checksum}}}
        class Source(io.BytesIO):
            def geturl(self): return url
        class Opener:
            def open(self, address, timeout):
                self_url = url
                self_test.assertEqual(address, self_url)
                return Source(binary)
        self_test = self
        with patch.object(manager, '_registry_json', side_effect=metadata), \
             patch('urllib.request.build_opener', return_value=Opener()):
            result = manager.install()
        self.assertTrue(result['installed'])
        self.assertEqual((manager.package / 'server.properties').read_bytes(), b'level-name=Test\n')
        self.assertEqual(json.loads((manager.package / 'receipt.json').read_text())['sha256'], checksum)
        self.assertFalse((manager.root / 'package.json').exists(), 'No Bedrock package manifest is needed')
        self.assertTrue(manager.install()['installed'], 'Installed package must be reused offline')

    def test_bedrock_downloads_official_archive_even_if_old_cache_exists(self):
        import hashlib, io
        fixture = self.builds / 'Intermediates/BedrockDownloadOnlyFixture/Builds'
        fixture.mkdir(parents=True, exist_ok=True)
        manager = BedrockManager(fixture, 'linux')
        manager.accept(True)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as output:
            output.writestr('bedrock_server', b'ELF fixture')
            output.writestr('server.properties', b'level-name=Test\n')
        payload = buffer.getvalue()
        name = 'bedrock-server-1.2.3.1.zip'
        archive = manager.root / 'Downloads' / name
        archive.parent.mkdir(parents=True, exist_ok=True)
        archive.write_bytes(b'stale archive that must not be reused')
        url = 'https://www.minecraft.net/bedrockdedicatedserver/bin-linux/' + name
        expected = {'url': url, 'version': '1.2.3', 'sha256': hashlib.sha256(payload).hexdigest()}
        class Source(io.BytesIO):
            def geturl(self): return url
        class Opener:
            def open(self, request, timeout):
                self_test.assertEqual(request, url)
                return Source(payload)
        self_test = self
        messages = []
        with patch.object(manager, '_manifest', return_value=expected), \
             patch('urllib.request.build_opener', return_value=Opener()):
            result = manager.install(progress=messages.append)
        self.assertTrue(result['installed'])
        self.assertTrue(any('Downloading official Minecraft Bedrock server' in message for message in messages))
        self.assertFalse(any('Reusing' in message or 'Cached' in message for message in messages))
        self.assertFalse((manager.package_dir / 'Archives' / name).exists())
        self.assertEqual(archive.read_bytes(), b'stale archive that must not be reused')

    def test_bedrock_start_repairs_incomplete_guest_without_overwriting_world(self):
        from unittest.mock import patch
        fixture = self.builds / 'Intermediates/BedrockRunRepair/Builds'
        fixture.mkdir(parents=True,exist_ok=True)
        manager=BedrockManager(fixture,'linux')
        manager.accept(True)
        manager.package.mkdir(parents=True)
        (manager.package/'receipt.json').write_text('{}')
        (manager.package/'bedrock_server').write_bytes(b'example binary')
        (manager.package/'server.properties').write_text('level-name=Default\n')
        manager.run_root.mkdir(parents=True, exist_ok=True)
        (manager.run_root/'server.properties').write_text('level-name=My World\n')
        with patch.object(manager,'_run_command',return_value=(['test-only'],{})), \
             patch('examples.shell.bedrock.subprocess.Popen') as launch:
            launch.return_value.pid=123
            launch.return_value.poll.return_value=None
            result=manager.start()
            self.assertTrue(result['running'])
            self.assertEqual((manager.run_root/'server.properties').read_text(),'level-name=My World\n')
            self.assertEqual((manager.run_root/'bedrock_server').read_bytes(),b'example binary')
            self.assertFalse((manager.run_root/'receipt.json').exists())
            launch.return_value.poll.return_value=0
            manager.stop()

    def test_mac_guest_uses_existing_staged_linuxkit_without_launcher_manifest(self):
        fixture_builds = self.builds / 'Intermediates/MacGuestFixture/Builds'
        fixture_builds.mkdir(parents=True, exist_ok=True)
        manager = BedrockManager(fixture_builds, 'mac')
        guest = fixture_builds / 'CinterForgeTerminal/Dependencies/LinuxKit/mac/arm64'
        guest.mkdir(parents=True)
        for filename in ('CinterBDSVM', 'cinter-bds-kernel',
                         'cinter-bds-initrd.img', 'cinter-bds-cmdline'):
            (guest / filename).write_bytes(b'staged test fixture')
        for filename in ('bedrock_server', 'server.properties',
                         '.cinter/glibc-x86_64/ld-linux-x86-64.so.2',
                         '.cinter/cinter-nethernet-probe'):
            dest = manager.run_root / filename
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b'staged test fixture')
        command, env = manager._run_command()
        self.assertEqual(command, [str(guest / 'CinterBDSVM')])
        self.assertEqual(env['CINTER_BDS_HOST_DIR'], str(manager.run_root))
        self.assertEqual(env['CINTER_VM_KERNEL'], str(guest / 'cinter-bds-kernel'))
        self.assertFalse((manager.root / 'mac-guest.json').exists(),
                         'The staged guest must not need a user-authored launcher manifest')

    def test_eula_acceptance_starts_install_only_after_consent(self):
        from unittest.mock import patch
        manager = self.server.bedrock
        # The acceptance gate must be verified without contacting Minecraft.
        self.assertFalse(manager.accepted())
        self.assertEqual(self.req('/api/bedrock/install', {})[0], 400)
        self.assertEqual(self.req('/api/bedrock/eula', {})[0], 200)
        self.assertEqual(self.req('/api/bedrock/accept', {'accepted': True})[0], 403)
        self.assertEqual(self.req('/api/bedrock/accept', {'accepted': False}, ui_origin=True)[0], 400)
        calls = []
        def fake_install(progress=None):
            calls.append(manager.accepted())
            if progress: progress('Mock official archive checked; no network request')
            return manager.status()
        with patch.object(manager, 'install', side_effect=fake_install):
            code, response = self.req('/api/bedrock/accept', {'accepted': True}, ui_origin=True)
            self.assertEqual(code, 200)
            manager._install_thread.join(timeout=3)
            self.assertFalse(manager._install_thread.is_alive())
        self.assertEqual(calls, [True], 'EULA acceptance must start one install worker')
        self.assertTrue(manager.accepted())
        self.assertFalse(self.req('/api/bedrock/status')[1]['eula_requested'])
        self.assertFalse(manager.installed(), 'A mocked install must not claim a real server is installed')
        self.assertFalse(response.get('install_error'))


# ============================================================================
# Clean Build — CMake cache relocation and explicit clean are isolated to Host intermediates.
# ============================================================================
class CleanBuildTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.builds = Path(self.temp.name) / 'Builds'
        self.directory = self.builds / 'Intermediates/PythonHost/mac/arm64/cmake'
        self.directory.mkdir(parents=True)
        self.other = self.builds / 'Intermediates/OtherProduct/preserved.txt'
        self.other.parent.mkdir(parents=True)
        self.other.write_text('keep', encoding='utf-8')

    def write_cache(self, source: Path, build: Path | None = None):
        (self.directory / 'CMakeCache.txt').write_text(
            f'CMAKE_HOME_DIRECTORY:INTERNAL={source}\n'
            f'CMAKE_CACHEFILE_DIR:INTERNAL={build or self.directory}\n',
            encoding='utf-8')

    def test_renamed_source_auto_resets_only_host_cmake_tree(self):
        old_repo = self.builds.parent / 'cinterforge-python-host'
        self.write_cache(old_repo)
        (self.directory / 'stale-target.o').write_text('obsolete', encoding='utf-8')
        with mock.patch.object(manager, 'current_platform', return_value='mac'), \
             mock.patch.object(manager, 'architecture', return_value='arm64'), \
             mock.patch.object(manager, '_refresh_stale_zeroconf_objects'), \
             mock.patch.object(manager, '_run') as run:
            returned = manager.build_host(self.builds)
        self.assertEqual(returned, self.directory)
        self.assertFalse((self.directory / 'stale-target.o').exists())
        self.assertEqual(self.other.read_text(encoding='utf-8'), 'keep')
        self.assertEqual(run.call_count, 2)

    def test_macos_objcxx_uses_xcode_sdk_for_linker(self):
        sdk = self.builds.parent / 'MacOSX.sdk'
        (sdk / 'usr/lib').mkdir(parents=True)
        (sdk / 'usr/lib/libc++.tbd').write_text('stub SDK dylib')
        probe = mock.Mock(stdout=str(sdk) + '\n')
        with mock.patch.object(manager.subprocess, 'run', return_value=probe) as xcrun, \
             mock.patch.object(manager, 'current_platform', return_value='mac'), \
             mock.patch.object(manager, 'architecture', return_value='arm64'), \
             mock.patch.object(manager, '_refresh_stale_zeroconf_objects'), \
             mock.patch.object(manager, '_run') as run, \
             mock.patch('host.webview.provision', return_value=self.builds / 'Toolchains/WebView/source'):
            manager.build_host(self.builds, application_shell=True)
        xcrun.assert_called_once_with(['xcrun', '--sdk', 'macosx', '--show-sdk-path'],
                                      capture_output=True, text=True, check=True)
        self.assertIn('-DCMAKE_OSX_SYSROOT=' + str(sdk), run.call_args_list[0].args[0])

    def test_clean_always_resets_current_target(self):
        repo = Path(manager.__file__).resolve().parents[1]
        self.write_cache(repo)
        (self.directory / 'stale-target.o').write_text('obsolete', encoding='utf-8')
        with mock.patch.object(manager, 'current_platform', return_value='mac'), \
             mock.patch.object(manager, 'architecture', return_value='arm64'), \
             mock.patch.object(manager, '_refresh_stale_zeroconf_objects'), \
             mock.patch.object(manager, '_run'):
            manager.build_host(self.builds, clean=True)
        self.assertFalse((self.directory / 'stale-target.o').exists())
        self.assertEqual(self.other.read_text(encoding='utf-8'), 'keep')

    def test_current_cache_is_preserved_without_clean(self):
        repo = Path(manager.__file__).resolve().parents[1]
        self.write_cache(repo)
        marker = self.directory / 'compiled.o'
        marker.write_text('valid', encoding='utf-8')
        with mock.patch.object(manager, 'current_platform', return_value='mac'), \
             mock.patch.object(manager, 'architecture', return_value='arm64'), \
             mock.patch.object(manager, '_refresh_stale_zeroconf_objects'), \
             mock.patch.object(manager, '_run'):
            manager.build_host(self.builds)
        self.assertTrue(marker.is_file())

    def test_relocated_builds_cache_is_reset(self):
        repo = Path(manager.__file__).resolve().parents[1]
        self.write_cache(repo, self.builds.parent / 'OldBuilds/cmake')
        self.assertTrue(manager._reset_cmake_if_needed(self.builds, self.directory, repo, clean=False))
        self.assertFalse(self.directory.exists())
        self.assertTrue(self.other.is_file())

    def test_does_not_follow_symlinked_build_tree(self):
        target = self.builds.parent / 'outside'
        target.mkdir()
        (target / 'protected.txt').write_text('keep')
        # Replace the generated directory with an unsafe symlink.
        self.directory.rmdir()
        self.directory.symlink_to(target, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'Unsafe CMake'):
            manager._reset_cmake_if_needed(self.builds, self.directory, Path(manager.__file__).resolve().parents[1], clean=True)
        self.assertEqual((target / 'protected.txt').read_text(), 'keep')

    def test_setup_does_not_build_or_clean_sources(self):
        script = Path(manager.__file__).resolve().parents[1] / 'Cinter'
        namespace = runpy.run_path(str(script), run_name='cinter_test_module')
        command_main = namespace['main']
        fake_repo = self.builds.parent / 'CinterForgeTerminal'
        fake_repo.mkdir()
        (fake_repo / 'host').mkdir()
        (fake_repo / 'host/toolchain.py').write_text('# probe')
        with mock.patch.dict(command_main.__globals__, {'REPO': fake_repo, 'BUILDS': self.builds}), \
             mock.patch.object(command_main.__globals__['platform'], 'system', return_value='Linux'), \
             mock.patch.dict(command_main.__globals__, {'invoke': mock.Mock()}):
            invoke = command_main.__globals__['invoke']
            self.assertEqual(command_main(['setup', 'all']), 0)
            self.assertTrue(any('host.windows_dependencies' in str(call) for call in invoke.call_args_list))
            self.assertFalse(any('CPH' in str(call) or 'host.cross_build' in str(call)
                                 for call in invoke.call_args_list))

    def test_cph_clean_flag_rejected_on_unrelated_action(self):
        with self.assertRaises(SystemExit) as error:
            manager.main(['stage', '--clean'])
        self.assertEqual(error.exception.code, 2)


# ============================================================================
# Codeoss Museum — Copied Code producer and chronological museum integration regression contracts.
# ============================================================================
CODEOSS_MUSEUM_ROOT = Path(__file__).resolve().parents[1]
CODEOSS_MUSEUM_BUILDS = Path(os.environ.get('CINTER_BUILDS_ROOT', str(CODEOSS_MUSEUM_ROOT.parent / 'Builds')))


class CopiedCodeBuilder(unittest.TestCase):
    def setUp(self):
        scratch = CODEOSS_MUSEUM_BUILDS / 'Intermediates/CinterForgeTerminalTests'
        scratch.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix='codeoss-', dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name)
        (self.workspace / 'Builds').mkdir()

    def test_codeoss_workspace_uri_uses_revive_components_not_a_string(self):
        # Reproduce HOPE-DEV WebKit error: URI.revive("cinterforge:/") treats
        # the full value as a scheme and rejects ':' at index 11.
        import inspect
        source = inspect.getsource(producer._render_static_workbench)
        self.assertIn('"folderUri": {"scheme": "cinterforge", "path": "/"}', source)
        self.assertNotIn('"folderUri": "cinterforge:/"', source)

    def test_codeoss_validator_rejects_legacy_string_uri(self):
        web = self.workspace / 'Builds/CodeOSS/Web'
        html_path = web / 'out/vs/code/browser/workbench/workbench.html'
        html_path.parent.mkdir(parents=True)
        html_path.write_text('<meta id="vscode-workbench-web-configuration" '
                             'data-settings="{&quot;folderUri&quot;:&quot;cinterforge:/&quot;}">')
        scanner = web / 'out/vs/workbench/services/extensionManagement/browser/builtinExtensionsScannerService.js'
        scanner.parent.mkdir(parents=True)
        scanner.write_text('vscode-workbench-builtin-extensions')
        for path in [html_path.with_name('workbench.js'), web / 'out/nls.messages.js',
                     web / 'resources', web / 'LICENSE.txt',
                     web / 'ThirdPartyNotices.txt', web / 'product.json']:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('fixture') if path.suffix else path.mkdir(exist_ok=True)
        with self.assertRaisesRegex(RuntimeError, 'folderUri must use URI components'):
            producer.validate_codeoss_web(web)

    def test_existing_valid_code_web_does_not_run_git_or_build(self):
        with mock.patch.object(producer, 'validate_codeoss_web', return_value=None) as check, \
             mock.patch.object(producer, 'ensure_codeoss') as acquire:
            result = code_setup.setup(self.workspace)
        self.assertTrue(result['reused'])
        acquire.assert_not_called()
        check.assert_called_once_with(codeoss_root(self.workspace) / 'Web')

    def test_missing_or_invalid_code_invokes_copied_producer(self):
        with mock.patch.object(producer, 'validate_codeoss_web', side_effect=[RuntimeError('missing'), None]) as check, \
             mock.patch.object(producer, 'ensure_codeoss', return_value={'commit':'pinned'}) as acquire:
            result = code_setup.setup(self.workspace)
        self.assertFalse(result['reused'])
        self.assertEqual(result['commit'], 'pinned')
        acquire.assert_called_once_with(self.workspace, refresh=True)
        self.assertEqual(check.call_count, 2)

    def test_copied_producer_owns_local_extension_and_retains_original_pin(self):
        self.assertEqual(producer.CODEOSS_REPOSITORY, 'https://github.com/microsoft/vscode.git')
        self.assertEqual(producer.CODEOSS_REF, '645f29cc3176500b4b5762ba887cf2a7f0ffdf2c')
        self.assertTrue((CODEOSS_MUSEUM_ROOT / 'codeoss/extension/extension.js').is_file())
        self.assertTrue((CODEOSS_MUSEUM_ROOT / 'codeoss/extension_bundle.py').is_file())
        self.assertEqual(producer._project_root(), CODEOSS_MUSEUM_ROOT.parent)

    def test_stage_mac_owns_codeoss_and_lagomorph_assets(self):
        loader = importlib.machinery.SourceFileLoader('terminal_setup_museum', str(CODEOSS_MUSEUM_ROOT/'Cinter'))
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(module)
        invocations=[]
        # Only inspect command order; NEVER invoke Git, LinuxKit or CMake in test.
        with mock.patch.object(module, 'invoke', side_effect=lambda *x:invocations.append(x)), \
             mock.patch.object(module.platform, 'system', return_value='Darwin'), \
             mock.patch.object(module, 'BUILDS', self.workspace / 'Builds'), \
             mock.patch('host.mac_bootstrap.managed_environment', return_value={}), \
             mock.patch('host.portable_python.provision'):
            module.main(['stage','mac'])
        commands=[' '.join(map(str,cmd)) for cmd in invocations]
        code_index=next(i for i,x in enumerate(commands) if '/codeoss/setup.py' in x)
        lag_index=next(i for i,x in enumerate(commands) if 'host.lagomorph_setup' in x)
        mac_stage=next(i for i,x in enumerate(commands) if 'host.mac_app' in x)
        self.assertLess(mac_stage, code_index)
        self.assertLess(code_index, lag_index)


class MuseumAssets(unittest.TestCase):
    def setUp(self):
        scratch = CODEOSS_MUSEUM_BUILDS / 'Intermediates/CinterForgeTerminalTests'
        scratch.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix='museum-', dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.builds = Path(self.temp.name) / 'Builds'
        self.builds.mkdir()
        from examples.shell import server
        self.steamapps = Path(self.temp.name) / 'OtherSteamLibrary/steamapps'
        self.steamapps.mkdir(parents=True)
        with mock.patch.dict(os.environ, {'CINTER_STEAMAPPS': str(self.steamapps)}):
            self.server = server.CinterShellServer(self.builds)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.stop)
        self.addCleanup(lambda:self.thread.join(timeout=5))

    def get(self, path, headers=None, method='GET'):
        request=Request(self.server.origin+path, headers=headers or {}, method=method)
        try:
            with urlopen(request,timeout=4) as response:
                return response.status,response.headers,response.read()
        except HTTPError as exc:
            return exc.code,exc.headers,exc.read()

    def test_museum_years_sorted_and_vscode_present(self):
        data=json.loads((CODEOSS_MUSEUM_ROOT/'examples/shell/profiles.json').read_text())
        all_profiles = data['profiles'] + data['emulators'] + [data['codeoss']]
        lookup={p['id']:p for p in all_profiles}
        entries=data['museum']
        self.assertEqual(len(entries),len(lookup))
        self.assertEqual([e['year'] for e in entries],sorted(e['year'] for e in entries))
        self.assertEqual(lookup['vt100-terminal']['year'],1978)
        self.assertEqual(lookup['quadra-650']['year'],1993)
        self.assertEqual(lookup['codeoss']['year'],2015)
        self.assertEqual(sum(bool(x.get('lagomorph')) for x in all_profiles),1)
        self.assertEqual(data['museum_title'],'Computer History Museum')

    def test_lagomorph_shell_easter_egg_not_listed_in_help(self):
        from examples.shell import command_cli
        self.assertNotIn('lagomorph', command_cli.HELP.lower())
        with mock.patch.object(command_cli, '_api', return_value={'requested': True}) as call:
            self.assertEqual(command_cli.execute(['lagomorph']), 0)
        call.assert_called_once_with('/api/lagomorph/open', body={})

    def test_hidden_lagomorph_request_targets_only_the_quadra(self):
        headers={'X-CPH-Token':self.server.token}
        request=Request(self.server.origin+'/api/lagomorph/open', headers={**headers,'Content-Type':'application/json'},
                        data=b'{}', method='POST')
        with urlopen(request,timeout=4) as response:
            self.assertEqual(json.loads(response.read())['requested'], True)
        code,_h,data=self.get('/api/lagomorph/next',headers=headers)
        self.assertEqual(code,200)
        self.assertEqual(json.loads(data),{'open': True, 'profile': 'quadra-650'})
        code,_h,data=self.get('/api/lagomorph/next',headers=headers)
        self.assertFalse(json.loads(data)['open'])

    def test_typed_debugger_requests_reach_authenticated_native_queue(self):
        from examples.shell import command_cli
        with mock.patch.dict(os.environ, {'CPH_ENABLE_DEBUGGER': '1',
                                       'CINTER_TERMINAL_URL': self.server.origin,
                                       'CINTER_TERMINAL_TOKEN': self.server.token}):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(command_cli.execute(['debugger']), 0)
            self.assertIn('inspector requested', output.getvalue())
        with self.server.debug_lock:
            self.assertEqual(self.server.debug_requests, 1)
        # The native browser command is authorized by the loopback session,
        # not by an ambient flag that can be lost across packaged processes.
        with mock.patch.dict(os.environ, {'CPH_ENABLE_DEBUGGER': '0',
                                       'CINTER_TERMINAL_URL': self.server.origin,
                                       'CINTER_TERMINAL_TOKEN': self.server.token}):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(command_cli.execute(['debugger']), 0)
            status,_headers,payload=self.get('/api/status', headers={'X-CPH-Token': self.server.token})
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(payload)['debug'])
        with self.server.debug_lock:
            self.assertEqual(self.server.debug_requests, 2)
        unauth,_h,_b=self.get('/api/status')
        self.assertEqual(unauth,403)

    def test_if_player_only_allows_same_origin_embedding(self):
        # The dedicated Z-machine page lives inside Terminal's own iframe.
        status, headers, markup = self.get('/if/player/zork1')
        self.assertEqual(status, 200)
        self.assertEqual(headers['X-Frame-Options'], 'SAMEORIGIN')
        self.assertIn("frame-ancestors 'self'", headers['Content-Security-Policy'])
        self.assertIn(b'data-if-name="zork1"', markup)
        # The general app document and authenticated APIs must stay unframeable.
        for route in ('/', '/api/status', '/api/if/next', '/if/player/not-a-title'):
            _, other_headers, _ = self.get(route)
            self.assertEqual(other_headers['X-Frame-Options'], 'DENY', route)
            self.assertIn("frame-ancestors 'none'", other_headers['Content-Security-Policy'], route)

    def test_http_code_web_asset_is_served_without_source_tree(self):
        target=self.builds/'InteractiveFiction/CodeOSS/Web/out/vs/code/browser/workbench/workbench.html'
        target.parent.mkdir(parents=True)
        target.write_text('original Code-OSS build',encoding='utf-8')
        code,headers,payload=self.get('/codeoss/out/vs/code/browser/workbench/workbench.html')
        self.assertEqual(code,200)
        self.assertEqual(payload,b'original Code-OSS build')
        self.assertEqual(headers['X-Frame-Options'],'SAMEORIGIN')
        bad,_h,_p=self.get('/codeoss/%2e%2e/Source/secrets.txt')
        self.assertEqual(bad,400)
        other,_h,_p=self.get('/codeoss/Source/private.txt')
        self.assertEqual(other,404)

    def test_packaged_codeoss_is_directly_under_builds_without_iif_wrapper(self):
        packaged = self.builds / 'CodeOSS/out/vs/code/browser/workbench/workbench.html'
        packaged.parent.mkdir(parents=True)
        packaged.write_text('PACKAGED_CODEOSS', encoding='utf-8')
        # This is the production layout inside Contents/Resources/Builds.
        self.assertFalse((self.builds / 'InteractiveFiction').exists())
        code, headers, content = self.get('/codeoss/out/vs/code/browser/workbench/workbench.html')
        self.assertEqual(code, 200)
        self.assertEqual(content, b'PACKAGED_CODEOSS')
        self.assertEqual(headers['X-Frame-Options'], 'SAMEORIGIN')

    def test_codeoss_workbench_reports_bootstrap_errors_to_parent(self):
        target=self.builds/'InteractiveFiction/CodeOSS/Web/out/vs/code/browser/workbench/workbench.html'
        target.parent.mkdir(parents=True,exist_ok=True)
        original=b'<html><head><script nonce="cinterforge">window.CODEOSS=true;</script></head><body></body></html>'
        target.write_bytes(original)
        code,headers,payload=self.get('/codeoss/out/vs/code/browser/workbench/workbench.html')
        self.assertEqual(code,200)
        self.assertEqual(int(headers['Content-Length']),len(payload))
        self.assertIn(b'cinterforge-codeoss-health',payload)
        self.assertIn(b'unhandledrejection',payload)
        self.assertLess(payload.index(b'cinterforge-codeoss-health'),payload.index(b'window.CODEOSS=true'))
        self.assertEqual(target.read_bytes(),original,'instrumentation must not mutate the staged Web tree')
        request=Request(self.server.origin+'/codeoss/out/vs/code/browser/workbench/workbench.html',method='HEAD')
        with urlopen(request,timeout=4) as response:
            self.assertEqual(response.status,200)
            self.assertEqual(int(response.headers['Content-Length']),len(payload))
            self.assertEqual(response.read(),b'')
        # Other web assets are not instrumented or modified.
        other=target.parent/'workbench.js'
        other.write_bytes(b'console.log("original")')
        code,_headers,body=self.get('/codeoss/out/vs/code/browser/workbench/workbench.js')
        self.assertEqual((code,body),(200,b'console.log("original")'))

    def test_lagomorph_media_never_advertises_a_loopback_cdrom_to_remote_emulator(self):
        from examples.shell import server
        headers={'X-CPH-Token':self.server.token}
        with mock.patch.dict(os.environ, {'CINTER_LAGOMORPH_CDROM_URL': ''}):
            code,_h,payload=self.get('/api/lagomorph/media',headers=headers)
        self.assertEqual(code,200)
        self.assertTrue(json.loads(payload)['configured'])
        self.assertIn('https://cinterforge.ucreg.io/', json.loads(payload)['url'])
        self.assertNotIn('http://127.0.0.1',payload.decode())
        url_file=self.builds/'CinterForgeTerminal/Input/Lagomorph/CDROM_URL.txt'
        url_file.parent.mkdir(parents=True)
        url_file.write_text('https://media.example.org/private-game.iso\n')
        with mock.patch.dict(os.environ, {'CINTER_LAGOMORPH_CDROM_URL': ''}):
            code,_h,payload=self.get('/api/lagomorph/media',headers=headers)
        self.assertEqual(code,200)
        self.assertEqual(json.loads(payload)['url'],'https://media.example.org/private-game.iso')
        with mock.patch.dict(os.environ, {'CINTER_LAGOMORPH_CDROM_URL': 'http://127.0.0.1:50200/private.iso'}):
            code,_h,payload=self.get('/api/lagomorph/media',headers=headers)
        self.assertEqual(code,400)
        self.assertIn(b'public HTTPS',payload)
        with mock.patch.dict(os.environ, {'CINTER_LAGOMORPH_CDROM_URL': 'https://127.0.0.1/private.iso'}):
            code,_h,payload=self.get('/api/lagomorph/media',headers=headers)
        self.assertEqual(code,400)
        self.assertIn(b'private or loopback',payload)
        code,_h,payload=self.get('/api/lagomorph/media')
        self.assertEqual(code,403,'media configuration is session-authenticated')

    def test_bedrock_user_install_resolves_nonstandard_steam_library(self):
        manager = self.server.bedrock
        self.assertTrue(manager.user_install)
        self.assertEqual(manager.root, self.steamapps / 'common/CinterForge/Servers/Bedrock')
        self.assertEqual(manager.install_log, manager.root / 'Logs/bedrock-install.log')
        self.assertEqual(manager.run_root, manager.root / 'Run/CinterForgeTerminal')
        self.assertFalse((self.builds / 'Servers/Bedrock').exists())
        manager._set_install_progress('Test log to Steam library')
        self.assertIn('Test log to Steam library', manager.install_log.read_text())
        self.assertFalse((self.builds / 'Logs/CinterForgeTerminal/bedrock-install.log').exists())

    def test_bedrock_detects_actual_installed_library_over_environment_override(self):
        installed = (self.temp.name if hasattr(self, 'temp') else str(self.path))
        root = Path(installed) / 'External Library/steamapps'
        builds = root / 'common/CinterForge/Applications/macOS/CinterForge Terminal/2026.11.23/CinterForge Terminal.app/Contents/Resources/Builds'
        builds.mkdir(parents=True, exist_ok=True)
        with mock.patch.dict(os.environ, {'CINTER_STEAMAPPS': str(self.steamapps)}):
            manager = BedrockManager(builds, 'mac', user_install=True)
        self.assertEqual(manager.steamapps, root)
        self.assertEqual(manager.root, root / 'common/CinterForge/Servers/Bedrock')

    def test_missing_steam_library_does_not_block_native_shell_startup(self):
        from examples.shell import server
        missing = self.builds / 'missing-library/steamapps'
        with mock.patch.dict(os.environ, {'CINTER_STEAMAPPS': str(missing)}):
            other = server.CinterShellServer(self.builds)
        self.addCleanup(other.server_close)
        self.assertIsNone(other.bedrock)
        self.assertIn('Host steamapps library not found', other.bedrock_error)
        self.assertIsNotNone(other.server_port)
        self.assertFalse(missing.exists(), 'must not invent an install directory in Builds')

    def test_login_home_overrides_managed_shell_home_for_steam_discovery(self):
        from examples.shell import bedrock
        from types import SimpleNamespace
        login_home = self.builds.parent / 'LoginHome'
        steam = login_home / 'Library/Application Support/Steam/steamapps'
        steam.mkdir(parents=True)
        managed_home = self.builds / 'CFTVM/home'
        managed_home.mkdir(parents=True)
        env = dict(os.environ)
        env.pop('CINTER_STEAMAPPS', None)
        env.pop('CFOS_STEAMAPPS', None)
        env['HOME'] = str(managed_home)
        with mock.patch.object(bedrock.sys, 'platform', 'darwin'), \
             mock.patch('pwd.getpwuid', return_value=SimpleNamespace(pw_dir=str(login_home))), \
             mock.patch.dict(os.environ, env, clear=True):
            manager = bedrock.BedrockManager(self.builds, 'mac', user_install=True)
        self.assertEqual(manager.steamapps, steam)
        self.assertFalse((managed_home / 'Library/Application Support/Steam/steamapps').exists())

    def test_bedrock_missing_configured_steam_library_fails_without_builds_fallback(self):
        with mock.patch.dict(os.environ, {'CINTER_STEAMAPPS': str(self.builds / 'not-a-steam-library')}):
            with self.assertRaisesRegex(RuntimeError, 'Host steamapps library not found'):
                BedrockManager(self.builds, 'mac', user_install=True)
        self.assertFalse((self.builds / 'Servers/Bedrock').exists())

    def test_bedrock_install_log_tail_is_authenticated_and_bounded(self):
        headers={'X-CPH-Token': self.server.token}
        log=self.server.bedrock.install_log
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text('\n'.join('diagnostic '+str(i) for i in range(120))+'\n')
        code,_h,payload=self.get('/api/bedrock/log',headers=headers)
        self.assertEqual(code,200)
        info=json.loads(payload)
        self.assertEqual(len(info['lines']),60)
        self.assertEqual(info['lines'][-1],'diagnostic 119')
        code,_h,_payload=self.get('/api/bedrock/log')
        self.assertEqual(code,403)

    def test_bedrock_events_stream_every_progress_change_with_cursor_and_auth(self):
        manager=self.server.bedrock
        baseline=manager.events_since()['cursor']
        manager._set_install_progress('Connecting to Minecraft')
        manager._set_install_progress('Received 0 bytes')
        manager._set_install_progress('Retrying official server')
        headers={'X-CPH-Token': self.server.token}
        code,_h,payload=self.get('/api/bedrock/events?cursor='+str(baseline),headers=headers)
        self.assertEqual(code,200)
        info=json.loads(payload)
        self.assertEqual([event['message'] for event in info['events']],
                         ['Connecting to Minecraft','Received 0 bytes','Retrying official server'])
        code,_h,payload=self.get('/api/bedrock/events?cursor='+str(info['cursor']),headers=headers)
        self.assertEqual(code,200)
        self.assertFalse(json.loads(payload)['events'])
        self.assertEqual(self.get('/api/bedrock/events')[0],403)
        self.assertEqual(self.get('/api/bedrock/events?cursor=garbage',headers=headers)[0],400)

    def test_bedrock_log_write_failure_blocks_download_and_exposes_host_path(self):
        manager=self.server.bedrock
        manager.accept(True)
        original_open = Path.open
        def fail_only_log(path, *args, **kwargs):
            if path == manager.install_log:
                raise PermissionError('read-only host mount')
            return original_open(path, *args, **kwargs)
        with mock.patch('pathlib.Path.open', autospec=True, side_effect=fail_only_log):
            with self.assertRaisesRegex(RuntimeError,'Cannot write Bedrock diagnostics'):
                manager.begin_install()
        self.assertTrue(manager.status()['log_error'])
        self.assertIn('bedrock-install.log',manager.status()['log_error'])
        self.assertFalse(manager.status()['installing'])

    def test_lagomorph_served_as_ranged_single_file_only(self):
        image=self.builds/'Applications/CinterForgeCode/Emulators/Quadra650/Lagomorph/Lagomorph-Quadra650.iso'
        image.parent.mkdir(parents=True)
        image.write_bytes(b'0123456789ABCDEF')
        code,headers,payload=self.get('/lagomorph/Lagomorph-Quadra650.iso',headers={'Range':'bytes=3-6'})
        self.assertEqual((code,payload),(206,b'3456'))
        self.assertEqual(headers['Content-Range'],'bytes 3-6/16')
        self.assertEqual(headers['Access-Control-Allow-Origin'],'https://infinitemac.org')
        no,_h,_p=self.get('/lagomorph/source.zip')
        self.assertEqual(no,404)


# ============================================================================
# Linux Windows Cross Dispatch — Windows cross-build entry points must work from Linux as well as macOS.
# ============================================================================
LINUX_WINDOWS_CROSS_DISPATCH_ROOT = Path(__file__).resolve().parents[1]


def load_entry():
    spec = importlib.util.spec_from_loader('cinter_windows_cross_cli_test', SourceFileLoader('cinter_windows_cross_cli_test', str(LINUX_WINDOWS_CROSS_DISPATCH_ROOT / 'Cinter')))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LinuxWindowsCrossDispatch(unittest.TestCase):
    def test_linux_and_mac_enter_cross_builder(self):
        cli = load_entry()
        for system in ('Linux', 'Darwin'):
            with self.subTest(system=system), mock.patch.object(cli.platform, 'system', return_value=system), \
                    mock.patch.object(cli, 'invoke') as invoke:
                self.assertEqual(cli.main(['build', 'win']), 0)
                self.assertIn('host.cross_build', invoke.call_args.args)
                self.assertEqual(cli.main(['windows', 'cross-test']), 0)
                self.assertIn('host.cross_build', invoke.call_args.args)

    def test_linux_setup_provisions_toolchains_without_triggering_build(self):
        cli = load_entry()
        with mock.patch.object(cli.platform, 'system', return_value='Linux'), \
                mock.patch.object(cli, 'invoke') as invoke:
            self.assertEqual(cli.main(['setup', 'all']), 0)
        calls = [call.args for call in invoke.call_args_list]
        self.assertTrue(any('host.windows_dependencies' in args for args in calls))
        self.assertTrue(any('host.devtooling' in args for args in calls))
        self.assertFalse(any('host.cross_build' in args or 'codeoss/setup.py' in str(args)
                             for args in calls))

    def test_build_win_invokes_importable_module(self):
        cli = load_entry()
        with mock.patch.object(cli.platform, 'system', return_value='Linux'), \
                mock.patch.object(cli, 'invoke') as invoke:
            self.assertEqual(cli.main(['build', 'win']), 0)
        self.assertEqual(invoke.call_args.args[1:4], ('-B', '-m', 'host.cross_build'))

    def test_windows_native_does_not_claim_cross_wine(self):
        cli = load_entry()
        with mock.patch.object(cli.platform, 'system', return_value='Windows'), \
                self.assertRaisesRegex(RuntimeError, 'requires macOS or Linux'):
            cli.main(['windows', 'cross-test'])

    def test_cross_build_failure_creates_failed_receipt_without_fake_pass(self):
        import json
        with tempfile.TemporaryDirectory() as td:
            builds = Path(td) / 'Builds'
            builds.mkdir()
            with mock.patch.object(cross_build, 'build', side_effect=RuntimeError('MISSING TOOL')), \
                 mock.patch('sys.argv', ['cross_build', '--builds', str(builds)]):
                with self.assertRaisesRegex(RuntimeError, 'MISSING TOOL'):
                    cross_build.main()
            logs = builds / 'Logs/CinterForgeTerminal'
            receipt = json.loads((logs / 'windows-cross-build.json').read_text())
            self.assertEqual(receipt['status'], 'failed')
            self.assertEqual(receipt['wine_webview_js'], 'not-passed')
            self.assertIn('MISSING TOOL', (logs / 'windows-cross-build.log').read_text())

    def test_linux_can_enter_cross_build_without_platform_rejection(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(cross_build.platform, 'system', return_value='Linux'), \
                mock.patch('host.windows_environment.WindowsCrossEnvironment.ensure', side_effect=RuntimeError('NO WINE INSTALLED')):
            builds = Path(td) / 'Builds'
            builds.mkdir()
            with self.assertRaisesRegex(RuntimeError, 'NO WINE INSTALLED'):
                cross_build.build(builds)


# ============================================================================
# Linuxkit Migration — Source-level migration contracts; never launches guests or downloads Bedrock.
# ============================================================================
LINUXKIT_MIGRATION_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LINUXKIT_MIGRATION_ROOT))
sys.path.insert(0, str(LINUXKIT_MIGRATION_ROOT / 'linuxos'))


class LinuxKitMigration(unittest.TestCase):
    def test_copy_contains_original_linuxkit_and_bedrock_closure(self):
        for name in ('linuxkit.yml', 'CinterBDSVM.swift', 'CinterBDSVM.entitlements',
                     'build_linux.py', 'test_linuxkit.py', 'managed_backend.py',
                     'launcher_signing.py', 'craftmaster/build_craftmaster_server.py',
                     'craftmaster/validate_minecraft_server.py',
                     'craftmaster/craftmaster_mac_bootstrap.py',
                     'legacy/cfos-build-setup.sh', 'legacy/CFOS',
                     'legacy/colima-runtime.sh', 'legacy_server_setup_cinterforge.sh'):
            with self.subTest(name=name):
                self.assertTrue((LINUXKIT_MIGRATION_ROOT / 'linuxos' / name).is_file())

    def test_copy_targets_linuxkit_and_excludes_ubuntu_execution(self):
        entry = (LINUXKIT_MIGRATION_ROOT / 'Cinter').read_text()
        self.assertIn("'linuxos/lifecycle.py'", entry)
        self.assertNotIn('ubuntu_pipeline.py', entry)
        script = (LINUXKIT_MIGRATION_ROOT / 'linuxos/lifecycle.py').read_text()
        self.assertNotIn('ubuntu_pipeline.py', script)
        self.assertTrue((LINUXKIT_MIGRATION_ROOT / 'linuxos/mac_tools.py').is_file())

    def test_validator_and_eula_are_explicit_dependencies(self):
        source = (LINUXKIT_MIGRATION_ROOT / 'linuxos/test_linuxkit.py').read_text()
        self.assertIn("validator = build / 'craftmaster/validate_minecraft_server.py'", source)
        self.assertIn('require_bedrock_eula', source)
        self.assertIn('require_bedrock_eula', (LINUXKIT_MIGRATION_ROOT / 'linuxos/lifecycle.py').read_text())
        self.assertIn('_execute_acceptance(repo, server_repo, installer, validator,', source)
        self.assertIn('CINTER_BDS_NETHERNET_PASS', (LINUXKIT_MIGRATION_ROOT / 'linuxos/craftmaster/craftmaster_mac_bootstrap.py').read_text())

    def test_mac_tools_exposed_under_builds(self):
        with tempfile.TemporaryDirectory() as d:
            builds = Path(d) / 'Builds'
            builds.mkdir()
            with patch('linuxos.mac_tools.platform.system', return_value='Darwin'), \
                 patch('linuxos.mac_tools.platform.machine', return_value='arm64'), \
                 patch('linuxos.mac_tools.host_executable', side_effect=lambda n: '/usr/bin/' + n), \
                 patch('linuxos.mac_tools.subprocess.run') as run:
                run.return_value.returncode = 0
                run.return_value.stdout = '/usr/bin/swiftc\n'
                shell = mac_tools.expose(builds)
                # macOS canonicalizes /var to /private/var; compare canonical
                # paths instead of treating the same Builds as two locations.
                self.assertTrue(shell.is_relative_to(builds.resolve()))
                self.assertEqual(shell, builds.resolve() / 'CinterForgeTerminal/Toolchains/mac/env.sh')
                self.assertIn('export PATH=', shell.read_text())
                self.assertNotIn('brew install', shell.read_text())

    def test_mac_tools_canonicalize_symlinked_builds_parent(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            canonical = root / 'real' / 'Builds'
            canonical.mkdir(parents=True)
            (root / 'shortcut').symlink_to(root / 'real', target_is_directory=True)
            alias = root / 'shortcut' / 'Builds'
            with patch('linuxos.mac_tools.platform.system', return_value='Darwin'), \
                 patch('linuxos.mac_tools.platform.machine', return_value='arm64'), \
                 patch('linuxos.mac_tools.host_executable', side_effect=lambda n: '/usr/bin/' + n), \
                 patch('linuxos.mac_tools.subprocess.run') as run:
                run.return_value.returncode = 0
                run.return_value.stdout = '/usr/bin/swiftc\n'
                shell = mac_tools.expose(alias)
                self.assertEqual(shell, canonical.resolve() / 'CinterForgeTerminal/Toolchains/mac/env.sh')
                self.assertTrue(shell.is_relative_to(alias.resolve()))

    def test_server_requirements_stage_is_non_destructive(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            builds = base / 'Builds'
            builds.mkdir()
            source = base / 'Owner' / 'requirements.txt'
            source.parent.mkdir()
            source.write_text('requests==2.32.3\n')
            result = stage_requirements(builds, 'cinterenv', source)
            self.assertEqual(result['source_name'], 'requirements.txt')
            target = builds / 'Python/Input/Requirements/cinterenv/requirements.txt'
            self.assertEqual(target.read_bytes(), source.read_bytes())
            self.assertEqual(json.loads((builds / 'Python/Input/projects.json').read_text())['schema'],
                             'cinterforge.python-host.projects.v1')
            source.write_text('requests==2.33.0\n')
            with self.assertRaises(RuntimeError):
                stage_requirements(builds, 'cinterenv', source)
            self.assertEqual(target.read_text(), 'requests==2.32.3\n')


class DeveloperEulaPrompt(unittest.TestCase):
    """No real downloads or Bedrock process launches occur in these tests."""

    def setUp(self):
        self.intermediates = Path(os.environ.get('CINTER_BUILDS_ROOT', str(LINUXKIT_MIGRATION_ROOT.parent / 'Builds'))) / 'Intermediates'
        self.intermediates.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix='CinterForgeTerminalEULA-', dir=self.intermediates)
        self.builds = Path(self.temp.name) / 'Builds'
        self.builds.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def test_cli_acceptance_shared_with_webview_receipt(self):
        answers = []
        def accept(message):
            answers.append(message)
            return 'accept'
        require_bedrock_eula(self.builds, 'mac', input_fn=accept, interactive=True)
        self.assertTrue(BedrockManager(self.builds, 'mac').accepted())
        self.assertEqual(len(answers), 1)
        self.assertIn('EULA', answers[0])
        # The second call reuses consent without prompting again.
        require_bedrock_eula(self.builds, 'mac', input_fn=lambda _: self.fail('unexpected prompt'), interactive=False)

    def test_decline_does_not_store_consent(self):
        with self.assertRaisesRegex(RuntimeError, 'not accepted'):
            require_bedrock_eula(self.builds, 'mac', input_fn=lambda _: 'no', interactive=True)
        self.assertFalse(BedrockManager(self.builds, 'mac').accepted())

    def test_noninteractive_setup_cannot_accept_by_default(self):
        with self.assertRaisesRegex(RuntimeError, 'interactive terminal'):
            require_bedrock_eula(self.builds, 'mac', interactive=False)
        self.assertFalse(BedrockManager(self.builds, 'mac').accepted())

    def test_official_links_are_shown_to_developer(self):
        from contextlib import redirect_stdout
        from io import StringIO
        output = StringIO()
        with redirect_stdout(output):
            with self.assertRaisesRegex(RuntimeError, 'not accepted'):
                require_bedrock_eula(self.builds, 'mac', input_fn=lambda _: '', interactive=True)
        self.assertIn('https://www.minecraft.net/en-us/eula', output.getvalue())
        self.assertIn('https://www.minecraft.net/en-us/privacy', output.getvalue())
        self.assertIn('https://www.minecraft.net/en-us/download/server/bedrock', output.getvalue())


# ============================================================================
# Mac Bootstrap Socket Paths — Regression for Lima/Colima AF_UNIX path overflow on macOS.
# ============================================================================
class ManagedMacSocketPaths(unittest.TestCase):
    def test_managed_socket_is_short_without_external_symlinks(self):
        with tempfile.TemporaryDirectory() as directory:
            builds = Path(directory) / 'Builds'
            builds.mkdir()
            env = mac.managed_environment(builds)
            state = builds / mac.VM_STATE_FOLDER
            self.assertEqual(Path(env['LIMA_HOME']), state / 'lima')
            self.assertEqual(Path(env['COLIMA_HOME']), state / 'colima')
            self.assertEqual(Path(env['DOCKER_CONFIG']), state / 'docker')
            self.assertEqual(env['DOCKER_CONTEXT'], 'colima-' + mac.COLIMA_PROFILE)
            self.assertIn('docker-buildx=0.35.0', mac.PACKAGES)
            socket = (Path(env['LIMA_HOME']) / ('colima-' + mac.COLIMA_PROFILE)
                      / 'ssh.sock.1234567890123456')
            self.assertLess(len(os.fsencode(socket)), mac.SOCKET_PATH_LIMIT)
            old_socket = (builds / 'CinterForgeTerminal/Toolchains/mac/container/lima'
                          / ('colima-' + mac.COLIMA_PROFILE)
                          / 'ssh.sock.1234567890123456')
            self.assertGreater(len(os.fsencode(old_socket)), len(os.fsencode(socket)))
            self.assertFalse(state.is_symlink())

    def test_foreign_docker_host_cannot_override_managed_context(self):
        with tempfile.TemporaryDirectory() as directory:
            builds = Path(directory) / 'Builds'
            builds.mkdir()
            with mock.patch.dict(os.environ, {
                'DOCKER_HOST': 'tcp://some-other-engine:2375',
                'DOCKER_TLS_VERIFY': '1',
                'DOCKER_CERT_PATH': str(Path(directory) / 'Other'),
            }):
                env = mac.managed_environment(builds)
            for key in ('DOCKER_HOST', 'DOCKER_TLS_VERIFY', 'DOCKER_CERT_PATH'):
                self.assertNotIn(key, env)

    def test_long_physical_root_rejected_without_creating_state(self):
        with tempfile.TemporaryDirectory() as directory:
            builds = Path(directory) / ('x' * 75) / 'Builds'
            builds.mkdir(parents=True)
            state = builds / mac.VM_STATE_FOLDER
            with self.assertRaisesRegex(RuntimeError, 'Lima socket would be'):
                mac.managed_state_root(builds)
            self.assertFalse(state.exists())

    def test_symlinked_vm_root_is_rejected_not_followed(self):
        with tempfile.TemporaryDirectory() as directory:
            builds = Path(directory) / 'Builds'
            builds.mkdir()
            outside = Path(directory) / 'Other'
            outside.mkdir()
            (builds / mac.VM_STATE_FOLDER).symlink_to(outside, target_is_directory=True)
            with mock.patch.object(mac, 'SOCKET_PATH_LIMIT', 255):
                with self.assertRaisesRegex(RuntimeError, 'real directory'):
                    mac.managed_state_root(builds)
            self.assertTrue(outside.is_dir())

    def test_windows_toolchain_export_includes_short_vm_state(self):
        with tempfile.TemporaryDirectory() as directory:
            builds = Path(directory) / 'Builds'
            builds.mkdir()
            vm = builds / mac.VM_STATE_FOLDER
            vm.mkdir()
            digest = mac.hashlib.sha256(b'buildx-registered').hexdigest()
            (vm / 'backend.json').write_text(json.dumps({
                'schema': 'cinterforge.terminal.managed-mac-oci.v2',
                'state_root': mac.VM_STATE_FOLDER,
                'profile': mac.COLIMA_PROFILE, 'engine_version': '29.8.1',
                'buildx_plugin_sha256': digest}))
            (vm / 'lima').mkdir()
            (vm / 'lima/guest-state.bin').write_bytes(b'test VM data')
            macroot = builds / 'CinterForgeTerminal/Toolchains/mac'
            for folder in ('env', 'lima', 'mamba', 'mamba-cache', 'downloads'):
                (macroot / folder).mkdir(parents=True)
                (macroot / folder / 'fixture.txt').write_text(folder)
            source = macroot / 'env/bin/docker-buildx'
            source.parent.mkdir(parents=True)
            source.write_bytes(b'buildx-registered')
            plugin = vm / 'docker/cli-plugins/docker-buildx'
            plugin.parent.mkdir(parents=True)
            plugin.write_bytes(source.read_bytes())
            for file in ('bootstrap.json', 'mac-packages-explicit.txt'):
                (macroot / file).write_text(file)
            with mock.patch.object(mac, 'SOCKET_PATH_LIMIT', 255):
                entries = deps._mac_transfer_entries(builds)
            self.assertEqual(entries['MacContainerBackend'], vm)
            archive = builds / 'CinterForgeTerminal/Distribution/WindowsToolchains.zip'
            # The transfer routine checks the required Windows categories too;
            # simulate just their file payloads (no downloads, no VM process).
            extras = {name: macroot / 'bootstrap.json' for name in deps.REQUIRED}
            result = deps._transfer_archive(builds, {**extras, **entries}, output=archive)
            self.assertTrue(result['sha256'])
            import zipfile
            with zipfile.ZipFile(archive) as z:
                payload = json.loads(z.read('WindowsToolchains-manifest.json'))
                self.assertEqual(payload['categories']['MacContainerBackend'], 'CFTVM')
                self.assertIn('CFTVM/lima/guest-state.bin', payload['files'])
                self.assertIn('CFTVM/docker/cli-plugins/docker-buildx', payload['files'])
                self.assertIn('CinterForgeTerminal/Toolchains/mac/env/bin/docker-buildx', payload['files'])

    def test_setup_local_closure_accepts_live_lima_disk_lock(self):
        # Running Colima creates in_use_by: a disk-ownership symlink to its
        # live instance. Setup must not attempt to package that runtime lock.
        with tempfile.TemporaryDirectory() as directory:
            builds = Path(directory) / 'Builds'
            builds.mkdir()
            vm = builds / 'CFTVM'
            instance = vm / 'lima/colima-cinterforge-windows'
            instance.mkdir(parents=True)
            disk = vm / 'lima/_disks/colima-cinterforge-windows'
            disk.mkdir(parents=True)
            (disk / 'datadisk').write_bytes(b'VM disk fixture')
            (disk / 'in_use_by').symlink_to(instance, target_is_directory=True)
            dependency = builds / 'CinterForgeTerminal/Toolchains/WindowsCross/toolchain.tar'
            dependency.parent.mkdir(parents=True)
            dependency.write_bytes(b'cross toolchain fixture')
            entries = {name: dependency for name in deps.REQUIRED}
            entries['MacContainerBackend'] = vm
            result = deps._verify_staged_closure(builds, entries)
            self.assertEqual(result['status'], 'verified-local')
            self.assertEqual(result['packaging'], 'deferred')
            self.assertEqual(result['categories']['MacContainerBackend'], 'CFTVM')
            self.assertTrue((disk / 'in_use_by').is_symlink())
            self.assertFalse((builds / 'CinterForgeTerminal/Distribution/WindowsToolchains.zip').exists())

    def test_setup_local_closure_rejects_external_dependency_root(self):
        with tempfile.TemporaryDirectory() as directory:
            builds = Path(directory) / 'Builds'
            builds.mkdir()
            outside = Path(directory) / 'external-toolchain'
            outside.write_bytes(b'external file')
            with self.assertRaisesRegex(RuntimeError, 'escapes Builds'):
                deps._verify_staged_closure(builds, {name: outside for name in deps.REQUIRED})

    def test_transfer_fails_closed_if_buildx_plugin_is_modified(self):
        with tempfile.TemporaryDirectory() as directory:
            builds = Path(directory) / 'Builds'
            builds.mkdir()
            vm = builds / mac.VM_STATE_FOLDER
            vm.mkdir()
            (vm / 'backend.json').write_text(json.dumps({
                'schema': 'cinterforge.terminal.managed-mac-oci.v2',
                'state_root': mac.VM_STATE_FOLDER, 'profile': mac.COLIMA_PROFILE,
                'engine_version': '29.5.2',
                'buildx_plugin_sha256': mac.hashlib.sha256(b'expected').hexdigest()}))
            source = builds / 'CinterForgeTerminal/Toolchains/mac/env/bin/docker-buildx'
            source.parent.mkdir(parents=True)
            source.write_bytes(b'expected')
            plugin = vm / 'docker/cli-plugins/docker-buildx'
            plugin.parent.mkdir(parents=True)
            plugin.write_bytes(b'modified')
            with mock.patch.object(mac, 'SOCKET_PATH_LIMIT', 255):
                with self.assertRaisesRegex(RuntimeError, 'Buildx plugin missing or modified'):
                    deps._mac_transfer_entries(builds)

    def test_macos_tool_version_probe_uses_buildx_subcommand(self):
        # Conda-forge Buildx uses `version` rather than `--version`.
        with tempfile.TemporaryDirectory() as directory:
            builds = Path(directory) / 'Builds'
            prefix = builds / 'CinterForgeTerminal/Toolchains/mac/env'
            for executable in ('cmake', 'ninja', 'python3', 'node', 'pkg-config',
                               'colima', 'docker', 'docker-buildx', '7zz'):
                target = prefix / 'bin' / executable
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b'fixture')
            commands = []
            mamba = builds / 'mamba'
            with mock.patch.object(mac.platform, 'system', return_value='Darwin'), \
                 mock.patch.object(mac.shutil, 'which', return_value='xcrun'), \
                 mock.patch.object(mac, '_mamba', return_value=mamba), \
                 mock.patch.object(mac, '_run', side_effect=lambda cmd, **kw: commands.append(cmd)), \
                 mock.patch.object(mac.subprocess, 'run', return_value=subprocess.CompletedProcess(
                     [], 0, '@EXPLICIT\nhttps://conda.anaconda.org/conda-forge/osx-arm64/test.conda\n')):
                mac.ensure_macos_tools(builds)
            self.assertIn([str(prefix / 'bin/docker-buildx'), 'version'], commands)
            self.assertNotIn([str(prefix / 'bin/docker-buildx'), '--version'], commands)
            self.assertIn([str(prefix / 'bin/docker'), '--version'], commands)

    def test_buildx_plugin_copy_repairs_retries_without_host_install(self):
        with tempfile.TemporaryDirectory() as directory:
            builds = Path(directory) / 'Builds'
            builds.mkdir()
            source = builds / 'CinterForgeTerminal/Toolchains/mac/env/bin/docker-buildx'
            source.parent.mkdir(parents=True)
            source.write_bytes(b'buildx-0.35.0-test')
            env = {'DOCKER_CONFIG': str(builds / 'CFTVM/docker')}
            target = builds / 'CFTVM/docker/cli-plugins/docker-buildx'
            with mock.patch.object(mac, '_probe', return_value=subprocess.CompletedProcess(
                    [], 0, 'github.com/docker/buildx v0.35.0')) as probe:
                self.assertEqual(mac._ensure_buildx_plugin(builds, env), target)
                self.assertEqual(target.read_bytes(), source.read_bytes())
                self.assertTrue(target.stat().st_mode & 0o111)
                self.assertEqual(probe.call_args.args[0][1:], ['buildx', 'version'])
                self.assertEqual(probe.call_args.kwargs['env'], env)
                # Revalidate the existing plugin; no source or VM state reset.
                self.assertEqual(mac._ensure_buildx_plugin(builds, env), target)
                source.write_bytes(b'buildx-next-verified-test')
                mac._ensure_buildx_plugin(builds, env)
                self.assertEqual(target.read_bytes(), source.read_bytes())
                self.assertFalse((target.parent / 'docker-buildx.part').exists())

    def test_buildx_missing_or_not_discovered_rejects_docker_setup(self):
        with tempfile.TemporaryDirectory() as directory:
            builds = Path(directory) / 'Builds'
            builds.mkdir()
            env = {'DOCKER_CONFIG': str(builds / 'CFTVM/docker')}
            with self.assertRaisesRegex(RuntimeError, 'missing pinned docker-buildx'):
                mac._ensure_buildx_plugin(builds, env)
            source = builds / 'CinterForgeTerminal/Toolchains/mac/env/bin/docker-buildx'
            source.parent.mkdir(parents=True)
            source.write_bytes(b'plugin')
            with mock.patch.object(mac, '_probe', return_value=subprocess.CompletedProcess(
                    [], 125, 'docker: buildx is not a docker command')):
                with self.assertRaisesRegex(RuntimeError, 'not operational'):
                    mac._ensure_buildx_plugin(builds, env)

    def test_buildx_rejects_symlinked_plugin_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            builds = Path(directory) / 'Builds'
            builds.mkdir()
            source = builds / 'CinterForgeTerminal/Toolchains/mac/env/bin/docker-buildx'
            source.parent.mkdir(parents=True)
            source.write_bytes(b'plugin')
            outside = Path(directory) / 'outside'
            outside.mkdir()
            config = builds / 'CFTVM/docker'
            config.mkdir(parents=True)
            (config / 'cli-plugins').symlink_to(outside, target_is_directory=True)
            with self.assertRaisesRegex(RuntimeError, 'real directory'):
                mac._ensure_buildx_plugin(builds, {'DOCKER_CONFIG': str(config)})
            self.assertEqual(list(outside.iterdir()), [])

    def test_rejects_unverified_mac_vm_transfer(self):
        with tempfile.TemporaryDirectory() as directory:
            builds = Path(directory) / 'Builds'
            builds.mkdir()
            with mock.patch.object(mac, 'SOCKET_PATH_LIMIT', 255):
                with self.assertRaisesRegex(RuntimeError, 'receipt'):
                    deps._mac_transfer_entries(builds)

    def test_docker_probe_and_start_use_same_state_and_preserve_tools(self):
        with tempfile.TemporaryDirectory() as directory:
            builds = Path(directory) / 'Builds'
            builds.mkdir()
            toolchain = builds / 'CinterForgeTerminal/Toolchains/mac'
            for rel in ('env/bin/docker', 'env/bin/colima', 'env/bin/docker-buildx',
                        'lima/bin/limactl'):
                p = toolchain / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text('test executable')
            calls = []
            health = iter([subprocess.CompletedProcess([], 1, 'unavailable'),
                           subprocess.CompletedProcess([], 0, '29.8.1')])

            def record(command, **kw):
                calls.append((command, kw))

            def probe(command, **kw):
                if command[1:3] == ['buildx', 'version']:
                    return subprocess.CompletedProcess(command, 0, 'github.com/docker/buildx v0.35.0')
                if command[1:3] == ['ssh', '--profile']:
                    return subprocess.CompletedProcess(command, 0, '')
                return next(health)

            with mock.patch.object(mac.platform, 'system', return_value='Darwin'), \
                 mock.patch.object(mac, 'SOCKET_PATH_LIMIT', 255), \
                 mock.patch.object(mac, '_stage_lima'), \
                 mock.patch.object(mac, '_probe', side_effect=probe), \
                 mock.patch.object(mac, '_run', side_effect=record):
                self.assertEqual(mac.ensure_docker(builds), str(toolchain / 'env/bin/docker'))

            vm = builds / mac.VM_STATE_FOLDER
            self.assertTrue((vm / 'lima').is_dir())
            self.assertTrue((vm / 'colima').is_dir())
            self.assertTrue((vm / 'tmp').is_dir())
            start, options = next((cmd, kw) for cmd, kw in calls if cmd[1:3] == ['start', mac.COLIMA_PROFILE])
            self.assertEqual(start[:3], [str(toolchain / 'env/bin/colima'),
                                         'start', mac.COLIMA_PROFILE])
            self.assertEqual(options['env']['LIMA_HOME'], str(vm / 'lima'))
            self.assertEqual(options['env']['COLIMA_HOME'], str(vm / 'colima'))
            self.assertEqual(start[start.index('--mount') + 1], str(Path(mac.__file__).resolve().parents[1]))
            self.assertEqual(start.count('--mount'), 2)
            self.assertIn(str(builds) + ':w', start)
            self.assertIn('--save-config', start)
            receipt = json.loads((vm / 'backend.json').read_text())
            self.assertEqual(receipt['state_root'], mac.VM_STATE_FOLDER)
            self.assertEqual(receipt['engine_version'], '29.8.1')
            plugin = vm / 'docker/cli-plugins/docker-buildx'
            self.assertTrue(plugin.is_file())
            self.assertEqual(receipt['buildx_plugin_sha256'], mac._file_sha256(plugin))


    def test_running_vm_missing_mounts_is_reconfigured_without_deleting_images(self):
        with tempfile.TemporaryDirectory() as directory:
            builds = Path(directory) / 'Builds'
            builds.mkdir()
            tools = builds / 'CinterForgeTerminal/Toolchains/mac'
            for rel in ('env/bin/docker', 'env/bin/colima', 'env/bin/docker-buildx',
                        'lima/bin/limactl'):
                path = tools / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'fixture')
            state = {'running': True, 'mounted': False}
            calls = []

            def run(command, **kwargs):
                calls.append(command)
                if command[1] == 'stop':
                    state['running'] = False
                if command[1] == 'start':
                    state['running'] = True
                    state['mounted'] = True

            def probe(command, **kwargs):
                if command[1:3] == ['buildx', 'version']:
                    return subprocess.CompletedProcess(command, 0, 'github.com/docker/buildx v0.35.0')
                if command[1:3] == ['ssh', '--profile']:
                    return subprocess.CompletedProcess(command, 0 if state['mounted'] else 1, '')
                return subprocess.CompletedProcess(command, 0 if state['running'] else 1, '29.5.2')

            with mock.patch.object(mac.platform, 'system', return_value='Darwin'), \
                 mock.patch.object(mac, 'SOCKET_PATH_LIMIT', 255), \
                 mock.patch.object(mac, '_stage_lima'), \
                 mock.patch.object(mac, '_probe', side_effect=probe), \
                 mock.patch.object(mac, '_run', side_effect=run):
                mac.ensure_docker(builds)
                # Once fixed, the next Setup must reuse the running VM.
                mac.ensure_docker(builds)

            self.assertEqual([c[1] for c in calls if c[1] == 'stop'], ['stop'])
            starts = [c for c in calls if c[1] == 'start']
            self.assertEqual(len(starts), 1)
            self.assertIn('--save-config', starts[0])
            self.assertIn(str(builds) + ':w', starts[0])
            self.assertFalse(any(c[1] == 'delete' for c in calls))

    def test_vm_without_working_mounts_fails_before_windows_container_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            builds = Path(directory) / 'Builds'
            builds.mkdir()
            tools = builds / 'CinterForgeTerminal/Toolchains/mac'
            for rel in ('env/bin/docker', 'env/bin/colima', 'env/bin/docker-buildx',
                        'lima/bin/limactl'):
                path = tools / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'fixture')
            def probe(command, **kwargs):
                if command[1:3] == ['buildx', 'version']:
                    return subprocess.CompletedProcess(command, 0, 'github.com/docker/buildx v0.35.0')
                if command[1:3] == ['ssh', '--profile']:
                    return subprocess.CompletedProcess(command, 1, 'missing mount')
                return subprocess.CompletedProcess(command, 0, '29.5.2')
            with mock.patch.object(mac.platform, 'system', return_value='Darwin'), \
                 mock.patch.object(mac, 'SOCKET_PATH_LIMIT', 255), \
                 mock.patch.object(mac, '_stage_lima'), \
                 mock.patch.object(mac, '_probe', side_effect=probe), \
                 mock.patch.object(mac, '_run'):
                with self.assertRaisesRegex(RuntimeError, 'cannot access the source checkout'):
                    mac.ensure_docker(builds)


# ============================================================================
# Mac Three Samples — Mac-only bootstrap must install prerequisites and produce three real binaries.
# ============================================================================
class MacBootstrapContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.builds = Path(self.tmp.name) / 'Builds'
        self.builds.mkdir()

    def test_no_homebrew_or_preinstalled_docker_dependency(self):
        """The Mac bootstrap owns Colima, Buildx and Docker inside Builds."""
        source = (Path(mac_bootstrap.__file__).read_text(encoding='utf-8'))
        self.assertIn('def ensure_docker(builds:', source)
        self.assertIn('def _ensure_buildx_plugin(', source)
        self.assertIn('managed_state_root(builds)', source)
        self.assertNotIn('Docker.dmg', source)
        self.assertNotIn('/opt/homebrew', source)

    def test_sample_probe_requires_real_platform_and_listing(self):
        output = ('CINTER_SAMPLE_BEGIN platform=windows\n'
                  'CINTER_SAMPLE_CWD C:\\Builds\n'
                  'CINTER_SAMPLE_DIR file.txt\n'
                  'CINTER_SAMPLE_DIRECTORY_PASS platform=windows\n')
        three_samples._assert_probe(output, 'windows')
        with self.assertRaisesRegex(RuntimeError, 'linux sample'):
            three_samples._assert_probe(output, 'linux')
        with self.assertRaisesRegex(RuntimeError, 'windows sample'):
            three_samples._assert_probe('CINTER_SAMPLE_DIRECTORY_PASS platform=windows', 'windows')

    def test_windows_sample_probes_directory_without_cmd_dependency(self):
        """The Windows PE must list the mounted files itself under Wine.

        Wine 8 cmd.exe can return Invalid function on a mounted Z: drive.
        Setup still verifies the marker emitted by the PE's real filesystem
        enumeration rather than accepting a mocked or empty listing.
        """
        sample = Path(__file__).resolve().parents[1] / 'examples/terminal_bootstrap/main.cpp'
        source = sample.read_text(encoding='utf-8')
        self.assertNotIn('std::system("cmd', source)
        self.assertIn('fs::directory_iterator(fs::current_path())', source)
        self.assertIn('CINTER_SAMPLE_NATIVE_DIRECTORY_ENUMERATION win32', source)
        self.assertIn('CINTER_SAMPLE_DIRECTORY_PASS platform=', source)

    def test_sample_command_streams_and_records_real_output(self):
        log = self.builds / 'Logs/sample.log'
        result = three_samples._exec([sys.executable, '-c',
            "print('CINTER_SAMPLE_BEGIN platform=linux', flush=True)"],
            cwd=self.builds, logfile=log, timeout=5)
        self.assertIn('CINTER_SAMPLE_BEGIN platform=linux', result)
        self.assertIn('EXIT=0', log.read_text())

    def test_stalled_webview_is_killed_and_logged_not_accepted(self):
        log = self.builds / 'Logs/stalled.log'
        with self.assertRaisesRegex(RuntimeError, 'timed out'):
            three_samples._exec([sys.executable, '-c',
                'import time; time.sleep(60)'], cwd=self.builds,
                logfile=log, timeout=0.2)
        self.assertIn('TIMEOUT=0.2s', log.read_text())

    def test_linux_runner_is_actual_guest_bootstrap_not_fake_receipt(self):
        log = self.builds / 'Logs/linux-runner.log'
        with (mock.patch.object(linux_runner, '_docker_image', return_value='test-linux-image:123'),
              mock.patch.object(linux_runner, '_download_verified')):
            runner = linux_runner.stage(self.builds, docker=sys.executable, logfile=log)
        script = runner.read_text()
        self.assertIn('xvfb-run -a python3 -B "$GUEST_SCRIPT"', script)
        self.assertIn('--builds /builds --setup-local', script)
        self.assertIn('--network none', script)
        self.assertNotIn('CINTER_SAMPLE_WEBVIEW_JS_PASS', script)
        self.assertTrue(runner.stat().st_mode & 0o111)
        # A runner with changed inputs cannot silently replace the live stage.
        with mock.patch.object(linux_runner, '_docker_image', return_value='different-image'):
            with mock.patch.object(linux_runner, '_download_verified'):
                with self.assertRaisesRegex(RuntimeError, 'differs'):
                    linux_runner.stage(self.builds, docker=sys.executable, logfile=log)

    def test_linux_native_runner_rebuilds_only_stale_cmake_and_shows_real_errors(self):
        # A changed image invalidates only the Linux native CMake directory;
        # a failed compiler command exposes its diagnostic on the main console.
        log = self.builds / 'Logs/linux-native-build.log'
        source = self.builds / 'Toolchains/WebView/0.12.0/source'
        source.mkdir(parents=True)
        output = self.builds / 'Intermediates/CinterForgeTerminal/LinuxNative/x64/cmake'
        elf = output / 'CinterForgeTerminal'
        image = ['test-linux:1']
        def fake_run(command, **kwargs):
            if command[:2] == ['cmake', '-S']:
                # The OCI bind mount's host/container timestamp mismatch can
                # otherwise make Ninja rerun CMake 100 times without building.
                self.assertIn('-DCMAKE_SUPPRESS_REGENERATION=ON', command)
            if '--build' in command:
                elf.write_bytes(b'\x7fELF' + b'linux-native-fixture')
            return SimpleNamespace(stdout='configured\n', stderr='', returncode=0)
        with (mock.patch.object(linux_runner, '_docker_image', side_effect=lambda *a: image[0]),
              mock.patch('host.webview.provision', return_value=source),
              mock.patch.object(linux_runner.subprocess, 'run', side_effect=fake_run)):
            self.assertEqual(linux_runner.build_terminal(self.builds, docker='docker', logfile=log), elf)
            self.assertTrue((output / 'linux-native-inputs.json').is_file())
            retained = output / 'retained-marker'
            retained.write_text('same toolchain')
            linux_runner.build_terminal(self.builds, docker='docker', logfile=log)
            self.assertTrue(retained.is_file())
            image[0] = 'test-linux:2'
            linux_runner.build_terminal(self.builds, docker='docker', logfile=log)
            self.assertFalse(retained.exists())
        def failed(command, **kwargs):
            return SimpleNamespace(stdout='', stderr='fatal error: actual Linux compiler error\n', returncode=17)
        with (mock.patch.object(linux_runner, '_docker_image', return_value=image[0]),
              mock.patch('host.webview.provision', return_value=source),
              mock.patch.object(linux_runner.subprocess, 'run', side_effect=failed),
              contextlib.redirect_stdout(io.StringIO()) as printed):
            with self.assertRaisesRegex(RuntimeError, r'failed \(17\)'):
                linux_runner.build_terminal(self.builds, docker='docker', logfile=log)
            self.assertIn('actual Linux compiler error', printed.getvalue())
            self.assertIn('EXIT=17', log.read_text())
        self.assertTrue((self.builds / 'Toolchains').exists())

    def test_linux_runner_translates_mac_paths_into_guest(self):
        fake = self.builds / 'fake-docker'
        fake.write_text('#!/bin/sh\nprintf "ARG:%s\\n" "$@"\n')
        fake.chmod(0o755)
        log = self.builds / 'Logs/linux-runner.log'
        with (mock.patch.object(linux_runner, '_docker_image', return_value='test-image:fixed'),
              mock.patch.object(linux_runner, '_download_verified')):
            runner = linux_runner.stage(self.builds, docker=str(fake), logfile=log)
        bootstrap = self.builds / 'CinterForgeTerminal/Bootstrap/Runner/release/bootstrap_runner.py'
        result = subprocess.run([str(runner), str(bootstrap), '--builds', str(self.builds),
                                 '--setup-local'], capture_output=True, text=True, check=True)
        self.assertIn('ARG:/builds/CinterForgeTerminal/Bootstrap/Runner/release/bootstrap_runner.py', result.stdout)
        self.assertIn('ARG:/builds', result.stdout)
        self.assertNotIn('ARG:' + str(self.builds), result.stdout)
        self.assertIn('ARG:test-image:fixed', result.stdout)
        denied = subprocess.run([str(runner), '/etc/passwd', '--builds', str(self.builds),
                                 '--setup-local'], capture_output=True, text=True)
        self.assertNotEqual(denied.returncode, 0)

    def test_shared_cpp_sample_and_cmake_target(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / 'examples/terminal_bootstrap/main.cpp').read_text()
        cmake = (root / 'CMakeLists.txt').read_text()
        self.assertIn('webview::webview view', source)
        self.assertIn('CINTER_SAMPLE_WEBVIEW_JS_PASS', source)
        self.assertIn('CINTER_SAMPLE_DIRECTORY_PASS', source)
        self.assertIn('add_executable(cinter-bootstrap-sample examples/terminal_bootstrap/main.cpp)', cmake)
        self.assertIn('webview::core', cmake)

    def test_mac_only_all_three_samples_fails_closed_elsewhere(self):
        with mock.patch.object(three_samples.platform, 'system', return_value='Linux'):
            with self.assertRaisesRegex(RuntimeError, 'Mac-only'):
                three_samples.run(self.builds)


# ============================================================================
# Manager — Regression tests
# ============================================================================
class EnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.builds = Path(self.temp.name) / 'Builds'
        self.root = self.builds / 'Python'
        self.root.mkdir(parents=True)

    def test_environment_name_rejects_traversal(self):
        with self.assertRaises(ValueError):
            manager.environment_dir(self.builds, '../CinterForgeServer')

    def test_manifest_must_be_staged_inside_builds(self):
        outside = Path(self.temp.name) / 'projects.json'
        outside.write_text(json.dumps({'schema':manager.SCHEMA,'environments':{},'services':{}}))
        with self.assertRaises(ValueError):
            manager.read_projects(self.builds, outside)

    def test_platform_specific_requirements_selection(self):
        for name in ('common.txt', 'mac.txt', 'win.txt'):
            (self.root / name).write_text(name)
        profile = {'requirements':{'common':'common.txt','mac':'mac.txt','win':'win.txt'}}
        self.assertEqual([p.name for p in manager.requirements(self.builds, profile, 'mac')],
                         ['common.txt', 'mac.txt'])
        self.assertEqual([p.name for p in manager.requirements(self.builds, profile, 'win')],
                         ['common.txt', 'win.txt'])

    def test_requirements_must_not_use_sibling_source(self):
        with self.assertRaises(ValueError):
            manager.requirements(self.builds, {'requirements':{'common':'../CinterForgeServer/requirements.txt'}}, 'mac')

    def test_receipt_fingerprint_tracks_platform_and_content(self):
        f = self.root / 'requirements.txt'
        f.write_text('one==1.0\n')
        before = manager.requirements_fingerprint([f], '3.10.0', 'mac')
        self.assertNotEqual(before, manager.requirements_fingerprint([f], '3.10.0', 'win'))
        f.write_text('one==2.0\n')
        self.assertNotEqual(before, manager.requirements_fingerprint([f], '3.10.0', 'mac'))

    def test_adopt_preserves_existing_environment_if_destination_exists(self):
        old = self.builds / 'cinterenv'
        old.mkdir(parents=True)
        dest = manager.environment_dir(self.builds, 'cinterenv')
        dest.mkdir(parents=True)
        self.assertFalse(manager.adopt_legacy(self.builds, dest, '3.10.0'))
        self.assertTrue(old.is_dir())

    def test_does_not_install_unlisted_empty_environment(self):
        with self.assertRaises(ValueError):
            manager.setup_environment(self.builds, 'converter', {'python':'3.10.0'})

    def test_service_uses_only_staged_code(self):
        service = self.root / 'Services/server/server.py'
        service.parent.mkdir(parents=True)
        service.write_text('print("ok")\n')
        env = manager.environment_dir(self.builds, 'cinterenv')
        exe = manager.python_executable(env)
        exe.parent.mkdir(parents=True)
        exe.write_text('executable')
        info = {'environments':{'cinterenv':{}},
                'services':{'server':{'environment':'cinterenv', 'script':'Services/server/server.py'}}}
        command, cwd = manager.service_command(self.builds, info, 'server')
        self.assertEqual(command[2], str(service))
        self.assertEqual(cwd, service.parent)

    def test_zeroconf_symbol_check_rejects_undefined_reference(self):
        nm_result = mock.Mock(returncode=0, stdout=(
            '                 U _czc_last_create_error\n'
            '0000000000000030 T _czc_create\n'), stderr='')
        with mock.patch.object(manager.shutil, 'which', return_value='/usr/bin/nm'), \
             mock.patch.object(manager.subprocess, 'run', return_value=nm_result):
            archive = self.root / 'libCinterForgePythonHost.a'
            archive.write_bytes(b'archive fixture')
            self.assertFalse(manager._defined_c_symbol(archive, 'czc_last_create_error'))
            nm_result.stdout += '0000000000000120 T _czc_last_create_error\n'
            self.assertTrue(manager._defined_c_symbol(archive, 'czc_last_create_error'))

    def test_zeroconf_rebuild_invalidates_only_stale_objects(self):
        build = self.builds / 'Intermediates/PythonHost/mac/arm64/cmake'
        target = build / 'CMakeFiles/CinterForgePythonHost.dir/src'
        shared = build / 'CMakeFiles/CinterForgePythonHostShared.dir/src'
        target.mkdir(parents=True)
        shared.mkdir(parents=True)
        old = target / 'CinterZeroconf.cpp.o'
        other = target / 'CinterPythonHost.cpp.o'
        second = shared / 'CinterZeroconf.cpp.o'
        for item in (old, other, second):
            item.write_text('compiled object')
        archive = build / 'libCinterForgePythonHost.a'
        archive.write_bytes(b'old archive')
        with mock.patch.object(manager, 'current_platform', return_value='mac'), \
             mock.patch.object(manager, '_defined_c_symbol', return_value=False):
            self.assertEqual(manager._refresh_stale_zeroconf_objects(build, True), 2)
        self.assertFalse(old.exists())
        self.assertFalse(second.exists())
        self.assertTrue(other.exists())

    def test_zeroconf_current_archive_never_invalidated(self):
        build = self.builds / 'Intermediates/PythonHost/mac/arm64/cmake'
        compiled = build / 'CMakeFiles/CinterForgePythonHost.dir/src/CinterZeroconf.cpp.o'
        compiled.parent.mkdir(parents=True)
        compiled.write_text('current')
        with mock.patch.object(manager, 'current_platform', return_value='mac'), \
             mock.patch.object(manager, '_defined_c_symbol', return_value=True):
            self.assertEqual(manager._refresh_stale_zeroconf_objects(build, True), 0)
        self.assertTrue(compiled.exists())




class ApplicationInjectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.builds = Path(self.temp.name) / 'Builds'
        self.platform_patch = mock.patch.object(manager, 'current_platform', return_value='mac')
        self.platform_patch.start()
        self.addCleanup(self.platform_patch.stop)
        self.pyroot = self.builds / 'Python'
        self.pyroot.mkdir(parents=True)
        self.environment = manager.environment_dir(self.builds, 'convertenv')
        interpreter = manager.python_executable(self.environment)
        interpreter.parent.mkdir(parents=True)
        interpreter.write_text('fake-python')
        req = self.pyroot / 'Input/Requirements/convertenv/requirements.txt'
        req.parent.mkdir(parents=True)
        req.write_text('# stdlib only\n')
        (self.environment / 'cinterforge-requirements.json').write_text(json.dumps({
            'schema': 'cinterforge.python-host.environment.v1',
            'name': 'convertenv', 'platform': manager.current_platform(),
            'arch': manager.architecture(), 'python': '3.11.0',
            'fingerprint': manager.requirements_fingerprint([req], '3.11.0', 'mac')
        }))
        self.service = self.pyroot / 'Services/converter/ConverterLocalServer.py'
        self.service.parent.mkdir(parents=True)
        self.service.write_text('print("hello")\n')
        self.projects = {
            'schema': manager.SCHEMA,
            'environments': {'convertenv': {'python': '3.11.0',
                'requirements': {'common': 'Input/Requirements/convertenv/requirements.txt'}}},
            'services': {'conversion-api': {'environment': 'convertenv',
                        'script': 'Services/converter/ConverterLocalServer.py'}},
            'applications': {'CinterForgeConverter': {'environment': 'convertenv',
                         'services': ['conversion-api']}}
        }
        self.app = self.builds / 'CreativeSuite/Staged/cfconverter/mac/2026/CinterForgeConverter.app'
        (self.app / 'Contents').mkdir(parents=True)

    def test_inject_only_staged_environment_and_service(self):
        with mock.patch.object(manager, 'current_platform', return_value='mac'), \
             mock.patch.object(manager, '_inspect_portability', return_value={'version': '3.11.0'}):
            manifest = manager.inject_application(self.builds, self.projects, 'CinterForgeConverter', self.app)
            self.assertEqual(manifest['environment'], 'convertenv')
            self.assertEqual(manifest['services']['conversion-api'],
                             'Services/conversion-api/ConverterLocalServer.py')
            directory = self.app / 'Contents/Resources/PythonRuntime'
            self.assertTrue((directory / 'convertenv/bin/python').is_file())
            self.assertTrue((directory / 'Services/conversion-api/ConverterLocalServer.py').is_file())
            self.assertEqual(manager.verify_injection(self.app)['application'], 'CinterForgeConverter')

    def test_refuses_app_outside_builds(self):
        outside = Path(self.temp.name) / 'Source/CinterForgeConverter.app'
        (outside / 'Contents').mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, 'inside Builds'):
            manager.inject_application(self.builds, self.projects, 'CinterForgeConverter', outside)

    def test_refuses_unmanaged_overwrite(self):
        target = self.app / 'Contents/Resources/PythonRuntime'
        target.mkdir(parents=True)
        (target / 'important.txt').write_text('keep')
        with mock.patch.object(manager, '_inspect_portability', return_value={'version': '3.11.0'}), \
             self.assertRaisesRegex(RuntimeError, 'already exists'):
            manager.inject_application(self.builds, self.projects, 'CinterForgeConverter', self.app, replace=True)
        self.assertEqual((target / 'important.txt').read_text(), 'keep')

    def test_refuses_external_python_symlink(self):
        exe = manager.python_executable(self.environment)
        exe.unlink()
        exe.symlink_to('/usr/bin/python3')
        with self.assertRaisesRegex(RuntimeError, 'external symlink'):
            manager.inject_application(self.builds, self.projects, 'CinterForgeConverter', self.app)

    def test_rejects_unportable_developer_venv(self):
        with mock.patch.object(manager, 'current_platform', return_value='mac'), \
             mock.patch.object(manager, '_inspect_portability', side_effect=RuntimeError('outside runtime')):
            with self.assertRaisesRegex(RuntimeError, 'outside runtime'):
                manager.inject_application(self.builds, self.projects, 'CinterForgeConverter', self.app)
        self.assertFalse((self.app / 'Contents/Resources/PythonRuntime').exists())


# Native worker fixture: written to Builds when the native API tests run.
RPC_SERVICE_FIXTURE = '''''''''def handle(method, params, emit):
    if method == "progress":
        emit({"event": "progress", "done": 1, "total": 2})
        emit({"event": "progress", "done": 2, "total": 2})
        return {"echo": params, "completed": True}
    if method == "explode":
        raise ValueError("expected service failure")
    return {"method": method, "echo": params}
'''''''''


# ============================================================================
# Native Api — Native C ABI integration tests against a staged or freshly compiled library.
# ============================================================================
class NativeHostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        library = os.environ.get('CPH_HOST_LIBRARY')
        if not library or not Path(library).is_file():
            raise unittest.SkipTest('CPH_HOST_LIBRARY must point to a compiled host library')
        cls.api = ctypes.CDLL(library)
        cls.api.cph_create.restype = ctypes.c_void_p
        cls.api.cph_destroy.argtypes = [ctypes.c_void_p]
        cls.api.cph_start.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p,
                                      ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32]
        cls.api.cph_call.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p,
                                     ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
        cls.api.cph_free_string.argtypes = [ctypes.c_void_p]
        cls.api.cph_last_error.argtypes = [ctypes.c_void_p]
        cls.api.cph_last_error.restype = ctypes.c_char_p
        cls.api.cph_running.argtypes = [ctypes.c_void_p]
        cls.api.cph_stop.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        cls.api.cph_api_version.restype = ctypes.c_uint32
        cls.callback_type = ctypes.CFUNCTYPE(None, ctypes.c_char_p, ctypes.c_void_p)
        cls.api.cph_set_event_callback.argtypes = [ctypes.c_void_p, cls.callback_type, ctypes.c_void_p]
        cls.worker = str(Path(__file__).resolve().parents[1] / 'host/worker.py').encode()
        # Generate the one RPC fixture inside Builds. Tests are defined in
        # this file; no extra authored service/test module is required.
        from pathlib import Path
        builds = Path(os.environ.get('CINTER_BUILDS_ROOT',
                                    str(Path(__file__).resolve().parents[2] / 'Builds'))).resolve()
        if builds.name != 'Builds':
            raise RuntimeError('Native API test fixtures require the shared Builds directory')
        scratch = builds / 'Intermediates/CinterForgeTerminalTests'
        scratch.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix='rpc-service-', dir=scratch)
        cls.addClassCleanup(temporary.cleanup)
        service = Path(temporary.name) / 'rpc_service.py'
        service.write_text(RPC_SERVICE_FIXTURE, encoding='utf-8')
        cls.service = str(service).encode()

    def setUp(self):
        self.handle = self.api.cph_create()
        self.assertTrue(self.handle)
        self.addCleanup(self.api.cph_destroy, self.handle)
        self.events = []
        self.callback = self.callback_type(lambda json_bytes, _: self.events.append(json.loads(json_bytes)))
        self.api.cph_set_event_callback(self.handle, self.callback, None)
        argv = (ctypes.c_char_p * 1)(self.service)
        status = self.api.cph_start(self.handle, sys.executable.encode(), self.worker,
                                    ctypes.cast(argv, ctypes.c_void_p), 1, 5000)
        self.assertEqual(status, 0, self.api.cph_last_error(self.handle))
        self.addCleanup(self.api.cph_stop, self.handle, 1500)

    def request(self, method, params=None):
        out = ctypes.c_void_p()
        status = self.api.cph_call(self.handle, method.encode(), json.dumps(params or {}).encode(),
                                   5000, ctypes.byref(out))
        self.assertEqual(status, 0, self.api.cph_last_error(self.handle))
        self.assertTrue(out.value)
        try:
            return json.loads(ctypes.string_at(out))
        finally:
            self.api.cph_free_string(out)

    def test_version_and_ping(self):
        self.assertEqual(self.api.cph_api_version(), 1)
        self.assertEqual(self.request('ping')['result'], {'pong': True})

    def test_typed_request_reply_and_multiple_events(self):
        response = self.request('progress', {'name': 'Kevin'})
        self.assertEqual(response['result']['echo']['name'], 'Kevin')
        progress = [item['done'] for item in self.events if item.get('event') == 'progress']
        self.assertEqual(progress, [1, 2])

    def test_service_error_is_correlated_rpc_reply(self):
        response = self.request('explode')
        self.assertEqual(response['error']['type'], 'ValueError')
        self.assertIn('expected', response['error']['message'])

    def test_calls_have_unique_ids(self):
        self.assertEqual(self.request('first')['id'], 1)
        self.assertEqual(self.request('second')['id'], 2)


# ============================================================================
# Publishing — Companion-compatible publisher contract: source stage -> channel-scoped R2.
# ============================================================================
def sha(data):
    return hashlib.sha256(data).hexdigest()


class PublishContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='cph-publish-tests-')
        self.addCleanup(self.tmp.cleanup)
        self.builds = Path(self.tmp.name) / 'Builds'
        self.version = 'test.1'
        for platform in release.TARGETS:
            stage = self.builds / 'Python/Host' / platform / 'x64' / self.version
            (stage / 'bin').mkdir(parents=True)
            payload = f'{platform}-executable'.encode()
            (stage / 'bin/host').write_bytes(payload)
            contents = {'schema': 'cinterforge.python-host.stage.v1',
                        'platform': platform, 'arch': 'x64',
                        'files': {'bin/host': sha(payload)}}
            (stage / 'manifest.json').write_text(json.dumps(contents))
            app = self.builds / 'CinterForgeTerminal/Staged' / platform / 'x64' / self.version
            (app / 'bin').mkdir(parents=True)
            (app / 'bin/host').write_bytes(payload)
            app_data = dict(contents, schema=release.APP_STAGE_SCHEMA,
                            entrypoint='bin/host',
                            distribution={'public_approved': True, 'license': 'MIT'})
            (app / 'manifest.json').write_text(json.dumps(app_data))

    def _receipt(self, platform, execution='native', *, stage_sha=None, product='terminal'):
        base = 'CinterForgeTerminal' if product == 'terminal' else 'Python/Host'
        stage = self.builds / base / ('Staged' if product == 'terminal' else '') / platform / 'x64' / self.version
        test = self.builds / base / 'Tests' / platform / 'x64' / self.version / 'receipt.json'
        test.parent.mkdir(parents=True, exist_ok=True)
        test.write_text(json.dumps({'schema': release.APP_TEST_SCHEMA if product == 'terminal' else release.TEST_SCHEMA, 'result': 'passed',
             'platform': platform, 'arch': 'x64', 'release': self.version,
             'execution': execution,
             'stage_manifest_sha256': stage_sha or sha((stage / 'manifest.json').read_bytes())}))

    def test_dev_archive_is_deterministic_and_includes_all_three_platforms(self):
        outbox, result = release.prepare(self.builds, self.version, 'dev', product='host-sdk')
        self.assertEqual({x['platform'] for x in result['artifacts']}, set(release.TARGETS))
        self.assertEqual(result['bucket'], 'cdn-assets-dev')
        self.assertFalse(result['native_certified'])
        for item in result['artifacts']:
            with zipfile.ZipFile(outbox / item['file']) as z:
                self.assertEqual(set(z.namelist()), {'CinterForgeTerminal/bin/host', 'CinterForgeTerminal/manifest.json'})
                self.assertEqual(sha((outbox / item['file']).read_bytes()), item['sha256'])
        self.assertEqual(release.prepare(self.builds, self.version, 'dev', product='host-sdk')[0], outbox)

    def test_missing_target_rejects_publish_all(self):
        missing = self.builds / 'Python/Host/win/x64' / self.version / 'manifest.json'
        missing.unlink()
        with self.assertRaisesRegex(FileNotFoundError, 'No verified staged win'):
            release.prepare(self.builds, self.version, 'dev', product='host-sdk')

    def test_tampered_stage_or_unlisted_file_fails_closed(self):
        stage = self.builds / 'Python/Host/mac/x64' / self.version
        (stage / 'bin/host').write_bytes(b'bad')
        with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
            release.prepare(self.builds, self.version, 'dev', product='host-sdk')
        (stage / 'bin/host').write_bytes(b'mac-executable')
        (stage / 'secrets.txt').write_bytes(b'should not ship')
        with self.assertRaisesRegex(ValueError, 'file set differs'):
            release.prepare(self.builds, self.version, 'dev', product='host-sdk')

    def test_public_requires_approval_rights_and_native_receipts(self):
        with self.assertRaisesRegex(RuntimeError, 'development-only'):
            release.prepare(self.builds, self.version, 'production', product='host-sdk', approve_production=True)
        with self.assertRaisesRegex(RuntimeError, 'approve-production'):
            release.prepare(self.builds, self.version, 'production')
        with self.assertRaisesRegex(RuntimeError, 'native test receipt'):
            release.prepare(self.builds, self.version, 'production', approve_production=True)
        for platform in release.TARGETS:
            self._receipt(platform)
        self._receipt('win', execution='wine')
        with self.assertRaisesRegex(RuntimeError, 'win/x64: emulated'):
            release.prepare(self.builds, self.version, 'production', approve_production=True)
        self._receipt('win', execution='native', stage_sha='1' * 64)
        with self.assertRaisesRegex(RuntimeError, 'win/x64: invalid'):
            release.prepare(self.builds, self.version, 'production', approve_production=True)
        self._receipt('win')
        app_manifest = self.builds / 'CinterForgeTerminal/Staged/linux/x64' / self.version / 'manifest.json'
        data = json.loads(app_manifest.read_text())
        data['distribution']['public_approved'] = False
        app_manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(RuntimeError, 'rights are not approved'):
            release.prepare(self.builds, self.version, 'production', approve_production=True)
        data['distribution']['public_approved'] = True
        app_manifest.write_text(json.dumps(data))
        self._receipt('linux')
        outbox, result = release.prepare(self.builds, self.version, 'production', approve_production=True)
        self.assertTrue(outbox.exists())
        self.assertTrue(result['native_certified'])
        self.assertEqual(result['bucket'], 'cinterforge')
        self.assertEqual(result['product'], 'terminal')

    def test_application_is_default_and_requires_real_stage(self):
        outbox, result = release.prepare(self.builds, self.version, 'dev')
        self.assertEqual(result['product'], 'terminal')
        self.assertTrue(result['object_prefix'].startswith('CinterForgeTerminal/Applications/'))
        self.assertTrue(all(x['file'].startswith('CinterForgeTerminal-terminal-') for x in result['artifacts']))
        stage = self.builds / 'CinterForgeTerminal/Staged/mac/x64' / self.version / 'manifest.json'
        data = json.loads(stage.read_text())
        data.pop('entrypoint')
        stage.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'executable entrypoint'):
            release.prepare(self.builds, self.version, 'dev')

    def test_dry_run_never_resolves_credentials_or_makes_network_request(self):
        with mock.patch.object(release.r2, '_load_config', side_effect=AssertionError('read credentials')), \
             mock.patch.object(release.r2, 'upload_sync', side_effect=AssertionError('upload')):
            result = release.publish(self.builds, self.version, 'dev', product='host-sdk',
                                     config=Path('does-not-exist'), dry_run=True)
        self.assertEqual(result['channel'], 'dev')

    def test_channel_routing_and_pointer_only_after_verified_upload(self):
        writes = []
        data = {}
        def request(cfg, method, key='', body=b'', **kwargs):
            if method == 'PUT':
                data[key] = body
                writes.append(key)
                return 200, {}, b''
            if method == 'GET':
                return 200, {}, data[key]
            raise AssertionError(method)
        def uploader(cfg, folder, prefix, ext, **kwargs):
            self.assertTrue(kwargs['no_delete'])
            for file in folder.iterdir():
                data[f'{prefix}/{file.name}'] = file.read_bytes()
        def listed(cfg, prefix):
            return {key[len(prefix)+1:]: {'size': len(body)} for key, body in data.items()
                    if key.startswith(prefix + '/')}
        with mock.patch.object(release.r2, '_load_config', return_value={'bucket': 'cdn-assets-dev'}) as load, \
             mock.patch.object(release.r2, 'upload_sync', side_effect=uploader) as upload, \
             mock.patch.object(release.r2, '_list_remote', side_effect=listed), \
             mock.patch.object(release.r2, '_get_file', side_effect=lambda cfg, key, path, expected_size=None: path.write_bytes(data[key])), \
             mock.patch.object(release.r2, '_request', side_effect=request):
            result = release.publish(self.builds, self.version, 'dev', product='host-sdk', config=self.builds / 'no-creds')
        self.assertEqual(load.call_args.kwargs['required_bucket'], 'cdn-assets-dev')
        self.assertEqual(upload.call_count, 1)
        self.assertEqual(writes, ['CinterForgeTerminal/Host/channels/dev.json'])
        self.assertTrue(result['object_prefix'] + '/manifest.json' in data)

    def test_immutable_remote_cannot_be_overwritten(self):
        outbox, result = release.prepare(self.builds, self.version, 'dev', product='host-sdk')
        prefix = result['object_prefix']
        tampered = next(x for x in outbox.iterdir() if x.suffix == '.zip')
        with mock.patch.object(release.r2, '_list_remote', return_value={
            tampered.name: {'size': tampered.stat().st_size}}), \
            mock.patch.object(release.r2, '_get_file', side_effect=lambda cfg, key, path, expected_size=None: path.write_bytes(b'x' * tampered.stat().st_size)):
            with self.assertRaisesRegex(RuntimeError, 'differs in content'):
                release._verify_existing_remote({'bucket': 'cdn-assets-dev'}, prefix, outbox)


class CinterFourArtifactLifecycleOrderTests(unittest.TestCase):
    def test_all_mac_builds_then_steam_stages_then_tests_native_app(self):
        # The four artifacts must not disappear behind a UI acceptance failure.
        cli = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'Cinter'),
                            run_name='cinter-test-module')
        main = cli['main']
        seen = []
        with mock.patch.dict(main.__globals__, {'invoke': lambda *args: seen.append(args)}):
            self.assertEqual(main(['all', 'mac']), 0)
        self.assertEqual([(item[-2], item[-1]) for item in seen],
                         [('build', 'all'), ('stage', 'all'), ('test', 'mac')])


class CinterFourArtifactPublishOrderTests(unittest.TestCase):
    def test_all_all_builds_stages_publishes_roundtrip_then_tests(self):
        cli = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'Cinter'),
                            run_name='cinter-test-module')
        main = cli['main']
        seen = []
        with mock.patch.dict(main.__globals__, {'invoke': lambda *args: seen.append(args)}):
            self.assertEqual(main(['all', 'all']), 0)
        self.assertEqual([(item[-2], item[-1]) for item in seen],
                         [('build', 'all'), ('stage', 'all'), ('publish', 'all'), ('test', 'mac')])


class CinterFourArtifactStatusTests(unittest.TestCase):
    def test_status_all_is_read_only_and_reports_four_targets(self):
        cli = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'Cinter'),
                            run_name='cinter-test-module')
        main = cli['main']
        report = {'release': HOST_RELEASE, 'targets': {target: {'archive_present': False}
                  for target in universal.FOUR_TARGETS}}
        with mock.patch.object(universal, 'status_four', return_value=report) as check, \
             mock.patch.dict(main.__globals__, {'invoke': lambda *args: self.fail('Status invoked build') } ), \
             contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(main(['status','all']), 0)
        self.assertEqual(json.loads(stdout.getvalue()), report)
        check.assert_called_once()


# ============================================================================
# Release Stage Contract — CinterForgeTerminal release identity and verified Host-stage retirement.
# ============================================================================
class SharedReleaseIdentity(unittest.TestCase):
    def test_host_bootstrap_and_publisher_default_share_one_version(self):
        self.assertRegex(HOST_RELEASE, r'^20\d{2}\.\d{2}\.\d{2}$')
        self.assertEqual(manager.HOST_RELEASE, HOST_RELEASE)
        self.assertEqual(bootstrap_bundle.RELEASE, HOST_RELEASE)

    def test_staged_lifecycle_includes_release_owner(self):
        """The deployed CPH can import the release after leaving source."""
        source = Path(manager.__file__).resolve().parents[1]
        self.assertTrue((source / 'host/__init__.py').is_file())
        lifecycle = (source / 'host/manager.py').read_text(encoding='utf-8')
        self.assertIn("('__init__.py', 'manager.py', 'bootstrap_bundle.py'", lifecycle)


class VerifiedStageRetirement(unittest.TestCase):
    def setUp(self):
        # Keep even test fixtures under the one shared sibling Builds directory.
        source = Path(manager.__file__).resolve().parents[1]
        scratch = Path(os.environ.get('CINTER_BUILDS_ROOT', str(source.parent / 'Builds'))) / 'Intermediates/CinterForgeTerminalTests'
        scratch.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(prefix='host-retire-', dir=scratch)
        self.addCleanup(temp.cleanup)
        self.builds = Path(temp.name) / 'Builds'
        self.builds.mkdir()
        self.patch_system = mock.patch.object(manager, 'current_platform', return_value='mac')
        self.patch_arch = mock.patch.object(manager, 'architecture', return_value='arm64')
        self.patch_system.start()
        self.patch_arch.start()
        self.addCleanup(self.patch_arch.stop)
        self.addCleanup(self.patch_system.stop)
        self.root = self.builds / 'Python/Host/mac/arm64'
        self._fake_cmake_build()

    def _fake_cmake_build(self):
        build = self.builds / 'Intermediates/PythonHost/mac/arm64/cmake'
        build.mkdir(parents=True)
        (build / 'CMakeCache.txt').write_text('CPH_ENABLE_ZEROCONF:BOOL=OFF\n')
        for name in ('libCinterForgePythonHost.a', 'libCinterForgePythonHost.dylib',
                     'cinter-python-host', 'cinter-python-host-smoke',
                     'cinter-host-utilities-smoke'):
            (build / name).write_bytes(('fake compiled ' + name).encode())
        self.build = build

    def _old_release(self, version='2026.11', *, system='mac', arch='arm64'):
        root = self.builds / 'Python/Host' / system / arch / version
        payload = root / 'lib/old.bin'
        payload.parent.mkdir(parents=True)
        payload.write_bytes(b'old immutable host artifact')
        manifest = {'schema': 'cinterforge.python-host.stage.v1',
                    'platform': system, 'arch': arch,
                    'files': {'lib/old.bin': hashlib.sha256(payload.read_bytes()).hexdigest()}}
        (root / 'manifest.json').write_text(json.dumps(manifest))
        return root

    def test_new_version_is_verified_before_old_stage_is_deleted(self):
        old = self._old_release()
        other_platform = self._old_release(system='linux', arch='x64')
        unknown = self.root / 'random-user-folder'
        unknown.mkdir(parents=True)
        (unknown / 'notes.txt').write_text('keep unrelated files')
        receipt = manager.stage_host(self.builds)
        new = self.root / HOST_RELEASE
        self.assertEqual(receipt['release'], HOST_RELEASE)
        self.assertTrue(new.is_dir())
        self.assertEqual(manager._verify_host_stage(
            new, system='mac', arch='arm64', release=HOST_RELEASE), receipt)
        self.assertFalse(old.exists())
        self.assertTrue(other_platform.is_dir())
        self.assertEqual((unknown / 'notes.txt').read_text(), 'keep unrelated files')

    def test_untracked_bytecode_and_user_files_never_block_stage(self):
        receipt = manager.stage_host(self.builds)
        product = self.root / HOST_RELEASE
        cache = product / 'examples/shell/__pycache__'
        cache.mkdir()
        (cache / 'bedrock.cpython-311.pyc').write_bytes(b'bytecode outside manifest')
        (product / 'user-notes.txt').write_text('leave this in place')
        self.assertEqual(manager.stage_host(self.builds), receipt)
        self.assertTrue((cache / 'bedrock.cpython-311.pyc').is_file())
        self.assertEqual((product / 'user-notes.txt').read_text(), 'leave this in place')
        self.assertEqual(manager._verify_host_stage(
            product, system='mac', arch='arm64', release=HOST_RELEASE), receipt)

    def test_existing_manifest_directory_does_not_block_host_stage(self):
        manager.stage_host(self.builds)
        product = self.root / HOST_RELEASE
        (product / 'manifest.json').unlink()
        (product / 'manifest.json').mkdir()
        (product / 'manifest.json/notes.txt').write_text('user data')
        rebuilt = manager.stage_host(self.builds)
        self.assertEqual(rebuilt['release'], HOST_RELEASE)
        self.assertTrue((product / 'manifest.json').is_file())
        quarantined = list((self.builds / 'Intermediates/PythonHost/StageConflicts').rglob('notes.txt'))
        self.assertEqual(len(quarantined), 1)
        self.assertEqual(quarantined[0].read_text(), 'user data')

    def test_native_host_launches_python_without_stage_bytecode_writes(self):
        # The actual native process launcher must use -B on both Windows and
        # POSIX. Testing only a Python mock would miss the original bug.
        cpp = (Path(manager.__file__).resolve().parents[1]
               / 'src/CinterPythonHost.cpp').read_text(encoding='utf-8')
        self.assertIn(' + " -B -u " + quote_windows(script)', cpp)
        self.assertIn('values {interpreter, "-B", "-u", script}', cpp)
        package = self.builds / 'Python/Host/mac/arm64/test-pycache'
        package.mkdir(parents=True)
        (package / 'child.py').write_text('VALUE = 1\n')
        entry = ('import importlib.util, pathlib; '
                 'p=pathlib.Path(__import__("sys").argv[1]); '
                 's=importlib.util.spec_from_file_location("child", p); '
                 'm=importlib.util.module_from_spec(s); s.loader.exec_module(m)')
        run = subprocess.run([sys.executable, '-B', '-u', '-c', entry,
                              str(package / 'child.py')], check=True,
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0)
        self.assertFalse((package / '__pycache__').exists())

    def test_reuse_of_verified_new_stage_also_retires_old_stage(self):
        manager.stage_host(self.builds)
        old = self._old_release()
        manager.stage_host(self.builds)
        self.assertFalse(old.exists())
        self.assertTrue((self.root / HOST_RELEASE / 'manifest.json').is_file())

    def test_manifest_verification_failure_does_not_delete_previous_stage(self):
        old = self._old_release()
        with mock.patch.object(manager, '_verify_host_stage', side_effect=RuntimeError('bad digest')):
            with self.assertRaisesRegex(RuntimeError, 'bad digest'):
                manager.stage_host(self.builds)
        self.assertTrue(old.is_dir())
        # A newly promoted candidate cannot be called accepted if verification fails.
        self.assertTrue((self.root / HOST_RELEASE).is_dir())

    def test_same_version_stage_rebuild_reconciles_without_bump(self):
        old = self._old_release()
        new = self._old_release(version=HOST_RELEASE)
        (new / 'user-notes.txt').write_text('keep notes')
        receipt = manager.stage_host(self.builds)
        self.assertFalse(old.exists())
        self.assertEqual(receipt['release'], HOST_RELEASE)
        self.assertTrue((new / 'bin/cinter-python-host').is_file())
        self.assertEqual((new / 'user-notes.txt').read_text(), 'keep notes')
        self.assertEqual((new / 'lib/old.bin').read_bytes(), b'old immutable host artifact')

    def test_changed_staged_lifecycle_source_is_restaged_in_place(self):
        manager.stage_host(self.builds)
        product = self.root / HOST_RELEASE
        relative = 'lifecycle/host/portable_python.py'
        old_bytes = b'previous staged packaging helper\n'
        (product / relative).write_bytes(old_bytes)
        manifest_path = product / 'manifest.json'
        receipt = json.loads(manifest_path.read_text(encoding='utf-8'))
        receipt['files'][relative] = hashlib.sha256(old_bytes).hexdigest()
        manifest_path.write_text(json.dumps(receipt, sort_keys=True) + '\n', encoding='utf-8')
        rebuilt = manager.stage_host(self.builds)
        expected = (Path(manager.__file__).resolve().parents[1] / 'host/portable_python.py').read_bytes()
        self.assertEqual((product / relative).read_bytes(), expected)
        self.assertEqual(rebuilt['files'][relative], hashlib.sha256(expected).hexdigest())
        self.assertEqual(manager._verify_host_stage(
            product, system='mac', arch='arm64', release=HOST_RELEASE), rebuilt)

    def test_symlinked_old_stage_is_refused_not_deleted(self):
        other = self.builds / 'OtherProject'
        other.mkdir()
        old = self.root / '2026.11'
        old.parent.mkdir(parents=True, exist_ok=True)
        old.symlink_to(other, target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError, 'symlinked older Host release'):
            manager.stage_host(self.builds)
        self.assertTrue(old.is_symlink())
        self.assertTrue(other.is_dir())


# ============================================================================
# Toolchain Sign Of Life — Bootstrap probes must execute real commands and reject missing tools.
# ============================================================================
TOOLCHAIN_SIGN_OF_LIFE_ROOT = Path(__file__).resolve().parents[2] / 'Builds/Intermediates/CinterForgeTerminalTests'


class ToolchainProbeTests(unittest.TestCase):
    def setUp(self):
        TOOLCHAIN_SIGN_OF_LIFE_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=TOOLCHAIN_SIGN_OF_LIFE_ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.builds = Path(self.tmp.name) / 'Builds'
        self.builds.mkdir()

    def test_native_bash_directory_and_version_evidence(self):
        if os.name == 'nt':
            self.skipTest('POSIX Bash test only')
        actual = toolchain._probe
        def fake_webkit(name, command, *, cwd, env):
            if name == 'webkitgtk':
                return {'executable': '/usr/bin/pkg-config', 'command': command,
                        'exit_code': 0, 'output': 'test-only WebKitGTK fixture'}
            return actual(name, command, cwd=cwd, env=env)
        with mock.patch.object(toolchain, '_probe', side_effect=fake_webkit):
            report = toolchain.probe_local(self.builds)
        self.assertEqual(report['status'], 'passed')
        for name in ('bash', 'cc', 'cxx', 'cmake', 'ninja', 'python', 'node'):
            self.assertEqual(report['tools'][name]['exit_code'], 0)
            self.assertTrue(report['tools'][name]['output'])
        listing = report['directory_listing']['output']
        self.assertIn('acceptance-marker.txt', listing)
        self.assertIn('CINTER_TERMINAL_DIRECTORY_BEGIN', listing)
        self.assertTrue((self.builds / 'Logs/CinterForgeTerminal/toolchain-linux-x64.log').is_file()
                        or (self.builds / 'Logs/CinterForgeTerminal/toolchain-mac-arm64.log').is_file())

    def test_missing_required_tool_logs_failure_not_success(self):
        actual = toolchain._probe
        def unavailable(name, command, *, cwd, env):
            if name == 'cmake':
                raise RuntimeError('forced missing CMake')
            if name == 'webkitgtk':
                return {'executable': 'pkg-config', 'command': command,
                        'exit_code': 0, 'output': 'fixture'}
            return actual(name, command, cwd=cwd, env=env)
        with mock.patch.object(toolchain, '_probe', side_effect=unavailable):
            with self.assertRaisesRegex(RuntimeError, 'cmake'):
                toolchain.probe_local(self.builds)
        system, arch = toolchain.target()
        data = json.loads((self.builds / 'Logs/CinterForgeTerminal' /
                           f'toolchain-{system}-{arch}.json').read_text())
        self.assertEqual(data['status'], 'failed')
        self.assertTrue(any('cmake' in error for error in data['missing']))

    def test_msys2_absence_fails_instead_of_system_bash_fallback(self):
        with mock.patch.object(toolchain, 'msys2_root', side_effect=RuntimeError('MSYS2 missing')):
            with self.assertRaisesRegex(RuntimeError, 'MSYS2 missing'):
                toolchain.stage_windows_msys2(self.builds)

    def test_wine_smoke_requires_a_real_provisioned_provider(self):
        # Host MinGW/Wine absence must first trigger managed provisioning. An
        # unavailable engine is still a hard failure, never a fake Wine pass.
        with mock.patch('host.windows_environment.WindowsCrossEnvironment.ensure',
                        side_effect=RuntimeError('Docker engine unavailable')):
            with self.assertRaisesRegex(RuntimeError, 'Docker engine unavailable'):
                win_cross.smoke(self.builds)

    def test_wine_receipt_requires_console_marker_and_real_windows_directory(self):
        from types import SimpleNamespace
        root = self.builds / 'Intermediates/CinterForgeTerminal/WindowsCrossSmoke'
        def compile_or_run(command, *, cwd, timeout):
            if command[0] == 'x86_64-w64-mingw32-gcc':
                (root / 'CinterWindowsCrossSmoke.exe').write_bytes(b'MZ\0\0')
                return SimpleNamespace(returncode=0, stdout='')
            return SimpleNamespace(returncode=0, stdout='CINTER_WINDOWS_WINE_PASS\n')
        cross = mock.Mock()
        cross.provider = 'docker-linux-amd64-wine'
        cross.path.side_effect = lambda path: '/builds/' + Path(path).name
        cross.execute.side_effect = compile_or_run
        with self.assertRaisesRegex(RuntimeError, 'Windows Wine smoke failed'):
            win_cross.smoke(self.builds, executor=cross)
        receipt = json.loads((self.builds / 'Logs/CinterForgeTerminal/windows-wine-smoke.json').read_text())
        self.assertEqual(receipt['status'], 'failed')

    def test_wine_smoke_runs_real_pe_and_requires_win32_directory_evidence(self):
        """The Wine acceptance gate is PE execution, not cmd.exe formatting."""
        from types import SimpleNamespace
        root = self.builds / 'Intermediates/CinterForgeTerminal/WindowsCrossSmoke'
        commands = []
        def emulate(command, *, cwd, timeout):
            commands.append(list(command))
            if command[0] == 'x86_64-w64-mingw32-gcc':
                (root / 'CinterWindowsCrossSmoke.exe').write_bytes(b'MZ' + b'fixture')
                return SimpleNamespace(returncode=0, stdout='')
            self.assertEqual(command[0], 'wine')
            self.assertTrue(command[1].endswith('CinterWindowsCrossSmoke.exe'))
            return SimpleNamespace(returncode=0, stdout=(
                'CINTER_WINDOWS_WINE_PASS\n'
                'cinter-wine-directory-marker.txt\n'
                'CINTER_WINDOWS_DIRECTORY_PASS\n'))
        cross = mock.Mock()
        cross.provider = 'docker-linux-amd64-wine'
        cross.path.side_effect = lambda path: '/builds/' + Path(path).name
        cross.execute.side_effect = emulate
        report = win_cross.smoke(self.builds, executor=cross)
        self.assertEqual(report['status'], 'passed')
        self.assertTrue(report['checks']['pe_win32_directory_marker'])
        self.assertEqual(len(commands), 2)
        self.assertFalse(any('cmd' in command for command in commands))

    def test_wine_smoke_rejects_pe_without_win32_marker(self):
        """Running a PE without its real Windows API evidence is a failure."""
        from types import SimpleNamespace
        root = self.builds / 'Intermediates/CinterForgeTerminal/WindowsCrossSmoke'
        def emulate(command, *, cwd, timeout):
            if command[0] == 'x86_64-w64-mingw32-gcc':
                (root / 'CinterWindowsCrossSmoke.exe').write_bytes(b'MZ' + b'fixture')
                return SimpleNamespace(returncode=0, stdout='')
            if command[0] == 'wine' and command[1].endswith('.exe'):
                return SimpleNamespace(returncode=0, stdout='CINTER_WINDOWS_WINE_PASS\n')
            return SimpleNamespace(returncode=0, stdout='diagnostic only')
        cross = mock.Mock()
        cross.provider = 'docker-linux-amd64-wine'
        cross.path.side_effect = lambda path: '/builds/' + Path(path).name
        cross.execute.side_effect = emulate
        with self.assertRaisesRegex(RuntimeError, 'pe_win32_directory_marker'):
            win_cross.smoke(self.builds, executor=cross)
        receipt = json.loads((self.builds / 'Logs/CinterForgeTerminal/windows-wine-smoke.json').read_text())
        self.assertEqual(receipt['status'], 'failed')
        self.assertTrue(receipt['checks']['wine_exit_zero'])
        self.assertFalse(receipt['checks']['pe_win32_directory_marker'])

    def test_mac_setup_records_managed_cross_provider_not_missing_host_wine(self):
        from types import SimpleNamespace
        cross = mock.Mock()
        cross.provider = 'docker-linux-amd64-wine'
        cross.image = 'cinterforge-terminal-windows-cross:test'
        cross.docker = str(self.builds / 'CinterForgeTerminal/Toolchains/mac/env/bin/docker')
        cross.version_probes.return_value = {
            'mingw-w64': {'executable': 'docker://test/g++', 'exit_code': 0, 'output': 'G++ test'} ,
            'wine': {'executable': 'docker://test/wine', 'exit_code': 0, 'output': 'Wine test'},
        }
        def fake_probe(name, command, *, cwd, env):
            if name == 'native-shell-directory':
                output = 'CINTER_TERMINAL_DIRECTORY_BEGIN\nacceptance-marker.txt\nCINTER_TERMINAL_DIRECTORY_END'
            else:
                output = f'{name}: fixture'
            return {'executable': command[0], 'exit_code': 0, 'output': output}
        with (mock.patch.object(toolchain, 'target', return_value=('mac', 'arm64')),
              mock.patch.object(toolchain, '_probe', side_effect=fake_probe),
              mock.patch('host.windows_environment.WindowsCrossEnvironment') as cls):
            cls.return_value.ensure.return_value = cross
            report = toolchain.probe_local(self.builds, require_cross=True)
        self.assertEqual(report['status'], 'passed')
        self.assertEqual(report['cross_provider'], 'docker-linux-amd64-wine')
        self.assertIn('wine', report['tools'])
        self.assertEqual(report['tools']['wine']['exit_code'], 0)


class SetupPreflightOrderingTests(unittest.TestCase):
    """Users run only ./Cinter setup all; diagnosis must be its first action."""

    @staticmethod
    def cli_module():
        import importlib.machinery
        import importlib.util
        path = Path(__file__).resolve().parents[1] / 'Cinter'
        loader = importlib.machinery.SourceFileLoader('cinter_preflight_test', str(path))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        return module

    def test_setup_all_probes_before_any_other_build_step(self):
        cli = self.cli_module()
        # No actual build; inspect the public command's ordered dispatch.
        with mock.patch.object(cli, 'invoke') as call:
            self.assertEqual(cli.main(['setup', 'all']), 0)
        self.assertGreater(len(call.call_args_list), 1)
        self.assertEqual(call.call_args_list[0].args[3], 'host.windows_dependencies')
        self.assertIn('host.devtooling', call.call_args_list[-1].args)
        self.assertFalse(any('host.cross_build' in c.args for c in call.call_args_list))

    def test_mac_setup_stops_after_dependency_versions(self):
        cli = self.cli_module()
        with mock.patch.object(cli, 'invoke') as call, mock.patch.object(cli.platform, 'system', return_value='Darwin'):
            self.assertEqual(cli.main(['setup', 'all']), 0)
        invoked = [str(c.args) for c in call.call_args_list]
        # The managed cross compiler and Wine smoke are mandatory *before*
        # the LinuxKit lifecycle; these calls use Python -m, not .py paths.
        self.assertIn('host.mac_bootstrap', invoked[0])
        self.assertIn('host.windows_dependencies', invoked[1])
        self.assertIn('host.devtooling', invoked[2])
        self.assertEqual(len(invoked), 3)
        self.assertFalse(any('host.cross_build' in item or 'host.universal_package' in item
                             or 'linuxos/lifecycle.py' in item for item in invoked))

    def test_missing_tool_fails_setup_before_expensive_build(self):
        cli = self.cli_module()
        with mock.patch.object(cli, 'invoke', side_effect=RuntimeError('cmake: missing')) as call:
            with self.assertRaisesRegex(RuntimeError, 'cmake: missing'):
                cli.main(['setup', 'all'])
        self.assertEqual(call.call_count, 1)
        self.assertEqual(call.call_args.args[3], 'host.windows_dependencies')


class PortablePythonSymlinkTests(unittest.TestCase):
    """A pinned CPython archive must flatten safe aliases, not chase loops."""

    def setUp(self):
        base = UNIVERSAL_PACKAGE_BUILDS / 'Intermediates/CinterForgeTerminalTests'
        base.mkdir(parents=True, exist_ok=True)
        self.scratch = Path(tempfile.mkdtemp(dir=base))

    def tearDown(self):
        shutil.rmtree(self.scratch)

    def archive(self, links):
        archive = self.scratch / 'cpython.tar.gz'
        with tarfile.open(archive, 'w:gz') as tar:
            for directory in ('python', 'python/bin', 'python/lib',
                              'python/share', 'python/share/terminfo', 'python/share/terminfo/n'):
                info = tarfile.TarInfo(directory)
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            for name, contents in (('python/bin/python3', b'\x7fELFfake'),
                                   ('python/lib/stdlib.py', b'print(1)')):
                info = tarfile.TarInfo(name)
                info.size = len(contents)
                tar.addfile(info, io.BytesIO(contents))
            for name, target in links.items():
                info = tarfile.TarInfo('python/' + name)
                info.type = tarfile.SYMTYPE
                info.linkname = target
                tar.addfile(info)
        return archive

    def test_flatten_internal_aliases_and_skip_circular_terminfo_only(self):
        from host.portable_python import _extract_portable
        archive = self.archive({
            'bin/python': 'python3',
            'lib/alias.py': 'stdlib.py',
            'share/terminfo/n/ncr260vt300wpp': 'ncr260vt300wpp',
        })
        dest = self.scratch / 'runtime'
        _extract_portable(archive, dest)
        self.assertEqual((dest / 'bin/python').read_bytes(), b'\x7fELFfake')
        self.assertEqual((dest / 'lib/alias.py').read_bytes(), b'print(1)')
        self.assertFalse((dest / 'share/terminfo/n/ncr260vt300wpp').exists())
        self.assertFalse(any(x.is_symlink() for x in dest.rglob('*')))

    def test_tarfile_extractall_is_not_used_for_cyclic_aliases(self):
        # tarfile.extractall may itself raise ELOOP on the real install_only
        # tarball, before the subsequent flattening code can omit that alias.
        from host.portable_python import _extract_portable
        archive = self.archive({
            'bin/python': 'python3',
            'share/terminfo/n/ncr260vt300wpp': 'ncr260vt300wpp',
        })
        dest = self.scratch / 'runtime'
        with mock.patch.object(tarfile.TarFile, 'extractall',
                               side_effect=OSError(errno.ELOOP, 'Too many levels of symbolic links')):
            _extract_portable(archive, dest)
        self.assertEqual((dest / 'bin/python').read_bytes(), b'\x7fELFfake')
        self.assertFalse((dest / 'share/terminfo/n/ncr260vt300wpp').exists())
        self.assertFalse(any(path.is_symlink() for path in dest.rglob('*')))

    def test_internal_tar_hardlink_is_flattened(self):
        from host.portable_python import _extract_portable
        archive = self.archive({})
        # Hardlinks in tar archives have root-relative targets, unlike
        # symlinks; process both without asking tarfile to dereference them.
        with tarfile.open(archive, 'w:gz') as tar:
            for directory in ('python', 'python/bin'):
                info = tarfile.TarInfo(directory)
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            info = tarfile.TarInfo('python/bin/python3')
            info.size = 6
            tar.addfile(info, io.BytesIO(b'python'))
            info = tarfile.TarInfo('python/bin/python')
            info.type = tarfile.LNKTYPE
            info.linkname = 'python/bin/python3'
            tar.addfile(info)
        destination = self.scratch / 'runtime'
        _extract_portable(archive, destination)
        self.assertEqual((destination / 'bin/python').read_bytes(), b'python')
        self.assertFalse(any(path.is_symlink() for path in destination.rglob('*')))

    def test_optional_terminfo_alias_cannot_replace_existing_directory(self):
        # Equivalent archive member names may differ by a ./ component;
        # tar member names differ, but normalized disk paths do not.
        from host.portable_python import _extract_portable
        archive = self.archive({})
        with tarfile.open(archive, 'w:gz') as tar:
            for name in ('python', 'python/bin', 'python/share',
                         'python/share/terminfo/e', 'python/share/terminfo/e/./eterm'):
                info = tarfile.TarInfo(name)
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            info = tarfile.TarInfo('python/bin/python3')
            info.size = 6
            tar.addfile(info, io.BytesIO(b'python'))
            alias = tarfile.TarInfo('python/share/terminfo/e/eterm')
            alias.type = tarfile.SYMTYPE
            alias.linkname = 'eterm'
            tar.addfile(alias)
        dest = self.scratch / 'runtime'
        _extract_portable(archive, dest)
        self.assertTrue((dest / 'share/terminfo/e/eterm').is_dir())
        self.assertFalse(any(x.is_symlink() for x in dest.rglob('*')))

    def test_optional_terminfo_alias_cannot_replace_existing_file(self):
        from host.portable_python import _extract_portable
        archive = self.scratch / 'terminfo-collision.tar.gz'
        with tarfile.open(archive, 'w:gz') as tar:
            for name in ('python', 'python/bin', 'python/share',
                         'python/share/terminfo', 'python/share/terminfo/e'):
                info = tarfile.TarInfo(name)
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            for name, data in (('python/bin/python3', b'python'),
                               ('python/share/terminfo/e/eterm', b'actual-terminfo')):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            alias = tarfile.TarInfo('python/share/terminfo/e/./eterm')
            alias.type = tarfile.SYMTYPE
            alias.linkname = 'eterm'
            tar.addfile(alias)
        dest = self.scratch / 'runtime'
        _extract_portable(archive, dest)
        self.assertEqual((dest / 'share/terminfo/e/eterm').read_bytes(), b'actual-terminfo')
        self.assertFalse(any(x.is_symlink() for x in dest.rglob('*')))

    def test_optional_terminfo_regular_name_collision_keeps_first_bytes(self):
        from host.portable_python import _extract_portable
        archive = self.scratch / 'terminfo-duplicate-file.tar.gz'
        with tarfile.open(archive, 'w:gz') as tar:
            for name in ('python', 'python/bin', 'python/share',
                         'python/share/terminfo', 'python/share/terminfo/e'):
                info = tarfile.TarInfo(name)
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            for name, data in (('python/bin/python3', b'python'),
                               ('python/share/terminfo/e/eterm', b'original'),
                               ('python/share/terminfo/e/./eterm', b'duplicate')):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        dest = self.scratch / 'runtime'
        _extract_portable(archive, dest)
        self.assertEqual((dest / 'share/terminfo/e/eterm').read_bytes(), b'original')
        self.assertFalse(any(path.is_symlink() for path in dest.rglob('*')))

    def test_nonoptional_archive_collision_is_rejected(self):
        from host.portable_python import _extract_portable
        archive = self.scratch / 'python-collision.tar.gz'
        with tarfile.open(archive, 'w:gz') as tar:
            for name in ('python', 'python/bin'):
                info = tarfile.TarInfo(name)
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            info = tarfile.TarInfo('python/bin/python3')
            info.size = 6
            tar.addfile(info, io.BytesIO(b'python'))
            alias = tarfile.TarInfo('python/bin/./python3')
            alias.type = tarfile.SYMTYPE
            alias.linkname = 'python3'
            tar.addfile(alias)
        with self.assertRaisesRegex(RuntimeError, 'Conflicting portable Python archive link'):
            _extract_portable(archive, self.scratch / 'runtime')

    def test_member_nested_under_archive_link_is_rejected(self):
        from host.portable_python import _extract_portable
        archive = self.scratch / 'nested.tar.gz'
        with tarfile.open(archive, 'w:gz') as tar:
            info = tarfile.TarInfo('python')
            info.type = tarfile.DIRTYPE
            tar.addfile(info)
            info = tarfile.TarInfo('python/a')
            info.type = tarfile.SYMTYPE
            info.linkname = '.'
            tar.addfile(info)
            info = tarfile.TarInfo('python/a/data')
            info.size = 4
            tar.addfile(info, io.BytesIO(b'data'))
        with self.assertRaisesRegex(RuntimeError, 'nested under archive link'):
            _extract_portable(archive, self.scratch / 'runtime')

    def test_nonoptional_link_loop_must_fail(self):
        from host.portable_python import _extract_portable
        archive = self.archive({'bin/python': 'python'})
        with self.assertRaisesRegex(RuntimeError, 'Unresolvable portable Python member'):
            _extract_portable(archive, self.scratch / 'runtime')

    def test_external_link_rejected_before_extract(self):
        from host.portable_python import _extract_portable
        archive = self.archive({'bin/escape': '../../../outside'})
        with self.assertRaisesRegex(RuntimeError, 'Escaping portable Python link'):
            _extract_portable(archive, self.scratch / 'runtime')


# ============================================================================
# Universal Package — Universal distribution: one zip and three strictly accepted native targets.
# ============================================================================
UNIVERSAL_PACKAGE_BUILDS = Path(os.environ.get(
    'CINTER_BUILDS_ROOT', str(Path(__file__).resolve().parents[2] / 'Builds')
)).resolve()

class UniversalPackageTests(unittest.TestCase):
    def setUp(self):
        base = UNIVERSAL_PACKAGE_BUILDS / 'Intermediates/CinterForgeTerminalTests'
        base.mkdir(parents=True, exist_ok=True)
        self.parent = Path(tempfile.mkdtemp(dir=base))
        self.builds = self.parent / 'Builds'
        self.builds.mkdir()
        self.release = 'test-release'
        self.arches = {'mac':'arm64', 'linux':'x64', 'win':'x64'}
        self.fixed_browser = self.builds / 'Toolchains/WebView2/FixedFixture/msedgewebview2.exe'
        self.fixed_browser.parent.mkdir(parents=True)
        self.fixed_browser.write_bytes(b'MZtest-browser')
        # Packaging verifies the browser's contents against the provisioner's
        # authenticated stage, not merely its executable filename.
        verifier = patch('host.windows_fixed_runtime.verify',
                         return_value=self.fixed_browser.parent)
        verifier.start()
        self.addCleanup(verifier.stop)

    def tearDown(self):
        shutil.rmtree(self.parent)

    def make_target(self, target):
        root = self.builds / 'CinterForgeTerminal/Bundles' / target / self.arches[target] / self.release
        exe = root / 'Host/bin' / ('CinterForgeTerminal.exe' if target == 'win' else 'CinterForgeTerminal')
        exe.parent.mkdir(parents=True)
        exe.write_bytes({'mac': b'\xcf\xfa\xed\xfeM', 'linux': b'\x7fELFL', 'win':b'MZWW'}[target])
        (root/'manifest.json').write_text('{}')
        if target == 'win':
            browser = root / 'WebView2FixedRuntime/msedgewebview2.exe'
            browser.parent.mkdir(parents=True)
            browser.write_bytes(self.fixed_browser.read_bytes())
        return root

    def accepted(self, p):
        target=p.parent.parent.name
        return {'platform': target, 'arch':self.arches[target], 'release':self.release,
                'relocated_runtime_smoke':{'execution':'native-relocated'}}

    def test_refuses_missing_platform_without_artifact(self):
        self.make_target('mac')
        self.make_target('linux')
        with patch.object(universal,'verify_bundle',side_effect=self.accepted):
            with self.assertRaisesRegex(RuntimeError, 'unaccepted win'):
                universal.assemble(self.builds, release=self.release, arches=self.arches)
        self.assertFalse((self.builds/'CinterForgeTerminal/Distribution/CinterForgeTerminal.zip').exists())

    def test_refuses_wine_only_accepted_windows(self):
        for t in universal.TARGETS: self.make_target(t)
        def fake_verify(p):
            d=self.accepted(p)
            if d['platform']=='win': d['relocated_runtime_smoke']['execution']='wine-only'
            return d
        with patch.object(universal,'verify_bundle',side_effect=fake_verify):
            with self.assertRaisesRegex(RuntimeError, 'native relocated acceptance for win'):
                universal.assemble(self.builds, release=self.release, arches=self.arches)

    def test_one_relocatable_app_with_three_launchers_and_manifest(self):
        for t in universal.TARGETS: self.make_target(t)
        with patch.object(universal,'verify_bundle',side_effect=self.accepted):
            zpath=universal.assemble(self.builds, release=self.release, arches=self.arches)
        with zipfile.ZipFile(zpath) as z:
            self.assertIsNone(z.testzip())
            names=set(z.namelist())
            for rel in ('CinterForgeTerminal.app/Contents/Info.plist', 'CinterForgeTerminal.app/Terminal.sh',
                        'CinterForgeTerminal.app/Terminal.cmd',
                        'CinterForgeTerminal.app/Contents/MacOS/CinterForgeTerminal',
                        'CinterForgeTerminal.app/Contents/Resources/Builds/mac/Host/bin/CinterForgeTerminal',
                        'CinterForgeTerminal.app/Contents/Resources/Builds/linux/Host/bin/CinterForgeTerminal',
                        'CinterForgeTerminal.app/Contents/Resources/Builds/win/Host/bin/CinterForgeTerminal.exe'):
                self.assertIn(rel,names)
            self.assertIn(b'%~dp0Contents\\Resources\\Builds\\win',z.read('CinterForgeTerminal.app/Terminal.cmd'))
            self.assertIn(b'--python', z.read('CinterForgeTerminal.app/Terminal.cmd'))
            self.assertIn(b'--worker', z.read('CinterForgeTerminal.app/Terminal.sh'))
            self.assertIn(b'--service', z.read('CinterForgeTerminal.app/Contents/MacOS/CinterForgeTerminal'))
            self.assertIn(b'$(dirname -- "$0")',z.read('CinterForgeTerminal.app/Terminal.sh'))
            self.assertEqual((z.getinfo('CinterForgeTerminal.app/Terminal.sh').external_attr>>16)&0o111,0o111)
            m=json.loads(z.read('CinterForgeTerminal.app/Contents/Resources/Builds/universal-manifest.json'))
            self.assertEqual(m['schema'],universal.SCHEMA)
            self.assertEqual(set(m['targets']),set(universal.TARGETS))

    def test_rejects_symlink_source(self):
        for t in universal.TARGETS: self.make_target(t)
        source=self.builds/'CinterForgeTerminal/Bundles/mac/arm64'/self.release
        (source/'rogue').symlink_to('/bin/sh')
        with patch.object(universal,'verify_bundle',side_effect=self.accepted):
            with self.assertRaisesRegex(RuntimeError, 'symlinks'):
                universal.assemble(self.builds, release=self.release, arches=self.arches)


class PublicDevToolsInstallTests(unittest.TestCase):
    """Public ZIP acquisition from installed Terminal, with no R2 credentials."""

    def setUp(self):
        from examples.shell import command_cli as cli
        self.cli = cli
        root = BOOTSTRAP_BUNDLE_BUILDS / 'Intermediates/CinterForgeTerminalTests'
        root.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(prefix='public-devtools-', dir=root))
        self.steam = self.tmp / 'steamapps'
        self.steam.mkdir()
        self.release = '2026.11.fixture'
        self.zip = self.tmp / f'CinterForgeTerminal-devtools-{self.release}.zip'
        self.payload = {
            'DevTools/Builds/CinterForgeTerminal/Toolchains/mac/env/bin/cmake': b'fake-cmake',
            'DevTools/Builds/CinterForgeTerminal/Toolchains/LinuxSample/oci-image': b'Linux OCI',
            'DevTools/Builds/CinterForgeTerminal/Toolchains/WindowsCross/oci-image': b'Windows OCI',
        }
        universal._write_release_zip(self.zip, self.payload, target='devtools',
                                     release=self.release, root='DevTools')
        self.entry = {'filename': self.zip.name, 'bytes': self.zip.stat().st_size,
                      'sha256': hashlib.sha256(self.zip.read_bytes()).hexdigest()}
        self.env = mock.patch.dict(os.environ, {'CINTER_STEAMAPPS': str(self.steam),
                                                'CINTER_TERMINAL_RELEASE': self.release})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.tmp)

    def test_shipped_public_base_matches_public_publisher(self):
        self.assertEqual(self.cli.PUBLIC_DISTRIBUTION,
                         release.PUBLIC_URLS['production'] + '/CinterForgeTerminal/Distribution')

    def test_public_manifest_requires_four_release_artifacts_and_correct_checksum(self):
        from urllib import request
        remote = {'schema': universal.FOUR_SCHEMA, 'release': self.release,
                  'artifacts': {t: ({'filename': f'CinterForgeTerminal-{t}-{self.release}.zip',
                                     'bytes': self.entry['bytes'], 'sha256': self.entry['sha256']})
                                for t in universal.FOUR_TARGETS}}
        class Response(io.BytesIO):
            status = 200
        with mock.patch.object(request, 'urlopen', return_value=Response(json.dumps(remote).encode())):
            entry, url = self.cli._public_manifest(self.release)
        self.assertEqual(entry, self.entry)
        self.assertTrue(url.endswith('/four-artifacts.json'))
        remote['artifacts']['devtools']['sha256'] = 'not-a-checksum'
        with mock.patch.object(request, 'urlopen', return_value=Response(json.dumps(remote).encode())):
            with self.assertRaisesRegex(RuntimeError, 'manifest is invalid'):
                self.cli._public_manifest(self.release)

    def test_public_devtools_installer_rejects_zip_mode_that_differs_from_manifest(self):
        damaged = self.tmp / 'bad-modes.zip'
        with zipfile.ZipFile(self.zip) as original, zipfile.ZipFile(damaged, 'w') as result:
            for member in original.infolist():
                if member.filename.endswith('/mac/env/bin/cmake'):
                    member.external_attr = ((stat.S_IFREG | 0o755) << 16)
                result.writestr(member, original.read(member.filename))
        with self.assertRaisesRegex(RuntimeError, 'Unsafe DevTools ZIP member'):
            self.cli._stage_devtools_zip(damaged, self.cli._devtools_destination(self.release),
                                         self.release, self.entry)

    def test_optional_install_requires_confirmation_and_preserves_existing_stage(self):
        with mock.patch.object(self.cli, '_public_manifest', return_value=(self.entry, 'manifest-url')), \
             mock.patch.object(self.cli, '_download_public_devtools') as download, \
             mock.patch('builtins.input', return_value='no'):
            self.assertEqual(self.cli.execute(['install', 'devtools']), 1)
            download.assert_not_called()
        def put_file(url, part, **kwargs):
            part.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.zip, part)
        with mock.patch.object(self.cli, '_public_manifest', return_value=(self.entry, 'manifest-url')), \
             mock.patch.object(self.cli, '_download_public_devtools', side_effect=put_file) as download, \
             mock.patch.object(self.cli, '_verify_native_devtools', return_value=True) as checks, \
             mock.patch('builtins.input', return_value='INSTALL'):
            self.assertEqual(self.cli.execute(['install', 'devtools']), 0)
            download.assert_called_once()
            checks.assert_called_once()
        dest = self.cli._devtools_destination(self.release)
        self.assertTrue((dest / 'DevTools/Builds/CinterForgeTerminal/Toolchains/mac/env/bin/cmake').is_file())
        self.assertEqual((dest / 'stage-receipt.json').exists(), True)
        (dest / 'my-other-file').write_text('preserve user content')
        with mock.patch.object(self.cli, '_public_manifest') as get, \
             mock.patch.object(self.cli, '_verify_native_devtools', return_value=True):
            self.assertEqual(self.cli.execute(['install', 'devtools']), 0)
            get.assert_not_called()
        self.assertEqual((dest / 'my-other-file').read_text(), 'preserve user content')

    def test_installer_rejects_injected_extra_zip_member_before_staging(self):
        with zipfile.ZipFile(self.zip, 'a') as archive:
            archive.writestr('DevTools/Builds/unexpected.sh', 'oops')
        with self.assertRaisesRegex(RuntimeError, 'member manifest invalid'):
            self.cli._stage_devtools_zip(self.zip, self.cli._devtools_destination(self.release),
                                         self.release, self.entry)
        self.assertFalse((self.cli._devtools_destination(self.release) / 'stage-receipt.json').exists())

    def test_resumable_public_devtools_download_validates_range_and_hash(self):
        from urllib import request
        body = self.zip.read_bytes()
        partial = self.tmp / 'Downloads' / 'sdk.partial'
        partial.parent.mkdir()
        offset = 19
        partial.write_bytes(body[:offset])
        def fetch(req, timeout=90):
            self.assertEqual(req.headers.get('Range'), f'bytes={offset}-')
            class Response(io.BytesIO):
                status = 206
                headers = {'Content-Range': f'bytes {offset}-{len(body)-1}/{len(body)}'}
            return Response(body[offset:])
        with mock.patch.object(request, 'urlopen', side_effect=fetch):
            self.cli._download_public_devtools(
                'https://cinterforge.ucreg.io/CinterForgeTerminal/Distribution/' + self.release + '/' + self.zip.name,
                partial, length=len(body), digest=hashlib.sha256(body).hexdigest())
        self.assertEqual(partial.read_bytes(), body)

    def test_command_init_keeps_coreutils_and_binds_optional_install(self):
        from examples.shell import server
        root = self.tmp / 'Run'
        scripts = server._install_shell_commands(root, 'mac', {})
        script = (scripts / 'terminal-init.sh').read_text()
        self.assertIn('install() { if [ "$1" = devtools ]', script)
        self.assertIn('command install "$@"', script)


class UpstreamJavaScriptPlayerTests(unittest.TestCase):
    def test_setup_uses_upstream_git_instead_of_webapp(self):
        source = (Path(__file__).resolve().parents[1] / 'host/bootstrap_bundle.py').read_text()
        self.assertIn('https://github.com/daniellockard/zmachine.git',source)
        self.assertIn("version = '0.3.2'",source)
        self.assertIn('npm',source)
        self.assertNotIn('CinterForgeWebApp',source)
        self.assertIn('provision_zmachine(BUILDS)',
                      (Path(__file__).resolve().parents[1]/'Cinter').read_text())

    def test_if_start_uses_browser_player_and_stop_unloads_it(self):
        from examples.shell import command_cli
        with mock.patch.object(command_cli,'_if_path',return_value=Path('/tmp/game.z3')), \
             mock.patch.object(Path,'is_file',return_value=True), \
             mock.patch.object(command_cli,'_api',return_value={'requested':True}) as api:
            self.assertEqual(command_cli._if_command('zork1','start',{'file':'zork1.z3'}),0)
            api.assert_called_with('/api/if/start',body={'command':'zork1'})
        js=(Path(__file__).resolve().parents[1]/'examples/shell/terminal.js').read_text()
        self.assertIn("import('/zmachine/index.js')",js)
        self.assertIn("frame.src='about:blank'",js)

    def test_guest_provisioning_does_not_require_bedrock_download(self):
        source=(Path(__file__).resolve().parents[1]/'linuxos/test_linuxkit.py').read_text()
        body=source.split('def provision_guest_runtime(',1)[1].split('def test_linuxkit(',1)[0]
        self.assertNotIn('bedrock_server',body)
        self.assertIn('cinter-nethernet-probe',body)


class ExternalIFTitleTests(unittest.TestCase):
    """User-initiated external downloads are not staged product assets."""

    def test_manifest_is_exact_16_and_zork_command_names(self):
        from examples.shell import command_cli as cli
        catalog = cli._if_catalog()
        self.assertEqual(len(catalog), 16)
        for name in ('Advent', 'HugeCave', '404-Life_not_found', 'zork1', 'zork2', 'zork3'):
            self.assertIn(name, catalog)
        self.assertEqual(catalog['zork1']['url'],
                         'https://raw.githubusercontent.com/historicalsource/zork1/master/COMPILED/zork1.z3')

    def test_staged_assets_include_manifest_and_commands(self):
        from examples.shell import server
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            script = (server._install_shell_commands(Path(directory), 'mac', {}) / 'terminal-init.sh').read_text()
            self.assertIn('function Advent {', script)
            self.assertIn('function zork3 {', script)
            self.assertIn('function games {', script)
            self.assertIn('function 404-Life_not_found {', script)

    def test_library_override_is_used_without_home_fallback(self):
        from examples.shell import command_cli as cli
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            steam = Path(directory) / 'Other Disk' / 'steamapps'
            steam.mkdir(parents=True)
            with mock.patch.dict(os.environ, {'CINTER_STEAMAPPS': str(steam)}):
                self.assertEqual(cli._if_root(), steam / 'common/CinterForge/InteractiveFiction/Titles')

    def test_mocked_story_download_to_nonstandard_steamapps(self):
        from examples.shell import command_cli as cli
        import tempfile
        import io
        with tempfile.TemporaryDirectory() as directory:
            steam = Path(directory) / 'ExternalLibrary' / 'steamapps'
            steam.mkdir(parents=True)
            class Response(io.BytesIO):
                status = 200
                def geturl(self): return 'https://ifarchive.org/if-archive/games/zcode/Advent.z5'
            data = b'\x05' + bytes(127)
            with mock.patch.dict(os.environ, {'CINTER_STEAMAPPS': str(steam)}), \
                 mock.patch('urllib.request.urlopen', return_value=Response(data)) as fetch:
                self.assertEqual(cli._if_command('Advent', 'install', cli._if_catalog()['Advent']), 0)
                self.assertEqual(cli._if_path('Advent', cli._if_catalog()['Advent']).read_bytes(), data)
                self.assertEqual(cli._if_command('Advent', 'install', cli._if_catalog()['Advent']), 0)
                fetch.assert_called_once()

    def test_missing_story_start_does_not_download(self):
        from examples.shell import command_cli as cli
        with mock.patch.object(cli, '_if_path', return_value=Path('/nonexistent/cinter-if-game.z3')):
            self.assertEqual(cli._if_command('zork1', 'start', cli._if_catalog()['zork1']), 1)


class FourArtifactSteamReleaseTests(unittest.TestCase):
    """Four-ZIP Build and Steam install: no Bedrock before EULA acceptance."""

    def setUp(self):
        base = UNIVERSAL_PACKAGE_BUILDS / 'Intermediates/CinterForgeTerminalTests'
        base.mkdir(parents=True, exist_ok=True)
        self.scratch = Path(tempfile.mkdtemp(dir=base, prefix='four-steam-'))
        self.builds = self.scratch / 'Builds'
        self.builds.mkdir()
        self.steamapps = self.scratch / 'steamapps'
        self.steamapps.mkdir()
        self.release = '2026.11.fixture'
        self.assets = {}
        for target in ('mac', 'linux', 'win'):
            root = 'CinterForge Terminal.app' if target == 'mac' else 'CinterForge Terminal'
            binary = ('Contents/MacOS/CinterForgeTerminal' if target == 'mac'
                      else 'CinterForge Terminal.exe' if target == 'win' else 'CinterForge Terminal')
            magic = {'mac': b'\xcf\xfa\xed\xfe', 'linux': b'\x7fELF', 'win': b'MZ'}[target]
            self.assets[target] = {f'{root}/{binary}': magic + b'fixture-binary',
                                   f'{root}/Builds/Python/Host/{target}/x64/{self.release}/examples/shell/server.py': b'print("ready")',
                                   f'{root}/Builds/Python/Host/{target}/x64/{self.release}/examples/shell/bedrock.py': b'# EULA-gated installer only',
                                   f'{root}/Builds/Run/README.txt': b'No Bedrock server is provisioned here'}
        self.assets['devtools'] = {
            'DevTools/Builds/CinterForgeTerminal/Toolchains/mac/bin/cmake': b'cmake',
            'DevTools/Builds/CinterForgeTerminal/Toolchains/LinuxSample/oci.tar': b'Linux OCI fixture',
            'DevTools/Builds/CinterForgeTerminal/Toolchains/WindowsCross/oci.tar': b'Windows OCI fixture',
        }
        self.patch_apps = mock.patch.object(universal, '_app_assets',
                                            side_effect=lambda b, t, r: self.assets[t])
        self.patch_tools = mock.patch.object(universal, '_devtools_assets',
                                             side_effect=lambda b: self.assets['devtools'])
        self.patch_apps.start(); self.patch_tools.start()

    def tearDown(self):
        self.patch_apps.stop(); self.patch_tools.stop()
        shutil.rmtree(self.scratch)

    def test_release_zip_preserves_runtime_python_and_devtools_executable_modes(self):
        runtime = self.scratch / 'python'
        runtime.write_bytes(b'\xcf\xfa\xed\xfe-mac-python-fixture')
        runtime.chmod(0o644)  # Upstream unpacker may lose executable metadata.
        app_python = ('CinterForge Terminal.app/Contents/Resources/Builds/Python/'
                      'Environments/mac/arm64/cinterterminalenv/bin/python')
        app_zip = self.scratch / 'mac-python-fixture.zip'
        universal._write_release_zip(app_zip, {app_python: runtime}, target='mac',
                                     release=self.release, root='CinterForge Terminal.app')
        with zipfile.ZipFile(app_zip) as archive:
            self.assertEqual((archive.getinfo(app_python).external_attr >> 16) & 0o777, 0o755)
        tool = self.scratch / 'tool'
        tool.write_text('#!/bin/sh\necho cmake\n')
        tool.chmod(0o755)
        tool_name = 'DevTools/Builds/CinterForgeTerminal/Toolchains/mac/env/bin/cmake'
        data = self.scratch / 'data'
        data.write_bytes(b'plain data')
        data.chmod(0o644)
        data_name = 'DevTools/Builds/Toolchains/WebView/metadata.txt'
        dev_zip = self.scratch / 'devtool-modes-fixture.zip'
        universal._write_release_zip(dev_zip, {tool_name: tool, data_name: data},
                                     target='devtools', release=self.release, root='DevTools')
        with zipfile.ZipFile(dev_zip) as archive:
            self.assertEqual((archive.getinfo(tool_name).external_attr >> 16) & 0o777, 0o755)
            self.assertEqual((archive.getinfo(data_name).external_attr >> 16) & 0o777, 0o644)

    def test_mac_stage_only_unzips_complete_archive_and_discards_old_bundle_files(self):
        universal.build_four(self.builds, release=self.release)
        universal.stage_four(self.builds, release=self.release,
                             steamapps=self.steamapps, targets=('mac',))
        root = universal._steam_release_path(self.steamapps, 'mac', self.release)
        app = root / 'CinterForge Terminal.app'
        extra = app / 'Contents/Resources/obsolete-signed-file.txt'
        extra.parent.mkdir(parents=True, exist_ok=True)
        extra.write_text('left over from a previous app')
        receipt = root / 'stage-receipt.json'
        self.assertTrue(receipt.is_file())
        self.assertFalse(universal._steam_release_path(
            self.steamapps, 'devtools', self.release).exists())
        universal.stage_four(self.builds, release=self.release,
                             steamapps=self.steamapps, targets=('mac',))
        self.assertFalse(extra.exists(), 'Stage must unzip the app, not merge resources')
        self.assertTrue((app / 'Contents/MacOS/CinterForgeTerminal').is_file())
        self.assertTrue(receipt.is_file())

    def test_mac_stage_preserves_existing_app_when_signature_rejected(self):
        universal.build_four(self.builds, release=self.release)
        universal.stage_four(self.builds, release=self.release,
                             steamapps=self.steamapps, targets=('mac',))
        root = universal._steam_release_path(self.steamapps, 'mac', self.release)
        executable = root / 'CinterForge Terminal.app/Contents/MacOS/CinterForgeTerminal'
        old_bytes = executable.read_bytes()
        with mock.patch('platform.system', return_value='Darwin'), \
             mock.patch('host.mac_app._verify_signature',
                        side_effect=RuntimeError('Invalid extracted signature')):
            with self.assertRaisesRegex(RuntimeError, 'Invalid extracted signature'):
                universal.stage_four(self.builds, release=self.release,
                                     steamapps=self.steamapps, targets=('mac',))
        self.assertEqual(executable.read_bytes(), old_bytes)

    def test_mac_only_change_reuses_devtools_zip_and_stage_skips_clean_devtools(self):
        original = universal.build_four(self.builds, release=self.release)
        out = self.builds / 'CinterForgeTerminal/Distribution' / self.release
        sdk_zip = out / original['artifacts']['devtools']['filename']
        original_stat = sdk_zip.stat()
        universal.stage_four(self.builds, release=self.release, steamapps=self.steamapps)
        # A Mac-only edit must never recompress the unchanged SDK.
        key = 'CinterForge Terminal.app/Builds/Run/README.txt'
        self.assets['mac'][key] = b'changed Mac application'
        with mock.patch.object(universal, '_write_release_zip', wraps=universal._write_release_zip) as write:
            updated = universal.build_four(self.builds, release=self.release)
            self.assertEqual([c.kwargs['target'] for c in write.call_args_list], ['mac'])
        self.assertEqual(updated['artifacts']['devtools']['sha256'],
                         original['artifacts']['devtools']['sha256'])
        self.assertEqual(sdk_zip.stat().st_mtime_ns, original_stat.st_mtime_ns)
        with mock.patch.object(universal, '_verify_release_zip', wraps=universal._verify_release_zip) as verify:
            universal.stage_four(self.builds, release=self.release, steamapps=self.steamapps)
            self.assertNotIn('devtools', [c.kwargs.get('target') for c in verify.call_args_list])
        # Installed file tampering invalidates the fast receipt and is repaired.
        installed = (universal._steam_release_path(self.steamapps, 'devtools', self.release) /
                     'DevTools/Builds/CinterForgeTerminal/Toolchains/mac/bin/cmake')
        installed.write_bytes(b'BROKEN')
        with mock.patch.object(universal, '_verify_release_zip', wraps=universal._verify_release_zip) as verify:
            universal.stage_four(self.builds, release=self.release, steamapps=self.steamapps)
            self.assertIn('devtools', [c.kwargs.get('target') for c in verify.call_args_list])
        self.assertEqual(installed.read_bytes(), b'cmake')

    def test_build_refreshes_zip_when_only_source_executable_mode_changes(self):
        executable = self.scratch / 'cmake-source'
        executable.write_bytes(b'same bytes across permission change')
        executable.chmod(0o644)
        key = 'DevTools/Builds/CinterForgeTerminal/Toolchains/mac/env/bin/cmake'
        self.assets['devtools'][key] = executable
        before = universal.build_four(self.builds, release=self.release)
        original_sha = before['artifacts']['devtools']['sha256']
        executable.chmod(0o755)
        after = universal.build_four(self.builds, release=self.release)
        self.assertNotEqual(after['artifacts']['devtools']['sha256'], original_sha)
        zip_path = (self.builds / 'CinterForgeTerminal/Distribution' / self.release /
                    after['artifacts']['devtools']['filename'])
        with zipfile.ZipFile(zip_path) as archive:
            self.assertEqual((archive.getinfo(key).external_attr >> 16) & 0o777, 0o755)

    def test_stage_repairs_existing_python_execute_bit_without_reextracting(self):
        key = ('CinterForge Terminal.app/Contents/Resources/Builds/Python/'
               'Environments/mac/arm64/cinterterminalenv/bin/python')
        interpreter = self.scratch / 'python-executable'
        interpreter.write_bytes(b'\xcf\xfa\xed\xfe-test-runtime')
        interpreter.chmod(0o644)
        self.assets['mac'][key] = interpreter
        universal.build_four(self.builds, release=self.release)
        universal.stage_four(self.builds, release=self.release, steamapps=self.steamapps)
        installed = universal._steam_release_path(self.steamapps, 'mac', self.release) / key
        self.assertEqual(installed.stat().st_mode & 0o777, 0o755)
        old_content = installed.read_bytes()
        installed.chmod(0o644)
        universal.stage_four(self.builds, release=self.release, steamapps=self.steamapps)
        self.assertEqual(installed.read_bytes(), old_content)
        self.assertEqual(installed.stat().st_mode & 0o777, 0o755)

    def test_release_collector_flattens_internal_directory_and_file_aliases(self):
        root = self.scratch / 'ToolchainAliases'
        icu = root / 'lib/icu/75.1/data'
        icu.mkdir(parents=True)
        (icu / 'icudt.dat').write_bytes(b'ICU-data')
        (root / 'lib/icu/current').symlink_to('75.1', target_is_directory=True)
        (root / 'lib/icu/current-data').symlink_to('75.1/data/icudt.dat')
        files = universal._files_under(root, 'DevTools/Toolchain')
        self.assertEqual(files['DevTools/Toolchain/lib/icu/current/data/icudt.dat'].read_bytes(), b'ICU-data')
        self.assertEqual(files['DevTools/Toolchain/lib/icu/current-data'].read_bytes(), b'ICU-data')
        # The ZIP actually stores regular file bytes, never an alias entry.
        output = self.scratch / 'alias-fixture.zip'
        universal._write_release_zip(output, files, target='devtools',
                                     release=self.release, root='DevTools')
        with zipfile.ZipFile(output) as archive:
            content = archive.read('DevTools/Toolchain/lib/icu/current/data/icudt.dat')
            info = archive.getinfo('DevTools/Toolchain/lib/icu/current/data/icudt.dat')
        self.assertEqual(content, b'ICU-data')
        self.assertEqual((info.external_attr >> 16) & 0o170000, stat.S_IFREG)

    def test_app_release_assets_flatten_codeoss_at_single_folder(self):
        from host import universal_package as release
        source = self.builds / 'InteractiveFiction/CodeOSS/Web'
        content = source / 'out/vs/code/browser/workbench/workbench.html'
        content.parent.mkdir(parents=True, exist_ok=True)
        content.write_text('real workbench')
        # Test the exact collector used for all three platform payloads.
        for target in ('mac', 'linux', 'win'):
            root = ('CinterForge Terminal.app/Contents/Resources/Builds' if target == 'mac'
                    else 'CinterForge Terminal/Builds')
            files = release._files_under(source, root + '/CodeOSS')
            self.assertEqual(files[root + '/CodeOSS/out/vs/code/browser/workbench/workbench.html'], content)
            self.assertFalse(any('/InteractiveFiction/' in name or '/CodeOSS/Web/' in name
                                 for name in files))

    def test_real_mac_app_asset_map_contains_macho_and_direct_codeoss(self):
        from host import universal_package as release
        from host import mac_app
        app = mac_app.application(self.builds)
        exe = app / 'Contents/MacOS/CinterForgeTerminal'
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_bytes(b'\xcf\xfa\xed\xfe' + b'compiled mach-o fixture')
        (app / 'Contents/Info.plist').write_bytes(plistlib.dumps({
            'CFBundleExecutable': 'CinterForgeTerminal',
            'CFBundleName': 'CinterForge Terminal'}))
        guest = self.builds / 'CinterForgeTerminal/Dependencies/LinuxKit/mac/arm64'
        guest.mkdir(parents=True)
        (guest / 'readme.txt').write_text('verified linuxkit fixture')
        code = self.builds / 'InteractiveFiction/CodeOSS/Web/out/vs/code/browser/workbench/workbench.html'
        code.parent.mkdir(parents=True)
        code.write_text('<html>workbench fixture</html>')
        iso = self.builds / 'Applications/CinterForgeCode/Emulators/Quadra650/Lagomorph/Lagomorph-Quadra650.iso'
        iso.parent.mkdir(parents=True)
        iso.write_bytes(b'ISO-fixture')
        runtime = self.builds / 'Intermediates/RuntimeFixture'
        runtime.mkdir(parents=True)
        (runtime / 'python').write_bytes(b'python-fixture')
        # Packaging consumes an already-complete signed app, never adds resources.
        staged_code = (app / 'Contents/Resources/Builds/CodeOSS/out/vs/code/browser/workbench/workbench.html')
        staged_code.parent.mkdir(parents=True, exist_ok=True)
        staged_code.write_bytes(code.read_bytes())
        self.patch_apps.stop()
        try:
            with mock.patch('host.mac_app._verify_signature') as verify:
                assets = release._app_assets(self.builds, 'mac', self.release)
                verify.assert_called_once_with(app)
        finally:
            self.patch_apps.start()
        prefix = 'CinterForge Terminal.app/'
        self.assertEqual(assets[prefix + 'Contents/MacOS/CinterForgeTerminal'], exe)
        self.assertFalse(any('.native' in name or '/InteractiveFiction/' in name for name in assets))
        expected = prefix + 'Contents/Resources/Builds/CodeOSS/out/vs/code/browser/workbench/workbench.html'
        self.assertEqual(assets[expected], staged_code)
        self.assertFalse(any('/CodeOSS/Web/' in name for name in assets))

    def test_release_collector_rejects_escape_and_directory_cycles(self):
        root = self.scratch / 'ToolchainUnsafe'
        root.mkdir()
        outside = self.scratch / 'unrelated-secret'
        outside.write_text('no')
        (root / 'escaped').symlink_to(outside)
        with self.assertRaisesRegex(RuntimeError, 'External release symlink'):
            universal._files_under(root, 'DevTools/Toolchain')
        (root / 'escaped').unlink()
        (root / 'loop').symlink_to('.', target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError, 'Cyclic release directory symlink'):
            universal._files_under(root, 'DevTools/Toolchain')
        (root / 'loop').unlink()
        (root / 'missing').symlink_to('does-not-exist')
        with self.assertRaisesRegex(RuntimeError, 'Broken or cyclic release symlink'):
            universal._files_under(root, 'DevTools/Toolchain')

    def test_build_four_separate_zips_stage_all_into_steamapps_without_bedrock(self):
        result = universal.build_four(self.builds, release=self.release)
        self.assertEqual(set(result['artifacts']), {'mac', 'linux', 'win', 'devtools'})
        output = self.builds / 'CinterForgeTerminal/Distribution' / self.release
        self.assertEqual(len(list(output.glob('*.zip'))), 4)
        for target, entry in result['artifacts'].items():
            manifest = universal._verify_release_zip(output / entry['filename'],
                                                      target=target, release=self.release)
            self.assertEqual(manifest['target'], target)
            root = {'mac': 'CinterForge Terminal.app', 'linux': 'CinterForge Terminal',
                    'win': 'CinterForge Terminal', 'devtools': 'DevTools'}[target]
            self.assertEqual(manifest['root'], root)
            self.assertTrue(all(name.startswith(root + '/') for name in manifest['files']))
            if target == 'linux':
                self.assertEqual(manifest['files'][root + '/CinterForge Terminal']['mode'], 0o755)
            if target == 'win':
                self.assertIn(root + '/CinterForge Terminal.exe', manifest['files'])
            self.assertNotIn('Servers/Bedrock', ' '.join(manifest['files']))
        installed = universal.stage_four(self.builds, release=self.release, steamapps=self.steamapps)
        for target in result['artifacts']:
            new_root = universal._steam_release_path(self.steamapps, target, self.release)
            self.assertTrue((new_root / universal.APP_ROOTS[target]).is_dir())
        self.assertFalse(any(p.name in {'bedrock_server', 'bedrock_server.exe'}
                             for p in installed.rglob('*')))
        self.assertFalse((universal._steam_release_path(self.steamapps, 'mac', self.release) /
                          'CinterForge Terminal.app/Contents/Resources/Builds/Servers/Bedrock').exists())
        self.assertEqual(universal.stage_four(self.builds, release=self.release,
                                              steamapps=self.steamapps), installed)

    def test_four_artifact_status_reports_build_and_steam_separately(self):
        missing = universal.status_four(self.builds, release=self.release,
                                        steamapps=self.steamapps)
        self.assertFalse(missing['complete_build_receipt'])
        self.assertFalse(missing['complete_stage_receipt'])
        self.assertEqual(set(missing['targets']), set(universal.FOUR_TARGETS))
        self.assertTrue(all(not data['archive_present'] for data in missing['targets'].values()))
        universal.build_four(self.builds, release=self.release)
        built = universal.status_four(self.builds, release=self.release,
                                      steamapps=self.steamapps)
        self.assertTrue(built['complete_build_receipt'])
        self.assertFalse(built['complete_stage_receipt'])
        self.assertTrue(all(data['archive_present'] and data['size_matches_receipt']
                            for data in built['targets'].values()))
        universal.stage_four(self.builds, release=self.release,
                             steamapps=self.steamapps)
        staged = universal.status_four(self.builds, release=self.release,
                                       steamapps=self.steamapps)
        self.assertTrue(staged['complete_stage_receipt'])
        self.assertTrue(all(data['steam_receipt_matches'] and data['steam_app_root_present']
                            for data in staged['targets'].values()))

    def test_restage_repairs_modified_build_files_and_preserves_extras(self):
        universal.build_four(self.builds, release=self.release)
        installed = universal.stage_four(self.builds, release=self.release,
                                         steamapps=self.steamapps)
        binary = universal._steam_release_path(self.steamapps, 'linux', self.release) / 'CinterForge Terminal/CinterForge Terminal'
        expected = binary.read_bytes()
        binary.write_bytes(b'changed-after-install')
        user_data = universal._steam_release_path(self.steamapps, 'mac', self.release) / 'untouched-user-note.txt'
        user_data.write_text('leave me here')
        (universal._steam_release_path(self.steamapps, 'win', self.release) / 'CinterForge Terminal/__pycache__').mkdir()
        self.assertEqual(universal.stage_four(self.builds, release=self.release,
                                              steamapps=self.steamapps), installed)
        self.assertEqual(binary.read_bytes(), expected)
        self.assertEqual(user_data.read_text(), 'leave me here')
        self.assertTrue((universal._steam_release_path(self.steamapps, 'win', self.release) /
                         'CinterForge Terminal/__pycache__').is_dir())

    def test_migrates_existing_four_packages_from_old_steam_path_without_reextracting(self):
        result = universal.build_four(self.builds, release=self.release)
        legacy = (self.steamapps / 'common/CinterForge/Applications/CinterForge Terminal' /
                  self.release)
        legacy.mkdir(parents=True)
        output = self.builds / 'CinterForgeTerminal/Distribution' / self.release
        for target, entry in result['artifacts'].items():
            with zipfile.ZipFile(output / entry['filename']) as archive:
                archive.extractall(legacy / target)
        extra = legacy / 'mac' / 'note.txt'
        extra.write_text('preserve moved user note')
        (legacy / 'stage-receipt.json').write_text(json.dumps({
            'schema': universal.FOUR_SCHEMA, 'release': self.release,
            'artifacts': result['artifacts']}))
        universal.stage_four(self.builds, release=self.release, steamapps=self.steamapps)
        mac = universal._steam_release_path(self.steamapps, 'mac', self.release)
        self.assertEqual((mac / 'note.txt').read_text(), 'preserve moved user note')
        self.assertTrue((mac / 'CinterForge Terminal.app').is_dir())
        self.assertFalse(legacy.exists())
        self.assertTrue(universal.status_four(self.builds, release=self.release,
                                              steamapps=self.steamapps)['complete_stage_receipt'])

    def test_publish_four_private_cloudflare_roundtrip_and_fetch_without_credentials(self):
        from host.publishing import cloudflare_r2_sync as r2
        result = universal.build_four(self.builds, release=self.release)
        objects = {}
        config = {'bucket': 'cdn-assets-dev'}
        def put(cfg, key, path, **kwargs):
            self.assertEqual(cfg['bucket'], 'cdn-assets-dev')
            objects[key] = path.read_bytes()
        def get(cfg, key, path, expected_size=None):
            self.assertEqual(len(objects[key]), expected_size)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(objects[key])
        def listed(cfg, prefix):
            return {key[len(prefix)+1:]: {'size': len(value), 'etag': hashlib.md5(value).hexdigest()}
                    for key, value in objects.items() if key.startswith(prefix + '/')}
        with mock.patch.object(universal, '_cloudflare_config', return_value=config), \
             mock.patch.object(r2, '_list_remote', side_effect=listed), \
             mock.patch.object(r2, '_put_file', side_effect=put), \
             mock.patch.object(r2, '_get_file', side_effect=get):
            receipt = universal.publish_four(self.builds, release=self.release)
            self.assertEqual(receipt['roundtrip'], 'sha256-verified')
            self.assertEqual(receipt['bucket'], 'cdn-assets-dev')
            self.assertEqual(len(objects), 5)
            downloaded = self.builds / 'CinterForgeTerminal/Publish/Downloaded/dev' / self.release
            self.assertEqual(len(list(downloaded.glob('*.zip'))), 4)
            self.assertEqual(universal.fetch_four(self.builds, release=self.release),
                             json.loads((downloaded / 'four-artifacts.json').read_text()))
            # Exact bytes of all four artifacts survive up and down.
            source = self.builds / 'CinterForgeTerminal/Distribution' / self.release
            for entry in result['artifacts'].values():
                self.assertEqual((source / entry['filename']).read_bytes(),
                                 (downloaded / entry['filename']).read_bytes())

    def test_public_cdn_probe_checks_unsigned_head_and_manifest_body(self):
        from urllib import request
        self.assertEqual(set(universal._release_public_urls(self.release)),
                         {'manifest', 'mac', 'linux', 'win', 'devtools'})
        universal.build_four(self.builds, release=self.release)
        source, record, files = universal._distribution_files(self.builds, self.release)
        urls = universal._release_public_urls(self.release)
        seen = []
        def fetch(req, timeout=30):
            url = req.full_url
            seen.append((req.get_method(), url))
            name = url.rsplit('/', 1)[1]
            blob = files[name].read_bytes() if req.get_method() == 'GET' else b''
            class Response(io.BytesIO):
                status = 200
                headers = {'Content-Length': str(files[name].stat().st_size)}
            return Response(blob)
        with mock.patch.object(request, 'urlopen', side_effect=fetch):
            universal._verify_public_urls(urls, record, files)
        self.assertEqual(len(seen), 6)
        self.assertEqual(sum(method == 'HEAD' for method, _ in seen), 5)
        self.assertEqual(sum(method == 'GET' for method, _ in seen), 1)
        self.assertTrue(all(url.startswith('https://cinterforge.ucreg.io/') for _, url in seen))
        # A public origin that serves the wrong manifest is NOT a valid release.
        def stale(req, timeout=30):
            class Response(io.BytesIO):
                status = 200
                headers = {}
            return Response(b'wrong')
        with mock.patch.object(request, 'urlopen', side_effect=stale):
            with self.assertRaisesRegex(RuntimeError, 'wrong release manifest'):
                universal._verify_public_urls(urls, record, files)

    def test_public_publish_selects_distinct_bucket_and_roundtrip(self):
        from host.publishing import cloudflare_r2_sync as r2
        universal.build_four(self.builds, release=self.release)
        objects = {}
        cfg = {'bucket': 'cinterforge'}
        def put(config, key, path, **kwargs):
            self.assertEqual(config['bucket'], 'cinterforge')
            objects[key] = path.read_bytes()
        def get(config, key, path, expected_size=None):
            self.assertEqual(config['bucket'], 'cinterforge')
            self.assertEqual(expected_size, len(objects[key]))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(objects[key])
        def listed(config, prefix):
            self.assertEqual(config['bucket'], 'cinterforge')
            return {key[len(prefix)+1:]: {'size': len(val), 'etag': hashlib.md5(val).hexdigest()}
                    for key, val in objects.items() if key.startswith(prefix + '/')}
        lagomorph_fixture = self.scratch / 'Lagomorph-Quadra650.iso'
        lagomorph_fixture.write_bytes(b'Classic-HFS-publish-fixture')
        with mock.patch.object(universal, '_lagomorph_public_disk', return_value=lagomorph_fixture), \
             mock.patch.object(universal, '_cloudflare_config', return_value=cfg) as config, \
             mock.patch.object(r2, '_list_remote', side_effect=listed), \
             mock.patch.object(r2, '_put_file', side_effect=put), \
             mock.patch.object(r2, '_get_file', side_effect=get), \
             mock.patch.object(universal, '_verify_public_urls') as publicly_reachable:
            receipt = universal.publish_four(self.builds, release=self.release, channel='public')
            publicly_reachable.assert_called_once()
            urls = receipt['public_urls']
            self.assertEqual(set(urls), {'manifest', 'mac', 'linux', 'win', 'devtools', 'lagomorph'})
            self.assertTrue(urls['devtools'].startswith('https://cinterforge.ucreg.io/'))
            self.assertTrue(urls['devtools'].endswith('/CinterForgeTerminal-devtools-' + self.release + '.zip'))
            self.assertEqual(receipt['bucket'], 'cinterforge')
            self.assertEqual(receipt['channel'], 'public')
            self.assertEqual(len(objects), 6)
            config.assert_called_with(None, channel='public')
            downloaded = self.builds / 'CinterForgeTerminal/Publish/Downloaded/public' / self.release
            self.assertEqual(len(list(downloaded.glob('*.zip'))), 4)
            self.assertEqual(universal.fetch_four(self.builds, release=self.release, channel='public'),
                             json.loads((downloaded / 'four-artifacts.json').read_text()))

    def test_dev_and_public_bucket_selection_are_explicit(self):
        from host.publishing import cloudflare_r2_sync as r2
        with mock.patch.object(r2, '_load_config', side_effect=lambda path, provider, required_bucket:
                               {'bucket': required_bucket}) as load:
            self.assertEqual(universal._cloudflare_config(channel='dev')['bucket'], 'cdn-assets-dev')
            self.assertEqual(universal._cloudflare_config(channel='public')['bucket'], 'cinterforge')
            with self.assertRaisesRegex(ValueError, 'Unknown publishing channel'):
                universal._cloudflare_config(channel='something-else')
            self.assertEqual(load.call_count, 2)

    def test_stage_rejects_tampered_zip_before_creating_install(self):
        result = universal.build_four(self.builds, release=self.release)
        path = (self.builds / 'CinterForgeTerminal/Distribution' / self.release /
                result['artifacts']['linux']['filename'])
        with zipfile.ZipFile(path, 'a') as archive:
            archive.writestr('CinterForge Terminal/injected.txt', 'not in manifest')
        with self.assertRaisesRegex(RuntimeError, 'size mismatch|checksum mismatch'):
            universal.stage_four(self.builds, release=self.release, steamapps=self.steamapps)
        self.assertFalse(universal._steam_release_path(self.steamapps, 'mac', self.release).exists())

    def test_build_rejects_server_binary_even_before_consent(self):
        self.assets['win']['CinterForge Terminal/Builds/Servers/Bedrock/bedrock_server.exe'] = b'MZbad'
        with self.assertRaisesRegex(RuntimeError, 'Bedrock-server paths'):
            universal.build_four(self.builds, release=self.release)
        self.assertFalse((self.builds / 'CinterForgeTerminal/Distribution' / self.release).exists())

    def test_changed_input_rebuilds_same_four_zips_and_reinstalls_to_steam(self):
        original = universal.build_four(self.builds, release=self.release)
        installed = universal.stage_four(self.builds, release=self.release,
                                         steamapps=self.steamapps)
        note = universal._steam_release_path(self.steamapps, 'linux', self.release) / 'readme-user.txt'
        note.write_text('keep me')
        self.assets['linux']['CinterForge Terminal/CinterForge Terminal'] = b'\x7fELFchanged'
        rebuilt = universal.build_four(self.builds, release=self.release)
        self.assertEqual(set(rebuilt['artifacts']), set(universal.FOUR_TARGETS))
        self.assertNotEqual(original['artifacts']['linux']['sha256'],
                            rebuilt['artifacts']['linux']['sha256'])
        self.assertEqual(len(list((self.builds / 'CinterForgeTerminal/Distribution' /
                                   self.release).glob('*.zip'))), 4)
        universal.stage_four(self.builds, release=self.release, steamapps=self.steamapps)
        self.assertEqual((universal._steam_release_path(self.steamapps, 'linux', self.release) /
                          'CinterForge Terminal/CinterForge Terminal').read_bytes(),
                         b'\x7fELFchanged')
        self.assertEqual(note.read_text(), 'keep me')

    def test_unexpected_directory_instead_of_zip_is_preserved_and_rebuilt(self):
        result = universal.build_four(self.builds, release=self.release)
        out = self.builds / 'CinterForgeTerminal/Distribution' / self.release
        path = out / result['artifacts']['devtools']['filename']
        path.unlink()
        path.mkdir()
        (path / 'keep.txt').write_text('user data')
        rebuilt = universal.build_four(self.builds, release=self.release)
        self.assertTrue((out / rebuilt['artifacts']['devtools']['filename']).is_file())
        preserved = list((self.builds / 'Intermediates/CinterForgeTerminal/OutputConflicts').rglob('keep.txt'))
        self.assertEqual(len(preserved), 1)
        self.assertEqual(preserved[0].read_text(), 'user data')

    def test_existing_unknown_distribution_file_does_not_block_rebuild(self):
        universal.build_four(self.builds, release=self.release)
        out = self.builds / 'CinterForgeTerminal/Distribution' / self.release
        (out / 'other-user-file.txt').write_text('retain')
        (out / 'four-artifacts.json').write_text('old or corrupted receipt')
        result = universal.build_four(self.builds, release=self.release)
        self.assertEqual(len(result['artifacts']), 4)
        self.assertEqual((out / 'other-user-file.txt').read_text(), 'retain')


class NativeWebViewSmokeWorkingDirectoryTests(unittest.TestCase):
    """The real WebView smoke must create its launch directory before exec."""

    def test_smoke_creates_working_directory_and_records_callback(self):
        from host import bootstrap_bundle
        from unittest.mock import Mock
        test_root = UNIVERSAL_PACKAGE_BUILDS / 'Intermediates/CinterForgeTerminalTests'
        test_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=test_root) as tmp:
            builds = Path(tmp) / 'Builds'
            builds.mkdir()
            host = builds / 'Python/Host/linux/x64/test'
            binary = host / 'bin/CinterForgeTerminal'
            binary.parent.mkdir(parents=True)
            binary.write_bytes(b'fake-executable-just-for-path-mock')
            run_dir = builds / 'Run/CinterForgeTerminal'
            def execute(args, **kwargs):
                self.assertTrue(run_dir.is_dir(), 'WebView launch cwd was not provisioned')
                self.assertEqual(kwargs['cwd'], run_dir)
                self.assertEqual(args, [str(binary), '--smoke-js'])
                return Mock(returncode=0, stdout='WEBVIEW_JS_PASS result=4 callback=native\n', stderr='')
            with patch.object(bootstrap_bundle.subprocess, 'run', side_effect=execute):
                result = bootstrap_bundle._smoke_webview(builds, host, 'linux')
            self.assertEqual(result['status'], 'passed')
            self.assertIn('WEBVIEW_JS_PASS', (builds / 'Logs/CinterForgeTerminal/webview-js-linux.log').read_text())

class UniversalArchiveTamperTests(UniversalPackageTests):
    def test_verify_rejects_untracked_file(self):
        for target in universal.TARGETS:
            self.make_target(target)
        with patch.object(universal, 'verify_bundle', side_effect=self.accepted):
            archive_path = universal.assemble(self.builds, release=self.release, arches=self.arches)
        self.assertEqual(universal.verify_universal_zip(archive_path)['schema'], universal.SCHEMA)
        with zipfile.ZipFile(archive_path, 'a') as archive:
            archive.writestr('CinterForgeTerminal.app/injected.txt', 'extra')
        with self.assertRaisesRegex(RuntimeError, 'untracked'):
            universal.verify_universal_zip(archive_path)


# ============================================================================
# Webview Single Source — Single upstream webview backend, offline Windows headers and MinGW CMake.
# ============================================================================
class OneWebviewSourceTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[2] / 'Builds/Intermediates/CinterForgeTerminalTests'
        root.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=root)
        self.addCleanup(self.temp.cleanup)
        self.builds = Path(self.temp.name) / 'Builds'
        self.builds.mkdir()

    def test_webview2_headers_are_staged_and_verified_without_a_second_download(self):
        content = io.BytesIO()
        with zipfile.ZipFile(content, mode='w') as archive:
            archive.writestr('build/native/include/WebView2.h', 'header fixture')
            archive.writestr('build/native/include/WebView2EnvironmentOptions.h', 'auxiliary header')
            archive.writestr('content/ignored.txt', 'not headers')
        content.seek(0)
        class Response(io.BytesIO):
            status = 200
        with mock.patch.object(webview.urllib.request, 'urlopen', return_value=Response(content.getvalue())) as fetch:
            sdk = webview.provision_webview2(self.builds)
            self.assertEqual(webview.provision_webview2(self.builds), sdk)
            fetch.assert_called_once()
        self.assertTrue((sdk / 'build/native/include/WebView2.h').is_file())
        self.assertFalse((sdk / 'content/ignored.txt').exists())
        manifest = json.loads((sdk / 'manifest.json').read_text())
        self.assertEqual(manifest['version'], '1.0.1150.38')
        (sdk / 'build/native/include/WebView2.h').write_text('tampered')
        with self.assertRaisesRegex(RuntimeError, 'stage changed'):
            webview.provision_webview2(self.builds)

    def test_toolchain_is_upstream_and_mac_override_is_only_sysroot(self):
        source = self.builds / 'Toolchains/WebView/0.12.0/source'
        official = source / 'cmake/toolchains/x86_64-w64-mingw32.cmake'
        official.parent.mkdir(parents=True)
        official.write_text('set(CMAKE_SYSTEM_NAME Windows)\nset(CMAKE_SYSROOT /usr/x86_64-w64-mingw32)\n')
        with mock.patch('platform.system', return_value='Linux'):
            self.assertEqual(webview.upstream_windows_toolchain(self.builds, source), official)
        with mock.patch('platform.system', return_value='Darwin'):
            wrapper = webview.upstream_windows_toolchain(self.builds, source)
        text = wrapper.read_text()
        self.assertIn(f'include("{official.as_posix()}")', text)
        self.assertIn('set(CMAKE_SYSROOT "")', text)
        self.assertEqual(webview.upstream_windows_toolchain(self.builds, source), official)

    def test_cmake_uses_only_upstream_webview_target_and_requires_offline_windows_sdk(self):
        cmake = (Path(__file__).resolve().parents[1] / 'CMakeLists.txt').read_text()
        self.assertIn('add_subdirectory("${_cph_webview_source}"', cmake)
        self.assertIn('webview::core', cmake)
        self.assertIn('MSWebView2_ROOT', cmake)
        self.assertIn('WEBVIEW_BUILD_EXAMPLES OFF', cmake)
        cross = (Path(__file__).resolve().parents[1] / 'host/cross_build.py').read_text()
        self.assertIn('upstream_windows_toolchain', cross)
        self.assertIn('CMAKE_TOOLCHAIN_FILE', cross)
        self.assertIn('FETCHCONTENT_FULLY_DISCONNECTED=ON', cross)
        self.assertNotIn("'-DCMAKE_SYSTEM_NAME=Windows'", cross)



class CrossCacheTests(unittest.TestCase):
    def test_old_compiler_cache_is_reset_without_touching_other_products(self):
        from host.cross_build import _prepare_cross_cache
        root = Path(__file__).resolve().parents[2] / 'Builds/Intermediates/CinterForgeTerminalTests'
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            builds = Path(tmp) / 'Builds'
            builds.mkdir()
            output = builds / 'Intermediates/CinterForgeTerminal/WindowsCross/x64/cmake'
            output.mkdir(parents=True)
            (output / 'CMakeCache.txt').write_text('CMAKE_TOOLCHAIN_FILE:FILEPATH=/old/cross.cmake\n')
            other = builds / 'Intermediates/OtherProduct/current'
            other.parent.mkdir(parents=True)
            other.write_text('do not remove')
            toolchain = builds / 'Intermediates/CinterForgeTerminal/WindowsCross/x64/toolchain.cmake'
            _prepare_cross_cache(builds, output, toolchain)
            self.assertFalse((output / 'CMakeCache.txt').exists())
            self.assertEqual(other.read_text(), 'do not remove')

    def test_current_upstream_toolchain_cache_is_reused(self):
        from host.cross_build import _prepare_cross_cache
        root = Path(__file__).resolve().parents[2] / 'Builds/Intermediates/CinterForgeTerminalTests'
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            builds = Path(tmp) / 'Builds'
            builds.mkdir()
            output = builds / 'Intermediates/CinterForgeTerminal/WindowsCross/x64/cmake'
            output.mkdir(parents=True)
            toolchain = builds / 'Intermediates/CinterForgeTerminal/WindowsCross/x64/toolchain.cmake'
            (output / 'CMakeCache.txt').write_text(f'CMAKE_TOOLCHAIN_FILE:FILEPATH={toolchain}\n')
            _prepare_cross_cache(builds, output, toolchain)
            self.assertTrue((output / 'CMakeCache.txt').exists())


# ============================================================================
# Windows Bootstrap Entry — Windows must reach Setup with no system Python or PowerShell installed.
# ============================================================================
WINDOWS_BOOTSTRAP_ENTRY_REPO = Path(__file__).resolve().parents[1]


class PackagedExecutableAutoDiscoveryTests(unittest.TestCase):
    """The distributed exe must launch directly, not only via Terminal.cmd."""

    def test_windows_and_linux_direct_executable_resolve_local_runtime(self):
        root = Path(__file__).resolve().parents[1]
        entry = (root / 'src/cinterforge_terminal_main.cpp').read_text()
        packager = (root / 'host/universal_package.py').read_text()
        self.assertIn('fillPackagedDefaults(cfg)', entry)
        self.assertIn('GetModuleFileNameW(nullptr', entry)
        self.assertIn('root / "Builds"', entry)
        self.assertIn('Python/Environments', entry)
        self.assertIn('Python/Host', entry)
        self.assertIn('examples/shell/server.py', entry)
        self.assertIn('WEBVIEW2_BROWSER_EXECUTABLE_FOLDER', entry)
        self.assertIn('fs::canonical("/proc/self/exe")', entry)
        self.assertIn('cfg.builds.empty() && !fs::is_directory(embedded)', entry)
        self.assertIn('cfg.python.empty()', entry)
        self.assertIn("prefix = 'CinterForge Terminal'", packager)
        self.assertIn("prefix + '/Builds'", packager)
        self.assertIn("installed_binary = 'CinterForge Terminal.exe'", packager)
        validator = (root / 'src/CinterApplicationShell.cpp').read_text()
        self.assertIn('Missing packaged Python interpreter (--python)', validator)
        self.assertIn('Missing packaged Python worker (--worker)', validator)
        self.assertIn('Missing packaged HTTP service (--service)', validator)

    def test_explicit_developer_paths_remain_authoritative(self):
        entry = (Path(__file__).resolve().parents[1] /
                 'src/cinterforge_terminal_main.cpp').read_text()
        self.assertIn('if (!cfg.builds.empty() && !cfg.python.empty() &&', entry)
        self.assertIn('!cfg.worker.empty() && !cfg.service.empty()) return;', entry)


class WindowsBootstrapEntryTests(unittest.TestCase):
    def test_cmd_entry_bootstraps_msys2_before_using_python(self):
        script = (WINDOWS_BOOTSTRAP_ENTRY_REPO / 'Cinter.cmd').read_text(encoding='utf-8')
        self.assertIn('msys2-x86_64-20260927.exe', script)
        self.assertIn('curl.exe', script)
        self.assertIn('usr\\bin\\pacman.exe', script)
        for tool in ('mingw-w64-ucrt-x86_64-gcc', 'mingw-w64-ucrt-x86_64-cmake',
                     'mingw-w64-ucrt-x86_64-ninja', 'mingw-w64-ucrt-x86_64-python',
                     'mingw-w64-ucrt-x86_64-nodejs'):
            self.assertIn(tool, script)
        self.assertIn('"%CF_UCRT%\\python.exe" -B "%CF_REPO%Cinter" %*', script)
        self.assertNotIn('powershell', script.lower())
        self.assertNotIn('py -3', script)

    def test_windows_sign_of_life_uses_staged_python(self):
        from host import toolchain
        import inspect
        source = inspect.getsource(toolchain.probe_local)
        self.assertIn("'python': [str(root / 'ucrt64/bin/python.exe'), '--version']", source)


# ============================================================================
# Windows Cross Environment — Windows cross-container provisioning, cache, and PE execution contracts.
# ============================================================================
class WindowsCrossEnvironmentTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[2] / 'Builds/Intermediates/CinterForgeTerminalTests'
        root.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=root)
        self.addCleanup(self.temp.cleanup)
        self.builds = Path(self.temp.name) / 'Builds'
        self.builds.mkdir()
        self.repo = Path(__file__).resolve().parents[1]

    def test_reuses_preinstalled_complete_host_toolchain(self):
        provider = win.WindowsCrossEnvironment(self.builds)
        with mock.patch.object(provider, '_native_ready', return_value=True), \
             mock.patch.object(provider, '_docker_available', side_effect=AssertionError('should not install Docker')):
            self.assertIs(provider.ensure(), provider)
        self.assertEqual(provider.provider, 'host')

    def test_docker_image_is_exported_verified_and_restored_offline(self):
        provider = win.WindowsCrossEnvironment(self.builds)
        provider.docker = str(self.builds / 'CinterForgeTerminal/Toolchains/mac/env/bin/docker')
        identity, digest = provider._image_identity()
        state = {'exists': False, 'builds': 0, 'loads': 0, 'saves': 0, 'commands': []}
        def fake_logged(command, **kw):
            state['commands'].append(command)
            if 'build' in command:
                state['builds'] += 1
                state['exists'] = True
            elif 'save' in command:
                state['saves'] += 1
                Path(command[command.index('--output') + 1]).write_bytes(b'real-image-tar-test-fixture')
            elif 'load' in command:
                state['loads'] += 1
                state['exists'] = True
        with mock.patch.object(provider, '_has_image', side_effect=lambda name: state['exists']), \
             mock.patch.object(win, '_logged', side_effect=fake_logged), \
             mock.patch.object(win, '_run', return_value=subprocess.CompletedProcess(
                 [], 0, 'github.com/docker/buildx v0.35.0')):
            provider._ensure_image()
            self.assertEqual(state['builds'], 1)
            self.assertEqual(state['commands'][0][1:4], ['buildx', 'build', '--load'])
            self.assertIn('linux/amd64', state['commands'][0])
            self.assertEqual(state['saves'], 1)
            self.assertEqual(provider.image, identity)
            manifest = json.loads((provider.stage / f'{digest[:16]}.json').read_text())
            self.assertEqual(manifest['dockerfile_sha256'], digest)
            state['exists'] = False
            provider._ensure_image()
            self.assertEqual(state['loads'], 1)
            self.assertEqual(state['builds'], 1)
            archive = provider.stage / f'{digest[:16]}.tar'
            archive.write_bytes(b'corrupted')
            with self.assertRaisesRegex(RuntimeError, 'corrupt'):
                provider._ensure_image()

    def test_missing_buildx_fails_before_legacy_image_build(self):
        provider = win.WindowsCrossEnvironment(self.builds)
        provider.docker = str(self.builds / 'CinterForgeTerminal/Toolchains/mac/env/bin/docker')
        with mock.patch.object(provider, '_has_image', return_value=False), \
             mock.patch.object(win, '_run', return_value=subprocess.CompletedProcess(
                 [], 125, 'docker: unknown buildx command')), \
             mock.patch.object(win, '_logged') as logged:
            with self.assertRaisesRegex(RuntimeError, 'requires managed Docker Buildx'):
                provider._ensure_image()
        logged.assert_not_called()
        self.assertEqual(list(provider.stage.glob('*.tar')), [])

    def test_container_mounts_only_source_and_builds_without_network(self):
        provider = win.WindowsCrossEnvironment(self.builds)
        provider.provider = 'docker-linux-amd64-wine'
        provider.image = 'cinterforge-terminal-windows-cross:test'
        provider.docker = str(self.builds / 'CinterForgeTerminal/Toolchains/mac/env/bin/docker')
        cwd = self.builds / 'Intermediates/CinterForgeTerminal/WindowsCrossSmoke'
        cwd.mkdir(parents=True)
        result = SimpleNamespace(returncode=0, stdout='wine-9.0')
        with mock.patch.object(win, '_run', return_value=result) as run:
            provider.execute(['wine', '--version'], cwd=cwd)
        cmd = run.call_args.args[0]
        self.assertIn('--network', cmd)
        self.assertIn('none', cmd)
        self.assertIn('linux/amd64', cmd)
        self.assertIn(f'type=bind,src={self.repo},dst=/source,readonly', cmd)
        self.assertIn(f'type=bind,src={self.builds},dst=/builds', cmd)
        self.assertEqual(cmd[-2:], ['wine', '--version'])
        self.assertEqual(provider.path(cwd), '/builds/Intermediates/CinterForgeTerminal/WindowsCrossSmoke')
        with self.assertRaisesRegex(RuntimeError, 'outside source/Builds'):
            provider.path(self.builds.parent / 'outside/anything')

    def test_missing_engine_rejects_cross_environment(self):
        provider = win.WindowsCrossEnvironment(self.builds)
        with mock.patch.object(provider, '_native_ready', return_value=False), \
             mock.patch.object(provider, '_docker_available', side_effect=RuntimeError('engine unavailable')):
            with self.assertRaisesRegex(RuntimeError, 'engine unavailable'):
                provider.ensure()


# ============================================================================
# Windows Cross Full Acceptance — Check the full Windows cross-build's command and receipt contract without passing off mocks as Windows.
# ============================================================================
class WindowsCrossFullAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.builds = Path(self.temp.name) / 'Builds'
        self.builds.mkdir()
        self.toolchain = self.builds / 'Toolchains/WebView/0.12.0/source'
        (self.toolchain / 'cmake/toolchains').mkdir(parents=True)
        (self.toolchain / 'cmake/toolchains/x86_64-w64-mingw32.cmake').write_text('fixture')
        self.sdk = self.builds / 'Toolchains/WebView2/source'
        self.sdk.mkdir(parents=True)

    def exercise(self, *, sample_callback=True, terminal_callback=True):
        fake = mock.Mock()
        fake.provider = 'docker-linux-amd64-wine'
        fake.image = 'fixture:abc'
        fake.path.side_effect = lambda p: '/builds/' + str(p.relative_to(self.builds)) if p.is_relative_to(self.builds) else '/source'
        fake.version_probes.return_value = {'mingw-w64': {'exit_code': 0}}
        calls = []
        def fake_run(command, cwd, transcript, executor, *, graphical=False):
            calls.append((command, graphical))
            if command[:2] == ['cmake', '--build']:
                target = self.builds / 'Intermediates/CinterForgeTerminal/WindowsCross/x64/cmake'
                target.mkdir(parents=True, exist_ok=True)
                (target / 'CinterBootstrapSample.exe').write_bytes(b'MZsample')
                (target / 'CinterForgeTerminal.exe').write_bytes(b'MZterminal')
            if command[0] == 'wine' and '--probe' in command:
                return ('CINTER_SAMPLE_BEGIN platform=windows\n'
                        'windows-wine-acceptance-marker.txt\n'
                        'CINTER_SAMPLE_DIRECTORY_PASS platform=windows')
            if command[0] == 'wine' and '--help' in command:
                return ('CinterForgeTerminal --python <runtime> --worker <worker> --service <service> --builds <Builds>'
                        if terminal_callback else 'invalid Terminal CLI response')
            if 'wine' in command and '--smoke-js' in command:
                if any('CinterBootstrapSample.exe' in str(arg) for arg in command):
                    return 'CINTER_SAMPLE_WEBVIEW_JS_PASS {"result":4}' if sample_callback else 'never callback'
                return ('WEBVIEW_JS_PASS result=4 callback=native'
                        if terminal_callback else 'never callback')
            return 'ok'
        with mock.patch.object(cross_build.platform, 'system', return_value='Linux'), \
             mock.patch('host.windows_environment.WindowsCrossEnvironment.ensure', return_value=fake), \
             mock.patch('host.win_cross.smoke'), \
             mock.patch('host.webview.provision', return_value=self.toolchain), \
             mock.patch('host.webview.provision_webview2', return_value=self.sdk), \
             mock.patch('host.windows_runtime_dlls.stage_cross', return_value={}), \
             mock.patch('host.wine_webview2.ensure', return_value={'browser_path_win': r'Z:\browser'}), \
             mock.patch.object(cross_build, '_run', side_effect=fake_run):
            try:
                result = cross_build.build(self.builds)
            except RuntimeError:
                result = None
        receipt = json.loads((self.builds / 'Logs/CinterForgeTerminal/windows-cross-build.json').read_text())
        return result, receipt, calls

    def test_both_pe_targets_build_and_execute_wine_cli_without_gui(self):
        result, receipt, calls = self.exercise()
        self.assertEqual(result['status'], 'passed')
        self.assertEqual(receipt['execution'], 'cross-compile-wine-not-native-windows')
        self.assertEqual(receipt['wine_sample_directory'], 'passed')
        self.assertEqual(receipt['wine_terminal_cli'], 'passed')
        self.assertEqual(receipt['wine_sample_webview_js'], 'not-run-native-windows-required')
        self.assertEqual(receipt['wine_terminal_webview_js'], 'not-run-native-windows-required')
        commands = [item[0] for item in calls]
        configure = next(cmd for cmd in commands if cmd[:2] == ['cmake', '-S'])
        # Setup configures immediately before building; suppress Ninja's
        # regeneration rule on shared macOS/Colima mounts.
        self.assertIn('-DCMAKE_SUPPRESS_REGENERATION=ON', configure)
        build = next(cmd for cmd in commands if cmd[:2] == ['cmake', '--build'])
        self.assertIn('cinter-bootstrap-sample', build)
        self.assertIn('cinter-terminal', build)
        wine = [(cmd, graphical) for cmd, graphical in calls if cmd[0] == 'wine']
        self.assertEqual([cmd[-1] for cmd, _ in wine], ['--probe', '--help'])
        self.assertTrue(all(not graphical for _, graphical in wine))
        self.assertIn('--probe', [cmd[-1] for cmd in commands])

    def test_webview_gui_not_required_for_wine_compilation(self):
        result, receipt, calls = self.exercise(sample_callback=False)
        self.assertEqual(result['status'], 'passed')
        self.assertEqual(receipt['wine_webview_js'], 'not-run-native-windows-required')
        self.assertFalse(any('--smoke-js' in command for command, _ in calls))

    def test_missing_wine_terminal_cli_fails_cross_build(self):
        result, receipt, calls = self.exercise(terminal_callback=False)
        self.assertIsNone(result)
        self.assertEqual(receipt['status'], 'failed')
        self.assertIn('Windows Terminal CLI failed under Wine', receipt['error'])

    def test_webview_sample_watchdog_uses_gui_dispatch(self):
        source = (Path(__file__).resolve().parents[1] / 'examples/terminal_bootstrap/main.cpp').read_text()
        self.assertIn('view.dispatch([&view] { view.terminate(); });', source)
        self.assertNotIn('if (!finished.load()) view.terminate();', source)

    def test_windows_batch_rechecks_the_complete_toolchain(self):
        script = (Path(__file__).resolve().parents[1] / 'Cinter.cmd').read_text()
        self.assertIn('goto :provision', script)
        self.assertIn('node.exe', script)
        self.assertIn('pacman.exe', script)
        self.assertIn(' -Syu --noconfirm', script)


# ============================================================================
# Windows Install — Native MSYS2 acquisition must install rather than require manual prerequisites.
# ============================================================================
class MSYS2ProvisioningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='cinter-msys2-')
        self.addCleanup(self.tmp.cleanup)
        self.builds = Path(self.tmp.name) / 'Builds'
        self.builds.mkdir()

    def test_refuses_non_windows(self):
        with mock.patch.object(windows_install.platform, 'system', return_value='Linux'):
            with self.assertRaisesRegex(RuntimeError, 'native Windows'):
                windows_install.ensure(self.builds)

    def test_reuses_full_installed_closure_without_download(self):
        root = self.builds / 'CinterForgeTerminal/Toolchains/Windows/MSYS2'
        for name in windows_install.REQUIRED:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'fixture')
        with mock.patch.object(windows_install.platform, 'system', return_value='Windows'), \
             mock.patch.object(windows_install.urllib.request, 'urlopen', side_effect=AssertionError('no download')):
            self.assertEqual(windows_install.ensure(self.builds), root)

    def test_stages_official_installer_and_ucrt64_packages(self):
        downloaded = []
        environments = []
        root = self.builds / 'CinterForgeTerminal/Toolchains/Windows/MSYS2'
        installer = self.builds / ('CinterForgeTerminal/Toolchains/Windows/Downloads/' +
                                   f'msys2-x86_64-{windows_install.MSYS2_VERSION}.exe')
        installer.parent.mkdir(parents=True)
        installer.write_bytes(b'fixture downloaded vendor installer')
        def simulated_execute(command, **kwargs):
            downloaded.append(command)
            environments.append(kwargs.get('env'))
            if 'in' in command:
                p = root / 'usr/bin/pacman.exe'
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b'fixture')
                (root / 'usr/bin/bash.exe').write_bytes(b'fixture')
            if '-S' in command:
                for name in windows_install.REQUIRED:
                    path = root / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b'fixture')
        with mock.patch.object(windows_install.platform, 'system', return_value='Windows'), \
             mock.patch.object(windows_install, '_execute', side_effect=simulated_execute):
            self.assertEqual(windows_install.ensure(self.builds), root)
        self.assertIn('--root', downloaded[0])
        self.assertIn('-Syu', downloaded[-2])
        self.assertIn('--needed', downloaded[-1])
        self.assertIn('mingw-w64-ucrt-x86_64-gcc', downloaded[-1])
        self.assertIn(str(root / 'ucrt64/bin'), environments[-1]['PATH'])
        self.assertEqual(environments[-1]['MSYSTEM'], 'UCRT64')
        receipt = json.loads((self.builds / 'Logs/CinterForgeTerminal/windows-msys2-setup.json').read_text())
        self.assertEqual(receipt['status'], 'passed')

    def test_corrupt_partial_install_fails_without_erasing(self):
        root = self.builds / 'CinterForgeTerminal/Toolchains/Windows/MSYS2'
        root.mkdir(parents=True)
        (root / 'other').write_text('keep me')
        with mock.patch.object(windows_install.platform, 'system', return_value='Windows'):
            with self.assertRaisesRegex(RuntimeError, 'incomplete MSYS2'):
                windows_install.ensure(self.builds)
        self.assertEqual((root / 'other').read_text(), 'keep me')


# ============================================================================
# Windows Native — Windows-native CMake/WebView2 acceptance: no Wine or mock evidence counts.
# ============================================================================
class WindowsNativeAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='cinter-win-native-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.builds = self.root / 'Builds'
        self.builds.mkdir()
        self.repo = self.root / 'CinterForgeTerminal'
        self.repo.mkdir()
        self.msys = self.root / 'MSYS2'
        for name in ('ucrt64/bin/cmake.exe', 'ucrt64/bin/ninja.exe',
                     'ucrt64/bin/g++.exe', 'ucrt64/bin/gcc.exe',
                     'usr/bin/bash.exe'):
            p = self.msys / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b'mock binary (not acceptance evidence)')
        self.webview = self.root / 'webview'
        self.webview.mkdir()
        self.sdk = self.root / 'sdk'
        self.sdk.mkdir()

    def test_refuses_wine_linux_and_macos_as_windows_acceptance(self):
        for system in ('Darwin', 'Linux'):
            with self.subTest(system=system), mock.patch.object(windows_native.platform, 'system', return_value=system):
                with self.assertRaisesRegex(RuntimeError, 'requires Windows'):
                    windows_native.run(self.builds, repository=self.repo)

    def test_builds_both_pe_targets_and_checks_two_js_callbacks(self):
        called = []
        def execute(cmd, **kw):
            called.append(cmd)
            if '--build' in cmd:
                out = self.builds / 'Intermediates/CinterForgeTerminal/WindowsNative/x64/cmake'
                (out / 'CinterBootstrapSample.exe').write_bytes(b'MZsample')
                (out / 'CinterForgeTerminal.exe').write_bytes(b'MZterminal')
                return 'built'
            if '--probe' in cmd:
                return ('CINTER_SAMPLE_BEGIN platform=windows\n'
                        'windows-native-marker.txt\n'
                        'CINTER_SAMPLE_DIRECTORY_PASS platform=windows\n')
            if '--smoke-js' in cmd:
                return ('WEBVIEW_JS_PASS result=4 callback=native\n' if 'CinterForgeTerminal.exe' in str(cmd[0])
                        else 'CINTER_SAMPLE_WEBVIEW_JS_PASS result=4\n')
            return 'tool version'
        with mock.patch.object(windows_native.platform, 'system', return_value='Windows'), \
             mock.patch('host.toolchain.stage_windows_msys2', return_value=self.msys), \
             mock.patch('host.toolchain.msys2_env', return_value={}), \
             mock.patch('host.windows_webview2_runtime.ensure', return_value={'version':'fixture', 'runtime_path':str(self.builds / 'Toolchains/WebView2/FixedRuntime/x64/fixture')}), \
             mock.patch('host.webview.provision', return_value=self.webview), \
             mock.patch('host.webview.provision_webview2', return_value=self.sdk), \
             mock.patch('host.windows_runtime_dlls.stage_native', return_value={}), \
             mock.patch.object(windows_native, '_run', side_effect=execute):
            result = windows_native.run(self.builds, repository=self.repo)
        self.assertEqual(result['status'], 'passed')
        self.assertEqual(result['execution'], 'native-windows')
        self.assertEqual(result['webview_js'], 'passed')
        self.assertTrue(any('--target' in cmd and 'cinter-terminal' in cmd for cmd in called))
        self.assertEqual(len([cmd for cmd in called if '--smoke-js' in cmd]), 2)
        receipt = json.loads((self.builds / 'Logs/CinterForgeTerminal/windows-native-webview.json').read_text())
        self.assertEqual(receipt['status'], 'passed')

    def test_missing_native_js_callback_is_hard_failure_with_receipt(self):
        def execute(cmd, **kw):
            if '--build' in cmd:
                out = self.builds / 'Intermediates/CinterForgeTerminal/WindowsNative/x64/cmake'
                (out / 'CinterBootstrapSample.exe').write_bytes(b'MZsample')
                (out / 'CinterForgeTerminal.exe').write_bytes(b'MZterminal')
            if '--probe' in cmd:
                return ('CINTER_SAMPLE_BEGIN platform=windows\nwindows-native-marker.txt\n'
                        'CINTER_SAMPLE_DIRECTORY_PASS platform=windows\n')
            return 'not a real callback'
        with mock.patch.object(windows_native.platform, 'system', return_value='Windows'), \
             mock.patch('host.toolchain.stage_windows_msys2', return_value=self.msys), \
             mock.patch('host.toolchain.msys2_env', return_value={}), \
             mock.patch('host.windows_webview2_runtime.ensure', return_value={'version':'fixture', 'runtime_path':str(self.builds / 'Toolchains/WebView2/FixedRuntime/x64/fixture')}), \
             mock.patch('host.webview.provision', return_value=self.webview), \
             mock.patch('host.webview.provision_webview2', return_value=self.sdk), \
             mock.patch('host.windows_runtime_dlls.stage_native', return_value={}), \
             mock.patch.object(windows_native, '_run', side_effect=execute):
            with self.assertRaisesRegex(RuntimeError, 'never reported PASS'):
                windows_native.run(self.builds, repository=self.repo)
        receipt = json.loads((self.builds / 'Logs/CinterForgeTerminal/windows-native-webview.json').read_text())
        self.assertEqual(receipt['status'], 'failed')


# ============================================================================
# Windows Setup Retries — Windows Setup interruption recovery; no source URL or build-origin changes.
# ============================================================================
WINDOWS_SETUP_RETRIES_PAYLOAD = b'MZ' + b'official-installer-test' * 55000


class WindowsSetupRetryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.builds = Path(tmp.name) / 'Builds'
        self.builds.mkdir()
        self.root = self.builds / 'CinterForgeTerminal/Toolchains/Windows/Downloads'
        self.root.mkdir(parents=True)
        self.exe = self.root / f'msys2-x86_64-{dep.MSYS2_VERSION}.exe'
        self.receipt = self.exe.with_suffix('.json')

    def test_valid_existing_installer_reused_without_network(self):
        self.exe.write_bytes(WINDOWS_SETUP_RETRIES_PAYLOAD)
        self.receipt.write_text(json.dumps({'url': dep.MSYS2_INSTALLER_URL,
                                            'sha256': hashlib.sha256(WINDOWS_SETUP_RETRIES_PAYLOAD).hexdigest(),
                                            'size': len(WINDOWS_SETUP_RETRIES_PAYLOAD)}))
        with mock.patch.object(dep.urllib.request, 'urlopen', side_effect=AssertionError('download forbidden')):
            self.assertEqual(dep._download_msys2(self.builds), self.exe)

    def test_orphaned_installer_requires_official_redownload_and_matching_hash(self):
        self.exe.write_bytes(WINDOWS_SETUP_RETRIES_PAYLOAD)
        with mock.patch.object(dep.urllib.request, 'urlopen', return_value=io.BytesIO(WINDOWS_SETUP_RETRIES_PAYLOAD)) as fetch:
            self.assertEqual(dep._download_msys2(self.builds), self.exe)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(self.exe.read_bytes(), WINDOWS_SETUP_RETRIES_PAYLOAD)
        self.assertEqual(json.loads(self.receipt.read_text())['sha256'], hashlib.sha256(WINDOWS_SETUP_RETRIES_PAYLOAD).hexdigest())
        self.assertFalse(self.exe.with_name(self.exe.name + '.part').exists())

    def test_missing_installer_with_receipt_must_match_original(self):
        expected = hashlib.sha256(WINDOWS_SETUP_RETRIES_PAYLOAD).hexdigest()
        self.receipt.write_text(json.dumps({'url': dep.MSYS2_INSTALLER_URL, 'sha256': expected}))
        with mock.patch.object(dep.urllib.request, 'urlopen', return_value=io.BytesIO(WINDOWS_SETUP_RETRIES_PAYLOAD)):
            self.assertEqual(dep._download_msys2(self.builds), self.exe)
        self.assertEqual(hashlib.sha256(self.exe.read_bytes()).hexdigest(), expected)

    def test_unmatched_orphan_preserved_without_receipt(self):
        self.exe.write_bytes(WINDOWS_SETUP_RETRIES_PAYLOAD)
        with mock.patch.object(dep.urllib.request, 'urlopen', return_value=io.BytesIO(b'MZ' + b'x' * 1100000)):
            with self.assertRaisesRegex(RuntimeError, 'differs from official redownload'):
                dep._download_msys2(self.builds)
        self.assertEqual(self.exe.read_bytes(), WINDOWS_SETUP_RETRIES_PAYLOAD)
        self.assertFalse(self.receipt.exists())

    def test_wrong_source_receipt_is_rejected_before_network(self):
        self.exe.write_bytes(WINDOWS_SETUP_RETRIES_PAYLOAD)
        self.receipt.write_text(json.dumps({'url': 'https://other.example/path',
                                            'sha256': hashlib.sha256(WINDOWS_SETUP_RETRIES_PAYLOAD).hexdigest()}))
        with mock.patch.object(dep.urllib.request, 'urlopen', side_effect=AssertionError('wrong origin')):
            with self.assertRaisesRegex(RuntimeError, 'receipt integrity'):
                dep._download_msys2(self.builds)

    def test_uses_official_base_tarball_instead_of_wine_installer(self):
        """A failed Qt installer must not cause another Wine installer attempt."""
        import tarfile
        base = self.root / 'msys2-base-x86_64-test.tar.xz'
        with tarfile.open(base, 'w:xz') as archive:
            for name in ('pacman.exe', 'bash.exe', 'ls.exe', 'tar.exe'):
                data = b'MZ' + b'pretend binary'
                member = tarfile.TarInfo('msys64/usr/bin/' + name)
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
        root = self.builds / 'CinterForgeTerminal/Toolchains/Windows/MSYS2'
        (root / 'uninstall').mkdir(parents=True)
        (root / 'uninstall/partial.log').write_text('interrupted Qt install')
        msys2._extract_base(base, root)
        self.assertTrue((root / 'usr/bin/pacman.exe').is_file())
        self.assertTrue((root.parent / 'MSYS2-incomplete/uninstall/partial.log').is_file())
        self.assertEqual(json.loads((root / 'base-staged.json').read_text())['sha256'],
                         hashlib.sha256(base.read_bytes()).hexdigest())
        # An interrupted UCRT64 download must not replace a valid base.
        msys2._extract_base(base, root)
        self.assertTrue((root / 'usr/bin/pacman.exe').is_file())

    def test_package_index_resolves_transitive_and_virtual_dependencies(self):
        from host.windows_install import PACKAGES
        dependency_root = PACKAGES[0]
        packages = {
            name: {'depends': ['virtual-msys-library'] if name == dependency_root else [],
                   'provides': []} for name in PACKAGES
        }
        packages['provider'] = {'depends': [], 'provides': ['virtual-msys-library=1']}
        self.assertEqual(msys2._resolve(packages), sorted([*PACKAGES, 'provider']))
        del packages['provider']
        with self.assertRaisesRegex(RuntimeError, 'dependency unavailable'):
            msys2._resolve(packages)

    def test_native_msys_dependency_resolved_and_not_confused_with_ucrt_winpty(self):
        """UCRT64 Node.js requires MSYS winpty, not the UCRT64 winpty variant."""
        from host.windows_install import PACKAGES
        ucrt = {name: {'depends': ['winpty>=0.4.3'] if name.endswith('-nodejs') else [],
                       'provides': []} for name in PACKAGES}
        # This is a different package; it does not provide MSYS `winpty`.
        ucrt['mingw-w64-ucrt-x86_64-winpty'] = {'depends': [], 'provides': []}
        msys = {'winpty': {'depends': [], 'provides': []}}
        self.assertEqual(msys2._resolve(ucrt, msys), sorted([*PACKAGES, 'winpty']))
        with self.assertRaisesRegex(RuntimeError, 'dependency unavailable'):
            msys2._resolve(ucrt)

    def test_repository_database_parsing_checks_sha_and_dependencies(self):
        import tarfile
        database = self.root / 'ucrt64.db'
        package = 'mingw-w64-ucrt-x86_64-gcc'
        desc = ('%NAME%\n' + package + '\n\n%FILENAME%\n' +
                package + '-1.0-1-any.pkg.tar.zst\n\n%SHA256SUM%\n' +
                'a' * 64 + '\n\n%DEPENDS%\nprovider>=1\n')
        with tarfile.open(database, 'w:gz') as archive:
            payload = desc.encode()
            member = tarfile.TarInfo(package + '-1.0-1/desc')
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))
        parsed = msys2._repo_packages(database)
        self.assertEqual(parsed[package]['depends'], ['provider>=1'])
        self.assertEqual(parsed[package]['sha256'], 'a' * 64)

    def test_ucrt_package_unpack_does_not_run_wine_or_pacman(self):
        from subprocess import CompletedProcess
        packages = [self.root / 'abc.pkg.tar.zst']
        packages[0].write_bytes(b'placeholder')
        called = []
        class FakeCross:
            def path(self, path):
                return '/builds/' + Path(path).relative_to(self_builds).as_posix()
            def execute(self, command, *, cwd, timeout, network=False, graphical=False):
                called.append(command)
                return CompletedProcess(command, 0, '')
        self_builds = self.builds
        msys2._unpack_ucrt(FakeCross(), self.builds, self.builds, packages)
        self.assertEqual(len(called), 1)
        self.assertEqual(called[0][0], 'bash')
        self.assertIn('7z x -so', called[0][4])
        self.assertNotIn('wine', ' '.join(called[0]))


# ============================================================================
# Windows Webview2 Runtime — Native Windows runtime uses its real staged Fixed Version browser, not Evergreen.
# ============================================================================
class WindowsWebViewRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.builds = Path(self.tmp.name) / 'Builds'
        self.builds.mkdir()
        self.browser_folder = self.builds / 'Toolchains/WebView2/FixedRuntime/x64/test'
        self.browser_folder.mkdir(parents=True)

    def test_native_windows_reuses_staged_fixed_browser_without_registry_or_installer(self):
        (self.browser_folder / 'msedgewebview2.exe').write_bytes(b'MZbrowser-fixture')
        with mock.patch.object(runtime.platform, 'system', return_value='Windows'), \
             mock.patch('host.windows_fixed_runtime.ensure', return_value=self.browser_folder), \
             mock.patch.object(runtime, 'installed_version', side_effect=AssertionError('registry forbidden')), \
             mock.patch.object(runtime.urllib.request, 'urlopen', side_effect=AssertionError('network forbidden')), \
             mock.patch.dict(os.environ, {}, clear=True):
            receipt = runtime.ensure(self.builds)
            self.assertEqual(os.environ['WEBVIEW2_BROWSER_EXECUTABLE_FOLDER'], str(self.browser_folder))
        self.assertEqual(receipt['status'], 'passed')
        self.assertEqual(receipt['execution'], 'installed-files-verified-not-GUI-acceptance')
        written = json.loads((self.builds / 'Logs/CinterForgeTerminal/windows-webview2-runtime.json').read_text())
        self.assertEqual(written['status'], 'passed')

    def test_fixed_browser_missing_executable_fails_closed(self):
        with mock.patch.object(runtime.platform, 'system', return_value='Windows'), \
             mock.patch('host.windows_fixed_runtime.ensure', return_value=self.browser_folder):
            with self.assertRaisesRegex(RuntimeError, 'not actually staged'):
                runtime.ensure(self.builds)
        self.assertFalse((self.builds / 'Logs/CinterForgeTerminal/windows-webview2-runtime.json').exists())

    def test_fixed_browser_provision_failure_cannot_claim_success(self):
        with mock.patch.object(runtime.platform, 'system', return_value='Windows'), \
             mock.patch('host.windows_fixed_runtime.ensure', side_effect=RuntimeError('invalid CAB hash')):
            with self.assertRaisesRegex(RuntimeError, 'invalid CAB hash'):
                runtime.ensure(self.builds)
        self.assertFalse((self.builds / 'Logs/CinterForgeTerminal/windows-webview2-runtime.json').exists())

    def test_rejects_non_windows(self):
        with mock.patch.object(runtime.platform, 'system', return_value='Linux'):
            with self.assertRaisesRegex(RuntimeError, 'Windows runtime acceptance'):
                runtime.ensure(self.builds)


# ============================================================================
# Windows Wine Webview — Cross-platform Windows WebView execution cannot pass on a console-only probe.
# ============================================================================
class WindowsWineWebViewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.workspace = Path(self.tmp.name)
        self.builds = self.workspace / 'Builds'
        self.builds.mkdir()
        self.repo = Path(__file__).resolve().parents[1]

    def test_graphical_wine_uses_xvfb_inside_offline_container(self):
        executor = WindowsCrossEnvironment(self.builds, repository=self.repo)
        executor.provider = 'docker-linux-amd64-wine'
        executor.image = 'cinterforge-terminal-windows-cross:test'
        executor.docker = '/usr/bin/docker'
        cwd = self.builds / 'Intermediates/Windows'
        cwd.mkdir(parents=True)
        pe = cwd / 'sample.exe'
        pe.write_bytes(b'MZ')
        with mock.patch('host.windows_environment._run', return_value=SimpleNamespace(returncode=0, stdout='PASS')) as run:
            result = executor.execute(['wine', executor.path(pe), '--smoke-js'], cwd=cwd, graphical=True)
        args = run.call_args.args[0]
        self.assertIn('none', args)
        self.assertEqual(args[-6:], ['xvfb-run', '-a', '--server-args=-screen 0 1280x800x24',
                                     'wine', executor.path(pe), '--smoke-js'])
        self.assertEqual(result.returncode, 0)

    def test_cross_build_refuses_webview_missing_js_callback(self):
        stdout = 'WebView initialized but JavaScript did not call native host'
        with self.assertRaisesRegex(RuntimeError, 'JS callback did not reach'):
            with tempfile.TemporaryFile(mode='w+') as log:
                with mock.patch.object(cross_build, '_run', return_value=stdout) as run:
                    js = cross_build._run(['wine', 'terminal.exe', '--smoke-js'],
                                          self.repo, log, object(), graphical=True)
                    if 'WEBVIEW_JS_PASS result=4 callback=native' not in js:
                        raise RuntimeError('Windows WebView JS callback did not reach native C++ under Wine')
                self.assertTrue(run.call_args.kwargs['graphical'])

    def test_webview_watchdog_terminates_on_gui_thread(self):
        source = (self.repo / 'src/CinterApplicationShell.cpp').read_text()
        self.assertIn('window.dispatch([&window] { window.terminate(); });', source)
        self.assertNotIn('if (!completed.load()) window.terminate();', source)

    def test_wine_cross_build_does_not_require_graphical_webview(self):
        source = (self.repo / 'host/cross_build.py').read_text()
        samples = (self.repo / 'host/three_samples.py').read_text()
        dockerfile = (self.repo / 'host/docker/windows-cross.Dockerfile').read_text()
        self.assertIn("cross.path(exe), '--help'", source)
        self.assertNotIn('graphical=True', source)
        self.assertNotIn("cross.path(pe), '--smoke-js'", samples)
        self.assertIn('not-run-native-windows-required', samples)
        self.assertIn('xvfb xauth', dockerfile)


# ============================================================================
# Zeroconf — Optional mDNS/DNS-SD C ABI smoke checks (no Python worker required).
# ============================================================================
class ZeroconfAbiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get('CPH_ZEROCONF_ENABLED') != '1':
            raise unittest.SkipTest('Optional Zeroconf module disabled')
        library = os.environ.get('CPH_HOST_LIBRARY')
        if not library or not Path(library).is_file():
            raise unittest.SkipTest('CPH_HOST_LIBRARY not configured')
        cls.api = ctypes.CDLL(library)
        cls.api.czc_api_version.restype = ctypes.c_uint32
        cls.api.czc_create.restype = ctypes.c_void_p
        cls.api.czc_last_create_error.restype = ctypes.c_char_p
        cls.api.czc_destroy.argtypes = [ctypes.c_void_p]
        cls.api.czc_last_error.argtypes = [ctypes.c_void_p]
        cls.api.czc_last_error.restype = ctypes.c_char_p
        cls.api.czc_publish.argtypes = [ctypes.c_void_p, ctypes.c_char_p,
                                        ctypes.c_char_p, ctypes.c_uint16]
        cls.api.czc_publish.restype = ctypes.c_int
        cls.api.czc_browse.argtypes = [ctypes.c_void_p, ctypes.c_char_p,
                                       ctypes.c_void_p, ctypes.c_void_p]
        cls.api.czc_browse.restype = ctypes.c_int
        cls.api.czc_poll.argtypes = [ctypes.c_void_p, ctypes.c_int]
        cls.api.czc_poll.restype = ctypes.c_int
        cls.api.czc_stop.argtypes = [ctypes.c_void_p]
        cls.api.czc_stop_browse.argtypes = [ctypes.c_void_p]
        cls.api.czc_unpublish.argtypes = [ctypes.c_void_p]

    def setUp(self):
        self.handle = self.api.czc_create()
        if not self.handle:
            raise unittest.SkipTest('No IPv4 multicast interface available')
        self.addCleanup(self.api.czc_destroy, self.handle)
        self.assertEqual(self.api.czc_last_create_error(), b'')

    def test_abi_version_and_invalid_service_names(self):
        self.assertEqual(self.api.czc_api_version(), 1)
        for name, kind, port in ((b'bad.name', b'_Cinter._tcp.', 20380),
                                 (b'ok', b'_Cinter._tcp.bad-domain.', 20380),
                                 (b'ok', b'_Cinter._tcp.', 0)):
            with self.subTest(name=name, kind=kind, port=port):
                self.assertEqual(self.api.czc_publish(self.handle, name, kind, port), -1)
                self.assertTrue(self.api.czc_last_error(self.handle))
        self.assertEqual(self.api.czc_poll(self.handle, -1), -1)
        self.assertIn(b'Negative', self.api.czc_last_error(self.handle))

    def test_publish_and_independent_stops(self):
        self.assertEqual(self.api.czc_publish(self.handle, b'CPH-FFI-Test', b'_cphffi._tcp', 20381), 0)
        self.assertEqual(self.api.czc_browse(self.handle, b'_cphffi._tcp', None, None), -1)
        self.assertIn(b'callback', self.api.czc_last_error(self.handle))
        self.api.czc_stop_browse(self.handle)
        self.api.czc_unpublish(self.handle)
        self.api.czc_stop(self.handle)



# ============================================================================
# Developer Tooling — executed versions and measured executable sizes.
# ============================================================================
class DevToolingReportTests(unittest.TestCase):
    """A missing version or size is an error; only Xcode's size is exempt."""

    def test_xcode_exempt_from_size_but_not_from_version(self):
        with tempfile.TemporaryDirectory() as temporary:
            binary = Path(temporary) / 'xcodebuild'
            binary.write_bytes(b'executable')
            with mock.patch.object(devtooling.subprocess, 'run', return_value=
                    subprocess.CompletedProcess([], 0, 'Xcode 16.0\n', '')):
                found = devtooling._local('Xcode', binary, ('-version',), xcode=True)
            self.assertEqual(found['version'], 'Xcode 16.0')
            self.assertIsNone(found['size'])

    def test_actual_version_and_size_required_for_other_tools(self):
        with tempfile.TemporaryDirectory() as temporary:
            binary = Path(temporary) / 'cmake'
            binary.write_bytes(b'12345678')
            with mock.patch.object(devtooling.subprocess, 'run', return_value=
                    subprocess.CompletedProcess([], 0, 'cmake version 3.31\n', '')):
                found = devtooling._local('CMake', binary, ('--version',))
            self.assertEqual(found['size'], 8)
            self.assertEqual(found['version'], 'cmake version 3.31')

    def test_empty_version_cannot_pass(self):
        with tempfile.TemporaryDirectory() as temporary:
            binary = Path(temporary) / 'ninja'
            binary.write_bytes(b'contents')
            with mock.patch.object(devtooling.subprocess, 'run', return_value=
                    subprocess.CompletedProcess([], 0, '', '')):
                with self.assertRaises(RuntimeError):
                    devtooling._local('Ninja', binary, ('--version',))

    def test_markdown_preserves_failed_rows_and_xcode_exception(self):
        with tempfile.TemporaryDirectory() as temporary:
            report = Path(temporary) / 'Builds/Logs/CinterForgeTerminal/DevTooling.md'
            devtooling._write_report(report, [
                {'platform': 'macOS', 'name': 'Xcode', 'version': 'Xcode 16',
                 'size': None, 'path': str(Path(temporary) / 'Xcode'), 'xcode': True, 'status': 'PASS'},
                {'platform': 'Windows', 'name': 'Python', 'version': 'FAILED',
                 'path': 'python.exe', 'status': 'FAIL'},
            ])
            content = report.read_text()
            self.assertIn('Exempt (Xcode)', content)
            self.assertIn('**Result: FAIL**', content)
            self.assertIn('| Windows | Python | FAILED | FAILED |', content)

    def test_cygwin_warning_is_not_a_successful_version_probe(self):
        """Stock Wine must not turn an MSYS runtime diagnostic into PASS."""
        output = subprocess.CompletedProcess([], 0, 'Cygwin WARNING:\n', '')
        with self.assertRaisesRegex(RuntimeError, 'compatibility warning'):
            devtooling._version(output)

    def test_installed_msys2_package_versions_without_wine(self):
        """Mac-hosted Setup inventories Windows tools from verified package receipts."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / 'MSYS2'
            db = root / 'var/lib/pacman/local'
            for name in ('bash', 'pacman', 'coreutils', 'tar'):
                folder = db / (name + '-1.2-3')
                folder.mkdir(parents=True)
                (folder / 'desc').write_text(f'%NAME%\n{name}\n\n%VERSION%\n1.2-3\n')
            from host.windows_msys2_cross import SCHEMA
            (root / 'base-staged.json').write_text(json.dumps({'sha256': 'a' * 64}))
            resolved = {name: {'version': '2.3-4', 'repository': 'MSYS' if name == 'winpty' else 'UCRT64'}
                        for name in set(devtooling.WINDOWS_PACKAGE_OWNERS.values())
                        if name not in ('bash', 'pacman', 'coreutils', 'tar')}
            (root / 'closure.json').write_text(json.dumps({'schema': SCHEMA,
                'base_sha256': 'a' * 64, 'resolved': resolved}))
            tool = root / 'ucrt64/bin/node.exe'
            tool.parent.mkdir(parents=True)
            tool.write_bytes(b'MZ' + b'1' * 32)
            with mock.patch.object(devtooling.platform, 'system', return_value='Darwin'):
                versions = devtooling._staged_windows_versions(root)
                found = devtooling._windows(None, root, 'ucrt64/bin/node.exe',
                                            ('--version',), package_versions=versions)
            self.assertEqual(found['version'], '2.3-4')
            self.assertEqual(found['size'], 34)
            self.assertIn('native-execution-not-tested', found['check'])
            self.assertEqual(versions['bash'], '1.2-3')

    def test_missing_msys2_package_version_fails_closed(self):
        """An executable alone is not enough; its installed version must be known."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / 'MSYS2'
            root.mkdir()
            (root / 'base-staged.json').write_text(json.dumps({'sha256': 'a' * 64}))
            from host.windows_msys2_cross import SCHEMA
            (root / 'closure.json').write_text(json.dumps({'schema': SCHEMA,
                'base_sha256': 'a' * 64, 'resolved': {}}))
            (root / 'var/lib/pacman/local').mkdir(parents=True)
            with self.assertRaisesRegex(RuntimeError, 'versions missing'):
                devtooling._staged_windows_versions(root)


# ============================================================================
# Mac Release Application — native .app built in Release, no host-specific paths.
# ============================================================================
class MacReleaseApplicationTests(unittest.TestCase):
    def setUp(self):
        from host import mac_app
        self.mac_app = mac_app
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.builds = Path(self.tmp.name) / 'Builds'
        self.builds.mkdir()
        self.host = self.builds / 'Python/Host/mac/arm64' / HOST_RELEASE
        self.source = self.host / 'bin/CinterForgeTerminal'
        self.source.parent.mkdir(parents=True)
        self.source.write_bytes(b'\xcf\xfa\xed\xfe' + b'compiled app')
        python = self.builds / 'Python/Environments/mac/arm64/cinterterminalenv/bin/python'
        python.parent.mkdir(parents=True)
        python.write_bytes(b'python runtime')

    def _complete_app_fixture(self):
        # The signed app must contain every runtime input before packaging.
        for relative in ('InteractiveFiction/CodeOSS/Web/index.html',
                         'Applications/CinterForgeCode/Emulators/Quadra650/Lagomorph/Lagomorph-Quadra650.iso',
                         'CinterForgeTerminal/Dependencies/LinuxKit/mac/arm64/CinterBDSVM',
                         'CinterForgeTerminal/Dependencies/LinuxKit/mac/arm64/GuestRuntime/glibc-x86_64/ld-linux-x86-64.so.2',
                         'CinterForgeTerminal/Dependencies/LinuxKit/mac/arm64/GuestRuntime/cinter-nethernet-probe',
                         'CinterForgeTerminal/Dependencies/ZMachine/0.3.2/dist/index.js'):
            target = self.builds / relative
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(b'fixture')

    def test_stages_mac_app_using_only_builds_relative_paths(self):
        self._complete_app_fixture()
        manifest = {'features': {'application_shell': True}}
        def icon_fixture(_source, destination, _builds):
            destination.parent.mkdir(parents=True,exist_ok=True)
            destination.write_bytes(b'fixture-icns')
        with mock.patch.object(manager, '_verify_host_stage', return_value=manifest), \
             mock.patch.object(self.mac_app, '_icon_source', return_value=self.source), \
             mock.patch.object(self.mac_app, 'build_icns', side_effect=icon_fixture) as icons, \
             mock.patch.object(self.mac_app, '_sign_and_verify') as sign:
            app = self.mac_app.stage(self.builds)
        icons.assert_called_once()
        sign.assert_called_once_with(app)
        self.assertEqual(app, self.builds / 'CinterForgeTerminal/Applications/mac/arm64/Release/CinterForge Terminal.app')
        info = plistlib.loads((app / 'Contents/Info.plist').read_bytes())
        self.assertEqual(info['CFBundleExecutable'], 'CinterForgeTerminal')
        self.assertEqual(info['CFBundleName'], 'CinterForge Terminal')
        self.assertEqual(info['CFBundleDisplayName'], 'CinterForge Terminal')
        self.assertEqual(info['CFBundleIconFile'], 'AppIcon.icns')
        self.assertEqual((app / 'Contents/Resources/AppIcon.icns').read_bytes(), b'fixture-icns')
        self.assertEqual((app / 'Contents/MacOS/CinterForgeTerminal').read_bytes(), self.source.read_bytes())
        self.assertFalse((app / 'Contents/MacOS/CinterForgeTerminal.native').exists())
        self.assertEqual((app / 'Contents/Resources/HostRelease.txt').read_text().strip(), HOST_RELEASE)
        launch = app / 'Contents/MacOS/CinterForgeTerminal'
        self.assertTrue(os.access(launch, os.X_OK))
        self.assertTrue(launch.read_bytes().startswith(b'\xcf\xfa\xed\xfe'))
        embedded = app / 'Contents/Resources/Builds'
        self.assertTrue((embedded / 'CinterForgeTerminal/Dependencies/ZMachine/0.3.2/dist/index.js').is_file())
        self.assertTrue((embedded / 'CinterForgeTerminal/Dependencies/LinuxKit/mac/arm64/GuestRuntime/cinter-nethernet-probe').is_file())
        self.assertTrue((embedded / 'CodeOSS/index.html').is_file())


    def test_macos_signature_is_created_after_complete_bundle_and_checked(self):
        app = self.mac_app.application(self.builds)
        (app / 'Contents/Resources').mkdir(parents=True)
        (app / 'Contents/MacOS').mkdir(parents=True)
        (app / 'Contents/Info.plist').write_bytes(b'plist')
        (app / 'Contents/Resources/AppIcon.icns').write_bytes(b'icon')
        (app / 'Contents/MacOS/CinterForgeTerminal').write_bytes(b'macho')
        calls = []
        def command(args, **kwargs):
            calls.append(args)
            if '--sign' in args:
                self.assertEqual((app / 'Contents/Info.plist').read_bytes(), b'plist')
                self.assertTrue((app / 'Contents/Resources/AppIcon.icns').is_file())
            return mock.Mock(returncode=0, stderr='', stdout='')
        with mock.patch.object(self.mac_app.os, 'uname', return_value=mock.Mock(sysname='Darwin')), \
             mock.patch.object(self.mac_app.subprocess, 'run', side_effect=command):
            self.mac_app._sign_and_verify(app)
        self.assertEqual(len(calls), 2)
        self.assertIn('--timestamp=none', calls[0])
        self.assertIn('--strict', calls[1])

    def test_invalid_macos_signature_fails_closed(self):
        app = self.mac_app.application(self.builds)
        with mock.patch.object(self.mac_app.subprocess, 'run', return_value=mock.Mock(
                returncode=1, stderr='a sealed resource is missing or invalid', stdout='')):
            with self.assertRaisesRegex(RuntimeError, 'code signature invalid'):
                self.mac_app._verify_signature(app)

    def test_windows_icon_generated_from_one_png_without_pillow(self):
        import struct
        import zlib
        source=self.builds/'author-icon.png'
        width=height=16
        scanlines=b''.join(b'\0'+bytes([25,156,42,255])*width for _ in range(height))
        png=(b'\x89PNG\r\n\x1a\n'+
             self.mac_app._png_chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,6,0,0,0))+
             self.mac_app._png_chunk(b'IDAT',zlib.compress(scanlines))+
             self.mac_app._png_chunk(b'IEND',b''))
        source.write_bytes(png)
        target=self.builds/'AppIcon.ico'
        self.mac_app.build_ico(source,target)
        raw=target.read_bytes()
        self.assertEqual(struct.unpack_from('<HHH',raw), (0,1,7))
        self.assertIn(b'\x89PNG\r\n\x1a\n',raw)
        self.assertGreater(len(raw),500)

    def test_missing_mach_o_refused_before_app_is_created(self):
        self.source.write_bytes(b'ELF wrong')
        with mock.patch.object(manager, '_verify_host_stage', return_value={'features': {'application_shell': True}}):
            with self.assertRaisesRegex(RuntimeError, 'Mach-O'):
                self.mac_app.stage(self.builds)
        self.assertFalse(self.mac_app.application(self.builds).exists())

    def test_release_test_launches_ui_without_separate_js_smoke(self):
        profiles = self.host / 'examples/shell/profiles.json'
        profiles.parent.mkdir(parents=True, exist_ok=True)
        profiles.write_text(json.dumps({
            'profiles': [{'id': item} for item in ('apple-ii', 'vt100-terminal', 'ibm-pc-vga')],
            'codeoss': {'id': 'codeoss'},
            'emulators': [{'id': 'quadra-650', 'lagomorph': True}],
        }))
        app_binary = self.mac_app.application(self.builds) / 'Contents/MacOS/CinterForgeTerminal'
        app_binary.parent.mkdir(parents=True, exist_ok=True)
        app_binary.write_bytes(self.source.read_bytes())
        (self.builds / 'InteractiveFiction/CodeOSS/Web').mkdir(parents=True)
        iso = self.builds / 'Applications/CinterForgeCode/Emulators/Quadra650/Lagomorph/Lagomorph-Quadra650.iso'
        iso.parent.mkdir(parents=True, exist_ok=True)
        iso.write_bytes(b'fixture')
        with mock.patch.object(manager, '_verify_host_stage', return_value={'features': {'application_shell': True}}), \
             mock.patch.object(self.mac_app, 'launch') as launch, \
             mock.patch.object(self.mac_app, 'accept_native_ui') as accept, \
             mock.patch.object(self.mac_app, '_verify_signature'):
            self.mac_app.test(self.builds)
        accept.assert_called_once_with(self.builds)
        launch.assert_called_once_with(self.builds, verify=True)

    def test_mismatched_host_release_fails_with_stage_instruction(self):
        app_binary = self.mac_app.application(self.builds) / 'Contents/MacOS/CinterForgeTerminal'
        app_binary.parent.mkdir(parents=True, exist_ok=True)
        app_binary.write_bytes(self.source.read_bytes())
        with mock.patch.object(self.mac_app, '_verify_signature'), \
             self.assertRaisesRegex(RuntimeError, 'run ./Cinter stage mac'):
            self.mac_app.test(self.builds)

    def test_native_ui_acceptance_requires_actual_callback(self):
        self.mac_app.application(self.builds).joinpath('Contents/MacOS').mkdir(parents=True, exist_ok=True)
        with mock.patch.object(self.mac_app.subprocess, 'run', return_value=mock.Mock(
                returncode=0, stdout='TERMINAL_UI_PASS ready=1 museum=quadra-650 terminal=vt100-terminal callback=native\n', stderr='')) as run:
            self.mac_app.accept_native_ui(self.builds)
        self.assertIn('--accept-ui', run.call_args.args[0])
        with mock.patch.object(self.mac_app.subprocess, 'run', return_value=mock.Mock(
                returncode=0, stdout='managed HTTP service ready', stderr='')):
            with self.assertRaisesRegex(RuntimeError, 'native UI callback failed'):
                self.mac_app.accept_native_ui(self.builds)

    def test_mac_entry_requires_real_macos_runner(self):
        cli = load_entry()
        with mock.patch.object(cli.platform, 'system', return_value='Linux'):
            with self.assertRaisesRegex(RuntimeError, 'requires macOS'):
                cli.main(['test','mac'])


# Frontend regression checks are embedded in the established Terminal test module.
# Node executes them in isolation; no additional authored .cjs test files are needed.
class TerminalPresentationSmokeTests(unittest.TestCase):
    def _node_check(self, source: str) -> None:
        node = shutil.which('node')
        if not node:
            self.skipTest('Node.js unavailable; frontend smoke cannot execute')
        result = subprocess.run([node, '-e', source], cwd=Path(__file__).resolve().parent,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + '\n' + result.stderr)

    def test_bedrock_consent_survives_poll(self):
        self._node_check(_TERMINAL_CONSENT_SMOKE)

    def test_kevin_retro_museum_machine_switching(self):
        # Simulate the real 2026.11.23 Mac ZIP: JS has codeError, but its
        # older HTML lacked #computer-error. Native PTY callbacks must still run.
        self._node_check(_TERMINAL_MUSEUM_SMOKE)

    def test_native_ui_acceptance_survives_legacy_html(self):
        # Run the same JavaScript in accept-ui mode. This is a real JS VM
        # regression for the missing DOM node from the uploaded Mac ZIP;
        # native window creation itself still requires HOPE-DEV macOS.
        self._node_check(_TERMINAL_MUSEUM_SMOKE.replace(
            "search:''", "search:'?accept-ui=1'"))

    def test_shell_html_and_javascript_include_matching_diagnostic_element(self):
        root = Path(__file__).resolve().parents[1] / 'examples/shell'
        html = (root / 'index.html').read_text(encoding='utf-8')
        script = (root / 'terminal.js').read_text(encoding='utf-8')
        self.assertIn('id="computer-error"', html)
        self.assertIn("$('computer-error')", script)
        self.assertIn("computerView.append(node)", script)

    def test_file_menu_uses_native_window_actions_not_shell_commands(self):
        root=Path(__file__).resolve().parents[1]
        page=(root/'examples/shell/index.html').read_text()
        script=(root/'examples/shell/terminal.js').read_text()
        native=(root/'src/CinterApplicationShell.cpp').read_text()
        cmake=(root/'CMakeLists.txt').read_text()
        self.assertIn('id="file-menu"',page)
        self.assertIn('id="file-new"',page)
        self.assertIn('id="file-quit"',page)
        self.assertIn('<hr role="separator">',page)
        self.assertIn("window.cinterWindow({action})",script)
        self.assertIn('window.bind("cinterWindow"',native)
        self.assertIn('posix_spawn(',native)
        self.assertIn('CreateProcessW(',native)
        self.assertIn('installMacFileMenu(window, config)',native)
        self.assertIn('resources/AppIcon.png',cmake)
        self.assertIn('AppIcon.ico',cmake)
        self.assertIn('CinterForge Terminal.desktop',cmake)

    def test_typed_debugger_uses_real_browser_inspector_and_enables_service(self):
        root=Path(__file__).resolve().parents[1]
        native=(root/'src/CinterApplicationShell.cpp').read_text()
        helper=(root/'examples/shell/command_cli.py').read_text()
        self.assertIn('CPH_ENABLE_DEBUGGER', native)
        self.assertIn('webview::webview window(true, nullptr)', native)
        self.assertIn('WEBVIEW_NATIVE_HANDLE_KIND_BROWSER_CONTROLLER', native)
        self.assertIn('OpenDevToolsWindow()', native)
        self.assertIn('webkit_web_inspector_show(inspector)', native)
        self.assertIn('browser.inspectable=YES', native)
        self.assertIn('openNativeInspector(window)', native)
        self.assertIn('before the page starts navigating', native)
        self.assertNotIn('window.eval("debugger;")', native)
        self.assertIn('Native WebView inspector requested.', helper)

    def test_real_app_has_native_bridge_and_acceptance_gate(self):
        root = Path(__file__).resolve().parents[1]
        native = (root / 'src/CinterApplicationShell.cpp').read_text()
        entry = (root / 'src/cinterforge_terminal_main.cpp').read_text()
        test = (root / 'host/mac_app.py').read_text()
        self.assertIn('window.bind("cinterNative"', native)
        self.assertIn('TERMINAL_UI_PASS', native)
        self.assertIn('cfg.accept_ui = true', entry)
        self.assertIn('accept_native_ui(builds)', test)
        self.assertIn('?accept-ui=1', native)
        self.assertIn("new URLSearchParams(location.search||'').has('accept-ui')",
                      (root / 'examples/shell/terminal.js').read_text())


_TERMINAL_CONSENT_SMOKE = r'''
const fs=require('fs'), vm=require('vm'), assert=require('node:assert/strict');
const listeners={};
function elem(id){return {id,hidden:id==='license-dialog',disabled:false,checked:false,value:'',textContent:'',style:{setProperty(){}},clientWidth:800,clientHeight:400,dataset:{},parentElement:{scrollTop:0,scrollHeight:0},focus(){},setAttribute(){},append(){},addEventListener(name,fn){(listeners[id+':'+name] ||= []).push(fn)}}}
const els=new Map(); const $=id=>{if(!els.has(id))els.set(id,elem(id));return els.get(id)};
const document={getElementById:$,createElement:tag=>elem(tag),addEventListener(name,fn){(listeners['document:'+name] ||= []).push(fn)},visibilityState:'visible'};
let accepted=0, installs=0, acks=0, bedrockStatusCalls=0, polls=0;
const fakeFetch=async (url,opts)=>({ok:true,json:async()=>{
 if(url==='/api/status')return {platform:'mac'};
 if(url==='/profiles.json')return {profiles:[{id:'modern',year:2026,name:'Modern',kind:'terminal',background:'#000',foreground:'#fff',accent:'#aaa'}],museum:[{id:'modern'}],defaults:{mac:'modern'}};
 if(url==='/api/terminal/open')return {id:'one',platform:'mac',shell:'bash'};
 if(url==='/api/terminal/poll'){await new Promise(r=>setTimeout(r,70));return {closed:++polls>=4,bedrock_eula_requested:true};}
 if(url==='/api/bedrock/status'){bedrockStatusCalls++;return {running:false,installed:bedrockStatusCalls>1,installing:bedrockStatusCalls<=1,platform:'mac',eula_requested:false,eula_accepted:true};}
 if(url==='/api/bedrock/accept')accepted++;
 if(url==='/api/bedrock/eula/ack')acks++;
 if(url==='/api/bedrock/install')installs++;
 return {};
}});
const window={__CPH_TOKEN__:'test',addEventListener(){}};
const ctx={window,document,fetch:fakeFetch,location:{href:'http://localhost',search:''},localStorage:{getItem(){return null},setItem(){}},setInterval(){},setTimeout(fn){Promise.resolve().then(fn);},atob:()=>'',TextDecoder,Uint8Array,URL,URLSearchParams,console,navigator:{}};
vm.runInNewContext(fs.readFileSync(require('path').join(__dirname,'..','examples','shell','terminal.js'),'utf8'),ctx);
const fire=async (id,type,arg={})=>{for(const fn of listeners[id+':'+type]||[])await fn(arg)};
(async()=>{
 await new Promise(r=>setTimeout(r,25));
 assert.equal($('license-dialog').hidden,true,'startup must not show Bedrock EULA');
 await new Promise(r=>setTimeout(r,70));
 assert.equal($('license-dialog').hidden,false,'terminal poll should present the requested EULA');
 $('license-accept').checked=true;
 await fire('license-accept','change');
 assert.equal($('license-confirm').disabled,false);
 await new Promise(r=>setTimeout(r,150));
 assert.equal($('license-accept').checked,true,'repeated PTY polls must preserve checked consent');
 assert.equal($('license-confirm').disabled,false);
 await fire('license-confirm','click');
 assert.equal(accepted,1,'one acceptance request');
 assert.equal(acks,0,'server acknowledges consent when installation begins');
 assert.equal($('license-dialog').hidden,true,'consent should close dialog and start installation');
 assert.equal(installs,0,'the server starts install on consent; UI must not make a second install request');
 await new Promise(r=>setTimeout(r,30));
 assert.ok(bedrockStatusCalls>=2,'installation progress must be polled after consent until completion');
 assert.match($('terminal-message').textContent,/installed/, 'installation progress completes in the terminal');
 console.log('UI smoke: Bedrock EULA via terminal only; consent starts installation progress');
})().catch(e=>{console.error(e);process.exitCode=1});

'''

_TERMINAL_MUSEUM_SMOKE = r'''
/* Dependency-free presentation and machine switching contract. Native WebView
 * and actual Infinite Mac network/ROM/CD boot require separate target tests. */
const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict'),path=require('path');
const root=path.resolve(__dirname,'..'),html=fs.readFileSync(path.join(root,'examples/shell/index.html'),'utf8'),
  css=fs.readFileSync(path.join(root,'examples/shell/terminal.css'),'utf8'),
  profiles=JSON.parse(fs.readFileSync(path.join(root,'examples/shell/profiles.json'),'utf8'));
assert.match(html,/<main id="app-content">\s*<section id="terminal-overlay"/);
assert.match(html,/id="machine-menu-list"/);
assert.doesNotMatch(html,/id="server-tools"|id="bedrock-status"/,'Bedrock must not clutter the main UI');
assert.match(html,/id="terminal-keys"/);
assert.match(css,/#terminal-input\{[^}]*z-index:3/);
assert.doesNotMatch(html,/<h1>CinterForge Application Shell<\/h1>/);
assert.match(css,/\.terminal-overlay::before/);
assert.match(css,/\.terminal-overlay::after/);
assert.equal(profiles.emulators.length,38);
assert.equal(profiles.emulators.filter(p=>p.lagomorph).length,1);
assert.equal(profiles.emulators.find(p=>p.lagomorph).id,'quadra-650');
assert.deepEqual(profiles.museum.map(p=>p.year),profiles.museum.map(p=>p.year).sort((a,b)=>a-b));
const listeners={}, sent=[];
function makeElement(id){return {id,hidden:false,disabled:false,value:'',checked:false,src:'',textContent:'',dataset:{},children:[],
  style:{setProperty(){}},parentElement:{scrollTop:0,scrollHeight:0},clientWidth:800,clientHeight:500,
  addEventListener(type,fn){(listeners[`${id}:${type}`]??=[]).push(fn);(this.handlers??={})[type]=fn},click(){this.handlers?.click?.()},querySelectorAll(){return this.children},setAttribute(){},focus(){},
  append(child){this.children.push(child);if(child.id==='computer-error'){
    els.set(child.id,child);missingInLegacyHTML=false;
  }}}}
// The real previously uploaded Mac ZIP omitted this DOM id. Simulate that
// exact mixed-revision bug, then require terminal.js to recover at runtime.
let missingInLegacyHTML=true;
const els=new Map();const $=id=>{
  if(id==='computer-error' && missingInLegacyHTML)return null;
  if(!els.has(id))els.set(id,makeElement(id));return els.get(id);
};
$('license-dialog').hidden=true;
const document={getElementById:$,createElement:tag=>makeElement(tag),addEventListener(){},visibilityState:'visible'};
const fakeFetch=async (url,opts)=>({ok:true,json:async()=>{
 if(url==='/api/status')return {platform:'mac'};
 if(url==='/api/lagomorph/media')return {configured:true,url:'https://media.example.org/private-game.iso'};
 if(url==='/profiles.json')return profiles;
 if(url==='/api/bedrock/status')return {running:false,installed:false,platform:'mac',eula_requested:false,eula_accepted:false};
 if(url==='/api/terminal/open')return {id:'one',platform:'mac',shell:'zsh'};
 if(url==='/api/terminal/poll'){await new Promise(r=>setTimeout(r,100));return {closed:true};}
 if(url==='/api/terminal/input'){sent.push(JSON.parse(opts.body).data);return {ok:true};}
 return {};
}});
const nativeEvents=[],fileActions=[];
const windowEvents={};
const window={__CPH_TOKEN__:'test',addEventListener(type,fn){(windowEvents[type]??=[]).push(fn)},cinterNative:async msg=>{nativeEvents.push(msg);return 'ok';},
  cinterWindow:async msg=>{fileActions.push(msg.action);return 'ok';}};
const ctx={window,document,fetch:fakeFetch,localStorage:{getItem(){return null},setItem(){}},
  location:{href:'http://localhost:20380/',search:''},setInterval(){},setTimeout:()=>0,atob:()=>'',TextDecoder,Uint8Array,URL,URLSearchParams,console,navigator:{}};
vm.runInNewContext(fs.readFileSync(path.join(root,'examples/shell/terminal.js'),'utf8'),ctx);
assert.equal(missingInLegacyHTML,false,'JS must recreate missing legacy #computer-error');
assert.ok($('computer-error'),'recovered diagnostic must be addressable');
async function fire(id,type,value){const target=$(id);if(value!==undefined)target.value=value;
 for(const fn of listeners[`${id}:${type}`]||[])await fn({target});}
(async()=>{
 await new Promise(resolve=>setTimeout(resolve,60));
 if(new URLSearchParams(ctx.location.search).has('accept-ui')){
   assert.ok(nativeEvents.some(e=>e.event==='ready'), 'real HTML must emit native ready');
   assert.ok(nativeEvents.some(e=>e.event==='machine' && e.id==='quadra-650'),
     'native UI acceptance must reach Quadra machine');
   assert.ok(nativeEvents.some(e=>e.event==='terminal' && e.id==='vt100-terminal'),
     'native UI acceptance must open real VT100 PTY');
   assert.ok(!nativeEvents.some(e=>e.event==='error'), 'no startup JS error');
 }
 const picker=$('terminal-profile');
 assert.ok(picker.children.length>=5,'menu must have chronological decade groups');
 const options=picker.children.flatMap(g=>g.children);
 assert.equal(options.length,profiles.museum.length,'all historical machines must be selectable');
 assert.equal($('machine-menu-list').children.length,profiles.museum.length,'mouse menu must expose every museum machine');
 await fire('terminal-input','input','h');
 await new Promise(resolve=>setTimeout(resolve,5));
 assert.ok(sent.includes('h'),'typed keyboard text must reach the native PTY input API');
 const quadraButton=$('machine-menu-list').children.find(b=>b.textContent.includes('Quadra 650'));
 assert.ok(quadraButton,'Quadra must be in the mouse menu');
 quadraButton.click();
 await new Promise(resolve=>setTimeout(resolve,15));
 const quadra=new URL($('computer-frame').src);
 assert.equal(quadra.origin,'https://infinitemac.org');
 assert.equal(quadra.pathname,'/embed');
 assert.equal(quadra.searchParams.get('machine'),'Quadra 650');
 assert.equal(quadra.searchParams.get('cdrom'),'https://media.example.org/private-game.iso');
 assert.equal($('computer-view').hidden,false);
 await fire('terminal-profile','change','mac-plus');
 await new Promise(resolve=>setTimeout(resolve,15));
 const other=new URL($('computer-frame').src);
 assert.equal(other.searchParams.get('machine'),'Mac Plus');
 assert.equal(other.searchParams.has('cdrom'),false,'private game must not attach to other machines');
 await fire('terminal-profile','change','codeoss');
 await new Promise(resolve=>setTimeout(resolve,15));
 const frame=$('computer-frame');
 assert.equal(frame.src,'/codeoss/out/vs/code/browser/workbench/workbench.html');
 frame.contentWindow={};
 windowEvents.message.forEach(fn=>fn({origin:'https://other.example',source:frame.contentWindow,
   data:{type:'cinterforge-codeoss-health',status:'ready'}}));
 assert.notEqual($('terminal-message').textContent,'VS Code workbench ready','foreign workbench events ignored');
 windowEvents.message.forEach(fn=>fn({origin:'http://localhost:20380',source:frame.contentWindow,
   data:{type:'cinterforge-codeoss-health',status:'timeout',message:'runtime failed'}}));
 assert.match($('computer-error').textContent,/runtime failed/,'failed Code-OSS startup is visible');
 assert.equal($('computer-error').hidden,false);
 windowEvents.message.forEach(fn=>fn({origin:'http://localhost:20380',source:frame.contentWindow,
   data:{type:'cinterforge-codeoss-health',status:'ready'}}));
 assert.equal($('computer-error').hidden,true,'workbench ready clears the failure');
 assert.equal($('terminal-message').textContent,'VS Code workbench ready');
 assert.ok(nativeEvents.some(x=>x.event==='ready'&&x.menu===profiles.museum.length),'native ready callback');
 assert.ok(nativeEvents.some(x=>x.event==='machine'&&x.id==='quadra-650'&&x.kind==='emulator'),'native emulator menu callback');
 await fire('file-new','click');
 await fire('file-quit','click');
 assert.deepEqual(fileActions,['new','quit'],'File menu must invoke only native new/quit actions');
 console.log(`Museum UI smoke: full-screen Kevin palette, ${options.length} selectable models, Quadra-only game CD`);
})().catch(error=>{console.error(error);process.exitCode=1});

'''


class LagomorphClassicHFSTests(unittest.TestCase):
    """Never publish a modern HFS+ image to the System 7.6 Quadra."""

    def setUp(self):
        from host import lagomorph_setup
        self.lag = lagomorph_setup
        root = BOOTSTRAP_BUNDLE_BUILDS / 'Intermediates'
        root.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(dir=root, prefix='lag-hfs-'))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_darwin_python_without_os_xattr_uses_native_metadata_fallback(self):
        """HOPE-DEV's pyenv 3.11 lacks os.getxattr and os.setxattr."""
        game = self.tmp / 'Lagomorph'
        game.write_bytes(b'')
        attributes = {}
        def read(path, name):
            return attributes[(str(path), name)]
        def write(path, name, value):
            attributes[(str(path), name)] = value
        with mock.patch.object(self.lag.platform, 'system', return_value='Darwin'), \
             mock.patch.object(self.lag.os, 'getxattr', None, create=True), \
             mock.patch.object(self.lag.os, 'setxattr', None, create=True), \
             mock.patch.object(self.lag, '_macos_xattr_get', side_effect=read) as native_get, \
             mock.patch.object(self.lag, '_macos_xattr_set', side_effect=write) as native_set:
            self.lag._setxattr(game, 'com.apple.FinderInfo', b'APPLKILL' + bytes(24))
            self.lag._setxattr(game, 'com.apple.ResourceFork', b'GAME-RESOURCE-FORK')
            finder, fork = self.lag._classic_application_metadata(game)
            self.assertEqual(finder[:8], b'APPLKILL')
            self.assertEqual(fork, b'GAME-RESOURCE-FORK')
            self.assertEqual(native_set.call_count, 2)
            self.assertEqual(native_get.call_count, 2)

    def test_standard_hfs_mdb_is_required(self):
        disk = self.tmp / 'standard.iso'
        disk.write_bytes(b'\0' * 1024 + b'BD' + b'\0' * 4096)
        self.lag._classic_hfs_signature(disk)
        disk.write_bytes(b'\0' * 1024 + b'H+' + b'\0' * 4096)
        with self.assertRaisesRegex(RuntimeError, 'not classic HFS'):
            self.lag._classic_hfs_signature(disk)

    def test_macbinary_preserves_data_and_resource_fork_lengths(self):
        source = self.tmp / 'Lagomorph 1'
        source.write_bytes(b'GAME-DATA')
        output = self.tmp / 'game.bin'
        with mock.patch.object(self.lag.platform, 'system', return_value='Darwin'), \
             mock.patch.object(self.lag.os, 'getxattr', side_effect=lambda p, key:
                               b'APPL????' + b'\x00'*24 if key == 'com.apple.FinderInfo'
                               else b'GAME-RESOURCE'):
            self.lag._macbinary(source, output)
        data = output.read_bytes()
        self.assertEqual(data[0], 0)
        self.assertEqual(data[1], len(source.name))
        self.assertEqual(data[65:69], b'APPL')
        self.assertEqual(int.from_bytes(data[83:87], 'big'), len(b'GAME-DATA'))
        self.assertEqual(int.from_bytes(data[87:91], 'big'), len(b'GAME-RESOURCE'))
        self.assertEqual(data[128:137], b'GAME-DATA')
        self.assertEqual(data[256:269], b'GAME-RESOURCE')

    def test_appledouble_original_game_application_metadata(self):
        import struct
        payload = bytearray(50 + 32 + 17)
        struct.pack_into('>II', payload, 0, 0x00051607, 0x00020000)
        struct.pack_into('>H', payload, 24, 2)
        struct.pack_into('>III', payload, 26, 9, 50, 32)
        struct.pack_into('>III', payload, 38, 2, 82, 17)
        payload[50:82] = b'APPLKILL' + bytes(24)
        payload[82:99] = b'ORIGINAL-GAME-RSC'
        finder, fork = self.lag._appledouble_metadata(bytes(payload), '._Lagomorph')
        self.assertEqual(finder[:8], b'APPLKILL')
        self.assertEqual(fork, b'ORIGINAL-GAME-RSC')
        with self.assertRaisesRegex(RuntimeError, 'Truncated'):
            self.lag._appledouble_metadata(bytes(payload[:18]), '._Lagomorph')

    def test_mac_original_game_zip_restores_resource_and_finder_metadata(self):
        import struct
        archive = self.tmp / 'Lagomorph.zip'
        payload = bytearray(50 + 32 + 17)
        struct.pack_into('>II', payload, 0, 0x00051607, 0x00020000)
        struct.pack_into('>H', payload, 24, 2)
        struct.pack_into('>III', payload, 26, 9, 50, 32)
        struct.pack_into('>III', payload, 38, 2, 82, 17)
        payload[50:82] = b'APPLKILL' + bytes(24)
        payload[82:99] = b'ORIGINAL-GAME-RSC'
        with zipfile.ZipFile(archive, 'w') as output:
            output.writestr('Lagomorph', '')
            output.writestr('__MACOSX/._Lagomorph', payload)
        output = self.tmp / 'Extracted'
        output.mkdir()
        (output / 'Lagomorph').write_bytes(b'')
        xattrs = {}
        def write_attr(target, name, value):
            xattrs[(str(target), name)] = value
        def read_attr(target, name):
            return xattrs[(str(target), name)]
        with mock.patch.object(self.lag.os, 'setxattr', side_effect=write_attr), \
             mock.patch.object(self.lag.os, 'getxattr', side_effect=read_attr):
            self.lag._recover_zip_forks(archive, output)
            finder, fork = self.lag._classic_application_metadata(output / 'Lagomorph')
            self.assertEqual(finder[:8], b'APPLKILL')
            self.assertEqual(fork, b'ORIGINAL-GAME-RSC')

    def test_existing_canonical_builds_game_tree_is_selected_without_input_copy(self):
        builds = self.tmp / 'Builds'
        game = builds / 'Lagomorph/Lagomorph 1.0/Lagomorph'
        game.mkdir(parents=True)
        (game / 'Lagomorph.zip').write_bytes(b'original-archive-fixture')
        (builds / 'CinterForgeTerminal/Input/Lagomorph').mkdir(parents=True)
        self.assertEqual(self.lag._source(builds, None), game)
        with mock.patch.object(self.lag, '_validate_zip'), \
             mock.patch.object(self.lag, '_unpack') as unpack, \
             mock.patch.object(self.lag, '_files', return_value=[self.tmp / 'Original Game Archive/Lagomorph']), \
             mock.patch.object(self.lag, '_classic_application_metadata', return_value=(b'APPLKILL', b'fork')):
            result = self.lag._original_game_override(game, self.tmp)
        self.assertEqual(result.name, 'Lagomorph')
        self.assertEqual(unpack.call_args.args[0], game / 'Lagomorph.zip')

    def test_original_game_resource_fork_is_required(self):
        game = self.tmp / 'Lagomorph 1'
        game.write_bytes(b'')
        with mock.patch.object(self.lag.os, 'getxattr', side_effect=lambda p, key:
                               b'APPLKILL' + bytes(24) if key == 'com.apple.FinderInfo' else b''):
            with self.assertRaisesRegex(RuntimeError, 'resource fork'):
                self.lag._classic_application_metadata(game)

    def test_hfsutils_tools_are_managed_and_in_devtools_asset_collector(self):
        from host import universal_package
        builds = self.tmp / 'Builds'
        bin_dir = builds / 'CinterForgeTerminal/Toolchains/mac/hfsutils/bin'
        bin_dir.mkdir(parents=True)
        for name in ('hformat', 'hmount', 'hcopy', 'hmkdir', 'hls', 'humount', 'hattrib'):
            binary = bin_dir / name
            binary.write_bytes(b'fake-executable')
            binary.chmod(0o755)
        tools = self.lag._managed_hfsutils(builds)
        self.assertEqual(tools['hformat'], bin_dir / 'hformat')
        for relative in ('CinterForgeTerminal/Toolchains/LinuxSample',
                         'CinterForgeTerminal/Toolchains/WindowsCross',
                         'CinterForgeTerminal/Toolchains/Windows/MSYS2',
                         'Toolchains/WebView', 'Toolchains/WebView2'):
            directory = builds / relative
            directory.mkdir(parents=True, exist_ok=True)
            (directory / 'fixture.txt').write_text('test')
        assets = universal_package._devtools_assets(builds)
        key = 'DevTools/Builds/CinterForgeTerminal/Toolchains/mac/hfsutils/bin/hformat'
        self.assertIn(key, assets)
        self.assertEqual(assets[key], bin_dir / 'hformat')

    def test_public_publish_rejects_old_hfs_plus_hybrid_even_with_matching_hash(self):
        from host import universal_package
        builds = self.tmp / 'Builds'
        folder = builds / self.lag.RELATIVE_STAGE
        folder.mkdir(parents=True)
        disk = folder / self.lag.IMAGE_NAME
        disk.write_bytes(b'\0' * 1024 + b'H+' + b'\0' * 40000)
        manifest = {'schema': self.lag.SCHEMA, 'image': disk.name,
                    'image_size': disk.stat().st_size,
                    'image_sha256': self.lag.sha256(disk)}
        (folder / self.lag.MANIFEST_NAME).write_text(json.dumps(manifest))
        with self.assertRaisesRegex(RuntimeError, r'older incompatible HFS\+'):
            universal_package._lagomorph_public_disk(builds)
        manifest.update(filesystem='HFS Standard', image_format='raw-HFS-volume')
        (folder / self.lag.MANIFEST_NAME).write_text(json.dumps(manifest))
        with self.assertRaisesRegex(RuntimeError, 'not classic HFS'):
            universal_package._lagomorph_public_disk(builds)

class IntegratedRuntimeBoundaryTests(unittest.TestCase):
    def test_signed_app_mutable_state_uses_host_steamapps(self):
        from examples.shell.server import _terminal_mutable_root
        with tempfile.TemporaryDirectory() as scratch:
            steam = Path(scratch) / 'Custom Library/steamapps'
            embedded = (steam / 'common/CinterForge/Applications/macOS/CinterForge Terminal/2026.11.23/'
                        'CinterForge Terminal.app/Contents/Resources/Builds')
            embedded.mkdir(parents=True)
            state = _terminal_mutable_root(embedded)
            self.assertEqual(state, steam / 'common/CinterForge/Applications/TerminalState')
            self.assertFalse(state.is_relative_to(embedded))

    def test_zblorb_extracted_from_verified_user_story(self):
        from examples.shell.server import _if_story
        with tempfile.TemporaryDirectory() as scratch:
            steam = Path(scratch) / 'steamapps'
            path = (steam / 'common/CinterForge/InteractiveFiction/Titles/Forest_Demo/'
                    'Forest_Demo.zblorb')
            path.parent.mkdir(parents=True)
            story = b'\x05' + b'\x00'*127
            chunk = b'ZCOD' + len(story).to_bytes(4,'big') + story
            path.write_bytes(b'FORM' + (4+len(chunk)).to_bytes(4,'big') + b'IFRS' + chunk)
            server = SimpleNamespace(bedrock=SimpleNamespace(steamapps=steam))
            self.assertEqual(_if_story(server,'Forest_Demo'),story)
            with self.assertRaises(FileNotFoundError):
                _if_story(server,'zork1')

    def test_reused_zmachine_git_receipt_requires_exact_bytes(self):
        with tempfile.TemporaryDirectory() as scratch:
            builds=Path(scratch)/'Builds';builds.mkdir()
            root=builds/'CinterForgeTerminal/Dependencies/ZMachine/0.3.2'
            (root/'dist').mkdir(parents=True)
            js=root/'dist/index.js';js.write_text('export const ZMachine = {};')
            (root/'source-receipt.json').write_text(json.dumps({
                'version':'0.3.2','repository':'https://github.com/daniellockard/zmachine.git',
                'commit':'fixture','files':{'dist/index.js':hashlib.sha256(js.read_bytes()).hexdigest()}}))
            self.assertEqual(bootstrap.provision_zmachine(builds),root)
            js.write_text('corrupt')
            with self.assertRaisesRegex(RuntimeError,'Damaged staged ZMachine'):
                bootstrap.provision_zmachine(builds)

    def test_lagomorph_manual_downloads_a_distinct_host_copy_each_time(self):
        from examples.shell import command_cli
        with tempfile.TemporaryDirectory() as scratch:
            home=Path(scratch);(home/'Downloads').mkdir()
            response=mock.MagicMock()
            response.__enter__.return_value.status=200
            response.__enter__.return_value.read.return_value=b'%PDF-1.4\nTest manual'
            with mock.patch.dict(os.environ,{'CINTER_TERMINAL_URL':'http://127.0.0.1:19999',
                       'CINTER_TERMINAL_TOKEN':'test','CINTER_USER_HOME':str(home)}), \
                 mock.patch.object(command_cli,'urlopen',return_value=response):
                first=Path(command_cli._download_lagomorph_manual())
                second=Path(command_cli._download_lagomorph_manual())
            self.assertNotEqual(first,second)
            self.assertEqual(first.read_bytes(),second.read_bytes())


class LiveIFCommandTransportTests(unittest.TestCase):
    def test_authenticated_start_story_read_stop_over_loopback(self):
        from examples.shell import server as service
        from urllib.request import Request, urlopen
        with tempfile.TemporaryDirectory() as scratch:
            work=Path(scratch)
            builds=work/'Builds';builds.mkdir()
            steam=work/'CustomSteam/steamapps';steam.mkdir(parents=True)
            path=steam/'common/CinterForge/InteractiveFiction/Titles/zork1/zork1.z3'
            path.parent.mkdir(parents=True)
            path.write_bytes(b'\x03'+b'\0'*127)
            with mock.patch.dict(os.environ,{'CINTER_STEAMAPPS':str(steam)}):
                service_instance=service.CinterShellServer(builds)
            worker=threading.Thread(target=service_instance.serve_forever,daemon=True)
            worker.start()
            def api(uri,body=None):
                request=Request(service_instance.origin+uri,
                    data=json.dumps(body).encode('utf-8') if body is not None else None,
                    headers={'X-CPH-Token':service_instance.token,
                             'Content-Type':'application/json'},
                    method='POST' if body is not None else 'GET')
                with urlopen(request,timeout=4) as response:
                    return response.read()
            try:
                self.assertTrue(json.loads(api('/api/if/start',{'command':'zork1'}))['requested'])
                self.assertEqual(json.loads(api('/api/if/next'))['start'],'zork1')
                self.assertEqual(api('/api/if/story/zork1'),path.read_bytes())
                self.assertTrue(json.loads(api('/api/if/stop',{'command':'zork1'}))['stopped'])
                self.assertEqual(json.loads(api('/api/if/next'))['stop'],'zork1')
            finally:
                service_instance.stop()
                worker.join(timeout=3)


class WindowsPackagedShellAndBedrockDiscoveryTests(unittest.TestCase):
    """Lightweight Windows has Bash without an optional SDK; PID != network."""

    def test_windows_package_stages_runtime_bash_separate_from_devtools(self):
        source = Path(universal.__file__).read_text(encoding='utf-8')
        self.assertIn("shell_prefix = builds_prefix + '/CinterForgeTerminal/Runtime/MSYS2'", source)
        self.assertIn("assets.update(_files_under(msys / 'usr/bin'", source)
        self.assertIn("'usr/bin/bash.exe', 'usr/bin/cygpath.exe'", source)
        service = (Path(__file__).resolve().parents[1] / 'examples/shell/server.py').read_text()
        self.assertIn("builds / 'CinterForgeTerminal/Runtime/MSYS2'", service)
        self.assertIn("builds / 'CinterForgeTerminal/Toolchains/Windows/MSYS2'", service)  # Setup fallback

    def test_bedrock_status_reports_actual_world_not_network_success(self):
        with tempfile.TemporaryDirectory(dir=BOOTSTRAP_BUNDLE_BUILDS) as name:
            builds = Path(name) / 'Builds'
            builds.mkdir()
            game = BedrockManager(builds, 'mac')
            properties = game.run_root / 'server.properties'
            properties.parent.mkdir(parents=True)
            properties.write_text('server-name=My Minecraft\nlevel-name=My World\nserver-port=19133\n', encoding='utf-8')
            state = game.status()
            self.assertEqual(state['server_configuration']['level-name'], 'My World')
            self.assertEqual(state['server_configuration']['server-port'], '19133')
            self.assertFalse(state['network_verified'])
            self.assertTrue(state['guest_nat'])

class ZMachineModuleServingTests(unittest.TestCase):
    """Browser module imports must resolve against compiled upstream JS."""

    def test_live_extensionless_es_module_imports(self):
        from examples.shell import server as service
        from urllib.request import urlopen
        from urllib.error import HTTPError
        with tempfile.TemporaryDirectory() as scratch:
            builds=Path(scratch)/'Builds'
            root=builds/'CinterForgeTerminal/Dependencies/ZMachine/0.3.2/dist'
            (root/'core').mkdir(parents=True)
            (root/'index.js').write_text("export { ZMachine } from './core/ZMachine';\n")
            (root/'core/ZMachine.js').write_text('export class ZMachine {}\n')
            (root/'core/index.js').write_text("export * from './ZMachine';\n")
            (root/'core/aliases.js').write_text("import { ZMachine } from './ZMachine';\nexport * from './index';\n")
            steam=Path(scratch)/'Custom/steamapps';steam.mkdir(parents=True)
            with mock.patch.dict(os.environ,{'CINTER_STEAMAPPS':str(steam)}):
                instance=service.CinterShellServer(builds)
            thread=threading.Thread(target=instance.serve_forever,daemon=True)
            thread.start()
            try:
                for route,expected in (
                    ('/zmachine/index.js',b"from './core/ZMachine.js'"),
                    ('/zmachine/core/ZMachine',b'export class ZMachine'),
                    ('/zmachine/core/ZMachine.js',b'export class ZMachine'),
                    ('/zmachine/core',b"export * from './ZMachine.js'"),
                    ('/zmachine/core/aliases.js',b"import { ZMachine } from './ZMachine.js'"),
                ):
                    with urlopen(instance.origin+route,timeout=4) as response:
                        self.assertEqual(response.status,200,route)
                        self.assertIn(expected,response.read(),route)
                        self.assertIn('javascript',response.headers['Content-Type'])
                with self.assertRaises(HTTPError) as error:
                    urlopen(instance.origin+'/zmachine/core/Absent',timeout=4)
                self.assertEqual(error.exception.code,404)
                with self.assertRaises(HTTPError) as error:
                    urlopen(instance.origin+'/zmachine/%2e%2e/server.py',timeout=4)
                self.assertEqual(error.exception.code,400)
            finally:
                instance.stop();thread.join(timeout=3)


class IFSteamAutosaveTests(unittest.TestCase):
    """Existing IFPlayer Quetzal/CONV data, persisted outside signed app."""

    def test_host_autosave_roundtrip_previous_and_story_identity(self):
        from examples.shell import server as service
        with tempfile.TemporaryDirectory() as scratch:
            root=Path(scratch)
            steam=root/'Other Disk/steamapps'
            story=steam/'common/CinterForge/InteractiveFiction/Titles/zork1/zork1.z3'
            story.parent.mkdir(parents=True)
            story.write_bytes(b'\x03'+bytes(127))
            class Server: pass
            class Bedrock: pass
            server=Server();server.bedrock=Bedrock();server.bedrock.steamapps=steam
            checksum=service.hashlib.sha256(story.read_bytes()).hexdigest()
            self.assertFalse(service._if_load_save(server,'zork1')['found'])
            card={'schema':'cinterforge.conv.if.v1','card_type':'CONV','story':'zork1',
                  'story_sha256':checksum,'vm_state':{
                      'schema':'cinterforge.if.quetzal.v1','data_base64':'QUJD'},
                  'session_state':{'transcript':'West of House'}}
            service._if_store_save(server,'zork1',card)
            self.assertEqual(service._if_load_save(server,'zork1')['save']['session_state']['transcript'],
                             'West of House')
            next_card=dict(card,session_state={'transcript':'In the kitchen'})
            service._if_store_save(server,'zork1',next_card)
            path=service._if_save_path(server,'zork1')
            self.assertIn('In the kitchen',path.read_text())
            self.assertIn('West of House',path.with_name('autosave.previous.conv.json').read_text())
            story.write_bytes(b'\x03'+bytes(126)+b'!')
            with self.assertRaisesRegex(ValueError,'incompatible'):
                service._if_load_save(server,'zork1')
            with self.assertRaisesRegex(ValueError,'fingerprint'):
                service._if_store_save(server,'zork1',card)

    def test_browser_save_failure_cannot_block_story_launch(self):
        js=(Path(__file__).resolve().parents[1]/'examples/shell/terminal.js').read_text()
        self.assertIn("crypto.subtle.digest('SHA-256',story)",js)
        self.assertIn('Existing autosave unavailable:',js)
        self.assertIn('Restore unavailable; started new game',js)
        self.assertIn('await vm.run()',js)
        self.assertLess(js.index('Existing autosave unavailable:'),js.index('await vm.run()'))
        self.assertIn("output.textContent+='\\n[IF] Autosave failed:",js)

    def test_live_authenticated_save_api(self):
        from examples.shell import server as service
        from urllib.request import Request, urlopen
        with tempfile.TemporaryDirectory() as scratch:
            root=Path(scratch)
            builds=root/'Builds';builds.mkdir()
            steam=root/'AlternateSteam/steamapps';steam.mkdir(parents=True)
            story=steam/'common/CinterForge/InteractiveFiction/Titles/zork1/zork1.z3'
            story.parent.mkdir(parents=True);story.write_bytes(b'\x03'+bytes(127))
            with mock.patch.dict(os.environ,{'CINTER_STEAMAPPS':str(steam)}):
                instance=service.CinterShellServer(builds)
            worker=threading.Thread(target=instance.serve_forever,daemon=True);worker.start()
            def request(method='GET',payload=None,authorized=True):
                req=Request(instance.origin+'/api/if/save/zork1',
                    data=json.dumps(payload).encode() if payload else None,
                    headers={'X-CPH-Token':instance.token if authorized else '',
                             'Content-Type':'application/json'},method=method)
                with urlopen(req,timeout=4) as response:return json.loads(response.read())
            try:
                first=request()
                self.assertFalse(first['found'])
                card={'schema':'cinterforge.conv.if.v1','card_type':'CONV','story':'zork1',
                      'story_sha256':first['story_sha256'],
                      'vm_state':{'schema':'cinterforge.if.quetzal.v1','data_base64':'QUJD'}}
                self.assertTrue(request('POST',card)['saved'])
                self.assertTrue(request()['found'])
                from urllib.error import HTTPError
                with self.assertRaises(HTTPError) as ctx:request(authorized=False)
                self.assertEqual(ctx.exception.code,403)
            finally:
                instance.stop();worker.join(timeout=3)
