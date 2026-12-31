"""Re-evaluate queued jobs without changing applications. Source refresh is optional."""
import argparse
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from analyzer.profile_loader import load_career_profile
from analyzer.qualification.service import requalify


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db',type=Path,default=ROOT/'database/jobs.db')
    parser.add_argument('--refresh-sources',action='store_true',help='Bounded public-source verification; no LLM or paid provider calls')
    parser.add_argument('--request-budget',type=int,default=None)
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    result=requalify(args.db,load_career_profile(),refresh=args.refresh_sources,budget=args.request_budget)
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding='utf-8')
    print(json.dumps({'counts':result['counts'],'conflicts':result['conflicts']},indent=2))
if __name__=='__main__':main()
