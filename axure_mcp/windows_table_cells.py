"""Short-lived native cell payloads for failed Windows table trims."""
from dataclasses import dataclass
from .ops import AxureError


def children(bridge, ix, method, node=None):
    args = [] if node is None else [{'$h': node}]
    group = bridge.invoke_on(ix, method, args)
    if group is None:
        return []
    if not isinstance(group, dict) or not group.get('$h'):
        raise AxureError('Invalid native event collection during trim')
    records = bridge.iter(group['$h'], limit=501) or []
    if len(records) >= 501:
        raise AxureError('Cell interaction snapshot exceeds the checked limit')
    if any(not isinstance(item, dict) or not item.get('$h') for item in records):
        raise AxureError('Cannot capture an incomplete cell interaction')
    return [item['$h'] for item in records]


def event_tree(app, cell):
    # Preserve native nodes, including conditions and action arguments.
    # Editor labels alone cannot reconstruct an interaction.
    ix = app._ix_map(cell)
    tree = []
    for event in children(app.b, ix, 'SJuj'):
        cases = []
        for case in children(app.b, ix, 'YJuS', event):
            cases.append((case, children(app.b, ix, 'vJu1', case)))
        tree.append((event, cases))
    return tree


def restore_events(app, cell, tree, pinned):
    ix = app._ix_map(cell)
    root = app.b.get_on(ix, 'Tree')['$h']

    def insert(parent, position, value):
        pinned()
        return app.b.invoke_on(ix, 'TNFt', [
            None, {'$h': parent}, position, {'$h': value}])['$h']

    for index, (event, cases) in enumerate(tree):
        parent = insert(root, index, event)
        for slot, (case, actions) in enumerate(cases):
            child = insert(parent, slot, case)
            for number, action in enumerate(actions):
                insert(child, number, action)


def _same(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        if a.get('$h') == b.get('$h') and a.get('$h'):
            return True
        return (a.get('type') == b.get('type') and bool(a.get('str'))
                and a.get('str') == b.get('str'))
    return a == b


def _preserve(bridge, handle, name, value, pinned):
    if _same(bridge.get_on(handle, name), value):
        return
    pinned()
    bridge.set_on(handle, name, {'$h': value['$h']} if isinstance(value, dict) else value)
    if not _same(bridge.get_on(handle, name), value):
        raise AxureError('Restored table cell property mismatch: ' + name)


@dataclass
class RemovedCell:
    attributes: dict
    style: dict
    edges: dict
    node_tree: list
    content: tuple

    @classmethod
    def capture(cls, app, cell):
        get = app.b.get_on
        panel = get(cell, 'RichTextPanel')['$h']
        attributes = get(panel, 'AttributedString')
        if not isinstance(attributes, dict) or '$h' not in attributes:
            raise AxureError('Cannot snapshot native rich text before a table trim')
        style = app._style_handle(cell)
        summary = app._style_summary(style)
        fields = {k: get(style, k) for k in summary if not k.endswith('ARGB')}
        edges = {side + 'Border' + attr: get(cell, side + 'Border' + attr)
                 for side in ('Left', 'Top', 'Right', 'Bottom') for attr in ('Color', 'Width')}
        return cls(attributes, fields, edges, event_tree(app, cell),
                   (get(cell, 'Name'), get(cell, 'Text'), summary, app.interactions(cell)))

    def restore(self, app, cell, pinned):
        bridge = app.b
        name, text, summary, interactions = self.content
        _preserve(bridge, cell, 'Name', name, pinned)
        panel = bridge.get_on(cell, 'RichTextPanel')['$h']
        pinned()
        bridge.set_on(panel, 'AttributedString', self.attributes)
        style = app._style_handle(cell)
        for key, value in self.style.items():
            _preserve(bridge, style, key, value, pinned)
        for key, value in self.edges.items():
            _preserve(bridge, cell, key, value, pinned)
        if app.interactions(cell) != interactions:
            if app.interactions(cell):
                raise AxureError('Unexpected existing cell interaction')
            restore_events(app, cell, self.node_tree, pinned)
        actual = (bridge.get_on(cell, 'Name'), bridge.get_on(cell, 'Text'),
                  app._style_summary(style), app.interactions(cell))
        if actual != self.content:
            raise AxureError('Restored table cell style or interaction mismatch')
