import copy
import unittest

from axure_mcp.client import BridgeError
from axure_mcp.ops import Axure, AxureError, WIDGET_TYPES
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
        self.clipboard_source = None
        self.selection_cleared = False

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

    def identity(self, handle):
        if handle == 300:
            return {'id': 'requested', 'type': 'diagram'}
        return {'id': handle, 'type': self.nodes[handle]['kind']}

    def iter(self, collection, **kwargs):
        if collection == 100:
            return [{'$h': k} for k, v in self.nodes.items() if v['root']]
        return [{'$h': k} for k, v in self.nodes.items() if v['parent'] == collection - 1000]

    def get_on(self, handle, name):
        if name == 'Count' and handle == 203:
            return int(not self.selection_cleared)
        if name == 'Count':
            return len(self.iter(handle))
        if name == 'Diagram': return {'$h': 300}
        if name == 'Editor': return {'$h': 201}
        if name == 'LFyv': return {'$h': 202}
        if name == 'Selection': return {'$h': 203}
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
        if method == 'djol':
            self.clipboard_source = args[2]['$arr'][0]['$h']
            self.selection_cleared = False
            return True
        if method == self.win_symbols['copy_destination']:
            return {'$h': 9} if getattr(self, 'inside_group', False) else None
        if method == self.win_symbols['set_copy_destination']:
            self.mutations.append(('root_destination',))
            self.inside_group = self.mode == 'stuck_layer'
            return None
        if method == 'Clear':
            self.selection_cleared = True
            return None
        if method == 'Paste':
            assert self.selection_cleared, 'A selected group would capture the new paste'
            self.mutations.append(('paste',))
            if self.mode == 'refused': return False
            source = self.clipboard_source
            descendants = [source]
            for key in descendants:
                descendants.extend(k for k, node in self.nodes.items() if node['parent'] == key)
            mapping = {key: 30+i for i, key in enumerate(descendants)}
            dx = self.points[500][0] - self.nodes[source]['x']
            dy = self.points[500][1] - self.nodes[source]['y']
            for key in descendants:
                node = copy.deepcopy(self.nodes[key])
                node.update(parent=(None if self.mode == 'success' else 9) if key == source
                            else mapping[node['parent']], root=key == source and self.mode == 'success',
                            x=node['x']+dx, y=node['y']+dy)
                self.nodes[mapping[key]] = node
            n = self.nodes[30]
            if self.mode == 'bad_content': n['text'] = 'lost text'
            if self.mode == 'bad_child': self.nodes[mapping[descendants[-1]]]['text'] = 'lost child text'
            if self.mode == 'multiple': self.nodes[31] = copy.deepcopy(n)
            if self.mode == 'wrong_position': n['x'] += 10
            if self.mode == 'restarted': self.runtime['pid'] = 999
            if self.mode == 'switched_file': self.path = 'other.rp'
            if self.mode not in ('success', 'bad_content', 'bad_child', 'multiple', 'wrong_position'):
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

    def test_group_member_copy_preserves_its_original_group(self):
        app = CopyModel('partial')
        app.nodes[1].update(parent=9, root=False)
        result = self.run_copy(app)
        self.assertEqual(app.nodes[1]['parent'], 9)
        self.assertEqual(app.nodes[30]['parent'], None)
        self.assertEqual(result['copied_objects'], 1)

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

    def test_whole_group_copy_preserves_child_content_and_ownership(self):
        app = CopyModel()
        result = copy_widget(app, 1, name='group', x=400, y=50, new_name='copied_group')
        self.assertEqual(result['copied_objects'], 2)
        self.assertEqual(app.nodes[31]['parent'], 30)
        self.assertEqual(app.nodes[2]['parent'], 9)
        self.assertEqual(app.nodes[31]['text'], app.nodes[2]['text'])

    def test_nested_group_copy_preserves_all_levels(self):
        app = CopyModel()
        app.nodes[8] = app.node('inner', WIDGET_TYPES['group'], 9, False)
        app.nodes[7] = app.node('deep_text', WIDGET_TYPES['textbox'], 8, False)
        result = copy_widget(app, 1, name='group', x=400, y=50)
        self.assertEqual(result['copied_objects'], 4)
        self.assertEqual(app.nodes[33]['parent'], 32)
        self.assertEqual(app.nodes[32]['parent'], 30)

    def test_bad_child_rolls_back_all_new_descendants(self):
        app = CopyModel('bad_child')
        before = copy.deepcopy(app.nodes)
        with self.assertRaisesRegex(AxureError, 'rolled back'):
            copy_widget(app, 1, name='group')
        self.assertEqual(app.nodes, before)

    def test_complete_root_group_with_lost_paste_reply_is_verified_once(self):
        class LostReply(CopyModel):
            def invoke_on(self, handle, method, args=None):
                result = super().invoke_on(handle, method, args)
                if method == 'Paste':
                    raise BridgeError('ArgumentOutOfRangeException: lost reply')
                return result

        app = LostReply()
        result = copy_widget(app, 1, name='group')
        self.assertTrue(result['recovery_checked'])
        self.assertFalse(result['undo_verified'])
        self.assertEqual(app.nodes[31]['parent'], 30)
        self.assertEqual(app.mutations.count(('paste',)), 1)

    def test_empty_selection_can_still_route_paste_to_a_previous_group(self):
        app = CopyModel()
        app.inside_group = True
        result = self.run_copy(app)
        self.assertFalse(result['native_paste_reconciled'])
        self.assertEqual(app.mutations.count(('root_destination',)), 1)
        self.assertEqual(app.mutations.count(('paste',)), 1)

    def test_group_context_that_survives_reset_never_gets_a_paste(self):
        app = CopyModel('stuck_layer')
        app.inside_group = True
        before = copy.deepcopy(app.nodes)
        with self.assertRaisesRegex(AxureError, 'still inside a group'):
            self.run_copy(app)
        self.assertEqual(before, app.nodes)
        self.assertNotIn(('paste',), app.mutations)

    def test_nonempty_or_reselected_destination_stops_before_native_paste(self):
        for counts in ([1], [0, 1]):
            with self.subTest(counts=counts):
                app = CopyModel()
                baseline = copy.deepcopy(app.nodes)
                original = app.get_on
                values = iter(counts)

                def read_selection(handle, field):
                    if handle == 203 and field == 'Count':
                        return next(values)
                    return original(handle, field)

                app.get_on = read_selection
                with self.assertRaisesRegex(AxureError, 'before Paste'):
                    self.run_copy(app)
                self.assertEqual(app.nodes, baseline)
                self.assertNotIn(('paste',), app.mutations)

    def test_silent_rename_failure_is_not_reported_as_a_success(self):
        app = CopyModel()
        before = copy.deepcopy(app.nodes)
        app.set_on = lambda *args: None
        with self.assertRaisesRegex(AxureError, 'name readback'):
            self.run_copy(app)
        self.assertEqual(app.nodes, before)

    def test_incomplete_native_group_paste_rolls_back_leaves_before_layer(self):
        app = CopyModel('partial')
        before = copy.deepcopy(app.nodes)
        with self.assertRaisesRegex(AxureError, 'complex widget'):
            copy_widget(app, 1, name='group')
        self.assertEqual(app.nodes, before)
        removed = [entry[2] for entry in app.mutations if entry[0] == 'remove' and entry[1] == 100]
        self.assertEqual(removed, [31, 30])

    def test_failed_native_remove_cannot_loop_forever_during_rollback(self):
        class FailedRemove(CopyModel):
            def invoke_on(self, handle, method, args=None):
                if handle == 100 and method == 'Remove':
                    self.mutations.append(('failed_remove', args[0]['$h']))
                    return False
                return super().invoke_on(handle, method, args)
        app = FailedRemove('bad_content')
        with self.assertRaisesRegex(AxureError, 'rollback did not converge'):
            self.run_copy(app)
        self.assertLessEqual(sum(event[0] == 'failed_remove' for event in app.mutations), 12)


