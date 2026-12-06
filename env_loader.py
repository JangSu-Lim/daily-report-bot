#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
.env 로더 (외부 패키지 불필요)

같은 폴더의 .env 를 읽어 os.environ 에 올립니다.
이미 설정된 환경변수는 덮어쓰지 않습니다(.bat 로 임시 지정한 값이 우선).

.env 작성 규칙
  KEY=VALUE            (등호 앞뒤 공백 없어도 되고 있어도 됨)
  # 으로 시작하면 주석
  값에 공백/특수문자가 있으면 따옴표로 감싸도 됨:  KEY="a b c"
  export KEY=VALUE     (앞의 export 는 무시됨)

사용
  from env_loader import load_env
  load_env()           # 모든 스크립트 맨 위에서 1회 호출
"""

import os
from pathlib import Path


def load_env(path=None, override: bool = False) -> int:
    """.env 를 읽어 환경변수에 반영. 반영된 키 개수를 반환."""
    p = Path(path) if path else Path(__file__).resolve().parent / ".env"
    if not p.exists():
        return 0

    count = 0
    for raw in p.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue

        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()

        # 따옴표 제거
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]

        if not key:
            continue
        if override or key not in os.environ:
            os.environ[key] = val
            count += 1
    return count


if __name__ == "__main__":
    n = load_env()
    print(f".env 에서 {n}개 변수를 불러왔습니다.")
    for k in sorted(os.environ):
        if any(s in k for s in ("TOKEN", "SECRET", "PASS", "KEY")):
            v = os.environ[k]
            masked = (v[:4] + "…" + v[-4:]) if len(v) > 10 else "…"
            print(f"  {k} = {masked}")
