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
    if argv[:1] == ["remove"]:
        notes = load(path)
        if len(argv) != 2 or not argv[1].isdigit() or not 1 <= int(argv[1]) <= len(notes):
            print("no such note")
            return 1
        del notes[int(argv[1]) - 1]
        save(path, notes)
        return 0
    print("usage: notes.py add TEXT | list | remove N")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
