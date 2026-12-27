"""Native click, swipe and load cases for the supported Windows editor."""
import re
import uuid

from .batch import obj, TEXT, FLAG
from .ops import AxureError
from .windows_copy import _context, _check_context

EVENTS = ('OnClick', 'OnSwipeLeft', 'OnSwipeRight', 'OnLoad')
VALUES = ('0', '1', '2')
FLAG_VALUE = {'type': 'string', 'enum': list(VALUES)}
MODEL = "Axure.DocumentModel."


def tool():
    condition = obj({'equals': FLAG_VALUE, 'differs': FLAG_VALUE})
    action = obj({
        'action': {'type': 'string', 'enum': ['assign', 'navigate', 'show', 'hide', 'move_x']},
        'value': FLAG_VALUE, 'page_id': TEXT, 'target': TEXT,
        'distance': {'type': 'integer', 'minimum': -2000, 'maximum': 2000}
    }, ['action'])
    case = obj({'when': condition, 'actions': {'type': 'array', 'items': action,
                                               'minItems': 1, 'maxItems': 12}}, ['actions'])
    return {
        'name': 'axure_add_native_cases',
        'description': ('Windows only. Add a new event on a named widget. Compare one project '
                        'variable (0, 1 or 2) in ordered cases. An unconditional final case is '
                        'the fallback. Use a dynamic panel for swipes. This adds interactions '
                        'to a saved test copy, not application security. Dry run is the default.'),
        'inputSchema': obj({
            'page_id': TEXT, 'widget': TEXT, 'event': {'type': 'string', 'enum': list(EVENTS)},
            'variable': TEXT, 'create_if_missing': FLAG, 'dry_run': FLAG,
            'cases': {'type': 'array', 'minItems': 1, 'maxItems': 4, 'items': case},
        }, ['page_id', 'widget', 'event', 'variable', 'cases'])
    }


def validate(args, check):
    check(args, tool()['inputSchema'], 'arguments')
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,47}', args['variable']):
        raise AxureError('Use a simple project variable name')
    if args['variable'].casefold() == 'onloadvariable':
        raise AxureError('Use a dedicated project variable')
    if not args['widget'].strip() or not 1 <= len(args['cases']) <= 4:
        raise AxureError('Expected a widget and one to four cases')
    fields = {'assign': {'value'}, 'navigate': {'page_id'}, 'show': {'target'},
              'hide': {'target'}, 'move_x': {'target', 'distance'}}
    seen = set()
    for index, case in enumerate(args['cases']):
        when = case.get('when')
        if when is None:
            if index != len(args['cases'])-1:
                raise AxureError('Only the last case may be unconditional')
        else:
            if len(when) != 1 or tuple(when.items()) in seen:
                raise AxureError('Each condition needs exactly one unique comparison')
            seen.add(tuple(when.items()))
        actions = case['actions']
        if not 1 <= len(actions) <= 12:
            raise AxureError('Expected one to twelve actions')
        for i, action in enumerate(actions):
            kind = action['action']
            if set(action) - {'action'} != fields[kind]:
                raise AxureError('Missing or unrelated arguments for ' + kind)
            if kind == 'navigate' and i != len(actions)-1:
                raise AxureError('Place navigation last')
            if 'target' in action and not action['target'].strip():
                raise AxureError('Empty target')
            if kind == 'move_x' and not action['distance']:
                raise AxureError('Expected a nonzero horizontal distance')
    if len(names_requested(args)) > 16:
        raise AxureError('Expected at most sixteen distinct targets')
    for page in [args['page_id']] + [a['page_id'] for c in args['cases']
                                    for a in c['actions'] if 'page_id' in a]:
        try:
            if str(uuid.UUID(page)) != page.lower():
                raise ValueError()
        except ValueError:
            raise AxureError('Expected canonical page IDs') from None


def names_requested(args):
    return {args['widget']} | {a['target'] for case in args['cases']
                                for a in case['actions'] if 'target' in a}


def ref(handle):
    return {'$h': handle}


