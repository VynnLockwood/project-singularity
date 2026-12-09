from scripts.progress import Progress


class Clock:
    t = 100.0

    def __call__(self):
        return self.t


def make():
    out, clock = [], Clock()
    return Progress(out.append, clock=clock), out, clock


def test_a_new_stage_and_a_log_line_are_written_at_once():
    p, out, _ = make()
    p.stage("parsing", total=50)
    p.log("Found 2 tables")
    assert [w["phase"] for w in out] == ["parsing", "parsing"]
    assert (out[0]["done"], out[0]["total"], out[0]["item"]) == (0, 50, None)
    assert out[1]["activity"][-1]["text"] == "Found 2 tables"
    assert out[1]["activity"][-1]["at"] and out[1]["stage_started"]


def test_counting_writes_at_most_twice_a_second():
    p, out, clock = make()
    p.stage("checking", total=1000)
    clock.t += 1
    for n in range(100):
        p.advance(n, "person")
    assert len(out) == 2
    clock.t += 0.5
    p.advance(200, "person")
    assert len(out) == 3 and out[-1]["done"] == 200 and out[-1]["item"] == "person"


def test_done_never_passes_total_and_reaching_it_is_always_written():
    p, out, _ = make()
    p.stage("reading", total=10)
    p.advance(25)
    assert out[-1]["done"] == 10


def test_only_the_last_twenty_activity_lines_are_kept():
    p, out, _ = make()
    p.stage("checking")
    for n in range(30):
        p.log(str(n))
    assert [a["text"] for a in out[-1]["activity"]] == [str(n) for n in range(10, 30)]


# ---- the check reports real counts -------------------------------------------------------------

import json

import pytest

from accounts.models import Role, User
from scripts import jobs, storage

SECRET = "zz-secret-value"
SQL = (
    "CREATE TABLE alpha (code text PRIMARY KEY);\nCREATE TABLE beta (code text PRIMARY KEY);\n"
    + "".join(f"INSERT INTO alpha (code) VALUES ('{SECRET}-{n}');\n" for n in range(1500))
    + "".join(f"INSERT INTO beta (code) VALUES ('{SECRET}-{n}');\n" for n in range(1000))
)


@pytest.fixture
def script_dir(settings, tmp_path):
    settings.SCRIPT_DIR = str(tmp_path / "scripts")


@pytest.mark.django_db
@pytest.mark.usefixtures("master", "script_dir")
def test_the_check_records_how_far_each_stage_got(monkeypatch):
    u = User.objects.create(username="ed@x.io", email="ed@x.io", role=Role.EDITOR)
    s = storage.save(u, "p.sql", SQL.encode())
    writes = []
    real = jobs._write
    monkeypatch.setattr(jobs, "_write", lambda i, key, d: (writes.append(d), real(i, key, d)))
    monkeypatch.setattr(jobs.subprocess, "Popen", lambda *a, **k: None)
    jobs.start(u, s.pk, None, "master")
    jobs.run(s.pk)
    s.refresh_from_db()
    assert s.report["state"] == "done" and s.report["ok"], s.report

    last = {}
    for w in writes:
        last[w["phase"]] = w
    assert list(last) == ["reading", "parsing", "checking", "linking", "dry_run"]
    assert last["reading"]["done"] == last["reading"]["total"] == s.size
    assert last["parsing"]["done"] == last["parsing"]["total"] > 0
    assert last["checking"]["done"] == 2500
    assert last["dry_run"]["done"] == last["dry_run"]["total"] == 2500
    log = [a["text"] for a in s.report["activity"]]
    assert "Checked alpha: 1,500 rows" in log and "Checked beta: 1,000 rows" in log
    assert SECRET not in json.dumps(writes) and SECRET not in json.dumps(s.report["activity"])
