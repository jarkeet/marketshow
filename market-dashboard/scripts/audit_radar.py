"""Export reproducible descriptive studies from local data, never submit orders."""
import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import market_radar_view as radar


def save(path, rows):
    with path.open("w", encoding="utf-8-sig",newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def baseline():
    payload = radar.legacy.get_radar()
    if payload["errors"]:
        raise RuntimeError(payload["errors"])
    body = json.dumps(payload,ensure_ascii=False,allow_nan=False,sort_keys=True).encode()
    file = radar.ROOT / ("radar_v1_all_"+payload["env"]["date"]+".json.gz")
    if file.exists():
        if gzip.decompress(file.read_bytes()) != body:
            raise RuntimeError("旧版同日结果有差异，保留原始快照")
    else:
        with file.open("xb") as out:
            out.write(gzip.compress(body,mtime=0))
    print(file,hashlib.sha256(body).hexdigest())


def export():
    view = radar.get_view()
    if view["errors"]:
        raise RuntimeError(view["errors"])
    end = view["date"]
    folder = radar.ROOT / "radar_audit" / end
    folder.mkdir(parents=True, exist_ok=True)
    data = [dict(标的=a["name"],代码=a["code"],分类=a["kind"],行情日=a["date"],估值日=a["val_date"],
                 价格补充=a["extra"],估值口径=a["source"],收盘价=a["now"]["close"],估值分位=a["now"]["val"],
                 位置250日=a["now"]["location"],距高点=a["now"]["dd"],相对60日=a["now"]["rs60"],
                 清单="、".join(radar.research.NAMES[k] for k in a["labels"])) for a in view["items"]]
    save(folder/"positions.csv",data)
    names = {a["slug"]:a["name"] for a in view["items"]}
    rows = []
    for start,stop in [("2016-01-01",end),("2016-01-01","2020-12-31"),("2021-01-01",end)]:
        run = radar.get_view(day=stop,study=True,start=start)
        if start=="2016-01-01" and end==stop:
            save(folder/"events.csv",[dict(观察日=a["day"],指数=a["name"],条件=a["rule"],次日开盘日期=a["entry"],
                                           期间最高=a["high"],期间最低=a["low"],净收益120日=a["r"]) for a in run["events"]])
        for slug,items in {"all":run["rows"],**run["by_asset"]}.items():
            for v in items:
                r = dict(起点=start,截止=run["end"],对象=names.get(slug,"全部境内"),条件=v["name"],
                         标的数=v["assets"],触发次数=v["alerts"],完整样本=v["horizons"][120]["n"],不同触发日=v["dates"],
                         触及次数=v["hits"],触及比例=v["hit"],同期触及比例=v["ref_hit"],
                         期间最低收益中位数=v["worst"],提前覆盖=v["seen"],独立行情=v["rallies"])
                for h,t in v["horizons"].items():
                    for key,desc in [("n","样本"),("win","正收益比例"),("mean","平均收益"),("ref","同期平均"),("median","中位数")]:
                        r[str(h)+"日"+desc]=t[key]
                rows.append(r)
    save(folder/"summary.csv",rows)
    (folder/"coverage.json").write_text(json.dumps(dict(version=view["version"],digest=view["digest"],
              **view["audit"]),ensure_ascii=False,indent=2),encoding="utf-8")
    print(folder,view["digest"],len(data),"标的",len(rows),"行验证结果")


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline",action="store_true",help="只保存旧版回测快照")
    baseline() if parser.parse_args().baseline else export()
