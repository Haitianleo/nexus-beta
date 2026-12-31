"""Store evidence for the exact setting tested; never infer success for a namesake."""
from . import schema


def location(row):
    return schema.identity(row.get("file") or row["path"], row["section"], row["key"])


def record(tests, row, outcome):
    if "by_location" not in tests:
        tests["legacy_done"] = dict(tests.get("done", {}))
    tests.setdefault("by_location", {})[location(row)] = outcome
    tests.setdefault("done", {})[row["key"]] = outcome  # summary for earlier clients


def outcome(tests, row):
    by_location = tests.get("by_location", {})
    if by_location:
        return by_location.get(location(row), tests.get("legacy_done", {}).get(row["key"]))
    return tests.get("done", {}).get(row["key"])


def results_for(tests, path):
    import json
    return [result for ident, result in tests.get("by_location", {}).items()
            if json.loads(ident)[0] == str(path).casefold()]


def remember(learned, row, bucket, text):
    records = learned.setdefault("option_evidence", {})
    ident = location(row)
    prior = records.get(ident, {})
    if bucket == "accepted" and prior.get("bucket") == "verified":
        return
    records[ident] = {"key": row["key"], "bucket": bucket, "text": text}


def owned(changes, path, section, key):
    saved = changes.get("written") or {}
    return any(str(item.get("file", "")).casefold() == str(path).casefold()
               and item.get("section") == section
               and name.split("|")[0] == key.casefold() for name, item in saved.items())


def file_labels(settings):
    """Shortest unambiguous path suffix for two files with the same name."""
    from pathlib import PureWindowsPath
    paths = {row["file"]: PureWindowsPath(row["file"]).parts for row in settings}
    labels = {}
    for name, parts in paths.items():
        for width in range(1, len(parts) + 1):
            suffix = parts[-width:]
            if all(other == name or pieces[-width:] != suffix for other, pieces in paths.items()):
                break
        labels[name] = "/".join(parts[-width:]) if parts else name
    return labels
