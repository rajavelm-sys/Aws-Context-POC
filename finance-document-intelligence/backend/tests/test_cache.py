from app.utils.cache import TTLCache


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_value_is_returned_until_it_expires():
    clock = Clock()
    cache: TTLCache[str, int] = TTLCache(10, clock=clock)
    cache.set("a", 1)
    assert cache.get("a") == 1
    clock.now += 9.9
    assert cache.get("a") == 1
    clock.now += 0.2
    assert cache.get("a") is None
    assert len(cache) == 0  # the expired entry is dropped


def test_missing_keys_return_none():
    assert TTLCache(5).get("nothing") is None


def test_set_replaces_the_value_and_restarts_the_clock():
    clock = Clock()
    cache: TTLCache[str, str] = TTLCache(10, clock=clock)
    cache.set("k", "old")
    clock.now += 8
    cache.set("k", "new")
    clock.now += 8
    assert cache.get("k") == "new"


def test_the_oldest_entry_is_evicted_when_full():
    clock = Clock()
    cache: TTLCache[str, int] = TTLCache(100, max_entries=2, clock=clock)
    cache.set("first", 1)
    clock.now += 1
    cache.set("second", 2)
    clock.now += 1
    cache.set("third", 3)
    assert cache.get("first") is None
    assert cache.get("second") == 2
    assert cache.get("third") == 3


def test_clear_empties_the_cache():
    cache: TTLCache[str, int] = TTLCache(5)
    cache.set("a", 1)
    cache.clear()
    assert cache.get("a") is None
