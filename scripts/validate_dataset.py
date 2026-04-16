#!/usr/bin/env python3
"""
Dataset validation and exploration script for AIC cable insertion dataset (v3.0).

This script:
1. Iterates over all batch directories in the dataset root
2. Validates dataset structure and metadata
3. Checks observation (32-dim) and action (7-dim) dimensions
4. Reports per-batch summaries and anomalies
5. Generates visualization plots (optional)
"""

import json
import os
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import pandas as pd
import pyarrow.parquet as pq


def load_info_json(batch_path: Path) -> Dict:
    """Load and parse info.json metadata."""
    info_file = batch_path / "meta" / "info.json"
    if not info_file.exists():
        raise FileNotFoundError(f"info.json not found at {info_file}")
    with open(info_file, "r") as f:
        return json.load(f)


def load_stats_json(batch_path: Path) -> Dict:
    """Load and parse stats.json (normalization statistics)."""
    stats_file = batch_path / "meta" / "stats.json"
    if not stats_file.exists():
        raise FileNotFoundError(f"stats.json not found at {stats_file}")
    with open(stats_file, "r") as f:
        return json.load(f)


def load_tasks_parquet(batch_path: Path) -> pd.DataFrame:
    """Load tasks.parquet to get task string -> task_index mapping."""
    tasks_file = batch_path / "meta" / "tasks.parquet"
    if not tasks_file.exists():
        raise FileNotFoundError(f"tasks.parquet not found at {tasks_file}")
    return pd.read_parquet(tasks_file)


def load_scores_jsonl(batch_path: Path) -> List[Dict]:
    """Load scores.jsonl (per-episode scores and outcomes)."""
    scores_file = batch_path / "meta" / "scores.jsonl"
    if not scores_file.exists():
        raise FileNotFoundError(f"scores.jsonl not found at {scores_file}")
    scores = []
    with open(scores_file, "r") as f:
        for line in f:
            scores.append(json.loads(line))
    return scores


def validate_parquet_data(batch_path: Path, info: Dict) -> Dict:
    """Validate parquet data files exist and check dimensions."""
    data_dir = batch_path / "data"
    if not data_dir.exists():
        return {"status": "missing_data_dir", "chunks": 0, "files": 0}

    total_files = 0
    chunks = {}
    obs_state_dim = None
    action_dim = None

    for chunk_dir in sorted(data_dir.iterdir()):
        if chunk_dir.is_dir():
            chunk_idx = chunk_dir.name
            files = list(chunk_dir.glob("*.parquet"))
            chunks[chunk_idx] = len(files)
            total_files += len(files)

            # Sample first file to check dimensions
            if files and obs_state_dim is None:
                try:
                    df = pd.read_parquet(files[0])
                    if "observation.state" in df.columns:
                        first_row = df["observation.state"].iloc[0]
                        if isinstance(first_row, (list, np.ndarray)):
                            obs_state_dim = len(first_row)
                    if "action" in df.columns:
                        first_row = df["action"].iloc[0]
                        if isinstance(first_row, (list, np.ndarray)):
                            action_dim = len(first_row)
                except Exception as e:
                    print(f"Warning: Could not read {files[0]}: {e}")

    return {
        "status": "ok",
        "chunks": len(chunks),
        "files": total_files,
        "obs_state_dim": obs_state_dim,
        "action_dim": action_dim,
    }


def validate_batch(batch_path: Path, batch_name: str) -> Dict:
    """Validate a single batch and return summary."""
    result = {
        "batch_name": batch_name,
        "status": "unknown",
        "errors": [],
        "warnings": [],
    }

    try:
        # Load info.json
        info = load_info_json(batch_path)
        result["info"] = info
        result["total_episodes"] = info.get("total_episodes", 0)
        result["total_frames"] = info.get("total_frames", 0)
        result["fps"] = info.get("fps", 0)
        result["total_tasks"] = info.get("total_tasks", 0)

        # Check observation and action dims from info
        obs_info = info.get("features", {}).get("observation.state", {})
        action_info = info.get("features", {}).get("action", {})

        obs_shape = obs_info.get("shape", [])
        action_shape = action_info.get("shape", [])

        if obs_shape == [32]:
            result["obs_dim"] = 32
        else:
            result["errors"].append(
                f"observation.state dim is {obs_shape}, expected [32]"
            )

        if action_shape == [7]:
            result["action_dim"] = 7
        else:
            result["errors"].append(f"action dim is {action_shape}, expected [7]")

        # Load stats.json
        stats = load_stats_json(batch_path)
        result["stats_available"] = True
        result["has_stats_for_obs"] = "observation.state" in stats
        result["has_stats_for_action"] = "action" in stats

        # Load tasks mapping
        tasks_df = load_tasks_parquet(batch_path)
        result["num_unique_tasks"] = len(tasks_df)
        result["tasks"] = tasks_df.to_dict("records")

        # Load episode scores
        scores = load_scores_jsonl(batch_path)
        result["num_score_entries"] = len(scores)

        # Summarize outcomes
        outcomes = {}
        for score_entry in scores:
            outcome = score_entry.get("outcome", "unknown")
            outcomes[outcome] = outcomes.get(outcome, 0) + 1
        result["outcomes"] = outcomes

        # Validate parquet data files
        parquet_check = validate_parquet_data(batch_path, info)
        result.update(parquet_check)

        # Flags and warnings
        if result["total_episodes"] < 5:
            result["warnings"].append(
                f"Batch has only {result['total_episodes']} episodes (typically 25)"
            )

        if parquet_check.get("obs_state_dim") is not None:
            if parquet_check["obs_state_dim"] != 32:
                result["errors"].append(
                    f"Parquet obs.state dim is {parquet_check['obs_state_dim']}, expected 32"
                )

        if parquet_check.get("action_dim") is not None:
            if parquet_check["action_dim"] != 7:
                result["errors"].append(
                    f"Parquet action dim is {parquet_check['action_dim']}, expected 7"
                )

        # Set status
        if result["errors"]:
            result["status"] = "error"
        elif result["warnings"]:
            result["status"] = "warning"
        else:
            result["status"] = "ok"

    except Exception as e:
        result["status"] = "error"
        result["errors"].append(f"Exception during validation: {str(e)}")

    return result


