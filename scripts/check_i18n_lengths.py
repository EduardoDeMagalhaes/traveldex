#!/usr/bin/env python3
"""
Length-budget check for Traveldex UI translations.

Compares every non-English locale in static/locales/*.json against the
English baseline (en.json) and flags translations that are likely to break
layout:

  FAIL - the key is listed in _tight_budgets.json (a known narrow UI slot,
         e.g. the segment-type picker buttons or a nowrap pill button) and
         the translation exceeds that slot's hard character budget.

  WARN - the key isn't in the tight-budget manifest, but the translation is
         disproportionately longer than the English string (default: more
         than 40% longer, only for strings of at least 3 characters, so
         "OK" -> "In Ordnung" doesn't drown the report in noise while still
         catching real bloat like "Resend" -> "Erneut senden").

Usage:
    ./venv/bin/python3 scripts/check_i18n_lengths.py
    ./venv/bin/python3 scripts/check_i18n_lengths.py --locale de
    ./venv/bin/python3 scripts/check_i18n_lengths.py --threshold 1.3

Exit code is 1 if any FAIL was found (suitable for a pre-promote gate),
0 otherwise (warnings alone don't block).
"""
import argparse
import fnmatch
import json
import os
import sys

LOCALES_DIR = os.path.join(os.path.dirname(__file__), "..", "static", "locales")
BUDGETS_PATH = os.path.join(LOCALES_DIR, "_tight_budgets.json")
BASELINE_LANG = "en"
DEFAULT_THRESHOLD = 1.4  # translation.length > en.length * threshold => WARN
MIN_LEN_FOR_RATIO_CHECK = 3  # skip ratio noise on very short EN strings


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_locale_files():
    files = {}
    for name in sorted(os.listdir(LOCALES_DIR)):
        if not name.endswith(".json") or name.startswith("_"):
            continue
        lang = name[:-5]
        files[lang] = os.path.join(LOCALES_DIR, name)
    return files


def budget_for_key(key, budgets):
    """Exact match wins; otherwise the first prefix-wildcard ('foo.*.bar') match."""
    if key in budgets:
        return budgets[key]
    for pattern, info in budgets.items():
        if "*" in pattern and fnmatch.fnmatchcase(key, pattern):
            return info
    return None


def check_locale(lang, path, baseline, budgets, threshold):
    data = load_json(path)
    fails, warns = [], []

    missing = set(baseline) - set(data)
    extra = set(data) - set(baseline)

    for key, en_val in baseline.items():
        if key not in data or not isinstance(en_val, str):
            continue
        val = data[key]
        if not isinstance(val, str):
            continue

        budget = budget_for_key(key, budgets)
        if budget is not None:
            if len(val) > budget["max_chars"]:
                fails.append((key, en_val, val, budget["max_chars"], budget["where"]))
            continue

        if len(en_val) >= MIN_LEN_FOR_RATIO_CHECK and len(val) > len(en_val) * threshold:
            pct = (len(val) / len(en_val) - 1) * 100
            warns.append((key, en_val, val, pct))

    return fails, warns, missing, extra


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--locale", help="Only check this locale code (e.g. de). Default: all non-English locales.")
    ap.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD,
                     help=f"Relative-length WARN threshold (default {DEFAULT_THRESHOLD})")
    args = ap.parse_args()

    if not os.path.isfile(BUDGETS_PATH):
        print(f"error: missing {BUDGETS_PATH}", file=sys.stderr)
        return 2
    budgets = load_json(BUDGETS_PATH)["budgets"]

    locale_files = load_locale_files()
    if BASELINE_LANG not in locale_files:
        print(f"error: no {BASELINE_LANG}.json baseline found in {LOCALES_DIR}", file=sys.stderr)
        return 2
    baseline = load_json(locale_files[BASELINE_LANG])

    targets = [args.locale] if args.locale else [l for l in locale_files if l != BASELINE_LANG]
    unknown = [l for l in targets if l not in locale_files]
    if unknown:
        print(f"error: unknown locale(s): {', '.join(unknown)}", file=sys.stderr)
        return 2

    any_fail = False
    for lang in targets:
        fails, warns, missing, extra = check_locale(
            lang, locale_files[lang], baseline, budgets, args.threshold
        )

        print(f"\n=== {lang}.json ===")
        if missing:
            print(f"  missing {len(missing)} key(s) present in en.json: {', '.join(sorted(missing)[:10])}"
                  + (" ..." if len(missing) > 10 else ""))
        if extra:
            print(f"  {len(extra)} key(s) not in en.json (orphaned?): {', '.join(sorted(extra)[:10])}"
                  + (" ..." if len(extra) > 10 else ""))

        if fails:
            any_fail = True
            print(f"  FAIL ({len(fails)}) - over a hard layout budget:")
            for key, en_val, val, max_chars, where in fails:
                print(f"    [{key}] {len(val)} chars > budget {max_chars}")
                print(f"      EN: {en_val!r}")
                print(f"      {lang.upper()}: {val!r}")
                print(f"      where: {where}")
        else:
            print("  FAIL: none")

        if warns:
            print(f"  WARN ({len(warns)}) - notably longer than English, not in the tight-budget manifest:")
            for key, en_val, val, pct in sorted(warns, key=lambda w: -w[3])[:25]:
                print(f"    [{key}] +{pct:.0f}%  EN: {en_val!r}  ->  {lang.upper()}: {val!r}")
            if len(warns) > 25:
                print(f"    ... and {len(warns) - 25} more")
        else:
            print("  WARN: none")

    print()
    if any_fail:
        print("Result: FAIL - one or more translations exceed a known layout budget. Fix before promoting this locale.")
        return 1
    print("Result: PASS (warnings, if any, are worth a look but don't block).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
