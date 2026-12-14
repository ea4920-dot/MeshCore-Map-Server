from rf.crc_full_adapter import FullCRC
import json
import math
import time
from collections import Counter

engine = FullCRC('/terrain')
tx = (51.56692, -1.77841)

for span, n in [(20, 41), (98, 99), (180, 91)]:
    dy = span / 222.39
    dx = dy / math.cos(math.radians(tx[0]))

    bounds = (
        tx[0] - dy,
        tx[1] - dx,
        tx[0] + dy,
        tx[1] + dx,
    )

    start = time.monotonic()
    area = engine.area(tx, bounds, n, n)
    counts = Counter(r.status for _, _, r in area.rows)
    valid = sum(r.loss_db is not None for _, _, r in area.rows)

    assert len(area.rows) == n * n
    assert counts[-1] == 1
    assert all(
        r.loss_db is None
        for _, _, r in area.rows
        if r.status < 0 or r.status & 3
    )

    expected = {
        20: (1680, 0),
        98: (9800, 0),
        180: (6501, 1779),
    }

    missing = sum(
        count for status, count in counts.items()
        if status >= 0 and status & 3
    )

    assert (valid, missing) == expected[span], (
        span, valid, missing
    )

    print(json.dumps(dict(
        span=span,
        points=n*n,
        valid=valid,
        missing=missing,
        status=area.status,
        path_status=counts,
        seconds=time.monotonic()-start
    )))
