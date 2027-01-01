"""Whole batch runs: the real code with an in-memory Firestore and a stand-in for the Gemini Batch API."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from google.genai import errors

from analyzer.src import firebase_client, gemini_client, main
from analyzer.src.batch_api import import_results, prepare, submit
from analyzer.tests.fake_firestore import FakeFirestore

CHANNEL_ID = "UC" + "a" * 22
GOOD = {"candidates": [{"content": {"parts": [{"text": '{"hooks": {"primaryHook": "curiosity"}}'}]}}]}
BLOCKED = {"candidates": [{"finishReason": "SAFETY"}]}


class FakeBatchApi:
    """Answers every submitted request, except for the videos listed in `blocked`."""

    def __init__(self):
        self.files = {}
        self.jobs = []
        self.blocked = set()
        self.row_errors = {}
        self.lookup_error = None
        self.download_error = None
        self.dropped_rows = 0

    def upload(self, path, _display_name):
        name = f"files/{len(self.files)}"
        self.files[name] = [json.loads(line)["key"] for line in Path(path).read_text().splitlines()]
        return name

    def create(self, _model, file_name):
        self.jobs.append(SimpleNamespace(name=f"batches/{len(self.jobs)}", keys=self.files[file_name]))
        return SimpleNamespace(name=self.jobs[-1].name, state="JOB_STATE_PENDING")

    def finished(self, name, **_options):
        if self.lookup_error:
            raise self.lookup_error
        return SimpleNamespace(
            state="JOB_STATE_SUCCEEDED", dest=SimpleNamespace(file_name=name.replace("batches", "results"))
        )

    def download(self, name, output_path):
        if self.download_error:
            raise self.download_error
        keys = self.jobs[int(name.split("/")[1])].keys
        rows = [
            {"key": key, "error": self.row_errors[key[25:36]]}
            if key[25:36] in self.row_errors
            else {"key": key, "response": BLOCKED if key[25:36] in self.blocked else GOOD}
            for key in keys
        ]
        Path(output_path).write_text("\n".join(json.dumps(row) for row in rows[: len(rows) - self.dropped_rows]))
        return output_path

    def times_submitted(self, video_id):
        return sum(key[25:36] == video_id for job in self.jobs for key in job.keys)


@pytest.fixture
def db(monkeypatch):
    fake = FakeFirestore()
    monkeypatch.setattr(firebase_client, "get_db", lambda: fake)
    return fake


@pytest.fixture
def api(monkeypatch, tmp_path, db):
    fake = FakeBatchApi()
    monkeypatch.setattr(prepare.config, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(submit, "upload_jsonl_file", fake.upload)
    monkeypatch.setattr(submit, "create_batch_job", fake.create)
    monkeypatch.setattr(submit, "poll_batch_job", fake.finished)
    monkeypatch.setattr(import_results, "get_batch_job_status", fake.finished)
    monkeypatch.setattr(import_results, "download_result_file", fake.download)
    return fake


def video_id(index):
    return f"{index:011}"


def add_videos(db, count):
    db.collection("channels").document(CHANNEL_ID).set({"title": "Kitchen", "analyzeEnabled": True})
    videos = db.collection("channels").document(CHANNEL_ID).collection("videos")
    for index in range(count):
        videos.document(video_id(index)).set({"title": f"Recipe {index}", "description": "Steps", "viewCount": 1})


def analyzed(db):
    return {path[3] for path in db.documents if path[-2:] == ("analysis", "title_description")}


def options(**changes):
    values = {
        "phase": "all",
        "type": "title_description",
        "loop": True,
        "channel": None,
        "batch_size": 25,
        "poll_interval": 1,
        "job_name": None,
        "retry_failed": False,
    }
    return SimpleNamespace(**{**values, **changes})


def only_job(db):
    (job,) = [data for path, data in db.documents.items() if path[0] == "batch_jobs"]
    return job


def test_the_loop_goes_on_after_one_blocked_result(db, api):
    add_videos(db, 60)
    api.blocked = {video_id(3)}

    assert main.run_batch_mode(options()) is True

    assert analyzed(db) == {video_id(index) for index in range(60)} - {video_id(3)}
    assert [len(job.keys) for job in api.jobs] == [25, 25, 10]


def test_a_video_that_is_always_blocked_is_left_out_after_three_tries(db, api):
    add_videos(db, 2)
    api.blocked = {video_id(0)}

    for _run in range(5):
        main.run_batch_mode(options())

    assert api.times_submitted(video_id(0)) == 3
    assert api.times_submitted(video_id(1)) == 1

    main.run_batch_mode(options(retry_failed=True))
    assert api.times_submitted(video_id(0)) == 4


def test_the_loop_stops_when_a_whole_batch_brought_nothing(db, api):
    add_videos(db, 60)
    api.blocked = {video_id(index) for index in range(60)}

    assert main.run_batch_mode(options()) is False

    assert len(api.jobs) == 1


def test_the_loop_reads_every_video_only_once(db, api):
    add_videos(db, 500)
    db.reads = 0

    main.run_batch_mode(options())

    assert len(analyzed(db)) == 500
    # Preparing reads each video and its analysis, importing reads the texts of the videos in the file.
    assert db.reads < 3 * 500 + 300


@pytest.mark.parametrize("code", [403, 404])
def test_a_job_whose_results_are_gone_does_not_block_later_runs(db, api, code):
    add_videos(db, 3)
    api.download_error = errors.ClientError(code, {"error": {"message": "File not found or no permission"}})

    assert main.run_batch_mode(options(loop=False)) is False
    assert "importFailed" in only_job(db)
    assert only_job(db)["importedAt"] is None

    api.download_error = None
    assert main.run_batch_mode(options(loop=False)) is True
    assert len(api.jobs) == 2
    assert len(analyzed(db)) == 3


def test_a_job_that_gemini_no_longer_has_is_closed(db, api):
    add_videos(db, 3)
    api.lookup_error = errors.ClientError(404, {"error": {"message": "Job not found"}})
    assert main.run_batch_mode(options(loop=False)) is False
    assert only_job(db)["state"] == "JOB_STATE_FAILED"
    assert "404" in only_job(db)["error"]

    api.lookup_error = None
    assert main.run_batch_mode(options(loop=False)) is True
    assert len(api.jobs) == 2
    assert len(analyzed(db)) == 3


@pytest.mark.parametrize("code", [401, 403])
@pytest.mark.parametrize("finished_phases", [["prepare", "submit"], ["prepare", "submit", "poll"]])
def test_a_refused_key_closes_no_job(db, api, capsys, code, finished_phases):
    add_videos(db, 3)
    for phase in finished_phases:
        assert main.run_batch_mode(options(phase=phase)) is True
    state = only_job(db)["state"]

    api.lookup_error = errors.ClientError(code, {"error": {"message": "Permission denied"}})
    assert main.run_batch_mode(options(loop=False)) is False
    assert only_job(db)["state"] == state
    assert "importFailed" not in only_job(db)
    assert "API key" in only_job(db)["error"]
    assert "API key" in capsys.readouterr().out

    api.lookup_error = None
    assert main.run_batch_mode(options(loop=False)) is True
    assert len(api.jobs) == 1
    assert len(analyzed(db)) == 3
    assert only_job(db)["error"] is None


@pytest.mark.parametrize(("code", "times"), [(503, 5), (429, 5), (400, 3), (3, 3)])
def test_only_an_invalid_request_counts_as_an_unusable_answer(db, api, code, times):
    add_videos(db, 2)
    api.row_errors = {video_id(0): {"code": code, "message": "No answer"}}

    for _run in range(5):
        main.run_batch_mode(options())

    assert api.times_submitted(video_id(0)) == times
    assert analyzed(db) == {video_id(1)}


def test_a_short_outage_does_not_give_up_the_results(db, api):
    add_videos(db, 3)
    api.download_error = errors.ServerError(503, {"error": {"message": "Try again"}})
    assert main.run_batch_mode(options(loop=False)) is False

    api.download_error = None
    assert main.run_batch_mode(options(loop=False)) is True
    assert len(api.jobs) == 1
    assert len(analyzed(db)) == 3


def test_a_result_file_that_stays_incomplete_is_final_the_second_time(db, api):
    add_videos(db, 3)
    api.dropped_rows = 1

    assert main.run_batch_mode(options(loop=False)) is False
    assert "importFailed" not in only_job(db)
    assert main.run_batch_mode(options(loop=False)) is False
    assert "importFailed" in only_job(db)

    api.dropped_rows = 0
    assert main.run_batch_mode(options(loop=False)) is True
    assert api.jobs[1].keys == [f"{CHANNEL_ID}_{video_id(2)}_title_description"]


def test_a_prepared_file_is_submitted_only_once(db, api):
    add_videos(db, 3)
    main.run_batch_mode(options(phase="prepare"))
    main.run_batch_mode(options(phase="submit"))
    main.run_batch_mode(options(phase="submit"))

    assert len(api.jobs) == 1
    assert Path(only_job(db)["jsonlPath"]).is_file()


def test_a_file_can_be_submitted_again_when_no_job_was_created(monkeypatch, db, api):
    add_videos(db, 3)
    main.run_batch_mode(options(phase="prepare"))
    monkeypatch.setattr(submit, "create_batch_job", lambda *_args: (_ for _ in ()).throw(ConnectionError("offline")))
    assert main.run_batch_mode(options(phase="submit")) is False

    monkeypatch.setattr(submit, "create_batch_job", api.create)
    assert main.run_batch_mode(options(phase="submit")) is True
    assert len(api.jobs) == 1


def test_an_open_job_stops_the_preparation_and_the_submission_of_its_videos(db, api, capsys):
    add_videos(db, 3)
    main.run_batch_mode(options(phase="prepare"))
    prepared = next(Path(prepare.config.PROJECT_ROOT, "data", "batch").glob("*.jsonl"))
    content = prepared.read_text()
    main.run_batch_mode(options(phase="submit"))
    prepared.write_text(content)

    for finished_phase in ("submit", "poll"):
        main.run_batch_mode(options(phase=finished_phase))
        assert main.run_batch_mode(options(phase="prepare")) is False
        assert main.run_batch_mode(options(phase="submit")) is False
        assert "batches/0" in capsys.readouterr().out
    assert len(api.jobs) == 1

    main.run_batch_mode(options(phase="import"))
    add_videos(db, 4)
    assert main.run_batch_mode(options(phase="prepare")) is True
    assert main.run_batch_mode(options(phase="submit")) is True
    assert api.jobs[1].keys == [f"{CHANNEL_ID}_{video_id(3)}_title_description"]


def test_a_left_over_file_is_not_paid_for_later(monkeypatch, db, api):
    add_videos(db, 3)
    left_over = Path(prepare.config.PROJECT_ROOT, "data", "batch", "batch_title_description_20260101_000000.jsonl")
    quota_error = errors.ClientError(429, {"error": {"message": "Quota exhausted"}})
    monkeypatch.setattr(submit, "create_batch_job", lambda *_args: (_ for _ in ()).throw(quota_error))
    assert main.run_batch_mode(options(loop=False)) is False
    next(left_over.parent.glob("*.jsonl")).rename(left_over)

    monkeypatch.setattr(submit, "create_batch_job", api.create)
    assert main.run_batch_mode(options(loop=False)) is True
    main.run_batch_mode(options(phase="submit"))
    assert [api.times_submitted(video_id(index)) for index in range(3)] == [1, 1, 1]


@pytest.mark.parametrize("failures", [2, 3])
def test_a_paid_job_is_not_lost_when_firestore_does_not_answer(monkeypatch, db, api, capsys, failures):
    add_videos(db, 3)
    save = submit.save_batch_job
    answers = iter([ConnectionError("Firestore is down")] * failures)

    def save_when_firestore_answers(*arguments):
        for error in answers:
            raise error
        save(*arguments)

    monkeypatch.setattr(submit, "save_batch_job", save_when_firestore_answers)
    monkeypatch.setattr(submit.time, "sleep", lambda _seconds: None)

    first_run = main.run_batch_mode(options(loop=False))
    if failures == submit.SAVE_ATTEMPTS:
        assert first_run is False
        assert "batches/0" in capsys.readouterr().out
        assert main.run_batch_mode(options(loop=False)) is True

    assert len(api.jobs) == 1
    assert len(analyzed(db)) == 3
    assert only_job(db)["importedAt"]
    assert not list(Path(submit.config.PROJECT_ROOT, "data", "batch").glob(f"*{submit.UNSAVED_JOB_SUFFIX}"))


def test_a_half_written_file_is_never_submitted(monkeypatch, db, api):
    add_videos(db, 3)
    build = prepare._build_request

    def interrupted(analysis_type, channel_id, current_id, video):
        if current_id == video_id(2):
            raise KeyboardInterrupt
        return build(analysis_type, channel_id, current_id, video)

    monkeypatch.setattr(prepare, "_build_request", interrupted)
    with pytest.raises(KeyboardInterrupt):
        main.run_batch_mode(options(phase="prepare"))

    main.run_batch_mode(options(phase="submit"))
    assert api.jobs == []


def test_a_job_is_not_imported_as_the_wrong_type(db, api):
    add_videos(db, 3)
    main.run_batch_mode(options(phase="prepare"))
    main.run_batch_mode(options(phase="submit"))
    name = only_job(db)["jobName"]

    assert main.run_batch_mode(options(phase="import", type="thumbnail", job_name=name)) is False
    assert only_job(db)["importedAt"] is None

    assert main.run_batch_mode(options(phase="import", job_name=name)) is True
    assert len(analyzed(db)) == 3


def test_a_job_with_only_unknown_keys_is_not_marked_as_imported(db, api):
    add_videos(db, 3)
    main.run_batch_mode(options(phase="prepare"))
    main.run_batch_mode(options(phase="submit"))
    del db.documents[("channels", CHANNEL_ID)]

    assert main.run_batch_mode(options(phase="import", job_name=only_job(db)["jobName"])) is False
    assert only_job(db)["importedAt"] is None
    assert "importFailed" in only_job(db)


@pytest.fixture
def run_main(monkeypatch, db):
    monkeypatch.setattr(main, "validate_config", lambda: True)
    monkeypatch.setattr(main, "initialize_firebase", lambda: None)
    monkeypatch.setattr(main, "test_connection", lambda: True)

    def run(*arguments):
        monkeypatch.setattr(sys, "argv", ["analyzer", *arguments])
        try:
            main.main()
        except SystemExit as stop:
            return stop.code or 0
        return 0

    return run


@pytest.mark.parametrize("loop", [[], ["--loop"]])
def test_the_program_reports_a_failed_batch_to_the_shell(db, api, run_main, capsys, loop):
    add_videos(db, 3)
    api.blocked = {video_id(index) for index in range(3)}

    assert run_main("--mode", "batch", "--type", "title_description", *loop) == 1
    assert "Analysis Complete" not in capsys.readouterr().out


def test_the_program_ends_well_when_the_batches_worked(db, api, run_main, capsys):
    add_videos(db, 3)
    assert run_main("--mode", "batch", "--type", "title_description") == 0
    assert "Analysis Complete" in capsys.readouterr().out
    assert run_main("--mode", "batch", "--type", "title_description") == 0, "nothing left to do is no failure"


@pytest.mark.parametrize("arguments", [["--mode", "batch", "--limit", "5"], ["--limit", "0"], ["--limit", "-1"]])
def test_a_limit_without_effect_is_refused(monkeypatch, db, api, run_main, capsys, arguments):
    add_videos(db, 6)
    monkeypatch.setattr("analyzer.src.processors.batch.time.sleep", lambda _seconds: None)
    monkeypatch.setattr("analyzer.src.processors.batch.BatchProcessor._analyze_video", lambda *_args: {})
    assert run_main("--type", "title_description", *arguments) == 2
    assert "--limit" in capsys.readouterr().err
    assert api.jobs == []


@pytest.mark.parametrize("error", [gemini_client.GeminiRateLimitError, gemini_client.GeminiAccessError])
@pytest.mark.parametrize(("answers", "calls", "code"), [("+-----++", 6, 1), ("----+----", 9, 0)])
def test_single_video_mode_stops_after_five_quota_or_key_errors_in_a_row(
    monkeypatch, db, run_main, capsys, error, answers, calls, code
):
    add_videos(db, len(answers))
    monkeypatch.setattr("analyzer.src.processors.batch.time.sleep", lambda _seconds: None)
    seen = []

    def analyze(_self, _channel_id, video):
        seen.append(video["id"])
        if answers[int(video["id"])] == "-":
            raise error("Refused by Gemini")
        return {}

    monkeypatch.setattr("analyzer.src.processors.batch.BatchProcessor._analyze_video", analyze)
    assert run_main("--type", "title_description") == code
    assert len(seen) == calls
    assert ("Refused by Gemini" in capsys.readouterr().out) is bool(code)


@pytest.mark.parametrize("channel", [[], ["--channel", CHANNEL_ID]])
@pytest.mark.parametrize("analysis_type", ["all", "title_description"])
@pytest.mark.parametrize(("failing", "code"), [(3, 1), (2, 0)])
def test_single_video_mode_fails_only_when_no_video_worked(
    monkeypatch, db, run_main, channel, analysis_type, failing, code
):
    add_videos(db, 3)
    monkeypatch.setattr("analyzer.src.processors.batch.time.sleep", lambda _seconds: None)

    def analyze(_self, _channel_id, video):
        if int(video["id"]) < failing:
            raise ConnectionError("offline")
        return {}

    monkeypatch.setattr("analyzer.src.processors.batch.BatchProcessor._analyze_video", analyze)
    assert run_main("--type", analysis_type, *channel) == code
