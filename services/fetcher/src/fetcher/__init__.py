"""Fetcher: fetches public pages and parses hostile markup. Keeps nothing, holds no credential and no hop token,
never speaks Kafka and never imports ``events`` or ``persistence`` (import-linter). It does not yet refuse private
addresses: S3 adds that guard, on every redirect hop."""
