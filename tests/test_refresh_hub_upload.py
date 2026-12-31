"""Both hub jobs upload through scripts/publish_docs.py and its retry (issue #402).

Each job's real `Publish to docs-hub` step runs against a local origin, a
stale live page, and the real download.py and publish_docs.py with only
urlopen and the backoff clock faked (tests/_hubfake.py).
"""
import os
import pathlib
import subprocess
import sys
import time

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "scripts"), str(ROOT / "scripts/ci")]

import _hubfake  # noqa: E402  # pylint: disable=wrong-import-position
import _workflowrun  # noqa: E402  # pylint: disable=wrong-import-position
import download  # noqa: E402  # pylint: disable=wrong-import-position
import publish_docs  # noqa: E402  # pylint: disable=wrong-import-position

WORKFLOW = yaml.safe_load((ROOT / ".github/workflows/refresh.yml").read_text(encoding="utf-8"))
JOBS = {
    "hub": ("frontier-models", "publish-payload/tree/out", {
        "slug": "ai-researcher/frontier-models",
        "title": "Frontier models — intelligence vs cost per task",
        "tags": "benchmarks,comparison,interactive,ai"}),
    "rankings-hub": ("trending-rankings", "rankings-page", {
        "slug": "ai-researcher/trending-rankings",
        "title": "Trending rankings — Hugging Face, OpenRouter & GitHub top 10 over time",
        "tags": "trending,rankings,ai"}),
}


def _git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True,
                          capture_output=True, text=True, timeout=60).stdout.strip()


def _caches(job):
    """The job's cache restore and save steps."""
    steps = {s["uses"].split("@", 1)[0]: s for s in WORKFLOW["jobs"][job]["steps"]
             if s.get("uses", "").startswith("actions/cache/")}
    return steps["actions/cache/restore"], steps["actions/cache/save"]


def _record_file(tmp_path, job):
    return tmp_path / "runner" / _caches(job)[0]["with"]["path"].removeprefix("${{ runner.temp }}/")


def _publish(tmp_path, job, code, fault=128, record=None, served=False):
    """Run the job's publish step once, its first ref fetch reporting `fault`; return (result, uploads)."""
    page_name, artifact, _ = JOBS[job]
    page = f"<html><body>{page_name}</body></html>\n"
    origin = tmp_path / "origin"
    (origin / "out").mkdir(parents=True)
    (origin / f"out/{page_name}.html").write_text(page, encoding="utf-8")
    _git(tmp_path, "init", "-q", "-b", "main", str(origin))
    for setting in (("user.name", "fixture"), ("user.email", "fixture@example.com"),
                    ("commit.gpgsign", "false")):
        _git(origin, "config", *setting)
    _git(origin, "add", "out")
    _git(origin, "commit", "-qm", "page")
    config = tmp_path / "gitconfig"
    _git(origin, "config", "--file", str(config),
         f"url.{origin.as_uri()}.insteadOf", "https://github.com/fixture/hub")
    runner = tmp_path / "runner"
    (runner / artifact).mkdir(parents=True)
    (runner / artifact / f"{page_name}.html").write_text(page, encoding="utf-8")
    (runner / "push-data").mkdir()
    (runner / "push-data/tip.txt").write_text(_git(origin, "rev-parse", "HEAD"), encoding="utf-8")
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "live.html").write_text(page if served else "previous page", encoding="utf-8")
    if record is not None:
        _record_file(tmp_path, job).write_text(record, encoding="utf-8")
    uploaded = _hubfake.install(stub)
    _workflowrun.write_git_stub(stub, fault, tmp_path / "git.log")
    env = {**os.environ, "PATH": str(stub) + os.pathsep + os.environ["PATH"],
           "RUNNER_TEMP": str(runner), "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
           "GITHUB_OUTPUT": str(tmp_path / "output"),
           "GITHUB_REPOSITORY": "fixture/hub", "GIT_CONFIG_GLOBAL": str(config),
           "GITHUB_WORKSPACE": str(ROOT), "DOCS_HUB_API_KEY": "fixture", "AI_RESEARCHER_LIVE_PAGE": str(stub / "live.html"),
           "AI_RESEARCHER_UPLOAD_CODE": code, "AI_RESEARCHER_UPLOAD_BODY": '{"error":"refused"}' if code == "400" else "{}"}
    entry = [s for s in WORKFLOW["jobs"][job]["steps"] if s.get("name") == "Publish to docs-hub"]
    assert len(entry) == 1
    return _workflowrun.run_step(tmp_path, entry[0], env), _hubfake.uploads(uploaded)


@pytest.mark.skipif(os.name == "nt", reason="workflow shell runs on Ubuntu")
@pytest.mark.parametrize("job", sorted(JOBS))
def test_a_transient_5xx_is_retried_and_the_page_uploaded(tmp_path, job):
    done, uploads = _publish(tmp_path, job, "503,200")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "retrying in 5s" in done.stderr
    assert len((tmp_path / "git.log").read_text(encoding="utf-8").splitlines()) == 2  # exit 128 reran the fetch
    page_name, _, fields = JOBS[job]
    assert len(uploads) == 2
    for upload in uploads:
        assert upload == {
            "key": "fixture", "timeout": publish_docs.UPLOAD_TIMEOUT,
            "fields": {**fields, "project": "ai-researcher", "from": "ai-researcher"},
            "filename": f"{page_name}.html", "type": "text/html",
            "page": f"<html><body>{page_name}</body></html>\n"}


