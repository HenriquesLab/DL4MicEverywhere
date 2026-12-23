"""Section references follow the renumbered headings in converted notebooks.

The notebook converter removes Colab-only sections and renumbers the remaining
headings. These tests check that explicit references ("section 3.3",
"sections 1 - 4", "(see 5.)") in Markdown, runtime messages and comments are
renumbered with them, that references to removed sections are explained, and
that executable code (numbers, unrelated strings, shell lines) is unchanged.

Two runtime messages say which section they mean ("load <model_name> in
section N", "check the parameters in Section N"); they must point to the
heading with that title even where the original notebook gives the wrong
number.

The synthetic-fixture tests need only the standard library. The tests on the
real notebooks also need nbformat (used by the converter) and are skipped
without it.
"""

import copy
import io
import re
import sys
import tempfile
import tokenize
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
CONVERTER = REPO_ROOT / ".tools" / "notebook_autoconversion"
sys.path.insert(0, str(CONVERTER))

import section_references as refs  # noqa: E402
from markdown_utils import markdown_to_cell  # noqa: E402
from sections import remove_section_list  # noqa: E402

try:
    import nbformat  # noqa: F401
    from transform import remove_sections_and_update_references, transform_nb
except ImportError:  # pragma: no cover - nbformat is optional for these tests
    nbformat = None


class Cell(object):
    """Minimal stand-in for an nbformat cell."""

    def __init__(self, cell_type, source):
        self.cell_type = cell_type
        self.source = source
        self.metadata = {}


def md(source):
    return Cell("markdown", source)


def code(source):
    return Cell("code", source)


def convert(cells, sections_to_remove):
    """The converter's removal + rewrite steps, with one localizer index per cell."""
    localizer = {}
    for index, cell in enumerate(cells):
        if cell.cell_type == "markdown":
            _, localizer = markdown_to_cell(cell.source, localizer, index)
    originals = refs.record_source_sections(cells)
    titles = refs.source_heading_titles(cells)
    remaining, _ = remove_section_list(cells, localizer, sections_to_remove)
    mapping, removed = refs.build_section_map(remaining, originals)
    summary = refs.rewrite_section_references(remaining, mapping, removed, originals, titles)
    return remaining, mapping, removed, summary


def fixture():
    return [
        # Like "# **3D-RCAN**": a title, not section 3.
        md("# **3D-Tool**\nA title that starts with a number is not section 3."),
        md("# **0. Before getting started**\n"
           "Run sections 1 - 4, then use section 5 to evaluate. Your drive is connected in section 1.1.\n"
           "Run **sections 1 and 2** to set up."),
        md("# **1. Install**"),
        md("## **1.1. Install key dependencies**"),
        code("!pip install foo==1.2.3\n"),
        md("## **1.2. Load key dependencies**"),
        code("import numpy as np\n"
             "version = '1.20.8'\n"
             "lr = 0.0003\n"
             "x = 3.3\n"
             "for i in range(5):\n"
             "    pass\n"
             "print('See section 3.2 for parameters')\n"),
        md("# **2. Initialise the Colab session**"),
        md("## **2.1. Mount your Google Drive**"),
        code("%matplotlib inline\nprint('mounted')\n"),
        md("# **3. Select your parameters**\n"
           "See section 3.3 for augmentation (see 4.).\n"
           "The download is 3.1 MB; see the docs."),
        md("## **3.1. Download a test dataset**"),
        md("## **3.2. Main training parameters**\nUse section 3.1. first."),
        code("if exists:\n"
             "    print(bcolors.WARNING + 'load ' + name + ' in section 3.3' + bcolors.ENDC)\n"
             "# Here we create a model according to section 5.\n"
             "msg = f\"check Section {n} and section 3.2\"\n"
             "print(\"Please check the parameters in Section 3.1\")\n"),
        md("## **3.3. Data augmentation**"),
        md("# **4. Train the network**\nThe model from section 4.3 is used.\nSections 2 - 3 prepare everything."),
        md("# **5. Evaluate your model**"),
        code("value = (\nprint('in section 3.3')\n"),
        md("# **6. Version log**\n* Fixed a bug in section 3.2."),
    ]


class SyntheticFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cells, cls.mapping, cls.removed, cls.summary = convert(fixture(), ["1.1.", "2."])

    def heading_cell(self, title):
        return next(c for c in self.cells if title in c.source.split("\n")[0])

    def test_sections_are_removed_and_headings_renumbered(self):
        headings = [cell.source.split("\n")[0] for cell in self.cells if cell.source.startswith("#")]
        self.assertEqual(headings, [
            "# **3D-Tool**",
            "# **0. Before getting started**",
            "# **1. Install**",
            "## **1.1. Load key dependencies**",
            "# **2. Select your parameters**",
            "## **2.1. Download a test dataset**",
            "## **2.2. Main training parameters**",
            "## **2.3. Data augmentation**",
            "# **3. Train the network**",
            "# **4. Evaluate your model**",
            "# **5. Version log**",
        ])
        self.assertEqual(self.mapping["1.2."], "1.1.")
        self.assertEqual(self.mapping["3.3."], "2.3.")
        self.assertEqual(self.mapping["5."], "4.")
        self.assertEqual(self.mapping["3."], "2.")
        self.assertEqual(self.mapping["6."], "5.")
        self.assertEqual(self.removed, {"1.1.", "2.", "2.1."})
        self.assertFalse(any(refs.METADATA_KEY in cell.metadata for cell in self.cells))

    def test_markdown_references_follow_the_headings(self):
        intro = self.heading_cell("Before getting started").source
        self.assertIn("Run sections 1 - 3, then use section 4 to evaluate.", intro)
        self.assertIn("Run **section 1** to set up.", intro)
        parameters = self.heading_cell("Select your parameters").source
        self.assertIn("See section 2.3 for augmentation (see 3.).", parameters)
        self.assertIn("Use section 2.1. first.", self.heading_cell("Main training parameters").source)

    def test_references_to_removed_sections_are_explained(self):
        self.assertIn(
            "Your drive is connected in section 1.1 of the original Colab notebook, which DL4MicEverywhere does not need.",
            self.heading_cell("Before getting started").source,
        )
        train = self.heading_cell("Train the network").source
        # 2 - 3 spans the removed section 2; only the surviving 3 (now 2) remains.
        self.assertIn("Section 2 prepare everything.", train)

    def test_see_references_to_removed_or_missing_sections(self):
        rewriter = refs.SectionReferenceRewriter(self.mapping, self.removed, list(self.mapping) + sorted(self.removed))
        self.assertEqual(
            rewriter.rewrite_text("Done (see 2.)."),
            "Done (see section 2 of the original Colab notebook, which DL4MicEverywhere does not need).",
        )
        self.assertEqual(rewriter.rewrite_text("Done (see 9.)."), "Done (see section 9 of the original ZeroCostDL4Mic notebook).")
        self.assertEqual(rewriter.rewrite_text("Run sections 1, 2 and 3."), "Run sections 1 and 2.")
        self.assertEqual(rewriter.rewrite_text("Run sections 2 and 2.1."), "Run sections 2 and 2.1 of the original Colab notebook, which DL4MicEverywhere does not need.")

    def test_numbers_missing_from_the_original_are_marked(self):
        train = self.heading_cell("Train the network").source
        self.assertIn("The model from section 4.3 of the original ZeroCostDL4Mic notebook is used.", train)

    def test_runtime_messages_and_comments_are_renumbered(self):
        messages = next(c for c in self.cells if "bcolors.WARNING" in c.source).source
        self.assertIn("' in section 2.3'", messages)
        self.assertIn("# Here we create a model according to section 4.", messages)
        self.assertIn('f"check Section {n} and section 2.2"', messages)
        # The original says 3.1 (Download a test dataset) but means 3.2 (Main
        # training parameters), which is now 2.2.
        self.assertIn('"Please check the parameters in Section 2.2"', messages)
        loader = next(c for c in self.cells if "import numpy" in c.source).source
        self.assertIn("print('See section 2.2 for parameters')", loader)

    def test_executable_code_and_unrelated_text_are_unchanged(self):
        loader = next(c for c in self.cells if "import numpy" in c.source).source
        for unchanged in ("version = '1.20.8'", "lr = 0.0003", "x = 3.3", "range(5)"):
            self.assertIn(unchanged, loader)
        parameters = self.heading_cell("Select your parameters").source
        self.assertIn("The download is 3.1 MB; see the docs.", parameters)
        self.assertIn("A title that starts with a number is not section 2.", self.heading_cell("3D-Tool").source)

    def test_cells_that_cannot_be_tokenized_are_left_alone(self):
        broken = next(c for c in self.cells if c.source.startswith("value = ("))
        self.assertEqual(broken.source, "value = (\nprint('in section 3.3')\n")
        self.assertEqual(self.summary.code_cells_skipped, 1)

    def test_version_log_keeps_original_numbers_with_a_note(self):
        log = self.heading_cell("Version log").source
        self.assertIn("* Fixed a bug in section 3.2.", log)
        self.assertIn(refs.VERSION_LOG_NOTE, log)

    def test_summary_counts(self):
        self.assertGreater(self.summary.renumbered, 0)
        self.assertEqual(self.summary.unknown_marked, 1)
        self.assertEqual(self.summary.corrected, [("3.1", "2.2", "Main training parameters")])
        self.assertIn("Section references:", self.summary.describe())
        self.assertIn('1 corrected by heading title (section 3.1 -> 2.2 "Main training parameters")', self.summary.describe())


