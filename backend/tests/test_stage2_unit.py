"""Missing exact variants from validated UT-001 through UT-003."""
import json
from dataclasses import replace

import pytest
from pydantic import ValidationError

from app.reviews.results import ProcessingOutcome, ReviewProcessingError
from app.reviews.service import patch_lines
from test_review_processing import FINDING
from test_review_tasks import valid_outcome
from test_clerk_auth import signing_key, provider, session_token, SETTINGS


def test_ut001_complete_truncated_counts_and_deletion():
    patch = '@@ -1 +1 @@\n-x = 1\n+x = 1 / divisor'
    assert patch_lines(patch, 1, 1) == {1}
    for text, additions in [(patch.replace('-1 +1', '-1,2 +1,2'), 1), (patch, 2)]:
        with pytest.raises(ReviewProcessingError) as error:
            patch_lines(text, additions, 1)
        assert error.value.code == 'context'
    assert patch_lines('@@ -1 +0,0 @@\n-x = 1', 0, 1) == set()


@pytest.mark.parametrize('variant', ['valid', 'severity', 'confidence', 'end_line', 'summary',
                                   'path', 'extra', 'sha', 'count', 'empty'])
def test_ut002_strict_outcome_contract(variant):
    data = json.loads(valid_outcome([FINDING]).model_dump_json())
    finding = data['output']['findings'][0]
    if variant == 'severity': finding['severity'] = 'Critical'
    elif variant == 'confidence': finding['confidence'] = 1.01
    elif variant == 'end_line': finding.update(start_line=2, end_line=1)
    elif variant == 'summary': data['output']['summary'] = '   '
    elif variant == 'path': finding['file_path'] = '../app.py'
    elif variant == 'extra': finding['unknown'] = True
    elif variant == 'sha': data['provenance']['commit_sha'] = 'c' * 40
    elif variant == 'count': data['provenance']['finding_count'] = 0
    elif variant == 'empty':
        data['output']['findings'] = []
        data['provenance']['finding_count'] = 0
    if variant in {'valid', 'empty'}:
        assert ProcessingOutcome.model_validate_json(json.dumps(data)).output.commit_sha == 'a' * 40
    else:
        with pytest.raises(ValidationError):
            ProcessingOutcome.model_validate_json(json.dumps(data))


def test_ut003_exact_authorized_party_with_signed_email(signing_key):
    clerk, calls = provider(signing_key, replace(SETTINGS, authorized_parties=('https://test.example',)))
    token = session_token(signing_key, azp='https://test.example', email='test@example.com', email_verified=True)
    assert clerk.verify_token(token).subject == 'user_123'
    assert calls == [SETTINGS.issuer + '/.well-known/jwks.json']
