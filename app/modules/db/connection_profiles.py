"""Persistence for connection profiles. The caller owns the transaction."""
from peewee import SqliteDatabase

from app.modules.db.db_model import (
    ConnectionProfile, ConnectionProfileRevision, ConnectionProfileUse, Groups,
)


def database():
    return ConnectionProfile._meta.database


def _locked(query):
    return query if isinstance(database(), SqliteDatabase) else query.for_update()


def lock_group(group_id):
    return _locked(Groups.select().where(Groups.group_id == group_id)).first()


def _visible(group_id):
    return ConnectionProfile.select().where(ConnectionProfile.group_id.in_([0, int(group_id)]))


def list_visible(group_id):
    return _visible(group_id).order_by(ConnectionProfile.name)


def find(profile_id, group_id, *, lock=False):
    query = _visible(group_id).where(ConnectionProfile.id == profile_id)
    return (_locked(query) if lock else query).first()


def revision(profile_id, number):
    return ConnectionProfileRevision.get_or_none(profile_id=profile_id, revision=number)


def create(**values):
    return ConnectionProfile.create(**values)


def update(profile, **values):
    return ConnectionProfile.update(revision=profile.revision + 1, **values).where(
        (ConnectionProfile.id == profile.id) & (ConnectionProfile.revision == profile.revision)).execute()


def record_revision(profile, actor_id):
    ConnectionProfileRevision.create(
        profile_id=profile.id, revision=profile.revision, settings=profile.settings,
        credentials_encrypted=profile.credentials_encrypted, changed_by=actor_id,
    )


def delete(profile_id, expected_revision):
    changed = ConnectionProfile.delete().where(
        (ConnectionProfile.id == profile_id) & (ConnectionProfile.revision == expected_revision)).execute()
    if changed:
        ConnectionProfileRevision.delete().where(ConnectionProfileRevision.profile_id == profile_id).execute()
    return changed


def in_use(profile_id):
    return _locked(ConnectionProfileUse.select().where(ConnectionProfileUse.profile_id == profile_id)).first() is not None


def _reference(group_id, consumer, consumer_id):
    return ((ConnectionProfileUse.group_id == group_id) &
            (ConnectionProfileUse.consumer == consumer) &
            (ConnectionProfileUse.consumer_id == consumer_id))


def bind(profile_id, **key):
    existing = _locked(ConnectionProfileUse.select().where(_reference(**key))).first()
    if existing is None:
        ConnectionProfileUse.create(profile_id=profile_id, **key)
    elif existing.profile_id != profile_id:
        existing.profile_id = profile_id
        existing.save(only=[ConnectionProfileUse.profile_id])


def unbind(profile_id, **key):
    return bool(ConnectionProfileUse.delete().where(
        (ConnectionProfileUse.profile_id == profile_id) & _reference(**key)).execute())



def binding(group_id, consumer, consumer_id, *, lock=False):
    query = ConnectionProfileUse.select().where(_reference(group_id, consumer, str(consumer_id)))
    return (_locked(query) if lock else query).first()


def bindings(group_id):
    return ConnectionProfileUse.select().where(
        (ConnectionProfileUse.group_id == group_id) & ConnectionProfileUse.pinned_revision.is_null(False))


def pin(group_id, consumer, consumer_id, revision):
    if ConnectionProfileUse.update(pinned_revision=revision).where(
            _reference(group_id, consumer, str(consumer_id))).execute() != 1:
        raise RuntimeError('Missing connection reference')
