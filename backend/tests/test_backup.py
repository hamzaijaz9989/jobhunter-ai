"""Backups: consistent DB snapshot + files, never secrets; download path is confined."""
import sqlite3
import zipfile

from app.config import get_settings
from app.services import backup as B


def test_backup_contains_data_but_no_secrets(client, tmp_path):
    data = get_settings().data_dir
    (data / "uploads").mkdir(exist_ok=True)
    (data / "uploads" / "cv-test.txt").write_text("hello", encoding="utf-8")
    (data / "browser-profile").mkdir(exist_ok=True)
    (data / "browser-profile" / "Cookies").write_bytes(b"sign-in")  # must never be backed up
    assert (data / "api_token.txt").exists()
    r = client.post("/api/system/backup").json()
    assert r["files"] >= 2
    lst = client.get("/api/system/backups").json()
    assert lst["items"][0]["name"] == r["name"]
    resp = client.get(f"/api/system/backups/{r['name']}")
    assert resp.status_code == 200 and resp.headers["content-type"] == "application/zip"
    p = tmp_path / "b.zip"
    p.write_bytes(resp.content)
    with zipfile.ZipFile(p) as z:
        names = z.namelist()
        assert "jobhunter.db" in names and "uploads/cv-test.txt" in names and "README.txt" in names
        assert not any(n.endswith(("secrets.bin", "api_token.txt")) or n.startswith("browser-profile") for n in names)
        z.extract("jobhunter.db", tmp_path)
    con = sqlite3.connect(tmp_path / "jobhunter.db")
    assert con.execute("select count(*) from alembic_version").fetchone()[0] == 1  # a real, readable database
    con.close()
    for bad in ("..%2Fapi_token.txt", "secrets.bin", "jobhunter-backup-x.zip"):
        assert client.get(f"/api/system/backups/{bad}").status_code == 404
    assert B.path_of("../api_token.txt") is None
