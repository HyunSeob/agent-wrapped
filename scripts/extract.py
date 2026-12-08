#!/usr/bin/env python3
"""Agent Wrapped 2026: unify local logs across coding agents into one stats JSON.

Reads only local files on this machine. Nothing is uploaded anywhere.
"""
import argparse
import collections
import datetime as dt
import json
import math
import os
import sys

# Ensure sibling package import works when invoked from any cwd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from adapters import ADAPTERS
from adapters.common import AGENT_META, model_family, year_bounds

IDLE_GAP = 20 * 60      # Gap between agent events before starting a new burst
PRESENCE_GAP = 30 * 60  # Gap between user prompts before starting a new sitting
TAIL_SITTING = 5 * 60   # Reading tail after last prompt in a sitting
TAIL_AGENT = 2 * 60     # Tail after last event in an agent burst


def hour_label(h):
    if h == 0:
        return "12 AM"
    if h < 12:
        return f"{h} AM"
    if h == 12:
        return "12 PM"
    return f"{h - 12} PM"


def merge_intervals(timestamps, gap, tail):
    """Build merged [start, end] intervals from sorted timestamps."""
    if not timestamps:
        return []
    ts = sorted(timestamps)
    intervals = []
    s = e = ts[0]
    for t in ts[1:]:
        if t - e <= gap:
            e = t
        else:
            intervals.append((s, e + tail))
            s = e = t
    intervals.append((s, e + tail))
    return intervals


def total_interval_sec(intervals):
    return sum(max(0.0, e - s) for s, e in intervals)


def distribute_intervals(intervals, daily_map, hour_arr):
    """Distribute interval durations accurately into local date and hour-of-day buckets."""
    for s, e in intervals:
        cur = s
        while cur < e:
            dto = dt.datetime.fromtimestamp(cur)
            next_hr = dto.replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1)
            nxt = min(e, next_hr.timestamp())
            dur_h = (nxt - cur) / 3600.0
            dkey = dto.date().isoformat()
            daily_map[dkey] += dur_h
            hour_arr[dto.hour] += dur_h
            cur = nxt


def compute_streak(active_dates):
    if not active_dates:
        return 0, None, None
    days = sorted(dt.date.fromisoformat(d) for d in active_dates)
    best = cur = 1
    best_start = cur_start = days[0]
    best_end = days[0]
    for i in range(1, len(days)):
        if (days[i] - days[i - 1]).days == 1:
            cur += 1
        else:
            cur = 1
            cur_start = days[i]
        if cur >= best:
            best = cur
            best_start = cur_start
            best_end = days[i]
    return best, best_start.isoformat(), best_end.isoformat()


