"""Fetcher: fetches public pages and parses hostile markup. Keeps nothing, holds no credential and no hop token,
reaches only the public internet (its own address guard on every redirect hop), never speaks Kafka and never
imports ``events`` or ``persistence`` (import-linter)."""
