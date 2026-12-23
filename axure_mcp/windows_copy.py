"""Checked completion of Windows Paste, including its known post-insertion index error."""
from .client import BridgeError
from .compatibility import runtime_identity
from .ops import AxureError, WIDGET_TYPES

LAYER = WIDGET_TYPES['group']
RECOVERABLE = frozenset(WIDGET_TYPES[k] for k in ('button', 'shape', 'textbox', 'textarea'))


def inventory(app, package):
    """Visit layers only; avoid entering table cells, repeater data and panel states."""
    result, layers = {}, set()

    def walk(collection, parent=None, depth=0):
        if depth > 8:
            raise AxureError('Group nesting exceeds the checked copy limit')
        for entry in app.b.iter(collection, limit=4000) or []:
            handle = entry.get('$h')
            if handle is None:
                continue
            identity = app.b.identity(handle)
            key = identity['id']
            if key not in result:
                result[key] = {'handle': handle, 'type': identity['type'], 'parent': parent}
            elif parent is not None:
                if result[key]['parent'] not in (None, parent):
                    raise AxureError('A widget belongs to multiple groups; copy stopped before mutation')
                result[key]['parent'] = parent
            if identity['type'] == LAYER and key not in layers:
                layers.add(key)
                children = app.b.get_on(handle, 'DiagramObjects')['$h']
                walk(children, key, depth + 1)
    walk(app.objects(package))
    return result


def signature(app, package, handle):
    info = app.widget_info(handle)
    return {'text': info.get('Text'), 'visible': info.get('Visible'),
            'width': info.get('Width'), 'height': info.get('Height'),
            'style': app.widget_style(package, handle=handle),
            'interactions': app.interactions(handle)}


def _originals_unchanged(before, after):
    return all(key in after and after[key]['type'] == record['type']
               and after[key]['parent'] == record['parent'] for key, record in before.items())


def _same_geometry(before, after):
    return all(abs(before[key] - after[key]) <= .55 for key in ('X', 'Y', 'Width', 'Height'))


def _detach(app, package, key, current, expected_context):
    _check_context(app, expected_context)
    record = current[key]
    parent = record['parent']
    if parent is not None:
        app.b.invoke_on(current[parent]['handle'], 'Remove', [{'$h': record['handle']}])
        _check_context(app, expected_context)
        current = inventory(app, package)
        if key not in current:
            app.b.invoke_on(app.objects(package), 'Add', [{'$h': record['handle']}])
        current = inventory(app, package)
    if key not in current or current[key]['parent'] is not None:
        raise AxureError('Cannot establish the copied widget on the page root')
    return current


def _context(app):
    return runtime_identity(app.b.ping()), app.file_name()


def _check_context(app, expected):
    if _context(app) != expected:
        raise AxureError('Process or document changed during copy; old handles will not be used')


def _rollback(app, package, before, expected_context):
    _check_context(app, expected_context)
    current = inventory(app, package)
    fresh = set(current) - set(before)
    # Remove only newly observed roots. Never remove a pre-existing widget.
    roots = [key for key in fresh if current[key]['parent'] not in fresh]
    for key in roots:
        _check_context(app, expected_context)
        current = _detach(app, package, key, current, expected_context)
        _check_context(app, expected_context)
        app.b.invoke_on(app.objects(package), 'Remove', [{'$h': current[key]['handle']}])
        current = inventory(app, package)
    if set(current) != set(before) or not _originals_unchanged(before, current):
        raise AxureError('Copy rollback could not be verified; inspect the current page before further edits')


def copy_widget(app, package, name='', handle=None, x=None, y=None, new_name=None):
    expected_context = _context(app)
    source = app.resolve_widget(package, name, handle)
    before = inventory(app, package)
    source_id = app.b.identity(source)['id']
    if source_id not in before:
        raise AxureError('Source widget is not in the current page')
    if before[source_id]['type'] == LAYER:
        raise AxureError('Whole-group copying is not supported by the checked Windows copy path; no changes made')
    if before[source_id]['parent'] is not None:
        raise AxureError('Copying a group member is not yet supported; no changes made')
    if handle is None and name:
        matches = [r for r in before.values() if app.b.get_on(r['handle'], 'Name') == name]
        if len(matches) != 1:
            raise AxureError('Ambiguous source name; provide widget_id. No changes made')
    original = signature(app, package, source)
    source_info = app.widget_info(source)
    px = float(source_info['X']) + 24 if x is None else float(x)
    py = float(source_info['Y']) + 24 if y is None else float(y)
    editor = app.b.get_on(app.client, 'Editor')['$h']
    helper = app.b.get_on(editor, app.win_symbols['clipboard_helper'])['$h']
    paste_error = None
    try:
        copied = app.b.invoke_on(helper, app.win_symbols['copy_method'], [
            {'$h': app.client}, {'$h': app.diagram(package)}, {'$arr': [{'$h': source}]}, True, False, False])
        if not copied:
            raise AxureError('Axure refused to copy the requested widget')
        point = app.b.ctor(app.win_symbols['point_type'], [px, py])
        try:
            pasted = app.b.invoke_on(helper, app.win_symbols['paste_method'], [{'$h': point['$h']}])
            if not pasted:
                raise AxureError('Axure refused to paste the requested widget')
        except BridgeError as exc:
            # Only this observed post-insertion failure is eligible for completion.
            if not str(exc).startswith('ArgumentOutOfRangeException:'):
                raise
            paste_error = str(exc)
        _check_context(app, expected_context)
        current = inventory(app, package)
        fresh = set(current) - set(before)
        if len(fresh) != 1:
            raise AxureError(f'Expected one copied widget, found {len(fresh)}')
        key = next(iter(fresh))
        record = current[key]
        if record['type'] != before[source_id]['type']:
            raise AxureError('Copied widget type differs from the requested source')
        reconciled = paste_error is not None or record['parent'] is not None
        if reconciled:
            if record['type'] not in RECOVERABLE:
                raise AxureError('Native Paste did not complete for this complex widget type')
            current = _detach(app, package, key, current, expected_context)
        clone = current[key]['handle']
        info = app.widget_info(clone)
        if abs(info['X'] - px) > .55 or abs(info['Y'] - py) > .55:
            raise AxureError('Copied widget was inserted at an unexpected location')
        if (signature(app, package, clone) != original or signature(app, package, source) != original
                or not _same_geometry(source_info, app.widget_info(source))):
            raise AxureError('Copy content, style or interactions did not match the source')
        if not _originals_unchanged(before, current):
            raise AxureError('Copy changed pre-existing group membership')
        _check_context(app, expected_context)
        base = new_name or f"{source_info.get('Name') or 'widget'}_copy"
        candidate, suffix = base, 2
        while app.find_widget(package, candidate) is not None:
            candidate = f'{base}{suffix}'
            suffix += 1
        app.b.set_on(clone, 'Name', candidate)
        result = app.widget_info(clone)
        result['native_paste_reconciled'] = reconciled
        if reconciled:
            result['undo_verified'] = False
        return result
    except Exception as exc:
        try:
            _rollback(app, package, before, expected_context)
            if (signature(app, package, source) != original
                    or not _same_geometry(source_info, app.widget_info(source))):
                raise AxureError('Source changed during copy; rollback cannot be fully verified')
        except Exception as rollback_error:
            raise AxureError(f'{exc}; rollback failed: {rollback_error}') from exc
        raise AxureError(f'{exc}; any newly inserted copy was rolled back') from exc
