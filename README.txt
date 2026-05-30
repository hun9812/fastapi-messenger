HW5 Messenger - Run Instructions
================================

After extracting the submitted zip file, open a terminal in the source_code
folder.

Install dependencies:

    python -m pip install -r requirements.txt

Start Ollama in another terminal:

    ollama pull llama3.2:3b
    ollama serve

Run the web server:

    python -m uvicorn app:app --host 127.0.0.1 --port 8000

Open the application:

    http://127.0.0.1:8000

Test accounts:

    alice / pass1234
    bob   / pass1234

Video file:

    Place the prepared video file at videos/sample.mp4 before opening /video.
