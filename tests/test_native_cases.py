"""Contract checks for conditional events. No editor or prototype needed."""
import unittest
from unittest.mock import Mock, patch

from axure_mcp import native_cases as cases, server
from axure_mcp.ops import AxureError


def sample(**more):
    return dict(page_id='11111111-1111-1111-1111-111111111111',
                widget='panel', variable='ExampleFlag', event='OnClick',
                cases=[dict(when={'equals': '1'}, actions=[dict(action='assign', value='2')]),
                       dict(actions=[dict(action='assign', value='1')])]) | more


def validate(args):
    cases.validate(args, server._validate_value)


class ScenarioTests(unittest.TestCase):
    def test_compiles_supported_events(self):
        for event in cases.EVENTS:
            validate(sample(event=event))

    def test_no_custom_script_or_event(self):
        for invalid in [sample(event='OnKeyPress'), sample(variable='OnLoadVariable'),
                        sample(variable='a/b'), sample(variable=''), sample(widget='  '),
                        sample(cases=[]), sample(page_id='missing')]:
            with self.assertRaises(AxureError):
                validate(invalid)

    def test_strict_actions(self):
        for a in [dict(action='navigate', page_id='unknown'), dict(action='assign', value='[[1]]'),
                  dict(action='move_x', distance=True, target='test'), dict(action='show', target=' '),
                  dict(action='hide', target='x', value='1'), dict(action='assign')]:
            with self.assertRaises(AxureError):
                validate(sample(cases=[dict(actions=[a])]))

    def test_condition_order(self):
        on, off = sample()['cases']
        for rows in [[off, on], [on, on], [dict(off, when={})],
                     [dict(off, when={'equals': '0','differs':'1'})],
                     [dict(actions=[dict(action='navigate', page_id=sample()['page_id']),
                                    dict(action='assign', value='1')])]]:
            with self.assertRaises(AxureError):
                validate(sample(cases=rows))

    def test_one_existing_event_blocks_mutations(self):
        app = Mock()
        app.b.invoke_on.return_value = cases.ref(42)
        screen = cases.NativeCases(app, 1, Mock())
        with self.assertRaisesRegex(AxureError, 'already exists'):
            screen.execute(11, sample(dry_run=False))
        app.save.assert_not_called()
        app.b.ctor.assert_not_called()

    def test_dry_run_has_no_side_effects(self):
        app = Mock()
        app.b.invoke_on.side_effect = [None, cases.ref(4),cases.ref(5),None]
        view = cases.NativeCases(app, 1, Mock())
        result = view.execute(8, sample(create_if_missing=True))
        self.assertFalse(result['saved'])
        self.assertTrue(result['would_create'])
        app.b.ctor.assert_not_called()
        app.save.assert_not_called()
        app.b.set_on.assert_not_called()

    def test_empty_dynamic_panel_text_does_not_set_caption(self):
        from axure_mcp.ops import Axure
        app = Mock()
        app.b.ctor.return_value = cases.ref(9)
        app._insert_widget.return_value = 9
        Axure.add_widget(app, 2, 'dynamicpanel', 'gesture', '')
        self.assertNotIn('Text', [a.args[1] for a in app.b.set_on.call_args_list])
        app.b.ctor.reset_mock()
        with self.assertRaises(AxureError):
            Axure.add_widget(app, 2, 'dynamicpanel', 'gesture', 'unsupported')
        app.b.ctor.assert_not_called()
