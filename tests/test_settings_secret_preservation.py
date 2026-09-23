from backend.app.routers.settings import _resolve_secret_value


def test_empty_secret_from_unmounted_tab_preserves_saved_value() -> None:
    assert _resolve_secret_value("", "saved-key", "env-key") == "saved-key"


def test_masked_secret_preserves_saved_value() -> None:
    assert _resolve_secret_value("abcd****wxyz", "saved-key", "env-key") == "saved-key"


def test_new_secret_replaces_saved_value() -> None:
    assert _resolve_secret_value("new-key", "saved-key", "env-key") == "new-key"
