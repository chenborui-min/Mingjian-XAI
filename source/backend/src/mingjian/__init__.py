"""明鉴 XAI: reproducible decision evidence."""

__version__ = "0.1.0"

import sysconfig
import os
if sysconfig.get_platform()=="win-amd64":
    os.environ.setdefault("PROCESSOR_ARCHITECTURE","AMD64")
