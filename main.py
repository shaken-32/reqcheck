"""Entry point for the jury: one command runs the whole review.

    python main.py --input docs/requirements.md --output report.md

Equivalent to `python -m reqcheck ...`. See README.md for setup and options.
"""
import sys

from reqcheck.cli import main

if __name__ == "__main__":
    sys.exit(main())
