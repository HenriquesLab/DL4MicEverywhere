# The same heading rules as for the section references.
from section_references import HEADING_REGEX, SECTION_REGEX

def markdown_to_cell(text, section_localizer, cell_idx):
    """
    Converts markdown text into a cell representation and updates the section localizer.

    Args:
        text (str): The markdown text to be converted.
        section_localizer (dict): A dictionary mapping section names to cell indices.
        cell_idx (int): The index of the current cell.

    Returns:
        tuple: A tuple containing the converted text and the updated section localizer.
    """
    lines = text.split('\n')
    new_text = ''
    for line in lines:
        heading_match = HEADING_REGEX.match(line)
        if heading_match:
            section_match = SECTION_REGEX.match(line)
            if section_match:
                section_localizer[section_match.group(1)] = cell_idx
        new_text += line + '\n'
    return new_text, section_localizer