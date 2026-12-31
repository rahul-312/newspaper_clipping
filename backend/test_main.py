import os
import tempfile

tmp = tempfile.TemporaryDirectory()
os.environ["STORAGE_ROOT"] = tmp.name
os.environ["DATABASE_URL"] = "sqlite:///" + tmp.name + "/test.db"
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

import main


@pytest.fixture
def client():
    with TestClient(main.app) as c:
        yield c
    main.Base.metadata.drop_all(main.engine)
    main.engine.dispose()


item = dict(
    filename="today.pdf",
    size=10000000,
    edition="City",
    publication="Daily",
    issued="2026-12-31",
)


def test_limits(client):
    reserve = lambda rows: client.post("/upload-batches", json=rows)
    assert reserve([item] * 21).status_code == 422
    assert reserve([{**item, "size": 10000001}]).status_code == 422
    slots = reserve([item] * 20).json()
    assert reserve([item]).status_code == 429
    put = lambda i, b: client.put("/uploads/" + slots[i]["id"], content=b)
    assert put(0, b"%PDF-" + bytes(9999996)).status_code == 413
    assert put(1, b"not a pdf").status_code == 415
    assert put(1, b"%PDF-").status_code == 409


def test_flow(client, monkeypatch):
    monkeypatch.setattr(main.jobs, "broker", None)
    slot = client.post("/upload-batches", json=[item]).json()[0]["id"]
    data = main.jobs.sample()
    assert client.put("/uploads/" + slot, content=data).json()["status"] == "blocked"
    assert client.get("/sources/" + slot + "/pages/1").status_code == 404
    monkeypatch.setattr(main.jobs, "broker", "test")
    monkeypatch.setattr(
        main.jobs.extract_page,
        "apply_async",
        lambda args, **kwargs: main.jobs.extract_page(*args),
    )
    monkeypatch.setattr(main.jobs, "detect", lambda *_: [])
    monkeypatch.setattr(
        main.jobs.process, "apply_async", lambda args, retry: main.jobs.process(*args)
    )
    monkeypatch.setattr(main.jobs, "scan", lambda data: None)
    client.post("/sources/" + slot + "/retry")
    assert client.get("/sources/" + slot + "/pages/2").content.startswith(b"\x89PNG")
    assert client.post("/sources/" + slot + "/accept").status_code == 200
    assert client.post("/sample").json()["count"] == 2
    box = dict(source="sample", page=1, x=0.2, y=0.1, w=0.3, h=0.2)
    draft = dict(
        headline="Farmers", category="Agriculture", regions=[box, {**box, "page": 2}]
    )
    save = lambda: client.post("/stories/sample", json=draft)
    story = save().json()["id"]
    assert len(client.get("/stories/sample").json()[0]["regions"]) == 2
    box["source"] = slot
    assert save().status_code == 422
    with main.Session() as db, pytest.raises(IntegrityError):
        db.add(main.Region(**box, story=story, sequence=5))
        db.commit()


def test_detection(client, monkeypatch):
    def reject(_):
        raise main.jobs.Rejected("blocked")

    monkeypatch.setattr(main.jobs, "scan", reject)
    with pytest.raises(main.jobs.Rejected):
        main.jobs.validate(b"%PDF-")


def test_review(client, monkeypatch):
    monkeypatch.setattr(main.jobs, "broker", None)
    # Reuse no test data from the upload test.
    data = main.jobs.sample()
    with main.Session() as db:
        row = main.Source(
            id="review-test",
            publication="The Valley Post",
            issued="2026-12-31",
            edition="City",
            expires=0,
        )
        db.add(row)
        db.flush()
        main.jobs.render(db, row, data)
    main.jobs.schedule("review-test")
    path = "/stories/review-test"
    assert client.get(path).json() == []
    assert client.post("/sources/review-test/accept").is_success
    candidates = client.get(path).json()
    assert len(candidates) >= 4
    assert {s["regions"][0]["page"] for s in candidates} == {1, 2}
    first = candidates[0]
    assert "Farmers" in first["headline"] and first["category"] == "Agriculture"
    assert first["body"] and first["confidence"] > 0
    assert client.get("/crop/" + first["id"] + "/0").content.startswith(b"\x89PNG")
    approved = "/approved/review-test"
    assert client.get(approved).json() == []
    route = "/review/review-test/" + first["id"] + "/"
    assert (
        client.post(
            route + "approve",
            json={**first, "regions": [{**first["regions"][0], "source": "other"}]},
        ).status_code
        == 422
    )
    first["headline"] = "Edited"
    assert client.post(route + "save", json=first).is_success
    assert client.post(route + "approve", json=first).status_code == 409
    first["version"] += 1
    assert client.post(route + "approve", json=first).is_success
    assert client.post(route + "reject", json=first).status_code == 409
    main.jobs.schedule("review-test")
    assert len(client.get(path).json()) == len(candidates)
    assert client.get(approved).json()[0]["headline"] == "Edited"
    second, third = candidates[1:3]
    route = "/review/review-test/" + second["id"] + "/"
    combined = {
        **second,
        "regions": second["regions"] + third["regions"],
        "merge": [third["id"]],
    }
    assert client.post(route + "save", json=combined).is_success
    assert client.post(
        route + "save", json={**second, "version": 2, "split": third}
    ).is_success
    assert client.post(route + "reject", json={**second, "version": 3}).is_success
    assert len(client.get(approved).json()) == 1
