"""Fixed subprocess entry point, invoked with Python isolated mode."""

import sys
from time import sleep


def main() -> int:
    if sys.argv[1:] == ["hold"]:
        sleep(30)
    elif sys.argv[1:] != ["respond"]:
        return 2
    sys.stdout.buffer.write(b"fixed-model-response-v1")
    return 0


if __name__ == "__main__":
    sys.exit(main())
