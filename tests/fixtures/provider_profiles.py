from app.modules.integrations import connection_profiles as profiles, provider_profiles as native


def bind(key, owner='default', *, secret='synthetic-secret', **kwargs):
    spec = native.registry()[key]
    data = dict(name='Test ' + key, purpose=key, transport=spec.transport, group_id=0 if spec.system else 1,
                url=spec.url, port=spec.port, secrets={spec.secret: secret} if spec.secret else {})
    data.update(kwargs)
    actor = dict(group_id=1, role=1, actor_id=1)
    result = profiles.save(data, **actor)
    assignment = dict(provider=key, owner=str(owner), current=None, profile=dict(profile_id=result['id'], revision=1))
    native.assign(assignment, 1, 1)

    def disable():
        profiles.save(dict(data, revision=1, enabled=False, secrets={}), profile_id=result['id'], **actor)

    return disable
