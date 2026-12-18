"""KT13: admin activity and two distinct journal relationships on PostgreSQL."""
import asyncio
from datetime import datetime

from test_kt12 import accounts


def test_activity_preserves_permissions_and_has_no_history_state():
    async def scenario():
        async with accounts() as (pool, clients, ids, _):
            endpoint = f"/api/users/{ids['reader']}/activity"
            query = {"subject_user_id": ids['reader']}
            assert (await clients['guest'].get(endpoint)).status_code == 401
            assert (await clients['guest'].get('/api/logs', params=query)).status_code == 401
            for role in ('reader', 'librarian'):
                assert (await clients[role].get(endpoint)).status_code == 403
                assert (await clients[role].get('/api/logs', params=query)).status_code == 403
            staff_logs = await clients['librarian'].get('/api/logs', params={'user_id': ids['reader']})
            assert staff_logs.status_code == 200 and staff_logs.json()

            admin = clients['admin']
            assert (await admin.get('/api/users/2147483647/activity')).status_code == 404
            assert (await admin.get('/api/logs', params={'subject_user_id': -1})).status_code == 400
            silent_id = await pool.fetchval(
                """
                INSERT INTO users (full_name, email, password_hash, role)
                SELECT 'Без записей', 'silent@example.com', password_hash, 'reader'
                FROM users WHERE id = $1 RETURNING id
                """,
                ids['reader'],
            )
            response = await admin.get(f'/api/users/{silent_id}/activity')
            assert response.status_code == 200
            assert response.headers['cache-control'] == 'no-store'
            activity = response.json()
            assert activity['user']['id'] == silent_id and activity['user']['created_at']
            assert activity['last_successful_login'] is None
            assert activity['actions_performed'] == activity['actions_about_account'] == 0
            assert activity['recent'] == []

    asyncio.run(scenario())


def test_activity_uses_successful_login_and_filters_only_typed_account_subject():
    async def scenario():
        async with accounts() as (pool, clients, ids, _):
            reader, admin_id, other = (ids[k] for k in ('reader', 'admin', 'other'))
            admin = clients['admin']
            url = f'/api/users/{reader}/activity'
            before = (await admin.get(url)).json()
            assert before['last_successful_login']  # A genuine login happened in accounts().

            changed = await admin.patch(f'/api/users/{reader}/role', json={'role': 'librarian'})
            assert changed.status_code == 200
            # Newer recorded failed login, successful action on a book whose ID
            # happens to equal the account's, and an action performed by reader
            # on a different account. None is a new successful login for reader.
            await pool.execute(
                """
                INSERT INTO action_logs (action, entity_type, entity_id, user_id, result, created_at)
                VALUES ('login', 'user', $1, $1, 'failure', NOW() + INTERVAL '1 hour'),
                       ('archive_book', 'book', $1, $2, 'success', NOW() + INTERVAL '2 hours'),
                       ('logout', 'user', $3, $1, 'success', NOW() + INTERVAL '3 hours')
                """,
                reader, admin_id, other,
            )
            response = await admin.get(url)
            assert response.status_code == 200, response.text
            activity = response.json()
            assert set(activity) == {'user','last_successful_login','actions_performed','actions_about_account','recent'}
            assert set(activity['user']) == {'id','full_name','role','is_active','created_at'}
            assert datetime.fromisoformat(activity['last_successful_login']) == datetime.fromisoformat(before['last_successful_login'])
            assert activity['actions_performed'] == before['actions_performed'] + 2
            assert activity['actions_about_account'] == before['actions_about_account'] + 2
            assert [r['relation'] for r in activity['recent'][:3]] == ['actor', 'both', 'subject']
            assert all(set(r)=={'action','result','created_at','relation'} for r in activity['recent'])

            member_actions = await admin.get('/api/logs', params={'user_id': reader})
            member_events = await admin.get('/api/logs', params={'subject_user_id': reader})
            both = await admin.get('/api/logs', params={'user_id': admin_id, 'subject_user_id': reader})
            assert member_actions.status_code == member_events.status_code == both.status_code == 200
            assert member_events.headers['cache-control'] == both.headers['cache-control'] == 'no-store'
            assert 'no-store' not in member_actions.headers.get('cache-control', '')
            assert all(r['user_id'] == reader for r in member_actions.json())
            assert all((r['entity_type'],r['entity_id']) == ('user', reader) for r in member_events.json())
            assert not any(r['action'] == 'change_user_access' for r in member_actions.json())
            assert any(r['action'] == 'change_user_access' for r in member_events.json())
            assert [r['action'] for r in both.json()] == ['change_user_access']

    asyncio.run(scenario())
