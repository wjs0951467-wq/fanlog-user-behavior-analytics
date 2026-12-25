"""모든 테스트에 적용되는 차단 장치: 실제 OpenAI 와 실제 DB 에 닿지 못하게 한다.

왜 필요한가: 2026-12-25 에 가짜를 끼우지 않은 테스트 하나가 실제 v2 평가를 시작해 OpenAI 를 22회 이상 불렀다 (docs/INCIDENTS.md).
"테스트마다 가짜를 끼운다"는 약속만으로는 막지 못했다. 그래서 빠뜨려도 실패하도록 두 겹으로 막는다.
1. app 을 import 하기 전에 가짜 키와 닿지 않는 DB 주소를 넣는다. load_dotenv() 는 이미 있는 값을 덮어쓰지 않으므로 .env 의 진짜 값이 쓰이지 않는다.
2. 이 컴퓨터 밖으로 나가는 연결을 막는다.
"""
import os
import socket

import pytest

FAKE_KEY = "blocked-in-tests"
FAKE_DB = "postgresql+psycopg://blocked:blocked@127.0.0.1:1/blocked"   # 1번 포트에는 아무것도 없다
os.environ["OPENAI_API_KEY"] = FAKE_KEY
os.environ["DATABASE_URL_RO"] = FAKE_DB
os.environ.pop("FANLOG_EVAL_ALLOW", None)   # 셸에 켜 둔 실행 허용이 테스트로 넘어오지 않게 한다

LOCAL = {"127.0.0.1", "::1", "localhost"}


class NetworkBlocked(RuntimeError):
    """테스트가 이 컴퓨터 밖으로 연결하려 했다."""


@pytest.fixture(autouse=True)
def no_outside_network(monkeypatch):
    real_connect, real_lookup = socket.socket.connect, socket.getaddrinfo

    def connect(self, address):
        if isinstance(address, tuple) and address[0] not in LOCAL:
            raise NetworkBlocked("테스트에서 외부 연결을 막았다")
        return real_connect(self, address)

    def lookup(host, *args, **kwargs):   # 주소를 물어보는 것도 외부로 나가는 요청이다
        name = host.decode() if isinstance(host, bytes) else host
        if name not in LOCAL and name not in (None, "", "0.0.0.0", "::"):
            raise NetworkBlocked("테스트에서 외부 주소 조회를 막았다")
        return real_lookup(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
