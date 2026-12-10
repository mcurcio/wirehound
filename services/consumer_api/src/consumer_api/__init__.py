"""Consumer API: the open host. Keeps a view of stories (a copy, ``upsert_if_newer``) and serves it as an Atom feed
to any reader (HTTP Basic). Judges nothing; publishes nothing before its view commits."""
