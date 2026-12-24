import unittest
from unittest.mock import Mock

from axure_mcp.ops import Axure, AxureError, WIDGET_TYPES


class TableBridge:
    def __init__(self):
        self.rows, self.columns = 2, 2
        self.writes, self.invokes = [], []
        self.incomplete = False
    def identity(self, handle): return {'type': WIDGET_TYPES['table']}
    def get_on(self, handle, name):
        return {'Rows': self.rows, 'Columns': self.columns, 'AllTableCells': {'$h': 30}}[name]
    def iter(self, handle, limit):
        count = self.rows * self.columns - int(self.incomplete)
        return [{'$h': 1000+i} for i in range(min(limit, count))]
    def set_on(self, handle, name, value):
        self.writes.append((handle, name, value))
        if name == 'Rows': self.rows = value
        elif name == 'Columns': self.columns = value
    def invoke_on(self, handle, method, args): self.invokes.append((handle, method, args))


class WindowsTableTests(unittest.TestCase):
    def app(self):
        bridge = TableBridge()
        app = Axure(bridge=bridge)
        app.resolve_widget = lambda *args, **kwargs: 10
        app.widget_info = lambda handle: {'Name': 'table'}
        return app, bridge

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
