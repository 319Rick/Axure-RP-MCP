import argparse
import json
import os
from axure_mcp.launcher import launch


def main():
    parser = argparse.ArgumentParser(description='Start a hooked Axure instance for one explicit project.')
    parser.add_argument('--exe', required=True, help='Full path to AxureRP11.exe')
    parser.add_argument('--file', required=True, help='Existing .rp project to open')
    parser.add_argument('--port', type=int, default=41999)
    args = parser.parse_args()
    if not 1 <= args.port <= 65515:
        parser.error('--port must be in 1..65515 (leaves room for bridge collision fallback)')
    os.environ['AXURE_EXE'] = args.exe
    bridge = launch(open_file=args.file, port=args.port)
    if bridge is None:
        raise SystemExit('Axure did not expose a ready bridge')
    try:
        print(json.dumps(bridge.ping(), ensure_ascii=False, indent=2))
        print('Check axure_status and the actual document path before editing.')
    finally:
        bridge.close()


if __name__ == '__main__': main()
