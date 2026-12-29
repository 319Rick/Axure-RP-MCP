"""Checked completion of Windows Paste, including its known post-insertion index error."""
from .client import BridgeError
from .compatibility import runtime_identity
from .ops import AxureError, WIDGET_TYPES

LAYER = WIDGET_TYPES['group']
RECOVERABLE = frozenset(WIDGET_TYPES[k] for k in ('button', 'shape', 'textbox', 'textarea'))
CONTENT_TYPES = frozenset(WIDGET_TYPES[k] for k in ('image', 'table', 'droplist', 'listbox', 'dynamicpanel'))
CONTROLS = frozenset(WIDGET_TYPES[k] for k in ('checkbox', 'radiobutton', 'hotspot'))
CHECKED_GROUP_TYPES = RECOVERABLE | CONTENT_TYPES | CONTROLS | {LAYER}


def inventory(app, package, limit=4000, require_complete=False):
    """Visit layers only; avoid entering table cells, repeater data and panel states."""
    result, layers = {}, set()

    def walk(collection, parent=None, depth=0):
        if depth > 8:
            raise AxureError('Group nesting exceeds the checked copy limit')
        if require_complete:
            count = int(app.b.get_on(collection, 'Count'))
            if not 0 <= count <= limit:
                raise AxureError('Widget collection exceeds the checked copy limit')
            entries = app.b.iter(collection, limit=count + 1) or []
            if len(entries) != count:
                raise AxureError('Widget collection readback is incomplete')
        else:
            entries = app.b.iter(collection, limit=limit) or []
        for entry in entries:
            handle = entry.get('$h')
            if handle is None:
                if require_complete:
                    raise AxureError('Missing widget handle in checked collection')
                continue
            identity = app.b.identity(handle)
            key = identity['id']
            if require_complete and not key:
                raise AxureError('Missing widget identity in checked collection')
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
    result = {'text': info.get('Text'), 'visible': info.get('Visible'),
            'width': info.get('Width'), 'height': info.get('Height'),
            'style': app.widget_style(package, handle=handle),
            'interactions': app.interactions(handle)}
    kind = app.b.identity(handle)['type']
    if kind in CONTROLS:
        result['selected'] = app.b.get_on(handle, 'Selected')
    if kind == WIDGET_TYPES['radiobutton']:
        result['radio_group'] = app.b.get_on(handle, 'RadioGroup')
    if kind in CONTENT_TYPES:
        content = app.widget_content(handle)
        if content is None:
            raise AxureError('Complex widget content could not be verified')
        result['content'] = content
    return result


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
    remaining_attempts = 3 * len(fresh) + 8
    # Windows groups are ranges in the page collection. Removing a layer alone
    # can leave its children behind, so remove fresh leaves before their parents.
    while fresh:
        remaining_attempts -= 1
        if remaining_attempts < 0:
            raise AxureError('Copy rollback did not converge; inspect the current page')
        parents = {current[key]['parent'] for key in fresh}
        leaves = [key for key in fresh if key not in parents]
        if not leaves:
            raise AxureError('Cyclic copied group hierarchy; rollback stopped')
        key = leaves[0]
        _check_context(app, expected_context)
        current = _detach(app, package, key, current, expected_context)
        _check_context(app, expected_context)
        app.b.invoke_on(app.objects(package), 'Remove', [{'$h': current[key]['handle']}])
        current = inventory(app, package)
        fresh = set(current) - set(before)
    if set(current) != set(before) or not _originals_unchanged(before, current):
        raise AxureError('Copy rollback could not be verified; inspect the current page before further edits')


def _subtree(records, root):
    children = {}
    for key, record in records.items():
        children.setdefault(record['parent'], []).append(key)
    ordered = []
    def walk(key):
        if key in ordered:
            raise AxureError('Cyclic group hierarchy; copy stopped')
        ordered.append(key)
        for child in children.get(key, []):
            walk(child)
    walk(root)
    return ordered


