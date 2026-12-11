from datetime import UTC, datetime, timedelta

from primitives.clock import Clock
from primitives.errors import Unavailable
from primitives.system_clock import SystemClock


def test_system_clock_tells_the_time_in_utc() -> None:
    clock: Clock = SystemClock()
    first, second = clock.now(), clock.now()
    assert first.utcoffset() == timedelta(0)
    assert first <= second


def test_new_ids_are_fresh_time_ordered_uuid7() -> None:
    clock: Clock = SystemClock()
    before = clock.now()
    ids = [clock.new_id() for _ in range(1000)]
    assert {new.version for new in ids} == {7}
    assert len(set(ids)) == len(ids)
    assert ids == sorted(ids)
    minted = datetime.fromtimestamp((ids[0].int >> 80) / 1000, UTC)
    assert abs(minted - before) < timedelta(seconds=5)


def test_unavailable_names_its_dependency() -> None:
    error = Unavailable("database")
    assert error.dependency == "database"
    assert "database" in str(error)
