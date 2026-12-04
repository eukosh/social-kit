"""The config dir: private, atomic, locked, and never followed through a symlink (ADR 0001)."""

import stat
import threading
import time

import pytest

from social_kit.core import config
from social_kit.core.errors import SkitError


def mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_written_files_are_private_and_read_back(isolated_env):
    path = isolated_env / "logins" / "facebook-1.json"

    config.write_json(path, {"token": "t"})

    assert config.read_json(path) == {"token": "t"}
    assert mode(isolated_env) == 0o700
    assert mode(isolated_env / "logins") == 0o700
    assert mode(path) == 0o600
    assert [p.name for p in (isolated_env / "logins").iterdir()] == ["facebook-1.json"]


def test_an_existing_loose_config_dir_is_tightened(isolated_env):
    isolated_env.mkdir(mode=0o755)
    isolated_env.chmod(0o755)

    config.write_json(isolated_env / "defaults.json", {})

    assert mode(isolated_env) == 0o700


def test_a_symlinked_file_is_an_error_and_its_target_is_untouched(isolated_env, tmp_path):
    target = tmp_path / "elsewhere.json"
    target.write_text('{"keep": true}')
    isolated_env.mkdir()
    (isolated_env / "app.json").symlink_to(target)

    with pytest.raises(SkitError, match="symlink"):
        config.read_json(isolated_env / "app.json")
    with pytest.raises(SkitError, match="symlink"):
        config.write_json(isolated_env / "app.json", {"meta": {}})
    assert target.read_text() == '{"keep": true}'


@pytest.mark.parametrize("linked", ["config", "logins"])
def test_a_symlinked_directory_is_an_error(isolated_env, tmp_path, linked):
    real = tmp_path / "real"
    real.mkdir()
    if linked == "config":
        isolated_env.symlink_to(real)
    else:
        isolated_env.mkdir()
        (isolated_env / "logins").symlink_to(real)

    with pytest.raises(SkitError, match="symlink"):
        config.write_json(isolated_env / "logins" / "facebook-1.json", {})
    with pytest.raises(SkitError, match="symlink"):
        config.read_json(isolated_env / "logins" / "facebook-1.json")
    assert not list(real.iterdir())


def test_the_lock_keeps_a_second_holder_waiting(isolated_env):
    order = []

    def second():
        with config.locked():
            order.append("second")

    with config.locked():
        thread = threading.Thread(target=second)
        thread.start()
        time.sleep(0.2)
        order.append("first")
    thread.join(5)

    assert order == ["first", "second"]


def test_app_credentials_are_keyed_by_provider_and_overridden_by_env(isolated_env, monkeypatch):
    config.save_app_credentials("meta", {"app_id": "1", "app_secret": "s"})
    config.save_app_credentials("meta", {"threads_app_id": "2"})

    assert config.read_json(isolated_env / "app.json") == {
        "meta": {"app_id": "1", "app_secret": "s", "threads_app_id": "2"}
    }
    for key in ("app_id", "app_secret", "threads_app_id", "threads_app_secret"):
        monkeypatch.setenv(f"SKIT_META_{key.upper()}", f"env-{key}")
        assert config.app_credential("meta", key) == f"env-{key}"
