"""Traces and metrics. ``port`` is the Tracer every app and the model adapter use; ``http`` mounts ``/metrics`` and
``/healthz``. A tracer never receives ``UntrustedText``: its values are ``str | int | float | bool``, and
``UntrustedText`` is not a ``str``."""