class GroupEditModel(CopyModel):
    group_add = Axure.group_add
    group_remove = Axure.group_remove
    ungroup = Axure.ungroup

    def __init__(self):
        super().__init__()
        self.nodes[2]['root'] = True

    def _box(self, handle):
        node = self.nodes[handle]
        return {'x': node['x'], 'y': node['y'], 'w': node['width'], 'h': node['height']}

    def set_rect(self, handle, x, y, width, height):
        self.nodes[handle].update(x=x, y=y, width=width, height=height)

    def invoke_on(self, handle, method, args=None):
        if method == 'Remove' and handle != 100:
            key = args[0]['$h']
            self.mutations.append(('remove_member', key))
            self.nodes[key].update(parent=None, root=True)
            return True
        if method == 'Add' and handle != 100:
            key = args[0]['$h']
            self.mutations.append(('add_member', key))
            self.nodes[key].update(parent=handle, root=True)
            return True
        return super().invoke_on(handle, method, args)


class ComplexCopyModel(CopyModel):
    def __init__(self, corrupt=None):
        super().__init__()
        self.corrupt = corrupt
        contents = {
            'image': {'kind': 'image', 'bytes': 80, 'sha256': 'original-image-hash'},
            'table': {'kind': 'table', 'rows': 1, 'columns': 1,
                      'cells': [{'text': '中文单元格', 'style': {'Fill': '#2468AC'}}]},
            'droplist': {'kind': 'list', 'items': ['甲', '乙'], 'selected': [1]},
            'listbox': {'kind': 'list', 'items': ['甲', '乙'], 'selected': [0]},
        }
        for key, (kind, content) in enumerate(contents.items(), 2):
            self.nodes[key] = self.node(kind, WIDGET_TYPES[kind], 9, False)
            self.nodes[key]['content'] = content

    def widget_content(self, handle):
        return copy.deepcopy(self.nodes[handle]['content'])

    def invoke_on(self, handle, method, args=None):
        result = super().invoke_on(handle, method, args)
        if method == 'Paste' and self.corrupt:
            node = next(node for key, node in self.nodes.items() if key >= 30
                        and node['kind'] == WIDGET_TYPES[self.corrupt])
            if self.corrupt == 'image': node['content']['sha256'] = 'different-same-length-image'
            elif self.corrupt == 'table': node['content']['cells'][0]['style']['Fill'] = '#FFFFFF'
            elif self.corrupt == 'dynamicpanel': node['content']['states'][0]['name'] = 'lost state name'
            else: node['content']['selected'] = []
        return result


