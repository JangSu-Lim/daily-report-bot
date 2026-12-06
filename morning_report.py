#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
전산팀 일일 업무보고 — 아침 '검토 후 발송' 스크립트
=====================================================
흐름:
  1) 전날 근태를 네이버웍스에서 직접 계산 (naverworks_mcp_server 모듈 재사용)
  2) (선택) 전날 업무를 Notion 업무 DB에서 가져와 영역별로 정리
  3) 검토 창을 띄움 — 받는사람/제목/본문 수정 가능
  4) [발송] 버튼을 눌러야만 네이버웍스 SMTP로 보고 받는 사람에게 메일 발송
     ([취소]를 누르거나 창을 닫으면 아무것도 발송되지 않음)

* 근태는 timecards(과거일 조회 가능) 기반이라 18시 스냅샷 없이도 전날 데이터를 만든다.
* From 주소는 네이버웍스 규칙상 'SMTP 인증 계정'과 같아야 한다(MAIL_FROM=SMTP_USER 권장).

────────────────────────────────────────────────────────────
실행 (네이버웍스 서버 PC, 가상환경 파이썬으로):
    .venv\\Scripts\\python.exe morning_report.py
    .venv\\Scripts\\python.exe morning_report.py 2026-06-15   # 날짜 지정(기본=전날)

필요 패키지: requests (Notion 업무 연동 시). tkinter/smtplib 은 파이썬 기본 내장.

환경변수 (run_morning_report.bat 에 설정 권장):
    TEAM_NAME          팀 이름            (기본 전산팀)
    NW_SERVER_PATH     서버 .py 경로      (기본: 이 파일과 같은 폴더의 naverworks_mcp_server.py)

    SMTP_HOST          기본 smtp.worksmobile.com
    SMTP_PORT          기본 587 (STARTTLS).  465면 SSL 로 접속
    SMTP_USER          회사 메일 계정(=발신주소)   ★필수
    SMTP_PASS          네이버웍스 '외부 앱 비밀번호' ★필수
    MAIL_FROM          발신주소 (미설정 시 SMTP_USER 사용)
    MAIL_FROM_NAME     발신자 표시이름     (기본 전산팀)
    MAIL_TO            보고 받는 사람 메일 주소   ★필수

    NOTION_TOKEN       Notion 통합 토큰    (업무 연동 시)
    NOTION_WORK_DB_ID  담당자 업무 DB ID     (업무 연동 시)
    NOTION_PROP_AREA/KIND/DATE/NOTE/TITLE   업무 DB 속성명 (기본 영역/구분/날짜/비고/업무내용)
