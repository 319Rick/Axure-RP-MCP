"""Anonymous component trees for the Windows document service."""
from unittest import TestCase
from unittest.mock import Mock, PropertyMock, patch

from axure_mcp.ops import Axure, AxureError


class MasterTests(TestCase):
    def read_tree(self, nodes):
        bridge = Mock()
        bridge.invoke_on.return_value = {'$h': 1}
        bridge.get_on.side_effect = lambda handle, prop: nodes[handle][prop]
        bridge.iter.side_effect = lambda handle, limit: [
            {'$h': n} for n in nodes[handle]['members'][:limit]]
        app = Axure(bridge=bridge)
        with patch.object(Axure, 'service', new_callable=PropertyMock, return_value=10):
            result = app.masters()
        bridge.invoke_on.assert_called_once_with(10, 'ListComponents', [app.document_id])
        return result

    def test_only_components_are_returned_and_duplicate_names_keep_their_ids(self):
        nodes = {
            1: {'Components': {'$h': 2}},
            2: {'Count': 2, 'members': [3, 4]},
            3: {'Type': 'component', 'Name': 'Badge', 'Id': 'A', 'Children': None},
            4: {'Type': 'folder', 'Name': 'Folder', 'Id': 'F', 'Children': {'$h': 5}},
            5: {'Count': 1, 'members': [6]},
            6: {'Type': 'component', 'Name': 'Badge', 'Id': 'B', 'Children': None},
        }
        self.assertEqual(self.read_tree(nodes), [{'id': 'A', 'name': 'Badge'},
                                                 {'id': 'B', 'name': 'Badge'}])
        nodes[6]['Id'] = 'A'
        with self.assertRaisesRegex(AxureError, 'duplicate'):
            self.read_tree(nodes)

    def test_complete_empty_collection_and_incomplete_collection_are_distinct(self):
        nodes = {1: {'Components': {'$h': 2}}, 2: {'Count': 0, 'members': []}}
        self.assertEqual(self.read_tree(nodes), [])
        nodes[2]['Count'] = 1
        with self.assertRaisesRegex(AxureError, 'incomplete'):
            self.read_tree(nodes)
