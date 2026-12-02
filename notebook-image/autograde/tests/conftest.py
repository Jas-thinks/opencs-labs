import pathlib
import sys

# Make ``import autograde`` work when pytest is run from the repository root.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
