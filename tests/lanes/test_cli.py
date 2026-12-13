"""The offline lane CLI prints the learned card with the deck's numbers."""

from kavach.lanes.cli import main


def test_learn_prints_the_card(capsys):
    assert main(["learn", "--key", "riya-7f2a"]) == 0
    out = capsys.readouterr().out
    assert "Lane card for riya-7f2a  (v2, draft, learned)" in out
    assert "at most 2 lots (200 contracts) per order" in out
    assert "at most 0.30 BTC" in out
    assert "at most 20 orders a minute" in out
    assert "Rs 15,000 (set by the owner)" in out
    assert "max_leverage_x100 1000 -> 625" in out
