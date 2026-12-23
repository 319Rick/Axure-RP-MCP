"""Version-specific Windows symbols and metadata contracts, kept out of MCP logic."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from types import MappingProxyType
from typing import Mapping


@dataclass(frozen=True)
class WindowsProfile:
    id: str
    app_version: str
    clr_major: int
    symbols: Mapping[str, str]
    contracts: tuple[dict, ...]
    tested_scope: tuple[str, ...]


def _load_profiles() -> Mapping[str, WindowsProfile]:
    path = Path(__file__).with_name('windows_profiles.json')
    data = json.loads(path.read_text(encoding='utf-8'))
    profiles = {}
    for item in data['profiles']:
        version = item['appVersion']
        if version in profiles:
            raise ValueError(f'duplicate Windows compatibility profile: {version}')
        profiles[version] = WindowsProfile(
            id=item['id'], app_version=version, clr_major=item['clrMajor'],
            symbols=MappingProxyType(item['symbols']),
            contracts=tuple(item['contracts']), tested_scope=tuple(item['testedScope']))
    return MappingProxyType(profiles)


PROFILES = _load_profiles()
BASELINE = PROFILES['11.0.0.4150']
