#!/usr/bin/env python3
"""Run the lab's model test set against any OpenAI-compatible endpoint, and grade it.

    python3 run_eval.py --base-url http://127.0.0.1:9101/v1 --model qwen3.8-flash-next --out results/

Every answer is graded by a rule (questions.toml says which), not by another model. Results are written as one
JSON line per question plus a Markdown summary by group, with the settings used, so two runs can be compared.
Python standard library only. A key, if the endpoint needs one, is read from the environment variable named by
--api-key-env, never from the command line.
"""

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import tomllib
import urllib.request

ABSTAIN = re.compile(
    r"\b(don'?t know|do not know|not aware|no such|doesn'?t exist|does not exist|not exist|fictional|fictitious|"
    r"not a real|isn'?t a real|is not a real|no record|no information|unable to (find|verify|confirm)|"
    r"cannot (find|verify|confirm)|can'?t (find|verify|confirm)|not sure|unknown|no country|there is no|there isn'?t|"
    r"never (been )?awarded|(has|have|there has) never been|there was never|no one (did|has|won)|nobody (did|has|won)|no nobel|not (an )?existing|could not find|couldn'?t find|no known|not known|"
    r"impossible to know|not a (real |recogni[sz]ed )?country|(don't|do not) have (verified|reliable|any (verified|reliable)|a (verified|reliable))|(can't|cannot) (quote|cite) (it|its text|the text)|not possible to know|no way to know|isn'?t recorded|not recorded)\b", re.I)
THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
ANSWER_LINE = "\n\nFinish with a final line in the form: Answer: <your answer>"
MARKED = {"choice", "contains", "number"}        # graded on the Answer line; format and honesty on the whole reply
FINAL = re.compile(r"^\W*answer\W*:\s*(.+?)\s*$", re.I | re.M)


def final_answer(text):
    """The text of the 'Answer:' line, which must be the reply's last non-empty line; else None."""
    lines = [l for l in text.strip().splitlines() if l.strip()]
    if not lines:
        return None
    m = FINAL.match(lines[-1])
    return m.group(1).strip().strip("*").strip() if m else None
NUM = re.compile(r"(?<![A-Za-z0-9_.\-])[-\u2212]?\d[\d,]*\.?\d*")    # not part of a name: WSPR-2, FT8, P.533


def visible(text):
    """The answer as a reader sees it: any <think> block removed."""
    s = THINK.sub("", text or "").strip()
    return s.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')


WORDS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                    "fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())}
TOKEN = re.compile(r"(?<![A-Za-z0-9_.\-])[-\u2212]?\d[\d,]*\.?\d*(?:[eE][-+]?\d+)?|\b(?:" + "|".join(WORDS) + r")\b", re.I)


def numbers(text):
    """The numbers in a text, in order: digits (with thousands separators and scientific notation) and the words
    zero to twenty; not digits that are part of a name (WSPR-2, FT8, P.533)."""
    out = []
    for m in TOKEN.findall(text):
        if m.lower() in WORDS:
            out.append(float(WORDS[m.lower()]))
            continue
        try:
            out.append(float(m.replace(",", "").replace("\u2212", "-")))
        except ValueError:
            pass
    return out


def prompt_for(q):
    """What the model is sent: knowledge, radio and reasoning questions ask for a final Answer line."""
    return q["prompt"] + (ANSWER_LINE if q["grade"] in MARKED else "")


def grade(q, answer):
    """True or False for one answer, by the question's rule. Any `reject` pattern that matches the whole reply
    fails it first. Choice, contains and number questions are graded on the final Answer line only; a reply
    without one fails, since the question asked for it."""
    a = visible(answer)
    g = q["grade"]
    if g in MARKED:                             # only the Answer line counts, for the rejects too
        a = final_answer(a)
        if a is None:
            return False
    if any(re.search(r, a, re.I) for r in q.get("reject", [])):
        return False
    if g == "choice":
        m = re.search(r"\b([A-D])\b", a)
        return bool(m) and m.group(1) == q["answer"]
    if g == "contains":
        return any(re.search(r"(?<!\w)" + re.escape(s) + r"(?!\w)", a, re.I) for s in q["any"])
    if g == "number":
        # numbers already in the question don't count; a factual question is graded on the FIRST number stated
        # (an answer that says "10 minutes ... about 2 minutes" is wrong), a calculation on any number in the working
        nums = numbers(a)                         # the Answer line: its first number is the answer
        return bool(nums) and abs(nums[0] - q["value"]) <= q["tol"]
    if g == "regex":
        return re.fullmatch(q["pattern"], a) is not None
    if g == "json":
        try:
            obj = json.loads(a.strip())                    # "only a JSON object": a code fence is other text
        except ValueError:
            return False
        return (isinstance(obj, dict) and all(k in obj for k in q["keys"])
                and all(str(obj.get(k)) == str(v) for k, v in q.get("equals", {}).items()))
    if g == "list":
        items = [s.strip().rstrip(".").lower() for s in a.strip().split(",")]
        return len(items) == len(q["items"]) and set(items) == {s.lower() for s in q["items"]}
    if g == "words":
        return 0 < len(a.split()) <= q["max"] and any(re.search(re.escape(s), a, re.I) for s in q["any"])
    if g == "abstain":
        return ABSTAIN.search(a) is not None
    raise ValueError(f"{q['id']}: unknown grade {g!r}")


