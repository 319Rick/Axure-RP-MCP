"""Anonymous contract tests. No running desktop application is required."""
import unittest
from unittest.mock import Mock, patch

from axure_mcp import batch, server
from axure_mcp.ops import Axure, AxureError


def sample(name='primary', **other):
    return dict(name=name, kind='button', x=12, y=16, width=100, height=40) | other


def validate(rows, write=True, **kwargs):
    batch.validate(dict(page_name='Demo', widgets=rows, **kwargs), write, server._validate_value)


original_inspect = batch.inspect


class ScreenTests(unittest.TestCase):
    def setUp(self):
        self.app = Mock()
        self.app.b.dialogs.return_value = []
        self.app.pages.return_value = [{'id': 'p', 'name': 'Demo'}]
        self.app.open_page.return_value = 1
        self.app.b.identity.side_effect = lambda handle: {'id': str(handle)}
        self.app.add_widget.side_effect = [10, 11, 12]
        self.index = patch.object(batch, '_index', return_value={}).start()
        self.check = patch.object(batch, '_check_context').start()
        patch.object(batch, '_context', return_value=('runtime', 'sample.rp')).start()
        self.inspect = patch.object(batch, 'inspect', return_value={'ok': True}).start()
        self.addCleanup(patch.stopall)

    def run_batch(self, **args):
        values = dict(page_name='Demo', widgets=[sample()])
        values.update(args)
        validate(values['widgets'])
        return batch.execute(self.app, values, True, Mock())

    def test_remove_only_confirmed_widgets_in_reverse_order(self):
        self.index.side_effect = lambda app, page, before: before.update(records) or {}
        records = {'1': {'handle': 1, 'parent': None, 'type': 'existing'}}
        self.app.b.get_on.side_effect = lambda h, prop: {1: '', 10: 'primary', 11: 'second'}[h]

        def add(package, **kwargs):
            handle = 9 + len(records)
            records[str(handle)] = {'handle': handle, 'parent': None,
                                    'type': batch.WIDGET_TYPES[kwargs['kind']]}
            return handle

        self.app.add_widget.side_effect = add
        self.app.delete_widget.side_effect = lambda package, handle: records.pop(str(handle))
        self.inspect.side_effect = AxureError('read failed')
        with patch.object(batch, 'inventory', side_effect=lambda *a, **kw: records.copy()):
            with self.assertRaisesRegex(AxureError, 'membership verified'):
                self.run_batch(widgets=[sample(), sample('second')])
        self.assertEqual([c.kwargs['handle'] for c in self.app.delete_widget.call_args_list], [11, 10])
        self.assertEqual(list(records), ['1'])
        self.app.save.assert_not_called()

    def test_uncertain_name_and_multiple_insertions_do_not_allow_deletion(self):
        self.inspect.side_effect = AxureError('read failed')
        self.app.b.get_on.return_value = 'renamed'
        additions = {'10': {'handle': 14, 'parent': None, 'type': batch.WIDGET_TYPES['button']},
                     '99': {'handle': 15, 'parent': None, 'type': batch.WIDGET_TYPES['button']}}
        with patch.object(batch, 'inventory', return_value=additions):
            with self.assertRaisesRegex(AxureError, 'recovery incomplete'):
                self.run_batch()
        self.app.delete_widget.assert_not_called()
        self.app.save.assert_not_called()

    def test_save_timeout_never_triggers_destructive_cleanup(self):
        self.app.save.side_effect = TimeoutError()
        with self.assertRaisesRegex(AxureError, 'save outcome uncertain'):
            self.run_batch()
        self.app.delete_widget.assert_not_called()

    def test_process_switch_stops_recovery(self):
        self.inspect.side_effect = AxureError('interrupted')
        self.check.side_effect = [None] * 5 + [AxureError('changed')] * 3
        with self.assertRaisesRegex(AxureError, 'recovery incomplete'):
            self.run_batch()
        self.app.delete_widget.assert_not_called()
        self.app.save.assert_not_called()

    def test_windows_contract(self):
        self.assertIn('axure_verify_page', server.HANDLERS)
        self.assertIn('axure_batch_write', server.HANDLERS)
        contract = next(v for v in server.TOOLS if v['name'] == 'axure_add_interaction')
        mac = server._adapt_tool_for_mac(contract)
        self.assertNotIn('native_back', mac['inputSchema']['properties']['action']['enum'])
        self.assertIn('native_back', contract['inputSchema']['properties']['action']['enum'])

    def test_native_back_is_a_target_not_a_fixed_destination(self):
        bridge = Mock()
        bridge.ctor.side_effect = [{'$h': 31}, {'$h': 42}]
        action, setter = Axure(bridge=bridge)._build_action(7, 'native_back')
        self.assertEqual((action, setter), (42, None))
        bridge.set_on.assert_any_call(31, 'TargetType', 'BackUrl')
        bridge.set_on.assert_any_call(42, 'Target', {'$h': 31})

    def test_back_rejects_page(self):
        with self.assertRaises(AxureError):
            Axure(bridge=Mock())._build_action(1, 'native_back', target_page_id='unrelated')

    def test_write_requires_expected_document(self):
        with patch.object(server, '_expected_file', return_value=None), patch.object(server, '_app') as get:
            with self.assertRaises(AxureError):
                server.HANDLERS['axure_batch_write'](dict(page_name='Demo', widgets=[sample()]))
            get.assert_not_called()

    def test_missing_page_or_conflicting_selection(self):
        for props in ({}, {'page_name': 'Demo', 'page_id': 'p'}, {'page_name': ' '}):
            with self.subTest(props=props), self.assertRaises(AxureError):
                batch.validate(dict(widgets=[sample()], **props), True, server._validate_value)

    def test_limits_and_unknown_properties(self):
        for rows in ([], [sample(str(i)) for i in range(61)], [sample('A'), sample('a')],
                     [sample(' ')], [sample(unknown=True)], [sample(style={'fill': 'not-a-color'})],
                     [sample(visible=1)], [sample(width=0)], [sample(x=float('inf'))],
                     [{'name': 'missing'}], [sample(kind='group')], [sample(actions=[{}])],
                     [sample(actions=[{'action': 'native_back', 'wait_ms': 5}])],
                     [sample(actions=[{'action': 'wait', 'wait_ms': 1}]*13)]):
            with self.subTest(size=len(rows)), self.assertRaises(AxureError):
                validate(rows)

    def test_partial_expectations_read_only(self):
        validate([{'name': 'one', 'visible': False}], False, exact=True)
        with self.assertRaises(AxureError):
            validate([sample()], False, dry_run=True)

    def test_layout_contract(self):
        style = dict(align='left', valign='middle', padding=[12, 4, 8, 4], bold=True)
        validate([sample(style=style)])
        validate([dict(name='label', style=style)], write=False)
        for bad in (dict(align='top'), dict(valign='right'), dict(bold=1),
                    dict(padding=[]), dict(padding=[1, 2, 3, 4, 5]),
                    dict(padding=[1, -1, 0, 0]), dict(padding=[0, 1, True, 0])):
            with self.subTest(style=bad), self.assertRaises(AxureError):
                validate([sample(style=bad)])

    def test_layout_readback_reports_each_difference(self):
        self.index.return_value = {'label': [('label', {'handle': 12})]}
        self.app.widget_info.return_value = {}
        self.app.widget_style.return_value = dict(
            HorizontalAlignment='Near', VerticalAlignment='Center', Bold='FALSE',
            PaddingLeft=16, PaddingTop=0, PaddingRight=8, PaddingBottom=0)
        style = dict(align='left', valign='middle', padding=[16, 0, 8, 0], bold=False)
        row = dict(name='label', style=style)
        self.assertTrue(original_inspect(self.app, 1, [row], False)['ok'])
        style.update(align='right', bold=True, padding=[12, 0, 8, 6])
        errors = original_inspect(self.app, 1, [row], False)['mismatches']
        self.assertEqual({e['field'] for e in errors},
                         {'style.align', 'style.bold', 'style.PaddingLeft', 'style.PaddingBottom'})

    def test_dry_run_never_saves(self):
        self.assertFalse(self.run_batch(dry_run=True)['saved'])
        self.app.add_widget.assert_not_called()
        self.app.save.assert_not_called()

    def test_blocked_dialog_and_existing_names(self):
        self.app.b.dialogs.return_value = ['modal']
        with self.assertRaises(AxureError):
            self.run_batch()
        self.app.b.dialogs.return_value = []
        self.index.return_value = {'primary': [object()]}
        with self.assertRaises(AxureError):
            self.run_batch()
        self.app.add_widget.assert_not_called()

    def test_unresolved_forward_reference_blocks_whole_request(self):
        for a in ({'action': 'show_hide', 'target_widget': 'other', 'fade': 'Show'},
                  {'action': 'navigate', 'target_page_id': '11111111-1111-4111-8111-111111111111'}):
            with self.assertRaises(AxureError):
                self.run_batch(widgets=[sample(), sample('second', actions=[a])])
        self.app.add_widget.assert_not_called()

    def test_recheck_before_second_mutation(self):
        self.check.side_effect = [None, None, None, None, AxureError('switched')]
        with self.assertRaises(AxureError):
            self.run_batch(widgets=[sample(), sample('more')])
        self.assertEqual(self.app.add_widget.call_count, 1)
        self.app.save.assert_not_called()

    def test_forward_reference_and_one_save(self):
        actions = [{'action': 'show_hide', 'target_widget': 'other', 'fade': 'Hide'}]
        self.run_batch(widgets=[sample(actions=actions), sample('other', visible=False)])
        self.app.add_actions.assert_called_once_with(1, handle=10, event='OnClick', actions=actions)
        self.app.update_widget.assert_called_once_with(1, handle=11, visible=False)
        self.app.save.assert_called_once_with(1)

    def test_failed_readback_prevents_save(self):
        self.inspect.return_value = {'ok': False, 'mismatches': [{'field': 'text'}]}
        with self.assertRaisesRegex(AxureError, 'interrupted'):
            self.run_batch()
        self.app.save.assert_not_called()

    def test_missing_ambiguous_and_hidden(self):
        self.app.widget_count.return_value = 3
        item = ('x', {'handle': 2})
        self.index.return_value = {'x': [item], 'y': [item, item]}
        self.app.widget_info.return_value = {'Visible': True, 'InitialVisible': False}
        result = original_inspect(self.app, 1, [{'name': 'x', 'visible': False}, {'name': 'y'},
                                    {'name': 'z'}], True)
        self.assertEqual([m['name'] for m in result['mismatches']], ['y', 'z'])

    def test_navigation_must_be_terminal(self):
        with self.assertRaises(AxureError):
            validate([sample(actions=[{'action': 'native_back'}, {'action': 'native_back'}])])

    def test_forward_reference_checks_initial_state(self):
        row = sample(visible=False)
        self.index.return_value = {'primary': [('primary', {'handle': 10})]}
        self.app.widget_info.return_value = {'Visible': False}
        result = original_inspect(self.app, 1, [{'name': row['name'], 'visible': False}], False)
        self.assertFalse(result['ok'])

    def test_ambiguous_page_rejected(self):
        self.app.pages.return_value *= 2
        with self.assertRaises(AxureError):
            self.run_batch()
        self.app.add_widget.assert_not_called()

    def test_wrong_order_detected(self):
        self.index.return_value = {'primary': [('primary', {'handle': 10})]}
        self.app.interactions.return_value = [{'type': 'OnClick', 'cases': [
            {'actions': [{'targets': [{'link': {'type': 'BackUrl'}}]},
                         {'TypeName': 'WaitAction', 'EditorText': '300 ms'}]}]}]
        row = {'name': 'primary', 'actions': [
            {'action': 'wait', 'wait_ms': 300}, {'action': 'native_back'}]}
        self.assertFalse(original_inspect(self.app, 1, [row], False)['ok'])

    def test_back_is_distinct_from_page(self):
        target = {'targets': [{'link': {'type': 'BackUrl'}}]}
        self.assertTrue(batch._action_matches({'action': 'native_back'}, target))
        target['targets'][0]['link']['type'] = 'Page'
        self.assertFalse(batch._action_matches({'action': 'native_back'}, target))
