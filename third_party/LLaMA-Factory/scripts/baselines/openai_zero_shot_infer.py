"""Zero-shot OpenAI API batch inference for JSON instruction datasets.

Evaluates OpenAI API models (e.g., ``gpt-6.3-astra`` with ``reasoning_effort=high``)
on the single-object placement test split. Supports:
- Stratified sampling by ``(source, has_within)`` or contiguous slicing
- Concurrent requests with exponential-backoff retries
- OpenAI server-side prompt caching (``prompt_cache_key``)
- Local JSONL cache/resume keyed by ``sample_id``
- Detailed token usage reporting (prompt, cached, completion, reasoning)
- Output ``predictions.json`` directly compatible with ``scripts/pointlm_eval_score.py``
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import math
import os
from pathlib import Path
import random
import threading
import time
from typing import Any

from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI, RateLimitError
from tqdm import tqdm


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Zero-shot OpenAI API batch inference")
    parser.add_argument("--data_file", type=str, required=True, help="Eval dataset JSON (e.g. 3dish_331k_test.json)")
    parser.add_argument("--model", type=str, default="gpt-6.3-astra")
    parser.add_argument(
        "--reasoning_effort",
        type=str,
        choices=["none", "low", "medium", "high", "xhigh"],
        default="high",
    )
    parser.add_argument("--output", type=str, required=True, help="Output predictions JSON path")
    parser.add_argument("--cache_jsonl", type=str, default=None, help="JSONL cache path for resume by sample_id")
    parser.add_argument("--usage_output", type=str, default=None, help="Output token usage summary JSON path")
    parser.add_argument("--env_file", type=str, default="~/.config/openai/.env", help="Optional .env file with OPENAI_API_KEY")
    parser.add_argument("--base_url", type=str, default=None, help="Optional OpenAI-compatible base URL")
    parser.add_argument("--prompt_cache_key", type=str, default=None, help="Optional OpenAI prompt_cache_key")
    parser.add_argument("--sample_mode", type=str, choices=["slice", "stratified"], default="slice")
    parser.add_argument("--start_idx", type=int, default=0)
    parser.add_argument("--num_samples", type=int, default=None)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max_completion_tokens", type=int, default=16384)
    parser.add_argument("--max_workers", type=int, default=16)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--max_retries", type=int, default=5)
    return parser.parse_args()


def load_env_file(env_file: str | None) -> None:
    if not env_file:
        return
    path = Path(env_file).expanduser()
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip("\"'")
        if key and key not in os.environ:
            os.environ[key] = value


def _sample_source(sample: dict[str, Any]) -> str:
    scene_id = str(sample["scene_id"])
    return scene_id.split("_", 1)[0] if "_" in scene_id else scene_id


def _sample_has_within(sample: dict[str, Any]) -> bool:
    expected = sample["expected_relations"]
    if not isinstance(expected, dict):
        return False
    rels = expected["relative_relations"]
    return any(str(r["type"]).strip().lower() == "within" for r in rels)


def select_samples(
    data: list[dict[str, Any]],
    sample_mode: str,
    start_idx: int,
    num_samples: int | None,
    seed: int,
) -> list[dict[str, Any]]:
    if sample_mode == "slice" or num_samples is None or num_samples >= len(data):
        end_idx = None if num_samples is None else start_idx + num_samples
        return data[start_idx:end_idx]

    groups: dict[tuple[str, bool], list[dict[str, Any]]] = defaultdict(list)
    for sample in data:
        groups[(_sample_source(sample), _sample_has_within(sample))].append(sample)

    total = len(data)
    quotas: dict[tuple[str, bool], int] = {}
    remainders: list[tuple[float, tuple[str, bool]]] = []
    for key, items in sorted(groups.items()):
        exact = num_samples * len(items) / total
        base = int(math.floor(exact))
        quotas[key] = base
        remainders.append((exact - base, key))

    shortfall = num_samples - sum(quotas.values())
    remainders.sort(key=lambda item: (-item[0], item[1]))
    for _, key in remainders[:shortfall]:
        quotas[key] += 1

    rng = random.Random(seed)
    selected: list[dict[str, Any]] = []
    for key in sorted(groups.keys()):
        items = list(groups[key])
        rng.shuffle(items)
        selected.extend(items[: quotas[key]])

    # Sort by scene_id then sample_id so same-scene prompts are adjacent for better cache locality
    selected.sort(key=lambda x: (str(x["scene_id"]), int(x["sample_id"])))
    return selected


def load_cache(cache_path: Path) -> dict[int, dict[str, Any]]:
    cached: dict[int, dict[str, Any]] = {}
    if not cache_path.exists():
        return cached
    with cache_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            if row.get("ok") is True and "sample_id" in row:
                cached[int(row["sample_id"])] = row
    return cached


def _extract_usage(usage_obj: Any) -> dict[str, int]:
    if usage_obj is None:
        return {
            "prompt_tokens": 0,
            "cached_tokens": 0,
            "cache_write_tokens": 0,
            "completion_tokens": 0,
            "reasoning_tokens": 0,
            "total_tokens": 0,
        }
    u = usage_obj.model_dump()
    ptd = u.get("prompt_tokens_details") or {}
    ctd = u.get("completion_tokens_details") or {}
    return {
        "prompt_tokens": int(u.get("prompt_tokens") or 0),
        "cached_tokens": int(ptd.get("cached_tokens") or 0),
        "cache_write_tokens": int(ptd.get("cache_write_tokens") or 0),
        "completion_tokens": int(u.get("completion_tokens") or 0),
        "reasoning_tokens": int(ctd.get("reasoning_tokens") or 0),
        "total_tokens": int(u.get("total_tokens") or 0),
    }


def call_one_sample(
    client: OpenAI,
    sample: dict[str, Any],
    args: argparse.Namespace,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "model": args.model,
        "messages": [
            {"role": "system", "content": sample["system"]},
            {"role": "user", "content": sample["instruction"]},
        ],
        "reasoning_effort": args.reasoning_effort,
        "max_completion_tokens": args.max_completion_tokens,
    }
    if args.prompt_cache_key:
        kwargs["prompt_cache_key"] = args.prompt_cache_key

    last_error: str | None = None
    for attempt in range(1, args.max_retries + 1):
        t0 = time.time()
        try:
            resp = client.chat.completions.create(**kwargs)
            elapsed = time.time() - t0
            choice = resp.choices[0]
            content = choice.message.content or ""
            return {
                "ok": True,
                "sample_id": int(sample["sample_id"]),
                "scene_id": sample["scene_id"],
                "resolved_model": resp.model,
                "finish_reason": choice.finish_reason,
                "predict": content.strip(),
                "usage": _extract_usage(resp.usage),
                "elapsed_s": round(elapsed, 3),
            }
        except (RateLimitError, APITimeoutError, APIConnectionError) as exc:
            last_error = f"{type(exc).__name__}: {exc}"
        except APIStatusError as exc:
            last_error = f"HTTP {exc.status_code}: {exc.message}"
            if exc.status_code < 500 and exc.status_code != 429:
                break
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"

        if attempt < args.max_retries:
            backoff = min(60.0, (2.0 ** (attempt - 1)) + random.uniform(0.2, 1.0))
            time.sleep(backoff)

    return {
        "ok": False,
        "sample_id": int(sample["sample_id"]),
        "scene_id": sample["scene_id"],
        "predict": "",
        "error": last_error,
        "usage": _extract_usage(None),
        "elapsed_s": 0.0,
    }


def summarize_usage(
    rows: list[dict[str, Any]],
    total_dataset_size: int,
    args: argparse.Namespace,
    wall_time_s: float,
) -> dict[str, Any]:
    ok_rows = [r for r in rows if r.get("ok") is True]
    err_rows = [r for r in rows if r.get("ok") is not True]
    n_ok = len(ok_rows)

    keys = [
        "prompt_tokens",
        "cached_tokens",
        "cache_write_tokens",
        "completion_tokens",
        "reasoning_tokens",
        "total_tokens",
    ]
    totals = {k: sum(int(r["usage"][k]) for r in ok_rows) for k in keys}
    means = {k: (totals[k] / n_ok if n_ok else 0.0) for k in keys}
    projected_full = {k: round(means[k] * total_dataset_size) for k in keys}
    elapsed_vals = [float(r["elapsed_s"]) for r in ok_rows]
    cache_hit_samples = sum(1 for r in ok_rows if int(r["usage"]["cached_tokens"]) > 0)

    return {
        "model": args.model,
        "reasoning_effort": args.reasoning_effort,
        "prompt_cache_key": args.prompt_cache_key,
        "sample_mode": args.sample_mode,
        "seed": args.seed,
        "requested_samples": len(rows),
        "succeeded_samples": n_ok,
        "failed_samples": len(err_rows),
        "dataset_total_samples": total_dataset_size,
        "wall_time_s": round(wall_time_s, 2),
        "latency_s_mean": round(sum(elapsed_vals) / n_ok, 3) if n_ok else 0.0,
        "latency_s_p50": round(sorted(elapsed_vals)[n_ok // 2], 3) if n_ok else 0.0,
        "latency_s_max": round(max(elapsed_vals), 3) if n_ok else 0.0,
        "cache_hit_samples": cache_hit_samples,
        "cache_hit_rate": round(totals["cached_tokens"] / max(totals["prompt_tokens"], 1), 4),
        "tokens_total": totals,
        "tokens_mean_per_sample": {k: round(v, 2) for k, v in means.items()},
        "projected_full_dataset_tokens": projected_full,
        "errors": [{"sample_id": r["sample_id"], "error": r.get("error")} for r in err_rows],
    }


def main() -> None:
    args = parse_args()
    load_env_file(args.env_file)

    if "OPENAI_API_KEY" not in os.environ:
        raise RuntimeError(f"OPENAI_API_KEY not found in env or {args.env_file}")

    with open(args.data_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    samples = select_samples(
        data=data,
        sample_mode=args.sample_mode,
        start_idx=args.start_idx,
        num_samples=args.num_samples,
        seed=args.seed,
    )

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path = Path(args.cache_jsonl) if args.cache_jsonl else output_path.with_suffix(".cache.jsonl")
    usage_path = Path(args.usage_output) if args.usage_output else output_path.with_name("usage_summary.json")

    cached_by_id = load_cache(cache_path)
    pending = [s for s in samples if int(s["sample_id"]) not in cached_by_id]
    print(
        f"Selected {len(samples)} samples (mode={args.sample_mode}, cached={len(samples) - len(pending)}, "
        f"pending={len(pending)}) for {args.model} (reasoning_effort={args.reasoning_effort})"
    )

    client_kwargs: dict[str, Any] = {"timeout": args.timeout, "max_retries": 0}
    base_url = args.base_url or os.environ.get("OPENAI_BASE_URL")
    if base_url:
        client_kwargs["base_url"] = base_url
    client = OpenAI(**client_kwargs)

    lock = threading.Lock()
    results_by_id: dict[int, dict[str, Any]] = {
        int(s["sample_id"]): cached_by_id[int(s["sample_id"])]
        for s in samples
        if int(s["sample_id"]) in cached_by_id
    }

    t_start = time.time()
    if pending:
        with cache_path.open("a", encoding="utf-8") as cache_f:
            with ThreadPoolExecutor(max_workers=args.max_workers) as pool:
                future_to_sample = {pool.submit(call_one_sample, client, s, args): s for s in pending}
                for future in tqdm(as_completed(future_to_sample), total=len(pending), desc="OpenAI inference"):
                    row = future.result()
                    sid = int(row["sample_id"])
                    results_by_id[sid] = row
                    if row.get("ok") is True:
                        with lock:
                            cache_f.write(json.dumps(row, ensure_ascii=False) + "\n")
                            cache_f.flush()
    wall_time = time.time() - t_start

    ordered_rows = [results_by_id[int(s["sample_id"])] for s in samples]
    predictions = [
        {
            "sample_id": int(sample["sample_id"]),
            "prompt": sample["instruction"],
            "label": sample["output"],
            "predict": results_by_id[int(sample["sample_id"])]["predict"],
            "point_clouds": sample.get("point_clouds", []),
        }
        for sample in samples
    ]

    with output_path.open("w", encoding="utf-8") as f:
        json.dump(predictions, f, ensure_ascii=False, indent=2)

    usage_summary = summarize_usage(ordered_rows, len(data), args, wall_time)
    with usage_path.open("w", encoding="utf-8") as f:
        json.dump(usage_summary, f, ensure_ascii=False, indent=2)

    print(f"Saved {len(predictions)} predictions to {output_path}")
    print(f"Saved usage summary to {usage_path}")
    print(json.dumps(usage_summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
