"""Story desk: places each item into a story (a held link is a sighting; else nearest stories by meaning, then a
judge with no tools), writes the checked headline, emits ``StoryChanged``. Publishes no outside text but a checked
line. S1 places by link only, headline = the cleaned title; S2 adds meaning and the judges."""