class NativeCases:
    """Handle lifetime is limited to a single page and one guarded request."""
    def __init__(self, app, package, guard):
        self.app = app
        self.package = package
        self.b = app.b
        self.guard = guard
        self.append_method = None

    def make(self, kind, *args):
        group = 'Interaction.' if kind.startswith('Ix') else 'Expressions.'
        return self.b.ctor(MODEL + group + kind, [ref(self.package), *args])['$h']

    def literal(self, value):
        return self.make('StringLiteral', value, ref(self.app._empty_scope()), None, None)

    def push(self, function, expr):
        if self.append_method is None:
            methods = self.b.members(MODEL+'Expressions.FCall')['methods']
            matches = [m['name'] for m in methods if len(m['params']) == 1
                       and m['params'][0].strip().endswith('.Expr') and m['returns']=='System.Int32']
            if len(matches) != 1:
                raise AxureError('Unsupported function argument layout')
            self.append_method = matches[0]
        self.b.invoke_on(function, self.append_method, [ref(expr)])

    def condition(self, variable, predicate):
        if predicate is None:
            return None
        function = self.make('FCall')
        self.b.set_on(function, 'FunctionName', 'GetGlobalVariableValue')
        self.push(function, self.make('GlobalVariableLiteral', ref(variable)))
        operator, value = next(iter(predicate.items()))
        return self.make('BinaryExpr', 'Equals' if operator == 'equals' else 'NotEquals',
                         ref(function), ref(self.literal(value)))

    def assignment(self, variable, value):
        action = self.make('IxActionSetFunction', 'SetGlobalVariableValue')
        self.b.invoke_on(action, 'bNyI', [ref(variable)])
        block = self.b.get_on(action, 'Action')['$h']
        collection = self.b.get_on(block, 'SubExpressions')['$h']
        function = self.b.iter(collection, limit=2)[0]['$h']
        self.push(function, self.literal(value))
        if self.b.get_on(function, 'ArgCount') != 2:
            raise AxureError('Incomplete variable expression')
        return action, None

    def build(self, variable, item):
        kind = item['action']
        if kind == 'assign':
            return self.assignment(variable, item['value'])
        if kind == 'navigate':
            return self.app._build_action(self.package, kind, item['page_id'])
        if kind == 'move_x':
            return self.app._build_action(self.package, 'move', target_widget=item['target'],
                                          value=item['distance'], mode='by', wait_ms=150)
        return self.app._build_action(self.package, 'show_hide', target_widget=item['target'],
                                      fade=kind.title())

    def write(self, interaction, event, rows):
        root = self.b.get_on(interaction, 'Tree')

        def insert(parent, index, handle):
            self.guard()
            result = self.b.invoke_on(interaction, 'TNFt', [None, parent, index, ref(handle)])
            return ref(result['$h'])

        event_node = insert(ref(root['$h']), 0, self.make('IxEvent', event))
        for index, (condition, actions) in enumerate(rows):
            case = self.make('IxCase')
            if condition is not None:
                self.b.set_on(case, 'Condition', ref(condition))
                self.b.set_on(case, 'IsNewIfGroup', index == 0)
            node = insert(event_node, index, case)
            for slot, (action, deferred) in enumerate(actions):
                insert(node, slot, action)
                if deferred:
                    self.app._apply_deferred(action, deferred)

    def execute(self, widget, args):
        b = self.b
        interaction = self.app._ix_map(widget)
        existing = b.invoke_on(interaction, 'fJuI', [args['event']])
        if isinstance(existing, dict) and existing.get('$h'):
            raise AxureError('Event already exists. Inspect it before adding cases')
        registry = b.invoke_on(b.invoke_on(self.package, 'K3FB')['$h'], 'Jt4G')['$h']
        found = b.invoke_on(registry, 'cthQ', [args['variable'], False])
        if not found and not args.get('create_if_missing'):
            raise AxureError('Missing variable. Set create_if_missing to use a new flag')
        if found and b.get_on(found['$h'], 'Name') != args['variable']:
            raise AxureError('Variable name differs in case')
        result = dict(saved=False, event=args['event'], cases=len(args['cases']),
                      actions=sum(len(c['actions']) for c in args['cases']))
        if args.get('dry_run', True):
            return dict(result, would_create=not bool(found))
        self.guard()
        if not found:
            variables = b.invoke_on(registry, 'CtaF')['$h']
            index = len(b.iter(variables, limit=257))
            if index >= 256:
                raise AxureError('Too many variables for safe insertion')
            found = b.invoke_on(registry, 'htho', [args['variable'], '0', index])
        var = found['$h']
        rows = [(self.condition(var, c.get('when')), [self.build(var, a) for a in c['actions']])
                for c in args['cases']]
        # The editor may have changed while the expressions were being prepared.
        self.guard()
        live = b.invoke_on(interaction, 'fJuI', [args['event']])
        if isinstance(live, dict) and live.get('$h'):
            raise AxureError('Event appeared during preparation. No cases added')
        self.write(interaction, args['event'], rows)
        self.guard()
        actual = [event['cases'] for event in self.app.interactions(widget)
                  if event['type'] == args['event']]
        if len(actual) != 1 or [len(c['actions']) for c in actual[0]] != [len(r[1]) for r in rows]:
            raise AxureError('Unexpected case or action counts. Inspect the test copy before retrying')
        self.guard()
        self.app.save(self.package)
        return dict(result, saved=True)


def execute(app, args, pin):
    context = _context(app)
    def guard():
        pin()
        _check_context(app, context)
        if app.b.dialogs():
            raise AxureError('Dismiss editor dialogs first')
    guard()
    if not context[1] or str(app.b.ping().get('appVersion')) != '11.0.0.4150':
        raise AxureError('This tool requires a saved file on the tested Windows build')
    ids = {str(p['id']).lower() for p in app.pages()}
    if args['page_id'].lower() not in ids:
        raise AxureError('Unknown page')
    package = app.open_page(args['page_id'])
    guard()
    names = names_requested(args)
    for case in args['cases']:
        for action in case['actions']:
            if 'page_id' in action and action['page_id'].lower() not in ids:
                raise AxureError('Unknown destination')
    handles = {}
    widgets = app.widgets(package, deep=True)
    for name in sorted(names):
        matches = [w['handle'] for w in widgets
                   if (w.get('Name') or '').casefold() == name.casefold()]
        if len(matches) != 1 or app.b.get_on(matches[0], 'Name') != name:
            raise AxureError('Expected exactly one named widget')
        handles[name] = matches[0]
    if args['event'].startswith('OnSwipe'):
        from .ops import WIDGET_TYPES
        actual = app.b.identity(handles[args['widget']])['type']
        if actual != WIDGET_TYPES['dynamicpanel']:
            raise AxureError('Use a dynamic panel for horizontal swipes')
    guard()
    return NativeCases(app, package, guard).execute(handles[args['widget']], args)
