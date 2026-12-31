"""
Run Multi-Source Job Collection.
Fetches new European jobs from Greenhouse, Lever, Ashby, Recruitee and Arbeitnow.
Applies capped 7-day lookback and cross-source deduplication.

Usage:
    python scripts/run_collection.py [--source all|layer1|greenhouse|lever|ashby|recruitee|arbeitnow] [--lookback 7]
"""

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from collector.unified_collector import UnifiedCollector


def main():
    parser = argparse.ArgumentParser(description="Collect jobs from Layer 1 target markets or company ATS.")
    parser.add_argument(
        "--source",
        choices=["all", "layer1", "greenhouse", "lever", "ashby", "recruitee", "arbeitnow"],
        default="all",
        help="Target source to collect from (default: all - Layer 1 broad market)",
    )
    parser.add_argument(
        "--lookback",
        type=int,
        default=7,
        help="Maximum lookback window in days (default: 7)",
    )
    args = parser.parse_args()

    print("==================================================")
    print("   AI JOB AGENT — MULTI-SOURCE JOB COLLECTION    ")
    print(f"   Target: {args.source.upper()} | Lookback: {args.lookback} days")
    print("==================================================")

    collector = UnifiedCollector()

    enable_l1 = args.source in ("all", "layer1")
    enable_gh = args.source == "greenhouse"
    enable_lever = args.source == "lever"
    enable_ashby = args.source == "ashby"
    enable_recruitee = args.source == "recruitee"
    enable_arbeitnow = args.source == "arbeitnow"

    stats = collector.collect_from_all_sources(
        enable_layer1=enable_l1,
        enable_greenhouse=enable_gh,
        enable_lever=enable_lever,
        enable_ashby=enable_ashby,
        enable_recruitee=enable_recruitee,
        enable_arbeitnow=enable_arbeitnow,
        max_lookback_days=args.lookback,
    )

    collector.close()

    print("\n==================================================")
    print("COLLECTION SUMMARY")
    print(f"Total Fetched:        {stats['total_fetched']}")
    print(f"Duplicates Skipped:   {stats['duplicates_skipped']}")
    print(f"New Unique Saved:     {stats['new_jobs_saved']}")
    print("By Source Breakdown:")
    for src, data in stats["sources_summary"].items():
        if isinstance(data, dict):
            print(f"  • {src:30s} -> {data.get('saved', 0)} new (fetched {data.get('fetched', 0)}, dupes {data.get('duplicates', 0)}, filtered {data.get('filtered', 0)})")
        else:
            print(f"  • {src:30s} -> {data} new jobs")
    print("==================================================")


if __name__ == "__main__":
    main()
