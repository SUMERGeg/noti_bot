from fastapi.testclient import TestClient
from app.main import create_app
from test_app import signed


def test_therapy_diaries(tmp_path):
    url = f"sqlite:///{tmp_path/'therapy.db'}"
    week = '/api/therapy?start=2026-11-02'
    with TestClient(create_app(database_url=url, bot_token='test-token', dev_mode=False)) as c:
        assert c.get(week).status_code == 401
        c.headers.update(signed())

        def add(content, day='2026-11-02'):
            return c.post('/api/therapy', json={'day': day, 'content': content})

        for invalid in [{'kind':'cbt','thought':'  '}, {'kind':'cbt','after':101},
                        {'kind':'smer','stages':[{}]}, {'kind':'smer','stages':[]}]:
            assert add(invalid).status_code == 422
        first = add({'kind':'cbt','before':0}).json()
        assert first['content']['before'] == 0
        assert first['content']['after'] is None
        add({'kind':'cbt','situation':'Вторая запись'})
        stages = [{'stage':'Начало','thoughts':'Мысль'}, {'reaction':'Ответ','evidence_for':'Факт'}]
        add({'kind':'smer','stages':stages})
        add({'kind':'cbt','impulse':'Запись'}, '2026-11-08')
        add({'kind':'cbt','impulse':'Следующая неделя'}, '2026-11-09')
        rows = c.get(week).json()
        assert len(rows) == 4
        assert rows[2]['content']['stages'][0]['thoughts'] == 'Мысль'
        assert rows[2]['content']['stages'][1]['evidence_for'] == 'Факт'
        path = f"/api/therapy/{first['id']}"
        first['content']['after'] = 35
        assert c.get(week, headers=signed(99)).json() == []
        assert c.put(path, headers=signed(99), json=first).status_code == 404
        assert c.delete(path, headers=signed(99)).status_code == 404
        assert c.put(path, json=first).json() == first
        assert c.delete(path).status_code == 204
        assert len(c.get(week).json()) == 3
