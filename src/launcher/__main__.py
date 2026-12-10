"""``python -m launcher``: the command line by its neutral import name (the image starts it this way, so renaming the
project does not touch the ``Dockerfile``)."""

import sys

from launcher import main

if __name__ == "__main__":
    sys.exit(main())
