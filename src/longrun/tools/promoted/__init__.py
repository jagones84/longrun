"""Tools permanently promoted from Matrix into Nucleous.

Each module here is a reviewed, shipped tool that started life in the personal
Matrix zone (`src/Matrix/`, a standalone local repository ignored by this
checkout) and was promoted by `core.matrix.promote_to_nucleous`. They are loaded
by `core.matrix.discover_promoted_tools` and execute exactly like a Matrix tool —
the namespaced `TOOL_SCHEMAS` + `execute(args, run_id=None, subtool=None)`
contract — but they are versioned with the product and edit-protected as Nucleous.
"""