class CodeSafetyTests(unittest.TestCase):
    def rewriter(self):
        mapping = {"1.": "1.", "3.": "2.", "3.1.": "2.1.", "3.3.": "2.3."}
        return refs.SectionReferenceRewriter(mapping, {"2."}, ["1.", "2.", "3.", "3.1.", "3.3."])

    def tokens_outside_strings(self, source):
        kinds = {tokenize.STRING, tokenize.COMMENT}
        if hasattr(tokenize, "FSTRING_MIDDLE"):
            kinds.add(tokenize.FSTRING_MIDDLE)
        return [(t.type, t.string) for t in tokenize.generate_tokens(io.StringIO(source).readline) if t.type not in kinds]

    def test_only_strings_and_comments_change(self):
        source = (
            "section = 3.3  # see section 3.3\n"
            "steps = [3.1, 3.3]\n"
            "label = 'section 3.1'\n"
            "print(f'{section} section 3.3 {3.3}')\n"
        )
        rewritten = self.rewriter().rewrite_code(source)
        self.assertEqual(self.tokens_outside_strings(source), self.tokens_outside_strings(rewritten))
        self.assertIn("# see section 2.3", rewritten)
        self.assertIn("label = 'section 2.1'", rewritten)
        self.assertIn("section = 3.3", rewritten)
        self.assertIn("steps = [3.1, 3.3]", rewritten)

    def test_shell_and_magic_lines_are_never_rewritten(self):
        source = "!echo section 3.3\n%env NOTE=section 3.3\nprint('section 3.3')\n"
        rewritten = self.rewriter().rewrite_code(source)
        self.assertEqual(rewritten, "!echo section 3.3\n%env NOTE=section 3.3\nprint('section 2.3')\n")

    def test_words_without_the_keyword_are_not_numbers_to_rewrite(self):
        rewriter = self.rewriter()
        for text in ("version 1.20.8", "3.1 MB", "step 3.3", "see the docs", "sectioning 3.3", "section 3D"):
            self.assertEqual(rewriter.rewrite_text(text), text)


LOAD_MESSAGE = ('print(bcolors.WARNING +"To continue training "+model_name+", choose a new model_name here, '
                'and load "+model_name+" in section {0}"+bcolors.ENDC)\n')
CHECK_MESSAGE = 'print("Please, read the model specifications and check the parameters in Section {0}" + bcolors.ENDC)\n'


def training_notebook(training_headings, messages):
    """A StarDist-like notebook: section 3 holds the given headings, section 4 the code."""
    return (
        [md("# **1. Install**"), md("## **1.1. Install key dependencies**"),
         md("# **2. Initialise the Colab session**"), md("# **3. Select your parameters**")]
        + [md(heading) for heading in training_headings]
        + [md("# **4. Train the network**"), code(messages), md("# **5. Use the network**")]
    )


STARDIST_LIKE = [
    "## **3.1. Download a test dataset**",
    "## **3.2. Setting main training parameters**",
    "## **3.3. Data augmentation**",
    "## **3.4. Using weights from a pre-trained model as initial weights**",
]


