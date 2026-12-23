import unittest
import json
from unittest.mock import Mock, patch

from axure_mcp import server
from axure_mcp.ops import Axure
from axure_mcp.ops import AxureError


class WindowsWidgetTests(unittest.TestCase):
    def test_status_reports_startup_dialog_without_dismissing_it(self):
        app = Mock()
        app.compatibility = None
        app.b.ping.return_value = {'pid': 123}
        app.b.dialogs.return_value = [{'title': 'Warning', 'text': 'recovery prompt'}]
        app._doc.return_value = {'displayName': 'Untitled'}
        app.file_name.return_value = 'untitled.rp'
        with patch.object(server, '_app', return_value=app), patch.object(server, '_pages', return_value=[]), \
                patch.object(server, 'discover', return_value={}), patch('axure_mcp.state.last_file', return_value=None):
            result = json.loads(server.tool_axure_status({})['text'])
        self.assertEqual(result['blocking_dialogs'][0]['title'], 'Warning')
        app.b.dismiss_dialogs.assert_not_called()

    def test_connector_resize_updates_absolute_endpoint_caches(self):
        bridge = Mock()
        bridge.identity.return_value = {'type': 'Axure.DocumentModel.Objects.Connector'}
        bridge.ctor.side_effect = [{'$h': 10}, {'$h': 11}, {'$h': 12}]
        Axure(bridge=bridge).set_rect(1, 20, 30, 80, 40)
        self.assertEqual(bridge.ctor.call_args_list[-1].args[1], [100.0, 70.0])
        bridge.set_on.assert_any_call(1, 'StartPoint', {'$h': 11})
        bridge.set_on.assert_any_call(1, 'EndPoint', {'$h': 12})

    def test_rich_text_uses_model_setter_to_invalidate_rendered_caption(self):
        bridge = Mock()
        app = Axure(bridge=bridge)
        app.resolve_widget = Mock(return_value=10)
        result = app.set_rich_text(1, name='paragraph', paragraphs=['第一段', '第二段'])
        bridge.set_on.assert_called_once_with(10, 'Text', '第一段\n第二段')
        self.assertEqual(result['mode'], 'rich-text')

    def test_whole_group_copy_is_blocked_before_native_paste(self):
        bridge = Mock()
        bridge.identity.return_value = {'id': 1, 'type': 'Axure.DocumentModel.Objects.Layer'}
        bridge.ping.return_value = {'pid': 123}
        app = Axure(bridge=bridge)
        app.resolve_widget = Mock(return_value=10)
        app.file_name = Mock(return_value='owned-test.rp')
        app.widgets = Mock(return_value=[{'handle': 20}])
        with patch('axure_mcp.windows_copy.inventory', return_value={1: {
                'handle': 10, 'type': 'Axure.DocumentModel.Objects.Layer', 'parent': None}}), \
                self.assertRaisesRegex(AxureError, 'Whole-group'):
            app.copy_widget(1, name='source')
        bridge.invoke_on.assert_not_called()
        bridge.ctor.assert_not_called()
        bridge.set_on.assert_not_called()

    def test_inline_link_is_rejected_before_constructing_a_native_object(self):
        bridge = Mock()
        with self.assertRaisesRegex(AxureError, 'rich-text owner'):
            Axure(bridge=bridge).add_widget(1, 'textlink', text='link')
        self.assertEqual(bridge.mock_calls, [])

    def test_connector_path_exists_before_any_geometry_access(self):
        bridge = Mock()
        bridge.ctor.side_effect = [{'$h': 10}, {'$h': 11}, {'$h': 12}, {'$h': 13}]
        app = Axure(bridge=bridge)
        def geometry(*args):
            writes = [(c.args[1], c.args[2]) for c in bridge.set_on.call_args_list]
            self.assertIn(('Segments', {'$arr': [{'$h': 13}]}), writes)
            self.assertIn(('Initialized', True), writes)
            self.assertIn(('StartPoint', {'$h': 11}), writes)
            self.assertIn(('EndPoint', {'$h': 12}), writes)
        app.set_rect = Mock(side_effect=geometry)
        app._insert_widget = Mock(return_value=99)
        result = app.add_widget(1, 'connector', name='connection', x=20, y=30, width=80, height=40)
        self.assertEqual(result, 99)
        app.set_rect.assert_called_once_with(10, 20, 30, 80, 40)
        self.assertEqual(bridge.ctor.call_args_list[2].args[1], [80.0, 40.0])


if __name__ == '__main__': unittest.main()
