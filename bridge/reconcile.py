"""Compare the bridge's position book with what the broker reports."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .brokers.base import Position


@dataclass(frozen=True)
class Mismatch:
    symbol: str
    bridge_qty: int
    broker_qty: int


def reconcile(book: dict[str, int], broker_positions: dict[str, Position]) -> list[Mismatch]:
    """Return one ``Mismatch`` per symbol where the two views disagree.

    Typical causes: a manual trade in the broker app, a fill the bridge never saw,
    or an order whose outcome was ambiguous. Missing symbols count as zero.
    """
    broker = {s: p.qty for s, p in broker_positions.items()}
    out = []
    for symbol in sorted(set(book) | set(broker)):
        mine, theirs = book.get(symbol, 0), broker.get(symbol, 0)
        if mine != theirs:
            out.append(Mismatch(symbol, mine, theirs))
    return out


def as_dicts(mismatches: list[Mismatch]) -> list[dict[str, object]]:
    return [asdict(m) for m in mismatches]