class MessageTargetTests(unittest.TestCase):
    """The known messages point to the heading they name, not the number they give."""

    def messages(self, cells):
        return next(cell.source for cell in cells if cell.cell_type == "code")

    def test_wrong_numbers_are_corrected_to_the_named_heading(self):
        cells, mapping, _, summary = convert(
            training_notebook(STARDIST_LIKE, LOAD_MESSAGE.format("3.3") + CHECK_MESSAGE.format("3.1")), ["2."])
        messages = self.messages(cells)
        self.assertIn('load "+model_name+" in section 2.4"', messages)
        self.assertIn('check the parameters in Section 2.2"', messages)
        self.assertEqual(summary.corrected, [
            ("3.3", "2.4", "Using weights from a pre-trained model as initial weights"),
            ("3.1", "2.2", "Setting main training parameters"),
        ])
        self.assertIn(
            '2 corrected by heading title (section 3.3 -> 2.4 "Using weights from a pre-trained model as initial weights"; '
            'section 3.1 -> 2.2 "Setting main training parameters")',
            summary.describe(),
        )
        # Every other reference keeps the exact number mapping.
        self.assertEqual(mapping["3.3."], "2.3.")
        self.assertEqual(summary.renumbered, 0)

    def test_correct_numbers_keep_the_exact_mapping(self):
        headings = [
            "## **3.1. Setting main training parameters**",
            "## **3.2. Data augmentation**",
            "## **3.3. Using weights from a pre-trained model as initial weights**",
        ]
        cells, _, _, summary = convert(
            training_notebook(headings, LOAD_MESSAGE.format("3.3") + CHECK_MESSAGE.format("3.1")), ["2."])
        messages = self.messages(cells)
        self.assertIn('load "+model_name+" in section 2.3"', messages)
        self.assertIn('check the parameters in Section 2.1"', messages)
        self.assertEqual(summary.corrected, [])
        self.assertEqual(summary.renumbered, 2)
        self.assertIn("0 corrected by heading title", summary.describe())

    def test_without_the_named_heading_the_number_is_marked_as_original(self):
        # Like 3D-RCAN and DRMIME 2D: no section to load a model in.
        headings = ["## **3.1. Setting main training parameters**", "## **3.2. Data augmentation**"]
        for number in ("3.3", "3.2"):  # missing from the notebook, or another heading
            with self.subTest(number=number):
                cells, _, _, summary = convert(training_notebook(headings, LOAD_MESSAGE.format(number)), ["2."])
                self.assertIn(
                    'load "+model_name+" in section {0} of the original ZeroCostDL4Mic notebook"'.format(number),
                    self.messages(cells),
                )
                self.assertEqual(summary.unknown_marked, 1)
                self.assertEqual(summary.corrected, [])

    def test_named_heading_in_a_removed_section_is_explained(self):
        cells, _, _, summary = convert(training_notebook(STARDIST_LIKE, LOAD_MESSAGE.format("3.3")), ["2.", "3.4."])
        self.assertIn(
            'load "+model_name+" in section 3.4 of the original Colab notebook, which DL4MicEverywhere does not need"',
            self.messages(cells),
        )
        self.assertEqual(summary.removed_explained, 1)
        self.assertEqual(summary.corrected[0][:2], ("3.3", "3.4 (removed)"))

    def test_a_heading_in_the_same_top_level_section_is_preferred(self):
        cells = training_notebook(STARDIST_LIKE, LOAD_MESSAGE.format("3.3"))
        cells.insert(1, md("## **1.0. Download a pre-trained model to try**"))
        cells, _, _, _ = convert(cells, ["2."])
        self.assertIn('load "+model_name+" in section 2.4"', self.messages(cells))

    def test_other_wordings_comments_and_shell_lines_keep_the_exact_mapping(self):
        source = (
            '# and load "+model_name+" in section 3.3\n'
            '!echo load "+model_name+" in section 3.3\n'
            'print("Now load the model in section 3.3")\n'
            'print("check the parameters in Section 3.1 and 3.2")\n'
        )
        cells, _, _, summary = convert(training_notebook(STARDIST_LIKE, source), ["2."])
        self.assertEqual(self.messages(cells), (
            '# and load "+model_name+" in section 2.3\n'
            '!echo load "+model_name+" in section 3.3\n'
            'print("Now load the model in section 2.3")\n'
            'print("check the parameters in Section 2.1 and 2.2")\n'
        ))
        self.assertEqual(summary.corrected, [])

    def test_without_titles_every_reference_keeps_the_exact_mapping(self):
        mapping = {"3.": "2.", "3.1.": "2.1.", "3.3.": "2.3.", "3.4.": "2.4."}
        rewriter = refs.SectionReferenceRewriter(mapping, {"2."}, ["2.", "3.", "3.1.", "3.3.", "3.4."])
        self.assertEqual(rewriter.rewrite_code(LOAD_MESSAGE.format("3.3")), LOAD_MESSAGE.format("2.3"))


