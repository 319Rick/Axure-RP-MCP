import copy
import unittest

from axure_mcp.client import BridgeError
from axure_mcp.ops import AxureError, WIDGET_TYPES
from axure_mcp.windows_copy import copy_widget, inventory
from axure_mcp.windows_profiles import BASELINE


class CopyModel:
    """Model partial insertion and ownership independently of the recovery implementation."""
    client = 200
    win_symbols = BASELINE.symbols

    def __init__(self, mode='success'):
        self.b = self
        self.mode = mode
        self.runtime = {'pid': 123, 'entry': 'AxureRP11', 'appVersion': '11.0.0.4150'}
        self.path = 'owned-test.rp'
        self.nodes = {
            1: self.node('source', WIDGET_TYPES['button'], None, True),
            2: self.node('member', WIDGET_TYPES['button'], 9, False),
            9: self.node('group', WIDGET_TYPES['group'], None, True),
        }
        self.mutations = []
        self.points = {}

    @staticmethod
    def node(name, kind, parent, root):
        return {'name': name, 'kind': kind, 'parent': parent, 'root': root,
                'text': '中文来源', 'x': 20, 'y': 30, 'width': 120, 'height': 40,
                'style': {'Fill': '#2468AC', 'CornerRadius': 8},
                'interactions': [{'type': 'OnClick', 'cases': [{'actions': [{'TypeName': 'Wait', 'EditorText': '250 ms'}]}]}]}

    def ping(self): return dict(self.runtime)
    def file_name(self): return self.path
    def objects(self, package): return 100
    def diagram(self, package): return 300

    def identity(self, handle): return {'id': handle, 'type': self.nodes[handle]['kind']}

    def iter(self, collection, **kwargs):
        if collection == 100:
            return [{'$h': k} for k, v in self.nodes.items() if v['root']]
        return [{'$h': k} for k, v in self.nodes.items() if v['parent'] == collection - 1000]

    def get_on(self, handle, name):
        if name == 'Editor': return {'$h': 201}
        if name == 'LFyv': return {'$h': 202}
        if name == 'DiagramObjects': return {'$h': 1000 + handle}
        if name == 'Name': return self.nodes[handle]['name']
        raise AssertionError((handle, name))

    def resolve_widget(self, package, name='', handle=None):
        return handle if handle is not None else next(k for k, v in self.nodes.items() if v['name'] == name)

    def find_widget(self, package, name):
        return next((k for k, v in self.nodes.items() if v['name'] == name), None)

    def widget_info(self, handle):
        n = self.nodes[handle]
        return {'Name': n['name'], 'Text': n['text'], 'Visible': True,
                'X': n['x'], 'Y': n['y'], 'Width': n['width'], 'Height': n['height']}

    def widget_style(self, package, handle): return copy.deepcopy(self.nodes[handle]['style'])
    def interactions(self, handle): return copy.deepcopy(self.nodes[handle]['interactions'])

    def ctor(self, name, args):
        self.points[500] = args
        return {'$h': 500}

    def set_on(self, handle, name, value):
        self.mutations.append(('rename', handle, value))
        self.nodes[handle]['name'] = value

    def invoke_on(self, handle, method, args=None):
        if method == 'djol': return True
        if method == 'Paste':
            self.mutations.append(('paste',))
            if self.mode == 'refused': return False
            n = copy.deepcopy(self.nodes[1])
            n.update(name='source', parent=9 if self.mode != 'success' else None,
                     root=self.mode == 'success', x=self.points[500][0], y=self.points[500][1])
            self.nodes[30] = n
            if self.mode == 'bad_content': n['text'] = 'lost text'
            if self.mode == 'multiple': self.nodes[31] = copy.deepcopy(n)
            if self.mode == 'wrong_position': n['x'] += 10
            if self.mode == 'restarted': self.runtime['pid'] = 999
            if self.mode == 'switched_file': self.path = 'other.rp'
            if self.mode not in ('success', 'bad_content', 'multiple', 'wrong_position'):
                raise BridgeError('ArgumentOutOfRangeException: index after insertion')
            return True
        if method == 'Remove':
            key = args[0]['$h']
            self.mutations.append(('remove', handle, key))
            if handle == 100: del self.nodes[key]
            else: self.nodes[key].update(parent=None, root=False)
            return True
        if method == 'Add':
            key = args[0]['$h']
            self.mutations.append(('add_root', key))
            self.nodes[key].update(parent=None, root=True)
            return True
        raise AssertionError((handle, method, args))


