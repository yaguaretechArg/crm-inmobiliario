"""Uptime monitoring: GET /health/db and the health check Lambda that calls it (healthcheck/healthcheck.py),
and that the alarm in template.yaml watches exactly the metric the check publishes."""

import socket
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
import uvicorn
import yaml
from fastapi.testclient import TestClient

import healthcheck
from crm_api.db import Database
from crm_api.main import create_app
from crm_api.settings import Settings

from .contract import assert_problem

TEMPLATE = Path(__file__).resolve().parents[1] / "template.yaml"
ENV = {"HEALTH_URL": "", "METRIC_NAMESPACE": "CrmInmobiliario/Api", "METRIC_STACK": "crm-inmobiliario-api-test"}


class FakeCloudWatch:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail = fail

    def put_metric_data(self, **kwargs: Any) -> None:
        if self.fail:
            raise RuntimeError("CloudWatch is down")
        self.calls.append(kwargs)


@pytest.fixture
def serve() -> Iterator[Callable[[int, bytes, float], str]]:
    """A local server answering every GET with (status, body) after a delay; returns its URL."""
    servers: list[ThreadingHTTPServer] = []

    def _serve(status: int, body: bytes, delay: float = 0) -> str:
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                time.sleep(delay)
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: Any) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_address[1]}/health/db"

    yield _serve
    for server in servers:
        server.shutdown()
        server.server_close()


class TestHealthDbRoute:
    def test_answers_ok_when_the_database_answers(self, client: TestClient) -> None:
        r = client.get("/health/db")
        assert r.status_code == 200, r.text
        assert r.json() == {"status": "ok"}

    def test_a_database_that_does_not_answer_is_503_while_health_stays_ok(self, settings: Settings) -> None:
        db = Database("postgresql://nobody@127.0.0.1:9/none")  # any connection attempt fails
        try:
            with TestClient(create_app(settings=settings, db=db), raise_server_exceptions=False) as c:
                assert c.get("/health").status_code == 200  # the deploy check does not touch the database
                assert_problem(c.get("/health/db"), 503, "unavailable")
        finally:
            db.close()

    def test_it_is_not_in_the_published_route_list(self, client: TestClient) -> None:
        assert "/health/db" not in client.app.openapi()["paths"]  # type: ignore[attr-defined]


class TestCheck:
    def test_a_200_with_status_ok_is_healthy(self, serve: Callable[..., str]) -> None:
        healthy, detail = healthcheck.check(serve(200, b'{"status": "ok"}'))
        assert healthy, detail

    @pytest.mark.parametrize(
        ("status", "body", "expected"),
        [
            (503, b'{"code": "unavailable"}', "HTTP 503"),
            (500, b"", "HTTP 500"),
            (200, b"<html>gateway page</html>", "unexpected body"),
            (200, b'{"status": "degraded"}', "unexpected body"),
            (200, b'{"status": "ok", "extra": 1}', "unexpected body"),
            (204, b"", "unexpected body"),
        ],
    )
    def test_anything_else_is_unhealthy(
        self, serve: Callable[..., str], status: int, body: bytes, expected: str
    ) -> None:
        healthy, detail = healthcheck.check(serve(status, body))
        assert not healthy
        assert expected in detail

    def test_a_server_that_does_not_answer_in_time_is_unhealthy(self, serve: Callable[..., str]) -> None:
        url = serve(200, b'{"status": "ok"}', 5)
        started = time.monotonic()
        healthy, detail = healthcheck.check(url, timeout=0.3)
        assert not healthy
        assert "no answer" in detail
        assert time.monotonic() - started < 3

    def test_a_closed_port_is_unhealthy(self) -> None:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]  # closed when the block ends: nothing listens there
        healthy, detail = healthcheck.check(f"http://127.0.0.1:{port}/health/db", timeout=2)
        assert not healthy
        assert "no answer" in detail

    @pytest.mark.parametrize("url", ["http://example.com/health/db", "file:///etc/passwd", "ftp://x/health"])
    def test_only_https_is_called(self, url: str) -> None:
        healthy, detail = healthcheck.check(url)
        assert not healthy
        assert "not https" in detail