def assign_model_roles(model_stats, total_turns):
    """Assign honest, data-backed behavioral roles to ALL meaningful models (>= 5 turns)."""
    ranked = sorted(model_stats.values(), key=lambda m: (-m["turns"], -m["agent_hours"]))
    top = [m for m in ranked if m["turns"] >= 5]
    if not top:
        top = ranked[:4]
    if not top:
        return []

    # Compute baseline averages across active models
    n = len(top)
    avg_shell = sum(m["dna"]["shell"] for m in top) / n or 0.01
    avg_edit = sum(m["dna"]["edit"] for m in top) / n or 0.01
    avg_read = sum(m["dna"]["read"] + m["dna"]["web"] for m in top) / n or 0.01
    avg_orch = sum(m["dna"]["orchestrate"] for m in top) / n or 0.01
    avg_sess = sum(m["avg_session_min"] for m in top) / n or 1.0
    avg_out = sum(m["avg_out_tokens"] for m in top) / n or 1.0
    avg_night = sum(m["night_share"] for m in top) / n or 0.01

    ROLE_META = {
        "everyday_driver": ("Everyday Driver", "Primary workhorse"),
        "heavy_lifter": ("Heavy Lifter", "Longest deep sessions"),
        "code_surgeon": ("Code Surgeon", "Highest direct edit share"),
        "scout": ("Scout", "Read & research specialist"),
        "shell_operator": ("Shell Operator", "Terminal-first execution"),
        "orchestrator": ("Orchestrator", "Delegation & workflows"),
        "midnight_copilot": ("Midnight Co-Pilot", "Late-night companion"),
        "sprinter": ("Sprinter", "Short rapid-fire sessions"),
        "specialist": ("Specialist", "Targeted auxiliary turns"),
    }

    def pick_role(m):
        """Pick each model's truest behavioral role directly from its own stats (no artificial forced collisions)."""
        d = m["dna"]
        rw = d["read"] + d["web"]
        has_tools = m["tool_calls"] >= 10
        candidates = []
        if m["share"] >= 0.40:
            candidates.append((3.4 + m["share"], "everyday_driver"))
        if has_tools and rw >= 0.45:
            candidates.append((2.4 + rw * 1.6, "scout"))
        if has_tools and d["edit"] >= 0.14 and d["edit"] >= avg_edit * 1.4:
            candidates.append((2.7 + d["edit"] * 3.0, "code_surgeon"))
        if has_tools and d["orchestrate"] >= 0.12:
            candidates.append((2.1 + d["orchestrate"] * 2.5, "orchestrator"))
        if m["avg_session_min"] >= max(35.0, avg_sess * 1.35):
            candidates.append((2.1 + (m["avg_session_min"] / max(avg_sess, 1.0)) * 0.5, "heavy_lifter"))
        if has_tools and d["shell"] >= 0.72:
            candidates.append((1.9 + d["shell"], "shell_operator"))
        if m["avg_session_min"] > 0 and m["avg_session_min"] <= min(12.0, avg_sess * 0.65) and m["turns"] >= 20:
            candidates.append((1.85 + (avg_sess / max(m["avg_session_min"], 1.0)) * 0.25, "sprinter"))
        if m["night_share"] >= 0.28:
            candidates.append((1.8 + m["night_share"], "midnight_copilot"))
        if not candidates:
            if has_tools and rw >= 0.35:
                candidates.append((1.2, "scout"))
            elif has_tools and d["shell"] >= 0.50:
                candidates.append((1.1, "shell_operator"))
            else:
                candidates.append((1.0, "specialist"))
        candidates.sort(reverse=True)
        return candidates[0][1]

    out = []
    for m in top:
        rk = pick_role(m)
        title, tagline = ROLE_META[rk]
        d = m["dna"]
        rw_pct = round((d["read"] + d["web"]) * 100)
        sh_pct = round(d["shell"] * 100)
        ed_pct = round(d["edit"] * 100)
        or_pct = round(d["orchestrate"] * 100)

        if rk == "everyday_driver":
            proof = f"{round(m['agent_hours'], 1)}h worked · {sh_pct}% shell / {rw_pct}% read"
        elif rk == "heavy_lifter":
            proof = f"{round(m['avg_session_min'])}m avg session · {round(m['agent_hours'], 1)}h total"
        elif rk == "code_surgeon":
            proof = f"{ed_pct}% direct edits · {rw_pct}% read · {or_pct}% orchestrate"
        elif rk == "scout":
            ratio = (d["read"] + d["web"]) / max(d["edit"], 0.01)
            proof = f"{rw_pct}% read & research · {ratio:.1f}× read-to-edit"
        elif rk == "shell_operator":
            proof = f"{sh_pct}% shell commands · {m['tool_calls']:,} tool calls"
        elif rk == "orchestrator":
            proof = f"{or_pct}% delegation & tasks · {m['sessions']:,} sessions"
        elif rk == "midnight_copilot":
            proof = f"{round(m['night_share'] * 100)}% after midnight · peak {hour_label(m['peak_hour'])}"
        elif rk == "sprinter":
            proof = f"{round(m['avg_session_min'])}m avg session · {m['turns']:,} turns"
        else:
            proof = f"{m['turns']:,} turns · {round(m['agent_hours'], 1)}h total"

        out.append({
            "name": m["name"],
            "family": model_family(m["name"]),
            "primary_agent": m["primary_agent"],
            "color": AGENT_META.get(m["primary_agent"], {}).get("color", "#D97757"),
            "role_key": rk,
            "role_title": title,
            "tagline": tagline,
            "proof": proof,
            "share": round(m["share"], 4),
            "turns": m["turns"],
            "sessions": m["sessions"],
            "agent_hours": round(m["agent_hours"], 1),
            "avg_session_min": round(m["avg_session_min"], 1),
            "tokens": m["tokens"],
            "cost_usd": round(m["cost_usd"], 2),
            "tool_calls": m["tool_calls"],
            "tools_per_turn": round(m["tools_per_turn"], 2),
            "night_share": round(m["night_share"], 3),
            "peak_hour": m["peak_hour"],
            "dna": {
                "shell": round(d["shell"], 3),
                "edit": round(d["edit"], 3),
                "read": round(d["read"] + d["web"], 3),
                "orchestrate": round(d["orchestrate"], 3),
            },
        })
    return out


