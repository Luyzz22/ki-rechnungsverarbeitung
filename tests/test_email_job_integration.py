"""Synthetic MIME import contract on isolated SQLite and PostgreSQL schemas."""

import hashlib
import json
import os
from contextlib import contextmanager
from email.message import EmailMessage
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import JSON, Column, DateTime, Integer, MetaData, String, Table, create_engine, text
from sqlalchemy.orm import Session


@pytest.fixture(params=["sqlite", "postgres"])
def synthetic_session(request, tmp_path, monkeypatch):
    from modules.rechnungsverarbeitung.src.invoices.services import email_ingestion

    admin = None
    schema = f"test_mail_{uuid4().hex}"
    if request.param == "postgres":
        url = os.getenv("TEST_EMAIL_POSTGRES_URL")
        if not url:
            pytest.skip("PostgreSQL contract requires an explicit test URL")
        admin = create_engine(url)
        with admin.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    else:
        engine = create_engine(f"sqlite:///{tmp_path / 'mail.db'}")
    metadata = MetaData()
    Table(
        "users",
        metadata,
        Column("id", String, primary_key=True),
        Column("email", String),
        Column("password_hash", String),
        Column("name", String),
        Column("tenant_id", String),
    )
    Table(
        "invoices",
        metadata,
        Column("document_id", String, primary_key=True),
        Column("tenant_id", String),
        Column("document_type", String),
        Column("file_name", String),
        Column("mime_type", String),
        Column("uploaded_by", String),
        Column("uploaded_at", DateTime),
        Column("source_system", String),
        Column("status", String),
    )
    Table(
        "invoice_events",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("document_id", String),
        Column("tenant_id", String),
        Column("event_type", String),
        Column("status_from", String),
        Column("status_to", String),
        Column("actor", String),
        Column("created_at", DateTime),
        Column("details", JSON),
    )
    try:
        metadata.create_all(engine)

        @contextmanager
        def get_session():
            with Session(engine) as session, session.begin():
                yield session

        monkeypatch.setattr(email_ingestion, "get_session", get_session)
        yield get_session
    finally:
        engine.dispose()
        if admin is not None:
            with admin.begin() as connection:
                connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            admin.dispose()


@pytest.mark.parametrize("folder_exists,fail_second", [(False, False), (True, False), (True, True)])
def test_synthetic_email_attachment_persists_in_correct_tenant(
    monkeypatch, tmp_path, folder_exists, fail_second, synthetic_session
):
    get_session = synthetic_session
    from modules.rechnungsverarbeitung.src.invoices.services import email_ingestion
    from scripts import email_poller

    tenant = "synthetic-mail-test-a"
    other_tenant = "synthetic-mail-test-b"
    sender = "mail-test-a@example.invalid"
    with get_session() as session:
        assert session.execute(text("SELECT count(*) FROM invoices")).scalar_one() == 0
        for tid, address in ((tenant, sender), (other_tenant, "mail-test-b@example.invalid")):
            session.execute(
                text(
                    "INSERT INTO users (id,email,password_hash,name,tenant_id) VALUES (:id,:email,'unusable','Synthetic test',:tid)"
                ),
                {"id": tid, "email": address, "tid": tid},
            )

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
                for statement in (
                    "SELECT count(*) FROM invoice_events WHERE tenant_id=:tid",
                    "SELECT count(*) FROM invoices WHERE tenant_id=:tid",
                ):
                    assert session.execute(text(statement), {"tid": tenant}).scalar_one() == 0
            client.add_flags.assert_not_called()
            client.move.assert_not_called()
            return
        assert email_poller.main(tmp_path / "mail.lock") == 0
        files = list((tmp_path / "uploads").iterdir())
        assert len(files) == 1 and files[0].read_bytes() == payload
        with get_session() as session:
            rows = session.execute(
                text("SELECT document_id,tenant_id,file_name,status FROM invoices WHERE tenant_id=:tid"),
                {"tid": tenant},
            ).all()
            assert len(rows) == 1 and tuple(rows[0][1:]) == (tenant, "synthetic.xml", "uploaded")
            assert (
                session.execute(
                    text("SELECT count(*) FROM invoices WHERE tenant_id=:tid"), {"tid": other_tenant}
                ).scalar_one()
                == 0
            )
            event = session.execute(
                text("SELECT details FROM invoice_events WHERE document_id=:did AND tenant_id=:tid"),
                {"did": rows[0][0], "tid": tenant},
            ).scalar_one()
            if isinstance(event, str):
                event = json.loads(event)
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
            for statement in (
                "DELETE FROM invoice_events WHERE tenant_id IN (:a,:b)",
                "DELETE FROM invoices WHERE tenant_id IN (:a,:b)",
                "DELETE FROM users WHERE tenant_id IN (:a,:b)",
            ):
                session.execute(text(statement), {"a": tenant, "b": other_tenant})