class RenumberingTests(unittest.TestCase):
    def test_section_10_is_renumbered_after_removing_section_3(self):
        cells = [md("# **{0}. Section {0}**".format(number)) for number in range(1, 12)]
        remaining, mapping, removed, _ = convert(cells, ["3."])
        headings = [cell.source for cell in remaining]
        self.assertIn("# **9. Section 10**", headings)
        self.assertIn("# **10. Section 11**", headings)
        self.assertEqual(mapping["10."], "9.")

    def test_headings_that_repeat_a_number_are_renumbered_together(self):
        # Deep-STORM 2D has "3.1. - a) Load training data" and "3.1. - b) Simulate training data".
        cells = [
            md("# **1. Install**"), md("# **2. Colab session**"), md("# **3. Generate patches**"),
            md("## **3.1. - a) Load training data**"), md("## **3.1. - b) Simulate training data**"),
            md("# **4. Train**\nUse the patches from section 3.1."),
        ]
        remaining, mapping, _, _ = convert(cells, ["2."])
        headings = [cell.source.split("\n")[0] for cell in remaining]
        self.assertEqual(headings[2:4], ["## **2.1. - a) Load training data**", "## **2.1. - b) Simulate training data**"])
        self.assertEqual(mapping["3.1."], "2.1.")
        self.assertIn("Use the patches from section 2.1.", remaining[-1].source)


class NumberedTitleTests(unittest.TestCase):
    """The title "# **3D-RCAN**" is not section 3.

    It was read as section "3" and "renumbered" when section 2 was removed, at
    a cell index before the start of the notebook, so counted from its end.
    That rewrote "3D-RCAN/apply.py" as "2D-RCAN/apply.py" in quality control.
    """

    def test_a_title_starting_with_a_digit_is_not_a_section(self):
        for title in ("# **3D-RCAN**", "# 2D U-Net", "## **3D_stack**"):
            self.assertEqual(markdown_to_cell(title, {}, 0)[1], {}, title)
        for title, number in (("# **3. Train**", "3."), ("## **3.1. Data**", "3.1."), ("# 3 Train", "3"), ("## **3.1** Data", "3.1")):
            self.assertEqual(markdown_to_cell(title, {}, 7)[1], {number: 7}, title)

    def test_code_is_unchanged_whatever_section_is_removed(self):
        command = "!python 3D-RCAN/apply.py -o 3\nprint(3, '3D-RCAN')\n"
        for sections in (["1.1."], ["2."], ["1.1.", "2."]):
            cells = [md("# **3D-RCAN**"), md("# **1. Install**"), md("## **1.1. Packages**"), code("a = 3\n"),
                     md("## **1.2. Imports**"), md("# **2. Colab**"), code("b = 3\n"), code("c = 3\n"),
                     md("# **3. Train**"), code(command), md("# **4. Quality control**"), code(command)]
            remaining, _, _, _ = convert(cells, sections)
            self.assertEqual([c.source for c in remaining if "RCAN/" in c.source], [command, command], sections)
            self.assertEqual(remaining[0].source, "# **3D-RCAN**")

    def test_a_heading_before_the_removed_section_is_never_renumbered(self):
        cells = [md("# **5. Overview**"), md("# **1. Install**"), md("# **2. Colab**"), code("x = 5.\n"), code("y = 5.\n"),
                 md("# **3. Train**"), code("z = 5.\n"), code("v = 5.\n"), code("w = 5.\n")]
        remaining, _, _, _ = convert(cells, ["2."])
        self.assertEqual([c.source for c in remaining],
                         ["# **5. Overview**", "# **1. Install**", "# **2. Train**", "z = 5.\n", "v = 5.\n", "w = 5.\n"])


