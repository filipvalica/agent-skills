#!/usr/bin/env python3
'''
Build the first-name and surname lists the person heuristic reads, from the names-dataset
package (pip install names-dataset; it loads about 2 GB for about 10 seconds).

Writes first-names.txt (top 1,000 first names per country) and last-names.txt (top 300
surnames per country) into the state folder from your settings.

Usage: build_names.py [--settings FILE]
'''

import argparse, importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location('sanitize', Path(__file__).with_name('sanitize.py'))
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)


def main():
    ap = argparse.ArgumentParser(description='Build the name lists for the person heuristic.')
    ap.add_argument('--settings')
    S.configure(ap.parse_args().settings)
    from names_dataset import NameDataset

    nd = NameDataset()
    S.STATE.mkdir(parents=True, exist_ok=True)
    for path, first, n in ((S.FIRST_NAMES, True, 1000), (S.LAST_NAMES, False, 300)):
        got = set()
        for v in nd.get_top_names(n=n, use_first_names=first).values():
            for lst in v.values() if isinstance(v, dict) else [v]:
                got.update(lst)
        path.write_text('\n'.join(sorted(x for x in got if x.isalpha() and len(x) > 1)))
        print(f'{path}: {len(got)} names')


if __name__ == '__main__':
    main()
