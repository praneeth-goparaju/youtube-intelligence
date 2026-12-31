"""In-memory stand-in for the parts of Firestore the analyzer uses. It counts document reads, because reads cost money."""

import copy
from types import SimpleNamespace

from google.cloud.firestore_v1 import Increment


class FakeFirestore:
    def __init__(self):
        self.documents = {}
        self.reads = 0

    def collection(self, name):
        return FakeCollection(self, (name,))

    def get_all(self, references, field_paths=None):
        for reference in references:
            yield self.snapshot(reference.path, field_paths)

    def snapshot(self, path, fields=None):
        self.reads += 1
        return FakeSnapshot(self, path, fields)


class FakeSnapshot:
    def __init__(self, db, path, fields=None):
        data = db.documents.get(path)
        self.exists = data is not None
        self.id = path[-1]
        self.reference = FakeDocument(db, path)
        self._data = copy.deepcopy(data)
        if self.exists and fields is not None:
            self._data = {name: value for name, value in self._data.items() if name in fields}

    def to_dict(self):
        return self._data


class FakeDocument:
    def __init__(self, db, path):
        self.db = db
        self.path = path
        self.id = path[-1]

    @property
    def parent(self):
        return SimpleNamespace(parent=FakeDocument(self.db, self.path[:-2]))

    def collection(self, name):
        return FakeCollection(self.db, (*self.path, name))

    def get(self):
        return self.db.snapshot(self.path)

    def set(self, data, merge=False):
        current = self.db.documents.get(self.path, {}) if merge else {}
        self.db.documents[self.path] = _merge(current, data)

    def update(self, updates):
        if self.path not in self.db.documents:
            raise LookupError(f"No document to update: {self.path}")
        for name, value in updates.items():
            for part in reversed(name.split(".")):
                value = {part: value}
            self.db.documents[self.path] = _merge(self.db.documents[self.path], value)


class FakeCollection:
    def __init__(self, db, path, filters=(), order=None, count=None, after=None, fields=None):
        self.db, self.path = db, path
        self.filters, self.order, self.count, self.after, self.fields = filters, order, count, after, fields

    def _with(self, **changes):
        state = {name: getattr(self, name) for name in ("filters", "order", "count", "after", "fields")}
        return FakeCollection(self.db, self.path, **{**state, **changes})

    def document(self, name):
        return FakeDocument(self.db, (*self.path, name))

    def where(self, *, filter):
        assert filter.op_string == "=="
        return self._with(filters=(*self.filters, (filter.field_path, filter.value)))

    def order_by(self, name, direction="ASCENDING"):
        return self._with(order=(name, direction == "DESCENDING"))

    def limit(self, count):
        return self._with(count=count)

    def start_after(self, snapshot):
        return self._with(after=snapshot.id)

    def select(self, fields):
        return self._with(fields=list(fields))

    def stream(self):
        name, descending = self.order or ("__name__", False)
        rows = [
            (path, data)
            for path, data in self.db.documents.items()
            if path[:-1] == self.path and all(data.get(field) == value for field, value in self.filters)
        ]
        rows.sort(key=lambda row: row[0][-1] if name == "__name__" else row[1][name], reverse=descending)
        if self.after is not None:
            assert name == "__name__"
            rows = [row for row in rows if row[0][-1] > self.after]
        for path, _data in rows[: self.count]:
            yield self.db.snapshot(path, self.fields)


def _merge(base, overlay):
    result = copy.deepcopy(base)
    for name, value in overlay.items():
        if isinstance(value, Increment):
            result[name] = result.get(name, 0) + value.value
        elif isinstance(value, dict) and isinstance(result.get(name), dict):
            result[name] = _merge(result[name], value)
        elif isinstance(value, dict):
            result[name] = _merge({}, value)
        else:
            result[name] = copy.deepcopy(value)
    return result
