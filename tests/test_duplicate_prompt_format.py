"""Regression: the JSON example in the AI prompt must be a literal f-string value."""
import sqlite3
from types import SimpleNamespace


def test_similarity_prompt_contains_literal_json(tmp_path, monkeypatch):
    import anthropic
    import duplicate_detection

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-only-not-a-real-key')
    with sqlite3.connect('invoices.db') as conn:
        conn.executescript('''
            CREATE TABLE jobs (job_id TEXT, user_id INTEGER);
            CREATE TABLE invoices (id INTEGER, job_id TEXT, rechnungsnummer TEXT,
                datum TEXT, betrag_brutto REAL, rechnungsaussteller TEXT);
            INSERT INTO jobs VALUES ('synthetic-job', 1);
            INSERT INTO invoices VALUES
                (1, 'synthetic-job', 'TEST-1', '2026-11-18', 119, 'Synthetic Supplier');
        ''')
    captured = {}

    def create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(text='{"is_duplicate":false,"similar_to":[],"confidence":0.0,"reason":"synthetic test"}')])

    monkeypatch.setattr(anthropic, 'Anthropic', lambda **_: SimpleNamespace(messages=SimpleNamespace(create=create)))
    result = duplicate_detection.check_similarity_ai(
        {'rechnungsnummer':'TEST-2','datum':'2026-11-18','betrag_brutto':119,
         'rechnungsaussteller':'Synthetic Supplier'}, user_id=1)
    assert result == []
    prompt = captured['messages'][0]['content']
    assert 'Antworte NUR mit JSON:\n{\n  "is_duplicate"' in prompt
    assert 'TEST-2' in prompt and 'TEST-1' in prompt
