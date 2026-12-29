"""Bounded Windows page writes and repeatable, assertion-based verification."""
import math
import re
import uuid

from .ops import AxureError, WIDGET_TYPES
from .windows_copy import inventory, _context, _check_context, _originals_unchanged

KINDS = ('shape', 'button', 'textbox', 'textarea')
LIMIT = 60
STYLE = {'fill': 'FillARGB', 'text_color': 'ForeGroundFillARGB',
         'border_color': 'BorderFillARGB', 'corner_radius': 'CornerRadius',
         'border_width': 'BorderWidth', 'font_size': 'FontSize'}
PADDING = ('PaddingLeft', 'PaddingTop', 'PaddingRight', 'PaddingBottom')
ALIGN = {'align': ('HorizontalAlignment', {'left': 'Near', 'center': 'Center', 'right': 'Far'}),
         'valign': ('VerticalAlignment', {'top': 'Near', 'middle': 'Center', 'bottom': 'Far'})}
GEOMETRY = ('x', 'y', 'width', 'height')
TEXT = {'type': 'string'}
FLAG = {'type': 'boolean'}


def obj(properties, required=()):
    return {'type': 'object', 'properties': properties, 'required': list(required),
            'additionalProperties': False}


def tools():
    entry = obj({
        'name': TEXT, 'kind': {'type': 'string', 'enum': list(KINDS)},
        'text': TEXT, 'visible': FLAG,
        'style': obj({
            **{k: TEXT if prop.endswith('ARGB') else {'type': 'number', 'minimum': 0}
               for k, prop in STYLE.items()},
            **{k: {'type': 'string', 'enum': list(mapping)} for k, (_, mapping) in ALIGN.items()},
            'bold': FLAG,
            'padding': {'type': 'array', 'minItems': 4, 'maxItems': 4,
                        'description': 'Left, top, right, bottom in page units.',
                        'items': {'type': 'number', 'minimum': 0, 'maximum': 1000}},
        }),
        'actions': {'type': 'array', 'maxItems': 12, 'description': 'Ordered OnClick actions.',
                    'items': obj({'action': {'type': 'string', 'enum': [
                        'native_back', 'navigate', 'wait', 'show_hide']},
                        'target_page_id': TEXT, 'target_widget': TEXT,
                        'fade': {'type': 'string', 'enum': ['Show', 'Hide', 'Toggle']},
                        'wait_ms': {'type': 'integer', 'minimum': 0, 'maximum': 60000}},
                        ['action'])},
        **{k: {'type': 'number', 'minimum': 1 if k in ('width', 'height') else -100000,
               'maximum': 100000} for k in GEOMETRY}
    }, ['name'])
    result = []
    for write in (True, False):
        # Never mutate the verify schema when extending the write contract.
        row_schema = dict(entry, required=['name', 'kind', *GEOMETRY] if write else ['name'])
        fields = {'page_id': TEXT, 'page_name': TEXT,
                  'widgets': {'type': 'array', 'items': row_schema, 'minItems': 1, 'maxItems': LIMIT}}
        if write:
            fields['dry_run'] = FLAG
        else:
            fields['exact'] = FLAG
        result.append({
            'name': 'axure_batch_write' if write else 'axure_verify_page',
            'description': (
                'Windows: append 1-60 new named widgets on one specified page. Each requires kind, '
                'name, x, y, width, height. Requires AXURE_EXPECTED_FILE. Preflight with dry_run. '
                'Saves once after readback. A pre-save failure attempts removal of confirmed additions. Inspect any incomplete recovery or uncertain save before retrying.'
                if write else 'Windows: compare named widgets with expected fields on one specified '
                'page. Checks initial visibility and ordered OnClick actions. exact also rejects '
                'unlisted widgets. Returns field-level mismatches without saving.'),
            'inputSchema': obj(fields, ['widgets'])
        })
    return result


