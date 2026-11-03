"""Exec a child program that must terminate if its launcher dies."""
import os
import sys

from newsrs.parent_death import stop_when_parent_exits


def main() -> None:
    if len(sys.argv) < 3:
        raise ValueError('Missing parent or command')
    stop_when_parent_exits(int(sys.argv[1]))
    os.execvp(sys.argv[2], sys.argv[2:])


if __name__ == '__main__':
    main()
