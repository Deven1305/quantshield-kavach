"""Token buckets at the lane pace."""

from kavach.actions.throttle import ThrottleBook


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_bucket_allows_a_tenth_of_a_minute_then_refills_at_the_pace():
    clock = Clock()
    book = ThrottleBook(clock=clock)
    assert book.exceeded("riya") is False  # no bucket: never throttled
    book.configure("riya", per_minute=20)  # capacity 2, one token every 3 s
    assert [book.exceeded("riya") for _ in range(3)] == [False, False, True]
    clock.now = 2.9
    assert book.exceeded("riya") is True
    clock.now = 3.1
    assert book.exceeded("riya") is False
    assert book.active() == {"riya": {"per_minute": 20, "capacity": 2.0}}
    book.remove("riya")
    assert book.exceeded("riya") is False and book.active() == {}
