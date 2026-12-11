"""Untrusted text, and the only constructors of :class:`CheckedLine` and :class:`CheckedLink`.

Hard rules this package makes impossible to break by type (tests/typing/hard_rules.py proves each):

* A ``CheckedLine`` or ``CheckedLink`` cannot be built without the private witness held by ``check_line`` and
  ``check_link`` (``checked_line._witness``; import-linter forbids every other package from importing it).
* ``UntrustedText`` is not a ``str``: it cannot be passed where a string is expected (a tracer, a log field, a
  published field) without an explicit, greppable ``untrusted_str()`` call.
"""
