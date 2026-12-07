#!/usr/bin/env python3
"""Network_NMS Zabbix 자동 등록 (여러 번 실행해도 같은 결과 — 이미 있으면 갱신만 한다).

하는 일
  1. 전역 매크로 {$SNMP_COMMUNITY}  ← ../.env 의 SNMP_COMMUNITY (비밀 매크로, 기존 값 재사용)
  2. 호스트 그룹  Network/WAN · Firewall · Core · Server-SW · Access, NMS/Server
  3. 호스트       ../inventory.csv (environment=test 제외) → SNMPv2 인터페이스 + OS별 Cisco 템플릿 + ICMP Ping
                  Network-NMS-Server → Zabbix agent2 (Linux + Docker 템플릿)
  4. 네트워크 맵  ../config/topology-links.csv 로 장비 간 링크를 그린다 (장애 시 노드 빨간색)
  5. 대시보드     "Network NMS" (문제 목록·심각도별 문제·호스트 가용성·토폴로지 맵·시계)
  6. 알림         Discord 미디어 + 트리거 액션 "Network NMS → Discord" — 기본 꺼짐(중복 알림 방지)

장비에는 접속·설정하지 않는다(SNMP 읽기·ICMP 만). 장비 계정·암호를 만들지 않는다.
사용: python3 provision.py [--url http://192.168.0.8:8080] [--user Admin] [--password zabbix]
"""
import argparse
import csv
import json
import os
import sys
import urllib.request
from collections import OrderedDict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

ROLE_GROUP = OrderedDict([
    ("wan", "Network/WAN"),
    ("firewall", "Network/Firewall"),
    ("core", "Network/Core"),
    ("server-sw", "Network/Server-SW"),
    ("access", "Network/Access"),
])
SERVER_GROUP = "NMS/Server"
OS_TEMPLATE = {
    "ios": "Cisco IOS by SNMP",
    "nxos": "Cisco Nexus 9000 Series by SNMP",
    "asa": "Cisco ASAv by SNMP",
}
SERVER_HOST = "Network-NMS-Server"
SERVER_TEMPLATES = ["Linux by Zabbix agent active", "Docker by Zabbix agent 2"]
AGENT_IP = "172.30.50.1"  # compose.yaml zbx 브리지 게이트웨이 (agent2 ListenIP)
MAP_NAME = "Network NMS Topology"
DASH_NAME = "Network NMS"
ACTION_NAME = "Network NMS → Discord"


def read_env(path):
    env = {}
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