def validate(args, write, validate_value):
    contract = tools()[0 if write else 1]['inputSchema']
    validate_value(args, contract, 'arguments')
    if len([k for k in ('page_id', 'page_name') if k in args]) != 1:
        raise AxureError('Specify exactly one page_id or page_name')
    if not args.get('page_id', args.get('page_name')).strip():
        raise AxureError('Empty page selector')
    rows = args['widgets']
    if not 1 <= len(rows) <= LIMIT:
        raise AxureError('Expected 1-60 widgets')
    names = set()
    for row in rows:
        name = row['name']
        if not name.strip() or name.strip() != name or len(name) > 128 or name.casefold() in names:
            raise AxureError('Names must be nonempty, trimmed, unique and at most 128 characters')
        names.add(name.casefold())
        if write and not all(k in row for k in ('kind', *GEOMETRY)):
            raise AxureError('Each new widget needs kind, x, y, width and height')
        if '\0' in row.get('text', '') or '\0' in name:
            raise AxureError('Embedded NUL is not supported')
        if len(row.get('text', '')) > 8192:
            raise AxureError('Text exceeds batch limit')
        if any(not math.isfinite(row[k]) for k in GEOMETRY if k in row):
            raise AxureError('Geometry must be finite')
        for k, value in row.get('style', {}).items():
            if k == 'padding':
                if len(value) != 4 or not all(0 <= side <= 1000 for side in value):
                    raise AxureError('Expected four padding values in the range 0-1000')
                continue
            if k in ALIGN or k == 'bold':
                continue
            if STYLE[k].endswith('ARGB'):
                if not re.fullmatch(r'#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})', value):
                    raise AxureError('Expected #RRGGBB or #AARRGGBB')
            elif not 0 <= value <= 1000 or (k == 'font_size' and value < 1):
                raise AxureError('Style out of range')
        actions = row.get('actions', [])
        if len(actions) > 12:
            raise AxureError('At most 12 actions per widget')
        for index, a in enumerate(actions):
            if write and a['action'] in ('navigate', 'native_back') and index != len(actions)-1:
                raise AxureError('Place navigation last in the OnClick case')
            fields = {'native_back': set(), 'navigate': {'target_page_id'},
                      'wait': {'wait_ms'}, 'show_hide': {'target_widget', 'fade'}}
            if set(a) - {'action'} != fields[a['action']]:
                raise AxureError('Missing or unrelated action arguments')
            if a['action'] == 'navigate':
                try:
                    if str(uuid.UUID(a['target_page_id'])) != a['target_page_id'].lower():
                        raise ValueError('Use a canonical UUID')
                except ValueError as exc:
                    raise AxureError('Expected a valid target page UUID') from exc
            if a['action'] == 'show_hide' and not a['target_widget'].strip():
                raise AxureError('Missing widget target')


def _index(app, package, snapshot=None):
    names = {}
    records = inventory(app, package, require_complete=True)
    if snapshot is not None:
        snapshot.update(records)
    for item in records.values():
        name = app.b.get_on(item['handle'], 'Name') or ''
        if name:
            names.setdefault(name.casefold(), []).append((name, item))
    return names


def _action_matches(expected, actual):
    links = actual.get('targets') or []
    kind = expected['action']
    if kind in ('navigate', 'native_back'):
        if len(links) != 1 or links[0].get('link_type') not in (None, 'Current'):
            return False
        dest = links[0].get('link', {})
        if kind == 'native_back':
            return dest.get('type') == 'BackUrl'
        return (dest.get('type') == 'Page' and
                str(dest.get('page_id')).lower() == str(uuid.UUID(expected['target_page_id'])))
    if kind == 'wait':
        return ('WaitAction' in str(actual.get('TypeName')) and
                re.search(r'(?<!\d)' + str(expected['wait_ms']) + r'\s*ms\b',
                          actual.get('EditorText') or '') is not None)
    return (len(links) == 1 and links[0].get('widget') == expected['target_widget']
            and links[0].get('FadeActionType') == expected['fade'])


def inspect(app, package, rows, exact):
    found = _index(app, package)
    mismatches = []

    def check(name, field, ok):
        if not ok:
            mismatches.append({'name': name, 'field': field})
    if exact:
        check('', 'widget_count', app.widget_count(package) == len(rows))
    for row in rows:
        name = row['name']
        matches = found.get(name.casefold(), [])
        if len(matches) != 1 or matches[0][0] != name:
            check(name, 'missing_or_ambiguous', False)
            continue
        entry = matches[0][1]
        h = entry['handle']
        info = app.widget_info(h)
        if 'kind' in row:
            check(name, 'kind', entry['type'] == WIDGET_TYPES[row['kind']])
        for field in GEOMETRY:
            if field in row:
                actual = info.get(field.capitalize())
                check(name, field, type(actual) in (int, float) and abs(actual-row[field]) <= .51)
        if 'text' in row:
            check(name, 'text', 'Text' in info and
                  (info['Text'] or '').replace('\r\n', '\n') == row['text'].replace('\r\n', '\n'))
        if 'visible' in row:
            check(name, 'InitialVisible', info.get('InitialVisible') is row['visible'])
        if row.get('style'):
            style = app.widget_style(package, handle=h)
            for field, expected in row['style'].items():
                if field == 'padding':
                    for side, size in zip(PADDING, expected):
                        value = style.get(side)
                        check(name, 'style.' + side, type(value) in (int, float) and abs(value-size) < .01)
                    continue
                if field in ALIGN:
                    attribute, mapping = ALIGN[field]
                    check(name, 'style.' + field, style.get(attribute) == mapping[expected])
                    continue
                if field == 'bold':
                    actual = style.get('Bold')
                    if isinstance(actual, str):
                        actual = {'TRUE': True, 'FALSE': False}.get(actual.upper())
                    check(name, 'style.bold', actual is expected)
                    continue
                actual = style.get(STYLE[field])
                if isinstance(expected, str):
                    expected = ('#FF'+expected[1:] if len(expected) == 7 else expected).upper()
                    ok = str(actual).upper() == expected
                else:
                    ok = type(actual) in (float, int) and abs(actual-expected) < .01
                check(name, 'style.'+field, ok)
        if 'actions' in row:
            events = app.interactions(h)
            clicks = [c for e in events if e['type'] == 'OnClick' for c in e['cases']]
            expected = row['actions']
            actual = clicks[0]['actions'] if len(clicks) == 1 else []
            check(name, 'OnClick', len(clicks) == int(bool(expected)) and len(actual) == len(expected))
            for i, (a, b) in enumerate(zip(expected, actual)):
                check(name, 'actions.'+str(i), _action_matches(a, b))
    return {'ok': not mismatches, 'checked': len(rows), 'mismatches': mismatches}


