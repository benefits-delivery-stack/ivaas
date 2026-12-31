from runpy import run_path

import pytest
from django.core.exceptions import ImproperlyConfigured

from config import settings as settings_module
from deployment import settings as deployment_settings


@pytest.mark.parametrize("value", ["", "  "])
def test_empty_deployment_selector_fails_at_startup(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("IVAAS_DEPLOYMENT_SETTINGS", value)
    with pytest.raises(
        ImproperlyConfigured, match="IVAAS_DEPLOYMENT_SETTINGS must name a Python module"
    ):
        run_path(settings_module.__file__)


def test_default_webhook_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("COBEES_VMI_INVITATIONS_ENABLED", raising=False)
    monkeypatch.delenv("COBEES_VMI_INVITATION_API_KEY", raising=False)
    monkeypatch.delenv("DPW_VMI_WEBHOOK_TIMESTAMP_MAX_AGE_SECONDS", raising=False)
    monkeypatch.delenv("DPW_VMI_PROGRAM_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("DPW_VMI_S3_INBOX_PREFIX", raising=False)
    monkeypatch.delenv("COBEES_VMI_MANAGED_FILE_DELIVERY_ENABLED", raising=False)
    settings = run_path(deployment_settings.__file__)
    configuration = settings["ADAPTERS"]["dpw_vmi_adapter"]["config"]
    assert configuration["webhook_timestamp_max_age_seconds"] == 300
    assert settings["PROGRAMS"]["cobees"]["dpw_vmi"]["invitations_enabled"] is False
    assert settings["PROGRAMS"]["cobees"]["dpw_vmi"]["invitation_api_key"] == ""
    assert configuration["program_timeout_seconds"] == 30
    assert configuration["s3_inbox_prefix"] == ""
    assert settings["PROGRAMS"]["cobees"]["dpw_vmi"]["managed_vmi_file_delivery_enabled"] is False
