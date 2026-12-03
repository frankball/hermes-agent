"""Tests for ``GET /v1/runs`` — list the runs owned by the requesting profile.

Covers per-profile scoping (another profile's runs are omitted, not 404), the
``?session_id`` / ``?active`` filters, auth, the empty case, and newest-first
ordering. Shared app/adapter helpers live in ``tests/gateway/test_api_server_runs.py``.
"""

import pytest
from aiohttp.test_utils import TestClient, TestServer

from tests.gateway.test_api_server_runs import (
    _claim_run,
    _create_runs_app,
    _make_adapter,
)


def _create_list_app(adapter):
    """The shared runs app plus the ``GET /v1/runs`` list route."""
    app = _create_runs_app(adapter)
    app.router.add_get("/v1/runs", adapter._handle_list_runs)
    return app


@pytest.fixture
def adapter():
    return _make_adapter()


@pytest.fixture
def auth_adapter():
    return _make_adapter(api_key="sk-secret")


class TestListRuns:

    @pytest.mark.asyncio
    async def test_lists_only_runs_owned_by_requesting_profile(self, adapter):
        """A run stamped under a different scope is excluded, not 404'd."""
        adapter._set_run_status("run_mine", "running", session_id="s1")
        _claim_run(adapter, "run_mine")
        adapter._set_run_status("run_theirs", "running", session_id="s2")
        adapter._run_owners["run_theirs"] = "other_scope"

        async with TestClient(TestServer(_create_list_app(adapter))) as cli:
            resp = await cli.get("/v1/runs")
            assert resp.status == 200
            runs = await resp.json()

        assert [r["run_id"] for r in runs] == ["run_mine"]

    @pytest.mark.asyncio
    async def test_session_id_filter_is_exact_match(self, adapter):
        adapter._set_run_status("run_alpha", "running", session_id="alpha")
        _claim_run(adapter, "run_alpha")
        adapter._set_run_status("run_beta", "running", session_id="beta")
        _claim_run(adapter, "run_beta")

        async with TestClient(TestServer(_create_list_app(adapter))) as cli:
            matched = await (
                await cli.get("/v1/runs", params={"session_id": "alpha"})).json()
            assert [r["run_id"] for r in matched] == ["run_alpha"]

            # Whitespace-only session_id is treated as no filter.
            unfiltered = await (
                await cli.get("/v1/runs", params={"session_id": "   "})).json()
            assert {r["run_id"] for r in unfiltered} == {"run_alpha", "run_beta"}

    @pytest.mark.asyncio
    async def test_active_filter_keeps_only_non_terminal_runs(self, adapter):
        adapter._set_run_status("run_live", "running")
        _claim_run(adapter, "run_live")
        adapter._set_run_status("run_done", "completed")
        _claim_run(adapter, "run_done")

        async with TestClient(TestServer(_create_list_app(adapter))) as cli:
            active = await (
                await cli.get("/v1/runs", params={"active": "true"})).json()
            assert [r["run_id"] for r in active] == ["run_live"]

            # A non-bool active value is treated as false (no filter).
            all_runs = await (
                await cli.get("/v1/runs", params={"active": "maybe"})).json()
            assert {r["run_id"] for r in all_runs} == {"run_live", "run_done"}

    @pytest.mark.asyncio
    async def test_requires_auth(self, auth_adapter):
        async with TestClient(TestServer(_create_list_app(auth_adapter))) as cli:
            no_key = await cli.get("/v1/runs")
            assert no_key.status == 401
            wrong_key = await cli.get(
                "/v1/runs", headers={"Authorization": "Bearer not-the-key"})
            assert wrong_key.status == 401
            ok = await cli.get(
                "/v1/runs", headers={"Authorization": "Bearer sk-secret"})
            assert ok.status == 200
            assert await ok.json() == []

    @pytest.mark.asyncio
    async def test_empty_when_no_owned_runs(self, adapter):
        adapter._set_run_status("run_theirs", "running")
        adapter._run_owners["run_theirs"] = "other_scope"

        async with TestClient(TestServer(_create_list_app(adapter))) as cli:
            resp = await cli.get("/v1/runs")
            assert resp.status == 200
            assert await resp.json() == []

    @pytest.mark.asyncio
    async def test_orders_by_created_at_descending(self, adapter):
        adapter._set_run_status("run_old", "running", created_at=1000.0)
        _claim_run(adapter, "run_old")
        adapter._set_run_status("run_new", "running", created_at=2000.0)
        _claim_run(adapter, "run_new")

        async with TestClient(TestServer(_create_list_app(adapter))) as cli:
            runs = await (await cli.get("/v1/runs")).json()

        assert [r["run_id"] for r in runs] == ["run_new", "run_old"]
