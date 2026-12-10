"""One bounded live probe of the existing local AMap credential. Never prints it.
Run only with public test POIs deliberately chosen by the operator.
"""
import argparse
import json
import time
from amap_wallet import AmapWallet, MapUnavailable

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--city",required=True)
    p.add_argument("--origin",required=True)
    p.add_argument("--destination",required=True)
    p.add_argument("--mode",choices=("walk","drive","transit"),default="walk")
    args=p.parse_args()
    a=AmapWallet(args.city)
    report={"provider":"高德地图","configured":a.configured(),"city":args.city,"status":"NOT_RUN"}
    try:
        t=time.monotonic()
        x=a.search(args.origin)
        y=a.search(args.destination)
        report["search_ms"]=round((time.monotonic()-t)*1000)
        origins=[row for row in x if row["name"]==args.origin]
        destinations=[row for row in y if row["name"]==args.destination]
        report["candidate_counts"]=[len(x),len(y)]
        if len(origins)!=1 or len(destinations)!=1:
            report["status"]="NEEDS_DECISION"
            report["candidates"]=[[r["name"] for r in x],[r["name"] for r in y]]
        else:
            t=time.monotonic()
            route=a.route(origins[0],destinations[0],args.mode)
            report.update(status="PASS",route_ms=round((time.monotonic()-t)*1000),
                          mode=args.mode,minutes=route["time_min"],meters=route["meters"],
                          geometry_status=route["geometry_status"])
    except MapUnavailable as e:
        report.update(status="FAIL",reason_code=e.code)
    except Exception:
        report.update(status="FAIL",reason_code="PROBE_FAILED")
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return 0 if report["status"]=="PASS" else 1

if __name__=="__main__":raise SystemExit(main())