def _written(tmp_path, name):
    path = tmp_path / name
    return path.read_text(encoding="utf-8") if path.exists() else ""


@pytest.mark.skipif(os.name == "nt", reason="workflow shell runs on Ubuntu")
@pytest.mark.parametrize("job", sorted(JOBS))
def test_a_refusal_fails_the_step_at_once_with_the_hubs_body(tmp_path, job):
    done, uploads = _publish(tmp_path, job, "400")
    assert done.returncode == 1, done.stdout + done.stderr
    assert len(uploads) == 1
    assert "publish failed: HTTP 400" in done.stderr
    assert '{"error":"refused"}' in done.stderr
    assert not _record_file(tmp_path, job).exists() and not _written(tmp_path, "output")


@pytest.mark.skipif(os.name == "nt", reason="workflow shell runs on Ubuntu")
@pytest.mark.parametrize("job", sorted(JOBS))
@pytest.mark.parametrize("age, code", [(None, 0), (3600, 1)])
def test_an_unanswered_window_is_green_first_and_red_later(tmp_path, job, age, code):
    earlier = int(time.time()) - (age or 0)
    done, uploads = _publish(tmp_path, job, "transport", record=f"{earlier} {earlier}\n" if age else None)
    assert (done.returncode, len(uploads)) == (code, 8), done.stdout + done.stderr
    assert "publish failed after 8 attempts in 255s: cannot reach" in done.stderr
    assert _written(tmp_path, "output") == "outage-changed=true\n"
    assert int(_record_file(tmp_path, job).read_text(encoding="utf-8").split()[0]) >= earlier
    if code:
        assert "unavailable since" in done.stderr
    else:
        for said in (done.stdout.split("::warning::")[1], _written(tmp_path, "summary")):
            assert JOBS[job][2]["slug"] in said and "Connection reset" in said and "next hourly run" in said and "<" not in said


@pytest.mark.skipif(os.name == "nt", reason="workflow shell runs on Ubuntu")
@pytest.mark.parametrize("job", sorted(JOBS))
@pytest.mark.parametrize("record, output", [("1 2\n", "outage-changed=true\n"), ("", "")])
def test_a_hub_already_serving_the_page_clears_the_record(tmp_path, job, record, output):
    done, uploads = _publish(tmp_path, job, "200", record=record, served=True)
    assert (done.returncode, uploads) == (0, []), done.stdout + done.stderr
    assert (_record_file(tmp_path, job).read_text(encoding="utf-8"), _written(tmp_path, "output")) == ("", output)


@pytest.mark.parametrize("job", sorted(JOBS))
def test_the_outage_record_is_carried_across_runs(job):
    steps = WORKFLOW["jobs"][job]["steps"]
    restore, save = _caches(job)
    [publish] = [s for s in steps if s.get("name") == "Publish to docs-hub"]
    assert "if" not in restore
    assert steps.index(restore) < steps.index(publish) < steps.index(save)
    # A red publish step must still save, or the next run cannot tell how long the outage has lasted.
    assert save["if"] == f"!cancelled() && steps.{publish['id']}.outputs.outage-changed == 'true'"
    assert save["with"]["path"] == restore["with"]["path"]
    prefix = restore["with"]["restore-keys"]
    assert save["with"]["key"].startswith(prefix) and restore["with"]["key"].startswith(prefix)
    others = [_caches(other)[0]["with"]["restore-keys"] for other in JOBS if other != job]
    assert not any(other.startswith(prefix) or prefix.startswith(other) for other in others)


@pytest.mark.skipif(os.name == "nt", reason="workflow shell runs on Ubuntu")
@pytest.mark.parametrize("job", sorted(JOBS))
def test_a_ref_fetch_failing_otherwise_is_not_rerun(tmp_path, job):
    done, uploads = _publish(tmp_path, job, "200", fault=1)  # rankings-hub concedes, hub fails red
    fetches = (tmp_path / "git.log").read_text(encoding="utf-8").splitlines()
    assert (done.returncode, uploads, len(fetches)) == ({"hub": 1, "rankings-hub": 0}[job], [], 1)


@pytest.mark.parametrize("job", sorted(JOBS))
def test_each_hub_checks_out_the_client_and_outlasts_its_retry(job):
    steps = WORKFLOW["jobs"][job]["steps"]
    names = [s.get("name") for s in steps]
    checkouts = [i for i, s in enumerate(steps) if s.get("uses", "").startswith("actions/checkout@")]
    assert len(checkouts) == 1 and checkouts[0] < names.index("Publish to docs-hub")
    # Each artifact's 75 s of pauses, then the ref fetch's window, the live page's and the upload's, whose last
    # attempt may wait its whole timeout.
    artifacts = sum(s.get("uses") == _workflowrun.DOWNLOAD_ARTIFACT for s in steps)
    assert artifacts and WORKFLOW["jobs"][job]["timeout-minutes"] * 60 > (
        75 * artifacts + 3 * download.WINDOW_SECONDS + publish_docs.UPLOAD_TIMEOUT)