"""

import os
import sys
import ssl
import json
import hashlib
import smtplib
import datetime
import importlib.util
import traceback
from email.mime.text import MIMEText
from email.utils import formataddr

# ── .env 자동 로드 (같은 폴더의 .env). 이미 설정된 환경변수가 우선 ──
try:
    from env_loader import load_env
    load_env()
except Exception:
    pass

# ───────────────────────── 설정 ─────────────────────────
TEAM_NAME   = os.environ.get("TEAM_NAME", "전산팀")
NW_SERVER_PATH = os.environ.get(
    "NW_SERVER_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "naverworks_mcp_server.py"))

SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.worksmobile.com")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASS = os.environ.get("SMTP_PASS", "")
MAIL_FROM = os.environ.get("MAIL_FROM", SMTP_USER)        # 네이버웍스: From=인증계정
MAIL_FROM_NAME = os.environ.get("MAIL_FROM_NAME", "전산팀")
MAIL_TO   = os.environ.get("MAIL_TO", "")

NOTION_TOKEN   = os.environ.get("NOTION_TOKEN", "")
NOTION_WORK_DB = os.environ.get("NOTION_WORK_DB_ID", "")
PROP_AREA  = os.environ.get("NOTION_PROP_AREA", "영역")
PROP_KIND  = os.environ.get("NOTION_PROP_KIND", "구분")
PROP_DATE  = os.environ.get("NOTION_PROP_DATE", "날짜")
PROP_NOTE  = os.environ.get("NOTION_PROP_NOTE", "비고")
PROP_TITLE = os.environ.get("NOTION_PROP_TITLE", "업무 내용")
# 프로젝트명(Rollup) — 영역="프로젝트" 항목을 프로젝트별로 나눠 표시할 때 사용
PROP_PROJ  = os.environ.get("NOTION_PROP_PROJECT", "프로젝트명")

# ── 본문 상세 추출 규칙 ─────────────────────────────────────
# 보고서에 올릴 소제목(앞쪽일수록 우선). 본문 맨 위 '최근 진행'을 먼저 읽는다.
SECTION_PRIORITY = ("최근 진행", "조치", "결과", "수정", "구현", "처리",
                    "증상", "원인", "문제", "요약", "내용", "배경")
# 보고서에서 빼는 소제목 — 작업 과정·내부 메모·미래 계획
SECTION_SKIP = ("교훈", "주의", "참고", "남은", "다음", "이력",
                "확인 요청", "체크", "후속", "검토 포인트", "이전")
# [특이사항]으로 끌어올릴 소제목
SECTION_NEXT = ("다음", "남은", "후속", "Action")

# ── AI 요약 ────────────────────────────────────────────────
# 노션 본문을 그대로 붙이지 않고 결과 중심으로 다시 써서 내보낸다.
# 끄려면 .env 또는 .bat 에 set "REPORT_SUMMARIZE=0"  (규칙 기반으로 자동 대체)
def _envv(name: str, default: str = "") -> str:
    """환경변수 값에서 줄 끝 주석(#…)과 따옴표·공백을 떼고 돌려준다.
    .env에 `REPORT_SUMMARIZE=1   # 끄려면 0` 처럼 적어도 동작하게 하기 위함."""
    raw = os.environ.get(name, default) or ""
    raw = raw.split("#", 1)[0].strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        raw = raw[1:-1].strip()
    return raw


SUMMARIZE      = _envv("REPORT_SUMMARIZE", "1") == "1"
ANTHROPIC_KEY  = _envv("ANTHROPIC_API_KEY")
SUMMARY_MODEL  = _envv("REPORT_SUMMARY_MODEL", "claude-sonnet-5") or "claude-sonnet-5"
SUMMARY_CACHE  = os.environ.get(
    "REPORT_SUMMARY_CACHE",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), ".report_summary.json"))
_AI_HIGHLIGHTS = []      # AI가 만든 [특이사항] 줄. 비어 있으면 규칙 기반으로 채운다.

# ── 회의록 DB (전산팀 공용) ─────────────────────────────────
# 당일 회의가 있으면 보고서에 [회의] 섹션으로 표시한다.
# 끄려면 .env 또는 .bat 에 set "REPORT_MEETINGS=0"
MEETING_DB        = os.environ.get("NOTION_MEETING_DB_ID",
                                   "REPLACE_WITH_NOTION_MEETING_DB_ID")
MEET_PROP_TITLE   = os.environ.get("NOTION_MEET_PROP_TITLE", "회의명")
MEET_PROP_DATE    = os.environ.get("NOTION_MEET_PROP_DATE", "일시")
MEET_PROP_ATTEND  = os.environ.get("NOTION_MEET_PROP_ATTEND", "전산팀 참석자")
MEET_PROP_AGENDA  = os.environ.get("NOTION_MEET_PROP_AGENDA", "주요 안건")

# ── 근태 기능 스위치 ────────────────────────────────────────
# 현재 근태 조회/표시는 꺼져 있습니다(네이버웍스 조회도 건너뜀).
# 다시 켜려면: 아래를 True 로 바꾸거나 .bat 에 set "REPORT_USE_ATTENDANCE=1"
USE_ATTENDANCE = os.environ.get("REPORT_USE_ATTENDANCE", "0") == "1"

# 프로젝트로 표시할 영역(그날 항목이 없으면 최신 진행분을 '이어서'로 표시)
# 프로젝트로 표시할 영역(그날 항목이 없으면 '진행 중'인 최신 건을 '이어서'로 표시)
# 노션 업무 DB 영역 체계: 헬프데스크 / PC·장비 관리 / 프로젝트 / SQL통계 / 기타
# 프로젝트성 작업은 영역="프로젝트" + '프로젝트' Relation 으로 연결됨.
PROJECT_AREAS = {"프로젝트"}

# 담당자별 업무 DB (이름, DB ID). 첫 번째 = 프로젝트 carry-forward 기준(담당A).
# 환경변수 NOTION_WORK_DBS("이름:ID,이름:ID")로 덮어쓸 수 있음(영문/숫자만 권장).
DEFAULT_WORK_DBS = [
    ("담당A", "REPLACE_WITH_NOTION_DB_ID_A"),
    ("담당B", "REPLACE_WITH_NOTION_DB_ID_B"),
    ("담당C", "REPLACE_WITH_NOTION_DB_ID_C"),
]


def _work_dbs():
    raw = os.environ.get("NOTION_WORK_DBS", "").strip()
    if raw:
        out = []
        for chunk in raw.split(","):
            if ":" in chunk:
                label, dbid = chunk.split(":", 1)
                if dbid.strip():
                    out.append((label.strip(), dbid.strip()))
        if out:
            return out
    return DEFAULT_WORK_DBS


def _person_is_off(person, off_labels):
    """업무 담당자(예:'담당B')가 휴무자 라벨(예:'담당B 대리(연차)')에 포함되면 True."""
    if not person:
        return False
    return any(person in (lbl or "") for lbl in off_labels)

WEEKDAYS = ["월", "화", "수", "목", "금", "토", "일"]


def kdate(d: datetime.date) -> str:
    return f"{d.isoformat()} ({WEEKDAYS[d.weekday()]})"


# ─────────────────── 네이버웍스 서버 모듈 로드 ───────────────────
def load_server():
    """naverworks_mcp_server.py 를 모듈로 불러온다.
    (파일 하단 mcp.run() 은 __main__ 일 때만 실행되므로 import 해도 서버가 뜨지 않음)"""
    if not os.path.exists(NW_SERVER_PATH):
        raise FileNotFoundError(f"서버 파일을 찾을 수 없음: {NW_SERVER_PATH}")
    spec = importlib.util.spec_from_file_location("nw_server", NW_SERVER_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def get_attendance(mod, date_str: str):
    """전날(date_str) 근태 → (총원, 출근 라벨들, 휴무 라벨들[사유 포함])."""
    members = mod.get_team_members(TEAM_NAME)
    amap = mod._absent_user_map(date_str)        # {uid: {name, partial}}
    present, off = [], []
    for m in members:
        try:
            tc = mod._get_timecard_for_user(m["userId"], date_str)
        except Exception:
            tc = {}
        bucket = mod._bucket_from_timecard(tc, m["userId"], amap)
        label = mod._member_label(m)
        if bucket in ("working", "clocked_out"):
            present.append(label)
        else:
            reason = (amap.get(m["userId"]) or {}).get("name")
            off.append(f"{label}({reason})" if reason else label)
    return len(members), present, off


# ───────────────────────── Notion 업무 ─────────────────────────
def _title_text(props: dict, name: str) -> str:
    p = props.get(name)
    if not p:   # 지정 이름이 없으면 title 타입 속성 자동 탐색
        p = next((v for v in props.values() if v.get("type") == "title"), None)
    if not p:
        return ""
    return "".join(t.get("plain_text", "") for t in p.get("title", [])).strip()


def _select_text(prop: dict) -> str:
    if not prop:
        return ""
    s = prop.get("select")
    return (s or {}).get("name", "") if s else ""


def _rich_text(prop: dict) -> str:
    if not prop:
        return ""
    return "".join(t.get("plain_text", "") for t in (prop.get("rich_text") or [])).strip()


def _multi_select_text(prop: dict) -> str:
    """멀티선택 속성 → '담당A, 담당B' 형태. select/사람 타입도 관대하게 처리."""
    if not prop:
        return ""
    ms = prop.get("multi_select")
    if ms:
        return ", ".join(o.get("name", "") for o in ms if o.get("name"))
    s = prop.get("select")
    if s:
        return s.get("name", "")
    people = prop.get("people")
    if people:
        return ", ".join(p.get("name", "") for p in people if p.get("name"))
    return _rich_text(prop)


def get_meetings(date_str: str) -> list:
    """당일 회의록(전산팀 공용 DB) 조회 → [{title, time, attend, agenda}].
    조회 실패·미설정이면 빈 리스트(보고서에 [회의] 섹션 생략)."""
    if os.environ.get("REPORT_MEETINGS", "1") != "1":
        return []
    if not (NOTION_TOKEN and MEETING_DB):
        return []
    try:
        import requests
    except ImportError:
        return []

    headers = {
        "Authorization": f"Bearer {NOTION_TOKEN}",
        "Notion-Version": "2022-06-28",
        "Content-Type": "application/json",
    }
    # 일시가 날짜+시간이라 equals 대신 [당일 00:00, 다음날 00:00) 범위로 조회
    try:
        nxt = (datetime.date.fromisoformat(date_str)
               + datetime.timedelta(days=1)).isoformat()
    except Exception:
        return []

    try:
        r = requests.post(
            f"https://api.notion.com/v1/databases/{MEETING_DB}/query",
            headers=headers,
            json={"filter": {"and": [
                {"property": MEET_PROP_DATE, "date": {"on_or_after": date_str}},
                {"property": MEET_PROP_DATE, "date": {"before": nxt}},
            ]}, "page_size": 50},
            timeout=20)
        r.raise_for_status()
    except Exception as exc:
        print(f"[경고] 회의록 조회 실패: {exc}", file=sys.stderr)
        return []

    out = []
    for pg in r.json().get("results", []):
        props = pg.get("properties", {})
        title = _title_text(props, MEET_PROP_TITLE)
        if not title:
            continue
        start = ((props.get(MEET_PROP_DATE) or {}).get("date") or {}).get("start", "")
        hhmm = ""
        if start and "T" in start:
            try:
                hhmm = datetime.datetime.fromisoformat(
                    start.replace("Z", "+00:00")).astimezone().strftime("%H:%M")
            except Exception:
                hhmm = ""
        out.append({
            "title":  title,
            "time":   hhmm,
            "attend": _multi_select_text(props.get(MEET_PROP_ATTEND)),
            "agenda": _rich_text(props.get(MEET_PROP_AGENDA)),
        })
    out.sort(key=lambda m: m["time"])
    return out


def kind_prefix(kind: str) -> str:
    """구분값 → 머리 이모지. '완료'/'✅ 완료' 어느 쪽이 와도 동작.
    노션 구분: 완료 / 진행 중 / 대기 / 예정 / 계획 / 이슈"""
    k = kind or ""
    for emo, kw in (("✅", "완료"), ("🔄", "진행"), ("⏸️", "대기"),
                    ("⏳", "예정"), ("📅", "계획"), ("⚠️", "이슈")):
        if emo in k or kw in k:
            return emo + " "
    return "· "


def _rollup_text(prop: dict) -> str:
    """Rollup(프로젝트명) 값을 문자열로. 값이 없으면 빈 문자열."""
    if not prop:
        return ""
    roll = prop.get("rollup") or {}
    names = []
    for v in roll.get("array") or []:
        t = v.get("type")
        if t in ("title", "rich_text"):
            names.append(_plain(v.get(t)))
        elif t == "select":
            names.append((v.get("select") or {}).get("name", ""))
    return " · ".join(n for n in names if n)


def _notion_query(requests, headers, db_id, payload):
    url = f"https://api.notion.com/v1/databases/{db_id}/query"
    r = requests.post(url, headers=headers, json=payload, timeout=20)
    r.raise_for_status()
    rows = []
    for pg in r.json().get("results", []):
        props = pg.get("properties", {})
        rows.append({
            "id":    pg.get("id", ""),
            "area":  _select_text(props.get(PROP_AREA)) or "기타",
            "kind":  _select_text(props.get(PROP_KIND)),
            "title": _title_text(props, PROP_TITLE),
            "note":  _rich_text(props.get(PROP_NOTE)),
            "project": _rollup_text(props.get(PROP_PROJ)),
            "carried": False,
            "person": "",
            "details": [],
        })
    return [it for it in rows if it["title"]]


def _plain(rt_list) -> str:
    return "".join(t.get("plain_text", "") for t in (rt_list or [])).strip()


def _fetch_details(requests, headers, page_id: str, depth: int = 0,
                   section: str = "") -> list:
    """업무 페이지 '본문'을 읽어 (소제목, 들여쓰기, 내용) 목록으로.

    소제목을 버리지 않고 각 줄에 달아둔다. 어느 섹션에서 나온 줄인지 알아야
    보고서에 올릴 내용(조치·결과)과 뺄 내용(교훈·주의·남은 것)을 가릴 수 있다.
    """
    if not page_id or depth > 1:
        return []
    try:
        r = requests.get(
            f"https://api.notion.com/v1/blocks/{page_id}/children?page_size=100",
            headers=headers, timeout=20)
        r.raise_for_status()
    except Exception:
        return []

    out = []
    for blk in r.json().get("results", []):
        t = blk.get("type")
        if t in ("bulleted_list_item", "numbered_list_item", "paragraph", "to_do"):
            text = _plain(blk.get(t, {}).get("rich_text"))
            if text:
                out.append((section, depth, text))
            if blk.get("has_children"):
                out.extend(_fetch_details(requests, headers, blk["id"],
                                          depth + 1, section))
        elif t in ("heading_1", "heading_2", "heading_3"):
            # 소제목 자체는 출력하지 않되, 이후 줄들이 어느 섹션인지 표시해 둔다.
            head = _plain(blk.get(t, {}).get("rich_text"))
            if head:
                section = head
    return out


SUMMARY_PROMPT = """너는 전산팀의 일일 업무보고를 쓴다. 읽는 사람은 보고를 받는 사람이다.
아래 업무 목록을 보고 각 업무를 불릿 2~4개로 요약하라.

규칙
- 결과와 영향 중심. 증상 → 원인 → 조치 → 결과 순으로 압축한다.
- 한 불릿은 45자 이내, 명사형으로 끝낸다(마침표 없음).
- 작업 과정, 시행착오, 파일명·함수명·정규식 같은 구현 세부, 내부 교훈은 빼라.
- 수치는 살린다(예: 오류 10건 → 1건).
- 요청자·작업자가 있으면 마지막 불릿에 "요청자 OOO" 또는 "작업자 OOO"로 넣는다.
- 원문에 없는 내용을 지어내지 마라. 근거가 부족하면 불릿 수를 줄여라.

특이사항(highlights)은 진행 중·대기·이슈 업무의 다음 단계를 3줄 이내로 쓴다.

반드시 아래 JSON만 출력하라. 설명·코드펜스 금지.
{"items": {"<번호>": ["불릿", "불릿"]}, "highlights": ["줄", "줄"]}"""


def _summary_key(it) -> str:
    body = "\n".join(f"{s}|{d}|{t}" for s, d, t in _iter_details(it.get("details")))
    raw = f"{it.get('title','')}\x1f{it.get('note','')}\x1f{body}"
    return hashlib.sha1(raw.encode("utf-8", "ignore")).hexdigest()


def _cache_load() -> dict:
    try:
        with open(SUMMARY_CACHE, encoding="utf-8") as fp:
            return json.load(fp)
    except Exception:
        return {}


def _cache_save(cache: dict):
    try:
        items = list(cache.items())[-500:]        # 최근 500건만 유지
        with open(SUMMARY_CACHE, "w", encoding="utf-8") as fp:
            json.dump(dict(items), fp, ensure_ascii=False)
    except Exception:
        pass


def _slog(msg: str):
    """요약 관련 기록을 파일로 남긴다(봇이 창 없이 돌아 콘솔을 볼 수 없으므로)."""
    line = f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(f"[요약] {msg}", file=sys.stderr)
    try:
        with open(SUMMARY_CACHE + ".log", "a", encoding="utf-8") as fp:
            fp.write(line + "\n")
    except Exception:
        pass


def _summarize(requests, items) -> list:
    """업무별 요약 불릿을 it['summary']에 채우고 특이사항 목록을 반환.
    키가 없거나 호출이 실패하면 아무것도 하지 않는다(규칙 기반으로 자동 대체)."""
    if not items:
        return []
    if not SUMMARIZE:
        _slog("건너뜀 — REPORT_SUMMARIZE 값이 1이 아님")
        return []
    if not ANTHROPIC_KEY:
        _slog("건너뜀 — ANTHROPIC_API_KEY 비어 있음")
        return []
    _slog(f"시작 — 업무 {len(items)}건, 모델 {SUMMARY_MODEL}")

    cache = _cache_load()
    todo = []
    for idx, it in enumerate(items):
        key = _summary_key(it)
        it["_skey"] = key
        hit = cache.get(key)
        if hit:
            it["summary"] = hit
        else:
            todo.append((idx, it))

    payload_items = []
    for idx, it in todo:
        body = [f"[{s}] {t}" if s else t
                for s, d, t in _iter_details(it.get("details")) if d == 0][:25]
        payload_items.append({
            "번호": idx, "제목": it.get("title", ""), "구분": it.get("kind", ""),
            "영역": it.get("area", ""), "프로젝트": it.get("project", ""),
            "비고": it.get("note", ""), "본문": body,
        })

    # 특이사항은 진행 중·대기·이슈 전체를 근거로 삼는다(요약 캐시 여부와 무관)
    ctx = [{"제목": it.get("title", ""), "구분": it.get("kind", ""),
            "비고": _fit(it.get("note", ""), 120)}
           for it in items
           if any(k in (it.get("kind") or "") for k in ("진행", "대기", "이슈"))]

    if not payload_items and not ctx:
        return []

    body = {
        "model": SUMMARY_MODEL,
        "max_tokens": 2000,
        "system": SUMMARY_PROMPT,
        "messages": [{"role": "user", "content": json.dumps(
            {"업무": payload_items, "특이사항_근거": ctx},
            ensure_ascii=False)}],
    }
    try:
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": ANTHROPIC_KEY,
                     "anthropic-version": "2023-06-01",
                     "content-type": "application/json"},
            json=body, timeout=90)
        r.raise_for_status()
        text = "".join(b.get("text", "") for b in r.json().get("content", [])
                       if b.get("type") == "text").strip()
        text = text.strip("`").replace("json\n", "", 1)
        data = json.loads(text[text.find("{"):text.rfind("}") + 1])
    except Exception as exc:
        _slog(f"실패 — 규칙 기반으로 대체합니다: {exc}")
        return []

    got = data.get("items") or {}
    for idx, it in todo:
        lines = got.get(str(idx)) or got.get(idx) or []
        lines = [str(x).strip() for x in lines if str(x).strip()][:4]
        if lines:
            it["summary"] = lines
            cache[it["_skey"]] = lines
    _cache_save(cache)
    _slog(f"완료 — 새로 요약 {sum(1 for _, it in todo if it.get('summary'))}건 "
          f"/ 캐시 재사용 {len(items) - len(todo)}건")

    return [str(x).strip() for x in (data.get("highlights") or []) if str(x).strip()][:3]


def get_work_items(date_str: str):
    """3명(담당자별 DB) 업무를 합쳐 반환. 미연동이면 None.
    프로젝트 영역(PROJECT_AREAS)은 당일 항목이 없으면 최신 진행분을 '이어서'로 표시(첫 번째 DB 기준)."""
    if not NOTION_TOKEN:
        return None
    try:
        import requests
    except ImportError:
        print("[경고] requests 미설치 — 업무 연동 건너뜀 (pip install requests)", file=sys.stderr)
        return None

    headers = {
        "Authorization": f"Bearer {NOTION_TOKEN}",
        "Notion-Version": "2022-06-28",
        "Content-Type": "application/json",
    }

    dbs = _work_dbs()
    items = []

    # 1) 담당자별 당일 업무 (3개 DB를 병렬 조회 — 순서는 dbs 순으로 유지)
    def _fetch_person(entry):
        person, dbid = entry
        try:
            rows = _notion_query(requests, headers, dbid, {
                "filter": {"property": PROP_DATE, "date": {"equals": date_str}},
                "page_size": 100,
            })
        except Exception as exc:
            print(f"[경고] {person or 'DB'} 업무 조회 실패: {exc}", file=sys.stderr)
            rows = []
        for it in rows:
            it["person"] = person
        return rows

    try:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=len(dbs)) as pool:
            for rows in pool.map(_fetch_person, dbs):
                items.extend(rows)
    except Exception:
        for entry in dbs:                          # 병렬 실패 시 순차 처리
            items.extend(_fetch_person(entry))

    # 2) 프로젝트 영역이 당일에 없으면 '진행 중'인 최신 건을 '이어서'로 표시(첫 번째 DB 기준)
    #    완료·대기·예정·이슈는 끌어오지 않음(과거 완료 건이 '진행중'으로 표시되던 버그 방지)
    primary_label, primary_db = dbs[0]
    present = {it["area"] for it in items}
    for area in PROJECT_AREAS:
        if area in present:
            continue
        try:
            recent = _notion_query(requests, headers, primary_db, {
                "filter": {"and": [
                    {"property": PROP_AREA, "select": {"equals": area}},
                    {"property": PROP_DATE, "date": {"on_or_before": date_str}},
                    {"property": PROP_KIND, "select": {"equals": "진행 중"}},
                ]},
                "sorts": [{"property": PROP_DATE, "direction": "descending"}],
                "page_size": 5,
            })
        except Exception:
            recent = []
        if not recent:
            continue
        pick = dict(recent[0])
        pick["carried"] = True
        pick["person"] = primary_label
        items.append(pick)

    # 3) 각 업무의 '본문'을 읽어 상세 줄로 채움 (REPORT_DETAILS=0 이면 생략)
    #    페이지마다 API 호출이 필요하므로 병렬로 처리한다(순차 대비 크게 빠름).
    if os.environ.get("REPORT_DETAILS", "1") == "1" and items:
        try:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=6) as pool:
                results = pool.map(
                    lambda it: _fetch_details(requests, headers, it.get("id", "")), items)
                for it, detail in zip(items, results):
                    it["details"] = detail
        except Exception:
            for it in items:                       # 병렬 실패 시 순차 처리로 대체
                it["details"] = _fetch_details(requests, headers, it.get("id", ""))

    # 4) 결과 중심으로 다시 쓰기(AI 요약). 실패하면 규칙 기반 요약이 그대로 쓰인다.
    global _AI_HIGHLIGHTS
    _AI_HIGHLIGHTS = _summarize(requests, items)

    return items


# ───────────────────────── 보고서 본문 ─────────────────────────
def _detail_lines(details, max_lines, allow_nested, max_chars):
    """상세 줄을 요약 규칙에 맞게 다듬어 반환.
    max_lines : 업무당 최대 표시 줄 수 (0이면 상세 숨김)
    allow_nested : 중첩(하위의 하위) 줄 포함 여부
    max_chars : 한 줄 최대 글자 수(초과 시 말줄임)"""
    if not details or max_lines == 0:
        return []

    def _rank(sec):
        for i, key in enumerate(SECTION_PRIORITY):
            if key in sec:
                return i
        return len(SECTION_PRIORITY)      # 우선순위 밖은 뒤로

    picked = []
    for idx, (sec, indent, text) in enumerate(_iter_details(details)):
        if indent > 0 and not allow_nested:
            continue                      # 중첩 줄은 접기
        if _skip_section(sec):
            continue                      # 교훈·주의·남은 것 등은 보고서에서 제외
        picked.append((_rank(sec), idx, indent, text.strip()))

    picked.sort(key=lambda p: (p[0], p[1]))   # 섹션 우선순위 → 본문 순서

    out = []
    for _, _, indent, text in picked:
        text = _fit(text, max_chars)
        if not text:
            continue                      # 줄여도 말이 안 되면 통째로 뺀다(말줄임 금지)
        out.append(f"       {' ' * indent}· {text}")
        if len(out) >= max_lines:
            break
    return out


def _iter_details(details):
    """(섹션, 들여쓰기, 내용) 형태로 정규화. 예전 문자열 목록도 그대로 받는다."""
    for d in details or []:
        if isinstance(d, (tuple, list)) and len(d) == 3:
            yield d[0] or "", int(d[1] or 0), str(d[2] or "")
        else:
            line = str(d)
            yield "", len(line) - len(line.lstrip()), line


def _skip_section(sec: str) -> bool:
    return any(key in (sec or "") for key in SECTION_SKIP)


def _fit(text: str, max_chars: int) -> str:
    """길면 문장·구 경계에서 자른다. 경계를 못 찾으면 빈 문자열(= 줄 제외).
    말줄임표로 문장을 끊지 않는 것이 이 함수의 목적이다."""
    text = (text or "").strip()
    if not max_chars or len(text) <= max_chars:
        return text
    head = text[:max_chars]
    for sep in (". ", " — ", " · ", ", ", " ("):
        pos = head.rfind(sep)
        if pos >= max_chars // 2:
            return head[:pos].rstrip(" ,·—(")
    return ""


def _next_lines(item) -> list:
    """[특이사항]용 — 본문의 '다음/남은 것' 섹션에서 할 일 한 줄을 뽑는다."""
    for sec, indent, text in _iter_details(item.get("details")):
        if indent > 0:
            continue
        if any(key in (sec or "") for key in SECTION_NEXT):
            line = text.strip().lstrip("[]x ").strip()
            if line:
                return [line]
    return []


def _render(date_str, present, off, work_items,
            max_lines, allow_nested, max_chars, meetings=None) -> str:
    d = datetime.date.fromisoformat(date_str)
    L = []
    L.append(f"전산팀 일일 업무보고  |  {kdate(d)}")
    L.append("")
    # ── 근태 섹션: 현재 비활성화 ──────────────────────────────
    # 다시 켜려면 REPORT_USE_ATTENDANCE = True 또는 .bat 에
    # set "REPORT_USE_ATTENDANCE=1" 을 추가하세요.
    if USE_ATTENDANCE:
        L.append(f"[근태] 출근 {len(present)} · 휴무 {len(off)}")
        if present:
            L.append("  출근  " + ", ".join(present))
        if off:
            L.append("  휴무  " + ", ".join(off))
        L.append("")
    # ── 회의 섹션: 당일 「회의록」에 등록된 회의가 있을 때만 표시 ──
    if meetings:
        L.append("[회의]")
        for m in meetings:
            head = f"  ◆ {m['time']} {m['title']}" if m["time"] else f"  ◆ {m['title']}"
            L.append(head)
            if m.get("attend"):
                L.append(f"      · 참석(전산팀): {m['attend']}")
            if m.get("agenda"):
                L.append(f"      · 안건: {m['agenda']}")
        L.append("")
    L.append("[업무]")
    if work_items is None:
        L.append("  (직접 입력)")
    elif not work_items:
        L.append("  (해당일 업무 없음)")
    else:
        by_area, order = {}, []
        for it in work_items:
            key = it["area"]
            # 프로젝트는 프로젝트명별로 나눠 같은 건끼리 묶이게 한다
            if key in PROJECT_AREAS and it.get("project"):
                key = f"{key} — {it['project']}"
            if key not in by_area:
                by_area[key] = []
                order.append(key)
            by_area[key].append(it)
        # 영역 정렬: 프로젝트 먼저 → 알려진 운영영역 → 그 외 → 기타 맨 뒤
        proj_order = ["홈페이지 개편", "업무 자동화", "통합 관리 시스템"]
        ops_order = ["헬프데스크", "PC·장비 관리", "CRM", "ERP", "그룹웨어", "보안"]

        def _rank(a):
            base = a.split(" — ")[0]
            if base in PROJECT_AREAS:          # 프로젝트 묶음 먼저
                return (0, 0, a)
            if a in proj_order:
                return (0, proj_order.index(a), "")
            if a == "기타":
                return (9, 0, "")
            if a in ops_order:
                return (5, ops_order.index(a), "")
            return (6, 0, "")

        order.sort(key=_rank)
        show_note = os.environ.get("REPORT_SHOW_NOTE", "0") == "1"
        show_person = os.environ.get("REPORT_SHOW_PERSON", "0") == "1"
        for i, area in enumerate(order):
            if i > 0:
                L.append("")   # 대분류 사이 한 줄 띄우기
            base = area.split(" — ")[0]
            head = area if base in PROJECT_AREAS else (
                f"[프로젝트] {area}" if area in PROJECT_AREAS else area)
            L.append(f"  ◆ {head}")
            for it in by_area[area]:
                txt = it["title"]
                if show_person and it.get("person"):
                    txt += f"  — {it['person']}"
                if it.get("carried"):
                    txt += "  (진행중)"
                if show_note and it.get("note"):
                    txt += f"  ({it['note']})"
                L.append(f"    {kind_prefix(it['kind'])}{txt}")
                if it.get("summary") and max_lines:
                    for line in it["summary"][:max(max_lines, 2)]:
                        L.append(f"       · {line}")
                else:
                    L.extend(_detail_lines(it.get("details"),
                                           max_lines, allow_nested, max_chars))
    L.append("")
    L.append("[특이사항]")
    for line in _highlights(work_items):
        L.append(f"  · {line}")
    return "\n".join(L)


def _highlights(work_items, limit: int = 4) -> list:
    """진행 중·대기·이슈 건의 '다음 단계'를 모아 특이사항으로 올린다.
    본문에 '다음/남은 것' 섹션이 없으면 비고 한 줄을 대신 쓴다."""
    if not work_items:
        return []
    if _AI_HIGHLIGHTS:
        return _AI_HIGHLIGHTS[:limit]
    out, seen = [], set()
    rank = {"이슈": 0, "진행": 1, "대기": 2}

    def _key(it):
        for kw, r in rank.items():
            if kw in (it.get("kind") or ""):
                return r
        return 9

    for it in sorted(work_items, key=_key):
        if _key(it) == 9:                      # 완료·예정·계획은 특이사항에서 제외
            continue
        nxt = _next_lines(it)
        tail = nxt[0] if nxt else _fit(it.get("note") or "", 80)
        if not tail:
            continue
        line = f"{it['title']} — {tail}"
        if line in seen:
            continue
        seen.add(line)
        out.append(line)
        if len(out) >= limit:
            break
    return out


def build_report(date_str, total, present, off, work_items) -> str:
    """보고서 생성. 너무 길면 상세를 단계적으로 줄여 적정 길이에 맞춘다.

    요약 단계(위에서부터 시도, 길이를 넘으면 다음 단계로):
      1) 전체        : 업무당 최대 8줄, 중첩 포함
      2) 중첩 접기    : 업무당 최대 5줄, 상위 불릿만
      3) 핵심만      : 업무당 최대 3줄, 한 줄 90자
      4) 요점만      : 업무당 최대 1줄, 한 줄 70자
      5) 제목만      : 상세 숨김
    """
    limit = int(os.environ.get("REPORT_MAX_CHARS", "3200"))
    meetings = get_meetings(date_str)
    steps = [
        (int(os.environ.get("REPORT_DETAIL_MAX_LINES", "5")), True, 0),
        (5, False, 120),
        (3, False, 90),
        (1, False, 70),
        (0, False, 0),
    ]
    text = ""
    for i, (max_lines, nested, max_chars) in enumerate(steps):
        text = _render(date_str, present, off, work_items, max_lines, nested, max_chars,
                       meetings)
        if len(text) <= limit or i == len(steps) - 1:
            if i > 0 and work_items:
                print(f"      -> 본문이 길어 요약 단계 {i+1} 적용 ({len(text)}자)", flush=True)
            return text
    return text


# ───────────────────────── 메일 발송 ─────────────────────────
def send_mail(to: str, subject: str, body: str):
    if not (SMTP_USER and SMTP_PASS):
        raise RuntimeError("SMTP_USER / SMTP_PASS 환경변수가 설정되지 않았습니다.")
    if not to:
        raise RuntimeError("받는사람(To)이 비어 있습니다.")

    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = formataddr((MAIL_FROM_NAME, MAIL_FROM))   # From=인증계정이어야 함
    msg["To"] = to

    ctx = ssl.create_default_context()
    if SMTP_PORT == 465:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=ctx, timeout=30) as s:
            s.login(SMTP_USER, SMTP_PASS)
            s.send_message(msg)
    else:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30) as s:
            s.ehlo()
            s.starttls(context=ctx)
            s.ehlo()
            s.login(SMTP_USER, SMTP_PASS)
            s.send_message(msg)


# ───────────────────────── 검토 창 ─────────────────────────
def review_and_send(default_to, default_subject, body):
    try:
        import tkinter as tk
        from tkinter import messagebox, scrolledtext
    except Exception as exc:
        print("\n[오류] GUI(tkinter)를 불러올 수 없습니다:", exc, flush=True)
        print("→ 이 파이썬에 Tk 모듈이 빠져 있습니다. 아래에 보고서 본문을 출력합니다.\n", flush=True)
        print("=" * 64)
        print(body)
        print("=" * 64, flush=True)
        return

    root = tk.Tk()
    root.title("일일 업무보고 — 검토 후 발송")
    root.geometry("780x700")
    # 다른 창 뒤로 숨지 않도록 잠깐 맨 앞으로
    root.lift()
    root.attributes("-topmost", True)
    root.after(600, lambda: root.attributes("-topmost", False))

    frm = tk.Frame(root, padx=14, pady=12)
    frm.pack(fill="both", expand=True)

    tk.Label(frm, text="받는사람 (To)", anchor="w").pack(fill="x")
    e_to = tk.Entry(frm)
    e_to.insert(0, default_to)
    e_to.pack(fill="x", pady=(0, 8))

    tk.Label(frm, text="제목", anchor="w").pack(fill="x")
    e_subj = tk.Entry(frm)
    e_subj.insert(0, default_subject)
    e_subj.pack(fill="x", pady=(0, 8))

    tk.Label(frm, text="본문 (수정 가능)", anchor="w").pack(fill="x")
    txt = scrolledtext.ScrolledText(frm, wrap="word", font=("Malgun Gothic", 10), height=24)
    txt.insert("1.0", body)
    txt.pack(fill="both", expand=True, pady=(0, 10))
    txt.focus_set()

    bar = tk.Frame(frm)
    bar.pack(fill="x")
    note = tk.Label(bar, text="※ [발송]을 눌러야만 메일이 나갑니다.", fg="gray", anchor="w")
    note.pack(side="left")

    def do_send():
        to = e_to.get().strip()
        subject = e_subj.get().strip()
        content = txt.get("1.0", "end-1c")
        if not to:
            messagebox.showwarning("확인", "받는사람을 입력하세요.")
            return
        if not messagebox.askyesno("발송 확인", f"아래 주소로 발송할까요?\n\n  {to}"):
            return
        try:
            send_mail(to, subject, content)
        except Exception as exc:
            messagebox.showerror("발송 실패", str(exc))
            return
        messagebox.showinfo("발송 완료", f"{to} 로 발송되었습니다.")
        root.destroy()

    tk.Button(bar, text="발송", width=12, command=do_send,
              bg="#2d8cff", fg="white", activebackground="#1f6fe0").pack(side="right", padx=4)
    tk.Button(bar, text="취소", width=10, command=root.destroy).pack(side="right")

    root.mainloop()


# ───────────────────────── main ─────────────────────────
def main():
    if len(sys.argv) > 1:
        date_str = sys.argv[1]
        datetime.date.fromisoformat(date_str)  # 형식 검증
    else:
        date_str = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()

    errors = []
    total, present, off = 0, [], []
    if USE_ATTENDANCE:
        print(f"[1/3] 대상일 {date_str} — 네이버웍스 근태 조회 중...", flush=True)
        try:
            mod = load_server()
            total, present, off = get_attendance(mod, date_str)
            print(f"      -> 총 {total}명 / 출근 {len(present)}명 / 휴무 {len(off)}명", flush=True)
        except Exception as exc:
            traceback.print_exc()
            errors.append(f"근태 자동조회 실패: {exc}")
    else:
        print(f"[1/3] 대상일 {date_str} — 근태 기능 꺼짐(건너뜀)", flush=True)

    print("[2/3] Notion 업무 조회 중...", flush=True)
    try:
        work = get_work_items(date_str)
        if work is None:
            print("      -> 업무 연동 미설정 (검토창에서 직접 입력)", flush=True)
        else:
            # 휴무(연차 등 결근)인 사람의 업무는 제외 — 근태와 일치시킴.
            # (REPORT_INCLUDE_OFF=1 이면 휴무자 업무도 포함)
            if off and os.environ.get("REPORT_INCLUDE_OFF", "0") != "1":
                before = len(work)
                work = [it for it in work
                        if not _person_is_off(it.get("person", ""), off)]
                if len(work) < before:
                    print(f"      -> 휴무자 업무 {before - len(work)}건 제외", flush=True)
            print(f"      -> 업무 {len(work)}건", flush=True)
    except Exception as exc:
        traceback.print_exc()
        work = None
        errors.append(f"업무 자동조회 실패: {exc}")

    body = build_report(date_str, total, present, off, work)
    if errors:
        body = ("※ 일부 자동수집 실패 — 아래 내용을 직접 확인/보완 후 발송하세요:\n"
                + "\n".join("   · " + e for e in errors) + "\n\n" + body)

    subject = f"[전산팀] 일일업무보고 {date_str}"
    print("[3/3] 검토 창 띄우는 중... (창이 안 보이면 작업표시줄을 확인하세요)", flush=True)
    review_and_send(MAIL_TO, subject, body)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        traceback.print_exc()
        print(f"\n[오류] {exc}", flush=True)
        try:
            input("\n엔터를 누르면 종료합니다...")
        except Exception:
            pass