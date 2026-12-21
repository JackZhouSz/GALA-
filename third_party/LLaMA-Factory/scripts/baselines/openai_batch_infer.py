"""OpenAI Batch API inference (50% off) for JSON instruction datasets.

Submits, monitors, and collects OpenAI Batch API jobs for zero-shot evaluation
(e.g., ``gpt-6.3-astra`` with ``reasoning_effort=high``) on the single-object
placement test split. Outputs ``predictions.json`` directly compatible with
``scripts/pointlm_eval_score.py``.

Subcommands:
    submit   Build JSONL shard(s) for uncached samples, upload, and create Batch job(s).
    status   Query current status of all tracked Batch jobs in the manifest.
    collect  Download completed outputs, merge with local cache, write predictions.json & usage_summary.json.
"""

from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import time
from typing import Any

from openai import OpenAI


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


def build_client(env_file: str | None, base_url: str | None) -> OpenAI:
    load_env_file(env_file)
    if "OPENAI_API_KEY" not in os.environ:
        raise RuntimeError(f"OPENAI_API_KEY not found in env or {env_file}")
    kwargs: dict[str, Any] = {"timeout": 180.0}
    resolved_base_url = base_url or os.environ.get("OPENAI_BASE_URL")
    if resolved_base_url:
        kwargs["base_url"] = resolved_base_url
    return OpenAI(**kwargs)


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


def _extract_usage_dict(usage: dict[str, Any] | None) -> dict[str, int]:
    if not isinstance(usage, dict):
        return {
            "prompt_tokens": 0,
            "cached_tokens": 0,
            "cache_write_tokens": 0,
            "completion_tokens": 0,
            "reasoning_tokens": 0,
            "total_tokens": 0,
        }
    ptd = usage.get("prompt_tokens_details") or {}
    ctd = usage.get("completion_tokens_details") or {}
    return {
        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
        "cached_tokens": int(ptd.get("cached_tokens") or 0),
        "cache_write_tokens": int(ptd.get("cache_write_tokens") or 0),
        "completion_tokens": int(usage.get("completion_tokens") or 0),
        "reasoning_tokens": int(ctd.get("reasoning_tokens") or 0),
        "total_tokens": int(usage.get("total_tokens") or 0),
    }


