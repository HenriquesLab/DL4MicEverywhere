"""Keep section references in sync with the renumbered headings.

Removing Colab-only sections renumbers the remaining headings (see
sections.py), but prose and runtime messages such as "load the model in
section 3.3" keep the original numbers. This module

1. records the original number of every heading before sections are removed,
2. reads the new numbers back from the same cells afterwards, giving an exact
   original -> new map and the set of removed sections, and
3. rewrites explicit references: "section(s) N" (including lists and ranges)
   and "(see N)". In code cells only string literals and comments are
   changed, so numeric constants and unrelated strings are never touched.

References to removed sections are explained, and numbers that do not exist
in the original notebook are marked as original numbering. The version log
keeps its historical numbers and gets a note instead.

The converter image runs Python 3.9, so this file must stay compatible with it.
"""

import io
import re
import tokenize

# Heading rules as in markdown_utils.markdown_to_cell, except that a number
# directly followed by a letter ("# 3D-RCAN") is a title, not section 3.
HEADING_REGEX = re.compile(r'^(#+)(.*)$')
SECTION_REGEX = re.compile(r'^#+\s*\**(\d[\d.]*)(?![\w])')

METADATA_KEY = 'dl4me_source_sections'
VERSION_LOG_REGEX = re.compile(r'(?i)version\s*log|change\s*log')
VERSION_LOG_NOTE = '_Section numbers in this log refer to the original ZeroCostDL4Mic notebook._'

NUM = r'\d+(?:\.\d+)*\.?'
SEP = r'\s*(?:,\s*(?:and|or)\s+|,|\band\b|\bor\b|-|\u2013|\u2014|\bto\b)\s*'
SECTION_REFERENCE = re.compile(
    r'\b(?P<kw>sections?)(?P<gap>\s+(?:\*\*)?)'
    r'(?P<expr>' + NUM + r'(?:' + SEP + NUM + r')*)(?![\w])',
    re.IGNORECASE,
)
SEE_REFERENCE = re.compile(r'\((?P<see>see)\s+(?P<num>' + NUM + r')\s*\)', re.IGNORECASE)
NUMBER_IN_EXPR = re.compile(NUM)
RANGE_SEPARATORS = ('-', '\u2013', '\u2014', 'to')


def normalize(number):
    """'3.3' and '3.3.' both become '3.3.'."""
    return number.rstrip('.') + '.'


def as_tuple(number):
    return tuple(int(part) for part in number.rstrip('.').split('.'))


def render(number, keep_trailing_dot):
    bare = number.rstrip('.')
    return bare + '.' if keep_trailing_dot else bare


def heading_number_lines(source):
    """(line index, match) for each numbered heading line in a Markdown source."""
    found = []
    for index, line in enumerate(source.split('\n')):
        if HEADING_REGEX.match(line):
            match = SECTION_REGEX.match(line)
            if match:
                found.append((index, match))
    return found


def heading_numbers(source):
    """Section numbers of the numbered heading lines in a Markdown source."""
    return [match.group(1) for _, match in heading_number_lines(source)]


def record_source_sections(cells):
    """Tag each Markdown cell with its original heading numbers.

    Returns the original section numbers (normalized) in document order.
    """
    originals = []
    for cell in cells:
        if cell.cell_type != 'markdown':
            continue
        numbers = heading_numbers(cell.source)
        if numbers:
            cell.metadata[METADATA_KEY] = numbers
            originals.extend(normalize(number) for number in numbers)
    return originals


def build_section_map(cells, originals):
    """Pair recorded original numbers with the current (renumbered) headings.

    Returns ({original: new}, {removed originals}). The recorded metadata is
    removed from the cells.
    """
    headings = []
    for cell in cells:
        recorded = cell.metadata.pop(METADATA_KEY, None) if cell.cell_type == 'markdown' else None
        if not recorded:
            continue
        for original, (line_index, match) in zip(recorded, heading_number_lines(cell.source)):
            headings.append((cell, line_index, match, normalize(original)))

    mapping = {}
    for _, _, match, original in headings:
        new = normalize(match.group(1))
        # sections.py renumbers only one heading per number, so when a notebook
        # repeats a number ("3.1. - a)" and "3.1. - b)") the renumbered one wins.
        if original not in mapping or (mapping[original] == original and new != original):
            mapping[original] = new

    # Give repeated headings the same new number as their twin.
    fixed = 0
    for cell, line_index, match, original in headings:
        if normalize(match.group(1)) != mapping[original]:
            lines = cell.source.split('\n')
            line = lines[line_index]
            new_number = render(mapping[original], match.group(1).endswith('.'))
            lines[line_index] = line[:match.start(1)] + new_number + line[match.end(1):]
            cell.source = '\n'.join(lines)
            fixed += 1
    if fixed:
        print('Section headings: renumbered {0} heading(s) that repeat another heading\'s number'.format(fixed))

    removed = set(originals) - set(mapping)
    return mapping, removed


