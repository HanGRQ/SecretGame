#!/usr/bin/env python
# -*- coding: utf-8 -*-
# @Time    : 2025/8/9 15:21
# @Author  : Sihan Ma
# @File    : app.py
# @Software: PyCharm

# app/app.py — Drawer UI 版
import os, random, json, yaml, re
import streamlit as st

# ---------- 基础加载 ----------
ROOT = os.path.dirname(os.path.abspath(__file__))
AGENTS_PATH = os.path.join(ROOT, "agents.yaml")
CASE_PATH = os.path.join(ROOT, "cases", "hahawa_lockroom_01.yaml")
CONFIG_PATH = os.path.join(ROOT, "config.yaml")

def load_yaml(path: str):
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)

AGENTS = load_yaml(AGENTS_PATH)
CASE = load_yaml(CASE_PATH)
CONFIG = load_yaml(CONFIG_PATH) if os.path.exists(CONFIG_PATH) else {}

PLATFORM = (CONFIG.get("PLATFORM") or os.getenv("PLATFORM") or "qianfan").lower()

def _clean(s: str | None):
    if not s:
        return s
    # 去前后空白和零宽字符；移除内部空白（防止复制带换行/空格）
    s2 = s.strip().replace("\u200b", "")
    return re.sub(r"\s+", "", s2)

def _mask(s: str | None):
    return s[:4] + "..." + s[-4:] if s and len(s) > 8 else str(s)

# ---------- 模型客户端 ----------
_qf_chat = None
QF_MODEL = None
_oi_client = None
OI_MODEL = None

# —— Qianfan V2 (IAM AK/SK) 初始化：多策略兜底 ——
import qianfan, re, streamlit as st

# 读取配置（你已有 CONFIG，可复用）
qf_group = CONFIG.get("QIANFAN") if isinstance(CONFIG.get("QIANFAN"), dict) else {}
QF_AK = qf_group.get("AK") or CONFIG.get("QIANFAN_AK") or os.getenv("QIANFAN_AK")
QF_SK = qf_group.get("SK") or CONFIG.get("QIANFAN_SK") or os.getenv("QIANFAN_SK")
QF_MODEL = (qf_group.get("MODEL") or CONFIG.get("QIANFAN_MODEL") or "ernie-4.0-8k").strip()

def _clean(s):
    if not s: return s
    s2 = s.strip().replace("\u200b","")
    return re.sub(r"\s+", "", s2)

QF_AK = _clean(QF_AK)
QF_SK = _clean(QF_SK)

def _mask(s): return s[:4] + "..." + s[-4:] if s and len(s) > 8 else str(s)

st.info(f"qianfan SDK 版本：{getattr(qianfan, '__version__', 'unknown')}")
st.info(f"Qianfan AK: {_mask(QF_AK)} | SK长度: {len(QF_SK) if QF_SK else 0}")

if not (QF_AK and QF_SK):
    st.error("未检测到千帆 IAM AK/SK。请在 config.yaml 写 QIANFAN.AK / QIANFAN.SK（或扁平 QIANFAN_AK / QIANFAN_SK），或设为环境变量。")
    st.stop()

_qf_chat = None
errors = []

# 尝试 1：显式 version=2 且参数名 ak/sk
try:
    _qf_chat = qianfan.ChatCompletion(version=2, ak=QF_AK, sk=QF_SK)
except Exception as e:
    errors.append(f"ak/sk 失败：{e}")
    _qf_chat = None

# 尝试 2：显式 version=2 且参数名 access_key/secret_key（部分版本需要）
if _qf_chat is None:
    try:
        _qf_chat = qianfan.ChatCompletion(version=2, access_key=QF_AK, secret_key=QF_SK)
    except Exception as e:
        errors.append(f"access_key/secret_key 失败：{e}")
        _qf_chat = None

# 尝试 3：设置全局，再构造（个别版本只读全局）
if _qf_chat is None:
    try:
        qianfan.AK = QF_AK
        qianfan.SK = QF_SK
        _qf_chat = qianfan.ChatCompletion(version=2)
    except Exception as e:
        errors.append(f"全局 AK/SK 失败：{e}")
        _qf_chat = None

