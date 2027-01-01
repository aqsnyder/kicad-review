"""The one error that is the user's to solve: a missing file, a damaged report, a word the tool does not know."""


class ReviewError(Exception):
    """Something the tool cannot work with. The command line prints it as one line and ends with exit code 2."""