class ReferenceSummary(object):
    def __init__(self):
        self.renumbered = 0
        self.unchanged = 0
        self.removed_explained = 0
        self.removed_dropped = 0
        self.unknown_marked = 0
        self.code_cells_skipped = 0

    def describe(self):
        return (
            'Section references: {0} renumbered, {1} already correct, {2} to removed sections explained, '
            '{3} removed sections dropped from lists or ranges, {4} marked as original numbering, '
            '{5} code cells skipped'.format(
                self.renumbered, self.unchanged, self.removed_explained,
                self.removed_dropped, self.unknown_marked, self.code_cells_skipped,
            )
        )


class SectionReferenceRewriter(object):
    def __init__(self, mapping, removed, originals):
        self.mapping = dict(mapping)
        self.removed = set(removed)
        self.originals = list(dict.fromkeys(originals))
        self.known = set(self.originals)
        self.summary = ReferenceSummary()

    # -- single numbers -----------------------------------------------------

    def _count(self, original, new):
        if normalize(original) == new:
            self.summary.unchanged += 1
        else:
            self.summary.renumbered += 1

    def _range_survivors(self, first, last):
        if len(as_tuple(first)) != len(as_tuple(last)):
            return None
        depth = len(as_tuple(first))
        low, high = as_tuple(first), as_tuple(last)
        if low > high:
            return None
        return [
            number for number in self.originals
            if len(as_tuple(number)) == depth and low <= as_tuple(number) <= high and number in self.mapping
        ]

    # -- "section(s) <expr>" --------------------------------------------------

    def _rewrite_section_reference(self, match):
        keyword, gap, expr = match.group('kw'), match.group('gap'), match.group('expr')
        numbers = NUMBER_IN_EXPR.findall(expr)
        separators = NUMBER_IN_EXPR.split(expr)[1:-1]

        if any(normalize(number) not in self.known for number in numbers):
            self.summary.unknown_marked += 1
            return annotate(keyword + gap + expr, 'of the original ZeroCostDL4Mic notebook')

        # Group the numbers into single items and ranges.
        items = []
        index = 0
        while index < len(numbers):
            if index + 1 < len(numbers) and separators[index].strip() in RANGE_SEPARATORS:
                items.append(('range', numbers[index], numbers[index + 1], separators[index]))
                index += 2
            else:
                items.append(('single', numbers[index]))
                index += 1

        rendered = []
        has_range = False
        dropped = False
        for item in items:
            if item[0] == 'single':
                number = item[1]
                new = self.mapping.get(normalize(number))
                if new is None:
                    dropped = True
                    continue
                self._count(number, new)
                rendered.append(render(new, number.endswith('.')))
                continue
            _, first, last, separator = item
            survivors = self._range_survivors(normalize(first), normalize(last))
            if survivors is None:
                # Mixed depths or reversed ranges: map each end on its own.
                ends = []
                for number in (first, last):
                    new = self.mapping.get(normalize(number))
                    if new is None:
                        dropped = True
                    else:
                        self._count(number, new)
                        ends.append(render(new, number.endswith('.')))
                if len(ends) == 2:
                    has_range = True
                    rendered.append(separator.join(ends))
                elif ends:
                    rendered.append(ends[0])
                continue
            if not survivors:
                dropped = True
                continue
            if survivors[0] != normalize(first) or survivors[-1] != normalize(last):
                dropped = True
            start = self.mapping[survivors[0]]
            end = self.mapping[survivors[-1]]
            self._count(first, start)
            self._count(last, end)
            if start == end:
                rendered.append(render(start, first.endswith('.')))
            else:
                has_range = True
                rendered.append(render(start, first.endswith('.')) + separator + render(end, last.endswith('.')))

        if not rendered:
            self.summary.removed_explained += 1
            return annotate(keyword + gap + expr, 'of the original Colab notebook, which DL4MicEverywhere does not need')

        if not dropped:
            # Nothing removed: keep the original separators and wording.
            replacements = iter(rendered_numbers(items, self.mapping))
            new_expr = NUMBER_IN_EXPR.sub(lambda m: next(replacements), expr)
            return keyword + gap + new_expr

        self.summary.removed_dropped += 1
        if len(rendered) == 1:
            joined = rendered[0]
        else:
            joined = ', '.join(rendered[:-1]) + ' and ' + rendered[-1]
        plural = len(rendered) > 1 or has_range
        base = keyword[:-1] if keyword.lower().endswith('s') else keyword
        suffix = ('S' if base.isupper() else 's') if plural else ''
        return base + suffix + gap + joined

    # -- "(see N)" -----------------------------------------------------------

    def _rewrite_see_reference(self, match):
        see, number = match.group('see'), match.group('num')
        key = normalize(number)
        if key not in self.known:
            self.summary.unknown_marked += 1
            return '({0} section {1} of the original ZeroCostDL4Mic notebook)'.format(see, number.rstrip('.'))
        new = self.mapping.get(key)
        if new is None:
            self.summary.removed_explained += 1
            return '({0} section {1} of the original Colab notebook, which DL4MicEverywhere does not need)'.format(
                see, number.rstrip('.'))
        self._count(number, new)
        return '({0} {1})'.format(see, render(new, number.endswith('.')))

    def rewrite_text(self, text):
        text = SECTION_REFERENCE.sub(self._rewrite_section_reference, text)
        return SEE_REFERENCE.sub(self._rewrite_see_reference, text)

    # -- cells ----------------------------------------------------------------

    def rewrite_markdown(self, source):
        lines = source.split('\n')
        for index, line in enumerate(lines):
            if HEADING_REGEX.match(line):
                continue
            lines[index] = self.rewrite_text(line)
        return '\n'.join(lines)

    def rewrite_code(self, source):
        if not (SECTION_REFERENCE.search(source) or SEE_REFERENCE.search(source)):
            return source
        spans = string_and_comment_spans(source)
        if spans is None:
            self.summary.code_cells_skipped += 1
            return source
        for start, end in sorted(spans, reverse=True):
            source = source[:start] + self.rewrite_text(source[start:end]) + source[end:]
        return source


