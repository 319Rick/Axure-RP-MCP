"""Guard Windows table updates and compensate failed writes before save."""
import math

from .ops import AxureError
from .windows_table_cells import RemovedCell
from .windows_copy import _context, _check_context


def update(app, widget, rows, columns, data, row_heights, column_widths):
    bridge = app.b
    expected = _context(app)
    identity = bridge.identity(widget)['id']

    def pinned():
        _check_context(app, expected)
        if bridge.dialogs() or bridge.identity(widget)['id'] != identity:
            raise AxureError('Table target changed or a dialog is blocking the editor')

    def shape():
        return tuple(int(bridge.get_on(widget, k)) for k in ('Rows', 'Columns'))

    def cells(size):
        count = size[0] * size[1]
        if not 1 <= count <= 10000:
            raise AxureError('Original table exceeds the snapshot limit')
        items = bridge.iter(bridge.get_on(widget, 'AllTableCells')['$h'], limit=count + 1) or []
        if len(items) != count:
            raise AxureError('Table cell collection is incomplete')
        return [item['$h'] for item in items]

    def sizes(prop, count):
        values = bridge.iter(bridge.get_on(widget, prop)['$h'], limit=count + 1) or []
        if len(values) != count or not all(math.isfinite(x) and x > 0 for x in values):
            raise AxureError('Invalid table dimension snapshot')
        return list(values)

    def matches(actual, desired):
        return len(actual) == len(desired) and all(
            abs(a - b) <= .01 for a, b in zip(actual, desired))

    def resize(target):
        for prop, value in zip(('Rows', 'Columns'), target):
            if bridge.get_on(widget, prop) != value:
                pinned()
                bridge.set_on(widget, prop, value)
        if shape() != target:
            raise AxureError('Table shape mismatch')

    def dimensions(heights, widths):
        if heights is not None:
            pinned()
            bridge.invoke_on(widget, 'set_RowHeights', [{'$arr': list(map(float, heights))}])
        for index, width in enumerate(widths or []):
            pinned()
            bridge.invoke_on(widget, app.win_symbols['table_column_width'], [index, float(width), True])

    def verify(target, values, heights, widths):
        pinned()
        if shape() != target:
            raise AxureError('Unexpected table shape')
        items = cells(target)
        for index, text in values.items():
            actual = bridge.get_on(items[index], 'Text')
            if (actual or '').replace('\r\n', '\n') != (text or '').replace('\r\n', '\n'):
                raise AxureError('Table text mismatch')
        if heights is not None and not matches(sizes('RowHeights', target[0]), heights):
            raise AxureError('Row height mismatch')
        if widths is not None and not matches(sizes('ColumnWidths', target[1]), widths):
            raise AxureError('Column width mismatch')
        pinned()

    pinned()
    original = shape()
    target = rows, columns
    if original == target and not data and row_heights is None and column_widths is None:
        return {'widget': app.widget_info(widget).get('Name'), 'rows': rows,
                'columns': columns, 'cells_written': 0}
    old_cells = cells(original)
    old_heights = sizes('RowHeights', original[0])
    old_widths = sizes('ColumnWidths', original[1])
    previous = {i: bridge.get_on(h, 'Text') for i, h in enumerate(old_cells)}
    changes = {i * columns + j: value for i, row in enumerate(data or []) for j, value in enumerate(row)}
    # Axure recreates deleted cells when a table is expanded again. Keep
    # those cells alive until all reversible edits have passed readback.
    staged = max(rows, original[0]), max(columns, original[1])
    if staged[0] * staged[1] > 10000:
        raise AxureError('Intermediate table shape exceeds the 10000-cell limit')
    name = app.widget_info(widget).get('Name')
    rich = {}
    writes = {}
    expected_text = {}
    for index, old in previous.items():
        row, col = divmod(index, original[1])
        if row >= rows or col >= columns:
            continue
        dest = row * columns + col
        expected_text[dest] = old
        if dest in changes and changes[dest] != old:
            panel = bridge.get_on(old_cells[index], 'RichTextPanel')['$h']
            rich[index] = bridge.get_on(panel, 'AttributedString')
            writes[dest] = changes[dest]
    for index, value in changes.items():
        if index not in expected_text:
            writes[index] = value
    expected_text.update(changes)

    # A native Text or AttributedString write can reset custom edge styles.
    # Keep the four edges for edited cells plus the previous outside edge.
    borders = {}
    for index, cell in enumerate(old_cells):
        row, col = divmod(index, original[1])
        sides = set()
        if index in rich:
            sides.update(('Left', 'Top', 'Right', 'Bottom'))
        if columns > original[1] and col == original[1] - 1:
            sides.add('Right')
        if rows > original[0] and row == original[0] - 1:
            sides.add('Bottom')
        for side in sorted(sides):
            for attribute in ('Width', 'Color'):
                prop = side + 'Border' + attribute
                borders[index, prop] = bridge.get_on(cell, prop)

    # The bridge owns native rich text, style and event tree handles only
    # for this session. Capture each cut cell before the first native edit.
    removed = {}
    if staged != target:
        for index, h in enumerate(old_cells):
            row, col = divmod(index, original[1])
            if row >= rows or col >= columns:
                pinned()
                removed[index] = RemovedCell.capture(app, h)

    def restore_borders(items, width):
        for (index, prop), saved in borders.items():
            row, col = divmod(index, original[1])
            cell = items[row * width + col]
            actual = bridge.get_on(cell, prop)
            value = saved
            if isinstance(saved, dict):
                if actual.get('str') == saved.get('str'):
                    continue
                value = {'$h': saved['$h']}
            elif actual == saved:
                continue
            pinned()
            bridge.set_on(cell, prop, value)
            result = bridge.get_on(cell, prop)
            if isinstance(result, dict) and isinstance(saved, dict):
                if result.get('str') == saved.get('str'):
                    continue
            if result != saved:
                raise AxureError('Table edge style restoration mismatch')

    try:
        pinned()
        resize(staged)
        items = cells(staged)
        heights = list(row_heights) + old_heights[rows:] if row_heights is not None else None
        dimensions(heights, column_widths)
        for index, value in writes.items():
            row, col = divmod(index, columns)
            pinned()
            bridge.set_on(items[row * staged[1] + col], 'Text', value)
        restore_borders(items, staged[1])
        if staged != target:
            retained = {}
            for index, text in expected_text.items():
                row, col = divmod(index, columns)
                retained[row * staged[1] + col] = text
            widths = list(column_widths) + old_widths[columns:] if column_widths is not None else None
            verify(staged, retained, heights, widths)
            resize(target)
        verify(target, expected_text, row_heights, column_widths)
    except Exception as exc:
        try:
            pinned()
            current = shape()
            if any(size not in (old, new) for size, old, new in zip(current, original, target)):
                raise AxureError('Unexpected resize during recovery')
            for index, h in enumerate(cells(current)):
                row, col = divmod(index, current[1])
                old = previous.get(row * original[1] + col) if col < original[1] else None
                value = bridge.get_on(h, 'Text')
                allowed = {old}
                if col < columns and row < rows:
                    allowed.add(changes.get(row * columns + col, old))
                if current != original or old in ('', None):
                    allowed.update(('', None))
                if value not in allowed:
                    raise AxureError('Unexpected cell content during recovery')
            deleted = {index for index in removed
                       if index // original[1] >= current[0] or index % original[1] >= current[1]}
            resize(original)
            items = cells(original)
            heights = sizes('RowHeights', original[0])
            widths = sizes('ColumnWidths', original[1])
            dimensions(None if matches(heights, old_heights) else old_heights,
                       None if matches(widths, old_widths) else old_widths)
            for index, old in previous.items():
                if index in deleted:
                    if bridge.get_on(items[index], 'Text') not in ('', None, old):
                        raise AxureError('Non-empty replacement cell during table recovery')
                    pinned()
                    removed[index].restore(app, items[index], pinned)
                elif bridge.get_on(items[index], 'Text') != old:
                    if index in rich:
                        panel = bridge.get_on(items[index], 'RichTextPanel')['$h']
                        pinned()
                        bridge.set_on(panel, 'AttributedString', rich[index])
                    else:
                        pinned()
                        bridge.set_on(items[index], 'Text', old)
            restore_borders(items, original[1])
            verify(original, previous, old_heights, old_widths)
        except Exception as recovery:
            raise AxureError(f'Table update failed ({exc}); recovery incomplete: {recovery}') from exc
        detail = f'; {len(deleted)} deleted cells replayed and checked' if deleted else ''
        raise AxureError(f'Table update failed; shape, sizes and text restored{detail}. {exc}') from exc
    return {'widget': name, 'rows': rows, 'columns': columns, 'cells_written': len(changes)}