def _trait_score(val, p50, p85):
    """Map a raw trait to a bounded 0-10 logistic percentile score (p50 -> 5.0, p85 -> 8.0)."""
    scale = max((p85 - p50) / math.log(4.0), 1e-6)
    z = max(-12.0, min(12.0, (val - p50) / scale))
    return 10.0 / (1.0 + math.exp(-z))


def choose_archetype(totals, agents_list, model_roles, night_share, peak_hour):
    """Choose a balanced multi-agent developer archetype and personalized line.

    Each of the 6 traits is mapped onto the same bounded 0-10 logistic scale
    calibrated around realistic coding-agent developer medians (p50 -> 5.0)
    and standout thresholds (p85 -> 8.0), so unbounded metrics (like long
    streaks or high session concurrency) cannot drown out bounded traits
    (like after-midnight share, multi-agent diversity, or shell share).
    """
    top_agent = agents_list[0]["name"] if agents_list else "AI"
    shares = [a["share"] for a in agents_list if a.get("share", 0) > 0]
    n_agents = sum(1 for s in shares if s >= 0.08)
    n_eff = 1.0 / max(sum(s * s for s in shares), 1e-6) if shares else 1.0
    lev = totals["leverage"]
    peak_par = totals["peak_parallel_sessions"]
    streak = totals["longest_streak_days"]
    tool_calls = totals.get("tool_calls", 0)
    shell_heavy = (
        sum(m["dna"]["shell"] * m["share"] for m in model_roles)
        / max(sum(m["share"] for m in model_roles), 0.01)
        if model_roles else 0
    )
    par_idx = max(0.0, lev - 1.0) * 0.55 + max(0.0, peak_par - 1.0) * 0.22

    scores = {
        "conductor": _trait_score(par_idx, 1.25, 2.40),
        "polyglot": _trait_score(n_eff, 1.85, 2.95) if len(shares) >= 2 else 0.5,
        "night_shift": _trait_score(night_share, 0.125, 0.25),
        "marathoner": _trait_score(totals["longest_focus_hours"], 4.4, 7.4),
        "terminal_whisperer": _trait_score(shell_heavy, 0.365, 0.54) if tool_calls >= 50 else 0.5,
        "relentless_shipper": _trait_score(streak, 16.5, 34.5),
    }
    key = max(scores, key=lambda k: scores[k])

    CATALOG = {
        "conductor": (
            "The Conductor",
            f"{peak_par} active sessions in one 10-min window, {lev}× your own clock — you direct a fleet, not a single chat.",
        ),
        "polyglot": (
            "The Polyglot",
            f"{n_agents} active agents in rotation, each on its own beat. Right model, right job, every time.",
        ),
        "night_shift": (
            "The Night Shift",
            f"Peak flow at {hour_label(peak_hour)} with {round(night_share * 100)}% of your hours after midnight.",
        ),
        "marathoner": (
            "The Marathoner",
            f"{totals['longest_focus_hours']} hours in a single sitting. Once you're in flow, nobody stops the clock.",
        ),
        "terminal_whisperer": (
            "The Terminal Whisperer",
            f"Shell commands first, questions later — {top_agent} and your CLI barely took a breath.",
        ),
        "relentless_shipper": (
            "The Relentless Shipper",
            f"{streak} straight days on the board. Momentum wasn't a phase; it was the default.",
        ),
    }
    title, line = CATALOG[key]
    return {
        "key": key,
        "title": title,
        "line": line,
        "scores": {k: round(v, 3) for k, v in sorted(scores.items(), key=lambda kv: -kv[1])},
    }