def main():
    """Main validation workflow."""
    dataset_root = Path("/home/sha/aic_datasets/dataset_v1_orientation")

    if not dataset_root.exists():
        print(f"Error: Dataset root not found: {dataset_root}")
        return 1

    # Find all batches
    batch_dirs = sorted([d for d in dataset_root.iterdir() if d.is_dir()])
    print(f"Found {len(batch_dirs)} batches in {dataset_root}\n")

    # Validate each batch
    results = []
    for batch_dir in batch_dirs:
        batch_name = batch_dir.name
        print(f"Validating {batch_name}...", end=" ", flush=True)

        result = validate_batch(batch_dir, batch_name)
        results.append(result)

        status_symbol = "✓" if result["status"] == "ok" else "⚠" if result["status"] == "warning" else "✗"
        print(f"{status_symbol} ({result['status']})")

        if result["errors"]:
            for error in result["errors"]:
                print(f"  ERROR: {error}")
        if result["warnings"]:
            for warning in result["warnings"]:
                print(f"  WARNING: {warning}")

    # Summary table
    print("\n" + "=" * 100)
    print("DATASET SUMMARY")
    print("=" * 100 + "\n")

    summary_table = []
    total_episodes = 0
    total_frames = 0

    for result in results:
        status = result["status"]
        batch_name = result["batch_name"]
        episodes = result.get("total_episodes", "N/A")
        frames = result.get("total_frames", "N/A")
        obs_dim = result.get("obs_dim", "N/A")
        action_dim = result.get("action_dim", "N/A")
        files = result.get("files", "N/A")

        if isinstance(episodes, int):
            total_episodes += episodes
        if isinstance(frames, int):
            total_frames += frames

        summary_table.append(
            [
                batch_name,
                status,
                episodes,
                frames,
                obs_dim,
                action_dim,
                files,
            ]
        )

    headers = [
        "Batch",
        "Status",
        "Episodes",
        "Frames",
        "Obs Dim",
        "Action Dim",
        "Files",
    ]

    # Print simple text table
    print(f"{headers[0]:<15} {headers[1]:<10} {headers[2]:<10} {headers[3]:<10} {headers[4]:<10} {headers[5]:<10} {headers[6]:<10}")
    print("-" * 75)
    for row in summary_table:
        print(f"{str(row[0]):<15} {str(row[1]):<10} {str(row[2]):<10} {str(row[3]):<10} {str(row[4]):<10} {str(row[5]):<10} {str(row[6]):<10}")

    # Final statistics
    print(f"\nTotal episodes (all batches): {total_episodes}")
    print(f"Total frames (all batches): {total_frames}")

    # Detailed info for each batch
    print("\n" + "=" * 100)
    print("BATCH DETAILS")
    print("=" * 100 + "\n")

    for result in results:
        print(f"\n{result['batch_name']}:")
        print(f"  Total episodes: {result.get('total_episodes', 'N/A')}")
        print(f"  Total frames: {result.get('total_frames', 'N/A')}")
        print(f"  FPS: {result.get('fps', 'N/A')}")
        print(f"  Total tasks: {result.get('total_tasks', 'N/A')}")
        print(f"  Observation.state dim: {result.get('obs_dim', 'N/A')}")
        print(f"  Action dim: {result.get('action_dim', 'N/A')}")
        print(f"  Parquet chunks: {result.get('chunks', 'N/A')}")
        print(f"  Parquet files: {result.get('files', 'N/A')}")

        if result.get("tasks"):
            print(f"  Task mapping:")
            for task in result["tasks"]:
                print(f"    {task}")

        if result.get("outcomes"):
            print(f"  Outcomes:")
            for outcome, count in result["outcomes"].items():
                print(f"    {outcome}: {count}")

    # Print all errors and warnings
    print("\n" + "=" * 100)
    print("VALIDATION ISSUES")
    print("=" * 100 + "\n")

    has_issues = False
    for result in results:
        if result["errors"] or result["warnings"]:
            has_issues = True
            print(f"{result['batch_name']}:")
            for error in result.get("errors", []):
                print(f"  ERROR: {error}")
            for warning in result.get("warnings", []):
                print(f"  WARNING: {warning}")

    if not has_issues:
        print("✓ All batches validated successfully!")

    return 0


if __name__ == "__main__":
    exit(main())
