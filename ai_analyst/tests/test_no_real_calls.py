"""차단 장치(conftest.py)의 테스트: 가짜를 끼우는 것을 잊어도 실제 OpenAI 와 DB 에 닿지 않는다."""
import os
import socket

import openai
import pytest
from sqlalchemy.exc import OperationalError

from app import db, llm
from tests import conftest


def test_the_real_key_and_database_address_are_not_loaded():
    # 실패했을 때 진짜 값이 화면에 나오지 않게 비교 결과만 본다
    same_key, same_db = os.environ["OPENAI_API_KEY"] == conftest.FAKE_KEY, os.environ["DATABASE_URL_RO"] == conftest.FAKE_DB
    assert same_key and same_db
    assert "FANLOG_EVAL_ALLOW" not in os.environ


def test_outside_connections_are_blocked():
    with pytest.raises(RuntimeError, match="막았다"):
        socket.create_connection(("api.openai.com", 443), timeout=1)
    with pytest.raises(RuntimeError, match="막았다"):
        socket.create_connection(("192.0.2.1", 443), timeout=1)


def test_an_unfaked_model_call_fails_without_leaving_this_computer(monkeypatch):
    monkeypatch.setenv("FANLOG_MODEL", "test-model")
    with pytest.raises((openai.APIConnectionError, RuntimeError)):
        llm.complete("s", [{"role": "user", "content": "q"}])


def test_an_unfaked_query_does_not_reach_a_database():
    db.get_engine.cache_clear()
    try:
        with pytest.raises(OperationalError):
            db.run_query("SELECT 1")
    finally:
        db.get_engine.cache_clear()
