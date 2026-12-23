"""Portable STDIO entry point. Launch Axure separately with start_axure.py."""
import os
from axure_mcp.server import main

os.environ.setdefault('AXURE_AUTO_LAUNCH', '0')

if __name__ == '__main__':
    raise SystemExit(main())
