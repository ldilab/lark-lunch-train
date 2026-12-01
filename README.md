# lark-lunch-train 🚂

"12시에 두레미담 가실 분?" — Lark에서 점심 기차를 올리고, 같이 갈 사람이 버튼으로 타는 봇이에요.

## 쓰는 법

그룹방에서 봇을 멘션해서 불러요. (개인 메시지로 불러도 돼요. 정해 둔 그룹방에 올라가요.)

| 입력 | 결과 |
|---|---|
| `/lunchtrain` | 입력 카드가 떠요. 식당과 출발 시각을 고르고 **기차 올리기** |
| `/lunchtrain 두레미담에서 12:00에` | 바로 올라가요. `12시 반`, `오후 6시`처럼 써도 되고, 순서는 상관없어요 |
| `/lunchtrain 여기` | 그 그룹방을 기차가 올라가는 방으로 정해요 (`ADMIN_OPEN_IDS`가 있으면 그 사람만) |
| `/lunchtrain 도움말` | 사용법 |

올라간 카드에서 **탑승** · **하차**를 누르면 모두가 보는 카드가 바로 바뀌어요. **취소**는 만든 사람만 눌러요.
출발 5분 전에 탑승자를 멘션해 알려 주고, 출발 시각에 카드가 닫혀요. 한 방에 기차는 3대까지 떠 있을 수 있어요.

## 어떻게 동작하나

- 공식 SDK(`lark-oapi`)의 **지속 연결(WebSocket)** 로 이벤트를 받아요. 공개 URL이나 열린 포트가 필요 없어요.
- 기차와 탑승자는 **SQLite**(`data/lunchtrain.sqlite3`)에 저장해서, 재시작해도 알림 일정과 카드가 그대로 이어져요.
- 카드는 Lark 카드 JSON 2.0이에요. 버튼 응답으로 카드를 바로 바꾸므로 메시지를 N번 고치지 않아요.

```
lunchtrain/
  parse.py     명령 읽기 (12:00, 12시 반, 오후 6시 …)
  store.py     SQLite
  cards.py     입력 카드 · 기차 카드 · 알림 글
  service.py   봇 동작 (Lark SDK를 모름. 테스트는 가짜 Lark로)
  larkapi.py   실제 Lark 호출 (제한 시간 10초)
  api.py       내부 HTTP API (대시보드가 기차를 올릴 때)
  app.py       지속 연결 · 이벤트 연결
```

## 내부 API (대시보드가 기차를 올릴 때)

`LUNCH_API_TOKEN`을 정하면 컨테이너 안에서 8080 포트로 켜져요. 호스트에는 열리지 않고, 도커 네트워크 `lunchtrain`의 `http://lunchtrain-bot:8080`으로만 닿아요(대시보드 컨테이너가 같은 네트워크에 붙어 있어야 해요).

```sh
curl -X POST http://lunchtrain-bot:8080/api/trains \
  -H "Authorization: Bearer $LUNCH_API_TOKEN" -H "Content-Type: application/json" \
  -d '{"place": "두레미담", "at": "12:30", "issuerUnionId": "on_…", "chat": "oc_…"}'
```

- 사람은 **`union_id`** 로 줘요. `open_id`는 앱마다 달라서, 봇이 자기 앱의 `open_id`를 찾아 만든 사람으로 탑승시키고 취소 권한을 줘요.
- `chat`은 `LUNCH_API_CHATS`(쉼표로 구분, 첫 번째가 기본)에 있는 방만 돼요. 없으면 403이에요.
- 응답: `201 {"id", "chat", "messageId", …}`. 오류는 `{"error": "사람에게 보여줄 말"}`과 함께 `400`(식당 · 시각이 올바르지 않거나 지난 시각), `401`(토큰), `403`(허용되지 않은 방), `404`(Lark에서 못 찾음), `409`(그 방에 기차가 가득), `502`(Lark 오류)예요.
- `GET /api/health`는 토큰 없이 `{"ok": true}`를 줘요.

## Lark 개발자 콘솔 설정 (한 번)

1. **Events & callbacks > Event configuration**: 구독 방식을 **Receive events through persistent connection** 으로 바꾸고, 이벤트 `im.message.receive_v1` (Receive messages)를 추가해요.
2. **Callback configuration**: 같은 방식(지속 연결)으로 **Card action trigger** (`card.action.trigger`)를 추가해요.
3. **Permissions**: `im:message` (메시지 받기/보내기), `im:message:send_as_bot`, `contact:user.base:readonly` (이름 조회).
4. 앱을 새 버전으로 게시하고, 봇을 기차를 올릴 그룹방에 초대해요. 그 방에서 `@봇 /lunchtrain 여기`.

## 실행

```sh
cp .env.example .env   # APP_ID, APP_SECRET 채우기
mkdir -p data
docker compose up -d --build
docker compose logs -f
```

`docker compose ps`의 상태가 healthy면 스케줄러가 돌고 있는 거예요.

## 개발

```sh
pip install -r requirements-dev.txt
pytest
```
