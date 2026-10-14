"""Synthetic complete diffs, including exact serialized UTF-8 context sizes."""
from app.reviews.service import build_context

SHA = 'a' * 40
BASE = 'b' * 40


def context_fixture(size=4000, count=1):
    metadata = {'number': 1, 'title': 'Synthetic review', 'body': '',
                'base': {'sha': BASE, 'repo': {'id': 10}}, 'head': {'sha': SHA}, 'changed_files': count}
    files = [{'filename': f'file{i}.py', 'status': 'modified', 'additions': 1, 'deletions': 1,
              'patch': '@@ -1 +1 @@\n-x = 1\n+x = 1 / divisor'} for i in range(count)]
    comparison = {'base_commit': {'sha': BASE}, 'commits': [{'sha': SHA}], 'files': files}
    if count <= 40:
        text, _ = build_context(metadata, comparison, SHA)
        padding = size - len(text.encode())
        assert padding >= 0
        # ASCII addition to a complete single changed line: JSON overhead stays fixed.
        files[0]['patch'] += 'x' * padding
        assert len(build_serialized(metadata, comparison).encode()) == size
    return metadata, comparison


def build_serialized(metadata, comparison):
    import json
    return json.dumps({'commit_sha': SHA, 'base_sha': BASE, 'title': metadata['title'],
                       'description': metadata['body'], 'files': [
                           {'path': f['filename'], 'status': f['status'], 'patch': f['patch']}
                           for f in comparison['files']]}, ensure_ascii=False)
