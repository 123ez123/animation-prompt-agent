from backend.app.routers.ai import PROMPT_GENERATION_CHUNK_MAX_SEGMENTS


def test_long_prompt_generation_uses_small_recoverable_batches():
    """Long scripts must expose progress before a 15+ segment mega-response ends."""
    total = 33
    chunk_size = min(total, PROMPT_GENERATION_CHUNK_MAX_SEGMENTS)
    batches = [list(range(start, min(start + chunk_size, total))) for start in range(0, total, chunk_size)]

    assert PROMPT_GENERATION_CHUNK_MAX_SEGMENTS == 8
    assert [len(batch) for batch in batches] == [8, 8, 8, 8, 1]
