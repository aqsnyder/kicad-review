"""python -P -m kicad_review: the same as the command kicad-review, also where the folder of commands is not on the PATH.

Without -P, Python looks for every module in the current folder first. That can be a project from anybody, and a json.py
in it would be run before anything here could prevent it.
"""
import sys

from .cli import main

sys.exit(main())
