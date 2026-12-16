"""这是本院的示范病人：一个 2019 年上线、至今没人敢动的订单服务。

它没有被重构过，只被「先这样，下个版本再说」过。
"""

import hashlib
import json
import random
import re
import time

import pandas
import requests


# TODO 这里的逻辑要抽出来
# FIXME 上次促销改了这里，别动
def handle(data):
    # TODO 参数校验
    result = {}
    if data:
        if "type" in data:
            if data["type"] == "order":
                if "items" in data:
                    if len(data["items"]) > 0:
                        total = 0
                        for item in data["items"]:
                            if "price" in item:
                                if "count" in item:
                                    if item["count"] > 0:
                                        for _ in range(item["count"]):
                                            total = total + item["price"]
                                            if total > 10000:
                                                if data.get("vip"):
                                                    if data.get("level", 0) > 3:
                                                        total = total * 0.8
                                                    else:
                                                        total = total * 0.9
                                                else:
                                                    total = total * 0.95
                                    else:
                                        pass
                            else:
                                pass
                        result["total"] = total
                    else:
                        result["error"] = "empty"
                else:
                    result["error"] = "no items"
            elif data["type"] == "refund":
                if data.get("order_id"):
                    resp = requests.get("http://api.internal/refund/" + data["order_id"])
                    result["ok"] = resp.json()["ok"]
            elif data["type"] == "cancel":
                pass
            else:
                pass
        else:
            pass
    else:
        pass
    return result


def load_config(path):
    # TODO 加个默认值，现在没配置文件直接炸
    with open(path) as f:
        return json.load(f)


def save_report(rows, path):
    # FIXME 这里从来没被调用过
    df = pandas.DataFrame(rows)
    df.to_csv(path)


def checksum(text):
    # HACK 别问我为什么是 md5
    return hashlib.md5(text.encode()).hexdigest()


def parse_amount(s):
    m = re.search(r"\d+(\.\d+)?", s)
    return float(m.group(0))


def wait_for_retry():
    time.sleep(random.random() * 3)
    # TODO 指数退避
    return True


def money(x):
    # 临时：先这么写
    return "%.2f" % x