def execute(app, args, write, guard):
    context = _context(app)

    def pinned():
        _check_context(app, context)
        guard()
        if app.b.dialogs():
            raise AxureError('Dismiss the blocking dialog before continuing')

    pinned()
    pages = app.pages()
    selector = 'page_id' if 'page_id' in args else 'page_name'
    matches = [p for p in pages if str(p['id' if selector == 'page_id' else 'name']).casefold()
               == args[selector].casefold()]
    if len(matches) != 1:
        raise AxureError('Expected exactly one matching page')
    page_id = matches[0]['id']
    package = app.open_page(page_id)
    pinned()
    rows = args['widgets']
    if not write:
        report = inspect(app, package, rows, args.get('exact', False))
        pinned()
        return dict(report, saved=False, page_id=page_id)
    if not context[1]:
        raise AxureError('A saved document is required before appending widgets')
    before = {}
    existing = _index(app, package, before)
    names = {w['name'] for w in rows}
    ids = {str(p['id']).lower() for p in pages}
    for row in rows:
        if row['name'].casefold() in existing:
            raise AxureError('A batch name already exists; no changes made')
        for a in row.get('actions', []):
            if 'target_page_id' in a and str(uuid.UUID(a['target_page_id'])) not in ids:
                raise AxureError('Unknown page reference')
            if 'target_widget' in a and a['target_widget'] not in names:
                raise AxureError('Batch widget references must resolve within this request')
    pinned()
    if args.get('dry_run'):
        return {'ok': True, 'planned': len(rows), 'saved': False, 'page_id': page_id}
    handles = {}
    created = {}
    saving = False

    def restore():
        # Handles may be reassigned by the bridge. Only remove confirmed new
        # top-level objects, never a name match or a concurrent insertion.
        pinned()
        current = inventory(app, package, require_complete=True)
        if not _originals_unchanged(before, current):
            raise AxureError('Original widget structure changed')
        for key, row in reversed(list(created.items())):
            if key not in current:
                continue
            record = current[key]
            if (key in before or record['parent'] is not None
                    or record['type'] != WIDGET_TYPES[row['kind']]
                    or app.b.get_on(record['handle'], 'Name') != row['name']):
                raise AxureError('Ownership of a new widget is uncertain')
            pinned()
            app.delete_widget(package, handle=record['handle'])
            pinned()
            current = inventory(app, package, require_complete=True)
        if set(before) != set(current) or not _originals_unchanged(before, current):
            raise AxureError('Untracked changes remain on the page')

    try:
        for w in rows:
            pinned()
            handles[w['name']] = app.add_widget(package, **{k: v for k, v in w.items()
                if k in ('kind', 'name', 'text', *GEOMETRY)})
            key = app.b.identity(handles[w['name']])['id']
            if not key or key in before or key in created:
                raise AxureError('Expected a unique new widget identity')
            created[key] = w
        for w in rows:
            h = handles[w['name']]
            if w.get('style'):
                pinned()
                app.style(package, handle=h, **w['style'])
            if 'visible' in w:
                pinned()
                app.update_widget(package, handle=h, visible=w['visible'])
            if w.get('actions'):
                pinned()
                app.add_actions(package, handle=h, event='OnClick', actions=w['actions'])
        pinned()
        result = inspect(app, package, rows, False)
        if not result['ok']:
            raise AxureError('Readback mismatch: '+result['mismatches'][0]['field'])
        pinned()
        saving = True
        app.save(package)
        pinned()
    except Exception as exc:
        if saving:
            status = 'save outcome uncertain; inspect the saved copy before retrying'
        else:
            try:
                restore()
                status = 'created widgets removed and page membership verified'
            except Exception as recovery:
                status = 'recovery incomplete; inspect the page before retrying: ' + str(recovery)
        raise AxureError(f'Batch interrupted; {status}. {exc}') from exc
    return dict(result, page_id=page_id, saved=True, created=len(handles))
