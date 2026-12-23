# Zegan 피클 미니앱

버스·전철이 언제 오는지, 늦어도 몇 시에 나가야 하는지 보여 주고 나갈 때가 되면 피클 채팅으로 알려 주는 미니앱입니다.
이 저장소만으로 돌아갑니다. 암호를 묻지 않습니다.

```
피클 미니앱(mini-app/) ──보기만──▶ 전용 서버(server/) ──▶ 카카오 · 서울 전철 · 경기/서울 버스 · ODsay
```

| 폴더 | 하는 일 |
|---|---|
| `mini-app/` | 피클에 올리는 화면(`index.html`)과 백엔드(`app.py`) |
| `server/` | 열쇠를 가지고 도착 정보를 대신 물어보는 작은 서버. 보기만 되고, 글을 받는 주소가 없습니다 |

## 서버 올리기 (만든 사람이 한 번만)

```bash
cd ~ && git clone https://github.com/feed-mina/zegan-pickle.git && sh zegan-pickle/install.sh
```

고친 뒤 다시 올리기: `cd ~/zegan-pickle && git pull && sh install.sh`

- 열쇠는 `.env` 에만 있고 깃허브에 올라가지 않습니다.
- 같은 역·정류장은 25초 동안 다시 묻지 않습니다. 종류마다 하루 900번까지만 묻고 멈춥니다(`.env` 의 `LIMIT_…` 로 바꿉니다).

## 피클에게: 설치

1. `mini-app/` 폴더를 통째로 둡니다. `index.html` 은 화면, `app.py` 는 백엔드(Flask, 다른 패키지 없음)입니다.
2. 미니앱을 만듭니다.
   ```
   mini-app create mini-app/index.html --icon 🚏 --received
   ```
3. 결과의 `display.url` 을 사용자에게 보냅니다. 앱에서 신뢰 확인이 한 번 필요할 수 있다고 알려 줍니다.
4. 암호나 열쇠를 묻지 않습니다. 열면 바로 도착 정보가 나옵니다. 「가상 정보」라고 나오면 서버가 꺼져 있는 것이니 만든 사람에게 알립니다.

## 피클에게: 출발 알림

사용자가 알림을 켜 달라고 하면 `GET api/guide` 를 읽고 그 순서대로 합니다. 5분마다 도는 예약 작업이 `GET api/alert/check` 를 부르고, `send` 가 true 일 때만 `messages` 를 사용자에게 그대로 보냅니다.
이 주소는 한 번 준 알림을 다시 주지 않으므로 예약 작업 말고는 부르지 않습니다. 시험할 때는 `api/alert/check?test=1` 을 씁니다.

## 이미 있는 Zegan 미니앱을 바꾸기 · 업데이트

새로 만들지 말고 지금 Zegan 미니앱의 `index.html` 과 `app.py` 를 둘 다 이 파일로 통째로 바꿉니다(`mini-app update <id> --file mini-app/index.html`). 화면만 바꾸면 도착 정보가 나오지 않습니다. 앱 아이콘은 그대로 둡니다. `DATA_DIR` 의 `zegan.db` 에 구간과 알림이 있으니 지우지 않습니다.

## 알림이 오는 때

| 알림 | 언제 |
|---|---|
| 도착 시각을 정한 구간 | 늦어도 나갈 시각 10분 전부터 한 번 |
| 지금 출발 구간 | 정한 시간대에 탈 차가 있으면, 나가기 6분 전부터. 하루 3번까지 |
| 내릴 때 | 내리기 3~8분 전 한 번 |

## 저장과 통신

- 도착 정보·길찾기·주소 찾기는 전용 서버 한 곳에만 물어봅니다.
- 구간과 알림은 쓰는 사람마다 따로 미니앱 안에 저장합니다. 좌표와 검색한 주소는 저장하거나 기록하지 않습니다.

## 시험

```
pip install flask && python3 tests/test_app.py
node --test tests/server.test.mjs
```
