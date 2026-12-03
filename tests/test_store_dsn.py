"""I-062: 접속 포트는 .env의 POSTGRES_PORT(docker-compose 호스트 포트와 같은 값)를 따른다."""
from ragkit.store import dsn_from_env


def test_port_from_env_file(tmp_path, monkeypatch):
    for k in ("POSTGRES_PORT", "POSTGRES_PASSWORD", "POSTGRES_DB", "POSTGRES_USER"):
        monkeypatch.delenv(k, raising=False)
    env = tmp_path / ".env"
    env.write_text("POSTGRES_PASSWORD=pw\nPOSTGRES_PORT=5433\n", encoding="utf-8")
    assert "port=5433 " in dsn_from_env(env)
    env.write_text("POSTGRES_PASSWORD=pw\n", encoding="utf-8")
    assert "port=5432 " in dsn_from_env(env)          # 없으면 기본값
    env.write_text("POSTGRES_PASSWORD=pw\nPOSTGRES_PORT=\n", encoding="utf-8")
    assert "port=5432 " in dsn_from_env(env)          # 빈 값도 기본값
