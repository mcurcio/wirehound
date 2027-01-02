"""Story desk's application layer: ``placing`` (decide with the models, commit in one transaction: the one placing
core), ``handlers`` (item events store, a tick places), ``failures`` (an item revision no judge answered for),
``words`` (the headline judge), ``versions`` (taking up the judge version at start), ``store_eval`` and
``store_report`` (the store eval). No I/O library here."""
