from run import effective_bind_host


def test_auth_bypass_can_only_bind_to_loopback() -> None:
    assert effective_bind_host("0.0.0.0", auth_dev_bypass=True) == "127.0.0.1"
    assert effective_bind_host("192.168.1.20", auth_dev_bypass=True) == "127.0.0.1"
    assert effective_bind_host("127.0.0.1", auth_dev_bypass=True) == "127.0.0.1"


def test_authenticated_mode_preserves_configured_bind_address() -> None:
    assert effective_bind_host("0.0.0.0", auth_dev_bypass=False) == "0.0.0.0"


def test_auth_bypass_requires_explicit_lan_opt_in() -> None:
    assert effective_bind_host("0.0.0.0", auth_dev_bypass=True, allow_lan_dev_bypass=True) == "0.0.0.0"
    assert effective_bind_host("192.168.1.20", auth_dev_bypass=True, allow_lan_dev_bypass=True) == "192.168.1.20"
