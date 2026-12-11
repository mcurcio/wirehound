"""Fetcher: fetches public pages and parses hostile markup. Keeps nothing, holds no credential and no hop token,
never speaks Kafka and never imports ``events`` or ``persistence`` (import-linter). It reads whatever address it
is sent to, by a source or a redirect: which ones it can reach is for the network it runs in to decide."""
