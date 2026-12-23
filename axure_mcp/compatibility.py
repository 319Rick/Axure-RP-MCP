"""Read-only runtime checks. An unknown build never receives a guessed symbol table."""
from __future__ import annotations

from .client import BridgeError
from .windows_profiles import PROFILES


class CompatibilityError(RuntimeError):
    pass


def runtime_identity(runtime: dict) -> tuple:
    return tuple(runtime.get(key) for key in ('pid', 'entry', 'entryPath', 'appVersion', 'clr', 'hostRole'))


def _parameter_matches(actual, expected):
    # Bridge signatures append the parameter name. Obfuscated parameters may be unnamed.
    return isinstance(actual, str) and (actual.strip() == expected or actual.startswith(expected + ' '))


def _matches(candidate, contract):
    parameters = candidate.get('params')
    return (candidate.get('name') == contract['name']
            and isinstance(parameters, list)
            and len(parameters) == len(contract['parameters'])
            and all(_parameter_matches(a, e) for a, e in zip(parameters, contract['parameters']))
            and ('returns' not in contract or candidate.get('returns') == contract['returns']))


def inspect_windows(bridge, runtime=None):
    """Inspect names/types only; do not invoke document methods or instantiate model objects."""
    runtime = bridge.ping() if runtime is None else runtime
    report = {'runtime': runtime, 'profile': None, 'mode': 'diagnostics_only',
              'documentAccessAllowed': False, 'checks': [], 'testedScope': []}
    if runtime.get('entry') != 'AxureRP11' or runtime.get('platform') != 'windows':
        report['reason'] = 'This diagnostic has no Windows adapter for the reported host.'
        return report
    if runtime.get('hostRole', 'desktop') != 'desktop':
        report['reason'] = 'This is not the Axure desktop process; document access is blocked.'
        return report
    profile = PROFILES.get(runtime.get('appVersion'))
    if profile is None:
        report['reason'] = 'No exact Windows profile for this Axure version; document access is blocked.'
        return report
    report['profile'] = profile.id
    report['testedScope'] = list(profile.tested_scope)
    clr_major = str(runtime.get('clr', '')).split('.')[0]
    if clr_major != str(profile.clr_major):
        report['reason'] = 'The CLR major version differs from the verified profile.'
        return report
    metadata = {}
    for contract in profile.contracts:
        name = contract['type']
        if name not in metadata:
            try:
                # raw() avoids the normal client's automatic modal-dismiss recovery.
                # A metadata failure must not close any user dialogs.
                response = bridge.raw({'op': 'members', 'type': name})
                if not response.get('ok'):
                    raise BridgeError(str(response.get('error', 'metadata unavailable')).split('\n')[0])
                result = response.get('result')
                if not isinstance(result, dict) or result.get('type') != name:
                    raise BridgeError('Metadata resolved to an unexpected type.')
                metadata[name] = result
            except (OSError, ValueError, BridgeError) as exc:
                metadata[name] = {'error': str(exc)}
        members = metadata[name]
        candidates = members.get(contract['kind'], [])
        passed = isinstance(candidates, list) and any(
            isinstance(candidate, dict) and _matches(candidate, contract) for candidate in candidates)
        check = {'type': name, 'member': contract['name'], 'kind': contract['kind'], 'passed': passed}
        if 'error' in members:
            check['error'] = members['error']
        report['checks'].append(check)
    if not report['checks'] or not all(check['passed'] for check in report['checks']):
        report['reason'] = 'Required reflection signatures differ; document access is blocked.'
        return report
    report.update(mode='validated_profile', documentAccessAllowed=True,
                  reason='Exact version profile and required metadata contracts match. This is not a full tool regression test.')
    return report


def require_windows_profile(bridge, runtime):
    report = inspect_windows(bridge, runtime)
    if not report['documentAccessAllowed']:
        failed = [f"{c['type']}.{c['member']}" for c in report['checks'] if not c['passed']]
        detail = ', '.join(failed)
        raise CompatibilityError(
            f"Axure Windows compatibility check failed ({runtime.get('appVersion')!r}): "
            + report['reason'] + (f' Missing contracts: {detail}.' if detail else '')
            + ' Run axure_compatibility for read-only diagnostics; no document methods were called.')
    return PROFILES[runtime['appVersion']], report
