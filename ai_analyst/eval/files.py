"""평가 결과 파일을 안전하게 쓴다."""
import json
import os
import time
from pathlib import Path

REPLACE_TRIES = 10   # Windows 에서는 백신이나 편집기가 파일을 잠깐 잡고 있으면 바꿔치기가 실패한다


def write_json(path, data) -> None:
    """임시 파일에 다 쓴 뒤 바꿔치기한다. 쓰는 도중에 꺼져도 이전에 저장한 파일은 온전하다."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with open(temp, "w", encoding="utf-8") as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        f.flush()
        os.fsync(f.fileno())
    for attempt in range(REPLACE_TRIES):
        try:
            os.replace(temp, path)
            return
        except PermissionError:
            if attempt == REPLACE_TRIES - 1:
                raise
            time.sleep(0.1)