def extract(year=2026):
    y0, y1 = year_bounds(year)

    all_events = []
    all_prompts = []
    all_turns = []
    all_tools = []
    adapter_counts = {}

    for agent_id, agent_name, fn in ADAPTERS:
        ev, pr, tr, tl = fn(y0, y1)
        if ev or pr or tr:
            adapter_counts[agent_id] = {
                "events": len(ev),
                "prompts": len(pr),
                "turns": len(tr),
                "tools": len(tl),
            }
            all_events.extend(ev)
            all_prompts.extend(pr)
            all_turns.extend(tr)
            all_tools.extend(tl)

    if not all_events:
        return None

    # Sort chronologically
    all_events.sort(key=lambda x: x[0])
    all_prompts.sort(key=lambda x: x[0])
    all_turns.sort(key=lambda x: x[0])

    # 1. Sitting hours (unified user wall-clock time across all agents)
    prompt_ts = [p[0] for p in all_prompts]
    if prompt_ts:
        sitting_intervals = merge_intervals(prompt_ts, PRESENCE_GAP, TAIL_SITTING)
    else:
        sitting_intervals = merge_intervals([e[0] for e in all_events], IDLE_GAP, TAIL_AGENT)
    hours_together = total_interval_sec(sitting_intervals) / 3600.0

    # Daily & hourly sitting distribution
    daily_hours = collections.defaultdict(float)
    hourly_hours = [0.0] * 24
    distribute_intervals(sitting_intervals, daily_hours, hourly_hours)

    # 2. Per-session agent work intervals -> total parallel agent hours & per-agent/project/model hours
    sess_events = collections.defaultdict(list)
    sess_agent = {}
    sess_proj_votes = collections.defaultdict(collections.Counter)
    sess_model_votes = collections.defaultdict(collections.Counter)

    # Bucket parallelism (10-minute windows)
    bucket_sessions = collections.defaultdict(set)
    bucket_agents = collections.defaultdict(set)

    for ts, sid, aid, proj, mod in all_events:
        sess_events[sid].append(ts)
        sess_agent[sid] = aid
        if proj:
            sess_proj_votes[sid][proj] += 1
        if mod:
            sess_model_votes[sid][mod] += 1
        b = int(ts // 600)
        bucket_sessions[b].add(sid)
        bucket_agents[b].add(aid)

    peak_bucket = max(bucket_sessions, key=lambda b: len(bucket_sessions[b]))
    peak_parallel_sessions = len(bucket_sessions[peak_bucket])
    peak_agent_bucket = max(bucket_agents, key=lambda b: len(bucket_agents[b]))
    peak_parallel_agents = len(bucket_agents[peak_agent_bucket])

    # Capture REAL session event spans inside the peak 10-minute parallel window for Card 02
    pb_start = peak_bucket * 600
    pb_end = pb_start + 600
    peak_sess_spans = collections.defaultdict(list)
    for ts, sid, aid, _, _ in all_events:
        if pb_start <= ts <= pb_end:
            peak_sess_spans[(aid, sid)].append(ts)
    peak_parallel_window = {
        "start": dt.datetime.fromtimestamp(pb_start).isoformat(timespec="minutes"),
        "end": dt.datetime.fromtimestamp(pb_end).isoformat(timespec="minutes"),
        "session_count": len(peak_sess_spans),
        "lanes": [
            {
                "agent": aid,
                "s": round((min(tsl) - pb_start) / 600.0, 3),
                "e": round(min(1.0, max((max(tsl) - pb_start) / 600.0, (min(tsl) - pb_start) / 600.0 + 0.035)), 3),
                "events": len(tsl),
            }
            for (aid, _), tsl in sorted(peak_sess_spans.items(), key=lambda kv: (min(kv[1]), kv[0][0]))
        ],
    }

    agent_hours_by_id = collections.defaultdict(float)
    agent_sessions_by_id = collections.Counter()
    agent_days_by_id = collections.defaultdict(set)
    daily_agent_hours = collections.defaultdict(lambda: collections.defaultdict(float))
    hour_agent_hours = [collections.defaultdict(float) for _ in range(24)]

    proj_hours = collections.defaultdict(float)
    proj_sessions = collections.Counter()
    proj_agent_hours = collections.defaultdict(lambda: collections.defaultdict(float))

    model_session_durations = collections.defaultdict(list)
    model_agent_hours = collections.defaultdict(float)
    model_agent_votes = collections.defaultdict(collections.Counter)

    total_agent_hours = 0.0
    for sid, ts_list in sess_events.items():
        aid = sess_agent[sid]
        ivs = merge_intervals(ts_list, IDLE_GAP, TAIL_AGENT)
        dur_h = total_interval_sec(ivs) / 3600.0
        total_agent_hours += dur_h
        agent_hours_by_id[aid] += dur_h
        agent_sessions_by_id[aid] += 1

        # Distribute this session's hours to day & hour per agent
        s_daily = collections.defaultdict(float)
        s_hourly = [0.0] * 24
        distribute_intervals(ivs, s_daily, s_hourly)
        for dkey, hval in s_daily.items():
            agent_days_by_id[aid].add(dkey)
            daily_agent_hours[dkey][aid] += hval
        for h_idx, hval in enumerate(s_hourly):
            if hval > 0:
                hour_agent_hours[h_idx][aid] += hval

        # Project attribution for this session
        proj = sess_proj_votes[sid].most_common(1)[0][0] if sess_proj_votes[sid] else None
        if proj:
            proj_hours[proj] += dur_h
            proj_sessions[proj] += 1
            proj_agent_hours[proj][aid] += dur_h

        # Model attribution for this session
        mod = sess_model_votes[sid].most_common(1)[0][0] if sess_model_votes[sid] else None
        if mod:
            model_session_durations[mod].append(dur_h * 60.0)
            model_agent_hours[mod] += dur_h
            model_agent_votes[mod][aid] += 1

    # 3. Turns, tokens, costs by agent and by model
    agent_prompts = collections.Counter(p[5] for p in all_prompts)
    agent_turns = collections.Counter()
    agent_tokens = collections.Counter()
    agent_cost = collections.defaultdict(float)
    agent_tools = collections.Counter(t[2] for t in all_tools)

    tok_in = tok_out = tok_cw = tok_cr = 0
    total_cost_usd = 0.0

    model_turns = collections.Counter()
    model_tokens = collections.Counter()
    model_out_tokens = collections.Counter()
    model_cost = collections.defaultdict(float)
    model_hours_hist = collections.defaultdict(lambda: [0] * 24)
    model_night_turns = collections.Counter()

    for ts, sid, aid, proj, mod, raw_m, tin, tout, tcw, tcr, cost in all_turns:
        tot_t = tin + tout + tcw + tcr
        tok_in += tin
        tok_out += tout
        tok_cw += tcw
        tok_cr += tcr
        total_cost_usd += cost

        agent_turns[aid] += 1
        agent_tokens[aid] += tot_t
        agent_cost[aid] += cost

        if mod:
            model_turns[mod] += 1
            model_tokens[mod] += tot_t
            model_out_tokens[mod] += tout
            model_cost[mod] += cost
            model_agent_votes[mod][aid] += 1
            h = dt.datetime.fromtimestamp(ts).hour
            model_hours_hist[mod][h] += 1
            if 0 <= h < 5:
                model_night_turns[mod] += 1

    # Tool counts by model & category
    model_tool_cats = collections.defaultdict(collections.Counter)
    model_tool_total = collections.Counter()
    subagents_count = 0
    for ts, sid, aid, mod, tname, cat, is_sub in all_tools:
        if is_sub:
            subagents_count += 1
        if mod:
            model_tool_total[mod] += 1
            if cat != "other":
                model_tool_cats[mod][cat] += 1

    # 4. Build Roster (agents list) + Timeline ribbon (skip empty test probes)
    agents_list = []
    for aid, meta in AGENT_META.items():
        if aid not in agent_sessions_by_id:
            continue
        ah = agent_hours_by_id[aid]
        agents_list.append({
            "id": aid,
            "name": meta["name"],
            "short": meta["short"],
            "color": meta["color"],
            "agent_hours": round(ah, 1),
            "share": round(ah / max(total_agent_hours, 0.001), 4),
            "sessions": agent_sessions_by_id[aid],
            "prompts": agent_prompts[aid],
            "turns": agent_turns[aid],
            "tokens": agent_tokens[aid],
            "cost_usd": round(agent_cost[aid], 2),
            "tool_calls": agent_tools[aid],
            "active_days": len(agent_days_by_id[aid]),
        })
    agents_list.sort(key=lambda a: (-a["agent_hours"], -a["turns"]))
    agents_list = [a for a in agents_list if agent_hours_by_id[a["id"]] >= 0.1 or a["turns"] >= 5] or agents_list[:1]

    # 5. Build Model Roles
    total_turns_count = sum(model_turns.values()) or 1
    model_stats = {}
    for mod, tcnt in model_turns.items():
        cats = model_tool_cats[mod]
        cat_sum = sum(cats.values()) or 1
        durs = model_session_durations.get(mod) or []
        avg_sess_min = (sum(durs) / len(durs)) if durs else 0.0
        primary_ag = model_agent_votes[mod].most_common(1)[0][0] if model_agent_votes[mod] else "claude-code"
        h_hist = model_hours_hist[mod]
        pk_h = max(range(24), key=lambda h: h_hist[h])
        model_stats[mod] = {
            "name": mod,
            "primary_agent": primary_ag,
            "turns": tcnt,
            "share": tcnt / total_turns_count,
            "sessions": len(durs) or max(1, tcnt // 8),
            "agent_hours": model_agent_hours[mod],
            "avg_session_min": avg_sess_min,
            "tokens": model_tokens[mod],
            "avg_out_tokens": model_out_tokens[mod] / max(tcnt, 1),
            "cost_usd": model_cost[mod],
            "tool_calls": model_tool_total[mod],
            "tools_per_turn": model_tool_total[mod] / max(tcnt, 1),
            "night_share": model_night_turns[mod] / max(tcnt, 1),
            "peak_hour": pk_h,
            "dna": {
                "shell": cats["shell"] / cat_sum,
                "edit": cats["edit"] / cat_sum,
                "read": cats["read"] / cat_sum,
                "web": cats["web"] / cat_sum,
                "orchestrate": cats["orchestrate"] / cat_sum,
            },
        }
    model_roles = assign_model_roles(model_stats, total_turns_count)

    # 6. Heatmap, Streak, Busiest Day
    active_dates = sorted(daily_hours.keys())
    streak_days, streak_start, streak_end = compute_streak(active_dates)

    daily_agent = {}
    daily_agent_days = collections.Counter()
    for dkey in active_dates:
        if daily_agent_hours[dkey]:
            dom = max(daily_agent_hours[dkey], key=lambda a: daily_agent_hours[dkey][a])
        else:
            dom = agents_list[0]["id"]
        daily_agent[dkey] = dom
        daily_agent_days[dom] += 1

    # Find first "shift day" where a runner-up agent overtook the overall #1 agent
    top_agent_id = agents_list[0]["id"] if agents_list else None
    shift_day = None
    for dkey in active_dates:
        if daily_agent[dkey] != top_agent_id and daily_agent_hours[dkey].get(daily_agent[dkey], 0) >= 1.0:
            shift_day = {
                "date": dkey,
                "agent": daily_agent[dkey],
                "hours": round(daily_agent_hours[dkey][daily_agent[dkey]], 1),
            }
            break

    # Daily stacked timeline for Roster sparkline
    daily_stack = []
    for dkey in active_dates:
        row = {"date": dkey}
        for a in agents_list:
            row[a["id"]] = round(daily_agent_hours[dkey].get(a["id"], 0.0), 2)
        daily_stack.append(row)

    busiest_day_key = max(active_dates, key=lambda d: daily_hours[d])
    busiest_prompts = [p for p in all_prompts if dt.date.fromtimestamp(p[0]).isoformat() == busiest_day_key]
    busiest_day = {
        "date": busiest_day_key,
        "hours": round(daily_hours[busiest_day_key], 1),
        "prompts": len(busiest_prompts),
        "agent": daily_agent.get(busiest_day_key),
    }

    # 7. Peak Hour Clock, Dual Peaks & Night Companion
    peak_hour = max(range(24), key=lambda h: hourly_hours[h])
    # Second distinct peak at least 4 hours away from primary peak
    second_hour = max(
        (h for h in range(24) if min(abs(h - peak_hour), 24 - abs(h - peak_hour)) >= 4),
        key=lambda h: hourly_hours[h],
    )
    dual_peaks = [
        {"hour": peak_hour, "label": hour_label(peak_hour), "hours": round(hourly_hours[peak_hour], 2)},
        {"hour": second_hour, "label": hour_label(second_hour), "hours": round(hourly_hours[second_hour], 2)},
    ]
    total_h_sum = sum(hourly_hours) or 1.0
    night_share = sum(hourly_hours[0:5]) / total_h_sum

    hour_agent = []
    night_agent_totals = collections.defaultdict(float)
    for h in range(24):
        if hour_agent_hours[h]:
            dom = max(hour_agent_hours[h], key=lambda a: hour_agent_hours[h][a])
        else:
            dom = agents_list[0]["id"]
        hour_agent.append(dom)
        if 0 <= h < 5:
            for aid, hv in hour_agent_hours[h].items():
                night_agent_totals[aid] += hv
    night_agent = max(night_agent_totals, key=lambda a: night_agent_totals[a]) if night_agent_totals else agents_list[0]["id"]

    # 8. Top Projects (prefer real projects over ~ / Scratch for #1)
    real_projs = [
        (name, hrs) for name, hrs in proj_hours.items()
        if name not in ("~", "Scratch", "hs")
    ]
    real_projs.sort(key=lambda x: -x[1])
    if len(real_projs) < 6:
        extras = [(n, h) for n, h in proj_hours.items() if n in ("Scratch", "~")]
        extras.sort(key=lambda x: -x[1])
        real_projs.extend(extras)

    projects_out = []
    for pname, phrs in real_projs[:6]:
        ab = proj_agent_hours[pname]
        dom_ag = max(ab, key=lambda a: ab[a]) if ab else agents_list[0]["id"]
        projects_out.append({
            "name": pname,
            "hours": round(phrs, 1),
            "sessions": proj_sessions[pname],
            "primary_agent": dom_ag,
            "agents": {aid: round(v, 2) for aid, v in sorted(ab.items(), key=lambda kv: -kv[1])},
        })

    # Also find "Most Returned To" (highest session count, different from #1 hours if available)
    by_sessions = sorted(real_projs, key=lambda x: (-proj_sessions[x[0]], -x[1]))
    most_returned = None
    for pname, phrs in by_sessions:
        if not projects_out or pname != projects_out[0]["name"]:
            ab = proj_agent_hours[pname]
            most_returned = {
                "name": pname,
                "hours": round(phrs, 1),
                "sessions": proj_sessions[pname],
                "primary_agent": max(ab, key=lambda a: ab[a]) if ab else agents_list[0]["id"],
            }
            break

    # 9. Longest Focus Sitting (from unified user sittings)
    longest_iv = max(sitting_intervals, key=lambda iv: iv[1] - iv[0])
    lf_start, lf_end = longest_iv
    lf_span = max(1.0, lf_end - lf_start)
    lf_prompts = [p for p in all_prompts if lf_start <= p[0] <= lf_end]
    lf_agents_ctr = collections.Counter(p[5] for p in lf_prompts)
    if not lf_agents_ctr:
        for ts, sid, aid, _, _ in all_events:
            if lf_start <= ts <= lf_end:
                lf_agents_ctr[aid] += 1
    lf_agents = [aid for aid, _ in lf_agents_ctr.most_common()]
    lf_projs = collections.Counter(p[3] for p in lf_prompts if p[3] and p[3] not in ("~", "Scratch"))
    lf_proj = lf_projs.most_common(1)[0][0] if lf_projs else (lf_prompts[0][3] if lf_prompts else None)
    lf_first_text = next((p[1] for p in lf_prompts if len(p[1]) >= 8), lf_prompts[0][1] if lf_prompts else "")
    lf_first_text = " ".join(lf_first_text.split())
    if len(lf_first_text) > 160:
        lf_first_text = lf_first_text[:157].rstrip() + "…"
    # Real prompt ticks for Card 08 (exact relative position + real agent per prompt)
    lf_ticks = [
        {"t": round(min(1.0, max(0.0, (p[0] - lf_start) / lf_span)), 4), "agent": p[5]}
        for p in lf_prompts
    ]
    lf_agent_counts = {aid: cnt for aid, cnt in lf_agents_ctr.most_common()}

    longest_focus = {
        "hours": round((lf_end - lf_start) / 3600.0, 1),
        "start": dt.datetime.fromtimestamp(lf_start).isoformat(timespec="minutes"),
        "end": dt.datetime.fromtimestamp(lf_end).isoformat(timespec="minutes"),
        "prompts": len(lf_prompts),
        "agents": lf_agents,
        "agent_counts": lf_agent_counts,
        "prompt_ticks": lf_ticks,
        "project": lf_proj,
        "first_prompt": lf_first_text,
    }

    leverage = round(total_agent_hours / max(hours_together, 0.1), 1)
    tokens_total = tok_in + tok_out + tok_cw + tok_cr
    totals = {
        "hours_together": round(hours_together, 1),
        "agent_hours": round(total_agent_hours, 1),
        "leverage": leverage,
        "sessions": len(sess_events),
        "prompts": len(all_prompts),
        "turns": len(all_turns),
        "tool_calls": len(all_tools),
        "subagents": subagents_count,
        "active_days": len(active_dates),
        "span_days": (dt.date.fromisoformat(active_dates[-1]) - dt.date.fromisoformat(active_dates[0])).days + 1,
        "projects": len(real_projs),
        "tokens_total": tokens_total,
        "tokens_in": tok_in,
        "tokens_out": tok_out,
        "tokens_cache_write": tok_cw,
        "tokens_cache_read": tok_cr,
        "cache_read_share": round(tok_cr / max(tokens_total, 1), 4),
        "api_cost_usd": round(total_cost_usd, 2),
        "longest_streak_days": streak_days,
        "streak_start": streak_start,
        "streak_end": streak_end,
        "peak_parallel_sessions": peak_parallel_sessions,
        "peak_parallel_at": dt.datetime.fromtimestamp(peak_bucket * 600).isoformat(timespec="minutes"),
        "peak_parallel_agents": peak_parallel_agents,
        "longest_focus_hours": longest_focus["hours"],
    }

    archetype = choose_archetype(totals, agents_list, model_roles, night_share, peak_hour)

    return {
        "year": year,
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "date_range": {"start": active_dates[0], "end": active_dates[-1]},
        "totals": totals,
        "peak_parallel_window": peak_parallel_window,
        "agents": agents_list,
        "shift_day": shift_day,
        "daily_stack": daily_stack,
        "model_roles": model_roles,
        "daily": {d: round(daily_hours[d], 2) for d in active_dates},
        "daily_agent": daily_agent,
        "daily_agent_days": dict(daily_agent_days),
        "busiest_day": busiest_day,
        "hours": [round(h, 2) for h in hourly_hours],
        "hour_agent": hour_agent,
        # Full per-hour agent runtime breakdown (not just the argmax), so the clock can stack agents.
        "hour_agents": [
            {aid: round(hv, 2) for aid, hv in sorted(hour_agent_hours[h].items(), key=lambda kv: -kv[1]) if hv > 0}
            for h in range(24)
        ],
        "peak_hour": peak_hour,
        "peak_hour_label": hour_label(peak_hour),
        "dual_peaks": dual_peaks,
        "night_share": round(night_share, 3),
        "night_agent": night_agent,
        "projects": projects_out,
        "most_returned_project": most_returned,
        "longest_focus": longest_focus,
        "archetype": archetype,
        "adapter_counts": adapter_counts,
    }


def main():
    ap = argparse.ArgumentParser(description="Extract 2026 All-Agent Wrapped stats locally.")
    ap.add_argument("--year", type=int, default=2026)
    ap.add_argument("--out", default="dist/wrapped-2026.json")
    args = ap.parse_args()

    data = extract(args.year)
    if not data:
        print(f"No {args.year} coding agent logs found.", file=sys.stderr)
        sys.exit(1)

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)

    t = data["totals"]
    print(f"Wrote {args.out}")
    print(f"Range: {data['date_range']['start']} -> {data['date_range']['end']} ({t['active_days']} active days)")
    print(f"Hours: {t['hours_together']}h together | {t['agent_hours']}h agent labor ({t['leverage']}x leverage)")
    print(f"Scale: {t['sessions']:,} sessions | {t['prompts']:,} prompts | {t['tokens_total']:,} tokens | ${t['api_cost_usd']:,.0f} API eq.")
    print("Roster:")
    for a in data["agents"]:
        print(f"  - {a['name']}: {a['agent_hours']}h ({round(a['share']*100)}%) | {a['sessions']} sessions | {a['tokens']:,} tok | ${a['cost_usd']:,.0f}")
    print("Model Roles:")
    for m in data["model_roles"]:
        print(f"  - {m['name']} -> {m['role_title']} ({round(m['share']*100)}% turns) | {m['proof']} | DNA={m['dna']}")
    print(f"Archetype: {data['archetype']['title']} — {data['archetype']['line']}")


if __name__ == "__main__":
    main()
