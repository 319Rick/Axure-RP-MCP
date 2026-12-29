import unittest
from unittest.mock import Mock, patch

from axure_mcp.ops import Axure, AxureError, WIDGET_TYPES


class TableBridge:
    def __init__(self):
        self.rows, self.columns = 2, 2
        self.writes, self.invokes = [], []
        self.incomplete = False
        self.values = {}
        self.heights, self.widths = [30, 30], [90, 90]
        self.blocked = False

    def ping(self): return {'pid': 42}
    def dialogs(self): return ['busy'] if self.blocked else []
    def identity(self, handle): return {'type': WIDGET_TYPES['table'], 'id': 'grid'}

    def get_on(self, handle, name):
        if 'Border' in name:
            return 1 if name.endswith('Width') else {'$h': 600, 'str': 'implicit'}
        if name == 'RichTextPanel':
            return {'$h': handle}
        if name == 'AttributedString':
            return {'$h': handle, 'text': self.values.get(handle, '')}
        if name == 'Text':
            return self.values.get(handle, '')
        return {'Rows': self.rows, 'Columns': self.columns, 'AllTableCells': {'$h': 30},
                'RowHeights': {'$h': 31}, 'ColumnWidths': {'$h': 32}}[name]

    def iter(self, handle, limit):
        if handle == 31:
            return self.heights
        if handle == 32:
            return self.widths
        count = self.rows * self.columns - int(self.incomplete)
        return [{'$h': 1000+i} for i in range(min(limit, count))]

    def set_on(self, handle, name, value):
        self.writes.append((handle, name, value))
        if name in ('Rows', 'Columns'):
            width = self.columns if name == 'Rows' else value
            height = self.rows if name == 'Columns' else value
            self.values = {1000 + row * width + col: self.values.get(1000 + row * self.columns + col, '')
                           for row in range(min(height, self.rows)) for col in range(min(width, self.columns))}
        if name == 'Rows':
            self.rows = value
            self.heights = [30] * value
        elif name == 'Columns':
            self.columns = value
            self.widths = [90] * value
        else:
            self.values[handle] = value['text'] if name == 'AttributedString' else value

    def invoke_on(self, handle, method, args):
        self.invokes.append((handle, method, args))
        if method == 'set_RowHeights':
            self.heights = args[0]['$arr']
        else:
            self.widths[args[0]] = args[1]


