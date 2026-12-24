import unittest

from axure_mcp.ops import AxureError, WIDGET_TYPES
from axure_mcp.windows_content import panel_content


class PanelModel:
    def __init__(self):
        self.b = self
        self.states = [100, 101]
        self.children = {100: [10], 101: [11]}
        self.kinds = {1: WIDGET_TYPES['dynamicpanel'], 10: WIDGET_TYPES['button'], 11: WIDGET_TYPES['button']}
        self.names = {100: '第一状态', 101: '第二状态', 10: 'first', 11: 'second'}
        self.texts = {10: 'visible content', 11: 'other state content'}
        self.truncate_states = False
        self.truncate_children = False
        self.reported_states = 2
    def identity(self, handle): return {'id': handle, 'type': self.kinds[handle]}
    def objects(self, package): return package + 1000
    def get_on(self, handle, name):
        if name == 'NumberOfPanelStates': return self.reported_states
        if name == 'SubDiagrams': return {'$h': 500}
        if name == 'Count': return len(self.children[handle - 1000])
        if name == 'Name': return self.names[handle]
        return {'Scrollbars': 'AsNeeded', 'IsFixed': True, 'HorizontalPinAlignment': 'Left',
                'VerticalPinAlignment': 'Top', 'HorizontalPinMargin': 12, 'VerticalPinMargin': 14,
                'KeepPinnedInFront': True, 'IsPercentWidth': False, 'FitToContent': False,
                'Propagate': False}[name]
    def iter(self, handle, limit):
        values = self.states if handle == 500 else self.children[handle - 1000]
        if (handle == 500 and self.truncate_states) or (handle != 500 and self.truncate_children): values = values[:-1]
        return [{'$h': value} for value in values[:limit]]
    def widget_info(self, handle): return {'Name': self.names[handle], 'Text': self.texts[handle], 'Visible': True}
    def _box(self, handle): return {'x': 5, 'y': 6, 'w': 100, 'h': 40}
    def widget_style(self, package, handle): return {'Fill': '#123456'}
    def interactions(self, handle): return []
    def widget_content(self, handle): return None


class WindowsPanelTests(unittest.TestCase):
    def test_all_states_and_panel_settings_are_captured(self):
        model = PanelModel()
        result = panel_content(model, 1)
        self.assertEqual([s['name'] for s in result['states']], ['第一状态', '第二状态'])
        self.assertEqual(result['states'][1]['widgets'][0]['text'], 'other state content')
        self.assertTrue(result['settings']['IsFixed'])
        self.assertEqual(result['settings']['HorizontalPinMargin'], 12)
        self.assertEqual(result['states'][0]['widgets'][0]['box']['x'], 5)

    def test_changes_to_another_state_change_the_snapshot(self):
        model = PanelModel()
        before = panel_content(model, 1)
        model.texts[11] = 'different content'
        self.assertNotEqual(panel_content(model, 1), before)

    def test_incomplete_states_are_rejected(self):
        model = PanelModel(); model.truncate_states = True
        with self.assertRaisesRegex(AxureError, 'state readback is incomplete'): panel_content(model, 1)

    def test_incomplete_state_objects_are_rejected(self):
        model = PanelModel(); model.truncate_children = True
        with self.assertRaisesRegex(AxureError, 'collection readback is incomplete'): panel_content(model, 1)

    def test_oversized_state_count_is_rejected(self):
        model = PanelModel(); model.reported_states = 201
        with self.assertRaisesRegex(AxureError, 'state count'): panel_content(model, 1)

    def test_total_object_budget_applies_across_states(self):
        with self.assertRaisesRegex(AxureError, '2000-object'): panel_content(PanelModel(), 1, budget=[1])

    def test_unsupported_child_is_rejected(self):
        model = PanelModel(); model.kinds[11] = WIDGET_TYPES['repeater']
        with self.assertRaisesRegex(AxureError, 'unverified child type'): panel_content(model, 1)

    def test_recursive_panel_is_rejected_without_unbounded_traversal(self):
        model = PanelModel(); model.children[101] = [1]; model.names[1] = 'cycle'; model.texts[1] = ''
        with self.assertRaisesRegex(AxureError, 'Cyclic dynamic panel'): panel_content(model, 1)


if __name__ == '__main__': unittest.main()
