"""Score partcheck against hand-labelled ground truth (eval/ground_truth.json).

usage: python evaluate.py [--truth eval/ground_truth.json]

Only labelled parts are scored. A verdict counts as correct when it matches the
label, as UNCERTAIN when the tool declined to commit, and as wrong otherwise.
"""
import argparse
import json
import os

import partcheck as pc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--truth", default=os.path.join("eval", "ground_truth.json"))
    a = ap.parse_args()
    truth = json.load(open(a.truth, encoding="utf-8"))
    tot = {"correct": 0, "uncertain": 0, "wrong": 0}
    for t in truth:
        files = pc.find_case_files(t["case"], real=os.path.join(t["case"], t["real"]))
        res = {r.stencil: r for r in pc.analyze(files)["results"]}
        row = {"correct": 0, "uncertain": 0, "wrong": 0}
        notes = []
        for ids, want in ((t["present"], pc.PRESENT), (t["absent"], pc.ABSENT)):
            for sid in ids:
                got = res[sid].status
                kind = "correct" if got == want else "uncertain" if got == pc.UNCERTAIN else "wrong"
                row[kind] += 1
                if kind != "correct":
                    notes.append(f"#{sid} want {want} got {got} (ncc {res[sid].ncc_score:.2f}, tex {res[sid].texture_std:.1f})")
        for k in tot:
            tot[k] += row[k]
        print(f"{t['case']}/{t['real']:<24} correct {row['correct']:>2}  uncertain {row['uncertain']:>2}  wrong {row['wrong']:>2}")
        for n in notes:
            print("     ", n)
    n = sum(tot.values())
    print(f"\nTOTAL over {n} labelled part-verdicts: {tot['correct']} correct, "
          f"{tot['uncertain']} uncertain, {tot['wrong']} wrong")


if __name__ == "__main__":
    main()
