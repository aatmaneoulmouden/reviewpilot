"""Offline-by-default test isolation, installed before application imports."""
import os
from pathlib import Path
import socket

import dotenv
import pytest

# Replace inherited production configuration, rather than merely setting defaults.
for name in list(os.environ):
    if name.startswith(('GITHUB_', 'OPENAI_', 'AUTH_', 'CLERK_', 'AI_REVIEW_', 'AI_CONTEXT_', 'REVIEW_', 'NOTIFICATION_')) or name in {'DATABASE_URL', 'REDIS_URL', 'REVIEW_VALIDATION_ENABLED'}:
        os.environ.pop(name)
os.environ.update(DATABASE_URL='postgresql://test:test@127.0.0.1:55432/reviewpilot_test',
                  REDIS_URL='redis://127.0.0.1:56379/0', PYTHON_DOTENV_DISABLED='1')
_original_dotenv = dotenv.load_dotenv
_production_env = Path(__file__).resolve().parents[1] / '.env'


def isolated_dotenv(dotenv_path=None, *args, **kwargs):
    # Temporary dotenv files used by configuration tests are still exercised.
    if dotenv_path is None or Path(dotenv_path).resolve() == _production_env:
        return False
    disabled = os.environ.pop('PYTHON_DOTENV_DISABLED', None)
    try:
        return _original_dotenv(dotenv_path, *args, **kwargs)
    finally:
        if disabled is not None:
            os.environ['PYTHON_DOTENV_DISABLED'] = disabled


dotenv.load_dotenv = isolated_dotenv


@pytest.fixture(autouse=True)
def forbid_external_network(monkeypatch):
    original = socket.socket.connect

    def connect(sock, address):
        if isinstance(address, tuple) and address[0] not in {'127.0.0.1', 'localhost', '::1'}:
            raise AssertionError('Tests may not connect to external services')
        return original(sock, address)

    monkeypatch.setattr(socket.socket, 'connect', connect)
