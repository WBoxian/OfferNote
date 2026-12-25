from app import demo


def prepared(client):
    workspace = client.post("/api/workspaces", json={"name": "测试工作区"}).json()
    client.put(
        f"/api/workspaces/{workspace['id']}/materials",
        json={"resume": demo.RESUME, "job": demo.JOB},
    )
    response = client.post(
        f"/api/workspaces/{workspace['id']}/analyze", json={"mode": "demo"}
    )
    assert response.status_code == 200, response.text
    return response.json()


def session(client, workspace, count=2):
    response = client.post(
        f"/api/workspaces/{workspace['id']}/sessions",
        json={"mode": "demo", "count": count},
    )
    assert response.status_code == 201, response.text
    return response.json()["sessions"][-1]


def submit(client, w, s, index=0):
    response = client.post(
        f"/api/workspaces/{w['id']}/sessions/{s['id']}/answers",
        json={
            "question_id": s["questions"][len(s["turns"])]["id"],
            "answer": "我负责后端接口，使用 pytest 验证缺失字段和异常状态，还需要补充独立评测记录。",
            "request_id": f"answer-request-{index}",
        },
    )
    assert response.status_code == 200, response.text
    return client.get(f"/api/workspaces/{w['id']}").json()["sessions"][-1]


def completed(client, count=4):
    w = prepared(client)
    s = session(client, w, count)
    for index in range(count):
        if s["status"] != "active":
            break
        s = submit(client, w, s, index)
    return w, s
