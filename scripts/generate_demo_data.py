"""Write the fictional, deliberately messy demo dataset.

    python scripts/generate_demo_data.py --out demo --seed 42

Same seed, same files, byte for byte. The planted problems are listed in
<out>/planted_problems.json so a run's results can be checked against them.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from onboard.demo_data import generate  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="demo")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--scale", type=float, default=1.0, help="1.0 is about 4,800 rows")
    args = parser.parse_args()
    planted = generate(Path(args.out), seed=args.seed, scale=args.scale)
    print(f"Wrote {Path(args.out) / 'drop'}")
    print(json.dumps(planted, indent=2))


if __name__ == "__main__":
    main()
