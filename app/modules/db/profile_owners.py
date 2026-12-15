"""Tenant-filtered lookups for the integration assignment screen."""
from app.modules.db.db_model import (
    Backup, S3Backup, Server, LetsEncryptDnsProfile, OidcProvider, GitSetting,
)
from app.modules.db.channel import models
from app.modules.db.connection_profiles import _locked


def _rows(query):
    if Server._meta.database.in_transaction():
        return _locked(query)
    return query


def channels(key, group):
    model = models[key]
    return _rows(model.select(model.id, model.chanel_name).where(model.group_id == group))


def dns(provider, group):
    m = LetsEncryptDnsProfile
    return _rows(m.select(m.id, m.name).where((m.group_id == group) & (m.provider == provider)))


def invalidate_dns(group, owner):
    m = LetsEncryptDnsProfile
    if m.update(revision=m.revision + 1).where((m.id == owner) & (m.group_id == group)).execute() != 1:
        raise RuntimeError('DNS owner changed')


def servers(group):
    return _rows(Server.select().where(Server.group_id == str(group)))


def backup_rows(kind, group):
    model = {'s3': S3Backup, 'sftp': Backup, 'git': GitSetting}[kind]
    return _rows(model.select().join(Server, on=(model.server_id == Server.server_id))
                 .where(Server.group_id == str(group)))


def oidc():
    return _rows(OidcProvider.select())
