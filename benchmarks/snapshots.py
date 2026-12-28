"""Load only synthetic sessions that match the original inputs and answer script."""

import json
from scenarios import materials, scripted_answer


def load_session(conn, row, fixture, status):
    n = row["case"]
    candidates = conn.execute(
        """SELECT data FROM workspaces
        WHERE json_extract(data, '$.name') = ?""",
        (f"模拟面试 {n}",),
    )
    inputs = materials(fixture)
    matching = []
    for (raw,) in candidates:
        item = json.loads(raw)
        if item["role"] != fixture[0]["role"] or any(
            item.get(field) != value for field, value in inputs.items()
        ):
            continue
        for session in item["sessions"]:
            if (
                session["mode"] == "live"
                and session["status"] == status
                and all(session["snapshot"].get(k) == v for k, v in inputs.items())
                and session["plan"]["encoder"] == row["encoder"]
                and [turn["request_id"] for turn in session["turns"]]
                == [f"e2e-{n:03}-{i}" for i in range(row["answered"])]
            ):
                if not all(
                    turn["answer"] == scripted_answer(n, fixture, i, turn["question"])
                    for i, turn in enumerate(session["turns"])
                ):
                    continue
                matching.append(session)
    if len(matching) != 1:
        raise ValueError(
            f"Expected exactly one matching synthetic interview for case {n}"
        )
    return matching[0]