class WindowsTableTests(unittest.TestCase):
    def app(self):
        bridge = TableBridge()
        # The collection model has no editor object graph. Supply an empty
        # native payload unless the test explicitly models capture/replay.
        snapshot = patch('axure_mcp.windows_table.RemovedCell.capture', return_value=Mock())
        snapshot.start()
        self.addCleanup(snapshot.stop)
        app = Axure(bridge=bridge)
        app.file_name = lambda: 'fixture.rp'
        app.resolve_widget = lambda *args, **kwargs: 10
        app.widget_info = lambda handle: {'Name': 'table'}
        return app, bridge

    def test_partial_resize_and_text_failure_restore_the_snapshot(self):
        for size in (1, 2, 3):
            with self.subTest(size=size):
                app, bridge = self.app()
                app.set_table(1, data=[['A', 'B'], ['C', 'D']],
                              row_heights=[32, 42], column_widths=[80, 97])
                write = bridge.set_on

                def interrupt(handle, field, value):
                    write(handle, field, value)
                    if value == 'fault':
                        raise RuntimeError('injected')

                bridge.set_on = interrupt
                with self.assertRaisesRegex(AxureError, 'text restored'):
                    app.set_table(1, rows=size, columns=size, data=[['fault']],
                                  row_heights=[40] * size, column_widths=[60] * size)
                self.assertEqual((bridge.rows, bridge.columns), (2, 2))
                self.assertEqual(bridge.heights, [32, 42])
                self.assertEqual(bridge.widths, [80, 97])
                self.assertEqual([bridge.values[1000+i] for i in range(4)], list('ABCD'))

    def test_shrink_is_deferred_until_reversible_writes_are_verified(self):
        app, bridge = self.app()
        write = bridge.set_on

        def fail_text(handle, prop, value):
            write(handle, prop, value)
            if prop == 'Text' and value == 'fault':
                raise RuntimeError('write interrupted')

        bridge.set_on = fail_text
        with self.assertRaisesRegex(AxureError, 'text restored'):
            app.set_table(1, rows=1, columns=1, data=[['fault']])
        self.assertFalse(any(prop in ('Rows', 'Columns') for _, prop, _ in bridge.writes))

    def test_post_trim_failure_replays_only_actually_deleted_coordinates(self):
        for field, deleted in [('Rows', [1002, 1003]), ('Columns', [1001, 1002, 1003])]:
            with self.subTest(field=field):
                app, bridge = self.app()
                write = bridge.set_on
                calls = []

                def after_trim(handle, prop, value):
                    write(handle, prop, value)
                    if prop == field and value == 1:
                        raise RuntimeError('post-trim fault')

                def capture(app, handle):
                    saved = Mock()
                    saved.restore.side_effect = lambda app, dest, guard: calls.append(dest)
                    return saved

                bridge.set_on = after_trim
                with patch('axure_mcp.windows_table.RemovedCell.capture', side_effect=capture):
                    with self.assertRaisesRegex(AxureError, 'text restored'):
                        app.set_table(1, rows=1, columns=1)
                self.assertEqual(sorted(calls), deleted)
                self.assertEqual((bridge.rows, bridge.columns), (2, 2))

    def test_unsupported_trim_snapshot_stops_before_any_native_change(self):
        app, bridge = self.app()
        with patch('axure_mcp.windows_table.RemovedCell.capture', side_effect=AxureError('snapshot rejected')):
            with self.assertRaisesRegex(AxureError, 'snapshot rejected'):
                app.set_table(1, rows=1, columns=1, data=[['changed']])
        self.assertEqual(bridge.writes, [])
        self.assertEqual(bridge.invokes, [])

    def test_failed_interaction_rebuild_is_never_reported_as_a_complete_rollback(self):
        app, bridge = self.app()
        write = bridge.set_on

        def fail_after_trim(handle, prop, value):
            write(handle, prop, value)
            if prop == 'Columns' and value == 1:
                raise RuntimeError('post-trim error')

        bridge.set_on = fail_after_trim
        saved = Mock()
        saved.restore.side_effect = AxureError('interaction mismatch')
        with patch('axure_mcp.windows_table.RemovedCell.capture', return_value=saved):
            with self.assertRaisesRegex(AxureError, 'recovery incomplete.*interaction mismatch'):
                app.set_table(1, rows=1, columns=1)
        self.assertEqual((bridge.rows, bridge.columns), (2, 2))

    def test_recovery_keeps_case_order_and_native_action_arguments(self):
        from axure_mcp.windows_table_cells import restore_events
        app, bridge = self.app()
        calls = []
        app._ix_map = lambda handle: 400
        get = bridge.get_on
        bridge.get_on = lambda handle, prop: {'$h': 41} if prop == 'Tree' else get(handle, prop)

        def insert(ix, method, args):
            calls.append((ix, args[1]['$h'], args[2], args[3]['$h']))
            return {'$h': len(calls) + 41}

        bridge.invoke_on = insert
        pin = Mock()
        restore_events(app, 1000, [(90, [(110, [11, 12]), (120, [13])]), (91, [])], pin)
        self.assertEqual(calls, [(400, 41, 0, 90), (400, 42, 0, 110),
                                 (400, 43, 0, 11), (400, 43, 1, 12),
                                 (400, 42, 1, 120), (400, 46, 0, 13),
                                 (400, 41, 1, 91)])
        self.assertEqual(pin.call_count, len(calls))

    def test_unexpected_interactions_stop_cell_recovery_before_another_event_is_added(self):
        from axure_mcp.windows_table_cells import RemovedCell
        app = Mock()
        app.b.get_on.side_effect = lambda h, k: {'Name': 'line', 'RichTextPanel': {'$h': 17}}[k]
        app.interactions.return_value = [{'type': 'changed'}]
        removed = RemovedCell({'$h': 31}, {}, {}, [], ('line', 'text', {}, [{'type': 'original'}]))
        with self.assertRaisesRegex(AxureError, 'existing cell interaction'):
            removed.restore(app, 11, Mock())
        app.b.invoke_on.assert_not_called()

    def test_cell_recovery_cannot_succeed_with_a_missing_click_case(self):
        from axure_mcp.windows_table_cells import RemovedCell
        app = Mock()
        fields = {'Name': 'fee', 'Text': 'old', 'RichTextPanel': {'$h': 23}}
        app.b.get_on.side_effect = lambda h, key: fields[key]
        app.interactions.side_effect = [[], [], []]
        app._style_summary.return_value = {}
        removed = RemovedCell({'$h': 33}, {}, {}, [], ('fee', 'old', {}, [{'type': 'OnClick'}]))
        with patch('axure_mcp.windows_table_cells.restore_events') as insert:
            with self.assertRaisesRegex(AxureError, 'interaction mismatch'):
                removed.restore(app, 11, Mock())
            insert.assert_called_once()

    def test_native_snapshot_rejects_partial_event_payloads_before_trimming(self):
        from axure_mcp.windows_table_cells import children
        bridge = Mock()
        bridge.invoke_on.return_value = {'$h': 7}
        for entries in ([None], [{}], [{'$h': 22}] * 501):
            bridge.iter.return_value = entries
            with self.assertRaises(AxureError):
                children(bridge, 10, 'enumerate', 15)
        bridge.set_on.assert_not_called()

    def test_native_text_replacement_restores_the_original_custom_border(self):
        app, bridge = self.app()
        get = bridge.get_on
        write = bridge.set_on
        edge = 4

        def get_cell(handle, prop):
            if handle == 1000 and prop == 'RightBorderWidth':
                return edge
            return get(handle, prop)

        def write_cell(handle, prop, value):
            nonlocal edge
            if prop == 'RightBorderWidth':
                edge = value
                return
            write(handle, prop, value)
            if prop in ('Text', 'AttributedString'):
                edge = 1

        bridge.get_on, bridge.set_on = get_cell, write_cell
        app.set_table(1, data=[['changed']], rows=2, columns=2)
        self.assertEqual(edge, 4)

    def test_dimension_failure_after_native_resize_recovers_both_axes(self):
        app, bridge = self.app()
        invoke = bridge.invoke_on
        interrupted = False

        def fail_once(handle, method, args):
            nonlocal interrupted
            invoke(handle, method, args)
            if method == app.win_symbols['table_column_width'] and not interrupted:
                interrupted = True
                raise RuntimeError('interruption after resize')

        bridge.invoke_on = fail_once
        with self.assertRaisesRegex(AxureError, 'text restored'):
            app.set_table(1, row_heights=[50, 58], column_widths=[140, 200])
        self.assertEqual(bridge.heights, [30, 30])
        self.assertEqual(bridge.widths, [90, 90])

    def test_dialog_during_write_stops_recovery(self):
        app, bridge = self.app()
        write = bridge.set_on

        def interrupt(handle, field, value):
            write(handle, field, value)
            bridge.blocked = True
            raise RuntimeError('dialog')

        bridge.set_on = interrupt
        with self.assertRaisesRegex(AxureError, 'recovery incomplete'):
            app.set_table(1, data=[['one', 'two'], ['three', 'four']])
        self.assertEqual(len(bridge.writes), 1)

    def test_conflicting_text_is_preserved(self):
        app, bridge = self.app()
        bridge.values[1000] = 'previous'

        def changed(handle, field, value):
            bridge.values[handle] = 'external'
            raise RuntimeError('lost connection')

        bridge.set_on = changed
        with self.assertRaisesRegex(AxureError, 'recovery incomplete'):
            app.set_table(1, rows=2, columns=2, data=[['own']])
        self.assertEqual(bridge.values[1000], 'external')

    def test_column_widths_use_the_native_resize_table_flag(self):
        app, bridge = self.app()
        result = app.set_table(1, column_widths=[60, 90], row_heights=[30, 44])
        self.assertEqual(result['cells_written'], 0)
        self.assertIn((10, 'XNU8', [0, 60.0, True]), bridge.invokes)
        self.assertIn((10, 'XNU8', [1, 90.0, True]), bridge.invokes)
        self.assertEqual(bridge.writes, [])

    def test_more_than_two_thousand_cells_are_not_silently_truncated(self):
        app, bridge = self.app()
        result = app.set_table(1, rows=1, columns=2001, data=[['cell']*2001])
        self.assertEqual(result['cells_written'], 2001)
        self.assertEqual(sum(name == 'Text' for _, name, _ in bridge.writes), 2001)

    def test_invalid_dimensions_data_and_sizes_do_not_mutate_the_table(self):
        for values in [{'rows': True}, {'rows': 0}, {'columns': -1},
                       {'rows': 101, 'columns': 100}, {'rows': 1, 'columns': 1, 'data': [['a', 'b']]},
                       {'row_heights': [30]}, {'column_widths': [60, float('nan')]},
                       {'data': [[None]]}]:
            with self.subTest(values=values):
                app, bridge = self.app()
                with self.assertRaises(AxureError): app.set_table(1, **values)
                self.assertEqual(bridge.writes, [])
                self.assertEqual(bridge.invokes, [])

    def test_incomplete_cell_collection_never_gets_partial_text_writes(self):
        app, bridge = self.app()
        bridge.incomplete = True
        with self.assertRaisesRegex(AxureError, 'cell collection'):
            app.set_table(1, data=[['a', 'b'], ['c', 'd']])
        self.assertEqual(bridge.writes, [])

    def test_incomplete_table_snapshot_cannot_be_used_to_verify_copy(self):
        app, bridge = self.app()
        bridge.incomplete = True
        with self.assertRaisesRegex(AxureError, 'readback is incomplete'):
            app.widget_content(10)

    def test_incomplete_list_snapshot_cannot_be_used_to_verify_copy(self):
        bridge = Mock()
        bridge.identity.return_value = {'type': WIDGET_TYPES['droplist']}
        bridge.get_on.side_effect = lambda handle, name: {'$h': 20} if name == 'Options' else 2
        bridge.iter.return_value = [{'$h': 30}]
        with self.assertRaisesRegex(AxureError, 'readback is incomplete'):
            Axure(bridge=bridge).widget_content(10)
        bridge.invoke_on.assert_not_called()


if __name__ == '__main__': unittest.main()
