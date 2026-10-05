import httpx

from jenllm.doctor import inspect_environment

CONFIG = {"backend": "mock"}
MODEL = {"base_url": "http://localhost:11434", "model": "test-model"}


def test_doctor_missing_model_is_failure():
    def handle(request):
        return httpx.Response(200, json={"version": "test"} if request.url.path.endswith(
            "version") else {"models": []})
    report = inspect_environment(CONFIG, MODEL, transport=httpx.MockTransport(handle))
    assert not report["ready"]
    assert next(c for c in report["checks"] if c["name"] == "model_installed")["ok"] is False


def test_doctor_offline_does_not_leak_server_details():
    def handle(request):
        return httpx.Response(500, text="private service details")
    report = inspect_environment(CONFIG, MODEL, transport=httpx.MockTransport(handle))
    assert not report["ready"]
    assert "private service" not in str(report)


def test_doctor_installed_records_digest():
    def handle(request):
        return httpx.Response(200, json={"version": "test"} if request.url.path.endswith(
            "version") else {"models": [{"name": "test-model", "digest": "abc"}]})
    report = inspect_environment(CONFIG, MODEL, transport=httpx.MockTransport(handle))
    assert report["ready"]
    assert report["checks"][-1]["digest"] == "abc"
