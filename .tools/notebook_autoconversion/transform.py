import nbformat
from code_utils_one_cell import code_to_cell
from markdown_utils import markdown_to_cell
from sections import remove_section_list
from section_references import build_section_map, record_source_sections, rewrite_section_references, source_heading_titles

def remove_sections_and_update_references(colab_nb, remove_sections):
    """
    Removes the given sections from a notebook, renumbers the remaining headings
    and rewrites explicit section references ("section 3.3", "(see 5.)") in
    prose, runtime messages and comments to the new numbers.

    Args:
        colab_nb (NotebookNode): The original notebook (its cells are modified).
        remove_sections (list): List of section names to be removed.

    Returns:
        tuple: The remaining cells and a summary of the rewritten references.
    """

    # Initialize variables
    section_localizer = {}
    cell_idx = 0
    time_imported = False
    ipywidget_imported = False

    # Go through each cell in the original notebook to get the sections localizers 
    for i, cell in enumerate(colab_nb.cells):
        new_cells = []

        # If the cell is a code cell
        if cell.cell_type == "code":
            code = cell.source
            # Convert code to cells and track if ipywidgets is imported
            new_cells, time_imported, ipywidget_imported = code_to_cell(code, time_imported=time_imported, ipywidget_imported=ipywidget_imported, function_name=f'function_{i}')

        # If the cell is a markdown cell
        elif cell.cell_type == "markdown":
            text = cell.source
            # Convert markdown to a cell
            new_text, section_localizer = markdown_to_cell(text, section_localizer, cell_idx)
            new_cells = [nbformat.v4.new_markdown_cell(new_text)]

        # If new cells are created, add them to the new notebook
        if new_cells:
            cell_idx += len(new_cells)

    # Remember the original number of every heading, so references in prose and
    # runtime messages can follow the renumbering below. The titles let known
    # messages ("load <model_name> in section N") point to the heading they
    # name, even where the original notebook gives the wrong number.
    original_sections = record_source_sections(colab_nb.cells)
    original_titles = source_heading_titles(colab_nb.cells)

    # Remove specified sections from the markdown cells in the new notebook
    cells, section_localizer = remove_section_list(cells=colab_nb.cells,
                                                   section_localizer=section_localizer,
                                                   section_list=remove_sections)

    # Rewrite "section N" / "(see N)" references to the new numbers. Removed
    # sections are explained, and only strings and comments change in code.
    section_map, removed_sections = build_section_map(cells, original_sections)
    reference_summary = rewrite_section_references(cells, section_map, removed_sections, original_sections,
                                                   original_titles)
    return cells, reference_summary

def transform_nb(path_original_nb, path_new_nb, remove_sections=[]):
    """
    Transforms a Jupyter notebook by converting code cells and markdown cells
    according to specific rules and removes specified sections.

    Args:
        path_original_nb (str): Path to the original Jupyter notebook file.
        path_new_nb (str): Path to the new transformed Jupyter notebook file.
        remove_sections (list): List of section names to be removed.

    Returns:
        None
    """

    # Read the original notebook
    colab_nb = nbformat.read(path_original_nb, as_version=4)

    # Create a new notebook to remove the sections
    removed_sections_ntb = nbformat.v4.new_notebook()
    removed_sections_ntb.cells, reference_summary = remove_sections_and_update_references(colab_nb, remove_sections)
    print(reference_summary.describe())

    new_nb = nbformat.v4.new_notebook()

    section_localizer = {}
    cell_idx = 0
    time_imported = False
    ipywidget_imported = False

    # Iterate over each cell in the original notebook
    for i, cell in enumerate(removed_sections_ntb.cells):
        new_cells = []

        # If the cell is a code cell
        if cell.cell_type == "code":
            code = cell.source
            # Convert code to cells and track if ipywidgets is imported
            new_cells, time_imported, ipywidget_imported = code_to_cell(code, time_imported=time_imported, ipywidget_imported=ipywidget_imported, function_name=f'function_{i}')

        # If the cell is a markdown cell
        elif cell.cell_type == "markdown":
            text = cell.source
            # Convert markdown to a cell
            new_text, section_localizer = markdown_to_cell(text, section_localizer, cell_idx)
            new_cells = [nbformat.v4.new_markdown_cell(new_text)]

        # If new cells are created, add them to the new notebook
        if new_cells:
            new_nb.cells.extend(new_cells)
            cell_idx += len(new_cells)

    # Save the new notebook to a file
    nbformat.write(new_nb, path_new_nb)

def main():
    import os
    import argparse
 
    parser = argparse.ArgumentParser(description="Convert colab notebook to docker notebook",
                                     formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    parser.add_argument("-p", "--path", help="Path of the notebook")
    parser.add_argument("-n", "--name", help="Name of the notebook")
    # Can read a list of arguments or nothing, resulting in an empty list
    parser.add_argument("-s", "--sections", help="List with the sections to remove", nargs='*') 
    args = vars(parser.parse_args())

    sections_to_remove = args['sections'] if args['sections'] else []
    processed_sections_to_remove = []
    for section in sections_to_remove:
        if " " in section:
            new_sections = section.split(" ")
            processed_sections_to_remove.extend([e for e in new_sections if e])
        else:            
            processed_sections_to_remove.append(section)

    path_original_nb = os.path.join(args["path"], args["name"])
    path_new_nb = os.path.join(args["path"], "colabless_" + args["name"])
    transform_nb(path_original_nb, path_new_nb, remove_sections = processed_sections_to_remove)

if __name__ == "__main__":
    main()