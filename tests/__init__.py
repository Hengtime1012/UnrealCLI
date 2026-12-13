"""Tests for the ``ucli`` package. They need no Unreal Engine install.

The package lives inside the Unreal plugin so the editor can import it; this puts that
folder on the path when the tests are run from a checkout without installing anything.
"""

import os
import sys

PYTHON_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugin", "UnrealCLI", "Content", "Python")
if PYTHON_ROOT not in sys.path:
    sys.path.insert(0, PYTHON_ROOT)
