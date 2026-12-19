"""Memory between runs: which links were seen and what was published.
Kept as a small JSON file that the GitHub workflow commits back to the repo."""
import json
import os
import time

PATH = os.environ.get("TECHPRESSO_STATE", "state/state.json")


class State:
    def __init__(self, data):
        self.d = data
        self.d.setdefault("seen", {})        # url_key -> unix time
        self.d.setdefault("published", [])   # list of dicts
        self.d.setdefault("queue", [])       # approved but not yet posted (rate limits)
        self.d.setdefault("failures", {})    # url_key -> attempts

    @classmethod
    def load(cls):
        if os.path.exists(PATH):
            with open(PATH, encoding="utf-8") as f:
                return cls(json.load(f))
        return cls({"first_run": True})

    @property
    def first_run(self):
        return self.d.get("first_run", False)

    def save(self):
        self.d["first_run"] = False
        now = time.time()
        # forget very old entries so the file stays small
        self.d["seen"] = {k: t for k, t in self.d["seen"].items() if now - t < 21 * 86400}
        self.d["published"] = [p for p in self.d["published"] if now - p["ts"] < 14 * 86400]
        self.d["queue"] = [q for q in self.d["queue"] if now - q["queued_at"] < 18 * 3600]
        os.makedirs(os.path.dirname(PATH) or ".", exist_ok=True)
        tmp = PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, PATH)

    def is_seen(self, key):
        return key in self.d["seen"]

    def mark_seen(self, key):
        self.d["seen"][key] = time.time()

    def recent_published(self, hours):
        cut = time.time() - hours * 3600
        return [p for p in self.d["published"] if p["ts"] >= cut]

    def published_today(self):
        return len(self.recent_published(24))

    def add_published(self, item):
        item["ts"] = time.time()
        self.d["published"].append(item)

    def fail(self, key):
        n = self.d["failures"].get(key, 0) + 1
        self.d["failures"][key] = n
        return n
