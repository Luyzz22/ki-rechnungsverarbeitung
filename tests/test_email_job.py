"""Mail-job regressions; no real mailbox, messages, credentials or customer data."""
import fcntl
import importlib
from unittest.mock import Mock

import pytest

from scripts import email_poller
from modules.rechnungsverarbeitung.src.invoices.services import email_ingestion


@pytest.fixture
def service(monkeypatch):
    svc = email_ingestion.EmailIngestionService()
    svc.host = "imap.example.invalid"
    svc.user = "synthetic@example.invalid"
    svc.password = "synthetic-test-only"
    svc.slack_webhook = ""
    return svc


def test_legacy_entrypoint_delegates_without_polling_on_import(monkeypatch, tmp_path):
    main = Mock(return_value=0)
    monkeypatch.setattr(email_poller, "main", main)
    legacy = importlib.import_module("scripts.email_ingestion_cron")
    legacy = importlib.reload(legacy)
    main.assert_not_called()
    assert legacy.main(tmp_path / "mail.lock") == 0
    main.assert_called_once()


def test_job_calls_current_poll_api_and_returns_success(monkeypatch, tmp_path):
    svc = Mock()
    svc.poll.return_value = [{"document_id": "synthetic"}]
    monkeypatch.setattr(email_poller, "EmailIngestionService", lambda: svc)
    assert email_poller.main(tmp_path / "mail.lock") == 0
    svc.poll.assert_called_once_with(raise_errors=True)


def test_parallel_job_does_not_poll(monkeypatch, tmp_path):
    factory = Mock()
    monkeypatch.setattr(email_poller, "EmailIngestionService", factory)
    path = tmp_path / "mail.lock"
    with path.open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert email_poller.main(path) == 0
    factory.assert_not_called()


def test_job_reports_failure_and_releases_lock(monkeypatch, tmp_path):
    svc = Mock()
    svc.poll.side_effect = RuntimeError("synthetic failure")
    monkeypatch.setattr(email_poller, "EmailIngestionService", lambda: svc)
    path = tmp_path / "mail.lock"
    assert email_poller.main(path) == 1
    svc.poll.side_effect = None
    svc.poll.return_value = []
    assert email_poller.main(path) == 0


def test_missing_configuration_fails_scheduled_poll(service):
    service.password = ""
    with pytest.raises(RuntimeError, match="configuration incomplete"):
        service.poll(raise_errors=True)
    assert service.poll() == []


def test_connection_failure_is_not_reported_as_empty_mailbox(monkeypatch, service):
    factory = Mock(side_effect=ConnectionError("synthetic connection failure"))
    monkeypatch.setattr(email_ingestion.imapclient, "IMAPClient", factory)
    with pytest.raises(ConnectionError):
        service.poll(raise_errors=True)
    assert service.poll() == []


def test_empty_mailbox_is_success(monkeypatch, service):
    client = Mock()
    client.search.return_value = []
    context = Mock()
    context.__enter__ = Mock(return_value=client)
    context.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(email_ingestion.imapclient, "IMAPClient", lambda *a, **k: context)
    assert service.poll(raise_errors=True) == []
    client.fetch.assert_not_called()


def test_message_processing_failure_reaches_job(monkeypatch, service):
    client = Mock()
    client.search.return_value = [1]
    client.fetch.return_value = {1: {b"BODY[]": b"synthetic"}}
    context = Mock()
    context.__enter__ = Mock(return_value=client)
    context.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(email_ingestion.imapclient, "IMAPClient", lambda *a, **k: context)
    monkeypatch.setattr(service, "_process_message", Mock(side_effect=ValueError("synthetic processing failure")))
    with pytest.raises(ValueError):
        service.poll(raise_errors=True)
    client.fetch.assert_called_once_with([1], ["BODY.PEEK[]"])
    client.add_flags.assert_not_called()
    client.move.assert_not_called()
