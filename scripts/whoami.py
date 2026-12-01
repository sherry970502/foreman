#!/usr/bin/env python3
"""认人：从已认证的 99U 会话权威识别"当前机器属于谁"（2026-11-14 多用户地基）。

痛点：身份原本靠 .env 的 USER_ID 文本，填错/忘改就会"以别人的身份办事"。
正解：office_list_todos 返回的每条待办都带 to_user_id（=派给登录人），它来自
已认证会话，是权威身份锚点。本脚本据此认出 user_id，写 state/identity.json，
并和 .env 的 USER_ID 交叉核对——不一致就告警，绝不静默按错身份跑。

用法：
  whoami.py            识别并写 state/identity.json；打印结论与任何不一致告警
  whoami.py --check    只核对不写盘（退出码 0=一致/1=不一致或未登录）
输出：JSON {"user_id","user_name","source","verified_at","env_user_id","warning"?}
"""
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from resolve_shortlink import _client, OFFICE_PROFILE  # 复用 W2M 定位与 Client  # noqa: E402

IDENTITY = ROOT / "state" / "identity.json"


def env_value(key):
    try:
        for ln in (ROOT / ".env").read_text().splitlines():
            ln = ln.strip()
            if ln.startswith(key + "=") and not ln.startswith("#"):
                return ln.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


def session_identity():
    """从会话权威认 user_id：office_list_todos 每条待办的 to_user_id=登录人。"""
    c = _client(OFFICE_PROFILE)
    try:
        resp = c.call("office_list_todos", {"query": {"$limit": 3}})
    finally:
        c.close()
    items = (((resp or {}).get("data") or {}).get("items")) or []
    for it in items:
        uid = it.get("real_to_user_id") or it.get("to_user_id")
        if uid:
            return str(uid)
    return None


def session_label(uid):
    """补采 99U 人员选择器整串标签（去个人化 #5）：UC 身份探针的 nick_name 就是
    表单 _label_orgUser_* 的整串值（如“张三（always）”）。扫有 _nd_identity_probe
    的 profile 逐个试，先成者赢；探针自带 identity 校验，登录人≠身份钉会被拒。best-effort。"""
    import glob
    from resolve_shortlink import W2M
    for mani in sorted(glob.glob(f"{W2M}/work/web2mcp/*/profiles/*/manifest.json")):
        try:
            ops = json.load(open(mani)).get("operations") or []
        except Exception:
            continue
        if not any(o.get("name") == "_nd_identity_probe" for o in ops):
            continue
        try:
            c = _client(mani[: -len("/manifest.json")])
            try:
                d = (c.call("_nd_identity_probe", {}) or {}).get("data") or {}
            finally:
                c.close()
            if str(d.get("user_id")) == str(uid) and (d.get("nick_name") or d.get("real_name")):
                return d.get("nick_name") or d.get("real_name")
        except Exception:
            continue
    return None


def main(argv):
    check_only = "--check" in argv
    env_uid = env_value("USER_ID")
    env_name = env_value("USER_NAME")
    try:
        uid = session_identity()
    except Exception as e:
        out = {"error": f"认人失败（多半是 99U 未登录或无待办）：{e}",
               "env_user_id": env_uid}
        print(json.dumps(out, ensure_ascii=False))
        return 1

    if not uid:
        out = {"error": "会话里取不到 to_user_id（99U 未登录、或当前无待办可据此认人）",
               "env_user_id": env_uid}
        print(json.dumps(out, ensure_ascii=False))
        return 1

    out = {
        "user_id": uid,
        "user_name": env_name or "(未核实，取自 .env)",
        "source": "99U会话 office_list_todos.to_user_id",
        "verified_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "env_user_id": env_uid,
    }
    label = session_label(uid)
    if label:
        out["user_label"] = label  # 表单人员标签整串，供 W2M_ACTOR_NAME/_actor_name
        out["label_source"] = "_nd_identity_probe.nick_name"
    # 交叉核对：.env 文本 vs 会话权威
    if env_uid and env_uid != uid:
        out["warning"] = (f"⚠️ 身份不一致：.env 的 USER_ID={env_uid}，但当前登录会话是 {uid}。"
                          f"契约会以会话身份({uid})办事——若这台机不是 {uid} 本人，请立刻停并改 .env，"
                          f"否则会以错误身份提交。")
    elif not env_uid:
        out["warning"] = f"提示：.env 的 USER_ID 为空，已按会话身份 {uid} 认定。建议把 .env 补上以便双保险。"

    if not check_only:
        IDENTITY.parent.mkdir(exist_ok=True)
        IDENTITY.write_text(json.dumps(out, ensure_ascii=False, indent=2))
    print(json.dumps(out, ensure_ascii=False))
    return 0 if not (env_uid and env_uid != uid) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
