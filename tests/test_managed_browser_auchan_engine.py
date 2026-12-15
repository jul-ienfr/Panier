"""Le profil Auchan tourne sur cloakbrowser : Panier doit transmettre `engine`.

Sans `engine`, le daemon Managed Browser cherche un onglet camoufox et répond
« No tabs available » alors que la session Auchan est bien ouverte.
"""

from __future__ import annotations

import pytest

from panier.managed_browser import ManagedBrowserClient, ManagedBrowserError
from panier.managed_browser_shim import build_payload


class _FakeSdk:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.fail_once: str | None = None

    def open(self, **kwargs):
        self.calls.append(("open", kwargs))
        return {"ok": True, "tab_id": "t1"}

    def console_eval(self, profile, site, expression, tab_id=None):
        self.calls.append(("sdk_eval", profile, site, expression, tab_id))
        return {"ok": True, "result": 1}

    def post(self, path, payload):
        self.calls.append(("post", path, payload))
        if self.fail_once is not None:
            message, self.fail_once = self.fail_once, None
            raise ManagedBrowserError(message)
        return {"ok": True, "result": 1}


def _client(monkeypatch, profile: str, site: str) -> tuple[ManagedBrowserClient, _FakeSdk]:
    sdk = _FakeSdk()
    monkeypatch.setattr(ManagedBrowserClient, "_build_sdk", lambda self: sdk)
    return ManagedBrowserClient(profile=profile, site=site), sdk


def test_auchan_open_transmits_engine(monkeypatch) -> None:
    client, sdk = _client(monkeypatch, "courses-auchan", "auchan")

    client.navigate("https://www.auchan.fr/checkout/cart/")

    kind, kwargs = sdk.calls[0]
    assert kind == "open"
    assert kwargs["profile"] == "courses-auchan"
    assert kwargs["site"] == "auchan"
    assert kwargs["engine"] == "cloakbrowser"
    assert kwargs["url"] == "https://www.auchan.fr/checkout/cart/"


def test_auchan_console_eval_transmits_engine(monkeypatch) -> None:
    client, sdk = _client(monkeypatch, "courses-auchan", "auchan")

    client.console_eval("document.title", tab_id="t9")

    assert sdk.calls == [
        (
            "post",
            "/console/eval",
            {
                "profile": "courses-auchan",
                "site": "auchan",
                "expression": "document.title",
                "engine": "cloakbrowser",
                "tab_id": "t9",
            },
        )
    ]


def test_auchan_console_eval_retries_after_navigation(monkeypatch) -> None:
    client, sdk = _client(monkeypatch, "courses-auchan", "auchan")
    sdk.fail_once = "Execution context was destroyed"
    monkeypatch.setattr("panier.managed_browser.time.sleep", lambda _s: None)

    result = client.console_eval("1+1")

    assert result.data == {"ok": True, "result": 1}
    assert [call[0] for call in sdk.calls] == ["post", "post"]
    assert all(call[2]["engine"] == "cloakbrowser" for call in sdk.calls)


def test_auchan_error_is_translated(monkeypatch) -> None:
    client, sdk = _client(monkeypatch, "courses-auchan", "auchan")

    def boom(path, payload):
        raise RuntimeError("HTTP 404: No tabs available")

    sdk.post = boom  # type: ignore[method-assign]
    with pytest.raises(ManagedBrowserError, match="No tabs available"):
        client.console_eval("1+1")


def test_default_profile_keeps_sdk_console_eval(monkeypatch) -> None:
    client, sdk = _client(monkeypatch, "courses", "leclerc")

    client.open("https://www.leclercdrive.fr/")
    client.console_eval("document.title")

    assert client.engine is None
    assert sdk.calls[0] == ("open", {"profile": "courses", "url": "https://www.leclercdrive.fr/"})
    assert sdk.calls[1][0] == "sdk_eval"


@pytest.mark.parametrize(
    "command",
    [("navigate",), ("console", "eval"), ("flow", "run"), ("storage", "checkpoint")],
)
def test_shim_payload_adds_engine_for_auchan(command) -> None:
    route, payload = build_payload(
        command, {"url": "https://www.auchan.fr/", "expression": "1"}, "courses-auchan", "auchan"
    )

    assert route.startswith("/")
    assert payload["engine"] == "cloakbrowser"


def test_shim_payload_leaves_other_profiles_unchanged() -> None:
    _, payload = build_payload(("navigate",), {"url": "https://x"}, "courses", "leclerc")

    assert "engine" not in payload