def annotate(reference, note):
    """Append a note to a reference, keeping a final period after the note."""
    if reference.endswith('.'):
        return reference[:-1] + ' ' + note + '.'
    return reference + ' ' + note


def rendered_numbers(items, mapping):
    """New numbers for every number in an expression without removals."""
    for item in items:
        numbers = [item[1]] if item[0] == 'single' else [item[1], item[2]]
        for number in numbers:
            yield render(mapping[normalize(number)], number.endswith('.'))


def string_and_comment_spans(source):
    """Character spans of string literals and comments in a code cell.

    IPython shell/magic lines (starting with ! or %) are masked so the cell can
    be tokenized, and are never rewritten. Returns None if the cell cannot be
    tokenized.
    """
    lines = source.splitlines(True)
    masked_lines = []
    magic_rows = set()
    for row, line in enumerate(lines, start=1):
        stripped = line.lstrip()
        if stripped.startswith(('!', '%')):
            indent = len(line) - len(stripped)
            newline = '\n' if line.endswith('\n') else ''
            content = len(line) - indent - len(newline)
            masked_lines.append(line[:indent] + '#' + ' ' * max(content - 1, 0) + newline)
            magic_rows.add(row)
        else:
            masked_lines.append(line)
    masked = ''.join(masked_lines)

    offsets = [0]
    for line in masked_lines:
        offsets.append(offsets[-1] + len(line))

    def absolute(position):
        row, column = position
        return offsets[row - 1] + column

    kinds = {tokenize.STRING, tokenize.COMMENT}
    fstring_middle = getattr(tokenize, 'FSTRING_MIDDLE', None)
    if fstring_middle is not None:
        kinds.add(fstring_middle)

    spans = []
    try:
        for token in tokenize.generate_tokens(io.StringIO(masked).readline):
            if token.type == tokenize.ERRORTOKEN and token.string.strip():
                return None
            if token.type in kinds and token.start[0] not in magic_rows:
                spans.append((absolute(token.start), absolute(token.end)))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return None
    return spans


def rewrite_section_references(cells, mapping, removed, originals):
    """Rewrite references in place (on the cells' sources) and return a summary."""
    rewriter = SectionReferenceRewriter(mapping, removed, originals)
    in_version_log = False
    log_depth = None
    for cell in cells:
        if cell.cell_type == 'markdown':
            lines = cell.source.split('\n')
            note_after = None
            for index, line in enumerate(lines):
                heading = HEADING_REGEX.match(line)
                if not heading:
                    continue
                number_match = SECTION_REGEX.match(line)
                depth = len(as_tuple(number_match.group(1))) if number_match and re.search(r'\d', number_match.group(1)) else None
                if VERSION_LOG_REGEX.search(heading.group(2)):
                    if not in_version_log:
                        note_after = index
                    in_version_log = True
                    log_depth = depth
                elif in_version_log and depth is not None and (log_depth is None or depth <= log_depth):
                    in_version_log = False
            if in_version_log:
                if note_after is not None:
                    lines.insert(note_after + 1, '\n' + VERSION_LOG_NOTE + '\n')
                    cell.source = '\n'.join(lines)
                continue
            cell.source = rewriter.rewrite_markdown(cell.source)
        elif cell.cell_type == 'code' and not in_version_log:
            cell.source = rewriter.rewrite_code(cell.source)
    return rewriter.summary