def heading_titles(cells):
    titles = {}
    pattern = re.compile(r"^#+\s*\**\s*(\d+(?:\.\d+)*\.?)(?![\w])\s*\**\s*(.*)$")
    for cell in cells:
        if cell.cell_type != "markdown":
            continue
        for line in cell.source.split("\n"):
            match = pattern.match(line.strip())
            if match:
                title = re.sub(r"<[^>]+>|[*_`#]", "", match.group(2))
                titles.setdefault(refs.normalize(match.group(1)), re.sub(r"\s+", " ", title).strip().lower())
    return titles


def find_references(text):
    found = [(m.start(), m) for m in refs.SECTION_REFERENCE.finditer(text)]
    found += [(m.start(), m) for m in refs.SEE_REFERENCE.finditer(text)]
    return [m for _, m in sorted(found, key=lambda item: item[0])]


def reference_numbers(match):
    text = match.group("expr") if "expr" in match.groupdict() and match.group("expr") else match.group("num")
    return [refs.normalize(number) for number in refs.NUMBER_IN_EXPR.findall(text)]


# The messages that name their target, with the title of the heading they mean.
# Written out here rather than taken from section_references.MESSAGE_TARGETS,
# so the converter is checked against what the messages say.
INTENDED_TARGETS = (
    # StarDist 3D splits the first one over lines: load " / + model_name / + " in section 3.3
    (re.compile(r'load\s*"\s*\+\s*model_name\s*\+\s*" in section (\d+(?:\.\d+)*)'),
     re.compile(r"pre-?trained model|initial weights|previously saved model")),
    (re.compile(r"check the parameters in Section (\d+(?:\.\d+)*)"), re.compile(r"main training parameters")),
)
ORIGINAL_NUMBERING = " of the original ZeroCostDL4Mic notebook"


def intended_target_offsets(source):
    """Offsets of the numbers in the messages of INTENDED_TARGETS."""
    return {match.start(1) for message, _ in INTENDED_TARGETS for match in message.finditer(source)}


def notebook_configs():
    for config in sorted(REPO_ROOT.glob("notebooks/*/*/configuration.yaml")):
        text = config.read_text(encoding="utf-8")
        url = re.search(r"notebook_url:\s*(\S+)", text)
        sections = re.search(r"sections_to_remove:\s*(.*)", text)
        if not url:
            continue
        notebook = config.parent / url.group(1).rsplit("/", 1)[-1]
        if notebook.is_file():
            yield config.parent.name, notebook, (sections.group(1).strip().strip("'\"").split() if sections else [])


