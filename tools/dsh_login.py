"""Pair DSH locally without placing launch tokens in chat or shell history."""
import getpass
import os
from pathlib import Path
import sys
import warnings

BASE = Path(os.environ.get('ASTRBOT_ROOT', '/data/data/com.termux/files/home/AstrBot'))

def main():
    sys.path.insert(0, str(BASE / 'data/plugins'))
    from astrbot_plugin_fish_capabilities.services.dsh_connection import DshConnection
    client = DshConnection(BASE / 'data/plugin_data/astrbot_plugin_fish_capabilities/dsh-cookie.json')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', getpass.GetPassWarning)
            launch_url = getpass.getpass('DSH local launch URL (hidden): ').strip()
        result = client.pair(launch_url)
        del launch_url
        print('DSH pairing: ' + result['state'])
        if result['state'] == 'paired':
            print('Connection check: ' + str(client.status()['authenticated']))
        return 0 if result['state'] == 'paired' else 1
    except (KeyboardInterrupt, EOFError, getpass.GetPassWarning):
        print('Pairing cancelled: hidden terminal input required.')
        return 1

if __name__ == '__main__':
    raise SystemExit(main())
