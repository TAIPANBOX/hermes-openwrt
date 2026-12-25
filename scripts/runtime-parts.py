#!/usr/bin/env python3
"""runtime-parts.py j/N -- the tests of scripts/test-runtime.py that part j (0-based) of N runs.

Every test belongs to exactly one part: the parts are cut from the test file itself, heaviest
first into the lightest part, so a new test is in one without anyone listing it. The weights
(runtime-weights.tsv) only balance the time. teeth-runtime.py gives a part the mutants whose
named test is in it, so each mutant runs once, in the container that ran its test green.
"""
import ast
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent


def tests():
    tree = ast.parse((SCRIPTS / 'test-runtime.py').read_text())
    return sorted(node.name for node in ast.walk(tree)
                  if isinstance(node, ast.FunctionDef) and node.name.startswith('test_'))


def parts(names, count):
    weights = {}
    for line in (SCRIPTS / 'runtime-weights.tsv').read_text().splitlines():
        if line and not line.startswith('#'):
            name, seconds = line.split('\t')
            weights[name] = float(seconds)
    average = sum(weights.values()) / len(weights) if weights else 1.0
    load = [0.0] * count
    share = [[] for _ in range(count)]
    for name in sorted(names, key=lambda n: (-weights.get(n, average), n)):
        lightest = load.index(min(load))
        share[lightest].append(name)
        load[lightest] += weights.get(name, average)
    return [sorted(part) for part in share]


def main():
    try:
        part, count = (int(x) for x in sys.argv[1].split('/'))
        if not 0 <= part < count:
            raise ValueError
    except (IndexError, ValueError):
        sys.exit('usage: runtime-parts.py j/N with 0 <= j < N')
    names = parts(tests(), count)[part]
    if not names:
        sys.exit('measured nothing: part %d of %d has no test' % (part, count))
    print('\n'.join(names))


if __name__ == '__main__':
    main()
