# fastapi-messenger

[![tests](https://github.com/hun9812/fastapi-messenger/actions/workflows/tests.yml/badge.svg)](https://github.com/hun9812/fastapi-messenger/actions/workflows/tests.yml)

FastAPI와 WebSocket으로 만든 1:1 메신저 서버입니다. 대화, 파일 정보, 로그인 상태를 SQLite에 저장합니다.

![alice와 bob이 대화하며 파일을 주고받는 화면](docs/chat.png)

컴퓨터네트워크 수업 과제로 만든 TCP 채팅(2026년 4월)과 웹 메신저(5월)에서 출발했습니다. 12월에 다시 점검하면서 찾은 문제를 하나씩 고치고 테스트를 붙였습니다. 12월의 수정, 테스트, 문서 작업에는 AI(Claude)의 도움을 받았습니다.

## 기능

- 회원가입, 로그인, 로그아웃
- 실시간 채팅과 접속 상태 표시 (탭을 여러 개 열어도 모든 탭이 메시지를 받음)
- 10MB까지 파일 전송 (보낸 사람과 받는 사람만 내려받을 수 있음)
- 로컬 Ollama 모델과 대화
- 서울 날씨 표시 (Open-Meteo)

## 실행

Python 3.11 이상이 필요합니다.

```
python -m pip install -r requirements.txt
python -m uvicorn app:app
```

http://127.0.0.1:8000 을 열어 가입합니다. 혼자서 대화를 시험하려면 시크릿 창에서 계정을 하나 더 만들면 됩니다.

Ollama와 대화하려면 `ollama pull llama3.2:3b`로 모델을 받고 `ollama serve`를 실행해 둡니다. Ollama가 없어도 나머지 기능은 동작합니다.

## 구조

서버 코드는 `app.py`에 있습니다. 브라우저는 페이지, 대화 기록, 파일을 HTTP로 받고 메시지는 WebSocket으로 주고받습니다.

| 경로 | 하는 일 |
|---|---|
| `POST /signup`, `/login`, `/logout` | 계정과 세션 처리 |
| `GET /api/users` | 연락처와 접속 상태 |
| `GET /api/history/{상대}` | 한 상대와 나눈 대화 |
| `POST /api/upload/{상대}` | 파일 전송 |
| `GET /download/{파일}` | 파일 내려받기 |
| `WS /ws` | 메시지 송수신 |

메시지를 보낼 때는 `{"type": "chat", "receiver": 2, "content": "안녕하세요"}` 형식을 씁니다. 서버는 메시지를 먼저 DB에 저장한 뒤 두 사람의 모든 탭에 전달합니다.

## 과제 버전에서 고친 문제

| 문제 | 고친 방법 | 결과 |
|---|---|---|
| 대화를 열 때 메시지마다 보낸 사람, 받는 사람, 파일을 따로 조회 | JOIN 쿼리 하나로 조회 | 메시지 1,000개에 SQL 2,003번 → 3번, 118ms → 5ms |
| 대화 하나를 찾으려고 메시지 테이블 전체를 읽음 | 보낸 사람과 받는 사람으로 인덱스 추가 | 다른 메시지가 20만 개일 때 19ms → 2ms |
| 사용자마다 소켓을 하나만 기억해서 새 탭을 열면 이전 탭이 메시지를 못 받음 | 사용자마다 열린 소켓을 모두 기억 | 모든 탭이 수신 |
| 형식이 잘못된 메시지 하나에 연결이 끊김 | 메시지를 검사하고 오류로 응답 | 연결 유지 |
| Ollama가 답하는 동안 그 사용자의 다른 메시지가 밀림 | 답변을 백그라운드 작업으로 분리 | 답변이 3초 걸릴 때 다른 메시지 전달 3초 → 3ms |
| 서버를 재시작하면 모두 로그아웃됨 | 세션을 DB에 저장 (토큰은 해시만 저장, 7일 뒤 만료) | 로그인 유지 |
| 업로드 크기 제한이 없고, 긴 한글 파일 이름은 500 오류 | 크기를 검사하고 디스크에는 무작위 이름으로 저장 | 초과하면 413으로 거절, 원래 이름은 유지 |

시간은 2코어 리눅스 컨테이너(Python 3.13)에서 20번 잰 중앙값입니다. 앞의 두 항목은 `bench/history.py`로 다시 잴 수 있습니다.

```
python bench/history.py --messages 1000
python bench/history.py --messages 50 --others 200000
```

## 테스트

```
python -m pip install -r requirements-dev.txt
python -m pytest
```

## TCP 버전

`tcp-chat`은 웹 버전보다 먼저 만든 채팅입니다. 서버는 Python 스레드로, 클라이언트는 Java와 C++로 작성했습니다. 언어가 달라도 `MSG|안녕하세요`처럼 `|`로 나눈 한 줄짜리 UTF-8 텍스트로 통신합니다.

```
cd tcp-chat
python server.py

javac ChatClient.java && java ChatClient                                          # Java
g++ -std=c++17 -pthread chat_client.cpp -o chat_client && ./chat_client            # C++ (Linux, WSL)
```

시험용 계정은 `alice / alice123`, `bob / bob123`, `mina / mina123`입니다.

## 한계

- 접속한 소켓을 프로세스 메모리에 두므로 서버는 프로세스 하나로만 실행해야 합니다. 여러 개로 늘리려면 Redis 같은 중계가 필요합니다.
- 대화를 열면 전체 기록을 한 번에 보냅니다. 기록이 아주 길어지면 나눠서 불러와야 합니다.
- 업로드 크기는 요청을 다 받은 뒤에 검사합니다. 실제로 운영한다면 앞단의 프록시에서도 막아야 합니다.
- HTTPS 없이 로컬에서 쓰는 것을 전제로 합니다. 외부에 공개하려면 HTTPS, 쿠키의 `Secure` 속성, 로그인 시도 제한이 필요합니다.
