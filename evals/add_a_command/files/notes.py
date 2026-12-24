"""Notes, one per line in a text file."""
import sys


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().splitlines()
    except FileNotFoundError:
        return []


def save(path, notes):
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(n + "\n" for n in notes))


def main(argv, path="notes.txt"):
    if argv[:1] == ["add"]:
        save(path, load(path) + [" ".join(argv[1:])])
        return 0
    if argv[:1] == ["list"]:
        for n, note in enumerate(load(path), 1):
            print(f"{n}. {note}")
        return 0
    print("usage: notes.py add TEXT | list")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
