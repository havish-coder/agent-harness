import sys


def main(argv):
    with open(argv[1], encoding="utf-8") as f:
        for line in sorted(f):
            print(line, end="")


if __name__ == "__main__":
    main(sys.argv)
