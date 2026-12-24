"""Bounded snapshots of dynamic panel states for checked native copying."""
from .ops import AxureError, WIDGET_TYPES

PANEL = WIDGET_TYPES['dynamicpanel']
LEAF_TYPES = frozenset(WIDGET_TYPES[k] for k in
                       ('button', 'shape', 'textbox', 'textarea', 'image', 'table', 'droplist', 'listbox'))


def panel_content(app, widget, depth=0, seen=None, budget=None):
    from .windows_copy import inventory, LAYER, _subtree
    if depth > 8:
        raise AxureError('Dynamic panel nesting exceeds the checked copy limit')
    seen = set() if seen is None else seen
    budget = [2000] if budget is None else budget
    identity = app.b.identity(widget)['id']
    if identity in seen:
        raise AxureError('Cyclic dynamic panel content; copy stopped before mutation')
    seen.add(identity)
    try:
        count = int(app.b.get_on(widget, 'NumberOfPanelStates'))
        if not 1 <= count <= 200:
            raise AxureError('Panel state count exceeds the checked copy limit')
        states = app.b.iter(app.b.get_on(widget, 'SubDiagrams')['$h'], limit=count + 1) or []
        if len(states) != count:
            raise AxureError('Panel state readback is incomplete')
        settings = {key: app.b.get_on(widget, key) for key in (
            'Scrollbars', 'IsFixed', 'HorizontalPinAlignment', 'VerticalPinAlignment',
            'HorizontalPinMargin', 'VerticalPinMargin', 'KeepPinnedInFront',
            'IsPercentWidth', 'FitToContent', 'Propagate')}
        result = []
        for state in states:
            package = state['$h']
            records = inventory(app, package, limit=2000, require_complete=True)
            budget[0] -= len(records)
            if budget[0] < 0:
                raise AxureError('Panel content exceeds the 2000-object checked copy limit')
            ordered = []
            for key, record in records.items():
                if record['parent'] is None:
                    ordered.extend(_subtree(records, key))
            if len(ordered) != len(records) or len(set(ordered)) != len(records):
                raise AxureError('Panel group hierarchy is incomplete or cyclic')
            positions = {key: i for i, key in enumerate(ordered)}
            values = []
            for key in ordered:
                record = records[key]
                handle, kind = record['handle'], record['type']
                if kind not in LEAF_TYPES | {LAYER, PANEL}:
                    raise AxureError('Panel contains an unverified child type; no changes made')
                info = app.widget_info(handle)
                value = {'type': kind, 'name': info.get('Name'), 'text': info.get('Text'),
                    'visible': info.get('Visible'), 'box': app._box(handle),
                    'parent': positions.get(record['parent']),
                    'style': app.widget_style(package, handle=handle),
                    'interactions': app.interactions(handle)}
                content = (panel_content(app, handle, depth + 1, seen, budget) if kind == PANEL
                           else app.widget_content(handle))
                if content is not None:
                    value['content'] = content
                values.append(value)
            result.append({'name': app.b.get_on(package, 'Name'), 'widgets': values})
        return {'kind': 'dynamicpanel', 'settings': settings, 'states': result}
    finally:
        seen.remove(identity)
