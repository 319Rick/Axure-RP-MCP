import unittest
import json
from unittest.mock import Mock, patch

from axure_mcp import server
from axure_mcp.ops import Axure
from axure_mcp.ops import AxureError
from axure_mcp.client import BridgeError


class NativeMutationTests(unittest.TestCase):
    def test_save_rejects_all_pages_before_mutating_the_document(self):
        bridge = Mock()
        app = Axure(bridge=bridge)
        with self.assertRaisesRegex(AxureError, "save each edited page"):
            app.save(17, all_pages=True)
        self.assertEqual(bridge.mock_calls, [])

    def test_position_compares_native_identity_instead_of_ephemeral_bridge_handles(self):
        bridge=Mock();app=Axure(bridge=bridge)
        bridge.iter.return_value=[{'$h':10},{'$h':20}]
        bridge.identity.side_effect=lambda handle:{'id':{10:1,20:2,99:2}[handle]}
        self.assertEqual(app._position(1,99),1)

    def app(self):
        bridge = Mock()
        app = Axure(bridge=bridge)
        app._native_selection = Mock()
        app._command = Mock(return_value=200)
        app.resolve_widget = Mock(return_value=10)
        bridge.identity.return_value = {'id':1}
        bridge.get_on.side_effect = lambda handle, name: {10:'first',20:'second',30:'third',90:'other'}[handle]
        return app, bridge

    def test_delete_uses_native_command_and_removes_every_group_member(self):
        app, bridge = self.app()
        before={1:{'handle':10,'type':'group','parent':None},2:{'handle':20,'type':'button','parent':1},9:{'handle':90,'type':'button','parent':None}}
        with patch('axure_mcp.windows_copy.inventory',side_effect=[before,{9:before[9]}]), patch('axure_mcp.windows_copy._context'), patch('axure_mcp.windows_copy._check_context'):
            self.assertTrue(app.delete_widget(1,name='first'))
        app._native_selection.assert_called_once_with([10]);app._command.assert_called_once_with('Delete')
        bridge.invoke_on.assert_called_once_with(200,'RHhc')

    def test_partial_group_deletion_is_not_reported_as_success(self):
        app, bridge = self.app()
        before={1:{'handle':10,'type':'group','parent':None},2:{'handle':20,'type':'button','parent':1},9:{'handle':90,'type':'button','parent':None}}
        after={2:{**before[2],'parent':None},9:before[9]}
        with patch('axure_mcp.windows_copy.inventory',side_effect=[before,after]), patch('axure_mcp.windows_copy._context'), patch('axure_mcp.windows_copy._check_context'):
            with self.assertRaisesRegex(AxureError,'exactly the requested subtree'): app.delete_widget(1,name='first')

    def test_all_four_layer_actions_use_corresponding_native_commands(self):
        records={1:{'handle':10,'type':'button','parent':None},2:{'handle':20,'type':'button','parent':None}}
        for action, command in [('front','BringToFront'),('back','SendToBack'),('forward','BringForward'),('backward','SendBackward')]:
            app, bridge = self.app()
            with patch('axure_mcp.windows_copy.inventory',return_value=records), patch('axure_mcp.windows_copy._context'), patch('axure_mcp.windows_copy._check_context'):
                self.assertEqual(app.z_order(1,['first'],action),['first'])
            app._native_selection.assert_called_once_with([10]);app._command.assert_called_once_with(command)
            bridge.invoke_on.assert_called_once_with(200,'RHhc')

    def test_layer_sources_with_different_parents_are_rejected(self):
        app, bridge = self.app()
        records={1:{'handle':10,'type':'button','parent':None},2:{'handle':20,'type':'button','parent':9}}
        with patch('axure_mcp.windows_copy.inventory',return_value=records), patch('axure_mcp.windows_copy._context'):
            with self.assertRaisesRegex(AxureError,'same parent'):app.z_order(1,['first','second'])
        app._native_selection.assert_not_called()

    def test_page_style_reads_explicit_fill_without_using_stale_canvas(self):
        app, bridge = self.app();app.diagram=Mock(side_effect=AssertionError('Canvas cache should not be used'))
        values={(1,'MyStyle'):{'$h':10},(10,'Props'):{'$h':11},(11,'Count'):1,(12,'Name'):'FILL',(12,'Overridden'):True,(12,'Value'):{'$h':13}}
        bridge.get_on.side_effect=lambda handle,name:values[(handle,name)]
        bridge.iter.return_value=[{'$h':12}];bridge.identity.return_value={'str':'uHV0: EE,F2,FF--FF'}
        self.assertEqual(app.page_style(1),{'fill':'#EEF2FF','opacity':1.0})

    def test_page_style_without_override_uses_derived_fill(self):
        app, bridge = self.app();app.diagram=Mock(return_value=40)
        values={(1,'MyStyle'):{'$h':10},(10,'Props'):{'$h':11},(11,'Count'):0,(40,'Fill'):{'$h':13}}
        bridge.get_on.side_effect=lambda handle,name:values[(handle,name)]
        bridge.iter.return_value=[];bridge.identity.return_value={'str':'uHV0: FF,FF,FF--FF'}
        self.assertEqual(app.page_style(1)['fill'],'#FFFFFF')

    def test_incomplete_page_style_collection_is_rejected(self):
        app, bridge = self.app()
        bridge.get_on.side_effect=lambda handle,name:2 if name=='Count' else {'$h':10}
        bridge.iter.return_value=[{'$h':12}]
        with self.assertRaisesRegex(AxureError,'readback is incomplete'):app.page_style(1)


