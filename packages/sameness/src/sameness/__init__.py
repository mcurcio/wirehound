"""The one definition of "same news", shared by every part that judges it. One definition, never a copy per service.

``readings`` (what the judge reads) · ``version`` (a judge version: guide and example set under one fingerprint) ·
``bundle`` (the plain files one version is written as, the one contract between training and the running judge) ·
``examples`` (the one picker of nearest graded pairs, and the reading-vectors port it needs) · ``judge`` (``place``,
``describe``, ``compare``; one module per question: ``place``, ``describe``, ``compare``; ``rendering`` shows
readings to the model the same way for all three) · ``seeds`` (the seed cases' shape) · ``files`` (the only module
that reads files: the package's own prompts, default bundle and seed cases, and an install's bundle directory).

No state, no database, no Langfuse. It never knows a kind of news: the guide does."""
