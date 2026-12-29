import contextlib
import copy
from dataclasses import replace
import io
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from axure_mcp import server
from axure_mcp.compatibility import CompatibilityError, inspect_windows, runtime_identity
from axure_mcp.ops import Axure
from axure_mcp.windows_profiles import BASELINE

FIXTURE = json.loads((Path(__file__).parent / 'fixtures/windows-4150-members.json').read_text(encoding='utf-8'))


class MetadataBridge:
    def __init__(self):
        self.runtime = copy.deepcopy(FIXTURE['runtime'])
        self.metadata = copy.deepcopy(FIXTURE['members'])
        self.requests = []
        self.closed = False
        self.docs = Mock(side_effect=AssertionError('No document access during compatibility checks'))

    def connect(self): return self
    def ping(self): return dict(self.runtime)
    def close(self): self.closed = True
    def __enter__(self): return self.connect()
    def __exit__(self, *args): self.close()

    def raw(self, request):
        self.requests.append(request)
        if request['op'] != 'members':
            raise AssertionError('Diagnostics must only read metadata')
        return {'ok': True, 'result': self.metadata[request['type']]}


class CompatibilityTests(unittest.TestCase):
    def test_recorded_4150_signatures_pass_without_opening_document(self):
        bridge = MetadataBridge()
        report = inspect_windows(bridge)
        self.assertTrue(report['documentAccessAllowed'])
        self.assertEqual(report['profile'], 'windows-11.0.0.4150')
        self.assertEqual(len(report['checks']), 16)
        self.assertEqual(len(bridge.requests), 6)
        bridge.docs.assert_not_called()

    def test_new_version_is_not_assumed_compatible(self):
        for version in ['11.0.0.4151', '12.0.0.1', '11.0.0.4150-preview', None]:
            with self.subTest(version=version):
                bridge = MetadataBridge()
                bridge.runtime['appVersion'] = version
                self.assertFalse(inspect_windows(bridge)['documentAccessAllowed'])
                self.assertEqual(bridge.requests, [])
                bridge.docs.assert_not_called()

    def test_unknown_host_or_clr_is_blocked_before_metadata_access(self):
        for key, value in [('entry', 'UnknownApp'), ('platform', 'macos'), ('clr', '11.0.0'), ('hostRole', 'mcp-server')]:
            with self.subTest(key=key):
                bridge = MetadataBridge()
                bridge.runtime[key] = value
                self.assertFalse(inspect_windows(bridge)['documentAccessAllowed'])
                self.assertEqual(bridge.requests, [])

    def test_clr_patch_does_not_require_duplicate_symbol_table(self):
        bridge = MetadataBridge()
        bridge.runtime['clr'] = '10.0.11'
        self.assertTrue(inspect_windows(bridge)['documentAccessAllowed'])

    def test_same_arity_changed_parameter_type_is_rejected(self):
        bridge = MetadataBridge()
        method = bridge.metadata['Axure.McpServer.DocumentToolService']['methods'][0]
        method['params'] = ['System.Int32 documentId']
        report = inspect_windows(bridge)
        self.assertFalse(report['documentAccessAllowed'])
        self.assertFalse(next(c for c in report['checks'] if c['member'] == 'GetSitemap')['passed'])

    def test_changed_return_type_or_missing_save_is_rejected(self):
        bridge = MetadataBridge()
        bridge.metadata['HNR1.LNRH']['methods'][0]['returns'] = 'System.Object'
        bridge.metadata['pt2i.gt2C']['methods'] = []
        report = inspect_windows(bridge)
        self.assertFalse(report['documentAccessAllowed'])
        self.assertEqual(sum(not c['passed'] for c in report['checks']), 2)

    def test_wrong_resolved_type_is_rejected(self):
        bridge = MetadataBridge()
        bridge.metadata['etOx.stOK']['type'] = 'other.stOK'
        self.assertFalse(inspect_windows(bridge)['documentAccessAllowed'])

    def test_metadata_error_does_not_dismiss_dialogs(self):
        bridge = MetadataBridge()
        bridge.raw = Mock(return_value={'ok': False, 'error': 'missing member'})
        report = inspect_windows(bridge)
        self.assertFalse(report['documentAccessAllowed'])
        self.assertTrue(all(c['error'] == 'missing member' for c in report['checks']))
        self.assertTrue(all(c.args[0]['op'] == 'members' for c in bridge.raw.call_args_list))
        bridge.docs.assert_not_called()

    def test_windows_adapter_is_selected_only_after_contracts_pass(self):
        bridge = MetadataBridge()
        with patch.object(server, 'Bridge', return_value=bridge):
            app = server._connect_app()
        self.assertIsInstance(app, Axure)
        self.assertEqual(app.win_symbols['serializer_type'], 'pt2i.gt2C')
        self.assertEqual(app.runtime_identity, runtime_identity(bridge.runtime))
        bridge.docs.assert_not_called()

    def test_rejected_runtime_closes_socket_before_model_access(self):
        bridge = MetadataBridge()
        bridge.runtime['appVersion'] = '11.0.0.9999'
        with patch.object(server, 'Bridge', return_value=bridge), self.assertRaises(CompatibilityError):
            server._connect_app()
        self.assertTrue(bridge.closed)
        bridge.docs.assert_not_called()

    def test_blocked_write_does_not_call_handler_or_autolaunch(self):
        bridge = MetadataBridge()
        bridge.runtime['appVersion'] = '11.0.0.9999'
        handler = Mock()
        output = io.StringIO()
        with patch.dict(server._CONNECTION, {'app': None}, clear=True), \
                patch.object(server, 'Bridge', return_value=bridge), \
                patch.object(server, 'bridge_lock', contextlib.nullcontext), \
                patch.dict(server.HANDLERS, {'axure_add_widget': handler}), \
                patch('axure_mcp.launcher.launch') as launch, \
                contextlib.redirect_stdout(output):
            server.handle_request({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                                   'params': {'name': 'axure_add_widget', 'arguments': {'kind': 'shape'}}})
        reply = json.loads(output.getvalue())
        self.assertTrue(reply['result']['isError'])
        self.assertIn('compatibility check failed', reply['result']['content'][0]['text'])
        handler.assert_not_called()
        launch.assert_not_called()
        bridge.docs.assert_not_called()

    def test_timeout_word_in_compatibility_failure_does_not_autolaunch(self):
        with patch.dict(server._CONNECTION, {'app': None}, clear=True), \
                patch.object(server, '_connect_app', side_effect=CompatibilityError('metadata timed out')), \
                patch('axure_mcp.launcher.launch') as launch, self.assertRaises(CompatibilityError):
            server._app()
        launch.assert_not_called()

    def test_runtime_change_discards_cached_model_handles(self):
        old = Mock()
        old.runtime_identity = runtime_identity(FIXTURE['runtime'])
        old.b.ping.return_value = {**FIXTURE['runtime'], 'pid': 999999}
        with patch.dict(server._CONNECTION, {'app': old}, clear=True), \
                patch.object(server, '_connect_app', side_effect=CompatibilityError('unknown restarted runtime')), \
                self.assertRaises(CompatibilityError):
            server._app()
        old.close.assert_called_once()

    def test_unknown_version_diagnostic_is_available_without_model_adapter(self):
        bridge = MetadataBridge()
        bridge.runtime['appVersion'] = '12.0.0.1'
        with patch.object(server, 'Bridge', return_value=bridge), \
                patch.object(server, '_app', side_effect=AssertionError('Do not resolve model')):
            result = json.loads(server.tool_axure_compatibility({})['text'])
        self.assertFalse(result['documentAccessAllowed'])
        self.assertTrue(bridge.closed)

    def test_page_access_uses_profile_roles_instead_of_inline_symbols(self):
        bridge = Mock()
        bridge.docs.return_value = [{'handle': 1, 'docHandle': 2}]
        bridge.invoke_on.return_value = {'$h': 99}
        profile = replace(BASELINE, symbols={**BASELINE.symbols, 'page_open': 'FutureOpen',
                                           'active_package': 'FuturePackage'})
        app = Axure(bridge=bridge, windows_profile=profile)
        self.assertEqual(app.open_page('page-id'), 99)
        self.assertEqual([c.args[1] for c in bridge.invoke_on.call_args_list], ['FuturePackage', 'FutureOpen', 'FuturePackage'])


if __name__ == '__main__':
    unittest.main()
