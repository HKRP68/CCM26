"""Audit the most recent 1,000 full-length IPL matches in a Cricsheet JSON ZIP.

Data source: https://cricsheet.org/downloads/ipl_json.zip (Cricsheet).
Usage: python -m tools.audit_cricsheet_death ipl_json.zip
Excludes shortened matches, Super Overs and matches without two innings.
Reports all deliveries in mutually exclusive engine buckets and a separate
conventional legal-ball scoreless rate (includes scoreless wickets).
"""
import argparse
from collections import Counter
import json
from zipfile import ZipFile


def eligible(match):
    info = match["info"]
    innings = [i for i in match.get("innings", []) if not i.get("super_over")]
    return (info.get("overs") == 20 and len(innings) == 2
            and not info.get("outcome", {}).get("method")
            and all(i.get("target", {}).get("overs", 20) == 20 for i in innings)
            and all(i.get("overs") for i in innings))


def audit(path, n=1000):
    matches = []
    with ZipFile(path) as archive:
        for name in archive.namelist():
            if not name.endswith(".json"):
                continue
            match = json.loads(archive.read(name))
            if eligible(match):
                matches.append((match["info"]["dates"][0], name, match))
    matches.sort(key=lambda item: (item[0], item[1]), reverse=True)
    if len(matches) < n:
        raise ValueError(f"Only {len(matches)} eligible matches; requested {n}")
    selected = matches[:n]
    counts = {over: Counter() for over in range(16, 21)}
    for _, _, match in selected:
        for inn in match["innings"]:
            if inn.get("super_over"):
                continue
            for over in inn["overs"]:
                number = over["over"] + 1
                if number not in counts:
                    continue
                c = counts[number]
                for delivery in over["deliveries"]:
                    r = delivery["runs"]
                    e = delivery.get("extras", {})
                    illegal = "wides" in e or "noballs" in e
                    wicket = any(w["kind"] != "retired hurt"
                                 for w in delivery.get("wickets", []))
                    c["deliveries"] += 1
                    if not illegal:
                        c["legal"] += 1
                        c["scoreless"] += r["total"] == 0
                    if wicket:
                        key = "Wicket"
                    elif r["extras"]:
                        key = "Extras"
                    else:
                        key = {0: "Dot", 1: "Single", 2: "Double", 3: "Three",
                               4: "Four", 6: "Six"}.get(r["batter"], "Other")
                    c[key] += 1
    total = sum(counts.values(), Counter())
    return selected[-1][0], selected[0][0], counts, total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip")
    parser.add_argument("--matches", type=int, default=1000)
    args = parser.parse_args()
    if args.matches <= 0:
        parser.error("--matches must be positive")
    first, last, counts, total = audit(args.zip, args.matches)
    print(f"Cricsheet IPL: {args.matches} matches, {first} to {last}")
    for over, c in [*counts.items(), ("Overall", total)]:
        row = {key: round(100 * c[key] / c["deliveries"], 3)
               for key in ("Dot", "Single", "Double", "Three", "Four", "Six",
                           "Wicket", "Extras", "Other")} if c["deliveries"] else {}
        print(over, "deliveries", c["deliveries"], row,
              "scoreless/legal %", round(100 * c["scoreless"] / c["legal"], 3)
              if c["legal"] else None)


if __name__ == "__main__":
    main()
