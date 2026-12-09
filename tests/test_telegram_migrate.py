from app.services.telegram_service import TelegramApiError, _migrate_chat_id, _raise_if_failed


def test_migrate_chat_id_from_parameters():
    data = {
        "ok": False,
        "description": "Bad Request: group chat was upgraded to a supergroup chat",
        "parameters": {"migrate_to_chat_id": -1001234567890},
    }
    assert _migrate_chat_id(data) == -1001234567890


def test_raise_if_failed_includes_new_chat_id():
    data = {
        "ok": False,
        "description": "Bad Request: group chat was upgraded to a supergroup chat",
        "parameters": {"migrate_to_chat_id": -1009876543210},
    }
    try:
        _raise_if_failed(data, "Telegram sendMessage")
        assert False, "expected TelegramApiError"
    except TelegramApiError as exc:
        assert exc.migrate_to_chat_id == -1009876543210
        assert "-1009876543210" in str(exc)
        assert "süpergruba" in str(exc)
