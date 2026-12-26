from pathlib import Path

import pytest

from app.modules.common import common
from app.modules.config import common as cfg
from app.modules.service import backup_transfer
from app.modules.db.db_model import Server
from app.modules.config import config as config_mod


@pytest.mark.parametrize('address', ['2001:db8::1', '2001:DB8:0:1::2', '::ffff:192.0.2.40'])
def test_ipv6_server_literal_retained(address):
    assert common.is_ip_or_dns(address) == address


@pytest.mark.parametrize('address', ['2001:db8::1%eth0', '2001:db8::1%invalid;arg', '[2001:db8::1]',
                                      '2001:db8:::1', '2001:db8::1;other'])
def test_invalid_or_scoped_ipv6_not_accepted(address):
    assert common.is_ip_or_dns(address) == ''


def test_ipv6_baseline_and_backup_names_preserve_identity(product, monkeypatch):
    folder = product.root / 'saved-configs'
    folder.mkdir()
    monkeypatch.setattr(cfg, 'get_config_dir', lambda _: str(folder))
    own, other = '2001:db8::1', '2001:db8:1::'
    Server.update(ip=own).where(Server.server_id == product.server.server_id).execute()
    Server.update(ip=other).where(Server.server_id == product.other.server_id).execute()
    own_config = Path(cfg.generate_config_path('haproxy', own))
    other_config = Path(cfg.generate_config_path('haproxy', other))
    own_config.write_text('global\n', encoding='utf-8')
    other_config.write_text('global\n', encoding='utf-8')
    assert cfg.resolve_config_baseline('haproxy', own, str(own_config)) == str(own_config)
    with pytest.raises(ValueError):
        cfg.resolve_config_baseline('haproxy', own, str(other_config))
    assert backup_transfer.owns_file(own_config.name, own, [own, other])
    assert not backup_transfer.owns_file(other_config.name, own, [own, other])


def test_ipv6_config_viewer_does_not_discard_address(product_client, product, monkeypatch):
    address = '2001:db8::11'
    Server.update(ip=address).where(Server.server_id == product.server.server_id).execute()
    calls = []
    def download(target, local, **kwargs):
        calls.append(str(target))
        Path(local).parent.mkdir(parents=True, exist_ok=True)
        Path(local).write_text('global\n', encoding='utf-8')
    monkeypatch.setattr(config_mod, 'get_config', download)
    response = product_client.post('/config/haproxy/show', json={'serv': address, 'config_file_name': '/etc/haproxy/haproxy.cfg'})
    assert response.status_code == 200
    assert calls == [address]


def test_ipv6_saved_versions_and_backup_selection(product, monkeypatch):
    from app.modules.roxywi import common as roxywi_common
    from types import SimpleNamespace
    folder = product.root / 'saved-files'
    folder.mkdir()
    monkeypatch.setattr(cfg, 'get_config_dir', lambda _: str(folder))
    own, other = '2001:db8::1', '2001:db8:1::'
    Server.update(ip=own).where(Server.server_id == product.server.server_id).execute()
    Server.update(ip=other).where(Server.server_id == product.other.server_id).execute()
    own_config = Path(cfg.generate_config_path('haproxy', own))
    other_config = Path(cfg.generate_config_path('haproxy', other))
    own_config.write_text('global\n', encoding='utf-8')
    other_config.write_text('global\n', encoding='utf-8')
    monkeypatch.setattr(backup_transfer, 'GetConfigVar', lambda:
                        SimpleNamespace(get_config_var=lambda _sec, key: str(folder)
                            if key == 'haproxy_save_configs_dir' else str(product.root / 'not-present')))
    selected, _ = backup_transfer.source_files(Server.get_by_id(product.server.server_id))
    assert selected == {'hap_config': [own_config]}
    assert roxywi_common.get_files(str(folder), 'cfg', own) == [own_config.name]
    with pytest.raises(ValueError):
        cfg.generate_config_path('haproxy', 'not an address')
