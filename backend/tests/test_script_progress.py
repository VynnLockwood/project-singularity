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
