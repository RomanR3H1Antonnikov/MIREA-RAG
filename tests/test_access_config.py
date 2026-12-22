import json
import secrets

import pytest
from pydantic import ValidationError

from scripts.run_preview import prepare_config
from src.presentation.web_api.settings import WebSettings


def test_preview_preserves_existing_volume_credentials(tmp_path):
    old = {key: secrets.token_urlsafe(32) for key in ('database_password', 'admin_token', 'editor_token')}
    (tmp_path / 'preview.json').write_text(json.dumps(old))
    config = prepare_config(tmp_path)
    assert old.items() <= config.items()
    assert len(set(config.values())) == 4
    assert prepare_config(tmp_path) == config


def test_reject_short_or_shared_staff_keys():
    key = secrets.token_urlsafe(32)
    for value in ('short', 'x' * 43, key):
        with pytest.raises(ValidationError):
            WebSettings(_env_file=None, admin_token=key, editor_token=value)


def test_preview_rejects_reused_database_password(tmp_path):
    data = prepare_config(tmp_path)
    data['app_password'] = data['database_password']
    (tmp_path / 'preview.json').write_text(json.dumps(data))
    with pytest.raises(ValueError):
        prepare_config(tmp_path)
