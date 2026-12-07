# 전산팀 업무 자동화

전산팀(담당자 3명)의 일일 업무보고 자동화.
Notion의 개인 업무 DB를 읽어 보고서를 만들고, 텔레그램 그룹 승인을 거쳐 메일로 발송한다.

---

## 구성

| 파일 | 역할 |
|---|---|
| `.env` | **모든 토큰·설정을 여기 한 곳에서 관리** (절대 공유 금지) |
| `env_loader.py` | `.env`를 읽어 환경변수로 올림 (외부 패키지 불필요) |
| `morning_report.py` | 보고서 생성 엔진 + Tkinter 검토창 발송 (백업 경로) |
| `morning_report_telegram.py` | **주 사용** — 텔레그램 그룹 승인 + 예약 발송 봇 |
| `naverworks_mcp_server.py` | (이 저장소에 없음) 근태 기능을 켤 때만 필요한 근태 조회 모듈 |
| `run_*.bat` | 실행 스크립트 (설정은 전부 `.env`에 있으므로 수정 불필요) |

> `morning_report_telegram.py`는 `morning_report.py`의 함수를 그대로 재사용한다.
> 따라서 보고서 형식을 바꾸려면 `morning_report.py` 한 곳만 고치면 된다.

---

## 1. 일일 업무보고 (주 사용: 텔레그램)

### 흐름

```
매일 19:00   →  당일 보고서 초안을 텔레그램 그룹방으로 전송
아무 때나    →  전산팀 누구든 [수정]으로 고치고 [승인]
다음날 09:00 →  승인된 내용이 보고 받는 사람에게 자동 메일 발송
```

- 09:00까지 승인이 없으면 발송하지 않고 그룹방에 안내한다.
- 09:00이 지난 뒤 늦게 승인하면 즉시 발송된다.
- 승인 예약은 `.report_state.json`에 저장되므로 PC를 재부팅해도 유지된다.

### 실행

```bat
run_morning_report_telegram.bat
```

이 창을 닫으면 봇이 꺼진다. 항상 켜두려면 작업 스케줄러에
"컴퓨터 시작 시" + "사용자의 로그온 여부에 관계없이 실행" + "숨김"으로 등록한다.
(GUI가 없으므로 로그온 없이 실행해도 된다. `.bat` 끝의 `pause`는 지울 것)

### 그룹방 명령어

| 명령 | 설명 |
|---|---|
| `/report` | 지금 즉시 오늘자 초안 만들기 |
| `/report 2026-07-08` | 해당 날짜로 초안 만들기 |
| `/status` | 대기 중인 초안 / 예약된 발송 확인 |
| `/cancel` | 대기 초안 + 예약 발송 모두 취소 |
| `/sendnow` | 예약을 기다리지 않고 지금 발송 |
| `/id` | 이 방의 chat_id와 내 user_id 확인 (최초 설정용) |

### 최초 설정

1. 텔레그램 **@BotFather** → `/newbot` → 토큰 발급
   - username은 **영문·숫자·밑줄만**, `bot`으로 끝나야 함 (점 사용 불가)
2. **@BotFather → `/setprivacy` → Disable**
   - 안 하면 봇이 그룹 메시지를 못 읽어 **[수정] 기능이 작동하지 않는다**
3. 텔레그램 그룹 생성 → 팀원 + 봇 초대
4. `.env`에 `TELEGRAM_BOT_TOKEN` 입력 후 `.bat` 실행
5. 그룹방에서 `/id` → 나온 값(`-100...`)을 `.env`의 `TELEGRAM_CHAT_ID`에 입력 → 재실행
6. 설정이 끝나면 `.env`의 `ALLOW_ID_CMD=0`으로 변경

### 백업 경로 (Tkinter 검토창)

텔레그램이 안 될 때 수동 발송:

```bat
run_morning_report.bat
run_morning_report.bat 2026-07-08    :: 날짜 지정
```

검토창이 떠야 하므로, 스케줄러에 등록한다면 **"사용자가 로그온할 때만 실행"** 이어야 한다.

---

## 2. 보고서 형식

```
전산팀 일일 업무보고  |  2026-07-08 (수)

[업무]
  ◆ 헬프데스크
    ✅ 회계팀 프린터 스풀러 오류 해결
       · 스풀러 재시작 후 대기 문서 12건 정상 출력
    🔄 신규 입사자 계정 발급
       · 그룹웨어·메일 계정 3건 발급 완료, 권한 설정 진행 중

  ◆ CRM
    ✅ 월간 고객 문의 통계 추출
       · 문의 1,240건 / 처리 완료 1,198건 (96.6%)

  ◆ 기타
    ✅ 회의실 무선 AP 교체

[특이사항]
```

텔레그램 그룹방에 올라오는 초안 예시(가짜 데이터):

![초안 예시](docs/example_telegram_draft.png)

### 데이터 출처

- **업무 목록** — 3명의 개인 Notion DB에서 `날짜 = 당일`인 행을 모두 가져온다.
- **상세(`· ` 하위 줄)** — **그 업무 행의 Notion 페이지 본문**을 읽어 온다.
  → 상세 내용은 '비고'가 아니라 **본문에 불릿으로** 적을 것. 자동으로 보고서에 딸려 온다.
- **구분 이모지** — ✅ 완료 / 🔄 진행 중 / 📅 계획·예정 / ⚠️ 이슈
- **영역 순서** — 프로젝트 → 운영영역(헬프데스크·CRM·ERP 등) → 기타

### 프로젝트 "(진행중)" 표시

`PROJECT_AREAS`(기본: "프로젝트" 영역)에
당일 항목이 없으면, 첫 번째 담당자 DB의 최신 진행분을 끌어와 `(진행중)`으로 표시한다.

