"""Bounded derived draft data scoped to a single checked SQLite read connection."""

from collections import OrderedDict
from time import monotonic

from sqlalchemy.engine import Connection


class DraftMemo:
    MAX_BYTES = 32 * 1024 * 1024
    MAX_ITEMS = 24
    TTL = 300

    def __init__(self, version: int) -> None:
        self.version = version
        self.entries: OrderedDict[str, tuple[float, bytes]] = OrderedDict()

    def get(self, key: str) -> bytes | None:
        if key not in self.entries:
            return None
        deadline, raw = self.entries.pop(key)
        if deadline <= monotonic():
            return None
        self.entries[key] = deadline, raw
        return raw

    def put(self, key: str, raw: bytes) -> None:
        self.entries.pop(key, None)
        if len(raw) > self.MAX_BYTES:
            return
        self.entries[key] = monotonic() + self.TTL, raw
        while (
            len(self.entries) > self.MAX_ITEMS
            or sum(len(v) for _, v in self.entries.values()) > self.MAX_BYTES
        ):
            self.entries.popitem(last=False)


def draft_memo(conn: Connection, version: int | None) -> DraftMemo | None:
    if version is None or not conn.info.get("canonical_read_snapshot"):
        return None
    memo = conn.info.get("draft_memo")
    if not isinstance(memo, DraftMemo) or memo.version != version:
        memo = DraftMemo(version)
        conn.info["draft_memo"] = memo
    return memo
