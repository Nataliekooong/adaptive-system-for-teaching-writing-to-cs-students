import os
import tempfile
from datetime import datetime, timedelta, timezone

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["BANDIT_UPDATE_SECONDS"] = "0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import modules  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.models import BanditDecision, EventLog  # noqa: E402

LONG_DRAFT = (
    "Our system is really slow. Caching is a good thing.\n\n"
    "The registration service handles a lot of requests during enrollment week and the database becomes the "
    "bottleneck because every page load issues several queries that return the same data for every student.\n\n"
    "We propose adding a read-through cache in front of the course catalog."
)


@pytest.fixture()
def client():
    Base.metadata.drop_all(engine)
    with TestClient(app) as c:
        yield c


def login(c, username):
    r = c.post("/api/auth/login", json={"username": username, "password": "password"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def course_and_assignment(c, inst):
    course = c.get("/api/instructor/courses", headers=inst).json()[0]
    a = c.get(f"/api/instructor/courses/{course['id']}/assignments", headers=inst).json()[0]
    return course, a


@pytest.mark.parametrize("grading,instructor_feedback", [(False, False), (False, True), (True, False), (True, True)])
def test_assignment_grading_and_bandit_options(client, grading, instructor_feedback):
    inst, stu = login(client, "drlee"), login(client, "priya")
    course, _ = course_and_assignment(client, inst)
    created = client.post(f"/api/instructor/courses/{course['id']}/assignments", headers=inst, json={
        "title": "Optional grading", "config": {
            "assignment_grading": {"enabled": grading},
            "instructor_review": {"enabled": instructor_feedback},
            "submission_rules": {"enabled": False},
        },
    })
    assert created.status_code == 200, created.text
    aid = created.json()["id"]
    base = f"/api/student/assignments/{aid}"
    submitted = client.post(f"{base}/submit", headers=stu, json={"content": LONG_DRAFT})
    assert submitted.status_code == 200, submitted.text
    sub_id = submitted.json()["id"]
    roster = client.get(f"/api/instructor/assignments/{aid}/submissions", headers=inst).json()
    sid = next(r["student"]["id"] for r in roster if r["student"]["username"] == "priya")
    work = client.get(f"/api/instructor/assignments/{aid}/students/{sid}/work", headers=inst).json()
    assert work["grading_enabled"] is grading
    assert (work["bandit_rating"] is not None) is instructor_feedback
    grade_url = f"/api/instructor/submissions/{sub_id}/grade"
    result = client.post(grade_url, headers=inst, json={"grade": "85", "comments": "Well done", "release": True})
    assert result.status_code == (200 if grading else 403)
    detail = client.get(base, headers=stu).json()["submission"]
    if grading:
        assert detail["released"] is True
        assert detail["grade"] == "85"
        assert detail["comments"] == "Well done"
        assert client.post(grade_url, headers=inst, json={"grade": "  ", "release": True}).status_code == 422
        assert client.get(base, headers=stu).json()["submission"]["grade"] == "85"
    else:
        assert detail["released"] is False
        assert "grade" not in detail
    if not instructor_feedback:
        assert client.post(f"/api/instructor/submissions/{sub_id}/bandit-rating", headers=inst,
                           json={"rating": 5}).status_code == 403


def test_save_individual_release_and_bulk_release(client):
    inst = login(client, "drlee")
    course, _ = course_and_assignment(client, inst)
    a = client.post(f"/api/instructor/courses/{course['id']}/assignments", headers=inst,
                    json={"title": "Release workflow", "config": {"submission_rules": {"enabled": False}}}).json()
    base = f"/api/student/assignments/{a['id']}"
    students = []
    for username in ["alex", "marcus", "priya"]:
        stu = login(client, username)
        sub = client.post(f"{base}/submit", headers=stu, json={"content": LONG_DRAFT}).json()
        grade_url = f"/api/instructor/submissions/{sub['id']}/grade"
        assert client.post(grade_url, headers=inst, json={"grade": "80", "release": False}).status_code == 200
        assert "grade" not in client.get(base, headers=stu).json()["submission"]
        students.append((stu, sub["id"], grade_url))
    stu, _, grade_url = students[0]
    assert client.post(grade_url, headers=inst, json={"grade": "85", "release": True}).status_code == 200
    assert client.get(base, headers=stu).json()["submission"]["grade"] == "85"
    assert "grade" not in client.get(base, headers=students[1][0]).json()["submission"]
    # Saving an edit is private again until explicitly released.
    assert client.post(grade_url, headers=inst, json={"grade": "90", "release": False}).status_code == 200
    assert "grade" not in client.get(base, headers=stu).json()["submission"]
    result = client.post(f"/api/instructor/assignments/{a['id']}/release", headers=inst,
                         json={"submission_ids": [sid for _, sid, _ in students]})
    assert result.status_code == 200 and result.json()["updated"] == 3
    for stu, _, _ in students:
        detail = client.get(base, headers=stu).json()["submission"]
        assert detail["released"] is True and detail["grade"]


def test_review_history_without_ai_and_overall_grade(client):
    inst, stu = login(client, "drlee"), login(client, "priya")
    _, a = course_and_assignment(client, inst)
    base = f"/api/student/assignments/{a['id']}"
    first = "Our system is slow.\n\nWe use caching."
    second = "Our system is fast.\n\nWe use reliable caching."
    for content, kind in [(first, "autosave"), (first, "manual"), (second, "autosave"),
                          (first, "manual"), (second, "manual")]:
        assert client.put(f"{base}/draft", headers=stu, json={"content": content, "kind": kind}).status_code == 200
    roster = client.get(f"/api/instructor/assignments/{a['id']}/submissions", headers=inst).json()
    assert len(roster) == 6  # Includes students who have never written anything.
    row = next(r for r in roster if r["student"]["username"] == "priya")
    sid = row["student"]["id"]
    assert row["status"] == "in progress" and row["submission_id"] is None
    work_url = f"/api/instructor/assignments/{a['id']}/students/{sid}/work"
    work = client.get(work_url, headers=inst).json()
    assert work["feedback"] == []
    assert work["revisions"] == []  # Autosaves do not close feedback rounds.
    client.patch(f"/api/instructor/assignments/{a['id']}", headers=inst,
                 json={"config": {"submission_rules": {"enabled": False}}})
    submitted = client.post(f"{base}/submit", headers=stu, json={"content": second})
    assert submitted.status_code == 200, submitted.text
    work = client.get(work_url, headers=inst).json()
    assert len(work["revisions"]) == 1  # No AI requests: only the final submission.
    assert work["revisions"][-1]["is_submission"]
    sub_id = work["submission"]["id"]
    assert client.post(f"/api/instructor/submissions/{sub_id}/grade", headers=inst,
                       json={"grade": "85", "comments": "Clear improvement."}).status_code == 200
    assert client.post(f"/api/instructor/assignments/{a['id']}/release", headers=inst,
                       json={"submission_ids": [sub_id]}).status_code == 200
    student_work = client.get(base, headers=stu).json()
    assert student_work["submission"]["grade"] == "85"
    assert client.get(work_url, headers=stu).status_code == 403
    assert client.get(f"/api/instructor/assignments/{a['id']}/students/999999/work", headers=inst).status_code == 404
    other = next(r for r in roster if r["student"]["username"] == "marcus")
    other_work = client.get(f"/api/instructor/assignments/{a['id']}/students/{other['student']['id']}/work", headers=inst).json()
    assert other_work["revisions"] == []


@pytest.mark.parametrize("before,after", [("", "Hello"), ("All gone", ""),
    ("a a a", "a b a"),
    ("\u4f60\u597d\uff0c\u4e16\u754c\u3002", "\u4f60\u597d\uff0c\u65b0\u4e16\u754c\uff01"),
    ("a\n\nb", "a\n b"),
    ("word " * 300 + "old", "word " * 300 + "new")])
def test_revision_diff_preserves_documents(before, after):
    from app.services.revisions import text_changes
    changes = text_changes(before, after)
    assert "".join(c["text"] for c in changes if c["kind"] != "insert") == before
    assert "".join(c["text"] for c in changes if c["kind"] != "delete") == after


def test_review_rounds_follow_feedback_requests(client, monkeypatch):
    inst, stu = login(client, "drlee"), login(client, "priya")
    _, a = course_and_assignment(client, inst)
    base = f"/api/student/assignments/{a['id']}"
    client.patch(f"/api/instructor/assignments/{a['id']}", headers=inst,
                 json={"config": {"on_demand_feedback": {"cooldown_seconds": 0},
                                  "submission_rules": {"enabled": False}}})
    roster = client.get(f"/api/instructor/assignments/{a['id']}/submissions", headers=inst).json()
    sid = next(r["student"]["id"] for r in roster if r["student"]["username"] == "priya")
    work_url = f"/api/instructor/assignments/{a['id']}/students/{sid}/work"
    first = client.post(f"{base}/feedback", headers=stu, json={"content": LONG_DRAFT})
    assert first.status_code == 200
    for content in [LONG_DRAFT + " First edit.", LONG_DRAFT + " Another sentence."]:
        assert client.put(f"{base}/draft", headers=stu, json={"content": content, "kind": "autosave"}).status_code == 200
    revised = LONG_DRAFT.replace("really slow", "fast and reliable")
    second = client.post(f"{base}/feedback", headers=stu, json={"content": revised})
    assert second.status_code == 200
    rounds = client.get(work_url, headers=inst).json()["revisions"]
    assert len(rounds) == 2
    assert rounds[0]["content"] == LONG_DRAFT and rounds[0]["preceding_feedback"] is None
    assert rounds[1]["content"] == revised
    assert rounds[1]["preceding_feedback"]["id"] == first.json()["id"]
    assert "".join(c["text"] for c in rounds[1]["changes"] if c["kind"] != "insert") == LONG_DRAFT
    assert "".join(c["text"] for c in rounds[1]["changes"] if c["kind"] != "delete") == revised
    # A repeated request still closes a round, even with unchanged writing.
    third = client.post(f"{base}/feedback", headers=stu, json={"content": revised})
    assert third.status_code == 200
    rounds = client.get(work_url, headers=inst).json()["revisions"]
    assert len(rounds) == 3 and rounds[2]["preceding_feedback"]["id"] == second.json()["id"]
    # A failed request preserves its snapshot without borrowing a later response.
    monkeypatch.setenv("MOCK_SLM_FAIL", "1")
    assert client.post(f"{base}/feedback", headers=stu, json={"content": revised}).status_code == 503
    monkeypatch.delenv("MOCK_SLM_FAIL")
    final = revised + " Final edits without another feedback request."
    assert client.post(f"{base}/submit", headers=stu, json={"content": final}).status_code == 200
    rounds = client.get(work_url, headers=inst).json()["revisions"]
    assert len(rounds) == 5
    assert rounds[3]["preceding_feedback"]["id"] == third.json()["id"]
    assert rounds[4]["is_submission"] and rounds[4]["content"] == final
    assert rounds[4]["preceding_feedback"] is None


def test_assignment_bandit_rating_is_separate_and_applied_once(client):
    inst, stu, other = login(client, "drlee"), login(client, "priya"), login(client, "marcus")
    course, a = course_and_assignment(client, inst)
    base = f"/api/student/assignments/{a['id']}"
    client.patch(f"/api/instructor/assignments/{a['id']}", headers=inst, json={"config": {
        "on_demand_feedback": {"cooldown_seconds": 0}, "submission_rules": {"enabled": False}}})
    feedback = [client.post(f"{base}/feedback", headers=stu, json={"content": LONG_DRAFT}).json() for _ in range(3)]
    other_feedback = client.post(f"{base}/feedback", headers=other, json={"content": LONG_DRAFT}).json()
    client.post(f"/api/student/feedback/{feedback[1]['id']}/score", headers=stu, json={"score": 5})
    client.post(f"/api/student/feedback/{feedback[2]['id']}/score", headers=stu, json={"score": 1})
    # An individually rated decision is not overwritten by the overall rating.
    client.post(f"/api/instructor/feedback/{feedback[0]['id']}/rating", headers=inst, json={"rating": 1})
    sub = client.post(f"{base}/submit", headers=stu, json={"content": LONG_DRAFT}).json()
    assert _decision_for(feedback[0]["id"]).reward_status == "skipped"  # never scored by the student
    grade_url = f"/api/instructor/submissions/{sub['id']}/grade"
    rating_url = f"/api/instructor/submissions/{sub['id']}/bandit-rating"
    assert client.post(grade_url, headers=inst, json={"grade": "85", "comments": "Good work"}).status_code == 200
    assert _decision_for(feedback[1]["id"]).instructor_score is None
    assert client.post(rating_url, headers=stu, json={"rating": 5}).status_code == 403
    for value in [0, 6, 2.5, True]:
        assert client.post(rating_url, headers=inst, json={"rating": value}).status_code == 422
    result = client.post(rating_url, headers=inst, json={"rating": 4})
    assert result.status_code == 200, result.text
    assert result.json()["rating"] == 4 and result.json()["rated_decisions"] == 2
    for fb in feedback[1:]:
        decision = _decision_for(fb["id"])
        assert decision.instructor_score == 0.75 and decision.reward_status == "pending"  # window still open
    assert _decision_for(other_feedback["id"]).instructor_score is None
    assert client.post(rating_url, headers=inst, json={"rating": 4}).status_code == 200
    assert client.post(rating_url, headers=inst, json={"rating": 5}).status_code == 409
    _close_window(feedback[1]["id"], feedback[2]["id"])
    with SessionLocal() as db:
        from app.models import Submission, SubmissionBanditRating
        from app.services.bandit import apply_finalized
        saved = db.get(Submission, sub["id"])
        assert saved.grade == "85" and saved.comments == "Good work" and not saved.released
        assert db.get(SubmissionBanditRating, sub["id"]).rating == 4
        updates = apply_finalized(db, course["id"])
        assert sum(x["n"] for x in updates) == 2
        assert abs(sum(x["d_alpha"] for x in updates) - (0.8 * 1 + 0.2 * 0.75 + 0.8 * 0 + 0.2 * 0.75)) < 1e-9
        assert apply_finalized(db, course["id"]) == []
    assert _decision_for(feedback[1]["id"]).instructor_counted is True
    assert client.post(grade_url, headers=inst, json={"grade": "A-"}).status_code == 200
    assert abs(_decision_for(feedback[1]["id"]).reward - 0.95) < 1e-9
    # Assignment deletion also removes the associated rating record.
    assert client.delete(f"/api/instructor/assignments/{a['id']}", headers=inst).status_code == 200


@pytest.mark.parametrize("config", [
    {"reward": {"enabled": False}},
    {"instructor_review": {"enabled": False}},
    {"on_demand_feedback": {"style_policy": "fixed"}},
])
def test_assignment_bandit_rating_respects_reward_configuration(client, config):
    inst, stu = login(client, "drlee"), login(client, "priya")
    _, a = course_and_assignment(client, inst)
    base = f"/api/student/assignments/{a['id']}"
    client.patch(f"/api/instructor/assignments/{a['id']}", headers=inst,
                 json={"config": {**config, "submission_rules": {"enabled": False}}})
    fb = client.post(f"{base}/feedback", headers=stu, json={"content": LONG_DRAFT})
    assert fb.status_code == 200, fb.text
    sub = client.post(f"{base}/submit", headers=stu, json={"content": LONG_DRAFT}).json()
    result = client.post(f"/api/instructor/submissions/{sub['id']}/bandit-rating", headers=inst, json={"rating": 5})
    assert result.status_code == (403 if config.get("instructor_review", {}).get("enabled") is False else 409)
    assert _decision_for(fb.json()["id"]).instructor_score is None


# ---------------------------------------------------------------- module registry

def test_resolve_layers_and_dependencies():
    cfg, prov = modules.resolve([
        ("course", {"on_demand_feedback": {"cooldown_seconds": 5}}),
        ("assignment", {"on_demand_feedback": {"enabled": False}}),
    ])
    assert cfg["on_demand_feedback"]["cooldown_seconds"] == 5
    assert prov["on_demand_feedback"]["cooldown_seconds"] == "course"
    assert cfg["on_demand_feedback"]["enabled"] is False
    # reward depends on on-demand feedback → forced off
    assert cfg["reward"]["enabled"] is False
    assert prov["reward"]["enabled"] == "dependency:on_demand_feedback"


def test_validate_rejects_unknown_and_out_of_range():
    with pytest.raises(modules.ConfigError):
        modules.validate_overrides({"nope": {"enabled": True}})
    with pytest.raises(modules.ConfigError):
        modules.validate_overrides({"instructor_review": {"sample_size": 50}})
    with pytest.raises(modules.ConfigError):
        modules.validate_overrides({"realtime_feedback": {"presentation": "fireworks"}})


def test_invalid_config_rejected_by_api(client):
    inst = login(client, "drlee")
    course, _ = course_and_assignment(client, inst)
    r = client.patch(f"/api/instructor/courses/{course['id']}", headers=inst,
                     json={"config": {"reward": {"instructor_weight": 3}}})
    assert r.status_code == 422


# ---------------------------------------------------------------- student flow

def test_on_demand_feedback_rating_and_toggle_off(client):
    inst, stu = login(client, "drlee"), login(client, "priya")
    _, a = course_and_assignment(client, inst)
    client.patch(f"/api/instructor/assignments/{a['id']}", headers=inst,
                 json={"config": {"on_demand_feedback": {"cooldown_seconds": 0}}})

    r = client.post(f"/api/student/assignments/{a['id']}/feedback", headers=stu, json={"content": LONG_DRAFT})
    assert r.status_code == 200, r.text
    fb = r.json()
    assert fb["venue"] == "on_demand" and fb["content"]["items"]
    assert "style" not in fb  # students never see experimental internals

    r = client.post(f"/api/student/feedback/{fb['id']}/score", headers=stu, json={"score": 4})
    assert r.status_code == 200 and r.json()["student_score"] == 4
    # 👍/👎 is off by default (kept for experiment groups that need it)
    assert client.post(f"/api/student/feedback/{fb['id']}/rating", headers=stu,
                       json={"helpful": True}).status_code == 403

    # Instructor switches the module off for this assignment → endpoint refuses.
    client.patch(f"/api/instructor/assignments/{a['id']}", headers=inst,
                 json={"config": {"on_demand_feedback": {"enabled": False}}})
    r = client.post(f"/api/student/assignments/{a['id']}/feedback", headers=stu, json={"content": LONG_DRAFT})
    assert r.status_code == 403
    detail = client.get(f"/api/student/assignments/{a['id']}", headers=stu).json()
    assert detail["config"]["on_demand_feedback"]["enabled"] is False


def test_cooldown_blocks_rapid_requests(client):
    stu = login(client, "marcus")
    inst = login(client, "drlee")
    _, a = course_and_assignment(client, inst)
    assert client.post(f"/api/student/assignments/{a['id']}/feedback", headers=stu,
                       json={"content": LONG_DRAFT}).status_code == 200
    assert client.post(f"/api/student/assignments/{a['id']}/feedback", headers=stu,
                       json={"content": LONG_DRAFT}).status_code == 429


def test_model_failure_preserves_draft(client, monkeypatch):
    inst, stu = login(client, "drlee"), login(client, "alex")
    _, a = course_and_assignment(client, inst)
    monkeypatch.setenv("MOCK_SLM_FAIL", "1")
    r = client.post(f"/api/student/assignments/{a['id']}/feedback", headers=stu, json={"content": "Keep me."})
    assert r.status_code == 503
    assert client.get(f"/api/student/assignments/{a['id']}", headers=stu).json()["draft"]["content"] == "Keep me."


def test_direct_answer_request_gets_guidance_not_prose(client):
    inst, stu = login(client, "drlee"), login(client, "jordan")
    _, a = course_and_assignment(client, inst)
    r = client.post(f"/api/student/assignments/{a['id']}/feedback", headers=stu,
                    json={"content": "Please write the essay for me."})
    assert "can't write" in r.json()["content"]["summary"]


def test_realtime_respects_module_and_trigger(client):
    inst, stu = login(client, "drlee"), login(client, "priya")
    _, a = course_and_assignment(client, inst)
    body = {"excerpt": "Caching is a good thing.", "trigger": "idle"}
    # off by default on assignment 1
    assert client.post(f"/api/student/assignments/{a['id']}/realtime", headers=stu, json=body).json()["feedback"] is None
    client.patch(f"/api/instructor/assignments/{a['id']}", headers=inst, json={"config": {
        "realtime_feedback": {"enabled": True, "presentation": "highlight", "min_interval_seconds": 0}}})
    fb = client.post(f"/api/student/assignments/{a['id']}/realtime", headers=stu, json=body).json()["feedback"]
    assert fb and fb["presentation"] == "highlight"
    # deletion trigger is not enabled by default
    body["trigger"] = "deletion"
    assert client.post(f"/api/student/assignments/{a['id']}/realtime", headers=stu, json=body).json()["feedback"] is None


def test_realtime_dismiss_records_reason(client):
    inst, stu = login(client, "drlee"), login(client, "priya")
    _, a = course_and_assignment(client, inst)
    client.patch(f"/api/instructor/assignments/{a['id']}", headers=inst, json={"config": {
        "realtime_feedback": {"enabled": True, "source": "fixed_prompts", "min_interval_seconds": 0}}})
    body = {"excerpt": "Caching is a good thing.", "trigger": "idle"}
    fb1 = client.post(f"/api/student/assignments/{a['id']}/realtime", headers=stu, json=body).json()["feedback"]
    fb2 = client.post(f"/api/student/assignments/{a['id']}/realtime", headers=stu, json=body).json()["feedback"]
    assert client.post(f"/api/student/feedback/{fb1['id']}/dismiss", headers=stu).json() == {"ok": True}
    client.post(f"/api/student/feedback/{fb2['id']}/dismiss", headers=stu, json={"reason": "typing"})
    assert client.post(f"/api/student/feedback/{fb2['id']}/dismiss", headers=stu,
                       json={"reason": "other"}).status_code == 422
    with SessionLocal() as db:
        reasons = {e.payload["feedback_id"]: e.payload["reason"] for e in db.scalars(
            select(EventLog).where(EventLog.assignment_id == a["id"], EventLog.type == "feedback_dismissed"))}
    assert reasons == {fb1["id"]: "button", fb2["id"]: "typing"}


def test_paste_blocked_when_disabled(client):
    inst, stu = login(client, "drlee"), login(client, "sam")
    _, a = course_and_assignment(client, inst)
    client.patch(f"/api/instructor/assignments/{a['id']}", headers=inst,
                 json={"config": {"paste_control": {"allow_paste": False}}})
    r = client.post(f"/api/student/assignments/{a['id']}/paste", headers=stu,
                    json={"before": "", "after": "pasted", "chars": 6})
    assert r.json() == {"allowed": False}


def test_submit_rules_lock_and_grade_release(client):
    inst, stu = login(client, "drlee"), login(client, "taylor")
    _, a = course_and_assignment(client, inst)
    r = client.post(f"/api/student/assignments/{a['id']}/submit", headers=stu, json={"content": "too short"})
    assert r.status_code == 422 and r.json()["detail"]["problems"]
    text = "\n\n".join(["word " * 60] * 3)
    r = client.post(f"/api/student/assignments/{a['id']}/submit", headers=stu, json={"content": text})
    assert r.status_code == 200
    assert client.post(f"/api/student/assignments/{a['id']}/submit", headers=stu,
                       json={"content": text}).status_code == 409
    assert client.put(f"/api/student/assignments/{a['id']}/draft", headers=stu,
                      json={"content": "edit"}).status_code == 409

    sub_id = r.json()["id"]
    client.post(f"/api/instructor/submissions/{sub_id}/grade", headers=inst, json={"grade": "85", "comments": "Nice"})
    detail = client.get(f"/api/student/assignments/{a['id']}", headers=stu).json()
    assert "grade" not in detail["submission"]  # hidden until released
    client.post(f"/api/instructor/assignments/{a['id']}/release", headers=inst, json={"submission_ids": [sub_id]})
    detail = client.get(f"/api/student/assignments/{a['id']}", headers=stu).json()
    assert detail["submission"]["grade"] == "85"


def test_restore_last_manual_save(client):
    inst, stu = login(client, "drlee"), login(client, "alex")
    _, a = course_and_assignment(client, inst)
    url = f"/api/student/assignments/{a['id']}"
    client.put(f"{url}/draft", headers=stu, json={"content": "saved", "kind": "manual"})
    client.put(f"{url}/draft", headers=stu, json={"content": "autosaved later", "kind": "autosave"})
    r = client.post(f"{url}/restore", headers=stu, json={})
    assert r.json()["content"] == "saved"


def test_students_cannot_access_instructor_api(client):
    stu = login(client, "priya")
    assert client.get("/api/instructor/courses", headers=stu).status_code == 403


# ---------------------------------------------------------------- A/B experiments

def test_experiment_conditions_change_student_config(client):
    inst = login(client, "drlee")
    course, a = course_and_assignment(client, inst)
    exps = client.get(f"/api/instructor/courses/{course['id']}/experiments", headers=inst).json()
    venue = next(e for e in exps if e["assignment_id"] == a["id"])
    client.patch(f"/api/instructor/experiments/{venue['id']}", headers=inst, json={"status": "active"})
    exp = client.post(f"/api/instructor/experiments/{venue['id']}/assign", headers=inst, json={}).json()
    assert sorted(c["students"] for c in exp["conditions"]) == [2, 2, 2]  # balanced

    parts = client.get(f"/api/instructor/experiments/{venue['id']}/participants", headers=inst).json()
    seen = set()
    for p in parts:
        cfg = client.get(f"/api/instructor/assignments/{a['id']}/effective-config",
                         params={"student_id": p["id"]}, headers=inst).json()
        cond = next(c for c in exp["conditions"] if c["id"] == p["condition_id"])
        for mod, vals in cond["config"].items():
            for k, v in vals.items():
                assert cfg["config"][mod][k] == v
                assert cfg["provenance"][mod][k].startswith("experiment:")
        seen.add((cfg["config"]["on_demand_feedback"]["enabled"], cfg["config"]["realtime_feedback"]["enabled"]))
    assert seen == {(True, False), (False, True), (True, True)}

    # Student in the "real-time only" arm cannot request on-demand feedback.
    rt_only = next(c for c in exp["conditions"] if c["name"].startswith("B"))
    pid = next(p for p in parts if p["condition_id"] == rt_only["id"])
    stu = login(client, pid["username"])
    assert client.post(f"/api/student/assignments/{a['id']}/feedback", headers=stu,
                       json={"content": LONG_DRAFT}).status_code == 403

    # Manual move + per-student override still wins (most specific).
    client.put(f"/api/instructor/experiments/{venue['id']}/participants/{pid['id']}", headers=inst,
               json={"condition_id": exp["conditions"][0]["id"]})
    cfg = client.get(f"/api/instructor/assignments/{a['id']}/effective-config",
                     params={"student_id": pid["id"]}, headers=inst).json()
    assert cfg["config"]["on_demand_feedback"]["enabled"] is True


def test_experiment_needs_two_conditions(client):
    inst = login(client, "drlee")
    course, _ = course_and_assignment(client, inst)
    e = client.post(f"/api/instructor/courses/{course['id']}/experiments", headers=inst,
                    json={"name": "solo", "conditions": [{"name": "only"}]}).json()
    assert client.patch(f"/api/instructor/experiments/{e['id']}", headers=inst,
                        json={"status": "active"}).status_code == 422


def test_character_avatar_setting(client):
    """S15 character mode: instructor picks the animal; experiment conditions can vary it."""
    inst, stu = login(client, "drlee"), login(client, "priya")
    course, a = course_and_assignment(client, inst)
    url = f"/api/student/assignments/{a['id']}"
    assert client.get(url, headers=stu).json()["config"]["feedback_presentation"]["character"] == "owl"

    r = client.patch(f"/api/instructor/assignments/{a['id']}", headers=inst, json={"config": {
        "feedback_presentation": {"mode": "character", "character": "panda"}}})
    assert r.status_code == 200
    assert client.get(url, headers=stu).json()["config"]["feedback_presentation"]["character"] == "panda"
    assert client.patch(f"/api/instructor/assignments/{a['id']}", headers=inst, json={"config": {
        "feedback_presentation": {"character": "dragon"}}}).status_code == 422

    e = client.post(f"/api/instructor/courses/{course['id']}/experiments", headers=inst, json={
        "name": "avatars", "assignment_id": a["id"], "conditions": [
            {"name": "fox", "config": {"feedback_presentation": {"character": "fox"}}},
            {"name": "rabbit", "config": {"feedback_presentation": {"character": "rabbit"}}}]}).json()
    client.patch(f"/api/instructor/experiments/{e['id']}", headers=inst, json={"status": "active"})
    exp = client.post(f"/api/instructor/experiments/{e['id']}/assign", headers=inst, json={}).json()
    parts = client.get(f"/api/instructor/experiments/{e['id']}/participants", headers=inst).json()
    for p in parts:
        cond = next(c for c in exp["conditions"] if c["id"] == p["condition_id"])
        cfg = client.get(f"/api/instructor/assignments/{a['id']}/effective-config",
                         params={"student_id": p["id"]}, headers=inst).json()
        assert cfg["config"]["feedback_presentation"]["character"] == cond["name"]


# ---------------------------------------------------------------- reward & bandit

def _decision_for(feedback_id):
    with SessionLocal() as db:
        from app.models import FeedbackItem
        f = db.get(FeedbackItem, feedback_id)
        return db.get(BanditDecision, f.decision_id)


def _close_window(*feedback_ids, hours=25):
    """Move the student's first score back in time so the reward window has closed."""
    with SessionLocal() as db:
        from app.models import FeedbackItem
        for fid in feedback_ids:
            d = db.get(BanditDecision, db.get(FeedbackItem, fid).decision_id)
            d.student_scored_at = d.student_scored_at - timedelta(hours=hours)
        db.commit()


def _refresh(feedback_id):
    with SessionLocal() as db:
        from app.models import FeedbackItem
        from app.services.bandit import refresh_reward
        d = db.get(BanditDecision, db.get(FeedbackItem, feedback_id).decision_id)
        refresh_reward(db, d)
        db.commit()
    return _decision_for(feedback_id)


def test_student_score_window_then_bandit_update(client):
    inst, stu = login(client, "drlee"), login(client, "priya")
    course, a = course_and_assignment(client, inst)
    fb = client.post(f"/api/student/assignments/{a['id']}/feedback", headers=stu, json={"content": LONG_DRAFT}).json()
    d = _decision_for(fb["id"])
    assert d.reward_config["window_hours"] == 24 and d.reward_config["instructor_weight"] == 0.2
    score_url = f"/api/student/feedback/{fb['id']}/score"
    for bad in [0, 6, 3.5, True]:
        assert client.post(score_url, headers=stu, json={"score": bad}).status_code == 422
    assert client.post(score_url, headers=stu, json={"score": 2}).status_code == 200
    first = _decision_for(fb["id"]).student_scored_at
    assert client.post(score_url, headers=stu, json={"score": 5}).status_code == 200  # latest score wins
    d = _decision_for(fb["id"])
    assert d.student_score == 1.0 and d.student_scored_at == first and d.reward_status == "pending"

    # Instructor rating inside the window counts with weight b.
    client.put(f"/api/student/assignments/{a['id']}/draft", headers=stu,
               json={"content": LONG_DRAFT + "\n\nRevised paragraph.", "kind": "manual"})
    q = client.get(f"/api/instructor/courses/{course['id']}/review-queue", headers=inst).json()
    item = next(i for i in q["items"] if i["feedback"]["id"] == fb["id"])
    assert item["after"].endswith("Revised paragraph.")
    r = client.post(f"/api/instructor/feedback/{fb['id']}/rating", headers=inst, json={"rating": 3})
    assert r.json()["counted"] is True
    assert _decision_for(fb["id"]).reward_status == "pending"

    _close_window(fb["id"])
    state = client.get(f"/api/instructor/courses/{course['id']}/bandit", headers=inst).json()
    assert state["pending_update"]
    assert _decision_for(fb["id"]).reward_status == "pending"  # the preview changes nothing
    client.post(f"/api/instructor/courses/{course['id']}/bandit/update", headers=inst)
    d = _decision_for(fb["id"])
    assert d.reward_status == "final" and d.instructor_counted and abs(d.reward - (0.8 * 1 + 0.2 * 0.5)) < 1e-9
    state = client.get(f"/api/instructor/courses/{course['id']}/bandit", headers=inst).json()
    assert not state["pending_update"]
    arm = next(x for x in state["arms"] if x["arm"] == d.arm and x["context_key"] == d.context_key)
    assert arm["pulls"] == 1

    # After the window: changes are recorded but the reward stays.
    r = client.post(score_url, headers=stu, json={"score": 1})
    assert r.status_code == 200 and r.json()["student_score"] == 1
    r = client.post(f"/api/instructor/feedback/{fb['id']}/rating", headers=inst, json={"rating": 5})
    assert r.json()["counted"] is False
    d = _decision_for(fb["id"])
    assert abs(d.reward - 0.9) < 1e-9 and d.student_score == 1.0
    with SessionLocal() as db:
        scored = db.scalars(select(EventLog).where(EventLog.type == "feedback_scored")).all()
        assert [e.payload["counted"] for e in scored] == [True, True, False]


def test_instructor_rating_after_window_is_archived(client):
    inst, stu = login(client, "drlee"), login(client, "marcus")
    _, a = course_and_assignment(client, inst)
    fb = client.post(f"/api/student/assignments/{a['id']}/feedback", headers=stu, json={"content": LONG_DRAFT}).json()
    client.post(f"/api/student/feedback/{fb['id']}/score", headers=stu, json={"score": 4})
    _close_window(fb["id"])
    r = client.post(f"/api/instructor/feedback/{fb['id']}/rating", headers=inst, json={"rating": 1})
    assert r.json()["counted"] is False
    d = _decision_for(fb["id"])
    assert d.reward_status == "final" and d.reward == 0.75 and d.reward_formula == "student score"
    assert d.instructor_score == 0.0 and d.instructor_counted is False


def test_window_hours_zero_finalizes_on_score(client):
    inst, stu = login(client, "drlee"), login(client, "jordan")
    _, a = course_and_assignment(client, inst)
    client.patch(f"/api/instructor/assignments/{a['id']}", headers=inst,
                 json={"config": {"reward": {"window_hours": 0}}})
    fb = client.post(f"/api/student/assignments/{a['id']}/feedback", headers=stu, json={"content": LONG_DRAFT}).json()
    client.post(f"/api/student/feedback/{fb['id']}/score", headers=stu, json={"score": 3})
    d = _decision_for(fb["id"])
    assert d.reward_status == "final" and d.reward == 0.5


def test_unscored_feedback_skipped_at_submission(client):
    inst, stu = login(client, "drlee"), login(client, "sam")
    _, a = course_and_assignment(client, inst)
    base = f"/api/student/assignments/{a['id']}"
    client.patch(f"/api/instructor/assignments/{a['id']}", headers=inst, json={"config": {
        "on_demand_feedback": {"cooldown_seconds": 0}, "submission_rules": {"enabled": False}}})
    unscored = client.post(f"{base}/feedback", headers=stu, json={"content": LONG_DRAFT}).json()
    scored = client.post(f"{base}/feedback", headers=stu, json={"content": LONG_DRAFT}).json()
    client.post(f"/api/student/feedback/{scored['id']}/score", headers=stu, json={"score": 5})
    assert _decision_for(unscored["id"]).reward_status == "pending"  # no due date passed yet
    client.post(f"{base}/submit", headers=stu, json={"content": LONG_DRAFT})
    d = _decision_for(unscored["id"])
    assert d.reward_status == "skipped" and d.reward_formula == "no student score before deadline"
    # A score after the deadline is recorded but never counts.
    r = client.post(f"/api/student/feedback/{unscored['id']}/score", headers=stu, json={"score": 5})
    assert r.status_code == 200
    assert _decision_for(unscored["id"]).student_score is None
    # Scored before submission: the window keeps running and finalizes normally.
    assert _decision_for(scored["id"]).reward_status == "pending"
    _close_window(scored["id"])
    assert _refresh(scored["id"]).reward == 1.0


def test_unscored_feedback_skipped_after_due_date(client):
    inst, stu = login(client, "drlee"), login(client, "taylor")
    _, a = course_and_assignment(client, inst)
    fb = client.post(f"/api/student/assignments/{a['id']}/feedback", headers=stu, json={"content": LONG_DRAFT}).json()
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(tzinfo=None).isoformat()
    assert client.patch(f"/api/instructor/assignments/{a['id']}", headers=inst,
                        json={"due_date": past}).status_code == 200
    d = _refresh(fb["id"])
    assert d.reward_status == "skipped" and d.reward_formula == "no student score before deadline"


def test_helpful_rating_is_research_only(client):
    inst, stu = login(client, "drlee"), login(client, "alex")
    _, a = course_and_assignment(client, inst)
    client.patch(f"/api/instructor/assignments/{a['id']}", headers=inst,
                 json={"config": {"student_rating": {"enabled": True}, "reward": {"window_hours": 0}}})
    fb = client.post(f"/api/student/assignments/{a['id']}/feedback", headers=stu, json={"content": LONG_DRAFT}).json()
    r = client.post(f"/api/student/feedback/{fb['id']}/rating", headers=stu, json={"helpful": True})
    assert r.status_code == 200 and r.json()["student_helpful"] is True
    d = _decision_for(fb["id"])
    assert d.student_score is None and d.reward_status == "pending"


def test_student_score_module_off_and_condition_override(client):
    inst = login(client, "drlee")
    course, _ = course_and_assignment(client, inst)
    aid = client.post(f"/api/instructor/courses/{course['id']}/assignments", headers=inst,
                      json={"title": "Score A/B"}).json()["id"]
    # Off at the assignment layer: endpoint refuses, decision is skipped with a reason.
    client.patch(f"/api/instructor/assignments/{aid}", headers=inst,
                 json={"config": {"student_score": {"enabled": False}}})
    stu = login(client, "priya")
    fb = client.post(f"/api/student/assignments/{aid}/feedback", headers=stu, json={"content": LONG_DRAFT}).json()
    detail = client.get(f"/api/student/assignments/{aid}", headers=stu).json()
    assert detail["config"]["student_score"]["enabled"] is False
    assert client.post(f"/api/student/feedback/{fb['id']}/score", headers=stu,
                       json={"score": 5}).status_code == 403
    d = _decision_for(fb["id"])
    assert d.reward_status == "skipped" and d.reward_formula == "student score disabled"

    # An experiment condition turns it back on for its students (condition beats assignment).
    e = client.post(f"/api/instructor/courses/{course['id']}/experiments", headers=inst, json={
        "name": "score on/off", "assignment_id": aid, "conditions": [
            {"name": "scored", "config": {"student_score": {"enabled": True}}},
            {"name": "unscored", "config": {}}]}).json()
    client.patch(f"/api/instructor/experiments/{e['id']}", headers=inst, json={"status": "active"})
    exp = client.post(f"/api/instructor/experiments/{e['id']}/assign", headers=inst, json={}).json()
    scored_cond = next(c["id"] for c in exp["conditions"] if c["name"] == "scored")
    parts = client.get(f"/api/instructor/experiments/{e['id']}/participants", headers=inst).json()
    seen = set()
    for p in parts:
        s = login(client, p["username"])
        f = client.post(f"/api/student/assignments/{aid}/feedback", headers=s, json={"content": LONG_DRAFT})
        if f.status_code == 429:  # priya already asked inside the cooldown
            continue
        r = client.post(f"/api/student/feedback/{f.json()['id']}/score", headers=s, json={"score": 5})
        on = p["condition_id"] == scored_cond
        assert r.status_code == (200 if on else 403)
        assert _decision_for(f.json()["id"]).reward_status == ("pending" if on else "skipped")
        seen.add(on)
    assert seen == {True, False}
    results = client.get(f"/api/instructor/experiments/{e['id']}/results", headers=inst).json()
    by_name = {r["name"]: r for r in results}
    assert by_name["scored"]["scored_rate"] == 1.0 and by_name["scored"]["mean_student_score"] == 5
    assert by_name["unscored"]["skipped_rewards"] >= 1


def test_fixed_policy_and_fixed_prompt_source(client):
    inst, stu = login(client, "drlee"), login(client, "sam")
    _, a = course_and_assignment(client, inst)
    client.patch(f"/api/instructor/assignments/{a['id']}", headers=inst, json={"config": {
        "on_demand_feedback": {"style_policy": "fixed", "fixed_style": "socratic", "cooldown_seconds": 0}}})
    fb = client.post(f"/api/student/assignments/{a['id']}/feedback", headers=stu, json={"content": LONG_DRAFT}).json()
    d = _decision_for(fb["id"])
    assert d.arm == "socratic" and d.policy == "fixed" and d.probability == 1.0

    client.patch(f"/api/instructor/assignments/{a['id']}", headers=inst, json={"config": {
        "on_demand_feedback": {"source": "fixed_prompts", "cooldown_seconds": 0}}})
    fb = client.post(f"/api/student/assignments/{a['id']}/feedback", headers=stu, json={"content": LONG_DRAFT}).json()
    assert fb["source"] == "fixed_prompts"


def test_event_log_uses_pseudonyms(client):
    inst, stu = login(client, "drlee"), login(client, "priya")
    course, a = course_and_assignment(client, inst)
    client.put(f"/api/student/assignments/{a['id']}/draft", headers=stu, json={"content": "hello", "kind": "manual"})
    events = client.get(f"/api/instructor/courses/{course['id']}/events", headers=inst).json()
    assert events and all(e["pseudonym"].startswith(("S-", "I-")) for e in events)
    assert all("priya" not in str(e) for e in events)


def test_instructor_can_delete_course(client):
    inst = login(client, "drlee")
    created = client.post("/api/instructor/courses", headers=inst,
                          json={"code": "CS 1AA3", "title": "Scratch"}).json()
    cid = created["id"]
    assert client.delete(f"/api/instructor/courses/{cid}", headers=inst).json() == {"ok": True}
    assert client.get(f"/api/instructor/courses/{cid}", headers=inst).status_code == 404
    assert cid not in [c["id"] for c in client.get("/api/instructor/courses", headers=inst).json()]


def test_delete_course_clears_work_keeps_event_logs(client):
    inst, stu = login(client, "drlee"), login(client, "priya")
    course, a = course_and_assignment(client, inst)
    client.put(f"/api/student/assignments/{a['id']}/draft", headers=stu, json={"content": "hello", "kind": "manual"})
    cid = course["id"]
    assert client.delete(f"/api/instructor/courses/{cid}", headers=inst).status_code == 200
    assert client.get(f"/api/instructor/assignments/{a['id']}", headers=inst).status_code == 404
    with SessionLocal() as db:
        types = [e.type for e in db.scalars(select(EventLog).where(EventLog.course_id == cid))]
    assert "course_deleted" in types


def test_student_cannot_delete_course(client):
    inst, stu = login(client, "drlee"), login(client, "priya")
    course, _ = course_and_assignment(client, inst)
    assert client.delete(f"/api/instructor/courses/{course['id']}", headers=stu).status_code == 403


def test_instructor_can_delete_assignment(client):
    inst, stu = login(client, "drlee"), login(client, "priya")
    course, _ = course_and_assignment(client, inst)
    created = client.post(f"/api/instructor/courses/{course['id']}/assignments", headers=inst,
                          json={"title": "Scratch assignment"}).json()
    aid = created["id"]
    client.put(f"/api/student/assignments/{aid}/draft", headers=stu, json={"content": "hello", "kind": "manual"})
    assert client.delete(f"/api/instructor/assignments/{aid}", headers=inst).json() == {"ok": True}
    assert client.get(f"/api/instructor/assignments/{aid}", headers=inst).status_code == 404
    assert client.get(f"/api/instructor/courses/{course['id']}", headers=inst).status_code == 200
    leftover = [x["id"] for x in client.get(f"/api/instructor/courses/{course['id']}/assignments", headers=inst).json()]
    assert aid not in leftover
    with SessionLocal() as db:
        types = [e.type for e in db.scalars(select(EventLog).where(EventLog.assignment_id == aid))]
    assert "assignment_deleted" in types
    assert client.delete(f"/api/instructor/assignments/{leftover[0]}", headers=stu).status_code == 403
