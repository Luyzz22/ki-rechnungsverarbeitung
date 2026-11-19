"""Synthetic MIME-to-PostgreSQL check, restricted to the dedicated test cluster."""
import hashlib
import os
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import Mock

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.skipif(
    os.getenv("SBS_MAIL_INTEGRATION") != "1", reason="requires dedicated synthetic PostgreSQL database"
)


@pytest.mark.parametrize("folder_exists,fail_second", [(False, False), (True, False), (True, True)])
def test_synthetic_email_attachment_persists_in_correct_tenant(monkeypatch, tmp_path, folder_exists, fail_second):
    url = os.environ["DATABASE_URL"]
    assert "/synthetic_mail?" in url and "sbs-erech-fix-20261119/socket" in url and "55434" in url
    assert Path("/var/www/invoice-app/.sbs-upgrade-test-copy").is_file()
    from shared.db.session import get_session
    from scripts import email_poller
    from modules.rechnungsverarbeitung.src.invoices.services import email_ingestion

    tenant = "synthetic-mail-test-a"
    other_tenant = "synthetic-mail-test-b"
    sender = "mail-test-a@example.invalid"
    with get_session() as session:
        assert session.execute(text("SELECT current_database()")).scalar_one() == "synthetic_mail"
        assert session.execute(text("SELECT count(*) FROM invoices")).scalar_one() == 0
        for tid, address in ((tenant, sender), (other_tenant, "mail-test-b@example.invalid")):
            session.execute(text("INSERT INTO users (id,email,password_hash,name,tenant_id) VALUES (:id,:email,'unusable','Synthetic test',:tid)"), {"id": tid, "email": address, "tid": tid})

    payload = b'<?xml version="1.0"?><Invoice><ID>SYNTHETIC-MAIL-20261119</ID></Invoice>'
    message = EmailMessage()
    message["From"] = f"Synthetic Sender <{sender}>"
    message["To"] = "synthetic-inbox@example.invalid"
    message["Subject"] = "Synthetic mail ingestion regression"
    message.set_content("Only synthetic test data; no real invoice.")
    message.add_attachment(payload, maintype="application", subtype="xml", filename="synthetic.xml")
    message.add_attachment(b"ignored", maintype="application", subtype="octet-stream", filename="ignored.exe")
    if fail_second:
        message.add_attachment(payload, maintype="application", subtype="xml", filename="second.xml")

    service = email_ingestion.EmailIngestionService()
    service.host, service.user, service.password = "imap.example.invalid", "synthetic", "test-only"
    service.slack_webhook = ""
    service.upload_dir = str(tmp_path / "uploads")
    service.default_tenant = "synthetic-default-unused"
    client = Mock()
    client.folder_exists.return_value = folder_exists
    client.search.return_value = [1]
    client.fetch.return_value = {1: {b"BODY[]": message.as_bytes()}}
    context = Mock()
    context.__enter__ = Mock(return_value=client)
    context.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(email_ingestion.imapclient, "IMAPClient", lambda *a, **k: context)
    monkeypatch.setattr(email_poller, "EmailIngestionService", lambda: service)
    if fail_second:
        original_create = service._create_invoice_record
        calls = []

        def fail_after_first(**kwargs):
            calls.append(kwargs)
            if len(calls) == 2:
                raise RuntimeError("synthetic second attachment failure")
            return original_create(**kwargs)

        monkeypatch.setattr(service, "_create_invoice_record", fail_after_first)

    try:
        if fail_second:
            assert email_poller.main(tmp_path / "mail.lock") == 1
            assert list((tmp_path / "uploads").iterdir()) == []
            with get_session() as session:
                for table in ("invoice_events", "invoices"):
                    assert session.execute(text(f"SELECT count(*) FROM {table} WHERE tenant_id=:tid"), {"tid": tenant}).scalar_one() == 0
            client.add_flags.assert_not_called()
            client.move.assert_not_called()
            return
        assert email_poller.main(tmp_path / "mail.lock") == 0
        files = list((tmp_path / "uploads").iterdir())
        assert len(files) == 1 and files[0].read_bytes() == payload
        with get_session() as session:
            rows = session.execute(text("SELECT document_id,tenant_id,file_name,status FROM invoices WHERE tenant_id=:tid"), {"tid": tenant}).all()
            assert len(rows) == 1 and tuple(rows[0][1:]) == (tenant, "synthetic.xml", "uploaded")
            assert session.execute(text("SELECT count(*) FROM invoices WHERE tenant_id=:tid"), {"tid": other_tenant}).scalar_one() == 0
            event = session.execute(text("SELECT details FROM invoice_events WHERE document_id=:did AND tenant_id=:tid"), {"did": rows[0][0], "tid": tenant}).scalar_one()
            assert event["hash"] == hashlib.sha256(payload).hexdigest()
        client.move.assert_called_once_with([1], service.processed_folder)
        client.fetch.assert_called_once_with([1], ["BODY.PEEK[]"])
        client.add_flags.assert_called_once_with([1], ["\\Seen"])
        if folder_exists:
            client.create_folder.assert_not_called()
        else:
            client.create_folder.assert_called_once_with(service.processed_folder)
    finally:
        with get_session() as session:
            for table in ("invoice_events", "invoices", "users"):
                session.execute(text(f"DELETE FROM {table} WHERE tenant_id IN (:a,:b)"), {"a": tenant, "b": other_tenant})