@unittest.skipIf(nbformat is None, "nbformat is not installed")
class RealNotebookTests(unittest.TestCase):
    def convert_notebook(self, notebook, sections):
        colab_nb = nbformat.read(str(notebook), as_version=4)
        originals = {id(cell): cell.source for cell in colab_nb.cells}
        source_titles = heading_titles(colab_nb.cells)
        all_original = list(dict.fromkeys(refs.normalize(n) for c in colab_nb.cells if c.cell_type == "markdown" for n in refs.heading_numbers(c.source)))
        cells, summary = remove_sections_and_update_references(colab_nb, sections)
        return cells, originals, source_titles, all_original, summary

    def config(self, name):
        return next(item for item in notebook_configs() if item[0] == name)

    def code_text(self, cells):
        return "\n".join(cell.source for cell in cells if cell.cell_type == "code")

    def test_stardist_messages_point_to_the_surviving_sections(self):
        _, notebook, sections = self.config("StarDist_2D_DL4Mic")
        cells, _, _, _, summary = self.convert_notebook(notebook, sections)
        code_text = self.code_text(cells)
        # The original says 3.3 (Data augmentation) but means 3.4 (pre-trained
        # weights), now 2.4.
        self.assertIn('load "+model_name+" in section 2.4"', code_text)
        # The errors that stop a training whose preparation failed.
        self.assertIn("The pretrained model chosen in section 2.4 could not be used (see the error in section 2.4)", code_text)
        self.assertIn("n_rays and grid_parameter (section 2.2)", code_text)
        self.assertIn("was not prepared by section 3.1, its preparation failed, or a cell of section 2 was run after it", code_text)
        self.assertIn("# Here we create a model according to section 4.3.", code_text)
        self.assertNotIn("in section 3.3", code_text)
        self.assertEqual([item[:2] for item in summary.corrected], [("3.3", "2.4")])
        markdown = "\n".join(cell.source for cell in cells if cell.cell_type == "markdown")
        self.assertIn("## **2.2. Setting main training parameters**", markdown)
        self.assertIn("## **2.4. Using weights from a pre-trained model as initial weights**", markdown)
        self.assertIn("**sections 1 - 3**", markdown)
        self.assertIn("use **section 4** to assess", markdown)
        self.assertIn("connected in section 1.2 of the original Colab notebook, which DL4MicEverywhere does not need", markdown)

    def test_deconoising_resume_message_points_to_the_pretrained_weights_section(self):
        _, notebook, sections = self.config("DecoNoising_2D_DL4Mic")
        cells, _, source_titles, _, summary = self.convert_notebook(notebook, sections)
        converted_titles = heading_titles(cells)
        match = INTENDED_TARGETS[0][0].search(self.code_text(cells))
        self.assertIsNotNone(match)
        self.assertRegex(converted_titles[refs.normalize(match.group(1))], r"pre-trained model as initial weights")
        self.assertEqual(match.group(1), "2.4")
        self.assertRegex(source_titles["3.4."], r"pre-trained model as initial weights")
        self.assertEqual([item[:2] for item in summary.corrected], [("3.3", "2.4")])

    def test_fnet_2d_resume_message_points_to_training_from_a_saved_model(self):
        # fnet 2D has no section 3.3 and no pre-trained weights section; it
        # continues training in 4.2, which is 3.2 after removing section 2.
        _, notebook, sections = self.config("fnet_2D_DL4Mic")
        cells, _, source_titles, _, summary = self.convert_notebook(notebook, sections)
        self.assertEqual(source_titles["4.2."], "training from a previously saved model")
        self.assertIn('load "+model_name+" in section 3.2"', self.code_text(cells))
        self.assertEqual(heading_titles(cells)["3.2."], "training from a previously saved model")
        self.assertEqual(summary.corrected, [("3.3", "3.2", "Training from a previously saved model")])

    def test_noise2void_resume_message_points_to_the_surviving_section(self):
        _, notebook, sections = self.config("Noise2Void_2D_DL4Mic")
        cells, _, _, _, _ = self.convert_notebook(notebook, sections)
        code_text = self.code_text(cells)
        self.assertIn('" in section 2.3"', code_text)
        self.assertNotIn("in section 3.3", code_text)

    def test_code_outside_strings_and_comments_is_identical(self):
        kinds = {tokenize.STRING, tokenize.COMMENT}
        if hasattr(tokenize, "FSTRING_MIDDLE"):
            kinds.add(tokenize.FSTRING_MIDDLE)
        shell_lines = lambda text: re.findall(r"(?m)^\s*[!%].*$", text)  # noqa: E731
        for name, notebook, sections in notebook_configs():
            cells, originals, _, _, _ = self.convert_notebook(notebook, sections)
            for cell in cells:
                if cell.cell_type != "code" or cell.source == originals[id(cell)]:
                    continue
                # Commands such as "!python 3D-RCAN/apply.py" are never changed.
                self.assertEqual(shell_lines(originals[id(cell)]), shell_lines(cell.source), name)
                spans_before = refs.string_and_comment_spans(originals[id(cell)])
                self.assertIsNotNone(spans_before)
                masked_before = refs.string_and_comment_spans(cell.source)
                self.assertIsNotNone(masked_before)
                strip = lambda text: re.sub(r"(?m)^\s*[!%].*$", "", text)  # noqa: E731
                before = [(t.type, t.string) for t in tokenize.generate_tokens(io.StringIO(strip(originals[id(cell)])).readline) if t.type not in kinds]
                after = [(t.type, t.string) for t in tokenize.generate_tokens(io.StringIO(strip(cell.source)).readline) if t.type not in kinds]
                self.assertEqual(before, after, name)

    def test_full_conversion_keeps_the_corrected_messages(self):
        _, notebook, sections = self.config("StarDist_2D_DL4Mic")
        with tempfile.TemporaryDirectory() as tempdir:
            output = Path(tempdir) / "converted.ipynb"
            transform_nb(str(notebook), str(output), remove_sections=sections)
            converted = nbformat.read(str(output), as_version=4)
        code_text = self.code_text(converted.cells)
        self.assertIn('load "+model_name+" in section 2.4"', code_text)
        self.assertIn("n_rays and grid_parameter (section 2.2)", code_text)

    def test_3d_rcan_quality_control_runs_the_script_it_downloads(self):
        _, notebook, sections = self.config("3D-RCAN_DL4Mic")
        with tempfile.TemporaryDirectory() as tempdir:
            output = Path(tempdir) / "converted.ipynb"
            transform_nb(str(notebook), str(output), remove_sections=sections)
            code_text = self.code_text(nbformat.read(str(output), as_version=4).cells)
        self.assertEqual(set(re.findall(r"\dD-RCAN/\w+\.py", code_text)), {"3D-RCAN/train.py", "3D-RCAN/apply.py"})

    def test_messages_that_name_their_target_point_to_a_heading_with_that_title(self):
        checked = {"heading": 0, "original numbering": 0}
        for name, notebook, sections in notebook_configs():
            with self.subTest(notebook=name):
                colab_nb = nbformat.read(str(notebook), as_version=4)
                before = self.code_text(colab_nb.cells)
                cells, _, source_titles, _, _ = self.convert_notebook(notebook, sections)
                after = self.code_text(cells)
                converted_titles = heading_titles(cells)
                for message, title in INTENDED_TARGETS:
                    self.assertEqual(len(message.findall(before)), len(message.findall(after)), (name, message.pattern))
                    has_target = any(title.search(text) for text in source_titles.values())
                    for match in message.finditer(after):
                        if after.startswith(ORIGINAL_NUMBERING, match.end()):
                            # No heading with the intended title: the number is
                            # left as it was and marked as original numbering.
                            self.assertFalse(has_target, (name, match.group(0)))
                            checked["original numbering"] += 1
                            continue
                        self.assertRegex(converted_titles.get(refs.normalize(match.group(1)), ""), title, (name, match.group(0)))
                        checked["heading"] += 1
        # 3D-RCAN and DRMIME 2D have no section to load a model in; 12 resume
        # messages and 2 parameter messages point to their heading.
        self.assertEqual(checked["original numbering"], 2)
        self.assertGreaterEqual(checked["heading"], 14)

    def test_every_reference_in_every_notebook_points_to_the_same_heading(self):
        checked = 0
        for name, notebook, sections in notebook_configs():
            with self.subTest(notebook=name):
                cells, originals, source_titles, all_original, _ = self.convert_notebook(notebook, sections)
                converted_titles = heading_titles(cells)
                in_log = False
                for cell in cells:
                    if cell.cell_type == "markdown" and refs.VERSION_LOG_NOTE in cell.source:
                        in_log = True
                    if in_log:
                        continue
                    before = find_references(originals[id(cell)])
                    after = find_references(cell.source)
                    self.assertEqual(len(before), len(after), (name, cell.source[:200]))
                    # Messages that name their target may point elsewhere on
                    # purpose; the test above checks them.
                    targeted = intended_target_offsets(cell.source) if cell.cell_type == "code" else set()
                    for old, new in zip(before, after):
                        if "expr" in new.groupdict() and new.start("expr") in targeted:
                            continue
                        old_numbers = reference_numbers(old)
                        new_numbers = reference_numbers(new)
                        tail = cell.source[new.end():new.end() + 70]
                        surviving_titles = set(converted_titles.values())
                        if tail.startswith(" of the original Colab notebook") or "of the original Colab" in new.group(0):
                            # Explained: every number points to a removed section.
                            for number in old_numbers:
                                self.assertNotIn(source_titles.get(number), surviving_titles, (name, old.group(0)))
                            continue
                        if tail.startswith(" of the original ZeroCostDL4Mic notebook") or "of the original ZeroCostDL4Mic" in new.group(0):
                            # Marked: at least one number does not exist in the original notebook.
                            self.assertTrue(any(n not in source_titles for n in old_numbers), (name, old.group(0)))
                            continue
                        allowed = set()
                        for number in old_numbers:
                            allowed.add(source_titles.get(number))
                        if len(old_numbers) >= 2:
                            low, high = refs.as_tuple(old_numbers[0]), refs.as_tuple(old_numbers[-1])
                            for original in all_original:
                                if len(refs.as_tuple(original)) == len(low) and low <= refs.as_tuple(original) <= high:
                                    allowed.add(source_titles.get(original))
                        for number in new_numbers:
                            self.assertIn(converted_titles.get(number), allowed, (name, old.group(0), new.group(0)))
                            checked += 1
        self.assertGreater(checked, 100)


if __name__ == "__main__":
    unittest.main()