class WindowsCopyTests(unittest.TestCase):
    def run_copy(self, app):
        return copy_widget(app, 1, name='source', x=400, y=50, new_name='copied')

    def test_success_does_not_depend_on_an_absent_group(self):
        app = CopyModel()
        result = self.run_copy(app)
        self.assertEqual(result['Name'], 'copied')
        self.assertFalse(result['native_paste_reconciled'])
        self.assertEqual(app.nodes[2]['parent'], 9)

    def test_post_insertion_exception_is_completed_once(self):
        app = CopyModel('partial')
        result = self.run_copy(app)
        self.assertTrue(result['native_paste_reconciled'])
        self.assertFalse(result['undo_verified'])
        self.assertEqual(app.nodes[30]['parent'], None)
        self.assertTrue(app.nodes[30]['root'])
        self.assertEqual(app.mutations.count(('paste',)), 1)
        self.assertEqual(app.nodes[2]['parent'], 9)
        self.assertEqual(app.nodes[1]['x'], 20)

    def test_group_member_is_rejected_before_clipboard(self):
        app = CopyModel('partial')
        app.nodes[1].update(parent=9, root=False)
        with self.assertRaisesRegex(AxureError, 'group member'): self.run_copy(app)
        self.assertEqual(app.nodes[1]['parent'], 9)
        self.assertEqual(app.mutations, [])

    def test_wrong_content_rolls_back_only_new_widget(self):
        app = CopyModel('bad_content')
        before = copy.deepcopy(app.nodes)
        with self.assertRaisesRegex(AxureError, 'rolled back'): self.run_copy(app)
        self.assertEqual(app.nodes, before)

    def test_multiple_new_objects_are_not_mistaken_for_one_copy(self):
        app = CopyModel('multiple')
        before = copy.deepcopy(app.nodes)
        with self.assertRaisesRegex(AxureError, 'found 2'): self.run_copy(app)
        self.assertEqual(app.nodes, before)

    def test_wrong_position_is_rolled_back(self):
        app = CopyModel('wrong_position')
        with self.assertRaisesRegex(AxureError, 'unexpected location'): self.run_copy(app)
        self.assertEqual(set(app.nodes), {1, 2, 9})

    def test_refused_paste_has_no_cleanup_of_existing_objects(self):
        app = CopyModel('refused')
        with self.assertRaisesRegex(AxureError, 'refused to paste'): self.run_copy(app)
        self.assertFalse(any(e[0] == 'remove' for e in app.mutations))

    def test_restarted_process_or_switched_document_never_uses_old_handles(self):
        for mode in ('restarted', 'switched_file'):
            with self.subTest(mode=mode):
                app = CopyModel(mode)
                with self.assertRaisesRegex(AxureError, 'old handles'): self.run_copy(app)
                self.assertFalse(any(e[0] in ('remove', 'add_root', 'rename') for e in app.mutations))

    def test_name_collision_uses_a_unique_suffix(self):
        app = CopyModel()
        app.nodes[5] = app.node('copied', WIDGET_TYPES['button'], None, True)
        result = self.run_copy(app)
        self.assertEqual(result['Name'], 'copied2')

    def test_ambiguous_source_is_rejected_before_clipboard(self):
        app = CopyModel()
        app.nodes[5] = app.node('source', WIDGET_TYPES['button'], None, True)
        with self.assertRaisesRegex(AxureError, 'Ambiguous'): self.run_copy(app)
        self.assertEqual(app.mutations, [])

    def test_inventory_records_group_members_once_even_if_in_global_collection(self):
        app = CopyModel()
        app.nodes[2]['root'] = True
        records = inventory(app, 1)
        self.assertEqual(len(records), 3)
        self.assertEqual(records[2]['parent'], 9)


if __name__ == '__main__': unittest.main()
