"""Launcher for the rights-mcp Claude Desktop extension.

Claude Desktop runs this file with uv, which installs the pinned rights-mcp package from PyPI.
"""

import os

from rights_mcp.server import main

# An optional setting the user left blank may arrive empty or as the unexpanded placeholder.
token = os.environ.get("DISCOGS_TOKEN", "")
if not token.strip() or token.startswith("${"):
    os.environ.pop("DISCOGS_TOKEN", None)

main()