class ComplexWindowsCopyTests(unittest.TestCase):
    def test_mixed_control_copy_detects_lost_selection_and_radio_group(self):
        for kind, prop in [('checkbox', 'Selected'), ('radiobutton', 'RadioGroup'), ('hotspot', 'Selected')]:
            with self.subTest(kind=kind, prop=prop):
                app = ComplexCopyModel()
                app.nodes[2]['kind'] = WIDGET_TYPES[kind]
                original = copy.deepcopy(app.nodes)
                read = app.get_on

                def get(handle, name):
                    if name == prop:
                        return handle < 30
                    if name == 'Selected':
                        return True
                    return read(handle, name)

                app.get_on = get
                with self.assertRaisesRegex(AxureError, 'rolled back'):
                    copy_widget(app, 1, name='group')
                self.assertEqual(app.nodes, original)

    def test_changed_panel_state_rolls_back_the_entire_group(self):
        app = ComplexCopyModel(corrupt='dynamicpanel')
        app.nodes[3]['kind'] = WIDGET_TYPES['dynamicpanel']
        app.nodes[3]['content'] = {'kind': 'dynamicpanel', 'states': [{'name': 'original state', 'widgets': []}]}
        original = copy.deepcopy(app.nodes)
        with self.assertRaisesRegex(AxureError, 'rolled back'):
            copy_widget(app, 1, name='group')
        self.assertEqual(app.nodes, original)

    def test_mixed_complex_group_carries_all_verified_content(self):
        app = ComplexCopyModel()
        result = copy_widget(app, 1, name='group', new_name='complex_copy')
        self.assertEqual(result['copied_objects'], 5)
        for source, cloned in [(2, 31), (3, 32), (4, 33), (5, 34)]:
            self.assertEqual(app.nodes[source]['content'], app.nodes[cloned]['content'])

    def test_changed_image_cell_style_or_list_selection_rolls_back_full_group(self):
        for kind in ['image', 'table', 'droplist', 'listbox']:
            with self.subTest(kind=kind):
                app = ComplexCopyModel(corrupt=kind)
                original = copy.deepcopy(app.nodes)
                with self.assertRaisesRegex(AxureError, 'rolled back'):
                    copy_widget(app, 1, name='group')
                self.assertEqual(app.nodes, original)


class WindowsGroupEditTests(unittest.TestCase):
    def test_remove_does_not_reinsert_an_already_registered_member(self):
        app = GroupEditModel()
        result = app.group_remove(1, name='group', names=['member'])
        self.assertEqual(result['removed'], ['member'])
        self.assertEqual(set(app.nodes), {1, 2, 9})
        self.assertIsNone(app.nodes[2]['parent'])
        self.assertFalse(any(event[0] == 'add_root' for event in app.mutations))

    def test_add_keeps_the_page_registration_and_changes_membership_once(self):
        app = GroupEditModel()
        result = app.group_add(1, name='group', names=['source'])
        self.assertEqual(result['added'], ['source'])
        self.assertEqual(app.nodes[1]['parent'], 9)
        self.assertEqual(app.mutations, [('add_member', 1)])

    def test_add_rejects_a_group_containing_itself_without_mutation(self):
        app = GroupEditModel()
        with self.assertRaisesRegex(AxureError, 'itself or an ancestor'):
            app.group_add(1, name='group', names=['group'])
        self.assertEqual(app.mutations, [])

    def test_ungroup_preserves_member_identity_without_cloning(self):
        app = GroupEditModel()
        original = copy.deepcopy(app.nodes[2])
        result = app.ungroup(1, name='group')
        self.assertEqual(result['members'], ['member'])
        self.assertEqual(set(app.nodes), {1, 2})
        original['parent'] = None
        self.assertEqual(app.nodes[2], original)
        self.assertFalse(any(event[0] in ('paste', 'rename') for event in app.mutations))


if __name__ == '__main__': unittest.main()
