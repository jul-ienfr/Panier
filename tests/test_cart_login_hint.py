from __future__ import annotations

import panier.cli as cli


def test_login_hint_names_the_managed_browser_profile(capsys) -> None:
    cli._echo_login_hint_if_blocked(
        "superu", {"line_results": [{"blocked_by": "login_required"}]}, "courses"
    )
    err = capsys.readouterr().err
    assert "managed-browser/courses-superu/superu/username|password" in err


def test_login_hint_is_silent_without_login_block(capsys) -> None:
    cli._echo_login_hint_if_blocked(
        "superu", {"line_results": [{"inserted": True}]}, "courses"
    )
    assert capsys.readouterr().err == ""


def test_anti_bot_blocker_gets_the_profile_hint(capsys) -> None:
    cli._echo_login_hint_if_blocked(
        "carrefour", {"line_results": [{"blocked_by": "anti_bot_challenge"}]}, "courses"
    )
    err = capsys.readouterr().err
    assert "challenge anti-bot" in err
    assert "courses-carrefour" in err


def test_unknown_blocker_stays_silent(capsys) -> None:
    cli._echo_login_hint_if_blocked(
        "leclerc", {"line_results": [{"blocked_by": "captcha"}]}, "courses"
    )
    assert capsys.readouterr().err == ""
