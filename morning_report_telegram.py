#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
전산팀 일일 업무보고 — 텔레그램 그룹 승인 + 예약 발송 봇 (상시 실행형)

흐름
  · 매일 19:00  → 그날(당일) 보고서 초안을 텔레그램 그룹방으로 전송
  · 아무 때나   → 전산팀 누구든 [수정]으로 고치고 [승인]을 누름
  · 다음날 09:00 → 승인된 내용이 보고 받는 사람에게 자동 메일 발송

  예) 7/9 19:00 검토 요청 → 7/9 21:00 누군가 수정 후 승인 → 7/10 09:00 자동 발송

  ※ 09:00 전까지 승인이 없으면 발송되지 않습니다(그룹방에 안내).
  ※ 승인 예약은 파일에 저장되므로 PC가 재부팅돼도 유지됩니다.
  ※ 09:00 이후에 늦게 승인하면 즉시 발송됩니다.

버튼
  [✅ 승인]  → 다음날 09:00 발송 예약 (누가 승인했는지 그룹에 표시)
  [✏️ 수정]  → 새 본문 전체를 그룹에 보내면 교체 → 다시 [✅ 승인]
  [❌ 취소]  → 그날 보고 발송 안 함

명령어 (그룹방에서)
  /report              지금 즉시 오늘자 초안 다시 만들기
  /report 2026-07-09   해당 날짜로 초안 만들기
  /status              대기 중인 초안 / 예약된 발송 상태
  /cancel              대기 초안 + 예약 발송 모두 취소
  /sendnow             예약을 기다리지 않고 지금 즉시 발송
  /id                  이 방의 chat_id 확인 (최초 설정용)

필요 환경변수
  TELEGRAM_BOT_TOKEN : @BotFather 에서 받은 토큰
  TELEGRAM_CHAT_ID   : 그룹방 chat_id (보통 -100... 으로 시작). /id 로 확인.
  DRAFT_TIME         : 초안(검토요청) 시각      기본 "19:00"
  MAIL_TIME          : 승인분 메일 발송 시각    기본 "09:00"
  REPORT_TARGET      : "today"(기본) | "yesterday"   ← 19시엔 당일 보고이므로 today
  그 외 SMTP_*, MAIL_TO, NOTION_TOKEN, NW_* 는 morning_report.py 와 동일

실행
  python morning_report_telegram.py          # 상시 실행
  python morning_report_telegram.py --now    # 시작 즉시 초안 1회 전송(테스트)

주의
  · morning_report.py 와 같은 폴더에 두세요(함수 재사용).
  · GUI 창이 없으므로 작업 스케줄러 "로그온 여부에 관계없이 실행" 가능.
