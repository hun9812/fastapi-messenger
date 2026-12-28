import io
import json

import app as messenger


def test_weather_comes_from_the_weather_service(alice, monkeypatch):
    answer = json.dumps({"current": {"temperature_2m": 3.4, "wind_speed_10m": 7.9}}).encode()
    monkeypatch.setattr(messenger.request, "urlopen", lambda url, timeout: io.BytesIO(answer))
    weather = alice.get("/api/weather").json()
    assert (weather["temperature"], weather["wind"]) == (3.4, 7.9)


def test_a_weather_failure_is_not_shown_as_weather(alice, monkeypatch):
    def unreachable(url, timeout):
        raise TimeoutError

    monkeypatch.setattr(messenger.request, "urlopen", unreachable)
    assert alice.get("/api/weather").status_code == 502
