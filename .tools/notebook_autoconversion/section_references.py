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

A few runtime messages say which section they mean ("load <model_name> in
section N" means the pre-trained weights section), and some original
notebooks give the wrong number for it. For those messages only, the target
is found by heading title instead (see MESSAGE_TARGETS).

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


class MessageTarget(object):
    """A runtime message whose wording names the section it means.

    `message` finds the message in a code cell; its `num` group is the number
    after "section". `title` matches the heading the message means.
    """

    def __init__(self, message, title):
        self.message = re.compile(message, re.IGNORECASE)
        self.title = re.compile(title, re.IGNORECASE)


# Some original notebooks number these messages wrongly: StarDist 2D asks to
# load a model "in section 3.3" (Data augmentation) for 3.4 (Using weights from
# a pre-trained model as initial weights), and to check the parameters "in
# Section 3.1" (Download a test dataset) for 3.2 (Setting main training
# parameters). fnet 2D has no pre-trained weights section; its message means
# 4.2 (Training from a previously saved model). Every other reference keeps
# the exact number mapping.
MESSAGE_TARGETS = (
    MessageTarget(
        r'\bload\s*["\']\s*\+\s*model_name\s*\+\s*["\']\s*in\s+section\s+(?P<num>' + NUM + r')(?![\w])',
        r'pre-?trained model|initial weights|previously saved model',
    ),
    MessageTarget(
        r'\bcheck\s+the\s+parameters\s+in\s+section\s+(?P<num>' + NUM + r')(?![\w])',
        r'main training parameters',
    ),
)

# A known message whose notebook has no heading with the title it means.
NO_TARGET = object()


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


def heading_title(line, match):
    """Plain title after the number of a heading line ("Data augmentation")."""
    title = re.sub(r'<[^>]+>|[*_`#]', '', line[match.end(1):])
    return re.sub(r'\s+', ' ', title).strip(' .-:')


def source_heading_titles(cells):
    """(original number, title) of every numbered heading, in document order.

    Call it before sections are removed, like record_source_sections.
    """
    titles = []
    for cell in cells:
        if cell.cell_type != 'markdown':
            continue
        lines = cell.source.split('\n')
        for line_index, match in heading_number_lines(cell.source):
            titles.append((normalize(match.group(1)), heading_title(lines[line_index], match)))
    return titles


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
        # (number in the original message, new number, title of the heading it means)
        self.corrected = []

    def describe(self):
        text = (
            'Section references: {0} renumbered, {1} already correct, {2} to removed sections explained, '
            '{3} removed sections dropped from lists or ranges, {4} marked as original numbering, '
            '{5} code cells skipped, {6} corrected by heading title'.format(
                self.renumbered, self.unchanged, self.removed_explained,
                self.removed_dropped, self.unknown_marked, self.code_cells_skipped,
                len(self.corrected),
            )
        )
        if self.corrected:
            text += ' ({0})'.format('; '.join(
                'section {0} -> {1} "{2}"'.format(original, new, title)
                for original, new, title in self.corrected
            ))
        return text


class SectionReferenceRewriter(object):
    def __init__(self, mapping, removed, originals, titles=None):
        self.mapping = dict(mapping)
        self.removed = set(removed)
        self.originals = list(dict.fromkeys(originals))
        self.known = set(self.originals)
        # (original number, title) of the original headings, for MESSAGE_TARGETS.
        # Without them every reference keeps the exact number mapping.
        self.titles = list(titles or [])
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

    # -- messages that name their target (MESSAGE_TARGETS) --------------------

    def _title_of(self, number):
        return next((title for original, title in self.titles if original == number), '')

    def _resolve_target(self, number, title):
        """The original section a known message means, if not the one it names.

        None: the number already points to a heading with the intended title.
        NO_TARGET: the notebook has no such heading. Otherwise the original
        number of that heading; if several match, one in the same top-level
        section as the given number is preferred, then the first one.
        """
        key = normalize(number)
        candidates = list(dict.fromkeys(original for original, text in self.titles if title.search(text)))
        if key in candidates:
            return None
        if not candidates:
            return NO_TARGET
        same_part = [original for original in candidates if as_tuple(original)[0] == as_tuple(key)[0]]
        return (same_part or candidates)[0]

    def _message_targets(self, source, spans):
        """{offset of the number: (number, target)} for known messages in a code cell.

        A message counts only if both its start and its number are inside
        string literals, so comments and shell lines keep the exact mapping.
        """
        if not self.titles:
            return {}
        strings = [(start, end) for start, end, kind in spans if kind == 'string']

        def in_string(offset):
            return any(start <= offset < end for start, end in strings)

        targets = {}
        for message_target in MESSAGE_TARGETS:
            for match in message_target.message.finditer(source):
                if not (in_string(match.start()) and in_string(match.start('num'))):
                    continue
                target = self._resolve_target(match.group('num'), message_target.title)
                if target is not None:
                    targets[match.start('num')] = (match.group('num'), target)
        return targets

    def _rewrite_message_target(self, keyword, gap, number, target):
        if target is NO_TARGET:
            self.summary.unknown_marked += 1
            return annotate(keyword + gap + number, 'of the original ZeroCostDL4Mic notebook')
        title = self._title_of(target)
        corrected = render(target, number.endswith('.'))
        new = self.mapping.get(target)
        if new is None:
            self.summary.removed_explained += 1
            self.summary.corrected.append((number.rstrip('.'), '{0} (removed)'.format(target.rstrip('.')), title))
            return annotate(keyword + gap + corrected, 'of the original Colab notebook, which DL4MicEverywhere does not need')
        self.summary.corrected.append((number.rstrip('.'), new.rstrip('.'), title))
        return keyword + gap + render(new, number.endswith('.'))

    # -- "section(s) <expr>" --------------------------------------------------

    def _rewrite_section_reference(self, match, targets=None):
        keyword, gap, expr = match.group('kw'), match.group('gap'), match.group('expr')
        target = (targets or {}).get(match.start('expr'))
        if target is not None and target[0] == expr:
            return self._rewrite_message_target(keyword, gap, expr, target[1])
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

    def rewrite_text(self, text, targets=None):
        """Rewrite the references in a piece of text.

        `targets` maps the offset of a known message's number in `text` to
        (number, target), as found by _message_targets.
        """
        text = SECTION_REFERENCE.sub(lambda match: self._rewrite_section_reference(match, targets), text)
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
        spans = string_and_comment_token_spans(source)
        if spans is None:
            self.summary.code_cells_skipped += 1
            return source
        targets = self._message_targets(source, spans)
        pieces = []
        last = 0
        for start, end, _ in sorted(spans):
            local = dict((offset - start, target) for offset, target in targets.items() if start <= offset < end)
            pieces.append(source[last:start])
            pieces.append(self.rewrite_text(source[start:end], local))
            last = end
        pieces.append(source[last:])
        return ''.join(pieces)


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
    spans = string_and_comment_token_spans(source)
    return None if spans is None else [(start, end) for start, end, _ in spans]


def string_and_comment_token_spans(source):
    """Like string_and_comment_spans, as (start, end, 'string' or 'comment')."""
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
                kind = 'comment' if token.type == tokenize.COMMENT else 'string'
                spans.append((absolute(token.start), absolute(token.end), kind))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return None
    return spans


def rewrite_section_references(cells, mapping, removed, originals, titles=None):
    """Rewrite references in place (on the cells' sources) and return a summary.

    `titles` comes from source_heading_titles. With it, the messages in
    MESSAGE_TARGETS point to the heading their wording names.
    """
    rewriter = SectionReferenceRewriter(mapping, removed, originals, titles)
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
