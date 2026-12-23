"""Read-only runtime and expected-document diagnostics; never launches an application."""
import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from axure_mcp.client import Bridge
from axure_mcp.compatibility import inspect_windows
from axure_mcp.ops import Axure
from axure_mcp.windows_profiles import PROFILES


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int)
    parser.add_argument('--file', type=Path)
    args = parser.parse_args()
    try:
        with Bridge(port=args.port, timeout=10) as bridge:
            report = inspect_windows(bridge)
            report['blocking_dialogs'] = bridge.dialogs()
            if report['documentAccessAllowed']:
                app = Axure(bridge=bridge, windows_profile=PROFILES[report['runtime']['appVersion']])
                report['documents'] = app.documents()
                if args.file:
                    report['expectedFileMatches'] = (len(report['documents']) == 1
                        and bool(report['documents'][0].get('fileName'))
                        and Path(report['documents'][0]['fileName']).resolve() == args.file.resolve())
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if (report['documentAccessAllowed'] and not report['blocking_dialogs']
                         and report.get('expectedFileMatches', True)) else 2
    except Exception as exc:
        print(json.dumps({'ready': False, 'error': f'{type(exc).__name__}: {exc}'}, ensure_ascii=False, indent=2))
        return 2


if __name__ == '__main__': raise SystemExit(main())
