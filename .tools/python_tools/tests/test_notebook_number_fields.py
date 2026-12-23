"""Number fields of converted notebooks accept what they accept in Colab.

Colab's `#@param {type:"number"}` takes decimals whatever its default value is.
The converter made an integer-only field when the default was a whole number,
so a pixel size of 0.325 could not be entered in the StarDist 2D export form.
"""

import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / ".tools" / "notebook_autoconversion"))

try:
    from code_utils_one_cell import code_to_cell, param_to_widget
except ImportError:  # pragma: no cover - the converter needs nbformat
    code_to_cell = param_to_widget = None


class Widget:
    """Stand-in for the ipywidgets used here, with the value conversion of the real fields."""

    def __init__(self, kind, value=None, **_):
        self.kind = kind
        self.value = value

    def __setattr__(self, name, value):
        if name == "value" and value is not None:
            value = {"FloatText": float, "IntText": int}.get(self.kind, lambda x: x)(value)
        object.__setattr__(self, name, value)

    def on_click(self, function):
        self.click = lambda: function(self)

    def clear_output(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def fake_modules():
    widgets = types.ModuleType("ipywidgets")
    for kind in ("FloatText", "IntText", "Checkbox", "Text", "Button", "Output"):
        setattr(widgets, kind, lambda *_, kind=kind, **kwargs: Widget(kind, **kwargs))
    widgets.HBox = lambda children: children
    display = types.ModuleType("IPython.display")
    display.Markdown, display.display, display.clear_output = (lambda text: text), (lambda *_: None), (lambda: None)
    pyplot = types.ModuleType("matplotlib.pyplot")
    pyplot.show = lambda: None
    matplotlib = types.ModuleType("matplotlib")
    matplotlib.pyplot = pyplot
    return {"ipywidgets": widgets, "IPython": types.ModuleType("IPython"), "IPython.display": display,
            "matplotlib": matplotlib, "matplotlib.pyplot": pyplot, "yaml": types.ModuleType("yaml")}


@unittest.skipIf(code_to_cell is None, "nbformat is not installed")
class NumberFieldTests(unittest.TestCase):
    def test_field_types(self):
        for line, field, function in (
            ('PixelSize = 1 #@param {type:"number"}', "FloatText", "ipywidgets_number"),
            ('number_of_epochs =   100 #@param {type:"number"}', "FloatText", "ipywidgets_number"),
            ('initial_learning_rate = 0.0003 #@param {type:"number"}', "FloatText", ""),
            ('min_fraction = 1e-4 #@param {type:"number"}', "FloatText", "ipywidgets_number"),
            ('Weight = 3 #@param {type:"integer"}', "IntText", ""),
        ):
            code, name, value_function = param_to_widget(line)
            self.assertIn("widgets.%s(" % field, code, line)
            self.assertEqual((name, value_function), (line.split()[0], function), line)

    def test_values_reach_the_notebook_as_in_colab(self):
        source = 'PixelSize = 1 #@param {type:"number"}\nbatch_size = 2 #@param {type:"number"}\nrate = 0.5 #@param {type:"number"}\n'
        cells, _, _ = code_to_cell(source, time_imported=False, ipywidget_imported=False, function_name="function_0")
        space = {}
        with mock.patch.dict(sys.modules, fake_modules()), mock.patch("builtins.print"):
            exec(cells[0].source, space)
            saved = {}
            space["ipywidgets_edit_yaml"] = lambda path, key, value: saved.__setitem__(key, value)
            for typed, expected in ((None, 1), (0.325, 0.325), (1.6, 1.6), (2, 2)):
                if typed is not None:
                    space["widget_PixelSize"].value = typed
                space["button_function_0"].click()
                self.assertEqual(space["PixelSize"], expected)
                self.assertIs(type(space["PixelSize"]), type(expected))
                self.assertEqual(saved["function_0_PixelSize"], expected)
        # Counts stay integers: StarDist and Keras need batch_size = 2, not 2.0.
        self.assertIs(type(space["batch_size"]), int)
        self.assertEqual((space["batch_size"], space["rate"]), (2, 0.5))

    def test_the_helper_is_defined_before_it_is_used(self):
        cells, _, _ = code_to_cell("import os\n", time_imported=False, ipywidget_imported=False, function_name="function_0")
        self.assertRegex(cells[0].source, re.compile(r"^def ipywidgets_number\(value\):$", re.M))


if __name__ == "__main__":
    unittest.main()
