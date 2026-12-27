"""Columns every document has that `Meta.has_field` does not report.

Schema checks must let these through when reading: dropping them silently
emptied customer buying history (no `parent`) and blanked timestamps. They are
never writable, so payload whitelists must subtract them.
"""

STANDARD_COLUMNS = frozenset({
    "name", "owner", "creation", "modified", "modified_by", "docstatus", "idx",
    "parent", "parentfield", "parenttype", "_assign",
})
