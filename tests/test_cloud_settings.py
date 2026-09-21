from pathlib import Path
import pytest
from automation.cloud_settings import load_settings

def test_settings_resolve_data_dir(tmp_path):
    p=tmp_path/'x.toml'; p.write_text('[database]\nengine="sqlite"\n[storage]\ndata_dir="data"\n')
    assert load_settings(p).storage == (tmp_path/'data').resolve()

def test_settings_rejects_bool_port(tmp_path):
    p=tmp_path/'x.toml'; p.write_text('[server]\nport=true\n')
    with pytest.raises(ValueError): load_settings(p)


def test_valid_mysql_settings_hide_password_in_repr_and_reject_invalid_flags(tmp_path):
    p = tmp_path / "server.toml"
    source = '[server]\nport=8080\n[database]\nhost="127.0.0.1"\nuser="test"\nname="test"\npassword="synthetic-private-value"\n[storage]\ndata_dir="../data"\n'
    p.write_text(source)
    settings = load_settings(p)
    assert settings.database == "mysql" and settings.mysql["port"] == 3306
    assert "synthetic-private-value" not in repr(settings)
    assert settings.storage == (tmp_path.parent / "data").resolve()
    p.write_text(source.replace("port=8080", "port=true"))
    with pytest.raises(ValueError, match="server"):
        load_settings(p)
    p.write_text(source.replace("port=8080", 'port=8080\nsecure_cookies="false"'))
    with pytest.raises(ValueError, match="secure_cookies"):
        load_settings(p)


def test_malformed_toml_does_not_echo_secret(tmp_path):
    p = tmp_path / "server.toml"
    p.write_text('[database]\npassword="synthetic-private-value" broken')
    with pytest.raises(ValueError) as error:
        load_settings(p)
    assert "synthetic-private-value" not in str(error.value)