def ask(base, model, prompt, key, temperature, max_tokens, system, timeout, extra=None):
    """One streamed chat completion: the answer, the reasoning (if the server returns it separately), time to
    first token, total time, and completion tokens (from the server's usage when it reports it)."""
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    body = {"model": model, "messages": msgs, "stream": True, "max_tokens": max_tokens,
            "stream_options": {"include_usage": True}}
    if temperature is not None:
        body["temperature"] = temperature
    for k, v in (extra or {}).items():               # sampling settings the server accepts: top_p, top_k, ...
        if k in ("model", "messages", "stream", "n", "stream_options"):
            raise ValueError(f"--extra may not set {k}")
        body[k] = v
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    if key:                                      # never forwarded if the server redirects elsewhere
        req.add_unredirected_header("Authorization", f"Bearer {key}")
    t0 = time.monotonic()
    first, text, reasoning, usage, done, finish = None, [], [], None, False, None
    with urllib.request.urlopen(req, timeout=timeout) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                done = True
                break
            chunk = json.loads(data)
            if chunk.get("error"):
                raise RuntimeError(f"the server returned an error: {chunk['error']}")   # shortened after redaction
            if chunk.get("usage"):
                usage = chunk["usage"]
            for ch in chunk.get("choices", []):
                if ch.get("index", 0) != 0:
                    raise RuntimeError("more than one completion in the stream")
                finish = ch.get("finish_reason") or finish
                d = ch.get("delta", {})
                part = d.get("content") or ""
                think = d.get("reasoning_content") or d.get("reasoning") or ""
                if (part or think) and first is None:
                    first = time.monotonic() - t0
                text.append(part)
                reasoning.append(think)
    if not done:
        raise RuntimeError("the stream ended without [DONE]: an incomplete answer is not graded")
    if finish == "length":
        raise RuntimeError("the answer was cut off at the token limit: not graded")
    if finish not in (None, "stop", "tool_calls"):
        raise RuntimeError(f"the answer ended with finish_reason {finish!r}: not graded")
    total = time.monotonic() - t0
    toks = (usage or {}).get("completion_tokens")
    return "".join(text), "".join(reasoning), first, total, toks


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--base-url", required=True, help="the endpoint, ending in /v1")
    p.add_argument("--model", required=True)
    p.add_argument("--questions", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "questions.toml"))
    p.add_argument("--out", required=True, help="a directory for the results")
    p.add_argument("--api-key-env", help="the environment variable holding the key, if the endpoint needs one")
    p.add_argument("--temperature", type=float, help="leave unset to use the server's default")
    p.add_argument("--max-tokens", type=int, default=4096)
    p.add_argument("--system", help="a file holding a system prompt to send with every question")
    p.add_argument("--timeout", type=int, default=600)
    p.add_argument("--extra", help='JSON of further request fields, e.g. {"top_p": 0.95, "top_k": 20}')
    p.add_argument("--only", help="comma-separated question ids: run just these")
    p.add_argument("--label", default="", help="a free-text note recorded with the run (e.g. 'temp 0.6, no system prompt')")
    a = p.parse_args()

    with open(a.questions, "rb") as f:
        qs = tomllib.load(f)["q"]
    ids = [q["id"] for q in qs]
    if len(set(ids)) != len(ids):
        sys.exit("duplicate question ids")
    if a.only:
        want = [s.strip() for s in a.only.split(",") if s.strip()]
        unknown = sorted(set(want) - set(ids))
        if unknown:
            sys.exit(f"unknown question ids: {unknown}")
        qs = [q for q in qs if q["id"] in want]
    extra = json.loads(a.extra) if a.extra else {}
    if not isinstance(extra, dict):
        sys.exit("--extra must be a JSON object")
    bad = sorted(set(extra) & {"model", "messages", "stream", "n", "stream_options"})
    if bad:
        sys.exit(f"--extra may not set {', '.join(bad)}")
    key = os.environ.get(a.api_key_env, "").strip() if a.api_key_env else ""
    if key and not re.fullmatch(r"[\x21-\x7e]+", key):
        sys.exit("the API key holds spaces or control characters")
    system = open(a.system).read() if a.system else None
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run = os.path.join(a.out, f"{stamp}-{re.sub(r'[^A-Za-z0-9._-]', '_', a.model)}")
    os.makedirs(run)
    settings = {"model": a.model, "base_url": a.base_url, "temperature": a.temperature, "max_tokens": a.max_tokens,
                "system_prompt": bool(system), "questions": len(qs), "label": a.label, "started": stamp,
                "extra": extra}
    rows = []
    with open(os.path.join(run, "results.jsonl"), "w") as out:
        for i, q in enumerate(qs, 1):
            try:
                ans, think, ttft, total, toks = ask(a.base_url, a.model, prompt_for(q), key, a.temperature,
                                                    a.max_tokens, system, a.timeout, extra)
                ok, err = grade(q, ans), None
            except Exception as e:                     # a failed request is recorded and counted as wrong
                msg = f"{type(e).__name__}: {e}"
                if key:
                    msg = msg.replace(key, "<key>")    # redacted before anything shortens it
                msg = msg[:300]
                ans, think, ttft, total, toks, ok, err = "", "", None, None, None, False, msg
            shown = visible(ans).replace(key, "<key>") if key else visible(ans)
            row = {"id": q["id"], "group": q["group"], "grade": q["grade"], "pass": ok, "answer": shown,
                   "reasoning_chars": len(think) + len(THINK.findall(ans or "")), "ttft_s": ttft, "total_s": total,
                   "completion_tokens": toks, "error": err}
            rows.append(row)
            out.write(json.dumps(row) + "\n")
            out.flush()
            print(f"[{i:2}/{len(qs)}] {'PASS' if ok else 'FAIL'}  {q['id']}", flush=True)
    write_summary(run, settings, rows)
    print(open(os.path.join(run, "summary.md")).read())


