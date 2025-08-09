#!/usr/bin/env python
# -*- coding: utf-8 -*-
# @Time    : 2025/8/9 15:21
# @Author  : Sihan Ma
# @File    : game_cli.py
# @Software: PyCharm

import os, json, yaml, random
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from openai import OpenAI

ROOT = os.path.dirname(os.path.abspath(__file__))
AGENTS = yaml.safe_load(open(os.path.join(ROOT, "agents.yaml"), "r", encoding="utf-8"))
CASE = yaml.safe_load(open(os.path.join(ROOT, "cases", "hahawa_lockroom_01.yaml"), "r", encoding="utf-8"))

client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
console = Console()
state = {"bag": set(), "phase": 1}
history = {c: [] for c in CASE["contacts"]}

def chat_once(agent, text):
    msgs = [{"role":"system","content":AGENTS[agent]["system"]},{"role":"user","content":text}]
    resp = client.chat.completions.create(model="gpt-4o-mini", messages=msgs, temperature=0.7)
    return resp.choices[0].message.content.strip()

def try_unlock(contact, text):
    out=[]
    for ev in CASE["evidences"]:
        if ev["id"] in state["bag"]: continue
        req = ev.get("unlock",{}).get("require_contact")
        if req and req != contact: continue
        keys = ev.get("unlock",{}).get("any_contains",[])
        if any(k in text for k in keys):
            state["bag"].add(ev["id"]); out.append(ev)
    return out

def show_evidences(evs):
    for ev in evs:
        console.print(Panel(json.dumps(ev["payload"], ensure_ascii=False, indent=2), title=f"证据：{ev['label']}"))

console.print(Panel(CASE["title"], subtitle="输入 /end 提交结论"))
console.print(Panel(CASE["police_brief_1"], title="警方机器人"))
contacts = CASE["contacts"]

while True:
    who = Prompt.ask("对谁说话？", choices=contacts + ["/end"], default="群聊")
    if who == "/end":
        guess = Prompt.ask("请输入你指认的凶手（如：柳如烟）")
        ok = (guess == CASE["culprit"] and len(state["bag"]) >= CASE["win_condition"]["min_evidence"])
        console.print("[green]胜利！" if ok else "[red]未达标（凶手不对或证据不足）")
        break
    text = Prompt.ask(f"[你→{who}]")
    evs = try_unlock(who, text)
    agent = who if who != "群聊" else random.choice([k for k in AGENTS if k != "警方机器人"])
    reply = chat_once(agent, text)
    console.print(Panel(reply, title=agent))
    evs += try_unlock(who, reply)
    if evs: show_evidences(evs)
    if state["phase"] == 1 and len(state["bag"]) >= 2:
        state["phase"] = 2
        console.print(Panel(CASE["police_brief_2"], title="警方机器人"))
