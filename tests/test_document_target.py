import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from axure_mcp import server
from axure_mcp.ops import Axure, AxureError


class DocumentTargetTests(unittest.TestCase):
    def test_same_process_file_change_discards_cached_client_and_service(self):
        bridge = Mock()
        bridge.docs.return_value = [{'handle': 1, 'docHandle': 2, 'fileName': 'first.rp'}]
        bridge.ctor.side_effect = [{'$h': 3}, {'$h': 6}]
        app = Axure(bridge=bridge)
        self.assertEqual(app.service, 3)
        bridge.docs.return_value = [{'handle': 4, 'docHandle': 5, 'fileName': 'second.rp'}]
        with patch.dict(server._CONNECTION, {'app': app}, clear=True):
            self.assertIs(server._app(), app)
        self.assertEqual(app.service, 6)
        self.assertEqual(bridge.ctor.call_args.args[1], [{'$h': 4}])

    def test_ambiguous_windows_document_never_selects_the_first(self):
        bridge = Mock()
        bridge.docs.return_value = [{'handle': 1, 'docHandle': 2}, {'handle': 3, 'docHandle': 4}]
        with self.assertRaisesRegex(AxureError, 'unique Windows document'):
            Axure(bridge=bridge).pages()
        bridge.ctor.assert_not_called()
        bridge.invoke_on.assert_not_called()

    def test_closed_and_incomplete_documents_are_not_used(self):
        bridge = Mock()
        bridge.docs.return_value = [{'handle': 1, 'docHandle': 2, 'isClosed': True},
                                    {'handle': 3, 'docHandle': 4}]
        self.assertEqual(Axure(bridge=bridge).client, 3)
        bridge.docs.return_value = [{'handle': 1}]
        with self.assertRaisesRegex(AxureError, 'not loaded'):
            Axure(bridge=bridge).pages()
        bridge.ctor.assert_not_called()

    def test_open_file_discards_both_document_caches(self):
        bridge = Mock()
        bridge.docs.return_value = [{'handle': 1, 'docHandle': 2, 'fileName': 'next.rp'}]
        app = Axure(bridge=bridge)
        app._client, app._svc = 3, 4
        self.assertEqual(app.open_file('next.rp'), 'next.rp')
        self.assertIsNone(app._client)
        self.assertIsNone(app._svc)

    def dispatch(self, app, expected, name='axure_add_widget', args=None):
        handler, output = Mock(return_value=server._json({'ran': True})), io.StringIO()
        with patch.dict(os.environ, {'AXURE_EXPECTED_FILE': expected}), \
                patch.object(server, '_app', return_value=app), \
                patch.object(server, 'bridge_lock', contextlib.nullcontext), \
                patch.dict(server.HANDLERS, {name: handler}), \
                contextlib.redirect_stdout(output):
            server.handle_request({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                                   'params': {'name': name, 'arguments': args or {'kind': 'button'}}})
        return json.loads(output.getvalue())['result'], handler

    def test_wrong_project_blocks_write_before_handler(self):
        with tempfile.TemporaryDirectory() as folder:
            app = Mock()
            app.file_name.return_value = str(Path(folder) / 'other.rp')
            result, handler = self.dispatch(app, str(Path(folder) / 'wanted.rp'))
        self.assertTrue(result['isError'])
        self.assertIn('Target project mismatch', result['content'][0]['text'])
        handler.assert_not_called()

    def test_equivalent_absolute_path_is_accepted(self):
        with tempfile.TemporaryDirectory() as folder:
            app = Mock()
            app.file_name.return_value = str(Path(folder) / 'wanted.rp')
            result, handler = self.dispatch(app, str(Path(folder) / 'unused' / '..' / 'wanted.rp'))
        self.assertNotIn('isError', result)
        handler.assert_called_once()

    def test_empty_relative_and_unloaded_targets_are_blocked(self):
        with tempfile.TemporaryDirectory() as folder:
            app = Mock()
            app.file_name.return_value = ''
            for expected in ['', 'relative.rp', str(Path(folder) / 'wanted.rp')]:
                with self.subTest(expected=expected):
                    result, handler = self.dispatch(app, expected)
                    self.assertTrue(result['isError'])
                    handler.assert_not_called()

    def test_locked_open_file_cannot_switch_to_another_project(self):
        with tempfile.TemporaryDirectory() as folder:
            app = Mock()
            expected = str(Path(folder) / 'wanted.rp')
            app.file_name.return_value = expected
            result, handler = self.dispatch(app, expected, 'axure_open_file',
                                             {'path': str(Path(folder) / 'other.rp')})
        self.assertTrue(result['isError'])
        self.assertIn('cannot switch away', result['content'][0]['text'])
        handler.assert_not_called()

    def test_unconfigured_target_preserves_normal_operation(self):
        with patch.dict(os.environ, {}, clear=True):
            app = Mock()
            server._guard_target(app, 'axure_list_pages', {})
        app.file_name.assert_not_called()

    def test_locked_open_file_accepts_the_same_project(self):
        with tempfile.TemporaryDirectory() as folder:
            app = Mock()
            expected = str(Path(folder) / 'wanted.rp')
            app.file_name.return_value = expected
            result, handler = self.dispatch(app, expected, 'axure_open_file', {'path': expected})
        self.assertNotIn('isError', result)
        handler.assert_called_once()

    def test_status_keeps_diagnostics_available_for_a_mismatched_target(self):
        with tempfile.TemporaryDirectory() as folder:
            app = Mock()
            app._doc.return_value = {'displayName': 'other'}
            app.file_name.return_value = str(Path(folder) / 'other.rp')
            app.pages.return_value = []
            app.compatibility = None
            app.b.ping.return_value = {}
            app.b.dialogs.return_value = []
            with patch.dict(os.environ, {'AXURE_EXPECTED_FILE': str(Path(folder) / 'wanted.rp')}), \
                    patch.object(server, '_app', return_value=app), \
                    patch.object(server, 'discover', return_value={}), \
                    patch('axure_mcp.state.last_file', return_value=None):
                result = json.loads(server.tool_axure_status({})['text'])
        self.assertEqual(result['target'], {'configured': True, 'matches': False})
        app.save.assert_not_called()


if __name__ == '__main__':
    unittest.main()