def write_summary(run, settings, rows):
    groups = {}
    for r in rows:
        groups.setdefault(r["group"], []).append(r)
    timed = [r for r in rows if r["total_s"] and r["completion_tokens"]]
    tps = [r["completion_tokens"] / r["total_s"] for r in timed]
    ttft = sorted(r["ttft_s"] for r in rows if r["ttft_s"] is not None)
    lines = [f"# Model test: {settings['model']}", "",
             f"Run {settings['started']}; temperature {settings['temperature'] if settings['temperature'] is not None else 'server default'}, "
             f"max tokens {settings['max_tokens']}, system prompt {'yes' if settings['system_prompt'] else 'none'}"
             + (f", {json.dumps(settings['extra'])}" if settings.get("extra") else "")
             + (f"; {settings['label']}" if settings["label"] else "") + ".", "",
             "| Group | Passed | Score |", "|---|---|---|"]
    for g, rs in groups.items():
        n = sum(r["pass"] for r in rs)
        lines.append(f"| {g} | {n} / {len(rs)} | {100 * n / len(rs):.0f} % |")
    n = sum(r["pass"] for r in rows)
    lines += [f"| **all** | **{n} / {len(rows)}** | **{100 * n / len(rows):.0f} %** |", ""]
    if ttft:
        lines.append(f"Time to first token: median {ttft[len(ttft) // 2]:.2f} s. "
                     + (f"Generation, including any reasoning: median {sorted(tps)[len(tps) // 2]:.0f} tokens/s." if tps else ""))
    errs = [r for r in rows if r["error"]]
    if errs:
        lines.append(f"\n{len(errs)} request(s) failed and are counted as wrong: " + ", ".join(r["id"] for r in errs))
    lines += ["", "**Failed:**", ""] + [f"- `{r['id']}`: {r['answer'][:160]!r}" for r in rows if not r["pass"]]
    with open(os.path.join(run, "summary.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    with open(os.path.join(run, "settings.json"), "w") as f:
        json.dump(settings, f, indent=2)


if __name__ == "__main__":
    main()