---

## 3. 설정 (`.env`)

`.env.example`을 `.env`로 복사해 값을 채운다.
`.bat`에서 `set`으로 지정한 값이 있으면 그 값이 `.env`보다 우선한다.

확인:

```bat
python env_loader.py
```

불러온 변수 개수와 **마스킹된 토큰**이 출력된다.

### 주요 토글

| 키 | 기본 | 설명 |
|---|---|---|
| `REPORT_USE_ATTENDANCE` | `0` | **근태 기능 (현재 꺼짐).** 1로 켜면 네이버웍스 근태 조회 + `[근태]` 섹션 표시 |
| `REPORT_DETAILS` | `1` | 업무 아래 상세(페이지 본문) 표시 |
| `REPORT_SHOW_PERSON` | `0` | 항목마다 담당자 이름 표시 |
| `REPORT_SHOW_NOTE` | `0` | 비고 표시 |
| `REPORT_INCLUDE_OFF` | `0` | 휴무자 업무 포함 (근태 켠 경우에만 의미 있음) |

> **근태를 끄면 "휴무자 업무 자동 제외"도 함께 꺼진다.** 휴무자를 알 방법이 없기 때문.

---

## 4. Notion DB

| 이름 | ID |
|---|---|
| 담당A 업무 DB | `REPLACE_WITH_NOTION_DB_ID_A` |
| 담당B 업무 DB | `REPLACE_WITH_NOTION_DB_ID_B` |
| 담당C 업무 DB | `REPLACE_WITH_NOTION_DB_ID_C` |
| 회의록 DB | `REPLACE_WITH_NOTION_MEETING_DB_ID` |

세 DB 모두 `업무 내용(제목) / 영역 / 구분 / 날짜 / 비고` 속성을 쓴다.
DB 목록은 `morning_report.py`의 `DEFAULT_WORK_DBS`에 정의돼 있다.

**모든 DB가 사용하는 Notion 통합(Integration)에 공유돼 있어야 한다.**
안 읽히는 사람이 있으면 콘솔에 `[경고] OOO 업무 조회 실패`가 찍힌다.

---

## 5. 네이버웍스

### 근태 (현재 미사용)

`naverworks_mcp_server.py`가 Claude Desktop MCP 서버로 동작하며 근태 조회 함수를 제공한다.
`REPORT_USE_ATTENDANCE=1`로 켜면 보고서에도 근태가 들어간다.

판정 규칙:
- **통부재**(연차 등, 시간단위 아님) → 휴무 (출근 기록이 있어도)
- **시간단위 부재**(반차·반반차·오프) → 실제 근무했으면 출근
- 퇴근 기록 있음 → 출근(퇴근) / 출근만 → 근무중 / 없음 → 미출근

전산팀 userId:

```
담당A  REPLACE_WITH_NW_USER_ID_A
담당B  REPLACE_WITH_NW_USER_ID_B
담당C  REPLACE_WITH_NW_USER_ID_C
```

### 메일 발송

- SMTP: `smtp.worksmobile.com:587` (STARTTLS)
- **보내는 사람(From)은 반드시 인증 계정과 같아야 한다.**

### 봇 (Bot ID `REPLACE_WITH_NW_BOT_ID`)

- 추가 비용 없음 (코어 상품에 포함)
- 스코프: `bot`(메시지 발송) + `bot.message`(팀방)
- **외부 사용자(LINE/외부 네이버웍스)가 포함된 대화방에서는 사용 불가**

---

## 6. 도메인 인증 (권장)

발신 도메인(예: `example.com`)에 SPF 레코드가 없으면 Gmail이 스팸 처리할 수 있다.

담당자가 도메인 DNS에 추가할 항목:

| 유형 | 호스트 | 값 |
|---|---|---|
| TXT | `@` | `v=spf1 include:spf.worksmobile.com ~all` |
| TXT | (DKIM 호스트명) | 네이버웍스 Admin에서 발급 |
| TXT | `_dmarc` | `v=DMARC1; p=none; rua=mailto:관리자메일` |

- SPF는 도메인당 **1개만** 존재해야 한다. 기존 SPF가 있으면 `include:`만 합칠 것.
- DKIM: Admin(https://admin.worksmobile.com) → 서비스 → 메일 → 메일 인증(DKIM) → 셀렉터 **생성**(2048bit) → 나온 호스트명·TXT를 DNS에 등록 → **인증 시작**
- 호스트명이 `...null`로 나오면 SPF 미등록이 원인. SPF부터 처리할 것.

---

## 주의사항

- **`.bat` 파일에 한글을 넣지 말 것.** cmd 인코딩이 깨져 주석까지 명령으로 실행된다.
  설명은 `.py` 주석에 쓴다.
- `.env`와 `private_*.key`는 **절대 공유·커밋 금지**. `.gitignore`에 포함돼 있다.
- 텔레그램 토큰이 노출되면 @BotFather에서 `/revoke`로 재발급.
- 봇 username만 알면 누구나 말을 걸 수 있다. `TELEGRAM_CHAT_ID`(허용 방)와
  `ALLOWED_USER_IDS`(허용 사용자)로 걸러진다.

## 필요 패키지

```bat
pip install requests PyJWT
```

Tkinter는 파이썬 기본 포함. `.env` 로딩은 표준 라이브러리만 사용한다.
## 설계 노트

설계 판단(결정 / 대안 / 선택과 이유 / 트레이드오프 / 검증 / 처음엔 몰랐던 것)은 [docs/DESIGN_NOTES.md](docs/DESIGN_NOTES.md) 에 정리했다. 변경 이력은 [CHANGELOG.md](CHANGELOG.md).