def cmd_submit(args: argparse.Namespace) -> None:
    client = build_client(args.env_file, args.base_url)

    with open(args.data_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    work_dir = Path(args.work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    cache_path = Path(args.cache_jsonl) if args.cache_jsonl else work_dir / "cache.jsonl"
    manifest_path = work_dir / "manifest.json"

    cached = load_cache(cache_path)
    pending = [s for s in data if int(s["sample_id"]) not in cached]
    # Sort by scene_id then sample_id for deterministic sharding
    pending.sort(key=lambda s: (str(s["scene_id"]), int(s["sample_id"])))

    print(f"Dataset total: {len(data)} | Already cached: {len(cached)} | Pending for Batch: {len(pending)}")
    if not pending:
        print("Nothing pending to submit.")
        return

    chunk_size = args.chunk_size if args.chunk_size and args.chunk_size > 0 else len(pending)
    num_chunks = math.ceil(len(pending) / chunk_size)

    batches_info: list[dict[str, Any]] = []
    for chunk_idx in range(num_chunks):
        chunk_samples = pending[chunk_idx * chunk_size : (chunk_idx + 1) * chunk_size]
        input_jsonl = work_dir / f"batch_input_{chunk_idx:03d}.jsonl"
        with input_jsonl.open("w", encoding="utf-8") as out_f:
            for sample in chunk_samples:
                req = {
                    "custom_id": str(int(sample["sample_id"])),
                    "method": "POST",
                    "url": "/v1/chat/completions",
                    "body": {
                        "model": args.model,
                        "messages": [
                            {"role": "system", "content": sample["system"]},
                            {"role": "user", "content": sample["instruction"]},
                        ],
                        "reasoning_effort": args.reasoning_effort,
                        "max_completion_tokens": args.max_completion_tokens,
                    },
                }
                out_f.write(json.dumps(req, ensure_ascii=False) + "\n")

        size_mb = input_jsonl.stat().st_size / (1024 * 1024)
        print(f"[Chunk {chunk_idx + 1}/{num_chunks}] Uploading {input_jsonl.name} ({len(chunk_samples)} rows, {size_mb:.2f} MB) ...")
        with input_jsonl.open("rb") as bin_f:
            uploaded = client.files.create(file=bin_f, purpose="batch")

        batch = client.batches.create(
            input_file_id=uploaded.id,
            endpoint="/v1/chat/completions",
            completion_window="24h",
            metadata={
                "project": "GALA",
                "dataset": Path(args.data_file).name,
                "model": args.model,
                "reasoning_effort": args.reasoning_effort,
                "chunk": f"{chunk_idx + 1}/{num_chunks}",
            },
        )
        info = {
            "chunk_idx": chunk_idx,
            "num_samples": len(chunk_samples),
            "input_jsonl": str(input_jsonl),
            "input_file_id": uploaded.id,
            "batch_id": batch.id,
            "status": batch.status,
            "created_at": batch.created_at,
        }
        batches_info.append(info)
        print(f"  Created batch_id={batch.id} | input_file_id={uploaded.id} | status={batch.status}")

    manifest = {
        "data_file": os.path.abspath(args.data_file),
        "model": args.model,
        "reasoning_effort": args.reasoning_effort,
        "max_completion_tokens": args.max_completion_tokens,
        "cache_jsonl": os.path.abspath(str(cache_path)),
        "submitted_at": int(time.time()),
        "dataset_total": len(data),
        "cached_before_submit": len(cached),
        "submitted_samples": len(pending),
        "batches": batches_info,
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved manifest to {manifest_path}")


def cmd_status(args: argparse.Namespace) -> None:
    client = build_client(args.env_file, args.base_url)
    work_dir = Path(args.work_dir)
    manifest_path = work_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    total_req = 0
    total_done = 0
    total_fail = 0
    all_terminal = True

    for entry in manifest["batches"]:
        b = client.batches.retrieve(entry["batch_id"])
        rc = b.request_counts
        completed = rc.completed if rc else 0
        failed = rc.failed if rc else 0
        total = rc.total if rc else entry["num_samples"]
        total_req += total
        total_done += completed
        total_fail += failed
        if b.status not in {"completed", "failed", "expired", "cancelled"}:
            all_terminal = False
        err_msg = ""
        if b.errors and b.errors.data:
            err_msg = " | errors=" + "; ".join(f"{e.code}: {e.message}" for e in b.errors.data[:3])
        print(
            f"[{entry['chunk_idx']:03d}] {b.id} | status={b.status} | "
            f"completed={completed}/{total} failed={failed} | "
            f"out={b.output_file_id} err={b.error_file_id}{err_msg}"
        )

    print(f"\nOverall: completed={total_done}/{total_req}, failed={total_fail}, all_terminal={all_terminal}")


def cmd_collect(args: argparse.Namespace) -> None:
    client = build_client(args.env_file, args.base_url)
    work_dir = Path(args.work_dir)
    manifest_path = work_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    with open(manifest["data_file"], "r", encoding="utf-8") as f:
        data = json.load(f)
    sample_by_id = {int(s["sample_id"]): s for s in data}

    cache_path = Path(manifest["cache_jsonl"])
    results_by_id = load_cache(cache_path)
    new_rows: list[dict[str, Any]] = []
    batch_errors: list[dict[str, Any]] = []

    for entry in manifest["batches"]:
        b = client.batches.retrieve(entry["batch_id"])
        print(f"[{entry['chunk_idx']:03d}] {b.id} status={b.status} output_file_id={b.output_file_id} error_file_id={b.error_file_id}")

        if b.output_file_id:
            out_path = work_dir / f"batch_output_{entry['chunk_idx']:03d}.jsonl"
            if not out_path.exists() or args.overwrite_downloads:
                content = client.files.content(b.output_file_id).text
                out_path.write_text(content, encoding="utf-8")
            for line in out_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                sid = int(rec["custom_id"])
                resp = rec.get("response") or {}
                body = resp.get("body") or {}
                if resp.get("status_code") == 200 and body.get("choices"):
                    choice = body["choices"][0]
                    text = (choice.get("message") or {}).get("content") or ""
                    row = {
                        "ok": True,
                        "source": "batch",
                        "batch_id": b.id,
                        "sample_id": sid,
                        "scene_id": sample_by_id[sid]["scene_id"] if sid in sample_by_id else "",
                        "resolved_model": body.get("model", manifest["model"]),
                        "finish_reason": choice.get("finish_reason"),
                        "predict": text.strip(),
                        "usage": _extract_usage_dict(body.get("usage")),
                    }
                    if sid not in results_by_id:
                        new_rows.append(row)
                    results_by_id[sid] = row
                else:
                    batch_errors.append({"sample_id": sid, "error": rec.get("error") or resp})

        if b.error_file_id:
            err_path = work_dir / f"batch_error_{entry['chunk_idx']:03d}.jsonl"
            if not err_path.exists() or args.overwrite_downloads:
                content = client.files.content(b.error_file_id).text
                err_path.write_text(content, encoding="utf-8")
            for line in err_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                batch_errors.append({"sample_id": rec.get("custom_id"), "error": rec.get("error") or rec.get("response")})

    if new_rows:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with cache_path.open("a", encoding="utf-8") as cf:
            for row in new_rows:
                cf.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"Appended {len(new_rows)} new batch rows to {cache_path}")

    predictions = []
    missing_ids = []
    for sample in data:
        sid = int(sample["sample_id"])
        row = results_by_id.get(sid)
        if row is None:
            missing_ids.append(sid)
            continue
        predictions.append(
            {
                "sample_id": sid,
                "prompt": sample["instruction"],
                "label": sample["output"],
                "predict": row["predict"],
                "point_clouds": sample.get("point_clouds", []),
            }
        )

    output_path = Path(args.output) if args.output else work_dir / "predictions.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(predictions, ensure_ascii=False, indent=2), encoding="utf-8")

    token_keys = [
        "prompt_tokens",
        "cached_tokens",
        "cache_write_tokens",
        "completion_tokens",
        "reasoning_tokens",
        "total_tokens",
    ]
    all_rows = [results_by_id[int(s["sample_id"])] for s in data if int(s["sample_id"]) in results_by_id]
    totals = {k: sum(int(r["usage"][k]) for r in all_rows) for k in token_keys}
    batch_rows = [r for r in all_rows if r.get("source") == "batch"]
    rt_rows = [r for r in all_rows if r.get("source") != "batch"]
    batch_totals = {k: sum(int(r["usage"][k]) for r in batch_rows) for k in token_keys}
    rt_totals = {k: sum(int(r["usage"][k]) for r in rt_rows) for k in token_keys}

    # gpt-6.3-astra short-context pricing: Standard $8/$40 per 1M, Batch $4/$20 per 1M
    est_cost_batch_usd = (
        batch_totals["prompt_tokens"] * 4.0 / 1e6 + batch_totals["completion_tokens"] * 20.0 / 1e6
    )
    est_cost_rt_usd = (
        rt_totals["prompt_tokens"] * 8.0 / 1e6 + rt_totals["completion_tokens"] * 40.0 / 1e6
    )

    usage_summary = {
        "model": manifest["model"],
        "reasoning_effort": manifest["reasoning_effort"],
        "dataset_total": len(data),
        "collected_predictions": len(predictions),
        "missing_predictions": len(missing_ids),
        "batch_errors_count": len(batch_errors),
        "rows_from_batch": len(batch_rows),
        "rows_from_realtime_cache": len(rt_rows),
        "tokens_total": totals,
        "tokens_batch": batch_totals,
        "tokens_realtime_cache": rt_totals,
        "estimated_cost_usd_gpt63_astra": {
            "batch_part": round(est_cost_batch_usd, 4),
            "realtime_cache_part": round(est_cost_rt_usd, 4),
            "total": round(est_cost_batch_usd + est_cost_rt_usd, 4),
        },
        "missing_sample_ids_preview": missing_ids[:20],
        "batch_errors_preview": batch_errors[:20],
    }
    usage_path = work_dir / "usage_summary.json"
    usage_path.write_text(json.dumps(usage_summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"Saved {len(predictions)} predictions to {output_path} (missing={len(missing_ids)})")
    print(f"Saved usage summary to {usage_path}")
    print(json.dumps(usage_summary, ensure_ascii=False, indent=2))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="OpenAI Batch API inference manager")
    parser.add_argument("--env_file", type=str, default="~/.config/openai/.env")
    parser.add_argument("--base_url", type=str, default=None)
    sub = parser.add_subparsers(dest="command", required=True)

    p_sub = sub.add_parser("submit", help="Prepare and submit Batch API job(s)")
    p_sub.add_argument("--data_file", type=str, required=True)
    p_sub.add_argument("--work_dir", type=str, required=True)
    p_sub.add_argument("--cache_jsonl", type=str, default=None)
    p_sub.add_argument("--model", type=str, default="gpt-6.3-astra")
    p_sub.add_argument("--reasoning_effort", type=str, choices=["none", "low", "medium", "high", "xhigh"], default="high")
    p_sub.add_argument("--max_completion_tokens", type=int, default=8192)
    p_sub.add_argument("--chunk_size", type=int, default=16000, help="Max requests per batch file")

    p_st = sub.add_parser("status", help="Check Batch API job status")
    p_st.add_argument("--work_dir", type=str, required=True)

    p_col = sub.add_parser("collect", help="Download completed Batch outputs and build predictions.json")
    p_col.add_argument("--work_dir", type=str, required=True)
    p_col.add_argument("--output", type=str, default=None)
    p_col.add_argument("--overwrite_downloads", action="store_true")

    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.command == "submit":
        cmd_submit(args)
    elif args.command == "status":
        cmd_status(args)
    elif args.command == "collect":
        cmd_collect(args)


if __name__ == "__main__":
    main()