if _qf_chat is None:
    st.error("千帆 V2 初始化失败：\n" + "\n".join(f"- {x}" for x in errors))
    st.stop()

# 健康检查
def _extract_text(payload):
    # 结构 A：{"result": "..."}
    if isinstance(payload, dict) and payload.get("result"):
        return payload["result"]
    # 结构 B：{"choices":[{"message":{"content":"..."}}]}
    try:
        return payload["choices"][0]["message"]["content"]
    except Exception:
        return None

_ping = _qf_chat.do(model=QF_MODEL, messages=[{"role":"user","content":"ping"}])
text = _extract_text(_ping)
if not text:
    import json
    from copy import deepcopy
    d = deepcopy(_ping)
    # 避免过长，这里可选截断
    st.error("千帆健康检查失败，返回内容：\n" + json.dumps(d, ensure_ascii=False, indent=2))
    st.stop()
else:
    st.success("✅ 千帆健康检查通过")


# ====== 统一的 chat_once ======
def chat_once(agent_name: str, user_msg: str, temperature: float = 0.7) -> str:
    sys_prompt = AGENTS[agent_name]["system"]
    messages = [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": user_msg},
    ]
    try:
        resp = _qf_chat.do(model=QF_MODEL, messages=messages, temperature=temperature)
        # 先取 result，再取 choices[0].message.content
        if isinstance(resp, dict) and resp.get("result"):
            return resp["result"].strip()
        try:
            return resp["choices"][0]["message"]["content"].strip()
        except Exception:
            return f"[系统提示] 未能解析模型回复：{str(resp)[:200]}"
    except Exception as e:
        return f"[系统提示] 模型接口调用失败：{e}"


# ---------- 证据触发 ----------
def try_unlock(contact: str, text: str):
    unlocked = []
    for ev in CASE["evidences"]:
        if ev["id"] in st.session_state["bag_ids"]:
            continue
        # require_contact：限定从哪个联系人处触发
        req = ev.get("unlock", {}).get("require_contact")
        if req and req != contact:
            continue
        keys = ev.get("unlock", {}).get("any_contains", [])
        if any(k in text for k in keys):
            st.session_state["bag_ids"].add(ev["id"])
            unlocked.append(ev)
    return unlocked

def police_push(stage: int):
    if stage == 1 and not st.session_state.get("police_1"):
        st.session_state["police_1"] = True
        st.session_state["history"]["群聊"].append(
            {"role":"警方机器人", "content": CASE["police_brief_1"]}
        )
    if stage == 2 and not st.session_state.get("police_2"):
        st.session_state["police_2"] = True
        st.session_state["history"]["群聊"].append(
            {"role":"警方机器人", "content": CASE["police_brief_2"]}
        )

# ---------- 初始化状态 ----------
st.set_page_config(page_title="聊天室·谁是凶手 — 哈哈娃家族篇", layout="wide")

if "history" not in st.session_state:
    st.session_state["history"] = {c: [] for c in CASE["contacts"]}
    st.session_state["bag_ids"] = set()
    st.session_state["phase"] = 1
    st.session_state["guess"] = ""
    st.session_state["target"] = CASE["contacts"][0]  # 默认选中“群聊”
    # 开场：把背景与玩法提示推送到群聊
    intro_text = (CASE.get("background","") + "\n\n" + CASE.get("how_to_play","")).strip()
    if intro_text:
        st.session_state["history"]["群聊"].append({"role":"系统", "content": intro_text})
    police_push(1)

# ---------- 顶部标题 ----------
st.title("聊天室·谁是凶手 — 哈哈娃家族篇")

# ---------- 顶部抽屉栏（左：3个抽屉；右：2个抽屉） ----------
left_drawers, spacer, right_drawers = st.columns([4, 1, 4], gap="large")

