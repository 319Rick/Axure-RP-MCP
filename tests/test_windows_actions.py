import base64
import hashlib
import unittest
from unittest.mock import Mock

from axure_mcp.ops import Axure, AxureError, WIDGET_TYPES


class WindowsActionTests(unittest.TestCase):
    def app(self):
        bridge = Mock()
        app = Axure(bridge=bridge)
        app.resolve_widget = Mock(return_value=20)
        bridge.invoke_on.return_value = '11111111-2222-4333-8444-555555555555'
        bridge.identity.return_value = {'type': WIDGET_TYPES['image']}
        bridge.ctor.return_value = {'$h': 60}
        app._ix_map = Mock()
        app._action_target = Mock(return_value=31)
        return app, bridge

    def test_missing_or_invalid_image_rejects_batch_before_editing_interaction_tree(self):
        for data in (None, '', '%%%%'):
            with self.subTest(data=data):
                app, bridge = self.app()
                with self.assertRaises(AxureError):
                    app.add_actions(1, actions=[{'action':'set_image','target_widget':'target','image_base64':data}])
                app._ix_map.assert_not_called()
                bridge.ctor.assert_not_called()

    def test_image_action_passes_decoded_bytes_to_static_image_configuration(self):
        app, bridge = self.app(); app._interaction_image = Mock()
        app._build_action(1, 'set_image', target_widget='target', image_base64=base64.b64encode(b'new image').decode(), filename='fixture.png')
        app._interaction_image.assert_called_once_with(1, 60, 31, b'new image', 'fixture.png')

    def test_interaction_image_uses_an_automatic_cache_key(self):
        app, bridge = self.app(); app._interaction_info = Mock(return_value=30)
        bridge.invoke_on.return_value = {'$h': 40}
        bridge.ctor.side_effect = [{'$h': 50}, {'$h': 60}]
        app._interaction_image(1, 10, 20, b'new image', 'fixture.png')
        bridge.ctor.assert_any_call(app.win_symbols['image_type'], [{'$h':50}, 'fixture.png', None, False])
        bridge.set_on.assert_any_call(40, 'StaticImage', {'$h':60})
        bridge.set_on.assert_any_call(40, 'IsStaticImage', True)

    def test_invalid_styles_reject_batch_before_creating_events(self):
        for style in (None, {}, {'unsupported': 1}, {'opacity': 2}, {'fill':'not-a-color'}, {'font_size': float('nan')}):
            with self.subTest(style=style):
                app, bridge = self.app()
                with self.assertRaises(AxureError):
                    app.add_actions(1, actions=[{'action':'apply_style','target_widget':'target','style':style}])
                app._ix_map.assert_not_called()
                bridge.ctor.assert_not_called()

    def test_style_action_changes_its_own_style_not_the_target_style(self):
        app, bridge = self.app(); app._interaction_info = Mock(return_value=40); app._fill = Mock(return_value=70)
        bridge.get_on.return_value = {'$h':50}
        app._build_action(1, 'apply_style', target_widget='target', style={'fill':'#2563EB','opacity':.6})
        bridge.set_on.assert_any_call(50, 'Fill', {'$h':70})
        bridge.set_on.assert_any_call(50, 'Opacity', .6)
        self.assertFalse(any(call.args[0] == 20 for call in bridge.set_on.call_args_list))

    def test_frame_action_requires_an_inline_frame_and_a_destination(self):
        for correct_type, destination in [(False,'page'), (True,None)]:
            app, bridge = self.app()
            if correct_type: bridge.identity.return_value = {'type':WIDGET_TYPES['inlineframe']}
            with self.assertRaises(AxureError): app._build_action(1,'link_frame',target_widget='target',target_page_id=destination)
            bridge.ctor.assert_not_called()

    def test_frame_destination_is_associated_with_the_registered_frame_path(self):
        app, bridge = self.app(); app._page_link_target = Mock(return_value=80)
        bridge.identity.return_value = {'type':WIDGET_TYPES['inlineframe']}
        app._build_action(1,'link_frame',target_widget='target',target_page_id='page')
        bridge.invoke_on.assert_any_call(60, app.win_symbols['frame_link_target'], [{'$h':31},{'$h':80}])

    def test_zero_wait_is_preserved(self):
        app, bridge = self.app()
        app._build_action(1,'wait',wait_ms=0)
        bridge.set_on.assert_called_once_with(60,'WaitTime',0)

    def test_invalid_numeric_values_and_flags_are_rejected(self):
        for action, value in [('move',True),('rotate',float('inf')),('resize',-1),('set_opacity',2),('panel_order','0')]:
            app, bridge = self.app()
            with self.assertRaises(AxureError): app._build_action(1,action,target_widget='target',value=value)

    def test_tree_action_rejects_an_unrelated_widget(self):
        app, bridge = self.app()
        with self.assertRaisesRegex(AxureError, 'tree node'): app._build_action(1,'expand_collapse',target_widget='target',value=1)
        bridge.ctor.assert_not_called()

    def test_interaction_image_snapshot_contains_actual_byte_digest(self):
        app, bridge = self.app(); app._image_asset_bytes = Mock(return_value=b'new image')
        bridge.invoke_on.return_value = {'$h':30}
        bridge.iter.return_value = [{'$h':40}]
        def get(handle, name):
            return {'Count':1,'Key':'Normal','Value':{'$h':50},'IsStaticImage':True,'StaticImage':{'$h':60}}[name]
        bridge.get_on.side_effect = get
        result=app._interaction_image_summary(20)
        self.assertEqual(result,[{'state':'Normal','bytes':9,'sha256':hashlib.sha256(b'new image').hexdigest()}])

    def test_incomplete_interaction_image_collection_is_rejected(self):
        app, bridge = self.app();bridge.invoke_on.return_value={'$h':30};bridge.get_on.return_value=2;bridge.iter.return_value=[{'$h':40}]
        with self.assertRaisesRegex(AxureError,'readback is incomplete'): app._interaction_image_summary(20)


if __name__ == '__main__': unittest.main()
