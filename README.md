# fastapi-messenger

FastAPI와 WebSocket으로 만든 메신저 서버입니다. 1:1 채팅과 파일 전송을 지원하고, 대화는 SQLite에 저장합니다.

## 실행

```
python -m pip install -r requirements.txt
python -m uvicorn app:app
```

브라우저에서 http://127.0.0.1:8000 을 열고 회원가입하면 바로 쓸 수 있습니다.

Ollama와 대화하려면 다른 터미널에서 `ollama pull llama3.2:3b`와 `ollama serve`를 실행합니다.
