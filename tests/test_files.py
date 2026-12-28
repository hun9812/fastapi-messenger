import app as messenger
from conftest import receive


def test_receiver_can_download_the_file(alice, bob):
    with bob.connect() as to_bob:
        alice.upload(bob, "보고서.txt", b"quarterly report")
        file = receive(to_bob)["message"]["file"]

    assert (file["name"], file["size"]) == ("보고서.txt", 16)
    assert bob.get(file["url"]).content == b"quarterly report"
    assert alice.history(bob)[0]["file"] == file


def test_others_cannot_download_the_file(alice, bob, carol):
    file = alice.upload(bob, "private.txt", b"for bob only").json()["message"]["file"]
    assert carol.get(file["url"]).status_code == 403


def test_a_file_name_cannot_leave_the_upload_folder(alice, bob, tmp_path):
    file = alice.upload(bob, "../../evil.txt", b"x").json()["message"]["file"]

    assert file["name"] == "evil.txt"
    assert not list(tmp_path.parent.glob("evil.txt"))
    assert len(list((tmp_path / "uploads").iterdir())) == 1


def test_a_long_korean_file_name_is_kept(alice, bob):
    name = "가" * 80 + ".txt"  # 244 bytes in UTF-8
    file = alice.upload(bob, name, b"x").json()["message"]["file"]

    assert file["name"] == name
    assert bob.get(file["url"]).content == b"x"


def test_a_file_over_the_limit_is_refused(alice, bob, tmp_path, monkeypatch):
    monkeypatch.setattr(messenger, "MAX_UPLOAD_MB", 1)
    megabyte = b"x" * 1024 * 1024

    assert alice.upload(bob, "fits.bin", megabyte).status_code == 200
    assert alice.upload(bob, "too-big.bin", megabyte + b"x").status_code == 413
    assert len(list((tmp_path / "uploads").iterdir())) == 1
    assert len(alice.history(bob)) == 1
