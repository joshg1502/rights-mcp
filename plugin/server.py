"""Launcher for the rights-mcp Claude plugin.

Claude runs this file with uv, which installs the rights-mcp version locked in uv.lock from PyPI.
"""

import os

from rights_mcp.server import main

# An optional setting the user left blank may arrive empty or as the unexpanded placeholder.
token = os.environ.get("DISCOGS_TOKEN", "")
if not token.strip() or token.startswith("${"):
    os.environ.pop("DISCOGS_TOKEN", None)

main()