# ===== 左侧抽屉们 =====
with left_drawers:
    c1, c2, c3 = st.columns(3)

    # 抽屉 1：联系人
    with c1.popover("👥 联系人（点我展开）", use_container_width=True):
        st.markdown("**选择聊天对象**")
        st.session_state["target"] = st.radio(
            label="",
            options=CASE["contacts"],
            index=CASE["contacts"].index(st.session_state.get("target", CASE["contacts"][0])),
            key="contact_radio"
        )
        st.caption("提示：私聊更容易拿到“原件/原图/票据”。")

    # 抽屉 2：人物简介
    with c2.popover("🧭 人物简介（点我展开）", use_container_width=True):
        st.markdown("**人物卡**")
        for ch in CASE.get("characters", []):
            st.markdown(f"**{ch['name']}**（{ch['role']}）")
            st.caption(ch["bio"])

    # 抽屉 3：怎么玩
    with c3.popover("🎮 怎么玩（点我展开）", use_container_width=True):
        st.markdown(CASE.get("how_to_play", ""))
        if CASE.get("starter_questions"):
            st.markdown("**建议提问（点按钮填入输入框）**")
            btn_cols = st.columns(2)
            for i, q in enumerate(CASE["starter_questions"]):
                if btn_cols[i % 2].button(q, key=f"starter_{i}"):
                    st.session_state["input_text"] = q
                    st.rerun()

# ===== 右侧抽屉们 =====
with right_drawers:
    r1, r2 = st.columns(2)

    # 抽屉 4：证据背包
    with r1.popover("🧰 证据背包（点我展开）", use_container_width=True):
        if not st.session_state["bag_ids"]:
            st.caption("（还没有证据，先去聊天撬一撬吧～）")
        for ev in CASE["evidences"]:
            if ev["id"] in st.session_state["bag_ids"]:
                with st.expander("📁 " + ev["label"], expanded=False):
                    st.code(
                        ev["payload"] if isinstance(ev["payload"], str)
                        else json.dumps(ev["payload"], ensure_ascii=False, indent=2),
                        language=None
                    )

    # 抽屉 5：董事会判定
    with r2.popover("⚖️ 董事会判定（点我展开）", use_container_width=True):
        st.markdown("**提交你的指认**（需要 ≥3 条关键证据）")
        guess = st.text_input("凶手是谁？（如：柳如烟）", value=st.session_state.get("guess",""), key="guess_input_pop")
        col_j1, col_j2 = st.columns([1,1])
        if col_j1.button("判定结果", type="primary"):
            st.session_state["guess"] = guess
            need = CASE["win_condition"]["min_evidence"]
            ok = (guess == CASE["culprit"] and len(st.session_state["bag_ids"]) >= need)
            if ok:
                st.success("✅ 正确！你拿到了足够证据并成功指认。")
            else:
                st.error(f"❌ 未达标：凶手不匹配或证据不足（需要≥{need}）。")
        if col_j2.button("查看警方时间线"):
            with st.expander("警方通报 / 追加", expanded=True):
                st.code(CASE["police_brief_1"])
                st.code(CASE["police_brief_2"])

st.divider()

# ---------- 中间聊天主窗 ----------
target = st.session_state["target"]
st.subheader(f"与【{target}】的聊天")
chat_box = st.container(height=480, border=True)
with chat_box:
    for msg in st.session_state["history"][target]:
        speaker = msg["role"]
        st.markdown(f"**{speaker}**：{msg['content']}")

# 聊天输入与发送
user_text = st.text_input("我说：", key="input_text", placeholder="在这里输入内容，或打开【怎么玩】抽屉点一键提问…")
col_send1, col_send2 = st.columns([1, 4])
if col_send1.button("发送", use_container_width=True):
    text = user_text.strip()
    if text:
        # 记录我的发言
        st.session_state["history"][target].append({"role":"我", "content": text})
        # 我的话也可能触发证据
        evs = try_unlock(target, text)
        # 角色回复（群聊→随机挑一个非警方角色）
        agent = target if target != "群聊" else random.choice(
            [k for k in AGENTS.keys() if k != "警方机器人"]
        )
        reply = chat_once(agent, text)
        st.session_state["history"][target].append({"role": agent, "content": reply})
        # 对方发言也可能触发证据（口误等）
        evs += try_unlock(target, reply)
        # 阶段推进：拿到≥2条证据时推送警方追加
        if st.session_state["phase"] == 1 and len(st.session_state["bag_ids"]) >= 2:
            st.session_state["phase"] = 2
            police_push(2)
        # 交互反馈：若有新证据，给个 toast
        if evs:
            st.toast(f"🎯 解锁 {len(evs)} 条新证据，去右上【证据背包】查看", icon="🧩")
        st.rerun()