def _prepare_paste_root(app, package, editor, selection, expected):
    # Undo may leave the editor INSIDE a layer even with zero selected objects.
    # Moving a copy out of that layer by hand does not fix the native Redo record.
    _check_context(app, expected)
    app.b.invoke_on(selection, 'Clear')
    if app.b.get_on(selection, 'Count') != 0:
        raise AxureError('Destination selection is still active. No Paste attempted')
    active = app.win_symbols['copy_destination']
    if app.b.invoke_on(editor, active):
        diagram = app.diagram(package)
        displayed = app.b.get_on(editor, 'Diagram')['$h']
        key = app.b.identity(diagram)['id']
        if not key or app.b.identity(displayed)['id'] != key:
            raise AxureError('Paste destination does not match the requested page')
        _check_context(app, expected)
        app.b.invoke_on(editor, app.win_symbols['set_copy_destination'], [{'$h': diagram}, None])
        _check_context(app, expected)


def copy_widget(app, package, name='', handle=None, x=None, y=None, new_name=None):
    expected_context = _context(app)
    source = app.resolve_widget(package, name, handle)
    before = inventory(app, package, require_complete=True)
    source_id = app.b.identity(source)['id']
    if source_id not in before:
        raise AxureError('Source widget is not in the current page')
    source_tree = _subtree(before, source_id)
    if before[source_id]['type'] == LAYER or before[source_id]['parent'] is not None:
        if any(before[key]['type'] not in CHECKED_GROUP_TYPES for key in source_tree):
            raise AxureError('Grouped copying does not support this child type yet; no changes made')
    if handle is None and name:
        matches = [r for r in before.values() if app.b.get_on(r['handle'], 'Name') == name]
        if len(matches) != 1:
            raise AxureError('Ambiguous source name; provide widget_id. No changes made')
    source_info = app.widget_info(source)
    source_signatures = {key: signature(app, package, before[key]['handle']) for key in source_tree}
    source_infos = {key: app.widget_info(before[key]['handle']) for key in source_tree}
    px = float(source_info['X']) + 24 if x is None else float(x)
    py = float(source_info['Y']) + 24 if y is None else float(y)
    editor = app.b.get_on(app.client, 'Editor')['$h']
    helper = app.b.get_on(editor, app.win_symbols['clipboard_helper'])['$h']
    paste_error = None
    started = False
    try:
        _check_context(app, expected_context)
        copied = app.b.invoke_on(helper, app.win_symbols['copy_method'], [
            {'$h': app.client}, {'$h': app.diagram(package)}, {'$arr': [{'$h': source}]}, True, False, False])
        if not copied:
            raise AxureError('Axure refused to copy the requested widget')
        # Native Paste otherwise uses a selected layer as its destination.
        selection = app.b.get_on(editor, 'Selection')['$h']
        _prepare_paste_root(app, package, editor, selection, expected_context)
        point = app.b.ctor(app.win_symbols['point_type'], [px, py])
        try:
            _check_context(app, expected_context)
            if app.b.invoke_on(editor, app.win_symbols['copy_destination']):
                raise AxureError('Editor is still inside a group. No Paste attempted')
            if app.b.get_on(selection, 'Count') != 0:
                raise AxureError('Destination selection changed. No Paste attempted')
            _check_context(app, expected_context)
            started = True
            pasted = app.b.invoke_on(helper, app.win_symbols['paste_method'], [{'$h': point['$h']}])
            if not pasted:
                raise AxureError('Axure refused to paste the requested widget')
        except BridgeError as exc:
            # Only this observed post-insertion failure is eligible for completion.
            if not str(exc).startswith('ArgumentOutOfRangeException:'):
                raise
            paste_error = str(exc)
        _check_context(app, expected_context)
        current = inventory(app, package, require_complete=True)
        fresh = set(current) - set(before)
        if len(fresh) != len(source_tree):
            raise AxureError(f'Expected {len(source_tree)} copied objects, found {len(fresh)}')
        roots = [key for key in fresh if current[key]['parent'] not in fresh]
        if len(roots) != 1:
            raise AxureError('Copied objects do not form one complete subtree')
        key = roots[0]
        record = current[key]
        if record['type'] != before[source_id]['type']:
            raise AxureError('Copied widget type differs from the requested source')
        reconciled = paste_error is not None or record['parent'] is not None
        if record['parent'] is not None:
            # Reparenting is a second edit. Do not detach an entire layer,
            # panel or other compound object from a destination group.
            if record['type'] not in RECOVERABLE:
                raise AxureError('Native Paste did not complete for this complex widget type')
            current = _detach(app, package, key, current, expected_context)
        elif paste_error and record['type'] not in CHECKED_GROUP_TYPES:
            raise AxureError('Cannot verify this complex widget after a paste error')
        clone = current[key]['handle']
        clone_tree = _subtree(current, key)
        if set(clone_tree) != fresh:
            raise AxureError('Copied subtree contains missing or pre-existing objects')
        mapping = dict(zip(source_tree, clone_tree))
        dx, dy = px - source_info['X'], py - source_info['Y']
        for source_key, clone_key in mapping.items():
            source_record, clone_record = before[source_key], current[clone_key]
            expected_parent = None if source_key == source_id else mapping[source_record['parent']]
            if clone_record['type'] != source_record['type'] or clone_record['parent'] != expected_parent:
                raise AxureError('Copied group hierarchy differs from its source')
            original_info = source_infos[source_key]
            info = app.widget_info(clone_record['handle'])
            if abs(info['X'] - original_info['X'] - dx) > .55 or abs(info['Y'] - original_info['Y'] - dy) > .55:
                raise AxureError('Copied widget was inserted at an unexpected location')
            if source_key != source_id and info.get('Name') != original_info.get('Name'):
                raise AxureError('Copied group member names did not match the source')
            if (signature(app, package, clone_record['handle']) != source_signatures[source_key]
                    or signature(app, package, source_record['handle']) != source_signatures[source_key]
                    or not _same_geometry(original_info, app.widget_info(source_record['handle']))):
                raise AxureError('Copy content, style or interactions did not match the source')
        if not _originals_unchanged(before, current):
            raise AxureError('Copy changed pre-existing group membership')
        _check_context(app, expected_context)
        base = new_name or f"{source_info.get('Name') or 'widget'}_copy"
        candidate, suffix = base, 2
        while app.find_widget(package, candidate) is not None:
            candidate = f'{base}{suffix}'
            suffix += 1
        _check_context(app, expected_context)
        app.b.set_on(clone, 'Name', candidate)
        _check_context(app, expected_context)
        result = app.widget_info(clone)
        if result.get('Name') != candidate:
            raise AxureError('Copy name readback failed')
        result['native_paste_reconciled'] = reconciled
        result['copied_objects'] = len(clone_tree)
        if reconciled:
            # Never consume the user's undo stack to discover whether Paste
            # recorded a command. Report only what this call could verify.
            final = inventory(app, package, require_complete=True)
            if set(final) != set(current) or not _originals_unchanged(current, final):
                raise AxureError('Copy hierarchy changed after recovery')
            _check_context(app, expected_context)
            result['undo_verified'] = False
            result['recovery_checked'] = True
        return result
    except Exception as exc:
        if not started:
            raise AxureError(f'Copy stopped before Paste: {exc}') from exc
        try:
            _rollback(app, package, before, expected_context)
            for key in source_tree:
                if (signature(app, package, before[key]['handle']) != source_signatures[key]
                        or not _same_geometry(source_infos[key], app.widget_info(before[key]['handle']))):
                    raise AxureError('Source changed during copy; rollback cannot be fully verified')
        except Exception as rollback_error:
            raise AxureError(f'{exc}; rollback failed: {rollback_error}') from exc
        raise AxureError(f'{exc}; any newly inserted copy was rolled back') from exc
