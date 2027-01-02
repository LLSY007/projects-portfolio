"""Offline, read-only host adapter for an explicitly trusted context snapshot."""
import argparse
import hashlib
import json
import re
import sys

MAX_BYTES = 1_048_576
TOKEN = re.compile(r"[a-z][a-z0-9-]{0,47}\Z")
HEX = re.compile(r"[0-9a-f]{64}\Z")
SCHEMA = "context-snapshot/1"
LEVELS = {"L0": 0, "L1": 1, "L2": 2, "L3": 3}


class Invalid(ValueError):
    pass


def require(ok, code):
    if not ok:
        raise Invalid(code)


def pairs(p):
    obj = dict(p)
    require(len(obj) == len(p), "DUPLICATE_KEY")
    return obj


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def token(x):
    return isinstance(x, str) and TOKEN.fullmatch(x) is not None


def scope_path(x):
    require(isinstance(x, list) and len(x) <= 3 and all(token(a) for a in x), "BAD_SCOPE")
    return tuple(x)


def text_bytes(s):
    require(isinstance(s, str) and 0 < len(s) <= 8192 and not any(
        ord(c) < 32 and c not in "\t\n" for c in s), "BAD_EXCERPT")
    return s.encode("utf-8")


def load(raw, pin):
    require(bool(HEX.fullmatch(pin)) and digest(raw) == pin, "PIN_MISMATCH")
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs)
    require(isinstance(obj, dict) and set(obj) == {"schema", "records"} and
            obj["schema"] == SCHEMA and isinstance(obj["records"], list) and
            len(obj["records"]) <= 512, "BAD_SNAPSHOT")
    ids, rows = set(), []
    for r in obj["records"]:
        require(isinstance(r, dict) and set(r) == {
            "id", "key", "layer", "scope", "state", "source_id", "excerpt", "excerpt_sha256"
        }, "BAD_RECORD")
        path = scope_path(r["scope"])
        require(isinstance(r["layer"], str) and LEVELS.get(r["layer"]) == len(path), "LAYER_SCOPE")
        require(all(token(r[k]) for k in ("id", "key", "source_id")) and r["id"] not in ids, "BAD_ID")
        require(r["state"] in ("approved", "candidate", "revoked", "unknown", "conflict"), "BAD_STATE")
        require(digest(text_bytes(r["excerpt"])) == r["excerpt_sha256"], "SOURCE_MISMATCH")
        ids.add(r["id"])
        rows.append((path, r))
    return rows


def select(rows, requested, keys, with_text):
    chosen, review, missing = [], [], []
    for key in sorted(set(keys)):
        # A candidate does not shadow a trusted current value. All other states are
        # authoritative stops or approvals; no silent overrides across ancestry.
        hits = [r for path, r in rows if r["key"] == key and
                requested[:len(path)] == path and r["state"] != "candidate"]
        if not hits:
            missing.append(key)
        elif len(hits) != 1 or hits[0]["state"] != "approved":
            review.append(key)
        else:
            r = hits[0]
            ref = {k: r[k] for k in ("key", "id", "layer", "scope", "source_id", "excerpt_sha256")}
            if with_text:
                ref["quoted_data"] = r["excerpt"]
            chosen.append(ref)
    return {"schema": "context-slice/1", "scope": list(requested),
            "selected": chosen, "needs_review": review, "not_available": missing,
            "status": "PARTIAL" if review or missing else "READY_FOR_REVIEW",
            "auto_inject": False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("snapshot")
    p.add_argument("--pin", required=True, help="trusted expected SHA-256 of exact snapshot bytes")
    p.add_argument("--scope", required=True, help="global or 1 to 3 slash-separated tokens")
    p.add_argument("--key", action="append", required=True, help="requested fact (repeatable, max 16)")
    p.add_argument("--show-excerpts", action="store_true", help="include approved quotes as untrusted data")
    args = p.parse_args()
    try:
        requested = scope_path([] if args.scope == "global" else args.scope.split("/"))
        require(len(args.key) <= 16 and all(token(k) for k in args.key), "BAD_KEYS")
        with open(args.snapshot, "rb") as f:
            raw = f.read(MAX_BYTES + 1)
        require(len(raw) <= MAX_BYTES, "SNAPSHOT_TOO_LARGE")
        report = select(load(raw, args.pin), requested, args.key, args.show_excerpts)
        # Output exact UTF-8 bytes on Windows as well as Unix.
        sys.stdout.buffer.write((json.dumps(report, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8"))
        return 1 if report["status"] == "PARTIAL" else 0
    except Invalid as e:
        code = str(e)
    except (ValueError, UnicodeError, RecursionError, TypeError):
        code = "INVALID_INPUT"
    except OSError:
        code = "IO_ERROR"
    print(json.dumps({"error": code}), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