"""

import os
import sys
import json
import time
import html
import datetime
import argparse
import traceback
import importlib.util
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent

# ── .env 자동 로드 (같은 폴더의 .env). 이미 설정된 환경변수가 우선 ──
try:
    from env_loader import load_env
    load_env()
except Exception:
    pass


# ── 로그 파일 기록 (작업 스케줄러 '숨김' 실행이라 콘솔을 볼 수 없으므로) ──
class _Tee:
    """화면과 파일에 동시에 출력. 파일에는 타임스탬프를 붙인다."""
    def __init__(self, stream, fh):
        self.stream, self.fh = stream, fh
        self._newline = True

    def write(self, s):
        try:
            self.stream.write(s)
        except Exception:
            pass
        try:
            for line in s.splitlines(keepends=True):
                if self._newline and line.strip():
                    ts = datetime.datetime.now().strftime("%m-%d %H:%M:%S")
                    self.fh.write(f"[{ts}] ")
                self.fh.write(line)
                self._newline = line.endswith("\n")
            self.fh.flush()
        except Exception:
            pass

    def flush(self):
        for f in (self.stream, self.fh):
            try:
                f.flush()
            except Exception:
                pass


def _init_log():
    if os.environ.get("BOT_LOG", "1") != "1":
        return
    try:
        path = SCRIPT_DIR / "report_bot.log"
        # 5MB 넘으면 새로 시작
        if path.exists() and path.stat().st_size > 5 * 1024 * 1024:
            path.rename(SCRIPT_DIR / "report_bot.log.old")
        fh = open(path, "a", encoding="utf-8")
        sys.stdout = _Tee(sys.stdout, fh)
        sys.stderr = _Tee(sys.stderr, fh)
    except Exception:
        pass


_init_log()

TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TG_CHAT = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
DRAFT_TIME = os.environ.get("DRAFT_TIME", "19:00").strip()
MAIL_TIME = os.environ.get("MAIL_TIME", "09:00").strip()
TARGET = os.environ.get("REPORT_TARGET", "today").strip().lower()

# ── 접근 제한(외부인 차단) ──────────────────────────────
# ALLOWED_CHAT_IDS : 봇이 응답할 방. 비우면 TELEGRAM_CHAT_ID 만 허용.
#                    (단, /id 는 chat_id 확인용이라 어디서든 동작 — 아래 참고)
# ALLOWED_USER_IDS : 버튼/명령을 쓸 수 있는 사람의 텔레그램 user id (쉼표 구분).
#                    비우면 '허용된 방 안의 사람'은 모두 허용.
ALLOWED_CHAT_IDS = {s.strip() for s in os.environ.get("ALLOWED_CHAT_IDS", "").split(",") if s.strip()}
if TG_CHAT:
    ALLOWED_CHAT_IDS.add(TG_CHAT)
ALLOWED_USER_IDS = {s.strip() for s in os.environ.get("ALLOWED_USER_IDS", "").split(",") if s.strip()}
# /id 를 아무 방에서나 허용할지 (최초 설정 후 0 으로 두면 완전 차단)
ALLOW_ID_CMD = os.environ.get("ALLOW_ID_CMD", "1") == "1"

API = f"https://api.telegram.org/bot{TG_TOKEN}"

STATE_FILE = SCRIPT_DIR / ".report_state.json"

# 상태(파일 저장 — 재부팅해도 유지)
#   pending  : {"date","subject","body","await_edit"}       검토 대기 중인 초안
#   approved : {"date","subject","body","send_at","by"}     발송 예약된 승인분
#   last_draft_date : 초안 중복 전송 방지
STATE = {"pending": None, "approved": None, "last_draft_date": None, "last_warn_date": None}


def load_state():
    global STATE
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        for k in ("pending", "approved", "last_draft_date", "last_warn_date"):
            data.setdefault(k, None)
        STATE = data
    except Exception:
        pass


def save_state():
    try:
        STATE_FILE.write_text(json.dumps(STATE, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as exc:
        print(f"[경고] 상태 저장 실패: {exc}", file=sys.stderr)


# ───────── morning_report.py 재사용 ─────────
_MR_CACHE = None


def load_report_module(reload: bool = False):
    """morning_report.py 를 1회만 로드해 캐시. (매번 exec_module 하면
    .env 재파싱 등 불필요한 비용이 발생)"""
    global _MR_CACHE
    if _MR_CACHE is not None and not reload:
        return _MR_CACHE
    path = SCRIPT_DIR / "morning_report.py"
    if not path.exists():
        raise FileNotFoundError(f"morning_report.py 를 찾을 수 없습니다: {path}")
    spec = importlib.util.spec_from_file_location("morning_report", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _MR_CACHE = mod
    return mod


def build_draft(date_str: str):
    mr = load_report_module()
    errors = []
    total, present, off = 0, [], []
    # 근태 기능은 morning_report.USE_ATTENDANCE 스위치를 따릅니다(현재 꺼짐).
    if getattr(mr, "USE_ATTENDANCE", False):
        try:
            srv = mr.load_server()
            total, present, off = mr.get_attendance(srv, date_str)
        except Exception as exc:
            errors.append(f"근태 자동조회 실패: {exc}")

    try:
        work = mr.get_work_items(date_str)
        if work is not None and off and os.environ.get("REPORT_INCLUDE_OFF", "0") != "1":
            work = [it for it in work if not mr._person_is_off(it.get("person", ""), off)]
    except Exception as exc:
        work = None
        errors.append(f"업무 자동조회 실패: {exc}")

    body = mr.build_report(date_str, total, present, off, work)
    if errors:
        body = ("※ 일부 자동수집 실패 — 확인 후 승인하세요:\n"
                + "\n".join("   · " + e for e in errors) + "\n\n" + body)
    return f"[전산팀] 일일업무보고 {date_str}", body


def send_mail_now(subject: str, body: str) -> str:
    mr = load_report_module()
    to = os.environ.get("MAIL_TO", "").strip() or mr.MAIL_TO
    mr.send_mail(to, subject, body)
    return to


# ───────── 텔레그램 ─────────
TG_LIMIT = 4096          # 텔레그램 메시지 최대 길이
CHUNK = 3500             # 안전 여유를 둔 분할 크기


def tg(method: str, **params):
    """실패 시 {'ok': False, 'error': ...} 를 돌려준다(조용히 넘어가지 않음)."""
    import requests
    try:
        r = requests.post(f"{API}/{method}", json=params, timeout=30)
        if r.status_code >= 300:
            msg = r.text[:300]
            print(f"[경고] telegram {method}: {r.status_code} {msg}", file=sys.stderr, flush=True)
            return {"ok": False, "error": f"{r.status_code} {msg}"}
        return r.json() if r.content else {"ok": True}
    except Exception as exc:
        print(f"[경고] telegram {method} 예외: {exc}", file=sys.stderr, flush=True)
        return {"ok": False, "error": str(exc)}


def _split(text: str, size: int = CHUNK):
    """줄 단위로 잘라 size 이하 조각들로."""
    if len(text) <= size:
        return [text]
    parts, cur = [], ""
    for line in text.split("\n"):
        while len(line) > size:                 # 한 줄이 너무 길면 강제 절단
            parts.append(line[:size])
            line = line[size:]
        if len(cur) + len(line) + 1 > size:
            parts.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        parts.append(cur)
    return parts


def tg_send(chat_id, text: str, parse_mode=None, reply_markup=None) -> bool:
    """긴 메시지를 자동 분할해 전송. 버튼은 마지막 조각에만 붙인다.
    HTML 파싱 오류(400)면 서식 없이 재시도한다. 성공 여부 반환."""
    chunks = _split(text)
    ok = True
    for i, part in enumerate(chunks):
        last = (i == len(chunks) - 1)
        kw = {"chat_id": str(chat_id), "text": part}
        if parse_mode:
            kw["parse_mode"] = parse_mode
        if last and reply_markup:
            kw["reply_markup"] = reply_markup
        res = tg("sendMessage", **kw)
        if res.get("ok") is False:
            err = res.get("error", "")
            # HTML 서식 문제로 실패하면 서식 없이 한 번 더
            if parse_mode and ("parse" in err.lower() or "entity" in err.lower()):
                kw.pop("parse_mode", None)
                res = tg("sendMessage", **kw)
            if res.get("ok") is False:
                print(f"[오류] 메시지 전송 실패({i+1}/{len(chunks)}): {res.get('error')}",
                      file=sys.stderr, flush=True)
                ok = False
    return ok


def kb():
    return {"inline_keyboard": [[
        {"text": "✅ 승인", "callback_data": "approve"},
        {"text": "✏️ 수정", "callback_data": "edit"},
        {"text": "❌ 취소", "callback_data": "cancel"},
    ]]}


def notify(text: str, chat_id=None):
    target = str(chat_id or TG_CHAT)
    if target:
        tg_send(target, text)


def _who(user: dict) -> str:
    name = ((user.get("last_name") or "") + (user.get("first_name") or "")).strip()
    return name or user.get("username") or str(user.get("id", "?"))


# ───────── 접근 제한 ─────────
def _chat_ok(chat_id) -> bool:
    """허용된 방인지. ALLOWED_CHAT_IDS 가 비어 있으면 아무 방도 허용하지 않음(안전)."""
    if not ALLOWED_CHAT_IDS:
        return False
    return str(chat_id) in ALLOWED_CHAT_IDS


def _user_ok(user: dict) -> bool:
    """허용된 사용자인지. ALLOWED_USER_IDS 가 비어 있으면 방 안의 누구나 허용."""
    if not ALLOWED_USER_IDS:
        return True
    return str(user.get("id", "")) in ALLOWED_USER_IDS


def _deny(chat_id, user: dict, what: str) -> None:
    reason = ""
    if not _chat_ok(chat_id):
        reason = (f"  ← 허용 방이 아님. .env 의 TELEGRAM_CHAT_ID 를 "
                  f"'{chat_id}' 로 맞추세요 (현재 허용: "
                  f"{', '.join(sorted(ALLOWED_CHAT_IDS)) or '없음'})")
    elif not _user_ok(user):
        reason = f"  ← 허용 사용자가 아님 (ALLOWED_USER_IDS)"
    print(f"[차단] {what}: chat={chat_id} user={user.get('id')}({_who(user)}){reason}", flush=True)


def post_draft(date_str: str, chat_id=None):
    chat = str(chat_id or TG_CHAT)
    subject, body = build_draft(date_str)
    STATE["pending"] = {"date": date_str, "subject": subject, "body": body, "await_edit": False}
    save_state()
    send_at = mail_datetime_for(date_str).strftime("%m/%d %H:%M")
    text = (f"📋 <b>{html.escape(subject)}</b>\n"
            f"<pre>{html.escape(body)}</pre>\n"
            f"승인하면 <b>{send_at}</b>에 자동 발송됩니다.")
    print(f"[초안] {date_str} 길이 {len(text)}자", flush=True)
    ok = tg_send(chat, text, parse_mode="HTML", reply_markup=kb())
    if not ok:
        # 서식/길이 문제로 실패 → 서식 없이 순수 텍스트로 재시도
        plain = f"[전산팀] 일일업무보고 {date_str}\n\n{body}\n\n승인하면 {send_at}에 자동 발송됩니다."
        ok = tg_send(chat, plain, reply_markup=kb())
    if ok:
        print(f"[초안 전송] {date_str}", flush=True)
    else:
        print(f"[오류] 초안 전송 실패 {date_str}", file=sys.stderr, flush=True)
        tg_send(chat, f"⚠️ {date_str} 초안 전송에 실패했습니다. 로그(report_bot.log)를 확인하세요.")


# ───────── 시각 계산 ─────────
def _hhmm(s: str, default=(19, 0)):
    try:
        hh, mm = [int(x) for x in s.split(":")]
        return hh, mm
    except Exception:
        return default


def target_date() -> datetime.date:
    today = datetime.date.today()
    return today - datetime.timedelta(days=1) if TARGET == "yesterday" else today


def mail_datetime_for(report_date_str: str) -> datetime.datetime:
    """보고일 기준 '다음날 MAIL_TIME'."""
    d = datetime.date.fromisoformat(report_date_str) + datetime.timedelta(days=1)
    hh, mm = _hhmm(MAIL_TIME, (9, 0))
    return datetime.datetime.combine(d, datetime.time(hh, mm))


def due(now: datetime.datetime, hhmm: str) -> bool:
    """[구버전 호환] 정확히 그 분(minute)인지."""
    hh, mm = _hhmm(hhmm)
    return now.hour == hh and now.minute == mm


def passed(now: datetime.datetime, hhmm: str) -> bool:
    """오늘의 지정 시각을 지났는지.
    폴링 간격(최대 40초 + 오류 시 5초)이 1분을 넘겨 해당 '분'을 건너뛰어도
    누락되지 않도록, '정확히 그 분'이 아니라 '그 시각 이후'로 판정한다.
    중복 실행은 호출부의 날짜 가드(last_draft_date 등)로 막는다."""
    hh, mm = _hhmm(hhmm)
    return now >= now.replace(hour=hh, minute=mm, second=0, microsecond=0)


# ───────── 콜백(버튼) 처리 ─────────
def handle_callback(cbq):
    data = cbq.get("data")
    chat = cbq["message"]["chat"]["id"]
    cbid = cbq["id"]
    user = cbq.get("from", {})
    who = _who(user)

    # 허용되지 않은 방/사람은 무시
    if not _chat_ok(chat):
        tg("answerCallbackQuery", callback_query_id=cbid, text="권한이 없습니다.")
        _deny(chat, user, "callback(방)")
        return
    if not _user_ok(user):
        tg("answerCallbackQuery", callback_query_id=cbid, text="승인 권한이 없습니다.")
        _deny(chat, user, "callback(사용자)")
        return

    p = STATE.get("pending")

    if not p:
        tg("answerCallbackQuery", callback_query_id=cbid, text="대기 중인 초안이 없습니다.")
        return

    if data == "approve":
        send_at = mail_datetime_for(p["date"])
        STATE["approved"] = {
            "date": p["date"], "subject": p["subject"], "body": p["body"],
            "send_at": send_at.isoformat(timespec="minutes"), "by": who,
        }
        STATE["pending"] = None
        save_state()
        tg("answerCallbackQuery", callback_query_id=cbid, text="승인 완료")
        late = datetime.datetime.now() >= send_at
        when = "곧 (예약 시각 경과 — 즉시 발송)" if late else send_at.strftime("%Y-%m-%d %H:%M")
        notify(f"✅ {who} 님이 승인했습니다.\n"
               f"📨 {when} 에 자동 발송됩니다.\n"
               f"(즉시 발송 /sendnow · 취소 /cancel)", chat)
        print(f"[승인] {p['date']} by {who} → {send_at}", flush=True)

    elif data == "edit":
        p["await_edit"] = True
        save_state()
        tg("answerCallbackQuery", callback_query_id=cbid, text="수정 모드")
        notify(f"✏️ {who} 님이 수정 모드로 전환했습니다.\n"
               f"새 본문 전체를 이 방에 보내주세요. (취소: /cancel)", chat)

    elif data == "cancel":
        d = p["date"]
        STATE["pending"] = None
        save_state()
        tg("answerCallbackQuery", callback_query_id=cbid, text="취소됨")
        notify(f"❌ {who} 님이 {d} 보고 발송을 취소했습니다.", chat)


# ───────── 메시지 처리 ─────────
def handle_message(msg):
    chat = msg["chat"]["id"]
    text = (msg.get("text") or "").strip()
    if not text:
        return
    user = msg.get("from", {})
    who = _who(user)
    cmd = text.split()[0].split("@")[0].lower()   # 그룹에선 /report@봇이름 형태

    # /id : 최초 설정용. ALLOW_ID_CMD=0 이면 허용된 방에서만 동작.
    if cmd == "/id":
        if ALLOW_ID_CMD or _chat_ok(chat):
            ctype = msg["chat"].get("type", "?")     # private / group / supergroup / channel
            title = msg["chat"].get("title", "")
            kind = {"private": "개인 DM ❌ (그룹이 아닙니다)",
                    "group": "그룹 ✅",
                    "supergroup": "그룹 ✅",
                    "channel": "채널 ⚠️ (그룹으로 만드세요)"}.get(ctype, ctype)
            extra = ("\n⚠️ 여기는 봇과의 1:1 대화입니다. "
                     "그룹을 만들어 봇을 초대한 뒤, <b>그 그룹에서</b> /id 를 보내세요."
                     if ctype == "private" else "")
            tg("sendMessage", chat_id=chat,
               text=(f"종류: {kind}\n"
                     + (f"방 이름: {html.escape(title)}\n" if title else "")
                     + f"chat_id: <code>{chat}</code>\n"
                     f"내 user_id: <code>{user.get('id')}</code>{extra}"),
               parse_mode="HTML")
        else:
            _deny(chat, user, "/id")
        return

    # 그 외 모든 명령/메시지는 허용된 방 + 허용된 사람만
    if not _chat_ok(chat):
        _deny(chat, user, f"message {cmd}")
        return
    if not _user_ok(user):
        notify("권한이 없습니다.", chat)
        _deny(chat, user, f"message {cmd}")
        return

    if cmd == "/status":
        lines = []
        p, a = STATE.get("pending"), STATE.get("approved")
        if p:
            lines.append(f"📝 검토 대기: {p['date']}" + ("  (수정 대기 중)" if p["await_edit"] else ""))
        if a:
            lines.append(f"📨 발송 예약: {a['date']} → {a['send_at']}  (승인: {a['by']})")
        notify("\n".join(lines) if lines else "대기/예약된 항목이 없습니다.", chat)
        return

    if cmd == "/cancel":
        had = bool(STATE.get("pending") or STATE.get("approved"))
        STATE["pending"] = None
        STATE["approved"] = None
        save_state()
        notify(f"{who} 님이 대기/예약을 모두 취소했습니다." if had else "취소할 항목이 없습니다.", chat)
        return

    if cmd == "/sendnow":
        a = STATE.get("approved")
        if not a:
            notify("예약된 승인분이 없습니다. 먼저 초안을 승인하세요.", chat)
            return
        try:
            to = send_mail_now(a["subject"], a["body"])
            STATE["approved"] = None
            save_state()
            notify(f"✅ 즉시 발송 완료 ({who})\n받는사람: {to}\n제목: {a['subject']}", chat)
        except Exception as exc:
            traceback.print_exc()
            notify(f"❌ 발송 실패: {exc}", chat)
        return

    if cmd == "/report":
        parts = text.split()
        if len(parts) > 1:
            try:
                datetime.date.fromisoformat(parts[1])
                date_str = parts[1]
            except ValueError:
                notify("날짜 형식은 YYYY-MM-DD 입니다.", chat)
                return
        else:
            date_str = target_date().isoformat()
        notify(f"⏳ {date_str} 초안을 만드는 중...", chat)
        try:
            post_draft(date_str, chat_id=chat)
        except Exception as exc:
            traceback.print_exc()
            notify(f"초안 생성 실패: {exc}", chat)
        return

    # 수정 모드: 명령이 아닌 일반 텍스트를 본문으로 교체
    p = STATE.get("pending")
    if p and p.get("await_edit") and not text.startswith("/"):
        p["body"] = text
        p["await_edit"] = False
        save_state()
        send_at = mail_datetime_for(p["date"]).strftime("%m/%d %H:%M")
        preview = (f"✏️ {html.escape(who)} 님의 수정본\n"
                   f"📋 <b>{html.escape(p['subject'])}</b>\n"
                   f"<pre>{html.escape(text)}</pre>\n"
                   f"승인하면 <b>{send_at}</b>에 자동 발송됩니다.")
        if not tg_send(chat, preview, parse_mode="HTML", reply_markup=kb()):
            tg_send(chat, f"✏️ {who} 님의 수정본\n\n{text}\n\n승인하면 {send_at}에 자동 발송됩니다.",
                    reply_markup=kb())


# ───────── 스케줄 처리 ─────────
def process_schedule(now: datetime.datetime):
    # 1) 초안 시각 경과 → 검토 요청 (하루 1회, 날짜 가드로 중복 방지)
    d = target_date().isoformat()
    if TG_CHAT and passed(now, DRAFT_TIME) and STATE.get("last_draft_date") != d:
        STATE["last_draft_date"] = d
        save_state()
        try:
            post_draft(d)
        except Exception as exc:
            traceback.print_exc()
            notify(f"초안 생성 실패: {exc}")

    # 2) 예약 시각 도달 → 메일 발송 (늦게 승인한 경우도 여기서 즉시 발송됨)
    a = STATE.get("approved")
    if a:
        try:
            send_at = datetime.datetime.fromisoformat(a["send_at"])
        except Exception:
            send_at = now
        if now >= send_at:
            try:
                to = send_mail_now(a["subject"], a["body"])
                notify(f"📨 자동 발송 완료\n받는사람: {to}\n제목: {a['subject']}\n(승인: {a['by']})")
                print(f"[자동 발송] {a['date']} -> {to}", flush=True)
                STATE["approved"] = None
                save_state()
            except Exception as exc:
                traceback.print_exc()
                notify(f"❌ 자동 발송 실패: {exc}\n(/sendnow 로 재시도하세요)")
                # 재시도 폭주 방지: 10분 뒤로 미룸
                STATE["approved"]["send_at"] = (
                    now + datetime.timedelta(minutes=10)).isoformat(timespec="minutes")
                save_state()

    # 3) 발송 시각이 지났는데 승인이 없으면 안내 (하루 1회)
    today = now.date().isoformat()
    if (TG_CHAT and passed(now, MAIL_TIME) and not STATE.get("approved")
            and STATE.get("last_warn_date") != today):
        p = STATE.get("pending")
        if p:
            STATE["last_warn_date"] = today
            save_state()
            notify(f"⚠️ {p['date']} 보고가 아직 승인되지 않아 발송하지 않았습니다.\n"
                   f"지금 승인하면 바로 발송됩니다.")


# ───────── main ─────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--now", action="store_true", help="시작 즉시 초안 1회 전송")
    args = ap.parse_args()

    if not TG_TOKEN:
        print("[오류] TELEGRAM_BOT_TOKEN 이 없습니다.", file=sys.stderr)
        envf = SCRIPT_DIR / ".env"
        if not envf.exists():
            print(f"  → .env 파일이 없습니다: {envf}", file=sys.stderr)
        else:
            keys = []
            for raw in envf.read_text(encoding="utf-8-sig").splitlines():
                line = raw.strip()
                if line and not line.startswith("#") and "=" in line:
                    keys.append(line.split("=", 1)[0].strip())
            print(f"  → .env 는 있습니다 ({envf})", file=sys.stderr)
            print(f"  → 읽은 키 {len(keys)}개: {', '.join(keys) or '(없음)'}", file=sys.stderr)
            if "TELEGRAM_BOT_TOKEN" not in keys:
                print("  → TELEGRAM_BOT_TOKEN 키가 없습니다. 오타이거나 앞에 # 이 붙어 있는지 확인하세요.",
                      file=sys.stderr)
            else:
                print("  → 키는 있으나 값이 비어 있습니다. 등호 뒤에 토큰을 붙여 쓰세요.", file=sys.stderr)
        sys.exit(1)

    load_state()
    me = tg("getMe").get("result", {})
    print(f"봇 시작: @{me.get('username','?')}", flush=True)
    print(f"  초안(검토요청) {DRAFT_TIME}  →  승인분 발송 다음날 {MAIL_TIME}", flush=True)
    print(f"  허용 방(chat_id): {', '.join(sorted(ALLOWED_CHAT_IDS)) or '(없음)'}", flush=True)
    print(f"  허용 사용자: {', '.join(sorted(ALLOWED_USER_IDS)) or '(방 안 누구나)'}", flush=True)
    if not TG_CHAT:
        print("[안내] TELEGRAM_CHAT_ID 가 비어 있습니다. 그룹방에서 /id 를 보내 확인하세요.", flush=True)
    a = STATE.get("approved")
    if a:
        print(f"  (복구) 예약 발송 대기: {a['date']} → {a['send_at']}", flush=True)

    if args.now and TG_CHAT:
        try:
            post_draft(target_date().isoformat())
            STATE["last_draft_date"] = target_date().isoformat()
            save_state()
        except Exception:
            traceback.print_exc()

    offset = None
    while True:
        try:
            process_schedule(datetime.datetime.now())
        except Exception:
            traceback.print_exc()

        try:
            import requests
            params = {"timeout": 30}
            if offset is not None:
                params["offset"] = offset
            r = requests.get(f"{API}/getUpdates", params=params, timeout=40)
            for upd in r.json().get("result", []):
                offset = upd["update_id"] + 1
                try:
                    if "callback_query" in upd:
                        handle_callback(upd["callback_query"])
                    elif "message" in upd:
                        handle_message(upd["message"])
                except Exception:
                    traceback.print_exc()
        except Exception as exc:
            print(f"[경고] polling 오류: {exc}", file=sys.stderr)
            time.sleep(5)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n봇을 종료합니다.")