import pytest

from app.modules.integrations import provider_profiles as native, connection_profiles as profiles
from app.modules.integrations.connection_errors import ProfileValidationError

URL = '/admin/connection-profiles'


@pytest.fixture
def provider(monkeypatch):
    spec = native.Provider('Demo', 'https', 'token', lambda g: {'42': native.Owner('Demo')},
                           url='https://demo.example.test/send')
    monkeypatch.setitem(native.registry(), 'demo', spec)
    return dict(name='demo', transport='https', url=spec.url, group_id=1,
                purpose='demo', secrets={'token': 'classified'})


def test_native_pins(product_client, product, provider):
    client = product_client
    response = client.post(URL, json=provider)
    assert response.status_code == 201
    profile_id = response.json['id']
    url = URL + '/bindings'
    ref = dict(profile_id=profile_id, revision=1)
    payload = dict(provider='demo', owner='42', current=None, profile=ref)
    assert client.put(url, json=dict(payload, owner='43')).status_code == 400
    assert client.put(url, json=payload).status_code == 200
    assert client.put(url, json=payload).status_code == 409
    assert 'classified' not in client.get(url).text
    assert native.active('demo', 2, '42') is None
    target = f'{URL}/{profile_id}'
    assert client.delete(target, json={'revision': 1}).status_code == 409
    assert client.put(target, json=dict(provider, secrets={'token': 'next'}, revision=1)).status_code == 200
    assert native.active('demo', 1, '42').credentials['token'] == 'classified'
    assert client.put(url, json=dict(payload, profile=None, current=ref)).status_code == 200
    assert native.active('demo', 1, '42') is None
    assert client.put(url, json=payload).status_code == 409
    assert native.active('demo', 1, '42') is None


def test_native_identity_and_policy(product, provider):
    actor = dict(group_id=1, role=1, actor_id=1)
    with pytest.raises(ProfileValidationError):
        profiles.save(dict(provider, url='https://elsewhere.test/'), **actor)
    p = profiles.save(provider, **actor)
    with pytest.raises(ProfileValidationError):
        profiles.save(dict(provider, revision=1, purpose='', auth='bearer', secrets={}), profile_id=p['id'], **actor)
    from app.modules.integrations.profile_https import choices
    assert p['id'] not in {row['profile_id'] for row in choices(1)}