class WindowsWidgetTests(unittest.TestCase):
    def test_visibility_update_persists_initial_style_and_updates_editor_state(self):
        for visible in (False, True):
            bridge=Mock();app=Axure(bridge=bridge)
            app.resolve_widget=Mock(return_value=10)
            app._style_handle=Mock(return_value=20)
            app.set_rect=Mock()
            app.widget_info=Mock(return_value={'InitialVisible':visible})
            result=app.update_widget(1,handle=10,x=0,y=0,width=50,height=30,visible=visible)
            self.assertEqual(result['InitialVisible'],visible)
            bridge.set_on.assert_any_call(20,'Visible',visible)
            bridge.set_on.assert_any_call(10,'Visible',visible)

    def test_widget_info_keeps_editor_visibility_separate_from_initial_state(self):
        bridge=Mock();app=Axure(bridge=bridge);app._style_handle=Mock(return_value=20)
        bridge.get_on.side_effect=lambda handle,prop: False if handle==20 and prop=='Visible' else (True if prop=='Visible' else None)
        info=app.widget_info(10)
        self.assertTrue(info['Visible'])
        self.assertFalse(info['InitialVisible'])

    def test_empty_interactions_do_not_scan_the_entire_page(self):
        bridge=Mock();app=Axure(bridge=bridge)
        app._ix_map=Mock(return_value=10)
        app.active_package=Mock(side_effect=AssertionError('Empty interactions must not scan page objects'))
        bridge.invoke_on.return_value={'$h':20};bridge.iter.return_value=[]
        self.assertEqual(app.interactions(5),[])
        app.active_package.assert_not_called()

    def test_nonempty_interactions_still_read_event_cases(self):
        bridge=Mock();app=Axure(bridge=bridge)
        app._ix_map=Mock(return_value=10);app.active_package=Mock(return_value=1)
        app.objects=Mock(return_value=2);app._collect_handles=Mock(return_value=[])
        bridge.invoke_on.side_effect=lambda handle,method,args=None:{'$h':30 if method=='SJuj' else 40}
        bridge.iter.side_effect=lambda handle,limit:[{'$h':20}] if handle==30 else []
        bridge.get_on.return_value='OnClick'
        self.assertEqual(app.interactions(5),[{'type':'OnClick','cases':[]}])
        app.active_package.assert_called_once()

    def test_transparent_style_color_retains_alpha_for_roundtrip(self):
        bridge=Mock();app=Axure(bridge=bridge)
        def get(handle,name):
            if handle==1 and name=='Fill':return {'$h':10}
            if handle==20:return {'p5ex':0,'e5ee':171,'R5eM':205,'i5eC':239,'R':171,'B':239}[name]
            raise BridgeError('missing property')
        bridge.get_on.side_effect=get
        bridge.dump.return_value={'Color':{'$h':20}}
        result=app._style_summary(1)
        self.assertEqual(result['Fill'],'#ABCDEF')
        self.assertEqual(result['FillARGB'],'#00ABCDEF')

    def test_opaque_style_color_retains_existing_rgb_and_adds_argb(self):
        bridge=Mock();app=Axure(bridge=bridge)
        def get(handle,name):
            if handle==1 and name=='Fill':return {'$h':10}
            if handle==20:return {'p5ex':255,'e5ee':18,'R5eM':52,'i5eC':86,'R':18,'B':86}[name]
            raise BridgeError('missing property')
        bridge.get_on.side_effect=get
        bridge.dump.return_value={'Color':{'$h':20}}
        result=app._style_summary(1)
        self.assertEqual(result['Fill'],'#123456')
        self.assertEqual(result['FillARGB'],'#FF123456')

    def test_navigation_uses_an_independent_action_identity_and_explicit_page_target(self):
        bridge = Mock()
        app = Axure(bridge=bridge)
        page_id = '11111111-2222-4333-8444-555555555555'
        app.pages = Mock(return_value=[{'id': page_id}])
        bridge.ctor.side_effect = [{'$h': 20}, {'$h': 30}]
        handle, deferred = app._build_action(1, 'navigate', target_page_id=page_id)
        self.assertEqual(handle, 30)
        self.assertIsNone(deferred)
        bridge.ctor.assert_any_call('Axure.DocumentModel.Interaction.IxLinkWindowAction', [{'$h': 1}, 'Current'])
        bridge.set_on.assert_any_call(20, 'TargetType', 'Page')
        bridge.set_on.assert_any_call(20, 'TargetPagePackageId', {'$guid': page_id})
        bridge.set_on.assert_any_call(30, 'Target', {'$h': 20})

    def test_navigation_rejects_missing_or_invalid_destination_before_creating_native_objects(self):
        for page_id in ['not-a-uuid', '11111111-2222-4333-8444-555555555555']:
            bridge = Mock()
            app = Axure(bridge=bridge)
            app.pages = Mock(return_value=[])
            with self.assertRaises(AxureError): app._build_action(1, 'navigate', target_page_id=page_id)
            bridge.ctor.assert_not_called()

    def test_panel_state_expression_selects_value_mode(self):
        bridge = Mock()
        app = Axure(bridge=bridge)
        app._empty_scope = Mock(return_value=50)
        bridge.get_on.return_value = {'$h': 30}
        bridge.invoke_on.side_effect = lambda handle, method, args: {'$h': 40} if method == 'get_Item' else None
        app._apply_deferred(10, {'kind': 'panel_state', 'path': 20, 'state_text': '2'})
        bridge.invoke_on.assert_any_call(10, 'TNzl', [{'$h': 20}, '2', {'$h': 50}])
        bridge.set_on.assert_called_once_with(40, 'SetStateType', 'Value')

    def test_clear_interactions_removes_event_nodes_instead_of_event_payloads(self):
        bridge = Mock()
        app = Axure(bridge=bridge)
        app._ix_map = Mock(return_value=10)
        bridge.iter.return_value = [{'$h': 20}, {'$h': 21}]
        bridge.get_on.side_effect = lambda handle, name: {20: 'OnClick', 21: 'OnMouseOver'}[handle]
        bridge.invoke_on.side_effect = lambda handle, method, args=None: (
            {'$h': 15} if method == 'SJuj' else {'$h': {'OnClick': 30, 'OnMouseOver': 31}[args[0]]}
            if method == 'fJuI' else None)
        app.clear_interactions(5)
        bridge.invoke_on.assert_any_call(30, 'qJlx')
        bridge.invoke_on.assert_any_call(31, 'qJlx')
        self.assertFalse(any(c.args[0] in (20, 21) for c in bridge.invoke_on.call_args_list))

    def test_batch_interactions_preserve_the_requested_execution_order(self):
        bridge = Mock()
        app = Axure(bridge=bridge)
        app.resolve_widget = Mock(return_value=5)
        app._ix_map = Mock(return_value=10)
        app.widget_info = Mock(return_value={'Name': 'button'})
        app.interactions = Mock(return_value=[])
        app._build_action = Mock(side_effect=[(101, None), (102, None), (103, None)])
        bridge.get_on.return_value = {'$h': 20}
        bridge.ctor.return_value = {'$h': 35}
        bridge.invoke_on.side_effect = lambda handle, method, args: {'$h': 30 if method == 'fJuI' else 40}
        result = app.add_actions(1, actions=[{'action': 'wait'}, {'action': 'show_hide'}, {'action': 'navigate'}])
        inserts = [c.args[2] for c in bridge.invoke_on.call_args_list
                   if c.args[1] == 'TNFt' and c.args[2][-1] in [{'$h': 101}, {'$h': 102}, {'$h': 103}]]
        self.assertEqual([(args[2], args[3]['$h']) for args in inserts], [(0, 101), (1, 102), (2, 103)])
        self.assertEqual(result['actions'], 3)

    def test_group_uses_native_editor_without_removing_page_members(self):
        bridge = Mock()
        app = Axure(bridge=bridge)
        app._client = 99
        before = {1: {'handle': 10, 'type': 'button', 'parent': None},
                  2: {'handle': 20, 'type': 'textbox', 'parent': None}}
        after = {1: {**before[1], 'parent': 3}, 2: {**before[2], 'parent': 3},
                 3: {'handle': 30, 'type': 'Axure.DocumentModel.Objects.Layer', 'parent': None}}
        def get(handle, name):
            if name == 'Name': return {10: 'first', 20: 'second'}[handle]
            if name == 'Editor': return {'$h': 100}
            if name == 'Selection': return {'$h': 101}
            raise AssertionError((handle, name))
        bridge.get_on.side_effect = get
        app._box = Mock(return_value={'x': 10, 'y': 20, 'w': 100, 'h': 40})
        with patch('axure_mcp.windows_copy.inventory', side_effect=[before, after]):
            result = app.group(1, ['first', 'second'], 'created')
        self.assertEqual(result['name'], 'created')
        bridge.invoke_on.assert_any_call(100, 'Group')
        self.assertFalse(any(call.args[1] == 'Remove' for call in bridge.invoke_on.call_args_list))
        bridge.ctor.assert_not_called()

    def test_group_duplicate_inputs_are_rejected_without_bridge_calls(self):
        bridge = Mock()
        with self.assertRaises(AxureError):
            Axure(bridge=bridge).group(1, ['same', 'same'])
        self.assertEqual(bridge.mock_calls, [])

    def test_group_does_not_combine_a_parent_with_its_child(self):
        bridge = Mock()
        bridge.get_on.side_effect = lambda handle, name: {10: 'outer', 20: 'inner'}[handle]
        app = Axure(bridge=bridge)
        records = {1: {'handle': 10, 'type': 'layer', 'parent': None},
                   2: {'handle': 20, 'type': 'button', 'parent': 1}}
        with patch('axure_mcp.windows_copy.inventory', return_value=records), self.assertRaisesRegex(AxureError, 'same parent'):
            app.group(1, ['outer', 'inner'])
        bridge.invoke_on.assert_not_called()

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
        app._style_handle = Mock(return_value=20)
        result = app.set_rich_text(1, name='paragraph', paragraphs=['第一段', '第二段'])
        bridge.set_on.assert_called_once_with(10, 'Text', '第一段\n第二段')
        self.assertEqual(result['mode'], 'rich-text')

    def test_group_with_unverified_complex_child_is_blocked_before_native_paste(self):
        bridge = Mock()
        bridge.identity.return_value = {'id': 1, 'type': 'Axure.DocumentModel.Objects.Layer'}
        bridge.ping.return_value = {'pid': 123}
        app = Axure(bridge=bridge)
        app.resolve_widget = Mock(return_value=10)
        app.file_name = Mock(return_value='owned-test.rp')
        app.widgets = Mock(return_value=[{'handle': 20}])
        with patch('axure_mcp.windows_copy.inventory', return_value={1: {
                'handle': 10, 'type': 'Axure.DocumentModel.Objects.Layer', 'parent': None},
                2: {'handle': 20, 'type': 'Axure.DocumentModel.Objects.Repeater', 'parent': 1}}), \
                self.assertRaisesRegex(AxureError, 'Grouped copying'):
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
