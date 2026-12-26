"""Stable experiment version and participant naming, separate from Git commits."""

STAGES = {'pilot': (0, '预试'), 'formal': (1, '正式')}

# Feature-only releases share a content revision and its participant counter.
# Increment this for maintenance releases; publishing materials allocates version_no.
FEATURE_VERSION = 4


def release_info(version, feature_base=1):
    flow = version.get('protocol', {}).get('flow', {})
    # Keep the original content batch and feature base for the hosted cohorts.
    extra = 0
    if version.get('mode') == 'formal' and flow.get('allocation'):
        extra = 3  # quota controls, compact IDs, unified participant links
    elif (version.get('mode') == 'pilot' and version.get('version_no') == 4 and feature_base == 2
          and flow.get('retain_first') and flow.get('first_view_seconds') == 20):
        extra = 2  # hosted pilot with the 20-second protocol frozen at creation
    feature = max(1, FEATURE_VERSION - feature_base + 1 + extra)
    return {'release_code': f"{version['version_code']}.{feature}",
            'content_version_code': version['version_code'], 'feature_version': feature}


def online_entry(environment, credential):
    """One participant URL per environment. The fragment stays out of server logs."""
    import re
    if environment not in ('formal', 'rehearsal', 'sim', 'live'):
        raise ValueError('Unknown online environment')
    if not re.fullmatch(r'[A-Za-z0-9_-]{12,96}', credential):
        raise ValueError('Invalid entry credential')
    kind = 'invite' if environment in ('formal', 'rehearsal') else 'test'
    return f'/{environment}/#{kind}={credential}'


def version_info(mode, number):
    stage, label = STAGES[mode]
    code = f'{stage}.{number}'
    return {'stage': stage, 'stage_name': label, 'version_no': number, 'version_code': code,
            'batch_id': f'{mode}-v{code}', 'data_directory': f'batches/{mode}/v{code}'}


def participant_code(mode, version_no, number, quick=False, *, compact=False):
    stage = STAGES[mode][0]
    if compact:
        return ('Q-' if quick else '') + f'S{stage}-V{version_no:02d}-P{number:03d}'
    return ('Q-' if quick else '') + f'S{stage}-V{version_no:04d}-P{number:06d}'