class TestHandler:
    def test_publishes_1_when_healthy_and_0_when_not(
        self, serve: Callable[..., str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name, value in ENV.items():
            monkeypatch.setenv(name, value)
        for status, body, value in [(200, b'{"status": "ok"}', 1), (503, b"{}", 0)]:
            monkeypatch.setenv("HEALTH_URL", serve(status, body))
            cloudwatch = FakeCloudWatch()
            result = healthcheck.handler({}, None, cloudwatch=cloudwatch)
            assert result["healthy"] is (value == 1)
            [call] = cloudwatch.calls
            assert call["Namespace"] == "CrmInmobiliario/Api"
            [datum] = call["MetricData"]
            assert datum["MetricName"] == "HealthCheckSucceeded"
            assert datum["Dimensions"] == [{"Name": "Stack", "Value": "crm-inmobiliario-api-test"}]
            assert datum["Value"] == value

    def test_a_failure_to_publish_fails_the_run(
        self, serve: Callable[..., str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # No data point then, which the alarm counts as down: a broken checker is not silence.
        for name, value in ENV.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("HEALTH_URL", serve(200, b'{"status": "ok"}'))
        with pytest.raises(RuntimeError, match="CloudWatch is down"):
            healthcheck.handler({}, None, cloudwatch=FakeCloudWatch(fail=True))


def test_the_check_against_the_real_app_and_database(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """The whole chain: the checker calls the real app over HTTP, and the app queries the test database."""
    db = Database(settings.database_url)
    server = uvicorn.Server(
        uvicorn.Config(create_app(settings=settings, db=db), host="127.0.0.1", port=0, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            assert time.monotonic() < deadline, "uvicorn did not start"
            time.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        for name, value in ENV.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("HEALTH_URL", f"http://127.0.0.1:{port}/health/db")
        cloudwatch = FakeCloudWatch()
        result = healthcheck.handler({}, None, cloudwatch=cloudwatch)
        assert result["healthy"], result["detail"]
        assert cloudwatch.calls[0]["MetricData"][0]["Value"] == 1
    finally:
        server.should_exit = True
        thread.join(10)
        db.close()


class _CfnLoader(yaml.SafeLoader):
    """Reads CloudFormation's short tags (!Ref, !Sub...) as {"Ref": ...}, {"Fn::Sub": ...}."""


def _cfn_tag(loader: yaml.SafeLoader, suffix: str, node: yaml.Node) -> Any:
    key = "Ref" if suffix == "Ref" else f"Fn::{suffix}"
    if isinstance(node, yaml.ScalarNode):
        return {key: loader.construct_scalar(node)}
    if isinstance(node, yaml.SequenceNode):
        return {key: loader.construct_sequence(node)}
    return {key: loader.construct_mapping(node)}  # type: ignore[arg-type]


_CfnLoader.add_multi_constructor("!", _cfn_tag)


@pytest.fixture(scope="module")
def resources() -> dict[str, Any]:
    return yaml.load(TEMPLATE.read_text(), Loader=_CfnLoader)["Resources"]  # type: ignore[no-any-return]  # noqa: S506 (SafeLoader subclass)


class TestTemplate:
    def test_the_down_alarm_watches_what_the_check_publishes(self, resources: dict[str, Any]) -> None:
        env = resources["HealthCheckFunction"]["Properties"]["Environment"]["Variables"]
        alarm = resources["ApiDownAlarm"]["Properties"]
        assert alarm["Namespace"] == env["METRIC_NAMESPACE"]
        assert alarm["MetricName"] == healthcheck.METRIC_NAME
        assert alarm["Dimensions"] == [{"Name": "Stack", "Value": env["METRIC_STACK"]}]
        policy = resources["HealthCheckFunction"]["Properties"]["Policies"][0]["Statement"][0]
        assert policy["Condition"]["StringEquals"]["cloudwatch:namespace"] == env["METRIC_NAMESPACE"]

    def test_the_check_calls_the_route_through_this_stack_gateway(self, resources: dict[str, Any]) -> None:
        url = resources["HealthCheckFunction"]["Properties"]["Environment"]["Variables"]["HEALTH_URL"]["Fn::Sub"]
        assert url.startswith("https://${HttpApi}.execute-api.")
        assert url.endswith("/health/db")

    def test_silence_counts_as_down(self, resources: dict[str, Any]) -> None:
        # A stopped schedule or a failing checker publishes nothing: that must alarm, not look healthy.
        assert resources["ApiDownAlarm"]["Properties"]["TreatMissingData"] == "breaching"

    def test_the_check_outlasts_its_request(self, resources: dict[str, Any]) -> None:
        assert resources["HealthCheckFunction"]["Properties"]["Timeout"] > healthcheck.REQUEST_TIMEOUT_S

    def test_every_alarm_notifies_the_topic(self, resources: dict[str, Any]) -> None:
        alarms = {name: r for name, r in resources.items() if r["Type"] == "AWS::CloudWatch::Alarm"}
        assert set(alarms) == {"ApiDownAlarm", "ApiErrorsAlarm", "SesBounceRateAlarm", "SesComplaintRateAlarm"}
        for name, alarm in alarms.items():
            assert alarm["Properties"]["AlarmActions"] == [{"Ref": "AlertTopic"}], name