class Api:
    def __init__(self, url):
        self.url = url.rstrip("/") + "/api_jsonrpc.php"
        self.token = None

    def __call__(self, method, params):
        headers = {"Content-Type": "application/json-rpc"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode()
        with urllib.request.urlopen(urllib.request.Request(self.url, body, headers), timeout=30) as r:
            res = json.load(r)
        if "error" in res:
            raise RuntimeError(f"{method}: {res['error'].get('data') or res['error']}")
        return res["result"]


def ensure_group(api, name):
    g = api("hostgroup.get", {"filter": {"name": [name]}, "output": ["groupid"]})
    return g[0]["groupid"] if g else api("hostgroup.create", {"name": name})["groupids"][0]


def template_ids(api, names):
    found = api("template.get", {"filter": {"host": names}, "output": ["templateid", "host"]})
    by = {t["host"]: t["templateid"] for t in found}
    missing = [n for n in names if n not in by]
    if missing:
        raise RuntimeError(f"템플릿 없음: {missing}")
    return [{"templateid": by[n]} for n in names]


def ensure_host(api, name, groupid, templates, interface, tags, desc):
    existing = api("host.get", {"filter": {"host": [name]}, "output": ["hostid"],
                                "selectInterfaces": ["interfaceid", "type"]})
    params = {"groups": [{"groupid": groupid}], "templates": templates, "tags": tags,
              "description": desc, "inventory_mode": 1}
    if existing:
        hostid = existing[0]["hostid"]
        api("host.update", dict(params, hostid=hostid))
        same = [i for i in existing[0]["interfaces"] if i["type"] == str(interface["type"])]
        if same:
            iface = {k: v for k, v in interface.items() if k != "type"}
            api("hostinterface.update", dict(iface, interfaceid=same[0]["interfaceid"]))
        else:
            api("hostinterface.create", dict(interface, hostid=hostid))
        return hostid, "updated"
    hostid = api("host.create", dict(params, host=name, interfaces=[interface]))["hostids"][0]
    return hostid, "created"


def ensure_global_macro(api, macro, value, secret=True):
    m = api("usermacro.get", {"globalmacro": True, "filter": {"macro": macro}, "output": ["globalmacroid"]})
    p = {"macro": macro, "value": value, "type": 1 if secret else 0,
         "description": "Network_NMS .env SNMP_COMMUNITY (provision.py)"}
    if m:
        p.pop("macro")
        api("usermacro.updateglobal", dict(p, globalmacroid=m[0]["globalmacroid"]))
    else:
        api("usermacro.createglobal", p)


def build_map(api, hosts):
    """hosts: name -> (hostid, role). topology-links.csv 를 장비쌍 단위로 묶어 링크 1개로 그린다."""
    layer_y = {"wan": 60, "firewall": 190, "core": 320, "server-sw": 450, "access": 580}
    by_role = OrderedDict((r, []) for r in layer_y)
    for name, (_, role) in hosts.items():
        if role in by_role:
            by_role[role].append(name)
    width = 1200
    selements, sid = [], {}
    n = 0
    for role, names in by_role.items():
        names.sort()
        step = width // (len(names) + 1) if names else 0
        for i, name in enumerate(names, 1):
            n += 1
            sid[name] = str(n)
            selements.append({"selementid": str(n), "elementtype": 0,
                              "elements": [{"hostid": hosts[name][0]}],
                              "iconid_off": "0", "x": step * i - 40, "y": layer_y[role],
                              "label": "{HOST.NAME}\n{HOST.CONN}"})
    if SERVER_HOST in hosts:
        n += 1
        sid["NMS"] = sid[SERVER_HOST] = str(n)
        selements.append({"selementid": str(n), "elementtype": 0,
                          "elements": [{"hostid": hosts[SERVER_HOST][0]}], "iconid_off": "0",
                          "x": width - 120, "y": 450, "label": "NMS Server\n192.168.255.254"})

    icons = {i["name"]: i["imageid"] for i in api("image.get", {"output": ["imageid", "name"],
                                                               "filter": {"imagetype": 1}})}
    icon_for = {"wan": "Router_(96)", "firewall": "Firewall_(96)", "core": "Switch_(96)",
                "server-sw": "Switch_(96)", "access": "Switch_(64)", "server": "Server_(96)"}
    fallback = next(iter(icons.values()))
    for el in selements:
        hostname = next((k for k, v in sid.items() if v == el["selementid"] and k != "NMS"), None)
        role = "server" if hostname == SERVER_HOST else hosts[hostname][1]
        el["iconid_off"] = icons.get(icon_for.get(role), fallback)

    pairs = OrderedDict()
    path = os.path.join(ROOT, "config", "topology-links.csv")
    if os.path.exists(path):
        for row in csv.DictReader(open(path, encoding="utf-8")):
            a, b = row["a_device"], row["b_device"]
            if a not in sid or b not in sid or a == b:
                continue
            key = tuple(sorted((a, b)))
            p = pairs.setdefault(key, {"ifs": [], "bundle": set(), "role": row.get("link_role", "")})
            p["ifs"].append(f"{row['a_if']}↔{row['b_if']}")
            if row.get("bundle"):
                p["bundle"].add(row["bundle"])
    links = []
    for (a, b), p in pairs.items():
        label = ",".join(sorted(p["bundle"])) or p["role"]
        if len(p["ifs"]) > 1:
            label += f" x{len(p['ifs'])}"
        links.append({"selementid1": sid[a], "selementid2": sid[b], "label": label,
                      "color": "00AA00", "drawtype": 2 if "peer" in p["role"] else 0})

    params = {"name": MAP_NAME, "width": width, "height": 700, "label_type": 0,
              "expandproblem": 1, "highlight": 1, "show_unack": 0, "label_location": 0,
              "selements": selements, "links": links}
    old = api("map.get", {"filter": {"name": MAP_NAME}, "output": ["sysmapid"]})
    if old:
        api("map.update", dict(params, sysmapid=old[0]["sysmapid"]))
        return old[0]["sysmapid"], len(links)
    return api("map.create", params)["sysmapids"][0], len(links)


def build_dashboard(api, sysmapid, groupids):
    def gfield(i, gid):
        return {"type": 2, "name": f"groupids.{i}", "value": gid}
    net_groups = [gfield(i, g) for i, g in enumerate(groupids)]
    widgets = [
        {"type": "problemsbysv", "name": "심각도별 문제", "x": 0, "y": 0, "width": 48, "height": 4,
         "fields": net_groups},
        {"type": "hostavail", "name": "호스트 가용성", "x": 48, "y": 0, "width": 16, "height": 4,
         "fields": net_groups},
        {"type": "clock", "name": "KST", "x": 64, "y": 0, "width": 8, "height": 4, "fields": []},
        {"type": "map", "name": "토폴로지", "x": 0, "y": 4, "width": 40, "height": 12,
         "fields": [{"type": 8, "name": "sysmapid.0", "value": sysmapid}]},
        {"type": "problems", "name": "현재 문제", "x": 40, "y": 4, "width": 32, "height": 12,
         "fields": net_groups + [{"type": 0, "name": "show_lines", "value": 25}]},
    ]
    params = {"name": DASH_NAME, "display_period": 30, "auto_start": 1,
              "pages": [{"name": "Overview", "widgets": widgets}]}
    old = api("dashboard.get", {"filter": {"name": DASH_NAME}, "output": ["dashboardid"]})
    if old:
        api("dashboard.update", dict(params, dashboardid=old[0]["dashboardid"]))
        return old[0]["dashboardid"]
    return api("dashboard.create", params)["dashboardids"][0]


def build_alerting(api, webhook, groupids):
    mt = api("mediatype.get", {"filter": {"name": "Discord"}, "output": ["mediatypeid", "status"]})
    if not mt:
        return "Discord 미디어 타입 없음 — 건너뜀"
    mtid = mt[0]["mediatypeid"]
    admin = api("user.get", {"filter": {"username": "Admin"}, "output": ["userid"]})[0]
    # Webhook 은 CLAUDE.md 규칙 7 에 따라 Zabbix DB 에 넣지 않는다.
    # 켜려면: Users → Admin → Media 에 Discord(Webhook) 추가 후 액션을 Enabled 로 바꾼다.

    conds = [{"conditiontype": 0, "operator": 0, "value": g} for g in groupids]
    params = {
        "name": ACTION_NAME, "eventsource": 0, "status": 1,  # 1 = 꺼짐
        "esc_period": "1h",
        "filter": {"evaltype": 2, "conditions": conds},  # OR (그룹 중 하나)
        "operations": [{"operationtype": 0, "opmessage": {"default_msg": 1, "mediatypeid": mtid},
                        "opmessage_usr": [{"userid": admin["userid"]}]}],
        "recovery_operations": [{"operationtype": 11, "opmessage": {"default_msg": 1}}],
    }
    old = api("action.get", {"filter": {"name": ACTION_NAME}, "output": ["actionid"]})
    if old:
        params.pop("eventsource")
        api("action.update", dict(params, actionid=old[0]["actionid"]))
    else:
        api("action.create", params)
    return "Discord 액션 준비(꺼짐, Webhook 미설정)"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://192.168.0.8:8080")
    ap.add_argument("--user", default="Admin")
    ap.add_argument("--password", default=os.environ.get("ZABBIX_PASSWORD", "zabbix"))
    a = ap.parse_args()

    env = read_env(os.path.join(ROOT, ".env"))
    community = env.get("SNMP_COMMUNITY")
    if not community:
        sys.exit("../.env 에 SNMP_COMMUNITY 가 없습니다.")

    api = Api(a.url)
    api.token = api("user.login", {"username": a.user, "password": a.password})

    ensure_global_macro(api, "{$SNMP_COMMUNITY}", community)
    print("매크로 {$SNMP_COMMUNITY} 설정 (secret)")

    gids = {role: ensure_group(api, g) for role, g in ROLE_GROUP.items()}
    server_gid = ensure_group(api, SERVER_GROUP)

    icmp = template_ids(api, ["ICMP Ping"])
    hosts = OrderedDict()
    for row in csv.DictReader(open(os.path.join(ROOT, "inventory.csv"), encoding="utf-8")):
        if row["environment"] == "test" or row["source_kind"] != "network":
            continue
        name, ip, os_, role = row["device"], row["source_ip"], row["os"], row["role"]
        if os_ not in OS_TEMPLATE or role not in gids:
            print(f"  건너뜀 {name}: os={os_} role={role}")
            continue
        iface = {"type": 2, "main": 1, "useip": 1, "ip": ip, "dns": "", "port": "161",
                 "details": {"version": 2, "bulk": 1, "community": "{$SNMP_COMMUNITY}"}}
        tags = [{"tag": "role", "value": role}, {"tag": "os", "value": os_},
                {"tag": "project", "value": "Network_NMS"}]
        tpl = template_ids(api, [OS_TEMPLATE[os_]])
        try:
            hostid, st = ensure_host(api, name, gids[role], tpl + icmp, iface, tags, row.get("notes", ""))
        except RuntimeError as e:  # Cisco 템플릿이 이미 ICMP 를 포함하면 중복 링크 오류
            if "ICMP" not in str(e) and "already" not in str(e):
                raise
            hostid, st = ensure_host(api, name, gids[role], tpl, iface, tags, row.get("notes", ""))
        hosts[name] = (hostid, role)
        print(f"  {st:7} {name:7} {ip:16} {OS_TEMPLATE[os_]}")

    agent_iface = {"type": 1, "main": 1, "useip": 1, "ip": AGENT_IP, "dns": "", "port": "10050"}
    hostid, st = ensure_host(api, SERVER_HOST, server_gid, template_ids(api, SERVER_TEMPLATES),
                             agent_iface, [{"tag": "role", "value": "nms-server"},
                                           {"tag": "project", "value": "Network_NMS"}],
                             "NMS 서버 192.168.255.254 (Docker 호스트, agent2)")
    hosts[SERVER_HOST] = (hostid, "server")
    print(f"  {st:7} {SERVER_HOST} (agent2 {AGENT_IP})")

    sysmapid, nlinks = build_map(api, hosts)
    print(f"맵 '{MAP_NAME}' 노드 {len(hosts)}개, 링크 {nlinks}개")
    did = build_dashboard(api, sysmapid, list(gids.values()) + [server_gid])
    print(f"대시보드 '{DASH_NAME}' id={did}")
    print(build_alerting(api, None, list(gids.values())))
    print(f"\n웹: {a.url}  (대시보드 → {DASH_NAME})")


if __name__ == "__main__":
    main()
