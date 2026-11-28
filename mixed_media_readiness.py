import argparse
from collections import Counter
from datetime import datetime, timedelta
import json
from pathlib import Path
import re


EXPECTED_PER_EVENT = {"photo": 45, "audio": 20, "video": 20}
EVENTS = ("A", "B")
WINDOW_SECONDS = 300
THRESHOLD_PERCENT = 95
WINDOW = timedelta(seconds=WINDOW_SECONDS)
SOURCES = ("postgres-commit-timestamp", "verified-commit-evidence")
TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)")


def timestamp(value):
    if not isinstance(value, str) or not TIMESTAMP.fullmatch(value):
        raise ValueError("Use instantes ISO 8601 com fuso e precisão de até microssegundos.")
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("Instante de medição inválido.") from None


def read_media(media, observed_at):
    seen = set()
    measured = []
    for item in media:
        if not isinstance(item, dict):
            raise ValueError("Cada mídia deve ser um objeto.")
        identifier = item.get("id")
        if not isinstance(identifier, str) or not identifier.strip() or identifier in seen:
            raise ValueError("Identidade de mídia ausente ou duplicada.")
        seen.add(identifier)
        event, kind = item.get("event"), item.get("type")
        if event not in EVENTS or kind not in tuple(EXPECTED_PER_EVENT):
            raise ValueError("Evento ou tipo de mídia fora do perfil.")

        state = item.get("state")
        if state not in ("ready", "failed", "pending") or "readyCommitAt" not in item:
            raise ValueError("Estado ou marco de prontidão ausente ou inválido.")
        confirmed_at = timestamp(item.get("confirmedAt"))
        commit = item["readyCommitAt"]
        if (state == "ready") != (commit is not None):
            raise ValueError("Estado e commit de prontidão divergentes.")
        ready_at = timestamp(commit) if commit is not None else None
        if confirmed_at > observed_at or (ready_at is not None and not confirmed_at <= ready_at <= observed_at):
            raise ValueError("Marcos de confirmação, prontidão e observação fora de ordem.")
        latency = None if ready_at is None else ready_at - confirmed_at
        measured.append((event, kind, state, latency, observed_at - confirmed_at))
    return measured


def aggregate(rows):
    states = Counter(row[2] for row in rows)
    ready = sorted(row[3] / timedelta(milliseconds=1) for row in rows if row[3] is not None)
    count = len(ready)
    within = sum(row[3] is not None and row[3] <= WINDOW for row in rows)
    return {
        "confirmed": len(rows),
        "within300Seconds": within,
        "readyLate": count - within,
        "failed": states["failed"],
        "pending": states["pending"],
        "incompleteWindow": sum(row[4] < WINDOW for row in rows),
        "readyPercent": 100 * within / len(rows) if rows else None,
        "readyLatencyMs": {
            "count": count,
            **{f"p{percent}": ready[(percent * count - 1) // 100] if count else None for percent in (50, 95, 99)},
            "max": ready[-1] if count else None,
        },
    }


def summarize(data):
    if not isinstance(data, dict) or data.get("timingSource") not in SOURCES:
        raise ValueError("Fonte de tempo verificável ausente ou desconhecida.")
    media = data.get("media")
    if not isinstance(media, list):
        raise ValueError("A lista de mídias confirmadas é obrigatória.")
    rows = read_media(media, timestamp(data.get("observedAt")))
    total = aggregate(rows)
    expected = {(event, kind): amount for event in EVENTS for kind, amount in EXPECTED_PER_EVENT.items()}
    composition = Counter((row[0], row[1]) for row in rows)
    reasons = []
    if composition != expected:
        reasons.append("unexpected_cohort")
    if total["incompleteWindow"]:
        reasons.append("incomplete_observation")
    status = "failed"
    if reasons:
        status = "inconclusive"
    elif 100 * total["within300Seconds"] >= THRESHOLD_PERCENT * total["confirmed"]:
        status = "passed"
    return {
        "status": status,
        "reasons": reasons,
        "windowSeconds": WINDOW_SECONDS,
        "thresholdPercent": THRESHOLD_PERCENT,
        "timingSource": data["timingSource"],
        "total": total,
        "byType": {kind: aggregate([row for row in rows if row[1] == kind]) for kind in EXPECTED_PER_EVENT},
        "byEvent": {event: aggregate([row for row in rows if row[0] == event]) for event in EVENTS},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Analisa offline a prontidão das mídias confirmadas da F10.")
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = summarize(json.loads(args.input.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        report = {"status": "inconclusive", "reasons": ["invalid_evidence"]}
    try:
        with args.output.open("x", encoding="utf-8") as output:
            json.dump(report, output, ensure_ascii=False, indent=2)
            output.write("\n")
    except OSError:
        parser.exit(2, "Não foi possível criar o relatório de prontidão.\n")
    return {"passed": 0, "failed": 1, "inconclusive": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
