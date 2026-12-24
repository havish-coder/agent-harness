"""A key-value store with nested transactions."""


class Store:
    def __init__(self):
        self.data = {}
        self.saved = []

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value):
        self.data[key] = value

    def delete(self, key):
        self.data.pop(key, None)

    def begin(self):
        self.saved.append(dict(self.data))

    def commit(self):
        """Keep the changes of the innermost transaction."""
        if not self.saved:
            raise RuntimeError("no transaction")
        self.saved.pop()

    def rollback(self):
        """Undo the changes of the innermost transaction."""
        if not self.saved:
            raise RuntimeError("no transaction")
        self.data = self.saved.pop()
